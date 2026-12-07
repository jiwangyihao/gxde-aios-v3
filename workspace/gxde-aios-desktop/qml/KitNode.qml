import QtQuick
import QtQuick.Controls
import QtQuick.Templates as T
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: root
    required property var host
    required property string packageName
    required property string panelId
    required property var node
    required property var trigger
    property int depth: 0
    property bool deferChildren: true
    implicitHeight: loader.item ? loader.item.implicitHeight : 0

    function label(value, fallback) {
        return value === undefined || value === null ? (fallback === undefined ? "—" : fallback) : String(value)
    }
    function waiting(action) {
        host.revision
        return host.actionBusy(packageName, panelId, action)
    }
    function invoke(action) {
        if (action && action.id && !waiting(action.id)) trigger(action.id, action.args || {})
    }
    Loader {
        id: loader
        width: root.width
        sourceComponent: {
            if (root.depth >= 8) return depthLimit
            switch (root.node.type) {
            case "stack": case "row": return container
            case "metric": return metric
            case "progress": return progress
            case "actions": return actions
            case "options": return options
            case "confirm": return confirmation
            case "image": return image
            case "keyValue": return pairs
            case "table": return table
            case "list": case "steps": return list
            case "compare": return compare
            case "chart": return chart
            default: return text
            }
        }
    }
    Component {
        id: depthLimit
        GX.Label {
            objectName: "kit-depth-limit"
            text: qsTr("扩展内容嵌套过深，无法显示。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
    }
    Component {
        id: text
        GX.Label {
            id: nodeText
            text: root.label(root.node.text)
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: root.node.type === "unsupported" ? GX.GxdePalette.textDisabled : GX.GxdePalette.text
            padding: root.node.type === "callout" ? 12 : 0
            background: Rectangle {
                visible: root.node.type === "callout"
                color: GX.GxdePalette.itemHover
                radius: Metrics.radiusS
            }
        }
    }
    Component {
        id: container
        GridLayout {
            columns: root.node.type === "row" ? Math.max(1, Math.min((root.node.children || []).length, Math.floor(width / 160))) : 1
            columnSpacing: Metrics.spaceL
            rowSpacing: 10
            Repeater {
                model: root.node.children || []
                delegate: Loader {
                    id: branch
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredHeight: item ? item.implicitHeight : 0
                    asynchronous: root.deferChildren
                    active: root.depth < 8
                    Component.onCompleted: setSource(Qt.resolvedUrl("KitNode.qml"), {
                        host: Qt.binding(function() { return root.host }),
                        packageName: Qt.binding(function() { return root.packageName }),
                        panelId: Qt.binding(function() { return root.panelId }),
                        node: Qt.binding(function() { return branch.modelData }),
                        trigger: Qt.binding(function() { return root.trigger }),
                        deferChildren: root.deferChildren,
                        depth: Qt.binding(function() { return root.depth + 1 })
                    })
                }
            }
        }
    }
    Component {
        id: metric
        ColumnLayout {
            spacing: Metrics.spaceXS
            GX.Label { Layout.fillWidth: true; text: root.label(root.node.label); textFormat: Text.PlainText; wrapMode: Text.Wrap }
            GX.Label { Layout.fillWidth: true; text: root.label(root.node.value); textFormat: Text.PlainText; wrapMode: Text.Wrap; font.pixelSize: 26; font.bold: true }
            GX.Label { Layout.fillWidth: true; visible: text.length > 0; text: root.label(root.node.caption, ""); textFormat: Text.PlainText; wrapMode: Text.Wrap }
        }
    }
    Component {
        id: progress
        ColumnLayout {
            GX.Label { Layout.fillWidth: true; text: root.label(root.node.label, ""); textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
            GX.ProgressBar { Layout.fillWidth: true; from: 0; to: root.node.max || 100; value: root.node.value || 0 }
            GX.Label { Layout.fillWidth: true; text: root.label(root.node.caption, Math.round(100 * (root.node.value || 0) / (root.node.max || 100)) + "%"); textFormat: Text.PlainText; wrapMode: Text.Wrap }
        }
    }
    Component {
        id: actions
        ColumnLayout {
            Repeater {
                model: root.node.items || []
                delegate: GX.Button {
                    id: actionButton
                    required property var modelData
                    readonly property var readingAction: modelData.action
                    Layout.fillWidth: true
                    Layout.minimumHeight: 48
                    enabled: !!modelData.action && !!modelData.action.id && !root.waiting(modelData.action.id)
                    text: root.label(modelData.label)
                    objectName: "kit-action-" + (modelData.action ? modelData.action.id : "invalid")
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: text
                    Keys.onReturnPressed: event => { if (enabled && !event.isAutoRepeat) clicked() }
                    Keys.onEnterPressed: event => { if (enabled && !event.isAutoRepeat) clicked() }
                    contentItem: GX.Label { text: actionButton.text; color: GX.GxdePalette.buttonTextColor(actionButton, actionButton.highlighted); textFormat: Text.PlainText; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter }
                    onClicked: root.invoke(modelData.action)
                }
            }
        }
    }
    Component {
        id: confirmation
        Flow {
            spacing: Metrics.spaceM
            Repeater {
                model: [true, false]
                delegate: GX.Button {
                    id: confirmButton
                    required property bool modelData
                    highlighted: modelData
                    objectName: "kit-confirm-" + modelData
                    width: parent.width < 300 ? parent.width : (parent.width - 8) / 2
                    height: Math.max(48, implicitHeight)
                    enabled: !!root.node.id && !root.waiting(root.node.id)
                    text: modelData ? root.node.confirmLabel : root.node.cancelLabel
                    contentItem: GX.Label { text: confirmButton.text; color: GX.GxdePalette.buttonTextColor(confirmButton, confirmButton.highlighted); textFormat: Text.PlainText; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter }
                    onClicked: root.trigger(root.node.id, {confirmed: modelData})
                }
            }
        }
    }
    Component {
        id: options
        ColumnLayout {
            id: optionsGroup
            readonly property var selection: typeof root.node.selected === "string"
                ? [root.node.selected] : root.node.selected || []
            readonly property int selectedIndex: selection.length === 1
                ? (root.node.options || []).findIndex(option => option.value === selection[0]) : -1
            enabled: !!root.node.id && !root.waiting(root.node.id)

            function moveFocus(index, step) {
                const target = choices.itemAt((index + step + choices.count) % choices.count)
                if (target) target.forceActiveFocus(step > 0 ? Qt.TabFocusReason : Qt.BacktabFocusReason)
            }

            component ChoiceLabel: GX.Label {
                required property T.AbstractButton control
                text: control.text
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                leftPadding: control.mirrored ? 0 : control.indicator.width + control.spacing
                rightPadding: control.mirrored ? control.indicator.width + control.spacing : 0
                verticalAlignment: Text.AlignVCenter
                color: control.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                background: Rectangle {
                    color: "transparent"
                    border.width: control.visualFocus ? Metrics.focusWidth : 0
                    border.color: GX.GxdePalette.highlight
                }
            }
            Repeater {
                id: choices
                model: root.node.options || []
                delegate: root.node.multi ? many : one
            }
            Component {
                id: one
                GX.RadioButton {
                    id: radio
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    focusPolicy: Qt.StrongFocus
                    text: root.label(modelData.label) + (modelData.description ? " — " + modelData.description : "")
                    // The Host commits selection; the native button must not change it on release.
                    checkable: false
                    autoExclusive: false
                    checked: index === optionsGroup.selectedIndex
                    Accessible.checkable: true
                    Accessible.checked: checked
                    contentItem: ChoiceLabel { control: radio }
                    Keys.onDownPressed: optionsGroup.moveFocus(index, 1)
                    Keys.onUpPressed: optionsGroup.moveFocus(index, -1)
                    Keys.onRightPressed: optionsGroup.moveFocus(index, mirrored ? -1 : 1)
                    Keys.onLeftPressed: optionsGroup.moveFocus(index, mirrored ? 1 : -1)
                    Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                    Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
                    onClicked: if (!checked) root.trigger(root.node.id, {value: modelData.value})
                }
            }
            Component {
                id: many
                GX.CheckBox {
                    id: box
                    required property var modelData
                    Layout.fillWidth: true
                    focusPolicy: Qt.StrongFocus
                    text: root.label(modelData.label) + (modelData.description ? " — " + modelData.description : "")
                    checkState: optionsGroup.selection.indexOf(modelData.value) >= 0 ? Qt.Checked : Qt.Unchecked
                    nextCheckState: () => checkState
                    contentItem: ChoiceLabel { control: box }
                    Keys.onReturnPressed: event => { if (!event.isAutoRepeat) clicked() }
                    Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked() }
                    onClicked: {
                        const value = modelData.value, selected = optionsGroup.selection
                        root.trigger(root.node.id, {values: checked ? selected.filter(v => v !== value) : [...selected, value]})
                    }
                }
            }
            GX.Label { visible: (root.node.options || []).length === 0; text: qsTr("暂无数据") }
        }
    }
    Component {
        id: image
        ColumnLayout {
            Item {
                Layout.fillWidth: true
                implicitHeight: width / (root.node.aspect || 1.5)
                Image {
                    id: picture
                    anchors.fill: parent
                    fillMode: Image.PreserveAspectFit
                    asynchronous: true
                    cache: true
                    source: {
                        root.host.revision
                        return root.node.src ? root.host.imageSource(root.packageName, root.node.src) : ""
                    }
                    Accessible.name: root.label(root.node.alt, qsTr("扩展图片"))
                }
                GX.Label {
                    anchors.centerIn: parent
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    text: picture.status === Image.Loading ? qsTr("正在加载图片…") : qsTr("无法显示图片")
                    visible: picture.status !== Image.Ready
                }
            }
            GX.Label { Layout.fillWidth: true; text: root.label(root.node.caption, ""); visible: text.length > 0; textFormat: Text.PlainText; wrapMode: Text.Wrap }
        }
    }
    Component {
        id: pairs
        ColumnLayout {
            Repeater {
                model: root.node.items || []
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    GX.Label { Layout.fillWidth: true; Layout.preferredWidth: 1; text: root.label(modelData.label); textFormat: Text.PlainText; wrapMode: Text.Wrap }
                    GX.Label { Layout.fillWidth: true; Layout.preferredWidth: 1; text: root.label(modelData.value); textFormat: Text.PlainText; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignRight }
                }
            }
            GX.Label { visible: (root.node.items || []).length === 0; text: qsTr("暂无数据") }
        }
    }
    Component {
        id: table
        ColumnLayout {
            id: tableBody
            readonly property var headings: root.node.columns || []
            readonly property var rows: root.node.rows || []
            readonly property bool compact: width < Math.max(2, headings.length) * 10 * Metrics.bodySize
            readonly property bool showHeader: !compact && rows.length > 0
            spacing: Metrics.spaceM

            Repeater {
                model: tableBody.rows.length + (tableBody.showHeader ? 1 : 0)
                delegate: ColumnLayout {
                    id: band
                    required property int index
                    readonly property int rowIndex: index - (tableBody.showHeader ? 1 : 0)
                    readonly property bool header: rowIndex < 0
                    readonly property var cells: header ? [] : tableBody.rows[rowIndex]
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    spacing: Metrics.spaceXS
                    GX.Label {
                        visible: tableBody.compact
                        text: qsTr("第 %1 行").arg(band.rowIndex + 1)
                        font.bold: true
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        columns: tableBody.compact ? 1 : Math.max(1, tableBody.headings.length)
                        uniformCellWidths: true
                        columnSpacing: Metrics.spaceM
                        rowSpacing: Metrics.spaceXS
                        Repeater {
                            model: tableBody.headings
                            delegate: GX.Label {
                                required property int index
                                required property var modelData
                                readonly property string heading: modelData.label || qsTr("第 %1 列").arg(index + 1)
                                readonly property var value: band.cells ? band.cells[index] : null
                                readonly property string reading: value == null ? qsTr("未提供") : value === "" ? qsTr("空文本") : value
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Layout.preferredWidth: 1
                                Layout.alignment: Qt.AlignTop
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                horizontalAlignment: !tableBody.compact && modelData.align === "end" ? Text.AlignRight : Text.AlignLeft
                                font.bold: band.header
                                text: band.header ? heading : tableBody.compact ? heading + ": " + reading : reading
                                Accessible.name: band.header ? heading : qsTr("第 %1 行，第 %2 列").arg(band.rowIndex + 1).arg(index + 1)
                                                         + " · " + heading + ": " + reading
                            }
                        }
                    }
                }
            }
            GX.Label { visible: tableBody.rows.length === 0; text: qsTr("暂无数据行") }
        }
    }
    Component {
        id: list
        ColumnLayout {
            Repeater {
                model: root.node.items || []
                delegate: Loader {
                    id: entry
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    readonly property string heading: root.label(modelData.title, root.label(modelData.label))
                        + (modelData.trailing ? "  ·  " + modelData.trailing : "")
                    readonly property string detail: root.label(modelData.subtitle, root.label(modelData.detail, ""))
                    readonly property string status: root.label(modelData.status, "")
                    sourceComponent: modelData.action && modelData.action.id ? actionRow : readOnlyRow

                    component RowText: ColumnLayout {
                        property color ink: GX.GxdePalette.text
                        property bool boldTitle: false
                        GX.Label { Layout.fillWidth: true; text: entry.heading; color: parent.ink; font.bold: parent.boldTitle; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                        GX.Label { Layout.fillWidth: true; text: entry.detail; color: parent.ink; visible: text.length > 0; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                        GX.Label { Layout.fillWidth: true; text: entry.status; color: parent.ink; visible: text.length > 0; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                    }
                    Component { id: readOnlyRow; RowText {} }
                    Component {
                        id: actionRow
                        GX.ItemDelegate {
                            id: row
                            readonly property var readingAction: entry.modelData.action
                            enabled: !!entry.modelData.action && !root.waiting(entry.modelData.action.id)
                            text: entry.heading
                            focusPolicy: Qt.StrongFocus
                            Accessible.name: text
                            Accessible.description: [entry.detail, entry.status].filter(Boolean).join("\n")
                            Keys.onReturnPressed: event => { if (enabled && !event.isAutoRepeat) clicked() }
                            Keys.onEnterPressed: event => { if (enabled && !event.isAutoRepeat) clicked() }
                            contentItem: RowText {
                                ink: row.selected ? GX.GxdePalette.highlightedText : row.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
                                boldTitle: true
                            }
                            onClicked: root.invoke(entry.modelData.action)
                        }
                    }
                }
            }
            GX.Label { visible: (root.node.items || []).length === 0; text: qsTr("暂无数据") }
        }
    }
    Component {
        id: compare
        ColumnLayout {
            Repeater {
                model: root.node.items || []
                delegate: SurfaceCard {
                    required property var modelData
                    Layout.fillWidth: true
                    ColumnLayout {
                        width: parent.width
                        GX.Label { Layout.fillWidth: true; text: root.label(modelData.title) + (modelData.badge ? " · " + modelData.badge : ""); textFormat: Text.PlainText; wrapMode: Text.Wrap; font.bold: true }
                        Loader {
                            id: comparisonRows
                            Layout.fillWidth: true
                            Layout.preferredHeight: item ? item.implicitHeight : 0
                            property var rows: modelData.rows || []
                            asynchronous: root.deferChildren
                            active: root.depth < 8
                            // These rows are data within this compare node, not a new author node.
                            Component.onCompleted: setSource(Qt.resolvedUrl("KitNode.qml"), {
                                host: Qt.binding(function() { return root.host }),
                                packageName: Qt.binding(function() { return root.packageName }),
                                panelId: Qt.binding(function() { return root.panelId }),
                                node: Qt.binding(function() { return {type: "keyValue", items: comparisonRows.rows} }),
                                trigger: Qt.binding(function() { return root.trigger }),
                                deferChildren: root.deferChildren,
                                depth: Qt.binding(function() { return root.depth })
                            })
                        }
                    }
                }
            }
            GX.Label { visible: (root.node.items || []).length === 0; text: qsTr("暂无数据") }
        }
    }
    Component {
        id: chart
        KitChart { chart: root.node }
    }
}
