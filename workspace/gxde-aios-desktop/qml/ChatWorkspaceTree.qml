import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQml.Models
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "ChatColors.js" as Colors

FocusScope {
    id: root
    objectName: "workspaceTree"
    required property var engine
    property var timeLabel: null
    signal newSessionRequested(string workspaceId, Item opener)
    signal workspaceRequested(string action, string workspaceId, string title, Item opener)
    signal sessionActivated(string sessionId)

    implicitWidth: 264
    implicitHeight: 400
    readonly property var workspaces: engine.workspaces
    readonly property var connectionEpoch: engine.connectionEpoch
    property var collapsedGroups: Object.create(null)
    property var groups: []
    property var unresolvedRows: []
    property var sessionSnapshots: Object.create(null)
    property int inventoryRevision: 0
    property bool initialized: false
    property string focusedKey: ""
    property bool focusedAdd: false

    onWorkspacesChanged: scheduleInventory()
    onConnectionEpochChanged: expireInventory()
    onEngineChanged: expireInventory()
    Component.onCompleted: {
        initialized = true
        rebuildInventory()
    }

    function scheduleInventory() {
        if (initialized) Qt.callLater(rebuildInventory)
    }
    function expireInventory() {
        if (!initialized) return
        collapsedGroups = Object.create(null)
        groups = []
        unresolvedRows = []
        sessionSnapshots = Object.create(null)
        focusedKey = ""
        focusedAdd = false
        rows.clear()
        ++inventoryRevision
        if (activeFocus) createWorkspace.forceActiveFocus(Qt.OtherFocusReason)
        scheduleInventory()
    }
    function workspaceLabel(workspace) {
        const value = workspace.title || workspace.path || workspace.workspaceId
        const trimmed = value.replace(/[\\/]+$/, "")
        const parts = trimmed.split(/[\\/]/)
        return parts[parts.length - 1] || value
    }
    function workspaceDescription(workspace) {
        const path = workspace.path || workspace.title || ""
        return (path ? path + " · " : "") + "workspaceId: " + workspace.workspaceId
    }
    function hasWorkspace(id) {
        if (id === "") return true
        for (const workspace of workspaces)
            if (workspace.workspaceId === id) return true
        return false
    }
    function rowForSession(id, workspaceId, known, data, pending) {
        let detail = "sessionId: " + id + " · "
        detail += known ? "workspaceId: " + (workspaceId || '""') : qsTr("工作区归属待确认")
        if (data && data.cwd) detail += " · " + data.cwd
        if (workspaceId && !known) detail += " · workspaceId: " + workspaceId
        if (pending) detail += " · " + qsTr("会话信息尚未到达")
        return {rowKey: "s:" + id, rowKind: "session", workspaceId: workspaceId,
                parentKey: known ? "w:" + workspaceId : "",
                sessionId: id, label: data && data.title ? data.title : id, detail: detail}
    }
    function inventoryDataChanged(first, last) {
        // Streaming session changes also emit dataChanged. Only topology or
        // displayed summary changes require another inventory join.
        for (let i = first.row; i <= last.row; ++i) {
            const source = inventory.items.get(i).model
            const previous = sessionSnapshots[source.sessionId]
            const session = engine.sessionForId(source.sessionId)
            const workspaceId = typeof source.workspaceId === "string" ? source.workspaceId
                              : session && typeof session.workspaceId === "string" ? session.workspaceId : undefined
            if (!previous || previous.session !== session || previous.workspaceId !== workspaceId
                || previous.archived !== (source.archived === true)
                || previous.title !== (source.title || (session && session.title) || source.sessionId)
                || previous.cwd !== (source.cwd || (session && session.cwd) || "")) {
                scheduleInventory()
                return
            }
        }
    }
    function rebuildInventory() {
        // One join over the inventories, not one session-model scan per folder.
        // DelegateModel exposes real QAbstractItemModel roles without creating
        // a visual object for every source session.
        const byWorkspace = Object.create(null)
        const memberships = Object.create(null)
        const nextGroups = [{workspaceId: "", label: qsTr("无工作区"),
                             detail: 'workspaceId: "" · ' + qsTr("未关联工作区"),
                             ids: [], rows: [], membershipKnown: true}]
        byWorkspace[""] = nextGroups[0]
        for (const workspace of workspaces) {
            const id = workspace.workspaceId
            if (typeof id !== "string" || !id || byWorkspace[id]) continue
            const ids = workspace.sessionIds
            const known = !!ids && typeof ids !== "string" && typeof ids.length === "number"
            const group = {workspaceId: id, label: workspaceLabel(workspace),
                           detail: workspaceDescription(workspace), ids: known ? ids : [],
                           rows: [], membershipKnown: known}
            byWorkspace[id] = group
            nextGroups.push(group)
            for (const sessionId of group.ids) {
                if (typeof sessionId !== "string" || !sessionId) continue
                // A conflicting inventory cannot honestly place a row in either folder.
                if (memberships[sessionId] !== undefined && memberships[sessionId] !== id)
                    memberships[sessionId] = null
                else if (memberships[sessionId] === undefined)
                    memberships[sessionId] = id
            }
        }

        const bySession = Object.create(null)
        const sessionOrder = []
        for (let i = 0; i < inventory.items.count; ++i) {
            const source = inventory.items.get(i).model
            const id = source.sessionId
            if (typeof id !== "string" || !id || bySession[id]) continue
            const session = engine.sessionForId(id)
            // A missing role is not the empty workspace ID. Only an explicit
            // membership, model role, or real session property establishes it.
            const workspaceId = typeof source.workspaceId === "string" ? source.workspaceId
                              : session && typeof session.workspaceId === "string" ? session.workspaceId : undefined
            bySession[id] = {title: source.title || (session && session.title) || id,
                             cwd: source.cwd || (session && session.cwd) || "",
                             workspaceId: workspaceId, archived: source.archived === true,
                             available: !!session, session: session}
            sessionOrder.push(id)
        }

        const placed = Object.create(null)
        const unknown = []
        for (const group of nextGroups) {
            for (const id of group.ids) {
                if (memberships[id] !== group.workspaceId || placed[id]) continue
                placed[id] = true
                const data = bySession[id]
                if (data && data.archived) continue
                group.rows.push(rowForSession(id, group.workspaceId, true, data, !data || !data.available))
            }
        }
        for (const id of sessionOrder) {
            const data = bySession[id]
            if (placed[id] || data.archived) continue
            const membership = memberships[id]
            const workspaceId = membership === undefined ? data.workspaceId : membership
            const known = typeof workspaceId === "string" && !!byWorkspace[workspaceId]
            const row = rowForSession(id, typeof workspaceId === "string" ? workspaceId : "",
                                      known, data, !data.available)
            if (known) byWorkspace[workspaceId].rows.push(row)
            else unknown.push(row)
        }
        sessionSnapshots = bySession
        groups = nextGroups
        unresolvedRows = unknown
        ++inventoryRevision
        renderRows()
    }
    function renderRows() {
        const next = []
        for (const group of groups) {
            next.push({rowKey: "w:" + group.workspaceId, rowKind: "group", workspaceId: group.workspaceId,
                       sessionId: "", parentKey: "", label: group.label, detail: group.detail})
            if (collapsedGroups[group.workspaceId]) continue
            for (const row of group.rows) next.push(row)
            if (!group.membershipKnown && group.rows.length === 0)
                next.push({rowKey: "p:" + group.workspaceId, rowKind: "notice", workspaceId: group.workspaceId,
                           sessionId: "", parentKey: "", label: qsTr("会话列表尚未到达"), detail: group.detail})
        }
        if (unresolvedRows.length) {
            next.push({rowKey: "unknown", rowKind: "notice", workspaceId: "", sessionId: "", parentKey: "",
                       label: qsTr("工作区待确认"), detail: qsTr("尚无可靠的工作区归属，不属于无工作区")})
            for (const row of unresolvedRows) next.push(row)
        }
        const keys = Object.create(null)
        for (const row of next) keys[row.rowKey] = true
        const existing = Object.create(null)
        for (let i = rows.count - 1; i >= 0; --i) {
            const row = rows.get(i)
            if (!keys[row.rowKey]) {
                if (focusedKey === row.rowKey) {
                    focusedKey = keys[row.parentKey] ? row.parentKey : "w:"
                    focusedAdd = false
                }
                rows.remove(i)
            } else existing[row.rowKey] = true
        }
        // Preserve model rows and focused controls by immutable identity when
        // titles, inventory order, or membership change.
        for (let i = 0; i < next.length; ++i) {
            const wanted = next[i]
            if (i >= rows.count) {
                rows.append(wanted)
                continue
            }
            if (rows.get(i).rowKey !== wanted.rowKey) {
                if (!existing[wanted.rowKey]) rows.insert(i, wanted)
                else {
                    let at = i + 1
                    while (rows.get(at).rowKey !== wanted.rowKey) ++at
                    rows.move(at, i, 1)
                }
            }
            const current = rows.get(i)
            for (const role in wanted)
                if (current[role] !== wanted[role]) rows.setProperty(i, role, wanted[role])
        }
        if (activeFocus && focusedKey) Qt.callLater(restoreRowFocus)
    }
    function setExpanded(id, expanded) {
        if (!hasWorkspace(id) || !!collapsedGroups[id] === !expanded) return
        const next = Object.assign(Object.create(null), collapsedGroups)
        if (expanded) delete next[id]
        else next[id] = true
        collapsedGroups = next
        renderRows()
    }
    function focusRow(index, add, step) {
        const direction = step || 1
        while (index >= 0 && index < rows.count) {
            if (rows.get(index).rowKind !== "notice") {
                list.positionViewAtIndex(index, ListView.Contain)
                list.forceLayout()
                const row = list.itemAtIndex(index)
                if (row && row.enabled) {
                    list.currentIndex = index
                    if (add && row.rowKind === "group") row.addButton.forceActiveFocus(Qt.TabFocusReason)
                    else row.forceActiveFocus(Qt.TabFocusReason)
                    return
                }
            }
            index += direction
        }
    }
    function focusKey(key, add) {
        for (let i = 0; i < rows.count; ++i) {
            if (rows.get(i).rowKey === key) {
                focusRow(i, add)
                return
            }
        }
    }
    function restoreRowFocus() {
        if (activeFocus) focusKey(focusedKey, focusedAdd)
    }
    function activateSession(id, session, epoch) {
        if (epoch === connectionEpoch && session && engine.sessionForId(id) === session)
            sessionActivated(id)
    }
    function requestSession(id, epoch, opener) {
        if (epoch === connectionEpoch && engine.connected && hasWorkspace(id))
            newSessionRequested(id, opener)
    }
    function requestWorkspace(epoch, opener) {
        if (epoch === connectionEpoch && engine.connected)
            workspaceRequested("create", "", "", opener)
    }

    DelegateModel {
        id: inventory
        model: root.engine.sessions
        delegate: Item {}
    }
    Connections {
        target: inventory.items
        function onChanged() { root.scheduleInventory() }
    }
    Connections {
        target: root.engine.sessions
        ignoreUnknownSignals: true
        function onDataChanged(first, last) { root.inventoryDataChanged(first, last) }
        function onModelReset() { root.scheduleInventory() }
        function onRowsInserted() { root.scheduleInventory() }
        function onRowsRemoved() { root.scheduleInventory() }
        function onRowsMoved() { root.scheduleInventory() }
        function onLayoutChanged() { root.scheduleInventory() }
    }
    ListModel { id: rows }

    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceXS
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: Metrics.spaceS
            spacing: Metrics.spaceXS
            GX.Label {
                Layout.fillWidth: true
                text: qsTr("工作区")
                color: Colors.secondaryInk(GX.GxdeTheme.isDark)
                font.pixelSize: Metrics.bodySize
                Accessible.role: Accessible.Heading
            }
            ActionIconButton {
                id: createWorkspace
                objectName: "workspaceCreateButton"
                glyph: "add"
                text: qsTr("新建工作区")
                enabled: root.engine.connected
                property var pressedEpoch: null
                onPressed: pressedEpoch = root.connectionEpoch
                onClicked: {
                    const epoch = pressedEpoch
                    pressedEpoch = null
                    root.requestWorkspace(epoch, createWorkspace)
                }
                onCanceled: pressedEpoch = null
                Accessible.onPressAction: {
                    pressedEpoch = null
                    if (visible && enabled) root.requestWorkspace(root.connectionEpoch, createWorkspace)
                }
                onActiveFocusChanged: if (activeFocus) root.focusedKey = ""
                Keys.onReturnPressed: root.requestWorkspace(root.connectionEpoch, createWorkspace)
                Keys.onEnterPressed: root.requestWorkspace(root.connectionEpoch, createWorkspace)
                Keys.onDownPressed: root.focusRow(0, false)
            }
        }
        ListView {
            id: list
            objectName: "workspaceTreeList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            model: rows
            clip: true
            spacing: 2
            currentIndex: -1
            keyNavigationEnabled: false
            ScrollBar.vertical: GX.ScrollBar {}
            Accessible.role: Accessible.Tree
            Accessible.name: qsTr("工作区与会话")
            delegate: GX.ItemDelegate {
                id: row
                required property int index
                required property string rowKey
                required property string rowKind
                required property string workspaceId
                required property string sessionId
                required property string parentKey
                required property string label
                required property string detail
                readonly property var session: {
                    root.inventoryRevision
                    return rowKind === "session" ? root.engine.sessionForId(sessionId) : null
                }
                readonly property bool expanded: rowKind === "group" && !root.collapsedGroups[workspaceId]
                readonly property Item addButton: addSession
                readonly property string activityLabel: session && typeof root.timeLabel === "function" ? root.timeLabel(session) : ""
                property var pressedIntent: null
                objectName: rowKind === "group" ? "workspaceGroupToggle:" + workspaceId
                          : rowKind === "session" ? "workspaceSession:" + sessionId : "workspaceNotice:" + rowKey
                width: list.width
                implicitHeight: Math.max(Metrics.controlHeight, contentItem.implicitHeight + topPadding + bottomPadding)
                leftPadding: rowKind === "group" ? 10 : 42
                rightPadding: 10
                topPadding: 2
                bottomPadding: 2
                hoverEnabled: true
                focusPolicy: rowKind === "notice" ? Qt.NoFocus : Qt.StrongFocus
                enabled: rowKind === "group" || rowKind === "session" && !!session
                text: rowKind === "session" && session && session.title ? session.title : label
                highlighted: rowKind === "session" && root.engine.selectedSessionId === sessionId
                Accessible.role: rowKind === "group" ? Accessible.Button
                               : rowKind === "session" ? Accessible.TreeItem : Accessible.StaticText
                Accessible.name: text
                Accessible.description: detail + (activityLabel ? " · " + activityLabel : "")
                                        + (rowKind === "group" ? " · " + (expanded ? qsTr("已展开") : qsTr("已折叠")) : "")
                Accessible.selectable: rowKind === "session"
                Accessible.selected: highlighted
                Accessible.onPressAction: {
                    pressedIntent = null
                    activate()
                }
                background: SidebarSelection {
                    id: selection
                    selected: row.highlighted
                    pointed: row.hovered || row.down
                    keyboardFocus: row.visualFocus
                }
                contentItem: RowLayout {
                    spacing: Metrics.spaceS
                    AppGlyph {
                        visible: row.rowKind === "group"
                        Layout.preferredWidth: 14
                        Layout.preferredHeight: 14
                        glyph: row.expanded ? "chevronDown" : "chevronRight"
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: row.text
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        font.pixelSize: row.rowKind === "notice" ? Metrics.smallSize : Metrics.bodySize
                        font.weight: row.highlighted ? Font.DemiBold : Font.Normal
                        color: row.highlighted ? selection.accent
                             : row.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                        Accessible.ignored: true
                    }
                    GX.Label {
                        objectName: "workspaceSessionTime:" + row.sessionId
                        visible: row.rowKind === "session" && text.length > 0
                        Layout.maximumWidth: 64
                        text: row.activityLabel
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        font.pixelSize: Metrics.captionSize
                        color: row.highlighted ? selection.accent : Colors.secondaryInk(GX.GxdeTheme.isDark)
                        Accessible.ignored: true
                    }
                    ActionIconButton {
                        id: addSession
                        objectName: "workspaceGroupAdd:" + row.workspaceId
                        visible: row.rowKind === "group"
                        enabled: root.engine.connected
                        Layout.minimumWidth: implicitWidth
                        implicitWidth: Metrics.compactHeight
                        implicitHeight: Metrics.compactHeight
                        glyph: "add"
                        text: qsTr("在%1中新建会话").arg(row.label)
                        Accessible.description: row.detail
                        property var pressedIntent: null
                        onPressed: pressedIntent = {id: row.workspaceId, epoch: root.connectionEpoch}
                        onClicked: {
                            const intent = pressedIntent
                            pressedIntent = null
                            if (intent) root.requestSession(intent.id, intent.epoch, addSession)
                        }
                        onCanceled: pressedIntent = null
                        Accessible.onPressAction: {
                            pressedIntent = null
                            if (visible && enabled) root.requestSession(row.workspaceId, root.connectionEpoch, addSession)
                        }
                        onActiveFocusChanged: if (activeFocus) {
                            root.focusedKey = row.rowKey
                            root.focusedAdd = true
                        }
                        Keys.onReturnPressed: root.requestSession(row.workspaceId, root.connectionEpoch, addSession)
                        Keys.onEnterPressed: root.requestSession(row.workspaceId, root.connectionEpoch, addSession)
                        Keys.onUpPressed: root.focusRow(row.index - 1, false, -1)
                        Keys.onDownPressed: root.focusRow(row.index + 1, false)
                    }
                }
                function activate() {
                    if (!visible || !enabled) return
                    if (rowKind === "group") root.setExpanded(workspaceId, !expanded)
                    else if (rowKind === "session") root.activateSession(sessionId, session, root.connectionEpoch)
                }
                onPressed: pressedIntent = {key: rowKey, workspaceId: workspaceId, sessionId: sessionId,
                                            session: session, epoch: root.connectionEpoch, expanded: expanded}
                onCanceled: pressedIntent = null
                onClicked: {
                    const intent = pressedIntent
                    pressedIntent = null
                    if (!intent || intent.epoch !== root.connectionEpoch || intent.key !== rowKey) return
                    if (rowKind === "group") root.setExpanded(intent.workspaceId, !intent.expanded)
                    else root.activateSession(intent.sessionId, intent.session, intent.epoch)
                }
                onActiveFocusChanged: if (activeFocus) {
                    root.focusedKey = rowKey
                    root.focusedAdd = false
                    list.currentIndex = index
                }
                Keys.onReturnPressed: activate()
                Keys.onEnterPressed: activate()
                Keys.onLeftPressed: {
                    if (rowKind === "group") root.setExpanded(workspaceId, false)
                    else if (parentKey) root.focusKey(parentKey, false)
                }
                Keys.onRightPressed: {
                    if (rowKind === "group") {
                        if (!expanded) root.setExpanded(workspaceId, true)
                        else if (index + 1 < rows.count && rows.get(index + 1).rowKind === "session") root.focusRow(index + 1, false)
                    }
                }
                Keys.onUpPressed: {
                    if (index === 0) createWorkspace.forceActiveFocus(Qt.BacktabFocusReason)
                    else root.focusRow(index - 1, false, -1)
                }
                Keys.onDownPressed: root.focusRow(index + 1, false)
                Keys.onPressed: event => {
                    if (event.modifiers === Qt.NoModifier && event.key === Qt.Key_Home)
                        root.focusRow(0, false)
                    else if (event.modifiers === Qt.NoModifier && event.key === Qt.Key_End)
                        root.focusRow(rows.count - 1, false, -1)
                    else {
                        event.accepted = false
                        return
                    }
                    event.accepted = true
                }
            }
        }
    }
}
