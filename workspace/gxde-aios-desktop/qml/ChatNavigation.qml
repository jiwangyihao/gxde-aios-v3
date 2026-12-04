import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQml.Models
import Gxde.Native 1.0

Frame {
    id: root
    required property var engine
    required property var extensions
    property bool materialActive: false
    property bool multiSelect: false
    property var selectedIds: []
    property bool showArchived: false
    readonly property string workspaceFilter: engine.selectedWorkspaceId
    property var dropReceiver: null
    property var activeDrop: null
    readonly property bool blankDropAllowed: !!dropReceiver && engine.connected
                                             && !workspaceFilter && !search.text.trim().length && !showArchived
    readonly property bool orderAllowed: visible && engine.connected && !multiSelect && !search.text.trim().length
    property var orderDrag: null
    property bool orderDragging: false
    property string orderError: ""
    property var lastOrderSubmission: null
    readonly property var orderTarget: orderDragging && orderDrag
                                       ? orderTargetAt(orderPointer.mouseX, orderPointer.mouseY, orderDrag) : null
    signal dropRejected(string reason)
    signal newSessionRequested()
    signal renameRequested(string sessionId, string title)
    signal deleteRequested(var sessionIds)
    signal workspaceRequested(string action, string workspaceId, string title)
    padding: 10
    background: Rectangle {
        color: root.palette.alternateBase
        opacity: root.materialActive ? 0.84 : 1
        border.color: root.palette.mid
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
    }
    function resetSelection() {
        selectedIds = []
        multiSelect = false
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
    function beginOrderDrag(x, y) {
        const item = orderGripAt(x, y)
        if (!item) return false
        const workspace = engine.workspaces.find(value => value.workspaceId === item.workspaceId)
        if (!workspace || !workspace.sessionIds || workspace.sessionIds.indexOf(item.sessionId) < 0)
            return false
        // Capture only stable values, never a delegate, row index or live revision binding.
        orderDrag = {sessionId: item.sessionId, workspaceId: item.workspaceId,
                     observedOrder: Array.from(workspace.sessionIds), epoch: engine.connectionEpoch,
                     revision: workspace.orderRevision || "",
                     workspaceFilter: workspaceFilter, showArchived: showArchived,
                     x: x, y: y}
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
            orderError = qsTr("会话 %1 未排序：目标无效，或连接、筛选、归档状态已变化。").arg(captured.sessionId)
            return
        }
        if (destination.beforeSessionId === captured.sessionId) return
        // Never substitute a new feed snapshot for the order the user actually dragged.
        lastOrderSubmission = captured
        engine.moveSessionBefore(captured.workspaceId, captured.sessionId, destination.beforeSessionId,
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
        function onModelReset() { root.invalidateDrop() }
        function onRowsRemoved() { root.invalidateDrop() }
        function onLayoutChanged() { root.invalidateDrop() }
    }
    Connections {
        target: root.engine
        function onSessionOrderFailed(sessionId, reason) {
            const submitted = root.lastOrderSubmission
            if (!submitted || submitted.sessionId !== sessionId) return
            root.lastOrderSubmission = null
            if (!root.orderScopeValid(submitted)) return
            root.orderError = reason.indexOf("workspace/order-conflict") >= 0
                ? qsTr("会话 %1 排序冲突：顺序已改变，请重新拖动。%2").arg(sessionId).arg(reason)
                : qsTr("会话 %1 排序失败：%2").arg(sessionId).arg(reason)
        }
    }

    SortFilterProxyModel {
        id: groupedSessions
        model: root.engine.sessions
        sorters: [RoleSorter { roleName: "workspaceId" }, RoleSorter { roleName: "manualRank" }]
        filters: [FunctionFilter {
            component RoleData: QtObject {
                property string title
                property string cwd
                property string workspaceId
                property bool archived
            }
            function filter(data: RoleData): bool {
                const query = search.text.trim().toLocaleLowerCase()
                return (root.showArchived || !data.archived)
                       && (!root.engine.selectedWorkspaceId || data.workspaceId === root.engine.selectedWorkspaceId)
                       && (!query || data.title.toLocaleLowerCase().includes(query)
                           || data.cwd.toLocaleLowerCase().includes(query))
            }
        }]
    }
    onWorkspaceFilterChanged: { invalidateDrop(); invalidateOrderDrag(); groupedSessions.invalidate() }
    onShowArchivedChanged: { invalidateDrop(); invalidateOrderDrag(); groupedSessions.invalidate() }

    ColumnLayout {
        anchors.fill: parent
        spacing: 8
        RowLayout {
            Layout.fillWidth: true
            Label { Layout.fillWidth: true; text: qsTr("会话"); font.bold: true; font.pixelSize: 18 }
            ToolButton {
                text: root.multiSelect ? qsTr("完成") : qsTr("多选")
                onClicked: {
                    root.multiSelect = !root.multiSelect
                    if (!root.multiSelect)
                        root.selectedIds = []
                }
            }
            ToolButton {
                text: "+"
                enabled: root.engine.connected
                Accessible.name: qsTr("新建会话")
                onClicked: root.newSessionRequested()
            }
        }
        TextField {
            id: search
            objectName: "sessionSearch"
            Layout.fillWidth: true
            placeholderText: qsTr("搜索会话或工作目录")
            selectByMouse: true
            onTextChanged: { root.invalidateDrop(); root.invalidateOrderDrag(); groupedSessions.invalidate() }
        }
        RowLayout {
            Layout.fillWidth: true
            ComboBox {
                id: workspaceSelector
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
                contentItem: Label {
                    text: workspaceSelector.displayText
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: 6
                    rightPadding: 22
                }
                delegate: ItemDelegate {
                    required property var modelData
                    width: workspaceSelector.width
                    Accessible.name: qsTr("筛选工作区：%1").arg(modelData.title || modelData.path || modelData.workspaceId)
                    contentItem: Label {
                        text: modelData.title || modelData.path || modelData.workspaceId
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                    }
                }
                onActivated: index => root.engine.selectedWorkspaceId = model[index].workspaceId
                Accessible.name: qsTr("工作区筛选")
            }
            ToolButton {
                text: "…"
                Accessible.name: qsTr("工作区操作")
                onClicked: workspaceMenu.popup()
                Menu {
                    id: workspaceMenu
                    MenuItem {
                        text: qsTr("新建工作区…")
                        enabled: root.engine.connected
                        onTriggered: root.workspaceRequested("create", "", "")
                    }
                    MenuItem {
                        text: qsTr("重命名工作区…")
                        enabled: root.engine.connected && root.engine.selectedWorkspaceId.length > 0
                        onTriggered: root.workspaceRequested("rename", root.engine.selectedWorkspaceId,
                                                               root.workspaceTitle(root.engine.selectedWorkspaceId))
                    }
                    MenuItem {
                        text: qsTr("删除工作区…")
                        enabled: root.engine.connected && root.engine.selectedWorkspaceId.length > 0
                        onTriggered: root.workspaceRequested("delete", root.engine.selectedWorkspaceId,
                                                               root.workspaceTitle(root.engine.selectedWorkspaceId))
                    }
                    MenuSeparator {}
                    MenuItem {
                        text: qsTr("显示已归档会话")
                        checkable: true
                        checked: root.showArchived
                        onTriggered: root.showArchived = checked
                    }
                }
            }
        }
        RowLayout {
            visible: root.multiSelect
            Layout.fillWidth: true
            Label { Layout.fillWidth: true; text: qsTr("已选择 %1 项").arg(root.selectedIds.length) }
            ToolButton {
                text: qsTr("清除")
                enabled: root.selectedIds.length > 0
                onClicked: root.selectedIds = []
            }
            Button {
                text: qsTr("删除")
                enabled: root.engine.connected && root.selectedIds.length > 0
                onClicked: root.deleteRequested(root.selectedIds.slice())
            }
        }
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
            spacing: 3
            ScrollBar.vertical: ScrollBar {}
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
                Accessible.name: qsTr("会话列表空白投递区")
                Accessible.description: root.blankDropAllowed
                    ? qsTr("拖动会话到此处移至原工作区末尾；拖入图文只新建一个 Chat 会话并保存草稿，不会发送。")
                    : qsTr("拖动会话到此处移至原工作区末尾。")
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
                parent: sessionList
                anchors.fill: parent
                z: 3
                acceptedButtons: Qt.LeftButton
                hoverEnabled: true
                preventStealing: true
                scrollGestureEnabled: false
                cursorShape: root.orderDragging ? Qt.ClosedHandCursor
                             : root.orderGripAt(mouseX, mouseY) ? Qt.OpenHandCursor : Qt.ArrowCursor
                onPressed: mouse => { mouse.accepted = root.beginOrderDrag(mouse.x, mouse.y) }
                onPositionChanged: mouse => {
                    if (root.orderDrag && (Math.abs(mouse.x - root.orderDrag.x) >= drag.threshold
                                           || Math.abs(mouse.y - root.orderDrag.y) >= drag.threshold))
                        root.orderDragging = true
                }
                onReleased: mouse => root.finishOrderDrag(mouse.x, mouse.y)
                onCanceled: root.cancelOrderDrag()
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
                color: root.palette.highlight
            }
            section.property: "workspaceId"
            section.criteria: ViewSection.FullString
            section.delegate: Label {
                required property string section
                width: sessionList.width
                topPadding: 12
                bottomPadding: 6
                text: root.workspaceTitle(section)
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.bold: true
                opacity: 0.65
            }
            Component {
                id: sessionRow
                ItemDelegate {
                    id: row
                    required property int index
                    required property string sessionId
                    required property string title
                    required property string cwd
                    required property string workspaceId
                    required property bool archived
                    required property bool orderMovable
                    required property bool running
                    required property bool unread
                    required property string status
                    required property var session
                    readonly property Item orderGrip: grip
                    width: sessionList.width
                    highlighted: root.engine.selectedSessionId === sessionId
                    Accessible.name: qsTr("打开会话：%1").arg(title || sessionId)
                    Accessible.description: cwd + " · " + sessionId
                    contentItem: RowLayout {
                        spacing: 6
                        Label {
                            id: grip
                            objectName: "sessionOrderGrip-" + row.sessionId
                            Layout.preferredWidth: 24
                            Layout.preferredHeight: 36
                            Layout.alignment: Qt.AlignVCenter
                            text: "⋮⋮"
                            font.pixelSize: 18
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            enabled: root.orderAllowed && row.orderMovable && !row.archived
                            opacity: enabled ? 0.7 : 0.25
                            Accessible.role: Accessible.Button
                            Accessible.name: qsTr("拖动排序：%1").arg(row.sessionId)
                            Accessible.description: qsTr("按住并拖动，在同一工作区内排序") + " · " + row.sessionId
                        }
                        CheckBox {
                            visible: root.multiSelect
                            checked: root.selectedIds.indexOf(row.sessionId) >= 0
                            Accessible.name: qsTr("选择会话 %1").arg(row.title)
                            onClicked: root.toggleSelection(row.sessionId)
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 3
                            Label {
                                Layout.fillWidth: true
                                text: row.title || qsTr("未命名会话")
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.bold: row.unread
                            }
                            Label {
                                Layout.fillWidth: true
                                text: row.running ? qsTr("正在运行…") : row.cwd || row.status
                                textFormat: Text.PlainText
                                elide: Text.ElideMiddle
                                opacity: 0.65
                                font.pixelSize: 11
                            }
                        }
                        ToolButton {
                            visible: !root.multiSelect
                            text: "…"
                            Accessible.name: qsTr("会话操作")
                            onClicked: rowMenu.popup()
                        }
                    }
                    onClicked: {
                        if (root.multiSelect)
                            root.toggleSelection(sessionId)
                        else
                            root.engine.selectSession(sessionId)
                    }
                    Menu {
                        id: rowMenu
                        MenuItem {
                            text: qsTr("重命名…")
                            enabled: root.engine.connected
                            onTriggered: root.renameRequested(row.sessionId, row.title)
                        }
                        MenuItem {
                            text: qsTr("创建分支")
                            enabled: root.engine.connected
                            onTriggered: root.engine.forkSession(row.sessionId, -1)
                        }
                        MenuItem {
                            text: qsTr("删除…")
                            enabled: root.engine.connected
                            onTriggered: root.deleteRequested([row.sessionId])
                        }
                    }
                }
            }
            Label {
                anchors.centerIn: parent
                width: parent.width - 16
                visible: sessionList.count === 0
                text: search.text.length ? qsTr("没有匹配的会话")
                      : root.engine.connected ? qsTr("还没有会话\n点击 + 开始") : qsTr("连接主机后查看会话")
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                opacity: 0.6
            }
        }
        Label {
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
            Layout.fillWidth: true
            host: root.extensions
            slotName: "sidebar"
            sessionId: root.engine.selectedSessionId
        }
    }
}
