import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    objectName: "preferenceMigrationDialog"
    required property var migration
    frameWidth: Math.max(280, Math.min(560, transientParent ? transientParent.width - 2 * shadowRadius - 32 : 560))
    frameHeight: Math.max(280, Math.min(520, transientParent ? transientParent.height - 2 * shadowRadius - 32 : 520))
    title: qsTr("旧版偏好迁移预览")
    modality: Qt.WindowModal
    function showSummary() {
        previewBar.position = 0
        cancelButton.forceActiveFocus(Qt.PopupFocusReason)
    }
    onOpened: showSummary()

    Connections {
        target: dialog.migration
        function onPreviewReady() {
            panelChoice.checked = false
            todoChoice.checked = false
            dialog.open()
        }
    }
    onClosed: migration.dismiss()

    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceM
        Keys.onPressed: event => {
            if (event.modifiers !== Qt.NoModifier || previewBar.size >= 1) return
            const last = 1 - previewBar.size
            switch (event.key) {
            case Qt.Key_PageUp:   previewBar.position = Math.max(0, previewBar.position - previewBar.size); break
            case Qt.Key_PageDown: previewBar.position = Math.min(last, previewBar.position + previewBar.size); break
            case Qt.Key_Home:     previewBar.position = 0; break
            case Qt.Key_End:      previewBar.position = last; break
            default: return
            }
            event.accepted = true
        }
        ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            leftPadding: mirrored ? previewBar.implicitWidth : 0
            rightPadding: mirrored ? 0 : previewBar.implicitWidth
            ScrollBar.vertical: GX.ScrollBar {
                id: previewBar
                parent: scroll
                x: scroll.mirrored ? 0 : scroll.width - width
                y: scroll.topPadding
                height: scroll.availableHeight
                visible: size < 1
            }
            function revealChoice(choice) {
                const view = contentItem
                const y = choice.mapToItem(view, 0, 0).y
                if (y < 0) view.contentY += y
                else if (y + choice.height > view.height) view.contentY += y + choice.height - view.height
            }
            ColumnLayout {
                width: scroll.availableWidth
                spacing: Metrics.spaceM
                GX.Label {
                    Layout.fillWidth: true
                    text: dialog.migration.summary
                    Accessible.name: text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
                GX.CheckBox {
                    id: panelChoice
                    objectName: "migrateFullscreenChoice"
                    text: qsTr("迁移全屏隐藏传送门"); Accessible.name: text
                    enabled: dialog.migration.panelEligible
                    onActiveFocusChanged: if (activeFocus) scroll.revealChoice(panelChoice)
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("全屏偏好：%1").arg(dialog.migration.panelReason)
                    textFormat: Text.PlainText; Accessible.name: text
                    wrapMode: Text.Wrap
                }
                GX.CheckBox {
                    id: todoChoice
                    objectName: "migrateTodoChoice"
                    text: qsTr("迁移待办窗口置顶"); Accessible.name: text
                    enabled: dialog.migration.todoEligible
                    onActiveFocusChanged: if (activeFocus) scroll.revealChoice(todoChoice)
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
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            GX.Button {
                id: cancelButton
                objectName: "cancelPreferenceMigration"
                text: dialog.migration.finished ? qsTr("关闭迁移结果") : qsTr("取消迁移")
                Accessible.name: text
                onClicked: dialog.reject()
            }
            GX.Button {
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
