import QtQuick
import QtQuick.Controls
import QtTest
import "../../qml" as Product

TestCase {
    id: testCase
    name: "LiveComboBox"
    when: windowShown
    visible: true
    width: 900
    height: 900
    property var views: []

    Component {
        id: ownerFactory
        QtObject {
            property string sessionId: "session-a"
            property bool ready: true
            // Typed lists exercise Qt's reference-backed QVariantList wrappers,
            // including references retained by a consumer across NOTIFY.
            property list<var> availableModels: [
                {provider: "one", providerName: "Same", id: "shared", name: "Same"},
                {provider: "two", providerName: "Same", id: "shared", name: "Same"},
                {provider: "one", providerName: "Same", id: "other", name: "Same"}
            ]
            property var model: ({provider: "one", model: "shared"})
            property var permissions: ({currentValue: "read-only", options: [
                {value: "read-only", name: "Same"}, {value: "ask", name: "Same"}, {value: "full", name: "Same"}
            ]})
            property var context: ({})
            property var contextCapacity: ({})
            property var requestAccounting: ({})
            property var usage: ({})
            property list<var> targets: [
                {provider: "one", model: "shared", label: "Same"},
                {provider: "two", model: "shared", label: "Same"},
                {provider: "one", model: "other", label: "Same"}
            ]
            property int selectedIndex: 0
            property bool busy: false
            property bool writable: true
            property string cap: "1024"
            property string contextWindow: ""
            property bool contextWritable: true
            property bool hasContextOverride: false
            property string statusText: ""
            property int reads: 0
            property int saves: 0
            property var calls: []
            signal loaded()
            signal saveFinished()
            function open() { ++reads; loaded() }
            function close() {}
            function save(value) { ++saves }
            function select(index) {
                const row = targets[index]
                calls = calls.concat([{kind: "request", key: [row.provider, row.model]}])
                selectedIndex = index
            }
            function setModel(provider, id) {
                calls = calls.concat([{kind: "model", key: [provider, id]}])
                model = {provider: provider, model: id}
            }
            function setPermissionPreset(value) {
                calls = calls.concat([{kind: "permission", key: [value]}])
                permissions = {currentValue: value, options: permissions.options}
            }
            property var plugins: []
            property bool webExtensionsEnabled: false
            property url webExtensionUrl: ""
            property string mascotDirectory: ""
            property list<var> mascotPacks: [{id: "a", name: "Same"}, {id: "b", name: "Same"}]
            property string selectedMascot: "a"
            property bool mascotEnabled: true
            property int enabledWrites: 0
            onMascotEnabledChanged: ++enabledWrites
            property string mascotCredit: ""
            property string mascotLicenseText: ""
            property string mascotError: ""
            property string lastError: ""
            function selectMascot(id) {
                calls = calls.concat([{kind: "mascot", key: [id]}])
                selectedMascot = id
            }
        }
    }
    Component { id: sessionView; Product.ChatSessionInfo { width: 700 } }
    Component { id: requestView; Product.ModelRequestSettingsPage { width: 700; catalogController: null; editing: true } }
    Component { id: mascotView; Product.KitSettings { width: 700 } }

    function cleanup() {
        for (let i = views.length - 1; i >= 0; --i)
            views[i].destroy()
        views = []
        wait(0)
    }
    function findCombo(item, name) {
        if (item.popup !== undefined && item.currentIndex !== undefined && item.Accessible.name === name)
            return item
        const children = item.children || []
        for (let i = 0; i < children.length; ++i) {
            const found = findCombo(children[i], name)
            if (found) return found
        }
        return null
    }
    function make(kind) {
        const owner = createTemporaryObject(ownerFactory, testCase)
        verify(owner)
        let view
        let name
        if (kind === "request") {
            view = createTemporaryObject(requestView, testCase, {controller: owner})
            name = "请求设置模型"
        } else if (kind === "mascot") {
            view = createTemporaryObject(mascotView, testCase, {host: owner})
            name = "当前形象包 · Same · a"
        } else {
            view = createTemporaryObject(sessionView, testCase, {session: owner})
            name = kind === "model" ? "会话模型" : "会话权限策略"
        }
        verify(view)
        views.push(view)
        const box = findCombo(view, name)
        verify(box, name)
        waitForRendering(view)
        return {kind: kind, owner: owner, view: view, box: box, reads: owner.reads}
    }
    function rows(f) {
        if (f.kind === "request") return f.owner.targets
        if (f.kind === "model") return f.owner.availableModels
        if (f.kind === "permission") return f.owner.permissions.options
        return [{id: "", name: "不使用形象包"}].concat(f.owner.mascotPacks)
    }
    function key(kind, row) {
        if (!row) return null
        if (kind === "request") return [row.provider, row.model]
        if (kind === "model") return [row.provider, row.id]
        return [kind === "permission" ? row.value : row.id]
    }
    function selectedKey(f) {
        if (f.kind === "request") return key(f.kind, f.owner.targets[f.owner.selectedIndex])
        if (f.kind === "model") return [f.owner.model.provider, f.owner.model.model]
        if (f.kind === "permission") return [f.owner.permissions.currentValue]
        return [f.owner.selectedMascot]
    }
    function replaceRows(f, next) {
        if (f.kind === "request") {
            const selected = JSON.stringify(selectedKey(f))
            f.owner.targets = next
            f.owner.selectedIndex = next.findIndex(row => JSON.stringify(key(f.kind, row)) === selected)
        } else if (f.kind === "model") {
            f.owner.availableModels = next
        } else if (f.kind === "permission") {
            f.owner.permissions = {currentValue: f.owner.permissions.currentValue, options: next}
        } else {
            f.owner.mascotPacks = next.filter(row => row.id !== "")
        }
    }
    function consumerCases() {
        return ["request", "model", "permission", "mascot"].map(kind => ({tag: kind, kind: kind}))
    }
    function open(f) {
        if (!f.box.popup.visible) mouseClick(f.box)
        tryCompare(f.box.popup, "visible", true)
        f.box.forceActiveFocus(Qt.OtherFocusReason)
        wait(15)
    }
    function candidate(f) {
        open(f)
        keyClick(Qt.Key_Down)
        const index = f.kind === "mascot" ? 2 : 1
        compare(f.box.highlightedIndex, index)
        return key(f.kind, rows(f)[index])
    }
    function delegateAt(f, index) {
        const list = f.box.popup.contentItem
        list.positionViewAtIndex(index, ListView.Contain)
        tryVerify(() => list.itemAtIndex(index) !== null)
        return list.itemAtIndex(index)
    }
    function report(label, f) {
        console.log("LIVE_COMBO", label, f.kind, JSON.stringify({calls: f.owner.calls,
            reads: f.owner.reads, saves: f.owner.saves, enabledWrites: f.owner.enabledWrites,
            currentIndex: f.box.currentIndex, highlightedIndex: f.box.highlightedIndex,
            popup: f.box.popup.visible, focus: f.box.activeFocus, selected: selectedKey(f)}))
    }
    function passive(f) {
        report("passive", f)
        compare(f.owner.calls.length, 0)
        compare(f.owner.reads, f.reads)
        compare(f.owner.saves, 0)
        compare(f.owner.enabledWrites, 0)
    }
    function freshChoice(f, wanted) {
        if (f.box.popup.visible) keyClick(Qt.Key_Escape)
        open(f)
        const index = rows(f).findIndex(row => JSON.stringify(key(f.kind, row)) === JSON.stringify(wanted))
        verify(index >= 0)
        const option = delegateAt(f, index)
        verify(option.enabled)
        verify(option.Accessible.selectable)
        checkSelectedAccessibility(f)
        const before = f.owner.calls.length
        mouseClick(option)
        report("fresh", f)
        compare(f.owner.calls.length, before + 1)
        compare(f.owner.calls[before].key, wanted)
        compare(f.owner.saves, 0)
    }
    function checkSelectedAccessibility(f) {
        if (!f.box.popup.visible) return
        for (let i = 0; i < f.box.count; ++i) {
            const option = delegateAt(f, i)
            compare(option.Accessible.selected,
                    JSON.stringify(key(f.kind, rows(f)[i])) === JSON.stringify(selectedKey(f)))
            compare(option.Accessible.selectable, option.enabled)
        }
    }

    function test_keyboardReorder_data() { return consumerCases() }
    function test_keyboardReorder(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        const previous = rows(f)
        replaceRows(f, f.kind === "mascot" ? [previous[0], previous[2], previous[1]]
                                             : [previous[1], previous[2], previous[0]])
        wait(25)
        passive(f)
        if (f.box.popup.visible) {
            compare(key(f.kind, rows(f)[f.box.highlightedIndex]), wanted)
            checkSelectedAccessibility(f)
        } else {
            verify(f.box.activeFocus, "Invalidated picker must return focus to its live owner")
        }
        keyClick(Qt.Key_Return)
        report("reorder-confirm", f)
        verify(f.owner.calls.length <= 1)
        if (f.owner.calls.length) compare(f.owner.calls[0].key, wanted)
        else freshChoice(f, wanted)
    }
    function test_heldKeyboard_data() { return consumerCases() }
    function test_heldKeyboard(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        keyPress(Qt.Key_Return)
        const previous = rows(f)
        replaceRows(f, f.kind === "mascot" ? [previous[0], previous[2], previous[1]]
                                             : [previous[1], previous[2], previous[0]])
        wait(25)
        passive(f)
        keyRelease(Qt.Key_Return)
        report("held-key-release", f)
        verify(f.owner.calls.length <= 1)
        if (f.owner.calls.length) compare(f.owner.calls[0].key, wanted)
        else freshChoice(f, wanted)
    }
    function test_heldPointer_data() { return consumerCases() }
    function test_heldPointer(d) {
        const f = make(d.kind)
        open(f)
        const index = f.kind === "mascot" ? 2 : 1
        const wanted = key(f.kind, rows(f)[index])
        const option = delegateAt(f, index)
        const point = option.mapToItem(testCase, option.width / 2, option.height / 2)
        mousePress(testCase, point.x, point.y)
        const previous = rows(f)
        replaceRows(f, f.kind === "mascot" ? [previous[0], previous[2], previous[1]]
                                             : [previous[1], previous[2], previous[0]])
        wait(25)
        passive(f)
        mouseRelease(testCase, point.x, point.y)
        report("held-pointer-release", f)
        verify(f.owner.calls.length <= 1)
        if (f.owner.calls.length) compare(f.owner.calls[0].key, wanted)
        else freshChoice(f, wanted)
    }
    function test_removedCandidate_data() { return consumerCases() }
    function test_removedCandidate(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        keyPress(Qt.Key_Return)
        replaceRows(f, rows(f).filter(row => JSON.stringify(key(f.kind, row)) !== JSON.stringify(wanted)))
        wait(25)
        passive(f)
        keyRelease(Qt.Key_Return)
        report("removed-confirm", f)
        compare(f.owner.calls.length, 0)
        const remaining = rows(f)
        freshChoice(f, key(f.kind, remaining[remaining.length - 1]))
    }
    function test_ownerReplacement_data() { return consumerCases() }
    function test_ownerReplacement(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        keyPress(Qt.Key_Return)
        const next = createTemporaryObject(ownerFactory, testCase, {sessionId: "session-b"})
        if (f.kind === "request") f.view.controller = next
        else if (f.kind === "mascot") f.view.host = next
        else f.view.session = next
        wait(25)
        keyRelease(Qt.Key_Return)
        report("old-owner", f)
        compare(f.owner.calls.length, 0)
        f.owner = next
        f.reads = next.reads
        report("new-owner", f)
        compare(next.calls.length, 0)
        freshChoice(f, wanted)
    }
    function test_readinessEpoch_data() { return consumerCases().filter(row => row.kind !== "mascot") }
    function test_readinessEpoch(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        keyPress(Qt.Key_Return)
        if (f.kind === "request") f.owner.busy = true
        else f.owner.ready = false
        wait(15)
        if (f.box.popup.visible) {
            for (let i = 0; i < f.box.count; ++i) {
                const option = delegateAt(f, i)
                verify(!option.enabled)
                verify(!option.Accessible.selectable)
            }
        }
        if (f.kind === "request") f.owner.busy = false
        else f.owner.ready = true
        wait(15)
        keyRelease(Qt.Key_Return)
        report("ready-again", f)
        passive(f)
        freshChoice(f, wanted)
    }
    function test_equalSnapshot_data() { return consumerCases() }
    function test_equalSnapshot(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        keyPress(Qt.Key_Return)
        replaceRows(f, JSON.parse(JSON.stringify(rows(f))))
        wait(25)
        passive(f)
        keyRelease(Qt.Key_Return)
        report("equal-confirm", f)
        compare(f.owner.calls.length, 1)
        compare(f.owner.calls[0].key, wanted)
    }
    function test_removedSelection_data() { return consumerCases() }
    function test_removedSelection(d) {
        const f = make(d.kind)
        open(f)
        const selected = JSON.stringify(selectedKey(f))
        replaceRows(f, rows(f).filter(row => JSON.stringify(key(f.kind, row)) !== selected))
        wait(25)
        passive(f)
        compare(f.box.currentIndex, -1, "A missing selection must not masquerade as another row or Off")
    }

    function test_pointerInvalidation_data() {
        const cases = []
        for (const row of consumerCases()) {
            for (const change of ["remove", "owner", "disabled"]) {
                if (row.kind === "mascot" && change === "disabled") continue
                cases.push({tag: row.kind + "-" + change, kind: row.kind, change: change})
            }
        }
        return cases
    }
    function test_pointerInvalidation(d) {
        const f = make(d.kind)
        open(f)
        const index = f.kind === "mascot" ? 2 : 1
        const wanted = key(f.kind, rows(f)[index])
        const option = delegateAt(f, index)
        const point = option.mapToItem(testCase, option.width / 2, option.height / 2)
        mousePress(testCase, point.x, point.y)
        const oldOwner = f.owner
        if (d.change === "remove") {
            replaceRows(f, rows(f).filter(row => JSON.stringify(key(f.kind, row)) !== JSON.stringify(wanted)))
        } else if (d.change === "owner") {
            const next = createTemporaryObject(ownerFactory, testCase, {sessionId: "session-b"})
            if (f.kind === "request") f.view.controller = next
            else if (f.kind === "mascot") f.view.host = next
            else f.view.session = next
            f.owner = next
            f.reads = next.reads
        } else if (f.kind === "request") f.owner.busy = true
        else f.owner.ready = false
        wait(25)
        passive(f)
        if (d.change === "disabled") {
            if (f.box.popup.visible) {
                for (let i = 0; i < f.box.count; ++i) {
                    const row = delegateAt(f, i)
                    verify(!row.enabled)
                    verify(!row.Accessible.selectable)
                }
            }
            if (f.kind === "request") f.owner.busy = false
            else f.owner.ready = true
            wait(15)
        }
        mouseRelease(testCase, point.x, point.y)
        report("pointer-" + d.change, f)
        compare(oldOwner.calls.length, 0)
        compare(f.owner.calls.length, 0)
        const remaining = rows(f)
        freshChoice(f, d.change === "remove" ? key(f.kind, remaining[remaining.length - 1]) : wanted)
    }
    function test_equalPointer_data() { return consumerCases() }
    function test_equalPointer(d) {
        const f = make(d.kind)
        open(f)
        const index = f.kind === "mascot" ? 2 : 1
        const wanted = key(f.kind, rows(f)[index])
        const option = delegateAt(f, index)
        const point = option.mapToItem(testCase, option.width / 2, option.height / 2)
        mousePress(testCase, point.x, point.y)
        replaceRows(f, JSON.parse(JSON.stringify(rows(f))))
        wait(25)
        passive(f)
        mouseRelease(testCase, point.x, point.y)
        report("equal-pointer", f)
        compare(f.owner.calls.length, 1)
        compare(f.owner.calls[0].key, wanted)
    }
    function test_closedKeyboard_data() { return consumerCases() }
    function test_closedKeyboard(d) {
        const f = make(d.kind)
        f.box.forceActiveFocus(Qt.OtherFocusReason)
        const wanted = key(f.kind, rows(f)[f.kind === "mascot" ? 2 : 1])
        keyClick(Qt.Key_Down)
        report("closed-keyboard", f)
        compare(f.owner.calls.length, 1)
        compare(f.owner.calls[0].key, wanted)
        compare(f.box.popup.visible, false)
    }
    function test_referenceBackedReorder_data() {
        return [
            {tag: "request-keyboard", kind: "request", pointer: false},
            {tag: "request-pointer", kind: "request", pointer: true},
            {tag: "model-keyboard", kind: "model", pointer: false},
            {tag: "model-pointer", kind: "model", pointer: true}
        ]
    }
    function test_referenceBackedReorder(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        const retained = rows(f)
        const replacement = key(f.kind, retained[2])
        const selected = selectedKey(f)
        let point
        if (d.pointer) {
            const option = delegateAt(f, 1)
            point = option.mapToItem(testCase, option.width / 2, option.height / 2)
            mousePress(testCase, point.x, point.y)
        } else keyPress(Qt.Key_Return)
        // A stays selected at zero; only B and C swap. A changed selectedIndex
        // must not accidentally hide failure to snapshot the candidate's ID.
        replaceRows(f, [retained[0], retained[2], retained[1]])
        wait(25)
        compare(key(f.kind, retained[1]), replacement, "Fixture must retain a live Qt sequence reference")
        compare(selectedKey(f), selected)
        passive(f)
        if (d.pointer) mouseRelease(testCase, point.x, point.y)
        else keyRelease(Qt.Key_Return)
        report("reference-reorder", f)
        verify(f.owner.calls.length <= 1)
        if (f.owner.calls.length) compare(f.owner.calls[0].key, wanted, "B's confirmation must never submit C")
        else freshChoice(f, wanted)
    }
    function test_referenceBackedRoleChange_data() {
        const cases = []
        for (const gesture of test_referenceBackedReorder_data()) {
            for (const role of ["identity", "caption"])
                cases.push({tag: gesture.tag + "-" + role, kind: gesture.kind, pointer: gesture.pointer, role: role})
        }
        return cases
    }
    function test_referenceBackedRoleChange(d) {
        const f = make(d.kind)
        const wanted = candidate(f)
        const retained = rows(f)
        const updated = JSON.parse(JSON.stringify(retained[1]))
        const role = d.role === "identity" ? "provider" : (d.kind === "request" ? "label" : "name")
        updated[role] = d.role === "identity" ? "replacement" : "Renamed"
        let point
        if (d.pointer) {
            const option = delegateAt(f, 1)
            point = option.mapToItem(testCase, option.width / 2, option.height / 2)
            mousePress(testCase, point.x, point.y)
        } else keyPress(Qt.Key_Return)
        if (f.kind === "request") f.owner.targets[1] = updated
        else f.owner.availableModels[1] = updated
        wait(25)
        compare(retained[1][role], updated[role], "Role update must be visible through the retained Qt reference")
        passive(f)
        if (d.pointer) mouseRelease(testCase, point.x, point.y)
        else keyRelease(Qt.Key_Return)
        report("reference-role-" + d.role, f)
        if (d.role === "identity") {
            compare(f.owner.calls.length, 0, "The old candidate was replaced, not confirmed")
            freshChoice(f, key(f.kind, updated))
        } else {
            verify(f.owner.calls.length <= 1)
            if (f.owner.calls.length) compare(f.owner.calls[0].key, wanted)
            else freshChoice(f, wanted)
            open(f)
            compare(delegateAt(f, 1).text, f.kind === "request" ? "Renamed" : "Same / Renamed")
            checkSelectedAccessibility(f)
        }
    }
    function test_narrowRequestDisplaysFullModelAndKeepsIdentity() {
        const f = make("request")
        f.view.width = 216
        const model = "shared-" + "x".repeat(48) + "-end"
        const a = { provider: "one", model, accountLabel: "同名 · 00000001", label: "同名 · 00000001 / " + model }
        const b = { provider: "two", model, accountLabel: "同名 · 00000002", label: "同名 · 00000002 / " + model }
        f.owner.targets = [a, b]
        f.owner.selectedIndex = 0
        tryCompare(f.box, "displayText", a.label)
        const label = f.box.contentItem
        tryVerify(() => label.lineCount > 1 && !label.truncated && label.paintedHeight <= label.height + 1)
        open(f)
        const option = delegateAt(f, 1)
        compare(option.text, b.label)
        tryVerify(() => option.contentItem.lineCount > 1 && !option.contentItem.truncated
                      && option.contentItem.paintedHeight <= option.contentItem.height + 1)
        freshChoice(f, [b.provider, b.model])
        compare(f.box.displayText, b.label)
    }

    function test_mascotDuplicateLabelsFollowIdentity() {
        const f = make("mascot")
        const first = "example." + "a".repeat(44) + ".first"
        const second = "example." + "a".repeat(44) + ".second"
        const name = "Same %1 <name>"
        const a = {id: first, name}, b = {id: second, name}
        f.view.width = 216
        f.owner.mascotPacks = [a, b]
        f.owner.selectedMascot = first
        tryCompare(f.box, "displayText", name + " · " + first)
        compare(f.box.Accessible.name, "当前形象包 · " + f.box.displayText)
        tryVerify(() => f.box.contentItem.lineCount > 1 && !f.box.contentItem.truncated)
        open(f)
        for (const [i, row] of [a, b].entries()) {
            const option = delegateAt(f, i + 1)
            compare(option.text, name + " · " + row.id)
            compare(option.Accessible.name, option.text)
            compare(option.Accessible.selected, row.id === first)
        }
        replaceRows(f, [b, a])
        tryCompare(f.box, "currentIndex", 2)
        compare(f.box.displayText, name + " · " + first)
        passive(f)
        freshChoice(f, [second])
        compare(f.box.displayText, name + " · " + second)
        compare(f.box.Accessible.name, "当前形象包 · " + f.box.displayText)
        replaceRows(f, [b])
        tryCompare(f.box, "displayText", name)
        compare(f.box.Accessible.name, "当前形象包")
        compare(f.owner.selectedMascot, second)
        compare(f.owner.calls.length, 1)
    }

    function test_mascotOffIsARealIdentity() {
        const f = make("mascot")
        candidate(f)
        replaceRows(f, JSON.parse(JSON.stringify(rows(f))))
        wait(25)
        passive(f)
        freshChoice(f, [""])
        compare(f.owner.selectedMascot, "")
        compare(f.owner.mascotEnabled, false)
        compare(f.owner.enabledWrites, 1)
    }
}
