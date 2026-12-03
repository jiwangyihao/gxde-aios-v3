import QtQuick
import QtQuick.Controls.Basic as Basic

Basic.Frame {
    id: frame
    property color fillColor: Theme.raised(palette)
    property color strokeColor: Theme.line(palette)
    property real cornerRadius: Theme.radiusL
    padding: Theme.spaceL
    background: Rectangle { color: frame.fillColor; border.color: frame.strokeColor; radius: frame.cornerRadius }
}
