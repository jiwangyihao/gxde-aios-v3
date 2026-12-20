pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: editor
    required property var controller
    required property bool editing
    readonly property alias firstField: denominator.inputItem
    readonly property bool editable: editing && controller.pricingWritable && !controller.busy
    spacing: Metrics.spaceM

    function loadQuote() {
        const q = controller.pricing
        currency.value = q.currency ?? ""
        denominator.value = q.perTokens === undefined ? "" : String(q.perTokens)
        inputPrice.value = q.input === undefined ? "" : String(q.input)
        outputPrice.value = q.output === undefined ? "" : String(q.output)
        cacheRead.value = q.cachedRead === undefined ? "" : String(q.cachedRead)
        cacheWrite.value = q.cachedWrite === undefined ? "" : String(q.cachedWrite)
    }
    Connections {
        target: editor.controller
        function onLoaded() { editor.loadQuote() }
    }

    component QuoteField: ColumnLayout {
        property alias title: label.text
        property alias value: field.text
        property alias hint: field.placeholderText
        property alias inputHints: field.inputMethodHints
        readonly property alias inputItem: field
        spacing: Metrics.spaceXS
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        ModelSettingsLabel {
            id: label
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            Accessible.ignored: true
        }
        GX.TextField {
            id: field
            focusPolicy: Qt.StrongFocus
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            background: SettingsFieldBackground { editor: field }
            enabled: editor.editable
            Accessible.name: label.text
            selectByMouse: true
            inputMethodHints: Qt.ImhFormattedNumbersOnly
        }
    }

    ModelSettingsLabel {
        Layout.fillWidth: true
        text: editor.controller.pricingOrigin
              ? qsTr("计价端点：%1").arg(editor.controller.pricingOrigin)
              : qsTr("此模型没有可编辑的来源报价")
        textFormat: Text.PlainText
        wrapMode: Text.WrapAnywhere
    }
    ModelSettingsLabel {
        Layout.fillWidth: true
        visible: editor.controller.pricingOrigin.length > 0
        text: {
            const q = editor.controller.pricing
            return !q.revision ? qsTr("未设置单价")
                 : (q.source === "provider" ? qsTr("提供者报价，修订：%1") : qsTr("自定义报价，修订：%1")).arg(q.revision)
        }
        textFormat: Text.PlainText
        wrapMode: Text.WrapAnywhere
    }
    GridLayout {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        columns: width >= 360 ? 2 : 1
        uniformCellWidths: true
        columnSpacing: Metrics.spaceM
        rowSpacing: Metrics.spaceS
        QuoteField { id: denominator; title: qsTr("计价分母（token）"); hint: qsTr("正整数"); inputHints: Qt.ImhDigitsOnly }
        QuoteField { id: currency; title: qsTr("报价币种"); hint: qsTr("三位币种代码"); inputHints: Qt.ImhUppercaseOnly }
        QuoteField { id: inputPrice; title: qsTr("输入单价") }
        QuoteField { id: outputPrice; title: qsTr("输出单价") }
        QuoteField { id: cacheRead; title: qsTr("缓存读取单价（可选）") }
        QuoteField { id: cacheWrite; title: qsTr("缓存写入单价（可选）") }
    }
    ModelSettingsLabel {
        Layout.fillWidth: true
        visible: editor.controller.pricingOrigin.length > 0
        text: qsTr("各项单价均按上述 token 数计。新报价只用于后续请求的估算，不改变历史金额。")
        wrapMode: Text.Wrap
    }
    SettingsActionButton {
        highlighted: true
        text: qsTr("保存模型报价")
        enabled: editor.editable && currency.value.length && denominator.value.length && inputPrice.value.length && outputPrice.value.length
        onClicked: editor.controller.savePricing(currency.value, denominator.value, inputPrice.value, outputPrice.value,
                                                 cacheRead.value, cacheWrite.value)
    }
}
