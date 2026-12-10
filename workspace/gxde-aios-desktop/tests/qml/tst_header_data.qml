import QtQuick
import QtTest
import "../../qml" as App

TestCase {
    id: test
    name: "ChatHeaderFigures"
    readonly property var hostEngine: engine
    readonly property var hostSession: session
    readonly property var extensionHost: extensions
    QtObject {
        id: engine
        property bool connected: true
    }
    QtObject {
        id: session
        property string sessionId: "session-a"
        property bool ready: true
        property var model: ({provider: "provider-a", model: "model-a"})
        property var contextCapacity: ({})
    }
    QtObject {
        id: nativeAmounts
        property list<QtObject> rows: [
            QtObject { property real amount: 4.75; property string currency: "EUR" }
        ]
    }
    QtObject {
        id: extensions
        property int revision: 0
        property int serial: 0
        property int opens: 0
        property var documents: ({})
        property var watches: ({})
        function watchPanelData(pkg, id, sessionId, messageId) {
            const token = String(++serial)
            watches[token] = sessionId
            return token
        }
        function panelData(token) { return documents[watches[token]] || ({}) }
        function unwatchPanelData(token) { delete watches[token] }
        function activateContribution(pkg, surface, id, sessionId, messageId) { ++opens }
    }
    App.ChatHeaderData {
        id: header
        engine: test.hostEngine
        session: test.hostSession
        extensions: test.extensionHost
    }
    function publish(data, id) {
        const documents = Object.assign({}, extensions.documents)
        documents[id || session.sessionId] = data
        extensions.documents = documents
        ++extensions.revision
    }
    function summary(amounts) {
        const now = Date.now()
        return {remaining: amounts, checkedAt: now}
    }
    function initTestCase() {
        failOnWarning(/TypeError: Cannot read property '[^']+' of null/)
    }
    function init() {
        header.extensions = null
        extensions.documents = ({})
        extensions.watches = ({})
        extensions.opens = 0
        engine.connected = true
        session.sessionId = "session-a"
        session.ready = true
        session.model = ({provider: "provider-a", model: "model-a"})
        session.contextCapacity = ({})
        header.extensions = extensions
    }
    function test_unknownAndReportedZeroAreDifferent() {
        compare(header.contextKnown, false)
        compare(header.contextText, "—%")
        compare(header.balanceKnown, false)
        compare(header.balanceText, "—")
        session.contextCapacity = {provider: "provider-a", model: "model-a", window: 2000,
            windowSource: "configuration", reportedTokens: 0}
        compare(header.contextKnown, true)
        compare(header.contextText, "0%")
        publish({gateway: {summary: summary([{amount: 0, currency: "EUR"}])}})
        tryCompare(header, "balanceText", "0 EUR")
        compare(header.balanceKnown, true)
        compare(extensions.opens, 0)
    }
    function test_nativeQtSequenceKeepsTheReportedBalance() {
        publish({gateway: {summary: summary(nativeAmounts.rows)}})
        tryCompare(header, "balanceText", "4.75 EUR")
        compare(header.balanceKnown, true)
    }
    function test_lastReportedInputAndRouteCannotBorrowProjectedCapacity() {
        session.contextCapacity = {provider: "provider-a", model: "model-a", window: 2000,
            windowSource: "configuration", reportedTokens: 150, projectedTokens: 1700}
        compare(header.contextText, "7.5%")
        compare(header.contextRatio, 0.075)
        session.model = {provider: "provider-b", model: "model-a"}
        compare(header.contextKnown, false)
        compare(header.contextText, "—%")
        session.model = {provider: "provider-a", model: "model-a"}
        session.contextCapacity = {provider: "provider-a", model: "model-a", window: 2000,
            windowSource: "adapter-default", reportedTokens: 150}
        compare(header.contextKnown, false)
        session.contextCapacity = {provider: "provider-a", model: "model-a", window: 2000,
            windowSource: "catalog", reportedTokens: 2500}
        compare(header.contextText, "125%")
        compare(header.contextRatio, 1)
    }
    function test_unitsAndSourcesAreNotAddedOrGuessed() {
        publish({deepseek: {summary: summary([{amount: 3.75, currency: "CNY"}, {amount: 1.5, currency: "USD"}])},
                 gateway: {summary: summary([{amount: 12, currency: "credits"}])}})
        tryCompare(header, "balanceKnown", true)
        compare(header.balanceRows[0].text, "3.75 CNY · 1.5 USD")
        compare(header.balanceRows[1].text, "12 credits")
        verify(header.balanceText.indexOf("DeepSeek API Key") >= 0)
        verify(header.balanceText.indexOf(qsTr("中转令牌")) >= 0)
        publish({gateway: {summary: summary([{amount: 8, currency: null}])}})
        tryCompare(header, "balanceText", "—")
        publish({gateway: {value: "123.5 USD", caption: "Legacy text is not a monetary contract"}})
        compare(header.balanceKnown, false)
    }
    function test_reportedTimestampAndFailureDoNotGuessBalance() {
        const observation = summary([{amount: 6.25, currency: "USD"}])
        observation.checkedAt = Date.now() + 60000 // The remote clock need not equal this client clock.
        publish({gateway: {summary: observation}})
        tryCompare(header, "balanceText", "6.25 USD")
        compare(header.balanceCheckedAt, observation.checkedAt)
        publish({gateway: {value: "查询失败"}})
        tryCompare(header, "balanceKnown", false)
        compare(header.balanceText, "—")
    }
    function test_sessionAndConnectionRetireDisplayedData() {
        publish({gateway: {summary: summary([{amount: 5, currency: "USD"}])}})
        tryCompare(header, "balanceText", "5 USD")
        session.sessionId = "session-b"
        tryCompare(header, "balanceText", "—")
        publish({gateway: {summary: summary([{amount: 99, currency: "CNY"}])}}, "session-a")
        compare(header.balanceText, "—")
        publish({gateway: {summary: summary([{amount: 2, currency: "EUR"}])}})
        tryCompare(header, "balanceText", "2 EUR")
        engine.connected = false
        tryCompare(header, "balanceText", "—")
        compare(extensions.opens, 0)
        header.openBalanceDetails()
        compare(extensions.opens, 0)
        engine.connected = true
        header.openBalanceDetails()
        compare(extensions.opens, 1)
    }
}
