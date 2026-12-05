import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: chooser
    required property var engine
    required property rect availableArea
    readonly property bool compact: availableArea.height > 0 && availableArea.height < 360
    property var destination: null
    property string stagedText: ""
    property var stagedItems: []
    signal transferRequested(var session, string text, var items)
    function choose(text, items) {
        stagedText = text
        stagedItems = items
        destination = engine.connected ? engine.selectedSession : null
        choices.positionViewAtBeginning()
        open()
        fitPosition()
    }
    function fitPosition() {
        if (!visible || availableArea.width <= 0 || availableArea.height <= 0) return
        x = Math.max(availableArea.x, Math.min(x, availableArea.x + availableArea.width - width))
        y = Math.max(availableArea.y, Math.min(y, availableArea.y + availableArea.height - height))
    }
    function reconcileDestination() {
        if (destination && engine.sessionForId(destination.sessionId) !== destination) {
            if (visible && joinButton.activeFocus)
                cancelButton.forceActiveFocus(Qt.OtherFocusReason)
            destination = null
        }
    }
    Connections {
        target: chooser.engine.sessions
        function onRowsRemoved() { chooser.reconcileDestination() }
        function onModelReset() { chooser.reconcileDestination() }
    }
    Connections {
        target: chooser.engine
        function onChanged() {
            if (!chooser.engine.connected) chooser.destination = null
        }
    }
    onAvailableAreaChanged: if (visible) Qt.callLater(fitPosition)
    onOpened: cancelButton.forceActiveFocus(Qt.PopupFocusReason)
    onClosed: { destination = null; stagedText = ""; stagedItems = [] }
    modality: Qt.WindowModal
    title: qsTr("选择草稿会话")
    // Keep normal frame dimensions. Give the work area to content rather than shadow on short screens.
    shadowRadius: compact ? 0 : 20
    contentPadding: compact ? Metrics.spaceS : Metrics.spaceXL
    frameWidth: Math.max(1, Math.min(610, availableArea.width > 0 ? availableArea.width - 2 * shadowRadius : 610,
                                      transientParent ? Math.max(280, transientParent.width - 2 * shadowRadius - 40) : 610))
    frameHeight: Math.max(1, Math.min(540, availableArea.height > 0 ? availableArea.height - 2 * shadowRadius : 540,
                                       transientParent ? (compact ? transientParent.height : Math.max(280, transientParent.height - 2 * shadowRadius - 40)) : 540))
    ColumnLayout {
        anchors.fill: parent
        GX.Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: qsTr("选择会话，将图文放入本机草稿，检查后再发送。") }
        GX.Label { Layout.fillWidth: true; visible: !chooser.engine.connected; wrapMode: Text.Wrap; text: qsTr("连接中断。请重新连接，再从暂存区选择会话。") }
        GX.Label { Layout.fillWidth: true; visible: choices.count === 0; wrapMode: Text.Wrap; text: qsTr("还没有会话。请先新建会话，再回来添加图文。") }
        ListView {
            id: choices
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: Metrics.spaceXS
            activeFocusOnTab: true
            enabled: count > 0 && chooser.engine.connected
            onEnabledChanged: {
                if (!enabled && chooser.visible)
                    cancelButton.forceActiveFocus(Qt.OtherFocusReason)
            }
            keyNavigationEnabled: true
            KeyNavigation.tab: joinButton.enabled ? joinButton : cancelButton
            KeyNavigation.backtab: cancelButton
            Keys.onSpacePressed: if (currentItem && currentItem.enabled) chooser.destination = currentItem.session
            Keys.onReturnPressed: if (currentItem && currentItem.enabled) chooser.destination = currentItem.session
            Keys.onEnterPressed: if (currentItem && currentItem.enabled) chooser.destination = currentItem.session
            model: chooser.engine.sessions
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: GX.ItemDelegate {
                id: row
                required property int index
                required property string title
                required property string sessionId
                required property string cwd
                required property var session
                width: choices.width
                enabled: chooser.engine.connected
                activeFocusOnTab: false
                focus: ListView.isCurrentItem
                highlighted: chooser.destination === session
                Accessible.name: qsTr("选择草稿目标：%1").arg(title || sessionId)
                Accessible.description: cwd + " · " + sessionId
                Accessible.role: Accessible.ListItem
                Accessible.selectable: enabled
                Accessible.selected: chooser.destination === session
                contentItem: ColumnLayout {
                    GX.Label { Layout.fillWidth: true; text: row.title || qsTr("未命名会话"); textFormat: Text.PlainText; elide: Text.ElideRight; font.bold: row.highlighted }
                    GX.Label { Layout.fillWidth: true; text: row.cwd + " · " + row.sessionId; textFormat: Text.PlainText; elide: Text.ElideMiddle; opacity: 0.75 }
                }
                onClicked: { choices.currentIndex = index; chooser.destination = session }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            GX.Button {
                id: cancelButton
                text: qsTr("取消")
                KeyNavigation.tab: choices.enabled ? choices : (joinButton.enabled ? joinButton : cancelButton)
                KeyNavigation.backtab: joinButton.enabled ? joinButton : (choices.enabled ? choices : cancelButton)
                onClicked: chooser.reject()
            }
            Item { Layout.fillWidth: true }
            GX.Button {
                id: joinButton
                KeyNavigation.tab: cancelButton
                KeyNavigation.backtab: choices
                highlighted: true
                objectName: "confirmDraftDestination"
                text: qsTr("加入此会话草稿")
                enabled: chooser.engine.connected && !!chooser.destination
                onClicked: {
                    if (!chooser.engine.connected || !chooser.destination
                            || chooser.engine.sessionForId(chooser.destination.sessionId) !== chooser.destination) return
                    chooser.transferRequested(chooser.destination, chooser.stagedText, chooser.stagedItems)
                    chooser.accept()
                }
            }
        }
    }
}
