import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    required property var host
    implicitWidth: visible ? 220 : 0
    implicitHeight: visible ? contents.implicitHeight : 0
    visible: host.mascotSource.length > 0 && mascot.status === Image.Ready
    ColumnLayout {
        id: contents
        width: root.width
        spacing: 6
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
        Label {
            objectName: "mascot-credit"
            Layout.fillWidth: true
            text: root.host.mascotCredit
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: 11
        }
        Button { text: qsTr("Read artwork license"); visible: root.host.mascotLicenseText.length > 0; onClicked: licenseDialog.open() }
        Button { objectName: "mascot-off"; text: qsTr("Turn mascot off"); onClicked: root.host.mascotEnabled = false }
    }
    Dialog {
        id: licenseDialog
        parent: Overlay.overlay
        title: qsTr("Active artwork license")
        modal: true
        width: Math.min(560, parent ? parent.width - 24 : 560)
        height: Math.min(480, parent ? parent.height - 24 : 480)
        standardButtons: Dialog.Close
        contentItem: ScrollView {
            TextArea { text: root.host.mascotLicenseText; textFormat: TextEdit.PlainText; readOnly: true; wrapMode: TextEdit.Wrap; selectByMouse: true }
        }
    }
}
