import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: root
    required property var chart
    readonly property var inks: {
        const seriesColors = ["#4978d0", "#ba672a", "#25805b", "#9b7520", "#a25187", "#7858b0"]
        return GX.GxdePalette.dark ? seriesColors.map(ink => Qt.lighter(ink, 1.45)) : seriesColors
    }
    readonly property color axisInk: GX.GxdePalette.frameBorder
    readonly property var series: chart.series || []
    readonly property var categories: chart.categories || []
    // Only category/value pairs belong to the plot; zero is a supplied measurement.
    readonly property var domain: {
        let low = 0, high = 0, firstPositive = 0, provided = false
        for (let s = 0; s < series.length; ++s) {
            const points = series[s].values
            const count = Math.min(categories.length, points.length)
            for (let i = 0; i < count; ++i) {
                const v = points[i]
                if (!Number.isFinite(v)) continue
                provided = true
                low = Math.min(low, v)
                high = Math.max(high, v)
                if (s === 0) firstPositive = Math.max(firstPositive, v)
            }
        }
        return {low, high, firstPositive, provided}
    }
    readonly property bool donut: chart.kind === "donut"

    function reading(value) {
        if (!Number.isFinite(value)) return qsTr("未提供")
        const unit = chart.unit || ""
        return String(value) + (!unit || unit === "%" ? unit : " " + unit)
    }

    Canvas {
        id: plot
        Layout.fillWidth: true
        Layout.preferredHeight: 180
        visible: root.donut ? root.domain.firstPositive > 0 : root.domain.provided
        Accessible.role: Accessible.Graphic
        Accessible.name: qsTr("%1 图表；各项读数列在下方。").arg(root.chart.kind)
        onVisibleChanged: if (visible) requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const all = root.series, count = root.categories.length
            const left = 8, top = 10, W = width - 2 * left, H = height - 2 * top
            if (!visible || W <= 0 || H <= 0) return
            if (root.donut) {
                const values = all[0].values, largest = root.domain.firstPositive
                let total = 0
                for (let j = 0; j < count; ++j)
                    if (values[j] > 0) total += values[j] / largest
                let angle = -Math.PI / 2
                const radius = Math.min(W, H) / 2
                ctx.lineWidth = radius * 0.35
                for (let j = 0; j < count; ++j) {
                    if (!(values[j] > 0)) continue
                    const next = angle + 2 * Math.PI * (values[j] / largest) / total
                    ctx.beginPath(); ctx.strokeStyle = root.inks[j % root.inks.length]
                    ctx.arc(width / 2, height / 2, radius * 0.8, angle, next); ctx.stroke()
                    angle = next
                }
                return
            }
            // Normalize before subtracting: finite endpoints can still overflow high - low.
            const scale = Math.max(-root.domain.low, root.domain.high) || 1
            const low = root.domain.low / scale, span = root.domain.high / scale - low || 1
            function fraction(v) { return (v / scale - low) / span }
            function x(v) { return left + W * fraction(v) }
            function y(v) { return top + H * (1 - fraction(v)) }
            const horizontal = root.chart.kind === "hbar", x0 = x(0), y0 = y(0)
            const slot = (horizontal ? H : W) / (count * all.length)
            const gap = Math.min(2, slot / 3), thickness = slot - gap
            ctx.strokeStyle = root.axisInk
            ctx.lineWidth = 1
            ctx.beginPath()
            if (horizontal) { ctx.moveTo(x0, top); ctx.lineTo(x0, top + H) }
            else { ctx.moveTo(left, y0); ctx.lineTo(left + W, y0) }
            ctx.stroke()
            for (let s = 0; s < all.length; ++s) {
                const values = all[s].values
                ctx.strokeStyle = root.inks[s % root.inks.length]
                ctx.fillStyle = ctx.strokeStyle
                ctx.lineWidth = 2
                let started = false
                ctx.beginPath()
                for (let j = 0; j < count; ++j) {
                    const v = values[j]
                    if (!Number.isFinite(v)) { started = false; continue }
                    if (root.chart.kind === "line") {
                        const px = count === 1 ? width / 2 : left + W * j / (count - 1)
                        if (!started) ctx.moveTo(px, y(v)); else ctx.lineTo(px, y(v))
                        started = true
                        ctx.fillRect(px - 2, y(v) - 2, 4, 4)
                    } else {
                        const offset = (j * all.length + s) * slot + gap / 2
                        if (horizontal) {
                            if (v === 0) ctx.fillRect(x0 - 1, top + offset, 2, thickness)
                            else ctx.fillRect(Math.min(x0, x(v)), top + offset, Math.abs(x(v) - x0), thickness)
                        } else {
                            if (v === 0) ctx.fillRect(left + offset, y0 - 1, thickness, 2)
                            else ctx.fillRect(left + offset, Math.min(y0, y(v)), thickness, Math.abs(y(v) - y0))
                        }
                    }
                }
                if (root.chart.kind === "line") ctx.stroke()
            }
        }
        Connections {
            target: root
            function onChartChanged() { plot.requestPaint() }
            function onAxisInkChanged() { plot.requestPaint() }
            function onInksChanged() { plot.requestPaint() }
        }
    }
    GX.Label { visible: !root.domain.provided; text: qsTr("暂无数据") }
    GX.Label {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        visible: root.donut && root.domain.provided
        text: root.domain.firstPositive > 0 ? qsTr("环图仅绘制第一列的正值，全部读数列在下方。")
                                           : qsTr("第一列没有可绘制的正值，全部读数列在下方。")
        wrapMode: Text.Wrap
    }
    Repeater {
        model: root.categories.length ? root.series : []
        delegate: ColumnLayout {
            id: seriesRow
            required property var modelData
            required property int index
            readonly property string title: modelData.name || qsTr("数据列 %1").arg(index + 1)
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: Metrics.spaceXS
            GX.Label {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: seriesRow.title
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.bold: true
            }
            Repeater {
                model: root.categories
                delegate: GX.Label {
                    required property int index
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: modelData + ": " + root.reading(seriesRow.modelData.values[index])
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    Accessible.name: seriesRow.title + " · " + text
                }
            }
        }
    }
    GX.Label { Layout.fillWidth: true; text: root.chart.caption || ""; visible: text.length > 0; textFormat: Text.PlainText; wrapMode: Text.Wrap }
}
