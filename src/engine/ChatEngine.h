#pragma once

#include "ChatSession.h"
#include "net/DshTransport.h"
#include <QAbstractListModel>
#include <QPointer>
#include <QTimer>
#include <QWebSocket>

class ChatEngine final : public QAbstractListModel
{
    Q_OBJECT
    Q_PROPERTY(QAbstractItemModel *sessions READ sessions CONSTANT)
    Q_PROPERTY(QVariantList workspaces READ workspaces NOTIFY changed)
    Q_PROPERTY(QString selectedSessionId READ selectedSessionId WRITE selectSession NOTIFY selectedSessionChanged)
    Q_PROPERTY(ChatSession *selectedSession READ selectedSession NOTIFY selectedSessionChanged)
    Q_PROPERTY(QString selectedWorkspaceId READ selectedWorkspaceId WRITE setSelectedWorkspaceId NOTIFY changed)
    Q_PROPERTY(bool connected READ connected NOTIFY changed)
    Q_PROPERTY(quint64 connectionEpoch READ connectionEpoch NOTIFY changed)
    Q_PROPERTY(QString connectionState READ connectionState NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QVariantMap account READ account NOTIFY changed)
    Q_PROPERTY(QVariantMap wallet READ wallet NOTIFY walletChanged)
public:
    enum Role { SessionIdRole = Qt::UserRole + 1, TitleRole, WorkspaceIdRole, CwdRole,
                RunningRole, UnreadRole, StatusRole, SessionRole, ArchivedRole };
    explicit ChatEngine(DshTransport *transport, QObject *parent = nullptr);
    ~ChatEngine() override;
    QAbstractItemModel *sessions() { return this; }
    int rowCount(const QModelIndex &parent = {}) const override;
    QVariant data(const QModelIndex &index, int role) const override;
    QHash<int, QByteArray> roleNames() const override;
    QVariantList workspaces() const { return m_workspaces; }
    QString selectedSessionId() const { return m_selected; }
    ChatSession *selectedSession() const { return m_sessions.value(m_selected); }
    QString selectedWorkspaceId() const { return m_selectedWorkspace; }
    void setSelectedWorkspaceId(const QString &id);
    bool connected() const { return m_connected; }
    quint64 connectionEpoch() const { return m_epoch; }
    QString connectionState() const { return m_state; }
    QString error() const { return m_error; }
    QVariantMap account() const { return m_account; }
    QVariantMap wallet() const { return m_wallet; }
    Q_INVOKABLE void queryWallet();
    Q_INVOKABLE void clearWallet();

    Q_INVOKABLE void refresh();
    Q_INVOKABLE void selectSession(const QString &id);
    Q_INVOKABLE QString createSession(const QString &workspaceId = {}, const QString &cwd = {}, bool selectCreated = true);
    Q_INVOKABLE ChatSession *sessionForId(const QString &id) const { return m_sessions.value(id); }
    Q_INVOKABLE void renameSession(const QString &id, const QString &title);
    Q_INVOKABLE void forkSession(const QString &id, int atSeq = -1);
    Q_INVOKABLE void deleteSession(const QString &id);
    Q_INVOKABLE void createWorkspace(const QString &path, const QString &title = {});
    Q_INVOKABLE void renameWorkspace(const QString &id, const QString &title);
    Q_INVOKABLE void deleteWorkspace(const QString &id);

signals:
    void changed();
    void walletChanged();
    void selectedSessionChanged();
    void hostReady(const QVariantMap &ready);
    void sessionInventoryReady(quint64 connectionEpoch);
    void approvalPending(const QString &sessionId, const QString &eventId, quint64 epoch);
    void hostEvent(const QVariantMap &event);
    void operationFailed(const QString &sessionId, const QString &message);
    void sessionCreated(const QString &requestId, ChatSession *session);
    void sessionCreateFailed(const QString &requestId, const QString &message);

private:
    friend class ChatSession;
    friend class EngineTest;
    friend class DirectDropTest;
    friend class ApprovalNotificationTest;
    void connectHost();
    void resetHost();
    void loseSocket(const QString &reason, bool retry = true);
    void receiveFrame(const QString &text);
    void receiveHostEvent(const QJsonObject &event);
    void walletAccountFrame(const QString &id, const QJsonObject &state);
    void setWallet(QVariantMap value);
    QString openStream(const QString &endpoint, const QJsonObject &args, ChatSession *session = nullptr,
                       const QString &eventId = {});
    void cancelStream(const QString &id);
    void sendFrame(const QJsonObject &frame);
    void watch(ChatSession *session);
    void reopen(ChatSession *session);
    void readCatalogs();
    using WindowsByModel = QHash<QPair<QString, QString>, qint64>;
    void readDeclaredWindows();
    void setDeclaredWindows(WindowsByModel windows);
    void readSessions();
    void workspaceFrame(const QJsonObject &frame);
    void controlFrame(const QJsonObject &frame);
    void reconcileWorkspaces();
    ChatSession *ensureSession(const QString &id);
    void removeSession(const QString &id);
    void fail(const QString &sessionId, const QString &message);
    void call(const QString &endpoint, const QJsonObject &args, QObject *owner, DshTransport::Callback callback);
    void forkAndSend(ChatSession *source, int atSeq, const QJsonArray &content);
    void cleanFork(ChatSession *child, QJsonArray queued, int index, const QJsonArray &content,
                   const QString &requestId);
    bool requireConnection(const QString &sessionId = {});

    DshTransport *m_transport;
    QPointer<QWebSocket> m_socket;
    QTimer m_reconnect, m_handshake, m_reconcile, m_heartbeat, m_pongTimeout;
    QString m_eventsId, m_clientId, m_selected, m_selectedWorkspace;
    QString m_state = QStringLiteral("disconnected"), m_error;
    bool m_connected = false, m_resetting = false;
    quint64 m_epoch = 0, m_listRevision = 0, m_membershipRevision = 0;
    quint64 m_windowRevision = 0;
    WindowsByModel m_declaredWindows;
    int m_retryAttempt = 0;
    QHash<QString, ChatSession *> m_sessions;
    QList<ChatSession *> m_order;
    struct Stream { QString endpoint; QPointer<ChatSession> session; QString eventId; };
    QHash<QString, Stream> m_streams;
    QVariantList m_workspaces, m_models;
    QVariantMap m_account, m_permissionCatalog;
    QVariantMap m_wallet;
    QString m_walletWatch;
    bool m_walletHasBaseline = false;
    QSet<QString> m_archived;
    QSet<QString> m_creates;
};
