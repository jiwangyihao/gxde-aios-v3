#include "ApprovalNotices.h"
#include "engine/ChatEngine.h"
#include <QUuid>

ApprovalNotices::ApprovalNotices(ChatEngine &chat) : m_chat(chat) {
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    m_service = gxde::platform::createNotifications();
    connect(m_service.get(), &gxde::platform::INotifications::activated, this, &ApprovalNotices::activate);
    connect(m_service.get(), &gxde::platform::INotifications::closed, this, &ApprovalNotices::retire);
    connect(m_service.get(), &gxde::platform::INotifications::republishRequested, this, [this](const QString &key) {
        if (pendingTarget(key)) post(key);
    });
    m_status = tr("收到后台会话的审批请求时，会尝试发送系统通知。点击只定位原请求。");
#else
    m_status = tr("此版本不支持系统通知。你仍可在聊天中查看和处理审批请求。");
#endif
}

void ApprovalNotices::setStatus(const QString &text) {
    if (m_status == text) return;
    m_status = text;
    emit statusChanged();
}

void ApprovalNotices::publish(const QString &sessionId, const QString &eventId, quint64 epoch) {
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    auto *session = m_chat.sessionForId(sessionId);
    if (!session || !session->hasPendingApproval(eventId, epoch)) return;
    const QString key = QUuid::createUuid().toString(QUuid::WithoutBraces);
    const auto watch = connect(session, &ChatSession::changed, this, [this, key] { pendingTarget(key); });
    m_targets.insert(key, {session, eventId, epoch, watch});
    post(key);
#else
    Q_UNUSED(sessionId); Q_UNUSED(eventId); Q_UNUSED(epoch);
#endif
}

#ifdef GXDE_DESKTOP_NOTIFICATIONS
void ApprovalNotices::post(const QString &key) {
    const auto result = m_service->publish(key, tr("GXDE AIOS · 待审批"), tr("有一项请求等待确认。点击仅定位原项。"));
    if (result) {
        setStatus(tr("系统已接收审批通知；是否显示或点击由通知服务决定。"));
        return;
    }
    retire(key);
    using gxde::platform::Code;
    switch (result.code) {
    case Code::NotFound: setStatus(tr("系统通知服务不可用；待审批请求仍在聊天中。")); break;
    case Code::Unsupported: setStatus(tr("系统不支持按条点击通知；待审批请求仍在聊天中。")); break;
    case Code::Denied: setStatus(tr("系统拒绝发送通知；待审批请求仍在聊天中。")); break;
    case Code::Failed: setStatus(tr("未能发布可导航的通知：%1。待审批请求仍在聊天中。").arg(result.message)); break;
    default: setStatus(tr("未能发布可导航的通知；待审批请求仍在聊天中。")); break;
    }
}

void ApprovalNotices::retire(const QString &key) {
    const auto it = m_targets.find(key);
    if (it == m_targets.end()) return;
    disconnect(it->watch);
    m_targets.erase(it);
    m_service->forget(key);
}

const ApprovalNotices::Target *ApprovalNotices::pendingTarget(const QString &key) {
    const auto it = m_targets.constFind(key);
    if (it == m_targets.cend()) return nullptr;
    auto *session = it->session.data();
    if (session && m_chat.sessionForId(session->sessionId()) == session
        && session->hasPendingApproval(it->eventId, it->epoch)) return &it.value();
    retire(key);
    return nullptr;
}

void ApprovalNotices::activate(const QString &key) {
    const auto *target = pendingTarget(key);
    if (!target) return; // Never raise a window or focus a different card for an expired action.
    const QString sessionId = target->session->sessionId();
    const QString eventId = target->eventId;
    const auto epoch = target->epoch;
    retire(key);
    emit navigationRequested(sessionId, eventId, epoch);
}
#endif
