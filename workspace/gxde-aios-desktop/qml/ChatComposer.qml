import QtCore as Core
import QtQuick
import QtQuick.Shapes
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
        // Share a narrow row below the labels' preferred widths; keep wide pills at their natural size.
        Layout.fillWidth: true
        Layout.minimumWidth: 30
        Layout.preferredWidth: Math.min(widthLimit, Math.max(36, Math.ceil(caption.implicitWidth + leftPadding + rightPadding)))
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
            font.family: Metrics.chatFamily
            font.pixelSize: 13
            color: GX.GxdeTheme.isDark ? Colors.secondaryInk(true) : "#6f6f6f"
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            textFormat: Text.PlainText
            Accessible.ignored: true
        }
        indicator: Shape {
            width: 8; height: 4
            x: pill.width - width - 4; y: (pill.height - height) / 2
            ShapePath {
                strokeColor: GX.GxdeTheme.isDark ? Colors.secondaryInk(true) : "#999999"
                strokeWidth: 1; fillColor: "transparent"
                PathSvg { path: "M 0 0 L 4 4 L 8 0" }
            }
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
    property var homeEngine: null
    property var homeSelection: null
    property bool creating: false
    readonly property var homeRoute: connected ? homeSelection || homeEngine?.homeModel || ({}) : ({})
    readonly property var homeEntry: !session && connected ? homeEngine?.availableModels?.find(
        row => row.provider === homeRoute.provider && row.id === homeRoute.model) : null
    onHomeEngineChanged: homeSelection = null
    property var permissionDecision: null
    property bool connected: false
    property string workspacePath: ""
    signal createRequested()
    objectName: "chatComposerCard"
    padding: Metrics.spaceM
    implicitHeight: composerContent.implicitHeight + topPadding + bottomPadding
    // Only the two scrolling fields can give up height; keep actions and feedback whole.
    readonly property real minimumDockHeight: implicitHeight
        - (inputScroll.Layout.preferredHeight - inputScroll.Layout.minimumHeight)
        - (chips.visible ? chips.Layout.preferredHeight - chips.Layout.minimumHeight : 0)
    property alias editor: input
    property alias enterToSend: keySettings.enterToSend
    readonly property bool running: !!session && !!session.running
    readonly property bool stopping: !!session && !!session.cancellationPending
    readonly property bool showStop: running || stopping
    readonly property bool canSubmit: connected && !draft.submitting && draft.hasContent && !stopping
            && (session || !homeEngine?.savingHomePermission)
            && (!session || (session.ready && draft.session === session))
    // Renew action identity on transitions, even if a later run uses the same session object.
    property int actionGeneration: 0
    onSessionChanged: { ++actionGeneration; queueNotice.stop() }
    onDraftChanged: { ++actionGeneration; queueNotice.stop(); refusalNotice.stop() }
    onRunningChanged: ++actionGeneration
    onConnectedChanged: { ++actionGeneration; queueNotice.stop(); if (!connected) homeSelection = null }
    readonly property string shortcutHint: enterToSend ? qsTr("Enter 发送，Shift+Enter 换行")
                                                        : qsTr("Ctrl+Enter 发送，Enter 换行")
    readonly property string availabilityHint: draft.submitting ? qsTr("正在提交…")
            : !connected ? "" : stopping ? qsTr("正在停止…")
            : session && !session.ready ? qsTr("正在同步会话，请稍候再发送。") : ""
    readonly property string editHint: availabilityHint || (!connected ? qsTr("输入消息，或拖入文件")
            : running ? qsTr("可以先写草稿，等本次回复结束后再发送。") : "")
    readonly property string editorDescription: input.inputMethodComposing || input.preeditText.length
            ? qsTr("按 Enter 确认输入，不会发送。") : editHint || shortcutHint
    Timer { id: queueNotice; interval: 3000 }
    // Let focus and availability changes from Send settle before presenting the refusal.
    Timer {
        id: refusalNotice
        interval: 250
        property string requestId: ""
        onTriggered: {
            if (root.visible && root.connected && root.draft.ownsAdmissionFailure(root.session, requestId))
                input.Accessible.announce(root.draft.admissionFailure.message)
        }
    }
    Connections {
        target: root.draft
        function onQueued() { queueNotice.restart() }
        function onRevisionChanged() { queueNotice.stop() }
        function onSubmittingChanged() {
            if (root.draft.submitting) {
                queueNotice.stop()
                refusalNotice.stop()
                return
            }
            const failure = root.draft.admissionFailure
            if (root.visible && failure && failure.owner === root.session) {
                refusalNotice.requestId = failure.requestId
                refusalNotice.restart()
            }
        }
    }
    Core.Settings {
        id: keySettings
        category: "ChatInput"
        property bool enterToSend: true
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
        // Preblur the 8 DIP corners once (24 and 16 DIP shadows, second offset 4 DIP down).
        // Only the straight edges stretch when the editor grows.
        BorderImage {
            anchors.fill: parent
            anchors.margins: -28
            source: "composer-shadow.png"
            border { left: 56; top: 56; right: 56; bottom: 56 }
        }
        // The translucent hairline blends over the panel face, not the wallpaper.
        Rectangle { anchors.fill: surface; radius: surface.radius; color: surface.color }
        Rectangle {
            id: surface
            objectName: "chatComposerSurface"
            anchors.fill: parent
            radius: Metrics.radiusL
            color: GX.GxdeTheme.isDark ? "#2c2c2c" : "white"
            border.pixelAligned: false
            border.width: 0.5
            border.color: GX.GxdeTheme.isDark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10)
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
        spacing: Metrics.spaceL
        Flickable {
            id: chips
            readonly property var nameCounts: {
                const items = root.draft.attachments
                if (items.length < 2) return null
                const counts = Object.create(null)
                for (const item of items)
                    counts[item.name] = (counts[item.name] || 0) + 1
                return counts
            }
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
                        duplicateName: chips.nameCounts !== null && chips.nameCounts[modelData.name] > 1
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
            Layout.preferredHeight: Math.min(180, Math.max(root.session ? 36 : 52, input.implicitHeight))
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
                padding: 4
                leftPadding: Metrics.spaceS
                rightPadding: Metrics.spaceS
                placeholderText: root.editHint || (root.session ? qsTr("输入消息，%1，可拖入文件")
                                                      : qsTr("描述你想做的事，%1，可拖入文件")).arg(root.shortcutHint)
                textFormat: TextEdit.PlainText
                font.family: Metrics.chatFamily
                font.pixelSize: Math.max(Metrics.bodySize, root.font.pixelSize)
                wrapMode: TextEdit.Wrap
                selectByMouse: true
                selectByKeyboard: true
                persistentSelection: true
                // Qt draws its native blinking caret in the text colour. Let the raster
                // backend keep the underpaint at its fractional edge instead of culling it.
                color: !enabled ? GX.GxdePalette.textDisabled : GraphicsInfo.api === GraphicsInfo.Software
                       ? Qt.alpha(GX.GxdePalette.text, 254 / 255) : GX.GxdePalette.text
                placeholderTextColor: Colors.hintInk(GX.GxdeTheme.isDark)
                Accessible.name: qsTr("消息草稿")
                Accessible.description: root.editorDescription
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
        Guidance {
            objectName: "chatAdmissionStatus"
            text: root.availabilityHint || (queueNotice.running && !root.draft.error ? qsTr("已加入队列") : "")
            visible: text.length > 0
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 2
            spacing: Metrics.spaceL
            GX.ToolButton {
                id: plus
                objectName: "addChatAttachment"
                text: qsTr("添加")
                implicitWidth: 28; implicitHeight: 28
                padding: 0
                focusPolicy: Qt.StrongFocus
                background: Rectangle {
                    radius: height / 2
                    color: plus.hovered || plus.down ? GX.GxdePalette.itemHover
                          : GX.GxdeTheme.isDark ? "#393939" : "#f5f5f5"
                    border.width: plus.visualFocus ? Metrics.focusWidth : 0
                    border.color: GX.GxdePalette.highlight
                }
                Accessible.name: text
                contentItem: GX.Label {
                    text: "+"; font.pixelSize: 20; color: GX.GxdePalette.text
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    Accessible.ignored: true
                }
                onClicked: {
                    const frame = plus.Window.window.contentItem
                    const below = frame.height - plus.mapToItem(frame, 0, plus.height).y
                    more.popup(plus, 0, below >= more.implicitHeight ? plus.height : -more.implicitHeight)
                }
                GX.Menu {
                    id: more
                    // A separate Qt 6.8 popup window does not export these actions to AT-SPI.
                    popupType: Popup.Item
                    focus: true
                    GX.MenuItem {
                        objectName: "pickChatAttachment"
                        text: qsTr("添加文件")
                        Accessible.name: text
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
                id: permission
                objectName: "composerPermission"
                readonly property bool home: !root.session
                owner: root.session || root.homeEngine
                readonly property var policy: (home ? root.homeEngine?.homePermission : root.session?.permissions) || ({})
                sourceModel: policy.options || []
                visible: home || sourceModel.length > 0 || !!policy.currentValue
                enabled: home ? root.connected && policy.writable === true && !root.homeEngine?.savingHomePermission
                              : !!root.session?.ready && sourceModel.length > 0
                identityRoles: ["value"]; textRole: "name"
                selection: ({value: policy.currentValue})
                leftPadding: 23
                Shape {
                    x: 5; y: (parent.height - height) / 2; width: 14; height: 14
                    ShapePath {
                        strokeColor: GX.GxdeTheme.isDark ? Colors.secondaryInk(true) : "#707070"
                        strokeWidth: 1.1; fillColor: "transparent"; joinStyle: ShapePath.RoundJoin
                        PathSvg { path: "M4 8V3Q5 1 6 3V7V1.8Q7 0 8 1.8V7V3Q9 1 10 3V7V5Q11 3 12 5V9C12 14 6 15 4 12L1.5 8Q1 6 2.5 6.5Z" }
                    }
                }
                fallback: policy.currentValue || (home ? (root.connected ? qsTr("默认权限不可用") : qsTr("默认权限未连接")) : qsTr("权限策略"))
                formatRow: item => {
                    if (item.name && item.name !== item.value) return item.name
                    if (item.value === "read-only") return qsTr("只读")
                    if (item.value === "workspace-write") return qsTr("工作区内修改")
                    if (item.value === "danger-full-access") return qsTr("完全权限")
                    return item.name || item.value
                }
                Accessible.name: home ? qsTr("新会话默认权限") : qsTr("会话权限策略")
                Accessible.description: home ? qsTr("新会话默认权限：%1").arg(displayText) : displayText
                GX.ToolTip.visible: hovered || visualFocus
                GX.ToolTip.text: Accessible.description
                property var openedTarget: null
                Connections {
                    target: permission.popup
                    function onAboutToShow() {
                        permission.openedTarget = permission.home ? {owner: root.homeEngine, epoch: permission.policy.epoch,
                            revision: permission.policy.revision, previous: permission.policy.currentValue} : null
                    }
                }
                onChosen: row => {
                    if (!home) { root.session.setPermissionPreset(row.value); return }
                    const target = openedTarget
                    if (!target || target.owner !== root.homeEngine || target.epoch !== policy.epoch
                        || target.revision !== policy.revision || target.previous !== policy.currentValue
                        || row.value === policy.currentValue) return
                    root.permissionDecision = Object.assign({}, target, {value: row.value, label: formatRow(row)})
                }
            }
            ChoicePill {
                objectName: "composerModel"
                id: modelPill
                owner: root.session || root.homeEngine
                readonly property var route: root.session ? root.session.model || ({}) : root.homeRoute
                sourceModel: root.session || root.connected ? owner?.availableModels || [] : []
                visible: sourceModel.length > 0 || !!route.model
                enabled: (root.session ? root.session.ready : root.connected && !root.creating) && sourceModel.length > 0
                identityRoles: ["provider", "id"]; displayRoles: ["providerName", "name"]
                selection: ({provider: route.provider, id: route.model})
                textRole: "name"; widthLimit: 206
                fallback: [route.provider, route.model].filter(Boolean).join(" · ") || qsTr("选择模型")
                formatRow: item => (item.providerName || item.provider) + " · " + (item.name || item.id)
                Accessible.name: qsTr("会话模型")
                GX.ToolTip.visible: hovered || visualFocus
                GX.ToolTip.text: displayText
                onChosen: row => {
                    if (root.session) root.session.setModel(row.provider, row.id)
                    else if (row.provider !== route.provider || row.id !== route.model)
                        root.homeSelection = {provider: row.provider, model: row.id}
                }
            }
            ChoicePill {
                id: effortPill
                objectName: "composerReasoning"
                owner: root.session || root.homeEngine
                readonly property string reported: root.session ? root.session.reasoningEffort || "" : root.homeRoute.reasoningEffort || ""
                readonly property var offered: (root.session ? root.session.reasoningEffortOptions : root.homeEntry?.reasoning?.efforts) || []
                property var menuIntent: null
                sourceModel: offered.length ? [{id: "", name: root.session ? qsTr("模型默认") : qsTr("默认")}, ...offered] : []
                visible: sourceModel.length > 0 || reported.length > 0
                enabled: sourceModel.length > 0 && (root.session ? root.session.ready && typeof owner.setReasoningEffort === "function"
                                                               : root.connected && !root.creating)
                identityRoles: ["id"]; displayRoles: ["name", "description"]; textRole: "name"
                selection: ({id: modelPill.route.reasoningEffort || ""})
                onOfferedChanged: if (!root.session && popup?.visible) popup.close()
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
                    if (!root.session) {
                        const route = root.homeRoute
                        root.homeSelection = {provider: route.provider, model: route.model, reasoningEffort: row.id}
                        return
                    }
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
                Accessible.description: root.showStop ? (root.stopping ? root.availabilityHint : qsTr("停止当前会话的这次运行，不提交草稿。"))
                                                    : root.connected ? root.editorDescription : root.availabilityHint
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
                    opacity: action.enabled ? 1 : 0.4
                    color: action.enabled && (action.hovered || action.down)
                           ? (GX.GxdeTheme.isDark ? "#0e6baa" : "#096697")
                           : (GX.GxdeTheme.isDark ? "#0c5c94" : "#0b79b3")
                    border.width: action.visualFocus ? Metrics.focusWidth : 0
                    border.color: GX.GxdePalette.text
                }
                contentItem: Item {
                    Shape {
                        objectName: "composerSendArrow"
                        anchors.centerIn: parent
                        width: 18; height: 18
                        visible: !root.showStop
                        Accessible.ignored: true
                        ShapePath {
                            strokeWidth: 1.75; strokeColor: "white"; fillColor: "transparent"
                            capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
                            PathSvg { path: "M9 14V4M6 7L9 4l3 3" }
                        }
                    }
                    Rectangle {
                        anchors.centerIn: parent; visible: root.showStop
                        width: 11; height: 11; radius: 2; color: "white"
                    }
                }
            }
        }
        Guidance {
            visible: root.draft.attachments.some(item => item.deliveryMode === "image")
            text: qsTr("发送时会将原图附到当前会话。原图可能含元数据。")
        }
        GX.Label {
            objectName: "chatDraftLocalError"
            Layout.fillWidth: true
            visible: root.draft.error.length > 0
            text: root.draft.error
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.role: Accessible.AlertMessage
            Accessible.name: text
            color: Colors.errorInk(GX.GxdePalette)
        }
        ColumnLayout {
            id: rejectionNotice
            readonly property var failure: root.draft.admissionFailure
            visible: !!failure
            Layout.fillWidth: true
            spacing: Metrics.spaceXS
            onFailureChanged: if (diagnosticToggle) diagnosticToggle.checked = false
            GX.Label {
                objectName: "chatDraftFailure"
                text: rejectionNotice.failure ? rejectionNotice.failure.message : ""
                Layout.fillWidth: true
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Colors.errorInk(GX.GxdePalette)
                Accessible.role: Accessible.StaticText
                Accessible.name: text
            }
            GX.ToolButton {
                id: diagnosticToggle
                objectName: "chatDraftDiagnostics"
                text: qsTr("诊断详情")
                checkable: true
                focusPolicy: Qt.StrongFocus
                Accessible.name: text
            }
            Loader {
                Layout.fillWidth: true
                active: rejectionNotice.visible && diagnosticToggle.checked
                visible: active
                sourceComponent: GX.Label {
                    objectName: "chatDraftDiagnosticText"
                    text: rejectionNotice.failure ? rejectionNotice.failure.diagnostic : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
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
    Loader {
        active: !!root.permissionDecision
        onLoaded: item.open()
        sourceComponent: WorkbenchDialog {
            id: permissionReview
            objectName: "homePermissionReview"
            readonly property var decision: root.permissionDecision
            readonly property bool fullAccess: decision?.value === "danger-full-access"
            readonly property bool current: !!decision && root.visible && permission.home && permission.enabled
                && decision.owner === root.homeEngine && decision.epoch === permission.policy.epoch
                && decision.revision === permission.policy.revision && decision.previous === permission.policy.currentValue
                && permission.sourceModel.some(row => row.value === decision.value)
            onCurrentChanged: if (visible && !current) reject()
            transientParent: root.Window.window
            modality: Qt.WindowModal
            title: qsTr("更改新会话默认权限")
            frameWidth: Math.min(420, transientParent.width - 24)
            frameHeight: details.implicitHeight + 106
            standardButtons: DialogButtonBox.Cancel | DialogButtonBox.Ok
            onOpened: {
                const ok = standardButton(DialogButtonBox.Ok)
                ok.text = qsTr("应用")
                ok.enabled = Qt.binding(() => current && (!fullAccess || risk.checked))
                standardButton(DialogButtonBox.Cancel).forceActiveFocus(Qt.PopupFocusReason)
            }
            onAccepted: {
                if (current && (!fullAccess || risk.checked))
                    decision.owner.setDefaultPermission(decision.value, decision.epoch, decision.revision)
            }
            onClosed: root.permissionDecision = null
            ColumnLayout {
                id: details
                width: parent.width
                GX.Label {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    text: qsTr("将当前主机后续新会话的默认权限设为“%1”？已有会话不变。").arg(permissionReview.decision?.label || "")
                }
                GX.Label {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; visible: permissionReview.fullAccess
                    text: qsTr("完全权限允许修改工作区以外的文件，并可能不再请求操作确认。")
                }
                GX.CheckBox { id: risk; visible: permissionReview.fullAccess; text: qsTr("我已了解风险，并愿意继续") }
            }
        }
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
        onCanceled: owner => {
            if (owner === root.draft && plus.visible && plus.enabled) plus.forceActiveFocus(Qt.PopupFocusReason)
        }
    }
}
