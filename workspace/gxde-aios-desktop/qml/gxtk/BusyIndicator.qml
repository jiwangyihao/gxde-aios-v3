import QtQuick
import QtQuick.Controls.Basic as Base

Base.BusyIndicator {
    id: control

    padding: Theme.spaceXS

    contentItem: Item {
        implicitWidth: Theme.controlHeight - Theme.spaceM
        implicitHeight: implicitWidth
        visible: control.running

        Item {
            id: wheel
            anchors.centerIn: parent
            width: Math.min(parent.width, parent.height)
            height: width

            Repeater {
                model: 8

                Rectangle {
                    id: dot
                    required property int index
                    width: wheel.width / 8
                    height: width
                    x: (wheel.width - width) / 2
                    radius: width / 2
                    opacity: (index + 1) / 8
                    color: control.enabled ? Theme.accent(control.palette) : Theme.muted(control.palette)
                    transform: Rotation {
                        origin.x: dot.width / 2
                        origin.y: wheel.height / 2
                        angle: dot.index * 45
                    }
                }
            }

            RotationAnimator on rotation {
                from: 0
                to: 360
                duration: 900
                running: control.running && control.visible
                loops: Animation.Infinite
            }
        }
    }
}
