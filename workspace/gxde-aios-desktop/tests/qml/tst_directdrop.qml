import QtQuick
import QtQuick.Controls
import QtTest
import Gxde.Desktop 1.0 as Chat

TestCase {
    id: testCase
    name: "DirectChatDrop"
    when: windowShown
    visible: true
    width: 1120
    height: 820
    property var views: []
    readonly property string originalText: "  原文  two spaces\n第二行\n  "

    QtObject {
        id: noExtensions
        property int revision: 0
        function entriesForSlot(slot, sessionId, messageId) { return [] }
        function watchSlot(slot, sessionId, messageId) { return "direct-drop-test" }
        function unwatchSlot(token) {}
    }
    Component {
        id: sessionFactory
        QtObject {
            property string sessionId: ""
            property string fileGrantScope: "direct-drop-test-" + sessionId
            property string title: sessionId.toUpperCase()
            property string workspaceId: ""
            property string cwd: ""
            property bool ready: true
            property bool running: false
            property bool sending: false
            property string error: ""
            property string status: "idle"
            property bool hasMoreHistory: false
            property bool loadingHistory: false
            property string mode: "queue"
            property string agentPreset: ""
            property var model: ({})
            property var availableModels: []
            property var context: ({})
            property var usage: ({})
            property var cost: ({})
            property var permissions: ({})
            property var pendingRequests: []
            property var queuedMessages: []
            property var sent: []
            property ListModel messages: ListModel { dynamicRoles: true }
            signal changed()
            signal sendAccepted(string requestId)
            signal sendFailed(string requestId, string reason)
            signal imagePromptFailed(string requestId, string reason, string originalText, var originalItems)
            function send(text, attachments) {
                sent = sent.concat([{text: text, attachments: attachments}])
                return true
            }
        }
    }
    Component {
        id: engineFactory
        QtObject {
            property ListModel sessions: ListModel { dynamicRoles: true }
            property var workspaces: [{workspaceId: "wb", title: "Code", path: "/host/code", sessionIds: ["b"], orderRevision: "drop:first"}]
            property var selectedSession: null
            property string selectedSessionId: ""
            property string selectedWorkspaceId: ""
            property bool connected: true
            property var deletionResults: []
            property int connectionEpoch: 1
            property string draftScope: "https://direct-drop.invalid:443"
            property bool inventoryReady: true
            onConnectedChanged: if (!connected) inventoryReady = false
            property string connectionState: "connected"
            property string error: ""
            property var account: ({})
            property var creates: []
            property var orderMoves: []
            signal operationFailed(string sessionId, string message)
            signal sessionCreated(string requestId, var session)
            signal sessionCreateFailed(string requestId, string message)
            signal sessionOrderFailed(string sessionId, string reason)
            function moveSessionBefore(workspaceId, sessionId, beforeSessionId, observedOrder, observedEpoch, expectedOrderRevision) {
                orderMoves = orderMoves.concat([{workspaceId: workspaceId, sessionId: sessionId,
                                                beforeSessionId: beforeSessionId, expectedOrderRevision: expectedOrderRevision}])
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
            function createSession(workspaceId, cwd, selectCreated) {
                if (!connected) return ""
                const id = "create-" + (creates.length + 1)
                creates = creates.concat([{requestId: id, workspaceId: workspaceId || "", cwd: cwd || "",
                                           selectCreated: selectCreated !== false}])
                return id
            }
            function refresh() {}
        }
    }
    Component { id: viewFactory; Chat.ChatWorkspace { width: 1080; height: 780 } }

    function cleanup() {
        for (let i = views.length - 1; i >= 0; --i) views[i].destroy()
        views = []
        wait(0)
    }
    function addSession(engine, id, workspaceId) {
        const session = createTemporaryObject(sessionFactory, testCase,
                                              {sessionId: id, workspaceId: workspaceId || ""})
        verify(session)
        engine.sessions.append({sessionId: id, title: session.title, session: session,
                                workspaceId: session.workspaceId, cwd: session.cwd,
                                running: false, unread: false, status: "idle", archived: false,
                                pinRank: 2147483647, pinned: false, pinnable: true,
                                manualRank: engine.sessions.count, orderMovable: !!session.workspaceId})
        return session
    }
    function setup(scratch) {
        const engine = createTemporaryObject(engineFactory, testCase)
        const a = addSession(engine, "a")
        const b = addSession(engine, "b", "wb")
        const c = addSession(engine, "c")
        if (!scratch) engine.selectSession("a")
        const view = createTemporaryObject(viewFactory, testCase, {engine: engine, extensions: noExtensions})
        verify(view)
        views.push(view)
        const list = findChild(view, "sessionList")
        const drop = findChild(view, "sessionListDrop")
        verify(list && drop)
        tryCompare(list, "count", 3)
        return {engine: engine, view: view, a: a, b: b, c: c, list: list, drop: drop}
    }
    function image() {
        return {name: "source.png", mime: "image/png",
                url: Qt.resolvedUrl("../../../contracts/attachments/source.png").toString()}
    }
    function payload(text) {
        return [image(), {text: text === undefined ? originalText : text, name: "文本", mime: "text/plain"}]
    }
    function rowPoint(fixture, id) {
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
        return item.mapToItem(fixture.drop, item.width / 2, item.height / 2)
    }
    function blankPoint(fixture) {
        const blank = findChild(fixture.view, "sessionListBlank")
        verify(blank)
        tryVerify(() => blank.height > 30)
        return blank.mapToItem(fixture.drop, blank.width / 3, blank.height / 2)
    }
    function deliver(fixture, point, items) {
        verify(fixture.drop.dragFilter(point.x, point.y, "enter"))
        verify(fixture.drop.dragFilter(point.x, point.y, "drop"))
        verify(fixture.drop.dropHandler(items))
        fixture.drop.dragExited()
    }
    function complete(fixture, requestId, id) {
        const target = addSession(fixture.engine, id)
        const request = fixture.engine.creates.find(value => value.requestId === requestId)
        verify(request)
        if (request.selectCreated) fixture.engine.selectSession(id)
        fixture.engine.sessionCreated(requestId, target)
        return target
    }
    function noSends(fixture, others) {
        compare(fixture.engine.orderMoves, [])
        for (const session of [fixture.a, fixture.b, fixture.c].concat(others || []))
            compare(session.sent.length, 0)
    }
    function test_exactRowsKeepEverySideDraft_data() {
        return [{tag: "all", filter: ""}, {tag: "workspace-row", filter: "workspace"},
                {tag: "search-row", filter: "search"}]
    }
    function test_exactRowsKeepEverySideDraft(data) {
        const f = setup(false)
        f.view.currentDraft.append("A stays", [image()])
        f.engine.selectSession("b")
        f.view.currentDraft.text = "B before"
        f.engine.selectSession("a")
        if (data.filter === "workspace") f.engine.selectedWorkspaceId = "wb"
        if (data.filter === "search") findChild(f.view, "sessionSearch").text = "B"
        if (data.filter) tryCompare(f.list, "count", 1)
        deliver(f, rowPoint(f, "b"), payload())
        compare(f.engine.selectedSession, f.b)
        compare(f.view.currentDraft.text, "B before\n" + originalText)
        compare(f.view.currentDraft.attachments.length, 1)
        compare(f.view.currentDraft.attachments[0].url, image().url)
        f.engine.selectSession("a")
        compare(f.view.currentDraft.text, "A stays")
        compare(f.view.currentDraft.attachments.length, 1)
        compare(f.engine.creates.length, 0)
        noSends(f)
    }
    function test_blankCreatesExactlyOneAndPreservesScratch() {
        const f = setup(true)
        const scratch = f.view.currentDraft
        scratch.append("scratch stays", [image()])
        deliver(f, blankPoint(f), payload())
        compare(f.engine.creates.length, 1)
        compare(f.engine.creates[0].workspaceId, "")
        compare(f.engine.creates[0].cwd, "")
        compare(f.view.pendingDrops.length, 1)
        compare(scratch.text, "scratch stays")
        const target = complete(f, f.engine.creates[0].requestId, "new-chat")
        compare(f.engine.selectedSession, target)
        compare(f.view.currentDraft.text, originalText)
        compare(f.view.currentDraft.attachments.length, 1)
        compare(f.view.pendingDrops.length, 0)
        compare(scratch.text, "scratch stays")
        compare(scratch.attachments.length, 1)
        f.engine.selectSession("")
        compare(f.view.currentDraft, scratch)
        noSends(f, [target])
    }
    function test_independentCreationAndTargetSwitchCannotStealPayload() {
        const f = setup(false)
        f.view.currentDraft.text = "A remains"
        deliver(f, blankPoint(f), payload())
        const dropRequest = f.engine.creates[0].requestId
        const independentRequest = f.engine.createSession("wb", "", true)
        const independent = complete(f, independentRequest, "side-session")
        compare(f.view.currentDraft.text, "")
        f.view.currentDraft.text = "side draft"
        const target = complete(f, dropRequest, "drop-session")
        compare(f.engine.selectedSession, independent)
        compare(f.view.currentDraft.text, "side draft")
        f.engine.selectSession("drop-session")
        compare(f.view.currentDraft.text, originalText)
        compare(f.view.currentDraft.attachments.length, 1)
        f.engine.selectSession("a")
        compare(f.view.currentDraft.text, "A remains")
        compare(f.view.pendingDrops.length, 0)
        compare(f.engine.creates.length, 2)
        noSends(f, [independent, target])
    }
    function test_overlappingCreateResponsesStayWithTheirOwnDraft() {
        const f = setup(false)
        deliver(f, blankPoint(f), payload("first  original\n"))
        deliver(f, blankPoint(f), payload("second  original\n"))
        compare(f.engine.creates.length, 2)
        const firstId = f.engine.creates[0].requestId
        const secondId = f.engine.creates[1].requestId
        const second = complete(f, secondId, "second-chat")
        const first = complete(f, firstId, "first-chat")
        compare(f.engine.selectedSession, second)
        compare(f.view.currentDraft.text, "second  original\n")
        compare(f.view.currentDraft.attachments.length, 1)
        f.engine.sessionCreated(firstId, first)
        compare(f.engine.selectedSession, second)
        f.engine.selectSession("first-chat")
        compare(f.view.currentDraft.text, "first  original\n")
        compare(f.view.currentDraft.attachments.length, 1)
        compare(f.view.pendingDrops.length, 0)
        noSends(f, [first, second])
    }
    function test_filteredBlankNeverCreatesOrChangesDraft_data() {
        return [{tag: "workspace", filter: "workspace"}, {tag: "query", filter: "query"},
                {tag: "archive-view", filter: "archive"}, {tag: "disconnected", filter: "disconnect"}]
    }
    function test_filteredBlankNeverCreatesOrChangesDraft(data) {
        const f = setup(false)
        f.view.currentDraft.append("unchanged", [image()])
        if (data.filter === "workspace") f.engine.selectedWorkspaceId = "wb"
        if (data.filter === "query") findChild(f.view, "sessionSearch").text = "no-match"
        if (data.filter === "archive") findChild(f.view, "chatNavigation").showArchived = true
        if (data.filter === "disconnect") f.engine.connected = false
        wait(0)
        const point = blankPoint(f)
        verify(!f.drop.dragFilter(point.x, point.y, "enter"))
        verify(!f.drop.dragFilter(point.x, point.y, "drop"))
        verify(!f.drop.dropHandler(payload()))
        verify(!f.view.receiveDrop(null, payload()))
        compare(f.engine.creates.length, 0)
        compare(f.engine.selectedSession, f.a)
        compare(f.view.currentDraft.text, "unchanged")
        compare(f.view.currentDraft.attachments.length, 1)
        noSends(f)
    }
    function test_filteringAndRemovedRowsCannotTurnIntoBlank_data() {
        return [{tag: "search-changed", remove: false}, {tag: "row-removed", remove: true}]
    }
    function test_filteringAndRemovedRowsCannotTurnIntoBlank(data) {
        const f = setup(false)
        f.view.currentDraft.text = "A untouched"
        const point = rowPoint(f, "b")
        verify(f.drop.dragFilter(point.x, point.y, "enter"))
        if (data.remove) f.engine.sessions.remove(1)
        else findChild(f.view, "sessionSearch").text = "A"
        tryCompare(f.list, "count", data.remove ? 2 : 1)
        // The native route stays pinned, while both hover and release must
        // refuse instead of discovering a new blank/create destination.
        verify(!f.drop.dragFilter(point.x + 1, point.y, "move"))
        verify(!f.drop.dragFilter(point.x + 1, point.y, "drop"))
        verify(!f.drop.dropHandler(payload()))
        compare(f.engine.creates.length, 0)
        compare(f.engine.selectedSession, f.a)
        compare(f.view.currentDraft.text, "A untouched")
        noSends(f)
    }
    function test_failedOrRetiredCreateKeepsExplicitlyRecoverableCopy_data() {
        return [{tag: "host-refused", changeHost: false}, {tag: "host-reconnected", changeHost: true}]
    }
    function test_failedOrRetiredCreateKeepsExplicitlyRecoverableCopy(data) {
        const f = setup(false)
        f.view.currentDraft.text = "A untouched"
        deliver(f, blankPoint(f), payload())
        const requestId = f.engine.creates[0].requestId
        if (data.changeHost) {
            f.engine.connected = false
            ++f.engine.connectionEpoch
        }
        f.engine.sessionCreateFailed(requestId, data.changeHost ? "connection changed" : "create refused")
        compare(f.view.pendingDrops.length, 1)
        compare(f.view.pendingDrops[0].text, originalText)
        compare(f.view.pendingDrops[0].attachments.length, 1)
        verify(f.view.pendingDrops[0].error.length > 0)
        f.engine.connected = true
        if (data.changeHost) f.engine.sessionInventoryReady(f.engine.connectionEpoch)
        const late = addSession(f.engine, "late-session")
        f.engine.sessionCreated(requestId, late)
        compare(f.engine.selectedSession, f.a)
        compare(f.view.pendingDrops.length, 1)
        f.engine.selectSession("late-session")
        compare(f.view.currentDraft.text, "")
        compare(f.view.currentDraft.attachments.length, 0)
        f.engine.selectSession("b")
        f.view.currentDraft.text = "B before"
        const restore = findChild(f.view, "recoverDrop_" + requestId)
        verify(restore && restore.visible && restore.enabled)
        // Give the new recovery row its final geometry before driving the actual button.
        tryVerify(() => restore.width > 0 && restore.height > 0)
        verify(waitForPolish(restore.Window.window))
        const hit = restore.mapToItem(testCase, restore.width / 2, restore.height / 2)
        verify(hit.x >= 0 && hit.x < testCase.width && hit.y >= 0 && hit.y < testCase.height)
        let clicked = false
        restore.clicked.connect(function() { clicked = true })
        mousePress(restore)
        verify(restore.pressed, "Recovery did not receive the press at " + hit + " in " + restore.Window.window.width + "×" + restore.Window.window.height)
        mouseRelease(restore)
        verify(clicked, "Recovery did not receive the release")
        tryVerify(() => f.view.pendingDrops.length === 0)
        compare(f.view.currentDraft.text, "B before\n" + originalText)
        compare(f.view.currentDraft.attachments.length, 1)
        f.engine.selectSession("a")
        compare(f.view.currentDraft.text, "A untouched")
        compare(f.engine.creates.length, 1)
        noSends(f, [late])
    }
}
