#pragma once

#include "preferences/PreferenceOutcome.h"

#include <QObject>
#include <QByteArray>
#include <QDateTime>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QPointer>
#include <QTemporaryDir>
#include <functional>
#include <QStringList>
#include <QList>
#include <QMimeData>
#include <QUrl>
#include <QVariantList>
#include <QVariantMap>
#include <QWindow>
#include <memory>

class LinkDownload;
class PortalMedia;
class PortalStagingClient;

class DeskStore : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QVariantList items READ items NOTIFY itemsChanged)
    Q_PROPERTY(bool hasStagedItems READ hasStagedItems NOTIFY itemsChanged)
    Q_PROPERTY(bool hasPortalSnapshot READ hasPortalSnapshot NOTIFY portalStateChanged)
    Q_PROPERTY(bool portalReady READ portalReady NOTIFY portalStateChanged)
    Q_PROPERTY(bool portalBusy READ portalBusy NOTIFY portalStateChanged)
    Q_PROPERTY(qint64 portalRevision READ portalRevision NOTIFY portalStateChanged)
    Q_PROPERTY(bool stagingPending READ stagingPending NOTIFY portalStateChanged)
    Q_PROPERTY(bool choosingFiles READ choosingFiles NOTIFY choosingFilesChanged)
    Q_PROPERTY(QString error READ error NOTIFY errorChanged)
    Q_PROPERTY(bool todoOnTop READ todoOnTop WRITE setTodoOnTop NOTIFY todoOnTopChanged)
    Q_PROPERTY(QVariantMap todoGeometry READ todoGeometry NOTIFY todoGeometryChanged)
    Q_PROPERTY(int maximumItems READ maximumItems CONSTANT)
    Q_PROPERTY(QString dataDirectory READ dataDirectory NOTIFY dataDirectoryChanged)
    Q_PROPERTY(bool dataDirectoryFixed READ dataDirectoryFixed CONSTANT)
    Q_PROPERTY(QString dataDirectoryRecoveryHint READ dataDirectoryRecoveryHint CONSTANT)
    Q_PROPERTY(bool readingAudioProperties READ readingAudioProperties NOTIFY readingAudioPropertiesChanged)
    Q_PROPERTY(QVariantList activeDownloads READ activeDownloads NOTIFY activeDownloadsChanged)
    Q_PROPERTY(QVariantList mediaActions READ mediaActions NOTIFY mediaChanged)
    Q_PROPERTY(bool mediaRunning READ mediaRunning NOTIFY mediaChanged)

public:
    explicit DeskStore(QObject *parent = nullptr);
    explicit DeskStore(const QString &storageDirectory, QObject *parent = nullptr);
    void bindPortal(PortalStagingClient *client);
    bool hasPortalSnapshot() const;
    bool portalReady() const;
    bool portalBusy() const;
    qint64 portalRevision() const;
    bool stagingPending() const { return m_staging; }
    bool prepareItem(const QString &id, std::function<void(bool)> done);
    bool readingAudioProperties() const { return m_readingAudio; }
    Q_INVOKABLE void readAudioProperties(const QString &id, const QString &token);
    QVariantList activeDownloads() const;
    Q_INVOKABLE void cancelDownload(const QString &id);
    QVariantList mediaActions() const;
    bool mediaRunning() const;
    Q_INVOKABLE void inspectMedia(const QString &id);
    Q_INVOKABLE void confirmMedia(const QString &id, const QString &action, qint64 revision);
    Q_INVOKABLE void cancelMedia();

    QVariantList items() const;
    bool hasStagedItems() const { return !m_entries.isEmpty(); }
    QString error() const { return m_error; }
    bool todoOnTop() const { return m_todoOnTop; }
    QVariantMap todoGeometry() const { return m_todoGeometry; }
    int maximumItems() const { return 200; }
    QString dataDirectory() const;
    bool dataDirectoryFixed() const;
    QString dataDirectoryRecoveryHint() const;
    Q_INVOKABLE void chooseDataDirectory(QWindow *window);
    Q_INVOKABLE bool switchDataDirectory(const QString &path);
    void setTodoOnTop(bool enabled);
    PreferenceOutcome previewTodoOnTop(bool proposed) const;
    PreferenceOutcome importTodoOnTop(bool proposed);

    bool choosingFiles() const { return m_choosingFiles; }
    Q_INVOKABLE void chooseStagingFiles(QWindow *window);
    // True means submitted, never saved. IDs are published only in attachmentsStaged.
    Q_INVOKABLE bool addAttachments(const QVariantList &attachments, const QString &requestToken = QString());
    Q_INVOKABLE bool setPinned(const QString &id, bool pinned);
    Q_INVOKABLE bool moveItem(const QString &id, int index);
    Q_INVOKABLE bool removeItems(const QStringList &ids);
    Q_INVOKABLE bool removeMissing();
    Q_INVOKABLE void refreshAvailability();
    Q_INVOKABLE void openManualStaging();
    Q_INVOKABLE QVariantMap item(const QString &id) const;
    Q_INVOKABLE QVariantMap previewItem(const QString &id);
    Q_INVOKABLE QVariantList actionsFor(const QString &id) const;
    Q_INVOKABLE bool segmentText(const QString &text);
    Q_INVOKABLE bool runAction(const QString &id, const QString &action, QWindow *window = nullptr);
    Q_INVOKABLE void cancelSpeechPreparation() { ++m_speechSerial; }
    Q_INVOKABLE bool openConfirmedLocalItem(const QString &id);
    Q_INVOKABLE bool runActions(const QStringList &ids, const QString &action, QWindow *window = nullptr);
    Q_INVOKABLE bool applyToAttachments(const QString &action, const QVariantList &attachments, QWindow *window = nullptr);
    Q_INVOKABLE bool askItems(const QStringList &ids, const QString &prompt = QString());
    Q_INVOKABLE QString internalItemId(const QString &marker) const;
    Q_INVOKABLE bool reorderDrop(const QString &marker, int index);

    Q_INVOKABLE bool saveTodoGeometry(const QVariantMap &geometry);

    // A gesture token correlates a result, but is not a delivery acknowledgement.
    enum class DragDelivery { NotDelivered, Internal, Unconfirmed, ConfirmedExternal };
    struct DragOffer { QString token; std::unique_ptr<QMimeData> mime; QString previewText; };
    DragOffer beginDrag(const QString &id);
    bool completeDrag(const QString &token, DragDelivery delivery); // true only if host removal was queued
    QMimeData *createMimeData(const QString &id); // Copying starts no drag attempt.
    static QString dragMimeType();

signals:
    void dataDirectoryChanged();
    void dataDirectoryChosen(const QString &path);
    void itemsChanged();
    void portalStateChanged();
    void choosingFilesChanged();
    void attachmentsStaged(const QStringList &ids, const QString &requestToken);
    void attachmentsStageFailed(const QString &requestToken, const QString &message, bool unconfirmed);
    void previewReady(const QVariantMap &entry);
    void readingAudioPropertiesChanged();
    void audioPropertiesRead(const QString &token, const QVariantMap &report);
    void activeDownloadsChanged();
    void mediaChanged();
    void errorChanged();
    void todoOnTopChanged();
    void todoGeometryChanged();
    void operationFailed(const QString &message);
    void notice(const QString &message);
    void removalReconciled(const QStringList &ids, const QString &message);
    void askRequested(const QString &text, const QVariantList &attachments);
    void openExternalRequested(const QUrl &url);
    void localOpenRequested(const QString &id, const QString &name, const QString &path);
    // Opens an editable draft only; the formal Todo service owns submission.
    void todoRequested(const QString &text);
    void speechRequested(const QString &id, const QString &text, bool truncated);
    void decodedAddressRequested(const QString &address);
    void textResult(const QString &title, const QString &text);
    void segmentationReady(const QVariantList &words, const QString &itemId);

private:
    bool segment(const QString &text, const QString &itemId);
    struct ImageSource {
        QString path;
        QString parentIdentity;
    };
    struct Entry {
        QString id;
        QString key;
        QString name;
        QString mime;
        QString kind;
        QString text;
        QString decodedTarget; // Derived from the original spelling, never loaded from a separate persisted field.
        QUrl url;
        ImageSource imageSource; // Local admission only, never supplied by a staging snapshot.
        QString sourceParentIdentity; // Observed on native admission; absent in legacy rows.
        QString blob;
        QByteArray pendingBytes;
        bool localReference = false;
        QString payloadError;
        qint64 size = 0;
        bool pinned = false;
        bool inspectOnly = false; // Derived on admission and reload, never trusted from a manifest.
        void classifyText();
        void classifyFactory();
        bool audioCandidate() const;
    };
    struct OriginalCheck {
        qint64 size;
        QDateTime modified;
        QDateTime changed;
        QString error;
    };

    void load();
    bool fail(const QString &message);
    void clearError();
    bool saveWindowPreferences(bool onTop, const QVariantMap *geometry = nullptr);
    PreferenceOutcome todoOnTopImportStatus(bool proposed) const;
    bool normalize(const QVariantMap &attachment, Entry &entry);
    bool stageAttachments(const QVariantList &attachments, const QString &requiredAction,
                          QWindow *window = nullptr, const QString &requestToken = QString());
    void projectSnapshot(const QJsonArray &items);
    void clearProjection();
    void drainOriginals();
    void finishOriginal(const QString &id, bool success);
    bool materialize(Entry &entry, const QByteArray &bytes);
    bool referenceKey(bool create);
    bool encodeReference(const Entry &entry, QByteArray &bytes);
    bool decodeReference(Entry &entry, const QByteArray &bytes);
    bool requirePortal();
    static QVariantList factoryActions(const Entry &entry, bool exists);
    bool chooseSaveAs(const Entry &entry, QWindow *window);
    bool downloadLink(const QUrl &url, bool chooseTarget, QWindow *window);
    QMimeData *makeMimeData(const Entry &entry);
    QUrl entryUrl(const Entry &entry) const;
    QString availabilityError(const Entry &entry, bool verify = false) const;
    bool available(const Entry &entry) const;
    QVariantMap entryMap(const Entry &entry) const;
    int itemIndex(const QString &id) const;
    bool originalAttachment(const Entry &entry, QVariantMap &attachment);
    bool readText(const Entry &entry, QString &text, bool preserveBom = false);
    bool prepareSpeech(const QString &id);
    void openSpeechPreview(const QString &id, QString text);
    QString modelPrompt(const QString &action) const;

    QString m_directory;
    QPointer<PortalStagingClient> m_portal;
    std::unique_ptr<QTemporaryDir> m_views; // Verified delivery views, not a staging database.
    QByteArray m_referenceKey;
    QStringList m_originalQueue;
    QHash<QString, QList<std::function<void(bool)>>> m_originalWaiters;
    QString m_loadingOriginal;
    quint64 m_projectionEpoch = 0;
    quint64 m_speechSerial = 0;
    bool m_readingAudio = false;
    bool m_choosingFiles = false;
    bool m_staging = false;
    bool m_stagingSubmitted = false;
    quint64 m_stagingSerial = 0;
    QString m_stagingToken;
    bool m_refreshRequested = false;
    LinkDownload *m_linkDownload = nullptr;
    PortalMedia *m_media = nullptr;
    struct ActiveDrag {
        QString token, itemId;
        bool protectedItem = false;
        bool reordered = false;
        qint64 revision = -1;
    } m_drag;
    QByteArray m_stateDigest; // SHA-256 of the last loaded/committed manifest; absent until first save.
    QList<Entry> m_entries;
    QString m_error;
    bool m_unreadableState = false;
    bool m_todoOnTop = true;
    QVariantMap m_todoGeometry;
    mutable QHash<QString, OriginalCheck> m_originalChecks;
};
