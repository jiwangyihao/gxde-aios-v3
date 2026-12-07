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
        button.KeyNavigation.tab = licenseNotice
        button.KeyNavigation.backtab = upstreamSource
        upstreamSource.KeyNavigation.tab = button
        bar.position = 0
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
    readonly property Item focusedContent: {
        const control = activeFocusItem
        for (let item = control; item; item = item.parent)
            if (item === sections) return control
        return null
    }
    onActiveFocusItemChanged: Qt.callLater(revealFocus)

    function revealFocus() {
        const control = focusedContent
        if (!visible || !control) return
        const view = scroll.contentItem
        const top = control.mapToItem(view, 0, 0).y
        if (top < 0 || control.height > view.height) view.contentY += top
        else if (top + control.height > view.height) view.contentY += top + control.height - view.height
    }
    function pageTo(position) {
        bar.position = Math.max(0, Math.min(1 - bar.size, position))
    }
    Connections {
        target: scroll.contentItem
        function onContentYChanged() {
            if (!dialog.active || !upstreamSource.activeFocus) return
            const view = scroll.contentItem
            const top = upstreamSource.mapToItem(view.contentItem, 0, 0).y - view.contentY
            if (top >= view.height || top + upstreamSource.height <= 0)
                bar.forceActiveFocus(Qt.TabFocusReason)
        }
    }
    readonly property bool canPage: active && bar.size < 1
    Shortcut { sequence: "PgUp"; enabled: dialog.canPage; onActivated: dialog.pageTo(bar.position - bar.size) }
    Shortcut { sequence: "PgDown"; enabled: dialog.canPage; onActivated: dialog.pageTo(bar.position + bar.size) }
    Shortcut { sequence: "Home"; enabled: dialog.canPage; onActivated: dialog.pageTo(0) }
    Shortcut { sequence: "End"; enabled: dialog.canPage; onActivated: dialog.pageTo(1 - bar.size) }

    component ReadingText: GX.TextArea {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        implicitHeight: Math.ceil(contentHeight) + topPadding + bottomPadding
        background.visible: activeFocus
        readOnly: true
        activeFocusOnTab: true
        selectByKeyboard: true
        selectByMouse: true
        textFormat: TextEdit.PlainText
        wrapMode: TextEdit.Wrap
        Accessible.name: text
        Accessible.readOnly: true
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        Accessible.name: dialog.title
        clip: true
        contentWidth: availableWidth
        leftPadding: mirrored ? bar.implicitWidth : 0
        rightPadding: mirrored ? 0 : bar.implicitWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical: GX.ScrollBar {
            id: bar
            parent: scroll
            x: scroll.mirrored ? 0 : scroll.width - width
            y: scroll.topPadding
            height: scroll.availableHeight
            policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            Accessible.name: dialog.title
        }
        ColumnLayout {
            id: sections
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
            ReadingText {
                id: licenseNotice
                objectName: "aboutShellLicense"
                text: qsTr("本版 GXDE AIOS 未声明应用许可证。")
            }
            ReadingText {
                objectName: "aboutShellSource"
                text: qsTr("本应用源码：%1").arg("https://github.com/jiwangyihao/gxde-aios-v3")
            }
            GX.MenuSeparator { Layout.fillWidth: true }
            GX.Label {
                objectName: "aboutLegacyHeading"
                text: qsTr("旧版参考：%1").arg("gxde-ai-see")
                font.bold: true
                Accessible.role: Accessible.Heading
            }
            ReadingText {
                objectName: "aboutLegacyReference"
                text: "© 2026 GXDE OS Team · GPL-3.0-or-later"
            }
            GX.Button {
                id: upstreamSource
                objectName: "aboutUpstreamSource"
                text: qsTr("旧版参考源码：github.com/GXDE-OS/gxde-ai-see")
                Accessible.name: text
                Layout.fillWidth: true
                Layout.minimumWidth: 0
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
