#include "ChatHosts.h"
#include <algorithm>

ChatHosts::ChatHosts(DshTransport &transport, ChatEngine &engine, ExtensionHost &extensions, ApprovalNotices &notices)
    : m_desktop{&transport, &engine, &extensions, &notices, &m_desktopManagement} {
    observeHost(0);
    m_accountSettings.setTransport(&transport);
    m_searchSettings.setTransport(&transport);
}

int ChatHosts::rowCount(const QModelIndex &parent) const {
    return parent.isValid() ? 0 : static_cast<int>(m_peers.size());
}

QStringList ChatHosts::labels() const {
    QStringList result;
    result.reserve(rowCount() + 1);
    result.append(tr("桌面宿主"));
    for (int i = 0; i < rowCount(); ++i) result.append(tr("聊天宿主 %1").arg(i + 2));
    return result;
}

QHash<int, QByteArray> ChatHosts::roleNames() const {
    return {{EngineRole, "chatEngine"}, {ExtensionsRole, "hostExtensions"},
            {NoticesRole, "hostNotices"}, {ManagementRole, "hostManagement"}};
}

ChatHosts::Row ChatHosts::row(int index) const {
    if (!index) return m_desktop;
    auto &peer = *m_peers[index - 1];
    return {&peer.transport, &peer.engine, &peer.extensions, &peer.notices, &peer.management};
}

QVariant ChatHosts::data(const QModelIndex &index, int role) const {
    if (!checkIndex(index, CheckIndexOption::IndexIsValid | CheckIndexOption::ParentIsInvalid)) return {};
    const auto host = row(index.row() + 1);
    switch (role) {
    case EngineRole: return QVariant::fromValue(host.engine);
    case ExtensionsRole: return QVariant::fromValue(host.extensions);
    case NoticesRole: return QVariant::fromValue(host.notices);
    case ManagementRole: return QVariant::fromValue(host.management);
    default: return {};
    }
}

void ChatHosts::add() {
    const int index = rowCount() + 1;
    auto peer = std::make_unique<Peer>();
    peer->transport.followProxyPolicy(*m_desktop.transport);
    peer->engine.setChatViewActive(false);
    beginInsertRows({}, index - 1, index - 1);
    m_peers.push_back(std::move(peer));
    endInsertRows();
    emit hostsChanged();
    observeHost(index);
    select(index);
}

void ChatHosts::select(int index) {
    if (index < 0 || index > rowCount() || index == m_current) return;
    row(m_current).engine->setChatViewActive(false);
    m_current = index;
    row(m_current).engine->setChatViewActive(true);
    m_accountSettings.setTransport(row(m_current).transport);
    m_searchSettings.setTransport(row(m_current).transport);
    emit currentChanged();
}

void ChatHosts::observeHost(int index) {
    const auto host = row(index);
    host.management->setTransport(host.transport);
    host.management->setSession(host.engine->selectedSession());
    connect(host.engine, &ChatEngine::selectedSessionChanged, host.management,
            [engine = host.engine, management = host.management] { management->setSession(engine->selectedSession()); });
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    connect(host.engine, &ChatEngine::approvalPending, this,
            [this, index, host](const QString &session, const QString &event, quint64 epoch) {
        if (!m_window) return;
        const bool visible = index == m_current && m_window->isActive() && m_window->isVisible()
            && m_window->visibility() != QWindow::Minimized && host.engine->selectedSessionId() == session;
        if (!visible) host.notices->publish(session, event, epoch);
    });
#endif
}

bool ChatHosts::hasActiveTurn() const {
    return m_desktop.engine->hasActiveTurn() || std::any_of(m_peers.begin(), m_peers.end(),
        [](const auto &peer) { return peer->engine.hasActiveTurn(); });
}
