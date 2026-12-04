import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import GxdeKit 1.0 as GX

GX.Button {
    id: actionTile
    required property var store
    required property string actionId
    required property string title
    property string detail: ""
    property var selectedIds: []
    property bool showDetail: highlighted
    property bool dragHovered: false
    property string glyph: actionId.indexOf("copy") === 0 ? "copy"
        : ({ ask: "send", summarize: "menu", translate: "edit", open: "portal", save_as: "folder",
             download: "down", trim: "edit", extract_links: "attach", segment: "code", todo: "todo",
             ocr: "image", describe: "image", inspect_file: "about" })[actionId] || "extensions"
    signal rejected(string reason)

    implicitHeight: Math.max(GX.Theme.controlHeight, actionContent.implicitHeight + topPadding + bottomPadding)
    horizontalPadding: GX.Theme.spaceM
    padding: GX.Theme.spaceS
    checked: dragHovered
    Accessible.name: title
    Accessible.description: detail + "。可点击处理选中内容，也可直接拖入原始文件、图片或文本。"
    text: title
    onEnabledChanged: if (!enabled) dragHovered = false
    onVisibleChanged: if (!visible) dragHovered = false
    onClicked: {
        if (selectedIds.length === 0) {
            rejected("请先选择暂存内容，或将原始内容拖到此处。")
        } else {
            store.runActions(selectedIds, actionId, actionTile.Window.window)
        }
    }
    contentItem: RowLayout {
        id: actionContent
        spacing: GX.Theme.spaceS
        GX.Icon {
            glyph: actionTile.dragHovered ? "down" : actionTile.glyph
            color: !actionTile.enabled ? GX.Theme.muted(actionTile.palette)
                : actionTile.highlighted ? GX.Theme.onAccent(actionTile.palette) : GX.Theme.ink(actionTile.palette)
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: GX.Theme.spaceXS / 2
            GX.Label {
                objectName: "deskActionTitle"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: actionTile.title
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pixelSize: GX.Theme.smallSize
                font.weight: Font.Medium
                color: !actionTile.enabled ? GX.Theme.muted(actionTile.palette)
                    : actionTile.highlighted ? GX.Theme.onAccent(actionTile.palette) : GX.Theme.ink(actionTile.palette)
                Accessible.ignored: true
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                visible: actionTile.showDetail && actionTile.detail !== ""
                text: actionTile.detail
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.pixelSize: GX.Theme.captionSize
                color: actionTile.enabled && actionTile.highlighted
                    ? GX.Theme.onAccent(actionTile.palette) : GX.Theme.muted(actionTile.palette)
                Accessible.ignored: true
            }
        }
    }
    GX.ToolTip {
        visible: actionTile.hovered || actionTile.visualFocus
        text: actionTile.title + (actionTile.detail ? "\n" + actionTile.detail : "") + "\n可点击或拖入原始内容"
        delay: 500
    }
    AttachmentDrop {
        anchors.fill: parent
        enabled: actionTile.enabled
        inferMimeFromName: false
        dragFilter: (x, y, phase) => {
            actionTile.dragHovered = phase !== "drop"
            return true
        }
        dropHandler: items => actionTile.store.applyToAttachments(actionTile.actionId, items, actionTile.Window.window)
        onDragExited: actionTile.dragHovered = false
        onRejected: reason => {
            actionTile.dragHovered = false
            actionTile.rejected(reason)
        }
    }
}
