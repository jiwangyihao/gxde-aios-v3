import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    objectName: "aboutDialog"
    required property var about
    signal openExternalRequested(url address)
    title: qsTr("关于 GXDE AIOS")
    modality: Qt.WindowModal
    closeOnEscape: activeFocusItem !== null
    frameWidth: Math.max(280, Math.min(680, transientParent ? transientParent.width - 2 * shadowRadius - 32 : 680))
    frameHeight: Math.max(280, Math.min(560, transientParent ? transientParent.height - 2 * shadowRadius - 32 : 560))
    standardButtons: DialogButtonBox.Close
    onOpened: {
        const button = standardButton(DialogButtonBox.Close)
        button.objectName = "aboutCloseButton"
        button.text = qsTr("关闭")
        button.Accessible.name = button.text
        button.KeyNavigation.backtab = upstreamSource
        upstreamSource.KeyNavigation.tab = button
        button.forceActiveFocus(Qt.PopupFocusReason)
    }
    onClosed: {
        const owner = transientParent
        Qt.callLater(() => { if (owner && owner.visible) owner.requestActivate() })
    }
    Shortcut {
        sequences: ["Return", "Enter"]
        context: Qt.WindowShortcut
        enabled: dialog.visible && dialog.activeFocusItem === dialog.standardButton(DialogButtonBox.Close)
        onActivated: dialog.reject()
    }
    onActiveFocusItemChanged: Qt.callLater(revealFocusedLink)

    function revealFocusedLink() {
        if (!visible || activeFocusItem !== upstreamSource) return
        const viewport = scroll.contentItem
        const rect = upstreamSource.mapToItem(viewport.contentItem,
                                              Qt.rect(0, 0, upstreamSource.width, upstreamSource.height))
        viewport.contentY = Math.max(0, Math.min(rect.y + rect.height - viewport.height,
                                               viewport.contentHeight - viewport.height))
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
            width: scroll.availableWidth
            spacing: Metrics.spaceL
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
                text: qsTr("本版 GXDE AIOS 未声明应用许可证。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutShellSource"
                text: qsTr("本应用源码：%1").arg("https://github.com/jiwangyihao/gxde-aios-v3")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Label {
                objectName: "aboutLegacyReference"
                text: qsTr("旧版参考项目 gxde-ai-see（GXDE OS Team）的许可是 GPL-3.0-or-later。")
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            GX.Button {
                id: upstreamSource
                objectName: "aboutUpstreamSource"
                text: qsTr("旧版参考源码：github.com/GXDE-OS/gxde-ai-see")
                Accessible.name: text
                Layout.fillWidth: true
                contentItem: GX.Label {
                    text: upstreamSource.text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                onClicked: dialog.openExternalRequested("https://github.com/GXDE-OS/gxde-ai-see")
            }
        }
    }
}
