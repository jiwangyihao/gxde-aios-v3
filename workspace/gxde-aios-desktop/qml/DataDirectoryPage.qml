import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: page
    required property var store
    required property var ownerWindow
    spacing: 8
    Label { Layout.fillWidth: true; text: qsTr("桌面数据目录"); font.bold: true; font.pixelSize: 20; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
    Label {
        Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
        text: qsTr("当前目录：%1").arg(page.store.dataDirectory)
    }
    Label {
        Layout.fillWidth: true; wrapMode: Text.WordWrap
        text: qsTr("将窗口设置和已有的旧版备份复制到所选目录的 desk 文件夹，保留原目录。当前暂存记录和原件由 Portal 服务保存，用户待办由 Todo 服务保存；切换此目录不会迁移这些业务数据，也不会更改 DSH 或系统偏好。")
    }
    RowLayout {
        Layout.fillWidth: true
        TextField {
            id: candidate; Layout.fillWidth: true; placeholderText: qsTr("新目录的绝对路径")
            Accessible.name: qsTr("新数据目录"); selectByMouse: true
            onTextEdited: result.text = ""
        }
        Button { text: qsTr("浏览目录…"); onClicked: page.store.chooseDataDirectory(page.ownerWindow) }
    }
    Button {
        text: qsTr("切换桌面数据目录"); enabled: candidate.text.length > 0
        onClicked: {
            if (page.store.switchDataDirectory(candidate.text)) {
                result.text = qsTr("本地目录已启用，旧版备份已保留；暂存和待办的宿主存储位置不变。")
                candidate.clear()
            } else result.text = page.store.error
        }
    }
    Label {
        id: result; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
        Accessible.role: Accessible.AlertMessage
    }
    Item { Layout.fillHeight: true }
    Connections {
        target: page.store
        function onDataDirectoryChosen(path) { candidate.text = path; result.text = "" }
    }
}
