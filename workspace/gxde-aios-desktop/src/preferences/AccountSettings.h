#pragma once

#include <QJsonObject>
#include <QList>
#include <QObject>
#include <QPointer>
#include <QQuickItem>
#include <QStringList>
#include <QVariantList>
#include <QVariantMap>
#include <functional>
#include <memory>

class DshTransport;

// A view of the selected Connection's native user-layer provider routes.
// Credentials and drafts are never persisted. Only a user-approved, validated
// configuration export can be written to the selected local destination.
class AccountSettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList accounts READ accounts NOTIFY changed)
    Q_PROPERTY(QString selectedId READ selectedId NOTIFY changed)
    Q_PROPERTY(QVariantMap selectedAccount READ selectedAccount NOTIFY changed)
    Q_PROPERTY(QString activeId READ activeId NOTIFY changed)
    Q_PROPERTY(QString activeName READ activeName NOTIFY changed)
    Q_PROPERTY(QString snapshotToken READ snapshotToken NOTIFY changed)
    Q_PROPERTY(bool available READ available NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
    Q_PROPERTY(QString draftMode READ draftMode NOTIFY draftChanged)
    Q_PROPERTY(QVariantMap draftAccount READ draftAccount NOTIFY draftChanged)
    Q_PROPERTY(QVariantList catalogChoices READ catalogChoices NOTIFY catalogChanged)
    Q_PROPERTY(bool catalogReady READ catalogReady NOTIFY catalogChanged)
public:
    explicit AccountSettings(QObject *parent = nullptr);
    ~AccountSettings() override;
    void setTransport(DshTransport *transport);
    void confirmModelSelection(DshTransport *source, const QString &provider, const QString &model);
    const QVariantList &accounts() const { return m_accounts; }
    QString selectedId() const { return m_selectedId; }
    QVariantMap selectedAccount() const;
    QString activeId() const { return m_snapshot.activeId; }
    QString activeName() const;
    QString snapshotToken() const;
    bool available() const { return m_available; }
    bool busy() const { return m_busy; }
    QString statusText() const { return m_status; }
    QString draftMode() const;
    QVariantMap draftAccount() const;
    const QVariantList &catalogChoices() const { return m_catalog.choices; }
    bool catalogReady() const;
    Q_INVOKABLE void open();
    Q_INVOKABLE void close();
    Q_INVOKABLE void reload();
    Q_INVOKABLE void select(const QString &id);
    Q_INVOKABLE void beginCreate(const QString &token);
    Q_INVOKABLE void beginEdit(const QString &id, const QString &token);
    Q_INVOKABLE void beginDelete(const QString &id, const QString &token);
    Q_INVOKABLE void beginRevoke(const QString &id, const QString &token);
    Q_INVOKABLE void cancel();
    Q_INVOKABLE void discoverCatalog(const QString &draftBaseURL);
    Q_INVOKABLE void clearCatalog();
    Q_INVOKABLE void save(const QString &name, const QString &baseURL, const QString &model, const QString &secret, bool changeDefault = false);
    Q_INVOKABLE void confirmDelete();
    Q_INVOKABLE void confirmRevoke();
    Q_INVOKABLE void exportConfiguration(QQuickItem *opener, const QString &token);
    Q_INVOKABLE void switchDefault(const QString &id, const QString &token);
signals:
    void changed();
    void draftChanged();
    void catalogChanged();
    void inputRejected(const QString &field);
    void operationFinished(bool success);
    void providersRemoved(DshTransport *source, const QStringList &ids);
private:
    struct Account {
        QString id, name, baseURL, model;
        bool configured = false;
        QString label;
        QStringList models;
    };
    struct Snapshot {
        QList<Account> accounts;
        QString activeId;
        QJsonObject defaultSelection;
        qint64 revision = -1, defaultRevision = -1;
    };
    struct Intent {
        QString op, id;
        Account account;
        Snapshot before;
        QString defaultModel;
        bool replacesModels = false;
        bool replacesCredential = false;
    };
    struct Catalog {
        QString id, baseURL, proof;
        QVariantList choices;
        qint64 revision = -1, defaultRevision = -1;
        quint64 generation = 0;
    };
    enum class Draft { None, Create, Edit, Delete, Revoke };

    bool current(quint64 generation) const;
    bool ready() const;
    bool acceptAction(const QString &id, const QString &token, bool needsSelection);
    void resetHost();
    void clear();
    void clearDraft();
    void reject(const QString &message, const QString &field = {});
    void beginDraft(Draft mode, const QString &id);
    void refreshAccounts(bool cancellingEdit);
    void readSnapshot(quint64 generation, std::function<void(Snapshot, QString)> done);
    void adopt(Snapshot snapshot, const QString &preferredId);
    void mutate(QJsonObject body, Intent intent);
    void finishExport(quint64 generation, bool success, const QString &message);
    static bool validExport(const QJsonValue &value, const Snapshot &snapshot);
    static const Account *find(const Snapshot &snapshot, const QString &id);
    static QVariantMap row(const Account &account, const QString &activeId);
    static bool parseSnapshot(const QJsonValue &value, Snapshot &snapshot);
    static bool sameAccount(const Account &left, const Account &right);
    static bool sameSnapshot(const Snapshot &left, const Snapshot &right);
    static bool confirms(const Snapshot &after, Intent &intent);
    static QString failure(const QJsonValue &value, const QString &error, const Intent *intent = nullptr);
    static QString successMessage(const Intent &intent);

    QPointer<DshTransport> m_transport;
    std::unique_ptr<QObject> m_request;
    Snapshot m_snapshot, m_draftSnapshot;
    // Visible rows and write authority expire on refresh. Only confirmed IDs
    // survive a failed read, and only for this open page and connection.
    QStringList m_confirmedIds;
    Catalog m_catalog;
    QVariantList m_accounts;
    QString m_selectedId, m_draftId, m_status;
    QString m_reviewAccountId;
    quint64 m_generation = 0;
    Draft m_draft = Draft::None;
    bool m_open = false;
    bool m_available = false;
    bool m_busy = false;
    bool m_discovering = false;
    bool m_requiresSecret = false;
};
