import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.CheckBox {
    id: control
    required property var gate
    signal saveFailed()
    implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding,
                             implicitIndicatorHeight + topPadding + bottomPadding)
    padding: Metrics.spaceXS
    topPadding: padding
    spacing: Metrics.spaceM
    font.pixelSize: Metrics.bodySize
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    text: qsTr("拖动时自动弹出传送门")
    Accessible.name: qsTr("拖动时自动弹出传送门")
    Accessible.description: qsTr("仅控制拖动时的自动弹出。关闭后仍可手动打开传送门，已暂存内容不受影响。")
    checked: gate.enabled
    nextCheckState: function() {
        if (!gate.setEnabled(!checked)) saveFailed()
        return gate.enabled ? Qt.Checked : Qt.Unchecked
    }
}
