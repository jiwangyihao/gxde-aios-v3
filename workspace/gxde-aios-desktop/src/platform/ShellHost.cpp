#include "ShellHost.h"
#include "DesktopDataPaths.h"
#include <QApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QLocalServer>
#include <QLocalSocket>
#include <QLockFile>
#include <QMenu>
#include <QProcess>
#include <QSystemTrayIcon>
#include <QThread>
#include <QTimer>
#ifdef Q_OS_UNIX
#include <sys/un.h>
#include <unistd.h>
#endif

QString ShellHost::openLocalSafetyCenter() const {
#ifdef Q_OS_LINUX
    const QFileInfo helper(QDir(QCoreApplication::applicationDirPath()).filePath(QStringLiteral("gxde-computer-use")));
    if (!helper.exists())
        return tr("未安装本机安全中心（gxde-computer-use）。请安装桌面控制组件。");
    // Use the same installed binary as the desktop entry, never PATH, DSH, or a supplied command.
    if (!helper.isFile() || helper.isSymLink() || !helper.isExecutable()
        || !QProcess::startDetached(helper.absoluteFilePath(), {QStringLiteral("--safety")}))
        return tr("无法启动本机安全中心。请检查桌面控制组件的安装。");
    return {};
#else
    return tr("此平台不提供本机安全中心。");
#endif
}

namespace {
QString shellSocketEndpoint(const QString &dir) {
    const QByteArray digest = QCryptographicHash::hash(dir.toUtf8(), QCryptographicHash::Sha256).toHex();
#ifdef Q_OS_UNIX
    const QString shortName = QStringLiteral("gx-%1-%2")
        .arg(static_cast<qulonglong>(::geteuid()))
        .arg(QString::fromLatin1(digest.left(12)));
    const QByteArray tempPath = QFile::encodeName(QDir(QDir::tempPath()).filePath(shortName));
    // macOS sockaddr_un::sun_path is 104 bytes (103 + NUL); stay well below the limit.
    constexpr qsizetype kSunPathMax = static_cast<qsizetype>(sizeof(sockaddr_un::sun_path)) - 8;
    constexpr qsizetype kSafeLimit = kSunPathMax < 96 ? kSunPathMax : 96;
    if (tempPath.size() > kSafeLimit)
        return QStringLiteral("/tmp/") + shortName;
    return shortName;
#else
    return QStringLiteral("gxde-aios-") + QString::fromLatin1(digest.left(24));
#endif
}

// Keep the native action tree for platform tray services (including DBusMenu).
// Only redirect popups that Qt would otherwise paint as a local QWidget.
class TrayMenu final : public QMenu {
public:
    explicit TrayMenu(ShellHost &host) : host(host) {}

    void setVisible(bool visible) override {
        if (!visible) {
            QMenu::setVisible(false);
            return;
        }
        QVariantList entries;
        for (auto *action : actions())
            entries.append(action->isSeparator() ? QVariant() : QVariant::fromValue(action));
        emit host.trayMenuRequested(QCursor::pos(), entries);
    }

private:
    ShellHost &host;
};

class QtShellHost final : public ShellHost {
public:
    Start start(const QString &intent, QString &error) override {
        const auto dir = DesktopDataPaths::location(QStandardPaths::AppLocalDataLocation);
        if (!QDir().mkpath(dir)) { error = tr("无法建立应用数据目录"); return Start::Failure; }
        const auto name = shellSocketEndpoint(dir);
        lock = std::make_unique<QLockFile>(dir + QStringLiteral("/desktop.lock"));
        lock->setStaleLockTime(0);
        bool locked = lock->tryLock();
#ifdef Q_OS_WIN
        // After a crash Windows can assign this executable its previous PID.
        // Qt then sees us as the owner. Its Windows stale removal requires an
        // exclusive handle, so a live owner still prevents reclamation.
        if (!locked && lock->error() == QLockFile::LockFailedError) {
            qint64 pid;
            QString machine, image;
            if (lock->getLockInfo(&pid, &machine, &image) && pid == QCoreApplication::applicationPid()
                && !machine.isEmpty() && machine == qEnvironmentVariable("COMPUTERNAME")
                && image == QFileInfo(QCoreApplication::applicationFilePath()).completeBaseName()
                && lock->removeStaleLockFile()) {
                locked = lock->tryLock();
            }
        }
#endif
        if (!locked) {
            if (lock->error() == QLockFile::LockFailedError) {
                QElapsedTimer startup;
                startup.start();
                while (startup.elapsed() < 1200) {
                    QLocalSocket socket;
                    socket.connectToServer(name);
                    if (socket.waitForConnected(150)) {
                        socket.write(intent.toUtf8() + '\n');
                        if ((socket.bytesToWrite() == 0 || socket.waitForBytesWritten(500)) &&
                            (socket.canReadLine() || socket.waitForReadyRead(1200)) && socket.readLine() == "ok\n") return Start::Forwarded;
                        break;
                    }
                    // The primary may have acquired the lock but not called listen yet.
                    QThread::msleep(25);
                }
            }
            error = tr("无法唤醒现有实例或锁定应用目录 %1。请确认目录可写，或正常退出该目录的现有实例后重试。").arg(dir);
            return Start::Failure;
        }
        QLocalServer::removeServer(name); // Only the exclusive lock owner can reclaim a stale endpoint.
        server.setSocketOptions(QLocalServer::UserAccessOption);
        if (!server.listen(name)) { error = server.errorString(); return Start::Failure; }
        connect(&server, &QLocalServer::newConnection, this, [this] {
            while (auto *socket = server.nextPendingConnection()) {
                socket->setReadBufferSize(32);
                auto readIntent = [this, socket] {
                    if (!socket->canReadLine()) { if (socket->bytesAvailable() >= 32) socket->abort(); return; }
                    const QByteArray verb = socket->readLine().trimmed();
                    if (verb == "chat" || verb == "portal" || verb == "todo" || verb == "todo-add" || verb == "daemon") {
                        emit activated(QString::fromLatin1(verb));
                        socket->write("ok\n");
                    }
                    socket->disconnectFromServer();
                };
                connect(socket, &QLocalSocket::readyRead, socket, readIntent);
                connect(socket, &QLocalSocket::disconnected, socket, &QObject::deleteLater);
                QTimer::singleShot(2000, socket, &QLocalSocket::abort);
                if (socket->bytesAvailable()) readIntent();
            }
        });
        return Start::Primary;
    }
    bool trayAvailable() const override { return QSystemTrayIcon::isSystemTrayAvailable(); }
    void installTray() override {
        // Qt docks a visible icon when a tray manager becomes available, including after restart.
        menu = std::make_unique<TrayMenu>(*this);
        auto action = [this](const QString &label, const QString &intent) {
            menu->addAction(label, this, [this, intent] { emit activated(intent); });
        };
        action(tr("打开工作区"), "chat"); action(tr("传送门"), "portal"); action(tr("待办"), "todo");
        menu->addSeparator();
        menu->addAction(tr("退出 GXDE AIOS"), this, &ShellHost::quitRequested);
        tray = std::make_unique<QSystemTrayIcon>(QApplication::windowIcon());
        tray->setToolTip(tr("GXDE AIOS 桌面工作台")); tray->setContextMenu(menu.get());
        connect(tray.get(), &QSystemTrayIcon::activated, this, [this](auto reason) {
            if (reason == QSystemTrayIcon::Trigger || reason == QSystemTrayIcon::DoubleClick) emit activated("chat");
        });
        tray->show();
    }
    void setTodoTrayEnabled(bool enabled) override {
        if (!enabled) {
            if (todoTray) {
                todoTray->hide();
                todoTray->setContextMenu(nullptr);
                // A native menu callback may still be on the stack.
                todoTray.release()->deleteLater();
                todoMenu.release()->deleteLater();
            }
            return;
        }
        if (todoTray) return;
        todoMenu = std::make_unique<TrayMenu>(*this);
        const auto action = [this](const QString &label, const QString &intent) {
            todoMenu->addAction(label, this, [this, intent] { emit activated(intent); });
        };
        action(tr("显示待办"), QStringLiteral("todo"));
        action(tr("新建待办…"), QStringLiteral("todo-add"));
        action(tr("隐藏待办"), QStringLiteral("todo-hide"));
        todoMenu->addSeparator();
        action(tr("退出待办"), QStringLiteral("todo-exit"));
        todoTray = std::make_unique<QSystemTrayIcon>(QIcon(QStringLiteral(":/app/gxde-aios-todo.svg")), this);
        todoTray->setToolTip(tr("GXDE AIOS 待办"));
        todoTray->setContextMenu(todoMenu.get());
        connect(todoTray.get(), &QSystemTrayIcon::activated, this, [this](auto reason) {
            if (reason == QSystemTrayIcon::Trigger) emit activated(QStringLiteral("todo-toggle"));
        });
        todoTray->show();
    }
private:
    std::unique_ptr<QLockFile> lock;
    QLocalServer server;
    std::unique_ptr<QMenu> menu;
    std::unique_ptr<QSystemTrayIcon> tray;
    std::unique_ptr<QMenu> todoMenu;
    std::unique_ptr<QSystemTrayIcon> todoTray;
};
}
std::unique_ptr<ShellHost> createShellHost() { return std::make_unique<QtShellHost>(); }
