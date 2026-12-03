#pragma once

#include "AboutInfo.h"
#include "desk/DeskStore.h"
#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "extensions/ExtensionHost.h"
#include "net/DshTransport.h"
#include "history/LegacyHistory.h"
#include "preferences/ModelRequestSettings.h"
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

class AppEnvironment {
public:
    explicit AppEnvironment(ShellHost &host);
    ~AppEnvironment();
    bool load();
    void activate(const QString &intent);

    DshTransport transport;
    ConnectionProxySettings connectionProxy{transport};
    ModelRequestSettings modelRequestSettings{&transport};
    ChatEngine chat{&transport};
    OwnedEngine ownedEngine{&transport, &chat};
    McpStdioSettings mcpStdio{ownedEngine};
    ApprovalNotices approvalNotices{chat};
    RemoteController remote{&transport};
    ExtensionHost extensions{&transport};
    AboutInfo about{&chat, &extensions};
    DeskStore desk;
    LegacyHistory history;
    PanelPreferences panelPreferences;
    KeepalivePreferences keepalive;
    PreferenceMigration preferenceMigration{panelPreferences, desk};
    PlatformBridge platform;
    QQmlApplicationEngine qml;
private:
    ShellHost &m_host;
};
