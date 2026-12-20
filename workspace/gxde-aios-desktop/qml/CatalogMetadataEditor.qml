import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: page
    required property var controller
    required property string provider
    required property bool editing
    signal feedbackReady(Item message)
    implicitHeight: contents.implicitHeight
    property bool initialized: false
    readonly property bool emptyDraft: /^[\t\n\r ]*\[[\t\n\r ]*\][\t\n\r ]*$/.test(catalogText.text)
    function selectProvider() {
        if (!initialized) return
        if (editing) controller.open(provider)
        else controller.close()
    }
    onProviderChanged: selectProvider()
    function showSaveFeedback() {
        if (!page.editing || !page.visible) return
        const button = saveCatalog.enabled ? saveCatalog : reloadCatalog
        button.forceActiveFocus(Qt.TabFocusReason)
        page.feedbackReady(feedback)
    }

    onEditingChanged: selectProvider()
    Component.onCompleted: { initialized = true; selectProvider() }
    Component.onDestruction: controller.close()
    Connections {
        target: page.controller
        function onLoaded() { catalogText.text = page.controller.modelsJson; emptyConfirmation.checked = false }
        function onSaveFinished() { Qt.callLater(page.showSaveFeedback) }
    }
    ColumnLayout {
        id: contents
        width: page.width
        spacing: Metrics.spaceM
        ModelSettingsLabel {
            Layout.fillWidth: true
            text: qsTr("模型目录元数据")
            font.bold: true
        }
        GX.ComboBox {
            Layout.minimumHeight: 24
            focusPolicy: Qt.StrongFocus
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            model: page.controller.providers
            textRole: "label"
            currentIndex: page.controller.selectedIndex
            enabled: page.editing && !page.controller.busy
            Accessible.name: qsTr("官方目录中已配置的提供者")
            onActivated: index => page.controller.select(index)
        }
        ModelSettingsLabel {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: page.controller.provider.length ? qsTr("提供者：%1\n端点来源：%2\n目录修订：%3")
                .arg(page.controller.provider).arg(page.controller.origin || qsTr("未读取")).arg(page.controller.revision || qsTr("未读取"))
                : qsTr("请先选择已配置的提供者")
        }
        ScrollView {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredHeight: Math.min(Math.max(catalogText.implicitHeight, 140), 360)
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: GX.ScrollBar {}
            GX.TextArea {
                id: catalogText
                focusPolicy: Qt.StrongFocus
                readOnly: !page.editing || !page.controller.ready || page.controller.busy
                wrapMode: TextEdit.WrapAnywhere
                selectByMouse: true
                selectByKeyboard: true
                textFormat: TextEdit.PlainText
                background: SettingsFieldBackground { editor: catalogText }
                placeholderText: qsTr("模型列表（JSON 数组）")
                Accessible.name: qsTr("完整模型目录元数据 JSON")
                Accessible.description: feedback.text
            }
        }
        GX.CheckBox {
            id: emptyConfirmation
            focusPolicy: Qt.StrongFocus
            visible: page.emptyDraft && page.controller.ready
            enabled: page.editing && !page.controller.busy
            text: qsTr("我确认将此提供者的显式模型目录保存为空数组")
        }
        Flow {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            SettingsActionButton {
                text: qsTr("重新读取目录")
                id: reloadCatalog
                enabled: page.editing && !page.controller.busy
                onClicked: page.controller.refresh()
            }
            SettingsActionButton {
                text: qsTr("官方发现（不保存）")
                enabled: page.editing && page.controller.ready && !page.controller.busy
                onClicked: page.controller.discover()
            }
            SettingsActionButton {
                text: qsTr("提交目录保存")
                id: saveCatalog
                highlighted: true
                enabled: page.editing && page.controller.ready && !page.controller.busy
                    && catalogText.length > 0 && (!page.emptyDraft || emptyConfirmation.checked)
                onClicked: page.controller.save(catalogText.text)
            }
            GX.BusyIndicator { running: page.controller.busy; visible: running; implicitHeight: 24; implicitWidth: 24 }
        }
        ModelSettingsLabel {
            id: feedback
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: page.controller.statusText
            Accessible.role: Accessible.StatusBar
            // Pretty-printing a saved draft can move this message after focus was restored.
            function revealAfterLayout() {
                if (page.editing && (saveCatalog.activeFocus || reloadCatalog.activeFocus))
                    page.feedbackReady(feedback)
            }
            onHeightChanged: revealAfterLayout()
            onYChanged: revealAfterLayout()
        }
    }
}
