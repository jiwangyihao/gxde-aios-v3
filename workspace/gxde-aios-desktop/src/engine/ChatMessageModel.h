#pragma once

#include <QAbstractListModel>
#include <QHash>
#include <QVariantMap>
#include <QVector>

class ChatMessageModel final : public QAbstractListModel
{
    Q_OBJECT
    Q_PROPERTY(int count READ count NOTIFY countChanged)
public:
    enum Role {
        MessageIdRole = Qt::UserRole + 1, KindRole, TextRole, ThinkingRole,
        ToolNameRole, ToolArgumentsRole, ToolResultRole, AttachmentsRole,
        StreamingRole, StatusRole, SeqRole, TurnIdRole, CanEditRole, CanRetryRole,
        ParentSessionIdRole, ChildSessionIdRole, RunIdRole, AgentNameRole, ChildMessagesRole, TimestampMsRole, FooterTurnRole
    };
    struct Message {
        QString id, kind, text, thinking, toolName, toolArguments, status, turnId;
        QString parentSessionId, childSessionId, runId, agentName;
        ChatMessageModel *childMessages = nullptr;
        QVariant toolResult, timestampMs;
        QVariantList attachments;
        int seq = -1;
        bool streaming = false, canEdit = false, canRetry = false, endsTurn = false;
    };

    explicit ChatMessageModel(QObject *parent = nullptr);
    int rowCount(const QModelIndex &parent = {}) const override;
    int count() const { return int(m_rows.size()); }
    QVariant data(const QModelIndex &index, int role) const override;
    QHash<int, QByteArray> roleNames() const override;
    Q_INVOKABLE QVariantMap get(int row) const;
    const Message *find(const QString &id) const;
    void upsert(Message message, const QString &replaceId = {});
    void markTurnEnd(int turn);
    void appendDelta(const QString &id, const QString &text, bool thinking);
    void remove(const QString &id);
    void clear();
    void setActions(bool enabled);

signals:
    void countChanged();

private:
    QVector<Message> m_rows;
    QHash<QString, int> m_index;
    bool m_actions = false;
};
