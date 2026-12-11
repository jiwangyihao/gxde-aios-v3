import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Gxde 1.0 as GX
import QtTest
import Gxde.Desktop 1.0 as App

Item {
    id: fixture
    width: 420
    height: 360
    property int queries: 0
    property var wallet: ({})
    property bool connected: true
    readonly property var plugins: []
    property var session: testSession({sessionId: "synthetic-fees", cost: {amount: 1234567890.125, currency: "USD"}})
    readonly property string longAmount: "9876543210".repeat(9) + ".730024"
    function testSession(values) {
        return Object.assign({ready: true, availableModels: [], permissions: {}, context: {}, contextCapacity: {}, model: {}, usage: {}}, values)
    }
    function clearWallet() { wallet = {} }
    function queryWallet() {
        ++queries
        wallet = queries === 1 ? {state: "ready", checkedAt: 1,
            normal: [{currency: "USD", balance: longAmount}],
            bonus: Array.from({length: 24}, (_, i) => ({currency: "CNY", balance: "0." + (840001 + i)}))}
            : {state: "unavailable"}
    }
    QtObject {
        id: regional
        readonly property string sessionId: "synthetic-regional"
        readonly property bool ready: true
        property var requestAccounting: ({})
        property var reportedTotals: ({})
        property var cost: ({})
        readonly property var availableModels: []
        readonly property var permissions: ({})
        readonly property var context: ({})
        readonly property var contextCapacity: ({})
        readonly property var model: ({})
        readonly property var usage: ({})
    }
    GX.Button {
        id: opener
        text: "Fixture opener"
        onClicked: details.open()
    }
    App.ChatAccountingDialog {
        id: details
        transientParent: fixture.Window.window
        engine: fixture
        extensions: fixture
        session: fixture.session
        frameWidth: 310
        frameHeight: 290
        TestCase {
            name: "AccountingDetailNavigation"
            when: windowShown

            function findIn(item, predicate) {
                if (predicate(item)) return item
                for (const child of item.children) {
                    const found = findIn(child, predicate)
                    if (found) return found
                }
                return null
            }
            function label(text) {
                return findIn(details.contentItem, item => item.visible && item instanceof GX.Label && item.text === text)
            }
            function tabWith(text) {
                return findIn(details.contentItem, item => item instanceof GX.TabButton && item.text === text)
            }
            function inViewport(item, viewport) {
                const p = item.mapToItem(viewport, 0, 0)
                return p.x >= -1 && p.y >= -1 && p.x + item.width <= viewport.width + 1
                        && p.y + item.height <= viewport.height + 1
            }
            function test_requestAndSessionAmountsStaySeparate() {
                const original = fixture.session
                const queriesBefore = fixture.queries
                const last = value => qsTr("最近一次请求费用：%1").arg(value)
                const total = value => qsTr("会话费用：%1").arg(value)
                try {
                    fixture.session = fixture.testSession({sessionId: "priced", requestAccounting: {cost: {amount: 3.5, currency: "EUR"}},
                                                          cost: {amount: 9.75, currency: "USD"}})
                    details.open()
                    tryVerify(() => details.active && label(last("3.5 EUR")) && label(total("9.75 USD")))
                    verify(label(qsTr("费用估价：不可用（未记录完整用量或适用费率）")))
                    fixture.session = fixture.testSession({sessionId: "unsettled", requestAccounting: {cost: {amount: 2.5}}})
                    tryVerify(() => !details.visible)
                    details.open()
                    const unpriced = qsTr("%1（币种未知，不计入合计）").arg("2.5")
                    tryVerify(() => details.active && label(last(unpriced)) && label(total(qsTr("未报告"))))
                    verify(!label(total("9.75 USD")))
                    fixture.session = fixture.testSession({sessionId: "zero", cost: {amount: 0, currency: "CNY"}})
                    tryVerify(() => !details.visible)
                    details.open()
                    tryVerify(() => details.active && label(last(qsTr("未报告"))) && label(total("0 CNY")))
                    compare(fixture.queries, queriesBefore)
                } finally {
                    details.close()
                    fixture.session = original
                }
            }

            function test_frozenRegionalRatesAndUnknown() {
                const original = fixture.session, queriesBefore = fixture.queries
                // Arbitrary fixture rates, not vendor tariffs.
                const cnSource = "https://rates.invalid/<b>cn</b>"
                const cnRate = {currency: "CNY", perTokens: 1000, input: 3, output: 9, cachedRead: 0,
                    source: cnSource, revision: "fixture-cn", origin: "https://cn.invalid", region: "cn", deploymentScope: "regional",
                    reviewedAt: 1792696279889, effectiveFrom: 1792696279000, effectiveTo: 1792696290000}
                const intlRate = Object.assign({}, cnRate, {currency: "USD", perTokens: 1000000, input: 7, output: 11,
                    source: "https://rates.invalid/intl", origin: "https://intl.invalid", region: "intl", revision: "fixture-intl"})
                const request = (rate, amount) => ({provider: "synthetic", model: "same-model", usage: {inputTokens: 0, outputTokens: 0},
                    estimatedCost: {amount: amount, currency: rate.currency, source: rate.source, perTokens: rate.perTokens,
                        revision: rate.revision, at: 1792696280000, rate: rate}})
                const quoted = (kind, amount) => qsTr("最近一次%1：%2").arg(kind).arg(amount)
                const input = (a, b) => qsTr("输入单价：%1 · 输出单价：%2").arg(a).arg(b)
                try {
                    regional.requestAccounting = Object.assign(request(cnRate, 0), {reportedCost: {amount: 0, currency: "CNY", source: "upstream"}})
                    regional.reportedTotals = {CNY: 0, USD: 0.75, EUR: null}
                    fixture.session = regional
                    details.open()
                    tryVerify(() => details.active && label(quoted(qsTr("公开参考费率估价"), "0 CNY")))
                    verify(label(qsTr("最近一次上游实报费用：%1").arg("0 CNY")))
                    verify(label(qsTr("已保存的计价分母：%1 tokens").arg("1000")))
                    verify(label(qsTr("已保存费率修订：%1").arg("fixture-cn")))
                    verify(label(input("3 CNY / 1000 tokens", "9 CNY / 1000 tokens")))
                    const source = label(qsTr("费率来源：%1").arg(cnSource))
                    verify(source)
                    compare(source.textFormat, Text.PlainText)
                    verify(label(qsTr("地区：%1 · 部署范围：%2").arg("cn").arg("regional")))
                    verify(label(qsTr("费率证据复核时间：%1").arg("2026-10-22T19:11:19.889Z")))
                    verify(label(qsTr("会话上游实报合计（%1）：%2").arg("CNY").arg("0 CNY")))
                    verify(label(qsTr("会话上游实报合计（%1）：%2").arg("USD").arg("0.75 USD")))
                    verify(label(qsTr("会话上游实报合计（%1）：%2").arg("EUR").arg(qsTr("未报告"))))
                    regional.requestAccounting = request(intlRate, 0.25)
                    tryVerify(() => label(quoted(qsTr("公开参考费率估价"), "0.25 USD")))
                    verify(label(qsTr("已保存的计价分母：%1 tokens").arg("1000000")))
                    verify(label(input("7 USD / 1000000 tokens", "11 USD / 1000000 tokens")))
                    verify(!label(input("3 CNY / 1000 tokens", "9 CNY / 1000 tokens")))
                    verify(label(qsTr("最近一次上游实报费用：%1").arg(qsTr("未报告"))))
                    const customRate = Object.assign({}, intlRate, {source: "custom:synthetic"})
                    regional.requestAccounting = request(customRate, 0.125)
                    tryVerify(() => label(quoted(qsTr("用户自定费率估价"), "0.125 USD")))
                    // Even an otherwise accepted unit cannot make a malformed frozen quote usable.
                    for (const invalid of [{input: -1}, {output: "11"}, {cachedRead: NaN}, {cachedWrite: -1}]) {
                        regional.requestAccounting = request(Object.assign({}, customRate, {currency: "XXX"}, invalid), 0.125)
                        tryVerify(() => label(qsTr("费用估价：不可用（未记录完整用量或适用费率）")))
                        verify(!label(qsTr("已保存的计价分母：%1 tokens").arg("1000000")))
                    }
                    for (const usage of [{}, {outputTokens: 17}]) {
                        regional.requestAccounting = {usage: usage}
                        tryVerify(() => label(qsTr("费用估价：不可用（未记录完整用量或适用费率）")))
                        verify(!label(input("7 USD / 1000000 tokens", "11 USD / 1000000 tokens")))
                        verify(!label(qsTr("地区：%1 · 部署范围：%2").arg("intl").arg("regional")))
                        verify(label(qsTr("仅显示最近一次请求在请求时保存的估价快照，不按当前设置重算，也不代表供应商账单；不同币种不折算、不合并。")))
                    }
                    compare(fixture.queries, queriesBefore)
                } finally {
                    details.close()
                    fixture.session = original
                }
            }

            function test_longWalletAndRefusal() {
                opener.forceActiveFocus(Qt.TabFocusReason)
                details.open()
                tryVerify(() => details.active)
                const fees = tabWith(qsTr("会话费用")), balance = tabWith(qsTr("账号余额"))
                verify(fees && balance)
                tryVerify(() => fees.activeFocus && fees.checked)
                compare(fixture.queries, 0)
                verify(label(qsTr("会话费用：%1").arg("1234567890.125 USD")))
                keyClick(Qt.Key_Right)
                tryVerify(() => balance.activeFocus && balance.checked)
                compare(fixture.queries, 0)
                const viewport = findIn(details.contentItem, item => item instanceof Flickable && item.activeFocusOnTab && item.clip && item.flickableDirection === Flickable.VerticalFlick)
                verify(viewport)
                const query = findIn(details.contentItem, item => item instanceof GX.Button && item.text === qsTr("查询登录账号余额"))
                verify(query)
                for (let i = 0; i < 8 && !query.activeFocus; ++i) keyClick(Qt.Key_Tab)
                verify(query.activeFocus && inViewport(query, viewport))
                keyClick(Qt.Key_Space)
                tryCompare(fixture, "queries", 1)
                const amount = label(qsTr("充值钱包：%1 %2").arg(fixture.longAmount).arg("USD"))
                verify(amount)
                tryVerify(() => amount.lineCount > 1 && !amount.truncated && amount.paintedWidth <= amount.width + 1)
                const tail = label(qsTr("奖励钱包：%1 %2").arg("0.840024").arg("CNY"))
                verify(tail)
                keyClick(Qt.Key_Home)
                tryVerify(() => viewport.atYBeginning)
                keyClick(Qt.Key_PageDown)
                tryVerify(() => viewport.contentY > viewport.originY && !viewport.atYEnd)
                keyClick(Qt.Key_PageUp)
                tryVerify(() => viewport.atYBeginning)
                keyClick(Qt.Key_End)
                tryVerify(() => viewport.atYEnd)
                verify(inViewport(tail, viewport))
                keyClick(Qt.Key_Home)
                tryVerify(() => viewport.atYBeginning)
                keyClick(Qt.Key_Space)
                tryCompare(fixture, "queries", 2)
                tryVerify(() => label(qsTr("余额查询失败，请重试。")) !== null)
                verify(!label(qsTr("充值钱包：%1 %2").arg(fixture.longAmount).arg("USD")))
                balance.forceActiveFocus(Qt.BacktabFocusReason)
                keyClick(Qt.Key_Left)
                tryVerify(() => fees.activeFocus && fees.checked && viewport.atYBeginning)
                compare(fixture.queries, 2)
                keyClick(Qt.Key_Escape)
                tryVerify(() => !details.visible && opener.activeFocus)
                compare(fixture.queries, 2)
            }
        }
    }
}
