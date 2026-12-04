import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: dialog
    objectName: "preferenceMigrationDialog"
    required property var migration
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(560, parent.width - 32)
    title: qsTr("旧版偏好迁移预览")
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape

    Connections {
        target: dialog.migration
        function onPreviewReady() {
            panelChoice.checked = false
            todoChoice.checked = false
            dialog.open()
        }
    }
    onClosed: migration.dismiss()

    contentItem: ColumnLayout {
        spacing: GX.Theme.spaceM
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
        }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("待办偏好：%1").arg(dialog.migration.todoReason)
            textFormat: Text.PlainText; Accessible.name: text
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true
            visible: dialog.migration.capacityNotice
            text: qsTr("暂存容量仅作说明：旧版满额会逐出尾项；桌面使用固定容量，插件按分区拒绝超额。不会更改限额或移除条目。")
            textFormat: Text.PlainText; Accessible.name: text
            wrapMode: Text.Wrap
        }
    }
    footer: RowLayout {
        Item { Layout.fillWidth: true }
        GX.Button {
            objectName: "cancelPreferenceMigration"
            text: dialog.migration.finished ? qsTr("关闭迁移结果") : qsTr("取消迁移")
            Accessible.name: text
            onClicked: dialog.close()
        }
        GX.PrimaryButton {
            objectName: "applySelectedPreferences"
            text: qsTr("应用所选偏好"); Accessible.name: text
            visible: !dialog.migration.finished
            enabled: (panelChoice.checked && dialog.migration.panelEligible)
                     || (todoChoice.checked && dialog.migration.todoEligible)
            onClicked: dialog.migration.apply(panelChoice.checked, todoChoice.checked)
        }
    }
}
