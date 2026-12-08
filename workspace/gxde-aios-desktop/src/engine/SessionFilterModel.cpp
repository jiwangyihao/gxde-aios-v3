#include "SessionFilterModel.h"
#include <QLocale>

SessionFilterModel::SessionFilterModel(QObject *parent) : QSortFilterProxyModel(parent)
{
    sort(0);
}

void SessionFilterModel::setSourceModel(QAbstractItemModel *model)
{
    if (model == sourceModel())
        return;
    disconnect(m_dataChanged);
    disconnect(m_modelReset);
    m_roles = {};
    QSortFilterProxyModel::setSourceModel(model);
    if (model) {
        m_modelReset = connect(model, &QAbstractItemModel::modelAboutToBeReset, this,
                               [this] { m_roles = {}; });
        // Several named roles affect the predicate and comparator; the base
        // proxy only tracks one filterRole and sortRole for role-specific edits.
        m_dataChanged = connect(model, &QAbstractItemModel::dataChanged, this,
            [this](const QModelIndex &, const QModelIndex &, const QList<int> &roles) {
                if (roles.isEmpty())
                    return; // The base proxy already handles all-role changes.
                resolveRoles();
                if (roles.contains(m_roles.pinRank) || roles.contains(m_roles.workspaceId) || roles.contains(m_roles.manualRank)
                        || (!m_showArchived && roles.contains(m_roles.archived))
                        || (!m_search.isEmpty() && (roles.contains(m_roles.title) || roles.contains(m_roles.cwd))))
                    invalidate();
            });
    }
    emit modelChanged();
}

void SessionFilterModel::resolveRoles() const
{
    if (m_roles.title >= 0 && m_roles.cwd >= 0 && m_roles.workspaceId >= 0
            && m_roles.archived >= 0 && m_roles.pinRank >= 0 && m_roles.manualRank >= 0)
        return;
    // An initially empty QML ListModel publishes its roles on first insertion.
    const auto names = sourceModel()->roleNames();
    m_roles.title = names.key(QByteArrayLiteral("title"), -1);
    m_roles.cwd = names.key(QByteArrayLiteral("cwd"), -1);
    m_roles.workspaceId = names.key(QByteArrayLiteral("workspaceId"), -1);
    m_roles.archived = names.key(QByteArrayLiteral("archived"), -1);
    m_roles.pinRank = names.key(QByteArrayLiteral("pinRank"), -1);
    m_roles.manualRank = names.key(QByteArrayLiteral("manualRank"), -1);
}

void SessionFilterModel::setQuery(const QString &query)
{
    if (m_query == query)
        return;
    m_query = query;
    const auto search = QLocale().toLower(query.trimmed());
    if (m_search != search) {
        m_search = search;
        invalidateFilter();
    }
    emit queryChanged();
}

void SessionFilterModel::setWorkspaceId(const QString &workspaceId)
{
    if (m_workspaceId == workspaceId)
        return;
    m_workspaceId = workspaceId;
    invalidateFilter();
    emit workspaceIdChanged();
}

void SessionFilterModel::setShowArchived(bool show)
{
    if (m_showArchived == show)
        return;
    m_showArchived = show;
    invalidateFilter();
    emit showArchivedChanged();
}

bool SessionFilterModel::filterAcceptsRow(int row, const QModelIndex &parent) const
{
    resolveRoles();
    const auto index = sourceModel()->index(row, 0, parent);
    if (!m_showArchived && index.data(m_roles.archived).toBool())
        return false;
    if (!m_workspaceId.isEmpty() && index.data(m_roles.workspaceId).toString() != m_workspaceId)
        return false;
    if (m_search.isEmpty())
        return true;
    const QLocale locale;
    return locale.toLower(index.data(m_roles.title).toString()).contains(m_search)
            || locale.toLower(index.data(m_roles.cwd).toString()).contains(m_search);
}

bool SessionFilterModel::lessThan(const QModelIndex &left, const QModelIndex &right) const
{
    resolveRoles();
    const int leftPin = left.data(m_roles.pinRank).toInt(), rightPin = right.data(m_roles.pinRank).toInt();
    if (leftPin != rightPin)
        return leftPin < rightPin;
    const int workspace = left.data(m_roles.workspaceId).toString().compare(right.data(m_roles.workspaceId).toString());
    if (workspace != 0)
        return workspace < 0;
    return left.data(m_roles.manualRank).toLongLong() < right.data(m_roles.manualRank).toLongLong();
}
