import QtQuick
import QtQuick.Controls

Button {
    id: target
    required property var windowInfo
    property int windowNumber: 0
    property bool dragHovered: false
    readonly property string windowDetails: (windowNumber > 0 ? "窗口 " + windowNumber + " · " : "")
        + (windowInfo.appId || "应用未知") + (windowInfo.active ? " · 当前窗口" : "")
        + (windowInfo.minimized ? " · 已最小化" : "")
    signal selectionRequested(string sessionKey, string windowId)

    implicitWidth: 164
    implicitHeight: 84
    focusPolicy: Qt.StrongFocus
    text: windowInfo.title || "未命名窗口"
    Accessible.name: "切换到窗口：" + text
    Accessible.description: windowDetails + "。拖拽时悬停切换窗口，继续拖入目标应用后再松手；此按钮不会代替目标应用接收内容。"
    highlighted: dragHovered
    onClicked: requestSelection()
    Keys.onReturnPressed: requestSelection()
    Keys.onEnterPressed: requestSelection()

    function requestSelection() {
        if (enabled && visible)
            selectionRequested(String(windowInfo.sessionKey), String(windowInfo.id))
    }

    contentItem: Column {
        spacing: 4
        Label {
            width: parent.width
            text: target.text
            textFormat: Text.PlainText
            elide: Text.ElideRight
            wrapMode: Text.Wrap
            maximumLineCount: 2
            color: target.palette.buttonText
        }
        Label {
            width: parent.width
            text: target.windowDetails
            textFormat: Text.PlainText
            elide: Text.ElideRight
            font.pixelSize: 11
            color: target.palette.buttonText
        }
    }

}
