#pragma once

#include "AboutInfo.h"
#include "ChatHosts.h"
#include "desk/DeskStore.h"
#include "desk/PortalStagingClient.h"
#include "desk/SharedTodoClient.h"
#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "extensions/ExtensionHost.h"
#include "net/DshTransport.h"
#include "history/LegacyHistory.h"
#include "preferences/ModelRequestSettings.h"
#include "preferences/CatalogMetadataSettings.h"
#include "preferences/ConnectionProxySettings.h"
#include "preferences/McpStdioSettings.h"
#include "preferences/KeepalivePreferences.h"
#include "preferences/PanelPreferences.h"
#include "preferences/PreferenceMigration.h"
#include "platform/ApprovalNotices.h"
#include "platform/PlatformBridge.h"
#include "platform/ShellHost.h"
#include "remote/RemoteController.h"
#include <QQmlApplicationEngine>

class AppEnvironment : public QObject {
    Q_OBJECT
public:
    explicit AppEnvironment(ShellHost &host);
    ~AppEnvironment() override;
    bool load();
    void activate(const QString &intent);
    void configureWindowClose(const QString &intent);
    Q_INVOKABLE bool hideOnClose() const;
    Q_INVOKABLE bool keepCompactOnClose() const;
    Q_INVOKABLE void quit();

    DshTransport transport;
    SharedTodoClient sharedTodos{&transport};
    ConnectionProxySettings connectionProxy{transport};
    ModelRequestSettings modelRequestSettings{&transport};
    CatalogMetadataSettings catalogMetadata{&transport};
    ChatEngine chat{&transport};
    OwnedEngine ownedEngine{&transport, &chat};
    McpStdioSettings mcpStdio{ownedEngine};
    ApprovalNotices approvalNotices{chat};
    RemoteController remote{&transport};
    ExtensionHost extensions{&transport};
    ChatHosts chatHosts{transport, chat, extensions, approvalNotices};
    AboutInfo about{&chat, &extensions};
    PortalStagingClient portalStaging{transport};
    DeskStore desk;
    LegacyHistory history;
    PanelPreferences panelPreferences;
    KeepalivePreferences keepalive;
    PreferenceMigration preferenceMigration{panelPreferences, desk};
    PlatformBridge platform;
    QQmlApplicationEngine qml;
private:
    enum class LaunchMode { Embedded, Interactive, Daemon };
    bool needsBackgroundProcess() const;
    void updateWindowClosePolicy();
    ShellHost &m_host;
    LaunchMode m_launchMode = LaunchMode::Embedded;
    bool m_quitting = false;
};
