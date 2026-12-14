#include "engine/ChatEngine.h"
#include "net/DshTransport.h"
#include "input/SelectedFilePolicy.h"
#include "UiImports.h"

#include <QCryptographicHash>
#include <utility>
#include <QFile>
#include <QHostAddress>
#include <QJsonDocument>
#include <QNetworkReply>
#include <QSignalSpy>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTemporaryFile>
#include <QTest>
#include <QUrlQuery>
#include <QWebSocketServer>
#include <functional>
#include <limits>
#include <QDir>
#include <QQmlComponent>
#include <QQmlContext>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickWindow>
#include <memory>
#include <algorithm>

namespace {
QJsonObject logEvent(int seq, const QString &type, const QJsonObject &data)
{
    return {{"seq", seq}, {"time", 1792696279889.0}, {"type", type}, {"data", data}};
}
QJsonObject userMessage(const QString &id, const QString &text)
{
    return {{"id", id}, {"role", "user"}, {"source", QJsonObject{{"kind", "user"}}},
            {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", text}}}}};
}
QJsonObject snapshot(const QString &id, const QJsonArray &events = {}, bool more = false)
{
    QJsonArray records;
    for (const auto &event : events) records.append(QJsonObject{{"event", event}});
    const int cursor = events.isEmpty() ? -1 : events.last().toObject().value("seq").toInt();
    return {{"type", "snapshot"}, {"header", QJsonObject{{"id", id}, {"version", 4}, {"cwd", "/host/work"}, {"agentPreset", "standard"}}},
            {"cursor", cursor}, {"records", records}, {"hasMore", more},
            {"assistantStream", QJsonObject{{"revision", 0}}},
            {"projections", QJsonObject{{"asOfSeq", cursor}, {"values", QJsonObject{
                {"title", id}, {"inbox", QJsonObject{{"next-turn", QJsonArray{}}, {"next-step", QJsonArray{}}}},
                {"userQuestions", QJsonObject{{"active", QJsonArray{}}, {"settled", QJsonArray{}}}},
                {"tokenUsage", QJsonObject{{"uncachedInputTokens", 0}, {"outputTokens", 0}}}}}}}};
}
QJsonObject approval(const QString &id, const QString &session)
{
    return {{"type", "waterfall"}, {"event", "approval/request"}, {"eventId", id}, {"agentId", session},
            {"request", QJsonObject{{"toolName", "bash"}, {"callId", "call-1"}, {"reason", "sandbox escalation"},
                {"displayReason", QJsonObject{{"en", "Allow this operation?"}}}}}};
}
QJsonArray questions()
{
    return {QJsonObject{{"id", "choice"}, {"question", "Choose a target"}, {"multiSelect", false},
                       {"options", QJsonArray{QJsonObject{{"label", "Alpha"}}, QJsonObject{{"label", "Beta"}}}}}};
}
QJsonObject question(const QString &id, const QString &session, bool timed = false)
{
    return {{"type", "waterfall"}, {"event", "user-questions/request"}, {"eventId", id}, {"agentId", session},
            {"request", QJsonObject{{"questions", questions()}, {"wait", QJsonObject{{"callId", "question-call"}, {"timed", timed}}}}}};
}
QVariantList answer(const QString &label = QStringLiteral("Alpha"))
{
    return {QVariantMap{{"id", "choice"}, {"selected", QVariantList{label}}}};
}
QVariantMap card(ChatSession *session, const QString &id)
{
    for (const auto &entry : session->pendingRequests())
        if (entry.toMap().value(QStringLiteral("eventId")).toString() == id) return entry.toMap();
    return {};
}
bool replyApproval(ChatSession *session, const QString &eventId, const QString &decision)
{
    const auto displayed = card(session, eventId);
    return session->respondApproval(eventId, decision, displayed.value("sessionId").toString(),
                                    displayed.value("epoch").toULongLong(), session->approvalIntent());
}
QByteArray fixtureData(const QString &name)
{
    QFile file(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/") + name);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray{};
}
QVariantMap fixtureImage()
{
    const auto image = QJsonDocument::fromJson(fixtureData(QStringLiteral("input.json"))).object().value("image").toObject();
    return {{"url", QUrl::fromLocalFile(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/") + image.value("file").toString())},
            {"name", image.value("file").toString()}, {"mime", image.value("mediaType").toString()},
            {"size", image.value("bytes").toVariant()}, {"sha256", image.value("sha256").toString()}, {"owned", true}};
}
QVariantMap authorizedFile(ChatSession *session, QVariantMap item)
{
    const auto result = SelectedFilePolicy().authorize(item, session->sessionId(), session->fileGrantScope());
    item.insert("originalGrant", result.value("grant"));
    return item;
}
QJsonObject modelSnapshot(const QString &id, const QString &provider, const QString &model)
{
    auto value = snapshot(id);
    auto projections = value.value("projections").toObject();
    auto values = projections.value("values").toObject();
    values.insert("modelSelection", QJsonObject{{"next", QJsonObject{{"provider", provider}, {"model", model}}}, {"lastUsed", QJsonValue()}});
    projections.insert("values", values);
    value.insert("projections", projections);
    return value;
}
QJsonObject imageEcho(const QString &id, const QString &requestId)
{
    auto message = userMessage(id, QString::fromUtf8(fixtureData(QStringLiteral("text.txt"))));
    message.insert("source", QJsonObject{{"kind", "user"}, {"rpcId", requestId}});
    auto content = message.value("content").toArray();
    content.append(QJsonObject{{"type", "image"}, {"attachment", QJsonObject{{"attachmentId", "fixture-image"},
        {"mediaType", "image/png"}, {"bytes", 170}, {"width", 4}, {"height", 3}}}});
    message.insert("content", content);
    return message;
}

QJsonObject orderedWorkspace(const QString &id, const QJsonArray &sessionIds,
                             const QJsonValue &revision = QStringLiteral("opaque:r1"))
{
    QJsonObject workspace{{"workspaceId", id}, {"sessionIds", sessionIds}};
    if (!revision.isUndefined()) workspace.insert("orderRevision", revision);
    return workspace;
}
QVariant sessionRole(const ChatEngine &engine, const QString &id, int role)
{
    for (int row = 0; row < engine.rowCount(); ++row) {
        const auto index = engine.index(row);
        if (engine.data(index, ChatEngine::SessionIdRole).toString() == id) return engine.data(index, role);
    }
    return {};
}

// An actual loopback HTTP server and WebSocket upgrade, not an injected parser
// or a transport subclass. Shapes are from dsh_client's captured rc.2 fixtures
// and the public dsh-api-session-controller/user-questions rc.1 declarations.
class HostPeer final : public QObject
{
public:
    struct Open { QPointer<QWebSocket> socket; QString id, endpoint; QJsonObject args; };
    struct Pending { QPointer<QTcpSocket> socket; QJsonObject envelope; };
    QTcpServer listener;
    QWebSocketServer websocket{QStringLiteral("engine-peer"), QWebSocketServer::NonSecureMode};
    QList<Open> opens;
    QList<QJsonObject> calls;
    QStringList cancelledStreams;
    QSet<QString> activeChildStreams;
    int peakChildStreams = 0;
    QList<QByteArray> uploads;
    QStringList uploadSessions;
    struct Upload { QPointer<QTcpSocket> socket; QJsonObject receipt; };
    QList<Upload> heldUploads;
    QString receiptFault;
    bool uploadRouteAbsent = false;
    QHash<QString, QJsonObject> errors;
    bool holdUploads = false;
    QList<QPointer<QWebSocket>> sockets;
    QMap<QString, QJsonObject> snapshots{{QStringLiteral("a"), snapshot(QStringLiteral("a"))},
                                      {QStringLiteral("b"), snapshot(QStringLiteral("b"))}};
    QJsonObject workspaceState{{"items", QJsonArray{
        QJsonObject{{"workspaceId", "wa"}, {"title", "Work A"}, {"path", "/host/a"}, {"sessionIds", QJsonArray{"a"}}},
        QJsonObject{{"workspaceId", "wb"}, {"title", "Work B"}, {"path", "/host/b"}, {"sessionIds", QJsonArray{"b"}}}}},
        {"archivedSessionIds", QJsonArray{}}};
    QJsonArray pendingEvents;
    QHash<QString, QList<Pending>> held;
    QSet<QString> hold;
    std::function<QJsonValue(const QString &, const QJsonObject &)> handler;
    bool autoReady = true, autoSnapshot = true, autoWorkspace = true, rejectUpload = false;
    bool deletionSupported = false;
    QStringList deletePosts;
    QString rejectedId, mismatchedId;
    QString rejectionCode = QStringLiteral("writer-held");
    QByteArray deletionRefusalContentType = QByteArrayLiteral("application/json");
    QSet<QString> holdDeleteIds;
    QHash<QString, QPointer<QTcpSocket>> heldDeletes;
    bool holdDeletionProbe = false;
    QList<QPointer<QTcpSocket>> heldDeletionProbes;
    int connections = 0;
    QString clientId;
    QString protocolFailure;

    HostPeer()
    {
        connect(&listener, &QTcpServer::newConnection, this, [this] {
            while (auto *socket = listener.nextPendingConnection()) {
                connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
                connect(socket, &QTcpSocket::readyRead, this, [this, socket] { receiveHttp(socket); });
            }
        });
        connect(&websocket, &QWebSocketServer::newConnection, this, [this] {
            auto *socket = websocket.nextPendingConnection();
            sockets.append(socket);
            ++connections;
            clientId = QStringLiteral("client-%1").arg(connections);
            connect(socket, &QWebSocket::disconnected, socket, &QObject::deleteLater);
            connect(socket, &QWebSocket::textMessageReceived, this, [this, socket](const QString &text) {
                const auto frame = QJsonDocument::fromJson(text.toUtf8()).object();
                if (frame.value("type") == QStringLiteral("cancel")) {
                    cancelledStreams.append(frame.value("streamId").toString());
                    activeChildStreams.remove(frame.value("streamId").toString());
                    return;
                }
                if (frame.value("type") != QStringLiteral("open")) return;
                const auto endpoint = frame.value("endpoint").toString();
                const auto id = frame.value("streamId").toString();
                const auto args = frame.value("payload").toObject().value("args").toObject();
                opens.append({socket, id, endpoint, args});
                if (!frame.value("payload").toObject().value("args").isObject() || id.isEmpty()) protocolFailure = QStringLiteral("bad open envelope");
                if (endpoint == "$events" && autoReady) {
                    item(id, {{"type", "ready"}, {"clientId", clientId}, {"host", QJsonObject{{"home", "/home/user"}}}}, socket);
                    for (const auto &event : pendingEvents) item(id, event.toObject(), socket);
                } else if (endpoint == "session/follow" && autoSnapshot) {
                    const auto request = args.value("request").toObject();
                    const auto address = request.value("address").toObject();
                    const bool child = address.value("kind") == QStringLiteral("subagent");
                    if (child) {
                        activeChildStreams.insert(id);
                        peakChildStreams = qMax(peakChildStreams, int(activeChildStreams.size()));
                    }
                    if ((!child && address.value("kind") != QStringLiteral("session")) || !request.value("assistantStream").toBool()) protocolFailure = QStringLiteral("bad follow address");
                    item(id, snapshots.value(address.value(child ? "childSessionId" : "sessionId").toString()), socket);
                } else if (endpoint == "workspace/follow" && autoWorkspace) {
                    item(id, {{"type", "baseline"}, {"value", workspaceState}}, socket);
                } else if (endpoint == "session/control") {
                    item(id, {{"type", "baseline"}, {"value", QJsonObject{{"projections", QJsonObject{}}}}}, socket);
                } else if (endpoint == "userQuestions/attachWait") item(id, {{"remainingMs", 10000}}, socket);
            });
        });
    }
    ~HostPeer() override
    {
        for (const auto &socket : sockets) if (socket) { socket->disconnect(this); socket->abort(); }
        listener.close();
    }
    bool start() { return listener.listen(QHostAddress::LocalHost, 0); }
    QUrl url() const { return QUrl(QStringLiteral("http://127.0.0.1:%1/?token=test").arg(listener.serverPort())); }
    QString stream(const QString &endpoint, const QString &session = {}) const
    {
        for (auto it = opens.crbegin(); it != opens.crend(); ++it) {
            if (it->socket && it->socket->state() == QAbstractSocket::ConnectedState && it->endpoint == endpoint
                && (session.isEmpty() || it->args.value("request").toObject().value("address").toObject().value("sessionId").toString() == session
                    || it->args.value("request").toObject().value("address").toObject().value("childSessionId").toString() == session)) return it->id;
        }
        return {};
    }
    void item(const QString &id, const QJsonObject &value, QWebSocket *socket = nullptr)
    {
        if (!socket && !sockets.isEmpty()) socket = sockets.last();
        if (socket) socket->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
            {"type", "item"}, {"streamId", id}, {"value", value}}).toJson(QJsonDocument::Compact)));
    }
    void event(const QJsonObject &value) { item(stream(QStringLiteral("$events")), value); }
    void follow(const QString &id, const QJsonObject &value)
    {
        const auto target = stream(QStringLiteral("session/follow"), id);
        if (!target.isEmpty() && !cancelledStreams.contains(target)) item(target, value);
    }
    void durable(const QString &id, const QJsonObject &event)
    {
        auto current = snapshots.value(id);
        auto records = current.value("records").toArray();
        records.append(QJsonObject{{"event", event}});
        current.insert("records", records);
        current.insert("cursor", event.value("seq"));
        auto projections = current.value("projections").toObject();
        projections.insert("asOfSeq", event.value("seq"));
        current.insert("projections", projections);
        snapshots[id] = current;
        follow(id, {{"type", "event"}, {"event", event}});
    }
    int count(const QString &endpoint) const
    {
        int result = 0;
        for (const auto &call : calls) if (call.value("method").toString() == endpoint) ++result;
        return result;
    }
    QJsonObject lastArgs(const QString &endpoint) const
    {
        for (auto it = calls.crbegin(); it != calls.crend(); ++it)
            if (it->value("method").toString() == endpoint) return it->value("payload").toObject().value("args").toObject();
        return {};
    }
    void release(const QString &endpoint, QJsonValue value = QJsonObject{{"accepted", true}})
    {
        const auto pending = held.take(endpoint);
        for (const auto &entry : pending) if (entry.socket) respondRpc(entry.socket, entry.envelope, value);
    }
    void releaseError(const QString &endpoint, const QJsonObject &error)
    {
        const auto pending = held.take(endpoint);
        for (const auto &entry : pending) if (entry.socket)
            http(entry.socket, 200, QJsonDocument(QJsonObject{{"type", "server-response"}, {"rpcId", entry.envelope.value("rpcId")},
                {"result", QJsonObject{{"ok", false}, {"error", error}}}}).toJson(QJsonDocument::Compact));
    }
    void releaseUploads()
    {
        holdUploads = false;
        const auto pending = std::exchange(heldUploads, {});
        for (const auto &entry : pending) if (entry.socket)
            http(entry.socket, uploadRouteAbsent ? 404 : 200,
                uploadRouteAbsent ? QByteArray() : QJsonDocument(QJsonObject{{"ok", true}, {"value", entry.receipt}}).toJson(QJsonDocument::Compact));
    }
    void drop()
    {
        if (!sockets.isEmpty() && sockets.last()) sockets.last()->abort();
    }
    static void http(QTcpSocket *socket, int status, const QByteArray &body, const QByteArray &extra = {},
                     const QByteArray &contentType = QByteArrayLiteral("application/json"))
    {
        const QByteArray headers = "HTTP/1.1 " + QByteArray::number(status) + " Response\r\nContent-Type: " + contentType
            + "\r\nConnection: close\r\nContent-Length: " + QByteArray::number(body.size()) + "\r\n" + extra + "\r\n";
        socket->write(headers);
        socket->write(body);
        socket->disconnectFromHost();
    }
private:
    static void respondRpc(QTcpSocket *socket, const QJsonObject &envelope, const QJsonValue &value)
    {
        http(socket, 200, QJsonDocument(QJsonObject{{"type", "server-response"}, {"rpcId", envelope.value("rpcId")},
            {"result", QJsonObject{{"ok", true}, {"value", value}}}}).toJson(QJsonDocument::Compact));
    }
    QJsonObject uploadReceipt(const QByteArray &body) const
    {
        QJsonObject file{{"attachmentId", "sha256:" + QString::fromLatin1(QCryptographicHash::hash(body, QCryptographicHash::Sha256).toHex())},
                         {"name", "payload.bin"}, {"bytes", body.size()}};
        if (receiptFault == "digest") file.insert("attachmentId", "sha256:" + QString(64, '0'));
        if (receiptFault == "length") file.insert("bytes", body.size() + 1);
        QJsonObject result{{"receiptId", "receipt-1"}, {"file", file}};
        if (receiptFault == "missing-file") result.remove("file");
        if (receiptFault == "session") result.insert("sessionId", "b");
        return result;
    }
    void receiveHttp(QTcpSocket *socket)
    {
        const auto bytes = socket->peek(socket->bytesAvailable());
        const auto split = bytes.indexOf("\r\n\r\n");
        if (split < 0) return;
        const auto headers = bytes.left(split);
        const auto first = headers.left(headers.indexOf("\r\n")).split(' ');
        if (first.size() < 2) return;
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
        const QUrl target(QString::fromUtf8(first.at(1)));
        if (target.hasQuery() && QUrlQuery(target).hasQueryItem(QStringLiteral("token"))) {
            http(socket, 302, {}, "Location: /\r\nSet-Cookie: dsh-auth-test=v1.synthetic.signature; Path=/; HttpOnly\r\n");
            return;
        }
        if (!headers.contains("dsh-auth-test=")) { http(socket, 401, "{}"); return; }
        if (target.path() == "/api/session/uploadFileBinary") {
            uploads.append(body);
            uploadSessions.append(QUrlQuery(target).queryItemValue(QStringLiteral("sessionId"), QUrl::FullyDecoded));
            const auto receipt = uploadReceipt(body);
            if (holdUploads) { heldUploads.append({socket, receipt}); return; }
            if (rejectUpload) { http(socket, 500, "{}"); return; }
            if (uploadRouteAbsent) { http(socket, 404, {}); return; }
            http(socket, 200, QJsonDocument(QJsonObject{{"ok", true}, {"value", receipt}}).toJson(QJsonDocument::Compact));
            return;
        }
        if (target.path() == "/dsh-go/v1/sessions/deletion") {
            if (holdDeletionProbe) { heldDeletionProbes.append(socket); return; }
            http(socket, 200, QJsonDocument(QJsonObject{{"version", 1}, {"supported", deletionSupported}}).toJson());
            return;
        }
        if (target.path() == "/dsh-go/v1/sessions/delete") {
            const auto id = QJsonDocument::fromJson(body).object().value("sessionId").toString();
            deletePosts.append(id);
            if (holdDeleteIds.contains(id)) { heldDeletes.insert(id, socket); return; }
            if (id == rejectedId) {
                http(socket, 409, QJsonDocument(QJsonObject{{"error", QJsonObject{
                    {"code", rejectionCode}, {"message", "Synthetic authoritative refusal."}}}}).toJson(), {}, deletionRefusalContentType);
                return;
            }
            if (id == mismatchedId) {
                http(socket, 200, R"({"deleted":true,"sessionId":"not-the-requested-id"})");
                return;
            }
            snapshots.remove(id);
            http(socket, 200, QJsonDocument(QJsonObject{{"deleted", true}, {"sessionId", id}}).toJson());
            return;
        }
        const auto envelope = QJsonDocument::fromJson(body).object();
        const auto endpoint = envelope.value("method").toString();
        const auto args = envelope.value("payload").toObject().value("args").toObject();
        if (envelope.value("type") != QStringLiteral("client-request") || endpoint.isEmpty()
            || target.path() != "/api/" + endpoint) protocolFailure = QStringLiteral("bad RPC envelope");
        calls.append(envelope);
        if (errors.contains(endpoint)) {
            http(socket, 200, QJsonDocument(QJsonObject{{"type", "server-response"}, {"rpcId", envelope.value("rpcId")},
                {"result", QJsonObject{{"ok", false}, {"error", errors.value(endpoint)}}}}).toJson(QJsonDocument::Compact));
            return;
        }
        if (hold.contains(endpoint)) { held[endpoint].append({socket, envelope}); return; }
        QJsonValue result;
        if (handler) result = handler(endpoint, args);
        if (result.isUndefined() || result.isNull()) result = defaultResult(endpoint, args);
        respondRpc(socket, envelope, result);
    }
    QJsonValue defaultResult(const QString &endpoint, const QJsonObject &args)
    {
        if (endpoint == "session/list") {
            QJsonArray items;
            for (auto it = snapshots.cbegin(); it != snapshots.cend(); ++it) {
                QJsonObject summary{{"sessionId", it.key()}, {"agentAvailable", true}, {"running", false},
                                    {"cwd", "/host/work"}, {"projections", it.value().value("projections")}};
                const auto origin = it.value().value("header").toObject().value("origin");
                if (!origin.isUndefined()) summary.insert("origin", origin);
                items.append(summary);
            }
            return QJsonObject{{"items", items}};
        }
        if (endpoint == "session/modelCatalog") return QJsonObject{{"groups", QJsonArray{QJsonObject{
            {"id", "deepseek-official"}, {"name", "DeepSeek"}, {"models", QJsonArray{QJsonObject{{"id", "deepseek-flash"}, {"name", "DeepSeek Flash"}}}}}}}};
        if (endpoint == "permissionPresets/catalog") return QJsonObject{{"options", QJsonArray{
            QJsonObject{{"value", "read-only"}, {"name", "Read only"}}}}, {"defaultPreset", "read-only"}};
        if (endpoint == "credentials/describe") return QJsonObject{{"DEEPSEEK_API_KEY", QJsonObject{{"configured", true}, {"source", "env"}, {"writable", false}}}};
        if (endpoint == "session/projections") return snapshots.value(args.value("request").toObject().value("sessionId").toString()).value("projections");
        if (endpoint == "session/fork" || endpoint == "session/create") {
            const QString id = endpoint == "session/fork" ? QStringLiteral("fork-1") : QStringLiteral("new-1");
            snapshots[id] = snapshot(id);
            return QJsonObject{{"sessionId", id}};
        }
        if (endpoint == "session/rename") return QJsonObject{{"title", args.value("request").toObject().value("title")}, {"seq", 50}};
        if (endpoint == "session/selectModel") return QJsonObject{{"selected", QJsonObject{{"provider", "deepseek-official"}, {"model", "deepseek-flash"}}}};
        if (endpoint == "commands/execute") return QJsonObject{{"result", QJsonObject{{"kind", "success"}}}};
        if (endpoint == "userQuestions/answer") return true;
        return QJsonObject{{"accepted", true}};
    }
};
}

class EngineTest final : public QObject
{
    Q_OBJECT
private slots:
    void interleavedSessionsAndDurableReplacement();
    void publicSubagentTurnsStayParentScoped();
    void childFollowAdmissionStaysBounded();
    void handshakeAndStreamErrors();
    void reconnectDoesNotReplayAndRetiresReplies();
    void approvalReplaySettlesFromAudit_data();
    void approvalReplaySettlesFromAudit();
    void approvalAbsenceRemainsStale();
    void approvalReplayDoesNotSettleLaterDelivery();
    void approvalIntentRejectsChangedDelivery();
    void approvalReplyCannotOverrideAuditedOutcome_data();
    void approvalReplyCannotOverrideAuditedOutcome();
    void workspaceOrderFeedProjectsNativeRanks();
    void workspaceOrderRejectsUnavailable_data();
    void workspaceOrderRejectsUnavailable();
    void workspaceOrderRejectsChangedCapture();
    void workspaceOrderSuppressesNoOps();
    void workspaceOrderWritesWaitForFeed();
    void workspaceOrderAdvertisedRevisionOnly();
    void workspaceOrderConflictRefreshesOnlyWorkspace();
    void workspaceOrderFailureIsScopedAndNotRetried_data();
    void workspaceOrderFailureIsScopedAndNotRetried();
    void workspaceOrderScopeChangeRetiresPending_data();
    void workspaceOrderScopeChangeRetiresPending();
    void workspaceOrderIgnoresWorkspaceRpcReceipts();
    void sessionPinsColdBaselineIsPassive_data();
    void sessionPinsColdBaselineIsPassive();
    void sessionPinsDeduplicateUntilFeedConfirmation();
    void sessionPinsLiveDeltaPublishesGranularRoles();
    void sessionPinsRejectUnavailable_data();
    void sessionPinsRejectUnavailable();
    void sessionPinsRefreshRetiresPendingAndLateFrames();
    void sessionPinsNestedRefreshKeepsOneAuthoritativeFeed();
    void sessionPinsEpochChangeRetiresPending_data();
    void sessionPinsEpochChangeRetiresPending();
    void sessionPinsFailureDoesNotRetry();
    void sessionPinsSessionInventoryDeltas();
    void workspaceOrderRejectsPinnedSourceAndDestination_data();
    void workspaceOrderRejectsPinnedSourceAndDestination();
    void cancelAcknowledgementSerializesSubmissions_data();
    void cancelAcknowledgementSerializesSubmissions();
    void cancelFailureAllowsRetry_data();
    void cancelFailureAllowsRetry();
    void cancelReplyCannotCrossConnectionEpoch_data();
    void cancelReplyCannotCrossConnectionEpoch();
    void cancelPendingSurvivesFollowReplacement();
    void cancelRetiresPendingSubmissionReply();
    void cancelDuringForkSelectionBlocksSubmission_data();
    void cancelDuringForkSelectionBlocksSubmission();
    void toolInterruptionBelongsToItsResult();
    void interruptedAttemptStaysSeparateFromNextTurn_data();
    void interruptedAttemptStaysSeparateFromNextTurn();
    void questionValidationExternalResolutionAndContinuation();
    void uploadReceiptAdmissionAndFailure();
    void historyGapRepairAndLatePages();
    void controlsAndHistoricalBranch();
    void deletionPreservesUnconfirmedSessions();
    void deletionBatchReceiptsStayBoundToSelectedIds_data();
    void deletionBatchReceiptsStayBoundToSelectedIds();
    void deletionRetiresOnConnectionChange_data();
    void deletionRetiresOnConnectionChange();
    void deletionRefreshDuringCapabilityDoesNotSubmitEarly();
    void deletionRejectsUnboundSuccess_data();
    void deletionRejectsUnboundSuccess();
    void deletionFailureReceiptsRespectCommitPhase_data();
    void deletionFailureReceiptsRespectCommitPhase();
    void lateNavigationDoesNotReplaceUserSelection_data();
    void lateNavigationDoesNotReplaceUserSelection();
    void messageVersionsRequireDurableCorrelation();
    void messageVersionFailureAndNonEditBranches_data();
    void messageVersionFailureAndNonEditBranches();
    void messageVersionNavigationRejectsStaleReads();
    void messageVersionWriteConflictKeepsSelection();
    void messageVersionSelectionSurvivesColdReconnect();
    void failedChainedEditKeepsSelectedVersion_data();
    void failedChainedEditKeepsSelectedVersion();
    void compactToolsCommitWithoutDuplication_data();
    void compactToolsCommitWithoutDuplication();
    void imageEditPreservesBytesAndBranchesOnce();
    void publicContractFrames();
    void imageCapabilitiesUseExactSnapshotRoute();
    void imagePromptIsAtomicAndLossless();
    void imagePreparationStopsOnTargetChange();
    void imagePreparationStopsOnReconnect();
    void imageAdmissionRejectionRetainsContent();
    void imageTurnFailureIsRequestCorrelated();
    void imageTurnFailureBeforeAdmission();
    void staleForkRepliesCannotUseNewSubmission_data();
    void staleForkRepliesCannotUseNewSubmission();
    void pendingModelSelectionBlocksSubmission();
    void contextCapacityNeverBorrowsAnotherRoute();
    void moneyAndUsageKeepTheirSettlementScope();
    void settledAccountingSurvivesRegionsAndColdHistory();
    void walletLateReplyCannotRestorePreviousAccount();
    void selectedFilesProjectWithoutUploading();
    void onlyExplicitItemUploads();
    void selectedFileBatchRejectsLocally_data();
    void selectedFileBatchRejectsLocally();
    void selectedFileUploadUsesBatchSnapshot();
    void selectedFileReceiptPreventsPrompt_data();
    void selectedFileReceiptPreventsPrompt();
    void selectedFileGrantExpiresOnReconnect();
    void selectedFileLegacyStopsOnModelSwitch();
};

void EngineTest::publicSubagentTurnsStayParentScoped()
{
    HostPeer host;
    const auto withCatalog = [](QJsonObject snap, const QJsonArray &catalog) {
        auto projections = snap.value("projections").toObject();
        auto values = projections.value("values").toObject();
        values.insert("subagentCatalog", catalog);
        projections.insert("values", values);
        snap.insert("projections", projections);
        return snap;
    };
    const auto entry = [](const QString &id, const QString &mode = QStringLiteral("continuable")) {
        return QJsonObject{{"id", id}, {"mode", mode}, {"label", "Same public label"}, {"createdAt", 1}};
    };
    const auto childSnapshot = [](const QString &id, const QString &parent, bool seeded = false) {
        QJsonArray records;
        if (seeded) {
            records.append(logEvent(0, "turn/start", {{"turn", 99}}));
            const QJsonArray inheritedContent{QJsonObject{{"type", "text"}, {"text", "PRIVATE_ANCESTOR"}}};
            const QJsonObject inheritedMessage{{"id", "ancestor"}, {"role", "assistant"}, {"content", inheritedContent}};
            records.append(logEvent(1, "assistant/message", {{"turn", 99}, {"message", inheritedMessage}}));
        }
        const int descriptor = records.size();
        records.append(logEvent(descriptor, "subagent/descriptor", {{"version", 0}, {"mode", "continuable"},
            {"label", "Same public label"}, {"provider", "spawn"}}));
        records.append(logEvent(descriptor + 1, "turn/start", {{"turn", 1}}));
        records.append(logEvent(descriptor + 2, "tool/call", {{"turn", 1}, {"callId", "shared-call"},
            {"name", "read_owned_sample"}, {"arguments", "{}"}}));
        auto snap = snapshot(id, records);
        auto header = snap.value("header").toObject();
        header.insert("origin", "subagent");
        header.insert("parentSession", parent);
        header.insert("isSeeded", seeded);
        snap.insert("header", header);
        auto projections = snap.value("projections").toObject();
        auto values = projections.value("values").toObject();
        values.insert("subagent", QJsonObject{{"mode", "continuable"}, {"label", "Same public label"}, {"seq", descriptor}});
        projections.insert("values", values);
        snap.insert("projections", projections);
        return snap;
    };
    host.snapshots["a"] = withCatalog(snapshot("a"), {entry("child-a1"), entry("child-a2"), entry("external", "external")});
    host.snapshots["b"] = withCatalog(snapshot("b"), {entry("child-b"), entry("wrong-parent")});
    host.snapshots["child-a1"] = childSnapshot("child-a1", "a");
    host.snapshots["child-a2"] = childSnapshot("child-a2", "a", true);
    host.snapshots["child-b"] = childSnapshot("child-b", "b");
    host.snapshots["wrong-parent"] = childSnapshot("wrong-parent", "a");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1500);
    auto *a = engine.selectedSession();
    const auto run = [](ChatSession *parent, const QString &child, const QString &turn) {
        for (int i = 0; i < parent->messages()->count(); ++i) {
            const auto row = parent->messages()->get(i);
            if (row.value("kind") == "subagent-turn" && row.value("childSessionId") == child && row.value("turnId") == turn) return row;
        }
        return QVariantMap{};
    };
    const auto nested = [&](ChatSession *parent, const QString &child, const QString &turn) {
        return run(parent, child, turn).value("childMessages").value<ChatMessageModel *>();
    };
    QTRY_VERIFY_WITH_TIMEOUT(nested(a, "child-a1", "1") && nested(a, "child-a2", "1"), 1000);
    auto *a1 = nested(a, "child-a1", "1");
    auto *a2 = nested(a, "child-a2", "1");
    QVERIFY(a1 != a2);
    QCOMPARE(a1->get(0).value("toolName").toString(), QStringLiteral("read_owned_sample"));
    QCOMPARE(run(a, "child-a1", "1").value("parentSessionId").toString(), QStringLiteral("a"));
    QCOMPARE(run(a, "child-a1", "1").value("agentName").toString(), QStringLiteral("Same public label"));
    QCOMPARE(run(a, "child-a1", "1").value("status").toString(), QStringLiteral("running"));
    QVERIFY(run(a, "child-a1", "1").value("messageId") != run(a, "child-a2", "1").value("messageId"));
    QVERIFY(run(a, "child-a1", "1").value("runId").toString().isEmpty());
    QVERIFY(run(a, "child-a2", "1").value("runId").toString().isEmpty());
    QCOMPARE(run(a, "child-a1", "1").value("timestampMs").toLongLong(), 1792696279889LL);
    QVERIFY(host.stream("session/follow", "external").isEmpty());
    for (const auto &open : std::as_const(host.opens)) {
        if (open.endpoint != "session/follow") continue;
        const auto request = open.args.value("request").toObject();
        QVERIFY(!request.contains("activate"));
        const auto address = request.value("address").toObject();
        if (address.value("kind") == "subagent") QCOMPARE(address.value("parentSessionId").toString(), QStringLiteral("a"));
    }
    const auto result = [](const QString &text, int turn = 1, bool error = false) {
        return QJsonObject{{"turn", turn}, {"metadata", QJsonObject{{"private", "PRIVATE_RESULT"}}}, {"message", QJsonObject{
            {"id", "result"}, {"role", "tool"}, {"toolCallId", "shared-call"}, {"isError", error}, {"content", QJsonArray{
                QJsonObject{{"type", "text"}, {"text", text}, {"private", "PRIVATE_BLOCK"}},
                QJsonObject{{"type", "reasoning"}, {"text", "PRIVATE_RESULT_REASONING"}}}}}}};
    };
    // Interleaved children deliberately reuse a call ID; results remain independent.
    host.durable("child-a2", logEvent(5, "tool/result", result("result a2", 1, true)));
    host.durable("child-a1", logEvent(3, "tool/result", result("result a1")));
    QTRY_COMPARE_WITH_TIMEOUT(a1->get(0).value("text").toString(), QStringLiteral("result a1"), 1000);
    QTRY_COMPARE_WITH_TIMEOUT(a2->get(0).value("text").toString(), QStringLiteral("result a2"), 1000);
    QCOMPARE(a1->get(0).value("status").toString(), QStringLiteral("complete"));
    QCOMPARE(a2->get(0).value("status").toString(), QStringLiteral("error"));
    QVERIFY(run(a, "child-a2", "99").isEmpty());
    QCOMPARE(a1->get(0).value("timestampMs").toLongLong(), 1792696279889LL);
    QVERIFY(!QJsonDocument::fromVariant(a1->get(0)).toJson().contains("PRIVATE"));
    host.durable("child-a1", logEvent(4, "assistant/message", {{"turn", 1}, {"step", 1}, {"message", QJsonObject{
        {"id", "reply"}, {"role", "assistant"}, {"metadata", QJsonObject{{"reasoning", "PRIVATE_METADATA"}}},
        {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", "Public reply"}},
            QJsonObject{{"type", "reasoning"}, {"text", "Public presentation reasoning"}, {"metadata", "PRIVATE_METADATA"}},
            QJsonObject{{"type", "private"}, {"text", "PRIVATE_CONTENT"}}}}}}}));
    host.durable("child-a1", logEvent(5, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}}));
    host.durable("child-a2", logEvent(6, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "aborted"}, {"reason", QJsonObject{{"kind", "parent"}}}}}}));
    QTRY_COMPARE_WITH_TIMEOUT(run(a, "child-a1", "1").value("status").toString(), QStringLiteral("complete"), 1000);
    QTRY_COMPARE_WITH_TIMEOUT(run(a, "child-a2", "1").value("status").toString(), QStringLiteral("interrupted"), 1000);
    QCOMPARE(a1->get(1).value("thinking").toString(), QStringLiteral("Public presentation reasoning"));
    QVERIFY(!QJsonDocument::fromVariant(a1->get(1)).toJson().contains("PRIVATE"));
    QVERIFY(!a1->get(1).value("canRetry").toBool());
    host.durable("child-a1", logEvent(6, "turn/start", {{"turn", 2}}));
    host.durable("child-a1", logEvent(7, "tool/call", {{"turn", 2}, {"callId", "shared-call"}, {"name", "read_second"}, {"arguments", "{}"}}));
    const QJsonObject resumedTiming{{"settledMs", 1}, {"active", QJsonObject{{"since", 1792696279889.0}, {"through", 1792696279889.0}}}};
    host.item(host.stream("session/control"), {{"type", "projection"}, {"sessionId", "child-a1"}, {"seq", 6},
        {"changes", QJsonArray{QJsonObject{{"key", "subagentTiming"}, {"val", resumedTiming}}}}});
    QTRY_VERIFY_WITH_TIMEOUT(nested(a, "child-a1", "2"), 1000);
    auto *second = nested(a, "child-a1", "2");
    QVERIFY(second != a1);
    // A late result names the old turn, not whichever turn is currently active.
    host.durable("child-a1", logEvent(8, "tool/result", result("late first result", 1)));
    QTRY_COMPARE_WITH_TIMEOUT(a1->get(0).value("text").toString(), QStringLiteral("late first result"), 1000);
    QCOMPARE(second->get(0).value("status").toString(), QStringLiteral("running"));
    QCOMPARE(second->get(0).value("toolName").toString(), QStringLiteral("read_second"));
    host.durable("child-a1", logEvent(9, "private/summary", {{"turn", 999}, {"runId", "untrusted-run"}, {"summary", "PRIVATE"}}));
    auto untimed = logEvent(0, "tool/call", {{"turn", 1}, {"callId", "fake-spawn"}, {"name", "spawn"}, {"arguments", "{}"}});
    untimed.insert("time", -1);
    host.durable("a", untimed);
    QTRY_VERIFY_WITH_TIMEOUT(a->messages()->find("tool:fake-spawn"), 1000);
    QVERIFY(!a->messages()->find("tool:fake-spawn")->timestampMs.isValid());
    QCOMPARE(a->messages()->count(), 4); // Three verified child turns plus the real parent tool row.
    const auto oldA = host.stream("session/follow", "child-a1");
    engine.selectSession("b");
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    auto *b = engine.selectedSession();
    QTRY_VERIFY_WITH_TIMEOUT(nested(b, "child-b", "1"), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(host.cancelledStreams.contains(oldA), 1000);
    QVERIFY(run(b, "wrong-parent", "1").isEmpty());
    host.item(oldA, {{"type", "event"}, {"event", logEvent(10, "tool/result", result("retired stream", 2))}});
    host.durable("child-b", logEvent(3, "tool/result", result("result b")));
    QTRY_COMPARE_WITH_TIMEOUT(nested(b, "child-b", "1")->get(0).value("text").toString(), QStringLiteral("result b"), 1000);
    QCOMPARE(second->get(0).value("text").toString(), QString());
    QCOMPARE(run(a, "child-a1", "2").value("status").toString(), QStringLiteral("unknown"));
    engine.selectSession("a");
    QTRY_VERIFY_WITH_TIMEOUT(host.stream("session/follow", "child-a1") != oldA, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(run(a, "child-a1", "2").value("status").toString(), QStringLiteral("running"), 1000);
    const auto gapStream = host.stream("session/follow", "child-a1");
    host.item(gapStream, {{"type", "event"}, {"event", logEvent(11, "tool/result", result("out of order", 2))}});
    QTRY_VERIFY_WITH_TIMEOUT(host.stream("session/follow", "child-a1") != gapStream, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(run(a, "child-a1", "2").value("status").toString(), QStringLiteral("running"), 1000);
    QCOMPARE(nested(a, "child-a1", "2")->get(0).value("text").toString(), QString());
    QVERIFY(host.protocolFailure.isEmpty());
}

void EngineTest::childFollowAdmissionStaysBounded()
{
    HostPeer host;
    QJsonArray catalog;
    const auto addChild = [&](const QString &id) {
        catalog.append(QJsonObject{{"id", id}, {"mode", "continuable"}, {"label", "Owned child"}, {"createdAt", 1}});
        auto child = snapshot(id, {logEvent(0, "subagent/descriptor", {{"version", 0}, {"mode", "continuable"},
            {"provider", "spawn"}, {"label", "Owned child"}}), logEvent(1, "turn/start", {{"turn", 1}})});
        auto header = child.value("header").toObject();
        header.insert("origin", "subagent");
        header.insert("parentSession", "a");
        child.insert("header", header);
        auto projections = child.value("projections").toObject();
        auto values = projections.value("values").toObject();
        values.insert("subagent", QJsonObject{{"mode", "continuable"}, {"label", "Owned child"}, {"seq", 0}});
        projections.insert("values", values);
        child.insert("projections", projections);
        host.snapshots[id] = child;
    };
    for (int i = 0; i < ChatSession::MaxChildFollows * 2 + 1; ++i) addChild(QStringLiteral("child-%1").arg(i));
    auto opening = host.snapshots.value("a");
    auto projections = opening.value("projections").toObject();
    auto values = projections.value("values").toObject();
    values.insert("subagentCatalog", catalog);
    projections.insert("values", values);
    opening.insert("projections", projections);
    host.snapshots["a"] = opening;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_COMPARE_WITH_TIMEOUT(host.activeChildStreams.size(), ChatSession::MaxChildFollows, 1500);
    QCOMPARE(host.peakChildStreams, ChatSession::MaxChildFollows);
    auto *parent = engine.selectedSession();
    const auto rowFor = [parent](const QString &child, const QString &turn) {
        for (int i = 0; i < parent->messages()->count(); ++i) {
            const auto row = parent->messages()->get(i);
            if (row.value("childSessionId") == child && row.value("turnId") == turn) return row;
        }
        return QVariantMap{};
    };
    QString slowChild, slowStream;
    for (const auto &open : std::as_const(host.opens)) {
        const auto address = open.args.value("request").toObject().value("address").toObject();
        if (address.value("kind") != "subagent" || !host.activeChildStreams.contains(open.id)) continue;
        slowChild = address.value("childSessionId").toString();
        slowStream = open.id;
        break;
    }
    QVERIFY(!slowChild.isEmpty());
    QTRY_COMPARE_WITH_TIMEOUT(rowFor(slowChild, "1").value("status").toString(), QStringLiteral("running"), 1000);
    addChild(QStringLiteral("new-child"));
    host.item(host.stream("session/control"), {{"type", "projection"}, {"sessionId", "a"}, {"seq", 0},
        {"changes", QJsonArray{QJsonObject{{"key", "subagentCatalog"}, {"val", catalog}}}}});
    QTRY_COMPARE_WITH_TIMEOUT(rowFor("new-child", "1").value("status").toString(), QStringLiteral("running"), 1800);
    QVERIFY(host.peakChildStreams <= ChatSession::MaxChildFollows);
    QTRY_VERIFY_WITH_TIMEOUT(host.cancelledStreams.contains(slowStream), 1000);
    // No terminal event was delivered for this slow child. Expiring its follow
    // time slice means unknown, never successful completion or cancellation.
    QCOMPARE(rowFor(slowChild, "1").value("status").toString(), QStringLiteral("unknown"));
    // Complete every catalog child, including paused and not-yet-observed ones.
    // The queue must drain their truthful terminal snapshots without retaining watches.
    for (const auto &value : catalog) {
        const auto id = value.toObject().value("id").toString();
        host.durable(id, logEvent(2, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}}));
    }
    const auto allComplete = [&] {
        for (const auto &value : catalog)
            if (rowFor(value.toObject().value("id").toString(), "1").value("status") != "complete") return false;
        return true;
    };
    QTRY_VERIFY_WITH_TIMEOUT(allComplete(), 1800);
    QTRY_VERIFY_WITH_TIMEOUT(host.activeChildStreams.isEmpty(), 1000);
    QVERIFY(host.peakChildStreams <= ChatSession::MaxChildFollows);
    // A real timing projection wakes a settled child on its next turn. No catalog
    // growth, broad observation, model request or permanent idle follow is needed.
    const auto retired = host.stream("session/follow", "new-child");
    host.durable("new-child", logEvent(3, "turn/start", {{"turn", 2}}));
    const QJsonObject timing{{"settledMs", 1}, {"active", QJsonObject{{"since", 1792696279889.0}, {"through", 1792696279889.0}}}};
    host.item(host.stream("session/control"), {{"type", "projection"}, {"sessionId", "new-child"}, {"seq", 3},
        {"changes", QJsonArray{QJsonObject{{"key", "subagentTiming"}, {"val", timing}}}}});
    QTRY_COMPARE_WITH_TIMEOUT(rowFor("new-child", "2").value("status").toString(), QStringLiteral("running"), 1000);
    QVERIFY(host.stream("session/follow", "new-child") != retired);
    QVERIFY(host.peakChildStreams <= ChatSession::MaxChildFollows);
    engine.selectSession("b");
    QTRY_VERIFY_WITH_TIMEOUT(host.activeChildStreams.isEmpty(), 1000);
    QVERIFY(host.protocolFailure.isEmpty());
}

void EngineTest::interleavedSessionsAndDurableReplacement()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1500);
    auto *a = engine.selectedSession();
    QCOMPARE(a->sessionId(), QStringLiteral("a"));
    engine.selectSession(QStringLiteral("b"));
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    auto *b = engine.selectedSession();
    QCOMPARE(a->workspaceId(), QStringLiteral("wa"));
    QCOMPARE(b->workspaceId(), QStringLiteral("wb"));
    host.durable("a", logEvent(0, "turn/start", {{"turn", 1}}));
    host.durable("a", logEvent(1, "user/message", userMessage("user-a", "Alpha prompt")));
    host.durable("b", logEvent(0, "turn/start", {{"turn", 1}}));
    host.durable("b", logEvent(1, "user/message", userMessage("user-b", "Beta prompt")));
    auto streamFrame = [&host](const QString &id, QJsonObject frame) {
        frame.insert("attemptId", id + ":1");
        host.follow(id, {{"type", "assistant-stream"}, {"frame", frame}});
    };
    streamFrame("a", {{"type", "start"}, {"revision", 1}, {"turn", 1}, {"step", 1}, {"startedAfterSeq", 1}});
    streamFrame("b", {{"type", "start"}, {"revision", 1}, {"turn", 1}, {"step", 1}, {"startedAfterSeq", 1}});
    streamFrame("a", {{"type", "chunk"}, {"revision", 2}, {"index", 0}, {"chunk", QJsonObject{{"type", "reasoning-delta"}, {"index", 0}, {"text", "Think A"}}}});
    streamFrame("b", {{"type", "chunk"}, {"revision", 2}, {"index", 0}, {"chunk", QJsonObject{{"type", "text-delta"}, {"index", 0}, {"text", "Answer B"}}}});
    streamFrame("a", {{"type", "chunk"}, {"revision", 3}, {"index", 1}, {"chunk", QJsonObject{{"type", "text-delta"}, {"index", 1}, {"text", "Answer A"}}}});
    QTRY_COMPARE_WITH_TIMEOUT(a->messages()->get(1).value("text").toString(), QStringLiteral("Answer A"), 1000);
    QCOMPARE(a->messages()->get(1).value("thinking").toString(), QStringLiteral("Think A"));
    QCOMPARE(b->messages()->get(1).value("text").toString(), QStringLiteral("Answer B"));
    QCOMPARE(b->messages()->get(1).value("thinking").toString(), QString());
    QJsonObject assistant{{"id", "assistant-a"}, {"role", "assistant"}, {"content", QJsonArray{
        QJsonObject{{"type", "reasoning"}, {"text", "Think A"}}, QJsonObject{{"type", "text"}, {"text", "Answer A"}}}}};
    host.durable("a", logEvent(2, "assistant/message", {{"turn", 1}, {"step", 1}, {"message", assistant}}));
    streamFrame("a", {{"type", "end"}, {"revision", 4}, {"index", 2}, {"outcome", QJsonObject{{"kind", "committed"}, {"seq", 2}, {"eventType", "assistant/message"}}}});
    host.durable("a", logEvent(3, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}}));
    QTRY_COMPARE_WITH_TIMEOUT(a->messages()->get(1).value("messageId").toString(), QStringLiteral("assistant-a"), 1000);
    QCOMPARE(a->messages()->count(), 2);
    QVERIFY(!a->messages()->get(1).value("streaming").toBool());
    QTRY_VERIFY_WITH_TIMEOUT(!a->running(), 1000);
    QVERIFY(b->running());
    host.follow("a", {{"type", "event"}, {"event", logEvent(2, "assistant/message", {{"message", assistant}})}});
    host.event({{"type", "emit"}, {"event", "api-session/error"}, {"args", QJsonArray{"b", "Provider quota exceeded"}}});
    QTRY_COMPARE_WITH_TIMEOUT(b->error(), QStringLiteral("Provider quota exceeded"), 1000);
    QCOMPARE(a->messages()->count(), 2);
    QVERIFY(a->error().isEmpty());
    QVERIFY(host.protocolFailure.isEmpty());
}

void EngineTest::handshakeAndStreamErrors()
{
    HostPeer host;
    host.autoReady = false;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(!host.stream("$events").isEmpty(), 1000);
    QVERIFY(!engine.connected());
    QCOMPARE(host.count("session/list"), 0);
    host.event({{"type", "emit"}, {"event", "api-session/status"}, {"args", QJsonArray{"a", true}}});
    QTRY_VERIFY_WITH_TIMEOUT(!engine.error().isEmpty(), 1000);
    host.autoReady = true;
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1500);
    auto *a = engine.selectedSession();
    engine.selectSession("b");
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    auto *b = engine.selectedSession();
    const QJsonObject error{{"type", "error"}, {"streamId", host.stream("session/follow", "a")},
        {"error", QJsonObject{{"code", "session/not-found"}, {"message", "Session absent"}}}};
    host.sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(error).toJson(QJsonDocument::Compact)));
    QTRY_VERIFY_WITH_TIMEOUT(!a->ready(), 1000);
    QVERIFY(a->error().contains("Session absent"));
    QVERIFY(b->ready());
    QVERIFY(engine.connected());
    transport.logout();
    QVERIFY(!engine.connected());
    QCOMPARE(engine.rowCount(), 0);
    QVERIFY(!engine.selectedSession());
}

void EngineTest::reconnectDoesNotReplayAndRetiresReplies()
{
    HostPeer host;
    QVERIFY(host.start());
    host.pendingEvents = QJsonArray{approval("approval-1", "a")};
    host.hold.insert("session/prompt");
    host.hold.insert("$events/result");
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy failed(session, &ChatSession::sendFailed);
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("One prompt", {}));
    const auto displayedEpoch = card(session, "approval-1").value("epoch").toULongLong();
    const auto displayedIntent = session->approvalIntent();
    QVERIFY(replyApproval(session, "approval-1", "allow"));
    QVERIFY(!replyApproval(session, "approval-1", "allow"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 1, 1000);
    const auto firstClient = host.lastArgs("$events/result").value("clientId").toString();
    host.autoReady = false;
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
    QVERIFY(!replyApproval(session, "approval-1", "deny"));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    host.release("session/prompt");
    const auto oldReplies = host.held.take("$events/result");
    host.autoReady = true;
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1500);
    QCOMPARE(host.count("session/prompt"), 1);
    QCOMPARE(host.count("$events/result"), 1);
    QCOMPARE(accepted.count(), 0);
    QCOMPARE(card(session, "approval-1").value("state").toString(), QStringLiteral("pending"));
    QVERIFY(!session->respondApproval("approval-1", "allow", session->sessionId(), displayedEpoch, displayedIntent));
    QVERIFY(replyApproval(session, "approval-1", "deny"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 2, 1000);
    QVERIFY(host.lastArgs("$events/result").value("clientId").toString() != firstClient);
    QCOMPARE(host.lastArgs("$events/result").value("outcome").toObject().value("value").toString(), QStringLiteral("rejected"));
    const auto freshReplies = host.held.take("$events/result");
    host.held.insert("$events/result", oldReplies);
    host.release("$events/result", QJsonObject{});
    QTest::qWait(20);
    QCOMPARE(card(session, "approval-1").value("state").toString(), QStringLiteral("sending"));
    host.held.insert("$events/result", freshReplies);
    host.event({{"type", "cancel"}, {"eventId", "approval-1"}});
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "approval-1").value("state").toString(), QStringLiteral("resolved"), 1000);
    host.release("$events/result", QJsonObject{});
    QVERIFY(!replyApproval(session, "approval-1", "allow"));
}

void EngineTest::approvalReplaySettlesFromAudit_data()
{
    QTest::addColumn<QString>("outcome");
    QTest::newRow("denied-offline") << QStringLiteral("rejected");
    QTest::newRow("cancelled-offline") << QStringLiteral("cancelled");
}

void EngineTest::approvalReplaySettlesFromAudit()
{
    QFETCH(QString, outcome);
    HostPeer host;
    QVERIFY(host.start());
    const auto asked = logEvent(0, "approval/asked", {{"id", "audit-a"}, {"callId", "call-1"}});
    host.snapshots["a"] = snapshot("a", {asked});
    host.snapshots["b"] = snapshot("b", {logEvent(0, "approval/asked", {{"id", "audit-b"}, {"callId", "call-1"}})});
    host.pendingEvents = {approval("delivery-a", "a"), approval("delivery-b", "b")};
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.sessionForId("a");
    auto *other = engine.sessionForId("b");
    QTRY_VERIFY_WITH_TIMEOUT(other && other->ready(), 1000);
    host.autoReady = false;
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
    host.snapshots["a"] = snapshot("a", {asked,
        logEvent(1, "approval/decided", {{"id", "delivery-a"}, {"outcome", "allowed-once"}}),
        logEvent(2, "approval/decided", {{"id", "audit-a"}, {"outcome", outcome}}),
        logEvent(3, "tool/result", {{"message", QJsonObject{{"toolCallId", "call-1"}, {"isError", true},
            {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", "Operation not permitted"}}}}}}})});
    host.pendingEvents = {approval("delivery-b", "b")};
    host.autoReady = true;
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(session->ready() && other->ready(), 1500);
    QCOMPARE(card(session, "delivery-a").value("state").toString(), QStringLiteral("resolved"));
    QCOMPARE(card(session, "delivery-a").value("approvalOutcome").toString(), outcome);
    QCOMPARE(card(other, "delivery-b").value("state").toString(), QStringLiteral("pending"));
    QVERIFY(!card(other, "delivery-b").contains("approvalOutcome"));
    QVERIFY(!replyApproval(session, "delivery-a", "allow"));
    QCOMPARE(host.count("$events/result"), 0);
    host.event(approval("delivery-a", "a"));
    QTest::qWait(20);
    QCOMPARE(card(session, "delivery-a").value("approvalOutcome").toString(), outcome);
    QCOMPARE(card(session, "delivery-a").value("state").toString(), QStringLiteral("resolved"));
    QVERIFY(!session->hasPendingApproval("delivery-a", engine.connectionEpoch()));
}

void EngineTest::approvalAbsenceRemainsStale()
{
    HostPeer host;
    QVERIFY(host.start());
    host.pendingEvents = {approval("delivery-a", "a")};
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QTRY_VERIFY_WITH_TIMEOUT(session->hasPendingApproval("delivery-a", engine.connectionEpoch()), 1000);
    const auto oldEpoch = engine.connectionEpoch();
    host.autoReady = false;
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(!engine.connected() && !session->ready(), 1000);
    host.pendingEvents = {};
    host.autoReady = true;
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(engine.connectionEpoch() != oldEpoch && engine.connected() && session->ready(), 1500);
    session->reconcileRequests(); // The timer's expiry is not settlement evidence.
    QCOMPARE(card(session, "delivery-a").value("state").toString(), QStringLiteral("stale"));
    QVERIFY(!card(session, "delivery-a").contains("approvalOutcome"));
    QVERIFY(!replyApproval(session, "delivery-a", "allow"));
    QCOMPARE(host.count("$events/result"), 0);
}

void EngineTest::approvalReplayDoesNotSettleLaterDelivery()
{
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots["a"] = snapshot("a", {
        logEvent(0, "approval/asked", {{"id", "old-audit"}, {"callId", "call-1"}}),
        logEvent(1, "approval/decided", {{"id", "old-audit"}, {"outcome", "rejected"}}),
        logEvent(2, "tool/result", {{"message", QJsonObject{{"toolCallId", "call-1"}, {"isError", true}}}})});
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QVERIFY(session->pendingRequests().isEmpty());
    host.event(approval("later-delivery", "a"));
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "later-delivery").value("state").toString(), QStringLiteral("pending"), 1000);
    engine.reopen(session);
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1000);
    QCOMPARE(card(session, "later-delivery").value("state").toString(), QStringLiteral("pending"));
    QVERIFY(!card(session, "later-delivery").contains("approvalOutcome"));
    host.durable("a", logEvent(3, "approval/asked", {{"id", "later-audit"}, {"callId", "call-1"}}));
    host.durable("a", logEvent(4, "approval/decided", {{"id", "later-audit"}, {"outcome", "cancelled"}}));
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "later-delivery").value("approvalOutcome").toString(), QStringLiteral("cancelled"), 1000);
    QCOMPARE(host.count("$events/result"), 0);

    // The next owner can deliver a different event before follow refreshes a cached open ask.
    const auto previousAsk = logEvent(5, "approval/asked", {{"id", "owner-audit"}, {"callId", "call-1"}});
    host.durable("a", previousAsk);
    host.event(approval("owner-before", "a"));
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "owner-before").value("state").toString(), QStringLiteral("pending"), 1000);
    host.autoReady = false;
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
    host.snapshots["a"] = snapshot("a", {previousAsk,
        logEvent(6, "approval/decided", {{"id", "owner-audit"}, {"outcome", "rejected"}}),
        logEvent(7, "approval/asked", {{"id", "fresh-owner-audit"}, {"callId", "call-1"}})});
    host.pendingEvents = {approval("owner-after", "a")};
    host.autoSnapshot = false;
    host.autoReady = true;
    engine.refresh();
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "owner-after").value("state").toString(), QStringLiteral("pending"), 1500);
    QVERIFY(!session->ready());
    QCOMPARE(card(session, "owner-before").value("state").toString(), QStringLiteral("stale"));
    QCOMPARE(host.count("$events/result"), 0);
    QTRY_VERIFY_WITH_TIMEOUT(!host.stream("session/follow", "a").isEmpty(), 1000);
    host.follow("a", host.snapshots.value("a"));
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1000);
    QCOMPARE(card(session, "owner-before").value("state").toString(), QStringLiteral("resolved"));
    QCOMPARE(card(session, "owner-before").value("approvalOutcome").toString(), QStringLiteral("rejected"));
    QCOMPARE(card(session, "owner-after").value("state").toString(), QStringLiteral("pending"));
    QVERIFY(!card(session, "owner-after").contains("approvalOutcome"));
    QCOMPARE(host.count("$events/result"), 0);
    QVERIFY(replyApproval(session, "owner-after", "deny"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 1, 1000);
    QCOMPARE(host.lastArgs("$events/result").value("eventId").toString(), QStringLiteral("owner-after"));
}

void EngineTest::approvalIntentRejectsChangedDelivery()
{
    HostPeer host;
    QVERIFY(host.start());
    host.pendingEvents = {approval("delivery-a", "a"), approval("delivery-b", "b")};
    host.hold.insert("$events/result");
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.sessionForId("a");
    const auto epoch = engine.connectionEpoch();
    const auto intent = session->approvalIntent();
    QVERIFY(intent);
    engine.selectSession("b");
    QVERIFY(!session->respondApproval("delivery-a", "allow", "a", epoch, intent));
    auto *other = engine.selectedSession();
    QTRY_VERIFY_WITH_TIMEOUT(other->ready(), 1000);
    QVERIFY(!other->respondApproval("delivery-b", "allow", "a", epoch, other->approvalIntent()));
    engine.selectSession("a");
    QVERIFY(!session->respondApproval("delivery-a", "allow", "a", epoch, intent));
    const auto beforeFollow = session->approvalIntent();
    engine.reopen(session);
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1000);
    QVERIFY(!session->respondApproval("delivery-a", "allow", "a", epoch, beforeFollow));
    QCOMPARE(host.count("$events/result"), 0);
    QVERIFY(replyApproval(session, "delivery-a", "deny"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 1, 1000);
    QCOMPARE(host.lastArgs("$events/result").value("eventId").toString(), QStringLiteral("delivery-a"));
    QCOMPARE(host.lastArgs("$events/result").value("outcome").toObject().value("value").toString(), QStringLiteral("rejected"));
    engine.selectSession("b");
    auto next = approval("delivery-next", "a");
    auto payload = next.value("request").toObject();
    payload.insert("callId", "call-next");
    next.insert("request", payload);
    host.event(next);
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "delivery-next").value("state").toString(), QStringLiteral("pending"), 1000);
    host.release("$events/result", QJsonObject{});
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "delivery-a").value("state").toString(), QStringLiteral("resolved"), 1000);
    QCOMPARE(card(session, "delivery-next").value("state").toString(), QStringLiteral("pending"));
    engine.selectSession("a");
    QVERIFY(replyApproval(session, "delivery-next", "deny"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 2, 1000);
    QCOMPARE(host.lastArgs("$events/result").value("eventId").toString(), QStringLiteral("delivery-next"));
}

void EngineTest::approvalReplyCannotOverrideAuditedOutcome_data()
{
    QTest::addColumn<bool>("failedReply");
    QTest::newRow("late-acknowledgement") << false;
    QTest::newRow("late-error") << true;
}

void EngineTest::approvalReplyCannotOverrideAuditedOutcome()
{
    QFETCH(bool, failedReply);
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots["a"] = snapshot("a", {logEvent(0, "approval/asked", {{"id", "audit-a"}, {"callId", "call-1"}})});
    host.pendingEvents = {approval("delivery-a", "a")};
    host.hold.insert("$events/result");
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QVERIFY(replyApproval(session, "delivery-a", "deny"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 1, 1000);
    host.durable("a", logEvent(1, "approval/decided", {{"id", "audit-a"}, {"outcome", "cancelled"}}));
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "delivery-a").value("approvalOutcome").toString(), QStringLiteral("cancelled"), 1000);
    if (failedReply) host.releaseError("$events/result", {{"code", "gateway/internal"}, {"message", "late receipt failure"}});
    else host.release("$events/result", QJsonObject{});
    QTest::qWait(20);
    QCOMPARE(card(session, "delivery-a").value("state").toString(), QStringLiteral("resolved"));
    QCOMPARE(card(session, "delivery-a").value("approvalOutcome").toString(), QStringLiteral("cancelled"));
    QVERIFY(!replyApproval(session, "delivery-a", "allow"));
    QCOMPARE(host.count("$events/result"), 1);
}

void EngineTest::workspaceOrderFeedProjectsNativeRanks()
{
    HostPeer host;
    QVERIFY(host.start());
    for (const auto &id : {"c", "d", "unaccounted"}) host.snapshots.insert(id, snapshot(id));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"c", "a", "b"}),
        orderedWorkspace("wb", {"d"})}}, {"archivedSessionIds", QJsonArray{}}};
    host.hold.insert("session/list");
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().size(), 2, 1000);
    QCOMPARE(engine.rowCount(), 0);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/list"), 1, 1000);
    host.release("session/list", QJsonObject{{"items", QJsonArray{
        QJsonObject{{"sessionId", "a"}}, QJsonObject{{"sessionId", "b"}}, QJsonObject{{"sessionId", "c"}},
        QJsonObject{{"sessionId", "d"}}, QJsonObject{{"sessionId", "unaccounted"}}}}});
    QTRY_COMPARE_WITH_TIMEOUT(engine.rowCount(), 5, 1000);
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 1);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::ManualRankRole).toInt(), 2);
    QCOMPARE(sessionRole(engine, "d", ChatEngine::ManualRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "unaccounted", ChatEngine::ManualRankRole).toInt(), -1);
    QVERIFY(!sessionRole(engine, "unaccounted", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    engine.selectSession("b");
    QSignalSpy rowsChanged(&engine, &QAbstractItemModel::dataChanged);
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"b", "c", "a"})}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 2, 1000);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::ManualRankRole).toInt(), 0);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    QVERIFY(!rowsChanged.isEmpty());
    host.item(host.stream("workspace/follow"), {{"type", "archived"}, {"archivedSessionIds", QJsonArray{"b"}}});
    QTRY_VERIFY_WITH_TIMEOUT(!sessionRole(engine, "b", ChatEngine::OrderMovableRole).toBool(), 1000);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::ManualRankRole).toInt(), 0);

    host.autoWorkspace = false;
    engine.refresh();
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), -1);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/list"), 2, 1000);
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"a", "b", "c"})}});
    QTest::qWait(20);
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), -1);
    host.item(host.stream("workspace/follow"), {{"type", "baseline"}, {"value", host.workspaceState}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 1, 1000);
    QVERIFY(sessionRole(engine, "b", ChatEngine::OrderMovableRole).toBool());
    const QJsonObject ended{{"type", "error"}, {"streamId", host.stream("workspace/follow")},
        {"error", QJsonObject{{"code", "gateway/internal"}, {"message", "feed lost"}}}};
    host.sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(ended).toJson(QJsonDocument::Compact)));
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), -1, 1000);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(engine.connected());
}

void EngineTest::workspaceOrderRejectsUnavailable_data()
{
    QTest::addColumn<QString>("fault");
    for (const auto *fault : {"no-baseline", "missing-source", "missing-target", "unaccounted-source", "unaccounted-target",
                             "wrong-workspace", "cross-workspace-source", "cross-workspace-target", "archived-source",
                             "archived-target", "duplicate-session", "duplicate-workspace", "cross-workspace-duplicate",
                             "missing-session-list", "malformed-session-id", "missing-revision", "malformed-revision", "empty-revision"})
        QTest::newRow(fault) << QString::fromLatin1(fault);
}

void EngineTest::workspaceOrderRejectsUnavailable()
{
    QFETCH(QString, fault);
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.snapshots.insert("unaccounted", snapshot("unaccounted"));
    auto workspace = orderedWorkspace("wa", {"a", "b"});
    auto other = orderedWorkspace("wb", {"c"});
    if (fault == "duplicate-session") workspace.insert("sessionIds", QJsonArray{"a", "a", "b"});
    if (fault == "missing-session-list") workspace.remove("sessionIds");
    if (fault == "malformed-session-id") workspace.insert("sessionIds", QJsonArray{"a", 7, "b"});
    if (fault == "missing-revision") workspace.remove("orderRevision");
    if (fault == "malformed-revision") workspace.insert("orderRevision", 7);
    if (fault == "empty-revision") workspace.insert("orderRevision", "");
    if (fault == "cross-workspace-duplicate") other.insert("sessionIds", QJsonArray{"c", "a"});
    QJsonArray items{workspace, other};
    if (fault == "duplicate-workspace") items.append(workspace);
    QJsonArray archived;
    if (fault == "archived-source") archived.append("a");
    if (fault == "archived-target") archived.append("b");
    host.workspaceState = {{"items", items}, {"archivedSessionIds", archived}};
    host.autoWorkspace = fault != "no-baseline";
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_COMPARE_WITH_TIMEOUT(engine.rowCount(), 4, 1000);
    if (host.autoWorkspace) QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().size(), items.size(), 1000);
    QString source = "a", target = "b", workspaceId = "wa";
    if (fault == "missing-source") source = "absent";
    if (fault == "missing-target") target = "absent";
    if (fault == "unaccounted-source") source = "unaccounted";
    if (fault == "unaccounted-target") target = "unaccounted";
    if (fault == "wrong-workspace") workspaceId = "absent";
    if (fault == "cross-workspace-source") source = "c";
    if (fault == "cross-workspace-target") target = "c";
    engine.moveSessionBefore(workspaceId, source, target, {"a", "b"}, engine.connectionEpoch(), "opaque:r1");
    QCOMPARE(failed.count(), 1);
    QCOMPARE(failed.first().at(0).toString(), source);
    QVERIFY(failed.first().at(1).toString().contains("workspace/order-unavailable"));
    if (fault == "missing-revision") {
        QCOMPARE(sessionRole(engine, "b", ChatEngine::ManualRankRole).toInt(), 1);
        QVERIFY(!sessionRole(engine, "b", ChatEngine::OrderMovableRole).toBool());
    }
    QTest::qWait(20);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
}

void EngineTest::workspaceOrderRejectsChangedCapture()
{
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b", "c"})}},
        {"archivedSessionIds", QJsonArray{}}};
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "b", ChatEngine::OrderMovableRole).toBool(), 1000);
    const QStringList captured{"a", "b", "c"};
    const auto epoch = engine.connectionEpoch();
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"b", "a", "c"})}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 1, 1000);
    engine.moveSessionBefore("wa", "b", "c", captured, epoch, "opaque:r1");
    QCOMPARE(failed.count(), 1);
    QVERIFY(failed.last().at(1).toString().contains("workspace/order-changed"));
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"b", "a"})}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), -1, 1000);
    engine.moveSessionBefore("wa", "a", "b", {"b", "a", "c"}, epoch, "opaque:r1");
    QCOMPARE(failed.count(), 2);
    QVERIFY(failed.last().at(1).toString().contains("workspace/order-changed"));
    engine.moveSessionBefore("wa", "a", "b", {"b", "a"}, epoch + 1, "opaque:r1");
    QCOMPARE(failed.count(), 3);
    QVERIFY(failed.last().at(1).toString().contains("workspace/order-retired"));
    QTest::qWait(20);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
}

void EngineTest::workspaceOrderSuppressesNoOps()
{
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b", "c"})}},
        {"archivedSessionIds", QJsonArray{}}};
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool(), 1000);
    const QStringList captured{"a", "b", "c"};
    const auto epoch = engine.connectionEpoch();
    engine.moveSessionBefore("wa", "a", "a", captured, epoch, "opaque:r1");
    engine.moveSessionBefore("wa", "a", "b", captured, epoch, "opaque:r1");
    engine.moveSessionBefore("wa", "c", {}, captured, epoch, "opaque:r1");
    QTest::qWait(20);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
    QCOMPARE(failed.count(), 0);
}

void EngineTest::workspaceOrderWritesWaitForFeed()
{
    HostPeer host;
    QVERIFY(host.start());
    for (const auto &id : {"c", "d", "e"}) host.snapshots.insert(id, snapshot(id));
    auto workspace = orderedWorkspace("wa", {"a", "b", "c"});
    workspace.insert("updatedAt", "2026-12-03T00:00:00Z");
    host.workspaceState = {{"items", QJsonArray{workspace, orderedWorkspace("wb", {"d", "e"})}},
        {"archivedSessionIds", QJsonArray{}}};
    host.hold.insert("workspace/insertSessionBefore");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool(), 1000);
    engine.selectSession("b");
    const QStringList captured{"a", "b", "c"};
    const auto epoch = engine.connectionEpoch();
    workspace.insert("updatedAt", "2026-12-04T00:00:00Z");
    host.item(host.stream("workspace/follow"), {{"type", "upsert"}, {"workspace", workspace}});
    QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().first().toMap().value("updatedAt").toString(),
                             QStringLiteral("2026-12-04T00:00:00Z"), 1000);
    engine.moveSessionBefore("wa", "c", "a", captured, epoch, "opaque:r1");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 1, 1000);
    QCOMPARE(host.lastArgs("workspace/insertSessionBefore"), (QJsonObject{{"request", QJsonObject{
        {"workspaceId", "wa"}, {"sessionId", "c"}, {"beforeSessionId", "a"}, {"expectedOrderRevision", "opaque:r1"}}}}));
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 2);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(sessionRole(engine, "d", ChatEngine::OrderMovableRole).toBool());
    engine.moveSessionBefore("wa", "b", "a", captured, epoch, "opaque:r1");
    QCOMPARE(failed.count(), 1);
    QVERIFY(failed.first().at(1).toString().contains("workspace/order-pending"));
    engine.moveSessionBefore("wb", "e", "d", {"d", "e"}, epoch, "opaque:r1");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 2, 1000);
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"c", "a", "b"}, "opaque:r2")}});
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wb", {"e", "d"}, "opaque:r2")}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 0, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "e", ChatEngine::ManualRankRole).toInt(), 0, 1000);
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"a", "c", "b"}, "opaque:r3")}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 0, 1000);
    host.release("workspace/insertSessionBefore", QJsonObject{{"workspace", orderedWorkspace("wa", {"c", "a", "b"}, "opaque:r2")}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 1);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));

    engine.moveSessionBefore("wa", "a", {}, {"a", "c", "b"}, epoch, "opaque:r3");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 3, 1000);
    QCOMPARE(host.lastArgs("workspace/insertSessionBefore"), (QJsonObject{{"request", QJsonObject{
        {"workspaceId", "wa"}, {"sessionId", "a"}, {"expectedOrderRevision", "opaque:r3"}}}}));
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 0);
    host.release("workspace/insertSessionBefore", QJsonObject{{"workspace", orderedWorkspace("wa", {"c", "b", "a"}, "opaque:r4")}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 0);
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"c", "b", "a"}, "opaque:r4")}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 2, 1000);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 3);
    QCOMPARE(failed.count(), 1);
}

void EngineTest::workspaceOrderAdvertisedRevisionOnly()
{
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b", "c"}, "opaque:r1")}},
        {"archivedSessionIds", QJsonArray{}}};
    host.hold.insert("workspace/insertSessionBefore");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool(), 1000);
    const QStringList captured{"a", "b", "c"};
    const auto epoch = engine.connectionEpoch();
    engine.moveSessionBefore("wa", "c", "a", captured, epoch, {});
    QCOMPARE(failed.count(), 1);
    host.item(host.stream("workspace/follow"), {{"type", "upsert"},
        {"workspace", orderedWorkspace("wa", {"a", "b", "c"}, "opaque:r2")}});
    QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().first().toMap().value("orderRevision").toString(),
                             QStringLiteral("opaque:r2"), 1000);
    engine.moveSessionBefore("wa", "c", "a", captured, epoch, "opaque:r1");
    QCOMPARE(failed.count(), 2);
    engine.moveSessionBefore("wa", "c", "a", captured, epoch, "opaque:r2");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 1, 1000);
    QCOMPARE(host.lastArgs("workspace/insertSessionBefore"), (QJsonObject{{"request", QJsonObject{
        {"workspaceId", "wa"}, {"sessionId", "c"}, {"beforeSessionId", "a"}, {"expectedOrderRevision", "opaque:r2"}}}}));
    host.release("workspace/insertSessionBefore", QJsonObject{{"workspace", orderedWorkspace("wa", {"c", "a", "b"}, "opaque:r3")}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 2);
}

void EngineTest::workspaceOrderConflictRefreshesOnlyWorkspace()
{
    HostPeer host;
    QVERIFY(host.start());
    for (const auto &id : {"c", "d", "e", "f"}) host.snapshots.insert(id, snapshot(id));
    const auto original = orderedWorkspace("wa", {"a", "b", "c"});
    const auto other = orderedWorkspace("wb", {"f", "d", "e"});
    host.workspaceState = {{"items", QJsonArray{original, other}}, {"archivedSessionIds", QJsonArray{}},
                           {"pinnedSessionIds", QJsonArray{"e"}}};
    host.hold.insert("workspace/insertSessionBefore");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    engine.selectSession("b");
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    const auto epoch = engine.connectionEpoch();
    const auto oldStream = host.stream("workspace/follow");
    const auto control = host.stream("session/control");
    const auto selectedFeed = host.stream("session/follow", "b");
    const auto inventoryReads = host.count("session/list");
    host.autoWorkspace = false;
    engine.moveSessionBefore("wa", "a", {}, {"a", "b", "c"}, epoch, "opaque:r1");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 1, 1000);
    engine.setSelectedWorkspaceId("wb");
    engine.selectSession("d");
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    const auto otherFeed = host.stream("session/follow", "d");
    QSignalSpy selection(&engine, &ChatEngine::selectedSessionChanged);
    host.releaseError("workspace/insertSessionBefore", {{"code", "workspace/order-conflict"}, {"message", "Rejected"}});
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(failed.first().at(0).toString(), QStringLiteral("a"));
    QVERIFY(failed.first().at(1).toString().contains("workspace/order-conflict"));
    QTRY_VERIFY_WITH_TIMEOUT(host.cancelledStreams.contains(oldStream) && host.stream("workspace/follow") != oldStream, 1000);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QCOMPARE(sessionRole(engine, "f", ChatEngine::ManualRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "d", ChatEngine::ManualRankRole).toInt(), 1);
    QCOMPARE(sessionRole(engine, "e", ChatEngine::PinRankRole).toInt(), 0);
    QVERIFY(!sessionRole(engine, "d", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(!sessionRole(engine, "d", ChatEngine::PinnableRole).toBool());
    QCOMPARE(engine.selectedWorkspaceId(), QStringLiteral("wb"));
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("d"));
    host.item(oldStream, {{"type", "baseline"}, {"value", host.workspaceState}});
    host.workspaceState.insert("items", QJsonArray{orderedWorkspace("wa", {"c", "a", "b"}, "opaque:r2"), other});
    host.item(host.stream("workspace/follow"), {{"type", "baseline"}, {"value", host.workspaceState}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 0, 1000);
    QVERIFY(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QCOMPARE(host.stream("session/follow", "b"), selectedFeed);
    QCOMPARE(host.stream("session/control"), control);
    QCOMPARE(host.count("session/list"), inventoryReads);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 1);
    QCOMPARE(engine.connectionEpoch(), epoch);
    QCOMPARE(host.stream("session/follow", "d"), otherFeed);
    QVERIFY(selection.isEmpty());
    QCOMPARE(engine.selectedWorkspaceId(), QStringLiteral("wb"));
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("d"));
    QVERIFY(sessionRole(engine, "d", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(sessionRole(engine, "d", ChatEngine::PinnableRole).toBool());
}

void EngineTest::workspaceOrderFailureIsScopedAndNotRetried_data()
{
    QTest::addColumn<QString>("code");
    QTest::newRow("native-membership-refusal") << QStringLiteral("workspace/move-invalid");
    QTest::newRow("retryable-host-error") << QStringLiteral("gateway/internal");
    QTest::newRow("uncertain-transport") << QString();
}

void EngineTest::workspaceOrderFailureIsScopedAndNotRetried()
{
    QFETCH(QString, code);
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b"})}}, {"archivedSessionIds", QJsonArray{}}};
    host.hold.insert("workspace/insertSessionBefore");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    engine.moveSessionBefore("wa", "a", {}, {"a", "b"}, engine.connectionEpoch(), "opaque:r1");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 1, 1000);
    engine.selectSession("b");
    if (code.isEmpty()) {
        const auto pending = host.held.take("workspace/insertSessionBefore");
        for (const auto &entry : pending) if (entry.socket) entry.socket->abort();
    } else {
        host.releaseError("workspace/insertSessionBefore", {{"code", code}, {"message", "order refused"},
            {"details", QJsonObject{{"retryable", true}}}});
    }
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(failed.first().at(0).toString(), QStringLiteral("a"));
    QVERIFY(!failed.first().at(1).toString().isEmpty());
    if (!code.isEmpty()) QVERIFY(failed.first().at(1).toString().contains(code));
    QVERIFY(engine.sessionForId("b")->error().isEmpty());
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 0);
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    QTest::qWait(50);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 1);
    QCOMPARE(failed.count(), 1);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
}

void EngineTest::workspaceOrderScopeChangeRetiresPending_data()
{
    QTest::addColumn<bool>("switchHost");
    QTest::newRow("reconnect") << false;
    QTest::newRow("new-authority") << true;
}

void EngineTest::workspaceOrderScopeChangeRetiresPending()
{
    QFETCH(bool, switchHost);
    HostPeer host, replacement;
    QVERIFY(host.start());
    QVERIFY(replacement.start());
    host.snapshots.insert("c", snapshot("c"));
    replacement.snapshots.insert("c", snapshot("c"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b", "c"})}}, {"archivedSessionIds", QJsonArray{}}};
    replacement.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"b", "c", "a"})}}, {"archivedSessionIds", QJsonArray{}}};
    host.hold.insert("workspace/insertSessionBefore");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    const auto epoch = engine.connectionEpoch();
    engine.moveSessionBefore("wa", "a", {}, {"a", "b", "c"}, epoch, "opaque:r1");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 1, 1000);
    if (switchHost) transport.login(replacement.url());
    else { host.workspaceState = replacement.workspaceState; host.drop(); }
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(failed.first().at(0).toString(), QStringLiteral("a"));
    QVERIFY(failed.first().at(1).toString().contains("workspace/order-retired"));
    QTRY_VERIFY_WITH_TIMEOUT(engine.connected() && engine.connectionEpoch() != epoch, 1500);
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 2, 1000);
    engine.moveSessionBefore("wa", "b", "a", {"b", "c", "a"}, epoch, "opaque:r1");
    QCOMPARE(failed.count(), 2);
    QVERIFY(failed.last().at(1).toString().contains("workspace/order-retired"));
    host.releaseError("workspace/insertSessionBefore", {{"code", "gateway/internal"}, {"message", "late old reply"}});
    QTest::qWait(30);
    QCOMPARE(failed.count(), 2);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 1);
    QCOMPARE(replacement.count("workspace/insertSessionBefore"), 0);
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 2);
    QVERIFY(!engine.sessionForId("a")->error().contains("late old reply"));
}

void EngineTest::workspaceOrderIgnoresWorkspaceRpcReceipts()
{
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b", "c"})}}, {"archivedSessionIds", QJsonArray{}}};
    for (const auto &endpoint : {"workspace/create", "workspace/rename", "workspace/delete"}) host.hold.insert(endpoint);
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool(), 1000);
    engine.renameWorkspace("wa", "renamed");
    engine.deleteWorkspace("wa");
    engine.createWorkspace("/host/a");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/create"), 1, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/rename"), 1, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/delete"), 1, 1000);
    auto latest = orderedWorkspace("wa", {"c", "a", "b"});
    latest.insert("title", "latest feed title");
    host.item(host.stream("workspace/follow"), {{"type", "upsert"}, {"workspace", latest}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 0, 1000);
    const QJsonObject receipt{{"workspace", orderedWorkspace("wa", {"a", "b", "c"})}};
    host.release("workspace/rename", receipt);
    host.release("workspace/delete", QJsonObject{});
    host.release("workspace/create", receipt);
    QTRY_COMPARE_WITH_TIMEOUT(engine.selectedWorkspaceId(), QStringLiteral("wa"), 1000);
    QTest::qWait(20);
    QCOMPARE(engine.workspaces(), QVariantList{latest.toVariantMap()});
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 0);
}

void EngineTest::sessionPinsColdBaselineIsPassive_data()
{
    QTest::addColumn<bool>("workspaceFirst");
    QTest::newRow("workspace-first") << true;
    QTest::newRow("inventory-first") << false;
}

void EngineTest::sessionPinsColdBaselineIsPassive()
{
    QFETCH(bool, workspaceFirst);
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.snapshots.insert("outside", snapshot("outside"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "c"}), orderedWorkspace("wb", {"b"})}},
        {"archivedSessionIds", QJsonArray{}}, {"pinnedSessionIds", QJsonArray{"b", "c", "b", "absent"}}};
    if (workspaceFirst) host.hold.insert("session/list");
    else host.autoWorkspace = false;
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    if (workspaceFirst) {
        QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().size(), 2, 1000);
        QCOMPARE(engine.rowCount(), 0);
        QTRY_COMPARE_WITH_TIMEOUT(host.count("session/list"), 1, 1000);
        host.release("session/list", QJsonObject{{"items", QJsonArray{
            QJsonObject{{"sessionId", "a"}}, QJsonObject{{"sessionId", "b"}}, QJsonObject{{"sessionId", "c"}},
            QJsonObject{{"sessionId", "outside"}}, QJsonObject{{"sessionId", "child"}, {"origin", "subagent"}}}}});
        host.hold.remove("session/list");
    } else {
        QTRY_COMPARE_WITH_TIMEOUT(engine.rowCount(), 4, 1000);
        QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
        QTRY_VERIFY_WITH_TIMEOUT(!host.stream("workspace/follow").isEmpty(), 1000);
        host.item(host.stream("workspace/follow"), {{"type", "baseline"}, {"value", host.workspaceState}});
    }
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QCOMPARE(engine.rowCount(), 4);
    QVERIFY(!engine.sessionForId("absent"));
    QVERIFY(!engine.sessionForId("child"));
    QCOMPARE(engine.roleNames().value(ChatEngine::PinnedRole), QByteArray("pinned"));
    QCOMPARE(engine.roleNames().value(ChatEngine::PinRankRole), QByteArray("pinRank"));
    QCOMPARE(engine.roleNames().value(ChatEngine::PinnableRole), QByteArray("pinnable"));
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinnedRole).metaType().id(), int(QMetaType::Bool));
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinRankRole).metaType().id(), int(QMetaType::Int));
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinnableRole).metaType().id(), int(QMetaType::Bool));
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "c", ChatEngine::PinRankRole).toInt(), 1);
    QCOMPARE(sessionRole(engine, "a", ChatEngine::PinRankRole).toInt(), std::numeric_limits<int>::max());
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 1);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::ManualRankRole).toInt(), 0);
    QVERIFY(!sessionRole(engine, "b", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(!sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(sessionRole(engine, "outside", ChatEngine::PinnableRole).toBool());
    engine.selectSession("c");
    host.autoWorkspace = true;
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("c"));
    QCOMPARE(sessionRole(engine, "c", ChatEngine::PinRankRole).toInt(), 1);
    QCOMPARE(QJsonArray::fromVariantList(engine.workspaces().first().toMap().value("sessionIds").toList()), (QJsonArray{"a", "c"}));
    for (const auto &call : host.calls) QVERIFY(!call.value("method").toString().startsWith("workspace/"));
}

void EngineTest::sessionPinsDeduplicateUntilFeedConfirmation()
{
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b"})}},
        {"archivedSessionIds", QJsonArray{}}, {"pinnedSessionIds", QJsonArray{}}};
    host.hold.insert("workspace/pinSession");
    host.hold.insert("workspace/unpinSession");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    engine.selectSession("b");
    engine.setSessionPinned("a", false);
    engine.setSessionPinned("a", true);
    engine.setSessionPinned("a", true);
    engine.setSessionPinned("a", false);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/pinSession"), 1, 1000);
    QCOMPARE(host.lastArgs("workspace/pinSession"), (QJsonObject{{"request", QJsonObject{{"sessionId", "a"}}}}));
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnedRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QVERIFY(sessionRole(engine, "b", ChatEngine::PinnableRole).toBool());
    host.release("workspace/pinSession", QJsonObject{{"pinnedSessionIds", QJsonArray{"a"}}});
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnedRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    engine.setSessionPinned("a", true);
    host.item(host.stream("workspace/follow"), {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"a"}}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnedRole).toBool(), 1000);
    QVERIFY(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    engine.setSessionPinned("a", true);
    engine.setSessionPinned("a", false);
    engine.setSessionPinned("a", false);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/unpinSession"), 1, 1000);
    QCOMPARE(host.lastArgs("workspace/unpinSession"), (QJsonObject{{"request", QJsonObject{{"sessionId", "a"}}}}));
    host.item(host.stream("workspace/follow"), {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{}}});
    QTRY_VERIFY_WITH_TIMEOUT(!sessionRole(engine, "a", ChatEngine::PinnedRole).toBool(), 1000);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    engine.setSessionPinned("a", false);
    engine.setSessionPinned("a", true);
    host.release("workspace/unpinSession", QJsonObject{{"pinnedSessionIds", QJsonArray{"a"}}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    engine.setSessionPinned("a", false);
    QCOMPARE(host.count("workspace/pinSession"), 1);
    QCOMPARE(host.count("workspace/unpinSession"), 1);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
    QCOMPARE(sessionRole(engine, "a", ChatEngine::ManualRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::ManualRankRole).toInt(), 1);
    QVERIFY(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    QCOMPARE(failed.count(), 0);
}

void EngineTest::sessionPinsLiveDeltaPublishesGranularRoles()
{
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b", "c"})}},
        {"archivedSessionIds", QJsonArray{}}, {"pinnedSessionIds", QJsonArray{"b"}}};
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::PinnableRole).toBool(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QSignalSpy changed(&engine, &QAbstractItemModel::dataChanged);
    QSignalSpy reset(&engine, &QAbstractItemModel::modelReset);
    bool completeAtFirstNotification = false;
    connect(&engine, &QAbstractItemModel::dataChanged, &engine, [&] {
        if (!sessionRole(engine, "c", ChatEngine::PinnedRole).toBool()) return;
        completeAtFirstNotification = sessionRole(engine, "b", ChatEngine::PinRankRole).toInt() == 1
            && !sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool();
    }, Qt::DirectConnection);
    host.item(host.stream("workspace/follow"), {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"c", "b"}}});
    QTRY_COMPARE_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::PinRankRole).toInt(), 0, 1000);
    QVERIFY(completeAtFirstNotification);
    QCOMPARE(changed.count(), 2);
    for (const auto &notification : changed) {
        const auto first = notification.at(0).value<QModelIndex>();
        QCOMPARE(first, notification.at(1).value<QModelIndex>());
        const auto roles = notification.at(2).value<QList<int>>();
        const auto id = engine.data(first, ChatEngine::SessionIdRole).toString();
        QVERIFY(id == "b" || id == "c");
        QVERIFY(roles.contains(ChatEngine::PinRankRole));
        QVERIFY(!roles.contains(ChatEngine::ManualRankRole));
        QVERIFY(!roles.contains(ChatEngine::WorkspaceIdRole));
        QVERIFY(!roles.contains(ChatEngine::PinnableRole));
        QCOMPARE(roles.contains(ChatEngine::PinnedRole), id == "c");
        QCOMPARE(roles.contains(ChatEngine::OrderMovableRole), id == "c");
    }
    QCOMPARE(reset.count(), 0);
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 2);
    QCOMPARE(host.count("workspace/pinSession"), 0);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
    host.item(host.stream("workspace/follow"), {{"type", "replace"}, {"value", host.workspaceState}});
    QTRY_VERIFY_WITH_TIMEOUT(!sessionRole(engine, "c", ChatEngine::PinnedRole).toBool(), 1000);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinRankRole).toInt(), 0);
    QVERIFY(sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool());
}

void EngineTest::sessionPinsRejectUnavailable_data()
{
    QTest::addColumn<QString>("fault");
    for (const auto *fault : {"no-baseline", "missing-pins", "malformed-pins", "invalid-pin-id", "archived", "unknown",
                             "ambiguous-inventory", "inventory-pending", "offline"})
        QTest::newRow(fault) << QString::fromLatin1(fault);
}

void EngineTest::sessionPinsRejectUnavailable()
{
    QFETCH(QString, fault);
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", {"a", "b"})}},
        {"archivedSessionIds", fault == "archived" ? QJsonArray{"a"} : QJsonArray{}}, {"pinnedSessionIds", QJsonArray{}}};
    if (fault == "missing-pins") host.workspaceState.remove("pinnedSessionIds");
    if (fault == "malformed-pins") host.workspaceState.insert("pinnedSessionIds", QJsonObject{});
    if (fault == "invalid-pin-id") host.workspaceState.insert("pinnedSessionIds", QJsonArray{"b", 7});
    if (fault == "no-baseline") host.autoWorkspace = false;
    if (fault == "inventory-pending") host.hold.insert("session/list");
    if (fault == "ambiguous-inventory") host.handler = [](const QString &endpoint, const QJsonObject &) -> QJsonValue {
        if (endpoint == "session/list") return QJsonObject{{"items", QJsonArray{
            QJsonObject{{"sessionId", "a"}}, QJsonObject{{"sessionId", "a"}}, QJsonObject{{"sessionId", "b"}}}}};
        return {};
    };
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    if (fault == "inventory-pending") {
        QTRY_COMPARE_WITH_TIMEOUT(host.count("session/list"), 1, 1000);
        host.event({{"type", "emit"}, {"event", "api-session/added"}, {"args", QJsonArray{QJsonObject{{"sessionId", "a"}}}}});
        QTRY_VERIFY_WITH_TIMEOUT(engine.sessionForId("a"), 1000);
    } else QTRY_COMPARE_WITH_TIMEOUT(engine.rowCount(), 2, 1000);
    if (host.autoWorkspace) QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().size(), 1, 1000);
    if (fault == "offline") engine.loseSocket({}, false);
    const QString id = fault == "unknown" ? QStringLiteral("absent") : QStringLiteral("a");
    if (fault != "unknown") QVERIFY(!sessionRole(engine, id, ChatEngine::PinnableRole).toBool());
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    engine.setSessionPinned(id, true);
    QCOMPARE(failed.count(), 1);
    QCOMPARE(failed.first().at(0).toString(), id);
    if (fault == "missing-pins") {
        QVERIFY(sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
        engine.moveSessionBefore("wa", "b", "a", {"a", "b"}, engine.connectionEpoch(), "opaque:r1");
        QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/insertSessionBefore"), 1, 1000);
    }
    QTest::qWait(20);
    QCOMPARE(host.count("workspace/pinSession"), 0);
    QCOMPARE(host.count("workspace/unpinSession"), 0);
}

void EngineTest::sessionPinsRefreshRetiresPendingAndLateFrames()
{
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState.insert("pinnedSessionIds", QJsonArray{"b"});
    host.hold.insert("workspace/pinSession");
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    engine.setSessionPinned("a", true);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/pinSession"), 1, 1000);
    const auto oldStream = host.stream("workspace/follow");
    const auto epoch = engine.connectionEpoch();
    host.autoWorkspace = false;
    engine.refresh();
    QVERIFY(!sessionRole(engine, "b", ChatEngine::PinnedRole).toBool());
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinRankRole).toInt(), std::numeric_limits<int>::max());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::OrderMovableRole).toBool());
    QTRY_VERIFY_WITH_TIMEOUT(host.stream("workspace/follow") != oldStream, 1000);
    host.item(oldStream, {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"a"}}});
    host.item(host.stream("workspace/follow"), {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"a"}}});
    host.releaseError("workspace/pinSession", {{"code", "gateway/internal"}, {"message", "retired pin receipt"}});
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    engine.setSessionPinned("a", true);
    QCOMPARE(failed.count(), 1);
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnedRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    host.item(host.stream("workspace/follow"), {{"type", "baseline"}, {"value", host.workspaceState}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QCOMPARE(engine.connectionEpoch(), epoch);
    QVERIFY(sessionRole(engine, "b", ChatEngine::PinnedRole).toBool());
    QVERIFY(!engine.sessionForId("a")->error().contains("retired pin receipt"));
    host.item(oldStream, {{"type", "replace"}, {"value", QJsonObject{{"items", QJsonArray{}},
        {"archivedSessionIds", QJsonArray{}}, {"pinnedSessionIds", QJsonArray{"a"}}}}});
    host.item(host.stream("workspace/follow"), {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"a", "b"}}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnedRole).toBool(), 1000);
    QCOMPARE(engine.workspaces().size(), 2);
    QCOMPARE(host.count("workspace/pinSession"), 1);
    QCOMPARE(host.count("workspace/unpinSession"), 0);
    QCOMPARE(failed.count(), 1);
}

void EngineTest::sessionPinsNestedRefreshKeepsOneAuthoritativeFeed()
{
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState.insert("pinnedSessionIds", QJsonArray{"b"});
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    const auto oldStream = host.stream("workspace/follow");
    const auto firstNewOpen = host.opens.size();
    bool nested = false;
    connect(&engine, &QAbstractItemModel::dataChanged, &engine, [&] {
        if (nested || sessionRole(engine, "a", ChatEngine::PinnableRole).toBool()) return;
        nested = true;
        engine.refresh();
    }, Qt::DirectConnection);
    host.autoWorkspace = false;
    engine.refresh();
    QVERIFY(nested);
    QTRY_VERIFY_WITH_TIMEOUT(host.stream("workspace/follow") != oldStream, 1000);
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    const auto currentStream = host.stream("workspace/follow");
    host.item(currentStream, {{"type", "baseline"}, {"value", host.workspaceState}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QStringList retiredStreams{oldStream};
    int newWorkspaceStreams = 0;
    for (qsizetype i = firstNewOpen; i < host.opens.size(); ++i) {
        const auto &stream = host.opens.at(i);
        if (stream.endpoint != "workspace/follow") continue;
        ++newWorkspaceStreams;
        if (stream.id != currentStream) retiredStreams.append(stream.id);
    }
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    host.item(currentStream, {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"a", "b"}}});
    for (const auto &id : retiredStreams) {
        host.item(id, {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{"b"}}});
        for (const auto *type : {"end", "error"}) {
            const QJsonObject frame{{"type", type}, {"streamId", id},
                {"error", QJsonObject{{"code", "gateway/internal"}, {"message", "retired workspace feed"}}}};
            host.sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(frame).toJson(QJsonDocument::Compact)));
        }
    }
    auto workspace = host.workspaceState.value("items").toArray().first().toObject();
    workspace.insert("title", "current feed barrier");
    host.item(currentStream, {{"type", "upsert"}, {"workspace", workspace}});
    QTRY_COMPARE_WITH_TIMEOUT(engine.workspaces().first().toMap().value("title").toString(),
                             QStringLiteral("current feed barrier"), 1000);
    QVERIFY(sessionRole(engine, "a", ChatEngine::PinnedRole).toBool());
    QCOMPARE(sessionRole(engine, "a", ChatEngine::PinRankRole).toInt(), 0);
    QCOMPARE(sessionRole(engine, "b", ChatEngine::PinRankRole).toInt(), 1);
    QVERIFY(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    QCOMPARE(newWorkspaceStreams, 1);
    QCOMPARE(failed.count(), 0);
    QCOMPARE(host.count("workspace/pinSession"), 0);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
}

void EngineTest::sessionPinsEpochChangeRetiresPending_data()
{
    QTest::addColumn<bool>("switchHost");
    QTest::newRow("reconnect") << false;
    QTest::newRow("new-authority") << true;
}

void EngineTest::sessionPinsEpochChangeRetiresPending()
{
    QFETCH(bool, switchHost);
    HostPeer host, replacement;
    QVERIFY(host.start());
    QVERIFY(replacement.start());
    host.workspaceState.insert("pinnedSessionIds", QJsonArray{});
    replacement.workspaceState.insert("pinnedSessionIds", QJsonArray{"b"});
    host.hold.insert("workspace/pinSession");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    engine.setSessionPinned("a", true);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/pinSession"), 1, 1000);
    const auto epoch = engine.connectionEpoch();
    if (switchHost) transport.login(replacement.url());
    else { host.workspaceState = replacement.workspaceState; host.drop(); }
    QTRY_VERIFY_WITH_TIMEOUT(engine.connected() && engine.connectionEpoch() != epoch, 1500);
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QVERIFY(sessionRole(engine, "b", ChatEngine::PinnedRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnedRole).toBool());
    host.releaseError("workspace/pinSession", {{"code", "gateway/internal"}, {"message", "old authority receipt"}});
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QCOMPARE(host.count("workspace/pinSession"), 1);
    QCOMPARE(replacement.count("workspace/pinSession"), 0);
    QCOMPARE(failed.count(), 0);
    QVERIFY(!engine.sessionForId("a")->error().contains("old authority receipt"));
}

void EngineTest::sessionPinsFailureDoesNotRetry()
{
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState.insert("pinnedSessionIds", QJsonArray{});
    host.hold.insert("workspace/pinSession");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    engine.setSessionPinned("a", true);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/pinSession"), 1, 1000);
    engine.selectSession("b");
    host.releaseError("workspace/pinSession", {{"code", "gateway/internal"}, {"message", "pin refused"},
        {"details", QJsonObject{{"retryable", true}}}});
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(failed.first().at(0).toString(), QStringLiteral("a"));
    QVERIFY(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool());
    QVERIFY(!sessionRole(engine, "a", ChatEngine::PinnedRole).toBool());
    QVERIFY(engine.sessionForId("b")->error().isEmpty());
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QCOMPARE(host.count("workspace/pinSession"), 1);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
    QCOMPARE(failed.count(), 1);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
}

void EngineTest::sessionPinsSessionInventoryDeltas()
{
    HostPeer host;
    QVERIFY(host.start());
    host.workspaceState.insert("pinnedSessionIds", QJsonArray{"c"});
    host.hold.insert("workspace/unpinSession");
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::operationFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "a", ChatEngine::PinnableRole).toBool(), 1000);
    QVERIFY(!engine.sessionForId("c"));
    host.snapshots.insert("c", snapshot("c"));
    host.event({{"type", "emit"}, {"event", "api-session/added"}, {"args", QJsonArray{QJsonObject{{"sessionId", "c"}}}}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::PinnableRole).toBool(), 1000);
    QVERIFY(sessionRole(engine, "c", ChatEngine::PinnedRole).toBool());
    QCOMPARE(sessionRole(engine, "c", ChatEngine::PinRankRole).toInt(), 0);
    engine.setSessionPinned("c", false);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("workspace/unpinSession"), 1, 1000);
    host.event({{"type", "emit"}, {"event", "api-session/removed"}, {"args", QJsonArray{"c"}}});
    QTRY_VERIFY_WITH_TIMEOUT(!engine.sessionForId("c"), 1000);
    host.releaseError("workspace/unpinSession", {{"code", "gateway/internal"}, {"message", "removed session receipt"}});
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QCOMPARE(failed.count(), 0);
    QCOMPARE(host.count("workspace/unpinSession"), 1);
    QCOMPARE(host.count("workspace/pinSession"), 0);
}

void EngineTest::workspaceOrderRejectsPinnedSourceAndDestination_data()
{
    QTest::addColumn<QString>("pinned");
    QTest::newRow("source-pinned-during-drag") << QStringLiteral("c");
    QTest::newRow("destination-pinned-during-drag") << QStringLiteral("a");
}

void EngineTest::workspaceOrderRejectsPinnedSourceAndDestination()
{
    QFETCH(QString, pinned);
    HostPeer host;
    QVERIFY(host.start());
    host.snapshots.insert("c", snapshot("c"));
    const QJsonArray order{"a", "b", "c"};
    host.workspaceState = {{"items", QJsonArray{orderedWorkspace("wa", order)}},
        {"archivedSessionIds", QJsonArray{}}, {"pinnedSessionIds", QJsonArray{"b"}}};
    DshTransport transport;
    ChatEngine engine(&transport);
    QSignalSpy failed(&engine, &ChatEngine::sessionOrderFailed);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, "c", ChatEngine::OrderMovableRole).toBool(), 1000);
    QVERIFY(!sessionRole(engine, "b", ChatEngine::OrderMovableRole).toBool());
    const QStringList captured{"a", "b", "c"};
    const auto epoch = engine.connectionEpoch();
    host.item(host.stream("workspace/follow"), {{"type", "pinned"}, {"pinnedSessionIds", QJsonArray{pinned, "b"}}});
    QTRY_VERIFY_WITH_TIMEOUT(sessionRole(engine, pinned, ChatEngine::PinnedRole).toBool(), 1000);
    engine.moveSessionBefore("wa", "c", "a", captured, epoch, "opaque:r1");
    QCOMPARE(failed.count(), 1);
    QVERIFY(failed.first().at(1).toString().contains("workspace/order-unavailable"));
    QCOMPARE(sessionRole(engine, "c", ChatEngine::ManualRankRole).toInt(), 2);
    QCOMPARE(QJsonArray::fromVariantList(engine.workspaces().first().toMap().value("sessionIds").toList()), order);
    QTest::qWait(20);
    QCOMPARE(host.count("workspace/insertSessionBefore"), 0);
}

void EngineTest::cancelAcknowledgementSerializesSubmissions_data()
{
    QTest::addColumn<QString>("mode");
    QTest::addColumn<bool>("endBeforeAcknowledgement");
    QTest::newRow("queue-during-drain") << QStringLiteral("queue") << false;
    QTest::newRow("steer-during-drain") << QStringLiteral("steer") << false;
    QTest::newRow("turn-ended-before-ack") << QStringLiteral("queue") << true;
}

void EngineTest::cancelAcknowledgementSerializesSubmissions()
{
    QFETCH(QString, mode);
    QFETCH(bool, endBeforeAcknowledgement);
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "session/title", {{"title", "Cancellation"}}),
        logEvent(1, "turn/start", {{"turn", 1}}), logEvent(2, "user/message", userMessage("first", "First task"))});
    host.hold.insert("session/cancel");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy accepted(session, &ChatSession::sendAccepted), failed(session, &ChatSession::sendFailed);
    session->setMode(mode);
    session->cancel();
    QVERIFY(session->cancellationPending());
    QVERIFY(session->running());
    QVERIFY(!session->send("Next explicit task"));
    session->retryMessage("first");
    session->editMessage("first", "Replacement task");
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    QCOMPARE(host.lastArgs("session/cancel").value("request").toObject().value("sessionId").toString(), session->sessionId());
    QCOMPARE(host.count("session/prompt"), 0);
    QCOMPARE(host.count("session/fork"), 0);
    QVERIFY(!session->sending());
    QCOMPARE(accepted.count(), 0);
    QCOMPARE(failed.count(), 0);
    const auto ended = logEvent(3, "turn/end", {{"turn", 1},
        {"reason", QJsonObject{{"kind", "aborted"}, {"reason", QJsonObject{{"kind", "user"}}}}}});
    if (endBeforeAcknowledgement) {
        host.durable("a", ended);
        QTRY_VERIFY_WITH_TIMEOUT(!session->running(), 1000);
        QVERIFY(session->cancellationPending());
        QVERIFY(!session->send("Next explicit task"));
    }
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QCOMPARE(session->running(), !endBeforeAcknowledgement);
    QCOMPARE(host.count("session/prompt"), 0); // Acknowledgement never submits a retained draft.
    QVERIFY(session->send("Next explicit task"));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.count("session/prompt"), 1);
    const auto next = host.lastArgs("session/prompt").value("request").toObject();
    QCOMPARE(next.value("sessionId").toString(), session->sessionId());
    QCOMPARE(next.value("mode").toString(), mode);
    QCOMPARE(next.value("content").toArray(), QJsonArray({QJsonObject{{"type", "text"}, {"text", "Next explicit task"}}}));
    if (!endBeforeAcknowledgement) {
        QVERIFY(session->running()); // Admission may precede the native tool drain/turn end.
        host.durable("a", ended);
        QTRY_VERIFY_WITH_TIMEOUT(!session->running(), 1000);
    }
}

void EngineTest::cancelFailureAllowsRetry_data()
{
    QTest::addColumn<bool>("rpcError");
    QTest::newRow("not-accepted") << false;
    QTest::newRow("host-error") << true;
}

void EngineTest::cancelFailureAllowsRetry()
{
    QFETCH(bool, rpcError);
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "turn/start", {{"turn", 1}})});
    host.hold.insert("session/cancel");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    if (rpcError)
        host.releaseError("session/cancel", {{"code", "session/cancel-failed"}, {"message", "Cancellation refused by host"}});
    else host.release("session/cancel", QJsonObject{{"accepted", false}});
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QVERIFY(session->error().contains(rpcError ? "Cancellation refused by host" : "Host did not accept cancellation"));
    QVERIFY(session->running());
    QCOMPARE(host.count("session/prompt"), 0);
    session->cancel();
    QVERIFY(session->cancellationPending());
    QVERIFY(session->error().isEmpty());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 2, 1000);
    host.event({{"type", "emit"}, {"event", "api-session/error"}, {"args", QJsonArray{"a", "Native drain failed"}}});
    QTRY_COMPARE_WITH_TIMEOUT(session->error(), QStringLiteral("Native drain failed"), 1000);
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QCOMPARE(session->error(), QStringLiteral("Native drain failed"));
    QVERIFY(session->running());
    host.durable("a", logEvent(1, "turn/end", {{"turn", 1},
        {"reason", QJsonObject{{"kind", "aborted"}, {"reason", QJsonObject{{"kind", "user"}}}}}}));
    QTRY_VERIFY_WITH_TIMEOUT(!session->running(), 1000);
}

void EngineTest::cancelReplyCannotCrossConnectionEpoch_data()
{
    QTest::addColumn<bool>("rejectOld");
    QTest::newRow("old-acceptance") << false;
    QTest::newRow("old-error") << true;
}

void EngineTest::cancelReplyCannotCrossConnectionEpoch()
{
    QFETCH(bool, rejectOld);
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "turn/start", {{"turn", 1}})});
    host.hold.insert("session/cancel");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    const auto oldPending = host.held.take("session/cancel");
    QNetworkReply *oldReply = nullptr;
    for (auto *reply : std::as_const(transport.m_replies))
        if (reply->url().path() == QStringLiteral("/api/session/cancel")) oldReply = reply;
    QVERIFY(oldReply);
    QSignalSpy oldFinished(oldReply, &QNetworkReply::finished);
    const auto epoch = engine.connectionEpoch();
    host.autoReady = false;
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
    QVERIFY(!session->cancellationPending());
    QVERIFY(!session->send("Not connected"));
    host.autoReady = true;
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1500);
    QCOMPARE(engine.selectedSession(), session);
    QVERIFY(engine.connectionEpoch() != epoch);
    QCOMPARE(host.count("session/cancel"), 1);
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 2, 1000);
    const auto currentPending = host.held.take("session/cancel");
    host.held.insert("session/cancel", oldPending);
    if (rejectOld)
        host.releaseError("session/cancel", {{"code", "session/cancel-failed"}, {"message", "Stale cancellation error"}});
    else host.release("session/cancel");
    QTRY_COMPARE_WITH_TIMEOUT(oldFinished.count(), 1, 1000);
    QVERIFY(session->cancellationPending());
    QVERIFY(session->error().isEmpty());
    QVERIFY(session->running());
    QVERIFY(!session->send("Still awaiting this connection"));
    QCOMPARE(host.count("session/prompt"), 0);
    host.held.insert("session/cancel", currentPending);
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("Next connection task"));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.count("session/prompt"), 1);
}

void EngineTest::cancelPendingSurvivesFollowReplacement()
{
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "turn/start", {{"turn", 1}})});
    host.hold.insert("session/cancel");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    const auto follow = host.stream("session/follow", "a");
    const auto epoch = engine.connectionEpoch();
    host.autoSnapshot = false;
    host.sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
        {"type", "end"}, {"streamId", follow}}).toJson(QJsonDocument::Compact)));
    QTRY_VERIFY_WITH_TIMEOUT(!session->ready(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(!host.stream("session/follow", "a").isEmpty() && host.stream("session/follow", "a") != follow, 1000);
    QVERIFY(session->cancellationPending());
    host.autoSnapshot = true;
    host.follow("a", host.snapshots.value("a"));
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1000);
    QCOMPARE(engine.connectionEpoch(), epoch);
    QVERIFY(session->cancellationPending());
    QVERIFY(!session->send("Must await cancellation, not just a fresh snapshot"));
    session->cancel();
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QCOMPARE(host.count("session/cancel"), 1);
    QCOMPARE(host.count("session/prompt"), 0);
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("Explicit task after acknowledgement"));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
}

void EngineTest::cancelRetiresPendingSubmissionReply()
{
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "turn/start", {{"turn", 1}})});
    host.hold.insert("session/prompt");
    host.hold.insert("session/cancel");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy accepted(session, &ChatSession::sendAccepted), failed(session, &ChatSession::sendFailed);
    QVERIFY(session->send("Submitted before Stop"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
    const auto oldId = session->m_sendId;
    QNetworkReply *oldReply = nullptr;
    for (auto *reply : std::as_const(transport.m_replies))
        if (reply->url().path() == QStringLiteral("/api/session/prompt")) oldReply = reply;
    QVERIFY(oldReply);
    QSignalSpy oldFinished(oldReply, &QNetworkReply::finished);
    bool pendingAtFailure = false, reentrantSend = true;
    connect(session, &ChatSession::sendFailed, session, [session, &pendingAtFailure, &reentrantSend] {
        pendingAtFailure = session->cancellationPending();
        reentrantSend = session->send("Reentrant submission must stay local");
        session->cancel();
    });
    session->cancel();
    QVERIFY(pendingAtFailure);
    QVERIFY(!reentrantSend);
    QVERIFY(!session->sending());
    QCOMPARE(failed.count(), 1);
    QCOMPARE(failed.at(0).at(0).toString(), oldId);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    host.release("session/prompt");
    QTRY_COMPARE_WITH_TIMEOUT(oldFinished.count(), 1, 1000);
    QCOMPARE(accepted.count(), 0);
    QVERIFY(session->cancellationPending());
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QVERIFY(session->send("Explicit next submission"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 2, 1000);
    const auto nextId = session->m_sendId;
    QVERIFY(nextId != oldId);
    host.release("session/prompt");
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(accepted.at(0).at(0).toString(), nextId);
    QCOMPARE(failed.count(), 1);
}

void EngineTest::toolInterruptionBelongsToItsResult()
{
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "turn/start", {{"turn", 1}})});
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    auto *messages = session->messages();
    int seq = 0;
    const auto call = [&](const QString &id) {
        host.durable("a", logEvent(++seq, "tool/call", {{"turn", 1}, {"step", 1}, {"callId", id},
            {"name", "web_search"}, {"arguments", "{}"}}));
    };
    const auto result = [&](const QString &id, const QString &code, const QString &text) {
        const QJsonObject message{{"role", "tool"}, {"toolCallId", id}, {"isError", !code.isEmpty()},
            {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", text}}}}};
        QJsonObject data{{"turn", 1}, {"step", 1}, {"message", message}};
        if (!code.isEmpty()) data.insert("error", QJsonObject{{"code", code}});
        host.durable("a", logEvent(++seq, "tool/result", data));
    };
    const auto status = [messages](const QString &id) {
        const auto *row = messages->find("tool:" + id);
        return row ? row->status : QString();
    };
    call("finished");
    result("finished", {}, "WEB_ABORTED");
    call("provider");
    result("provider", "WEB_PROVIDER_ERROR", "HTTP 503: aborted");
    call("stopped");
    call("neighbor");
    QTRY_COMPARE(status("stopped"), QStringLiteral("running"));
    QTRY_COMPARE(status("neighbor"), QStringLiteral("running"));
    result("stopped", "WEB_ABORTED", "request ended");
    const int stoppedSeq = seq;
    QTRY_COMPARE(status("stopped"), QStringLiteral("interrupted"));
    QCOMPARE(status("neighbor"), QStringLiteral("running"));
    result("neighbor", "UNKNOWN_TOOL", "request ended");
    call("aborted");
    result("aborted", "ABORTED", "request ended");
    call("skipped");
    result("skipped", "ABORTED_BEFORE_DISPATCH", "request ended");
    host.durable("a", logEvent(++seq, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "aborted"}}}}));
    QTRY_VERIFY_WITH_TIMEOUT(!session->running(), 1000);
    const auto verify = [&] {
        QCOMPARE(messages->count(), 6);
        QCOMPARE(status("finished"), QStringLiteral("complete"));
        QCOMPARE(status("provider"), QStringLiteral("error"));
        QCOMPARE(status("neighbor"), QStringLiteral("error"));
        QCOMPARE(status("stopped"), QStringLiteral("interrupted"));
        QCOMPARE(status("aborted"), QStringLiteral("interrupted"));
        QCOMPARE(status("skipped"), QStringLiteral("interrupted"));
        const auto *row = messages->find("tool:stopped");
        QCOMPARE(row->seq, stoppedSeq);
        QCOMPARE(row->text, QStringLiteral("request ended"));
    };
    verify();
    const auto follow = host.stream("session/follow", "a");
    host.sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
        {"type", "end"}, {"streamId", follow}}).toJson(QJsonDocument::Compact)));
    QTRY_VERIFY_WITH_TIMEOUT(host.stream("session/follow", "a") != follow && session->ready(), 1000);
    verify();
    QCOMPARE(host.count("session/prompt"), 0);
    QCOMPARE(host.count("session/cancel"), 0);
}

void EngineTest::interruptedAttemptStaysSeparateFromNextTurn_data()
{
    QTest::addColumn<bool>("attemptEvent");
    QTest::newRow("interrupted-message") << false;
    QTest::newRow("retained-attempt") << true;
}

void EngineTest::interruptedAttemptStaysSeparateFromNextTurn()
{
    QFETCH(bool, attemptEvent);
    HostPeer host;
    const QJsonObject completedTool{{"id", "completed-result"}, {"role", "tool"}, {"toolCallId", "completed-call"},
        {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", "Earlier completed read"}}}}, {"isError", false}};
    host.snapshots["a"] = snapshot("a", {logEvent(0, "turn/start", {{"turn", 1}}),
        logEvent(1, "user/message", userMessage("first", "First task")),
        logEvent(2, "tool/call", {{"turn", 1}, {"step", 1}, {"callId", "completed-call"}, {"name", "browser_snapshot"}, {"arguments", "{}"}}),
        logEvent(3, "tool/result", {{"turn", 1}, {"step", 1}, {"message", completedTool}})});
    host.hold.insert("session/cancel");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    auto frame = [&host](const QJsonObject &value) {
        host.follow("a", {{"type", "assistant-stream"}, {"frame", value}});
    };
    frame({{"type", "start"}, {"attemptId", "old-attempt"}, {"revision", 1}, {"turn", 1}, {"step", 2}, {"startedAfterSeq", 3}});
    frame({{"type", "chunk"}, {"attemptId", "old-attempt"}, {"revision", 2}, {"index", 0},
        {"chunk", QJsonObject{{"type", "text-delta"}, {"index", 0}, {"text", "Interrupted first prefix"}}}});
    QTRY_COMPARE_WITH_TIMEOUT(session->messages()->get(2).value("text").toString(), QStringLiteral("Interrupted first prefix"), 1000);
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!session->cancellationPending(), 1000);
    QVERIFY(session->running());
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("Next read"));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    const auto nextRequest = host.lastArgs("session/prompt").value("request").toObject();
    auto nextMessage = userMessage("next-user", "Next read");
    nextMessage.insert("source", QJsonObject{{"kind", "user"}, {"rpcId", nextRequest.value("requestId")}});
    host.durable("a", logEvent(4, "agent/inbox/spliced", {{"target", "next-turn"}, {"start", 0}, {"removedCount", 0},
        {"inserted", QJsonArray{nextMessage}}}));
    QTRY_COMPARE_WITH_TIMEOUT(session->queuedMessages().size(), 1, 1000);
    const QString oldId = attemptEvent ? QStringLiteral("attempt:5") : QStringLiteral("old-prefix");
    const QString eventType = attemptEvent ? QStringLiteral("assistant/attempt") : QStringLiteral("assistant/message");
    QJsonObject interrupted{{"turn", 1}, {"step", 2}};
    if (attemptEvent)
        interrupted.insert("stream", QJsonArray{QJsonObject{{"type", "text-chunks"}, {"index", 0}, {"texts", QJsonArray{"Interrupted first prefix"}}}});
    else {
        interrupted.insert("interrupted", true);
        interrupted.insert("message", QJsonObject{{"id", oldId}, {"role", "assistant"},
            {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", "Interrupted first prefix"}}}}});
    }
    host.durable("a", logEvent(5, eventType, interrupted));
    frame({{"type", "end"}, {"attemptId", "old-attempt"}, {"revision", 3}, {"index", 1},
        {"outcome", QJsonObject{{"kind", "committed"}, {"seq", 5}, {"eventType", eventType}}}});
    host.durable("a", logEvent(6, "turn/end", {{"turn", 1},
        {"reason", QJsonObject{{"kind", "aborted"}, {"reason", QJsonObject{{"kind", "user"}}}}}}));
    QTRY_VERIFY_WITH_TIMEOUT(!session->running(), 1000);
    QCOMPARE(session->messages()->get(2).value("messageId").toString(), oldId);
    QCOMPARE(session->messages()->get(2).value("status").toString(), QStringLiteral("interrupted"));
    QVERIFY(!session->messages()->find("stream:old-attempt"));
    host.durable("a", logEvent(7, "turn/start", {{"turn", 2}}));
    host.durable("a", logEvent(8, "agent/inbox/spliced", {{"target", "next-turn"}, {"start", 0}, {"removedCount", 1}, {"inserted", QJsonArray{}}}));
    host.durable("a", logEvent(9, "user/message", nextMessage));
    frame({{"type", "start"}, {"attemptId", "next-attempt"}, {"revision", 4}, {"turn", 2}, {"step", 1}, {"startedAfterSeq", 9}});
    frame({{"type", "chunk"}, {"attemptId", "next-attempt"}, {"revision", 5}, {"index", 0},
        {"chunk", QJsonObject{{"type", "text-delta"}, {"index", 0}, {"text", "Own next answer"}}}});
    QTRY_COMPARE_WITH_TIMEOUT(session->messages()->get(4).value("text").toString(), QStringLiteral("Own next answer"), 1000);
    QCOMPARE(session->messages()->get(4).value("turnId").toString(), QStringLiteral("2"));
    const QJsonObject nextAnswer{{"id", "next-answer"}, {"role", "assistant"},
        {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", "Own next answer"}}}}};
    host.durable("a", logEvent(10, "assistant/message", {{"turn", 2}, {"step", 1}, {"message", nextAnswer}}));
    frame({{"type", "end"}, {"attemptId", "next-attempt"}, {"revision", 6}, {"index", 1},
        {"outcome", QJsonObject{{"kind", "committed"}, {"seq", 10}, {"eventType", "assistant/message"}}}});
    host.durable("a", logEvent(11, "turn/end", {{"turn", 2}, {"reason", QJsonObject{{"kind", "completed"}}}}));
    QTRY_VERIFY_WITH_TIMEOUT(!session->running(), 1000);
    QVERIFY(session->queuedMessages().isEmpty());
    const auto checkHistory = [session, &oldId] {
        QCOMPARE(session->messages()->count(), 5);
        const auto tool = session->messages()->get(1), prefix = session->messages()->get(2), next = session->messages()->get(4);
        QCOMPARE(tool.value("status").toString(), QStringLiteral("complete"));
        QCOMPARE(tool.value("text").toString(), QStringLiteral("Earlier completed read"));
        QCOMPARE(tool.value("turnId").toString(), QStringLiteral("1"));
        QCOMPARE(prefix.value("messageId").toString(), oldId);
        QCOMPARE(prefix.value("text").toString(), QStringLiteral("Interrupted first prefix"));
        QCOMPARE(prefix.value("status").toString(), QStringLiteral("interrupted"));
        QVERIFY(!prefix.value("streaming").toBool());
        QCOMPARE(prefix.value("turnId").toString(), QStringLiteral("1"));
        QCOMPARE(next.value("messageId").toString(), QStringLiteral("next-answer"));
        QCOMPARE(next.value("text").toString(), QStringLiteral("Own next answer"));
        QCOMPARE(next.value("status").toString(), QStringLiteral("complete"));
        QCOMPARE(next.value("turnId").toString(), QStringLiteral("2"));
        QVERIFY(!next.value("streaming").toBool());
    };
    checkHistory();
    // The same native history must retain both the interrupted prefix and the completed tool on replay.
    host.snapshots["a"].insert("assistantStream", QJsonObject{{"revision", 6}});
    const auto follow = host.stream("session/follow", "a");
    host.sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
        {"type", "end"}, {"streamId", follow}}).toJson(QJsonDocument::Compact)));
    QTRY_VERIFY_WITH_TIMEOUT(host.stream("session/follow", "a") != follow && session->ready(), 1000);
    checkHistory();
    QCOMPARE(host.count("session/cancel"), 1);
    QCOMPARE(host.count("session/prompt"), 1);
}

void EngineTest::cancelDuringForkSelectionBlocksSubmission_data()
{
    QTest::addColumn<bool>("delaySnapshot");
    QTest::newRow("ready-child") << false;
    QTest::newRow("before-child-snapshot") << true;
}

void EngineTest::cancelDuringForkSelectionBlocksSubmission()
{
    QFETCH(bool, delaySnapshot);
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "session/title", {{"title", "Original"}}),
        logEvent(1, "turn/start", {{"turn", 1}}), logEvent(2, "user/message", userMessage("original", "Original prompt")),
        logEvent(3, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}})});
    host.hold.insert("session/cancel");
    host.hold.insert("session/projections");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *source = engine.selectedSession();
    ChatSession *child = nullptr;
    bool cancelledBeforeSendId = false;
    connect(&engine, &ChatEngine::selectedSessionChanged, &engine, [&] {
        auto *selected = engine.selectedSession();
        if (!selected || selected->sessionId() != QStringLiteral("fork-1")) return;
        child = selected;
        cancelledBeforeSendId = !child->sending();
        host.autoSnapshot = !delaySnapshot;
        child->cancel();
    });
    source->editMessage("original", "Replacement that must not be submitted");
    QTRY_VERIFY_WITH_TIMEOUT(child, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/projections"), 1, 1000);
    QVERIFY(cancelledBeforeSendId);
    QCOMPARE(host.lastArgs("session/cancel").value("request").toObject().value("sessionId").toString(), child->sessionId());
    QVERIFY(child->cancellationPending());
    QVERIFY(child->sending());
    if (delaySnapshot) QVERIFY(!child->ready());
    else QTRY_VERIFY_WITH_TIMEOUT(child->ready(), 1000);
    QSignalSpy failed(child, &ChatSession::sendFailed), accepted(child, &ChatSession::sendAccepted);
    host.release("session/projections", host.snapshots.value("fork-1").value("projections"));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QVERIFY(failed.at(0).at(1).toString().contains("not submitted"));
    QVERIFY(!child->sending());
    QVERIFY(child->cancellationPending());
    QCOMPARE(host.count("session/prompt"), 0);
    QCOMPARE(accepted.count(), 0);
    if (delaySnapshot) {
        QTRY_VERIFY_WITH_TIMEOUT(!host.stream("session/follow", "fork-1").isEmpty(), 1000);
        host.autoSnapshot = true;
        host.follow("fork-1", host.snapshots.value("fork-1"));
        QTRY_VERIFY_WITH_TIMEOUT(child->ready(), 1000);
    }
    host.release("session/cancel");
    QTRY_VERIFY_WITH_TIMEOUT(!child->cancellationPending(), 1000);
    QCOMPARE(host.count("session/prompt"), 0);
    QCOMPARE(accepted.count(), 0);
    QVERIFY(child->send("Explicit next task in child"));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.count("session/prompt"), 1);
    const auto prompt = host.lastArgs("session/prompt").value("request").toObject();
    QCOMPARE(prompt.value("sessionId").toString(), child->sessionId());
    QCOMPARE(prompt.value("content").toArray(), QJsonArray({QJsonObject{{"type", "text"}, {"text", "Explicit next task in child"}}}));
    QCOMPARE(source->messages()->get(0).value("text").toString(), QStringLiteral("Original prompt"));
}

void EngineTest::questionValidationExternalResolutionAndContinuation()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    host.event(question("q1", "a", true));
    QTRY_VERIFY_WITH_TIMEOUT(!card(session, "q1").isEmpty(), 1000);
    QTRY_VERIFY_WITH_TIMEOUT(card(session, "q1").value("remainingMs").toLongLong() > 0, 1000);
    QVERIFY(!session->answerQuestion("q1", answer("Not offered")));
    QCOMPARE(host.count("$events/result"), 0);
    host.event(question("q1", "a", true));
    host.event({{"type", "cancel"}, {"eventId", "q1"}});
    QTRY_COMPARE_WITH_TIMEOUT(card(session, "q1").value("state").toString(), QStringLiteral("resolved"), 1000);
    QVERIFY(!session->answerQuestion("q1", answer()));
    host.event(question("q2", "a"));
    QTRY_VERIFY_WITH_TIMEOUT(!card(session, "q2").isEmpty(), 1000);
    QVERIFY(session->answerQuestion("q2", answer()));
    QVERIFY(!session->answerQuestion("q2", answer()));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("$events/result"), 1, 1000);
    QCOMPARE(host.lastArgs("$events/result").value("eventId").toString(), QStringLiteral("q2"));
    QCOMPARE(host.lastArgs("$events/result").value("outcome").toObject().value("value").toObject().value("answers").toArray(), QJsonArray::fromVariantList(answer()));
    const QJsonObject continued{{"active", QJsonArray{QJsonObject{{"callId", "continued-call"}, {"state", "continued"}, {"questions", questions()}}}}, {"settled", QJsonArray{}}};
    host.item(host.stream("session/control"), {{"type", "projection"}, {"sessionId", "a"}, {"seq", 20}, {"key", "userQuestions"}, {"value", continued}});
    QTRY_VERIFY_WITH_TIMEOUT(card(session, "continued:continued-call").value("continued").toBool(), 1000);
    QVERIFY(session->answerQuestion("continued:continued-call", answer("Beta")));
    QVERIFY(!session->answerQuestion("continued:continued-call", answer("Beta")));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("userQuestions/answer"), 1, 1000);
    QCOMPARE(host.count("$events/result"), 1);
    QCOMPARE(host.lastArgs("userQuestions/answer").value("agentId").toString(), QStringLiteral("a"));
    QCOMPARE(host.lastArgs("userQuestions/answer").value("callId").toString(), QStringLiteral("continued-call"));
}

void EngineTest::uploadReceiptAdmissionAndFailure()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy accepted(session, &ChatSession::sendAccepted), failed(session, &ChatSession::sendFailed);
    const QByteArray bytes("exact\0file\xff", 11);
    const QVariantList attachments{authorizedFile(session, {{"name", "payload.bin"}, {"mime", "application/octet-stream"}, {"data", bytes}})};
    QVERIFY(session->send("Use the file", attachments));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1500);
    QCOMPARE(host.uploads, QList<QByteArray>{bytes});
    const auto prompt = host.lastArgs("session/prompt").value("request").toObject();
    QCOMPARE(prompt.value("sessionId").toString(), QStringLiteral("a"));
    QVERIFY(!prompt.value("requestId").toString().isEmpty());
    QCOMPARE(prompt.value("content").toArray(), QJsonArray({QJsonObject{{"type", "text"}, {"text", "Use the file"}}, QJsonObject{{"type", "file"}, {"receiptId", "receipt-1"}}}));
    host.rejectUpload = true;
    QVERIFY(session->send("Must not admit", attachments));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(host.count("session/prompt"), 1);
    QVERIFY(!session->sending());
    session->cancel();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/cancel"), 1, 1000);
    QCOMPARE(host.lastArgs("session/cancel").value("request").toObject().value("sessionId").toString(), QStringLiteral("a"));
}

void EngineTest::selectedFilesProjectWithoutUploading()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const QByteArray body = QStringLiteral("\ufeff  原文\tα\U0001f642\r\nsecond  \n\n").toUtf8();
    const QByteArray binary = QByteArray::fromHex("00ff8001") + "PRIVATE_BINARY_CONTENT";
    const QByteArray invalid = QByteArray::fromHex("c328") + "PRIVATE_INVALID_TEXT";
    const QByteArray oversize = QByteArray("PRIVATE_OVERSIZE_CONTENT") + QByteArray(524289 - 24, 'z');
    const QVariantList items{
        QVariantMap{{"name", "chosen.txt"}, {"mime", "text/plain"}, {"data", body}},
        QVariantMap{{"name", "/private/payload.bin"}, {"mime", "application/octet-stream"}, {"data", binary}, {"uploadOriginal", true}},
        QVariantMap{{"name", "C:\\private\\invalid.txt"}, {"mime", "text/plain"}, {"data", invalid}},
        QVariantMap{{"name", "oversize.txt"}, {"mime", "text/plain"}, {"data", oversize}}};
    QTemporaryFile unselected; QVERIFY(unselected.open());
    QCOMPARE(unselected.write("DO_NOT_READ_MANUAL_PATH"), 23); unselected.close();
    const QString manual = QStringLiteral("  [文件] %1\r\n").arg(unselected.fileName());
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send(manual, items));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QVERIFY(host.uploads.isEmpty());
    QCOMPARE(host.count("session/prompt"), 1);
    const auto prompt = host.lastArgs("session/prompt").value("request").toObject();
    QCOMPARE(prompt.value("sessionId").toString(), session->sessionId());
    const auto content = prompt.value("content").toArray();
    QCOMPARE(content.size(), 5);
    QCOMPARE(content.at(0).toObject().value("text").toString(), manual);
    const auto prefix = QStringLiteral("【附件】chosen.txt\n");
    const auto projected = content.at(1).toObject().value("text").toString();
    QVERIFY(projected.startsWith(prefix)); QCOMPARE(projected.mid(prefix.size()).toUtf8(), body);
    for (int index = 1; index < items.size(); ++index) {
        const auto block = content.at(index + 1).toObject();
        const auto data = items.at(index).toMap().value("data").toByteArray();
        const auto digest = QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
        QCOMPARE(block.value("type").toString(), QStringLiteral("text"));
        const auto reference = block.value("text").toString();
        QVERIFY(reference.contains("Local desktop reference: sha256:" + digest));
        QVERIFY(reference.contains(QStringLiteral("Size: %1 bytes").arg(data.size())));
        QVERIFY(reference.contains(QStringLiteral("Reference only")));
        QVERIFY(!reference.contains(QStringLiteral("private")) && !reference.contains(QStringLiteral("portal:")));
        QVERIFY(!reference.contains(QStringLiteral("PRIVATE_")) && !reference.contains(QString::fromLatin1(data.toBase64())));
    }
}

void EngineTest::onlyExplicitItemUploads()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const QByteArray first("DO_NOT_UPLOAD_FIRST");
    const QByteArray second("explicit small text original\r\n");
    const QVariantList items{
        QVariantMap{{"name", "first.bin"}, {"mime", "application/octet-stream"}, {"data", first}},
        authorizedFile(session, {{"name", "second.txt"}, {"mime", "text/plain"}, {"data", second}})};
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(host.uploads.isEmpty()); QCOMPARE(host.count("session/prompt"), 0);
    QVERIFY(session->send("Only second is authorized", items));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.uploads, QList<QByteArray>{second});
    QCOMPARE(host.uploadSessions, QStringList{session->sessionId()});
    const auto content = host.lastArgs("session/prompt").value("request").toObject().value("content").toArray();
    QCOMPARE(content.size(), 3);
    QVERIFY(content.at(1).toObject().value("text").toString().contains("Reference only"));
    QVERIFY(!content.at(1).toObject().value("text").toString().contains(QString::fromUtf8(first)));
    QCOMPARE(content.at(2).toObject(), QJsonObject({{"type", "file"}, {"receiptId", "receipt-1"}}));
}

void EngineTest::selectedFileBatchRejectsLocally_data()
{
    QTest::addColumn<QString>("fault");
    for (const QString &fault : {"missing", "changed-bytes", "changed-size", "wrong-session", "stale-scope", "corrupt-grant", "changed-reference", "workspace"})
        QTest::newRow(qPrintable(fault)) << fault;
}

void EngineTest::selectedFileBatchRejectsLocally()
{
    QFETCH(QString, fault);
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const auto first = authorizedFile(session, {{"name", "first.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("first")}});
    QTemporaryFile original; QVERIFY(original.open()); QCOMPARE(original.write("second"), 6); original.close();
    QVariantMap second{{"name", "second.bin"}, {"mime", "application/octet-stream"}, {"url", QUrl::fromLocalFile(original.fileName())}};
    const auto description = SelectedFilePolicy().describe(second);
    second.insert("sha256", description.value("sha256"));
    second.insert("size", description.value("size"));
    if (fault != "changed-reference") second = authorizedFile(session, second);
    if (fault == "missing") QVERIFY(original.remove());
    else if (fault == "changed-bytes" || fault == "changed-size" || fault == "changed-reference") {
        QFile changed(original.fileName()); QVERIFY(changed.open(QIODevice::WriteOnly | QIODevice::Truncate));
        const QByteArray replacement = fault == "changed-size" ? QByteArray("longer!") : QByteArray("change");
        QCOMPARE(changed.write(replacement), replacement.size()); changed.close();
    } else if (fault == "corrupt-grant") second.insert("originalGrant", true);
    else if (fault == "workspace") session->m_workspace = QStringLiteral("different-workspace");
    else {
        auto grant = second.value("originalGrant").toMap();
        grant.insert(fault == "wrong-session" ? "sessionId" : "scope", "other");
        second.insert("originalGrant", grant);
    }
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(!session->send("The whole draft must stay", {first, second}));
    QVERIFY(!session->error().isEmpty()); QVERIFY(!session->sending());
    QVERIFY(host.uploads.isEmpty()); QCOMPARE(host.count("session/prompt"), 0); QCOMPARE(accepted.count(), 0);
}

void EngineTest::selectedFileUploadUsesBatchSnapshot()
{
    HostPeer host;
    host.holdUploads = true;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const QByteArray secondBytes = QByteArray(524289, 'z') + QByteArray::fromHex("00ff");
    QTemporaryFile second; QVERIFY(second.open()); QCOMPARE(second.write(secondBytes), secondBytes.size()); second.close();
    const auto first = authorizedFile(session, {{"name", "first.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("held-first")}});
    const auto next = authorizedFile(session, {{"name", "second.bin"}, {"mime", "application/octet-stream"}, {"url", QUrl::fromLocalFile(second.fileName())}});
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("Authorized batch snapshot", {first, next}));
    QTRY_COMPARE_WITH_TIMEOUT(host.uploads.size(), 1, 1000);
    QCOMPARE(host.count("session/prompt"), 0); QCOMPARE(accepted.count(), 0);
    QFile replacement(second.fileName()); QVERIFY(replacement.open(QIODevice::WriteOnly | QIODevice::Truncate));
    QCOMPARE(replacement.write("replacement-not-authorized"), 26); replacement.close();
    host.releaseUploads();
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.uploads, QList<QByteArray>({QByteArray("held-first"), secondBytes}));
    QCOMPARE(host.uploadSessions, QStringList({QStringLiteral("a"), QStringLiteral("a")}));
    QCOMPARE(host.count("session/prompt"), 1);
    const auto content = host.lastArgs("session/prompt").value("request").toObject().value("content").toArray();
    QCOMPARE(content.size(), 3);
    QCOMPARE(content.at(1).toObject().value("type").toString(), QStringLiteral("file"));
    QCOMPARE(content.at(2).toObject().value("type").toString(), QStringLiteral("file"));
    QVERIFY(!session->send("Old consent cannot authorize the replacement", {first, next}));
    QCOMPARE(host.uploads.size(), 2); QCOMPARE(host.count("session/prompt"), 1);
}

void EngineTest::selectedFileReceiptPreventsPrompt_data()
{
    QTest::addColumn<QString>("fault");
    for (const QString &fault : {"digest", "length", "missing-file", "session"}) QTest::newRow(qPrintable(fault)) << fault;
}

void EngineTest::selectedFileReceiptPreventsPrompt()
{
    QFETCH(QString, fault);
    HostPeer host;
    host.receiptFault = fault;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const auto first = authorizedFile(session, {{"name", "first.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("first")}});
    const auto second = authorizedFile(session, {{"name", "second.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("second")}});
    QSignalSpy accepted(session, &ChatSession::sendAccepted), failed(session, &ChatSession::sendFailed);
    QVERIFY(session->send("Keep entire draft on receipt mismatch", {first, second}));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(accepted.count(), 0); QCOMPARE(host.count("session/prompt"), 0);
    QCOMPARE(host.uploads, QList<QByteArray>{QByteArray("first")}); // Never upload the second after a refusal.
    QVERIFY(!session->sending()); QVERIFY(session->error().contains(QStringLiteral("收据")));
}

void EngineTest::selectedFileGrantExpiresOnReconnect()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const auto item = authorizedFile(session, {{"name", "file.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("original")}});
    const auto scope = session->fileGrantScope();
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(host.connections >= 2 && session->ready(), 3000);
    QVERIFY(scope != session->fileGrantScope());
    QVERIFY(!session->send("Stale consent must not transfer", {item}));
    QVERIFY(host.uploads.isEmpty()); QCOMPARE(host.count("session/prompt"), 0);
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("New explicit authorization", {authorizedFile(session, item)}));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.uploads, QList<QByteArray>{QByteArray("original")});
    QCOMPARE(host.count("session/prompt"), 1);
}

void EngineTest::selectedFileLegacyStopsOnModelSwitch()
{
    HostPeer host;
    host.holdUploads = true;
    host.uploadRouteAbsent = true;
    host.snapshots["a"] = modelSnapshot("a", "provider", "before");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const auto item = authorizedFile(session, {{"name", "file.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("held")}});
    QSignalSpy failed(session, &ChatSession::sendFailed), accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send("No delayed transfer to an abandoned target", {item}));
    QTRY_COMPARE_WITH_TIMEOUT(host.uploads.size(), 1, 1000);
    QNetworkReply *uploadReply = nullptr;
    for (auto *reply : std::as_const(transport.m_replies))
        if (reply->url().path() == QStringLiteral("/api/session/uploadFileBinary")) uploadReply = reply;
    QVERIFY(uploadReply);
    QSignalSpy finished(uploadReply, &QNetworkReply::finished);
    session->applyProjection(QStringLiteral("modelSelection"), QJsonObject{
        {"next", QJsonObject{{"provider", "provider"}, {"model", "after"}}}}, 1);
    QCOMPARE(failed.count(), 1);
    host.releaseUploads();
    QTRY_COMPARE_WITH_TIMEOUT(finished.count(), 1, 1000);
    QCOMPARE(host.count("fileUploads/upload"), 0);
    QCOMPARE(host.count("session/prompt"), 0);
    QCOMPARE(accepted.count(), 0);
    QCOMPARE(host.uploads.size(), 1);
}

void EngineTest::historyGapRepairAndLatePages()
{
    HostPeer host;
    host.snapshots["a"] = snapshot("a", QJsonArray{logEvent(0, "session/title", {{"title", "History"}})});
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    const auto e1 = logEvent(1, "user/message", userMessage("u1", "Missing one"));
    const auto e2 = logEvent(2, "user/message", userMessage("u2", "Missing two"));
    const auto e3 = logEvent(3, "user/message", userMessage("u3", "Tail three"));
    host.snapshots["a"] = snapshot("a", QJsonArray{e3}, true);
    host.handler = [e1, e2](const QString &endpoint, const QJsonObject &) -> QJsonValue {
        if (endpoint != "session/page") return {};
        return QJsonObject{{"records", QJsonArray{QJsonObject{{"event", e1}}, QJsonObject{{"event", e2}}}}, {"hasMore", true}};
    };
    host.follow("a", {{"type", "event"}, {"event", e3}});
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/page"), 1, 1000);
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1000);
    QCOMPARE(session->messages()->count(), 3);
    QCOMPARE(session->messages()->get(0).value("text").toString(), QStringLiteral("Missing one"));
    QCOMPARE(session->messages()->get(2).value("text").toString(), QStringLiteral("Tail three"));
    // A revision gap is independent of the durable cursor and reopens follow.
    host.snapshots["a"] = snapshot("a", QJsonArray{e1, e2, e3}, true);
    const auto before = host.opens.size();
    host.follow("a", {{"type", "assistant-stream"}, {"frame", QJsonObject{{"type", "start"}, {"attemptId", "a:x"}, {"revision", 5}, {"turn", 1}, {"step", 1}}}});
    QTRY_VERIFY_WITH_TIMEOUT(host.opens.size() > before && session->ready(), 1000);
    // Retired page completion cannot enter the next follow epoch.
    host.snapshots["b"] = snapshot("b", QJsonArray{logEvent(3, "user/message", userMessage("tail-b", "Other tail"))}, true);
    engine.selectSession("b");
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    auto *paged = engine.selectedSession();
    QVERIFY(paged->hasMoreHistory());
    host.hold.insert("session/page");
    paged->loadOlder();
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/page"), 2, 1000);
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(paged->ready(), 1000);
    const auto count = paged->messages()->count();
    host.release("session/page", QJsonObject{{"records", QJsonArray{QJsonObject{{"event", logEvent(2, "user/message", userMessage("stale", "Must not appear"))}}}}, {"hasMore", false}});
    QTest::qWait(10);
    QCOMPARE(paged->messages()->count(), count);
    QVERIFY(!paged->messages()->find("stale"));
}

void EngineTest::lateNavigationDoesNotReplaceUserSelection_data()
{
    QTest::addColumn<bool>("fork");
    QTest::newRow("create") << false;
    QTest::newRow("fork") << true;
}

void EngineTest::lateNavigationDoesNotReplaceUserSelection()
{
    QFETCH(bool, fork);
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {});
    host.snapshots["b"] = snapshot("b", {});
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.sessionForId("a") && engine.sessionForId("b"), 2000);
    engine.selectSession("a");
    const QString endpoint = fork ? "session/fork" : "session/create";
    host.hold.insert(endpoint);
    if (fork) engine.forkSession("a"); else engine.createSession();
    QTRY_COMPARE_WITH_TIMEOUT(host.count(endpoint), 1, 2000);
    engine.selectSession("b");
    QSignalSpy changes(&engine, &ChatEngine::selectedSessionChanged);
    host.snapshots["late-child"] = snapshot("late-child", {});
    host.release(endpoint, QJsonObject{{"sessionId", "late-child"}});
    QTRY_VERIFY_WITH_TIMEOUT(engine.sessionForId("late-child"), 2000);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    QCOMPARE(changes.size(), 0);
}

void EngineTest::controlsAndHistoricalBranch()
{
    HostPeer host;
    host.snapshots["a"] = snapshot("a", QJsonArray{
        logEvent(0, "session/title", {{"title", "Original"}}), logEvent(1, "turn/start", {{"turn", 1}}),
        logEvent(2, "user/message", userMessage("original", "Old prompt")),
        logEvent(3, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}})});
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *source = engine.selectedSession();
    engine.renameSession("a", "Renamed");
    QTRY_COMPARE_WITH_TIMEOUT(source->title(), QStringLiteral("Renamed"), 1000);
    source->setMode("steer");
    QVERIFY(source->send("Steer", {}));
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
    QCOMPARE(host.lastArgs("session/prompt").value("request").toObject().value("mode").toString(), QStringLiteral("steer"));
    QTRY_VERIFY_WITH_TIMEOUT(!source->sending(), 1000);
    source->editMessage("original", "Edited prompt");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/fork"), 1, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 2, 1000);
    QCOMPARE(host.lastArgs("session/fork").value("request").toObject().value("atSeq").toInt(), 0);
    QCOMPARE(host.lastArgs("session/prompt").value("request").toObject().value("sessionId").toString(), QStringLiteral("fork-1"));
    QCOMPARE(source->messages()->get(0).value("text").toString(), QStringLiteral("Old prompt"));
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("fork-1"));
    QVERIFY(!engine.deleteSessions({"a"}, engine.connectionEpoch()));
    QVERIFY(host.deletePosts.isEmpty());
    QVERIFY(engine.m_sessions.contains("a"));
    host.deletionSupported = true;
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(engine.deletionSupported(), 1000);
    QVERIFY(!engine.deleteSessions({"a"}, engine.connectionEpoch() - 1));
    QVERIFY(!engine.deleteSessions({"a", "missing"}, engine.connectionEpoch()));
    QVERIFY(host.deletePosts.isEmpty());
    QVERIFY(engine.deleteSessions({"a"}, engine.connectionEpoch()));
    QTRY_VERIFY_WITH_TIMEOUT(!engine.m_sessions.contains("a"), 1000);
    QCOMPARE(host.deletePosts, QStringList{"a"});
    engine.createSession("wa", {});
    QTRY_COMPARE_WITH_TIMEOUT(engine.selectedSessionId(), QStringLiteral("new-1"), 1000);
    QCOMPARE(host.lastArgs("session/create").value("request").toObject().value("workspaceId").toString(), QStringLiteral("wa"));
}

void EngineTest::deletionPreservesUnconfirmedSessions()
{
    HostPeer host;
    host.deletionSupported = true;
    host.rejectedId = "a";
    host.mismatchedId = "b";
    host.snapshots["untouched"] = snapshot("untouched");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY(engine.deletionSupported() && engine.hasVerifiedSession("untouched"));
    const auto epoch = engine.connectionEpoch();
    host.deletionSupported = false;
    QVERIFY(engine.deleteSessions({"a", "b"}, epoch));
    QTRY_VERIFY(!engine.deletionPending());
    QVERIFY(host.deletePosts.isEmpty());
    QVERIFY(!engine.deletionSupported());
    QCOMPARE(engine.deletionResults().at(0).toMap().value("state").toString(), QStringLiteral("not-submitted"));
    QCOMPARE(engine.deletionResults().at(1).toMap().value("state").toString(), QStringLiteral("not-submitted"));
    host.deletionSupported = true;
    engine.refresh();
    QTRY_VERIFY(engine.deletionSupported());
    QVERIFY(engine.deleteSessions({"a", "b"}, epoch));
    QVERIFY(!engine.deleteSessions({"a", "b"}, epoch));
    QTRY_VERIFY(!engine.deletionPending());
    QCOMPARE(host.deletePosts.size(), 2);
    QCOMPARE(host.deletePosts.count("a"), 1);
    QCOMPARE(host.deletePosts.count("b"), 1);
    const auto refused = engine.deletionResults().at(0).toMap();
    const auto unconfirmed = engine.deletionResults().at(1).toMap();
    QCOMPARE(refused.value("sessionId").toString(), QStringLiteral("a"));
    QCOMPARE(refused.value("state").toString(), QStringLiteral("refused"));
    QCOMPARE(refused.value("code").toString(), QStringLiteral("writer-held"));
    QCOMPARE(unconfirmed.value("sessionId").toString(), QStringLiteral("b"));
    QCOMPARE(unconfirmed.value("state").toString(), QStringLiteral("unconfirmed"));
    QVERIFY(engine.sessionForId("a") && engine.sessionForId("b") && engine.sessionForId("untouched"));
    transport.logout();
    QVERIFY(!engine.deletionSupported());
    QVERIFY(engine.deletionResults().isEmpty());
}

void EngineTest::deletionBatchReceiptsStayBoundToSelectedIds_data()
{
    QTest::addColumn<QByteArray>("contentType");
    QTest::newRow("json") << QByteArray("application/json");
    QTest::newRow("mixed-case-json-with-charset") << QByteArray("Application/JSON; charset=utf-8");
}

void EngineTest::deletionBatchReceiptsStayBoundToSelectedIds()
{
    QFETCH(QByteArray, contentType);
    HostPeer host;
    host.deletionSupported = true;
    host.rejectedId = "b";
    host.rejectionCode = "session-active";
    host.deletionRefusalContentType = contentType;
    host.holdDeleteIds.insert("a");
    host.snapshots["guard"] = snapshot("guard");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.deletionSupported() && engine.hasVerifiedSession("guard"), 1000);
    engine.selectSession("guard");
    auto *guard = engine.sessionForId("guard");
    auto *active = engine.sessionForId("b");
    QVERIFY(engine.deleteSessions({"b", "a"}, engine.connectionEpoch()));
    QTRY_COMPARE_WITH_TIMEOUT(host.deletePosts.size(), 2, 1000);
    QTRY_COMPARE_WITH_TIMEOUT(engine.deletionResults().at(0).toMap().value("state").toString(), QStringLiteral("refused"), 1000);
    QCOMPARE(engine.deletionResults().at(0).toMap().value("sessionId").toString(), QStringLiteral("b"));
    QCOMPARE(engine.deletionResults().at(0).toMap().value("code").toString(), QStringLiteral("session-active"));
    QCOMPARE(engine.deletionResults().at(1).toMap().value("sessionId").toString(), QStringLiteral("a"));
    QCOMPARE(engine.deletionResults().at(1).toMap().value("state").toString(), QStringLiteral("pending"));
    QVERIFY(engine.sessionForId("a"));
    QVERIFY(engine.deletionPending());
    host.snapshots.remove("a");
    host.http(host.heldDeletes.take("a"), 200, R"({"deleted":true,"sessionId":"a"})");
    QTRY_VERIFY_WITH_TIMEOUT(!engine.deletionPending(), 1000);
    QCOMPARE(engine.deletionResults().at(1).toMap().value("state").toString(), QStringLiteral("deleted"));
    QVERIFY(!engine.sessionForId("a"));
    QCOMPARE(engine.sessionForId("b"), active);
    QCOMPARE(engine.sessionForId("guard"), guard);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("guard"));
    const auto reads = host.count("session/list");
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(host.count("session/list") > reads && engine.deletionSupported(), 1000);
    QCOMPARE(engine.deletionResults().at(0).toMap().value("state").toString(), QStringLiteral("refused"));
    QCOMPARE(engine.deletionResults().at(1).toMap().value("state").toString(), QStringLiteral("deleted"));
    QCOMPARE(host.deletePosts.count("a"), 1);
    QCOMPARE(host.deletePosts.count("b"), 1);
    QCOMPARE(host.deletePosts.count("guard"), 0);
}

void EngineTest::deletionRetiresOnConnectionChange_data()
{
    QTest::addColumn<bool>("beforePost");
    QTest::addColumn<bool>("switchHost");
    QTest::newRow("switch-during-capability") << true << true;
    QTest::newRow("switch-after-post") << false << true;
    QTest::newRow("socket-loss-during-capability") << true << false;
    QTest::newRow("socket-loss-after-post") << false << false;
}

void EngineTest::deletionRetiresOnConnectionChange()
{
    QFETCH(bool, beforePost);
    QFETCH(bool, switchHost);
    HostPeer host, other;
    host.deletionSupported = other.deletionSupported = true;
    QVERIFY(host.start());
    QVERIFY(other.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.deletionSupported() && engine.hasVerifiedSession("b"), 1000);
    host.holdDeletionProbe = beforePost;
    host.holdDeleteIds = {"a", "b"};
    const auto epoch = engine.connectionEpoch();
    QVERIFY(engine.deleteSessions({"a", "b"}, epoch));
    if (beforePost) QTRY_COMPARE_WITH_TIMEOUT(host.heldDeletionProbes.size(), 1, 1000);
    else QTRY_COMPARE_WITH_TIMEOUT(host.heldDeletes.size(), 2, 1000);
    if (switchHost) transport.login(other.url());
    else {
        host.holdDeletionProbe = false;
        host.sockets.constLast()->close();
    }
    QTRY_VERIFY_WITH_TIMEOUT(engine.connectionEpoch() != epoch && engine.connected() && engine.deletionSupported(), 2000);
    if (switchHost) QVERIFY(engine.deletionResults().isEmpty());
    else {
        const auto state = beforePost ? QStringLiteral("not-submitted") : QStringLiteral("unconfirmed");
        QCOMPARE(engine.deletionResults().at(0).toMap().value("state").toString(), state);
        QCOMPARE(engine.deletionResults().at(1).toMap().value("state").toString(), state);
    }
    // Late replies on the old HTTP requests must not remove same-named sessions
    // in a fresh connection, nor create a second delete attempt.
    for (auto socket : std::as_const(host.heldDeletionProbes))
        if (socket) host.http(socket, 200, R"({"version":1,"supported":true})");
    for (auto it = host.heldDeletes.cbegin(); it != host.heldDeletes.cend(); ++it)
        if (it.value()) host.http(it.value(), 200, QJsonDocument(QJsonObject{{"deleted", true}, {"sessionId", it.key()}}).toJson());
    auto &current = switchHost ? other : host;
    const auto reads = current.count("session/list");
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(current.count("session/list") > reads && engine.hasVerifiedSession("a") && engine.hasVerifiedSession("b"), 1000);
    QVERIFY(!engine.deletionPending());
    QCOMPARE(host.deletePosts.size(), beforePost ? 0 : 2);
    QVERIFY(other.deletePosts.isEmpty());
    QVERIFY(!engine.deleteSessions({"a"}, epoch));
}

void EngineTest::deletionRefreshDuringCapabilityDoesNotSubmitEarly()
{
    HostPeer host;
    host.deletionSupported = true;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.deletionSupported() && engine.hasVerifiedSession("a"), 1000);
    host.holdDeletionProbe = true;
    QVERIFY(engine.deleteSessions({"a"}, engine.connectionEpoch()));
    QTRY_COMPARE_WITH_TIMEOUT(host.heldDeletionProbes.size(), 1, 1000);
    const auto reads = host.count("session/list");
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(host.count("session/list") > reads, 1000);
    QVERIFY(engine.deletionPending());
    QVERIFY(host.deletePosts.isEmpty());
    QCOMPARE(engine.deletionResults().at(0).toMap().value("state").toString(), QStringLiteral("checking"));
    host.holdDeletionProbe = false;
    host.http(host.heldDeletionProbes.at(0), 200, R"({"version":1,"supported":true})");
    QTRY_VERIFY_WITH_TIMEOUT(!engine.deletionPending(), 1000);
    QCOMPARE(engine.deletionResults().at(0).toMap().value("state").toString(), QStringLiteral("deleted"));
    QCOMPARE(host.deletePosts, QStringList{"a"});
    QVERIFY(!engine.sessionForId("a") && engine.hasVerifiedSession("b"));
}

void EngineTest::deletionRejectsUnboundSuccess_data()
{
    QTest::addColumn<QJsonObject>("receipt");
    QTest::newRow("wrong-session") << QJsonObject{{"deleted", true}, {"sessionId", "b"}};
    QTest::newRow("missing-session") << QJsonObject{{"deleted", true}};
    QTest::newRow("conflicting-error") << QJsonObject{{"deleted", true}, {"sessionId", "a"},
        {"error", QJsonObject{{"code", "session-active"}}}};
}

void EngineTest::deletionRejectsUnboundSuccess()
{
    QFETCH(QJsonObject, receipt);
    HostPeer host;
    host.deletionSupported = true;
    host.holdDeleteIds.insert("a");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.deletionSupported() && engine.hasVerifiedSession("a"), 1000);
    QVERIFY(engine.deleteSessions({"a"}, engine.connectionEpoch()));
    QTRY_COMPARE_WITH_TIMEOUT(host.heldDeletes.size(), 1, 1000);
    host.http(host.heldDeletes.take("a"), 200, QJsonDocument(receipt).toJson());
    QTRY_VERIFY_WITH_TIMEOUT(!engine.deletionPending(), 1000);
    QCOMPARE(engine.deletionResults().at(0).toMap().value("sessionId").toString(), QStringLiteral("a"));
    QCOMPARE(engine.deletionResults().at(0).toMap().value("state").toString(), QStringLiteral("unconfirmed"));
    QVERIFY(engine.sessionForId("a") && engine.sessionForId("b"));
    QCOMPARE(host.deletePosts, QStringList{"a"});
}

void EngineTest::deletionFailureReceiptsRespectCommitPhase_data()
{
    QTest::addColumn<bool>("committed");
    QTest::addColumn<int>("status");
    QTest::addColumn<QJsonObject>("response");
    QTest::newRow("post-write-unconfirmed-503") << true << 503 << QJsonObject{
        {"sessionId", "a"}, {"status", "unconfirmed"}, {"error", QJsonObject{
            {"code", "deletion-unconfirmed"},
            {"message", "Deletion outcome is not yet confirmed; recovery is pending. Refresh authoritative state; do not resubmit."}}}};
    QTest::newRow("pre-write-unavailable-503") << false << 503 << QJsonObject{
        {"deleted", false}, {"sessionId", "a"}, {"error", QJsonObject{
            {"code", "unavailable"}, {"message", "Synthetic pre-write availability refusal."}}}};
    QTest::newRow("pre-write-active-409") << false << 409 << QJsonObject{
        {"deleted", false}, {"sessionId", "a"}, {"error", QJsonObject{
            {"code", "session-active"}, {"message", "Synthetic active-session refusal before any write."}}}};
}

void EngineTest::deletionFailureReceiptsRespectCommitPhase()
{
    QFETCH(bool, committed);
    QFETCH(int, status);
    QFETCH(QJsonObject, response);
    HostPeer host;
    host.deletionSupported = true;
    host.holdDeleteIds.insert("a");
    host.snapshots["guard"] = snapshot("guard");
    QVERIFY(host.start());
    int observedStatus = 0;
    QString observedContentType;
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.deletionSupported() && engine.hasVerifiedSession("guard"), 1000);
    connect(transport.m_network, &QNetworkAccessManager::finished, &engine,
            [&observedStatus, &observedContentType](QNetworkReply *reply) {
        if (reply->request().url().path() != QStringLiteral("/dsh-go/v1/sessions/delete")) return;
        observedStatus = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        observedContentType = reply->header(QNetworkRequest::ContentTypeHeader).toString();
    });
    engine.selectSession("guard");
    auto *guard = engine.sessionForId("guard");
    auto *unselected = engine.sessionForId("b");
    const auto epoch = engine.connectionEpoch();
    QVERIFY(engine.deleteSessions({"a"}, epoch));
    QTRY_COMPARE_WITH_TIMEOUT(host.heldDeletes.size(), 1, 1000);
    // Synthetic consumer boundary: the inventory may already omit the selected
    // session after an irreversible write. This is not a server durability test.
    if (committed) host.snapshots.remove("a");
    host.http(host.heldDeletes.take("a"), status, QJsonDocument(response).toJson(), {},
              QByteArrayLiteral("application/json; charset=utf-8"));
    QTRY_VERIFY_WITH_TIMEOUT(!engine.deletionPending(), 1000);
    QTRY_COMPARE_WITH_TIMEOUT(observedStatus, status, 1000);
    QCOMPARE(observedContentType, QStringLiteral("application/json; charset=utf-8"));
    const auto receipt = engine.deletionResults().constFirst().toMap();
    const auto expectedState = committed ? QStringLiteral("unconfirmed") : QStringLiteral("refused");
    QCOMPARE(receipt.value("sessionId").toString(), QStringLiteral("a"));
    QCOMPARE(receipt.value("state").toString(), expectedState);
    if (committed) {
        QVERIFY(receipt.value("message").toString().contains(QStringLiteral("结果未确认")));
        QVERIFY(receipt.value("message").toString().contains(QStringLiteral("不会自动重发")));
        QVERIFY(!receipt.value("message").toString().contains(QStringLiteral("主机拒绝")));
        QTRY_VERIFY_WITH_TIMEOUT(!engine.sessionForId("a"), 1000);
    } else {
        QCOMPARE(receipt.value("code").toString(), response.value("error").toObject().value("code").toString());
        QVERIFY(engine.hasVerifiedSession("a"));
    }
    QCOMPARE(engine.sessionForId("guard"), guard);
    QCOMPARE(engine.sessionForId("b"), unselected);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("guard"));
    const auto reads = host.count("session/list");
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(host.count("session/list") > reads && engine.deletionSupported(), 1000);
    host.drop();
    QTRY_VERIFY_WITH_TIMEOUT(engine.connectionEpoch() != epoch && engine.connected()
                            && engine.deletionSupported() && engine.hasVerifiedSession("guard"), 2000);
    QCOMPARE(engine.deletionResults().constFirst().toMap().value("state").toString(), expectedState);
    QCOMPARE(host.deletePosts, QStringList{"a"});
    QCOMPARE(engine.sessionForId("guard"), guard);
    QCOMPARE(engine.sessionForId("b"), unselected);
}

void EngineTest::messageVersionsRequireDurableCorrelation()
{
    QTemporaryDir receipts;
    QVERIFY(receipts.isValid());
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "session/title", {{"title", "Original"}}),
        logEvent(1, "user/message", userMessage("original", "Original text"))});
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_versionIndex = MessageVersionIndex(receipts.path());
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    engine.selectedSession()->editMessage("original", "Replacement");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
    auto *child = engine.selectedSession();
    QTRY_VERIFY_WITH_TIMEOUT(child->ready() && !child->sending(), 1000);
    const auto requestId = host.lastArgs("session/prompt").value("request").toObject().value("requestId").toString();
    QVERIFY(!requestId.isEmpty());
    QVERIFY(engine.versionsForMessage("a", "original").isEmpty()); // Admission is not an edit edge.
    engine.watch(engine.sessionForId("b"));
    QTRY_VERIFY_WITH_TIMEOUT(engine.sessionForId("b")->ready(), 1000);
    auto message = userMessage("replacement-id", "Host replacement text");
    message.insert("source", QJsonObject{{"kind", "user"}, {"rpcId", requestId}});
    host.durable("b", logEvent(0, "user/message", message));
    QTRY_COMPARE_WITH_TIMEOUT(engine.sessionForId("b")->messages()->count(), 1, 1000);
    QVERIFY(engine.versionsForMessage("a", "original").isEmpty());
    auto unrelated = userMessage("unrelated-id", "Replacement");
    unrelated.insert("source", QJsonObject{{"kind", "user"}, {"rpcId", "another-request"}});
    host.durable("fork-1", logEvent(0, "user/message", unrelated));
    QTRY_COMPARE_WITH_TIMEOUT(child->messages()->count(), 1, 1000);
    QVERIFY(engine.versionsForMessage("a", "original").isEmpty());
    QSignalSpy opened(&engine, &ChatEngine::versionOpened);
    // A reconnect snapshot of the same native child can supply the durable receipt.
    host.snapshots["fork-1"] = snapshot("fork-1", {logEvent(0, "user/message", unrelated),
        logEvent(1, "user/message", message)});
    engine.reopen(child);
    QTRY_COMPARE_WITH_TIMEOUT(engine.versionsForMessage("a", "original").size(), 2, 1000);
    QCOMPARE(opened.count(), 1);
    QCOMPARE(opened.first().at(3).toString(), QStringLiteral("Host replacement text"));
    QCOMPARE(engine.currentVersionMessageId(), QStringLiteral("replacement-id"));
    const auto family = engine.versionsForMessage("a", "original");
    QCOMPARE(family.at(1).toMap().value("messageId").toString(), QStringLiteral("replacement-id"));
    QVERIFY(family.at(1).toMap().value("messageId").toString() != requestId);
    QCOMPARE(family.at(1).toMap().value("seq").toInt(), 1);
    QCOMPARE(family.at(1).toMap().value("parentMessageId").toString(), QStringLiteral("original"));
    engine.reopen(child);
    QTRY_VERIFY_WITH_TIMEOUT(child->ready(), 1000);
    QCOMPARE(opened.count(), 1);
    QCOMPARE(host.count("session/prompt"), 1);
}

void EngineTest::messageVersionFailureAndNonEditBranches_data()
{
    QTest::addColumn<QString>("operation");
    QTest::newRow("failed-prompt") << QStringLiteral("failed");
    QTest::newRow("retry-is-not-edit") << QStringLiteral("retry");
    QTest::newRow("generic-fork-is-not-edit") << QStringLiteral("fork");
    QTest::newRow("self-fork-is-rejected") << QStringLiteral("self");
}

void EngineTest::messageVersionFailureAndNonEditBranches()
{
    QFETCH(QString, operation);
    QTemporaryDir receipts;
    QVERIFY(receipts.isValid());
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "session/title", {{"title", "Original"}}),
        logEvent(1, "user/message", userMessage("original", "Original text"))});
    if (operation == "failed") host.errors.insert("session/prompt", {{"code", "rejected"}, {"message", "No admission"}});
    if (operation == "self") host.handler = [](const QString &endpoint, const QJsonObject &) -> QJsonValue {
        return endpoint == "session/fork" ? QJsonValue(QJsonObject{{"sessionId", "a"}}) : QJsonValue();
    };
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_versionIndex = MessageVersionIndex(receipts.path());
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    if (operation == "retry") engine.selectedSession()->retryMessage("original");
    else if (operation == "fork") engine.forkSession("a", 0);
    else engine.selectedSession()->editMessage("original", "Replacement");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/fork"), 1, 1000);
    if (operation == "self") {
        QTRY_VERIFY_WITH_TIMEOUT(!engine.selectedSession()->sending(), 1000);
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("a"));
        QCOMPARE(host.count("session/prompt"), 0);
        QVERIFY(engine.selectedSession()->error().contains("distinct fork"));
    } else {
        QTRY_COMPARE_WITH_TIMEOUT(engine.selectedSessionId(), QStringLiteral("fork-1"), 1000);
        QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
        if (operation != "fork") QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
        QTRY_VERIFY_WITH_TIMEOUT(!engine.selectedSession()->sending(), 1000);
        auto message = userMessage("late-id", "Must not become an edit");
        message.insert("source", QJsonObject{{"kind", "user"}, {"rpcId",
            host.lastArgs("session/prompt").value("request").toObject().value("requestId").toString()}});
        host.durable("fork-1", logEvent(0, "session/title", {{"title", "Child"}}));
        host.durable("fork-1", logEvent(1, "user/message", message));
        QTRY_COMPARE_WITH_TIMEOUT(engine.selectedSession()->messages()->count(), 1, 1000);
    }
    QVERIFY(engine.versionsForMessage("a", "original").isEmpty());
    QVERIFY(engine.currentVersionMessageId().isEmpty());
}

void EngineTest::messageVersionNavigationRejectsStaleReads()
{
    QTemporaryDir receipts;
    QVERIFY(receipts.isValid());
    HostPeer host;
    host.hold.insert("session/events");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_versionIndex = MessageVersionIndex(receipts.path());
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    QString error;
    QVERIFY2(engine.m_versionIndex.record({{"a", "original", 2}, {"b", "replacement", 3}, 0, "edit-request"}, false, &error), qPrintable(error));
    QSignalSpy opened(&engine, &ChatEngine::versionOpened), failed(&engine, &ChatEngine::versionNavigationFailed);
    const auto page = [](int seq, const QString &id) {
        return QJsonObject{{"cursor", seq}, {"records", QJsonArray{QJsonObject{{"type", "event"},
            {"event", logEvent(seq, "user/message", userMessage(id, "Actual host text"))}}}}, {"hasMore", true}};
    };
    engine.openMessageVersion("b", "replacement", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 1, 1000);
    QCOMPARE(host.lastArgs("session/events").value("request").toObject().value("throughSeq").toInt(), 3);
    engine.cancelMessageVersionOpen();
    host.release("session/events", page(3, "replacement"));
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("a"));
    QCOMPARE(opened.count(), 0);
    engine.openMessageVersion("b", "replacement", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 2, 1000);
    engine.selectSession("a");
    host.release("session/events", page(3, "replacement"));
    QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
    QCOMPARE(opened.count(), 0);
    engine.openMessageVersion("b", "replacement", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 3, 1000);
    host.release("session/events", page(3, "wrong-child-id"));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QVERIFY(!engine.versionsForMessage("a", "original").at(1).toMap().value("available").toBool());
    engine.openMessageVersion("a", "original", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 4, 1000);
    engine.openMessageVersion("b", "replacement", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 5, 1000);
    host.release("session/events", page(3, "replacement"));
    QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 1000);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    QCOMPARE(engine.currentVersionMessageId(), QStringLiteral("replacement"));
    QCOMPARE(opened.first().at(3).toString(), QStringLiteral("Actual host text"));
    QCOMPARE(engine.versionsForMessage("a", "original").size(), 2);
    QCOMPARE(host.count("session/fork"), 0);
    QCOMPARE(host.count("session/prompt"), 0);
    const auto epoch = engine.connectionEpoch();
    transport.logout();
    engine.openMessageVersion("a", "original", epoch);
    QVERIFY(engine.versionsForMessage("a", "original").isEmpty());
    QCOMPARE(host.count("session/events"), 5);
    QVERIFY(engine.currentVersionMessageId().isEmpty());
}

void EngineTest::messageVersionWriteConflictKeepsSelection()
{
    QTemporaryDir receipts;
    QVERIFY(receipts.isValid());
    HostPeer host;
    host.snapshots["a"] = snapshot("a", {logEvent(0, "session/title", {{"title", "Source"}}),
        logEvent(1, "user/message", userMessage("original", "Original host text"))});
    host.hold.insert("session/events");
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_versionIndex = MessageVersionIndex(receipts.path());
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    QString error;
    const MessageVersionEdge edge{{"a", "original", 1}, {"b", "replacement", 2}, 0, "first-edit"};
    QVERIFY2(engine.m_versionIndex.record(edge, false, &error), qPrintable(error));
    const auto page = [](int seq, const QString &id) {
        return QJsonObject{{"cursor", seq}, {"records", QJsonArray{QJsonObject{{"type", "event"},
            {"event", logEvent(seq, "user/message", userMessage(id, "From native history"))}}}}};
    };
    QSignalSpy opened(&engine, &ChatEngine::versionOpened), failed(&engine, &ChatEngine::versionNavigationFailed);
    engine.openMessageVersion("a", "original", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 1, 1000);
    host.release("session/events", page(1, "original"));
    QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 1000);
    QCOMPARE(engine.currentVersionMessageId(), QStringLiteral("original"));
    // Another process commits a sibling after this engine opened the index.
    MessageVersionIndex writer(receipts.path());
    QVERIFY2(writer.open(transport.origin(), &error), qPrintable(error));
    QVERIFY2(writer.record({edge.parent, {"other", "sibling", 3}, 0, "other-edit"}, false, &error), qPrintable(error));
    engine.openMessageVersion("b", "replacement", engine.connectionEpoch());
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 2, 1000);
    host.release("session/events", page(2, "replacement"));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(opened.count(), 1);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("a"));
    QCOMPARE(engine.currentVersionMessageId(), QStringLiteral("original"));
    // A successful native edit must not be replayed or advertised as a saved version either.
    engine.selectedSession()->editMessage("original", "A new edit");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSessionId() == QStringLiteral("fork-1") && !engine.selectedSession()->sending(), 1000);
    auto replacement = userMessage("new-version", "A new edit");
    replacement.insert("source", QJsonObject{{"kind", "user"}, {"rpcId", host.lastArgs("session/prompt").value("request").toObject().value("requestId")}});
    host.durable("fork-1", logEvent(1, "user/message", replacement));
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 2, 1000);
    QCOMPARE(opened.count(), 1);
    QVERIFY(engine.currentVersionMessageId().isEmpty());
    QCOMPARE(host.count("session/fork"), 1);
    QCOMPARE(host.count("session/prompt"), 1);
    MessageVersionIndex reopened(receipts.path());
    QVERIFY2(reopened.open(transport.origin(), &error), qPrintable(error));
    QCOMPARE(reopened.selected().messageId, QStringLiteral("original"));
    QCOMPARE(reopened.family("a", "original").size(), 3);
    QVERIFY(reopened.family("fork-1", "new-version").isEmpty());
}

void EngineTest::messageVersionSelectionSurvivesColdReconnect()
{
    QTemporaryDir receipts;
    QVERIFY(receipts.isValid());
    HostPeer host;
    QVERIFY(host.start());
    host.handler = [](const QString &endpoint, const QJsonObject &args) -> QJsonValue {
        if (endpoint != "session/events") return {};
        const auto request = args.value("request").toObject();
        const int seq = request.value("throughSeq").toInt();
        const auto id = request.value("address").toObject().value("sessionId").toString();
        return QJsonObject{{"cursor", seq}, {"records", QJsonArray{QJsonObject{{"type", "event"},
            {"event", logEvent(seq, "user/message", userMessage(id == "b" ? "replacement" : "original", "Host-only text"))}}}}, {"hasMore", true}};
    };
    {
        DshTransport transport;
        ChatEngine engine(&transport);
        engine.m_versionIndex = MessageVersionIndex(receipts.path());
        transport.login(host.url());
        QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
        QString error;
        QVERIFY2(engine.m_versionIndex.record({{"a", "original", 2}, {"b", "replacement", 3}, 0, "edit-request"}, false, &error), qPrintable(error));
        engine.openMessageVersion("b", "replacement", engine.connectionEpoch());
        QTRY_COMPARE_WITH_TIMEOUT(engine.currentVersionMessageId(), QStringLiteral("replacement"), 1000);
        transport.logout();
    }
    {
        DshTransport transport;
        ChatEngine engine(&transport);
        engine.m_versionIndex = MessageVersionIndex(receipts.path());
        QSignalSpy opened(&engine, &ChatEngine::versionOpened);
        transport.login(host.url());
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 1000);
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
        QCOMPARE(engine.currentVersionMessageId(), QStringLiteral("replacement"));
        QCOMPARE(opened.first().at(3).toString(), QStringLiteral("Host-only text"));
        host.snapshots.remove("b");
        engine.readSessions();
        QTRY_VERIFY_WITH_TIMEOUT(!engine.sessionForId("b"), 1000);
        const auto family = engine.versionsForMessage("a", "original");
        QCOMPARE(family.size(), 2);
        QVERIFY(!family.at(1).toMap().value("available").toBool());
        // An inventory fallback must not erase the selected receipt.
        QCOMPARE(engine.m_versionIndex.selected().messageId, QStringLiteral("replacement"));
        engine.selectSession("a");
        QVERIFY(engine.m_versionIndex.selected().messageId.isEmpty());
        transport.logout();
    }
    HostPeer other;
    QVERIFY(other.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_versionIndex = MessageVersionIndex(receipts.path());
    transport.login(other.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    QVERIFY(engine.versionsForMessage("a", "original").isEmpty());
    QCOMPARE(other.count("session/events"), 0);
    QCOMPARE(host.count("session/fork"), 0);
    QCOMPARE(host.count("session/prompt"), 0);
}

void EngineTest::failedChainedEditKeepsSelectedVersion_data()
{
    QTest::addColumn<QString>("failedEndpoint");
    QTest::newRow("child-projections-fail") << QStringLiteral("session/projections");
    QTest::newRow("child-prompt-fails") << QStringLiteral("session/prompt");
}

void EngineTest::failedChainedEditKeepsSelectedVersion()
{
    QFETCH(QString, failedEndpoint);
    QTemporaryDir receipts;
    QVERIFY(receipts.isValid());
    HostPeer host;
    host.snapshots.remove("b");
    const auto prefix = logEvent(0, "session/title", {{"title", "Original"}});
    host.snapshots["a"] = snapshot("a", {prefix, logEvent(1, "user/message", userMessage("original", "Original host text"))});
    const auto pageFor = [&host](const QString &sessionId, int throughSeq) {
        QJsonArray records;
        for (const auto &record : host.snapshots.value(sessionId).value("records").toArray()) {
            const auto event = record.toObject().value("event").toObject();
            if (event.value("seq").toInt(-1) <= throughSeq)
                records.append(QJsonObject{{"type", "event"}, {"event", event}});
        }
        return QJsonObject{{"cursor", throughSeq}, {"records", records}, {"hasMore", false}};
    };
    host.handler = [&host, prefix, pageFor](const QString &endpoint, const QJsonObject &args) -> QJsonValue {
        if (endpoint == "session/fork") {
            const auto id = host.count("session/fork") == 1 ? QStringLiteral("b") : QStringLiteral("c");
            host.snapshots[id] = snapshot(id, {prefix});
            return QJsonObject{{"sessionId", id}};
        }
        if (endpoint == "session/events") {
            const auto request = args.value("request").toObject();
            return pageFor(request.value("address").toObject().value("sessionId").toString(), request.value("throughSeq").toInt());
        }
        return {};
    };
    QVERIFY(host.start());
    {
        DshTransport transport;
        ChatEngine engine(&transport);
        engine.m_versionIndex = MessageVersionIndex(receipts.path());
        transport.login(host.url());
        QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
        engine.selectedSession()->editMessage("original", "B requested text");
        QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1000);
        QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSessionId() == QStringLiteral("b") && !engine.selectedSession()->sending(), 1000);
        auto replacement = userMessage("version-b", "B host text");
        replacement.insert("source", QJsonObject{{"kind", "user"}, {"rpcId",
            host.lastArgs("session/prompt").value("request").toObject().value("requestId").toString()}});
        host.durable("b", logEvent(1, "user/message", replacement));
        QTRY_COMPARE_WITH_TIMEOUT(engine.currentVersionMessageId(), QStringLiteral("version-b"), 1000);
        QTRY_VERIFY_WITH_TIMEOUT(engine.m_versionInventory.contains("b"), 1000);
        QSignalSpy opened(&engine, &ChatEngine::versionOpened);
        engine.openMessageVersion("b", "version-b", engine.connectionEpoch());
        QTRY_COMPARE_WITH_TIMEOUT(opened.count(), 1, 1000);
        QCOMPARE(engine.m_versionIndex.selected().messageId, QStringLiteral("version-b"));

        host.hold.insert("session/events");
        engine.openMessageVersion("a", "original", engine.connectionEpoch());
        QTRY_COMPARE_WITH_TIMEOUT(host.count("session/events"), 2, 1000);
        QSignalSpy failed(&engine, &ChatEngine::operationFailed);
        host.errors.insert(failedEndpoint, {{"code", "rejected"}, {"message", "Chained edit failed"}});
        engine.selectedSession()->editMessage("version-b", "C must not replace the saved selection");
        QTRY_COMPARE_WITH_TIMEOUT(host.count("session/fork"), 2, 1000);
        QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSessionId() == QStringLiteral("c") && !engine.selectedSession()->sending(), 1000);
        QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
        QCOMPARE(failed.first().at(0).toString(), QStringLiteral("c"));
        QVERIFY(failed.first().at(1).toString().contains("Chained edit failed"));
        QCOMPARE(engine.versionsForMessage("a", "original").size(), 2);
        QCOMPARE(engine.m_versionIndex.selected().sessionId, QStringLiteral("b"));
        QCOMPARE(engine.m_versionIndex.selected().messageId, QStringLiteral("version-b"));
        host.release("session/events", pageFor("a", 1));
        QTRY_VERIFY_WITH_TIMEOUT(transport.m_replies.isEmpty(), 1000);
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("c"));
        QCOMPARE(opened.count(), 1);
        host.hold.remove("session/events");
        transport.logout();
    }
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_versionIndex = MessageVersionIndex(receipts.path());
    QSignalSpy restored(&engine, &ChatEngine::versionOpened);
    transport.login(host.url());
    QTRY_COMPARE_WITH_TIMEOUT(restored.count(), 1, 1000);
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    QCOMPARE(engine.currentVersionMessageId(), QStringLiteral("version-b"));
    QCOMPARE(restored.first().at(3).toString(), QStringLiteral("B host text"));
    QCOMPARE(engine.versionsForMessage("a", "original").size(), 2);
    QCOMPARE(host.count("session/fork"), 2);
    QCOMPARE(host.count("session/prompt"), failedEndpoint == "session/prompt" ? 2 : 1);
}

void EngineTest::compactToolsCommitWithoutDuplication_data()
{
    QTest::addColumn<bool>("isError");
    QTest::newRow("completed-result") << false;
    QTest::newRow("failed-result") << true;
}

void EngineTest::compactToolsCommitWithoutDuplication()
{
    QFETCH(bool, isError);
    HostPeer host;
    auto baseline = snapshot("a", QJsonArray{logEvent(0, "turn/start", {{"turn", 1}})});
    const QJsonArray compact{
        QJsonObject{{"type", "reasoning-chunks"}, {"index", 0}, {"texts", QJsonArray{"Plan", " carefully"}}},
        QJsonObject{{"type", "tool-call-chunks"}, {"index", 1}, {"id", "call-1"}, {"name", "bash"},
            {"args", QJsonArray{"{\"command\":", "\"pwd\"}"}}}};
    const QJsonObject attempt{{"attemptId", "a:attempt"}, {"turn", 1}, {"step", 1},
        {"startedAfterSeq", 0}, {"nextIndex", 4}, {"stream", compact}};
    baseline.insert("assistantStream", QJsonObject{{"revision", 5}, {"activeAttempt", attempt}});
    host.snapshots["a"] = baseline;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QCOMPARE(session->messages()->count(), 2);
    QCOMPARE(session->messages()->get(0).value("thinking").toString(), QStringLiteral("Plan carefully"));
    QCOMPARE(session->messages()->get(1).value("toolArguments").toString(), QStringLiteral("{\"command\":\"pwd\"}"));
    const QJsonObject message{{"id", "assistant-tools"}, {"role", "assistant"}, {"content", QJsonArray{
        QJsonObject{{"type", "reasoning"}, {"text", "Plan carefully"}},
        QJsonObject{{"type", "tool-call"}, {"id", "call-1"}, {"name", "bash"}, {"arguments", "{\"command\":\"pwd\"}"}}}}};
    host.durable("a", logEvent(1, "assistant/message", {{"turn", 1}, {"step", 1}, {"message", message}}));
    const QJsonObject outcome{{"kind", "committed"}, {"seq", 1}, {"eventType", "assistant/message"}};
    const QJsonObject ended{{"type", "end"}, {"attemptId", "a:attempt"},
        {"revision", 6}, {"index", 4}, {"outcome", outcome}};
    host.follow("a", {{"type", "assistant-stream"}, {"frame", ended}});
    host.durable("a", logEvent(2, "tool/call", {{"turn", 1}, {"step", 1}, {"callId", "call-1"}, {"name", "bash"}, {"arguments", "{\"command\":\"pwd\"}"}}));
    QTRY_COMPARE(session->messages()->get(1).value("seq").toInt(), 2);
    const QString resultText = isError ? QStringLiteral("Directory unavailable") : QStringLiteral("/host/work");
    const QJsonArray resultContent{QJsonObject{{"type", "text"}, {"text", resultText}}};
    const QJsonObject toolResult{{"id", "tool-result"}, {"role", "tool"},
        {"toolCallId", "call-1"}, {"content", resultContent}, {"isError", isError}};
    host.durable("a", logEvent(3, "tool/result", {{"turn", 1}, {"step", 1}, {"message", toolResult}}));
    host.durable("a", logEvent(4, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "aborted"}, {"by", "user"}}}}));
    QTRY_COMPARE_WITH_TIMEOUT(session->messages()->get(1).value("status").toString(),
                              isError ? QStringLiteral("error") : QStringLiteral("complete"), 1000);
    QCOMPARE(session->messages()->count(), 2);
    const auto resultCard = session->messages()->get(1);
    QCOMPARE(resultCard.value("text").toString(), resultText);
    QCOMPARE(session->messages()->get(0).value("messageId").toString(), QStringLiteral("assistant-tools"));
    QVERIFY(!session->messages()->get(0).value("streaming").toBool());
    QVERIFY(!session->running());
    engine.forkSession(session->sessionId(), resultCard.value("seq").toInt());
    QTRY_COMPARE(host.count("session/fork"), 1);
    const auto fork = host.lastArgs("session/fork").value("request").toObject();
    QCOMPARE(fork.value("sessionId").toString(), session->sessionId());
    QCOMPARE(fork.value("atSeq").toInt(-1), 3); // Not the call at 2 or the turn end at 4.
    QCOMPARE(host.count("session/prompt"), 0);
}

void EngineTest::imageEditPreservesBytesAndBranchesOnce()
{
    HostPeer host;
    QFile pngFile(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/source.png"));
    QVERIFY(pngFile.open(QIODevice::ReadOnly));
    const auto png = pngFile.readAll();
    QCOMPARE(png.size(), 170);
    const QJsonObject image{{"attachmentId", "image-ref"}, {"mediaType", "image/png"}, {"name", "original.png"}, {"bytes", png.size()}, {"width", 4}, {"height", 3}};
    auto original = userMessage("with-image", "Original image prompt");
    auto content = original.value("content").toArray();
    content.append(QJsonObject{{"type", "image"}, {"attachment", image}});
    original.insert("content", content);
    host.snapshots["a"] = snapshot("a", QJsonArray{logEvent(0, "session/title", {{"title", "Image"}}),
        logEvent(1, "turn/start", {{"turn", 1}}), logEvent(2, "user/message", original),
        logEvent(3, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}})});
    host.handler = [image, png](const QString &endpoint, const QJsonObject &) -> QJsonValue {
        if (endpoint == "session/attachment") return QJsonObject{{"attachment", image}, {"data", QString::fromLatin1(png.toBase64())}};
        return {};
    };
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *source = engine.selectedSession();
    QVERIFY(source->messages()->get(0).value("canEdit").toBool());
    source->editMessage("with-image", "New image prompt");
    source->editMessage("with-image", "Duplicate must not fork");
    QTRY_COMPARE_WITH_TIMEOUT(host.count("session/prompt"), 1, 1500);
    QCOMPARE(host.count("session/attachment"), 1);
    QCOMPARE(host.count("session/fork"), 1);
    QCOMPARE(host.lastArgs("session/attachment").value("request").toObject().value("attachment").toObject(), image);
    const auto sent = host.lastArgs("session/prompt").value("request").toObject().value("content").toArray();
    QCOMPARE(sent.at(0).toObject().value("text").toString(), QStringLiteral("New image prompt"));
    QCOMPARE(QByteArray::fromBase64(sent.at(1).toObject().value("data").toString().toLatin1()), png);
    QCOMPARE(sent.at(1).toObject().value("mediaType").toString(), QStringLiteral("image/png"));
    QCOMPARE(source->messages()->get(0).value("text").toString(), QStringLiteral("Original image prompt"));
}

void EngineTest::staleForkRepliesCannotUseNewSubmission_data()
{
    QTest::addColumn<bool>("cleanupPending");
    QTest::addColumn<bool>("rejectOld");
    QTest::newRow("projections-success") << false << false;
    QTest::newRow("projections-error") << false << true;
    QTest::newRow("cleanup-success") << true << false;
    QTest::newRow("cleanup-error") << true << true;
}

void EngineTest::staleForkRepliesCannotUseNewSubmission()
{
    QFETCH(bool, cleanupPending);
    QFETCH(bool, rejectOld);
    const auto png = fixtureData(QStringLiteral("source.png"));
    QCOMPARE(png.size(), 170);
    const auto original = imageEcho(QStringLiteral("fork-source"), QStringLiteral("historical-request"));
    const auto image = original.value("content").toArray().at(1).toObject().value("attachment").toObject();
    HostPeer host;
    host.snapshots["a"] = snapshot(QStringLiteral("a"), QJsonArray{
        logEvent(0, "session/title", {{"title", "Fork source"}}),
        logEvent(1, "turn/start", {{"turn", 1}}), logEvent(2, "user/message", original),
        logEvent(3, "turn/end", {{"turn", 1}, {"reason", QJsonObject{{"kind", "completed"}}}})});
    host.handler = [image, png](const QString &endpoint, const QJsonObject &) -> QJsonValue {
        if (endpoint == "session/attachment") return QJsonObject{{"attachment", image}, {"data", QString::fromLatin1(png.toBase64())}};
        return {};
    };
    host.hold.insert(QStringLiteral("session/projections"));
    host.hold.insert(QStringLiteral("session/updateQueue"));
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    engine.selectedSession()->editMessage(QStringLiteral("fork-source"), QStringLiteral("Abandoned fork text and image"));
    QTRY_COMPARE_WITH_TIMEOUT(host.count(QStringLiteral("session/projections")), 1, 1000);
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSessionId() == QStringLiteral("fork-1") && engine.selectedSession()->ready(), 1000);
    auto *child = engine.selectedSession();
    const auto abandonedId = child->m_sendId;
    QVERIFY(!abandonedId.isEmpty());
    auto projections = host.snapshots.value(QStringLiteral("fork-1")).value("projections").toObject();
    auto values = projections.value("values").toObject();
    values.insert("inbox", QJsonObject{{"next-turn", QJsonArray{
        userMessage(QStringLiteral("old-queue-1"), QStringLiteral("Old queued one")),
        userMessage(QStringLiteral("old-queue-2"), QStringLiteral("Old queued two"))}}, {"next-step", QJsonArray{}}});
    projections.insert("values", values);
    if (cleanupPending) {
        host.release(QStringLiteral("session/projections"), projections);
        QTRY_COMPARE_WITH_TIMEOUT(host.count(QStringLiteral("session/updateQueue")), 1, 1000);
    }
    const auto endpoint = cleanupPending ? QStringLiteral("session/updateQueue") : QStringLiteral("session/projections");
    QNetworkReply *oldReply = nullptr;
    for (auto *reply : std::as_const(transport.m_replies))
        if (reply->url().path() == QStringLiteral("/api/") + endpoint) oldReply = reply;
    QVERIFY(oldReply);
    // Synchronize on the actual transport completion, not a sleep or a quiet-period guess.
    QSignalSpy oldFinished(oldReply, &QNetworkReply::finished);
    QSignalSpy failed(child, &ChatSession::sendFailed), accepted(child, &ChatSession::sendAccepted);
    engine.selectSession(QStringLiteral("a"));
    QCOMPARE(failed.count(), 1);
    QCOMPARE(failed.at(0).at(0).toString(), abandonedId);
    engine.selectSession(QStringLiteral("fork-1"));
    QVERIFY(child->ready());
    host.holdUploads = true;
    const auto newText = QString::fromUtf8(fixtureData(QStringLiteral("text.txt"))) + QStringLiteral(" — explicit send B");
    const QByteArray newFile("file belonging only to send B");
    QVERIFY(child->send(newText, {authorizedFile(child, {{"name", "send-b.bin"}, {"mime", "application/octet-stream"}, {"data", newFile}}), fixtureImage()}));
    const auto currentId = child->m_sendId;
    QVERIFY(!currentId.isEmpty() && currentId != abandonedId);
    QTRY_COMPARE_WITH_TIMEOUT(host.uploads.size(), 1, 1000);
    const auto queueBeforeStaleReply = child->queuedMessages();
    if (rejectOld)
        host.releaseError(endpoint, {{"code", "session/not-found"}, {"message", "Old fork operation failed"}, {"details", QJsonObject{}}});
    else host.release(endpoint, cleanupPending ? QJsonValue(QJsonObject{{"accepted", true}}) : QJsonValue(projections));
    QTRY_COMPARE_WITH_TIMEOUT(oldFinished.count(), 1, 1000);
    QCOMPARE(child->m_sendId, currentId);
    QVERIFY(child->sending());
    QCOMPARE(failed.count(), 1);
    QCOMPARE(accepted.count(), 0);
    QCOMPARE(child->queuedMessages(), queueBeforeStaleReply);
    QCOMPARE(host.count(QStringLiteral("session/updateQueue")), cleanupPending ? 1 : 0);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 0);
    host.releaseUploads();
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(accepted.at(0).at(0).toString(), currentId);
    QCOMPARE(failed.count(), 1);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    const auto sent = host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject();
    QCOMPARE(sent.value("sessionId").toString(), QStringLiteral("fork-1"));
    QCOMPARE(sent.value("requestId").toString(), currentId);
    const auto content = sent.value("content").toArray();
    QCOMPARE(content.size(), 3);
    QCOMPARE(content.at(0).toObject().value("text").toString(), newText);
    QCOMPARE(content.at(1).toObject(), QJsonObject({{"type", "file"}, {"receiptId", "receipt-1"}}));
    QCOMPARE(content.at(2).toObject().value("mediaType").toString(), QStringLiteral("image/png"));
    QCOMPARE(QByteArray::fromBase64(content.at(2).toObject().value("data").toString().toLatin1()), png);
    QCOMPARE(host.uploads, QList<QByteArray>{newFile});
    QCOMPARE(host.uploadSessions, QStringList{QStringLiteral("fork-1")});
}

void EngineTest::moneyAndUsageKeepTheirSettlementScope()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    auto *session = engine.ensureSession(QStringLiteral("a"));
    const QJsonObject sessionMoney{{"amount", 4.25}, {"currency", "EUR"}};
    const QJsonObject freeRequest{{"amount", 0}, {"currency", "USD"}};
    // Model-boundary regression only: this extension field is not stock pi-ai evidence.
    auto baseline = snapshot("a");
    auto projections = baseline.value("projections").toObject();
    auto values = projections.value("values").toObject(); values.insert("cost", sessionMoney);
    projections.insert("values", values); baseline.insert("projections", projections);
    session->acceptSnapshot(baseline);
    QVERIFY(session->usage().isEmpty());
    const QJsonObject zeroUsage{{"inputTokens", 0}, {"outputTokens", 0}, {"totalTokens", 0}, {"cacheReadTokens", 0}, {"cost", freeRequest}};
    session->receive({{"type", "event"}, {"event", logEvent(0, "assistant/message", {{"usage", zeroUsage}})}});
    auto settlement = session->requestAccounting();
    QCOMPARE(settlement.value("cost").toMap(), freeRequest.toVariantMap());
    QCOMPARE(session->cost(), sessionMoney.toVariantMap());
    QVERIFY(!settlement.value("usage").toMap().contains("inputTokens"));
    QVERIFY(!settlement.value("usage").toMap().contains("outputTokens"));
    QVERIFY(!settlement.value("usage").toMap().contains("totalTokens"));
    QCOMPARE(settlement.value("usage").toMap().value("cacheReadTokens"), QVariant::fromValue<qint64>(0));
    QVERIFY(!session->contextCapacity().contains("reportedTokens"));
    session->receive({{"type", "event"}, {"event", logEvent(1, "assistant/attempt", {})}});
    QCOMPARE(session->requestAccounting().value("seq").toInt(), 1);
    QVERIFY(!session->requestAccounting().contains("cost"));
    QCOMPARE(session->cost(), sessionMoney.toVariantMap());
    session->applyProjection("cost", QJsonObject{{"amount", 6}, {"currency", "XXX"}}, 2);
    QCOMPARE(session->cost().value("amount").toDouble(), 6.0);
    QVERIFY(!session->cost().contains("currency"));

    const QJsonObject missingBoth{{"input", true}, {"output", true}};
    auto partial = QJsonObject{{"inputTokens", 0}, {"outputTokens", 0}, {"missingTokens", missingBoth}};
    int seq = 2;
    const auto receiveUsage = [&](const QJsonObject &sample) {
        session->receive({{"type", "event"}, {"event", logEvent(seq++, "assistant/message", {{"usage", sample}})}});
        return session->requestAccounting();
    };
    for (const auto total : {10, 0}) {
        partial.insert("totalTokens", total);
        const auto entry = receiveUsage(partial);
        QCOMPARE(entry.value("usage").toMap(), QVariantMap({{"totalTokens", qint64(total)}}));
        QVERIFY(!entry.contains("estimatedCost"));
        QVERIFY(!session->contextCapacity().contains("reportedTokens"));
    }
    for (const auto &invalid : {QJsonValue{}, QJsonValue(-1), QJsonValue(0.5), QJsonValue("10"), QJsonValue(9007199254740992.0)}) {
        partial.insert("totalTokens", invalid);
        QVERIFY(receiveUsage(partial).value("usage").toMap().isEmpty());
    }
    partial.remove("totalTokens");
    QVERIFY(receiveUsage(partial).value("usage").toMap().isEmpty());

    // The same literal is not a legacy currency, but is a valid native settlement unit.
    const QJsonObject legacy{{"currency", "XXX"}, {"amount", 6}};
    const QJsonObject charge{{"currency", "XXX"}, {"amount", 0.25}, {"source", "upstream"}};
    const auto both = receiveUsage({{"cost", legacy}, {"reportedCost", charge}});
    QCOMPARE(both.value("cost").toMap(), QVariantMap({{"amount", 6.0}}));
    QCOMPARE(both.value("reportedCost").toMap(), charge.toVariantMap());
    for (auto invalid : {QJsonObject{{"currency", "XxX"}}, QJsonObject{{"currency", "ＸＸＸ"}}, QJsonObject{{"currency", "XXXX"}},
                         QJsonObject{{"amount", -1}}, QJsonObject{{"amount", "0.25"}}, QJsonObject{{"source", "custom"}}}) {
        auto bad = charge;
        for (auto it = invalid.constBegin(); it != invalid.constEnd(); ++it) bad.insert(it.key(), it.value());
        QVERIFY(!receiveUsage({{"reportedCost", bad}}).contains("reportedCost"));
    }
}

void EngineTest::settledAccountingSurvivesRegionsAndColdHistory()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    auto *session = engine.ensureSession(QStringLiteral("regional"));
    // Arbitrary nonvendor prices: this tests frozen consumption, not tariff arithmetic.
    const QJsonObject cnRate{{"currency", "CNY"}, {"perTokens", 1000}, {"input", 3}, {"output", 9},
        {"cachedRead", 0}, {"source", "https://rates.invalid/cn"}, {"revision", "fixture-cn"},
        {"origin", "https://cn.invalid"}, {"region", "cn"}, {"deploymentScope", "regional"},
        {"reviewedAt", 1792696279889.0}, {"effectiveFrom", 1792696279000.0}, {"effectiveTo", 1792696290000.0}};
    auto intlRate = cnRate;
    intlRate.insert("currency", "USD"); intlRate.insert("perTokens", 1000000);
    intlRate.insert("input", 7); intlRate.insert("output", 11); intlRate.insert("region", "intl");
    intlRate.insert("origin", "https://intl.invalid"); intlRate.insert("source", "https://rates.invalid/intl");
    intlRate.insert("revision", "fixture-intl");
    const auto sample = [](const QJsonObject &rate, double amount) {
        return QJsonObject{{"inputTokens", 0}, {"outputTokens", 0}, {"zeroTokensReported", true},
            {"route", QJsonObject{{"provider", "synthetic"}, {"model", "same-model"}, {"origin", rate.value("origin")}, {"at", 1792696280000.0}}},
            {"estimatedCost", QJsonObject{{"amount", amount}, {"currency", rate.value("currency")}, {"source", rate.value("source")},
                {"perTokens", rate.value("perTokens")}, {"revision", rate.value("revision")}, {"at", 1792696280000.0}, {"rate", rate}}}};
    };
    auto cn = sample(cnRate, 0);
    cn.insert("reportedCost", QJsonObject{{"amount", 0}, {"currency", "CNY"}, {"source", "upstream"}});
    session->acceptSnapshot(snapshot("regional", {logEvent(0, "assistant/message", {{"usage", cn}})}));
    auto accounting = session->requestAccounting();
    QCOMPARE(accounting.value("estimatedCost").toMap().value("amount").toDouble(), 0.0);
    QCOMPARE(accounting.value("estimatedCost").toMap().value("rate").toMap(), cnRate.toVariantMap());
    QCOMPARE(accounting.value("reportedCost").toMap(), cn.value("reportedCost").toObject().toVariantMap());
    QCOMPARE(accounting.value("usage").toMap().value("inputTokens"), QVariant::fromValue<qint64>(0));
    const auto intl = sample(intlRate, 0.25);
    session->receive({{"type", "event"}, {"event", logEvent(1, "assistant/message", {{"usage", intl}})}});
    accounting = session->requestAccounting();
    QCOMPARE(accounting.value("estimatedCost").toMap().value("rate").toMap(), intlRate.toVariantMap());
    QVERIFY(!accounting.contains("reportedCost"));
    // A stale stats projection must not revive the earlier region after an unpriced attempt.
    session->applyProjection("sessionStats", QJsonObject{{"lastUsage", cn}}, 0);
    session->receive({{"type", "event"}, {"event", logEvent(2, "assistant/attempt", {})}});
    QVERIFY(!session->requestAccounting().contains("estimatedCost"));
    auto partial = cn;
    partial.remove("estimatedCost"); partial.remove("reportedCost"); partial.remove("zeroTokensReported");
    partial.insert("outputTokens", 17); partial.insert("missingTokens", QJsonObject{{"input", true}});
    session->receive({{"type", "event"}, {"event", logEvent(3, "assistant/message", {{"usage", partial}})}});
    QVERIFY(!session->requestAccounting().contains("estimatedCost"));
    QVERIFY(!session->requestAccounting().value("usage").toMap().contains("inputTokens"));
    QCOMPARE(session->requestAccounting().value("usage").toMap().value("outputTokens").toLongLong(), 17);
    QVERIFY(!session->requestAccounting().value("usage").toMap().contains("totalTokens"));
    auto customRate = intlRate; customRate.insert("source", "custom:synthetic");
    customRate.insert("currency", "XXX");
    auto custom = sample(customRate, 0.125);
    const QJsonObject bill{{"amount", 0.5}, {"currency", "USD"}, {"source", "upstream"}};
    custom.insert("reportedCost", bill);
    session->receive({{"type", "event"}, {"event", logEvent(4, "assistant/message", {{"usage", custom}})}});
    const auto frozen = session->requestAccounting().value("estimatedCost").toMap();
    session->applyProjection("modelSelection", QJsonObject{{"provider", "unrelated"}, {"model", "new-model"}}, 4);
    QCOMPARE(session->requestAccounting().value("estimatedCost").toMap(), frozen);

    // Bounded cold history excludes the assistant record; whole-log stats retain its snapshot.
    const QJsonObject totals{{"XXX", 0.125}, {"CNY", 0}, {"USD", 0.5}, {"EUR", QJsonValue::Null}};
    auto malformedTotals = totals;
    malformedTotals.insert("USd", 12); malformedTotals.insert("CAD", -1); malformedTotals.insert("GBP", "2");
    auto cold = snapshot("cold", {logEvent(8, "turn/end", {{"turn", 1}})}, true);
    auto projections = cold.value("projections").toObject();
    auto values = projections.value("values").toObject();
    values.insert("sessionStats", QJsonObject{{"lastUsage", custom}, {"reportedTotals", malformedTotals}});
    projections.insert("values", values); cold.insert("projections", projections);
    auto *restored = engine.ensureSession(QStringLiteral("cold"));
    restored->acceptSnapshot(cold);
    QCOMPARE(restored->requestAccounting().value("estimatedCost").toMap(), frozen);
    QCOMPARE(frozen.value("currency").toString(), QStringLiteral("XXX"));
    QCOMPARE(restored->requestAccounting().value("reportedCost").toMap(), bill.toVariantMap());
    QCOMPARE(restored->requestAccounting().value("estimatedCost").toMap().value("perTokens").toLongLong(), qint64(1000000));
    QCOMPARE(restored->requestAccounting().value("estimatedCost").toMap().value("revision").toString(), QStringLiteral("fixture-intl"));
    QCOMPARE(restored->requestAccounting().value("provider").toString(), QStringLiteral("synthetic"));
    QVERIFY(!restored->requestAccounting().contains("seq"));
    QCOMPARE(restored->reportedTotals(), totals.toVariantMap());
    restored->receive({{"type", "event"}, {"event", logEvent(9, "assistant/message", {})}});
    QVERIFY(!restored->requestAccounting().contains("estimatedCost"));
    QVERIFY(!restored->requestAccounting().contains("reportedCost"));
    QCOMPARE(restored->reportedTotals(), totals.toVariantMap());

    const auto proof = qEnvironmentVariable("GXDE_ACCOUNTING_ARTIFACTS");
    if (!proof.isEmpty()) {
        QVERIFY(QDir().mkpath(proof));
        QQmlEngine qml;
        qml.rootContext()->setContextProperty(QStringLiteral("captureEngine"), &engine);
        qml.rootContext()->setContextProperty(QStringLiteral("captureSession"), restored);
        QQmlComponent component(&qml);
        component.setData(R"(
            import QtQuick
            import Gxde.Desktop 1.0
            ChatAccountingDialog {
                engine: captureEngine; session: captureSession; extensions: null
                frameWidth: 900; frameHeight: 900
            }
        )", QUrl());
        std::unique_ptr<QObject> dialog(component.create());
        QVERIFY2(dialog, qPrintable(component.errorString()));
        auto *window = qobject_cast<QQuickWindow *>(dialog.get());
        QVERIFY(window);
        QVERIFY(QMetaObject::invokeMethod(dialog.get(), "open"));
        QVERIFY(QTest::qWaitForWindowExposed(window, 1000));
        const auto containsLabel = [window](const QString &text) {
            const auto find = [&text](auto &&self, const QQuickItem *item) -> bool {
                if (item->isVisible() && item->property("text").toString() == text) return true;
                for (const auto *child : item->childItems()) if (self(self, child)) return true;
                return false;
            };
            return find(find, window->contentItem());
        };
        const QList<QPair<QString, QJsonObject>> scenes{{"cn-zero", cn}, {"intl-no-bill", intl}, {"custom", custom}, {"unknown", {}}};
        int seq = 10;
        for (const auto &scene : scenes) {
            restored->receive({{"type", "event"}, {"event", logEvent(seq++, "assistant/message", {{"usage", scene.second}})}});
            const auto estimate = scene.second.value("estimatedCost").toObject();
            const QString expected = estimate.isEmpty() ? QStringLiteral("费用估价：不可用（未记录完整用量或适用费率）")
                : QStringLiteral("最近一次%1：%2 %3").arg(scene.first == "custom" ? QStringLiteral("用户自定费率估价")
                    : QStringLiteral("公开参考费率估价"), QString::number(estimate.value("amount").toDouble()), estimate.value("currency").toString());
            QTRY_VERIFY2_WITH_TIMEOUT(containsLabel(expected), qPrintable(expected), 1000);
            const auto image = window->grabWindow();
            QVERIFY(!image.isNull());
            QVERIFY(image.save(proof + '/' + scene.first + ".png"));
        }
    }
}

void EngineTest::walletLateReplyCannotRestorePreviousAccount()
{
    HostPeer host; host.hold.insert("account/getBalance");
    QVERIFY(host.start());
    DshTransport transport; ChatEngine engine(&transport); transport.login(host.url());
    QTRY_VERIFY(engine.selectedSession() && engine.selectedSession()->ready());
    const auto grant = QJsonObject{{"status", "credential-stored"}};
    engine.queryWallet();
    QTRY_VERIFY(!host.stream("account/watch").isEmpty());
    const auto first = host.stream("account/watch"); host.item(first, grant);
    QTRY_COMPARE(host.count("account/getBalance"), 1);
    engine.selectSession("b");
    QTRY_VERIFY(engine.selectedSession()->ready());
    engine.queryWallet();
    QTRY_VERIFY(host.stream("account/watch") != first);
    host.item(host.stream("account/watch"), {{"status", "signed-out"}});
    QTRY_COMPARE(engine.wallet().value("state").toString(), QStringLiteral("signed-out"));
    QSignalSpy drained(transport.m_network, &QNetworkAccessManager::finished);
    host.release("account/getBalance", QJsonObject{{"status", "ready"}, {"value", QJsonArray{QJsonObject{{"currency", "USD"}, {"balance", "84"}}}}, {"bonusWallets", QJsonArray{}}});
    QTRY_VERIFY(!drained.isEmpty());
    QCOMPARE(engine.wallet(), QVariantMap({{"state", "signed-out"}}));
    QCOMPARE(host.count("account/getBalance"), 1);
}

void EngineTest::contextCapacityNeverBorrowsAnotherRoute()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    auto *session = engine.ensureSession(QStringLiteral("a"));
    const auto route = [](const char *provider) -> QJsonObject {
        return {{"provider", provider}, {"model", "same-id"}, {"contextWindow", 1000000}};
    };
    const auto usage = [](int seq, const char *provider, int input) {
        return logEvent(seq, "assistant/message", {{"message", QJsonObject{{"id", QString::number(seq)},
            {"source", QJsonObject{{"provider", provider}, {"model", "same-id"}}}}},
            {"usage", QJsonObject{{"inputTokens", input}, {"cacheReadTokens", 9}, {"cacheWriteTokens", 2}, {"outputTokens", 73}}}});
    };
    engine.setDeclaredWindows({{{QStringLiteral("declared"), QStringLiteral("same-id")}, 1000000}});
    session->acceptSnapshot(snapshot("a", {logEvent(0, "request/context", route("declared")), usage(1, "declared", 85)}));
    session->applyProjection("contextPressure", QJsonObject{{"pressureTokens", 96}, {"projectedTokens", 106}, {"contextWindow", 1000000}}, 1);
    const auto before = session->contextCapacity();
    QCOMPARE(before.value("window").toLongLong(), 1000000);
    QCOMPARE(before.value("reportedTokens").toLongLong(), 96);
    QCOMPARE(before.value("projectedTokens").toLongLong(), 106);
    const auto receive = [session](QJsonObject event) { session->receive({{"type", "event"}, {"event", event}}); };
    receive(logEvent(2, "model/selection", route("undisclosed")));
    QCOMPARE(session->contextCapacity(), before); // A selection is not a request.
    receive(logEvent(3, "request/context", route("undisclosed")));
    auto next = session->contextCapacity();
    QCOMPARE(next.value("provider").toString(), "undisclosed");
    QVERIFY(!next.contains("reportedTokens") && !next.contains("window"));
    receive(usage(4, "undisclosed", 72));
    next = session->contextCapacity();
    QCOMPARE(next.value("reportedTokens").toLongLong(), 83);
    QVERIFY(!next.contains("window") && !next.contains("projectedTokens"));
    session->applyProjection("contextPressure", QJsonObject{{"pressureTokens", 83}, {"projectedTokens", 94}, {"contextWindow", 1000000}}, 4);
    QCOMPARE(session->contextCapacity().value("projectedTokens").toLongLong(), 94);
    QVERIFY(!session->contextCapacity().contains("window"));
}

void EngineTest::pendingModelSelectionBlocksSubmission()
{
    HostPeer host;
    host.snapshots["a"] = modelSnapshot(QStringLiteral("a"), QStringLiteral("old-provider"), QStringLiteral("old-model"));
    host.hold.insert(QStringLiteral("session/selectModel"));
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy accepted(session, &ChatSession::sendAccepted), failed(session, &ChatSession::sendFailed);
    const auto text = QString::fromUtf8(fixtureData(QStringLiteral("text.txt")));
    const QByteArray file("original file held in the draft");
    const QVariantList attachments{authorizedFile(session, {{"name", "draft.bin"}, {"mime", "application/octet-stream"}, {"data", file}}), fixtureImage()};
    session->setModel(QStringLiteral("chosen-provider"), QStringLiteral("chosen-model"));
    const auto operation = session->m_modelChangeId;
    QVERIFY(!operation.isEmpty());
    // Rejection is synchronous and precedes all attachment preflight or network writes.
    QVERIFY(!session->send(text, attachments));
    QVERIFY(session->error().contains(QStringLiteral("模型正在切换")));
    auto missing = fixtureImage();
    missing.insert("url", QUrl::fromLocalFile(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/missing-original.png")));
    QVERIFY(!session->send(text, {missing}));
    QVERIFY(session->error().contains(QStringLiteral("模型正在切换")));
    QVERIFY(!session->error().contains(QStringLiteral("原件缺失")));
    QVERIFY(host.uploads.isEmpty());
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 0);
    session->setModel(QStringLiteral("second-provider"), QStringLiteral("second-model"));
    QCOMPARE(session->m_modelChangeId, operation);
    QTRY_COMPARE_WITH_TIMEOUT(host.count(QStringLiteral("session/selectModel")), 1, 1000);
    // A refresh cannot unlock an unresolved selection using the old route's snapshot.
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(session->ready(), 1000);
    QCOMPARE(session->model().value(QStringLiteral("provider")).toString(), QStringLiteral("old-provider"));
    QVERIFY(!session->send(text, attachments));
    QVERIFY(host.uploads.isEmpty());
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 0);
    QNetworkReply *selectionReply = nullptr;
    for (auto *reply : std::as_const(transport.m_replies))
        if (reply->url().path() == QStringLiteral("/api/session/selectModel")) selectionReply = reply;
    QVERIFY(selectionReply);
    QSignalSpy selectionFinished(selectionReply, &QNetworkReply::finished);
    host.release(QStringLiteral("session/selectModel"), QJsonObject{{"selected", QJsonObject{
        {"provider", "chosen-provider"}, {"model", "chosen-model"}}}});
    QTRY_COMPARE_WITH_TIMEOUT(selectionFinished.count(), 1, 1000);
    QVERIFY(session->m_modelChangeId.isEmpty());
    QCOMPARE(session->model().value(QStringLiteral("provider")).toString(), QStringLiteral("chosen-provider"));
    QCOMPARE(session->model().value(QStringLiteral("model")).toString(), QStringLiteral("chosen-model"));
    QCOMPARE(host.count(QStringLiteral("session/selectModel")), 1);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 0);
    QVERIFY(host.uploads.isEmpty());
    QCOMPARE(accepted.count(), 0);
    QCOMPARE(failed.count(), 0);
    // The original mixed draft leaves only on this new, explicit send.
    QVERIFY(session->send(text, attachments));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    const auto sent = host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject();
    QCOMPARE(sent.value("sessionId").toString(), QStringLiteral("a"));
    const auto content = sent.value("content").toArray();
    QCOMPARE(content.size(), 3);
    QCOMPARE(content.at(0).toObject().value("text").toString(), text);
    QCOMPARE(content.at(1).toObject(), QJsonObject({{"type", "file"}, {"receiptId", "receipt-1"}}));
    QCOMPARE(content.at(2).toObject().value("mediaType").toString(), QStringLiteral("image/png"));
    QCOMPARE(QByteArray::fromBase64(content.at(2).toObject().value("data").toString().toLatin1()), fixtureData(QStringLiteral("source.png")));
    QCOMPARE(host.uploads, QList<QByteArray>{file});
    QCOMPARE(host.uploadSessions, QStringList{QStringLiteral("a")});
}

void EngineTest::imageCapabilitiesUseExactSnapshotRoute()
{
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_models = {
        QVariantMap{{"provider", "other"}, {"id", "same-id"}, {"inputModalities", QVariantList{"text", "image"}}},
        QVariantMap{{"provider", "target"}, {"id", "same-id"}, {"name", "Vision capable"}, {"inputModalities", QVariantList{"text"}}},
        QVariantMap{{"provider", "target"}, {"id", "image-id"}, {"name", "Text only"}, {"inputModalities", QVariantList{"text", "image"}}},
        QVariantMap{{"provider", "target"}, {"id", "unknown"}, {"name", "Vision"}, {"description", "image support"}}};
    auto *session = engine.ensureSession(QStringLiteral("a"));
    engine.m_selected = QStringLiteral("a");
    session->acceptSnapshot(modelSnapshot(QStringLiteral("a"), QStringLiteral("target"), QStringLiteral("same-id")));
    QVERIFY(session->ready());
    QCOMPARE(session->imageInputCapability(), QStringLiteral("unsupported"));
    QVERIFY(!session->send(QStringLiteral("Do not send a partial prompt"), {fixtureImage()}));
    QVERIFY(session->error().contains(QStringLiteral("不支持图像")));
    const auto selection = [](const QString &id) {
        return QJsonObject{{"next", QJsonObject{{"provider", "target"}, {"model", id}}},
                           {"lastUsed", QJsonObject{{"provider", "other"}, {"model", "same-id"}}}};
    };
    session->applyProjection(QStringLiteral("modelSelection"), selection(QStringLiteral("image-id")), 1);
    QCOMPARE(session->imageInputCapability(), QStringLiteral("supported"));
    session->applyProjection(QStringLiteral("modelSelection"), selection(QStringLiteral("unknown")), 2);
    QCOMPARE(session->imageInputCapability(), QStringLiteral("unknown"));
    session->applyProjection(QStringLiteral("modelSelection"), selection(QStringLiteral("missing")), 3);
    QCOMPARE(session->imageInputCapability(), QStringLiteral("unknown"));
    session->applyProjection(QStringLiteral("modelSelection"), QJsonObject{{"next", QJsonValue()},
        {"lastUsed", QJsonObject{{"provider", "other"}, {"model", "same-id"}}}}, 4);
    QCOMPARE(session->imageInputCapability(), QStringLiteral("unknown"));
    session->beginFollow();
    QVERIFY(!session->send(QStringLiteral("Wait for snapshot"), {fixtureImage()}));
    QVERIFY(!session->sending());
}

void EngineTest::imagePromptIsAtomicAndLossless()
{
    const auto png = fixtureData(QStringLiteral("source.png"));
    const auto textBytes = fixtureData(QStringLiteral("text.txt"));
    const auto attachment = fixtureImage();
    QCOMPARE(png.size(), 170);
    QCOMPARE(textBytes.size(), 66);
    QCOMPARE(QCryptographicHash::hash(png, QCryptographicHash::Sha256).toHex(), attachment.value("sha256").toByteArray());
    const auto text = QString::fromUtf8(textBytes);
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QCOMPARE(session->imageInputCapability(), QStringLiteral("unknown"));
    QSignalSpy accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send(text, {attachment}));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    const auto request = host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject();
    QCOMPARE(request.value("sessionId").toString(), QStringLiteral("a"));
    const auto content = request.value("content").toArray();
    QCOMPARE(content.size(), 2);
    QCOMPARE(content.at(0).toObject().value("text").toString().toUtf8(), textBytes);
    QCOMPARE(content.at(1).toObject().value("type").toString(), QStringLiteral("image"));
    QCOMPARE(content.at(1).toObject().value("mediaType").toString(), attachment.value("mime").toString());
    QCOMPARE(QByteArray::fromBase64(content.at(1).toObject().value("data").toString().toLatin1()), png);
    QVERIFY(host.uploads.isEmpty());
    const auto file = authorizedFile(session, {{"name", "first.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("local-only")}});
    auto missing = attachment;
    missing.insert("url", QUrl::fromLocalFile(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/no-such-original.png")));
    missing.insert("sourceUrl", attachment.value("url"));
    QVERIFY(!session->send(text, {file, missing}));
    QVERIFY(session->error().contains(QStringLiteral("原件缺失")));
    auto unsupported = attachment;
    unsupported.insert("mime", QStringLiteral("image/svg+xml"));
    QVERIFY(!session->send(text, {file, unsupported}));
    QVERIFY(session->error().contains(QStringLiteral("不会改作普通文件")));
    const QVariantMap corrupt{{"name", "corrupt.png"}, {"mime", "image/png"}, {"data", png.left(50)}};
    QVERIFY(!session->send(text, {file, corrupt}));
    QVERIFY(session->error().contains(QStringLiteral("损坏")));
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    QVERIFY(host.uploads.isEmpty());
    QCOMPARE(accepted.count(), 1);
    engine.selectSession(QStringLiteral("b"));
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    QVERIFY(!session->send(text, {attachment}));
    QVERIFY(session->error().contains(QStringLiteral("目标会话已改变")));
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    QVERIFY(host.uploads.isEmpty());
}

void EngineTest::imagePreparationStopsOnTargetChange()
{
    HostPeer host;
    host.holdUploads = true;
    host.snapshots["a"] = modelSnapshot(QStringLiteral("a"), QStringLiteral("provider-a"), QStringLiteral("model-a"));
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *a = engine.selectedSession();
    QSignalSpy failed(a, &ChatSession::sendFailed);
    const QVariantList attachments{authorizedFile(a, {{"name", "first.bin"}, {"mime", "application/octet-stream"},
                                             {"data", QByteArray("file stays in a")}}), fixtureImage()};
    const auto text = QString::fromUtf8(fixtureData(QStringLiteral("text.txt")));
    QVERIFY(a->send(text, attachments));
    QTRY_COMPARE_WITH_TIMEOUT(host.uploads.size(), 1, 1000);
    engine.selectSession(QStringLiteral("b"));
    QCOMPARE(failed.count(), 1);
    host.releaseUploads();
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    auto *b = engine.selectedSession();
    QSignalSpy acceptedB(b, &ChatSession::sendAccepted);
    QVERIFY(b->send(QStringLiteral("Only this explicit text belongs to b")));
    QTRY_COMPARE_WITH_TIMEOUT(acceptedB.count(), 1, 1000);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    QCOMPARE(host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("sessionId").toString(), QStringLiteral("b"));
    QCOMPARE(host.uploadSessions, QStringList{QStringLiteral("a")});
    QVERIFY(a->m_imagePrompts.isEmpty());
    engine.selectSession(QStringLiteral("a"));
    host.holdUploads = true;
    QVERIFY(a->send(text, attachments));
    QTRY_COMPARE_WITH_TIMEOUT(host.uploads.size(), 2, 1000);
    host.item(host.stream(QStringLiteral("session/control")), {{"type", "projection"}, {"sessionId", "a"}, {"seq", 1},
        {"key", "modelSelection"}, {"value", QJsonObject{{"next", QJsonObject{{"provider", "provider-b"}, {"model", "model-a"}}}}}});
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 2, 1000);
    QVERIFY(a->error().contains(QStringLiteral("模型已改变")));
    host.releaseUploads();
    QSignalSpy acceptedA(a, &ChatSession::sendAccepted);
    QVERIFY(a->send(QStringLiteral("Explicit text after checking new model")));
    QTRY_COMPARE_WITH_TIMEOUT(acceptedA.count(), 1, 1000);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 2);
    QCOMPARE(host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("content").toArray().size(), 1);
    QVERIFY(a->m_imagePrompts.isEmpty());
}

void EngineTest::imagePreparationStopsOnReconnect()
{
    HostPeer host;
    host.holdUploads = true;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy failed(session, &ChatSession::sendFailed), accepted(session, &ChatSession::sendAccepted);
    QVERIFY(session->send(QString::fromUtf8(fixtureData(QStringLiteral("text.txt"))),
        {authorizedFile(session, {{"name", "first.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("held")}}), fixtureImage()}));
    QTRY_COMPARE_WITH_TIMEOUT(host.uploads.size(), 1, 1000);
    host.drop();
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QTRY_VERIFY_WITH_TIMEOUT(host.connections >= 2 && session->ready(), 3000);
    host.releaseUploads();
    QVERIFY(session->send(QStringLiteral("Explicit text after fresh snapshot")));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    QCOMPARE(host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("content").toArray(),
             QJsonArray({QJsonObject{{"type", "text"}, {"text", "Explicit text after fresh snapshot"}}}));
    QVERIFY(session->m_imagePrompts.isEmpty());
}

void EngineTest::imageAdmissionRejectionRetainsContent()
{
    HostPeer host;
    host.errors["session/prompt"] = {{"code", "session/attachment-invalid"}, {"message", "Model rejects image input"},
                                    {"details", QJsonObject{{"reason", "MODEL_DOES_NOT_SUPPORT_IMAGES"}}}};
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy failed(session, &ChatSession::sendFailed), accepted(session, &ChatSession::sendAccepted);
    QSignalSpy started(session, &ChatSession::sendStarted);
    const auto text = QString::fromUtf8(fixtureData(QStringLiteral("text.txt")));
    const QVariantList attachments{fixtureImage()};
    QVERIFY(session->send(text, attachments));
    QCOMPARE(started.count(), 1);
    const auto requestId = started.first().first().toString();
    QVERIFY(!requestId.isEmpty());
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    QCOMPARE(accepted.count(), 0);
    QVERIFY(failed.at(0).at(1).toString().contains(QStringLiteral("MODEL_DOES_NOT_SUPPORT_IMAGES")));
    QVERIFY(session->error().contains(QStringLiteral("不支持图像")));
    QCOMPARE(host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("requestId").toString(), requestId);
    QCOMPARE(failed.first().at(0).toString(), requestId);
    QCOMPARE(session->errorRequestId(), requestId);
    const QVariantMap details = failed.first().at(2).toMap();
    QCOMPARE(details.value("code").toString(), QStringLiteral("session/attachment-invalid"));
    QCOMPARE(details.value("reason").toString(), QStringLiteral("MODEL_DOES_NOT_SUPPORT_IMAGES"));
    const auto sameDiagnostic = session->error();
    engine.fail(session->sessionId(), sameDiagnostic);
    QCOMPARE(session->error(), sameDiagnostic);
    QVERIFY(session->errorRequestId().isEmpty());
    QVERIFY(host.uploads.isEmpty());
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 1);
    host.errors.clear();
    QVERIFY(session->send(text, attachments));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QCOMPARE(started.count(), 2);
    QCOMPARE(accepted.first().first(), started.last().first());
    QVERIFY(session->errorRequestId().isEmpty());
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 2);
    const auto content = host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("content").toArray();
    QCOMPARE(content.at(0).toObject().value("text").toString(), text);
    QCOMPARE(QByteArray::fromBase64(content.at(1).toObject().value("data").toString().toLatin1()), fixtureData(QStringLiteral("source.png")));
    QVERIFY(failed.at(0).at(0).toString() != accepted.at(0).at(0).toString());
}

void EngineTest::imageTurnFailureIsRequestCorrelated()
{
    HostPeer host;
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *a = engine.selectedSession();
    QSignalSpy acceptedA(a, &ChatSession::sendAccepted), recoveredA(a, &ChatSession::imagePromptFailed);
    const auto text = QString::fromUtf8(fixtureData(QStringLiteral("text.txt")));
    QVERIFY(a->send(text, {fixtureImage()}));
    QTRY_COMPARE_WITH_TIMEOUT(acceptedA.count(), 1, 1000);
    const auto requestA = acceptedA.at(0).at(0).toString();
    engine.selectSession(QStringLiteral("b"));
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession()->ready(), 1000);
    auto *b = engine.selectedSession();
    QSignalSpy acceptedB(b, &ChatSession::sendAccepted), recoveredB(b, &ChatSession::imagePromptFailed);
    QVERIFY(b->send(text, {fixtureImage()}));
    QTRY_COMPARE_WITH_TIMEOUT(acceptedB.count(), 1, 1000);
    const auto requestB = acceptedB.at(0).at(0).toString();
    const QJsonObject reason{{"kind", "error"}, {"error", QJsonObject{{"code", "BAD_REQUEST"}, {"message", "provider rejected the image"}}}};
    host.event({{"type", "emit"}, {"event", "api-session/error"}, {"args", QJsonArray{"b", "uncorrelated failure"}}});
    host.durable(QStringLiteral("b"), logEvent(0, "turn/start", {{"turn", 1}}));
    host.durable(QStringLiteral("b"), logEvent(1, "user/message", imageEcho(QStringLiteral("foreign"), requestA)));
    host.durable(QStringLiteral("b"), logEvent(2, "turn/end", {{"turn", 1}, {"reason", reason}}));
    QTRY_COMPARE_WITH_TIMEOUT(b->m_cursor, 2, 1000);
    QCOMPARE(recoveredA.count(), 0);
    QCOMPARE(recoveredB.count(), 0);
    host.durable(QStringLiteral("a"), logEvent(0, "turn/start", {{"turn", 1}}));
    host.durable(QStringLiteral("a"), logEvent(1, "user/message", imageEcho(QStringLiteral("a-image"), requestA)));
    QTRY_COMPARE_WITH_TIMEOUT(a->m_cursor, 1, 1000);
    host.drop();
    host.durable(QStringLiteral("a"), logEvent(2, "turn/end", {{"turn", 1}, {"reason", reason}}));
    QTRY_VERIFY_WITH_TIMEOUT(host.connections >= 2 && a->ready() && b->ready(), 3000);
    QTRY_COMPARE_WITH_TIMEOUT(recoveredA.count(), 1, 1000);
    QCOMPARE(recoveredA.at(0).at(0).toString(), requestA);
    QVERIFY(recoveredA.at(0).at(1).toString().contains(QStringLiteral("BAD_REQUEST")));
    QVERIFY(recoveredA.at(0).at(1).toString().contains(QStringLiteral("provider rejected the image")));
    QCOMPARE(recoveredA.at(0).at(2).toString(), text);
    const auto originals = recoveredA.at(0).at(3).toList();
    QCOMPARE(originals.size(), 1);
    QCOMPARE(originals.at(0).toMap().value("data").toByteArray(), fixtureData(QStringLiteral("source.png")));
    QCOMPARE(originals.at(0).toMap().value("mime").toString(), QStringLiteral("image/png"));
    QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    QCOMPARE(recoveredB.count(), 0);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 2);
    host.durable(QStringLiteral("b"), logEvent(3, "turn/start", {{"turn", 2}}));
    host.durable(QStringLiteral("b"), logEvent(4, "user/message", imageEcho(QStringLiteral("b-image"), requestB)));
    host.durable(QStringLiteral("b"), logEvent(5, "turn/end", {{"turn", 2}, {"reason", QJsonObject{{"kind", "completed"}}}}));
    QTRY_COMPARE_WITH_TIMEOUT(b->m_cursor, 5, 1000);
    QVERIFY(b->m_imagePrompts.isEmpty());
    engine.refresh();
    QTRY_VERIFY_WITH_TIMEOUT(a->ready() && b->ready(), 1000);
    QCOMPARE(recoveredA.count(), 1);
    QCOMPARE(recoveredB.count(), 0);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 2);
    host.durable(QStringLiteral("b"), logEvent(6, "turn/start", {{"turn", 3}}));
    host.durable(QStringLiteral("b"), logEvent(7, "turn/end", {{"turn", 3}, {"reason", reason}}));
    QTRY_COMPARE_WITH_TIMEOUT(b->m_cursor, 7, 1000);
    QCOMPARE(recoveredB.count(), 0); // A later independent failure cannot revive a completed prompt.
    engine.selectSession(QStringLiteral("a"));
    QVERIFY(a->send(text, {fixtureImage()}));
    QTRY_COMPARE_WITH_TIMEOUT(acceptedA.count(), 2, 1000);
    const auto resettingRequest = acceptedA.at(1).at(0).toString();
    transport.logout();
    QCOMPARE(recoveredA.count(), 2);
    QCOMPARE(recoveredA.at(1).at(0).toString(), resettingRequest);
    QCOMPARE(recoveredA.at(1).at(2).toString(), text);
    QCOMPARE(recoveredA.at(1).at(3).toList().at(0).toMap().value("data").toByteArray(), fixtureData(QStringLiteral("source.png")));
    QCOMPARE(engine.rowCount(), 0);
    QCOMPARE(host.count(QStringLiteral("session/prompt")), 3);
}

void EngineTest::imageTurnFailureBeforeAdmission()
{
    HostPeer host;
    host.hold.insert(QStringLiteral("session/prompt"));
    QVERIFY(host.start());
    DshTransport transport;
    ChatEngine engine(&transport);
    transport.login(host.url());
    QTRY_VERIFY_WITH_TIMEOUT(engine.selectedSession() && engine.selectedSession()->ready(), 1000);
    auto *session = engine.selectedSession();
    QSignalSpy accepted(session, &ChatSession::sendAccepted), failed(session, &ChatSession::sendFailed),
               recovered(session, &ChatSession::imagePromptFailed);
    QVERIFY(session->send(QString::fromUtf8(fixtureData(QStringLiteral("text.txt"))), {fixtureImage()}));
    QTRY_COMPARE_WITH_TIMEOUT(host.count(QStringLiteral("session/prompt")), 1, 1000);
    const auto id = host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("requestId").toString();
    host.durable(QStringLiteral("a"), logEvent(0, "turn/start", {{"turn", 1}}));
    host.durable(QStringLiteral("a"), logEvent(1, "user/message", imageEcho(QStringLiteral("fast-image"), id)));
    host.durable(QStringLiteral("a"), logEvent(2, "turn/end", {{"turn", 1},
        {"reason", QJsonObject{{"kind", "error"}, {"error", QJsonObject{{"code", "BAD_REQUEST"}, {"message", "image refused"}}}}}}));
    QTRY_COMPARE_WITH_TIMEOUT(session->m_cursor, 2, 1000);
    QCOMPARE(accepted.count(), 0);
    QTRY_COMPARE_WITH_TIMEOUT(failed.count(), 1, 1000);
    host.release(QStringLiteral("session/prompt"));
    QCOMPARE(failed.at(0).at(0).toString(), id);
    QVERIFY(failed.at(0).at(1).toString().contains(QStringLiteral("BAD_REQUEST")));
    QCOMPARE(accepted.count(), 0);
    QCOMPARE(recovered.count(), 0);
    QVERIFY(!session->sending());
    host.hold.remove(QStringLiteral("session/prompt"));
    QVERIFY(session->send(QStringLiteral("Explicit retry after known provider refusal")));
    QTRY_COMPARE_WITH_TIMEOUT(accepted.count(), 1, 1000);
    QVERIFY(accepted.at(0).at(0).toString() != id);
    QCOMPARE(accepted.at(0).at(0).toString(), host.lastArgs(QStringLiteral("session/prompt")).value("request").toObject().value("requestId").toString());
    QCOMPARE(failed.count(), 1);
}

void EngineTest::publicContractFrames()
{
    QFile file(QStringLiteral(GXDE_CONTRACTS_DIR "/protocol/samples.json"));
    QVERIFY2(file.open(QIODevice::ReadOnly), qPrintable(file.errorString()));
    const auto root = QJsonDocument::fromJson(file.readAll()).object();
    const auto cases = root.value("cases").toObject();
    DshTransport transport;
    ChatEngine engine(&transport);
    engine.m_connected = true;
    engine.m_epoch = 1;
    ChatSession *captured = nullptr;
    QString previousStream;
    for (const auto &name : {QStringLiteral("session-follow"), QStringLiteral("session-follow-reconnect")}) {
        const auto frames = cases.value(name).toObject().value("frames").toArray();
        QVERIFY2(!frames.isEmpty(), qPrintable(name));
        int snapshots = 0;
        for (const auto &value : frames) {
            const auto frame = value.toObject();
            const auto type = frame.value("type").toString();
            const auto streamId = frame.value("streamId").toString();
            if (type == "open") {
                QCOMPARE(frame.value("endpoint").toString(), QStringLiteral("session/follow"));
                const auto address = frame.value("payload").toObject().value("args").toObject().value("request").toObject().value("address").toObject();
                QCOMPARE(address.value("kind").toString(), QStringLiteral("session"));
                const auto sessionId = address.value("sessionId").toString();
                QVERIFY(!sessionId.isEmpty());
                auto *session = engine.ensureSession(sessionId);
                if (captured) QCOMPARE(session, captured);
                captured = session;
                QVERIFY(streamId != previousStream);
                previousStream = streamId;
                captured->beginFollow();
                captured->m_followId = streamId;
                engine.m_streams.insert(streamId, {QStringLiteral("session/follow"), captured, {}});
            } else if (type == "cancel") {
                engine.cancelStream(streamId);
            } else {
                QVERIFY(captured);
                engine.receiveFrame(QString::fromUtf8(QJsonDocument(frame).toJson(QJsonDocument::Compact)));
                const auto item = frame.value("value").toObject();
                if (item.value("type") == QStringLiteral("snapshot")) {
                    ++snapshots;
                    QVERIFY2(captured->ready(), qPrintable(captured->error()));
                    QCOMPARE(captured->m_cursor, item.value("cursor").toInt());
                    QCOMPARE(captured->title(), item.value("projections").toObject().value("values").toObject().value("title").toString());
                    QCOMPARE(captured->permissions().value("currentValue").toString(), item.value("projections").toObject().value("values").toObject().value("permissions").toObject().value("currentValue").toString());
                    // These actual captures contain settings/title records only:
                    // passive follow must not invent a prompt or assistant turn.
                    QCOMPARE(captured->messages()->count(), 0);
                    QVERIFY(!captured->running());
                }
            }
        }
        QCOMPARE(snapshots, 1);
    }
    for (const auto &name : {QStringLiteral("approval-stale"), QStringLiteral("question-stale")}) {
        const auto staleFrames = root.value("cases").toObject().value(name).toObject().value("frames").toArray();
        QVERIFY2(staleFrames.size() >= 2, qPrintable(name));
        QString eventId, sessionId;
        for (const auto &value : staleFrames) {
            const auto frame = value.toObject();
            const auto event = frame.value("value").toObject();
            engine.m_eventsId = frame.value("streamId").toString();
            if (event.value("type") == QStringLiteral("waterfall")) {
                eventId = event.value("eventId").toString();
                sessionId = event.value("agentId").toString();
            }
            engine.receiveFrame(QString::fromUtf8(QJsonDocument(frame).toJson(QJsonDocument::Compact)));
        }
        auto *session = engine.m_sessions.value(sessionId);
        QVERIFY(session);
        QVERIFY(!eventId.isEmpty());
        QCOMPARE(card(session, eventId).value("state").toString(), QStringLiteral("resolved"));
        session->m_ready = true;
        QVERIFY(!replyApproval(session, eventId, QStringLiteral("allow")));
        QVERIFY(!session->answerQuestion(eventId, answer()));
    }
}

QTEST_MAIN(EngineTest)
#include "tst_engine.moc"
