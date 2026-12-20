import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: page
    required property var controller
    required property var catalogController
    required property bool editing
    signal feedbackReady(Item message)
    implicitHeight: contents.implicitHeight
    property bool initialized: false
    property var rereadTarget: null
    readonly property Item activeField: pricingOption.checked ? pricingLoader.item?.firstField ?? null : contextOption.checked ? contextField : limitField
    readonly property bool canWriteField: pricingOption.checked ? controller.pricingWritable : contextOption.checked ? controller.contextWritable : controller.writable

    function focusFeedback(control) {
        if (!editing || !(outputOption.checked || contextOption.checked || pricingOption.checked)) return
        control.forceActiveFocus(Qt.TabFocusReason)
        feedbackReady(feedback)
    }

    function reread() {
        const target = controller.targets[controller.selectedIndex]
        // Reconcile a refused edit, not an ordinary refresh or a different model.
        const saved = contextOption.checked ? controller.contextWindow : controller.cap
        rereadTarget = !pricingOption.checked && target && !canWriteField && activeField.text !== saved
                     ? { provider: target.provider, model: target.model, context: contextOption.checked } : null
        controller.open()
    }
    onControllerChanged: rereadTarget = null

    function updateEditing() {
        if (!initialized) return
        if (editing) {
            outputOption.checked = true
            controller.open()
        } else {
            rereadTarget = null
            controller.close()
        }
    }
    onEditingChanged: updateEditing()
    Component.onCompleted: { initialized = true; if (editing) updateEditing() }
    Component.onDestruction: if (editing) controller.close()
    Connections {
        target: page.controller
        function onLoaded() {
            const pending = page.rereadTarget
            page.rereadTarget = null
            const target = page.controller.targets[page.controller.selectedIndex]
            const keepDraft = pending && page.editing && page.canWriteField
                    && pending.context === contextOption.checked && targetBox.sameIdentity(pending, target)
            if (!keepDraft || contextOption.checked) limitField.text = page.controller.cap
            if (!keepDraft || !contextOption.checked) contextField.text = page.controller.contextWindow
            if (keepDraft) page.focusFeedback(page.activeField)
        }
        function onSaveFinished() {
            page.focusFeedback(page.canWriteField ? page.activeField : reloadButton)
        }
    }

    ColumnLayout {
        id: contents
        width: page.width
        spacing: Metrics.spaceM
        ModelSettingsLabel {
            Layout.fillWidth: true
            visible: !catalogOption.checked
            text: qsTr("此处修改宿主中指定提供者和模型的请求配置，不切换会话模型。输出上限不是上下文窗口，也不是实际用量。")
            wrapMode: Text.Wrap
        }
        ModelSettingsLabel {
            readonly property var selected: targetBox.selection
            Layout.fillWidth: true
            visible: !catalogOption.checked
            text: selected?.accountLabel ? qsTr("当前模型") : accessibleTitle
            readonly property string accessibleTitle: selected ? qsTr("当前请求设置模型：%1").arg(selected.label) : qsTr("提供者 / 模型")
            Accessible.name: accessibleTitle
            font.bold: true
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        LiveComboBox {
            Layout.minimumHeight: 24
            id: targetBox
            focusPolicy: Qt.StrongFocus
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            visible: !catalogOption.checked
            Accessible.name: qsTr("请求设置模型")
            enabled: page.editing && !page.controller.busy && count > 0
            sourceModel: page.controller.targets
            owner: page.controller
            identityRoles: ["provider", "model"]
            selection: page.controller.targets[page.controller.selectedIndex] || null
            textRole: "label"
            onChosen: (row, index) => page.controller.select(index)
            contentItem: GX.Label {
                text: targetBox.displayText
                color: targetBox.labelColor
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                elide: Text.ElideNone
                verticalAlignment: Text.AlignVCenter
            }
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
                    text: targetOption.text
                    color: targetOption.selected && GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                    Accessible.ignored: true
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    elide: Text.ElideNone
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            GX.RadioButton { id: outputOption; text: qsTr("输出上限"); checked: true }
            GX.RadioButton { id: contextOption; text: qsTr("上下文窗口") }
            GX.RadioButton { id: temperatureOption; text: qsTr("默认温度") }
            GX.RadioButton { id: topPOption; text: qsTr("默认 Top-p") }
            GX.RadioButton { id: pricingOption; text: qsTr("计价单位") }
            GX.RadioButton { id: catalogOption; text: qsTr("模型目录") }
        }
        ModelSettingsLabel {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            visible: !contextOption.checked && !pricingOption.checked && !catalogOption.checked && page.controller.selectedIndex >= 0
            text: page.controller.cap ? qsTr("宿主输出上限：%1 token").arg(page.controller.cap) : qsTr("宿主输出上限：未配置")
            textFormat: Text.PlainText
        }
        GX.TextField {
            id: limitField
            background: SettingsFieldBackground { editor: limitField }
            Layout.fillWidth: true
            visible: outputOption.checked
            enabled: page.editing && page.controller.writable && !page.controller.busy
            Accessible.name: qsTr("最大输出 token 数")
            Accessible.description: feedback.text
            placeholderText: qsTr("输入正整数，单位：token")
            selectByMouse: true
            inputMethodHints: Qt.ImhDigitsOnly
        }
        ModelSettingsLabel {
            Layout.fillWidth: true
            visible: contextOption.checked && page.controller.selectedIndex >= 0
            text: page.controller.hasContextOverride ? qsTr("上下文窗口覆盖：%1 token").arg(page.controller.contextWindow)
                  : page.controller.contextWindow ? qsTr("继承的上下文窗口：%1 token").arg(page.controller.contextWindow)
                  : qsTr("上下文窗口：未配置覆盖")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        GX.TextField {
            id: contextField
            background: SettingsFieldBackground { editor: contextField }
            Layout.fillWidth: true
            visible: contextOption.checked
            enabled: page.editing && page.controller.contextWritable && !page.controller.busy
            Accessible.name: qsTr("上下文窗口 token 数")
            Accessible.description: feedback.text
            placeholderText: qsTr("输入正整数，单位：token")
            selectByMouse: true
            inputMethodHints: Qt.ImhDigitsOnly
        }
        ModelSettingsLabel {
            Layout.fillWidth: true
            visible: temperatureOption.checked || topPOption.checked
            wrapMode: Text.Wrap
            text: temperatureOption.checked
                ? qsTr("此处不支持保存模型默认温度。单次请求可指定温度，但不会更改模型默认值。")
                : qsTr("此处不支持保存模型默认 Top-p。")
        }
        Loader {
            id: pricingLoader
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            active: page.editing && pricingOption.checked
            visible: active
            sourceComponent: ModelPricingEditor { controller: page.controller; editing: page.editing }
            onLoaded: item.loadQuote()
        }
        Loader {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            active: page.editing && catalogOption.checked
            visible: active
            sourceComponent: CatalogMetadataEditor {
                controller: page.catalogController
                provider: targetBox.selection?.provider ?? ""
                editing: page.editing
                onFeedbackReady: message => page.feedbackReady(message)
            }
        }
        Flow {
            Layout.fillWidth: true
            visible: !catalogOption.checked
            spacing: Metrics.spaceM
            SettingsActionButton {
                highlighted: true
                text: qsTr("保存输出上限")
                visible: !contextOption.checked && !pricingOption.checked
                enabled: page.editing && outputOption.checked && page.controller.writable && !page.controller.busy
                    && limitField.text.length > 0 && limitField.text !== page.controller.cap
                onClicked: page.controller.save(limitField.text)
            }
            SettingsActionButton {
                highlighted: true
                text: qsTr("保存上下文窗口")
                visible: contextOption.checked
                enabled: page.editing && page.controller.contextWritable && !page.controller.busy
                    && contextField.text.length > 0 && contextField.text !== page.controller.contextWindow
                onClicked: page.controller.saveContextWindow(contextField.text)
            }
            SettingsActionButton {
                text: qsTr("清除上下文覆盖")
                visible: contextOption.checked
                enabled: page.editing && page.controller.contextWritable && !page.controller.busy && page.controller.hasContextOverride
                onClicked: page.controller.clearContextWindow()
            }
            SettingsActionButton {
                id: reloadButton
                text: qsTr("重新读取模型设置"); enabled: page.editing && !page.controller.busy
                onClicked: page.reread()
            }
            GX.BusyIndicator { running: page.controller.busy; visible: running; implicitHeight: 24; implicitWidth: 24 }
        }
        ModelSettingsLabel {
            id: feedback
            // Wrapped feedback can grow after the save notification has moved focus.
            function revealAfterLayout() {
                if (page.editing && visible && (page.activeField?.activeFocus || reloadButton.activeFocus))
                    page.feedbackReady(feedback)
            }
            onHeightChanged: revealAfterLayout()
            onYChanged: revealAfterLayout()
            visible: outputOption.checked || contextOption.checked || pricingOption.checked
            Layout.fillWidth: true; text: page.controller.statusText
            wrapMode: Text.Wrap; textFormat: Text.PlainText; Accessible.role: Accessible.StatusBar
        }
    }
}
