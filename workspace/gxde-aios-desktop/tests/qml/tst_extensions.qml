import QtQuick
import QtQuick.Controls
import QtTest
import Gxde.Desktop

TestCase {
    id: testCase
    name: "NativeExtensions"
    when: windowShown
    visible: true
    width: 640
    height: 900
    readonly property var extensionHost: host

    QtObject {
        id: host
        property int revision: 0
        property var recorded: []
        property bool working: false
        property string selectedMascot: ""
        property bool mascotEnabled: false
        onMascotEnabledChanged: { if (!mascotEnabled) { mascotSource = ""; mascotCredit = "" } }
        property string mascotSource: ""
        property string mascotCredit: ""
        property string mascotLicenseText: ""
        property string mascotError: ""
        signal invoked(string action, var args)
        signal contribution(string pkg, string surface, string id, string session, string message)
        function entriesForSlot(slot, session, message) {
            return slot === "message-footer" ? [{pkg: "owned", id: "copy", surface: "message.actions", label: "Copy", pluginTitle: "Owned plugin", available: true, reason: ""}] : []
        }
        function watchSlot(slot, session, message) { return slot + ":" + session + ":" + message }
        function unwatchSlot(token) {}
        function actionBusy(pkg, panel, action) { return working }
        function activateContribution(pkg, surface, id, session, message) { contribution(pkg, surface, id, session, message) }
        function invokePanel(action, args) { host.invoked(action, args) }
        function imageSource(pkg, source) { return "" }
        function selectMascot(id) { selectedMascot = id; if (!id) { mascotSource = ""; mascotCredit = "" } }
    }
    SignalSpy { id: invoked; target: host; signalName: "invoked" }
    SignalSpy { id: contributions; target: host; signalName: "contribution" }
    Component { id: slotComponent; ExtensionSlot { host: testCase.extensionHost; width: 320; slotName: "message-footer"; sessionId: "session-a"; messageId: "message-b" } }
    Component {
        id: viewComponent
        KitView {
            host: testCase.extensionHost
            packageName: "owned"
            panelId: "panel"
            width: 320
            document: ({type: "stack", children: []})
            onActionTriggered: (id, args) => host.invokePanel(id, args)
        }
    }
    Component { id: mascotComponent; MascotHost { host: testCase.extensionHost; width: 220 } }
    function findText(item, text) {
        if (item.text !== undefined && item.text === text) return item
        const children = item.children || []
        for (let i = 0; i < children.length; ++i) {
            const found = findText(children[i], text)
            if (found) return found
        }
        return null
    }
    function init() {
        invoked.clear()
        contributions.clear()
        host.working = false
        host.mascotEnabled = false
        host.selectedMascot = ""
        host.mascotSource = ""
        host.mascotCredit = ""
        host.mascotError = ""
        ++host.revision
    }
    function test_slotPreservesMessageContext() {
        const slot = createTemporaryObject(slotComponent, testCase)
        verify(slot)
        const button = findChild(slot, "extension-message-footer-copy")
        verify(button)
        mouseClick(button)
        compare(contributions.count, 1)
        compare(Array.from(contributions.signalArguments[0]), ["owned", "message.actions", "copy", "session-a", "message-b"])
        slot.messageId = "message-c"
        mouseClick(button)
        compare(contributions.signalArguments[1][4], "message-c")
        host.working = true
        ++host.revision
        tryCompare(button, "enabled", false)
        mouseClick(button)
        compare(contributions.count, 2)
        slot.slotName = "floating-panel"
        tryCompare(slot, "visible", false)
    }
    function test_nativeActionsUseBoundArgumentsAndPlainText() {
        const literal = "<b>Not host authorization</b>"
        const view = createTemporaryObject(viewComponent, testCase, {
            document: {type: "stack", children: [
                {type: "text", text: literal},
                {type: "actions", items: [{label: "Use row", action: {id: "pick", args: {row: 3, token: "bound"}}}]}
            ]}
        })
        verify(view)
        tryVerify(function() { return findText(view, literal) !== null })
        const text = findText(view, literal)
        compare(text.textFormat, Text.PlainText)
        tryVerify(function() { return findChild(view, "kit-action-pick") !== null })
        const button = findChild(view, "kit-action-pick")
        tryVerify(function() { return button.width > 0 && button.height >= 48 })
        mouseClick(button)
        compare(invoked.count, 1)
        compare(invoked.signalArguments[0][0], "pick")
        compare(invoked.signalArguments[0][1], {row: 3, token: "bound"})
        button.forceActiveFocus()
        keyClick(Qt.Key_Return)
        compare(invoked.count, 2)
        compare(Array.from(invoked.signalArguments[1]), ["pick", {row: 3, token: "bound"}])
        host.working = true
        ++host.revision
        tryCompare(button, "enabled", false)
        keyClick(Qt.Key_Space)
        compare(invoked.count, 2)
    }
    function test_nestedPanelLoadsControlsAndComparisonRows() {
        const view = createTemporaryObject(viewComponent, testCase, {
            document: {type: "stack", children: [{type: "row", children: [
                {type: "stack", children: [
                    {type: "metric", label: "Nested count", value: "7"},
                    {type: "actions", items: [{label: "Use nested row", action: {id: "nested", args: {row: 7}}}]}
                ]},
                {type: "compare", items: [{title: "Owned comparison", rows: [{label: "Nested key", value: "Nested value"}]}]}
            ]}]}
        })
        verify(view)
        tryVerify(function() { return findText(view, "Nested count") !== null })
        tryVerify(function() { return findText(view, "Nested key") !== null && findText(view, "Nested value") !== null })
        tryVerify(function() { return findChild(view, "kit-action-nested") !== null })
        const button = findChild(view, "kit-action-nested")
        tryVerify(function() { return button.width > 0 && button.height >= 48 })
        mouseClick(button)
        compare(invoked.count, 1)
        compare(Array.from(invoked.signalArguments[0]), ["nested", {row: 7}])
        view.document = {type: "stack", children: [{type: "row", children: [{type: "text", text: "Updated nested data"}]}]}
        tryVerify(function() { return findText(view, "Updated nested data") !== null })
        tryVerify(function() { return findChild(view, "kit-action-nested") === null })
    }
    function test_nestedPanelStopsAtDepthBudget() {
        let tree = {type: "actions", items: [{label: "Too deep", action: {id: "unreachable", args: {}}}]}
        for (let i = 0; i < 12; ++i) tree = {type: "stack", children: [tree]}
        const view = createTemporaryObject(viewComponent, testCase, {document: tree})
        verify(view)
        tryVerify(function() { return findChild(view, "kit-depth-limit") !== null })
        compare(findChild(view, "kit-action-unreachable"), null)
        compare(invoked.count, 0)
    }
    function test_confirmIsPluginActionNotMessageSend() {
        const view = createTemporaryObject(viewComponent, testCase, {
            document: {type: "confirm", id: "choose", confirmLabel: "Yes", cancelLabel: "No"}
        })
        verify(view)
        const yes = findChild(view, "kit-confirm-true"), no = findChild(view, "kit-confirm-false")
        tryVerify(function() { return yes && no && no.width > 0 && no.height >= 48 && (yes.x !== no.x || yes.y !== no.y) })
        mouseClick(yes)
        mouseClick(no)
        compare(invoked.count, 2)
        compare(Array.from(invoked.signalArguments[0]), ["choose", {confirmed: true}])
        compare(Array.from(invoked.signalArguments[1]), ["choose", {confirmed: false}])
        compare(contributions.count, 0)
    }
    function test_mascotMissingAndOffHaveNoPlaceholder() {
        const mascot = createTemporaryObject(mascotComponent, testCase)
        verify(mascot)
        compare(mascot.visible, false)
        host.selectedMascot = "missing"
        host.mascotError = "Missing disk pack"
        compare(mascot.visible, false)
        host.selectedMascot = "owned"
        host.mascotEnabled = true
        // Generated one-pixel RGBA red PNG, not a shipped or community artwork.
        host.mascotSource = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
        host.mascotCredit = "Owned red square · Author A\nLicense: CC0-1.0\nChanges: original"
        host.mascotError = ""
        const image = findChild(mascot, "mascot-image")
        tryCompare(image, "status", Image.Ready)
        tryCompare(mascot, "visible", true)
        const credit = findChild(mascot, "mascot-credit")
        compare(credit.text, host.mascotCredit)
        compare(credit.textFormat, Text.PlainText)
        host.mascotCredit = "Owned blue square · Author B\nLicense: MIT\nChanges: original"
        compare(credit.text, host.mascotCredit)
        const button = findChild(mascot, "mascot-off")
        verify(button)
        button.forceActiveFocus()
        keyClick(Qt.Key_Space)
        tryCompare(mascot, "visible", false)
        compare(host.mascotEnabled, false)
        compare(host.selectedMascot, "owned")
    }
}
