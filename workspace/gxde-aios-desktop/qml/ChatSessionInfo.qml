import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

ColumnLayout {
    id: root
    property var session: null
    property var account: ({})
    property bool detailsExpanded: false
    signal accountingRequested()
    readonly property var models: session ? session.availableModels : []
    readonly property var permissionOptions: session ? session.permissions.options || [] : []
    readonly property var credentialNames: Object.keys(account)
    readonly property var capacity: session ? session.contextCapacity || ({}) : ({})
    readonly property var breakdown: session ? session.context.contextBreakdown || ({}) : ({})
    readonly property var nextRoute: session ? session.model : ({})
    readonly property var settlement: session ? session.requestAccounting || ({}) : ({})
    readonly property bool hasDetails: !!session
    spacing: Metrics.spaceS

    function disjoint(usage, inputKey) {
        return qsTr("非缓存输入 %1 · 缓存读 %2 · 缓存写 %3 · 输出 %4")
                .arg(tokenCount(usage[inputKey])).arg(tokenCount(usage.cacheReadTokens))
                .arg(tokenCount(usage.cacheWriteTokens)).arg(tokenCount(usage.outputTokens))
    }
    function modelName(item) {
        return (item.providerName || item.provider) + " / " + (item.name || item.id)
    }
    function permissionName(option) {
        return option.value === "read-only" ? qsTr("只读") : (option.name || option.value)
    }

    function tokenCount(value) {
        return Number.isSafeInteger(value) && value >= 0 ? qsTr("%1 个 token").arg(String(value)) : qsTr("未报告")
    }
    function occupancy(used, limit) {
        const percent = 100 * used / limit
        return percent > 0 && percent < 0.01 ? qsTr("低于 0.01%") : String(Number(percent.toFixed(2))) + "%"
    }

    Flow {
        Layout.fillWidth: true
        spacing: Metrics.spaceM
        LiveComboBox {
            id: modelSelector
            visible: root.models.length > 0
            enabled: !!root.session && root.session.ready
            width: Math.min(300, root.width)
            sourceModel: root.models
            owner: root.session
            identityRoles: ["provider", "id"]
            displayRoles: ["providerName", "name"]
            selection: root.session ? {provider: root.session.model.provider, id: root.session.model.model} : null
            textRole: "name"
            displayText: currentIndex >= 0 ? root.modelName(model[currentIndex])
                                          : root.session && root.session.model.model ? root.session.model.model : qsTr("选择模型")
            contentItem: GX.Label {
                text: modelSelector.displayText
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
                color: modelSelector.labelColor
            }
            delegate: GX.ItemDelegate {
                required property var modelData
                required property int index
                id: modelOption
                text: root.modelName(modelData)
                enabled: modelSelector.enabled
                onPressed: modelSelector.beginChoice(index)
                Accessible.name: qsTr("选用模型：%1").arg(text)
                Accessible.role: Accessible.ListItem
                Accessible.selectable: enabled
                Accessible.selected: index === modelSelector.currentIndex
                width: modelSelector.width
                highlighted: modelSelector.highlightedIndex === index
                contentItem: GX.Label {
                    text: modelOption.text
                    color: modelOption.selected ? GX.GxdePalette.highlightedText : GX.GxdePalette.text
                    Accessible.ignored: true // The option, not its decorative label, owns the action.
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
            onChosen: row => root.session.setModel(row.provider, row.id)
            Accessible.name: qsTr("会话模型")
            Accessible.description: qsTr("选择下一次请求的模型，不改变上一笔请求的记录。")
        }
        GX.Label {
            visible: !!root.session && root.models.length === 0 && !!root.session.model.model
            text: root.session ? qsTr("模型：%1").arg(root.session.model.model || "") : ""
            textFormat: Text.PlainText
            padding: Metrics.spaceS
        }
        LiveComboBox {
            id: permissionSelector
            visible: root.permissionOptions.length > 0
            enabled: !!root.session && root.session.ready
            width: Math.min(210, root.width)
            sourceModel: root.permissionOptions
            owner: root.session
            identityRoles: ["value"]
            selection: root.session ? {value: root.session.permissions.currentValue} : null
            textRole: "name"
            displayText: currentIndex >= 0 ? root.permissionName(model[currentIndex])
                                           : (root.session?.permissions?.currentValue || qsTr("权限策略"))
            contentItem: GX.Label {
                text: permissionSelector.displayText
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
                color: permissionSelector.labelColor
            }
            delegate: GX.ItemDelegate {
                id: permissionOption
                required property var modelData
                required property int index
                width: permissionSelector.width
                text: root.permissionName(modelData)
                enabled: permissionSelector.enabled
                onPressed: permissionSelector.beginChoice(index)
                Accessible.name: text
                Accessible.role: Accessible.ListItem
                Accessible.selectable: enabled
                Accessible.selected: index === permissionSelector.currentIndex
                highlighted: permissionSelector.highlightedIndex === index
                contentItem: GX.Label {
                    text: permissionOption.text
                    color: permissionOption.selected ? GX.GxdePalette.highlightedText : GX.GxdePalette.text
                    Accessible.ignored: true
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
            onChosen: row => root.session.setPermissionPreset(row.value)
            Accessible.name: qsTr("会话权限策略")
            Accessible.description: displayText
        }
        Repeater {
            model: root.credentialNames
            delegate: GX.Label {
                required property string modelData
                readonly property var metadata: root.account[modelData]
                visible: metadata && typeof metadata.configured === "boolean"
                text: modelData + " · " + (metadata && metadata.configured ? qsTr("已配置") : qsTr("未配置"))
                      + (metadata && metadata.source === "env" ? qsTr("（环境变量）")
                         : metadata && metadata.source === "file" ? qsTr("（配置文件）") : "")
                textFormat: Text.PlainText
                padding: Metrics.spaceS
                font.pixelSize: Metrics.captionSize
                opacity: 0.7
            }
        }
        GX.ToolButton {
            visible: root.hasDetails
            text: root.detailsExpanded ? qsTr("收起用量与上下文") : qsTr("用量与上下文")
            onClicked: root.detailsExpanded = !root.detailsExpanded
        }
        GX.ToolButton {
            text: qsTr("费用与余额"); Accessible.name: text; visible: !!root.session
            onClicked: root.accountingRequested()
        }
    }
    SurfaceCard {
        id: capacityPanel
        Layout.fillWidth: true
        visible: !!root.session && Object.keys(root.capacity).length > 0
        padding: Metrics.spaceM
        readonly property bool known: Number.isSafeInteger(root.capacity.window) && root.capacity.window > 0
                                      && (root.capacity.windowSource === "configuration" || root.capacity.windowSource === "catalog")
        contentItem: ColumnLayout {
            spacing: 3
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                text: root.capacity.provider && root.capacity.model
                      ? qsTr("上次请求：%1 / %2").arg(root.capacity.provider).arg(root.capacity.model)
                      : qsTr("上次请求：模型信息未提供")
                font.bold: true
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                visible: !!root.capacity.provider && !!root.nextRoute.provider && !!root.nextRoute.model
                         && (root.nextRoute.provider !== root.capacity.provider || root.nextRoute.model !== root.capacity.model)
                text: visible ? qsTr("下次请求将使用：%1 / %2").arg(root.nextRoute.provider).arg(root.nextRoute.model) : ""
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                text: qsTr("提供方报告的输入：%1").arg(root.tokenCount(root.capacity.reportedTokens))
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                text: {
                    if (!capacityPanel.known) return qsTr("上下文上限：未知")
                    const source = root.capacity.windowSource === "configuration" ? qsTr("模型配置") : qsTr("模型目录")
                    const limit = qsTr("上下文上限：%1（%2）").arg(root.tokenCount(root.capacity.window)).arg(source)
                    const used = root.capacity.reportedTokens
                    return Number.isSafeInteger(used) && used >= 0
                           ? limit + qsTr(" · 上次输入占 %1").arg(root.occupancy(used, root.capacity.window)) : limit
                }
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                visible: Number.isSafeInteger(root.capacity.projectedTokens) && root.capacity.projectedTokens >= 0
                text: qsTr("下次输入预计：%1").arg(root.tokenCount(root.capacity.projectedTokens))
            }
        }
    }
    SurfaceCard {
        Layout.fillWidth: true
        visible: root.detailsExpanded && root.hasDetails
        padding: Metrics.spaceM
        ScrollView {
            id: detailsScroll
            width: parent.width
            contentWidth: availableWidth
            implicitHeight: Math.min(220, details.implicitHeight)
            clip: true
            ColumnLayout {
                id: details
                width: detailsScroll.availableWidth
                spacing: Metrics.spaceS
                GX.Label {
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap; font.bold: true
                    text: Number.isSafeInteger(root.settlement.seq)
                          ? qsTr("最近一次用量 · 记录 #%1 · %2 / %3").arg(String(root.settlement.seq))
                            .arg(root.settlement.provider || qsTr("提供方未知")).arg(root.settlement.model || qsTr("模型未知"))
                          : root.settlement.usage ? qsTr("最近一次用量（服务器快照） · %1 / %2")
                            .arg(root.settlement.provider || qsTr("提供方未知")).arg(root.settlement.model || qsTr("模型未知"))
                          : qsTr("最近一次用量：暂无用量记录")
                }
                GX.Label {
                    visible: !!root.settlement.usage; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("本次请求：%1").arg(root.disjoint(root.settlement.usage || ({}), "inputTokens"))
                }
                GX.Label {
                    visible: !!root.settlement.usage; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("本次总量：%1 · 其中推理输出：%2")
                          .arg(root.tokenCount((root.settlement.usage || {}).totalTokens)).arg(root.tokenCount((root.settlement.usage || {}).reasoningTokens))
                }
                GX.Label {
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("会话累计（服务器统计）：%1").arg(root.disjoint(root.session ? root.session.usage : ({}), "uncachedInputTokens"))
                }
                GX.Label {
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("用量缺失，或主机无法区分缺报和零时，显示“未报告”，不按零计算。")
                }
                GX.Label {
                    visible: Object.keys(root.breakdown).length > 0; Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("下次输入构成估算：系统 %1 · 工具 %2 · 消息 %3")
                          .arg(root.tokenCount(root.breakdown.systemTokens)).arg(root.tokenCount(root.breakdown.toolsTokens))
                          .arg(root.tokenCount(root.breakdown.messageTokens))
                }
            }
        }
    }
}
