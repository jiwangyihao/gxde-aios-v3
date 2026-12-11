import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

WorkbenchDialog {
    id: root
    required property var engine
    required property var extensions
    required property var session
    readonly property string balancePackage: "gxde-plugin-balance"
    readonly property var balancePanel: {
        if (!visible || !extensions) return null
        for (const plugin of extensions.plugins || []) {
            if (plugin.pkg === balancePackage && plugin.enabled && plugin.native && plugin.state === "ok" &&
                    (plugin.contributes?.panels || []).some(p => p.id === "balance" && p.ready && !(p.requires || []).length))
                return plugin
        }
        return null
    }
    readonly property var wallet: visible && tabs.currentIndex === 1 ? engine.wallet : ({})
    readonly property var request: session ? session.requestAccounting || ({}) : ({})
    readonly property var estimate: request.estimatedCost || ({})
    readonly property var rate: estimate.rate || ({})
    readonly property bool hasFrozenEstimate: {
        const amount = estimate.amount
        const denominator = estimate.perTokens
        return validAmount(amount) && validAmount(rate.input) && validAmount(rate.output)
            && (rate.cachedRead === undefined || validAmount(rate.cachedRead))
            && (rate.cachedWrite === undefined || validAmount(rate.cachedWrite))
            && typeof estimate.currency === "string" && /^[A-Z]{3}$/.test(estimate.currency)
            && typeof estimate.source === "string" && estimate.source.length > 0
            && typeof estimate.revision === "string" && estimate.revision.length > 0
            && rate.currency === estimate.currency && rate.perTokens === denominator
            && rate.source === estimate.source && rate.revision === estimate.revision
            && Number.isSafeInteger(denominator) && denominator > 0
    }
    readonly property var reportedTotals: session ? session.reportedTotals || ({}) : ({})
    frameWidth: Math.max(280, Math.min(660, transientParent ? transientParent.width - 2 * shadowRadius - 24 : 660))
    frameHeight: Math.max(280, Math.min(480, transientParent ? transientParent.height - 2 * shadowRadius - 24 : 480))
    modality: Qt.WindowModal
    title: qsTr("费用与余额")
    standardButtons: DialogButtonBox.Close
    onOpened: {
        const closeButton = standardButton(DialogButtonBox.Close)
        closeButton.text = qsTr("关闭")
        closeButton.Accessible.name = closeButton.text
        scroll.toTop()
        tabs.currentItem.forceActiveFocus(Qt.PopupFocusReason)
    }

    component Line: GX.Label {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }
    function validAmount(value) { return Number.isFinite(value) && value >= 0 }
    function amount(value) {
        if (!value || !validAmount(value.amount))
            return qsTr("未报告")
        return value.currency ? String(value.amount) + " " + value.currency
                              : qsTr("%1（币种未知，不计入合计）").arg(String(value.amount))
    }
    function estimateKind() {
        const source = estimate.source || rate.source || ""
        if (source === "custom" || source.startsWith("custom:")) return qsTr("用户自定费率估价")
        if (source === "provider") return qsTr("提供方费率估价")
        if (source.startsWith("https://") || source.startsWith("http://")) return qsTr("公开参考费率估价")
        return qsTr("费用估价")
    }
    function unitRate(value) {
        if (!validAmount(value) || !rate.currency
                || !Number.isSafeInteger(rate.perTokens) || rate.perTokens <= 0) return qsTr("未报告")
        return qsTr("%1 %2 / %3 tokens").arg(String(value)).arg(rate.currency).arg(String(rate.perTokens))
    }
    function evidenceTime(value) {
        const time = new Date(value)
        return Number.isSafeInteger(value) && Number.isFinite(time.getTime()) ? time.toISOString() : qsTr("未提供")
    }
    function openContext() { tabs.currentIndex = 2; open() }
    function openBalancePanel() {
        if (!balancePanel || !engine.connected || !session) return
        const id = session.sessionId
        close()
        extensions.activateContribution(balancePackage, "panels", "balance", id, "")
    }
    onSessionChanged: {
        if (visible) close()
        if (extensions && extensions.panelVisible && extensions.panel.pkg === balancePackage &&
                extensions.panel.id === "balance" && extensions.panel.sessionId !== (session ? session.sessionId : ""))
            extensions.closePanel()
    }
    onClosed: { engine.clearWallet(); tabs.currentIndex = 0 }
    ColumnLayout {
        anchors.fill: parent
        Keys.onPressed: event => {
            if (event.modifiers !== Qt.NoModifier) return
            switch (event.key) {
            case Qt.Key_PageUp:   scroll.readAt(scroll.contentY - scroll.height); break
            case Qt.Key_PageDown: scroll.readAt(scroll.contentY + scroll.height); break
            case Qt.Key_Home:     scroll.toTop(); break
            case Qt.Key_End:      scroll.readAt(scroll.originY + scroll.contentHeight); break
            case Qt.Key_Up:       scroll.readAt(scroll.contentY - lineMetrics.height); break
            case Qt.Key_Down:     scroll.readAt(scroll.contentY + lineMetrics.height); break
            default: return
            }
            event.accepted = true
        }
        FontMetrics { id: lineMetrics; font: tabs.font }
        GX.TabBar {
            id: tabs; Layout.fillWidth: true
            function moveTab(step) {
                currentIndex = (currentIndex + count + (mirrored ? -step : step)) % count
                currentItem.forceActiveFocus(Qt.TabFocusReason)
            }
            component AccountingTab: GX.TabButton {
                focusPolicy: checked ? Qt.StrongFocus : Qt.ClickFocus
                Keys.onLeftPressed: event => { if (event.modifiers === Qt.NoModifier) tabs.moveTab(-1); else event.accepted = false }
                Keys.onRightPressed: event => { if (event.modifiers === Qt.NoModifier) tabs.moveTab(1); else event.accepted = false }
            }
            AccountingTab { text: qsTr("会话费用") }
            AccountingTab { text: qsTr("账号余额") }
            AccountingTab { text: qsTr("上下文") }
            onCurrentIndexChanged: {
                if (!root.visible) return
                scroll.toTop()
                if (currentIndex !== 1) root.engine.clearWallet()
            }
        }
        Flickable {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            activeFocusOnTab: true
            clip: true
            contentWidth: width
            contentHeight: pages.implicitHeight
            flickableDirection: Flickable.VerticalFlick
            boundsBehavior: Flickable.StopAtBounds
            Accessible.role: Accessible.Pane
            Accessible.name: tabs.currentItem ? tabs.currentItem.text : ""

            function readAt(y) {
                cancelFlick()
                wheel.scrollTo(y, 0)
            }
            function toTop() { readAt(originY) }
            function revealAction(item) {
                const top = item.mapToItem(contentItem, 0, 0).y
                const bottom = top + Math.min(height, item.height)
                if (top < contentY) readAt(top)
                else if (bottom > contentY + height) readAt(bottom - height)
            }
            GX.WheelScroller { id: wheel; view: scroll }
            ScrollBar.vertical: GX.ScrollBar {
                id: bar
                policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            }
            ColumnLayout {
                id: pages
                x: tabs.mirrored ? bar.implicitWidth : 0
                width: Math.max(0, scroll.width - bar.implicitWidth)
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 10; visible: tabs.currentIndex === 0
                    Line { font.bold: true; text: qsTr("费用记录（估价不等于账单）") }
                    Line { text: qsTr("最近一次上游实报费用：%1").arg(root.amount(root.request.reportedCost)) }
                    Line {
                        text: root.hasFrozenEstimate
                              ? qsTr("最近一次%1：%2").arg(root.estimateKind()).arg(root.amount(root.estimate))
                              : qsTr("费用估价：不可用（未记录完整用量或适用费率）")
                    }
                    Line {
                        visible: root.hasFrozenEstimate
                        text: qsTr("已保存的计价分母：%1 tokens").arg(String(root.estimate.perTokens))
                    }
                    Line {
                        visible: root.hasFrozenEstimate
                        text: qsTr("已保存费率修订：%1").arg(root.estimate.revision)
                    }
                    Line {
                        visible: root.hasFrozenEstimate
                        text: qsTr("输入单价：%1 · 输出单价：%2").arg(root.unitRate(root.rate.input)).arg(root.unitRate(root.rate.output))
                    }
                    Line {
                        visible: root.hasFrozenEstimate && (root.rate.cachedRead !== undefined || root.rate.cachedWrite !== undefined)
                        text: qsTr("缓存读单价：%1 · 缓存写单价：%2").arg(root.unitRate(root.rate.cachedRead)).arg(root.unitRate(root.rate.cachedWrite))
                    }
                    Line {
                        visible: root.hasFrozenEstimate
                        text: qsTr("地区：%1 · 部署范围：%2").arg(root.rate.region || qsTr("未提供")).arg(root.rate.deploymentScope || qsTr("未提供"))
                    }
                    Line {
                        visible: root.hasFrozenEstimate
                        text: qsTr("费率来源：%1").arg(root.rate.source || root.estimate.source || qsTr("未提供"))
                    }

                    Line {
                        visible: root.hasFrozenEstimate
                        text: qsTr("费率证据复核时间：%1").arg(root.evidenceTime(root.rate.reviewedAt))
                    }
                    Line {
                        visible: root.hasFrozenEstimate && root.estimate.at !== undefined
                        text: qsTr("请求时间：%1").arg(root.evidenceTime(root.estimate.at))
                    }
                    Line {
                        visible: root.hasFrozenEstimate && (root.rate.effectiveFrom !== undefined || root.rate.effectiveTo !== undefined)
                        text: qsTr("估价证据覆盖：%1 ≤ 请求时间 < %2").arg(root.evidenceTime(root.rate.effectiveFrom)).arg(root.evidenceTime(root.rate.effectiveTo))
                    }
                    Line { text: qsTr("仅显示最近一次请求在请求时保存的估价快照，不按当前设置重算，也不代表供应商账单；不同币种不折算、不合并。") }
                    Repeater {
                        model: Object.keys(root.reportedTotals)
                        delegate: Line {
                            required property string modelData
                            text: qsTr("会话上游实报合计（%1）：%2").arg(modelData)
                                  .arg(root.amount({amount: root.reportedTotals[modelData], currency: modelData}))
                        }
                    }
                    Line {
                        visible: Object.keys(root.reportedTotals).length === 0
                        text: qsTr("会话上游实报合计：未报告")
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: root.request.cost?.amount !== undefined || root.session?.cost?.amount !== undefined
                        Line { font.bold: true; text: qsTr("宿主记录的费用（未核验供应商账单）") }
                        Line { text: qsTr("最近一次请求费用：%1").arg(root.amount(root.request.cost)) }
                        Line { text: qsTr("会话费用：%1").arg(root.amount(root.session ? root.session.cost : null)) }
                    }
                    GX.MenuSeparator { Layout.fillWidth: true }
                    Line { text: qsTr("余额扩展显示账户余额和会话用量，不估算费用。打开后，点击“查询余额”才会向已配置的余额来源发起查询。") }
                    Line {
                        visible: !root.balancePanel
                        text: qsTr("余额面板暂不可用。请到“社区扩展”查看余额扩展的状态，按需手动启用。")
                    }
                    GX.Button {
                        enabled: !!root.balancePanel && root.engine.connected && !!root.session
                        onActiveFocusChanged: if (activeFocus) scroll.revealAction(this)
                        text: qsTr("查看已启用的余额扩展")
                        Accessible.name: text
                        onClicked: root.openBalancePanel()
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 10; visible: tabs.currentIndex === 1
                    Line { font.bold: true; text: qsTr("主机上登录的 DeepSeek 账号 · 钱包余额") }
                    Line { text: qsTr("点击“查询登录账号余额”后，将使用主机上已有的 DeepSeek 登录授权查询。该账号可能与当前模型使用的账号不同；钱包余额不是请求或会话费用。") }
                    GX.Button {
                        highlighted: true
                        enabled: root.engine.connected && root.wallet.state !== "loading"
                        onActiveFocusChanged: if (activeFocus) scroll.revealAction(this)
                        text: root.wallet.state === "loading" ? qsTr("正在读取钱包…") : qsTr("查询登录账号余额")
                        Accessible.name: text
                        onClicked: if (root.engine.connected && root.wallet.state !== "loading") root.engine.queryWallet()
                    }
                    Line {
                        text: {
                            switch (root.wallet.state) {
                            case "loading": return qsTr("正在等待余额查询结果…")
                            case "signed-out": return qsTr("请先在主机登录 DeepSeek，再查询余额。")
                            case "unavailable": return qsTr("余额查询失败，请重试。")
                            case "ready": return qsTr("钱包快照 · 查询时间：%1").arg(Qt.formatDateTime(new Date(root.wallet.checkedAt), "yyyy-MM-dd HH:mm:ss t"))
                            default: return qsTr("尚未查询余额。点击“查询登录账号余额”后才会查询。")
                            }
                        }
                    }
                    Repeater {
                        model: root.wallet.state === "ready" ? root.wallet.normal : []
                        delegate: Line { required property var modelData; text: qsTr("充值钱包：%1 %2").arg(modelData.balance).arg(modelData.currency) }
                    }
                    Repeater {
                        model: root.wallet.state === "ready" ? root.wallet.bonus : []
                        delegate: Line { required property var modelData; text: qsTr("奖励钱包：%1 %2").arg(modelData.balance).arg(modelData.currency) }
                    }
                    Line {
                        visible: root.wallet.state === "ready" && !(root.wallet.normal || []).length && !(root.wallet.bonus || []).length
                        text: qsTr("未收到余额数据。")
                    }
                    Line { text: qsTr("当前模型账号的余额或 API Key 额度不在此处显示，请向相应服务商查询。") }
                }
                ColumnLayout {
                    Layout.fillWidth: true; visible: tabs.currentIndex === 2
                    Line { visible: text.length > 0; text: root.session?.cwd || ""; Accessible.name: qsTr("主机工作目录：%1").arg(text) }
                    ChatSessionInfo { Layout.fillWidth: true; session: root.session; account: root.engine.account || ({}) }
                }
            }
        }
    }
}
