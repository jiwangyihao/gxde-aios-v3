import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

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
    implicitHeight: GX.Theme.rowHeight * 2 + GX.Theme.spaceXS
    padding: GX.Theme.spaceM
    horizontalPadding: padding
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

    contentItem: RowLayout {
        spacing: GX.Theme.spaceM
        ColumnLayout {
            spacing: GX.Theme.spaceXS
            GX.Icon {
                Layout.alignment: Qt.AlignHCenter
                implicitWidth: GX.Theme.iconSize + GX.Theme.spaceL
                implicitHeight: implicitWidth
                glyph: "portal"
                color: !target.enabled ? GX.Theme.muted(target.palette)
                    : target.dragHovered ? GX.Theme.onAccent(target.palette) : GX.Theme.accent(target.palette)
            }
            GX.Label {
                Layout.alignment: Qt.AlignHCenter
                text: target.windowNumber > 0 ? String(target.windowNumber) : ""
                font.pixelSize: GX.Theme.captionSize
                color: target.enabled && target.dragHovered ? GX.Theme.onAccent(target.palette) : GX.Theme.muted(target.palette)
                Accessible.ignored: true
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: GX.Theme.spaceXS
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: target.text
                textFormat: Text.PlainText
                elide: Text.ElideRight
                wrapMode: Text.Wrap
                maximumLineCount: 2
                font.pixelSize: GX.Theme.smallSize
                font.weight: Font.Medium
                color: !target.enabled ? GX.Theme.muted(target.palette)
                    : target.dragHovered ? GX.Theme.onAccent(target.palette) : GX.Theme.ink(target.palette)
                Accessible.ignored: true
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: (target.windowInfo.appId || "应用未知")
                    + (target.windowInfo.active ? " · 当前窗口" : "") + (target.windowInfo.minimized ? " · 已最小化" : "")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.pixelSize: GX.Theme.captionSize
                color: target.enabled && target.dragHovered ? GX.Theme.onAccent(target.palette) : GX.Theme.muted(target.palette)
                Accessible.ignored: true
            }
        }
    }
    GX.ToolTip {
        visible: target.hovered || target.visualFocus
        text: target.text + "\n" + target.windowDetails
        delay: 500
    }

}
