import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics
import QtQml.Models
import Gxde.Native 1.0

GX.ApplicationWindow {
    id: portal
    required property var store
    required property var platform
    required property var extensions
    required property size preferredManualSize
    property QtObject windowLifetime
    property bool engineConnected: false
    property var selectedIds: []
    // A native drop supplies factory context, not a checkbox selection.
    property string dropRequest: ""
    property string droppedId: ""
    readonly property var factoryIds: selectedIds.length ? selectedIds : (droppedId ? [droppedId] : [])
    readonly property string factoryId: factoryIds.length ? factoryIds[factoryIds.length - 1] : ""
    readonly property bool dropContext: droppedId !== "" && !selectedIds.length
    property bool stagingOnly: false
    property bool nativeDrag: false
    property Item rowDragSource: null
    readonly property bool interactionHeld: nativeDrag || stagingDrop.over || (rowDragSource && rowDragSource.dragging)
            || windowGrid.nativeGuide || platform.gridActive || platform.gridBusy || store.stagingPending
            || previewRequestId !== "" || previewDialog.visible || itemMenu.visible || selectionMenu.visible
            || textDialog.visible || resultDialog.visible || removeDialog.visible || localOpenConfirm.visible
            || audioDetails.visible || speechDialog.visible
    readonly property bool idleEligible: visible && !automaticOpening && visibility === Window.Windowed
            && store.portalReady && store.hasStagedItems
    function pointerInside() {
        // A native drag grab need not deliver the final hover leave to Qt Quick.
        return placement.positionSupported ? placement.pointerInsideManualWindow() : panelHover.hovered
    }
    function updatePresentation() {
        if (!idleEligible) { idleDelay.stop(); stagingOnly = false; return }
        if (interactionHeld) { idleDelay.stop(); return }
        if (pointerInside()) { idleDelay.stop(); stagingOnly = false }
        else if (!stagingOnly) idleDelay.restart()
        Qt.callLater(fitPresentation)
    }
    function fitPresentation() {
        if (visible && !automaticOpening && !interactionHeld)
            placement.fitManualContent(naturalHeight, stagingOnly)
    }
    onIdleEligibleChanged: Qt.callLater(updatePresentation)
    onInteractionHeldChanged: Qt.callLater(updatePresentation)
    onStagingOnlyChanged: Qt.callLater(fitPresentation)
    readonly property string currentId: selectedIds.length ? selectedIds[selectedIds.length - 1] : ""
    property string noticeText: ""
    readonly property bool stagingWritable: store.portalReady && !store.portalBusy
    property int submissionSerial: 0
    readonly property string requestPrefix: Date.now().toString() + "-" + Math.random().toString(16).slice(2)
    property string previewRequestId: ""
    function dismissSpeech() {
        store.cancelSpeechPreparation()
        if (speechDialog && speechDialog.visible) speechDialog.close()
    }
    onCurrentIdChanged: dismissSpeech()
    onFactoryIdChanged: {
        if (audioDetails.visible) audioDetails.close()
    }
    readonly property int compactWidth: 420
    readonly property int naturalHeight: Math.max(stagingOnly ? 116 : dropContext ? 260 : 184,
            Math.ceil(body.implicitHeight + 2 * Metrics.spaceM + (feedback.visible ? feedback.implicitHeight + Metrics.spaceS : 0)))
    readonly property int compactHeight: Math.min(naturalHeight, Math.max(minimumHeight, Screen.desktopAvailableHeight - 64))
    onNaturalHeightChanged: Qt.callLater(fitPresentation)
    property rect automaticOpeningRect
    onCompactHeightChanged: {
        if (visible && automaticOpening) placement.fitAutomatic(portal, automaticOpeningRect, compactHeight)
    }
    property bool automaticOpening: false
    readonly property PortalPopupGate autoPopup: PortalPopupGate {
        onPopupDue: {
            if (!portal.visible && !portal.store.hasStagedItems && portal.platform.dragPopupStillActive())
                portal.present(true)
        }
    }
    property bool hideOnFullscreen: false
    // A retained item or panel pin is not, by itself, a request to show a hidden window.
    property bool hiddenForFullscreen: false
    readonly property bool desktopFullscreen: platform.fullscreen
    readonly property bool panelPinned: pinPanel.checked
    readonly property var currentItem: {
        const revision = store.items
        return store.item(factoryId)
    }
    readonly property var currentActions: {
        const revision = store.items
        return store.actionsFor(factoryId)
    }
    readonly property bool selectionAllowsModel: store.portalReady && store.items.every(item => factoryIds.indexOf(item.id) < 0
            || ((item.available || item.fetchable) && !item.inspectOnly && item.kind !== "folder"))
    signal askRequested(string text, var attachments)
    signal openExternalRequested(url url)
    signal todoRequested()
    signal manualSizeChosen(size logicalSize)

    objectName: "portalWindow"
    title: qsTr("传送门 · GXDE AIOS")
    font.pixelSize: Metrics.bodySize
    width: Math.max(minimumWidth, preferredManualSize.width > 0 ? preferredManualSize.width : compactWidth)
    height: Math.max(minimumHeight, preferredManualSize.height > 0 ? preferredManualSize.height : naturalHeight)
    minimumWidth: 368
    minimumHeight: 184
    visible: false
    // The manual Windows panel is rectangular; it does not need a transparent DirectComposition swapchain.
    color: Qt.platform.os === "windows" && !automaticOpening ? Qt.alpha(GX.GxdePalette.window, 1) : "transparent"
    readonly property int manualWindowFlags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    flags: manualWindowFlags

    PortalPlacement {
        id: placement
        onManualSizeAccepted: size => {
            if (size.width !== portal.preferredManualSize.width || size.height !== portal.preferredManualSize.height)
                portal.manualSizeChosen(size)
        }
    }

    onDesktopFullscreenChanged: {
        if (!hideOnFullscreen) return
        if (desktopFullscreen) {
            if (visible) hidePanel(true)
        } else if (hiddenForFullscreen) {
            hiddenForFullscreen = false
            if (visible) return
            if (!panelPinned && !store.hasStagedItems) {
                placement.endManual()
            } else if (placement.manualSuspendedForFullscreen()) {
                if (!placement.resumeManualAfterFullscreen()) return
                store.refreshAvailability()
                platform.refreshWindows()
            } else {
                present(true)
            }
        }
    }
    onHideOnFullscreenChanged: {
        if (hideOnFullscreen && desktopFullscreen && visible) hidePanel(true)
        else if (!hideOnFullscreen && !visible) {
            hiddenForFullscreen = false
            placement.endManual()
        }
    }
    function present(automatic) {
        if (hideOnFullscreen && desktopFullscreen) return false
        store.refreshAvailability()
        platform.refreshWindows()
        if (!automatic) {
            const restore = !visible || automaticOpening
            // Native overlays retain no-focus configuration until released, not merely hidden.
            platform.releasePortal()
            flags = manualWindowFlags
            if (restore) {
                width = Math.max(minimumWidth, preferredManualSize.width > 0 ? preferredManualSize.width : compactWidth)
                height = Math.max(minimumHeight, preferredManualSize.height > 0 ? preferredManualSize.height : naturalHeight)
                placement.beginManual(portal, preferredManualSize.width <= 0 && preferredManualSize.height <= 0)
            }
            automaticOpening = false
            show()
            raise()
            placement.activateManual(portal)
            return true
        }
        // A global drag must not reconfigure or refocus an already-open manual window.
        if (visible && !automaticOpening)
            return true
        placement.endManual()
        automaticOpeningRect = Qt.rect(0, 0, 0, 0)
        automaticOpening = true
        width = compactWidth
        height = compactHeight
        if (!platform.showPortal(portal)) {
            showMessage(platform.status || qsTr("此环境不支持全局拖拽浮层，请从主窗口手动打开传送门。"))
            return false
        }
        // Never re-anchor to a cursor that has moved into the window grid during this drag.
        automaticOpeningRect = Qt.rect(x, y, width, height)
        placement.fitAutomatic(portal, automaticOpeningRect, compactHeight)
        return true
    }

    function openManual() {
        autoPopup.cancelPending()
        const opened = present(false)
        if (opened) store.openManualStaging()
        return opened
    }
    function endPresentation(forFullscreen = false) {
        hiddenForFullscreen = forFullscreen
        autoPopup.cancelPending()
        if (!forFullscreen || !placement.suspendManualForFullscreen()) placement.endManual()
        windowGrid.cancelNavigation()
    }
    function hidePanel(forFullscreen = false, userCancelledGrid = false) {
        endPresentation(forFullscreen)
        platform.hidePortal(userCancelledGrid)
        hide()
    }
    function dismissByUser() {
        pinPanel.checked = false
        hidePanel()
    }
    function showMessage(message) {
        noticeText = message
        noticeTimer.restart()
    }
    function selectOnly(id) {
        droppedId = ""
        selectedIds = [id]
    }
    function toggleSelection(id) {
        droppedId = ""
        const next = selectedIds.slice()
        const index = next.indexOf(id)
        if (index < 0)
            next.push(id)
        else
            next.splice(index, 1)
        selectedIds = next
    }
    function stage(items) {
        if (automaticOpening || !stagingDrop.fromDrop) return store.addAttachments(items)
        dropRequest = requestPrefix + ":drop:" + (++submissionSerial)
        const submitted = store.addAttachments(items, dropRequest)
        if (!submitted) dropRequest = ""
        return submitted
    }
    function detachSave(dialog) {
        // Receipt state belongs to this dialog generation, not to retained content.
        dialog.requestToken = ""
        dialog.submittedText = ""
        dialog.saveUnconfirmed = false
        dialog.saveError = ""
    }
    function itemPosition(id) {
        return store.items.findIndex(item => item.id === id)
    }
    function preview(id) {
        previewRequestId = id
        const entry = store.previewItem(id)
        if (entry.id) {
            previewRequestId = ""
            previewDialog.openFor(entry)
        }
    }

    onVisibleChanged: {
        if (!visible) {
            previewRequestId = ""
            dismissSpeech()
            if (audioDetails.visible) audioDetails.close()
            windowGrid.cancelNavigation()
        }
    }

    onClosing: close => {
        if (automaticOpening || windowLifetime?.keepCompactOnClose()) {
            close.accepted = false
            dismissByUser()
        } else {
            pinPanel.checked = false
            endPresentation() // Qt must see the manual window still visible when it accepts Close.
        }
    }

    Connections {
        target: portal.platform
        function onDragEntered() {
            portal.nativeDrag = true
            portal.autoPopup.beginDrag(!portal.visible && !portal.store.hasStagedItems)
        }
        function onDragEnded() {
            portal.nativeDrag = false
            if (!portal.autoPopup.endDrag()) return
            // A transient drag overlay must not cover the source or the next chat drop.
            // Refreshing the list does not retain the overlay; submitting an original does.
            if (portal.automaticOpening && portal.visible && !portal.panelPinned
                && !portal.store.hasStagedItems && !portal.store.stagingPending)
                portal.hidePanel()
        }
    }
    Connections {
        target: portal.store
        function onDataDirectoryChanged() {
            portal.droppedId = ""
            portal.dropRequest = ""
            portal.dismissSpeech()
            if (removeDialog.visible) removeDialog.reject()
            itemMenu.invalidateTarget()
            stagingList.moveFocusId = ""
        }
        function onItemsChanged() {
            const ids = portal.store.items.map(item => item.id)
            portal.selectedIds = portal.selectedIds.filter(id => ids.indexOf(id) >= 0)
            if (portal.droppedId && !ids.includes(portal.droppedId)) portal.droppedId = ""
            if (audioDetails.visible && audioDetails.report !== null) audioDetails.close()
            if (itemMenu.visible && (!portal.store.portalReady || !ids.includes(itemMenu.itemId)))
                itemMenu.invalidateTarget()
            if (!portal.store.portalReady || ids.indexOf(localOpenConfirm.itemId) < 0)
                localOpenConfirm.reject()
        }
        function onAttachmentsStaged(ids, requestToken) {
            if (requestToken === textDialog.requestToken && requestToken !== "") {
                textDialog.requestToken = ""
                textDialog.saveError = ""
                textDialog.saveUnconfirmed = false
                portal.selectedIds = Array.from(ids)
                if (inputText.text === textDialog.submittedText) {
                    inputText.clear()
                    textDialog.close()
                }
            } else if (requestToken === resultDialog.requestToken && requestToken !== "") {
                resultDialog.requestToken = ""
                resultDialog.saveError = ""
                resultDialog.saveUnconfirmed = false
                portal.selectedIds = Array.from(ids)
                if (resultText.text === resultDialog.submittedText) resultDialog.close()
            } else if (portal.dropRequest && requestToken === portal.dropRequest) {
                portal.dropRequest = ""
                portal.droppedId = ids.length === 1 ? ids[0] : ""
            } else if (requestToken === "" && portal.selectedIds.length <= 1) {
                portal.selectedIds = Array.from(ids)
            }
        }
        function onAttachmentsStageFailed(requestToken, message, unconfirmed) {
            if (portal.dropRequest === requestToken) portal.dropRequest = ""
            if (requestToken !== "" && requestToken === textDialog.requestToken) {
                textDialog.requestToken = ""
                textDialog.saveUnconfirmed = unconfirmed
                textDialog.saveError = message
            }
            if (requestToken !== "" && requestToken === resultDialog.requestToken) {
                resultDialog.requestToken = ""
                resultDialog.saveUnconfirmed = unconfirmed
                resultDialog.saveError = message
            }
        }
        function onPreviewReady(entry) {
            if (portal.previewRequestId !== entry.id) return
            portal.previewRequestId = ""
            previewDialog.openFor(entry)
        }
        function onPortalStateChanged() {
            if (!portal.store.portalReady) portal.dismissSpeech()
            if (!portal.store.portalBusy) {
                if (removeDialog.restorePending) Qt.callLater(removeDialog.restoreFocus)
                if (stagingList.moveFocusId) Qt.callLater(stagingList.finishMove)
            }
        }
        function onRemovalReconciled(ids, message) {
            const reviewed = new Set(ids)
            portal.selectedIds = portal.selectedIds.filter(id => !reviewed.has(id))
            portal.showMessage(message)
        }
        function onNotice(message) { portal.showMessage(message) }
        function onOperationFailed(message) { portal.showMessage(message) }
        function onAskRequested(text, attachments) { portal.askRequested(text, attachments) }
        function onOpenExternalRequested(url) { portal.openExternalRequested(url) }
        function onLocalOpenRequested(id, name, path) {
            localOpenConfirm.itemId = id
            localOpenConfirm.fileName = name
            localOpenConfirm.targetPath = path
            localOpenConfirm.open()
        }
        function onTodoRequested() { portal.todoRequested() }
        function onSpeechRequested(id, text, truncated) {
            if (portal.visible && portal.store.portalReady && id === portal.factoryId)
                speechDialog.openFor(id, text, truncated)
        }
        function onTextResult(title, text) {
            if (!resultDialog.visible) resultDialog.returnFocusItem = portal.activeFocusItem
            portal.detachSave(resultDialog)
            resultDialog.title = title
            resultText.text = text
            resultDialog.open()
        }
    }
    Timer { id: noticeTimer; interval: 7000; onTriggered: portal.noticeText = "" }
    HoverHandler {
        id: panelHover
        parent: portal.contentItem
        blocking: false
        onHoveredChanged: portal.updatePresentation()
    }
    Timer {
        id: idleDelay
        interval: 220
        onTriggered: if (portal.idleEligible && !portal.pointerInside() && !portal.interactionHeld)
                         portal.stagingOnly = true
    }

    background: Rectangle {
        color: GX.GxdePalette.window
        radius: portal.automaticOpening ? Metrics.radiusXL : 0
        border.width: portal.automaticOpening ? 1 : 0
        border.color: GX.GxdePalette.frameBorder
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Metrics.spaceM
        spacing: Metrics.spaceS
        focus: true
        // Handle keys delivered to this window's contents, never to its transient parent.
        Keys.priority: Keys.AfterItem
        Keys.onPressed: event => {
            if (audioDetails.visible || removeDialog.visible || localOpenConfirm.visible || textDialog.visible || resultDialog.visible
                    || previewDialog.visible || itemMenu.visible || selectionMenu.visible) return
            for (let node = portal.activeFocusItem; node; node = node.parent) {
                if (node instanceof TextInput || node instanceof TextEdit) return
            }
            if (event.key === Qt.Key_Escape) {
                if (windowGrid.nativeGuide || portal.platform.gridActive) windowGrid.cancelChoice()
                else portal.dismissByUser()
            } else if (event.matches(StandardKey.New) && portal.stagingWritable) {
                textDialog.open()
            } else if (event.matches(StandardKey.Paste) && portal.stagingWritable) {
                stagingDrop.paste()
            } else if (event.matches(StandardKey.SelectAll)) {
                portal.selectedIds = portal.store.items.map(item => item.id)
            } else if (event.key === Qt.Key_Delete && event.modifiers === Qt.NoModifier && portal.stagingWritable && portal.selectedIds.length) {
                removeDialog.openFor(portal.selectedIds, stagingList.focusedId(), Qt.TabFocusReason)
            } else return
            event.accepted = true
        }
        ScrollView {
            id: scroll
            clip: true
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            contentHeight: body.implicitHeight
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                id: body
                width: scroll.availableWidth
                height: Math.max(implicitHeight, scroll.availableHeight)
                spacing: Metrics.spaceS
                GridLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    columns: portal.stagingOnly ? 1 : 2
                    columnSpacing: Metrics.spaceM
                    rowSpacing: Metrics.spaceS
                    WindowJumpGrid {
                        id: windowGrid
                        visible: !portal.stagingOnly
                        Layout.columnSpan: expanded ? 2 : 1
                        Layout.preferredWidth: expanded ? body.width : Math.min(132, body.width / 3)
                        Layout.fillWidth: expanded
                        Layout.fillHeight: !expanded
                        platform: portal.platform
                        portalWindow: portal
                        onActivated: portal.hidePanel()
                        onNativeCancelRequested: portal.hidePanel(false, true)
                        onActivationFailed: portal.showMessage(portal.platform.gridStatus || portal.platform.status || qsTr("目标窗口未能激活，请重试或取消窗口选择。"))
                    }
                    GX.Frame {
                        id: stagingFrame
                        Layout.columnSpan: !portal.stagingOnly && windowGrid.expanded ? 2 : 1
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.fillHeight: true
                        readonly property real rowExtent: (stagingList.currentItem?.implicitHeight ?? (Metrics.rowHeight + 2 * Metrics.spaceM)) + stagingList.spacing
                        Layout.preferredHeight: stagingHeader.implicitHeight + Metrics.spaceXS + 2 * padding
                                + (stagingList.count ? Math.min(stagingList.contentHeight, 6 * rowExtent) : emptyHint.implicitHeight)
                        padding: Metrics.spaceXS
                        background: Rectangle {
                            radius: Metrics.radiusL
                            color: stagingDrop.over ? Qt.alpha(GX.GxdePalette.highlight, GX.GxdePalette.dark ? 0.28 : 0.22) : GX.GxdePalette.window
                            border.width: stagingDrop.over ? 1 : 0
                            border.color: GX.GxdePalette.highlight
                        }
                        contentItem: Item {
                            RowLayout {
                                id: stagingHeader
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                spacing: Metrics.spaceXS / 2
                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    Layout.fillHeight: true
                                    spacing: Metrics.spaceXS
                                    GX.Label { text: qsTr("暂存区"); font.weight: Font.DemiBold }
                                    Item { Layout.fillWidth: true }
                                    GX.Label {
                                        objectName: "deskRetentionCount"
                                        text: portal.store.hasPortalSnapshot
                                            ? qsTr("%1 / %2").arg(portal.store.items.length).arg(portal.store.maximumItems)
                                            : qsTr("未读取")
                                        color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.smallSize
                                    }
                                    DragHandler {
                                        enabled: !portal.automaticOpening
                                        target: null
                                        onActiveChanged: if (active) portal.startSystemMove()
                                    }
                                    TapHandler {
                                        enabled: !portal.automaticOpening
                                        onDoubleTapped: portal.visibility === Window.Maximized ? portal.showNormal() : portal.showMaximized()
                                    }
                                }
                                ActionIconButton {
                                    id: organizeButton
                                    objectName: "deskRetentionOrganize"
                                    visible: !portal.stagingOnly
                                    glyph: "menu"; text: qsTr("暂存区批量操作")
                                    Accessible.description: qsTr("全选、反选、取消选择或清理失效引用。")
                                    onClicked: selectionMenu.popup(organizeButton, 0, organizeButton.height)
                                    GX.Menu {
                                        id: selectionMenu
                                        popupType: Popup.Item
                                        GX.MenuItem { text: qsTr("粘贴原始图片、文件或文本"); enabled: portal.stagingWritable; onTriggered: stagingDrop.paste() }
                                        GX.MenuItem { text: qsTr("打开独立待办窗口"); onTriggered: portal.todoRequested() }
                                        GX.MenuSeparator {}
                                        GX.MenuItem { text: qsTr("全选"); onTriggered: portal.selectedIds = portal.store.items.map(item => item.id) }
                                        GX.MenuItem { text: qsTr("反选"); onTriggered: portal.selectedIds = portal.store.items.filter(item => !portal.selectedIds.includes(item.id)).map(item => item.id) }
                                        GX.MenuItem { text: qsTr("取消选择"); onTriggered: portal.selectedIds = [] }
                                        GX.MenuSeparator {}
                                        GX.MenuItem { objectName: "deskCleanMissing"; text: qsTr("清理未固定的失效引用"); enabled: portal.stagingWritable; onTriggered: portal.store.removeMissing() }
                                    }
                                }
                                ActionIconButton {
                                    id: addTextButton; objectName: "deskAddText"
                                    visible: !portal.stagingOnly
                                    enabled: portal.stagingWritable
                                    glyph: "add"; text: qsTr("添加文本")
                                    Accessible.description: qsTr("打开输入框，填写要暂存的文本或链接。")
                                    onClicked: textDialog.open()
                                }
                                ActionIconButton {
                                    id: pinPanel; objectName: "portalPanelPinned"; glyph: "pin"; checkable: true
                                    visible: !portal.stagingOnly
                                    text: qsTr("固定传送门面板")
                                    Accessible.description: qsTr("退出全屏时恢复面板；不固定暂存项。")
                                }
                                ActionIconButton { visible: !portal.stagingOnly; glyph: "close"; text: qsTr("隐藏传送门"); onClicked: portal.dismissByUser() }
                            }
                            AttachmentDrop {
                                id: stagingDrop
                                property bool over: false
                                property bool fromDrop: false
                                objectName: "deskStagingDrop"
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: stagingHeader.bottom
                                anchors.topMargin: Metrics.spaceXS
                                anchors.bottom: parent.bottom
                                z: 1
                                inferMimeFromName: false
                                ignoredFormat: "application/x-gxde-desk-item"
                                Accessible.role: Accessible.Pane
                                Accessible.name: qsTr("暂存区放置区")
                                Accessible.description: qsTr("内容只交给已认证的本机暂存服务，不发给模型。收到确认才显示为已保存。")
                                dragFilter: (x, y, phase) => {
                                    fromDrop = portal.stagingWritable && phase === "drop"
                                    over = portal.stagingWritable && !fromDrop
                                    return portal.stagingWritable
                                }
                                onDragExited: { over = false; fromDrop = false }
                                dropHandler: items => portal.stage(items) || portal.store.error || false
                                onRejected: reason => portal.showMessage(reason)
                            }
                            ListView {
                                id: stagingList
                                objectName: "deskStagingList"
                                anchors.fill: stagingDrop
                                clip: true
                                spacing: Metrics.spaceXS / 2
                                model: portal.store.items
                                keyNavigationEnabled: false // The row checkbox moves focus; navigation does not select.
                                property string pendingFocusId: ""
                                property int pendingReason: Qt.TabFocusReason
                                function focusedId() {
                                    for (let node = portal.activeFocusItem; node; node = node.parent) {
                                        if (node instanceof DeskItemTile) return node.entry.id
                                    }
                                    return portal.currentId
                                }
                                function finishFocus() {
                                    if (!pendingFocusId || !currentItem || currentItem.entry.id !== pendingFocusId) return
                                    pendingFocusId = ""
                                    currentItem.focusCheck(pendingReason)
                                }
                                onCurrentItemChanged: if (pendingFocusId) Qt.callLater(finishFocus)
                                function focusRow(id, reason) {
                                    pendingFocusId = ""
                                    if (!portal.visible || portal.automaticOpening || removeDialog.visible) return
                                    const pos = portal.itemPosition(id)
                                    if (pos < 0) {
                                        if (!portal.store.items.length) addTextButton.forceActiveFocus(reason)
                                        return
                                    }
                                    pendingFocusId = id
                                    pendingReason = reason
                                    currentIndex = pos
                                    positionViewAtIndex(pos, ListView.Contain)
                                    forceLayout()
                                    finishFocus()
                                }
                                property string moveFocusId: ""
                                property int moveReason: Qt.TabFocusReason
                                function moveRow(id, pos, reason) {
                                    if (!portal.stagingWritable) return
                                    moveFocusId = id
                                    moveReason = reason
                                    if (!portal.store.moveItem(id, pos)) moveFocusId = ""
                                }
                                function finishMove() {
                                    if (!moveFocusId || portal.store.portalBusy) return
                                    const id = moveFocusId
                                    moveFocusId = ""
                                    focusRow(id, moveReason)
                                }
                                function step(id, delta, moving) {
                                    const items = model
                                    const from = items.findIndex(row => row.id === id)
                                    const to = from + delta
                                    if (from < 0 || to < 0 || to >= items.length) return
                                    const reason = delta < 0 ? Qt.BacktabFocusReason : Qt.TabFocusReason
                                    if (!moving) {
                                        focusRow(items[to].id, reason)
                                    } else if (portal.selectedIds.includes(id)) {
                                        moveRow(id, to, reason)
                                    }
                                }
                                function restoreAfterRemoval(order, origin, directory, reason) {
                                    if (directory !== portal.store.dataDirectory || !portal.visible || portal.automaticOpening) return
                                    const items = portal.store.items
                                    const live = new Set(items.map(row => row.id))
                                    const at = Math.max(0, order.indexOf(origin))
                                    for (let i = at; i < order.length; ++i) {
                                        if (live.has(order[i])) { focusRow(order[i], reason); return }
                                    }
                                    for (let i = at - 1; i >= 0; --i) {
                                        if (live.has(order[i])) { focusRow(order[i], reason); return }
                                    }
                                    focusRow(items.length ? items[0].id : "", reason)
                                }
                                ScrollBar.vertical: GX.ScrollBar { id: bar; policy: ScrollBar.AsNeeded }
                                delegate: DeskItemTile {
                                    required property var modelData
                                    required property int index
                                    width: stagingList.width - (bar.size < 1 ? bar.width : 0)
                                    store: portal.store; entry: modelData; itemIndex: index
                                    selected: portal.selectedIds.indexOf(modelData.id) >= 0
                                    listOnly: portal.stagingOnly
                                    compactRow: listOnly || (!selected && portal.droppedId === entry.id)
                                    onNativeDragStarted: source => portal.rowDragSource = source
                                    onActivated: portal.selectOnly(modelData.id)
                                    onSelectionToggled: portal.toggleSelection(modelData.id)
                                    onRowStep: (delta, moving) => stagingList.step(modelData.id, delta, moving)
                                    onContextRequested: anchor => itemMenu.openFor(modelData.id, anchor)
                                    onPreviewRequested: portal.preview(modelData.id)
                                }
                            }
                            GX.Label {
                                id: emptyHint
                                anchors.centerIn: stagingDrop
                                width: stagingDrop.width - 2 * Metrics.spaceXS
                                visible: !stagingList.count
                                text: !portal.store.hasPortalSnapshot
                                    ? (portal.store.portalBusy ? qsTr("正在读取暂存列表…") : qsTr("尚未取得暂存列表"))
                                    : !portal.store.portalReady ? qsTr("上次确认的暂存区为空")
                                    : stagingDrop.over ? qsTr("松开以暂存") : qsTr("拖入或粘贴文件、图片、文本")
                                color: GX.GxdePalette.dialogMessage; font.pixelSize: Metrics.smallSize
                                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                            }
                        }
                    }
                }
                RowLayout {
                    visible: portal.selectedIds.length > 0
                    Layout.fillWidth: true
                    spacing: Metrics.spaceS
                    GX.Label {
                        Layout.fillWidth: true
                        text: qsTr("已选 %1 项").arg(portal.selectedIds.length)
                        font.pixelSize: Metrics.smallSize; color: GX.GxdePalette.dialogMessage
                    }
                    GX.Button { text: qsTr("送入聊天"); implicitHeight: Metrics.controlHeight; flat: true; enabled: portal.selectionAllowsModel; onClicked: portal.store.askItems(portal.selectedIds) }
                    GX.Button {
                        implicitHeight: Metrics.controlHeight
                        text: qsTr("移除"); flat: true; enabled: portal.stagingWritable
                        Accessible.description: qsTr("仅移除暂存记录，不删除磁盘上的原始文件。")
                        onClicked: removeDialog.openFor(portal.selectedIds, portal.currentId, visualFocus ? Qt.TabFocusReason : Qt.MouseFocusReason)
                    }
                }
                GX.Frame {
                    visible: !portal.stagingOnly
                    Layout.fillWidth: true
                    padding: Metrics.spaceS
                    background: Rectangle {
                        radius: Metrics.radiusL
                        color: GX.GxdePalette.window
                        border.color: GX.GxdePalette.frameBorder
                    }
                    contentItem: ColumnLayout {
                        spacing: Metrics.spaceXS
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Metrics.spaceS
                            GX.Label { text: qsTr("内容工厂"); font.weight: Font.DemiBold }
                            GX.Label {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: portal.dropContext && portal.noticeText ? portal.noticeText
                                    : portal.factoryId ? (portal.currentItem.inspectOnly ? qsTr("仅查看信息或另存为 · ") : "") + (portal.currentItem.name || qsTr("已选内容")) : qsTr("拖到动作上松手")
                                textFormat: Text.PlainText; elide: Text.ElideMiddle
                                font.pixelSize: Metrics.captionSize; color: GX.GxdePalette.dialogMessage
                            }
                            ActionIconButton {
                                id: moreFactoryActions
                                objectName: "deskMoreFactoryActions"
                                text: checked ? qsTr("收起操作") : qsTr("更多操作")
                                glyph: checked ? "up" : "chevronDown"
                                checkable: true
                            }
                            DeskActionTile {
                                objectName: "deskAskTile"
                                store: portal.store; actionId: "ask"; highlighted: true
                                title: qsTr("问问小埃同学")
                                Accessible.description: qsTr("选中暂存内容后点击，或将文件、图片或文本拖到此处，准备聊天草稿。")
                                enabled: portal.selectionAllowsModel; selectedIds: portal.factoryIds
                                onRejected: reason => portal.showMessage(reason)
                            }
                        }
                        PortalAutoPopupSwitch {
                            visible: moreFactoryActions.checked
                            objectName: "portalAutoPopupSwitch"; gate: portal.autoPopup; text: qsTr("拖动时弹出")
                            onSaveFailed: portal.showMessage(qsTr("自动弹出偏好未能保存。"))
                        }
                        Repeater {
                            model: portal.store.activeDownloads
                            delegate: RowLayout {
                                id: downloadRow
                                required property var modelData
                                Layout.fillWidth: true
                                GX.Label {
                                    Layout.fillWidth: true
                                    text: qsTr("正在下载：%1").arg(downloadRow.modelData.path)
                                    textFormat: Text.PlainText; elide: Text.ElideMiddle
                                }
                                GX.Button {
                                    implicitHeight: Metrics.controlHeight
                                    text: qsTr("取消下载")
                                    Accessible.name: qsTr("取消下载：%1").arg(downloadRow.modelData.path)
                                    onClicked: portal.store.cancelDownload(downloadRow.modelData.id)
                                }
                            }
                        }
                        GX.Button {
                            objectName: "deskReadAudioProperties"
                            implicitHeight: Metrics.controlHeight
                            text: qsTr("读取音频属性")
                            visible: portal.currentItem.audioPropertiesCandidate === true
                            enabled: portal.store.portalReady && !portal.store.readingAudioProperties
                            onClicked: audioDetails.inspect(portal.currentItem)
                        }
                        GridLayout {
                            Layout.fillWidth: true
                            visible: suggestedActions.count > 0 || itemActions.count > 0
                            columns: width >= 600 ? 3 : 2
                            columnSpacing: Metrics.spaceS; rowSpacing: Metrics.spaceXS
                            Repeater {
                                id: suggestedActions
                                model: moreFactoryActions.checked ? [ { id: "summarize", title: qsTr("请模型总结") }, { id: "translate", title: qsTr("请模型翻译") } ] : []
                                delegate: DeskActionTile {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    store: portal.store; actionId: modelData.id; title: modelData.title
                                    detail: qsTr("需要模型 · 放入聊天草稿")
                                    enabled: portal.selectionAllowsModel; selectedIds: portal.factoryIds
                                    onRejected: reason => portal.showMessage(reason)
                                }
                            }
                            Repeater {
                                id: itemActions
                                model: portal.currentActions.filter(action => portal.dropContext && !moreFactoryActions.checked
                                    ? ["copy", "save_as", "ocr", "describe"].includes(action.id)
                                    : !["ask", "summarize", "translate"].includes(action.id) && (!action.model || moreFactoryActions.checked))
                                delegate: DeskActionTile {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    store: portal.store; actionId: modelData.id; title: modelData.label
                                    detail: modelData.model ? qsTr("需要模型 · 放入聊天草稿") : qsTr("本机操作")
                                    enabled: modelData.enabled && (!modelData.model || portal.selectionAllowsModel)
                                    selectedIds: portal.factoryId ? [portal.factoryId] : []
                                    onRejected: reason => portal.showMessage(reason)
                                }
                            }
                        }
                        ExtensionSlot { Layout.fillWidth: true; host: portal.extensions; slotName: "floating-panel" }
                    }
                }
            }
        }
        ColumnLayout {
            id: feedback
            visible: gridOutcome.text.length > 0 || noticeLabel.text.length > 0 || serviceState.message.length > 0
            Layout.fillWidth: true
            Layout.minimumHeight: implicitHeight
            spacing: Metrics.spaceXS
            GX.Label {
                id: gridOutcome
                objectName: "deskNativeGridOutcome"
                Layout.fillWidth: true
                text: portal.platform.nativeGridFeedback || ""
                visible: text.length > 0
                color: GX.GxdePalette.text
                font.pixelSize: Metrics.smallSize
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                Accessible.role: Accessible.AlertMessage
                Accessible.name: text
            }
            GX.Label {
                id: noticeLabel
                objectName: "deskRetentionStatus"
                Layout.fillWidth: true
                visible: text.length > 0
                text: portal.store.error || (portal.stagingOnly || portal.dropContext ? "" : portal.noticeText)
                wrapMode: Text.Wrap; textFormat: Text.PlainText
                color: GX.GxdePalette.text; font.pixelSize: Metrics.smallSize
                Accessible.role: Accessible.AlertMessage
            }
            RowLayout {
                id: serviceState
                readonly property string message: !portal.store.portalReady
                        ? (portal.engineConnected ? "" : qsTr("主机事件流未连接") + " · ")
                          + (portal.store.hasPortalSnapshot ? qsTr("显示上次确认的列表（只读）") : qsTr("暂存区只读"))
                        : portal.store.portalBusy ? qsTr("暂存服务处理中") : ""
                visible: message.length > 0
                Layout.fillWidth: true
                spacing: Metrics.spaceXS
                ActionIconButton {
                    objectName: "deskReloadStaging"; glyph: "refresh"; text: qsTr("重新读取暂存区")
                    visible: !portal.store.portalReady; enabled: !portal.store.portalBusy
                    onClicked: { noticeTimer.stop(); portal.noticeText = ""; portal.store.openManualStaging() }
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: serviceState.message
                    font.pixelSize: Metrics.captionSize; color: GX.GxdePalette.dialogMessage
                    Accessible.description: (portal.platform.status ? portal.platform.status + " " : "") + qsTr("拖出后请到接收应用查看；未确认接收的内容仍在暂存区。")
                }
            }
        }
    }

    // Only the outer margin receives resize presses; controls and drop targets keep their input.
    MouseArea {
        id: resizeBorder
        anchors.fill: parent
        enabled: !portal.automaticOpening && portal.visibility === Window.Windowed
        hoverEnabled: true
        function edgesAt(x, y) {
            if (x < 0 || y < 0 || x >= width || y >= height) return 0
            const grip = Metrics.spaceXS
            return (x < grip ? Qt.LeftEdge : x >= width - grip ? Qt.RightEdge : 0)
                 | (y < grip ? Qt.TopEdge : y >= height - grip ? Qt.BottomEdge : 0)
        }
        containmentMask: QtObject {
            function contains(point: point): bool { return resizeBorder.edgesAt(point.x, point.y) !== 0 }
        }
        cursorShape: {
            const edges = edgesAt(mouseX, mouseY)
            if (edges === (Qt.TopEdge | Qt.LeftEdge) || edges === (Qt.BottomEdge | Qt.RightEdge)) return Qt.SizeFDiagCursor
            if (edges === (Qt.TopEdge | Qt.RightEdge) || edges === (Qt.BottomEdge | Qt.LeftEdge)) return Qt.SizeBDiagCursor
            return edges & (Qt.LeftEdge | Qt.RightEdge) ? Qt.SizeHorCursor : Qt.SizeVerCursor
        }
        onPressed: mouse => { mouse.accepted = portal.startSystemResize(edgesAt(mouse.x, mouse.y)) }
    }

    GX.Menu {
        id: itemMenu
        objectName: "deskItemMenu"
        height: Math.min(implicitHeight, portal.height - Metrics.spaceXL)
        popupType: Popup.Item
        property string itemId: ""
        readonly property var entry: {
            const revision = portal.store.items
            return portal.store.item(itemId)
        }
        readonly property var actions: {
            const revision = portal.store.items
            return portal.store.actionsFor(itemId)
        }
        function invalidateTarget() {
            itemId = ""
            close()
        }
        onClosed: {
            if (!itemId && portal.visible && portal.active)
                addTextButton.forceActiveFocus(Qt.OtherFocusReason)
        }
        function moveBy(delta, reason) {
            const id = itemId
            stagingList.moveRow(id, portal.itemPosition(id) + delta, reason)
        }
        function openFor(id, anchor) {
            if (portal.itemPosition(id) < 0) return
            itemId = id
            if (portal.selectedIds.indexOf(id) < 0)
                portal.selectOnly(id)
            if (anchor) {
                const at = anchor.mapToItem(portal.contentItem, 0, anchor.height)
                popup(portal.contentItem, at.x, at.y)
            } else {
                popup()
            }
        }
        Instantiator {
            model: itemMenu.actions
            delegate: GX.MenuItem {
                required property var modelData
                text: modelData.label
                enabled: modelData.enabled
                onTriggered: portal.store.runAction(itemMenu.itemId, modelData.id, portal)
            }
            onObjectAdded: (index, object) => itemMenu.insertItem(index, object)
            onObjectRemoved: (index, object) => itemMenu.removeItem(object)
        }
        GX.MenuSeparator {}
        GX.MenuItem {
            objectName: "deskMenuPin"
            text: itemMenu.entry.pinned ? qsTr("取消固定") : qsTr("固定，拖出后保留")
            enabled: portal.stagingWritable && !!itemMenu.entry.id
            onTriggered: portal.store.setPinned(itemMenu.itemId, !itemMenu.entry.pinned)
        }
        GX.MenuItem {
            text: qsTr("上移")
            enabled: portal.stagingWritable && portal.itemPosition(itemMenu.itemId) > 0
            onTriggered: itemMenu.moveBy(-1, visualFocus ? Qt.TabFocusReason : Qt.MouseFocusReason)
        }
        GX.MenuItem {
            text: qsTr("下移")
            enabled: portal.stagingWritable && portal.itemPosition(itemMenu.itemId) >= 0 && portal.itemPosition(itemMenu.itemId) < portal.store.items.length - 1
            onTriggered: itemMenu.moveBy(1, visualFocus ? Qt.TabFocusReason : Qt.MouseFocusReason)
        }
        GX.MenuItem {
            objectName: "deskMenuRemove"
            text: qsTr("移除暂存记录")
            enabled: portal.stagingWritable && !!itemMenu.entry.id
            onTriggered: removeDialog.openFor([itemMenu.itemId], itemMenu.itemId,
                                               visualFocus ? Qt.TabFocusReason : Qt.MouseFocusReason)
        }
    }

    GX.Dialog {
        id: removeDialog
        objectName: "deskRemoveDialog"
        property var itemIds: []
        property double revisionAtOpen: -1
        property string sourceDirectory: ""
        property var orderAtOpen: []
        property string focusOrigin: ""
        property int returnReason: Qt.TabFocusReason
        property bool restorePending: false
        function restoreFocus() {
            if (!restorePending || visible || portal.store.portalBusy) return
            restorePending = false
            stagingList.restoreAfterRemoval(orderAtOpen, focusOrigin, sourceDirectory, returnReason)
        }
        function openFor(selection, origin, reason) {
            if (visible || !portal.stagingWritable || !selection.length) return
            restorePending = false
            itemIds = selection.slice()
            revisionAtOpen = portal.store.portalRevision
            orderAtOpen = portal.store.items.map(row => row.id)
            focusOrigin = origin || itemIds[itemIds.length - 1]
            returnReason = reason
            sourceDirectory = portal.store.dataDirectory
            open()
        }
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(400, portal.width - 48)
        modal: true
        focus: true
        movable: false
        margins: Metrics.spaceXL
        closePolicy: Popup.CloseOnEscape
        title: qsTr("移除 %1 项暂存记录？").arg(itemIds.length)
        contentItem: ColumnLayout {
            GX.Label {
                Layout.fillWidth: true
                text: qsTr("只移除暂存记录，不删除磁盘文件。")
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                GX.Button {
                    id: cancelRemove
                    implicitHeight: Metrics.controlHeight
                    text: qsTr("取消")
                    focus: true
                    onClicked: removeDialog.reject()
                }
                GX.Button {
                    objectName: "deskConfirmRemove"
                    implicitHeight: Metrics.controlHeight
                    text: qsTr("确认移除")
                    onClicked: removeDialog.accept()
                }
            }
        }
        onOpened: cancelRemove.forceActiveFocus(returnReason)
        // After dismissal Qt first restores the opener, which may no longer exist.
        onClosed: { restorePending = true; Qt.callLater(restoreFocus) }
        onAccepted: {
            if (sourceDirectory !== portal.store.dataDirectory) {
                portal.showMessage(qsTr("已取消移除。"))
                return
            }
            // A new confirmation supersedes the previous notice; keep any result the store reports.
            noticeTimer.stop()
            portal.noticeText = ""
            if (revisionAtOpen !== portal.store.portalRevision) {
                portal.showMessage(qsTr("暂存列表已改变，本次未移除。请核对选择后重新确认。"))
                return
            }
            portal.store.removeItems(itemIds)
        }
        onRejected: portal.showMessage(qsTr("已取消移除。"))
    }

    PortalSpeechDialog { id: speechDialog }

    GX.Dialog {
        id: localOpenConfirm
        property string itemId
        property string fileName
        property string targetPath
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(520, portal.width - 48)
        modal: true
        focus: true
        movable: false
        margins: Metrics.spaceXL
        title: qsTr("交给关联应用？")
        contentItem: ColumnLayout {
            GX.Label {
                Layout.fillWidth: true
                text: qsTr("将由系统的默认应用接收「%1」：\n%2").arg(localOpenConfirm.fileName).arg(localOpenConfirm.targetPath)
                textFormat: Text.PlainText
                wrapMode: Text.WrapAnywhere
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                GX.Button { text: qsTr("取消"); implicitHeight: Metrics.controlHeight; onClicked: localOpenConfirm.reject() }
                GX.Button { text: qsTr("继续打开"); implicitHeight: Metrics.controlHeight; onClicked: localOpenConfirm.accept() }
            }
        }
        onAccepted: portal.store.openConfirmedLocalItem(itemId)
        onClosed: { itemId = ""; fileName = ""; targetPath = "" }
    }

    AttachmentPreviewDialog {
        id: previewDialog
        objectName: "deskPreviewDialog"
        title: qsTr("暂存内容预览")
        transientParent: portal
        frameWidth: Math.min(620, portal.width - 16)
        frameHeight: Math.min(480, portal.height - 16)
    }

    GX.Dialog {
        id: textDialog
        height: Math.min(320, portal.height - Metrics.spaceXL)
        property string requestToken: ""
        property string submittedText: ""
        property string saveError: ""
        property bool saveUnconfirmed: false
        title: qsTr("添加文本或链接")
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(520, portal.width - 48)
        modal: true
        focus: true
        movable: false
        margins: Metrics.spaceXL
        onOpened: inputText.forceActiveFocus()
        contentItem: ColumnLayout {
            ScrollView {
                id: draftScroll
                clip: true
                // Back only the editor: its native dark focus fill is translucent.
                background: Rectangle { color: GX.GxdePalette.dialogBackground }
                contentWidth: availableWidth
                leftPadding: mirrored ? draftBar.implicitWidth : 0
                rightPadding: mirrored ? 0 : draftBar.implicitWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical: GX.ScrollBar {
                    id: draftBar
                    parent: draftScroll
                    x: draftScroll.mirrored ? 0 : draftScroll.width - width
                    y: draftScroll.topPadding
                    height: draftScroll.availableHeight
                    policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                }
                Layout.minimumHeight: 0
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredHeight: 210
                GX.TextArea {
                    id: inputText
                    objectName: "deskNewText"
                    width: draftScroll.availableWidth
                    leftPadding: Metrics.spaceL
                    rightPadding: Metrics.spaceL
                    placeholderText: qsTr("输入要暂存的文本或链接。")
                    wrapMode: TextEdit.Wrap
                    selectByMouse: true
                    readOnly: textDialog.requestToken !== ""
                    Accessible.name: qsTr("待暂存文本")
                }
            }
            GX.Label {
                objectName: "deskTextSaveError"
                Layout.fillWidth: true
                Layout.minimumHeight: implicitHeight
                visible: text.length > 0
                text: textDialog.requestToken !== "" ? qsTr("正在等待保存确认…")
                    : inputText.text === textDialog.submittedText ? textDialog.saveError : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.AlertMessage
            }
            GX.Button {
                objectName: "deskRefreshTextStaging"
                implicitHeight: Metrics.controlHeight
                text: qsTr("刷新暂存区")
                Accessible.name: text
                visible: textDialog.saveError.length > 0 && inputText.text === textDialog.submittedText
                enabled: textDialog.requestToken === "" && !portal.store.portalBusy
                onClicked: portal.store.refreshAvailability()
            }
        }
        footer: GX.DialogButtonBox {
            id: textActions
            implicitHeight: Metrics.controlHeight
            // Custom actions must not accept the dialog before the staging receipt arrives.
            GX.Button {
                objectName: "deskSaveText"
                width: textActions.availableWidth / textActions.count
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                text: qsTr("保存")
                enabled: inputText.text.length > 0 && textDialog.requestToken === "" && portal.stagingWritable
                    && !(textDialog.saveUnconfirmed && inputText.text === textDialog.submittedText)
                onClicked: {
                    textDialog.saveError = ""
                    textDialog.saveUnconfirmed = false
                    textDialog.submittedText = inputText.text
                    textDialog.requestToken = portal.requestPrefix + ":text:" + (++portal.submissionSerial)
                    portal.store.addAttachments([{ name: "", mime: "text/plain", text: inputText.text }], textDialog.requestToken)
                }
            }
            GX.Button {
                width: textActions.availableWidth / textActions.count
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                text: qsTr("分词预览")
                onClicked: { if (portal.store.segmentText(inputText.text)) textDialog.close() }
            }
            GX.Button {
                text: qsTr("取消")
                width: textActions.availableWidth / textActions.count
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                onClicked: textDialog.close()
            }
        }
        onClosed: portal.detachSave(textDialog) // A late receipt cannot consume or unlock a reopened draft.
    }

    GX.Dialog {
        id: audioDetails
        objectName: "deskAudioDetails"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(460, portal.width - Metrics.spaceXL)
        modal: true
        focus: true
        movable: false
        margins: Metrics.spaceXL
        title: qsTr("音频详情")
        property string requestToken: ""
        property string fileName: ""
        property var report: null
        readonly property string placeholder: report === null ? qsTr("读取中…") : qsTr("未知")
        function inspect(item) {
            report = null
            fileName = item.name
            requestToken = portal.requestPrefix + ":audio:" + (++portal.submissionSerial)
            open()
            portal.store.readAudioProperties(item.id, requestToken)
        }
        Connections {
            target: audioDetails.visible ? portal.store : null
            function onAudioPropertiesRead(token, report) {
                if (token === audioDetails.requestToken) audioDetails.report = report
            }
        }
        contentItem: ColumnLayout {
            GX.Label { Layout.fillWidth: true; text: audioDetails.fileName; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere }
            GX.Label { objectName: "deskAudioDuration"; text: qsTr("时长：%1").arg(audioDetails.report?.duration || audioDetails.placeholder) }
            GX.Label { objectName: "deskAudioBitRate"; text: qsTr("音频码率：%1").arg(audioDetails.report?.bitRate || audioDetails.placeholder) }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                text: audioDetails.report?.reason || qsTr("仅报告核实的整数 PCM 音频流读数；不将容器或可变码率的平均值当作固定码率。1 kbit/s = 1000 bit/s。")
            }
        }
        footer: GX.DialogButtonBox {
            id: audioActions
            implicitHeight: Metrics.controlHeight
            GX.Button {
                text: qsTr("关闭")
                width: audioActions.availableWidth
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                onClicked: audioDetails.close()
            }
        }
        onClosed: { requestToken = ""; report = null; fileName = "" }
    }

    GX.Dialog {
        id: resultDialog
        property Item returnFocusItem: null
        height: Math.min(380, portal.height - Metrics.spaceXL)
        property string requestToken: ""
        property string submittedText: ""
        property string saveError: ""
        property bool saveUnconfirmed: false
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(580, portal.width - 48)
        modal: true
        focus: true
        movable: false
        blurBehind: false
        margins: Metrics.spaceXL
        onOpened: {
            resultText.cursorPosition = 0
            resultText.deselect()
            resultBar.position = 0
            resultText.forceActiveFocus(Qt.PopupFocusReason)
        }
        contentItem: ColumnLayout {
            ScrollView {
                id: resultScroll
                clip: true
                contentWidth: availableWidth
                leftPadding: mirrored ? resultBar.implicitWidth : 0
                rightPadding: mirrored ? 0 : resultBar.implicitWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical: GX.ScrollBar {
                    id: resultBar
                    parent: resultScroll
                    x: resultScroll.mirrored ? 0 : resultScroll.width - width
                    y: resultScroll.topPadding
                    height: resultScroll.availableHeight
                    policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                }
                Layout.minimumHeight: 0
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredHeight: 290
                GX.TextArea {
                    id: resultText
                    objectName: "deskResultText"
                    width: resultScroll.availableWidth
                    activeFocusOnTab: true
                    leftPadding: Metrics.spaceL
                    rightPadding: Metrics.spaceL
                    readOnly: true
                    selectByMouse: true
                    selectByKeyboard: true
                    persistentSelection: true
                    wrapMode: TextEdit.Wrap
                    textFormat: TextEdit.PlainText
                    Accessible.name: qsTr("本地处理结果")
                    Accessible.readOnly: true
                    Accessible.editable: false
                    placeholderText: qsTr("没有匹配的内容；原文已保留。")
                    Keys.onPressed: event => {
                        if (event.modifiers !== Qt.NoModifier || resultBar.size >= 1
                                || (event.key !== Qt.Key_PageDown && event.key !== Qt.Key_PageUp)) return
                        const step = event.key === Qt.Key_PageDown ? resultBar.size : -resultBar.size
                        resultBar.position = Math.max(0, Math.min(1 - resultBar.size, resultBar.position + step))
                        event.accepted = true
                    }
                }
            }
            GX.Label {
                objectName: "deskResultSaveError"
                Layout.fillWidth: true
                visible: text.length > 0
                text: resultDialog.requestToken !== "" ? qsTr("正在等待保存确认…")
                    : resultText.text === resultDialog.submittedText ? resultDialog.saveError : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.AlertMessage
            }
            GX.Button {
                objectName: "deskRefreshResultStaging"
                implicitHeight: Metrics.controlHeight
                text: qsTr("刷新暂存区")
                Accessible.name: text
                visible: resultDialog.saveError.length > 0 && resultText.text === resultDialog.submittedText
                enabled: resultDialog.requestToken === "" && !portal.store.portalBusy
                onClicked: portal.store.refreshAvailability()
            }
        }
        footer: GX.DialogButtonBox {
            id: resultActions
            implicitHeight: Metrics.controlHeight
            GX.Button {
                width: resultActions.availableWidth / resultActions.count
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                text: resultText.selectionStart !== resultText.selectionEnd ? qsTr("复制选文") : qsTr("复制结果")
                enabled: resultText.text.length > 0
                onClicked: {
                    if (resultText.selectionStart !== resultText.selectionEnd)
                        resultText.copy()
                    else
                        portal.platform.copyText(resultText.text)
                }
            }
            GX.Button {
                objectName: "deskSaveResult"
                width: resultActions.availableWidth / resultActions.count
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                text: qsTr("保存到暂存区")
                enabled: resultText.text.length > 0 && resultDialog.requestToken === "" && portal.stagingWritable
                    && !(resultDialog.saveUnconfirmed && resultText.text === resultDialog.submittedText)
                onClicked: {
                    resultDialog.saveError = ""
                    resultDialog.saveUnconfirmed = false
                    resultDialog.submittedText = resultText.text
                    resultDialog.requestToken = portal.requestPrefix + ":result:" + (++portal.submissionSerial)
                    portal.store.addAttachments([{ text: resultText.text }], resultDialog.requestToken)
                }
            }
            GX.Button {
                text: qsTr("关闭")
                width: resultActions.availableWidth / resultActions.count
                implicitHeight: Metrics.controlHeight
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                onClicked: resultDialog.close()
            }
        }
        onClosed: {
            portal.detachSave(resultDialog)
            const target = returnFocusItem
            returnFocusItem = null
            if (!portal.visible || !portal.active || !target || !target.visible || !target.enabled) return
            target.forceActiveFocus(Qt.PopupFocusReason)
            // Resizing the Portal while reading can scroll the original action out of view.
            for (let view = target.parent; view; view = view.parent) {
                if (!(view instanceof Flickable)) continue
                const top = target.mapToItem(view.contentItem, 0, 0).y
                const bottom = top + Math.min(target.height, view.height)
                view.contentY = Math.max(view.originY, Math.min(top, Math.max(view.contentY, bottom - view.height),
                                                              view.originY + view.contentHeight - view.height))
                break
            }
        }
    }
}
