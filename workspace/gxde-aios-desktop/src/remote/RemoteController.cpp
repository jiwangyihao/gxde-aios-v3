#include "RemoteController.h"
#include "net/DshTransport.h"

#include <QDateTime>
#include <QPointer>
#include <QRegularExpression>
#include <utility>

RemoteController::RemoteController(DshTransport *transport, QObject *parent)
    : RemoteController([bound = QPointer<DshTransport>(transport)](
          const QUrl &path, const QJsonObject &body, QObject *owner, Callback done) {
          if (!bound) {
              done({}, QStringLiteral("unavailable"));
              return;
          }
          bound->json(QByteArrayLiteral("POST"), path, body, owner, std::move(done));
      }, parent)
{
    if (!transport)
        return;
    const auto sync = [this, transport] {
        setConnectionState(transport->authenticated(), RemoteProtocol::isLoopback(transport->origin()));
    };
    connect(transport, &DshTransport::authenticatedChanged, this, sync);
    connect(transport, &DshTransport::authReady, this, sync);
    connect(transport, &DshTransport::hostReset, this, &RemoteController::reset);
    connect(transport, &QObject::destroyed, this, &RemoteController::reset);
    sync();
}

RemoteController::RemoteController(Sender sender, QObject *parent)
    : QObject(parent), m_sender(std::move(sender))
{
    m_poll.setSingleShot(true);
    connect(&m_poll, &QTimer::timeout, this, [this] { beginRefresh(false); });
    m_expiry.setInterval(1000);
    connect(&m_expiry, &QTimer::timeout, this, &RemoteController::expireDisplay);
}

RemoteController::~RemoteController()
{
    clearQr();
}

void RemoteController::start()
{
    if (m_started)
        return;
    m_started = true;
    beginRefresh(false);
}

void RemoteController::reset()
{
    ++m_epoch;
    ++m_actionRevision;
    m_poll.stop();
    m_expiry.stop();
    m_authenticated = false;
    m_local = false;
    m_available = false;
    m_refreshing = false;
    m_mutating = false;
    m_pairingProbed = false;
    m_pairingSupported = false;
    m_pairingReachable = false;
    m_failures = 0;
    m_error.clear();
    m_notice.clear();
    m_errorFromRead = false;
    m_updatedAt.clear();
    m_serverOrigin.clear();
    m_host = {};
    clearPairing();
    emit changed();
}

void RemoteController::setConnectionState(bool authenticated, bool local)
{
    if (m_authenticated == authenticated && m_local == local)
        return;
    reset();
    m_authenticated = authenticated;
    m_local = local;
    emit changed();
    if (m_started)
        beginRefresh(false);
}

void RemoteController::setActive(bool active)
{
    if (m_active == active)
        return;
    m_active = active;
    if (!active) {
        ++m_actionRevision;
        m_poll.stop();
        clearQr();
    }
    emit changed();
    if (active)
        beginRefresh(false);
    else
        schedulePoll(); // Keep the workspace status badge live, without polling pairing secrets.
}

bool RemoteController::readyForAction() const
{
    return m_started && m_active && m_authenticated && m_local && m_available && !busy();
}

QString RemoteController::statusText() const
{
    if (!m_authenticated)
        return tr("Sign in to the local DSH instance to manage Remote.");
    if (!m_local)
        return tr("Host management is restricted to the authenticated DSH instance on this computer (loopback). A remote DSH connection cannot confirm a Host pairing here.");
    if (!m_available)
        return tr("Remote control service unavailable; Host online state is unknown.");
    if (!m_host.hostAvailable)
        return tr("The Remote control route is available, but no Host runtime is available. Enable/configure ds-harness-remote in this DSH profile.");
    if (!m_host.configured)
        return tr("Host is not configured. Set the Remote service URL in the DSH plugin settings.");
    if (!m_host.errorCode.isEmpty())
        return m_host.errorCode;
    if (m_host.reconnecting)
        return tr("Host is reconnecting to the Remote service.");
    if (m_host.online)
        return tr("Host is online on the Remote service.");
    if (!m_host.authorized || m_host.accountRequired)
        return tr("Host is not authorized. Pair a phone or authorize it in the Remote plugin.");
    return tr("Host is authorized but currently offline.");
}

int RemoteController::secondsRemaining() const
{
    if (m_pairing.sessionId.isEmpty() || !RemoteProtocol::activePairing(m_pairing.state))
        return 0;
    return int(qMax<qint64>(0, (m_pairingDeadline.remainingTime() + 999) / 1000));
}

QString RemoteController::pairingStatus() const
{
    if (m_pairing.sessionId.isEmpty())
        return m_startUnknown
            ? tr("Creating the pairing may have succeeded. Refresh status before creating another code.")
            : tr("No active pairing. A new code is created only when you request it.");
    if (RemoteProtocol::activePairing(m_pairing.state) && secondsRemaining() == 0)
        return tr("The local pairing deadline has elapsed. The QR and confirmation are disabled; refresh to obtain the service's final state.");
    if (m_cancelRequested && RemoteProtocol::activePairing(m_pairing.state))
        return tr("Cancellation is not yet confirmed. The QR is hidden; check status or explicitly retry cancellation.");
    if (m_pairing.state == QStringLiteral("created"))
        return tr("Scan with DSH Go, verify this Host fingerprint on the phone, then confirm on the phone.");
    if (m_pairing.state == QStringLiteral("claimed")) {
        if (m_submissionLocked)
            return m_pairing.canRetry
                ? tr("A verification submission is already recorded. Recover that exact submission; do not enter another code.")
                : tr("The verification result is unknown. Refresh status; do not submit a different code.");
        return tr("The phone has claimed this code. Compare its identity below and enter the eight digits shown on that phone.");
    }
    if (m_pairing.state == QStringLiteral("approved"))
        return tr("The verification code was accepted, but device binding is not complete. Recover the original submission to finish; access has not yet been granted.");
    if (m_pairing.state == QStringLiteral("completed"))
        return m_pairing.localSaved
            ? tr("Device binding completed and the plugin saved the Host authorization. Tool approvals remain separate.")
            : tr("The service completed binding, but the plugin has not confirmed saving the Host authorization. Refresh status to check it.");
    if (m_pairing.state == QStringLiteral("failed"))
        return m_pairing.failureReason.isEmpty()
            ? tr("Pairing failed. A new pairing requires a new scan and confirmation.") : m_pairing.failureReason;
    if (m_pairing.state == QStringLiteral("cancelled"))
        return tr("Pairing was cancelled by the service. No new device authorization was completed.");
    return tr("Pairing expired. Create a new code to start again.");
}

bool RemoteController::canStartPairing() const
{
    return readyForAction() && hostConfigured() && m_pairingSupported && !m_startUnknown
        && (!RemoteProtocol::activePairing(m_pairing.state) || secondsRemaining() == 0);
}

bool RemoteController::canConfirmPairing() const
{
    return readyForAction() && m_pairingReachable && !m_submissionLocked && !m_cancelRequested
        && m_pairing.state == QStringLiteral("claimed") && secondsRemaining() > 0;
}

bool RemoteController::canRecoverPairing() const
{
    return readyForAction() && m_pairingReachable && !m_cancelRequested
        && m_pairing.canRetry && RemoteProtocol::activePairing(m_pairing.state) && secondsRemaining() > 0;
}

bool RemoteController::canCancelPairing() const
{
    return readyForAction() && !m_pairing.sessionId.isEmpty()
        && RemoteProtocol::activePairing(m_pairing.state);
}

void RemoteController::control(const QString &method, const QJsonObject &payload, ControlCallback done)
{
    if (!m_sender) {
        RemoteProtocol::Reply failure;
        failure.code = QStringLiteral("CONTROL_UNAVAILABLE");
        done(failure);
        return;
    }
    const QString id = QStringLiteral("gxde-remote-%1").arg(++m_rpcId);
    const auto epoch = m_epoch;
    m_sender(QUrl(QStringLiteral("/ds-harness-remote/") + method),
             RemoteProtocol::request(method, payload, id), this,
             [guard = QPointer<RemoteController>(this), epoch, id, done = std::move(done)](
                 QJsonValue value, QString error) {
                 if (!guard || epoch != guard->m_epoch)
                     return;
                 if (!error.isEmpty()) {
                     RemoteProtocol::Reply failure;
                     failure.code = QStringLiteral("CONTROL_UNAVAILABLE");
                     failure.retryable = true;
                     done(failure);
                     return;
                 }
                 done(RemoteProtocol::reply(value, id));
             });
}

void RemoteController::refresh()
{
    beginRefresh(true);
}

void RemoteController::beginRefresh(bool explicitRequest)
{
    if (!m_started || !m_authenticated || !m_local || busy())
        return;
    m_poll.stop();
    if (explicitRequest) {
        m_pairingProbed = false;
        m_error.clear();
        m_errorFromRead = false;
    }
    m_refreshing = true;
    emit changed();
    control(QStringLiteral("status"), {}, [this](const RemoteProtocol::Reply &result) {
        if (!result.ok || !acceptHost(result.value)) {
            unavailable(result.ok ? QStringLiteral("CONTROL_INVALID") : result.code);
            finishRefresh(false);
            return;
        }
        refreshSettings();
    });
}

bool RemoteController::acceptHost(const QJsonValue &value)
{
    RemoteProtocol::HostStatus next;
    if (!RemoteProtocol::hostStatus(value, &next))
        return false;
    if ((!next.configured || !next.authorized) && m_pairing.state == QStringLiteral("completed")) {
        clearPairing();
        m_notice.clear();
    }
    if (m_host.deviceId != next.deviceId) {
        ++m_actionRevision;
        if (!m_host.deviceId.isEmpty())
            clearPairing();
    }
    if (m_host.deviceRevocationAvailable != next.deviceRevocationAvailable
        || m_host.trustedDevices != next.trustedDevices || m_host.account != next.account)
        ++m_actionRevision;
    updateServerOrigin(next.serverOrigin);
    m_host = std::move(next);
    m_available = true;
    m_updatedAt = QDateTime::currentDateTime().toString(Qt::ISODate);
    emit changed();
    return true;
}

void RemoteController::updateServerOrigin(const QUrl &origin)
{
    if (origin.isEmpty() || origin == m_serverOrigin)
        return;
    ++m_actionRevision;
    if (!m_serverOrigin.isEmpty()) {
        clearPairing();
        m_pairingProbed = false;
        m_pairingSupported = false;
        m_pairingReachable = false;
        m_notice.clear();
        m_error.clear();
        m_errorFromRead = false;
    }
    m_serverOrigin = origin;
}

void RemoteController::refreshSettings()
{
    if (!m_active) {
        finishRefresh(true);
        return;
    }
    control(QStringLiteral("settings.get"), {}, [this](const RemoteProtocol::Reply &result) {
        if (result.ok && result.value.isObject()) {
            const auto settings = result.value.toObject();
            const auto config = settings.value(QStringLiteral("config")).toObject();
            const auto origin = RemoteProtocol::serverOrigin(config.value(QStringLiteral("serverUrl")).toString());
            updateServerOrigin(origin);
            const auto name = settings.value(QStringLiteral("deviceName")).toString();
            if (!name.isEmpty())
                m_host.name = name.left(128);
        } else {
            m_error = RemoteProtocol::errorText(result.ok ? QStringLiteral("CONTROL_INVALID") : result.code);
            m_errorFromRead = false;
        }
        refreshPairing();
    });
}

void RemoteController::refreshPairing()
{
    if (!m_active || !hostConfigured() || (m_pairingProbed && !m_pairingSupported)) {
        finishRefresh(true);
        return;
    }
    control(QStringLiteral("host.pairing.status"), {}, [this](const RemoteProtocol::Reply &result) {
        if (!result.ok) {
            pairingFailure(result.code);
            m_errorFromRead = true;
            finishRefresh(false);
            return;
        }
        m_pairingSupported = true;
        m_pairingReachable = true;
        // A historical completion cannot restore a Host authorization lost since pairing.
        const bool stale = !hostAuthorized()
            && result.value.toObject().value(QStringLiteral("state")) == QStringLiteral("completed");
        if (!acceptPairing(stale ? QJsonValue(QJsonValue::Null) : result.value, true)) {
            pairingFailure(QStringLiteral("CONTROL_INVALID"));
            m_errorFromRead = true;
            finishRefresh(false);
            return;
        }
        finishRefresh(true);
    });
}

void RemoteController::finishRefresh(bool success)
{
    m_refreshing = false;
    if (success) {
        m_failures = 0;
        if (m_errorFromRead) {
            m_error.clear();
            m_errorFromRead = false;
        }
    } else {
        m_failures = qMin(m_failures + 1, 4);
    }
    emit changed();
    schedulePoll();
}

void RemoteController::schedulePoll()
{
    if (!m_authenticated || !m_local || !m_started || busy())
        return;
    const int delay = m_failures ? qMin(30000, 2500 * (1 << m_failures))
        : !m_active ? 15000 : RemoteProtocol::activePairing(m_pairing.state) || m_startUnknown ? 2500 : 5000;
    m_poll.start(delay);
}

bool RemoteController::acceptPairing(const QJsonValue &value, bool allowReplacement)
{
    if (value.isNull() || value.isUndefined()) {
        if (!m_pairing.sessionId.isEmpty() && RemoteProtocol::activePairing(m_pairing.state))
            m_notice = tr("The plugin no longer reports this pairing session. Completion or revocation is unconfirmed. Check this Host’s trusted devices.");
        if (m_pairing.state != QStringLiteral("completed") || !m_pairing.localSaved)
            clearPairing();
        m_startUnknown = false;
        return true;
    }
    RemoteProtocol::PairingView next;
    if (!RemoteProtocol::pairingView(value, &next, &m_pairing, m_active && !m_cancelRequested)
        || (!m_serverOrigin.isEmpty() && next.serverOrigin != m_serverOrigin)
        || next.expiresAt > QDateTime::currentMSecsSinceEpoch() + 240000)
        return false;
    const bool same = next.sessionId == m_pairing.sessionId;
    if (!same && !allowReplacement)
        return false;
    if (same) {
        if (next.expiresAt != m_pairing.expiresAt || next.serverOrigin != m_pairing.serverOrigin
            || next.hostFingerprint != m_pairing.hostFingerprint
            || (!m_pairing.mobileId.isEmpty()
                && (next.mobileId != m_pairing.mobileId || next.mobileFingerprint != m_pairing.mobileFingerprint)))
            return false;
        const auto rank = [](const QString &state) {
            if (state == QStringLiteral("created")) return 1;
            if (state == QStringLiteral("claimed")) return 2;
            if (state == QStringLiteral("approved")) return 3;
            return 4;
        };
        if (rank(next.state) < rank(m_pairing.state)
            || (rank(m_pairing.state) == 4 && next.state != m_pairing.state))
            return false;
    } else {
        ++m_actionRevision;
        m_submissionLocked = false;
        m_cancelRequested = false;
        m_pairingDeadline = QDeadlineTimer(qMax<qint64>(0, next.expiresAt - QDateTime::currentMSecsSinceEpoch()));
    }
    const bool completedNow = next.state == QStringLiteral("completed") && next.localSaved
        && (!same || !m_pairing.localSaved);
    if (next.canRetry || next.state == QStringLiteral("approved"))
        m_submissionLocked = true;
    const bool qrChangedNow = next.qr.cacheKey() != m_pairing.qr.cacheKey();
    if (qrChangedNow)
        clearQr();
    m_pairing = std::move(next);
    m_serverOrigin = m_pairing.serverOrigin;
    m_startUnknown = false;
    m_pairingReachable = true;
    if (!m_active || m_cancelRequested || secondsRemaining() == 0)
        clearQr();
    if (RemoteProtocol::activePairing(m_pairing.state) && secondsRemaining() > 0)
        m_expiry.start();
    else
        m_expiry.stop();
    if (qrChangedNow)
        emit qrChanged();
    if (completedNow)
        emit sessionStateRefreshRequested();
    return true;
}

void RemoteController::unavailable(const QString &code)
{
    m_available = false;
    ++m_actionRevision;
    m_pairingReachable = false;
    clearQr();
    m_error = RemoteProtocol::errorText(code);
    m_errorFromRead = true;
}

void RemoteController::pairingFailure(const QString &code)
{
    m_pairingReachable = false;
    clearQr();
    if (code == QStringLiteral("METHOD_NOT_ALLOWED") || code == QStringLiteral("METHOD_NOT_FOUND")
        || code == QStringLiteral("PAIRING_UNSUPPORTED")) {
        m_pairingProbed = true;
        m_pairingSupported = false;
    }
    m_error = RemoteProtocol::errorText(code);
}

void RemoteController::mutation(const QString &method, const QJsonObject &payload, bool pairingAction)
{
    m_poll.stop();
    m_mutating = true;
    m_error.clear();
    m_errorFromRead = false;
    m_notice.clear();
    emit changed();
    const auto targetId = payload.value(QStringLiteral("deviceId"));
    control(method, payload, [this, method, pairingAction, targetId](const RemoteProtocol::Reply &result) {
        bool accepted = result.ok;
        if (accepted && pairingAction) {
            // A mutation must return its specific HostPairingView, never an absent value.
            accepted = result.value.isObject()
                && acceptPairing(result.value, method == QStringLiteral("host.pairing.start"));
        } else if (accepted && method == QStringLiteral("host.device.revoke")) {
            const auto receipt = result.value.toObject();
            accepted = receipt.value(QStringLiteral("deviceId")) == targetId
                && receipt.value(QStringLiteral("revoked")).toBool();
        }
        if (!accepted) {
            const auto code = result.ok ? QStringLiteral("CONTROL_INVALID") : result.code;
            if (pairingAction)
                pairingFailure(code);
            else
                m_error = RemoteProtocol::errorText(code);
            m_notice = tr("The action was not confirmed. Refresh status to check the result before retrying.");
        } else if (method == QStringLiteral("host.device.revoke")) {
            m_notice = tr("This Host revoked access for the selected device. Refreshing trusted devices.");
        } else if (method == QStringLiteral("settings.logout")) {
            clearPairing();
            m_available = false;
            m_notice = tr("Remote sign-out completed. Refreshing Host status. DSH login and tool decisions were not changed.");
        } else if (method == QStringLiteral("host.reconnect")) {
            m_notice = tr("The plugin accepted the Host reconnect request. Waiting for its reported online state.");
        } else {
            m_notice = pairingStatus();
        }
        m_mutating = false;
        emit changed();
        // Even an unknown outcome can have changed server-side state. Reconcile
        // the real DSH engine; never synthesize a tool-approval result here.
        emit sessionStateRefreshRequested();
        beginRefresh(false);
        schedulePoll();
    });
}

bool RemoteController::acceptsActionScope(const QString &scope)
{
    if (scope == actionScope())
        return true;
    m_error = tr("The Host or pairing changed while this action was being reviewed. Check the current identities and confirm again. No action was sent.");
    emit changed();
    return false;
}

bool RemoteController::startPairing(const QString &scope)
{
    if (!acceptsActionScope(scope) || !canStartPairing())
        return false;
    m_startUnknown = true;
    mutation(QStringLiteral("host.pairing.start"), {}, true);
    return true;
}

bool RemoteController::confirmPairing(const QString &scope, QString verificationCode)
{
    if (!acceptsActionScope(scope) || !canConfirmPairing())
        return false;
    static const QRegularExpression codePattern(QStringLiteral("^[0-9]{8}$"));
    if (!codePattern.match(verificationCode).hasMatch()) {
        m_error = tr("Enter exactly eight ASCII digits from the phone, including leading zeros. No submission was sent.");
        emit changed();
        return false;
    }
    // The plugin persists the one submission before contacting the service.
    // Never store a code here, and never unlock the field after an ambiguous reply.
    m_submissionLocked = true;
    m_pairing.canRetry = false;
    mutation(QStringLiteral("host.pairing.confirm"),
             {{QStringLiteral("sessionId"), m_pairing.sessionId},
              {QStringLiteral("verificationCode"), verificationCode}}, true);
    verificationCode.fill(QChar(0));
    return true;
}

bool RemoteController::recoverPairing(const QString &scope)
{
    if (!acceptsActionScope(scope) || !canRecoverPairing())
        return false;
    m_submissionLocked = true;
    // Omission of verificationCode asks the plugin to reuse its frozen bytes
    // and submissionId; sending a new code here is explicitly forbidden upstream.
    mutation(QStringLiteral("host.pairing.confirm"),
             {{QStringLiteral("sessionId"), m_pairing.sessionId}}, true);
    return true;
}

bool RemoteController::cancelPairing(const QString &scope)
{
    if (!acceptsActionScope(scope) || !canCancelPairing())
        return false;
    m_cancelRequested = true;
    clearQr();
    mutation(QStringLiteral("host.pairing.cancel"),
             {{QStringLiteral("sessionId"), m_pairing.sessionId}}, true);
    return true;
}

bool RemoteController::reconnectHost(const QString &scope)
{
    if (!acceptsActionScope(scope) || !canReconnectHost())
        return false;
    mutation(QStringLiteral("host.reconnect"), {}, false);
    return true;
}

bool RemoteController::revokeDevice(const QString &scope, const QString &deviceId, const QString &fingerprint)
{
    if (!acceptsActionScope(scope) || !canRevokeDevice())
        return false;
    QString error = QStringLiteral("DEVICE_NOT_FOUND");
    for (const auto &entry : std::as_const(m_host.trustedDevices)) {
        const auto device = entry.toMap();
        if (device.value(QStringLiteral("deviceId")).toString() != deviceId)
            continue;
        if (device.value(QStringLiteral("fingerprint")).toString() != fingerprint) {
            error = QStringLiteral("DEVICE_IDENTITY_CHANGED");
            break;
        }
        mutation(QStringLiteral("host.device.revoke"), {{QStringLiteral("deviceId"), deviceId},
                                                       {QStringLiteral("fingerprint"), fingerprint}}, false);
        return true;
    }
    m_error = RemoteProtocol::errorText(error);
    emit changed();
    return false;
}

bool RemoteController::signOutRemote(const QString &scope)
{
    if (!acceptsActionScope(scope) || !canSignOut())
        return false;
    m_cancelRequested = true;
    clearQr();
    // This endpoint signs out BOTH Remote roles and asks the service to revoke
    // them. It is deliberately not presented as per-phone membership revocation.
    mutation(QStringLiteral("settings.logout"), {}, false);
    return true;
}

void RemoteController::clearError()
{
    m_error.clear();
    m_errorFromRead = false;
    emit changed();
}

void RemoteController::refreshSessionState()
{
    emit sessionStateRefreshRequested();
}

void RemoteController::clearQr()
{
    if (m_pairing.qr.isNull())
        return;
    m_pairing.qr.fill(Qt::white);
    m_pairing.qr = {};
    emit qrChanged();
}

void RemoteController::clearPairing()
{
    if (!m_pairing.sessionId.isEmpty())
        ++m_actionRevision;
    clearQr();
    m_expiry.stop();
    m_pairing = {};
    m_pairingDeadline = QDeadlineTimer();
    m_submissionLocked = false;
    m_cancelRequested = false;
    m_startUnknown = false;
}

void RemoteController::expireDisplay()
{
    if (secondsRemaining() == 0) {
        clearQr();
        m_expiry.stop();
    }
    emit changed();
}
