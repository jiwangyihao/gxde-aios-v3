import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "ChatColors.js" as Colors

SurfaceCard {
    id: root
    required property var draft
    required property var extensions
    property var session: null
    property bool connected: false
    property string workspacePath: ""
    signal createRequested()
    objectName: "chatComposerCard"
    padding: Metrics.spaceXL
    cornerRadius: 20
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
        color: GX.GxdePalette.window
        border.color: input.activeFocus ? GX.GxdePalette.highlight : GX.GxdePalette.frameBorder
        border.width: input.activeFocus ? Metrics.focusWidth : 1
        radius: root.cornerRadius
    }
    ColumnLayout {
        id: composerContent
        anchors.fill: parent
        spacing: Metrics.spaceM
        Flickable {
            Layout.fillWidth: true; Layout.preferredHeight: Math.min(158, chipFlow.implicitHeight)
            visible: root.draft.attachments.length > 0; clip: true
            contentWidth: width; contentHeight: chipFlow.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: GX.ScrollBar { id: chipScroll }
            Flow {
                id: chipFlow; width: parent.width - (chipScroll.visible ? chipScroll.width : 0); spacing: Metrics.spaceS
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
        ScrollView {
            id: inputScroll
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(180, Math.max(76, input.implicitHeight))
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            GX.TextArea {
                id: input
                objectName: "chatInput"
                text: root.draft.text
                placeholderText: root.session ? qsTr("输入消息，或拖入文件 / 粘贴图片…")
                                              : qsTr("先写下想法；连接后创建会话再发送…")
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                selectByKeyboard: true
                persistentSelection: true
                background: null
                padding: Metrics.spaceXS
                color: GX.GxdePalette.text
                placeholderTextColor: GX.GxdePalette.textDisabled
                font.pixelSize: Metrics.bodySize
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
        GridLayout {
            Accessible.description: qsTr("点击发送后，才会将草稿发送给当前会话的模型。")
            Layout.fillWidth: true
            columns: root.availableWidth < 440 ? 1 : 2
            columnSpacing: Metrics.spaceL
            rowSpacing: Metrics.spaceM
            RowLayout {
                Layout.fillWidth: true
                spacing: Metrics.spaceS
                ActionIconButton {
                    objectName: "addChatAttachment"
                    glyph: "attach"
                    text: qsTr("添加文件")
                    onClicked: filePicker.open(root.Window.window, root.workspacePath, root.draft)
                }
                ActionIconButton {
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
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: Metrics.spaceS
                GX.Button {
                    objectName: "stopGeneration"
                    visible: !!root.session && (root.session.running || root.session.cancellationPending)
                    enabled: !!root.session && root.session.ready && !root.session.cancellationPending
                    text: root.session && root.session.cancellationPending ? qsTr("正在停止…") : qsTr("停止")
                    onClicked: root.session.cancel()
                }
                GX.Button {
                    id: sendButton
                    objectName: "sendMessage"
                    highlighted: true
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
        }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("Ctrl+Enter 发送 · Enter 换行")
            color: GX.GxdePalette.textDisabled
            font.pixelSize: Metrics.captionSize
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true; visible: root.draft.attachments.length > 0
            text: root.draft.attachments.every(item => item.deliveryMode === "image")
                  ? qsTr("图片和文字暂存在本机。点击发送后，会将图片原件（可能含元数据）和文字发送给当前会话的模型。")
                  : qsTr("附件暂存在本机。发送时，图片使用原件；其他文件按各项说明发送正文或摘要。只有单独勾选授权的文件才会上传原件。")
            textFormat: Text.PlainText; wrapMode: Text.Wrap; font.pixelSize: Metrics.smallSize
            color: GX.GxdePalette.textDisabled
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.draft.submitting || !root.connected
                     || (root.session && (!root.session.ready || root.session.cancellationPending))
            text: root.draft.submitting ? qsTr("正在提交，请稍候。草稿会保留到主机确认。")
                  : !root.connected ? qsTr("尚未连接。你可以继续编辑草稿，连接后再发送。")
                  : root.session && root.session.cancellationPending ? qsTr("正在等待主机确认停止。草稿已保留，停止后可发送下一条消息。")
                  : qsTr("正在同步会话，请稍候再发送。")
            wrapMode: Text.Wrap
            color: GX.GxdePalette.textDisabled
            font.pixelSize: Metrics.smallSize
        }
        GX.Label {
            Layout.fillWidth: true
            visible: root.draft.error.length > 0
            text: root.draft.error
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Colors.errorInk(GX.GxdePalette)
        }
        Repeater {
            model: root.draft.recoverable
            delegate: GX.Button {
                required property var modelData
                objectName: "restoreChatSubmission_" + modelData.id
                text: qsTr("将图文恢复到此草稿")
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
        transientParent: root.Window.window
        title: qsTr("草稿附件预览")
        property Item opener: null
        onClosed: {
            const owner = root.Window.window
            const target = opener && opener.visible && opener.enabled && opener.Window.window === owner ? opener : input
            opener = null
            if (owner && owner.visible && target.visible && target.enabled) {
                owner.requestActivate()
                target.forceActiveFocus(Qt.BacktabFocusReason)
            }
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
