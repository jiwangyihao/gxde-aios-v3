import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQml.Models
import Gxde.Native 1.0
import GxdeKit 1.0 as GX

GX.Frame {
    id: root
    required property var engine
    required property var extensions
    property bool materialActive: false
    property bool multiSelect: false
    property var selectedIds: []
    property bool showArchived: false
    readonly property string workspaceFilter: engine.selectedWorkspaceId
    property var dropReceiver: null
    property Item actionOpener: null
    property var activeDrop: null
    readonly property bool blankDropAllowed: !!dropReceiver && engine.connected
                                             && !workspaceFilter && !search.text.trim().length && !showArchived
    signal dropRejected(string reason)
    signal newSessionRequested()
    signal renameRequested(string sessionId, string title)
    signal deleteRequested(var sessionIds)
    signal workspaceRequested(string action, string workspaceId, string title)
    signal portalRequested()
    signal todoRequested()
    padding: GX.Theme.spaceM
    background: Rectangle {
        color: GX.Theme.subtle(root.palette)
        opacity: root.materialActive ? 0.84 : 1
        Rectangle {
            anchors { top: parent.top; bottom: parent.bottom; right: root.mirrored ? undefined : parent.right; left: root.mirrored ? parent.left : undefined }
            width: 1
            color: GX.Theme.line(root.palette)
        }
    }

    function focusSearch() { search.forceActiveFocus(Qt.BacktabFocusReason) }
    function restoreMenuFocus(opener) {
        if (opener && opener.visible && opener.enabled) opener.forceActiveFocus(Qt.BacktabFocusReason)
        else focusSearch()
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
        Accessible.name: text
        contentItem: RowLayout {
            spacing: GX.Theme.spaceM
            GX.Icon { glyph: actionControl.glyph; color: actionControl.enabled ? GX.Theme.ink(actionControl.palette) : GX.Theme.muted(actionControl.palette) }
            GX.Label {
                Layout.fillWidth: true
                text: actionControl.text; textFormat: Text.PlainText; elide: Text.ElideRight
                color: actionControl.enabled ? GX.Theme.ink(actionControl.palette) : GX.Theme.muted(actionControl.palette)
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
    }
    function resetSelection() {
        selectedIds = []
        multiSelect = false
    }

    function invalidateDrop() {
        if (activeDrop) activeDrop.invalid = true
    }
    function dropTargetAt(x, y) {
        if (x < 0 || y < 0 || x >= sessionList.width || y >= sessionList.height)
            return null
        const item = sessionList.itemAt(x + sessionList.contentX, y + sessionList.contentY)
        if (item) {
            const point = item.mapFromItem(sessionList, x, y)
            if (point.x >= 0 && point.y >= 0 && point.x < item.width && point.y < item.height)
                return {sessionId: item.sessionId, session: item.session}
        }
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

    onVisibleChanged: invalidateDrop()
    Connections {
        target: groupedSessions
        function onModelReset() { root.invalidateDrop() }
        function onRowsRemoved() { root.invalidateDrop() }
        function onLayoutChanged() { root.invalidateDrop() }
    }

    SortFilterProxyModel {
        id: groupedSessions
        model: root.engine.sessions
        sorters: [RoleSorter { roleName: "workspaceId" }]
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
    onWorkspaceFilterChanged: { invalidateDrop(); groupedSessions.invalidate() }
    onShowArchivedChanged: { invalidateDrop(); groupedSessions.invalidate() }

    ColumnLayout {
        anchors.fill: parent
        spacing: GX.Theme.spaceM
        GX.Label {
            Layout.fillWidth: true
            Layout.margins: GX.Theme.spaceS
            text: "GXDE AIOS"
            font.pixelSize: GX.Theme.titleSize
            font.bold: true
            color: GX.Theme.ink(root.palette)
            Accessible.role: Accessible.Heading
        }
        SidebarAction {
            id: newSessionButton
            objectName: "newSessionSidebarButton"
            Layout.fillWidth: true
            glyph: "add"
            text: qsTr("新建会话")
            enabled: root.engine.connected
            onClicked: { root.actionOpener = newSessionButton; root.newSessionRequested() }
        }
        GX.TextField {
            id: search
            objectName: "sessionSearch"
            Layout.fillWidth: true
            placeholderText: qsTr("搜索会话或工作目录")
            Accessible.name: placeholderText
            selectByMouse: true
            onTextChanged: { root.invalidateDrop(); groupedSessions.invalidate() }
        }
        RowLayout {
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
                    leftPadding: 6
                    rightPadding: 22
                }
                delegate: GX.ItemDelegate {
                    id: workspaceOption
                    required property var modelData
                    required property int index
                    width: ListView.view.width
                    palette: workspaceSelector.palette
                    font: workspaceSelector.font
                    spacing: GX.Theme.spaceM
                    text: modelData.title || modelData.path || modelData.workspaceId
                    highlighted: workspaceSelector.highlightedIndex === index
                    hoverEnabled: workspaceSelector.hoverEnabled
                    Accessible.name: qsTr("筛选工作区：%1").arg(text)
                    Accessible.selected: workspaceSelector.currentIndex === index
                    indicator: GX.Icon {
                        implicitWidth: GX.Theme.spaceXL
                        implicitHeight: GX.Theme.spaceXL
                        x: workspaceOption.mirrored ? workspaceOption.width - width - workspaceOption.rightPadding : workspaceOption.leftPadding
                        y: workspaceOption.topPadding + (workspaceOption.availableHeight - height) / 2
                        glyph: "check"
                        color: GX.Theme.accent(workspaceOption.palette)
                        visible: workspaceSelector.currentIndex === workspaceOption.index
                        Accessible.ignored: true
                    }
                    contentItem: GX.Label {
                        text: workspaceOption.text
                        font: workspaceOption.font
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
            GX.IconButton {
                id: workspaceActions
                objectName: "workspaceActionsButton"
                glyph: "more"
                text: qsTr("工作区操作")
                onClicked: { root.actionOpener = workspaceActions; workspaceMenu.popup(workspaceActions, 0, height) }
                Keys.onDownPressed: clicked()
                GX.Menu {
                    id: workspaceMenu
                    objectName: "workspaceActionsMenu"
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
            Layout.fillWidth: true
            GX.Label { Layout.fillWidth: true; text: qsTr("会话"); font.bold: true; color: GX.Theme.muted(root.palette); Accessible.role: Accessible.Heading }
            GX.Button {
                objectName: "selectChatSessions"
                flat: true
                text: root.multiSelect ? qsTr("完成") : qsTr("多选")
                onClicked: {
                    root.multiSelect = !root.multiSelect
                    if (!root.multiSelect) root.selectedIds = []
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
                onClicked: root.selectedIds = []
            }
            GX.Button {
                id: deleteSelected
                objectName: "deleteSelectedSessions"
                text: qsTr("删除")
                enabled: root.engine.connected && root.selectedIds.length > 0
                onClicked: { root.actionOpener = deleteSelected; root.deleteRequested(root.selectedIds.slice()) }
            }
        }
        ListView {
            id: sessionList
            objectName: "sessionList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: groupedSessions
            spacing: 2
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
                visible: root.blankDropAllowed && height > 0
                Accessible.role: Accessible.Pane
                Accessible.name: qsTr("会话列表空白投递区")
                Accessible.description: qsTr("拖入图文只新建一个 Chat 会话并保存草稿；不会发送。")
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
            section.property: "workspaceId"
            section.criteria: ViewSection.FullString
            section.delegate: GX.Label {
                required property string section
                width: sessionList.width
                topPadding: GX.Theme.spaceL
                bottomPadding: GX.Theme.spaceS
                text: root.workspaceTitle(section)
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.bold: true
                color: GX.Theme.muted(root.palette)
            }
            delegate: GX.ItemDelegate {
                id: row
                required property string sessionId
                required property string title
                required property string cwd
                required property bool running
                required property bool unread
                required property string status
                required property var session
                width: sessionList.width
                implicitHeight: Math.max(GX.Theme.rowHeight, contentItem.implicitHeight + topPadding + bottomPadding)
                topPadding: GX.Theme.spaceXS; bottomPadding: GX.Theme.spaceXS
                leftPadding: GX.Theme.spaceL; rightPadding: GX.Theme.spaceXS
                highlighted: root.engine.selectedSessionId === sessionId
                Accessible.selected: highlighted
                Accessible.name: qsTr("打开会话：%1").arg(title || sessionId)
                Accessible.description: cwd + " · " + sessionId
                contentItem: RowLayout {
                    spacing: 6
                    GX.CheckBox {
                        visible: root.multiSelect
                        checked: root.selectedIds.indexOf(row.sessionId) >= 0
                        Accessible.name: qsTr("选择会话 %1").arg(row.title)
                        onClicked: root.toggleSelection(row.sessionId)
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        GX.Label {
                            Layout.fillWidth: true
                            text: row.title || qsTr("未命名会话")
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.bold: row.unread || row.highlighted
                            color: row.highlighted ? GX.Theme.accent(row.palette) : GX.Theme.ink(row.palette)
                        }
                        GX.Label {
                            Layout.fillWidth: true
                            text: row.running ? qsTr("正在运行…") : row.cwd || row.status
                            textFormat: Text.PlainText
                            elide: Text.ElideMiddle
                            color: GX.Theme.muted(row.palette)
                            font.pixelSize: GX.Theme.captionSize
                        }
                    }
                    GX.IconButton {
                        id: rowActions
                        objectName: "sessionActions_" + row.sessionId
                        visible: !root.multiSelect
                        glyph: "more"
                        text: qsTr("会话操作")
                        Accessible.description: row.title || row.sessionId
                        onClicked: { root.actionOpener = rowActions; rowMenu.popup(rowActions, 0, height) }
                        Keys.onDownPressed: clicked()
                    }
                }
                Rectangle {
                    visible: row.highlighted
                    anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                    width: 3; height: parent.height - GX.Theme.spaceXL
                    radius: 1.5
                    color: GX.Theme.accent(row.palette)
                }
                onClicked: {
                    if (root.multiSelect)
                        root.toggleSelection(sessionId)
                    else
                        root.engine.selectSession(sessionId)
                }
                GX.Menu {
                    id: rowMenu
                    property bool launchingAction: false
                    onAboutToShow: launchingAction = false
                    onClosed: if (!launchingAction) root.restoreMenuFocus(rowActions)
                    GX.MenuItem {
                        text: qsTr("重命名…")
                        enabled: root.engine.connected
                        onTriggered: root.afterMenu(rowMenu, () => root.renameRequested(row.sessionId, row.title))
                    }
                    GX.MenuItem {
                        text: qsTr("创建分支")
                        enabled: root.engine.connected
                        onTriggered: root.engine.forkSession(row.sessionId, -1)
                    }
                    GX.MenuItem {
                        text: qsTr("删除…")
                        enabled: root.engine.connected
                        onTriggered: root.afterMenu(rowMenu, () => root.deleteRequested([row.sessionId]))
                    }
                }
            }
            GX.Label {
                anchors.centerIn: parent
                width: parent.width - 16
                visible: sessionList.count === 0
                text: search.text.length ? qsTr("没有匹配的会话")
                      : root.engine.connected ? qsTr("还没有会话\n选择“新建会话”开始") : qsTr("连接主机后查看会话")
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                color: GX.Theme.muted(root.palette)
            }
        }
        ExtensionSlot {
            Layout.fillWidth: true
            host: root.extensions
            slotName: "sidebar"
            sessionId: root.engine.selectedSessionId
        }
        GX.MenuSeparator { Layout.fillWidth: true }
        GX.Label { text: qsTr("桌面工具"); color: GX.Theme.muted(root.palette); font.pixelSize: GX.Theme.smallSize; Accessible.role: Accessible.Heading }
        RowLayout {
            Layout.fillWidth: true
            spacing: GX.Theme.spaceXS
            SidebarAction {
                objectName: "portalSidebarButton"
                Layout.fillWidth: true
                glyph: "portal"; text: qsTr("传送门")
                onClicked: root.portalRequested()
            }
            SidebarAction {
                objectName: "todoSidebarButton"
                Layout.fillWidth: true
                glyph: "todo"; text: qsTr("待办")
                onClicked: root.todoRequested()
            }
        }
    }
}
