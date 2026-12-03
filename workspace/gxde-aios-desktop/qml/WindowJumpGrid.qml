import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: grid
    objectName: "deskWindowGrid"
    required property var platform
    required property var portalWindow
    property int hoverDelay: 450
    property var hoveredTile: null
    property string hoverSessionKey: ""
    property string hoverWindowId: ""
    property bool gateOccupied: false
    property bool hasDragPosition: false
    property real lastDragX: 0
    property real lastDragY: 0
    readonly property var snapshot: platform.windows
    onSnapshotChanged: trackHover(null)
    signal activated(string windowId)
    signal activationFailed()

    padding: 0
    implicitHeight: navigationLayout.implicitHeight
    background: null

    function trackHover(tile) {
        if (hoveredTile === tile && tile !== null)
            return
        dwell.stop()
        hoveredTile = tile
        hoverSessionKey = tile ? String(tile.windowInfo.sessionKey) : ""
        hoverWindowId = tile ? String(tile.windowInfo.id) : ""
        if (tile && tile.enabled && tile.visible)
            dwell.start()
    }

    function selectWindow(sessionKey, windowId) {
        // selectGridWindow can synchronously retire every delegate (including the
        // one that initiated the choice). The grid owns the result and Portal dismissal.
        trackHover(null)
        if (platform.selectGridWindow(sessionKey, windowId))
            activated(windowId)
        else
            activationFailed()
    }

    function cancelNavigation() {
        trackHover(null)
        if (platform.gridActive || platform.gridBusy)
            return platform.cancelWindowGrid()
        return true
    }

    function endDrag() {
        cancelNavigation()
        gateOccupied = false
        hasDragPosition = false
    }

    function containsPoint(item, x, y) {
        const point = item.mapFromItem(navigationDrag, x, y)
        return point.x >= 0 && point.y >= 0 && point.x < item.width && point.y < item.height
    }

    function validateDragHover(tile) {
        // The layout or scroll position can change without another pointer motion.
        // A pending dwell may select only the same tile still under the global hotspot.
        const point = navigationDrag.mapFromGlobal(lastDragX, lastDragY)
        const valid = navigationDrag.containsDrag && hasDragPosition && hoveredTile === tile
            && containsPoint(windowList, point.x, point.y) && containsPoint(tile, point.x, point.y)
        if (!valid && hoveredTile === tile)
            trackHover(null)
        return valid
    }

    function routeDrag(drag) {
        const position = navigationDrag.mapToGlobal(drag.x, drag.y)
        if (hasDragPosition && position.x === lastDragX && position.y === lastDragY) {
            if (hoveredTile)
                validateDragHover(hoveredTile)
            return
        }
        hasDragPosition = true
        lastDragX = position.x
        lastDragY = position.y

        const wasInGate = gateOccupied
        gateOccupied = containsPoint(entry, drag.x, drag.y)
        if (gateOccupied && !wasInGate && visible && platform.gridRequiresDrag
                && platform.available && !platform.gridActive && !platform.gridBusy) {
            trackHover(null)
            if (platform.beginWindowGrid(portalWindow) !== true)
                activationFailed()
            return // A new snapshot under the gate pointer is not a choice.
        }

        let tile = null
        if (containsPoint(windowList, drag.x, drag.y)) {
            const point = windowList.mapFromItem(navigationDrag, drag.x, drag.y)
            const index = windowList.indexAt(point.x + windowList.contentX, point.y + windowList.contentY)
            if (index >= 0) {
                const candidate = windowList.itemAtIndex(index)
                if (candidate && containsPoint(candidate, drag.x, drag.y))
                    tile = candidate
            }
        }
        trackHover(tile)
    }

    onVisibleChanged: {
        if (!visible)
            endDrag()
    }
    Keys.onEscapePressed: event => {
        if (platform.gridActive)
            cancelNavigation()
        else
            event.accepted = false
    }
    Component.onDestruction: {
        if (platform && (platform.gridActive || platform.gridBusy))
            platform.cancelWindowGrid()
    }

    Connections {
        target: grid.platform
        function onDragEnded() { grid.endDrag() }
    }

    Timer {
        id: dwell
        interval: grid.hoverDelay
        onTriggered: {
            const tile = grid.hoveredTile
            if (tile && tile.visible && tile.enabled && grid.validateDragHover(tile)
                    && grid.hoverSessionKey === String(tile.windowInfo.sessionKey)
                    && grid.hoverWindowId === String(tile.windowInfo.id))
                grid.selectWindow(grid.hoverSessionKey, grid.hoverWindowId)
        }
    }

    ColumnLayout {
        id: navigationLayout
        anchors.fill: parent
        spacing: 6
        RowLayout {
            Layout.fillWidth: true
            Label {
                Layout.fillWidth: true
                text: "窗口跃迁"
                font.bold: true
                font.pixelSize: 15
            }
            ToolButton {
                objectName: "deskGridRefresh"
                text: "刷新"
                enabled: grid.platform.available && !grid.platform.gridBusy
                Accessible.description: "仅刷新窗口信息，不开始窗口选择，也不最小化窗口。"
                onClicked: grid.platform.refreshWindows()
            }
            Button {
                objectName: "deskGridCancel"
                text: "取消窗口选择"
                enabled: grid.platform.gridActive
                Accessible.name: text
                Accessible.description: "恢复本次选择改变的窗口与焦点；原始拖拽内容不受影响。"
                onClicked: grid.cancelNavigation()
            }
        }
        Rectangle {
            id: entry
            objectName: "deskGridEntry"
            Layout.fillWidth: true
            Layout.preferredHeight: 46
            Layout.minimumHeight: 46
            radius: 6
            color: grid.platform.gridActive ? grid.palette.alternateBase : grid.palette.base
            border.color: grid.platform.gridActive ? grid.palette.highlight : grid.palette.mid
            Accessible.role: Accessible.Pane
            Accessible.name: "窗口跃迁区"
            Accessible.description: "保持拖拽进入此区域以选择窗口；普通悬停、点击和刷新不会开始窗口选择。"
            Label {
                anchors.fill: parent
                anchors.margins: 7
                text: !grid.platform.available ? "窗口跃迁区 · 当前环境不可用"
                    : grid.platform.gridActive ? "窗口跃迁区 · 快照已就绪，移到下方窗口并保持拖拽"
                    : grid.platform.gridRequiresDrag ? "窗口跃迁区 · 保持拖拽进入这里，展开窗口快照"
                    : "窗口跃迁区 · 悬停拖拽或点击窗口进行切换"
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                verticalAlignment: Text.AlignVCenter
                color: grid.palette.text
                font.pixelSize: 12
            }
        }
        GridView {
            id: windowList
            objectName: "deskWindowList"
            Layout.fillWidth: true
            Layout.preferredHeight: 96
            Layout.minimumHeight: 96
            clip: true
            cellWidth: width / Math.max(1, Math.floor(width / 200))
            cellHeight: 90
            model: grid.platform.available && (!grid.platform.gridRequiresDrag || grid.platform.gridActive)
                ? grid.platform.windows : []
            ScrollBar.vertical: ScrollBar {}
            delegate: DeskWindowTarget {
                id: tile
                required property var modelData
                required property int index
                objectName: "deskGridTile_" + windowInfo.id
                width: windowList.cellWidth - 8
                height: windowList.cellHeight - 6
                enabled: grid.platform.available && !grid.platform.gridBusy
                         && (!grid.platform.gridRequiresDrag || grid.platform.gridActive)
                windowInfo: modelData
                windowNumber: index + 1
                dragHovered: grid.hoveredTile === tile
                onSelectionRequested: (sessionKey, windowId) => grid.selectWindow(sessionKey, windowId)
            }
            Label {
                anchors.centerIn: parent
                width: parent.width - 24
                visible: windowList.count === 0
                text: !grid.platform.available ? "窗口跃迁不可用 · 暂存与内容工厂仍可使用"
                    : grid.platform.gridRequiresDrag && !grid.platform.gridActive ? "拖入上方窗口跃迁区后显示本次窗口快照"
                    : "没有可跃迁的窗口"
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
                color: grid.palette.text
                font.pixelSize: 12
            }
        }
        Label {
            objectName: "deskGridStatus"
            Layout.fillWidth: true
            Layout.minimumHeight: 30
            text: grid.platform.gridStatus || (!grid.platform.available ? grid.platform.status : "")
                  || "这里只切换窗口，不接收内容；进入真正的目标窗口后再松手。"
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: grid.palette.text
            font.pixelSize: 12
            Accessible.role: Accessible.AlertMessage
        }
    }

    // A single routing surface spans the gate, tiles and gaps. Nested DropAreas would
    // send an exit at each sibling crossing and restore the snapshot prematurely.
    // DropArea does not intercept ordinary pointer clicks on the controls below it.
    DropArea {
        id: navigationDrag
        anchors.fill: parent
        onEntered: drag => grid.routeDrag(drag)
        onPositionChanged: drag => {
            // Accept entry for hover tracking, but never advertise a drop site to the source.
            drag.accepted = false
            grid.routeDrag(drag)
        }
        onExited: {
            grid.gateOccupied = false
            // Retain the last global position: relayout under a stationary drag is
            // not a fresh entry, even if the scene sends another enter event.
            grid.cancelNavigation()
        }
        onDropped: drop => {
            drop.action = Qt.IgnoreAction
            drop.accepted = false
            grid.endDrag()
        }
    }
}
