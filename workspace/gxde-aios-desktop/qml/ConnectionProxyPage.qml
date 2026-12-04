import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: page
    required property var controller
    required property bool editing
    implicitHeight: contents.implicitHeight
    function clearAuth() { user.clear(); password.clear() }
    function load() {
        direct.checked = controller.mode === "direct"
        http.checked = !direct.checked
        target.text = controller.authority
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
    ColumnLayout {
        id: contents
        width: page.width; spacing: Metrics.spaceM
        GX.Label { Layout.fillWidth: true; text: qsTr("桌面到 DSH 的连接代理"); font.bold: true; font.pixelSize: Metrics.titleSize; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        GX.Label {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            text: qsTr("代理仅用于绑定的 DSH HTTPS 目标及其实时连接。回环地址始终直连；不会修改系统代理或引擎的对外请求。更换路由后须重新登录。")
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            GX.RadioButton { id: direct; text: qsTr("直接连接"); checked: true; onClicked: page.clearAuth() }
            GX.RadioButton { id: http; text: qsTr("HTTP 代理") }
        }
        ColumnLayout {
            visible: http.checked; Layout.fillWidth: true; spacing: Metrics.spaceS
            GX.Label { text: qsTr("代理绑定的 DSH 地址") }
            GX.TextField {
                id: target; Accessible.name: qsTr("代理绑定的 DSH 地址"); Layout.fillWidth: true; selectByMouse: true
                onTextEdited: page.clearAuth()
            }
            GX.Label { text: qsTr("HTTP 代理地址") }
            GX.TextField {
                id: via; Accessible.name: qsTr("HTTP 代理地址"); Layout.fillWidth: true; selectByMouse: true
                onTextEdited: page.clearAuth()
            }
            GX.Label {
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: user.length || password.length ? qsTr("已输入代理认证，仅本次运行有效。")
                                                      : qsTr("本次未填写代理认证；留空保存不使用认证。")
            }
            GX.TextField {
                id: user; Accessible.name: qsTr("代理用户名"); placeholderText: qsTr("代理用户名"); Layout.fillWidth: true
                enabled: page.editing
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
            GX.TextField {
                id: password; Accessible.name: qsTr("代理密码"); placeholderText: qsTr("代理密码"); Layout.fillWidth: true
                enabled: page.editing
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
        }
        GX.Button {
            highlighted: true
            enabled: page.editing
            text: qsTr("保存桌面连接代理")
            onClicked: {
                const saved = page.controller.save(http.checked ? "http" : "direct", target.text, via.text, user.text, password.text)
                page.clearAuth()
                if (saved) page.load()
            }
        }
        GX.Label { Layout.fillWidth: true; text: page.controller.status; textFormat: Text.PlainText; wrapMode: Text.WordWrap; Accessible.role: Accessible.AlertMessage }
    }
}
