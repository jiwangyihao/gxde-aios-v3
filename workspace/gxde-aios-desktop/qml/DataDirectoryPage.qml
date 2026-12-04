import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: page
    required property var store
    required property var ownerWindow
    spacing: Metrics.spaceM
    GX.Label { Layout.fillWidth: true; text: qsTr("桌面数据目录"); font.bold: true; font.pixelSize: Metrics.titleSize; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
    GX.Label {
        Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
        text: qsTr("当前目录：%1").arg(page.store.dataDirectory)
    }
    GX.Label {
        Layout.fillWidth: true; wrapMode: Text.WordWrap
        text: qsTr("将窗口设置和已有的旧版备份复制到所选目录的 desk 文件夹，保留原目录。当前暂存记录和原件由 Portal 服务保存，用户待办由 Todo 服务保存；切换此目录不会迁移这些业务数据，也不会更改 DSH 或系统偏好。")
    }
    GridLayout {
        columns: page.width < 440 ? 1 : 2
        Layout.fillWidth: true
        GX.TextField {
            id: candidate; Layout.fillWidth: true; placeholderText: qsTr("新目录的绝对路径")
            Accessible.name: qsTr("新数据目录"); selectByMouse: true
            onTextEdited: result.text = ""
        }
        GX.Button { text: qsTr("浏览目录…"); onClicked: page.store.chooseDataDirectory(page.ownerWindow) }
    }
    GX.Button {
        highlighted: true
        text: qsTr("切换桌面数据目录"); enabled: candidate.text.length > 0
        onClicked: {
            if (page.store.switchDataDirectory(candidate.text)) {
                result.text = qsTr("本地目录已启用，旧版备份已保留；暂存和待办的宿主存储位置不变。")
                candidate.clear()
            } else result.text = page.store.error
        }
    }
    GX.Label {
        id: result; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
        Accessible.role: Accessible.AlertMessage
    }
    Connections {
        target: page.store
        function onDataDirectoryChosen(path) { candidate.text = path; result.text = "" }
    }
}
