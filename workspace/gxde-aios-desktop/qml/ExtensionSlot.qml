import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: root
    required property var host
    required property string slotName
    property string sessionId: ""
    property string messageId: ""
    property string watchToken: ""
    property bool initialized: false
    readonly property var entries: {
        host.revision
        return host.entriesForSlot(slotName, sessionId, messageId)
    }
    implicitWidth: actions.implicitWidth
    implicitHeight: Math.max(actions.implicitHeight, actions.height)
    visible: entries.length > 0

    function watch() {
        if (!initialized) return
        if (watchToken) host.unwatchSlot(watchToken)
        watchToken = host.watchSlot(slotName, sessionId, messageId)
    }
    onSlotNameChanged: watch()
    onSessionIdChanged: watch()
    onMessageIdChanged: watch()
    Component.onCompleted: { initialized = true; watch() }
    Component.onDestruction: { if (watchToken) host.unwatchSlot(watchToken) }

    Flow {
        id: actions
        width: root.width
        spacing: Metrics.spaceS
        Repeater {
            model: root.entries
            delegate: GX.ToolButton {
                id: actionButton
                required property var modelData
                objectName: "extension-" + root.slotName + "-" + modelData.id
                readonly property bool waiting: {
                    root.host.revision
                    return root.host.actionBusy(modelData.pkg, modelData.id, "")
                }
                text: (waiting ? qsTr("处理中… ") : "") + modelData.label
                enabled: modelData.available && !waiting
                focusPolicy: Qt.StrongFocus
                Accessible.name: modelData.label
                Accessible.description: modelData.reason || modelData.pluginTitle
                Keys.onReturnPressed: event => { if (enabled && !event.isAutoRepeat) clicked() }
                Keys.onEnterPressed: event => { if (enabled && !event.isAutoRepeat) clicked() }
                width: root.width > 0 ? Math.min(implicitWidth, root.width) : implicitWidth
                contentItem: GX.Label {
                    text: actionButton.text
                    color: GX.GxdePalette.buttonTextColor(actionButton, false)
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                }
                GX.ToolTip {
                    id: attribution
                    visible: actionButton.hovered || actionButton.visualFocus
                    text: qsTr("扩展：%1\n%2").arg(actionButton.modelData.pluginTitle).arg(actionButton.modelData.reason || actionButton.modelData.pkg)
                    contentItem: GX.Label { text: attribution.text; color: GX.GxdePalette.toolTipText; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                }
                onClicked: root.host.activateContribution(modelData.pkg, modelData.surface, modelData.id, root.sessionId, root.messageId)
            }
        }
    }
}
