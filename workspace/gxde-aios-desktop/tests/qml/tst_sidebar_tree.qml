import QtQuick
import QtQuick.Controls
import QtTest
import Gxde.Desktop 1.0 as Chat

TestCase {
    id: testCase
    name: "SidebarWorkspaceTree"
    when: windowShown
    visible: true
    width: 340
    height: 720
    property var views: []

    function init() {
        failOnWarning(/TypeError|ReferenceError|Required property/)
    }
    function cleanup() {
        for (let i = views.length - 1; i >= 0; --i) views[i].destroy()
        views = []
        wait(0)
    }
    Component {
        id: engineFactory
        QtObject {
            property ListModel sessions: ListModel { dynamicRoles: true }
            property var workspaces: []
            property var sessionObjects: ({})
            property string selectedSessionId: ""
            property string selectedWorkspaceId: ""
            property bool connected: true
            property int connectionEpoch: 1
            property int selections: 0
            function sessionForId(id) { return sessionObjects[id] || null }
            function selectSession(id) { ++selections; selectedSessionId = id }
        }
    }
    Component {
        id: sessionFactory
        QtObject {
            property string sessionId: ""
            property string title: "同名会话"
            property string workspaceId: ""
            property string cwd: ""
            property double lastActivity: 0
        }
    }
    Component {
        id: bareSessionFactory
        QtObject {
            property string sessionId: ""
            property string title: "归属未知"
        }
    }
    Component {
        id: treeFactory
        Chat.ChatWorkspaceTree { width: testCase.width; height: testCase.height }
    }
    Component { id: spyFactory; SignalSpy {} }

    function engine() {
        return createTemporaryObject(engineFactory, testCase)
    }
    function addSession(target, id, workspaceId, properties) {
        const values = Object.assign({sessionId: id, workspaceId: workspaceId}, properties || {})
        const session = createTemporaryObject(sessionFactory, testCase, values)
        target.sessionObjects[id] = session
        target.sessions.append({sessionId: id, title: session.title, workspaceId: workspaceId,
                                cwd: session.cwd, archived: false})
        return session
    }
    function tree(target, properties) {
        const view = createTemporaryObject(treeFactory, testCase, Object.assign({engine: target}, properties || {}))
        verify(view)
        views.push(view)
        return view
    }
    function spy(view, signal) {
        const result = createTemporaryObject(spyFactory, testCase, {target: view, signalName: signal})
        verify(result.valid)
        return result
    }
    function folder(id, ids, title, path) {
        return {workspaceId: id, sessionIds: ids, title: title || "同名目录", path: path || "/home/test/" + id}
    }
    function listFor(view) { return findChild(view, "workspaceTreeList") }
    function indexFor(view, key) {
        const list = listFor(view)
        for (let i = 0; i < list.count; ++i)
            if (list.model.get(i).rowKey === key) return i
        return -1
    }
    function itemFor(view, key) {
        tryVerify(() => indexFor(view, key) >= 0)
        const list = listFor(view)
        const index = indexFor(view, key)
        list.positionViewAtIndex(index, ListView.Contain)
        list.forceLayout()
        tryVerify(() => list.itemAtIndex(index) !== null)
        return list.itemAtIndex(index)
    }
    function plusFor(view, id) {
        return itemFor(view, "w:" + id).addButton
    }

    function test_membershipUsesIdsNotDuplicateNamesOrPaths() {
        const host = engine()
        host.workspaces = [folder("a", ["a-session"]), folder("b", ["b-session"]), folder("empty", [])]
        addSession(host, "a-session", "", {cwd: "/home/test/b"})
        addSession(host, "b-session", "b")
        addSession(host, "loose", "", {cwd: "/home/test/a"})
        host.selectedSessionId = "b-session"
        const view = tree(host)
        const activated = spy(view, "sessionActivated")
        const a = itemFor(view, "s:a-session")
        const b = itemFor(view, "s:b-session")
        const loose = itemFor(view, "s:loose")
        compare(a.workspaceId, "a")
        compare(b.workspaceId, "b")
        compare(loose.workspaceId, "")
        compare(a.text, b.text)
        verify(!a.highlighted)
        verify(b.highlighted)
        verify(a.Accessible.description.indexOf("sessionId: a-session") >= 0)
        verify(b.Accessible.description.indexOf("workspaceId: b") >= 0)
        mouseClick(loose, 60, loose.height / 2)
        compare(activated.count, 1)
        compare(activated.signalArguments[0][0], "loose")
        compare(host.selections, 0)
        compare(host.selectedSessionId, "b-session")
        host.selectedSessionId = "a-session"
        tryCompare(a, "highlighted", true)
        verify(!b.highlighted)
        compare(itemFor(view, "w:").text, "无工作区")
        compare(itemFor(view, "w:empty").workspaceId, "empty")
    }

    function test_duplicateFolderExpansionSurvivesRenameAndReorder() {
        const host = engine()
        host.workspaces = [folder("a", ["one"]), folder("b", ["two"])]
        addSession(host, "one", "a")
        addSession(host, "two", "b")
        const view = tree(host)
        let a = itemFor(view, "w:a")
        const b = itemFor(view, "w:b")
        compare(a.text, b.text)
        verify(a.Accessible.description.indexOf("workspaceId: a") >= 0)
        verify(b.Accessible.description.indexOf("workspaceId: b") >= 0)
        a.forceActiveFocus()
        keyClick(Qt.Key_Space)
        tryVerify(() => indexFor(view, "s:one") === -1)
        verify(indexFor(view, "s:two") >= 0)
        host.workspaces = [folder("b", ["two"]), folder("a", ["one"], "重命名")]
        tryCompare(itemFor(view, "w:a"), "text", "重命名")
        a = itemFor(view, "w:a")
        verify(!a.expanded)
        verify(itemFor(view, "w:b").expanded)
        verify(indexFor(view, "s:one") === -1)
        a.forceActiveFocus()
        keyClick(Qt.Key_Right)
        tryVerify(() => indexFor(view, "s:one") >= 0)
    }

    function test_accessiblePressActionsUseCurrentIdsWithoutPointerPress() {
        const host = engine()
        host.workspaces = [folder("a", ["one"]), folder("b", ["two"])]
        addSession(host, "one", "a")
        addSession(host, "two", "b")
        host.selectedSessionId = "two"
        host.selectedWorkspaceId = "b"
        const view = tree(host)
        const sessions = spy(view, "newSessionRequested")
        const workspaces = spy(view, "workspaceRequested")
        const activated = spy(view, "sessionActivated")
        const a = itemFor(view, "w:a")
        a.Accessible.pressAction()
        tryVerify(() => indexFor(view, "s:one") === -1)
        verify(indexFor(view, "s:two") >= 0)
        const aPlus = plusFor(view, "a")
        aPlus.Accessible.pressAction()
        compare(sessions.count, 1)
        compare(sessions.signalArguments[0][0], "a")
        compare(sessions.signalArguments[0][1], aPlus)
        verify(!a.expanded)
        const unassignedPlus = plusFor(view, "")
        unassignedPlus.Accessible.pressAction()
        compare(sessions.count, 2)
        compare(sessions.signalArguments[1][0], "")
        compare(sessions.signalArguments[1][1], unassignedPlus)
        const create = findChild(view, "workspaceCreateButton")
        create.Accessible.pressAction()
        compare(workspaces.count, 1)
        compare(workspaces.signalArguments[0][0], "create")
        compare(workspaces.signalArguments[0][1], "")
        compare(workspaces.signalArguments[0][2], "")
        compare(workspaces.signalArguments[0][3], create)
        compare(sessions.count, 2)
        a.Accessible.pressAction()
        itemFor(view, "s:one").Accessible.pressAction()
        compare(activated.count, 1)
        compare(activated.signalArguments[0][0], "one")
        compare(host.selectedSessionId, "two")
        compare(host.selectedWorkspaceId, "b")
        compare(host.selections, 0)
        host.connected = false
        aPlus.Accessible.pressAction()
        unassignedPlus.Accessible.pressAction()
        create.Accessible.pressAction()
        compare(sessions.count, 2)
        compare(workspaces.count, 1)
    }

    function test_emptyAndUnassignedPlusAndWorkspaceCreateStayDistinct() {
        const host = engine()
        host.workspaces = [folder("empty", []), folder("other", [])]
        host.selectedWorkspaceId = "other"
        const view = tree(host)
        const sessions = spy(view, "newSessionRequested")
        const workspaces = spy(view, "workspaceRequested")
        const empty = itemFor(view, "w:empty")
        empty.forceActiveFocus()
        keyClick(Qt.Key_Left)
        verify(!empty.expanded)
        const emptyPlus = plusFor(view, "empty")
        mouseClick(emptyPlus)
        compare(sessions.count, 1)
        compare(sessions.signalArguments[0][0], "empty")
        compare(sessions.signalArguments[0][1], emptyPlus)
        verify(!empty.expanded)
        const loosePlus = plusFor(view, "")
        compare(loosePlus.Accessible.name, "在无工作区中新建会话")
        verify(loosePlus.Accessible.description.indexOf('workspaceId: ""') >= 0)
        mouseClick(loosePlus)
        compare(sessions.count, 2)
        compare(sessions.signalArguments[1][0], "")
        compare(sessions.signalArguments[1][1], loosePlus)
        const create = findChild(view, "workspaceCreateButton")
        create.forceActiveFocus()
        keyClick(Qt.Key_Return)
        compare(workspaces.count, 1)
        compare(workspaces.signalArguments[0][0], "create")
        compare(workspaces.signalArguments[0][1], "")
        compare(workspaces.signalArguments[0][2], "")
        compare(workspaces.signalArguments[0][3], create)
        compare(sessions.count, 2)
        compare(host.selectedWorkspaceId, "other")
        compare(host.selections, 0)
    }

    function test_headerBasenamesRetainFullAccessiblePathsAndIds() {
        const host = engine()
        host.workspaces = [folder("unix", [], "", "/home/alice/projects/code/"),
                           folder("windows", [], "C:\\Users\\alice\\code", "C:\\Users\\alice\\code")]
        host.workspaces = [Object.assign({}, host.workspaces[0], {title: ""}), host.workspaces[1]]
        const view = tree(host)
        const unix = itemFor(view, "w:unix")
        const windows = itemFor(view, "w:windows")
        compare(unix.text, "code")
        compare(windows.text, "code")
        verify(unix.Accessible.description.indexOf("/home/alice/projects/code/") >= 0)
        verify(unix.Accessible.description.indexOf("workspaceId: unix") >= 0)
        verify(windows.Accessible.description.indexOf("C:\\Users\\alice\\code") >= 0)
    }

    function test_keyboardActivationAndFocusFollowSessionIdentity() {
        const host = engine()
        host.workspaces = [folder("a", ["one", "two"]), folder("b", [])]
        addSession(host, "one", "a")
        addSession(host, "two", "a")
        const view = tree(host)
        const activated = spy(view, "sessionActivated")
        itemFor(view, "w:a").forceActiveFocus()
        keyClick(Qt.Key_Right)
        const one = itemFor(view, "s:one")
        tryCompare(one, "activeFocus", true)
        keyClick(Qt.Key_Return)
        compare(activated.count, 1)
        compare(activated.signalArguments[0][0], "one")
        host.workspaces = [folder("b", []), folder("a", ["two", "one"])]
        tryVerify(() => indexFor(view, "s:two") < indexFor(view, "s:one"))
        tryCompare(itemFor(view, "s:one"), "activeFocus", true)
        keyClick(Qt.Key_Left)
        tryCompare(itemFor(view, "w:a"), "activeFocus", true)
        keyClick(Qt.Key_Left)
        tryVerify(() => indexFor(view, "s:one") === -1)
        compare(host.selections, 0)
    }

    function test_keyboardSkipsPendingRowsAndDoesNotAssignUnknownMembership() {
        const host = engine()
        host.workspaces = [folder("a", ["one", "pending", "two"])]
        addSession(host, "one", "a")
        addSession(host, "two", "a")
        addSession(host, "unknown", "not-in-inventory")
        const view = tree(host)
        const one = itemFor(view, "s:one")
        const two = itemFor(view, "s:two")
        two.forceActiveFocus()
        keyClick(Qt.Key_Up)
        tryCompare(one, "activeFocus", true)
        keyClick(Qt.Key_Down)
        tryCompare(two, "activeFocus", true)
        const unknown = itemFor(view, "s:unknown")
        unknown.forceActiveFocus()
        keyClick(Qt.Key_Left)
        verify(unknown.activeFocus)
        verify(!itemFor(view, "w:").activeFocus)
    }

    function test_epochExpiresCollapsedStateAndPressedCreateIntent() {
        const host = engine()
        host.workspaces = [folder("a", ["one"])]
        addSession(host, "one", "a")
        const view = tree(host)
        const created = spy(view, "newSessionRequested")
        const toggle = itemFor(view, "w:a")
        toggle.forceActiveFocus()
        keyClick(Qt.Key_Left)
        tryVerify(() => indexFor(view, "s:one") === -1)
        const add = plusFor(view, "a")
        const point = add.mapToItem(view, add.width / 2, add.height / 2)
        mousePress(view, point.x, point.y)
        ++host.connectionEpoch
        mouseRelease(view, point.x, point.y)
        tryVerify(() => indexFor(view, "s:one") >= 0)
        verify(itemFor(view, "w:a").expanded)
        compare(created.count, 0)
        mouseClick(plusFor(view, "a"))
        compare(created.count, 1)
        compare(created.signalArguments[0][0], "a")
    }

    function test_lateInventoriesDoNotBecomeUnassignedOrLosePendingRows() {
        const host = engine()
        addSession(host, "known", "late", {cwd: "/home/test/late"})
        const view = tree(host)
        const known = itemFor(view, "s:known")
        verify(indexFor(view, "unknown") >= 0)
        verify(known.Accessible.description.indexOf("工作区归属待确认") >= 0)
        verify(known.Accessible.description.indexOf("workspaceId: late") >= 0)
        compare(indexFor(view, "w:late"), -1)
        host.workspaces = [folder("late", ["known", "pending"])]
        tryVerify(() => indexFor(view, "w:late") >= 0 && indexFor(view, "unknown") === -1)
        const pending = itemFor(view, "s:pending")
        verify(!pending.enabled)
        compare(pending.text, "pending")
        verify(pending.Accessible.description.indexOf("会话信息尚未到达") >= 0)
        addSession(host, "pending", "late", {title: "后来到达的会话"})
        tryCompare(itemFor(view, "s:pending"), "enabled", true)
        compare(itemFor(view, "s:pending").text, "后来到达的会话")
        compare(itemFor(view, "s:pending").workspaceId, "late")
        const activated = spy(view, "sessionActivated")
        mouseClick(itemFor(view, "s:pending"), 60, 16)
        compare(activated.count, 1)
        compare(activated.signalArguments[0][0], "pending")
    }

    function test_missingMembershipRoleStaysUnknownUntilWorkspaceListsId() {
        const host = engine()
        const session = createTemporaryObject(bareSessionFactory, testCase, {sessionId: "no-role"})
        host.sessionObjects[session.sessionId] = session
        host.sessions.append({sessionId: session.sessionId, title: session.title})
        const view = tree(host)
        const row = itemFor(view, "s:no-role")
        verify(indexFor(view, "unknown") >= 0)
        verify(row.Accessible.description.indexOf("工作区归属待确认") >= 0)
        verify(row.Accessible.description.indexOf('workspaceId: ""') === -1)
        host.workspaces = [folder("real", ["no-role"])]
        tryCompare(itemFor(view, "s:no-role"), "workspaceId", "real")
        verify(indexFor(view, "unknown") === -1)
        const noInventory = {workspaceId: "not-yet", title: "尚未同步", path: "/home/test/not-yet"}
        host.workspaces = [host.workspaces[0], noInventory]
        compare(itemFor(view, "p:not-yet").text, "会话列表尚未到达")
    }

    function test_summaryAndMembershipUpdatesKeepTheSameSessionIdentity() {
        const host = engine()
        host.workspaces = [folder("a", []), folder("b", [])]
        const session = addSession(host, "moving", "a", {cwd: "/home/test/old"})
        const view = tree(host)
        const activated = spy(view, "sessionActivated")
        const row = itemFor(view, "s:moving")
        row.forceActiveFocus()
        session.title = "更新后的会话"
        session.cwd = "/home/test/new"
        session.workspaceId = "b"
        host.sessions.set(0, {sessionId: "moving", title: session.title, workspaceId: "b",
                              cwd: session.cwd, archived: false})
        tryCompare(itemFor(view, "s:moving"), "workspaceId", "b")
        const moved = itemFor(view, "s:moving")
        compare(moved.text, "更新后的会话")
        verify(moved.Accessible.description.indexOf("/home/test/new") >= 0)
        verify(moved.Accessible.description.indexOf("workspaceId: b") >= 0)
        tryCompare(moved, "activeFocus", true)
        keyClick(Qt.Key_Return)
        compare(activated.count, 1)
        compare(activated.signalArguments[0][0], "moving")
        compare(host.selections, 0)
    }

    function test_sessionRemovedDuringPressCannotActivateReplacement() {
        const host = engine()
        const oldSession = addSession(host, "same-id", "")
        const view = tree(host)
        const activated = spy(view, "sessionActivated")
        const oldRow = itemFor(view, "s:same-id")
        const point = oldRow.mapToItem(view, 60, oldRow.height / 2)
        mousePress(view, point.x, point.y)
        const replacement = createTemporaryObject(sessionFactory, testCase, {sessionId: "same-id"})
        host.sessionObjects[oldSession.sessionId] = replacement
        host.sessions.setProperty(0, "title", "替换会话")
        mouseRelease(view, point.x, point.y)
        compare(activated.count, 0)
        wait(0)
        mouseClick(itemFor(view, "s:same-id"), 60, 16)
        compare(activated.count, 1)
        compare(activated.signalArguments[0][0], "same-id")
    }

    function test_timeLabelsComeOnlyFromSuppliedRealSessionActivity() {
        const host = engine()
        const session = addSession(host, "dated", "")
        const unknown = createTemporaryObject(bareSessionFactory, testCase, {sessionId: "undated"})
        host.sessionObjects[unknown.sessionId] = unknown
        host.sessions.append({sessionId: unknown.sessionId, title: unknown.title})
        const view = tree(host)
        const row = itemFor(view, "s:dated")
        const time = findChild(row, "workspaceSessionTime:dated")
        compare(time.text, "")
        verify(!time.visible)
        const day = 24 * 60 * 60 * 1000
        const now = 10 * day
        view.timeLabel = function(value) {
            return typeof value.lastActivity === "number" && value.lastActivity > 0
                    ? Math.floor((now - value.lastActivity) / day) + "天" : ""
        }
        compare(time.text, "")
        session.lastActivity = now - 2 * day
        tryCompare(time, "text", "2天")
        verify(time.visible)
        const undatedTime = findChild(itemFor(view, "s:undated"), "workspaceSessionTime:undated")
        compare(undatedTime.text, "")
        verify(!undatedTime.visible)
    }
}
