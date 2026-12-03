import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQml.Models
import Gxde.Native 1.0

ApplicationWindow {
    id: portal
    required property var store
    required property var platform
    required property var extensions
    required property size preferredManualSize
    property QtObject windowLifetime
    property bool engineConnected: false
    property var selectedIds: []
    readonly property string currentId: selectedIds.length ? selectedIds[selectedIds.length - 1] : ""
    property string noticeText: ""
    property int submissionSerial: 0
    readonly property string requestPrefix: Date.now().toString() + "-" + Math.random().toString(16).slice(2)
    property string previewRequestId: ""
    property bool automaticOpening: false
    readonly property PortalPopupGate autoPopup: PortalPopupGate {
        onPopupDue: {
            if (!portal.visible && !portal.store.hasStagedItems) portal.present(true)
        }
    }
    property bool hideOnFullscreen: false
    readonly property bool desktopFullscreen: platform.fullscreen
    readonly property bool panelPinned: pinPanel.checked
    readonly property var currentItem: {
        const revision = store.items
        return store.item(currentId)
    }
    readonly property var currentActions: {
        const revision = store.items
        return store.actionsFor(currentId)
    }
    readonly property bool selectionAllowsModel: store.portalReady && store.items.every(item => selectedIds.indexOf(item.id) < 0
            || ((item.available || item.fetchable) && !item.inspectOnly && item.kind !== "folder"))
    signal askRequested(string text, var attachments)
    signal openExternalRequested(url url)
    signal todoRequested()
    signal manualSizeChosen(size logicalSize)

    objectName: "portalWindow"
    title: "传送门 · GXDE AIOS"
    width: Math.max(minimumWidth, preferredManualSize.width)
    height: Math.max(minimumHeight, preferredManualSize.height)
    minimumWidth: 720
    minimumHeight: 560
    visible: false
    color: "transparent"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    PortalPlacement {
        id: placement
        onManualSizeAccepted: size => {
            if (size.width !== portal.preferredManualSize.width || size.height !== portal.preferredManualSize.height)
                portal.manualSizeChosen(size)
        }
    }

    onDesktopFullscreenChanged: {
        if (!hideOnFullscreen) return
        if (desktopFullscreen) {
            if (visible) hidePanel()
        } else if (!visible && (panelPinned || store.hasStagedItems)) {
            present(true) // Restore without activating the panel or the workspace.
        }
    }
    onHideOnFullscreenChanged: {
        if (hideOnFullscreen && desktopFullscreen && visible) hidePanel()
    }
    function present(automatic) {
        if (hideOnFullscreen && desktopFullscreen) return false
        store.refreshAvailability()
        platform.refreshWindows()
        if (!automatic) {
            const restore = !visible || automaticOpening
            // Native overlays retain no-focus configuration until released, not merely hidden.
            platform.releasePortal()
            flags = Qt.Tool | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                | Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint | Qt.WindowStaysOnTopHint
            if (restore) {
                width = Math.max(minimumWidth, preferredManualSize.width)
                height = Math.max(minimumHeight, preferredManualSize.height)
                placement.beginManual(portal)
            }
            automaticOpening = false
            show()
            raise()
            requestActivate()
            return true
        }
        // A global drag must not reconfigure or refocus an already-open manual window.
        if (visible && !automaticOpening)
            return true
        placement.endManual()
        automaticOpening = true
        if (!platform.showPortal(portal)) {
            showMessage(platform.status || "此环境不支持全局拖拽浮层，请从主窗口手动打开传送门。")
            return false
        }
        return true
    }

    function openManual() {
        autoPopup.cancelPending()
        return present(false)
    }
    function endPresentation() {
        autoPopup.cancelPending()
        placement.endManual()
        windowGrid.cancelNavigation()
    }
    function hidePanel() {
        endPresentation()
        platform.hidePortal()
        hide()
    }
    function dismissByUser() {
        pinPanel.checked = false
        hidePanel()
    }
    function showMessage(message) {
        noticeText = message
        noticeTimer.restart()
    }
    function selectOnly(id) {
        selectedIds = [id]
    }
    function toggleSelection(id) {
        const next = selectedIds.slice()
        const index = next.indexOf(id)
        if (index < 0)
            next.push(id)
        else
            next.splice(index, 1)
        selectedIds = next
    }
    function stage(items) {
        return store.addAttachments(items)
    }
    function itemPosition(id) {
        return store.items.findIndex(item => item.id === id)
    }
    function preview(id) {
        previewRequestId = id
        const entry = store.previewItem(id)
        if (entry.id) {
            previewRequestId = ""
            previewDialog.openFor(entry)
        }
    }

    onVisibleChanged: {
        if (!visible) {
            previewRequestId = ""
            windowGrid.cancelNavigation()
        }
    }

    onClosing: close => {
        if (automaticOpening || windowLifetime?.keepCompactOnClose()) {
            close.accepted = false
            dismissByUser()
        } else {
            pinPanel.checked = false
            endPresentation() // Qt must see the manual window still visible when it accepts Close.
        }
    }

    Connections {
        target: portal.platform
        function onDragEntered() { portal.autoPopup.beginDrag(!portal.visible && !portal.store.hasStagedItems) }
        function onDragEnded() {
            if (!portal.autoPopup.endDrag()) return
            // A transient drag overlay must not cover the source or the next chat drop.
            // Manual windows, panel pins and staged items have their own lifetimes.
            if (portal.automaticOpening && portal.visible && !portal.panelPinned
                && !portal.store.hasStagedItems && !portal.store.portalBusy)
                portal.hidePanel()
        }
    }
    Connections {
        target: portal.store
        function onItemsChanged() {
            const ids = portal.store.items.map(item => item.id)
            portal.selectedIds = portal.selectedIds.filter(id => ids.indexOf(id) >= 0)
            if (!portal.store.portalReady || ids.indexOf(localOpenConfirm.itemId) < 0)
                localOpenConfirm.reject()
        }
        function onAttachmentsStaged(ids, requestToken) {
            if (requestToken === textDialog.requestToken && requestToken !== "") {
                textDialog.requestToken = ""
                portal.selectedIds = Array.from(ids)
                if (inputText.text === textDialog.submittedText) {
                    inputText.clear()
                    textDialog.close()
                }
            } else if (requestToken === resultDialog.requestToken && requestToken !== "") {
                resultDialog.requestToken = ""
                portal.selectedIds = Array.from(ids)
                if (resultText.text === resultDialog.submittedText) resultDialog.close()
            } else if (requestToken === "") {
                portal.selectedIds = Array.from(ids)
            }
        }
        function onAttachmentsStageFailed(requestToken, message) {
            if (requestToken !== "" && requestToken === textDialog.requestToken) {
                textDialog.requestToken = ""
                textDialog.saveError = "暂存服务未确认，本次未保存。" + message
            }
            if (requestToken !== "" && requestToken === resultDialog.requestToken) {
                resultDialog.requestToken = ""
                resultDialog.saveError = "暂存服务未确认，本次未保存。" + message
            }
        }
        function onPreviewReady(entry) {
            if (portal.previewRequestId !== entry.id) return
            portal.previewRequestId = ""
            previewDialog.openFor(entry)
        }
        function onNotice(message) { portal.showMessage(message) }
        function onOperationFailed(message) { portal.showMessage(message) }
        function onAskRequested(text, attachments) { portal.askRequested(text, attachments) }
        function onOpenExternalRequested(url) { portal.openExternalRequested(url) }
        function onLocalOpenRequested(id, name, path) {
            localOpenConfirm.itemId = id
            localOpenConfirm.fileName = name
            localOpenConfirm.targetPath = path
            localOpenConfirm.open()
        }
        function onTodoRequested() { portal.todoRequested() }
        function onTextResult(title, text) {
            resultDialog.title = title
            resultText.text = text
            resultDialog.open()
        }
    }
    Timer { id: noticeTimer; interval: 7000; onTriggered: portal.noticeText = "" }

    background: Rectangle {
        color: portal.palette.window
        radius: 16
        border.color: portal.palette.mid
        border.width: 1
    }

    ColumnLayout {
        focus: true
        // Handle keys delivered to this window's contents, never to its transient parent.
        Keys.priority: Keys.AfterItem
        Keys.onPressed: event => {
            if (textDialog.opened || resultDialog.opened || previewDialog.opened) return
            if (event.key === Qt.Key_Escape) {
                if (portal.platform.gridActive) windowGrid.cancelNavigation()
                else portal.dismissByUser()
            } else if (event.matches(StandardKey.Paste)) {
                stagingDrop.paste()
            } else if (event.matches(StandardKey.SelectAll)) {
                portal.selectedIds = portal.store.items.map(item => item.id)
            } else return
            event.accepted = true
        }
        anchors.fill: parent
        anchors.margins: 18
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Label { text: qsTr("传送门"); font.pixelSize: 23; font.bold: true }
                Label {
                    text: portal.engineConnected ? qsTr("暂存区保存在本机") : qsTr("DSH 未连接：仅在本机暂存，未发送。")
                    color: portal.palette.placeholderText; font.pixelSize: 12
                }
            }
            PortalAutoPopupSwitch {
                objectName: "portalAutoPopupSwitch"
                gate: portal.autoPopup
                text: qsTr("拖动时弹出")
                onSaveFailed: portal.showMessage(qsTr("自动弹出偏好未能保存。"))
            }
            CheckBox {
                id: pinPanel; objectName: "portalPanelPinned"
                text: qsTr("固定面板"); Accessible.name: qsTr("固定传送门面板")
                Accessible.description: qsTr("退出全屏时即使暂存区为空也恢复此面板；不固定暂存项。")
            }
            Button { text: qsTr("待办"); Accessible.name: qsTr("打开独立待办窗口"); onClicked: portal.todoRequested() }
            Button { text: qsTr("粘贴"); Accessible.name: qsTr("粘贴原始图片、文件或文本"); onClicked: stagingDrop.paste() }
            Button { objectName: "deskAddText"; text: qsTr("添加文本"); onClicked: textDialog.open() }
            ToolButton { text: qsTr("隐藏"); Accessible.name: qsTr("隐藏传送门"); onClicked: portal.dismissByUser() }
        }
        Label {
            Layout.fillWidth: true
            visible: !portal.platform.available
            text: (portal.platform.status || "当前桌面未提供窗口跃迁能力") + "。仍可手动暂存、复制和发送聊天草稿。"
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            font.pixelSize: 12
            color: portal.palette.placeholderText
        }

        SplitView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            orientation: Qt.Horizontal
            Frame {
                SplitView.preferredWidth: 440
                SplitView.minimumWidth: 330
                padding: 10
                ColumnLayout {
                    anchors.fill: parent
                    spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        Label { text: "暂存区"; font.bold: true; font.pixelSize: 16 }
                        Label { objectName: "deskRetentionCount"; text: portal.store.items.length + " / " + portal.store.maximumItems; color: portal.palette.placeholderText }
                        Item { Layout.fillWidth: true }
                        ToolButton {
                            objectName: "deskRetentionOrganize"
                            text: "整理"
                            Accessible.name: "暂存区批量操作"
                            onClicked: selectionMenu.popup()
                            Menu {
                                id: selectionMenu
                                MenuItem { text: "全选"; onTriggered: portal.selectedIds = portal.store.items.map(item => item.id) }
                                MenuItem { text: "反选"; onTriggered: portal.selectedIds = portal.store.items.filter(item => portal.selectedIds.indexOf(item.id) < 0).map(item => item.id) }
                                MenuItem { text: "取消选择"; onTriggered: portal.selectedIds = [] }
                                MenuSeparator {}
                                MenuItem { objectName: "deskCleanMissing"; text: "清理失效引用（保留固定项与已保存原件）"; enabled: portal.store.portalReady && !portal.store.portalBusy; onTriggered: portal.store.removeMissing() }
                            }
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        text: "拖入或粘贴保存；拖动右侧手柄可排序或送往应用。"
                        wrapMode: Text.Wrap
                        font.pixelSize: 11
                        color: portal.palette.placeholderText
                    }
                    Item {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        AttachmentDrop {
                            id: stagingDrop
                            objectName: "deskStagingDrop"
                            anchors.fill: parent
                            z: 1
                            inferMimeFromName: false // File URIs carry no declared content type.
                            ignoredFormat: "application/x-gxde-desk-item"
                            Accessible.role: Accessible.Pane
                            Accessible.name: "暂存区放置区"
                            Accessible.description: "完整内容提交给已认证的本机暂存服务；服务确认后才保存，不发送给模型。"
                            dropHandler: items => portal.stage(items) || portal.store.error || false
                            onRejected: reason => portal.showMessage(reason)
                        }
                        ListView {
                            id: stagingList
                            objectName: "deskStagingList"
                            anchors.fill: parent
                            clip: true
                            spacing: 7
                            model: portal.store.items
                            ScrollBar.vertical: ScrollBar {}
                            delegate: DeskItemTile {
                                required property var modelData
                                required property int index
                                width: stagingList.width - (stagingList.ScrollBar.vertical.visible ? 12 : 0)
                                store: portal.store
                                entry: modelData
                                itemIndex: index
                                selected: portal.selectedIds.indexOf(modelData.id) >= 0
                                onActivated: portal.selectOnly(modelData.id)
                                onSelectionToggled: portal.toggleSelection(modelData.id)
                                onContextRequested: itemMenu.popup()
                                onPreviewRequested: portal.preview(modelData.id)
                            }
                        }
                        ColumnLayout {
                            anchors.centerIn: parent
                            width: Math.min(parent.width - 28, 290)
                            visible: stagingList.count === 0
                            spacing: 12
                            Label {
                                Layout.alignment: Qt.AlignHCenter
                                text: "把内容放在这里"
                                font.pixelSize: 18
                                font.bold: true
                            }
                            Label {
                                Layout.fillWidth: true
                                text: "图片保留原始字节，文件保留原始路径，文本完整保存。\n\n固定内容不会在拖出后消失；取消拖拽也不会丢失内容。"
                                wrapMode: Text.Wrap
                                horizontalAlignment: Text.AlignHCenter
                                color: portal.palette.placeholderText
                                font.pixelSize: 12
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Label { text: "已选 " + portal.selectedIds.length + " 项"; color: portal.palette.placeholderText }
                        Item { Layout.fillWidth: true }
                        Button {
                            text: "送入聊天"
                            enabled: portal.selectedIds.length > 0 && portal.selectionAllowsModel
                            onClicked: portal.store.askItems(portal.selectedIds)
                        }
                        Button {
                            text: "移除"
                            enabled: portal.selectedIds.length > 0 && portal.store.portalReady && !portal.store.portalBusy
                            Accessible.description: "仅移除暂存记录，不删除磁盘上的原始文件。"
                            onClicked: portal.store.removeItems(portal.selectedIds)
                        }
                    }
                }
            }

            Frame {
                SplitView.fillWidth: true
                SplitView.minimumWidth: 300
                padding: 12
                ScrollView {
                    anchors.fill: parent
                    contentWidth: availableWidth
                    clip: true
                    ColumnLayout {
                        width: parent.width
                        spacing: 10
                        Label { text: "内容工厂"; font.pixelSize: 16; font.bold: true }
                        Label {
                            Layout.fillWidth: true
                            text: portal.currentId ? (portal.currentItem.inspectOnly ? "未知类型 · 仅可查看文件信息或另存为：" : "")
                                  + (portal.currentItem.name || "已选内容") : "选择暂存内容，或直接拖到下面的动作卡片。"
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            maximumLineCount: 2
                            elide: Text.ElideRight
                            color: portal.palette.placeholderText
                        }
                        DeskActionTile {
                            Layout.fillWidth: true
                            store: portal.store
                            actionId: "ask"
                            title: "送入聊天草稿"
                            detail: "保留图片与文件原件；由你确认后发送"
                            highlighted: true
                            enabled: portal.selectionAllowsModel
                            selectedIds: portal.selectedIds
                            onRejected: reason => portal.showMessage(reason)
                        }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: 2
                            columnSpacing: 8
                            rowSpacing: 8
                            DeskActionTile {
                                Layout.fillWidth: true
                                store: portal.store
                                actionId: "summarize"
                                title: "请模型总结"
                                detail: "生成草稿，不冒充本地处理"
                                enabled: portal.selectionAllowsModel
                                selectedIds: portal.selectedIds
                                onRejected: reason => portal.showMessage(reason)
                            }
                            DeskActionTile {
                                Layout.fillWidth: true
                                store: portal.store
                                actionId: "translate"
                                title: "请模型翻译"
                                detail: "中英互译提示与原文同行"
                                enabled: portal.selectionAllowsModel
                                selectedIds: portal.selectedIds
                                onRejected: reason => portal.showMessage(reason)
                            }
                        }
                        Label {
                            visible: portal.currentId !== ""
                            text: "适用于当前内容"
                            font.bold: true
                            topPadding: 5
                        }
                        Repeater {
                            model: portal.currentActions.filter(action => ["ask", "summarize", "translate"].indexOf(action.id) < 0)
                            delegate: DeskActionTile {
                                required property var modelData
                                Layout.fillWidth: true
                                store: portal.store
                                actionId: modelData.id
                                title: modelData.label
                                detail: modelData.model ? "需要模型 · 放入聊天草稿" : "本地执行 · 原文与原件保留"
                                enabled: modelData.enabled
                                selectedIds: portal.currentId ? [portal.currentId] : []
                                onRejected: reason => portal.showMessage(reason)
                            }
                        }
                        ExtensionSlot {
                            Layout.fillWidth: true
                            host: portal.extensions
                            slotName: "floating-panel"
                        }
                    }
                }
            }
        }

        WindowJumpGrid {
            id: windowGrid
            Layout.fillWidth: true
            platform: portal.platform
            portalWindow: portal
            onActivated: portal.hidePanel()
            onActivationFailed: portal.showMessage(portal.platform.gridStatus || portal.platform.status || "目标窗口未能激活，请重试或取消窗口选择。")
        }
        Label {
            objectName: "deskRetentionStatus"
            Layout.fillWidth: true
            Layout.minimumHeight: 18
            text: portal.noticeText || portal.store.error || "无法确认外部收件时保留原件；可在目标应用核对后手动移除。"
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: portal.store.error ? portal.palette.text : portal.palette.placeholderText
            font.pixelSize: 11
            Accessible.role: Accessible.AlertMessage
        }
    }

    Menu {
        id: itemMenu
        Instantiator {
            model: portal.currentActions
            delegate: MenuItem {
                required property var modelData
                text: modelData.label
                enabled: modelData.enabled
                onTriggered: portal.store.runAction(portal.currentId, modelData.id, portal)
            }
            onObjectAdded: (index, object) => itemMenu.insertItem(index, object)
            onObjectRemoved: (index, object) => itemMenu.removeItem(object)
        }
        MenuSeparator {}
        MenuItem {
            text: portal.currentItem.pinned ? "取消固定" : "固定，拖出后保留"
            enabled: portal.store.portalReady && !portal.store.portalBusy
            onTriggered: portal.store.setPinned(portal.currentId, !portal.currentItem.pinned)
        }
        MenuItem {
            text: "上移"
            enabled: portal.store.portalReady && !portal.store.portalBusy && portal.itemPosition(portal.currentId) > 0
            onTriggered: portal.store.moveItem(portal.currentId, portal.itemPosition(portal.currentId) - 1)
        }
        MenuItem {
            text: "下移"
            enabled: portal.store.portalReady && !portal.store.portalBusy && portal.itemPosition(portal.currentId) >= 0 && portal.itemPosition(portal.currentId) < portal.store.items.length - 1
            onTriggered: portal.store.moveItem(portal.currentId, portal.itemPosition(portal.currentId) + 1)
        }
        MenuItem { text: "移除暂存记录"; enabled: portal.store.portalReady && !portal.store.portalBusy; onTriggered: portal.store.removeItems([portal.currentId]) }
    }

    Dialog {
        id: localOpenConfirm
        property string itemId
        property string fileName
        property string targetPath
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(520, portal.width - 48)
        modal: true
        title: qsTr("交给关联应用？")
        contentItem: ColumnLayout {
            Label {
                Layout.fillWidth: true
                text: qsTr("将由系统的默认应用接收「%1」：\n%2").arg(localOpenConfirm.fileName).arg(localOpenConfirm.targetPath)
                textFormat: Text.PlainText
                wrapMode: Text.WrapAnywhere
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                Button { text: qsTr("取消"); onClicked: localOpenConfirm.reject() }
                Button { text: qsTr("继续打开"); onClicked: localOpenConfirm.accept() }
            }
        }
        onAccepted: portal.store.openConfirmedLocalItem(itemId)
        onClosed: { itemId = ""; fileName = ""; targetPath = "" }
    }

    AttachmentPreviewDialog {
        id: previewDialog
        objectName: "deskPreviewDialog"
        title: "暂存内容预览"
        closePolicy: Popup.CloseOnEscape
    }

    Dialog {
        id: textDialog
        property string requestToken: ""
        property string submittedText: ""
        property string saveError: ""
        title: "添加文本或链接"
        anchors.centerIn: parent
        width: Math.min(520, portal.width - 48)
        modal: true
        onOpened: inputText.forceActiveFocus()
        contentItem: ColumnLayout {
            ScrollView {
                Layout.fillWidth: true
                implicitHeight: 210
                TextArea {
                    id: inputText
                    objectName: "deskNewText"
                    placeholderText: "输入内容，由本机暂存服务确认保存；不会自动发送给模型。"
                    wrapMode: TextEdit.Wrap
                    selectByMouse: true
                    readOnly: textDialog.requestToken !== ""
                    Accessible.name: "待暂存文本"
                }
            }
            Label {
                objectName: "deskTextSaveError"
                Layout.fillWidth: true
                visible: textDialog.saveError.length > 0
                text: textDialog.saveError
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.AlertMessage
            }
        }
        footer: DialogButtonBox {
            Button {
                text: "保存"
                enabled: inputText.text.length > 0 && textDialog.requestToken === "" && !portal.store.portalBusy
                onClicked: {
                    textDialog.saveError = ""
                    textDialog.submittedText = inputText.text
                    textDialog.requestToken = portal.requestPrefix + ":text:" + (++portal.submissionSerial)
                    portal.store.addAttachments([{ name: "", mime: "text/plain", text: inputText.text }], textDialog.requestToken)
                }
            }
            Button {
                text: qsTr("分词预览")
                onClicked: { if (portal.store.segmentText(inputText.text)) textDialog.close() }
            }
            Button { text: "取消"; onClicked: textDialog.close() }
        }
        onClosed: requestToken = "" // A late acknowledgment must not consume a reopened draft.
    }

    Dialog {
        id: resultDialog
        property string requestToken: ""
        property string submittedText: ""
        property string saveError: ""
        anchors.centerIn: parent
        width: Math.min(580, portal.width - 48)
        modal: true
        contentItem: ColumnLayout {
            ScrollView {
                Layout.fillWidth: true
                implicitHeight: 290
                TextArea {
                    id: resultText
                    readOnly: true
                    selectByMouse: true
                    selectByKeyboard: true
                    persistentSelection: true
                    wrapMode: TextEdit.Wrap
                    textFormat: TextEdit.PlainText
                    Accessible.name: "本地处理结果"
                    placeholderText: "没有匹配的内容；原文已保留。"
                }
            }
            Label {
                Layout.fillWidth: true
                visible: resultDialog.saveError.length > 0
                text: resultDialog.saveError
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.AlertMessage
            }
        }
        footer: DialogButtonBox {
            Button {
                text: resultText.selectionStart !== resultText.selectionEnd ? qsTr("复制选文") : qsTr("复制结果")
                enabled: resultText.text.length > 0
                onClicked: {
                    if (resultText.selectionStart !== resultText.selectionEnd)
                        resultText.copy()
                    else
                        portal.platform.copyText(resultText.text)
                }
            }
            Button {
                text: "保存到暂存区"
                enabled: resultText.text.length > 0 && resultDialog.requestToken === "" && !portal.store.portalBusy
                onClicked: {
                    resultDialog.saveError = ""
                    resultDialog.submittedText = resultText.text
                    resultDialog.requestToken = portal.requestPrefix + ":result:" + (++portal.submissionSerial)
                    portal.store.addAttachments([{ text: resultText.text }], resultDialog.requestToken)
                }
            }
            Button { text: "关闭"; onClicked: resultDialog.close() }
        }
        onClosed: requestToken = ""
    }
}
