pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: page
    required property var controller
    required property string hostLabel
    required property bool editing
    property bool confirming: false
    signal feedbackReady(Item message)
    spacing: Metrics.spaceM

    function clearDraft() {
        secret.clear()
        confirming = false
    }
    onEditingChanged: if (!editing) toggle.checked = false
    Component.onDestruction: if (toggle.checked) controller.close()
    Connections {
        target: page.controller
        function onClearInput() { page.clearDraft() }
    }
    SettingsActionButton {
        id: toggle
        text: qsTr("搜索授权")
        checkable: true
        highlighted: checked
        onCheckedChanged: {
            page.clearDraft()
            if (checked) page.controller.open()
            else page.controller.close()
        }
    }
    ColumnLayout {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        visible: toggle.checked && page.editing
        spacing: Metrics.spaceM
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("搜索服务：%1 · %2").arg(page.hostLabel).arg(page.controller.providerLabel || qsTr("未确认"))
            font.bold: true
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
        }
        GX.Label {
            id: feedback
            Layout.fillWidth: true
            text: page.controller.statusText
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.role: Accessible.StatusBar
            onTextChanged: if (visible && !page.controller.busy) Qt.callLater(page.feedbackReady, feedback)
        }
        GX.Label {
            Layout.fillWidth: true
            visible: page.controller.dedicated
            text: qsTr("仅管理搜索服务的 API 密钥，不修改模型账号或登录授权。导出仅包含搜索方式和凭据引用，不含密钥或服务地址。")
            wrapMode: Text.Wrap
        }
        GX.TextField {
            id: secret
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            background: SettingsFieldBackground { editor: secret }
            visible: page.controller.dedicated && !page.confirming
            enabled: page.controller.writable
            Accessible.name: qsTr("搜索 API 密钥")
            placeholderText: page.controller.configured ? qsTr("输入新密钥以替换，旧密钥不会显示") : qsTr("输入搜索服务的 API 密钥")
            echoMode: TextInput.Password
            passwordMaskDelay: 0
            maximumLength: 16384
            inputMethodHints: Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
            onAccepted: if (save.enabled) page.controller.save(text)
        }
        Flow {
            Layout.fillWidth: true
            visible: !page.confirming
            spacing: Metrics.spaceM
            SettingsActionButton {
                text: qsTr("启用独立搜索授权")
                visible: !page.controller.dedicated && page.controller.providerLabel.length > 0
                enabled: page.controller.writable
                onClicked: page.controller.isolate()
            }
            SettingsActionButton {
                id: save
                text: qsTr("保存搜索密钥")
                visible: page.controller.dedicated
                highlighted: true
                enabled: page.controller.writable && secret.text.trim().length > 0
                onClicked: page.controller.save(secret.text)
            }
            SettingsActionButton {
                id: revoke
                text: qsTr("移除搜索密钥")
                visible: page.controller.dedicated && page.controller.configured
                enabled: page.controller.writable
                onClicked: {
                    secret.clear()
                    page.confirming = true
                    cancel.forceActiveFocus(Qt.TabFocusReason)
                }
            }
            SettingsActionButton {
                text: qsTr("导入搜索设置")
                visible: !page.controller.dedicated && page.controller.providerLabel.length > 0
                enabled: page.controller.writable
                Accessible.description: qsTr("仅导入同一搜索服务的未占用引用，保留本机服务地址。导入后须单独授权。")
                onClicked: page.controller.importConfiguration(this)
            }
            SettingsActionButton {
                text: qsTr("导出搜索设置")
                visible: page.controller.dedicated
                enabled: !page.controller.busy
                onClicked: page.controller.exportConfiguration(this)
            }
            SettingsActionButton {
                text: qsTr("重新读取搜索授权")
                enabled: !page.controller.busy
                onClicked: page.controller.open()
            }
            SettingsActionButton {
                objectName: "switchSearchProvider"
                text: page.controller.switchLabel
                visible: text.length > 0
                enabled: !page.controller.busy && secret.text.length === 0
                Accessible.description: qsTr("仅切换当前宿主的搜索服务，不更改网页抓取或密钥。")
                onClicked: page.controller.switchProvider()
            }
            GX.BusyIndicator { running: page.controller.busy; visible: running; implicitWidth: 24; implicitHeight: 24 }
        }
        GX.Label {
            Layout.fillWidth: true
            visible: page.confirming
            text: qsTr("移除当前宿主的搜索密钥？保留搜索设置，不会删除模型凭据。")
            wrapMode: Text.Wrap
        }
        Flow {
            Layout.fillWidth: true
            visible: page.confirming
            spacing: Metrics.spaceM
            SettingsActionButton {
                id: cancel
                text: qsTr("取消移除")
                onClicked: { page.confirming = false; revoke.forceActiveFocus(Qt.TabFocusReason) }
            }
            SettingsActionButton {
                text: qsTr("确认移除搜索密钥")
                enabled: page.controller.writable && page.confirming
                onClicked: page.controller.remove()
            }
        }
    }
}
