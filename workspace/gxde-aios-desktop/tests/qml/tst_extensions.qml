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
        property string mascotShortCredit: ""
        property var mascotArtwork: ({})
        property bool darkTheme: false
        signal copyRequested(string text)
        property string mascotLicenseText: ""
        property string mascotError: ""
        signal invoked(string action, var args)
        signal contribution(string pkg, string surface, string id, string session, string message)
        function entriesForSlot(slot, session, message) {
            if (slot === "message-footer") return [{pkg: "owned", id: "copy", surface: "message.actions", label: "Copy", pluginTitle: "Owned plugin", available: true, reason: ""}]
            if (slot === "topbar") return [{pkg: "owned", id: "toggle-pin", surface: "session.actions", label: "Pin", pluginTitle: "Owned plugin", available: !!session, reason: session ? "" : "Select session"}]
            if (slot === "composer") return [{pkg: "owned", id: "insert-ws", surface: "composer.actions", label: "Insert", pluginTitle: "Owned plugin", available: true, reason: ""}]
            if (slot === "settings") return [{pkg: "owned", id: "todo-overview", surface: "panels", label: "Todos", pluginTitle: "Owned plugin", available: true, reason: ""}]
            if (slot === "floating-panel") return [{pkg: "owned", id: "portal-staging", surface: "panels", label: "Staging", pluginTitle: "Owned plugin", available: !!session || true, reason: ""}]
            return []
        }
        function watchSlot(slot, session, message) { return slot + ":" + session + ":" + message }
        function unwatchSlot(token) {}
        function actionBusy(pkg, panel, action) { return working }
        function activateContribution(pkg, surface, id, session, message) { contribution(pkg, surface, id, session, message) }
        function invokePanel(action, args) { host.invoked(action, args) }
        function imageSource(pkg, source) { return "" }
        function selectMascot(id) { selectedMascot = id; if (!id) { mascotSource = ""; mascotCredit = "" } }
    }
    QtObject {
        id: panelHost
        property int revision: 0
        property var panel: ({})
        property bool panelVisible: false
        property bool panelBusy: false
        property string lastError: ""
        property int reloadRequests: 0
        property int closeRequests: 0
        signal attempted(string viewToken, string action, var args)
        signal invoked(string viewToken, string action, var args)
        function actionBusy(pkg, panelId, action) { return false }
        function imageSource(pkg, source) { return "" }
        function invokePanel(viewToken, action, args) {
            attempted(viewToken, action, args)
            if (!panelVisible || panelBusy || panel.outcomeUnknown || !viewToken || viewToken !== panel.viewToken) return
            panelHost.invoked(viewToken, action, args)
        }
        function refreshPanel() { ++reloadRequests; panelBusy = true; ++revision }
        function closePanel() { ++closeRequests; panelVisible = false; panel = ({}); ++revision }
    }
    SignalSpy { id: panelAttempts; target: panelHost; signalName: "attempted" }
    SignalSpy { id: panelInvoked; target: panelHost; signalName: "invoked" }
    Component { id: panelComponent; KitPanel { host: panelHost; selectedSessionId: "session-a"; transientParent: testCase.Window.window } }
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
    function panelDocument(viewToken) {
        return {pkg: "owned", id: "panel", title: "Owned panel", viewToken: viewToken, sessionId: "session-a",
            rendered: {type: "stack", children: [
                {type: "actions", items: [{label: "Use row", action: {id: "pick", args: {row: 3, token: "bound"}}}]},
                {type: "confirm", id: "choose", confirmLabel: "Yes", cancelLabel: "No"}
            ]}}
    }
    function init() {
        invoked.clear()
        contributions.clear()
        panelAttempts.clear()
        panelInvoked.clear()
        panelHost.panelVisible = false
        panelHost.panelBusy = false
        panelHost.panel = ({})
        panelHost.lastError = ""
        panelHost.reloadRequests = 0
        panelHost.closeRequests = 0
        ++panelHost.revision
        host.working = false
        host.mascotEnabled = false
        host.selectedMascot = ""
        host.mascotSource = ""
        host.mascotCredit = ""
        host.mascotShortCredit = ""
        host.mascotError = ""
        ++host.revision
    }
    function cleanup() {
        panelHost.panelVisible = false
        panelHost.panel = ({})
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
        slot.slotName = "sidebar"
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
    function test_readOnlyRowsAndCurrentAction_data() {
        return [{tag: "list", kind: "list"}, {tag: "steps", kind: "steps"}]
    }
    function test_readOnlyRowsAndCurrentAction(data) {
        const title = "Read only: " + "long label with spaces ".repeat(4)
        const detail = "Keep <literal> & %1"
        const status = "Waiting for another item to finish before proceeding"
        const active = "Continue this item"
        const view = createTemporaryObject(viewComponent, testCase, {width: 174, document: {
            type: data.kind, items: [
                {title: "Previous", action: {id: "previous"}},
                {title, subtitle: detail, status},
                {title: active, subtitle: "Only this item", status: "Ready", action: {id: "next", args: {item: "second"}}}
            ]}})
        verify(view)
        tryVerify(() => findText(view, active) !== null)
        const previous = findText(view, "Previous"), next = findText(view, active)
        const text = findText(view, title), caption = findText(view, detail), state = findText(view, status)
        verify(text && caption && state)
        tryVerify(() => text.lineCount > 1 && state.lineCount > 1)
        compare(caption.textFormat, Text.PlainText)
        for (let parent = text; parent && parent !== view; parent = parent.parent)
            verify(!(parent instanceof AbstractButton), "A read-only item is text, not a disabled or empty button")
        compare(next.Accessible.name, active)
        compare(next.Accessible.description, "Only this item\nReady")
        previous.forceActiveFocus(Qt.TabFocusReason)
        keyClick(Qt.Key_Tab)
        tryVerify(() => next.activeFocus)
        compare(invoked.count, 0)
        keyClick(Qt.Key_Space)
        compare(invoked.count, 1)
        compare(Array.from(invoked.signalArguments[0]), ["next", {item: "second"}])
        host.working = true
        ++host.revision
        tryVerify(() => !next.enabled)
        keyClick(Qt.Key_Return)
        compare(invoked.count, 1)
    }

    function test_optionActivationWaitsForHost_data() {
        return [{tag: "single", multi: false}, {tag: "multiple", multi: true}]
    }

    function test_optionActivationWaitsForHost(data) {
        const view = createTemporaryObject(viewComponent, testCase, {
            document: {type: "options", id: "pick", multi: data.multi,
                options: [{label: "First choice", value: "a"}, {label: "Second choice", value: "b"}],
                selected: data.multi ? ["a"] : "a"}
        })
        const first = findText(view, "First choice"), second = findText(view, "Second choice")
        verify(first && second)
        compare(first.checked, true)
        compare(second.checked, false)
        let changes = 0
        first.checkedChanged.connect(() => ++changes)
        second.checkedChanged.connect(() => ++changes)
        first.forceActiveFocus(Qt.TabFocusReason)
        keyClick(data.multi ? Qt.Key_Tab : Qt.Key_Down)
        tryVerify(() => second.activeFocus)
        compare(invoked.count, 0)
        keyClick(Qt.Key_Space)
        compare(invoked.count, 1)
        compare(Array.from(invoked.signalArguments[0]), ["pick", data.multi ? {values: ["a", "b"]} : {value: "b"}])
        compare(changes, 0)
        compare(first.checked, true)
        compare(second.checked, false)
        if (data.multi) {
            mouseClick(first)
            compare(invoked.count, 2)
            compare(Array.from(invoked.signalArguments[1]), ["pick", {values: []}])
            compare(changes, 0)
        }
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
    function test_longPanelKeyboardNavigationKeepsActionsInView() {
        const tail = "Last ‹row›: <b>原文</b> & %2"
        const children = Array.from({length: 16}, (_, i) => ({type: "text", text: "Line " + i + " — " + tail}))
        children.push({type: "text", text: tail},
                      {type: "actions", items: [{label: "Use last row", action: {id: "pick", args: {value: tail}}}]})
        const dialog = createTemporaryObject(panelComponent, testCase, {frameWidth: 360, frameHeight: 320})
        verify(dialog)
        panelHost.panel = {pkg: "owned", id: "detail", viewToken: "long-view", rendered: {type: "stack", children}}
        panelHost.panelVisible = true
        tryVerify(() => dialog.active && findText(dialog.contentItem, tail) !== null)
        const last = findText(dialog.contentItem, tail)
        const reload = findChild(dialog.contentItem, "reloadExtensionPanel")
        const action = findChild(dialog.contentItem, "kit-action-pick")
        verify(last && reload && action)
        let viewport = last.parent
        while (viewport && !(viewport instanceof Flickable)) viewport = viewport.parent
        verify(viewport)
        const inView = item => {
            const bounds = item.mapToItem(viewport, Qt.rect(0, 0, item.width, item.height))
            return item.visible && item.height > 0 && bounds.y >= -1 && bounds.y + bounds.height <= viewport.height + 1
        }
        const close = dialog.standardButton(DialogButtonBox.Close)
        close.forceActiveFocus(Qt.TabFocusReason)
        tryCompare(dialog, "activeFocusItem", close)
        tryVerify(() => viewport.contentHeight > viewport.height * 2 && !inView(last))
        const top = viewport.contentY
        keyClick(Qt.Key_PageDown)
        tryVerify(() => viewport.contentY > top + 1)
        keyClick(Qt.Key_End)
        tryVerify(() => inView(last) && inView(reload))
        keyClick(Qt.Key_PageUp)
        tryVerify(() => !inView(reload))
        keyClick(Qt.Key_Home)
        tryVerify(() => Math.abs(viewport.contentY - top) < 1)
        for (let i = 0; i < 8 && !action.activeFocus; ++i) keyClick(Qt.Key_Tab)
        tryVerify(() => action.activeFocus && inView(action))
        keyClick(Qt.Key_End)
        tryVerify(() => action.activeFocus && inView(action) && inView(reload))
        keyClick(Qt.Key_Home)
        tryVerify(() => Math.abs(viewport.contentY - top) < 1 && !inView(action) && !action.activeFocus)
        keyClick(Qt.Key_Return)
        keyClick(Qt.Key_Space)
        compare(panelAttempts.count, 0, "Paging away must disarm the offscreen action")
        compare(panelHost.closeRequests, 0)
        for (let i = 0; i < 8 && !action.activeFocus; ++i) keyClick(Qt.Key_Tab)
        tryVerify(() => action.activeFocus && inView(action))
        compare(panelAttempts.count, 0)
        compare(panelHost.reloadRequests, 0)
        keyClick(Qt.Key_Return)
        compare(panelInvoked.count, 1)
        compare(Array.from(panelInvoked.signalArguments[0]), ["long-view", "pick", {value: tail}])
    }

    function test_readingFocusRequiresUniqueLiveAction_data() {
        return [{tag: "unique", oldCopies: 1, newCopies: 1, scope: "live", restore: true},
                {tag: "old-ambiguous", oldCopies: 2, newCopies: 1, scope: "live", restore: false},
                {tag: "new-ambiguous", oldCopies: 1, newCopies: 2, scope: "live", restore: false},
                {tag: "new-subscription", oldCopies: 1, newCopies: 1, scope: "reopened", restore: false}]
    }
    function test_readingFocusRequiresUniqueLiveAction(d) {
        function document(token, scope, copies) {
            const rows = Array.from({length: copies}, () => ({label: "Same", action: {id: "inspect", args: {item: "A"}}}))
            return {pkg: "owned", id: "panel", sessionId: "s", readingScope: scope, viewToken: token,
                    rendered: {type: "actions", items: rows}}
        }
        panelHost.panel = document("before", "live", d.oldCopies)
        panelHost.panelVisible = true
        const dialog = createTemporaryObject(panelComponent, testCase, {selectedSessionId: "s"})
        tryVerify(() => dialog.active && findChild(dialog.contentItem, "kit-action-inspect") !== null)
        const original = findChild(dialog.contentItem, "kit-action-inspect")
        original.forceActiveFocus(Qt.TabFocusReason)
        tryCompare(dialog, "activeFocusItem", original)
        panelHost.panel = document("after", d.scope, d.newCopies)
        const close = dialog.standardButton(DialogButtonBox.Close)
        tryVerify(() => {
            const current = findChild(dialog.contentItem, "kit-action-inspect")
            return current && current !== original && (d.restore ? current.activeFocus : close.activeFocus)
        })
        waitForRendering(dialog.contentItem)
        compare(panelAttempts.count, 0)
        if (d.restore) {
            keyClick(Qt.Key_Return)
            compare(panelInvoked.count, 1)
            compare(Array.from(panelInvoked.signalArguments[0]), ["after", "inspect", {item: "A"}])
        } else {
            compare(dialog.activeFocusItem, close)
        }
    }

    function test_panelReplacementDoesNotRetargetHeldKey() {
        panelHost.panel = panelDocument("document-a")
        panelHost.panelVisible = true
        const dialog = createTemporaryObject(panelComponent, testCase)
        verify(dialog)
        tryCompare(dialog, "visible", true)
        tryVerify(function() { return findChild(dialog.contentItem, "kit-action-pick") !== null })
        const oldButton = findChild(dialog.contentItem, "kit-action-pick")
        tryVerify(function() { return oldButton.width > 0 && oldButton.height >= 48 })
        oldButton.forceActiveFocus()
        keyClick(Qt.Key_Return)
        compare(panelInvoked.count, 1)
        compare(Array.from(panelInvoked.signalArguments[0]), ["document-a", "pick", {row: 3, token: "bound"}])
        oldButton.forceActiveFocus()
        keyPress(Qt.Key_Space)
        verify(oldButton.down)
        const attemptsBeforeReplacement = panelAttempts.count
        // Identical content is still a different confirmed session. Do not let
        // a key release from the old control borrow the replacement's token.
        panelHost.panel = Object.assign({}, panelHost.panel, {viewToken: "document-b", sessionId: "session-b"})
        dialog.selectedSessionId = "session-b"
        ++panelHost.revision
        tryCompare(dialog, "activeFocusItem", dialog.standardButton(DialogButtonBox.Close))
        keyRelease(Qt.Key_Space)
        tryVerify(function() { return findChild(dialog.contentItem, "kit-action-pick") !== null })
        compare(panelInvoked.count, 1)
        compare(dialog.activeFocusItem, dialog.standardButton(DialogButtonBox.Close))
        compare(panelHost.closeRequests, 0)
        for (let i = attemptsBeforeReplacement; i < panelAttempts.count; ++i)
            compare(panelAttempts.signalArguments[i][0], "document-a")
        const currentButton = findChild(dialog.contentItem, "kit-action-pick")
        tryVerify(function() { return currentButton.width > 0 && currentButton.height >= 48 })
        currentButton.forceActiveFocus()
        keyClick(Qt.Key_Return)
        compare(panelInvoked.count, 2)
        compare(Array.from(panelInvoked.signalArguments[1]), ["document-b", "pick", {row: 3, token: "bound"}])
        compare(contributions.count, 0)
    }
    function test_panelCancelAndEscapeKeepTheirDocumentContext() {
        panelHost.panel = panelDocument("document-a")
        panelHost.panelVisible = true
        const dialog = createTemporaryObject(panelComponent, testCase)
        verify(dialog)
        tryCompare(dialog, "visible", true)
        tryVerify(function() { return findChild(dialog.contentItem, "kit-confirm-false") !== null })
        const cancel = findChild(dialog.contentItem, "kit-confirm-false")
        tryVerify(function() { return cancel.width > 0 && cancel.height >= 48 })
        cancel.forceActiveFocus()
        keyClick(Qt.Key_Space)
        compare(panelInvoked.count, 1)
        compare(Array.from(panelInvoked.signalArguments[0]), ["document-a", "choose", {confirmed: false}])
        compare(panelHost.panelVisible, true)
        const confirm = findChild(dialog.contentItem, "kit-confirm-true")
        verify(confirm)
        confirm.forceActiveFocus()
        keyClick(Qt.Key_Space)
        compare(panelInvoked.count, 2)
        compare(Array.from(panelInvoked.signalArguments[1]), ["document-a", "choose", {confirmed: true}])
        cancel.forceActiveFocus()
        keyPress(Qt.Key_Space)
        keyClick(Qt.Key_Escape)
        keyRelease(Qt.Key_Space)
        tryCompare(dialog, "visible", false)
        compare(panelHost.panelVisible, false)
        compare(panelHost.closeRequests, 1)
        compare(panelInvoked.count, 2)
        panelHost.panel = panelDocument("document-b")
        panelHost.panelVisible = true
        tryCompare(dialog, "visible", true)
        tryVerify(function() { return findChild(dialog.contentItem, "kit-confirm-false") !== null })
        const replacementCancel = findChild(dialog.contentItem, "kit-confirm-false")
        replacementCancel.forceActiveFocus()
        keyClick(Qt.Key_Space)
        compare(panelInvoked.count, 3)
        compare(Array.from(panelInvoked.signalArguments[2]), ["document-b", "choose", {confirmed: false}])
        compare(contributions.count, 0)
    }
    function test_panelReloadWaitsForConfirmedReplacement() {
        panelHost.panel = {pkg: "owned", id: "panel", title: "Owned panel", viewToken: "", outcomeUnknown: true,
            error: "Action outcome unknown. Reload panel before using another action."}
        panelHost.panelVisible = true
        const dialog = createTemporaryObject(panelComponent, testCase)
        verify(dialog)
        tryCompare(dialog, "visible", true)
        compare(findChild(dialog.contentItem, "kit-action-pick"), null)
        const reload = findChild(dialog.contentItem, "reloadExtensionPanel")
        verify(reload)
        tryVerify(() => dialog.active && reload.visible && reload.enabled && reload.width > 0 && reload.height > 0)
        reload.forceActiveFocus(Qt.TabFocusReason)
        tryCompare(dialog, "activeFocusItem", reload)
        keyClick(Qt.Key_Space)
        compare(panelHost.reloadRequests, 1)
        compare(panelHost.panelBusy, true)
        tryCompare(reload, "enabled", false)
        keyClick(Qt.Key_Space)
        compare(panelHost.reloadRequests, 1)
        compare(panelAttempts.count, 0)
        panelHost.panel = panelDocument("recovered-document")
        panelHost.panelBusy = false
        ++panelHost.revision
        tryVerify(function() { return findChild(dialog.contentItem, "kit-action-pick") !== null })
        const button = findChild(dialog.contentItem, "kit-action-pick")
        tryVerify(function() { return button.width > 0 && button.height >= 48 })
        button.forceActiveFocus()
        keyClick(Qt.Key_Return)
        compare(panelInvoked.count, 1)
        compare(Array.from(panelInvoked.signalArguments[0]), ["recovered-document", "pick", {row: 3, token: "bound"}])
        compare(contributions.count, 0)
    }
    function test_mascotMissingAndOffHaveNoPlaceholder() {
        const mascot = createTemporaryObject(mascotComponent, testCase)
        verify(mascot)
        compare(mascot.visible, false)
        host.selectedMascot = "missing"
        host.mascotError = "Missing disk pack"
        compare(mascot.visible, false)
        showOwnedMascot(mascot)
        const credit = findChild(mascot, "mascot-credit")
        compare(credit.text, host.mascotShortCredit)
        verify(!credit.text.includes("Changes:"))
        compare(credit.textFormat, Text.PlainText)
        host.mascotShortCredit = "Owned blue square · Author B\nMIT"
        compare(credit.text, host.mascotShortCredit)
        const button = findChild(mascot, "mascot-off")
        verify(button)
        button.forceActiveFocus()
        tryCompare(button, "activeFocus", true)
        keyClick(Qt.Key_Space)
        tryCompare(mascot, "visible", false)
        compare(host.mascotEnabled, false)
        compare(host.selectedMascot, "owned")
    }
    function showOwnedMascot(mascot) {
        host.selectedMascot = "owned"
        host.mascotEnabled = true
        // Generated one-pixel RGBA red PNG; not a distributed artwork.
        host.mascotSource = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
        host.mascotCredit = "Owned red square · Author A\nLicense: CC0-1.0\nChanges: original"
        host.mascotShortCredit = "Owned red square · Author A\nCC0-1.0"
        host.mascotError = ""
        tryCompare(findChild(mascot, "mascot-image"), "status", Image.Ready)
        tryCompare(mascot, "visible", true)
    }
    function test_mascotUrlOnlyOpensDetails() {
        const mascot = createTemporaryObject(mascotComponent, testCase)
        verify(mascot)
        showOwnedMascot(mascot)
        // URL-only artwork has no bundled notice, but its source and license remain reachable.
        host.mascotArtwork = { name: "Owned red square", author: "Author A", license: "CC0-1.0",
                               copyright: "Test author", changes: "Original", path: "red.png",
                               source: "https://example.invalid/work", licenseUrl: "https://example.invalid/terms" }
        compare(host.mascotLicenseText, "")
        const details = findChild(mascot, "mascot-license")
        verify(details.visible && details.enabled)
        mouseClick(details)
        const dialog = findChild(mascot, "mascotLicenseDialog")
        for (const key of [Qt.Key_Return, Qt.Key_Enter]) {
            tryCompare(dialog, "visible", true)
            dialog.close()
            tryCompare(details, "activeFocus", true)
            keyClick(key, Qt.ControlModifier)
            compare(dialog.visible, false)
            keyClick(key, key === Qt.Key_Enter ? Qt.KeypadModifier : Qt.NoModifier)
        }
        tryCompare(dialog, "visible", true)
        verify(findChild(dialog.contentItem, "mascotLicenseDetails").text.includes(host.mascotArtwork.licenseUrl))
        dialog.close()
        tryCompare(dialog, "visible", false)
        // Closing the native detail window restores its opener on the next event turn.
        tryCompare(details, "activeFocus", true)
    }
    function test_fourRemainingSlotsRenderAndTrigger() {
        const slot = createTemporaryObject(slotComponent, testCase, {slotName: "topbar", sessionId: "", messageId: ""})
        verify(slot)
        const pinButton = findChild(slot, "extension-topbar-toggle-pin")
        verify(pinButton)
        compare(pinButton.enabled, false)
        mouseClick(pinButton)
        compare(contributions.count, 0)
        slot.sessionId = "session-a"
        tryVerify(() => {
            const next = findChild(slot, "extension-topbar-toggle-pin")
            return next && next.enabled
        })
        mouseClick(findChild(slot, "extension-topbar-toggle-pin"))
        compare(contributions.count, 1)
        compare(Array.from(contributions.signalArguments[0]), ["owned", "session.actions", "toggle-pin", "session-a", ""])
        slot.slotName = "composer"
        const composerButton = findChild(slot, "extension-composer-insert-ws")
        verify(composerButton && composerButton.enabled)
        mouseClick(composerButton)
        compare(contributions.count, 2)
        compare(Array.from(contributions.signalArguments[1]), ["owned", "composer.actions", "insert-ws", "session-a", ""])
        slot.slotName = "settings"
        const settingsButton = findChild(slot, "extension-settings-todo-overview")
        verify(settingsButton && settingsButton.enabled)
        mouseClick(settingsButton)
        compare(contributions.count, 3)
        compare(Array.from(contributions.signalArguments[2]), ["owned", "panels", "todo-overview", "session-a", ""])
        slot.slotName = "floating-panel"
        slot.sessionId = ""
        const floatingButton = findChild(slot, "extension-floating-panel-portal-staging")
        verify(floatingButton && floatingButton.enabled)
        mouseClick(floatingButton)
        compare(contributions.count, 4)
        compare(Array.from(contributions.signalArguments[3]), ["owned", "panels", "portal-staging", "", ""])
    }
    function test_panelSessionScopeGuards() {
        panelHost.panel = panelDocument("tok-a")
        panelHost.panelVisible = true
        const dialog = createTemporaryObject(panelComponent, testCase, {selectedSessionId: "session-b"})
        verify(dialog)
        tryCompare(panelHost, "closeRequests", 1)
        tryCompare(dialog, "visible", false)
        dialog.selectedSessionId = "session-a"
        panelHost.panel = panelDocument("tok-reopened")
        panelHost.panelVisible = true
        tryVerify(() => dialog.active && findChild(dialog.contentItem, "kit-action-pick") !== null)
        const oldAction = findChild(dialog.contentItem, "kit-action-pick")
        oldAction.forceActiveFocus()
        keyPress(Qt.Key_Space)
        dialog.selectedSessionId = ""
        compare(oldAction.enabled, false)
        keyRelease(Qt.Key_Space)
        tryCompare(panelHost, "closeRequests", 2)
        compare(panelAttempts.count, 0)
        const globalDoc = Object.assign({}, panelDocument("tok-float"), {sessionId: ""})
        panelHost.panel = globalDoc
        panelHost.panelVisible = true
        tryCompare(dialog, "visible", true)
        dialog.selectedSessionId = "session-c"
        compare(panelHost.closeRequests, 2)
        compare(dialog.visible, true)
    }
}
