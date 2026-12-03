#include "../gxde/native_private.h"
#include <gxde_platform/portal.h>
#include <gxde_portal/window_grid_session.h>

#include <QApplication>
#include <QCryptographicHash>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QMimeData>
#include <QPainter>
#include <QScreen>
#include <QSocketNotifier>
#include <QTimer>
#include <QWidget>
#include <QWindow>
#include <QtGui/qguiapplication_platform.h>
#include <QtGui/qscreen_platform.h>
#include <wayland-client.h>
#include <algorithm>
#include <stdexcept>

using namespace gxde::platform;
namespace {
void need(bool ok, const char *message)
{
    if (!ok) throw std::runtime_error(message);
}

QJsonObject status(const Status &s)
{
    return {{"code", int(s.code)}, {"message", s.message}};
}

QJsonArray rectangle(const QRect &r)
{
    return {r.x(), r.y(), r.width(), r.height()};
}

QJsonArray rows(const QList<TaskWindow> &windows)
{
    QJsonArray out;
    for (const auto &w : windows)
        out.append(QJsonObject{{"id", w.id}, {"title", w.title}, {"appId", w.appId},
                               {"active", w.active}, {"minimized", w.minimized}});
    return out;
}

QJsonObject absent()
{
    const auto bus = QDBusConnection::sessionBus();
    need(bus.isConnected() && bus.interface(), "Private bus disconnected");
    auto *interface = bus.interface();
    const QString service = QStringLiteral("org.gxde.Portal");
    const auto registered = interface->isServiceRegistered(service);
    const auto owner = interface->serviceOwner(service);
    const QDBusReply<QStringList> activatable = interface->call(QStringLiteral("ListActivatableNames"));
    const QDBusReply<QString> id = interface->call(QStringLiteral("GetId"));
    const auto daemonPid = interface->servicePid(QStringLiteral("org.freedesktop.DBus"));
    need(registered.isValid() && !registered.value() && !owner.isValid()
         && owner.error().name() == QLatin1String("org.freedesktop.DBus.Error.NameHasNoOwner"),
         "The real bus does not establish org.gxde.Portal absence");
    need(activatable.isValid() && !activatable.value().contains(service), "Portal activation is possible or unknown");
    need(id.isValid() && !id.value().isEmpty() && !bus.baseService().isEmpty()
         && daemonPid.isValid() && f132::sameExecutable(pid_t(daemonPid.value()), "/usr/bin/dbus-daemon")
         && f132::sameNamespace(pid_t(daemonPid.value()), "pid"), "Private bus identity unavailable");
    return {{"busId", id.value()}, {"uniqueName", bus.baseService()}, {"daemonPid", qint64(daemonPid.value())},
            {"hasOwner", registered.value()}, {"owner", owner.value()}, {"ownerError", owner.error().name()},
            {"ownerDiagnostic", owner.error().message()},
            {"activatableNames", QJsonArray::fromStringList(activatable.value())}};
}

class InputAudit final : public QObject {
public:
    QJsonObject counts{{"key", 0}, {"mouseButton", 0}, {"mouseMove", 0}, {"wheel", 0},
                       {"touch", 0}, {"tablet", 0}, {"inputMethod", 0}, {"dragEnter", 0},
                       {"dragMove", 0}, {"dragLeave", 0}, {"drop", 0},
                       {"activationChange", 0}, {"windowStateChange", 0}};
protected:
    bool eventFilter(QObject *, QEvent *event) override
    {
        const char *key = nullptr;
        switch (event->type()) {
        case QEvent::KeyPress: case QEvent::KeyRelease: key = "key"; break;
        case QEvent::MouseButtonPress: case QEvent::MouseButtonRelease:
        case QEvent::MouseButtonDblClick: key = "mouseButton"; break;
        case QEvent::MouseMove: key = "mouseMove"; break;
        case QEvent::Wheel: key = "wheel"; break;
        case QEvent::TouchBegin: case QEvent::TouchUpdate: case QEvent::TouchEnd:
        case QEvent::TouchCancel: key = "touch"; break;
        case QEvent::TabletPress: case QEvent::TabletMove: case QEvent::TabletRelease: key = "tablet"; break;
        case QEvent::InputMethod: key = "inputMethod"; break;
        case QEvent::DragEnter: key = "dragEnter"; break;
        case QEvent::DragMove: key = "dragMove"; break;
        case QEvent::DragLeave: key = "dragLeave"; break;
        case QEvent::Drop: key = "drop"; break;
        case QEvent::WindowActivate: case QEvent::WindowDeactivate: key = "activationChange"; break;
        case QEvent::WindowStateChange: key = "windowStateChange"; break;
        default: break;
        }
        if (key) counts[key] = counts.value(key).toInt() + 1;
        return false;
    }
};

class Peer final : public QWidget {
    const QString role, requestedOutput, appId;
    const pid_t compositorPid;
    InputAudit audit;
    std::unique_ptr<ITaskWindows> tasks;
    std::unique_ptr<WindowGridSession> grid;
    std::unique_ptr<IDragWatcher> watcher;
    QSocketNotifier commands{STDIN_FILENO, QSocketNotifier::Read};
    QTimer readyTimer;
    QElapsedTimer startup;
    QJsonObject lastOperation;
    QJsonArray received;
    QStringList offered;
    QString selectedId;
    int paints = 0, enters = 0, moves = 0, leaves = 0, drops = 0;
    int startedSignals = 0, endedSignals = 0, droppedSignals = 0;
    bool observing = false;

    QList<TaskWindow> live()
    {
        QList<TaskWindow> windows;
        if (tasks) need(bool(tasks->list(windows)), "Native task listing failed");
        return windows;
    }

    QJsonObject snapshot(const char *event)
    {
        auto *window = windowHandle();
        auto *screen = window && window->isExposed() ? window->screen() : nullptr;
        auto *native = screen ? screen->nativeInterface<QNativeInterface::QWaylandScreen>() : nullptr;
        const auto *output = native ? native->output() : nullptr;
        QJsonArray screens;
        for (auto *s : QGuiApplication::screens())
            screens.append(QJsonObject{{"name", s->name()}, {"geometry", rectangle(s->geometry())},
                                       {"dpr", s->devicePixelRatio()}});
        return {{"e", event}, {"pid", qint64(getpid())}, {"role", role}, {"appId", appId},
                {"title", windowTitle()}, {"qpa", QGuiApplication::platformName()}, {"bus", absent()},
                {"compositorPid", qint64(compositorPid)}, {"screens", screens},
                {"requestedOutput", requestedOutput}, {"output", screen ? QJsonValue(screen->name()) : QJsonValue()},
                {"outputId", output ? qint64(wl_proxy_get_id(reinterpret_cast<wl_proxy *>(const_cast<wl_output *>(output)))) : 0},
                {"outputScale", screen ? screen->devicePixelRatio() : 0},
                {"screenGeometry", screen ? rectangle(screen->geometry()) : QJsonArray{}},
                {"visible", isVisible()}, {"exposed", window && window->isExposed()},
                {"active", window && window->isActive()}, {"windowState", window ? int(window->windowState()) : -1},
                {"size", QJsonArray{width(), height()}}, {"paints", paints},
                {"eventDispatchCounts", audit.counts},
                {"receiver", QJsonObject{{"instrumented", true}, {"acceptDrops", acceptDrops()},
                     {"enters", enters}, {"moves", moves}, {"leaves", leaves}, {"drops", drops},
                     {"offeredFormats", QJsonArray::fromStringList(offered)}, {"received", received}}},
                {"rows", rows(live())}, {"gridRows", grid ? rows(grid->rows()) : QJsonArray{}},
                {"gridActive", grid && grid->active()}, {"operation", lastOperation},
                {"dragSignals", QJsonObject{{"started", startedSignals}, {"ended", endedSignals}, {"dropped", droppedSignals}}},
                {"dragExercised", false}};
    }

    void reply(const char *event)
    {
        need(f132::writeState(snapshot(event)), "Cannot write observation");
    }

    void operation(const char *name, const Status &value, Code expected, const QString &argument = {})
    {
        lastOperation = status(value);
        lastOperation["name"] = name;
        lastOperation["argument"] = argument;
        lastOperation["expectedCode"] = int(expected);
        // Emit the observed result even on failure; the driver also checks it.
        reply(name);
        need(value.code == expected, "Unexpected production operation status");
    }

    void command()
    {
        char c = 0;
        need(f132::command(c) == 1, "Private command pipe closed unexpectedly");
        if (c == '\n') return;
        if (c == 's') { reply("state"); return; }
        if (c == 'a') {
            need(!observing, "Duplicate passive observation boundary");
            std::fputs("F132 ABSENT PASSIVE BEGIN\n", stderr); std::fflush(stderr);
            observing = true;
            if (watcher) {
                const auto value = watcher->start();
                lastOperation = status(value);
                lastOperation["name"] = "dragMonitorStart";
                need(value.code == Code::Unsupported && value.message.contains(QLatin1String("Treeland")),
                     "Unexpected labwc drag-monitor capability");
            }
            reply("armed");
            return;
        }
        if (c == 'z') {
            need(observing && (!grid || !grid->active()), "Unfinished passive lifecycle");
            if (watcher) watcher->stop();
            reply("after");
            std::fputs("F132 ABSENT PASSIVE END\n", stderr); std::fflush(stderr);
            observing = false;
            return;
        }
        if (c == 'q') {
            need(!observing && (!grid || !grid->active()), "Cannot quit during observation");
            reply("quit"); commands.setEnabled(false); QCoreApplication::exit(0); return;
        }
        need(observing && bool(grid), "Grid command outside a chooser observation");
        if (c == 'b') {
            need(live().size() == 4, "Both heads must have independently mapped chooser and target rows");
            operation("beginHost", grid->begin(*windowHandle()), Code::Ok);
            need(grid->active() && grid->rows().size() == 4, "Passive snapshot lost an owned native row");
        } else if (c == 'i') {
            need(grid->active(), "Invalid choice requires an active snapshot");
            const auto target = QStringLiteral("org.gxde.F132.Absent.target")
                              + (requestedOutput.endsWith('1') ? QLatin1String("2") : QLatin1String("1"));
            const auto &members = grid->rows();
            const auto it = std::find_if(members.cbegin(), members.cend(), [&](const auto &w) { return w.appId == target; });
            need(it != members.cend(), "Other-head target absent from native snapshot");
            selectedId = it->id;
            const QString invalid = it->title; // A real title is not an authorized snapshot ID.
            need(std::none_of(members.cbegin(), members.cend(), [&](const auto &w) { return w.id == invalid; }),
                 "Invalid selection unexpectedly names a snapshot member");
            operation("invalidTitleSelection", grid->select(invalid), Code::NotFound, invalid);
            need(grid->active(), "Invalid choice must leave the snapshot open for cancel");
        } else if (c == 'c') {
            need(grid->active(), "Cancel must exercise an active grid");
            operation("cancel", grid->cancel(), Code::Ok);
            need(!grid->active(), "Cancel left the grid active");
        } else if (c == 'x') {
            const auto windows = live();
            need(!grid->active() && !selectedId.isEmpty()
                 && std::any_of(windows.cbegin(), windows.cend(), [&](const auto &w) { return w.id == selectedId; }),
                 "Post-cancel choice must use a still-live exact ID, not a stale compositor handle");
            operation("cancelledLiveSelection", grid->select(selectedId), Code::NotFound, selectedId);
        } else {
            throw std::runtime_error("Unknown private command");
        }
    }

    void fail(const std::exception &error)
    {
        f132::writeState({{"e", "error"}, {"error", QString::fromUtf8(error.what())}, {"operation", lastOperation}});
        std::fprintf(stderr, "F132 absent: %s\n", error.what());
        commands.setEnabled(false); readyTimer.stop(); QCoreApplication::exit(1);
    }

    void paintEvent(QPaintEvent *) override
    {
        ++paints;
        QPainter painter(this);
        painter.fillRect(rect(), role == QLatin1String("chooser") ? QColor(36, 72, 104) : QColor(76, 96, 44));
        painter.setPen(Qt::white);
        painter.drawText(rect().adjusted(12, 12, -12, -12), Qt::AlignCenter | Qt::TextWordWrap,
                         windowTitle() + QStringLiteral("\nPassive native receiver: no drag initiated"));
    }
    void dragEnterEvent(QDragEnterEvent *event) override
    {
        ++enters; offered = event->mimeData()->formats();
        if (event->mimeData()->hasFormat(QStringLiteral("text/plain"))) event->acceptProposedAction();
    }
    void dragMoveEvent(QDragMoveEvent *event) override { ++moves; event->acceptProposedAction(); }
    void dragLeaveEvent(QDragLeaveEvent *event) override { ++leaves; event->accept(); }
    void dropEvent(QDropEvent *event) override
    {
        ++drops;
        for (const auto &mime : event->mimeData()->formats()) {
            const auto bytes = event->mimeData()->data(mime);
            received.append(QJsonObject{{"mime", mime}, {"length", qint64(bytes.size())},
                {"base64", QString::fromLatin1(bytes.toBase64())},
                {"sha256", QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex())}});
        }
        event->acceptProposedAction(); // Normal receiver handling; any receipt fails this passive case.
    }

public:
    Peer(QString kind, QScreen *screen, pid_t peer)
        : role(std::move(kind)), requestedOutput(screen->name()),
          appId(QStringLiteral("org.gxde.F132.Absent.") + role + requestedOutput.right(1)), compositorPid(peer)
    {
        QGuiApplication::setDesktopFileName(appId);
        qApp->installEventFilter(&audit);
        setWindowTitle(QStringLiteral("F132 absent ") + role + ' ' + requestedOutput);
        setWindowFlags(Qt::Window | Qt::FramelessWindowHint);
        setAcceptDrops(true); setMouseTracking(true); setScreen(screen);
        resize(qMin(320, screen->geometry().width() - 48), qMin(160, screen->geometry().height() / 2 - 48));
        if (role == QLatin1String("chooser")) {
            tasks = createTaskWindows(); need(bool(tasks), "No production task backend");
            grid = std::make_unique<WindowGridSession>(*tasks);
            watcher = createDragWatcher(); need(bool(watcher), "No production drag watcher");
            connect(watcher.get(), &IDragWatcher::dragStarted, this, [this] { ++startedSignals; });
            connect(watcher.get(), &IDragWatcher::dragEnded, this, [this] { ++endedSignals; });
            connect(watcher.get(), &IDragWatcher::dropped, this, [this] { ++droppedSignals; });
        }
        connect(&commands, &QSocketNotifier::activated, this, [this] {
            try { command(); } catch (const std::exception &e) { fail(e); }
        });
        connect(&readyTimer, &QTimer::timeout, this, [this] {
            try {
                const auto *window = windowHandle();
                const bool mapped = window && window->isExposed() && paints > 0
                    && window->screen() && window->screen()->name() == requestedOutput;
                if (!mapped && startup.elapsed() < 4000) return;
                need(mapped, "Owned peer did not map on its requested native output");
                readyTimer.stop(); reply("ready");
            } catch (const std::exception &e) { fail(e); }
        });
        startup.start(); show(); readyTimer.start(20);
    }
};
}

int main(int argc, char **argv)
{
    try {
        need(argc == 3 && (std::strcmp(argv[1], "chooser") == 0 || std::strcmp(argv[1], "target") == 0)
             && (std::strcmp(argv[2], "HEADLESS-1") == 0 || std::strcmp(argv[2], "HEADLESS-2") == 0), "Invalid private peer arguments");
        need(std::strcmp(argv[0], "/probe/client") == 0 && f132::sameExecutable(getpid(), "/probe/client")
             && f132::environment("HOME", "/tmp/f132-home") && f132::environment("XDG_RUNTIME_DIR", "/run/f132")
             && f132::environment("XDG_CURRENT_DESKTOP", "W5-F132-ABSENT-DUAL")
             && f132::environment("QT_QPA_PLATFORM", "wayland") && f132::environment("WAYLAND_DISPLAY", "wayland-0")
             && f132::environment("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/f132/bus")
             && !std::getenv("DISPLAY") && !std::getenv("WAYLAND_SOCKET") && f132::noCapabilities(),
             "Refusing a non-private invocation");
        for (const char *kind : {"pid", "net", "mnt", "ipc", "uts", "user"})
            need(f132::privateNamespace((QByteArray("F132_OUTER_") + QByteArray(kind).toUpper()).constData(), kind),
                 "Host namespace inherited");
        const int bus = f132::connectPeer("/run/f132/bus", "/usr/bin/dbus-daemon");
        need(bus >= 0, "Session bus is not the private daemon"); ::close(bus);
        const int display = f132::connectPeer("/run/f132/wayland-0", "/lab/usr/bin/labwc");
        need(display >= 0, "Display is not the private retained labwc"); ::close(display);
        const QString role = QString::fromLatin1(argv[1]), head = QString::fromLatin1(argv[2]);
        QApplication app(argc, argv); app.setQuitOnLastWindowClosed(false);
        need(app.platformName() == QLatin1String("wayland"), "Non-native Qt platform");
        auto *native = app.nativeInterface<QNativeInterface::QWaylandApplication>();
        const pid_t peer = native && native->display()
            ? f132::verifyPeer(wl_display_get_fd(native->display()), "/run/f132/wayland-0", "/lab/usr/bin/labwc") : -1;
        need(peer > 0 && app.screens().size() == 2, "Qt did not connect to both private native outputs");
        QScreen *screen = nullptr;
        for (auto *s : app.screens()) if (s->name() == head) { need(!screen, "Ambiguous head"); screen = s; }
        need(screen && screen->geometry().width() >= 400 && screen->geometry().height() >= 300, "Head geometry is unavailable or too small");
        Peer window(role, screen, peer);
        return app.exec();
    } catch (const std::exception &error) {
        f132::writeState({{"e", "error"}, {"error", QString::fromUtf8(error.what())}});
        std::fprintf(stderr, "F132 absent startup: %s\n", error.what());
        return 1;
    }
}
