import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import GxdeKit 1.0 as GX
import "ChatColors.js" as Colors

GX.Card {
    id: root
    required property var draft
    required property var extensions
    property var session: null
    property bool connected: false
    property string workspacePath: ""
    signal createRequested()
    objectName: "chatComposerCard"
    padding: GX.Theme.spaceL
    implicitHeight: composerContent.implicitHeight + topPadding + bottomPadding
    property alias editor: input

    function insertText(value) {
        const start = input.selectionStart
        if (start !== input.selectionEnd)
            input.remove(start, input.selectionEnd)
        input.insert(start, value)
        input.cursorPosition = start + value.length
    }

    function insert(text, attachments) {
        if (text && text.length)
            insertText(text)
        draft.appendAttachments(attachments)
        input.forceActiveFocus()
    }
    function receive(items) {
        let files = []
        for (const item of items) {
            if (typeof item.text === "string" && (!item.mime || item.mime === "text/plain"))
                insertText(item.text)
            else
                files.push(item)
        }
        draft.appendAttachments(files)
    }

    background: Rectangle {
        color: GX.Theme.raised(root.palette)
        border.color: input.activeFocus ? GX.Theme.accent(root.palette) : GX.Theme.line(root.palette)
        radius: GX.Theme.radiusL
    }
    ColumnLayout {
        id: composerContent
        anchors.fill: parent
        spacing: GX.Theme.spaceM
        Flickable {
            Layout.fillWidth: true; Layout.preferredHeight: Math.min(158, chipFlow.implicitHeight)
            visible: root.draft.attachments.length > 0; clip: true
            contentWidth: width; contentHeight: chipFlow.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: GX.ScrollBar { id: chipScroll }
            Flow {
                id: chipFlow; width: parent.width - (chipScroll.visible ? chipScroll.width : 0); spacing: GX.Theme.spaceS
                Repeater {
                    model: root.draft.attachments
                    delegate: ChatAttachmentChip {
                        required property var modelData
                        required property int index
                        item: modelData; itemIndex: index; draft: root.draft
                        maximumWidth: chipFlow.width
                        focusReturn: input
                        onPreviewRequested: (item, opener) => {
                            preview.opener = opener
                            preview.openFor(item)
                        }
                    }
                }
            }
        }
        GX.ScrollView {
            id: inputScroll
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(180, Math.max(76, input.implicitHeight))
            clip: true
            GX.TextArea {
                id: input
                objectName: "chatInput"
                text: root.draft.text
                placeholderText: root.session ? qsTr("输入消息，或拖入文件 / 粘贴图片…")
                                              : qsTr("先写下想法；连接后创建会话再发送…")
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                persistentSelection: true
                background: null
                padding: GX.Theme.spaceXS
                color: GX.Theme.ink(root.palette)
                placeholderTextColor: GX.Theme.muted(root.palette)
                font.pixelSize: GX.Theme.bodySize
                Accessible.name: qsTr("消息草稿")
                onTextChanged: {
                    if (root.draft.text !== text)
                        root.draft.text = text
                }
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
                        const back = event.key === Qt.Key_Backtab || !!(event.modifiers & Qt.ShiftModifier)
                        const target = input.nextItemInFocusChain(!back)
                        if (target && target !== input) {
                            target.forceActiveFocus(back ? Qt.BacktabFocusReason : Qt.TabFocusReason)
                            event.accepted = true
                            return
                        }
                    }
                    if (event.matches(StandardKey.Paste)) {
                        mimeDrop.paste()
                        event.accepted = true
                    } else if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
                               && (event.modifiers & Qt.ControlModifier) && !input.inputMethodComposing) {
                        if (sendButton.enabled)
                            sendButton.clicked()
                        event.accepted = true
                    }
                }
            }
        }
        ExtensionSlot {
            Layout.fillWidth: true
            host: root.extensions
            slotName: "composer"
            sessionId: root.session ? root.session.sessionId : ""
        }
        RowLayout {
            Accessible.description: qsTr("只有明确发送才会把草稿交给所选会话的模型。")
            Layout.fillWidth: true
            spacing: GX.Theme.spaceS
            GX.IconButton {
                objectName: "addChatAttachment"
                glyph: "attach"
                text: qsTr("添加文件")
                onClicked: filePicker.open(root.Window.window, root.workspacePath, root.draft)
            }
            GX.IconButton {
                objectName: "pasteChatAttachment"
                glyph: "paste"
                text: qsTr("粘贴")
                Accessible.description: qsTr("保留剪贴板中的原始图片、文件或文字")
                onClicked: { mimeDrop.paste(); input.forceActiveFocus(Qt.OtherFocusReason) }
            }
            GX.ComboBox {
                objectName: "chatSendMode"
                Layout.preferredWidth: 142
                Layout.minimumWidth: 112
                visible: !!root.session
                enabled: !!root.session && root.session.ready && !root.draft.submitting
                model: [{label: qsTr("排队发送"), value: "queue"}, {label: qsTr("引导当前任务"), value: "steer"}]
                textRole: "label"
                currentIndex: root.session && root.session.mode === "steer" ? 1 : 0
                onActivated: index => root.session.mode = model[index].value
                Accessible.name: qsTr("发送模式")
            }
            Item { Layout.fillWidth: true }
            GX.Button {
                objectName: "stopGeneration"
                visible: !!root.session && (root.session.running || root.session.cancellationPending)
                enabled: !!root.session && root.session.ready && !root.session.cancellationPending
                text: root.session && root.session.cancellationPending ? qsTr("正在确认停止…") : qsTr("停止")
                onClicked: root.session.cancel()
            }
            GX.PrimaryButton {
                id: sendButton
                objectName: "sendMessage"
                text: root.draft.submitting ? qsTr("发送中…")
                      : !root.session ? qsTr("创建会话")
                      : root.session.running && root.session.mode === "queue" ? qsTr("加入队列") : qsTr("发送")
                Accessible.description: qsTr("Ctrl+Enter 发送；Enter 换行。输入法组字时不会发送。")
                enabled: root.connected && !root.draft.submitting && root.draft.hasContent
                         && (!root.session || (root.session.ready && !root.session.cancellationPending))
                onClicked: {
                    if (root.session)
                        root.draft.submit()
                    else
                        root.createRequested()
                }
            }
        }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("Ctrl+Enter 发送 · Enter 换行")
            color: GX.Theme.muted(root.palette)
            font.pixelSize: GX.Theme.captionSize
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true; visible: root.draft.attachments.length > 0
            text: root.draft.attachments.every(item => item.deliveryMode === "image")
                  ? qsTr("目前仅保存在本机。点击发送，才会把原件（可能含元数据）和文字交给当前会话的模型。")
                  : qsTr("目前仅保存在本机。点击发送才会向当前会话提交：图片按原件发送；普通文件按各项标注发送正文或引用。只有单独授权的文件才上传原件。")
            textFormat: Text.PlainText; wrapMode: Text.Wrap; font.pixelSize: GX.Theme.smallSize
            color: GX.Theme.muted(root.palette)
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.draft.submitting || !root.connected
                     || (root.session && (!root.session.ready || root.session.cancellationPending))
            text: root.draft.submitting ? qsTr("正在提交到所选会话；主机接收入队不等于模型已收到原件。")
                  : !root.connected ? qsTr("当前未连接。你可以继续编辑草稿，恢复连接后手动发送。")
                  : root.session && root.session.cancellationPending ? qsTr("正在等待主机确认停止请求；草稿已保留，确认后可手动发送下一条消息。")
                  : qsTr("正在同步会话，暂不能发送。")
            wrapMode: Text.Wrap
            color: GX.Theme.muted(root.palette)
            font.pixelSize: GX.Theme.smallSize
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.draft.error.length > 0
            text: root.draft.error
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Colors.errorInk(root.palette)
        }
        Repeater {
            model: root.draft.recoverable
            delegate: GX.Button {
                required property var modelData
                objectName: "restoreChatSubmission_" + modelData.id
                text: qsTr("将失败的图文恢复到此草稿")
                Accessible.description: modelData.reason
                onClicked: root.draft.restoreSubmission(modelData.id)
            }
        }
    }
    AttachmentDrop {
        id: mimeDrop
        anchors.fill: parent
        onReceived: items => root.receive(items)
        onRejected: reason => root.draft.error = reason
    }
    AttachmentPreviewDialog {
        id: preview
        objectName: "chatAttachmentPreview"
        title: qsTr("草稿附件预览")
        property Item opener: null
        onClosed: {
            const owner = root.Window.window
            const target = opener && opener.visible && opener.enabled && opener.Window.window === owner ? opener : input
            opener = null
            if (owner && owner.active && target.visible && target.enabled)
                target.forceActiveFocus(Qt.BacktabFocusReason)
        }
    }
    ChatFilePicker {
        id: filePicker
        onFilesPicked: (owner, files) => {
            owner.appendAttachments(files)
            if (owner === root.draft) input.forceActiveFocus(Qt.OtherFocusReason)
        }
    }
}
