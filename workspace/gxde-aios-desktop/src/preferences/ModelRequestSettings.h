#pragma once

#include <QJsonObject>
#include <QList>
#include <QObject>
#include <QPointer>
#include <QStringList>
#include <QVariantList>
#include <functional>

class DshTransport;

class ModelRequestSettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList targets READ targets NOTIFY changed)
    Q_PROPERTY(int selectedIndex READ selectedIndex NOTIFY changed)
    Q_PROPERTY(QString cap READ cap NOTIFY changed)
    Q_PROPERTY(bool writable READ writable NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
public:
    explicit ModelRequestSettings(DshTransport *transport, QObject *parent = nullptr);
    QVariantList targets() const { return m_targets; }
    int selectedIndex() const { return m_selected; }
    QString cap() const { return m_cap; }
    bool writable() const { return m_writable; }
    bool busy() const { return m_busy; }
    QString statusText() const { return m_status; }
    Q_INVOKABLE void open();
    Q_INVOKABLE void close();
    Q_INVOKABLE void select(int index);
    Q_INVOKABLE void save(const QString &limit);
signals:
    void changed();
    void loaded();
    void saveFinished();
private:
    struct Target {
        QString provider, model, ns, cap;
        QStringList profilePath, rowPath;
        qint64 revision = -1;
        bool keyed = false;
        bool valid = true;
    };
    struct Snapshot {
        QList<Target> rows;
        bool writable = false;
        bool catalogUnavailable = false;
    };
    bool current(quint64 generation) const;
    void clear();
    void resetHost();
    void readSnapshot(quint64 generation, std::function<void(Snapshot, QString)> done);
    void adopt(Snapshot snapshot);
    static bool confirm(const Target &target, const QJsonObject &receipt, qint64 cap, qint64 &revision);

    QPointer<DshTransport> m_transport;
    QList<Target> m_rows;
    QVariantList m_targets;
    QString m_provider, m_model, m_cap, m_status;
    quint64 m_generation = 0;
    int m_selected = -1;
    bool m_open = false;
    bool m_writable = false;
    bool m_busy = false;
};
