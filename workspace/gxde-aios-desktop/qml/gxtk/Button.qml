import QtQuick
import QtQuick.Controls.Basic as Basic

Basic.Button {
    id: control
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    font.pixelSize: Theme.bodySize
    padding: Theme.spaceXS
    horizontalPadding: Theme.spaceL
    spacing: Theme.spaceS
    icon.width: Theme.iconSize
    icon.height: Theme.iconSize
    palette.buttonText: enabled ? (checked && !highlighted ? Theme.accent(palette) : Theme.ink(palette)) : Theme.muted(palette)
    palette.brightText: enabled && highlighted ? Theme.onAccent(palette) : palette.buttonText
    background: Rectangle {
        implicitWidth: Theme.controlHeight
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusM
        color: !control.enabled ? (control.flat ? "transparent" : Theme.subtle(control.palette))
             : control.highlighted ? (control.down ? Qt.darker(Theme.accent(control.palette), 1.16)
                                     : control.hovered ? Qt.darker(Theme.accent(control.palette), 1.06) : Theme.accent(control.palette))
             : control.checked ? Theme.selected(control.palette)
             : control.flat && !control.hovered && !control.down ? "transparent"
             : Theme.face(control.palette, control.hovered, control.down, control.enabled)
        border.width: control.visualFocus ? Theme.focusWidth : control.flat || control.highlighted ? 0 : 1
        border.color: control.visualFocus && control.highlighted ? Theme.onAccent(control.palette)
                                                                 : Theme.outline(control.palette, control.visualFocus)
    }
}
