import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

SurfaceCard {
    id: root
    required property var message
    required property var extensions
    required property string sessionId
    property bool actionsEnabled: false
    property bool reasoningExpanded: false
    property bool toolExpanded: false
    signal toolToggleRevealRequested(Item button, bool layoutWillChange)
    signal editRequested(string messageId, string text)
    signal versionsRequested(string messageId)
    signal retryRequested(string messageId)
    signal forkRequested(int seq)
    signal linkRequested(string url)
    padding: 14
    implicitHeight: messageContent.implicitHeight + topPadding + bottomPadding

    function ownsToolReader(field) {
        return toolDetails.item !== null && field.parent === toolDetails.item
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

    function display(value) {
        if (value === undefined || value === null)
            return ""
        return typeof value === "string" ? value : JSON.stringify(value, null, 2)
    }
    function copyText() {
        copyBuffer.text = message.text || display(message.toolResult) || message.thinking || ""
        copyBuffer.selectAll()
        copyBuffer.copy()
        copyBuffer.deselect()
    }

    background: Rectangle {
        radius: Metrics.radiusL
        color: root.message.kind === "user" ? Qt.tint(GX.GxdePalette.window, GX.GxdePalette.itemHover) : GX.GxdePalette.window
        border.width: root.message.kind === "error" ? 1 : 0
        border.color: GX.GxdePalette.dialogWarningText
    }
    ColumnLayout {
        id: messageContent
        anchors.fill: parent
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            GX.Label {
                Layout.fillWidth: true
                text: root.message.kind === "user" ? qsTr("你")
                      : root.message.kind === "tool" ? qsTr("工具 · %1").arg(root.message.toolName || "")
                      : root.message.kind === "error" ? qsTr("发生错误")
                      : root.message.kind === "thinking" ? qsTr("推理过程") : qsTr("助手")
                textFormat: Text.PlainText
                font.bold: true
                elide: Text.ElideRight
            }
            GX.BusyIndicator {
                visible: !!root.message.streaming
                running: visible
                implicitWidth: 20
                implicitHeight: 20
            }
            GX.Label {
                visible: (root.message.status || "").length > 0
                text: root.message.status === "complete" ? qsTr("已完成") : (root.message.status || "")
                textFormat: Text.PlainText
                opacity: 0.65
                font.pixelSize: Metrics.captionSize
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: (root.message.thinking || "").length > 0 || root.message.kind === "thinking"
            GX.ToolButton {
                objectName: "toggleReasoning"
                text: root.reasoningExpanded ? qsTr("收起推理") : qsTr("展开推理")
                onClicked: root.reasoningExpanded = !root.reasoningExpanded
                Accessible.name: text
            }
            Loader {
                Layout.fillWidth: true
                active: root.reasoningExpanded
                visible: active
                sourceComponent: ChatMarkdown {
                    markdown: root.message.thinking || root.message.text || ""
                    streaming: !!root.message.streaming
                    opacity: 0.8
                    onLinkRequested: url => root.linkRequested(url)
                }
            }
        }
        Loader {
            Layout.fillWidth: true
            active: root.message.kind !== "thinking" && root.message.kind !== "tool"
            visible: active
            sourceComponent: ChatMarkdown {
                objectName: "messageBody"
                markdown: root.message.text || ""
                streaming: !!root.message.streaming
                onLinkRequested: url => root.linkRequested(url)
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: root.message.kind === "tool"
            GX.ToolButton {
                id: toolToggle
                objectName: "toolDetailsToggle"
                text: root.toolExpanded ? qsTr("收起工具输入与结果") : qsTr("查看工具输入与结果")
                Accessible.description: root.message.toolName || ""
                onActiveFocusChanged: if (activeFocus) root.toolToggleRevealRequested(toolToggle, false)
                onClicked: {
                    root.toolToggleRevealRequested(toolToggle, true)
                    root.toolExpanded = !root.toolExpanded
                }
            }
            Loader {
                id: toolDetails
                Layout.fillWidth: true
                active: root.toolExpanded && root.message.kind === "tool"
                visible: active
                sourceComponent: ColumnLayout {
                    GX.Label { id: inputLabel; text: qsTr("输入"); font.bold: true }
                    ToolDetailField {
                        objectName: "toolDetailInput"
                        Accessible.name: inputLabel.text
                        text: root.display(root.message.toolArguments)
                    }
                    GX.Label { id: resultLabel; text: qsTr("结果"); font.bold: true }
                    ToolDetailField {
                        objectName: "toolDetailResult"
                        Accessible.name: resultLabel.text
                        text: root.display(root.message.toolResult) || root.message.text || ""
                    }
                }
            }
        }
        Repeater {
            model: root.message.attachments || []
            delegate: SurfaceCard {
                required property var modelData
                Layout.fillWidth: true
                padding: Metrics.spaceM
                GX.Label {
                    width: parent.width
                    text: qsTr("附件：%1%2").arg(modelData.name || qsTr("文件"))
                          .arg(modelData.mime ? " · " + modelData.mime : "")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceXS
            GX.ToolButton { text: qsTr("复制"); onClicked: root.copyText() }
            GX.ToolButton {
                visible: !!root.message.canEdit
                enabled: root.actionsEnabled
                text: qsTr("编辑并分支")
                Accessible.description: root.sessionId + " · " + root.message.messageId
                onClicked: root.editRequested(root.message.messageId, root.message.text || "")
            }
            GX.ToolButton {
                visible: root.message.kind === "user"
                enabled: root.actionsEnabled
                text: qsTr("版本历史")
                Accessible.description: root.sessionId + " · " + root.message.messageId
                onClicked: root.versionsRequested(root.message.messageId)
            }
            GX.ToolButton {
                visible: !!root.message.canRetry
                enabled: root.actionsEnabled
                text: qsTr("重新生成")
                onClicked: root.retryRequested(root.message.messageId)
            }
            GX.ToolButton {
                enabled: root.actionsEnabled && root.message.seq >= 0 && !root.message.streaming
                text: qsTr("从此处分支")
                onClicked: root.forkRequested(root.message.seq)
            }
        }
        ExtensionSlot {
            Layout.fillWidth: true
            host: root.extensions
            slotName: "message-footer"
            sessionId: root.sessionId
            messageId: root.message.messageId
        }
    }
    TextEdit {
        id: copyBuffer
        visible: false
        textFormat: TextEdit.PlainText
    }
}
