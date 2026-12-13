#pragma once

#include <QObject>
#include <QPointer>
#include <functional>
#include <memory>

class DshTransport;
class QQuickItem;

// One live Host's selected web provider. The UI receives neither credential
// values nor the ability to supply a reference name.
class SearchSettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString providerLabel READ providerLabel NOTIFY changed)
    Q_PROPERTY(QString switchLabel READ switchLabel NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(bool dedicated READ dedicated NOTIFY changed)
    Q_PROPERTY(bool configured READ configured NOTIFY changed)
    Q_PROPERTY(bool writable READ writable NOTIFY changed)
public:
    explicit SearchSettings(QObject *parent = nullptr) : QObject(parent) {}
    void setTransport(DshTransport *transport);
    QString providerLabel() const;
    QString switchLabel() const;
    QString statusText() const { return m_status; }
    bool busy() const { return m_busy; }
    bool dedicated() const { return m_state.dedicated; }
    bool configured() const { return m_state.configured; }
    bool writable() const { return !m_busy && m_state.writable; }
    Q_INVOKABLE void open();
    Q_INVOKABLE void close();
    Q_INVOKABLE void switchProvider();
    Q_INVOKABLE void isolate();
    Q_INVOKABLE void save(const QString &key);
    Q_INVOKABLE void remove();
    Q_INVOKABLE void exportConfiguration(QQuickItem *opener);
    Q_INVOKABLE void importConfiguration(QQuickItem *opener);
signals:
    void changed();
    void clearInput();
private:
    struct State {
        QString provider, ns, ref;
        qint64 webRevision = -1, revision = -1;
        bool dedicated = false, configured = false, writable = false;
        bool canSwitch = false;
        bool matches(const State &other) const;
    };
    using Next = std::function<void(State)>;
    void reset();
    void request();
    void read(Next next, const QString &newRef = {});
    void bindReference(const QString &ref);
    QJsonArray portable(const QString &ref) const;
    void confirm(Next next);
    void writeCredential(const QString &key, bool removing);
    void finish(State state, const QString &message = {});
    void uncertain();
    QPointer<DshTransport> m_transport;
    std::unique_ptr<QObject> m_request;
    State m_state;
    QString m_status;
    bool m_open = false, m_busy = false;
};
