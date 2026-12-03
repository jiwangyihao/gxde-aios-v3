import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Controls.impl as Impl

Base.ToolButton {
    id: control

    padding: Theme.spaceS
    horizontalPadding: Theme.spaceM
    spacing: Theme.spaceS
    font.pixelSize: Theme.bodySize
    hoverEnabled: true
    icon.width: Theme.spaceXL
    icon.height: Theme.spaceXL
    icon.color: !enabled ? Theme.muted(palette)
                        : highlighted ? Theme.onAccent(palette) : Theme.ink(palette)

    contentItem: Impl.IconLabel {
        spacing: control.spacing
        mirrored: control.mirrored
        display: control.display
        icon: control.icon
        text: control.text
        font: control.font
        color: !control.enabled ? Theme.muted(control.palette)
             : control.highlighted ? Theme.onAccent(control.palette) : Theme.ink(control.palette)
    }

    background: Rectangle {
        implicitWidth: Theme.controlHeight
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusM
        opacity: control.enabled ? 1 : 0.5
        color: control.highlighted
               ? Qt.darker(Theme.accent(control.palette), control.down ? 1.18 : control.hovered ? 1.08 : 1)
               : control.down ? Theme.pressed(control.palette)
               : control.checked ? Theme.selected(control.palette)
               : control.hovered ? Theme.hover(control.palette) : "transparent"
        border.width: control.visualFocus ? 2 : control.checked ? 1 : 0
        border.color: Theme.outline(control.palette, control.visualFocus)
    }
}
