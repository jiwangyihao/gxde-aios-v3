import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: page
    required property var controller
    required property bool editing
    signal feedbackReady(Item message)
    implicitHeight: contents.implicitHeight
    function clearAuth() { user.clear(); password.clear() }
    function load() {
        direct.checked = controller.mode === "direct"
        http.checked = !direct.checked
        targetField.text = controller.authority
        via.text = controller.address
    }
    onEditingChanged: { clearAuth(); if (editing) load() }
    Component.onCompleted: if (editing) load()
    Connections {
        target: page.Window.window
        function onVisibleChanged() {
            if (!page.Window.window.visible) page.clearAuth()
        }
    }
    Connections {
        target: page.controller
        enabled: page.editing
        function onAuthorityRejected() { targetField.forceActiveFocus(Qt.TabFocusReason) }
        function onAddressRejected() { via.forceActiveFocus(Qt.TabFocusReason) }
    }
    component ModeChoice: GX.RadioButton {
        required property GX.RadioButton alternate
        activeFocusOnTab: checked
        Keys.onPressed: event => {
            if (event.modifiers !== Qt.NoModifier || (event.key !== Qt.Key_Left && event.key !== Qt.Key_Right
                    && event.key !== Qt.Key_Up && event.key !== Qt.Key_Down)) return
            event.accepted = true
            alternate.click()
            alternate.forceActiveFocus(Qt.TabFocusReason)
        }
    }
    ColumnLayout {
        id: contents
        width: page.width; spacing: Metrics.spaceM
        GX.Label {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            color: GX.GxdePalette.dialogMessage
            text: qsTr("此代理只用于桌面连接指定的 DSH HTTPS 地址及其实时连接，本机回环地址始终直连。系统代理和引擎的对外请求不受影响。更换路由后，请打开“引擎连接”重新登录。")
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            ModeChoice { id: direct; alternate: http; text: qsTr("直接连接"); checked: true; onClicked: page.clearAuth() }
            ModeChoice { id: http; alternate: direct; text: qsTr("HTTP 代理") }
        }
        ColumnLayout {
            visible: http.checked; Layout.fillWidth: true; spacing: Metrics.spaceS
            GX.Label { text: qsTr("代理绑定的 DSH 地址") }
            GX.TextField {
                id: targetField; Accessible.name: qsTr("代理绑定的 DSH 地址"); Layout.fillWidth: true; selectByMouse: true
                background: SettingsFieldBackground { editor: targetField }
                onTextEdited: page.clearAuth()
            }
            GX.Label { text: qsTr("HTTP 代理地址") }
            GX.TextField {
                id: via; Accessible.name: qsTr("HTTP 代理地址"); Layout.fillWidth: true; selectByMouse: true
                onTextEdited: page.clearAuth()
                background: SettingsFieldBackground { editor: via }
            }
            GX.Label {
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: user.length || password.length ? qsTr("代理凭据已填写，尚未保存。保存后仅本次运行有效，不会写入磁盘。")
                                                      : qsTr("用户名和密码为空。若此时保存，将不使用代理认证。")
            }
            GX.TextField {
                id: user; Accessible.name: qsTr("代理用户名"); placeholderText: qsTr("代理用户名"); Layout.fillWidth: true
                background: SettingsFieldBackground { editor: user }
                enabled: page.editing
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
            GX.TextField {
                id: password; Accessible.name: qsTr("代理密码"); placeholderText: qsTr("代理密码"); Layout.fillWidth: true
                enabled: page.editing
                background: SettingsFieldBackground { editor: password }
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
        }
        SettingsActionButton {
            highlighted: true
            enabled: page.editing
            text: qsTr("保存桌面连接代理")
            KeyNavigation.backtab: http.checked ? password : direct
            onClicked: {
                const saved = page.controller.save(http.checked ? "http" : "direct", targetField.text, via.text, user.text, password.text)
                page.clearAuth()
                if (saved) page.load()
                page.feedbackReady(feedback)
            }
        }
        GX.Label {
            id: feedback
            Layout.fillWidth: true
            text: page.controller.status
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            Accessible.role: Accessible.AlertMessage
        }
    }
}
