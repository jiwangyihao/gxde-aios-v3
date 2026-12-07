import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Rectangle {
    id: surface
    required property bool selected
    required property bool pointed
    required property bool keyboardFocus
    readonly property color accent: "#2ca7f8"
    radius: 6
    color: selected ? Qt.rgba(accent.r, accent.g, accent.b, GX.GxdePalette.dark ? 0.28 : 0.22)
                    : pointed ? GX.GxdePalette.itemHover : "transparent"
    border.width: keyboardFocus ? Metrics.focusWidth : 0
    border.color: GX.GxdePalette.highlight
    Accessible.ignored: true
    Rectangle {
        anchors { left: parent.left; verticalCenter: parent.verticalCenter }
        visible: surface.selected
        width: 3; height: 18; radius: 1.5
        color: surface.accent; opacity: 0.75
        Accessible.ignored: true
    }
}
