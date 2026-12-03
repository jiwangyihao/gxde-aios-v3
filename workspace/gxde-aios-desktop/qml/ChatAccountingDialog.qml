import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import GxdeKit 1.0 as GX

GX.Dialog {
    id: root
    required property var engine
    required property var extensions
    required property var session
    readonly property string ledgerPackage: "gxde-plugin-account-cost"
    readonly property var ledger: {
        if (!visible || !extensions) return null
        for (const plugin of extensions.plugins || []) {
            if (plugin.pkg === ledgerPackage && plugin.native && plugin.state === "ok" &&
                    (plugin.contributes?.panels || []).some(p => p.id === "account-cost" && p.ready && !(p.requires || []).length))
                return plugin
        }
        return null
    }
    readonly property var wallet: visible && tabs.currentIndex === 1 ? engine.wallet : ({})
    readonly property var request: session ? session.requestAccounting || ({}) : ({})
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(660, parent ? parent.width - 24 : 660)
    height: Math.min(480, parent ? parent.height - 24 : 480)
    modal: true
    title: qsTr("费用与余额")
    standardButtons: Dialog.Close

    component Line: GX.Label {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }
    function amount(value) {
        if (!value || typeof value.amount !== "number" || !Number.isFinite(value.amount) || value.amount < 0)
            return qsTr("未报告")
        return value.currency ? String(value.amount) + " " + value.currency
                              : qsTr("%1（币种未知，不计入合计）").arg(String(value.amount))
    }
    function openLedger() {
        if (!ledger || !engine.connected || !session) return
        const id = session.sessionId
        if (!ledger.enabled) extensions.setPluginEnabled(ledgerPackage, true)
        close()
        extensions.activateContribution(ledgerPackage, "panels", "account-cost", id, "")
    }
    onSessionChanged: {
        if (visible) close()
        if (extensions && extensions.panelVisible && extensions.panel.pkg === ledgerPackage &&
                extensions.panel.id === "account-cost" && extensions.panel.sessionId !== (session ? session.sessionId : ""))
            extensions.closePanel()
    }
    onClosed: { engine.clearWallet(); tabs.currentIndex = 0 }
    contentItem: ColumnLayout {
        GX.TabBar {
            id: tabs; Layout.fillWidth: true
            GX.TabButton { text: qsTr("会话费用") }
            GX.TabButton { text: qsTr("账号余额") }
            onCurrentIndexChanged: if (root.visible && currentIndex !== 1) root.engine.clearWallet()
        }
        GX.ScrollView {
            id: scroll; Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; contentWidth: availableWidth
            ColumnLayout {
                width: scroll.availableWidth; spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 10; visible: tabs.currentIndex === 0
                    Line { font.bold: true; text: qsTr("宿主费用记录") }
                    Line { text: qsTr("单请求费用（最近结算）：%1").arg(root.amount(root.request.cost)) }
                    Line { text: qsTr("整会话费用（宿主投影）：%1").arg(root.amount(root.session ? root.session.cost : null)) }
                    Line { text: qsTr("未报告不是免费。Token 数量和上下文窗口都不是金额。") }
                    GX.MenuSeparator { Layout.fillWidth: true }
                    Line { font.bold: true; text: qsTr("费率估价与供应商报告") }
                    Line { text: qsTr("GXDE 会话账本按币种列出已计价请求的小计和未计价请求数。费率估价不是供应商实收，两者不相加。") }
                    Line {
                        visible: !root.ledger
                        text: qsTr("此连接未提供可读的会话费率账本；估价未知。")
                    }
                    GX.Button {
                        enabled: !!root.ledger && root.engine.connected && !!root.session
                        text: root.ledger && !root.ledger.enabled ? qsTr("启用本连接的费用扩展并查看账本") : qsTr("查看当前会话费率账本")
                        Accessible.name: text
                        onClicked: root.openLedger()
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 10; visible: tabs.currentIndex === 1
                    Line { font.bold: true; text: qsTr("DSH 登录的 DeepSeek 账号 · 钱包余额") }
                    Line { text: qsTr("由宿主使用已有登录授权查询。此钱包不一定属于当前模型路由；余额不是本次请求或整个会话的费用。") }
                    GX.PrimaryButton {
                        enabled: root.engine.connected && root.wallet.state !== "loading"
                        text: root.wallet.state === "loading" ? qsTr("正在读取钱包…") : qsTr("查询登录账号余额")
                        Accessible.name: text
                        onClicked: root.engine.queryWallet()
                    }
                    Line {
                        text: {
                            switch (root.wallet.state) {
                            case "loading": return qsTr("等待宿主钱包回执。")
                            case "signed-out": return qsTr("宿主未登录 DeepSeek 账号，余额未知。")
                            case "unavailable": return qsTr("宿主未能提供余额；金额未知，未沿用旧快照。")
                            case "ready": return qsTr("钱包快照 · 查询时间：%1").arg(Qt.formatDateTime(new Date(root.wallet.checkedAt), "yyyy-MM-dd HH:mm:ss t"))
                            default: return qsTr("未查询；打开展示面板不会查询余额。")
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
                        text: qsTr("来源未返回任何币种的钱包余额；不能视为零。")
                    }
                    Line { text: qsTr("当前模型路由账号的余额 / API Key 额度：会话账本不提供；不能用登录钱包或费用小计替代。") }
                }
            }
        }
    }
}
