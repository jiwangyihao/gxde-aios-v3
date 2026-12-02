#pragma once

#include <QJsonArray>
#include <QJsonDocument>
#include <QObject>
#include <QStringList>
#include <QVariantList>
#include <QWindow>
#include <functional>

// A consumer of W3's local host-scoped archive. No transport, live session, or tool interface.
class LegacyHistory final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool busy READ busy NOTIFY busyChanged)
    Q_PROPERTY(bool failed READ failed NOTIFY statusChanged)
    Q_PROPERTY(QString status READ status NOTIFY statusChanged)
    Q_PROPERTY(QStringList archives READ archives NOTIFY archivesChanged)
    Q_PROPERTY(QString archiveId READ archiveId NOTIFY viewChanged)
    Q_PROPERTY(QVariantList conversations READ conversations NOTIFY viewChanged)
    Q_PROPERTY(int currentConversation READ currentConversation NOTIFY selectionChanged)
    Q_PROPERTY(QVariantList messages READ messages NOTIFY selectionChanged)
public:
    explicit LegacyHistory(QObject *parent = nullptr) : QObject(parent) {}
    bool busy() const { return m_busy; }
    bool failed() const { return m_failed; }
    QString status() const { return m_status; }
    const QStringList &archives() const { return m_archives; }
    QString archiveId() const { return m_id; }
    const QVariantList &conversations() const { return m_conversations; }
    int currentConversation() const { return m_current; }
    const QVariantList &messages() const { return m_messages; }

    Q_INVOKABLE void refresh();
    Q_INVOKABLE void openArchive(const QString &id);
    Q_INVOKABLE void selectConversation(int index);
    Q_INVOKABLE void chooseImport(QWindow *window);
    Q_INVOKABLE void chooseRestore(QWindow *window);

signals:
    void busyChanged();
    void statusChanged();
    void archivesChanged();
    void viewChanged();
    void selectionChanged();
private:
    using Done = std::function<void(const QJsonDocument &)>;
    void run(QStringList args, Done done);
    void setBusy(bool busy);
    void setStatus(const QString &message, bool failed = false);
    void finish(const QString &message, bool failed = false);
    void invalidReply();
    void clearView();
    void showSnapshot(const QString &id, const QString &message);
    void chooseFile(QWindow *window, bool restore);

    bool m_busy = false;
    bool m_failed = false;
    QString m_status;
    QStringList m_archives;
    QString m_id;
    QVariantList m_conversations;
    QList<QJsonArray> m_transcripts;
    int m_current = -1;
    QVariantList m_messages;
};
