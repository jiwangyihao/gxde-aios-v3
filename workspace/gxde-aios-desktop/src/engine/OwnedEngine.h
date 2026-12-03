#pragma once

#include <QObject>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QTimer>

class ChatEngine;
class DshTransport;

// Lifecycle authority is the QProcess created here, never a transport URL or PID.
// The transport and chat engine must use connectionRequested/sessionInventoryReady
// at their public connection and authoritative-inventory boundaries respectively.
class OwnedEngine final : public QObject
{
    Q_OBJECT
    Q_PROPERTY(bool canStart READ canStart NOTIFY changed)
    Q_PROPERTY(bool canRestart READ canRestart NOTIFY changed)
    Q_PROPERTY(bool canStop READ canStop NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
public:
    explicit OwnedEngine(DshTransport *transport, ChatEngine *engine, QObject *parent = nullptr);
    ~OwnedEngine() override;

    // Includes startup/shutdown and children detached from the current connection.
    bool hasProcess() const { return !m_process.isNull(); }
    bool canStart() const;
    bool canRestart() const;
    bool canStop() const;
    QString statusText() const { return m_status; }

    Q_INVOKABLE void start();
    Q_INVOKABLE void stop();
    Q_INVOKABLE void restart();

signals:
    void changed();

private:
    enum class Phase { Idle, Starting, Connecting, Running, Stopping, StopFailed };
    bool prepareLaunch();
    void launch();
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
    QString runningStatus() const;

    QPointer<DshTransport> m_transport;
    QPointer<ChatEngine> m_engine;
    QPointer<QProcess> m_process;
    QTimer m_startup, m_shutdown;
    QProcessEnvironment m_environment;
    QString m_node, m_cli, m_workingDirectory;
    QString m_status, m_restoreSession, m_stopResult;
    QByteArray m_line, m_previousTokenHash;
    Phase m_phase = Phase::Idle;
    quint64 m_generation = 0, m_inventoryFloor = 0;
    qint64 m_startupBytes = 0;
    bool m_allowConnect = false, m_connectionOwned = false;
    bool m_expectedConnectionRequest = false, m_connectionCallActive = false;
    bool m_restartPending = false, m_terminateSent = false, m_forcedStop = false;
    bool m_drainScheduled = false;
};
