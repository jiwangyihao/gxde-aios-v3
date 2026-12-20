import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Rectangle {
    required property Item editor
    implicitWidth: 110
    implicitHeight: Metrics.controlHeight
    radius: Metrics.radiusS
    color: GX.GxdePalette.dark && editor.enabled ? GX.GxdePalette.editBackground : GX.GxdePalette.settingsTile
    border.width: editor.activeFocus ? Metrics.focusWidth : 0
    border.color: GX.GxdePalette.dark ? GX.GxdePalette.highlight : Qt.darker(GX.GxdePalette.accent, 1.5)
}
