import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: root
    required property var host
    parent: Overlay.overlay
    modal: true
    visible: host.panelVisible
    width: Math.min(760, parent ? parent.width - 32 : 760)
    height: Math.min(720, parent ? parent.height - 32 : 720)
    x: parent ? (parent.width - width) / 2 : 0
    y: parent ? (parent.height - height) / 2 : 0
    title: qsTr("Extension panel")
    standardButtons: Dialog.Close
    onRejected: host.closePanel()
    onClosed: { if (host.panelVisible) host.closePanel() }
    contentItem: GX.ScrollView {
        Accessible.name: qsTr("扩展面板内容")
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
            width: parent.width
            spacing: GX.Theme.spaceL
            GX.Label {
                Layout.fillWidth: true
                text: root.host.panel.title || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pixelSize: GX.Theme.titleSize
            }
            GX.BusyIndicator { running: root.host.panelBusy; visible: running; Layout.alignment: Qt.AlignHCenter }
            GX.Label {
                Layout.fillWidth: true
                visible: text.length > 0
                text: root.host.panel.error || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            KitView {
                Layout.fillWidth: true
                visible: !!root.host.panel.rendered
                enabled: !root.host.panelBusy
                host: root.host
                packageName: root.host.panel.pkg || ""
                panelId: root.host.panel.id || ""
                document: root.host.panel.rendered || ({})
                attribution: root.host.panel.pkg || ""
                onActionTriggered: (id, args) => root.host.invokePanel(id, args)
            }
            GX.Label {
                Layout.fillWidth: true
                text: (root.host.panel.issues || []).join("\n") + (root.host.panel.serverIssues ? "\n" + root.host.panel.serverIssues : "")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                visible: text.length > 0
            }
            GX.Label {
                Layout.fillWidth: true
                text: root.host.lastError
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                visible: text.length > 0
            }
            GX.Button { text: qsTr("Reload panel"); enabled: !root.host.panelBusy; onClicked: root.host.refreshPanel() }
        }
    }
}
