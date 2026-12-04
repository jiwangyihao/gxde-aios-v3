import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: dialog
    objectName: "aboutDialog"
    required property var about
    signal openExternalRequested(url address)
    title: qsTr("关于 GXDE AIOS")
    modal: true
    focus: true
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(680, parent.width - 32)
    height: Math.min(650, parent.height - 32)
    closePolicy: Popup.CloseOnEscape
    onOpened: closeButton.forceActiveFocus(Qt.PopupFocusReason)

    contentItem: GX.ScrollView {
        id: scroll
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
            width: scroll.availableWidth
            spacing: GX.Theme.spaceL
            GX.Label {
                text: "GXDE AIOS"
                font.pixelSize: 23
                font.bold: true
                Accessible.role: Accessible.Heading
            }
            GX.Label {
                objectName: "aboutApplicationVersion"
                text: qsTr("应用版本：%1").arg(dialog.about.appVersion)
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
            }
            GX.Label {
                objectName: "aboutQtVersion"
                text: qsTr("Qt 运行时：%1").arg(dialog.about.qtRuntimeVersion)
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
            }
            GX.Label {
                objectName: "aboutDshVersion"
                text: dialog.about.dshConnected
                    ? qsTr("DSH 运行时：未知（已连接）")
                    : qsTr("DSH 运行时：未知（未连接）")
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutBridgeVersion"
                text: dialog.about.bridgeVersion.length
                    ? qsTr("扩展桥接版本：%1").arg(dialog.about.bridgeVersion)
                    : qsTr("扩展桥接版本：未知")
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
            }
            GX.MenuSeparator { Layout.fillWidth: true }
            GX.Label {
                objectName: "aboutLicenseHeading"
                text: qsTr("许可证")
                font.bold: true
                Accessible.role: Accessible.Heading
            }
            GX.Label {
                objectName: "aboutShellLicense"
                text: qsTr("当前应用尚未声明许可证。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutShellSource"
                text: qsTr("项目源码：%1").arg("https://github.com/jiwangyihao/gxde-aios-v3")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutLegacyReference"
                text: qsTr("旧版参考项目：gxde-ai-see（GXDE OS Team，GPL-3.0-or-later）。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Button {
                objectName: "aboutUpstreamSource"
                text: qsTr("旧版参考源码：github.com/GXDE-OS/gxde-ai-see")
                Accessible.name: text
                Layout.fillWidth: true
                onClicked: dialog.openExternalRequested("https://github.com/GXDE-OS/gxde-ai-see")
            }
        }
    }
    footer: GX.DialogButtonBox {
        GX.Button {
            id: closeButton
            objectName: "aboutCloseButton"
            text: qsTr("关闭")
            Accessible.name: text
            Keys.onReturnPressed: closeButton.click()
            Keys.onEnterPressed: closeButton.click()
            DialogButtonBox.buttonRole: DialogButtonBox.RejectRole
        }
        onRejected: dialog.reject()
    }
}
