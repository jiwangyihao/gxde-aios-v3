import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    objectName: "chatAppearanceDialog"
    required property var platform
    required property Window chatWindow
    property string scheme: "system"
    property bool materialWanted: true
    property bool reduceMotion: false
    readonly property bool effectiveDark: GX.GxdeTheme.isDark
    title: qsTr("应用外观")
    modality: Qt.WindowModal
    transientParent: chatWindow
    frameWidth: Math.max(280, Math.min(440, chatWindow.width - 2 * shadowRadius - 32))
    frameHeight: Math.max(280, Math.min(460, chatWindow.height - 2 * shadowRadius - 32))
    standardButtons: DialogButtonBox.Ok
    onOpened: {
        const button = standardButton(DialogButtonBox.Ok)
        button.objectName = "closeChatAppearance"
        button.text = qsTr("完成")
        button.forceActiveFocus(Qt.PopupFocusReason)
    }

    Core.Settings { id: preferences; category: "ChatAppearance" }
    Component.onCompleted: {
        const saved = preferences.value("scheme", "system")
        scheme = saved === "dark" || saved === "light" ? saved : "system"
        const savedMaterial = preferences.value("useBackdrop", true)
        materialWanted = savedMaterial === true || savedMaterial === "true"
        const savedMotion = preferences.value("reduceMotion", false)
        reduceMotion = savedMotion === true || savedMotion === "true"
        platform.configureChatBackdrop(chatWindow, materialWanted)
    }
    function choose(mode) {
        if (scheme === mode) return
        preferences.setValue("scheme", mode)
        preferences.sync()
        scheme = mode
    }
    function chooseMaterial(wanted) {
        if (materialWanted === wanted) return
        preferences.setValue("useBackdrop", wanted)
        preferences.sync()
        materialWanted = wanted
        platform.configureChatBackdrop(chatWindow, wanted)
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth
        clip: true
        ColumnLayout {
            width: scroll.availableWidth
            spacing: Metrics.spaceS
            GX.Label { text: qsTr("应用配色"); font.bold: true }
            ButtonGroup { id: schemes }
            GX.RadioButton {
                objectName: "chatAppearanceSystem"; text: qsTr("跟随系统"); Accessible.name: text
                ButtonGroup.group: schemes; checked: dialog.scheme === "system"
                onClicked: dialog.choose("system")
            }
            GX.RadioButton {
                objectName: "chatAppearanceLight"; text: qsTr("浅色"); Accessible.name: text
                ButtonGroup.group: schemes; checked: dialog.scheme === "light"
                onClicked: dialog.choose("light")
            }
            GX.RadioButton {
                objectName: "chatAppearanceDark"; text: qsTr("深色"); Accessible.name: text
                ButtonGroup.group: schemes; checked: dialog.scheme === "dark"
                onClicked: dialog.choose("dark")
            }
            GX.Label {
                Layout.fillWidth: true
                text: qsTr("配色仅影响本应用，不更改系统设置。")
                textFormat: Text.PlainText; wrapMode: Text.Wrap
            }
            GX.MenuSeparator { Layout.fillWidth: true }
            GX.CheckBox {
                text: qsTr("减少会话切换动画"); Accessible.name: text
                checked: dialog.reduceMotion
                onToggled: {
                    dialog.reduceMotion = checked
                    preferences.setValue("reduceMotion", checked)
                    preferences.sync()
                }
            }
            GX.CheckBox {
                objectName: "chatBackdropPreference"; text: qsTr("使用系统背景材质"); Accessible.name: text
                checked: dialog.materialWanted
                onClicked: dialog.chooseMaterial(checked)
            }
            GX.Label {
                objectName: "chatBackdropStatus"; Layout.fillWidth: true
                text: dialog.platform.chatBackdropStatus; textFormat: Text.PlainText; wrapMode: Text.Wrap
            }
        }
    }
}
