#include "emergency_p.h"
#include <QDBusArgument>
#include <QDBusConnectionInterface>
#include <QDBusMetaType>
#include <QDBusServiceWatcher>
#include <QDeadlineTimer>
#include <QEventLoop>
#include <QScopeGuard>
#include <QTimer>
#include <QUuid>

namespace gxde::platform::detail {
struct Shortcut { QString id; QVariantMap properties; };
QDBusArgument &operator<<(QDBusArgument &a, const Shortcut &s) {
    a.beginStructure(); a << s.id << s.properties; a.endStructure(); return a;
}
const QDBusArgument &operator>>(const QDBusArgument &a, Shortcut &s) {
    a.beginStructure(); a >> s.id >> s.properties; a.endStructure(); return a;
}
}
Q_DECLARE_METATYPE(gxde::platform::detail::Shortcut)

namespace gxde::platform::detail {
namespace {
constexpr auto desktop = "org.freedesktop.portal.Desktop";
constexpr auto path = "/org/freedesktop/portal/desktop";
constexpr auto api = "org.freedesktop.portal.GlobalShortcuts";
constexpr auto requestApi = "org.freedesktop.portal.Request";
constexpr auto sessionApi = "org.freedesktop.portal.Session";
const auto stopId = QStringLiteral("gxde-stop");
QString nonce() { return QStringLiteral("g") + QUuid::createUuid().toString(QUuid::Id128); }
class ShortcutSession final : public QObject {
    Q_OBJECT
    QDBusConnection bus;
    QString owner, prefix, session;
    std::atomic<Latch> &state;
    const OnPhysicalStop &persist;
    QEventLoop loop;
    QTimer tick;
    QVariantMap response;
    uint responseCode = 2;
    bool got = false;
    void sendClose(const QString &object, const QString &interface) {
        bus.send(QDBusMessage::createMethodCall(owner, object, interface, QStringLiteral("Close")));
    }
    Status request(const QString &method, QVariantList arguments, QVariantMap options) {
        const QString token = nonce(), object = QString(path) + "/request/" + prefix + '/' + token;
        options.insert("handle_token", token); arguments << options;
        if (!bus.connect(owner, object, requestApi, "Response", this, SLOT(received(uint,QVariantMap))))
            return {Code::Failed, QStringLiteral("Cannot subscribe to shortcut authorization")};
        auto disconnect = qScopeGuard([&]{ bus.disconnect(owner, object, requestApi, "Response", this, SLOT(received(uint,QVariantMap))); });
        got = false; response.clear(); responseCode = 2;
        auto message = QDBusMessage::createMethodCall(owner, path, api, method); message.setArguments(arguments);
        const auto reply = bus.call(message, QDBus::Block, 3000);
        if (reply.type() != QDBusMessage::ReplyMessage || reply.arguments().size() != 1 ||
            reply.arguments().at(0).value<QDBusObjectPath>().path() != object)
            return {Code::Unsupported, QStringLiteral("GlobalShortcuts request unavailable: ") + reply.errorMessage()};
        QTimer timeout; timeout.setSingleShot(true);
        connect(&timeout, &QTimer::timeout, &loop, &QEventLoop::quit); timeout.start(60000);
        if (!got && state.load() != Latch::Tripped) loop.exec();
        if (!got) { sendClose(object, requestApi); return {Code::Cancelled, QStringLiteral("Shortcut authorization interrupted")}; }
        return responseCode == 0 ? Status{} : Status{Code::Denied, QStringLiteral("Global stop shortcut not authorized")};
    }
    static bool bound(const QVariant &value) {
        const auto list = qdbus_cast<QList<Shortcut>>(value);
        for (const auto &s : list) if (s.id == stopId && !s.properties.value("trigger_description").toString().isEmpty()) return true;
        return false;
    }
private Q_SLOTS:
    void received(uint result, const QVariantMap &values) { got = true; responseCode = result; response = values; loop.quit(); }
    void activated(const QDBusObjectPath &object, const QString &id, qulonglong, const QVariantMap &) {
        if (object.path() == session && id == stopId) lost();
    }
    void changed(const QDBusMessage &message) {
        const auto args = message.arguments();
        if (args.size() == 2 && args[0].value<QDBusObjectPath>().path() == session && !bound(args[1])) lost();
    }
    void lost() { if (state.exchange(Latch::Tripped) != Latch::Tripped) persist(); loop.quit(); }
public:
    ShortcutSession(QDBusConnection c, std::atomic<Latch> &latch, const OnPhysicalStop &onStop)
        : bus(c), state(latch), persist(onStop) {}
    void run(const Ready &ready) {
        qDBusRegisterMetaType<Shortcut>(); qDBusRegisterMetaType<QList<Shortcut>>();
        if (!bus.isConnected()) return ready({Code::Unsupported, QStringLiteral("No session bus for physical stop")});
        auto *iface = bus.interface();
        auto service = iface->serviceOwner(desktop);
        if (!service.isValid()) { iface->startService(desktop); service = iface->serviceOwner(desktop); }
        if (!service.isValid()) return ready({Code::Unsupported, QStringLiteral("No desktop shortcut portal")});
        owner = service.value(); prefix = bus.baseService().mid(1).replace('.', '_');
        QDBusServiceWatcher watcher(desktop, bus, QDBusServiceWatcher::WatchForOwnerChange);
        connect(&watcher, &QDBusServiceWatcher::serviceOwnerChanged, this, &ShortcutSession::lost);
        connect(&tick, &QTimer::timeout, this, [this]{ if (!bus.isConnected() || state.load() == Latch::Tripped) lost(); });
        tick.start(10);
        const auto sessionToken = nonce(); session = QString(path) + "/session/" + prefix + '/' + sessionToken;
        if (!bus.connect(owner, session, sessionApi, "Closed", this, SLOT(lost())) ||
            !bus.connect(owner, path, api, "Activated", this, SLOT(activated(QDBusObjectPath,QString,qulonglong,QVariantMap))) ||
            !bus.connect(owner, path, api, "ShortcutsChanged", this, SLOT(changed(QDBusMessage))))
            return ready({Code::Unsupported, QStringLiteral("Cannot monitor the granted shortcut")});
        auto status = request("CreateSession", {}, {{"session_handle_token", sessionToken}});
        if (!status) return ready(status);
        auto cleanup = qScopeGuard([this]{ sendClose(session, sessionApi); });
        if (response.value("session_handle").toString() != session) return ready({Code::Failed, QStringLiteral("Unexpected shortcut session handle")});
        const QList<Shortcut> shortcuts{{stopId, {{"description", QStringLiteral("Stop GXDE computer control immediately")},
                                                    {"preferred_trigger", QStringLiteral("CTRL+ALT+Escape")}}}};
        status = request("BindShortcuts", {QVariant::fromValue(QDBusObjectPath(session)), QVariant::fromValue(shortcuts), QString()}, {});
        if (!status) return ready(status);
        if (!bound(response.value("shortcuts"))) return ready({Code::Denied, QStringLiteral("No physical trigger bound; control disabled")});
        const auto currentOwner = iface->serviceOwner(desktop);
        if (!currentOwner.isValid() || currentOwner.value() != owner)
            return ready({Code::Denied, QStringLiteral("Shortcut portal owner changed during authorization")});
        connect(&tick, &QTimer::timeout, this, [this]{ if (state.load() == Latch::Cold) loop.quit(); });
        ready({});
        if (state.load() == Latch::Armed) loop.exec();
        auto expected = Latch::Armed;
        if (state.compare_exchange_strong(expected, Latch::Tripped)) persist();
    }
};
} // namespace
void watchShortcuts(std::atomic<Latch> &state, const Ready &ready, const OnPhysicalStop &persist) {
    const auto connection = nonce();
    {
        ShortcutSession monitor(QDBusConnection::connectToBus(QDBusConnection::SessionBus, connection), state, persist);
        monitor.run(ready);
    }
    QDBusConnection::disconnectFromBus(connection);
}
} // namespace gxde::platform::detail
#include "shortcut.moc"
