#pragma once

#include "desk/DeskStore.h"
#include "engine/ChatEngine.h"
#include "engine/OwnedEngine.h"
#include "extensions/ExtensionHost.h"
#include "net/DshTransport.h"
#include "history/LegacyHistory.h"
#include "preferences/ModelRequestSettings.h"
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
    ModelRequestSettings modelRequestSettings{&transport};
    ChatEngine chat{&transport};
    OwnedEngine ownedEngine{&transport, &chat};
    ApprovalNotices approvalNotices{chat};
    RemoteController remote{&transport};
    ExtensionHost extensions{&transport};
    DeskStore desk;
    LegacyHistory history;
    PanelPreferences panelPreferences;
    PreferenceMigration preferenceMigration{panelPreferences, desk};
    PlatformBridge platform;
    QQmlApplicationEngine qml;
private:
    ShellHost &m_host;
};
