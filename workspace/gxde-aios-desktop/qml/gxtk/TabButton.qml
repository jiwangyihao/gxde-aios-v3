import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Controls.impl as Impl

Base.TabButton {
    id: control

    padding: Theme.spaceS
    horizontalPadding: Theme.spaceL
    spacing: Theme.spaceS
    font.pixelSize: Theme.bodySize
    font.weight: checked ? Font.DemiBold : Font.Normal
    hoverEnabled: true
    icon.width: Theme.spaceXL
    icon.height: Theme.spaceXL
    icon.color: !enabled ? Theme.muted(palette)
                        : checked ? Theme.accent(palette) : Theme.ink(palette)

    contentItem: Impl.IconLabel {
        spacing: control.spacing
        mirrored: control.mirrored
        display: control.display
        icon: control.icon
        text: control.text
        font: control.font
        color: !control.enabled ? Theme.muted(control.palette)
             : control.checked ? Theme.accent(control.palette) : Theme.ink(control.palette)
    }

    background: Rectangle {
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusM
        opacity: control.enabled ? 1 : 0.5
        color: control.down ? Theme.pressed(control.palette)
             : control.checked ? Theme.raised(control.palette)
             : control.hovered ? Theme.hover(control.palette) : "transparent"
        border.width: control.visualFocus ? 2 : control.checked ? 1 : 0
        border.color: Theme.outline(control.palette, control.visualFocus)
    }
}
