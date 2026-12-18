#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "ManagedHostRuntime.h"

#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QSysInfo>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QUuid>
#include <QUrlQuery>
#include <QWebSocketServer>
#include <QtTest>
#include <csignal>
#include <cstdio>
#include <memory>
#include <unistd.h>

namespace {
// A loopback protocol peer and a disposable child exercise Qt ownership only.
// They do not stand in for the installed native DSH/browser lifecycle witness.
class LifecyclePeer final : public QObject
{
public:
    QTcpServer listener;
    QWebSocketServer websocket{QStringLiteral("owned-lifecycle-peer"), QWebSocketServer::NonSecureMode};
    QList<QPointer<QWebSocket>> sockets;

    LifecyclePeer()
    {
        connect(&listener, &QTcpServer::newConnection, this, [this] {
            while (auto *socket = listener.nextPendingConnection()) {
                connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
                connect(socket, &QTcpSocket::readyRead, this, [this, socket] { receive(socket); });
            }
        });
        connect(&websocket, &QWebSocketServer::newConnection, this, [this] {
            auto *socket = websocket.nextPendingConnection();
            sockets.append(socket);
            connect(socket, &QWebSocket::disconnected, socket, &QObject::deleteLater);
            connect(socket, &QWebSocket::textMessageReceived, this, [socket](const QString &text) {
                const auto frame = QJsonDocument::fromJson(text.toUtf8()).object();
                if (frame.value("type") != QStringLiteral("open")) return;
                const auto endpoint = frame.value("endpoint").toString();
                QJsonObject value;
                if (endpoint == "$events") {
                    value = {{"type", "ready"}, {"clientId", QUuid::createUuid().toString()},
                             {"host", QJsonObject{{"home", qEnvironmentVariable("HOME")}}}};
                } else if (endpoint == "workspace/follow") {
                    value = {{"type", "baseline"}, {"value", QJsonObject{
                        {"items", QJsonArray{}}, {"archivedSessionIds", QJsonArray{}}}}};
                } else if (endpoint == "session/control") {
                    value = {{"type", "baseline"}, {"value", QJsonObject{{"projections", QJsonObject{}}}}};
                } else return;
                socket->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
                    {"type", "item"}, {"streamId", frame.value("streamId")}, {"value", value}
                }).toJson(QJsonDocument::Compact)));
            });
        });
    }
    ~LifecyclePeer() override
    {
        for (const auto &socket : sockets) if (socket) { socket->disconnect(this); socket->abort(); }
    }
    bool start() { return listener.listen(QHostAddress::LocalHost, 0); }
    QUrl launchUrl() const
    {
        return QUrl(QStringLiteral("http://127.0.0.1:%1/?token=external-unit-token").arg(listener.serverPort()));
    }

private:
    static void respond(QTcpSocket *socket, int status, const QByteArray &body, const QByteArray &extra = {})
    {
        socket->write("HTTP/1.1 " + QByteArray::number(status)
                      + " Response\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                      + QByteArray::number(body.size()) + "\r\n" + extra + "\r\n" + body);
        socket->disconnectFromHost();
    }
    void receive(QTcpSocket *socket)
    {
        const auto bytes = socket->peek(socket->bytesAvailable());
        const auto split = bytes.indexOf("\r\n\r\n");
        if (split < 0) return;
        const auto headers = bytes.left(split);
        if (headers.toLower().contains("upgrade: websocket")) {
            socket->disconnect(this);
            websocket.handleConnection(socket);
            return;
        }
        qint64 length = 0;
        for (const auto &line : headers.split('\n'))
            if (line.toLower().startsWith("content-length:")) length = line.mid(15).trimmed().toLongLong();
        if (bytes.size() < split + 4 + length) return;
        socket->read(split + 4);
        const auto body = socket->read(length);
        const QUrl target(QString::fromUtf8(headers.split(' ').value(1)));
        if (QUrlQuery(target).hasQueryItem(QStringLiteral("token"))) {
            respond(socket, 302, {}, "Location: /\r\nSet-Cookie: dsh-auth-owned=v1.test; Path=/; HttpOnly\r\n");
            return;
        }
        if (!headers.contains("dsh-auth-owned=")) { respond(socket, 401, "{}"); return; }
        if (target.path() == "/dsh-go/v1/sessions/deletion") {
            respond(socket, 200, "{\"version\":1,\"supported\":false}");
            return;
        }
        if (body.isEmpty()) { respond(socket, 200, "{}"); return; }
        const auto envelope = QJsonDocument::fromJson(body).object();
        const auto endpoint = envelope.value("method").toString();
        QJsonObject value;
        if (endpoint == "session/list") value = {{"items", QJsonArray{}}};
        else if (endpoint == "session/modelCatalog") value = {{"groups", QJsonArray{}}};
        else if (endpoint == "permissionPresets/catalog") value = {{"options", QJsonArray{}}};
        respond(socket, 200, QJsonDocument(QJsonObject{{"type", "server-response"},
            {"rpcId", envelope.value("rpcId")},
            {"result", QJsonObject{{"ok", true}, {"value", value}}}}).toJson(QJsonDocument::Compact));
    }
};

bool save(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly | QIODevice::Truncate) && file.write(bytes) == bytes.size();
}

volatile std::sig_atomic_t childStopped = 0;
void stopChild(int) { childStopped = 1; }

int runLifecycleChild(QCoreApplication &application)
{
    const auto arguments = application.arguments();
    if (arguments.sliced(2) == QStringList{QStringLiteral("--check-computer-use")}) {
        if (qEnvironmentVariableIsSet("NODE_OPTIONS") || qEnvironmentVariableIsSet("NODE_PATH")) return 62;
        QFile result(QFileInfo(arguments.at(1)).dir().filePath(QStringLiteral("probe.json")));
        if (!result.open(QIODevice::ReadOnly)) return 63;
        const auto bytes = result.readAll();
        return std::fwrite(bytes.constData(), 1, bytes.size(), stdout) == size_t(bytes.size()) ? 0 : 64;
    }
    // Check each generation independently, including after a component disappears.
    QFile expected(qEnvironmentVariable("GXDE_TEST_OWNED_ROOT") + "/expected-flags");
    if (!expected.open(QIODevice::ReadOnly)) return 65;
    const auto flags = expected.readAll();
    if (arguments.count(QStringLiteral("--browser-use")) != int(flags.contains("browser"))
        || arguments.count(QStringLiteral("--computer-use")) != int(flags.contains("computer"))) return 65;
    if (std::signal(SIGTERM, stopChild) == SIG_ERR) return 66;
    const auto token = (QUuid::createUuid().toRfc4122() + QUuid::createUuid().toRfc4122())
                           .toBase64(QByteArray::Base64UrlEncoding | QByteArray::OmitTrailingEquals);
    QFile output;
    if (!output.open(stdout, QIODevice::WriteOnly)) return 67;
    output.write("dsh web: http://127.0.0.1:" + qgetenv("GXDE_TEST_OWNED_PORT") + "/?token=" + token + '\n');
    output.flush();
    QTimer shutdown;
    QObject::connect(&shutdown, &QTimer::timeout, &application, [&application] {
        if (childStopped) application.quit();
    });
    shutdown.start(5);
    return application.exec();
}
}

class OwnedEngineTest final : public QObject
{
    Q_OBJECT
    QString sandbox, runtime, ambient;
    QJsonObject metadata;

    bool saveManifest() const
    {
        return save(runtime + "/gxde-host-runtime.json", QJsonDocument(metadata).toJson());
    }
    void selectPeer(const LifecyclePeer &peer, bool browser, bool computer = false)
    {
        qputenv("GXDE_TEST_OWNED_PORT", QByteArray::number(peer.listener.serverPort()));
        QVERIFY(save(sandbox + "/expected-flags", QByteArray(browser ? "browser" : "") + (computer ? "computer" : "")));
    }

private slots:
    void initTestCase()
    {
        sandbox = QFileInfo(qEnvironmentVariable("GXDE_TEST_OWNED_ROOT")).canonicalFilePath();
        QVERIFY(!sandbox.isEmpty());
        QVERIFY(QCoreApplication::applicationFilePath().startsWith(sandbox + '/'));
#if GXDE_DSH_MANAGED_RUNTIME
        runtime = QDir::cleanPath(QDir(QCoreApplication::applicationDirPath()).filePath(
            QStringLiteral(GXDE_DSH_RUNTIME_RELATIVE_DIR)));
#else
        runtime = sandbox + "/runtime";
#endif
        QVERIFY(runtime.startsWith(sandbox + '/'));
        ambient = sandbox + "/ambient";
        QVERIFY(QDir().mkpath(ambient));
        QVERIFY(::link(QFile::encodeName(QCoreApplication::applicationFilePath()).constData(),
                       QFile::encodeName(ambient + "/node").constData()) == 0);
        QVERIFY(save(ambient + "/fixture.mjs", "// Disposable lifecycle fixture, not a DSH runtime.\n"));
        QVERIFY(QFile::setPermissions(ambient + "/fixture.mjs", QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        QVERIFY(QFile::link(ambient + "/fixture.mjs", ambient + "/dsh"));
        QCoreApplication::setOrganizationName(QStringLiteral("GXDE-Test"));
        QCoreApplication::setApplicationName(QStringLiteral("owned-engine"));
    }
    void init()
    {
        const QFileInfo runtimeInfo(runtime);
        if (runtimeInfo.isSymLink()) QVERIFY(QFile::remove(runtime));
        else if (runtimeInfo.exists()) QVERIFY(QDir(runtime).removeRecursively());
        QVERIFY(QDir().mkpath(runtime + "/bin"));
        QVERIFY(QDir().mkpath(runtime + "/scripts"));
        QVERIFY(::link(QFile::encodeName(QCoreApplication::applicationFilePath()).constData(),
                       QFile::encodeName(runtime + "/bin/node").constData()) == 0);
        QVERIFY(save(runtime + "/scripts/fixture.mjs", "// Disposable lifecycle fixture.\n"));
        QVERIFY(save(runtime + "/bin/browser", "Browser path admission fixture; never executed.\n"));
        QVERIFY(QFile::setPermissions(runtime + "/bin/browser", QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        auto architecture = QSysInfo::buildCpuArchitecture();
        if (architecture == "x86_64") architecture = QStringLiteral("x64");
        else if (architecture == "aarch64") architecture = QStringLiteral("arm64");
        else if (architecture == "i386") architecture = QStringLiteral("ia32");
        metadata = {{"schemaVersion", 1}, {"platform", QStringLiteral(GXDE_DSH_RUNTIME_PLATFORM)}, {"arch", architecture},
                    {"node", "bin/node"}, {"entry", "scripts/fixture.mjs"},
                    {"browserExecutable", "bin/browser"}, {"versions", QJsonObject{{"node", "24.12.0"}}}};
        QVERIFY(saveManifest());
        // These are valid alternative launch paths: managed refusal must not use them.
        qputenv("GXDE_DSH_NODE", QFile::encodeName(ambient + "/node"));
        qputenv("GXDE_DSH_CLI", QFile::encodeName(ambient + "/fixture.mjs"));
        qputenv("PATH", QFile::encodeName(ambient));
        qunsetenv("NODE_PATH");
        qunsetenv("NODE_OPTIONS");
    }

    void defaultOffCanStartWithoutBrowser()
    {
        metadata.insert("browserExecutable", QJsonValue::Null);
        QVERIFY(saveManifest());
        QVERIFY(QFile::remove(runtime + "/bin/browser"));
        LifecyclePeer peer;
        QVERIFY(peer.start());
        selectPeer(peer, false);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        QVERIFY(!owned.browserUseSupported());
        QVERIFY(!owned.computerUseSupported());
        owned.setBrowserUseEnabled(true);
        owned.setComputerUseEnabled(true);
        QVERIFY(!owned.computerUseEnabled());
        QVERIFY(!owned.browserUseEnabled());
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QVERIFY(transport.authenticated() && chat.connected());
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!owned.hasProcess(), 3000);
        QVERIFY(!transport.authenticated() && owned.canStart());
    }

    void choiceLocksThroughRestartAndStop()
    {
        LifecyclePeer peer;
        QVERIFY(peer.start());
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.setBrowserUseEnabled(true);
        const bool selected = owned.browserUseSupported();
        QCOMPARE(owned.browserUseEnabled(), selected);
        selectPeer(peer, selected);
        owned.start();
        QVERIFY(owned.hasProcess() && !owned.canStart());
        owned.setBrowserUseEnabled(!selected);
        QCOMPARE(owned.browserUseEnabled(), selected);
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        const auto firstPid = owned.findChild<QProcess *>()->processId();
        // The ambient environment no longer points at our peer. Restart must keep the snapshot.
        qunsetenv("GXDE_TEST_OWNED_PORT");
        owned.restart();
        QVERIFY(owned.hasProcess() && !owned.canStart());
        owned.setBrowserUseEnabled(!selected);
        QCOMPARE(owned.browserUseEnabled(), selected);
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QVERIFY(owned.findChild<QProcess *>()->processId() != firstPid);
        QVERIFY(transport.authenticated() && chat.connected());
        owned.stop();
        owned.setBrowserUseEnabled(!selected);
        QCOMPARE(owned.browserUseEnabled(), selected);
        QTRY_VERIFY_WITH_TIMEOUT(!owned.hasProcess(), 3000);
        owned.setBrowserUseEnabled(false);
        QVERIFY(!owned.browserUseEnabled());
        selectPeer(peer, false);
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!owned.hasProcess(), 3000);
        owned.setBrowserUseEnabled(true);
        OwnedEngine next(&transport, &chat);
        QVERIFY(!next.browserUseEnabled()); // No auto-enable persisted between instances.
    }

    void authenticatedExternalConnectionHasNoProcessAuthority()
    {
        LifecyclePeer peer;
        QVERIFY(peer.start());
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        QSignalSpy inventory(&chat, &ChatEngine::sessionInventoryReady);
        transport.login(peer.launchUrl());
        QTRY_VERIFY_WITH_TIMEOUT(!inventory.isEmpty(), 3000);
        QVERIFY(transport.authenticated() && chat.connected());
        QVERIFY(!owned.hasProcess() && !owned.canStop() && !owned.canRestart());
        owned.stop();
        owned.restart();
        QVERIFY(transport.authenticated() && chat.connected() && owned.canStart());
    }

    void explicitConnectionChoiceRevokesOwnedRestart_data()
    {
        QTest::addColumn<QString>("choice");
        QTest::newRow("same-address-login") << QStringLiteral("login");
        QTest::newRow("invalid-login-keeps-current-connection") << QStringLiteral("invalid");
        QTest::newRow("explicit-logout") << QStringLiteral("logout");
    }
    void explicitConnectionChoiceRevokesOwnedRestart()
    {
        QFETCH(QString, choice);
        LifecyclePeer peer;
        QVERIFY(peer.start());
        selectPeer(peer, false);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        auto *process = owned.findChild<QProcess *>();
        QSignalSpy exited(process, &QProcess::finished);
        if (choice == QStringLiteral("login")) transport.login(peer.launchUrl());
        else if (choice == QStringLiteral("invalid")) transport.login(QUrl(QStringLiteral("not-a-launch-link")));
        else transport.logout();
        QVERIFY(owned.hasProcess() && owned.canStop() && !owned.canRestart());
        if (choice != QStringLiteral("logout"))
            QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated() && chat.connected(), 3000);
        QSignalSpy requests(&transport, &DshTransport::connectionRequested);
        owned.restart();
        QCOMPARE(owned.findChild<QProcess *>(), process);
        QCOMPARE(process->state(), QProcess::Running);
        QVERIFY(exited.isEmpty() && requests.isEmpty());
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!owned.hasProcess(), 3000);
        QCOMPARE(exited.size(), 1);
        QVERIFY(requests.isEmpty()); // Stopping the detached child must not log out the chosen connection.
        QCOMPARE(transport.authenticated(), choice != QStringLiteral("logout"));
    }

    void externalConnectionDuringRestartCancelsReplacement()
    {
        LifecyclePeer managed, external;
        QVERIFY(managed.start() && external.start());
        selectPeer(managed, false);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QSignalSpy exited(owned.findChild<QProcess *>(), &QProcess::finished);
        owned.restart();
        QVERIFY(!owned.canStart() && !owned.canRestart() && !owned.canStop());
        // The explicit choice arrives while the original QProcess is stopping.
        transport.login(external.launchUrl());
        QTRY_VERIFY_WITH_TIMEOUT(!owned.hasProcess() && transport.authenticated() && chat.connected(), 3000);
        QCOMPARE(exited.size(), 1);
        QCOMPARE(exited.front().front().toInt(), 0);
        QCOMPARE(transport.origin().port(), external.listener.serverPort());
        QVERIFY(owned.canStart() && !owned.canRestart() && !owned.canStop());
    }

    void parentShutdownStopsOnlyDetachedOwnedChild()
    {
        LifecyclePeer managed, external;
        QVERIFY(managed.start() && external.start());
        selectPeer(managed, false);
        DshTransport transport;
        ChatEngine chat(&transport);
        auto owned = std::make_unique<OwnedEngine>(&transport, &chat);
        owned->start();
        QTRY_VERIFY_WITH_TIMEOUT(owned->canRestart(), 3000);
        QSignalSpy exited(owned->findChild<QProcess *>(), &QProcess::finished);
        transport.login(external.launchUrl());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated() && chat.connected(), 3000);
        QVERIFY(owned->canStop() && !owned->canRestart());
        QSignalSpy requests(&transport, &DshTransport::connectionRequested);
        owned.reset();
        QCOMPARE(exited.size(), 1);
        QCOMPARE(exited.front().front().toInt(), 0);
        QVERIFY(transport.authenticated() && chat.connected() && requests.isEmpty());
        QCOMPARE(transport.origin().port(), external.listener.serverPort());
    }

#if GXDE_DSH_MANAGED_RUNTIME
    void staleBrowserChoice_data()
    {
        QTest::addColumn<QString>("fault");
        for (const auto *fault : {"omitted", "null", "missing", "nonexecutable", "directory", "absolute", "parent", "symlink"})
            QTest::newRow(fault) << QString::fromLatin1(fault);
    }
    void staleBrowserChoice()
    {
        QFETCH(QString, fault);
        LifecyclePeer peer;
        QVERIFY(peer.start());
        selectPeer(peer, false);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        QVERIFY(owned.browserUseSupported());
        owned.setBrowserUseEnabled(true);
        QVERIFY(owned.browserUseEnabled());
        const auto browser = runtime + "/bin/browser";
        if (fault == "omitted") metadata.remove("browserExecutable");
        else if (fault == "null") metadata.insert("browserExecutable", QJsonValue::Null);
        else if (fault == "nonexecutable") QVERIFY(QFile::setPermissions(browser, QFile::ReadOwner));
        else if (fault == "directory") metadata.insert("browserExecutable", "bin");
        else if (fault == "absolute") metadata.insert("browserExecutable", ambient + "/node");
        else if (fault == "parent") metadata.insert("browserExecutable", "bin/../bin/browser");
        else {
            QVERIFY(QFile::remove(browser));
            if (fault == "symlink") QVERIFY(QFile::link(ambient + "/node", browser));
        }
        QVERIFY(saveManifest());
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QVERIFY(!owned.browserUseSupported() && !owned.browserUseEnabled());
        owned.restart();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QVERIFY(transport.authenticated() && chat.connected());
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canStart(), 3000);
        owned.setBrowserUseEnabled(true);
        QVERIFY(!owned.browserUseEnabled());
    }

    void computerUseSelection_data()
    {
        QTest::addColumn<QString>("loss");
        for (const auto *loss : {"none", "browser", "computer", "wrong-provider", "before-start"})
            QTest::newRow(loss) << QString::fromLatin1(loss);
    }
    void computerUseSelection()
    {
        QFETCH(QString, loss);
        QJsonObject identity{{"schemaVersion", 2}, {"package", "test-package"}, {"provider", "test-provider"}};
        metadata.insert("computerUse", identity);
        QVERIFY(saveManifest());
        identity.insert("platform", metadata.value("platform"));
        identity.insert("arch", metadata.value("arch"));
        const auto result = runtime + "/scripts/probe.json";
        QVERIFY(save(result, QJsonDocument(identity).toJson()));
        qputenv("NODE_OPTIONS", "test-untrusted");
        qputenv("NODE_PATH", QFile::encodeName(ambient));
        LifecyclePeer peer;
        QVERIFY(peer.start());
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.refreshCapabilities();
        QTRY_VERIFY_WITH_TIMEOUT(owned.computerUseSupported(), 3000);
        QVERIFY(!owned.computerUseEnabled());
        owned.setComputerUseEnabled(true);
        owned.setBrowserUseEnabled(true);
        QVERIFY(owned.computerUseEnabled() && owned.browserUseEnabled());
        if (loss == "before-start") QVERIFY(QFile::remove(result));
        selectPeer(peer, true, loss != "before-start");
        owned.start();
        owned.setComputerUseEnabled(false);
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QCOMPARE(owned.computerUseEnabled(), loss != "before-start");
        owned.setComputerUseEnabled(false);
        const bool computer = loss == "none" || loss == "browser";
        if (loss == "browser") QVERIFY(QFile::remove(runtime + "/bin/browser"));
        if (loss == "computer") QVERIFY(QFile::remove(result));
        if (loss == "wrong-provider") {
            identity.insert("provider", "another-provider");
            QVERIFY(save(result, QJsonDocument(identity).toJson()));
        }
        selectPeer(peer, loss != "browser", computer);
        owned.restart();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QVERIFY(transport.authenticated() && chat.connected());
        QCOMPARE(owned.browserUseEnabled(), loss != "browser");
        QCOMPARE(owned.computerUseEnabled(), computer);
        QCOMPARE(owned.computerUseSupported(), computer);
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canStart(), 3000);
        OwnedEngine next(&transport, &chat);
        QVERIFY(!next.computerUseEnabled());
    }

    void managedDependencyRefusal_data()
    {
        QTest::addColumn<QString>("fault");
        for (const auto *fault : {"missing-runtime", "missing-manifest", "malformed-manifest", "schema", "platform", "arch",
                                 "missing-node", "nonexecutable-node", "missing-entry", "absolute-node", "parent-node",
                                 "node-symlink", "entry-symlink", "manifest-symlink"})
            QTest::newRow(fault) << QString::fromLatin1(fault);
#ifdef Q_OS_MACOS
        QTest::newRow("runtime-symlink") << QStringLiteral("runtime-symlink");
#endif
    }
    void managedDependencyRefusal()
    {
        QFETCH(QString, fault);
        if (fault == "schema") metadata.insert("schemaVersion", 2);
        else if (fault == "platform") metadata.insert("platform",
            QStringLiteral(GXDE_DSH_RUNTIME_PLATFORM) == QStringLiteral("darwin")
                ? QStringLiteral("linux") : QStringLiteral("darwin"));
        else if (fault == "arch") metadata.insert("arch", "different-architecture");
        else if (fault == "absolute-node") metadata.insert("node", ambient + "/node");
        else if (fault == "parent-node") metadata.insert("node", QDir(runtime).relativeFilePath(ambient + "/node"));
        QVERIFY(saveManifest());
        if (fault == "missing-runtime") QVERIFY(QDir(runtime).removeRecursively());
#ifdef Q_OS_MACOS
        else if (fault == "runtime-symlink") {
            // A sibling sharing the Contents prefix is still outside the bundle's Contents.
            const auto outside = QFileInfo(QCoreApplication::applicationDirPath()).dir().path() + "-outside";
            QVERIFY(QDir().rename(runtime, outside));
            QVERIFY(QFile::link(outside, runtime));
        }
#endif
        else if (fault == "missing-manifest") QVERIFY(QFile::remove(runtime + "/gxde-host-runtime.json"));
        else if (fault == "malformed-manifest") QVERIFY(save(runtime + "/gxde-host-runtime.json", "not JSON"));
        else if (fault == "missing-node" || fault == "nonexecutable-node" || fault == "node-symlink") {
            QVERIFY(QFile::remove(runtime + "/bin/node"));
            if (fault == "node-symlink") QVERIFY(QFile::link(ambient + "/node", runtime + "/bin/node"));
            if (fault == "nonexecutable-node") QVERIFY(save(runtime + "/bin/node", "not executable"));
        } else if (fault == "missing-entry" || fault == "entry-symlink") {
            QVERIFY(QFile::remove(runtime + "/scripts/fixture.mjs"));
            if (fault == "entry-symlink") QVERIFY(QFile::link(ambient + "/fixture.mjs", runtime + "/scripts/fixture.mjs"));
        } else if (fault == "manifest-symlink") {
            const auto outside = sandbox + "/escaped-manifest.json";
            QVERIFY(QFile::copy(runtime + "/gxde-host-runtime.json", outside));
            QVERIFY(QFile::remove(runtime + "/gxde-host-runtime.json"));
            QVERIFY(QFile::link(outside, runtime + "/gxde-host-runtime.json"));
        }
        LifecyclePeer peer;
        QVERIFY(peer.start());
        selectPeer(peer, false);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        QSignalSpy connections(&transport, &DshTransport::connectionRequested);
        QVERIFY(!owned.browserUseSupported() && !owned.computerUseSupported());
        owned.start();
        QVERIFY(!owned.hasProcess() && owned.canStart() && !owned.canRestart());
        QVERIFY(!transport.authenticated() && connections.isEmpty());
        QVERIFY2(owned.statusText().contains(QStringLiteral("运行时")), qPrintable(owned.statusText()));
        // Repeat without overrides: an ambient PATH host is equally forbidden.
        qunsetenv("GXDE_DSH_NODE");
        qunsetenv("GXDE_DSH_CLI");
        owned.start();
        QVERIFY(!owned.hasProcess() && connections.isEmpty());
    }

    void restartRefusesRemovedManagedDependency_data()
    {
        QTest::addColumn<QString>("missing");
        QTest::newRow("entry-removed") << QStringLiteral("scripts/fixture.mjs");
        QTest::newRow("node-removed") << QStringLiteral("bin/node");
    }
    void restartRefusesRemovedManagedDependency()
    {
        QFETCH(QString, missing);
        LifecyclePeer peer;
        QVERIFY(peer.start());
        selectPeer(peer, true);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.setBrowserUseEnabled(true);
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 3000);
        QVERIFY(QFile::remove(runtime + '/' + missing));
        owned.restart();
        QTRY_VERIFY_WITH_TIMEOUT(!owned.hasProcess(), 3000);
        QVERIFY(owned.canStart() && !owned.canRestart() && !transport.authenticated());
        QVERIFY(owned.browserUseEnabled());
        QVERIFY2(owned.statusText().contains(QStringLiteral("运行时")), qPrintable(owned.statusText()));
    }
#endif
};

int main(int argc, char **argv)
{
    QCoreApplication application(argc, argv);
    if (application.arguments().value(1).endsWith(QStringLiteral("/fixture.mjs")))
        return runLifecycleChild(application);
    if (!qEnvironmentVariableIsSet("GXDE_TEST_OWNED_ROOT")) {
        // Run from a disposable installed-style tree. Never mutate the prepared
        // payload, build directory runtime, or any real installed desktop.
        QTemporaryDir sandbox(QDir::temp().filePath(QStringLiteral("gxde-owned-engine-XXXXXX")));
        if (!sandbox.isValid()) return 2;
#if GXDE_DSH_MANAGED_RUNTIME && defined(Q_OS_MACOS)
        const auto bin = sandbox.filePath(QStringLiteral("gxde-aios-desktop.app/Contents/MacOS"));
#else
        const auto bin = sandbox.filePath(QStringLiteral(GXDE_OWNED_TEST_BINDIR));
#endif
        const auto executable = bin + "/tst_owned_engine";
        if (!QDir().mkpath(bin) || !QFile::copy(application.applicationFilePath(), executable)) return 2;
        QProcess child;
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.insert("GXDE_TEST_OWNED_ROOT", sandbox.path());
        for (const auto *name : {"HOME", "DSH_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"})
            environment.insert(QString::fromLatin1(name), sandbox.filePath(QString::fromLatin1(name)));
        child.setProcessEnvironment(environment);
        child.setWorkingDirectory(sandbox.path());
        child.setProcessChannelMode(QProcess::ForwardedChannels);
        child.start(executable, application.arguments().sliced(1));
        if (!child.waitForStarted(3000) || !child.waitForFinished(25000)) return 2;
        return child.exitStatus() == QProcess::NormalExit ? child.exitCode() : 2;
    }
    OwnedEngineTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "tst_owned_engine.moc"
