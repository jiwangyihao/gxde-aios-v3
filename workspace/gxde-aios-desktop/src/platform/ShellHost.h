#pragma once

#include <QObject>
#include <memory>

// The IPC endpoint accepts only the four launch verbs; Todo tray actions stay local.
class ShellHost : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool trayAvailable READ trayAvailable CONSTANT)
public:
    enum class Start { Primary, Forwarded, Failure };
    virtual Start start(const QString &intent, QString &error) = 0;
    virtual bool trayAvailable() const = 0;
    virtual void installTray() = 0;
    Q_INVOKABLE virtual void setTodoTrayEnabled(bool enabled) = 0;
signals:
    void activated(const QString &intent);
    void quitRequested();
};
std::unique_ptr<ShellHost> createShellHost();
