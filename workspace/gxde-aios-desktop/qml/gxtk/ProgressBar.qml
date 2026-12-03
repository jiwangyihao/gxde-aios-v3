import QtQuick
import QtQuick.Controls.Basic as Base

Base.ProgressBar {
    id: control

    contentItem: Item {
        id: progress
        implicitWidth: Theme.controlHeight * 5
        implicitHeight: Theme.spaceXS
        clip: true
        property real phase: -0.3

        Rectangle {
            width: progress.width * (control.indeterminate ? 0.3 : control.position)
            height: Theme.spaceXS
            y: (progress.height - height) / 2
            x: control.indeterminate
               ? (control.mirrored ? progress.width - progress.phase * progress.width - width
                                   : progress.phase * progress.width)
               : (control.mirrored ? progress.width - width : 0)
            radius: height / 2
            color: control.enabled ? Theme.accent(control.palette) : Theme.muted(control.palette)
        }

        NumberAnimation on phase {
            from: -0.3
            to: 1
            duration: 1200
            running: control.indeterminate && control.visible
            loops: Animation.Infinite
        }
    }

    background: Rectangle {
        implicitWidth: Theme.controlHeight * 5
        implicitHeight: Theme.spaceXS
        height: Theme.spaceXS
        y: (control.height - height) / 2
        radius: height / 2
        color: Theme.subtle(control.palette)
    }
}
