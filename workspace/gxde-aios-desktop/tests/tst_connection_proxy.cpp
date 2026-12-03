#include "net/DshTransport.h"
#include "preferences/ConnectionProxySettings.h"
#include <QCoreApplication>
#include <QFile>
#include <QSettings>
#include <QTemporaryDir>
#include <QUuid>
#include <QtTest>

namespace {
QString marker() { return QUuid::createUuid().toString(QUuid::Id128); }
QByteArray configBytes() {
    QFile file(QSettings().fileName());
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray{};
}
}

class ConnectionProxyTest : public QObject {
    Q_OBJECT
    QTemporaryDir sandbox;
private slots:
    void initTestCase() {
        QVERIFY(sandbox.isValid());
        qputenv("HOME", QFile::encodeName(sandbox.path()));
        qputenv("XDG_CONFIG_HOME", QFile::encodeName(sandbox.filePath("config")));
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, sandbox.filePath("config"));
        QCoreApplication::setOrganizationName(QStringLiteral("F142-local"));
    }
    void init() { QCoreApplication::setApplicationName(QString::fromLatin1(QTest::currentTestFunction())); }
    void coldLoadKeepsOnlyRoute() {
        const QString user = marker(), pass = marker();
        const auto dst = QStringLiteral("https://a.invalid:443"), via = QStringLiteral("http://127.0.0.1:12345");
        {
            DshTransport local; ConnectionProxySettings p(local);
            QVERIFY(p.mode() == u"direct");
            QVERIFY(p.save("http", dst, via, user, pass));
            const auto saved = configBytes();
            QVERIFY(!saved.isEmpty() && !saved.contains(user.toUtf8()) && !saved.contains(pass.toUtf8()));
            QSettings settings; settings.beginGroup("connectionProxy/desktop");
            const auto keys = settings.childKeys();
            QVERIFY(keys.size() == 3 && keys.contains("authority") && keys.contains("proxy") && keys.contains("mode"));
        }
        DshTransport cold; ConnectionProxySettings p(cold);
        QVERIFY(p.mode() == u"http" && p.authority() == dst && p.address() == via);
        QVERIFY(p.save("direct", {}, {}, {}, {}));
        DshTransport next; ConnectionProxySettings direct(next);
        QVERIFY(direct.mode() == u"direct" && direct.authority().isEmpty() && direct.address().isEmpty());
        const auto saved = configBytes();
        QVERIFY(!saved.contains(user.toUtf8()) && !saved.contains(pass.toUtf8()) && !saved.contains(dst.toUtf8()) && !saved.contains(via.toUtf8()));
    }
    void invalidInputPreservesRoute() {
        DshTransport local; ConnectionProxySettings p(local);
        const auto name = marker();
        const auto dst = QStringLiteral("https://a.invalid:443"), via = QStringLiteral("http://127.0.0.1:12345");
        QVERIFY(p.save("http", dst, via, {}, {}));
        const auto original = configBytes(); QVERIFY(!original.isEmpty());
        QVERIFY(!p.save("http", "https://a.invalid/?t=" + name, via, {}, {}));
        QVERIFY(!p.save("http", dst, "http://" + name + "@localhost", {}, {}));
        QVERIFY(!p.save("http", dst, via, {}, name));
        QVERIFY(!p.save("http", "http://a.invalid", via, {}, {}));
        QVERIFY(!p.save("http", "https://127.0.0.1", via, {}, {}));
        QVERIFY(!p.save("unknown", dst, via, {}, {}));
        QVERIFY(!p.status().contains(name));
        QVERIFY(configBytes() == original && p.mode() == u"http" && p.authority() == dst && p.address() == via);
    }
    void invalidStoredRouteFailsClosed() {
        QSettings settings; settings.setValue("connectionProxy/desktop/mode", "http");
        settings.setValue("connectionProxy/desktop/authority", "not-an-authority");
        settings.sync(); QVERIFY(settings.status() == QSettings::NoError);
        DshTransport local; ConnectionProxySettings p(local);
        QVERIFY(p.mode() == u"http" && p.authority().isEmpty());
        QVERIFY(!p.status().isEmpty() && !local.authenticated());
        const QString mark=marker();
        local.login(QUrl(QStringLiteral("https://unrouted.invalid/?token=") + mark));
        QVERIFY(!local.authenticating() && local.origin().isEmpty());
        QVERIFY(!local.statusText().contains(mark));
        QVERIFY(p.save("direct", {}, {}, {}, {}));
    }
};
QTEST_GUILESS_MAIN(ConnectionProxyTest)
#include "tst_connection_proxy.moc"
