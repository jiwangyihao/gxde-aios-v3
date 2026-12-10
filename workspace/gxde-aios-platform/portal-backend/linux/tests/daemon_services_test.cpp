#include <gxde_portal/daemon_services.h>

#include <QCoreApplication>
#include <QDBusConnection>
#include <QDBusError>
#include <QDBusMessage>
#include <QDBusReply>
#include <QFile>
#include <QSignalSpy>
#include <QTest>
#include <QVariantMap>
#include <cstdio>

using gxde::platform::DaemonServices;

namespace {
const QString ocrName = QStringLiteral("com.gxde.Ocr");
const QString ttsName = QStringLiteral("com.gxde.daemon.ai.speaker");
const QString translateName = QStringLiteral("com.gxde.daemon.ai.translate");

QVariantMap states(const char *ocr, const char *tts, const char *translate)
{
    return {{QStringLiteral("ocr"), QString::fromLatin1(ocr)},
            {QStringLiteral("tts"), QString::fromLatin1(tts)},
            {QStringLiteral("translate"), QString::fromLatin1(translate)}};
}

QDBusMessage registryCall(const QString &method)
{
    auto request = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
            QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"), method);
    request.setAutoStartService(false);
    return QDBusConnection::sessionBus().call(request, QDBus::Block, 1000);
}

// Owning a name without exporting objects deliberately supplies no engine or media API.
class NameOwner final {
public:
    NameOwner()
        : bus_(QDBusConnection::connectToBus(qEnvironmentVariable("DBUS_SESSION_BUS_ADDRESS"),
                                           QStringLiteral("daemon-services-test-owner")))
    {
    }
    ~NameOwner() { QDBusConnection::disconnectFromBus(bus_.name()); }
    bool connected() const { return bus_.isConnected(); }
    bool acquire(const QString &name) { return bus_.registerService(name); }
    bool release(const QString &name) { return bus_.unregisterService(name); }

private:
    QDBusConnection bus_;
};
} // namespace

class DaemonServicesTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void initTestCase()
    {
        QVERIFY(QDBusConnection::sessionBus().isConnected());
        const QDBusReply<QString> busId(registryCall(QStringLiteral("GetId")));
        QVERIFY2(busId.isValid(), qPrintable(busId.error().message()));
        QVERIFY(!busId.value().isEmpty());

        // Confirm actual replies from the fixture before observing the production object.
        const QDBusReply<QStringList> owners(registryCall(QStringLiteral("ListNames")));
        const QDBusReply<QStringList> activatable(registryCall(QStringLiteral("ListActivatableNames")));
        QVERIFY2(owners.isValid(), qPrintable(owners.error().message()));
        QVERIFY2(activatable.isValid(), qPrintable(activatable.error().message()));
        const QString testCase = qEnvironmentVariable("GXDE_DAEMON_TEST_CASE");
        QStringList advertisements;
        if (testCase == QLatin1String("activatable"))
            advertisements = {ocrName, ttsName, translateName};
        else if (testCase == QLatin1String("ownership"))
            advertisements = {ocrName, ttsName};
        else if (testCase == QLatin1String("query_failure"))
            advertisements = {ttsName};
        for (const auto &name : {ocrName, ttsName, translateName}) {
            QVERIFY2(!owners.value().contains(name), qPrintable(name));
            QCOMPARE(activatable.value().contains(name), advertisements.contains(name));
        }
        auto unexpected = activatable.value();
        unexpected.removeAll(QStringLiteral("org.freedesktop.DBus"));
        for (const auto &name : advertisements)
            unexpected.removeAll(name);
        QVERIFY2(unexpected.isEmpty(), qPrintable(unexpected.join(QLatin1Char(','))));
    }

    void absence()
    {
        DaemonServices services;
        QSignalSpy changes(&services, &DaemonServices::changed);
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("absent", "absent", "absent"), 2000);
        QVERIFY(!changes.isEmpty());
    }

    void activatable()
    {
        DaemonServices services;
        QSignalSpy changes(&services, &DaemonServices::changed);
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("activatable", "activatable", "activatable"), 2000);
        QVERIFY(!changes.isEmpty());

        const QDBusReply<QStringList> owners(registryCall(QStringLiteral("ListNames")));
        QVERIFY2(owners.isValid(), qPrintable(owners.error().message()));
        for (const auto &name : {ocrName, ttsName, translateName})
            QVERIFY2(!owners.value().contains(name), qPrintable(name));
        // The wrapper additionally rejects activation sentinels and any service method call.
    }

    void ownership()
    {
        NameOwner owner;
        QVERIFY(owner.connected());
        QVERIFY(owner.acquire(ocrName));
        QVERIFY(owner.acquire(ttsName));
        QVERIFY(owner.acquire(translateName));
        DaemonServices services;
        QSignalSpy changes(&services, &DaemonServices::changed);
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("owned", "owned", "owned"), 2000);
        QVERIFY(!changes.isEmpty());

        // All subsequent snapshots and notifications must arrive without another refresh.
        changes.clear();
        QVERIFY(owner.release(ttsName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("owned", "activatable", "owned"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.release(translateName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("owned", "activatable", "absent"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.acquire(ttsName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("owned", "owned", "absent"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.release(ocrName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("activatable", "owned", "absent"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.acquire(translateName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("activatable", "owned", "owned"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.release(ttsName));
        QVERIFY(owner.release(translateName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("activatable", "activatable", "absent"), 2000);
        QVERIFY(!changes.isEmpty());
    }

    void query_failure()
    {
        NameOwner owner;
        QVERIFY(owner.connected());
        QVERIFY(owner.acquire(ocrName));
        DaemonServices services;
        QSignalSpy changes(&services, &DaemonServices::changed);
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("owned", "activatable", "absent"), 2000);
        QVERIFY(!changes.isEmpty());

        QVERIFY(QFile::rename(qEnvironmentVariable("GXDE_DAEMON_TEST_POLICY_SOURCE"),
                              qEnvironmentVariable("GXDE_DAEMON_TEST_POLICY_TARGET")));
        const auto reload = registryCall(QStringLiteral("ReloadConfig"));
        QCOMPARE(reload.type(), QDBusMessage::ReplyMessage);
        const QDBusReply<QStringList> denied(registryCall(QStringLiteral("ListActivatableNames")));
        QVERIFY(!denied.isValid());
        QCOMPARE(denied.error().name(), QStringLiteral("org.freedesktop.DBus.Error.AccessDenied"));
        const QDBusReply<QStringList> owners(registryCall(QStringLiteral("ListNames")));
        QVERIFY2(owners.isValid(), qPrintable(owners.error().message()));
        QVERIFY(owners.value().contains(ocrName));

        changes.clear();
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("owned", "unknown", "unknown"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.release(ocrName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("unknown", "unknown", "unknown"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        QVERIFY(owner.acquire(translateName));
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("unknown", "unknown", "owned"), 2000);
        QVERIFY(!changes.isEmpty());
    }

    void disconnected()
    {
        DaemonServices services;
        QSignalSpy changes(&services, &DaemonServices::changed);
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("absent", "absent", "absent"), 2000);
        QVERIFY(!changes.isEmpty());

        changes.clear();
        // Only the wrapper can stop the daemon, using the subprocess it created.
        std::puts("GXDE_DAEMON_SERVICES_STOP_PRIVATE_BUS");
        std::fflush(stdout);
        QTRY_VERIFY_WITH_TIMEOUT(!QDBusConnection::sessionBus().isConnected(), 2000);
        const QDBusReply<QStringList> unavailable(registryCall(QStringLiteral("ListNames")));
        QVERIFY(!unavailable.isValid());
        services.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(services.states(), states("unknown", "unknown", "unknown"), 2000);
        QVERIFY(!changes.isEmpty());
    }
};

int main(int argc, char **argv)
{
    // Reject accidental direct invocation before Qt can open any D-Bus connection.
    const QByteArray root = qgetenv("GXDE_DAEMON_TEST_ROOT");
    const QByteArray address = qgetenv("DBUS_SESSION_BUS_ADDRESS");
    const QByteArray privateAddress = "unix:path=" + root + "/bus";
    if (root.isEmpty() || qgetenv("HOME") != root + "/home"
            || (address != privateAddress && !address.startsWith(privateAddress + ','))
            || qgetenv("DBUS_SYSTEM_BUS_ADDRESS") != "unix:path=" + root + "/no-system-bus"
            || qEnvironmentVariableIsSet("DISPLAY") || qEnvironmentVariableIsSet("WAYLAND_DISPLAY")
            || qEnvironmentVariableIsSet("WAYLAND_SOCKET") || qEnvironmentVariableIsSet("DBUS_STARTER_ADDRESS")
            || argc != 2 || qgetenv("GXDE_DAEMON_TEST_CASE") != argv[1]) {
        std::fputs("Run through daemon_services_bus.py with one isolated test case.\n", stderr);
        return 2;
    }
    QCoreApplication app(argc, argv);
    DaemonServicesTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "daemon_services_test.moc"
