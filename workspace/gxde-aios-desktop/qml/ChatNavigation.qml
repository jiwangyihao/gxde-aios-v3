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
            onTextChanged: { root.invalidateDrop(); groupedSessions.invalidate() }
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
            model: groupedSessions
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
            delegate: ItemDelegate {
                id: row
                required property string sessionId
                required property string title
                required property string cwd
                required property bool running
                required property bool unread
                required property string status
                required property var session
                width: sessionList.width
                highlighted: root.engine.selectedSessionId === sessionId
                Accessible.name: qsTr("打开会话：%1").arg(title || sessionId)
                Accessible.description: cwd + " · " + sessionId
                contentItem: RowLayout {
                    spacing: 6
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
        ExtensionSlot {
            Layout.fillWidth: true
            host: root.extensions
            slotName: "sidebar"
            sessionId: root.engine.selectedSessionId
        }
    }
}
