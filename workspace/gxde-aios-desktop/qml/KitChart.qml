import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

ColumnLayout {
    id: root
    required property var chart
    readonly property var inks: {
        const seriesColors = ["#4978d0", "#ba672a", "#25805b", "#9b7520", "#a25187", "#7858b0"]
        return GX.Theme.isDark(emptyState.palette) ? seriesColors.map(ink => Qt.lighter(ink, 1.45)) : seriesColors
    }
    readonly property color axisInk: GX.Theme.line(emptyState.palette)
    readonly property var series: chart.series || []
    readonly property var categories: chart.categories || []
    readonly property bool hasData: series.length > 0 && categories.length > 0

    Canvas {
        id: plot
        Layout.fillWidth: true
        Layout.preferredHeight: root.hasData ? 180 : 0
        visible: root.hasData
        Accessible.role: Accessible.Graphic
        Accessible.name: qsTr("%1 chart. Values are listed below.").arg(root.chart.kind)
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const all = root.series
            const count = root.categories.length
            if (!count || !all.length) return
            const W = width, H = height
            let min = 0, max = 0
            for (let s = 0; s < all.length; ++s)
                for (let j = 0; j < all[s].values.length; ++j) {
                    const value = all[s].values[j]
                    if (value !== null && value !== undefined) { min = Math.min(min, value); max = Math.max(max, value) }
                }
            if (max === min) max = min + 1
            function y(value) { return H - 10 - (value - min) / (max - min) * (H - 20) }
            if (root.chart.kind === "donut") {
                const values = all[0].values
                let total = 0
                for (let j = 0; j < values.length; ++j) total += Math.max(0, values[j] || 0)
                if (!total) return
                let angle = -Math.PI / 2
                const radius = Math.min(W, H) / 2 - 10
                ctx.lineWidth = Math.max(6, radius * 0.35)
                for (let j = 0; j < values.length; ++j) {
                    let next = angle + Math.PI * 2 * Math.max(0, values[j] || 0) / total
                    ctx.beginPath(); ctx.strokeStyle = root.inks[j % root.inks.length]
                    ctx.arc(W / 2, H / 2, radius * 0.75, angle, next); ctx.stroke()
                    angle = next
                }
                return
            }
            ctx.strokeStyle = root.axisInk
            ctx.beginPath(); ctx.moveTo(0, y(0)); ctx.lineTo(W, y(0)); ctx.stroke()
            for (let s = 0; s < all.length; ++s) {
                const values = all[s].values
                ctx.strokeStyle = root.inks[s % root.inks.length]
                ctx.fillStyle = ctx.strokeStyle
                ctx.lineWidth = 2
                let started = false
                ctx.beginPath()
                for (let j = 0; j < count; ++j) {
                    const v = values[j]
                    if (v === null || v === undefined) { started = false; continue }
                    if (root.chart.kind === "line") {
                        const x = count === 1 ? W / 2 : 8 + j / (count - 1) * (W - 16)
                        if (!started) ctx.moveTo(x, y(v)); else ctx.lineTo(x, y(v))
                        started = true
                        ctx.fillRect(x - 2, y(v) - 2, 4, 4)
                    } else if (root.chart.kind === "hbar") {
                        const h = (H - 12) / count / all.length
                        const zero = (0 - min) / (max - min) * (W - 12)
                        const end = (v - min) / (max - min) * (W - 12)
                        ctx.fillRect(6 + Math.min(zero, end), 6 + j * h * all.length + s * h, Math.max(1, Math.abs(end - zero)), Math.max(1, h - 2))
                    } else {
                        const barWidth = (W - 12) / count / all.length
                        ctx.fillRect(6 + j * barWidth * all.length + s * barWidth, Math.min(y(v), y(0)), Math.max(1, barWidth - 2), Math.max(1, Math.abs(y(v) - y(0))))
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
    GX.Label { id: emptyState; visible: !root.hasData; text: qsTr("No data") }
    Repeater {
        model: root.series
        delegate: ColumnLayout {
            id: seriesRow
            required property var modelData
            required property int index
            Layout.fillWidth: true
            GX.Label { Layout.fillWidth: true; text: root.chart.kind === "donut" && seriesRow.index > 0 ? qsTr("Additional series: %1").arg(seriesRow.modelData.name || "") : seriesRow.modelData.name || ""; textFormat: Text.PlainText; wrapMode: Text.Wrap; font.bold: true; visible: text.length > 0 }
            GX.Label {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: {
                    const values = []
                    for (let i = 0; i < root.categories.length; ++i) {
                        let v = seriesRow.modelData.values[i]
                        values.push(root.categories[i] + ": " + (v === null || v === undefined ? "—" : String(v)) + (root.chart.unit || ""))
                    }
                    return values.join(" · ")
                }
            }
        }
    }
    GX.Label { Layout.fillWidth: true; text: root.chart.caption || ""; visible: text.length > 0; textFormat: Text.PlainText; wrapMode: Text.Wrap }
}
