import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Controls.impl as Impl

Base.ItemDelegate {
    id: control

    padding: Theme.spaceM
    horizontalPadding: Theme.spaceL
    spacing: Theme.spaceM
    font.pixelSize: Theme.bodySize
    hoverEnabled: true
    icon.width: Theme.spaceXL
    icon.height: Theme.spaceXL
    icon.color: enabled ? Theme.ink(palette) : Theme.muted(palette)

    contentItem: Impl.IconLabel {
        spacing: control.spacing
        mirrored: control.mirrored
        display: control.display
        alignment: control.display === Impl.IconLabel.IconOnly
                   || control.display === Impl.IconLabel.TextUnderIcon ? Qt.AlignCenter : Qt.AlignLeft
        icon: control.icon
        text: control.text
        font: control.font
        color: control.enabled ? Theme.ink(control.palette) : Theme.muted(control.palette)
    }

    background: Rectangle {
        implicitWidth: Theme.controlHeight * 4
        implicitHeight: Theme.rowHeight
        radius: Theme.radiusM
        color: control.down ? Theme.pressed(control.palette)
             : control.highlighted || control.checked ? Theme.selected(control.palette)
             : control.hovered ? Theme.hover(control.palette) : "transparent"
        opacity: control.enabled ? 1 : 0.5
        border.width: control.visualFocus ? 2 : 0
        border.color: Theme.outline(control.palette, control.visualFocus)
    }
}
