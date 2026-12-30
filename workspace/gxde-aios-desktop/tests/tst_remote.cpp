#include <QtTest>
#include <QFile>
#include <QJsonDocument>
#include <QJsonArray>
#include <QQueue>
#include <QSignalSpy>
#include "remote/RemoteController.h"
#include "remote/RemoteProtocol.h"

namespace {
const QString sessionId = QStringLiteral("019a0000-0000-7000-8000-000000000001");
const QString origin = QStringLiteral("https://remote.example");

QJsonObject hostStatus(bool online = true)
{
    const QJsonObject phone{{"deviceId","phone-1"},{"name","<b>My phone</b>"},{"platform","android"},{"mode","P2P"}};
    const QJsonObject host{{"configured",true},{"authorized",true},{"online",online},{"reconnecting",false},
                           {"accountRequired",false},{"deviceId","host-1"},{"connectedClients",QJsonArray{phone}}};
    return {{"mode","local"},{"hostAuthorizationAvailable",true},{"deviceName","Workstation"},{"host",host}};
}

QJsonObject trustedStatus(const QString &secondFingerprint)
{
    auto status = hostStatus();
    auto host = status.value("host").toObject();
    auto first = host.value("connectedClients").toArray().first().toObject();
    first.insert("fingerprint", QString(64, QLatin1Char('a')));
    first.insert("online", true);
    QJsonArray trusted{first};
    if (!secondFingerprint.isEmpty()) {
        trusted.append(QJsonObject{{"deviceId", "phone-2"}, {"name", "Tablet"}, {"platform", "android"},
                                   {"online", false}, {"fingerprint", secondFingerprint}});
    }
    host.insert("deviceRevocationAvailable", true);
    host.insert("trustedDevices", trusted);
    status.insert("host", host);
    return status;
}

QJsonObject pairing(const QString &state, qint64 expiry, char ticketByte = 'a')
{
    QJsonObject value{{QStringLiteral("sessionId"), sessionId}, {QStringLiteral("state"), state},
                      {QStringLiteral("expiresAt"), double(expiry)}, {QStringLiteral("serverUrl"), origin},
                      {QStringLiteral("hostFingerprint"), QString(64, QLatin1Char('a'))},
                      {QStringLiteral("canRetry"), state == QStringLiteral("approved")},
                      {QStringLiteral("localSaved"), state == QStringLiteral("completed")}};
    if (state == QStringLiteral("created")) {
        const auto ticket = QByteArray(32, ticketByte).toBase64(QByteArray::Base64UrlEncoding | QByteArray::OmitTrailingEquals);
        value.insert(QStringLiteral("qrPayload"), origin + QStringLiteral("/pair#v1.") + QString::fromLatin1(ticket));
    } else {
        value.insert(QStringLiteral("mobile"), QJsonObject{
            {QStringLiteral("deviceId"), QStringLiteral("phone-1")},
            {QStringLiteral("name"), QStringLiteral("My phone")},
            {QStringLiteral("fingerprint"), QString(64, QLatin1Char('b'))}});
    }
    return value;
}

// A deferred, in-memory implementation of the authenticated transport boundary.
// Responses are real public plugin envelopes; no server, credentials or network
// are required, and tests control exactly when an old request completes.
struct Channel {
    struct Pending {
        QUrl path;
        QJsonObject request;
        RemoteController::Callback complete;
    };
    QQueue<Pending> pending;
    QList<QJsonObject> sent;
    RemoteController::Sender sender()
    {
        return [this](const QUrl &path, const QJsonObject &body, QObject *, RemoteController::Callback done) {
            sent.append(body);
            pending.enqueue({path, body, std::move(done)});
        };
    }
    void success(const QString &method, const QJsonValue &value)
    {
        QVERIFY2(!pending.isEmpty(), "Expected an outstanding control request");
        auto request = pending.dequeue();
        QCOMPARE(request.path.path(), QStringLiteral("/ds-harness-remote/") + method);
        QCOMPARE(request.request.value(QStringLiteral("method")).toString(), method);
        request.complete(QJsonObject{
            {QStringLiteral("type"), QStringLiteral("server-response")},
            {QStringLiteral("rpcId"), request.request.value(QStringLiteral("rpcId"))},
            {QStringLiteral("result"), QJsonObject{{QStringLiteral("ok"), true}, {QStringLiteral("value"), value}}}}, {});
    }
    void failure(const QString &method, const QString &code)
    {
        QVERIFY(!pending.isEmpty());
        auto request = pending.dequeue();
        QCOMPARE(request.request.value(QStringLiteral("method")).toString(), method);
        const QJsonObject details{{"remoteCode",code},{"retryable",true}};
        const QJsonObject error{{"code","internal"},{"message","PRIVATE_TOKEN_123 verificationCode=00123456"},{"details",details}};
        const QJsonObject result{{"ok",false},{"error",error}};
        request.complete(QJsonObject{{"type","server-response"},{"rpcId",request.request.value("rpcId")},{"result",result}}, {});
    }
    void refresh(const QJsonValue &view = QJsonValue(QJsonValue::Null), bool online = true)
    {
        refreshHost(hostStatus(online), view);
    }
    void refreshHost(const QJsonObject &status, const QJsonValue &view = QJsonValue(QJsonValue::Null))
    {
        success(QStringLiteral("status"), status);
        success(QStringLiteral("settings.get"), QJsonObject{
            {QStringLiteral("deviceName"), QStringLiteral("Workstation")},
            {QStringLiteral("config"), QJsonObject{{QStringLiteral("serverUrl"), origin}}}});
        success(QStringLiteral("host.pairing.status"), view);
    }
};

void connectController(RemoteController &controller)
{
    controller.setConnectionState(true, true);
    controller.start();
}
}

class RemoteTest : public QObject {
    Q_OBJECT
private slots:
    void frozenControlPlaneSamples()
    {
        QFile file(QStringLiteral(GXDE_CONTRACTS_DIR "/protocol/samples.json"));
        QVERIFY2(file.open(QIODevice::ReadOnly), qPrintable(file.errorString()));
        const auto cases = QJsonDocument::fromJson(file.readAll()).object().value("cases").toObject();
        const auto parsed = [&](const char *id) {
            const auto sample = cases.value(QLatin1String(id)).toObject();
            return RemoteProtocol::reply(sample.value("response"),sample.value("request").toObject().value("rpcId").toString());
        };
        RemoteProtocol::HostStatus host;
        const auto status = parsed("remote-status");
        QVERIFY(status.ok); QVERIFY(RemoteProtocol::hostStatus(status.value, &host));
        const auto expected = cases.value("remote-status").toObject().value("expect").toObject();
        QCOMPARE(host.hostAvailable,expected.value("hostAvailable").toBool());
        QCOMPARE(host.authorized,expected.value("authorized").toBool());
        QCOMPARE(host.online,expected.value("online").toBool());
        QCOMPARE(host.devicesReported,expected.value("devicesReported").toBool());
        QCOMPARE(host.connectedDevices.size(),expected.value("deviceCount").toInt());
        RemoteProtocol::PairingView pending, cancelled;
        const auto p = parsed("remote-pairing-pending"), c = parsed("remote-pairing-cancelled");
        QVERIFY(p.ok && c.ok);
        QVERIFY(RemoteProtocol::pairingView(p.value, &pending));
        QCOMPARE(pending.state, QStringLiteral("claimed")); QVERIFY(!pending.mobileFingerprint.isEmpty());
        QVERIFY(pending.qr.isNull()); // A scanned ticket must no longer be shown to a different device.
        QVERIFY(RemoteProtocol::pairingView(c.value, &cancelled));
        QCOMPARE(cancelled.state, QStringLiteral("cancelled"));
        QVERIFY(!RemoteProtocol::activePairing(cancelled.state)); QVERIFY(!cancelled.canRetry && !cancelled.localSaved);
        QVERIFY(cases.contains("remote-error"));
        const auto denial = parsed("remote-error"); QVERIFY(!denial.ok);
        const auto expectedError=cases.value("remote-error").toObject().value("expect").toObject();
        QCOMPARE(denial.code,expectedError.value("code").toString());
        QCOMPARE(denial.retryable,expectedError.value("retryable").toBool());
    }

    void backgroundBadgeReadsStatusButNotPairing()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        controller.setActive(false);
        connectController(controller);
        channel.success(QStringLiteral("status"), hostStatus());
        QVERIFY(controller.online()); QVERIFY(channel.pending.isEmpty()); QVERIFY(!controller.hasQr());
        controller.startPairing(controller.actionScope());
        QVERIFY(channel.pending.isEmpty());
    }

    void unavailableIsNotAnEmptyAuthorizedRoster()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        auto request = channel.pending.dequeue();
        request.complete({}, QStringLiteral("https://secret:TOKEN@host/?verificationCode=12345678"));
        QVERIFY(!controller.available());
        QVERIFY(!controller.online());
        QVERIFY(!controller.devicesReported());
        QVERIFY(!controller.canStartPairing());
        QVERIFY(!controller.errorText().contains(QStringLiteral("TOKEN")));
        QVERIFY(controller.statusText().contains(QStringLiteral("unknown")));
    }

    void foreignOriginCannotManageOrPairHost()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        controller.setConnectionState(true, false);
        controller.start();
        controller.startPairing(controller.actionScope());
        controller.confirmPairing(controller.actionScope(), QStringLiteral("00123456"));
        controller.signOutRemote(controller.actionScope());
        QVERIFY(!controller.revokeDevice(controller.actionScope(), "phone-1", QString(64, QLatin1Char('a'))));
        QVERIFY(channel.sent.isEmpty());
        QVERIFY(!controller.localManagement());
        QVERIFY(!controller.canStartPairing());
        QVERIFY(RemoteProtocol::isLoopback(QUrl(QStringLiteral("http://127.0.0.1:8000"))));
        QVERIFY(RemoteProtocol::isLoopback(QUrl(QStringLiteral("http://[::1]:8000"))));
        QVERIFY(!RemoteProtocol::isLoopback(QUrl(QStringLiteral("https://localhost.attacker.example"))));
    }

    void rosterIsAuthenticatedLivePeersNotApprovals()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.refresh();
        QVERIFY(controller.online());
        QVERIFY(controller.hostAuthorized());
        QVERIFY(controller.devicesReported());
        QCOMPARE(controller.devices().size(), 1);
        const auto device = controller.devices().first().toMap();
        QCOMPARE(device.value(QStringLiteral("name")).toString(), QStringLiteral("<b>My phone</b>"));
        QCOMPARE(device.value(QStringLiteral("transport")).toString(), QStringLiteral("P2P"));
        QVERIFY(!device.contains(QStringLiteral("approved")));
        QVERIFY(!device.contains(QStringLiteral("permissions")));
        QVERIFY(controller.mobileDeviceId().isEmpty());
        QVERIFY(!controller.deviceRevocationAvailable());
        QVERIFY(!controller.revokeDevice(controller.actionScope(), "phone-1", QString(64, QLatin1Char('a'))));
        QVERIFY(channel.pending.isEmpty());
        QVERIFY(controller.canStartPairing());
    }

    void revokeOnlySelectedOfflineDeviceAfterReceiptAndStatus()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const QString digest(64, QLatin1Char('b'));
        channel.refreshHost(trustedStatus(digest));
        QVERIFY(controller.canRevokeDevice());
        QCOMPARE(controller.devices().size(), 1);
        const auto before = controller.trustedDevices();
        QCOMPARE(before.size(), 2);
        QVERIFY(!before.last().toMap().value("online").toBool());
        const auto scope = controller.actionScope();
        QVERIFY(controller.revokeDevice(scope, "phone-2", digest));
        QVERIFY(!controller.revokeDevice(scope, "phone-1", QString(64, QLatin1Char('a'))));
        const QJsonObject expected{{"deviceId", "phone-2"}, {"fingerprint", digest}};
        QCOMPARE(channel.sent.last().value("payload").toObject(), expected);
        QCOMPARE(controller.trustedDevices(), before);
        channel.success("host.device.revoke", QJsonObject{{"deviceId", "phone-2"}, {"revoked", true}});
        QCOMPARE(controller.trustedDevices(), before);
        QVERIFY(controller.notice().contains("revoked"));
        channel.refreshHost(trustedStatus({}));
        QCOMPARE(controller.trustedDevices(), QVariantList{before.first()});
        QVERIFY(controller.hostAuthorized());
        QVERIFY(channel.pending.isEmpty());
    }

    void staleDeviceConsentCannotRevokeReplacement()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const QString digest(64, QLatin1Char('b'));
        const QString replacement(64, QLatin1Char('c'));
        channel.refreshHost(trustedStatus(digest));
        const auto scope = controller.actionScope();
        controller.refresh();
        channel.refreshHost(trustedStatus(replacement));
        QVERIFY(!controller.revokeDevice(scope, "phone-2", replacement));
        QVERIFY(!controller.revokeDevice(controller.actionScope(), "phone-2", digest));
        QVERIFY(!controller.revokeDevice(controller.actionScope(), "missing", digest));
        const auto current = controller.actionScope();
        controller.setActive(false);
        QVERIFY(!controller.revokeDevice(current, "phone-2", replacement));
        controller.setActive(true);
        channel.refreshHost(trustedStatus(replacement));
        QVERIFY(!controller.revokeDevice(current, "phone-2", replacement));
        QVERIFY(channel.pending.isEmpty());
        controller.refresh();
        channel.success("status", trustedStatus("invalid"));
        QVERIFY(!controller.canRevokeDevice());
        QVERIFY(!controller.available());
    }

    void revokeErrorsNeverRemoveDevicesOrSignOut()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const QString digest(64, QLatin1Char('b'));
        const auto status = trustedStatus(digest);
        channel.refreshHost(status);
        const auto before = controller.trustedDevices();
        for (const auto &code : {QStringLiteral("DEVICE_NOT_FOUND"), QStringLiteral("DEVICE_IDENTITY_CHANGED"),
                                 QStringLiteral("CONTROL_INVALID")}) {
            QVERIFY(controller.revokeDevice(controller.actionScope(), "phone-2", digest));
            if (code == "CONTROL_INVALID")
                channel.success("host.device.revoke", QJsonObject{{"deviceId", "phone-1"}, {"revoked", true}});
            else
                channel.failure("host.device.revoke", code);
            channel.refreshHost(status);
            QCOMPARE(controller.errorText(), RemoteProtocol::errorText(code));
            QVERIFY(controller.notice().contains("not confirmed"));
            QCOMPARE(controller.trustedDevices(), before);
            QVERIFY(controller.hostAuthorized());
            QVERIFY(channel.pending.isEmpty());
        }
    }

    void pairingNeedsExplicitCreationAndOneExplicitCode()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.refresh();
        QVERIFY(channel.pending.isEmpty());
        QVERIFY(!controller.hasQr());
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        controller.startPairing(controller.actionScope());
        channel.success(QStringLiteral("host.pairing.start"), pairing(QStringLiteral("created"), expiry));
        channel.refresh(pairing(QStringLiteral("created"), expiry));
        QVERIFY(controller.hasQr());
        QVERIFY(!controller.canConfirmPairing());
        controller.refresh();
        channel.refresh(pairing(QStringLiteral("claimed"), expiry));
        QVERIFY(!controller.hasQr());
        QVERIFY(controller.canConfirmPairing());
        const auto before = channel.sent.size();
        controller.confirmPairing(controller.actionScope(), QStringLiteral("１２３４５６７８"));
        QCOMPARE(channel.sent.size(), before);
        controller.confirmPairing(controller.actionScope(), QStringLiteral("00123456"));
        QVERIFY(!controller.canConfirmPairing());
        QCOMPARE(channel.pending.first().request.value(QStringLiteral("payload")).toObject()
                     .value(QStringLiteral("verificationCode")).toString(), QStringLiteral("00123456"));
        controller.confirmPairing(controller.actionScope(), QStringLiteral("99999999"));
        QCOMPARE(channel.sent.size(), before + 1);
    }

    void uncertainConfirmationOnlyRecoversFrozenSubmission()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        channel.refresh(pairing(QStringLiteral("claimed"), expiry));
        QSignalSpy sessionRefresh(&controller, &RemoteController::sessionStateRefreshRequested);
        controller.confirmPairing(controller.actionScope(), QStringLiteral("00123456"));
        auto lost = channel.pending.dequeue();
        lost.complete({}, QStringLiteral("connection lost; private=TOKEN"));
        auto pendingView = pairing(QStringLiteral("claimed"), expiry);
        pendingView.insert(QStringLiteral("canRetry"), true);
        channel.refresh(pendingView);
        QVERIFY(!controller.canConfirmPairing());
        QVERIFY(controller.canRecoverPairing());
        QVERIFY(!controller.errorText().contains(QStringLiteral("TOKEN")));
        QVERIFY(!sessionRefresh.isEmpty());
        controller.recoverPairing(controller.actionScope());
        const auto payload = channel.pending.first().request.value(QStringLiteral("payload")).toObject();
        QCOMPARE(payload.value(QStringLiteral("sessionId")).toString(), sessionId);
        QVERIFY(!payload.contains(QStringLiteral("verificationCode")));
        channel.success(QStringLiteral("host.pairing.confirm"), pairing(QStringLiteral("approved"), expiry));
        channel.refresh(pairing(QStringLiteral("approved"), expiry));
        QVERIFY(controller.pairingStatus().contains(QStringLiteral("not complete")));
        QVERIFY(controller.canRecoverPairing());
        controller.recoverPairing(controller.actionScope());
        channel.success(QStringLiteral("host.pairing.confirm"), pairing(QStringLiteral("completed"), expiry));
        channel.refresh();
        QCOMPARE(controller.pairingState(), QStringLiteral("completed"));
        QVERIFY(!controller.canConfirmPairing());
        QVERIFY(!controller.canRecoverPairing());
    }

    void completedPairingSurvivesOfflineButNotLostAuthorization()
    {
        const auto completed = pairing(QStringLiteral("completed"), QDateTime::currentMSecsSinceEpoch() + 180000);
        auto revoked = hostStatus(false);
        auto host = revoked.value("host").toObject();
        host.insert("authorized", false);
        host.insert("connectedClients", QJsonArray{});
        revoked.insert("host", host);
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.refresh(completed);
        controller.refresh();
        channel.refresh(QJsonValue::Null, false);
        QCOMPARE(controller.pairingState(), QStringLiteral("completed"));
        controller.refresh();
        channel.refresh();
        QVERIFY(controller.canReconnectHost());
        const auto scope = controller.actionScope();
        controller.refresh();
        channel.success(QStringLiteral("status"), revoked);
        channel.success(QStringLiteral("settings.get"), QJsonObject{});
        channel.success(QStringLiteral("host.pairing.status"), QJsonValue::Null);
        QVERIFY(controller.pairingState().isEmpty());
        QVERIFY(controller.mobileDeviceId().isEmpty());
        QVERIFY(!controller.reconnectHost(scope));
        QVERIFY(channel.pending.isEmpty());

        RemoteController restarted(channel.sender());
        connectController(restarted);
        channel.success(QStringLiteral("status"), revoked);
        channel.success(QStringLiteral("settings.get"), QJsonObject{});
        channel.success(QStringLiteral("host.pairing.status"), completed);
        QVERIFY(restarted.pairingState().isEmpty());
        QVERIFY(!restarted.canReconnectHost());
        QVERIFY(!restarted.reconnectHost(restarted.actionScope()));
        QVERIFY(channel.pending.isEmpty());
    }

    void wrongCodeIsTerminalNotAnotherGuess()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        channel.refresh(pairing(QStringLiteral("claimed"), expiry));
        controller.confirmPairing(controller.actionScope(), QStringLiteral("99999999"));
        auto failed = pairing(QStringLiteral("failed"), expiry);
        failed.insert(QStringLiteral("failureReason"), QStringLiteral("verification_failed"));
        channel.success(QStringLiteral("host.pairing.confirm"), failed);
        channel.refresh(failed);
        QCOMPARE(controller.pairingState(), QStringLiteral("failed"));
        QVERIFY(!controller.canConfirmPairing());
        QVERIFY(!controller.canRecoverPairing());
        QVERIFY(controller.canStartPairing());
        const auto before = channel.sent.size();
        controller.confirmPairing(controller.actionScope(), QStringLiteral("00123456"));
        QCOMPARE(channel.sent.size(), before);
    }

    void expiryRemovesQrWithoutInventingServerState()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.refresh(pairing(QStringLiteral("created"), QDateTime::currentMSecsSinceEpoch() - 1));
        QVERIFY(!controller.hasQr());
        QCOMPARE(controller.secondsRemaining(), 0);
        QCOMPARE(controller.pairingState(), QStringLiteral("created"));
        QVERIFY(!controller.canConfirmPairing());
        QVERIFY(controller.pairingStatus().contains(QStringLiteral("deadline")));
    }

    void hostSwitchIgnoresOldPairingResponse()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.refresh();
        controller.startPairing(controller.actionScope());
        auto old = channel.pending.dequeue();
        controller.setConnectionState(false, false);
        old.complete(QJsonObject{
            {QStringLiteral("type"), QStringLiteral("server-response")},
            {QStringLiteral("rpcId"), old.request.value(QStringLiteral("rpcId"))},
            {QStringLiteral("result"), QJsonObject{
                 {QStringLiteral("ok"), true},
                 {QStringLiteral("value"), pairing(QStringLiteral("created"), QDateTime::currentMSecsSinceEpoch() + 180000)}}}}, {});
        QVERIFY(controller.pairingState().isEmpty());
        QVERIFY(!controller.hasQr());
        QVERIFY(!controller.authenticated());
        QVERIFY(!controller.available());
        QVERIFY(channel.pending.isEmpty());
    }

    void identityChangeCannotConfirmPreviouslyDisplayedPhone()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        channel.refresh(pairing(QStringLiteral("claimed"), expiry));
        auto changed = pairing(QStringLiteral("claimed"), expiry);
        auto phone = changed.value(QStringLiteral("mobile")).toObject();
        phone.insert(QStringLiteral("fingerprint"), QString(64, QLatin1Char('c')));
        changed.insert(QStringLiteral("mobile"), phone);
        controller.refresh();
        channel.refresh(changed);
        QVERIFY(!controller.canConfirmPairing());
        QVERIFY(controller.errorText().contains(QStringLiteral("invalid")));
        QCOMPARE(controller.mobileFingerprint(), QString(64, QLatin1Char('b')));
    }

    void transientFirstProbeRetriesWhenPanelReopens()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.success(QStringLiteral("status"), hostStatus());
        channel.success(QStringLiteral("settings.get"), QJsonObject{});
        channel.failure(QStringLiteral("host.pairing.status"), QStringLiteral("CONTROL_UNAVAILABLE"));
        QVERIFY(!controller.canStartPairing());
        controller.setActive(false);
        controller.setActive(true);
        channel.refresh(pairing(QStringLiteral("claimed"), QDateTime::currentMSecsSinceEpoch() + 180000));
        QVERIFY(controller.canConfirmPairing());
        QVERIFY(controller.errorText().isEmpty());
        QVERIFY(channel.pending.isEmpty());
    }

    void serverSwitchReprobesUnsupportedPairingAndRejectsOldView()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.success(QStringLiteral("status"), hostStatus());
        channel.success(QStringLiteral("settings.get"), QJsonObject{
            {QStringLiteral("config"), QJsonObject{{QStringLiteral("serverUrl"), origin}}}});
        channel.failure(QStringLiteral("host.pairing.status"), QStringLiteral("PAIRING_UNSUPPORTED"));
        QVERIFY(!controller.canStartPairing());

        const auto replacement = QStringLiteral("https://replacement.example");
        auto status = hostStatus();
        status.insert(QStringLiteral("serverUrl"), replacement);
        const auto reopen = [&] {
            controller.setActive(false);
            controller.setActive(true);
            channel.success(QStringLiteral("status"), status);
            channel.success(QStringLiteral("settings.get"), QJsonObject{
                {QStringLiteral("config"), QJsonObject{{QStringLiteral("serverUrl"), replacement}}}});
        };
        reopen();
        channel.success(QStringLiteral("host.pairing.status"), QJsonValue::Null);
        QVERIFY(controller.canStartPairing());
        QVERIFY(controller.errorText().isEmpty());
        reopen();
        channel.success(QStringLiteral("host.pairing.status"),
                        pairing(QStringLiteral("claimed"), QDateTime::currentMSecsSinceEpoch() + 180000));
        QCOMPARE(controller.serverOrigin(), replacement);
        QVERIFY(controller.mobileDeviceId().isEmpty());
        QVERIFY(!controller.canConfirmPairing());
    }

    void noCapabilityOrApprovalInventedOnUnsupportedPlugin()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        channel.success(QStringLiteral("status"), hostStatus());
        channel.success(QStringLiteral("settings.get"), QJsonObject{
            {QStringLiteral("config"), QJsonObject{{QStringLiteral("serverUrl"), origin}}}});
        channel.failure(QStringLiteral("host.pairing.status"), QStringLiteral("METHOD_NOT_ALLOWED"));
        QVERIFY(controller.available());
        QVERIFY(!controller.pairingSupported());
        QVERIFY(!controller.canStartPairing());
        QVERIFY(controller.mobileDeviceId().isEmpty());
        QVERIFY(!controller.errorText().contains(QStringLiteral("PRIVATE_TOKEN")));
        QVERIFY(!controller.errorText().contains(QStringLiteral("00123456")));
    }

    void cancellationAndSignOutWaitForServiceConfirmation()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        const auto created = pairing(QStringLiteral("created"), expiry);
        channel.refresh(created);
        controller.cancelPairing(controller.actionScope());
        QVERIFY(!controller.hasQr());
        channel.failure(QStringLiteral("host.pairing.cancel"), QStringLiteral("PAIRING_CONNECTION_FAILED"));
        channel.refresh(created);
        QCOMPARE(controller.pairingState(), QStringLiteral("created"));
        QVERIFY(!controller.hasQr());
        QVERIFY(controller.canCancelPairing());
        controller.cancelPairing(controller.actionScope());
        channel.success(QStringLiteral("host.pairing.cancel"), pairing(QStringLiteral("cancelled"), expiry));
        channel.refresh(pairing(QStringLiteral("cancelled"), expiry));
        QCOMPARE(controller.pairingState(), QStringLiteral("cancelled"));
        controller.signOutRemote(controller.actionScope());
        channel.failure(QStringLiteral("settings.logout"), QStringLiteral("AUTHORIZATION_SYNC_PENDING"));
        channel.refresh(QJsonValue(QJsonValue::Null), false);
        QVERIFY(controller.hostAuthorized()); // Never claim revocation from a failed request.
        QVERIFY(!controller.online());
        QVERIFY(controller.notice().contains(QStringLiteral("not confirmed")));
    }

    void qrRejectsCrossServerPayloadAndRendersQuietZone()
    {
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        auto first = pairing(QStringLiteral("created"), expiry, 'a');
        RemoteProtocol::PairingView view;
        QVERIFY(RemoteProtocol::pairingView(first, &view));
        const QImage image = view.qr;
        QVERIFY(!image.isNull());
        for (int row = 0; row < image.height(); ++row) {
            for (int column = 0; column < image.width(); ++column) {
                if (row < 4 || column < 4 || row >= image.height() - 4 || column >= image.width() - 4)
                    QCOMPARE(image.pixelColor(column, row), QColor(Qt::white));
            }
        }
        // Finder modules must be rendered at their actual integer positions.
        QCOMPARE(image.pixelColor(4, 4), QColor(Qt::black));
        QCOMPARE(image.pixelColor(5, 5), QColor(Qt::white));
        QCOMPARE(image.pixelColor(7, 7), QColor(Qt::black));
        QVERIFY(RemoteProtocol::pairingView(pairing(QStringLiteral("created"), expiry, 'b'), &view));
        QVERIFY(image != view.qr); // A replacement ticket must not show a cached old QR.
        first.insert(QStringLiteral("serverUrl"), QStringLiteral("https://different.example"));
        QVERIFY(!RemoteProtocol::pairingView(first, &view));
        first.insert(QStringLiteral("serverUrl"), QStringLiteral("http://remote.example"));
        QVERIFY(!RemoteProtocol::pairingView(first, &view));
        QVERIFY(RemoteProtocol::encodeQr(QByteArray(10000, 'x')).isNull());
    }

    void statusPollDoesNotConsumeOrReplayReviewedActions()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        const auto claimed = pairing(QStringLiteral("claimed"), expiry);
        channel.refresh(claimed);
        const auto consent = controller.actionScope();
        const QString enteredCode = QStringLiteral("00123456");
        QSignalSpy sessionRefresh(&controller, &RemoteController::sessionStateRefreshRequested);
        controller.refresh(); // A periodic read starts while the dialog is open.
        QVERIFY(controller.busy());
        const auto sentDuringPoll = channel.sent.size();
        QVERIFY(!controller.confirmPairing(consent, enteredCode));
        QVERIFY(!controller.cancelPairing(consent));
        QVERIFY(!controller.signOutRemote(consent));
        QVERIFY(!controller.reconnectHost(consent));
        QCOMPARE(channel.sent.size(), sentDuringPoll);
        QVERIFY(sessionRefresh.isEmpty());
        channel.refresh(claimed);
        QVERIFY(channel.pending.isEmpty()); // Rejected clicks are never queued/replayed.
        QCOMPARE(controller.actionScope(), consent);
        QVERIFY(controller.canConfirmPairing());
        QVERIFY(controller.confirmPairing(consent, enteredCode)); // A fresh explicit click.
        QCOMPARE(channel.pending.first().request.value(QStringLiteral("payload")).toObject()
                     .value(QStringLiteral("verificationCode")).toString(), enteredCode);
        QVERIFY(!controller.confirmPairing(consent, enteredCode));
        QCOMPARE(channel.pending.size(), 1);
    }

    void staleConsentCannotAffectReplacementPairing()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        const auto expiry = QDateTime::currentMSecsSinceEpoch() + 180000;
        channel.refresh(pairing(QStringLiteral("claimed"), expiry));
        const auto consent = controller.actionScope();
        auto replacement = pairing(QStringLiteral("claimed"), expiry);
        replacement.insert(QStringLiteral("sessionId"), QStringLiteral("019a0000-0000-7000-8000-000000000002"));
        controller.refresh();
        channel.refresh(replacement);
        QVERIFY(controller.canConfirmPairing());
        QVERIFY(controller.actionScope() != consent);
        const auto sent = channel.sent.size();
        controller.confirmPairing(consent, QStringLiteral("00123456"));
        controller.cancelPairing(consent);
        controller.signOutRemote(consent);
        QCOMPARE(channel.sent.size(), sent);
        QVERIFY(controller.errorText().contains(QStringLiteral("changed")));
    }

    void mismatchedResponseNeverReportsOnline()
    {
        Channel channel;
        RemoteController controller(channel.sender());
        connectController(controller);
        auto request = channel.pending.dequeue();
        request.complete(QJsonObject{
            {QStringLiteral("type"), QStringLiteral("server-response")},
            {QStringLiteral("rpcId"), QStringLiteral("another-user-request")},
            {QStringLiteral("result"), QJsonObject{{QStringLiteral("ok"), true},
                                                  {QStringLiteral("value"), hostStatus()}}}}, {});
        QVERIFY(!controller.available());
        QVERIFY(!controller.online());
        QVERIFY(!controller.hostAuthorized());
        QVERIFY(!controller.errorText().contains(QStringLiteral("phone-1")));
    }
};

QTEST_GUILESS_MAIN(RemoteTest)
#include "tst_remote.moc"
