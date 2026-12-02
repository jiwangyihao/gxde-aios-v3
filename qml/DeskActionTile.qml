import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0

Button {
    id: actionTile
    required property var store
    required property string actionId
    required property string title
    property string detail: ""
    property var selectedIds: []
    signal rejected(string reason)

    implicitHeight: 72
    Accessible.name: title
    Accessible.description: detail + "。可点击处理选中内容，也可直接拖入原始文件、图片或文本。"
    text: title
    onClicked: {
        if (selectedIds.length === 0) {
            rejected("请先选择暂存内容，或将原始内容拖到此处。")
        } else {
            store.runActions(selectedIds, actionId, actionTile.Window.window)
        }
    }
    contentItem: ColumnLayout {
        spacing: 5
        Label {
            Layout.fillWidth: true
            text: actionTile.title
            Accessible.ignored: true // Already exposed by the containing button.
            font.bold: true
            wrapMode: Text.Wrap
            color: actionTile.palette.buttonText
        }
        Label {
            Layout.fillWidth: true
            text: actionTile.detail
            Accessible.ignored: true
            font.pixelSize: 11
            wrapMode: Text.Wrap
            color: actionTile.palette.buttonText
            opacity: 0.8
        }
    }
    AttachmentDrop {
        anchors.fill: parent
        enabled: actionTile.enabled
        inferMimeFromName: false
        dropHandler: items => actionTile.store.applyToAttachments(actionTile.actionId, items, actionTile.Window.window)
        onRejected: reason => actionTile.rejected(reason)
    }
}
