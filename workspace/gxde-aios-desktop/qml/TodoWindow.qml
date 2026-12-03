import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import Gxde.Native 1.0
import GxdeKit 1.0 as GX

ApplicationWindow {
    id: todoWindow
    required property var store
    property QtObject windowLifetime
    property bool engineConnected: false
    property string editingId: ""
    readonly property int pendingCount: store.todos.filter(item => !item.done).length
    readonly property bool filtering: search.text.length > 0 || filter.currentIndex !== 0
    readonly property var visibleTodos: {
        const items = store.todos
        if (!filtering) return items
        const query = search.text.toLocaleLowerCase()
        const state = filter.currentIndex
        return items.filter(item => (state === 0 || item.done === (state === 2))
                                    && (!query || item.text.toLocaleLowerCase().includes(query)))
    }

    objectName: "todoWindow"
    title: "待办 · GXDE AIOS"
    width: 320
    height: 300
    minimumWidth: 320
    minimumHeight: 280
    visible: false
    color: GX.Theme.surface(palette)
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
    function clearFilters() {
        search.clear()
        filter.currentIndex = 0
        const next = store.todos.length ? search : newTodo
        next.forceActiveFocus(Qt.TabFocusReason)
    }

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
        if (windowLifetime?.keepCompactOnClose()) {
            close.accepted = false
            hideWindow()
        } else {
            placement.saveBeforeHide()
        }
    }
    Shortcut { sequence: "Escape"; enabled: todoWindow.visible && !editDialog.opened && !newEntry.opened; onActivated: todoWindow.hideWindow() }
    Shortcut { sequences: [StandardKey.New]; enabled: todoWindow.visible; onActivated: newTodo.forceActiveFocus() }
    Shortcut {
        sequences: [StandardKey.Find]
        enabled: todoWindow.active && !newEntry.opened && !editDialog.opened
        onActivated: { search.forceActiveFocus(Qt.ShortcutFocusReason); search.selectAll() }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.leftMargin: GX.Theme.spaceL
        anchors.rightMargin: GX.Theme.spaceL
        anchors.topMargin: 10
        anchors.bottomMargin: 10
        spacing: GX.Theme.spaceM
        RowLayout {
            Layout.fillWidth: true
            spacing: GX.Theme.spaceM
            GX.Icon {
                glyph: "todo"
                color: GX.Theme.accent(todoWindow.palette)
            }
            GX.Label { text: qsTr("待办"); font.weight: Font.DemiBold }
            GX.Label {
                text: qsTr("%1 项").arg(todoWindow.store.todos.length)
                color: GX.Theme.muted(todoWindow.palette)
                font.pixelSize: GX.Theme.captionSize
            }
            Item { Layout.fillWidth: true }
            GX.CheckBox {
                objectName: "todoOnTop"
                text: "置顶"
                checked: todoWindow.store.todoOnTop
                Accessible.name: "待办窗口始终置顶"
                onClicked: todoWindow.store.todoOnTop = !todoWindow.store.todoOnTop
            }
        }
        RowLayout {
            Layout.fillWidth: true
            GX.TextField {
                id: newTodo
                objectName: "todoNewText"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                placeholderText: qsTr("添加一件待办…")
                selectByMouse: true
                Accessible.name: "新的待办内容"
                onAccepted: todoWindow.addItem()
            }
            GX.PrimaryButton {
                objectName: "todoAdd"
                text: "添加"
                enabled: newTodo.text.trim().length > 0
                onClicked: todoWindow.addItem()
            }
        }
        RowLayout {
            Layout.fillWidth: true
            GX.TextField {
                id: search
                objectName: "todoSearch"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                placeholderText: "查找待办"
                Accessible.name: "筛选待办文本"
                selectByMouse: true
            }
            GX.ComboBox {
                id: filter
                objectName: "todoFilter"
                Layout.preferredWidth: GX.Theme.controlHeight * 3
                model: ["全部", "未完成", "已完成"]
                Accessible.name: "按完成状态筛选"
            }
            GX.Button {
                objectName: "todoClearFilters"
                flat: true
                horizontalPadding: GX.Theme.spaceS
                font.pixelSize: GX.Theme.smallSize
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
            spacing: 0
            clip: true
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: GX.Frame {
                id: todoRow
                required property var modelData
                width: todoList.width - (todoList.ScrollBar.vertical.visible ? todoList.ScrollBar.vertical.width : 0)
                height: GX.Theme.rowHeight
                padding: 0
                leftPadding: GX.Theme.spaceM
                rightPadding: GX.Theme.spaceXS
                cornerRadius: GX.Theme.radiusL
                fillColor: rowHover.hovered ? GX.Theme.hover(palette) : "transparent"
                strokeColor: "transparent"
                HoverHandler { id: rowHover; blocking: false }
                Accessible.role: Accessible.ListItem
                Accessible.name: modelData.text + (modelData.done ? "，已完成" : "，未完成")
                contentItem: RowLayout {
                    spacing: GX.Theme.spaceM
                    GX.CheckBox {
                        objectName: "todoDone_" + todoRow.modelData.id
                        Layout.minimumWidth: implicitWidth
                        checked: todoRow.modelData.done
                        Accessible.name: (todoRow.modelData.done ? "标为未完成：" : "完成：") + todoRow.modelData.text
                        onClicked: todoWindow.store.setTodoDone(todoRow.modelData.id, !todoRow.modelData.done)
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
                        font.strikeout: todoRow.modelData.done
                        color: todoRow.modelData.done ? GX.Theme.muted(todoWindow.palette) : GX.Theme.ink(todoWindow.palette)
                    }
                    GX.IconButton {
                        glyph: "more"
                        Layout.minimumWidth: implicitWidth
                        text: qsTr("更多")
                        Accessible.name: "管理待办：" + todoRow.modelData.text
                        onClicked: todoMenu.popup()
                        GX.Menu {
                            id: todoMenu
                            GX.MenuItem { text: "编辑"; onTriggered: todoWindow.editItem(todoRow.modelData) }
                            GX.MenuItem {
                                text: "上移"
                                enabled: todoWindow.itemPosition(todoRow.modelData.id) > 0
                                onTriggered: todoWindow.store.moveTodo(todoRow.modelData.id, todoWindow.itemPosition(todoRow.modelData.id) - 1)
                            }
                            GX.MenuItem {
                                text: "下移"
                                enabled: todoWindow.itemPosition(todoRow.modelData.id) < todoWindow.store.todos.length - 1
                                onTriggered: todoWindow.store.moveTodo(todoRow.modelData.id, todoWindow.itemPosition(todoRow.modelData.id) + 1)
                            }
                            GX.MenuSeparator {}
                            GX.MenuItem { text: "删除"; onTriggered: todoWindow.store.removeTodo(todoRow.modelData.id) }
                        }
                    }
                }
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width - 2 * GX.Theme.spaceL
                visible: todoList.count === 0
                spacing: GX.Theme.spaceXS
                GX.Icon {
                    Layout.alignment: Qt.AlignHCenter
                    glyph: todoWindow.store.todos.length ? "search" : "todo"
                    color: GX.Theme.muted(todoWindow.palette)
                }
                GX.Label {
                    Layout.alignment: Qt.AlignHCenter
                    text: !todoWindow.store.todos.length ? qsTr("没有待办")
                          : search.text.length ? qsTr("本次搜索无结果") : qsTr("没有符合条件的待办")
                    font.weight: Font.DemiBold
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: !todoWindow.store.todos.length ? qsTr("在上方输入内容，按回车添加第一项待办。")
                          : qsTr("清除筛选可查看全部待办。")
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    color: GX.Theme.muted(todoWindow.palette)
                    font.pixelSize: GX.Theme.smallSize
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            GX.Label {
                Layout.fillWidth: true
                text: "本地保存 · 不会自动执行"
                color: GX.Theme.muted(todoWindow.palette)
                font.pixelSize: GX.Theme.captionSize
            }
            GX.Label {
                text: qsTr("DSH 未连接")
                visible: !todoWindow.engineConnected
                font.pixelSize: GX.Theme.captionSize
            }
            GX.Button {
                objectName: "todoClearCompleted"
                flat: true
                font.pixelSize: GX.Theme.smallSize
                horizontalPadding: GX.Theme.spaceS
                text: "清理已完成"
                enabled: todoWindow.store.todos.length > todoWindow.pendingCount
                onClicked: todoWindow.store.clearCompletedTodos()
            }
        }
        GX.Label {
            Layout.fillWidth: true
            visible: todoWindow.store.error.length > 0
            text: todoWindow.store.error
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: GX.Theme.captionSize
            Accessible.role: Accessible.AlertMessage
        }
    }

    GX.Dialog {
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
        contentItem: GX.TextField {
            id: entryText
            placeholderText: qsTr("要做的事…")
            Accessible.name: qsTr("新待办内容")
            onAccepted: newEntry.submit()
        }
        footer: GX.DialogButtonBox {
            GX.PrimaryButton { text: qsTr("添加待办"); enabled: entryText.text.trim().length > 0; onClicked: newEntry.submit() }
            GX.Button { text: qsTr("取消"); onClicked: newEntry.reject() }
        }
    }

    GX.Dialog {
        id: editDialog
        title: "编辑待办"
        anchors.centerIn: parent
        width: Math.min(440, todoWindow.width - 32)
        modal: true
        onOpened: editText.forceActiveFocus()
        contentItem: GX.ScrollView {
            implicitHeight: 150
            GX.TextArea {
                id: editText
                objectName: "todoEditText"
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                Accessible.name: "编辑待办内容"
            }
        }
        footer: GX.DialogButtonBox {
            GX.PrimaryButton {
                text: "保存"
                enabled: editText.text.trim().length > 0
                onClicked: {
                    if (todoWindow.store.editTodo(todoWindow.editingId, editText.text))
                        editDialog.close()
                }
            }
            GX.Button { text: "取消"; onClicked: editDialog.close() }
        }
    }
}
