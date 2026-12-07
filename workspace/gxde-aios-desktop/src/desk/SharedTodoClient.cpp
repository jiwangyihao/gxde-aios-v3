#include "SharedTodoClient.h"
#include "net/DshTransport.h"

#include <QSet>
#include <QUuid>
#include <cmath>
#include <utility>

namespace {
constexpr double MaxSafeInteger = 9007199254740991.0;
constexpr int PollIntervalMs = 1500;

bool integer(double value, double minimum) {
    return std::isfinite(value) && value >= minimum && value <= MaxSafeInteger && std::floor(value) == value;
}

bool integer(const QJsonValue &value, double minimum) {
    return value.isDouble() && integer(value.toDouble(), minimum);
}

QString coded(const QString &message, const QString &code) {
    return message + QStringLiteral(" [") + code + QLatin1Char(']');
}

bool businessCode(const QString &code) {
    return code == "todo/stale-row" || code == "todo/stale-order"
        || code == "todo/not-found" || code == "todo/wrong-owner";
}

QString refusal(const QString &code) {
    if (code == "todo/stale-row")
        return QObject::tr("事项已被其他客户端修改；已载入最新列表，草稿未应用，请核对后重新操作。");
    if (code == "todo/stale-order")
        return QObject::tr("列表顺序或成员已改变；已载入最新列表，本次移动未执行，请重新拖动。");
    if (code == "todo/not-found")
        return QObject::tr("事项已不存在；已载入最新列表，本次操作未执行。");
    return QObject::tr("待办归属已改变；已载入当前列表，本次操作未执行，请重新选择事项。");
}
}

SharedTodoClient::SharedTodoClient(DshTransport *transport, QObject *parent)
    : QObject(parent), m_transport(transport) {
    m_poll.setSingleShot(true);
    m_poll.setInterval(PollIntervalMs);
    connect(&m_poll, &QTimer::timeout, this, [this] { readSnapshot(false); });
    if (!transport) return;

    m_authenticated = transport->authenticated();
    if (m_authenticated) m_authority = transport->origin();
    connect(transport, &DshTransport::connectionRequested, this, [this] { resetConnection(); });
    connect(transport, &DshTransport::hostReset, this, [this] { resetConnection(); });
    connect(transport, &DshTransport::authenticatedChanged, this, [this] {
        if (m_authenticated && (!m_transport || !m_transport->authenticated())) resetConnection();
    });
    connect(transport, &DshTransport::authReady, this, [this] { resetConnection(true); });
    connect(transport, &DshTransport::statusChanged, this, [this] {
        if (m_authenticated && (!m_transport || !m_transport->authenticated()
                                || m_transport->origin() != m_authority)) resetConnection();
    });
    connect(transport, &QObject::destroyed, this, [this] {
        m_transport.clear();
        resetConnection();
    });
}

SharedTodoClient::~SharedTodoClient() {
    ++m_epoch;
    m_poll.stop();
    m_request.reset();
}

bool SharedTodoClient::current(quint64 epoch, const QUrl &authority) const {
    return epoch == m_epoch && m_authenticated && m_transport && m_transport->authenticated()
        && authority == m_authority && authority == m_transport->origin();
}

void SharedTodoClient::resetConnection(bool authenticated) {
    const bool pendingWrite = m_mutating && m_requestSent;
    const bool nextAuthenticated = authenticated && m_transport && m_transport->authenticated();
    unsigned changes = Epoch | retireAdd(pendingWrite);
    if (m_authenticated != nextAuthenticated) changes |= Authenticated;
    if (m_ready) changes |= Ready;
    if (awaitingSnapshot()) changes |= AwaitingSnapshot;
    if (busy()) changes |= Busy;
    if (!m_ownerId.isEmpty()) changes |= Owner;
    if (!m_orderRevision.isEmpty()) changes |= Order;
    if (!m_todos.isEmpty()) changes |= Todos;

    ++m_epoch;
    ++m_requestId;
    m_poll.stop();
    m_request.reset();
    m_requestSent = false;
    m_mutating = false;
    m_authenticated = nextAuthenticated;
    m_authority = nextAuthenticated ? m_transport->origin() : QUrl{};
    m_ready = false;
    m_owner = {};
    m_ownerId.clear();
    m_orderRevision.clear();
    m_items = {};
    m_todos.clear();
    if (pendingWrite) {
        m_unknownOutcome = true;
        changes |= setError(coded(tr("DSH 连接已改变，无法确认上一次待办修改是否生效；请连接后手动刷新核对，勿直接重试。"),
                                  QStringLiteral("todo/outcome-unknown")));
    } else if (!m_unknownOutcome) {
        changes |= setError({});
    }
    // A following authReady must not erase an uncertain write or silently
    // replace its required manual reconciliation with an automatic read.
    m_pollPaused = m_unknownOutcome;
    const auto epoch = m_epoch;
    QPointer<SharedTodoClient> guard(this);
    publish(changes);
    if (!guard || m_epoch != epoch) return;
    if (pendingWrite) emit mutationFinished(false, QStringLiteral("todo/outcome-unknown"));
    if (!guard || m_epoch != epoch) return;
    readSnapshot(false);
}

void SharedTodoClient::setActive(bool active) {
    if (m_active == active) return;
    m_active = active;
    if (active) {
        readSnapshot(false);
        return;
    }
    m_poll.stop();
    if (!m_request || (m_mutating && m_requestSent)) return;

    // Also handle deactivation from busyChanged before a POST was sent.
    const bool unsentWrite = m_mutating;
    const bool wasAwaiting = awaitingSnapshot();
    ++m_requestId;
    m_request.reset();
    m_requestSent = false;
    m_mutating = false;
    unsigned changes = unsentWrite ? Busy : 0u;
    if (wasAwaiting) changes |= AwaitingSnapshot;
    if (unsentWrite)
        changes |= setError(coded(tr("共享待办当前不可见，本次操作未发送。"), QStringLiteral("todo/inactive")));
    const auto epoch = m_epoch;
    QPointer<SharedTodoClient> guard(this);
    publish(changes);
    if (guard && epoch == m_epoch && unsentWrite) emit mutationFinished(false, QStringLiteral("todo/inactive"));
}

void SharedTodoClient::refresh() {
    if (!m_active) return;
    if (!current(m_epoch, m_authority)) {
        publish(setError(coded(tr("请先登录 DSH，再刷新共享待办。"), QStringLiteral("todo/unauthenticated"))));
        return;
    }
    readSnapshot(true);
}

void SharedTodoClient::readSnapshot(bool explicitRefresh) {
    if (!m_active || m_request || (!explicitRefresh && m_pollPaused) || !current(m_epoch, m_authority)) return;
    dispatch({}, false, explicitRefresh);
}

void SharedTodoClient::schedulePoll() {
    if (m_active && !m_request && !m_pollPaused && current(m_epoch, m_authority)) m_poll.start();
}

bool SharedTodoClient::canReeditAdd() const {
    return !m_addReview.text.isEmpty() && m_ready && m_authority == m_addReview.authority
        && hostId() == m_addReview.hostId;
}

void SharedTodoClient::finishAddReview() {
    if (!m_ready || m_addReview.text.isEmpty()) return;
    m_addReview = {};
    emit addReviewChanged();
}

unsigned SharedTodoClient::retireAdd(bool unknown) {
    if (m_sentAdd.isEmpty()) return 0;
    if (!unknown) {
        m_sentAdd.clear();
        return 0;
    }
    m_addReview = {std::exchange(m_sentAdd, {}), hostId(), m_authority};
    return AddReview;
}

bool SharedTodoClient::addTodo(const QString &ownerId, const QString &text) {
    if (!m_addReview.text.isEmpty())
        return reject(QStringLiteral("todo/add-review-required"), tr("请先核对上次新增；本次没有发送。"));
    if (text.trimmed().isEmpty()) return reject(QStringLiteral("todo/invalid-request"), tr("待办内容不能为空。"));
    return submit(ownerId, {{"op", "add"}, {"text", text}});
}

bool SharedTodoClient::updateTodo(const QString &ownerId, const QString &id, double expectedRevision,
                                  const QVariantMap &patch) {
    if (id.isEmpty() || !integer(expectedRevision, 1) || patch.isEmpty())
        return reject(QStringLiteral("todo/invalid-request"), tr("修改需要事项标识、有效的原始版本及修改内容。"));
    const auto fields = QJsonObject::fromVariantMap(patch);
    for (auto it = fields.constBegin(); it != fields.constEnd(); ++it) {
        if ((it.key() == "text" && it.value().isString() && !it.value().toString().trimmed().isEmpty())
            || (it.key() == "done" && it.value().isBool())) continue;
        return reject(QStringLiteral("todo/invalid-request"), tr("只能修改非空的待办内容或布尔完成状态。"));
    }
    // Always send the captured CAS, including same-state writes and revisions
    // older than our last poll. Only the owner can decide whether it is stale.
    return submit(ownerId, {{"op", "update"}, {"id", id}, {"expectedRevision", expectedRevision}, {"patch", fields}});
}

bool SharedTodoClient::removeTodo(const QString &ownerId, const QString &id, double expectedRevision) {
    if (id.isEmpty() || !integer(expectedRevision, 1))
        return reject(QStringLiteral("todo/invalid-request"), tr("删除需要事项标识及有效的原始版本。"));
    return submit(ownerId, {{"op", "remove"}, {"id", id}, {"expectedRevision", expectedRevision}});
}

bool SharedTodoClient::clearCompleted(const QString &ownerId, const QJsonArray &rows) {
    if (rows.isEmpty()) return reject(QStringLiteral("todo/invalid-request"), tr("没有可清理的已完成待办。"));
    return submit(ownerId, {{"op", "clearCompleted"}, {"rows", rows}});
}

bool SharedTodoClient::moveTodo(const QString &ownerId, const QString &id, const QString &beforeId,
                                const QString &expectedOrderRevision) {
    if (id.isEmpty() || expectedOrderRevision.trimmed().isEmpty())
        return reject(QStringLiteral("todo/invalid-request"), tr("移动需要事项标识及拖动开始时的列表版本。"));
    if (m_orderRevision.isEmpty())
        return reject(QStringLiteral("todo/not-ready"), tr("当前宿主未提供列表版本，无法调整共享顺序。"));
    // A poll may replace the rows while the viewport retains the mouse grab.
    // Send the press-time version, including apparent no-ops; only the owner
    // decides whether the captured order is stale.
    return submit(ownerId, {{"op", "move"}, {"id", id},
                           {"beforeId", beforeId.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(beforeId)},
                           {"expectedOrderRevision", expectedOrderRevision}});
}

bool SharedTodoClient::submit(const QString &ownerId, QJsonObject body) {
    if (!m_active) return reject(QStringLiteral("todo/inactive"), tr("请先显示并选择共享待办，本次操作未发送。"));
    if (!current(m_epoch, m_authority))
        return reject(QStringLiteral("todo/unauthenticated"), tr("请先登录 DSH，本次操作未发送。"));
    if (!m_ready || m_pollPaused) {
        if (m_unknownOutcome)
            return reject(QStringLiteral("todo/outcome-unknown"), tr("上一次修改的结果仍未知；请先手动刷新核对，本次操作未发送。"));
        return reject(QStringLiteral("todo/not-ready"), tr("请先刷新并读取有效的共享待办，本次操作未发送。"));
    }
    if (ownerId.isEmpty() || ownerId != m_ownerId)
        return reject(QStringLiteral("todo/wrong-owner"), tr("此操作来自旧连接或其他归属的列表；请重新选择事项，本次操作未发送。"));
    if (m_mutating) return reject(QStringLiteral("todo/busy"), tr("上一项修改尚未完成，本次操作未发送。"));

    body.insert("owner", m_owner);
    return dispatch(std::move(body), true, false);
}

bool SharedTodoClient::dispatch(QJsonObject body, bool mutation, bool explicitRefresh) {
    const bool wasBusy = busy();
    const bool wasAwaiting = awaitingSnapshot();
    m_poll.stop();
    const auto request = ++m_requestId;
    // A mutation retires an earlier GET before POST, so that old read cannot
    // subsequently replace the mutation's authoritative receipt.
    m_request.reset();
    m_request = std::make_unique<QObject>(this);
    m_mutating = mutation;
    m_requestSent = false;
    unsigned changes = wasBusy != mutation ? Busy : 0u;
    if (wasAwaiting != awaitingSnapshot()) changes |= AwaitingSnapshot;
    if (mutation) changes |= setError({});
    const auto epoch = m_epoch;
    const auto authority = m_authority;
    QPointer<SharedTodoClient> guard(this);
    publish(changes);
    if (!guard || !current(epoch, authority) || request != m_requestId || !m_request || !m_active) return false;

    static const QUrl path(QStringLiteral("/api/gxde-todo/v1/users"));
    if (mutation && body.value("op") == QStringLiteral("add")) m_sentAdd = body.value("text").toString();
    m_requestSent = true;
    auto completed = [guard, request, epoch, authority, mutation, explicitRefresh](QJsonValue value, QString failure) {
        if (guard) guard->complete(request, epoch, authority, mutation, explicitRefresh, std::move(value), std::move(failure));
    };
    if (mutation) m_transport->postJsonOnce(path, body, m_request.get(), std::move(completed));
    else m_transport->json(QByteArrayLiteral("GET"), path, {}, m_request.get(), std::move(completed));
    return true;
}

bool SharedTodoClient::decode(const QJsonValue &value, bool mutation, Envelope &result, QString &failure) const {
    const auto envelope = value.toObject();
    if (!value.isObject() || !envelope.value("ok").isBool()) {
        failure = tr("响应缺少有效的操作结果");
        return false;
    }
    result.ok = envelope.value("ok").toBool();
    if (!result.ok) {
        result.code = envelope.value("code").toString();
        if (!mutation || !businessCode(result.code)) {
            failure = tr("响应包含未知的拒绝代码");
            return false;
        }
    }
    const auto snapshotValue = envelope.value("snapshot");
    const auto snapshot = snapshotValue.toObject();
    const auto ownerValue = snapshot.value("owner");
    const auto owner = ownerValue.toObject();
    if (!snapshotValue.isObject() || !ownerValue.isObject() || owner.size() != 4
        || owner.value("namespace") != "user" || owner.value("hostId").toString().trimmed().isEmpty()
        || !owner.value("workspaceId").isNull() || !owner.value("sessionId").isNull()) {
        failure = tr("响应不是当前宿主的用户级待办快照");
        return false;
    }
    if (!m_owner.isEmpty() && owner != m_owner) {
        failure = tr("快照归属与本次登录已确认的归属不一致，请重新连接 DSH");
        return false;
    }
    const auto orderValue = snapshot.value("orderRevision");
    const auto orderRevision = orderValue.toString();
    // A genuine F050-only host has no order field. It remains readable, but
    // cannot accept moves. A versioned host must not silently lose its CAS.
    if ((!orderValue.isUndefined() && (!orderValue.isString() || orderRevision.trimmed().isEmpty()))
        || (orderValue.isUndefined() && !m_orderRevision.isEmpty())) {
        failure = tr("快照中的列表版本无效或已缺失");
        return false;
    }
    const auto itemsValue = snapshot.value("items");
    if (!itemsValue.isArray()) {
        failure = tr("快照缺少事项列表");
        return false;
    }
    const auto items = itemsValue.toArray();
    result.snapshot.rowsChanged = items != m_items;
    // Identical rows were already validated. Avoid rebuilding QVariant maps
    // and destroying QML delegates on every idle poll.
    if (result.snapshot.rowsChanged) {
        QSet<QString> ids;
        ids.reserve(items.size());
        for (const auto &item : items) {
            const auto row = item.toObject();
            const auto id = row.value("id").toString();
            if (!item.isObject() || id.isEmpty() || !row.value("text").isString()
                || row.value("text").toString().trimmed().isEmpty() || !row.value("done").isBool()
                || !integer(row.value("revision"), 1) || !integer(row.value("createdAt"), 0)
                || !integer(row.value("updatedAt"), 0)) {
                failure = tr("快照中的事项或事项版本无效");
                return false;
            }
            const auto count = ids.size();
            ids.insert(id);
            if (ids.size() == count) {
                failure = tr("快照包含重复的事项标识");
                return false;
            }
            for (const auto key : {"namespace", "hostId", "workspaceId", "sessionId"}) {
                if (row.value(QLatin1String(key)) != owner.value(QLatin1String(key))) {
                    failure = tr("快照中的事项不属于已确认的用户列表");
                    return false;
                }
            }
        }
    }
    result.snapshot.owner = owner;
    result.snapshot.items = items;
    result.snapshot.orderRevision = orderRevision;
    return true;
}

unsigned SharedTodoClient::install(Snapshot snapshot) {
    unsigned changes = 0;
    if (m_owner.isEmpty()) {
        m_owner = std::move(snapshot.owner);
        m_ownerId = QUuid::createUuid().toString(QUuid::WithoutBraces);
        changes |= Owner;
    }
    if (m_orderRevision != snapshot.orderRevision) {
        m_orderRevision = std::move(snapshot.orderRevision);
        changes |= Order;
    }
    if (snapshot.rowsChanged) {
        m_todos = snapshot.items.toVariantList();
        m_items = std::move(snapshot.items);
        changes |= Todos;
    }
    if (!m_ready) changes |= Ready;
    m_ready = true;
    return changes;
}

void SharedTodoClient::complete(quint64 request, quint64 epoch, const QUrl &authority, bool mutation,
                                bool explicitRefresh, QJsonValue value, QString failure) {
    if (!current(epoch, authority) || request != m_requestId || !m_request) return;
    const bool wasAwaiting = awaitingSnapshot();
    m_request.reset();
    m_requestSent = false;
    m_mutating = false;
    unsigned changes = mutation ? Busy : 0u;
    if (wasAwaiting) changes |= AwaitingSnapshot;
    Envelope envelope;
    const bool transportFailed = !failure.isEmpty();
    bool ok = false;
    QString code;
    if (transportFailed || !decode(value, mutation, envelope, failure)) {
        if (m_ready) changes |= Ready;
        m_ready = false;
        m_pollPaused = true;
        if (mutation) {
            changes |= retireAdd(true);
            m_unknownOutcome = true;
            code = QStringLiteral("todo/outcome-unknown");
            changes |= setError(coded(tr("无法确认本次待办修改是否生效（%1）；请手动刷新核对，勿直接重试。").arg(failure), code));
        } else {
            code = m_unknownOutcome ? QStringLiteral("todo/outcome-unknown")
                : transportFailed ? QStringLiteral("todo/read-failed") : QStringLiteral("todo/invalid-response");
            const auto message = m_unknownOutcome
                ? tr("上一次修改的结果仍未知，刷新失败（%1）；已暂停同步，请手动刷新核对。").arg(failure)
                : tr("无法读取共享待办（%1）；已暂停同步，请手动刷新。").arg(failure);
            changes |= setError(coded(message, code));
        }
    } else {
        if (mutation) retireAdd(false);
        ok = envelope.ok;
        code = std::move(envelope.code);
        changes |= install(std::move(envelope.snapshot));
        m_pollPaused = false;
        if (mutation || explicitRefresh) {
            m_unknownOutcome = false;
            changes |= setError(ok ? QString{} : coded(refusal(code), code));
        }
        // Polls preserve conflict feedback while a user inspects a held draft.
    }
    schedulePoll();
    QPointer<SharedTodoClient> guard(this);
    publish(changes);
    if (guard && current(epoch, authority) && mutation) emit mutationFinished(ok, code);
}

unsigned SharedTodoClient::setError(QString error) {
    if (m_error == error) return 0;
    m_error = std::move(error);
    return Error;
}

bool SharedTodoClient::reject(const QString &code, const QString &message) {
    const auto epoch = m_epoch;
    QPointer<SharedTodoClient> guard(this);
    publish(setError(coded(message, code)));
    if (guard && epoch == m_epoch) emit mutationFinished(false, code);
    return false;
}

void SharedTodoClient::publish(unsigned changes) {
    if (!changes) return;
    const auto epoch = m_epoch;
    QPointer<SharedTodoClient> guard(this);
    if (changes & Epoch) emit epochChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Authenticated) emit authenticatedChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Owner) emit ownerIdChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Owner) emit hostIdChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Order) emit orderRevisionChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Todos) emit todosChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Ready) emit readyChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & AwaitingSnapshot) emit awaitingSnapshotChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Busy) emit busyChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & Error) emit errorChanged();
    if (!guard || epoch != m_epoch) return;
    if (changes & AddReview || ((changes & (Ready | Owner)) && !m_addReview.text.isEmpty()))
        emit addReviewChanged();
}
