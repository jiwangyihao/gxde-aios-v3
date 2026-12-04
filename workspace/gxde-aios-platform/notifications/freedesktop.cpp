#include <gxde_platform/notifications.h>

#include <QDBusConnectionInterface>
#include <QDBusError>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusReply>
#include <QDBusServiceWatcher>
#include <QHash>
#include <QPointer>
#include <QSet>
#include <QThread>
#include <QUuid>

namespace gxde::platform {
namespace {
const QString service = QStringLiteral("org.freedesktop.Notifications");
const QString path = QStringLiteral("/org/freedesktop/Notifications");
constexpr int timeoutMs = 1500;

Status failure(const QDBusError &error) {
    switch (error.type()) {
    case QDBusError::ServiceUnknown:
    case QDBusError::Disconnected:
    case QDBusError::NoServer:
        return {Code::NotFound, QObject::tr("The system notification service is unavailable")};
    case QDBusError::AccessDenied:
        return {Code::Denied, QObject::tr("The system notification service denied this operation")};
    case QDBusError::UnknownMethod:
    case QDBusError::UnknownInterface:
    case QDBusError::UnknownObject:
    case QDBusError::NotSupported:
        return {Code::Unsupported, QObject::tr("The system notification service does not support this operation")};
    default:
        if (error.name() == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner"))
            return {Code::NotFound, QObject::tr("The system notification service is unavailable")};
        if (error.name() == QLatin1String("org.freedesktop.DBus.Error.AuthFailed") ||
            error.name() == QLatin1String("org.freedesktop.DBus.Error.InteractiveAuthorizationRequired"))
            return {Code::Denied, QObject::tr("The system notification service denied this operation")};
        // Do not echo daemon text (which may contain the publication) or retry an ambiguous Notify.
        return {Code::Failed, QObject::tr("The system notification service did not confirm this operation")};
    }
}

class FreedesktopNotifications final : public INotifications {
    Q_OBJECT
    struct Binding {
        QString key;
        QString action;
        bool checking = false;
        bool closing = false;
    };
    QDBusConnection bus_ = QDBusConnection::sessionBus();
    QDBusServiceWatcher watcher_{service, bus_, QDBusServiceWatcher::WatchForOwnerChange, this};
    QString owner_;
    quint64 ownerEpoch_ = 0;
    bool retiring_ = false;
    QHash<uint, Binding> live_;
    QSet<QString> pending_; // ownerless keys only; never retain an old native ID or action

    void forgetOwner(bool restore = true) {
        retiring_ = true;
        ++ownerEpoch_;
        if (!owner_.isEmpty()) {
            bus_.disconnect(owner_, path, service, QStringLiteral("ActionInvoked"), this,
                            SLOT(actionInvoked(uint,QString,QDBusMessage)));
            bus_.disconnect(owner_, path, service, QStringLiteral("NotificationClosed"), this,
                            SLOT(notificationClosed(uint,uint,QDBusMessage)));
        }
        QPointer<FreedesktopNotifications> guard(this);
        while (!live_.isEmpty()) {
            const auto entry = live_.begin();
            const QString key = entry->key;
            const bool closing = entry->closing;
            live_.erase(entry);
            if (closing) {
                Q_EMIT closed(key);
                if (!guard) return;
            } else {
                pending_.insert(key);
            }
        }
        owner_.clear();
        retiring_ = false;
        if (restore) scheduleRepublish();
    }
    void retireOwner() {
        if (owner_.isEmpty() || retiring_) return;
        retiring_ = true;
        const auto epoch = ++ownerEpoch_;
        for (auto it = live_.begin(); it != live_.end(); ++it) {
            it->action.clear();
            it->checking = false;
        }
        // A blocking call can discover loss before the already-queued close and
        // NameOwnerChanged deliveries run. Disable actions now, but let those
        // ordered terminal events remove their keys before restoring the rest.
        QMetaObject::invokeMethod(this, [this, epoch] {
            if (retiring_ && ownerEpoch_ == epoch) forgetOwner();
        }, Qt::QueuedConnection);
    }
    Status resolveOwner(QString &peer) const {
        auto *daemon = bus_.interface();
        if (!daemon) return {Code::NotFound, tr("No desktop session bus is available")};
        QDBusReply<QString> name = daemon->serviceOwner(service);
        if ((!name.isValid() && name.error().name() == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner")) ||
            (name.isValid() && name.value().isEmpty())) {
            // Preserve ordinary D-Bus activation for an installed but sleeping frontend.
            // This starts the service, not a notification; Notify itself is never retried.
            auto start = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
                QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"), QStringLiteral("StartServiceByName"));
            start << service << quint32(0);
            const auto reply = bus_.call(start, QDBus::Block, timeoutMs);
            if (reply.type() == QDBusMessage::ErrorMessage) return failure(QDBusError(reply));
            name = daemon->serviceOwner(service);
        }
        if (!name.isValid()) return failure(name.error());
        peer = name.value();
        if (!peer.startsWith(u':')) return {Code::Failed, tr("Cannot identify the notification service instance")};
        return {};
    }
    bool ownsService(const QString &peer, quint64 epoch) {
        if (retiring_ || owner_ != peer || ownerEpoch_ != epoch) return false;
        auto *daemon = bus_.interface();
        if (daemon) {
            const QDBusReply<QString> now = daemon->serviceOwner(service);
            if (now.isValid() && now.value() == peer)
                return owner_ == peer && ownerEpoch_ == epoch;
        }
        if (owner_ == peer && ownerEpoch_ == epoch) retireOwner();
        return false;
    }
    bool subscribe(const QString &owner) {
        if (owner == owner_ && !retiring_) return true;
        if (!owner_.isEmpty()) { retireOwner(); return false; }
        owner_ = owner;
        ++ownerEpoch_;
        if (bus_.connect(owner, path, service, QStringLiteral("ActionInvoked"), this,
                         SLOT(actionInvoked(uint,QString,QDBusMessage))) &&
            bus_.connect(owner, path, service, QStringLiteral("NotificationClosed"), this,
                         SLOT(notificationClosed(uint,uint,QDBusMessage)))) return true;
        forgetOwner(false);
        return false;
    }
    void scheduleRepublish() {
        if (!pending_.isEmpty())
            QMetaObject::invokeMethod(this, &FreedesktopNotifications::requestRepublish, Qt::QueuedConnection);
    }
    void requestRepublish() {
        if (pending_.isEmpty()) return;
        auto *daemon = bus_.interface();
        if (!daemon) { retireOwner(); return; }
        // Service events never start a daemon or replay a publication themselves.
        const QDBusReply<QString> now = daemon->serviceOwner(service);
        if (!now.isValid() || !now.value().startsWith(u':')) { retireOwner(); return; }
        if (!subscribe(now.value())) return;
        const auto epoch = ownerEpoch_;
        QPointer<FreedesktopNotifications> guard(this);
        while (!pending_.isEmpty()) {
            const QString key = *pending_.cbegin();
            pending_.remove(key);
            Q_EMIT republishRequested(key);
            // Revalidation may forget other keys, publish synchronously, or destroy us.
            if (!guard || ownerEpoch_ != epoch) return;
        }
    }
    void verifyAction(uint id, const QString &action, const QDBusMessage &signal) {
        if (retiring_ || owner_.isEmpty() || signal.service() != owner_) return;
        const auto entry = live_.find(id);
        if (entry == live_.end() || entry->action != action || entry->checking) return;
        entry->checking = true;
        const QString peer = owner_;
        const auto epoch = ownerEpoch_;
        auto request = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
            QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"), QStringLiteral("GetNameOwner"));
        request << service;
        auto *check = new QDBusPendingCallWatcher(bus_.asyncCall(request, timeoutMs), this);
        // Drain queued owner changes before accepting an action, including a
        // release/reacquire by the same unique peer. A following close is held
        // only for this earlier action; it can never become a restoration key.
        connect(check, &QDBusPendingCallWatcher::finished, this,
                [this, id, peer, epoch, action](QDBusPendingCallWatcher *call) {
                    const QDBusPendingReply<QString> now = *call;
                    call->deleteLater();
                    if (retiring_ || owner_ != peer || ownerEpoch_ != epoch) return;
                    if (!now.isValid() || now.value() != peer) {
                        retireOwner();
                        return;
                    }
                    const auto current = live_.find(id);
                    if (current == live_.end() || current->action != action) return;
                    Q_ASSERT(QThread::currentThread() == thread());
                    const QString key = current->key;
                    live_.erase(current);
                    Q_EMIT activated(key);
                });
    }

private Q_SLOTS:
    void actionInvoked(uint id, const QString &action, const QDBusMessage &signal) {
        verifyAction(id, action, signal);
    }
    void notificationClosed(uint id, uint, const QDBusMessage &signal) {
        if (owner_.isEmpty() || signal.service() != owner_) return;
        const auto entry = live_.find(id);
        if (entry == live_.end()) return;
        if (entry->checking) {
            entry->closing = true;
            return;
        }
        // This delivery precedes the owner's loss in bus order, even if a
        // synchronous publication already detected that loss. Close immediately.
        const QString key = entry->key;
        live_.erase(entry);
        Q_EMIT closed(key);
    }

public:
    FreedesktopNotifications() {
        connect(&watcher_, &QDBusServiceWatcher::serviceOwnerChanged, this,
                [this](const QString &, const QString &old, const QString &next) {
                    if (old == next) return;
                    if (!owner_.isEmpty() && old == owner_) { forgetOwner(); return; }
                    if (!next.isEmpty()) scheduleRepublish();
                });
    }
    Status publish(const QString &key, const QString &title, const QString &body) override {
        Q_ASSERT(QThread::currentThread() == thread());
        if (key.isEmpty()) return {Code::Invalid, tr("An empty navigation key cannot identify a request")};
        if (!bus_.isConnected()) { retireOwner(); return {Code::NotFound, tr("No desktop session bus is available")}; }
        // A synchronous Qt method *reply* can have an empty service(). Establish identity
        // via the bus daemon before calling. Never send either method to a movable alias.
        QString peer;
        if (const auto found = resolveOwner(peer); !found) { retireOwner(); return found; }
        if (!subscribe(peer)) return {Code::Failed, retiring_
            ? tr("The notification service changed before publication")
            : tr("Cannot subscribe to this notification service's actions")};
        for (auto it = live_.cbegin(); it != live_.cend(); ++it)
            if (it->key == key) return {Code::Invalid, tr("This navigation key is already associated with a notification")};
        pending_.remove(key);
        scheduleRepublish();
        const auto epoch = ownerEpoch_;
        auto request = QDBusMessage::createMethodCall(peer, path, service, QStringLiteral("GetCapabilities"));
        request.setAutoStartService(false);
        const auto reply = bus_.call(request, QDBus::Block, timeoutMs);
        const bool before = ownsService(peer, epoch);
        if (reply.type() == QDBusMessage::ErrorMessage) return failure(QDBusError(reply));
        if (!before) return {Code::Failed, tr("The notification service changed before publication")};
        const QDBusReply<QStringList> caps(reply);
        if (reply.signature() != QLatin1String("as") || !caps.isValid())
            return {Code::Failed, tr("Invalid notification capability reply")};
        if (!caps.value().contains(QStringLiteral("actions"))) return {Code::Unsupported, tr("The service cannot activate individual notifications")};
        const QString action = QUuid::createUuid().toString(QUuid::WithoutBraces);
        const QString rendered = caps.value().contains(QStringLiteral("body-markup")) ? body.toHtmlEscaped() : body;
        // A single named action (not an ambiguous, shared "default"); the opaque desktop
        // key and request contents are never part of the action name, hints or label.
        request = QDBusMessage::createMethodCall(peer, path, service, QStringLiteral("Notify"));
        request.setAutoStartService(false);
        request << QStringLiteral("GXDE AIOS") << quint32(0) << QString{} << title << rendered
                << QStringList{action, tr("查看原请求")} << QVariantMap{{QStringLiteral("x-dunst-stack-tag"), action}} << -1;
        const auto result = bus_.call(request, QDBus::Block, timeoutMs);
        const bool after = ownsService(peer, epoch);
        if (result.type() == QDBusMessage::ErrorMessage) return failure(QDBusError(result));
        if (!after) return {Code::Failed, tr("The notification service changed during publication")};
        const QDBusReply<quint32> notification(result);
        if (result.signature() != QLatin1String("u") || !notification.isValid() || !notification.value())
            return {Code::Failed, tr("The service returned no attributable notification ID")};
        const auto id = notification.value();
        const auto old = live_.find(id);
        if (old != live_.end()) {
            const QString displaced = old->key;
            live_.erase(old);
            const Status result{Code::Failed, tr("The service reused a live notification ID instead of creating an independent entry")};
            Q_EMIT closed(displaced);
            return result;
        }
        live_.insert(id, {key, action});
        return {};
    }
    void forget(const QString &key) override {
        Q_ASSERT(QThread::currentThread() == thread());
        pending_.remove(key);
        for (auto it = live_.begin(); it != live_.end(); ++it) {
            if (it->key == key) {
                live_.erase(it);
                return;
            }
        }
    }
};
} // namespace
std::unique_ptr<INotifications> createNotifications() { return std::make_unique<FreedesktopNotifications>(); }

Status postNotice(const QString &title, const QString &body) {
    const auto bus = QDBusConnection::sessionBus();
    if (!bus.isConnected()) return {Code::NotFound, QObject::tr("No desktop session bus is available")};
    auto request = QDBusMessage::createMethodCall(service, path, service, QStringLiteral("Notify"));
    request << QStringLiteral("GXDE AIOS") << quint32(0) << QString{} << title << body.toHtmlEscaped()
            << QStringList{} << QVariantMap{} << -1;
    const auto reply = bus.call(request, QDBus::Block, timeoutMs);
    if (reply.type() == QDBusMessage::ErrorMessage) return failure(QDBusError(reply));
    const QDBusReply<quint32> id(reply);
    if (reply.signature() != QLatin1String("u") || !id.isValid() || !id.value())
        return {Code::Failed, QObject::tr("The notification service did not accept the notice")};
    return {};
}
} // namespace gxde::platform
#include "freedesktop.moc"
