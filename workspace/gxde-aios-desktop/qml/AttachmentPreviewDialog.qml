import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX

WorkbenchDialog {
    id: dialog
    property var content: ({})
    readonly property string problem: content.previewError || (content.deliveryMode === "unavailable" ? content.fileError : "") || ""
    readonly property bool textual: !problem && (content.kind === "text" || content.kind === "link"
                                      || (typeof content.text === "string" && !content.url && !content.data))
    function openFor(item) {
        content = item.deliveryMode === "inline-text" ? SelectedFilePolicy.previewText(item) : item
        open()
    }
    standardButtons: DialogButtonBox.Close
    onOpened: {
        const closeButton = standardButton(DialogButtonBox.Close)
        closeButton.objectName = "closeAttachmentPreview"
        closeButton.text = qsTr("关闭预览")
        closeButton.Accessible.name = closeButton.text
        if (textual) {
            textBody.cursorPosition = 0
            textBody.forceActiveFocus(Qt.PopupFocusReason)
        } else {
            closeButton.forceActiveFocus(Qt.PopupFocusReason)
        }
    }
    onClosed: content = ({})
    modality: Qt.WindowModal
    frameWidth: Math.max(280, Math.min(580, transientParent ? transientParent.width - 2 * shadowRadius - 32 : 580))
    frameHeight: Math.max(280, Math.min(450, transientParent ? transientParent.height - 2 * shadowRadius - 32 : 450))
    ColumnLayout {
        anchors.fill: parent
        Accessible.role: Accessible.Dialog
        Accessible.name: dialog.title
        spacing: 10
        GX.Label {
            text: dialog.content.name || qsTr("原始内容"); textFormat: Text.PlainText; font.bold: true
            Layout.fillWidth: true; elide: Text.ElideMiddle
        }
        LocalPreviewImage {
            id: image; objectName: "originalPreviewImage"
            Layout.fillWidth: true; Layout.fillHeight: true
            attachment: dialog.visible && !dialog.textual && !dialog.problem ? dialog.content : ({})
            visible: ready
            Accessible.role: Accessible.Graphic
            Accessible.name: qsTr("原图预览：%1").arg(dialog.content.name || "")
            Accessible.description: details
        }
        ScrollView {
            visible: dialog.textual; Layout.fillWidth: true; Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            ScrollBar.vertical: GX.ScrollBar {}
            GX.TextArea {
                id: textBody
                objectName: "originalPreviewText"
                text: dialog.textual ? dialog.content.text : ""; textFormat: TextEdit.PlainText
                Accessible.name: qsTr("原始文本"); readOnly: true; selectByMouse: true; selectByKeyboard: true; wrapMode: TextEdit.Wrap
            }
        }
        GX.Label {
            objectName: "attachmentPreviewDetails"
            visible: text.length > 0; text: dialog.problem || image.details; textFormat: Text.PlainText
            Layout.fillWidth: true; wrapMode: Text.Wrap
        }
        GX.Label { Layout.fillWidth: true; text: qsTr("在本机查看原始内容。"); wrapMode: Text.Wrap }
    }
}
