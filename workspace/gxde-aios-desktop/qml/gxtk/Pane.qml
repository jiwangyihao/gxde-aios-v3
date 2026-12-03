import QtQuick
import QtQuick.Controls.Basic as Base

Base.Pane {
    id: control

    padding: Theme.spaceL
    font.pixelSize: Theme.bodySize

    background: Rectangle {
        color: Theme.surface(control.palette)
    }
}
