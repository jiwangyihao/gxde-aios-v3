import QtQuick
import QtQuick.Controls
import Gxde.Native 1.0

TextArea {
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
    background: null
    Accessible.role: Accessible.StaticText
    Accessible.name: plainText
    onLinkActivated: link => root.linkRequested(link)

    ChatMarkdownDocument {
        id: renderer
        document: root.textDocument
        source: root.markdown
        foreground: root.palette.text
        background: root.palette.alternateBase
    }
}
