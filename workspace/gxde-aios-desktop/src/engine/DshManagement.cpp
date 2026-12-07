#include "DshManagement.h"

#include <QJsonArray>
#include <QSet>

DshManagement::DshManagement(QObject *parent) : QObject(parent)
{
    m_refresh.setSingleShot(true);
    connect(&m_refresh, &QTimer::timeout, this, &DshManagement::refresh);
}
void DshManagement::setTransport(DshTransport *transport)
{
    if (m_transport == transport) return;
    if (m_transport) disconnect(m_transport, nullptr, this, nullptr);
    m_transport = transport;
    if (transport) {
        connect(transport, &DshTransport::hostReset, this, &DshManagement::retire);
        connect(transport, &DshTransport::authReady, this, &DshManagement::scheduleRead);
        connect(transport, &QObject::destroyed, this, &DshManagement::retire);
    }
    scheduleRead();
}
void DshManagement::setSession(ChatSession *session)
{
    if (m_session == session) return;
    if (m_session) disconnect(m_session, nullptr, this, nullptr);
    m_session = session;
    if (session) {
        connect(session, &ChatSession::changed, this, [this] { scopeChanged(false); });
        connect(session, &QObject::destroyed, this, [this] { scopeChanged(true); });
    }
    // Object identity is part of the scope even if a replacement host reuses an ID.
    scopeChanged(true);
}
QString DshManagement::scopeLabel() const
{
    if (!m_transport || !m_transport->authenticated()) return tr("未连接宿主");
    return m_session ? tr("当前会话：%1").arg(m_session->title()) : tr("请选择会话");
}
QString DshManagement::capabilityText() const
{
    return tr("此协议只提供当前会话可调用的技能目录，未提供记忆记录增删或技能启停。目录未提供完整性标志，空列表不表示未安装技能。");
}
void DshManagement::retire()
{
    m_refresh.stop();
    ++m_scopeRevision;
    m_busy = m_available = false;
    m_skillsState = QStringLiteral("unknown");
    m_skills.clear();
    m_error.clear();
    emit changed();
}
void DshManagement::scheduleRead()
{
    retire();
    // Let the owning transport/session bindings settle together before reading.
    if (m_open) m_refresh.start(0);
}
void DshManagement::scopeChanged(bool force)
{
    const auto id = m_session ? m_session->sessionId() : QString();
    const auto workspace = m_session ? m_session->workspaceId() : QString();
    const auto cwd = m_session ? m_session->cwd() : QString();
    const auto preset = m_session ? m_session->agentPreset() : QString();
    const bool ready = m_session && m_session->ready();
    if (force || id != m_sessionId || workspace != m_workspaceId || cwd != m_cwd || preset != m_preset || ready != m_ready) {
        m_sessionId = id; m_workspaceId = workspace; m_cwd = cwd; m_preset = preset; m_ready = ready;
        scheduleRead();
    } else emit changed();
}
void DshManagement::open()
{
    m_open = true;
    refresh();
}
void DshManagement::close()
{
    m_open = false;
    retire();
}
void DshManagement::refresh()
{
    retire();
    if (!m_open) return;
    if (!m_transport || !m_transport->authenticated() || !m_session || !m_session->ready()) {
        m_error = tr("请连接宿主并等待所选会话同步。");
        emit changed();
        return;
    }
    const auto revision = m_scopeRevision;
    const auto sessionId = m_session->sessionId();
    m_busy = true;
    m_skillsState = QStringLiteral("loading");
    emit changed();
    m_transport->rpc(QStringLiteral("skills/list"), {{"request", QJsonObject{{"sessionId", sessionId}}}}, this,
        [this, revision](QJsonValue value, QString error) {
        if (!m_open || revision != m_scopeRevision) return;
        m_busy = false;
        if (!error.isEmpty()) {
            // DshTransport preserves the native error identity before ": message".
            const auto code = error.section(QStringLiteral(": "), 0, 0).section(QStringLiteral(" / "), 0, 0);
            m_skillsState = code == QStringLiteral("gateway/invocation-unavailable")
                || code == QStringLiteral("gateway/definition-unavailable")
                || code == QStringLiteral("gateway/service-unavailable")
                ? QStringLiteral("unsupported") : QStringLiteral("error");
            m_error = error;
            emit changed();
            return;
        }
        const auto list = value.toObject().value("skills");
        QVariantList rows;
        QSet<QString> identities;
        bool valid = list.isArray();
        for (const auto &entry : list.toArray()) {
            const auto row = entry.toObject();
            const auto name = row.value("name").toString();
            if (name.isEmpty() || identities.contains(name) || !row.value("description").isString()
                || !row.value("modelInvocable").isBool()
                || (row.contains("path") && !row.value("path").isString())
                || (row.contains("whenToUse") && !row.value("whenToUse").isString())) { valid = false; break; }
            identities.insert(name);
            QVariantMap item{{"id", name}, {"name", name}, {"description", row.value("description").toString()},
                             {"modelInvocable", row.value("modelInvocable").toBool()}};
            for (const auto &field : {QStringLiteral("path"), QStringLiteral("whenToUse")})
                if (row.contains(field)) item.insert(field, row.value(field).toString());
            rows.append(std::move(item));
        }
        if (valid) {
            m_skills = std::move(rows);
            m_available = true;
            m_skillsState = QStringLiteral("ready");
        } else {
            m_skillsState = QStringLiteral("error");
            m_error = tr("宿主返回的技能目录格式无效。");
        }
        emit changed();
    });
}
