import QtQuick
import QtQuick.Controls.Basic as Base

Base.ToolBar {
    id: control

    padding: Theme.spaceM
    topPadding: padding
    bottomPadding: padding
    leftPadding: padding
    rightPadding: padding
    font.pixelSize: Theme.bodySize

    background: Rectangle {
        implicitHeight: Theme.rowHeight
        color: Theme.surface(control.palette)

        Rectangle {
            width: parent.width
            height: 1
            y: control.position === Base.ToolBar.Footer ? 0 : parent.height - height
            color: Theme.line(control.palette)
        }
    }
}
