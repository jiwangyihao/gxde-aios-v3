#include <QByteArray>
#include <QColor>
#include <QCoreApplication>
#include <QEventLoop>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonParseError>
#include <QList>
#include <QPointer>
#include <QQuickWindow>
#include <QRegularExpression>
#include <QScreen>
#include <QSGRendererInterface>
#include <QSocketNotifier>
#include <QTimer>
#include <QVector>
#include <QtWaylandCompositor/QWaylandBufferRef>
#include <QtWaylandCompositor/QWaylandClient>
#include <QtWaylandCompositor/QWaylandDrag>
#include <QtWaylandCompositor/QWaylandOutputMode>
#include <QtWaylandCompositor/QWaylandPointer>
#include <QtWaylandCompositor/QWaylandQuickCompositor>
#include <QtWaylandCompositor/QWaylandQuickItem>
#include <QtWaylandCompositor/QWaylandQuickOutput>
#include <QtWaylandCompositor/QWaylandSeat>
#include <QtWaylandCompositor/QWaylandSurface>
#include <QtWaylandCompositor/QWaylandView>
#include <QtWaylandCompositor/QWaylandXdgShell>
#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <limits>
#include <signal.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace {

constexpr char SourceExecutable[] = "/mnt/qt/gxde-aios-desktop";
constexpr char TargetExecutable[] = "/mnt/wl-receiver";
constexpr int CommandLimit = 4096;

QByteArray readBytes(const QString &path)
{
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}

QByteArray linkTarget(const QByteArray &path)
{
    char bytes[256];
    const auto count = ::readlink(path.constData(), bytes, sizeof bytes);
    return count > 0 && count < ssize_t(sizeof bytes) ? QByteArray(bytes, count) : QByteArray();
}

bool differentNamespace(const char *variable, const char *path)
{
    const auto current = linkTarget(path);
    const auto outer = qgetenv(variable);
    return !current.isEmpty() && !outer.isEmpty() && current != outer;
}

bool sameNamespace(qint64 pid, const char *name)
{
    const auto current = linkTarget(QByteArray("/proc/self/ns/") + name);
    return !current.isEmpty()
        && current == linkTarget("/proc/" + QByteArray::number(pid) + "/ns/" + name);
}

struct Peer {
    qint64 pid = 0;
    quint64 started = 0;
    dev_t device = 0;
    ino_t inode = 0;

    bool operator==(const Peer &other) const
    {
        return pid == other.pid && started == other.started
            && device == other.device && inode == other.inode;
    }
};

bool inspectPeer(qint64 pid, const char *executable, bool portal, Peer &result)
{
    if (pid <= 1 || pid > std::numeric_limits<pid_t>::max() || pid == ::getpid())
        return false;
    const QByteArray proc = "/proc/" + QByteArray::number(pid);
    struct stat owner{}, actual{}, expected{};
    if (::stat(proc.constData(), &owner) != 0 || owner.st_uid != ::getuid()
        || ::stat((proc + "/exe").constData(), &actual) != 0
        || ::stat(executable, &expected) != 0 || !S_ISREG(expected.st_mode)
        || actual.st_dev != expected.st_dev || actual.st_ino != expected.st_ino
        || QFileInfo(QString::fromLatin1(proc + "/exe")).canonicalFilePath()
               != QFileInfo(QString::fromLatin1(executable)).canonicalFilePath()
        || !sameNamespace(pid, "pid") || !sameNamespace(pid, "net"))
        return false;

    const auto status = readBytes(QString::fromLatin1(proc + "/stat"));
    const auto close = status.lastIndexOf(')');
    if (close < 0)
        return false;
    const auto fields = status.mid(close + 2).split(' ');
    bool ok = false;
    const auto started = fields.size() > 19 ? fields[19].toULongLong(&ok) : 0;
    if (!ok || started == 0 || fields[0] == "Z" || fields[0] == "X")
        return false;
    if (portal && !readBytes(QString::fromLatin1(proc + "/cmdline")).split('\0').contains("--portal"))
        return false;
    result = {pid, started, actual.st_dev, actual.st_ino};
    return true;
}

bool samePeer(const Peer &peer, const char *executable, bool portal)
{
    Peer current;
    return inspectPeer(peer.pid, executable, portal, current) && current == peer;
}

bool privateDisplay()
{
    // All of this precedes QGuiApplication, hence any Qt connection to DISPLAY.
    if (qgetenv("W7_PORTAL_SCENE") != "wayland-drop"
        || qgetenv("HOME") != "/mnt/profile/home" || qgetenv("M9_TEST_HOME") != "/mnt/profile/home"
        || qgetenv("DSH_HOME") != "/mnt/profile/dsh" || qgetenv("XDG_RUNTIME_DIR") != "/mnt/profile/run"
        || qgetenv("QT_QPA_PLATFORM") != "xcb" || ::geteuid() != ::getuid()
        || !differentNamespace("W3_OUTER_NET", "/proc/self/ns/net")
        || !differentNamespace("W3_OUTER_PID", "/proc/self/ns/pid"))
        return false;
    const auto bus = qgetenv("DBUS_SESSION_BUS_ADDRESS");
    if (!bus.startsWith("unix:") || bus.contains("/run/user/"))
        return false;
    struct stat runtime{};
    if (::lstat("/mnt/profile/run", &runtime) != 0 || !S_ISDIR(runtime.st_mode)
        || runtime.st_uid != ::getuid() || (runtime.st_mode & 0077))
        return false;

    const auto display = QRegularExpression(QStringLiteral("^:([0-9]+)(?:\\.0)?$"))
                             .match(qEnvironmentVariable("DISPLAY"));
    bool ok = false;
    const auto pid = qEnvironmentVariable("GXDE_ATTACHMENT_XVFB_PID").toLongLong(&ok);
    Peer server;
    if (!display.hasMatch() || !ok || !inspectPeer(pid, "/usr/bin/Xvfb", false, server))
        return false;
    const auto arguments = readBytes(QStringLiteral("/proc/%1/cmdline").arg(pid)).split('\0');
    const auto authIndex = arguments.indexOf("-auth");
    if (authIndex < 0 || authIndex + 1 >= arguments.size() || arguments.contains("-ac"))
        return false;
    const auto authority = QFileInfo(qEnvironmentVariable("XAUTHORITY")).canonicalFilePath();
    struct stat auth{};
    if (authority.isEmpty()
        || authority != QFileInfo(QFile::decodeName(arguments[authIndex + 1])).canonicalFilePath()
        || ::stat(QFile::encodeName(authority).constData(), &auth) != 0
        || !S_ISREG(auth.st_mode) || auth.st_uid != ::getuid() || (auth.st_mode & 0077) || auth.st_size == 0)
        return false;

    // Abstract Unix sockets are confined to this network namespace. Never probe another display.
    const QByteArray address = "/tmp/.X11-unix/X" + display.captured(1).toLatin1();
    sockaddr_un socketAddress{};
    socketAddress.sun_family = AF_UNIX;
    if (address.size() + 1 > qsizetype(sizeof socketAddress.sun_path))
        return false;
    std::memcpy(socketAddress.sun_path + 1, address.constData(), size_t(address.size()));
    const int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return false;
    ucred credentials{};
    socklen_t length = sizeof credentials;
    const bool attested = ::connect(fd, reinterpret_cast<sockaddr *>(&socketAddress),
        socklen_t(offsetof(sockaddr_un, sun_path) + 1 + address.size())) == 0
        && ::getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &credentials, &length) == 0
        && length == sizeof credentials && credentials.pid == pid && credentials.uid == ::getuid();
    ::close(fd);
    return attested && samePeer(server, "/usr/bin/Xvfb", false);
}

bool publish(const QJsonObject &record)
{
    const auto bytes = QJsonDocument(record).toJson(QJsonDocument::Compact) + '\n';
    return std::fwrite(bytes.constData(), 1, size_t(bytes.size()), stdout) == size_t(bytes.size())
        && std::fflush(stdout) == 0;
}

bool requestPid(const QJsonValue &value, qint64 &pid)
{
    if (!value.isDouble())
        return false;
    const double number = value.toDouble();
    if (!std::isfinite(number) || number <= 1 || number > std::numeric_limits<pid_t>::max()
        || std::floor(number) != number)
        return false;
    pid = qint64(number);
    return true;
}

class OwnedSeat final : public QObject {
public:
    explicit OwnedSeat(int signalFd)
        : control(STDIN_FILENO, QSocketNotifier::Read, this),
          termination(signalFd, QSocketNotifier::Read, this)
    {
        window.setTitle(QStringLiteral("W7 F035 private Wayland seat"));
        window.setFlags(Qt::Window | Qt::FramelessWindowHint);
        window.setColor(QColor(19, 37, 53));
        const auto screen = QGuiApplication::primaryScreen()->availableGeometry();
        window.setPosition(screen.topLeft());
        window.resize(screen.size());
        connect(&window, &QQuickWindow::sceneGraphError, this,
                [this](QQuickWindow::SceneGraphError, const QString &message) { fail(message); });
        connect(&window, &QQuickWindow::closing, this, [this] { stop(0); });
        connect(QCoreApplication::instance(), &QCoreApplication::aboutToQuit, this,
                [this] { releaseGesture(); });
        connect(&control, &QSocketNotifier::activated, this, [this] { readCommands(); });
        connect(&termination, &QSocketNotifier::activated, this, [this, signalFd] {
            signalfd_siginfo info{};
            if (::read(signalFd, &info, sizeof info) == sizeof info)
                stop(128 + int(info.ssi_signo));
        });

        compositor.setSocketName("f135-w7-" + QByteArray::number(::getpid()));
        compositor.setRetainedSelectionEnabled(false);
        compositor.setUseHardwareIntegrationExtension(false);
        auto *shell = new QWaylandXdgShell(&compositor);
        shell->setParent(&compositor);
        connect(shell, &QWaylandXdgShell::toplevelCreated, this,
                [this](QWaylandXdgToplevel *top, QWaylandXdgSurface *xdg) { track(top, xdg); });
        auto *output = new QWaylandQuickOutput(&compositor, &window);
        output->setParent(&compositor);
        output->setSizeFollowsWindow(true);
        output->setScaleFactor(1);
        output->addMode(QWaylandOutputMode(window.size(), 60000), true);
        output->setCurrentMode(output->modes().first());
        compositor.setDefaultOutput(output);
        sourceItem = new QWaylandQuickItem(window.contentItem());
        targetItem = new QWaylandQuickItem(window.contentItem());
        for (auto *item : {sourceItem, targetItem}) {
            item->setOutput(output);
            item->setInputEventsEnabled(false);
            item->setTouchEventsEnabled(false);
            item->setFocusOnClick(false);
        }
        sourceItem->setPosition(QPointF(24, 24));
        window.show();
        compositor.create();
        seat = compositor.defaultSeat();
        if (seat && seat->pointer() && seat->drag()) {
            connect(seat->drag(), &QWaylandDrag::dragStarted, this, [this] {
                ++starts;
                nativeOrigin = seat->drag()->origin();
                startOriginPid = nativeOrigin && nativeOrigin->client() ? nativeOrigin->client()->processId() : 0;
                startPressSerial = pressSerial;
                startHeld = heldMatchesSource();
                if (!bound || starts != 1 || !startHeld || !originMatchesSource() || dropForwarded
                    || !samePeer(sourcePeer, SourceExecutable, true) || !samePeer(targetPeer, TargetExecutable, false))
                    fail(QStringLiteral("native drag did not start from the bound, serial-bearing source gesture"));
            });
        }
    }

    ~OwnedSeat() override
    {
        stopping = true;
        releaseGesture();
        sourceItem->setSurface(nullptr);
        targetItem->setSurface(nullptr);
    }

    bool usable() const
    {
        struct stat socket{};
        const QByteArray path = "/mnt/profile/run/" + compositor.socketName();
        return failure.isEmpty() && compositor.isCreated() && seat && seat->pointer() && seat->drag()
            && ::lstat(path.constData(), &socket) == 0 && S_ISSOCK(socket.st_mode) && socket.st_uid == ::getuid();
    }

    bool ready() const
    {
        return publish({{"e", "ready"}, {"pid", qint64(::getpid())},
                        {"socket", QString::fromLatin1(compositor.socketName())}});
    }

private:
    struct Toplevel {
        QPointer<QWaylandXdgToplevel> top;
        QPointer<QWaylandSurface> surface;
        Peer peer;
        bool source = false;
    };

    void track(QWaylandXdgToplevel *top, QWaylandXdgSurface *xdg)
    {
        auto *surface = xdg->surface();
        auto *client = surface->client();
        Peer peer;
        if (!client || client->userId() != ::getuid())
            return;
        const bool source = inspectPeer(client->processId(), SourceExecutable, true, peer);
        if (!source && !inspectPeer(client->processId(), TargetExecutable, false, peer))
            return;
        toplevels.append({top, surface, peer, source});
        connect(top, &QWaylandXdgToplevel::titleChanged, this, [this] { refreshSurfaces(); });
        connect(top, &QObject::destroyed, this, [this] { refreshSurfaces(); });
        connect(surface, &QWaylandSurface::surfaceDestroyed, this, [this, surface] {
            if (!stopping && pressed && !dropForwarded
                && (surface == pressedSurface || surface == targetItem->surface()))
                fail(QStringLiteral("bound gesture peer surface was destroyed before drop"));
            refreshSurfaces();
        });
        connect(surface, &QWaylandSurface::hasContentChanged, this, [this] {
            refreshSurfaces();
            if (!stopping && pressed && !dropForwarded
                && (!sourceItem->surface() || !sourceItem->surface()->hasContent()
                    || (entered && (!targetItem->surface() || !targetItem->surface()->hasContent()))))
                fail(QStringLiteral("bound gesture surface unmapped before drop"));
        });
        connect(surface, &QWaylandSurface::destinationSizeChanged, this, [this] { layout(); });
        // Configure even the installed application's hidden legacy main, but never choose it as the source.
        top->sendConfigure(QSize(0, 0), QList<QWaylandXdgToplevel::State>{});
        refreshSurfaces();
    }

    void refreshSurfaces()
    {
        if (stopping)
            return;
        toplevels.erase(std::remove_if(toplevels.begin(), toplevels.end(), [](const Toplevel &top) {
            return !top.top || !top.surface || top.surface->isDestroyed();
        }), toplevels.end());
        QWaylandXdgToplevel *source = nullptr;
        QWaylandXdgToplevel *target = nullptr;
        int sources = 0;
        int targets = 0;
        // A completed case may inspect a cold-reopened Portal, but it never gains the old binding or input.
        const bool coldReopen = bound && dropForwarded && !samePeer(sourcePeer, SourceExecutable, true);
        for (const auto &entry : toplevels) {
            if (entry.source) {
                const bool eligible = !bound || (coldReopen
                    ? samePeer(entry.peer, SourceExecutable, true) : entry.peer == sourcePeer);
                const auto title = entry.top->title();
                // Qt may decorate the native xdg title with the application display name.
                if (eligible && (title == QStringLiteral("传送门 · GXDE AIOS")
                    || title == QStringLiteral("传送门 · GXDE AIOS — GXDE AIOS · 桌面工作台")
                    || title == QStringLiteral("传送门 · GXDE AIOS – GXDE AIOS · 桌面工作台"))) {
                    source = entry.top;
                    ++sources;
                }
            } else if (!bound || entry.peer == targetPeer) {
                target = entry.top;
                ++targets;
            }
        }
        if (bound && (sources > 1 || targets > 1)) {
            fail(QStringLiteral("bound peer has ambiguous eligible xdg_toplevels"));
            return;
        }
        if (sources != 1)
            source = nullptr;
        if (targets != 1)
            target = nullptr;
        auto *sourceSurface = source ? source->xdgSurface()->surface() : nullptr;
        auto *targetSurface = target ? target->xdgSurface()->surface() : nullptr;
        if (!dropForwarded && failure.isEmpty()
            && ((gestureAttempted && sourceSurface != pressedSurface)
                || (entered && targetSurface != enteredSurface))) {
            fail(QStringLiteral("bound xdg surface identity changed during the gesture"));
            return;
        }
        // Attach before bind as well: a title-bearing Portal may already commit its first frame.
        if (sourceItem->surface() != sourceSurface) {
            sourceItem->setSurface(sourceSurface);
            if (sourceSurface) {
                sourceItem->setPrimary();
                source->sendConfigure(QSize(0, 0),
                    QList<QWaylandXdgToplevel::State>{QWaylandXdgToplevel::ActivatedState});
            }
        }
        if (targetItem->surface() != targetSurface) {
            targetItem->setSurface(targetSurface);
            if (targetSurface)
                targetItem->setPrimary();
        }
        layout();
    }

    void layout()
    {
        if (!stopping && sourceItem && targetItem)
            targetItem->setPosition(QPointF(size(sourceItem).width() + 64, 24));
    }

    static QSize size(QWaylandQuickItem *item)
    {
        return item->surface() ? item->surface()->destinationSize() : QSize(0, 0);
    }

    bool mapped(QWaylandQuickItem *item, const Peer &peer) const
    {
        auto *surface = item->surface();
        if (!bound || !window.isExposed() || !surface || surface->isDestroyed() || !surface->hasContent()
            || !surface->client() || surface->client()->processId() != peer.pid
            || surface->client()->userId() != ::getuid() || size(item).isEmpty()
            || item->view()->surface() != surface)
            return false;
        const auto buffer = item->view()->currentBuffer();
        return buffer.hasContent() && buffer.isSharedMemory();
    }

    bool pointerHeld() const
    {
        return seat && seat->pointer() && seat->pointer()->isButtonPressed();
    }

    bool heldMatchesSource() const
    {
        return bound && pressed && pressSerial != 0 && pointerHeld() && pressedSurface
            && pressedSurface == sourceItem->surface() && pressedSurface->client()
            && pressedSurface->client()->processId() == sourcePeer.pid;
    }

    bool originMatchesSource() const
    {
        return bound && seat && seat->drag() && sourceItem->surface()
            && seat->drag()->origin() == sourceItem->surface();
    }

    bool liveDrag() const
    {
        return failure.isEmpty() && !stopping && !dropForwarded && starts == 1
            && heldMatchesSource() && startHeld && startPressSerial == pressSerial
            && nativeOrigin == pressedSurface && originMatchesSource() && mapped(sourceItem, sourcePeer);
    }

    bool contains(QWaylandQuickItem *item, const QPointF &local) const
    {
        const auto dimensions = size(item);
        const auto itemLocal = item->mapFromSurface(local);
        const auto scene = item->mapToScene(itemLocal);
        return std::isfinite(local.x()) && std::isfinite(local.y())
            && local.x() >= 0 && local.y() >= 0 && local.x() < dimensions.width() && local.y() < dimensions.height()
            && item->contains(itemLocal) && item->surface()->inputRegionContains(local)
            && scene.x() >= 0 && scene.y() >= 0 && scene.x() < window.width() && scene.y() < window.height();
    }

    QJsonObject state() const
    {
        const auto sourceSize = size(sourceItem);
        const auto targetSize = size(targetItem);
        return {{"bound", bound}, {"sourcePid", sourcePeer.pid}, {"targetPid", targetPeer.pid},
                {"sourceMapped", mapped(sourceItem, sourcePeer)}, {"targetMapped", mapped(targetItem, targetPeer)},
                {"sourceSize", QJsonArray{sourceSize.width(), sourceSize.height()}},
                {"targetSize", QJsonArray{targetSize.width(), targetSize.height()}},
                {"outputSize", QJsonArray{window.width(), window.height()}},
                {"held", pointerHeld()}, {"heldMatchesSource", heldMatchesSource()}, {"starts", starts},
                {"pressSerial", qint64(pressSerial)}, {"originMatchesSource", originMatchesSource()},
                {"startOriginPid", startOriginPid}, {"startPressSerial", qint64(startPressSerial)},
                {"startHeld", startHeld}, {"entered", entered}, {"dropForwarded", dropForwarded}};
    }

    QJsonObject reply(const QString &op, const QJsonObject &extra = {}) const
    {
        auto result = state();
        result.insert("e", op);
        result.insert("ok", failure.isEmpty());
        if (!failure.isEmpty())
            result.insert("error", failure);
        for (auto field = extra.begin(); field != extra.end(); ++field)
            result.insert(field.key(), field.value());
        return result;
    }

    void pause(int milliseconds)
    {
        if (stopping)
            return;
        QEventLoop loop;
        QTimer::singleShot(milliseconds, &loop, &QEventLoop::quit);
        loop.exec();
    }

    void releaseGesture()
    {
        if (cleaning || !seat || !seat->pointer() || !seat->drag())
            return;
        cleaning = true;
        if (seat->drag()->origin() && (!dropForwarded || starts != 1))
            seat->drag()->cancelDrag();
        if (pointerHeld())
            seat->sendMouseReleaseEvent(Qt::LeftButton);
        pressed = false;
        seat->setMouseFocus(nullptr);
        seat->setKeyboardFocus(nullptr);
        cleaning = false;
    }

    void fail(const QString &message)
    {
        if (failure.isEmpty())
            failure = message;
        releaseGesture();
    }

    void stop(int code)
    {
        if (stopping)
            return;
        stopping = true;
        control.setEnabled(false);
        releaseGesture();
        QCoreApplication::exit(code);
    }

    QJsonObject command(const QJsonObject &request)
    {
        const auto op = request.value("op").toString();
        if (op == "quit") {
            releaseGesture();
            quitRequested = true;
            auto result = reply(op);
            result.insert("ok", !pointerHeld());
            return result;
        }
        if (op == "state") {
            if (pressed && !dropForwarded
                && (!samePeer(sourcePeer, SourceExecutable, true) || !samePeer(targetPeer, TargetExecutable, false)))
                fail(QStringLiteral("bound process identity was lost during the gesture"));
            return reply(op);
        }
        if (!failure.isEmpty())
            return reply(op);
        if (op == "bind") {
            if (bindAttempted) {
                fail(QStringLiteral("rebind is forbidden"));
            } else {
                bindAttempted = true;
                qint64 sourcePid = 0;
                qint64 targetPid = 0;
                if (!requestPid(request.value("sourcePid"), sourcePid) || !requestPid(request.value("targetPid"), targetPid)
                    || sourcePid == targetPid || !inspectPeer(sourcePid, SourceExecutable, true, sourcePeer)
                    || !inspectPeer(targetPid, TargetExecutable, false, targetPeer)) {
                    fail(QStringLiteral("bind requires distinct owned installed --portal and independent receiver processes"));
                } else {
                    bound = true;
                    refreshSurfaces();
                }
            }
            return reply(op);
        }
        if (!bound || !samePeer(sourcePeer, SourceExecutable, true) || !samePeer(targetPeer, TargetExecutable, false)) {
            fail(QStringLiteral("input requires the unchanged bound process identities"));
            return reply(op);
        }
        refreshSurfaces();
        if (!failure.isEmpty())
            return reply(op);

        if (op == "press" || op == "move") {
            const auto x = request.value("x");
            const auto y = request.value("y");
            const QPointF local(x.toDouble(), y.toDouble());
            if (!x.isDouble() || !y.isDouble() || !mapped(sourceItem, sourcePeer) || !contains(sourceItem, local)) {
                fail(QStringLiteral("source point must lie inside the mapped shared-memory client and private output"));
                return reply(op);
            }
            if (op == "press") {
                if (gestureAttempted || pointerHeld() || starts != 0 || entered || dropForwarded) {
                    fail(QStringLiteral("only one source press is permitted"));
                    return reply(op);
                }
                gestureAttempted = true;
                pressedSurface = sourceItem->surface();
                seat->setKeyboardFocus(pressedSurface);
                seat->sendMouseMoveEvent(sourceItem->view(), local,
                    sourceItem->mapToScene(sourceItem->mapFromSurface(local)));
                pause(40);
                if (!failure.isEmpty() || stopping)
                    return reply(op);
                if (seat->mouseFocus() != sourceItem->view() || !seat->pointer()->focusResource()
                    || !mapped(sourceItem, sourcePeer) || !contains(sourceItem, local)) {
                    fail(QStringLiteral("bound source did not acquire native pointer focus"));
                    return reply(op);
                }
                pressSerial = seat->pointer()->sendMousePressEvent(Qt::LeftButton);
                pressed = pointerHeld();
                pause(60);
                if (!heldMatchesSource())
                    fail(QStringLiteral("native source press did not retain its nonzero serial and held button"));
                return reply(op, {{"serial", qint64(pressSerial)}});
            }
            if (!heldMatchesSource() || entered || dropForwarded || starts > 1 || (starts == 1 && !liveDrag())) {
                fail(QStringLiteral("move requires the same held source gesture before target entry"));
                return reply(op);
            }
            seat->sendMouseMoveEvent(sourceItem->view(), local,
                sourceItem->mapToScene(sourceItem->mapFromSurface(local)));
            pause(80);
            if (!heldMatchesSource() || (starts != 0 && !liveDrag()))
                fail(QStringLiteral("source gesture identity was lost during motion"));
            return reply(op);
        }

        if (op == "enter") {
            const bool targetMapped = mapped(targetItem, targetPeer);
            if (entered || !liveDrag() || !targetMapped
                || targetItem->surface()->client() == sourceItem->surface()->client()) {
                fail(QStringLiteral("enter requires one live source drag and a distinct mapped shared-memory target"));
                return reply(op);
            }
            const auto targetSize = size(targetItem);
            const QPointF local(targetSize.width() / 2.0, targetSize.height() / 2.0);
            if (!contains(targetItem, local)) {
                fail(QStringLiteral("target interior lies outside its input region or private output"));
                return reply(op);
            }
            const auto scene = targetItem->mapToScene(targetItem->mapFromSurface(local));
            enteredSurface = targetItem->surface();
            entered = true;
            // Preserve the source's implicit pointer grab while moving this very gesture to the target.
            seat->sendMouseMoveEvent(sourceItem->view(), sourceItem->mapToSurface(sourceItem->mapFromScene(scene)), scene);
            seat->drag()->dragMove(enteredSurface, local); // Native data-device offer; no receive/read operation here.
            pause(80);
            if (!liveDrag() || !mapped(targetItem, targetPeer) || targetItem->surface() != enteredSurface)
                fail(QStringLiteral("held native drag or mapped target disappeared during entry"));
            return reply(op, {{"targetMappedBeforeEnter", targetMapped}, {"x", local.x()}, {"y", local.y()}});
        }

        if (op == "drop") {
            const bool heldBefore = heldMatchesSource();
            const bool originBefore = originMatchesSource();
            const bool targetBefore = mapped(targetItem, targetPeer);
            QJsonObject evidence{{"heldBeforeDrop", heldBefore}, {"originMatchesSourceBeforeDrop", originBefore},
                {"targetMappedBeforeDrop", targetBefore}, {"startsBeforeDrop", starts},
                {"pressSerialBeforeDrop", qint64(pressSerial)}, {"forwarded", false}};
            if (dropForwarded || !entered || !liveDrag() || !targetBefore || targetItem->surface() != enteredSurface) {
                fail(QStringLiteral("drop requires the still-held bound gesture at its original native target; no repeats"));
                return reply(op, evidence);
            }
            dropForwarded = true;
            seat->drag()->drop();
            seat->sendMouseReleaseEvent(Qt::LeftButton);
            pressed = false;
            evidence.insert("forwarded", true);
            if (pointerHeld())
                fail(QStringLiteral("seat button remained held after forwarding native drop"));
            // This acknowledges forwarding, not acceptance, payload receipt, or a source-store transition.
            return reply(op, evidence);
        }

        fail(QStringLiteral("unknown operation"));
        return reply(op);
    }

    void readCommands()
    {
        control.setEnabled(false); // Nested event loops may service Wayland, never another control request.
        char bytes[CommandLimit];
        const auto count = ::read(STDIN_FILENO, bytes, sizeof bytes);
        if (count <= 0) {
            if (count < 0 && (errno == EINTR || errno == EAGAIN)) {
                control.setEnabled(true);
                return;
            }
            stop(count == 0 ? 0 : 1);
            return;
        }
        pending.append(bytes, int(count));
        qsizetype newline;
        while (!stopping && (newline = pending.indexOf('\n')) >= 0) {
            QJsonParseError parseError;
            const auto document = newline <= CommandLimit
                ? QJsonDocument::fromJson(pending.left(newline), &parseError) : QJsonDocument();
            pending.remove(0, newline + 1);
            QJsonObject result;
            if (document.isNull() || parseError.error != QJsonParseError::NoError || !document.isObject()
                || !document.object().value("op").isString() || document.object().value("op").toString().isEmpty()) {
                fail(QStringLiteral("expected a JSON object with an op, at most 4096 bytes per line"));
                result = reply(QStringLiteral("invalid"));
            } else {
                result = command(document.object());
            }
            if (stopping)
                return;
            if (!publish(result)) {
                stop(1);
                return;
            }
            if (quitRequested) {
                stop(0);
                return;
            }
        }
        if (!stopping && pending.size() > CommandLimit) {
            fail(QStringLiteral("control line exceeds 4096 bytes"));
            publish(reply(QStringLiteral("invalid")));
            stop(64);
            return;
        }
        if (!stopping)
            control.setEnabled(true);
    }

    // State outlives compositor/window destruction; their late signals see stopping and do no work.
    QVector<Toplevel> toplevels;
    Peer sourcePeer;
    Peer targetPeer;
    QPointer<QWaylandSurface> pressedSurface;
    QPointer<QWaylandSurface> nativeOrigin;
    QPointer<QWaylandSurface> enteredSurface;
    QWaylandQuickItem *sourceItem = nullptr;
    QWaylandQuickItem *targetItem = nullptr;
    QWaylandSeat *seat = nullptr;
    QByteArray pending;
    QString failure;
    qint64 startOriginPid = 0;
    uint pressSerial = 0;
    uint startPressSerial = 0;
    int starts = 0;
    bool bound = false;
    bool bindAttempted = false;
    bool gestureAttempted = false;
    bool pressed = false;
    bool startHeld = false;
    bool entered = false;
    bool dropForwarded = false;
    bool cleaning = false;
    bool stopping = false;
    bool quitRequested = false;
    QQuickWindow window;
    QWaylandQuickCompositor compositor;
    QSocketNotifier control;
    QSocketNotifier termination;
};

} // namespace

int main(int argc, char **argv)
{
    if (argc != 1 || !privateDisplay()) {
        std::fputs("W7 Wayland seat requires the attested authenticated private wayland-drop sandbox\n", stderr);
        return 64;
    }
    ::signal(SIGPIPE, SIG_IGN);
    sigset_t signalMask;
    ::sigemptyset(&signalMask);
    ::sigaddset(&signalMask, SIGINT);
    ::sigaddset(&signalMask, SIGTERM);
    ::sigaddset(&signalMask, SIGHUP);
    if (::sigprocmask(SIG_BLOCK, &signalMask, nullptr) != 0)
        return 1;
    const int signalFd = ::signalfd(-1, &signalMask, SFD_CLOEXEC | SFD_NONBLOCK);
    if (signalFd < 0)
        return 1;

    qunsetenv("WAYLAND_SOCKET");
    qunsetenv("WAYLAND_DISPLAY");
    qputenv("QT_SCALE_FACTOR", "1");
    qputenv("QT_QUICK_BACKEND", "software");
    qputenv("QSG_RENDER_LOOP", "basic");
    qputenv("QT_OPENGL", "software");
    qputenv("LIBGL_ALWAYS_SOFTWARE", "1");
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
    QGuiApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    int status = 1;
    if (QGuiApplication::primaryScreen()) {
        OwnedSeat seat(signalFd);
        if (seat.usable() && seat.ready())
            status = app.exec();
        else
            std::fputs("W7 private Wayland compositor or control initialization failed\n", stderr);
    }
    ::close(signalFd);
    return status;
}
