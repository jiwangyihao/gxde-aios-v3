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
    property bool initialized: false

    function updateEditing() {
        if (!initialized) return
        if (editing) {
            outputOption.checked = true
            controller.open()
        } else {
            controller.close()
        }
    }
    onEditingChanged: updateEditing()
    Component.onCompleted: { initialized = true; if (editing) updateEditing() }
    Component.onDestruction: if (editing) controller.close()
    Connections {
        target: page.controller
        function onLoaded() { limitField.text = page.controller.cap }
    }

    ColumnLayout {
        id: contents
        width: page.width
        spacing: Metrics.spaceM
        GX.Label { Layout.fillWidth: true; text: qsTr("模型请求参数"); font.pixelSize: Metrics.titleSize; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("此处修改宿主中指定提供者和模型的请求配置，不切换会话模型。输出上限不是上下文窗口，也不是实际用量。")
            wrapMode: Text.Wrap
        }
        GX.Label {
            Layout.fillWidth: true
            text: {
                const selected = page.controller.targets[page.controller.selectedIndex]
                return selected ? qsTr("当前请求设置模型：%1").arg(selected.label) : qsTr("提供者 / 模型")
            }
            font.bold: true
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
        }
        LiveComboBox {
            id: targetBox
            Layout.fillWidth: true
            Accessible.name: qsTr("请求设置模型")
            enabled: page.editing && !page.controller.busy && count > 0
            sourceModel: page.controller.targets
            owner: page.controller
            identityRoles: ["provider", "model"]
            selection: page.controller.targets[page.controller.selectedIndex] || null
            textRole: "label"
            onChosen: (row, index) => page.controller.select(index)
            delegate: GX.ItemDelegate {
                id: targetOption
                required property int index
                required property var modelData
                width: targetBox.width
                text: modelData.label
                enabled: targetBox.enabled
                onPressed: targetBox.beginChoice(index)
                Accessible.name: qsTr("选择请求设置模型：") + text
                Accessible.role: Accessible.ListItem
                Accessible.selectable: enabled
                Accessible.selected: index === targetBox.currentIndex
                highlighted: targetBox.highlightedIndex === index
                contentItem: GX.Label {
                    text: targetOption.text; textFormat: Text.PlainText; elide: Text.ElideMiddle
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            GX.RadioButton { id: outputOption; text: qsTr("输出上限"); checked: true }
            GX.RadioButton { id: temperatureOption; text: qsTr("默认温度") }
            GX.RadioButton { id: topPOption; text: qsTr("默认 Top-p") }
        }
        GX.Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            visible: page.controller.selectedIndex >= 0
            text: page.controller.cap ? qsTr("宿主输出上限：%1 token").arg(page.controller.cap) : qsTr("宿主输出上限：未配置")
            textFormat: Text.PlainText
        }
        GX.TextField {
            id: limitField
            Layout.fillWidth: true
            visible: outputOption.checked
            enabled: page.editing && page.controller.writable && !page.controller.busy
            Accessible.name: qsTr("最大输出 token 数")
            placeholderText: qsTr("输入正整数，单位：token")
            selectByMouse: true
            inputMethodHints: Qt.ImhDigitsOnly
        }
        GX.Label {
            Layout.fillWidth: true
            visible: !outputOption.checked
            wrapMode: Text.Wrap
            text: temperatureOption.checked
                ? qsTr("当前适配器不支持保存模型默认温度。单次请求可指定温度，但不会成为这个模型的默认值。")
                : qsTr("当前适配器不支持保存模型默认 Top-p；不会将该值写入宿主。")
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            GX.Button {
                highlighted: true
                text: qsTr("保存输出上限")
                enabled: page.editing && outputOption.checked && page.controller.writable && !page.controller.busy
                    && limitField.text.length > 0 && limitField.text !== page.controller.cap
                onClicked: page.controller.save(limitField.text)
            }
            GX.Button {
                text: qsTr("重新读取模型设置"); enabled: page.editing && !page.controller.busy
                onClicked: page.controller.open()
            }
            GX.BusyIndicator { running: page.controller.busy; visible: running; implicitHeight: 24; implicitWidth: 24 }
        }
        GX.Label {
            visible: outputOption.checked
            Layout.fillWidth: true; text: page.controller.statusText
            wrapMode: Text.Wrap; textFormat: Text.PlainText; Accessible.role: Accessible.StatusBar
        }
    }
}
