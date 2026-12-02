import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Frame {
    id: chip
    required property var item
    required property var draft
    required property int itemIndex
    required property real maximumWidth
    signal previewRequested(var attachment)
    readonly property bool file: item.deliveryMode === "inline-text" || item.deliveryMode === "reference"
    readonly property bool granted: !!item.originalGrant && !!draft.session
        && item.originalGrant.scope === draft.currentGrantScope
        && item.originalGrant.sessionId === draft.session.sessionId
    readonly property string label: item.name || qsTr("附件")
    width: Math.min(maximumWidth, implicitWidth)
    padding: 4
    contentItem: ColumnLayout {
        spacing: 2
        RowLayout {
            Layout.fillWidth: true; spacing: 2
            ToolButton {
                id: previewButton
                Layout.fillWidth: true; Layout.maximumWidth: Math.max(68, chip.maximumWidth - 60)
                text: chip.label; Accessible.name: qsTr("预览草稿附件：%1").arg(text)
                contentItem: Label { text: previewButton.text; textFormat: Text.PlainText; elide: Text.ElideMiddle }
                onClicked: chip.previewRequested(chip.item)
            }
            ToolButton {
                text: "×"; Accessible.name: qsTr("移除附件 %1").arg(chip.label)
                onClicked: chip.draft.removeAttachment(chip.itemIndex)
            }
        }
        Label {
            Layout.fillWidth: true
            visible: chip.file || chip.item.deliveryMode === "unavailable"
            text: chip.item.deliveryMode === "unavailable" ? chip.item.fileError
                  : chip.granted ? qsTr("发送时上传原件；模型收到文件引用，不是正文。")
                  : chip.item.deliveryMode === "inline-text" ? qsTr("发送文件名和 UTF-8 正文；不上传原件。")
                  : qsTr("仅发送文件名、类型、大小和摘要；不上传、不发送正文。")
            textFormat: Text.PlainText; wrapMode: Text.Wrap; font.pixelSize: 11
        }
        CheckBox {
            visible: chip.file
            enabled: !!chip.draft.session && chip.draft.session.ready && !!chip.draft.currentGrantScope && !chip.draft.submitting
            text: qsTr("允许上传原件"); Accessible.name: qsTr("允许上传原件：%1").arg(chip.label)
            Accessible.description: qsTr("只对当前会话中的这一项有效；点击发送时才上传。")
            checked: chip.granted
            // The check mark follows a verified grant, not an optimistic toggle.
            nextCheckState: function() { return checkState }
            onClicked: chip.draft.setOriginalPermission(chip.itemIndex, !chip.granted)
        }
    }
}
