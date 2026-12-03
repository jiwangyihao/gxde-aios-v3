#pragma once
#include <QJsonArray>
#include <QObject>
#include <QVariantList>

class OwnedEngine;

// The file belongs to the explicitly selected local web profile. A launch URL is not file authority.
class McpStdioSettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString profileHome READ profileHome NOTIFY changed)
    Q_PROPERTY(bool authorized READ authorized NOTIFY changed)
    Q_PROPERTY(QVariantList entries READ entries NOTIFY changed)
    Q_PROPERTY(QString status READ status NOTIFY changed)
public:
    explicit McpStdioSettings(OwnedEngine &engine, QObject *parent = nullptr);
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
    struct Row { QString name; int patch, slot; bool enabled; };
    struct Snapshot { QJsonArray patches; QList<Row> rows; QByteArray fingerprint; };
    bool fail(const QString &message);
    bool scan(Snapshot &state);
    bool publish(const QJsonArray &patches);
    const Row *row(const QString &name) const;
    OwnedEngine &m_engine;
    QString m_root, m_status;
    Snapshot m_snapshot;
};
