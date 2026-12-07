import QtQuick
import QtTest
import QtQuick.Controls.Gxde 1.0 as GX
import Gxde.Desktop 1.0 as App

Item {
    id: surface
    width: 600; height: 440

    GX.Button { id: opener; text: "Review link" }
    App.ExternalLinkDialog {
        id: confirmation
        transientParent: surface.Window.window
        availableArea: Qt.rect(0, 0, 480, 360)
    }
    SignalSpy { id: handedOff; target: confirmation; signalName: "openRequested" }

    TestCase {
        name: "ExternalLinkReview"
        when: windowShown
        function init() {
            handedOff.clear()
            surface.Window.window.requestActivate()
            opener.forceActiveFocus(Qt.TabFocusReason)
            tryVerify(() => surface.Window.window.active && opener.activeFocus)
        }
        function cleanup() { if (confirmation.visible) confirmation.close() }

        function test_secondRequestCannotReplaceAddressBeingReviewed() {
            const first = "https://one.example.invalid/notes/%2F?x=a%26b#original"
            confirmation.review(first, surface.Window.window)
            tryCompare(confirmation, "active", true)
            tryVerify(() => confirmation.standardButton(GX.DialogButtonBox.Cancel).activeFocus)
            confirmation.review("https://two.example.invalid/different", surface.Window.window)
            const shown = findChild(confirmation.contentItem, "linkDestinationText")
            verify(shown)
            compare(shown.text, first)
            compare(handedOff.count, 0)
            const yes = confirmation.standardButton(GX.DialogButtonBox.Open)
            mouseClick(yes)
            tryCompare(confirmation, "visible", false)
            compare(handedOff.count, 1)
            compare(handedOff.signalArguments[0][0], first)
        }

        function test_nonWebLinkRemainsCopyOnly() {
            const mail = "mailto:reader@example.invalid"
            confirmation.review(mail, surface.Window.window)
            tryCompare(confirmation, "active", true)
            compare(findChild(confirmation.contentItem, "linkDestinationText").text, mail)
            verify(!confirmation.standardButton(GX.DialogButtonBox.Open))
            mouseClick(confirmation.standardButton(GX.DialogButtonBox.Cancel))
            tryCompare(confirmation, "visible", false)
            tryVerify(() => opener.activeFocus)
            compare(handedOff.count, 0)
        }
    }
}
