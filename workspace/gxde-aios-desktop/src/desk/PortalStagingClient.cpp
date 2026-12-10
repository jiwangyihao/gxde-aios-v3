#include "PortalStagingClient.h"
#include "net/DshTransport.h"

#include <QCryptographicHash>
#include <QSet>
#include <QUrl>
#include <utility>

namespace {
const QUrl route(QStringLiteral("/api/gxde-portal/v1/staging"));
constexpr qint64 maxSafeInteger = 9007199254740991LL;
qint64 integer(const QJsonValue &v) {
    const auto n = v.toInteger(-1);
    return v.isDouble() && n >= 0 && n <= maxSafeInteger && double(n) == v.toDouble() ? n : -1;
}
bool isDigest(const QString &s) {
    if (s.size() != 64) return false;
    for (const QChar c : s) if (!((c >= u'0' && c <= u'9') || (c >= u'a' && c <= u'f'))) return false;
    return true;
}
}

PortalStagingClient::PortalStagingClient(DshTransport &transport, QObject *parent)
    : QObject(parent), m_transport(transport) {
    const auto hostChanged = [this] { if (!m_localMode) reset(); };
    connect(&transport, &DshTransport::connectionRequested, this, hostChanged);
    connect(&transport, &DshTransport::hostReset, this, hostChanged);
    connect(&transport, &DshTransport::authReady, this, [this] { if (!m_localMode) refresh(); });
    connect(&m_pipe, &LocalStagingPipe::available, this, &PortalStagingClient::refresh);
    connect(&m_pipe, &LocalStagingPipe::lost, this, [this] { reset(); });
}

void PortalStagingClient::openManual() {
    // A supplied login keeps its original authority, including refusal for a remote origin.
    // Neither automatic overlays nor background refreshes are allowed to start a writer.
    if (!m_localMode && (m_transport.authenticated() || m_transport.authenticating())) { refresh(); return; }
    if (!m_pipe.hostId().isEmpty()) { refresh(); return; }
    if (m_pipe.starting()) return;
    if (m_pipe.start()) {
        m_localMode = true;
        emit stateChanged();
    }
}

QUrl PortalStagingClient::origin() const {
    return m_localMode ? QUrl(QStringLiteral("gxde-local:staging")) : m_transport.origin();
}

void PortalStagingClient::request(const QByteArray &method, const QJsonObject &body, LocalStagingPipe::Reply done) {
    if (m_localMode) m_pipe.request(method, body, std::move(done));
    // A lost response is not a failed write. Do not let Qt rewind the staging POST on reconnect.
    else if (method == "POST") m_transport.postJsonOnce(route, body, this, std::move(done));
    else m_transport.json(method, route, body, this, std::move(done));
}

void PortalStagingClient::setStreamOffline(bool offline) {
    if (m_streamOffline == offline) return;
    m_streamOffline = offline;
    // Keep the projection and its revision, but reconnecting alone is not a fresh read.
    if (offline && !m_localMode) m_ready = false;
    emit stateChanged();
}

bool PortalStagingClient::localHost() const {
    if (m_localMode) return !m_pipe.hostId().isEmpty();
    // The desktop promises local staging, not an upload to a connected remote host.
    return m_transport.authenticated() && DshTransport::isLoopback(m_transport.origin());
}

QString PortalStagingClient::pendingRemovalMessage() const {
    return tr("所选 %1 项的移除结果待核对。请刷新原暂存区，再决定是否重试。")
        .arg(m_removal->ids.size());
}

void PortalStagingClient::reset() {
    ++m_epoch;
    const bool unknown = m_request == Writing;
    const bool preparing = m_request == PreparingWrite;
    auto staged = std::exchange(m_stageDone, {});
    m_request = Idle;
    m_ready = false;
    m_revision = -1;
    m_host.clear();
    m_blobs.clear();
    if (staged) staged(preparing ? StageOutcome::NotSubmitted : StageOutcome::Unconfirmed, {},
        preparing ? tr("未提交。%1").arg(tr("暂存连接已更改。请重连本机服务，再刷新暂存区。"))
                  : tr("保存结果未确认，请刷新暂存区核对。"));
    emit snapshotChanged({});
    emit stateChanged();
    if (m_removal) emit operationFailed(pendingRemovalMessage());
    else if (unknown && !staged) emit operationFailed(tr("暂存连接已改变，修改结果未确认。请重连后刷新暂存区核对。"));
}

void PortalStagingClient::failRequest(const QString &message, StageOutcome outcome, bool keepReady) {
    auto staged = std::exchange(m_stageDone, {});
    m_request = Idle;
    if (!keepReady) m_ready = false;
    if (staged) staged(outcome, {}, message);
    emit stateChanged();
    if (!staged) emit operationFailed(message);
}

void PortalStagingClient::refresh() {
    if (!localHost() || busy()) return;
    const auto epoch = m_epoch;
    m_request = Reading;
    emit stateChanged();
    if (epoch != m_epoch) return;
    request("GET", {}, [this, epoch](QJsonValue value, QString error) {
        if (epoch != m_epoch) return;
        QStringList ignored;
        if (!error.isEmpty() || !adopt(value.toObject(), {}, ignored))
            failRequest(m_removal ? pendingRemovalMessage()
                                  : tr("暂存列表未能载入，当前只读。请检查本机暂存服务后刷新。%1")
                                        .arg(error.isEmpty() ? error : u'\n' + error));
    });
}

bool PortalStagingClient::writable(QString &message) const {
    if (localHost() && ready() && !busy()) return true;
    message = busy() ? tr("暂存区正忙。请等当前操作结束。")
                     : tr("本机暂存服务未就绪。请连接后刷新暂存区。");
    return false;
}

bool PortalStagingClient::stage(const QJsonArray &items, StageDone done) {
    return mutate({{"op", "stage"}, {"items", items}}, {}, {}, std::move(done));
}
bool PortalStagingClient::reorder(const QStringList &ids) {
    return mutate({{"op", "reorder"}, {"itemIds", QJsonArray::fromStringList(ids)}});
}
bool PortalStagingClient::remove(const QStringList &ids, Done done) {
    return mutate({{"op", "remove"}, {"itemIds", QJsonArray::fromStringList(ids)}}, std::move(done), ids);
}
bool PortalStagingClient::pin(const QString &id, bool pinned) {
    return mutate({{"op", "update"}, {"itemId", id}, {"patch", QJsonObject{{"pinned", pinned}}}});
}

bool PortalStagingClient::mutate(QJsonObject body, Done done, const QStringList &removing, StageDone staged) {
    QString message;
    if (!writable(message)) {
        if (staged) staged(StageOutcome::NotSubmitted, {}, tr("未提交。%1").arg(message));
        else emit operationFailed(message);
        return false;
    }
    const auto epoch = m_epoch;
    body.insert("expectedRevision", m_revision);
    m_stageDone = std::move(staged);
    m_request = PreparingWrite;
    emit stateChanged();
    if (epoch != m_epoch) return false;
    m_request = Writing; // No signals between this boundary and the transport submission.
    if (!removing.isEmpty()) m_removal = RemovalReview{origin(), m_host, m_revision, removing};
    request("POST", body, [this, epoch, body, done=std::move(done)](QJsonValue value, QString error) {
        if (epoch != m_epoch) return;
        const auto refusal = value.toObject();
        const bool staging = body.value("op") == QStringLiteral("stage");
        if (staging && refusal.value("ok") == QJsonValue(false)
            && !refusal.contains("snapshot") && !refusal.contains("itemIds")) {
            const auto code = refusal.value("code").toString();
            const auto limit = integer(refusal.value("maxItems"));
            QString reason;
            if (code == QStringLiteral("portal/revision"))
                reason = tr("暂存区已更新。请刷新后再保存。");
            else if (code == QStringLiteral("portal/limit") && (!refusal.contains("maxItems") || limit > 0))
                reason = limit > 0 ? tr("最多可暂存 %1 项。请清理暂存区或减少本次保存的项目，再试一次。").arg(limit)
                                   : tr("已达暂存上限。请减少内容或清理暂存区，再试一次。");
            else if (code == QStringLiteral("portal/invalid-request"))
                reason = tr("内容不符合暂存要求。请检查后再试。");
            else if (code == QStringLiteral("portal/scope"))
                reason = tr("保存目标不符。请重连本机服务，再刷新暂存区。");
            else if (code == QStringLiteral("portal/missing"))
                reason = tr("该项目已更改。请刷新后再保存。");
            if (!reason.isEmpty()) {
                failRequest(tr("保存被拒绝。%1").arg(reason), StageOutcome::Rejected,
                            code == QStringLiteral("portal/limit"));
                return;
            }
        }
        if (m_removal && !error.isEmpty() && refusal.value("ok") == QJsonValue(false)
            && refusal.value("code").toString().startsWith(QStringLiteral("portal/"))) {
            m_removal.reset(); // A complete service refusal is not a lost acknowledgement.
            failRequest(tr("暂存服务已拒绝本次移除，请重新读取暂存区并核对选择。"));
            return;
        }
        const auto limit = integer(refusal.value("maxItems"));
        if (!staging && !error.isEmpty() && refusal.value("ok").isBool() && !refusal.value("ok").toBool()
            && refusal.value("code") == QStringLiteral("portal/limit") && limit > 0) {
            m_request = Idle; // The service rejected this whole batch; the confirmed list remains usable.
            emit stateChanged();
            emit operationFailed(tr("暂存区最多 %1 项，本次未保存；现有内容未被移除。").arg(limit));
            return;
        }
        QStringList added;
        if (!error.isEmpty() || !adopt(value.toObject(), body, added)) {
            if (staging) {
                failRequest(tr("保存结果未确认，请刷新暂存区核对。"));
            } else {
                failRequest(m_removal ? pendingRemovalMessage()
                                     : tr("修改结果未确认，请刷新暂存区核对。%1")
                                           .arg(error.isEmpty() ? error : u'\n' + error));
            }
            return;
        }
        if (epoch != m_epoch) return;
        auto staged = std::exchange(m_stageDone, {});
        if (staged) staged(StageOutcome::Saved, added, {});
        if (done) done(added);
    });
    return true;  // Submitted only. The UI must wait for the acknowledged snapshot/callback.
}

bool PortalStagingClient::adopt(const QJsonObject &reply, const QJsonObject &request, QStringList &added) {
    if (!reply.value("ok").toBool()) return false;
    const auto snapshot = reply.value("snapshot").toObject(), scope = snapshot.value("scope").toObject();
    const auto host = scope.value("hostId").toString();
    const auto revision = integer(snapshot.value("revision"));
    if (m_localMode && host != m_pipe.hostId()) return false;
    if (host.isEmpty() || (!m_host.isEmpty() && host != m_host) || !scope.value("workspaceId").isNull()
        || !scope.value("sessionId").isNull() || revision < 0 || revision < m_revision || !snapshot.value("items").isArray()) return false;
    const auto rows = snapshot.value("items").toArray();
    QHash<QString, Blob> blobs;
    QSet<QString> seen;
    QStringList order;
    for (const auto &v : rows) {
        const auto item = v.toObject();
        const auto id = item.value("id").toString(), kind = item.value("kind").toString();
        if (id.isEmpty() || seen.contains(id) || !item.value("name").isString() || !item.value("mediaType").isString()
            || !item.value("pinned").isBool()) return false;
        seen.insert(id);
        order.append(id);
        if (kind == "text") {
            if (!item.value("text").isString() || item.contains("blob")) return false;
        } else if (kind == "file" || kind == "image") {
            const auto blob = item.value("blob").toObject();
            const auto hash = blob.value("sha256").toString();
            const auto length = integer(blob.value("byteLength"));
            if (!isDigest(hash) || length < 0) return false;
            blobs.insert(id, {hash, length});
        } else return false;
    }
    if (!request.isEmpty()) {
        if (revision > m_revision + 1) return false;
        const auto op = request.value("op").toString();
        if (op == "stage") {
            if (revision == m_revision || !reply.value("itemIds").isArray()) return false;
            const auto ids = reply.value("itemIds").toArray();
            QSet<QString> accepted;
            for (const auto &v : ids) {
                const auto id = v.toString();
                if (!seen.contains(id) || accepted.contains(id)) return false;
                accepted.insert(id); added.append(id);
            }
            if (added.isEmpty() || added.size() > request.value("items").toArray().size()) return false;
        } else if (op == "reorder") {
            if (QJsonArray::fromStringList(order) != request.value("itemIds").toArray()) return false;
        } else if (op == "remove") {
            if (revision == m_revision) return false;
            for (const auto &id : request.value("itemIds").toArray()) if (seen.contains(id.toString())) return false;
        } else if (op == "update") {
            const int index = order.indexOf(request.value("itemId").toString());
            if (index < 0 || rows.at(index).toObject().value("pinned") != request.value("patch").toObject().value("pinned")) return false;
        }
    }
    QStringList reviewedIds;
    QString reviewMessage;
    if (request.isEmpty() && m_removal) {
        if (m_removal->host == host && m_removal->origin == origin()) {
            if (revision < m_removal->revision) return false;
            reviewedIds = std::move(m_removal->ids);
            qsizetype remaining = 0;
            for (const auto &id : reviewedIds) remaining += seen.contains(id);
            reviewMessage = tr("已核对当前列表：原选 %1 项中仍有 %2 项。")
                .arg(reviewedIds.size()).arg(remaining);
        } else {
            reviewMessage = tr("当前列表来自其他暂存服务，不能核对上次移除。请连接原服务后刷新暂存区。");
        }
    }
    m_removal.reset(); // A valid removal receipt or a readback; neither schedules another write.
    const auto epoch = m_epoch;
    m_host = host;
    m_revision = revision;
    m_blobs = std::move(blobs);
    m_ready = true;
    m_request = Idle;
    emit snapshotChanged(rows);
    emit stateChanged();
    if (!reviewMessage.isEmpty() && epoch == m_epoch) emit removalReconciled(reviewedIds, reviewMessage);
    return true;
}

bool PortalStagingClient::prepareSpeech(const QString &id, SpeechDone done) {
    if (!localHost() || !ready() || busy()) return false;
    const auto revision = m_revision;
    request("POST", {{"op", "prepareAction"}, {"action", "speak"}, {"itemId", id},
                     {"expectedRevision", revision}},
        [this, id, epoch = m_epoch, revision, done = std::move(done)](QJsonValue value, QString error) {
            if (epoch != m_epoch || !ready() || revision != m_revision) return;
            const auto reply = value.toObject();
            if (error.isEmpty() && reply.value("ok").toBool() && reply.value("requiresUserConfirmation").toBool()
                && reply.value("action").toString() == "speak" && reply.value("itemId").toString() == id
                && integer(reply.value("revision")) == revision) {
                const auto blob = m_blobs.constFind(id);
                const auto source = reply.value("source").toString();
                if (blob == m_blobs.cend() && source == "text" && reply.value("text").isString()) {
                    done(reply.value("text").toString(), {});
                    return;
                }
                if (blob != m_blobs.cend() && source == "selected-file" && reply.value("sha256").toString() == blob->hash) {
                    done(std::nullopt, {});
                    return;
                }
            }
            done(std::nullopt, error.isEmpty() ? tr("朗读准备回执与所选内容不符，请刷新暂存区。")
                                              : tr("未能准备朗读：%1").arg(error));
        });
    return true;
}

bool PortalStagingClient::bytes(const QString &id, BytesDone done) {
    if (!localHost() || !ready() || busy() || !done || !m_blobs.contains(id)) return false;
    const auto blob = m_blobs.value(id);
    const auto epoch = m_epoch;
    const auto revision = m_revision;
    request("POST", {{"op", "bytes"}, {"itemId", id}, {"expectedRevision", revision}},
        [this, epoch, revision, blob, done=std::move(done)](QJsonValue v, QString error) {
            if (epoch != m_epoch || !ready() || revision != m_revision) return;
            const auto reply = v.toObject();
            if (error.isEmpty() && reply.value("ok").toBool() && reply.value("sha256").toString() == blob.hash
                && integer(reply.value("byteLength")) == blob.length && reply.value("data").isString()) {
                const auto encoded = reply.value("data").toString();
                if (encoded.size() == 4 * ((blob.length + 2) / 3)) {
                    const auto decoded = QByteArray::fromBase64Encoding(encoded.toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
                    if (decoded && decoded.decoded.size() == blob.length && QCryptographicHash::hash(decoded.decoded, QCryptographicHash::Sha256).toHex() == blob.hash.toLatin1()) {
                        done(decoded.decoded);
                        return;
                    }
                }
            }
            emit operationFailed(tr("暂存原件读取失败或摘要不符。请刷新暂存区后重试。%1").arg(error));
        });
    return true;
}
