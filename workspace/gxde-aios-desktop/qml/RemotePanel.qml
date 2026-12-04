import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Gxde.Native 1.0
import GxdeKit 1.0 as GX

GX.ScrollView {
    id: root
    required property var remote
    property bool initialized: false
    clip: true
    contentWidth: availableWidth
    Component.onCompleted: { initialized = true; remote.active = visible }
    onVisibleChanged: {
        if (!initialized) return
        remote.active = visible
        if (!visible)
            verificationCode.clear()
    }
    Component.onDestruction: remote.active = false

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

    ColumnLayout {
        width: root.availableWidth
        spacing: GX.Theme.spaceL

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 20; Layout.rightMargin: 20
            ColumnLayout {
                Layout.fillWidth: true
                spacing: GX.Theme.spaceM
                GX.Label {
                    text: qsTr("Remote access")
                    Layout.fillWidth: true
                    font.pixelSize: GX.Theme.titleSize
                    wrapMode: Text.Wrap
                    Accessible.role: Accessible.Heading
                    font.bold: true
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("Native Host management for ds-harness-remote")
                    wrapMode: Text.WordWrap
                }
            }
            GX.BusyIndicator {
                running: root.remote.busy
                visible: running
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
                Accessible.name: qsTr("Updating Remote status")
            }
            GX.Button {
                text: qsTr("Refresh")
                enabled: root.remote.authenticated && root.remote.localManagement && !root.remote.busy
                onClicked: root.remote.refresh()
            }
        }

        GX.Card {
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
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
                    text: qsTr("Dismiss message")
                    onClicked: root.remote.clearError()
                }
            }
        }

        GX.Label {
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            visible: root.remote.notice.length > 0
            text: root.remote.notice
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
        }

        GX.GroupBox {
            title: qsTr("This Host")
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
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
                    text: qsTr("Computer: %1").arg(root.remote.hostName)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.hostDeviceId.length > 0
                    text: qsTr("Host device: %1").arg(root.remote.hostDeviceId)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.serverOrigin.length > 0
                    text: qsTr("Remote service: %1").arg(root.remote.serverOrigin)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.account.length > 0
                    text: qsTr("Remote account: %1").arg(root.remote.account)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.updatedAt.length > 0
                    text: root.remote.available
                          ? qsTr("Status received: %1").arg(root.remote.updatedAt)
                          : qsTr("Last status: %1 — no longer current").arg(root.remote.updatedAt)
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: GX.Theme.spaceM
                    GX.Button {
                        text: qsTr("Reconnect Host")
                        enabled: root.remote.canReconnectHost
                        onClicked: {
                            reconnectConfirmation.consentScope = root.remote.actionScope
                            reconnectConfirmation.open()
                        }
                    }
                    GX.Button {
                        text: qsTr("Sign out Remote identities…")
                        enabled: root.remote.canSignOut
                        onClicked: {
                            signOutConfirmation.consentScope = root.remote.actionScope
                            signOutConfirmation.open()
                        }
                    }
                }
            }
        }

        GX.GroupBox {
            title: qsTr("Pair a phone")
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            ColumnLayout {
                anchors.fill: parent
                spacing: GX.Theme.spaceL
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("Pairing authorizes one phone–Host relationship. It is not a DSH tool approval. Use DSH Go on the phone; never send the QR or its eight-digit code to a chat, log, or model.")
                    wrapMode: Text.WordWrap
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.available && root.remote.hostConfigured && !root.remote.pairingSupported
                    text: qsTr("Pairing is unavailable or has not been confirmed by this plugin. Refresh to probe support; no weaker sign-in method is used as a fallback.")
                    wrapMode: Text.WordWrap
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: root.remote.pairingStatus
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                }
                GX.PrimaryButton {
                    text: qsTr("Create pairing QR…")
                    enabled: root.remote.canStartPairing
                    onClicked: {
                        startConfirmation.consentScope = root.remote.actionScope
                        startConfirmation.open()
                    }
                }
                RemoteQrCode {
                    remote: root.remote
                    visible: root.remote.hasQr
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: Math.min(320, root.availableWidth - 80)
                    Layout.preferredHeight: Layout.preferredWidth
                    Accessible.role: Accessible.Graphic
                    Accessible.name: qsTr("Private, expiring phone pairing QR code")
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.secondsRemaining > 0
                    text: qsTr("Expires in %1 seconds").arg(root.remote.secondsRemaining)
                    wrapMode: Text.WordWrap
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.hostFingerprint.length > 0
                    text: qsTr("Compare this Host fingerprint with the phone:\n%1").arg(root.remote.hostFingerprint)
                    textFormat: Text.PlainText
                    font.family: "monospace"
                    wrapMode: Text.WrapAnywhere
                }
                GX.Label {
                    Layout.fillWidth: true
                    visible: root.remote.mobileDeviceId.length > 0
                    text: qsTr("Claiming phone: %1\nDevice: %2\nFingerprint: %3")
                          .arg(root.remote.mobileName || qsTr("Unnamed phone"))
                          .arg(root.remote.mobileDeviceId)
                          .arg(root.remote.mobileFingerprint)
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
                GX.TextField {
                    id: verificationCode
                    property string consentScope: ""
                    Layout.fillWidth: true
                    Layout.maximumWidth: 320
                    visible: root.remote.pairingState === "claimed"
                    enabled: root.remote.canConfirmPairing
                    placeholderText: qsTr("Eight digits displayed on the phone")
                    echoMode: TextInput.Password
                    maximumLength: 8
                    selectByMouse: false
                    inputMethodHints: Qt.ImhDigitsOnly | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
                    validator: RegularExpressionValidator { regularExpression: /^[0-9]{8}$/ }
                    Accessible.name: qsTr("Phone verification code")
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: GX.Theme.spaceM
                    GX.PrimaryButton {
                        text: qsTr("Confirm device binding…")
                        visible: root.remote.pairingState === "claimed"
                        enabled: root.remote.canConfirmPairing && verificationCode.acceptableInput
                        onClicked: {
                            codeConfirmation.consentScope = verificationCode.consentScope
                            codeConfirmation.open()
                        }
                    }
                    GX.Button {
                        text: qsTr("Recover original submission")
                        visible: root.remote.canRecoverPairing
                        enabled: root.remote.canRecoverPairing
                        onClicked: root.remote.recoverPairing(root.remote.actionScope)
                    }
                    GX.Button {
                        text: qsTr("Reject / cancel pairing")
                        visible: ["created", "claimed", "approved"].indexOf(root.remote.pairingState) >= 0
                        enabled: root.remote.canCancelPairing
                        onClicked: {
                            cancelConfirmation.consentScope = root.remote.actionScope
                            cancelConfirmation.open()
                        }
                    }
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("Only confirm on the computer being paired. The plugin verifies key ownership and the phone code; local owner access is not proof of a physical human and cannot prevent local automation.")
                    wrapMode: Text.WordWrap
                    font.pixelSize: GX.Theme.smallSize
                }
            }
        }

        GX.GroupBox {
            title: qsTr("Authenticated connected devices")
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            ColumnLayout {
                anchors.fill: parent
                spacing: GX.Theme.spaceL
                GX.Label {
                    Layout.fillWidth: true
                    text: !root.remote.available
                          ? qsTr("Device status is unavailable; an empty list does not mean there are no authorized devices.")
                          : !root.remote.devicesReported
                            ? qsTr("This plugin does not report connected clients through its local status API.")
                            : root.remote.devices.length === 0
                              ? qsTr("The Host reports no currently connected clients.")
                              : qsTr("These are the authenticated live peers reported by the Host, not a complete list of saved authorizations.")
                    wrapMode: Text.WordWrap
                }
                Repeater {
                    model: root.remote.devices
                    delegate: GX.Card {
                        required property var modelData
                        Layout.fillWidth: true
                        ColumnLayout {
                            anchors.fill: parent
                            GX.Label {
                                Layout.fillWidth: true
                                text: modelData.name || qsTr("Unnamed device")
                                textFormat: Text.PlainText
                                font.bold: true
                                wrapMode: Text.WordWrap
                            }
                            GX.Label {
                                Layout.fillWidth: true
                                text: qsTr("Connected · %1 · %2\n%3")
                                      .arg(modelData.platform || qsTr("Unknown platform"))
                                      .arg(modelData.transport).arg(modelData.deviceId)
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                            }
                        }
                    }
                }
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("This public plugin control API does not expose offline membership listing, individual-device revocation, or exclusive desktop takeover. Use the Remote service's own device controls for a single relationship, or explicitly sign out both Remote identities above. A stopped connection is not a revocation.")
                    wrapMode: Text.WordWrap
                }
            }
        }

        GX.GroupBox {
            title: qsTr("DSH session decisions stay in Chat")
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            Layout.bottomMargin: 20
            ColumnLayout {
                anchors.fill: parent
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("Review and answer pending tool permissions in the selected DSH session. Device pairing never approves a tool, grants permanent tool access, answers a question, or takes over a desktop session. Remote management changes refresh the shared session engine.")
                    wrapMode: Text.WordWrap
                }
                GX.Button {
                    text: qsTr("Refresh DSH session state")
                    enabled: root.remote.authenticated
                    onClicked: root.remote.refreshSessionState()
                }
            }
        }
    }

    component ConsentDialog: GX.Dialog {
        id: consent
        property string consentScope
        property bool actionReady: false
        property var submitAction
        modal: true
        anchors.centerIn: Overlay.overlay
        width: Math.min(500, root.width - 32)
        footer: GX.DialogButtonBox {
            GX.Button {
                text: qsTr("Cancel")
                DialogButtonBox.buttonRole: DialogButtonBox.RejectRole
            }
            GX.PrimaryButton {
                text: root.remote.busy ? qsTr("Updating status…") : qsTr("Confirm")
                enabled: consent.actionReady && consent.consentScope === root.remote.actionScope
                // ActionRole deliberately avoids DialogButtonBox's automatic
                // accept/close. A read poll or changed scope cannot consume consent.
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                onClicked: {
                    if (consent.actionReady
                            && consent.consentScope === root.remote.actionScope
                            && consent.submitAction())
                        consent.accept()
                }
            }
        }
    }

    ConsentDialog {
        id: startConfirmation
        title: qsTr("Create a private pairing code?")
        actionReady: root.remote.canStartPairing
        submitAction: () => root.remote.startPairing(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("This returns the Remote plugin to local mode and creates an expiring QR on this computer. Scan only with the phone you intend to authorize, verify the displayed service and Host fingerprint, then enter that phone's code here. No device is authorized merely by showing the QR.")
            wrapMode: Text.WordWrap
        }
    }

    ConsentDialog {
        id: codeConfirmation
        title: qsTr("Use the single verification attempt?")
        actionReady: root.remote.canConfirmPairing && verificationCode.acceptableInput
        submitAction: () => root.remote.confirmPairing(consentScope, verificationCode.text)
        GX.Label {
            width: parent.width
            text: qsTr("Confirm that the phone identity and fingerprint shown above match your phone. The service accepts exactly one code attempt. An incorrect code closes this pairing. If the result is uncertain, only the original submission may be recovered.")
            wrapMode: Text.WordWrap
        }
        onAccepted: verificationCode.clear()
    }

    ConsentDialog {
        id: cancelConfirmation
        title: qsTr("Cancel this device pairing?")
        actionReady: root.remote.canCancelPairing
        submitAction: () => root.remote.cancelPairing(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("Request cancellation of this pairing. Cancellation cannot revoke a device relationship that has already completed; the returned service state is authoritative.")
            wrapMode: Text.WordWrap
        }
        onAccepted: verificationCode.clear()
    }

    ConsentDialog {
        id: reconnectConfirmation
        title: qsTr("Reconnect this Remote Host?")
        actionReady: root.remote.canReconnectHost
        submitAction: () => root.remote.reconnectHost(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("This explicitly enables Host control in the plugin and requests reconnection using its existing authorization. It does not approve any pending DSH tool request.")
            wrapMode: Text.WordWrap
        }
    }

    ConsentDialog {
        id: signOutConfirmation
        title: qsTr("Sign out BOTH Remote identities?")
        actionReady: root.remote.canSignOut
        submitAction: () => root.remote.signOutRemote(consentScope)
        GX.Label {
            width: parent.width
            text: qsTr("This signs out the Remote Host and Remote Client roles on this installation, requests their server-side revocation, clears the plugin's stored authorizations, and stops their connections. It is not limited to one phone. If the request fails, local sign-out may still have happened; server revocation must be verified. DSH login is separate.")
            wrapMode: Text.WordWrap
        }
        onAccepted: verificationCode.clear()
    }
}
