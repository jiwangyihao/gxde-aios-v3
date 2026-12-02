#include "ApprovalNotices.h"
#include "engine/ChatEngine.h"
#include <QUuid>

ApprovalNotices::ApprovalNotices(ChatEngine &chat) : m_chat(chat) {
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    m_service = gxde::platform::createNotifications();
    connect(m_service.get(), &gxde::platform::INotifications::activated, this, &ApprovalNotices::activate);
    m_status = tr("后台收到审批时发送系统通知；点击只定位原请求。");
#else
    m_status = tr("当前平台未提供可导航的系统通知；待审批请求仍可在聊天中查看。");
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
    m_targets.insert(key, new Target{session, eventId, epoch});
    const auto result = m_service->publish(key, tr("GXDE AIOS · 待审批"), tr("有一项请求等待确认。点击仅定位原项。"));
    if (result) {
        setStatus(tr("系统已接收审批通知；是否显示或点击由通知服务决定。"));
        return;
    }
    m_targets.remove(key);
    using gxde::platform::Code;
    switch (result.code) {
    case Code::NotFound: setStatus(tr("系统通知服务不可用；待审批请求仍在聊天中。")); break;
    case Code::Unsupported: setStatus(tr("系统不支持按条点击通知；待审批请求仍在聊天中。")); break;
    case Code::Denied: setStatus(tr("系统拒绝发送通知；待审批请求仍在聊天中。")); break;
    case Code::Failed: setStatus(tr("未能发布可导航的通知：%1。待审批请求仍在聊天中。").arg(result.message)); break;
    default: setStatus(tr("未能发布可导航的通知；待审批请求仍在聊天中。")); break;
    }
#else
    Q_UNUSED(sessionId); Q_UNUSED(eventId); Q_UNUSED(epoch);
#endif
}

void ApprovalNotices::activate(const QString &key) {
    const auto *target = m_targets.object(key);
    if (!target || !target->session || !m_chat.connected() || target->epoch != m_chat.connectionEpoch() ||
        m_chat.sessionForId(target->session->sessionId()) != target->session) {
        emit navigationRequested({}, {}, 0);
        return;
    }
    // The view still checks that this exact approval is pending before focusing its heading.
    emit navigationRequested(target->session->sessionId(), target->eventId, target->epoch);
}
