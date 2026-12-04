import QtCore as Core
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: dialog
    objectName: "chatAppearanceDialog"
    required property var platform
    required property Window chatWindow
    property string scheme: "system"
    property bool materialWanted: true
    property bool reduceMotion: false
    readonly property bool effectiveDark: scheme === "dark" || (scheme === "system" && platform.dark)
    function applyFrameChoice() {
        platform.setChatDecorationScheme(scheme === "dark" ? Qt.Dark : scheme === "light" ? Qt.Light : Qt.Unknown)
    }
    title: qsTr("聊天外观")
    modal: true
    focus: true
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(440, chatWindow.width - 32)

    Core.Settings { id: preferences; category: "ChatAppearance" }
    Component.onCompleted: {
        const saved = preferences.value("scheme", "system")
        scheme = saved === "dark" || saved === "light" ? saved : "system"
        const savedMaterial = preferences.value("useBackdrop", true)
        materialWanted = savedMaterial === true || savedMaterial === "true"
        const savedMotion = preferences.value("reduceMotion", false)
        reduceMotion = savedMotion === true || savedMotion === "true"
        applyFrameChoice()
        platform.configureChatBackdrop(chatWindow, materialWanted)
    }
    function choose(mode) {
        if (scheme === mode) return
        preferences.setValue("scheme", mode)
        preferences.sync()
        scheme = mode
        applyFrameChoice()
    }
    function chooseMaterial(wanted) {
        if (materialWanted === wanted) return
        preferences.setValue("useBackdrop", wanted)
        preferences.sync()
        materialWanted = wanted
        platform.configureChatBackdrop(chatWindow, wanted)
    }

    contentItem: ColumnLayout {
        spacing: GX.Theme.spaceS
        GX.Label { text: qsTr("聊天窗口配色"); font.bold: true }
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
        GX.MenuSeparator { Layout.fillWidth: true }
        GX.Label {
            objectName: "chatDecorationStatus"; Layout.fillWidth: true
            text: dialog.platform.chatDecorationStatus.length && dialog.scheme !== "system"
                  ? qsTr("%1 — %2").arg(dialog.effectiveDark ? qsTr("聊天内容：深色") : qsTr("聊天内容：浅色")).arg(dialog.platform.chatDecorationStatus)
                  : dialog.platform.chatDecorationStatus
            visible: text.length > 0
            textFormat: Text.PlainText; wrapMode: Text.Wrap
        }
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
    footer: GX.DialogButtonBox {
        GX.PrimaryButton {
            objectName: "closeChatAppearance"; text: qsTr("完成"); Accessible.name: text
            DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole
        }
        onAccepted: dialog.close()
    }
}
