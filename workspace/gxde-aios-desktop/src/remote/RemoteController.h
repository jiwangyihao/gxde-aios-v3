#pragma once

#include "RemoteProtocol.h"
#include <QDeadlineTimer>
#include <QObject>
#include <QTimer>
#include <functional>

class DshTransport;

class RemoteController : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool active READ active WRITE setActive NOTIFY changed)
    Q_PROPERTY(QString actionScope READ actionScope NOTIFY changed)
    Q_PROPERTY(bool authenticated READ authenticated NOTIFY changed)
    Q_PROPERTY(bool localManagement READ localManagement NOTIFY changed)
    Q_PROPERTY(bool available READ available NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool hostAvailable READ hostAvailable NOTIFY changed)
    Q_PROPERTY(bool hostConfigured READ hostConfigured NOTIFY changed)
    Q_PROPERTY(bool hostAuthorized READ hostAuthorized NOTIFY changed)
    Q_PROPERTY(bool online READ online NOTIFY changed)
    Q_PROPERTY(bool reconnecting READ reconnecting NOTIFY changed)
    Q_PROPERTY(bool devicesReported READ devicesReported NOTIFY changed)
    Q_PROPERTY(QVariantList devices READ devices NOTIFY changed)
    Q_PROPERTY(bool deviceRevocationAvailable READ deviceRevocationAvailable NOTIFY changed)
    Q_PROPERTY(QVariantList trustedDevices READ trustedDevices NOTIFY changed)
    Q_PROPERTY(bool canRevokeDevice READ canRevokeDevice NOTIFY changed)
    Q_PROPERTY(QString hostName READ hostName NOTIFY changed)
    Q_PROPERTY(QString hostDeviceId READ hostDeviceId NOTIFY changed)
    Q_PROPERTY(QString account READ account NOTIFY changed)
    Q_PROPERTY(QString serverOrigin READ serverOrigin NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
    Q_PROPERTY(QString errorText READ errorText NOTIFY changed)
    Q_PROPERTY(QString notice READ notice NOTIFY changed)
    Q_PROPERTY(QString updatedAt READ updatedAt NOTIFY changed)
    Q_PROPERTY(bool pairingSupported READ pairingSupported NOTIFY changed)
    Q_PROPERTY(QString pairingState READ pairingState NOTIFY changed)
    Q_PROPERTY(QString pairingStatus READ pairingStatus NOTIFY changed)
    Q_PROPERTY(QString hostFingerprint READ hostFingerprint NOTIFY changed)
    Q_PROPERTY(QString mobileName READ mobileName NOTIFY changed)
    Q_PROPERTY(QString mobileDeviceId READ mobileDeviceId NOTIFY changed)
    Q_PROPERTY(QString mobileFingerprint READ mobileFingerprint NOTIFY changed)
    Q_PROPERTY(int secondsRemaining READ secondsRemaining NOTIFY changed)
    Q_PROPERTY(bool hasQr READ hasQr NOTIFY changed)
    Q_PROPERTY(bool canStartPairing READ canStartPairing NOTIFY changed)
    Q_PROPERTY(bool canConfirmPairing READ canConfirmPairing NOTIFY changed)
    Q_PROPERTY(bool canRecoverPairing READ canRecoverPairing NOTIFY changed)
    Q_PROPERTY(bool canCancelPairing READ canCancelPairing NOTIFY changed)
    Q_PROPERTY(bool canReconnectHost READ canReconnectHost NOTIFY changed)
    Q_PROPERTY(bool canSignOut READ canSignOut NOTIFY changed)
public:
    using Callback = std::function<void(QJsonValue, QString)>;
    // The sender is authority-bound and must honor owner lifetime, as DshTransport does.
    using Sender = std::function<void(const QUrl &, const QJsonObject &, QObject *, Callback)>;
    explicit RemoteController(DshTransport *transport, QObject *parent = nullptr);
    explicit RemoteController(Sender sender, QObject *parent = nullptr);
    ~RemoteController() override;

    void start();
    void setConnectionState(bool authenticated, bool local);
    bool active() const { return m_active; }
    QString actionScope() const { return QString::number(m_actionRevision); }
    void setActive(bool active);
    bool authenticated() const { return m_authenticated; }
    bool localManagement() const { return m_local; }
    bool available() const { return m_available; }
    bool busy() const { return m_refreshing || m_mutating; }
    bool hostAvailable() const { return m_available && m_host.hostAvailable; }
    bool hostConfigured() const { return hostAvailable() && m_host.configured; }
    bool hostAuthorized() const { return hostAvailable() && m_host.authorized; }
    bool online() const { return hostAvailable() && m_host.online; }
    bool reconnecting() const { return hostAvailable() && m_host.reconnecting; }
    bool devicesReported() const { return hostAvailable() && m_host.devicesReported; }
    QVariantList devices() const { return m_available ? m_host.connectedDevices : QVariantList{}; }
    bool deviceRevocationAvailable() const { return hostAvailable() && m_host.deviceRevocationAvailable; }
    QVariantList trustedDevices() const { return deviceRevocationAvailable() ? m_host.trustedDevices : QVariantList{}; }
    bool canRevokeDevice() const { return readyForAction() && deviceRevocationAvailable(); }
    QString hostName() const { return m_host.name; }
    QString hostDeviceId() const { return m_host.deviceId; }
    QString account() const { return m_host.account; }
    QString serverOrigin() const { return m_serverOrigin.toDisplayString(QUrl::RemovePassword); }
    QString statusText() const;
    QString errorText() const { return m_error; }
    QString notice() const { return m_notice; }
    QString updatedAt() const { return m_updatedAt; }
    bool pairingSupported() const { return m_pairingSupported; }
    QString pairingState() const { return m_pairing.state; }
    QString pairingStatus() const;
    QString hostFingerprint() const { return m_pairing.hostFingerprint; }
    QString mobileName() const { return m_pairing.mobileName; }
    QString mobileDeviceId() const { return m_pairing.mobileId; }
    QString mobileFingerprint() const { return m_pairing.mobileFingerprint; }
    int secondsRemaining() const;
    bool hasQr() const { return !m_pairing.qr.isNull(); }
    const QImage &qrImage() const { return m_pairing.qr; }
    bool canStartPairing() const;
    bool canConfirmPairing() const;
    bool canRecoverPairing() const;
    bool canCancelPairing() const;
    bool canReconnectHost() const { return readyForAction() && hostConfigured() && hostAuthorized(); }
    bool canSignOut() const { return readyForAction() && hostAvailable(); }

    Q_INVOKABLE void refresh();
    // True means dispatch started, not that the service confirmed success.
    // UI consent must stay open (and its input intact) when these return false.
    Q_INVOKABLE bool startPairing(const QString &scope);
    Q_INVOKABLE bool confirmPairing(const QString &scope, QString verificationCode);
    Q_INVOKABLE bool recoverPairing(const QString &scope);
    Q_INVOKABLE bool cancelPairing(const QString &scope);
    Q_INVOKABLE bool reconnectHost(const QString &scope);
    Q_INVOKABLE bool revokeDevice(const QString &scope, const QString &deviceId, const QString &fingerprint);
    Q_INVOKABLE bool signOutRemote(const QString &scope);
    Q_INVOKABLE void clearError();
    Q_INVOKABLE void refreshSessionState();
signals:
    void changed();
    void qrChanged();
    void sessionStateRefreshRequested();
private:
    using ControlCallback = std::function<void(const RemoteProtocol::Reply &)>;
    void control(const QString &method, const QJsonObject &payload, ControlCallback done);
    void beginRefresh(bool explicitRequest);
    void updateServerOrigin(const QUrl &origin);
    void refreshSettings();
    void refreshPairing();
    void finishRefresh(bool success);
    void mutation(const QString &method, const QJsonObject &payload, bool pairingAction);
    bool acceptHost(const QJsonValue &value);
    bool acceptPairing(const QJsonValue &value, bool allowReplacement);
    bool readyForAction() const;
    bool acceptsActionScope(const QString &scope);
    void unavailable(const QString &code);
    void pairingFailure(const QString &code);
    void schedulePoll();
    void clearPairing();
    void clearQr();
    void expireDisplay();
    void reset();

    Sender m_sender;
    QTimer m_poll;
    QTimer m_expiry;
    QDeadlineTimer m_pairingDeadline;
    RemoteProtocol::HostStatus m_host;
    RemoteProtocol::PairingView m_pairing;
    QUrl m_serverOrigin;
    QString m_error;
    QString m_notice;
    QString m_updatedAt;
    quint64 m_epoch = 0;
    quint64 m_actionRevision = 0;
    quint64 m_rpcId = 0;
    int m_failures = 0;
    bool m_active = true;
    bool m_started = false;
    bool m_authenticated = false;
    bool m_local = false;
    bool m_available = false;
    bool m_refreshing = false;
    bool m_mutating = false;
    bool m_pairingProbed = false;
    bool m_pairingSupported = false;
    bool m_pairingReachable = false;
    bool m_submissionLocked = false;
    bool m_startUnknown = false;
    bool m_cancelRequested = false;
    bool m_errorFromRead = false;
};
