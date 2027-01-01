import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Shapes
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.Pane {
    id: grid
    objectName: "deskWindowGrid"
    required property var platform
    required property var portalWindow
    property int hoverDelay: 450
    property var hoveredTile: null
    property string hoverSessionKey: ""
    property string hoverWindowId: ""
    property bool gateOccupied: false
    property bool selecting: false
    property bool hasDragPosition: false
    property real lastDragX: 0
    property real lastDragY: 0
    readonly property var snapshot: platform.windows
    readonly property bool applicationOnly: platform.applicationActivationOnly === true
    property bool settingsOpenFailed: false
    readonly property string applicationHint: qsTr("要切换同一应用的不同窗口，请在系统设置 → 隐私与安全性 → 辅助功能中允许 GXDE AIOS。返回后自动刷新。")
    onApplicationOnlyChanged: settingsOpenFailed = false
    readonly property bool nativeGuide: platform.nativeGridActive
    readonly property bool showingTargets: !nativeGuide && platform.available
        && (platform.gridRequiresDrag ? platform.gridActive : snapshot.length > 0)
    readonly property bool expanded: nativeGuide || showingTargets || applicationOnly
    property bool compactEntry: false
    property real maximumPickerHeight: 180
    onSnapshotChanged: trackHover(null)
    onNativeGuideChanged: trackHover(null)
    signal nativeCancelRequested()
    signal activated(string windowId)
    signal activationFailed()

    padding: 0
    implicitWidth: expanded ? 360 : 124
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
        selecting = true
        const selected = platform.selectGridWindow(sessionKey, windowId)
        selecting = false
        if (!selected)
            activationFailed()
        else if (!platform.gridBusy)
            activated(windowId)
    }

    function cancelNavigation() {
        trackHover(null)
        if (platform.gridActive || platform.gridBusy)
            return platform.cancelWindowGrid()
        return true
    }

    // Only an explicit user action closes a native grant. Crossing out of this
    // panel towards a compositor thumbnail must leave the original drag intact.
    function cancelChoice() {
        if (nativeGuide) nativeCancelRequested()
        else cancelNavigation()
    }

    function endDrag() {
        cancelNavigation()
        gateOccupied = false
        hasDragPosition = false
    }

    function containsPoint(item, x, y) {
        if (!item.visible)
            return false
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
        if (nativeGuide || platform.gridActive)
            cancelChoice()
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
    Connections {
        target: Qt.application
        enabled: grid.applicationOnly && grid.portalWindow.visible
        function onStateChanged() {
            if (Qt.application.state === Qt.ApplicationActive)
                grid.platform.refreshWindows()
        }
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
        spacing: Metrics.spaceS
        Rectangle {
            id: entry
            objectName: "deskGridEntry"
            // The compositor can keep the automatic panel at its opening size.
            // Replace the gate rather than placing drag targets below the clip.
            visible: !grid.nativeGuide && !(grid.platform.gridActive && grid.portalWindow.automaticOpening)
            Layout.fillWidth: true
            Layout.minimumHeight: grid.applicationOnly ? entryContent.implicitHeight + 2 * Metrics.spaceS
                : grid.compactEntry ? 88 : 112
            Layout.preferredHeight: Layout.minimumHeight
            radius: 14
            readonly property color restingColor: GX.GxdePalette.dark ? "#1b1b1e" : GX.GxdePalette.settingsTile
            color: grid.gateOccupied && grid.platform.available ? GX.GxdePalette.settingsNavSelected
                : gateHover.hovered && grid.platform.available ? GX.GxdePalette.settingsTileHover : restingColor
            Accessible.role: Accessible.Pane
            Accessible.name: qsTr("窗口跃迁区")
            Accessible.description: grid.applicationOnly ? grid.applicationHint : qsTr("拖拽内容进入此区域，再移到窗口卡片上停留片刻以切换窗口。请继续拖到目标应用的接收区域再松手；此处不接收内容。按 Esc 可取消窗口选择。")
            HoverHandler { id: gateHover }
            Shape {
                anchors.fill: parent
                ShapePath {
                    fillColor: "transparent"
                    strokeColor: grid.gateOccupied && grid.platform.available ? GX.GxdePalette.highlight : GX.GxdePalette.frameBorder
                    strokeWidth: 1
                    strokeStyle: ShapePath.DashLine
                    dashPattern: [4, 3]
                    PathSvg {
                        path: {
                            const r = entry.radius
                            const w = entry.width - 1
                            const h = entry.height - 1
                            return "M " + (r + 1) + " 1 H " + (w - r) + " Q " + w + " 1 " + w + " " + (r + 1)
                                + " V " + (h - r) + " Q " + w + " " + h + " " + (w - r) + " " + h
                                + " H " + (r + 1) + " Q 1 " + h + " 1 " + (h - r)
                                + " V " + (r + 1) + " Q 1 1 " + (r + 1) + " 1 Z"
                        }
                    }
                }
            }
            ActionIconButton {
                id: refreshButton
                objectName: "deskGridRefresh"
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.margins: Metrics.spaceXS
                implicitWidth: Metrics.compactHeight
                implicitHeight: Metrics.compactHeight
                opacity: grid.applicationOnly || !grid.platform.available || gateHover.hovered || visualFocus ? 1 : 0
                glyph: "refresh"
                text: qsTr("刷新")
                enabled: !grid.platform.gridBusy
                Accessible.description: qsTr("仅刷新窗口信息，不开始窗口选择，也不最小化窗口。")
                onClicked: grid.platform.refreshWindows()
            }
            ColumnLayout {
                id: entryContent
                anchors.centerIn: parent
                width: parent.width - 2 * Metrics.spaceXS
                spacing: Metrics.spaceXS
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("传送门")
                    font.pixelSize: 22
                    font.weight: Font.DemiBold
                    horizontalAlignment: Text.AlignHCenter
                    color: grid.platform.available ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                    Accessible.ignored: true
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: !grid.platform.available ? qsTr("暂时无法切换窗口")
                        : grid.applicationOnly ? (grid.snapshot.length ? qsTr("仅可激活单窗应用") : qsTr("没有可选择的窗口"))
                        : !grid.platform.gridRequiresDrag && !grid.snapshot.length ? qsTr("没有可选择的窗口")
                        : grid.platform.gridActive ? qsTr("保持拖拽\n在目标窗口上停留")
                        : grid.platform.gridRequiresDrag ? qsTr("拖到这里\n打开窗口选择") : qsTr("拖拽悬停或点击窗口")
                    textFormat: Text.PlainText
                    font.pixelSize: Metrics.smallSize
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    color: grid.platform.available ? GX.GxdePalette.dialogMessage : GX.GxdePalette.textDisabled
                    Accessible.ignored: true
                }
                GX.Label {
                    visible: grid.applicationOnly
                    Layout.fillWidth: true
                    text: grid.settingsOpenFailed ? qsTr("未能打开系统设置。%1").arg(grid.applicationHint) : grid.applicationHint
                    textFormat: Text.PlainText
                    font.pixelSize: Metrics.smallSize
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    Accessible.name: text
                }
                RowLayout {
                    visible: grid.applicationOnly
                    Layout.alignment: Qt.AlignHCenter
                    spacing: Metrics.spaceS
                    GX.Button {
                        objectName: "deskGridRequestAccessibility"
                        text: qsTr("请求辅助功能授权")
                        focusPolicy: Qt.StrongFocus
                        Accessible.name: text
                        onClicked: grid.platform.requestWindowAccessibility()
                    }
                    GX.Button {
                        objectName: "deskGridAccessibilitySettings"
                        text: qsTr("打开系统设置")
                        focusPolicy: Qt.StrongFocus
                        Accessible.name: text
                        onClicked: grid.settingsOpenFailed = !grid.platform.openWindowAccessibilitySettings()
                    }
                }
            }
            GX.ToolTip {
                padding: Metrics.spaceM
                margins: Metrics.spaceM
                y: -implicitHeight - Metrics.spaceS
                font.pixelSize: Metrics.smallSize
                visible: gateHover.hovered && !grid.showingTargets && text !== ""
                text: grid.platform.gridStatus || (!grid.platform.available ? grid.platform.status : "")
                delay: 500
            }
        }
        GX.Label {
            objectName: "deskNativeGridGuide"
            visible: grid.nativeGuide
            Layout.fillWidth: true
            text: qsTr("系统窗口网格只显示打开时所在屏幕的窗口。保持拖拽，移到目标窗口的缩略图上再松手；是否接收内容由目标应用决定。找不到目标时，按 Esc 或选择“取消窗口选择”。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.name: text
        }
        RowLayout {
            Layout.fillWidth: true
            visible: grid.nativeGuide || grid.platform.gridActive
            Item { Layout.fillWidth: true }
            GX.Button {
                objectName: "deskGridCancel"
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                padding: Metrics.spaceXS
                horizontalPadding: Metrics.spaceL
                leftPadding: horizontalPadding
                rightPadding: horizontalPadding
                topPadding: padding
                bottomPadding: padding
                font.pixelSize: Metrics.bodySize
                focusPolicy: Qt.StrongFocus
                hoverEnabled: true
                text: qsTr("取消窗口选择")
                enabled: grid.nativeGuide || grid.platform.gridActive
                Accessible.name: text
                Accessible.description: grid.nativeGuide ? qsTr("关闭系统窗口网格，不向目标窗口投递内容。也可按 Esc 取消。")
                    : qsTr("取消本次窗口选择，恢复被改变的窗口状态与焦点；不会投递或修改拖拽内容。也可按 Esc 取消。")
                onClicked: grid.cancelChoice()
            }
        }
        GridView {
            id: windowList
            objectName: "deskWindowList"
            Layout.fillWidth: true
            Layout.preferredHeight: count > 0 ? Math.min(grid.maximumPickerHeight, Math.ceil(count / columns) * cellHeight)
                : Metrics.rowHeight + 2 * Metrics.spaceS
            visible: grid.showingTargets
            clip: true
            readonly property int columns: Math.max(1, Math.floor(width / 164))
            cellWidth: width / columns
            cellHeight: 90
            model: grid.showingTargets ? grid.snapshot : []
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: DeskWindowTarget {
                id: tile
                required property var modelData
                required property int index
                objectName: "deskGridTile_" + windowInfo.id
                width: windowList.cellWidth - Metrics.spaceM
                height: windowList.cellHeight - Metrics.spaceS
                enabled: grid.platform.available && !grid.platform.gridBusy
                         && (!grid.platform.gridRequiresDrag || grid.platform.gridActive)
                windowInfo: modelData
                applicationOnly: grid.applicationOnly
                windowNumber: index + 1
                dragHovered: grid.hoveredTile === tile
                onSelectionRequested: (sessionKey, windowId) => grid.selectWindow(sessionKey, windowId)
            }
            GX.Label {
                anchors.centerIn: parent
                width: parent.width - 2 * Metrics.spaceL
                visible: windowList.count === 0
                text: qsTr("没有可选择的窗口")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
                color: GX.GxdePalette.dialogMessage
                font.pixelSize: Metrics.smallSize
            }
        }
        GX.Label {
            objectName: "deskGridStatus"
            Layout.fillWidth: true
            visible: grid.showingTargets && text !== ""
            text: grid.platform.gridStatus || (!grid.platform.available ? grid.platform.status : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
            color: GX.GxdePalette.dialogMessage
            font.pixelSize: Metrics.captionSize
            Accessible.role: Accessible.AlertMessage
        }
    }

    // A single routing surface spans the gate, tiles and gaps. Nested DropAreas would
    // send an exit at each sibling crossing and restore the snapshot prematurely.
    // DropArea does not intercept ordinary pointer clicks on the controls below it.
    DropArea {
        id: navigationDrag
        enabled: !grid.nativeGuide
        anchors.fill: parent
        onEntered: drag => grid.routeDrag(drag)
        onPositionChanged: drag => {
            // Rejecting the move makes Qt leave the area and cancel the dwell.
            // Keep tracking the pointer without offering a transfer action.
            drag.action = Qt.IgnoreAction
            drag.accepted = true
            grid.routeDrag(drag)
        }
        onExited: {
            grid.gateOccupied = false
            // Retain the last global position: relayout under a stationary drag is
            // not a fresh entry, even if the scene sends another enter event.
            // Moving from the selected tile to the receiver is part of the drag.
            if (!grid.selecting && !grid.platform.gridBusy)
                grid.cancelNavigation()
        }
        onDropped: drop => {
            drop.action = Qt.IgnoreAction
            drop.accepted = false
            grid.endDrag()
        }
    }
}
