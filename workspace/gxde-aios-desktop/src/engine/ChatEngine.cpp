#include "ChatEngine.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QLocale>
#include <QPersistentModelIndex>
#include <QRegularExpression>
#include <QJsonDocument>
#include <QJsonParseError>
#include <QRandomGenerator>
#include <QUuid>
#include <algorithm>
#include <limits>
#include <utility>

namespace {
QString uuid() { return QUuid::createUuid().toString(QUuid::WithoutBraces); }
QJsonObject request(const QJsonObject &value) { return {{"request", value}}; }
QString remoteError(const QJsonObject &error)
{
    const auto code = error.value("code").toString();
    const auto message = error.value("message").toString();
    return code.isEmpty() ? message : code + QStringLiteral(": ") + message;
}
bool transient(const QJsonObject &error)
{
    return error.value("code") == QStringLiteral("gateway/internal")
        || error.value("details").toObject().value("retryable").toBool();
}
QString userText(const QJsonObject &message)
{
    QString text;
    for (const auto &part : message.value("content").toArray()) {
        const auto block = part.toObject();
        if (block.value("type") == QStringLiteral("text")) text += block.value("text").toString();
    }
    return text;
}
}

ChatEngine::ChatEngine(DshTransport *transport, QObject *parent)
    : QAbstractListModel(parent), m_transport(transport)
{
    Q_ASSERT(transport);
    m_reconnect.setSingleShot(true);
    m_handshake.setSingleShot(true);
    m_reconcile.setSingleShot(true);
    m_heartbeat.setInterval(10000);
    m_pongTimeout.setSingleShot(true);
    connect(&m_heartbeat, &QTimer::timeout, this, [this] {
        if (m_connected && m_socket && !m_pongTimeout.isActive()) {
            m_socket->ping(QByteArray::number(m_epoch));
            m_pongTimeout.start(10000);
        }
    });
    connect(&m_pongTimeout, &QTimer::timeout, this, [this] {
        loseSocket(tr("Host heartbeat timed out; reconnecting."));
    });
    connect(&m_reconnect, &QTimer::timeout, this, &ChatEngine::connectHost);
    connect(&m_handshake, &QTimer::timeout, this, [this] {
        loseSocket(tr("Host did not complete the event-stream handshake."));
    });
    connect(&m_reconcile, &QTimer::timeout, this, [this] {
        for (auto *session : std::as_const(m_order)) session->reconcileRequests();
    });
    connect(transport, &DshTransport::hostReset, this, &ChatEngine::resetHost);
    connect(transport, &DshTransport::authReady, this, [this] {
        m_retryAttempt = 0;
        m_reconnect.stop();
        if (m_socket) loseSocket({}, false);
        connectHost();
    });
    connect(transport, &DshTransport::authenticatedChanged, this, [this] {
        if (!m_transport->authenticated()) resetHost();
    });
    if (transport->authenticated()) QTimer::singleShot(0, this, &ChatEngine::connectHost);
}

ChatEngine::~ChatEngine()
{
    m_resetting = true;
    if (m_socket) {
        m_socket->disconnect(this);
        m_socket->abort();
    }
}

int ChatEngine::rowCount(const QModelIndex &parent) const
{
    return parent.isValid() ? 0 : int(m_order.size());
}

bool ChatEngine::hasActiveTurn() const
{
    return std::any_of(m_order.cbegin(), m_order.cend(), [](const ChatSession *session) {
        return session->running() || session->sending();
    });
}

QHash<int, QByteArray> ChatEngine::roleNames() const
{
    return {{SessionIdRole, "sessionId"}, {TitleRole, "title"}, {WorkspaceIdRole, "workspaceId"},
            {CwdRole, "cwd"}, {RunningRole, "running"}, {UnreadRole, "unread"},
            {StatusRole, "status"}, {SessionRole, "session"}, {ArchivedRole, "archived"},
            {ManualRankRole, "manualRank"}, {OrderMovableRole, "orderMovable"}, {UpdatedAtMsRole, "updatedAtMs"},
            {PinnedRole, "pinned"}, {PinRankRole, "pinRank"}, {PinnableRole, "pinnable"}};
}

QVariant ChatEngine::data(const QModelIndex &index, int role) const
{
    if (!index.isValid() || index.row() < 0 || index.row() >= m_order.size()) return {};
    const auto *session = m_order.at(index.row());
    switch (role) {
    case SessionIdRole: return session->sessionId();
    case TitleRole: return session->title();
    case WorkspaceIdRole: return session->workspaceId();
    case CwdRole: return session->cwd();
    case RunningRole: return session->running();
    case UnreadRole: return session->m_unread;
    case StatusRole: return session->status();
    case SessionRole: return QVariant::fromValue(const_cast<ChatSession *>(session));
    case ArchivedRole: return session->m_archived;
    case ManualRankRole: return session->m_manualRank;
    case OrderMovableRole: return session->m_orderMovable;
    case UpdatedAtMsRole: return session->updatedAtMs();
    case PinnedRole: return session->m_pinRank >= 0;
    case PinRankRole: return session->m_pinRank < 0 ? std::numeric_limits<int>::max() : session->m_pinRank;
    case PinnableRole: return session->m_pinnable;
    default: return {};
    }
}

QString ChatEngine::draftScope() const
{
    if (!m_transport->authenticated()) return {};
    auto origin = m_transport->origin();
    origin.setPort(origin.port(origin.scheme() == QStringLiteral("https") ? 443 : 80));
    return origin.adjusted(QUrl::NormalizePathSegments | QUrl::StripTrailingSlash).toString(QUrl::FullyEncoded);
}

bool ChatEngine::hasVerifiedSession(const QString &id) const
{
    return m_connected && m_transport->authenticated() && m_versionInventoryReady && m_versionInventory.contains(id);
}

void ChatEngine::setSelectedWorkspaceId(const QString &id)
{
    if (m_selectedWorkspace == id) return;
    m_selectedWorkspace = id;
    emit changed();
}

ChatSession *ChatEngine::ensureSession(const QString &id)
{
    if (id.isEmpty()) return nullptr;
    if (auto *known = m_sessions.value(id)) return known;
    auto *session = new ChatSession(id, this);
    const int row = rowCount();
    beginInsertRows({}, row, row);
    m_sessions.insert(id, session);
    m_order.append(session);
    endInsertRows();
    connect(session, &ChatSession::changed, this, [this, session] {
        const int row = int(m_order.indexOf(session));
        if (row >= 0) emit dataChanged(index(row), index(row));
    });
    return session;
}

void ChatEngine::removeSession(const QString &id)
{
    auto *session = m_sessions.value(id);
    m_pendingVersions.remove(id);
    m_sessionPinRequests.remove(id);
    if (m_versionInventory.remove(id)) notifyVersionHistory();
    if (!session) {
        emit sessionRemoved(id);
        return;
    }
    cancelStream(session->m_followId);
    for (const auto &pending : std::as_const(session->m_requests)) cancelStream(pending.waitStream);
    session->lost(tr("Session removed by host."));
    session->recoverImagePrompts(tr("原会话已移除，图文处理结果未知。如需重发，请选好目标会话，核对原图和文字后手动发送。"));
    const int row = int(m_order.indexOf(session));
    beginRemoveRows({}, row, row);
    m_order.removeAt(row);
    m_sessions.remove(id);
    endRemoveRows();
    if (m_selected == id) {
        m_selected.clear();
        cancelMessageVersionOpen();
        m_currentVersion = {};
        notifyVersionHistory();
        emit selectedSessionChanged();
    }
    emit sessionRemoved(id);
    session->deleteLater();
}

void ChatEngine::selectSession(const QString &id)
{
    setSelectedSession(id, true);
}

void ChatEngine::setChatViewActive(bool active)
{
    if (m_chatViewActive == active) return;
    m_chatViewActive = active;
    if (auto *session = selectedSession()) {
        if (!active) {
            session->abandonPreparation();
            ++session->m_approvalIntent;
        }
        if (active) session->reconcileChildren();
        else session->stopChildren();
        session->updateWaitClaims(active);
        emit session->changed();
    }
}

void ChatEngine::setSelectedSession(const QString &id, bool explicitSelection)
{
    if (!id.isEmpty() && !m_sessions.contains(id)) {
        fail(id, tr("The selected session is not in the host session list."));
        return;
    }
    MessageVersionRef restore;
    if (explicitSelection) {
        ++m_selectionGeneration;
        if (!m_connected) m_deferredVersionSelection = true;
        restore = m_restoreVersion;
        cancelMessageVersionOpen();
        const auto saved = m_versionIndex.selected();
        if (m_versionIndexReady && !saved.sessionId.isEmpty() && saved.sessionId != id) {
            QString error;
            if (!m_versionIndex.select({}, &error)) versionIndexFailed(error);
        }
    }
    if (m_currentVersion.sessionId != id) {
        m_currentVersion = {};
        notifyVersionHistory();
    }
    const bool different = m_selected != id;
    if (different) clearWallet();
    auto *previous = selectedSession();
    if (different && previous) {
        previous->abandonPreparation();
        previous->updateWaitClaims(false);
        previous->stopChildren();
        ++previous->m_approvalIntent;
    }
    m_selected = id;
    if (different && previous) emit previous->changed();
    if (auto *session = selectedSession()) {
        session->m_unread = false;
        emit session->changed();
        watch(session);
        session->reconcileChildren();
        session->updateWaitClaims(true);
    }
    if (different) emit selectedSessionChanged();
    if (explicitSelection && restore.sessionId == id && m_versionInventory.contains(id))
        readMessageVersion(restore, true);
}

void ChatEngine::selectFirstSession()
{
    if (!m_selected.isEmpty() || m_versionReadPending) return;
    for (auto *session : std::as_const(m_order)) {
        if (!session->m_archived) { setSelectedSession(session->sessionId(), false); break; }
    }
}

void ChatEngine::notifyVersionHistory()
{
    ++m_versionHistoryRevision;
    emit versionHistoryChanged();
}

void ChatEngine::versionIndexFailed(const QString &error)
{
    emit versionNavigationFailed(tr("Message version receipts could not be accessed: %1.").arg(error));
}

void ChatEngine::cancelMessageVersionOpen()
{
    ++m_versionReadGeneration;
    m_versionReadPending = false;
    m_restoreVersion = {};
}

void ChatEngine::resetVersionHistory()
{
    cancelMessageVersionOpen();
    m_pendingVersions.clear();
    m_currentVersion = {};
    m_versionInventory.clear();
    m_unavailableVersions.clear();
    m_versionInventoryReady = false;
    m_versionIndexReady = false;
    m_versionAuthority.clear();
    // reset only retires the in-memory authority; the selected receipt survives disconnect.
    m_versionIndex.reset();
    notifyVersionHistory();
}

void ChatEngine::openVersionIndex()
{
    if (!m_transport->authenticated()) return;
    QString error;
    m_versionIndexReady = m_versionIndex.open(m_transport->origin(), &error);
    if (!m_versionIndexReady) { versionIndexFailed(error); return; }
    m_versionAuthority = m_transport->origin();
    m_restoreVersion = m_versionIndex.selected();
    if (m_deferredVersionSelection) {
        m_deferredVersionSelection = false;
        if (m_restoreVersion.sessionId != m_selected) {
            m_restoreVersion = {};
            if (!m_versionIndex.select({}, &error)) versionIndexFailed(error);
        }
    }
    notifyVersionHistory();
}

QVariantList ChatEngine::versionsForMessage(const QString &sessionId, const QString &messageId) const
{
    if (!m_connected || !m_transport->authenticated() || !m_versionIndexReady
        || m_versionAuthority != m_transport->origin()) return {};
    auto family = m_versionIndex.family(sessionId, messageId);
    for (auto &entry : family) {
        auto node = entry.toMap();
        const auto id = node.value(QStringLiteral("sessionId")).toString();
        const auto message = node.value(QStringLiteral("messageId")).toString();
        node.insert(QStringLiteral("available"), m_versionInventoryReady && m_versionInventory.contains(id)
                    && !m_unavailableVersions.contains({id, message}));
        entry = std::move(node);
    }
    return family;
}

void ChatEngine::openMessageVersion(const QString &sessionId, const QString &messageId, quint64 connectionEpoch)
{
    cancelMessageVersionOpen();
    if (!m_connected || !m_transport->authenticated() || connectionEpoch != m_epoch
        || !m_versionIndexReady || m_versionAuthority != m_transport->origin()) {
        emit versionNavigationFailed(tr("The message version belongs to an unavailable connection."));
        return;
    }
    if (!m_versionInventoryReady || !m_versionInventory.contains(sessionId)) {
        emit versionNavigationFailed(tr("This message version is not in the current host inventory."));
        return;
    }
    const auto family = m_versionIndex.family(sessionId, messageId);
    for (const auto &entry : family) {
        const auto node = entry.toMap();
        if (node.value(QStringLiteral("sessionId")).toString() == sessionId
            && node.value(QStringLiteral("messageId")).toString() == messageId) {
            readMessageVersion({sessionId, messageId, node.value(QStringLiteral("seq")).toInt()});
            return;
        }
    }
    emit versionNavigationFailed(tr("No explicitly observed edit receipt identifies this message version."));
}

void ChatEngine::readMessageVersion(const MessageVersionRef &node, bool restoring)
{
    const auto generation = ++m_versionReadGeneration;
    m_versionReadPending = true;
    const auto authority = m_versionAuthority;
    const QJsonObject address{{"kind", "session"}, {"sessionId", node.sessionId}};
    call(QStringLiteral("session/events"), request({{"address", address}, {"throughSeq", node.seq}, {"maxMessages", 1}}), this,
         [this, node, generation, authority, restoring](QJsonValue value, const QString &error) {
        if (generation != m_versionReadGeneration || authority != m_versionAuthority
            || !m_transport->authenticated() || authority != m_transport->origin()) return;
        m_versionReadPending = false;
        const auto reject = [this, &node, generation, restoring](const QString &reason) {
            m_unavailableVersions.insert({node.sessionId, node.messageId});
            notifyVersionHistory();
            emit versionNavigationFailed(reason);
            if (restoring && generation == m_versionReadGeneration) selectFirstSession();
        };
        if (!m_versionInventory.contains(node.sessionId)) {
            reject(tr("The message version is no longer in the current host inventory."));
            return;
        }
        if (!error.isEmpty()) { reject(error); return; }
        const auto page = value.toObject();
        QJsonObject committed;
        int matches = 0;
        bool duplicate = false;
        if (page.value("cursor").toInt(-1) == node.seq && page.value("records").isArray()) {
            for (const auto &record : page.value("records").toArray()) {
                if (record.toObject().value("type") != QStringLiteral("event")) continue;
                const auto event = record.toObject().value("event").toObject();
                const auto data = event.value("data").toObject();
                if (data.value("id").toString() != node.messageId) continue;
                if (event.value("seq").toInt(-1) != node.seq) { duplicate = true; continue; }
                if (event.value("type") != QStringLiteral("user/message")
                    || data.value("source").toObject().value("kind") != QStringLiteral("user")) continue;
                committed = data;
                ++matches;
            }
        }
        if (const auto *session = m_sessions.value(node.sessionId)) {
            for (auto it = session->m_events.cbegin(); it != session->m_events.cend(); ++it)
                if (it.key() != node.seq && it.value().value("data").toObject().value("id").toString() == node.messageId)
                    duplicate = true;
        }
        if (matches != 1 || duplicate || node.messageId.isEmpty()) {
            reject(tr("The host did not return the exact committed user message."));
            return;
        }
        QString failure;
        if (!m_versionIndex.select(node, &failure)) {
            versionIndexFailed(failure);
            return;
        }
        if (generation != m_versionReadGeneration) return;
        ++m_selectionGeneration;
        m_unavailableVersions.remove({node.sessionId, node.messageId});
        m_currentVersion = node;
        setSelectedSession(node.sessionId, false);
        if (generation != m_versionReadGeneration || m_selected != node.sessionId) return;
        notifyVersionHistory();
        emit versionOpened(node.sessionId, node.messageId, node.seq, userText(committed));
    });
}

void ChatEngine::observeVersionMessage(ChatSession *session, const QJsonObject &event)
{
    auto pending = m_pendingVersions.find(session->sessionId());
    if (pending == m_pendingVersions.end() || !pending->submitted || pending->epoch != m_epoch
        || !m_connected || !m_transport->authenticated()) return;
    const auto data = event.value("data").toObject();
    const auto source = data.value("source").toObject();
    const auto messageId = data.value("id").toString();
    const int seq = event.value("seq").toInt(-1);
    if (event.value("type") != QStringLiteral("user/message") || source.value("kind") != QStringLiteral("user")
        || source.value("rpcId").toString() != pending->edge.requestId || messageId.isEmpty()
        || seq <= pending->edge.cutSeq || session->sessionId() == pending->edge.parent.sessionId) return;
    for (auto it = session->m_events.cbegin(); it != session->m_events.cend(); ++it) {
        if (it.key() != seq && it.value().value("data").toObject().value("id").toString() == messageId) {
            m_pendingVersions.erase(pending);
            emit versionNavigationFailed(tr("The host reused a message identity; no edit receipt was recorded."));
            return;
        }
    }
    auto receipt = pending.value();
    m_pendingVersions.erase(pending);
    receipt.edge.child.messageId = messageId;
    receipt.edge.child.seq = seq;
    const bool current = m_selected == session->sessionId() && receipt.selectionGeneration == m_selectionGeneration;
    QString error;
    if (!m_versionIndexReady || m_versionAuthority != m_transport->origin()) {
        versionIndexFailed(tr("The private receipt index is unavailable"));
        return;
    }
    if (!m_versionIndex.record(receipt.edge, current, &error)) {
        versionIndexFailed(error);
        return;
    }
    if (current && receipt.selectionGeneration == m_selectionGeneration && m_selected == session->sessionId())
        m_currentVersion = receipt.edge.child;
    notifyVersionHistory();
    if (current && receipt.selectionGeneration == m_selectionGeneration && m_selected == session->sessionId())
        emit versionOpened(session->sessionId(), messageId, seq, userText(data));
}

void ChatEngine::connectHost()
{
    if (m_socket || m_resetting || !m_transport->authenticated()) return;
    m_state = m_retryAttempt ? QStringLiteral("reconnecting") : QStringLiteral("connecting");
    emit changed();
    auto *socket = new QWebSocket(QString(), QWebSocketProtocol::VersionLatest, this);
    m_socket = socket;
    socket->setMaxAllowedIncomingMessageSize(64 * 1024 * 1024);
    socket->setMaxAllowedIncomingFrameSize(64 * 1024 * 1024);
    connect(socket, &QWebSocket::connected, this, [this, socket] {
        if (m_socket != socket) return;
        m_eventsId = uuid();
        sendFrame({{"type", "open"}, {"streamId", m_eventsId}, {"endpoint", "$events"},
                   {"payload", QJsonObject{{"args", QJsonObject{}}}}});
    });
    connect(socket, &QWebSocket::textMessageReceived, this, [this, socket](const QString &text) {
        if (m_socket == socket) receiveFrame(text);
    });
    connect(socket, &QWebSocket::binaryMessageReceived, this, [this, socket](const QByteArray &) {
        if (m_socket == socket) loseSocket(tr("Host sent a non-JSON mux frame."));
    });
    connect(socket, &QWebSocket::disconnected, this, [this, socket] {
        if (m_socket == socket) loseSocket(tr("Connection interrupted; waiting for a fresh host snapshot."));
    });
    connect(socket, &QWebSocket::errorOccurred, this, [this, socket](QAbstractSocket::SocketError) {
        if (m_socket == socket) loseSocket(socket->errorString());
    });
    connect(socket, &QWebSocket::pong, this, [this, socket](quint64, const QByteArray &payload) {
        if (m_socket == socket && payload == QByteArray::number(m_epoch)) m_pongTimeout.stop();
    });
    m_handshake.start(15000);
    m_transport->openSocket(*socket, QStringLiteral("/api/remote.mux"));
}

void ChatEngine::loseSocket(const QString &reason, bool retry)
{
    ++m_epoch;
    m_connected = false;
    if (!m_models.isEmpty() || !m_homeModel.isEmpty()) {
        m_models.clear();
        m_homeModel.clear();
        emit modelCatalogChanged();
    }
    m_savingHomePermission = false;
    m_homePermission.clear();
    m_permissionCatalog.clear();
    emit homePermissionChanged();
    m_deletionSupported = false;
    const bool resultsChanged = !m_deleting.isEmpty() || (m_resetting && !m_deletionResults.isEmpty());
    if (m_resetting) m_deletionResults.clear();
    else {
        for (auto it = m_deleting.cbegin(); it != m_deleting.cend(); ++it) {
            const bool submitted = m_deletionResults.at(it.value()).toMap().value(QStringLiteral("state")) == QStringLiteral("pending");
            setDeletionResult(it.value(), submitted ? QStringLiteral("unconfirmed") : QStringLiteral("not-submitted"),
                submitted ? tr("连接已中断，删除结果未确认。不会自动重发；请刷新原主机的会话列表核对。")
                          : tr("连接已中断，尚未提交删除。"));
        }
    }
    m_deleting.clear();
    m_deletionHint.clear();
    if (resultsChanged) emit deletionResultsChanged();
    m_workspaceStream.clear();
    invalidateWorkspaceOrder();
    resetVersionHistory();
    m_declaredWindows.clear();
    m_handshake.stop();
    m_reconcile.stop();
    m_heartbeat.stop();
    m_pongTimeout.stop();
    m_clientId.clear();
    m_eventsId.clear();
    m_streams.clear();
    clearWallet();
    if (m_socket) {
        auto *socket = m_socket.data();
        m_socket = nullptr;
        socket->disconnect(this);
        socket->abort();
        socket->deleteLater();
    }
    for (auto *session : std::as_const(m_order)) session->lost(reason);
    if (!reason.isEmpty()) m_error = reason;
    if (retry && !m_resetting && m_transport->authenticated()) {
        m_state = QStringLiteral("reconnecting");
        const int cap = std::min(8000, 250 * (1 << std::min(m_retryAttempt++, 5)));
        m_reconnect.start(cap / 2 + int(QRandomGenerator::global()->bounded(quint32(cap / 2 + 1))));
    } else {
        m_reconnect.stop();
        m_state = QStringLiteral("disconnected");
    }
    emit changed();
    const auto creates = std::exchange(m_creates, {});
    for (const auto &id : creates)
        emit sessionCreateFailed(id, tr("新会话是否已创建尚不确定。图文仍在本机，请先到原主机查看会话列表。"));
    const auto orders = std::exchange(m_sessionOrderRequests, {});
    for (const auto &order : orders)
        failSessionOrder(order.sessionId, QStringLiteral("workspace/order-retired: ")
                         + tr("The connection changed or ended; the ordering result is unconfirmed. Refresh the session list to check."));
}

void ChatEngine::resetHost()
{
    m_resetting = true;
    loseSocket({}, false);
    m_deferredVersionSelection = false;
    for (auto *session : std::as_const(m_order))
        session->recoverImagePrompts(tr("主机连接已重置，图文处理结果未知。请回到原主机核对会话记录，再决定是否手动重发。"));
    beginResetModel();
    const auto old = m_order;
    m_order.clear();
    m_sessions.clear();
    m_selected.clear();
    m_selectedWorkspace.clear();
    m_workspaces.clear();
    m_account.clear();
    m_archived.clear();
    m_error.clear();
    ++m_listRevision;
    ++m_membershipRevision;
    endResetModel();
    for (auto *session : old) session->deleteLater();
    m_resetting = false;
    emit selectedSessionChanged();
    emit changed();
}

void ChatEngine::sendFrame(const QJsonObject &frame)
{
    if (m_socket && m_socket->state() == QAbstractSocket::ConnectedState)
        m_socket->sendTextMessage(QString::fromUtf8(QJsonDocument(frame).toJson(QJsonDocument::Compact)));
}

QString ChatEngine::openStream(const QString &endpoint, const QJsonObject &args,
                               ChatSession *session, const QString &eventId)
{
    if (!m_connected) return {};
    const bool workspace = endpoint == QStringLiteral("workspace/follow");
    // Retirement already revoked writes. Do not discard the last displayed order
    // again when opening the replacement, including after a reentrant refresh.
    if (workspace && !m_workspaceStream.isEmpty()) return m_workspaceStream;
    const QString id = uuid();
    if (workspace) m_workspaceStream = id;
    m_streams.insert(id, {endpoint, session, eventId});
    sendFrame({{"type", "open"}, {"streamId", id}, {"endpoint", endpoint},
               {"payload", QJsonObject{{"args", args}}}});
    return id;
}

void ChatEngine::cancelStream(const QString &id, WorkspaceRetirement reason)
{
    const auto stream = m_streams.find(id);
    if (id.isEmpty() || stream == m_streams.end()) return;
    const bool workspace = stream->endpoint == QStringLiteral("workspace/follow") && id == m_workspaceStream;
    m_streams.erase(stream);
    sendFrame({{"type", "cancel"}, {"streamId", id}});
    if (workspace) {
        m_workspaceStream.clear();
        invalidateWorkspaceOrder(reason);
    }
}

void ChatEngine::receiveFrame(const QString &text)
{
    QJsonParseError parseError;
    const auto document = QJsonDocument::fromJson(text.toUtf8(), &parseError);
    if (parseError.error != QJsonParseError::NoError || !document.isObject()) {
        loseSocket(tr("Invalid JSON from the host mux."));
        return;
    }
    const auto frame = document.object();
    const QString id = frame.value("streamId").toString();
    const QString type = frame.value("type").toString();
    if (id.isEmpty() || (type != "item" && type != "end" && type != "error")) {
        loseSocket(tr("Invalid host mux envelope."));
        return;
    }
    if (id == m_eventsId) {
        if (type != "item" || !frame.value("value").isObject()) {
            loseSocket(type == "error" ? remoteError(frame.value("error").toObject())
                                       : tr("Host event stream ended."));
            return;
        }
        receiveHostEvent(frame.value("value").toObject());
        return;
    }
    const auto it = m_streams.constFind(id);
    if (it == m_streams.cend()) return; // Late frames of an explicitly retired stream.
    const Stream stream = it.value();
    if (stream.endpoint == QStringLiteral("workspace/follow") && id != m_workspaceStream) return;
    if (id == m_walletWatch) {
        if (type == "item" && frame.value("value").isObject()) walletAccountFrame(id, frame.value("value").toObject());
        else { clearWallet(); setWallet({{"state", "unavailable"}}); }
        return; // A wallet watch is tied to a user gesture; never reopen it automatically.
    }
    if (type == "item") {
        if (!frame.value("value").isObject()) {
            if (stream.endpoint == "workspace/follow") invalidateWorkspaceOrder();
            if (stream.session) stream.session->resync(tr("Invalid session stream item."));
            else fail({}, tr("Invalid host control stream item."));
            return;
        }
        const auto value = frame.value("value").toObject();
        if (stream.endpoint == "session/follow" && stream.session && stream.session->m_followId == id)
            stream.session->receive(value);
        else if (stream.endpoint == "workspace/follow") workspaceFrame(value);
        else if (stream.endpoint == "session/control") controlFrame(value);
        else if (stream.endpoint == "userQuestions/attachWait" && stream.session)
            stream.session->waitUpdate(stream.eventId, value);
        return;
    }
    m_streams.remove(id);
    if (stream.endpoint == "workspace/follow") {
        m_workspaceStream.clear();
        invalidateWorkspaceOrder();
    }
    const auto error = frame.value("error").toObject();
    if (stream.endpoint == "session/follow" && stream.session) {
        auto *session = stream.session.data();
        if (session->m_followId != id) return;
        if (type == "end" || transient(error)) {
            session->resync(type == "end" ? tr("Session stream ended; resynchronizing.") : remoteError(error));
        } else {
            session->beginFollow();
            session->fail(remoteError(error));
        }
    } else if (stream.endpoint == "userQuestions/attachWait" && stream.session) {
        auto found = stream.session->m_requests.find(stream.eventId);
        if (found != stream.session->m_requests.end()) {
            found->waitStream.clear();
            found->deadline = -1;
            if (type == "error") stream.session->fail(remoteError(error));
        }
    } else if (type == "error") {
        fail({}, remoteError(error));
    } else {
        const quint64 epoch = m_epoch;
        QTimer::singleShot(500, this, [this, epoch, stream] {
            if (m_connected && epoch == m_epoch) openStream(stream.endpoint, {});
        });
    }
}

void ChatEngine::receiveHostEvent(const QJsonObject &event)
{
    const QString type = event.value("type").toString();
    if (!m_connected) {
        if (type != "ready" || event.value("clientId").toString().isEmpty()) {
            loseSocket(tr("The host event stream did not begin with ready."));
            return;
        }
        m_clientId = event.value("clientId").toString();
        ++m_epoch;
        m_connected = true;
        m_retryAttempt = 0;
        m_error.clear();
        m_state = QStringLiteral("connected");
        m_handshake.stop();
        m_heartbeat.start();
        openVersionIndex();
        openStream(QStringLiteral("workspace/follow"), {});
        openStream(QStringLiteral("session/control"), {});
        for (auto *session : std::as_const(m_order)) {
            session->m_projectionSeq.clear();
            if (session->m_watched) reopen(session);
        }
        readSessions();
        readCatalogs();
        readDeletionCapability();
        m_reconcile.start(3000);
        emit changed();
        emit hostReady(event.toVariantMap());
        emit hostEvent(event.toVariantMap());
        return;
    }
    if (type == "ready") {
        loseSocket(tr("Unexpected second ready event on the same connection."));
        return;
    }
    if (type == "waterfall") {
        const QString name = event.value("event").toString();
        if (name == "approval/request" || name == "user-questions/request") {
            if (auto *session = ensureSession(event.value("agentId").toString())) {
                const auto epoch = m_epoch;
                if (session->addRequest(event, epoch)) {
                    watch(session);
                    if (name == "approval/request") {
                        const auto eventId = event.value("eventId").toString();
                        if (session->hasPendingApproval(eventId, epoch))
                            emit approvalPending(session->sessionId(), eventId, epoch);
                    }
                }
            }
        }
    } else if (type == "cancel") {
        const QString id = event.value("eventId").toString();
        for (auto *session : std::as_const(m_order)) session->resolveRequest(id);
    } else if (type == "emit") {
        const auto args = event.value("args").toArray();
        const auto name = event.value("event").toString();
        if (name == "api-session/added") {
            ++m_membershipRevision;
            const auto summary = args.at(0).toObject();
            if (summary.value("origin") != QStringLiteral("subagent")) {
                if (auto *session = ensureSession(summary.value("sessionId").toString())) {
                    session->updateSummary(summary);
                    if (m_versionInventoryReady && !m_versionInventory.contains(session->sessionId())) {
                        m_versionInventory.insert(session->sessionId());
                        notifyVersionHistory();
                    }
                    reconcileWorkspaces();
                    if (session->running()) watch(session);
                }
            }
        } else if (name == "api-session/removed") {
            ++m_membershipRevision;
            removeSession(args.at(0).toString());
        } else if (name == "api-session/status") {
            if (auto *session = m_sessions.value(args.at(0).toString())) {
                session->m_running = args.at(1).toBool();
                emit session->changed();
                if (session->running()) watch(session);
            }
        } else if (name == "api-session/activity") {
            if (auto *session = m_sessions.value(args.at(0).toString())) {
                session->m_unread = session->sessionId() != m_selected;
                session->m_updatedAtMs = qMax(session->m_updatedAtMs, args.at(1).toInteger(-1));
                emit session->changed();
            }
        } else if (name == "api-session/error") {
            fail(args.at(0).toString(), args.at(1).toString());
        } else if (name == "credentials/reference-updated" || name == "settings/document-updated") {
            readCatalogs();
        } else if (name == "permission-presets/catalog-changed") {
            readPermissionCatalog();
        }
    }
    emit hostEvent(event.toVariantMap());
}

void ChatEngine::watch(ChatSession *session)
{
    session->m_watched = true;
    if (m_connected && session->m_followId.isEmpty()) reopen(session);
}

void ChatEngine::reopen(ChatSession *session)
{
    cancelStream(session->m_followId);
    session->beginFollow();
    if (!m_connected) return;
    const auto address = session->followAddress();
    session->m_followId = openStream(QStringLiteral("session/follow"), request({
        {"address", address}, {"assistantStream", true}, {"maxMessages", 500},
        {"turnWindow", QJsonObject{{"minMessages", 50}, {"minTurns", 2}}}}), session);
}

void ChatEngine::call(const QString &endpoint, const QJsonObject &args, QObject *owner,
                      DshTransport::Callback callback)
{
    callWithDetails(endpoint, args, owner, [callback = std::move(callback)](QJsonValue value, QString error, const QVariantMap &) {
        callback(std::move(value), std::move(error));
    });
}

void ChatEngine::callWithDetails(const QString &endpoint, const QJsonObject &args, QObject *owner,
                                 DshTransport::RpcCallback callback, DshTransport::RpcDelivery delivery)
{
    const quint64 epoch = m_epoch;
    m_transport->rpcWithDetails(endpoint, args, owner, [this, epoch, callback = std::move(callback)](QJsonValue value, QString error, QVariantMap details) {
        if (epoch == m_epoch && m_connected) callback(std::move(value), std::move(error), std::move(details));
    }, delivery);
}

void ChatEngine::setWallet(QVariantMap value)
{
    if (value == m_wallet) return;
    m_wallet = std::move(value);
    emit walletChanged();
}

void ChatEngine::clearWallet()
{
    cancelStream(std::exchange(m_walletWatch, QString{}));
    m_walletHasBaseline = false;
    setWallet({});
}

void ChatEngine::queryWallet()
{
    if (!m_connected || m_wallet.value("state") == QStringLiteral("loading")) return;
    clearWallet();
    m_walletWatch = openStream(QStringLiteral("account/watch"), {});
    setWallet({{"state", "loading"}});
}

void ChatEngine::walletAccountFrame(const QString &id, const QJsonObject &state)
{
    const auto status = state.value("status").toString();
    if (m_walletHasBaseline || status != "credential-stored") {
        // The account can change without changing the session ID or Host URL.
        clearWallet();
        if (status == "signed-out") setWallet({{"state", "signed-out"}});
        else if (status != "credential-stored") setWallet({{"state", "unavailable"}});
        return;
    }
    m_walletHasBaseline = true;
    const QJsonObject client{{"version", QCoreApplication::applicationVersion()}, {"locale", QLocale().bcp47Name()},
                             {"timezoneOffsetSeconds", QDateTime::currentDateTime().offsetFromUtc()}};
    call(QStringLiteral("account/getBalance"), {{"client", client}}, this, [this, id](QJsonValue value, const QString &error) {
        if (id != m_walletWatch) return;
        const auto reply = value.toObject();
        QVariantMap snapshot{{"state", "ready"}, {"checkedAt", QDateTime::currentMSecsSinceEpoch()}};
        bool valid = error.isEmpty() && reply.value("status").toString() == "ready";
        for (const auto &key : {QStringLiteral("value"), QStringLiteral("bonusWallets")}) {
            const auto rows = reply.value(key);
            if (!valid || !rows.isArray()) { valid = false; break; }
            QVariantList wallets;
            for (const auto &row : rows.toArray()) {
                const auto item = row.toObject();
                const auto unit = item.value("currency").toString(), balance = item.value("balance").toString();
                // This stock wallet exposes decimal strings, not binary floats.
                static const QRegularExpression decimal(QStringLiteral(R"(\A-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\z)"));
                if ((unit != "CNY" && unit != "USD") || !decimal.match(balance).hasMatch()) { valid = false; break; }
                wallets.append(QVariantMap{{"currency", unit}, {"balance", balance}});
            }
            snapshot.insert(key == "value" ? QStringLiteral("normal") : QStringLiteral("bonus"), wallets);
        }
        setWallet(valid ? std::move(snapshot) : QVariantMap{{"state", "unavailable"}});
    });
}

bool ChatEngine::requireConnection(const QString &sessionId)
{
    if (m_connected) return true;
    fail(sessionId, tr("Connect to the host and wait for synchronization first."));
    return false;
}

void ChatEngine::fail(const QString &sessionId, const QString &message)
{
    if (auto *session = m_sessions.value(sessionId)) {
        session->setError(message);
        emit session->changed();
    } else {
        m_error = message;
        emit changed();
    }
    emit operationFailed(sessionId, message);
}

void ChatEngine::refresh()
{
    if (!m_connected) {
        m_reconnect.stop();
        if (m_socket) loseSocket({}, false);
        connectHost();
        return;
    }
    for (auto *session : std::as_const(m_order)) {
        for (const auto &pending : std::as_const(session->m_requests)) {
            if (pending.card.value(QStringLiteral("state")) == QStringLiteral("stale")) {
                loseSocket({}, false);
                connectHost();
                return;
            }
        }
    }
    readSessions();
    readCatalogs();
    if (!deletionPending()) readDeletionCapability();
    const auto epoch = m_epoch;
    const auto streams = m_streams;
    for (auto it = streams.cbegin(); it != streams.cend(); ++it) {
        if (it->endpoint == "workspace/follow") {
            cancelStream(it.key());
            // A nested refresh owns its replacement; the outer refresh is retired.
            if (!m_connected || epoch != m_epoch || !m_workspaceStream.isEmpty()) return;
        } else if (it->endpoint == "session/control") cancelStream(it.key());
    }
    openStream(QStringLiteral("workspace/follow"), {});
    openStream(QStringLiteral("session/control"), {});
    for (auto *session : std::as_const(m_order)) {
        if (session->m_watched) {
            session->m_followFailures = 0;
            reopen(session);
        }
    }
}

void ChatEngine::readSessions()
{
    const quint64 requestId = ++m_listRevision;
    const quint64 membership = m_membershipRevision;
    const quint64 epoch = m_epoch;
    call(QStringLiteral("session/list"), {{"_request", QJsonObject{}}}, this,
         [this, requestId, membership, epoch](QJsonValue value, const QString &error) {
        if (requestId != m_listRevision) return;
        if (!error.isEmpty()) { fail({}, error); return; }
        if (!value.toObject().value("items").isArray()) { fail({}, tr("Host returned an invalid session list.")); return; }
        if (membership != m_membershipRevision) { readSessions(); return; }
        QSet<QString> seen, ambiguous;
        for (const auto &item : value.toObject().value("items").toArray()) {
            const auto summary = item.toObject();
            if (summary.value("origin") == QStringLiteral("subagent")) continue;
            if (auto *session = ensureSession(summary.value("sessionId").toString())) {
                if (seen.contains(session->sessionId())) ambiguous.insert(session->sessionId());
                seen.insert(session->sessionId());
                session->updateSummary(summary);
                if (session->running()) watch(session);
            }
        }
        const auto ids = m_sessions.keys();
        for (const auto &id : ids) if (!seen.contains(id)) removeSession(id);
        m_versionInventory = seen - ambiguous;
        m_versionInventoryReady = true;
        reconcileWorkspaces();
        if (!m_connected || epoch != m_epoch || requestId != m_listRevision || membership != m_membershipRevision) return;
        notifyVersionHistory();
        emit sessionInventoryReady(epoch);
        if (!m_connected || epoch != m_epoch || requestId != m_listRevision || membership != m_membershipRevision) return;
        if (!m_restoreVersion.sessionId.isEmpty()) {
            const auto restore = std::exchange(m_restoreVersion, {});
            if (m_versionInventory.contains(restore.sessionId)) { readMessageVersion(restore, true); return; }
            emit versionNavigationFailed(tr("The saved message version is absent from the current host inventory."));
        }
        selectFirstSession();
    });
}

void ChatEngine::setDeclaredWindows(WindowsByModel windows)
{
    if (m_declaredWindows == windows) return;
    m_declaredWindows = std::move(windows);
    for (auto *session : std::as_const(m_order)) emit session->changed();
}

void ChatEngine::readDeclaredWindows()
{
    const auto generation = ++m_windowRevision;
    setDeclaredWindows({}); // Old metadata cannot qualify a new configuration or Host.
    call(QStringLiteral("llm/listConfigurableProviders"), {}, this, [this, generation](QJsonValue value, const QString &error) {
        if (generation != m_windowRevision || !error.isEmpty() || !value.isArray()) return;
        const auto routes = value.toArray();
        if (routes.isEmpty()) return;
        call(QStringLiteral("settings/describe"), {}, this, [this, generation, routes](QJsonValue description, const QString &err) {
            if (generation != m_windowRevision || !err.isEmpty()) return;
            QHash<QString, QJsonValue> sections;
            for (const auto &item : description.toObject().value("namespaces").toArray()) {
                const auto ns = item.toObject();
                sections.insert(ns.value("ns").toString(), ns.value("value"));
            }
            WindowsByModel windows;
            for (const auto &entry : routes) {
                const auto route = entry.toObject();
                const auto provider = route.value("provider").toString();
                if (provider.isEmpty() || !route.value("settingsPath").isArray()) continue;
                auto value = sections.value(route.value("settingsNs").toString());
                for (const auto &part : route.value("settingsPath").toArray()) value = value.toObject().value(part.toString());
                const auto profile = value.toObject();
                const auto remember = [&](const QString &model, const QJsonObject &declaration) {
                    const auto limit = declaration.value("contextWindow").toInteger(-1);
                    if (!model.isEmpty() && limit > 0 && limit <= 9007199254740991LL)
                        windows.insert({provider, model}, limit);
                };
                // Explicit per-model fields only. defaultContextWindow and maxTokens
                // are execution defaults/output budgets, not declarations for this model.
                const auto models = profile.value("models").toArray();
                if (!models.isEmpty()) {
                    for (const auto &item : models) {
                        const auto model = item.toObject();
                        remember(model.value("id").toString(), model);
                    }
                } else {
                    const auto overrides = profile.value("modelOverrides").toObject();
                    for (auto it = overrides.constBegin(); it != overrides.constEnd(); ++it)
                        remember(it.key(), it.value().toObject());
                }
            }
            setDeclaredWindows(std::move(windows));
        });
    });
}

void ChatEngine::readCatalogs()
{
    readDeclaredWindows();
    const auto read = ++m_modelCatalogRead;
    call(QStringLiteral("session/modelCatalog"), {}, this, [this, read](QJsonValue value, const QString &error) {
        if (read != m_modelCatalogRead) return;
        if (!error.isEmpty()) { fail({}, error); return; }
        const auto catalog = value.toObject();
        auto homeModel = catalog.value("default").toObject().toVariantMap();
        QVariantList models;
        for (const auto &groupValue : catalog.value("groups").toArray()) {
            const auto group = groupValue.toObject();
            for (const auto &modelValue : group.value("models").toArray()) {
                auto model = modelValue.toObject().toVariantMap();
                model.insert(QStringLiteral("provider"), group.value("id").toString());
                model.insert(QStringLiteral("providerName"), group.value("name").toString());
                models.append(model);
            }
        }
        if (m_models != models || m_homeModel != homeModel) {
            m_models = std::move(models);
            m_homeModel = std::move(homeModel);
            emit modelCatalogChanged();
        }
        for (auto *session : std::as_const(m_order)) {
            if (!session->m_sendId.isEmpty() && !session->m_sendSubmitted) session->checkSendTarget(session->m_sendId);
            emit session->changed();
        }
    });
    readPermissionCatalog();
    call(QStringLiteral("credentials/describe"), {{"refs", QJsonArray{"DEEPSEEK_API_KEY"}}}, this,
         [this](QJsonValue value, const QString &error) {
        if (!error.isEmpty()) { fail({}, error); return; }
        m_account = value.toObject().toVariantMap();
        emit changed();
    });
}

void ChatEngine::publishHomePermission(QVariantMap policy)
{
    if (m_homePermission == policy) return;
    m_homePermission = std::move(policy);
    emit homePermissionChanged();
}

void ChatEngine::readPermissionCatalog()
{
    const auto read = ++m_permissionRead;
    call(QStringLiteral("permissionPresets/catalog"), {}, this, [this, read](QJsonValue value, const QString &error) {
        if (read != m_permissionRead) return;
        m_permissionCatalog = error.isEmpty() ? value.toObject().toVariantMap() : QVariantMap{};
        for (auto *session : std::as_const(m_order)) emit session->changed();
        const auto options = m_permissionCatalog.value(QStringLiteral("defaultOptions")).toList();
        if (options.isEmpty()) { publishHomePermission({}); return; }
        const auto fallback = m_permissionCatalog.value(QStringLiteral("defaultPreset")).toString();
        call(QStringLiteral("settings/describe"), {}, this, [this, read, options, fallback](QJsonValue view, const QString &err) {
            if (read != m_permissionRead) return;
            const auto document = view.toObject();
            QJsonObject section;
            for (const auto &item : document.value("namespaces").toArray()) {
                if (item.toObject().value("ns") == "permission") { section = item.toObject(); break; }
            }
            const auto current = section.value("value").toObject().value("defaultPreset").toString(fallback);
            const auto revision = section.value("revision").toInteger(-1);
            const bool offered = std::any_of(options.cbegin(), options.cend(), [&current](const QVariant &v) {
                return !current.isEmpty() && v.toMap().value(QStringLiteral("value")).toString() == current;
            });
            if (!offered) { publishHomePermission({}); return; }
            publishHomePermission({{"options", options}, {"currentValue", current}, {"revision", revision},
                {"epoch", m_epoch}, {"writable", err.isEmpty() && document.value("writable").toBool()
                    && section.value("applies") == "live" && revision >= 0}});
        });
    });
}

void ChatEngine::setDefaultPermission(const QString &preset, quint64 observedEpoch, qint64 observedRevision)
{
    if (!m_connected || !m_transport->authenticated() || !m_chatViewActive || selectedSession()
        || m_savingHomePermission || observedEpoch != m_epoch || !m_homePermission.value("writable").toBool()
        || observedRevision != m_homePermission.value("revision").toLongLong()
        || preset == m_homePermission.value("currentValue").toString()) return;
    const auto options = m_homePermission.value("options").toList();
    if (std::none_of(options.cbegin(), options.cend(), [&preset](const QVariant &v) {
        return v.toMap().value(QStringLiteral("value")).toString() == preset;
    })) return;
    ++m_permissionRead;
    m_savingHomePermission = true;
    emit homePermissionChanged();
    const QJsonObject op{{"op", "set"}, {"path", QJsonArray{"defaultPreset"}}, {"value", preset}};
    call(QStringLiteral("settings/mutate"), {{"ns", "permission"}, {"expectedRevision", observedRevision},
         {"ops", QJsonArray{op}}}, this, [this, preset, observedRevision](QJsonValue value, const QString &error) {
        const auto receipt = value.toObject();
        const auto revision = receipt.value("revision").toInteger(-1);
        m_savingHomePermission = false;
        if (!error.isEmpty() || receipt.value("ns") != "permission" || revision <= observedRevision
            || receipt.value("value").toObject().value("defaultPreset") != preset) {
            m_homePermission.clear();
            fail({}, error.isEmpty() ? tr("宿主未确认新会话的默认权限。") : error);
        } else {
            m_homePermission.insert("currentValue", preset);
            m_homePermission.insert("revision", revision);
        }
        emit homePermissionChanged();
        readPermissionCatalog();
    });
}

void ChatEngine::workspaceFrame(const QJsonObject &frame)
{
    if (!m_connected || !m_transport->authenticated()) return;
    const QString type = frame.value("type").toString();
    if (type == "baseline" || type == "replace") {
        const auto value = frame.value("value").toObject();
        m_workspaceHasBaseline = value.value("items").isArray() && value.value("archivedSessionIds").isArray();
        m_workspaces = value.value("items").toArray().toVariantList();
        m_archived.clear();
        for (const auto &id : value.value("archivedSessionIds").toArray()) {
            if (!id.isString() || id.toString().isEmpty()) m_workspaceHasBaseline = false;
            else m_archived.insert(id.toString());
        }
        if (!m_workspaceHasBaseline) { invalidateWorkspaceOrder(); emit changed(); return; }
        m_workspaceDisplayOnly = false;
        installSessionPins(value.value("pinnedSessionIds"));
    } else if (!m_workspaceHasBaseline) {
        return;
    } else if (type == "upsert") {
        const auto workspace = frame.value("workspace").toObject().toVariantMap();
        const QString id = workspace.value(QStringLiteral("workspaceId")).toString();
        if (id.isEmpty()) { invalidateWorkspaceOrder(); return; }
        auto it = std::find_if(m_workspaces.begin(), m_workspaces.end(), [&id](const QVariant &entry) {
            return entry.toMap().value(QStringLiteral("workspaceId")).toString() == id;
        });
        if (it == m_workspaces.end()) m_workspaces.prepend(workspace); else *it = workspace;
    } else if (type == "remove") {
        const auto id = frame.value("workspaceId").toString();
        if (id.isEmpty()) { invalidateWorkspaceOrder(); return; }
        m_workspaces.removeIf([&id](const QVariant &entry) {
            return entry.toMap().value(QStringLiteral("workspaceId")).toString() == id;
        });
        if (m_selectedWorkspace == id) m_selectedWorkspace.clear();
    } else if (type == "order") {
        if (!frame.value("workspaceIds").isArray()) { invalidateWorkspaceOrder(); return; }
        QVariantList ordered;
        for (const auto &id : frame.value("workspaceIds").toArray()) {
            for (const auto &workspace : std::as_const(m_workspaces)) {
                if (workspace.toMap().value(QStringLiteral("workspaceId")).toString() == id.toString()) {
                    ordered.append(workspace);
                    break;
                }
            }
        }
        m_workspaces = ordered;
    } else if (type == "archived") {
        if (!frame.value("archivedSessionIds").isArray()) { invalidateWorkspaceOrder(); return; }
        m_archived.clear();
        for (const auto &id : frame.value("archivedSessionIds").toArray()) {
            if (!id.isString() || id.toString().isEmpty()) { invalidateWorkspaceOrder(); return; }
            m_archived.insert(id.toString());
        }
    } else if (type == "pinned") {
        installSessionPins(frame.value("pinnedSessionIds"));
    } else return;
    reconcileWorkspaces();
    emit changed();
}

void ChatEngine::invalidateWorkspaceOrder(WorkspaceRetirement reason)
{
    ++m_workspaceGeneration;
    // workspace/follow is shared by every workspace. A conflict in one must
    // not briefly sort the others by session/list while awaiting a fresh feed.
    m_workspaceDisplayOnly = reason == WorkspaceRetirement::OrderConflict
        && (m_workspaceHasBaseline || m_workspaceDisplayOnly);
    m_workspaceHasBaseline = false;
    if (!m_workspaceDisplayOnly) {
        m_pinsKnown = false;
        m_pinnedRanks.clear();
    }
    m_sessionPinRequests.clear();
    reconcileWorkspaces();
}

void ChatEngine::installSessionPins(const QJsonValue &value)
{
    m_pinnedRanks.clear();
    m_pinsKnown = value.isArray();
    for (const auto &entry : value.toArray()) {
        if (!entry.isString() || entry.toString().isEmpty()) {
            m_pinsKnown = false;
            break;
        }
        const auto id = entry.toString();
        if (!m_pinnedRanks.contains(id)) m_pinnedRanks.insert(id, int(m_pinnedRanks.size()));
    }
    if (!m_pinsKnown) {
        // Pin availability is independent of workspace revision support.
        m_pinnedRanks.clear();
        m_sessionPinRequests.clear();
        return;
    }
    for (auto it = m_sessionPinRequests.begin(); it != m_sessionPinRequests.end();) {
        it->observed |= m_pinnedRanks.contains(it.key()) == it->pinned;
        if (it->acknowledged && it->observed) it = m_sessionPinRequests.erase(it);
        else ++it;
    }
}

void ChatEngine::reconcileWorkspaces()
{
    struct Placement { QString workspace; int rank; bool movable; };
    QHash<QString, Placement> memberships;
    QSet<QString> seenWorkspaces, invalidWorkspaces;
    for (const auto &entry : std::as_const(m_workspaces)) {
        const auto workspace = entry.toMap();
        const auto workspaceId = workspace.value(QStringLiteral("workspaceId"));
        const auto id = workspaceId.toString();
        const auto sessionIds = workspace.value(QStringLiteral("sessionIds"));
        const auto revision = workspace.value(QStringLiteral("orderRevision"));
        if (workspaceId.metaType().id() != QMetaType::QString || id.isEmpty()
            || sessionIds.metaType().id() != QMetaType::QVariantList || seenWorkspaces.contains(id))
            invalidWorkspaces.insert(id);
        seenWorkspaces.insert(id);
        // Legacy feeds still supply display ranks, but cannot authorize a move.
        const bool movable = m_connected && m_transport->authenticated() && m_workspaceHasBaseline
            && !m_sessionOrderRequests.contains(id)
            && revision.metaType().id() == QMetaType::QString && !revision.toString().isEmpty();
        int rank = 0;
        for (const auto &value : sessionIds.toList()) {
            const auto sessionId = value.toString();
            if (value.metaType().id() != QMetaType::QString || sessionId.isEmpty()) {
                invalidWorkspaces.insert(id);
                ++rank;
                continue;
            }
            const auto previous = memberships.constFind(sessionId);
            if (previous != memberships.cend()) {
                invalidWorkspaces.insert(id);
                invalidWorkspaces.insert(previous->workspace);
            }
            memberships.insert(sessionId, {id, rank++, movable});
        }
    }
    struct RowChange { QPersistentModelIndex index; QList<int> roles; bool summaryChanged; };
    QList<RowChange> changes;
    int row = 0;
    for (auto *session : std::as_const(m_order)) {
        const auto &id = session->sessionId();
        const auto placement = memberships.constFind(id);
        const auto workspace = placement == memberships.cend() ? QString() : placement->workspace;
        const bool archived = m_archived.contains(id);
        if (archived) m_sessionPinRequests.remove(id);
        const bool displayOrder = m_workspaceHasBaseline || m_workspaceDisplayOnly;
        const bool validOrder = displayOrder && placement != memberships.cend()
            && !invalidWorkspaces.contains(workspace);
        const int rank = validOrder ? placement->rank : -1;
        const int pinRank = displayOrder && m_pinsKnown ? m_pinnedRanks.value(id, -1) : -1;
        const bool pendingPin = m_sessionPinRequests.contains(id);
        const bool movable = validOrder && placement->movable && !archived && pinRank < 0 && !pendingPin;
        const bool pinnable = m_workspaceHasBaseline && m_pinsKnown && hasVerifiedSession(id) && !archived && !pendingPin;
        const bool summaryChanged = session->m_workspace != workspace || session->m_archived != archived;
        QList<int> roles;
        const auto assign = [&roles](auto &current, const auto &next, Role role) {
            if (current == next) return;
            current = next;
            roles.append(role);
        };
        assign(session->m_workspace, workspace, WorkspaceIdRole);
        assign(session->m_archived, archived, ArchivedRole);
        assign(session->m_manualRank, rank, ManualRankRole);
        assign(session->m_orderMovable, movable, OrderMovableRole);
        if ((session->m_pinRank >= 0) != (pinRank >= 0)) roles.append(PinnedRole);
        assign(session->m_pinRank, pinRank, PinRankRole);
        assign(session->m_pinnable, pinnable, PinnableRole);
        if (!roles.isEmpty()) changes.append({QPersistentModelIndex(index(row)), std::move(roles), summaryChanged});
        ++row;
    }
    // Publish after every row is current: direct consumers can dispatch a drag
    // or refresh from a notification. Persistent indices survive row removals.
    for (const auto &change : changes) {
        if (!change.index.isValid()) continue;
        if (change.summaryChanged) emit m_order.at(change.index.row())->changed();
        else emit dataChanged(change.index, change.index, change.roles);
    }
}

void ChatEngine::controlFrame(const QJsonObject &frame)
{
    const auto observer = [this](const QString &id) {
        if (auto *parent = selectedSession())
            if (auto *child = parent->m_children.value(id)) return child;
        return m_sessions.value(id);
    };
    if (frame.value("type") == QStringLiteral("baseline")) {
        const auto projections = frame.value("value").toObject().value("projections").toObject();
        for (auto it = projections.constBegin(); it != projections.constEnd(); ++it)
            if (auto *session = observer(it.key())) session->applyProjections(it.value().toObject(), true);
        return;
    }
    auto *session = observer(frame.value("sessionId").toString());
    if (!session) return;
    const int seq = frame.value("seq").toInt(-1);
    if (frame.value("changes").isArray()) {
        for (const auto &change : frame.value("changes").toArray()) {
            const auto entry = change.toObject();
            session->applyProjection(entry.value("key").toString(), entry.value("val"), seq);
        }
    } else session->applyProjection(frame.value("key").toString(), frame.value("value"), seq);
}

QString ChatEngine::createSession(const QString &workspaceId, const QString &cwd, bool selectCreated)
{
    if (!requireConnection()) return {};
    QJsonObject args;
    if (!workspaceId.isEmpty()) args.insert("workspaceId", workspaceId);
    else if (!cwd.isEmpty()) args.insert("cwd", cwd);
    const QString operation = uuid();
    const auto selection = selectCreated ? ++m_selectionGeneration : m_selectionGeneration;
    const auto originSession = m_selected;
    m_creates.insert(operation);
    // Register the operation with the caller before even a synchronous local
    // transport refusal can complete it. A retired operation is never replayed.
    QTimer::singleShot(0, this, [this, operation, args, selectCreated, selection, originSession] {
        if (!m_creates.contains(operation)) return;
        call(QStringLiteral("session/create"), request(args), this,
             [this, operation, selectCreated, selection, originSession](QJsonValue value, QString error) {
            if (!m_creates.remove(operation)) return;
            const auto id = value.toObject().value("sessionId").toString();
            if (error.isEmpty() && id.isEmpty()) error = tr("Host did not return the created session ID.");
            if (!error.isEmpty()) {
                if (selection == m_selectionGeneration) fail(originSession, error);
                emit sessionCreateFailed(operation, error);
                return;
            }
            ++m_membershipRevision;
            auto *session = ensureSession(id);
            if (selectCreated && selection == m_selectionGeneration) selectSession(id);
            emit sessionCreated(operation, session);
            readSessions();
        });
    });
    return operation;
}

void ChatEngine::renameSession(const QString &id, const QString &title)
{
    if (!requireConnection(id) || !m_sessions.contains(id)) return;
    if (title.trimmed().isEmpty()) { fail(id, tr("A session title cannot be blank.")); return; }
    call(QStringLiteral("session/rename"), request({{"sessionId", id}, {"title", title}}), this,
         [this, id](QJsonValue value, const QString &error) {
        if (!error.isEmpty()) { fail(id, error); return; }
        if (auto *session = m_sessions.value(id)) {
            const auto result = value.toObject();
            session->applyProjection(QStringLiteral("title"), result.value("title"), result.value("seq").toInt(session->m_cursor));
        }
    });
}

void ChatEngine::setSessionPinned(const QString &sessionId, bool pinned)
{
    const auto *session = m_sessions.value(sessionId);
    if (!m_workspaceHasBaseline || !m_pinsKnown || !hasVerifiedSession(sessionId)
        || !session || session->m_archived) {
        fail(sessionId, tr("Wait for the current host workspace and session snapshots; only active sessions can be pinned."));
        return;
    }
    if (m_sessionPinRequests.contains(sessionId) || (session->m_pinRank >= 0) == pinned) return;
    const auto operation = uuid();
    const auto generation = m_workspaceGeneration;
    const auto epoch = m_epoch;
    m_sessionPinRequests.insert(sessionId, {operation, pinned});
    call(pinned ? QStringLiteral("workspace/pinSession") : QStringLiteral("workspace/unpinSession"),
         request({{"sessionId", sessionId}}), this,
         [this, sessionId, operation, generation, epoch](QJsonValue, const QString &error) {
        auto pending = m_sessionPinRequests.find(sessionId);
        if (pending == m_sessionPinRequests.end() || pending->operation != operation) return;
        if (!error.isEmpty()) m_sessionPinRequests.erase(pending);
        else {
            pending->acknowledged = true;
            if (pending->observed) m_sessionPinRequests.erase(pending);
        }
        // The receipt never changes pins. Keep duplicates blocked until both
        // the request and its authoritative feed observation have completed.
        reconcileWorkspaces();
        if (!error.isEmpty() && epoch == m_epoch && generation == m_workspaceGeneration
            && m_workspaceHasBaseline && m_pinsKnown && hasVerifiedSession(sessionId)
            && !m_archived.contains(sessionId)) fail(sessionId, error);
    });
    // Dispatch before notifying direct model consumers, which may retire the feed.
    reconcileWorkspaces();
}

void ChatEngine::failSessionOrder(const QString &sessionId, const QString &reason)
{
    const auto message = tr("会话 %1 排序：%2").arg(sessionId, reason);
    fail(sessionId, message);
    emit sessionOrderFailed(sessionId, message);
}

void ChatEngine::moveSessionBefore(const QString &workspaceId, const QString &sessionId,
                                   const QString &beforeSessionId, const QStringList &observedOrder,
                                   quint64 observedEpoch, const QString &observedRevision)
{
    if (!m_connected || !m_transport->authenticated() || observedEpoch != m_epoch) {
        failSessionOrder(sessionId, QStringLiteral("workspace/order-retired: ")
                         + tr("The connection changed; start a new drag after synchronization."));
        return;
    }
    if (m_sessionOrderRequests.contains(workspaceId)) {
        failSessionOrder(sessionId, QStringLiteral("workspace/order-pending: ")
                         + tr("An ordering request for this workspace is still pending."));
        return;
    }
    const auto *session = m_sessions.value(sessionId);
    const auto *before = m_sessions.value(beforeSessionId);
    if (!m_workspaceHasBaseline || !session || !session->m_orderMovable || session->workspaceId() != workspaceId
        || (!beforeSessionId.isEmpty()
            && (!before || !before->m_orderMovable || before->workspaceId() != workspaceId))) {
        failSessionOrder(sessionId, QStringLiteral("workspace/order-unavailable: ")
                         + tr("Wait for a usable workspace order and choose sessions in that workspace."));
        return;
    }
    const auto entry = std::find_if(m_workspaces.cbegin(), m_workspaces.cend(), [&workspaceId](const QVariant &value) {
        return value.toMap().value(QStringLiteral("workspaceId")).toString() == workspaceId;
    });
    const auto workspace = entry->toMap(); // A movable session has one validated workspace placement.
    const auto order = workspace.value(QStringLiteral("sessionIds")).toList();
    if (workspace.value(QStringLiteral("orderRevision")).toString() != observedRevision
        || order.size() != observedOrder.size()
        || !std::equal(order.cbegin(), order.cend(), observedOrder.cbegin(), [](const QVariant &id, const QString &observed) {
            return id.toString() == observed;
        })) {
        failSessionOrder(sessionId, QStringLiteral("workspace/order-changed: ")
                         + tr("The workspace order changed during the drag; no request was sent."));
        return;
    }
    const int rank = session->m_manualRank;
    if (sessionId == beforeSessionId
        || (beforeSessionId.isEmpty() ? rank == order.size() - 1 : before->m_manualRank == rank + 1)) return;

    QJsonObject args{{"workspaceId", workspaceId}, {"sessionId", sessionId}, {"expectedOrderRevision", observedRevision}};
    if (!beforeSessionId.isEmpty()) args.insert("beforeSessionId", beforeSessionId);
    const auto operation = uuid();
    m_sessionOrderRequests.insert(workspaceId, {operation, sessionId});
    callWithDetails(QStringLiteral("workspace/insertSessionBefore"), request(args), this,
         [this, workspaceId, operation, sessionId, observedEpoch](QJsonValue, const QString &error, const QVariantMap &details) {
        const auto pending = m_sessionOrderRequests.find(workspaceId);
        if (pending == m_sessionOrderRequests.end() || pending->operation != operation) return;
        m_sessionOrderRequests.erase(pending);
        // Only a feed can change ranks. Replace a stale feed before making its rows movable again.
        if (details.value(QStringLiteral("code")).toString() == QStringLiteral("workspace/order-conflict")) {
            cancelStream(m_workspaceStream, WorkspaceRetirement::OrderConflict);
            if (!m_connected || m_epoch != observedEpoch) return;
            openStream(QStringLiteral("workspace/follow"), {});
        } else {
            reconcileWorkspaces();
        }
        if (!error.isEmpty() && m_connected && m_epoch == observedEpoch) failSessionOrder(sessionId, error);
    }, DshTransport::RpcDelivery::SinglePass);
    // Publish the pending roles only after dispatch: dataChanged handlers may
    // synchronously refresh or reset the connection.
    reconcileWorkspaces();
}

void ChatEngine::forkSession(const QString &id, int atSeq)
{
    if (!requireConnection(id) || !m_sessions.contains(id)) return;
    QJsonObject args{{"sessionId", id}};
    if (atSeq >= 0) args.insert("atSeq", atSeq);
    const auto selection = ++m_selectionGeneration;
    call(QStringLiteral("session/fork"), request(args), this, [this, id, selection](QJsonValue value, const QString &error) {
        if (!error.isEmpty()) { fail(id, error); return; }
        const auto childId = value.toObject().value("sessionId").toString();
        if (childId.isEmpty()) { fail(id, tr("Host did not return the forked session ID.")); return; }
        ++m_membershipRevision;
        ensureSession(childId);
        if (selection == m_selectionGeneration) selectSession(childId);
        readSessions();
    });
}

void ChatEngine::readDeletionCapability(std::function<void()> checked)
{
    const auto epoch = m_epoch, probe = ++m_deletionProbe;
    m_deletionSupported = false;
    m_deletionHint = tr("正在检查主机的删除能力…");
    m_transport->json("GET", QUrl(QStringLiteral("/dsh-go/v1/sessions/deletion")), {}, this,
        [this, epoch, probe, checked = std::move(checked)](QJsonValue value, const QString &error) {
            if (!m_connected || epoch != m_epoch || probe != m_deletionProbe) return;
            const auto cap = value.toObject();
            const bool known = error.isEmpty() && cap.value("version") == QJsonValue(1) && cap.value("supported").isBool();
            m_deletionSupported = known && cap.value("supported").toBool();
            m_deletionHint = !known ? tr("无法确认主机的删除能力，暂不能删除会话。")
                           : !m_deletionSupported ? tr("当前主机不支持永久删除会话。") : QString();
            if (checked) checked();
            emit changed();
        }, DshTransport::JsonReply::Receipt);
    emit changed();
}

void ChatEngine::setDeletionResult(qsizetype index, const QString &state, const QString &message, const QString &code)
{
    auto result = m_deletionResults.at(index).toMap();
    result.insert(QStringLiteral("state"), state);
    result.insert(QStringLiteral("message"), message);
    result.insert(QStringLiteral("code"), code);
    m_deletionResults[index] = std::move(result);
}

void ChatEngine::finishUnsubmittedDeletions(const QString &reason)
{
    for (auto it = m_deleting.cbegin(); it != m_deleting.cend(); ++it)
        setDeletionResult(it.value(), QStringLiteral("not-submitted"), reason);
    m_deleting.clear();
    emit deletionResultsChanged();
    emit changed();
}

bool ChatEngine::deleteSessions(const QStringList &ids, quint64 confirmedEpoch)
{
    if (confirmedEpoch != m_epoch || !m_connected || !deletionSupported() || deletionPending() || ids.isEmpty()) return false;
    QHash<QString, qsizetype> unique;
    for (qsizetype index = 0; index < ids.size(); ++index) {
        const auto &id = ids.at(index);
        if (!hasVerifiedSession(id) || unique.contains(id)) return false;
        unique.insert(id, index);
    }
    m_deleting = std::move(unique);
    m_deletionResults.clear();
    m_deletionResults.reserve(ids.size());
    for (const auto &id : ids) {
        m_deletionResults.append(QVariantMap{{QStringLiteral("sessionId"), id},
            {QStringLiteral("title"), m_sessions.value(id)->title()}, {QStringLiteral("state"), QStringLiteral("checking")},
            {QStringLiteral("message"), tr("正在核对主机删除能力；尚未提交。")}, {QStringLiteral("code"), QString()}});
    }
    const auto batch = ++m_deletionBatch;
    // One fresh capability read for the confirmed batch. No delete is replayed on reconnect.
    readDeletionCapability([this, ids, confirmedEpoch, batch] {
        if (m_epoch != confirmedEpoch || m_deletionBatch != batch) return;
        if (!deletionSupported()) {
            finishUnsubmittedDeletions(m_deletionHint);
            return;
        }
        for (const auto &id : ids) {
            if (!hasVerifiedSession(id)) {
                m_deletionHint = tr("会话列表已改变，本次未提交删除。请重新选择。");
                finishUnsubmittedDeletions(m_deletionHint);
                return;
            }
        }
        for (const auto &id : ids) {
            if (m_epoch != confirmedEpoch || m_deletionBatch != batch) return;
            setDeletionResult(m_deleting.value(id), QStringLiteral("pending"), tr("已提交，正在等待主机回执。"));
            m_transport->json("POST", QUrl(QStringLiteral("/dsh-go/v1/sessions/delete")), {{"sessionId", id}}, this,
                [this, id, confirmedEpoch, batch](QJsonValue result, const QString &failure) {
                    if (m_epoch != confirmedEpoch || m_deletionBatch != batch || !m_deleting.contains(id)) return;
                    const auto index = m_deleting.take(id);
                    const auto reply = result.toObject();
                    if (failure.isEmpty() && reply.size() == 2 && reply.value("deleted") == QJsonValue(true)
                        && reply.value("sessionId") == QJsonValue(id)) {
                        setDeletionResult(index, QStringLiteral("deleted"), tr("主机已确认永久删除此会话。"));
                        ++m_membershipRevision;
                        if (m_sessions.contains(id)) removeSession(id);
                    } else {
                        const auto refusal = reply.value("error").toObject();
                        const auto code = refusal.value("code").toString();
                        // Public refusals need not echo an ID: they belong to this exact POST.
                        // A conflicting echoed ID or a contradictory success is not a refusal receipt.
                        const bool refused = !failure.isEmpty()
                            && (!reply.contains("deleted") || reply.value("deleted") == QJsonValue(false))
                            && (!reply.contains("sessionId") || reply.value("sessionId") == QJsonValue(id))
                            && (code == "session-active" || code == "session-related" || code == "writer-held"
                                || code == "not-found" || code == "unavailable");
                        const auto message = refused ? tr("主机拒绝删除会话 %1：%2").arg(id, remoteError(refusal))
                                                     : tr("会话 %1 的删除结果未确认。不会自动重发；请刷新列表核对。").arg(id);
                        setDeletionResult(index, refused ? QStringLiteral("refused") : QStringLiteral("unconfirmed"),
                                          message, refused ? code : QString());
                        fail(id, message);
                    }
                    // Read authoritative membership once when all individual responses arrive.
                    if (m_epoch != confirmedEpoch || m_deletionBatch != batch) return;
                    if (!deletionPending()) readSessions();
                    emit deletionResultsChanged();
                    emit changed();
                }, DshTransport::JsonReply::Receipt);
        }
        if (m_epoch == confirmedEpoch && m_deletionBatch == batch) emit deletionResultsChanged();
    });
    if (m_epoch == confirmedEpoch && m_deletionBatch == batch) emit deletionResultsChanged();
    return true;
}

void ChatEngine::createWorkspace(const QString &path, const QString &title)
{
    if (!requireConnection()) return;
    if (path.trimmed().isEmpty()) { fail({}, tr("Choose a directory on the host.")); return; }
    call(QStringLiteral("workspace/create"), request({{"path", path}}), this,
         [this, title](QJsonValue value, const QString &error) {
        if (!error.isEmpty()) { fail({}, error); return; }
        const auto workspace = value.toObject().value("workspace").toObject();
        const auto id = workspace.value("workspaceId").toString();
        if (id.isEmpty()) { fail({}, tr("Host did not return the created workspace.")); return; }
        setSelectedWorkspaceId(id);
        if (!title.trimmed().isEmpty() && title != workspace.value("title").toString()) renameWorkspace(id, title);
    });
}

void ChatEngine::renameWorkspace(const QString &id, const QString &title)
{
    if (!requireConnection()) return;
    if (title.trimmed().isEmpty()) { fail({}, tr("A workspace title cannot be blank.")); return; }
    call(QStringLiteral("workspace/rename"), request({{"workspaceId", id}, {"title", title}}), this,
         [this](QJsonValue, const QString &error) {
        if (!error.isEmpty()) fail({}, error);
    });
}

void ChatEngine::deleteWorkspace(const QString &id)
{
    if (!requireConnection()) return;
    call(QStringLiteral("workspace/delete"), request({{"workspaceId", id}}), this,
         [this](QJsonValue, const QString &error) {
        if (!error.isEmpty()) fail({}, error);
    });
}

void ChatEngine::forkAndSend(ChatSession *source, int atSeq, const QJsonArray &content, const MessageVersionRef &edited)
{
    const QString sourceId = source->sessionId();
    const QString operation = source->m_branchId;
    const auto existingSessions = m_sessions.keys();
    const auto selection = ++m_selectionGeneration;
    call(QStringLiteral("session/fork"), request({{"sessionId", sourceId}, {"atSeq", atSeq}}), source,
         [this, source, sourceId, content, operation, edited, atSeq, existingSessions, selection](QJsonValue value, const QString &error) {
        if (source->m_branchId != operation) return;
        source->m_branchId.clear();
        emit source->changed();
        if (!error.isEmpty()) { fail(sourceId, error); return; }
        const QString id = value.toObject().value("sessionId").toString();
        if (id == sourceId) { fail(sourceId, tr("Host returned the source session instead of a distinct fork; no replacement was sent.")); return; }
        if (existingSessions.contains(id)) {
            fail(sourceId, tr("Host returned an existing session instead of a new fork; no replacement was sent."));
            return;
        }
        if (auto *known = m_sessions.value(id); known && (known->sending() || m_pendingVersions.contains(id))) {
            fail(sourceId, tr("Host returned a session with another pending operation; no replacement was sent."));
            return;
        }
        auto *child = ensureSession(id);
        if (!child) { fail(sourceId, tr("Host did not return the branch session ID.")); return; }
        ++m_membershipRevision;
        const bool isEdit = !edited.messageId.isEmpty() && edited.sessionId == sourceId && edited.seq > atSeq;
        if (selection == m_selectionGeneration) {
            if (isEdit) {
                cancelMessageVersionOpen();
                setSelectedSession(id, false);
            } else selectSession(id);
        }
        const QString requestId = uuid();
        child->m_sendId = requestId;
        if (isEdit) {
            const MessageVersionEdge edge{edited, {id, {}, -1}, atSeq, requestId};
            m_pendingVersions.insert(id, {edge, m_epoch, selection, false});
        }
        call(QStringLiteral("session/projections"), request({{"sessionId", id}}), child,
             [this, child, content, requestId](QJsonValue projections, const QString &failure) {
            if (child->m_sendId != requestId) return;
            if (!failure.isEmpty()) { child->finishSend(requestId, failure); return; }
            if (!projections.toObject().value("values").toObject().value("inbox").isObject()) {
                child->finishSend(requestId, tr("Cannot verify the fork inbox; no replacement prompt was sent."));
                return;
            }
            child->applyProjections(projections.toObject());
            const auto inbox = projections.toObject().value("values").toObject().value("inbox").toObject();
            QJsonArray queued = inbox.value("next-turn").toArray();
            for (const auto &item : inbox.value("next-step").toArray()) queued.append(item);
            cleanFork(child, queued, 0, content, requestId);
        });
        readSessions();
    });
}

void ChatEngine::cleanFork(ChatSession *child, QJsonArray queued, int index, const QJsonArray &content,
                           const QString &requestId)
{
    if (requestId.isEmpty() || child->m_sendId != requestId) return;
    if (index == queued.size()) {
        emit child->changed();
        child->sendContent(content, requestId);
        return;
    }
    const auto id = queued.at(index).toObject().value("id").toString();
    if (id.isEmpty()) { child->finishSend(requestId, tr("Cannot identify an inherited queued prompt; replacement was not sent.")); return; }
    call(QStringLiteral("session/updateQueue"), request({{"sessionId", child->sessionId()}, {"itemId", id},
         {"action", QJsonObject{{"kind", "remove"}}}}), child,
         [this, child, queued, index, content, requestId](QJsonValue, const QString &error) {
        if (child->m_sendId != requestId) return;
        if (!error.isEmpty()) { child->finishSend(requestId, error); return; }
        cleanFork(child, queued, index + 1, content, requestId);
    });
}
