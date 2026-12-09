#pragma once

#include <QHash>
#include <QJsonObject>
#include <QProcess>
#include <QTimer>
#include <functional>

// Private pipes to the installation-owned Node entry. Never opens a network socket or a business file.
class LocalStagingPipe final : public QObject {
    Q_OBJECT
public:
    using Reply = std::function<void(QJsonValue, QString)>;
    ~LocalStagingPipe() override;
    bool start();
    bool starting() const { return process && host.isEmpty(); }
    const QString &hostId() const { return host; }
    void request(const QByteArray &method, const QJsonObject &body, Reply reply);
signals:
    void available();
    void lost();
private:
    void receive();
    void discard();
    QProcess *process = nullptr;
    QTimer deadline;
    QByteArray buffer;
    QString host;
    qint64 serial = 0;
    QHash<qint64, Reply> pending;
};
