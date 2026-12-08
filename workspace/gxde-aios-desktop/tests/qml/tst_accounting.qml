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
    property var session: ({sessionId: "synthetic-fees", cost: {amount: 1234567890.125, currency: "USD"}})
    readonly property string longAmount: "9876543210".repeat(9) + ".730024"
    function clearWallet() { wallet = {} }
    function queryWallet() {
        ++queries
        wallet = queries === 1 ? {state: "ready", checkedAt: 1,
            normal: [{currency: "USD", balance: longAmount}],
            bonus: Array.from({length: 24}, (_, i) => ({currency: "CNY", balance: "0." + (840001 + i)}))}
            : {state: "unavailable"}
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
                    fixture.session = {sessionId: "priced", requestAccounting: {cost: {amount: 3.5, currency: "EUR"}},
                                       cost: {amount: 9.75, currency: "USD"}}
                    details.open()
                    tryVerify(() => details.active && label(last("3.5 EUR")) && label(total("9.75 USD")))
                    verify(label(qsTr("费用估价：不可用（没有可核验的费率）")))
                    fixture.session = {sessionId: "unsettled", requestAccounting: {cost: {amount: 2.5}}}
                    tryVerify(() => !details.visible)
                    details.open()
                    const unpriced = qsTr("%1（币种未知，不计入合计）").arg("2.5")
                    tryVerify(() => details.active && label(last(unpriced)) && label(total(qsTr("未报告"))))
                    verify(!label(total("9.75 USD")))
                    fixture.session = {sessionId: "zero", cost: {amount: 0, currency: "CNY"}}
                    tryVerify(() => !details.visible)
                    details.open()
                    tryVerify(() => details.active && label(last(qsTr("未报告"))) && label(total("0 CNY")))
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
