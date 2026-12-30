import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQml.Models
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "ChatColors.js" as Colors

GX.Frame {
    id: root
    required property var engine
    required property var extensions
    property rect workArea
    property bool codeMode: false
    property string managementPage: ""
    property bool listToolsOpen: false
    property bool extensionsOpen: false
    property double nowMs: Date.now()
    property bool multiSelect: false
    property var selectedIds: []
    property string rangeAnchor: ""
    property bool gestureSelection: false
    readonly property var selectionEpoch: engine.connectionEpoch
    onSelectionEpochChanged: resetSelection()
    property bool showArchived: false
    readonly property string workspaceFilter: engine.selectedWorkspaceId
    property var dropReceiver: null
    property Item actionOpener: null
    property var activeDrop: null
    readonly property bool blankDropAllowed: !codeMode && !!dropReceiver && engine.connected
                                             && !workspaceFilter && !search.text.trim().length && !showArchived
    readonly property bool orderAllowed: visible && !codeMode && engine.connected && !multiSelect && !search.text.trim().length
    property var orderDrag: null
    property bool orderDragging: false
    property string orderError: ""
    property var lastOrderSubmission: null
    readonly property var orderTarget: orderDragging && orderDrag
                                       ? orderTargetAt(orderPointer.mouseX, orderPointer.mouseY, orderDrag) : null
    signal dropRejected(string reason)
    signal newSessionRequested(string workspaceId)
    signal settingsRequested(Item opener)
    signal managementRequested(string page, Item opener)
    signal conversationRequested()
    signal renameRequested(string sessionId, string title)
    signal deleteRequested(var sessionIds)
    signal deletionResultsRequested(Item opener)
    signal workspaceRequested(string action, string workspaceId, string title)
    signal portalRequested()
    signal todoRequested()
    padding: 10
    topPadding: 2
    bottomPadding: 8
    hoverEnabled: true
    // The shell supplies the shared backdrop, including its opaque fallback.
    background: null

    Timer {
        interval: 60000
        running: root.visible
        repeat: true
        triggeredOnStart: true
        onTriggered: root.nowMs = Date.now()
    }
    function timeLabel(session) {
        const stamp = session ? session.updatedAtMs : 0
        if (!Number.isFinite(stamp) || stamp <= 0) return ""
        const minutes = Math.max(0, Math.floor((nowMs - stamp) / 60000))
        if (!minutes) return qsTr("刚刚")
        if (minutes < 60) return qsTr("%1 分钟").arg(minutes)
        const hours = Math.floor(minutes / 60)
        return hours < 24 ? qsTr("%1 小时").arg(hours) : qsTr("%1 天").arg(Math.floor(hours / 24))
    }
    function activateSession(id) {
        engine.selectSession(id)
        conversationRequested()
    }
    function requestNew(workspaceId, opener) {
        actionOpener = opener
        conversationRequested()
        newSessionRequested(workspaceId)
    }
    onCodeModeChanged: {
        invalidateDrop()
        invalidateOrderDrag()
        resetSelection()
        listToolsOpen = false
        extensionsOpen = false
        search.clear()
        if (!codeMode) Qt.callLater(sessionList.revealSelectedSession)
    }

    function focusSearch() {
        listToolsOpen = true
        if (codeMode) modeSwitch.forceActiveFocus(Qt.BacktabFocusReason)
        else search.forceActiveFocus(Qt.BacktabFocusReason)
    }
    function restoreMenuFocus(opener) {
        if (opener && opener.visible && opener.enabled) opener.forceActiveFocus(Qt.BacktabFocusReason)
        else modeSwitch.forceActiveFocus(Qt.BacktabFocusReason)
    }
    function afterMenu(menu, callback) {
        menu.launchingAction = true
        menu.close()
        Qt.callLater(callback)
    }
    component SidebarAction: GX.Button {
        id: actionControl
        property string glyph
        flat: true
        spacing: 10
        icon.width: 18
        icon.height: 18
        implicitHeight: Math.max(32, contentItem.implicitHeight + 2 * Metrics.spaceS)
        leftPadding: 14
        rightPadding: 10
        focusPolicy: Qt.StrongFocus
        background: SidebarSelection {
            selected: actionControl.highlighted
            pointed: actionControl.down || actionControl.hovered
            keyboardFocus: actionControl.visualFocus
        }
        Accessible.name: text
        contentItem: RowLayout {
            spacing: actionControl.spacing
            AppGlyph {
                glyph: actionControl.glyph
                implicitWidth: actionControl.icon.width
                implicitHeight: actionControl.icon.height
                color: actionLabel.color
            }
            GX.Label {
                Layout.fillWidth: true
                id: actionLabel
                font.family: Metrics.chatFamily
                font.pixelSize: Math.max(Metrics.bodySize, actionControl.font.pixelSize)
                text: actionControl.text; textFormat: Text.PlainText; elide: Text.ElideRight
                Accessible.ignored: true
                color: actionControl.enabled ? Colors.primaryInk(GX.GxdeTheme.isDark) : GX.GxdePalette.textDisabled
            }
        }
    }

    function workspaceTitle(id) {
        if (!id)
            return qsTr("未分组")
        for (const workspace of engine.workspaces) {
            if (workspace.workspaceId === id)
                return workspace.title || workspace.path || id
        }
        return id
    }
    function toggleSelection(id) {
        const selected = selectedIds.slice()
        const at = selected.indexOf(id)
        if (at < 0)
            selected.push(id)
        else
            selected.splice(at, 1)
        selectedIds = selected
        rangeAnchor = id
    }
    function visibleIndex(id) {
        for (let i = 0; id && i < sessionRows.items.count; ++i)
            if (sessionRows.items.get(i).model.sessionId === id) return i
        return -1
    }
    function sessionActionForId(id) {
        const index = visibleIndex(id)
        if (index < 0 || !sessionList.visible || multiSelect) return null
        sessionList.positionViewAtIndex(index, ListView.Contain)
        sessionList.forceLayout()
        const row = sessionList.itemAtIndex(index)
        if (!row || row.sessionId !== id) return null
        // The menu may have moved away from the pointer while its dialog was open.
        const button = row.actionButton
        if (!button.visible) button.focusReturnId = id
        return button
    }
    function modifiedClick(id, modifiers) {
        const current = engine.selectedSessionId
        if (!multiSelect) {
            gestureSelection = true
            multiSelect = true
            selectedIds = visibleIndex(current) < 0 ? [] : [current]
        }
        if (modifiers & (Qt.ControlModifier | Qt.MetaModifier)) {
            toggleSelection(id)
            return
        }
        const end = visibleIndex(id)
        let start = visibleIndex(rangeAnchor || current)
        if (start < 0) start = end
        const range = []
        for (let i = Math.min(start, end); i <= Math.max(start, end); ++i)
            range.push(sessionRows.items.get(i).model.sessionId)
        rangeAnchor = sessionRows.items.get(start).model.sessionId
        selectedIds = range
    }
    function resetSelection() {
        selectedIds = []
        multiSelect = false
        gestureSelection = false
        rangeAnchor = ""
    }
    function rowAt(x, y) {
        if (x < 0 || y < 0 || x >= sessionList.width || y >= sessionList.height)
            return null
        const item = sessionList.itemAt(x + sessionList.contentX, y + sessionList.contentY)
        if (!item) return null
        const point = item.mapFromItem(sessionList, x, y)
        return point.x >= 0 && point.y >= 0 && point.x < item.width && point.y < item.height ? item : null
    }
    function orderRow(sessionId) {
        // DelegateModel keeps role data available even when a source delegate
        // has been destroyed or moved out of the viewport during the gesture.
        for (let i = 0; i < sessionRows.items.count; ++i) {
            const data = sessionRows.items.get(i).model
            if (data.sessionId === sessionId) return data
        }
        return null
    }
    function orderGripAt(x, y) {
        if (!orderAllowed) return null
        const item = rowAt(x, y)
        if (!item || !item.orderMovable || item.archived) return null
        const grip = item.orderGrip
        if (!grip.visible) return null
        const point = grip.mapFromItem(sessionList, x, y)
        return point.x >= 0 && point.y >= 0 && point.x < grip.width && point.y < grip.height ? item : null
    }
    function cancelOrderDrag() {
        orderDrag = null
        orderDragging = false
    }
    function invalidateOrderDrag() {
        cancelOrderDrag()
        lastOrderSubmission = null
        orderError = ""
    }
    function orderScopeValid(captured) {
        return orderAllowed && captured.epoch === engine.connectionEpoch
               && captured.workspaceFilter === workspaceFilter && captured.showArchived === showArchived
    }
    function captureOrder(item) {
        if (!orderAllowed || !item || !item.orderMovable || item.archived || item.pinned) return null
        const workspace = engine.workspaces.find(value => value.workspaceId === item.workspaceId)
        if (!workspace || !workspace.orderRevision || !workspace.sessionIds
                || workspace.sessionIds.indexOf(item.sessionId) < 0) return null
        // Capture only stable values, never a delegate, row index or live revision binding.
        const title = item.title.trim()
        return {sessionId: item.sessionId, workspaceId: item.workspaceId,
                title: title && title !== item.sessionId ? title : qsTr("未命名会话"),
                observedOrder: Array.from(workspace.sessionIds), epoch: engine.connectionEpoch,
                revision: workspace.orderRevision, workspaceFilter: workspaceFilter, showArchived: showArchived}
    }
    function beginOrderDrag(x, y) {
        const captured = captureOrder(orderGripAt(x, y))
        if (!captured) return false
        captured.x = x
        captured.y = y
        orderDrag = captured
        orderDragging = false
        lastOrderSubmission = null
        orderError = ""
        return true
    }
    function orderTargetAt(x, y, captured) {
        if (!orderScopeValid(captured) || x < 0 || y < 0 || x >= sessionList.width || y >= sessionList.height)
            return null
        const item = rowAt(x, y)
        if (item) {
            if (!item.orderMovable || item.archived || item.workspaceId !== captured.workspaceId)
                return null
            const top = item.mapToItem(sessionList, 0, 0).y
            if (y < top + item.height / 2)
                return {beforeSessionId: item.sessionId, lineY: top}
            const next = item.index + 1 < sessionRows.items.count ? sessionRows.items.get(item.index + 1).model : null
            if (next && next.workspaceId === captured.workspaceId) {
                if (!next.orderMovable || next.archived) return null
                return {beforeSessionId: next.sessionId, lineY: top + item.height + sessionList.spacing / 2}
            }
            return {beforeSessionId: "", lineY: top + item.height}
        }
        // The actual trailing viewport appends to the captured workspace,
        // never to another group. Section headers, gaps and outside reject.
        if (y < blankRegion.y || sessionRows.items.count === 0) return null
        return {beforeSessionId: "", lineY: blankRegion.y}
    }
    function finishOrderDrag(x, y) {
        const captured = orderDrag
        const moved = orderDragging
        cancelOrderDrag()
        if (!captured || !moved) return
        const source = orderScopeValid(captured) ? orderRow(captured.sessionId) : null
        const destination = source ? orderTargetAt(x, y, captured) : null
        if (!source || !source.orderMovable || source.archived || source.workspaceId !== captured.workspaceId || !destination) {
            orderError = qsTr("会话 %1 未能排序。连接、筛选或归档状态已变化，请重新拖动。").arg(captured.sessionId)
            return
        }
        submitOrder(captured, destination.beforeSessionId)
    }
    function submitOrder(captured, beforeSessionId) {
        if (beforeSessionId === captured.sessionId) return
        orderError = ""
        lastOrderSubmission = captured
        engine.moveSessionBefore(captured.workspaceId, captured.sessionId, beforeSessionId,
                                 captured.observedOrder, captured.epoch, captured.revision)
    }


    function invalidateDrop() {
        if (activeDrop) activeDrop.invalid = true
    }
    function dropTargetAt(x, y) {
        if (x < 0 || y < 0 || x >= sessionList.width || y >= sessionList.height)
            return null
        const item = rowAt(x, y)
        if (item) return {sessionId: item.sessionId, session: item.session}
        // Gaps and section headings are not blank targets. Only the actual
        // remaining viewport below the list may create a Chat session.
        return y >= blankRegion.y ? {sessionId: "", session: null} : null
    }
    function validDrop(x, y) {
        if (!activeDrop || activeDrop.invalid || !dropReceiver || !engine.connected
            || activeDrop.epoch !== engine.connectionEpoch)
            return false
        const target = dropTargetAt(x, y)
        const captured = activeDrop.target
        if (!target || !captured || target.sessionId !== captured.sessionId || target.session !== captured.session)
            return false
        return captured.sessionId ? !!captured.session && engine.sessionForId(captured.sessionId) === captured.session
                                  : blankDropAllowed
    }
    function filterDrop(x, y, phase) {
        if (phase === "enter") {
            activeDrop = {target: dropTargetAt(x, y), epoch: engine.connectionEpoch, x: x, y: y, invalid: false}
            return validDrop(x, y)
        }
        if (phase === "move") {
            if (!activeDrop) return false
            if (!activeDrop.invalid && (x !== activeDrop.x || y !== activeDrop.y)) {
                activeDrop.target = dropTargetAt(x, y)
                activeDrop.x = x
                activeDrop.y = y
            }
            return validDrop(x, y)
        }
        return validDrop(x, y)
    }
    function receiveDrop(items) {
        if (!activeDrop || !validDrop(activeDrop.x, activeDrop.y)) return false
        return dropReceiver(activeDrop.target.session, items)
    }

    Shortcut {
        sequence: "Escape"
        enabled: !!root.orderDrag
        onActivated: root.cancelOrderDrag()
    }
    onVisibleChanged: { invalidateDrop(); invalidateOrderDrag() }
    onOrderAllowedChanged: { if (!orderAllowed) invalidateOrderDrag() }
    Connections {
        target: groupedSessions
        // A proxy sort can replace the focused delegate and focus its old index.
        // Park focus outside the list for this layout only, never across user input.
        function preserveActionFocus() {
            if (!sessionList.activeFocus || !rowMenu.inScope) return
            const id = rowMenu.targetId
            const row = sessionList.itemAtIndex(root.visibleIndex(id))
            if (!row || !row.actionButton.activeFocus) return
            navigationColumn.forceActiveFocus(Qt.OtherFocusReason)
            Qt.callLater(() => {
                if (navigationColumn.activeFocus && rowMenu.inScope && rowMenu.targetId === id)
                    root.restoreMenuFocus(root.sessionActionForId(id))
            })
        }
        function onLayoutAboutToBeChanged() { preserveActionFocus() }
        function onRowsAboutToBeMoved() { preserveActionFocus() }
        function onModelReset() { root.invalidateDrop() }
        function onRowsRemoved() { root.invalidateDrop() }
        function onRowsMoved() { root.invalidateDrop() }
        function onLayoutChanged() { root.invalidateDrop() }
    }
    Connections {
        target: root.engine
        function onSessionRemoved(id) {
            if (root.selectedIds.includes(id)) root.selectedIds = root.selectedIds.filter(value => value !== id)
            if (root.rangeAnchor === id) root.rangeAnchor = ""
        }
        function onSessionOrderFailed(sessionId, reason) {
            const submitted = root.lastOrderSubmission
            if (!submitted || submitted.sessionId !== sessionId) return
            root.lastOrderSubmission = null
            if (!root.orderScopeValid(submitted)) return
            if (reason.indexOf("workspace/order-conflict") < 0) root.orderError = reason
            else root.orderError = submitted.fromMenu
                ? qsTr("「%1」的顺序已更新，请重新打开会话操作菜单。").arg(submitted.title)
                : qsTr("「%1」的顺序已更新，请按新顺序重新拖动。").arg(submitted.title)
        }
    }

    ChatSessionFilter {
        id: groupedSessions
        model: root.engine.sessions
        query: search.text.trim()
        workspaceId: root.workspaceFilter
        showArchived: root.showArchived
    }
    onWorkspaceFilterChanged: { invalidateDrop(); invalidateOrderDrag() }
    onShowArchivedChanged: { invalidateDrop(); invalidateOrderDrag() }

    // Sorting can replace every visible delegate. Keep the open popup and its
    // original intent on the sidebar, and resolve its row by ID, never index.
    GX.Menu {
        id: rowMenu
        popupType: Popup.Item
        property bool launchingAction: false
        property string targetId: ""
        property var targetEpoch: null
        property bool wasPinned: false
        property bool pinAvailable: false
        property var order: null
        readonly property bool orderCurrent: !!order && inScope && root.orderScopeValid(order)
            && root.engine.workspaces.some(w => w.workspaceId === order.workspaceId && w.orderRevision === order.revision)
        readonly property bool inScope: root.visible && !root.codeMode && !root.multiSelect
                                        && root.engine.connected && targetEpoch === root.engine.connectionEpoch
        function openFor(row) {
            const button = row.actionButton
            const point = button.mapToItem(root, 0, button.height)
            root.actionOpener = button
            launchingAction = false
            targetId = row.sessionId
            targetEpoch = root.engine.connectionEpoch
            wasPinned = row.pinned
            pinAvailable = row.pinnable
            const captured = root.captureOrder(row)
            if (captured) {
                captured.fromMenu = true
                captured.previous = neighbor(row.index - 1, row.workspaceId)
                captured.next = neighbor(row.index + 1, row.workspaceId)
                captured.afterNext = neighbor(row.index + 2, row.workspaceId)
            }
            order = captured
            popup(root, point.x, point.y)
        }
        function currentRow() {
            return inScope && targetId ? root.orderRow(targetId) : null
        }
        // Empty means the group boundary (append); null is an unusable anchor.
        function neighbor(index, workspaceId) {
            if (index < 0 || index >= sessionRows.items.count) return ""
            const item = sessionRows.items.get(index).model
            if (item.workspaceId !== workspaceId || item.pinned) return ""
            return item.orderMovable && !item.archived ? item.sessionId : null
        }
        function neighborsUnchanged() {
            const i = root.visibleIndex(targetId)
            return i >= 0 && neighbor(i, order.workspaceId) === targetId
                   && neighbor(i - 1, order.workspaceId) === order.previous
                   && neighbor(i + 1, order.workspaceId) === order.next
                   && neighbor(i + 2, order.workspaceId) === order.afterNext
        }
        function move(down) {
            if (!orderCurrent || !neighborsUnchanged()) return
            root.submitOrder(order, down ? order.afterNext : order.previous)
        }
        function updateTarget() {
            const current = currentRow()
            if (!current) {
                close()
                return
            }
            pinAvailable = current.pinnable && current.pinned === wasPinned
            if (order && !neighborsUnchanged()) order = null
        }
        onInScopeChanged: if (!inScope && visible) close()
        onClosed: {
            order = null
            if (!launchingAction && inScope)
                root.restoreMenuFocus(root.sessionActionForId(targetId))
        }
        Connections {
            target: rowMenu.visible ? groupedSessions : null
            function onDataChanged() { rowMenu.updateTarget() }
            function onLayoutChanged() { rowMenu.updateTarget() }
            function onModelReset() { rowMenu.updateTarget() }
            function onRowsRemoved() { rowMenu.updateTarget() }
            function onRowsInserted() { rowMenu.updateTarget() }
            function onRowsMoved() { rowMenu.updateTarget() }
        }
        GX.MenuItem {
            text: qsTr("重命名…")
            enabled: rowMenu.inScope
            onTriggered: {
                const current = rowMenu.currentRow()
                if (!current) return
                const id = current.sessionId, title = current.title
                root.afterMenu(rowMenu, () => root.renameRequested(id, title))
            }
        }
        GX.MenuItem {
            objectName: "sessionPinAction"
            text: rowMenu.wasPinned ? qsTr("取消置顶") : qsTr("置顶会话")
            enabled: rowMenu.inScope && rowMenu.pinAvailable
            onTriggered: {
                const current = rowMenu.currentRow()
                if (current && current.pinnable && current.pinned === rowMenu.wasPinned)
                    root.engine.setSessionPinned(rowMenu.targetId, !rowMenu.wasPinned)
            }
        }
        GX.MenuItem {
            objectName: "sessionMoveUpAction"
            text: qsTr("上移")
            enabled: rowMenu.orderCurrent && !!rowMenu.order.previous
            onTriggered: rowMenu.move(false)
        }
        GX.MenuItem {
            objectName: "sessionMoveDownAction"
            text: qsTr("下移")
            enabled: rowMenu.orderCurrent && !!rowMenu.order.next && rowMenu.order.afterNext !== null
            onTriggered: rowMenu.move(true)
        }
        GX.MenuItem {
            text: qsTr("创建分支")
            enabled: rowMenu.inScope
            onTriggered: if (rowMenu.currentRow()) root.engine.forkSession(rowMenu.targetId, -1)
        }
        GX.MenuItem {
            objectName: "deleteSessionAction"
            text: qsTr("删除…")
            enabled: rowMenu.inScope && root.engine.deletionSupported && !root.engine.deletionPending
            Accessible.description: root.engine.deletionHint
            onTriggered: {
                if (!rowMenu.currentRow()) return
                const id = rowMenu.targetId, epoch = rowMenu.targetEpoch
                root.afterMenu(rowMenu, () => {
                    if (epoch === root.engine.connectionEpoch) root.deleteRequested([id])
                })
            }
        }
    }

    ColumnLayout {
        id: navigationColumn
        anchors.fill: parent
        spacing: Metrics.spaceXS
        SidebarAction {
            id: newSessionButton
            objectName: "newSessionSidebarButton"
            Layout.fillWidth: true
            glyph: "newChat"
            text: qsTr("新会话")
            enabled: root.engine.connected
            onClicked: root.requestNew(root.codeMode && root.engine.selectedSession
                                       ? root.engine.selectedSession.workspaceId : "", newSessionButton)
        }
        SidebarAction {
            id: modeSwitch
            objectName: "sidebarModeSwitch"
            Layout.fillWidth: true
            glyph: root.codeMode ? "sidebar" : "code"
            text: root.codeMode ? qsTr("聊天") : qsTr("Code")
            onClicked: { root.codeMode = !root.codeMode; root.conversationRequested() }
        }
        SidebarAction {
            id: memoryButton
            objectName: "sidebarMemory"
            Layout.fillWidth: true
            glyph: "memory"; text: qsTr("记忆")
            highlighted: root.managementPage === "memory"
            onClicked: root.managementRequested("memory", memoryButton)
        }
        SidebarAction {
            id: skillsButton
            objectName: "sidebarSkills"
            Layout.fillWidth: true
            glyph: "skill"; text: qsTr("技能管理")
            highlighted: root.managementPage === "skills"
            onClicked: root.managementRequested("skills", skillsButton)
        }
        GX.TextField {
            id: search
            objectName: "sessionSearch"
            Layout.fillWidth: true
            visible: root.listToolsOpen && !root.codeMode
            placeholderText: qsTr("搜索会话或工作目录")
            Accessible.name: placeholderText
            selectByMouse: true
            onTextChanged: { root.invalidateDrop(); root.invalidateOrderDrag() }
        }
        RowLayout {
            visible: root.listToolsOpen && !root.codeMode
            Layout.fillWidth: true
            GX.ComboBox {
                id: workspaceSelector
                objectName: "workspaceFilter"
                Layout.fillWidth: true
                model: [{workspaceId: "", title: qsTr("所有工作区")}].concat(root.engine.workspaces)
                textRole: "title"
                valueRole: "workspaceId"
                currentIndex: {
                    for (let i = 0; i < model.length; ++i) {
                        if (model[i].workspaceId === root.engine.selectedWorkspaceId)
                            return i
                    }
                    return 0
                }
                contentItem: GX.Label {
                    text: workspaceSelector.displayText
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    verticalAlignment: Text.AlignVCenter
                    color: workspaceSelector.labelColor
                }
                delegate: GX.ItemDelegate {
                    id: workspaceOption
                    required property var modelData
                    required property int index
                    width: ListView.view.width
                    palette: workspaceSelector.palette
                    font: workspaceSelector.font
                    spacing: Metrics.spaceM
                    text: modelData.title || modelData.path || modelData.workspaceId
                    highlighted: workspaceSelector.highlightedIndex === index
                    hoverEnabled: workspaceSelector.hoverEnabled
                    Accessible.name: qsTr("筛选工作区：%1").arg(text)
                    Accessible.selected: workspaceSelector.currentIndex === index
                    indicator: AppGlyph {
                        implicitWidth: Metrics.spaceXL
                        implicitHeight: Metrics.spaceXL
                        x: workspaceOption.mirrored ? workspaceOption.width - width - workspaceOption.rightPadding : workspaceOption.leftPadding
                        y: workspaceOption.topPadding + (workspaceOption.availableHeight - height) / 2
                        glyph: "check"
                        color: workspaceOption.selected ? GX.GxdePalette.highlightedText : GX.GxdePalette.highlight
                        visible: workspaceSelector.currentIndex === workspaceOption.index
                        Accessible.ignored: true
                    }
                    contentItem: GX.Label {
                        text: workspaceOption.text
                        font: workspaceOption.font
                        color: workspaceOption.selected ? GX.GxdePalette.highlightedText : GX.GxdePalette.text
                        leftPadding: !workspaceOption.mirrored ? workspaceOption.indicator.width + workspaceOption.spacing : 0
                        rightPadding: workspaceOption.mirrored ? workspaceOption.indicator.width + workspaceOption.spacing : 0
                        horizontalAlignment: workspaceOption.mirrored ? Text.AlignRight : Text.AlignLeft
                        verticalAlignment: Text.AlignVCenter
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        LayoutMirroring.enabled: false
                        Accessible.ignored: true
                    }
                }
                onActivated: index => root.engine.selectedWorkspaceId = model[index].workspaceId
                Accessible.name: qsTr("工作区筛选")
            }
            ActionIconButton {
                id: workspaceActions
                objectName: "workspaceActionsButton"
                glyph: "more"
                text: qsTr("工作区操作")
                onClicked: { root.actionOpener = workspaceActions; workspaceMenu.popup(workspaceActions, 0, height) }
                Keys.onDownPressed: clicked()
                GX.Menu {
                    id: workspaceMenu
                    objectName: "workspaceActionsMenu"
                    popupType: Popup.Item
                    property bool launchingAction: false
                    onAboutToShow: launchingAction = false
                    onClosed: if (!launchingAction) root.restoreMenuFocus(workspaceActions)
                    GX.MenuItem {
                        objectName: "createWorkspaceAction"
                        text: qsTr("新建工作区…")
                        enabled: root.engine.connected
                        onTriggered: root.afterMenu(workspaceMenu, () => root.workspaceRequested("create", "", ""))
                    }
                    GX.MenuItem {
                        objectName: "renameWorkspaceAction"
                        text: qsTr("重命名工作区…")
                        enabled: root.engine.connected && root.engine.selectedWorkspaceId.length > 0
                        onTriggered: {
                            const id = root.engine.selectedWorkspaceId
                            const title = root.workspaceTitle(id)
                            root.afterMenu(workspaceMenu, () => root.workspaceRequested("rename", id, title))
                        }
                    }
                    GX.MenuItem {
                        objectName: "deleteWorkspaceAction"
                        text: qsTr("删除工作区…")
                        enabled: root.engine.connected && root.engine.selectedWorkspaceId.length > 0
                        onTriggered: {
                            const id = root.engine.selectedWorkspaceId
                            const title = root.workspaceTitle(id)
                            root.afterMenu(workspaceMenu, () => root.workspaceRequested("delete", id, title))
                        }
                    }
                    GX.MenuSeparator {}
                    GX.MenuItem {
                        text: qsTr("显示已归档会话")
                        checkable: true
                        checked: root.showArchived
                        onTriggered: root.showArchived = checked
                    }
                }
            }
        }
        RowLayout {
            visible: !root.codeMode
            Layout.topMargin: 20
            Layout.fillWidth: true
            GX.Label {
                Layout.fillWidth: true
                leftPadding: Metrics.spaceXS
                text: qsTr("会话")
                font.family: Metrics.chatFamily
                font.pixelSize: Math.max(Metrics.bodySize, root.font.pixelSize)
                color: Colors.captionInk(GX.GxdeTheme.isDark)
                Accessible.role: Accessible.Heading
            }
            GX.ToolButton {
                objectName: "selectChatSessions"
                visible: root.listToolsOpen || root.multiSelect
                text: root.multiSelect ? qsTr("完成") : qsTr("多选")
                onClicked: {
                    if (root.multiSelect) root.resetSelection()
                    else root.multiSelect = true
                }
            }
        }
        RowLayout {
            visible: root.multiSelect
            Layout.fillWidth: true
            GX.Label { Layout.fillWidth: true; text: qsTr("已选择 %1 项").arg(root.selectedIds.length) }
            GX.Button {
                text: qsTr("清除")
                enabled: root.selectedIds.length > 0
                onClicked: { root.selectedIds = []; root.rangeAnchor = "" }
            }
            GX.Button {
                id: deleteSelected
                objectName: "deleteSelectedSessions"
                text: qsTr("删除")
                enabled: root.engine.deletionSupported && !root.engine.deletionPending && root.selectedIds.length > 0
                Accessible.description: root.engine.deletionHint
                onClicked: { root.actionOpener = deleteSelected; root.deleteRequested(root.selectedIds.slice()) }
            }
        }
        GX.Label {
            objectName: "sessionDeletionHint"
            Layout.fillWidth: true
            visible: !root.codeMode && (root.multiSelect || root.listToolsOpen) && root.engine.connected && text.length > 0
            text: root.engine.deletionHint
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            Accessible.role: Accessible.StatusBar
            Accessible.name: text
        }
        GX.Button {
            id: deletionResultsButton
            objectName: "sessionDeletionResultsButton"
            Layout.fillWidth: true
            visible: !root.codeMode && root.engine.deletionResults.length > 0
            text: root.engine.deletionPending ? qsTr("查看删除进度") : qsTr("查看删除结果")
            Accessible.description: qsTr("查看本次所选 %1 个会话的逐项结果").arg(root.engine.deletionResults.length)
            onClicked: root.deletionResultsRequested(deletionResultsButton)
        }
        StackLayout {
            id: navigationPages
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumWidth: 0
            Layout.minimumHeight: 0
            currentIndex: root.codeMode ? 1 : 0
            clip: true
            ListView {
                id: sessionList
                objectName: "sessionList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: DelegateModel {
                    id: sessionRows
                    model: groupedSessions
                    delegate: sessionRow
                }
                spacing: 2
                keyNavigationEnabled: false
                function focusRow(index) {
                    if (index < 0 || index >= count) return
                    currentIndex = index
                    positionViewAtIndex(index, ListView.Contain)
                    if (currentItem) currentItem.forceActiveFocus(Qt.TabFocusReason)
                }
                function revealSelectedSession() {
                    if (root.codeMode || !visible) return
                    const id = root.engine.selectedSessionId
                    const index = currentItem && currentItem.sessionId === id
                        ? currentIndex : root.visibleIndex(id)
                    if (index < 0) return
                    // Chat has more header rows than Code. Position in the resized viewport.
                    navigationColumn.ensurePolished()
                    navigationPages.ensurePolished()
                    forceLayout()
                    currentIndex = index
                    positionViewAtIndex(index, ListView.Contain)
                }
                ScrollBar.vertical: GX.ScrollBar {}
                onCountChanged: root.invalidateDrop()
                onContentYChanged: root.invalidateDrop()
                Item {
                    id: blankRegion
                    objectName: "sessionListBlank"
                    parent: sessionList
                    y: Math.max(0, Math.min(sessionList.height, sessionList.originY + sessionList.contentHeight - sessionList.contentY))
                    width: sessionList.width
                    height: sessionList.height - y
                    visible: height > 0 && (root.blankDropAllowed || root.orderAllowed)
                    Accessible.role: Accessible.Pane
                    Accessible.name: qsTr("会话列表空白区域")
                    Accessible.description: root.blankDropAllowed
                        ? qsTr("拖动会话到这里，可移到原工作区末尾。拖入图文会新建 Chat 会话并保存草稿，检查后再发送。")
                        : qsTr("拖动会话到这里，可移到原工作区末尾。")
                }
                AttachmentDrop {
                    objectName: "sessionListDrop"
                    parent: sessionList
                    anchors.fill: parent
                    z: 2
                    snapshotImages: true
                    dragFilter: (x, y, phase) => root.filterDrop(x, y, phase)
                    dropHandler: items => root.receiveDrop(items)
                    onDragExited: root.activeDrop = null
                    onRejected: reason => root.dropRejected(reason)
                }
                MouseArea {
                    id: orderPointer
                    objectName: "sessionOrderPointer"
                    property var pick: null
                    parent: sessionList
                    anchors.fill: parent
                    z: 3
                    acceptedButtons: Qt.LeftButton
                    hoverEnabled: true
                    preventStealing: true
                    scrollGestureEnabled: false
                    cursorShape: root.orderDragging ? Qt.ClosedHandCursor
                                 : root.orderGripAt(mouseX, mouseY) ? Qt.OpenHandCursor : Qt.ArrowCursor
                    onPressed: mouse => {
                        const modifiers = mouse.modifiers & (Qt.ControlModifier | Qt.MetaModifier | Qt.ShiftModifier)
                        const item = modifiers ? root.rowAt(mouse.x, mouse.y) : null
                        pick = item ? {id: item.sessionId, epoch: root.selectionEpoch, modifiers: modifiers, x: mouse.x, y: mouse.y} : null
                        mouse.accepted = !!pick || root.beginOrderDrag(mouse.x, mouse.y)
                    }
                    onPositionChanged: mouse => {
                        if (pick && (Math.abs(mouse.x - pick.x) >= drag.threshold || Math.abs(mouse.y - pick.y) >= drag.threshold))
                            pick = null
                        if (root.orderDrag && (Math.abs(mouse.x - root.orderDrag.x) >= drag.threshold
                                               || Math.abs(mouse.y - root.orderDrag.y) >= drag.threshold))
                            root.orderDragging = true
                    }
                    onReleased: mouse => {
                        const captured = pick
                        pick = null
                        if (captured) {
                            const item = root.rowAt(mouse.x, mouse.y)
                            if (item && item.sessionId === captured.id && captured.epoch === root.selectionEpoch)
                                root.modifiedClick(item.sessionId, captured.modifiers)
                        } else if (root.orderDrag) root.finishOrderDrag(mouse.x, mouse.y)
                    }
                    onCanceled: { pick = null; root.cancelOrderDrag() }
                    onWheel: wheel => { wheel.accepted = false }
                }
                Rectangle {
                    parent: sessionList
                    z: 4
                    x: 6
                    y: root.orderTarget ? root.orderTarget.lineY : 0
                    width: sessionList.width - 12
                    height: 2
                    visible: !!root.orderTarget
                    color: GX.GxdePalette.highlight
                }
                Component {
                    id: sessionRow
                    GX.ItemDelegate {
                        id: row
                        objectName: "sidebarSession-" + sessionId
                        required property int index
                        required property string sessionId
                        required property string title
                        required property string cwd
                        required property string workspaceId
                        required property bool archived
                        required property bool pinned
                        required property bool pinnable
                        required property bool orderMovable
                        required property bool running
                        required property bool unread
                        required property string status
                        required property var session
                        readonly property Item orderGrip: grip
                        readonly property Item actionButton: rowActions
                        width: sessionList.width
                        implicitHeight: Math.max(32, contentItem.implicitHeight + topPadding + bottomPadding)
                        topPadding: Metrics.spaceXS; bottomPadding: Metrics.spaceXS
                        leftPadding: 10; rightPadding: 10
                        focusPolicy: Qt.StrongFocus
                        onActiveFocusChanged: if (activeFocus) {
                            sessionList.currentIndex = index
                            sessionList.positionViewAtIndex(index, ListView.Contain)
                        }
                        Keys.onPressed: event => {
                            if (event.modifiers !== Qt.NoModifier) return
                            switch (event.key) {
                            case Qt.Key_Home: sessionList.focusRow(0); break
                            case Qt.Key_End: sessionList.focusRow(sessionList.count - 1); break
                            case Qt.Key_Up: sessionList.focusRow(index - 1); break
                            case Qt.Key_Down: sessionList.focusRow(index + 1); break
                            default: return
                            }
                            event.accepted = true
                        }
                        highlighted: root.multiSelect ? root.selectedIds.includes(sessionId) : root.engine.selectedSessionId === sessionId
                        background: SidebarSelection {
                            id: selection
                            selected: row.highlighted
                            pointed: row.down || row.hovered
                            keyboardFocus: row.visualFocus
                        }
                        Accessible.selectable: true
                        Accessible.selected: highlighted
                        Accessible.name: (root.multiSelect ? qsTr("选择会话：%1") : qsTr("打开会话：%1")).arg(title || sessionId)
                        Accessible.description: [pinned ? qsTr("已置顶") : "", cwd, sessionId, root.timeLabel(session)].filter(Boolean).join(" · ")
                        contentItem: RowLayout {
                            spacing: 6
                            GX.Label {
                                id: grip
                                objectName: "sessionOrderGrip-" + row.sessionId
                                visible: !row.pinned
                                Layout.preferredWidth: 12
                                Layout.preferredHeight: 22
                                Layout.alignment: Qt.AlignVCenter
                                text: "⋮⋮"
                                font.pixelSize: 18
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                enabled: root.orderAllowed && row.orderMovable && !row.archived
                                opacity: enabled && (row.hovered || row.activeFocus) ? 0.7 : 0
                                Accessible.role: Accessible.Button
                                Accessible.name: qsTr("拖动排序：%1").arg(row.sessionId)
                                Accessible.description: qsTr("按住并拖动，在同一工作区内排序") + " · " + row.sessionId
                            }
                            AppGlyph {
                                visible: row.pinned
                                glyph: "pin"
                                Layout.preferredWidth: 12
                                Layout.preferredHeight: 16
                                Accessible.ignored: true
                            }
                            GX.CheckBox {
                                visible: root.multiSelect
                                checked: root.selectedIds.indexOf(row.sessionId) >= 0
                                Accessible.name: qsTr("选择会话 %1").arg(row.title || row.sessionId)
                                Accessible.description: row.sessionId
                                onClicked: root.toggleSelection(row.sessionId)
                            }
                            GX.Label {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: row.title || qsTr("未命名会话")
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.weight: row.unread || row.highlighted ? Font.DemiBold : Font.Normal
                                color: row.highlighted ? selection.accent : GX.GxdePalette.text
                                Accessible.ignored: true
                            }
                            GX.Label {
                                objectName: "sidebarSessionTime"
                                visible: text.length > 0
                                text: root.timeLabel(row.session)
                                textFormat: Text.PlainText
                                font.pixelSize: Metrics.captionSize
                                color: row.highlighted ? selection.accent : Colors.secondaryInk(GX.GxdeTheme.isDark)
                                Accessible.ignored: true
                            }
                            ActionIconButton {
                                id: rowActions
                                objectName: "sessionActions_" + row.sessionId
                                Layout.preferredWidth: 24
                                Layout.preferredHeight: 24
                                property string focusReturnId: ""
                                visible: !root.multiSelect && (row.hovered || row.activeFocus || activeFocus
                                         || (rowMenu.visible && rowMenu.targetId === row.sessionId)
                                         || focusReturnId === row.sessionId)
                                onActiveFocusChanged: if (activeFocus) focusReturnId = ""
                                glyph: "more"
                                text: qsTr("会话操作")
                                Accessible.description: row.title || row.sessionId
                                onClicked: rowMenu.openFor(row)
                                Keys.onDownPressed: clicked()
                            }
                        }
                        onClicked: {
                            if (root.multiSelect && !root.gestureSelection) root.toggleSelection(sessionId)
                            else {
                                root.resetSelection()
                                root.rangeAnchor = sessionId
                                root.activateSession(sessionId)
                            }
                        }
                    }
                }
                Column {
                    anchors { top: parent.top; topMargin: Math.max(Metrics.spaceL, (parent.height - implicitHeight) * 0.30); horizontalCenter: parent.horizontalCenter }
                    width: parent.width - 16
                    visible: sessionList.count === 0
                    spacing: Metrics.spaceL
                    AppGlyph {
                        anchors.horizontalCenter: parent.horizontalCenter
                        glyph: "conversation"; width: 24; height: 24
                        color: Colors.hintInk(GX.GxdeTheme.isDark)
                    }
                    GX.Label {
                        width: parent.width
                        text: search.text.length ? qsTr("没有匹配的会话")
                              : root.engine.connected ? qsTr("暂无会话") : qsTr("连接主机后查看会话")
                        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                        font.family: Metrics.chatFamily
                        font.pixelSize: Math.max(Metrics.bodySize, root.font.pixelSize)
                        color: Colors.captionInk(GX.GxdeTheme.isDark)
                    }
                }
            }
            ChatWorkspaceTree {
                id: workspaceTree
                Layout.fillWidth: true
                Layout.fillHeight: true
                engine: root.engine
                timeLabel: root.timeLabel
                onSessionActivated: id => root.activateSession(id)
                onNewSessionRequested: (workspaceId, opener) => root.requestNew(workspaceId, opener)
                onWorkspaceRequested: (action, workspaceId, title, opener) => {
                    root.actionOpener = opener
                    root.workspaceRequested(action, workspaceId, title)
                }
            }
        }
        GX.Label {
            objectName: "sessionOrderError"
            Layout.fillWidth: true
            visible: text.length > 0
            text: root.orderError
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.role: Accessible.AlertMessage
            Accessible.name: text
        }
        ExtensionSlot {
            visible: root.extensionsOpen && entries.length > 0
            Layout.fillWidth: true
            host: root.extensions
            slotName: "sidebar"
            sessionId: root.engine.selectedSessionId
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: Metrics.spaceXS
            SidebarAction {
                id: settingsButton
                objectName: "sidebarSettings"
                Layout.fillWidth: true
                leftPadding: 6
                icon.width: 16
                icon.height: 16
                spacing: 8
                glyph: "settings"; text: qsTr("设置")
                onClicked: root.settingsRequested(settingsButton)
            }
            ActionIconButton {
                id: moreButton
                objectName: "sidebarMore"
                glyph: "more"; text: qsTr("更多操作")
                opacity: !Qt.styleHints.useHoverEffects || root.hovered || activeFocus || moreMenu.visible ? 1 : 0
                toolTipEnabled: !moreMenu.visible
                onClicked: moreMenu.open()
                Keys.onDownPressed: moreMenu.open()
                GX.Menu {
                    id: moreMenu
                    objectName: "sidebarMoreMenu"
                    parent: moreButton
                    popupType: Popup.Item
                    focus: true
                    // Anchor to the footer, not the pointer (which may be in the conversation).
                    x: moreButton.mirrored ? 0 : moreButton.width - width
                    y: -height
                    readonly property var hostWindow: moreButton.Window.window
                    readonly property bool hasWorkArea: hostWindow && root.workArea.width > 0 && root.workArea.height > 0
                    leftMargin: hasWorkArea ? Math.max(0, root.workArea.x - hostWindow.x) : 0
                    rightMargin: hasWorkArea ? Math.max(0, hostWindow.x + hostWindow.width - root.workArea.x - root.workArea.width) : 0
                    topMargin: hasWorkArea ? Math.max(0, root.workArea.y - hostWindow.y) : 0
                    bottomMargin: hasWorkArea ? Math.max(0, hostWindow.y + hostWindow.height - root.workArea.y - root.workArea.height) : 0
                    width: hostWindow ? Math.max(1, Math.min(implicitWidth, hostWindow.width - leftMargin - rightMargin)) : implicitWidth
                    height: hostWindow ? Math.max(1, Math.min(implicitHeight, hostWindow.height - topMargin - bottomMargin)) : implicitHeight
                    Binding { target: moreMenu.contentItem; property: "keyNavigationEnabled"; value: false }
                    onOpened: currentIndex = 0
                    onClosed: if (hostWindow && hostWindow.active) root.restoreMenuFocus(moreButton)
                    onCurrentIndexChanged: {
                        if (opened && currentIndex >= 0 && contentItem.contentHeight > contentItem.height)
                            contentItem.positionViewAtIndex(currentIndex, ListView.Contain)
                    }
                    readonly property list<Action> chatListActions: [
                        Action {
                            text: qsTr("搜索与筛选")
                            onTriggered: {
                                root.listToolsOpen = !root.listToolsOpen
                                if (root.listToolsOpen) Qt.callLater(root.focusSearch)
                                else search.clear()
                            }
                        },
                        Action {
                            text: qsTr("多选会话")
                            onTriggered: { root.listToolsOpen = true; root.multiSelect = true }
                        }
                    ]
                    // Qt Menu navigates its content model, including invisible but enabled items.
                    Instantiator {
                        model: root.codeMode ? [] : moreMenu.chatListActions
                        delegate: GX.MenuItem { required property var modelData; action: modelData }
                        onObjectAdded: (index, item) => moreMenu.insertItem(index, item)
                        onObjectRemoved: (index, item) => moreMenu.removeItem(item)
                    }
                    GX.MenuItem { text: qsTr("桌面扩展"); checkable: true; checked: root.extensionsOpen; onTriggered: root.extensionsOpen = checked }
                    GX.MenuItem { objectName: "portalSidebarButton"; text: qsTr("传送门"); onTriggered: root.portalRequested() }
                    GX.MenuItem { objectName: "todoSidebarButton"; text: qsTr("待办"); onTriggered: root.todoRequested() }
                }
            }
        }
    }
}
