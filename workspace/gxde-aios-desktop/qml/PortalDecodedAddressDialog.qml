import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Gxde 1.0 as GX

PortalDialog {
    id: dialog
    required property var store
    property string address: ""
    property Item requestSource: null
    signal copyRequested(string address)

    title: qsTr("真实地址")
    information: true
    // The native X11 title bar reserves both sides for its caption buttons.
    preferredWidth: 352
    preferredHeight: Math.max(minReadingHeight, Math.min(264, addressText.contentHeight + 108))
    minReadingHeight: 132

    function request(itemId: string, source: Item) {
        // Validated wrapper actions deliver their result synchronously, without reading a file.
        requestSource = source
        store.runAction(itemId, "decode", transientParent)
        requestSource = null
    }
    function openFor(address: string, source: Item) {
        dialog.address = address
        openReader(source)
    }
    Connections {
        target: dialog.store
        function onDecodedAddressRequested(address) { dialog.openFor(address, dialog.requestSource) }
    }
    onOpened: ok.forceActiveFocus(Qt.PopupFocusReason)
    onClosed: address = ""

    ScrollView {
        id: addressScroll
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical: GX.ScrollBar { id: addressBar }
        GX.TextArea {
            id: addressText
            width: addressScroll.availableWidth
            padding: 0
            leftPadding: addressScroll.mirrored ? addressBar.implicitWidth : 0
            rightPadding: addressScroll.mirrored ? 0 : addressBar.implicitWidth
            background: null
            color: GX.GxdePalette.text
            readOnly: true
            activeFocusOnTab: true
            selectByKeyboard: true
            selectByMouse: true
            text: dialog.address
            textFormat: TextEdit.PlainText
            wrapMode: TextEdit.WrapAnywhere
            Accessible.name: qsTr("解出的地址")
            Accessible.readOnly: true
            Accessible.editable: false
        }
    }
    footerData: [
        PortalDialogButton {
            id: ok
            highlighted: true
            text: qsTr("确定")
            onClicked: dialog.accept()
            Keys.onReturnPressed: dialog.accept()
            Keys.onEnterPressed: dialog.accept()
        },
        PortalDialogButton {
            text: qsTr("复制")
            onClicked: { dialog.copyRequested(dialog.address); dialog.accept() }
            Keys.onReturnPressed: clicked()
            Keys.onEnterPressed: clicked()
        }
    ]
}
