import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as Native
import QtQuick.Dialogs as Dialogs
import Gxde.Native 1.0 as App
import "ChatColors.js" as Colors

Native.GXMainWindow {
    id: root
    objectName: "workspaceWindow"
    required property var appTransport
    required property var appEngine
    required property var appChatHosts
    required property var appOwnedEngine
    required property var appModelRequestSettings
    required property var appCatalogMetadata
    required property var appConnectionProxy
    required property var appMcpStdio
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
    readonly property var settings: settingsLoader.item
    readonly property bool settingsVisible: settings !== null && settings.visible
    property Window extensionPanelOwner: root
    onActiveChanged: if (active && !root.appExtensions.panelVisible) extensionPanelOwner = root
    readonly property bool canRestartSelectedCore: appChatHosts.currentTransport === appTransport && appOwnedEngine.canRestart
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
    title: qsTr("小埃同学")
    visible: false
    onClosing: close => {
        if (root.appWindowLifetime.hideOnClose()) {
            // Accepting close destroys the native surface even when the process stays alive.
            close.accepted = false
            root.hide()
        }
    }
    titlebar.title: root.title
    titlebar.iconName: ""
    titlebar.iconSource: appExtensions.mascotSource || appExtensions.xiaoaiTitleAvatar.toString() || "qrc:/app/chat-mark.svg"
    titlebar.backgroundTransparent: true
    titlebar.background: null
    titlebar.menuVisible: true
    titlebar.menu: desktopMenu
    titlebar.optionButton.objectName: "desktopMenuButton"
    titlebar.optionButton.Accessible.name: desktopMenu.title
    titlebar.optionButton.focusPolicy: Qt.StrongFocus
    // Keep the native hit target and glyph; only its pointer feedback gets a small inset fill.
    titlebar.optionButton.hoverSource: root.titlebar.optionButton.normalSource
    titlebar.optionButton.pressSource: root.titlebar.optionButton.normalSource
    titlebar.optionButton.background: Item {
        Rectangle {
            anchors.centerIn: parent
            width: parent.width - 12; height: parent.height - 12
            radius: 7
            visible: root.titlebar.optionButton.hovered || root.titlebar.optionButton.down
            color: Native.GxdePalette.itemHover
        }
    }
    Rectangle {
        parent: root.titlebar.optionButton
        anchors.fill: parent; anchors.margins: 2
        // A popup can return focus with PopupFocusReason; the opener still handles Return.
        visible: root.titlebar.optionButton.activeFocus && !desktopMenu.visible
        color: "transparent"; radius: 4
        border.width: 2; border.color: Native.GxdePalette.highlight
        Accessible.ignored: true
    }
    Shortcut {
        enabled: root.titlebar.optionButton.activeFocus && !desktopMenu.visible
        sequences: ["Space", "Return", "Enter", "Down"]
        autoRepeat: false
        onActivated: {
            desktopMenu.keyboardOpen = true
            root.titlebar.showMenu()
        }
    }
    aboutActionVisible: false
    quitActionVisible: false
    backgroundActionVisible: false
    windowBackground.appName: ""
    windowBackground.useGlobalBackground: false
    windowBackground.customBackgroundPaths: backdrop.paths
    App.ChatWindowBackground { id: backdrop; onImageReplaced: root.refreshBackground() }
    Dialogs.FileDialog {
        id: backgroundPicker
        title: qsTr("选择窗口背景图片")
        parentWindow: root
        fileMode: Dialogs.FileDialog.OpenFile
        nameFilters: [qsTr("图片 (*.png *.jpg *.jpeg *.bmp *.webp)")]
        onAccepted: {
            const reason = backdrop.selectImage(selectedFile)
            if (reason) root.notify(reason)
            root.restoreFocus(root.titlebar.optionButton)
        }
        onRejected: root.restoreFocus(root.titlebar.optionButton)
    }
    // GXMainWindow paints this base, then its full-frame picture, inside the native outer mask.
    windowColor: Colors.frame(Native.GxdeTheme.isDark)
    // Qt negotiates the alpha visual before the native surface exists. Once created,
    // clear an undecorated client's complete pixel extent, including fractional-DPR edges.
    color: !appPlatform.chatSurfaceReady || decorated || blurActive
           ? "transparent" : windowColor
    borderColor: Native.GxdePalette.frameBorder
    translucentBackground: false
    readonly property bool dialogMaterialWanted: appearance.materialWanted
    // Keep the native mask, blur result and opaque fallback under one owner.
    enableBlurWindow: appearance.toolkitBackdrop && appearance.materialWanted
    Binding on windowRadius {
        // GXMainWindow masks its entire decorated frame with a shader. The raster backend cannot draw it.
        when: Qt.platform.os !== "osx" && root.contentItem.GraphicsInfo.api === GraphicsInfo.Software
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
        function onManualSaveFailed() {
            const message = qsTr("全屏隐藏偏好未能保存。")
            if (root.settingsVisible) settings.notify(message)
            else root.notify(message)
        }
    }

    // A popup transient to the hidden workspace is not mapped in daemon mode.
    Window {
        id: trayAnchor
        transientParent: null
        flags: Qt.Tool | Qt.FramelessWindowHint
        width: 1; height: 1
        color: "transparent"
        opacity: 0
    }
    Native.Menu {
        id: trayMenu
        parent: trayAnchor.contentItem
        onClosed: trayAnchor.hide()
        popupType: Popup.Window
        Component {
            id: trayEntry
            Native.MenuItem {
                required property var command
                text: command ? command.text : ""
                enabled: command && command.enabled
                onTriggered: command.trigger()
            }
        }
        Component { id: traySeparator; Native.MenuSeparator {} }
        Connections {
            target: root.appHost
            function onTrayMenuRequested(globalPosition, entries) {
                while (trayMenu.count) trayMenu.removeItem(trayMenu.itemAt(0))
                for (const command of entries) {
                    trayMenu.addItem(command ? trayEntry.createObject(trayAnchor.contentItem, {command})
                                             : traySeparator.createObject(trayAnchor.contentItem))
                }
                trayAnchor.x = globalPosition.x
                trayAnchor.y = globalPosition.y
                trayAnchor.show()
                Qt.callLater(() => trayMenu.popup(trayAnchor.contentItem.mapFromGlobal(globalPosition)))
            }
        }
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
        todo.openWindow(addEntry)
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
    function restoreFocus(opener, fromChatConnection = false) {
        if (opener && opener.visible && opener.enabled) {
            opener.forceActiveFocus(Qt.BacktabFocusReason)
            return
        }
        if (fromChatConnection && hostViews.selectedPage && !hostViews.selectedPage.connected) hostViews.selectedPage.focusConnectionButton()
        else root.titlebar.optionButton.forceActiveFocus(Qt.BacktabFocusReason)
    }
    function openSettings(section, opener, chatConnection = false) {
        if (!settings) {
            settingsLoader.setSource(Qt.resolvedUrl("WorkbenchSettings.qml"), {
                shell: root,
                selectedPage: Qt.binding(() => hostViews.selectedPage),
                composerSettings: Qt.binding(() => hostViews.selectedPage?.composer.settingsControl ?? null),
                portalGate: portal.autoPopup
            })
        }
        settings.openSection(section, opener || root.activeFocusItem, chatConnection)
    }
    Shortcut {
        // Qt maps the portable Ctrl modifier to Command on macOS.
        sequence: "Ctrl+,"
        context: Qt.WindowShortcut
        enabled: !root.settingsVisible && !desktopMenu.visible
        autoRepeat: false
        onActivated: root.openSettings("engine")
    }
    function openLocalSafetyCenter(owner) {
        const reason = appHost.openLocalSafetyCenter()
        if (!reason) return
        safetyUnavailable.transientParent = owner
        safetyUnavailable.reason = reason
        safetyUnavailable.open()
    }
    function confirmUrl(url, owner = root) {
        linkConfirm.review(String(url), owner)
    }
    function notify(text) { toast.showMessage(text) }
    function openDesktopRoute(route, opener) {
        root.restoreFocus(opener)
        switch (route) {
        case "settings": root.openSettings("engine", opener); break
        case "remote": case "extensions": root.openSettings(route, opener); break
        case "localSafety": root.openLocalSafetyCenter(root); break
        case "appearance": appearance.routeOpener = opener; appearance.open(); break
        case "chooseBackground": backgroundPicker.open(); break
        case "toggleBackground":
            if (!backdrop.configured) backgroundPicker.open()
            else { const reason = backdrop.setEnabled(!backdrop.enabled); if (reason) root.notify(reason) }
            break
        case "quit": root.quitDesktop(); break
        case "history": legacyHistory.routeOpener = opener; legacyHistory.open(); break
        case "about": aboutDialog.routeOpener = opener; aboutDialog.open(); break
        case "portal": root.activate("portal"); break
        case "todo": root.activate("todo"); break
        }
    }
    component TitleMenu: Native.Menu {
        id: popupMenu
        // Keep the native controls in the owning window's accessibility tree.
        popupType: Popup.Item
        focus: true
        // Intersect the visible GX frame (excluding its shadow) with the screen work area.
        readonly property rect area: root.workArea.width > 0 && root.workArea.height > 0
                                     ? root.workArea : Qt.rect(root.x, root.y, root.width, root.height)
        leftMargin: Math.max(root.frameMarginLeft, area.x - root.x)
        rightMargin: Math.max(root.frameMarginRight, root.x + root.width - area.x - area.width)
        topMargin: Math.max(root.frameMarginTop, area.y - root.y)
        bottomMargin: Math.max(root.frameMarginBottom, root.y + root.height - area.y - area.height)
        width: Math.max(1, Math.min(implicitWidth, root.width - leftMargin - rightMargin))
        height: Math.max(1, Math.min(implicitHeight, root.height - topMargin - bottomMargin))
        // The GX list remains flickable, but only Menu may choose the next action.
        Binding { target: popupMenu.contentItem; property: "keyNavigationEnabled"; value: false }
        onCurrentIndexChanged: {
            if (opened && currentIndex >= 0 && contentItem.contentHeight > contentItem.height)
                contentItem.positionViewAtIndex(currentIndex, ListView.Contain)
        }
    }
    TitleMenu {
        id: desktopMenu
        objectName: "desktopMenu"
        title: qsTr("桌面菜单")
        property Item opener: null
        property string pendingRoute: ""
        property bool keyboardOpen: false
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
        onAboutToShow: {
            opener = root.titlebar.optionButton
            root.windowAgent.setHitTestVisible(root.titlebar, true)
        }
        onOpened: {
            currentIndex = keyboardOpen ? 0 : -1
            if (keyboardOpen) itemAt(0).forceActiveFocus(Qt.TabFocusReason)
        }
        onClosed: {
            keyboardOpen = false
            root.windowAgent.setHitTestVisible(root.titlebar, false)
            if (pendingRoute) finishRoute()
            else root.restoreFocus(opener)
        }
        Native.MenuItem {
            objectName: "settingsMenuItem"; text: qsTranslate("ChatWorkspace", "设置"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("settings")
        }
        TitleMenu {
            objectName: "appearanceMenu"; title: qsTr("外观")
            ButtonGroup { id: schemeChoices }
            Native.MenuItem {
                text: qsTr("跟随系统"); checkable: true; ButtonGroup.group: schemeChoices
                checked: appearance.scheme === "system"
                onTriggered: appearance.choose("system")
            }
            Native.MenuItem {
                text: qsTr("浅色"); checkable: true; ButtonGroup.group: schemeChoices
                checked: appearance.scheme === "light"
                onTriggered: appearance.choose("light")
            }
            Native.MenuItem {
                text: qsTr("深色"); checkable: true; ButtonGroup.group: schemeChoices
                checked: appearance.scheme === "dark"
                onTriggered: appearance.choose("dark")
            }
            Native.MenuSeparator {}
            Native.MenuItem { text: qsTr("更换窗口背景…"); onTriggered: desktopMenu.activateRoute("chooseBackground") }
            Native.MenuItem { objectName: "chatAppearanceButton"; text: qsTr("更多外观设置…"); onTriggered: desktopMenu.activateRoute("appearance") }
        }
        Native.MenuItem {
            objectName: "restartCoreMenuItem"; text: qsTr("重启 DSH Core")
            enabled: root.canRestartSelectedCore
            Accessible.description: root.appChatHosts.currentTransport === root.appTransport
                                    ? root.appOwnedEngine.statusText : qsTr("外接宿主，不由桌面管理。")
            onTriggered: { if (root.canRestartSelectedCore) root.appOwnedEngine.restart() }
        }
        Native.MenuSeparator {}
        Native.MenuItem {
            objectName: "windowBackgroundMenuItem"
            text: qsTranslate("TitleBarMenu", "设置窗口背景")
            Accessible.name: text
            checkable: true
            readonly property bool applied: backdrop.enabled
            checked: applied
            onAppliedChanged: checked = applied
            onTriggered: { checked = applied; desktopMenu.activateRoute("toggleBackground") }
        }
        Native.MenuItem {
            objectName: "aboutButton"; text: qsTr("关于"); Accessible.name: text
            onTriggered: desktopMenu.activateRoute("about")
        }
        Native.MenuItem { objectName: "quitMenuItem"; text: qsTr("退出"); onTriggered: desktopMenu.activateRoute("quit") }
    }
    component HostPage: ChatWorkspace {
        id: hostPage
        required property int hostIndex
        required property var notices
        objectName: hostIndex === 0 ? "chatWorkspace" : "chatWorkspace-" + hostIndex
        enabled: hostIndex === root.appChatHosts.currentIndex
        workArea: root.workArea
        pictureActive: root.windowBackground.isSet
        reduceMotion: appearance.reduceMotion
        onSettingsRequested: opener => root.openSettings("engine", opener, true)
        onExternalLinkRequested: address => root.confirmUrl(address)
        onPortalRequested: root.activate("portal")
        onTodoRequested: root.activate("todo")
        KitPanel {
            host: hostPage.extensions; selectedSessionId: hostPage.engine.selectedSessionId
            transientParent: hostPage.hostIndex === 0 ? root.extensionPanelOwner : (root.settingsVisible ? settings : root)
        }
        Connections {
            target: hostPage.notices
            function onNavigationRequested(sessionId, eventId, epoch) {
                if (root.settingsVisible) settings.close()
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
                if (page === "sessions") { if (root.settingsVisible) settings.close(); root.appChatHosts.select(hostPage.hostIndex); root.activate("chat") }
                else root.openSettings(page === "plugins" ? "extensions" : "engine")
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
            StackLayout {
                id: hostViews
                readonly property var selectedPage: count > 0 ? itemAt(currentIndex) : null
                Layout.fillWidth: true; Layout.fillHeight: true
                currentIndex: root.appChatHosts.currentIndex
                HostPage {
                    id: desktopChat
                    hostIndex: 0; engine: root.appEngine
                    managementController: root.appChatHosts.desktopManagement
                    workspaceDirectoryOwner: root.appOwnedEngine
                    extensions: root.appExtensions; notices: root.appApprovalNotices
                }
                Repeater {
                    model: root.appChatHosts
                    delegate: HostPage {
                        required property int index
                        required property var chatEngine
                        required property var hostExtensions
                        required property var hostNotices
                        required property var hostManagement
                        managementController: hostManagement
                        hostIndex: index + 1; engine: chatEngine
                        extensions: hostExtensions; notices: hostNotices
                    }
                }
            }
        }
        Native.Pane {
            background: null
            // Reserve space beside the conversation, never over its text or composer.
            visible: !!root.appExtensions.mascotSource && root.frameRect.width >= 740 && root.frameRect.height >= 400
            Layout.fillHeight: true
            Layout.preferredWidth: Math.min(304, Math.max(Math.floor(root.frameRect.width / 4),
                                                          mascotHost.implicitWidth + leftPadding + rightPadding))
            contentItem: MascotHost {
                id: mascotHost
                host: root.appExtensions
                onFocusReturnRequested: root.restoreFocus(null)
            }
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
    // The settings page tree is not part of the first chat frame. Load it once on demand.
    Loader { id: settingsLoader }
    Connections {
        target: settingsLoader.item
        function onVisibleChanged() {
            if (root.settingsVisible && !root.appExtensions.panelVisible) root.extensionPanelOwner = settings
            else if (!root.settingsVisible && root.extensionPanelOwner === settings) root.extensionPanelOwner = root
        }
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
        id: legacyHistory; objectName: "legacyHistoryDialog"; archive: root.appHistory; ownerWindow: root.settingsVisible ? settings : root
        property Item routeOpener: null
        onClosed: { root.restoreFocus(routeOpener); routeOpener = null }
    }
    PreferenceMigrationDialog {
        migration: root.appPreferenceMigration
        transientParent: settings || root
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
        onActiveChanged: if (active && !root.appExtensions.panelVisible) root.extensionPanelOwner = portal
        onVisibleChanged: if (!visible && root.extensionPanelOwner === portal) root.extensionPanelOwner = root
    }
    Component {
        id: todoComponent
        TodoWindow {
            palette: root.palette
            store: root.appDesk; service: root.appSharedTodos; transientParent: null
            onConnectionRequested: { root.appChatHosts.select(0); root.activate("chat"); root.openSettings("engine") }
            windowLifetime: root.appWindowLifetime
        }
    }
    ExternalLinkDialog {
        id: linkConfirm
        transientParent: root
        availableArea: root.workArea
        onOpenRequested: address => {
            if (!root.appPlatform.openExternal(address)) root.notify(qsTr("无法打开此地址；只允许 HTTP 或 HTTPS"))
        }
    }
    WorkbenchNotice { id: toast }
    Binding {
        target: root.appExtensions
        property: "darkTheme"
        // Follow the native desktop, including GXDE GtkTheme when the portal has no preference.
        value: appearance.scheme === "system" ? root.appPlatform.dark : appearance.effectiveDark
    }
    function quitDesktop() {
        const prefs = root.appKeepalivePreferences
        if (!prefs.enabled || prefs.setEnabled(false)) root.appWindowLifetime.quit()
        else { root.activate("chat"); root.notify(prefs.error) }
    }
    Connections {
        target: root.appHost
        function onActivated(intent) { root.activate(intent) }
        function onQuitRequested() { root.quitDesktop() }
    }
    Connections { target: root.appPlatform; function onPortalDismissed() { portal.hidePanel() } }
}
