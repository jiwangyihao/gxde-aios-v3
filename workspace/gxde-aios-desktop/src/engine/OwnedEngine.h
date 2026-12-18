#pragma once

#include "preferences/McpStdioSettings.h"
#include <QJsonObject>
#include <QObject>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QTimer>

class ChatEngine;
class DshTransport;
class QQuickItem;

// Lifecycle authority is the QProcess created here, never a transport URL or PID.
// The transport and chat engine must use connectionRequested/sessionInventoryReady
// at their public connection and authoritative-inventory boundaries respectively.
class OwnedEngine final : public QObject
{
    Q_OBJECT
    Q_PROPERTY(bool canStart READ canStart NOTIFY changed)
    Q_PROPERTY(bool canRestart READ canRestart NOTIFY changed)
    Q_PROPERTY(bool canStop READ canStop NOTIFY changed)
    Q_PROPERTY(bool browserUseSupported READ browserUseSupported NOTIFY changed)
    Q_PROPERTY(bool browserUseEnabled READ browserUseEnabled WRITE setBrowserUseEnabled NOTIFY changed)
    Q_PROPERTY(bool computerUseSupported READ computerUseSupported NOTIFY changed)
    Q_PROPERTY(bool computerUseEnabled READ computerUseEnabled WRITE setComputerUseEnabled NOTIFY changed)
    Q_PROPERTY(bool checkingComputerUse READ checkingComputerUse NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
public:
    explicit OwnedEngine(DshTransport *transport, ChatEngine *engine, QObject *parent = nullptr);
    ~OwnedEngine() override;

    // Includes startup/shutdown and children detached from the current connection.
    bool hasProcess() const { return !m_process.isNull(); }
    bool canStart() const;
    bool canRestart() const;
    bool canStop() const;
    QString localMcpHome() const;
    bool browserUseSupported() const { return m_browserUseSupported; }
    bool browserUseEnabled() const { return m_browserUseEnabled; }
    void setBrowserUseEnabled(bool enabled);
    bool computerUseSupported() const { return m_computerUseSupported; }
    bool computerUseEnabled() const { return m_computerUseEnabled; }
    bool checkingComputerUse() const { return m_probe != nullptr; }
    void setComputerUseEnabled(bool enabled);
    Q_INVOKABLE void refreshCapabilities();
    QString statusText() const;
    QString mcpStartupFailure(const QByteArray &fingerprint) const;

    Q_INVOKABLE void start();
    Q_INVOKABLE void stop();
    Q_INVOKABLE void restart();
    // False means there is no proven shared filesystem; use the host-path form instead.
    Q_INVOKABLE bool chooseWorkspaceDirectory(QQuickItem *opener, const QString &startDirectory);

signals:
    void changed();

private:
    enum class Phase { Idle, Checking, Starting, Connecting, Running, Stopping, StopFailed };
    QString readInstallation();
    void checkComputerUse();
    void cancelProbe();
    bool prepareLaunch(bool restarting = false);
    void launch();
    void startProcess();
    void revokeConnection();
    void disconnectOwned();
    void readOutput(QProcess *process, quint64 generation);
    void readyLine();
    void inventoryReady(quint64 connectionEpoch);
    void fail(QString message);
    void requestStop(QString result);
    void terminateChild();
    void finish(QProcess *process, quint64 generation, int code, QProcess::ExitStatus status);
    void clearLine();
    void setStatus(QString status);
    bool sharesWorkspaceDirectories() const;
    QString runningStatus() const;

    QPointer<DshTransport> m_transport;
    QPointer<ChatEngine> m_engine;
    QPointer<QProcess> m_process;
    QTimer m_startup, m_shutdown;
    QProcessEnvironment m_environment;
    QString m_node, m_cli, m_workingDirectory;
    McpStdioSettings::LaunchOverlay m_mcpOverlay;
    QString m_status, m_restoreSession, m_stopResult;
    QByteArray m_line, m_previousTokenHash;
    Phase m_phase = Phase::Idle;
    quint64 m_generation = 0, m_inventoryFloor = 0;
    qint64 m_startupBytes = 0;
    bool m_allowConnect = false, m_connectionOwned = false;
    bool m_expectedConnectionRequest = false, m_connectionCallActive = false;
    bool m_restartPending = false, m_terminateSent = false, m_forcedStop = false;
    bool m_drainScheduled = false;
    bool m_browserUseSupported = false, m_browserUseEnabled = false;
    bool m_computerUseSupported = false, m_computerUseEnabled = false;
    QJsonObject m_computerUseIdentity;
    QProcess *m_probe = nullptr;
};
