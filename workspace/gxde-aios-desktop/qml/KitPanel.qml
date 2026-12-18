import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import QtQuick.Window
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: root
    required property var host
    property string selectedSessionId: ""
    readonly property bool staleSession: host.panelVisible && !!host.panel.sessionId && host.panel.sessionId !== selectedSessionId
    function closeStaleSession() {
        if (staleSession) host.closePanel()
    }
    onStaleSessionChanged: {
        if (!staleSession) return
        // Disabling the loader can move focus before replaceDocument sees the held key.
        if (windowState.ready && active) standardButton(DialogButtonBox.Close).forceActiveFocus(Qt.TabFocusReason)
        Qt.callLater(closeStaleSession)
    }
    readonly property string documentToken: host.panel.rendered ? host.panel.viewToken || "" : ""
    onDocumentTokenChanged: if (windowState.ready) replaceDocument()
    onHostChanged: if (windowState.ready) replaceDocument()
    Component.onCompleted: {
        windowState.ready = true
        replaceDocument()
        if (staleSession) Qt.callLater(closeStaleSession)
    }
    visible: host.panelVisible
    readonly property int maxWidth: Screen.desktopAvailableWidth > 0 ? Screen.desktopAvailableWidth - 48 : 760
    readonly property int maxHeight: Screen.desktopAvailableHeight > 0 ? Screen.desktopAvailableHeight - 48 : 720
    frameWidth: Math.min(760, maxWidth, Math.max(520, transientParent ? transientParent.width - 48 : 760))
    frameHeight: Math.min(720, maxHeight, Math.max(460, transientParent ? transientParent.height - 48 : 720))
    title: qsTr("扩展")
    standardButtons: DialogButtonBox.Close
    onOpened: {
        windowState.returnFocusItem = transientParent ? transientParent.activeFocusItem : null
        if (transientParent) {
            const rawX = transientParent.x + Math.round((transientParent.width - width) / 2)
            const rawY = transientParent.y + Math.round((transientParent.height - height) / 2)
            const minX = Screen.virtualX
            const minY = Screen.virtualY
            const limitX = Screen.desktopAvailableWidth > 0 ? minX + Screen.desktopAvailableWidth - width : rawX
            const limitY = Screen.desktopAvailableHeight > 0 ? minY + Screen.desktopAvailableHeight - height : rawY
            x = Math.max(minX, Math.min(rawX, limitX))
            y = Math.max(minY, Math.min(rawY, limitY))
        }
        raise()
        requestActivate()
        const closeButton = standardButton(DialogButtonBox.Close)
        if (closeButton) closeButton.forceActiveFocus(Qt.OtherFocusReason)
    }
    onClosed: {
        windowState.bookmark = null
        if (host.panelVisible) host.closePanel()
        if (transientParent) transientParent.requestActivate()
        if (windowState.returnFocusItem) windowState.returnFocusItem.forceActiveFocus(Qt.OtherFocusReason)
        windowState.returnFocusItem = null
    }
    QtObject {
        id: windowState
        property Item returnFocusItem: null
        property bool ready: false
        property var bookmark: null
    }
    // Close is outside the viewport. These keys also work when it has focus.
    readonly property bool canPage: active && panelBar.size < 1
    Shortcut { sequence: "PgDown"; enabled: root.canPage; onActivated: root.pageTo(panelBar.position + panelBar.size) }
    Shortcut { sequence: "PgUp"; enabled: root.canPage; onActivated: root.pageTo(panelBar.position - panelBar.size) }
    Shortcut { sequence: "Home"; enabled: root.canPage; onActivated: root.pageTo(0) }
    Shortcut { sequence: "End"; enabled: root.canPage; onActivated: root.pageTo(1 - panelBar.size) }

    // JSON arguments come from KitDocument's normalized QVariantMaps. A title or
    // list index is not an action identity. Reject duplicates in either document.
    function uniqueAction(view, id, argsJson) {
        let found = null
        function visit(item) {
            const action = item.readingAction
            if (action && action.id === id && JSON.stringify(action.args || {}) === argsJson) {
                if (found) return false
                found = item
            }
            for (const child of item.children) if (!visit(child)) return false
            return true
        }
        return visit(view) ? found : null
    }
    function replaceDocument() {
        const panel = host.panel, token = documentToken, old = panelBody.item
        const viewport = panelScroll.contentItem
        const same = old && token && panel.readingScope && panel.readingScope === panelBody.scope
                     && old.host === host
        let mark = same ? windowState.bookmark : null
        const focused = activeFocusItem
        const close = standardButton(DialogButtonBox.Close)
        if (old && !mark) {
            if (same && viewport.contentHeight > viewport.height) {
                mark = {offset: viewport.contentY - viewport.originY, end: viewport.atYEnd}
            }
            if (active && host.panelVisible && old.containsFocus(focused)) {
                const action = focused.readingAction
                if (same && action && !focused.down && focused.enabled) {
                    const args = JSON.stringify(action.args || {})
                    const y = focused.mapToItem(viewport, 0, 0).y
                    if (y < viewport.height && y + focused.height > 0
                            && uniqueAction(old, action.id, args) === focused) {
                        mark = mark || {offset: 0, end: false}
                        mark.action = action.id
                        mark.args = args
                        mark.y = y
                    }
                }
                // Never transfer a pending press. Close is outside the replaced body.
                close.forceActiveFocus(Qt.TabFocusReason)
            }
            if (mark) mark.focusAfterRetirement = activeFocusItem
        }
        windowState.bookmark = mark
        panelBody.active = false
        panelBody.scope = token ? panel.readingScope || "" : ""
        if (!token) return
        panelBody.setSource(Qt.resolvedUrl("KitView.qml"), {
            host: host, packageName: panel.pkg || "", panelId: panel.id || "",
            document: panel.rendered, deferChildren: !mark
        })
        panelBody.active = true
        panelBody.item.actionTriggered.connect((id, args) => {
            if (!root.staleSession) host.invokePanel(token, id, args)
        })
        if (mark) Qt.callLater(restoreReading)
    }
    function restoreReading() {
        const mark = windowState.bookmark, body = panelBody.item
        windowState.bookmark = null
        if (!mark || !body || !visible || activeFocusItem !== mark.focusAfterRetirement) return
        panelContent.ensurePolished()
        const view = panelScroll.contentItem
        const bottom = view.originY + Math.max(0, view.contentHeight - view.height)
        let position = mark.end ? bottom : view.originY + mark.offset
        const target = mark.action ? uniqueAction(body, mark.action, mark.args) : null
        if (target && target.enabled && target.visible && active) {
            target.forceActiveFocus(Qt.TabFocusReason)
            position = view.contentY + target.mapToItem(view, 0, 0).y - mark.y
        }
        view.contentY = Math.max(view.originY, Math.min(bottom, position))
    }
    function focusedContentControl() {
        const control = activeFocusItem
        for (let item = control; item; item = item.parent) {
            if (item === panelContent) return control
        }
        return null
    }
    function pageTo(position) {
        windowState.bookmark = null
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
            Loader {
                id: panelBody
                property string scope: ""
                Layout.fillWidth: true
                active: false
                enabled: !root.host.panelBusy && !root.staleSession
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
                enabled: !root.staleSession && !root.host.panelBusy && root.host.panel.canReload !== false
                onClicked: root.host.refreshPanel()
            }
        }
    }
}
