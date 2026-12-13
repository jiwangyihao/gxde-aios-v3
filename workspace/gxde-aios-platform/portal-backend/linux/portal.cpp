#include "native.h"
#include <gxde_portal/drag_popup.h>
#include <gxde_portal/foreground_fullscreen.h>
#include <gxde_portal/native_window_grid.h>

#include <QApplicationStatic>
#include <QDBusConnection>
#include <QDBusConnectionInterface>
#include <QDBusContext>
#include <QDBusError>
#include <QDBusMessage>
#include <QDBusReply>
#include <QDBusServiceWatcher>
#include <QPointer>
#include <QScopeGuard>
#include <utility>

namespace gxde::platform::linuxportal {
namespace {
constexpr auto serviceName = "org.gxde.Portal";
constexpr auto objectPath = "/org/gxde/Portal";
constexpr auto interfaceName = "org.gxde.Portal";

Status dbusFailure(const QDBusError &error)
{
    switch (error.type()) {
    case QDBusError::AccessDenied:
        return {Code::Denied, error.message()};
    case QDBusError::ServiceUnknown:
    case QDBusError::UnknownObject:
    case QDBusError::UnknownInterface:
    case QDBusError::UnknownMethod:
        return {Code::Unsupported, error.message()};
    default:
        if (error.name() == QLatin1String("org.freedesktop.DBus.Error.InteractiveAuthorizationRequired") ||
            error.name() == QLatin1String("org.freedesktop.DBus.Error.AuthFailed"))
            return {Code::Denied, error.message()};
        if (error.name() == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner"))
            return {Code::Unsupported, error.message()};
        return {Code::Failed, error.message()};
    }
}

class PortalEndpoint final : public QObject, protected QDBusContext {
    Q_OBJECT
public:
    PortalEndpoint()
        : bus_(QDBusConnection::sessionBus()),
          watcher_(QString::fromLatin1(serviceName), bus_,
                   QDBusServiceWatcher::WatchForOwnerChange, this)
    {
        connect(&watcher_, &QDBusServiceWatcher::serviceOwnerChanged, this,
                [this](const QString &, const QString &previous, const QString &current) {
            QPointer<PortalEndpoint> alive(this);
            // refresh() may already see the same connection reacquiring its
            // name. That cannot restore any grant from before the actual loss.
            if (!previous.isEmpty() && previous != current)
                Q_EMIT ownerDeparted(previous);
            if (alive)
                refresh();
        });
        refresh();
    }

    void refresh()
    {
        if (!bus_.isConnected() || !bus_.interface()) {
            setOwner({}, {Code::Failed, QStringLiteral("The session bus is unavailable")});
            return;
        }
        const QDBusReply<QString> reply = bus_.interface()->serviceOwner(QString::fromLatin1(serviceName));
        if (reply.isValid() && !reply.value().isEmpty()) {
            setOwner(reply.value(), {});
        } else if (reply.error().name() == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner")) {
            setOwner({}, {Code::NotFound, QStringLiteral("org.gxde.Portal is not running")});
        } else {
            setOwner({}, reply.isValid() ? Status{Code::Failed, QStringLiteral("Invalid Portal owner reply")}
                                         : dbusFailure(reply.error()));
        }
    }

    bool available() const { return !owner_.isEmpty() && bool(state_); }
    bool absent() const { return owner_.isEmpty() && state_.code == Code::NotFound; }
    const QString &owner() const { return owner_; }
    Status state() const { return state_; }

    Status begin(const QRect &rect)
    {
        if (!available())
            return state_;
        if (unconfirmedOwner_ == owner_)
            return {Code::Busy, cancelDiagnostic_};
        auto request = QDBusMessage::createMethodCall(owner_, QString::fromLatin1(objectPath),
                QString::fromLatin1(interfaceName), QStringLiteral("BeginPortal"));
        request.setAutoStartService(false);
        request << rect.x() << rect.y() << rect.width() << rect.height();
        const auto reply = bus_.call(request, QDBus::Block, 700);
        if (reply.type() == QDBusMessage::ErrorMessage)
            return dbusFailure(QDBusError(reply));
        // Qt can leave service() empty on synchronous replies. The call targets
        // the unique owner, which show() rechecks before publishing the grant.
        if (reply.type() != QDBusMessage::ReplyMessage
                || (!reply.service().isEmpty() && reply.service() != owner_)
                || reply.arguments().size() != 1 || reply.arguments().front().metaType().id() != QMetaType::Bool)
            return {Code::Failed, QStringLiteral("BeginPortal returned an invalid reply")};
        if (!reply.arguments().front().toBool())
            return {Code::Denied, QStringLiteral("The compositor refused BeginPortal")};
        return {};
    }

    bool closeOverlay(const QString &owner, NativeOverlay *native)
    {
        // hide() is void. Keep the remote uncertainty beyond this adapter's lifetime;
        // hiding locally is neither a CancelPortal acknowledgement nor a new grant.
        const bool closing = !owner.isEmpty() && unconfirmedOwner_.isEmpty() && !absent()
                          && (owner_.isEmpty() || owner_ == owner);
        if (closing) {
            unconfirmedOwner_ = owner;
            cancelDiagnostic_ = QStringLiteral("CancelPortal has not been confirmed");
        }
        if (native)
            native->hide();
        if (!closing || unconfirmedOwner_ != owner || !available() || owner_ != owner)
            return false;
        auto request = QDBusMessage::createMethodCall(owner, QString::fromLatin1(objectPath),
                QString::fromLatin1(interfaceName), QStringLiteral("CancelPortal"));
        request.setAutoStartService(false);
        const auto reply = bus_.call(request, QDBus::Block, 700);
        if (reply.type() == QDBusMessage::ReplyMessage && reply.signature().isEmpty()
                && (reply.service().isEmpty() || reply.service() == owner)) {
            clearUnconfirmed();
            return true;
        } else {
            cancelDiagnostic_ = QStringLiteral("CancelPortal was not confirmed: %1").arg(
                    reply.type() == QDBusMessage::ErrorMessage ? reply.errorName() + ": " + reply.errorMessage()
                                                                : QStringLiteral("invalid reply"));
            qWarning().noquote() << cancelDiagnostic_;
        }
        return false;
    }

Q_SIGNALS:
    void ownerChanged();
    void ownerDeparted(const QString &owner);
    void started(const QStringList &types);
    void ended();
    void dropped(const QString &id, bool accepted);
    void closed();
    void fullscreen(bool value);

private Q_SLOTS:
    void onStarted(const QString &types)
    {
        if (acceptsSender())
            Q_EMIT started(types.split(QLatin1Char(';'), Qt::SkipEmptyParts));
    }
    void onEnded() { if (acceptsSender()) { clearUnconfirmed(); Q_EMIT ended(); } }
    void onDropped(const QString &id, bool accepted) { if (acceptsSender()) Q_EMIT dropped(id, accepted); }
    void onClosed() { if (acceptsSender()) { clearUnconfirmed(); Q_EMIT closed(); } }
    void onFullscreen(bool value) { if (acceptsSender()) Q_EMIT fullscreen(value); }

private:
    bool acceptsSender() const
    {
        return available() && calledFromDBus() && message().service() == owner_;
    }

    void clearUnconfirmed()
    {
        unconfirmedOwner_.clear();
        cancelDiagnostic_.clear();
    }

    void setOwner(const QString &owner, const Status &lookup)
    {
        if (owner == owner_ && (!owner.isEmpty() || (state_.code == lookup.code && state_.message == lookup.message)))
            return;
        struct Signal { const char *name; const char *slot; };
        // These are the wire names in the GXDE service, not the adapter's signal names.
        static const Signal subscriptions[] = {
            {"DragStarted", SLOT(onStarted(QString))},
            {"DragEnded", SLOT(onEnded())},
            {"PortalDropped", SLOT(onDropped(QString,bool))},
            {"PortalClosed", SLOT(onClosed())},
            {"FullscreenChanged", SLOT(onFullscreen(bool))},
        };
        if (!owner_.isEmpty()) {
            for (const auto &signal : subscriptions)
                bus_.disconnect(owner_, QString::fromLatin1(objectPath), QString::fromLatin1(interfaceName),
                                QString::fromLatin1(signal.name), this, signal.slot);
        }
        owner_ = owner;
        state_ = lookup;
        if (absent() || (!owner_.isEmpty() && owner_ != unconfirmedOwner_))
            clearUnconfirmed();
        if (!owner_.isEmpty()) {
            bool connected = true;
            for (const auto &signal : subscriptions)
                connected = bus_.connect(owner_, QString::fromLatin1(objectPath), QString::fromLatin1(interfaceName),
                                         QString::fromLatin1(signal.name), this, signal.slot) && connected;
            state_ = connected ? Status{} : Status{Code::Failed, QStringLiteral("Cannot subscribe to org.gxde.Portal")};
        }
        Q_EMIT ownerChanged();
    }

    QDBusConnection bus_;
    QDBusServiceWatcher watcher_;
    QString owner_;
    Status state_{Code::Failed, QStringLiteral("Portal owner has not been checked")};
    QString unconfirmedOwner_, cancelDiagnostic_;
};

// The service owns one compositor-wide Portal. A new local adapter cannot
// discard a failed cancellation or silently reopen the same remote session.
Q_APPLICATION_STATIC(PortalEndpoint, overlayPortal)

class DragWatcher final : public IDragWatcher {
public:
    DragWatcher()
    {
        if (isX11())
            native_ = x11Drag();
#ifdef GXDE_PORTAL_WAYLAND
        else if (isWayland())
            native_ = waylandDrag();
#endif
        connect(&portal_, &PortalEndpoint::ownerDeparted, this, [this](const QString &owner) {
            if (!service_ || portal_.owner() != owner)
                return;
            // Name loss ends the grant even if refresh already sees the same
            // connection again. The bridge may finish synchronously in end().
            manualOwner_.clear();
            manualOutcome_ = NativeGridOutcome::Unconfirmed;
            end();
        });
        connect(&portal_, &PortalEndpoint::ownerChanged, this, [this] {
            if (running_)
                chooseSource();
        });
        connect(&portal_, &PortalEndpoint::started, this, [this](const QStringList &types) {
            if (running_ && service_)
                begin(types);
        });
        connect(&portal_, &PortalEndpoint::ended, this, [this] {
            manualOwner_.clear();
            // Only DragEnded proves release. Losing the service or closing its
            // overview must not admit the same held gesture to a local grid.
            manualAttempted_ = false;
            if (running_ && service_)
                end();
        });
        connect(&portal_, &PortalEndpoint::dropped, this, [this](const QString &id, bool accepted) {
            if (!manualOwner_.isEmpty()) {
                manualOwner_.clear();
                if (!id.isEmpty())
                    manualOutcome_ = accepted ? NativeGridOutcome::TargetAccepted : NativeGridOutcome::TargetRejected;
            }
            if (running_ && service_ && dragging_)
                Q_EMIT dropped(id, accepted);
        });
        connect(&portal_, &PortalEndpoint::closed, this, [this] {
            manualOwner_.clear();
            if (running_ && service_) {
                QPointer<DragWatcher> alive(this);
                end();
                if (alive)
                    Q_EMIT portalClosed();
            }
        });
        connect(&portal_, &PortalEndpoint::fullscreen, this, [this](bool value) {
            if (running_ && service_)
                Q_EMIT fullscreenChanged(value);
        });
        if (native_) {
            connect(native_.get(), &IDragWatcher::dragStarted, this, [this](const QStringList &types) {
                if (running_ && !service_)
                    begin(types);
            });
            connect(native_.get(), &IDragWatcher::dragEnded, this, [this] {
                if (running_ && !service_)
                    end();
            });
            connect(native_.get(), &IDragWatcher::fullscreenChanged, this, [this](bool value) {
                if (running_ && !service_)
                    Q_EMIT fullscreenChanged(value);
            });
        }
    }

    ~DragWatcher() override { stop(); }

    Status start() override
    {
        if (running_) {
            if (!service_ && portal_.absent() && native_)
                sourceState_ = native_->start();
            return sourceState_;
        }
        portal_.refresh();
        running_ = true;
        return chooseSource();
    }

    void stop() override
    {
        finishManual();
        running_ = false;
        dragging_ = false;
        if (native_)
            native_->stop();
    }

    bool popupStillActive() const
    {
        if (!running_ || !dragging_)
            return false;
        if (service_ || !isX11())
            return true;
        return native_ && x11DragPopupStillActive(*native_);
    }

    Status beginManual()
    {
        if (manualAttempted_)
            return {Code::Busy, QStringLiteral("Window selection already requested for this drag")};
        if (!service_)
            return portal_.state(); // WindowGridSession independently rechecks absence at admission.
        if (!running_ || !dragging_)
            return {Code::Stopped, QStringLiteral("No current compositor drag")};

        manualAttempted_ = true;
        manualOutcome_ = NativeGridOutcome::Unconfirmed;
        const auto owner = portal_.owner();
        auto &endpoint = *overlayPortal();
        endpoint.refresh();
        if (!endpoint.available() || endpoint.owner() != owner)
            return {Code::Failed, QStringLiteral("The drag's compositor is no longer available")};
        // There is no separately mapped overlay to reserve. In particular, a
        // Wayland toplevel's client-local origin is not a global coordinate.
        const auto status = endpoint.begin({});
        if (!status) {
            if (status.code == Code::Failed) endpoint.closeOverlay(owner, nullptr);
            return status;
        }
        endpoint.refresh();
        if (!endpoint.available() || endpoint.owner() != owner)
            return {Code::Failed, QStringLiteral("The compositor changed during window selection")};
        manualOwner_ = owner;
        return {};
    }

    NativeGridOutcome finishManual()
    {
        if (!manualOwner_.isEmpty() && overlayPortal()->closeOverlay(std::exchange(manualOwner_, QString{}), nullptr))
            manualOutcome_ = NativeGridOutcome::CloseAcknowledged;
        return manualOutcome_;
    }

private:
    Status chooseSource()
    {
        manualOwner_.clear(); // A replacement must never receive the previous owner's cancellation.
        if (native_)
            native_->stop();
        service_ = portal_.available();
        if (service_)
            sourceState_ = {};
        else if (!portal_.absent())
            sourceState_ = portal_.state();
        else if (native_)
            sourceState_ = native_->start();
        else
            sourceState_ = {Code::Unsupported, QStringLiteral("No compositor drag-monitor protocol is available")};
        const Status result = sourceState_;
        end();
        return result;
    }

    void begin(const QStringList &types)
    {
        QPointer<DragWatcher> alive(this);
        if (dragging_)
            end();
        if (!alive || !running_)
            return;
        manualAttempted_ = false;
        dragging_ = true;
        Q_EMIT dragStarted(types);
    }
    void end()
    {
        if (!dragging_)
            return;
        dragging_ = false;
        Q_EMIT dragEnded();
    }

    PortalEndpoint portal_;
    std::unique_ptr<IDragWatcher> native_;
    Status sourceState_;
    bool running_ = false;
    bool service_ = false;
    bool dragging_ = false;
    bool manualAttempted_ = false;
    QString manualOwner_;
    NativeGridOutcome manualOutcome_ = NativeGridOutcome::Unconfirmed;
};

class Overlay final : public QObject, public IOverlayWindow {
    Q_OBJECT
public:
    explicit Overlay(QWindow &window) : window_(&window), initiallyHidden_(!window.isVisible()), portal_(*overlayPortal())
    {
        if (isX11())
            native_ = x11Overlay(window);
#ifdef GXDE_PORTAL_WAYLAND
        else if (isWayland())
            native_ = waylandOverlay(window);
#endif
        connect(&portal_, &PortalEndpoint::ownerChanged, this, [this] {
            if ((fallback_ && !portal_.absent()) || (!sessionOwner_.isEmpty() && sessionOwner_ != portal_.owner())) {
                if (portal_.absent() || !portal_.owner().isEmpty())
                    sessionOwner_.clear();  // A departed owner is not the new owner's session.
                hide();
            }
        });
        connect(&portal_, &PortalEndpoint::ownerDeparted, this, [this](const QString &owner) {
            if (sessionOwner_ == owner) {
                sessionOwner_.clear();
                hide();
            }
        });
        connect(&portal_, &PortalEndpoint::ended, this, [this] { invalidateNativeGrid(); });
        connect(&portal_, &PortalEndpoint::dropped, this, [this](const QString &target, bool accepted) {
            if (nativeGrid_ && !target.isEmpty())
                outcome_ = accepted ? NativeGridOutcome::TargetAccepted : NativeGridOutcome::TargetRejected;
            invalidateNativeGrid();
        });
        connect(&portal_, &PortalEndpoint::closed, this, [this] { release(false); });
        connect(&window, &QWindow::visibleChanged, this, [this](bool visible) {
            if (!visible && !closing_) {
                // Preparation may unmap a layer to recreate it on another
                // output. Only an explicit release interrupts that show.
                if (preparing_)
                    setNativeGrid(false);
                else
                    invalidateNativeGrid();
            }
        });
        connect(&window, &QObject::destroyed, this, [this] { invalidateNativeGrid(); });
    }

    ~Overlay() override
    {
        destroying_ = true;
        hide();
        // A window callback can destroy us during release's native hide, before
        // its deferred notification. Observers still receive the final false.
        Q_EMIT nativeGridChanged();
    }

    QMetaObject::Connection observe(QObject *context, std::function<void(bool)> changed)
    {
        if (!context || !changed)
            return {};
        const bool current = nativeGrid_;
        const auto connection = connect(this, &Overlay::nativeGridChanged, context,
                [alive = QPointer<Overlay>(this), changed, last = current]() mutable {
            // An earlier receiver can close/destroy the overlay or reenter this
            // signal. Read the live state instead of forwarding a stale edge.
            if (!alive || last == alive->nativeGrid_)
                return;
            last = alive->nativeGrid_;
            changed(last);
        });
        changed(current);
        return connection;
    }

    Status show(const QRect &geometry) override
    {
        if (opening_ || closing_ || destroying_)
            return {Code::Busy, QStringLiteral("The overlay is already opening or closing")};
        QPointer<Overlay> alive(this);
        opening_ = true;
        const auto finish = qScopeGuard([alive] {
            if (alive)
                alive->opening_ = false;
        });
        const auto revision = ++revision_;
        if (!window_ || !initiallyHidden_) {
            invalidateNativeGrid();
            return {Code::Invalid, QStringLiteral("The overlay requires an initially hidden, live QWindow")};
        }
        if (!geometry.isValid()) {
            invalidateNativeGrid();
            return {Code::Invalid, QStringLiteral("The overlay geometry must have a positive size")};
        }
        if (!native_) {
            invalidateNativeGrid();
            return {Code::Unsupported, QStringLiteral("No native no-activate overlay is available")};
        }
        // Observer callbacks may destroy this adapter during a window event.
        // Keep the native operation alive until its stack has unwound.
        const auto native = native_;
        preparing_ = true;
        const Status prepared = native->prepare(geometry);
        if (!alive)
            return interrupted();
        preparing_ = false;
        if (!prepared) {
            invalidateNativeGrid();
            return prepared;
        }
        if (revision_ != revision)
            return interrupted();
        portal_.refresh();
        if (!alive || revision_ != revision)
            return interrupted();
        QString owner;
        if (!portal_.absent()) {
            if (!portal_.available()) {
                const Status state = portal_.state();
                hide();
                return state;
            }
            owner = portal_.owner();
            const Status granted = portal_.begin(geometry);
            if (!alive)
                return interrupted();
            if (!granted) {
                // Failed/ambiguous method completion can leave the remote session active.
                // A present but incompatible endpoint is never authority to fall back.
                if (granted.code == Code::Failed)
                    sessionOwner_ = owner;
                hide();
                return granted;
            }
            sessionOwner_ = owner;
            // A unique-name reply is not a grant from a replacement owner.
            portal_.refresh();
            if (!alive)
                return interrupted();
            if (revision_ != revision || !portal_.available() || portal_.owner() != owner) {
                hide();
                return interrupted();
            }
        }
        fallback_ = owner.isEmpty();
        const Status shown = native->show(geometry);
        if (!alive)
            return interrupted();
        if (!shown) {
            hide();
            return shown;
        }
        if (!owner.isEmpty())
            portal_.refresh();
        if (!alive)
            return interrupted();
        if (revision_ != revision || !window_ || !window_->isVisible()
                || (!owner.isEmpty() && (!portal_.available() || portal_.owner() != owner
                                        || sessionOwner_ != owner))) {
            hide();
            return interrupted();
        }
        setNativeGrid(!owner.isEmpty());
        return shown;
    }

    void hide() override { release(true); }
    NativeGridOutcome outcome() const { return outcome_; }

Q_SIGNALS:
    void nativeGridChanged();

private:
    static Status interrupted()
    {
        return {Code::Failed, QStringLiteral("The overlay session ended while opening")};
    }

    void setNativeGrid(bool active)
    {
        if (nativeGrid_ == active)
            return;
        if (active) outcome_ = NativeGridOutcome::Unconfirmed;
        nativeGrid_ = active;
        Q_EMIT nativeGridChanged();
    }

    void invalidateNativeGrid()
    {
        ++revision_;
        setNativeGrid(false);
    }

    void release(bool cancel)
    {
        if (closing_)
            return;
        ++revision_;
        closing_ = true;
        fallback_ = false;
        const bool changed = std::exchange(nativeGrid_, false);
        const QString owner = std::exchange(sessionOwner_, QString{});
        QPointer<Overlay> alive(this);
        const auto native = native_;
        bool acknowledged = false;
        if (cancel)
            acknowledged = portal_.closeOverlay(owner, native.get());
        else if (native)
            native->hide();
        if (!alive)
            return;
        if (changed && acknowledged)
            outcome_ = NativeGridOutcome::CloseAcknowledged;
        closing_ = false;
        if (changed)
            Q_EMIT nativeGridChanged();
    }

    QPointer<QWindow> window_;
    bool initiallyHidden_;
    bool fallback_ = false;
    bool nativeGrid_ = false;
    NativeGridOutcome outcome_ = NativeGridOutcome::Unconfirmed;
    bool opening_ = false;
    bool preparing_ = false;
    bool closing_ = false;
    bool destroying_ = false;
    quint64 revision_ = 0;
    PortalEndpoint &portal_;
    QString sessionOwner_;
    std::shared_ptr<NativeOverlay> native_;
};

class UnsupportedTasks final : public ITaskWindows {
public:
    Status list(QList<TaskWindow> &windows) override { windows.clear(); return unavailable(); }
    Status activate(const QString &) override { return unavailable(); }
    Status setMinimized(const QString &, bool) override { return unavailable(); }
    Status preview(const QString &id, QWindow &, const QRect &) override
    {
        return id.isEmpty() ? Status{} : unavailable();
    }
private:
    static Status unavailable()
    {
        return {Code::Unsupported, QStringLiteral("The platform does not expose a native task-window protocol")};
    }
};
} // namespace
} // namespace gxde::platform::linuxportal

namespace gxde::platform {
std::unique_ptr<IDragWatcher> createDragWatcher()
{
    return std::make_unique<linuxportal::DragWatcher>();
}
bool dragPopupStillActive(const IDragWatcher &watcher)
{
    const auto *linuxWatcher = dynamic_cast<const linuxportal::DragWatcher *>(&watcher);
    return linuxWatcher && linuxWatcher->popupStillActive();
}
Status beginManualWindowGrid(IDragWatcher &watcher)
{
    if (auto *source = dynamic_cast<linuxportal::DragWatcher *>(&watcher))
        return source->beginManual();
    return {Code::Unsupported, QStringLiteral("No native drag watcher")};
}
NativeGridOutcome finishManualWindowGrid(IDragWatcher &watcher)
{
    if (auto *source = dynamic_cast<linuxportal::DragWatcher *>(&watcher))
        return source->finishManual();
    return NativeGridOutcome::Unconfirmed;
}
std::unique_ptr<IOverlayWindow> createOverlayWindow(QWindow &window)
{
    return std::make_unique<linuxportal::Overlay>(window);
}
QMetaObject::Connection observeNativeWindowGrid(IOverlayWindow &overlay, QObject *context,
                                               std::function<void(bool)> changed)
{
    if (auto *linuxOverlay = dynamic_cast<linuxportal::Overlay *>(&overlay))
        return linuxOverlay->observe(context, std::move(changed));
    if (context && changed)
        changed(false);
    return {};
}
NativeGridOutcome nativeGridOutcome(const IOverlayWindow &overlay)
{
    const auto *native = dynamic_cast<const linuxportal::Overlay *>(&overlay);
    return native ? native->outcome() : NativeGridOutcome::Unconfirmed;
}
#ifndef GXDE_PORTAL_WAYLAND
QMetaObject::Connection observeForegroundFullscreen(ITaskWindows &, QObject &, std::function<void(bool)>)
{
    return {};
}
#endif
#ifndef GXDE_PORTAL_PASSIVE_MAP
Status restoreWaylandPanel(QWindow &)
{
    return {Code::Unsupported, QStringLiteral("Passive Wayland panel remapping is unavailable")};
}
bool releasePassiveWaylandPanel(QWindow &) { return false; }
#endif
void activateManualPortal(QWindow &panel)
{
    if (releasePassiveWaylandPanel(panel)) panel.show(); // This explicit open uses the normal toplevel.
    panel.requestActivate();
}
std::unique_ptr<ITaskWindows> createTaskWindows()
{
    if (linuxportal::isX11())
        return linuxportal::x11Tasks();
#ifdef GXDE_PORTAL_WAYLAND
    if (linuxportal::isWayland())
        return linuxportal::waylandTasks();
#endif
    return std::make_unique<linuxportal::UnsupportedTasks>();
}
} // namespace gxde::platform

#include "portal.moc"
