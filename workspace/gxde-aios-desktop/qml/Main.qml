import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as Native
import GxdeKit 1.0 as GX

Native.GXMainWindow {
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
    readonly property rect workArea: appPlatform.chatWorkArea
    width: 1180; height: 780
    minimumWidth: workArea.width > 0 ? Math.min(740, workArea.width) : 740
    minimumHeight: workArea.height > 0 ? Math.min(520, workArea.height) : 520
    function fitWorkbench() {
        const area = workArea
        if (area.width <= 0 || area.height <= 0 || visibility === Window.Maximized || visibility === Window.FullScreen) return
        if (width > area.width) width = area.width
        if (height > area.height) height = area.height
        x = Math.max(area.x, Math.min(x, area.x + area.width - width))
        y = Math.max(area.y, Math.min(y, area.y + area.height - height))
    }
    onWorkAreaChanged: if (visible && visibility === Window.Windowed) Qt.callLater(fitWorkbench)
    title: qsTr("GXDE AIOS · 桌面工作台")
    visible: false
    onClosing: close => {
        if (root.appWindowLifetime.hideOnClose()) {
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
    titlebar.iconSource: "qrc:/app/icon.svg"
    titlebar.menuVisible: false // The workbench menu also restores focus to its opener.
    windowColor: Native.GxdePalette.window
    borderColor: Native.GxdeTheme.isDark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.11)
    translucentBackground: appPlatform.chatBackdropActive
    property size manualPortalSize: panelPreferences.value("manualSize", Qt.size(-1, -1))
    Core.Settings {
        id: panelPreferences
        category: "panel"
    }
    Connections {
        target: appearance
        function applyScheme() {
            if (appearance.scheme === "system") Native.GxdeTheme.followSystem = true
            else Native.GxdeTheme.isDark = appearance.scheme === "dark"
        }
        function onSchemeChanged() { applyScheme() }
        Component.onCompleted: applyScheme()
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
        fitWorkbench()
        if (!visible || visibility === Window.Minimized) showNormal()
        Qt.callLater(fitWorkbench)
        raise(); requestActivate()
    }
    function restoreFocus(opener) {
        if (opener && opener.visible && opener.enabled) opener.forceActiveFocus(Qt.BacktabFocusReason)
        else chat.focusDesktopMenu()
    }
    function openSettings(section, opener) {
        if (!settings.visible) settings.opener = opener || root.activeFocusItem
        settingsTabs.currentIndex = section
        settings.open()
    }
    function confirmUrl(url) {
        linkConfirm.targetUrl = String(url)
        linkConfirm.open()
    }
    function notify(text) { toast.message = text; toast.open(); toastExpiry.restart() }
    function openDesktopRoute(route, opener) {
        root.restoreFocus(opener)
        switch (route) {
        case "settings": root.openSettings(0, opener); break
        case "remote": root.openSettings(1, opener); break
        case "extensions": root.openSettings(2, opener); break
        case "appearance": appearance.routeOpener = opener; appearance.open(); break
        case "history": legacyHistory.routeOpener = opener; legacyHistory.open(); break
        case "about": aboutDialog.routeOpener = opener; aboutDialog.open(); break
        case "portal": root.activate("portal"); break
        case "todo": root.activate("todo"); break
        }
    }
    GX.Menu {
        id: desktopMenu
        objectName: "desktopMenu"
        title: qsTr("桌面菜单")
        focus: true
        width: 248
        property Item opener: null
        property string pendingRoute: ""
        function openFrom(anchor) {
            opener = anchor
            pendingRoute = ""
            popup(anchor, 0, anchor.height)
        }
        function activateRoute(route) {
            pendingRoute = route
            if (visible) close()
            else finishRoute()
        }
        function finishRoute() {
            const route = pendingRoute
            const anchor = opener
            pendingRoute = ""
            Qt.callLater(() => root.openDesktopRoute(route, anchor))
        }
        onOpened: currentIndex = 1
        onClosed: {
            if (pendingRoute) finishRoute()
            else root.restoreFocus(opener)
        }
        GX.MenuItem { text: qsTr("工作台"); enabled: false; font.bold: true }
        GX.MenuItem {
            objectName: "settingsMenuItem"; text: qsTranslate("ChatWorkspace", "设置"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("settings")
        }
        GX.MenuItem {
            objectName: "remoteButton"
            text: root.appRemote.online ? qsTr("远控在线") : (root.appRemote.available ? qsTr("远控离线") : qsTr("远控"))
            Accessible.name: text
            onTriggered: desktopMenu.activateRoute("remote")
        }
        GX.MenuItem {
            objectName: "extensionsButton"; text: qsTr("扩展"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("extensions")
        }
        GX.MenuItem {
            objectName: "legacyHistoryButton"; text: qsTr("旧版聊天归档"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("history")
        }
        GX.MenuSeparator {}
        GX.MenuItem { text: qsTr("桌面工具"); enabled: false; font.bold: true }
        GX.MenuItem {
            objectName: "portalButton"; text: qsTr("传送门"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("portal")
        }
        GX.MenuItem {
            objectName: "todoButton"; text: qsTr("待办"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("todo")
        }
        GX.MenuSeparator {}
        GX.MenuItem { text: qsTr("外观与帮助"); enabled: false; font.bold: true }
        GX.MenuItem {
            objectName: "chatAppearanceButton"; text: qsTr("外观"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("appearance")
        }
        GX.MenuItem {
            objectName: "aboutButton"; text: qsTr("关于"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("about")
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
            onDesktopMenuRequested: anchor => desktopMenu.openFrom(anchor)
            onPortalRequested: root.activate("portal")
            onTodoRequested: root.activate("todo")
        }
        GX.Pane {
            visible: !!root.appExtensions.mascotSource && root.width >= 1080
            Layout.preferredWidth: 202; Layout.alignment: Qt.AlignBottom
            MascotHost { host: root.appExtensions; width: parent.width }
        }
    }
    AboutDialog {
        id: aboutDialog; about: root.appAbout
        property Item routeOpener: null
        onOpenExternalRequested: address => root.confirmUrl(address)
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    ChatAppearanceDialog {
        id: appearance; platform: root.appPlatform; chatWindow: root
        property Item routeOpener: null
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    GX.Dialog {
        id: settings; objectName: "settingsDialog"; modal: true; parent: Overlay.overlay
        focus: true
        property Item opener: null
        padding: width < 720 ? 12 : 16
        onOpened: {
            root.appKeepalivePreferences.refresh()
            settingsTabs.currentItem.forceActiveFocus(Qt.PopupFocusReason)
        }
        anchors.centerIn: parent
        // Grow only as far as needed for the localized tab strip, never beyond the workbench.
        width: Math.min(root.width - 32, Math.max(720, settingsTabs.naturalTabSpan
                        + settingsTabs.leftPadding + settingsTabs.rightPadding + 2 * GX.Theme.spaceXL))
        height: Math.min(650, root.height - 48)
        title: qsTr("工作台设置"); standardButtons: Dialog.Close
        contentItem: ColumnLayout {
            spacing: 12
            GX.TabBar {
                id: settingsTabs; objectName: "settingsTabs"; Layout.fillWidth: true
                Layout.minimumWidth: 0
                function movePage(delta) {
                    setCurrentIndex((currentIndex + delta + count) % count)
                    currentItem.forceActiveFocus(Qt.TabFocusReason)
                }
                component SettingsTab: GX.TabButton {
                    id: tab
                    TextMetrics { id: unwrapped; text: tab.text; font: tab.font }
                    implicitWidth: Math.ceil(unwrapped.advanceWidth) + leftPadding + rightPadding
                    width: Math.min(settingsTabs.availableWidth, Math.ceil(implicitWidth) + settingsTabs.extraPerTab)
                    contentItem: GX.Label {
                        text: tab.text; font: tab.font; color: tab.icon.color
                        textFormat: Text.PlainText; wrapMode: Text.Wrap
                        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                        Accessible.ignored: true
                    }
                    // One stop for the tab list; Tab continues into the selected page.
                    focusPolicy: checked ? Qt.StrongFocus : Qt.ClickFocus
                    Accessible.name: text
                    Accessible.selected: checked
                    Keys.onLeftPressed: TabBar.tabBar.movePage(mirrored ? 1 : -1)
                    Keys.onRightPressed: TabBar.tabBar.movePage(mirrored ? -1 : 1)
                }
                SettingsTab { objectName: "engineSettingsTab"; text: qsTr("引擎连接") }
                SettingsTab { objectName: "remoteSettingsTab"; text: qsTr("远程设备") }
                SettingsTab { objectName: "extensionsSettingsTab"; text: qsTr("社区扩展") }
                SettingsTab { objectName: "modelSettingsTab"; text: qsTr("模型请求") }
                SettingsTab { objectName: "dataSettingsTab"; text: qsTr("数据目录") }
                SettingsTab { objectName: "proxySettingsTab"; text: qsTr("连接代理") }
            }
            StackLayout {
                currentIndex: settingsTabs.currentIndex; Layout.fillWidth: true; Layout.fillHeight: true
                GX.ScrollView {
                    id: loginPage; clip: true; contentWidth: availableWidth
                    ColumnLayout {
                        width: loginPage.availableWidth; spacing: 8
                        GX.Label { Layout.fillWidth: true; text: qsTr("连接到 DSH"); font.pixelSize: 20; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
                        GX.Label {
                            text: qsTr("启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。")
                            wrapMode: Text.WordWrap; Layout.fillWidth: true
                        }
                        GX.TextField {
                            id: launchUrl; objectName: "launchUrl"; Layout.fillWidth: true
                            placeholderText: "http://127.0.0.1:3080/?token=…"; echoMode: TextInput.Password
                            Accessible.name: qsTr("DSH 启动链接"); selectByMouse: true
                            onAccepted: if (loginButton.enabled) loginButton.clicked()
                        }
                        RowLayout {
                            GX.PrimaryButton {
                                id: loginButton; objectName: "loginButton"; text: qsTr("连接"); Accessible.name: text
                                enabled: launchUrl.text.trim().length > 0 && !root.appTransport.authenticating
                                onClicked: { root.appTransport.login(launchUrl.text.trim()); launchUrl.clear() }
                            }
                            GX.Button { objectName: "disconnectEngine"; text: qsTr("断开"); enabled: root.appTransport.authenticated || root.appTransport.authenticating; onClicked: root.appTransport.logout() }
                            GX.BusyIndicator { running: root.appTransport.authenticating; visible: running; implicitHeight: 24; implicitWidth: 24 }
                        }
                        GX.Label { text: root.appTransport.statusText; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText; Layout.fillWidth: true }
                        GX.Label { text: root.appTransport.origin.toString(); textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideMiddle }
                        GX.Label { Layout.topMargin: 8; Layout.fillWidth: true; text: qsTr("桌面管理的本机引擎"); font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
                        GX.Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            text: root.appOwnedEngine.statusText
                        }
                        GX.CheckBox {
                            objectName: "browserUseEnabled"
                            Layout.fillWidth: true
                            text: qsTr("本次启用隔离浏览器工具")
                            checked: root.appOwnedEngine.browserUseEnabled
                            enabled: root.appOwnedEngine.browserUseSupported && root.appOwnedEngine.canStart
                            onToggled: root.appOwnedEngine.browserUseEnabled = checked
                            Accessible.description: qsTr("仅在启动前选择；启动后不能更改，主动重启沿用本次选择。浏览器操作没有逐次授权询问。")
                        }
                        GX.Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            text: root.appOwnedEngine.browserUseSupported
                                ? qsTr("默认关闭，仅在启动前选择；运行期间不可更改，重启沿用本次选择。启用后浏览器操作没有逐次授权询问；此选项不是每次操作的批准。缺少随安装提供的隔离浏览器时会拒绝启动，不会使用个人浏览器。")
                                : qsTr("此开发构建不提供受管隔离浏览器选择；不会向开发用 Node/CLI 添加浏览器参数。浏览器操作没有逐次授权询问。")
                        }
                        RowLayout {
                            GX.Button { objectName: "ownedEngineStart"; text: qsTr("启动本机引擎"); enabled: root.appOwnedEngine.canStart; onClicked: root.appOwnedEngine.start() }
                            GX.Button { objectName: "ownedEngineRestart"; text: qsTr("重启本机引擎"); enabled: root.appOwnedEngine.canRestart; onClicked: root.appOwnedEngine.restart() }
                            GX.Button { objectName: "ownedEngineStop"; text: qsTr("停止本机引擎"); enabled: root.appOwnedEngine.canStop; onClicked: root.appOwnedEngine.stop() }
                        }
                        GX.Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: qsTr("粘贴链接只建立连接，不授予进程控制权。重启会中断运行中的工作，不会撤销已完成的工具操作或重发提示。")
                        }
                        GX.MenuSeparator { Layout.fillWidth: true }
                        GX.Label { Layout.fillWidth: true; text: qsTr("桌面集成"); font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
                        GX.Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            text: root.appApprovalNotices.statusText
                        }
                        GX.CheckBox {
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
                        GX.CheckBox {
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
                        GX.Label {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            visible: Qt.platform.os === "linux" && !root.appKeepalivePreferences.available
                            text: root.appKeepalivePreferences.unavailableReason
                        }
                        GX.Button {
                            objectName: "chooseLegacyPreferences"
                            text: qsTr("选择旧 config.ini"); Accessible.name: text
                            Accessible.description: qsTr("预览旧版桌面偏好；仅在逐项选择并确认后写入。")
                            enabled: !root.appPreferenceMigration.choosing
                            onClicked: root.appPreferenceMigration.choose(root)
                        }
                        GX.Label { text: root.appPlatform.status; textFormat: Text.PlainText; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                        GX.Label {
                            id: trayStatus
                            Layout.fillWidth: true; wrapMode: Text.Wrap
                            property bool available: false
                            text: available ? qsTr("系统托盘可用") : qsTr("无系统托盘，可用命令行唤醒工作台、传送门和待办窗")
                            Timer {
                                running: root.visible && settings.visible && loginPage.visible
                                interval: 1000; repeat: true; triggeredOnStart: true
                                onTriggered: trayStatus.available = root.appHost.trayAvailable()
                            }
                        }
                    }
                }
                RemotePanel { remote: root.appRemote }
                GX.ScrollView {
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
            root.restoreFocus(opener)
            opener = null
        }
    }
    LegacyHistoryDialog {
        id: legacyHistory; objectName: "legacyHistoryDialog"; archive: root.appHistory; ownerWindow: root
        property Item routeOpener: null
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    PreferenceMigrationDialog { migration: root.appPreferenceMigration }
    KitPanel { host: root.appExtensions; selectedSessionId: root.appEngine.selectedSessionId }
    DraftDestinationDialog {
        id: destinationChooser; objectName: "draftDestinationDialog"; engine: root.appEngine
        transientParent: root
        availableArea: root.workArea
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
            // Capture the Portal's screen before hiding it. QScreen and Window both use global logical coordinates.
            if (portal.screen && root.screen !== portal.screen) root.screen = portal.screen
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
            palette: root.palette
            store: root.appDesk; service: root.appSharedTodos; transientParent: null
            onConnectionRequested: { root.activate("chat"); root.openSettings(0) }
            windowLifetime: root.appWindowLifetime
        }
    }
    GX.Dialog {
        id: linkConfirm; modal: true; parent: Overlay.overlay; anchors.centerIn: parent
        property string targetUrl; width: Math.min(520, root.width - 24)
        title: qsTr("在系统浏览器中打开？"); standardButtons: Dialog.Open | Dialog.Cancel
        contentItem: GX.Label { text: linkConfirm.targetUrl; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere }
        onAccepted: if (!root.appPlatform.openExternal(targetUrl)) root.notify(qsTr("无法打开此地址；只允许 HTTP 或 HTTPS"))
        onClosed: targetUrl = ""
    }
    GX.Popup {
        id: toast; property string message; parent: Overlay.overlay; x: (parent.width - width) / 2; y: parent.height - height - 22
        width: Math.min(560, root.width - 24); contentItem: GX.Label { text: toast.message; textFormat: Text.PlainText; wrapMode: Text.WordWrap }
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
            if (chat.openNotifiedApproval(sessionId, eventId, epoch))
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
