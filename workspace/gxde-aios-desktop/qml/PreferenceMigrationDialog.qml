import QtQuick
import QtQuick.Templates as T
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    objectName: "preferenceMigrationDialog"
    required property var migration
    required property rect availableArea
    function frameExtent(preferred, ownerExtent, available) {
        const shadow = 2 * shadowRadius
        // When the work area limits the frame, do not subtract the owner's margins again.
        if (available > 0 && available < preferred + shadow)
            return Math.max(1, available - shadow)
        return ownerExtent > 0 ? Math.min(preferred, Math.max(280, ownerExtent - shadow - 32)) : preferred
    }
    frameWidth: frameExtent(560, transientParent?.width ?? 0, availableArea.width)
    frameHeight: frameExtent(520, transientParent?.height ?? 0, availableArea.height)
    title: qsTr("旧版偏好迁移预览")
    modality: Qt.WindowModal
    function showSummary() {
        scroll.scrollTo(scroll.originY)
        cancelButton.forceActiveFocus(Qt.PopupFocusReason)
    }
    function fitPosition() {
        if (!visible || availableArea.width <= 0 || availableArea.height <= 0) return
        x = Math.max(availableArea.x, Math.min(x, availableArea.x + availableArea.width - width))
        y = Math.max(availableArea.y, Math.min(y, availableArea.y + availableArea.height - height))
    }
    onOpened: { fitPosition(); showSummary() }
    onAvailableAreaChanged: if (visible) Qt.callLater(fitPosition)
    onWidthChanged: if (visible) Qt.callLater(fitPosition)
    onHeightChanged: if (visible) Qt.callLater(fitPosition)

    Connections {
        target: dialog.migration
        function onPreviewReady() {
            panelChoice.checked = false
            todoChoice.checked = false
            dialog.open()
        }
    }
    onClosed: migration.dismiss()

    component PreferenceChoice: GX.CheckBox {
        id: choice
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Accessible.name: text
        contentItem: GX.Label {
            leftPadding: choice.mirrored ? 0 : choice.indicator.width + choice.spacing
            rightPadding: choice.mirrored ? choice.indicator.width + choice.spacing : 0
            text: choice.text
            font: choice.font
            color: choice.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            verticalAlignment: Text.AlignVCenter
            Accessible.ignored: true
        }
    }

    ColumnLayout {
        id: content
        anchors.fill: parent
        spacing: Metrics.spaceM
        Keys.onPressed: event => {
            if (event.modifiers !== Qt.NoModifier || scroll.contentHeight <= scroll.height) return
            switch (event.key) {
            case Qt.Key_PageUp:   scroll.scrollTo(scroll.contentY - scroll.height); break
            case Qt.Key_PageDown: scroll.scrollTo(scroll.contentY + scroll.height); break
            case Qt.Key_Home:     scroll.scrollTo(scroll.originY); break
            case Qt.Key_End:      scroll.scrollTo(scroll.originY + scroll.contentHeight); break
            default: return
            }
            event.accepted = true
        }
        Flickable {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumWidth: 0
            Layout.minimumHeight: 0
            contentWidth: width
            contentHeight: choices.implicitHeight
            flickableDirection: Flickable.VerticalFlick
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            T.ScrollBar.vertical: GX.ScrollBar {
                id: previewBar
                policy: scroll.contentHeight > scroll.height ? T.ScrollBar.AlwaysOn : T.ScrollBar.AlwaysOff
            }
            function scrollTo(y) {
                cancelFlick()
                contentY = Math.max(originY, Math.min(y, originY + contentHeight - height))
            }
            function revealFocusedChoice() {
                const choice = dialog.activeFocusItem
                if (!dialog.visible || (choice !== panelChoice && choice !== todoChoice)) return
                const top = choice.mapToItem(contentItem, 0, 0).y
                scrollTo(Math.min(top, Math.max(contentY, top + choice.height - height)))
            }
            onWidthChanged: Qt.callLater(revealFocusedChoice)
            onHeightChanged: Qt.callLater(revealFocusedChoice)
            onContentHeightChanged: Qt.callLater(revealFocusedChoice)
            ColumnLayout {
                id: choices
                x: previewBar.mirrored ? previewBar.implicitWidth : 0
                width: Math.max(0, scroll.width - previewBar.implicitWidth)
                spacing: Metrics.spaceM
                GX.Label {
                    Layout.fillWidth: true
                    text: dialog.migration.summary
                    Accessible.name: text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
                PreferenceChoice {
                    id: panelChoice
                    objectName: "migrateFullscreenChoice"
                    text: qsTr("迁移全屏隐藏传送门")
                    enabled: dialog.migration.panelEligible
                    onActiveFocusChanged: if (activeFocus) scroll.revealFocusedChoice()
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("全屏偏好：%1").arg(dialog.migration.panelReason)
                    textFormat: Text.PlainText; Accessible.name: text
                    wrapMode: Text.Wrap
                }
                PreferenceChoice {
                    id: todoChoice
                    objectName: "migrateTodoChoice"
                    text: qsTr("迁移待办窗口置顶")
                    enabled: dialog.migration.todoEligible
                    onActiveFocusChanged: if (activeFocus) scroll.revealFocusedChoice()
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("待办偏好：%1").arg(dialog.migration.todoReason)
                    textFormat: Text.PlainText; Accessible.name: text
                    wrapMode: Text.Wrap
                }
                GX.Label {
                    objectName: "migrationCapacityNotice"
                    Layout.fillWidth: true
                    visible: dialog.migration.capacityNotice
                    text: qsTr("迁移不会更改暂存容量或移除条目。容量已满时，新条目可能无法加入。")
                    textFormat: Text.PlainText; Accessible.name: text
                    wrapMode: Text.Wrap
                }
            }
        }
        GridLayout {
            id: actions
            readonly property bool stacked: applyButton.visible
                && cancelButton.implicitWidth + columnSpacing + applyButton.implicitWidth > content.width
            columns: stacked ? 1 : 2
            columnSpacing: Metrics.spaceM
            rowSpacing: Metrics.spaceS
            Layout.alignment: Qt.AlignRight
            Layout.fillWidth: stacked
            Layout.minimumWidth: 0
            GX.Button {
                id: cancelButton
                Layout.fillWidth: actions.stacked
                objectName: "cancelPreferenceMigration"
                text: dialog.migration.finished ? qsTr("关闭迁移结果") : qsTr("取消迁移")
                Accessible.name: text
                onClicked: dialog.reject()
            }
            GX.Button {
                id: applyButton
                Layout.fillWidth: actions.stacked
                highlighted: true
                objectName: "applySelectedPreferences"
                text: qsTr("应用所选偏好"); Accessible.name: text
                visible: !dialog.migration.finished
                enabled: (panelChoice.checked && dialog.migration.panelEligible)
                         || (todoChoice.checked && dialog.migration.todoEligible)
                onClicked: {
                    const panel = panelChoice.checked && dialog.migration.panelEligible
                    const todo = todoChoice.checked && dialog.migration.todoEligible
                    if (!dialog.migration.finished && (panel || todo)) {
                        dialog.migration.apply(panel, todo)
                        dialog.showSummary()
                    }
                }
            }
        }
    }
}
