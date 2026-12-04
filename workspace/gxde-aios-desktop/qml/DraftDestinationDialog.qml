import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: chooser
    required property var engine
    property var destination: null
    property string stagedText: ""
    property var stagedItems: []
    signal transferRequested(var session, string text, var items)
    function choose(text, items) {
        stagedText = text
        stagedItems = items
        destination = engine.selectedSession
        open()
    }
    onClosed: { destination = null; stagedText = ""; stagedItems = [] }
    parent: Overlay.overlay
    anchors.centerIn: parent
    modal: true
    title: qsTr("选择草稿会话")
    width: Math.min(610, parent ? parent.width - 40 : 610)
    height: Math.min(540, parent ? parent.height - 40 : 540)
    contentItem: ColumnLayout {
        GX.Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: qsTr("选择原图和文字要加入的草稿。此步只在本机操作，不上传，也不发送。") }
        GX.Label { Layout.fillWidth: true; visible: !chooser.engine.connected; wrapMode: Text.Wrap; text: qsTr("连接中断，暂不能选择目标。原件仍在暂存区。") }
        ListView {
            id: choices
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: GX.Theme.spaceXS
            model: chooser.engine.sessions
            ScrollBar.vertical: GX.ScrollBar {}
            delegate: GX.ItemDelegate {
                id: row
                required property string title
                required property string sessionId
                required property string cwd
                required property var session
                width: choices.width
                highlighted: chooser.destination === session
                Accessible.name: qsTr("选择草稿目标：%1").arg(title || sessionId)
                Accessible.description: cwd + " · " + sessionId
                contentItem: ColumnLayout {
                    GX.Label { Layout.fillWidth: true; text: row.title || qsTr("未命名会话"); textFormat: Text.PlainText; elide: Text.ElideRight; font.bold: row.highlighted }
                    GX.Label { Layout.fillWidth: true; text: row.cwd + " · " + row.sessionId; textFormat: Text.PlainText; elide: Text.ElideMiddle; opacity: 0.75 }
                }
                onClicked: chooser.destination = session
            }
            GX.Label { anchors.centerIn: parent; visible: choices.count === 0; text: qsTr("尚无会话。请先创建会话；原件仍在暂存区。") }
        }
        RowLayout {
            Layout.fillWidth: true
            GX.Button { text: qsTr("取消"); onClicked: chooser.reject() }
            Item { Layout.fillWidth: true }
            GX.PrimaryButton {
                objectName: "confirmDraftDestination"
                text: qsTr("加入此会话草稿")
                enabled: chooser.engine.connected && !!chooser.destination
                onClicked: {
                    chooser.transferRequested(chooser.destination, chooser.stagedText, chooser.stagedItems)
                    chooser.close()
                }
            }
        }
    }
}
