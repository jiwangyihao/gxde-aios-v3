#pragma once

#include "ChatSession.h"
#include "net/DshTransport.h"
#include <QPointer>
#include <QTimer>

// The pinned native API exposes a user-invocable catalog, not memory CRUD or an enabled flag.
class DshManagement final : public QObject {
    Q_OBJECT
    Q_PROPERTY(DshTransport *transport READ transport WRITE setTransport NOTIFY changed)
    Q_PROPERTY(ChatSession *session READ session WRITE setSession NOTIFY changed)
    Q_PROPERTY(quint64 scopeRevision READ scopeRevision NOTIFY changed)
    Q_PROPERTY(QString scopeLabel READ scopeLabel NOTIFY changed)
    Q_PROPERTY(QVariantList skills READ skills NOTIFY changed)
    Q_PROPERTY(bool skillsAvailable READ skillsAvailable NOTIFY changed)
    Q_PROPERTY(QString skillsState READ skillsState NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
    Q_PROPERTY(bool memoryAvailable READ memoryAvailable CONSTANT)
    Q_PROPERTY(bool skillsWritable READ skillsWritable CONSTANT)
    Q_PROPERTY(QString capabilityText READ capabilityText CONSTANT)
public:
    explicit DshManagement(QObject *parent = nullptr);
    DshTransport *transport() const { return m_transport; }
    ChatSession *session() const { return m_session; }
    void setTransport(DshTransport *transport);
    void setSession(ChatSession *session);
    quint64 scopeRevision() const { return m_scopeRevision; }
    QString scopeLabel() const;
    QVariantList skills() const { return m_skills; }
    bool skillsAvailable() const { return m_available; }
    QString skillsState() const { return m_skillsState; }
    bool busy() const { return m_busy; }
    QString error() const { return m_error; }
    bool memoryAvailable() const { return false; }
    bool skillsWritable() const { return false; }
    QString capabilityText() const;
    Q_INVOKABLE void open();
    Q_INVOKABLE void close();
    Q_INVOKABLE void refresh();
signals:
    void changed();
private:
    void retire();
    void scopeChanged(bool force);
    void scheduleRead();
    QPointer<DshTransport> m_transport;
    QPointer<ChatSession> m_session;
    QTimer m_refresh;
    quint64 m_scopeRevision = 0;
    QString m_sessionId, m_workspaceId, m_cwd, m_preset, m_error;
    QString m_skillsState = QStringLiteral("unknown");
    QVariantList m_skills;
    bool m_open = false, m_ready = false, m_busy = false, m_available = false;
};
