import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import Gxde.Native 1.0

GX.Pane {
    id: root
    property string markdown: ""
    property bool streaming: false
    property bool initialized: false
    property string renderedSource: ""
    readonly property string plainText: sectionText("plainText", "\n\n")
    readonly property string selectedText: sectionText("selectedText", "\n")
    signal linkRequested(string url)

    implicitWidth: 0
    implicitHeight: sectionsColumn.implicitHeight
    padding: 0
    background: null
    Accessible.role: Accessible.Grouping
    Accessible.name: qsTr("消息正文")

    function sectionText(propertyName, separator) {
        const parts = []
        for (let i = 0; i < sectionsColumn.children.length; ++i) {
            const child = sectionsColumn.children[i]
            if (child !== sectionRepeater && child[propertyName])
                parts.push(child[propertyName])
        }
        return parts.join(separator)
    }

    function publishSource() {
        renderTimer.stop()
        renderedSource = markdown
    }

    onMarkdownChanged: {
        if (!initialized)
            return
        if (streaming) {
            if (!renderTimer.running)
                renderTimer.start()
        } else {
            publishSource()
        }
    }
    onStreamingChanged: {
        if (initialized && !streaming)
            publishSource()
    }
    Component.onCompleted: {
        initialized = true
        publishSource()
    }

    MarkdownSections {
        id: sections
        source: root.renderedSource
    }
    Timer {
        id: renderTimer
        interval: 40
        onTriggered: root.publishSource()
    }
    contentItem: Column {
        id: sectionsColumn
        spacing: 10

        Repeater {
            id: sectionRepeater
            model: sections
            delegate: Loader {
                id: sectionLoader
                required property int index
                required property string sectionKind
                required property string markdownSource
                required property string codeSource
                required property string language
                readonly property string plainText: item ? item.plainText : ""
                readonly property string selectedText: item ? item.selectedText : ""
                width: sectionsColumn.width
                sourceComponent: sectionKind === "code" ? codeComponent : proseComponent

                Component {
                    id: proseComponent
                    ChatMarkdownBody {
                        markdown: sectionLoader.markdownSource
                        font: root.font
                        palette: root.palette
                        onLinkRequested: url => root.linkRequested(url)
                    }
                }
                Component {
                    id: codeComponent
                    ChatCodeBlock {
                        markdown: sectionLoader.markdownSource
                        codeSource: sectionLoader.codeSource
                        language: sectionLoader.language
                        font: root.font
                        palette: root.palette
                        onCopyRequested: sections.copyCode(sectionLoader.index)
                    }
                }
            }
        }
    }
}
