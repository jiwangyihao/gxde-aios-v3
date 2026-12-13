import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

SurfaceCard {
    id: chip
    required property var item
    required property var draft
    required property int itemIndex
    required property bool duplicateName
    required property real maximumWidth
    property Item focusReturn: null
    signal previewRequested(var attachment, Item opener)
    readonly property bool file: item.deliveryMode === "inline-text" || item.deliveryMode === "reference"
    readonly property bool granted: !!item.originalGrant && !!draft.session
        && item.originalGrant.scope === draft.currentGrantScope
        && item.originalGrant.sessionId === draft.session.sessionId
    readonly property string label: item.name || qsTr("附件")
    readonly property string accessibleLabel: duplicateName
        ? qsTr("第 %1 项，共 %2 项，%3").arg(itemIndex + 1).arg(draft.attachments.length).arg(label) : label
    width: Math.min(maximumWidth, file || item.deliveryMode === "unavailable" ? 300 : 230)
    padding: Metrics.spaceS
    background: Rectangle {
        color: GX.GxdePalette.itemHover
        border.color: GX.GxdePalette.frameBorder
        radius: Metrics.radiusXL
    }
    contentItem: ColumnLayout {
        spacing: Metrics.spaceXS
        RowLayout {
            Layout.fillWidth: true; spacing: Metrics.spaceXS
            AppGlyph { glyph: chip.item.deliveryMode === "image" ? "image" : "attach"; color: GX.GxdePalette.textDisabled }
            GX.ToolButton {
                id: previewButton
                objectName: "previewChatAttachment_" + chip.itemIndex
                Layout.fillWidth: true; Layout.minimumWidth: 0
                text: chip.label
                Accessible.name: qsTr("预览草稿附件：%1").arg(chip.accessibleLabel)
                contentItem: GX.Label { text: previewButton.text; color: GX.GxdePalette.text; textFormat: Text.PlainText; elide: Text.ElideMiddle; font.pixelSize: Metrics.smallSize; verticalAlignment: Text.AlignVCenter }
                onClicked: chip.previewRequested(chip.item, previewButton)
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                        event.accepted = true
                        if (!event.isAutoRepeat && !(event.modifiers & ~Qt.KeypadModifier)) clicked()
                    }
                }
            }
            ActionIconButton {
                objectName: "removeChatAttachment_" + chip.itemIndex
                glyph: "close"
                text: qsTr("移除附件 %1").arg(chip.label)
                Accessible.name: qsTr("移除附件 %1").arg(chip.accessibleLabel)
                onClicked: {
                    const returnTo = chip.focusReturn
                    chip.draft.removeAttachment(chip.itemIndex)
                    if (returnTo) returnTo.forceActiveFocus(Qt.BacktabFocusReason)
                }
            }
        }
        GX.Label {
            Layout.fillWidth: true
            visible: chip.file || chip.item.deliveryMode === "unavailable"
            text: chip.item.deliveryMode === "unavailable" ? chip.item.fileError
                  : chip.granted ? qsTr("发送时上传原件，并在消息中附上文件引用。原件可能含元数据。")
                  : chip.item.deliveryMode === "inline-text" ? qsTr("发送文件名与 UTF-8 正文，不上传原件。")
                  : qsTr("仅发送文件名、类型、大小和摘要，不发送正文或原件。")
            textFormat: Text.PlainText; wrapMode: Text.Wrap; font.pixelSize: Metrics.captionSize
            color: GX.GxdePalette.textDisabled
        }
        GX.CheckBox {
            objectName: "allowOriginalAttachment_" + chip.itemIndex
            Layout.fillWidth: true
            visible: chip.file
            enabled: !!chip.draft.session && chip.draft.session.ready && !!chip.draft.currentGrantScope && !chip.draft.submitting
            text: qsTr("允许上传原件")
            Accessible.name: qsTr("允许上传原件：%1").arg(chip.accessibleLabel)
            Accessible.description: qsTr("只对当前会话中的这一项有效；点击发送时才上传。")
            checked: chip.granted
            // The check mark follows a verified grant, not an optimistic toggle.
            nextCheckState: function() { return checkState }
            onClicked: chip.draft.setOriginalPermission(chip.itemIndex, !chip.granted)
        }
    }
}
