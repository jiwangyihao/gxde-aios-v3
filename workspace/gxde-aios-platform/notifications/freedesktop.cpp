#include <gxde_platform/notifications.h>

#include <QQueue>
#include <QDBusConnectionInterface>
#include <QDBusError>
#include <QDBusMessage>
#include <QDBusReply>
#include <QDBusServiceWatcher>
#include <QHash>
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
    struct Binding { uint id; QString key; };
    QDBusConnection bus_ = QDBusConnection::sessionBus();
    QDBusServiceWatcher watcher_{service, bus_, QDBusServiceWatcher::WatchForOwnerChange, this};
    QString owner_;
    QHash<uint, QString> live_; // native ID -> action nonce, only while the entry is open
    QHash<QString, Binding> actions_; // action nonce -> original entry (including retained history)
    QSet<QString> keys_;
    // A server may retain an actionable history. Only the original nonce + id can ever match.
    // Eviction loses navigation, never redirects it (the consumer also bounds its retained keys).
    QQueue<QString> closed_;

    void discard(const QString &action) {
        const auto entry = actions_.find(action);
        if (entry != actions_.end()) {
            keys_.remove(entry->key);
            actions_.erase(entry);
        }
    }

    void forgetOwner() {
        if (!owner_.isEmpty()) {
            bus_.disconnect(owner_, path, service, QStringLiteral("ActionInvoked"), this,
                            SLOT(actionInvoked(uint,QString,QDBusMessage)));
            bus_.disconnect(owner_, path, service, QStringLiteral("NotificationClosed"), this,
                            SLOT(notificationClosed(uint,uint,QDBusMessage)));
        }
        owner_.clear();
        live_.clear();
        actions_.clear();
        keys_.clear();
        closed_.clear();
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
    bool ownsService() const {
        if (owner_.isEmpty() || !bus_.interface()) return false;
        const QDBusReply<QString> now = bus_.interface()->serviceOwner(service);
        return now.isValid() && now.value() == owner_;
    }
    bool subscribe(const QString &owner) {
        if (owner == owner_) return true;
        forgetOwner();
        owner_ = owner;
        if (bus_.connect(owner, path, service, QStringLiteral("ActionInvoked"), this,
                         SLOT(actionInvoked(uint,QString,QDBusMessage))) &&
            bus_.connect(owner, path, service, QStringLiteral("NotificationClosed"), this,
                         SLOT(notificationClosed(uint,uint,QDBusMessage)))) return true;
        forgetOwner();
        return false;
    }

private Q_SLOTS:
    void actionInvoked(uint id, const QString &action, const QDBusMessage &signal) {
        if (owner_.isEmpty() || signal.service() != owner_) return;
        const auto entry = actions_.constFind(action);
        if (entry == actions_.cend() || entry->id != id) return;
        // A queued signal of a former owner must not beat a queued NameOwnerChanged.
        if (!ownsService()) { forgetOwner(); return; }
        Q_ASSERT(QThread::currentThread() == thread());
        const QString key = entry->key;
        Q_EMIT activated(key); // independent QString; the consumer may publish again or destroy us
    }
    void notificationClosed(uint id, uint, const QDBusMessage &signal) {
        if (owner_.isEmpty() || signal.service() != owner_) return;
        const auto it = live_.find(id);
        if (it == live_.end()) return;
        closed_.enqueue(it.value());
        live_.erase(it); // Closing (including expiration) is NOT an activation.
        if (closed_.size() > 256) discard(closed_.dequeue());
    }

public:
    FreedesktopNotifications() {
        connect(&watcher_, &QDBusServiceWatcher::serviceOwnerChanged, this,
                [this](const QString &, const QString &old, const QString &next) {
                    if (!owner_.isEmpty() && old == owner_ && old != next) forgetOwner();
                });
    }
    Status publish(const QString &key, const QString &title, const QString &body) override {
        Q_ASSERT(QThread::currentThread() == thread());
        if (key.isEmpty()) return {Code::Invalid, tr("An empty navigation key cannot identify a request")};
        if (!bus_.isConnected()) { forgetOwner(); return {Code::NotFound, tr("No desktop session bus is available")}; }
        // A synchronous Qt method *reply* can have an empty service(). Establish identity
        // via the bus daemon before calling. Never send either method to a movable alias.
        QString peer;
        if (const auto found = resolveOwner(peer); !found) { forgetOwner(); return found; }
        if (peer != owner_) forgetOwner();
        if (keys_.contains(key)) return {Code::Invalid, tr("This navigation key is already associated with a notification")};
        auto request = QDBusMessage::createMethodCall(peer, path, service, QStringLiteral("GetCapabilities"));
        request.setAutoStartService(false);
        const auto reply = bus_.call(request, QDBus::Block, timeoutMs);
        if (reply.type() == QDBusMessage::ErrorMessage) return failure(QDBusError(reply));
        const QDBusReply<QStringList> caps(reply);
        if (reply.signature() != QLatin1String("as") || !caps.isValid())
            return {Code::Failed, tr("Invalid notification capability reply")};
        if (!caps.value().contains(QStringLiteral("actions"))) return {Code::Unsupported, tr("The service cannot activate individual notifications")};
        if (!subscribe(peer)) return {Code::Failed, tr("Cannot subscribe to this notification service's actions")};
        if (!ownsService()) { forgetOwner(); return {Code::Failed, tr("The notification service changed before publication")}; }
        const QString action = QUuid::createUuid().toString(QUuid::WithoutBraces);
        const QString rendered = caps.value().contains(QStringLiteral("body-markup")) ? body.toHtmlEscaped() : body;
        // A single named action (not an ambiguous, shared "default"); the opaque desktop
        // key and request contents are never part of the action name, hints or label.
        request = QDBusMessage::createMethodCall(peer, path, service, QStringLiteral("Notify"));
        request.setAutoStartService(false);
        request << QStringLiteral("GXDE AIOS") << quint32(0) << QString{} << title << rendered
                << QStringList{action, tr("查看原请求")} << QVariantMap{{QStringLiteral("x-dunst-stack-tag"), action}} << -1;
        const auto result = bus_.call(request, QDBus::Block, timeoutMs);
        if (result.type() == QDBusMessage::ErrorMessage) return failure(QDBusError(result));
        const QDBusReply<quint32> notification(result);
        if (result.signature() != QLatin1String("u") || !notification.isValid() || !notification.value())
            return {Code::Failed, tr("The service returned no attributable notification ID")};
        if (!ownsService()) { forgetOwner(); return {Code::Failed, tr("The notification service changed during publication")}; }
        const auto id = notification.value();
        const auto old = live_.find(id);
        if (old != live_.end()) {
            discard(old.value());
            live_.erase(old);
            return {Code::Failed, tr("The service reused a live notification ID instead of creating an independent entry")};
        }
        live_.insert(id, action);
        actions_.insert(action, {id, key});
        keys_.insert(key);
        return {};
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
