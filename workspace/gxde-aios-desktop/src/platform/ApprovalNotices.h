#pragma once

#include <QHash>
#include <QObject>
#include <QPointer>
#ifdef GXDE_DESKTOP_NOTIFICATIONS
#include <gxde_platform/notifications.h>
#endif

class ChatEngine;
class ChatSession;

// Correlation lives in the desktop process. The system receives only a random handle.
class ApprovalNotices final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString statusText READ statusText NOTIFY statusChanged)
public:
    explicit ApprovalNotices(ChatEngine &chat);
    QString statusText() const { return m_status; }
    void publish(const QString &sessionId, const QString &eventId, quint64 epoch);

signals:
    void statusChanged();
    void navigationRequested(const QString &sessionId, const QString &eventId, quint64 epoch);

private:
    void setStatus(const QString &text);
    QString m_status;
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    struct Target {
        QPointer<ChatSession> session;
        QString eventId;
        quint64 epoch;
        QMetaObject::Connection watch;
    };
    const Target *pendingTarget(const QString &key);
    void retire(const QString &key);
    void post(const QString &key);
    void activate(const QString &key);
    std::unique_ptr<gxde::platform::INotifications> m_service;
    QHash<QString, Target> m_targets; // Only open notifications for still-pending requests.
#endif
    ChatEngine &m_chat;
};
