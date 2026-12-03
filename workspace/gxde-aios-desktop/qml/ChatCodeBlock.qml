import QtQuick
import QtQuick.Controls
import Gxde.Native 1.0
import GxdeKit 1.0 as GX

GX.Card {
    id: root
    property string markdown: ""
    property string codeSource: ""
    property string language: ""
    readonly property string plainText: codeSource
    readonly property string selectedText: codeText.selectedText
    signal copyRequested()

    implicitWidth: 0
    implicitHeight: codeColumn.implicitHeight + topPadding + bottomPadding
    padding: GX.Theme.spaceM
    Accessible.role: Accessible.Grouping
    Accessible.name: qsTr("代码块")

    background: Rectangle {
        color: GX.Theme.subtle(root.palette)
        radius: GX.Theme.radiusM
    }
    contentItem: Column {
        id: codeColumn
        spacing: GX.Theme.spaceS

        Flow {
            width: parent.width
            spacing: GX.Theme.spaceS

            GX.Label {
                visible: root.language.length > 0
                width: Math.min(implicitWidth, parent.width)
                height: copyButton.height
                text: root.language
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
                font.family: "monospace"
            }
            GX.Button {
                id: copyButton
                objectName: "copyCodeButton"
                text: qsTr("复制代码")
                Accessible.name: text
                onClicked: root.copyRequested()
            }
            GX.CheckBox {
                id: wrapToggle
                objectName: "wrapCodeCheckBox"
                text: qsTr("代码换行")
                checked: false
                Accessible.name: text
                onToggled: {
                    codeViewport.cancelFlick()
                    codeViewport.contentX = 0
                }
            }
        }
        Flickable {
            id: codeViewport
            readonly property bool horizontalOverflow: !wrapToggle.checked && contentWidth > width
            width: parent.width
            contentWidth: codeText.width
            contentHeight: codeText.height
            implicitHeight: codeText.implicitHeight
                            + (horizontalOverflow ? horizontalBar.implicitHeight : 0)
            height: implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.HorizontalFlick
            interactive: horizontalOverflow

            // This is a read-only viewer. TextArea.flickable follows the edit cursor
            // to the end when unwrapping; only an explicit scroll should pan code.
            GX.TextArea {
                id: codeText
                width: wrapToggle.checked ? codeViewport.width : Math.max(codeViewport.width, implicitWidth)
                height: implicitHeight
                padding: 0
                readOnly: true
                selectByMouse: true
                selectByKeyboard: true
                activeFocusOnTab: true
                persistentSelection: true
                wrapMode: wrapToggle.checked ? TextEdit.Wrap : TextEdit.NoWrap
                textFormat: TextEdit.RichText
                font.family: "monospace"
                background: null
                Accessible.role: Accessible.StaticText
                Accessible.name: renderer.plainText

                ChatMarkdownDocument {
                    id: renderer
                    document: codeText.textDocument
                    source: root.markdown
                    foreground: GX.Theme.ink(codeText.palette)
                    background: GX.Theme.subtle(codeText.palette)
                }
            }
            ScrollBar.horizontal: GX.ScrollBar {
                id: horizontalBar
                policy: codeViewport.horizontalOverflow ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                Accessible.name: qsTr("代码水平滚动")
            }
        }
    }
}
