import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

GX.GXAbstractDialog {
    id: dialog
    default property alias bodyData: body.data
    property alias standardButtons: buttons.standardButtons
    property real contentPadding: 16
    // Hidden sibling dialogs must not compete for the active window's Cancel shortcut.
    closeOnEscape: activeFocusItem !== null
    signal accepted()
    signal rejected()

    function standardButton(which) { return buttons.standardButton(which) }
    function accept() { finish(true) }
    function reject() { finish(false) }
    function finish(confirmed) {
        if (!visible || life.decided) return
        life.decided = true
        if (confirmed) accepted()
        else rejected()
        close()
    }
    onOpened: {
        life.decided = false
        life.opener = transientParent ? transientParent.activeFocusItem : null
    }
    onClosed: {
        const target = life.opener
        life.opener = null
        if (!life.decided) {
            life.decided = true
            rejected()
        }
        // Restore keyboard input only to the live, visible owner of this modal.
        if (target && target.visible && target.enabled && transientParent && transientParent.visible
                && target.Window.window === transientParent) {
            transientParent.requestActivate()
            target.forceActiveFocus(Qt.BacktabFocusReason)
        }
    }
    frameData: [
        QtObject {
            id: life
            property Item opener: null
            property bool decided: true
        },
        ColumnLayout {
            anchors.fill: parent
            spacing: 0
            // Let the focused child handle Escape first (for example an open picker).
            Keys.onEscapePressed: event => {
                event.accepted = dialog.closeOnEscape && event.modifiers === Qt.NoModifier
                if (event.accepted) dialog.reject()
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.margins: dialog.contentPadding
                visible: text.length > 0
                text: dialog.title
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.weight: Font.DemiBold
                color: GX.GxdePalette.dialogTitle
                Accessible.role: Accessible.Heading
            }
            Item {
                id: body
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.leftMargin: dialog.contentPadding
                Layout.rightMargin: dialog.contentPadding
                Layout.bottomMargin: dialog.contentPadding
            }
            GX.DialogButtonBox {
                id: buttons
                Layout.fillWidth: true
                visible: count > 0
                cornerRadius: dialog.frameRadius
                onAccepted: dialog.accept()
                onRejected: dialog.reject()
            }
        }
    ]
}
