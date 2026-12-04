import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import QtQuick.Window
import "ShellMetrics.js" as Metrics

Item {
    id: root
    required property var host
    implicitWidth: visible ? 220 : 0
    implicitHeight: visible ? contents.implicitHeight : 0
    visible: host.mascotSource.length > 0 && mascot.status === Image.Ready
    ColumnLayout {
        id: contents
        width: root.width
        spacing: Metrics.spaceS
        Image {
            id: mascot
            objectName: "mascot-image"
            Layout.fillWidth: true
            Layout.preferredHeight: 128
            source: root.host.mascotSource
            fillMode: Image.PreserveAspectFit
            asynchronous: true
            Accessible.name: qsTr("所选形象")
        }
        GX.Label {
            objectName: "mascot-credit"
            Layout.fillWidth: true
            text: root.host.mascotCredit
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: Metrics.captionSize
        }
        GX.Button {
            id: artworkLicenseButton
            text: qsTr("查看作品许可")
            visible: root.host.mascotLicenseText.length > 0
            onClicked: licenseDialog.open()
        }
        GX.Button { objectName: "mascot-off"; text: qsTr("关闭形象"); onClicked: root.host.mascotEnabled = false }
    }
    WorkbenchDialog {
        id: licenseDialog
        transientParent: root.Window.window
        title: qsTr("作品许可")
        frameWidth: Math.min(560, transientParent ? transientParent.width - 48 : 560)
        frameHeight: Math.min(480, transientParent ? transientParent.height - 48 : 480)
        standardButtons: DialogButtonBox.Close
        onOpened: licenseText.forceActiveFocus(Qt.OtherFocusReason)
        onClosed: {
            if (transientParent) transientParent.requestActivate()
            artworkLicenseButton.forceActiveFocus(Qt.OtherFocusReason)
        }
        ScrollView {
            id: licenseScroll
            anchors.fill: parent
            clip: true
            contentWidth: availableWidth
            GX.TextArea {
                id: licenseText
                width: licenseScroll.availableWidth
                text: root.host.mascotLicenseText
                textFormat: TextEdit.PlainText
                readOnly: true
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                selectByKeyboard: true
                activeFocusOnTab: true
                Accessible.name: licenseDialog.title
            }
        }
    }
}
