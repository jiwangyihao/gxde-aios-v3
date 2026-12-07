import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "ChatColors.js" as Colors

GX.Page {
    id: root
    required property var engine
    required property var extensions
    signal settingsRequested()
    signal desktopMenuRequested(var anchor)
    signal portalRequested()
    signal todoRequested()
    readonly property var session: engine.selectedSession
    readonly property string draftScope: engine.draftScope
    readonly property bool connected: engine.connected
    property var draftStates: Object.create(null)
    property var currentDraft: scratchDraft
    property bool initialized: false
    property bool navigationVisible: width >= 820
    property bool materialActive: false
    property string dismissedConnectionError: ""
    readonly property string connectionError: engine.error !== dismissedConnectionError ? engine.error : ""
    property alias composer: composer
    readonly property string pickerWorkspacePath: {
        const id = session && session.workspaceId ? session.workspaceId : engine.selectedWorkspaceId
        if (id) {
            for (const workspace of engine.workspaces)
                if (workspace.workspaceId === id) return workspace.path || ""
        }
        return ""
    }
    readonly property string welcomeDirectory: {
        if (!pickerWorkspacePath) return ""
        const parts = pickerWorkspacePath.split(/[\\/]+/).filter(part => part.length > 0)
        return parts.length ? parts[parts.length - 1] : pickerWorkspacePath
    }
    property bool reduceMotion: false
    property real pageProgress: 1
    NumberAnimation {
        id: pageEnter
        target: root; property: "pageProgress"
        from: 0; to: 1; duration: 220; easing.type: Easing.OutCubic
    }
    onReduceMotionChanged: {
        if (initialized && reduceMotion) { pageEnter.stop(); pageProgress = 1 }
    }
    property bool preserveScratch: false
    property int selectionRevision: 0
    property var pendingDrops: []
    property string dropMessage: ""
    property string notificationMessage: ""
    property Item accountingOpener: null
    property Item versionHistoryOpener: null

    function expireNotifiedApproval(focusNotice) {
        if (transcriptLoader.item)
            transcriptLoader.item.clearNotifiedApproval()
        notificationMessage = qsTr("这条通知已过期。审批可能已处理，或连接已更新；请在会话中查看当前待确认事项。")
        if (focusNotice)
            notificationNotice.forceActiveFocus(Qt.OtherFocusReason)
        return false
    }
    function openNotifiedApproval(sessionId, eventId, epoch) {
        if (!initialized || !engine.connected || epoch !== engine.connectionEpoch)
            return expireNotifiedApproval(true)
        const target = engine.sessionForId(sessionId)
        if (!target || !target.hasPendingApproval(eventId, epoch))
            return expireNotifiedApproval(true)
        // Notification navigation must not transfer the unsent scratch draft.
        preserveScratch = true
        try {
            engine.selectSession(sessionId)
            if (engine.selectedSession !== target)
                return expireNotifiedApproval(true)
            activateSession()
            engine.selectedWorkspaceId = target.workspaceId
        } finally {
            preserveScratch = false
        }
        const view = transcriptLoader.item
        if (!view || view.session !== target || !view.openNotifiedApproval(eventId, epoch))
            return expireNotifiedApproval(true)
        notificationMessage = ""
        return true
    }

    // W1 F049 (f0f70d1ac79a): drafts outlive their session QObjects, not their authority.
    function draftFor(target) {
        const key = JSON.stringify([draftScope, target.sessionId])
        let draft = draftStates[key]
        if (!draft) {
            draft = draftFactory.createObject(root, {session: connected ? target : null, replySession: target})
            draftStates[key] = draft
        }
        return draft
    }

    function detachDrafts() {
        for (const key of Object.keys(draftStates))
            draftStates[key].session = null
    }
    function discardDraft(key) {
        const draft = draftStates[key]
        if (!draft) return
        if (currentDraft === draft) currentDraft = scratchDraft
        delete draftStates[key]
        draft.destroy()
    }
    function reconcileDrafts(epoch) {
        if (!engine.connected || epoch !== engine.connectionEpoch || !draftScope) return
        for (const key of Object.keys(draftStates)) {
            const identity = JSON.parse(key)
            if (identity[0] !== draftScope) continue
            if (!engine.hasVerifiedSession(identity[1])) {
                discardDraft(key)
            } else {
                // Only the unique authenticated inventory can reattach a
                // detached draft; an early notification or added row cannot.
                const target = engine.sessionForId(identity[1])
                if (draftStates[key].session !== target)
                    draftStates[key].session = target
            }
        }
        // Inventory reconciliation is not a gesture to transfer scratch.
        if (session) currentDraft = draftFor(session)
    }

    function activateSession() {
        if (!initialized)
            return
        if (!session) {
            // A host reset also removed the owning row. Ordinary deselection
            // during a socket outage must still open scratch.
            if (engine.connected || currentDraft === scratchDraft
                || (currentDraft.replySession
                    && engine.sessionForId(currentDraft.replySession.sessionId) === currentDraft.replySession))
                currentDraft = scratchDraft
            return
        }
        const draft = draftFor(session)
        if (draft.session === session && !preserveScratch
            && (scratchDraft.text.length > 0 || scratchDraft.attachments.length > 0)) {
            draft.append(scratchDraft.text, scratchDraft.attachments)
            scratchDraft.text = ""
            scratchDraft.attachments = []
        }
        currentDraft = draft
    }
    function compose(text, attachments) {
        composer.insert(text || "", attachments || [])
    }
    function composeFor(target, text, items) {
        if (!target || !engine.connected) return false
        preserveScratch = true
        try {
            engine.selectSession(target.sessionId)
            if (engine.selectedSession !== target) return false
            activateSession()
            if (currentDraft.session !== target) return false
            // Append to that session's draft, not the old editor's selection/cursor.
            currentDraft.append(text, items)
            composer.editor.forceActiveFocus()
            return true
        } finally {
            preserveScratch = false
        }
    }
    function receiveDrop(target, items) {
        if (!initialized || !engine.connected || !items.length) return false
        if (target && engine.sessionForId(target.sessionId) !== target) return false
        if (!target && !navigation.blankDropAllowed) return false
        let text = ""
        let attachments = []
        for (const item of items) {
            if (typeof item.text === "string" && (!item.mime || item.mime === "text/plain"))
                text += item.text
            else
                attachments.push(item)
        }
        if (target) {
            const accepted = composeFor(target, text, attachments)
            if (accepted) dropMessage = ""
            return accepted
        }
        const requestId = engine.createSession("", "", false)
        if (!requestId) return false
        // The source has transferred only a local copy. This request owns its
        // payload until this exact response is placed or explicitly recovered.
        pendingDrops = pendingDrops.concat([{requestId: requestId, epoch: engine.connectionEpoch,
                                            selectionRevision: selectionRevision, text: text,
                                            attachments: attachments, error: ""}])
        dropMessage = ""
        return true
    }
    function failDrop(requestId, message) {
        pendingDrops = pendingDrops.map(entry => entry.requestId === requestId
                                      ? Object.assign({}, entry, {error: message}) : entry)
    }
    function completeDrop(requestId, target) {
        const entry = pendingDrops.find(value => value.requestId === requestId)
        if (!entry || entry.error) return
        if (!engine.connected || entry.epoch !== engine.connectionEpoch || !target
            || engine.sessionForId(target.sessionId) !== target) {
            failDrop(requestId, qsTr("连接或目标会话已变化，图文已保留。请选择会话后恢复草稿。"))
            return
        }
        const selectTarget = entry.selectionRevision === selectionRevision && navigation.blankDropAllowed
        if (selectTarget) {
            if (!composeFor(target, entry.text, entry.attachments)) {
                failDrop(requestId, qsTr("新会话已不可用，图文已保留。请选择其他会话后恢复草稿。"))
                return
            }
        } else {
            const draft = draftFor(target)
            if (draft.session !== target) {
                failDrop(requestId, qsTr("新会话已不可用，图文已保留。请选择其他会话后恢复草稿。"))
                return
            }
            draft.append(entry.text, entry.attachments)
            dropMessage = qsTr("图文已存入“%1”的草稿。当前会话未改变，请打开新会话检查后发送。").arg(target.title || target.sessionId)
        }
        pendingDrops = pendingDrops.filter(value => value.requestId !== requestId)
    }
    function restoreDrop(requestId) {
        const entry = pendingDrops.find(value => value.requestId === requestId)
        if (!entry || !entry.error || !session || engine.sessionForId(session.sessionId) !== session)
            return false
        if (!composeFor(session, entry.text, entry.attachments)) return false
        pendingDrops = pendingDrops.filter(value => value.requestId !== requestId)
        dropMessage = ""
        return true
    }
    function focusDesktopMenu() { desktopMenuButton.forceActiveFocus(Qt.BacktabFocusReason) }
    function restoreActionFocus(opener) {
        const owner = root.Window.window
        if (!owner || !owner.visible) return
        owner.requestActivate()
        if (opener && opener.visible && opener.enabled && opener.Window.window === owner)
            opener.forceActiveFocus(Qt.BacktabFocusReason)
        else if (navigation.visible) navigation.focusSearch()
        else focusDesktopMenu()
    }
    function openAction(action, values, opener) {
        actionDialog.opener = opener || root.Window.window.activeFocusItem
        actionDialog.completedDestructive = false
        actionDialog.action = action
        actionDialog.values = values || ({})
        primaryField.text = actionDialog.values.title || ""
        pathField.text = actionDialog.values.cwd || ""
        editField.text = actionDialog.values.text || ""
        actionDialog.open()
    }
    function performAction() {
        if (!actionDialog.canConfirm)
            return
        actionDialog.completedDestructive = actionDialog.destructive
        const value = actionDialog.values
        switch (actionDialog.action) {
        case "newSession": engine.createSession(value.workspaceId || "", pathField.text.trim()); break
        case "renameSession": engine.renameSession(value.sessionId, primaryField.text.trim()); break
        case "deleteSessions":
            if (!engine.deleteSessions(value.sessionIds, value.epoch)) return
            break
        case "newWorkspace": engine.createWorkspace(pathField.text.trim(), primaryField.text.trim()); break
        case "renameWorkspace": engine.renameWorkspace(value.workspaceId, primaryField.text.trim()); break
        case "deleteWorkspace": engine.deleteWorkspace(value.workspaceId); break
        case "editMessage": value.session.editMessage(value.messageId, editField.text); break
        case "retryMessage": value.session.retryMessage(value.messageId); break
        case "editQueued": value.session.editQueued(value.itemId, editField.text); break
        }
        actionDialog.accept()
    }

    onConnectedChanged: {
        if (initialized && !connected) detachDrafts()
    }
    onDraftScopeChanged: {
        if (initialized && draftScope && !session)
            currentDraft = scratchDraft
    }
    onSessionChanged: {
        ++selectionRevision
        activateSession()
        if (!initialized) return
        if (session && visible && !reduceMotion) pageEnter.restart()
        else { pageEnter.stop(); pageProgress = 1 }
    }
    Component.onCompleted: {
        initialized = true
        activateSession()
    }
    ChatDraft { id: scratchDraft }
    Component { id: draftFactory; ChatDraft {} }
    Connections {
        target: root.engine
        function onOperationFailed(sessionId, message) {
            if (!sessionId) root.dismissedConnectionError = ""
        }
        function onSessionCreated(requestId, session) { root.completeDrop(requestId, session) }
        function onSessionCreateFailed(requestId, message) { root.failDrop(requestId, message) }
        function onModelAboutToBeReset() { root.detachDrafts() }
        function onSessionInventoryReady(epoch) { root.reconcileDrafts(epoch) }
        function onSessionRemoved(sessionId) {
            if (actionDialog.visible && actionDialog.action === "deleteSessions" && actionDialog.values.sessionIds.includes(sessionId))
                actionDialog.reject()
            root.discardDraft(JSON.stringify([root.draftScope, sessionId]))
        }
    }

    Rectangle { anchors.fill: parent; color: GX.GxdePalette.settingsNav }
    RowLayout {
        anchors.fill: parent
        spacing: 0
        ChatNavigation {
            id: navigation
            objectName: "chatNavigation"
            Layout.preferredWidth: Math.min(280, root.width * 0.4)
            Layout.minimumWidth: 230
            Layout.fillHeight: true
            visible: root.navigationVisible
            engine: root.engine
            extensions: root.extensions
            materialActive: root.materialActive
            dropReceiver: (target, items) => root.receiveDrop(target, items)
            onDropRejected: reason => root.dropMessage = reason
            onNewSessionRequested: root.openAction("newSession", {workspaceId: root.engine.selectedWorkspaceId}, navigation.actionOpener)
            onRenameRequested: (sessionId, title) => root.openAction("renameSession", {sessionId: sessionId, title: title}, navigation.actionOpener)
            onDeleteRequested: sessionIds => {
                if (root.engine.deletionSupported && !root.engine.deletionPending && sessionIds.length)
                    root.openAction("deleteSessions", {sessionIds: Array.from(sessionIds), epoch: root.engine.connectionEpoch}, navigation.actionOpener)
            }
            onWorkspaceRequested: (action, workspaceId, title) => {
                root.openAction(action === "create" ? "newWorkspace" : action === "rename" ? "renameWorkspace" : "deleteWorkspace",
                                {workspaceId: workspaceId, title: title}, navigation.actionOpener)
            }
            onPortalRequested: root.portalRequested()
            onTodoRequested: root.todoRequested()
        }
        GX.Pane {
            id: pageArea
            objectName: "chatWorkSurface"
            background: Rectangle {
                radius: 28
                color: GX.GxdePalette.window
                border.color: GX.GxdePalette.frameBorder
            }
            padding: root.width < 600 ? Metrics.spaceXL : 24
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: root.width < 600 ? Metrics.spaceM : Metrics.spaceXL
            ColumnLayout {
                id: workspaceHeader
                anchors { left: parent.left; right: parent.right; top: parent.top }
                spacing: Metrics.spaceL
                RowLayout {
                    Layout.fillWidth: true
                    ActionIconButton {
                        objectName: "toggleChatNavigation"
                        glyph: "sidebar"
                        text: root.navigationVisible ? qsTr("收起会话") : qsTr("会话列表")
                        Accessible.description: qsTr("展开或收起会话侧栏；传送门和待办也可从桌面菜单打开。")
                        onClicked: root.navigationVisible = !root.navigationVisible
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        opacity: root.pageProgress
                        transform: Translate { y: 8 * (1 - root.pageProgress) }
                        GX.Label {
                            Layout.fillWidth: true
                            text: root.session ? root.session.title || qsTr("未命名会话") : root.welcomeDirectory ? qsTr("代码工作区") : qsTr("聊天")
                            Accessible.name: root.session ? qsTr("当前会话：%1").arg(root.session.title || root.session.sessionId) : text
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.pixelSize: Metrics.titleSize
                            font.bold: true
                        }
                        GX.Label {
                            Layout.fillWidth: true
                            visible: !!root.session && root.session.cwd.length > 0
                            text: root.session ? root.session.cwd : ""
                            textFormat: Text.PlainText
                            elide: Text.ElideMiddle
                            color: GX.GxdePalette.textDisabled
                            Accessible.name: qsTr("主机工作目录")
                        }
                    }
                    GX.Button {
                        objectName: "connectionButton"
                        text: root.engine.connected ? qsTranslate("Main", "DSH 已连接") : qsTranslate("Main", "连接 DSH")
                        Accessible.name: text
                        Accessible.description: qsTr("打开引擎连接设置；可连接启动链接或管理桌面启动的本机引擎。")
                        highlighted: !root.engine.connected
                        onClicked: root.settingsRequested()
                    }
                    GX.Button {
                        objectName: "newSessionWorkspaceButton"
                        visible: !root.navigationVisible
                        text: qsTr("新建会话")
                        enabled: root.engine.connected
                        onClicked: root.openAction("newSession", {workspaceId: root.engine.selectedWorkspaceId})
                    }
                    GX.ToolButton {
                        id: desktopMenuButton
                        objectName: "desktopMenuButton"
                        text: qsTr("桌面菜单")
                        Accessible.name: text
                        Accessible.description: qsTr("设置、远控、扩展、旧版聊天归档、传送门、待办、外观和关于。按空格或向下键打开。")
                        onClicked: root.desktopMenuRequested(desktopMenuButton)
                        Keys.onDownPressed: root.desktopMenuRequested(desktopMenuButton)
                    }
                }
                ExtensionSlot {
                    Layout.fillWidth: true
                    host: root.extensions
                    slotName: "topbar"
                    sessionId: root.engine.selectedSessionId
                }
                ChatSessionInfo {
                    Layout.fillWidth: true
                    visible: !!root.session
                    session: root.session
                    account: root.engine.account
                    onAccountingRequested: {
                        root.accountingOpener = root.Window.window.activeFocusItem
                        accounting.open()
                    }
                }
                SurfaceCard {
                    Layout.fillWidth: true
                    visible: !root.engine.connected || root.connectionError.length > 0
                    padding: Metrics.spaceL
                    RowLayout {
                        anchors.fill: parent
                        GX.Label {
                            Layout.fillWidth: true
                            text: root.connectionError || qsTr("尚未连接主机。草稿和附件已保留，连接后请手动发送。")
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        ActionIconButton {
                            objectName: "refreshChatConnection"
                            glyph: "refresh"
                            text: qsTr("刷新连接")
                            onClicked: root.engine.refresh()
                        }
                        ActionIconButton {
                            objectName: "dismissConnectionError"
                            visible: root.connectionError.length > 0
                            glyph: "close"
                            text: qsTr("关闭错误提示")
                            onClicked: root.dismissedConnectionError = root.engine.error
                        }
                    }
                }
                SurfaceCard {
                    objectName: "approvalNotificationNotice"
                    Layout.fillWidth: true
                    visible: root.notificationMessage.length > 0
                    implicitHeight: notificationContent.implicitHeight + topPadding + bottomPadding
                    padding: Metrics.spaceL
                    RowLayout {
                        id: notificationContent
                        anchors.fill: parent
                        GX.Label {
                            id: notificationNotice
                            objectName: "approvalNotificationMessage"
                            Layout.fillWidth: true
                            text: root.notificationMessage
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            Accessible.name: text
                            Keys.onPressed: event => {
                                if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)
                                    event.accepted = true
                            }
                        }
                        ActionIconButton {
                            glyph: "close"
                            text: qsTr("关闭通知提示")
                            onClicked: root.notificationMessage = ""
                        }
                    }
                }
                SurfaceCard {
                    Layout.fillWidth: true
                    visible: root.dropMessage.length > 0 || root.pendingDrops.length > 0
                    implicitHeight: dropContent.implicitHeight + topPadding + bottomPadding
                    padding: Metrics.spaceL
                    ColumnLayout {
                        id: dropContent
                        anchors.fill: parent
                        GX.Label {
                            Layout.fillWidth: true
                            visible: root.dropMessage.length > 0
                            text: root.dropMessage
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            Accessible.name: text
                        }
                        Repeater {
                            model: root.pendingDrops
                            delegate: ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                GX.Label {
                                    Layout.fillWidth: true
                                    text: modelData.error
                                          ? modelData.error + qsTr("\n请先选择目标会话，再恢复图文。恢复后仍需手动发送。")
                                          : qsTr("正在创建会话，图文暂存在本机。创建完成后请检查草稿并发送。")
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    Accessible.name: text
                                }
                                GX.Button {
                                    objectName: "recoverDrop_" + modelData.requestId
                                    visible: modelData.error.length > 0
                                    enabled: !!root.session && root.engine.connected
                                    text: qsTr("恢复到当前会话草稿")
                                    onClicked: root.restoreDrop(modelData.requestId)
                                }
                            }
                        }
                    }
                }
            }
            Flickable {
                id: bodyViewport
                objectName: "chatBodyViewport"
                anchors {
                    left: parent.left; right: parent.right
                    top: workspaceHeader.bottom; topMargin: Metrics.spaceL
                    bottom: parent.bottom
                }
                readonly property bool conversation: !!root.session
                contentWidth: width - (bodyScroll.visible ? bodyScroll.width + Metrics.spaceXS : 0)
                contentHeight: Math.max(height, composerSeat.height
                                        + (conversation ? conversationContent.implicitHeight + Metrics.spaceL
                                                        : welcomeStack.height + Metrics.spaceXL))
                flickableDirection: Flickable.VerticalFlick
                interactive: contentHeight > height
                boundsBehavior: Flickable.StopAtBounds
                clip: true

                function ensureFocusedControlVisible() {
                    const maximumY = Math.max(0, contentHeight - height)
                    contentY = Math.max(0, Math.min(contentY, maximumY))
                    if (!maximumY) return
                    const target = root.Window.window ? root.Window.window.activeFocusItem : null
                    if (!target) return
                    let ancestor = target
                    while (ancestor && ancestor !== contentItem) ancestor = ancestor.parent
                    if (ancestor !== contentItem) return
                    const top = target.mapToItem(contentItem, 0, 0).y
                    const bottom = top + Math.min(target.height, height)
                    if (top < contentY) contentY = Math.max(0, top)
                    else if (bottom > contentY + height) contentY = Math.min(maximumY, bottom - height)
                }
                onConversationChanged: {
                    cancelFlick()
                    contentY = 0
                    Qt.callLater(ensureFocusedControlVisible)
                }
                onContentHeightChanged: Qt.callLater(ensureFocusedControlVisible)
                onHeightChanged: Qt.callLater(ensureFocusedControlVisible)
                Connections {
                    target: root.Window.window
                    function onActiveFocusItemChanged() { bodyViewport.ensureFocusedControlVisible() }
                }
                ScrollBar.vertical: GX.ScrollBar {
                    id: bodyScroll
                    policy: bodyViewport.contentHeight > bodyViewport.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                    Accessible.name: qsTr("聊天内容滚动条")
                }
                ColumnLayout {
                    id: conversationContent
                    anchors {
                        left: parent.left; right: parent.right; top: parent.top
                        bottom: composerSeat.top; bottomMargin: Metrics.spaceL
                    }
                    visible: bodyViewport.conversation
                    spacing: Metrics.spaceL
                    Loader {
                        id: transcriptLoader
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 120
                        active: !!root.session
                        visible: active
                        opacity: root.pageProgress
                        transform: Translate { y: 8 * (1 - root.pageProgress) }
                        sourceComponent: ChatTranscript {
                            session: root.session
                            draft: root.currentDraft
                            extensions: root.extensions
                            onNotifiedApprovalExpired: root.expireNotifiedApproval(false)
                            onEditRequested: (messageId, text) => root.openAction("editMessage", {session: root.session,
                                messageId: messageId, text, epoch: root.engine.connectionEpoch})
                            onVersionsRequested: messageId => {
                                root.versionHistoryOpener = root.Window.window.activeFocusItem
                                versions.openFor(root.session.sessionId, messageId)
                            }
                            onRetryRequested: messageId => root.openAction("retryMessage", {session: root.session, messageId: messageId})
                            onForkRequested: seq => root.engine.forkSession(root.session.sessionId, seq)
                            onLinkRequested: url => {
                                linkField.text = url
                                linkDialog.opener = root.Window.window.activeFocusItem
                                linkDialog.open()
                            }
                        }
                    }
                    ChatQueue {
                        Layout.fillWidth: true
                        visible: !!root.session && root.session.queuedMessages.length > 0
                        session: root.session
                        onEditRequested: (itemId, text) => root.openAction("editQueued", {session: root.session,
                            epoch: root.engine.connectionEpoch, itemId: itemId, text: text})
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        visible: !!root.session && root.session.error.length > 0
                        text: root.session ? root.session.error : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Colors.errorInk(GX.GxdePalette)
                    }
                }
                ColumnLayout {
                    id: welcomeStack
                    objectName: "chatWelcomeHero"
                    visible: !bodyViewport.conversation
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: (bodyViewport.contentHeight - height - Metrics.spaceXL - composerSeat.height) / 2
                    width: Math.min(bodyViewport.contentWidth, 640)
                    height: implicitHeight
                    spacing: root.height < 600 ? Metrics.spaceS : Metrics.spaceL
                    Image {
                        visible: !root.welcomeDirectory
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: root.height < 600 ? 36 : 56
                        Layout.preferredHeight: Layout.preferredWidth
                        sourceSize.width: 64; sourceSize.height: 64
                        fillMode: Image.PreserveAspectFit
                        source: "qrc:/app/icon.svg"
                        Accessible.role: Accessible.Graphic
                        Accessible.name: qsTr("GXDE AIOS 标识")
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        text: root.welcomeDirectory ? qsTr("代码 · %1").arg(root.welcomeDirectory) : qsTr("有什么可以帮你？")
                        textFormat: Text.PlainText
                        Accessible.role: Accessible.Heading
                        font.pixelSize: root.height < 600 ? 24 : 30
                        font.bold: true
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        text: root.welcomeDirectory ? qsTr("在此目录创建会话，或先写草稿。") : qsTr("先写草稿，或选择已有会话继续。")
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        color: GX.GxdePalette.dialogMessage
                    }
                    GX.Button {
                        objectName: "welcomeChatAction"
                        Layout.alignment: Qt.AlignHCenter
                        highlighted: true
                        text: root.engine.connected ? qsTr("新建会话") : qsTr("连接主机")
                        onClicked: {
                            if (root.engine.connected)
                                root.openAction("newSession", {workspaceId: root.engine.selectedWorkspaceId})
                            else
                                root.settingsRequested()
                        }
                    }
                }
                Item {
                    id: composerSeat
                    // Keep one editor and its selection while changing the surrounding layout.
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: Math.min(bodyViewport.contentWidth, root.session ? 960 : 640)
                    height: composer.implicitHeight
                    property real dockProgress: bodyViewport.conversation ? 1 : 0
                    Behavior on dockProgress {
                        enabled: root.initialized && !root.reduceMotion
                        NumberAnimation { duration: 280; easing.type: Easing.OutCubic }
                    }
                    readonly property real welcomeY: welcomeStack.y + welcomeStack.height + Metrics.spaceXL
                    y: welcomeY + (bodyViewport.contentHeight - height - welcomeY) * dockProgress
                    ChatComposer {
                        id: composer
                        width: parent.width; height: implicitHeight
                        workspacePath: root.pickerWorkspacePath
                        session: root.session
                        draft: root.currentDraft
                        connected: root.engine.connected
                                   && (root.currentDraft === scratchDraft || root.currentDraft.session === root.session)
                        extensions: root.extensions
                        onCreateRequested: root.openAction("newSession", {workspaceId: root.engine.selectedWorkspaceId})
                    }
                }
            }
        }
    }

    ChatAccountingDialog {
        id: accounting
        transientParent: root.Window.window
        engine: root.engine
        extensions: root.extensions
        session: root.session
        onClosed: {
            root.restoreActionFocus(root.accountingOpener)
            root.accountingOpener = null
        }
    }
    MessageVersionsDialog {
        id: versions
        transientParent: root.Window.window
        engine: root.engine
        onClosed: {
            root.restoreActionFocus(root.versionHistoryOpener)
            root.versionHistoryOpener = null
        }
    }
    WorkbenchDialog {
        id: actionDialog
        objectName: "chatActionDialog"
        property Item opener: null
        property bool completedDestructive: false
        property string action: ""
        property var values: ({})
        readonly property bool editingText: action === "editMessage" || action === "editQueued"
        readonly property bool needsName: action === "renameSession" || action === "renameWorkspace" || action === "newWorkspace"
        readonly property bool needsPath: action === "newSession" || action === "newWorkspace"
        readonly property bool destructive: action === "deleteSessions" || action === "deleteWorkspace"
        readonly property bool canConfirm: root.engine.connected
                                          && (action !== "deleteSessions" || (root.engine.deletionSupported && !root.engine.deletionPending
                                              && values.epoch === root.engine.connectionEpoch))
                                          && (!editingText || (values.session === root.session && values.epoch === root.engine.connectionEpoch))
                                          && (action !== "editQueued" || (values.session && values.session.queuedMessages.some(item => item.itemId === values.itemId)))
                                          && (!needsName || action === "newWorkspace" || primaryField.text.trim().length > 0)
                                          && (action !== "newWorkspace" || pathField.text.trim().length > 0)
                                          && (!editingText || (values.session && values.session.ready && editField.text.trim().length > 0))
                                          && (action !== "retryMessage" || (values.session && values.session.ready))
        transientParent: root.Window.window
        frameWidth: Math.min(580, root.width - 24)
        frameHeight: Math.min(root.height - 32, actionContent.implicitHeight + 96)
        standardButtons: DialogButtonBox.NoButton
        // The editor's layout can grow after GXAbstractDialog.open() has centered the window.
        function fitPosition() {
            if (!visible || !transientParent) return
            const area = transientParent.workArea || Qt.rect(transientParent.x, transientParent.y,
                                                            transientParent.width, transientParent.height)
            if (area.width <= 0 || area.height <= 0) return
            x = Math.max(area.x, Math.min(x, area.x + area.width - width))
            y = Math.max(area.y, Math.min(y, area.y + area.height - height))
        }
        onWidthChanged: if (visible) Qt.callLater(fitPosition)
        onHeightChanged: if (visible) Qt.callLater(fitPosition)
        onOpened: {
            Qt.callLater(fitPosition)
            if (needsName) primaryField.forceActiveFocus(Qt.PopupFocusReason)
            else if (needsPath) pathField.forceActiveFocus(Qt.PopupFocusReason)
            else if (editingText) editField.forceActiveFocus(Qt.PopupFocusReason)
            else actionCancel.forceActiveFocus(Qt.PopupFocusReason)
        }
        onClosed: {
            root.restoreActionFocus(completedDestructive ? null : opener)
            opener = null
        }
        title: action === "newSession" ? (values.workspaceId ? qsTr("新建 Code 会话") : qsTr("新建 Chat 会话"))
               : action === "renameSession" ? qsTr("重命名会话")
               : action === "deleteSessions" ? qsTr("删除会话")
               : action === "newWorkspace" ? qsTr("新建工作区")
               : action === "renameWorkspace" ? qsTr("重命名工作区")
               : action === "deleteWorkspace" ? qsTr("删除工作区")
               : action === "editMessage" ? qsTr("编辑消息并创建分支")
               : action === "retryMessage" ? qsTr("重新生成并创建分支") : qsTr("编辑排队消息")
        ColumnLayout {
            id: actionContent
            anchors.fill: parent
            spacing: Metrics.spaceL
            GX.Label {
                Layout.fillWidth: true
                visible: actionDialog.destructive || actionDialog.action === "retryMessage" || actionDialog.action === "editMessage"
                text: actionDialog.action === "deleteSessions" ? qsTr("将删除 %1 个会话及其消息和草稿。请先保存需要的内容；删除后无法撤销。").arg((actionDialog.values.sessionIds || []).length)
                      : actionDialog.action === "deleteWorkspace" ? qsTr("确定删除工作区“%1”？删除后无法撤销。").arg(actionDialog.values.title || "")
                      : qsTr("将在这条消息之前创建分支，再提交新请求。原会话历史会保留。")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            GX.TextField {
                id: primaryField; objectName: "chatActionName"
                Layout.fillWidth: true
                visible: actionDialog.needsName
                placeholderText: actionDialog.action === "newWorkspace" ? qsTr("工作区名称（可留空）") : qsTr("名称")
                Accessible.name: placeholderText
                selectByMouse: true
                maximumLength: 512
            }
            GX.Label {
                Layout.fillWidth: true
                visible: actionDialog.needsPath
                text: qsTr("请输入运行 DSH 的主机上的目录；远程连接时，这不是本机目录。")
                wrapMode: Text.Wrap
                color: GX.GxdePalette.textDisabled
            }
            GX.TextField {
                id: pathField; objectName: "chatActionPath"
                Layout.fillWidth: true
                visible: actionDialog.needsPath
                placeholderText: actionDialog.action === "newSession" ? qsTr("主机工作目录（可留空）") : qsTr("主机工作区路径")
                Accessible.name: placeholderText
                selectByMouse: true
            }
            Flickable {
                id: messageViewport
                Layout.fillWidth: true
                Layout.preferredHeight: 220
                visible: actionDialog.editingText
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                flickableDirection: Flickable.VerticalFlick
                TextArea.flickable: GX.TextArea {
                    id: editField; objectName: "chatActionMessage"
                    textFormat: TextEdit.PlainText
                    wrapMode: TextEdit.Wrap
                    selectByMouse: true
                    rightPadding: leftPadding + (messageScroll.visible ? messageScroll.width : 0)
                    Accessible.name: qsTr("编辑消息内容")
                    KeyNavigation.priority: actionDialog.action === "editQueued" ? KeyNavigation.BeforeItem : KeyNavigation.AfterItem
                    KeyNavigation.tab: actionDialog.action === "editQueued" ? actionCancel : null
                }
                ScrollBar.vertical: GX.ScrollBar {
                    id: messageScroll
                    policy: messageViewport.contentHeight > messageViewport.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                }
            }
            Item { Layout.fillHeight: true }
            RowLayout {
                Layout.fillWidth: true
                spacing: Metrics.spaceM
                Item { Layout.fillWidth: true }
                GX.Button {
                    id: actionCancel; objectName: "cancelChatAction"
                    text: qsTr("取消")
                    onClicked: actionDialog.reject()
                }
                GX.Button {
                    objectName: "confirmChatAction"
                    text: actionDialog.destructive ? qsTr("确认删除") : qsTr("确认")
                    enabled: actionDialog.canConfirm
                    highlighted: !actionDialog.destructive
                    onClicked: root.performAction()
                }
            }
        }
    }
    WorkbenchDialog {
        id: linkDialog
        objectName: "chatLinkDialog"
        property Item opener: null
        transientParent: root.Window.window
        frameWidth: Math.min(580, root.width - 24)
        frameHeight: linkContent.implicitHeight + 120
        title: qsTr("外部链接")
        standardButtons: DialogButtonBox.Close
        onOpened: linkField.forceActiveFocus(Qt.PopupFocusReason)
        onClosed: {
            root.restoreActionFocus(opener)
            opener = null
        }
        ColumnLayout {
            id: linkContent
            anchors.fill: parent
            spacing: Metrics.spaceL
            GX.Label {
                Layout.fillWidth: true
                text: qsTr("此链接来自模型，尚未打开。请核对地址后，再复制到浏览器访问。")
                wrapMode: Text.Wrap
            }
            GX.TextField {
                id: linkField; objectName: "chatExternalLink"
                Accessible.name: qsTr("外部链接地址")
                Layout.fillWidth: true
                readOnly: true
                selectByMouse: true
            }
            GX.Button {
                text: qsTr("复制链接")
                onClicked: { linkField.selectAll(); linkField.copy() }
            }
        }
    }
}
