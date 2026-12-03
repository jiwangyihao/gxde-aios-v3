import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Templates as T

Base.Menu {
    id: control

    padding: Theme.spaceS
    margins: Theme.spaceM
    overlap: Theme.spaceS
    spacing: Theme.spaceXS / 2
    font.pixelSize: Theme.bodySize

    delegate: MenuItem {}

    contentItem: ListView {
        implicitHeight: contentHeight
        model: control.contentModel
        currentIndex: control.currentIndex
        spacing: control.spacing
        clip: true
        interactive: contentHeight > height
        boundsBehavior: Flickable.StopAtBounds
        highlightMoveDuration: 0

        T.ScrollBar.vertical: ScrollBar {}
    }

    background: Rectangle {
        implicitWidth: Theme.controlHeight * 6
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusL
        color: Theme.raised(control.palette)
        border.color: Theme.line(control.palette)
    }
}
