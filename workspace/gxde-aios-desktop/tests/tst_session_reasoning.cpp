#include "HttpPeer.h"
#include "engine/ChatEngine.h"
#include <QJsonDocument>
#include <QPointer>
#include <QTest>

namespace {
QJsonObject route(const QString &provider, const QString &model = QStringLiteral("shared"),
                  const QString &effort = {})
{
    QJsonObject result{{"provider", provider}, {"model", model}};
    if (!effort.isEmpty()) result.insert("reasoningEffort", effort);
    return result;
}
QVariantList effortsA()
{
    return {QVariantMap{{"id", "brief"}, {"name", "Brief"}},
            QVariantMap{{"id", "deep"}, {"name", "Deep"}, {"description", "More deliberation"}}};
}
QVariantList catalog()
{
    const QVariantMap reasoning{{"efforts", effortsA()}, {"defaultEffort", "brief"}};
    return {QVariantMap{{"provider", "alpha"}, {"id", "shared"}, {"reasoning", reasoning}},
            QVariantMap{{"provider", "alpha"}, {"id", "other"}, {"reasoning", reasoning}},
            QVariantMap{{"provider", "alpha"}, {"id", "plain"}},
            QVariantMap{{"provider", "beta"}, {"id", "shared"}, {"reasoning", QVariantMap{
                {"efforts", QVariantList{QVariantMap{{"id", "steady"}, {"name", "Steady"}}}}}}}};
}
QJsonObject snapshot(const QString &id, const QJsonValue &next, const QJsonValue &lastUsed = QJsonValue::Null)
{
    return {{"type", "snapshot"}, {"header", QJsonObject{{"id", id}, {"version", 4}}},
            {"cursor", -1}, {"records", QJsonArray{}}, {"hasMore", false},
            {"assistantStream", QJsonObject{{"revision", 0}}},
            {"projections", QJsonObject{{"asOfSeq", -1}, {"values", QJsonObject{
                {"modelSelection", QJsonObject{{"next", next}, {"lastUsed", lastUsed}}}}}}}};
}

// A narrow HTTP boundary for race scheduling. The stock Host contract itself is
// exercised by parity-session-options-host.mjs; no model requests are generated.
class ControlsPeer final : public HttpPeer
{
public:
    QHash<QString, QJsonObject> selections{{"a", route("alpha")}, {"b", route("beta")}};
    QList<QJsonObject> writes;
    std::function<void()> beforeReply;
    QJsonObject replyOverride;

    ControlsPeer()
    {
        handler = [this](const HttpMessage &message) -> HttpAnswer {
            if (message.method == "GET") return login();
            const auto envelope = QJsonDocument::fromJson(message.body).object();
            const auto args = envelope.value("payload").toObject().value("args").toObject();
            QJsonObject result;
            if (envelope.value("method") == QStringLiteral("session/selectModel")) {
                auto selection = args.value("request").toObject();
                writes.append(selection);
                const auto id = selection.take("sessionId").toString();
                selections.insert(id, selection);
                const auto receipt = replyOverride.isEmpty() ? selection : replyOverride;
                if (beforeReply) beforeReply();
                result = {{"ok", true}, {"value", QJsonObject{{"selected", receipt}}}};
            } else {
                result = {{"ok", false}, {"error", QJsonObject{{"code", "unexpected-control"},
                    {"message", "Unexpected operation in session option test"}}}};
            }
            return {200, QJsonDocument(QJsonObject{{"type", "server-response"},
                {"rpcId", envelope.value("rpcId")}, {"result", result}}).toJson(QJsonDocument::Compact), {}};
        };
    }
};
}

// Reuse the engine's existing test seam in a separate, focused executable.
class EngineTest : public QObject
{
    Q_OBJECT
    static ChatSession *attach(ChatEngine &engine, const QString &id, const QJsonValue &next,
                               const QJsonValue &lastUsed = QJsonValue::Null)
    {
        engine.m_connected = true;
        engine.m_models = catalog();
        auto *session = engine.ensureSession(id);
        engine.selectSession(id);
        session->acceptSnapshot(snapshot(id, next, lastUsed));
        return session;
    }
    static void project(ChatSession *session, const QJsonValue &next,
                        const QJsonValue &lastUsed = QJsonValue::Null)
    {
        ++session->m_cursor;
        session->applyProjection(QStringLiteral("modelSelection"),
            QJsonObject{{"next", next}, {"lastUsed", lastUsed}}, session->m_cursor);
    }
    static void useHttpControls(ChatEngine &engine, DshTransport &transport)
    {
        // These tests control projection timing directly; Host WebSocket delivery
        // is covered by tst_engine. Keep real login/reset/RPC ownership behavior.
        QObject::disconnect(&transport, &DshTransport::authReady, &engine, nullptr);
    }
private slots:
    void exactRouteOptionsAndUnknownValues()
    {
        DshTransport transport;
        ChatEngine engine(&transport);
        auto *session = attach(engine, "a", route("alpha", "shared", "deep"));
        const auto displayed = session->reasoningEffortTarget();
        QVERIFY(!displayed.isEmpty());
        QCOMPARE(session->reasoningEffort(), QStringLiteral("deep"));
        QCOMPARE(session->reasoningEffortOptions(), effortsA());

        project(session, route("alpha"));
        QCOMPARE(session->reasoningEffort(), QStringLiteral("brief"));
        project(session, route("beta"));
        QVERIFY(session->reasoningEffort().isEmpty()); // No adapter-declared default.
        QCOMPARE(session->reasoningEffortOptions(), (QVariantList{
            QVariantMap{{"id", "steady"}, {"name", "Steady"}}}));
        project(session, route("beta", "shared", "deep"));
        QVERIFY(session->reasoningEffort().isEmpty()); // Never borrow another provider's effort.
        QVERIFY(!session->setReasoningEffort("deep", session->reasoningEffortTarget()));

        project(session, QJsonValue::Null, route("alpha", "shared", "deep"));
        QCOMPARE(session->model(), route("alpha", "shared", "deep").toVariantMap());
        QCOMPARE(session->reasoningEffort(), QStringLiteral("deep")); // Display may retain lastUsed.
        QVERIFY(session->reasoningEffortOptions().isEmpty());
        QVERIFY(session->reasoningEffortTarget().isEmpty());
        QVERIFY(!session->setReasoningEffort("deep", displayed));

        project(session, route("alpha", "plain", "deep"));
        QVERIFY(session->reasoningEffort().isEmpty());
        QVERIFY(session->reasoningEffortOptions().isEmpty());
        project(session, route("missing", "shared", "deep"));
        QVERIFY(session->reasoningEffort().isEmpty());
        QVERIFY(session->reasoningEffortTarget().isEmpty());
        project(session, route("alpha"));
        session->beginFollow();
        QVERIFY(session->reasoningEffort().isEmpty());
        QVERIFY(session->reasoningEffortOptions().isEmpty());
    }

    void supportedEffortPreservesRouteAndSerializesModelChanges()
    {
        ControlsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *session = attach(engine, "a", route("alpha"));
        const auto displayed = session->reasoningEffortTarget();
        QVERIFY(session->setReasoningEffort("", displayed)); // Already on the provider default: no write.
        QVERIFY(!session->setReasoningEffort("steady", displayed));
        QVERIFY(host.writes.isEmpty());
        QVERIFY(session->setReasoningEffort("deep", displayed));
        QCOMPARE(session->reasoningEffort(), QStringLiteral("brief")); // No optimistic readback.
        QVERIFY(session->reasoningEffortTarget().isEmpty());
        QVERIFY(!session->setReasoningEffort("brief", displayed));
        session->setModel("beta", "shared");
        QVERIFY(!session->send("keep this draft"));
        QTRY_VERIFY_WITH_TIMEOUT(session->m_modelChangeId.isEmpty(), 1000);
        QCOMPARE(host.writes.size(), 1);
        QCOMPARE(host.selections.value("a"), route("alpha", "shared", "deep"));
        QCOMPARE(host.selections.value("b"), route("beta"));
        QCOMPARE(session->model(), host.selections.value("a").toVariantMap());
        QCOMPARE(session->reasoningEffort(), QStringLiteral("deep"));
        QVERIFY(!session->setReasoningEffort("brief", displayed));
        QVERIFY(!session->setReasoningEffort("", displayed)); // Stale clear must not erase the new override.
        QVERIFY(session->setReasoningEffort("", session->reasoningEffortTarget()));
        QTRY_VERIFY_WITH_TIMEOUT(session->m_modelChangeId.isEmpty(), 1000);
        QCOMPARE(host.writes.size(), 2);
        QCOMPARE(host.selections.value("a"), route("alpha")); // No empty string, null, or invented level on the wire.
        QCOMPARE(session->model(), host.selections.value("a").toVariantMap());
        QCOMPARE(session->reasoningEffort(), QStringLiteral("brief"));
        QCOMPARE(host.selections.value("b"), route("beta"));
        session->setModel("beta", "shared");
        QTRY_VERIFY_WITH_TIMEOUT(session->m_modelChangeId.isEmpty(), 1000);
        QCOMPARE(host.selections.value("a"), route("beta"));
        QVERIFY(session->reasoningEffort().isEmpty());
        QCOMPARE(session->reasoningEffortOptions(), (QVariantList{
            QVariantMap{{"id", "steady"}, {"name", "Steady"}}}));
    }

    void capturedTargetsCannotFollowNavigation_data()
    {
        QTest::addColumn<QString>("change");
        for (const auto change : {"provider", "model", "no-next", "session", "roundtrip-session",
                                  "follow", "effort-removed"})
            QTest::newRow(change) << QString::fromLatin1(change);
    }
    void capturedTargetsCannotFollowNavigation()
    {
        QFETCH(QString, change);
        ControlsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *other = attach(engine, "b", route("alpha"));
        auto *session = attach(engine, "a", route("alpha"));
        const auto displayed = session->reasoningEffortTarget();
        if (change == "provider") project(session, route("beta"));
        else if (change == "model") project(session, route("alpha", "other"));
        else if (change == "no-next") project(session, QJsonValue::Null, route("alpha"));
        else if (change == "session" || change == "roundtrip-session") {
            engine.selectSession("b");
            other->acceptSnapshot(snapshot("b", route("alpha")));
            QVERIFY(!other->setReasoningEffort("deep", displayed));
            if (change == "roundtrip-session") {
                engine.selectSession("a");
                session->acceptSnapshot(snapshot("a", route("alpha")));
            }
        } else if (change == "follow") {
            session->beginFollow();
            session->acceptSnapshot(snapshot("a", route("alpha")));
        } else {
            auto model = engine.m_models.first().toMap();
            model.insert("reasoning", QVariantMap{{"efforts", QVariantList{effortsA().first()}},
                                                 {"defaultEffort", "brief"}});
            engine.m_models[0] = model;
        }
        QVERIFY(!session->setReasoningEffort("deep", displayed));
        QVERIFY(host.writes.isEmpty());
        QCOMPARE(host.selections.value("a"), route("alpha"));
        QCOMPARE(host.selections.value("b"), route("beta"));
    }

    void lateReceiptCannotReplaceNewerModel()
    {
        ControlsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *session = attach(engine, "a", route("alpha"));
        host.beforeReply = [&] {
            host.selections["a"] = route("beta");
            project(session, route("beta"));
        };
        QVERIFY(session->setReasoningEffort("deep", session->reasoningEffortTarget()));
        QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
        QCOMPARE(session->model(), route("beta").toVariantMap());
        QCOMPARE(host.selections.value("a"), route("beta"));
        QCOMPARE(host.writes.size(), 1);
        QVERIFY(session->reasoningEffortTarget().isEmpty());
    }

    void unconfirmedEffortDoesNotBecomeCurrent()
    {
        ControlsPeer host;
        host.replyOverride = route("alpha", "shared", "brief");
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *session = attach(engine, "a", route("alpha"));
        QVERIFY(session->setReasoningEffort("deep", session->reasoningEffortTarget()));
        QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
        QCOMPARE(session->model(), route("alpha").toVariantMap());
        QVERIFY(session->reasoningEffort().isEmpty());
        QCOMPARE(host.writes.size(), 1);
    }

    void pendingSelectionRemainsWithOriginalSession()
    {
        ControlsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *other = attach(engine, "b", route("beta"));
        auto *session = attach(engine, "a", route("alpha"));
        host.beforeReply = [&] { engine.selectSession("b"); };
        QVERIFY(session->setReasoningEffort("deep", session->reasoningEffortTarget()));
        QTRY_VERIFY_WITH_TIMEOUT(session->m_modelChangeId.isEmpty(), 1000);
        QCOMPARE(engine.selectedSession(), other);
        QCOMPARE(other->model(), route("beta").toVariantMap());
        QCOMPARE(session->model(), route("alpha", "shared", "deep").toVariantMap());
        QCOMPARE(host.selections.value("b"), route("beta"));
        QCOMPARE(host.writes.size(), 1);
    }

    void hostSwitchInvalidatesOldTarget_data()
    {
        QTest::addColumn<bool>("duringSubmission");
        QTest::newRow("menu-open") << false;
        QTest::newRow("changed-signal-before-rpc") << true;
    }
    void hostSwitchInvalidatesOldTarget()
    {
        QFETCH(bool, duringSubmission);
        ControlsPeer first, second;
        QVERIFY(first.listen(QHostAddress::LocalHost));
        QVERIFY(second.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(first.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *session = attach(engine, "a", route("alpha"));
        const auto displayed = session->reasoningEffortTarget();
        if (duringSubmission) {
            bool switched = false;
            const auto connection = connect(session, &ChatSession::changed, &engine, [&] {
                if (!switched && !session->m_modelChangeId.isEmpty()) {
                    switched = true;
                    transport.login(second.launch());
                }
            });
            QVERIFY(!session->setReasoningEffort("deep", displayed));
            disconnect(connection);
            QVERIFY(switched);
        } else transport.login(second.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *replacement = attach(engine, "a", route("alpha"));
        QVERIFY(!replacement->setReasoningEffort("deep", displayed));
        QVERIFY(first.writes.isEmpty());
        QVERIFY(second.writes.isEmpty());
        QCOMPARE(replacement->reasoningEffort(), QStringLiteral("brief"));
        QCOMPARE(second.selections.value("a"), route("alpha"));
    }

    void capabilityRemovedWhileClearingCannotWrite()
    {
        ControlsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *session = attach(engine, "a", route("alpha", "shared", "deep"));
        const auto target = session->reasoningEffortTarget();
        const auto connection = connect(session, &ChatSession::changed, &engine, [&] {
            if (!session->m_modelChangeId.isEmpty()) engine.m_models.clear();
        });
        QVERIFY(!session->setReasoningEffort("", target));
        disconnect(connection);
        QVERIFY(host.writes.isEmpty());
        QCOMPARE(session->model(), route("alpha", "shared", "deep").toVariantMap());
    }

    void catalogChangeDuringSubmissionCannotSendRemovedEffort()
    {
        ControlsPeer host;
        QVERIFY(host.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        useHttpControls(engine, transport);
        transport.login(host.launch());
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        auto *session = attach(engine, "a", route("alpha"));
        const auto displayed = session->reasoningEffortTarget();
        bool removed = false;
        const auto connection = connect(session, &ChatSession::changed, &engine, [&] {
            if (removed || session->m_modelChangeId.isEmpty()) return;
            removed = true;
            auto model = engine.m_models.first().toMap();
            model.insert("reasoning", QVariantMap{{"efforts", QVariantList{effortsA().first()}},
                                                 {"defaultEffort", "brief"}});
            engine.m_models[0] = model;
        });
        QVERIFY(!session->setReasoningEffort("deep", displayed));
        disconnect(connection);
        QVERIFY(removed);
        QVERIFY(host.writes.isEmpty());
        QCOMPARE(host.selections.value("a"), route("alpha"));
        QCOMPARE(session->model(), route("alpha").toVariantMap());
        QCOMPARE(session->reasoningEffort(), QStringLiteral("brief"));
        QCOMPARE(session->reasoningEffortOptions(), (QVariantList{effortsA().first()}));
        QVERIFY(!session->reasoningEffortTarget().isEmpty());
    }
};

QTEST_GUILESS_MAIN(EngineTest)
#include "tst_session_reasoning.moc"
