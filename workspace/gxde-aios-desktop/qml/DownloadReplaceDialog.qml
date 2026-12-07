import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

WorkbenchDialog {
    id: dialog
    objectName: "downloadReplaceDialog"
    required property QtObject request
    title: qsTr("确认替换下载文件")
    modality: Qt.WindowModal
    frameWidth: Math.max(280, Math.min(540, transientParent ? transientParent.width - 2 * shadowRadius - 32 : 540))
    frameHeight: Math.max(240, Math.min(320, transientParent ? transientParent.height - 2 * shadowRadius - 32 : 320))
    standardButtons: GX.DialogButtonBox.No | GX.DialogButtonBox.Yes
    onAccepted: if (request) request.accept()
    onRejected: if (request) request.reject()

    // Native button activation keys are platform-dependent; default Return must explicitly reject.
    Shortcut {
        sequences: ["Return", "Enter"]
        context: Qt.WindowShortcut
        autoRepeat: false
        enabled: dialog.visible && dialog.active
            && dialog.standardButton(GX.DialogButtonBox.No)?.activeFocus === true
        onActivated: dialog.reject()
    }

    Connections {
        target: dialog
        function onOpened() {
            const cancel = dialog.standardButton(GX.DialogButtonBox.No)
            const replace = dialog.standardButton(GX.DialogButtonBox.Yes)
            cancel.objectName = "download-replace-cancel"
            cancel.text = qsTr("取消")
            cancel.Accessible.name = cancel.text
            replace.objectName = "download-replace-confirm"
            replace.text = qsTr("替换")
            replace.Accessible.name = replace.text
            cancel.forceActiveFocus(Qt.PopupFocusReason)
        }
    }
    Connections {
        target: dialog.request
        function onSettled() { dialog.close() }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 8
        Accessible.role: Accessible.Dialog
        Accessible.name: dialog.title
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("替换以下已有文件？")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Flickable {
            id: pathViewport
            objectName: "download-replace-path-view"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            GX.ScrollBar.vertical: GX.ScrollBar {}
            GX.TextArea.flickable: GX.TextArea {
                objectName: "download-replace-path"
                text: dialog.request ? dialog.request.targetPath : ""
                textFormat: TextEdit.PlainText
                readOnly: true
                selectByMouse: true
                selectByKeyboard: true
                wrapMode: TextEdit.WrapAnywhere
                Accessible.name: qsTr("已有下载文件")
                Accessible.readOnly: true
                Accessible.editable: false
            }
        }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("完整下载成功后才替换，取消不修改原文件。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
    }
}
