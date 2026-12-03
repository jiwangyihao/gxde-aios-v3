import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Templates as T

Base.SplitView {
    id: control

    handle: Item {
        id: handle
        implicitWidth: control.orientation === Qt.Horizontal ? Theme.spaceM : control.width
        implicitHeight: control.orientation === Qt.Vertical ? Theme.spaceM : control.height

        Rectangle {
            anchors.centerIn: parent
            width: control.orientation === Qt.Horizontal ? (handle.T.SplitHandle.hovered ? 2 : 1) : parent.width
            height: control.orientation === Qt.Vertical ? (handle.T.SplitHandle.hovered ? 2 : 1) : parent.height
            color: handle.T.SplitHandle.pressed || handle.T.SplitHandle.hovered
                   ? Theme.accent(control.palette) : Theme.line(control.palette)
        }
    }
}
