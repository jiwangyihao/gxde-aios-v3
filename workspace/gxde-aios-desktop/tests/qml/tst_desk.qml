import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtTest
import "../../qml" as Desk

Item {
    id: surface
    width: 620
    height: 300
    visible: true

    // This double verifies QML routing, not native focus or delivery. In fallback mode
    // it never reports a successful selection; the real native witness owns that proof.
    QtObject {
        id: testPlatform
        property bool available: true
        property bool applicationActivationOnly: false
        property int promptCount: 0
        function requestWindowAccessibility() { promptCount += 1 }
        function openWindowAccessibilitySettings() { return false }
        property bool activationSucceeds: true
        property int activationCount: 0
        property string activeWindow: ""
        property bool gridRequiresDrag: false
        property bool nativeGridActive: false
        property bool gridActive: false
        property bool gridBusy: false
        property string gridStatus: ""
        property string status: "窗口导航已就绪"
        property var windows: []
        property bool beginSucceeds: true
        property bool emptySnapshot: false
        property int beginCount: 0
        property int cancelCount: 0
        property int refreshCount: 0
        property string selectedSessionKey: ""
        property string selectedWindowId: ""
        signal dragEntered()
        signal dragEnded()

        function refreshWindows() { refreshCount += 1 }
        function beginWindowGrid(portal) {
            beginCount += 1
            if (!beginSucceeds) {
                gridStatus = "原生窗口所有者正忙，未开始本地选择"
                return false
            }
            const key = "session-" + beginCount
            windows = emptySnapshot ? [] : [
                { sessionKey: key, id: "window-42", title: "同名文档", appId: "编辑器", active: true, minimized: false },
                { sessionKey: key, id: "window-77", title: "同名文档", appId: "编辑器", active: false, minimized: true }
            ]
            gridActive = true
            gridStatus = "本次窗口快照"
            return true
        }
        function cancelWindowGrid() {
            if (!gridActive)
                return true
            cancelCount += 1
            gridActive = false
            windows = []
            gridStatus = "窗口选择已取消"
            return true
        }
        function selectGridWindow(sessionKey, id) {
            activationCount += 1
            selectedSessionKey = sessionKey
            selectedWindowId = id
            if (gridRequiresDrag) {
                gridStatus = windows.some(row => row.sessionKey === sessionKey && row.id === id)
                    ? "原生窗口所有者拒绝选择" : "窗口快照已过期"
                return false
            }
            if (!activationSucceeds)
                return false
            activeWindow = id
            return true
        }
    }

    Component {
        id: gridComponent
        Desk.WindowJumpGrid {
            x: 200
            y: 10
            width: 400
            height: implicitHeight
            platform: testPlatform
            portalWindow: surface.Window.window
        }
    }

    SignalSpy { id: activated; signalName: "activated" }
    SignalSpy { id: failed; signalName: "activationFailed" }

    Rectangle {
        id: original
        x: 20
        y: 95
        width: 80
        height: 60
        color: "steelblue"
        Drag.active: dragMouse.drag.active
        Drag.source: original
        Drag.keys: ["text/plain"]
        Drag.mimeData: ({ "text/plain": "保持原文，不要在导航按钮上消费" })
        Drag.supportedActions: Qt.CopyAction | Qt.MoveAction
        Drag.hotSpot.x: 20
        Drag.hotSpot.y: 20
        MouseArea {
            id: dragMouse
            anchors.fill: parent
            drag.target: original
            drag.smoothed: false
        }
    }

    TestCase {
        id: testCase
        name: "DeskWindowTargets"
        when: windowShown

        function init() {
            testPlatform.available = true
            testPlatform.applicationActivationOnly = false
            testPlatform.promptCount = 0
            testPlatform.activationSucceeds = true
            testPlatform.activationCount = 0
            testPlatform.activeWindow = ""
            testPlatform.gridRequiresDrag = false
            testPlatform.nativeGridActive = false
            testPlatform.gridActive = false
            testPlatform.gridBusy = false
            testPlatform.gridStatus = ""
            testPlatform.windows = []
            testPlatform.beginSucceeds = true
            testPlatform.emptySnapshot = false
            testPlatform.beginCount = 0
            testPlatform.cancelCount = 0
            testPlatform.refreshCount = 0
            testPlatform.selectedSessionKey = ""
            testPlatform.selectedWindowId = ""
            original.x = 20
            original.y = 95
            activated.clear()
            failed.clear()
            tryVerify(function() {
                const frame = grabImage(surface)
                const x = Math.floor(40 * frame.width / surface.width)
                const y = Math.floor(115 * frame.height / surface.height)
                return frame.width >= surface.width && frame.height >= surface.height
                    && Qt.colorEqual(frame.pixel(x, y), "steelblue")
            }, 2000, "The visible Desk surface must show the original drag source")
        }

        function cleanup() {
            original.Drag.cancel()
            if (dragMouse.pressed)
                mouseRelease(surface, 20, 20, Qt.LeftButton)
            activated.target = null
            failed.target = null
        }

        function makeTarget(delay) {
            const fallback = testPlatform.gridRequiresDrag
            if (!fallback)
                testPlatform.windows = [{ sessionKey: "", id: "window-42", title: "接收原件的编辑器",
                                          appId: "编辑器", active: false, minimized: false }]
            const grid = makeGrid(delay, fallback)
            return windowTile(grid, "window-42")
        }

        function dragToTarget(target) {
            mousePress(original, 20, 20, Qt.LeftButton)
            verify(dragMouse.pressed, "The pointer press did not reach the rendered drag source")
            mouseMove(surface, 110, 120, 10)
            moveDragTo(target)
            tryVerify(function() { return original.Drag.active }, 5000, "Pointer motion did not start the source drag")
            const hotspot = original.mapToItem(target, original.Drag.hotSpot.x, original.Drag.hotSpot.y)
            tryVerify(function() { return target.dragHovered }, 5000,
                      "The drag did not enter the window tile; hotspot in target: " + hotspot.x + "," + hotspot.y
                      + "; target size: " + target.width + "x" + target.height)
        }

        function releaseOver(target) {
            const point = target.mapToItem(surface, target.width / 2, target.height / 2)
            mouseRelease(surface, point.x, point.y, Qt.LeftButton)
        }

        function makeGrid(delay, requiresDrag) {
            testPlatform.gridRequiresDrag = requiresDrag === undefined ? true : requiresDrag
            const grid = createTemporaryObject(gridComponent, surface, { hoverDelay: delay === undefined ? 10000 : delay })
            verify(grid !== null)
            activated.target = grid
            failed.target = grid
            verify(waitForRendering(grid), "The production window grid did not render")
            return grid
        }

        function moveDragTo(item) {
            const point = item.mapToItem(surface, item.width / 2, item.height / 2)
            mouseMove(surface, point.x, point.y, 10)
            return point
        }

        function startDragAt(item) {
            mousePress(original, 20, 20, Qt.LeftButton)
            verify(dragMouse.pressed)
            mouseMove(surface, 110, 120, 10)
            moveDragTo(item)
            tryVerify(function() { return original.Drag.active })
        }

        function beginGridDrag(grid) {
            const entry = findChild(grid, "deskGridEntry")
            verify(entry !== null)
            startDragAt(entry)
            tryCompare(testPlatform, "gridActive", true)
            // The picker expands on this frame; a delegate can exist before its drop rect is laid out.
            verify(waitForRendering(grid), "The expanded snapshot picker did not render")
            return entry
        }

        function windowTile(grid, id) {
            let tile = null
            tryVerify(function() {
                tile = findChild(grid, "deskGridTile_" + id)
                return !!tile
            })
            return tile
        }

        function test_dropOnTileIsNotDelivery() {
            const target = makeTarget(10000)
            dragToTarget(target)
            const result = original.Drag.drop()
            releaseOver(target)
            compare(result, Qt.IgnoreAction)
            compare(testPlatform.activationCount, 0)
            compare(activated.count, 0)
        }

        function test_hoverActivatesButStillDoesNotAcceptContent() {
            const target = makeTarget(40)
            dragToTarget(target)
            tryCompare(testPlatform, "activeWindow", "window-42")
            compare(testPlatform.activationCount, 1)
            compare(activated.count, 1)
            const result = original.Drag.drop()
            releaseOver(target)
            compare(result, Qt.IgnoreAction)
        }

        function test_leavingTileCancelsPendingActivation() {
            const target = makeTarget(300)
            dragToTarget(target)
            mouseMove(surface, 140, 240, 10)
            tryVerify(function() { return !target.dragHovered })
            original.Drag.cancel()
            mouseRelease(surface, 140, 240, Qt.LeftButton)
            wait(350)
            compare(testPlatform.activationCount, 0)
            compare(activated.count, 0)
        }

        function test_unavailableBackendKeepsNavigationDisabled() {
            const grid = makeGrid(40, false)
            const list = findChild(grid, "deskWindowList")
            testPlatform.windows = [{ sessionKey: "", id: "visible-window", title: "已有窗口", appId: "编辑器" }]
            tryCompare(list, "count", 1)
            testPlatform.available = false
            tryCompare(list, "count", 0) // Capability loss must remove even previously valid rows.
            verify(!list.visible)
            const entry = findChild(grid, "deskGridEntry")
            mouseClick(entry, entry.width / 2, entry.height / 2, Qt.LeftButton)
            compare(testPlatform.activationCount, 0)
            compare(activated.count, 0)
        }

        function test_failedActivationDoesNotHidePortalAsSuccess() {
            testPlatform.activationSucceeds = false
            const target = makeTarget(40)
            mouseClick(target, target.width / 2, target.height / 2, Qt.LeftButton)
            compare(testPlatform.activationCount, 1)
            compare(testPlatform.activeWindow, "")
            compare(activated.count, 0)
            compare(failed.count, 1)
        }

        function test_keyboardCanActivateWindow() {
            const target = makeTarget(40)
            target.forceActiveFocus()
            verify(target.activeFocus)
            keyClick(Qt.Key_Space)
            compare(testPlatform.activeWindow, "window-42")
            compare(activated.count, 1)
        }

        function test_accessibilityGuideWithoutTargets() {
            testPlatform.applicationActivationOnly = true
            const grid = makeGrid(40, false)
            const request = findChild(grid, "deskGridRequestAccessibility")
            const settings = findChild(grid, "deskGridAccessibilitySettings")
            const refresh = findChild(grid, "deskGridRefresh")
            verify(grid.expanded && request.visible && settings.visible)
            compare(testPlatform.promptCount, 0)
            mouseClick(request)
            compare(testPlatform.promptCount, 1)
            testPlatform.available = false
            verify(request.visible && settings.visible)
            mouseClick(settings)
            verify(grid.settingsOpenFailed)
            compare(refresh.opacity, 1)
            mouseClick(refresh)
            compare(testPlatform.refreshCount, 1)
            compare(testPlatform.activationCount, 0)
            testPlatform.available = true
            testPlatform.applicationActivationOnly = false
            verify(!request.visible && !settings.visible && !grid.settingsOpenFailed)
        }

        function test_unavailableWindowListCanBeRetried() {
            testPlatform.available = false
            const grid = makeGrid(40, false)
            const refresh = findChild(grid, "deskGridRefresh")
            compare(refresh.opacity, 1)
            testPlatform.gridBusy = true
            verify(!refresh.enabled)
            testPlatform.gridBusy = false
            mouseClick(refresh, refresh.width / 2, refresh.height / 2, Qt.LeftButton)
            compare(testPlatform.refreshCount, 1)
            compare(testPlatform.activationCount, 0)
            compare(testPlatform.beginCount, 0)
        }

        function test_onlyDragEnteringVisibleGateBeginsSnapshot() {
            const grid = makeGrid()
            const entry = findChild(grid, "deskGridEntry")
            const refresh = findChild(grid, "deskGridRefresh")
            const list = findChild(grid, "deskWindowList")
            mouseMove(entry, entry.width / 2, entry.height / 2)
            mouseClick(entry, entry.width / 2, entry.height / 2, Qt.LeftButton)
            mouseClick(refresh, refresh.width / 2, refresh.height / 2, Qt.LeftButton)
            testPlatform.dragEntered()
            compare(testPlatform.refreshCount, 1)
            compare(testPlatform.beginCount, 0)
            compare(list.count, 0)

            verify(!list.visible, "The inactive picker must not leave a blank frame")
            startDragAt(surface)
            compare(testPlatform.beginCount, 0, "A drag outside the visible gate must not begin a snapshot")
            moveDragTo(entry)
            tryCompare(testPlatform, "gridActive", true)
            compare(testPlatform.beginCount, 1)
            wait(60)
            compare(testPlatform.activationCount, 0, "The stationary gate must not choose a tile")
            verify(entry.visible && entry.width > 0 && entry.height > 0)
        }

        function test_gateAndSiblingCrossingsKeepSameSnapshot() {
            const grid = makeGrid()
            const entry = beginGridDrag(grid)
            const first = windowTile(grid, "window-42")
            const second = windowTile(grid, "window-77")
            compare(first.text, second.text)
            verify(first.windowDetails !== second.windowDetails, "Same-title windows must be distinguishable without exposing native IDs")
            moveDragTo(first)
            tryCompare(first, "dragHovered", true)
            moveDragTo(second)
            tryCompare(second, "dragHovered", true)
            compare(first.dragHovered, false)
            moveDragTo(entry)
            compare(testPlatform.gridActive, true)
            compare(testPlatform.beginCount, 1)
            compare(testPlatform.cancelCount, 0)

            mouseMove(surface, 140, 260, 10)
            tryCompare(testPlatform, "gridActive", false)
            compare(testPlatform.cancelCount, 1)
            compare(testPlatform.activationCount, 0)
        }

        function test_dwellFailureKeepsVisibleCancelPath() {
            const grid = makeGrid(40)
            beginGridDrag(grid)
            const tile = windowTile(grid, "window-77")
            moveDragTo(tile)
            tryCompare(testPlatform, "activationCount", 1)
            compare(testPlatform.selectedSessionKey, tile.windowInfo.sessionKey)
            compare(testPlatform.selectedWindowId, tile.windowInfo.id)
            compare(activated.count, 0)
            compare(failed.count, 1)
            verify(grid.visible && testPlatform.gridActive)
            compare(findChild(grid, "deskGridStatus").text, testPlatform.gridStatus)
            const cancel = findChild(grid, "deskGridCancel")
            verify(cancel.visible && cancel.enabled)
            cancel.forceActiveFocus()
            keyClick(Qt.Key_Space)
            tryCompare(testPlatform, "gridActive", false)
            compare(testPlatform.cancelCount, 1)
            wait(60)
            compare(testPlatform.beginCount, 1)
            compare(activated.count, 0)
        }

        function test_earlyDropRestoresWithoutDelivery_data() {
            return [{ tag: "gate", onTile: false }, { tag: "tile", onTile: true }]
        }

        function test_earlyDropRestoresWithoutDelivery(data) {
            const grid = makeGrid()
            const entry = beginGridDrag(grid)
            const target = data.onTile ? windowTile(grid, "window-42") : entry
            const point = moveDragTo(target)
            const result = original.Drag.drop()
            mouseRelease(surface, point.x, point.y, Qt.LeftButton)
            compare(result, Qt.IgnoreAction)
            tryCompare(testPlatform, "gridActive", false)
            compare(testPlatform.cancelCount, 1)
            compare(testPlatform.activationCount, 0)
            compare(activated.count, 0)
        }

        function test_sessionTerminationRestores_data() {
            return [{ tag: "hidden" }, { tag: "destroyed" }, { tag: "dragEnded" }, { tag: "escape" }]
        }

        function test_sessionTerminationRestores(data) {
            const grid = makeGrid()
            beginGridDrag(grid)
            if (data.tag === "hidden")
                grid.visible = false
            else if (data.tag === "destroyed")
                grid.destroy()
            else if (data.tag === "dragEnded")
                testPlatform.dragEnded()
            else {
                grid.forceActiveFocus()
                keyClick(Qt.Key_Escape)
            }
            tryCompare(testPlatform, "gridActive", false)
            compare(testPlatform.cancelCount, 1)
            compare(activated.count, 0)
        }

        function test_staleTokenCannotSelectReusedId() {
            testPlatform.gridRequiresDrag = true
            testPlatform.gridActive = true
            testPlatform.windows = [{ sessionKey: "fresh-session", id: "window-42", title: "同名文档", appId: "编辑器", active: false, minimized: false }]
            const target = makeTarget(40)
            target.windowInfo = { sessionKey: "stale-session", id: "window-42", title: "同名文档", appId: "编辑器", active: false, minimized: false }
            mouseClick(target, target.width / 2, target.height / 2, Qt.LeftButton)
            compare(testPlatform.selectedSessionKey, "stale-session")
            compare(testPlatform.selectedWindowId, "window-42")
            compare(testPlatform.activationCount, 1)
            compare(testPlatform.activeWindow, "")
            compare(activated.count, 0)
            compare(failed.count, 1)
            verify(testPlatform.gridActive)
        }

        function test_replacedSnapshotDoesNotRetargetPendingDwell() {
            const grid = makeGrid(300)
            beginGridDrag(grid)
            const originalTile = windowTile(grid, "window-42")
            moveDragTo(originalTile)
            tryCompare(originalTile, "dragHovered", true) // The old row actually has a pending dwell.
            testPlatform.windows = [{ sessionKey: "replacement-session", id: "window-42", title: "同名文档", appId: "编辑器", active: false, minimized: false }]
            wait(350)
            compare(testPlatform.activationCount, 0)
            compare(activated.count, 0)
            compare(testPlatform.beginCount, 1)
        }

        function test_gridMovingBelowStationaryDragInvalidatesDwell() {
            const grid = makeGrid(300)
            beginGridDrag(grid)
            const first = windowTile(grid, "window-42")
            const second = windowTile(grid, "window-77")
            moveDragTo(first)
            tryCompare(first, "dragHovered", true)

            // Put the sibling under the unchanged global hotspot without moving the source.
            grid.x -= findChild(grid, "deskWindowList").cellWidth
            wait(350)
            compare(testPlatform.gridActive, true)
            compare(testPlatform.cancelCount, 0)
            compare(testPlatform.activationCount, 0)
            compare(activated.count, 0)
            compare(first.dragHovered, false)
            compare(second.dragHovered, false)

            const point = second.mapToItem(surface, second.width / 2 + 8, second.height / 2)
            mouseMove(surface, point.x, point.y, 10)
            tryCompare(testPlatform, "activationCount", 1)
            compare(testPlatform.selectedWindowId, second.windowInfo.id)
            compare(activated.count, 0)
        }

        function test_cancelAndRelayoutCannotRestartStationaryDrag() {
            const grid = makeGrid()
            beginGridDrag(grid)
            const cancel = findChild(grid, "deskGridCancel")
            cancel.forceActiveFocus()
            keyClick(Qt.Key_Space)
            tryCompare(testPlatform, "gridActive", false)
            grid.x += grid.width
            wait(20)
            grid.x -= grid.width
            wait(60)
            compare(testPlatform.beginCount, 1)
            compare(testPlatform.gridActive, false)
            compare(testPlatform.activationCount, 0)
        }

        function test_unavailableOrBusyGateDoesNotBegin_data() {
            return [{ tag: "unavailable", available: false, busy: false }, { tag: "native-owner-busy", available: true, busy: true }]
        }

        function test_unavailableOrBusyGateDoesNotBegin(data) {
            const grid = makeGrid()
            testPlatform.available = data.available
            testPlatform.gridBusy = data.busy
            startDragAt(findChild(grid, "deskGridEntry"))
            compare(testPlatform.beginCount, 0)
            compare(testPlatform.gridActive, false)
            compare(findChild(grid, "deskWindowList").count, 0)
            compare(activated.count, 0)
        }

        function test_failedBeginDoesNotRetryBeneathStationaryDrag() {
            const grid = makeGrid()
            testPlatform.beginSucceeds = false
            startDragAt(findChild(grid, "deskGridEntry"))
            tryCompare(testPlatform, "beginCount", 1) // Wait for the posted drag move to reach the gate.
            compare(testPlatform.gridActive, false)
            compare(findChild(grid, "deskWindowList").count, 0)
            compare(findChild(grid, "deskGridStatus").text, testPlatform.gridStatus)
            wait(60)
            compare(testPlatform.beginCount, 1)
            compare(activated.count, 0)
            compare(failed.count, 1)
        }

        function test_nativeGrantDoesNotOfferLocalTargets() {
            const grid = makeGrid(50)
            const list = findChild(grid, "deskWindowList")
            testPlatform.windows = [{sessionKey: "stale", id: "other-output", title: "Other display"}]
            testPlatform.nativeGridActive = true
            const guide = findChild(grid, "deskNativeGridGuide")
            tryVerify(() => guide.visible && grid.expanded)
            compare(guide.text, qsTranslate("WindowJumpGrid", "系统窗口网格只显示打开时所在屏幕的窗口。保持拖拽，移到目标窗口的缩略图上再松手；是否接收内容由目标应用决定。找不到目标时，按 Esc 或选择“取消窗口选择”。"))
            compare(list.count, 0)
            verify(!findChild(grid, "deskGridEntry").visible)
            startDragAt(guide)
            wait(2 * grid.hoverDelay)
            compare(testPlatform.beginCount, 0)
            compare(testPlatform.activationCount, 0)
            compare(failed.count, 0)
            let cancels = 0
            grid.nativeCancelRequested.connect(() => { ++cancels })
            releaseOver(guide)
            compare(cancels, 0)
            compare(testPlatform.cancelCount, 0)
            const cancel = findChild(grid, "deskGridCancel")
            verify(cancel.visible && cancel.enabled)
            cancel.forceActiveFocus()
            keyClick(Qt.Key_Space)
            compare(cancels, 1)
            compare(testPlatform.cancelCount, 0)
            testPlatform.nativeGridActive = false
            tryVerify(() => !guide.visible && !cancel.visible)
            verify(findChild(grid, "deskGridEntry").visible)
        }

        function test_emptySnapshotStillOffersCancel() {
            const grid = makeGrid()
            testPlatform.emptySnapshot = true
            beginGridDrag(grid)
            compare(findChild(grid, "deskWindowList").count, 0)
            const cancel = findChild(grid, "deskGridCancel")
            verify(cancel.visible && cancel.enabled)
            cancel.forceActiveFocus()
            keyClick(Qt.Key_Space)
            tryCompare(testPlatform, "gridActive", false)
            compare(testPlatform.cancelCount, 1)
        }
    }
}
