#pragma once

#include <QObject>
#include <QPoint>
#include <QVariantList>
#include <memory>

// The IPC endpoint accepts only the four launch verbs; Todo tray actions stay local.
class ShellHost : public QObject {
    Q_OBJECT
public:
    enum class Start { Primary, Forwarded, Failure };
    virtual Start start(const QString &intent, QString &error) = 0;
    Q_INVOKABLE virtual bool trayAvailable() const = 0;
    virtual void installTray() = 0;
    Q_INVOKABLE virtual void setTodoTrayEnabled(bool enabled) = 0;
    // Opens only the installed local safety UI; returns an explanation if it cannot start.
    Q_INVOKABLE QString openLocalSafetyCenter() const;
signals:
    void trayMenuRequested(const QPoint &globalPosition, const QVariantList &entries);
    void activated(const QString &intent);
    void quitRequested();
};
std::unique_ptr<ShellHost> createShellHost();
