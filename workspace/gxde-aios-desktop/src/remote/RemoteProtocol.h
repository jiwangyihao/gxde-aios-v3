#pragma once

#include <QImage>
#include <QJsonObject>
#include <QUrl>
#include <QVariantList>

namespace RemoteProtocol {
// ds-harness-remote 0.6.9, f453609f3112c216cab240a864339214573077f9:
// packages/plugin/src/{control-route,control-runtime,pairing-contract}.ts.
// This is the local owner control plane, NOT a DSH session/tool approval API.
struct Reply {
    bool ok = false;
    QJsonValue value;
    QString code;
    bool retryable = false;
};

struct HostStatus {
    QString mode;
    QString name;
    QString deviceId;
    QString account;
    QString errorCode;
    QUrl serverOrigin;
    bool hostAvailable = false;
    bool configured = false;
    bool authorized = false;
    bool online = false;
    bool reconnecting = false;
    bool accountRequired = false;
    bool devicesReported = false;
    QVariantList connectedDevices;
    bool deviceRevocationAvailable = false;
    QVariantList trustedDevices;
};

struct PairingView {
    QString sessionId;
    QString state;
    QUrl serverOrigin;
    QString hostFingerprint;
    QString mobileId;
    QString mobileName;
    QString mobileFingerprint;
    QString failureReason;
    qint64 expiresAt = 0;
    bool canRetry = false;
    bool localSaved = false;
    QImage qr;
    QByteArray qrDigest;
};

bool isLoopback(const QUrl &url);
QUrl serverOrigin(const QString &text);
QJsonObject request(const QString &method, const QJsonObject &payload, const QString &rpcId);
Reply reply(const QJsonValue &value, const QString &rpcId);
bool hostStatus(const QJsonValue &value, HostStatus *out);
bool pairingView(const QJsonValue &value, PairingView *out,
                 const PairingView *previous = nullptr, bool renderQr = true);
bool activePairing(const QString &state);
QString errorText(const QString &code);
QImage encodeQr(const QByteArray &payload);
}
