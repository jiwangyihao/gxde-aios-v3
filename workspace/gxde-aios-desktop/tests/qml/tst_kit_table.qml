import QtQuick
import QtQuick.Controls as Controls
import QtTest
import Gxde.Desktop

// Synthetic projected documents through the real KitPanel -> KitView -> KitNode.
// Not installed-plugin evidence or wire-scalar parsing coverage. Run in private
// HOME/XDG directories on Xvfb; the English run must load the real KitNode catalog.
Controls.Pane {
    id: surface
    width: 920
    height: 620
    padding: 0
    background: Rectangle { color: surface.palette.window }

    QtObject {
        id: fixtureHost
        property int revision: 0
        property var panel: ({})
        property bool panelVisible: false
        property bool panelBusy: false
        property string lastError: ""
        property int reloadRequests: 0
        property int closeRequests: 0
        signal invoked(string token, string action, var args)
        function actionBusy(pkg, panelId, action) { return false }
        // Record every attempt: a synthetic token guard must not mask retargeting.
        function invokePanel(token, action, args) { fixtureHost.invoked(token, action, args) }
        function refreshPanel() { ++reloadRequests }
        function closePanel() { ++closeRequests; panelVisible = false }
    }
    SignalSpy { id: invoked; target: fixtureHost; signalName: "invoked" }
    Component {
        id: panelComponent
        KitPanel {
            host: fixtureHost
            width: tests.viewportWidth + leftPadding + rightPadding
        }
    }

    SignalSpy { id: frames; target: surface.Window.window; signalName: "frameSwapped" }
    TestCase {
        id: tests
        name: "KitTableWindow"
        when: windowShown
        property int viewportWidth: 240
        property var dialog
        property var viewport

        function publish(columns, rows, token, record) {
            const table = {type: "table", columns: columns, rows: rows}
            const document = record === undefined ? table : {type: "stack", children: [table,
                {type: "actions", items: [{label: "Use displayed record", action: {id: "use", args: {record: record}}}]}]}
            fixtureHost.panel = {pkg: "synthetic.table-window", id: "table", title: "Synthetic table",
                                 viewToken: token, rendered: document}
            ++fixtureHost.revision
        }
        function init() {
            viewportWidth = 240
            invoked.clear()
            fixtureHost.reloadRequests = 0
            fixtureHost.closeRequests = 0
            publish([{label: "Name", align: "start"}], [], "initial")
            fixtureHost.panelVisible = true
            dialog = createTemporaryObject(panelComponent, surface)
            verify(dialog)
            tryCompare(dialog, "opened", true)
            viewport = dialog.contentItem.contentItem
            tryCompare(viewport, "width", 240)
        }
        function cleanup() {
            keyRelease(Qt.Key_Space)
            fixtureHost.panelVisible = false
        }
        function items(predicate) {
            const result = []
            function visit(item) {
                if (!item.visible) return
                if (predicate(item)) result.push(item)
                const children = item.children || []
                for (let i = 0; i < children.length; ++i) visit(children[i])
            }
            visit(dialog.contentItem)
            return result
        }
        function texts(text) { return items(item => item.text === text) }
        function button(text) {
            tryVerify(() => items(item => item.text === text && item.clicked !== undefined).length === 1)
            return items(item => item.text === text && item.clicked !== undefined)[0]
        }
        function cellName(row, column, label, reading) {
            return qsTranslate("KitNode", "第 %1 行，第 %2 列").arg(row).arg(column)
                + " · " + label + ": " + reading
        }
        function cell(row, column, label, reading) {
            const name = cellName(row, column, label, reading)
            const expected = viewportWidth < 300 ? label + ": " + reading : reading
            tryVerify(() => {
                const matches = items(item => item.Accessible.name === name)
                return matches.length === 1 && matches[0].text === expected
            }, 2000, name)
            const item = items(item => item.Accessible.name === name)[0]
            compare(item.textFormat, Text.PlainText)
            verify(!item.Accessible.ignored, "Each coordinate must remain accessible")
            verify(!item.activeFocusOnTab && !item.activeFocus, "Cells are passive readings")
            return item
        }
        function settle() {
            wait(0)
            const window = surface.Window.window
            if (isPolishScheduled(window)) verify(waitForPolish(window, 2000))
        }
        function cellFrame(item) {
            const previousFrame = frames.count
            surface.Window.window.update()
            tryVerify(() => frames.count > previousFrame)
            // The dialog is in Overlay.overlay. Crop the window at scene coordinates,
            // not at the label's layout-local origin.
            const shot = grabImage(surface)
            const point = item.mapToItem(surface, 0, 0)
            const sx = shot.width / surface.width, sy = shot.height / surface.height
            return {shot, x: Math.ceil(point.x * sx), y: Math.ceil(point.y * sy),
                    width: Math.floor(item.width * sx) - 1, height: Math.floor(item.height * sy) - 1}
        }
        function changedInk(a, b) {
            let changed = 0
            for (let y = 0; y < Math.min(a.height, b.height); ++y) {
                for (let x = 0; x < Math.min(a.width, b.width); ++x) {
                    const oldPixel = a.shot.pixel(a.x + x, a.y + y)
                    const newPixel = b.shot.pixel(b.x + x, b.y + y)
                    if (Math.abs(oldPixel.r - newPixel.r) > 0.1 && ++changed >= 8) return true
                }
            }
            return false
        }
        function readable(item) {
            settle()
            const position = item.mapToItem(viewport.contentItem, 0, 0)
            viewport.contentY = Math.max(0, Math.min(position.y - 8, viewport.contentHeight - viewport.height))
            settle()
            verify(item.visible && item.width > 0 && item.height > 0)
            verify(!item.truncated, "No elision: " + item.text)
            verify(item.contentWidth <= item.width - item.leftPadding - item.rightPadding + 1,
                   "Every line must fit: " + item.text)
            verify(item.contentHeight <= item.height - item.topPadding - item.bottomPadding + 1,
                   "Every wrapped line needs real height: " + item.text)
            for (let ancestor = item.parent; ancestor; ancestor = ancestor.parent) {
                if (!ancestor.clip) continue
                const point = item.mapToItem(ancestor, 0, 0)
                verify(point.x >= -1 && point.y >= -1
                       && point.x + item.width <= ancestor.width + 1
                       && point.y + item.height <= ancestor.height + 1,
                       "The complete label must be reachable through the outer panel scroll: " + item.text)
            }
        }

        function test_readableCells_data() {
            return [{tag: "narrow-240", width: 240}, {tag: "wide-780", width: 780}]
        }
        function test_readableCells(data) {
            viewportWidth = data.width
            tryCompare(viewport, "width", data.width)
            const prefix = "i".repeat(200)
            const columns = [{label: prefix + "-HEADER-ALPHA", align: "start"},
                             {label: prefix + "-HEADER-OMEGA", align: "end"}]
            // The projection has already converted JSON 0/false to strings.
            const rows = [[prefix + "-AAAAAA", prefix + "-ZZZZZZ"], ["0", null],
                          ["false", ""], [undefined, "<b>verbatim & not bold</b>"]]
            const expected = [rows[0], ["0", qsTranslate("KitNode", "未提供")],
                              ["false", qsTranslate("KitNode", "空文本")],
                              [qsTranslate("KitNode", "未提供"), rows[3][1]]]
            publish(columns, rows, "readable")
            const cells = []
            for (let r = 0; r < expected.length; ++r) {
                for (let c = 0; c < columns.length; ++c) {
                    const item = cell(r + 1, c + 1, columns[c].label, expected[r][c])
                    readable(item)
                    cells.push(item)
                    if (data.width > 700)
                        compare(item.horizontalAlignment, c === 0 ? Text.AlignLeft : Text.AlignRight)
                }
            }
            verify(cells[0].lineCount > 1, "An unbroken reading must wrap rather than disappear")
            if (data.width > 700) {
                for (let c = 0; c < columns.length; ++c) {
                    compare(texts(columns[c].label).length, 1)
                    const header = texts(columns[c].label)[0]
                    compare(header.textFormat, Text.PlainText)
                    readable(header)
                    verify(header.lineCount > 1, "The complete unbroken header must wrap")
                    compare(header.horizontalAlignment, c === 0 ? Text.AlignLeft : Text.AlignRight)
                    const headerPoint = header.mapToItem(viewport.contentItem, 0, 0)
                    const cellPoint = cells[c].mapToItem(viewport.contentItem, 0, 0)
                    verify(Math.abs(headerPoint.x - cellPoint.x) <= 1 && headerPoint.y < cellPoint.y)
                    verify(Math.abs(header.width - cells[c].width) <= 1, "Headers must align with their columns")
                }
                const left = cells[0].mapToItem(viewport.contentItem, 0, 0)
                const right = cells[1].mapToItem(viewport.contentItem, 0, 0)
                verify(left.x + cells[0].width <= right.x + 1 && Math.abs(left.y - right.y) <= 1,
                       "Ample width must present a conventional column grid")
            } else {
                readable(texts(qsTranslate("KitNode", "第 %1 行").arg(1))[0])
                verify(viewport.contentHeight > viewport.height)
                readable(cells[cells.length - 1])
                verify(viewport.contentY > 0, "The final row must be reached by the real outer scroll")
            }

            readable(cells[0])
            const before = cellFrame(cells[0])
            const changed = rows.map(row => row.slice())
            changed[0][0] = prefix + "-BBBBBB"
            publish(columns, changed, "readable")
            const replacement = cell(1, 1, columns[0].label, changed[0][0])
            readable(replacement)
            compare(items(item => item.Accessible.name === cellName(1, 1, columns[0].label, rows[0][0])).length, 0)
            verify(changedInk(before, cellFrame(replacement)),
                   "Changing only a suffix after character 200 must change actual rendered pixels")
        }

        function test_duplicateCoordinatesStayPassive() {
            const label = "<b>Name & code</b>"
            const columns = [{label: label, align: "start"}, {label: label, align: "end"}]
            publish(columns, [["same", "same"], ["same", "same"]], "duplicates")
            const cells = []
            for (let r = 1; r <= 2; ++r) {
                for (let c = 1; c <= 2; ++c) {
                    const item = cell(r, c, label, "same")
                    readable(item)
                    cells.push(item)
                }
            }
            const reload = button(qsTranslate("KitPanel", "Reload panel"))
            reload.forceActiveFocus()
            for (let i = 0; i < 8; ++i) {
                keyClick(Qt.Key_Tab)
                verify(cells.every(item => !item.activeFocus), "Tab must skip all four duplicate readings")
            }
            readable(cells[0])
            mouseClick(cells[0])
            verify(cells.every(item => !item.activeFocus))
            compare(invoked.count, 0, "Reading a cell must never invoke a plugin action")
            compare(fixtureHost.reloadRequests, 0)
        }

        function test_refreshKeepsContext() {
            const columns = [{label: "Name", align: "start"}, {label: "Value", align: "end"}]
            publish(columns, [["Alpha", "1"], ["Beta", "2"]], "document-a", "alpha")
            readable(cell(1, 1, "Name", "Alpha"))
            const oldAction = button("Use displayed record")
            oldAction.forceActiveFocus()
            keyClick(Qt.Key_Return)
            compare(invoked.count, 1)
            compare(Array.from(invoked.signalArguments[0]), ["document-a", "use", {record: "alpha"}])
            keyPress(Qt.Key_Space)
            verify(oldAction.down)
            publish(columns, [["Beta", "2"], ["Alpha", "1"]], "document-b", "beta")
            readable(cell(1, 1, "Name", "Beta"))
            readable(cell(2, 1, "Name", "Alpha"))
            compare(items(item => item.Accessible.name === cellName(1, 1, "Name", "Alpha")).length, 0)
            const newAction = button("Use displayed record")
            keyRelease(Qt.Key_Space)
            compare(invoked.count, 1, "A held release must not invoke the replacement record")
            verify(!newAction.activeFocus, "Refresh must not transfer action focus to the other record")
            newAction.forceActiveFocus()
            keyClick(Qt.Key_Return)
            compare(invoked.count, 2)
            compare(Array.from(invoked.signalArguments[1]), ["document-b", "use", {record: "beta"}])

            const reload = button(qsTranslate("KitPanel", "Reload panel"))
            reload.forceActiveFocus()
            keyPress(Qt.Key_Space)
            verify(reload.down)
            publish(columns, [], "document-empty")
            const emptyText = qsTranslate("KitNode", "暂无数据行")
            tryVerify(() => texts(emptyText).length === 1)
            readable(texts(emptyText)[0])
            compare(items(item => item.Accessible.name === cellName(1, 1, "Name", "Beta")).length, 0)
            compare(items(item => item.Accessible.name === cellName(2, 1, "Name", "Alpha")).length, 0)
            verify(reload.activeFocus, "The persistent host control must retain its focus")
            keyRelease(Qt.Key_Space)
            compare(fixtureHost.reloadRequests, 1)
            publish(columns, [["Gamma", "3"], ["Delta", "4"]], "document-refilled", "gamma")
            readable(cell(1, 1, "Name", "Gamma"))
            readable(cell(2, 1, "Name", "Delta"))
            compare(texts(emptyText).length, 0)
            verify(reload.activeFocus)
            compare(invoked.count, 2)

            const close = dialog.standardButton(Controls.Dialog.Close)
            verify(close)
            close.forceActiveFocus()
            keyPress(Qt.Key_Space)
            publish(columns, [["Delta", "4"], ["Gamma", "3"]], "document-final", "delta")
            cell(1, 1, "Name", "Delta")
            verify(close.activeFocus)
            keyRelease(Qt.Key_Space)
            tryCompare(dialog, "opened", false)
            compare(fixtureHost.closeRequests, 1)
            compare(invoked.count, 2, "Host close must not activate the refreshed plugin action")
        }
    }
}
