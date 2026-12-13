#pragma once

#include <QHash>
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
    Q_PROPERTY(QString contextWindow READ contextWindow NOTIFY changed)
    Q_PROPERTY(bool hasContextOverride READ hasContextOverride NOTIFY changed)
    Q_PROPERTY(bool contextWritable READ contextWritable NOTIFY changed)
    Q_PROPERTY(QString pricingOrigin READ pricingOrigin NOTIFY changed)
    Q_PROPERTY(QVariantMap pricing READ pricing NOTIFY changed)
    Q_PROPERTY(bool pricingWritable READ pricingWritable NOTIFY changed)
    Q_PROPERTY(bool writable READ writable NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
public:
    explicit ModelRequestSettings(DshTransport *transport, QObject *parent = nullptr);
    QVariantList targets() const { return m_targets; }
    int selectedIndex() const { return m_selected; }
    QString cap() const { return m_cap; }
    QString contextWindow() const { return m_contextWindow; }
    bool hasContextOverride() const { return m_hasContextOverride; }
    bool contextWritable() const { return m_contextWritable; }
    QString pricingOrigin() const;
    QVariantMap pricing() const;
    bool pricingWritable() const;
    bool writable() const { return m_writable; }
    bool busy() const { return m_busy; }
    QString statusText() const { return m_status; }
    void removeProviders(DshTransport *source, const QStringList &ids);
    Q_INVOKABLE void open();
    Q_INVOKABLE void close();
    Q_INVOKABLE void select(int index);
    Q_INVOKABLE void save(const QString &limit);
    Q_INVOKABLE void saveContextWindow(const QString &limit);
    Q_INVOKABLE void clearContextWindow();
    Q_INVOKABLE void savePricing(const QString &currency, const QString &perTokens, const QString &input,
                                 const QString &output, const QString &cachedRead, const QString &cachedWrite);
signals:
    void changed();
    void loaded();
    void saveFinished();
    void selectionConfirmed(DshTransport *source, const QString &provider, const QString &model);
private:
    struct Target {
        QString provider, model, ns, cap;
        QString contextWindow, userWindow, baseWindow;
        QString pricingOrigin;
        QJsonObject contextRow;
        QStringList profilePath, rowPath;
        qint64 revision = -1;
        bool keyed = false;
        bool valid = true;
        bool contextValid = false;
        bool hasContextOverride = false;
    };
    struct Snapshot {
        QList<Target> rows;
        QHash<QString, QString> accountNames;
        bool writable = false;
        bool catalogUnavailable = false;
    };
    bool current(quint64 generation) const;
    void clear();
    void resetHost();
    void loadTargets(bool explicitChoice);
    void readSnapshot(quint64 generation, std::function<void(Snapshot, QString)> done);
    void adopt(Snapshot snapshot);
    static bool confirm(const Target &target, const QJsonObject &receipt, qint64 cap, qint64 &revision);
    static QJsonValue modelRow(const Target &target, const QJsonValue &layer, bool &valid);
    static bool sameContextSiblings(const QJsonObject &before, const QJsonObject &after);
    static void readContext(Target &target, const QJsonObject &section);
    static bool confirmContext(const Target &target, const QJsonObject &receipt,
                               const QString &requested, bool unset, Target &confirmed);
    static bool quoteForm(const QJsonObject &form);
    static QString quoteOrigin(const QJsonObject &profile, const QJsonObject &owner);
    static bool confirmPricing(const Target &target, const QJsonObject &receipt, const QJsonObject &quote,
                               Target &confirmed);
    void changeContextWindow(const QString &requested, bool unset);

    QPointer<DshTransport> m_transport;
    QList<Target> m_rows;
    QVariantList m_targets;
    QString m_provider, m_model, m_cap, m_status;
    QString m_contextWindow;
    quint64 m_generation = 0;
    int m_selected = -1;
    bool m_open = false;
    bool m_writable = false;
    bool m_hasContextOverride = false;
    bool m_contextWritable = false;
    bool m_loadingTargets = false;
    bool m_busy = false;
};
