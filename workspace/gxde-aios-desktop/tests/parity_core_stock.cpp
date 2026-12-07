// Headless stock-Host ownership witness. Run only through parity_core_stock.py.
// The fixture owns two real production start-host processes; it supplies no server,
// model, lifecycle adapter, injected readiness event or replacement authentication.
#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "ManagedHostRuntime.h"

#include <QCoreApplication>
#include <QDir>
#include <QEventLoop>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMap>
#include <QProcess>
#include <QProcessEnvironment>
#include <QTimer>
#include <QUrlQuery>
#include <QtTest>
#include <memory>
#include <utility>

namespace {
constexpr auto Root = "/tmp/g/parity-core";
const QStringList ProfileDirectories{QStringLiteral("HOME"), QStringLiteral("DSH_HOME"),
    QStringLiteral("DSH_AGENTS_HOME"), QStringLiteral("XDG_CONFIG_HOME"), QStringLiteral("XDG_DATA_HOME"),
    QStringLiteral("XDG_CACHE_HOME"), QStringLiteral("XDG_STATE_HOME"), QStringLiteral("XDG_RUNTIME_DIR"),
    QStringLiteral("TMPDIR")};

struct Reply { QJsonValue value; QString error; };
Reply rpc(DshTransport &transport, const QString &endpoint, const QJsonObject &args)
{
    QEventLoop loop;
    QTimer timeout;
    timeout.setSingleShot(true);
    Reply result{{}, QStringLiteral("Stock Host RPC timed out")};
    bool completed = false;
    QObject::connect(&timeout, &QTimer::timeout, &loop, &QEventLoop::quit);
    transport.rpc(endpoint, args, &loop, [&](QJsonValue value, QString error) {
        result = {std::move(value), std::move(error)};
        completed = true;
        loop.quit();
    });
    timeout.start(8000);
    if (!completed) loop.exec();
    return result;
}

QJsonArray inventory(const ChatEngine &chat)
{
    QMap<QString, QString> rows;
    for (int row = 0; row < chat.rowCount(); ++row) {
        const auto index = chat.index(row, 0);
        rows.insert(chat.data(index, ChatEngine::SessionIdRole).toString(),
                    chat.data(index, ChatEngine::TitleRole).toString());
    }
    QJsonArray result;
    for (auto it = rows.cbegin(); it != rows.cend(); ++it)
        result.append(QJsonObject{{"sessionId", it.key()}, {"title", it.value()}});
    return result;
}

QProcess *runningChild(const OwnedEngine &owned)
{
    for (auto *child : owned.findChildren<QProcess *>(QString(), Qt::FindDirectChildrenOnly))
        if (child->state() == QProcess::Running) return child;
    return nullptr;
}

class ExternalHost final : public QProcess
{
public:
    QUrl launchUrl;
    bool invalidOutput = false;
    ExternalHost()
    {
        setStandardInputFile(nullDevice());
        setStandardErrorFile(nullDevice());
        connect(this, &QProcess::readyReadStandardOutput, this, [this] {
            if (!launchUrl.isEmpty() || invalidOutput) { readAllStandardOutput(); return; }
            if (bytesAvailable() > 64 * 1024) { invalidOutput = true; readAllStandardOutput(); return; }
            while (canReadLine()) {
                auto line = readLine(8193);
                if (!line.endsWith('\n')) { invalidOutput = true; return; }
                if (!line.startsWith("dsh web: ")) continue;
                const auto url = QUrl::fromEncoded(line.sliced(9).trimmed(), QUrl::StrictMode);
                const QUrlQuery query(url);
                if (!url.isValid() || url.scheme() != QStringLiteral("http")
                    || url.host() != QStringLiteral("127.0.0.1") || url.port() < 1
                    || !url.userInfo().isEmpty() || url.hasFragment() || url.path() != QStringLiteral("/")
                    || query.queryItems().size() != 1 || query.queryItemValue(QStringLiteral("token")).isEmpty()) {
                    invalidOutput = true;
                    return;
                }
                launchUrl = url; // Private memory only; never included in evidence or Qt assertions.
                line.fill('\0');
                readAllStandardOutput();
                return;
            }
        });
    }
    ~ExternalHost() override { finish(); }
    bool finish()
    {
        if (state() == NotRunning) return exitStatus() == NormalExit && exitCode() == 0;
        terminate(); // Only this fixture's QProcess, never a discovered PID or process name.
        if (!waitForFinished(7000)) { kill(); waitForFinished(2000); return false; }
        return exitStatus() == NormalExit && exitCode() == 0;
    }
};
}

class ParityCoreStock final : public QObject
{
    Q_OBJECT
private slots:
    void restartRestoresInventoryAndProtectsExternalHost()
    {
        const QString root = QString::fromLatin1(Root);
        ExternalHost external;
        auto environment = QProcessEnvironment::systemEnvironment();
        for (const auto &key : ProfileDirectories)
            environment.insert(key, root + QStringLiteral("/external/") + key);
        external.setProcessEnvironment(environment);
        external.setWorkingDirectory(root + QStringLiteral("/external"));
        QSignalSpy externalExited(&external, &QProcess::finished);
        external.start(qEnvironmentVariable("GXDE_PARITY_CORE_NODE"),
            {qEnvironmentVariable("GXDE_PARITY_CORE_ENTRY"), QStringLiteral("web"), QStringLiteral("--no-open"),
             QStringLiteral("--host"), QStringLiteral("127.0.0.1"), QStringLiteral("--port"), QStringLiteral("0")});
        QTRY_VERIFY_WITH_TIMEOUT(!external.launchUrl.isEmpty() || external.invalidOutput
                                || external.state() == QProcess::NotRunning, 30000);
        QVERIFY2(!external.launchUrl.isEmpty() && !external.invalidOutput,
                 "External production Host failed to publish a private loopback launch credential");
        const auto externalPid = external.processId();
        DshTransport externalReader;
        externalReader.login(external.launchUrl);
        QTRY_VERIFY_WITH_TIMEOUT(externalReader.authenticated(), 8000);
        const auto externalCreated = rpc(externalReader, QStringLiteral("session/create"), {{"request", QJsonObject{}}});
        QVERIFY2(externalCreated.error.isEmpty(), qPrintable(externalCreated.error));
        const auto externalId = externalCreated.value.toObject().value("sessionId").toString();
        QVERIFY(!externalId.isEmpty());

        DshTransport transport;
        ChatEngine chat(&transport);
        auto owned = std::make_unique<OwnedEngine>(&transport, &chat);
        QSignalSpy inventories(&chat, &ChatEngine::sessionInventoryReady);
        owned->start();
        QTRY_VERIFY_WITH_TIMEOUT(owned->canRestart(), 30000);
        QVERIFY(transport.authenticated() && chat.connected() && !inventories.isEmpty());
        QCOMPARE(chat.rowCount(), 0);
        QStringList created;
        for (const auto *title : {"Parity managed first", "Parity managed second"}) {
            const auto made = rpc(transport, QStringLiteral("session/create"), {{"request", QJsonObject{}}});
            QVERIFY2(made.error.isEmpty(), qPrintable(made.error));
            const auto id = made.value.toObject().value("sessionId").toString();
            QVERIFY(!id.isEmpty());
            const auto renamed = rpc(transport, QStringLiteral("session/rename"),
                {{"request", QJsonObject{{"sessionId", id}, {"title", QString::fromLatin1(title)}}}});
            QVERIFY2(renamed.error.isEmpty(), qPrintable(renamed.error));
            created.append(id);
        }
        const auto beforeRefresh = inventories.size();
        chat.refresh();
        QTRY_VERIFY_WITH_TIMEOUT(inventories.size() > beforeRefresh, 8000);
        QCOMPARE(chat.rowCount(), 2);
        for (const auto &id : created) QVERIFY(chat.hasVerifiedSession(id));
        const auto before = inventory(chat);
        // A non-first session makes this distinguish restoration from default auto-selection.
        const auto selected = chat.data(chat.index(1, 0), ChatEngine::SessionIdRole).toString();
        chat.selectSession(selected);
        QCOMPARE(chat.selectedSessionId(), selected);
        auto *first = runningChild(*owned);
        QVERIFY(first);
        const auto oldPid = first->processId();
        const auto oldEpoch = chat.connectionEpoch();
        QSignalSpy oldExited(first, &QProcess::finished);
        QSignalSpy authenticated(&transport, &DshTransport::authReady);
        QStringList restartOrder;
        connect(first, &QProcess::finished, &chat, [&](int, QProcess::ExitStatus) {
            restartOrder.append(QStringLiteral("old-child-exited"));
        });
        const auto authOrder = connect(&transport, &DshTransport::authReady, &chat, [&] {
            restartOrder.append(QStringLiteral("replacement-authenticated"));
        });
        const auto beforeRestart = inventories.size();
        owned->restart();
        QVERIFY(!owned->canStart() && !owned->canRestart() && !owned->canStop());
        QTRY_VERIFY_WITH_TIMEOUT(owned->canRestart() && inventories.size() > beforeRestart, 30000);
        disconnect(authOrder);
        QCOMPARE(oldExited.size(), 1);
        QCOMPARE(oldExited.front().at(0).toInt(), 0);
        QCOMPARE(oldExited.front().at(1).toInt(), int(QProcess::NormalExit));
        QCOMPARE(authenticated.size(), 1);
        QCOMPARE(restartOrder, QStringList({QStringLiteral("old-child-exited"), QStringLiteral("replacement-authenticated")}));
        auto *second = runningChild(*owned);
        QVERIFY(second && second->processId() != oldPid);
        const auto newPid = second->processId();
        QVERIFY(transport.authenticated() && chat.connected() && chat.connectionEpoch() > oldEpoch);
        QVERIFY(inventory(chat) == before);
        QCOMPARE(chat.selectedSessionId(), selected);
        for (const auto &id : created) QVERIFY(chat.hasVerifiedSession(id));
        QCOMPARE(external.processId(), externalPid);
        QVERIFY(external.state() == QProcess::Running && externalExited.isEmpty());
        const auto externalLive = rpc(externalReader, QStringLiteral("session/list"), {{"_request", QJsonObject{}}});
        QVERIFY2(externalLive.error.isEmpty(), qPrintable(externalLive.error));
        const auto externalItems = externalLive.value.toObject().value("items").toArray();
        QCOMPARE(externalItems.size(), 1);
        QCOMPARE(externalItems.at(0).toObject().value("sessionId").toString(), externalId);

        // An explicit connection detaches the owned process. It grants no authority over the external Host.
        const auto beforeAttach = inventories.size();
        transport.login(external.launchUrl);
        QVERIFY(!owned->canRestart() && owned->canStop());
        QTRY_VERIFY_WITH_TIMEOUT(inventories.size() > beforeAttach && chat.hasVerifiedSession(externalId), 8000);
        QCOMPARE(chat.rowCount(), 1);
        QSignalSpy explicitRequests(&transport, &DshTransport::connectionRequested);
        QSignalSpy secondExited(second, &QProcess::finished);
        owned->restart();
        QCOMPARE(runningChild(*owned), second);
        QVERIFY(secondExited.isEmpty() && explicitRequests.isEmpty());
        // Exercise production destructor shutdown with a detached child, while keeping the external connection alive.
        owned.reset();
        QCOMPARE(secondExited.size(), 1);
        QCOMPARE(secondExited.front().at(0).toInt(), 0);
        QCOMPARE(secondExited.front().at(1).toInt(), int(QProcess::NormalExit));
        QVERIFY(transport.authenticated() && chat.connected() && explicitRequests.isEmpty());
        {
            OwnedEngine externalOnly(&transport, &chat);
            QVERIFY(externalOnly.canStart() && !externalOnly.canStop() && !externalOnly.canRestart());
            externalOnly.restart();
            externalOnly.stop();
        }
        const auto afterShutdown = rpc(transport, QStringLiteral("session/list"), {{"_request", QJsonObject{}}});
        QVERIFY2(afterShutdown.error.isEmpty(), qPrintable(afterShutdown.error));
        const auto remaining = afterShutdown.value.toObject().value("items").toArray();
        QCOMPARE(remaining.size(), 1);
        QCOMPARE(remaining.at(0).toObject().value("sessionId").toString(), externalId);
        QCOMPARE(external.processId(), externalPid);
        QVERIFY(external.state() == QProcess::Running && externalExited.isEmpty() && explicitRequests.isEmpty());
        QVERIFY2(external.finish(), "Fixture-owned external Host did not exit cleanly during owner cleanup");

        QFile receipt(root + QStringLiteral("/evidence/core.json"));
        QVERIFY(receipt.open(QIODevice::WriteOnly | QIODevice::NewOnly));
        const auto bytes = QJsonDocument(QJsonObject{
            {"status", "passed"}, {"stockRecipe", "scripts/start-host.mjs"},
            {"managedRuntimeBuild", bool(GXDE_DSH_MANAGED_RUNTIME)},
            {"oldManagedPid", oldPid}, {"replacementManagedPid", newPid}, {"externalPid", externalPid},
            {"oldManagedNormalExitCode", 0}, {"replacementAuthenticated", true},
            {"authoritativeInventory", before}, {"restoredNonFirstSessionId", selected},
            {"manualReconnectDuringRestart", false}, {"externalRestartRefused", true},
            {"externalAliveAfterDetachedOwnerDestruction", true}, {"externalOwnerCleanupNormalExitCode", 0},
            {"processAuthority", "Only retained QProcess handles; no PID/name lookup or process-group signals"},
            {"scope", "Empty synthetic sessions; no prompts, tools, provider calls or GUI actions"}
        }).toJson();
        QCOMPARE(receipt.write(bytes), bytes.size());
    }
};

int main(int argc, char **argv)
{
    QCoreApplication application(argc, argv);
    QCoreApplication::setOrganizationName(QStringLiteral("GXDE-Test"));
    QCoreApplication::setApplicationName(QStringLiteral("parity-core-stock"));
    const auto root = QString::fromLatin1(Root);
    if (qEnvironmentVariable("GXDE_PARITY_CORE_ISOLATED") != QStringLiteral("1")
        || QFileInfo(root).canonicalFilePath() != root) return 2;
    if (!qEnvironmentVariableIsSet("GXDE_PARITY_CORE_STAGED")) {
        const auto prefix = root + QStringLiteral("/application");
        const auto bin = QDir::cleanPath(prefix + u'/' + QStringLiteral(GXDE_PARITY_CORE_BINDIR));
        if (!bin.startsWith(prefix + u'/') || !QDir().mkpath(bin)) return 2;
        const auto executable = bin + QStringLiteral("/parity_core_stock");
        if (!QFile::copy(application.applicationFilePath(), executable)) return 2;
#if GXDE_DSH_MANAGED_RUNTIME
        const auto target = QDir::cleanPath(QDir(bin).filePath(QStringLiteral(GXDE_DSH_RUNTIME_RELATIVE_DIR)));
        if (!target.startsWith(prefix + u'/') || !QDir().mkpath(QFileInfo(target).path())
            || !QFile::link(root + QStringLiteral("/runtime"), target)) return 2;
#endif
        QProcess child;
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.insert(QStringLiteral("GXDE_PARITY_CORE_STAGED"), QStringLiteral("1"));
        child.setProcessEnvironment(environment);
        child.setWorkingDirectory(root + QStringLiteral("/managed"));
        child.setProcessChannelMode(QProcess::ForwardedChannels);
        child.start(executable, application.arguments().sliced(1));
        if (!child.waitForStarted(3000) || !child.waitForFinished(85000)) {
            child.kill();
            child.waitForFinished(2000);
            return 2;
        }
        return child.exitStatus() == QProcess::NormalExit ? child.exitCode() : 2;
    }
    ParityCoreStock test;
    return QTest::qExec(&test, argc, argv);
}

#include "parity_core_stock.moc"
