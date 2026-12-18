// Opt-in integration witness: real OwnedEngine -> production DSH -> stdio MCP.
// Requires GXDE_MCP_TEST_ROOT, GXDE_MCP_TEST_NODE and a private X11 display.
#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "preferences/McpStdioSettings.h"

#include <QDir>
#include <QEventLoop>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QHostAddress>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QTcpSocket>
#include <QTimer>
#include <QtTest>
#include <memory>

namespace {
QByteArray bytes(const QString &path) {
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}
bool put(const QString &path, const QByteArray &body) {
    QFile file(path);
    return file.open(QIODevice::WriteOnly | QIODevice::Truncate)
        && file.setPermissions(QFile::ReadOwner | QFile::WriteOwner)
        && file.write(body) == body.size() && file.flush();
}
QJsonObject probe(const QString &root, bool call = false) {
    const auto port = QJsonDocument::fromJson(bytes(root + "/probe.json")).object()["port"].toInt();
    QTcpSocket socket;
    socket.connectToHost(QHostAddress::LocalHost, port);
    if (!socket.waitForConnected(2000)) return {};
    socket.write(call ? "{\"call\":true}\n" : "{}\n");
    QByteArray reply;
    while (!reply.contains('\n') && socket.waitForReadyRead(6000)) reply += socket.readAll();
    return QJsonDocument::fromJson(reply).object();
}
struct Reply { QJsonValue value; QString error; };
Reply rpc(DshTransport &transport, const QString &endpoint, const QJsonObject &args) {
    QEventLoop loop;
    QTimer timer;
    timer.setSingleShot(true);
    bool done = false;
    Reply reply{{}, QStringLiteral("timeout")};
    QObject::connect(&timer, &QTimer::timeout, &loop, &QEventLoop::quit);
    transport.rpc(endpoint, args, &loop, [&](QJsonValue value, QString error) {
        reply = {std::move(value), std::move(error)}; done = true; loop.quit();
    });
    timer.start(5000);
    if (!done) loop.exec();
    return reply;
}
}

class McpStartupStock final : public QObject {
    Q_OBJECT
    QString root, caseRoot, node;
    QByteArray sample;
    const QString source = QStringLiteral(GXDE_MCP_SOURCE_DIR);

    void configureHome(const QString &name, bool fatal = false) {
        caseRoot = root + '/' + name;
        QVERIFY(QDir().mkpath(caseRoot));
        for (const auto *key : {"HOME", "USERPROFILE", "DSH_HOME", "DSH_AGENTS_HOME", "XDG_CONFIG_HOME",
                               "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "TMPDIR"}) {
            const auto path = caseRoot + '/' + QString::fromLatin1(key);
            QVERIFY(QDir().mkpath(path));
            QVERIFY(QFile::setPermissions(path, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
            qputenv(key, QFile::encodeName(path));
        }
        qputenv("GXDE_MCP_TEST_CASE", QFile::encodeName(caseRoot));
        QVERIFY(QDir::setCurrent(caseRoot));
        QJsonArray patches;
        for (const auto *id : {"session-title-llm", "llm-deepseek", "llm-deepseek-account", "llm-pi-ai",
                               "web-search-deepseek", "web-deepseek-api", "web-fetch-http", "session-telemetry-otel",
                               "desktop-product-telemetry", "product-analytics", "workspace-changes",
                               "directory-picker", "open-in-app"})
            patches.append(QJsonObject{{"id", id}, {"disabled", true}});
        patches.append(QJsonObject{{"id", "web-runtime"}, {"config", QJsonObject{{"openBrowser", false}, {"surfaceContext", false}}}});
        patches.append(QJsonObject{{"id", "session-controller"}, {"config", QJsonObject{{"nativeOpen", false}}}});
        patches.append(QJsonObject{{"insert", QJsonArray{QJsonObject{{"id", "r127-mcp-probe"},
            {"name", QUrl::fromLocalFile(source + "/tests/mcp_startup_probe.mjs").toString()}}}}});
        if (fatal) {
            // Native overlays use name as a match guard, not as a module replacement.
            // A throwing disabled expression is a required-entry failure, never an opt-out.
            patches.append(QJsonObject{{"id", "webserver"}, {"disabled", QJsonObject{
                {"__jsExpr", "(() => { throw new Error('Synthetic required startup failure'); })()"}}}});
        }
        QVERIFY(put(qEnvironmentVariable("DSH_HOME") + "/cordis.patch.yml", QJsonDocument(patches).toJson()));
    }
    QVariantMap row(McpStdioSettings &page, const QString &name) {
        for (const auto &entry : page.entries()) if (entry.toMap()["name"] == name) return entry.toMap();
        return {};
    }
    void capture(McpStdioSettings &page, OwnedEngine &owned, const QString &stage, bool failed) {
        QQmlEngine engine;
        QQmlComponent component(&engine);
        component.setData(R"(
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
ApplicationWindow {
    id: window
    required property var controller
    required property var owned
    visible: true
    width: 960; height: 720
    title: "MCP stdio — isolated synthetic startup"
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 24
        Label { Layout.fillWidth: true; text: window.owned.statusText; wrapMode: Text.WordWrap }
        McpStdioPage { Layout.fillWidth: true; controller: window.controller; editing: true }
        Item { Layout.fillHeight: true }
    }
})", QUrl::fromLocalFile(source + "/qml/r127-consumer.qml"));
        QVERIFY2(component.isReady(), qPrintable(component.errorString()));
        std::unique_ptr<QObject> object(component.createWithInitialProperties({
            {"controller", QVariant::fromValue(&page)}, {"owned", QVariant::fromValue(&owned)}}));
        QVERIFY2(object, qPrintable(component.errorString()));
        auto *window = qobject_cast<QQuickWindow *>(object.get());
        QVERIFY(window && QTest::qWaitForWindowExposed(window));
        QSignalSpy rendered(window, &QQuickWindow::frameSwapped);
        window->update();
        QTRY_VERIFY_WITH_TIMEOUT(!rendered.isEmpty(), 2000);
        const auto image = window->grabWindow();
        QVERIFY(!image.isNull());
        QVERIFY(image.save(caseRoot + '/' + stage + ".png"));
        QStringList labels;
        QList<QQuickItem *> pending{window->contentItem()};
        while (!pending.isEmpty()) {
            auto *item = pending.takeLast();
            if (!item->isVisible()) continue;
            labels.append(item->property("text").toString());
            pending.append(item->childItems());
        }
        const auto visibleText = labels.join('\n');
        QVERIFY(put(caseRoot + '/' + stage + "-text.txt", visibleText.toUtf8()));
        QCOMPARE(visibleText.contains(QStringLiteral("MCP stdio 启动失败")), failed);
        QVERIFY(!visibleText.contains("synthetic-private-marker"));
    }
private slots:
    void initTestCase() {
        root = qEnvironmentVariable("GXDE_MCP_TEST_ROOT");
        node = qEnvironmentVariable("GXDE_MCP_TEST_NODE");
        QVERIFY(!root.isEmpty() && QFileInfo(root).canonicalFilePath() == root);
        QVERIFY(QFileInfo(node).isExecutable());
        QVERIFY(qEnvironmentVariable("HOME").startsWith(root + '/'));
        sample = bytes(source + "/tests/f115/readonly.mjs");
        QVERIFY(!sample.isEmpty());
    }
    void isolatedFailure_data() {
        QTest::addColumn<QString>("failure");
        QTest::addColumn<bool>("healthy");
        QTest::newRow("missing-pair") << QStringLiteral("missing") << true;
        QTest::newRow("non-executable-pair") << QStringLiteral("non-executable") << true;
        QTest::newRow("activation-pair") << QStringLiteral("activation") << true;
        QTest::newRow("all-unavailable") << QStringLiteral("missing") << false;
        QTest::newRow("all-activation") << QStringLiteral("activation") << false;
    }
    void isolatedFailure() {
        QFETCH(QString, failure);
        QFETCH(bool, healthy);
        configureHome(QString::fromLatin1(QTest::currentDataTag()));
        const auto patchPath = qEnvironmentVariable("DSH_HOME") + "/gxde-desktop-mcp-stdio.json";
        const auto recoverable = caseRoot + "/recoverable.mjs";
        const auto executable = caseRoot + "/stdio-service";
        const auto executableBody = "#!" + QFile::encodeName(node) + '\n' + sample;
        QVERIFY(put(recoverable, "process.exit(41);\n"));
        QVERIFY(put(executable, executableBody));
        QVERIFY(QFile::setPermissions(executable, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        auto input = [&](const QString &name, bool bad) {
            const bool direct = bad && failure != "activation";
            return QJsonObject{{"name", name}, {"command", direct ? executable : node},
                {"args", direct ? QJsonArray{"--stdio", "synthetic-private-marker"}
                    : QJsonArray{bad ? recoverable : source + "/tests/f115/readonly.mjs", "--stdio", "synthetic-private-marker"}},
                {"env", QJsonObject{{"F115_SAMPLE", "public"}, {"F115_PAIR_SERVICE", name}, {"R127_PUBLIC", "synthetic-private-marker"}}}};
        };
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        McpStdioSettings page(owned);
        QVERIFY(page.readLocal());
        QJsonArray inputs;
        inputs.append(input("f115_note", !healthy));
        inputs.append(input("f115_peer", true));
        QVERIFY(page.saveDisabled(QString::fromUtf8(QJsonDocument(inputs).toJson())));
        QVERIFY(!page.setEnabled("f115_peer", true, false));
        QVERIFY(!owned.hasProcess());
        QVERIFY(!QFileInfo::exists(caseRoot + "/probe.json"));
        QVERIFY(page.setEnabled("f115_note", true, true));
        QVERIFY(page.setEnabled("f115_peer", true, true));
        const auto saved = bytes(patchPath);
        if (failure == "missing") QVERIFY(QFile::remove(executable));
        if (failure == "non-executable") QVERIFY(QFile::setPermissions(executable, QFile::ReadOwner | QFile::WriteOwner));
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 15000);
        QVERIFY(transport.authenticated() && chat.connected());
        // Connecting revokes the offline edit snapshot; the real page explicitly reads again.
        QVERIFY(page.readLocal());
        QCOMPARE(page.entries().size(), 2);
        QTRY_COMPARE_WITH_TIMEOUT(row(page, "f115_peer").value("startupFailure").toString(),
            failure == "activation" ? QStringLiteral("activation-failed") : QStringLiteral("executable-unavailable"), 5000);
        QVERIFY(row(page, "f115_peer")["enabled"].toBool());
        if (healthy) QVERIFY(!row(page, "f115_note").contains("startupFailure"));
        else QCOMPARE(row(page, "f115_note")["startupFailure"], row(page, "f115_peer")["startupFailure"]);
        QVERIFY(owned.statusText().contains(QStringLiteral("MCP stdio 服务加载失败")));
        QCOMPARE(bytes(patchPath), saved);
        const auto before = probe(caseRoot, healthy);
        QVERIFY(before["ok"].toBool());
        QCOMPARE(before["names"].toArray(), healthy ? QJsonArray{"mcp__f115_note__public_note"} : QJsonArray{});
        QCOMPARE(before["notes"].toArray().size(), healthy ? 1 : 0);
        if (failure == "missing" && healthy) capture(page, owned, "failed", true);
        if (failure == "activation" && healthy) capture(page, owned, "activation-failed", true);
        // Repair at the same path without rewriting or re-enabling any saved item.
        if (failure == "activation") QVERIFY(put(recoverable, sample));
        else {
            if (failure == "missing") QVERIFY(put(executable, executableBody));
            QVERIFY(QFile::setPermissions(executable, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        }
        QCOMPARE(probe(caseRoot)["names"], before["names"]);
        const auto epoch = chat.connectionEpoch();
        owned.restart();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart() && chat.connectionEpoch() > epoch, 15000);
        QVERIFY(page.readLocal());
        QCOMPARE(page.entries().size(), 2);
        QTRY_VERIFY_WITH_TIMEOUT(!row(page, "f115_peer").contains("startupFailure"), 5000);
        const auto after = probe(caseRoot, true);
        QVERIFY(after["ok"].toBool());
        QCOMPARE(after["names"].toArray(), QJsonArray({"mcp__f115_note__public_note", "mcp__f115_peer__public_note"}));
        QCOMPARE(after["notes"].toArray().size(), 2);
        QVERIFY(!owned.statusText().contains(QStringLiteral("MCP stdio 服务加载失败")));
        QCOMPARE(bytes(patchPath), saved);
        if (failure == "missing" && healthy) capture(page, owned, "recovered", false);
        QVERIFY(put(caseRoot + "/result.json", QJsonDocument(QJsonObject{{"case", QString::fromLatin1(QTest::currentDataTag())},
            {"before", before}, {"after", after}, {"savedConfigurationUnchanged", bytes(patchPath) == saved},
            {"explicitEnableRequired", true}, {"automaticRetry", false}}).toJson()));
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canStart(), 8000);
    }
    void ordinaryEngineLoopback() {
        configureHome("ordinary-engine");
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.start();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canRestart(), 15000);
        const auto made = rpc(transport, "session/create", {{"request", QJsonObject{}}});
        QVERIFY(made.error.isEmpty());
        const auto id = made.value.toObject()["sessionId"].toString();
        QVERIFY(!id.isEmpty());
        const auto listed = rpc(transport, "session/list", {{"_request", QJsonObject{}}});
        QVERIFY(listed.error.isEmpty());
        QCOMPARE(listed.value.toObject()["items"].toArray().size(), 1);
        QCOMPARE(listed.value.toObject()["items"].toArray().first().toObject()["sessionId"].toString(), id);
        QVERIFY(put(caseRoot + "/result.json", "{\"authenticatedSessionCreateList\":true}\n"));
        owned.stop();
        QTRY_VERIFY_WITH_TIMEOUT(owned.canStart(), 8000);
    }
    void requiredEngineFailureRemainsFatal() {
        configureHome("required-failure", true);
        DshTransport transport;
        ChatEngine chat(&transport);
        OwnedEngine owned(&transport, &chat);
        owned.start();
        QVERIFY(owned.hasProcess());
        QTRY_VERIFY_WITH_TIMEOUT(owned.canStart(), 15000);
        QVERIFY(!transport.authenticated() && !chat.connected());
        QVERIFY(owned.statusText().contains(QStringLiteral("代码 1")));
        QVERIFY(put(caseRoot + "/result.json", "{\"requiredFailureRemainsFatal\":true,\"exitCode\":1}\n"));
    }
};

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    McpStartupStock test;
    return QTest::qExec(&test, argc, argv);
}
#include "tst_mcp_startup_stock.moc"
