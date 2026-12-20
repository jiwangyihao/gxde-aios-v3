import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import QtQuick.Window
import "ShellMetrics.js" as Metrics

Item {
    id: root
    signal focusReturnRequested()
    required property var host
    implicitWidth: visible ? Math.max(credit.implicitWidth + 2 * Metrics.spaceS, controls.implicitWidth) : 0
    implicitHeight: visible ? contents.implicitHeight : 0
    visible: host.mascotSource.length > 0 && mascot.status === Image.Ready

    component MascotAction: GX.ToolButton {
        id: action
        focusPolicy: Qt.StrongFocus
        Keys.onPressed: event => {
            if ((event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter)
                    || (event.modifiers & ~Qt.KeypadModifier) !== 0) return
            event.accepted = true
            if (!event.isAutoRepeat) action.click()
        }
        Accessible.name: text
        contentItem: GX.Label {
            text: action.text
            font: action.font
            textFormat: Text.PlainText
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            // The light hover and press gradients need dark ink, unlike their dark counterparts.
            color: !GX.GxdePalette.dark && action.enabled ? GX.GxdePalette.buttonText
                                                         : GX.GxdePalette.buttonTextColor(action, false)
        }
    }

    ColumnLayout {
        id: contents
        width: root.width
        height: Math.min(implicitHeight, root.height)
        anchors.verticalCenter: root.verticalCenter
        spacing: Metrics.spaceS
        Image {
            id: mascot
            objectName: "mascot-image"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumWidth: 0
            Layout.minimumHeight: 0
            Layout.preferredHeight: sourceSize.width > 0
                ? Math.min(440, Math.round(root.width * sourceSize.height / sourceSize.width)) : 0
            source: root.host.mascotSource
            fillMode: Image.PreserveAspectFit
            asynchronous: true
            Accessible.name: qsTr("所选形象")
        }
        // Keep ink inside the content column. Unusually long third-party credits
        // remain readable by panning or opening Details, without shrinking the font.
        Flickable {
            id: caption
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredHeight: credit.implicitHeight
            clip: true
            contentWidth: Math.max(width, credit.implicitWidth)
            contentHeight: credit.implicitHeight
            flickableDirection: Flickable.HorizontalFlick
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentWidth > width
            GX.Label {
                id: credit
                objectName: "mascot-credit"
                width: caption.contentWidth
                text: root.host.mascotShortCredit
                textFormat: Text.PlainText
                horizontalAlignment: Text.AlignHCenter
                maximumLineCount: 2
                wrapMode: Text.NoWrap
                font.pixelSize: Metrics.bodySize
                onTextChanged: caption.contentX = 0
            }
        }
        RowLayout {
            id: controls
            Layout.alignment: Qt.AlignHCenter
            spacing: Metrics.spaceS
            MascotAction {
                id: artworkLicenseButton
                objectName: "mascot-license"
                text: qsTr("查看作品许可")
                onClicked: licenseDialog.open()
            }
            MascotAction {
                objectName: "mascot-off"
                text: qsTr("关闭形象")
                onClicked: {
                    const returnFocus = activeFocus
                    root.host.mascotEnabled = false
                    if (returnFocus) root.focusReturnRequested()
                }
            }
        }
    }
    MascotLicenseDialog {
        id: licenseDialog
        host: root.host
        opener: artworkLicenseButton
        transientParent: root.Window.window
    }
}
