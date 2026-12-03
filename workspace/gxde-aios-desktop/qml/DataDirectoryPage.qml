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
        text: qsTr("将本工作台的待办、暂存记录和已保存原件复制到所选目录下的 desk 文件夹。切换后只写入新目录，旧副本保留；不导入旧程序的数据，不更改 DSH 或系统偏好。")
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
                result.text = qsTr("目录已启用，后续只写入当前目录。")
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
