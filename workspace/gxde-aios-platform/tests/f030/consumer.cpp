// An owned consumer of the unchanged platform v1 interface, not a Portal service.
#include <gxde_platform/portal.h>

#include <QBackingStore>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QGuiApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainter>
#include <QSocketNotifier>
#include <cerrno>
#include <cstdio>
#include <sys/stat.h>
#include <unistd.h>

using namespace gxde::platform;

namespace {
bool privateNamespace(const char *file, const char *key)
{
    char name[128];
    const auto n = ::readlink(file, name, sizeof name);
    const auto outer = qgetenv(key);
    return n > 0 && n < ssize_t(sizeof name) && !outer.isEmpty() && outer != QByteArrayView(name, n);
}

bool isolated()
{
    const auto bus = qgetenv("DBUS_SESSION_BUS_ADDRESS");
    struct stat runtime{}, socket{};
    return qgetenv("HOME") == "/tmp/f030-home" && qgetenv("XDG_RUNTIME_DIR") == "/run/f030"
        && qgetenv("XDG_CURRENT_DESKTOP") == "W5-F030" && qgetenv("QT_QPA_PLATFORM") == "wayland"
        && qgetenv("WAYLAND_DISPLAY") == "wayland-0" && qEnvironmentVariableIsEmpty("WAYLAND_SOCKET")
        && qEnvironmentVariableIsEmpty("DISPLAY") && bus.startsWith("unix:") && !bus.contains(';')
        && privateNamespace("/proc/self/ns/pid", "F030_OUTER_PID") && privateNamespace("/proc/self/ns/net", "F030_OUTER_NET")
        && ::lstat("/run/f030", &runtime) == 0 && S_ISDIR(runtime.st_mode) && !(runtime.st_mode & 0077)
        && runtime.st_uid == ::getuid() && ::lstat("/run/f030/wayland-0", &socket) == 0
        && S_ISSOCK(socket.st_mode) && socket.st_uid == ::getuid();
}

const char *name(Code code)
{
    switch (code) {
    case Code::Ok: return "Ok";
    case Code::Unsupported: return "Unsupported";
    case Code::Denied: return "Denied";
    case Code::Cancelled: return "Cancelled";
    case Code::NotFound: return "NotFound";
    case Code::Invalid: return "Invalid";
    case Code::Busy: return "Busy";
    case Code::Stopped: return "Stopped";
    case Code::Failed: return "Failed";
    }
    return "Unknown";
}

class Panel final : public QWindow {
    QBackingStore backing{this};
    void exposeEvent(QExposeEvent *) override
    {
        if (!isExposed() || size().isEmpty()) return;
        const QRegion region(QRect(QPoint(), size()));
        backing.resize(size());
        backing.beginPaint(region);
        { QPainter painter(backing.paintDevice()); painter.fillRect(region.boundingRect(), QColor(40, 68, 94)); }
        backing.endPaint();
        backing.flush(region);
    }
};
}

int main(int argc, char **argv)
{
    if (argc != 1 || !isolated()) return 64;
    QGuiApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    const auto bus = QDBusConnection::sessionBus();
    if (!bus.isConnected() || !bus.interface() || app.platformName() != QLatin1String("wayland")) return 65;
    const auto owner = bus.interface()->serviceOwner(QStringLiteral("org.gxde.Portal"));
    if (!owner.isValid() || owner.value().isEmpty()) return 65;
    const auto pid = bus.interface()->servicePid(owner.value());
    struct stat actual{}, expected{};
    const auto exe = QByteArray("/proc/") + QByteArray::number(pid.value()) + "/exe";
    if (!pid.isValid() || ::stat(exe.constData(), &actual) || ::stat("/gx/usr/bin/gxde-wlcom", &expected)
            || actual.st_ino != expected.st_ino || actual.st_dev != expected.st_dev) return 65;

    Panel panel;
    panel.setTitle(QStringLiteral("F030 owned platform overlay"));
    int shows=0, hides=0, starts=0, ends=0, drops=0, closed=0;
    QObject::connect(&panel, &QWindow::visibleChanged, &app, [&](bool v){ if (v) ++shows; else ++hides; });
    auto watcher = createDragWatcher();
    QObject::connect(watcher.get(), &IDragWatcher::dragStarted, &app, [&]{ ++starts; });
    QObject::connect(watcher.get(), &IDragWatcher::dragEnded, &app, [&]{ ++ends; });
    QObject::connect(watcher.get(), &IDragWatcher::dropped, &app, [&]{ ++drops; });
    QObject::connect(watcher.get(), &IDragWatcher::portalClosed, &app, [&]{ ++closed; });
    if (!watcher->start()) return 65;
    auto overlay = createOverlayWindow(panel);
    Status last;
    bool called = false;
    const auto report = [&](const char *op) {
        const QJsonObject obj{{"e","state"},{"op",op},{"pid",qint64(::getpid())},{"busName",bus.baseService()},
            {"visible",panel.isVisible()},{"exposed",panel.isExposed()},{"shows",shows},{"hides",hides},
            {"starts",starts},{"ends",ends},{"drops",drops},{"closed",closed},
            {"lastCode",called ? QJsonValue(QLatin1String(name(last.code))) : QJsonValue(QJsonValue::Null)},
            {"lastReason",last.message}};
        const QByteArray data = QJsonDocument(obj).toJson(QJsonDocument::Compact) + '\n';
        if (std::fwrite(data.constData(),1,size_t(data.size()),stdout) != size_t(data.size()) || std::fflush(stdout)) app.exit(1);
    };
    QSocketNotifier input(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&input, &QSocketNotifier::activated, &app, [&] {
        char op; ssize_t size;
        do { size = ::read(STDIN_FILENO,&op,1); } while (size < 0 && errno == EINTR);
        if (size <= 0 || op == 'q') { input.setEnabled(false); app.exit(size < 0 ? 1 : 0); return; }
        switch (op) {
        case 's': report("state"); break;
        case 'b': last=overlay->show(QRect(10,10,180,90)); called=true; report("show"); break;
        case 'h': overlay->hide(); report("hide"); break; // local state only; no fabricated cancel status
        case 'r':
            if (panel.isVisible()) { app.exit(64); break; }
            overlay.reset(); overlay=createOverlayWindow(panel); report("replace"); break;
        case '\n': case '\r': break;
        default: app.exit(64); break;
        }
    });
    report("ready");
    return app.exec();
}
