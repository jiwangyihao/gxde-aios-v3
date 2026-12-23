import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

DeskItemCard {
    id: tile
    required property var store
    required property var entry
    required property int itemIndex
    property bool selected: false
    property bool listOnly: false
    property bool compactRow: false
    function overGrip(source, point) {
        return dragSource.enabled && grip.contains(grip.mapFromItem(source, point))
    }
    signal nativeDragStarted(Item source)
    readonly property bool canPreview: !entry.inspectOnly && (entry.kind === "image" || entry.kind === "text"
        || entry.kind === "link" || entry.mime.indexOf("text/") === 0 || entry.mime === "application/json")
    readonly property string typeName: {
        switch (entry.kind) {
        case "text": return qsTr("文本")
        case "link": return qsTr("链接")
        case "folder": return qsTr("文件夹")
        case "image": return qsTr("图片")
        default: return qsTr("文件")
        }
    }
    readonly property string typeGlyph: ({ text: "text", link: "link", folder: "folder", image: "image" })[entry.kind] || "file"
    readonly property string storageDescription: !entry.available ? entry.availabilityError
        : entry.owned ? (entry.storageState === "saved-original-source-missing" ? qsTr("源路径失效 · 已保存原件") : qsTr("已保存原件"))
        : entry.kind === "text" || entry.kind === "link" ? qsTr("已暂存原文") : qsTr("链接到原文件")
    function formatSubtitle(detail: string): string {
        return qsTr("%1 · %2").arg(typeName).arg(detail)
    }
    readonly property string subtitle: formatSubtitle(entry.available && (entry.kind === "text" || entry.kind === "link")
        ? entry.text.slice(0, 120).replace(/\s+/g, " ") : storageDescription)
    readonly property bool keyboardFocus: check.visualFocus || preview.visualFocus || pin.visualFocus || more.visualFocus
    readonly property bool revealTools: !compactRow || rowHover.hovered || keyboardFocus || entry.pinned || dragSource.dragging
    readonly property bool compactImage: compactRow && !listOnly && entry.kind === "image"
    signal activated()
    signal selectionToggled()
    signal rowStep(int delta, bool moving)
    function focusCheck(reason) { check.forceActiveFocus(reason) }
    signal contextRequested(Item anchor)
    signal previewRequested(Item source, bool keyboard)

    onContextMenuRequested: tile.contextRequested(more)
    // Menu keys bubble from every focusable control in the row.
    Keys.onPressed: event => {
        if ((event.key === Qt.Key_Menu && event.modifiers === Qt.NoModifier)
                || (event.key === Qt.Key_F10 && event.modifiers === Qt.ShiftModifier)) {
            tile.contextMenuRequested()
            event.accepted = true
        }
    }

    objectName: "deskItem_" + entry.id
    implicitWidth: 320
    implicitHeight: Math.max(Metrics.rowHeight + 2 * Metrics.spaceM,
                             rowContent.implicitHeight + topPadding + bottomPadding)
    padding: Metrics.spaceS
    leftPadding: compactRow || rowContent.tight ? 0 : padding
    rightPadding: leftPadding
    Accessible.role: Accessible.ListItem
    Accessible.name: {
        const name = entry.pinned ? qsTr("%1，已固定").arg(entry.name) : entry.name
        return entry.available ? name : qsTr("%1，原件不可用").arg(name)
    }
    Accessible.description: qsTr("%1。%2。勾选后用上、下方向键浏览，Alt+上、下方向键重排；内容操作菜单可复制、预览或移除。").arg(typeName).arg(storageDescription)
    background: Rectangle {
        radius: Metrics.radiusL
        color: !tile.enabled ? GX.GxdePalette.settingsTile
            : rowMouse.pressed ? GX.GxdePalette.settingsTilePress
            : reorder.containsDrag || tile.selected ? GX.GxdePalette.settingsNavSelected
            : rowHover.hovered ? GX.GxdePalette.settingsTileHover : "transparent"
        border.color: GX.GxdePalette.highlight
        // GXTK7 paints focus on the individual control, not the selected row.
        border.width: reorder.containsDrag ? Metrics.focusWidth : 0
    }

    contentItem: Item {
        implicitWidth: rowContent.implicitWidth
        implicitHeight: rowContent.implicitHeight
        Keys.onTabPressed: event => {
            event.accepted = activeFocus
            if (event.accepted) tile.focusCheck(Qt.TabFocusReason)
        }
        HoverHandler { id: rowHover }
        MouseArea {
            id: rowMouse
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton | Qt.RightButton
            onClicked: mouse => {
                if (mouse.button === Qt.RightButton)
                    tile.contextRequested(null)
                else
                    tile.activated()
            }
        }

        GridLayout {
            id: rowContent
            // Reserve a legible name before assigning it the space left by the five controls.
            readonly property real controlsWidth: check.Layout.preferredWidth + preview.implicitWidth
                + pin.implicitWidth + more.implicitWidth + grip.implicitWidth + 4 * Metrics.spaceXS
            readonly property bool stacked: !tile.compactRow && width < controlsWidth + Metrics.spaceXS + 8 * Metrics.bodySize
            readonly property bool tight: !tile.compactRow && !tile.listOnly && tile.width < controlsWidth + 2 * tile.padding
            readonly property bool wrapActions: tight && width < 5 * Metrics.compactHeight
            readonly property int actionRow: wrapActions ? 2 : stacked ? 1 : 0
            readonly property int actionColumn: wrapActions ? 0 : stacked ? 2 : 3
            anchors.fill: parent
            columns: tile.listOnly ? 4 : wrapActions ? 3 : stacked ? 5 : 6
            columnSpacing: tight && !wrapActions ? 0 : Metrics.spaceXS
            rowSpacing: Metrics.spaceXS
            GX.CheckBox {
                id: check
                objectName: "deskSelection_" + tile.entry.id
                Layout.row: rowContent.stacked ? 1 : 0
                Layout.column: 0
                Layout.preferredWidth: Metrics.compactHeight
                Layout.preferredHeight: Metrics.compactHeight
                padding: Metrics.spaceXS
                topPadding: padding
                hoverEnabled: true
                checked: tile.selected
                focusPolicy: Qt.StrongFocus
                Accessible.name: qsTr("选择 %1").arg(tile.entry.name)
                Accessible.description: qsTr("方向键浏览，Alt+上、下移动已选项；菜单键或 Shift+F10 打开内容操作。")
                onClicked: {
                    // GXTK7 draws the checkbox focus asset even for mouse focus.
                    if (!visualFocus)
                        tile.contentItem.forceActiveFocus(Qt.MouseFocusReason)
                    tile.selectionToggled()
                }
                Keys.onPressed: event => {
                    if ((event.key !== Qt.Key_Up && event.key !== Qt.Key_Down)
                        || (event.modifiers !== Qt.NoModifier && event.modifiers !== Qt.AltModifier)) return
                    tile.rowStep(event.key === Qt.Key_Up ? -1 : 1, event.modifiers === Qt.AltModifier)
                    event.accepted = true
                }
            }
            GX.ToolButton {
                id: preview
                objectName: "deskPreview_" + tile.entry.id
                Layout.row: rowContent.stacked ? 1 : 0
                Layout.column: 1
                Layout.preferredWidth: rowContent.tight && !rowContent.wrapActions
                    ? Math.min(implicitWidth, rowContent.width - 4 * Metrics.compactHeight) : implicitWidth
                implicitWidth: Metrics.controlHeight + Metrics.spaceXS
                implicitHeight: implicitWidth
                enabled: tile.canPreview
                focusPolicy: Qt.StrongFocus
                hoverEnabled: true
                padding: Metrics.spaceXS / 2
                horizontalPadding: padding
                leftPadding: horizontalPadding
                rightPadding: horizontalPadding
                topPadding: padding
                bottomPadding: padding
                Accessible.name: (tile.canPreview ? qsTr("预览 %1") : qsTr("暂存内容类型 %1")).arg(tile.entry.name)
                Accessible.description: tile.entry.kind === "text" || tile.entry.kind === "link"
                    ? qsTr("打开完整原文，可选择复制或编辑文本。") : qsTr("查看原始内容，不改变原件。")
                property bool keyboardPress: false
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Space || event.key === Qt.Key_Select)
                        keyboardPress = true
                    event.accepted = false
                }
                onCanceled: keyboardPress = false
                onClicked: {
                    tile.previewRequested(preview, keyboardPress)
                    keyboardPress = false
                }
                contentItem: Rectangle {
                    radius: Metrics.radiusS
                    color: tile.entry.kind === "image" && thumbnail.status === Image.Ready ? "transparent" : GX.GxdePalette.settingsTile
                    clip: true
                    Image {
                        id: thumbnail
                        objectName: "deskThumbnail_" + tile.entry.id
                        anchors.fill: parent
                        anchors.margins: tile.compactRow ? 0 : Metrics.spaceXS / 2
                        source: tile.entry.kind === "image" && tile.entry.available ? tile.entry.url : ""
                        sourceSize.width: Math.ceil(width * 2)
                        sourceSize.height: Math.ceil(height * 2)
                        asynchronous: true
                        cache: false
                        Accessible.role: Accessible.Graphic
                        Accessible.name: qsTr("暂存缩略图 %1").arg(tile.entry.name)
                        fillMode: Image.PreserveAspectFit
                    }
                    AppGlyph {
                        anchors.centerIn: parent
                        width: Metrics.iconSize + Metrics.spaceS
                        height: width
                        visible: thumbnail.status !== Image.Ready
                        glyph: tile.typeGlyph
                        color: tile.enabled && tile.entry.available ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                    }
                }
                GX.ToolTip {
                    padding: Metrics.spaceM
                    margins: Metrics.spaceM
                    y: -implicitHeight - Metrics.spaceS
                    font.pixelSize: Metrics.smallSize
                    visible: preview.hovered || preview.visualFocus
                    text: preview.Accessible.name
                    delay: 500
                }
            }
            ColumnLayout {
                Layout.row: 0
                Layout.column: rowContent.stacked ? 0 : 2
                Layout.columnSpan: rowContent.stacked ? rowContent.columns : 1
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                // Keep the stacked row at the GXDE CJK line spacing even with Latin fallback metrics.
                Layout.minimumHeight: Qt.platform.os === "linux" && rowContent.stacked
                    ? Math.ceil((Metrics.bodySize + Metrics.captionSize) * 1.45) + spacing : -1
                Layout.leftMargin: tile.compactImage ? Metrics.spaceXS : 0
                // Ink can extend into the unpainted pin gutter until the row tools are revealed.
                Layout.rightMargin: tile.compactImage && !tile.revealTools ? -pin.implicitWidth / 2 : 0
                spacing: Metrics.spaceXS / 2
                GX.Label {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: tile.entry.name
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    font.pixelSize: Metrics.bodySize
                    font.weight: Font.Medium
                    color: tile.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                    Accessible.ignored: true
                }
                GX.Label {
                    id: detailsLabel
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: tile.compactRow && tile.entry.available ? tile.typeName : tile.subtitle
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    font.pixelSize: Metrics.captionSize
                    color: !tile.enabled ? GX.GxdePalette.textDisabled
                        : !tile.entry.available ? GX.GxdePalette.highlight : GX.GxdePalette.dialogMessage
                    Accessible.ignored: true
                    HoverHandler { id: detailsHover }
                    GX.ToolTip {
                        padding: Metrics.spaceM
                        margins: Metrics.spaceM
                        y: -implicitHeight - Metrics.spaceS
                        font.pixelSize: Metrics.smallSize
                        visible: detailsHover.hovered
                        text: tile.formatSubtitle(tile.storageDescription)
                        delay: 500
                    }
                }
            }
            ActionIconButton {
                id: pin
                visible: !tile.listOnly
                opacity: tile.revealTools ? 1 : 0
                objectName: "deskPin_" + tile.entry.id
                Layout.row: rowContent.actionRow
                Layout.column: rowContent.actionColumn
                implicitWidth: tile.compactRow ? 24 : Metrics.compactHeight
                implicitHeight: Metrics.compactHeight
                glyph: "pin"
                text: (tile.entry.pinned ? qsTr("取消固定 %1") : qsTr("固定 %1")).arg(tile.entry.name)
                checked: tile.entry.pinned
                Accessible.name: text
                enabled: tile.store.portalReady && !tile.store.portalBusy
                onClicked: tile.store.setPinned(tile.entry.id, !tile.entry.pinned)
            }
            ActionIconButton {
                id: more
                visible: !tile.listOnly
                opacity: tile.revealTools ? 1 : 0
                objectName: "deskMore_" + tile.entry.id
                Layout.row: rowContent.actionRow
                Layout.column: rowContent.actionColumn + 1
                implicitWidth: tile.compactRow ? 24 : Metrics.compactHeight
                implicitHeight: Metrics.compactHeight
                glyph: "more"
                text: qsTr("内容操作 %1").arg(tile.entry.name)
                Accessible.name: text
                Accessible.description: qsTr("打开复制原文或原件、预览、固定、上移、下移与移除菜单。")
                onClicked: tile.contextRequested(more)
            }
            Rectangle {
                id: grip
                opacity: tile.listOnly || tile.revealTools ? 1 : 0
                Layout.row: rowContent.actionRow
                Layout.column: tile.listOnly ? 3 : rowContent.actionColumn + 2
                implicitWidth: tile.compactRow ? 24 : Metrics.compactHeight
                implicitHeight: Metrics.controlHeight + Metrics.spaceXS
                radius: Metrics.radiusM
                color: !dragSource.enabled ? GX.GxdePalette.settingsTile
                    : dragSource.dragging ? GX.GxdePalette.settingsNavSelected
                    : dragHover.hovered ? GX.GxdePalette.settingsTileHover : "transparent"
                border.width: dragSource.dragging ? 1 : 0
                border.color: GX.GxdePalette.highlight
                HoverHandler { id: dragHover }
                AppGlyph {
                    anchors.centerIn: parent
                    glyph: "drag"
                    color: !dragSource.enabled ? GX.GxdePalette.textDisabled
                        : dragSource.dragging ? GX.GxdePalette.highlight : GX.GxdePalette.dialogMessage
                }
                DeskDragSource {
                    id: dragSource
                    objectName: "deskDrag_" + tile.entry.id
                    anchors.fill: parent
                    enabled: tile.entry.available || tile.entry.fetchable
                    store: tile.store
                    itemId: tile.entry.id
                    Accessible.name: qsTr("拖出原始内容 %1").arg(tile.entry.name)
                    Accessible.description: qsTr("拖动可排序或送往应用；也可在内容操作菜单中上移或下移。")
                    onClicked: tile.activated()
                    onDragStarted: tile.nativeDragStarted(dragSource)
                }
                GX.ToolTip {
                    padding: Metrics.spaceM
                    margins: Metrics.spaceM
                    x: tile.listOnly ? -implicitWidth - Metrics.spaceM : (grip.width - implicitWidth) / 2
                    y: -implicitHeight - Metrics.spaceS
                    font.pixelSize: Metrics.smallSize
                    visible: dragHover.hovered && !dragSource.dragging
                    text: dragSource.enabled ? qsTr("拖出原始内容，也可拖动排序") : qsTr("原件不可用")
                    delay: 500
                }
            }
        }
        DropArea {
            id: reorder
            parent: tile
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
}
