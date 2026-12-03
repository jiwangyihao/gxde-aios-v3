import QtQuick
import QtQuick.Controls.Basic as Base

Base.Popup {
    id: control

    padding: Theme.spaceL
    margins: Theme.spaceM
    font.pixelSize: Theme.bodySize

    background: Rectangle {
        radius: Theme.radiusL
        color: Theme.raised(control.palette)
        border.color: Theme.line(control.palette)
    }
}
