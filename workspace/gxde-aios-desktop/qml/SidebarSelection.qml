import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Rectangle {
    id: surface
    required property bool selected
    required property bool pointed
    required property bool keyboardFocus
    readonly property color accent: GX.GxdeTheme.isDark ? "#83caff" : "#075b90"
    readonly property color marker: "#2ca7f8"
    radius: 6
    color: selected ? Qt.alpha(marker, GX.GxdeTheme.isDark ? 0.28 : 0.22)
                    : pointed ? GX.GxdePalette.itemHover : "transparent"
    border.width: keyboardFocus ? Metrics.focusWidth : 0
    border.color: GX.GxdePalette.highlight
    Accessible.ignored: true
    Rectangle {
        anchors { left: parent.left; verticalCenter: parent.verticalCenter }
        visible: surface.selected
        width: 3; height: 18; radius: 1.5
        color: surface.marker; opacity: 0.75
        Accessible.ignored: true
    }
}
