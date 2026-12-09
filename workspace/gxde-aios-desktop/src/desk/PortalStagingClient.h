#pragma once

#include "LocalStagingPipe.h"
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
    using SpeechDone = std::function<void(std::optional<QString> text, const QString &error)>;
    enum class StageOutcome { Saved, NotSubmitted, Rejected, Unconfirmed };
    using StageDone = std::function<void(StageOutcome, const QStringList &itemIds, const QString &message)>;
    explicit PortalStagingClient(DshTransport &transport, QObject *parent = nullptr);
    bool ready() const { return m_ready && (m_localMode ? !m_pipe.hostId().isEmpty() : !m_streamOffline); }
    void openManual();
    void setStreamOffline(bool offline);
    bool busy() const { return m_request != Idle || m_pipe.starting(); }
    qint64 revision() const { return m_revision; }
    void refresh();
    bool stage(const QJsonArray &items, StageDone done = {});
    bool reorder(const QStringList &ids);
    bool remove(const QStringList &ids, Done done = {});
    bool pin(const QString &id, bool pinned);
    bool bytes(const QString &id, BytesDone done);
    bool prepareSpeech(const QString &id, SpeechDone done);

signals:
    void snapshotChanged(const QJsonArray &items);
    void operationFailed(const QString &message);
    void removalReconciled(const QStringList &ids, const QString &message);
    void stateChanged();

private:
    enum Request { Idle, Reading, PreparingWrite, Writing };
    struct Blob { QString hash; qint64 length; };
    struct RemovalReview { QUrl origin; QString host; qint64 revision; QStringList ids; };
    QString pendingRemovalMessage() const;
    bool localHost() const;
    QUrl origin() const;
    void request(const QByteArray &method, const QJsonObject &body, LocalStagingPipe::Reply done);
    bool writable(QString &message) const;
    void reset();
    void failRequest(const QString &message, StageOutcome outcome = StageOutcome::Unconfirmed, bool keepReady = false);
    bool mutate(QJsonObject body, Done done = {}, const QStringList &removing = {}, StageDone staged = {});
    bool adopt(const QJsonObject &reply, const QJsonObject &request, QStringList &added);
    DshTransport &m_transport;
    LocalStagingPipe m_pipe;
    bool m_localMode = false;
    QString m_host;
    qint64 m_revision = -1;
    QHash<QString, Blob> m_blobs;
    std::optional<RemovalReview> m_removal; // Correlation only; never a request to replay.
    StageDone m_stageDone;
    quint64 m_epoch = 0;
    Request m_request = Idle;
    bool m_ready = false;
    bool m_streamOffline = false;
};
