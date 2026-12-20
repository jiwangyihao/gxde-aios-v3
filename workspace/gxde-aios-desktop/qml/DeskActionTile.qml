import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "Glyphs.js" as Glyphs
import "ShellMetrics.js" as Metrics

GX.Button {
    id: actionTile
    required property var store
    required property string actionId
    required property string title
    property string displayTitle: title
    property bool showGlyph: !highlighted
    property bool acceptsDrop: true
    property var activate: () => store.runActions(selectedIds, actionId, actionTile.Window.window)
    property string detail: ""
    property var selectedIds: []
    property bool showDetail: highlighted
    property bool dragHovered: false
    property string glyph: actionId.indexOf("copy") === 0 ? "copy"
        : ({ ask: "send", summarize: "menu", translate: "edit", open: "portal", save_as: "folder",
             download: "down", trim: "edit", extract_links: "attach", segment: "code", todo: "todo",
             ocr: "image", describe: "image", inspect_file: "about" })[actionId] || "extensions"
    signal rejected(string reason)
    readonly property color ink: !enabled ? GX.GxdePalette.textDisabled
        : highlighted ? (GX.GxdePalette.dark ? "#d9e8ff" : "#214577") : GX.GxdePalette.text

    implicitWidth: Math.max(Metrics.controlHeight, implicitContentWidth + leftPadding + rightPadding)
    implicitHeight: Math.max(Metrics.controlHeight, actionContent.implicitHeight + topPadding + bottomPadding)
    horizontalPadding: Metrics.spaceS
    padding: highlighted ? 0 : Metrics.spaceXS
    leftPadding: horizontalPadding
    rightPadding: horizontalPadding
    topPadding: padding
    bottomPadding: padding
    font.pixelSize: Metrics.bodySize
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    checked: dragHovered
    Accessible.name: title
    Accessible.description: !acceptsDrop ? title
        : detail ? qsTr("%1\n点击可处理选中的暂存内容，也可将原始文件、图片或文本拖到此处。").arg(detail)
                 : qsTr("点击可处理选中的暂存内容，也可将原始文件、图片或文本拖到此处。")
    text: title
    onEnabledChanged: if (!enabled) dragHovered = false
    onVisibleChanged: if (!visible) dragHovered = false
    onClicked: {
        if (selectedIds.length === 0) {
            rejected(qsTr("未执行操作。请先选择暂存内容，或将原始文件、图片或文本拖到此处。"))
        } else {
            if (!activeFocus) forceActiveFocus(Qt.MouseFocusReason)
            activate()
        }
    }
    background: Rectangle {
        radius: actionTile.highlighted ? 10 : Math.min(height / 2, 14)
        color: actionTile.highlighted
            ? (GX.GxdePalette.dark ? "#263146" : "#e2edfc")
            : (GX.GxdePalette.dark ? "#2f2f32" : Qt.alpha(GX.GxdePalette.text, 0.07))
        border.width: actionTile.visualFocus || actionTile.dragHovered ? Metrics.focusWidth : actionTile.highlighted ? 1 : 0
        border.color: actionTile.visualFocus || actionTile.dragHovered ? GX.GxdePalette.highlight : Qt.alpha(actionTile.ink, 0.2)
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            color: GX.GxdePalette.highlight
            opacity: !actionTile.enabled ? 0 : actionTile.down || actionTile.dragHovered ? 0.22 : actionTile.hovered ? 0.12 : 0
        }
    }
    contentItem: RowLayout {
        id: actionContent
        spacing: Metrics.spaceXS
        Canvas {
            visible: actionTile.showGlyph
            implicitWidth: 14; implicitHeight: 14
            Accessible.ignored: true
            antialiasing: true
            readonly property string outline: Glyphs.paths[actionTile.dragHovered ? "down" : actionTile.glyph] || ""
            readonly property color ink: actionTile.ink
            onOutlineChanged: requestPaint()
            onInkChanged: requestPaint()
            // A bounded image node respects the viewport clip on the software backend.
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                ctx.save()
                ctx.scale(width / 24, height / 24)
                ctx.strokeStyle = ink
                ctx.lineWidth = 1.8
                ctx.lineCap = "round"
                ctx.lineJoin = "round"
                ctx.path = outline
                ctx.stroke()
                ctx.restore()
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: Metrics.spaceXS / 2
            GX.Label {
                objectName: "deskActionTitle"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                // Reserve the GXDE CJK line box per wrapped line without capping taller fonts.
                Layout.minimumHeight: Qt.platform.os === "linux" ? lineCount * Math.ceil(font.pixelSize * 1.45) : -1
                verticalAlignment: Qt.platform.os === "linux" ? Text.AlignVCenter : Text.AlignTop
                text: actionTile.displayTitle
                horizontalAlignment: actionTile.showGlyph ? Text.AlignLeft : Text.AlignHCenter
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pixelSize: Metrics.smallSize
                font.weight: Font.Medium
                color: actionTile.ink
                Accessible.ignored: true
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                visible: actionTile.showDetail && actionTile.detail !== ""
                text: actionTile.detail
                textFormat: Text.PlainText
                elide: Text.ElideRight
                font.pixelSize: Metrics.captionSize
                color: actionTile.ink
                Accessible.ignored: true
            }
        }
    }
    GX.ToolTip {
        padding: Metrics.spaceM
        margins: Metrics.spaceM
        y: -implicitHeight - Metrics.spaceS
        font.pixelSize: Metrics.smallSize
        visible: actionTile.hovered || actionTile.visualFocus
        text: actionTile.title + (actionTile.detail ? "\n" + actionTile.detail : "")
            + (actionTile.acceptsDrop ? "\n" + qsTr("点击处理选中的暂存内容，或拖入原始文件、图片或文本") : "")
        delay: 500
    }
    AttachmentDrop {
        anchors.fill: parent
        enabled: actionTile.enabled && actionTile.acceptsDrop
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
