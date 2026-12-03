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
                    ? qsTr("DSH 运行时：未知（已连接；ready 元数据未提供版本）")
                    : qsTr("DSH 运行时：未知（未连接）")
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutBridgeVersion"
                text: dialog.about.bridgeVersion.length
                    ? qsTr("扩展桥接版本：%1").arg(dialog.about.bridgeVersion)
                    : qsTr("扩展桥接版本：未知（未取得发布版本）")
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
            }
            GX.Label {
                text: qsTr("应用版本来自此构建的 CMake PROJECT_VERSION；Qt 来自当前运行库。桥接版本仅取自已认证宿主的 contributions.bridge，不是协议版本。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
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
                text: qsTr("当前原生壳许可证：未声明（本源码树没有 LICENSE/COPYING）。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutShellSource"
                text: qsTr("当前原生壳源码仓库：未配置（本检出没有远程地址）。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                text: qsTr("旧版参考：gxde-ai-see；GXDE OS Team；GPL-3.0-or-later。依据：上游 src/ui/aboutdialog.cpp 与 LICENSE。此许可与仓库不代表当前原生壳。")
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
            GX.MenuSeparator { Layout.fillWidth: true }
            GX.Label {
                objectName: "aboutTranslationCoverage"
                text: qsTr("翻译范围：关于、工作台核心导航和输入、桌面集成控制。尚未完整翻译：暂存与内容工厂、待办、模型/远程主机返回内容、扩展提供的内容、深层业务对话框和部分状态/错误。缺少非中文地区或语言翻译时回退英文；中文保持中文。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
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
