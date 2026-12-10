import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQml.Models
import QtQuick.Shapes
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import "ChatColors.js" as Colors

GX.Pane {
    id: root
    required property var message
    required property var extensions
    required property string sessionId
    property bool actionsEnabled: false
    property bool reasoningExpanded: false
    property bool toolExpanded: false
    readonly property bool userRow: message.kind === "user"
    readonly property bool toolRow: message.kind === "tool"
    // A tool/call already has a seq; only tool/result makes it the displayed success's fork point.
    readonly property bool hasForkPoint: message.seq >= 0 && !message.streaming
                                         && (!toolRow || message.status === "complete")
    readonly property bool childTurn: message.kind === "subagent-turn"
    readonly property string summary: message.thinking || ""
    readonly property string clock: {
        const ms = message.timestampMs
        if (typeof ms !== "number" || !Number.isFinite(ms)) return ""
        return Qt.formatTime(new Date(ms), "hh:mm")
    }
    readonly property string copyableText: message.text || display(message.toolResult) || summary
    signal toolToggleRevealRequested(Item button, bool layoutWillChange)
    signal editRequested(string messageId, string text)
    signal versionsRequested(string messageId)
    signal retryRequested(string messageId)
    signal forkRequested(int seq)
    signal linkRequested(string url)

    padding: 0
    leftPadding: (width - Metrics.chatReadingWidth(width)) / 2
    rightPadding: leftPadding
    topPadding: Metrics.spaceXS
    bottomPadding: Metrics.spaceXS
    background: null
    implicitHeight: messageContent.implicitHeight + topPadding + bottomPadding

    function ownsToolReader(field) {
        return toolDetails.item !== null && field.parent === toolDetails.item
    }
    function display(value) {
        if (value === undefined || value === null) return ""
        return typeof value === "string" ? value : JSON.stringify(value, null, 2)
    }
    function copyValue(value) {
        copyBuffer.text = value
        copyBuffer.selectAll()
        copyBuffer.copy()
        copyBuffer.deselect()
    }
    function copyText() { copyValue(copyableText) }
    function caption(name, args) {
        if (!name) return qsTr("工具")
        if (!args || typeof args !== "string" || args.length > 4096) return name
        let parsed
        try { parsed = JSON.parse(args) } catch (_) { return name }
        if (!parsed || typeof parsed !== "object") return name
        // Only brief identifying arguments are shown inline; the full public payload stays in the disclosure.
        const parts = []
        for (const key of ["action", "scope", "id", "command", "path", "file_path", "pattern", "query"]) {
            const v = parsed[key]
            if (typeof v === "string" || typeof v === "number")
                parts.push(key + ": " + String(v).replace(/\s+/g, " "))
        }
        return parts.length ? name + "(" + parts.join(", ") + ")" : name
    }
    function statusText(status) {
        switch (status) {
        case "running": return qsTr("进行中")
        case "pending": return qsTr("等待中")
        case "complete": return qsTr("已完成")
        case "interrupted": return qsTr("已中断")
        case "error": return qsTr("失败")
        default: return qsTr("状态未知")
        }
    }
    component ToolDetailField: GX.TextArea {
        Layout.fillWidth: true
        textFormat: TextEdit.PlainText
        readOnly: true
        selectByMouse: true
        selectByKeyboard: true
        wrapMode: TextEdit.Wrap
        font.family: "monospace"
        background: null
        padding: 0
    }
    component FineAction: ActionIconButton {
        id: action
        implicitWidth: Metrics.compactHeight
        implicitHeight: Metrics.compactHeight
        padding: Metrics.spaceS
        contentItem: AppGlyph {
            glyph: action.glyph
            color: action.hovered || action.visualFocus ? GX.GxdePalette.text : GX.GxdePalette.dialogMessage
        }
    }
    component ShareGlyph: Shape {
        implicitWidth: 16; implicitHeight: 16
        Accessible.ignored: true
        ShapePath {
            strokeColor: GX.GxdePalette.dialogMessage; fillColor: "transparent"
            strokeWidth: 1.3; capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
            PathSvg { path: "M5 8l6-4M5 8l6 4M4.5 8a1.75 1.75 0 1 1-3.5 0 1.75 1.75 0 0 1 3.5 0M14 3a1.75 1.75 0 1 1-3.5 0A1.75 1.75 0 0 1 14 3M14 13a1.75 1.75 0 1 1-3.5 0A1.75 1.75 0 0 1 14 13" }
        }
    }

    contentItem: ColumnLayout {
        id: messageContent
        spacing: Metrics.spaceXS

        Loader {
            id: bubbleLoader
            active: root.userRow && !!root.message.text
            visible: active
            Layout.alignment: Qt.AlignRight
            readonly property real cap: Math.max(1, root.availableWidth * .82)
            Layout.preferredWidth: bubbleMetrics.text.includes("\n") ? cap
                : Math.min(cap, Math.ceil(bubbleMetrics.advanceWidth) + 2 * Metrics.spaceL)
            TextMetrics {
                id: bubbleMetrics
                font.family: root.font.family
                font.pixelSize: Math.max(16, root.font.pixelSize)
                text: root.userRow ? root.message.text || "" : ""
            }
            sourceComponent: GX.Pane {
                objectName: "userBubble"
                horizontalPadding: Metrics.spaceL; verticalPadding: 10
                background: Rectangle { radius: 16; color: GX.GxdeTheme.isDark ? "#2c2c2c" : "#ebebeb" }
                contentItem: GX.TextArea {
                    objectName: "userMessageText"
                    text: root.message.text || ""
                    font: bubbleMetrics.font
                    textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                    readOnly: true; selectByMouse: true; selectByKeyboard: true; activeFocusOnTab: true
                    persistentSelection: true; padding: 0; background: null
                    Accessible.role: Accessible.StaticText; Accessible.name: text
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: !root.childTurn && root.summary.length > 0
            spacing: Metrics.spaceM
            RowLayout {
                Layout.fillWidth: true
                HoverHandler { id: progressHover }
                GX.ToolButton {
                    id: thoughtToggle
                    objectName: "toggleReasoning"
                    Layout.fillWidth: true
                    horizontalPadding: 0
                    focusPolicy: Qt.StrongFocus
                    background: Rectangle {
                        radius: Metrics.radiusL
                        color: "transparent"
                        border.width: thoughtToggle.visualFocus ? Metrics.focusWidth : 0
                        border.color: GX.GxdePalette.highlight
                    }
                    text: qsTr("思考内容")
                    Accessible.name: root.reasoningExpanded ? qsTr("收起思考内容") : qsTr("展开思考内容")
                    contentItem: RowLayout {
                        spacing: Metrics.spaceM
                        AppGlyph {
                            glyph: thoughtToggle.hovered || thoughtToggle.visualFocus
                                   ? (root.reasoningExpanded ? "chevronDown" : "chevronRight") : "bulb"
                            implicitWidth: 16; implicitHeight: 16; color: GX.GxdePalette.dialogMessage
                        }
                        GX.Label { Layout.fillWidth: true; text: thoughtToggle.text; font.pixelSize: Metrics.bodySize }
                    }
                    onClicked: {
                        root.toolToggleRevealRequested(thoughtToggle, true)
                        root.reasoningExpanded = !root.reasoningExpanded
                    }
                }
                FineAction {
                    objectName: "copyPublicSummary"
                    glyph: "copy"; text: qsTr("复制思考内容")
                    opacity: progressHover.hovered || activeFocus ? 1 : 0
                    onClicked: root.copyValue(root.summary)
                }
            }
            Loader {
                Layout.fillWidth: true
                active: parent.visible && root.reasoningExpanded; visible: active
                sourceComponent: GX.Pane {
                    padding: Metrics.spaceL
                    implicitHeight: contentItem.implicitHeight + topPadding + bottomPadding
                    background: Rectangle {
                        radius: Metrics.radiusL
                        color: Colors.detailFill(GX.GxdeTheme.isDark)
                        border.pixelAligned: false
                        border.width: 0.5
                        border.color: Colors.detailEdge(GX.GxdeTheme.isDark)
                    }
                    contentItem: ChatMarkdown {
                        objectName: "thinkingBody"
                        font: bubbleMetrics.font
                        markdown: root.summary
                        streaming: !!root.message.streaming
                        onLinkRequested: url => root.linkRequested(url)
                    }
                }
            }
        }
        Loader {
            Layout.fillWidth: true
            active: !root.userRow && !root.childTurn && root.message.kind !== "thinking"
                    && root.message.kind !== "tool" && !!root.message.text
            visible: active
            sourceComponent: ChatMarkdown {
                objectName: "messageBody"
                font: bubbleMetrics.font
                markdown: root.message.text || ""
                streaming: !!root.message.streaming
                onLinkRequested: url => root.linkRequested(url)
            }
        }
        GX.Label {
            visible: !root.childTurn && root.message.kind !== "tool"
                     && (root.message.status === "error" || root.message.status === "interrupted" || !!root.message.streaming)
            text: root.message.streaming ? qsTr("进行中") : root.statusText(root.message.status)
            color: root.message.status === "error" ? GX.GxdePalette.dialogWarningText : GX.GxdePalette.dialogMessage
            font.pixelSize: Metrics.captionSize
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: Metrics.spaceXS
            visible: root.toolRow
            RowLayout {
                id: toolHeader
                Layout.fillWidth: true
                spacing: Metrics.spaceXS
                GX.ToolButton {
                    id: toolToggle
                    objectName: "toolDetailsToggle"
                    Layout.fillWidth: true
                    implicitHeight: 24
                    horizontalPadding: Metrics.spaceXS; verticalPadding: 0
                    focusPolicy: Qt.StrongFocus
                    text: root.caption(root.message.toolName, root.message.toolArguments)
                    Accessible.name: root.toolExpanded ? qsTr("收起工具输入与结果") : qsTr("查看工具输入与结果")
                    Accessible.description: text + " · " + root.statusText(root.message.status)
                    contentItem: RowLayout {
                        spacing: Metrics.spaceS
                        AppGlyph { glyph: root.toolExpanded ? "chevronDown" : "chevronRight"; implicitWidth: 16; implicitHeight: 16; color: GX.GxdePalette.dialogMessage }
                        GX.Label {
                            objectName: "toolSummary"
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            text: toolToggle.text; textFormat: Text.PlainText
                            maximumLineCount: 1; elide: Text.ElideRight
                            color: GX.GxdePalette.dialogMessage; font.pixelSize: 13
                        }
                        GX.Label {
                            visible: !!root.message.status && root.message.status !== "complete"
                            text: root.statusText(root.message.status); color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.captionSize
                        }
                    }
                    onActiveFocusChanged: if (activeFocus) root.toolToggleRevealRequested(toolToggle, false)
                    onClicked: {
                        root.toolToggleRevealRequested(toolToggle, true)
                        root.toolExpanded = !root.toolExpanded
                    }
                }
            }
            Loader {
                id: toolDetails
                Layout.fillWidth: true; Layout.leftMargin: Metrics.spaceXL
                active: root.toolExpanded && root.message.kind === "tool"; visible: active
                sourceComponent: ColumnLayout {
                    GX.Label { id: inputLabel; text: qsTr("输入"); font.bold: true }
                    ToolDetailField {
                        objectName: "toolDetailInput"; Accessible.name: inputLabel.text
                        text: root.display(root.message.toolArguments)
                    }
                    GX.Label { id: resultLabel; text: qsTr("结果"); font.bold: true }
                    ToolDetailField {
                        objectName: "toolDetailResult"; Accessible.name: resultLabel.text
                        text: root.display(root.message.toolResult) || root.message.text || ""
                    }
                }
            }
        }
        Loader {
            id: childLoader
            Layout.fillWidth: true
            active: root.childTurn && root.message.parentSessionId === root.sessionId
                    && !!root.message.childSessionId && !!root.message.turnId && !!root.message.messageId
            visible: active
            sourceComponent: childCard
        }
        Repeater {
            model: root.message.attachments || []
            delegate: SurfaceCard {
                required property var modelData
                Layout.fillWidth: true; padding: Metrics.spaceM
                GX.Label {
                    width: parent.width
                    text: qsTr("附件：%1%2").arg(modelData.name || qsTr("文件")).arg(modelData.mime ? " · " + modelData.mime : "")
                    textFormat: Text.PlainText; wrapMode: Text.Wrap
                }
            }
        }
        RowLayout {
            id: actions
            objectName: "messageActions"
            Layout.alignment: root.userRow ? Qt.AlignRight : Qt.AlignLeft
            spacing: 2
            visible: root.userRow || (root.message.kind === "assistant" && !!root.message.text)
            GX.Label {
                visible: root.userRow && !!root.clock; text: root.clock
                color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.captionSize
            }
            FineAction { objectName: "copyMessage"; glyph: "copy"; text: qsTr("复制"); enabled: !!root.copyableText; onClicked: root.copyText() }
            FineAction {
                glyph: "refresh"; text: qsTr("重新生成"); visible: !!root.message.canRetry; enabled: root.actionsEnabled
                onClicked: root.retryRequested(root.message.messageId)
            }
            FineAction {
                glyph: "edit"; text: qsTr("编辑并分支"); visible: !!root.message.canEdit; enabled: root.actionsEnabled
                Accessible.description: root.sessionId + " · " + root.message.messageId
                onClicked: root.editRequested(root.message.messageId, root.message.text || "")
            }
            FineAction {
                objectName: "messageVersions"; glyph: "history"; text: qsTr("版本历史")
                visible: root.userRow; enabled: root.actionsEnabled
                Accessible.description: root.sessionId + " · " + root.message.messageId
                onClicked: root.versionsRequested(root.message.messageId)
            }
            FineAction {
                id: share
                parent: root.toolRow ? toolHeader : actions
                visible: !root.toolRow || root.hasForkPoint
                enabled: !root.toolRow || root.actionsEnabled
                toolTipEnabled: !shareMenu.visible
                objectName: "shareMessage"; glyph: "link"; text: qsTr("分享消息")
                contentItem: Item { ShareGlyph { anchors.centerIn: parent } }
                onClicked: shareMenu.popup(share, 0, share.height)
                GX.Menu {
                    id: shareMenu
                    // Qt 6.8 X11 does not expose a separate popup's menu items in the owning chat's AT-SPI tree.
                    popupType: root.toolRow ? Popup.Item : Popup.Window
                    Instantiator {
                        model: root.toolRow ? 0 : 1
                        delegate: GX.MenuItem {
                            text: qsTr("复制分享文本"); enabled: !!root.message.text
                            onTriggered: root.copyValue((root.userRow ? qsTr("你") : qsTr("助手"))
                                                        + (root.clock ? " · " + root.clock : "") + "\n" + root.message.text)
                        }
                        onObjectAdded: (index, item) => shareMenu.insertItem(index, item)
                        onObjectRemoved: (index, item) => shareMenu.removeItem(item)
                    }
                    GX.MenuItem {
                        id: forkItem
                        text: qsTr("从此处分支"); enabled: root.actionsEnabled && root.hasForkPoint
                        Accessible.onPressAction: if (forkItem.enabled) forkItem.click()
                        onTriggered: root.forkRequested(root.message.seq)
                    }
                }
            }
            GX.Label {
                visible: !root.userRow && !!root.clock; text: root.clock
                color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.captionSize
            }
        }
        Repeater {
            model: {
                root.extensions.revision
                return root.message.footerTurn ? root.extensions.turnNotes(root.sessionId, root.message.footerTurn) : []
            }
            delegate: GX.Label {
                required property var modelData
                objectName: "extensionTurnNote"
                Layout.fillWidth: true
                text: modelData.text
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pixelSize: Metrics.captionSize
                color: GX.GxdePalette.dialogMessage
                Accessible.role: Accessible.StaticText
                Accessible.name: text
                Accessible.description: modelData.pluginTitle
            }
        }
        ExtensionSlot {
            Layout.fillWidth: true
            host: root.extensions; slotName: "message-footer"; sessionId: root.sessionId; messageId: root.message.messageId
        }
    }
    TextEdit { id: copyBuffer; visible: false; textFormat: TextEdit.PlainText }

    Component {
        id: childCard
        GX.Pane {
            id: card
            objectName: "childTurnCard"
            property bool expanded: true
            readonly property var row: root.message
            readonly property var childrenModel: row.childMessages
            readonly property string header: row.agentName ? qsTr("子 Agent · %1").arg(row.agentName) : qsTr("子 Agent")
            // A child turn is not a public activation. Never substitute its IDs for runId.
            readonly property string activationId: typeof row.runId === "string" ? row.runId : ""
            padding: Metrics.spaceM
            background: Rectangle { radius: Metrics.radiusXL; color: GX.GxdePalette.window; border.color: GX.GxdePalette.frameBorder }
            contentItem: ColumnLayout {
                spacing: Metrics.spaceXS
                GX.ToolButton {
                    id: cardToggle
                    objectName: "childTurnToggle"; Layout.fillWidth: true; focusPolicy: Qt.StrongFocus
                    text: card.header; Accessible.name: card.header + " · " + root.statusText(card.row.status)
                    Accessible.description: card.activationId ? qsTr("运行：%1").arg(card.activationId) : ""
                    contentItem: RowLayout {
                        spacing: Metrics.spaceS
                        AppGlyph { glyph: "connection"; implicitHeight: 14; implicitWidth: 14; color: GX.GxdePalette.dialogMessage }
                        GX.Label { Layout.fillWidth: true; Layout.minimumWidth: 0; text: card.header; textFormat: Text.PlainText; elide: Text.ElideRight; font.bold: true }
                        GX.Label { text: root.statusText(card.row.status); color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.smallSize }
                        AppGlyph { glyph: card.expanded ? "chevronDown" : "chevronRight"; implicitHeight: 12; implicitWidth: 12; color: GX.GxdePalette.dialogMessage }
                    }
                    onClicked: {
                        root.toolToggleRevealRequested(cardToggle, true)
                        card.expanded = !card.expanded
                    }
                }
                GX.Label {
                    visible: card.expanded && !!card.activationId
                    Layout.fillWidth: true; text: qsTr("运行：%1").arg(card.activationId)
                    textFormat: Text.PlainText; elide: Text.ElideMiddle; color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.captionSize
                }
                ListView {
                    id: subList
                    objectName: "childTurnEvents"
                    visible: card.expanded && count > 0
                    Layout.fillWidth: true; Layout.leftMargin: Metrics.spaceM
                    Layout.preferredHeight: Math.min(320, Math.max(Metrics.compactHeight, contentHeight))
                    model: card.expanded ? card.childrenModel : null
                    clip: true; boundsBehavior: Flickable.StopAtBounds
                    activeFocusOnTab: visible && contentHeight > height
                    ScrollBar.vertical: GX.ScrollBar { id: childBar; policy: subList.contentHeight > subList.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
                    WheelHandler {
                        target: null
                        enabled: subList.contentHeight > subList.height
                        onWheel: event => {
                            const delta = event.pixelDelta.y || event.angleDelta.y / 120 * Metrics.compactHeight * 3
                            subList.contentY = Math.max(subList.originY, Math.min(subList.contentY - delta, subList.originY + subList.contentHeight - subList.height))
                            event.accepted = true
                        }
                    }
                    delegate: ColumnLayout {
                        id: childEntry
                        required property var model
                        width: subList.width - (childBar.visible ? childBar.width + Metrics.spaceXS : 0)
                        spacing: Metrics.spaceXS
                        readonly property bool tool: model.kind === "tool"
                        readonly property string label: tool ? root.caption(model.toolName, model.toolArguments)
                            : (model.text || model.thinking || "")
                        GX.ToolButton {
                            id: entryToggle
                            objectName: "childEventToggle"; Layout.fillWidth: true; implicitHeight: 24; verticalPadding: 0
                            text: childEntry.label; checkable: true
                            Accessible.name: text; Accessible.description: root.statusText(childEntry.model.status)
                            contentItem: RowLayout {
                                spacing: Metrics.spaceXS
                                AppGlyph { glyph: entryToggle.checked ? "chevronDown" : "chevronRight"; implicitWidth: 16; implicitHeight: 16; color: GX.GxdePalette.dialogMessage }
                                GX.Label { Layout.fillWidth: true; Layout.minimumWidth: 0; text: entryToggle.text; textFormat: Text.PlainText; elide: Text.ElideRight; maximumLineCount: 1; color: GX.GxdePalette.dialogMessage; font.pixelSize: 13 }
                                GX.Label { text: root.statusText(childEntry.model.status); color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.captionSize }
                            }
                        }
                        Loader {
                            active: entryToggle.checked; visible: active; Layout.fillWidth: true
                            sourceComponent: ColumnLayout {
                                ToolDetailField { visible: childEntry.tool; text: root.display(childEntry.model.toolArguments); Accessible.name: qsTr("输入") }
                                ToolDetailField { text: childEntry.tool ? root.display(childEntry.model.toolResult) || childEntry.model.text || "" : childEntry.label; Accessible.name: childEntry.tool ? qsTr("结果") : qsTr("消息正文") }
                            }
                        }
                    }
                }
            }
        }
    }
}
