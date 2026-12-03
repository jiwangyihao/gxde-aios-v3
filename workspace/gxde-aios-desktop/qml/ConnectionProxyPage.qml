import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: page
    required property var controller
    required property bool editing
    clip: true
    contentWidth: availableWidth
    function clearAuth() { user.clear(); password.clear() }
    function load() {
        direct.checked = controller.mode === "direct"
        http.checked = !direct.checked
        target.text = controller.authority
        via.text = controller.address
    }
    onEditingChanged: { clearAuth(); if (editing) load() }
    Component.onCompleted: if (editing) load()
    ColumnLayout {
        width: page.availableWidth; spacing: 8
        Label { Layout.fillWidth: true; text: qsTr("桌面到 DSH 的连接代理"); font.bold: true; font.pixelSize: 20; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        Label {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            text: qsTr("代理仅用于绑定的 DSH HTTPS 目标及其实时连接。回环地址始终直连；不会修改系统代理或引擎的对外请求。更换路由后须重新登录。")
        }
        RowLayout {
            RadioButton { id: direct; text: qsTr("直接连接"); checked: true; onClicked: page.clearAuth() }
            RadioButton { id: http; text: qsTr("HTTP 代理") }
        }
        ColumnLayout {
            visible: http.checked; Layout.fillWidth: true; spacing: 6
            Label { text: qsTr("代理绑定的 DSH 地址") }
            TextField {
                id: target; Accessible.name: qsTr("代理绑定的 DSH 地址"); Layout.fillWidth: true; selectByMouse: true
                onTextEdited: page.clearAuth()
            }
            Label { text: qsTr("HTTP 代理地址") }
            TextField {
                id: via; Accessible.name: qsTr("HTTP 代理地址"); Layout.fillWidth: true; selectByMouse: true
                onTextEdited: page.clearAuth()
            }
            Label {
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: user.length || password.length ? qsTr("已输入代理认证，仅本次运行有效。")
                                                      : qsTr("本次未填写代理认证；留空保存不使用认证。")
            }
            TextField {
                id: user; Accessible.name: qsTr("代理用户名"); placeholderText: qsTr("代理用户名"); Layout.fillWidth: true
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
            TextField {
                id: password; Accessible.name: qsTr("代理密码"); placeholderText: qsTr("代理密码"); Layout.fillWidth: true
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
        }
        Button {
            text: qsTr("保存桌面连接代理")
            onClicked: {
                const saved = page.controller.save(http.checked ? "http" : "direct", target.text, via.text, user.text, password.text)
                page.clearAuth()
                if (saved) page.load()
            }
        }
        Label { Layout.fillWidth: true; text: page.controller.status; textFormat: Text.PlainText; wrapMode: Text.WordWrap; Accessible.role: Accessible.AlertMessage }
    }
}
