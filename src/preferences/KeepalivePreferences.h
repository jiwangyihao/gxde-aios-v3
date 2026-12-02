#pragma once

#include <QObject>

// Owns only this user's desktop keepalive preference, never the k9 scheduler.
class KeepalivePreferences final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool enabled READ enabled NOTIFY changed)
    Q_PROPERTY(bool available READ available NOTIFY changed)
    Q_PROPERTY(QString unavailableReason READ unavailableReason NOTIFY changed)
    Q_PROPERTY(QString error READ error NOTIFY changed)
public:
    explicit KeepalivePreferences(QObject *parent = nullptr);
    bool enabled() const { return m_enabled; }
    bool available() const;
    QString unavailableReason() const;
    QString error() const { return m_error; }
    Q_INVOKABLE bool setEnabled(bool enabled);
    Q_INVOKABLE void refresh();
    // Only the --daemon --k9 entry calls this, before ShellHost::start().
    bool schedulerLaunchAllowed() const;

signals:
    void changed();

private:
    bool validateDirectory(const QString &directory, const QString &base, bool create,
                           bool privateAccess, QString &error) const;
    bool fail(const QString &error);
    QString markerPath() const;
    QString m_directory;
    QString m_error;
    bool m_enabled = false;
};
