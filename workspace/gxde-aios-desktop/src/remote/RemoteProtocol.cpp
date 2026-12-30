#include "RemoteProtocol.h"

#include <QCryptographicHash>
#include <QDateTime>
#include <QHostAddress>
#include <QJsonArray>
#include <QJsonDocument>
#include <QObject>
#include <QRegularExpression>
#include <QSet>
#include <QUuid>
#include <qrencode.h>
#include <cmath>
#include <memory>

namespace {
bool boundedString(const QJsonValue &value, int maximum, bool empty = true)
{
    return value.isString() && value.toString().size() <= maximum
        && (empty || !value.toString().isEmpty());
}

bool fingerprint(const QJsonValue &value)
{
    static const QRegularExpression pattern(QStringLiteral("^[0-9a-f]{64}$"));
    return value.isString() && pattern.match(value.toString()).hasMatch();
}

bool parseDevices(const QJsonArray &devices, bool trusted, QVariantList &out)
{
    QSet<QString> seen;
    for (const auto &entry : devices) {
        const auto device = entry.toObject();
        const auto id = device.value(QStringLiteral("deviceId"));
        const auto platform = device.value(QStringLiteral("platform"));
        if (!boundedString(id, 128, false) || !boundedString(device.value(QStringLiteral("name")), 128))
            return false;
        const auto mode = device.value(QStringLiteral("mode")).toString();
        const bool knownMode = mode == QStringLiteral("LAN") || mode == QStringLiteral("P2P")
            || mode == QStringLiteral("TURN") || mode == QStringLiteral("Relay");
        QVariantMap row{{QStringLiteral("deviceId"), id.toString()},
                        {QStringLiteral("name"), device.value(QStringLiteral("name")).toString()},
                        {QStringLiteral("platform"), platform.toString().left(32)},
                        {QStringLiteral("transport"), knownMode ? mode : QStringLiteral("Unknown")}};
        if (trusted) {
            const auto digest = device.value(QStringLiteral("fingerprint"));
            const auto online = device.value(QStringLiteral("online"));
            if (!fingerprint(digest) || digest.toString().size() != 64 || !online.isBool()
                || !boundedString(platform, 32) || seen.contains(id.toString()))
                return false;
            seen.insert(id.toString());
            row.insert(QStringLiteral("fingerprint"), digest.toString());
            row.insert(QStringLiteral("online"), online.toBool());
        }
        out.append(std::move(row));
    }
    return true;
}

bool keyBytes(const QJsonValue &value, QByteArray *bytes = nullptr)
{
    if (!boundedString(value, 43, false) || value.toString().size() != 43)
        return false;
    const QByteArray text = value.toString().toLatin1();
    const auto decoded = QByteArray::fromBase64(text, QByteArray::Base64UrlEncoding
                                                     | QByteArray::AbortOnBase64DecodingErrors);
    if (decoded.size() != 32
        || decoded.toBase64(QByteArray::Base64UrlEncoding | QByteArray::OmitTrailingEquals) != text)
        return false;
    if (bytes)
        *bytes = decoded;
    return true;
}

bool timestamp(const QJsonValue &value)
{
    const double number = value.toDouble(-1);
    return value.isDouble() && std::isfinite(number) && number > 0
        && number <= 9007199254740991.0 && std::floor(number) == number;
}

bool validQrPayload(const QString &text, const RemoteProtocol::PairingView &view)
{
    if (text.isEmpty() || text.size() > 8192)
        return false;
    if (text.startsWith(QLatin1Char('{'))) {
        const auto document = QJsonDocument::fromJson(text.toUtf8());
        if (!document.isObject())
            return false;
        const auto value = document.object();
        const auto host = value.value(QStringLiteral("host")).toObject();
        QByteArray identity;
        return value.value(QStringLiteral("type")) == QStringLiteral("dsh.remote.pairing")
            && value.value(QStringLiteral("v")) == 1
            && value.value(QStringLiteral("sessionId")) == view.sessionId
            && value.value(QStringLiteral("expiresAt")).toDouble() == double(view.expiresAt)
            && RemoteProtocol::serverOrigin(value.value(QStringLiteral("serverUrl")).toString()) == view.serverOrigin
            && host.value(QStringLiteral("role")) == QStringLiteral("host")
            && boundedString(host.value(QStringLiteral("deviceId")), 128, false)
            && keyBytes(host.value(QStringLiteral("identityKey")), &identity)
            && QString::fromLatin1(QCryptographicHash::hash(identity, QCryptographicHash::Sha256).toHex()) == view.hostFingerprint
            && keyBytes(value.value(QStringLiteral("scanSecret")))
            && keyBytes(value.value(QStringLiteral("serverPublicKey")));
    }
    const QUrl url(text, QUrl::StrictMode);
    QUrl origin = url;
    origin.setPath(QString());
    origin.setQuery(QString());
    origin.setFragment(QString());
    const QString fragment = url.fragment(QUrl::FullyDecoded);
    return url.isValid() && origin == view.serverOrigin && url.path() == QStringLiteral("/pair")
        && !url.hasQuery() && fragment.startsWith(QStringLiteral("v1."))
        && keyBytes(fragment.mid(3));
}
}

bool RemoteProtocol::isLoopback(const QUrl &url)
{
    if (!url.isValid() || !url.userInfo().isEmpty())
        return false;
    const auto host = url.host();
    return host.compare(QStringLiteral("localhost"), Qt::CaseInsensitive) == 0
        || QHostAddress(host).isLoopback();
}

QUrl RemoteProtocol::serverOrigin(const QString &text)
{
    if (text.isEmpty() || text.size() > 2048)
        return {};
    QUrl url(text, QUrl::StrictMode);
    if (!url.isValid() || url.host().isEmpty() || !url.userInfo().isEmpty()
        || url.hasQuery() || url.hasFragment()
        || (!url.path().isEmpty() && url.path() != QStringLiteral("/"))
        || (url.scheme() != QStringLiteral("https")
            && !(url.scheme() == QStringLiteral("http") && isLoopback(url))))
        return {};
    url.setPath(QString());
    return url;
}

QJsonObject RemoteProtocol::request(const QString &method, const QJsonObject &payload, const QString &rpcId)
{
    return {{QStringLiteral("type"), QStringLiteral("client-request")},
            {QStringLiteral("rpcId"), rpcId}, {QStringLiteral("method"), method},
            {QStringLiteral("payload"), payload}};
}

RemoteProtocol::Reply RemoteProtocol::reply(const QJsonValue &value, const QString &rpcId)
{
    Reply decoded;
    decoded.code = QStringLiteral("CONTROL_INVALID");
    if (!value.isObject())
        return decoded;
    const auto envelope = value.toObject();
    if (envelope.value(QStringLiteral("type")) != QStringLiteral("server-response")
        || envelope.value(QStringLiteral("rpcId")) != rpcId
        || !envelope.value(QStringLiteral("result")).isObject())
        return decoded;
    const auto result = envelope.value(QStringLiteral("result")).toObject();
    if (!result.value(QStringLiteral("ok")).isBool())
        return decoded;
    if (result.value(QStringLiteral("ok")).toBool()) {
        decoded.ok = true;
        decoded.code.clear();
        // An absent value is the documented "no pairing session" response.
        decoded.value = result.value(QStringLiteral("value"));
        return decoded;
    }
    const auto error = result.value(QStringLiteral("error")).toObject();
    const auto details = error.value(QStringLiteral("details")).toObject();
    const auto code = details.value(QStringLiteral("remoteCode")).toString();
    static const QRegularExpression codePattern(QStringLiteral("^[A-Z][A-Z0-9_]{0,79}$"));
    decoded.code = codePattern.match(code).hasMatch() ? code : QStringLiteral("CONTROL_REJECTED");
    decoded.retryable = details.value(QStringLiteral("retryable")).toBool();
    // Never retain or surface upstream messages/details: they can contain secrets.
    return decoded;
}

bool RemoteProtocol::hostStatus(const QJsonValue &value, HostStatus *out)
{
    if (!value.isObject())
        return false;
    const auto object = value.toObject();
    HostStatus next;
    next.mode = object.value(QStringLiteral("mode")).toString();
    if ((next.mode != QStringLiteral("local") && next.mode != QStringLiteral("remote"))
        || !object.value(QStringLiteral("hostAuthorizationAvailable")).isBool())
        return false;
    next.name = object.value(QStringLiteral("deviceName")).toString().left(128);
    next.serverOrigin = serverOrigin(object.value(QStringLiteral("serverUrl")).toString());
    next.hostAvailable = object.value(QStringLiteral("hostAuthorizationAvailable")).toBool();
    if (next.hostAvailable) {
        if (!object.value(QStringLiteral("host")).isObject())
            return false;
        const auto host = object.value(QStringLiteral("host")).toObject();
        for (const auto *field : {"configured", "authorized", "online", "reconnecting", "accountRequired"}) {
            if (!host.value(QLatin1String(field)).isBool())
                return false;
        }
        next.configured = host.value(QStringLiteral("configured")).toBool();
        next.authorized = host.value(QStringLiteral("authorized")).toBool();
        next.online = host.value(QStringLiteral("online")).toBool();
        next.reconnecting = host.value(QStringLiteral("reconnecting")).toBool();
        next.accountRequired = host.value(QStringLiteral("accountRequired")).toBool();
        next.deviceId = host.value(QStringLiteral("deviceId")).toString().left(128);
        next.account = host.value(QStringLiteral("account")).toString().left(254);
        const auto error = host.value(QStringLiteral("error")).toString();
        // Only show a known explanation, not arbitrary error text.
        if (!error.isEmpty())
            next.errorCode = errorText(error);
        const auto devices = host.value(QStringLiteral("connectedClients"));
        next.devicesReported = devices.isArray();
        if ((!devices.isUndefined() && !devices.isArray())
            || !parseDevices(devices.toArray(), false, next.connectedDevices))
            return false;
        next.deviceRevocationAvailable = host.value(QStringLiteral("deviceRevocationAvailable")).toBool();
        if (next.deviceRevocationAvailable) {
            const auto trusted = host.value(QStringLiteral("trustedDevices"));
            if (!trusted.isArray() || !parseDevices(trusted.toArray(), true, next.trustedDevices))
                return false;
        }
    }
    *out = std::move(next);
    return true;
}

bool RemoteProtocol::activePairing(const QString &state)
{
    return state == QStringLiteral("created") || state == QStringLiteral("claimed")
        || state == QStringLiteral("approved");
}

bool RemoteProtocol::pairingView(const QJsonValue &value, PairingView *out,
                                 const PairingView *previous, bool renderQr)
{
    if (!value.isObject())
        return false;
    const auto object = value.toObject();
    PairingView next;
    next.sessionId = object.value(QStringLiteral("sessionId")).toString();
    if (QUuid(next.sessionId).isNull() || next.sessionId.size() != 36
        || !timestamp(object.value(QStringLiteral("expiresAt")))
        || !fingerprint(object.value(QStringLiteral("hostFingerprint")))
        || !object.value(QStringLiteral("canRetry")).isBool()
        || !object.value(QStringLiteral("localSaved")).isBool())
        return false;
    next.state = object.value(QStringLiteral("state")).toString();
    if (!activePairing(next.state) && next.state != QStringLiteral("completed")
        && next.state != QStringLiteral("failed") && next.state != QStringLiteral("cancelled")
        && next.state != QStringLiteral("expired"))
        return false;
    next.expiresAt = qint64(object.value(QStringLiteral("expiresAt")).toDouble());
    next.serverOrigin = serverOrigin(object.value(QStringLiteral("serverUrl")).toString());
    if (next.serverOrigin.isEmpty())
        return false;
    next.hostFingerprint = object.value(QStringLiteral("hostFingerprint")).toString();
    next.canRetry = object.value(QStringLiteral("canRetry")).toBool();
    next.localSaved = object.value(QStringLiteral("localSaved")).toBool();
    if ((next.localSaved && next.state != QStringLiteral("completed"))
        || (next.canRetry && !activePairing(next.state)))
        return false;
    const auto mobileValue = object.value(QStringLiteral("mobile"));
    if (!mobileValue.isUndefined()) {
        if (!mobileValue.isObject())
            return false;
        const auto mobile = mobileValue.toObject();
        if (!boundedString(mobile.value(QStringLiteral("deviceId")), 128, false)
            || !boundedString(mobile.value(QStringLiteral("name")), 128)
            || !fingerprint(mobile.value(QStringLiteral("fingerprint"))))
            return false;
        next.mobileId = mobile.value(QStringLiteral("deviceId")).toString();
        next.mobileName = mobile.value(QStringLiteral("name")).toString();
        next.mobileFingerprint = mobile.value(QStringLiteral("fingerprint")).toString();
    }
    if ((next.state == QStringLiteral("claimed") || next.state == QStringLiteral("approved")
         || next.state == QStringLiteral("completed")) && next.mobileId.isEmpty())
        return false;
    const auto reason = object.value(QStringLiteral("failureReason")).toString();
    if (!reason.isEmpty())
        next.failureReason = reason == QStringLiteral("verification_failed")
            ? QStringLiteral("The verification code was incorrect. This pairing is closed; scan a new code.")
            : errorText(reason);
    if (next.state == QStringLiteral("created")) {
        const auto payload = object.value(QStringLiteral("qrPayload"));
        if (!payload.isString() || !validQrPayload(payload.toString(), next))
            return false;
        auto bytes = payload.toString().toUtf8();
        next.qrDigest = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
        const bool sameSession = previous && previous->sessionId == next.sessionId;
        if (sameSession && !previous->qrDigest.isEmpty() && previous->qrDigest != next.qrDigest) {
            bytes.fill('\0');
            return false;
        }
        if (renderQr && next.expiresAt > QDateTime::currentMSecsSinceEpoch()) {
            if (sameSession && previous->qrDigest == next.qrDigest)
                next.qr = previous->qr;
            if (next.qr.isNull())
                next.qr = encodeQr(bytes);
            if (next.qr.isNull()) {
                bytes.fill('\0');
                return false;
            }
        }
        bytes.fill('\0');
    }
    *out = std::move(next);
    return true;
}

QImage RemoteProtocol::encodeQr(const QByteArray &payload)
{
    if (payload.isEmpty() || payload.size() > 8192)
        return {};
    const std::unique_ptr<QRcode, decltype(&QRcode_free)> code(
        QRcode_encodeData(int(payload.size()), reinterpret_cast<const unsigned char *>(payload.constData()),
                          0, QR_ECLEVEL_M), QRcode_free);
    if (!code)
        return {};
    constexpr int quiet = 4;
    QImage image(code->width + 2 * quiet, code->width + 2 * quiet, QImage::Format_RGB32);
    image.fill(Qt::white);
    for (int row = 0; row < code->width; ++row) {
        auto *pixels = reinterpret_cast<QRgb *>(image.scanLine(row + quiet));
        for (int column = 0; column < code->width; ++column) {
            if (code->data[row * code->width + column] & 1)
                pixels[column + quiet] = qRgb(0, 0, 0);
        }
    }
    return image;
}

QString RemoteProtocol::errorText(const QString &code)
{
    if (code == QStringLiteral("DEVICE_NOT_FOUND"))
        return QObject::tr("This device is no longer trusted by this Host. Refresh the device list.");
    if (code == QStringLiteral("DEVICE_IDENTITY_CHANGED"))
        return QObject::tr("The device identity has changed. Check the new fingerprint before confirming again.");
    if (code == QStringLiteral("PAIRING_UNSUPPORTED") || code == QStringLiteral("METHOD_NOT_ALLOWED")
        || code == QStringLiteral("METHOD_NOT_FOUND"))
        return QObject::tr("This Host or Remote service does not expose this operation. Update/configure the Remote plugin; no alternative authorization was attempted.");
    if (code == QStringLiteral("SERVER_NOT_CONFIGURED"))
        return QObject::tr("Configure the Remote service URL in the DSH Remote plugin before pairing.");
    if (code == QStringLiteral("PAIRING_ATTEMPT_USED"))
        return QObject::tr("The single verification attempt is already used. Refresh status and recover the original submission; do not enter another code.");
    if (code == QStringLiteral("PAIRING_NOT_FOUND") || code == QStringLiteral("PAIRING_CLOSED")
        || code == QStringLiteral("PAIRING_NOT_CLAIMED"))
        return QObject::tr("This pairing is not ready or is no longer available. Refresh its status before starting a new pairing.");
    if (code == QStringLiteral("RATE_LIMITED") || code == QStringLiteral("PAIRING_BUSY"))
        return QObject::tr("The service is rate-limiting requests. Wait, then refresh status before retrying.");
    if (code == QStringLiteral("PAIRING_ACCOUNT_CONFLICT") || code == QStringLiteral("PAIRING_DEVICE_CONFLICT")
        || code == QStringLiteral("PAIRING_IDENTITY_INVALID"))
        return QObject::tr("The device/account identity conflicts with this pairing. No identities were merged or transferred.");
    if (code == QStringLiteral("DEVICE_REVOKED") || code == QStringLiteral("AUTH_INVALID")
        || code == QStringLiteral("ACCOUNT_AUTH_REQUIRED") || code == QStringLiteral("AUTH_REQUIRED")
        || code == QStringLiteral("TOKEN_EXPIRED") || code == QStringLiteral("DEVICE_OWNERSHIP_REQUIRED"))
        return QObject::tr("Remote device authorization is missing, expired, or revoked. Authorize this Host again explicitly.");
    if (code == QStringLiteral("DEVICE_SCOPE_REQUIRED") || code == QStringLiteral("PAIRING_REQUIRED"))
        return QObject::tr("This device identity is not authorized for that operation. Device pairing does not grant account-wide permissions.");
    if (code == QStringLiteral("CONTROL_INVALID"))
        return QObject::tr("The Remote plugin returned an invalid or mismatched response. The result is unconfirmed; refresh status before retrying.");
    if (code == QStringLiteral("CONTROL_UNAVAILABLE"))
        return QObject::tr("The authenticated local Remote control service is unavailable. Ensure ds-harness-remote is enabled in this DSH instance.");
    if (code == QStringLiteral("PAIRING_CONNECTION_FAILED") || code == QStringLiteral("AUTHORIZATION_SYNC_PENDING"))
        return QObject::tr("The pairing result is not yet known. Refresh status or recover the original submission; never guess another code.");
    return QObject::tr("The Remote operation failed. Refresh status before retrying; a submitted change may already have taken effect.");
}
