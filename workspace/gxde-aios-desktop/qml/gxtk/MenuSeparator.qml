import QtQuick
import QtQuick.Controls.Basic as Base

Base.MenuSeparator {
    id: control

    horizontalPadding: Theme.spaceM
    verticalPadding: Theme.spaceXS

    contentItem: Rectangle {
        implicitWidth: Theme.controlHeight * 5
        implicitHeight: 1
        color: Theme.line(control.palette)
    }
}
