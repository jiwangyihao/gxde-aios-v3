import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import "ChatColors.js" as Colors

Frame {
    id: root
    required property var draft
    required property var extensions
    property var session: null
    property bool connected: false
    property string workspacePath: ""
    signal createRequested()
    padding: 12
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
        color: root.palette.base
        border.color: input.activeFocus ? root.palette.highlight : root.palette.mid
        radius: 10
    }
    ColumnLayout {
        id: composerContent
        anchors.fill: parent
        spacing: 8
        Flickable {
            Layout.fillWidth: true; Layout.preferredHeight: Math.min(158, chipFlow.implicitHeight)
            visible: root.draft.attachments.length > 0; clip: true
            contentWidth: width; contentHeight: chipFlow.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { id: chipScroll }
            Flow {
                id: chipFlow; width: parent.width - (chipScroll.visible ? chipScroll.width : 0); spacing: 6
                Repeater {
                    model: root.draft.attachments
                    delegate: ChatAttachmentChip {
                        required property var modelData
                        required property int index
                        item: modelData; itemIndex: index; draft: root.draft
                        maximumWidth: chipFlow.width
                        onPreviewRequested: item => preview.openFor(item)
                    }
                }
            }
        }
        ScrollView {
            id: inputScroll
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(180, Math.max(76, input.implicitHeight))
            clip: true
            TextArea {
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
                Accessible.name: qsTr("消息草稿")
                onTextChanged: {
                    if (root.draft.text !== text)
                        root.draft.text = text
                }
                Keys.onPressed: event => {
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
        Flow {
            Accessible.description: qsTr("只有明确发送才会把草稿交给所选会话的模型。")
            Layout.fillWidth: true
            spacing: 6
            ToolButton {
                objectName: "addChatAttachment"
                text: qsTr("添加文件")
                onClicked: filePicker.open(root.Window.window, root.workspacePath, root.draft)
            }
            ToolButton {
                text: qsTr("粘贴")
                onClicked: mimeDrop.paste()
                ToolTip.visible: hovered
                ToolTip.text: qsTr("保留剪贴板中的原始图片、文件或文字")
            }
            ComboBox {
                visible: !!root.session
                enabled: !!root.session && root.session.ready && !root.draft.submitting
                model: [{label: qsTr("排队发送"), value: "queue"}, {label: qsTr("引导当前任务"), value: "steer"}]
                textRole: "label"
                currentIndex: root.session && root.session.mode === "steer" ? 1 : 0
                onActivated: index => root.session.mode = model[index].value
                Accessible.name: qsTr("发送模式")
            }
            Label {
                visible: root.width > 620
                text: qsTr("Ctrl+Enter 发送 · Enter 换行")
                opacity: 0.6
                font.pixelSize: 11
            }
            Button {
                objectName: "stopGeneration"
                visible: !!root.session && (root.session.running || root.session.cancellationPending)
                enabled: !!root.session && root.session.ready && !root.session.cancellationPending
                text: root.session && root.session.cancellationPending ? qsTr("正在确认停止…") : qsTr("停止")
                onClicked: root.session.cancel()
            }
            Button {
                id: sendButton
                objectName: "sendMessage"
                text: root.draft.submitting ? qsTr("发送中…")
                      : !root.session ? qsTr("创建会话")
                      : root.session.running && root.session.mode === "queue" ? qsTr("加入队列") : qsTr("发送")
                highlighted: true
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
        Label {
            Layout.fillWidth: true; visible: root.draft.attachments.length > 0
            text: root.draft.attachments.every(item => item.deliveryMode === "image")
                  ? qsTr("目前仅保存在本机。点击发送，才会把原件（可能含元数据）和文字交给当前会话的模型。")
                  : qsTr("目前仅保存在本机。点击发送才会向当前会话提交：图片按原件发送；普通文件按各项标注发送正文或引用。只有单独授权的文件才上传原件。")
            textFormat: Text.PlainText; wrapMode: Text.Wrap; font.pixelSize: 12
        }
        Label {
            Layout.fillWidth: true
            visible: root.draft.submitting || !root.connected
                     || (root.session && (!root.session.ready || root.session.cancellationPending))
            text: root.draft.submitting ? qsTr("正在提交到所选会话；主机接收入队不等于模型已收到原件。")
                  : !root.connected ? qsTr("当前未连接。你可以继续编辑草稿，恢复连接后手动发送。")
                  : root.session && root.session.cancellationPending ? qsTr("正在等待主机确认停止请求；草稿已保留，确认后可手动发送下一条消息。")
                  : qsTr("正在同步会话，暂不能发送。")
            wrapMode: Text.Wrap
            opacity: 0.7
            font.pixelSize: 12
        }
        Label {
            Layout.fillWidth: true
            visible: root.draft.error.length > 0
            text: root.draft.error
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Colors.errorInk(root.palette)
        }
        Repeater {
            model: root.draft.recoverable
            delegate: Button {
                required property var modelData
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
    AttachmentPreviewDialog { id: preview; title: qsTr("草稿附件预览") }
    ChatFilePicker {
        id: filePicker
        onFilesPicked: (owner, files) => owner.appendAttachments(files)
    }
}
