import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "ChatColors.js" as Colors

SurfaceCard {
    id: root
    component ChoicePill: LiveComboBox {
        id: pill
        required property var formatRow
        property string prefix: ""
        property string fallback: ""
        property int widthLimit: 150
        Layout.minimumWidth: 30
        Layout.preferredWidth: Math.min(widthLimit, Math.max(36, caption.implicitWidth + leftPadding + rightPadding))
        Layout.maximumWidth: Layout.preferredWidth
        implicitHeight: Metrics.compactHeight
        leftPadding: 6; rightPadding: 17
        focusPolicy: Qt.StrongFocus
        hoverEnabled: true
        displayText: prefix + (currentIndex >= 0 ? formatRow(model[currentIndex]) : fallback)
        Accessible.description: displayText
        background: Rectangle {
            radius: Metrics.radiusL
            color: pill.hovered || pill.down ? Qt.rgba(0.5, 0.5, 0.5, 0.10) : "transparent"
            border.width: pill.visualFocus ? Metrics.focusWidth : 0
            border.color: GX.GxdePalette.highlight
        }
        contentItem: GX.Label {
            id: caption
            text: pill.displayText
            font.pixelSize: Metrics.smallSize
            color: GX.GxdePalette.text
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            textFormat: Text.PlainText
            Accessible.ignored: true
        }
        indicator: GX.Label {
            x: pill.width - width - 4; y: (pill.height - height) / 2
            text: "⌄"; color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.smallSize
            visible: pill.enabled
            Accessible.ignored: true
        }
        delegate: GX.ItemDelegate {
            required property var modelData
            required property int index
            width: pill.popup.availableWidth
            text: pill.formatRow(modelData)
            onPressed: pill.beginChoice(index)
            Accessible.name: text
            Accessible.role: Accessible.ListItem
            Accessible.selectable: enabled
            Accessible.selected: index === pill.currentIndex
            highlighted: index === pill.highlightedIndex
        }
    }
    required property var draft
    required property var extensions
    property var session: null
    property bool connected: false
    property string workspacePath: ""
    signal createRequested()
    objectName: "chatComposerCard"
    padding: Metrics.spaceL
    bottomPadding: Metrics.spaceM
    rightPadding: Metrics.spaceM
    implicitHeight: composerContent.implicitHeight + topPadding + bottomPadding
    // Only the two scrolling fields can give up height; keep actions and feedback whole.
    readonly property real minimumDockHeight: implicitHeight
        - (inputScroll.Layout.preferredHeight - inputScroll.Layout.minimumHeight)
        - (chips.visible ? chips.Layout.preferredHeight - chips.Layout.minimumHeight : 0)
    property alias editor: input
    property bool enterToSend: true
    readonly property bool running: !!session && !!session.running
    readonly property bool stopping: !!session && !!session.cancellationPending
    readonly property bool showStop: running || stopping
    readonly property bool canSubmit: connected && !draft.submitting && draft.hasContent && !stopping
            && (!session || (session.ready && draft.session === session))
    // Renew action identity on transitions, even if a later run uses the same session object.
    property int actionGeneration: 0
    onSessionChanged: ++actionGeneration
    onDraftChanged: ++actionGeneration
    onRunningChanged: ++actionGeneration
    onConnectedChanged: ++actionGeneration
    readonly property string shortcutHint: enterToSend ? qsTr("Enter 发送，Shift+Enter 换行")
                                                        : qsTr("Ctrl+Enter 发送，Enter 换行")
    Core.Settings { id: keySettings; category: "ChatInput" }
    Component.onCompleted: enterToSend = keySettings.value("enterToSend", true)
    onEnterToSendChanged: {
        keySettings.setValue("enterToSend", enterToSend)
        keySettings.sync()
    }
    readonly property Component settingsControl: Component {
        GX.Switch {
            text: qsTr("Enter 发送")
            checked: root.enterToSend
            focusPolicy: Qt.StrongFocus
            Accessible.name: text
            Accessible.description: root.shortcutHint
            onToggled: root.enterToSend = checked
        }
    }
    function sendIdle() {
        if (!canSubmit || showStop || input.inputMethodComposing) return
        if (session) draft.submit()
        else createRequested()
    }
    background: Item {
        // Soft contour on both the software and accelerated Qt Quick renderers.
        Repeater {
            model: 3
            Rectangle {
                required property int index
                anchors.centerIn: parent
                anchors.verticalCenterOffset: 2
                width: parent.width + (index + 1) * 3
                height: parent.height + (index + 1) * 3
                radius: surface.radius + (index + 1) * 1.5
                color: Qt.rgba(0, 0, 0, GX.GxdeTheme.isDark ? 0.045 : 0.018)
            }
        }
        Rectangle {
            id: surface
            anchors.fill: parent
            radius: Metrics.radiusXL
            color: GX.GxdeTheme.isDark ? Qt.rgba(0.15, 0.16, 0.17, 0.98) : Qt.rgba(1, 1, 1, 0.98)
            border.width: 1
            border.color: Qt.rgba(0.5, 0.5, 0.5, 0.14)
        }
    }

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

    component Guidance: GX.Label {
        Layout.fillWidth: true
        color: GX.GxdePalette.dialogMessage
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }
    ColumnLayout {
        id: composerContent
        anchors.fill: parent
        spacing: Metrics.spaceM
        Flickable {
            id: chips
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.minimumHeight: Math.min(Metrics.rowHeight, chipFlow.implicitHeight)
            Layout.preferredHeight: Math.min(158, chipFlow.implicitHeight)
            Layout.maximumHeight: Layout.preferredHeight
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
            Layout.fillHeight: true
            Layout.minimumHeight: Math.ceil(input.cursorRectangle.height + input.topPadding + input.bottomPadding)
            Layout.preferredHeight: Math.min(180, Math.max(48, input.implicitHeight))
            Layout.maximumHeight: Layout.preferredHeight
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            background: null
            GX.TextArea {
                id: input
                objectName: "chatInput"
                text: root.draft.text
                background: null
                padding: 2
                placeholderText: (root.session ? qsTr("输入消息，%1，可拖入文件")
                                               : qsTr("描述你想做的事，%1，可拖入文件")).arg(root.shortcutHint)
                textFormat: TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                selectByKeyboard: true
                persistentSelection: true
                placeholderTextColor: GX.GxdePalette.dialogMessage
                Accessible.name: qsTr("消息草稿")
                onTextChanged: {
                    if (root.draft.text !== text)
                        root.draft.text = text
                }
                Keys.priority: Keys.BeforeItem
                Keys.onPressed: event => {
                    event.accepted = false
                    if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
                        const back = event.key === Qt.Key_Backtab || !!(event.modifiers & Qt.ShiftModifier)
                        const target = input.nextItemInFocusChain(!back)
                        if (target && target !== input) {
                            target.forceActiveFocus(back ? Qt.BacktabFocusReason : Qt.TabFocusReason)
                            event.accepted = true
                        }
                        return
                    }
                    if (event.matches(StandardKey.Paste)) {
                        mimeDrop.paste()
                        event.accepted = true
                        return
                    }
                    if (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter) return
                    const mods = event.modifiers & ~Qt.KeypadModifier
                    if (mods !== Qt.NoModifier && mods !== Qt.ShiftModifier && mods !== Qt.ControlModifier) return
                    event.accepted = true
                    // An IME normally consumes the candidate key before Qt Quick sees it.
                    // If the platform forwards it during preedit, finish composition, not a prompt.
                    if (event.isAutoRepeat) return
                    if (input.inputMethodComposing || input.preeditText.length) {
                        Qt.inputMethod.commit()
                        return
                    }
                    if (mods === Qt.ShiftModifier || (mods === Qt.NoModifier && !root.enterToSend))
                        root.insertText("\n")
                    else
                        root.sendIdle()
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
            Layout.fillWidth: true
            spacing: Metrics.spaceXS
            GX.ToolButton {
                id: plus
                objectName: "addChatAttachment"
                text: qsTr("添加")
                implicitWidth: 28; implicitHeight: 28
                padding: 0
                focusPolicy: Qt.StrongFocus
                Accessible.name: text
                contentItem: GX.Label {
                    text: "+"; font.pixelSize: 20; color: GX.GxdePalette.text
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    Accessible.ignored: true
                }
                onClicked: more.open()
                GX.Menu {
                    id: more
                    y: plus.height
                    GX.MenuItem {
                        objectName: "pickChatAttachment"
                        text: qsTr("添加文件")
                        onTriggered: filePicker.open(root.Window.window, root.workspacePath, root.draft)
                    }
                    GX.MenuItem {
                        objectName: "pasteChatAttachment"
                        text: qsTr("粘贴")
                        onTriggered: { mimeDrop.paste(); input.forceActiveFocus(Qt.OtherFocusReason) }
                    }
                    GX.MenuItem {
                        text: qsTr("Enter 发送")
                        checkable: true; checked: root.enterToSend
                        onTriggered: root.enterToSend = checked
                    }
                }
            }
            ChoicePill {
                objectName: "composerPermission"
                owner: root.session
                readonly property var policy: owner?.permissions || ({})
                sourceModel: policy.options || []
                visible: sourceModel.length > 0 || !!policy.currentValue
                enabled: !!owner?.ready && sourceModel.length > 0
                identityRoles: ["value"]; textRole: "name"
                selection: ({value: policy.currentValue})
                prefix: "⚠ "
                fallback: policy.currentValue || qsTr("权限策略")
                formatRow: item => item.value === "read-only" ? qsTr("只读") : (item.name || item.value)
                Accessible.name: qsTr("会话权限策略")
                onChosen: row => owner.setPermissionPreset(row.value)
            }
            ChoicePill {
                objectName: "composerModel"
                owner: root.session
                readonly property var route: owner?.model || ({})
                sourceModel: owner?.availableModels || []
                visible: sourceModel.length > 0 || !!route.model
                enabled: !!owner?.ready && sourceModel.length > 0
                identityRoles: ["provider", "id"]; displayRoles: ["providerName", "name"]
                selection: ({provider: route.provider, id: route.model})
                textRole: "name"; widthLimit: 206
                fallback: [route.provider, route.model].filter(Boolean).join(" · ") || qsTr("选择模型")
                formatRow: item => (item.providerName || item.provider) + " · " + (item.name || item.id)
                Accessible.name: qsTr("会话模型")
                onChosen: row => owner.setModel(row.provider, row.id)
            }
            ChoicePill {
                id: effortPill
                objectName: "composerReasoning"
                owner: root.session
                readonly property string reported: owner?.reasoningEffort || ""
                property var menuIntent: null
                sourceModel: owner?.reasoningEffortOptions || []
                visible: sourceModel.length > 0 || reported.length > 0
                enabled: !!owner?.ready && sourceModel.length > 0 && typeof owner.setReasoningEffort === "function"
                identityRoles: ["id"]; displayRoles: ["name", "description"]; textRole: "name"
                selection: ({id: reported})
                prefix: qsTr("推理强度 · ")
                fallback: reported || qsTr("未报告")
                formatRow: item => item.name || item.id
                Accessible.name: qsTr("推理强度")
                Connections {
                    target: effortPill.popup
                    function onAboutToShow() {
                        const session = effortPill.owner
                        // Detach the native value map at menu-open, not when the option is activated.
                        effortPill.menuIntent = session?.reasoningEffortTarget
                            ? {session: session, target: Object.assign({}, session.reasoningEffortTarget)} : null
                    }
                    function onClosed() {
                        const intent = effortPill.menuIntent
                        Qt.callLater(() => { if (effortPill.menuIntent === intent) effortPill.menuIntent = null })
                    }
                }
                onChosen: row => {
                    const intent = menuIntent
                    menuIntent = null
                    if (intent && intent.session === owner) owner.setReasoningEffort(row.id, intent.target)
                    // LiveComboBox restores selection from reported state, also on rejection.
                }
            }
            Item { Layout.fillWidth: true; Layout.minimumWidth: 0 }
            GX.Button {
                id: action
                objectName: root.showStop ? "stopGeneration" : "sendMessage"
                Layout.minimumWidth: 34; Layout.preferredWidth: 34; Layout.maximumWidth: 34
                Layout.preferredHeight: 34
                padding: 0
                focusPolicy: Qt.StrongFocus
                hoverEnabled: true
                text: root.showStop ? qsTr("停止") : qsTr("发送")
                Accessible.name: text
                Accessible.description: root.showStop ? qsTr("停止当前会话的这次运行，不提交草稿。") : root.shortcutHint
                enabled: root.showStop ? root.connected && !!root.session?.ready && !root.stopping : root.canSubmit
                property int pressedGeneration: -1
                onPressed: pressedGeneration = root.actionGeneration
                onCanceled: pressedGeneration = -1
                onClicked: {
                    const unchanged = pressedGeneration < 0 || pressedGeneration === root.actionGeneration
                    pressedGeneration = -1
                    if (!unchanged || !enabled) return
                    if (root.showStop) {
                        if (root.running && !root.stopping) root.session.cancel()
                    } else root.sendIdle()
                }
                background: Rectangle {
                    radius: Metrics.radiusL
                    color: !action.enabled ? (GX.GxdeTheme.isDark ? "#416677" : "#9bc6d6")
                         : action.down ? "#075b80" : action.hovered ? "#138bbe" : "#087aaa"
                    border.width: action.visualFocus ? Metrics.focusWidth : 0
                    border.color: GX.GxdePalette.text
                }
                contentItem: Item {
                    GX.Label {
                        anchors.centerIn: parent; visible: !root.showStop
                        text: "↑"; font.pixelSize: 21; color: "white"; Accessible.ignored: true
                    }
                    Rectangle {
                        anchors.centerIn: parent; visible: root.showStop
                        width: 11; height: 11; radius: 2; color: "white"
                    }
                }
            }
        }
        Guidance {
            visible: root.draft.attachments.length > 0
            text: root.draft.attachments.every(item => item.deliveryMode === "image")
                  ? qsTr("图文暂留本机。发送时，文字和原图会提交到当前会话供模型使用。原图可能含元数据。")
                  : qsTr("附件暂留本机。发送时使用原图（可能含元数据）；其他文件按各项说明发送正文或摘要。要上传其他文件的原件，请逐项勾选。")
        }
        Guidance {
            visible: root.draft.submitting || !root.connected
                     || (root.session && (!root.session.ready || root.session.cancellationPending))
            text: root.draft.submitting ? qsTr("正在提交。主机确认入队前保留草稿。")
                  : !root.connected ? qsTr("尚未连接。你可以继续编辑草稿，连接后再发送。")
                  : root.session && root.session.cancellationPending ? qsTr("正在等待主机确认停止。草稿已保留，停止后可发送下一条消息。")
                  : qsTr("正在同步会话，请稍候再发送。")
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
