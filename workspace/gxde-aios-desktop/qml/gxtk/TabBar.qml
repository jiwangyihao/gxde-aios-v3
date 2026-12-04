import QtQuick
import QtQuick.Controls.Basic as Base

Base.TabBar {
    id: control

    padding: Theme.spaceXS
    spacing: Theme.spaceXS
    font.pixelSize: Theme.bodySize
    clip: true

    // The translated captions own their intrinsic widths; only distribute the surplus.
    readonly property real naturalTabSpan: {
        let span = Math.max(0, count - 1) * spacing
        for (let i = 0; i < count; ++i)
            span += Math.ceil(itemAt(i).implicitWidth)
        return span
    }
    readonly property real extraPerTab: count ? Math.max(0, availableWidth - naturalTabSpan) / count : 0
    // A tab's allocated width must never feed back through the ListView's contentWidth.
    implicitWidth: naturalTabSpan + leftPadding + rightPadding
    implicitHeight: {
        let tallest = 0
        for (let i = 0; i < count; ++i)
            tallest = Math.max(tallest, itemAt(i).implicitHeight)
        return tallest + topPadding + bottomPadding
    }

    // Basic.TabBar snaps to a tab boundary with inset highlight margins. A caption that
    // fills the viewport has no such margin: keep its whole delegate in view instead.
    contentItem: ListView {
        id: strip
        model: control.contentModel
        currentIndex: control.currentIndex
        orientation: ListView.Horizontal
        spacing: control.spacing
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.AutoFlickIfNeeded
        highlightMoveDuration: 0
        clip: true

        function revealSelection() {
            if (currentItem && contentWidth > width) {
                forceLayout()
                positionViewAtIndex(currentIndex, ListView.Contain)
            }
        }
        onCurrentIndexChanged: Qt.callLater(revealSelection)
        onWidthChanged: Qt.callLater(revealSelection)
        onContentWidthChanged: Qt.callLater(revealSelection)
    }

    background: Rectangle {
        radius: Theme.radiusL
        color: Theme.subtle(control.palette)
    }
}
