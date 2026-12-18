#pragma once
#include <QHash>
#include <QJsonArray>
#include <QObject>
#include <QSet>
#include <QTemporaryFile>
#include <QVariantList>
#include <memory>

class OwnedEngine;

// Writes the desktop-owned overlay passed to the official local DSH launch.
class McpStdioSettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString profileHome READ profileHome NOTIFY changed)
    Q_PROPERTY(bool authorized READ authorized NOTIFY changed)
    Q_PROPERTY(QVariantList entries READ entries NOTIFY changed)
    Q_PROPERTY(QString status READ status NOTIFY changed)
public:
    explicit McpStdioSettings(OwnedEngine &engine, QObject *parent = nullptr);
    static QString localHome(const QString &configured);
    enum class LaunchOverlayStatus { Ready, InvalidOverlay };
    struct LaunchOverlay {
        QString path;
        std::unique_ptr<QTemporaryFile> launchCopy;
        QHash<QString, QByteArray> enabled;
        QSet<QByteArray> failed;
        QSet<QByteArray> unavailable;
        bool unconfirmed = false;
        void readInventory(const QJsonValue &reply);
    };
    static LaunchOverlayStatus launchOverlay(const QString &root, LaunchOverlay &overlay);
    QString profileHome() const;
    bool authorized() const { return !m_root.isEmpty() && m_root == profileHome(); }
    QVariantList entries() const;
    QString status() const { return m_status; }
    Q_INVOKABLE bool readLocal();
    Q_INVOKABLE void close();
    Q_INVOKABLE bool saveDisabled(const QString &input);
    Q_INVOKABLE bool setEnabled(const QString &name, bool enabled, bool consent);
    Q_INVOKABLE bool remove(const QString &name, bool consent);
signals:
    void changed();
    void clearDraft();
private:
    struct Row { QString name; int patch; bool enabled; QByteArray fingerprint; };
    struct Snapshot { QJsonArray patches; QList<Row> rows; QByteArray fingerprint; };
    bool fail(const QString &message);
    bool scan(Snapshot &state);
    bool publish(const QJsonArray &patches);
    const Row *row(const QString &name) const;
    OwnedEngine &m_engine;
    QString m_root, m_status;
    Snapshot m_snapshot;
};
