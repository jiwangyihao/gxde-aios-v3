import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var question
    property var value: ({ selected: [], custom: "" })
    property bool replyEnabled: true
    readonly property var options: question.options || []
    readonly property var selected: value.selected || []
    readonly property bool answered: selected.length > 0 || (value.custom || "").trim().length > 0
    signal changed(var answer)
    spacing: 8

    function choose(label) {
        let choices = []
        if (question.multiSelect) {
            choices = selected.slice()
            const at = choices.indexOf(label)
            if (at >= 0)
                choices.splice(at, 1)
            else
                choices.push(label)
        } else {
            choices = [label]
        }
        changed({ selected: choices, custom: value.custom || "" })
    }

    Label {
        Layout.fillWidth: true
        visible: (root.question.header || "").length > 0
        text: root.question.header || ""
        textFormat: Text.PlainText
        font.bold: true
        wrapMode: Text.Wrap
    }
    Label {
        Layout.fillWidth: true
        text: root.question.question || ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.bold: true
    }
    Label {
        Layout.fillWidth: true
        visible: (root.question.detail || "").length > 0
        text: root.question.detail || ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        opacity: 0.75
    }
    Label {
        visible: root.options.length > 0
        text: root.question.multiSelect ? qsTr("可多选，也可补充文字") : qsTr("请选择一项，也可补充文字")
        font.pixelSize: 12
        opacity: 0.7
    }
    Repeater {
        model: root.options
        delegate: ColumnLayout {
            id: option
            required property var modelData
            Layout.fillWidth: true
            spacing: 2
            CheckBox {
                contentItem: Label {
                    text: option.modelData.label || ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    leftPadding: 28
                    verticalAlignment: Text.AlignVCenter
                }
                Layout.fillWidth: true
                visible: !!root.question.multiSelect
                enabled: root.replyEnabled
                text: option.modelData.label || ""
                checked: root.selected.indexOf(text) >= 0
                onClicked: root.choose(text)
            }
            RadioButton {
                contentItem: Label {
                    text: option.modelData.label || ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    leftPadding: 28
                    verticalAlignment: Text.AlignVCenter
                }
                Layout.fillWidth: true
                visible: !root.question.multiSelect
                enabled: root.replyEnabled
                autoExclusive: false
                text: option.modelData.label || ""
                checked: root.selected.indexOf(text) >= 0
                onClicked: root.choose(text)
            }
            Label {
                Layout.fillWidth: true
                Layout.leftMargin: 30
                visible: (option.modelData.description || "").length > 0
                text: option.modelData.description || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                opacity: 0.7
            }
        }
    }
    TextArea {
        objectName: "questionCustomAnswer"
        Layout.fillWidth: true
        enabled: root.replyEnabled
        placeholderText: root.options.length ? qsTr("补充或自定义回答…") : qsTr("请输入回答…")
        textFormat: TextEdit.PlainText
        wrapMode: TextEdit.Wrap
        selectByMouse: true
        text: root.value.custom || ""
        onTextChanged: {
            if (text !== (root.value.custom || ""))
                root.changed({ selected: root.selected, custom: text })
        }
        Accessible.name: root.question.question || qsTr("回答")
    }
}
