#pragma once

#include <QSortFilterProxyModel>

// Session navigation before QtQml.Models introduced its QML proxy in Qt 6.10.
class SessionFilterModel : public QSortFilterProxyModel
{
    Q_OBJECT
    Q_PROPERTY(QAbstractItemModel *model READ sourceModel WRITE setSourceModel NOTIFY modelChanged)
    Q_PROPERTY(QString query READ query WRITE setQuery NOTIFY queryChanged)
    Q_PROPERTY(QString workspaceId READ workspaceId WRITE setWorkspaceId NOTIFY workspaceIdChanged)
    Q_PROPERTY(bool showArchived READ showArchived WRITE setShowArchived NOTIFY showArchivedChanged)
public:
    explicit SessionFilterModel(QObject *parent = nullptr);
    void setSourceModel(QAbstractItemModel *model) override;
    QString query() const { return m_query; }
    void setQuery(const QString &query);
    QString workspaceId() const { return m_workspaceId; }
    void setWorkspaceId(const QString &workspaceId);
    bool showArchived() const { return m_showArchived; }
    void setShowArchived(bool show);

signals:
    void modelChanged();
    void queryChanged();
    void workspaceIdChanged();
    void showArchivedChanged();

protected:
    bool filterAcceptsRow(int row, const QModelIndex &parent) const override;
    bool lessThan(const QModelIndex &left, const QModelIndex &right) const override;

private:
    void resolveRoles() const;
    struct Roles {
        int title = -1;
        int cwd = -1;
        int workspaceId = -1;
        int archived = -1;
        int pinRank = -1;
        int manualRank = -1;
    };
    mutable Roles m_roles;
    QMetaObject::Connection m_dataChanged;
    QMetaObject::Connection m_modelReset;
    QString m_query;
    QString m_search;
    QString m_workspaceId;
    bool m_showArchived = false;
};
