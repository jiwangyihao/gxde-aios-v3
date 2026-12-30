import QtQuick
import QtQuick.Controls
import QtTest
import Gxde.Desktop

TestCase {
    id: tests
    name: "RemotePanelConsumer"
    when: windowShown
    visible: true
    width: 720
    height: 900
    property var panel: null

    Flickable {
        id: viewport
        anchors.fill: parent
        clip: true
        contentWidth: width
        contentHeight: tests.panel ? tests.panel.height : 0
    }
    Component {
        id: panelComponent
        RemotePanel {
            width: viewport.width
            remote: projectedRemote
            editing: true
        }
    }

    // quicktest.cpp registers the production UI, but no RemoteController factory.
    // These are immutable READ-property snapshots, not a second controller or a
    // protocol parser. Sources: RemoteController.{h,cpp}, RemoteProtocol::hostStatus
    // and tst_remote.cpp's public status/pairing envelopes. No mutation methods
    // are simulated; these tests only operate the real panel's visible controls.
    QtObject {
        id: projectedRemote
        property var snapshot: tests.projection()
        property bool active: true
        signal changed()
        readonly property string actionScope: snapshot.actionScope
        readonly property bool authenticated: snapshot.authenticated
        readonly property bool localManagement: snapshot.localManagement
        readonly property bool available: snapshot.available
        readonly property bool busy: snapshot.busy
        readonly property bool hostConfigured: snapshot.hostConfigured
        readonly property bool devicesReported: snapshot.devicesReported
        readonly property var devices: snapshot.devices
        readonly property bool deviceRevocationAvailable: snapshot.deviceRevocationAvailable
        readonly property var trustedDevices: snapshot.trustedDevices
        readonly property bool canRevokeDevice: snapshot.canRevokeDevice
        readonly property string hostName: snapshot.hostName
        readonly property string hostDeviceId: snapshot.hostDeviceId
        readonly property string serverOrigin: snapshot.serverOrigin
        readonly property string account: snapshot.account
        readonly property string statusText: snapshot.statusText
        readonly property string errorText: snapshot.errorText
        readonly property string notice: snapshot.notice
        readonly property string updatedAt: snapshot.updatedAt
        readonly property bool pairingSupported: snapshot.pairingSupported
        readonly property string pairingState: snapshot.pairingState
        readonly property string pairingStatus: snapshot.pairingStatus
        readonly property string hostFingerprint: snapshot.hostFingerprint
        readonly property string mobileName: snapshot.mobileName
        readonly property string mobileDeviceId: snapshot.mobileDeviceId
        readonly property string mobileFingerprint: snapshot.mobileFingerprint
        readonly property int secondsRemaining: snapshot.secondsRemaining
        readonly property bool hasQr: snapshot.hasQr
        readonly property bool canStartPairing: snapshot.canStartPairing
        readonly property bool canConfirmPairing: snapshot.canConfirmPairing
        readonly property bool canRecoverPairing: snapshot.canRecoverPairing
        readonly property bool canCancelPairing: snapshot.canCancelPairing
        readonly property bool canReconnectHost: snapshot.canReconnectHost
        readonly property bool canSignOut: snapshot.canSignOut
    }

    function immutable(value) {
        if (value !== null && typeof value === "object" && !Object.isFrozen(value)) {
            for (const key of Object.keys(value)) immutable(value[key])
            Object.freeze(value)
        }
        return value
    }
    function projection(overrides) {
        // Authenticated local Host; status.host.connectedClients is an empty array,
        // settings.get supplies this origin, host.pairing.status returns null.
        return immutable(Object.assign({
            actionScope: "7", authenticated: true, localManagement: true,
            available: true, busy: false, hostConfigured: true,
            devicesReported: true, devices: [], hostName: "Workstation",
            deviceRevocationAvailable: false, trustedDevices: [], canRevokeDevice: false,
            hostDeviceId: "host-1", serverOrigin: "https://remote.example", account: "",
            statusText: "Host is online on the Remote service.",
            errorText: "", notice: "", updatedAt: "2026-12-04T12:00:00",
            pairingSupported: true, pairingState: "",
            pairingStatus: "No active pairing. A new code is created only when you request it.",
            hostFingerprint: "", mobileName: "", mobileDeviceId: "", mobileFingerprint: "",
            secondsRemaining: 0, hasQr: false,
            canStartPairing: true, canConfirmPairing: false, canRecoverPairing: false,
            canCancelPairing: false, canReconnectHost: true, canSignOut: true
        }, overrides))
    }
    function unavailableProjection(previous) {
        // unavailable() retains Host metadata but available/devicesReported become
        // false and devices() returns an empty list, not the last authenticated peers.
        return projection(Object.assign({}, previous, {
            available: false, hostConfigured: false, devicesReported: false, devices: [],
            statusText: "Remote control service unavailable; Host online state is unknown.",
            errorText: "The authenticated local Remote control service is unavailable. Ensure ds-harness-remote is enabled in this DSH instance.",
            canStartPairing: false, canConfirmPairing: false, canRecoverPairing: false,
            canCancelPairing: false, canReconnectHost: false, canSignOut: false
        }))
    }
    function claimedProjection(overrides) {
        // A reachable, unexpired claimed HostPairingView, with no prior submission.
        // Claimed views have no QR; the native QR renderer is not a test substitute.
        return projection(Object.assign({
            pairingState: "claimed", secondsRemaining: 120,
            pairingStatus: "The phone has claimed this code. Compare its identity below and enter the eight digits shown on that phone.",
            hostFingerprint: "a".repeat(64), mobileName: "My phone", mobileDeviceId: "phone-1",
            mobileFingerprint: "b".repeat(64), canStartPairing: false,
            canConfirmPairing: true, canCancelPairing: true
        }, overrides))
    }
    function peersProjection() {
        // RemoteProtocol maps connectedClients[].mode to the displayed transport.
        return projection({devices: [
            {deviceId: "phone-1", name: "<b>My phone</b>", platform: "android", transport: "P2P"},
            {deviceId: "phone-2", name: "", platform: "", transport: "Unknown"}
        ]})
    }
    function tr(source) { return qsTranslate("RemotePanel", source) }
    function publish(snapshot) {
        projectedRemote.snapshot = snapshot
        projectedRemote.changed()
    }
    function install(snapshot) {
        publish(snapshot)
        panel = createTemporaryObject(panelComponent, viewport.contentItem)
        verify(panel)
        tryVerify(() => panel.height > 0)
    }
    function cleanup() {
        if (panel) panel.editing = false
        panel = null
        viewport.contentY = 0
    }
    function items(root, predicate) {
        const result = []
        function visit(item) {
            if (!item.visible) return
            if (predicate(item)) result.push(item)
            const children = item.children || []
            for (let i = 0; i < children.length; ++i) visit(children[i])
        }
        visit(root)
        return result
    }
    function text(root, expected) {
        tryVerify(() => items(root, item => item.text === expected).length > 0)
        return items(root, item => item.text === expected)[0]
    }
    function button(root, source) {
        const caption = tr(source)
        const matches = () => items(root, item => item.text === caption && item.clicked !== undefined)
        tryVerify(() => matches().length === 1)
        return matches()[0]
    }
    function settle(window) {
        wait(0)
        if (isPolishScheduled(window)) verify(waitForPolish(window, 2000))
    }
    function readable(item) {
        settle(panel.Window.window)
        const position = item.mapToItem(viewport.contentItem, 0, 0)
        viewport.contentY = Math.max(0, Math.min(position.y - 8, viewport.contentHeight - viewport.height))
        settle(panel.Window.window)
        verify(item.visible && item.width > 0 && item.height > 0)
        const point = item.mapToItem(viewport, 0, 0)
        verify(point.y >= -1 && point.y + item.height <= viewport.height + 1,
               "The control must be reachable in the panel viewport")
    }
    function clickPanelButton(source) {
        const control = button(panel, source)
        readable(control)
        verify(control.enabled)
        mouseClick(control)
    }
    function openedDialog(name) {
        const dialog = findChild(panel, name)
        verify(dialog)
        tryCompare(dialog, "visible", true)
        settle(dialog.contentItem.Window.window)
        return dialog
    }
    function codeField() {
        const field = findChild(panel, "remoteVerificationCode")
        verify(field)
        readable(field)
        return field
    }
    function typeDigits(field, digits) {
        readable(field)
        field.forceActiveFocus()
        for (let i = 0; i < digits.length; ++i) keyClick(Qt.Key_0 + Number(digits[i]))
    }
    function deviceNames() {
        return items(panel, item => item.objectName === "remoteDeviceName")
    }

    function test_deviceStates_data() {
        return [
            {tag: "unavailable", snapshot: unavailableProjection(),
             message: "暂时无法读取设备状态。请稍后刷新。", peers: false},
            // A valid Host status that omits connectedClients is not a reported empty list.
            {tag: "list-not-reported", snapshot: projection({devicesReported: false}),
             message: "该连接未提供设备列表。", peers: false},
            {tag: "reported-empty", snapshot: projection(),
             message: "当前无在线设备。", peers: false},
            {tag: "reported-nonempty", snapshot: peersProjection(),
             message: "当前在线设备：", peers: true}
        ]
    }
    function test_deviceStates(data) {
        install(data.snapshot)
        for (const source of ["暂时无法读取设备状态。请稍后刷新。", "该连接未提供设备列表。",
                              "当前无在线设备。", "当前在线设备："]) {
            compare(items(panel, item => item.text === tr(source)).length, source === data.message ? 1 : 0)
        }
        readable(text(panel, tr(data.message)))
        tryVerify(() => deviceNames().length === (data.peers ? 2 : 0))
        if (data.peers) {
            const names = deviceNames()
            compare(names[0].text, "<b>My phone</b>")
            compare(names[1].text, tr("未命名设备"))
            for (const name of names) {
                readable(name)
                compare(name.textFormat, Text.PlainText)
            }
            for (const detail of [tr("已连接 · %1 · %2\n%3").arg("android").arg("P2P").arg("phone-1"),
                                  tr("已连接 · %1 · %2\n%3").arg(tr("未知平台")).arg(tr("未知传输方式")).arg("phone-2")]) {
                const label = text(panel, detail)
                readable(label)
                compare(label.textFormat, Text.PlainText)
            }
        }
        compare(items(panel, item => item.objectName === "remoteRevokeButton").length, 0)
        if (data.snapshot.available)
            readable(text(panel, tr("当前插件未提供逐设备撤销功能。这里只能查看插件报告的在线设备。")))
        if (!data.snapshot.available)
            readable(text(panel, tr("上次状态：%1（已不是当前状态）").arg(data.snapshot.updatedAt)))
    }

    function trustedProjection(overrides) {
        return projection(Object.assign({
            deviceRevocationAvailable: true, canRevokeDevice: true,
            trustedDevices: [
                {deviceId: "phone-1", name: "Tablet", platform: "android", transport: "P2P",
                 online: true, fingerprint: "a".repeat(64)},
                {deviceId: "phone-2", name: "Tablet", platform: "android", transport: "Unknown",
                 online: false, fingerprint: "b".repeat(64)}
            ]
        }, overrides))
    }
    function test_revokeReviewsOnlyChosenIdentity() {
        install(trustedProjection())
        const actions = () => items(panel, item => item.objectName === "remoteRevokeButton")
        tryVerify(() => actions().length === 2)
        readable(text(panel, tr("离线 · %1\n%2").arg("android").arg("phone-2")))
        const selected = actions()[1]
        readable(selected)
        mouseClick(selected)
        const dialog = openedDialog("remoteRevokeConfirmation")
        const identity = tr("设备名称：") + "Tablet\n" + tr("设备 ID：") + "phone-2\n"
                       + tr("公钥指纹 (SHA-256)：%1").arg("b".repeat(64))
        compare(text(dialog.contentItem, identity).textFormat, Text.PlainText)
        const confirm = button(dialog.buttonBox, "确认")
        verify(confirm.enabled)
        publish(trustedProjection({busy: true, canRevokeDevice: false}))
        tryCompare(confirm, "enabled", false)
        const replacement = Object.assign({}, projectedRemote.trustedDevices[1], {fingerprint: "c".repeat(64)})
        publish(trustedProjection({actionScope: "8", trustedDevices: [replacement]}))
        tryCompare(confirm, "enabled", false)
        verify(text(dialog.contentItem, identity).visible)
        mouseClick(confirm)
        compare(dialog.visible, true)
        panel.editing = false
        tryCompare(dialog, "visible", false)
    }

    function test_rosterLossRemovesPreviousPeers_data() {
        return test_deviceStates_data().filter(row => row.tag === "unavailable" || row.tag === "list-not-reported")
    }
    function test_rosterLossRemovesPreviousPeers(data) {
        install(peersProjection())
        tryVerify(() => deviceNames().length === 2)
        readable(deviceNames()[0])
        publish(data.snapshot)
        tryVerify(() => deviceNames().length === 0)
        readable(text(panel, tr(data.message)))
        compare(items(panel, item => item.text === "<b>My phone</b>").length, 0)
        compare(items(panel, item => item.text === tr("当前无在线设备。")).length, 0)
    }

    function test_pairingRequiresEightLocalDigits() {
        install(claimedProjection())
        readable(text(panel, tr("请在这台电脑上核对手机验证码，再确认配对。")))
        readable(text(panel, tr("配对仅授权一部手机连接此电脑，不会批准 DSH 工具操作。请在手机上使用 DSH Go；切勿将二维码或八位验证码发到聊天、日志或模型。")))
        const field = codeField()
        const confirm = button(panel, "确认绑定设备…")
        verify(field.enabled)
        compare(field.echoMode, TextInput.Password)
        verify(field.inputMethodHints & Qt.ImhSensitiveData)
        compare(confirm.enabled, false)
        field.forceActiveFocus()
        keyClick(Qt.Key_A)
        compare(field.text, "")
        typeDigits(field, "0012345")
        compare(confirm.enabled, false)
        keyClick(Qt.Key_6)
        tryCompare(confirm, "enabled", true)
        keyClick(Qt.Key_9)
        compare(field.text, "00123456")
        verify(field.displayText !== field.text)
        clickPanelButton("确认绑定设备…")
        const dialog = openedDialog("remoteCodeConfirmation")
        // No changed() event follows construction: an already-claimed pairing must
        // still allow reviewing this exact scope, rather than opening disabled consent.
        verify(button(dialog.buttonBox, "确认").enabled)
        const cancel = button(dialog.buttonBox, "取消")
        tryCompare(cancel, "activeFocus", true)
        mouseClick(cancel)
        tryCompare(dialog, "visible", false)
        readable(field)
        compare(field.text, "00123456")
        verify(confirm.enabled)
    }

    function test_staleConsentMustBeRejected_data() {
        return [
            {tag: "start", claimed: false, opener: "生成配对二维码…", dialog: "remoteStartConfirmation"},
            {tag: "confirm", claimed: true, opener: "确认绑定设备…", dialog: "remoteCodeConfirmation"},
            {tag: "cancel-pairing", claimed: true, opener: "拒绝或取消配对", dialog: "remoteCancelConfirmation"},
            {tag: "reconnect", claimed: false, opener: "重新连接此电脑", dialog: "remoteReconnectConfirmation"},
            {tag: "sign-out", claimed: false, opener: "退出远程登录…", dialog: "remoteSignOutConfirmation"}
        ]
    }
    function test_staleConsentMustBeRejected(data) {
        install(data.claimed ? claimedProjection() : projection())
        if (data.claimed) typeDigits(codeField(), "00123456")
        clickPanelButton(data.opener)
        const dialog = openedDialog(data.dialog)
        const confirm = button(dialog.buttonBox, "确认")
        verify(confirm.enabled)
        // A different Host/pairing produces a new numeric actionScope. This is a
        // new projection, not an in-place mutation of the phone the user reviewed.
        publish(projection(Object.assign({}, projectedRemote.snapshot, {
            actionScope: "8", hostDeviceId: "host-2", hostName: "Replacement workstation",
            hostFingerprint: data.claimed ? "c".repeat(64) : "",
            mobileDeviceId: data.claimed ? "phone-2" : "",
            mobileName: data.claimed ? "Replacement phone" : "",
            mobileFingerprint: data.claimed ? "d".repeat(64) : ""
        })))
        tryCompare(confirm, "enabled", false)
        const warning = text(dialog.contentItem, tr("远程连接或配对状态已变化。请点“取消”，核对当前设备后重新发起操作。"))
        verify(warning.width > 0 && warning.height > 0)
        mouseClick(confirm)
        compare(dialog.visible, true)
        const cancel = button(dialog.buttonBox, "取消")
        verify(cancel.enabled)
        mouseClick(cancel)
        tryCompare(dialog, "visible", false)
        if (data.claimed) {
            const field = codeField()
            compare(field.text, "")
            typeDigits(field, "00123456")
        }
        clickPanelButton(data.opener)
        tryCompare(dialog, "visible", true)
        verify(button(dialog.buttonBox, "确认").enabled)
        compare(items(dialog.contentItem, item => item.text === warning.text).length, 0)
        mouseClick(button(dialog.buttonBox, "取消"))
        tryCompare(dialog, "visible", false)
    }

    function test_claimedReadinessLossClearsCode_data() {
        return [
            {tag: "unavailable", snapshot: unavailableProjection(claimedProjection()), recover: false},
            {tag: "deadline-elapsed", snapshot: claimedProjection({
                secondsRemaining: 0, canConfirmPairing: false, canStartPairing: true,
                pairingStatus: "The local pairing deadline has elapsed. The QR and confirmation are disabled; refresh to obtain the service's final state."
            }), recover: false},
            {tag: "submission-recorded", snapshot: claimedProjection({
                canConfirmPairing: false, canRecoverPairing: true,
                pairingStatus: "A verification submission is already recorded. Recover that exact submission; do not enter another code."
            }), recover: true}
        ]
    }
    function test_claimedReadinessLossClearsCode(data) {
        install(claimedProjection())
        const field = codeField()
        typeDigits(field, "00123456")
        verify(button(panel, "确认绑定设备…").enabled)
        publish(data.snapshot)
        tryCompare(field, "text", "")
        compare(field.enabled, false)
        compare(button(panel, "确认绑定设备…").enabled, false)
        const recovery = items(panel, item => item.text === tr("查询原提交结果") && item.clicked !== undefined)
        compare(recovery.length, data.recover ? 1 : 0)
        if (data.recover) {
            readable(recovery[0])
            verify(recovery[0].enabled)
        }
    }

    function test_statusRefreshPreservesUnsubmittedCode() {
        const ready = claimedProjection()
        install(ready)
        const field = codeField()
        typeDigits(field, "00123456")
        publish(claimedProjection({
            busy: true, canConfirmPairing: false, canCancelPairing: false,
            canReconnectHost: false, canSignOut: false
        }))
        tryCompare(field, "enabled", false)
        compare(field.text, "00123456")
        compare(button(panel, "确认绑定设备…").enabled, false)
        publish(ready)
        tryCompare(field, "enabled", true)
        compare(field.text, "00123456")
        verify(button(panel, "确认绑定设备…").enabled)
    }

    function test_pairingUnavailableWithoutLocalCapability_data() {
        return [
            {tag: "unsupported", snapshot: projection({pairingSupported: false, canStartPairing: false}),
             message: "手机配对暂不可用。请刷新远程状态；若仍不可用，请检查 DSH 远程插件是否支持配对。"},
            {tag: "non-local", snapshot: projection({
                localManagement: false, available: false, hostConfigured: false,
                devicesReported: false, hostName: "", hostDeviceId: "", serverOrigin: "", updatedAt: "",
                pairingSupported: false, canStartPairing: false, canReconnectHost: false, canSignOut: false,
                statusText: "Host management is restricted to the authenticated DSH instance on this computer (loopback). A remote DSH connection cannot confirm a Host pairing here."
            }), message: "当前连接不是本机 DSH，无法在这里管理远程设备。请打开“引擎连接”，改用本机 DSH 的启动链接登录。"},
            {tag: "signed-out", snapshot: projection({
                authenticated: false, localManagement: false, available: false, hostConfigured: false,
                devicesReported: false, hostName: "", hostDeviceId: "", serverOrigin: "", updatedAt: "",
                pairingSupported: false, canStartPairing: false, canReconnectHost: false, canSignOut: false,
                statusText: "Sign in to the local DSH instance to manage Remote."
            }), message: "尚未登录本机 DSH。请打开“引擎连接”，使用本机 DSH 的启动链接登录。"}
        ]
    }
    function test_pairingUnavailableWithoutLocalCapability(data) {
        install(data.snapshot)
        const start = button(panel, "生成配对二维码…")
        readable(start)
        compare(start.enabled, false)
        compare(items(panel, item => item.objectName === "remoteVerificationCode").length, 0)
        compare(items(panel, item => item.text === tr("确认绑定设备…") && item.clicked !== undefined).length, 0)
        readable(text(panel, tr(data.message)))
    }
}
