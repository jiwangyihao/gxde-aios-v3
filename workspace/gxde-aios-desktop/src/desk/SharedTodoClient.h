#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QObject>
#include <QPointer>
#include <QTimer>
#include <QUrl>
#include <QVariantList>
#include <QVariantMap>
#include <memory>

class DshTransport;

// An authenticated owner's shared list, independent of DeskStore. ownerId is an
// opaque connection-bound gesture handle, not a host ID or an authorization token.
// Capture it with the row/order revision; never refresh either while finishing a gesture.
class SharedTodoClient final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool authenticated READ authenticated NOTIFY authenticatedChanged)
    Q_PROPERTY(bool ready READ ready NOTIFY readyChanged)
    Q_PROPERTY(bool awaitingSnapshot READ awaitingSnapshot NOTIFY awaitingSnapshotChanged)
    Q_PROPERTY(bool busy READ busy NOTIFY busyChanged)
    Q_PROPERTY(QString ownerId READ ownerId NOTIFY ownerIdChanged)
    Q_PROPERTY(QString hostId READ hostId NOTIFY hostIdChanged)
    Q_PROPERTY(QString orderRevision READ orderRevision NOTIFY orderRevisionChanged)
    Q_PROPERTY(QString error READ error NOTIFY errorChanged)
    Q_PROPERTY(QString unconfirmedAdd READ unconfirmedAdd NOTIFY addReviewChanged)
    Q_PROPERTY(bool canReeditAdd READ canReeditAdd NOTIFY addReviewChanged)
    Q_PROPERTY(QVariantList todos READ todos NOTIFY todosChanged)
    Q_PROPERTY(quint64 epoch READ epoch NOTIFY epochChanged)
public:
    explicit SharedTodoClient(DshTransport *transport, QObject *parent = nullptr);
    ~SharedTodoClient() override;

    bool authenticated() const { return m_authenticated; }
    bool ready() const { return m_ready; }
    bool awaitingSnapshot() const { return !m_ready && m_request && !m_mutating; }
    bool busy() const { return m_mutating; } // Polls must not disable a held gesture.
    QString ownerId() const { return m_ownerId; }
    QString hostId() const { return m_owner.value("hostId").toString(); }
    QString orderRevision() const { return m_orderRevision; }
    QString error() const { return m_error; }
    QString unconfirmedAdd() const { return m_addReview.text; }
    bool canReeditAdd() const;
    QVariantList todos() const { return m_todos; }
    quint64 epoch() const { return m_epoch; }

    // Active means selected and visible. Deactivation retires GETs; an already
    // submitted POST can still complete. Failed reads/writes require a manual
    // refresh, which only reads and never replays a mutation.
    Q_INVOKABLE void setActive(bool active);
    Q_INVOKABLE void refresh();
    // Local acknowledgement of the review, not a retry or a business mutation.
    Q_INVOKABLE void finishAddReview();

    // true means submitted, not committed. No optimistic changes or retries.
    // A double preserves invalid fractional/unsafe QML revisions for rejection.
    Q_INVOKABLE bool addTodo(const QString &ownerId, const QString &text);
    Q_INVOKABLE bool updateTodo(const QString &ownerId, const QString &id, double expectedRevision,
                                const QVariantMap &patch);
    Q_INVOKABLE bool removeTodo(const QString &ownerId, const QString &id, double expectedRevision);
    Q_INVOKABLE bool clearCompleted(const QString &ownerId, const QJsonArray &rows);
    Q_INVOKABLE bool moveTodo(const QString &ownerId, const QString &id, const QString &beforeId,
                              const QString &expectedOrderRevision);

signals:
    // Install every property before notifying; identical polls retain delegates.
    void epochChanged();
    void authenticatedChanged();
    void ownerIdChanged();
    void hostIdChanged();
    void orderRevisionChanged();
    void todosChanged();
    void readyChanged();
    void awaitingSnapshotChanged();
    void busyChanged();
    void errorChanged();
    void addReviewChanged();
    // Business refusals install the authoritative snapshot. Local admission
    // failures emit synchronously. A retired write or missing/untrustworthy
    // receipt reports todo/outcome-unknown, and is never replayed.
    void mutationFinished(bool ok, QString code);

private:
    enum Change : unsigned {
        Authenticated = 1 << 0, Ready = 1 << 1, Busy = 1 << 2, Owner = 1 << 3,
        Todos = 1 << 4, Error = 1 << 5, Epoch = 1 << 6, Order = 1 << 7, AddReview = 1 << 8,
        AwaitingSnapshot = 1 << 9
    };
    struct Snapshot {
        QJsonObject owner;
        QJsonArray items;
        QString orderRevision;
        bool rowsChanged = false;
    };
    struct Envelope {
        Snapshot snapshot;
        QString code;
        bool ok = false;
    };

    bool current(quint64 epoch, const QUrl &authority) const;
    void resetConnection(bool authenticated = false);
    void readSnapshot(bool explicitRefresh);
    bool submit(const QString &ownerId, QJsonObject body);
    bool dispatch(QJsonObject body, bool mutation, bool explicitRefresh);
    void complete(quint64 request, quint64 epoch, const QUrl &authority, bool mutation,
                  bool explicitRefresh, QJsonValue value, QString failure);
    bool decode(const QJsonValue &value, bool mutation, Envelope &result, QString &failure) const;
    unsigned install(Snapshot snapshot);
    unsigned setError(QString error);
    unsigned retireAdd(bool unknown);
    void publish(unsigned changes);
    bool reject(const QString &code, const QString &message);
    void schedulePoll();

    QPointer<DshTransport> m_transport;
    QTimer m_poll;
    // Retiring this owner aborts only our request and suppresses its callback.
    std::unique_ptr<QObject> m_request;
    // An add has no client-generated row ID. Never infer its outcome by matching text.
    struct { QString text, hostId; QUrl authority; } m_addReview;
    QString m_sentAdd;
    QUrl m_authority;
    QJsonObject m_owner;
    QJsonArray m_items;
    QVariantList m_todos;
    QString m_ownerId, m_orderRevision, m_error;
    quint64 m_epoch = 1;
    quint64 m_requestId = 0;
    bool m_active = false;
    bool m_authenticated = false;
    bool m_ready = false;
    bool m_mutating = false;
    bool m_requestSent = false;
    bool m_pollPaused = false;
    bool m_unknownOutcome = false;
};
