import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Frame {
    id: root
    property var session: null
    property bool expanded: false
    signal editRequested(string itemId, string text)
    padding: 8
    ColumnLayout {
        anchors.fill: parent
        spacing: 4
        ToolButton {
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
            spacing: 4
            model: root.expanded && root.session ? root.session.queuedMessages : []
            ScrollBar.vertical: ScrollBar {}
            delegate: RowLayout {
                id: row
                required property var modelData
                width: queue.width - 12
                spacing: 6
                Label {
                    Layout.fillWidth: true
                    text: row.modelData.text || qsTr("包含附件的消息")
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    maximumLineCount: 2
                    wrapMode: Text.Wrap
                }
                ToolButton {
                    text: qsTr("编辑")
                    enabled: !!root.session && root.session.ready
                    onClicked: root.editRequested(row.modelData.itemId, row.modelData.text || "")
                }
                ToolButton {
                    text: qsTr("立即引导")
                    enabled: !!root.session && root.session.ready
                    onClicked: root.session.steerQueued(row.modelData.itemId)
                }
                ToolButton {
                    text: qsTr("移除")
                    enabled: !!root.session && root.session.ready
                    onClicked: root.session.removeQueued(row.modelData.itemId)
                }
            }
        }
    }
}
