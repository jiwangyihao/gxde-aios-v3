import QtQuick
import QtQuick.Controls
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX

GX.TextArea {
    id: root
    property string markdown: ""
    readonly property string plainText: renderer.plainText
    signal linkRequested(string url)

    implicitWidth: 0
    padding: 0
    readOnly: true
    selectByMouse: true
    selectByKeyboard: true
    activeFocusOnTab: true
    wrapMode: TextEdit.Wrap
    textFormat: TextEdit.RichText
    persistentSelection: true
    // Keep the raster scene graph from discarding the underpaint at fractional glyph edges.
    selectionColor: GraphicsInfo.api === GraphicsInfo.Software
                    ? Qt.alpha(GX.GxdePalette.highlight, 0.92) : GX.GxdePalette.highlight
    background: null
    Accessible.role: Accessible.StaticText
    Accessible.name: plainText
    onLinkActivated: link => root.linkRequested(link)

    ChatMarkdownDocument {
        id: renderer
        document: root.textDocument
        source: root.markdown
        foreground: GX.GxdePalette.text
        background: Qt.tint(GX.GxdePalette.window, GX.GxdePalette.itemHover)
    }
}
