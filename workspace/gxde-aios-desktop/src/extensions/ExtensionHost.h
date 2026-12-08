#pragma once

#include <QElapsedTimer>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QObject>
#include <QSet>
#include <QSettings>
#include <QTimer>
#include <QUrl>
#include <QVariantList>
#include <QWebSocket>
#include <memory>

class DshTransport;

class ExtensionHost : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList plugins READ plugins NOTIFY changed)
    Q_PROPERTY(QString bridgeVersion READ bridgeVersion NOTIFY changed)
    Q_PROPERTY(QStringList slotNames READ slotNames CONSTANT)
    Q_PROPERTY(int revision READ revision NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString lastError READ lastError NOTIFY changed)
    Q_PROPERTY(QVariantMap panel READ panel NOTIFY changed)
    Q_PROPERTY(bool panelVisible READ panelVisible NOTIFY changed)
    Q_PROPERTY(bool panelBusy READ panelBusy NOTIFY changed)
    Q_PROPERTY(QUrl xiaoaiTitleAvatar READ xiaoaiTitleAvatar CONSTANT)
    Q_PROPERTY(QUrl xiaoaiHeroAvatar READ xiaoaiHeroAvatar CONSTANT)
    Q_PROPERTY(QVariantList mascotPacks READ mascotPacks NOTIFY mascotChanged)
    Q_PROPERTY(QString mascotDirectory READ mascotDirectory WRITE setMascotDirectory NOTIFY mascotChanged)
    Q_PROPERTY(QString selectedMascot READ selectedMascot WRITE selectMascot NOTIFY mascotChanged)
    Q_PROPERTY(bool mascotEnabled READ mascotEnabled WRITE setMascotEnabled NOTIFY mascotChanged)
    Q_PROPERTY(QString mascotSource READ mascotSource NOTIFY mascotChanged)
    Q_PROPERTY(QString mascotCredit READ mascotCredit NOTIFY mascotChanged)
    Q_PROPERTY(QString mascotShortCredit READ mascotShortCredit NOTIFY mascotChanged)
    Q_PROPERTY(QVariantMap mascotArtwork READ mascotArtwork NOTIFY mascotChanged)
    Q_PROPERTY(QString mascotLicenseText READ mascotLicenseText NOTIFY mascotChanged)
    Q_PROPERTY(QString mascotError READ mascotError NOTIFY mascotChanged)
    Q_PROPERTY(bool darkTheme READ darkTheme WRITE setDarkTheme NOTIFY mascotChanged)
    Q_PROPERTY(bool webExtensionsEnabled READ webExtensionsEnabled WRITE setWebExtensionsEnabled NOTIFY preferencesChanged)
    Q_PROPERTY(QUrl webExtensionUrl READ webExtensionUrl WRITE setWebExtensionUrl NOTIFY preferencesChanged)
public:
    explicit ExtensionHost(DshTransport *transport = nullptr, QObject *parent = nullptr, const QString &settingsFile = {});
    ~ExtensionHost() override;
    QVariantList plugins() const;
    QString bridgeVersion() const { return m_bridgeVersion; }
    QStringList slotNames() const;
    int revision() const { return m_revision; }
    bool busy() const { return m_loading; }
    QString lastError() const { return m_error; }
    QVariantMap panel() const;
    bool panelVisible() const { return m_panelVisible; }
    bool panelBusy() const { return m_panelLoading; }
    QUrl xiaoaiTitleAvatar() const;
    QUrl xiaoaiHeroAvatar() const;
    QVariantList mascotPacks() const { return m_packs; }
    QString mascotDirectory() const { return m_packDirectory; }
    QString selectedMascot() const { return m_selectedPack; }
    bool mascotEnabled() const { return m_mascotEnabled; }
    Q_INVOKABLE void setMascotEnabled(bool enabled);
    QString mascotSource() const { return m_mascotSource; }
    QString mascotCredit() const { return m_mascotCredit; }
    QString mascotShortCredit() const;
    QVariantMap mascotArtwork() const { return m_mascotArtwork; }
    QString mascotLicenseText() const { return m_mascotArtwork.value(QStringLiteral("licenseText")).toString(); }
    QString mascotError() const { return m_mascotError; }
    bool darkTheme() const { return m_dark; }
    bool webExtensionsEnabled() const { return m_webEnabled; }
    QUrl webExtensionUrl() const { return m_webUrl; }

    Q_INVOKABLE void refresh();
    Q_INVOKABLE void setPluginEnabled(const QString &package, bool enabled);
    Q_INVOKABLE QVariantList entriesForSlot(const QString &slot, const QString &sessionId = {}, const QString &messageId = {}) const;
    Q_INVOKABLE QVariantList turnNotes(const QString &sessionId, const QString &turn) const;
    Q_INVOKABLE void activateContribution(const QString &package, const QString &surface, const QString &id,
                                         const QString &sessionId = {}, const QString &messageId = {});
    Q_INVOKABLE void invokePanel(const QString &viewToken, const QString &action, const QVariantMap &args);
    Q_INVOKABLE bool actionBusy(const QString &package, const QString &id, const QString &action = {}) const;
    Q_INVOKABLE void closePanel();
    Q_INVOKABLE void refreshPanel();
    Q_INVOKABLE QString watchSlot(const QString &slot, const QString &sessionId, const QString &messageId);
    Q_INVOKABLE void unwatchSlot(const QString &token);
    Q_INVOKABLE QString watchPanelData(const QString &package, const QString &id,
                                      const QString &sessionId = {}, const QString &messageId = {});
    Q_INVOKABLE QVariantMap panelData(const QString &token) const;
    Q_INVOKABLE void unwatchPanelData(const QString &token);
    Q_INVOKABLE QString imageSource(const QString &package, const QString &source);
    Q_INVOKABLE void dismissError();
    Q_INVOKABLE void reloadMascots();
    Q_INVOKABLE void selectMascot(const QString &id);
    Q_INVOKABLE void openWebExtensions();
    Q_INVOKABLE void openWebExtensionAddress(const QString &address);
    void setMascotDirectory(const QString &directory);
    void setDarkTheme(bool dark);
    void setWebExtensionsEnabled(bool enabled);
    void setWebExtensionUrl(const QUrl &url);

    // Shared ingestion path for HTTP and deterministic offline consumers/tests.
    bool ingestContributions(const QJsonObject &response);

signals:
    void changed();
    void mascotChanged();
    void preferencesChanged();
    void insertRequested(QString sessionId, QString text);
    void copyRequested(QString text);
    void pageRequested(QString page);
    void noticeRequested(QString text);
    void openExternalRequested(QUrl url);

private:
    struct Invocation {
        QString package, id, surface, sessionId, messageId, action;
        quint64 epoch = 0;
        quint64 panelGeneration = 0;
        qint64 deadline = 0;
    };
    struct Subscription {
        QString package, id, sessionId, messageId, revision;
        QJsonValue data;
        enum Kind { Strip, Panel, PanelObserver, TurnNote } kind = Strip;
        QString observerToken;
    };
    struct PanelDataWatch {
        Subscription target;
        QString key;
        quint64 catalogGeneration = 0, request = 0;
        bool attempted = false, live = false;
    };
    void touch();
    void fail(const QString &message);
    void resetHost();
    void invalidateCatalog(const QString &reason);
    const QJsonObject contribution(const QString &package, const QString &surface, const QString &id) const;
    bool enabled(const QString &package) const;
    void openPanel(const QString &package, const QString &id, const QString &sessionId, const QString &messageId);
    void requestPanel();
    bool canReloadPanel() const;
    bool retirePanelGeneration();
    void invalidatePanel(const QString &reason = {});
    QString panelSubscriptionKey() const;
    void invoke(const Invocation &invocation, const QJsonObject &args = {});
    void applyEffects(const Invocation &invocation, const QJsonArray &effects, bool deferred = false, bool staticAction = false);
    void updatePanelRendering();
    QUrl endpoint(const QString &path, const QString &sessionId = {}, const QString &messageId = {}) const;
    void connectStream();
    void reconcileSubscriptions();
    void requestPanelData(const QString &token);
    void sendSubscription(const QString &key);
    void streamMessage(const QString &message);
    void sendFrame(const QJsonObject &message);
    void finishPending(const QString &id, const QJsonObject &message);
    void updateMascot();
    static QString invocationKey(const Invocation &invocation);
    static QJsonObject scope(const QString &sessionId, const QString &messageId);

    DshTransport *m_transport;
    std::unique_ptr<QSettings> m_settings;
    QJsonArray m_plugins;
    QString m_bridgeVersion;
    QSet<QString> m_enabled;
    QHash<QString, Invocation> m_inflight, m_pending;
    QHash<QString, QPair<qint64, QJsonObject>> m_earlyCompletions;
    QHash<QString, QVariantMap> m_watches;
    QHash<QString, Subscription> m_subscriptions;
    QHash<QString, PanelDataWatch> m_panelDataWatches;
    QHash<QString, QString> m_images;
    QWebSocket m_socket;
    QTimer m_reconnect, m_heartbeat, m_expiry, m_refreshDebounce;
    QElapsedTimer m_clock;
    qint64 m_lastFrame = 0;
    qsizetype m_imageBytes = 0;
    quint64 m_epoch = 0, m_panelGeneration = 0, m_catalogGeneration = 0, m_serial = 0;
    int m_revision = 0, m_backoff = 0;
    bool m_loading = false, m_panelVisible = false, m_panelLoading = false, m_streamReady = false, m_streamInterrupted = false;
    QString m_error, m_connection;
    QJsonObject m_panel;
    QVariantMap m_rendered;
    QVariantList m_packs;
    QVariantMap m_mascotArtwork;
    QString m_packDirectory, m_selectedPack, m_mascotSource, m_mascotCredit, m_mascotError;
    bool m_dark = false, m_webEnabled = false, m_mascotEnabled = false;
    QUrl m_webUrl;
};
