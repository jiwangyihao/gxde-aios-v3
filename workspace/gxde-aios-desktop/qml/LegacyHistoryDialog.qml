import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    objectName: "legacyHistoryDialog"
    required property var archive
    required property Window ownerWindow
    readonly property var selectedConversation: archive.currentConversation >= 0
                                                ? archive.conversations[archive.currentConversation] : null

    function conversationName(conversation) {
        return conversation.kind === "Code"
                ? qsTr("代码：") + conversation.workspace + "：" + conversation.title
                : qsTr("聊天：") + conversation.title
    }

    function scrollMessages(event) {
        if (event.modifiers !== Qt.NoModifier)
            return
        let distance = 0
        switch (event.key) {
        case Qt.Key_Up: distance = -40; break
        case Qt.Key_Down: distance = 40; break
        case Qt.Key_PageUp: distance = -Math.max(40, transcript.height * 0.9); break
        case Qt.Key_PageDown: distance = Math.max(40, transcript.height * 0.9); break
        case Qt.Key_Home:
            transcript.cancelFlick()
            transcript.positionViewAtBeginning()
            event.accepted = true
            return
        case Qt.Key_End:
            // Materialize the last variable-height row before aligning its bottom.
            transcript.cancelFlick()
            if (transcript.count) {
                transcript.positionViewAtIndex(transcript.count - 1, ListView.End)
                transcript.forceLayout()
            }
            transcript.positionViewAtEnd()
            event.accepted = true
            return
        default: return
        }
        transcript.cancelFlick()
        transcript.contentY = Math.max(transcript.originY,
                                      Math.min(transcript.contentY + distance,
                                               transcript.originY + Math.max(0, transcript.contentHeight - transcript.height)))
        event.accepted = true
    }

    component ChoiceList: ListView {
        id: choices
        signal activated(int row)
        required property int selectedRow
        function keepChoiceVisible() {
            const row = activeFocus ? currentIndex : selectedRow
            if (row < 0 || row >= count) return
            forceLayout()
            positionViewAtIndex(row, ListView.Contain)
        }
        // A divider drag rewraps digest/title delegates without changing the selection.
        onWidthChanged: Qt.callLater(keepChoiceVisible)
        onHeightChanged: Qt.callLater(keepChoiceVisible)
        clip: true
        spacing: Metrics.spaceXS
        boundsBehavior: Flickable.StopAtBounds
        activeFocusOnTab: true
        keyNavigationEnabled: true
        keyNavigationWraps: false
        Accessible.role: Accessible.List
        ScrollBar.vertical: GX.ScrollBar {
            objectName: choices.objectName + "ScrollBar"
            Accessible.name: choices.Accessible.name + qsTr("滚动条")
        }
        Keys.onPressed: event => {
            if (event.modifiers !== Qt.NoModifier || count === 0)
                return
            switch (event.key) {
            case Qt.Key_Return:
            case Qt.Key_Enter:
            case Qt.Key_Space:
                if (currentIndex >= 0)
                    activated(currentIndex)
                break
            case Qt.Key_Home: currentIndex = 0; break
            case Qt.Key_End: currentIndex = count - 1; break
            case Qt.Key_PageUp:
            case Qt.Key_PageDown: {
                const page = Math.max(1, Math.floor(height / (currentItem ? Math.max(1, currentItem.height) : 48)))
                currentIndex = Math.max(0, Math.min(count - 1,
                                                  currentIndex + (event.key === Qt.Key_PageUp ? -page : page)))
                break
            }
            default: return
            }
            if (currentIndex >= 0)
                positionViewAtIndex(currentIndex, ListView.Contain)
            event.accepted = true
        }
    }

    transientParent: ownerWindow
    modality: Qt.WindowModal
    title: qsTr("旧版聊天归档")
    frameWidth: Math.max(520, Math.min(1120, ownerWindow.width - 2 * shadowRadius - 24))
    frameHeight: Math.max(400, Math.min(780, ownerWindow.height - 2 * shadowRadius - 24))
    contentPadding: Metrics.spaceL
    standardButtons: DialogButtonBox.Close
    onOpened: {
        archive.refresh()
        const button = standardButton(DialogButtonBox.Close)
        button.objectName = "closeLegacyHistory"
        button.text = qsTr("关闭归档")
        button.forceActiveFocus(Qt.PopupFocusReason)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceM
        Accessible.role: Accessible.Dialog
        Accessible.name: dialog.title

        GX.Label {
            Layout.fillWidth: true
            text: qsTr("只读本机历史：工具、系统记录、待审批与差异仅显示文本，不执行、不授权、不重发。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        RowLayout {
            Layout.fillWidth: true
            GX.Button {
                highlighted: true
                objectName: "importLegacyHistory"
                text: qsTr("导入旧 chat.json")
                Accessible.name: text
                enabled: !dialog.archive.busy
                onClicked: if (!dialog.archive.busy) dialog.archive.chooseImport(dialog)
            }
            GX.Button {
                objectName: "restoreLegacyHistory"
                text: qsTr("恢复到新文件")
                Accessible.name: text
                Accessible.description: qsTr("恢复所选归档的原始字节；只能保存到新文件，不覆盖已有文件。")
                enabled: !dialog.archive.busy && dialog.archive.archiveId.length > 0
                onClicked: if (!dialog.archive.busy && dialog.archive.archiveId.length > 0) dialog.archive.chooseRestore(dialog)
            }
            GX.Button {
                objectName: "refreshLegacyHistory"
                text: qsTr("刷新归档")
                Accessible.name: text
                enabled: !dialog.archive.busy
                onClicked: if (!dialog.archive.busy) dialog.archive.refresh()
            }
            Item { Layout.fillWidth: true }
        }

        SplitView {
            id: panes
            objectName: "legacyHistoryPanes"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 186
            orientation: Qt.Horizontal

            SplitView {
                id: navigation
                objectName: "legacyHistoryNavigation"
                orientation: Qt.Vertical
                SplitView.minimumWidth: 190
                SplitView.preferredWidth: Math.min(290, panes.width * 0.32)
                SplitView.maximumWidth: Math.max(190, panes.width - 280)

                ColumnLayout {
                    spacing: Metrics.spaceXS
                    SplitView.minimumHeight: 80
                    SplitView.preferredHeight: Math.max(100, navigation.height * 0.35)
                    SplitView.maximumHeight: Math.max(80, navigation.height - 106)
                    GX.Label {
                        text: qsTr("本机归档（%1）").arg(archives.count)
                        font.bold: true
                        textFormat: Text.PlainText
                    }
                    GX.Frame {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        padding: 2
                        contentItem: ChoiceList {
                            id: archives
                            objectName: "legacyHistoryArchives"
                            Accessible.name: qsTr("本机归档列表")
                            Accessible.description: qsTr("上下键选择；回车或空格打开归档。")
                            enabled: !dialog.archive.busy
                            model: dialog.archive.archives
                            selectedRow: dialog.archive.archives.indexOf(dialog.archive.archiveId)
                            KeyNavigation.tab: conversations
                            onActivated: row => dialog.archive.openArchive(dialog.archive.archives[row])
                            delegate: GX.ItemDelegate {
                                id: archiveRow
                                required property int index
                                required property string modelData
                                width: archives.width - archives.ScrollBar.vertical.width
                                highlighted: modelData === dialog.archive.archiveId
                                             || (archives.activeFocus && ListView.isCurrentItem)
                                Accessible.name: qsTr("打开归档：%1").arg(modelData)
                                Accessible.selected: modelData === dialog.archive.archiveId
                                contentItem: GX.Label {
                                    text: archiveRow.modelData
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WrapAnywhere
                                    font.family: "monospace"
                                    font.bold: archiveRow.modelData === dialog.archive.archiveId
                                }
                                onClicked: {
                                    archives.currentIndex = index
                                    archives.forceActiveFocus(Qt.MouseFocusReason)
                                    archives.activated(index)
                                }
                            }
                            GX.Label {
                                // Keep empty states in the viewport, not Flickable.contentItem.
                                parent: archives
                                anchors.fill: parent
                                anchors.margins: Metrics.spaceM
                                visible: archives.count === 0
                                text: dialog.archive.busy ? qsTr("正在处理本机归档…")
                                      : dialog.archive.failed ? qsTr("尚无可显示的归档，请查看下方状态。")
                                      : qsTr("暂无本机归档。请导入旧 chat.json。")
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                            }
                        }
                    }
                }

                ColumnLayout {
                    spacing: Metrics.spaceXS
                    SplitView.minimumHeight: 100
                    SplitView.fillHeight: true
                    GX.Label {
                        text: qsTr("历史会话（%1）").arg(conversations.count)
                        textFormat: Text.PlainText
                        font.bold: true
                    }
                    GX.Frame {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        padding: 2
                        contentItem: ChoiceList {
                            id: conversations
                            objectName: "legacyHistoryConversations"
                            Accessible.name: qsTr("Chat 与 Code 工作区历史会话")
                            Accessible.description: qsTr("保留归档中的会话顺序；上下键选择，回车或空格查看。")
                            enabled: !dialog.archive.busy
                            model: dialog.archive.conversations
                            selectedRow: dialog.archive.currentConversation
                            KeyNavigation.tab: transcript
                            onActivated: row => dialog.archive.selectConversation(row)
                            delegate: GX.ItemDelegate {
                                id: conversationRow
                                required property int index
                                required property var modelData
                                readonly property bool startsGroup: index === 0
                                    || dialog.archive.conversations[index - 1].kind !== modelData.kind
                                    || dialog.archive.conversations[index - 1].workspace !== modelData.workspace
                                width: conversations.width - conversations.ScrollBar.vertical.width
                                highlighted: index === dialog.archive.currentConversation
                                             || (conversations.activeFocus && ListView.isCurrentItem)
                                Accessible.name: dialog.conversationName(modelData)
                                Accessible.description: qsTr("原始会话序号：%1；旧 ID：%2").arg(index + 1).arg(modelData.id)
                                Accessible.selected: index === dialog.archive.currentConversation
                                contentItem: ColumnLayout {
                                    spacing: Metrics.spaceXS
                                    GX.Label {
                                        Layout.fillWidth: true
                                        visible: conversationRow.startsGroup
                                        text: conversationRow.modelData.kind === "Code"
                                              ? qsTr("代码：%1").arg(conversationRow.modelData.workspace) : qsTr("聊天")
                                        textFormat: Text.PlainText
                                        wrapMode: Text.WrapAnywhere
                                        font.bold: true
                                    }
                                    GX.Label {
                                        Layout.fillWidth: true
                                        text: conversationRow.modelData.title.length > 0
                                              ? conversationRow.modelData.title : qsTr("（无标题）")
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                        font.bold: conversationRow.index === dialog.archive.currentConversation
                                    }
                                    GX.Label {
                                        Layout.fillWidth: true
                                        text: qsTr("旧 ID：%1").arg(conversationRow.modelData.id)
                                        textFormat: Text.PlainText
                                        wrapMode: Text.WrapAnywhere
                                    }
                                }
                                onClicked: {
                                    conversations.currentIndex = index
                                    conversations.forceActiveFocus(Qt.MouseFocusReason)
                                    conversations.activated(index)
                                }
                            }
                            GX.Label {
                                parent: conversations
                                anchors.fill: parent
                                anchors.margins: Metrics.spaceM
                                visible: conversations.count === 0
                                text: dialog.archive.busy ? qsTr("正在处理本机归档…")
                                      : dialog.archive.archiveId.length === 0 ? qsTr("请先打开一份归档。")
                                      : dialog.archive.failed ? qsTr("没有可显示的会话，请查看下方状态。")
                                      : qsTr("此归档没有 Chat 或 Code 会话。")
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                            }
                        }
                    }
                }
            }

            ColumnLayout {
                spacing: Metrics.spaceXS
                SplitView.minimumWidth: 280
                SplitView.fillWidth: true
                GX.Label {
                    objectName: "legacyHistoryConversationTitle"
                    Layout.fillWidth: true
                    text: dialog.selectedConversation ? qsTr("正在查看：%1").arg(dialog.conversationName(dialog.selectedConversation))
                                                       : qsTr("历史消息")
                    Accessible.name: text
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    font.bold: true
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("共 %1 条 · 按原始顺序 · 历史详情仅为文本").arg(transcript.count)
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
                GX.Frame {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    padding: 2
                    contentItem: ListView {
                        id: transcript
                        objectName: "legacyHistoryTranscript"
                        Accessible.role: Accessible.List
                        Accessible.name: qsTr("历史消息列表（按原始顺序）")
                        Accessible.description: qsTr("上下键滚动，Page Up / Page Down 翻页，Home / End 跳到开头或结尾。正文与详情均为只读文本。")
                        model: dialog.archive.messages
                        clip: true
                        spacing: Metrics.spaceM
                        boundsBehavior: Flickable.StopAtBounds
                        activeFocusOnTab: true
                        keyNavigationEnabled: false
                        onModelChanged: positionViewAtBeginning()
                        Keys.onPressed: event => dialog.scrollMessages(event)
                        function textOnPage(field) {
                            if (!field.visible || !field.enabled || !field.length) return false
                            const r = field.mapToItem(transcript, 0, 0, field.width, field.height)
                            return r.width > 0 && r.height > 0 && r.x < width && r.x + r.width > 0
                                && r.y < height && r.y + r.height > 0
                        }
                        function leaveReader(target, reason) {
                            // ListView is a focus scope. Re-enter the list, not its old text field.
                            const field = dialog.activeFocusItem
                            if (field instanceof GX.TextArea) field.focus = false
                            target.forceActiveFocus(reason)
                        }
                        function tabOnPage(event, fromRow, includeBody) {
                            if (event.modifiers !== Qt.NoModifier) { event.accepted = false; return }
                            const x = contentX + width / 2
                            let top = indexAt(x, contentY)
                            if (top < 0) top = indexAt(x, contentY + spacing) // Top edge between rows.
                            if (top >= 0) {
                                for (let i = Math.max(top, fromRow); i < count; ++i) {
                                    const row = itemAtIndex(i)
                                    if (!row || row.y >= contentY + height) break
                                    if ((i > fromRow || includeBody) && textOnPage(row.body)) {
                                        row.body.forceActiveFocus(Qt.TabFocusReason)
                                        return
                                    }
                                    if (textOnPage(row.details)) {
                                        row.details.forceActiveFocus(Qt.TabFocusReason)
                                        return
                                    }
                                }
                            }
                            leaveReader(statusText, Qt.TabFocusReason)
                        }
                        Keys.onTabPressed: event => tabOnPage(event, 0, true)
                        ScrollBar.vertical: GX.ScrollBar {
                            objectName: "legacyHistoryTranscriptScrollBar"
                            Accessible.name: qsTr("历史消息滚动条")
                        }
                        delegate: GX.Pane {
                            id: messageRow
                            required property int index
                            required property var modelData
                            readonly property alias body: bodyText
                            readonly property alias details: detailText
                            readonly property string messageName: qsTr("历史消息：%1：%2").arg(index + 1).arg(modelData.role)
                            objectName: "legacyHistoryMessage" + (index + 1)
                            width: transcript.width - transcript.ScrollBar.vertical.width
                            padding: Metrics.spaceM
                            Accessible.role: Accessible.ListItem
                            Accessible.name: messageName
                            contentItem: ColumnLayout {
                                spacing: Metrics.spaceS
                                GX.Label {
                                    Layout.fillWidth: true
                                    text: qsTr("%1 · %2").arg(messageRow.index + 1).arg(messageRow.modelData.role)
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WrapAnywhere
                                    font.bold: true
                                }
                                GX.TextArea {
                                    id: bodyText
                                    objectName: "legacyHistoryContent" + (messageRow.index + 1)
                                    Layout.fillWidth: true
                                    Accessible.name: qsTr("历史正文：%1：%2").arg(messageRow.index + 1).arg(messageRow.modelData.role)
                                    text: messageRow.modelData.content
                                    textFormat: TextEdit.PlainText
                                    readOnly: true
                                    Accessible.readOnly: true
                                    Accessible.editable: false
                                    selectByMouse: true
                                    persistentSelection: true
                                    activeFocusOnTab: true
                                    Keys.onTabPressed: event => transcript.tabOnPage(event, messageRow.index, false)
                                    Keys.onBacktabPressed: transcript.leaveReader(conversations, Qt.BacktabFocusReason)
                                    wrapMode: TextEdit.Wrap
                                    padding: 0
                                    background: null
                                    Keys.onPressed: event => dialog.scrollMessages(event)
                                }
                                GX.Label {
                                    Layout.fillWidth: true
                                    visible: messageRow.modelData.details.length > 0
                                    text: qsTr("历史详情（仅文本，不执行）")
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                }
                                GX.TextArea {
                                    id: detailText
                                    objectName: "legacyHistoryDetails" + (messageRow.index + 1)
                                    Layout.fillWidth: true
                                    visible: messageRow.modelData.details.length > 0
                                    Accessible.name: qsTr("历史详情：%1").arg(messageRow.index + 1)
                                    Accessible.description: qsTr("原始附加字段；工具、审批、差异和未知字段不会激活任何操作。")
                                    text: messageRow.modelData.details
                                    textFormat: TextEdit.PlainText
                                    readOnly: true
                                    Accessible.readOnly: true
                                    Accessible.editable: false
                                    selectByMouse: true
                                    persistentSelection: true
                                    activeFocusOnTab: true
                                    Keys.onTabPressed: event => transcript.tabOnPage(event, messageRow.index + 1, true)
                                    Keys.onBacktabPressed: {
                                        if (transcript.textOnPage(bodyText)) bodyText.forceActiveFocus(Qt.BacktabFocusReason)
                                        else transcript.leaveReader(conversations, Qt.BacktabFocusReason)
                                    }
                                    wrapMode: TextEdit.Wrap
                                    font.family: "monospace"
                                    padding: 0
                                    background: null
                                    Keys.onPressed: event => dialog.scrollMessages(event)
                                }
                            }
                        }
                        GX.Label {
                            parent: transcript
                            anchors.fill: parent
                            anchors.margins: Metrics.spaceL
                            visible: transcript.count === 0
                            text: dialog.archive.busy ? qsTr("正在处理本机归档…")
                                  : dialog.archive.archiveId.length === 0 ? qsTr("打开归档后，在左侧选择 Chat 或 Code 工作区会话。")
                                  : dialog.archive.currentConversation < 0 ? qsTr("请选择一个历史会话。")
                                  : dialog.archive.failed ? qsTr("没有可显示的消息，请查看下方状态。")
                                  : qsTr("此会话没有消息。")
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            GX.BusyIndicator {
                running: dialog.archive.busy
                visible: running
                implicitWidth: 24
                implicitHeight: 24
                Accessible.name: qsTr("正在处理本机归档")
            }
            GX.Label {
                text: dialog.archive.busy ? qsTr("处理中") : dialog.archive.failed ? qsTr("操作失败") : qsTr("状态")
                textFormat: Text.PlainText
                font.bold: dialog.archive.failed
            }
            ScrollView {
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(56, Math.max(28, statusText.implicitHeight))
                contentWidth: availableWidth
                clip: true
                ScrollBar.vertical: GX.ScrollBar { }
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                GX.TextArea {
                    id: statusText
                    objectName: "legacyHistoryStatus"
                    Accessible.name: qsTr("旧版聊天归档状态")
                    text: dialog.archive.status
                    textFormat: TextEdit.PlainText
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.Wrap
                    padding: 2
                    background: null
                }
            }
        }
    }

}
