import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

SurfaceCard {
    id: root
    required property var host
    required property string packageName
    required property string panelId
    required property var document
    property string attribution: packageName
    property bool deferChildren: true
    signal actionTriggered(string id, var args)
    implicitHeight: content.implicitHeight + topPadding + bottomPadding
    clip: true
    function containsFocus(item) {
        for (; item; item = item.parent) if (item === root) return true
        return false
    }
    ColumnLayout {
        id: content
        width: parent.width
        spacing: 10
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("扩展 · %1").arg(root.attribution)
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
            node: root.document || ({type: "unsupported", text: qsTr("暂无内容")})
            deferChildren: root.deferChildren
            trigger: function(id, args) { root.actionTriggered(id, args) }
        }
    }
}
