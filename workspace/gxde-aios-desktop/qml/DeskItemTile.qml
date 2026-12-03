import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0

Rectangle {
    id: tile
    required property var store
    required property var entry
    required property int itemIndex
    property bool selected: false
    signal activated()
    signal selectionToggled()
    signal contextRequested()
    signal previewRequested()

    objectName: "deskItem_" + entry.id
    implicitHeight: 94
    radius: 10
    color: selected ? Qt.tint(colors.base, Qt.rgba(colors.highlight.r, colors.highlight.g, colors.highlight.b, 0.16)) : colors.base
    border.color: reorder.containsDrag ? colors.highlight : selected ? colors.highlight : colors.mid
    border.width: selected || reorder.containsDrag ? 2 : 1
    Accessible.role: Accessible.ListItem
    Accessible.name: entry.name + (entry.pinned ? "，已固定" : "") + (!entry.available ? "，原件不可用" : "")
    SystemPalette { id: colors }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onClicked: mouse => {
            tile.activated()
            if (mouse.button === Qt.RightButton)
                tile.contextRequested()
        }
    }

    RowLayout {
        anchors.fill: parent
        anchors.margins: 8
        spacing: 9
        CheckBox {
            objectName: "deskSelection_" + tile.entry.id
            checked: tile.selected
            Accessible.name: "选择 " + tile.entry.name
            onClicked: tile.selectionToggled()
        }
        Rectangle {
            Layout.preferredWidth: 50
            Layout.preferredHeight: 58
            color: colors.alternateBase
            radius: 7
            clip: true
            Image {
                anchors.fill: parent
                anchors.margins: 2
                source: tile.entry.kind === "image" && tile.entry.available ? tile.entry.url : ""
                sourceSize.width: 100
                sourceSize.height: 116
                asynchronous: true
                cache: false
                Accessible.role: Accessible.Graphic
                Accessible.name: "暂存缩略图 " + tile.entry.name
                fillMode: Image.PreserveAspectFit
            }
            Label {
                anchors.centerIn: parent
                visible: tile.entry.kind !== "image" || !tile.entry.available
                text: ({ text: "文", link: "链", file: "件", folder: "夹", image: "图" })[tile.entry.kind] || "件"
                font.pixelSize: 22
                color: colors.text
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            Label {
                Layout.fillWidth: true
                text: tile.entry.name
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.bold: true
            }
            Label {
                Layout.fillWidth: true
                text: !tile.entry.available ? tile.entry.availabilityError
                    : (tile.entry.owned ? (tile.entry.storageState === "saved-original-source-missing" ? "源路径失效 · 已保存原件" : "已保存原件")
                       : tile.entry.kind === "text" || tile.entry.kind === "link" ? "完整原文 · 仅本地" : "源文件引用")
                      + (tile.entry.pinned ? " · 已固定" : " · 未确认收件时保留")
                font.pixelSize: 11
                color: !tile.entry.available ? colors.highlight : colors.placeholderText
                elide: Text.ElideRight
            }
            Label {
                Layout.fillWidth: true
                visible: tile.entry.kind === "text" || tile.entry.kind === "link"
                text: tile.entry.text.replace(/\n/g, "  ")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.pixelSize: 11
                color: colors.placeholderText
            }
        }
        ColumnLayout {
            spacing: 0
            ToolButton {
                objectName: "deskPreview_" + tile.entry.id
                text: "预览"
                implicitHeight: 24
                font.pixelSize: 11
                visible: !tile.entry.inspectOnly && (["image", "text", "link"].indexOf(tile.entry.kind) >= 0
                    || tile.entry.mime.indexOf("text/") === 0 || tile.entry.mime === "application/json")
                Accessible.name: "预览 " + tile.entry.name
                onClicked: tile.previewRequested()
            }
            ToolButton {
                objectName: "deskPin_" + tile.entry.id
                text: tile.entry.pinned ? "已固定" : "固定"
                implicitHeight: 24
                font.pixelSize: 11
                Accessible.name: (tile.entry.pinned ? "取消固定 " : "固定 ") + tile.entry.name
                enabled: tile.store.portalReady && !tile.store.portalBusy
                onClicked: tile.store.setPinned(tile.entry.id, !tile.entry.pinned)
            }
            ToolButton {
                text: "更多"
                implicitHeight: 24
                font.pixelSize: 11
                Accessible.name: "内容操作 " + tile.entry.name
                onClicked: {
                    tile.activated()
                    tile.contextRequested()
                }
            }
        }
        Rectangle {
            Layout.preferredWidth: 32
            Layout.preferredHeight: 58
            radius: 6
            color: dragSource.dragging ? colors.highlight : colors.alternateBase
            Label {
                anchors.centerIn: parent
                text: "拖\n出"
                color: dragSource.dragging ? colors.highlightedText : colors.text
                horizontalAlignment: Text.AlignHCenter
            }
            DeskDragSource {
                id: dragSource
                objectName: "deskDrag_" + tile.entry.id
                anchors.fill: parent
                enabled: tile.entry.available || tile.entry.fetchable
                store: tile.store
                itemId: tile.entry.id
                Accessible.name: "拖出原始内容 " + tile.entry.name
                onClicked: tile.activated()
            }
        }
    }

    DropArea {
        id: reorder
        anchors.fill: parent
        keys: ["application/x-gxde-desk-item"]
        onEntered: drag => {
            drag.accepted = tile.store.portalReady && !tile.store.portalBusy
                && tile.store.internalItemId(drag.getDataAsString("application/x-gxde-desk-item")) !== ""
        }
        onDropped: drop => {
            const moved = tile.store.reorderDrop(drop.getDataAsString("application/x-gxde-desk-item"), tile.itemIndex)
            drop.accepted = moved
            if (moved)
                drop.acceptProposedAction()
        }
    }
}
