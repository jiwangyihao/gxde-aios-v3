import QtQuick
import QtQuick.Controls.Basic as Base

Base.ScrollBar {
    id: control

    padding: Theme.spaceXS / 2
    hoverEnabled: true

    contentItem: Rectangle {
        implicitWidth: control.interactive ? Theme.spaceS : Theme.spaceXS / 2
        implicitHeight: control.interactive ? Theme.spaceS : Theme.spaceXS / 2
        radius: Math.min(width, height) / 2
        color: control.pressed ? Theme.accent(control.palette) : Theme.muted(control.palette)
        opacity: control.policy === Base.ScrollBar.AlwaysOn
                 || (control.size < 1 && (control.active || control.hovered || control.pressed))
                 ? (control.enabled ? 0.8 : 0.4) : 0

        Behavior on opacity { NumberAnimation { duration: 140 } }
    }

    background: Rectangle {
        radius: Math.min(width, height) / 2
        color: Theme.subtle(control.palette)
        visible: control.hovered || control.pressed
    }
}
