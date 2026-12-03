import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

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
    spacing: GX.Theme.spaceS

    function disjoint(usage, inputKey) {
        return qsTr("非缓存输入 %1 · 缓存读 %2 · 缓存写 %3 · 输出 %4")
                .arg(tokenCount(usage[inputKey])).arg(tokenCount(usage.cacheReadTokens))
                .arg(tokenCount(usage.cacheWriteTokens)).arg(tokenCount(usage.outputTokens))
    }
    function modelName(item) {
        return (item.providerName || item.provider) + " / " + (item.name || item.id)
    }

    function tokenCount(value) {
        return Number.isSafeInteger(value) && value >= 0 ? qsTr("%1 token").arg(String(value)) : qsTr("未报告")
    }
    function occupancy(used, limit) {
        const percent = 100 * used / limit
        return percent > 0 && percent < 0.01 ? qsTr("低于 0.01%") : String(Number(percent.toFixed(2))) + "%"
    }

    Flow {
        Layout.fillWidth: true
        spacing: GX.Theme.spaceM
        GX.ComboBox {
            id: modelSelector
            visible: root.models.length > 0
            enabled: !!root.session && root.session.ready
            width: Math.min(300, root.width)
            model: root.models
            textRole: "name"
            currentIndex: {
                if (!root.session)
                    return -1
                for (let i = 0; i < root.models.length; ++i) {
                    if (root.models[i].provider === root.session.model.provider
                            && root.models[i].id === root.session.model.model)
                        return i
                }
                return -1
            }
            displayText: currentIndex >= 0 ? root.modelName(root.models[currentIndex])
                                          : root.session && root.session.model.model ? root.session.model.model : qsTr("选择模型")
            contentItem: GX.Label {
                text: modelSelector.displayText
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
                leftPadding: GX.Theme.spaceS
                rightPadding: 22
            }
            delegate: GX.ItemDelegate {
                required property var modelData
                id: modelOption
                text: root.modelName(modelData)
                Accessible.name: qsTr("选用模型：%1").arg(text)
                width: modelSelector.width
                contentItem: GX.Label {
                    text: modelOption.text
                    Accessible.ignored: true // The option, not its decorative label, owns the action.
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
            onActivated: index => root.session.setModel(root.models[index].provider, root.models[index].id)
            Accessible.name: qsTr("会话模型")
            Accessible.description: qsTr("选择下一次请求的模型，不改变上一笔请求的记录。")
        }
        GX.Label {
            visible: !!root.session && root.models.length === 0 && !!root.session.model.model
            text: root.session ? qsTr("模型：%1").arg(root.session.model.model || "") : ""
            textFormat: Text.PlainText
            padding: GX.Theme.spaceS
        }
        GX.ComboBox {
            id: permissionSelector
            visible: root.permissionOptions.length > 0
            enabled: !!root.session && root.session.ready
            width: Math.min(210, root.width)
            model: root.permissionOptions
            textRole: "name"
            currentIndex: {
                for (let i = 0; i < root.permissionOptions.length; ++i) {
                    if (root.permissionOptions[i].value === root.session.permissions.currentValue)
                        return i
                }
                return -1
            }
            displayText: currentIndex >= 0 ? root.permissionOptions[currentIndex].name : qsTr("权限策略")
            contentItem: GX.Label {
                text: permissionSelector.displayText
                textFormat: Text.PlainText
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
                leftPadding: GX.Theme.spaceS
                rightPadding: 22
            }
            delegate: GX.ItemDelegate {
                required property var modelData
                width: permissionSelector.width
                contentItem: GX.Label {
                    text: modelData.name
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
            onActivated: index => root.session.setPermissionPreset(root.permissionOptions[index].value)
            Accessible.name: qsTr("会话权限策略")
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
                padding: GX.Theme.spaceS
                font.pixelSize: GX.Theme.captionSize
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
    GX.Card {
        id: capacityPanel
        Layout.fillWidth: true
        visible: !!root.session && Object.keys(root.capacity).length > 0
        padding: GX.Theme.spaceM
        readonly property bool known: Number.isSafeInteger(root.capacity.window) && root.capacity.window > 0
                                      && (root.capacity.windowSource === "configuration" || root.capacity.windowSource === "catalog")
        contentItem: ColumnLayout {
            spacing: 3
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                text: root.capacity.provider && root.capacity.model
                      ? qsTr("上次请求：%1 / %2").arg(root.capacity.provider).arg(root.capacity.model)
                      : qsTr("上次请求：路由未知")
                font.bold: true
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                visible: !!root.capacity.provider && !!root.nextRoute.provider && !!root.nextRoute.model
                         && (root.nextRoute.provider !== root.capacity.provider || root.nextRoute.model !== root.capacity.model)
                text: visible ? qsTr("下次选用：%1 / %2（不是上次请求）").arg(root.nextRoute.provider).arg(root.nextRoute.model) : ""
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                text: qsTr("提供方报告的输入：%1").arg(root.tokenCount(root.capacity.reportedTokens))
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                text: {
                    if (!capacityPanel.known) return qsTr("上下文上限：未知")
                    const source = root.capacity.windowSource === "configuration" ? qsTr("模型配置声明") : qsTr("模型目录声明")
                    const limit = qsTr("上下文上限：%1（%2）").arg(root.tokenCount(root.capacity.window)).arg(source)
                    const used = root.capacity.reportedTokens
                    return Number.isSafeInteger(used) && used >= 0
                           ? limit + qsTr(" · 上次输入占 %1").arg(root.occupancy(used, root.capacity.window)) : limit
                }
            }
            GX.Label {
                Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                visible: Number.isSafeInteger(root.capacity.projectedTokens) && root.capacity.projectedTokens >= 0
                text: qsTr("下次输入估算：%1（非实际用量）").arg(root.tokenCount(root.capacity.projectedTokens))
            }
        }
    }
    GX.Card {
        Layout.fillWidth: true
        visible: root.detailsExpanded && root.hasDetails
        padding: GX.Theme.spaceM
        GX.ScrollView {
            width: parent.width
            implicitHeight: Math.min(220, details.implicitHeight)
            clip: true
            ColumnLayout {
                id: details
                width: parent.width
                spacing: GX.Theme.spaceS
                GX.Label {
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap; font.bold: true
                    text: Number.isSafeInteger(root.settlement.seq)
                          ? qsTr("最近一次结算 · 宿主事件 #%1 · %2 / %3").arg(String(root.settlement.seq))
                            .arg(root.settlement.provider || qsTr("路由未知")).arg(root.settlement.model || qsTr("模型未知"))
                          : qsTr("最近一次结算：没有可归属的请求记录")
                }
                GX.Label {
                    visible: Number.isSafeInteger(root.settlement.seq); Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("本次请求：%1").arg(root.disjoint(root.settlement.usage || ({}), "inputTokens"))
                }
                GX.Label {
                    visible: Number.isSafeInteger(root.settlement.seq); Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("本次总量（不另加）：%1 · 输出中的推理：%2")
                          .arg(root.tokenCount((root.settlement.usage || {}).totalTokens)).arg(root.tokenCount((root.settlement.usage || {}).reasoningTokens))
                }
                GX.Label {
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("会话累计（DSH 计数）：%1").arg(root.disjoint(root.session ? root.session.usage : ({}), "uncachedInputTokens"))
                }
                GX.Label {
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    text: qsTr("累计计数不表示每笔都有用量回执；没有证据的请求维度不补零。")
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
