import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtTest
import Gxde.Desktop 1.0 as Chat
import QtQuick.Controls.Gxde 1.0 as GX

TestCase {
    id: testCase
    name: "ChatWorkspaceBehavior"
    when: windowShown
    visible: true
    width: 1120
    height: 820
    property var visualFixtures: []
    property var dockThemeBefore: null

    function init() {
        failOnWarning(/TypeError: Cannot read property '[^']+' of null/)
    }

    function createView(component, properties) {
        const view = createTemporaryObject(component, testCase, properties)
        if (view)
            visualFixtures.push(view)
        return view
    }

    function cleanup() {
        // Quick Test destroys temporary objects in creation order. Views must
        // release their bindings before the engines, sessions and drafts.
        for (let i = visualFixtures.length - 1; i >= 0; --i)
            visualFixtures[i].destroy()
        visualFixtures = []
        wait(0)
        if (dockThemeBefore) {
            GX.GxdeTheme.isDark = dockThemeBefore.dark
            GX.GxdeTheme.followSystem = dockThemeBefore.system
            dockThemeBefore = null
        }
    }

    QtObject {
        id: noExtensions
        property int revision: 0
        property var plugins: []
        property url xiaoaiHeroAvatar: ""
        function watchPanelData(pkg, panel, sessionId, messageId) { return "" }
        function entriesForSlot(slot, sessionId, messageId) { return [] }
        function watchSlot(slot, sessionId, messageId) { return "test-watch" }
        function unwatchSlot(token) {}
    }
    Component {
        id: sessionFactory
        QtObject {
            property string sessionId: ""
            property string title: sessionId
            property string workspaceId: ""
            property string cwd: ""
            property string fileGrantScope: sessionId ? "test-host:" + workspaceId + ":" + sessionId : ""
            property bool ready: true
            property bool running: false
            property bool sending: false
            property bool cancellationPending: false
            property string error: ""
            property string status: "idle"
            property bool hasMoreHistory: false
            property bool loadingHistory: false
            property string mode: "queue"
            property string agentPreset: ""
            property var model: ({})
            property var availableModels: []
            property bool changingModel: false
            property var pendingModel: null
            function selectHomeModel(provider, modelId, effort) {
                pendingModel = {provider, model: modelId, reasoningEffort: effort}
                changingModel = true
                return true
            }
            property var context: ({})
            property var contextCapacity: ({})
            property var usage: ({})
            property var cost: ({})
            property var permissions: ({})
            property string reasoningEffort: ""
            property var reasoningEffortOptions: []
            property var reasoningEffortTarget: ({})
            property var effortRequests: []
            property var pendingRequests: []
            property int approvalIntent: 1
            property var queuedMessages: []
            property var sent: []
            property string errorRequestId: ""
            property var replies: []
            property ListModel messages: ListModel { dynamicRoles: true }
            signal changed()
            signal sendStarted(string requestId)
            signal sendAccepted(string requestId)
            signal sendFailed(string requestId, string error, var details)
            signal imagePromptFailed(string requestId, string reason, string originalText, var originalItems)
            function send(text, attachments) {
                if (!ready || sending)
                    return false
                sending = true
                const requestId = sessionId + "-prompt-" + (sent.length + 1)
                sendStarted(requestId)
                sent = sent.concat([{ requestId: requestId, text: text, attachments: attachments }])
                return true
            }
            function rejectPrompt(requestId, diagnostic, details) {
                sending = false
                error = diagnostic
                errorRequestId = requestId
                sendFailed(requestId, diagnostic, details)
            }
            function respondApproval(eventId, decision, displayedSessionId, displayedEpoch, displayedIntent) {
                replies = replies.concat([{eventId: eventId, decision: decision, sessionId: displayedSessionId,
                                           epoch: displayedEpoch, intent: displayedIntent}])
                return true
            }
            function answerQuestion(eventId, answers) {
                replies = replies.concat([{eventId: eventId, answers: answers}])
                return true
            }
            function rejectQuestion(eventId) {
                replies = replies.concat([{eventId: eventId, rejected: true}])
                return true
            }
            function cancel() { running = false }
            function loadOlder() {}
            function setModel(provider, id) { model = {provider: provider, model: id} }
            function setPermissionPreset(value) { permissions = {currentValue: value, options: permissions.options} }
            function setReasoningEffort(id, target) {
                const accepted = target.route === reasoningEffortTarget.route
                              && target.generation === reasoningEffortTarget.generation
                effortRequests = effortRequests.concat([{id: id, target: target, accepted: accepted}])
                return accepted
            }
        }
    }
    Component {
        id: engineFactory
        QtObject {
            property ListModel sessions: ListModel { dynamicRoles: true }
            property var workspaces: []
            property var selectedSession: null
            property string selectedSessionId: ""
            property string selectedWorkspaceId: ""
            property bool connected: true
            property bool deletionSupported: true
            property bool deletionPending: false
            property string deletionHint: ""
            property var deletionResults: []
            property var deleteBatches: []
            function deleteSessions(ids, epoch) {
                deleteBatches = deleteBatches.concat([{ids: Array.from(ids), epoch: epoch}])
                return true
            }
            property var renames: []
            function renameSession(id, title) {
                renames = renames.concat([{id: id, title: title}])
            }
            property int connectionEpoch: 1
            property string draftScope: "https://host-a.invalid:443"
            property bool inventoryReady: true
            onConnectedChanged: if (!connected) inventoryReady = false
            property string connectionState: "connected"
            property string error: ""
            property var account: ({})
            property var orderMoves: []
            property var pinRequests: []
            function setSessionPinned(id, wanted) {
                pinRequests = pinRequests.concat([{id: id, pinned: wanted}])
            }
            property int createRequests: 0
            property var homePermission: ({})
            property var homeModel: ({})
            property var availableModels: []
            property bool savingHomePermission: false
            property var defaultWrites: []
            function setDefaultPermission(value, epoch, revision) {
                defaultWrites = defaultWrites.concat([{value, epoch, revision}])
            }
            function createSession(workspace, cwd, selectCreated) { return "create-" + (++createRequests) }
            signal operationFailed(string sessionId, string message)
            signal sessionCreated(string requestId, var session)
            signal sessionCreateFailed(string requestId, string reason)
            signal sessionOrderFailed(string sessionId, string reason)
            function moveSessionBefore(workspaceId, sessionId, beforeSessionId, observedOrder, observedEpoch, expectedOrderRevision) {
                orderMoves = orderMoves.concat([{workspaceId: workspaceId, sessionId: sessionId,
                                                beforeSessionId: beforeSessionId, observedOrder: Array.from(observedOrder),
                                                observedEpoch: observedEpoch, expectedOrderRevision: expectedOrderRevision}])
            }
            signal modelAboutToBeReset()
            signal sessionRemoved(string sessionId)
            signal sessionInventoryReady(int epoch)
            onSessionInventoryReady: epoch => {
                if (connected && epoch === connectionEpoch) inventoryReady = true
            }
            function hasVerifiedSession(id) {
                let matches = 0
                for (let i = 0; i < sessions.count; ++i)
                    if (sessions.get(i).sessionId === id) ++matches
                return connected && !!draftScope && inventoryReady && matches === 1
            }
            function sessionForId(id) {
                for (let i = 0; i < sessions.count; ++i)
                    if (sessions.get(i).sessionId === id) return sessions.get(i).session
                return null
            }
            function selectSession(id) {
                const target = sessionForId(id)
                if (id && !target) return
                selectedSessionId = id
                selectedSession = target
            }
            function refresh() {}
        }
    }
    Component { id: draftFactory; Chat.ChatDraft {} }
    Component { id: workspaceFactory; Chat.ChatWorkspace { width: 1080; height: 780 } }
    Component {
        id: dockHostFactory
        GX.GXMainWindow {
            id: hostWindow
            required property var desktopEngine
            required property var selectedEngine
            property alias workspace: selectedPage
            property alias selector: hostSelector
            required property int clientTestWidth
            required property int clientTestHeight
            width: clientTestWidth + frameMarginLeft + frameMarginRight
            height: clientTestHeight + frameMarginTop + frameMarginBottom
            visible: true
            title: "小埃同学"
            titlebar.menuVisible: false
            windowColor: GX.GxdePalette.window
            // Match Main's raster-backend handling, without changing its CSD allocation.
            Binding on windowRadius {
                when: hostWindow.contentItem.GraphicsInfo.api === GraphicsInfo.Software
                value: 0
            }
            ColumnLayout {
                anchors.fill: parent
                spacing: 0
                GX.ComboBox {
                    id: hostSelector
                    model: ["桌面宿主", "聊天宿主 2"]
                    currentIndex: 1
                }
                StackLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    currentIndex: hostSelector.currentIndex
                    Chat.ChatWorkspace {
                        engine: hostWindow.desktopEngine
                        extensions: noExtensions
                        enabled: hostSelector.currentIndex === 0
                        reduceMotion: true
                    }
                    Chat.ChatWorkspace {
                        id: selectedPage
                        engine: hostWindow.selectedEngine
                        extensions: noExtensions
                        enabled: hostSelector.currentIndex === 1
                        reduceMotion: true
                    }
                }
            }
        }
    }
    Component { id: navigationFactory; Chat.ChatNavigation { width: 280; height: 600 } }
    Component { id: requestFactory; Chat.ChatRequestCard { width: 560 } }
    Component { id: transcriptFactory; Chat.ChatTranscript { width: 680; height: 320 } }
    Component { id: markdownFactory; Chat.ChatMarkdown { width: 540 } }
    Component { id: messageFactory; Chat.ChatMessage { width: 540 } }
    Component { id: composerFactory; Chat.ChatComposer { width: 560 } }

    function makeSession(id) {
        return createTemporaryObject(sessionFactory, testCase, {sessionId: id})
    }
    function addSession(engine, session, group, archived, manualRank) {
        engine.sessions.append({sessionId: session.sessionId, title: session.title,
                                workspaceId: group || "", cwd: session.cwd, running: false,
                                unread: false, status: "idle", session: session, archived: !!archived,
                                pinRank: 2147483647, pinned: false, pinnable: !archived,
                                manualRank: manualRank === undefined ? engine.sessions.count : manualRank,
                                orderMovable: !!group && !archived})
    }
    function row(id, text) {
        return {messageId: id, kind: "assistant", text: text, thinking: "", toolName: "",
                toolArguments: "", toolResult: "", attachments: [], streaming: false,
                status: "", seq: 1, turnId: "turn", canEdit: false, canRetry: false}
    }
    function dockFixture(width, height, history) {
        dockThemeBefore = {dark: GX.GxdeTheme.isDark, system: GX.GxdeTheme.followSystem}
        GX.GxdeTheme.isDark = false
        const desktop = createTemporaryObject(engineFactory, testCase)
        const desktopSession = makeSession("desktop-A")
        const engine = createTemporaryObject(engineFactory, testCase, {
            draftScope: "https://host-b.invalid:443", account: {DEEPSEEK_API_KEY: {configured: false}}
        })
        const a = makeSession("dock-A"), b = makeSession("dock-B")
        for (const session of [desktopSession, a, b]) {
            session.title = session === b ? "N02 B" : "N02 A"
            session.cwd = "/tmp/chat-dock/" + (session === desktopSession ? "host-A" : "host-B") + "/workspace"
            session.model = {provider: "gxde-chat-host-local-read", model: "local-read"}
            session.availableModels = [{provider: "gxde-chat-host-local-read", id: "local-read", name: "N02 local read intent"}]
            session.permissions = {currentValue: "workspace-write", options: [{value: "workspace-write"}]}
            addSession(session === desktopSession ? desktop : engine, session)
        }
        if (history) {
            b.running = true
            b.queuedMessages = [{itemId: "queued", text: "合成的待发送消息"}]
            for (let i = 0; i < 24; ++i)
                b.messages.append(row("dock-history-" + i, "历史消息 " + i + "\n\n足够长的正文必须可以独立滚动，不能推走输入工具栏。"))
        }
        desktop.selectSession(desktopSession.sessionId)
        engine.selectSession(b.sessionId)
        const window = createView(dockHostFactory, {clientTestWidth: width, clientTestHeight: height,
                                                   desktopEngine: desktop, selectedEngine: engine})
        verify(window)
        const workspace = window.workspace
        tryVerify(() => workspace.width > 0 && workspace.height > 0 && window.selector.height > 0)
        // server-se04-a-to-b-chat.png: 520 - 40 CSD - 22 host selector = 458.
        // Let the real shell allocate that page; 740x520 is NOT the workspace size.
        compare(window.selector.currentText, "聊天宿主 2")
        compare(workspace.width, width)
        compare(workspace.height, height - window.titlebar.height - window.selector.height)
        if (width === 740) {
            verify(workspace.height <= height - 62)
            verify(!findChild(workspace, "chatNavigation").visible)
        }
        compare(workspace.session, b)
        return {window: window, workspace: workspace, engine: engine, a: a, b: b}
    }

    function test_openSidebarReservesSendTargetWithLongLabels() {
        const f = dockFixture(760, 620, false)
        const label = "这是用于窄窗检查的长标签，末尾也有内容"
        f.b.permissions = {currentValue: "workspace-write", options: [{value: "workspace-write", name: label}]}
        f.b.model = {provider: "local", model: "sample", reasoningEffort: "high"}
        f.b.availableModels = [{provider: "local", providerName: label, id: "sample", name: label}]
        f.b.reasoningEffort = "high"
        f.b.reasoningEffortOptions = [{id: "high", name: label}]
        f.workspace.currentDraft.text = "窄窗内只发送一次"
        verify(findChild(f.workspace, "chatNavigation").visible)
        verifyDockControls(f.workspace)
        const send = findChild(f.workspace, "sendMessage")
        verify(send.enabled)
        mouseClick(send, send.width / 2, send.height / 2)
        compare(f.b.sent.length, 1)
        compare(f.b.sent[0].text, "窄窗内只发送一次")
    }

    function test_sidebarResizeKeepsTheReaderAndTransfersOnlySidebarFocus() {
        const f = dockFixture(1000, 620, true)
        const nav = findChild(f.workspace, "chatNavigation")
        const mode = findChild(nav, "sidebarModeSwitch")
        const toggle = findChild(f.workspace, "toggleChatNavigation")
        const editor = f.workspace.composer.editor
        const draft = f.workspace.currentDraft
        draft.text = "未发送的第一行\n第二行"
        mode.forceActiveFocus(Qt.TabFocusReason)
        f.window.clientTestWidth = 760
        tryVerify(() => f.workspace.width === 760 && nav.visible && mode.activeFocus)
        f.window.clientTestWidth = 740
        tryVerify(() => !nav.visible && toggle.activeFocus)
        keyClick(Qt.Key_Space)
        tryCompare(nav, "visible", true)
        f.window.clientTestWidth = 1000
        tryCompare(f.workspace, "width", 1000)
        editor.forceActiveFocus(Qt.TabFocusReason)
        f.window.clientTestWidth = 740
        tryVerify(() => !nav.visible && editor.activeFocus)
        f.window.clientTestWidth = 1000
        tryVerify(() => nav.visible && editor.activeFocus)
        toggle.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        tryCompare(nav, "visible", false)
        f.window.clientTestWidth = 740
        tryCompare(f.workspace, "width", 740)
        f.window.clientTestWidth = 1000
        tryCompare(f.workspace, "width", 1000)
        verify(!nav.visible)
        compare(f.workspace.session, f.b)
        compare(f.workspace.currentDraft, draft)
        compare(editor.text, "未发送的第一行\n第二行")
        compare(f.b.sent.length, 0)
    }

    function sceneRect(item, rect) {
        return item.mapToItem(null, rect || Qt.rect(0, 0, item.width, item.height))
    }
    function intersection(a, b) {
        const x = Math.max(a.x, b.x), y = Math.max(a.y, b.y)
        return Qt.rect(x, y, Math.max(0, Math.min(a.x + a.width, b.x + b.width) - x),
                       Math.max(0, Math.min(a.y + a.height, b.y + b.height) - y))
    }
    function clippedSceneRect(item, rect) {
        let result = sceneRect(item, rect)
        for (let ancestor = item; ancestor; ancestor = ancestor.parent) {
            if (!ancestor.visible || ancestor.opacity <= 0) return Qt.rect(0, 0, 0, 0)
            if (ancestor.clip) result = intersection(result, sceneRect(ancestor))
        }
        const window = item.Window.window
        return intersection(result, Qt.rect(0, 0, window.width, window.height))
    }
    function whollyVisible(workspace, item, rect) {
        const full = sceneRect(item, rect)
        let shown = clippedSceneRect(item, rect)
        shown = intersection(shown, sceneRect(workspace))
        shown = intersection(shown, sceneRect(findChild(workspace, "chatWorkSurface")))
        return full.width > 0 && full.height > 0 && shown.width > 0 && shown.height > 0
                && shown.x <= full.x + 0.01 && shown.y <= full.y + 0.01
                && shown.x + shown.width >= full.x + full.width - 0.01
                && shown.y + shown.height >= full.y + full.height - 0.01
    }
    function paintsOrTakesPointer(item, overlap) {
        // Disabled controls still paint. Bare Items/layouts and drag-only receivers do not.
        if (item instanceof Control || item instanceof Text || item instanceof TextEdit
                || item instanceof Image || item instanceof Canvas || item instanceof ShaderEffect
                || item instanceof ShaderEffectSource)
            return true
        const local = item.mapFromItem(null, overlap)
        if (item instanceof Rectangle) {
            if (item.color.a > 0 || item.gradient) return true
            if (item.border.width > 0 && item.border.color.a > 0) {
                // A transparent CSD outline does not paint the middle of the client.
                const inset = Math.max(item.border.width, item.radius)
                if (local.x < inset || local.y < inset || local.x + local.width > item.width - inset
                        || local.y + local.height > item.height - inset) return true
            }
        }
        if (item instanceof MouseArea && item.enabled && item.acceptedButtons !== Qt.NoButton) {
            if (!item.containmentMask) return true
            // The native resize band occupies the outer edges, not its bounding rectangle.
            for (let y = local.y + 0.5; y < local.y + local.height; ++y)
                for (let x = local.x + 0.5; x < local.x + local.width; ++x)
                    if (item.contains(Qt.point(x, y))) return true
        }
        if (item instanceof Flickable && item.enabled && item.interactive) return true
        for (const child of item.data || []) {
            if ((child instanceof TapHandler || child instanceof DragHandler) && child.enabled)
                return true
        }
        return false
    }
    function coveringInBranch(item, bounds) {
        if (!item.visible || item.opacity <= 0) return null
        const overlap = intersection(clippedSceneRect(item), bounds)
        if (overlap.width > 0.01 && overlap.height > 0.01 && paintsOrTakesPointer(item, overlap)) return item
        if (item.clip && (!overlap.width || !overlap.height)) return null
        for (const child of item.children) {
            const cover = coveringInBranch(child, bounds)
            if (cover) return cover
        }
        return null
    }
    function coveringItem(item) {
        const bounds = sceneRect(item)
        // Follow actual paint order through every ancestor, not just a local childAt().
        for (let branch = item; branch.parent; branch = branch.parent) {
            const siblings = branch.parent.children
            let later = false
            for (const sibling of siblings) {
                if (sibling === branch) { later = true; continue }
                if (sibling.z > branch.z || (sibling.z === branch.z && later)) {
                    const cover = coveringInBranch(sibling, bounds)
                    if (cover) return cover
                }
            }
            if (branch.z < 0 && paintsOrTakesPointer(branch.parent, bounds)) return branch.parent
        }
        return null
    }
    function verifyDockControls(workspace) {
        const names = ["addChatAttachment", workspace.composer.showStop ? "stopGeneration" : "sendMessage"]
        const session = workspace.session
        for (const [name, expected] of [
            ["composerPermission", !!(session?.permissions?.currentValue || session?.permissions?.options?.length)],
            ["composerModel", !!(session?.model?.model || session?.availableModels?.length)],
            ["composerReasoning", !!(session?.reasoningEffort || session?.reasoningEffortOptions?.length)]
        ]) {
            compare(findChild(workspace, name).visible, expected, name)
            if (expected) names.push(name)
        }
        const window = workspace.Window.window
        if (isPolishScheduled(window)) verify(waitForPolish(window, 2000))
        let scene = workspace
        while (scene.parent) scene = scene.parent
        const shot = grabImage(scene)
        const sx = shot.width / scene.width, sy = shot.height / scene.height
        for (const name of names) {
            const control = findChild(workspace, name)
            verify(control, name)
            verify(whollyVisible(workspace, control), name + " must include its entire top/bottom and left/right edges: "
                   + JSON.stringify(sceneRect(control)) + " clipped to " + JSON.stringify(clippedSceneRect(control)))
            const cover = coveringItem(control)
            verify(!cover, name + " is covered by another painter or hit target: " + cover)
            // Check the rendered scene too: a disabled Send must not merely retain geometry.
            const content = control.contentItem
            verify(content && content.visible, name + " has visible content")
            const p = content.mapToItem(scene, 0, 0)
            const left = Math.ceil(p.x * sx), top = Math.ceil(p.y * sy)
            const right = Math.floor((p.x + content.width) * sx)
            const bottom = Math.floor((p.y + content.height) * sy)
            const background = shot.pixel(left, top)
            let ink = 0
            for (let y = top; y < bottom && ink < 4; ++y) {
                for (let x = left; x < right && ink < 4; ++x) {
                    const pixel = shot.pixel(x, y)
                    if (Math.max(Math.abs(pixel.r - background.r), Math.abs(pixel.g - background.g),
                                 Math.abs(pixel.b - background.b)) > 0.04) ++ink
                }
            }
            verify(ink >= 4, name + " must be painted in the actual window, including when disabled")
        }
    }

    function test_draftsWaitForAcknowledgementAndKeepOriginalAttachments() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const bytes = new Uint8Array([0, 255, 128, 10, 0]).buffer
        const original = {name: "原始图片.png", mime: "image/png", data: bytes}
        draft.append("你好", [original, {name: "a b#.txt", mime: "text/plain", url: "file:///tmp/a%20b%23.txt"}])
        verify(draft.submit())
        verify(draft.submitting)
        compare(draft.text, "你好")
        compare(draft.attachments.length, 2)
        verify(session.sent[0].attachments[0].data === bytes)
        compare(session.sent[0].attachments[1].url, "file:///tmp/a%20b%23.txt")
        verify(!draft.submit())
        compare(session.sent.length, 1)
        session.sending = false
        session.rejectPrompt(session.sent[0].requestId, "上传失败", {})
        compare(draft.text, "你好")
        verify(draft.attachments[0].data === bytes)
        verify(!draft.submitting)
        verify(draft.submit())
        session.sending = false
        session.sendAccepted(session.sent[1].requestId)
        compare(draft.text, "")
        compare(draft.attachments.length, 0)
    }

    function test_queueNoticeRequiresThisDraftReceipt_data() {
        return ["accepted", "rejected", "edited", "other-session", "steer", "changed-mode"].map(tag => ({tag: tag}))
    }
    function test_queueNoticeRequiresThisDraftReceipt(data) {
        const a = makeSession("sending"), b = makeSession("other")
        if (data.tag === "steer") a.mode = "steer"
        const draft = createTemporaryObject(draftFactory, testCase, {session: a, text: "first"})
        const other = createTemporaryObject(draftFactory, testCase, {session: b, text: "second"})
        const view = createView(composerFactory, {draft: draft, session: a, connected: true, extensions: noExtensions})
        const status = findChild(view, "chatAdmissionStatus")
        verify(draft.submit())
        verify(status.visible)
        compare(status.text, qsTranslate("ChatComposer", "正在提交…"))
        if (data.tag === "edited") draft.text = "kept edit"
        if (data.tag === "other-session") { view.draft = other; view.session = b }
        if (data.tag === "changed-mode") { a.mode = "steer"; a.mode = "queue" }
        a.sending = false
        const id = a.sent[0].requestId
        if (data.tag === "rejected") a.rejectPrompt(id, "附件被拒绝", {})
        else a.sendAccepted(id)
        if (data.tag === "accepted") {
            compare(status.text, qsTranslate("ChatComposer", "已加入队列"))
            verify(status.visible)
            view.draft = other; view.session = b
        }
        verify(!status.visible)
        if (data.tag === "rejected") { compare(a.error, "附件被拒绝"); compare(draft.error, ""); compare(draft.text, "first") }
        if (data.tag === "edited") compare(draft.text, "kept edit")
        compare(other.text, "second")
    }

    function test_draftImageRejectionUsesOriginalRequest() {
        const a = makeSession("same-id"), other = makeSession("same-id")
        const draft = createTemporaryObject(draftFactory, testCase, {session: a})
        const guard = createTemporaryObject(draftFactory, testCase, {session: other, text: "guard"})
        const composer = createView(composerFactory, {width: 640, draft: draft, session: a,
                                                      connected: true, extensions: noExtensions})
        const diagnostic = "session/attachment-invalid / MODEL_DOES_NOT_SUPPORT_IMAGES: native diagnostic"
        const details = {code: "session/attachment-invalid", reason: "MODEL_DOES_NOT_SUPPORT_IMAGES"}
        const expected = qsTranslate("ChatDraft", "当前模型不支持图片。图片和文字已保留，请换用支持图片的模型后重试。")
        const bytes = new Uint8Array([137,80,78,71]).buffer
        draft.append("keep A", [{name: "keep.png", mime: "image/png", data: bytes}])
        verify(draft.submit())
        const id = a.sent[0].requestId
        const notice = findChild(composer, "chatDraftFailure")
        const toggle = findChild(composer, "chatDraftDiagnostics")
        a.sendFailed("outer-rpc-id", diagnostic, details)
        a.sendAccepted("previous-prompt-id")
        other.sendFailed(id, diagnostic, details)
        verify(draft.submitting)
        verify(!notice.visible && !toggle.visible)
        compare(draft.text, "keep A")
        a.rejectPrompt(id, diagnostic, details)
        verify(!draft.submitting)
        verify(draft.ownsAdmissionFailure(a, a.errorRequestId))
        verify(!draft.ownsAdmissionFailure(other, id))
        verify(!draft.ownsAdmissionFailure(a, "outer-rpc-id"))
        verify(!draft.ownsAdmissionFailure(a, ""))
        verify(!guard.ownsAdmissionFailure(a, id))
        compare(draft.text, "keep A")
        verify(draft.attachments[0].data === bytes)
        verify(notice.visible && toggle.visible && !toggle.checked)
        compare(notice.text, expected)
        compare(notice.Accessible.name, expected)
        verify(!findChild(composer, "chatDraftLocalError").visible)
        verify(!findChild(composer, "chatDraftDiagnosticText"))
        mouseClick(toggle)
        tryVerify(() => !!findChild(composer, "chatDraftDiagnosticText"))
        compare(findChild(composer, "chatDraftDiagnosticText").text, diagnostic)
        composer.session = other; composer.draft = guard
        tryVerify(() => !findChild(composer, "chatDraftDiagnosticText"))
        verify(!notice.visible && !toggle.visible)
        composer.session = a; composer.draft = draft
        verify(notice.visible && !toggle.checked)
        // Same raw string, distinct provenance: never hide the subsequent error.
        a.errorRequestId = "different-prompt"
        compare(a.error, diagnostic)
        verify(!draft.ownsAdmissionFailure(a, a.errorRequestId))
        a.errorRequestId = ""
        verify(!draft.ownsAdmissionFailure(a, a.errorRequestId))
        compare(a.sent.length, 1); compare(other.sent.length, 0)
        compare(guard.text, "guard")
        draft.session = other
        verify(!draft.ownsAdmissionFailure(a, id))
        verify(!draft.ownsAdmissionFailure(other, id))
    }

    function test_nonImageOrUnstructuredFailureIsNotOwned_data() {
        return [{tag: "transport", detail: {}},
                {tag: "different-code", detail: {code: "session/not-found", reason: "MODEL_DOES_NOT_SUPPORT_IMAGES"}},
                {tag: "different-reason", detail: {code: "session/attachment-invalid", reason: "OTHER_REASON"}}]
    }
    function test_nonImageOrUnstructuredFailureIsNotOwned(data) {
        const a = makeSession("origin")
        const draft = createTemporaryObject(draftFactory, testCase, {session: a, text: "keep me"})
        verify(draft.submit())
        const diagnostic = "session/attachment-invalid / MODEL_DOES_NOT_SUPPORT_IMAGES: identical string"
        const id = a.sent[0].requestId
        a.rejectPrompt(id, diagnostic, data.detail)
        verify(!draft.submitting && !draft.ownsAdmissionFailure(a, a.errorRequestId))
        compare(draft.error, "")
        compare(a.error, diagnostic)
        compare(draft.text, "keep me"); compare(a.sent.length, 1)
    }

    function test_acknowledgementCannotEraseNewEditsOrAnotherSession() {
        const a = makeSession("A")
        const b = makeSession("B")
        const draftA = createTemporaryObject(draftFactory, testCase, {session: a, text: "A 的消息"})
        const draftB = createTemporaryObject(draftFactory, testCase, {session: b, text: "B 的消息"})
        verify(draftA.submit())
        verify(draftB.submit())
        draftA.text = "A 发送过程中继续写下的新草稿"
        a.sendAccepted(a.sent[0].requestId)
        compare(draftA.text, "A 发送过程中继续写下的新草稿")
        compare(draftB.text, "B 的消息")
        verify(draftB.submitting)
        b.rejectPrompt(b.sent[0].requestId, "连接中断", {})
        compare(draftB.text, "B 的消息")
        a.ready = false
        a.sending = false
        verify(!draftA.submit())
        compare(a.sent.length, 1)
    }

    function test_explicitTransferAppendsToChosenSessionOnly() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const a = makeSession("A"), b = makeSession("B")
        addSession(engine, a); addSession(engine, b)
        engine.selectSession("A")
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        view.compose("A: keep", [])
        const image = {name: "original.png", mime: "image/png", sha256: "original-hash", url: "file:///originals/original.png"}
        verify(view.composeFor(b, "B: keep  spaces\nand newline", [image]))
        compare(engine.selectedSessionId, "B"); compare(view.currentDraft.text, "B: keep  spaces\nand newline")
        compare(view.currentDraft.attachments[0].sha256, image.sha256)
        engine.selectSession("A"); compare(view.currentDraft.text, "A: keep"); compare(view.currentDraft.attachments.length, 0)
        compare(a.sent.length, 0); compare(b.sent.length, 0)
    }

    function test_originalGrantFollowsOneFileAndOneLiveSessionOnly() {
        const a = makeSession("A"), b = makeSession("B")
        const draft = createTemporaryObject(draftFactory, testCase, {session: a})
        const sibling = createTemporaryObject(draftFactory, testCase, {session: b})
        const opaque = {name: "opaque.bin", mime: "application/octet-stream", data: new Uint8Array([0, 255, 42]).buffer}
        const own = {name: "permit.bin", mime: "application/octet-stream", data: new Uint8Array([0, 128, 41]).buffer}
        draft.append("typed path is text", [opaque, own])
        compare(draft.attachments[0].deliveryMode, "reference")
        compare(draft.attachments[1].deliveryMode, "reference")
        verify(!draft.attachments[0].originalGrant && !draft.attachments[1].originalGrant)
        draft.setOriginalPermission(1, true)
        compare(draft.attachments[1].originalGrant.sha256, draft.attachments[1].sha256)
        compare(draft.attachments[1].originalGrant.sessionId, "A")
        verify(!draft.attachments[0].originalGrant)
        sibling.appendAttachments([draft.attachments[1]])
        verify(!sibling.attachments[0].originalGrant)
        compare(sibling.attachments[0].sha256, draft.attachments[1].sha256)
        a.fileGrantScope = "new-host-epoch"
        tryVerify(() => !draft.attachments[1].originalGrant)
        compare(draft.attachments.length, 2)
        draft.removeAttachment(0)
        compare(draft.attachments.length, 1); compare(draft.attachments[0].name, "permit.bin")
        compare(draft.text, "typed path is text"); compare(a.sent.length, 0); compare(b.sent.length, 0)
    }

    function test_lateImageFailureNeverClobbersNewDraftOrSendsAgain() {
        const a = makeSession("A"), b = makeSession("B")
        const draft = createTemporaryObject(draftFactory, testCase, {session: a})
        const other = createTemporaryObject(draftFactory, testCase, {session: b, text: "other session"})
        const bytes = new Uint8Array([0,31,255]).buffer
        const image = {name: "image.png", mime: "image/png", data: bytes}
        draft.append("original", [image]); verify(draft.submit())
        const requestId = a.sent[0].requestId
        a.sendAccepted(requestId)
        draft.text = "newer draft"
        draft.session = null
        a.imagePromptFailed(requestId, "原模型拒绝图像", "original", [image])
        compare(draft.text, "newer draft"); compare(other.text, "other session")
        compare(draft.recoverable[0].id, requestId); compare(draft.error, "原模型拒绝图像")
        draft.restoreSubmission(requestId); compare(draft.text, "newer draft\noriginal")
        verify(draft.attachments[0].data === bytes); compare(a.sent.length, 1); compare(b.sent.length, 0)
    }

    function test_portalScratchTransfersOnceAndSessionDraftsStaySeparate() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const workspace = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        verify(workspace)
        const bytes = new Uint8Array([17, 0, 254, 128]).buffer
        workspace.compose("来自桌面门户", [{name: "截图.png", mime: "image/png", data: bytes}])
        compare(workspace.currentDraft.text, "来自桌面门户")
        const a = makeSession("A")
        const b = makeSession("B")
        addSession(engine, a)
        addSession(engine, b)
        engine.selectSession("A")
        tryVerify(() => workspace.currentDraft.session === a)
        compare(workspace.currentDraft.text, "来自桌面门户")
        verify(workspace.currentDraft.attachments[0].data === bytes)
        engine.selectSession("B")
        tryVerify(() => workspace.currentDraft.session === b)
        compare(workspace.currentDraft.text, "")
        compare(workspace.currentDraft.attachments.length, 0)
        workspace.compose("B 的草稿", [])
        engine.selectSession("A")
        tryVerify(() => workspace.currentDraft.session === a)
        compare(workspace.currentDraft.text, "来自桌面门户")
        compare(workspace.currentDraft.attachments.length, 1)
        compare(a.sent.length, 0)
        compare(b.sent.length, 0)
    }

    function test_offlineHomeDraftRemainsWritableWithoutRepeatingConnectionNotice() {
        const engine = createTemporaryObject(engineFactory, testCase, {connected: false})
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const editor = view.composer.editor
        const status = findChild(view.composer, "chatAdmissionStatus")
        const send = findChild(view.composer, "sendMessage")
        const hint = qsTranslate("ChatComposer", "输入消息，或拖入文件")
        compare(editor.text, "")
        compare(editor.placeholderText, hint)
        compare(editor.Accessible.description, hint)
        verify(editor.enabled && !editor.readOnly && !send.enabled && !status.visible)
        editor.forceActiveFocus()
        keyClick(Qt.Key_A)
        keyClick(Qt.Key_Return)
        compare(view.currentDraft.text, "a")
        verify(!send.enabled && !status.visible)
        compare(editor.Accessible.description, hint)
    }

    function test_logoutKeepsEditorAndReattachesOnlyItsSession() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const scope = engine.draftScope
        const a = makeSession("A"), b = makeSession("B")
        addSession(engine, a); addSession(engine, b)
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const scratch = view.currentDraft
        scratch.text = "scratch stays local"
        const original = "  原文  two spaces\n第二行\n  "
        const image = {name: "source.png", mime: "image/png",
                       url: Qt.resolvedUrl("../../../contracts/attachments/source.png").toString()}
        verify(view.composeFor(a, original, [image]))
        const retained = view.currentDraft
        const hash = retained.attachments[0].sha256
        compare(retained.attachments[0].deliveryMode, "image")
        verify(hash.length > 0)

        // Shipping resetHost loses readiness, resets the model, then clears
        // selection and destroys the old session QObjects.
        a.ready = false; b.ready = false
        engine.connected = false
        engine.draftScope = ""
        ++engine.connectionEpoch
        engine.modelAboutToBeReset()
        engine.sessions.clear()
        engine.selectSession("")
        compare(a.sent.length, 0); compare(b.sent.length, 0)
        a.destroy(); b.destroy()
        wait(0)
        compare(view.currentDraft, retained)
        compare(retained.session, null)
        compare(view.composer.editor.text, original)
        verify(!view.composer.editor.readOnly)
        const status = findChild(view.composer, "chatAdmissionStatus")
        verify(!status.visible)
        compare(view.composer.editor.Accessible.description, qsTranslate("ChatComposer", "输入消息，或拖入文件"))
        view.composer.editor.forceActiveFocus()
        view.composer.editor.cursorPosition = original.length
        keyClick(Qt.Key_Backspace)
        const edited = original.slice(0, -1)
        compare(retained.text, edited)
        verify(!findChild(view, "sendMessage").enabled)
        verify(!retained.submit())

        engine.draftScope = scope
        engine.connected = true
        const nextA = makeSession("A"), nextB = makeSession("B")
        addSession(engine, nextA); addSession(engine, nextB)
        engine.selectSession("A")
        compare(view.currentDraft, retained)
        compare(retained.session, null)
        verify(!findChild(view, "sendMessage").enabled)
        verify(!retained.submit())
        verify(!view.composeFor(nextA, "unverified payload", []))
        engine.sessionInventoryReady(engine.connectionEpoch - 1)
        compare(retained.session, null)
        verify(!retained.submit())
        engine.sessionInventoryReady(engine.connectionEpoch)
        compare(retained.session, nextA)
        compare(view.composer.editor.text, edited)
        compare(view.composer.editor.Accessible.description, view.composer.shortcutHint)
        verify(!status.visible)
        compare(nextA.sent.length, 0)
        compare(scratch.text, "scratch stays local")
        scratch.text = ""
        engine.selectSession("B")
        compare(view.composer.editor.text, "")
        compare(view.currentDraft.attachments.length, 0)
        view.compose("B keeps its own draft", [])
        engine.selectSession("A")
        compare(view.currentDraft, retained)
        compare(retained.session, nextA)
        compare(view.composer.editor.text, edited)
        compare(retained.attachments.length, 1)
        compare(retained.attachments[0].url, image.url)
        compare(retained.attachments[0].sha256, hash)
        engine.selectSession("B")
        compare(view.composer.editor.text, "B keeps its own draft")
        compare(view.currentDraft.attachments.length, 0)
        engine.selectSession("A")
        compare(view.composer.editor.text, edited)
        compare(nextA.sent.length, 0); compare(nextB.sent.length, 0)
        const send = findChild(view, "sendMessage")
        verify(send.enabled)
        mouseClick(send)
        compare(nextA.sent.length, 1); compare(nextB.sent.length, 0)
        compare(nextA.sent[0].text, edited)
        compare(nextA.sent[0].attachments[0].sha256, hash)
    }

    function test_recreatedSessionIdCannotCrossHostScope_data() {
        return [{tag: "other-host", scope: "https://host-b.invalid:443"},
                {tag: "other-port", scope: "https://host-a.invalid:8443"},
                {tag: "other-mount", scope: "https://host-a.invalid:443/other"}]
    }
    function test_recreatedSessionIdCannotCrossHostScope(data) {
        const engine = createTemporaryObject(engineFactory, testCase)
        const scope = engine.draftScope
        const a = makeSession("A")
        addSession(engine, a); engine.selectSession("A")
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const bytes = new Uint8Array([0, 255, 42]).buffer
        view.compose("host A only", [{name: "local.bin", mime: "application/octet-stream", data: bytes}])
        const retained = view.currentDraft
        engine.connected = false; engine.draftScope = ""
        engine.modelAboutToBeReset(); engine.sessions.clear(); engine.selectSession("")
        engine.draftScope = data.scope; engine.connected = true
        const other = makeSession("A")
        addSession(engine, other)
        engine.sessionInventoryReady(engine.connectionEpoch)
        engine.selectSession("A")
        compare(view.composer.editor.text, "")
        compare(view.currentDraft.attachments.length, 0)
        view.compose("other host only", [])

        engine.connected = false; engine.draftScope = ""
        engine.modelAboutToBeReset(); engine.sessions.clear(); engine.selectSession("")
        engine.draftScope = scope; engine.connected = true
        const restored = makeSession("A")
        addSession(engine, restored)
        engine.sessionInventoryReady(engine.connectionEpoch)
        engine.selectSession("A")
        compare(view.currentDraft, retained)
        compare(view.composer.editor.text, "host A only")
        verify(view.currentDraft.attachments[0].data === bytes)
        compare(a.sent.length, 0); compare(other.sent.length, 0); compare(restored.sent.length, 0)
    }

    function test_absentRemovedOrAmbiguousSessionCannotReclaimDetachedDraft_data() {
        return [{tag: "offline-deletion", mode: "absent"},
                {tag: "unknown-removal", mode: "removed"},
                {tag: "duplicate-id", mode: "ambiguous"}]
    }
    function test_absentRemovedOrAmbiguousSessionCannotReclaimDetachedDraft(data) {
        const engine = createTemporaryObject(engineFactory, testCase)
        const scope = engine.draftScope
        const a = makeSession("A")
        addSession(engine, a); engine.selectSession("A")
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        view.compose("belongs to the retired A", [{name: "local.bin", mime: "application/octet-stream",
                                                 data: new Uint8Array([0, 255, 42]).buffer}])
        engine.connected = false; engine.draftScope = ""
        engine.modelAboutToBeReset(); engine.sessions.clear(); engine.selectSession("")
        engine.draftScope = scope; engine.connected = true
        const b = makeSession("B")
        addSession(engine, b)
        if (data.mode === "ambiguous") {
            addSession(engine, makeSession("A")); addSession(engine, makeSession("A"))
            engine.selectSession("A")
            compare(view.currentDraft.session, null)
            verify(!view.currentDraft.submit())
        }
        if (data.mode === "removed") engine.sessionRemoved("A")
        else engine.sessionInventoryReady(engine.connectionEpoch)
        if (data.mode === "ambiguous") {
            engine.selectSession(""); engine.sessions.clear(); addSession(engine, b)
        }
        engine.selectSession("B")
        compare(view.composer.editor.text, "")
        compare(view.currentDraft.attachments.length, 0)

        // A later unique row with the old ID cannot reclaim text or files
        // invalidated by the preceding inventory/removal.
        const replacement = makeSession("A")
        addSession(engine, replacement)
        engine.sessionInventoryReady(engine.connectionEpoch)
        engine.selectSession("A")
        compare(view.composer.editor.text, "")
        compare(view.currentDraft.attachments.length, 0)
        compare(a.sent.length, 0); compare(b.sent.length, 0); compare(replacement.sent.length, 0)
    }

    function test_socketRetryKeepsDraftDetachedUntilVerifiedInventory() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const a = makeSession("A"), b = makeSession("B"), c = makeSession("C")
        addSession(engine, a); addSession(engine, b); addSession(engine, c)
        engine.selectSession("A")
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const original = "A original  text\n"
        const image = {name: "source.png", mime: "image/png",
                       url: Qt.resolvedUrl("../../../contracts/attachments/source.png").toString()}
        view.compose(original, [image])
        const retained = view.currentDraft
        const hash = retained.attachments[0].sha256
        verify(view.composeFor(b, "B stays separate", []))
        engine.selectSession("A")

        // A socket retry keeps the model rows and QObjects, unlike resetHost.
        a.ready = false; b.ready = false; c.ready = false
        engine.connected = false
        ++engine.connectionEpoch
        compare(engine.selectedSession, a)
        compare(view.currentDraft, retained)
        compare(retained.session, null)
        verify(!view.composer.editor.readOnly)
        view.composer.editor.forceActiveFocus()
        view.composer.editor.cursorPosition = original.length
        keyClick(Qt.Key_Backspace)
        const edited = original.slice(0, -1)
        compare(retained.text, edited)
        compare(retained.attachments[0].sha256, hash)
        verify(!retained.submit())
        engine.selectSession("C")
        view.compose("C written offline", [])
        compare(view.currentDraft.session, null)
        engine.selectSession("")
        compare(view.composer.editor.text, "")
        engine.selectSession("A")
        compare(view.currentDraft, retained)

        // session/follow can finish before session/list on the same QObjects.
        engine.connected = true
        a.ready = true; b.ready = true; c.ready = true
        verify(!engine.hasVerifiedSession("A"))
        engine.selectSession("B")
        compare(view.composer.editor.text, "B stays separate")
        compare(view.currentDraft.session, null)
        verify(!findChild(view, "sendMessage").enabled)
        engine.selectSession("C")
        compare(view.composer.editor.text, "C written offline")
        compare(view.currentDraft.session, null)
        engine.selectSession("A")
        compare(view.currentDraft, retained)
        verify(!findChild(view, "sendMessage").enabled)
        verify(!retained.submit())
        view.composer.editor.forceActiveFocus()
        keyClick(Qt.Key_Return, Qt.ControlModifier)
        compare(a.sent.length, 0); compare(b.sent.length, 0); compare(c.sent.length, 0)
        engine.sessionInventoryReady(engine.connectionEpoch - 1)
        compare(retained.session, null)
        verify(!findChild(view, "sendMessage").enabled)

        engine.sessionInventoryReady(engine.connectionEpoch)
        verify(engine.hasVerifiedSession("A"))
        compare(view.currentDraft, retained)
        compare(retained.session, a)
        compare(view.composer.editor.text, edited)
        compare(retained.attachments[0].sha256, hash)
        compare(a.sent.length, 0); compare(b.sent.length, 0); compare(c.sent.length, 0)
        const send = findChild(view, "sendMessage")
        verify(send.enabled)
        mouseClick(send)
        compare(a.sent.length, 1); compare(b.sent.length, 0); compare(c.sent.length, 0)
        compare(a.sent[0].text, edited)
        compare(a.sent[0].attachments[0].sha256, hash)
    }

    function test_deselectionAndRemovalDoNotRetainAnActiveOwner() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const a = makeSession("A")
        addSession(engine, a); engine.selectSession("A")
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        view.compose("A only", [])
        // An explicit scratch selection during a transient outage is not logout.
        engine.connected = false
        engine.selectSession("")
        compare(view.composer.editor.text, "")
        view.compose("scratch", [])
        engine.connected = true
        engine.sessionInventoryReady(engine.connectionEpoch)
        engine.selectSession("A")
        compare(view.composer.editor.text, "A only\nscratch")
        engine.sessions.clear(); engine.selectSession(""); engine.sessionRemoved("A")
        const replacement = makeSession("A")
        addSession(engine, replacement); engine.selectSession("A")
        compare(view.composer.editor.text, "")
        compare(view.currentDraft.attachments.length, 0)
        compare(a.sent.length, 0); compare(replacement.sent.length, 0)
    }

    function test_detachedDraftRetainsContentNotSubmissionAnswersOrGrants() {
        const a = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: a})
        const bytes = new Uint8Array([0, 255, 42]).buffer
        draft.append("keep this text", [{name: "local.bin", mime: "application/octet-stream", data: bytes}])
        draft.setOriginalPermission(0, true)
        verify(draft.attachments[0].originalGrant)
        draft.setAnswer("old-request", "question", {selected: [], custom: "old answer"})
        verify(draft.submit())
        draft.session = null
        verify(!draft.submitting)
        verify(!draft.attachments[0].originalGrant)
        verify(!draft.requestAnswers["old-request"])
        a.sendAccepted("retired-request")
        const replacement = makeSession("A")
        draft.session = replacement
        replacement.sendAccepted("unrelated-request")
        compare(draft.text, "keep this text")
        verify(draft.attachments[0].data === bytes)
        verify(!draft.attachments[0].originalGrant)
        verify(!draft.submitting)
        compare(a.sent.length, 1); compare(replacement.sent.length, 0)
    }

    function test_composeReplacesSelectedTextWithoutParsingMarkup() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const workspace = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        verify(workspace)
        workspace.compose("前缀旧内容后缀", [])
        workspace.composer.editor.select(2, 5)
        workspace.compose("<img src='https://example.invalid/tracker'>", [])
        compare(workspace.currentDraft.text, "前缀<img src='https://example.invalid/tracker'>后缀")
    }

    function test_selectedHostToolbarVisibleWithoutScrolling_data() {
        return [{tag: "740x520-csd-two-hosts", width: 740, height: 520},
                {tag: "default-client", width: 1180, height: 780},
                {tag: "larger-client", width: 1440, height: 900}]
    }
    function test_selectedHostToolbarVisibleWithoutScrolling(data) {
        const f = dockFixture(data.width, data.height, false)
        const workspace = f.workspace
        verifyDockControls(workspace) // Before any focus, keyboard, mouse or scroll action.
        const editor = workspace.composer.editor
        const send = findChild(workspace, "sendMessage"), plus = findChild(workspace, "addChatAttachment")
        verify(!send.enabled)
        mouseClick(send)
        compare(f.b.sent.length, 0)
        f.window.requestActivate()
        tryCompare(f.window, "active", true)
        editor.forceActiveFocus(Qt.OtherFocusReason)
        tryVerify(() => editor.activeFocus)
        keyClick(Qt.Key_Return, Qt.ControlModifier)
        compare(f.b.sent.length, 0)
        compare(editor.text, "")
        keyClick(Qt.Key_A)
        tryCompare(send, "enabled", true)
        keyClick(Qt.Key_Return, Qt.ShiftModifier)
        keyClick(Qt.Key_B)
        compare(editor.text, "a\nb")
        compare(f.b.sent.length, 0)
        verifyDockControls(workspace)
        mouseClick(plus)
        const paste = findChild(workspace, "pasteChatAttachment")
        tryVerify(() => paste.visible && paste.enabled)
        keyClick(Qt.Key_Escape)
        verifyDockControls(workspace)
        mouseClick(send)
        compare(f.b.sent.length, 1)
        compare(f.b.sent[0].text, "a\nb")
        verify(!send.enabled)
        verifyDockControls(workspace)
        mouseClick(send)
        compare(f.b.sent.length, 1)
        compare(f.a.sent.length, 0)
    }

    function test_shortHostKeepsToolbarWhileReadingAndEditing() {
        const f = dockFixture(740, 520, true)
        const workspace = f.workspace
        verifyDockControls(workspace)
        const editor = workspace.composer.editor, retained = workspace.currentDraft
        const send = findChild(workspace, "stopGeneration")
        verify(send.enabled)
        const original = "第一行保留光标\n" + Array(24).fill("长草稿仍可编辑，工具栏不能随着正文滚出窗口。").join("\n")
        f.window.requestActivate()
        workspace.compose(original, [])
        tryCompare(editor, "text", original)
        tryCompare(send, "enabled", true)
        compare(send.text, qsTranslate("ChatComposer", "停止"))
        verifyDockControls(workspace)
        keyClick(Qt.Key_Home, Qt.ControlModifier)
        keyClick(Qt.Key_Right)
        keyClick(Qt.Key_Right)
        keyClick(Qt.Key_Right, Qt.ShiftModifier)
        keyClick(Qt.Key_Right, Qt.ShiftModifier)
        compare(editor.selectedText, original.slice(2, 4))
        for (const size of [{width: 1180, height: 780}, {width: 1440, height: 900}, {width: 740, height: 520}]) {
            f.window.clientTestWidth = size.width
            f.window.clientTestHeight = size.height
            tryCompare(workspace, "width", size.width)
            verifyDockControls(workspace)
            compare(workspace.composer.editor, editor)
            compare(editor.selectedText, original.slice(2, 4))
            compare(workspace.currentDraft, retained)
        }
        const list = findChild(workspace, "chatTranscript")
        verify(list && list.height > 0)
        const toolbarBefore = sceneRect(send)
        const spot = browseBack(list) // A real wheel gesture over the transcript, not contentY assignment.
        verifyDockControls(workspace)
        compare(sceneRect(send), toolbarBefore)
        compare(editor.selectedText, original.slice(2, 4))
        for (const key of [Qt.Key_End, Qt.Key_Home, Qt.Key_End]) {
            keyClick(key, Qt.ControlModifier)
            tryCompare(editor, "cursorPosition", key === Qt.Key_Home ? 0 : editor.length)
            tryVerify(() => whollyVisible(workspace, editor, editor.cursorRectangle))
            verifyDockControls(workspace)
        }
        keyClick(Qt.Key_Return, Qt.ShiftModifier)
        keyClick(Qt.Key_X)
        const edited = original + "\nx"
        compare(retained.text, edited)
        compare(f.b.sent.length, 0)
        f.engine.selectSession(f.a.sessionId)
        tryCompare(editor, "text", "")
        verifyDockControls(workspace)
        verify(!send.enabled)
        keyClick(Qt.Key_A)
        compare(workspace.currentDraft.text, "a")
        f.engine.selectSession(f.b.sessionId)
        tryCompare(editor, "text", edited)
        compare(workspace.composer.editor, editor)
        compare(workspace.currentDraft, retained)
        tryVerify(() => sameReadingSpot(findChild(workspace, "chatTranscript"), spot))
        verifyDockControls(workspace)
        verify(send.enabled)
        compare(f.a.sent.length + f.b.sent.length, 0)
    }

    function test_firstPromptWaitsForHomeModel_data() {
        return ["confirmed", "edited", "wrong-provider", "resync"].map(tag => ({tag}))
    }
    function test_firstPromptWaitsForHomeModel(data) {
        const engine = createTemporaryObject(engineFactory, testCase)
        engine.homeModel = {provider: "alpha", model: "shared"}
        engine.availableModels = [{provider: "alpha", id: "shared"},
            {provider: "beta", id: "shared", reasoning: {efforts: [{id: "high", name: "高"}]}}]
        const view = createView(workspaceFactory, {engine, extensions: noExtensions})
        const model = findChild(view, "composerModel"), effort = findChild(view, "composerReasoning")
        tryCompare(model, "currentIndex", 0)
        for (const picker of [model, effort]) {
            tryVerify(() => picker.visible && picker.enabled)
            mouseClick(picker)
            tryCompare(picker.popup, "opened", true)
            keyClick(Qt.Key_End); keyClick(Qt.Key_Return)
            tryCompare(picker, "currentIndex", 1)
        }
        compare(engine.createRequests, 0)
        view.compose("first", [])
        view.composer.createRequested()
        const created = makeSession("new")
        addSession(engine, created)
        engine.sessionCreated("create-1", created)
        tryCompare(created, "changingModel", true)
        compare(created.pendingModel, {provider: "beta", model: "shared", reasoningEffort: "high"})
        compare(created.sent.length, 0)
        if (data.tag === "edited") view.currentDraft.text += " edited"
        if (data.tag === "resync") created.ready = false
        created.model = Object.assign({}, created.pendingModel, {provider: data.tag === "wrong-provider" ? "alpha" : "beta"})
        created.changingModel = false
        created.ready = true
        tryCompare(view, "homeSend", null)
        compare(created.sent.length, data.tag === "confirmed" ? 1 : 0)
        compare(view.currentDraft.text, data.tag === "edited" ? "first edited" : "first")
    }

    function test_homeCreationOwnsOnlyItsOriginalDraft_data() {
        return ["ready", "delayed-ready", "edited-before-create", "edited-before-ready", "other-session",
                "other-host-and-back", "new-epoch", "failed", "other-workspace"].map(tag => ({tag: tag}))
    }
    function test_homeCreationOwnsOnlyItsOriginalDraft(data) {
        const engine = createTemporaryObject(engineFactory, testCase)
        const created = makeSession("new"), other = makeSession("other")
        addSession(engine, other)
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions, reduceMotion: true})
        const editor = view.composer.editor, original = view.currentDraft
        view.compose("only for the created session", [])
        view.composer.createRequested()
        view.composer.createRequested()
        compare(engine.createRequests, 1)
        engine.sessionCreated("foreign-receipt", other)
        compare(engine.selectedSession, null)
        switch (data.tag) {
        case "edited-before-create": original.text += " edited"; break
        case "edited-before-ready": case "delayed-ready": created.ready = false; break
        case "other-session": engine.selectSession(other.sessionId); break
        case "other-host-and-back": view.enabled = false; view.enabled = true; break
        case "new-epoch": ++engine.connectionEpoch; break
        case "failed": engine.sessionCreateFailed("create-1", "declined"); break
        case "other-workspace": engine.selectedWorkspaceId = "elsewhere"; break
        }
        addSession(engine, created)
        engine.sessionCreated("create-1", created)
        engine.sessionCreated("create-1", created)
        if (!created.ready) {
            compare(created.sent.length, 0)
            if (data.tag === "edited-before-ready") view.currentDraft.text += " edited"
            created.ready = true
        }
        const success = data.tag === "ready" || data.tag === "delayed-ready"
        if (success) tryCompare(created, "sending", true)
        wait(0)
        compare(created.sent.length, success ? 1 : 0)
        compare(other.sent.length, 0)
        compare(view.composer.editor, editor)
        if (success) {
            compare(created.sent[0].text, "only for the created session")
            compare(view.currentDraft.text, created.sent[0].text)
            created.sendAccepted(created.sent[0].requestId)
            compare(view.currentDraft.text, "")
        } else if (data.tag === "edited-before-ready") {
            compare(view.currentDraft.text, "only for the created session edited")
        } else {
            compare(original.text, "only for the created session" + (data.tag === "edited-before-create" ? " edited" : ""))
            if (data.tag === "other-session") compare(view.currentDraft.text, "")
        }
    }

    function test_homePermissionReviewClosesOnRevisionChange() {
        const engine = createTemporaryObject(engineFactory, testCase)
        engine.homePermission = {currentValue: "workspace-write", revision: 7, epoch: engine.connectionEpoch,
                                 writable: true, options: [{value: "read-only", name: "read-only"},
                                                          {value: "workspace-write", name: "workspace-write"}]}
        const view = createView(workspaceFactory, {engine, extensions: noExtensions})
        const picker = findChild(view, "composerPermission")
        tryVerify(() => picker.visible && picker.enabled && picker.currentIndex === 1)
        mouseClick(picker)
        tryCompare(picker.popup, "opened", true)
        keyClick(Qt.Key_Home); keyClick(Qt.Key_Return)
        tryVerify(() => view.composer.permissionDecision !== null)
        engine.homePermission = Object.assign({}, engine.homePermission, {revision: 8})
        tryCompare(view.composer, "permissionDecision", null)
        compare(engine.defaultWrites, [])
        compare(engine.createRequests, 0)
        engine.connected = false
        tryCompare(picker, "enabled", false)
    }

    function test_welcomeCentersPortraitOrChatMark() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const view = createView(workspaceFactory, {engine, extensions: noExtensions})
        const area = findChild(view, "chatBodyViewport")
        const portrait = findChild(view, "welcomeAvatar")
        const heading = findChild(view, "welcomeHeading")
        verify(area && portrait && heading)
        // Generated square test image, not a bundled or substitute mascot.
        const image = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEUlEQVR4nGOQSNiCFTEMLQkAJ3tLAe0VGooAAAAASUVORK5CYII="
        try {
            for (const available of [false, true, false]) {
                noExtensions.xiaoaiHeroAvatar = available ? image : ""
                tryCompare(portrait, "status", Image.Ready)
                compare(portrait.visible, true)
                compare(portrait.source.toString(), available ? image : "qrc:/app/chat-mark.svg")
                for (const width of [900, 1180]) {
                    view.width = width
                    tryVerify(() => {
                        const textLeft = heading.mapToItem(area, 0, 0).x
                        const left = portrait.mapToItem(area, 0, 0).x
                        const right = textLeft + heading.contentWidth
                        return Math.abs((left + right) / 2 - area.contentWidth / 2) <= 1
                            && portrait.width === 34 && portrait.height === 34
                            && Math.abs(textLeft - left - portrait.width - 10) <= 1
                    })
                }
            }
        } finally {
            noExtensions.xiaoaiHeroAvatar = ""
        }
    }

    function test_emptyWorkspaceCentersDraftWithoutReplacingItsEditor() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const session = makeSession("centered")
        addSession(engine, session)
        const workspace = createView(workspaceFactory, {engine: engine, extensions: noExtensions, reduceMotion: true})
        verify(workspace)
        workspace.compose("保留草稿与光标", [])
        const editor = workspace.composer.editor
        editor.select(2, 4)
        const hero = findChild(workspace, "chatWelcomeHero")
        const area = findChild(workspace, "chatBodyViewport")
        verify(hero && area)
        for (const size of [{width: 1080, height: 780}, {width: 640, height: 640}]) {
            workspace.width = size.width
            workspace.height = size.height
            tryVerify(() => {
                const top = hero.mapToItem(area, 0, 0)
                const bottom = workspace.composer.mapToItem(area, 0, workspace.composer.height)
                return top.y >= 0 && bottom.y <= area.height + 1
                       && Math.abs((top.y + bottom.y) / 2 - area.height / 2) <= 1
                       && Math.abs(hero.x + hero.width / 2 - area.width / 2) <= 1
            })
            compare(workspace.composer.editor, editor)
            compare(editor.selectedText, "草稿")
        }
        const longDraft = "保留草稿与光标\n" + Array(24).fill("长草稿仍可编辑，附件和创建会话按钮必须能滚动到。").join("\n")
        const originals = Array.from({length: 8}, (_, index) => ({
            name: "原图-" + index + ".png", mime: "image/png",
            data: new Uint8Array([0, 255, index, 128]).buffer
        }))
        workspace.currentDraft.text = longDraft
        workspace.currentDraft.appendAttachments(originals)
        const send = findChild(workspace, "sendMessage")
        if (area.contentHeight > area.height) mouseWheel(area, 1, area.height / 2, 0, -1920)
        tryVerify(() => {
            const top = send.mapToItem(area, 0, 0)
            const bottom = send.mapToItem(area, send.width, send.height)
            return !area.moving && top.x >= 0 && top.y >= 0
                   && bottom.x <= area.width && bottom.y <= area.height
        })
        mouseClick(send)
        compare(engine.createRequests, 1)
        compare(engine.selectedSession, null)
        compare(session.sent.length, 0)
        compare(workspace.currentDraft.text, longDraft)
        compare(workspace.currentDraft.attachments.length, originals.length)
        for (let i = 0; i < originals.length; ++i)
            verify(workspace.currentDraft.attachments[i].data === originals[i].data)
        engine.sessionCreated("create-1", session)
        tryVerify(() => !hero.visible && findChild(workspace, "chatTranscript") !== null)
        verifyDockControls(workspace)
        compare(workspace.composer.editor, editor)
        compare(workspace.currentDraft.text, longDraft)
        compare(workspace.currentDraft.attachments.length, originals.length)
        for (let i = 0; i < originals.length; ++i)
            verify(workspace.currentDraft.attachments[i].data === originals[i].data)
        compare(session.sent.length, 1)
        compare(session.sent[0].text, longDraft)
        compare(session.sent[0].attachments.length, originals.length)
        for (let i = 0; i < originals.length; ++i)
            verify(session.sent[0].attachments[i].data === originals[i].data)
    }

    function test_deleteConfirmationFreezesIdsAndAuthority() {
        const engine = createTemporaryObject(engineFactory, testCase)
        for (const id of ["A", "B", "C"]) addSession(engine, makeSession(id))
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const nav = findChild(view, "chatNavigation"), dialog = findChild(view, "chatActionDialog")
        const confirm = findChild(dialog, "confirmChatAction"), cancel = findChild(dialog, "cancelChatAction")
        const ids = ["A", "C"]
        nav.deleteRequested(ids); tryCompare(dialog, "visible", true)
        tryVerify(() => dialog.active && cancel.activeFocus)
        keyClick(Qt.Key_Space); tryCompare(dialog, "visible", false)
        compare(engine.deleteBatches, [])
        nav.deleteRequested(ids); tryCompare(dialog, "visible", true)
        tryVerify(() => dialog.active && cancel.activeFocus)
        engine.connectionEpoch++
        tryCompare(confirm, "enabled", false); keyClick(Qt.Key_Escape); tryCompare(dialog, "visible", false)
        compare(engine.deleteBatches, [])
        nav.deleteRequested(ids); tryCompare(dialog, "visible", true)
        ids.splice(0, 2, "B")
        tryVerify(() => dialog.active && cancel.activeFocus)
        keyClick(Qt.Key_Tab); tryVerify(() => confirm.activeFocus)
        keyClick(Qt.Key_Space); tryCompare(dialog, "visible", false)
        compare(engine.deleteBatches, [{ids: ["A", "C"], epoch: engine.connectionEpoch}])
        engine.deletionSupported = false
        nav.multiSelect = true; nav.toggleSelection("B")
        compare(findChild(nav, "deleteSelectedSessions").enabled, false)
        nav.deleteRequested(["B"]); compare(dialog.visible, false)
    }

    function test_deletionResultsRemainReadableAndScoped_data() {
        return [{tag: "light", dark: false}, {tag: "dark", dark: true}]
    }

    function test_deletionResultsRemainReadableAndScoped(data) {
        dockThemeBefore = {dark: GX.GxdeTheme.isDark, system: GX.GxdeTheme.followSystem}
        GX.GxdeTheme.followSystem = false
        GX.GxdeTheme.isDark = data.dark
        const engine = createTemporaryObject(engineFactory, testCase)
        for (const id of ["A", "B", "guard"]) addSession(engine, makeSession(id))
        const title = "<b>同名会话</b>"
        const results = [
            {sessionId: "A", title: title, state: "deleted", code: "", message: "主机已确认永久删除此会话。"},
            {sessionId: "B", title: title, state: "refused", code: "session-active", message: "session-active: 会话运行中"}
        ]
        for (let i = 0; i < 12; ++i)
            results.push({sessionId: "selected-" + i, title: title, state: "unconfirmed", code: "", message: "结果未确认；请刷新核对。"})
        engine.deletionResults = results
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const nav = findChild(view, "chatNavigation")
        const open = findChild(nav, "sessionDeletionResultsButton")
        verify(!nav.listToolsOpen && !nav.multiSelect)
        tryCompare(open, "visible", true)
        mouseClick(open)
        const dialog = findChild(view, "sessionDeletionResultsDialog")
        const close = findChild(dialog, "closeDeletionResults")
        tryVerify(() => dialog.visible && dialog.active && close.activeFocus)
        const list = findChild(dialog, "sessionDeletionOutcomeList")
        list.forceLayout()
        tryVerify(() => list.itemAtIndex(0) !== null && list.itemAtIndex(1) !== null)
        const removed = list.itemAtIndex(0), refused = list.itemAtIndex(1)
        compare(findChild(removed, "deletionResultTitle").text, title)
        compare(findChild(removed, "deletionResultTitle").textFormat, Text.PlainText)
        compare(findChild(removed, "deletionResultSessionId").text, "A")
        compare(findChild(refused, "deletionResultSessionId").text, "B")
        verify(findChild(refused, "deletionResultState").text.includes("运行中"))
        verify(removed.Accessible.name.includes("A") && refused.Accessible.name.includes("B"))
        verify(refused.Accessible.description.includes("session-active"))
        removed.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_End)
        tryCompare(list, "currentIndex", results.length - 1)
        verify(list.contentY > 0)
        verify(list.currentItem.activeFocus)
        compare(findChild(list.currentItem, "deletionResultState").text, "结果未确认")
        verify(list.currentItem.Accessible.description.startsWith("结果未确认 · "))
        keyClick(Qt.Key_Home)
        tryCompare(list, "currentIndex", 0)
        keyClick(Qt.Key_Escape)
        tryCompare(dialog, "visible", false)
        tryVerify(() => open.activeFocus)
        mouseClick(open)
        tryCompare(dialog, "visible", true)
        engine.deletionResults = []
        engine.connectionEpoch++
        tryCompare(dialog, "visible", false)
        tryCompare(open, "visible", false)
        compare(engine.deleteBatches, [])
        compare(engine.sessions.get(2).sessionId, "guard")
    }

    function test_renameReturnsToCurrentSessionControl_data() {
        return [{tag: "reordered"}, {tag: "reordered-confirm"}, {tag: "removed"}, {tag: "collapsed"}]
    }

    function test_renameReturnsToCurrentSessionControl(data) {
        const engine = createTemporaryObject(engineFactory, testCase)
        for (const id of ["A", "B"]) {
            const session = makeSession(id)
            session.title = "同名会话"
            addSession(engine, session, "group")
        }
        const view = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const nav = findChild(view, "chatNavigation"), dialog = findChild(view, "chatActionDialog")
        tryVerify(() => findChild(nav, "sessionActions_B") !== null)
        const opener = findChild(nav, "sessionActions_B")
        opener.forceActiveFocus(Qt.TabFocusReason)
        nav.actionOpener = opener
        nav.renameRequested("B", "同名会话")
        const field = findChild(dialog, "chatActionName")
        tryVerify(() => field.activeFocus)
        field.text = "只属于 B 的草稿"
        if (data.tag === "removed") {
            engine.sessions.remove(1)
            tryCompare(nav, "visible", true)
            tryVerify(() => nav.visibleIndex("B") === -1)
        } else if (data.tag === "collapsed") {
            view.width = 550
            tryCompare(nav, "visible", false)
        } else {
            engine.sessions.setProperty(1, "manualRank", -1)
            tryVerify(() => nav.visibleIndex("B") === 0)
        }
        compare(field.text, "只属于 B 的草稿")
        const confirm = data.tag === "reordered-confirm"
        if (confirm) mouseClick(findChild(dialog, "confirmChatAction"))
        else {
            // Quick Test sends keys to the active native window, not just its focused item.
            tryVerify(() => dialog.active && field.activeFocus)
            keyClick(Qt.Key_Escape)
        }
        tryCompare(dialog, "visible", false)
        const destination = data.tag === "removed" ? "sessionSearch"
                            : data.tag === "collapsed" ? "toggleChatNavigation" : "sessionActions_B"
        tryVerify(() => findChild(view, destination).activeFocus)
        compare(engine.renames, confirm ? [{id: "B", title: "只属于 B 的草稿"}] : [])
        if (data.tag.startsWith("reordered")) {
            verify(findChild(view, destination).visible)
            keyClick(Qt.Key_Space)
            keyClick(Qt.Key_Down)
            keyClick(Qt.Key_Return)
            tryVerify(() => dialog.visible && dialog.active && field.activeFocus)
            compare(dialog.values.sessionId, "B")
            keyClick(Qt.Key_Escape)
            tryCompare(dialog, "visible", false)
            compare(engine.renames.length, confirm ? 1 : 0)
        }
    }

    function test_nativeActionEscapeReturnsFocusAndPreservesOriginalDraft() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const workspace = createView(workspaceFactory, {engine: engine, extensions: noExtensions, reduceMotion: true})
        verify(workspace)
        const bytes = new Uint8Array([0, 255, 128, 10]).buffer
        workspace.compose("未发送的草稿", [{name: "原图.png", mime: "image/png", data: bytes}])
        const draft = workspace.currentDraft
        const opener = findChild(workspace, "newSessionSidebarButton")
        opener.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        const dialog = findChild(workspace, "chatActionDialog")
        verify(dialog)
        tryCompare(dialog, "visible", true)
        compare(dialog.transientParent, workspace.Window.window)
        compare(dialog.modality, Qt.WindowModal)
        const path = findChild(dialog, "chatActionPath")
        compare(path.Window.window, dialog)
        verify(path.Window.window !== workspace.Window.window)
        tryVerify(() => dialog.active && path.activeFocus)
        keyClick(Qt.Key_Escape)
        tryCompare(dialog, "visible", false)
        tryVerify(() => opener.activeFocus)
        compare(workspace.currentDraft, draft)
        compare(draft.text, "未发送的草稿")
        verify(draft.attachments[0].data === bytes)
        compare(engine.selectedSessionId, "")
    }

    function test_continuedQuestionsUseRetainedAnswersAndGuardSessionIdentity() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "continued:opaque-id", sessionId: "A", kind: "question", state: "pending",
                         continued: true, timed: true, remainingMs: 0,
                         questions: [{id: "q", question: "补充说明", options: [], multiSelect: false}]}
        draft.setAnswer(request.eventId, "q", {selected: [], custom: "保留的回答"})
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        verify(card)
        verify(card.replyEnabled)
        verify(card.allAnswered)
        verify(card.submitAnswers())
        compare(session.replies[0], {eventId: request.eventId, answers: [{id: "q", selected: [], custom: "保留的回答"}]})
        card.request = Object.assign({}, request, {sessionId: "B"})
        verify(!card.submitAnswers())
        compare(session.replies.length, 1)
    }

    function test_navigationFiltersGroupsAndKeepsSelectionByIdentity() {
        const engine = createTemporaryObject(engineFactory, testCase)
        engine.workspaces = [{workspaceId: "code", title: "代码", path: "/work/code", sessionIds: ["A", "C"], orderRevision: "code-first"},
                             {workspaceId: "notes", title: "笔记", path: "/work/notes", sessionIds: ["B"], orderRevision: "notes-first"}]
        const a = makeSession("A")
        const b = makeSession("B")
        const c = makeSession("C")
        a.title = "修复代码"
        b.title = "整理笔记"
        c.title = "旧代码"
        addSession(engine, a, "code")
        addSession(engine, b, "notes")
        addSession(engine, c, "code", true)
        const nav = createView(navigationFactory, {engine: engine, extensions: noExtensions})
        verify(nav)
        const list = findChild(nav, "sessionList")
        tryCompare(list, "count", 2)
        nav.toggleSelection("A")
        nav.toggleSelection("B")
        engine.selectedWorkspaceId = "code"
        tryCompare(list, "count", 1)
        compare(nav.selectedIds, ["A", "B"])
        nav.showArchived = true
        tryCompare(list, "count", 2)
        const search = findChild(nav, "sessionSearch")
        search.text = "修复"
        tryCompare(list, "count", 1)
        nav.toggleSelection("A")
        compare(nav.selectedIds, ["B"])
    }

    function test_navigationTracksLiveFilterAndSortRoles() {
        const f = orderFixture()
        f.nav.toggleSelection("B")
        f.nav.toggleSelection("X")
        f.engine.sessions.setProperty(orderModelIndex(f, "D"), "manualRank", -1)
        tryVerify(() => orderIds(f).join(",") === "D,A,B,C,X")
        f.engine.sessions.setProperty(orderModelIndex(f, "C"), "workspaceId", "zz")
        tryVerify(() => orderIds(f).join(",") === "D,A,B,X,C")

        const search = findChild(f.nav, "sessionSearch")
        search.text = " \ufeff\t\n\ufeff "
        tryVerify(() => orderIds(f).join(",") === "D,A,B,X,C")
        verify(f.nav.orderAllowed)
        search.text = "\ufeff \t rÉSUMÉ \n \ufeff"
        tryCompare(f.list, "count", 0)
        f.engine.sessions.setProperty(orderModelIndex(f, "B"), "title", "Résumé du travail")
        tryVerify(() => orderIds(f).join(",") === "B")
        f.engine.sessions.setProperty(orderModelIndex(f, "X"), "cwd", "/work/RÉSUMÉ")
        tryVerify(() => orderIds(f).join(",") === "B,X")
        f.engine.sessions.setProperty(orderModelIndex(f, "B"), "title", "Autre titre")
        tryVerify(() => orderIds(f).join(",") === "X")
        f.engine.sessions.setProperty(orderModelIndex(f, "X"), "cwd", "/work/other")
        tryCompare(f.list, "count", 0)

        search.text = ""
        f.engine.selectedWorkspaceId = "w"
        tryVerify(() => orderIds(f).join(",") === "D,A,B")
        f.engine.sessions.setProperty(orderModelIndex(f, "B"), "archived", true)
        tryVerify(() => orderIds(f).join(",") === "D,A")
        f.nav.showArchived = true
        tryVerify(() => orderIds(f).join(",") === "D,A,B")
        f.engine.sessions.setProperty(orderModelIndex(f, "B"), "archived", false)
        f.nav.showArchived = false
        tryVerify(() => orderIds(f).join(",") === "D,A,B")
        f.engine.sessions.setProperty(orderModelIndex(f, "B"), "workspaceId", "z")
        tryVerify(() => orderIds(f).join(",") === "D,A")
        f.engine.selectedWorkspaceId = "z"
        tryVerify(() => orderIds(f).join(",") === "X,B")
        compare(f.engine.selectedSessionId, "B")
        verify(orderItem(f, "B").highlighted)
        compare(f.nav.selectedIds, ["B", "X"])
    }

    function test_navigationTracksLateRowsAndReplacementModels() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const nav = createView(navigationFactory, {engine: engine, extensions: noExtensions})
        verify(nav)
        const list = findChild(nav, "sessionList")
        const f = {engine: engine, nav: nav, list: list}
        tryCompare(list, "count", 0)
        const a = makeSession("A")
        const b = makeSession("B")
        b.title = "Beta"
        addSession(engine, b, "w", false, 1)
        addSession(engine, a, "w", false, 0)
        tryVerify(() => orderIds(f).join(",") === "A,B")
        engine.selectSession("B")
        nav.toggleSelection("B")
        engine.selectedWorkspaceId = "w"
        findChild(nav, "sessionSearch").text = " beta "
        tryVerify(() => orderIds(f).join(",") === "B")

        const original = engine.sessions
        const replacement = createTemporaryObject(engineFactory, testCase)
        // Introduce the roles in a different order in the new ListModel.
        replacement.sessions.append({cwd: "/work/BETA", manualRank: 4, archived: false,
            pinRank: 2147483647, pinned: false, pinnable: true,
            workspaceId: "w", title: "Replacement", sessionId: "B", session: b,
            running: false, unread: true, status: "idle", orderMovable: true})
        addSession(replacement, a, "z", false, 0)
        engine.sessions = replacement.sessions
        tryVerify(() => orderIds(f).join(",") === "B" && orderItem(f, "B").title === "Replacement")
        compare(orderItem(f, "B").unread, true)
        original.setProperty(0, "archived", true)
        compare(orderIds(f), ["B"])
        replacement.sessions.clear()
        tryCompare(list, "count", 0)
        addSession(replacement, b, "w", false, 0)
        tryVerify(() => orderIds(f).join(",") === "B")
        // ChatEngine.sessions is always a QAbstractItemModel, including when empty.
        const empty = createTemporaryObject(engineFactory, testCase)
        engine.sessions = empty.sessions
        tryCompare(list, "count", 0)
        addSession(empty, a, "w", false, 0)
        tryCompare(list, "count", 0)
        addSession(empty, b, "w", false, 1)
        tryVerify(() => orderIds(f).join(",") === "B")
        engine.sessions = replacement.sessions
        tryVerify(() => orderIds(f).join(",") === "B")
        compare(engine.selectedSessionId, "B")
        verify(orderItem(f, "B").highlighted)
        compare(nav.selectedIds, ["B"])
    }

    function test_navigationPinsStaySeparateFromWorkspaceOrder() {
        const f = orderFixture(), model = f.engine.sessions
        function applyPin(id, rank) {
            const row = orderModelIndex(f, id)
            model.setProperty(row, "pinRank", rank)
            model.setProperty(row, "pinned", rank !== 2147483647)
        }
        model.setProperty(orderModelIndex(f, "C"), "title", "同名会话")
        model.setProperty(orderModelIndex(f, "X"), "title", "同名会话")
        applyPin("X", 0)
        applyPin("C", 1)
        tryVerify(() => orderIds(f).join(",") === "X,C,A,B,D")
        verify(orderItem(f, "C").Accessible.description.includes("已置顶"))
        verify(!orderItem(f, "C").orderGrip.visible)
        const manual = ["D", "A", "C", "B"]
        manual.forEach((id, rank) => model.setProperty(orderModelIndex(f, id), "manualRank", rank))
        tryVerify(() => orderIds(f).join(",") === "X,C,D,A,B")
        applyPin("C", 2147483647)
        tryVerify(() => orderIds(f).join(",") === "X,D,A,C,B")
        verify(!orderItem(f, "C").Accessible.description.includes("已置顶"))
        f.engine.selectedWorkspaceId = "w"
        tryVerify(() => orderIds(f).join(",") === manual.join(","))
        compare(f.engine.selectedSessionId, "B")
        compare(f.engine.pinRequests, [])
        compare(f.engine.orderMoves, [])
    }

    function openSessionAction(f, id, name) {
        const row = orderItem(f, id)
        row.forceActiveFocus(Qt.TabFocusReason)
        row.actionButton.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        const item = findChild(f.nav, name)
        verify(item)
        tryVerify(() => item.menu.opened)
        return item
    }

    function test_openPinMenuCannotInvertNewHostState_data() {
        return [{tag: "first-row", id: "A", pinned: false},
                {tag: "pin-moves-row", id: "D", pinned: false},
                {tag: "unpin-moves-row", id: "D", pinned: true},
                {tag: "cancel-after-pin", id: "D", pinned: false, cancel: true}]
    }
    function test_openPinMenuCannotInvertNewHostState(data) {
        const f = orderFixture()
        function publish(pinned) {
            f.engine.sessions.set(orderModelIndex(f, data.id), {
                pinRank: pinned ? 0 : 2147483647, pinned: pinned, orderMovable: !pinned
            })
            tryVerify(() => orderIds(f).join(",") === (pinned && data.id === "D" ? "D,A,B,C,X" : "A,B,C,D,X"))
        }
        if (data.pinned) publish(true)
        const original = openSessionAction(f, data.id, "sessionPinAction")
        const label = data.pinned ? "取消置顶" : "置顶会话"
        compare(original.text, label)
        verify(original.enabled)
        publish(!data.pinned)
        tryCompare(original, "enabled", false)
        verify(original.menu.opened)
        compare(original.text, label)
        if (!data.cancel) mouseClick(original)
        compare(f.engine.pinRequests, [])
        keyClick(Qt.Key_Escape)
        tryVerify(() => !original.menu.opened)
        tryVerify(() => findChild(f.nav, "sessionActions_" + data.id).activeFocus)
        compare(f.engine.pinRequests, [])
        compare(f.engine.selectedSessionId, "B")
        if (data.cancel) return
        const fresh = openSessionAction(f, data.id, "sessionPinAction")
        compare(fresh.text, data.pinned ? "置顶会话" : "取消置顶")
        verify(fresh.enabled)
        mouseClick(fresh)
        compare(f.engine.pinRequests, [{id: data.id, pinned: data.pinned}])
        compare(f.engine.selectedSessionId, "B")
    }

    function orderFixture() {
        const engine = createTemporaryObject(engineFactory, testCase)
        engine.workspaces = [{workspaceId: "w", title: "工作区", sessionIds: ["A", "B", "C", "D"], orderRevision: "opaque:first"},
                             {workspaceId: "z", title: "另一个工作区", sessionIds: ["X"], orderRevision: "foreign:first"}]
        const sessions = {}
        for (const id of ["D", "B", "A", "C", "X"]) {
            sessions[id] = makeSession(id)
            sessions[id].workspaceId = id === "X" ? "z" : "w"
            addSession(engine, sessions[id], sessions[id].workspaceId, false, id === "X" ? 0 : ["A", "B", "C", "D"].indexOf(id))
        }
        engine.selectSession("B")
        const nav = createView(navigationFactory, {engine: engine, extensions: noExtensions})
        verify(nav)
        const list = findChild(nav, "sessionList")
        const fixture = {engine: engine, nav: nav, list: list, sessions: sessions}
        tryVerify(() => orderIds(fixture).join(",") === "A,B,C,D,X")
        return fixture
    }
    function orderIds(fixture) {
        const ids = []
        for (let i = 0; i < fixture.list.count; ++i) {
            const item = fixture.list.itemAtIndex(i)
            ids.push(item ? item.sessionId : "")
        }
        return ids
    }
    function orderItem(fixture, id) {
        let item = null
        tryVerify(() => {
            for (let i = 0; i < fixture.list.count; ++i) {
                const candidate = fixture.list.itemAtIndex(i)
                if (candidate && candidate.sessionId === id) {
                    item = candidate
                    return true
                }
            }
            return false
        })
        return item
    }
    function orderModelIndex(fixture, id) {
        for (let i = 0; i < fixture.engine.sessions.count; ++i)
            if (fixture.engine.sessions.get(i).sessionId === id) return i
        fail("Missing source row " + id)
        return -1
    }
    function pressOrderGrip(fixture, id) {
        const grip = findChild(orderItem(fixture, id), "sessionOrderGrip-" + id)
        verify(grip && grip.enabled)
        const point = grip.mapToItem(fixture.list, grip.width / 2, grip.height / 2)
        mousePress(fixture.list, point.x, point.y, Qt.LeftButton)
    }
    function orderPoint(fixture, id, fraction) {
        const item = orderItem(fixture, id)
        return item.mapToItem(fixture.list, item.width / 2, item.height * fraction)
    }
    function releaseOrder(fixture, point) {
        mouseMove(fixture.list, point.x, point.y, 20)
        mouseRelease(fixture.list, point.x, point.y, Qt.LeftButton)
    }
    function replaceOrder(fixture, ids, revision) {
        fixture.engine.workspaces = [{workspaceId: "w", title: "工作区", sessionIds: ids, orderRevision: revision},
                                     {workspaceId: "z", title: "另一个工作区", sessionIds: ["X"], orderRevision: "foreign:first"}]
        // A follow refresh can destroy every delegate while the button is held.
        fixture.engine.sessions.clear()
        for (let i = ids.length - 1; i >= 0; --i)
            addSession(fixture.engine, fixture.sessions[ids[i]], "w", false, i)
        addSession(fixture.engine, fixture.sessions.X, "z", false, 0)
        tryVerify(() => orderIds(fixture).join(",") === ids.concat(["X"]).join(","))
    }
    function test_sessionMenuMovesWithinVisibleGroup_data() {
        return [{tag: "up", id: "D", direction: "Up", before: "C"},
                {tag: "down", id: "A", direction: "Down", before: "C"},
                {tag: "down-to-group-end", id: "C", direction: "Down", before: ""},
                {tag: "past-pin", id: "A", direction: "Down", before: "D", pin: true}]
    }
    function test_sessionMenuMovesWithinVisibleGroup(data) {
        const f = orderFixture()
        if (data.pin) {
            f.engine.sessions.set(orderModelIndex(f, "B"), {pinRank: 0, pinned: true, orderMovable: false})
            tryVerify(() => orderIds(f).join(",") === "B,A,C,D,X")
        }
        const initial = orderIds(f)
        const action = openSessionAction(f, data.id, "sessionMove" + data.direction + "Action")
        verify(action.enabled)
        for (let i = 0; i < action.menu.count && !action.highlighted; ++i) keyClick(Qt.Key_Down)
        verify(action.highlighted)
        keyClick(Qt.Key_Return)
        tryVerify(() => !action.menu.opened)
        compare(f.engine.orderMoves, [{workspaceId: "w", sessionId: data.id, beforeSessionId: data.before,
                                      observedOrder: ["A", "B", "C", "D"], observedEpoch: 1, expectedOrderRevision: "opaque:first"}])
        compare(orderIds(f), initial)
        compare(f.engine.selectedSessionId, "B")
        tryVerify(() => orderItem(f, data.id).actionButton.activeFocus)
    }
    function test_sessionMenuConflictNamesMovedRow_data() {
        return [{tag: "titled", title: "榆树", expected: "榆树"},
                {tag: "empty", title: "", expected: "未命名会话"},
                {tag: "id-only", title: "D", expected: "未命名会话"}]
    }
    function test_sessionMenuConflictNamesMovedRow(data) {
        const f = orderFixture()
        f.engine.sessions.setProperty(orderModelIndex(f, "D"), "title", data.title)
        const action = openSessionAction(f, "D", "sessionMoveUpAction")
        mouseClick(action)
        tryVerify(() => !action.menu.opened)
        compare(f.engine.orderMoves.length, 1)
        compare(f.engine.orderMoves[0].sessionId, "D")
        f.engine.sessionOrderFailed("D", "workspace/order-conflict: source D")
        const error = findChild(f.nav, "sessionOrderError")
        tryVerify(() => error.visible)
        compare(error.text, "「" + data.expected + "」的顺序已更新，请重新打开会话操作菜单。")
        compare(f.engine.selectedSessionId, "B")
    }
    function test_sessionMenuFocusFollowsOrderFeed_data() {
        return [{tag: "still-on-button"}, {tag: "left-list", leave: true}]
    }
    function test_sessionMenuFocusFollowsOrderFeed(data) {
        const f = orderFixture()
        const item = openSessionAction(f, "C", "sessionMoveUpAction")
        mouseClick(item)
        tryVerify(() => orderItem(f, "C").actionButton.activeFocus)
        if (data.leave) f.nav.focusSearch()
        const search = findChild(f.nav, "sessionSearch")
        if (data.leave) tryVerify(() => search.activeFocus)
        const ids = ["A", "C", "B", "D"]
        f.engine.workspaces = [{workspaceId: "w", sessionIds: ids, orderRevision: "opaque:moved"}]
        ids.forEach((id, rank) => f.engine.sessions.setProperty(orderModelIndex(f, id), "manualRank", rank))
        tryVerify(() => orderIds(f).join(",") === "A,C,B,D,X")
        waitForRendering(f.list)
        tryVerify(() => data.leave ? search.activeFocus : orderItem(f, "C").actionButton.activeFocus)
        compare(f.engine.selectedSessionId, "B")
        compare(f.engine.orderMoves.length, 1)
    }
    function test_sessionMenuRejectsInvalidMoves_data() {
        return [{tag: "first", id: "A", up: true}, {tag: "last", id: "D"}, {tag: "single", id: "X"},
                {tag: "revision", id: "B"}, {tag: "neighbor-pinned", id: "B"}, {tag: "cancel", id: "B"}]
    }
    function test_sessionMenuRejectsInvalidMoves(data) {
        const f = orderFixture()
        const action = openSessionAction(f, data.id, data.up ? "sessionMoveUpAction" : "sessionMoveDownAction")
        if (data.tag === "revision") {
            verify(action.enabled)
            f.engine.workspaces = [{workspaceId: "w", sessionIds: ["A", "B", "C", "D"], orderRevision: "opaque:new"}]
        } else if (data.tag === "neighbor-pinned") {
            verify(action.enabled)
            f.engine.sessions.set(orderModelIndex(f, "C"), {pinRank: 0, pinned: true, orderMovable: false})
        }
        if (data.tag === "cancel") verify(action.enabled)
        else {
            tryCompare(action, "enabled", false)
            mouseClick(action)
        }
        keyClick(Qt.Key_Escape)
        tryVerify(() => !action.menu.opened)
        compare(f.engine.orderMoves, [])
        compare(f.engine.selectedSessionId, "B")
    }

    function test_modifierSelectionUsesVisibleOrder_data() {
        return [{tag: "Ctrl", toggle: Qt.ControlModifier}, {tag: "Meta", toggle: Qt.MetaModifier}]
    }
    function test_modifierSelectionUsesVisibleOrder(data) {
        const f = orderFixture()  // visible: A B C D X; source: D B A C X; active: B
        function pick(id, modifiers) {
            const item = orderItem(f, id)
            mouseClick(item, item.width / 2, item.height / 2, Qt.LeftButton, modifiers)
        }
        pick("D", data.toggle); compare(f.nav.selectedIds, ["B", "D"])
        pick("B", data.toggle); compare(f.nav.selectedIds, ["D"])
        verify(!orderItem(f, "B").highlighted)
        pick("D", Qt.ShiftModifier); compare(f.nav.selectedIds, ["B", "C", "D"])
        pick("A", Qt.ShiftModifier); compare(f.nav.selectedIds, ["A", "B"])
        compare(f.engine.selectedSessionId, "B"); compare(f.engine.orderMoves, [])
        pick("C", Qt.NoModifier)
        compare(f.nav.selectedIds, []); compare(f.engine.selectedSessionId, "C")
        pick("A", Qt.ShiftModifier); compare(f.nav.selectedIds, ["A", "B", "C"])
        f.engine.connectionEpoch++
        compare(f.nav.selectedIds, []); verify(!f.nav.multiSelect)
    }

    function test_navigationGripPreservesClicksAndWaitsForAuthoritativeOrder() {
        const f = orderFixture()
        const a = orderItem(f, "A")
        mouseClick(a, a.width / 2, a.height / 2)
        compare(f.engine.selectedSessionId, "A")
        const grip = findChild(orderItem(f, "D"), "sessionOrderGrip-D")
        mouseClick(grip)
        compare(f.engine.selectedSessionId, "A")
        compare(f.engine.orderMoves, [])
        pressOrderGrip(f, "D")
        releaseOrder(f, orderPoint(f, "B", 0.25))
        compare(f.engine.orderMoves, [{workspaceId: "w", sessionId: "D", beforeSessionId: "B", observedOrder: ["A", "B", "C", "D"], observedEpoch: 1, expectedOrderRevision: "opaque:first"}])
        compare(f.engine.selectedSessionId, "A")
        compare(orderIds(f), ["A", "B", "C", "D", "X"])
        replaceOrder(f, ["A", "D", "B", "C"], "opaque:accepted")
        compare(orderIds(f), ["A", "D", "B", "C", "X"])
    }
    function test_navigationGripKeepsObservedOrderAcrossDelegateReplacement() {
        const f = orderFixture()
        f.engine.sessions.setProperty(orderModelIndex(f, "D"), "title", "榆树")
        pressOrderGrip(f, "D")
        const before = orderPoint(f, "B", 0.25)
        mouseMove(f.list, before.x, before.y, 20)
        replaceOrder(f, ["D", "A", "B", "C"], "opaque:newer")
        releaseOrder(f, orderPoint(f, "C", 0.25))
        compare(f.engine.orderMoves, [{workspaceId: "w", sessionId: "D", beforeSessionId: "C", observedOrder: ["A", "B", "C", "D"], observedEpoch: 1, expectedOrderRevision: "opaque:first"}])
        compare(f.engine.selectedSessionId, "B")
        f.engine.sessionOrderFailed("D", "workspace/order-conflict: source D")
        const error = findChild(f.nav, "sessionOrderError")
        tryVerify(() => error.visible)
        compare(error.text, "「榆树」的顺序已更新，请按新顺序重新拖动。")
        compare(orderIds(f), ["D", "A", "B", "C", "X"])
    }
    function test_navigationGripIgnoresOutOfScopeFailures_data() {
        return ["workspace", "returned-workspace", "unsubmitted-source", "new-epoch"].map(value => ({tag: value}))
    }
    function test_navigationGripIgnoresOutOfScopeFailures(data) {
        const f = orderFixture()
        f.engine.selectedWorkspaceId = "w"
        tryCompare(f.list, "count", 4)
        pressOrderGrip(f, "D")
        releaseOrder(f, orderPoint(f, "B", 0.25))
        compare(f.engine.orderMoves, [{workspaceId: "w", sessionId: "D", beforeSessionId: "B", observedOrder: ["A", "B", "C", "D"], observedEpoch: 1, expectedOrderRevision: "opaque:first"}])
        if (data.tag === "workspace" || data.tag === "returned-workspace") {
            f.engine.selectedWorkspaceId = "z"
            tryCompare(f.list, "count", 1)
            if (data.tag === "returned-workspace") {
                f.engine.selectedWorkspaceId = "w"
                tryCompare(f.list, "count", 4)
            }
        }
        if (data.tag === "new-epoch") ++f.engine.connectionEpoch
        const source = data.tag === "unsubmitted-source" ? "A" : "D"
        f.engine.sessionOrderFailed(source, "workspace/order-conflict: source " + source)
        const error = findChild(f.nav, "sessionOrderError")
        verify(!error.visible)
        compare(error.text, "")
    }
    function test_navigationEscapeCancelsHeldMove() {
        const f = orderFixture()
        pressOrderGrip(f, "D")
        const dest = orderPoint(f, "B", 0.25)
        mouseMove(f.list, dest.x, dest.y, 20)
        tryCompare(f.nav, "orderDragging", true)
        keyClick(Qt.Key_Escape)
        tryCompare(f.nav, "orderDragging", false)
        mouseRelease(f.list, dest.x, dest.y, Qt.LeftButton)
        compare(f.engine.orderMoves, [])
        compare(f.engine.selectedSessionId, "B")
        compare(orderIds(f), ["A", "B", "C", "D", "X"])
    }
    function test_navigationGripAppendsOnlyWithinItsWorkspace_data() {
        return [{tag: "last-row"}, {tag: "blank"}]
    }
    function test_navigationGripAppendsOnlyWithinItsWorkspace(data) {
        const f = orderFixture()
        if (data.tag === "blank") {
            // This case drops on unused viewport, not on a row or a section header.
            f.nav.height = testCase.height
            const blank = findChild(f.nav, "sessionListBlank")
            tryVerify(() => blank.visible && blank.height > 12)
        }
        pressOrderGrip(f, "A")
        let point = orderPoint(f, "D", 0.75)
        if (data.tag === "blank") {
            const blank = findChild(f.nav, "sessionListBlank")
            verify(blank.visible && blank.height > 12)
            point = blank.mapToItem(f.list, blank.width / 2, blank.height / 2)
        }
        releaseOrder(f, point)
        compare(f.engine.orderMoves, [{workspaceId: "w", sessionId: "A", beforeSessionId: "", observedOrder: ["A", "B", "C", "D"], observedEpoch: 1, expectedOrderRevision: "opaque:first"}])
        compare(orderIds(f), ["A", "B", "C", "D", "X"])
    }
    function test_navigationGripRejectsChangedOrForeignTargets_data() {
        return ["foreign", "header", "search", "workspace", "archived-source", "archived-target",
                "removed-source", "epoch", "disconnect", "multiselect"].map(value => ({tag: value}))
    }
    function test_navigationGripRejectsChangedOrForeignTargets(data) {
        const f = orderFixture()
        if (data.tag === "archived-target") f.nav.showArchived = true
        pressOrderGrip(f, "D")
        const before = orderPoint(f, "B", 0.25)
        mouseMove(f.list, before.x, before.y, 20)
        let targetId = "A"
        if (data.tag === "foreign" || data.tag === "workspace") targetId = "X"
        if (data.tag === "search") {
            findChild(f.nav, "sessionSearch").text = "A"
            tryCompare(f.list, "count", 1)
        }
        if (data.tag === "workspace") {
            f.engine.selectedWorkspaceId = "z"
            tryCompare(f.list, "count", 1)
        }
        if (data.tag === "archived-source" || data.tag === "archived-target") {
            const at = orderModelIndex(f, data.tag === "archived-source" ? "D" : "A")
            f.engine.sessions.setProperty(at, "archived", true)
            f.engine.sessions.setProperty(at, "orderMovable", false)
            if (data.tag === "archived-source") tryCompare(f.list, "count", 4)
        }
        if (data.tag === "removed-source") {
            f.engine.sessions.remove(orderModelIndex(f, "D"))
            tryCompare(f.list, "count", 4)
        }
        if (data.tag === "epoch") ++f.engine.connectionEpoch
        if (data.tag === "disconnect") f.engine.connected = false
        if (data.tag === "multiselect") f.nav.multiSelect = true
        let point = orderPoint(f, targetId, 0.25)
        if (data.tag === "header") {
            const first = orderItem(f, "A")
            point = first.mapToItem(f.list, first.width / 2, -6)
        }
        releaseOrder(f, point)
        compare(f.engine.orderMoves, [])
        compare(f.engine.selectedSessionId, "B")
    }

    function test_customAnswerTraversalPreservesIndentedSelectionAndSubmission() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "traverse", kind: "question", state: "pending", sessionId: "A",
                         questions: [{id: "materials", question: "材料", multiSelect: true, options: [{label: "纸"}]},
                                     {id: "note", question: "备注", options: []}]}
        draft.setAnswer(request.eventId, "materials", {selected: ["纸"], custom: ""})
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        const editor = findChild(card, "questionCustomAnswer")
        compare(editor.Accessible.name, "其他回答：材料")
        editor.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_A); keyClick(Qt.Key_Return); keyClick(Qt.Key_Tab); keyClick(Qt.Key_B)
        compare(editor.text, "a\n\tb")
        keyClick(Qt.Key_Left, Qt.ShiftModifier)
        compare(editor.selectedText, "b")
        keyClick(Qt.Key_Tab, Qt.ControlModifier)
        const note = card.Window.window.activeFocusItem
        verify(note !== editor)
        compare(note.Accessible.name, "其他回答：备注")
        keyClick(Qt.Key_C)
        keyClick(Qt.Key_Backtab, Qt.ControlModifier | Qt.ShiftModifier)
        verify(editor.activeFocus)
        compare(editor.text, "a\n\tb")
        compare(editor.selectedText, "b")
        compare(editor.cursorPosition, editor.selectionStart)
        compare(session.replies.length, 0)
        const submit = findChild(card, "submitAnswers")
        verify(submit.enabled)
        submit.forceActiveFocus(Qt.TabFocusReason); keyClick(Qt.Key_Space)
        compare(session.replies, [{eventId: request.eventId, answers: [
            {id: "materials", selected: ["纸"], custom: "a\n\tb"}, {id: "note", selected: [], custom: "c"}
        ]}])
    }

    function test_questionTypesRequireAnswersAndNeverSubmitStaleCards() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "questions-1", sessionId: "A", kind: "question", state: "pending", timed: false,
                         questions: [{id: "single", question: "选一种方式", options: [{label: "快速"}, {label: "完整"}], multiSelect: false},
                                     {id: "multi", question: "选需要的功能", options: [{label: "备份"}, {label: "通知"}], multiSelect: true},
                                     {id: "text", question: "备注", options: [], multiSelect: false}]}
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        verify(card)
        verify(!card.submitAnswers())
        const hint = findChild(card, "answerHint")
        verify(hint.visible)
        compare(hint.text, "待回答")
        draft.setAnswer("questions-1", "single", {selected: ["完整"], custom: ""})
        draft.setAnswer("questions-1", "multi", {selected: ["备份", "通知"], custom: "包含历史记录"})
        verify(!card.allAnswered)
        draft.setAnswer("questions-1", "text", {selected: [], custom: "<script>这只是文字</script>"})
        verify(card.allAnswered)
        compare(hint.text, "待提交")
        compare(session.replies.length, 0)
        verify(card.submitAnswers())
        compare(session.replies[0].eventId, "questions-1")
        compare(session.replies[0].answers, [{id: "single", selected: ["完整"]},
                                           {id: "multi", selected: ["备份", "通知"], custom: "包含历史记录"},
                                           {id: "text", selected: [], custom: "<script>这只是文字</script>"}])
        card.request = Object.assign({}, request, {state: "sending"})
        compare(hint.text, "正在提交…")
        verify(!card.submitAnswers())
        compare(session.replies.length, 1)
        card.request = Object.assign({}, request, {state: "resolved"})
        verify(!card.submitAnswers())
        verify(!hint.visible)
        compare(session.replies.length, 1)
        card.request = Object.assign({}, request, {state: "pending"})
        session.ready = false
        verify(!card.submitAnswers())
        compare(hint.text, "连接恢复后可提交")
        compare(session.replies.length, 1)
    }

    function test_approvalRequiresLivePendingRequest() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "approval-1", sessionId: "A", epoch: 7, kind: "approval", state: "stale", timed: false,
                         toolName: "shell", reason: "运行命令", questions: []}
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        verify(card)
        verify(!card.approve("allow", card.captureApproval()))
        compare(session.replies.length, 0)
        card.request = Object.assign({}, request, {state: "pending"})
        verify(card.approve("deny", card.captureApproval()))
        compare(session.replies[0], {eventId: "approval-1", decision: "deny", sessionId: "A", epoch: 7, intent: 1})
        card.request = Object.assign({}, request, {state: "sending"})
        verify(!card.approve("allow", card.captureApproval()))
        compare(session.replies.length, 1)
    }

    function test_approvalPressCannotCrossDelivery_data() {
        return [{tag: "epoch"}, {tag: "selection"}, {tag: "session-object"}, {tag: "event"}, {tag: "keyboard"}]
    }

    function test_approvalPressCannotCrossDelivery(data) {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "approval-1", sessionId: "A", epoch: 7, kind: "approval", state: "pending",
                         timed: false, toolName: "shell", reason: "运行命令"}
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        const allow = findChild(card, "approvalAllow")
        verify(allow.enabled)
        if (data.tag === "keyboard") {
            allow.forceActiveFocus()
            keyPress(Qt.Key_Space)
        } else mousePress(allow)
        verify(allow.pressed)
        if (data.tag === "selection") session.approvalIntent++
        else if (data.tag === "session-object") card.session = makeSession("A")
        else card.request = Object.assign({}, request, data.tag === "event" ? {eventId: "approval-2"} : {epoch: 8})
        if (data.tag === "keyboard") keyRelease(Qt.Key_Space)
        else mouseRelease(allow)
        compare(session.replies, [])
        compare(card.session.replies, [])
        mouseClick(allow)
        compare(card.session.replies, [{eventId: card.request.eventId, decision: "allow", sessionId: "A",
                                       epoch: card.request.epoch, intent: card.session.approvalIntent}])
    }

    function test_approvalCapturedBeforeReconnectCannotRebind() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "approval-1", sessionId: "A", epoch: 7, kind: "approval", state: "pending", timed: false}
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        const old = card.captureApproval()
        session.approvalIntent++
        card.request = Object.assign({}, request, {epoch: 8})
        verify(!card.approve("allow", old))
        compare(session.replies, [])
        mouseClick(findChild(card, "approvalDeny"))
        compare(session.replies, [{eventId: "approval-1", decision: "deny", sessionId: "A", epoch: 8, intent: 2}])
    }

    function test_approvalClickOnlyActivation_data() {
        return [{tag: "allow", button: "approvalAllow"}, {tag: "deny", button: "approvalDeny"},
                {tag: "pass", button: "approvalPass"}]
    }

    function test_approvalClickOnlyActivation(data) {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "approval-1", sessionId: "A", epoch: 7, kind: "approval", state: "pending", timed: false}
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        const button = findChild(card, data.button)
        // Qt accessibility can emit clicked without the pointer/key pressed signal.
        button.clicked()
        compare(session.replies, [{eventId: "approval-1", decision: data.tag, sessionId: "A", epoch: 7, intent: 1}])
        card.request = Object.assign({}, request, {state: "resolved", approvalOutcome: "cancelled"})
        button.clicked()
        compare(session.replies.length, 1)
        verify(!button.enabled)
    }

    function test_approvalExplicitKeyboardActivation() {
        const session = makeSession("A")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const request = {eventId: "approval-1", sessionId: "A", epoch: 7, kind: "approval", state: "pending", timed: false}
        const card = createView(requestFactory, {request: request, session: session, draft: draft})
        const allow = findChild(card, "approvalAllow")
        allow.forceActiveFocus()
        keyPress(Qt.Key_Space)
        compare(session.replies, [])
        keyRelease(Qt.Key_Space)
        compare(session.replies, [{eventId: "approval-1", decision: "allow", sessionId: "A", epoch: 7, intent: 1}])
    }

    function readingSpot(list) {
        const y = list.contentY
        const item = list.itemAt(1, y + 1) || list.itemAt(1, y + list.spacing + 1)
        if (!item) return null
        const body = findChild(item, "messageBody")
        return {id: item.message.messageId, text: body ? body.plainText : "",
                index: item.index, offset: y - item.y}
    }

    function sameReadingSpot(list, expected) {
        const spot = readingSpot(list)
        return spot && spot.id === expected.id && spot.text === expected.text
                && Math.abs(spot.offset - expected.offset) <= 2
    }

    function browseBack(list) {
        tryVerify(() => list.atYEnd && list.contentHeight > list.height * 2)
        const bottom = list.contentY
        mouseWheel(list, list.width / 2, list.height / 2, 0, 480)
        tryVerify(() => !list.moving && list.contentY < bottom - 8 && readingSpot(list) !== null)
        tryVerify(() => !list.parent.navigating)
        const spot = readingSpot(list)
        verify(spot.text.length > 0)
        return spot
    }

    function test_streamingDoesNotDragReaderAwayFromHistory() {
        const session = makeSession("scroll")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session, text: "unsent A"})
        const original = []
        for (let i = 0; i < 24; ++i) {
            const message = row("message-" + i, "Historical entry " + i + "\n\nSecond paragraph.")
            original.push(message)
            session.messages.append(message)
        }
        const display = createView(transcriptFactory, {session: session, draft: draft, extensions: noExtensions})
        const list = display.view
        const spot = browseBack(list)
        verify(!draft.followTail)
        const jump = findChild(display, "jumpToLatest")
        verify(jump.visible)
        verify(spot.index > 0)

        // Streaming Markdown publishes its height asynchronously. Grow the row immediately
        // above the reader, not just an append below a stationary viewport.
        const preceding = list.itemAtIndex(spot.index - 1)
        verify(preceding)
        const before = preceding.height
        // The enlarged row may leave the ListView cache before the assertion runs.
        let peak = before
        preceding.heightChanged.connect(() => { peak = Math.max(peak, preceding.height) })
        const expanded = "Expanded line with a marker. ".repeat(240)
        session.messages.setProperty(spot.index - 1, "streaming", true)
        session.messages.setProperty(spot.index - 1, "text", expanded)
        tryVerify(() => peak > before + list.height)
        tryVerify(() => sameReadingSpot(list, spot))
        session.messages.append(row("new-tail", "New reply"))
        tryCompare(list, "count", original.length + 1)
        tryVerify(() => sameReadingSpot(list, spot))

        // ChatSession::loadOlder rebuilds the model, invalidating previous delegates/indices.
        session.messages.clear()
        for (let i = 0; i < 7; ++i) session.messages.append(row("older-" + i, "Older page " + i))
        for (const message of original) session.messages.append(message)
        session.messages.append(row("new-tail", "New reply"))
        session.changed()
        tryVerify(() => sameReadingSpot(list, spot) && readingSpot(list).index === spot.index + 7)
        verify(!draft.followTail)
        mouseClick(jump)
        tryVerify(() => list.atYEnd && draft.followTail)
        const tailIndex = list.count
        session.messages.append(row("newest", "After deliberate return"))
        tryVerify(() => list.atYEnd && list.itemAtIndex(tailIndex)
                  && list.itemAtIndex(tailIndex).y < list.contentY + list.height)
        compare(draft.text, "unsent A")
        compare(session.sent.length, 0)
    }

    function test_switchingSessionsKeepsEachReadingSpot() {
        const engine = createTemporaryObject(engineFactory, testCase)
        const a = makeSession("A"), b = makeSession("B"), empty = makeSession("E")
        for (const session of [a, b, empty]) addSession(engine, session)
        for (let i = 0; i < 28; ++i) {
            a.messages.append(row("id-" + i, "Session A history " + i))
            b.messages.append(row("id-" + i, "Session B history " + i + "\n\nMore text"))
        }
        engine.selectSession("A")
        const workspace = createView(workspaceFactory, {engine: engine, extensions: noExtensions})
        const list = findChild(workspace, "chatTranscript")
        verify(list)
        workspace.currentDraft.text = "A stays local"
        const aSpot = browseBack(list)
        engine.selectSession("B")
        workspace.currentDraft.text = "B stays local"
        const bSpot = browseBack(list)
        verify(aSpot.text !== bSpot.text)
        engine.selectSession("E")
        tryCompare(list, "count", 0)
        verify(!findChild(workspace, "jumpToLatest").visible)
        engine.selectSession("")
        tryVerify(() => !findChild(workspace, "chatTranscript"))
        engine.selectSession("A")
        const restored = findChild(workspace, "chatTranscript")
        tryVerify(() => sameReadingSpot(restored, aSpot))
        compare(workspace.currentDraft.text, "A stays local")
        engine.selectSession("B")
        tryVerify(() => sameReadingSpot(restored, bSpot))
        compare(workspace.currentDraft.text, "B stays local")
        compare(a.sent.length + b.sent.length + empty.sent.length, 0)
    }

    function test_completedToolDetailsKeepDisclosureAndCaretInView() {
        const session = makeSession("tools")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        for (const name of ["guard", "target"]) {
            const msg = row(name, "")
            Object.assign(msg, {kind: "tool", toolName: name, status: "complete",
                                toolArguments: (name + " input\n").repeat(24) + "input end",
                                toolResult: (name + " output\n").repeat(22) + "result end"})
            session.messages.append(msg)
        }
        const display = createView(transcriptFactory, {session: session, draft: draft, extensions: noExtensions})
        const list = display.view
        tryVerify(() => list.itemAtIndex(1) !== null)
        const card = list.itemAtIndex(1), toggle = findChild(card, "toolDetailsToggle")
        function inView(item, rect) {
            const p = item.mapToItem(list, rect.x, rect.y)
            return p.y >= -1 && p.y + rect.height <= list.height + 1
        }
        const buttonRect = Qt.rect(0, 0, toggle.width, toggle.height)
        toggle.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        tryVerify(() => card.toolExpanded && card.height > list.height * 2)
        tryVerify(() => toggle.activeFocus && inView(toggle, buttonRect))
        const input = findChild(card, "toolDetailInput"), result = findChild(card, "toolDetailResult")
        const share = findChild(card, "shareMessage")
        keyClick(Qt.Key_Tab)
        tryVerify(() => share.activeFocus)
        verify(input.readOnly && result.readOnly)
        compare(input.Accessible.name, qsTranslate("ChatMessage", "输入"))
        compare(result.Accessible.name, qsTranslate("ChatMessage", "结果"))
        for (const field of [input, result]) {
            keyClick(Qt.Key_Tab)
            tryVerify(() => field.activeFocus)
            for (const key of [Qt.Key_Home, Qt.Key_End]) {
                keyClick(key, Qt.ControlModifier)
                tryCompare(field, "cursorPosition", key === Qt.Key_Home ? 0 : field.length)
                tryVerify(() => inView(field, field.cursorRectangle))
            }
        }
        keyClick(Qt.Key_Backtab)
        keyClick(Qt.Key_Backtab)
        tryVerify(() => share.activeFocus)
        keyClick(Qt.Key_Backtab)
        tryVerify(() => toggle.activeFocus && inView(toggle, buttonRect))
        keyClick(Qt.Key_Space)
        tryVerify(() => !card.toolExpanded && toggle.activeFocus && inView(toggle, buttonRect))
        tryVerify(() => list.contentHeight <= list.height && Math.abs(list.contentY - list.originY) <= 1)
        tryVerify(() => list.itemAtIndex(0) !== null)
        const previous = list.itemAtIndex(0), previousToggle = findChild(previous, "toolDetailsToggle")
        verify(!previous.toolExpanded && inView(previousToggle, buttonRect))
        previousToggle.forceActiveFocus(Qt.BacktabFocusReason)
        keyClick(Qt.Key_Space)
        tryVerify(() => previous.toolExpanded && inView(previousToggle, buttonRect))
        compare(findChild(previous, "toolDetailInput").text, session.messages.get(0).toolArguments)
        verify(!card.toolExpanded)
    }

    function test_multilineMessageReservesItsGrowingRowHeight() {
        const message = createView(messageFactory, {message: row("sizing", "短消息"), sessionId: "A", extensions: noExtensions})
        verify(message)
        tryVerify(() => findChild(message, "messageBody") !== null)
        const body = findChild(message, "messageBody")
        tryCompare(body, "plainText", "短消息")
        tryVerify(() => message.height > body.height)
        const initialHeight = message.height
        const multiline = Array(9).fill("多行消息必须占据独立空间，不能与下一条消息重叠。").join("\n\n") + "\n\n末尾标记"
        message.message = row("sizing", multiline)
        tryVerify(() => body.plainText.indexOf("末尾标记") >= 0)
        tryVerify(() => message.height > initialHeight)
        const bottom = body.mapToItem(message, 0, body.height)
        verify(bottom.y <= message.height - message.bottomPadding + 1)
    }

    function test_composerEffortUsesOpenedTargetAndReportedValue() {
        const session = makeSession("effort-target")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const composer = createView(composerFactory, {width: 620, session: session, draft: draft,
                                                      connected: true, extensions: noExtensions})
        const effort = findChild(composer, "composerReasoning")
        verify(effort && !effort.visible)
        session.reasoningEffortOptions = [{id: "low", name: "低"}, {id: "high", name: "高"}]
        session.reasoningEffort = "low"
        session.model = {provider: "alpha", model: "shared", reasoningEffort: "low"}
        session.reasoningEffortTarget = {route: "A", generation: 3}
        tryCompare(effort, "currentIndex", 1)
        mouseClick(effort)
        tryCompare(effort.popup, "visible", true)
        // The available rows and displayed value stay the same; only the opaque target moves.
        session.reasoningEffortTarget = {route: "B", generation: 4}
        keyClick(Qt.Key_End)
        keyClick(Qt.Key_Return)
        tryCompare(effort.popup, "visible", false)
        compare(session.effortRequests.length, 1)
        compare(session.effortRequests[0], {id: "high", target: {route: "A", generation: 3}, accepted: false})
        compare(effort.currentIndex, 1)
        verify(effort.displayText.endsWith("低"))
        mouseClick(effort)
        tryCompare(effort.popup, "visible", true)
        keyClick(Qt.Key_End)
        keyClick(Qt.Key_Return)
        tryCompare(effort.popup, "visible", false)
        compare(session.effortRequests.length, 2)
        compare(session.effortRequests[1], {id: "high", target: {route: "B", generation: 4}, accepted: true})
        compare(effort.currentIndex, 1) // Dispatch acceptance is not a projection.
        session.reasoningEffort = "high"
        session.model = {provider: "alpha", model: "shared", reasoningEffort: "high"}
        tryCompare(effort, "currentIndex", 2)
        verify(effort.displayText.endsWith("高"))
        mouseClick(effort)
        tryCompare(effort.popup, "visible", true)
        keyClick(Qt.Key_Home)
        keyClick(Qt.Key_Return)
        tryCompare(effort.popup, "visible", false)
        compare(session.effortRequests[2], {id: "", target: {route: "B", generation: 4}, accepted: true})
        compare(effort.currentIndex, 2)
        session.model = {provider: "alpha", model: "shared"}
        session.reasoningEffort = "low" // Effective native default, not an explicit override.
        tryCompare(effort, "currentIndex", 0)
        verify(effort.displayText.endsWith("模型默认"))
    }

    function test_composerReservesSpaceAroundItsMultilineEditor() {
        const session = makeSession("composer-sizing")
        session.running = true
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        const composer = createView(composerFactory, {session: session, draft: draft, connected: true, extensions: noExtensions})
        verify(composer)
        draft.text = "第一行\n第二行\n第三行\n第四行\n第五行\n第六行"
        const stop = findChild(composer, "stopGeneration")
        verify(stop)
        for (const width of [560, 330]) {
            composer.width = width
            tryVerify(function() {
                const editor = composer.editor
                const top = editor.mapToItem(composer, 0, 0)
                const bottom = editor.mapToItem(composer, editor.width, editor.height)
                const stopTop = stop.mapToItem(composer, 0, 0)
                const stopBottom = stop.mapToItem(composer, stop.width, stop.height)
                return editor.height > 0 && top.y >= composer.topPadding - 1
                        && bottom.y <= composer.height - composer.bottomPadding + 1
                        && top.x >= composer.leftPadding - 1
                        && bottom.x <= composer.width - composer.rightPadding + 1
                        && stop.visible && stop.enabled
                        && stopTop.x >= composer.leftPadding - 1 && stopTop.y >= bottom.y
                        && stopBottom.x <= composer.width - composer.rightPadding + 1
                        && stopBottom.y <= composer.height - composer.bottomPadding + 1
            })
        }
    }

    Component { id: pasteProbe; TextEdit { visible: false; textFormat: TextEdit.PlainText } }

    function test_copyShareAndBranchAreSeparateActions() {
        const raw = "原样  保留空格\n第二行 Ω"
        const message = Object.assign(row("owned-share", raw), {kind: "user", seq: 47})
        const card = createView(messageFactory, {message: message, sessionId: "share-session",
                                actionsEnabled: true, extensions: noExtensions})
        const share = findChild(card, "shareMessage"), probe = createTemporaryObject(pasteProbe, testCase)
        const forks = []
        card.forkRequested.connect(seq => forks.push(seq))
        const menu = Array.from(share.data).find(item => item instanceof GX.Menu)
        verify(menu)
        mouseClick(share)
        tryCompare(menu, "opened", true)
        const copy = menu.itemAt(0), branch = menu.itemAt(1)
        compare(copy.text, qsTranslate("ChatMessage", "复制分享文本"))
        compare(branch.text, qsTranslate("ChatMessage", "从此处分支"))
        mouseClick(copy)
        tryCompare(menu, "visible", false)
        probe.paste()
        compare(probe.text, qsTranslate("ChatMessage", "你") + "\n" + raw)
        compare(forks, [])
        mouseClick(share)
        tryCompare(menu, "opened", true)
        mouseClick(branch)
        tryCompare(menu, "visible", false)
        compare(forks, [47])
        probe.clear()
        probe.paste()
        compare(probe.text, qsTranslate("ChatMessage", "你") + "\n" + raw)
    }

    function test_toolForkRequiresOwnCommittedSuccess() {
        const tool = Object.assign(row("tool:stamp", ""), {kind: "tool", toolName: "stamp", status: "running", seq: 14})
        const card = createView(messageFactory, {message: tool, sessionId: "source", actionsEnabled: true,
                                                 extensions: noExtensions})
        const share = findChild(card, "shareMessage"), toggle = findChild(card, "toolDetailsToggle")
        const forks = []
        card.forkRequested.connect(seq => forks.push(seq))
        for (const state of [{status: "pending"}, {status: "running"}, {status: "streaming", streaming: true},
                             {status: "interrupted"}, {status: "error", seq: 15}, {status: "complete", seq: -1}]) {
            card.message = Object.assign({}, tool, state)
            verify(toggle.visible && !share.visible)
        }
        // Even a successful empty result has a durable cutoff; it must not require assistant body text.
        card.message = Object.assign({}, tool, {status: "complete", seq: 16})
        tryVerify(() => share.visible && share.enabled && share.width > 0 && share.height > 0)
        verify(!findChild(card, "messageActions").visible, "Tools do not expose the text-message action strip")
        tryVerify(() => {
            const t = sceneRect(toggle), s = sceneRect(share)
            return s.x >= t.x + t.width && s.y < t.y + t.height && t.y < s.y + s.height
        }, 2000, "The completed card must lay out its own action beside its disclosure")
        card.actionsEnabled = false
        verify(!share.enabled)
        card.actionsEnabled = true
        const menu = Array.from(share.data).find(item => item instanceof GX.Menu)
        mouseClick(share)
        tryCompare(menu, "opened", true)
        compare(forks, [])
        compare(menu.count, 1)
        const branch = menu.itemAt(0)
        compare(branch.text, qsTranslate("ChatMessage", "从此处分支"))
        verify(branch.visible && branch.enabled)
        mouseClick(branch)
        tryCompare(menu, "visible", false)
        compare(forks, [16])
    }

    function test_publicMessageActionsAndReasoningKeepComposerInPlace() {
        const f = dockFixture(1120, 820, false)
        const workspace = f.workspace, session = f.b
        const text = "  原样复制 <文字>\n第二行  Ω"
        const user = Object.assign(row("user-owned", text), {kind: "user", canEdit: true, canRetry: true,
                                                            timestampMs: 1715438580000})
        const assistant = Object.assign(row("reply-owned", "可公开的回答"), {thinking: "可公开的思考摘要"})
        session.messages.append(user)
        session.messages.append(assistant)
        workspace.currentDraft.text = "这里是尚未发送的草稿"
        const list = findChild(workspace, "chatTranscript"), editor = workspace.composer.editor
        tryVerify(() => !!list.itemAtIndex(0) && !!list.itemAtIndex(1))
        const u = list.itemAtIndex(0), reply = list.itemAtIndex(1)
        const bubble = findChild(u, "userBubble"), copy = findChild(u, "copyMessage")
        const versions = findChild(u, "messageVersions"), reasoning = findChild(reply, "toggleReasoning")
        const dock = sceneRect(workspace.composer)
        verify(bubble && copy && versions && reasoning)
        const bubbleBox = sceneRect(bubble), rowBox = sceneRect(u)
        verify(bubbleBox.x - rowBox.x > rowBox.x + rowBox.width - bubbleBox.x - bubbleBox.width)
        compare(bubble.background.radius, 16)
        compare(bubble.leftPadding, 12)
        compare(bubble.rightPadding, 12)
        compare(bubble.topPadding, 10)
        compare(bubble.bottomPadding, 10)
        GX.GxdeTheme.followSystem = false
        for (const dark of [false, true]) {
            GX.GxdeTheme.isDark = dark
            const expected = dark ? "#2c2c2c" : "#ebebeb"
            const windowItem = f.window.contentItem
            const p = bubble.mapToItem(windowItem, 30, 6)
            tryVerify(() => {
                const frame = grabImage(windowItem)
                return Qt.colorEqual(frame.pixel(Math.floor(p.x * frame.width / windowItem.width),
                                                 Math.floor(p.y * frame.height / windowItem.height)), expected)
            })
        }
        compare(u.clock, Qt.formatTime(new Date(user.timestampMs), "hh:mm"))
        compare(reply.clock, "")
        verify(versions.Accessible.description.includes(session.sessionId) && versions.Accessible.description.includes(user.messageId))
        const probe = createTemporaryObject(pasteProbe, testCase)
        mouseClick(copy)
        probe.paste()
        compare(probe.text, text)
        verify(!findChild(reply, "thinkingBody"))
        mouseClick(reasoning)
        tryVerify(() => !!findChild(reply, "thinkingBody") && findChild(reply, "thinkingBody").plainText === assistant.thinking)
        const copySummary = findChild(reply, "copyPublicSummary")
        copySummary.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        probe.clear(); probe.paste()
        compare(probe.text, assistant.thinking)
        compare(sceneRect(workspace.composer), dock)
        mouseClick(reasoning)
        tryVerify(() => !findChild(reply, "thinkingBody"))
        compare(sceneRect(workspace.composer), dock)
        compare(editor.text, "这里是尚未发送的草稿")
        compare(session.sent.length, 0)
    }

    function test_transcriptMovesOnlyQuestionsOutOfTheFooter() {
        const session = makeSession("mixed-pending")
        const draft = createTemporaryObject(draftFactory, testCase, {session: session})
        session.pendingRequests = [
            {eventId: "q", sessionId: session.sessionId, epoch: 1, kind: "question", state: "pending", questions: []},
            {eventId: "a", sessionId: session.sessionId, epoch: 1, kind: "approval", state: "pending",
             timed: false, toolName: "read", reason: "读取合成样本", questions: []}]
        session.messages.append(Object.assign(row("tool-entry", ""), {kind: "tool", toolName: "read", status: "complete",
            toolArguments: '{"path":"owned.txt"}', toolResult: "来自本次读取"}))
        const display = createView(transcriptFactory, {session: session, draft: draft, extensions: noExtensions})
        tryVerify(() => !!display.view.footerItem && !!display.view.itemAtIndex(0))
        const cards = display.view.footerItem.children.filter(item => item.request !== undefined)
        compare(cards.map(card => card.request.eventId), ["a"])
        const tool = display.view.itemAtIndex(0), toggle = findChild(tool, "toolDetailsToggle")
        compare(toggle.height, 24)
        compare(findChild(tool, "toolSummary").font.pixelSize, 13)
        const disclosure = toggle.contentItem.children.find(item => item.glyph !== undefined)
        verify(disclosure)
        compare(disclosure.width, 16)
        compare(disclosure.height, 16)
        mouseClick(toggle)
        tryVerify(() => tool.toolExpanded && findChild(tool, "toolDetailResult").text === "来自本次读取")
        compare(session.replies, [])
        compare(session.pendingRequests.map(request => request.eventId), ["q", "a"])
    }

    function test_streamingMarkdownKeepsCodeAndRawMarkupLiteral() {
        const markdown = createView(markdownFactory, {streaming: true, markdown: "```html\n<b>文字 & 数据</b>"})
        verify(markdown)
        tryVerify(() => markdown.plainText.indexOf("<b>文字 & 数据</b>") >= 0)
        markdown.markdown = "```html\n<b>文字 & 数据</b>\n```\n\n完成"
        markdown.streaming = false
        tryVerify(() => markdown.plainText.indexOf("完成") >= 0)
        verify(markdown.plainText.indexOf("<b>文字 & 数据</b>") >= 0)
    }
}
