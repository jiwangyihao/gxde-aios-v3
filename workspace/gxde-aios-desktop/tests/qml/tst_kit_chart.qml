import QtQuick
import QtQuick.Controls as Controls
import QtTest
import Gxde.Desktop

// Run only this file with the existing tst_qml on a private Xvfb, with private
// HOME/XDG directories, QT_QPA_PLATFORM=xcb, QT_QUICK_BACKEND=software and
// QT_QUICK_CONTROLS_STYLE=Fusion. No host, plugin, profile or screenshot writes.
// These are synthetic projected documents, not installed-plugin or stock
// distribution evidence; numeric parsing belongs to the projection tests.
Controls.Pane {
    id: surface
    width: 230
    height: 520
    padding: 0
    background: Rectangle { color: surface.palette.window }

    Flickable {
        id: viewport
        anchors.fill: parent
        clip: true
        contentWidth: width
        contentHeight: view.height
        boundsBehavior: Flickable.StopAtBounds

        KitView {
            id: view
            width: viewport.width
            height: implicitHeight
            host: null
            packageName: "synthetic.chart-window-tests"
            panelId: "chart"
            attribution: "合成图表"
            document: ({type: "chart", kind: "bar", categories: [], series: []})
        }
    }

    TestCase {
        name: "KitChartWindow"
        when: windowShown

        function kinds() {
            return [
                {tag: "bar", kind: "bar"},
                {tag: "hbar", kind: "hbar"},
                {tag: "line", kind: "line"},
                {tag: "donut", kind: "donut"}
            ]
        }

        function chart(kind, categories, series, unit, caption) {
            const result = {type: "chart", kind: kind, categories: categories, series: series}
            if (unit !== undefined) result.unit = unit
            if (caption !== undefined) result.caption = caption
            return result
        }

        function install(document) {
            viewport.contentY = 0
            view.document = document
        }

        function init() {
            install(chart("bar", [], []))
            tryVerify(() => textItems("暂无数据").length === 1)
            renderWindow()
        }

        function cleanup() {
            install(chart("bar", [], []))
        }

        function matchingItems(predicate) {
            const result = []
            function visit(item) {
                if (item.visible && predicate(item)) result.push(item)
                const children = item.children || []
                for (let i = 0; i < children.length; ++i) visit(children[i])
            }
            visit(view)
            return result
        }

        function textItems(text) {
            return matchingItems(item => item.text !== undefined && item.text === text)
        }

        function namedItems(name) {
            return matchingItems(item => item.Accessible.name === name)
        }

        function graphics() {
            return matchingItems(item => item.Accessible.role === Accessible.Graphic)
        }

        function renderWindow() {
            wait(0)
            const window = surface.Window.window
            if (isPolishScheduled(window)) verify(waitForPolish(window, 2000))
            const image = grabImage(surface)
            verify(image.width > 0 && image.height > 0, "The window grab must contain pixels")
            return image
        }

        function pixelDistance(a, b) {
            return Math.max(Math.abs(a.r - b.r), Math.abs(a.g - b.g), Math.abs(a.b - b.b))
        }

        function pixelBox(image, item) {
            const point = item.mapToItem(surface, 0, 0)
            const sx = image.width / surface.width
            const sy = image.height / surface.height
            const left = Math.ceil(point.x * sx)
            const top = Math.ceil(point.y * sy)
            return {
                image: image, left: left, top: top,
                width: Math.floor((point.x + item.width) * sx) - left,
                height: Math.floor((point.y + item.height) * sy) - top
            }
        }

        function hasTextPixels(box) {
            const background = box.image.pixel(box.left, box.top)
            let contrasting = 0
            for (let y = 1; y < box.height - 1; ++y) {
                for (let x = 1; x < box.width - 1; ++x) {
                    if (pixelDistance(background, box.image.pixel(box.left + x, box.top + y)) > 0.08
                            && ++contrasting >= 4) return true
                }
            }
            return false
        }

        function assertReadable(item) {
            const position = item.mapToItem(viewport.contentItem, 0, 0)
            viewport.contentY = Math.min(Math.max(0, position.y - 8),
                                         Math.max(0, viewport.contentHeight - viewport.height))
            const image = renderWindow()
            verify(item.visible && item.width > 0 && item.height > 0, "Text must be visible")
            verify(!item.truncated, "Native text must not be elided: " + item.text)
            verify(item.contentWidth <= item.width - item.leftPadding - item.rightPadding + 1,
                   "Every line must fit the narrow label: " + item.text)
            verify(item.contentHeight <= item.height - item.topPadding - item.bottomPadding + 1,
                   "The complete text height must be allocated: " + item.text)
            for (let ancestor = item.parent; ancestor; ancestor = ancestor.parent) {
                if (!ancestor.clip && ancestor !== surface) continue
                const point = item.mapToItem(ancestor, 0, 0)
                verify(point.x >= -1 && point.y >= -1
                       && point.x + item.width <= ancestor.width + 1
                       && point.y + item.height <= ancestor.height + 1,
                       "The entire label must be reachable inside every clipping ancestor: " + item.text)
            }
            verify(hasTextPixels(pixelBox(image, item)), "The named native label must actually paint: " + item.text)
        }

        function datum(series, category, reading) {
            const text = category + ": " + reading
            const name = series + " · " + text
            tryVerify(() => namedItems(name).length === 1, 2000,
                      "Expected one native datum named " + name)
            const label = namedItems(name)[0]
            compare(label.text, text, "Each datum needs its own complete readable label")
            verify(!label.Accessible.ignored, "A datum must not be hidden from accessibility")
            assertReadable(label)
            return label
        }

        function plotFrame() {
            viewport.contentY = 0
            tryVerify(() => graphics().length === 1, 2000, "Expected one visible accessible chart graphic")
            const image = renderWindow()
            const plot = graphics()[0]
            const box = pixelBox(image, plot)
            verify(box.width > 0 && box.height > 0 && box.left >= 0 && box.top >= 0
                   && box.left + box.width <= image.width && box.top + box.height <= image.height,
                   "The full chart graphic must be in the rendered viewport")
            return box
        }

        // Identify chromatic data ink, not a particular series color. The Fusion
        // window/axes are neutral; loose regions tolerate antialiasing and padding.
        function hasInk(box, left, top, right, bottom, minimum) {
            let count = 0
            const x0 = Math.ceil(left * box.width), x1 = Math.floor(right * box.width)
            const y0 = Math.ceil(top * box.height), y1 = Math.floor(bottom * box.height)
            for (let y = y0; y < y1; ++y) {
                for (let x = x0; x < x1; ++x) {
                    const pixel = box.image.pixel(box.left + x, box.top + y)
                    if (Math.max(pixel.r, pixel.g, pixel.b) - Math.min(pixel.r, pixel.g, pixel.b) > 0.12
                            && ++count >= minimum) return true
                }
            }
            return false
        }

        function axisVisible(box, vertical) {
            const fixed = Math.floor((vertical ? box.height : box.width) * 0.625)
            const span = vertical ? box.width : box.height
            const background = vertical
                    ? box.image.pixel(box.left + Math.floor(span * 0.25), box.top + fixed)
                    : box.image.pixel(box.left + fixed, box.top + Math.floor(span * 0.25))
            for (let p = Math.floor(span * 0.46); p <= Math.ceil(span * 0.54); ++p) {
                const pixel = vertical ? box.image.pixel(box.left + p, box.top + fixed)
                                       : box.image.pixel(box.left + fixed, box.top + p)
                if (pixelDistance(background, pixel) > 0.025) return true
            }
            return false
        }

        function differentPlotPixels(a, b, limit) {
            compare(b.width, a.width, "Data changes must not resize the plot")
            compare(b.height, a.height, "Data changes must not resize the plot")
            let count = 0
            for (let y = 0; y < a.height; ++y) {
                for (let x = 0; x < a.width; ++x) {
                    if (pixelDistance(a.image.pixel(a.left + x, a.top + y),
                                      b.image.pixel(b.left + x, b.top + y)) > 0.04
                            && ++count >= limit) return count
                }
            }
            return count
        }

        function assertRing(box) {
            verify(hasInk(box, 0.05, 0.05, 0.5, 0.5, 12), "The ring must reach the upper left")
            verify(hasInk(box, 0.5, 0.05, 0.95, 0.5, 12), "The ring must reach the upper right")
            verify(hasInk(box, 0.05, 0.5, 0.5, 0.95, 12), "The ring must reach the lower left")
            verify(hasInk(box, 0.5, 0.5, 0.95, 0.95, 12), "The ring must reach the lower right")
            verify(!hasInk(box, 0.44, 0.44, 0.56, 0.56, 1), "A donut must retain its empty center")
        }

        function assertSignedGeometry(kind, box, flipped) {
            if (kind === "donut") {
                assertRing(box)
                return
            }
            verify(axisVisible(box, kind === "hbar"), "A zero baseline must cross the missing-data lane")
            const low = flipped ? 0.08 : 0.58
            const high = flipped ? 0.42 : 0.92
            const otherLow = flipped ? 0.58 : 0.08
            const otherHigh = flipped ? 0.92 : 0.42
            if (kind === "bar") {
                verify(hasInk(box, 0.06, low, 0.22, high, 12), "The first bar must extend on its signed side")
                verify(!hasInk(box, 0.06, otherLow, 0.22, otherHigh, 1), "The first bar must not cross zero")
                verify(hasInk(box, 0.79, otherLow, 0.94, otherHigh, 12), "The last bar must extend oppositely")
                verify(!hasInk(box, 0.79, low, 0.94, high, 1), "The last bar must not cross zero")
                verify(hasInk(box, 0.29, 0.44, 0.46, 0.56, 3), "A zero bar must retain a visible marker")
                verify(!hasInk(box, 0.55, 0.02, 0.72, 0.98, 1), "A missing bar must not become zero")
            } else if (kind === "hbar") {
                verify(hasInk(box, otherLow, 0.06, otherHigh, 0.22, 12), "The first horizontal bar must extend on its signed side")
                verify(!hasInk(box, low, 0.06, high, 0.22, 1), "The first horizontal bar must not cross zero")
                verify(hasInk(box, low, 0.79, high, 0.94, 12), "The last horizontal bar must extend oppositely")
                verify(!hasInk(box, otherLow, 0.79, otherHigh, 0.94, 1), "The last horizontal bar must not cross zero")
                verify(hasInk(box, 0.44, 0.29, 0.56, 0.46, 3), "A zero horizontal bar must retain a visible marker")
                verify(!hasInk(box, 0.02, 0.55, 0.98, 0.72, 1), "A missing horizontal bar must not become zero")
            } else {
                verify(hasInk(box, 0, low, 0.24, high, 3), "The first line datum must remain signed")
                verify(!hasInk(box, 0, otherLow, 0.24, otherHigh, 1), "The first line datum must not change sign")
                verify(hasInk(box, 0.86, flipped ? 0.78 : 0, 1, flipped ? 1 : 0.22, 3),
                       "The isolated last datum needs its own visible marker")
                verify(hasInk(box, 0.27, 0.44, 0.42, 0.56, 3), "A zero line datum must retain a visible marker")
                verify(!hasInk(box, 0.45, 0.02, 0.85, 0.98, 1), "The line must break instead of bridging missing data")
            }
        }

        function test_signedZeroMissingGeometryAndFixedSizeRefresh_data() { return kinds() }
        function test_signedZeroMissingGeometryAndFixedSizeRefresh(data) {
            const categories = ["首项", "零项", "缺项", "尾项"]
            install(chart(data.kind, categories, [{values: [-8, 0, null, 8]}]))
            datum("数据列 1", "首项", "-8")
            datum("数据列 1", "零项", "0")
            datum("数据列 1", "缺项", "未提供")
            datum("数据列 1", "尾项", "8")
            const before = plotFrame()
            assertSignedGeometry(data.kind, before, false)

            // Same categories, series count, extrema and viewport: label changes
            // alone cannot satisfy the pixel comparison restricted to the plot.
            install(chart(data.kind, categories, [{values: [8, 0, null, -8]}]))
            datum("数据列 1", "首项", "8")
            datum("数据列 1", "尾项", "-8")
            const after = plotFrame()
            verify(differentPlotPixels(before, after, 24) >= 24,
                   "Changing data at unchanged dimensions must repaint the actual chart")
            assertSignedGeometry(data.kind, after, true)
        }

        function test_narrowWrappedMultipleSeriesAndUnits_data() { return kinds() }
        function test_narrowWrappedMultipleSeriesAndUnits(data) {
            const longCategory = "UnbrokenCategoryABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            const categories = [longCategory, "零值", "空值", "末项"]
            const caption = "合成读数说明：每一个分类都应完整可读，不代表已安装插件或默认分发内容。"
            install({type: "stack", children: [chart(data.kind, categories, [
                {name: "主读数", values: [-12.5, 0, null, 3.25]},
                {values: [7]}
            ], "kg", caption)]})
            const expected = [
                ["-12.5 kg", "0 kg", "未提供", "3.25 kg"],
                ["7 kg", "未提供", "未提供", "未提供"]
            ]
            const titles = ["主读数", "数据列 2"]
            const positions = []
            for (let s = 0; s < titles.length; ++s) {
                for (let c = 0; c < categories.length; ++c) {
                    const label = datum(titles[s], categories[c], expected[s][c])
                    if (c === 0) verify(label.lineCount > 1, "An unbroken category must wrap, not overflow")
                    const point = label.mapToItem(view, 0, 0)
                    positions.push({top: point.y, bottom: point.y + label.height})
                }
            }
            positions.sort((a, b) => a.top - b.top)
            for (let i = 1; i < positions.length; ++i)
                verify(positions[i].top >= positions[i - 1].bottom - 1, "Distinct datum readouts must not overlap")
            tryVerify(() => textItems(caption).length === 1)
            assertReadable(textItems(caption)[0])
        }

        function test_allMissingKeepsReadableRowsWithoutInventedZeros_data() { return kinds() }
        function test_allMissingKeepsReadableRowsWithoutInventedZeros(data) {
            install(chart(data.kind, ["空值", "另一空值", "短列尾项"], [{name: "缺失读数", values: [null, null]}], "%"))
            datum("缺失读数", "空值", "未提供")
            datum("缺失读数", "另一空值", "未提供")
            datum("缺失读数", "短列尾项", "未提供")
            compare(graphics().length, 0, "Missing values must not paint zero markers or donut slices")
            tryVerify(() => textItems("暂无数据").length === 1)
            assertReadable(textItems("暂无数据")[0])
        }

        function assertEmptyWithoutOldLabels() {
            tryVerify(() => textItems("暂无数据").length === 1)
            renderWindow()
            compare(graphics().length, 0, "An empty chart must not leave its previous plot visible")
            compare(textItems("旧数据列").length, 0, "An empty chart must not retain old series headings")
            compare(matchingItems(item => item.Accessible.name.indexOf("旧数据列 · ") === 0).length, 0,
                    "An empty chart must not retain old accessible datum labels")
            assertReadable(textItems("暂无数据")[0])
        }

        function test_emptyAndRepopulatedAreReachableWithoutStaleLabels_data() { return kinds() }
        function test_emptyAndRepopulatedAreReachableWithoutStaleLabels(data) {
            const oldSeries = [{name: "旧数据列", values: [-3, 0]}]
            install(chart(data.kind, ["旧负值", "旧零值"], oldSeries, "kg"))
            datum("旧数据列", "旧负值", "-3 kg")
            datum("旧数据列", "旧零值", "0 kg")
            install(chart(data.kind, [], oldSeries))
            assertEmptyWithoutOldLabels()
            install(chart(data.kind, ["旧负值", "旧零值"], []))
            assertEmptyWithoutOldLabels()

            install(chart(data.kind, ["重新提供"], [{values: [2.5]}]))
            datum("数据列 1", "重新提供", "2.5")
            compare(textItems("暂无数据").length, 0, "Repopulating must remove the empty state")
            compare(matchingItems(item => item.Accessible.name.indexOf("旧数据列") === 0).length, 0)
            const frame = plotFrame()
            verify(hasInk(frame, 0, 0, 1, 1, 3), "Repopulating must restore a visible datum or positive donut")
        }

        function test_donutUsesOnlyPositiveSlicesButKeepsSignedPercentReadouts() {
            const categories = ["正值", "负值", "零值", "缺值"]
            install(chart("donut", categories, [{name: "净额", values: [6, -9, 0, null]}], "%"))
            datum("净额", "正值", "6%")
            datum("净额", "负值", "-9%")
            datum("净额", "零值", "0%")
            datum("净额", "缺值", "未提供")
            const signed = plotFrame()
            assertRing(signed)

            install(chart("donut", categories, [{name: "净额", values: [6, null, 0, null]}], "%"))
            datum("净额", "负值", "未提供")
            const withoutNegative = plotFrame()
            compare(differentPlotPixels(signed, withoutNegative, 1), 0,
                    "Removing a negative value must not alter positive-only donut geometry")

            install(chart("donut", categories, [{name: "净额", values: [-6, -9, 0, null]}], "%"))
            datum("净额", "正值", "-6%")
            datum("净额", "负值", "-9%")
            datum("净额", "零值", "0%")
            compare(graphics().length, 0, "No positive values means no invented donut slices")
            const explanation = "第一列没有可绘制的正值，全部读数列在下方。"
            tryVerify(() => textItems(explanation).length === 1)
            assertReadable(textItems(explanation)[0])
        }
    }
}
