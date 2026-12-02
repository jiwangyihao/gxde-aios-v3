#include <gxde_platform/portal.h>
#include <gxde_portal/window_grid_session.h>

#include <QBackingStore>
#include <QGuiApplication>
#include <QPainter>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QSocketNotifier>
#include <QTemporaryDir>
#include <QTest>
#include <QWaylandClient>
#include <QWaylandCompositor>
#include <QWaylandOutput>
#include <QWaylandOutputMode>
#include <QWaylandSurface>
#include <QWaylandXdgShell>
#include <QWindow>
#include <cstdio>
#include <unistd.h>

using namespace gxde::platform;

namespace {
constexpr char windowTitle[] = "W5 F031 own Wayland normal window";
constexpr char applicationId[] = "org.gxde.F031.WaylandUnavailable";

bool differentNamespace(const char *path, const char *variable, const char *prefix)
{
    char current[128];
    const ssize_t length = ::readlink(path, current, sizeof(current));
    const QByteArray parent = qgetenv(variable);
    return length > 0 && length < ssize_t(sizeof(current))
            && parent.startsWith(prefix) && parent.endsWith(']')
            && parent != QByteArray(current, length);
}

bool isolatedInvocation()
{
    return qgetenv("XDG_CURRENT_DESKTOP") == "W5-F031"
            && differentNamespace("/proc/self/ns/net", "F031_PARENT_NET", "net:[")
            && differentNamespace("/proc/self/ns/pid", "F031_PARENT_PID", "pid:[");
}

void expectMissingProtocol(const char *operation, const Status &result)
{
    const QByteArray diagnostic = QByteArray(operation) + ": " + result.message.toUtf8();
    QVERIFY2(result.code == Code::Unsupported, diagnostic.constData());
    // Reject a generic unsupported backend, a disconnected compositor, or a
    // successful empty list: the production Wayland registry probe must run.
    QVERIFY2(result.message.contains(QLatin1String("wlr-foreign-toplevel"), Qt::CaseInsensitive)
             && result.message.contains(QLatin1String("compositor"), Qt::CaseInsensitive)
             && result.message.contains(QLatin1String("advertis"), Qt::CaseInsensitive),
             diagnostic.constData());
    qInfo("%s", diagnostic.constData());
}
} // namespace

class WaylandUnavailableClient final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void mappedNormalWindowStillNeedsForeignToplevel()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("wayland"));
        QVERIFY2(qEnvironmentVariableIsEmpty("DISPLAY"), "The child must have no X11 fallback display");

        QWindow window;
        window.setFlags(Qt::Window);
        window.setTitle(QString::fromLatin1(windowTitle));
        window.resize(320, 200);
        QBackingStore backingStore(&window);
        window.show();
        QVERIFY2(QTest::qWaitForWindowExposed(&window, 2500),
                 "The private xdg-shell did not configure the normal Wayland window");

        const QRect rectangle(QPoint(), window.size());
        const QRegion region(rectangle);
        backingStore.resize(window.size());
        backingStore.beginPaint(region);
        {
            QPainter painter(backingStore.paintDevice());
            painter.fillRect(rectangle, Qt::darkBlue);
        }
        backingStore.endPaint();
        backingStore.flush(region);

        // An exposed QWindow alone is not evidence of a mapped surface. The
        // compositor acknowledges the real buffer, role, identity and client PID
        // before any task-window operation is allowed to run.
        char acknowledgement = '\0';
        QSocketNotifier parentReply(STDIN_FILENO, QSocketNotifier::Read);
        connect(&parentReply, &QSocketNotifier::activated, this, [&] {
            if (::read(STDIN_FILENO, &acknowledgement, 1) != 1)
                acknowledgement = '!';
            parentReply.setEnabled(false);
        });
        QTRY_VERIFY_WITH_TIMEOUT(acknowledgement != '\0', 3500);
        QCOMPARE(acknowledgement, 'M');
        QVERIFY(window.isVisible());
        QVERIFY(window.isExposed());
        QCOMPARE(window.type(), Qt::Window);

        auto tasks = createTaskWindows();
        QVERIFY(tasks);
        const TaskWindow stale{QStringLiteral("stale-output-id"), QStringLiteral("stale title"),
                               QStringLiteral("stale.app"), true, true};
        QList<TaskWindow> windows{stale};
        expectMissingProtocol("list(mapped)", tasks->list(windows));
        QVERIFY2(windows.isEmpty(), "Unsupported list must clear stale output, not return a placeholder");
        WindowGridSession grid(*tasks);
        expectMissingProtocol("grid.begin", grid.begin());
        QVERIFY(!grid.active() && grid.rows().isEmpty());

        // No public task ID can exist without the protocol. A selection must
        // report that missing capability, not succeed or become NotFound.
        const QString selection = QStringLiteral("f031-unavailable-selection");
        expectMissingProtocol("activate", tasks->activate(selection));
        expectMissingProtocol("setMinimized(true)", tasks->setMinimized(selection, true));
        expectMissingProtocol("setMinimized(false)", tasks->setMinimized(selection, false));
        windows.append(stale);
        expectMissingProtocol("list(after commands)", tasks->list(windows));
        QVERIFY2(windows.isEmpty(), "Repeated unsupported list must also replace the output");
        QVERIFY(window.isVisible());
        QCOMPARE(window.windowState(), Qt::WindowNoState);
    }
};

class WaylandUnavailableTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void realCompositorWithoutForeignToplevelManager()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("xcb"));
        const QString runtime = qEnvironmentVariable("XDG_RUNTIME_DIR");
        QVERIFY2(!runtime.isEmpty(), "The isolation wrapper must provide a private XDG_RUNTIME_DIR");
        QTemporaryDir directory(runtime + QStringLiteral("/f031-wayland-XXXXXX"));
        QVERIFY(directory.isValid());

        QWaylandCompositor compositor;
        compositor.setSocketName((directory.path() + QStringLiteral("/wayland-test")).toLocal8Bit());
        compositor.setUseHardwareIntegrationExtension(false);
        QWindow outputWindow;
        outputWindow.resize(1024, 768);
        QWaylandOutput output(&compositor, &outputWindow);
        output.setSizeFollowsWindow(false);
        const QWaylandOutputMode mode(QSize(1024, 768), 60000);
        output.addMode(mode, true);
        output.setCurrentMode(mode);
        output.setPhysicalSize(QSize(270, 200));
        compositor.setDefaultOutput(&output);

        // Real core/output/xdg-shell protocols only. In particular, do not
        // advertise a registry-only or stub wlr foreign-toplevel manager.
        QWaylandXdgShell shell(&compositor);
        QPointer<QWaylandXdgToplevel> toplevel;
        QPointer<QWaylandXdgSurface> xdgSurface;
        QPointer<QWaylandSurface> surface;
        int toplevelCount = 0;
        connect(&shell, &QWaylandXdgShell::toplevelCreated, this,
                [&](QWaylandXdgToplevel *created, QWaylandXdgSurface *xdg) {
            ++toplevelCount;
            toplevel = created;
            xdgSurface = xdg;
            surface = xdg->surface();
            output.surfaceEnter(surface);
            created->sendConfigure(QSize(320, 200), QList<QWaylandXdgToplevel::State>{});
        });
        compositor.create();
        QVERIFY(compositor.isCreated());

        QProcess client;
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.insert(QStringLiteral("QT_QPA_PLATFORM"), QStringLiteral("wayland"));
        environment.insert(QStringLiteral("WAYLAND_DISPLAY"), QString::fromLocal8Bit(compositor.socketName()));
        environment.insert(QStringLiteral("XDG_SESSION_TYPE"), QStringLiteral("wayland"));
        environment.insert(QStringLiteral("QT_WAYLAND_DISABLE_WINDOWDECORATION"), QStringLiteral("1"));
        environment.remove(QStringLiteral("DISPLAY"));
        environment.remove(QStringLiteral("WAYLAND_SOCKET"));
        environment.remove(QStringLiteral("QT_WAYLAND_SHELL_INTEGRATION"));
        client.setProcessEnvironment(environment);
        client.setProgram(QCoreApplication::applicationFilePath());
        client.setArguments({QStringLiteral("--wayland-client")});
        client.start();
        QVERIFY2(client.waitForStarted(1500), qPrintable(client.errorString()));

        // Keep dispatching the compositor while the child uses genuine Qt
        // Wayland QPA. The child cannot exit successfully before this handshake.
        QTRY_VERIFY_WITH_TIMEOUT((surface && surface->hasContent())
                                 || client.state() == QProcess::NotRunning, 4500);
        QByteArray diagnostic = client.readAllStandardOutput() + client.readAllStandardError();
        QVERIFY2(surface && surface->hasContent(), diagnostic.constData());
        QVERIFY(toplevel);
        QVERIFY(xdgSurface);
        QCOMPARE(toplevelCount, 1);
        QCOMPARE(xdgSurface->windowType(), Qt::Window);
        QVERIFY(!toplevel->parentToplevel());
        QCOMPARE(toplevel->title(), QString::fromLatin1(windowTitle));
        QCOMPARE(toplevel->appId(), QString::fromLatin1(applicationId));
        QCOMPARE(surface->client()->processId(), client.processId());
        QVERIFY(!surface->bufferSize().isEmpty());
        QVERIFY(!toplevel->maximized());
        QVERIFY(!toplevel->fullscreen());
        qInfo("Mapped own normal Wayland toplevel: pid=%lld title=%s appId=%s buffer=%dx%d",
              static_cast<long long>(client.processId()), qPrintable(toplevel->title()),
              qPrintable(toplevel->appId()), surface->bufferSize().width(), surface->bufferSize().height());
        surface->frameStarted();
        surface->sendFrameCallbacks();
        QCOMPARE(client.write("M", 1), qint64(1));

        QTRY_COMPARE_WITH_TIMEOUT(client.state(), QProcess::NotRunning, 5500);
        diagnostic += client.readAllStandardOutput() + client.readAllStandardError();
        QVERIFY2(client.exitStatus() == QProcess::NormalExit && client.exitCode() == 0,
                 diagnostic.constData());
        qInfo("%s", diagnostic.constData());
    }
};

int main(int argc, char **argv)
{
    // This must precede QGuiApplication in both the parent and the QPA child.
    if (!isolatedInvocation()) {
        std::fputs("Run f031_wayland_unavailable through the W5-F031 private namespace wrapper; "
                   "new net/pid namespaces and F031_PARENT_NET/F031_PARENT_PID are required.\n", stderr);
        return 2;
    }
    if (argc == 2 && QByteArray(argv[1]) == "--wayland-client") {
        int childArgc = 1;
        char *childArgv[] = {argv[0], nullptr};
        QGuiApplication app(childArgc, childArgv);
        QGuiApplication::setDesktopFileName(QString::fromLatin1(applicationId));
        WaylandUnavailableClient test;
        return QTest::qExec(&test, childArgc, childArgv);
    }
    QGuiApplication app(argc, argv);
    WaylandUnavailableTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "wayland_unavailable.moc"
