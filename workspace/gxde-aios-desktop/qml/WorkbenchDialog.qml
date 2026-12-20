import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import QtQuick.Templates as T
import "ShellMetrics.js" as Metrics

GX.GXAbstractDialog {
    id: dialog
    default property alias bodyData: body.data
    property alias standardButtons: buttons.standardButtons
    property real contentPadding: 16
    enableBlurWindow: {
        // Settings and extension panels can sit between the dialog and the shell.
        for (let owner = transientParent; owner; owner = owner.transientParent) {
            if ("dialogMaterialWanted" in owner) return owner.dialogMaterialWanted
        }
        return true
    }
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
        life.owner = transientParent
        life.opener = life.owner ? life.owner.activeFocusItem : null
    }
    onClosed: {
        const owner = life.owner
        let target = life.opener
        life.owner = null
        life.opener = null
        if (!life.decided) {
            life.decided = true
            rejected()
        }
        if (visible || !owner || owner !== transientParent || !owner.visible) return
        if (!life.available(target, owner)) {
            // A delegate may disappear while the modal is open. Keep a live tab stop
            // chosen by the owner, otherwise use the owner's current Qt tab order.
            target = owner.activeFocusItem
            if (!life.available(target, owner) || !target.activeFocusOnTab)
                target = owner.contentItem.nextItemInFocusChain(true)
        }
        if (life.available(target, owner)) {
            owner.requestActivate()
            target.forceActiveFocus(Qt.BacktabFocusReason)
        }
    }
    frameData: [
        QtObject {
            id: life
            property QtObject owner: null
            property Item opener: null
            property bool decided: true
            function available(item, window) {
                return item && item !== window.contentItem && item.Window.window === window
                        && item.visible && item.enabled
            }
        },
        // GXTK7's standard actions paint hover and press, but not keyboard focus.
        Rectangle {
            readonly property T.Button action: dialog.activeFocusItem instanceof T.Button
                                               ? dialog.activeFocusItem : null
            parent: action
            visible: action !== null && action.visualFocus
            anchors.fill: parent
            anchors.margins: Metrics.focusWidth
            z: 1
            color: "transparent"
            border.width: Metrics.focusWidth
            border.color: GX.GxdePalette.highlight
            radius: Metrics.radiusS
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
