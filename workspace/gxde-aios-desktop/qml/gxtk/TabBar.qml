import QtQuick
import QtQuick.Controls.Basic as Base

Base.TabBar {
    id: control

    padding: Theme.spaceXS
    spacing: Theme.spaceXS
    font.pixelSize: Theme.bodySize
    clip: true

    background: Rectangle {
        radius: Theme.radiusL
        color: Theme.subtle(control.palette)
    }
}
