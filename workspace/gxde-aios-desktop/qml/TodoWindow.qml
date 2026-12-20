import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

GX.ApplicationWindow {
    id: todoWindow
    required property var store
    required property var service
    signal connectionRequested()
    property QtObject windowLifetime
    property var pending: null
    property string confirmedNotice: ""
    property var editRef: null
    property var removeRef: null
    property bool filtersOpen: false
    property bool quickEntryOpen: false
    readonly property int rowHeight: Math.max(Metrics.rowHeight, Math.ceil(font.pixelSize * 1.8))
    readonly property bool writable: service.ready && !service.busy && !pending
    readonly property bool reviewingAdd: !!service.unconfirmedAdd
    readonly property bool loadingList: service.awaitingSnapshot && !reviewingAdd
    readonly property bool needsServiceAttention: !service.ready || !!service.error || reviewingAdd
    readonly property var rows: service.todos
    readonly property int pendingCount: rows.filter(item => !item.done).length
    readonly property string serviceStatus: {
        if (reviewingAdd) {
            if (!service.authenticated) return qsTr("新增结果待确认。重新连接原主机，再刷新列表。")
            if (!service.ready) return qsTr("新增结果待确认。请刷新列表，看看这条待办是否已添加。")
            if (!service.canReeditAdd) return qsTr("待办发往了另一台主机。请回到原主机核对。")
            return qsTr("已刷新列表。如果事项已添加，请点“结束核对”；如需重新提交，请点“重新编辑上次新增”。")
        }
        if (loadingList) return qsTr("正在读取共享待办…")
        if (service.error) return service.error
        if (!service.authenticated) return qsTr("未连接待办主机。可以先写草稿，连接后再保存。")
        if (!service.ready) return qsTr("尚未读到待办。请刷新列表。")
        return service.busy ? qsTr("正在保存，请等待主机确认。") : qsTr("待办已同步。")
    }
    readonly property bool filtering: search.text.length > 0 || filter.currentIndex !== 0
    readonly property var visibleTodos: {
        const items = rows
        if (!filtering) return items
        const query = search.text.toLocaleLowerCase()
        const state = filter.currentIndex
        return items.filter(item => (state === 0 || item.done === (state === 2))
                                    && (!query || item.text.toLocaleLowerCase().includes(query)))
    }

    objectName: "todoWindow"
    title: qsTr("待办 · GXDE AIOS")
    minimumWidth: Math.min(320, Screen.desktopAvailableWidth || 320)
    maximumWidth: minimumWidth
    width: minimumWidth
    minimumHeight: Math.min(100, Screen.desktopAvailableHeight || 100)
    // The compact list reserves an 80px viewport; populated rows add 8px of breathing room.
    height: Math.max(minimumHeight, Math.min(Screen.desktopAvailableHeight || 480,
        Math.max(Math.max(80, Math.min(6, rows.length) * rowHeight + Metrics.spaceM) + 56, panel.implicitHeight + 12)))
    visible: false
    flags: Qt.Window | Qt.FramelessWindowHint | (store.todoOnTop ? Qt.WindowStaysOnTopHint : 0)
    color: "transparent"
    background: Rectangle {
        color: GX.GxdePalette.dark ? "#131316" : GX.GxdePalette.dialogBackground
        opacity: placement.backdropActive ? 0.86 : 1.0
        radius: 16
    }

    // The independent entry form follows the system dialog palette, not the floating list.
    SystemPalette { id: formPalette; colorGroup: SystemPalette.Active }

    component FormButton: GX.Button {
        id: action
        property bool systemForm: true
        readonly property color ink: systemForm ? formPalette.buttonText : GX.GxdePalette.text
        Accessible.name: text
        contentItem: GX.Label {
            text: action.text
            font: action.font
            color: action.enabled ? action.ink : Qt.alpha(action.ink, 0.5)
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            Accessible.ignored: true
        }
        background: Rectangle {
            implicitWidth: 80
            implicitHeight: 24
            radius: Metrics.radiusS
            color: Qt.tint(action.systemForm ? formPalette.base : GX.GxdePalette.dialogBackground,
                           Qt.alpha(action.ink, action.down ? 0.14 : action.hovered ? 0.08 : 0.015))
            border.width: action.visualFocus ? Metrics.focusWidth : 1
            border.color: action.visualFocus ? GX.GxdePalette.highlight : Qt.alpha(action.ink, 0.15)
        }
    }

    component HeaderButton: ActionIconButton {
        id: action
        implicitWidth: 26
        implicitHeight: 26
        leftPadding: 4; rightPadding: 4; topPadding: 4; bottomPadding: 4
        background: Rectangle {
            radius: Metrics.radiusM
            color: action.hovered || action.down ? Qt.alpha(GX.GxdePalette.highlight, 0.28)
                : action.glyph === "add" ? Qt.alpha(GX.GxdePalette.text, 0.08) : "transparent"
            border.width: action.visualFocus ? Metrics.focusWidth : 0
            border.color: GX.GxdePalette.highlight
        }
        contentItem: AppGlyph { glyph: action.glyph; color: GX.GxdePalette.dialogActionText }
    }

    function openWindow(addEntry) {
        if (visibility === Window.Minimized) showNormal()
        else if (!visible) show()
        if (newEntry.visible) {
            newEntry.raise()
            newEntry.requestActivate()
            return
        }
        // The row editor is a separate native window; activating its parent steals focus.
        if (editDialog.visible) {
            const editor = editText.Window.window
            editor.raise()
            editor.requestActivate()
            return
        }
        raise()
        requestActivate()
        if (removeDialog.visible) return
        if (newTodo.text.length) showQuickEntry()
        else if (addEntry) openNewEntry()
        else focusDefault(Qt.OtherFocusReason)
    }
    function focusDefault(reason) {
        const target = quickEntryOpen ? newTodo : newButton
        target.forceActiveFocus(reason)
    }
    function showQuickEntry() {
        quickEntryOpen = true
        newTodo.forceActiveFocus(Qt.ShortcutFocusReason)
    }
    function closeQuickEntry() {
        const restore = newTodo.activeFocus || quickAdd.activeFocus
        quickEntryOpen = false
        if (restore) newButton.forceActiveFocus(Qt.BacktabFocusReason)
    }
    function focusTodoInput() {
        if (filtersOpen) search.forceActiveFocus(Qt.BacktabFocusReason)
        else showQuickEntry()
    }
    function openNewEntry() {
        if (!newEntry.visible) newEntry.opener = activeFocusItem || newButton
        newEntry.show()
        newEntry.raise()
        newEntry.requestActivate()
        entryText.forceActiveFocus(Qt.PopupFocusReason)
    }
    function appendDraft(text) {
        if (!text) return
        newTodo.text = newTodo.text ? newTodo.text + "\n" + text : text
        if (pending?.field === newTodo) {
            pending.appendedText = pending.appendedText ? pending.appendedText + "\n" + text : text
            pending.expectedText = newTodo.text
        }
        showQuickEntry()
    }
    function canAdd(field) {
        return !reviewingAdd && writable && field.text.trim().length > 0 && (!field.draftOwner || field.draftOwner === service.ownerId)
    }
    function submitText(field, dialog, ref) {
        if (ref ? !editDialog.canSave : !canAdd(field)) return
        const owner = ref ? ref.owner : service.ownerId
        if (!ref) field.draftOwner = owner
        pending = {field, dialog, owner, adding: !ref, expectedText: field.text, appendedText: ""}
        const sent = ref ? service.updateTodo(owner, ref.id, ref.revision, {text: field.text})
                         : service.addTodo(owner, field.text)
        if (!sent) pending = null
    }
    function captureRow(item) {
        const i = rows.findIndex(row => row.id === item.id)
        return {id: item.id, revision: item.revision, text: item.text, done: item.done,
                owner: service.ownerId, order: service.orderRevision,
                previous: i > 0 ? rows[i-1].id : null,
                canMoveDown: i >= 0 && i+1 < rows.length, afterNext: i+2 < rows.length ? rows[i+2].id : ""}
    }
    function canWrite(ref) { return !!ref && writable && ref.owner === service.ownerId }
    onWritableChanged: if (writable && todoList && todoList.returnTarget) Qt.callLater(todoList.restoreRowFocus)
    function editItem(ref) {
        if (!ref) return
        editRef = ref
        editText.text = ref.text
        editDialog.open()
    }
    component RemovalMenuItem: GX.MenuItem {
        signal reviewRequested(int openingKey)
        Keys.onPressed: event => {
            if (removeDialog.acceptOpeningPress(event)) {
                menu.close()
                reviewRequested(event.key)
            }
        }
        onTriggered: reviewRequested(0)
    }
    function openCompletedCleanup(owner, openingKey) {
        if (!writable || owner !== service.ownerId) return
        const targets = []
        for (const row of rows) {
            if (row.done) targets.push({id: row.id, revision: row.revision, text: row.text})
        }
        if (!targets.length) return
        removeDialog.openFor({owner, completedRows: targets}, openingKey)
    }
    function confirmRemove() {
        const ref = removeRef
        if (!removeDialog.canConfirm) return
        pending = {owner: ref.owner, dialog: removeDialog}
        const sent = removeDialog.bulk
            ? service.clearCompleted(ref.owner, ref.completedRows.map(row => ({id: row.id, expectedRevision: row.revision})))
            : service.removeTodo(ref.owner, ref.id, ref.revision)
        if (!sent) pending = null
    }
    Connections {
        target: todoWindow.service
        function onOwnerIdChanged() { todoWindow.confirmedNotice = "" }
        function onBusyChanged() { if (todoWindow.service.busy) todoWindow.confirmedNotice = "" }
        function onMutationFinished(ok, code) {
            const submission = todoWindow.pending
            todoWindow.pending = null
            if (!submission) return
            if (!ok && submission.dialog === removeDialog && removeDialog.bulk) {
                removeDialog.needsReview = true
                return
            }
            if (!ok && submission.dialog === editDialog
                    && ["todo/stale-row", "todo/not-found", "todo/wrong-owner", "todo/outcome-unknown"].includes(code)) {
                editDialog.refusal = code
                return
            }
            if (!ok && code === "todo/outcome-unknown" && submission.adding && todoWindow.reviewingAdd) {
                // Only detach what was sent. Portal text appended while waiting is still a draft.
                if (submission.field.text === submission.expectedText)
                    submission.field.text = submission.appendedText
                if (submission.dialog) submission.dialog.close()
                return
            }
            if (!ok || submission.owner !== todoWindow.service.ownerId) return
            todoWindow.confirmedNotice = submission.adding ? qsTr("待办已添加。")
                : submission.dialog === removeDialog ? qsTr("待办已删除。") : qsTr("修改已保存。")
            if (submission.field) {
                if (submission.field.text !== submission.expectedText) return
                if (submission.appendedText) submission.field.text = submission.appendedText
                else submission.field.clear()
                if (submission.field === newTodo && !newTodo.text.length) todoWindow.closeQuickEntry()
            }
            if (submission.dialog) submission.dialog.close()
        }
    }
    component AddField: GX.TextField {
        property string draftOwner: ""
        font.pixelSize: Metrics.bodySize
        implicitHeight: Math.max(Metrics.controlHeight, contentHeight + topPadding + bottomPadding)
        leftPadding: Metrics.spaceL
        rightPadding: Metrics.spaceL
        topPadding: Metrics.spaceS
        bottomPadding: Metrics.spaceS
        hoverEnabled: true
        selectByMouse: true
        readOnly: todoWindow.pending?.field === this
        onTextChanged: {
            if (!text.length) draftOwner = ""
            else if (!draftOwner && todoWindow.service.ready) draftOwner = todoWindow.service.ownerId
        }
    }

    component DraftTransfer: ColumnLayout {
        id: transfer
        required property AddField field
        signal buttonFocused()
        visible: field.visible && !!field.draftOwner && service.ready && field.draftOwner !== service.ownerId
        Layout.fillWidth: true
        spacing: Metrics.spaceXS

        GX.Label {
            id: destination
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: qsTr("草稿迁移到主机 %1 后，按 Enter 添加。").arg(service.hostId)
            color: transfer.field.Window.window === newEntry ? formPalette.text : GX.GxdePalette.text
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
        }
        FormButton {
            systemForm: transfer.field.Window.window === newEntry
            font.pixelSize: Metrics.bodySize
            implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
            implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
            leftPadding: Metrics.spaceL
            rightPadding: Metrics.spaceL
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            text: qsTr("将现有草稿用于当前主机")
            Accessible.description: destination.text
            onActiveFocusChanged: if (activeFocus) transfer.buttonFocused()
            onClicked: {
                transfer.field.draftOwner = service.ownerId
                transfer.field.forceActiveFocus(Qt.OtherFocusReason)
            }
        }
    }

    // The fixed GXTK7 kit provides ScrollBar, not ScrollView. Contents wrap to
    // the viewport; only an overflowing vertical axis needs a rail or a tab stop.
    component TodoViewport: Flickable {
        id: pane
        required property string paneName
        property string barName: paneName
        readonly property bool overflows: height > 0 && contentHeight > height
        // Wrapped content determines the dialog height. Keep its line width independent of overflow.
        readonly property real gutter: rail.implicitWidth
        readonly property real leadingGutter: rail.mirrored ? gutter : 0
        readonly property real availableWidth: Math.max(0, width - gutter)
        contentWidth: width
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        activeFocusOnTab: overflows
        Accessible.role: Accessible.Pane
        Accessible.name: paneName
        ScrollBar.vertical: GX.ScrollBar {
            id: rail
            policy: pane.overflows ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            interactive: true
            Accessible.name: pane.barName
        }
        function scrollTo(y) {
            contentY = Math.max(originY, Math.min(y, originY + contentHeight - height))
        }
        Keys.priority: Keys.AfterItem
        Keys.onPressed: event => {
            if (!overflows || event.modifiers !== Qt.NoModifier) return
            switch (event.key) {
            case Qt.Key_PageDown: scrollTo(contentY + height); break
            case Qt.Key_PageUp: scrollTo(contentY - height); break
            case Qt.Key_Home: scrollTo(originY); break
            case Qt.Key_End: scrollTo(originY + contentHeight); break
            default: return
            }
            event.accepted = true
        }
    }
    function showFilters() {
        filtersOpen = true
        search.forceActiveFocus(Qt.ShortcutFocusReason)
        search.selectAll()
    }
    function clearFilters() {
        search.clear()
        filter.currentIndex = 0
        if (filtersOpen) search.forceActiveFocus(Qt.TabFocusReason)
        else focusDefault(Qt.BacktabFocusReason)
    }
    function closeFilters() {
        filtersOpen = false
        clearFilters()
    }

    TodoWindowPlacement {
        id: placement
        onGeometrySettled: client => todoWindow.store.saveTodoGeometry({
            x: client.x, y: client.y, width: client.width, height: client.height
        })
    }
    Component.onCompleted: { placement.restore(todoWindow, store.todoGeometry); service.setActive(visible) }
    onVisibleChanged: if (service) service.setActive(visible)
    Component.onDestruction: if (service) service.setActive(false)
    function hideWindow() {
        placement.saveBeforeHide()
        hide()
    }
    onClosing: close => {
        if (windowLifetime?.keepCompactOnClose()) {
            close.accepted = false
            hideWindow()
        } else {
            placement.saveBeforeHide()
        }
    }
    Shortcut {
        sequence: "Escape"
        enabled: todoWindow.visible && !actionsMenu.visible && !rowMenu.visible && !editDialog.visible && !newEntry.visible && !removeDialog.visible
        onActivated: {
            if (todoWindow.filtersOpen) todoWindow.closeFilters()
            else if (todoWindow.quickEntryOpen) todoWindow.closeQuickEntry()
            else todoWindow.hideWindow()
        }
    }
    Shortcut { sequences: [StandardKey.New]; enabled: todoWindow.visible && !newEntry.visible && !editDialog.opened && !removeDialog.opened; onActivated: todoWindow.showQuickEntry() }
    Shortcut {
        sequences: [StandardKey.Find]
        enabled: todoWindow.active && !newEntry.visible && !editDialog.opened && !removeDialog.opened
        onActivated: todoWindow.showFilters()
    }

    ColumnLayout {
        id: panel
        anchors.fill: parent
        anchors.leftMargin: Metrics.spaceL
        anchors.rightMargin: Metrics.spaceL
        anchors.topMargin: 10
        anchors.bottomMargin: 10
        spacing: Metrics.spaceXS
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: Metrics.spaceXS
            Layout.rightMargin: Metrics.spaceXS
            Layout.maximumHeight: implicitHeight
            spacing: Metrics.spaceM
            GX.Label { text: qsTr("待办"); font.pixelSize: Metrics.bodySize - 1; font.weight: Font.DemiBold; Accessible.role: Accessible.Heading }
            GX.Label {
                visible: !!service.hostId
                text: service.ready ? qsTr("%1 项").arg(todoWindow.rows.length)
                                    : qsTr("上次读取：%1 项").arg(todoWindow.rows.length)
                Accessible.name: qsTr("共享所有者：%1").arg(service.hostId)
                Accessible.description: [text, todoWindow.serviceStatus, todoWindow.confirmedNotice].filter(Boolean).join(" ")
                font.pixelSize: Metrics.captionSize
                color: GX.GxdePalette.dialogMessage
            }
            MouseArea {
                objectName: "todoTitleDrag"
                id: titleDrag
                hoverEnabled: true
                Layout.fillWidth: true
                Layout.fillHeight: true
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                onPressed: mouse => { if (mouse.button === Qt.LeftButton) mouse.accepted = placement.startMove() }
                onClicked: mouse => {
                    if (mouse.button === Qt.RightButton) actionsMenu.popup(titleDrag, mouse.x, mouse.y)
                }
            }
            HeaderButton {
                id: actionsButton
                glyph: "more"
                text: qsTr("待办窗口操作")
                focusPolicy: Qt.StrongFocus
                toolTipEnabled: !actionsMenu.visible
                contentItem.opacity: hovered || activeFocus || titleDrag.containsMouse || actionsMenu.visible ? 1 : 0
                onClicked: actionsMenu.popup(actionsButton, mirrored ? 0 : width - actionsMenu.implicitWidth, height)
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
                GX.Menu {
                    id: actionsMenu
                    property string owner: ""
                    onAboutToShow: owner = todoWindow.service.ownerId
                    font.pixelSize: Metrics.bodySize
                    focus: true
                    GX.MenuItem {
                        text: todoWindow.filtersOpen ? qsTr("收起待办筛选") : qsTr("展开待办筛选")
                        onTriggered: Qt.callLater(todoWindow.filtersOpen ? todoWindow.closeFilters : todoWindow.showFilters)
                    }
                    GX.MenuItem {
                        objectName: "todoOnTop"
                        text: qsTr("待办窗口始终置顶")
                        checkable: true; checked: todoWindow.store.todoOnTop
                        onTriggered: todoWindow.store.todoOnTop = !todoWindow.store.todoOnTop
                    }
                    RemovalMenuItem {
                        objectName: "todoClearCompleted"
                        text: qsTr("清理已完成")
                        enabled: todoWindow.writable && actionsMenu.owner === todoWindow.service.ownerId
                                 && todoWindow.rows.length > todoWindow.pendingCount
                        onReviewRequested: key => todoWindow.openCompletedCleanup(actionsMenu.owner, key)
                    }
                    readonly property list<Action> serviceActions: [
                        Action {
                            text: qsTr("连接待办主机")
                            onTriggered: todoWindow.connectionRequested()
                        },
                        Action {
                            text: qsTr("刷新共享待办")
                            enabled: service.authenticated && !service.busy
                            onTriggered: service.refresh()
                        }
                    ]
                    Instantiator {
                        model: todoWindow.needsServiceAttention ? [] : actionsMenu.serviceActions
                        delegate: GX.MenuItem { required property var modelData; action: modelData }
                        onObjectAdded: (index, item) => actionsMenu.addItem(item)
                        onObjectRemoved: (index, item) => actionsMenu.removeItem(item)
                    }
                }
            }
            HeaderButton {
                id: newButton
                objectName: "todoWindowNew"
                glyph: "add"
                text: qsTr("新建待办")
                focusPolicy: Qt.StrongFocus
                onClicked: todoWindow.openNewEntry()
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
            }
            HeaderButton {
                objectName: "todoWindowHide"
                glyph: "close"
                text: qsTr("隐藏待办窗口")
                focusPolicy: Qt.StrongFocus
                onClicked: todoWindow.hideWindow()
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
            }
        }
        RowLayout {
            visible: todoWindow.quickEntryOpen
            Layout.fillWidth: true
            AddField {
                id: newTodo
                Layout.minimumWidth: 0
                objectName: "todoNewText"
                Layout.fillWidth: true
                placeholderText: qsTr("添加一件想做的事…")
                selectByMouse: true
                Accessible.name: qsTr("新的待办内容")
                onAccepted: todoWindow.submitText(newTodo, null, null)
            }
            GX.Button {
                id: quickAdd
                highlighted: true
                font.weight: Font.DemiBold
                font.pixelSize: Metrics.bodySize
                implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                objectName: "todoAdd"
                text: qsTr("添加")
                leftPadding: Metrics.spaceM
                rightPadding: Metrics.spaceM
                enabled: todoWindow.canAdd(newTodo)
                onClicked: todoWindow.submitText(newTodo, null, null)
            }
        }
        DraftTransfer { field: newTodo }
        RowLayout {
            visible: todoWindow.filtersOpen
            spacing: Metrics.spaceXS
            Layout.fillWidth: true
            GX.TextField {
                id: search
                font.pixelSize: Metrics.bodySize
                implicitHeight: Math.max(Metrics.controlHeight, contentHeight + topPadding + bottomPadding)
                leftPadding: Metrics.spaceL
                rightPadding: Metrics.spaceL
                topPadding: Metrics.spaceS
                bottomPadding: Metrics.spaceS
                hoverEnabled: true
                objectName: "todoSearch"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                placeholderText: qsTr("查找待办")
                Accessible.name: qsTr("筛选待办文本")
                selectByMouse: true
            }
            GX.ComboBox {
                id: filter
                objectName: "todoFilter"
                font.pixelSize: Metrics.bodySize
                implicitWidth: Math.max(160, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding,
                                         implicitIndicatorHeight + topPadding + bottomPadding)
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                model: [qsTr("全部"), qsTr("未完成"), qsTr("已完成")]
                Accessible.name: qsTr("按完成状态筛选")
            }
            ActionIconButton {
                objectName: "todoClearFilters"
                glyph: "close"
                visible: todoWindow.filtering
                text: qsTr("清除筛选")
                focusPolicy: Qt.StrongFocus
                onClicked: todoWindow.clearFilters()
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
            }
            ActionIconButton {
                glyph: "filter"
                text: qsTr("收起待办筛选")
                checkable: true; checked: todoWindow.filtersOpen
                focusPolicy: Qt.StrongFocus
                onClicked: todoWindow.closeFilters()
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
            }
        }
        ListView {
            id: todoList
            objectName: "todoList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            Layout.topMargin: Metrics.spaceM - panel.spacing
            // Filtering must not resize the window under the pointer.
            Layout.preferredHeight: Math.max(52, Math.min(6, todoWindow.rows.length) * todoWindow.rowHeight)
            // A changed host snapshot replaces the delegates. Capture the actual focused
            // control before assigning it; a row index or task text is not an identity.
            property var sourceRows: todoWindow.visibleTodos
            property string modelOwner: ""
            property var returnTarget: null
            function targetOf(control) {
                const row = control?.focusRow
                return row ? {owner: modelOwner, id: row.modelData.id, remove: control === row.removeControl} : null
            }
            function replaceRows() {
                if (!returnTarget) returnTarget = targetOf(todoWindow.activeFocusItem)
                modelOwner = todoWindow.service.ownerId
                model = sourceRows
                if (returnTarget) Qt.callLater(restoreRowFocus)
            }
            onSourceRowsChanged: replaceRows()
            function restoreRowFocus() {
                const target = returnTarget
                if (!target || rowMenu.visible || editDialog.visible || removeDialog.visible || service.busy) return
                returnTarget = null
                if (!todoWindow.visible || newEntry.visible) return
                const sameOwner = target.owner === service.ownerId
                let i = sameOwner ? sourceRows.findIndex(item => item.id === target.id) : -1
                if (i < 0 && sameOwner && todoWindow.filtersOpen && target.filter === filter.currentIndex
                        && target.query === search.text) {
                    if (!sourceRows.length) {
                        search.forceActiveFocus(Qt.TabFocusReason)
                        return
                    }
                    // Only navigate by slot: next remaining row, or previous if the last row left.
                    i = Math.min(target.slot, sourceRows.length - 1)
                }
                if (i >= 0) {
                    const focusId = sourceRows[i].id
                    currentIndex = i
                    positionViewAtIndex(i, ListView.Contain)
                    forceLayout()
                    const row = itemAtIndex(i)
                    if (row && row.modelData.id === focusId) {
                        if (target.remove && !row.removeControl.visible && row.checkControl.enabled)
                            row.checkControl.forceActiveFocus(Qt.TabFocusReason)
                        const control = target.remove ? row.removeControl : row.checkControl
                        if (control.enabled) {
                            control.forceActiveFocus(Qt.TabFocusReason)
                            return
                        }
                    }
                }
                if (target.fromRemoval) todoWindow.focusTodoInput()
                else todoWindow.focusDefault(Qt.TabFocusReason)
            }
            spacing: 0
            clip: true
            readonly property real railWidth: contentHeight > height ? ScrollBar.vertical.width : 0
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: GX.Frame {
                id: todoRow
                required property var modelData
                readonly property Item checkControl: doneCheck
                readonly property Item removeControl: removeRowButton
                Keys.onPressed: event => {
                    if ((event.key === Qt.Key_Menu && event.modifiers === Qt.NoModifier)
                            || (event.key === Qt.Key_F10 && event.modifiers === Qt.ShiftModifier)) {
                        event.accepted = true
                        if (!event.isAutoRepeat) rowMenu.openFor(todoRow, removeRowButton.activeFocus ? removeRowButton : doneCheck)
                    }
                }
                width: todoList.width - todoList.railWidth
                height: todoWindow.rowHeight
                font.pixelSize: Metrics.bodySize
                padding: 0
                leftPadding: Metrics.spaceXS
                rightPadding: Metrics.spaceM
                background: Rectangle {
                    anchors.fill: parent
                    anchors.leftMargin: Metrics.spaceXS
                    anchors.rightMargin: Metrics.spaceXS
                    anchors.topMargin: 2
                    anchors.bottomMargin: 2
                    radius: Metrics.radiusL
                    color: rowHover.hovered || doneCheck.visualFocus || removeRowButton.visualFocus
                           ? Qt.alpha(GX.GxdePalette.text, 0.095) : "transparent"
                }
                HoverHandler { id: rowHover; blocking: false }
                TapHandler {
                    acceptedButtons: Qt.RightButton
                    onTapped: rowMenu.openFor(todoRow, doneCheck)
                }
                Accessible.onPressAction: rowMenu.openFor(todoRow, doneCheck)
                Accessible.onToggleAction: doneCheck.requestToggle(todoRow.modelData)
                Accessible.role: Accessible.ListItem
                Accessible.name: (modelData.done ? qsTr("共享待办：%1，已完成") : qsTr("共享待办：%1，未完成")).arg(modelData.text)
                Accessible.description: qsTr("ID=%1; revision=%2").replace(
                    /%[12](?!\d)/g, token => token === "%1" ? modelData.id : String(modelData.revision))
                contentItem: RowLayout {
                    spacing: 5
                    GX.CheckBox {
                        id: doneCheck
                        readonly property Item focusRow: todoRow
                        objectName: "todoDone_" + todoRow.modelData.id
                        implicitWidth: Math.max(Metrics.controlHeight, implicitIndicatorWidth + leftPadding + rightPadding)
                        implicitHeight: Math.max(Metrics.controlHeight, implicitIndicatorHeight + topPadding + bottomPadding)
                        padding: Metrics.spaceXS
                        indicator: Rectangle {
                            implicitWidth: 18; implicitHeight: 18
                            anchors.centerIn: parent
                            radius: 5
                            color: doneCheck.checked ? "#4a90ff" : Qt.alpha(GX.GxdePalette.text, 0.05)
                            border.width: doneCheck.visualFocus ? Metrics.focusWidth : 1
                            border.color: doneCheck.visualFocus ? GX.GxdePalette.highlight
                                : doneCheck.checked ? color : Qt.alpha(GX.GxdePalette.text, 0.38)
                            opacity: doneCheck.enabled ? 1 : 0.6
                            AppGlyph { anchors.fill: parent; glyph: "check"; color: "white"; visible: doneCheck.checked }
                        }
                        topPadding: padding
                        hoverEnabled: true
                        focusPolicy: Qt.StrongFocus
                        Layout.minimumWidth: implicitWidth
                        checked: todoRow.modelData.done
                        enabled: todoWindow.writable
                        Accessible.name: (checked ? qsTr("标为未完成：%1") : qsTr("完成：%1")).arg(todoRow.modelData.text)
                        // A retired delegate must not borrow the next connection's owner.
                        property string rowOwner
                        Component.onCompleted: rowOwner = todoList.modelOwner
                        property var pressedRow: null
                        onPressed: pressedRow = todoRow.modelData
                        onCanceled: pressedRow = null
                        // Native Space clicks on release. Ignore repeat pairs, including on a new delegate.
                        Keys.onPressed: event => { if (event.key === Qt.Key_Space && event.isAutoRepeat) event.accepted = true }
                        Keys.onReleased: event => { if (event.key === Qt.Key_Space && event.isAutoRepeat) event.accepted = true }
                        nextCheckState: () => checkState  // Only the returned host snapshot changes the tick.
                        function requestToggle(row) {
                            if (!row || !enabled || !visible || !todoWindow.visible || !rowOwner
                                    || rowOwner !== service.ownerId || row.id !== todoRow.modelData?.id) return
                            // The row may have disappeared or changed since press. Never retarget or rebase.
                            const slot = todoList.sourceRows.findIndex(item => item.id === row.id && item.revision === row.revision)
                            if (slot < 0) return
                            if (activeFocus) {
                                const target = todoList.targetOf(doneCheck)
                                if (filter.currentIndex !== 0) {
                                    target.filter = filter.currentIndex
                                    target.query = search.text
                                    target.slot = slot
                                }
                                todoList.returnTarget = target
                            }
                            service.updateTodo(rowOwner, row.id, row.revision, {done: !row.done})
                        }
                        Accessible.onToggleAction: requestToggle(todoRow.modelData)
                        onClicked: {
                            const row = pressedRow
                            pressedRow = null
                            requestToggle(row)
                        }
                    }
                    GX.Label {
                        id: todoText
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.preferredWidth: 0
                        text: todoRow.modelData.text
                        textFormat: Text.PlainText
                        wrapMode: Text.NoWrap
                        maximumLineCount: 1
                        elide: Text.ElideRight
                        clip: true
                        font.pixelSize: Metrics.bodySize - 1
                        font.strikeout: todoRow.modelData.done
                        color: todoRow.modelData.done ? GX.GxdePalette.dialogMessage : GX.GxdePalette.text
                    }
                    Item {
                        Layout.preferredWidth: 26
                        Layout.preferredHeight: 26
                        ActionIconButton {
                            id: removeRowButton
                            readonly property Item focusRow: todoRow
                            property var pressedRef: null
                            anchors.fill: parent
                            leftPadding: 3; rightPadding: 3; topPadding: 3; bottomPadding: 3
                            visible: rowHover.hovered || doneCheck.activeFocus || activeFocus
                            enabled: todoWindow.writable
                            glyph: "close"
                            text: qsTr("删除待办：%1").arg(todoRow.modelData.text)
                            function askRemove(ref, openingKey = 0) {
                                if (!ref || !todoWindow.canWrite(ref) || ref.owner !== doneCheck.rowOwner
                                        || ref.id !== todoRow.modelData.id || ref.revision !== todoRow.modelData.revision) return
                                todoList.returnTarget = todoList.targetOf(removeRowButton)
                                removeDialog.openFor(ref, openingKey)
                            }
                            onPressed: pressedRef = todoWindow.captureRow(todoRow.modelData)
                            onCanceled: pressedRef = null
                            onClicked: { const ref = pressedRef; pressedRef = null; askRemove(ref) }
                            Accessible.onPressAction: askRemove(todoWindow.captureRow(todoRow.modelData))
                            Keys.onPressed: event => {
                                if (removeDialog.acceptOpeningPress(event))
                                    askRemove(todoWindow.captureRow(todoRow.modelData), event.key)
                            }
                        }
                    }
                }
            }
            // Keep the grab on the viewport: a host poll can replace every delegate mid-drag.
            MouseArea {
                id: rowDrag
                parent: todoList
                anchors.fill: parent
                anchors.rightMargin: todoList.railWidth
                z: 1
                enabled: todoWindow.writable
                acceptedButtons: Qt.LeftButton
                preventStealing: true
                containmentMask: QtObject {
                    function contains(p: point): bool {
                        if (p.x < 0 || p.y < 0 || p.x >= rowDrag.width || p.y >= rowDrag.height) return false
                        if (rowDrag.gesture) return true
                        const row = todoList.itemAt(p.x + todoList.contentX, p.y + todoList.contentY)
                        if (!row) return false
                        for (const control of [row.checkControl, row.removeControl]) {
                            const local = control.mapFromItem(rowDrag, p.x, p.y)
                            if (control.visible && local.x >= 0 && local.x < control.width
                                    && local.y >= 0 && local.y < control.height) return false
                        }
                        return true
                    }
                }
                property var gesture: null
                property bool moving: false
                property real startX: 0
                property real startY: 0
                readonly property int slot: !moving || !gesture?.order || !containsMouse ? -1 : Math.max(0, Math.min(todoList.count,
                    Math.floor((mouseY + todoList.contentY - todoList.originY) / todoWindow.rowHeight + 0.5)))
                cursorShape: moving && gesture?.order ? Qt.ClosedHandCursor : Qt.PointingHandCursor
                onPressed: mouse => {
                    const row = todoList.itemAt(mouse.x + todoList.contentX, mouse.y + todoList.contentY)
                    if (!row || !row.checkControl.enabled) { mouse.accepted = false; return }
                    const canDrag = !todoWindow.filtering && todoList.count > 1 && mouse.source === Qt.MouseEventNotSynthesized
                    gesture = {owner: row.checkControl.rowOwner, item: row.modelData, order: canDrag ? service.orderRevision : ""}
                    startX = mouse.x
                    startY = mouse.y
                }
                onPositionChanged: mouse => {
                    if (gesture && Math.abs(mouse.x - startX) + Math.abs(mouse.y - startY) >= Qt.styleHints.startDragDistance)
                        moving = true
                }
                onCanceled: { gesture = null; moving = false }
                onReleased: mouse => {
                    const ref = gesture
                    const dragged = moving
                    const pos = slot
                    gesture = null
                    moving = false
                    if (!ref || ref.owner !== service.ownerId || mouse.x < 0 || mouse.x >= width
                            || mouse.y < 0 || mouse.y >= height) return
                    if (dragged) {
                        if (pos >= 0) service.moveTodo(ref.owner, ref.item.id, pos < todoList.count ? todoWindow.rows[pos].id : "", ref.order)
                        return
                    }
                    const row = todoList.itemAt(mouse.x + todoList.contentX, mouse.y + todoList.contentY)
                    if (row && row.checkControl.enabled && row.modelData.id === ref.item.id) {
                        row.checkControl.forceActiveFocus(Qt.MouseFocusReason)
                        row.checkControl.requestToggle(ref.item)
                    }
                }
                Rectangle {
                    visible: rowDrag.slot >= 0
                    height: 2
                    width: parent.width
                    y: Math.max(0, Math.min(parent.height - height,
                        todoList.originY + rowDrag.slot * todoWindow.rowHeight - todoList.contentY))
                    color: GX.GxdePalette.accent
                }
                Timer {
                    interval: 75
                    repeat: true
                    running: rowDrag.moving && !!rowDrag.gesture?.order && rowDrag.containsMouse && todoList.contentHeight > todoList.height
                        && (rowDrag.mouseY < todoWindow.rowHeight / 2 || rowDrag.mouseY > rowDrag.height - todoWindow.rowHeight / 2)
                    onTriggered: {
                        const step = rowDrag.mouseY < rowDrag.height / 2 ? -1 : 1
                        todoList.contentY = Math.max(todoList.originY, Math.min(todoList.originY + todoList.contentHeight - todoList.height,
                            todoList.contentY + step * todoWindow.rowHeight / 2))
                    }
                }
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: Math.max(0, parent.width - 12)
                visible: service.ready && todoWindow.filtering && todoList.count === 0
                spacing: Metrics.spaceXS
                GX.Label {
                    Layout.alignment: Qt.AlignHCenter
                    font.pixelSize: Metrics.bodySize
                    text: search.text.length ? qsTr("本次搜索无结果") : qsTr("没有符合条件的待办")
                    font.bold: true
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("清除筛选可查看全部待办。")
                    visible: todoList.height >= 42
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    color: GX.GxdePalette.dialogMessage
                    font.pixelSize: Metrics.smallSize
                }
            }
        }
        RowLayout {
            visible: todoWindow.needsServiceAttention || service.busy
            Layout.fillWidth: true
            GX.BusyIndicator {
                visible: todoWindow.loadingList
                running: visible
                implicitWidth: Metrics.bodySize
                implicitHeight: Metrics.bodySize
                Accessible.ignored: true
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: todoWindow.loadingList ? todoWindow.serviceStatus
                    : service.busy ? qsTr("正在保存…") : qsTr("待办需要核对")
                elide: Text.ElideRight
                Accessible.name: service.hostId || todoWindow.loadingList ? text : qsTr("等待待办主机")
                Accessible.description: text
                color: GX.GxdePalette.dialogMessage
                font.pixelSize: Metrics.captionSize
            }
            GX.Button {
                font.pixelSize: Metrics.bodySize
                implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                visible: todoWindow.needsServiceAttention
                leftPadding: Metrics.spaceM
                rightPadding: Metrics.spaceM
                text: qsTr("连接"); Accessible.name: qsTr("连接待办主机")
                onClicked: todoWindow.connectionRequested()
            }
            GX.Button {
                font.pixelSize: Metrics.bodySize
                implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                visible: todoWindow.needsServiceAttention
                leftPadding: Metrics.spaceM
                rightPadding: Metrics.spaceM
                text: qsTr("刷新"); Accessible.name: qsTr("刷新共享待办")
                enabled: service.authenticated && !service.busy && !service.awaitingSnapshot
                onClicked: service.refresh()
            }
        }
        GX.Label {
            font.pixelSize: Metrics.bodySize
            visible: todoWindow.reviewingAdd
            Layout.fillWidth: true
            text: qsTr("上次新增内容：%1").arg(todoWindow.service.unconfirmedAdd || "")
            textFormat: Text.PlainText
            maximumLineCount: 2
            elide: Text.ElideRight
            wrapMode: Text.Wrap
            Accessible.name: text
        }
        RowLayout {
            visible: todoWindow.reviewingAdd
            Layout.fillWidth: true
            GX.Button {
                font.pixelSize: Metrics.bodySize
                implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                leftPadding: Metrics.spaceL
                rightPadding: Metrics.spaceL
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                text: service.ready && !service.canReeditAdd ? qsTr("放弃核对") : qsTr("结束核对")
                enabled: service.ready
                onClicked: service.finishAddReview()
            }
            GX.Button {
                font.pixelSize: Metrics.bodySize
                implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                leftPadding: Metrics.spaceL
                rightPadding: Metrics.spaceL
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                text: qsTr("重新编辑上次新增")
                enabled: !!service.canReeditAdd && !newTodo.text.length
                onClicked: {
                    const previous = service.unconfirmedAdd
                    service.finishAddReview()
                    newTodo.text = previous
                    todoWindow.showQuickEntry()
                }
            }
        }
        GX.Label {
            visible: todoWindow.needsServiceAttention && !todoWindow.loadingList
            Layout.fillWidth: true
            text: todoWindow.serviceStatus
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: Metrics.captionSize
            Accessible.role: Accessible.AlertMessage
        }
    }

    GX.Menu {
        id: rowMenu
        property var captured: null
        readonly property bool currentRow: !!captured && captured.owner === service.ownerId
            && todoWindow.visibleTodos.some(row => row.id === captured.id && row.revision === captured.revision)
        onCurrentRowChanged: {
            if (!currentRow && visible) {
                captured = null
                close()
            }
        }
        font.pixelSize: Metrics.bodySize
        focus: true
        function openFor(row, control) {
            captured = todoWindow.captureRow(row.modelData)
            if (!currentRow) return
            todoList.returnTarget = todoList.targetOf(control)
            const pos = control.mapToItem(todoList, 0, control.height)
            popup(todoList, pos.x, pos.y)
        }
        onClosed: Qt.callLater(todoList.restoreRowFocus)
        GX.MenuItem {
            text: qsTr("编辑")
            enabled: rowMenu.currentRow
            onTriggered: if (rowMenu.currentRow) todoWindow.editItem(rowMenu.captured)
        }
        GX.MenuItem {
            text: qsTr("上移"); enabled: rowMenu.currentRow && todoWindow.writable && rowMenu.captured.previous !== null
            onTriggered: if (rowMenu.currentRow) service.moveTodo(rowMenu.captured.owner, rowMenu.captured.id, rowMenu.captured.previous, rowMenu.captured.order)
        }
        GX.MenuItem {
            text: qsTr("下移"); enabled: rowMenu.currentRow && todoWindow.writable && rowMenu.captured.canMoveDown
            onTriggered: if (rowMenu.currentRow) service.moveTodo(rowMenu.captured.owner, rowMenu.captured.id, rowMenu.captured.afterNext, rowMenu.captured.order)
        }
        GX.MenuSeparator {}
        RemovalMenuItem {
            text: qsTr("删除"); enabled: rowMenu.currentRow && todoWindow.writable
            onReviewRequested: key => { if (rowMenu.currentRow) removeDialog.openFor(rowMenu.captured, key) }
        }
    }

    GX.ApplicationWindow {
        id: newEntry
        objectName: "todoNewEntryWindow"
        property Item opener: null
        readonly property int inset: 11
        title: qsTr("新建待办")
        color: formPalette.base
        transientParent: todoWindow
        modality: Qt.WindowModal
        flags: Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        visible: false
        minimumWidth: Math.min(320, todoWindow.Screen.desktopAvailableWidth || 320)
        maximumWidth: minimumWidth
        width: minimumWidth
        height: Math.min(entryFields.implicitHeight + entryButtons.implicitHeight + Metrics.spaceS + 2 * inset,
                         todoWindow.Screen.desktopAvailableHeight || 480)
        onClosing: event => { if (todoWindow.pending?.dialog === newEntry) event.accepted = false }
        onVisibleChanged: {
            if (visible) { placement.watchEditor(newEntry); return }
            if (!opener) return
            placement.watchEditor(null)
            const target = opener
            opener = null
            Qt.callLater(() => {
                if (!newEntry.visible && todoWindow.visible && target && target.visible && target.enabled)
                    target.forceActiveFocus(Qt.BacktabFocusReason)
            })
        }
        Shortcut { sequence: "Escape"; enabled: newEntry.active && !todoWindow.pending; onActivated: newEntry.close() }
        component EntryButton: FormButton {
            font.pixelSize: Metrics.bodySize - 1
            topPadding: 3
            bottomPadding: 3
            implicitHeight: Math.max(27, implicitContentHeight + topPadding + bottomPadding)
            Layout.preferredWidth: Math.max(80, implicitWidth)
            focusPolicy: Qt.StrongFocus
            hoverEnabled: true
            Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
            Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
        }
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: newEntry.inset
            spacing: Metrics.spaceS
            TodoViewport {
                id: entryContent
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 0
                paneName: newEntry.title
                contentHeight: entryFields.implicitHeight
                function revealFocusedLine() {
                    if (entryText.activeFocus)
                        scrollTo(originY + Math.round((entryText.height - height) / 2))
                }
                onHeightChanged: Qt.callLater(revealFocusedLine)
                ColumnLayout {
                    id: entryFields
                    x: entryContent.overflows ? entryContent.leadingGutter : 0
                    width: entryContent.overflows ? entryContent.availableWidth : entryContent.width
                    spacing: Metrics.spaceXS
                    AddField {
                        id: entryText
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        font.pixelSize: Metrics.bodySize - 1
                        leftPadding: Metrics.spaceS
                        rightPadding: Metrics.spaceS
                        topPadding: 3
                        bottomPadding: 3
                        implicitHeight: Math.max(27, contentHeight + topPadding + bottomPadding)
                        color: formPalette.text
                        selectedTextColor: formPalette.highlightedText
                        selectionColor: formPalette.highlight
                        placeholderTextColor: formPalette.placeholderText
                        background: Rectangle {
                            radius: Metrics.radiusS
                            color: formPalette.base
                            border.width: 1
                            border.color: entryText.activeFocus ? GX.GxdePalette.accent : formPalette.mid
                        }
                        placeholderText: qsTr("要做的事…")
                        Accessible.name: qsTr("新待办内容")
                        readonly property real textViewportWidth: width - leftPadding - rightPadding
                        onTextViewportWidthChanged: Qt.callLater(revealSelectedRange)
                        function revealSelectedRange() {
                            if (!activeFocus || selectionStart === selectionEnd) return
                            ensureVisible(cursorPosition === selectionStart ? selectionEnd : selectionStart)
                            ensureVisible(cursorPosition)
                        }
                        onAccepted: todoWindow.submitText(entryText, newEntry, null)
                        onActiveFocusChanged: if (activeFocus) Qt.callLater(entryContent.revealFocusedLine)
                    }
                    GX.Label {
                        visible: todoWindow.needsServiceAttention || service.busy
                        text: todoWindow.serviceStatus
                        color: formPalette.text
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        textFormat: Text.PlainText
                    }
                    DraftTransfer {
                        id: entryTransfer
                        field: entryText
                        onButtonFocused: entryContent.scrollTo(entryContent.originY + entryContent.contentHeight - entryContent.height)
                    }
                }
            }
            RowLayout {
                id: entryButtons
                Layout.alignment: Qt.AlignRight
                spacing: Metrics.spaceS
                EntryButton {
                    text: qsTr("确定")
                    enabled: todoWindow.canAdd(entryText)
                    onClicked: todoWindow.submitText(entryText, newEntry, null)
                }
                EntryButton {
                    text: qsTr("取消")
                    enabled: !todoWindow.pending
                    onClicked: newEntry.close()
                }
            }
        }
    }

    GX.Dialog {
        id: editDialog
        title: qsTr("编辑待办")
        font.pixelSize: Metrics.bodySize
        focus: true
        movable: false
        blurBehind: false
        margins: Metrics.spaceXL
        property string refusal: ""
        readonly property bool sameOwner: !!todoWindow.editRef && todoWindow.editRef.owner === service.ownerId
        readonly property bool reviewing: !!todoWindow.editRef && (!!refusal || !sameOwner)
        // Resolve only the captured ID on its original connection. A read never changes editRef.
        readonly property var currentRow: reviewing && sameOwner && service.ready
            ? todoWindow.rows.find(row => row.id === todoWindow.editRef.id) || null : null
        readonly property bool canSave: opened && !reviewing && todoWindow.canWrite(todoWindow.editRef)
            && editText.text.trim().length > 0
        // The compact list may be shorter than the review controls. Do not resize the Todo window.
        popupType: Popup.Window
        // Qt initializes a native popup from its implicit size, even when the GX
        // background prefers 380 pixels. Use this Todo's screen for both sizes.
        implicitWidth: Math.min(440, (todoWindow.Screen.desktopAvailableWidth || 456) - 16)
        implicitHeight: Math.min(reviewing ? 420 : 212, (todoWindow.Screen.desktopAvailableHeight || 460) - 16)
        width: implicitWidth
        height: implicitHeight
        modal: true
        onOpened: {
            placement.watchEditor(editText.Window.window)
            editText.forceActiveFocus()
        }
        onClosed: {
            placement.watchEditor(null)
            todoWindow.editRef = null
            refusal = ""
            editText.clear()
            Qt.callLater(todoList.restoreRowFocus)
        }
        closePolicy: todoWindow.pending ? Popup.NoAutoClose : Popup.CloseOnEscape
        contentItem: ColumnLayout {
            TodoViewport {
                paneName: editDialog.title
                barName: qsTr("冲突对照滚动条")
                id: reviewScroll
                visible: editDialog.reviewing
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(120, comparison.implicitHeight)
                contentHeight: comparison.implicitHeight
                ColumnLayout {
                    id: comparison
                    x: reviewScroll.leadingGutter
                    width: reviewScroll.availableWidth
                    GX.Label {
                        Layout.fillWidth: true
                        text: todoWindow.editRef ? qsTr("原事项 ID：%1 · 原版本 %2").arg(todoWindow.editRef.id).arg(todoWindow.editRef.revision) : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                    }
                    GX.Label {
                        Layout.fillWidth: true
                        text: !editDialog.sameOwner ? qsTr("已切换主机。请取消编辑，再到原主机选择待办。")
                            : !service.ready ? qsTr("还没有读到最新内容。请连接原主机后刷新。")
                            : !editDialog.currentRow ? qsTr("原事项已移除。请复制要保留的草稿，然后取消编辑。")
                            : qsTr("服务端当前内容：%1").arg(editDialog.currentRow.text)
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        Accessible.name: text
                    }
                    GX.Label {
                        visible: !!editDialog.currentRow
                        text: editDialog.currentRow ? qsTr("当前版本：%1").arg(editDialog.currentRow.revision) : ""
                    }
                }
            }
            RowLayout {
                visible: editDialog.reviewing
                GX.Button {
                    implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                    implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                    leftPadding: Metrics.spaceL
                    rightPadding: Metrics.spaceL
                    hoverEnabled: true
                    focusPolicy: Qt.StrongFocus
                    text: qsTr("刷新编辑状态")
                    enabled: service.authenticated && !service.busy && !todoWindow.pending
                    onClicked: service.refresh()
                }
                GX.Button {
                    implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
                    implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                    leftPadding: Metrics.spaceL
                    rightPadding: Metrics.spaceL
                    hoverEnabled: true
                    focusPolicy: Qt.StrongFocus
                    text: qsTr("按此版本编辑")
                    enabled: !!editDialog.currentRow && todoWindow.writable && editDialog.refusal !== "todo/wrong-owner"
                    property var pressedRef: null
                    onPressed: pressedRef = editDialog.currentRow ? todoWindow.captureRow(editDialog.currentRow) : null
                    onClicked: {
                        const ref = pressedRef
                        pressedRef = null
                        if (!ref || !editDialog.currentRow || !todoWindow.canWrite(ref)
                                || ref.id !== todoWindow.editRef.id || ref.revision !== editDialog.currentRow.revision) return
                        todoWindow.editRef = ref
                        editDialog.refusal = ""
                        editText.forceActiveFocus()
                    }
                }
            }
            GX.Label { visible: editDialog.reviewing; text: qsTr("本地草稿") }
            TodoViewport {
                id: editViewport
                paneName: qsTr("本地草稿")
                barName: qsTr("编辑草稿滚动条")
                // A resize doesn't move the caret, so the normal typing-time scroll
                // may leave it above or below the resized viewport. Scroll only the view.
                function revealCursor() {
                    if (!editDialog.opened || !editText.activeFocus) return
                    const caret = editText.cursorRectangle
                    const y = editText.mapToItem(contentItem, 0, caret.y).y
                    const top = y - editText.topPadding
                    const bottom = y + caret.height + editText.bottomPadding
                    scrollTo(Math.min(top, Math.max(contentY, bottom - height)))
                }
                onAvailableWidthChanged: Qt.callLater(revealCursor)
                onHeightChanged: Qt.callLater(revealCursor)
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 0
                Layout.preferredHeight: 150
                TextArea.flickable: GX.TextArea {
                    id: editText
                    background: Rectangle {
                        radius: Metrics.radiusS
                        color: GX.GxdePalette.dark ? GX.GxdePalette.editBackground : GX.GxdePalette.settingsTile
                        border.width: editText.activeFocus ? Metrics.focusWidth : 0
                        border.color: GX.GxdePalette.highlight
                    }
                    objectName: "todoEditText"
                    wrapMode: TextEdit.Wrap
                    selectByMouse: true
                    leftPadding: Metrics.spaceL + editViewport.leadingGutter
                    rightPadding: Metrics.spaceL + editViewport.gutter - editViewport.leadingGutter
                    hoverEnabled: true
                    persistentSelection: true
                    readonly property bool submitting: todoWindow.pending?.field === this
                    onSubmittingChanged: {
                        // Changing editability can reset the native cursor. Keep its anchor
                        // and direction on both edges, including a rejected write.
                        const caret = cursorPosition
                        const anchor = caret === selectionStart ? selectionEnd : selectionStart
                        readOnly = submitting
                        select(anchor, caret)
                    }
                    Accessible.name: qsTr("编辑待办内容")
                    Shortcut { sequence: "Ctrl+Return"; enabled: editDialog.opened; onActivated: todoWindow.submitText(editText, editDialog, todoWindow.editRef) }
                }
            }
            GX.Label {
                Layout.fillWidth: true
                text: editDialog.reviewing ? (editDialog.refusal === "todo/outcome-unknown"
                    ? qsTr("未收到保存确认。草稿已保留，请先刷新核对。")
                    : !editDialog.currentRow || editDialog.refusal === "todo/wrong-owner"
                      ? qsTr("本次修改未保存。草稿仍在下方。")
                      : qsTr("待办已在别处修改，你的草稿未保存。核对后选择“按此版本编辑”，再点“保存”。"))
                    : service.busy ? qsTr("正在保存，请等待主机确认。")
                    : service.ready ? qsTr("编辑完成后，点“保存”或按 Ctrl+Enter。") : todoWindow.serviceStatus
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
            }
        }
        footer: GX.DialogButtonBox {
            id: editButtons
            contentItem.implicitHeight: Math.max(editSaveButton.implicitHeight, editCancelButton.implicitHeight)
            GX.Button {
                id: editSaveButton
                highlighted: true
                font.weight: Font.DemiBold
                width: editButtons.availableWidth / editButtons.count
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                leftPadding: Metrics.spaceL
                rightPadding: Metrics.spaceL
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                text: qsTr("保存")
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                enabled: editDialog.canSave
                onClicked: todoWindow.submitText(editText, editDialog, todoWindow.editRef)
            }
            GX.Button {
                id: editCancelButton
                width: editButtons.availableWidth / editButtons.count
                implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
                leftPadding: Metrics.spaceL
                rightPadding: Metrics.spaceL
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                text: qsTr("取消")
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                enabled: !todoWindow.pending
                onClicked: editDialog.close()
            }
        }
    }
    GX.Dialog {
        id: removeDialog
        readonly property bool bulk: !!todoWindow.removeRef?.completedRows
        property bool needsReview: false
        readonly property bool canConfirm: !needsReview && todoWindow.canWrite(todoWindow.removeRef)
        function isActivationKey(key) {
            return key === Qt.Key_Space || key === Qt.Key_Return || key === Qt.Key_Enter
        }
        function acceptOpeningPress(event) {
            if (!isActivationKey(event.key) || (event.modifiers & ~Qt.KeypadModifier)) return false
            event.accepted = true
            return !event.isAutoRepeat
        }
        function openFor(ref, key) {
            todoWindow.removeRef = ref
            placement.guardOpeningKey(key)
            open()
        }
        font: Qt.application.font
        focus: true
        movable: false
        blurBehind: false
        margins: Metrics.spaceXL
        topMargin: Math.min(margins, (todoWindow.height - height) / 2)
        bottomMargin: topMargin
        title: bulk ? qsTr("清理 %1 项已完成待办？").arg(todoWindow.removeRef.completedRows.length) : qsTr("删除待办")
        anchors.centerIn: parent
        width: Math.min(360, todoWindow.width - leftMargin - rightMargin)
        height: Math.min(implicitHeight, todoWindow.height - 4)
        modal: true
        closePolicy: todoWindow.pending ? Popup.NoAutoClose : Popup.CloseOnEscape
        onOpened: {
            if (!bulk && todoList.returnTarget) todoList.returnTarget.fromRemoval = true
            removeContent.scrollTo(removeContent.originY)
            removeCancelButton.forceActiveFocus(Qt.PopupFocusReason)
        }
        onClosed: {
            placement.guardOpeningKey(0)
            if (bulk) {
                if (todoWindow.visible) todoWindow.focusTodoInput()
            } else Qt.callLater(todoList.restoreRowFocus)
            todoWindow.removeRef = null
            needsReview = false
        }
        contentItem: TodoViewport {
            paneName: removeDialog.title
            id: removeContent
            implicitHeight: removeDetails.implicitHeight
            contentHeight: removeDetails.implicitHeight
            ColumnLayout {
                id: removeDetails
                x: removeContent.leadingGutter
                width: removeContent.availableWidth
                spacing: Metrics.spaceM
                GX.Label {
                    font.weight: Font.DemiBold
                    text: removeDialog.bulk ? qsTr("将从共享列表删除以下事项，不受当前筛选限制。") : (todoWindow.removeRef?.text || "")
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                }
                GX.Label {
                    visible: !removeDialog.bulk
                    color: GX.GxdePalette.dialogMessage
                    font.pixelSize: Metrics.smallSize
                    text: todoWindow.removeRef?.id ? qsTr("ID：%1").arg(todoWindow.removeRef.id) : ""
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                }
                Repeater {
                    model: todoWindow.removeRef?.completedRows || []
                    delegate: ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 0
                        GX.Label { text: modelData.text; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                        GX.Label {
                            text: qsTr("ID：%1").arg(modelData.id)
                            Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                        }
                    }
                }
                GX.Label {
                    visible: removeDialog.bulk && (removeDialog.needsReview || todoWindow.removeRef.owner !== service.ownerId)
                    text: qsTr("请取消并重新核对要清理的事项。")
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                }
                GX.Label { text: todoWindow.serviceStatus; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap }
            }
        }
        component DecisionButton: GX.Button {
            width: removeButtons.availableWidth / removeButtons.count
            implicitHeight: Math.max(Metrics.controlHeight, implicitContentHeight + topPadding + bottomPadding)
            leftPadding: Metrics.spaceL
            rightPadding: Metrics.spaceL
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            DialogButtonBox.buttonRole: DialogButtonBox.ActionRole

            // A release or repeat from the opener is not a fresh choice on this button.
            property int activationKey: 0
            down: pressed || activationKey !== 0
            onActiveFocusChanged: if (!activeFocus) activationKey = 0
            Keys.onPressed: event => {
                if (!removeDialog.isActivationKey(event.key)) return
                event.accepted = true
                if (!event.isAutoRepeat && activeFocus && !(event.modifiers & ~Qt.KeypadModifier))
                    activationKey = event.key
            }
            Keys.onReleased: event => {
                if (!removeDialog.isActivationKey(event.key)) return
                event.accepted = true
                if (event.isAutoRepeat || activationKey !== event.key) return
                activationKey = 0
                if (activeFocus && !(event.modifiers & ~Qt.KeypadModifier)) clicked()
            }
        }
        footer: GX.DialogButtonBox {
            id: removeButtons
            contentItem.implicitHeight: Math.max(removeButton.implicitHeight, removeCancelButton.implicitHeight)
            DecisionButton {
                id: removeButton
                text: removeDialog.bulk ? qsTr("确认清理") : qsTr("删除")
                enabled: removeDialog.canConfirm
                onClicked: todoWindow.confirmRemove()
            }
            DecisionButton {
                id: removeCancelButton
                text: qsTr("取消")
                enabled: !todoWindow.pending
                onClicked: removeDialog.close()
            }
        }
    }
}
