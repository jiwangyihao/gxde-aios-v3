#pragma once

#include "ChatMessageModel.h"
#include "net/DshTransport.h"
#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonObject>
#include <QMap>
#include <QObject>
#include <QSet>
#include <QTimer>
#include <functional>

class ChatEngine;
struct MessageVersionRef;

class ChatSession final : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString sessionId READ sessionId CONSTANT)
    Q_PROPERTY(QVariant updatedAtMs READ updatedAtMs NOTIFY changed)
    Q_PROPERTY(QString title READ title NOTIFY changed)
    Q_PROPERTY(QString workspaceId READ workspaceId NOTIFY changed)
    Q_PROPERTY(QString cwd READ cwd NOTIFY changed)
    Q_PROPERTY(bool running READ running NOTIFY changed)
    Q_PROPERTY(bool cancellationPending READ cancellationPending NOTIFY changed)
    Q_PROPERTY(bool ready READ ready NOTIFY changed)
    Q_PROPERTY(QString status READ status NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(QString errorRequestId READ errorRequestId NOTIFY changed)
    Q_PROPERTY(bool sending READ sending NOTIFY changed)
    Q_PROPERTY(ChatMessageModel *messages READ messages CONSTANT)
    Q_PROPERTY(QVariantList pendingRequests READ pendingRequests NOTIFY changed)
    Q_PROPERTY(quint64 approvalIntent READ approvalIntent NOTIFY changed)
    Q_PROPERTY(QVariantList queuedMessages READ queuedMessages NOTIFY changed)
    Q_PROPERTY(bool hasMoreHistory READ hasMoreHistory NOTIFY changed)
    Q_PROPERTY(bool loadingHistory READ loadingHistory NOTIFY changed)
    Q_PROPERTY(QString mode READ mode WRITE setMode NOTIFY changed)
    Q_PROPERTY(QString agentPreset READ agentPreset NOTIFY changed)
    Q_PROPERTY(QVariantMap model READ model NOTIFY changed)
    Q_PROPERTY(bool changingModel READ changingModel NOTIFY changed)
    Q_PROPERTY(QVariantList availableModels READ availableModels NOTIFY changed)
    Q_PROPERTY(QString reasoningEffort READ reasoningEffort NOTIFY changed)
    Q_PROPERTY(QVariantList reasoningEffortOptions READ reasoningEffortOptions NOTIFY changed)
    Q_PROPERTY(QVariantMap reasoningEffortTarget READ reasoningEffortTarget NOTIFY changed)
    Q_PROPERTY(QString imageInputCapability READ imageInputCapability NOTIFY changed)
    Q_PROPERTY(QString fileGrantScope READ fileGrantScope NOTIFY changed)
    Q_PROPERTY(QVariantMap context READ context NOTIFY changed)
    Q_PROPERTY(QVariantMap contextCapacity READ contextCapacity NOTIFY changed)
    Q_PROPERTY(QVariantMap usage READ usage NOTIFY changed)
    Q_PROPERTY(QVariantMap requestAccounting READ requestAccounting NOTIFY changed)
    Q_PROPERTY(QVariantMap cost READ cost NOTIFY changed)
    Q_PROPERTY(QVariantMap reportedTotals READ reportedTotals NOTIFY changed)
    Q_PROPERTY(QVariantMap permissions READ permissions NOTIFY changed)
public:
    QString sessionId() const { return m_id; }
    QVariant updatedAtMs() const { return m_updatedAtMs < 0 ? QVariant{} : QVariant(m_updatedAtMs); }
    QString title() const;
    QString workspaceId() const { return m_workspace; }
    QString cwd() const { return m_cwd; }
    bool running() const { return m_running; }
    bool cancellationPending() const { return m_cancellationPending; }
    bool ready() const { return m_ready; }
    QString status() const;
    QString error() const { return m_error; }
    QString errorRequestId() const { return m_errorRequestId; }
    bool sending() const { return !m_sendId.isEmpty() || !m_branchId.isEmpty(); }
    ChatMessageModel *messages() { return &m_messages; }
    QVariantList pendingRequests() const;
    quint64 approvalIntent() const;
    QVariantList queuedMessages() const;
    bool hasMoreHistory() const { return m_hasMore; }
    bool loadingHistory() const { return m_loadingHistory; }
    QString mode() const { return m_mode; }
    void setMode(const QString &mode);
    QString agentPreset() const;
    QVariantMap model() const;
    QVariantList availableModels() const;
    QString reasoningEffort() const;
    QVariantList reasoningEffortOptions() const;
    QVariantMap reasoningEffortTarget() const;
    QString imageInputCapability() const;
    QString fileGrantScope() const;
    QVariantMap context() const;
    QVariantMap contextCapacity() const;
    QVariantMap usage() const;
    QVariantMap requestAccounting() const;
    QVariantMap cost() const;
    QVariantMap reportedTotals() const;
    QVariantMap permissions() const;

    Q_INVOKABLE bool send(const QString &text, const QVariantList &attachments = {});
    Q_INVOKABLE void cancel();
    Q_INVOKABLE void loadOlder();
    Q_INVOKABLE void editMessage(const QString &messageId, const QString &text);
    Q_INVOKABLE void retryMessage(const QString &messageId);
    Q_INVOKABLE void editQueued(const QString &itemId, const QString &text);
    Q_INVOKABLE void removeQueued(const QString &itemId);
    Q_INVOKABLE void steerQueued(const QString &itemId);
    Q_INVOKABLE void setModel(const QString &provider, const QString &modelId);
    bool changingModel() const { return !m_modelChangeId.isEmpty(); }
    Q_INVOKABLE bool selectHomeModel(const QString &provider, const QString &modelId, const QString &effort);
    // Capture reasoningEffortTarget when opening the picker, not when accepting it.
    Q_INVOKABLE bool setReasoningEffort(const QString &effort, const QVariantMap &displayedTarget);
    Q_INVOKABLE void setPermissionPreset(const QString &preset);
    Q_INVOKABLE bool hasPendingApproval(const QString &eventId, quint64 epoch) const;
    Q_INVOKABLE bool respondApproval(const QString &eventId, const QString &decision,
                                    const QString &displayedSessionId, quint64 displayedEpoch,
                                    quint64 displayedIntent);
    Q_INVOKABLE bool answerQuestion(const QString &eventId, const QVariantList &answers);
    Q_INVOKABLE bool rejectQuestion(const QString &eventId);

signals:
    void changed();
    void sendStarted(const QString &requestId);
    void sendAccepted(const QString &requestId);
    void sendFailed(const QString &requestId, const QString &error, const QVariantMap &details);
    // Admission is not model delivery. Recovery belongs to this exact request/session.
    void imagePromptFailed(const QString &requestId, const QString &error, const QString &text,
                           const QVariantList &attachments);

private:
    friend class ChatEngine;
    friend class EngineTest;
    explicit ChatSession(QString id, ChatEngine *engine);
    void updateSummary(const QJsonObject &summary);
    void applyProjections(const QJsonObject &projections, bool force = false);
    void applyProjection(const QString &key, const QJsonValue &value, int seq);
    void beginFollow();
    void lost(const QString &reason);
    void receive(const QJsonObject &item);
    void acceptSnapshot(const QJsonObject &snapshot);
    void repairSnapshot(QJsonObject snapshot, QMap<int, QJsonObject> records, int before, quint64 epoch);
    void finishSnapshot(const QJsonObject &snapshot, const QMap<int, QJsonObject> &records);
    void applyEvent(const QJsonObject &event, bool replay = false);
    bool applyAssistant(const QJsonObject &frame);
    void startAttempt(const QJsonObject &attempt);
    void applyChunk(const QJsonObject &chunk);
    void applyCompactStream(const QJsonArray &records);
    void renderAttempt();
    void rebuildMessages();
    QJsonObject followAddress() const;
    void reconcileChildren();
    void stopChildren();
    void queueChildFollow(ChatSession *child, bool priority = false);
    void scheduleChildFollows();
    void pumpChildFollows(bool rotate = false);
    void publishChildTurns();
    ChatMessageModel &turnMessages(int turn);
    void resync(const QString &reason);
    void fail(const QString &reason);
    void setError(const QString &message = {}, const QString &requestId = {});
    int forkPoint(int promptSeq) const;
    QJsonObject promptFor(const QString &messageId) const;
    QJsonObject promptBefore(int seq) const;
    void branchPrompt(const QJsonObject &prompt, const QString &text, const MessageVersionRef &edited);
    void prepareBranchImages(int prefix, QJsonArray images, int index, QJsonArray content, const QString &operation,
                             const MessageVersionRef &edited);
    void sendContent(QJsonArray content, const QString &requestId);
    void uploadNext(QList<DshTransport::Attachment> attachments, int index, QJsonArray content,
                    const QString &requestId, quint64 epoch);
    void finishSend(const QString &requestId, const QString &error, const QVariantMap &details = {});
    bool checkSendTarget(const QString &requestId);
    void abandonPreparation();
    void rememberImagePrompt(const QString &requestId, const QJsonArray &content);
    void settleImageTurn(int turn, const QJsonObject &reason);
    void recoverImagePrompts(const QString &reason);
    QVariantMap promptModel() const;
    QVariantMap modelReasoning(const QVariantMap &selection) const;
    bool changeModelSelection(const QJsonObject &selection, bool fromEffortMenu = false);
    void queueAction(const QString &itemId, const QJsonObject &action);
    bool canAct();
    bool addRequest(const QJsonObject &event, quint64 epoch);
    void resolveRequest(const QString &eventId, const QString &approvalOutcome = {});
    void reconcileApprovals(const QString &deliveredEventId = {});
    void reconcileRequests();
    void reconcileQuestions();
    void waitUpdate(const QString &eventId, const QJsonObject &value);
    void updateWaitClaims(bool selected);
    bool reply(const QString &eventId, const QJsonObject &outcome);
    bool validateAnswers(const QVariantMap &request, const QJsonArray &answers);
    void tickWaits();

    ChatEngine *m_engine;
    const QString m_id;
    QString m_workspace, m_cwd, m_error, m_mode = QStringLiteral("queue");
    QString m_errorRequestId;
    qint64 m_updatedAtMs = -1;
    int m_manualRank = -1;
    bool m_orderMovable = false;
    int m_pinRank = -1;
    bool m_pinnable = false;
    ChatMessageModel m_messages;
    QJsonObject m_projections;
    QHash<QString, int> m_projectionSeq;
    QVariantMap m_requestAccounting;
    QSet<QString> m_explicitZeroCounters;
    QMap<int, QJsonObject> m_events;
    // Passive direct-child observers never join the selectable session inventory.
    ChatSession *m_observedParent = nullptr;
    QMap<QString, ChatSession *> m_children;
    static constexpr int MaxChildFollows = 4;
    QList<ChatSession *> m_childFollowing, m_childFollowQueue;
    QTimer m_childFollowTimer;
    bool m_childPumpPending = false, m_childQueued = false, m_childNeedsRefresh = true;
    QString m_childMode, m_childLabel, m_childPreset;
    int m_childDescriptorSeq = -1;
    struct ChildTurn {
        ChatMessageModel *messages = nullptr;
        QString messageId;
        QVariant timestampMs;
        QString status = QStringLiteral("unknown");
        int seq = -1;
    };
    QMap<int, ChildTurn> m_childTurns;
    struct ContextSample {
        QString provider, model;
        qint64 budget = -1, reported = -1;
        int usageSeq = -1;
        void setRoute(const QJsonObject &route);
    } m_contextSample;
    int m_cursor = -1, m_revision = 0, m_nextIndex = 0, m_currentTurn = 0;
    bool m_running = false, m_ready = false, m_watched = false, m_hasMore = false;
    bool m_loadingHistory = false, m_snapshotLoading = false, m_archived = false, m_unread = false;
    bool m_cancellationPending = false;
    int m_followFailures = 0;
    quint64 m_followEpoch = 0;
    quint64 m_approvalIntent = 1;
    QString m_followId, m_sendId, m_branchId, m_attemptId, m_modelChangeId;
    QVariantMap m_sendModel;
    QString m_sendGrantScope;
    bool m_sendSubmitted = false, m_sendHasImages = false, m_sendTargetBound = false;
    QJsonArray m_pendingContent;
    struct ImagePrompt {
        QString text;
        QVariantList attachments;
        int turn = -1;
        bool ended = false;
        QString error;
    };
    QMap<QString, ImagePrompt> m_imagePrompts;
    int m_attemptTurn = 0, m_attemptStep = 0, m_attemptCommit = -1;
    struct Block { QString type, id, name, text, arguments; };
    QMap<int, Block> m_blocks;
    QList<QJsonObject> m_buffered;
    struct Request {
        QVariantMap card;
        quint64 epoch = 0;
        qint64 deadline = -1;
        QString waitStream;
        QString approvalId;
        int approvalAfterSeq = -1;
        bool approvalSettled = false;
        bool continued = false;
    };
    QMap<QString, Request> m_requests;
    QTimer m_waitTimer;
    QElapsedTimer m_waitClock;
};
