#include "ChatSession.h"
#include "ChatEngine.h"
#include "net/DshCurrency.h"

#include <QDateTime>
#include <QJsonDocument>
#include <QLocale>
#include <QTimeZone>
#include <QUuid>
#include <algorithm>
#include <cmath>
#include <utility>

namespace {
QJsonObject request(const QJsonObject &value) { return {{"request", value}}; }
QJsonObject address(const QString &id) { return {{"kind", "session"}, {"sessionId", id}}; }
QString uuid() { return QUuid::createUuid().toString(QUuid::WithoutBraces); }
bool legacyCurrency(const QString &unit)
{
    // Old cost records have no settlement contract. Keep their locale-based check.
    static const auto units = [] {
        QSet<QString> codes;
        const auto locales = QLocale::matchingLocales(QLocale::AnyLanguage, QLocale::AnyScript, QLocale::AnyTerritory);
        for (const auto &locale : locales) codes.insert(locale.currencySymbol(QLocale::CurrencyIsoCode));
        codes.remove(QString()); codes.remove(QStringLiteral("XXX"));
        return codes;
    }();
    return units.contains(unit);
}
enum class MoneyUnits { Legacy, Native };
bool validAmount(double value) { return std::isfinite(value) && value >= 0; }
QVariantMap hostMoney(const QJsonValue &money, MoneyUnits units)
{
    const auto record = money.toObject();
    const auto amount = record.value("amount").toDouble(-1);
    if (!validAmount(amount)) return {};
    const auto currency = record.value("currency").toString();
    if (units == MoneyUnits::Native) {
        if (!DshCurrency::isCode(currency)) return {};
    } else if (!legacyCurrency(currency)) {
        return {{"amount", amount}};
    }
    return {{"amount", amount}, {"currency", currency}};
}
QVariantMap observedUsage(const QJsonObject &usage)
{
    constexpr qint64 maxTokens = 9007199254740991LL;
    const auto missing = usage.value("missingTokens").toObject();
    const bool missingInput = missing.value("input").toBool(), missingOutput = missing.value("output").toBool();
    // A marked partial sample has explicit presence information: its unmarked side
    // is known, and totalTokens, if present, came from the wire independently.
    const bool measured = missingInput || missingOutput || usage.value("zeroTokensReported").toBool() || usage.value("inputTokens").toDouble() > 0
        || usage.value("outputTokens").toDouble() > 0 || usage.value("cacheReadTokens").toDouble() > 0
        || usage.value("cacheWriteTokens").toDouble() > 0;
    QVariantMap result;
    for (const auto &key : {QStringLiteral("inputTokens"), QStringLiteral("outputTokens"), QStringLiteral("totalTokens"),
                            QStringLiteral("cacheReadTokens"), QStringLiteral("cacheWriteTokens"), QStringLiteral("reasoningTokens")}) {
        if ((missingInput && key == "inputTokens") || (missingOutput && key == "outputTokens")) continue;
        const auto n = usage.value(key).toInteger(-1);
        // Older hosts initialize aggregate dimensions to zero without observing usage.
        if (n < 0 || n > maxTokens || (n == 0 && !measured && (key == "inputTokens" || key == "outputTokens" || key == "totalTokens"))) continue;
        result.insert(key, n);
    }
    return result;
}
QVariantMap settledAccounting(const QJsonObject &usage)
{
    const auto route = usage.value("route").toObject();
    QVariantMap result{{"usage", observedUsage(usage)}};
    for (const auto &key : {QStringLiteral("provider"), QStringLiteral("model")})
        if (route.value(key).isString()) result.insert(key, route.value(key).toString());
    for (const auto &key : {QStringLiteral("cost"), QStringLiteral("reportedCost"), QStringLiteral("estimatedCost")}) {
        const auto record = usage.value(key).toObject();
        if (key == "reportedCost" && record.value("source") != "upstream") continue;
        auto money = hostMoney(record, key == "cost" ? MoneyUnits::Legacy : MoneyUnits::Native);
        if (money.isEmpty()) continue;
        if (record.value("source").isString()) money.insert(QStringLiteral("source"), record.value("source").toString());
        if (key == "estimatedCost") {
            // Cold stats expose one immutable event; preserve the original quote identity and unit unchanged.
            const auto denominator = record.value("perTokens").toInteger(-1);
            if (record.value("perTokens").isDouble() && denominator > 0 && denominator <= 9007199254740991LL
                && record.value("perTokens").toDouble() == static_cast<double>(denominator))
                money.insert(QStringLiteral("perTokens"), denominator);
            if (record.value("revision").isString() && !record.value("revision").toString().isEmpty())
                money.insert(QStringLiteral("revision"), record.value("revision").toString());
            if (record.value("rate").isObject()) money.insert(QStringLiteral("rate"), record.value("rate").toObject().toVariantMap());
            if (record.value("at").isDouble()) money.insert(QStringLiteral("at"), record.value("at").toVariant());
        }
        result.insert(key, money);
    }
    return result;
}
QString textOf(const QJsonArray &content)
{
    QString text;
    for (const auto &part : content) {
        const auto block = part.toObject();
        if (block.value("type") == QStringLiteral("text")) text += block.value("text").toString();
    }
    return text;
}
QVariant eventTimestamp(const QJsonValue &value)
{
    if (!value.isDouble()) return {};
    const double time = value.toDouble();
    if (!std::isfinite(time) || time < 0 || time > 9007199254740991.0 || std::floor(time) != time) return {};
    return QVariant::fromValue(qint64(time));
}
QVariantMap displayAttachment(const QJsonObject &reference, bool image)
{
    QVariantMap result;
    for (const auto &key : {QStringLiteral("attachmentId"), QStringLiteral("name")})
        if (reference.value(key).isString()) result.insert(key, reference.value(key).toString());
    if (reference.value("bytes").isDouble()) result.insert(QStringLiteral("bytes"), reference.value("bytes").toVariant());
    if (!image) return result;
    if (reference.value("mediaType").isString()) result.insert(QStringLiteral("mediaType"), reference.value("mediaType").toString());
    for (const auto &key : {QStringLiteral("width"), QStringLiteral("height")})
        if (reference.value(key).isDouble()) result.insert(key, reference.value(key).toVariant());
    const auto dimensions = reference.value("originalDimensions").toObject();
    if (dimensions.value("width").isDouble() && dimensions.value("height").isDouble())
        result.insert(QStringLiteral("originalDimensions"), QVariantMap{{"width", dimensions.value("width").toVariant()},
                                                                      {"height", dimensions.value("height").toVariant()}});
    return result;
}
QVariantList displayToolResult(const QJsonArray &content)
{
    QVariantList result;
    for (const auto &part : content) {
        const auto block = part.toObject();
        // A result's rendered text is public. Provider metadata, reasoning and
        // arbitrary structured tool values are not presentation summaries.
        const auto type = block.value("type").toString();
        if (type == "text")
            result.append(QVariantMap{{"type", "text"}, {"text", block.value("text").toString()}});
        else if (type == "image" || type == "file") {
            QVariantMap item{{"type", type}, {"attachment", displayAttachment(block.value("attachment").toObject(), type == "image")}};
            if (type == "image" && block.value("offloaded").toBool()) item.insert(QStringLiteral("offloaded"), true);
            result.append(item);
        }
    }
    return result;
}
template<class F> void visitCompactChunks(const QJsonArray &records, F visit)
{
    for (const auto &value : records) {
        const auto record = value.toObject();
        const auto type = record.value("type").toString();
        if (type == "chunk") { visit(record.value("chunk").toObject()); continue; }
        QString delta;
        if (type == "text-chunks") delta = QStringLiteral("text-delta");
        else if (type == "reasoning-chunks") delta = QStringLiteral("reasoning-delta");
        else if (type == "tool-call-chunks") delta = QStringLiteral("tool-call-delta");
        else continue;
        QString text;
        for (const auto &part : record.value(type == "tool-call-chunks" ? "args" : "texts").toArray()) text += part.toString();
        QJsonObject chunk{{"type", delta}, {"index", record.value("index")}};
        if (type == "tool-call-chunks") {
            chunk.insert("id", record.value("id"));
            chunk.insert("name", record.value("name"));
            chunk.insert("argumentsDelta", text);
        } else chunk.insert("text", text);
        visit(chunk);
    }
}
ChatMessageModel::Message messageRow(const QJsonObject &message, int seq, int turn, const QJsonValue &time)
{
    ChatMessageModel::Message row;
    row.id = message.value("id").toString();
    if (row.id.isEmpty()) row.id = QStringLiteral("event:%1").arg(seq);
    row.seq = seq;
    row.timestampMs = eventTimestamp(time);
    row.turnId = QString::number(turn);
    row.kind = message.value("role").toString();
    row.status = QStringLiteral("complete");
    for (const auto &value : message.value("content").toArray()) {
        const auto block = value.toObject();
        const auto type = block.value("type").toString();
        if (type == "text") row.text += block.value("text").toString();
        else if (type == "reasoning") row.thinking += block.value("text").toString();
        else if (type == "image" || type == "file") {
            auto attachment = displayAttachment(block.value("attachment").toObject(), type == "image");
            attachment.insert(QStringLiteral("type"), type);
            attachment.insert(QStringLiteral("offloaded"), block.value("offloaded").toBool());
            row.attachments.append(attachment);
        }
    }
    return row;
}
bool replayablePrompt(const QJsonObject &prompt)
{
    if (prompt.isEmpty()) return false;
    for (const auto &part : prompt.value("data").toObject().value("content").toArray())
        if (part.toObject().value("type") == QStringLiteral("file")) return false;
    return true;
}
bool readRecords(const QJsonArray &array, QMap<int, QJsonObject> &events)
{
    int previous = -1;
    for (const auto &record : array) {
        const auto event = record.toObject().value("event").toObject();
        const int seq = event.value("seq").toInt(-1);
        if (seq < 0 || event.value("type").toString().isEmpty() || (previous >= 0 && seq != previous + 1)) return false;
        events.insert(seq, event);
        previous = seq;
    }
    return true;
}
QString turnFailure(const QJsonObject &reason)
{
    if (reason.value("kind") == QStringLiteral("completed")) return {};
    const auto error = reason.value("error").toObject();
    const auto code = error.value("code").toString(reason.value("kind").toString());
    const auto message = error.value("message").toString();
    return QObject::tr("模型未完成此图文请求（%1）：%2；原图和文字已保留，请检查会话记录后明确重试。")
        .arg(code, message).left(2048);
}
}

ChatSession::ChatSession(QString id, ChatEngine *engine)
    : QObject(engine), m_engine(engine), m_id(std::move(id)), m_messages(this)
{
    m_waitClock.start();
    m_waitTimer.setInterval(250);
    connect(&m_waitTimer, &QTimer::timeout, this, &ChatSession::tickWaits);
    connect(this, &ChatSession::changed, this, &ChatSession::publishChildTurns);
    m_childFollowTimer.setSingleShot(true);
    m_childFollowTimer.setInterval(1000);
    connect(&m_childFollowTimer, &QTimer::timeout, this, [this] { pumpChildFollows(true); });
}

QString ChatSession::title() const
{
    const auto value = m_projections.value("title").toString();
    return value.isEmpty() ? tr("New session") : value;
}

QString ChatSession::status() const
{
    if (!m_engine->connected()) return QStringLiteral("disconnected");
    if (!m_ready) return m_error.isEmpty() ? QStringLiteral("synchronizing") : QStringLiteral("error");
    if (sending()) return QStringLiteral("sending");
    if (m_running) return QStringLiteral("running");
    return m_error.isEmpty() ? QStringLiteral("idle") : QStringLiteral("error");
}

QString ChatSession::agentPreset() const { return m_projections.value("agentPreset").toString(); }
QVariantMap ChatSession::model() const
{
    const auto selection = m_projections.value("modelSelection").toObject();
    return (selection.value("next").isObject() ? selection.value("next") : selection.value("lastUsed")).toObject().toVariantMap();
}
QVariantList ChatSession::availableModels() const { return m_engine->m_models; }
QVariantMap ChatSession::modelReasoning(const QVariantMap &selection) const
{
    const auto provider = selection.value(QStringLiteral("provider")).toString();
    const auto modelId = selection.value(QStringLiteral("model")).toString();
    if (provider.isEmpty() || modelId.isEmpty()) return {};
    for (const auto &entry : m_engine->m_models) {
        const auto candidate = entry.toMap();
        if (candidate.value(QStringLiteral("provider")).toString() == provider
            && candidate.value(QStringLiteral("id")).toString() == modelId)
            return candidate.value(QStringLiteral("reasoning")).toMap();
    }
    return {};
}
QString ChatSession::reasoningEffort() const
{
    if (!m_ready || !m_engine->connected()) return {};
    const auto selection = model();
    const auto reasoning = modelReasoning(selection);
    // Only a declared native default is knowable. Never substitute a UI default
    // for a missing/unsupported effort, or for an unavailable model catalog.
    const auto effort = selection.value(QStringLiteral("reasoningEffort"),
                                       reasoning.value(QStringLiteral("defaultEffort"))).toString();
    if (effort.isEmpty()) return {};
    for (const auto &option : reasoning.value(QStringLiteral("efforts")).toList())
        if (option.toMap().value(QStringLiteral("id")).toString() == effort) return effort;
    return {};
}
QVariantList ChatSession::reasoningEffortOptions() const
{
    if (!m_ready || !m_engine->connected()) return {};
    return modelReasoning(promptModel()).value(QStringLiteral("efforts")).toList();
}
QVariantMap ChatSession::reasoningEffortTarget() const
{
    if (!m_ready || !m_engine->connected() || m_engine->selectedSession() != this
        || sending() || !m_modelChangeId.isEmpty()) return {};
    const auto selection = promptModel();
    if (modelReasoning(selection).value(QStringLiteral("efforts")).toList().isEmpty()) return {};
    return {{QStringLiteral("sessionId"), m_id}, {QStringLiteral("connectionEpoch"), m_engine->m_epoch},
            {QStringLiteral("selectionGeneration"), m_engine->m_selectionGeneration},
            {QStringLiteral("followEpoch"), m_followEpoch},
            {QStringLiteral("projectionSeq"), m_projectionSeq.value(QStringLiteral("modelSelection"), -1)},
            {QStringLiteral("selection"), selection}};
}
QVariantMap ChatSession::promptModel() const
{
    // lastUsed is display/history information, not a substitute for an absent next route.
    return m_projections.value("modelSelection").toObject().value("next").toObject().toVariantMap();
}
QString ChatSession::imageInputCapability() const
{
    // Names, badges and the deployment default do not describe this Session's route.
    const auto selection = promptModel();
    const auto provider = selection.value(QStringLiteral("provider")).toString();
    const auto id = selection.value(QStringLiteral("model")).toString();
    if (provider.isEmpty() || id.isEmpty()) return QStringLiteral("unknown");
    for (const auto &entry : m_engine->m_models) {
        const auto candidate = entry.toMap();
        if (candidate.value(QStringLiteral("provider")).toString() != provider
            || candidate.value(QStringLiteral("id")).toString() != id) continue;
        const auto modalities = QJsonValue::fromVariant(candidate.value(QStringLiteral("inputModalities")));
        if (!modalities.isArray()) return QStringLiteral("unknown");
        return modalities.toArray().contains(QStringLiteral("image"))
            ? QStringLiteral("supported") : QStringLiteral("unsupported");
    }
    // Stock modelCatalog omits modalities. Only explicit session/prompt invokes
    // the stock Agent's authoritative resolveModelInfo check before admission.
    return QStringLiteral("unknown");
}
QString ChatSession::fileGrantScope() const
{
    return m_ready && m_engine->connected()
        ? m_engine->m_transport->fileGrantScope(m_id, m_workspace, m_engine->m_epoch) : QString();
}
QVariantMap ChatSession::context() const
{
    QVariantMap result;
    for (const auto &key : {QStringLiteral("contextPressure"), QStringLiteral("contextBreakdown"), QStringLiteral("requestContext")})
        if (m_projections.contains(key)) result.insert(key, m_projections.value(key).toVariant());
    return result;
}
void ChatSession::ContextSample::setRoute(const QJsonObject &route)
{
    const auto p = route.value("provider").toString(), m = route.value("model").toString();
    if (provider == p && model == m) return;
    *this = {p, m};
}

QVariantMap ChatSession::contextCapacity() const
{
    if (!m_ready) return {};
    const auto &sample = m_contextSample;
    const auto pressure = m_projections.value("contextPressure").toObject();
    QVariantMap out;
    if (!sample.provider.isEmpty() && !sample.model.isEmpty()) {
        out.insert(QStringLiteral("provider"), sample.provider);
        out.insert(QStringLiteral("model"), sample.model);
        const auto declared = m_engine->m_declaredWindows.value({sample.provider, sample.model}, -1);
        if (declared > 0 && declared == sample.budget) {
            out.insert(QStringLiteral("window"), declared);
            out.insert(QStringLiteral("windowSource"), QStringLiteral("configuration"));
        }
    }
    const auto reported = pressure.value("pressureTokens").toInteger(-1);
    if (sample.reported >= 0) {
        out.insert(QStringLiteral("reportedTokens"), sample.reported);
        const auto projected = pressure.value("projectedTokens").toInteger(-1);
        const int cut = m_projectionSeq.value(QStringLiteral("contextPressure"), -1);
        if (projected >= 0 && reported == sample.reported && cut >= sample.usageSeq && cut <= m_cursor)
            out.insert(QStringLiteral("projectedTokens"), projected);
    } else if (out.isEmpty() && m_requestAccounting.isEmpty() && reported > 0) {
        // A bounded history page may not contain the source of the last sample.
        // Its usage is still real, but it cannot be labelled with a model/percentage.
        out.insert(QStringLiteral("reportedTokens"), reported);
    }
    return out;
}

QVariantMap ChatSession::usage() const
{
    const auto totals = m_projections.value("tokenUsage").toObject();
    QVariantMap result;
    for (auto it = totals.begin(); it != totals.end(); ++it) {
        const auto n = it.value().toInteger(-1);
        if (n > 0 || (n == 0 && m_explicitZeroCounters.contains(it.key()))) result.insert(it.key(), n);
    }
    return result; // An initialized, never-observed bucket is not a measured zero.
}
QVariantMap ChatSession::cost() const { return hostMoney(m_projections.value("cost"), MoneyUnits::Legacy); }
QVariantMap ChatSession::requestAccounting() const
{
    if (!m_ready) return {};
    // A loaded request (even one without usage) supersedes the projection fallback.
    if (!m_requestAccounting.isEmpty()) return m_requestAccounting;
    const auto last = m_projections.value("sessionStats").toObject().value("lastUsage");
    return last.isObject() ? settledAccounting(last.toObject()) : QVariantMap{};
}
QVariantMap ChatSession::reportedTotals() const
{
    QVariantMap result;
    if (!m_ready) return result;
    const auto totals = m_projections.value("sessionStats").toObject().value("reportedTotals").toObject();
    for (auto it = totals.constBegin(); it != totals.constEnd(); ++it) {
        const auto value = it.value();
        if (DshCurrency::isCode(it.key()) && (value.isNull() || validAmount(value.toDouble(-1))))
            result.insert(it.key(), value.toVariant()); // Preserve the Host's bucket, including an unknown sum.
    }
    return result;
}
QVariantMap ChatSession::permissions() const
{
    auto result = m_projections.value("permissions").toObject().toVariantMap();
    if (m_engine->m_permissionCatalog.contains(QStringLiteral("options")))
        result.insert(QStringLiteral("options"), m_engine->m_permissionCatalog.value(QStringLiteral("options")));
    return result;
}

QVariantList ChatSession::queuedMessages() const
{
    QVariantList result;
    const auto inbox = m_projections.value("inbox").toObject();
    for (const auto &target : {QStringLiteral("next-turn"), QStringLiteral("next-step")}) {
        for (const auto &value : inbox.value(target).toArray()) {
            const auto message = value.toObject();
            auto row = message.toVariantMap();
            row.insert(QStringLiteral("itemId"), message.value("id").toString());
            row.insert(QStringLiteral("text"), textOf(message.value("content").toArray()));
            row.insert(QStringLiteral("target"), target);
            result.append(row);
        }
    }
    return result;
}

QVariantList ChatSession::pendingRequests() const
{
    QVariantList result;
    for (const auto &request : m_requests) result.append(request.card);
    return result;
}

quint64 ChatSession::approvalIntent() const
{
    return m_ready && m_engine->m_chatViewActive && m_engine->selectedSession() == this ? m_approvalIntent : 0;
}

bool ChatSession::hasPendingApproval(const QString &eventId, quint64 epoch) const
{
    if (!m_engine->connected() || epoch != m_engine->connectionEpoch()) return false;
    const auto it = m_requests.constFind(eventId);
    return it != m_requests.cend() && it->epoch == epoch
        && it->card.value(QStringLiteral("kind")) == QStringLiteral("approval")
        && it->card.value(QStringLiteral("state")) == QStringLiteral("pending");
}

void ChatSession::setMode(const QString &mode)
{
    if (mode != "queue" && mode != "steer") { fail(tr("Prompt mode must be queue or steer.")); return; }
    if (m_mode == mode) return;
    m_mode = mode;
    emit changed();
}

void ChatSession::updateSummary(const QJsonObject &summary)
{
    if (summary.contains("cwd")) m_cwd = summary.value("cwd").toString();
    // An inventory reply can arrive after a newer session/activity notification.
    m_updatedAtMs = qMax(m_updatedAtMs, summary.value("updatedAt").toInteger(-1));
    if (!m_ready) m_running = summary.value("running").toBool();
    applyProjections(summary.value("projections").toObject());
    emit changed();
}

void ChatSession::applyProjections(const QJsonObject &projections, bool force)
{
    if (!projections.value("values").isObject()) return;
    const auto values = projections.value("values").toObject();
    const int seq = projections.value("asOfSeq").toInt(-1);
    if (force) {
        for (const auto &key : m_projections.keys()) {
            if (!values.contains(key) && m_projectionSeq.value(key, -1) <= seq) {
                m_projections.remove(key);
                m_projectionSeq.remove(key);
            }
        }
    }
    for (auto it = values.constBegin(); it != values.constEnd(); ++it) {
        if (seq >= m_projectionSeq.value(it.key(), -1)) {
            m_projections.insert(it.key(), it.value());
            m_projectionSeq.insert(it.key(), seq);
        }
    }
    if (!m_observedParent) reconcileQuestions();
    reconcileChildren();
    if (m_observedParent && seq > m_cursor && values.contains("subagentTiming"))
        m_observedParent->queueChildFollow(this, true);
    if (!m_sendId.isEmpty() && !m_sendSubmitted) checkSendTarget(m_sendId);
    emit changed();
}

void ChatSession::applyProjection(const QString &key, const QJsonValue &value, int seq)
{
    if (key.isEmpty() || seq < m_projectionSeq.value(key, -1)) return;
    m_projections.insert(key, value);
    m_projectionSeq.insert(key, seq);
    if (!m_observedParent && key == "userQuestions") reconcileQuestions();
    if (key == "subagentCatalog") reconcileChildren();
    if (m_observedParent && key == "subagentTiming" && seq > m_cursor)
        m_observedParent->queueChildFollow(this, true);
    if (key == "modelSelection" && !m_sendId.isEmpty() && !m_sendSubmitted) checkSendTarget(m_sendId);
    emit changed();
}

void ChatSession::beginFollow()
{
    ++m_approvalIntent;
    ++m_followEpoch;
    m_followId.clear();
    m_ready = false;
    if (m_observedParent) m_childNeedsRefresh = true;
    stopChildren();
    m_snapshotLoading = false;
    m_loadingHistory = false;
    m_buffered.clear();
    m_messages.setActions(false);
    updateWaitClaims(false);
    m_waitTimer.stop();
    if (!m_sendId.isEmpty()) finishSend(m_sendId, tr("Session synchronization changed; check history before resubmitting this prompt."));
    emit changed();
}

void ChatSession::lost(const QString &reason)
{
    m_cancellationPending = false;
    beginFollow();
    m_modelChangeId.clear();
    m_waitTimer.stop();
    for (auto it = m_requests.begin(); it != m_requests.end(); ++it) {
        it->waitStream.clear();
        it->deadline = -1;
        if (it->card.value(QStringLiteral("state")) != QStringLiteral("resolved"))
            it->card.insert(QStringLiteral("state"), QStringLiteral("stale"));
    }
    if (!m_branchId.isEmpty()) {
        m_branchId.clear();
        fail(tr("Connection changed while branching; inspect host sessions before retrying."));
    }
    if (!m_sendId.isEmpty()) finishSend(m_sendId, tr("Connection changed; delivery is unknown. Check host history before resending."));
    if (!reason.isEmpty() && m_watched) setError(reason);
    emit changed();
}

void ChatSession::setError(const QString &message, const QString &requestId)
{
    m_error = message;
    m_errorRequestId = requestId;
}

void ChatSession::fail(const QString &reason)
{
    if (!m_observedParent) { m_engine->fail(m_id, reason); return; }
    setError(reason);
    m_ready = false;
    m_childNeedsRefresh = false;
    emit changed();
}

void ChatSession::resync(const QString &reason)
{
    m_engine->cancelStream(m_followId);
    beginFollow();
    if (m_observedParent) m_childNeedsRefresh = false; // Admission waits for the scoped retry below.
    setError(reason);
    emit changed();
    if (++m_followFailures >= 6) {
        fail(tr("Session synchronization failed repeatedly: %1").arg(reason));
        return;
    }
    const auto epoch = m_followEpoch;
    QTimer::singleShot(m_followFailures == 1 ? 0 : std::min(4000, 200 * (1 << m_followFailures)), this, [this, epoch] {
        if (epoch != m_followEpoch || !m_engine->connected()) return;
        if (m_observedParent) m_observedParent->queueChildFollow(this);
        else m_engine->reopen(this);
    });
}

void ChatSession::receive(const QJsonObject &item)
{
    if (m_snapshotLoading) {
        if (m_buffered.size() >= 4096) { resync(tr("History repair could not keep up with the session stream.")); return; }
        m_buffered.append(item);
        return;
    }
    const auto type = item.value("type").toString();
    if (!m_ready) {
        if (type != "snapshot") { resync(tr("Session follow did not begin with a snapshot.")); return; }
        acceptSnapshot(item);
        return;
    }
    if (type == "snapshot") { resync(tr("Unexpected second session snapshot.")); return; }
    if (type == "event") {
        const auto event = item.value("event").toObject();
        const int seq = event.value("seq").toInt(-1);
        if (seq < 0) { resync(tr("Host sent an invalid event sequence.")); return; }
        if (seq <= m_cursor) return;
        if (seq != m_cursor + 1) { resync(tr("Session history has a gap; requesting a new snapshot.")); return; }
        m_cursor = seq;
        m_events.insert(seq, event);
        applyEvent(event);
        m_followFailures = 0;
    } else if (type == "assistant-stream") {
        if (!applyAssistant(item.value("frame").toObject())) {
            resync(tr("Assistant stream continuity was lost; requesting a new snapshot."));
            return;
        }
        m_followFailures = 0;
    }
}

void ChatSession::acceptSnapshot(const QJsonObject &snapshot)
{
    const auto header = snapshot.value("header").toObject();
    if (header.value("id").toString() != m_id || !snapshot.value("records").isArray() || !snapshot.value("cursor").isDouble()) {
        resync(tr("Host returned a snapshot for an invalid session."));
        return;
    }
    if (m_observedParent) {
        const auto identity = snapshot.value("projections").toObject().value("values").toObject().value("subagent").toObject();
        const auto mode = identity.value("mode").toString();
        const int descriptor = identity.value("seq").toInt(-1);
        if (header.value("origin") != QStringLiteral("subagent")
            || header.value("parentSession").toString() != m_observedParent->m_id
            || descriptor < 0 || descriptor > snapshot.value("cursor").toInt(-1)
            || (mode != "one-shot" && mode != "continuable")
            || (m_childMode != "unknown" && mode != m_childMode)) {
            m_engine->cancelStream(m_followId);
            beginFollow();
            fail(tr("The child snapshot does not prove the requested parent and identity."));
            return;
        }
        // The public subagent address is also checked by the Host against its
        // own descriptor suffix. Never render a fork's inherited parent prefix.
        m_childDescriptorSeq = descriptor;
        m_childPreset = header.value("agentPreset").toString();
    }
    QMap<int, QJsonObject> records;
    const int cursor = snapshot.value("cursor").toInt(-1);
    if (!readRecords(snapshot.value("records").toArray(), records)
        || (!records.isEmpty() && records.lastKey() != cursor) || cursor < -1) {
        resync(tr("Host snapshot history is not contiguous."));
        return;
    }
    if (m_cursor >= 0 && cursor < m_cursor) {
        resync(tr("Host snapshot went backwards; refusing to discard acknowledged history."));
        return;
    }
    const int first = records.isEmpty() ? cursor + 1 : records.firstKey();
    if (m_cursor >= 0 && cursor > m_cursor && first > m_cursor + 1) {
        m_snapshotLoading = true;
        repairSnapshot(snapshot, std::move(records), first, m_followEpoch);
    } else finishSnapshot(snapshot, records);
}

void ChatSession::repairSnapshot(QJsonObject snapshot, QMap<int, QJsonObject> records, int before, quint64 epoch)
{
    const int through = snapshot.value("cursor").toInt();
    m_engine->call(QStringLiteral("session/page"), request({{"address", followAddress()}, {"throughSeq", through},
                   {"beforeSeq", before}, {"maxMessages", 500}}), this,
                   [this, snapshot, records = std::move(records), before, epoch](QJsonValue value, const QString &error) mutable {
        if (epoch != m_followEpoch) return;
        if (!error.isEmpty()) { resync(error); return; }
        QMap<int, QJsonObject> page;
        const auto response = value.toObject();
        if (!response.value("records").isArray() || !readRecords(response.value("records").toArray(), page)
            || page.isEmpty() || page.lastKey() != before - 1 || page.firstKey() >= before) {
            resync(tr("Host could not repair the missing session history."));
            return;
        }
        for (auto it = page.cbegin(); it != page.cend(); ++it)
            if (it.key() > m_cursor) records.insert(it.key(), it.value());
        if (page.firstKey() > m_cursor + 1) {
            if (!response.value("hasMore").toBool()) { resync(tr("Host history repair ended before the gap was filled.")); return; }
            repairSnapshot(snapshot, std::move(records), page.firstKey(), epoch);
            return;
        }
        finishSnapshot(snapshot, records);
    });
}

void ChatSession::finishSnapshot(const QJsonObject &snapshot, const QMap<int, QJsonObject> &records)
{
    const auto header = snapshot.value("header").toObject();
    m_cwd = header.value("cwd").toString();
    const bool hadHistory = !m_events.isEmpty();
    const int oldFirst = hadHistory ? m_events.firstKey() : -1;
    if (!records.isEmpty()) {
        const int first = records.firstKey();
        auto erase = m_events.lowerBound(first);
        while (erase != m_events.end()) erase = m_events.erase(erase);
        for (auto it = records.cbegin(); it != records.cend(); ++it) m_events.insert(it.key(), it.value());
    }
    m_cursor = snapshot.value("cursor").toInt(-1);
    m_hasMore = hadHistory && !records.isEmpty() && oldFirst < records.firstKey()
        ? m_hasMore : snapshot.value("hasMore").toBool();
    m_attemptId.clear();
    setError();
    m_blocks.clear();
    m_attemptCommit = -1;
    rebuildMessages();
    applyProjections(snapshot.value("projections").toObject(), true);
    const auto assistant = snapshot.value("assistantStream").toObject();
    m_revision = assistant.value("revision").toInt();
    if (assistant.value("activeAttempt").isObject()) {
        const auto attempt = assistant.value("activeAttempt").toObject();
        startAttempt(attempt);
        applyCompactStream(attempt.value("stream").toArray());
        m_nextIndex = attempt.value("nextIndex").toInt();
        m_running = true;
    }
    m_snapshotLoading = false;
    m_ready = true;
    m_childNeedsRefresh = false;
    m_messages.setActions(!m_observedParent);
    reconcileChildren();
    if (!m_observedParent) reconcileQuestions();
    updateWaitClaims(m_engine->selectedSessionId() == m_id);
    emit changed();
    const auto buffered = std::exchange(m_buffered, {});
    const auto epoch = m_followEpoch;
    for (const auto &item : buffered) {
        if (epoch != m_followEpoch) break;
        receive(item);
    }
    if (!m_sendId.isEmpty() && !m_pendingContent.isEmpty())
        sendContent(std::exchange(m_pendingContent, {}), m_sendId);
}

void ChatSession::rebuildMessages()
{
    m_messages.clear();
    if (m_observedParent) {
        m_running = false;
        for (auto &run : m_childTurns) {
            run.messages->clear();
            run.status = QStringLiteral("unknown");
            run.seq = -1;
            run.timestampMs = {};
        }
    }
    m_currentTurn = 0;
    m_contextSample = {};
    m_requestAccounting.clear();
    m_explicitZeroCounters.clear();
    for (const auto &event : std::as_const(m_events)) applyEvent(event, true);
    reconcileApprovals();
    for (auto *child : std::as_const(m_children)) child->publishChildTurns();
}

QJsonObject ChatSession::followAddress() const
{
    return m_observedParent
        ? QJsonObject{{"kind", "subagent"}, {"parentSessionId", m_observedParent->m_id},
                      {"childSessionId", m_id}, {"mode", m_childMode}}
        : address(m_id);
}

void ChatSession::stopChildren()
{
    m_childFollowTimer.stop();
    m_childFollowQueue.clear();
    m_childFollowing.clear();
    for (auto *child : std::as_const(m_children)) {
        child->m_childQueued = false;
        m_engine->cancelStream(child->m_followId);
        child->beginFollow();
    }
}

void ChatSession::queueChildFollow(ChatSession *child, bool priority)
{
    if (!child->m_followId.isEmpty()) return;
    child->m_childNeedsRefresh = true;
    if (child->m_childQueued || !m_ready || !m_engine->connected()
        || !m_engine->m_chatViewActive || m_engine->selectedSession() != this) return;
    child->m_childQueued = true;
    if (priority) m_childFollowQueue.prepend(child);
    else m_childFollowQueue.append(child);
    scheduleChildFollows();
}

void ChatSession::scheduleChildFollows()
{
    if (m_childPumpPending) return;
    m_childPumpPending = true;
    QTimer::singleShot(0, this, [this] {
        m_childPumpPending = false;
        pumpChildFollows();
    });
}

void ChatSession::pumpChildFollows(bool rotate)
{
    if (m_observedParent || !m_ready || !m_engine->connected()
        || !m_engine->m_chatViewActive || m_engine->selectedSession() != this) return;
    for (auto it = m_childFollowing.begin(); it != m_childFollowing.end();) {
        auto *child = *it;
        if (!child->m_followId.isEmpty() && child->m_ready && !child->m_running && child->m_attemptId.isEmpty()
            && child->m_projectionSeq.value(QStringLiteral("subagentTiming"), -1) <= child->m_cursor
            && !child->m_projections.value("subagentTiming").toObject().value("active").isObject()) {
            // Catalog entries are durable; a closed child must not retain a
            // permanent follow. Existing control projections wake it on new work.
            m_engine->cancelStream(child->m_followId);
            child->m_followId.clear();
            ++child->m_followEpoch;
        }
        if (child->m_followId.isEmpty()) it = m_childFollowing.erase(it);
        else ++it;
    }
    if (rotate && !m_childFollowQueue.isEmpty() && m_childFollowing.size() >= MaxChildFollows) {
        auto *child = m_childFollowing.takeFirst();
        m_engine->cancelStream(child->m_followId);
        child->beginFollow();
        queueChildFollow(child);
    }
    while (m_childFollowing.size() < MaxChildFollows && !m_childFollowQueue.isEmpty()) {
        auto *child = m_childFollowQueue.takeFirst();
        child->m_childQueued = false;
        m_engine->reopen(child);
        m_childFollowing.append(child);
    }
    // Time-slice only when the selected parent's demand exceeds the bound;
    // paused children remain unknown until a fresh, verified snapshot arrives.
    if (!m_childFollowQueue.isEmpty() && m_childFollowing.size() >= MaxChildFollows) {
        if (!m_childFollowTimer.isActive()) m_childFollowTimer.start();
    } else m_childFollowTimer.stop();
}

void ChatSession::reconcileChildren()
{
    if (m_observedParent || !m_ready || !m_engine->connected()
        || !m_engine->m_chatViewActive || m_engine->selectedSession() != this) return;
    QSet<QString> present;
    for (const auto &value : m_projections.value("subagentCatalog").toArray()) {
        const auto entry = value.toObject();
        const auto id = entry.value("id").toString(), mode = entry.value("mode").toString();
        if (id.isEmpty() || id == m_id || present.contains(id)
            || (mode != "continuable" && mode != "one-shot" && mode != "unknown")) continue;
        present.insert(id);
        auto *child = m_children.value(id);
        if (!child) {
            child = new ChatSession(id, m_engine);
            child->setParent(this);
            child->m_observedParent = this;
            connect(child, &ChatSession::changed, this, &ChatSession::scheduleChildFollows);
            m_children.insert(id, child);
        }
        const bool modeChanged = child->m_childMode != mode;
        child->m_childMode = mode;
        child->m_childLabel = entry.value("label").toString();
        child->publishChildTurns();
        if (modeChanged && !child->m_followId.isEmpty()) {
            m_engine->cancelStream(child->m_followId);
            child->beginFollow();
        }
        if (modeChanged || child->m_childNeedsRefresh) queueChildFollow(child, modeChanged);
    }
    for (auto it = m_children.begin(); it != m_children.end();) {
        if (present.contains(it.key())) { ++it; continue; }
        auto *child = it.value();
        m_engine->cancelStream(child->m_followId);
        child->beginFollow();
        m_childFollowing.removeAll(child);
        m_childFollowQueue.removeAll(child);
        for (const auto &turn : std::as_const(child->m_childTurns)) m_messages.remove(turn.messageId);
        it = m_children.erase(it);
        child->deleteLater();
    }
    scheduleChildFollows();
}

ChatMessageModel &ChatSession::turnMessages(int turn)
{
    if (!m_observedParent || turn <= 0) return m_messages;
    auto &run = m_childTurns[turn];
    if (!run.messages) {
        run.messages = new ChatMessageModel(this);
        const auto key = QString::fromUtf8(QJsonDocument(QJsonArray{m_observedParent->m_id, m_id, turn}).toJson(QJsonDocument::Compact));
        run.messageId = QStringLiteral("child-turn:") + key;
    }
    return *run.messages;
}

void ChatSession::publishChildTurns()
{
    if (!m_observedParent) return;
    for (auto it = m_childTurns.cbegin(); it != m_childTurns.cend(); ++it) {
        const auto status = !m_ready && it->status == "running" ? QStringLiteral("unknown") : it->status;
        const auto name = m_childLabel.isEmpty() ? m_childPreset : m_childLabel;
        const auto *existing = m_observedParent->m_messages.find(it->messageId);
        if (existing && existing->status == status && existing->agentName == name
            && existing->seq == it->seq && existing->timestampMs == it->timestampMs) continue;
        ChatMessageModel::Message row;
        // A child turn is not an activation. The native lifecycle runId has no
        // public journal mapping, so leave runId empty and expose a separate kind.
        row.id = it->messageId;
        row.kind = QStringLiteral("subagent-turn");
        row.parentSessionId = m_observedParent->m_id;
        row.childSessionId = m_id;
        row.agentName = name;
        row.turnId = QString::number(it.key());
        row.seq = it->seq;
        row.timestampMs = it->timestampMs;
        row.status = status;
        row.childMessages = it->messages;
        m_observedParent->m_messages.upsert(std::move(row));
    }
}

int ChatSession::forkPoint(int promptSeq) const
{
    auto it = m_events.constFind(promptSeq);
    if (it == m_events.cend()) return -1;
    int expected = promptSeq - 1;
    while (it != m_events.cbegin()) {
        --it;
        if (it.key() != expected--) return -1;
        const QString type = it.value().value("type").toString();
        if (type != "agent/inbox/spliced" && type != "turn/start" && type != "step/start" && type != "system/message")
            return it.key();
    }
    return -1;
}

void ChatSession::applyEvent(const QJsonObject &event, bool replay)
{
    const int seq = event.value("seq").toInt();
    const auto type = event.value("type").toString();
    const auto data = event.value("data").toObject();
    const int turn = data.value("turn").toInt(m_currentTurn);
    if (m_observedParent) {
        if (seq <= m_childDescriptorSeq || turn <= 0) return;
        if (type != "turn/start" && type != "turn/end" && type != "assistant/message"
            && type != "assistant/attempt" && type != "tool/call" && type != "tool/result") return;
    }
    auto &messages = turnMessages(turn);
    if (m_observedParent && m_childTurns[turn].seq < 0) {
        m_childTurns[turn].seq = seq;
        m_childTurns[turn].timestampMs = eventTimestamp(event.value("time"));
    }
    if (type == "request/header") {
        m_contextSample.setRoute(data.value("header").toObject().value("config").toObject());
    } else if (type == "request/context") {
        m_contextSample.setRoute(data);
        const auto budget = data.value("contextWindow").toInteger(-1);
        if (m_contextSample.budget != budget) m_contextSample.reported = -1;
        m_contextSample.budget = budget;
    } else if (type == "assistant/message" || type == "assistant/attempt") {
        const auto source = data.value("message").toObject().value("source").toObject();
        if (source.value("provider").isString() && source.value("model").isString()) m_contextSample.setRoute(source);
        auto usage = data.value("usage").toObject();
        if (usage.isEmpty()) {
            const auto stream = data.value("stream").toArray();
            for (auto it = stream.constEnd(); it != stream.constBegin();) {
                const auto record = (*--it).toObject();
                if (record.value("type") != "chunk") continue;
                const auto chunk = record.value("chunk").toObject();
                if (chunk.value("type") == "usage") { usage = chunk.value("usage").toObject(); break; }
            }
        }
        const auto input = usage.value("inputTokens").toInteger(-1);
        const auto reads = usage.value("cacheReadTokens").toInteger(), writes = usage.value("cacheWriteTokens").toInteger();
        constexpr qint64 maxTokens = 9007199254740991LL; // Largest exact integer on the Host/QML wire.
        m_requestAccounting = settledAccounting(usage);
        m_requestAccounting.insert(QStringLiteral("seq"), seq);
        if (!m_requestAccounting.contains("provider")) m_requestAccounting.insert(QStringLiteral("provider"), m_contextSample.provider);
        if (!m_requestAccounting.contains("model")) m_requestAccounting.insert(QStringLiteral("model"), m_contextSample.model);
        const auto observed = m_requestAccounting.value("usage").toMap();
        for (auto it = observed.cbegin(); it != observed.cend(); ++it) {
            if (it.value().toLongLong() != 0) continue;
            m_explicitZeroCounters.insert(it.key());
            if (it.key() == "inputTokens") m_explicitZeroCounters.insert(QStringLiteral("uncachedInputTokens"));
        }
        m_contextSample.reported = -1;
        if (!usage.value("missingTokens").toObject().value("input").toBool()
            && input >= 0 && (input > 0 || reads > 0 || writes > 0 || usage.value("zeroTokensReported").toBool()) && input <= maxTokens && reads >= 0 && reads <= maxTokens - input
            && writes >= 0 && writes <= maxTokens - input - reads) {
            m_contextSample.reported = input + reads + writes;
            m_contextSample.usageSeq = seq;
        }
    }
    if (type == "turn/start") {
        m_currentTurn = turn;
        m_running = true;
        if (m_observedParent && turn > 0) {
            auto &run = m_childTurns[turn];
            run.status = QStringLiteral("running");
            run.seq = seq;
            run.timestampMs = eventTimestamp(event.value("time"));
        }
    } else if (type == "turn/end") {
        m_running = false;
        const auto reason = data.value("reason").toObject();
        if (m_observedParent && turn > 0) {
            m_childTurns[turn].status = reason.value("kind") == QStringLiteral("completed") ? QStringLiteral("complete")
                : reason.value("kind") == QStringLiteral("error") ? QStringLiteral("error")
                : reason.value("kind").toString().isEmpty() ? QStringLiteral("unknown") : QStringLiteral("interrupted");
        }
        if (reason.value("kind") == QStringLiteral("error")) {
            ChatMessageModel::Message row;
            row.id = QStringLiteral("error:%1").arg(seq);
            row.kind = QStringLiteral("error");
            row.seq = seq;
            row.timestampMs = eventTimestamp(event.value("time"));
            row.turnId = QString::number(turn);
            row.status = QStringLiteral("error");
            const auto failure = reason.value("error").toObject();
            row.text = tr("模型处理失败（%1）：%2").arg(failure.value("code").toString(), failure.value("message").toString());
            messages.upsert(std::move(row));
        }
        if (!m_observedParent) messages.markTurnEnd(turn);
        settleImageTurn(turn, reason);
    } else if (type == "user/message") {
        const auto source = data.value("source").toObject().value("kind").toString();
        const auto requestId = data.value("source").toObject().value("rpcId").toString();
        if (!m_observedParent) m_engine->observeVersionMessage(this, event);
        if (source == "user" && m_currentTurn > 0) {
            auto pending = m_imagePrompts.find(requestId);
            if (pending != m_imagePrompts.end()) pending->turn = m_currentTurn;
        }
        if (!m_observedParent && (source == "user" || source == "user-question-reply")) {
            auto row = messageRow(data, seq, m_currentTurn, event.value("time"));
            row.kind = QStringLiteral("user");
            row.canEdit = source == "user" && forkPoint(seq) >= 0 && replayablePrompt(event);
            row.canRetry = row.canEdit;
            messages.upsert(std::move(row));
        }
    } else if (type == "assistant/message") {
        const auto message = data.value("message").toObject();
        auto row = messageRow(message, seq, turn, event.value("time"));
        row.kind = QStringLiteral("assistant");
        if (data.value("interrupted").toBool()) row.status = QStringLiteral("interrupted");
        const auto prompt = promptBefore(seq);
        row.canRetry = replayablePrompt(prompt) && forkPoint(prompt.value("seq").toInt(-1)) >= 0;
        const bool active = !m_attemptId.isEmpty() && turn == m_attemptTurn && data.value("step").toInt() == m_attemptStep;
        if (!row.text.isEmpty() || !row.thinking.isEmpty() || !row.attachments.isEmpty())
            messages.upsert(std::move(row), active ? QStringLiteral("stream:") + m_attemptId : QString());
        else if (active) messages.remove(QStringLiteral("stream:") + m_attemptId);
        if (active) m_attemptCommit = seq;
        for (const auto &value : message.value("content").toArray()) {
            const auto block = value.toObject();
            if (block.value("type") != QStringLiteral("tool-call")) continue;
            ChatMessageModel::Message tool;
            tool.id = QStringLiteral("tool:") + block.value("id").toString();
            tool.kind = QStringLiteral("tool");
            tool.seq = seq;
            tool.timestampMs = eventTimestamp(event.value("time"));
            tool.turnId = QString::number(turn);
            tool.toolName = block.value("name").toString();
            tool.toolArguments = block.value("arguments").toString();
            tool.status = QStringLiteral("pending");
            messages.upsert(std::move(tool));
        }
        if (!replay && data.value("usage").isObject() && m_projectionSeq.value(QStringLiteral("tokenUsage"), -1) < seq) {
            auto total = m_projections.value("tokenUsage").toObject();
            const auto used = data.value("usage").toObject();
            for (const auto &key : {QStringLiteral("outputTokens"), QStringLiteral("cacheReadTokens"), QStringLiteral("cacheWriteTokens")})
                if (used.contains(key)) total.insert(key, total.value(key).toDouble() + used.value(key).toDouble());
            if (used.contains("inputTokens")) total.insert("uncachedInputTokens", total.value("uncachedInputTokens").toDouble() + used.value("inputTokens").toDouble());
            applyProjection(QStringLiteral("tokenUsage"), total, seq);
        }
    } else if (type == "assistant/attempt") {
        const bool active = !m_attemptId.isEmpty() && m_attemptTurn == turn && m_attemptStep == data.value("step").toInt();
        const QString streamId = active ? QStringLiteral("stream:") + m_attemptId : QString();
        ChatMessageModel::Message row;
        if (active) {
            m_attemptCommit = seq;
            if (const auto *live = messages.find(streamId)) row = *live;
        }
        if (row.text.isEmpty() && row.thinking.isEmpty()) {
            // A failed attempt has no assistant/message. Decode the retained prefix
            // without running live-frame handlers or replaying tool calls on reopen.
            QMap<int, Block> blocks;
            visitCompactChunks(data.value("stream").toArray(), [&](const QJsonObject &chunk) {
                const auto kind = chunk.value("type");
                const int index = chunk.value("index").toInt();
                if (kind == "text-delta" || kind == "reasoning-delta") {
                    auto &b = blocks[index];
                    b.type = kind == "text-delta" ? QStringLiteral("text") : QStringLiteral("reasoning");
                    b.text += chunk.value("text").toString();
                } else if (kind == "block-end") {
                    const auto final = chunk.value("block").toObject();
                    auto &b = blocks[index];
                    b.type = final.value("type").toString();
                    b.text = final.value("text").toString();
                }
            });
            for (const auto &b : std::as_const(blocks)) {
                if (b.type == "text") row.text += b.text;
                else if (b.type == "reasoning") row.thinking += b.text;
            }
        }
        if (!row.text.isEmpty() || !row.thinking.isEmpty()) {
            row.id = QStringLiteral("attempt:%1").arg(seq);
            row.kind = QStringLiteral("assistant");
            row.turnId = QString::number(turn);
            row.seq = seq;
            row.timestampMs = eventTimestamp(event.value("time"));
            row.streaming = false;
            row.status = QStringLiteral("interrupted");
            messages.upsert(std::move(row), streamId);
        } else if (active) messages.remove(streamId);
    } else if (type == "tool/call") {
        const auto callId = data.value("callId").toString();
        if (callId.isEmpty()) return;
        const QString id = QStringLiteral("tool:") + callId;
        ChatMessageModel::Message row;
        if (const auto *existing = messages.find(id)) row = *existing;
        row.id = id;
        row.kind = QStringLiteral("tool");
        row.seq = seq;
        row.timestampMs = eventTimestamp(event.value("time"));
        row.turnId = QString::number(turn);
        row.toolName = data.value("name").toString();
        row.toolArguments = data.value("arguments").toString();
        row.streaming = false;
        row.status = QStringLiteral("running");
        messages.upsert(std::move(row));
    } else if (type == "tool/result") {
        const auto message = data.value("message").toObject();
        const auto callId = message.value("toolCallId").toString();
        if (callId.isEmpty()) return;
        const QString id = QStringLiteral("tool:") + callId;
        ChatMessageModel::Message row;
        if (const auto *existing = messages.find(id)) row = *existing;
        row.id = id;
        row.kind = QStringLiteral("tool");
        row.seq = seq; // A fork from this card includes the result it displays.
        row.timestampMs = eventTimestamp(event.value("time"));
        row.turnId = QString::number(turn);
        row.text = textOf(message.value("content").toArray());
        row.toolResult = displayToolResult(message.value("content").toArray());
        row.streaming = false;
        // A stopped turn may also contain successful calls and ordinary failures.
        // Only this call's durable result identifies an interruption, including on replay.
        const auto error = data.value("error");
        const auto code = error.toObject().value("code");
        if (code == "WEB_ABORTED" || code == "ABORTED" || code == "ABORTED_BEFORE_DISPATCH")
            row.status = QStringLiteral("interrupted");
        else
            row.status = message.value("isError").toBool() || error.isObject() ? QStringLiteral("error") : QStringLiteral("complete");
        messages.upsert(std::move(row));
        if (!replay) {
            QStringList resolved;
            for (auto it = m_requests.cbegin(); it != m_requests.cend(); ++it)
                if (it->card.value(QStringLiteral("callId")).toString() == callId && !it->continued
                    && it->card.value(QStringLiteral("kind")) != QStringLiteral("approval")) resolved.append(it.key());
            for (const auto &eventId : resolved) resolveRequest(eventId);
        }
    }
    if (!replay && (type == "approval/asked" || type == "approval/decided" || type == "tool/result"))
        reconcileApprovals();
    if (!replay) {
        if (type == "session/title") applyProjection(QStringLiteral("title"), data.value("title"), seq);
        else if (type == "model/selection") {
            auto selection = m_projections.value("modelSelection").toObject();
            selection.insert("next", data);
            applyProjection(QStringLiteral("modelSelection"), selection, seq);
        } else if (type == "request/context") applyProjection(QStringLiteral("requestContext"), data, seq);
        else if (type == "permission/preset") {
            auto permission = m_projections.value("permissions").toObject();
            permission.insert("currentValue", data.value("preset"));
            applyProjection(QStringLiteral("permissions"), permission, seq);
        } else if (type == "agent/inbox/spliced" && m_projectionSeq.value(QStringLiteral("inbox"), -1) < seq) {
            auto inbox = m_projections.value("inbox").toObject();
            const auto target = data.value("target").toString();
            auto queue = inbox.value(target).toArray();
            const int start = data.value("start").toInt();
            const int removed = data.value("removedCount").toInt();
            if (start < 0 || start > queue.size() || removed < 0 || start + removed > queue.size()) {
                resync(tr("Host inbox changed without a complete baseline."));
                return;
            }
            for (int i = 0; i < removed; ++i) queue.removeAt(start);
            const auto inserted = data.value("inserted").toArray();
            for (int i = 0; i < inserted.size(); ++i) queue.insert(start + i, inserted.at(i));
            inbox.insert(target, queue);
            applyProjection(QStringLiteral("inbox"), inbox, seq);
        }
        if (m_engine->selectedSessionId() != m_id && (type == "assistant/message" || type == "tool/result")) m_unread = true;
        emit changed();
    }
}

void ChatSession::startAttempt(const QJsonObject &attempt)
{
    if (!m_attemptId.isEmpty() && m_attemptCommit < 0) turnMessages(m_attemptTurn).remove(QStringLiteral("stream:") + m_attemptId);
    m_attemptId = attempt.value("attemptId").toString();
    m_attemptTurn = attempt.value("turn").toInt();
    m_attemptStep = attempt.value("step").toInt();
    m_attemptCommit = -1;
    m_nextIndex = 0;
    m_blocks.clear();
    if (m_observedParent && m_attemptTurn > 0) {
        turnMessages(m_attemptTurn);
        m_childTurns[m_attemptTurn].status = QStringLiteral("running");
    }
    renderAttempt();
    publishChildTurns();
}

void ChatSession::renderAttempt()
{
    if (m_attemptId.isEmpty() || m_attemptCommit >= 0) return;
    auto &messages = turnMessages(m_attemptTurn);
    ChatMessageModel::Message row;
    row.id = QStringLiteral("stream:") + m_attemptId;
    row.kind = QStringLiteral("assistant");
    row.turnId = QString::number(m_attemptTurn);
    row.streaming = true;
    row.status = QStringLiteral("streaming");
    for (const auto &block : m_blocks) {
        if (block.type == "text") row.text += block.text;
        else if (block.type == "reasoning") row.thinking += block.text;
        else if (block.type == "tool-call" && !block.id.isEmpty()) {
            ChatMessageModel::Message tool;
            tool.id = QStringLiteral("tool:") + block.id;
            tool.kind = QStringLiteral("tool");
            tool.turnId = row.turnId;
            tool.toolName = block.name;
            tool.toolArguments = block.arguments;
            tool.streaming = true;
            tool.status = QStringLiteral("streaming");
            messages.upsert(std::move(tool));
        }
    }
    messages.upsert(std::move(row));
}

void ChatSession::applyChunk(const QJsonObject &chunk)
{
    const auto type = chunk.value("type").toString();
    const int index = chunk.value("index").toInt();
    auto &messages = turnMessages(m_attemptTurn);
    if (type == "block-start") {
        m_blocks[index].type = chunk.value("blockType").toString();
    } else if (type == "text-delta" || type == "reasoning-delta") {
        auto &block = m_blocks[index];
        block.type = type == "text-delta" ? QStringLiteral("text") : QStringLiteral("reasoning");
        const auto text = chunk.value("text").toString();
        block.text += text;
        messages.appendDelta(QStringLiteral("stream:") + m_attemptId, text, type == "reasoning-delta");
    } else if (type == "tool-call-delta") {
        auto &block = m_blocks[index];
        block.type = QStringLiteral("tool-call");
        if (!chunk.value("id").toString().isEmpty()) block.id = chunk.value("id").toString();
        if (chunk.value("name").isString()) block.name = chunk.value("name").toString();
        block.arguments += chunk.value("argumentsDelta").toString();
        if (!block.id.isEmpty()) {
            ChatMessageModel::Message row;
            row.id = QStringLiteral("tool:") + block.id;
            row.kind = QStringLiteral("tool");
            row.toolName = block.name;
            row.toolArguments = block.arguments;
            row.turnId = QString::number(m_attemptTurn);
            row.streaming = true;
            row.status = QStringLiteral("streaming");
            messages.upsert(std::move(row));
        }
    } else if (type == "block-end") {
        const auto value = chunk.value("block").toObject();
        auto &block = m_blocks[index];
        block.type = value.value("type").toString();
        block.text = value.value("text").toString();
        block.id = value.value("id").toString();
        block.name = value.value("name").toString();
        block.arguments = value.value("arguments").toString();
        renderAttempt();
    } else if (type == "finish") {
        const auto reason = chunk.value("reason").toObject();
        if (reason.value("kind") == QStringLiteral("error")) {
            const auto error = reason.value("failure").toObject().value("message").toString();
            if (!error.isEmpty()) fail(error);
        }
    }
}

void ChatSession::applyCompactStream(const QJsonArray &records)
{
    visitCompactChunks(records, [this](const QJsonObject &chunk) { applyChunk(chunk); });
}

bool ChatSession::applyAssistant(const QJsonObject &frame)
{
    const int revision = frame.value("revision").toInt(-1);
    if (revision != m_revision + 1) return false;
    const QString type = frame.value("type").toString();
    const QString attemptId = frame.value("attemptId").toString();
    if (attemptId.isEmpty()) return false;
    if (type == "start") {
        if (!m_attemptId.isEmpty()) return false;
        startAttempt(frame);
    } else {
        if (m_attemptId != attemptId || frame.value("index").toInt(-1) != m_nextIndex) return false;
        if (type == "chunk") {
            if (m_attemptCommit >= 0) return false;
            applyChunk(frame.value("chunk").toObject());
            ++m_nextIndex;
        } else if (type == "end") {
            const auto outcome = frame.value("outcome").toObject();
            if (outcome.value("kind") == QStringLiteral("committed")) {
                if (m_attemptCommit != outcome.value("seq").toInt(-1)) return false;
            } else {
                auto &messages = turnMessages(m_attemptTurn);
                messages.remove(QStringLiteral("stream:") + m_attemptId);
                for (const auto &block : m_blocks) {
                    if (!block.id.isEmpty()) {
                        const auto *row = messages.find(QStringLiteral("tool:") + block.id);
                        if (row && row->streaming) messages.remove(row->id);
                    }
                }
            }
            m_attemptId.clear();
            m_blocks.clear();
            m_attemptCommit = -1;
        } else return false;
    }
    m_revision = revision;
    return true;
}

bool ChatSession::canAct()
{
    if (m_observedParent) return false; // Child observation never admits execution or control.
    if (!m_engine->requireConnection(m_id)) return false;
    if (!m_ready) { fail(tr("Wait for this session's fresh snapshot before changing it.")); return false; }
    return true;
}

bool ChatSession::send(const QString &text, const QVariantList &attachments)
{
    if (!canAct()) return false;
    if (m_cancellationPending) {
        fail(tr("Wait for the host to acknowledge cancellation before submitting another prompt; your draft is unchanged."));
        return false;
    }
    if (!m_modelChangeId.isEmpty()) {
        fail(tr("目标模型正在切换；未读取附件、上传或发送，原图和文字已保留，请等待确认后明确重试"));
        return false;
    }
    if (m_engine->selectedSession() != this) {
        fail(tr("目标会话已改变；未发送，原图和文字仍留在原会话草稿中"));
        return false;
    }
    if (sending()) { fail(tr("A prompt is already being uploaded or submitted in this session.")); return false; }
    if (text.trimmed().isEmpty() && attachments.isEmpty()) { fail(tr("Enter text or attach a file before sending.")); return false; }
    QList<DshTransport::Attachment> prepared;
    QVariantList originals;
    bool hasImages = false;
    prepared.reserve(attachments.size());
    originals.reserve(attachments.size());
    // Validate the whole batch locally before uploading even its first file.
    for (const auto &value : attachments) {
        DshTransport::Attachment attachment;
        QString error;
        if (!DshTransport::prepareAttachment(value.toMap(), m_id, fileGrantScope(), attachment, error)) { fail(error); return false; }
        hasImages |= attachment.content.value("type") == QStringLiteral("image");
        originals.append(attachment.original);
        prepared.append(std::move(attachment));
    }
    if (hasImages && imageInputCapability() == QStringLiteral("unsupported")) {
        fail(tr("目标会话的模型不支持图像；未上传或发送，原图和文字已保留"));
        return false;
    }
    const QString requestId = m_sendId = uuid();
    m_sendModel = promptModel();
    m_sendGrantScope = fileGrantScope();
    m_sendTargetBound = true;
    m_sendSubmitted = false;
    m_sendHasImages = hasImages;
    if (hasImages) m_imagePrompts.insert(m_sendId, {text, originals});
    setError();
    QJsonArray content;
    if (!text.isEmpty()) content.append(QJsonObject{{"type", "text"}, {"text", text}});
    emit sendStarted(requestId);
    emit changed();
    uploadNext(std::move(prepared), 0, std::move(content), requestId, m_engine->m_epoch);
    return true;
}

bool ChatSession::checkSendTarget(const QString &requestId)
{
    if (requestId.isEmpty() || m_sendId != requestId) return false;
    if (m_engine->selectedSession() != this || (m_sendTargetBound && (m_sendModel != promptModel()
        || m_sendGrantScope != fileGrantScope()))) {
        finishSend(requestId, tr("目标会话或模型已改变；未提交图文请求，内容已保留，请检查目标后明确重试"));
        return false;
    }
    if (m_sendHasImages && imageInputCapability() == QStringLiteral("unsupported")) {
        finishSend(requestId, tr("目标会话的模型不支持图像；未提交图文请求，原图和文字已保留"));
        return false;
    }
    return true;
}

void ChatSession::abandonPreparation()
{
    if (!m_sendId.isEmpty() && !m_sendSubmitted)
        finishSend(m_sendId, tr("目标会话已改变；未提交请求，内容已保留，请在原会话明确重试"));
    if (!m_branchId.isEmpty()) {
        m_branchId.clear();
        fail(tr("目标会话已改变；已停止准备历史图文，未提交替换请求"));
    }
}

void ChatSession::uploadNext(QList<DshTransport::Attachment> attachments, int index, QJsonArray content,
                             const QString &requestId, quint64 epoch)
{
    if (epoch != m_engine->m_epoch || !checkSendTarget(requestId)) return;
    if (index == attachments.size()) { sendContent(std::move(content), requestId); return; }
    const auto attachment = attachments.at(index);
    m_engine->m_transport->uploadPrepared(m_id, m_sendGrantScope, attachment, this,
        [this, attachments = std::move(attachments), index, content = std::move(content), requestId, epoch](QJsonValue value, const QString &error) mutable {
            if (m_sendId != requestId || epoch != m_engine->m_epoch) return;
            if (!error.isEmpty()) { finishSend(requestId, error); return; }
            const auto block = value.toObject();
            const auto type = block.value("type").toString();
            if ((type != "file" && type != "image" && type != "text")
                || (type == "file" && block.value("receiptId").toString().isEmpty())) {
                finishSend(requestId, tr("The attachment upload did not return a usable content receipt."));
                return;
            }
            content.append(block);
            uploadNext(std::move(attachments), index + 1, std::move(content), requestId, epoch);
        }, [this, requestId, epoch] { return epoch == m_engine->m_epoch && checkSendTarget(requestId); });
}

void ChatSession::rememberImagePrompt(const QString &requestId, const QJsonArray &content)
{
    if (m_imagePrompts.contains(requestId)) return;
    ImagePrompt prompt;
    prompt.text = textOf(content);
    for (const auto &value : content) {
        const auto block = value.toObject();
        if (block.value("type") != QStringLiteral("image")) continue;
        prompt.attachments.append(QVariantMap{{"name", block.value("name").toString()},
            {"mime", block.value("mediaType").toString()},
            {"data", QByteArray::fromBase64(block.value("data").toString().toLatin1())}});
    }
    if (!prompt.attachments.isEmpty()) m_imagePrompts.insert(requestId, std::move(prompt));
}

void ChatSession::sendContent(QJsonArray content, const QString &requestId)
{
    if (requestId.isEmpty() || !m_engine->connected() || m_sendId != requestId) return;
    if (m_cancellationPending) {
        finishSend(requestId, tr("Cancellation is awaiting host acknowledgement; this prompt was not submitted. Retry explicitly after acknowledgement."));
        return;
    }
    if (!m_ready) { m_pendingContent = std::move(content); return; }
    if (!m_sendTargetBound) { m_sendModel = promptModel(); m_sendGrantScope = fileGrantScope(); m_sendTargetBound = true; }
    rememberImagePrompt(requestId, content);
    m_sendHasImages = m_imagePrompts.contains(requestId);
    if (!checkSendTarget(requestId)) return;
    m_sendSubmitted = true;
    auto version = m_engine->m_pendingVersions.find(m_id);
    if (version != m_engine->m_pendingVersions.end() && version->edge.requestId == requestId) version->submitted = true;
    QJsonObject prompt{{"sessionId", m_id}, {"requestId", requestId}, {"mode", m_mode}, {"content", content}};
    // DSH accepts UTC or a named IANA zone, not an empty ID or a local abbreviation.
    const auto zone = QTimeZone::systemTimeZoneId();
    if (zone == "UTC" || (zone.contains('/') && !zone.startsWith('/') && QTimeZone::isTimeZoneIdAvailable(zone)))
        prompt.insert(QStringLiteral("clientTimeZone"), QString::fromUtf8(zone));
    m_engine->callWithDetails(QStringLiteral("session/prompt"), request(prompt), this,
        [this, requestId](QJsonValue value, const QString &error, const QVariantMap &details) {
            finishSend(requestId, !error.isEmpty() ? error : value.toObject().value("accepted").toBool()
                ? QString() : tr("未确认入队。原图和文字已保留，请先核对会话记录再决定是否重试。"), details);
        });
}

void ChatSession::finishSend(const QString &requestId, const QString &error, const QVariantMap &details)
{
    if (requestId != m_sendId) return;
    const QString id = m_sendId;
    QString failure = error;
    if (!failure.isEmpty()) {
        const auto version = m_engine->m_pendingVersions.constFind(m_id);
        if (version != m_engine->m_pendingVersions.cend() && version->edge.requestId == requestId)
            m_engine->m_pendingVersions.remove(m_id);
    }
    auto pending = m_imagePrompts.find(id);
    if (pending != m_imagePrompts.end()) {
        if (failure.isEmpty() && pending->ended) failure = pending->error;
        if (!failure.isEmpty() || pending->ended) m_imagePrompts.erase(pending);
    }
    m_sendId.clear();
    m_pendingContent = {};
    m_sendSubmitted = false;
    m_sendHasImages = false;
    m_sendTargetBound = false;
    m_sendModel.clear();
    m_sendGrantScope.clear();
    if (failure.isEmpty()) {
        emit sendAccepted(id);
    } else {
        // Publish the identity and let the matching draft consume the receipt before rendering the session error.
        setError(failure, id);
        emit sendFailed(id, failure, details);
        emit m_engine->operationFailed(m_id, failure);
    }
    emit changed();
}

void ChatSession::settleImageTurn(int turn, const QJsonObject &reason)
{
    const auto ids = m_imagePrompts.keys();
    for (const auto &id : ids) {
        auto pending = m_imagePrompts.find(id);
        if (pending == m_imagePrompts.end() || pending->turn != turn) continue;
        pending->ended = true;
        pending->error = turnFailure(reason);
        // A fast provider can finish before the admission RPC returns.
        if (m_sendId == id) {
            if (!pending->error.isEmpty()) finishSend(id, pending->error);
            continue;
        }
        const auto prompt = m_imagePrompts.take(id);
        if (!prompt.error.isEmpty()) {
            fail(prompt.error);
            emit imagePromptFailed(id, prompt.error, prompt.text, prompt.attachments);
        }
    }
}

void ChatSession::recoverImagePrompts(const QString &reason)
{
    const auto prompts = std::exchange(m_imagePrompts, {});
    for (auto it = prompts.cbegin(); it != prompts.cend(); ++it)
        emit imagePromptFailed(it.key(), reason, it->text, it->attachments);
}

void ChatSession::cancel()
{
    if (m_cancellationPending || !m_engine->requireConnection(m_id)) return;
    const auto epoch = m_engine->m_epoch;
    // Block new/reentrant submissions before retiring the local send. Native state
    // alone ends running; an accepted cancel may still be draining started tools.
    m_cancellationPending = true;
    setError();
    m_branchId.clear();
    if (!m_sendId.isEmpty()) finishSend(m_sendId, tr("Local submission stopped. Any already-submitted prompt may still be present in host history."));
    emit changed();
    if (epoch != m_engine->m_epoch) return;
    m_engine->call(QStringLiteral("session/cancel"), request({{"sessionId", m_id}}), this,
                   [this](QJsonValue value, const QString &error) {
        m_cancellationPending = false;
        if (!error.isEmpty()) fail(error);
        else if (!value.toObject().value("accepted").toBool()) fail(tr("Host did not accept cancellation."));
        emit changed();
    });
}

void ChatSession::loadOlder()
{
    if (!canAct() || !m_hasMore || m_loadingHistory) return;
    m_loadingHistory = true;
    const auto epoch = m_followEpoch;
    const int before = m_events.isEmpty() ? m_cursor + 1 : m_events.firstKey();
    emit changed();
    m_engine->call(QStringLiteral("session/page"), request({{"address", followAddress()}, {"throughSeq", m_cursor},
                   {"beforeSeq", before}, {"maxMessages", 500},
                   {"turnWindow", QJsonObject{{"minMessages", 50}, {"minTurns", 2}}}}), this,
                   [this, epoch, before](QJsonValue value, const QString &error) {
        if (epoch != m_followEpoch) return;
        m_loadingHistory = false;
        if (!error.isEmpty()) { fail(error); return; }
        const auto response = value.toObject();
        QMap<int, QJsonObject> page;
        if (!response.value("records").isArray() || !readRecords(response.value("records").toArray(), page)
            || (!page.isEmpty() && page.lastKey() != before - 1)
            || (page.isEmpty() && response.value("hasMore").toBool())) {
            fail(tr("Host returned an incomplete older-history page."));
            return;
        }
        for (auto it = page.cbegin(); it != page.cend(); ++it) m_events.insert(it.key(), it.value());
        m_hasMore = response.value("hasMore").toBool();
        rebuildMessages();
        renderAttempt();
        emit changed();
    });
}

QJsonObject ChatSession::promptFor(const QString &messageId) const
{
    const auto *row = m_messages.find(messageId);
    return row ? promptBefore(row->seq) : QJsonObject{};
}

QJsonObject ChatSession::promptBefore(int seq) const
{
    auto it = m_events.upperBound(seq);
    while (it != m_events.cbegin()) {
        --it;
        const auto event = it.value();
        const auto data = event.value("data").toObject();
        if (event.value("type") == QStringLiteral("user/message") && data.value("source").toObject().value("kind") == QStringLiteral("user")) return event;
    }
    return {};
}

void ChatSession::editMessage(const QString &messageId, const QString &text)
{
    if (!canAct()) return;
    const auto *row = m_messages.find(messageId);
    if (!row || row->kind != "user" || !row->canEdit) { fail(tr("Load the preceding history before editing this prompt.")); return; }
    const auto prompt = m_events.value(row->seq);
    const auto data = prompt.value("data").toObject();
    if (prompt.value("type") != QStringLiteral("user/message") || data.value("id").toString() != messageId
        || messageId.isEmpty() || data.value("source").toObject().value("kind") != QStringLiteral("user")) {
        fail(tr("The original user message has no exact durable identity; it cannot be edited."));
        return;
    }
    for (auto it = m_events.cbegin(); it != m_events.cend(); ++it) {
        if (it.key() != row->seq && it.value().value("data").toObject().value("id").toString() == messageId) {
            fail(tr("The host reused the original message identity; it cannot be edited."));
            return;
        }
    }
    branchPrompt(prompt, text, {m_id, messageId, row->seq});
}

void ChatSession::retryMessage(const QString &messageId)
{
    if (!canAct()) return;
    const auto *row = m_messages.find(messageId);
    if (!row || !row->canRetry) { fail(tr("This message has no available original prompt to retry.")); return; }
    const auto prompt = promptFor(messageId);
    branchPrompt(prompt, textOf(prompt.value("data").toObject().value("content").toArray()), {});
}

void ChatSession::branchPrompt(const QJsonObject &prompt, const QString &text, const MessageVersionRef &edited)
{
    if (m_cancellationPending) {
        fail(tr("Wait for the host to acknowledge cancellation before submitting another prompt; your draft is unchanged."));
        return;
    }
    if (m_engine->selectedSession() != this) { fail(tr("Select the original session before branching this prompt.")); return; }
    if (!m_modelChangeId.isEmpty()) {
        fail(tr("目标模型正在切换；未读取历史图像或提交替换请求，请等待确认后明确重试"));
        return;
    }
    if (sending()) { fail(tr("Wait for the current submission before branching this session.")); return; }
    const int prefix = forkPoint(prompt.value("seq").toInt(-1));
    if (prompt.isEmpty() || prefix < 0) { fail(tr("Load older history to locate the exact branch point.")); return; }
    if (!replayablePrompt(prompt)) {
        fail(tr("The host cannot reissue a durable file receipt. Fork this session and reattach the original file."));
        return;
    }
    QJsonArray content, images;
    if (!text.isEmpty()) content.append(QJsonObject{{"type", "text"}, {"text", text}});
    for (const auto &value : prompt.value("data").toObject().value("content").toArray())
        if (value.toObject().value("type") == QStringLiteral("image")) images.append(value);
    if (text.trimmed().isEmpty() && images.isEmpty()) { fail(tr("The replacement prompt cannot be empty.")); return; }
    m_branchId = uuid();
    emit changed();
    prepareBranchImages(prefix, images, 0, content, m_branchId, edited);
}

void ChatSession::prepareBranchImages(int prefix, QJsonArray images, int index, QJsonArray content, const QString &operation,
                                      const MessageVersionRef &edited)
{
    if (operation != m_branchId) return;
    if (index == images.size()) { m_engine->forkAndSend(this, prefix, content, edited); return; }
    const auto attachment = images.at(index).toObject().value("attachment").toObject();
    m_engine->call(QStringLiteral("session/attachment"), request({{"sessionId", m_id}, {"attachment", attachment}}), this,
        [this, prefix, images, index, content = std::move(content), operation, edited](QJsonValue value, const QString &error) mutable {
            if (operation != m_branchId) return;
            const auto response = value.toObject();
            const auto reference = response.value("attachment").toObject();
            if (!error.isEmpty() || response.value("data").toString().isEmpty() || reference.value("mediaType").toString().isEmpty()) {
                m_branchId.clear();
                fail(error.isEmpty() ? tr("The host did not return the original image bytes.") : error);
                return;
            }
            const auto decoded = QByteArray::fromBase64Encoding(response.value("data").toString().toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
            DshTransport::Attachment prepared;
            QString validationError;
            const QVariantMap original{{"data", decoded.decoded}, {"mime", reference.value("mediaType").toString()},
                {"name", reference.value("name").toString()}, {"size", reference.value("bytes").toVariant()}};
            if (!decoded || !DshTransport::prepareAttachment(original, m_id, fileGrantScope(), prepared, validationError)) {
                m_branchId.clear();
                fail(validationError.isEmpty() ? tr("历史图像原件编码损坏；未发送替换请求") : validationError);
                return;
            }
            content.append(prepared.content);
            prepareBranchImages(prefix, images, index + 1, std::move(content), operation, edited);
        });
}

void ChatSession::queueAction(const QString &itemId, const QJsonObject &action)
{
    if (!canAct()) return;
    const auto queue = queuedMessages();
    const auto found = std::find_if(queue.cbegin(), queue.cend(), [&itemId](const QVariant &value) {
        return value.toMap().value(QStringLiteral("itemId")).toString() == itemId;
    });
    if (found == queue.cend()) { fail(tr("That queued prompt is no longer present.")); return; }
    m_engine->call(QStringLiteral("session/updateQueue"), request({{"sessionId", m_id}, {"itemId", itemId}, {"action", action}}), this,
                   [this](QJsonValue, const QString &error) { if (!error.isEmpty()) fail(error); });
}
void ChatSession::editQueued(const QString &itemId, const QString &text)
{
    queueAction(itemId, {{"kind", "edit"}, {"content", QJsonArray{QJsonObject{{"type", "text"}, {"text", text}}}}});
}
void ChatSession::removeQueued(const QString &itemId) { queueAction(itemId, {{"kind", "remove"}}); }
void ChatSession::steerQueued(const QString &itemId) { queueAction(itemId, {{"kind", "steer"}}); }

void ChatSession::setModel(const QString &provider, const QString &modelId)
{
    changeModelSelection({{"provider", provider}, {"model", modelId}});
}

bool ChatSession::selectHomeModel(const QString &provider, const QString &modelId, const QString &effort)
{
    QJsonObject selection{{"provider", provider}, {"model", modelId}};
    if (!effort.isEmpty()) selection.insert("reasoningEffort", effort);
    return changeModelSelection(selection);
}

bool ChatSession::setReasoningEffort(const QString &effort, const QVariantMap &displayedTarget)
{
    if (displayedTarget.isEmpty() || displayedTarget != reasoningEffortTarget()) {
        fail(tr("会话或目标模型已改变，请重新打开推理强度选项。"));
        return false;
    }
    const auto route = promptModel();
    if (effort.isEmpty() && !route.contains(QStringLiteral("reasoningEffort"))) return true;
    QJsonObject selection{{"provider", route.value(QStringLiteral("provider")).toString()},
                          {"model", route.value(QStringLiteral("model")).toString()}};
    if (!effort.isEmpty()) selection.insert(QStringLiteral("reasoningEffort"), effort);
    return changeModelSelection(selection, true);
}

bool ChatSession::changeModelSelection(const QJsonObject &selection, bool fromEffortMenu)
{
    if (!canAct()) return false;
    if (!m_modelChangeId.isEmpty()) { fail(tr("目标模型正在切换，请等待本次选择确认后再切换")); return false; }
    if (sending()) { fail(tr("请等待当前提交结束后再切换模型；草稿目标未改变")); return false; }
    const QString operation = uuid();
    const auto epoch = m_engine->m_epoch;
    const auto generation = m_engine->m_selectionGeneration;
    const auto previous = promptModel();
    const int previousSeq = m_projectionSeq.value(QStringLiteral("modelSelection"), -1);
    m_modelChangeId = operation;
    setError();
    emit changed();
    if (m_modelChangeId != operation) return false;
    if (epoch != m_engine->m_epoch || generation != m_engine->m_selectionGeneration
        || !m_ready || !m_engine->connected() || promptModel() != previous) {
        m_modelChangeId.clear();
        fail(tr("会话或目标模型已改变，请重新选择。"));
        return false;
    }
    auto target = selection;
    target.insert("sessionId", m_id);
    if (fromEffortMenu) {
        // changed() can synchronously replace the catalog without changing the route.
        const auto effort = selection.value("reasoningEffort").toString();
        const auto options = reasoningEffortOptions();
        if (options.isEmpty() || (!effort.isEmpty() && std::none_of(options.cbegin(), options.cend(), [&effort](const QVariant &value) {
                return value.toMap().value(QStringLiteral("id")).toString() == effort;
            }))) {
            m_modelChangeId.clear();
            fail(tr("当前模型未提供该推理强度。"));
            return false;
        }
    }
    m_engine->call(QStringLiteral("session/selectModel"), request(target), this,
                   [this, operation, selection, previous, previousSeq](QJsonValue value, const QString &error) {
        if (m_modelChangeId != operation) return;
        const auto result = value.toObject();
        const auto selected = result.value("selected").toObject();
        if (!error.isEmpty() || selected.value("provider") != selection.value("provider")
            || selected.value("model") != selection.value("model")
            || selected.value("reasoningEffort") != selection.value("reasoningEffort")
            || selected.value("provider").toString().isEmpty() || selected.value("model").toString().isEmpty()) {
            m_modelChangeId.clear();
            resync(tr("模型切换结果尚未确认，正在重新同步会话。草稿已保留，请在同步后核对模型，再手动发送。%1")
                       .arg(error.isEmpty() ? error : u'\n' + error));
            return;
        }
        const auto current = promptModel();
        const auto confirmed = selected.toVariantMap();
        if (current != confirmed && (current != previous
            || m_projectionSeq.value(QStringLiteral("modelSelection"), -1) > previousSeq)) {
            m_modelChangeId.clear();
            resync(tr("目标模型在切换期间再次改变，正在重新同步；草稿已保留，请确认目标后明确重试"));
            return;
        }
        setError();
        auto projection = m_projections.value("modelSelection").toObject();
        projection.insert("next", selected);
        applyProjection(QStringLiteral("modelSelection"), projection, m_cursor);
        if (m_modelChangeId != operation) return;
        m_modelChangeId.clear();
        if (promptModel() != confirmed) {
            resync(tr("目标模型在切换期间再次改变，正在重新同步；草稿已保留，请确认目标后明确重试"));
            return;
        }
        const auto saved = result.value("defaultSave").toObject();
        if (saved.value("kind") == QStringLiteral("failed")) fail(saved.value("message").toString(tr("Model selected, but the host could not save it as the next-session default.")));
        emit changed();
    });
    return true;
}

void ChatSession::setPermissionPreset(const QString &preset)
{
    if (!canAct()) return;
    const auto options = m_engine->m_permissionCatalog.value(QStringLiteral("options")).toList();
    const auto found = std::find_if(options.cbegin(), options.cend(), [&preset](const QVariant &value) {
        return value.toMap().value(QStringLiteral("value")).toString() == preset;
    });
    if (found == options.cend()) { fail(tr("That permission preset is not offered by this host.")); return; }
    m_engine->call(QStringLiteral("commands/execute"), {{"agentId", m_id}, {"line", QStringLiteral("/permission ") + preset},
                   {"submittedAttachments", QJsonArray{}}}, this, [this](QJsonValue value, const QString &error) {
        if (!error.isEmpty()) { fail(error); return; }
        const auto result = value.toObject().value("result").toObject();
        if (result.value("kind") != QStringLiteral("success")) fail(result.value("text").toString(tr("Host rejected the permission change.")));
    });
}

bool ChatSession::addRequest(const QJsonObject &event, quint64 epoch)
{
    const auto id = event.value("eventId").toString();
    if (id.isEmpty() || event.value("agentId").toString() != m_id) return false;
    const auto payload = event.value("request").toObject();
    const bool approval = event.value("event") == QStringLiteral("approval/request");
    // eventId identifies the live request. DSH only supplies callId when a tool call is available.
    if (!event.value("request").isObject() || (approval && payload.value("toolName").toString().isEmpty())) return false;
    const auto existing = m_requests.constFind(id);
    if (existing != m_requests.cend() && existing->epoch == epoch) return false;
    Request pending;
    if (approval) {
        // Reconnection rebinds a delivery, not its original audit/sequence identity.
        if (existing != m_requests.cend()) {
            if (existing->approvalSettled) return false;
            pending.approvalId = existing->approvalId;
            pending.approvalAfterSeq = existing->approvalAfterSeq;
        } else pending.approvalAfterSeq = m_cursor;
    }
    pending.epoch = epoch;
    pending.card = payload.toVariantMap();
    pending.card.insert(QStringLiteral("eventId"), id);
    pending.card.insert(QStringLiteral("sessionId"), m_id);
    pending.card.insert(QStringLiteral("epoch"), QVariant::fromValue(epoch));
    pending.card.insert(QStringLiteral("kind"), approval ? QStringLiteral("approval") : QStringLiteral("question"));
    pending.card.insert(QStringLiteral("state"), QStringLiteral("pending"));
    pending.card.insert(QStringLiteral("remainingMs"), -1);
    if (approval) {
        const auto display = payload.value("displayReason").toObject();
        QString reason;
        for (const auto &language : QLocale().uiLanguages()) {
            reason = display.value(language).toString();
            if (!reason.isEmpty()) break;
        }
        if (reason.isEmpty()) reason = display.value("en").toString(payload.value("reason").toString());
        pending.card.insert(QStringLiteral("reason"), reason);
    } else {
        const auto wait = payload.value("wait").toObject();
        pending.card.insert(QStringLiteral("callId"), wait.value("callId").toString());
        pending.card.insert(QStringLiteral("timed"), wait.value("timed").toBool());
    }
    m_requests.insert(id, pending);
    if (approval) reconcileApprovals(id);
    updateWaitClaims(m_engine->selectedSessionId() == m_id);
    emit changed();
    return true;
}

void ChatSession::resolveRequest(const QString &eventId, const QString &approvalOutcome)
{
    auto it = m_requests.find(eventId);
    if (it == m_requests.end()) return;
    // A transport acknowledgement or cancel may have closed the card before the audited outcome arrives.
    const bool wasResolved = it->card.value(QStringLiteral("state")) == QStringLiteral("resolved");
    if (wasResolved && (approvalOutcome.isEmpty() || it->card.value(QStringLiteral("approvalOutcome")) == approvalOutcome)) return;
    if (!approvalOutcome.isEmpty()) it->card.insert(QStringLiteral("approvalOutcome"), approvalOutcome);
    m_engine->cancelStream(it->waitStream);
    it->waitStream.clear();
    it->deadline = -1;
    it->card.insert(QStringLiteral("state"), QStringLiteral("resolved"));
    emit changed();
}

void ChatSession::reconcileApprovals(const QString &deliveredEventId)
{
    for (auto it = m_requests.begin(); it != m_requests.end(); ++it) {
        if (it->card.value(QStringLiteral("kind")) != QStringLiteral("approval")) continue;
        if (it->approvalSettled && !it->card.value(QStringLiteral("approvalOutcome")).toString().isEmpty()) continue;
        const auto callId = it->card.value(QStringLiteral("callId")).toString();
        if (callId.isEmpty()) continue;
        const QJsonObject *asked = nullptr;
        int completedSeq = -1;
        for (auto event = m_events.cend(); event != m_events.cbegin();) {
            --event;
            const auto type = event->value("type").toString();
            const auto data = event->value("data").toObject();
            if (type == "tool/result" && completedSeq < 0 && event.key() > it->approvalAfterSeq
                && data.value("message").toObject().value("toolCallId").toString() == callId)
                completedSeq = event.key();
            if (type == "approval/asked" && data.value("callId").toString() == callId
                && (it->approvalId.isEmpty() || data.value("id").toString() == it->approvalId)) {
                asked = &event.value();
                break;
            }
        }
        if (asked) {
            const int askedSeq = asked->value("seq").toInt();
            const auto auditId = asked->value("data").toObject().value("id").toString();
            // A cached open audit may already belong to an older waterfall delivery.
            if (it->approvalId.isEmpty() && std::any_of(m_requests.cbegin(), m_requests.cend(),
                    [&auditId](const Request &other) { return other.approvalId == auditId; })) continue;
            QString outcome;
            bool decided = false;
            for (auto event = m_events.upperBound(askedSeq); event != m_events.end(); ++event) {
                if (event->value("type") != QStringLiteral("approval/decided")) continue;
                const auto data = event->value("data").toObject();
                if (data.value("id").toString() != auditId) continue;
                outcome = data.value("outcome").toString();
                decided = true;
                break;
            }
            // An already observed, settled call cannot consume a later delivery.
            // Only an outstanding ask may precede its first waterfall arrival.
            const bool bind = !it->approvalId.isEmpty() || askedSeq > it->approvalAfterSeq
                || (it.key() == deliveredEventId && !decided && completedSeq < 0);
            if (bind) {
                it->approvalId = auditId;
                if (decided) {
                    it->approvalSettled = true;
                    resolveRequest(it.key(), outcome);
                    continue;
                }
                if (completedSeq <= askedSeq) continue;
            }
        }
        if (completedSeq >= 0) {
            it->approvalSettled = true;
            resolveRequest(it.key()); // A real tool result settles the request, but does not imply permission.
        }
    }
}

void ChatSession::reconcileRequests()
{
    QStringList stale;
    for (auto it = m_requests.cbegin(); it != m_requests.cend(); ++it) {
        if (it->card.value(QStringLiteral("kind")) == QStringLiteral("approval")) continue;
        if (it->epoch != m_engine->m_epoch || it->card.value(QStringLiteral("state")) == QStringLiteral("stale")) stale.append(it.key());
    }
    for (const auto &id : stale) resolveRequest(id);
}

void ChatSession::reconcileQuestions()
{
    const auto projection = m_projections.value("userQuestions").toObject();
    if (projection.isEmpty() || !m_ready) return;
    QSet<QString> continuedIds;
    for (const auto &value : projection.value("active").toArray()) {
        const auto question = value.toObject();
        const auto callId = question.value("callId").toString();
        if (callId.isEmpty() || question.value("state") != QStringLiteral("continued")) continue;
        const auto id = QStringLiteral("continued:") + callId;
        continuedIds.insert(id);
        QStringList foreground;
        for (auto it = m_requests.cbegin(); it != m_requests.cend(); ++it)
            if (!it->continued && it->card.value(QStringLiteral("callId")).toString() == callId) foreground.append(it.key());
        for (const auto &old : foreground) resolveRequest(old);
        auto it = m_requests.find(id);
        if (it != m_requests.end() && it->epoch == m_engine->m_epoch) continue;
        Request pending;
        pending.epoch = m_engine->m_epoch;
        pending.continued = true;
        pending.card = {{QStringLiteral("eventId"), id}, {QStringLiteral("sessionId"), m_id},
            {QStringLiteral("kind"), QStringLiteral("question")}, {QStringLiteral("state"), QStringLiteral("pending")},
            {QStringLiteral("callId"), callId}, {QStringLiteral("questions"), question.value("questions").toVariant()},
            {QStringLiteral("continued"), true}, {QStringLiteral("timed"), false}, {QStringLiteral("remainingMs"), -1}};
        m_requests.insert(id, pending);
    }
    QStringList resolved;
    for (auto it = m_requests.cbegin(); it != m_requests.cend(); ++it)
        if (it->continued && !continuedIds.contains(it.key())) resolved.append(it.key());
    // Positive settlement evidence also retires legacy waterfall cards. Mere
    // absence is not evidence: a waterfall may precede its log projection.
    for (const auto &value : projection.value("settled").toArray()) {
        const auto callId = value.toObject().value("callId").toString();
        if (callId.isEmpty()) continue;
        for (auto it = m_requests.cbegin(); it != m_requests.cend(); ++it)
            if (it->card.value(QStringLiteral("kind")) == QStringLiteral("question")
                && it->card.value(QStringLiteral("callId")).toString() == callId) resolved.append(it.key());
    }
    for (const auto &id : resolved) resolveRequest(id);
}

void ChatSession::updateWaitClaims(bool selected)
{
    selected = selected && m_engine->m_chatViewActive;
    for (auto it = m_requests.begin(); it != m_requests.end(); ++it) {
        const auto callId = it->card.value(QStringLiteral("callId")).toString();
        const bool claim = selected && m_ready && m_engine->connected() && it->epoch == m_engine->m_epoch
            && it->card.value(QStringLiteral("state")) == QStringLiteral("pending")
            && it->card.value(QStringLiteral("timed")).toBool() && !callId.isEmpty();
        if (claim && it->waitStream.isEmpty())
            it->waitStream = m_engine->openStream(QStringLiteral("userQuestions/attachWait"),
                {{"agentId", m_id}, {"callId", callId}}, this, it.key());
        else if (!claim && !it->waitStream.isEmpty()) {
            m_engine->cancelStream(it->waitStream);
            it->waitStream.clear();
            it->deadline = -1;
            it->card.insert(QStringLiteral("remainingMs"), -1);
        }
    }
    if (!selected) m_waitTimer.stop();
}

void ChatSession::waitUpdate(const QString &eventId, const QJsonObject &value)
{
    if (!m_engine->m_chatViewActive || m_engine->selectedSession() != this) return;
    auto it = m_requests.find(eventId);
    if (it == m_requests.end() || it->epoch != m_engine->m_epoch || it->card.value(QStringLiteral("state")) != QStringLiteral("pending")) return;
    if (!value.value("remainingMs").isDouble()) return;
    const qint64 remaining = std::max<qint64>(0, value.value("remainingMs").toInteger());
    it->deadline = m_waitClock.elapsed() + remaining;
    it->card.insert(QStringLiteral("remainingMs"), remaining);
    m_waitTimer.start();
    emit changed();
}

void ChatSession::tickWaits()
{
    const qint64 now = m_waitClock.elapsed();
    QStringList expired;
    bool active = false;
    for (auto it = m_requests.begin(); it != m_requests.end(); ++it) {
        if (it->deadline < 0 || it->epoch != m_engine->m_epoch || it->card.value(QStringLiteral("state")) != QStringLiteral("pending")) continue;
        const qint64 remaining = std::max<qint64>(0, it->deadline - now);
        it->card.insert(QStringLiteral("remainingMs"), remaining);
        if (remaining == 0) expired.append(it.key()); else active = true;
    }
    for (const auto &id : expired) {
        reply(id, {{"kind", "rejected"}, {"error", QJsonObject{{"name", "UserQuestionError"},
            {"message", "The question wait expired."}, {"code", "ASK_TIMED_OUT"}}}});
    }
    if (!active) m_waitTimer.stop();
    emit changed();
}

bool ChatSession::reply(const QString &eventId, const QJsonObject &outcome)
{
    auto it = m_requests.find(eventId);
    if (!m_engine->connected() || !m_ready || it == m_requests.end() || it->epoch != m_engine->m_epoch
        || it->card.value(QStringLiteral("state")) != QStringLiteral("pending")) return false;
    const auto epoch = it->epoch;
    it->card.insert(QStringLiteral("state"), QStringLiteral("sending"));
    it->deadline = -1;
    emit changed();
    m_engine->call(QStringLiteral("$events/result"), {{"clientId", m_engine->m_clientId}, {"eventId", eventId}, {"outcome", outcome}}, this,
        [this, eventId, epoch](QJsonValue, const QString &error) {
            auto current = m_requests.find(eventId);
            if (current == m_requests.end() || current->epoch != epoch || current->card.value(QStringLiteral("state")) != QStringLiteral("sending")) return;
            if (error.isEmpty()) resolveRequest(eventId);
            else {
                // An HTTP failure may follow host settlement. Never enable a
                // second click using uncertain authority; explicit refresh or
                // a new generation must reconcile/redeliver the request.
                current->card.insert(QStringLiteral("state"), QStringLiteral("stale"));
                m_engine->cancelStream(current->waitStream);
                current->waitStream.clear();
                fail(error);
            }
        });
    return true;
}

bool ChatSession::respondApproval(const QString &eventId, const QString &decision,
                                  const QString &displayedSessionId, quint64 displayedEpoch,
                                  quint64 displayedIntent)
{
    if (displayedSessionId != m_id || displayedEpoch != m_engine->m_epoch
        || !displayedIntent || displayedIntent != approvalIntent()) return false;
    const auto it = m_requests.constFind(eventId);
    if (it == m_requests.cend() || it->card.value(QStringLiteral("kind")) != QStringLiteral("approval")) return false;
    if (decision == "pass") return reply(eventId, {{"kind", "next"}});
    if (decision == "allow") return reply(eventId, {{"kind", "result"}, {"value", "allowed-once"}});
    if (decision == "deny") return reply(eventId, {{"kind", "result"}, {"value", "rejected"}});
    fail(tr("The host supports allow once, deny, or pass only."));
    return false;
}

bool ChatSession::validateAnswers(const QVariantMap &request, const QJsonArray &answers)
{
    const auto questions = request.value(QStringLiteral("questions")).toList();
    if (answers.size() != questions.size()) { fail(tr("Answer each question before submitting.")); return false; }
    QSet<QString> seen;
    for (const auto &value : answers) {
        const auto answer = value.toObject();
        const auto id = answer.value("id").toString();
        const auto question = std::find_if(questions.cbegin(), questions.cend(), [&id](const QVariant &item) {
            return item.toMap().value(QStringLiteral("id")).toString() == id;
        });
        if (id.isEmpty() || seen.contains(id) || question == questions.cend()) { fail(tr("Question identifiers are stale or duplicated.")); return false; }
        seen.insert(id);
        const auto q = question->toMap();
        const auto selected = answer.value("selected").toArray();
        const auto custom = answer.value("custom").toString();
        if (q.value(QStringLiteral("intent")).toMap().value(QStringLiteral("kind")) == QStringLiteral("approval")
            && (!custom.isEmpty() || selected.size() != 1)) {
            fail(tr("This permission question requires one of its explicit approval options."));
            return false;
        }
        if (!answer.value("selected").isArray() || (selected.isEmpty() && custom.trimmed().isEmpty())
            || (!q.value(QStringLiteral("multiSelect")).toBool() && (selected.size() > 1 || (!selected.isEmpty() && !custom.trimmed().isEmpty())))) {
            fail(tr("Choose an option or enter a custom answer consistent with the question."));
            return false;
        }
        QSet<QString> labels;
        const auto options = q.value(QStringLiteral("options")).toList();
        for (const auto &option : options) labels.insert(option.toMap().value(QStringLiteral("label")).toString());
        QSet<QString> chosen;
        for (const auto &label : selected) {
            if (!label.isString() || !labels.contains(label.toString()) || chosen.contains(label.toString())) {
                fail(tr("A selected question option is invalid or duplicated."));
                return false;
            }
            chosen.insert(label.toString());
        }
    }
    return true;
}

bool ChatSession::answerQuestion(const QString &eventId, const QVariantList &answers)
{
    if (!m_engine->m_chatViewActive) return false;
    const auto it = m_requests.constFind(eventId);
    if (it == m_requests.cend() || it->card.value(QStringLiteral("kind")) != QStringLiteral("question")
        || it->card.value(QStringLiteral("state")) != QStringLiteral("pending") || it->epoch != m_engine->m_epoch) return false;
    const auto values = QJsonArray::fromVariantList(answers);
    if (!validateAnswers(it->card, values)) return false;
    if (it->continued) {
        if (!canAct()) return false;
        const auto epoch = it->epoch;
        const auto callId = it->card.value(QStringLiteral("callId")).toString();
        m_requests[eventId].card.insert(QStringLiteral("state"), QStringLiteral("sending"));
        emit changed();
        m_engine->call(QStringLiteral("userQuestions/answer"), {{"agentId", m_id}, {"callId", callId},
            {"answer", QJsonObject{{"answers", values}}}}, this,
            [this, eventId, epoch](QJsonValue accepted, const QString &error) {
                auto current = m_requests.find(eventId);
                if (current == m_requests.end() || current->epoch != epoch
                    || current->card.value(QStringLiteral("state")) != QStringLiteral("sending")) return;
                if (!error.isEmpty()) {
                    current->card.insert(QStringLiteral("state"), QStringLiteral("stale"));
                    fail(error);
                } else {
                    resolveRequest(eventId);
                    if (accepted != QJsonValue(true)) fail(tr("That question was already resolved on the host."));
                }
            });
        return true;
    }
    return reply(eventId, {{"kind", "result"}, {"value", QJsonObject{{"answers", values}}}});
}

bool ChatSession::rejectQuestion(const QString &eventId)
{
    if (!m_engine->m_chatViewActive) return false;
    const auto it = m_requests.constFind(eventId);
    if (it == m_requests.cend() || it->card.value(QStringLiteral("kind")) != QStringLiteral("question")) return false;
    if (it->continued) {
        if (!m_ready || !m_engine->connected() || it->epoch != m_engine->m_epoch
            || it->card.value(QStringLiteral("state")) != QStringLiteral("pending")) return false;
        resolveRequest(eventId); // Closing a continued card does not send a reply.
        return true;
    }
    return reply(eventId, {{"kind", "rejected"}, {"error", QJsonObject{{"name", "UserQuestionError"},
                  {"message", "The user declined to answer this question."}, {"code", "ASK_CANCELLED"}}}});
}
