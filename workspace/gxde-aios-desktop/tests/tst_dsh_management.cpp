#include "HttpPeer.h"
#include "engine/ChatEngine.h"
#include "engine/DshManagement.h"
#include <QJsonDocument>
#include <QNetworkAccessManager>
#include <QSignalSpy>
#include <QTest>
#include <utility>

namespace {
QJsonArray skills(const QString &description)
{
    return {QJsonObject{{"name", "shared-skill"}, {"description", description},
        {"modelInvocable", false}, {"path", "/owned/SKILL.md"}}};
}
class SkillsPeer : public HttpPeer {
public:
    QHash<QString, QJsonArray> catalog{{"a", skills("A skill")}, {"b", skills("B skill")}};
    QString errorCode;
    QList<QString> requestedSessions;
    std::function<void()> beforeReply;
    SkillsPeer()
    {
        handler = [this](const HttpMessage &message) -> HttpAnswer {
            if (message.method == "GET") return login();
            const auto envelope = QJsonDocument::fromJson(message.body).object();
            const auto args = envelope.value("payload").toObject().value("args").toObject();
            const auto id = args.value("request").toObject().value("sessionId").toString();
            requestedSessions.append(id);
            const bool correct = envelope.value("method").toString() == "skills/list" && !id.isEmpty();
            QJsonObject result = correct && errorCode.isEmpty()
                ? QJsonObject{{"ok", true}, {"value", QJsonObject{{"skills", catalog.value(id)}}}}
                : QJsonObject{{"ok", false}, {"error", QJsonObject{
                    {"code", correct ? errorCode : QStringLiteral("unexpected-request")}, {"message", "Owned fixture refusal"}}}};
            if (auto action = std::exchange(beforeReply, {})) action();
            return {200, QJsonDocument(QJsonObject{{"type", "server-response"},
                {"rpcId", envelope.value("rpcId")}, {"result", result}}).toJson(QJsonDocument::Compact), {}};
        };
    }
};
}

// Only the input projections use the existing unit seam; RPCs and authority retirement use real transport.
class EngineTest : public QObject {
    Q_OBJECT
    static ChatSession *attach(ChatEngine &engine, const QString &id)
    {
        engine.m_connected = true;
        auto *session = engine.ensureSession(id);
        session->acceptSnapshot({{"type", "snapshot"}, {"header", QJsonObject{{"id", id}, {"version", 4},
            {"cwd", "/owned/" + id}, {"agentPreset", "standard"}}}, {"cursor", -1}, {"records", QJsonArray{}},
            {"hasMore", false}, {"assistantStream", QJsonObject{{"revision", 0}}},
            {"projections", QJsonObject{{"asOfSeq", -1}, {"values", QJsonObject{{"title", id}}}}}});
        return session;
    }
private slots:
    void unknownUnsupportedFailureAndEmptyStayDistinct()
    {
        SkillsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        disconnect(&transport, &DshTransport::authReady, &engine, nullptr);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        DshManagement reader;
        reader.setTransport(&transport);
        reader.setSession(attach(engine, "a"));
        QCOMPARE(reader.skillsState(), "unknown");
        QVERIFY(!reader.memoryAvailable() && !reader.skillsWritable());
        reader.open();
        QCOMPARE(reader.skillsState(), "loading");
        QTRY_COMPARE_WITH_TIMEOUT(reader.skillsState(), "ready", 1000);
        QCOMPARE(reader.skills().first().toMap().value("id").toString(), "shared-skill");
        QVERIFY(!reader.skills().first().toMap().value("modelInvocable").toBool());
        QVERIFY(!reader.skills().first().toMap().contains("enabled"));
        host.errorCode = "gateway/service-unavailable";
        reader.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(reader.skillsState(), "unsupported", 1000);
        QVERIFY(!reader.skillsAvailable() && reader.skills().isEmpty() && !reader.error().isEmpty());
        host.errorCode = "gateway/internal";
        reader.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(reader.skillsState(), "error", 1000);
        QVERIFY(!reader.skillsAvailable() && reader.skills().isEmpty());
        host.errorCode.clear();
        host.catalog["a"] = {};
        reader.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(reader.skillsState(), "ready", 1000);
        QVERIFY(reader.skillsAvailable() && reader.skills().isEmpty() && reader.error().isEmpty());
    }
    void roundTripScopeRejectsTheEarlierReply()
    {
        SkillsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        disconnect(&transport, &DshTransport::authReady, &engine, nullptr);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *a = attach(engine, "a"), *b = attach(engine, "b");
        DshManagement reader;
        reader.setTransport(&transport);
        reader.setSession(a);
        QStringList observed;
        connect(&reader, &DshManagement::changed, &reader, [&] {
            for (const auto &row : reader.skills()) observed.append(row.toMap().value("description").toString());
        });
        host.catalog["a"] = skills("stale A");
        const auto captured = reader.scopeRevision();
        host.beforeReply = [&] {
            reader.setSession(b);
            reader.setSession(a);
            host.catalog["a"] = skills("fresh A");
        };
        reader.open();
        QTRY_COMPARE_WITH_TIMEOUT(reader.skillsState(), "ready", 1000);
        QCOMPARE(reader.skills().first().toMap().value("description").toString(), "fresh A");
        QVERIFY(reader.scopeRevision() > captured && !observed.contains("stale A") && !observed.contains("B skill"));
        QCOMPARE(host.requestedSessions, QStringList({"a", "a"}));
    }
    void closingOrResettingRetiresThePendingRead_data()
    {
        QTest::addColumn<bool>("resetHost");
        QTest::newRow("close") << false;
        QTest::newRow("logout") << true;
    }
    void closingOrResettingRetiresThePendingRead()
    {
        QFETCH(bool, resetHost);
        SkillsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        disconnect(&transport, &DshTransport::authReady, &engine, nullptr);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        DshManagement reader;
        reader.setTransport(&transport);
        reader.setSession(attach(engine, "a"));
        const auto captured = reader.scopeRevision();
        host.beforeReply = [&] { if (resetHost) transport.logout(); else reader.close(); };
        auto *network = transport.findChild<QNetworkAccessManager *>();
        QVERIFY(network);
        QSignalSpy finished(network, &QNetworkAccessManager::finished);
        reader.open();
        QTRY_VERIFY_WITH_TIMEOUT(!finished.isEmpty(), 1000);
        QCOMPARE(reader.skillsState(), "unknown");
        QVERIFY(reader.scopeRevision() > captured && reader.skills().isEmpty() && !reader.busy());
    }
};
QTEST_GUILESS_MAIN(EngineTest)
#include "tst_dsh_management.moc"
