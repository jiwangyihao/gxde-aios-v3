#pragma once

#include "preferences/PreferenceOutcome.h"

#include <QObject>
#include <QByteArray>
#include <QDateTime>
#include <QHash>
#include <QStringList>
#include <QList>
#include <QMimeData>
#include <QUrl>
#include <QVariantList>
#include <QVariantMap>
#include <QWindow>
#include <memory>

class QJsonObject;
class LinkDownload;

class DeskStore : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QVariantList items READ items NOTIFY itemsChanged)
    Q_PROPERTY(bool hasStagedItems READ hasStagedItems NOTIFY itemsChanged)
    Q_PROPERTY(QVariantList todos READ todos NOTIFY todosChanged)
    Q_PROPERTY(QString error READ error NOTIFY errorChanged)
    Q_PROPERTY(bool todoOnTop READ todoOnTop WRITE setTodoOnTop NOTIFY todoOnTopChanged)
    Q_PROPERTY(QVariantMap todoGeometry READ todoGeometry NOTIFY todoGeometryChanged)
    Q_PROPERTY(int maximumItems READ maximumItems CONSTANT)
    Q_PROPERTY(QString dataDirectory READ dataDirectory NOTIFY dataDirectoryChanged)

public:
    explicit DeskStore(QObject *parent = nullptr);
    explicit DeskStore(const QString &storageDirectory, QObject *parent = nullptr);

    QVariantList items() const;
    bool hasStagedItems() const { return !m_entries.isEmpty(); }
    QVariantList todos() const { return m_todos; }
    QString error() const { return m_error; }
    bool todoOnTop() const { return m_todoOnTop; }
    QVariantMap todoGeometry() const { return m_todoGeometry; }
    int maximumItems() const { return 200; }
    QString dataDirectory() const;
    Q_INVOKABLE void chooseDataDirectory(QWindow *window);
    Q_INVOKABLE bool switchDataDirectory(const QString &path);
    void setTodoOnTop(bool enabled);
    PreferenceOutcome previewTodoOnTop(bool proposed) const;
    PreferenceOutcome importTodoOnTop(bool proposed);

    Q_INVOKABLE QStringList addAttachments(const QVariantList &attachments);
    Q_INVOKABLE bool setPinned(const QString &id, bool pinned);
    Q_INVOKABLE bool moveItem(const QString &id, int index);
    Q_INVOKABLE bool removeItems(const QStringList &ids);
    Q_INVOKABLE bool removeMissing();
    Q_INVOKABLE void refreshAvailability();
    Q_INVOKABLE QVariantMap item(const QString &id) const;
    Q_INVOKABLE QVariantMap previewItem(const QString &id);
    Q_INVOKABLE QVariantList actionsFor(const QString &id) const;
    Q_INVOKABLE bool segmentText(const QString &text);
    Q_INVOKABLE bool runAction(const QString &id, const QString &action, QWindow *window = nullptr);
    Q_INVOKABLE bool openConfirmedLocalItem(const QString &id);
    Q_INVOKABLE bool runActions(const QStringList &ids, const QString &action, QWindow *window = nullptr);
    Q_INVOKABLE bool applyToAttachments(const QString &action, const QVariantList &attachments, QWindow *window = nullptr);
    Q_INVOKABLE bool askItems(const QStringList &ids, const QString &prompt = QString());
    Q_INVOKABLE QString internalItemId(const QString &marker) const;
    Q_INVOKABLE bool reorderDrop(const QString &marker, int index);

    Q_INVOKABLE QString addTodo(const QString &text);
    Q_INVOKABLE bool editTodo(const QString &id, const QString &text);
    Q_INVOKABLE bool setTodoDone(const QString &id, bool done);
    Q_INVOKABLE bool removeTodo(const QString &id);
    Q_INVOKABLE bool moveTodo(const QString &id, int index);
    Q_INVOKABLE bool clearCompletedTodos();
    Q_INVOKABLE bool saveTodoGeometry(const QVariantMap &geometry);

    // A gesture token correlates a result, but is not a delivery acknowledgement.
    enum class DragDelivery { NotDelivered, Internal, Unconfirmed, ConfirmedExternal };
    struct DragOffer { QString token; std::unique_ptr<QMimeData> mime; QString previewText; };
    DragOffer beginDrag(const QString &id);
    bool completeDrag(const QString &token, DragDelivery delivery); // true only if consumed
    QMimeData *createMimeData(const QString &id); // Copying starts no drag attempt.
    static QString dragMimeType();

signals:
    void dataDirectoryChanged();
    void dataDirectoryChosen(const QString &path);
    void itemsChanged();
    void todosChanged();
    void errorChanged();
    void todoOnTopChanged();
    void todoGeometryChanged();
    void operationFailed(const QString &message);
    void notice(const QString &message);
    void askRequested(const QString &text, const QVariantList &attachments);
    void openExternalRequested(const QUrl &url);
    void localOpenRequested(const QString &id, const QString &name, const QString &path);
    void todoRequested();
    void textResult(const QString &title, const QString &text);

private:
    struct Entry {
        QString id;
        QString key;
        QString name;
        QString mime;
        QString kind;
        QString text;
        QString decodedTarget; // Derived from the original spelling, never loaded from a separate persisted field.
        QUrl url;
        QString sourceParentIdentity; // Observed on native admission; absent in legacy rows.
        QString blob;
        QByteArray pendingBytes;
        QString pendingFile;
        bool pendingOriginal = false;
        qint64 size = 0;
        bool pinned = false;
        bool inspectOnly = false; // Derived on admission and reload, never trusted from a manifest.
        void classifyFactory();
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
    bool saveState(const QList<Entry> &entries, const QVariantList &todos,
                   bool onTop, const QVariantMap &geometry);
    // A null replacement checks the loaded revision without rewriting desk.json.
    bool commitCurrentManifest(const QJsonObject *replacement);
    PreferenceOutcome todoOnTopImportStatus(bool proposed, QJsonObject *state = nullptr) const;
    bool replaceItems(QList<Entry> entries);
    bool replaceTodos(QVariantList todos);
    bool normalize(const QVariantMap &attachment, Entry &entry);
    QStringList stageAttachments(const QVariantList &attachments, const QString &requiredAction);
    static QVariantList factoryActions(const Entry &entry, bool exists);
    bool chooseSaveAs(const Entry &entry, QWindow *window);
    bool downloadLink(const QUrl &url, bool chooseTarget, QWindow *window);
    QMimeData *makeMimeData(const Entry &entry);
    bool writeOriginal(Entry &entry);
    QUrl entryUrl(const Entry &entry) const;
    QString availabilityError(const Entry &entry, bool verify = false) const;
    bool available(const Entry &entry) const;
    QVariantMap entryMap(const Entry &entry) const;
    int itemIndex(const QString &id) const;
    int todoIndex(const QString &id) const;
    bool originalAttachment(const Entry &entry, QVariantMap &attachment);
    bool readText(const Entry &entry, QString &text, bool preserveBom = false);
    QString modelPrompt(const QString &action) const;

    QString m_directory;
    LinkDownload *m_linkDownload = nullptr;
    struct ActiveDrag {
        QString token, itemId;
        bool protectedItem = false;
        bool reordered = false;
    } m_drag;
    QByteArray m_stateDigest; // SHA-256 of the last loaded/committed manifest; absent until first save.
    QList<Entry> m_entries;
    QVariantList m_todos;
    QString m_error;
    bool m_unreadableState = false;
    bool m_todoOnTop = true;
    QVariantMap m_todoGeometry;
    mutable QHash<QString, OriginalCheck> m_originalChecks;
};
