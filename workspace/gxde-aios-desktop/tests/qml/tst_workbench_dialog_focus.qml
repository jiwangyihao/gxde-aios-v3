import QtQuick
import QtQuick.Controls
import QtTest
import QtQuick.Controls.Gxde 1.0 as GX
import Gxde.Desktop 1.0 as App

Item {
    id: page
    width: 500; height: 360
    property int opens: 0
    property int continuations: 0

    Column {
        GX.Button {
            id: nextAction
            text: "Continue"
            onClicked: ++page.continuations
        }
        Loader {
            id: row
            sourceComponent: GX.Button {
                text: "Preview"
                onClicked: {
                    ++page.opens
                    preview.openFor({kind: "text", name: "Selected item", text: "Original body"})
                }
            }
        }
    }
    App.AttachmentPreviewDialog {
        id: preview
        title: "Preview"
        transientParent: page.Window.window
    }
    SignalSpy { id: declined; target: preview; signalName: "rejected" }
    SignalSpy { id: accepted; target: preview; signalName: "accepted" }

    TestCase {
        name: "WorkbenchDialogFocus"
        when: windowShown

        function init() {
            row.active = true
            row.item.enabled = true
            page.opens = page.continuations = 0
            declined.clear()
            accepted.clear()
        }
        function cleanup() { if (preview.visible) preview.close() }

        function test_returnToOwner_data() {
            return [{tag: "live", remove: false, disable: false},
                    {tag: "disabled-escape", remove: false, disable: true},
                    {tag: "removed-close", remove: true, disable: false}]
        }
        function test_returnToOwner(data) {
            const owner = page.Window.window
            owner.requestActivate()
            row.item.forceActiveFocus(Qt.TabFocusReason)
            tryVerify(() => owner.active && row.item.activeFocus)
            keyClick(Qt.Key_Space)
            tryCompare(preview, "active", true)
            const closeButton = preview.standardButton(DialogButtonBox.Close)
            closeButton.forceActiveFocus(Qt.TabFocusReason)
            tryCompare(preview, "activeFocusItem", closeButton)
            compare(page.opens, 1)
            if (data.remove) {
                row.active = false
                tryVerify(() => !row.item)
                preview.close()  // Native close; no button decision.
            } else {
                if (data.disable) {
                    row.item.enabled = false
                    compare(row.item.enabled, false)
                }
                keyClick(Qt.Key_Escape)
            }
            tryCompare(preview, "visible", false)
            const lostSource = data.remove || data.disable
            const target = lostSource ? nextAction : row.item
            tryCompare(owner, "active", true)
            tryCompare(owner, "activeFocusItem", target)
            compare(declined.count, 1)
            compare(accepted.count, 0)
            compare(page.opens, 1)
            compare(page.continuations, 0)
            if (lostSource) {
                keyClick(Qt.Key_Space)
                compare(page.continuations, 1)
                compare(page.opens, 1)
                compare(preview.visible, false)
            }
        }
    }
}
