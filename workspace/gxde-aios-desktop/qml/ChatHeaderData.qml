import QtQml

// Read-only presentation of one host/session and the existing balance extension.
QtObject {
    id: root
    property var engine: null
    property var session: null
    property var extensions: null

    readonly property bool contextKnown: _context.known
    readonly property real contextRatio: _context.ratio
    readonly property string contextText: _context.text
    readonly property string contextSource: _context.source
    readonly property bool balanceKnown: _balance.rows.length > 0
    readonly property string balanceText: _balance.text
    readonly property string balanceSource: _balance.source
    readonly property double balanceCheckedAt: _balance.checkedAt
    readonly property var balanceRows: _balance.rows

    readonly property string _sessionId: session ? session.sessionId : ""
    readonly property bool _active: !!engine && engine.connected && !!session && session.ready && !!extensions
    readonly property var _capacity: _active && session ? session.contextCapacity || ({}) : ({})
    readonly property var _route: _active && session ? session.model || ({}) : ({})
    readonly property var _context: contextFigure(_capacity, _route)
    readonly property var _data: {
        if (!extensions || !_active || !_watchToken) return ({})
        extensions.revision
        return extensions.panelData(_watchToken)
    }
    readonly property var _balance: balanceFigure(_data)
    property bool _initialized: false
    property var _watchHost: null
    property string _watchSession: ""
    property string _watchToken: ""

    function contextFigure(capacity, route) {
        const unknown = {known: false, ratio: 0, text: "—%", source: ""}
        if (!capacity || !Number.isSafeInteger(capacity.window) || capacity.window <= 0
                || !Number.isSafeInteger(capacity.reportedTokens) || capacity.reportedTokens < 0
                || (capacity.windowSource !== "configuration" && capacity.windowSource !== "catalog")
                || !capacity.provider || !capacity.model
                || capacity.provider !== route.provider || capacity.model !== route.model) return unknown
        const fraction = capacity.reportedTokens / capacity.window
        const percent = 100 * fraction
        return {known: true, ratio: Math.min(1, fraction),
            text: percent > 0 && percent < 0.01 ? qsTr("低于 0.01%") : String(Number(percent.toFixed(2))) + "%",
            source: capacity.provider + " / " + capacity.model}
    }
    function balanceFigure(data) {
        const rows = []
        let checkedAt = 0
        for (const source of ["deepseek", "gateway"]) {
            const summary = data && data[source] ? data[source].summary : null
            // This is a queried observation, not a reusable HTTP cache or a local-clock estimate.
            if (!summary || !Number.isSafeInteger(summary.checkedAt) || summary.checkedAt <= 0) continue
            let text
            if (summary.unlimited === true) text = qsTr("不限额")
            else {
                const amounts = summary.remaining
                // QVariantList is a QML sequence, not necessarily a JavaScript Array.
                if (!amounts || !Number.isSafeInteger(amounts.length) || amounts.length === 0) continue
                const values = []
                let valid = true
                for (let i = 0; i < amounts.length; ++i) {
                    const money = amounts[i]
                    if (!money || typeof money.amount !== "number" || !Number.isFinite(money.amount)
                            || typeof money.currency !== "string" || money.currency.length === 0) {
                        valid = false
                        break
                    }
                    values.push(String(money.amount) + " " + money.currency)
                }
                if (!valid) continue
                text = values.join(" · ")
            }
            const label = source === "deepseek" ? qsTr("DeepSeek API Key") : qsTr("中转令牌")
            rows.push({source: source, label: label, text: text, checkedAt: summary.checkedAt})
            checkedAt = checkedAt ? Math.min(checkedAt, summary.checkedAt) : summary.checkedAt
        }
        return {rows: rows, checkedAt: checkedAt,
            source: rows.map(row => row.label).join(" · "),
            text: rows.length ? rows.map(row => (rows.length > 1 ? row.label + " " : "") + row.text).join(" · ") : "—"}
    }
    function retireWatch() {
        if (_watchHost && _watchToken) _watchHost.unwatchPanelData(_watchToken)
        _watchHost = null
        _watchToken = ""
        _watchSession = ""
    }
    function watch() {
        if (!_initialized) return
        const host = extensions
        const id = session ? session.sessionId : ""
        const ready = host && engine && engine.connected && session && session.ready
        if (ready && _watchHost === host && _watchSession === id && _watchToken) return
        retireWatch()
        if (!ready || !id) return
        _watchHost = host
        _watchSession = id
        _watchToken = host.watchPanelData("gxde-plugin-balance", "balance", id, "")
    }
    function openBalanceDetails() {
        if (extensions && engine && engine.connected && session && session.ready && session.sessionId)
            extensions.activateContribution("gxde-plugin-balance", "panels", "balance", session.sessionId, "")
    }
    on_ActiveChanged: watch()
    on_SessionIdChanged: watch()
    onExtensionsChanged: watch()
    Component.onCompleted: { _initialized = true; watch() }
    Component.onDestruction: retireWatch()
}
