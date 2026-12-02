#include <gxde_platform/portal.h>

#include <LayerShellQt/Window>
#include <QGuiApplication>
#include <QProcess>
#include <QProcessEnvironment>
#include <QPointer>
#include <QScreen>
#include <QTemporaryDir>
#include <QTest>
#include <QWaylandCompositor>
#include <QWaylandOutput>
#include <QWaylandOutputMode>
#include <QWaylandXdgShell>
#include <wayland-client.h>
#include <wayland-server-core.h>
#include <cstdio>
#include <cstring>
#include <memory>

using namespace gxde::platform;

namespace {
bool probeSeparateConnection()
{
    wl_display *display = wl_display_connect(nullptr);
    if (!display)
        return false;
    bool granted = false;
    wl_registry *registry = wl_display_get_registry(display);
    static const wl_registry_listener listener = {
        [](void *data, wl_registry *, uint32_t, const char *interface, uint32_t) {
            if (std::strcmp(interface, "zwlr_layer_shell_v1") == 0)
                *static_cast<bool *>(data) = true;
        },
        [](void *, wl_registry *, uint32_t) {}
    };
    wl_registry_add_listener(registry, &listener, &granted);
    const int result = wl_display_roundtrip(display);
    wl_registry_destroy(registry);
    wl_display_disconnect(display);
    return result >= 0 && granted;
}

int runWindowClient(int argc, char **argv, bool secondaryIsGranted, bool preAttached)
{
    QGuiApplication app(argc, argv);
    if (!QGuiApplication::platformName().startsWith(QLatin1String("wayland"))) {
        std::fputs("The child must use the isolated Wayland compositor\n", stderr);
        return 2;
    }
    const QRect geometry(20, 20, 180, 100);
    if (!app.primaryScreen() || !app.primaryScreen()->geometry().contains(geometry)) {
        std::fputs("The isolated output did not initialize\n", stderr);
        return 3;
    }
    // This proves that a successful independent probe is not a grant for Qt.
    if (probeSeparateConnection() != secondaryIsGranted) {
        std::fputs("The per-connection compositor policy was not exercised\n", stderr);
        return 4;
    }
    QWindow window;
    if (preAttached) {
        window.setGeometry(QRect(50, 60, 240, 140));
        QPointer<LayerShellQt::Window> hostLayer = LayerShellQt::Window::get(&window);
        if (!hostLayer)
            return 6;
        auto *const originalController = hostLayer.data();
        const auto anchors = LayerShellQt::Window::Anchors(LayerShellQt::Window::AnchorBottom)
                             | LayerShellQt::Window::AnchorRight;
        const QMargins margins(3, 5, 7, 11);
        hostLayer->setScope(QStringLiteral("host-owned-layer"));
        hostLayer->setLayer(LayerShellQt::Window::LayerBottom);
        hostLayer->setKeyboardInteractivity(LayerShellQt::Window::KeyboardInteractivityOnDemand);
        hostLayer->setAnchors(anchors);
        hostLayer->setExclusiveZone(37);
        hostLayer->setMargins(margins);
        const auto nativeSurface = window.handle();
        const auto hostFlags = window.flags();
        const auto hostGeometry = window.geometry();
        auto overlay = createOverlayWindow(window);
        const Status result = overlay->show(geometry);
        overlay.reset();
        if (result.code != Code::Busy || !hostLayer || hostLayer.data() != originalController
                || window.handle() != nativeSurface || window.flags() != hostFlags
                || window.geometry() != hostGeometry || window.isVisible()) {
            std::fprintf(stderr, "Host controller was not preserved: code=%d alive=%d\n",
                         int(result.code), int(bool(hostLayer)));
            return 7;
        }
        if (hostLayer->scope() != QLatin1String("host-owned-layer")
                || hostLayer->layer() != LayerShellQt::Window::LayerBottom
                || hostLayer->keyboardInteractivity() != LayerShellQt::Window::KeyboardInteractivityOnDemand
                || hostLayer->anchors() != anchors || hostLayer->exclusionZone() != 37
                || hostLayer->margins() != margins) {
            std::fputs("The host's layer-shell settings were changed\n", stderr);
            return 8;
        }
        return 0;
    }
    auto overlay = createOverlayWindow(window);
    const Status result = overlay->show(geometry);
    if (result.code != Code::Unsupported || window.isVisible() || window.handle()) {
        std::fprintf(stderr, "Ungranted host was prepared/mapped: code=%d visible=%d native=%d: %s\n",
                     int(result.code), int(window.isVisible()), int(window.handle() != nullptr),
                     qPrintable(result.message));
        return 5;
    }
    return 0;
}

struct Filter {
    const wl_client *qtClient = nullptr;
    bool secondaryIsGranted = false;
    bool deniedQt = false;
    bool observedSecondary = false;
};
} // namespace

class WaylandGrantTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void connectionSpecificGrant_data()
    {
        QTest::addColumn<bool>("secondaryIsGranted");
        QTest::addColumn<bool>("preAttached");
        QTest::newRow("no-client-granted") << false << false;
        QTest::newRow("separate-probe-granted-but-qt-denied") << true << false;
        QTest::newRow("host-controller-preserved") << true << true;
    }

    void connectionSpecificGrant()
    {
        QFETCH(bool, secondaryIsGranted);
        QFETCH(bool, preAttached);
        QTemporaryDir directory(qEnvironmentVariable("XDG_RUNTIME_DIR") + QStringLiteral("/layer-grant-XXXXXX"));
        QVERIFY(directory.isValid());
        Filter filter;
        filter.secondaryIsGranted = secondaryIsGranted;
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
        QWaylandXdgShell shell(&compositor);
        compositor.create();
        QVERIFY(compositor.isCreated());

        // This fixture only advertises layer-shell; no client should bind it.
        // Qt's real compositor implements all core/output/xdg-shell exchanges.
        // Registry discovery needs a name/version, not invented layer requests.
        static const wl_interface layerAdvertisement{"zwlr_layer_shell_v1", 1, 0, nullptr, 0, nullptr};
        const std::unique_ptr<wl_global, decltype(&wl_global_destroy)> layer(
            wl_global_create(compositor.display(), &layerAdvertisement, 1, nullptr,
                [](wl_client *client, void *, uint32_t, uint32_t) {
                    wl_client_post_implementation_error(client, "Unexpected binding of a registry-only test advertisement");
                }), &wl_global_destroy);
        QVERIFY(layer);
        wl_display_set_global_filter(compositor.display(),
            [](const wl_client *client, const wl_global *global, void *data) -> bool {
                auto &state = *static_cast<Filter *>(data);
                if (!state.qtClient)
                    state.qtClient = client;
                if (std::strcmp(wl_global_get_interface(global)->name, "zwlr_layer_shell_v1") != 0)
                    return true;
                if (client == state.qtClient) {
                    state.deniedQt = true;
                    return false;
                }
                state.observedSecondary = true;
                return state.secondaryIsGranted;
            }, &filter);

        QProcess client;
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.insert(QStringLiteral("QT_QPA_PLATFORM"), QStringLiteral("wayland"));
        environment.insert(QStringLiteral("WAYLAND_DISPLAY"), QString::fromLocal8Bit(compositor.socketName()));
        environment.remove(QStringLiteral("WAYLAND_SOCKET"));
        environment.remove(QStringLiteral("QT_WAYLAND_SHELL_INTEGRATION"));
        environment.insert(QStringLiteral("QT_WAYLAND_DISABLE_WINDOWDECORATION"), QStringLiteral("1"));
        client.setProcessEnvironment(environment);
        client.setProgram(QCoreApplication::applicationFilePath());
        client.setArguments({QStringLiteral("--window-client"),
                             secondaryIsGranted ? QStringLiteral("granted") : QStringLiteral("denied"),
                             preAttached ? QStringLiteral("host-controller") : QStringLiteral("pristine")});
        client.start();
        QVERIFY2(client.waitForStarted(1500), qPrintable(client.errorString()));
        // Process compositor events while the real Qt Wayland child connects.
        QTRY_COMPARE_WITH_TIMEOUT(client.state(), QProcess::NotRunning, 7000);
        const QByteArray diagnostic = client.readAllStandardOutput() + client.readAllStandardError();
        QVERIFY2(client.exitStatus() == QProcess::NormalExit && client.exitCode() == 0, diagnostic.constData());
        QVERIFY(filter.deniedQt);
        QVERIFY(filter.observedSecondary);
    }
};

int main(int argc, char **argv)
{
    if (qEnvironmentVariable("XDG_CURRENT_DESKTOP") != QLatin1String("GXDE-W5-TEST")) {
        std::fputs("Run this test through the private isolation wrapper.\n", stderr);
        return 2;
    }
    if (argc == 4 && QByteArray(argv[1]) == "--window-client")
        return runWindowClient(argc, argv, QByteArray(argv[2]) == "granted", QByteArray(argv[3]) == "host-controller");
    QGuiApplication app(argc, argv);
    WaylandGrantTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "wayland_grant_test.moc"
