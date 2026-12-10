import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.Button {
    id: control
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + 8)
    implicitWidth: Math.max(72, implicitContentWidth + 24)
    readonly property color ink: !enabled ? GX.GxdePalette.textDisabled : GX.GxdePalette.text
    background: Rectangle {
        radius: Metrics.radiusL
        color: !control.enabled ? Qt.alpha(GX.GxdePalette.text, 0.04)
            : control.down ? Qt.alpha(GX.GxdePalette.highlight, 0.30)
            : control.hovered ? Qt.alpha(GX.GxdePalette.highlight, 0.20)
            : control.highlighted ? (GX.GxdePalette.dark ? "#384e6d" : "#d8e7fa")
            : (GX.GxdePalette.dark ? "#404249" : "#e2e6ec")
        border.width: control.visualFocus ? Metrics.focusWidth : 1
        border.color: control.visualFocus ? GX.GxdePalette.highlight : Qt.alpha(GX.GxdePalette.text, 0.15)
    }
    contentItem: GX.Label {
        text: control.text; textFormat: Text.PlainText
        color: control.ink; font: control.font
        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        Accessible.ignored: true
    }
}
