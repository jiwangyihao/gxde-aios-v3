import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: page
    required property var controller
    required property bool editing
    clip: true
    contentWidth: availableWidth

    onEditingChanged: {
        if (editing) {
            outputOption.checked = true
            controller.open()
        } else {
            controller.close()
        }
    }
    Connections {
        target: page.controller
        function onLoaded() { limitField.text = page.controller.cap }
    }

    ColumnLayout {
        width: page.availableWidth
        spacing: 8
        Label { Layout.fillWidth: true; text: qsTr("模型请求参数"); font.pixelSize: 20; font.bold: true; wrapMode: Text.Wrap; Accessible.role: Accessible.Heading }
        Label {
            Layout.fillWidth: true
            text: qsTr("此处修改宿主中指定提供者和模型的请求配置，不切换会话模型。输出上限不是上下文窗口，也不是实际用量。")
            wrapMode: Text.Wrap
        }
        Label {
            Layout.fillWidth: true
            text: {
                const selected = page.controller.targets[page.controller.selectedIndex]
                return selected ? qsTr("当前请求设置模型：%1").arg(selected.label) : qsTr("提供者 / 模型")
            }
            font.bold: true
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
        }
        ComboBox {
            id: targetBox
            Layout.fillWidth: true
            Accessible.name: qsTr("请求设置模型")
            enabled: !page.controller.busy && count > 0
            model: page.controller.targets
            textRole: "label"
            currentIndex: page.controller.selectedIndex
            onActivated: index => page.controller.select(index)
            delegate: ItemDelegate {
                id: targetOption
                required property int index
                required property var modelData
                width: targetBox.width
                text: modelData.label
                Accessible.name: qsTr("选择请求设置模型：") + text
                highlighted: targetBox.highlightedIndex === index
                contentItem: Label {
                    text: targetOption.text; textFormat: Text.PlainText; elide: Text.ElideMiddle
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
        RowLayout {
            RadioButton { id: outputOption; text: qsTr("输出上限"); checked: true }
            RadioButton { id: temperatureOption; text: qsTr("默认温度") }
            RadioButton { id: topPOption; text: qsTr("默认 Top-p") }
        }
        Label {
            visible: page.controller.selectedIndex >= 0
            text: page.controller.cap ? qsTr("宿主输出上限：%1 token").arg(page.controller.cap) : qsTr("宿主输出上限：未配置")
            textFormat: Text.PlainText
        }
        TextField {
            id: limitField
            Layout.fillWidth: true
            visible: outputOption.checked
            enabled: page.controller.writable && !page.controller.busy
            Accessible.name: qsTr("最大输出 token 数")
            placeholderText: qsTr("输入正整数，单位：token")
            selectByMouse: true
            inputMethodHints: Qt.ImhDigitsOnly
        }
        Label {
            Layout.fillWidth: true
            visible: !outputOption.checked
            wrapMode: Text.Wrap
            text: temperatureOption.checked
                ? qsTr("当前适配器不支持保存模型默认温度。单次请求可指定温度，但不会成为这个模型的默认值。")
                : qsTr("当前适配器不支持保存模型默认 Top-p；不会将该值写入宿主。")
        }
        RowLayout {
            Button {
                text: qsTr("保存输出上限")
                enabled: outputOption.checked && page.controller.writable && !page.controller.busy
                    && limitField.text.length > 0 && limitField.text !== page.controller.cap
                onClicked: page.controller.save(limitField.text)
            }
            Button {
                text: qsTr("重新读取模型设置"); enabled: !page.controller.busy
                onClicked: page.controller.open()
            }
            BusyIndicator { running: page.controller.busy; visible: running; implicitHeight: 24; implicitWidth: 24 }
        }
        Label {
            visible: outputOption.checked
            Layout.fillWidth: true; text: page.controller.statusText
            wrapMode: Text.Wrap; textFormat: Text.PlainText; Accessible.role: Accessible.StatusBar
        }
    }
}
