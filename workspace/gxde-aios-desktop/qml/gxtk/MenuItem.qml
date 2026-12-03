import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Controls.impl as Impl

Base.MenuItem {
    id: control

    padding: Theme.spaceS
    leftPadding: Theme.spaceL
    rightPadding: Theme.spaceL
    spacing: Theme.spaceS
    font.pixelSize: Theme.bodySize
    hoverEnabled: true
    icon.width: Theme.spaceXL
    icon.height: Theme.spaceXL
    icon.color: enabled ? Theme.ink(palette) : Theme.muted(palette)

    contentItem: Impl.IconLabel {
        readonly property real checkSpace: control.checkable && control.indicator
                                                ? control.indicator.width + control.spacing : 0
        readonly property real arrowSpace: control.subMenu && control.arrow
                                                ? control.arrow.width + control.spacing : 0
        leftPadding: control.mirrored ? arrowSpace : checkSpace
        rightPadding: control.mirrored ? checkSpace : arrowSpace
        spacing: control.spacing
        mirrored: control.mirrored
        display: control.display
        alignment: Qt.AlignLeft
        icon: control.icon
        text: control.text
        font: control.font
        color: control.enabled ? Theme.ink(control.palette) : Theme.muted(control.palette)
    }

    indicator: Icon {
        width: Theme.spaceXL
        height: width
        x: control.mirrored ? control.width - control.rightPadding - width : control.leftPadding
        y: control.topPadding + (control.availableHeight - height) / 2
        glyph: "check"
        visible: control.checkable && control.checked
        color: control.enabled ? Theme.accent(control.palette) : Theme.muted(control.palette)
    }

    arrow: Icon {
        width: Theme.spaceXL
        height: width
        x: control.mirrored ? control.leftPadding : control.width - control.rightPadding - width
        y: control.topPadding + (control.availableHeight - height) / 2
        glyph: "chevronRight"
        rotation: control.mirrored ? 180 : 0
        visible: !!control.subMenu
        color: control.enabled ? Theme.muted(control.palette) : Theme.line(control.palette)
    }

    background: Rectangle {
        implicitWidth: Theme.controlHeight * 6
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusS
        color: !control.enabled ? "transparent"
             : control.down ? Theme.pressed(control.palette)
             : control.highlighted ? Theme.selected(control.palette)
             : control.hovered ? Theme.hover(control.palette) : "transparent"
        border.width: control.visualFocus ? 2 : 0
        border.color: Theme.outline(control.palette, control.visualFocus)
    }
}
