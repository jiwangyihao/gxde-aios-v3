import QtQuick
import QtQml.Models
import QtTest
import Gxde.Desktop 1.0 as App

TestCase {
    id: suite
    name: "XiaoAiChatSidebar"
    when: windowShown
    visible: true
    width: 250
    height: 480

    QtObject {
        id: extensions
        property int revision: 0
        function entriesForSlot(slot, sessionId, messageId) { return [] }
        function watchSlot(slot, sessionId, messageId) { return "sidebar-test" }
        function unwatchSlot(token) {}
    }
    Component {
        id: fixture
        Item {
            id: host
            width: suite.width; height: suite.height
            property alias view: nav
            property alias sessions: rows
            property string selectedSessionId: "one"
            property var selectedSession: sessionForId(selectedSessionId)
            property string selectedWorkspaceId: ""
            property var workspaces: []
            property bool connected: true
            property int connectionEpoch: 1
            property bool deletionSupported: false
            property string deletionHint: ""
            property bool deletionPending: false
            property var deletionResults: []
            property int selections: 0
            property var creates: []
            property var openedPage: null
            property Item settingsOpener: null
            property int portalRequests: 0
            signal sessionRemoved(string id)
            signal sessionOrderFailed(string id, string reason)
            ListModel { id: rows; dynamicRoles: true }
            function sessionForId(id) {
                for (let i = 0; i < rows.count; ++i)
                    if (rows.get(i).sessionId === id) return rows.get(i).session
                return null
            }
            function selectSession(id) { ++selections; selectedSessionId = id }
            function add(id, title, stamp) {
                const session = {sessionId: id, workspaceId: "", title: title}
                if (stamp !== undefined) session.updatedAtMs = stamp
                rows.append({sessionId:id, workspaceId:"", title:title, cwd:"", archived:false,
                             running:false, unread:false, status:"idle", orderMovable:false,
                             pinRank:2147483647, pinned:false, pinnable:true,
                             manualRank:rows.count, session:session})
            }
            App.ChatNavigation {
                id: nav
                anchors.fill: parent
                engine: host
                extensions: suite.noExtensions
                onNewSessionRequested: workspaceId => host.creates = host.creates.concat([workspaceId])
                onSettingsRequested: opener => host.settingsOpener = opener
                onManagementRequested: (page, opener) => host.openedPage = {page:page, opener:opener}
                onPortalRequested: ++host.portalRequests
            }
        }
    }
    readonly property var noExtensions: extensions
    function test_primaryRoutesDoNotCreateOrChangeConversation() {
        const host = createTemporaryObject(fixture, suite)
        verify(host)
        host.add("one", "同名会话", undefined)
        const nav = host.view
        const newChat = findChild(nav, "newSessionSidebarButton")
        const mode = findChild(nav, "sidebarModeSwitch")
        const memory = findChild(nav, "sidebarMemory"), skills = findChild(nav, "sidebarSkills")
        const settings = findChild(nav, "sidebarSettings")
        for (const b of [newChat, mode, memory, skills, settings]) verify(b.visible && b.enabled)
        mouseClick(memory); compare(host.openedPage.page, "memory"); compare(host.openedPage.opener, memory)
        mouseClick(skills); compare(host.openedPage.page, "skills"); compare(host.openedPage.opener, skills)
        mouseClick(settings); compare(host.settingsOpener, settings)
        mouseClick(mode); verify(nav.codeMode)
        for (const button of [memory, skills]) verify(button.visible && button.enabled)
        mouseClick(memory); compare(host.openedPage.page, "memory"); compare(host.openedPage.opener, memory)
        mouseClick(skills); compare(host.openedPage.page, "skills"); compare(host.openedPage.opener, skills)
        mouseClick(mode); verify(!nav.codeMode)
        compare(host.creates.length, 0); compare(host.selections, 0); compare(host.selectedSessionId, "one")
        mouseClick(newChat); compare(host.creates, [""])
    }
    function test_sessionIdentityAndRightAlignedHostTime() {
        const host = createTemporaryObject(fixture, suite)
        verify(host)
        const clock = Date.UTC(2026, 11, 8, 12, 0)
        host.view.nowMs = clock
        host.add("one", "同名会话", clock - 49 * 60000)
        host.add("two", "同名会话", clock - 86400000)
        host.add("unknown", "未知时间", undefined)
        const list = findChild(host.view, "sessionList")
        tryCompare(list, "count", 3)
        list.forceLayout()
        const a = list.itemAtIndex(0), b = list.itemAtIndex(1), missing = list.itemAtIndex(2)
        compare(a.sessionId, "one"); compare(b.sessionId, "two"); compare(missing.sessionId, "unknown")
        verify(a.highlighted && !b.highlighted)
        const ageA = findChild(a, "sidebarSessionTime"), ageB = findChild(b, "sidebarSessionTime")
        verify(ageA && ageB); compare(ageA.text, "49 分钟"); compare(ageB.text, "1 天")
        compare(findChild(missing, "sidebarSessionTime").text, "")
        verify(ageA.mapToItem(a, 0, 0).x > a.width / 2)
        mouseClick(b, b.width / 2, b.height / 2)
        compare(host.selectedSessionId, "two"); compare(host.selections, 1)
        verify(b.highlighted && !a.highlighted)
        compare(host.creates.length, 0)
    }
    function test_keyboardReachesOffscreenNamesakeWithoutOpeningUntilActivated() {
        const host = createTemporaryObject(fixture, suite)
        verify(host)
        host.add("one", "同名会话")
        for (let i = 0; i < 32; ++i) host.add("middle-" + i, "会话 " + i)
        host.add("last", "同名会话")
        const nav = host.view, list = findChild(nav, "sessionList")
        tryCompare(list, "count", 34)
        list.forceLayout()
        const first = list.itemAtIndex(0)
        verify(first && list.contentHeight > list.height)
        const skills = findChild(nav, "sidebarSkills")
        skills.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Tab)
        tryCompare(first, "activeFocus", true)
        keyClick(Qt.Key_End)
        tryVerify(() => list.currentItem && list.currentItem.sessionId === "last" && list.currentItem.activeFocus)
        const last = list.currentItem, top = last.mapToItem(list, 0, 0).y
        verify(top >= 0 && top + last.height <= list.height + 1)
        compare(last.Accessible.name, "打开会话：同名会话")
        compare(last.Accessible.selected, false)
        keyClick(Qt.Key_Up)
        compare(list.currentItem.sessionId, "middle-31")
        keyClick(Qt.Key_Down)
        compare(list.currentItem.sessionId, "last")
        keyClick(Qt.Key_Home)
        compare(list.currentItem.sessionId, "one")
        keyClick(Qt.Key_End)
        compare(host.selectedSessionId, "one")
        compare(host.selections, 0)
        keyClick(Qt.Key_Space)
        compare(host.selectedSessionId, "last")
        compare(host.selections, 1)
        verify(list.currentItem.Accessible.selected)
        const mode = findChild(nav, "sidebarModeSwitch")
        mode.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space); compare(nav.codeMode, true)
        keyClick(Qt.Key_Space); compare(nav.codeMode, false)
        tryVerify(() => {
            const item = list.currentItem
            if (!item || item.sessionId !== "last") return false
            const y = item.mapToItem(list, 0, 0).y
            return y >= 0 && y + item.height <= list.height + 1
        })
        verify(mode.activeFocus)
        compare(host.selections, 1)
        compare(list.currentItem.sessionId, "last")
        verify(list.currentItem.Accessible.selected)
        compare(host.creates.length, 0)
    }
    function test_moreStaysByKeyboardOpenerAndSkipsChatOnlyActions() {
        const host = createTemporaryObject(fixture, suite)
        verify(host)
        const nav = host.view, more = findChild(nav, "sidebarMore"), menu = findChild(nav, "sidebarMoreMenu")
        const mode = findChild(nav, "sidebarModeSwitch")
        mouseClick(mode)
        verify(nav.codeMode)
        mouseMove(suite, 2, 2)
        more.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        tryCompare(menu, "opened", true)
        const todo = findChild(nav, "todoSidebarButton"), portal = findChild(nav, "portalSidebarButton")
        const bottom = todo.mapToItem(more, todo.width / 2, todo.height)
        verify(bottom.y <= 1 && bottom.y >= -20, "Last row must be adjacent to the footer, not the pointer")
        keyClick(Qt.Key_Down)
        tryCompare(portal, "activeFocus", true)
        keyClick(Qt.Key_Escape)
        tryCompare(menu, "visible", false)
        tryCompare(more, "activeFocus", true)
        compare(host.portalRequests, 0)
        keyClick(Qt.Key_Down)
        tryCompare(menu, "opened", true)
        keyClick(Qt.Key_Down)
        tryCompare(portal, "activeFocus", true)
        keyClick(Qt.Key_Return)
        tryCompare(host, "portalRequests", 1)
    }
    function test_chatActionsRemainUsableAfterReturningFromCode() {
        const host = createTemporaryObject(fixture, suite)
        verify(host)
        const nav = host.view, more = findChild(nav, "sidebarMore"), menu = findChild(nav, "sidebarMoreMenu")
        const mode = findChild(nav, "sidebarModeSwitch"), search = findChild(nav, "sessionSearch")
        mouseClick(mode)
        mouseClick(mode)
        verify(!nav.codeMode)
        more.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        tryCompare(menu, "opened", true)
        keyClick(Qt.Key_Return)
        tryCompare(search, "activeFocus", true)
        keyClick(Qt.Key_A)
        compare(search.text, "a")
        more.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Space)
        tryCompare(menu, "opened", true)
        keyClick(Qt.Key_Down)
        keyClick(Qt.Key_Return)
        tryCompare(nav, "multiSelect", true)
        verify(nav.listToolsOpen)
        compare(search.text, "a")
    }
    function test_settingsStayAtBottomWhileSessionListScrolls() {
        const host = createTemporaryObject(fixture, suite)
        verify(host)
        for (let i=0; i<32; ++i) host.add("s"+i, "会话 "+i, undefined)
        const nav=host.view, list=findChild(nav,"sessionList"), settings=findChild(nav,"sidebarSettings")
        tryVerify(() => list.contentHeight>list.height && settings.y>=0)
        const top = settings.mapToItem(nav,0,0).y
        verify(top >= nav.height - settings.height - 2*nav.padding)
        mouseWheel(list,list.width/2,list.height/2,0,-720)
        tryVerify(() => list.contentY>list.originY)
        compare(settings.mapToItem(nav,0,0).y,top)
        mouseClick(settings);compare(host.settingsOpener,settings)
    }
}
