import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: root
    required property var host
    property string selectedSessionId: ""
    readonly property string documentToken: host.panel.rendered ? host.panel.viewToken || "" : ""
    onSelectedSessionIdChanged: {
        if (host && host.panelVisible && host.panel.sessionId && host.panel.sessionId !== selectedSessionId) host.closePanel()
    }
    visible: host.panelVisible
    frameWidth: Math.min(760, transientParent ? transientParent.width - 48 : 760)
    frameHeight: Math.min(720, transientParent ? transientParent.height - 48 : 720)
    title: qsTr("扩展")
    standardButtons: DialogButtonBox.Close
    onOpened: {
        windowState.returnFocusItem = transientParent ? transientParent.activeFocusItem : null
        if (transientParent) {
            x = transientParent.x + Math.round((transientParent.width - width) / 2)
            y = transientParent.y + Math.round((transientParent.height - height) / 2)
        }
        raise()
        requestActivate()
        const closeButton = standardButton(DialogButtonBox.Close)
        if (closeButton) closeButton.forceActiveFocus(Qt.OtherFocusReason)
    }
    onClosed: {
        if (host.panelVisible) host.closePanel()
        if (transientParent) transientParent.requestActivate()
        if (windowState.returnFocusItem) windowState.returnFocusItem.forceActiveFocus(Qt.OtherFocusReason)
        windowState.returnFocusItem = null
    }
    QtObject {
        id: windowState
        property Item returnFocusItem: null
    }
    ScrollView {
        id: panelScroll
        anchors.fill: parent
        Accessible.name: qsTr("扩展面板内容")
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
            width: panelScroll.availableWidth
            spacing: Metrics.spaceL
            GX.Label {
                Layout.fillWidth: true
                text: root.host.panel.title || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pixelSize: Metrics.titleSize
            }
            GX.BusyIndicator { running: root.host.panelBusy; visible: running; Layout.alignment: Qt.AlignHCenter }
            GX.Label {
                Layout.fillWidth: true
                visible: text.length > 0
                text: root.host.panel.error || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            Repeater {
                model: root.documentToken ? [root.documentToken] : []
                delegate: KitView {
                    required property string modelData
                    Layout.fillWidth: true
                    enabled: !root.host.panelBusy
                    host: root.host
                    packageName: root.host.panel.pkg || ""
                    panelId: root.host.panel.id || ""
                    document: root.host.panel.rendered || ({})
                    // A key/mouse release on this instance never borrows a replacement view's token.
                    Component.onCompleted: {
                        const token = modelData
                        actionTriggered.connect((id, args) => root.host.invokePanel(token, id, args))
                    }
                }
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
            GX.Button {
                objectName: "reloadExtensionPanel"
                text: qsTr("刷新扩展")
                Accessible.name: text
                enabled: !root.host.panelBusy && root.host.panel.canReload !== false
                onClicked: root.host.refreshPanel()
            }
        }
    }
}
