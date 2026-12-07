import QtQuick
import QtTest
import "../../qml" as Product

TestCase {
    id: testCase
    name: "SidebarManagement"
    when: windowShown
    visible: true
    width: 780
    height: 720
    property var views: []

    // View-only fixture for the production DshManagement QML contract. No wire
    // protocol or storage is implemented here; W6 owns real-host readback tests.
    Component {
        id: controllerFactory
        QtObject {
            property QtObject transport: QtObject {
                property bool authenticated: true
                property url origin: "https://host-a.invalid"
            }
            property QtObject session: QtObject {
                property string sessionId: "session-a"
                property string title: "Session A"
                property string cwd: "/fixture/project-a"
                property string agentPreset: "preset-a"
                property bool ready: true
            }
            property int scopeRevision: 0
            property string scopeLabel: session ? "当前会话：" + session.title : "请选择会话"
            property var skills: []
            property bool skillsAvailable: false
            property string skillsState: "unknown"
            property bool busy: false
            property string error: ""
            readonly property bool memoryAvailable: false
            readonly property bool skillsWritable: false
            property bool opened: false
            property int requests: 0
            function retire() {
                ++scopeRevision
                skills = []
                skillsAvailable = false
                skillsState = "unknown"
                busy = false
                error = ""
            }
            function open() { opened = true; refresh() }
            function close() { opened = false; retire() }
            function refresh() {
                retire()
                if (!opened || !transport.authenticated || !session || !session.ready) return
                ++requests
                busy = true
                skillsState = "loading"
            }
            function respond(rows, failure) {
                skills = failure ? [] : rows
                error = failure
                skillsAvailable = !failure
                busy = false
                skillsState = failure ? "error" : "ready"
            }
        }
    }
    Component {
        id: sessionFactory
        QtObject {
            property string sessionId: "session-b"
            property string title: "Session B"
            property string cwd: "/fixture/project-b"
            property string agentPreset: "preset-b"
            property bool ready: true
        }
    }
    Component { id: viewFactory; Product.ChatManagementView {} }
    SignalSpy { id: closed; signalName: "closeRequested" }

    function row(name, modelInvocable) {
        return {id: name, name: name, description: "Description for " + name,
                modelInvocable: modelInvocable, path: "/fixture/skills/" + name + "/SKILL.md"}
    }
    function make(pageName, width, height) {
        const owner = createTemporaryObject(controllerFactory, testCase)
        verify(owner)
        const view = createTemporaryObject(viewFactory, testCase, {
            controller: owner, page: pageName || "skills", width: width || 760, height: height || 680
        })
        verify(view)
        views.push(view)
        return {owner: owner, view: view}
    }
    function control(view, name) {
        const item = findChild(view, name)
        verify(item, name)
        return item
    }
    function cleanup() {
        closed.target = null
        closed.clear()
        for (let i = views.length - 1; i >= 0; --i) views[i].destroy()
        views = []
        wait(0)
    }

    function test_loadingFailureAndReturnedEmptyAreDistinct() {
        const f = make()
        const status = control(f.view, "managementState")
        const list = control(f.view, "managementSkills")
        const countLabel = control(f.view, "managementReadOnly")
        compare(countLabel.visible, false)
        verify(status.text.indexOf("正在") >= 0)
        verify(status.text.indexOf("未返回") < 0)
        f.owner.respond([], "当前宿主拒绝读取技能目录")
        compare(status.text, "当前宿主拒绝读取技能目录")
        compare(list.count, 0)
        compare(countLabel.visible, false)
        f.owner.refresh()
        f.owner.respond([], "")
        verify(status.text.indexOf("未返回") >= 0)
        compare(countLabel.visible, true)
        compare(countLabel.text, "可用技能：0 项")
    }

    function test_unsupportedIsNotAnEmptyCatalogueOrAnOrdinaryError() {
        const f = make()
        f.owner.retire()
        const status = control(f.view, "managementState")
        verify(status.text.indexOf("尚未读取") >= 0)
        f.owner.error = "unavailable native capability"
        f.owner.skillsState = "unsupported"
        verify(status.text.indexOf("不支持") >= 0)
        verify(status.text.indexOf("未返回") < 0)
        compare(control(f.view, "managementSkills").count, 0)
        compare(control(f.view, "managementReadOnly").visible, false)
    }

    function test_retiredCatalogueReturnsKeyboardFocusToThePage() {
        const f = make()
        f.owner.respond([row("retired-skill", true)], "")
        const list = control(f.view, "managementSkills")
        tryCompare(list, "count", 1)
        list.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Home)
        tryCompare(list, "activeFocus", true)
        f.owner.retire()
        tryCompare(control(f.view, "managementBack"), "activeFocus", true)
        compare(list.count, 0)
    }

    function test_offlineHidesThePreviousHostRows() {
        const f = make()
        f.owner.respond([row("host-a-skill", true)], "")
        const list = control(f.view, "managementSkills")
        tryCompare(list, "count", 1)
        // Authentication can notify before the controller retires its rows.
        f.owner.transport.authenticated = false
        tryCompare(list, "count", 0)
        verify(control(f.view, "managementState").text.indexOf("离线") >= 0)
        compare(control(f.view, "managementRefresh").enabled, false)
    }

    function test_invocationPolicyIsNotAnEnabledFlag() {
        const f = make()
        f.owner.respond([row("user-only", false), row("model-and-user", true)], "")
        const list = control(f.view, "managementSkills")
        tryCompare(list, "count", 2)
        compare(control(f.view, "managementReadOnly").text, "可用技能：2 项")
        list.positionViewAtIndex(0, ListView.Contain)
        tryVerify(() => !!findChild(f.view, "managementInvocation_user-only"))
        compare(control(f.view, "managementInvocation_user-only").text, "仅用户可调用")
        const before = f.owner.requests
        const userOnly = control(f.view, "managementSkill_user-only")
        mouseClick(userOnly)
        keyClick(Qt.Key_Space)
        compare(f.owner.requests, before)
        compare(f.owner.skills[0].modelInvocable, false)
        list.positionViewAtIndex(1, ListView.Contain)
        tryVerify(() => !!findChild(f.view, "managementInvocation_model-and-user"))
        compare(control(f.view, "managementInvocation_model-and-user").text, "模型可调用")
    }

    function test_heldRefreshCannotCrossScope_data() {
        return [{tag: "host", change: "host"}, {tag: "session", change: "session"},
                {tag: "cwd", change: "cwd"}, {tag: "preset", change: "preset"},
                {tag: "host-A-B-A", change: "return"}]
    }
    function test_heldRefreshCannotCrossScope(data) {
        const f = make()
        f.owner.respond([row("same-name", true)], "")
        const refresh = control(f.view, "managementRefresh")
        refresh.forceActiveFocus(Qt.TabFocusReason)
        tryCompare(refresh, "activeFocus", true)
        keyPress(Qt.Key_Space)
        compare(refresh.pressed, true)
        f.owner.retire()
        if (data.change === "host" || data.change === "return")
            f.owner.transport.origin = "https://host-b.invalid"
        else if (data.change === "session")
            f.owner.session = createTemporaryObject(sessionFactory, f.owner)
        else if (data.change === "cwd")
            f.owner.session.cwd = "/fixture/project-b"
        else
            f.owner.session.agentPreset = "preset-b"
        if (data.change === "return") {
            f.owner.retire()
            f.owner.transport.origin = "https://host-a.invalid"
        }
        // The new scope has already returned before the old gesture releases.
        f.owner.respond([row("same-name", false)], "")
        compare(refresh.enabled, true)
        compare(refresh.pressed, true)
        const before = f.owner.requests
        keyRelease(Qt.Key_Space)
        compare(f.owner.requests, before)
        keyClick(Qt.Key_Space)
        compare(f.owner.requests, before + 1)
    }

    function test_controllerReplacementDoesNotRetargetPointerRelease() {
        const f = make()
        f.owner.respond([row("same-name", true)], "")
        const refresh = control(f.view, "managementRefresh")
        mousePress(refresh)
        const replacement = createTemporaryObject(controllerFactory, testCase)
        verify(replacement)
        f.view.controller = replacement
        replacement.respond([row("same-name", false)], "")
        const before = replacement.requests
        mouseRelease(refresh)
        compare(replacement.requests, before)
        compare(f.owner.opened, false)
        compare(control(f.view, "managementState").text, "")
    }

    function test_memoryDoesNotClaimAnEmptyStoreOrLoadTheSkillsCatalogue() {
        const f = make("memory")
        compare(f.owner.requests, 0)
        compare(f.owner.opened, false)
        const status = control(f.view, "managementState")
        const description = control(f.view, "managementDescription")
        const viewport = control(f.view, "managementSkills")
        compare(viewport.Accessible.role, Accessible.Pane)
        compare(viewport.Accessible.name, "记忆管理面板")
        verify(description.visible)
        compare(description.text, "当前主机不支持记忆管理。")
        compare(status.visible, false)
        compare(control(f.view, "managementRefresh").visible, false)
        compare(control(f.view, "managementReadOnly").visible, false)
        f.view.page = "skills"
        f.owner.respond([row("available", true)], "")
        compare(description.text, "可以查看当前会话的技能，但不能在这里启用或停用。")
        compare(viewport.Accessible.role, Accessible.List)
        compare(viewport.Accessible.name, "当前会话可用的技能（只读）")
        const before = f.owner.requests
        f.view.page = "memory"
        compare(f.owner.opened, false)
        compare(f.owner.requests, before)
        compare(description.text, "当前主机不支持记忆管理。")
        compare(status.visible, false)
        compare(viewport.Accessible.role, Accessible.Pane)
        compare(viewport.Accessible.name, "记忆管理面板")
    }

    function test_hideRetiresRowsAndReopenWaitsForTheHost() {
        const f = make()
        f.owner.respond([row("old-result", true)], "")
        f.view.visible = false
        compare(f.owner.opened, false)
        const before = f.owner.requests
        f.view.visible = true
        compare(f.owner.requests, before + 1)
        compare(control(f.view, "managementSkills").count, 0)
        verify(control(f.view, "managementState").text.indexOf("正在") >= 0)
        f.owner.respond([row("new-result", false)], "")
        compare(control(f.view, "managementSkills").count, 1)
    }

    function test_keyboardReachesLastSkillInNarrowViewAndReturns() {
        const f = make("skills", 340, 360)
        const rows = []
        for (let i = 0; i < 24; ++i) rows.push(row("skill-" + i, i % 2 === 0))
        f.owner.respond(rows, "")
        const list = control(f.view, "managementSkills")
        tryCompare(list, "count", rows.length)
        list.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_End)
        tryCompare(list, "currentIndex", rows.length - 1)
        tryVerify(() => !!list.currentItem)
        const point = list.currentItem.mapToItem(list, 0, 0)
        verify(point.y < list.height && point.y + list.currentItem.height > 0)
        compare(list.currentItem.text, "/skill-23")
        closed.target = f.view
        keyClick(Qt.Key_Escape)
        compare(closed.count, 1)
    }
}
