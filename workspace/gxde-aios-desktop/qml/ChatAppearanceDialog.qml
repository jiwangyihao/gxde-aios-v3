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
    readonly property bool toolkitBackdrop: Qt.platform.os === "windows" || Qt.platform.os === "osx"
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
        button.Accessible.name = Qt.binding(() => button.text)
        button.forceActiveFocus(Qt.PopupFocusReason)
    }
    onActiveFocusItemChanged: Qt.callLater(revealFocusedOption)

    function revealFocusedOption() {
        const item = activeFocusItem
        if (!visible || !item || item.parent !== options) return
        const view = scroll.contentItem
        const top = item.mapToItem(view.contentItem, 0, 0).y
        const bottom = top + Math.min(item.height, view.height)
        const target = Math.min(top, Math.max(view.contentY, bottom - view.height))
        view.contentY = Math.max(view.originY, Math.min(target, view.originY + view.contentHeight - view.height))
    }

    component WrappingCheckBox: GX.CheckBox {
        id: option
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Accessible.name: text
        contentItem: GX.Label {
            leftPadding: option.mirrored ? 0 : option.indicator.width + option.spacing
            rightPadding: option.mirrored ? option.indicator.width + option.spacing : 0
            text: option.text
            font: option.font
            color: option.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            verticalAlignment: Text.AlignVCenter
            Accessible.ignored: true
        }
    }

    Core.Settings { id: preferences; category: "ChatAppearance" }
    Component.onCompleted: {
        const saved = preferences.value("scheme", "system")
        scheme = saved === "dark" || saved === "light" ? saved : "system"
        const savedMaterial = preferences.value("useBackdrop", true)
        materialWanted = savedMaterial === true || savedMaterial === "true"
        const savedMotion = preferences.value("reduceMotion", false)
        reduceMotion = savedMotion === true || savedMotion === "true"
        if (!toolkitBackdrop) platform.configureChatBackdrop(chatWindow, materialWanted)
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
        if (!toolkitBackdrop) platform.configureChatBackdrop(chatWindow, wanted)
    }

    ScrollView {
        id: scroll
        anchors.fill: parent
        contentWidth: availableWidth
        clip: true
        leftPadding: mirrored ? bar.implicitWidth : 0
        rightPadding: mirrored ? 0 : bar.implicitWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical: GX.ScrollBar {
            id: bar
            parent: scroll
            x: scroll.mirrored ? 0 : scroll.width - width
            y: scroll.topPadding
            height: scroll.availableHeight
            visible: size < 1
        }
        onAvailableHeightChanged: Qt.callLater(dialog.revealFocusedOption)
        onAvailableWidthChanged: Qt.callLater(dialog.revealFocusedOption)
        ColumnLayout {
            id: options
            width: scroll.availableWidth
            spacing: Metrics.spaceS
            Keys.onPressed: event => {
                if (event.modifiers !== Qt.NoModifier) return
                if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                    const radios = schemes.buttons
                    const index = radios.indexOf(dialog.activeFocusItem)
                    if (index < 0) return
                    const offset = event.key === Qt.Key_Down ? 1 : -1
                    const next = radios[(index + offset + radios.length) % radios.length]
                    next.forceActiveFocus(Qt.TabFocusReason)
                    next.click()
                } else if (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown) {
                    const page = event.key === Qt.Key_PageDown ? bar.size : -bar.size
                    bar.position = Math.max(0, Math.min(1 - bar.size, bar.position + page))
                } else if (event.key === Qt.Key_Home || event.key === Qt.Key_End) {
                    bar.position = event.key === Qt.Key_End ? 1 - bar.size : 0
                } else {
                    return
                }
                event.accepted = true
            }
            GX.Label { text: qsTr("应用配色"); font.bold: true }
            ButtonGroup {
                id: schemes
                buttons: options.children.filter(child => child instanceof GX.RadioButton)
            }
            GX.RadioButton {
                objectName: "chatAppearanceSystem"; text: qsTr("跟随系统"); Accessible.name: text
                checked: dialog.scheme === "system"
                onClicked: dialog.choose("system")
            }
            GX.RadioButton {
                objectName: "chatAppearanceLight"; text: qsTr("浅色"); Accessible.name: text
                checked: dialog.scheme === "light"
                onClicked: dialog.choose("light")
            }
            GX.RadioButton {
                objectName: "chatAppearanceDark"; text: qsTr("深色"); Accessible.name: text
                checked: dialog.scheme === "dark"
                onClicked: dialog.choose("dark")
            }
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: qsTr("配色仅影响本应用，不更改系统设置。")
                textFormat: Text.PlainText; wrapMode: Text.Wrap
            }
            GX.MenuSeparator { Layout.fillWidth: true }
            WrappingCheckBox {
                objectName: "chatReduceMotion"; text: qsTr("减少会话切换动画")
                checked: dialog.reduceMotion
                onToggled: {
                    dialog.reduceMotion = checked
                    preferences.setValue("reduceMotion", checked)
                    preferences.sync()
                }
            }
            WrappingCheckBox {
                objectName: "chatBackdropPreference"; text: qsTr("使用系统背景材质")
                Accessible.description: backdropStatus.text
                checked: dialog.materialWanted
                onClicked: dialog.chooseMaterial(checked)
            }
            GX.Label {
                id: backdropStatus
                objectName: "chatBackdropStatus"; Layout.fillWidth: true
                Layout.minimumWidth: 0
                activeFocusOnTab: text.length > 0 && bar.size < 1
                background: Rectangle {
                    visible: backdropStatus.activeFocus
                    color: "transparent"
                    border.color: GX.GxdePalette.highlight
                    radius: Metrics.radiusS
                }
                text: !dialog.toolkitBackdrop ? dialog.platform.chatBackdropStatus
                      : !dialog.materialWanted ? qsTr("已关闭系统背景材质。")
                      : dialog.chatWindow.blurActive ? qsTr("已请求系统模糊。") : qsTr("当前使用不透明背景。")
                textFormat: Text.PlainText; wrapMode: Text.Wrap
            }
        }
    }
}
