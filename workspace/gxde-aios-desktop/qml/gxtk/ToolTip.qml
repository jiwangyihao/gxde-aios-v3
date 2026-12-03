import QtQuick
import QtQuick.Controls.Basic as Base

Base.ToolTip {
    id: control

    padding: Theme.spaceM
    margins: Theme.spaceM
    y: -implicitHeight - Theme.spaceS
    font.pixelSize: Theme.smallSize

    contentItem: Label {
        text: control.text
        font: control.font
        wrapMode: Text.Wrap
    }

    background: Rectangle {
        radius: Theme.radiusS
        color: Theme.raised(control.palette)
        border.color: Theme.line(control.palette)
    }
}
