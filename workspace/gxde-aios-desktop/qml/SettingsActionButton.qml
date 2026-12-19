import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.Button {
    id: action
    property alias wrapMode: caption.wrapMode
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    leftPadding: Metrics.spaceL
    rightPadding: Metrics.spaceL
    Accessible.name: text
    contentItem: GX.Label {
        id: caption
        text: action.text
        font: action.font
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        Accessible.ignored: true
        color: !action.enabled ? (GX.GxdePalette.dark ? "#a3a6ac" : "#62666c")
             : !action.highlighted ? GX.GxdePalette.text
             : GX.GxdePalette.dark ? "#b5dfff" : "#104d79"
    }
    background: Rectangle {
        implicitWidth: 80
        implicitHeight: Metrics.controlHeight
        radius: Metrics.radiusM
        color: !action.enabled ? GX.GxdePalette.settingsTile
             : action.highlighted ? Qt.alpha(GX.GxdePalette.accent, action.down ? 0.40 : action.hovered ? 0.30 : 0.20)
             : Qt.alpha(GX.GxdePalette.text, action.down ? 0.19 : action.hovered ? 0.14 : 0.09)
        border.width: action.visualFocus ? Metrics.focusWidth : 0
        border.color: GX.GxdePalette.dark ? GX.GxdePalette.highlight : Qt.darker(GX.GxdePalette.accent, 1.5)
    }
}
