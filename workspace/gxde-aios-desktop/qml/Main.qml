import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

ApplicationWindow {
    id: root
    objectName: "workspaceWindow"
    required property var appTransport
    required property var appEngine
    required property var appOwnedEngine
    required property var appModelRequestSettings
    required property var appConnectionProxy
    required property var appAbout
    required property var appApprovalNotices
    required property var appRemote
    required property var appDesk
    required property var appSharedTodos
    required property var appHistory
    required property var appPanelPreferences
    required property var appKeepalivePreferences
    required property var appPreferenceMigration
    required property var appPlatform
    required property var appExtensions
    required property var appHost
    required property var appWindowLifetime
    property TodoWindow todo: null
    width: 1180; height: 780; minimumWidth: 740; minimumHeight: 520
    title: qsTr("GXDE AIOS · 桌面工作台")
    visible: false
    onClosing: close => {
        if (root.appWindowLifetime.hideOnClose) {
            // Accepting close destroys the native surface even when the process stays alive.
            close.accepted = false
            root.hide()
        }
    }
    GX.WindowPalette {
        target: root
        night: appearance.effectiveDark
        followingSystem: appearance.scheme === "system"
        systemAccent: root.appPlatform.accent
    }
    color: appPlatform.chatBackdropActive ? "transparent" : palette.window
    property size manualPortalSize: panelPreferences.value("manualSize", Qt.size(-1, -1))
    Core.Settings {
        id: panelPreferences
        category: "panel"
    }
    Connections {
        target: root.appPanelPreferences
        function onSaveRequested(enabled) {
            // Do not bind a default property on Settings: absence is significant for migration.
            panelPreferences.setValue("hideOnFullscreen", enabled)
            panelPreferences.sync()
        }
        function onManualSaveFailed() { root.notify(qsTr("全屏隐藏偏好未能保存。")) }
    }

    Connections {
        target: root.appDesk
        function onTodoRequested(text) {
            root.openTodo(false)
            if (root.todo) root.todo.appendDraft(text)
        }
    }

    function openTodo(addEntry) {
        // A QWindow parent embeds the native client. Give Todo a nonvisual lifetime owner.
        if (!todo) todo = todoComponent.createObject(todoComponent)
        if (!todo) return
        appHost.setTodoTrayEnabled(true)
        todo.openWindow()
        if (addEntry) todo.openNewEntry()
    }
    function activate(intent) {
        if (intent === "portal") { portal.openManual(); return }
        if (intent === "todo" || intent === "todo-add") { openTodo(intent === "todo-add"); return }
        if (intent === "todo-toggle") {
            if (todo && todo.visible && todo.visibility !== Window.Minimized) todo.hideWindow()
            else openTodo(false)
            return
        }
        if (intent === "todo-hide" || intent === "todo-exit") {
            if (todo && todo.visible) todo.hideWindow()
            if (intent === "todo-exit") {
                if (todo) { todo.destroy(); todo = null }
                appHost.setTodoTrayEnabled(false)
            }
            return
        }
        if (intent !== "chat") return
        if (!visible || visibility === Window.Minimized) showNormal()
        raise(); requestActivate()
    }
    function openSettings(section) {
        if (!settings.visible) settings.opener = root.activeFocusItem
        settingsTabs.currentIndex = section
        settings.open()
    }
    function confirmUrl(url) {
        linkConfirm.targetUrl = String(url)
        linkConfirm.open()
    }
    function notify(text) { toast.message = text; toast.open(); toastExpiry.restart() }
    header: ToolBar {
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 12; spacing: 9
            Label { text: "GXDE AIOS"; font.bold: true; font.pixelSize: 18; Accessible.role: Accessible.Heading }
            Label { text: qsTr("桌面工作台"); opacity: 0.65; visible: root.width > 880 }
            ExtensionSlot { host: root.appExtensions; slotName: "topbar"; sessionId: root.appEngine.selectedSessionId }
            Item { Layout.fillWidth: true }
            ToolButton {
                objectName: "chatAppearanceButton"; text: qsTr("外观"); Accessible.name: text
                onClicked: appearance.open()
            }
            ToolButton {
                id: connectionButton; objectName: "connectionButton"
                text: root.appEngine.connected ? qsTr("DSH 已连接") : qsTr("连接 DSH")
                onClicked: root.openSettings(0)
            }
            ToolButton {
                text: root.appRemote.online ? qsTr("远控在线") : (root.appRemote.available ? qsTr("远控离线") : qsTr("远控"))
                objectName: "remoteButton"; onClicked: root.openSettings(1)
            }
            ToolButton {
                objectName: "legacyHistoryButton"; text: qsTr("旧版聊天归档"); Accessible.name: text
                onClicked: legacyHistory.open()
            }
            ToolButton { text: qsTr("传送门"); objectName: "portalButton"; onClicked: root.activate("portal") }
            ToolButton { text: qsTr("待办"); objectName: "todoButton"; onClicked: root.activate("todo") }
            ToolButton { text: qsTr("扩展"); objectName: "extensionsButton"; onClicked: root.openSettings(2) }
            ToolButton { objectName: "aboutButton"; text: qsTr("关于"); Accessible.name: text; onClicked: aboutDialog.open() }
        }
    }
    RowLayout {
        anchors.fill: parent; spacing: 0
        ChatWorkspace {
            id: chat; objectName: "chatWorkspace"
            engine: root.appEngine; extensions: root.appExtensions
            materialActive: root.appPlatform.chatBackdropActive
            reduceMotion: appearance.reduceMotion
            Layout.fillWidth: true; Layout.fillHeight: true
            onSettingsRequested: root.openSettings(0)
        }
        Pane {
            visible: !!root.appExtensions.mascotSource && root.width >= 1080
            Layout.preferredWidth: 202; Layout.alignment: Qt.AlignBottom
            MascotHost { host: root.appExtensions; width: parent.width }
        }
    }
    AboutDialog { id: aboutDialog; about: root.appAbout; onOpenExternalRequested: address => root.confirmUrl(address) }
    ChatAppearanceDialog { id: appearance; platform: root.appPlatform; chatWindow: root }
    Dialog {
        id: settings; objectName: "settingsDialog"; modal: true; parent: Overlay.overlay
        focus: true
        property Item opener: null
        padding: width < 720 ? 12 : 16
        onOpened: {
            root.appKeepalivePreferences.refresh()
            settingsTabs.currentItem.forceActiveFocus(Qt.PopupFocusReason)
        }
        anchors.centerIn: parent
        width: Math.min(720, root.width - 32); height: Math.min(650, root.height - 48)
        title: qsTr("工作台设置"); standardButtons: Dialog.Close
        contentItem: ColumnLayout {
            spacing: 12
            TabBar {
                id: settingsTabs; Layout.fillWidth: true
                function movePage(delta) {
                    setCurrentIndex((currentIndex + delta + count) % count)
                    currentItem.forceActiveFocus(Qt.TabFocusReason)
                }
                component SettingsTab: TabButton {
                    // One stop for the tab list; Tab continues into the selected page.
                    focusPolicy: checked ? Qt.StrongFocus : Qt.ClickFocus
                    Accessible.name: text
                    Accessible.selected: checked
                    Keys.onLeftPressed: TabBar.tabBar.movePage(mirrored ? 1 : -1)
                    Keys.onRightPressed: TabBar.tabBar.movePage(mirrored ? -1 : 1)
                }
                SettingsTab { text: qsTr("引擎连接") }
                SettingsTab { text: qsTr("远程设备") }
                SettingsTab { text: qsTr("社区扩展") }
                SettingsTab { text: qsTr("模型请求") }
                SettingsTab { text: qsTr("数据目录") }
                SettingsTab { text: qsTr("连接代理") }
            }
            StackLayout {
                currentIndex: settingsTabs.currentIndex; Layout.fillWidth: true; Layout.fillHeight: true
                ScrollView {
                    id: loginPage; clip: true; contentWidth: availableWidth
                    ColumnLayout {
                        width: loginPage.availableWidth; spacing: 8
                        Label { Layout.fillWidth: true; text: qsTr("连接到 DSH"); font.pixelSize: 20; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
                        Label {
                            text: qsTr("启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。")
                            wrapMode: Text.WordWrap; Layout.fillWidth: true
                        }
                        TextField {
                            id: launchUrl; objectName: "launchUrl"; Layout.fillWidth: true
                            placeholderText: "http://127.0.0.1:3080/?token=…"; echoMode: TextInput.Password
                            Accessible.name: qsTr("DSH 启动链接"); selectByMouse: true
                            onAccepted: if (loginButton.enabled) loginButton.clicked()
                        }
                        RowLayout {
                            Button {
                                id: loginButton; objectName: "loginButton"; text: qsTr("连接"); highlighted: true
                                enabled: launchUrl.text.trim().length > 0 && !root.appTransport.authenticating
                                onClicked: { root.appTransport.login(launchUrl.text.trim()); launchUrl.clear() }
                            }
                            Button { text: qsTr("断开"); enabled: root.appTransport.authenticated || root.appTransport.authenticating; onClicked: root.appTransport.logout() }
                            BusyIndicator { running: root.appTransport.authenticating; visible: running; implicitHeight: 24; implicitWidth: 24 }
                        }
                        Label { text: root.appTransport.statusText; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText; Layout.fillWidth: true }
                        Label { text: root.appTransport.origin.toString(); textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideMiddle }
                        Label { Layout.topMargin: 8; Layout.fillWidth: true; text: qsTr("桌面管理的本机引擎"); font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
                        Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            text: root.appOwnedEngine.statusText
                        }
                        CheckBox {
                            objectName: "browserUseEnabled"
                            Layout.fillWidth: true
                            text: qsTr("本次启用隔离浏览器工具")
                            checked: root.appOwnedEngine.browserUseEnabled
                            enabled: root.appOwnedEngine.browserUseSupported && root.appOwnedEngine.canStart
                            onToggled: root.appOwnedEngine.browserUseEnabled = checked
                            Accessible.description: qsTr("仅在启动前选择；启动后不能更改，主动重启沿用本次选择。浏览器操作没有逐次授权询问。")
                        }
                        Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            text: root.appOwnedEngine.browserUseSupported
                                ? qsTr("默认关闭，仅在启动前选择；运行期间不可更改，重启沿用本次选择。启用后浏览器操作没有逐次授权询问；此选项不是每次操作的批准。缺少随安装提供的隔离浏览器时会拒绝启动，不会使用个人浏览器。")
                                : qsTr("此开发构建不提供受管隔离浏览器选择；不会向开发用 Node/CLI 添加浏览器参数。浏览器操作没有逐次授权询问。")
                        }
                        RowLayout {
                            Button { objectName: "ownedEngineStart"; text: qsTr("启动本机引擎"); enabled: root.appOwnedEngine.canStart; onClicked: root.appOwnedEngine.start() }
                            Button { objectName: "ownedEngineRestart"; text: qsTr("重启本机引擎"); enabled: root.appOwnedEngine.canRestart; onClicked: root.appOwnedEngine.restart() }
                            Button { objectName: "ownedEngineStop"; text: qsTr("停止本机引擎"); enabled: root.appOwnedEngine.canStop; onClicked: root.appOwnedEngine.stop() }
                        }
                        Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: qsTr("粘贴链接只建立连接，不授予进程控制权。重启会中断运行中的工作，不会撤销已完成的工具操作或重发提示。")
                        }
                        MenuSeparator { Layout.fillWidth: true }
                        Label { Layout.fillWidth: true; text: qsTr("桌面集成"); font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
                        Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            text: root.appApprovalNotices.statusText
                        }
                        CheckBox {
                            objectName: "portalHideOnFullscreen"
                            text: qsTr("全屏时隐藏传送门"); Accessible.name: text
                            Accessible.description: qsTr("退出全屏后，仅在面板已固定或暂存区有内容时恢复。")
                            checked: root.appPanelPreferences.hideOnFullscreen
                            onToggled: root.appPanelPreferences.hideOnFullscreen = checked
                        }
                        PortalAutoPopupSwitch {
                            objectName: "chatPortalAutoPopup"
                            gate: portal.autoPopup
                            onSaveFailed: root.notify(qsTr("自动弹出偏好未能保存。"))
                        }
                        CheckBox {
                            objectName: "desktopKeepalive"
                            visible: Qt.platform.os === "linux"
                            text: qsTr("登录后保持桌面工作台运行"); Accessible.name: text
                            Accessible.description: qsTr("仅管理当前用户的桌面工作台，不启动或停止 DSH。")
                            checked: root.appKeepalivePreferences.enabled
                            nextCheckState: function() {
                                const prefs = root.appKeepalivePreferences
                                if (!prefs.setEnabled(!checked)) root.notify(prefs.error)
                                return prefs.enabled ? Qt.Checked : Qt.Unchecked
                            }
                        }
                        Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            visible: Qt.platform.os === "linux" && !root.appKeepalivePreferences.available
                            text: root.appKeepalivePreferences.unavailableReason
                        }
                        Button {
                            objectName: "chooseLegacyPreferences"
                            text: qsTr("选择旧 config.ini"); Accessible.name: text
                            Accessible.description: qsTr("预览旧版桌面偏好；仅在逐项选择并确认后写入。")
                            enabled: !root.appPreferenceMigration.choosing
                            onClicked: root.appPreferenceMigration.choose(root)
                        }
                        Label { text: root.appPlatform.status; textFormat: Text.PlainText; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                        Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: root.appHost.trayAvailable ? qsTr("系统托盘可用") : qsTr("无系统托盘，可用命令行唤醒工作台、传送门和待办窗") }
                    }
                }
                RemotePanel { remote: root.appRemote }
                ScrollView {
                    id: extensionsPage; contentWidth: availableWidth; clip: true
                    ColumnLayout {
                        width: extensionsPage.availableWidth
                        KitSettings { Layout.fillWidth: true; host: root.appExtensions }
                        ExtensionSlot { Layout.fillWidth: true; host: root.appExtensions; slotName: "settings"; sessionId: root.appEngine.selectedSessionId }
                    }
                }
                ModelRequestSettingsPage {
                    controller: root.appModelRequestSettings
                    editing: settings.visible && settingsTabs.currentIndex === 3
                }
                DataDirectoryPage { store: root.appDesk; ownerWindow: root }
                ConnectionProxyPage {
                    id: proxyPage
                    controller: root.appConnectionProxy
                    editing: settings.visible && settingsTabs.currentIndex === StackLayout.index
                }
            }
        }
        onClosed: {
            launchUrl.clear()
            if (opener && opener.visible && opener.enabled) opener.forceActiveFocus(Qt.BacktabFocusReason)
            opener = null
        }
    }
    LegacyHistoryDialog {
        id: legacyHistory; objectName: "legacyHistoryDialog"; archive: root.appHistory; ownerWindow: root
    }
    PreferenceMigrationDialog { migration: root.appPreferenceMigration }
    KitPanel { host: root.appExtensions }
    DraftDestinationDialog {
        id: destinationChooser; objectName: "draftDestinationDialog"; engine: root.appEngine
        onTransferRequested: (session, text, items) => {
            if (!chat.composeFor(session, text, items))
                root.notify(qsTr("目标会话已变化，未加入其他草稿；原件仍在暂存区。"))
        }
    }
    Connections {
        target: root.appTransport
        function onHostReset() { if (destinationChooser.visible) destinationChooser.reject() }
    }
    PortalWindow {
        id: portal; objectName: "portalWindow"; store: root.appDesk; platform: root.appPlatform; extensions: root.appExtensions
        windowLifetime: root.appWindowLifetime
        palette: root.palette
        // Only the drag overlay is transient. The manual Portal participates in normal last-window close.
        transientParent: automaticOpening ? root : null
        engineConnected: root.appEngine.connected
        hideOnFullscreen: root.appPanelPreferences.hideOnFullscreen
        preferredManualSize: root.manualPortalSize
        onManualSizeChosen: logicalSize => {
            panelPreferences.setValue("manualSize", logicalSize)
            panelPreferences.sync()
            root.manualPortalSize = logicalSize
        }
        onAskRequested: (text, attachments) => {
            portal.hidePanel()
            root.activate("chat")
            if (root.appEngine.connected || root.appEngine.selectedSession) destinationChooser.choose(text, attachments)
            else chat.compose(text, attachments) // No host/session is selected: stays in local scratch.
        }
        onOpenExternalRequested: url => { root.activate("chat"); root.confirmUrl(url) }
        onTodoRequested: root.activate("todo")
    }
    Component {
        id: todoComponent
        TodoWindow {
            store: root.appDesk; service: root.appSharedTodos; transientParent: null
            onConnectionRequested: { root.activate("chat"); root.openSettings(0) }
            windowLifetime: root.appWindowLifetime
            palette: root.palette
        }
    }
    Dialog {
        id: linkConfirm; modal: true; parent: Overlay.overlay; anchors.centerIn: parent
        property string targetUrl; width: Math.min(520, root.width - 24)
        title: qsTr("在系统浏览器中打开？"); standardButtons: Dialog.Open | Dialog.Cancel
        contentItem: Label { text: linkConfirm.targetUrl; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere }
        onAccepted: if (!root.appPlatform.openExternal(targetUrl)) root.notify(qsTr("无法打开此地址；只允许 HTTP 或 HTTPS"))
        onClosed: targetUrl = ""
    }
    Popup {
        id: toast; property string message; parent: Overlay.overlay; x: (parent.width - width) / 2; y: parent.height - height - 22
        width: Math.min(560, root.width - 24); contentItem: Label { text: toast.message; textFormat: Text.PlainText; wrapMode: Text.WordWrap }
        Timer { id: toastExpiry; interval: 4500; onTriggered: toast.close() }
    }
    Binding { target: root.appExtensions; property: "darkTheme"; value: appearance.effectiveDark }
    Connections {
        target: root.appHost
        function onActivated(intent) { root.activate(intent) }
        function onQuitRequested() {
            const prefs = root.appKeepalivePreferences
            if (!prefs.available || prefs.setEnabled(false)) root.appWindowLifetime.quit()
            else { root.activate("chat"); root.notify(prefs.error) }
        }
    }
    Connections {
        target: root.appApprovalNotices
        function onNavigationRequested(sessionId, eventId, epoch) {
            if (settings.visible) settings.close()
            chat.openNotifiedApproval(sessionId, eventId, epoch)
            root.activate("chat")
        }
    }
    Connections { target: root.appPlatform; function onPortalDismissed() { portal.hidePanel() } }
    Connections {
        target: root.appExtensions
        function onOpenExternalRequested(url) { root.confirmUrl(url) }
        function onCopyRequested(text) { root.appPlatform.copyText(text) }
        function onNoticeRequested(text) { root.notify(text) }
        function onPageRequested(page) {
            if (page === "sessions") { settings.close(); root.activate("chat") }
            else root.openSettings(page === "plugins" ? 2 : 0)
        }
        function onInsertRequested(sessionId, text) {
            if (sessionId && sessionId !== root.appEngine.selectedSessionId) { root.notify(qsTr("会话已切换，未将扩展文本写入其他会话")); return }
            root.activate("chat"); chat.compose(text, [])
        }
    }
}
