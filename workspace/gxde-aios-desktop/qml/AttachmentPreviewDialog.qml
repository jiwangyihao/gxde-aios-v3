import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import GxdeKit 1.0 as GX

GX.Dialog {
    id: dialog
    property var content: ({})
    readonly property bool textual: content.kind === "text" || content.kind === "link" || (typeof content.text === "string" && !content.url && !content.data)
    function openFor(item) { content = item; open() }
    onClosed: content = ({})
    modal: true
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(580, parent ? parent.width - 32 : 580)
    height: Math.min(450, parent ? parent.height - 32 : 450)
    contentItem: ColumnLayout {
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
            attachment: dialog.visible ? dialog.content : ({})
            visible: ready
            Accessible.role: Accessible.Graphic
            Accessible.name: qsTr("原图预览：%1").arg(dialog.content.name || "")
            Accessible.description: details
        }
        GX.ScrollView {
            visible: dialog.textual; Layout.fillWidth: true; Layout.fillHeight: true
            GX.TextArea {
                objectName: "originalPreviewText"
                text: dialog.textual ? dialog.content.text : ""; textFormat: TextEdit.PlainText
                Accessible.name: qsTr("原始文本"); readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
            }
        }
        GX.Label {
            visible: image.details.length > 0; text: image.details; textFormat: Text.PlainText
            Layout.fillWidth: true; wrapMode: Text.Wrap
        }
        GX.Label { Layout.fillWidth: true; text: qsTr("仅在本机预览，不上传、不发送，也不执行模型处理。"); wrapMode: Text.Wrap }
        GX.Button { objectName: "closeAttachmentPreview"; Layout.alignment: Qt.AlignRight; text: qsTr("关闭预览"); Accessible.name: text; onClicked: dialog.close() }
    }
}
