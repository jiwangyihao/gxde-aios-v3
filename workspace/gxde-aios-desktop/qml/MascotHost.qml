import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

Item {
    id: root
    required property var host
    implicitWidth: visible ? 220 : 0
    implicitHeight: visible ? contents.implicitHeight : 0
    visible: host.mascotSource.length > 0 && mascot.status === Image.Ready
    ColumnLayout {
        id: contents
        width: root.width
        spacing: GX.Theme.spaceS
        Image {
            id: mascot
            objectName: "mascot-image"
            Layout.fillWidth: true
            Layout.preferredHeight: 128
            source: root.host.mascotSource
            fillMode: Image.PreserveAspectFit
            asynchronous: true
            Accessible.name: qsTr("User-selected mascot")
        }
        GX.Label {
            objectName: "mascot-credit"
            Layout.fillWidth: true
            text: root.host.mascotCredit
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: GX.Theme.captionSize
        }
        GX.Button { text: qsTr("Read artwork license"); visible: root.host.mascotLicenseText.length > 0; onClicked: licenseDialog.open() }
        GX.Button { objectName: "mascot-off"; text: qsTr("Turn mascot off"); onClicked: root.host.mascotEnabled = false }
    }
    GX.Dialog {
        id: licenseDialog
        parent: Overlay.overlay
        title: qsTr("Active artwork license")
        modal: true
        width: Math.min(560, parent ? parent.width - 24 : 560)
        height: Math.min(480, parent ? parent.height - 24 : 480)
        standardButtons: Dialog.Close
        contentItem: GX.ScrollView {
            GX.TextArea { text: root.host.mascotLicenseText; textFormat: TextEdit.PlainText; readOnly: true; wrapMode: TextEdit.Wrap; selectByMouse: true }
        }
    }
}
