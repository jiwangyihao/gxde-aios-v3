#include "common.h"
#include <QGuiApplication>
#include <QHash>
#include <QJsonArray>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QScreen>
#include <QSGRendererInterface>
#include <QTest>
#include <QWaylandClient>
#include <QWaylandKeyboard>
#include <QWaylandOutputMode>
#include <QWaylandQuickCompositor>
#include <QWaylandQuickItem>
#include <QWaylandQuickOutput>
#include <QWaylandSeat>
#include <QWaylandXdgDecorationManagerV1>
#include <QWaylandXdgShell>
#include <wayland-server-core.h>
#include <cstring>
#include <memory>

namespace {
struct Protocols {
    QHash<const wl_client *, QJsonObject> globals;
    QHash<const wl_client *, int> decorations;
    QHash<const wl_client *, int> keyboardEnters, keyboardLeaves;
    // Registry/decoration and focus-transition metadata only; no key or data-offer payload.
    static void observed(void *opaque, wl_protocol_logger_type dir, const wl_protocol_logger_message *m) {
        if (dir != WL_PROTOCOL_LOGGER_EVENT) return;
        auto &state = *static_cast<Protocols *>(opaque);
        const char *type = wl_resource_get_class(m->resource);
        auto *client = wl_resource_get_client(m->resource);
        if (!std::strcmp(type, "wl_registry") && !std::strcmp(m->message->name, "global") && m->arguments_count == 3)
            state.globals[client].insert(QString::fromLatin1(m->arguments[1].s), int(m->arguments[2].u));
        else if (!std::strcmp(type, "zxdg_toplevel_decoration_v1") && !std::strcmp(m->message->name, "configure") &&
                 m->arguments_count == 1 && m->arguments[0].u == 2) ++state.decorations[client];
        else if (!std::strcmp(type, "wl_keyboard")) {
            if (!std::strcmp(m->message->name, "enter")) ++state.keyboardEnters[client];
            if (!std::strcmp(m->message->name, "leave")) ++state.keyboardLeaves[client];
        }
    }
};
struct Participant {
    QProcess process;
    QHash<QString, QJsonObject> events;
    QString fault;
    QPointer<QWaylandSurface> surface;
    QPointer<QWaylandXdgToplevel> top;
    QWaylandQuickItem *item = nullptr;
    int maps = 0;
    void start(const char *role, const QProcessEnvironment &env) {
        process.setProcessEnvironment(env);
        process.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        QObject::connect(&process, &QProcess::readyReadStandardOutput, &process, [this, role] {
            while (process.canReadLine()) {
                const auto record = QJsonDocument::fromJson(process.readLine()).object();
                const QString event = record.value("e").toString();
                if (event.isEmpty()) { fault = QStringLiteral("invalid child record"); return; }
                events.insert(event, record);
                f055::emitRecord({{"who", role}, {"record", record}});
            }
        });
        process.start(QStringLiteral("/w5/client"), {QString::fromLatin1(role)});
    }
    bool exitCleanly() {
        process.closeWriteChannel();
        if (!QTest::qWaitFor([&] { return process.state() == QProcess::NotRunning; }, 2000)) {
            process.kill(); process.waitForFinished(500); return false;
        }
        return fault.isEmpty() && process.exitStatus() == QProcess::NormalExit && process.exitCode() == 0;
    }
};
int verify() {
    QJsonObject result{{"case", "F055"}, {"qt", qVersion()}, {"environment", "private Qt Wayland compositor; real xdg-decoration; no layer-shell"}};
    const auto finish = [&](const QString &reason) {
        result.insert("error", reason);
        result.insert("passed", reason.isEmpty());
        const QByteArray json = QJsonDocument(result).toJson(QJsonDocument::Indented);
        QFile file(QStringLiteral("/evidence/result.json"));
        const bool saved = file.open(QIODevice::WriteOnly) && file.write(json) == json.size() && file.flush();
        f055::emitRecord({{"e", "result"}, {"saved", saved}, {"passed", reason.isEmpty()}, {"error", reason}});
        return saved && reason.isEmpty() ? 0 : 1;
    };
    Protocols wire;
    Participant guard, portal;
    bool observeFocus = false;
    int focusEdges = 0, foreignRoles = 0;
    quint64 frames = 0;
    QQuickWindow window;
    window.setTitle(QStringLiteral("F055 private output")); window.resize(1240, 840); window.setColor(QColor("#182634"));
    QObject::connect(&window, &QQuickWindow::frameSwapped, &window, [&] { ++frames; });
    QWaylandQuickCompositor compositor;
    compositor.setSocketName("f055-private"); compositor.setUseHardwareIntegrationExtension(false);
    compositor.setRetainedSelectionEnabled(false);
    QWaylandQuickOutput output(&compositor, &window);
    output.setSizeFollowsWindow(true); output.setScaleFactor(1);
    output.addMode(QWaylandOutputMode(window.size(), 60000), true); output.setCurrentMode(output.modes().first());
    compositor.setDefaultOutput(&output);
    QWaylandXdgShell shell(&compositor);
    QWaylandXdgDecorationManagerV1 decorations;
    decorations.setExtensionContainer(&compositor);
    decorations.setPreferredMode(QWaylandXdgToplevel::ServerSideDecoration);
    window.show(); compositor.create();
    if (!decorations.isInitialized()) decorations.initialize();
    const std::unique_ptr<wl_protocol_logger, decltype(&wl_protocol_logger_destroy)> logger(
        wl_display_add_protocol_logger(compositor.display(), Protocols::observed, &wire), wl_protocol_logger_destroy);
    auto *seat = compositor.defaultSeat();
    const bool exposed = QTest::qWaitForWindowExposed(&window, 2000);
    result.insert("setup", QJsonObject{{"compositor", compositor.isCreated()}, {"registryObserver", bool(logger)},
        {"keyboardSeat", bool(seat && seat->keyboard())}, {"decorationManager", decorations.isInitialized()}, {"outputExposed", exposed}});
    if (!logger || !seat || !seat->keyboard() || !decorations.isInitialized() || !exposed)
        return finish(QStringLiteral("private decorated Wayland output or seat unavailable"));
    QObject::connect(seat, &QWaylandSeat::keyboardFocusChanged, &window, [&](QWaylandSurface *next, QWaylandSurface *previous) {
        for (const auto *p : {&guard, &portal}) {
            if (!p->top || !p->surface || (p->surface != next && p->surface != previous)) continue;
            QList<QWaylandXdgToplevel::State> states;
            if (p->surface == next) states.append(QWaylandXdgToplevel::ActivatedState);
            p->top->sendConfigure(QSize(0, 0), states);
        }
        if (observeFocus) ++focusEdges;
        f055::emitRecord({{"e", "keyboard-focus"}, {"pid", next ? next->client()->processId() : qint64(0)}});
    });
    QObject::connect(&shell, &QWaylandXdgShell::toplevelCreated, &window, [&](QWaylandXdgToplevel *top, QWaylandXdgSurface *xdg) {
        auto *s = xdg->surface();
        const auto pid = s->client()->processId();
        Participant *p = pid == guard.process.processId() ? &guard : pid == portal.process.processId() ? &portal : nullptr;
        if (!p || p->surface) { ++foreignRoles; return; }
        p->surface = s; p->top = top;
        p->item = new QWaylandQuickItem(window.contentItem()); p->item->setOutput(&output);
        p->item->setInputEventsEnabled(false); p->item->setPosition(p == &guard ? QPointF(15, 25) : QPointF(255, 45));
        p->item->setSurface(s); p->item->setPrimary();
        QObject::connect(s, &QWaylandSurface::hasContentChanged, &window, [&, p, s] {
            if (!s->hasContent()) return;
            ++p->maps;
            // Identical focus-on-map policy for either ordinary window. Never repair focus after a refusal.
            seat->setKeyboardFocus(s);
            f055::emitRecord({{"e", "mapped"}, {"pid", s->client()->processId()}, {"maps", p->maps}});
        });
        top->sendConfigure(QSize(0, 0), QList<QWaylandXdgToplevel::State>{});
    });
    auto env = QProcessEnvironment::systemEnvironment();
    env.remove("DISPLAY"); env.remove("XAUTHORITY"); env.remove("WAYLAND_SOCKET");
    env.insert("WAYLAND_DISPLAY", "f055-private"); env.insert("QT_QPA_PLATFORM", "wayland");
    env.insert("XDG_SESSION_TYPE", "wayland"); env.insert("QT_WAYLAND_SHELL_INTEGRATION", "xdg-shell");
    auto drain = qScopeGuard([&] {
        observeFocus = false;
        for (auto *p : {&portal, &guard}) {
            if (p->process.state() != QProcess::NotRunning) p->exitCleanly();
            if (p->item) p->item->setSurface(nullptr);
        }
    });
    guard.start("guard", env);
    const bool decoratedEditor = QTest::qWaitFor([&] { return guard.surface && guard.top && guard.maps == 1 &&
        seat->keyboardFocus() == guard.surface && guard.top->decorationMode() == QWaylandXdgToplevel::ServerSideDecoration &&
        wire.decorations.value(guard.surface->client()->client()) > 0; }, 3000);
    result.insert("editorSetup", QJsonObject{{"maps", guard.maps}, {"hasToplevel", bool(guard.top)},
        {"decorationMode", guard.top ? int(guard.top->decorationMode()) : 0},
        {"serverConfigureCount", guard.surface ? wire.decorations.value(guard.surface->client()->client()) : 0},
        {"hasSeatFocus", bool(guard.surface && seat->keyboardFocus() == guard.surface)}});
    if (!decoratedEditor) return finish(QStringLiteral("independent xdg toplevel did not map and negotiate an actual server-side decoration"));
    const auto guardPid = guard.process.processId();
    // Establish ordinary widget focus through the real seat *before* starting the product.
    const auto *guardPeer = guard.surface->client()->client();
    const QPointF editPoint(80, 32);
    seat->sendMouseMoveEvent(guard.item->view(), editPoint, guard.item->mapToScene(editPoint));
    seat->sendMousePressEvent(Qt::LeftButton);
    seat->sendMouseReleaseEvent(Qt::LeftButton);
    if (!QTest::qWaitFor([&] { return guard.events.contains("editor-focus"); }, 4500) ||
        !guard.events.value("editor-focus").value("ready").toBool() || !wire.keyboardEnters.value(guardPeer))
        return finish(QStringLiteral("native keyboard enter and editor widget focus were not both acknowledged"));
    const int initialLeaves = wire.keyboardLeaves.value(guardPeer);
    result.insert("initialKeyboardEnters", wire.keyboardEnters.value(guardPeer));
    const auto key = [&](int which, const char *expected) {
        if (seat->keyboardFocus() != guard.surface || seat->keyboard()->focusClient() != guard.surface->client()) return false;
        seat->sendKeyEvent(which, true); seat->sendKeyEvent(which, false);
        return QTest::qWaitFor([&] { const auto e = guard.events.value("edit"); return e.value("text").toString() == QLatin1String(expected) &&
            e.value("hasInputFocus").toBool() && e.value("isActive").toBool() && e.value("windowIsFocus").toBool(); }, 1500);
    };
    result.insert("guardPid", guardPid);
    result.insert("guardServerDecorationConfigures", wire.decorations.value(guard.surface->client()->client()));
    if (!key(Qt::Key_A, "a")) return finish(QStringLiteral("initial focus not witnessed by actual editor input"));
    result.insert("before", guard.events.value("edit"));
    observeFocus = true;
    portal.start("portal", env);
    if (!QTest::qWaitFor([&] { return portal.events.contains("ready"); }, 5000)) return finish(QStringLiteral("production PortalWindow did not load"));
    const auto ready = portal.events.value("ready");
    result.insert("portalReady", ready);
    if (ready.value("qpa").toString() != "wayland" || ready.value("gxdeOwner").toBool(true) || ready.value("gxdeActivatable").toBool(true) ||
        ready.value("visible").toBool(true) || portal.maps || foreignRoles || focusEdges || portal.process.write("a", 1) != 1 ||
        !QTest::qWaitFor([&] { return portal.events.contains("automatic"); }, 2200)) return finish(QStringLiteral("automatic admission not reached on a hidden production window"));
    const auto automatic = portal.events.value("automatic");
    result.insert("automatic", automatic);
    const auto denied = automatic.value("status").toString();
    const bool rejected = automatic.value("boolReturn").toBool() && automatic.value("invoked").toBool() && !automatic.value("returned").toBool(true) &&
        denied.contains("wlr-layer-shell") && automatic.value("notice").toString() == denied &&
        automatic.value("automatic").toBool() && automatic.value("shows").toInt(-1) == 0 && !automatic.value("visible").toBool(true) && !automatic.value("exposed").toBool(true);
    if (!rejected || !key(Qt::Key_B, "ab")) return finish(QStringLiteral("automatic product admission did not refuse explicitly or the original editor lost input"));
    result.insert("after", guard.events.value("edit"));
    result.insert("focusTransitionsBeforeManual", focusEdges); result.insert("portalMapsBeforeManual", portal.maps);
    result.insert("focusedPidAfterRefusal", seat->keyboardFocus() ? seat->keyboardFocus()->client()->processId() : qint64(0));
    result.insert("editorKeyboardLeavesBeforeManual", wire.keyboardLeaves.value(guardPeer) - initialLeaves);
    if (focusEdges || portal.maps || foreignRoles || seat->keyboardFocus() != guard.surface ||
        wire.keyboardLeaves.value(guardPeer) != initialLeaves)
        return finish(QStringLiteral("automatic attempt mapped a toplevel or diverted native focus"));
    observeFocus = false;
    if (portal.process.write("m", 1) != 1 || !QTest::qWaitFor([&] { return portal.events.contains("manual") && portal.maps == 1 &&
        portal.surface && seat->keyboardFocus() == portal.surface && portal.item->view()->currentBuffer().hasContent(); }, 3500))
        return finish(QStringLiteral("explicit manual route could not map and focus the ordinary PortalWindow"));
    const auto manual = portal.events.value("manual");
    result.insert("manual", manual); result.insert("focusedPidAfterManual", seat->keyboardFocus()->client()->processId());
    const auto globals = wire.globals.value(portal.surface->client()->client());
    result.insert("registryDeliveredToProductQpa", globals);
    if (!globals.contains("zxdg_decoration_manager_v1") || !globals.contains("xdg_wm_base") || !globals.contains("wl_seat") ||
        globals.contains("zwlr_layer_shell_v1") || globals.contains("zwlr_foreign_toplevel_manager_v1") || globals.contains("treeland_dde_shell_manager_v1"))
        return finish(QStringLiteral("actual registry on the product connection does not match this case"));
    if (!manual.value("boolReturn").toBool() || !manual.value("invoked").toBool() || !manual.value("returned").toBool() ||
        !manual.value("manual").toBool() || !manual.value("exposed").toBool() || manual.value("shows").toInt() != 1 ||
        manual.value("reasonLabel").toString() != denied || portal.process.processId() == guardPid || foreignRoles)
        return finish(QStringLiteral("manual opening did not expose the original refusal in its visible product label"));
    const QRect local(manual.value("x").toInt(), manual.value("y").toInt(), manual.value("w").toInt(), manual.value("h").toInt());
    const QRect roi = local.translated(portal.item->mapToScene(QPointF()).toPoint());
    if (!local.isValid() || !QRect(QPoint(), portal.surface->destinationSize()).contains(local) || !QRect(QPoint(), window.size()).contains(roi) ||
        roi.width() > 1000 || roi.height() > 95) return finish(QStringLiteral("refusing capture outside the owned manual label"));
    const auto prior = frames; window.update();
    if (!QTest::qWaitFor([&] { return frames > prior; }, 1000)) return finish(QStringLiteral("no new private compositor frame"));
    const auto image = window.screen()->grabWindow(window.winId(), roi.x(), roi.y(), roi.width(), roi.height()).toImage().convertToFormat(QImage::Format_RGB32);
    int lo = 255, hi = 0;
    for (int y = 0; y < image.height(); ++y) { const auto *row = reinterpret_cast<const QRgb *>(image.constScanLine(y));
        for (int x = 0; x < image.width(); ++x) { const int g = qGray(row[x]); lo = std::min(lo,g); hi = std::max(hi,g); } }
    if (image.size() != roi.size() || hi-lo < 10 || !image.save(QStringLiteral("/evidence/manual-reason.png"))) return finish(QStringLiteral("manual status label produced no usable output pixels"));
    result.insert("manualReasonCrop", "manual-reason.png");
    const bool portalClean = portal.exitCleanly(); const bool guardClean = guard.exitCleanly();
    result.insert("portalCleanExit", portalClean); result.insert("editorCleanExit", guardClean);
    return finish(portalClean && guardClean ? QString() : QStringLiteral("a native participant failed to exit cleanly"));
}
}
int main(int argc, char **argv) {
    if (!f055::isolated(false) || argc != 1) return 64;
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
    QGuiApplication app(argc, argv); app.setQuitOnLastWindowClosed(false);
    return verify();
}
