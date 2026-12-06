import QtQuick
import QtQuick.Controls
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

SurfaceCard {
    id: root
    property string markdown: ""
    property string codeSource: ""
    property string language: ""
    readonly property string plainText: codeSource
    readonly property string selectedText: codeText.selectedText
    signal copyRequested()

    implicitWidth: 0
    implicitHeight: codeColumn.implicitHeight + topPadding + bottomPadding
    padding: Metrics.spaceM
    Accessible.role: Accessible.Grouping
    Accessible.name: qsTr("代码块")

    background: Rectangle {
        color: Qt.tint(GX.GxdePalette.window, GX.GxdePalette.itemHover)
        radius: Metrics.radiusM
    }
    contentItem: Column {
        id: codeColumn
        spacing: Metrics.spaceS

        Flow {
            width: parent.width
            spacing: Metrics.spaceS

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
            contentWidth: wrapToggle.checked ? width : Math.max(width, codeText.implicitWidth + codeText.cursorRectangle.width)
            contentHeight: codeText.height
            implicitHeight: codeText.implicitHeight
                            + (horizontalOverflow ? horizontalBar.implicitHeight : 0)
            height: implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.HorizontalFlick
            interactive: horizontalOverflow

            // Only an active reader moves the viewport; reflowing an idle block stays at the origin.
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
                function revealCaret() {
                    if (!activeFocus || !codeViewport.horizontalOverflow) return
                    const caret = cursorRectangle
                    const left = codeViewport.contentX
                    if (caret.x < left)
                        codeViewport.contentX = Math.max(0, caret.x)
                    else if (caret.x + caret.width > left + codeViewport.width)
                        codeViewport.contentX = Math.min(codeViewport.contentWidth - codeViewport.width,
                                                        caret.x + caret.width - codeViewport.width)
                }
                onCursorPositionChanged: revealCaret()
                onActiveFocusChanged: {
                    if (focusReason === Qt.TabFocusReason || focusReason === Qt.BacktabFocusReason) revealCaret()
                }

                ChatMarkdownDocument {
                    id: renderer
                    document: codeText.textDocument
                    source: root.markdown
                    foreground: GX.GxdePalette.text
                    background: Qt.tint(GX.GxdePalette.window, GX.GxdePalette.itemHover)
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
