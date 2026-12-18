import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: page
    required property var controller
    required property bool editing
    property string confirmingName: ""
    property bool removing: false
    signal feedbackReady(Item item)

    function clearDraft() {
        draft.clear()
        if (gate.visible) gate.close()
        confirmingName = ""
    }

    function confirm(name, remove) {
        removing = remove
        confirmingName = name
        gate.open()
    }

    onEditingChanged: if (!editing) { clearDraft(); controller.close() }
    Connections { target: page.controller; function onClearDraft() { page.clearDraft() } }

    Label {
        Layout.fillWidth: true
        wrapMode: Text.WrapAnywhere
        textFormat: Text.PlainText
        text: page.controller.profileHome ? qsTr("本机 DSH 目录：%1").arg(page.controller.profileHome)
            : qsTr("切换到本机引擎后可编辑此配置。")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
        text: qsTr("保存不会启动服务。确认启用后，在下次启动或重启本机引擎时加载。")
    }
    Button {
        text: qsTr("读取本机 MCP 配置")
        enabled: !!page.controller.profileHome && !page.confirmingName
        onClicked: if (page.controller.readLocal()) draft.forceActiveFocus(Qt.OtherFocusReason)
    }
    ColumnLayout {
        Layout.fillWidth: true
        visible: page.controller.authorized
        enabled: !page.confirmingName
        spacing: 8

        Label {
            Layout.fillWidth: true
            text: qsTr("stdio JSON 数组：name、command、args、env。按名称保存或更新，不删除其他条目。")
            wrapMode: Text.WordWrap
        }
        TextField {
            id: draft
            Layout.fillWidth: true
            Accessible.name: qsTr("MCP stdio JSON 数组")
            placeholderText: qsTr("粘贴 JSON 数组；不会回填已保存命令和环境值")
            echoMode: TextInput.Password
            inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
        }
        Button {
            text: qsTr("保存并禁用")
            enabled: draft.length > 0
            onClicked: page.controller.saveDisabled(draft.text)
        }
        Repeater {
            model: page.controller.entries
            delegate: RowLayout {
                required property var modelData
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    Label {
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        text: modelData.name + (modelData.enabled ? qsTr(" · 已启用") : qsTr(" · 已禁用"))
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: !!modelData.startupFailure
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        Accessible.role: Accessible.AlertMessage
                        text: modelData.startupFailure === "executable-unavailable"
                            ? qsTr("MCP stdio 启动失败：程序不存在、不可执行或不再允许直接运行。本次已隔离；修复程序后重启本机引擎可重试，已保存的启用状态未改变。")
                            : qsTr("MCP stdio 启动失败。请检查程序、参数和环境，保存并启用后重启本机引擎。")
                    }
                }
                Button {
                    text: modelData.enabled ? qsTr("停用") : qsTr("启用")
                    Accessible.name: text + " " + modelData.name
                    onClicked: {
                        if (modelData.enabled) page.controller.setEnabled(modelData.name, false, false)
                        else page.confirm(modelData.name, false)
                    }
                }
                Button {
                    text: qsTr("删除")
                    Accessible.name: text + " " + modelData.name
                    onClicked: page.confirm(modelData.name, true)
                }
            }
        }
    }
    WorkbenchDialog {
        id: gate
        transientParent: page.Window.window
        modality: Qt.WindowModal
        title: page.removing ? qsTr("删除 stdio 配置") : qsTr("允许执行本机 stdio 程序")
        frameWidth: Math.min(440, transientParent ? transientParent.width : 440)
        frameHeight: Math.max(168, prompt.implicitHeight + 112)
        standardButtons: DialogButtonBox.Ok | DialogButtonBox.Cancel
        onOpened: {
            const confirm = standardButton(DialogButtonBox.Ok)
            confirm.text = page.removing ? qsTr("确认删除") : qsTr("确认启用")
            const cancel = standardButton(DialogButtonBox.Cancel)
            cancel.text = qsTr("取消")
            cancel.forceActiveFocus(Qt.PopupFocusReason)
        }
        onAccepted: {
            if (page.removing) page.controller.remove(page.confirmingName, true)
            else page.controller.setEnabled(page.confirmingName, true, true)
        }
        onClosed: page.confirmingName = ""
        Label {
            id: prompt
            width: parent.width
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            text: page.removing ? qsTr("移除 %1 的注册，不删除程序文件。它将在下次启动或重启时移除。").arg(page.confirmingName)
                                : qsTr("允许宿主运行 %1 已保存的命令、参数和环境？仅在信任该程序时确认。").arg(page.confirmingName)
        }
    }
    Label {
        id: status
        Layout.fillWidth: true
        text: page.controller.status
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        Accessible.role: Accessible.AlertMessage
        onTextChanged: if (status.text.length && page.editing) page.feedbackReady(status)
        // A failed row can wrap after the initial text change and move this label below the viewport.
        onYChanged: if (status.text.length && page.editing) page.feedbackReady(status)
    }
}
