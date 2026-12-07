import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as Native

Native.GXMainWindow {
    id: root
    objectName: "workspaceWindow"
    required property var appTransport
    required property var appEngine
    required property var appChatHosts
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
    titlebar.iconSource: "qrc:/app/icon.svg"
    titlebar.menuVisible: false // The workbench menu also restores focus to its opener.
    windowColor: Native.GxdePalette.window
    borderColor: Native.GxdePalette.frameBorder
    translucentBackground: appPlatform.chatBackdropActive
    Binding on windowRadius {
        // GXMainWindow masks its entire decorated frame with a shader. The raster backend cannot draw it.
        when: root.contentItem.GraphicsInfo.api === GraphicsInfo.Software
        value: 0
    }
    property size manualPortalSize: panelPreferences.value("manualSize", Qt.size(-1, -1))
    Core.Settings {
        id: panelPreferences
        category: "panel"
    }
    QtObject {
        // With no portal preference GXDE may announce GtkTheme without changing Qt's style hints.
        readonly property string toolkitScheme: {
            if (appearance.scheme !== "system") return appearance.scheme
            if (Qt.platform.os === "linux" && root.appPlatform.dark !== Native.GxdeTheme.systemDark)
                return root.appPlatform.dark ? "dark" : "light"
            return "system"
        }
        function applyScheme() {
            if (toolkitScheme === "system") Native.GxdeTheme.followSystem = true
            else Native.GxdeTheme.isDark = toolkitScheme === "dark"
        }
        onToolkitSchemeChanged: applyScheme()
        Component.onCompleted: applyScheme()
    }
    Connections {
        target: root.appPanelPreferences
        function onSaveRequested(enabled) {
            // Do not bind a default property on Settings: absence is significant for migration.
            panelPreferences.setValue("hideOnFullscreen", enabled)
            panelPreferences.sync()
        }
        function onManualSaveFailed() { settings.notify(qsTr("全屏隐藏偏好未能保存。")) }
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
        else if (hostViews.itemAt(appChatHosts.currentIndex)) hostViews.itemAt(appChatHosts.currentIndex).focusDesktopMenu()
    }
    function openSettings(section, opener) {
        settings.openSection(section, opener || root.activeFocusItem)
    }
    Shortcut {
        // Qt maps the portable Ctrl modifier to Command on macOS.
        sequence: "Ctrl+,"
        context: Qt.WindowShortcut
        enabled: !settings.visible && !desktopMenu.visible
        autoRepeat: false
        onActivated: root.openSettings(0)
    }
    function openLocalSafetyCenter(owner) {
        const reason = appHost.openLocalSafetyCenter()
        if (!reason) return
        safetyUnavailable.transientParent = owner
        safetyUnavailable.reason = reason
        safetyUnavailable.open()
    }
    function confirmUrl(url, owner = root) {
        if (linkConfirm.visible) return
        linkConfirm.returnFocusItem = owner.activeFocusItem
        linkConfirm.transientParent = owner
        linkConfirm.targetUrl = String(url)
        linkConfirm.open()
    }
    function notify(text) { toast.showMessage(text) }
    function openDesktopRoute(route, opener) {
        root.restoreFocus(opener)
        switch (route) {
        case "settings": root.openSettings(0, opener); break
        case "remote": root.openSettings(1, opener); break
        case "extensions": root.openSettings(2, opener); break
        case "localSafety": root.openLocalSafetyCenter(root); break
        case "appearance": appearance.routeOpener = opener; appearance.open(); break
        case "history": legacyHistory.routeOpener = opener; legacyHistory.open(); break
        case "about": aboutDialog.routeOpener = opener; aboutDialog.open(); break
        case "portal": root.activate("portal"); break
        case "todo": root.activate("todo"); break
        }
    }
    Native.Menu {
        id: desktopMenu
        objectName: "desktopMenu"
        title: qsTr("桌面菜单")
        // Keep the native controls in the owning window's accessibility tree.
        popupType: Popup.Item
        focus: true
        // An item popup is constrained to its window, even when part of that window is offscreen.
        readonly property rect area: root.workArea.width > 0 && root.workArea.height > 0
                                     ? root.workArea : Qt.rect(root.x, root.y, root.width, root.height)
        leftMargin: Math.max(0, area.x - root.x)
        rightMargin: Math.max(0, root.x + root.width - area.x - area.width)
        topMargin: Math.max(0, area.y - root.y)
        bottomMargin: Math.max(0, root.y + root.height - area.y - area.height)
        width: Math.max(1, Math.min(248, root.width - leftMargin - rightMargin))
        height: Math.max(1, Math.min(implicitHeight, root.height - topMargin - bottomMargin))
        property Item opener: null
        property string pendingRoute: ""
        // The GX list remains flickable, but only Menu may choose the next action.
        Binding { target: desktopMenu.contentItem; property: "keyNavigationEnabled"; value: false }
        onCurrentIndexChanged: {
            if (opened && currentIndex >= 0 && contentItem.contentHeight > contentItem.height)
                contentItem.positionViewAtIndex(currentIndex, ListView.Contain)
        }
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
        // Let Quick see outside presses on the CSD while the menu is open. Otherwise
        // QWindowKit handles a titlebar press as a potential move before the overlay sees it.
        onAboutToShow: root.windowAgent.setHitTestVisible(root.titlebar, true)
        onOpened: currentIndex = 1
        onClosed: {
            root.windowAgent.setHitTestVisible(root.titlebar, false)
            if (pendingRoute) finishRoute()
            else root.restoreFocus(opener)
        }
        Native.MenuItem { text: qsTr("工作台"); enabled: false; font.bold: true }
        Native.MenuItem {
            objectName: "settingsMenuItem"; text: qsTranslate("ChatWorkspace", "设置"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("settings")
        }
        Native.MenuItem {
            objectName: "remoteButton"
            text: root.appRemote.online ? qsTr("远控在线") : (root.appRemote.available ? qsTr("远控离线") : qsTr("远控"))
            Accessible.name: text
            onTriggered: desktopMenu.activateRoute("remote")
        }
        Native.MenuItem {
            objectName: "extensionsButton"; text: qsTr("扩展"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("extensions")
        }
        Native.MenuItem {
            objectName: "legacyHistoryButton"; text: qsTr("旧版聊天归档"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("history")
        }
        Native.MenuSeparator {}
        Native.MenuItem { text: qsTr("桌面工具"); enabled: false; font.bold: true }
        Native.MenuItem {
            objectName: "portalButton"; text: qsTr("传送门"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("portal")
        }
        Native.MenuItem {
            objectName: "todoButton"; text: qsTr("待办"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("todo")
        }
        Native.MenuItem {
            objectName: "localSafetyMenuItem"
            visible: Qt.platform.os === "linux"
            text: qsTr("本机安全中心"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("localSafety")
        }
        Native.MenuSeparator {}
        Native.MenuItem { text: qsTr("外观与帮助"); enabled: false; font.bold: true }
        Native.MenuItem {
            objectName: "chatAppearanceButton"; text: qsTr("外观"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("appearance")
        }
        Native.MenuItem {
            objectName: "aboutButton"; text: qsTr("关于"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("about")
        }
    }
    component HostPage: ChatWorkspace {
        id: hostPage
        required property int hostIndex
        required property var notices
        objectName: hostIndex === 0 ? "chatWorkspace" : "chatWorkspace-" + hostIndex
        enabled: hostIndex === root.appChatHosts.currentIndex
        materialActive: root.appPlatform.chatBackdropActive
        reduceMotion: appearance.reduceMotion
        onSettingsRequested: root.openSettings(0)
        onDesktopMenuRequested: anchor => desktopMenu.openFrom(anchor)
        onPortalRequested: root.activate("portal")
        onTodoRequested: root.activate("todo")
        KitPanel {
            host: hostPage.extensions; selectedSessionId: hostPage.engine.selectedSessionId
            transientParent: settings.visible ? settings : root
        }
        Connections {
            target: hostPage.notices
            function onNavigationRequested(sessionId, eventId, epoch) {
                if (settings.visible) settings.close()
                root.appChatHosts.select(hostPage.hostIndex)
                if (hostPage.openNotifiedApproval(sessionId, eventId, epoch)) root.activate("chat")
            }
        }
        Connections {
            target: hostPage.extensions
            function onOpenExternalRequested(url) { root.confirmUrl(url) }
            function onCopyRequested(text) { root.appPlatform.copyText(text) }
            function onNoticeRequested(text) { root.notify(text) }
            function onPageRequested(page) {
                if (page === "sessions") { settings.close(); root.appChatHosts.select(hostPage.hostIndex); root.activate("chat") }
                else root.openSettings(page === "plugins" ? 2 : 0)
            }
            function onInsertRequested(sessionId, text) {
                if (!hostPage.enabled || (sessionId && sessionId !== hostPage.engine.selectedSessionId)) {
                    root.notify(qsTr("会话已切换，未将扩展文本写入其他会话")); return
                }
                root.activate("chat"); hostPage.compose(text, [])
            }
        }
    }
    RowLayout {
        anchors.fill: parent; spacing: 0
        ColumnLayout {
            spacing: 0
            Layout.fillWidth: true; Layout.fillHeight: true
            Native.ComboBox {
                objectName: "chatHostSelector"
                visible: count > 1
                model: root.appChatHosts.labels
                currentIndex: root.appChatHosts.currentIndex
                Accessible.name: qsTr("聊天宿主")
                onActivated: index => root.appChatHosts.select(index)
            }
            StackLayout {
                id: hostViews
                Layout.fillWidth: true; Layout.fillHeight: true
                currentIndex: root.appChatHosts.currentIndex
                HostPage {
                    id: desktopChat
                    hostIndex: 0; engine: root.appEngine
                    extensions: root.appExtensions; notices: root.appApprovalNotices
                }
                Repeater {
                    model: root.appChatHosts
                    delegate: HostPage {
                        required property int index
                        required property var chatEngine
                        required property var hostExtensions
                        required property var hostNotices
                        hostIndex: index + 1; engine: chatEngine
                        extensions: hostExtensions; notices: hostNotices
                    }
                }
            }
        }
        Native.Pane {
            // Reserve space beside the conversation, never over its text or composer.
            visible: !!root.appExtensions.mascotSource && root.width >= 740 && root.height >= 400
            Layout.fillHeight: true
            Layout.preferredWidth: Math.min(304, Math.max(Math.floor(root.width / 4),
                                                          mascotHost.implicitWidth + leftPadding + rightPadding))
            contentItem: MascotHost { id: mascotHost; host: root.appExtensions }
        }
    }
    AboutDialog {
        id: aboutDialog; about: root.appAbout
        transientParent: root
        property Item routeOpener: null
        onOpenExternalRequested: address => root.confirmUrl(address, aboutDialog)
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    ChatAppearanceDialog {
        id: appearance; platform: root.appPlatform; chatWindow: root
        property Item routeOpener: null
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    WorkbenchSettings {
        id: settings
        shell: root
        portalGate: portal.autoPopup
    }
    WorkbenchDialog {
        id: safetyUnavailable
        objectName: "localSafetyUnavailableDialog"
        property string reason
        title: qsTr("本机安全中心")
        transientParent: root
        modality: Qt.WindowModal
        standardButtons: DialogButtonBox.Close
        frameWidth: Math.min(460, transientParent.width - 32)
        frameHeight: Math.min(transientParent.height - 32, Math.max(168, safetyReason.implicitHeight + 112))
        onOpened: standardButton(DialogButtonBox.Close).forceActiveFocus(Qt.PopupFocusReason)
        Native.Label {
            id: safetyReason
            width: parent.width
            anchors.verticalCenter: parent.verticalCenter
            text: safetyUnavailable.reason; textFormat: Text.PlainText; wrapMode: Text.Wrap
        }
    }
    LegacyHistoryDialog {
        id: legacyHistory; objectName: "legacyHistoryDialog"; archive: root.appHistory; ownerWindow: root
        property Item routeOpener: null
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    PreferenceMigrationDialog {
        migration: root.appPreferenceMigration
        transientParent: settings
        availableArea: root.workArea
    }
    DraftDestinationDialog {
        id: destinationChooser; objectName: "draftDestinationDialog"; engine: root.appEngine
        transientParent: root
        availableArea: root.workArea
        onTransferRequested: (session, text, items) => {
            root.appChatHosts.select(0)
            if (!desktopChat.composeFor(session, text, items))
                root.notify(qsTr("目标会话已变更，草稿未添加。请从暂存区重新选择会话。"))
        }
    }
    Connections {
        target: root.appTransport
        function onHostReset() {
            portal.dismissSpeech()
            if (destinationChooser.visible) destinationChooser.reject()
        }
    }
    Connections {
        target: root.appChatHosts
        function onCurrentChanged() { portal.dismissSpeech() }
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
            root.appChatHosts.select(0)
            root.activate("chat")
            if (root.appEngine.connected || root.appEngine.selectedSession) destinationChooser.choose(text, attachments)
            else desktopChat.compose(text, attachments) // Scratch belongs to the desktop host.
        }
        onOpenExternalRequested: url => { root.activate("chat"); root.confirmUrl(url) }
        onTodoRequested: root.activate("todo")
    }
    Component {
        id: todoComponent
        TodoWindow {
            palette: root.palette
            store: root.appDesk; service: root.appSharedTodos; transientParent: null
            onConnectionRequested: { root.appChatHosts.select(0); root.activate("chat"); root.openSettings(0) }
            windowLifetime: root.appWindowLifetime
        }
    }
    Native.GXDialog {
        id: linkConfirm
        transientParent: root
        property string targetUrl
        property Item returnFocusItem: null
        title: qsTr("在系统浏览器中打开？")
        standardButtons: DialogButtonBox.Open | DialogButtonBox.Cancel
        frameWidth: Math.max(280, Math.min(520, transientParent.width - 48))
        Native.Label { width: parent.width; text: linkConfirm.targetUrl; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere }
        onAccepted: {
            returnFocusItem = null // Do not reclaim focus from a browser opened by the user.
            if (!root.appPlatform.openExternal(targetUrl)) root.notify(qsTr("无法打开此地址；只允许 HTTP 或 HTTPS"))
        }
        onClosed: {
            const opener = returnFocusItem
            const owner = transientParent
            returnFocusItem = null
            targetUrl = ""
            Qt.callLater(() => {
                if (linkConfirm.visible || !owner || !owner.visible || !opener || !opener.visible
                        || !opener.enabled || opener.Window.window !== owner) return
                owner.requestActivate()
                opener.forceActiveFocus(Qt.BacktabFocusReason)
            })
        }
    }
    WorkbenchNotice { id: toast }
    Binding {
        target: root.appExtensions
        property: "darkTheme"
        // Follow the native desktop, including GXDE GtkTheme when the portal has no preference.
        value: appearance.scheme === "system" ? root.appPlatform.dark : appearance.effectiveDark
    }
    Connections {
        target: root.appHost
        function onActivated(intent) { root.activate(intent) }
        function onQuitRequested() {
            const prefs = root.appKeepalivePreferences
            if (!prefs.enabled || prefs.setEnabled(false)) root.appWindowLifetime.quit()
            else { root.activate("chat"); root.notify(prefs.error) }
        }
    }
    Connections { target: root.appPlatform; function onPortalDismissed() { portal.hidePanel() } }
}
