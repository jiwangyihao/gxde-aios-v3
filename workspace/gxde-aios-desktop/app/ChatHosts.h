#pragma once

#include "engine/ChatEngine.h"
#include "engine/DshManagement.h"
#include "extensions/ExtensionHost.h"
#include "platform/ApprovalNotices.h"
#include "preferences/AccountSettings.h"
#include "preferences/SearchSettings.h"
#include <QWindow>
#include <memory>
#include <vector>

// The desktop keeps its original chat view. Only additional live hosts create delegate rows.
// The selector includes the desktop at index zero followed by those rows in insertion order.
class ChatHosts final : public QAbstractListModel {
    Q_OBJECT
    Q_PROPERTY(int currentIndex READ currentIndex WRITE select NOTIFY currentChanged)
    Q_PROPERTY(QStringList labels READ labels NOTIFY hostsChanged)
    Q_PROPERTY(DshTransport *currentTransport READ currentTransport NOTIFY currentChanged)
    Q_PROPERTY(DshManagement *desktopManagement READ desktopManagement CONSTANT)
    Q_PROPERTY(SearchSettings *searchSettings READ searchSettings CONSTANT)
    Q_PROPERTY(AccountSettings *accountSettings READ accountSettings CONSTANT)
public:
    ChatHosts(DshTransport &transport, ChatEngine &engine, ExtensionHost &extensions, ApprovalNotices &notices);
    int rowCount(const QModelIndex &parent = {}) const override;
    QHash<int, QByteArray> roleNames() const override;
    QVariant data(const QModelIndex &index, int role) const override;
    int currentIndex() const { return m_current; }
    QStringList labels() const;
    DshTransport *currentTransport() const { return row(m_current).transport; }
    SearchSettings *searchSettings() { return &m_searchSettings; }
    DshManagement *desktopManagement() { return &m_desktopManagement; }
    AccountSettings *accountSettings() { return &m_accountSettings; }
    Q_INVOKABLE void select(int index);
    Q_INVOKABLE void add();
    void bindWindow(QWindow &window) { m_window = &window; }
    bool hasActiveTurn() const;
signals:
    void currentChanged();
    void hostsChanged();
private:
    enum Role { EngineRole = Qt::UserRole + 1, ExtensionsRole, NoticesRole, ManagementRole };
    struct Row { DshTransport *transport; ChatEngine *engine; ExtensionHost *extensions; ApprovalNotices *notices; DshManagement *management; };
    struct Peer {
        DshTransport transport;
        ChatEngine engine{&transport};
        ExtensionHost extensions{&transport};
        ApprovalNotices notices{engine};
        DshManagement management;
    };
    Row row(int index) const;
    void observeHost(int index);
    AccountSettings m_accountSettings;
    SearchSettings m_searchSettings;
    DshManagement m_desktopManagement;
    const Row m_desktop;
    std::vector<std::unique_ptr<Peer>> m_peers;
    QPointer<QWindow> m_window;
    int m_current = 0;
};
