import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: page
    required property var store
    required property var ownerWindow
    signal feedbackReady(Item message)
    spacing: Metrics.spaceM

    component DirectoryButton: GX.Button {
        id: action
        focusPolicy: Qt.StrongFocus
        hoverEnabled: true
        leftPadding: Metrics.spaceL
        rightPadding: Metrics.spaceL
        Layout.minimumHeight: Metrics.controlHeight
        Accessible.name: text
        contentItem: GX.Label {
            text: action.text
            font: action.font
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            Accessible.ignored: true
            color: !action.enabled ? (GX.GxdePalette.dark ? "#a3a6ac" : "#62666c")
                 : !action.highlighted ? GX.GxdePalette.text
                 : GX.GxdePalette.dark ? "#b5dfff" : "#104d79"
        }
        background: Rectangle {
            implicitWidth: 80
            implicitHeight: Metrics.controlHeight
            radius: Metrics.radiusM
            color: !action.enabled ? GX.GxdePalette.settingsTile
                 : action.highlighted ? Qt.alpha(GX.GxdePalette.accent, action.down ? 0.40 : action.hovered ? 0.30 : 0.20)
                 : Qt.alpha(GX.GxdePalette.text, action.down ? 0.19 : action.hovered ? 0.14 : 0.09)
            border.width: action.visualFocus ? Metrics.focusWidth : 0
            border.color: GX.GxdePalette.dark ? GX.GxdePalette.highlight : Qt.darker(GX.GxdePalette.accent, 1.5)
        }
    }
    GX.Label {
        id: currentLabel
        color: GX.GxdePalette.text
        text: qsTr("当前目录")
        Accessible.ignored: true
    }
    GX.TextArea {
        id: currentDirectory
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        padding: Metrics.spaceM
        implicitHeight: Math.max(Metrics.controlHeight, Math.ceil(contentHeight) + topPadding + bottomPadding)
        background: SettingsFieldBackground { editor: currentDirectory }
        text: page.store.dataDirectory
        textFormat: TextEdit.PlainText
        wrapMode: TextEdit.WrapAnywhere
        readOnly: true
        activeFocusOnTab: true
        selectByKeyboard: true
        selectByMouse: true
        Accessible.name: currentLabel.text
        Accessible.readOnly: true
        Accessible.editable: false
        Keys.onEscapePressed: event => {
            event.accepted = event.modifiers === Qt.NoModifier && page.ownerWindow.closeOnEscape
            if (event.accepted) page.ownerWindow.close()
        }
    }
    GX.Label {
        Layout.fillWidth: true; wrapMode: Text.WordWrap
        textFormat: Text.PlainText
        color: GX.GxdePalette.dialogMessage
        Accessible.role: page.store.dataDirectoryRecoveryHint ? Accessible.AlertMessage : Accessible.StaticText
        Accessible.name: text
        text: page.store.dataDirectoryRecoveryHint || (page.store.dataDirectoryFixed
            ? qsTr("本次由 --data-dir 指定桌面数据和设置目录。如需更换，请用新的绝对目录启动。")
            : qsTr("选择本机目录。窗口设置和已有的旧版备份会复制到其中的 desk 文件夹，原目录保留。暂存记录、原件和待办不移动，DSH 和系统偏好不变。"))
    }
    GridLayout {
        visible: !page.store.dataDirectoryFixed
        columns: page.width >= 240 + browse.implicitWidth + columnSpacing ? 2 : 1
        columnSpacing: Metrics.spaceM
        rowSpacing: Metrics.spaceM
        Layout.fillWidth: true
        GX.TextField {
            id: candidate; Layout.fillWidth: true; placeholderText: qsTr("新目录的绝对路径")
            Layout.minimumWidth: 0
            background: SettingsFieldBackground { editor: candidate }
            Accessible.name: qsTr("新数据目录"); selectByMouse: true
            onTextEdited: result.text = ""
        }
        DirectoryButton {
            id: browse
            text: qsTr("浏览目录…")
            onClicked: page.store.chooseDataDirectory(page.ownerWindow)
        }
    }
    DirectoryButton {
        id: applyDirectory
        visible: !page.store.dataDirectoryFixed
        highlighted: true
        text: qsTr("切换桌面数据目录"); enabled: candidate.text.length > 0
        onClicked: {
            if (page.store.switchDataDirectory(candidate.text)) {
                result.text = qsTr("已启用所选目录。原目录保留，暂存内容和待办未移动。")
                candidate.clear()
            } else result.text = page.store.error
            result.revealWhenFocused()
        }
    }
    GX.Label {
        id: result; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
        visible: text.length > 0
        padding: Metrics.spaceM
        color: GX.GxdePalette.text
        background: Rectangle { radius: Metrics.radiusS; color: GX.GxdePalette.settingsTile }
        Accessible.role: Accessible.AlertMessage
        function revealWhenFocused() {
            if (text.length && applyDirectory.activeFocus) page.feedbackReady(result)
        }
        onHeightChanged: revealWhenFocused()
        onYChanged: revealWhenFocused()
    }
    Connections {
        target: page.store
        function onDataDirectoryChosen(path) { candidate.text = path; result.text = "" }
    }
}
