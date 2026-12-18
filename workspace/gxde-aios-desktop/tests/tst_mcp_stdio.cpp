#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "net/DshTransport.h"
#include "preferences/McpStdioSettings.h"
#include "HttpPeer.h"
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTemporaryDir>
#include <QtTest>

namespace {
struct Local {
    DshTransport transport;
    ChatEngine chat{&transport};
    OwnedEngine owner{&transport, &chat};
    McpStdioSettings page{owner};
};
QString patch() { return qEnvironmentVariable("DSH_HOME") + "/gxde-desktop-mcp-stdio.json"; }
QByteArray bytes(const QString &path) {
    QFile f(path);
    return f.open(QIODevice::ReadOnly) ? f.readAll() : QByteArray();
}
bool put(const QString &path, const QByteArray &body) {
    QFile f(path);
    return f.open(QIODevice::WriteOnly | QIODevice::Truncate) && f.setPermissions(QFile::ReadOwner | QFile::WriteOwner)
        && f.write(body) == body.size() && f.flush();
}
QString input(const QString &name, const QString &command = QCoreApplication::applicationFilePath()) {
    // This stopped-host unit test only serializes the path. The real discovery case uses its own read-only stdio sample.
    const auto obj = QJsonObject{{"name",name}, {"command",command},
                                 {"args",QJsonArray{"--public-note", "with space"}}, {"env",QJsonObject{{"F115_PUBLIC","one"}}}};
    return QString::fromUtf8(QJsonDocument(QJsonArray{obj}).toJson(QJsonDocument::Compact));
}
}

class McpStdioTest final : public QObject {
    Q_OBJECT
    QTemporaryDir privateDir;
private slots:
    void initTestCase() {
        QVERIFY(privateDir.isValid());
        const auto home = privateDir.filePath("home");
        QVERIFY(QDir().mkdir(home));
        qputenv("HOME", QFile::encodeName(home));
        qputenv("USERPROFILE", QFile::encodeName(home));
    }
    void init() {
        const QString root = privateDir.filePath(QString::fromLatin1(QTest::currentTestFunction()));
        const QString tag = QString::fromLatin1(QTest::currentDataTag() ? QTest::currentDataTag() : "single");
        const QString target = root + '/' + tag;
        QVERIFY(QDir().mkpath(target + "/profiles/web"));
        qputenv("DSH_HOME", QFile::encodeName(target));
    }
    void disabledRoundTripPreservesForeignEntry() {
        const auto official = qEnvironmentVariable("DSH_HOME") + "/profiles/web/cordis.patch.yml";
        const QByteArray other = "- id: public-unrelated\n  disabled: true\n";
        QVERIFY(put(official, other));
        Local first;
        QVERIFY(!first.page.saveDisabled(input("garden")));
        QVERIFY2(first.page.readLocal(), qPrintable(first.page.status()));
        QVERIFY2(first.page.saveDisabled(input("garden")), qPrintable(first.page.status()));
        const auto raw = bytes(patch());
        const auto saved = QJsonDocument::fromJson(raw).array();
        QCOMPARE(saved.size(), 1);
        const auto entry = saved.last().toObject().value("insert").toArray().first().toObject();
        QCOMPARE(entry.value("disabled"), QJsonValue(true));
        const auto cfg = entry.value("config").toObject();
        QCOMPARE(cfg.value("command").toString(), QCoreApplication::applicationFilePath());
        QCOMPARE(cfg.value("args").toArray(), (QJsonArray{"--public-note", "with space"}));
        QCOMPARE(cfg.value("env").toObject(), (QJsonObject{{"F115_PUBLIC","one"}}));
        Local cold;
        QVERIFY(cold.page.readLocal());
        QCOMPARE(cold.page.entries().size(), 1);
        QCOMPARE(cold.page.entries().first().toMap(), (QVariantMap{{"name","garden"},{"enabled",false}}));
        QVERIFY(!cold.page.setEnabled("garden", true, false));
        QVERIFY(!cold.page.remove("garden", false));
        QCOMPARE(bytes(patch()), raw);
        QVERIFY(cold.page.remove("garden", true));
        QCOMPARE(QJsonDocument::fromJson(bytes(patch())).array(), QJsonArray());
        QCOMPARE(bytes(official), other);
    }
    void legacyLaunchDoesNotRewriteSettings() {
        Local local;
        QVERIFY(local.page.readLocal());
        QVERIFY(local.page.saveDisabled(input("garden")));
        QVERIFY(local.page.setEnabled("garden", true, true));
        auto entry = QJsonDocument::fromJson(bytes(patch())).array().first().toObject()["insert"].toArray().first().toObject();
        auto config = entry.value("config").toObject();
        QCOMPARE(config.take("failOnStartupError"), QJsonValue(true));
        entry["config"] = config;
        const auto legacy = QJsonDocument(QJsonArray{QJsonObject{{"insert", QJsonArray{entry}}}}).toJson();
        QVERIFY(put(patch(), legacy));
        const auto home = qEnvironmentVariable("DSH_HOME");
        McpStdioSettings::LaunchOverlay overlay;
        QCOMPARE(McpStdioSettings::launchOverlay(home, overlay), McpStdioSettings::LaunchOverlayStatus::Ready);
        const auto copy = overlay.path;
        QVERIFY(copy != patch());
        QVERIFY(!(QFileInfo(copy).permissions() & (QFile::ReadGroup | QFile::WriteGroup | QFile::ReadOther | QFile::WriteOther)));
        const auto mounted = QJsonDocument::fromJson(bytes(copy)).array().first().toObject()["insert"].toArray().first().toObject();
        config.insert("failOnStartupError", true);
        entry["config"] = config;
        QCOMPARE(mounted, entry);
        overlay.launchCopy.reset();
        QVERIFY(!QFileInfo::exists(copy));
        QCOMPARE(bytes(patch()), legacy);
    }
    void onlyOwnedFailedRowsAreReported() {
        McpStdioSettings::LaunchOverlay overlay;
        overlay.enabled = {{"include:one", "first"}, {"include:two", "second"}};
        auto plugin = [](const QString &id, const QString &phase) {
            return QJsonObject{{"entryId", id}, {"moduleName", "@deepseek-ai/dsh-mcp-client"},
                               {"enabled", true}, {"fiberPhase", phase}, {"diagnostic", "not for display"}};
        };
        overlay.readInventory(QJsonObject{{"entries", QJsonArray{plugin("include:one", "failed"),
            plugin("include:two", "active"), plugin("foreign:two", "failed")}}});
        QCOMPARE(overlay.failed, QSet<QByteArray>{"first"});
        QVERIFY(!overlay.unconfirmed);
        overlay.readInventory(QJsonObject{{"entries", QJsonArray{plugin("include:one", "active")}}});
        QVERIFY(overlay.failed.isEmpty());
        QVERIFY(overlay.unconfirmed);
    }
    void invalidBatchLeavesPriorFile_data() {
        QTest::addColumn<QString>("bad");
        QTest::newRow("non-array") << QStringLiteral("{}");
        QTest::newRow("url-only") << QStringLiteral("[{\"name\":\"remote\",\"url\":\"https://example.invalid\"}]");
        QTest::newRow("duplicate-keys") << QStringLiteral("[{\"name\":\"a\",\"name\":\"b\",\"command\":\"x\"}]");
        QTest::newRow("wrong-arg-type") << QString::fromUtf8(QJsonDocument(QJsonArray{QJsonObject{{"name","bad"},{"command",QCoreApplication::applicationFilePath()},{"args",QJsonArray{false}}}}).toJson());
        QTest::newRow("part-valid") << input("second").chopped(1) + QStringLiteral(",{}]");
    }
    void invalidBatchLeavesPriorFile() {
        QFETCH(QString,bad);
        Local local; QVERIFY(local.page.readLocal()); QVERIFY(local.page.saveDisabled(input("kept")));
        const auto old = bytes(patch());
        QVERIFY(!local.page.saveDisabled(bad));
        QCOMPARE(bytes(patch()),old);
        QCOMPARE(local.page.entries().first().toMap().value("name").toString(), QStringLiteral("kept"));
    }
    void conflictingSnapshotNeverOverwrites() {
        Local local; QVERIFY(local.page.readLocal()); QVERIFY(local.page.saveDisabled(input("kept")));
        auto live = QJsonDocument::fromJson(bytes(patch())).array();
        auto row = live.first().toObject().value("insert").toArray().first().toObject();
        row["disabled"] = false;
        live[0] = QJsonObject{{"insert", QJsonArray{row}}};
        const auto original = QJsonDocument(live).toJson(); QVERIFY(put(patch(), original));
        QVERIFY(!local.page.remove("kept", true)); QCOMPARE(bytes(patch()),original);
        QVERIFY(local.page.readLocal()); QVERIFY(local.page.remove("kept", true));
        QCOMPARE(QJsonDocument::fromJson(bytes(patch())).array(), QJsonArray());
    }
    void externalConnectionRevokesLocalAuthorization() {
        Local local; QVERIFY(local.page.readLocal()); QVERIFY(local.page.saveDisabled(input("kept")));
        const auto original = bytes(patch());
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        peer.handler = [](const HttpMessage &message) -> HttpAnswer {
            return message.method == "GET" ? HttpPeer::login() : HttpAnswer{404, "{}", {}};
        };
        local.transport.login(peer.launch()); QTRY_VERIFY(local.transport.authenticated());
        QVERIFY(local.page.profileHome().isEmpty()); QVERIFY(!local.page.authorized()); QVERIFY(local.page.entries().isEmpty());
        QVERIFY(!local.page.readLocal()); QVERIFY(!local.page.remove("kept", true)); QCOMPARE(bytes(patch()), original);
        local.transport.logout(); QVERIFY(!local.page.authorized());
    }
    void unrecognizedPatchIsNotNormalized() {
        const QByteArray yaml = "- id: other-application\n  disabled: true\n";
        QVERIFY(put(patch(),yaml)); Local local; QVERIFY(!local.page.readLocal());
        QVERIFY(!local.page.saveDisabled(input("new_entry"))); QCOMPARE(bytes(patch()),yaml);
        local.owner.start();
        QVERIFY(!local.owner.hasProcess());
        QVERIFY(local.owner.statusText().contains(QStringLiteral("MCP stdio")));
        QCOMPARE(bytes(patch()), yaml);
    }
    void staleEnabledExecutableIsIsolated_data() {
        QTest::addColumn<bool>("removeExecutable");
        QTest::addColumn<bool>("healthyPeer");
        QTest::newRow("missing-only") << true << false;
        QTest::newRow("missing-pair") << true << true;
#ifdef Q_OS_UNIX
        QTest::newRow("non-executable-only") << false << false;
        QTest::newRow("non-executable-pair") << false << true;
#endif
    }
    void staleEnabledExecutableIsIsolated() {
        QFETCH(bool, removeExecutable);
        QFETCH(bool, healthyPeer);
        const auto home = qEnvironmentVariable("DSH_HOME");
        const auto command = QDir(home).filePath(QStringLiteral("stdio-sample.exe"));
        QVERIFY(put(command, "synthetic executable"));
        const auto readWrite = QFile::ReadOwner | QFile::WriteOwner;
        QVERIFY(QFile::setPermissions(command, readWrite | QFile::ExeOwner));
        Local first;
        QVERIFY(first.page.readLocal());
        QVERIFY(!first.page.saveDisabled(input("missing", command + ".absent")));
        QVERIFY(first.page.saveDisabled(input("garden", command)));
        QVERIFY(!first.page.setEnabled("garden", true, false));
        QVERIFY(first.page.setEnabled("garden", true, true));
        if (healthyPeer) {
            QVERIFY(first.page.saveDisabled(input("healthy")));
            QVERIFY(first.page.setEnabled("healthy", true, true));
        }
        const auto original = bytes(patch());
        const auto saved = QJsonDocument::fromJson(original).array();
        if (removeExecutable) QVERIFY(QFile::remove(command));
        else QVERIFY(QFile::setPermissions(command, readWrite));

        McpStdioSettings::LaunchOverlay overlay;
        QCOMPARE(McpStdioSettings::launchOverlay(home, overlay), McpStdioSettings::LaunchOverlayStatus::Ready);
        QVERIFY(overlay.path != patch());
        QVERIFY(!(QFileInfo(overlay.path).permissions() & (QFile::ReadGroup | QFile::WriteGroup | QFile::ReadOther | QFile::WriteOther)));
        const auto mounted = QJsonDocument::fromJson(bytes(overlay.path)).array();
        auto isolated = saved.first().toObject()["insert"].toArray().first().toObject();
        isolated["disabled"] = true;
        QCOMPARE(mounted.first().toObject()["insert"].toArray().first().toObject(), isolated);
        if (healthyPeer) QCOMPARE(mounted.at(1), saved.at(1));
        QCOMPARE(overlay.enabled.size(), healthyPeer ? 1 : 0);
        QCOMPARE(overlay.unavailable.size(), 1);
        QCOMPARE(overlay.failed, overlay.unavailable);
        QJsonArray inventory;
        if (healthyPeer) inventory.append(QJsonObject{{"entryId", overlay.enabled.keys().first()},
            {"moduleName", "@deepseek-ai/dsh-mcp-client"}, {"enabled", true}, {"fiberPhase", "active"}});
        overlay.readInventory(QJsonObject{{"entries", inventory}});
        QCOMPARE(overlay.failed, overlay.unavailable);
        QVERIFY(!overlay.unconfirmed);
        QCOMPARE(bytes(patch()), original);

        // Recovery of the same path retries the saved enable without a settings write.
        if (removeExecutable) QVERIFY(put(command, "synthetic executable"));
        QVERIFY(QFile::setPermissions(command, readWrite | QFile::ExeOwner));
        McpStdioSettings::LaunchOverlay recovered;
        QCOMPARE(McpStdioSettings::launchOverlay(home, recovered), McpStdioSettings::LaunchOverlayStatus::Ready);
        QCOMPARE(recovered.path, patch());
        QCOMPARE(recovered.enabled.size(), healthyPeer ? 2 : 1);
        QVERIFY(recovered.failed.isEmpty());
        QVERIFY(recovered.unavailable.isEmpty());
        QCOMPARE(bytes(patch()), original);
    }
};
QTEST_GUILESS_MAIN(McpStdioTest)
#include "tst_mcp_stdio.moc"
