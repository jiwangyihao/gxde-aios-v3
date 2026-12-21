#include "native.h"
#include <gxde_portal/foreground_fullscreen.h>
#include <gxde_portal/window_grid_session.h>

#include <QAbstractNativeEventFilter>
#include <QScopedValueRollback>
#include <QHash>
#include <QMimeData>
#include <QPointer>
#include <QSet>
#include <QSocketNotifier>
#include <QTimer>
#include <xcb/xcb.h>
#include <xcb/xfixes.h>
#include <algorithm>
#include <array>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <optional>
#include <utility>

namespace gxde::platform::linuxportal {
namespace {
template<class T> using XReply = std::unique_ptr<T, decltype(&std::free)>;
template<class T> XReply<T> reply(T *pointer) { return XReply<T>(pointer, &std::free); }

class GridTextMimeData final : public QMimeData {
public:
    mutable bool requested = false;
protected:
    QVariant retrieveData(const QString &format, QMetaType type) const override
    {
        auto data = QMimeData::retrieveData(format, type);
        if (format == QLatin1String("text/plain") && data.isValid() && !data.isNull())
            requested = true;
        return data;
    }
};

// QDrag's key filter only sees keys delivered to this application. After the
// grid activates another client, keep just Escape on that selected client,
// using Qt's own XCB queue so a later button release cannot overtake it.
class GridDrag final : public QAbstractNativeEventFilter {
public:
    explicit GridDrag(QDrag &drag) : source(drag.source()), text(dynamic_cast<GridTextMimeData *>(drag.mimeData())) {}
    ~GridDrag() override
    {
        if (!target_) return;
        qGuiApp->removeNativeEventFilter(this);
        // The window may already have been destroyed (which also frees the grab).
        std::free(xcb_request_check(connection_, xcb_ungrab_key_checked(
            connection_, escape_, target_, XCB_MOD_MASK_ANY)));
    }

    bool bind(xcb_window_t target)
    {
        if (target_) return target_ == target;
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        if (!native || !(connection_ = native->connection())) return false;
        const auto *setup = xcb_get_setup(connection_);
        const int count = setup->max_keycode - setup->min_keycode + 1;
        const auto keys = reply(xcb_get_keyboard_mapping_reply(connection_,
            xcb_get_keyboard_mapping(connection_, setup->min_keycode, count), nullptr));
        if (!keys || !keys->keysyms_per_keycode) return false;
        const auto *symbols = xcb_get_keyboard_mapping_keysyms(keys.get());
        for (int i = 0; i < count; ++i) {
            if (symbols[i * keys->keysyms_per_keycode] == 0xff1b) { // XK_Escape
                escape_ = setup->min_keycode + i;
                break;
            }
        }
        if (!escape_) return false;
        const auto error = reply(xcb_request_check(connection_, xcb_grab_key_checked(connection_, false,
            target, XCB_MOD_MASK_ANY, escape_, XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC)));
        if (error || xcb_connection_has_error(connection_)) return false;
        target_ = target;
        qGuiApp->installNativeEventFilter(this);
        return true;
    }

    bool nativeEventFilter(const QByteArray &type, void *message, qintptr *) override
    {
        if (type != "xcb_generic_event_t") return false;
        const auto *key = static_cast<const xcb_key_press_event_t *>(message);
        if (key->response_type != XCB_KEY_PRESS || key->event != target_ || key->detail != escape_)
            return false;
        // This press activated our passive grab. UngrabKey alone would keep
        // routing other keys here until Escape is released. Use the activating
        // server time, never CurrentTime, so a newer grab is left untouched.
        if (key->time != XCB_CURRENT_TIME) {
            xcb_ungrab_keyboard(connection_, key->time);
            xcb_flush(connection_);
        }
        QDrag::cancel();
        return true;
    }

    const QPointer<QObject> source;
    const QPointer<GridTextMimeData> text;
    std::function<void(bool)> finished;

private:
    xcb_connection_t *connection_ = nullptr;
    xcb_window_t target_ = XCB_NONE;
    xcb_keycode_t escape_ = 0;
};

// GUI thread only. The selection session ends before the user releases the drag.
GridDrag *localDrag = nullptr;

class XConnection final : public QObject {
public:
    XConnection()
    {
        int screen = 0;
        connection_ = xcb_connect(nullptr, &screen);
        if (xcb_connection_has_error(connection_))
            return;
        auto iterator = xcb_setup_roots_iterator(xcb_get_setup(connection_));
        for (int i = 0; i < screen && iterator.rem; ++i)
            xcb_screen_next(&iterator);
        if (!iterator.rem)
            return;
        root_ = iterator.data->root;
        notifier_ = std::make_unique<QSocketNotifier>(xcb_get_file_descriptor(connection_), QSocketNotifier::Read);
        connect(notifier_.get(), &QSocketNotifier::activated, this, [this] { drain(); });
    }
    ~XConnection() override
    {
        notifier_.reset();
        if (connection_)
            xcb_disconnect(connection_);
    }

    Status status() const
    {
        if (!root_ || !connection_ || xcb_connection_has_error(connection_))
            return {Code::Failed, QStringLiteral("The X11 connection is unavailable")};
        return {};
    }
    xcb_connection_t *get() const { return connection_; }
    xcb_window_t root() const { return root_; }
    std::function<void(const xcb_generic_event_t *)> event;

    xcb_atom_t atom(const QByteArray &name)
    {
        const auto found = atoms_.constFind(name);
        if (found != atoms_.cend())
            return found.value();
        const auto value = reply(xcb_intern_atom_reply(connection_,
                xcb_intern_atom(connection_, false, uint16_t(name.size()), name.constData()), nullptr));
        scheduleDrain();
        const xcb_atom_t result = value ? value->atom : xcb_atom_t(XCB_NONE);
        if (result)
            atoms_.insert(name, result);
        return result;
    }

    XReply<xcb_get_property_reply_t> property(xcb_window_t window, xcb_atom_t name,
                                             xcb_atom_t type, uint32_t length = 4096)
    {
        auto value = reply(xcb_get_property_reply(connection_,
                xcb_get_property(connection_, false, window, name, type, 0, length), nullptr));
        scheduleDrain();
        return value;
    }
    std::optional<uint32_t> word(xcb_window_t window, xcb_atom_t name, xcb_atom_t type)
    {
        const auto value = property(window, name, type, 1);
        if (!value || value->type != type || value->format != 32 || value->value_len != 1)
            return std::nullopt;
        return *static_cast<const uint32_t *>(xcb_get_property_value(value.get()));
    }
    bool contains(xcb_window_t window, xcb_atom_t name, xcb_atom_t value)
    {
        const auto values = property(window, name, XCB_ATOM_ATOM);
        if (!values || values->type != XCB_ATOM_ATOM || values->format != 32)
            return false;
        const auto *begin = static_cast<const uint32_t *>(xcb_get_property_value(values.get()));
        return std::find(begin, begin + values->value_len, value) != begin + values->value_len;
    }
    QString text(xcb_window_t window, const char *name, xcb_atom_t type, bool utf8)
    {
        const auto value = property(window, atom(name), type);
        if (!value || value->type != type || value->format != 8)
            return {};
        const auto *data = static_cast<const char *>(xcb_get_property_value(value.get()));
        const int length = xcb_get_property_value_length(value.get());
        return utf8 ? QString::fromUtf8(data, length) : QString::fromLatin1(data, length);
    }
    Status checked(xcb_void_cookie_t cookie)
    {
        const auto error = reply(xcb_request_check(connection_, cookie));
        scheduleDrain();
        if (error) {
            const Code code = error->error_code == XCB_ACCESS ? Code::Denied
                            : error->error_code == XCB_WINDOW ? Code::NotFound : Code::Failed;
            return {code, QStringLiteral("X11 request failed (error %1)").arg(error->error_code)};
        }
        return status();
    }
    Status select(xcb_window_t window, uint32_t mask)
    {
        return checked(xcb_change_window_attributes_checked(connection_, window, XCB_CW_EVENT_MASK, &mask));
    }
    void drain()
    {
        drainQueued_ = false;
        while (auto *raw = xcb_poll_for_event(connection_)) {
            const auto value = reply(raw);
            if (event)
                event(value.get());
        }
        if (xcb_connection_has_error(connection_) && notifier_) {
            notifier_->setEnabled(false);
            if (event)
                event(nullptr);
        }
    }
    void scheduleDrain()
    {
        // Replies can move events off the fd into XCB's internal queue.
        if (drainQueued_)
            return;
        drainQueued_ = true;
        QMetaObject::invokeMethod(this, [this] { drain(); }, Qt::QueuedConnection);
    }
private:
    xcb_connection_t *connection_ = nullptr;
    xcb_window_t root_ = XCB_NONE;
    QHash<QByteArray, xcb_atom_t> atoms_;
    std::unique_ptr<QSocketNotifier> notifier_;
    bool drainQueued_ = false;
};

class XDrag final : public IDragWatcher {
public:
    XDrag()
    {
        // Xdnd sources may retain their selection after a drop. Only poll while
        // a button was observed down; selection destruction remains event-driven.
        release_.setInterval(40);
        connect(&release_, &QTimer::timeout, this, [this] {
            if (!connection_ || !buttonsDown())
                finish();
        });
    }
    ~XDrag() override { stop(); }

    Status start() override
    {
        if (connection_)
            return connection_->status();
        auto connection = std::make_unique<XConnection>();
        if (const auto state = connection->status(); !state)
            return state;
        const auto *extension = xcb_get_extension_data(connection->get(), &xcb_xfixes_id);
        if (!extension || !extension->present)
            return {Code::Unsupported, QStringLiteral("XFixes selection notifications are unavailable")};
        const auto version = reply(xcb_xfixes_query_version_reply(connection->get(),
                xcb_xfixes_query_version(connection->get(), 1, 0), nullptr));
        if (!version || version->major_version < 1)
            return {Code::Unsupported, QStringLiteral("XFixes version 1 is required")};
        eventBase_ = extension->first_event;
        selection_ = connection->atom("XdndSelection");
        const auto selected = connection->checked(xcb_xfixes_select_selection_input_checked(
                connection->get(), connection->root(), selection_,
                XCB_XFIXES_SELECTION_EVENT_MASK_SET_SELECTION_OWNER
                | XCB_XFIXES_SELECTION_EVENT_MASK_SELECTION_WINDOW_DESTROY
                | XCB_XFIXES_SELECTION_EVENT_MASK_SELECTION_CLIENT_CLOSE));
        if (!selected)
            return selected;
        const auto watched = connection->select(connection->root(),
                XCB_EVENT_MASK_PROPERTY_CHANGE | XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY);
        if (!watched)
            return watched;
        connection_ = std::move(connection);
        connection_->event = [this](const xcb_generic_event_t *event) { handle(event); };
        fullscreenKnown_ = false;
        updateFullscreen();
        xcb_flush(connection_->get());
        return {};
    }

    void stop() override
    {
        release_.stop();
        dragging_ = false;
        dragOwner_ = XCB_NONE;
        activeWindow_ = XCB_NONE;
        connection_.reset();
    }

    bool popupStillActive() const
    {
        if (!connection_ || !dragging_ || !dragOwner_)
            return false;
        const auto owner = reply(xcb_get_selection_owner_reply(connection_->get(),
                xcb_get_selection_owner(connection_->get(), selection_), nullptr));
        connection_->scheduleDrain();
        if (!owner || owner->owner != dragOwner_)
            return false;
        // Qt may retain the selection after release; a popup needs a live drag button.
        const auto pointer = reply(xcb_query_pointer_reply(connection_->get(),
                xcb_query_pointer(connection_->get(), connection_->root()), nullptr));
        return pointer && (pointer->mask & (XCB_BUTTON_MASK_1 | XCB_BUTTON_MASK_2 | XCB_BUTTON_MASK_3));
    }

private:
    bool buttonsDown()
    {
        const auto pointer = reply(xcb_query_pointer_reply(connection_->get(),
                xcb_query_pointer(connection_->get(), connection_->root()), nullptr));
        return pointer && (pointer->mask & (XCB_BUTTON_MASK_1 | XCB_BUTTON_MASK_2 | XCB_BUTTON_MASK_3
                                          | XCB_BUTTON_MASK_4 | XCB_BUTTON_MASK_5));
    }
    void begin(xcb_window_t owner)
    {
        finish();
        dragging_ = true;
        QStringList mimeTypes;
        const auto types = connection_->property(owner, connection_->atom("XdndTypeList"), XCB_ATOM_ATOM, 256);
        if (types && types->type == XCB_ATOM_ATOM && types->format == 32 && !types->bytes_after) {
            const auto *values = static_cast<const xcb_atom_t *>(xcb_get_property_value(types.get()));
            for (uint32_t i = 0; i < types->value_len; ++i) {
                const auto name = reply(xcb_get_atom_name_reply(connection_->get(),
                        xcb_get_atom_name(connection_->get(), values[i]), nullptr));
                if (name)
                    mimeTypes.append(QString::fromLatin1(xcb_get_atom_name_name(name.get()),
                                                       xcb_get_atom_name_name_length(name.get())));
            }
        }
        if (buttonsDown())
            release_.start();
        QMetaObject::invokeMethod(connection_.get(), [this, owner, mimeTypes] {
            // Admission follows the delivered start, not a replacement still queued behind an end.
            dragOwner_ = owner;
            Q_EMIT dragStarted(mimeTypes);
        }, Qt::QueuedConnection);
    }
    void finish()
    {
        release_.stop();
        dragOwner_ = XCB_NONE;
        if (dragging_) {
            dragging_ = false;
            QMetaObject::invokeMethod(connection_.get(), [this] {
                dragOwner_ = XCB_NONE;
                Q_EMIT dragEnded();
            }, Qt::QueuedConnection);
        }
    }
    void updateFullscreen()
    {
        const auto current = connection_->word(connection_->root(), connection_->atom("_NET_ACTIVE_WINDOW"), XCB_ATOM_WINDOW);
        if (!current)
            return; // No EWMH observation is not evidence that fullscreen is off.
        const auto active = current.value_or(XCB_NONE);
        if (active != activeWindow_) {
            if (activeWindow_)
                connection_->select(activeWindow_, 0);
            activeWindow_ = active;
            if (activeWindow_)
                connection_->select(activeWindow_, XCB_EVENT_MASK_PROPERTY_CHANGE);
        }
        const bool fullscreen = activeWindow_ && connection_->contains(activeWindow_,
                connection_->atom("_NET_WM_STATE"), connection_->atom("_NET_WM_STATE_FULLSCREEN"));
        if (!fullscreenKnown_ || fullscreen != fullscreen_) {
            fullscreen_ = fullscreen;
            fullscreenKnown_ = true;
            QMetaObject::invokeMethod(connection_.get(), [this, fullscreen] {
                Q_EMIT fullscreenChanged(fullscreen);
            }, Qt::QueuedConnection);
        }
    }
    void handle(const xcb_generic_event_t *event)
    {
        if (!event) {
            finish();
            return;
        }
        const uint8_t type = event->response_type & 0x7f;
        if (type == eventBase_ + XCB_XFIXES_SELECTION_NOTIFY) {
            const auto *selection = reinterpret_cast<const xcb_xfixes_selection_notify_event_t *>(event);
            if (selection->selection != selection_)
                return;
            if (selection->owner && selection->subtype == XCB_XFIXES_SELECTION_EVENT_SET_SELECTION_OWNER)
                begin(selection->owner);
            else
                finish();
        } else if (type == XCB_PROPERTY_NOTIFY) {
            const auto *property = reinterpret_cast<const xcb_property_notify_event_t *>(event);
            if ((property->window == connection_->root() && property->atom == connection_->atom("_NET_ACTIVE_WINDOW"))
                    || (property->window == activeWindow_ && property->atom == connection_->atom("_NET_WM_STATE")))
                updateFullscreen();
        } else if (type == XCB_DESTROY_NOTIFY) {
            const auto *destroyed = reinterpret_cast<const xcb_destroy_notify_event_t *>(event);
            if (destroyed->window == activeWindow_)
                updateFullscreen();
        }
    }

    std::unique_ptr<XConnection> connection_;
    QTimer release_;
    xcb_atom_t selection_ = XCB_NONE;
    xcb_window_t dragOwner_ = XCB_NONE;
    xcb_window_t activeWindow_ = XCB_NONE;
    uint8_t eventBase_ = 0;
    bool dragging_ = false;
    bool fullscreen_ = false;
    bool fullscreenKnown_ = false;
};

class XTasks final : public ITaskWindows {
    Q_OBJECT
public:
    XTasks()
    {
        if (connection_.status())
            watchState_ = connection_.select(connection_.root(),
                    XCB_EVENT_MASK_PROPERTY_CHANGE | XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY);
        connection_.event = [this](const xcb_generic_event_t *event) {
            if (!event) {
                ids_.clear();
                Q_EMIT aboveSupportChanged();
                notifyChanged();
                return;
            }
            const uint8_t type = event->response_type & 0x7f;
            if (type == XCB_DESTROY_NOTIFY) {
                const auto *destroyed = reinterpret_cast<const xcb_destroy_notify_event_t *>(event);
                if (destroyed->window == manager_)
                    Q_EMIT aboveSupportChanged();
                if (ids_.remove(destroyed->window))
                    notifyChanged();
            } else if (type == XCB_PROPERTY_NOTIFY) {
                const auto *property = reinterpret_cast<const xcb_property_notify_event_t *>(event);
                if (property->window == connection_.root()
                        && (property->atom == connection_.atom("_NET_SUPPORTED")
                            || property->atom == connection_.atom("_NET_SUPPORTING_WM_CHECK")))
                    Q_EMIT aboveSupportChanged();
                if (property->window == connection_.root() || ids_.contains(property->window))
                    notifyChanged();
            }
        };
    }

    Status list(QList<TaskWindow> &windows) override
    {
        windows.clear();
        auto clients = reply<xcb_get_property_reply_t>(nullptr);
        if (const auto state = clientList(clients); !state)
            return state;
        if (!watchState_)
            return watchState_;
        connection_.drain(); // Invalidate IDs from destruction events buffered by the replies.
        const auto active = connection_.word(connection_.root(), connection_.atom("_NET_ACTIVE_WINDOW"), XCB_ATOM_WINDOW);
        const auto currentDesktop = connection_.word(connection_.root(), connection_.atom("_NET_CURRENT_DESKTOP"),
                                                       XCB_ATOM_CARDINAL);
        QSet<xcb_window_t> alive;
        const auto *values = static_cast<const xcb_window_t *>(xcb_get_property_value(clients.get()));
        for (uint32_t i = 0; i < clients->value_len; ++i) {
            const xcb_window_t window = values[i];
            if (alive.contains(window))
                continue;
            alive.insert(window);
            const auto attributes = reply(xcb_get_window_attributes_reply(connection_.get(),
                    xcb_get_window_attributes(connection_.get(), window), nullptr));
            if (!attributes || attributes->override_redirect || attributes->_class != XCB_WINDOW_CLASS_INPUT_OUTPUT
                    || !listable(window, currentDesktop))
                continue;
            if (!ids_.contains(window)) {
                const auto selected = connection_.select(window,
                        XCB_EVENT_MASK_PROPERTY_CHANGE | XCB_EVENT_MASK_STRUCTURE_NOTIFY);
                if (!selected)
                    continue;
                ids_.insert(window, tokens_.next());
            }
            const QString id = ids_.value(window);
            QString title = connection_.text(window, "_NET_WM_NAME", connection_.atom("UTF8_STRING"), true);
            if (title.isEmpty())
                title = connection_.text(window, "WM_NAME", XCB_ATOM_STRING, false);
            QString appId;
            const auto wmClass = connection_.property(window, XCB_ATOM_WM_CLASS, XCB_ATOM_STRING);
            if (wmClass && wmClass->type == XCB_ATOM_STRING && wmClass->format == 8) {
                const auto *data = static_cast<const char *>(xcb_get_property_value(wmClass.get()));
                const int size = xcb_get_property_value_length(wmClass.get());
                const auto *separator = static_cast<const char *>(std::memchr(data, 0, size_t(size)));
                const char *start = separator && separator + 1 < data + size ? separator + 1 : data;
                const auto *end = static_cast<const char *>(std::memchr(start, 0, size_t(data + size - start)));
                appId = QString::fromLocal8Bit(start, end ? end - start : data + size - start);
            }
            const bool hidden = connection_.contains(window, connection_.atom("_NET_WM_STATE"),
                                                       connection_.atom("_NET_WM_STATE_HIDDEN"));
            const auto wmState = connection_.property(window, connection_.atom("WM_STATE"), connection_.atom("WM_STATE"), 2);
            const bool iconic = wmState && wmState->format == 32 && wmState->value_len >= 1
                    && *static_cast<const uint32_t *>(xcb_get_property_value(wmState.get())) == 3;
            connection_.drain();
            if (ids_.value(window) == id)
                windows.append({id, title, appId, active && *active == window, hidden || iconic});
        }
        for (auto it = ids_.begin(); it != ids_.end();) {
            if (!alive.contains(it.key())) {
                connection_.select(it.key(), 0);
                it = ids_.erase(it);
            } else {
                ++it;
            }
        }
        const auto state = connection_.status();
        if (!state)
            windows.clear();
        return state;
    }

    std::optional<QString> gridHostId(const QWindow &host)
    {
        // Do not create a surface to identify it. A child or transient can also
        // disappear when its owner is iconified; use passive admission for those.
        if (!isX11() || !host.handle() || host.parent() || host.transientParent())
            return std::nullopt;
        const auto xid = static_cast<xcb_window_t>(host.winId());
        if (connection_.word(xid, XCB_ATOM_WM_TRANSIENT_FOR, XCB_ATOM_WINDOW))
            return std::nullopt;
        return ids_.value(xid);
    }

    Status bindDragEscape(const QString &id, GridDrag &drag)
    {
        xcb_window_t target = XCB_NONE;
        if (auto s = resolve(id, target); !s) return s;
        if (!drag.bind(target))
            return {Code::Denied, QStringLiteral("Cannot keep Escape available during the window switch")};
        return {};
    }

    Status activate(const QString &id) override
    {
        if (id.isEmpty())
            return {Code::Invalid, QStringLiteral("A task-window ID is required")};
        if (const auto state = ewmh("_NET_ACTIVE_WINDOW"); !state)
            return state;
        const auto active = connection_.word(connection_.root(), connection_.atom("_NET_ACTIVE_WINDOW"), XCB_ATOM_WINDOW);
        return send(id, connection_.atom("_NET_ACTIVE_WINDOW"), 2, XCB_CURRENT_TIME, active.value_or(XCB_NONE));
    }

    Status setMinimized(const QString &id, bool minimized) override
    {
        if (minimized)
            return send(id, connection_.atom("WM_CHANGE_STATE"), 3, 0, 0);
        // Openbox 3.6.1 event.c treats a MapRequest for an iconic client as
        // client_activate(). Its client_set_wm_state(NormalState) instead
        // calls client_iconify(false) without moving keyboard focus. This
        // NormalState extension is not guaranteed by ICCCM on other WMs.
        const auto check = connection_.atom("_NET_SUPPORTING_WM_CHECK");
        const auto wm = connection_.word(connection_.root(), check, XCB_ATOM_WINDOW);
        if (wm && *wm && connection_.word(*wm, check, XCB_ATOM_WINDOW) == wm &&
            connection_.text(*wm, "_NET_WM_NAME", connection_.atom("UTF8_STRING"), true) == QLatin1String("Openbox"))
            return send(id, connection_.atom("WM_CHANGE_STATE"), 1, 0, 0);
        xcb_window_t window = XCB_NONE;
        if (const auto state = resolve(id, window); !state)
            return state;
        // Request ICCCM deiconification without _NET_ACTIVE_WINDOW. Completion
        // and any focus change still depend on the window manager's map policy.
        return connection_.checked(xcb_map_window_checked(connection_.get(), window));
    }

    Status preview(const QString &id, QWindow &, const QRect &) override
    {
        return id.isEmpty() ? Status{} : Status{Code::Unsupported,
                QStringLiteral("EWMH does not provide a native embedded live preview")};
    }

    bool aboveUnconfirmed() { return !ewmh("_NET_WM_STATE_ABOVE"); }

Q_SIGNALS:
    void aboveSupportChanged();

private:
    Status ewmh(const char *capability)
    {
        if (const auto state = connection_.status(); !state)
            return state;
        const auto check = connection_.atom("_NET_SUPPORTING_WM_CHECK");
        const auto manager = connection_.word(connection_.root(), check, XCB_ATOM_WINDOW);
        manager_ = manager.value_or(XCB_NONE);
        if (!manager || !*manager || connection_.word(*manager, check, XCB_ATOM_WINDOW) != manager)
            return {Code::Unsupported, QStringLiteral("No EWMH window manager is running")};
        if (!connection_.contains(connection_.root(), connection_.atom("_NET_SUPPORTED"), connection_.atom(capability)))
            return {Code::Unsupported, QStringLiteral("The window manager does not advertise %1").arg(QString::fromLatin1(capability))};
        return {};
    }
    Status clientList(XReply<xcb_get_property_reply_t> &clients)
    {
        const auto stacking = ewmh("_NET_CLIENT_LIST_STACKING");
        if (!stacking) {
            if (stacking.code != Code::Unsupported)
                return stacking;
            if (const auto state = ewmh("_NET_CLIENT_LIST"); !state)
                return state;
        }
        // EWMH stacking order is bottom-to-top; admission order is only a fallback.
        const auto name = connection_.atom(stacking ? "_NET_CLIENT_LIST_STACKING" : "_NET_CLIENT_LIST");
        clients = connection_.property(connection_.root(), name, XCB_ATOM_WINDOW, 65536);
        if (!clients || clients->type != XCB_ATOM_WINDOW || clients->format != 32 || clients->bytes_after)
            return {Code::Failed, QStringLiteral("The window manager returned an invalid or oversized client list")};
        return {};
    }
    bool listable(xcb_window_t window, std::optional<uint32_t> currentDesktop)
    {
        if (connection_.word(window, XCB_ATOM_WM_TRANSIENT_FOR, XCB_ATOM_WINDOW))
            return false;
        const auto desktop = connection_.word(window, connection_.atom("_NET_WM_DESKTOP"), XCB_ATOM_CARDINAL);
        if (currentDesktop && desktop && *desktop != 0xffffffffu && desktop != currentDesktop)
            return false;
        if (connection_.contains(window, connection_.atom("_NET_WM_STATE"), connection_.atom("_NET_WM_STATE_SKIP_TASKBAR")))
            return false;
        const auto types = connection_.property(window, connection_.atom("_NET_WM_WINDOW_TYPE"), XCB_ATOM_ATOM);
        if (!types)
            return false;
        if (types->type == XCB_ATOM_NONE)
            return true; // ICCCM non-transient windows default to normal.
        if (types->format != 32 || types->type != XCB_ATOM_ATOM || types->bytes_after)
            return false;
        static const char *excluded[] = {"_NET_WM_WINDOW_TYPE_DESKTOP", "_NET_WM_WINDOW_TYPE_DOCK",
            "_NET_WM_WINDOW_TYPE_DIALOG", "_NET_WM_WINDOW_TYPE_UTILITY", "_NET_WM_WINDOW_TYPE_TOOLBAR",
            "_NET_WM_WINDOW_TYPE_SPLASH", "_NET_WM_WINDOW_TYPE_TOOLTIP", "_NET_WM_WINDOW_TYPE_NOTIFICATION",
            "_NET_WM_WINDOW_TYPE_MENU", "_NET_WM_WINDOW_TYPE_DROPDOWN_MENU", "_NET_WM_WINDOW_TYPE_POPUP_MENU",
            "_NET_WM_WINDOW_TYPE_COMBO", "_NET_WM_WINDOW_TYPE_DND"};
        const auto *values = static_cast<const xcb_atom_t *>(xcb_get_property_value(types.get()));
        for (const auto *name : excluded) {
            const auto excludedAtom = connection_.atom(name);
            if (std::find(values, values + types->value_len, excludedAtom) != values + types->value_len)
                return false;
        }
        const auto normal = connection_.atom("_NET_WM_WINDOW_TYPE_NORMAL");
        return !types->value_len || std::find(values, values + types->value_len, normal) != values + types->value_len;
    }
    Status resolve(const QString &id, xcb_window_t &window)
    {
        if (id.isEmpty())
            return {Code::Invalid, QStringLiteral("A task-window ID is required")};
        auto clients = reply<xcb_get_property_reply_t>(nullptr);
        if (const auto state = clientList(clients); !state)
            return state;
        connection_.drain();
        xcb_window_t candidate = XCB_NONE;
        for (auto it = ids_.cbegin(); it != ids_.cend(); ++it) {
            if (it.value() == id) {
                candidate = it.key();
                break;
            }
        }
        const auto *values = static_cast<const xcb_window_t *>(xcb_get_property_value(clients.get()));
        if (candidate != XCB_NONE && std::find(values, values + clients->value_len, candidate) != values + clients->value_len) {
            const auto attributes = reply(xcb_get_window_attributes_reply(connection_.get(),
                    xcb_get_window_attributes(connection_.get(), candidate), nullptr));
            const auto currentDesktop = connection_.word(connection_.root(), connection_.atom("_NET_CURRENT_DESKTOP"),
                                                           XCB_ATOM_CARDINAL);
            const bool eligible = attributes && !attributes->override_redirect
                    && attributes->_class == XCB_WINDOW_CLASS_INPUT_OUTPUT && listable(candidate, currentDesktop);
            // The attribute/property replies can buffer a destruction (including
            // XID reuse). Never carry its old opaque ID through to a request.
            connection_.drain();
            if (eligible && ids_.value(candidate) == id) {
                window = candidate;
                return {};
            }
        }
        if (const auto state = connection_.status(); !state)
            return state;
        return {Code::NotFound, QStringLiteral("The task window no longer exists")};
    }
    Status send(const QString &id, xcb_atom_t type, uint32_t a, uint32_t b, uint32_t c)
    {
        xcb_window_t window = XCB_NONE;
        if (const auto state = resolve(id, window); !state)
            return state;
        xcb_client_message_event_t message{};
        message.response_type = XCB_CLIENT_MESSAGE;
        message.window = window;
        message.type = type;
        message.format = 32;
        message.data.data32[0] = a;
        message.data.data32[1] = b;
        message.data.data32[2] = c;
        // Checked delivery acknowledges the X server, not the WM's action.
        return connection_.checked(xcb_send_event_checked(connection_.get(), false, connection_.root(),
                XCB_EVENT_MASK_SUBSTRUCTURE_REDIRECT | XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY,
                reinterpret_cast<const char *>(&message)));
    }
    void notifyChanged()
    {
        if (changeQueued_)
            return;
        changeQueued_ = true;
        QMetaObject::invokeMethod(this, [this] {
            changeQueued_ = false;
            Q_EMIT windowsChanged();
        }, Qt::QueuedConnection);
    }
    TaskIds tokens_{u"x11"};
    XConnection connection_;
    xcb_window_t manager_ = XCB_NONE;
    Status watchState_;
    QHash<xcb_window_t, QString> ids_;
    bool changeQueued_ = false;
};

class XOverlay final : public NativeOverlay {
public:
    explicit XOverlay(QWindow &window) : window_(&window), flags_(window.flags()), geometry_(window.geometry()) {}
    ~XOverlay() override
    {
        hide();
        if (configured_ && window_) {
            window_->setFlags(flags_);
            window_->setGeometry(geometry_);
        }
    }
    Status prepare(const QRect &geometry) override
    {
        if (!window_ || window_->parent() || !geometry.isValid())
            return {Code::Invalid, QStringLiteral("An overlay requires a top-level window and valid geometry")};
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        if (!native || !native->connection())
            return {Code::Unsupported, QStringLiteral("Qt does not expose an X11 window connection")};
        auto *connection = native->connection();
        if (!configured_) {
            if (window_->isVisible())
                return {Code::Invalid, QStringLiteral("The overlay window must initially be hidden")};
            auto flags = flags_ & ~Qt::WindowType_Mask & ~Qt::WindowStaysOnBottomHint;
            window_->setFlags(flags | Qt::Tool | Qt::FramelessWindowHint
                              | Qt::WindowDoesNotAcceptFocus | Qt::BypassWindowManagerHint);
            configured_ = true;
        }
        window_->setGeometry(geometry);
        window_->create();
        const auto id = xcb_window_t(window_->winId());
        std::array<uint32_t, 9> hints{};
        const auto previous = reply(xcb_get_property_reply(connection,
                xcb_get_property(connection, false, id, XCB_ATOM_WM_HINTS, XCB_ATOM_WM_HINTS, 0, 9), nullptr));
        if (previous && previous->format == 32 && previous->value_len == hints.size())
            std::memcpy(hints.data(), xcb_get_property_value(previous.get()), sizeof(hints));
        hints[0] |= 1; // ICCCM InputHint
        hints[1] = 0;
        const auto inputError = reply(xcb_request_check(connection, xcb_change_property_checked(connection,
                XCB_PROP_MODE_REPLACE, id, XCB_ATOM_WM_HINTS, XCB_ATOM_WM_HINTS, 32, hints.size(), hints.data())));
        const char name[] = "_NET_WM_USER_TIME";
        const auto timeAtom = reply(xcb_intern_atom_reply(connection,
                xcb_intern_atom(connection, false, sizeof(name) - 1, name), nullptr));
        if (inputError || !timeAtom)
            return {Code::Failed, QStringLiteral("Cannot install no-focus overlay hints")};
        const uint32_t neverActivate = 0;
        const auto timeError = reply(xcb_request_check(connection, xcb_change_property_checked(connection,
                XCB_PROP_MODE_REPLACE, id, timeAtom->atom, XCB_ATOM_CARDINAL, 32, 1, &neverActivate)));
        if (timeError || xcb_connection_has_error(connection))
            return {Code::Failed, QStringLiteral("Cannot suppress overlay activation")};
        return {};
    }
    Status show(const QRect &) override
    {
        if (!window_ || !configured_)
            return {Code::Invalid, QStringLiteral("The overlay has not been prepared")};
        shown_ = true;
        window_->raise();
        window_->show();
        return {};
    }
    void hide() override
    {
        const bool wasShown = shown_;
        shown_ = false;
        if (wasShown && window_)
            window_->hide();
    }
private:
    QPointer<QWindow> window_;
    Qt::WindowFlags flags_;
    QRect geometry_;
    bool configured_ = false;
    bool shown_ = false;
};
} // namespace

std::unique_ptr<IDragWatcher> x11Drag() { return std::make_unique<XDrag>(); }
bool x11DragPopupStillActive(const IDragWatcher &watcher)
{
    const auto *native = dynamic_cast<const XDrag *>(&watcher);
    return native && native->popupStillActive();
}
std::unique_ptr<ITaskWindows> x11Tasks() { return std::make_unique<XTasks>(); }
std::optional<QString> x11GridHostId(ITaskWindows &tasks, const QWindow &host)
{
    if (auto *native = dynamic_cast<XTasks *>(&tasks)) return native->gridHostId(host);
    return std::nullopt;
}
Status prepareGridDragSelection(ITaskWindows &tasks, QWindow *host, const QString &id)
{
    if (!localDrag || !host || localDrag->source != host) return {};
    auto *native = dynamic_cast<XTasks *>(&tasks);
    if (!native) return {};
    const auto result = native->bindDragEscape(id, *localDrag);
    if (!result) QDrag::cancel();
    return result;
}
std::unique_ptr<NativeOverlay> x11Overlay(QWindow &window) { return std::make_unique<XOverlay>(window); }
} // namespace gxde::platform::linuxportal

bool gxde::platform::manualPortalAboveUnconfirmed(ITaskWindows &tasks)
{
    auto *native = dynamic_cast<linuxportal::XTasks *>(&tasks);
    return native && native->aboveUnconfirmed();
}

QMetaObject::Connection gxde::platform::observeManualPortalAbove(ITaskWindows &tasks, QObject &context,
                                                               std::function<void()> changed)
{
    auto *native = dynamic_cast<linuxportal::XTasks *>(&tasks);
    if (!native) return {};
    return QObject::connect(native, &linuxportal::XTasks::aboveSupportChanged, &context,
                            std::move(changed), Qt::QueuedConnection);
}

QMimeData *gxde::platform::createGridTextMimeData()
{
    return linuxportal::isWayland() ? new linuxportal::GridTextMimeData : new QMimeData;
}

bool gxde::platform::deferWindowGridFocus(ITaskWindows &tasks, QWindow *host, const QString &id,
                                          std::function<void(bool)> finished)
{
#ifdef GXDE_PORTAL_WAYLAND
    auto *gesture = linuxportal::localDrag;
    if (!host || !gesture || !gesture->text || gesture->source != host || gesture->finished || !host->isActive()
        || !linuxportal::needsLocalDropFocus(tasks)) return false;

    // wl_data_source does not identify the receiving surface. Never redirect
    // keys to a chosen tile if another expanded window could have taken the drop.
    const auto uniquePair = [backend = QPointer<ITaskWindows>(&tasks), id]() -> QString {
        QList<TaskWindow> live;
        if (!backend || !backend->list(live)) return {};
        QString source;
        bool target = false;
        for (const auto &w : std::as_const(live)) {
            if (w.minimized) continue;
            if (w.id == id && !w.active) target = true;
            else if (w.active && source.isEmpty()) source = w.id;
            else return {};
        }
        return target ? source : QString{};
    };
    const auto source = uniquePair();
    if (source.isEmpty() || !tasks.activate(id)) return false;
    gesture->text->requested = false;
    gesture->finished = [window = QPointer<QWindow>(host), source, uniquePair,
                         finished = std::move(finished)](bool copied) {
        finished(copied && window && window->isActive() && uniquePair() == source);
    };
    return true;
#else
    Q_UNUSED(tasks); Q_UNUSED(host); Q_UNUSED(id); Q_UNUSED(finished);
    return false;
#endif
}

Qt::DropAction gxde::platform::execWindowGridDrag(QDrag &drag, Qt::DropActions actions, Qt::DropAction preferred)
{
    linuxportal::GridDrag current(drag);
    QScopedValueRollback guard(linuxportal::localDrag, &current);
    QPointer<QDrag> alive(&drag);
    const auto result = drag.exec(actions, preferred);
    if (current.finished)
        current.finished(result == Qt::CopyAction && alive && !alive->target()
                         && current.text && current.text->requested);
    return result;
}

#include "x11.moc"
