import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

SurfaceCard {
    id: root
    property var session: null
    property bool expanded: false
    signal editRequested(string itemId, string text)
    padding: Metrics.spaceM
    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceXS
        GX.ToolButton {
            id: toggle
            focusPolicy: Qt.StrongFocus
            Keys.onDownPressed: event => { event.accepted = root.expanded && queue.focusEditor(0) }
            text: root.expanded ? qsTr("收起待发送队列（%1）").arg(root.session ? root.session.queuedMessages.length : 0)
                                : qsTr("查看待发送队列（%1）").arg(root.session ? root.session.queuedMessages.length : 0)
            onClicked: root.expanded = !root.expanded
        }
        ListView {
            id: queue
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(160, contentHeight)
            visible: root.expanded
            clip: true
            spacing: Metrics.spaceXS
            model: root.expanded && root.session ? root.session.queuedMessages : []
            ScrollBar.vertical: GX.ScrollBar {}
            function focusEditor(index) {
                if (index < 0 || index >= count || !root.session || !root.session.ready) return false
                currentIndex = index
                positionViewAtIndex(index, ListView.Contain)
                currentItem.focusEditor()
                return true
            }
            delegate: RowLayout {
                id: row
                required property int index
                function focusEditor() { edit.forceActiveFocus(Qt.TabFocusReason) }
                required property var modelData
                width: queue.width - 12
                spacing: Metrics.spaceS
                GX.Label {
                    id: preview
                    Layout.fillWidth: true
                    text: row.modelData.text || qsTr("包含附件的消息")
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    maximumLineCount: 2
                    wrapMode: Text.Wrap
                }
                GX.ToolButton {
                    id: edit
                    focusPolicy: Qt.StrongFocus
                    Accessible.description: preview.text
                    onActiveFocusChanged: if (activeFocus) queue.currentIndex = row.index
                    Keys.onDownPressed: event => { event.accepted = queue.focusEditor(row.index + 1) }
                    Keys.onUpPressed: {
                        if (row.index === 0) toggle.forceActiveFocus(Qt.BacktabFocusReason)
                        else queue.focusEditor(row.index - 1)
                    }
                    Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                    Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
                    text: qsTr("编辑")
                    enabled: !!root.session && root.session.ready
                    onClicked: root.editRequested(row.modelData.itemId, row.modelData.text || "")
                }
                GX.ToolButton {
                    text: qsTr("立即引导")
                    enabled: !!root.session && root.session.ready
                    onClicked: root.session.steerQueued(row.modelData.itemId)
                }
                GX.ToolButton {
                    text: qsTr("移除")
                    enabled: !!root.session && root.session.ready
                    onClicked: root.session.removeQueued(row.modelData.itemId)
                }
            }
        }
    }
}
