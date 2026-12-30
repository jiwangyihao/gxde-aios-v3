#pragma once

#include "ChatSession.h"
#include "history/MessageVersionIndex.h"
#include "net/DshTransport.h"
#include <QAbstractListModel>
#include <QPointer>
#include <QTimer>
#include <QStringList>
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
    Q_PROPERTY(bool deletionSupported READ deletionSupported NOTIFY changed)
    Q_PROPERTY(bool deletionPending READ deletionPending NOTIFY changed)
    Q_PROPERTY(QString deletionHint READ deletionHint NOTIFY changed)
    Q_PROPERTY(QVariantList deletionResults READ deletionResults NOTIFY deletionResultsChanged)
    Q_PROPERTY(quint64 connectionEpoch READ connectionEpoch NOTIFY changed)
    Q_PROPERTY(QString draftScope READ draftScope NOTIFY changed)
    Q_PROPERTY(quint64 versionHistoryRevision READ versionHistoryRevision NOTIFY versionHistoryChanged)
    Q_PROPERTY(QString currentVersionMessageId READ currentVersionMessageId NOTIFY versionHistoryChanged)
    Q_PROPERTY(QString connectionState READ connectionState NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QVariantMap account READ account NOTIFY changed)
    Q_PROPERTY(QVariantList availableModels READ availableModels NOTIFY modelCatalogChanged)
    Q_PROPERTY(QVariantMap homeModel READ homeModel NOTIFY modelCatalogChanged)
    Q_PROPERTY(QVariantMap homePermission READ homePermission NOTIFY homePermissionChanged)
    Q_PROPERTY(bool savingHomePermission READ savingHomePermission NOTIFY homePermissionChanged)
    Q_PROPERTY(QVariantMap wallet READ wallet NOTIFY walletChanged)
public:
    enum Role { SessionIdRole = Qt::UserRole + 1, TitleRole, WorkspaceIdRole, CwdRole,
                RunningRole, UnreadRole, StatusRole, SessionRole, ArchivedRole,
                ManualRankRole, OrderMovableRole, UpdatedAtMsRole, PinnedRole, PinRankRole, PinnableRole };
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
    bool deletionSupported() const { return m_deletionSupported; }
    bool deletionPending() const { return !m_deleting.isEmpty(); }
    QString deletionHint() const { return m_deletionHint; }
    QVariantList deletionResults() const { return m_deletionResults; }
    bool hasActiveTurn() const;
    void setChatViewActive(bool active);
    quint64 connectionEpoch() const { return m_epoch; }
    QString draftScope() const;
    quint64 versionHistoryRevision() const { return m_versionHistoryRevision; }
    QString currentVersionMessageId() const { return m_currentVersion.messageId; }
    QString connectionState() const { return m_state; }
    QString error() const { return m_error; }
    QVariantMap account() const { return m_account; }
    QVariantList availableModels() const { return m_models; }
    QVariantMap homeModel() const { return m_homeModel; }
    QVariantMap homePermission() const { return m_homePermission; }
    bool savingHomePermission() const { return m_savingHomePermission; }
    Q_INVOKABLE void setDefaultPermission(const QString &preset, quint64 observedEpoch, qint64 observedRevision);
    QVariantMap wallet() const { return m_wallet; }
    Q_INVOKABLE void queryWallet();
    Q_INVOKABLE void clearWallet();

    Q_INVOKABLE void refresh();
    Q_INVOKABLE void selectSession(const QString &id);
    Q_INVOKABLE QVariantList versionsForMessage(const QString &sessionId, const QString &messageId) const;
    Q_INVOKABLE void openMessageVersion(const QString &sessionId, const QString &messageId, quint64 connectionEpoch);
    Q_INVOKABLE void cancelMessageVersionOpen();
    Q_INVOKABLE QString createSession(const QString &workspaceId = {}, const QString &cwd = {}, bool selectCreated = true);
    Q_INVOKABLE ChatSession *sessionForId(const QString &id) const { return m_sessions.value(id); }
    Q_INVOKABLE bool hasVerifiedSession(const QString &id) const;
    Q_INVOKABLE void renameSession(const QString &id, const QString &title);
    Q_INVOKABLE void setSessionPinned(const QString &sessionId, bool pinned);
    Q_INVOKABLE void moveSessionBefore(const QString &workspaceId, const QString &sessionId,
                                      const QString &beforeSessionId, const QStringList &observedOrder,
                                      quint64 observedEpoch, const QString &observedRevision);
    Q_INVOKABLE void forkSession(const QString &id, int atSeq = -1);
    Q_INVOKABLE bool deleteSessions(const QStringList &ids, quint64 confirmedEpoch);
    Q_INVOKABLE void createWorkspace(const QString &path, const QString &title = {});
    Q_INVOKABLE void renameWorkspace(const QString &id, const QString &title);
    Q_INVOKABLE void deleteWorkspace(const QString &id);

signals:
    void changed();
    void deletionResultsChanged();
    void walletChanged();
    void modelCatalogChanged();
    void homePermissionChanged();
    void selectedSessionChanged();
    void versionHistoryChanged();
    void versionOpened(const QString &sessionId, const QString &messageId, int seq, const QString &text);
    void versionNavigationFailed(const QString &reason);
    void hostReady(const QVariantMap &ready);
    void sessionInventoryReady(quint64 connectionEpoch);
    void approvalPending(const QString &sessionId, const QString &eventId, quint64 epoch);
    void hostEvent(const QVariantMap &event);
    void operationFailed(const QString &sessionId, const QString &message);
    void sessionCreated(const QString &requestId, ChatSession *session);
    void sessionCreateFailed(const QString &requestId, const QString &message);
    void sessionOrderFailed(const QString &sessionId, const QString &message);
    void sessionRemoved(const QString &sessionId);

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
    enum class WorkspaceRetirement { Reset, OrderConflict };
    void cancelStream(const QString &id, WorkspaceRetirement reason = WorkspaceRetirement::Reset);
    void sendFrame(const QJsonObject &frame);
    void watch(ChatSession *session);
    void reopen(ChatSession *session);
    void readCatalogs();
    void readPermissionCatalog();
    void publishHomePermission(QVariantMap policy);
    void readDeletionCapability(std::function<void()> checked = {});
    void setDeletionResult(qsizetype index, const QString &state, const QString &message, const QString &code = {});
    void finishUnsubmittedDeletions(const QString &reason);
    using WindowsByModel = QHash<QPair<QString, QString>, qint64>;
    void readDeclaredWindows();
    void setDeclaredWindows(WindowsByModel windows);
    void readSessions();
    void workspaceFrame(const QJsonObject &frame);
    void controlFrame(const QJsonObject &frame);
    void reconcileWorkspaces();
    void invalidateWorkspaceOrder(WorkspaceRetirement reason = WorkspaceRetirement::Reset);
    void installSessionPins(const QJsonValue &value);
    void failSessionOrder(const QString &sessionId, const QString &reason);
    ChatSession *ensureSession(const QString &id);
    void removeSession(const QString &id);
    void fail(const QString &sessionId, const QString &message);
    void setSelectedSession(const QString &id, bool explicitSelection);
    void selectFirstSession();
    void openVersionIndex();
    void resetVersionHistory();
    void notifyVersionHistory();
    void versionIndexFailed(const QString &error);
    void readMessageVersion(const MessageVersionRef &node, bool restoring = false);
    void observeVersionMessage(ChatSession *session, const QJsonObject &event);
    void call(const QString &endpoint, const QJsonObject &args, QObject *owner, DshTransport::Callback callback);
    void callWithDetails(const QString &endpoint, const QJsonObject &args, QObject *owner, DshTransport::RpcCallback callback,
                         DshTransport::RpcDelivery delivery = DshTransport::RpcDelivery::Standard);
    void forkAndSend(ChatSession *source, int atSeq, const QJsonArray &content, const MessageVersionRef &edited);
    void cleanFork(ChatSession *child, QJsonArray queued, int index, const QJsonArray &content,
                   const QString &requestId);
    bool requireConnection(const QString &sessionId = {});

    DshTransport *m_transport;
    QPointer<QWebSocket> m_socket;
    QTimer m_reconnect, m_handshake, m_reconcile, m_heartbeat, m_pongTimeout;
    QString m_eventsId, m_clientId, m_selected, m_selectedWorkspace;
    QString m_workspaceStream;
    QString m_state = QStringLiteral("disconnected"), m_error;
    bool m_connected = false, m_resetting = false;
    bool m_chatViewActive = true;
    bool m_deletionSupported = false;
    quint64 m_deletionProbe = 0;
    QString m_deletionHint;
    QHash<QString, qsizetype> m_deleting;
    QVariantList m_deletionResults;
    quint64 m_deletionBatch = 0;
    quint64 m_epoch = 0, m_listRevision = 0, m_membershipRevision = 0;
    quint64 m_windowRevision = 0;
    MessageVersionIndex m_versionIndex;
    QUrl m_versionAuthority;
    MessageVersionRef m_currentVersion, m_restoreVersion;
    quint64 m_versionHistoryRevision = 0, m_versionReadGeneration = 0, m_selectionGeneration = 0;
    bool m_versionIndexReady = false, m_versionInventoryReady = false, m_versionReadPending = false;
    bool m_deferredVersionSelection = false;
    QSet<QString> m_versionInventory;
    QSet<QPair<QString, QString>> m_unavailableVersions;
    struct PendingVersion {
        MessageVersionEdge edge;
        quint64 epoch = 0, selectionGeneration = 0;
        bool submitted = false;
    };
    QHash<QString, PendingVersion> m_pendingVersions;
    WindowsByModel m_declaredWindows;
    int m_retryAttempt = 0;
    QHash<QString, ChatSession *> m_sessions;
    QList<ChatSession *> m_order;
    struct Stream { QString endpoint; QPointer<ChatSession> session; QString eventId; };
    QHash<QString, Stream> m_streams;
    QVariantList m_workspaces, m_models;
    QVariantMap m_homeModel;
    quint64 m_modelCatalogRead = 0;
    bool m_workspaceHasBaseline = false;
    bool m_workspaceDisplayOnly = false;
    bool m_pinsKnown = false;
    quint64 m_workspaceGeneration = 0;
    QHash<QString, int> m_pinnedRanks;
    struct SessionPinRequest {
        QString operation;
        bool pinned, acknowledged = false, observed = false;
    };
    QHash<QString, SessionPinRequest> m_sessionPinRequests;
    struct SessionOrderRequest { QString operation, sessionId; };
    QHash<QString, SessionOrderRequest> m_sessionOrderRequests;
    QVariantMap m_account, m_permissionCatalog;
    QVariantMap m_homePermission;
    quint64 m_permissionRead = 0;
    bool m_savingHomePermission = false;
    QVariantMap m_wallet;
    QString m_walletWatch;
    bool m_walletHasBaseline = false;
    QSet<QString> m_archived;
    QSet<QString> m_creates;
};
