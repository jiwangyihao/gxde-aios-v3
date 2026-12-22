#include "native.h"
#include <gxde_portal/foreground_fullscreen.h>

#include "gxde-drop-focus-v1-client-protocol.h"
#include "treeland-dde-shell-v1-client-protocol.h"
#include "wlr-foreign-toplevel-management-unstable-v1-client-protocol.h"
#include <QElapsedTimer>
#include <QHash>
#include <QPointer>
#include <QScreen>
#include <QSet>
#include <QSocketNotifier>
#include <wayland-client.h>
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <functional>
#include <map>
#include <poll.h>
#ifdef GXDE_PORTAL_LAYERSHELL
#include <LayerShellQt/Window>
#endif

namespace gxde::platform::linuxportal {
namespace {
class WaylandConnection final : public QObject {
public:
    struct Global { QByteArray interface; uint32_t version; };
    WaylandConnection()
    {
        display_ = wl_display_connect(nullptr);
        if (!display_) {
            state_ = {errno == EACCES ? Code::Denied : Code::Failed,
                      QStringLiteral("Cannot connect to the Wayland compositor")};
            return;
        }
        registry_ = wl_display_get_registry(display_);
        static const wl_registry_listener listener = {
            [](void *data, wl_registry *, uint32_t name, const char *interface, uint32_t version) {
                auto *self = static_cast<WaylandConnection *>(data);
                self->globals.insert(name, {QByteArray(interface), version});
                if (self->added)
                    self->added(name, self->globals.value(name));
            },
            [](void *data, wl_registry *, uint32_t name) {
                auto *self = static_cast<WaylandConnection *>(data);
                self->globals.remove(name);
                if (self->removed)
                    self->removed(name);
            }
        };
        wl_registry_add_listener(registry_, &listener, this);
        readable_ = std::make_unique<QSocketNotifier>(wl_display_get_fd(display_), QSocketNotifier::Read);
        writable_ = std::make_unique<QSocketNotifier>(wl_display_get_fd(display_), QSocketNotifier::Write);
        writable_->setEnabled(false);
        connect(readable_.get(), &QSocketNotifier::activated, this, [this] { dispatch(); });
        connect(writable_.get(), &QSocketNotifier::activated, this, [this] { flush(); });
    }
    ~WaylandConnection() override
    {
        readable_.reset();
        writable_.reset();
        if (registry_)
            wl_registry_destroy(registry_);
        if (display_)
            wl_display_disconnect(display_);
    }
    wl_registry *registry() const { return registry_; }
    Status status() const { return state_; }
    QHash<uint32_t, Global> globals;
    std::function<void(uint32_t, const Global &)> added;
    std::function<void(uint32_t)> removed;
    std::function<void()> failed;

    Status flush()
    {
        if (!state_)
            return state_;
        const int result = wl_display_flush(display_);
        const bool backpressure = result < 0 && errno == EAGAIN;
        writable_->setEnabled(backpressure);
        if (result < 0 && !backpressure)
            fail(QStringLiteral("The Wayland connection was closed"));
        return state_;
    }

    // This private connection is never read by Qt's Wayland event thread. The
    // initial registry/handle snapshots have a deadline instead of roundtrip().
    Status synchronize()
    {
        if (!state_)
            return state_;
        bool done = false;
        wl_callback *callback = wl_display_sync(display_);
        static const wl_callback_listener listener = {
            [](void *data, wl_callback *, uint32_t) { *static_cast<bool *>(data) = true; }
        };
        wl_callback_add_listener(callback, &listener, &done);
        QElapsedTimer elapsed;
        elapsed.start();
        while (!done && state_) {
            if (wl_display_dispatch_pending(display_) < 0) {
                fail(QStringLiteral("Invalid Wayland protocol event"));
                break;
            }
            if (done)
                break;
            if (elapsed.elapsed() >= 500) {
                fail(QStringLiteral("The compositor did not answer within 500 ms"));
                break;
            }
            if (wl_display_prepare_read(display_) != 0)
                continue;
            const int sent = wl_display_flush(display_);
            if (sent < 0 && errno != EAGAIN) {
                wl_display_cancel_read(display_);
                fail(QStringLiteral("Cannot send the Wayland synchronization request"));
                break;
            }
            pollfd fd{wl_display_get_fd(display_), short(POLLIN | (sent < 0 ? POLLOUT : 0)), 0};
            const int polled = ::poll(&fd, 1, std::max(0, int(500 - elapsed.elapsed())));
            if (polled > 0 && (fd.revents & POLLIN)) {
                if (wl_display_read_events(display_) < 0)
                    fail(QStringLiteral("Cannot read Wayland events"));
            } else {
                wl_display_cancel_read(display_);
                if (polled < 0 && errno != EINTR)
                    fail(QStringLiteral("Cannot wait for the Wayland compositor"));
                else if (polled > 0 && (fd.revents & (POLLERR | POLLHUP | POLLNVAL)))
                    fail(QStringLiteral("The Wayland compositor disconnected"));
            }
        }
        wl_callback_destroy(callback);
        if (state_)
            flush();
        return state_;
    }
private:
    void dispatch()
    {
        if (!state_)
            return;
        while (wl_display_prepare_read(display_) != 0) {
            if (wl_display_dispatch_pending(display_) < 0) {
                fail(QStringLiteral("Invalid Wayland protocol event"));
                return;
            }
        }
        pollfd fd{wl_display_get_fd(display_), POLLIN, 0};
        if (::poll(&fd, 1, 0) > 0 && (fd.revents & POLLIN)) {
            if (wl_display_read_events(display_) < 0) {
                fail(QStringLiteral("Cannot read Wayland events"));
                return;
            }
        } else {
            wl_display_cancel_read(display_);
            if (fd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
                fail(QStringLiteral("The Wayland compositor disconnected"));
                return;
            }
        }
        if (wl_display_dispatch_pending(display_) < 0) {
            fail(QStringLiteral("Invalid Wayland protocol event"));
            return;
        }
        flush();
    }
    void fail(const QString &message)
    {
        state_ = {Code::Failed, message};
        if (readable_)
            readable_->setEnabled(false);
        if (writable_)
            writable_->setEnabled(false);
        if (failed)
            failed();
    }
    wl_display *display_ = nullptr;
    wl_registry *registry_ = nullptr;
    std::unique_ptr<QSocketNotifier> readable_;
    std::unique_ptr<QSocketNotifier> writable_;
    Status state_;
};

wl_seat *bindSeat(WaylandConnection &connection, uint32_t name, uint32_t version)
{
    auto *seat = static_cast<wl_seat *>(wl_registry_bind(connection.registry(), name,
                                                       &wl_seat_interface, std::min(version, 2u)));
    static const wl_seat_listener listener = {
        [](void *, wl_seat *, uint32_t) {},
        [](void *, wl_seat *, const char *) {}
    };
    wl_seat_add_listener(seat, &listener, nullptr);
    return seat;
}

class WaylandTasks final : public ITaskWindows {
    struct Snapshot : TaskWindow { bool fullscreen = false; };
    struct Toplevel {
        WaylandTasks *owner;
        zwlr_foreign_toplevel_handle_v1 *handle;
        Snapshot pending, published;
        bool complete = false;
    };
public:
    WaylandTasks()
    {
        connection_.added = [this](uint32_t name, const WaylandConnection::Global &global) { add(name, global); };
        connection_.removed = [this](uint32_t name) {
            const auto seat = seats_.find(name);
            if (seat != seats_.end()) {
                wl_seat_destroy(seat->second);
                seats_.erase(seat);
            }
            if (name == managerName_) {
                clear();
                if (manager_)
                    zwlr_foreign_toplevel_manager_v1_destroy(manager_);
                manager_ = nullptr;
                managerName_ = 0;
                notifyChanged();
            }
        };
        connection_.failed = [this] {
            clear();
            notifyChanged();
        };
        if (connection_.synchronize())
            connection_.synchronize();
    }
    bool hasDropObserver() const { return observerName_ && connection_.globals.contains(observerName_); }
    DropGrant dropGrant(const QString &id) const {
        if (pendingId_ != id) return DropGrant::None;
        return gxde_drop_focus_v1_get_version(observer_) >= 2 ? DropGrant::Gesture : DropGrant::Bounded;
    }
    void revokeDrop(const QString &id)
    {
        if (!observer_ || requestedId_ != id) return;
        gxde_drop_focus_v1_destroy(observer_);
        observer_ = nullptr;
        pendingId_.clear();
        connection_.flush();
    }
    ~WaylandTasks() override
    {
        connection_.failed = {};
        if (observer_) gxde_drop_focus_v1_destroy(observer_);
        clear();
        for (const auto &seat : seats_)
            wl_seat_destroy(seat.second);
        if (manager_) {
            zwlr_foreign_toplevel_manager_v1_stop(manager_);
            zwlr_foreign_toplevel_manager_v1_destroy(manager_);
        }
    }

    std::optional<bool> foregroundFullscreen() const
    {
        if (!manager_ || !connection_.status() || zwlr_foreign_toplevel_manager_v1_get_version(manager_) < 2)
            return std::nullopt; // v1 reports activation but cannot report fullscreen.
        std::optional<bool> result;
        for (const auto &entry : toplevels_) {
            const auto &top = *entry.second;
            if (!top.complete || !top.published.active)
                continue;
            if (result.has_value())
                return std::nullopt; // No unique foreground handle.
            result = top.published.fullscreen;
        }
        return result;
    }

    Status list(QList<TaskWindow> &windows) override
    {
        windows.clear();
        if (const auto result = status(); !result)
            return result;
        for (const auto &entry : toplevels_) {
            if (entry.second->complete)
                windows.append(entry.second->published);
        }
        return {};
    }
    Status activate(const QString &id) override
    {
        if (const auto result = status(); !result)
            return result;
        auto *window = find(id);
        if (!window)
            return {Code::NotFound, QStringLiteral("The Wayland task window no longer exists")};
        if (seats_.size() != 1)
            return {Code::Unsupported, QStringLiteral("Activation requires one unambiguous compositor seat")};
        revokeDrop(requestedId_);
        zwlr_foreign_toplevel_handle_v1_activate(window->handle, seats_.begin()->second);
        if (hasDropObserver()) {
            observer_ = static_cast<gxde_drop_focus_v1 *>(wl_registry_bind(connection_.registry(),
                observerName_, &gxde_drop_focus_v1_interface, std::min(connection_.globals.value(observerName_).version, 2u)));
            static const gxde_drop_focus_v1_listener listener = {
                [](void *data, gxde_drop_focus_v1 *) {
                    auto *self = static_cast<WaylandTasks *>(data);
                    self->pendingId_ = self->requestedId_;
                    self->notifyChanged();
                },
                [](void *data, gxde_drop_focus_v1 *observer) {
                    auto *self = static_cast<WaylandTasks *>(data);
                    self->pendingId_.clear();
                    self->observer_ = nullptr;
                    gxde_drop_focus_v1_destroy(observer);
                    self->notifyChanged();
                }
            };
            requestedId_ = id;
            gxde_drop_focus_v1_add_listener(observer_, &listener, this);
            gxde_drop_focus_v1_watch(observer_, wl_proxy_get_id(reinterpret_cast<wl_proxy *>(window->handle)));
        }
        return connection_.flush();
    }
    Status setMinimized(const QString &id, bool minimized) override
    {
        if (const auto result = status(); !result)
            return result;
        auto *window = find(id);
        if (!window)
            return {Code::NotFound, QStringLiteral("The Wayland task window no longer exists")};
        if (minimized)
            zwlr_foreign_toplevel_handle_v1_set_minimized(window->handle);
        else
            zwlr_foreign_toplevel_handle_v1_unset_minimized(window->handle);
        return connection_.flush();
    }
    Status preview(const QString &id, QWindow &, const QRect &) override
    {
        // set_rectangle is a minimize-animation hint, not a live-preview API.
        return id.isEmpty() ? Status{} : Status{Code::Unsupported,
                QStringLiteral("wlr-foreign-toplevel does not provide native live previews")};
    }

private:
    Status status() const
    {
        if (const auto result = connection_.status(); !result)
            return result;
        if (revoked_)
            return {Code::Denied, QStringLiteral("The compositor revoked foreign-toplevel management")};
        if (!manager_)
            return {Code::Unsupported, QStringLiteral("The compositor does not advertise wlr-foreign-toplevel-management")};
        return {};
    }
    void add(uint32_t name, const WaylandConnection::Global &global)
    {
        if (global.interface == gxde_drop_focus_v1_interface.name)
            observerName_ = name;
        if (global.interface == "wl_seat") {
            seats_.emplace(name, bindSeat(connection_, name, global.version));
        } else if (global.interface == "zwlr_foreign_toplevel_manager_v1" && !manager_ && !revoked_) {
            manager_ = static_cast<zwlr_foreign_toplevel_manager_v1 *>(wl_registry_bind(connection_.registry(),
                    name, &zwlr_foreign_toplevel_manager_v1_interface, std::min(global.version, 3u)));
            managerName_ = name;
            static const zwlr_foreign_toplevel_manager_v1_listener listener = {
                [](void *data, zwlr_foreign_toplevel_manager_v1 *, zwlr_foreign_toplevel_handle_v1 *handle) {
                    static_cast<WaylandTasks *>(data)->addToplevel(handle);
                },
                [](void *data, zwlr_foreign_toplevel_manager_v1 *manager) {
                    auto *self = static_cast<WaylandTasks *>(data);
                    self->clear();
                    zwlr_foreign_toplevel_manager_v1_destroy(manager);
                    self->manager_ = nullptr;
                    self->revoked_ = true;
                    self->notifyChanged();
                }
            };
            zwlr_foreign_toplevel_manager_v1_add_listener(manager_, &listener, this);
        }
    }
    void addToplevel(zwlr_foreign_toplevel_handle_v1 *handle)
    {
        auto entry = std::make_unique<Toplevel>();
        entry->owner = this;
        entry->handle = handle;
        entry->pending.id = tokens_.next();
        static const zwlr_foreign_toplevel_handle_v1_listener listener = {
            [](void *data, zwlr_foreign_toplevel_handle_v1 *, const char *title) {
                static_cast<Toplevel *>(data)->pending.title = QString::fromUtf8(title);
            },
            [](void *data, zwlr_foreign_toplevel_handle_v1 *, const char *appId) {
                static_cast<Toplevel *>(data)->pending.appId = QString::fromUtf8(appId);
            },
            [](void *, zwlr_foreign_toplevel_handle_v1 *, wl_output *) {},
            [](void *, zwlr_foreign_toplevel_handle_v1 *, wl_output *) {},
            [](void *data, zwlr_foreign_toplevel_handle_v1 *, wl_array *states) {
                auto &window = static_cast<Toplevel *>(data)->pending;
                window.active = false;
                window.minimized = false;
                window.fullscreen = false;
                const auto *bytes = static_cast<const unsigned char *>(states->data);
                for (size_t i = 0; i + sizeof(uint32_t) <= states->size; i += sizeof(uint32_t)) {
                    uint32_t state;
                    std::memcpy(&state, bytes + i, sizeof(state));
                    window.active |= state == ZWLR_FOREIGN_TOPLEVEL_HANDLE_V1_STATE_ACTIVATED;
                    window.minimized |= state == ZWLR_FOREIGN_TOPLEVEL_HANDLE_V1_STATE_MINIMIZED;
                    window.fullscreen |= state == ZWLR_FOREIGN_TOPLEVEL_HANDLE_V1_STATE_FULLSCREEN;
                }
            },
            [](void *data, zwlr_foreign_toplevel_handle_v1 *) {
                auto *entry = static_cast<Toplevel *>(data);
                entry->published = entry->pending;
                entry->complete = true;
                entry->owner->notifyChanged();
            },
            [](void *data, zwlr_foreign_toplevel_handle_v1 *handle) {
                auto *self = static_cast<Toplevel *>(data)->owner;
                zwlr_foreign_toplevel_handle_v1_destroy(handle);
                self->toplevels_.erase(handle);
                self->notifyChanged();
            },
            [](void *, zwlr_foreign_toplevel_handle_v1 *, zwlr_foreign_toplevel_handle_v1 *) {}
        };
        zwlr_foreign_toplevel_handle_v1_add_listener(handle, &listener, entry.get());
        toplevels_.emplace(handle, std::move(entry));
    }
    Toplevel *find(const QString &id) const
    {
        for (const auto &entry : toplevels_) {
            if (entry.second->complete && entry.second->published.id == id)
                return entry.second.get();
        }
        return nullptr;
    }
    void clear()
    {
        for (const auto &entry : toplevels_)
            zwlr_foreign_toplevel_handle_v1_destroy(entry.first);
        toplevels_.clear();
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
    WaylandConnection connection_;
    uint32_t observerName_ = 0;
    gxde_drop_focus_v1 *observer_ = nullptr;
    QString requestedId_, pendingId_;
    zwlr_foreign_toplevel_manager_v1 *manager_ = nullptr;
    uint32_t managerName_ = 0;
    std::map<uint32_t, wl_seat *> seats_;
    std::map<zwlr_foreign_toplevel_handle_v1 *, std::unique_ptr<Toplevel>> toplevels_;
    TaskIds tokens_{u"wayland"};
    bool revoked_ = false;
    bool changeQueued_ = false;
};

class WaylandDrag final : public IDragWatcher {
    struct Seat {
        WaylandDrag *owner;
        uint32_t name;
        wl_seat *seat;
        treeland_dde_active_v1 *active = nullptr;
    };
public:
    ~WaylandDrag() override { stop(); }
    Status start() override
    {
        if (!connection_) {
            connection_ = std::make_unique<WaylandConnection>();
            connection_->added = [this](uint32_t name, const WaylandConnection::Global &global) { add(name, global); };
            connection_->removed = [this](uint32_t name) { remove(name); };
            connection_->failed = [this] {
                const bool wasDragging = !dragging_.isEmpty();
                dragging_.clear();
                if (wasDragging)
                    notify(false);
            };
            if (connection_->synchronize())
                connection_->synchronize();
        }
        if (const auto result = connection_->status(); !result)
            return result;
        if (!manager_ || seats_.empty())
            return {Code::Unsupported, QStringLiteral("The compositor does not expose Treeland drag monitoring and a seat")};
        return {Code::Ok, QStringLiteral("Compositor drag lifecycle only; MIME, drop acceptance and fullscreen require org.gxde.Portal")};
    }
    void stop() override
    {
        dragging_.clear();
        for (auto &entry : seats_) {
            if (entry.second->active)
                treeland_dde_active_v1_destroy(entry.second->active);
            wl_seat_destroy(entry.second->seat);
        }
        seats_.clear();
        if (manager_)
            treeland_dde_shell_manager_v1_destroy(manager_);
        manager_ = nullptr;
        managerName_ = 0;
        connection_.reset();
    }
private:
    void notify(bool starting)
    {
        QMetaObject::invokeMethod(connection_.get(), [this, starting] {
            if (starting)
                Q_EMIT dragStarted({});
            else
                Q_EMIT dragEnded();
        }, Qt::QueuedConnection);
    }
    void add(uint32_t name, const WaylandConnection::Global &global)
    {
        if (global.interface == "wl_seat") {
            auto seat = std::make_unique<Seat>();
            seat->owner = this;
            seat->name = name;
            seat->seat = bindSeat(*connection_, name, global.version);
            seats_.emplace(name, std::move(seat));
        } else if (global.interface == "treeland_dde_shell_manager_v1" && !manager_) {
            // Version 1 is the original, complete contract. The licensed XML's
            // unused v2 tail is intentionally not negotiated.
            manager_ = static_cast<treeland_dde_shell_manager_v1 *>(wl_registry_bind(connection_->registry(),
                    name, &treeland_dde_shell_manager_v1_interface, 1));
            managerName_ = name;
        }
        if (!manager_)
            return;
        static const treeland_dde_active_v1_listener listener = {
            [](void *, treeland_dde_active_v1 *, uint32_t) {},
            [](void *, treeland_dde_active_v1 *, uint32_t) {},
            [](void *data, treeland_dde_active_v1 *) {
                auto *seat = static_cast<Seat *>(data);
                const bool first = seat->owner->dragging_.isEmpty();
                seat->owner->dragging_.insert(seat->name);
                if (first)
                    seat->owner->notify(true);
            },
            [](void *data, treeland_dde_active_v1 *) {
                auto *seat = static_cast<Seat *>(data);
                if (seat->owner->dragging_.remove(seat->name) && seat->owner->dragging_.isEmpty())
                    seat->owner->notify(false);
            }
        };
        for (auto &entry : seats_) {
            auto &seat = *entry.second;
            if (!seat.active) {
                seat.active = treeland_dde_shell_manager_v1_get_treeland_dde_active(manager_, seat.seat);
                treeland_dde_active_v1_add_listener(seat.active, &listener, &seat);
            }
        }
        connection_->flush();
    }
    void remove(uint32_t name)
    {
        const bool wasDragging = !dragging_.isEmpty();
        const auto seat = seats_.find(name);
        if (seat != seats_.end()) {
            if (seat->second->active)
                treeland_dde_active_v1_destroy(seat->second->active);
            wl_seat_destroy(seat->second->seat);
            seats_.erase(seat);
            dragging_.remove(name);
        }
        if (name == managerName_) {
            for (auto &entry : seats_) {
                if (entry.second->active)
                    treeland_dde_active_v1_destroy(entry.second->active);
                entry.second->active = nullptr;
            }
            treeland_dde_shell_manager_v1_destroy(manager_);
            manager_ = nullptr;
            managerName_ = 0;
            dragging_.clear();
        }
        if (wasDragging && dragging_.isEmpty())
            notify(false);
    }
    std::unique_ptr<WaylandConnection> connection_;
    treeland_dde_shell_manager_v1 *manager_ = nullptr;
    uint32_t managerName_ = 0;
    std::map<uint32_t, std::unique_ptr<Seat>> seats_;
    QSet<uint32_t> dragging_;
};

#ifdef GXDE_PORTAL_LAYERSHELL
// Registry visibility is per client. A second connection can have privileges
// that Qt's connection does not, so only observe the display owning the QWindow.
class QtLayerGrant final {
public:
    QtLayerGrant()
    {
#if QT_CONFIG(wayland)
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QWaylandApplication>();
        display_ = native ? native->display() : nullptr;
#endif
        if (!display_)
            return;
        queue_ = wl_display_create_queue(display_);
        if (!queue_)
            return;
        wrapper_ = static_cast<wl_display *>(wl_proxy_create_wrapper(display_));
        if (!wrapper_)
            return;
        // Assign the queue before creating proxies. Qt's reader thread may
        // receive replies immediately, but must never dispatch our listeners.
        wl_proxy_set_queue(reinterpret_cast<wl_proxy *>(wrapper_), queue_);
        registry_ = wl_display_get_registry(wrapper_);
        if (!registry_)
            return;
        static const wl_registry_listener listener = {
            [](void *data, wl_registry *, uint32_t name, const char *interface, uint32_t version) {
                if (std::strcmp(interface, "zwlr_layer_shell_v1") == 0) {
                    auto *grant = static_cast<QtLayerGrant *>(data);
                    grant->layerName_ = name;
                    grant->layerVersion_ = version;
                }
            },
            [](void *data, wl_registry *, uint32_t name) {
                auto *self = static_cast<QtLayerGrant *>(data);
                if (self->layerName_ == name)
                    self->layerName_ = 0;
            }
        };
        wl_registry_add_listener(registry_, &listener, this);
    }
    ~QtLayerGrant()
    {
        if (registry_)
            wl_registry_destroy(registry_);
        if (wrapper_)
            wl_proxy_wrapper_destroy(wrapper_);
        if (queue_)
            wl_event_queue_destroy(queue_);
        // display_ is borrowed from Qt, never disconnected here.
    }

    Status check(uint32_t minimumVersion = 1)
    {
        if (!display_)
            return {Code::Unsupported, QStringLiteral("Qt does not expose the host's Wayland display")};
        if (!registry_ || wl_display_get_error(display_))
            return {Code::Failed, QStringLiteral("Cannot observe Qt's Wayland registry")};
        bool done = false;
        auto *barrier = wl_display_sync(wrapper_);
        if (!barrier)
            return {Code::Failed, QStringLiteral("Cannot synchronize Qt's Wayland registry")};
        const std::unique_ptr<wl_callback, decltype(&wl_callback_destroy)> callback(barrier, &wl_callback_destroy);
        static const wl_callback_listener listener = {
            [](void *data, wl_callback *, uint32_t) { *static_cast<bool *>(data) = true; }
        };
        wl_callback_add_listener(barrier, &listener, &done);
        QElapsedTimer elapsed;
        elapsed.start();
        while (!done && elapsed.elapsed() < 500) {
            if (wl_display_dispatch_queue_pending(display_, queue_) < 0)
                return failed();
            if (done)
                break;
            if (wl_display_prepare_read_queue(display_, queue_) != 0)
                continue;
            const int sent = wl_display_flush(display_);
            if (sent < 0 && errno != EAGAIN) {
                wl_display_cancel_read(display_);
                return failed();
            }
            pollfd fd{wl_display_get_fd(display_), short(POLLIN | (sent < 0 ? POLLOUT : 0)), 0};
            const int ready = ::poll(&fd, 1, std::max(0, int(500 - elapsed.elapsed())));
            if (ready > 0 && (fd.revents & POLLIN)) {
                if (wl_display_read_events(display_) < 0)
                    return failed();
            } else {
                wl_display_cancel_read(display_);
                if ((ready < 0 && errno != EINTR) || (fd.revents & (POLLERR | POLLHUP | POLLNVAL)))
                    return failed();
            }
        }
        if (!done)
            return {Code::Failed, QStringLiteral("Qt's compositor did not answer within 500 ms")};
        if (!layerName_)
            return {Code::Unsupported, QStringLiteral("Qt's Wayland connection is not granted wlr-layer-shell")};
        if (layerVersion_ < minimumVersion)
            return {Code::Unsupported, QStringLiteral("The compositor must grant wlr-layer-shell v%1 or newer").arg(minimumVersion)};
        return {};
    }
private:
    static Status failed()
    {
        return {Code::Failed, QStringLiteral("Cannot read the layer-shell grant on Qt's Wayland connection")};
    }
    wl_display *display_ = nullptr;
    wl_display *wrapper_ = nullptr;
    wl_event_queue *queue_ = nullptr;
    wl_registry *registry_ = nullptr;
    uint32_t layerName_ = 0;
    uint32_t layerVersion_ = 0;
};
#endif

class WaylandOverlay final : public NativeOverlay {
public:
    explicit WaylandOverlay(QWindow &window)
        : window_(&window), flags_(window.flags()), geometry_(window.geometry()) {}
    ~WaylandOverlay() override
    {
        hide();
#ifdef GXDE_PORTAL_LAYERSHELL
        if (layer_ && window_) {
            window_->destroy();
            delete layer_.data();
            window_->setFlags(flags_);
            window_->setGeometry(geometry_);
        }
#endif
    }
    Status prepare(const QRect &geometry) override
    {
#ifndef GXDE_PORTAL_LAYERSHELL
        Q_UNUSED(geometry)
        return {Code::Unsupported, QStringLiteral("Per-window Wayland overlays require LayerShellQt >= 6.3")};
#else
        if (!window_ || window_->parent() || !geometry.isValid())
            return {Code::Invalid, QStringLiteral("An overlay requires a top-level window and valid geometry")};
        if (!layer_ && window_->findChild<LayerShellQt::Window *>(QString(), Qt::FindDirectChildrenOnly))
            return {Code::Busy, QStringLiteral("The host already has a LayerShellQt controller")};
        if (!grant_)
            grant_ = std::make_unique<QtLayerGrant>();
        if (const auto result = grant_->check(); !result) {
            hide();
            return result;
        }
        QScreen *screen = nullptr;
        for (auto *candidate : QGuiApplication::screens()) {
            if (candidate->geometry().contains(geometry)) {
                screen = candidate;
                break;
            }
        }
        if (!screen)
            return {Code::Unsupported, QStringLiteral("A layer-shell overlay must fit within one output")};
        if (layer_ && screen != window_->screen()) {
            hide();
            window_->destroy();
            delete layer_.data();
        }
        if (!layer_) {
            if (window_->isVisible())
                return {Code::Invalid, QStringLiteral("The overlay window must initially be hidden")};
            // A Wayland surface cannot change roles. Recreate only this hidden
            // host's native surface; QWindow delivers the usual surface events.
            if (window_->handle())
                window_->destroy();
            window_->setScreen(screen);
            window_->setFlags(flags_ | Qt::FramelessWindowHint | Qt::WindowDoesNotAcceptFocus);
            // Window::get is per-window in 6.3+. Never call Shell::useLayerShell
            // or change QT_WAYLAND_SHELL_INTEGRATION for the whole process.
            layer_ = LayerShellQt::Window::get(window_);
            layer_->setScope(QStringLiteral("gxde-platform-portal"));
            layer_->setLayer(LayerShellQt::Window::LayerOverlay);
            layer_->setKeyboardInteractivity(LayerShellQt::Window::KeyboardInteractivityNone);
            layer_->setExclusiveZone(-1);
            layer_->setAnchors(LayerShellQt::Window::Anchors(LayerShellQt::Window::AnchorTop) | LayerShellQt::Window::AnchorLeft);
        }
        const QPoint offset = geometry.topLeft() - screen->geometry().topLeft();
        layer_->setMargins(QMargins(offset.x(), offset.y(), 0, 0));
        window_->resize(geometry.size());
        return {};
#endif
    }
    Status show(const QRect &) override
    {
#ifdef GXDE_PORTAL_LAYERSHELL
        if (layer_ && window_) {
            // BeginPortal can block between preparation and mapping. Recheck
            // this same connection before a role-less fallback could be shown.
            if (const auto result = grant_->check(); !result) {
                hide();
                return result;
            }
            shown_ = true;
            window_->show();
            return {};
        }
#endif
        return {Code::Unsupported, QStringLiteral("No native layer-shell overlay was prepared")};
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
    bool shown_ = false;
#ifdef GXDE_PORTAL_LAYERSHELL
    std::unique_ptr<QtLayerGrant> grant_;
    QPointer<LayerShellQt::Window> layer_;
#endif
};
} // namespace

std::unique_ptr<IDragWatcher> waylandDrag() { return std::make_unique<WaylandDrag>(); }
std::unique_ptr<ITaskWindows> waylandTasks() { return std::make_unique<WaylandTasks>(); }
bool needsLocalDropFocus(ITaskWindows &tasks)
{
    auto *native = dynamic_cast<WaylandTasks *>(&tasks);
    return native && !native->hasDropObserver();
}
DropGrant waylandDropGrant(ITaskWindows &tasks, const QString &id)
{
    auto *native = dynamic_cast<WaylandTasks *>(&tasks);
    return native ? native->dropGrant(id) : DropGrant::None;
}
void revokeWaylandDrop(ITaskWindows &tasks, const QString &id)
{
    if (auto *native = dynamic_cast<WaylandTasks *>(&tasks)) native->revokeDrop(id);
}
std::unique_ptr<NativeOverlay> waylandOverlay(QWindow &window) { return std::make_unique<WaylandOverlay>(window); }
} // namespace gxde::platform::linuxportal

namespace gxde::platform {
QMetaObject::Connection observeForegroundFullscreen(ITaskWindows &tasks, QObject &context,
                                                   std::function<void(bool)> changed)
{
    const auto *source = dynamic_cast<const linuxportal::WaylandTasks *>(&tasks);
    if (!source)
        return {};
    const auto initial = source->foregroundFullscreen();
    const auto subscription = QObject::connect(&tasks, &ITaskWindows::windowsChanged, &context,
            [source, changed, last = initial]() mutable {
        const auto next = source->foregroundFullscreen();
        if (next && next != last) {
            last = next;
            changed(*next);
        }
    });
    if (initial)
        changed(*initial);
    return subscription;
}

#ifdef GXDE_PORTAL_PASSIVE_MAP
namespace {
const QString passiveController = QStringLiteral("gxdePassivePortalController");
}

Status restoreWaylandPanel(QWindow &panel)
{
    using Layer = LayerShellQt::Window;
    if (panel.isVisible())
        return {Code::Invalid, QStringLiteral("A passive restore requires a hidden panel")};
    linuxportal::QtLayerGrant grant;
    if (const auto status = grant.check(4); !status) return status;
    auto *layer = panel.findChild<Layer *>(Qt::FindDirectChildrenOnly);
    if (layer && layer->objectName() != passiveController)
        return {Code::Busy, QStringLiteral("The panel already has another native role")};
    if (!layer) {
        // An xdg_toplevel is eligible for focus on map, even without an activation token.
        // Assign the passive role before mapping this window; no drag grant or focus request.
        if (panel.handle()) panel.destroy();
        layer = Layer::get(&panel);
        layer->setObjectName(passiveController);
        layer->setScope(QStringLiteral("gxde-portal-passive-restore"));
        layer->setLayer(Layer::LayerTop);
        layer->setAnchors(Layer::AnchorNone);
        layer->setExclusiveZone(0);
        layer->setActivateOnShow(false);
        // A restored layer must not take the seat. Explicit open recreates a focusable toplevel.
        layer->setKeyboardInteractivity(Layer::KeyboardInteractivityNone);
    }
    layer->setDesiredSize(panel.size());
    panel.show();
    return {};
}

bool releasePassiveWaylandPanel(QWindow &panel)
{
    QPointer<LayerShellQt::Window> layer = panel.findChild<LayerShellQt::Window *>(
            passiveController, Qt::FindDirectChildrenOnly);
    if (!layer) return false;
    layer->setObjectName({}); // Native surface teardown can reenter presentation cleanup.
    panel.destroy();
    delete layer.data();
    return true;
}
#endif
} // namespace gxde::platform
