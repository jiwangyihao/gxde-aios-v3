import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Card {
    id: root
    required property var host
    required property string packageName
    required property string panelId
    required property var document
    property string attribution: packageName
    signal actionTriggered(string id, var args)
    implicitHeight: content.implicitHeight + topPadding + bottomPadding
    clip: true
    ColumnLayout {
        id: content
        width: parent.width
        spacing: 10
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("Plugin content · %1").arg(root.attribution)
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.bold: true
            Accessible.name: text
        }
        KitNode {
            Layout.fillWidth: true
            host: root.host
            packageName: root.packageName
            panelId: root.panelId
            node: root.document || ({type: "unsupported", text: qsTr("No plugin view")})
            trigger: function(id, args) { root.actionTriggered(id, args) }
        }
    }
}
