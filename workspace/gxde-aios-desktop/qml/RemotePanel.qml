import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

Item {
    id: root
    required property var remote
    required property bool editing
    property bool initialized: false
    implicitHeight: contents.implicitHeight

    function updateEditing() {
        if (!initialized) return
        remote.active = editing
        if (!editing) {
            verificationCode.clear()
            startConfirmation.close()
            codeConfirmation.close()
            cancelConfirmation.close()
            reconnectConfirmation.close()
            signOutConfirmation.close()
            revokeConfirmation.close()
        }
    }
    Component.onCompleted: {
        verificationCode.consentScope = remote.actionScope
        initialized = true
        updateEditing()
    }
    onEditingChanged: updateEditing()
    Component.onDestruction: remote.active = false

    Connections {
        target: root.Window.window
        function onVisibleChanged() {
            if (!root.Window.window.visible) {
                verificationCode.clear()
                revokeConfirmation.close()
            }
        }
    }

    Connections {
        target: root.remote
        function onChanged() {
            if (verificationCode.consentScope !== root.remote.actionScope
                    || root.remote.pairingState !== "claimed"
                    || (!root.remote.canConfirmPairing && !root.remote.busy))
                verificationCode.clear()
            verificationCode.consentScope = root.remote.actionScope
        }
    }

    // Keep the field label above the frame instead of erasing a segment of its top border.
    component FieldGroup: GX.GroupBox {
        id: group
        background: Item {
            Rectangle {
                anchors.fill: parent
                anchors.topMargin: group.titleHeight + group.spacing / 2
                radius: Metrics.radiusS
                color: GX.GxdePalette.dialogBackground
                border.color: GX.GxdePalette.frameBorder
            }
        }
    }

    ColumnLayout {
        id: contents
        width: root.width
        spacing: Metrics.spaceL

        RowLayout {
            Layout.fillWidth: true
            GX.Label {
                Layout.fillWidth: true
                text: qsTr("管理此电脑上的远程连接与手机配对")
                wrapMode: Text.WordWrap
            }
            GX.BusyIndicator {
                running: root.remote.busy
                visible: running
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
                Accessible.name: qsTr("正在更新远程状态")
            }
            GX.Button {
                text: qsTr("刷新")
                enabled: root.editing && root.remote.authenticated && root.remote.localManagement && !root.remote.busy
                onClicked: root.remote.refresh()
            }
        }

        SurfaceCard {
            Layout.fillWidth: true
            visible: root.remote.errorText.length > 0
            ColumnLayout {
                anchors.fill: parent
                GX.Label {
                    Layout.fillWidth: true
                    text: root.remote.errorText
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    Accessible.role: Accessible.AlertMessage
                }
                GX.Button {
                    text: qsTr("关闭提示")
                    onClicked: root.remote.clearError()
                }
            }
        }

        GX.Label {
            Layout.fillWidth: true
            visible: root.remote.notice.length > 0
            text: root.remote.notice
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
        }

        FieldGroup {
            title: qsTr("此电脑")
            Layout.fillWidth: true
            ColumnLayout {
                anchors.fill: parent
                spacing: 10
                GX.Label {
                    Layout.fillWidth: true
                    text: root.remote.statusText
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    font.bold: true
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.hostName.length > 0
                    text: qsTr("电脑：%1").arg(root.remote.hostName)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.hostDeviceId.length > 0
                    text: qsTr("宿主设备：%1").arg(root.remote.hostDeviceId)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.serverOrigin.length > 0
                    text: qsTr("远程服务：%1").arg(root.remote.serverOrigin)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.account.length > 0
                    text: qsTr("远程账户：%1").arg(root.remote.account)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.updatedAt.length > 0
                    text: root.remote.available
                          ? qsTr("状态接收时间：%1").arg(root.remote.updatedAt)
                          : qsTr("上次状态：%1（已不是当前状态）").arg(root.remote.updatedAt)
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: Metrics.spaceM
                    GX.Button {
                        id: reconnectButton
                        text: qsTr("重新连接此电脑")
                        enabled: root.remote.canReconnectHost
                        onClicked: reconnectConfirmation.openFrom(reconnectButton, root.remote.actionScope)
                    }
                    GX.Button {
                        id: signOutButton
                        text: qsTr("退出远程登录…")
                        enabled: root.remote.canSignOut
                        onClicked: signOutConfirmation.openFrom(signOutButton, root.remote.actionScope)
                    }
                }
            }
        }

        FieldGroup {
            title: qsTr("配对手机")
            Layout.fillWidth: true
            ColumnLayout {
                anchors.fill: parent
                spacing: Metrics.spaceL
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("配对仅授权一部手机连接此电脑，不会批准 DSH 工具操作。请在手机上使用 DSH Go；切勿将二维码或八位验证码发到聊天、日志或模型。")
                    wrapMode: Text.WordWrap
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.available && root.remote.hostConfigured && !root.remote.pairingSupported
                    text: qsTr("手机配对暂不可用。请刷新远程状态；若仍不可用，请检查 DSH 远程插件是否支持配对。")
                    wrapMode: Text.WordWrap
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: root.remote.pairingStatus
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                }
                GX.Button {
                    id: startPairingButton
                    highlighted: true
                    text: qsTr("生成配对二维码…")
                    enabled: root.remote.canStartPairing
                    onClicked: startConfirmation.openFrom(startPairingButton, root.remote.actionScope)
                }
                RemoteQrCode {
                    remote: root.remote.hasQr ? root.remote : null
                    visible: root.remote.hasQr
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: Math.max(0, Math.min(320, root.width - 40))
                    Layout.preferredHeight: Layout.preferredWidth
                    Accessible.role: Accessible.Graphic
                    Accessible.name: qsTr("私密且限时有效的手机配对二维码")
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.secondsRemaining > 0
                    text: qsTr("将在 %1 秒后过期").arg(root.remote.secondsRemaining)
                    wrapMode: Text.WordWrap
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.hostFingerprint.length > 0
                    text: qsTr("请与手机核对此电脑的指纹：\n%1").arg(root.remote.hostFingerprint)
                    textFormat: Text.PlainText
                    font.family: "monospace"
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.mobileDeviceId.length > 0
                    text: qsTr("请求配对的手机：%1\n设备：%2\n指纹：%3")
                          .arg(root.remote.mobileName || qsTr("未命名手机"))
                          .arg(root.remote.mobileDeviceId)
                          .arg(root.remote.mobileFingerprint)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.TextField {
                    id: verificationCode
                    background: SettingsFieldBackground { editor: verificationCode }
                    objectName: "remoteVerificationCode"
                    property string consentScope: ""
                    Layout.fillWidth: true
                    Layout.maximumWidth: 320
                    visible: root.remote.pairingState === "claimed"
                    enabled: root.editing && root.remote.canConfirmPairing
                    placeholderText: qsTr("手机上显示的八位验证码")
                    echoMode: TextInput.Password
                    maximumLength: 8
                    selectByMouse: false
                    inputMethodHints: Qt.ImhDigitsOnly | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
                    validator: RegularExpressionValidator { regularExpression: /^[0-9]{8}$/ }
                    Accessible.name: qsTr("手机验证码")
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: Metrics.spaceM
                    GX.Button {
                        id: confirmPairingButton
                        highlighted: true
                        text: qsTr("确认绑定设备…")
                        visible: root.remote.pairingState === "claimed"
                        enabled: root.remote.canConfirmPairing && verificationCode.acceptableInput
                        onClicked: codeConfirmation.openFrom(confirmPairingButton, verificationCode.consentScope)
                    }
                    GX.Button {
                        text: qsTr("查询原提交结果")
                        visible: root.remote.canRecoverPairing
                        enabled: root.remote.canRecoverPairing
                        onClicked: root.remote.recoverPairing(root.remote.actionScope)
                    }
                    GX.Button {
                        id: cancelPairingButton
                        text: qsTr("拒绝或取消配对")
                        visible: ["created", "claimed", "approved"].indexOf(root.remote.pairingState) >= 0
                        enabled: root.remote.canCancelPairing
                        onClicked: cancelConfirmation.openFrom(cancelPairingButton, root.remote.actionScope)
                    }
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("请在这台电脑上核对手机验证码，再确认配对。")
                    wrapMode: Text.WordWrap
                    font.pixelSize: Metrics.smallSize
                }
            }
        }

        FieldGroup {
            title: root.remote.deviceRevocationAvailable ? qsTr("受信任设备") : qsTr("已认证的在线设备")
            Layout.fillWidth: true
            ColumnLayout {
                anchors.fill: parent
                spacing: Metrics.spaceL
                GX.Label {
                    Layout.fillWidth: true
                    text: !root.remote.authenticated
                          ? qsTr("尚未登录本机 DSH。请打开“引擎连接”，使用本机 DSH 的启动链接登录。")
                          : !root.remote.localManagement
                            ? qsTr("当前连接不是本机 DSH，无法在这里管理远程设备。请打开“引擎连接”，改用本机 DSH 的启动链接登录。")
                            : !root.remote.available
                              ? qsTr("暂时无法读取设备状态。请稍后刷新。")
                              : root.remote.deviceRevocationAvailable
                                ? (root.remote.trustedDevices.length === 0 ? qsTr("当前主机没有受信任设备。")
                                                                         : qsTr("当前主机信任以下设备，包括离线设备。"))
                              : !root.remote.devicesReported
                                ? qsTr("该连接未提供设备列表。")
                                : root.remote.devices.length === 0
                                  ? qsTr("当前无在线设备。")
                                  : qsTr("当前在线设备：")
                    wrapMode: Text.WordWrap
                }
                Repeater {
                    model: root.remote.deviceRevocationAvailable ? root.remote.trustedDevices : root.remote.devices
                    delegate: SurfaceCard {
                        required property var modelData
                        Layout.fillWidth: true
                        ColumnLayout {
                            anchors.fill: parent
                            GX.Label {
                                objectName: "remoteDeviceName"
                                Layout.fillWidth: true
                                text: modelData.name || qsTr("未命名设备")
                                textFormat: Text.PlainText
                                font.bold: true
                                wrapMode: Text.WordWrap
                            }
                            GX.Label {
                                Layout.fillWidth: true
                                text: root.remote.deviceRevocationAvailable && !modelData.online
                                      ? qsTr("离线 · %1\n%2").arg(modelData.platform || qsTr("未知平台")).arg(modelData.deviceId)
                                      : qsTr("已连接 · %1 · %2\n%3")
                                      .arg(modelData.platform || qsTr("未知平台"))
                                      .arg(modelData.transport === "Unknown" ? qsTr("未知传输方式") : modelData.transport).arg(modelData.deviceId)
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                            GX.Label {
                                Layout.fillWidth: true
                                visible: root.remote.deviceRevocationAvailable
                                text: qsTr("公钥指纹 (SHA-256)：%1").arg(modelData.fingerprint || "")
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                            GX.Button {
                                id: revokeButton
                                objectName: "remoteRevokeButton"
                                text: qsTr("撤销授权…")
                                Accessible.name: qsTr("撤销授权：") + (modelData.name || qsTr("未命名设备")) + " · " + modelData.deviceId
                                visible: root.remote.deviceRevocationAvailable
                                enabled: root.editing && root.remote.canRevokeDevice
                                onClicked: {
                                    revokeConfirmation.deviceName = modelData.name || qsTr("未命名设备")
                                    revokeConfirmation.deviceId = modelData.deviceId
                                    revokeConfirmation.fingerprint = modelData.fingerprint
                                    revokeConfirmation.openFrom(revokeButton, root.remote.actionScope)
                                }
                            }
                        }
                    }
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.available
                    text: root.remote.deviceRevocationAvailable
                          ? qsTr("断开连接不会撤销授权。撤销仅影响所选设备对此主机的访问。")
                          : qsTr("当前插件未提供逐设备撤销功能。这里只能查看插件报告的在线设备。")
                    wrapMode: Text.WordWrap
                }
            }
        }

        FieldGroup {
            title: qsTr("DSH 工具操作审批")
            Layout.fillWidth: true
            ColumnLayout {
                anchors.fill: parent
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("请回到聊天，在对应的 DSH 会话中查看并批准或拒绝工具操作。手机配对不会批准工具、授予永久工具权限、回答问题或接管桌面会话。")
                    wrapMode: Text.WordWrap
                }
                GX.Button {
                    text: qsTr("刷新 DSH 会话状态")
                    enabled: root.editing && root.remote.authenticated
                    onClicked: root.remote.refreshSessionState()
                }
            }
        }
    }

    component ConsentDialog: GX.GXDialog {
        id: consent
        property string consentScope: ""
        property bool actionReady: false
        property var submitAction
        property Item opener: null
        transientParent: root.Window.window
        frameWidth: Math.max(320, Math.min(520, transientParent.width - 48))
        closeButtonVisible: true

        function openFrom(anchor, scope) {
            opener = anchor
            consentScope = scope
            open()
        }
        onOpened: cancelButton.forceActiveFocus(Qt.PopupFocusReason)
        onClosed: {
            const anchor = opener
            opener = null
            consentScope = ""
            if (root.editing && anchor && anchor.visible && anchor.enabled) {
                root.Window.window.requestActivate()
                anchor.forceActiveFocus(Qt.BacktabFocusReason)
            }
        }
        buttonBox.contentData: [
            GX.Button {
                id: cancelButton
                text: qsTr("取消")
                DialogButtonBox.buttonRole: DialogButtonBox.RejectRole
            },
            GX.Button {
                highlighted: true
                text: root.remote.busy ? qsTr("正在更新状态…") : qsTr("确认")
                enabled: root.editing && consent.actionReady && consent.consentScope === root.remote.actionScope
                // ActionRole keeps consent and input intact when dispatch is refused.
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                onClicked: {
                    if (root.editing && consent.actionReady
                            && consent.consentScope === root.remote.actionScope
                            && consent.submitAction())
                        consent.accept()
                }
            }
        ]
        GX.Label {
            width: parent.width
            visible: consent.consentScope !== "" && consent.consentScope !== root.remote.actionScope
            text: qsTr("远程连接或配对状态已变化。请点“取消”，核对当前设备后重新发起操作。")
            wrapMode: Text.Wrap
            Accessible.role: Accessible.AlertMessage
        }
    }

    ConsentDialog {
        id: startConfirmation
        objectName: "remoteStartConfirmation"
        title: qsTr("生成私密配对二维码？")
        actionReady: root.remote.canStartPairing
        submitAction: () => root.remote.startPairing(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("将切回远程插件的本地模式，并在此电脑生成限时二维码。只用您要授权的手机扫描，核对服务地址和此电脑的指纹，再在这里输入手机上的验证码。显示二维码不会授权设备。")
            wrapMode: Text.WordWrap
        }
    }

    ConsentDialog {
        id: codeConfirmation
        objectName: "remoteCodeConfirmation"
        title: qsTr("提交验证码并配对？")
        actionReady: root.remote.canConfirmPairing && verificationCode.acceptableInput
        submitAction: () => root.remote.confirmPairing(consentScope, verificationCode.text)
        GX.Label {
            width: parent.width
            text: qsTr("请确认上方显示的手机身份和指纹与您的手机一致。服务只接受一次验证码提交，验证码错误会终止本次配对。若结果不明确，只能查询原提交的结果，不能重新尝试验证码。")
            wrapMode: Text.WordWrap
        }
        onAccepted: verificationCode.clear()
    }

    ConsentDialog {
        id: cancelConfirmation
        objectName: "remoteCancelConfirmation"
        title: qsTr("取消此次设备配对？")
        actionReady: root.remote.canCancelPairing
        submitAction: () => root.remote.cancelPairing(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("将请求取消本次配对，请查看服务返回的结果。取消配对不会撤销已完成的设备授权。")
            wrapMode: Text.WordWrap
        }
        onAccepted: verificationCode.clear()
    }

    ConsentDialog {
        id: reconnectConfirmation
        objectName: "remoteReconnectConfirmation"
        title: qsTr("重新连接此电脑？")
        actionReady: root.remote.canReconnectHost
        submitAction: () => root.remote.reconnectHost(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("这会明确启用插件的宿主控制，并使用已有授权请求重新连接。不会批准任何待处理的 DSH 工具操作。")
            wrapMode: Text.WordWrap
        }
    }

    ConsentDialog {
        id: revokeConfirmation
        objectName: "remoteRevokeConfirmation"
        title: qsTr("撤销此设备的授权？")
        property string deviceName: ""
        property string deviceId: ""
        property string fingerprint: ""
        actionReady: root.remote.canRevokeDevice && root.remote.trustedDevices.some(
                         device => device.deviceId === deviceId && device.fingerprint === fingerprint)
        submitAction: () => root.remote.revokeDevice(consentScope, deviceId, fingerprint)
        GX.Label {
            width: parent.width
            text: qsTr("设备名称：") + revokeConfirmation.deviceName
                  + "\n" + qsTr("设备 ID：") + revokeConfirmation.deviceId
                  + "\n" + qsTr("公钥指纹 (SHA-256)：%1").arg(revokeConfirmation.fingerprint)
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
        }
        GX.Label {
            width: parent.width
            text: qsTr("此主机将断开该设备的连接，并拒绝它再次连接。其他设备的授权不变，不会退出账号。")
            wrapMode: Text.WordWrap
        }
    }

    ConsentDialog {
        id: signOutConfirmation
        objectName: "remoteSignOutConfirmation"
        title: qsTr("退出此安装的远程登录？")
        actionReady: root.remote.canSignOut
        submitAction: () => root.remote.signOutRemote(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("这会退出此安装中的远程宿主和远程客户端两种身份，请求服务端撤销其授权，清除插件保存的授权并停止连接；不限于某一部手机。若请求失败，本地退出仍可能已完成，必须核实服务端是否已撤权。DSH 登录不受影响。")
            wrapMode: Text.WordWrap
        }
        onAccepted: verificationCode.clear()
    }
}
