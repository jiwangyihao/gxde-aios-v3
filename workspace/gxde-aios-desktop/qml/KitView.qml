import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Frame {
    id: root
    required property var host
    required property string packageName
    required property string panelId
    required property var document
    property string attribution: packageName
    signal actionTriggered(string id, var args)
    implicitHeight: content.implicitHeight + topPadding + bottomPadding
    clip: true
    background: Rectangle {
        color: root.palette.base
        border.color: root.palette.mid
        radius: 6
    }
    ColumnLayout {
        id: content
        width: parent.width
        spacing: 10
        Label {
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
