#pragma once

#include <QCache>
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
    void activate(const QString &key);
    void setStatus(const QString &text);
    QString m_status;
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    std::unique_ptr<gxde::platform::INotifications> m_service;
#endif
    struct Target { QPointer<ChatSession> session; QString eventId; quint64 epoch; };
    ChatEngine &m_chat;
    // Bound retained system history. An evicted notification can never select a newer request.
    QCache<QString, Target> m_targets{256};
};
