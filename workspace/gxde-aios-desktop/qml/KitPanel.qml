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
    // Close is outside the viewport. These keys also work when it has focus.
    readonly property bool canPage: active && panelBar.size < 1
    Shortcut { sequence: "PgDown"; enabled: root.canPage; onActivated: root.pageTo(panelBar.position + panelBar.size) }
    Shortcut { sequence: "PgUp"; enabled: root.canPage; onActivated: root.pageTo(panelBar.position - panelBar.size) }
    Shortcut { sequence: "Home"; enabled: root.canPage; onActivated: root.pageTo(0) }
    Shortcut { sequence: "End"; enabled: root.canPage; onActivated: root.pageTo(1 - panelBar.size) }

    function focusedContentControl() {
        const control = activeFocusItem
        for (let item = control; item; item = item.parent) {
            if (item === panelContent) return control
        }
        return null
    }
    function pageTo(position) {
        panelBar.position = Math.max(0, Math.min(1 - panelBar.size, position))
        const control = focusedContentControl()
        if (!control) return
        const view = panelScroll.contentItem
        const y = control.mapToItem(view, 0, 0).y
        // Reading a different page must not leave Enter or Space armed on a hidden action.
        if (y >= view.height || y + control.height <= 0) panelBar.forceActiveFocus(Qt.TabFocusReason)
    }
    function revealFocusedControl() {
        const control = focusedContentControl()
        if (!control) return
        const view = panelScroll.contentItem
        const y = control.mapToItem(view, 0, 0).y
        if (y < 0 || control.height > view.height) view.contentY += y
        else if (y + control.height > view.height) view.contentY += y + control.height - view.height
    }
    onActiveFocusItemChanged: Qt.callLater(revealFocusedControl)

    ScrollView {
        id: panelScroll
        anchors.fill: parent
        Accessible.name: qsTr("扩展面板内容")
        clip: true
        contentWidth: availableWidth
        leftPadding: mirrored ? panelBar.implicitWidth : 0
        rightPadding: mirrored ? 0 : panelBar.implicitWidth
        ScrollBar.vertical: GX.ScrollBar {
            id: panelBar
            parent: panelScroll
            Accessible.name: panelScroll.Accessible.name
            x: panelScroll.mirrored ? 0 : panelScroll.width - width
            y: panelScroll.topPadding
            height: panelScroll.availableHeight
            visible: size < 1
        }
        ColumnLayout {
            id: panelContent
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
                onItemRemoved: (index, retired) => {
                    if (!root.active || !root.host.panelVisible) return
                    for (let item = root.activeFocusItem; item; item = item.parent) {
                        if (item !== retired) continue
                        // Disarm the retired gesture without focusing a replacement action.
                        root.standardButton(DialogButtonBox.Close).forceActiveFocus(Qt.TabFocusReason)
                        break
                    }
                }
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
