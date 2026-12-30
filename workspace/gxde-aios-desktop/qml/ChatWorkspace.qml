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
    property var managementController: null
    property var workspaceDirectoryOwner: null
    property string managementPage: ""
    property Item managementOpener: null
    property alias workArea: navigation.workArea
    signal settingsRequested(Item opener)
    signal externalLinkRequested(string address)
    signal portalRequested()
    signal todoRequested()
    readonly property var session: engine.selectedSession
    readonly property string draftScope: engine.draftScope
    readonly property bool connected: engine.connected
    property var draftStates: Object.create(null)
    property var currentDraft: scratchDraft
    property bool initialized: false
    // At the original 760-DIP window both the 240-DIP sidebar and the conversation fit.
    readonly property bool compactNavigation: width < 760
    property bool wideNavigationOpen: true
    property bool compactNavigationOpen: false
    readonly property bool navigationVisible: compactNavigation ? compactNavigationOpen : wideNavigationOpen
    onCompactNavigationChanged: if (!compactNavigation) compactNavigationOpen = false
    onNavigationVisibleChanged: {
        if (navigationVisible) return
        let item = root.Window.window?.activeFocusItem
        while (item && item !== navigation) item = item.parent
        if (!item) return
        if (navigationToggle.visible) navigationToggle.forceActiveFocus(Qt.TabFocusReason)
        else if (managementView.item) managementView.item.focusEntry()
    }
    property bool pictureActive: false
    property string dismissedConnectionError: ""
    readonly property string connectionError: engine.error !== dismissedConnectionError ? engine.error : ""
    property alias composer: composer
    readonly property bool balancePanelAvailable: (extensions.plugins || []).some(plugin =>
        plugin.pkg === "gxde-plugin-balance" && plugin.enabled && plugin.native && plugin.state === "ok" &&
        (plugin.contributes?.panels || []).some(panel => panel.id === "balance" && panel.ready && !(panel.requires || []).length))
    ChatHeaderData {
        id: headerData
        engine: root.enabled ? root.engine : null
        session: root.session
        extensions: root.extensions
    }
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
    property var homeSend: null
    property bool reserveHomeDraft: false
    property int selectionRevision: 0
    property var pendingDrops: []
    property string dropMessage: ""
    property string notificationMessage: ""
    property Item accountingOpener: null
    property Item versionHistoryOpener: null

    function expireNotifiedApproval(focusNotice) {
        if (transcriptLoader.item)
            transcriptLoader.item.clearNotifiedApproval()
        notificationMessage = qsTr("这条通知已过期。请在会话中查看待审批的请求。")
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
        if (draft.session === session && !preserveScratch && !reserveHomeDraft
            && (scratchDraft.text.length > 0 || scratchDraft.attachments.length > 0)) {
            draft.append(scratchDraft.text, scratchDraft.attachments)
            scratchDraft.text = ""
            scratchDraft.attachments = []
        }
        currentDraft = draft
    }
    function requestHomeSend() {
        if (homeSend || session || !enabled || !connected || engine.savingHomePermission || !draftScope || !scratchDraft.hasContent) return
        const workspace = engine.selectedWorkspaceId
        const id = engine.createSession(workspace, "", false)
        if (!id) return
        // Until this exact creation succeeds, an unrelated selection must not inherit the draft.
        reserveHomeDraft = true
        homeSend = {id: id, scope: draftScope, epoch: engine.connectionEpoch, workspace: workspace,
                    route: composer.homeSelection,
                    selection: selectionRevision, revision: scratchDraft.revision, target: null}
    }
    function acceptHomeSession(id, target) {
        const job = homeSend
        if (!job || job.id !== id || job.target) return
        if (!target || session || !enabled || !connected || job.scope !== draftScope
            || job.epoch !== engine.connectionEpoch || job.workspace !== engine.selectedWorkspaceId
            || job.selection !== selectionRevision || job.revision !== scratchDraft.revision
            || engine.sessionForId(target.sessionId) !== target) { homeSend = null; return }
        const dest = draftFor(target)
        if (dest.session !== target || dest.hasContent || dest.submitting) { homeSend = null; return }
        // Install the destination guard before selecting: selectSession emits synchronously.
        homeSend = Object.assign({}, job, {target: target})
        engine.selectSession(target.sessionId)
        if (!homeSend || session !== target || currentDraft !== dest) { homeSend = null; return }
        dest.append(scratchDraft.text, scratchDraft.attachments)
        scratchDraft.text = ""
        scratchDraft.attachments = []
        reserveHomeDraft = false
        homeSend = Object.assign({}, job, {target: target, dest: dest, revision: dest.revision})
        finishHomeSend()
    }
    function finishHomeSend() {
        const job = homeSend
        if (!job || !job.dest || !job.target.ready) return
        if (!enabled || !connected || job.epoch !== engine.connectionEpoch || job.scope !== draftScope
            || session !== job.target || engine.sessionForId(session.sessionId) !== session
            || currentDraft !== job.dest || job.dest.session !== session || job.revision !== job.dest.revision
            || session.sending || session.running) { homeSend = null; return }
        const route = job.route
        if (route && !job.selecting) {
            homeSend = Object.assign({}, job, {selecting: true})
            if (!session.selectHomeModel(route.provider, route.model, route.reasoningEffort || "")) homeSend = null
            return
        }
        if (session.changingModel) return
        homeSend = null
        if (route && (session.model.provider !== route.provider || session.model.model !== route.model
                      || (session.model.reasoningEffort || "") !== (route.reasoningEffort || ""))) return
        job.dest.submit()
    }
    onEnabledChanged: if (!enabled) { homeSend = null; managementPage = ""; managementOpener = null }
    readonly property bool homeTargetReady: !!(homeSend && homeSend.target && homeSend.target.ready && !homeSend.target.changingModel)
    onHomeTargetReadyChanged: if (homeTargetReady) Qt.callLater(finishHomeSend)
    readonly property bool sessionReady: !!session?.ready
    onSessionReadyChanged: if (!sessionReady && homeSend?.selecting) homeSend = null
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
        if (!text.length && !attachments.length) return false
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
            failDrop(requestId, qsTr("连接或目标会话已变化。"))
            return
        }
        const selectTarget = entry.selectionRevision === selectionRevision && navigation.blankDropAllowed
        if (selectTarget) {
            if (!composeFor(target, entry.text, entry.attachments)) {
                failDrop(requestId, qsTr("新会话已不可用。"))
                return
            }
        } else {
            const draft = draftFor(target)
            if (draft.session !== target) {
                failDrop(requestId, qsTr("新会话已不可用。"))
                return
            }
            draft.append(entry.text, entry.attachments)
            dropMessage = qsTr("草稿已存入“%1”。").arg(target.title || target.sessionId)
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
    function focusConnectionButton() { connectionButton.forceActiveFocus(Qt.BacktabFocusReason) }
    function focusDesktopMenu() { navigationToggle.forceActiveFocus(Qt.BacktabFocusReason) }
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
        actionDialog.values = action === "newWorkspace"
            ? Object.assign({}, values, {epoch: engine.connectionEpoch, session: root.session, workspace: engine.selectedWorkspaceId})
            : values || ({})
        primaryField.text = actionDialog.values.title || ""
        pathField.text = actionDialog.values.cwd || ""
        editField.text = actionDialog.values.text || ""
        actionDialog.open()
    }
    function openDeletionResults(opener) {
        if (!engine.deletionResults.length) return
        deletionResultsDialog.opener = opener
        deletionResultsDialog.open()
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
        if (actionDialog.action === "deleteSessions") {
            const epoch = value.epoch
            Qt.callLater(() => {
                if (epoch === root.engine.connectionEpoch) root.openDeletionResults(navigation.actionOpener)
            })
        }
    }

    onConnectedChanged: {
        if (!connected) homeSend = null
        if (initialized && !connected) detachDrafts()
    }
    onDraftScopeChanged: {
        homeSend = null
        if (initialized) composer.homeSelection = null
        if (initialized && draftScope && !session)
            currentDraft = scratchDraft
    }
    onSessionChanged: {
        ++selectionRevision
        if (homeSend && homeSend.target !== session) homeSend = null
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
        function onDeletionResultsChanged() {
            if (!root.engine.deletionResults.length) deletionResultsDialog.close()
        }
        function onOperationFailed(sessionId, message) {
            if (!sessionId) root.dismissedConnectionError = ""
        }
        function onSessionCreated(requestId, session) {
            root.acceptHomeSession(requestId, session)
            root.completeDrop(requestId, session)
        }
        function onSessionCreateFailed(requestId, message) {
            if (root.homeSend && root.homeSend.id === requestId) {
                root.homeSend = null
                scratchDraft.error = message
            }
            root.failDrop(requestId, message)
        }
        function onSelectedWorkspaceIdChanged() {
            if (root.homeSend && root.homeSend.workspace !== root.engine.selectedWorkspaceId) root.homeSend = null
        }
        function onModelAboutToBeReset() { root.homeSend = null; root.detachDrafts() }
        function onSessionInventoryReady(epoch) { root.reconcileDrafts(epoch) }
        function onSessionRemoved(sessionId) {
            if (actionDialog.visible && actionDialog.action === "deleteSessions" && actionDialog.values.sessionIds.includes(sessionId))
                actionDialog.reject()
            root.discardDraft(JSON.stringify([root.draftScope, sessionId]))
        }
    }

    background: null
    RowLayout {
        anchors.fill: parent
        spacing: 0
        ChatNavigation {
            id: navigation
            objectName: "chatNavigation"
            Layout.preferredWidth: root.compactNavigation ? Math.min(240, root.width / 2) : 240
            Layout.minimumWidth: 180
            Layout.fillHeight: true
            visible: root.navigationVisible
            engine: root.engine
            extensions: root.extensions
            managementPage: root.managementPage
            onSettingsRequested: opener => root.settingsRequested(opener)
            onManagementRequested: (page, opener) => {
                root.homeSend = null
                root.managementOpener = opener
                root.managementPage = page
            }
            onConversationRequested: root.managementPage = ""
            dropReceiver: (target, items) => root.receiveDrop(target, items)
            onDropRejected: reason => root.dropMessage = reason
            onNewSessionRequested: workspaceId => root.openAction("newSession", {workspaceId: workspaceId}, navigation.actionOpener)
            onRenameRequested: (sessionId, title) => root.openAction("renameSession", {sessionId: sessionId, title: title}, navigation.actionOpener)
            onDeleteRequested: sessionIds => {
                if (root.engine.deletionSupported && !root.engine.deletionPending && sessionIds.length)
                    root.openAction("deleteSessions", {sessionIds: Array.from(sessionIds), epoch: root.engine.connectionEpoch}, navigation.actionOpener)
            }
            onDeletionResultsRequested: opener => root.openDeletionResults(opener)
            onWorkspaceRequested: (action, workspaceId, title) => {
                if (action === "create" && navigation.codeMode && root.enabled && root.workspaceDirectoryOwner
                    && root.workspaceDirectoryOwner.chooseWorkspaceDirectory(navigation.actionOpener, root.pickerWorkspacePath)) return
                root.openAction(action === "create" ? "newWorkspace" : action === "rename" ? "renameWorkspace" : "deleteWorkspace",
                                {workspaceId: workspaceId, title: title}, navigation.actionOpener)
            }
            onPortalRequested: root.portalRequested()
            onTodoRequested: root.todoRequested()
        }
        Loader {
            id: managementView
            active: root.enabled && root.managementPage !== ""
            visible: active
            Layout.fillWidth: true
            Layout.fillHeight: true
            sourceComponent: ChatManagementView {
                controller: root.managementController
                page: root.managementPage
                onCloseRequested: {
                    root.managementPage = ""
                    root.restoreActionFocus(root.managementOpener)
                    root.managementOpener = null
                }
            }
        }
        GX.Pane {
            id: pageArea
            visible: root.managementPage === ""
            objectName: "chatWorkSurface"
            readonly property real corner: Metrics.radiusXL
            // Keep content inside the rounded corner even on the software renderer.
            readonly property real safeInset: Math.ceil(corner * (1 - Math.SQRT1_2))
            contentItem: Item { clip: true }
            background: Rectangle {
                topLeftRadius: pageArea.corner
                color: Colors.canvas(GX.GxdeTheme.isDark, root.pictureActive)
                border.color: GX.GxdeTheme.isDark ? "#20ffffff" : "#19000000"
            }
            padding: safeInset
            topPadding: Math.max(safeInset, Metrics.spaceS)
            bottomPadding: root.session ? Metrics.spaceM : 32
            Layout.fillWidth: true
            Layout.fillHeight: true
            ColumnLayout {
                id: workspaceHeader
                parent: pageArea.contentItem
                anchors { left: parent.left; right: parent.right; top: parent.top }
                anchors.leftMargin: Metrics.spaceXL
                anchors.rightMargin: Metrics.spaceXL
                spacing: Metrics.spaceL
                RowLayout {
                    Layout.fillWidth: true
                    ActionIconButton {
                        id: navigationToggle
                        objectName: "toggleChatNavigation"
                        glyph: "sidebar"
                        text: root.navigationVisible ? qsTr("收起会话") : qsTr("会话列表")
                        Accessible.description: qsTr("展开或收起会话侧栏。")
                        onClicked: {
                            if (root.compactNavigation) root.compactNavigationOpen = !root.compactNavigationOpen
                            else root.wideNavigationOpen = !root.wideNavigationOpen
                        }
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: root.session ? root.session.title || qsTr("未命名会话") : ""
                        Accessible.name: root.session ? qsTr("当前会话：%1").arg(text) : text
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    GX.ToolButton {
                        id: connectionButton
                        objectName: "connectionButton"
                        visible: !root.connected || root.connectionError.length > 0
                        text: qsTranslate("Main", "连接 DSH")
                        Accessible.name: text
                        Accessible.description: qsTr("连接主机后发送。")
                        onClicked: root.settingsRequested(connectionButton)
                    }
                    ActionIconButton {
                        objectName: "refreshChatConnection"
                        visible: connectionButton.visible
                        glyph: "refresh"; text: qsTr("刷新连接")
                        onClicked: root.engine.refresh()
                    }
                    GX.ToolButton {
                        id: contextButton
                        objectName: "contextUsageButton"
                        text: headerData.contextText
                        Accessible.name: qsTr("上下文用量：%1").arg(text)
                        Accessible.description: headerData.contextSource || qsTr("暂无可核对的上下文用量。")
                        contentItem: RowLayout {
                            spacing: Metrics.spaceXS
                            Canvas {
                                id: contextRing
                                Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                readonly property real fillRatio: headerData.contextRatio
                                readonly property color track: GX.GxdePalette.frameBorder
                                readonly property color ink: GX.GxdePalette.highlight
                                onFillRatioChanged: requestPaint()
                                onInkChanged: requestPaint()
                                onTrackChanged: requestPaint()
                                onPaint: {
                                    const c = getContext("2d")
                                    c.clearRect(0, 0, width, height)
                                    const radius = Math.min(width, height) / 2 - 2
                                    c.lineWidth = 2; c.strokeStyle = track
                                    c.beginPath(); c.arc(width/2, height/2, radius, 0, 2*Math.PI); c.stroke()
                                    if (fillRatio > 0) {
                                        c.strokeStyle = ink; c.beginPath()
                                        c.arc(width/2, height/2, radius, -Math.PI/2, (2*fillRatio-0.5)*Math.PI); c.stroke()
                                    }
                                }
                                Accessible.ignored: true
                            }
                            GX.Label { text: contextButton.text; Accessible.ignored: true }
                        }
                        onClicked: { root.accountingOpener = this; accounting.openContext() }
                    }
                    GX.ToolButton {
                        objectName: "balanceDetailsButton"
                        visible: !!root.session || headerData.balanceKnown
                        text: qsTr("余额 %1").arg(headerData.balanceText)
                        Layout.maximumWidth: Math.max(90, pageArea.availableWidth / 3)
                        Accessible.name: text
                        Accessible.description: headerData.balanceSource || qsTr("尚无可用的余额快照。")
                        onClicked: {
                            if (root.session?.ready && root.balancePanelAvailable) headerData.openBalanceDetails()
                            else { root.accountingOpener = this; accounting.open() }
                        }
                    }
                }
                ExtensionSlot {
                    objectName: "topbarExtensionSlot"
                    Layout.fillWidth: true
                    host: root.extensions
                    slotName: "topbar"
                    sessionId: root.engine.selectedSessionId
                }
                SurfaceCard {
                    Layout.fillWidth: true
                    visible: root.connectionError.length > 0
                    implicitHeight: connectionNotice.implicitHeight + topPadding + bottomPadding
                    padding: Metrics.spaceL
                    RowLayout {
                        id: connectionNotice
                        anchors.fill: parent
                        GX.Label {
                            Layout.fillWidth: true
                            text: root.connectionError
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                        ActionIconButton {
                            objectName: "dismissConnectionError"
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
                                          ? modelData.error + (root.session ? "" : "\n" + qsTr("草稿已保留。请选择会话恢复。"))
                                          : qsTr("正在创建会话…")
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
                    top: parent.top
                    topMargin: workspaceHeader.height + Metrics.spaceL
                    bottom: parent.bottom
                    bottomMargin: conversation ? composerSeat.height + Metrics.spaceL : 0
                }
                readonly property bool conversation: !!root.session
                contentWidth: width - (bodyScroll.visible ? bodyScroll.width + Metrics.spaceXS : 0)
                contentHeight: Math.max(height, conversation
                    ? conversationContent.implicitHeight
                    : welcomeStack.height + Metrics.spaceXL + composerSeat.height)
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
                    anchors.fill: parent
                    visible: bodyViewport.conversation
                    spacing: Metrics.spaceL
                    Loader {
                        id: transcriptLoader
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: Metrics.rowHeight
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
                            onLinkRequested: address => root.externalLinkRequested(address)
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
                        visible: text.length > 0
                        text: root.session && !root.currentDraft.ownsAdmissionFailure(root.session, root.session.errorRequestId)
                              ? root.session.error : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Colors.errorInk(GX.GxdePalette)
                    }
                }
                RowLayout {
                    id: welcomeStack
                    objectName: "chatWelcomeHero"
                    visible: !bodyViewport.conversation
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: (bodyViewport.contentHeight - height - Metrics.spaceXL - composerSeat.height) / 2
                    width: Math.min(implicitWidth, bodyViewport.contentWidth, 640)
                    height: implicitHeight
                    spacing: 10
                    Image {
                        objectName: "welcomeAvatar"
                        sourceSize: Qt.size(34, 34)
                        source: root.extensions.xiaoaiHeroAvatar.toString() || "qrc:/app/chat-mark.svg"
                        visible: status === Image.Ready
                        Layout.minimumWidth: sourceSize.width
                        Layout.maximumWidth: sourceSize.width
                        Layout.preferredHeight: sourceSize.height
                        Layout.fillHeight: false
                        fillMode: Image.PreserveAspectFit
                        Accessible.ignored: true
                    }
                    GX.Label {
                        objectName: "welcomeHeading"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: qsTr("有什么可以帮你？")
                        textFormat: Text.PlainText
                        Accessible.role: Accessible.Heading
                        color: Colors.primaryInk(GX.GxdeTheme.isDark)
                        font.family: Metrics.chatFamily
                        font.pixelSize: 26
                        font.weight: Font.Medium
                        lineHeightMode: Text.FixedHeight
                        lineHeight: 32
                        wrapMode: Text.Wrap
                    }
                }
                Item {
                    id: composerSeat
                    // Keep the same editor: scroll it with the welcome hero, but dock it
                    // to the visible work surface when a conversation owns the draft.
                    parent: bodyViewport.conversation ? pageArea.contentItem : bodyViewport.contentItem
                    anchors.horizontalCenter: parent.horizontalCenter
                    // Home margins start at the canvas, not inside its rounded-corner padding.
                    width: bodyViewport.conversation ? Metrics.chatComposerWidth(parent.width)
                        : Math.min(parent.width, Metrics.chatComposerWidth(parent.width + 2 * pageArea.safeInset))
                    height: questionDock.active ? Math.min(questionDock.implicitHeight, questionDock.heightLimit)
                        : bodyViewport.conversation
                            ? Math.min(composer.implicitHeight, Math.max(composer.minimumDockHeight,
                                pageArea.availableHeight - workspaceHeader.height - 2 * Metrics.spaceL - Metrics.rowHeight))
                            : composer.implicitHeight
                    y: bodyViewport.conversation ? parent.height - height
                                                : welcomeStack.y + welcomeStack.height + Metrics.spaceXL
                    ChatQuestionDock {
                        id: questionDock
                        anchors.fill: parent
                        session: root.session
                        draft: root.currentDraft
                        heightLimit: Math.max(1, pageArea.availableHeight - Metrics.rowHeight - Metrics.spaceL)
                    }
                    ChatComposer {
                        id: composer
                        anchors.fill: parent
                        visible: !questionDock.active
                        workspacePath: root.pickerWorkspacePath
                        session: root.session
                        homeEngine: root.engine
                        creating: !!root.homeSend
                        draft: root.currentDraft
                        connected: root.engine.connected
                                   && (root.currentDraft === scratchDraft || root.currentDraft.session === root.session)
                        extensions: root.extensions
                        onCreateRequested: root.requestHomeSend()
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
        id: deletionResultsDialog
        objectName: "sessionDeletionResultsDialog"
        property Item opener: null
        title: qsTr("会话删除结果")
        transientParent: root.Window.window
        frameWidth: Math.min(640, root.width - 24)
        frameHeight: Math.min(520, root.height - 32)
        standardButtons: DialogButtonBox.NoButton
        onOpened: closeDeletionResults.forceActiveFocus(Qt.PopupFocusReason)
        onClosed: {
            root.restoreActionFocus(opener)
            opener = null
        }
        function stateLabel(result) {
            switch (result.state) {
            case "checking": return qsTr("尚未提交")
            case "pending": return qsTr("等待主机回执")
            case "deleted": return qsTr("已删除")
            case "refused": return result.code === "session-active" ? qsTr("主机拒绝：会话运行中") : qsTr("主机拒绝删除")
            case "not-submitted": return qsTr("未提交删除")
            default: return qsTr("结果未确认")
            }
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: Metrics.spaceM
            GX.Label {
                Layout.fillWidth: true
                text: root.engine.deletionPending
                    ? qsTr("正在处理 %1 个会话。关闭窗口不会取消已提交的请求。").arg(root.engine.deletionResults.length)
                    : qsTr("本次选择 %1 个会话。未确认的结果请刷新原主机的会话列表核对；不会自动重发删除。").arg(root.engine.deletionResults.length)
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                Accessible.role: Accessible.StatusBar
                Accessible.name: text
            }
            ListView {
                id: deletionOutcomes
                objectName: "sessionDeletionOutcomeList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 0
                clip: true
                spacing: Metrics.spaceS
                model: root.engine.deletionResults
                keyNavigationEnabled: false
                Accessible.name: qsTr("所选会话的删除结果")
                function focusRow(index) {
                    if (index < 0 || index >= count) return
                    currentIndex = index
                    positionViewAtIndex(index, ListView.Contain)
                    forceLayout()
                    if (currentItem) currentItem.forceActiveFocus(Qt.TabFocusReason)
                }
                ScrollBar.vertical: GX.ScrollBar { id: deletionResultsScroll }
                delegate: GX.ItemDelegate {
                    id: outcome
                    required property int index
                    required property var modelData
                    objectName: "sessionDeletionResult-" + modelData.sessionId
                    width: deletionOutcomes.width - (deletionResultsScroll.visible ? deletionResultsScroll.width + Metrics.spaceS : 0)
                    implicitHeight: contentItem.implicitHeight + topPadding + bottomPadding
                    focusPolicy: Qt.StrongFocus
                    onActiveFocusChanged: if (activeFocus) {
                        deletionOutcomes.currentIndex = index
                        deletionOutcomes.positionViewAtIndex(index, ListView.Contain)
                    }
                    Keys.onPressed: event => {
                        if (event.modifiers !== Qt.NoModifier) return
                        switch (event.key) {
                        case Qt.Key_Up: deletionOutcomes.focusRow(index - 1); break
                        case Qt.Key_Down: deletionOutcomes.focusRow(index + 1); break
                        case Qt.Key_Home: deletionOutcomes.focusRow(0); break
                        case Qt.Key_End: deletionOutcomes.focusRow(deletionOutcomes.count - 1); break
                        default: return
                        }
                        event.accepted = true
                    }
                    Accessible.role: Accessible.ListItem
                    Accessible.name: (modelData.title || qsTr("未命名会话")) + " · " + modelData.sessionId
                    Accessible.description: deletionResultsDialog.stateLabel(modelData) + " · " + modelData.message
                    background: SidebarSelection {
                        selected: false
                        pointed: outcome.hovered
                        keyboardFocus: outcome.visualFocus
                    }
                    contentItem: ColumnLayout {
                        spacing: Metrics.spaceXS
                        GX.Label {
                            objectName: "deletionResultTitle"
                            Layout.fillWidth: true
                            text: outcome.modelData.title || qsTr("未命名会话")
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            font.weight: Font.DemiBold
                            Accessible.ignored: true
                        }
                        GX.Label {
                            objectName: "deletionResultSessionId"
                            Layout.fillWidth: true
                            text: outcome.modelData.sessionId
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                            Accessible.ignored: true
                        }
                        GX.Label {
                            objectName: "deletionResultState"
                            Layout.fillWidth: true
                            text: deletionResultsDialog.stateLabel(outcome.modelData)
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            font.weight: Font.DemiBold
                            Accessible.ignored: true
                        }
                        GX.Label {
                            objectName: "deletionResultMessage"
                            Layout.fillWidth: true
                            text: outcome.modelData.message
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            Accessible.ignored: true
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                GX.Button {
                    objectName: "refreshDeletionSessions"
                    text: qsTr("刷新会话列表")
                    enabled: root.engine.connected && !root.engine.deletionPending
                    onClicked: root.engine.refresh()
                }
                GX.Button {
                    id: closeDeletionResults
                    objectName: "closeDeletionResults"
                    text: qsTr("关闭")
                    onClicked: deletionResultsDialog.close()
                }
            }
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
        readonly property bool workspaceTargetCurrent: root.enabled && root.connected && values.epoch === root.engine.connectionEpoch
                                                      && values.session === root.session && values.workspace === root.engine.selectedWorkspaceId
        onWorkspaceTargetCurrentChanged: if (visible && action === "newWorkspace" && !workspaceTargetCurrent) reject()
        readonly property bool canConfirm: root.engine.connected
                                          && (action !== "deleteSessions" || (root.engine.deletionSupported && !root.engine.deletionPending
                                              && values.epoch === root.engine.connectionEpoch))
                                          && (!editingText || (values.session === root.session && values.epoch === root.engine.connectionEpoch))
                                          && (action !== "editQueued" || (values.session && values.session.queuedMessages.some(item => item.itemId === values.itemId)))
                                          && (!needsName || action === "newWorkspace" || primaryField.text.trim().length > 0)
                                          && (action !== "newWorkspace" || (workspaceTargetCurrent && pathField.text.trim().length > 0))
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
        // GXAbstractDialog emits opened before requesting native window activation.
        property bool awaitingCancelFocus: false
        function focusCancelWhenActive() {
            if (!awaitingCancelFocus || !visible || !active) return
            awaitingCancelFocus = false
            actionCancel.forceActiveFocus(Qt.PopupFocusReason)
        }
        onActiveChanged: focusCancelWhenActive()
        onOpened: {
            Qt.callLater(fitPosition)
            if (needsName) primaryField.forceActiveFocus(Qt.PopupFocusReason)
            else if (needsPath) pathField.forceActiveFocus(Qt.PopupFocusReason)
            else if (editingText) editField.forceActiveFocus(Qt.PopupFocusReason)
            else {
                awaitingCancelFocus = true
                focusCancelWhenActive()
            }
        }
        onClosed: {
            awaitingCancelFocus = false
            // A reused native window can retain its last button until focus-out arrives.
            if (destructive && activeFocusItem) activeFocusItem.focus = false
            // An open dialog outlives the delegate's binding to a particular session.
            if (action === "renameSession")
                root.restoreActionFocus(navigation.visible ? navigation.sessionActionForId(values.sessionId) : navigationToggle)
            else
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
}
