#include "engine/ChatEngine.h"
#include "net/DshTransport.h"
#include "platform/ApprovalNotices.h"
#ifdef GXDE_TEST_NOTIFICATION_ADAPTER
#include <gxde_platform/notifications.h>
#endif

#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>

namespace {
QJsonObject approval(const QString &sessionId, const QString &eventId)
{
    return {{"type", "waterfall"}, {"event", "approval/request"},
            {"agentId", sessionId}, {"eventId", eventId},
            {"request", QJsonObject{{"callId", "call-" + eventId}, {"toolName", "read_file"},
                                    {"reason", "Read an explicitly selected file"}}}};
}
}

// In-memory request acceptance and matching only. No notification service,
// synthesized activation, sockets, model requests, or approval decisions.
class ApprovalNotificationTest final : public QObject
{
    Q_OBJECT
private slots:
    void backendSupportBeforePublication();
    void publicationDeduplicatesWithoutSelecting();
    void invalidRequestsDoNotPublishOrPoisonIdentity();
    void matchingNeverSubstitutesAnotherPendingRequest();
    void disconnectAndNewGenerationExpireOldIdentity();
};

void ApprovalNotificationTest::backendSupportBeforePublication()
{
    QTemporaryDir isolated;
    QVERIFY(isolated.isValid());
    QVERIFY(qputenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=" + isolated.filePath("absent").toUtf8()));
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_epoch = 5;
    ApprovalNotices notices(engine);
    const auto initial = notices.statusText();
    QSignalSpy changes(&notices, &ApprovalNotices::statusChanged);
    QSignalSpy navigation(&notices, &ApprovalNotices::navigationRequested);
    bool supported = false;
#ifdef GXDE_TEST_NOTIFICATION_ADAPTER
    // With no bus, a real adapter reports a service outage, not lack of implementation.
    using namespace gxde::platform;
    auto backend = createNotifications();
    const auto result = backend->publish("probe", "title", "body").code;
    QVERIFY(result == Code::NotFound || result == Code::Unsupported);
    QCOMPARE(postNotice("title", "body").code, result);
    supported = result == Code::NotFound;
#endif
    if (supported) {
        QVERIFY(initial.contains("尝试发送系统通知"));
        QVERIFY(initial.contains("只定位原请求"));
    } else {
        QVERIFY(initial.contains("不支持系统通知"));
        QVERIFY(initial.contains("在聊天中查看和处理审批请求"));
    }

    engine.receiveHostEvent(approval("chat", "request"));
    auto *session = engine.sessionForId("chat");
    QVERIFY(session && session->hasPendingApproval("request", 5));
    notices.publish("chat", "request", 5);
    QCOMPARE(changes.size(), supported ? 1 : 0);
    if (supported) QVERIFY(notices.statusText().contains("系统通知服务不可用"));
    else QCOMPARE(notices.statusText(), initial);
    QCOMPARE(navigation.size(), 0);
    QVERIFY(session->hasPendingApproval("request", 5));
}

void ApprovalNotificationTest::publicationDeduplicatesWithoutSelecting()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_epoch = 7;
    auto *background = engine.ensureSession(QStringLiteral("background"));
    auto *foreground = engine.ensureSession(QStringLiteral("foreground"));
    engine.m_selected = foreground->sessionId();
    engine.setSelectedWorkspaceId(QStringLiteral("foreground-workspace"));
    QSignalSpy notices(&engine, &ChatEngine::approvalPending);
    QSignalSpy selections(&engine, &ChatEngine::selectedSessionChanged);
    const auto event = approval(background->sessionId(), QStringLiteral("original"));

    engine.receiveHostEvent(event);
    engine.receiveHostEvent(event);
    QCOMPARE(notices.size(), 1);
    QCOMPARE(notices.at(0).at(0).toString(), background->sessionId());
    QCOMPARE(notices.at(0).at(1).toString(), QStringLiteral("original"));
    QCOMPARE(notices.at(0).at(2).toULongLong(), quint64(7));
    QVERIFY(background->hasPendingApproval(QStringLiteral("original"), 7));
    QCOMPARE(engine.selectedSession(), foreground);
    QCOMPARE(engine.selectedWorkspaceId(), QStringLiteral("foreground-workspace"));
    QCOMPARE(selections.size(), 0);

    engine.receiveHostEvent({{"type", "cancel"}, {"eventId", "original"}});
    engine.receiveHostEvent(event);
    QCOMPARE(notices.size(), 1);
    QVERIFY(!background->hasPendingApproval(QStringLiteral("original"), 7));
}

void ApprovalNotificationTest::invalidRequestsDoNotPublishOrPoisonIdentity()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_epoch = 11;
    QSignalSpy notices(&engine, &ChatEngine::approvalPending);
    const auto valid = approval(QStringLiteral("original-session"), QStringLiteral("original-event"));

    auto invalid = valid;
    invalid.remove("eventId");
    engine.receiveHostEvent(invalid);
    invalid = valid;
    invalid.remove("agentId");
    engine.receiveHostEvent(invalid);
    invalid = valid;
    invalid.insert("request", QJsonArray{});
    engine.receiveHostEvent(invalid);
    invalid = valid;
    auto payload = invalid.value("request").toObject();
    payload.remove("toolName");
    invalid.insert("request", payload);
    engine.receiveHostEvent(invalid);
    QCOMPARE(notices.size(), 0);
    auto *session = engine.sessionForId(QStringLiteral("original-session"));
    QVERIFY(session);
    QVERIFY(!session->hasPendingApproval(QStringLiteral("original-event"), 11));

    auto withoutCall = valid;
    payload = valid.value("request").toObject();
    payload.remove("callId");
    withoutCall.insert("request", payload);
    engine.receiveHostEvent(withoutCall);
    QCOMPARE(notices.size(), 1);
    QVERIFY(session->hasPendingApproval(QStringLiteral("original-event"), 11));
}

void ApprovalNotificationTest::matchingNeverSubstitutesAnotherPendingRequest()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_epoch = 13;
    QSignalSpy notices(&engine, &ChatEngine::approvalPending);
    engine.receiveHostEvent(approval(QStringLiteral("a"), QStringLiteral("original")));
    engine.receiveHostEvent(approval(QStringLiteral("a"), QStringLiteral("later")));
    engine.receiveHostEvent(approval(QStringLiteral("b"), QStringLiteral("other-session")));
    engine.receiveHostEvent({{"type", "waterfall"}, {"event", "user-questions/request"},
        {"agentId", "a"}, {"eventId", "question"}, {"request", QJsonObject{{"questions", QJsonArray{}}}}});
    QCOMPARE(notices.size(), 3);
    auto *a = engine.sessionForId(QStringLiteral("a"));
    auto *b = engine.sessionForId(QStringLiteral("b"));
    QVERIFY(a && b);
    QVERIFY(a->hasPendingApproval(QStringLiteral("original"), 13));
    QVERIFY(!a->hasPendingApproval(QStringLiteral("original"), 12));
    QVERIFY(!b->hasPendingApproval(QStringLiteral("original"), 13));
    QVERIFY(!a->hasPendingApproval(QStringLiteral("other-session"), 13));
    QVERIFY(!a->hasPendingApproval(QStringLiteral("question"), 13));
    QVERIFY(!a->hasPendingApproval(QString(), 13));
    QVERIFY(!engine.sessionForId(QStringLiteral("missing-session")));

    engine.receiveHostEvent({{"type", "cancel"}, {"eventId", "original"}});
    QVERIFY(!a->hasPendingApproval(QStringLiteral("original"), 13));
    QVERIFY(a->hasPendingApproval(QStringLiteral("later"), 13));
    QVERIFY(b->hasPendingApproval(QStringLiteral("other-session"), 13));
    engine.removeSession(QStringLiteral("a"));
    QVERIFY(!engine.sessionForId(QStringLiteral("a")));
    QVERIFY(!a->hasPendingApproval(QStringLiteral("later"), 13));
    QVERIFY(b->hasPendingApproval(QStringLiteral("other-session"), 13));

    // A notification addresses the original session object, not just two reusable strings.
    engine.receiveHostEvent(approval(QStringLiteral("a"), QStringLiteral("later")));
    auto *replacement = engine.sessionForId(QStringLiteral("a"));
    QVERIFY(replacement && replacement != a);
    QVERIFY(replacement->hasPendingApproval(QStringLiteral("later"), 13));
    QVERIFY(!a->hasPendingApproval(QStringLiteral("later"), 13));
    QVERIFY(!replacement->hasPendingApproval(QStringLiteral("original"), 13));
}

void ApprovalNotificationTest::disconnectAndNewGenerationExpireOldIdentity()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_epoch = 17;
    QSignalSpy notices(&engine, &ChatEngine::approvalPending);
    const auto event = approval(QStringLiteral("a"), QStringLiteral("original"));
    engine.receiveHostEvent(event);
    auto *session = engine.sessionForId(QStringLiteral("a"));
    QVERIFY(session->hasPendingApproval(QStringLiteral("original"), 17));

    engine.loseSocket({}, false);
    QVERIFY(!session->hasPendingApproval(QStringLiteral("original"), 17));
    engine.m_connected = true;
    ++engine.m_epoch;
    const auto nextEpoch = engine.connectionEpoch();
    QVERIFY(!session->hasPendingApproval(QStringLiteral("original"), nextEpoch));
    engine.receiveHostEvent(event);
    engine.receiveHostEvent(event);
    QCOMPARE(notices.size(), 2);
    QCOMPARE(notices.at(1).at(2).toULongLong(), nextEpoch);
    QVERIFY(!session->hasPendingApproval(QStringLiteral("original"), 17));
    QVERIFY(session->hasPendingApproval(QStringLiteral("original"), nextEpoch));
}

QTEST_GUILESS_MAIN(ApprovalNotificationTest)
#include "tst_notifiedapproval.moc"
