#pragma once

#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QObject>
#include <QStringList>
#include <QUrl>
#include <functional>
#include <optional>

class DshTransport;

// A view of one authenticated host's desktop staging bucket. No disk writer or offline queue.
class PortalStagingClient final : public QObject {
    Q_OBJECT
public:
    using Done = std::function<void(const QStringList &itemIds)>;
    using BytesDone = std::function<void(const QByteArray &bytes)>;
    explicit PortalStagingClient(DshTransport &transport, QObject *parent = nullptr);
    bool ready() const { return m_ready; }
    bool busy() const { return m_request != Idle; }
    void refresh();
    bool stage(const QJsonArray &items, Done done = {});
    bool reorder(const QStringList &ids);
    bool remove(const QStringList &ids, Done done = {});
    bool pin(const QString &id, bool pinned);
    bool bytes(const QString &id, BytesDone done);

signals:
    void snapshotChanged(const QJsonArray &items);
    void operationFailed(const QString &message);
    void removalReconciled(const QStringList &ids, const QString &message);
    void stateChanged();

private:
    enum Request { Idle, Reading, Writing };
    struct Blob { QString hash; qint64 length; };
    struct RemovalReview { QUrl origin; QString host; qint64 revision; QStringList ids; };
    QString pendingRemovalMessage() const;
    bool localHost() const;
    bool writable();
    void reset();
    void failRequest(const QString &message);
    bool mutate(QJsonObject body, Done done = {}, const QStringList &removing = {});
    bool adopt(const QJsonObject &reply, const QJsonObject &request, QStringList &added);
    DshTransport &m_transport;
    QString m_host;
    qint64 m_revision = -1;
    QHash<QString, Blob> m_blobs;
    std::optional<RemovalReview> m_removal; // Correlation only; never a request to replay.
    quint64 m_epoch = 0;
    Request m_request = Idle;
    bool m_ready = false;
};
