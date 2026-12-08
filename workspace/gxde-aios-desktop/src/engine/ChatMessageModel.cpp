#include "ChatMessageModel.h"

ChatMessageModel::ChatMessageModel(QObject *parent) : QAbstractListModel(parent) {}

int ChatMessageModel::rowCount(const QModelIndex &parent) const
{
    return parent.isValid() ? 0 : count();
}

QHash<int, QByteArray> ChatMessageModel::roleNames() const
{
    return {{MessageIdRole, "messageId"}, {KindRole, "kind"}, {TextRole, "text"},
            {ThinkingRole, "thinking"}, {ToolNameRole, "toolName"},
            {ToolArgumentsRole, "toolArguments"}, {ToolResultRole, "toolResult"},
            {AttachmentsRole, "attachments"}, {StreamingRole, "streaming"},
            {StatusRole, "status"}, {SeqRole, "seq"}, {TurnIdRole, "turnId"},
            {CanEditRole, "canEdit"}, {CanRetryRole, "canRetry"},
            {ParentSessionIdRole, "parentSessionId"}, {ChildSessionIdRole, "childSessionId"},
            {RunIdRole, "runId"}, {AgentNameRole, "agentName"}, {ChildMessagesRole, "childMessages"},
            {TimestampMsRole, "timestampMs"}, {FooterTurnRole, "footerTurn"}};
}

QVariant ChatMessageModel::data(const QModelIndex &index, int role) const
{
    if (!index.isValid() || index.row() < 0 || index.row() >= count()) return {};
    const auto &row = m_rows.at(index.row());
    switch (role) {
    case MessageIdRole: return row.id;
    case KindRole: return row.kind;
    case TextRole: return row.text;
    case ThinkingRole: return row.thinking;
    case ToolNameRole: return row.toolName;
    case ToolArgumentsRole: return row.toolArguments;
    case ToolResultRole: return row.toolResult;
    case AttachmentsRole: return row.attachments;
    case StreamingRole: return row.streaming;
    case StatusRole: return row.status;
    case SeqRole: return row.seq;
    case TurnIdRole: return row.turnId;
    case CanEditRole: return m_actions && row.canEdit;
    case CanRetryRole: return m_actions && row.canRetry;
    case ParentSessionIdRole: return row.parentSessionId;
    case ChildSessionIdRole: return row.childSessionId;
    case RunIdRole: return row.runId;
    case AgentNameRole: return row.agentName;
    case ChildMessagesRole: return QVariant::fromValue(row.childMessages);
    case TimestampMsRole: return row.timestampMs;
    case FooterTurnRole: return row.endsTurn ? row.turnId : QString{};
    default: return {};
    }
}

QVariantMap ChatMessageModel::get(int row) const
{
    QVariantMap result;
    if (row < 0 || row >= count()) return result;
    const auto roles = roleNames();
    for (auto it = roles.cbegin(); it != roles.cend(); ++it)
        result.insert(QString::fromUtf8(it.value()), data(index(row), it.key()));
    return result;
}

const ChatMessageModel::Message *ChatMessageModel::find(const QString &id) const
{
    const auto it = m_index.constFind(id);
    return it == m_index.cend() ? nullptr : &m_rows.at(it.value());
}

void ChatMessageModel::upsert(Message message, const QString &replaceId)
{
    auto it = m_index.constFind(message.id);
    if (it == m_index.cend() && !replaceId.isEmpty()) it = m_index.constFind(replaceId);
    if (it != m_index.cend()) {
        const int row = it.value();
        m_index.remove(m_rows.at(row).id);
        m_index.insert(message.id, row);
        message.endsTurn = m_rows.at(row).endsTurn && m_rows.at(row).turnId == message.turnId;
        m_rows[row] = std::move(message);
        emit dataChanged(index(row), index(row));
        return;
    }
    const int row = count();
    beginInsertRows({}, row, row);
    m_index.insert(message.id, row);
    m_rows.append(std::move(message));
    endInsertRows();
    emit countChanged();
}

void ChatMessageModel::markTurnEnd(int turn)
{
    if (turn <= 0) return;
    const QString id = QString::number(turn);
    for (int i = count() - 1; i >= 0; --i) {
        auto &row = m_rows[i];
        // A child summary carries a turn number from a different session.
        if (row.turnId != id || row.kind == QStringLiteral("subagent-turn")) continue;
        if (!row.endsTurn) {
            row.endsTurn = true;
            emit dataChanged(index(i), index(i), {FooterTurnRole});
        }
        return;
    }
}

void ChatMessageModel::appendDelta(const QString &id, const QString &text, bool thinking)
{
    const auto it = m_index.constFind(id);
    if (it == m_index.cend() || text.isEmpty()) return;
    auto &row = m_rows[it.value()];
    (thinking ? row.thinking : row.text).append(text);
    emit dataChanged(index(it.value()), index(it.value()), {thinking ? ThinkingRole : TextRole});
}

void ChatMessageModel::remove(const QString &id)
{
    const auto it = m_index.constFind(id);
    if (it == m_index.cend()) return;
    const int row = it.value();
    beginRemoveRows({}, row, row);
    m_index.remove(id);
    m_rows.removeAt(row);
    for (int i = row; i < count(); ++i) m_index[m_rows.at(i).id] = i;
    endRemoveRows();
    emit countChanged();
}

void ChatMessageModel::clear()
{
    if (m_rows.isEmpty()) return;
    beginResetModel();
    m_rows.clear();
    m_index.clear();
    endResetModel();
    emit countChanged();
}

void ChatMessageModel::setActions(bool enabled)
{
    if (m_actions == enabled) return;
    m_actions = enabled;
    if (!m_rows.isEmpty()) emit dataChanged(index(0), index(count() - 1), {CanEditRole, CanRetryRole});
}
