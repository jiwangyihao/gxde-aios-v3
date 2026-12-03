import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import Gxde.Native 1.0

ApplicationWindow {
    id: todoWindow
    required property var store
    required property var windowLifetime
    property bool engineConnected: false
    property string editingId: ""
    readonly property int pendingCount: store.todos.filter(item => !item.done).length
    readonly property var visibleTodos: store.todos.filter(item => {
        const matchesState = filter.currentIndex === 0 || (filter.currentIndex === 1 ? !item.done : item.done)
        return matchesState && (search.text.length === 0 || item.text.toLocaleLowerCase().indexOf(search.text.toLocaleLowerCase()) >= 0)
    })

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
    function addItem() {
        if (store.addTodo(newTodo.text)) {
            newTodo.clear()
            newTodo.forceActiveFocus()
        }
    }
    function editItem(item) {
        editingId = item.id
        editText.text = item.text
        editDialog.open()
    }
    function itemPosition(id) { return store.todos.findIndex(item => item.id === id) }

    TodoWindowPlacement {
        id: placement
        onGeometrySettled: client => todoWindow.store.saveTodoGeometry({
            x: client.x, y: client.y, width: client.width, height: client.height
        })
    }
    Component.onCompleted: placement.restore(todoWindow, store.todoGeometry)
    function hideWindow() {
        placement.saveBeforeHide()
        hide()
    }
    onClosing: close => {
        if (windowLifetime.keepCompactOnClose()) {
            close.accepted = false
            hideWindow()
        } else {
            placement.saveBeforeHide()
        }
    }
    Shortcut { sequence: "Escape"; enabled: todoWindow.visible && !editDialog.opened && !newEntry.opened; onActivated: todoWindow.hideWindow() }
    Shortcut { sequences: [StandardKey.New]; enabled: todoWindow.visible; onActivated: newTodo.forceActiveFocus() }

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
            TextField {
                id: newTodo
                objectName: "todoNewText"
                Layout.fillWidth: true
                placeholderText: "添加一件想做的事…"
                selectByMouse: true
                Accessible.name: "新的待办内容"
                onAccepted: todoWindow.addItem()
            }
            Button {
                objectName: "todoAdd"
                text: "添加"
                highlighted: true
                enabled: newTodo.text.trim().length > 0
                onClicked: todoWindow.addItem()
            }
        }
        RowLayout {
            Layout.fillWidth: true
            TextField {
                id: search
                objectName: "todoSearch"
                Layout.fillWidth: true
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
                Accessible.name: modelData.text + (modelData.done ? "，已完成" : "，未完成")
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 8
                    CheckBox {
                        objectName: "todoDone_" + todoRow.modelData.id
                        checked: todoRow.modelData.done
                        Accessible.name: (todoRow.modelData.done ? "标为未完成：" : "完成：") + todoRow.modelData.text
                        onClicked: todoWindow.store.setTodoDone(todoRow.modelData.id, !todoRow.modelData.done)
                    }
                    Label {
                        id: todoText
                        Layout.fillWidth: true
                        text: todoRow.modelData.text
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        font.strikeout: todoRow.modelData.done
                        color: todoRow.modelData.done ? todoWindow.palette.placeholderText : todoWindow.palette.text
                    }
                    ToolButton {
                        text: "更多"
                        Accessible.name: "管理待办：" + todoRow.modelData.text
                        onClicked: todoMenu.popup()
                        Menu {
                            id: todoMenu
                            MenuItem { text: "编辑"; onTriggered: todoWindow.editItem(todoRow.modelData) }
                            MenuItem {
                                text: "上移"
                                enabled: todoWindow.itemPosition(todoRow.modelData.id) > 0
                                onTriggered: todoWindow.store.moveTodo(todoRow.modelData.id, todoWindow.itemPosition(todoRow.modelData.id) - 1)
                            }
                            MenuItem {
                                text: "下移"
                                enabled: todoWindow.itemPosition(todoRow.modelData.id) < todoWindow.store.todos.length - 1
                                onTriggered: todoWindow.store.moveTodo(todoRow.modelData.id, todoWindow.itemPosition(todoRow.modelData.id) + 1)
                            }
                            MenuSeparator {}
                            MenuItem { text: "删除"; onTriggered: todoWindow.store.removeTodo(todoRow.modelData.id) }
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
                    text: todoWindow.store.todos.length ? "没有符合条件的待办" : "给想法一个小小的落点"
                    font.bold: true
                }
                Label {
                    Layout.fillWidth: true
                    text: "待办独立保存在本机。关闭窗口不会删除内容，也不会结束聊天。"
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
                text: "本地保存 · 不会自动执行"
                color: todoWindow.palette.placeholderText
                font.pixelSize: 11
            }
            Label {
                text: qsTr("DSH 未连接")
                visible: !todoWindow.engineConnected
                font.pixelSize: 11
            }
            Button {
                objectName: "todoClearCompleted"
                text: "清理已完成"
                enabled: todoWindow.store.todos.length > todoWindow.pendingCount
                onClicked: todoWindow.store.clearCompletedTodos()
            }
        }
        Label {
            Layout.fillWidth: true
            visible: todoWindow.store.error.length > 0
            text: todoWindow.store.error
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: 11
            Accessible.role: Accessible.AlertMessage
        }
    }

    Dialog {
        id: newEntry
        title: qsTr("新建待办")
        anchors.centerIn: parent
        width: Math.min(360, todoWindow.width - 32)
        modal: true
        onOpened: entryText.forceActiveFocus()
        onClosed: entryText.clear()
        function submit() {
            if (todoWindow.store.addTodo(entryText.text)) accept()
        }
        contentItem: TextField {
            id: entryText
            placeholderText: qsTr("要做的事…")
            Accessible.name: qsTr("新待办内容")
            onAccepted: newEntry.submit()
        }
        footer: DialogButtonBox {
            Button { text: qsTr("添加待办"); enabled: entryText.text.trim().length > 0; onClicked: newEntry.submit() }
            Button { text: qsTr("取消"); onClicked: newEntry.reject() }
        }
    }

    Dialog {
        id: editDialog
        title: "编辑待办"
        anchors.centerIn: parent
        width: Math.min(440, todoWindow.width - 32)
        modal: true
        onOpened: editText.forceActiveFocus()
        contentItem: ScrollView {
            implicitHeight: 150
            TextArea {
                id: editText
                objectName: "todoEditText"
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                Accessible.name: "编辑待办内容"
            }
        }
        footer: DialogButtonBox {
            Button {
                text: "保存"
                enabled: editText.text.trim().length > 0
                onClicked: {
                    if (todoWindow.store.editTodo(todoWindow.editingId, editText.text))
                        editDialog.close()
                }
            }
            Button { text: "取消"; onClicked: editDialog.close() }
        }
    }
}
