import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

PortalDialog {
    id: dialog
    objectName: "deskSegmentDialog"
    required property var portalWindow
    required property var placement
    signal copyRequested(string text)
    title: qsTr("分词")
    transientParent: portalWindow
    property rect workArea
    frameWidth: Math.max(1, Math.min(560, (workArea.width || Screen.desktopAvailableWidth) - 2 * shadowRadius))
    frameHeight: Math.max(1, Math.min(420, (workArea.height || Screen.desktopAvailableHeight) - 2 * shadowRadius))

    property var words: []
    property int selectedCount: 0
    property string feedback: ""
    property Item requestedSource: null
    property string requestedId: ""

    function requestItem(itemId, source) {
        requestedId = itemId
        requestedSource = source
        if (!portalWindow.store.runAction(itemId, "segment", portalWindow)) requestedSource = null
    }
    function preview(text, source) {
        requestedId = ""
        requestedSource = source
        if (!portalWindow.store.segmentText(text)) requestedSource = null
    }
    Connections {
        target: dialog.portalWindow.store
        function onSegmentationReady(words, itemId) {
            const source = dialog.requestedId === itemId ? dialog.requestedSource : null
            dialog.requestedSource = null
            const owner = source?.Window.window || dialog.portalWindow
            if (!owner.visible) return
            dialog.transientParent = owner
            dialog.workArea = dialog.placement.workAreaFor(owner)
            dialog.words = words
            dialog.selectedCount = 0
            dialog.feedback = ""
            viewport.contentY = 0
            dialog.openReader(source || owner.activeFocusItem)
            const area = dialog.workArea
            if (dialog.placement.positionSupported && area.width > 0 && area.height > 0) {
                dialog.x = Math.max(area.x, Math.min(dialog.x, area.x + area.width - dialog.width))
                dialog.y = Math.max(area.y, Math.min(dialog.y, area.y + area.height - dialog.height))
            }
            if (chips.count) chips.itemAt(0).forceActiveFocus(Qt.PopupFocusReason)
            else closeButton.forceActiveFocus(Qt.PopupFocusReason)
        }
    }
    onClosed: { words = []; selectedCount = 0; feedback = "" }
    function setAll(value) {
        feedback = ""
        for (let i = 0; i < chips.count; ++i) chips.itemAt(i).checked = value
    }
    function copySelection() {
        if (!selectedCount) { feedback = qsTr("还没有选中词语"); return }
        const selected = []
        for (let i = 0; i < chips.count; ++i) {
            const chip = chips.itemAt(i)
            if (chip.checked) selected.push(chip.text)
        }
        copyRequested(selected.join(" "))
        feedback = qsTr("已复制 %1 个").arg(selected.length)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceM
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("按住并滑过词语可以连续选择，选中后复制。")
            wrapMode: Text.Wrap
        }
        Flickable {
            id: viewport
            objectName: "deskSegmentViewport"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            contentWidth: width
            contentHeight: wordFlow.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            ScrollBar.vertical: GX.ScrollBar { id: bar }
            Flow {
                id: wordFlow
                x: LayoutMirroring.enabled ? bar.width : 0
                width: Math.max(1, viewport.width - bar.width)
                spacing: Metrics.spaceS
                Repeater {
                    id: chips
                    model: dialog.words
                    delegate: GX.Button {
                        id: chip
                        required property int index
                        required property var modelData
                        objectName: "deskSegmentWord_" + index
                        text: modelData.text
                        checkable: true
                        focusPolicy: Qt.StrongFocus
                        Accessible.role: Accessible.CheckBox
                        Accessible.name: text
                        Accessible.description: qsTr("原文 UTF-16：[%1, %2)").arg(modelData.start).arg(modelData.end)
                        Accessible.checked: checked
                        horizontalPadding: 10
                        verticalPadding: 3
                        width: Math.min(implicitWidth, wordFlow.width)
                        implicitWidth: label.implicitWidth + leftPadding + rightPadding
                        implicitHeight: Math.max(Metrics.compactHeight, label.implicitHeight + topPadding + bottomPadding)
                        onCheckedChanged: {
                            dialog.selectedCount += checked ? 1 : -1
                            dialog.feedback = ""
                        }
                        onActiveFocusChanged: if (activeFocus) {
                            if (y < viewport.contentY) viewport.contentY = y
                            else if (y + height > viewport.contentY + viewport.height)
                                viewport.contentY = Math.max(0, Math.min(y, y + height - viewport.height))
                        }
                        background: Rectangle {
                            radius: Math.min(11, height / 2)
                            color: chip.checked ? GX.GxdePalette.highlight
                                : chip.hovered ? GX.GxdePalette.settingsTileHover : GX.GxdePalette.settingsTile
                            border.width: chip.visualFocus ? Metrics.focusWidth : 1
                            border.color: chip.visualFocus && chip.checked ? chip.palette.highlightedText
                                : chip.visualFocus ? GX.GxdePalette.highlight : GX.GxdePalette.frameBorder
                        }
                        contentItem: GX.Label {
                            id: label
                            text: chip.text
                            font: chip.font
                            color: chip.checked ? chip.palette.highlightedText : GX.GxdePalette.text
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            Accessible.ignored: true
                        }
                    }
                }
            }
            // Own the left-button gesture across delegates; gaps and revisits do not toggle a word twice.
            MouseArea {
                x: wordFlow.x
                width: wordFlow.width
                height: wordFlow.implicitHeight
                acceptedButtons: Qt.LeftButton
                cursorShape: Qt.PointingHandCursor
                preventStealing: true
                property bool paintValue: false
                function at(x, y) { return wordFlow.childAt(x, y) }
                onPressed: mouse => {
                    const chip = at(mouse.x, mouse.y)
                    if (!chip) { mouse.accepted = false; return }
                    paintValue = !chip.checked
                    chip.forceActiveFocus(Qt.MouseFocusReason)
                    chip.checked = paintValue
                }
                onPositionChanged: mouse => {
                    if (!pressed) return
                    const chip = at(mouse.x, mouse.y)
                    if (chip) chip.checked = paintValue
                }
            }
        }
        GridLayout {
            Layout.fillWidth: true
            columns: width >= commands.implicitWidth + outcome.implicitWidth + columnSpacing ? 2 : 1
            columnSpacing: Metrics.spaceM
            rowSpacing: Metrics.spaceXS
            RowLayout {
                id: commands
                spacing: Metrics.spaceS
                PortalDialogButton { text: qsTr("全选"); onClicked: dialog.setAll(true) }
                PortalDialogButton { text: qsTr("清空"); onClicked: dialog.setAll(false) }
            }
            RowLayout {
                id: outcome
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: Metrics.spaceM
                GX.Label {
                    objectName: "deskSegmentCount"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    horizontalAlignment: Text.AlignRight
                    wrapMode: Text.Wrap
                    text: dialog.feedback || qsTr("已选 %1 个").arg(dialog.selectedCount)
                }
                PortalDialogButton { text: qsTr("复制选中"); highlighted: true; onClicked: dialog.copySelection() }
            }
        }
    }
    footerData: PortalDialogButton {
        id: closeButton
        text: qsTr("关闭")
        onClicked: dialog.close()
    }
}
