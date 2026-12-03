import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import Gxde.Native 1.0

ApplicationWindow {
    id: todoWindow
    required property var store
    required property var service
    signal connectionRequested()
    property QtObject windowLifetime
    property var pending: null
    property var editRef: null
    property var removeRef: null
    readonly property bool writable: service.ready && !service.busy && !pending
    readonly property var rows: service.todos
    readonly property int pendingCount: rows.filter(item => !item.done).length
    readonly property string serviceStatus: !service.authenticated ? qsTr("DSH 未连接；待办只保留输入。")
        : service.error || (!service.ready ? qsTr("尚未取得共享待办，不能写入。")
        : service.busy ? qsTr("正在等待主机确认…") : qsTr("共享待办 · 由主机保存"))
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
    title: "待办 · GXDE AIOS"
    width: 390
    height: 520
    minimumWidth: 320
    minimumHeight: 320
    visible: false
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowCloseButtonHint
        | Qt.WindowMinMaxButtonsHint | (store.todoOnTop ? Qt.WindowStaysOnTopHint : 0)

    function openWindow() {
        if (visibility === Window.Minimized) showNormal()
        else show()
        raise()
        requestActivate()
        if (!newEntry.opened && !editDialog.opened) newTodo.forceActiveFocus()
    }
    function openNewEntry() {
        newEntry.open()
        entryText.forceActiveFocus()
    }
    function appendDraft(text) {
        if (!text) return
        newTodo.text = newTodo.text ? newTodo.text + "\n" + text : text
        newTodo.forceActiveFocus()
    }
    function canAdd(field) {
        return writable && field.text.trim().length > 0 && (!field.draftOwner || field.draftOwner === service.ownerId)
    }
    function submitText(field, dialog, ref) {
        if (ref ? !canWrite(ref) || !field.text.trim() : !canAdd(field)) return
        const owner = service.ownerId
        pending = {field, dialog, owner, text: field.text}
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
    function editItem(ref) {
        if (!ref) return
        editRef = ref
        editText.text = ref.text
        editDialog.open()
    }
    function confirmRemove() {
        if (!canWrite(removeRef)) return
        pending = {owner: removeRef.owner, dialog: removeDialog}
        if (!service.removeTodo(removeRef.owner, removeRef.id, removeRef.revision)) pending = null
    }
    Connections {
        target: todoWindow.service
        function onMutationFinished(ok, code) {
            const submission = todoWindow.pending
            todoWindow.pending = null
            if (!ok || !submission || submission.owner !== todoWindow.service.ownerId) return
            if (submission.field) {
                if (submission.field.text !== submission.text) return
                submission.field.clear()
            }
            if (submission.dialog) submission.dialog.close()
        }
    }
    component AddField: TextField {
        property string draftOwner: ""
        readOnly: todoWindow.pending?.field === this
        onTextChanged: {
            if (!text.length) draftOwner = ""
            else if (!draftOwner && todoWindow.service.ready) draftOwner = todoWindow.service.ownerId
        }
    }
    function clearFilters() {
        search.clear()
        filter.currentIndex = 0
        const next = rows.length ? search : newTodo
        next.forceActiveFocus(Qt.TabFocusReason)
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
    Shortcut { sequence: "Escape"; enabled: todoWindow.visible && !editDialog.opened && !newEntry.opened && !removeDialog.opened; onActivated: todoWindow.hideWindow() }
    Shortcut { sequences: [StandardKey.New]; enabled: todoWindow.visible; onActivated: newTodo.forceActiveFocus() }
    Shortcut {
        sequences: [StandardKey.Find]
        enabled: todoWindow.active && !newEntry.opened && !editDialog.opened
        onActivated: { search.forceActiveFocus(Qt.ShortcutFocusReason); search.selectAll() }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Label { text: "今天，做一点"; font.pixelSize: 22; font.bold: true }
                Label {
                    visible: todoWindow.visibleTodos.length > 0
                    text: todoWindow.pendingCount ? "还有 " + todoWindow.pendingCount + " 项待办" : "所有待办已完成，歇一会儿吧"
                    color: todoWindow.palette.placeholderText
                    font.pixelSize: 12
                }
            }
            CheckBox {
                objectName: "todoOnTop"
                text: "置顶"
                checked: todoWindow.store.todoOnTop
                Accessible.name: "待办窗口始终置顶"
                onClicked: todoWindow.store.todoOnTop = !todoWindow.store.todoOnTop
            }
        }
        RowLayout {
            Layout.fillWidth: true
            AddField {
                id: newTodo
                objectName: "todoNewText"
                Layout.fillWidth: true
                placeholderText: "添加一件想做的事…"
                selectByMouse: true
                Accessible.name: "新的待办内容"
                onAccepted: todoWindow.submitText(newTodo, null, null)
            }
            Button {
                objectName: "todoAdd"
                text: "添加"
                highlighted: true
                enabled: todoWindow.canAdd(newTodo)
                onClicked: todoWindow.submitText(newTodo, null, null)
            }
        }
        Button {
            visible: !!newTodo.draftOwner && service.ready && newTodo.draftOwner !== service.ownerId
            text: qsTr("将现有草稿用于当前主机")
            onClicked: newTodo.draftOwner = service.ownerId
        }
        RowLayout {
            Layout.fillWidth: true
            TextField {
                id: search
                objectName: "todoSearch"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                placeholderText: "查找待办"
                Accessible.name: "筛选待办文本"
                selectByMouse: true
            }
            ComboBox {
                id: filter
                objectName: "todoFilter"
                model: ["全部", "未完成", "已完成"]
                Accessible.name: "按完成状态筛选"
            }
            Button {
                objectName: "todoClearFilters"
                text: qsTr("清除筛选")
                visible: todoWindow.filtering
                Layout.minimumWidth: implicitWidth
                onClicked: todoWindow.clearFilters()
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) todoWindow.clearFilters() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) todoWindow.clearFilters() }
            }
        }
        ListView {
            id: todoList
            objectName: "todoList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            model: todoWindow.visibleTodos
            spacing: 8
            clip: true
            ScrollBar.vertical: ScrollBar {}
            delegate: Rectangle {
                id: todoRow
                required property var modelData
                width: todoList.width - (todoList.ScrollBar.vertical.visible ? 12 : 0)
                height: Math.max(68, todoText.implicitHeight + 24)
                radius: 10
                color: todoWindow.palette.base
                border.color: todoWindow.palette.mid
                Accessible.role: Accessible.ListItem
                Accessible.name: "共享待办：" + modelData.text + (modelData.done ? "，已完成" : "，未完成")
                Accessible.description: "ID=" + modelData.id + "; revision=" + modelData.revision
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 8
                    CheckBox {
                        objectName: "todoDone_" + todoRow.modelData.id
                        Layout.minimumWidth: implicitWidth
                        checked: todoRow.modelData.done
                        enabled: todoWindow.writable
                        Accessible.name: "切换完成状态：" + todoRow.modelData.id
                        Accessible.description: (todoRow.modelData.done ? qsTr("标为未完成：") : qsTr("完成：")) + todoRow.modelData.text
                        property var pressedRow: null
                        onPressed: pressedRow = todoWindow.captureRow(todoRow.modelData)
                        nextCheckState: () => checkState  // Only the returned host snapshot changes the tick.
                        onClicked: if (todoWindow.canWrite(pressedRow))
                            service.updateTodo(pressedRow.owner, pressedRow.id, pressedRow.revision, {done: !pressedRow.done})
                    }
                    Label {
                        id: todoText
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.preferredWidth: 0
                        text: todoRow.modelData.text
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        maximumLineCount: 3
                        elide: Text.ElideRight
                        clip: true
                        font.strikeout: todoRow.modelData.done
                        color: todoRow.modelData.done ? todoWindow.palette.placeholderText : todoWindow.palette.text
                    }
                    ToolButton {
                        Layout.minimumWidth: implicitWidth
                        text: "更多"
                        Accessible.name: "管理待办：" + todoRow.modelData.text
                        onClicked: {
                            rowMenu.captured = todoWindow.captureRow(todoRow.modelData)
                            rowMenu.popup(this)
                        }
                    }
                }
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width - 30
                visible: todoList.count === 0
                spacing: 10
                Label {
                    Layout.alignment: Qt.AlignHCenter
                    text: !service.ready ? qsTr("共享待办未就绪")
                          : !todoWindow.rows.length ? qsTr("没有待办")
                          : search.text.length ? qsTr("本次搜索无结果") : qsTr("没有符合条件的待办")
                    font.bold: true
                }
                Label {
                    Layout.fillWidth: true
                    text: !service.ready ? qsTr("连接待办主机后才能读取和保存。")
                          : !todoWindow.rows.length ? qsTr("在上方输入内容，按回车添加第一项待办。")
                          : qsTr("清除筛选可查看全部待办。")
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    color: todoWindow.palette.placeholderText
                    font.pixelSize: 12
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Label {
                Layout.fillWidth: true
                text: service.hostId ? qsTr("共享所有者：") + service.hostId : qsTr("等待待办主机")
                elide: Text.ElideRight
                Accessible.name: text
                color: todoWindow.palette.placeholderText
                font.pixelSize: 11
            }
            Button {
                text: qsTr("连接"); Accessible.name: qsTr("连接待办主机")
                onClicked: todoWindow.connectionRequested()
            }
            Button {
                text: qsTr("刷新"); Accessible.name: qsTr("刷新共享待办")
                enabled: service.authenticated && !service.busy
                onClicked: service.refresh()
            }
            Button {
                objectName: "todoClearCompleted"
                text: "清理已完成"
                enabled: todoWindow.writable && todoWindow.rows.length > todoWindow.pendingCount
                onClicked: service.clearCompleted(service.ownerId)
            }
        }
        Label {
            Layout.fillWidth: true
            text: todoWindow.serviceStatus
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: 11
            Accessible.role: Accessible.AlertMessage
        }
    }

    Menu {
        id: rowMenu
        property var captured: null
        MenuItem { text: qsTr("编辑"); onTriggered: todoWindow.editItem(rowMenu.captured) }
        MenuItem {
            text: qsTr("上移"); enabled: todoWindow.canWrite(rowMenu.captured) && rowMenu.captured.previous !== null
            onTriggered: service.moveTodo(rowMenu.captured.owner, rowMenu.captured.id, rowMenu.captured.previous, rowMenu.captured.order)
        }
        MenuItem {
            text: qsTr("下移"); enabled: todoWindow.canWrite(rowMenu.captured) && rowMenu.captured.canMoveDown
            onTriggered: service.moveTodo(rowMenu.captured.owner, rowMenu.captured.id, rowMenu.captured.afterNext, rowMenu.captured.order)
        }
        MenuSeparator {}
        MenuItem {
            text: qsTr("删除"); enabled: todoWindow.canWrite(rowMenu.captured)
            onTriggered: { todoWindow.removeRef = rowMenu.captured; removeDialog.open() }
        }
    }

    Dialog {
        id: newEntry
        title: qsTr("新建待办")
        anchors.centerIn: parent
        width: Math.min(360, todoWindow.width - 32)
        modal: true
        onOpened: entryText.forceActiveFocus()
        closePolicy: todoWindow.pending ? Popup.NoAutoClose : Popup.CloseOnEscape
        onRejected: entryText.clear()
        contentItem: ColumnLayout {
            AddField {
                id: entryText
                Layout.fillWidth: true
                placeholderText: qsTr("要做的事…")
                Accessible.name: qsTr("新待办内容")
                onAccepted: todoWindow.submitText(entryText, newEntry, null)
            }
            Label { text: todoWindow.serviceStatus; Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText }
            Button {
                visible: !!entryText.draftOwner && service.ready && entryText.draftOwner !== service.ownerId
                text: qsTr("将现有草稿用于当前主机"); onClicked: entryText.draftOwner = service.ownerId
            }
        }
        footer: DialogButtonBox {
            Button { text: qsTr("添加待办"); enabled: todoWindow.canAdd(entryText); onClicked: todoWindow.submitText(entryText, newEntry, null) }
            Button { text: qsTr("取消"); enabled: !todoWindow.pending; onClicked: newEntry.reject() }
        }
    }

    Dialog {
        id: editDialog
        title: "编辑待办"
        anchors.centerIn: parent
        width: Math.min(440, todoWindow.width - 32)
        modal: true
        onOpened: editText.forceActiveFocus()
        closePolicy: todoWindow.pending ? Popup.NoAutoClose : Popup.CloseOnEscape
        contentItem: ColumnLayout {
            ScrollView {
                Layout.fillWidth: true
                implicitHeight: 150
                TextArea {
                    id: editText
                    objectName: "todoEditText"
                    wrapMode: TextEdit.Wrap
                    selectByMouse: true
                    readOnly: todoWindow.pending?.field === this
                    Accessible.name: "编辑待办内容"
                    Shortcut { sequence: "Ctrl+Return"; enabled: editDialog.opened; onActivated: todoWindow.submitText(editText, editDialog, todoWindow.editRef) }
                }
            }
            Label { text: todoWindow.serviceStatus; Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText }
        }
        footer: DialogButtonBox {
            Button {
                text: "保存"
                enabled: todoWindow.canWrite(todoWindow.editRef) && editText.text.trim().length > 0
                onClicked: todoWindow.submitText(editText, editDialog, todoWindow.editRef)
            }
            Button { text: "取消"; enabled: !todoWindow.pending; onClicked: editDialog.close() }
        }
    }
    Dialog {
        id: removeDialog
        title: qsTr("删除待办")
        anchors.centerIn: parent
        width: Math.min(360, todoWindow.width - 32)
        modal: true
        closePolicy: todoWindow.pending ? Popup.NoAutoClose : Popup.CloseOnEscape
        onOpened: removeButton.forceActiveFocus()
        contentItem: ColumnLayout {
            Label { text: todoWindow.removeRef?.text || ""; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap }
            Label { text: todoWindow.serviceStatus; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap }
        }
        footer: DialogButtonBox {
            Button {
                id: removeButton; text: qsTr("删除"); enabled: todoWindow.canWrite(todoWindow.removeRef)
                onClicked: todoWindow.confirmRemove()
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat) todoWindow.confirmRemove() }
            }
            Button { text: qsTr("取消"); enabled: !todoWindow.pending; onClicked: removeDialog.close() }
        }
    }
}
