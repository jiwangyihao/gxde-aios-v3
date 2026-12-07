import QtQuick
import QtQuick.Controls
import QtQuick.Templates as T
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: root
    required property var question
    property var value: ({ selected: [], custom: "" })
    property bool replyEnabled: true
    readonly property var options: question.options || []
    readonly property var selected: value.selected || []
    readonly property bool multi: !!question.multiSelect
    readonly property bool requiresOption: question.intent?.kind === "approval"
    signal changed(var answer)
    spacing: Metrics.spaceS

    function choose(label) {
        const choices = multi ? (selected.includes(label) ? selected.filter(s => s !== label) : selected.concat(label)) : [label]
        changed({selected: choices, custom: multi ? value.custom || "" : ""})
    }

    GX.Label {
        Layout.fillWidth: true
        visible: text.length > 0
        text: root.question.header || ""
        textFormat: Text.PlainText
        font.bold: true
        wrapMode: Text.Wrap
        Accessible.role: Accessible.Heading
    }
    GX.Label {
        Layout.fillWidth: true
        text: root.question.question || ""
        textFormat: Text.PlainText
        font.bold: !root.question.header
        wrapMode: Text.Wrap
    }
    GX.Label {
        Layout.fillWidth: true
        visible: text.length > 0
        text: root.question.detail || ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        opacity: 0.75
    }

    component OptionText: Column {
        required property T.AbstractButton control
        required property var option
        leftPadding: control.mirrored ? 0 : control.indicator.width + control.spacing
        rightPadding: control.mirrored ? control.indicator.width + control.spacing : 0
        spacing: 2
        GX.Label {
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: parent.control.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            Accessible.ignored: true
        }
        GX.Label {
            width: parent.width - parent.leftPadding - parent.rightPadding
            text: parent.option.description || ""
            visible: text.length > 0
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.pixelSize: Metrics.smallSize
            opacity: 0.72
            Accessible.ignored: true
        }
    }
    component OptionBackground: Rectangle {
        required property T.AbstractButton control
        radius: Metrics.radiusS
        color: control.hovered || control.down ? GX.GxdePalette.itemHover : "transparent"
        border.color: GX.GxdePalette.highlight
        border.width: control.visualFocus ? Metrics.focusWidth : 0
    }
    Repeater {
        model: root.options
        delegate: root.multi ? multipleChoice : singleChoice
    }
    Component {
        id: singleChoice
        GX.RadioButton {
            id: radio
            required property var modelData
            Layout.fillWidth: true
            padding: Metrics.spaceM
            spacing: Metrics.spaceM
            focusPolicy: Qt.StrongFocus
            hoverEnabled: true
            enabled: root.replyEnabled
            autoExclusive: false
            checkable: false
            text: modelData.label
            checked: root.selected.includes(text)
            Accessible.name: text
            Accessible.description: modelData.description || ""
            Accessible.checkable: true
            Accessible.checked: checked
            background: OptionBackground { control: radio }
            contentItem: OptionText { control: radio; option: radio.modelData }
            onClicked: root.choose(text)
        }
    }
    Component {
        id: multipleChoice
        GX.CheckBox {
            id: box
            required property var modelData
            Layout.fillWidth: true
            padding: Metrics.spaceM
            spacing: Metrics.spaceM
            focusPolicy: Qt.StrongFocus
            hoverEnabled: true
            enabled: root.replyEnabled
            text: modelData.label
            checkState: root.selected.includes(text) ? Qt.Checked : Qt.Unchecked
            nextCheckState: () => checkState
            Accessible.name: text
            Accessible.description: modelData.description || ""
            background: OptionBackground { control: box }
            contentItem: OptionText { control: box; option: box.modelData }
            onClicked: root.choose(text)
        }
    }
    GX.Label {
        id: navigationHint
        Layout.fillWidth: true
        visible: customAnswer.visible && customAnswer.enabled
        text: qsTr("Tab 插入制表符；Ctrl+Tab 移到下一项，Ctrl+Shift+Tab 返回上一项。")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.pixelSize: Metrics.smallSize
        Accessible.ignored: true // The editor exposes the same hint as its description.
    }
    GX.TextArea {
        id: customAnswer
        objectName: "questionCustomAnswer"
        Layout.fillWidth: true
        Layout.minimumHeight: Metrics.rowHeight * 2
        visible: !root.requiresOption
        enabled: root.replyEnabled
        placeholderText: qsTr("其他回答")
        textFormat: TextEdit.PlainText
        wrapMode: TextEdit.Wrap
        selectByMouse: true
        Keys.priority: Keys.BeforeItem
        Keys.onPressed: event => {
            event.accepted = false
            if (customAnswer.inputMethodComposing || (event.key !== Qt.Key_Tab && event.key !== Qt.Key_Backtab))
                return
            if (event.modifiers !== Qt.ControlModifier && event.modifiers !== (Qt.ControlModifier | Qt.ShiftModifier))
                return
            const back = event.key === Qt.Key_Backtab || !!(event.modifiers & Qt.ShiftModifier)
            const target = customAnswer.nextItemInFocusChain(!back)
            if (target && target !== customAnswer) {
                // A focus transfer can collapse the source selection. Keep its active end as well as its range.
                const cursor = customAnswer.cursorPosition
                const anchor = cursor === customAnswer.selectionStart ? customAnswer.selectionEnd : customAnswer.selectionStart
                target.forceActiveFocus(back ? Qt.BacktabFocusReason : Qt.TabFocusReason)
                if (anchor !== cursor)
                    customAnswer.select(anchor, cursor)
                event.accepted = true
            }
        }
        text: root.value.custom || ""
        onTextChanged: {
            if (activeFocus && enabled && text !== (root.value.custom || ""))
                root.changed({selected: root.multi || !text.trim() ? root.selected : [], custom: text})
        }
        Accessible.name: qsTr("其他回答：%1").arg(root.question.question || "")
        Accessible.description: navigationHint.text
    }
}
