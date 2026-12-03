import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: page
    required property var controller
    required property bool editing
    clip: true
    contentWidth: availableWidth
    property string confirmingName: ""
    property bool removing: false
    function clearDraft() { draft.clear(); confirmingName = "" }
    onEditingChanged: if (!editing) { clearDraft(); controller.close() }
    Connections { target: page.controller; function onClearDraft() { page.clearDraft() } }
    ColumnLayout {
        width: page.availableWidth; spacing: 10
        Label { text: qsTr("本机 MCP stdio 配置"); font.bold: true; font.pixelSize: 20 }
        Label {
            Layout.fillWidth: true; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText
            text: page.controller.profileHome ? qsTr("本机 DSH web 配置目录：%1").arg(page.controller.profileHome)
                : qsTr("请为桌面指定独立的绝对路径 DSH_HOME；外部连接或正在切换的引擎不能编辑。")
        }
        Label {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            text: qsTr("保存不会启动服务。启用允许共享此 web 配置的宿主执行已保存的本机程序；请只使用自己的独立目录。设置状态不是工具已加载的证明。")
        }
        Button {
            text: qsTr("读取本机 MCP 配置"); enabled: !!page.controller.profileHome && !page.confirmingName
            onClicked: if (page.controller.readLocal()) draft.forceActiveFocus(Qt.OtherFocusReason)
        }
        ColumnLayout {
            Layout.fillWidth: true; visible: page.controller.authorized; spacing: 8
            enabled: !page.confirmingName
            Label { text: qsTr("stdio JSON 数组：name、command、args、env。按名称保存或更新，不删除其他条目。")
                Layout.fillWidth: true; wrapMode: Text.WordWrap }
            TextField {
                id: draft; Layout.fillWidth: true; Accessible.name: qsTr("MCP stdio JSON 数组")
                placeholderText: qsTr("粘贴 JSON 数组；不会回填已保存命令和环境值")
                echoMode: TextInput.Password; inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
            }
            Button { text: qsTr("保存并禁用"); enabled: draft.length > 0; onClicked: page.controller.saveDisabled(draft.text) }
            Repeater {
                model: page.controller.entries
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Label { Layout.fillWidth: true; textFormat: Text.PlainText; text: modelData.name + (modelData.enabled ? qsTr(" · 已启用") : qsTr(" · 已禁用")) }
                    Button {
                        text: modelData.enabled ? qsTr("停用") : qsTr("启用"); Accessible.name: text + " " + modelData.name
                        onClicked: {
                            if (modelData.enabled) page.controller.setEnabled(modelData.name, false, false)
                            else { page.removing = false; page.confirmingName = modelData.name; cancelAction.forceActiveFocus() }
                        }
                    }
                    Button {
                        text: qsTr("删除"); Accessible.name: text + " " + modelData.name
                        onClicked: { page.removing = true; page.confirmingName = modelData.name; cancelAction.forceActiveFocus() }
                    }
                }
            }
        }
        Frame {
            visible: page.confirmingName.length > 0; Layout.fillWidth: true
            Accessible.name: page.removing ? qsTr("删除 stdio 配置") : qsTr("允许执行本机 stdio 程序")
            contentItem: ColumnLayout {
                Label {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    text: page.removing ? qsTr("移除 %1 的注册，不删除程序文件。").arg(page.confirmingName)
                                        : qsTr("允许宿主运行 %1 已保存的命令、参数和环境？仅在信任该程序时确认。").arg(page.confirmingName)
                }
                RowLayout {
                    Button { id: cancelAction; text: qsTr("取消"); onClicked: page.confirmingName = "" }
                    Button {
                        text: page.removing ? qsTr("确认删除") : qsTr("确认启用")
                        onClicked: {
                            if (page.removing) page.controller.remove(page.confirmingName, true)
                            else page.controller.setEnabled(page.confirmingName, true, true)
                        }
                    }
                }
            }
        }
        Label { Layout.fillWidth: true; text: page.controller.status; textFormat: Text.PlainText; wrapMode: Text.WordWrap; Accessible.role: Accessible.AlertMessage }
    }
}
