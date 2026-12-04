import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.Button {
    id: target
    required property var windowInfo
    property int windowNumber: 0
    property bool dragHovered: false
    readonly property string windowDetails: (windowNumber > 0 ? "窗口 " + windowNumber + " · " : "")
        + (windowInfo.appId || "应用未知") + (windowInfo.active ? " · 当前窗口" : "")
        + (windowInfo.minimized ? " · 已最小化" : "")
    signal selectionRequested(string sessionKey, string windowId)

    implicitWidth: 164
    implicitHeight: Metrics.rowHeight * 2 + Metrics.spaceXS
    padding: Metrics.spaceM
    horizontalPadding: padding
    leftPadding: horizontalPadding
    rightPadding: horizontalPadding
    topPadding: padding
    bottomPadding: padding
    font.pixelSize: Metrics.bodySize
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    text: windowInfo.title || "未命名窗口"
    Accessible.name: "切换到窗口：" + text
    Accessible.description: windowDetails + "。拖拽时悬停切换窗口，继续拖入目标应用后再松手；此按钮不会代替目标应用接收内容。"
    highlighted: dragHovered
    checked: windowInfo.active === true
    onClicked: requestSelection()
    Keys.onReturnPressed: requestSelection()
    Keys.onEnterPressed: requestSelection()

    function requestSelection() {
        if (enabled && visible)
            selectionRequested(String(windowInfo.sessionKey), String(windowInfo.id))
    }

    // Keep the active-window and keyboard-focus markers over the native panel.
    Rectangle {
        parent: target.background
        anchors.fill: parent
        radius: Metrics.radiusS
        visible: target.enabled && (target.checked || target.visualFocus)
        color: target.checked ? GX.GxdePalette.settingsNavSelected : "transparent"
        border.width: target.visualFocus ? Metrics.focusWidth : 1
        border.color: GX.GxdePalette.highlight
        Accessible.ignored: true
    }
    contentItem: RowLayout {
        spacing: Metrics.spaceM
        ColumnLayout {
            spacing: Metrics.spaceXS
            AppGlyph {
                Layout.alignment: Qt.AlignHCenter
                implicitWidth: Metrics.iconSize + Metrics.spaceL
                implicitHeight: implicitWidth
                glyph: "portal"
                color: target.enabled && !target.down && !target.hovered
                    ? GX.GxdePalette.highlight : GX.GxdePalette.buttonTextColor(target, target.highlighted)
            }
            GX.Label {
                Layout.alignment: Qt.AlignHCenter
                text: target.windowNumber > 0 ? String(target.windowNumber) : ""
                font.pixelSize: Metrics.captionSize
                color: !target.enabled || target.down || target.hovered || target.highlighted
                    ? GX.GxdePalette.buttonTextColor(target, target.highlighted) : GX.GxdePalette.dialogMessage
                Accessible.ignored: true
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: Metrics.spaceXS
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: target.text
                textFormat: Text.PlainText
                elide: Text.ElideRight
                wrapMode: Text.Wrap
                maximumLineCount: 2
                font.pixelSize: Metrics.smallSize
                font.weight: Font.Medium
                color: GX.GxdePalette.buttonTextColor(target, target.highlighted)
                Accessible.ignored: true
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: (target.windowInfo.appId || "应用未知")
                    + (target.windowInfo.active ? " · 当前窗口" : "") + (target.windowInfo.minimized ? " · 已最小化" : "")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.pixelSize: Metrics.captionSize
                color: !target.enabled || target.down || target.hovered || target.highlighted
                    ? GX.GxdePalette.buttonTextColor(target, target.highlighted) : GX.GxdePalette.dialogMessage
                Accessible.ignored: true
            }
        }
    }
    GX.ToolTip {
        padding: Metrics.spaceM
        margins: Metrics.spaceM
        y: -implicitHeight - Metrics.spaceS
        font.pixelSize: Metrics.smallSize
        visible: target.hovered || target.visualFocus
        text: target.text + "\n" + target.windowDetails
        delay: 500
    }

}
