#include "AppEnvironment.h"
#include "PortalServiceFixture.h"
#include "UiImports.h"

#include <QApplication>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QDeadlineTimer>
#include <QDir>
#include <QDragEnterEvent>
#include <QDragLeaveEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QFile>
#include <QHash>
#include <QJSValue>
#include <QMimeData>
#include <QPointer>
#include <QProcess>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <xcb/xcb.h>

#include <cstdio>
#include <cstdlib>
#include <memory>
#include <unistd.h>

// W5's existing grid.cpp is a separate AUTOMOC object, compiled with
// main=gxde_f031_documents_main. Only its --documents branch is called here.
int gxde_f031_documents_main(int argc, char **argv);

namespace {
constexpr auto documentTitle = "F031 twin document";
constexpr auto documentClass = "F031Document";

template<class Predicate> bool until(Predicate predicate, int timeout = 2500)
{
    QDeadlineTimer deadline(timeout);
    while (!predicate()) {
        if (deadline.hasExpired())
            return false;
        QTest::qWait(8);
    }
    return true;
}

bool separateNamespace(const char *variable, const char *path)
{
    char value[96];
    const auto size = ::readlink(path, value, sizeof value);
    const auto parent = qgetenv(variable);
    return size > 0 && !parent.isEmpty() && parent != QByteArray(value, size);
}

bool privateDesktop()
{
    return qgetenv("XDG_CURRENT_DESKTOP") == "W5-F031" && qgetenv("DISPLAY") == ":95"
        && separateNamespace("F031_PARENT_NET", "/proc/self/ns/net")
        && separateNamespace("F031_PARENT_PID", "/proc/self/ns/pid");
}

struct XEvents {
    QList<xcb_window_t> activations;
    QList<xcb_window_t> focusIns;
    QList<xcb_window_t> iconifyRequests;
    QList<xcb_window_t> unmapped;
    QList<xcb_window_t> normalRequests;
};

// Independent observation connection, not the application's ITaskWindows.
// Client messages below only arrange our private fixture's initial conditions;
// no keyboard/pointer injection, root-property writes, or backend substitution.
class XObserver {
public:
    std::unique_ptr<xcb_connection_t, decltype(&xcb_disconnect)> connection{
        xcb_connect(nullptr, nullptr), xcb_disconnect};

    bool connected() const { return !xcb_connection_has_error(connection.get()); }
    xcb_window_t root() const
    {
        return xcb_setup_roots_iterator(xcb_get_setup(connection.get())).data->root;
    }
    xcb_atom_t atom(const QByteArray &name)
    {
        const auto found = atoms.constFind(name);
        if (found != atoms.cend())
            return *found;
        auto *reply = xcb_intern_atom_reply(connection.get(),
            xcb_intern_atom(connection.get(), false, name.size(), name.constData()), nullptr);
        const auto result = reply ? reply->atom : XCB_ATOM_NONE;
        std::free(reply);
        atoms.insert(name, result);
        return result;
    }
    bool checked(xcb_void_cookie_t cookie)
    {
        auto *error = xcb_request_check(connection.get(), cookie);
        const bool ok = !error && connected();
        std::free(error);
        return ok;
    }
    QList<uint32_t> words(xcb_window_t window, const char *name, xcb_atom_t type)
    {
        QList<uint32_t> result;
        auto *reply = xcb_get_property_reply(connection.get(),
            xcb_get_property(connection.get(), false, window, atom(name), type, 0, 1024), nullptr);
        if (reply && reply->type == type && reply->format == 32) {
            const auto *values = static_cast<const uint32_t *>(xcb_get_property_value(reply));
            for (uint32_t i = 0; i < reply->value_len; ++i)
                result.append(values[i]);
        }
        std::free(reply);
        return result;
    }
    QByteArray bytes(xcb_window_t window, const char *name, xcb_atom_t type)
    {
        QByteArray result;
        auto *reply = xcb_get_property_reply(connection.get(),
            xcb_get_property(connection.get(), false, window, atom(name), type, 0, 1024), nullptr);
        if (reply && reply->type == type && reply->format == 8)
            result = QByteArray(static_cast<const char *>(xcb_get_property_value(reply)), reply->value_len);
        std::free(reply);
        return result;
    }
    int mapState(xcb_window_t window)
    {
        auto *reply = xcb_get_window_attributes_reply(connection.get(),
            xcb_get_window_attributes(connection.get(), window), nullptr);
        const int result = reply ? reply->map_state : -1;
        std::free(reply);
        return result;
    }
    uint32_t wmState(xcb_window_t window)
    {
        return words(window, "WM_STATE", atom("WM_STATE")).value(0);
    }
    xcb_window_t inputFocus()
    {
        auto *reply = xcb_get_input_focus_reply(connection.get(), xcb_get_input_focus(connection.get()), nullptr);
        const auto result = reply ? reply->focus : XCB_WINDOW_NONE;
        std::free(reply);
        return result;
    }
    xcb_window_t activeWindow() { return words(root(), "_NET_ACTIVE_WINDOW", XCB_ATOM_WINDOW).value(0); }
    bool focused(xcb_window_t window) { return activeWindow() == window && inputFocus() == window; }
    bool visible(xcb_window_t window)
    {
        return mapState(window) == XCB_MAP_STATE_VIEWABLE && wmState(window) == 1;
    }
    bool iconic(xcb_window_t window)
    {
        return mapState(window) != XCB_MAP_STATE_VIEWABLE && wmState(window) == 3
            && words(window, "_NET_WM_STATE", XCB_ATOM_ATOM).contains(atom("_NET_WM_STATE_HIDDEN"));
    }
    bool request(xcb_window_t window, const char *name, uint32_t first, uint32_t second = 0)
    {
        xcb_client_message_event_t message{};
        message.response_type = XCB_CLIENT_MESSAGE;
        message.format = 32;
        message.window = window;
        message.type = atom(name);
        message.data.data32[0] = first;
        message.data.data32[1] = second;
        return checked(xcb_send_event_checked(connection.get(), false, root(),
            XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY | XCB_EVENT_MASK_SUBSTRUCTURE_REDIRECT,
            reinterpret_cast<const char *>(&message)));
    }
    bool watch(xcb_window_t window, uint32_t mask)
    {
        return checked(xcb_change_window_attributes_checked(connection.get(), window, XCB_CW_EVENT_MASK, &mask));
    }
    XEvents events()
    {
        (void)inputFocus(); // X-server fence on this independent connection.
        XEvents result;
        while (auto *raw = xcb_poll_for_event(connection.get())) {
            const auto type = raw->response_type & 0x7f;
            if (type == XCB_CLIENT_MESSAGE) {
                const auto *event = reinterpret_cast<xcb_client_message_event_t *>(raw);
                if (event->type == atom("_NET_ACTIVE_WINDOW"))
                    result.activations.append(event->window);
                if (event->type == atom("WM_CHANGE_STATE") && event->data.data32[0] == 3)
                    result.iconifyRequests.append(event->window);
                if (event->type == atom("WM_CHANGE_STATE") && event->data.data32[0] == 1)
                    result.normalRequests.append(event->window);
            } else if (type == XCB_FOCUS_IN) {
                const auto *event = reinterpret_cast<xcb_focus_in_event_t *>(raw);
                if (event->mode == XCB_NOTIFY_MODE_NORMAL && event->detail != XCB_NOTIFY_DETAIL_POINTER)
                    result.focusIns.append(event->event);
            } else if (type == XCB_UNMAP_NOTIFY) {
                result.unmapped.append(reinterpret_cast<xcb_unmap_notify_event_t *>(raw)->window);
            }
            std::free(raw);
        }
        return result;
    }
    QString state(xcb_window_t window)
    {
        return QStringLiteral("0x%1(map=%2,WM_STATE=%3,desktop=%4)")
            .arg(window, 0, 16).arg(mapState(window)).arg(wmState(window))
            .arg(words(window, "_NET_WM_DESKTOP", XCB_ATOM_CARDINAL).value(0));
    }
private:
    QHash<QByteArray, xcb_atom_t> atoms;
};

class Twins final : public QProcess {
public:
    xcb_window_t a = 0, b = 0;
    bool launch()
    {
        setProcessChannelMode(QProcess::ForwardedErrorChannel);
        start(QCoreApplication::applicationFilePath(), {"--documents"});
        if (!waitForReadyRead(2500))
            return false;
        const auto cells = readLine().trimmed().split(' ');
        if (cells.size() != 2)
            return false;
        a = cells[0].toUInt();
        b = cells[1].toUInt();
        return a && b && a != b;
    }
    bool command(char value)
    {
        return write(&value, 1) == 1 && waitForBytesWritten(1000)
            && (canReadLine() || waitForReadyRead(1500)) && readLine().trimmed() == "OK";
    }
    ~Twins() override
    {
        if (state() != NotRunning) {
            closeWriteChannel();
            if (!waitForFinished(1200)) {
                kill();
                waitForFinished(1200);
            }
        }
    }
};

QQuickItem *visualItem(QQuickItem *root, const QString &name)
{
    if (root->objectName() == name)
        return root;
    for (auto *child : root->childItems()) {
        if (auto *found = visualItem(child, name))
            return found;
    }
    return nullptr;
}

QQuickItem *item(QQuickWindow *window, const QString &name)
{
    return window ? visualItem(window->contentItem(), name) : nullptr;
}

QPoint center(QQuickItem *item)
{
    return item->mapToScene(item->boundingRect().center()).toPoint();
}

bool usable(QQuickItem *item)
{
    return item && item->isVisible() && item->isEnabled() && item->width() > 0 && item->height() > 0;
}

bool click(QQuickWindow *window, const QString &name)
{
    auto *control = item(window, name);
    if (!usable(control))
        return false;
    QSignalSpy clicked(control, SIGNAL(clicked()));
    if (!clicked.isValid())
        return false;
    QTest::mouseClick(window, Qt::LeftButton, Qt::NoModifier, center(control));
    return clicked.count() == 1;
}

bool visibleTextContains(QQuickItem *root, const QString &text)
{
    if (root->isVisible() && root->property("text").toString().contains(text))
        return true;
    for (auto *child : root->childItems()) {
        if (visibleTextContains(child, text))
            return true;
    }
    return false;
}

QVariantMap rowOnTile(QQuickItem *tile)
{
    const auto value = tile->property("windowInfo");
    return value.metaType() == QMetaType::fromType<QJSValue>()
        ? value.value<QJSValue>().toVariant().toMap() : value.toMap();
}

// The input boundary is QQuickWindow's normal Qt drag-event delivery. The real
// QML DropAreas decide when to begin/select/cancel; no production method or signal
// is called to manufacture a grid session. This is not an interprocess Xdnd test.
class LocalDrag final {
public:
    LocalDrag(QQuickWindow *window, const QMimeData &mime) : window(window), mime(mime) {}
    ~LocalDrag() { leave(); }
    bool enter(const QPoint &position, Qt::MouseButtons buttons = Qt::LeftButton)
    {
        QDragEnterEvent event(position, Qt::CopyAction | Qt::MoveAction, &mime, buttons, Qt::NoModifier);
        QCoreApplication::sendEvent(window, &event);
        entered = event.isAccepted();
        return entered;
    }
    bool move(const QPoint &position)
    {
        QDragMoveEvent event(position, Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
        QCoreApplication::sendEvent(window, &event);
        return event.isAccepted();
    }
    void leave()
    {
        if (window && entered) {
            QDragLeaveEvent event;
            QCoreApplication::sendEvent(window, &event);
        }
        entered = false;
    }
    struct DropResult {
        bool accepted;
        Qt::DropAction action;
        Qt::DropAction effectiveAction() const { return accepted ? action : Qt::IgnoreAction; }
    };
    DropResult drop(const QPoint &position)
    {
        QDropEvent event(position, Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
        QCoreApplication::sendEvent(window, &event);
        entered = false;
        return {event.isAccepted(), event.dropAction()};
    }
private:
    QPointer<QQuickWindow> window;
    const QMimeData &mime;
    bool entered = false;
};

void witness(const QString &action, XObserver &x, const Twins &twins, const QString &detail = {})
{
    qInfo().noquote() << "F031/Portal" << action << "A=" + x.state(twins.a) << "B=" + x.state(twins.b)
        << QStringLiteral("active=0x%1 actual-focus=0x%2").arg(x.activeWindow(), 0, 16).arg(x.inputFocus(), 0, 16)
        << detail;
}
}

class PortalGridX11Test final : public QObject {
    Q_OBJECT
    QTemporaryDir suite;
    QProcess wm;
    int caseNumber = 0;

    bool startWm(XObserver &x)
    {
        if (wm.state() == QProcess::Running)
            return true;
        QFile config(suite.filePath("openbox.xml"));
        if (!config.open(QIODevice::WriteOnly))
            return false;
        config.write("<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew>"
                     "</focus><desktops><number>2</number></desktops></openbox_config>");
        config.close();
        const auto ready = suite.filePath("wm-ready");
        wm.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        wm.start("openbox", {"--sm-disable", "--config-file", config.fileName(),
                           "--startup", "/usr/bin/touch " + ready});
        return wm.waitForStarted(2000) && until([&] {
            return QFile::exists(ready)
                && x.words(x.root(), "_NET_SUPPORTED", XCB_ATOM_ATOM).contains(x.atom("_NET_CLIENT_LIST_STACKING"));
        });
    }

private slots:
    void initTestCase()
    {
        QVERIFY(privateDesktop());
        QVERIFY(suite.isValid());
        const auto owner = QDBusConnection::sessionBus().interface()->isServiceRegistered("org.gxde.Portal");
        QVERIFY(owner.isValid() && !owner.value());
        QCoreApplication::setOrganizationName("GXDE-Test");
        QQuickStyle::setStyle("Fusion");
    }

    void init()
    {
        const auto path = suite.filePath(QStringLiteral("case-%1").arg(++caseNumber));
        QVERIFY(QDir().mkpath(path));
        qputenv("XDG_DATA_HOME", path.toUtf8());
        qputenv("XDG_CONFIG_HOME", path.toUtf8());
        QCoreApplication::setApplicationName(QStringLiteral("portal-grid-%1").arg(caseNumber));
    }

    void noWindowManagerIsExplicitlyUnavailable()
    {
        XObserver x;
        QVERIFY(x.connected());
        QVERIFY(x.words(x.root(), "_NET_SUPPORTED", XCB_ATOM_ATOM).isEmpty());
        Twins twins;
        QVERIFY(twins.launch());
        QVERIFY(until([&] {
            return x.mapState(twins.a) == XCB_MAP_STATE_VIEWABLE && x.mapState(twins.b) == XCB_MAP_STATE_VIEWABLE;
        }));
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *portal = app.qml.rootObjects().first()->findChild<QQuickWindow *>("portalWindow");
        QVERIFY(portal);
        app.activate("portal");
        QVERIFY(QTest::qWaitForWindowExposed(portal));
        QVERIFY(!app.platform.available());
        QVERIFY(!app.platform.status().isEmpty());
        QVERIFY(app.platform.windows().isEmpty());
        QVERIFY(!app.platform.property("gridActive").toBool());
        QVERIFY(visibleTextContains(portal->contentItem(), app.platform.status()));

        auto *gate = item(portal, "deskGridEntry");
        QVERIFY(gate && gate->isVisible() && gate->width() > 0 && gate->height() > 0);
        QMimeData mime;
        mime.setText("must not become a stale grid row or a staged item");
        LocalDrag drag(portal, mime);
        drag.enter(center(gate)); // An unsupported gate may reject the drag itself.
        QVERIFY(!app.platform.property("gridActive").toBool());
        QVERIFY(app.platform.windows().isEmpty());
        QVERIFY(!app.platform.available());
        const auto status = app.platform.property("gridStatus").toString();
        QVERIFY(visibleTextContains(portal->contentItem(), status.isEmpty() ? app.platform.status() : status));
        QCOMPARE(x.mapState(twins.a), int(XCB_MAP_STATE_VIEWABLE));
        QCOMPARE(x.mapState(twins.b), int(XCB_MAP_STATE_VIEWABLE));
        QVERIFY(app.desk.items().isEmpty());
        witness("no-WM", x, twins, "unavailable; rows=0; " + app.platform.status());
    }

    void productionPortal_data()
    {
        QTest::addColumn<QString>("action");
        QTest::addColumn<bool>("activeHost");
        for (const char *action : {"select-dwell", "select-click", "cancel-button", "leave-grid", "leave-window",
                                  "drop-gate", "drop-tile", "escape", "hide", "close", "destroy",
                                  "previously-minimized", "other-workspace", "reused-XID"}) {
            const auto choice = QString::fromLatin1(action);
            QTest::newRow(action) << choice << false; // The real shell's transient Portal.
            QTest::addRow("top-level-%s", action) << choice << true;
        }
    }

    void productionPortal()
    {
        QFETCH(QString, action);
        QFETCH(bool, activeHost);
        XObserver x;
        QVERIFY(x.connected());
        QVERIFY(startWm(x));
        Twins twins;
        QVERIFY(twins.launch());
        QVERIFY(until([&] { return x.visible(twins.a) && x.visible(twins.b); }));
        QCOMPARE(x.bytes(twins.a, "_NET_WM_NAME", x.atom("UTF8_STRING")), QByteArray(documentTitle));
        QCOMPARE(x.bytes(twins.b, "_NET_WM_NAME", x.atom("UTF8_STRING")), QByteArray(documentTitle));
        const auto nativeClass = x.bytes(twins.a, "WM_CLASS", XCB_ATOM_STRING);
        QVERIFY(nativeClass.contains(documentClass));
        QCOMPARE(x.bytes(twins.b, "WM_CLASS", XCB_ATOM_STRING), nativeClass);
        QVERIFY(x.watch(x.root(), XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY));
        QVERIFY(x.watch(twins.a, XCB_EVENT_MASK_FOCUS_CHANGE | XCB_EVENT_MASK_STRUCTURE_NOTIFY));
        QVERIFY(x.watch(twins.b, XCB_EVENT_MASK_FOCUS_CHANGE | XCB_EVENT_MASK_STRUCTURE_NOTIFY));
        (void)x.events();

        auto host = createShellHost();
        AppEnvironment app(*host); // Its production PlatformBridge owns the one real W5 backend/session.
        QQuickWindow *portal = nullptr;
        if (activeHost) {
            // A distinct, independently managed top-level chooser. Load the same complete
            // Portal component and handlers; do not alter the production shell's window.
            app.qml.setInitialProperties({{"store", QVariant::fromValue(&app.desk)},
                {"platform", QVariant::fromValue(&app.platform)}, {"extensions", QVariant::fromValue(&app.extensions)},
                {"preferredManualSize", QSize(900, 680)},
                {"flags", QVariant::fromValue(Qt::WindowFlags(Qt::Window | Qt::WindowStaysOnTopHint))}});
            app.qml.loadFromModule("Gxde.Desktop", "PortalWindow");
            portal = qobject_cast<QQuickWindow *>(app.qml.rootObjects().value(0));
        } else {
            QVERIFY(app.load());
            portal = app.qml.rootObjects().first()->findChild<QQuickWindow *>("portalWindow");
        }
        QVERIFY(portal);
        QVERIFY(app.platform.property("gridRequiresDrag").toBool());
        QVERIFY(!app.platform.property("gridActive").toBool());
        QVERIFY(app.platform.windows().isEmpty());
        QVERIFY(x.visible(twins.a) && x.visible(twins.b));
        if (activeHost) {
            app.platform.refreshWindows();
            portal->show();
        } else {
            app.activate("portal");
        }
        QVERIFY(QTest::qWaitForWindowExposed(portal));
        const auto chooser = static_cast<xcb_window_t>(portal->winId());
        QVERIFY(until([&] { return x.visible(chooser) && x.words(x.root(), "_NET_CLIENT_LIST_STACKING", XCB_ATOM_WINDOW).contains(chooser); }));
        const auto owner = x.words(chooser, "WM_TRANSIENT_FOR", XCB_ATOM_WINDOW).value(0);
        const auto types = x.words(chooser, "_NET_WM_WINDOW_TYPE", XCB_ATOM_ATOM);
        if (activeHost) {
            QVERIFY(!portal->parent() && !portal->transientParent());
            QCOMPARE(owner, 0u);
            QVERIFY(types.contains(x.atom("_NET_WM_WINDOW_TYPE_NORMAL")));
            QVERIFY(!types.contains(x.atom("_NET_WM_WINDOW_TYPE_UTILITY")));
        } else {
            QVERIFY(owner != XCB_WINDOW_NONE);
            QVERIFY(types.contains(x.atom("_NET_WM_WINDOW_TYPE_UTILITY")));
        }
        QVERIFY(app.platform.available());
        auto *gate = item(portal, "deskGridEntry");
        QVERIFY(until([&] { return usable(gate); }));
        QVERIFY(usable(item(portal, "deskGridRefresh")));

        if (action == "select-dwell") {
            QTest::mouseMove(portal, center(gate));
            QTest::qWait(550); // Longer than the production dwell; ordinary hover is not admission.
            QVERIFY(click(portal, "deskGridRefresh"));
            QVERIFY(!app.platform.property("gridActive").toBool());
            QVERIFY(app.platform.windows().isEmpty());
            QVERIFY(x.visible(twins.a) && x.visible(twins.b));
            const auto passive = x.events();
            QVERIFY(!passive.iconifyRequests.contains(twins.a) && !passive.iconifyRequests.contains(twins.b));
            QVERIFY(!passive.unmapped.contains(twins.a) && !passive.unmapped.contains(twins.b));
            witness("open/plain-hover/refresh", x, twins, "no iconify or unmap; rows=0");
        }

        QTemporaryDir portalHome;
        QVERIFY(portalHome.isValid());
        PortalTestSession service(portalHome.path()); service.bind(app.desk);
        const auto staged = PortalTest::stage(app.desk, {
            QVariantMap{{"name", "drag source"}, {"text", "held payload stays in staging\n"}},
            QVariantMap{{"name", "unrelated control"}, {"text", "control item must remain byte-for-byte unchanged"}}});
        QCOMPARE(staged.size(), 2);
        QVERIFY(app.desk.setPinned(staged.back(), true));
        QTRY_VERIFY(app.desk.item(staged.back()).value("pinned").toBool());
        QVERIFY(PortalTest::idle(app.desk));
        QFile manifest(service.serviceManifest());
        QVERIFY(manifest.open(QIODevice::ReadOnly));
        const auto committedBefore = manifest.readAll();
        QVERIFY(!committedBefore.isEmpty());
        manifest.close();
        const auto itemsBefore = app.desk.items();
        QSignalSpy changes(&app.desk, &DeskStore::itemsChanged);
        QSignalSpy drafts(&app.desk, &DeskStore::askRequested);
        std::unique_ptr<QMimeData> mime(app.desk.createMimeData(staged.front()));
        QVERIFY(mime);
        const auto payloadBefore = mime->text();
        QCOMPARE(payloadBefore, QStringLiteral("held payload stays in staging\n"));
        const auto formatsBefore = mime->formats();
        QCOMPARE(mime->data("text/plain"), payloadBefore.toUtf8());

        const bool preMinimized = action == "previously-minimized";
        const bool offWorkspace = action == "other-workspace";
        if (preMinimized) {
            QVERIFY(x.request(twins.b, "WM_CHANGE_STATE", 3));
            QVERIFY(until([&] { return x.iconic(twins.b); }));
        } else if (offWorkspace) {
            QVERIFY(x.request(twins.b, "_NET_WM_DESKTOP", 1, 2));
            QVERIFY(until([&] {
                return x.words(twins.b, "_NET_WM_DESKTOP", XCB_ATOM_CARDINAL).value(0) == 1
                    && x.mapState(twins.b) != XCB_MAP_STATE_VIEWABLE;
            }));
        }
        const auto excludedWmState = offWorkspace ? x.wmState(twins.b) : 0u;
        QVERIFY(x.request(twins.a, "_NET_ACTIVE_WINDOW", 2));
        QVERIFY(until([&] { return x.focused(twins.a); }));
        (void)x.events();

        LocalDrag drag(portal, *mime);
        QVERIFY(drag.enter(center(gate))); // Explicit held drag, not beginWindowGrid()/grid.begin().
        QVERIFY(until([&] { return app.platform.property("gridActive").toBool(); }));
        QVERIFY(!app.platform.property("gridBusy").toBool());
        if (activeHost) {
            QVERIFY(until([&] { return x.iconic(twins.a) && (offWorkspace || x.iconic(twins.b)); }));
        } else {
            QVERIFY(x.focused(twins.a) && x.visible(twins.a));
            if (preMinimized) QVERIFY(x.iconic(twins.b));
            else if (offWorkspace) QCOMPARE(x.wmState(twins.b), excludedWmState);
            else QVERIFY(x.visible(twins.b));
        }
        QVERIFY(x.visible(chooser));
        const auto admission = x.events();
        const bool admitB = !preMinimized && !offWorkspace;
        QCOMPARE(admission.iconifyRequests.count(twins.a), activeHost ? 1 : 0);
        QCOMPARE(admission.iconifyRequests.count(twins.b), activeHost && admitB ? 1 : 0);
        QCOMPARE(admission.iconifyRequests.size(), activeHost ? 1 + int(admitB) : 0);
        QCOMPARE(admission.unmapped.contains(twins.a), activeHost);
        QCOMPARE(admission.unmapped.contains(twins.b), activeHost && admitB);
        QVERIFY(admission.activations.isEmpty());
        const auto snapshot = app.platform.windows();
        QCOMPARE(snapshot.size(), preMinimized || offWorkspace ? 1 : 2);
        QString idA, idB, sessionKey;
        QVariantMap rowA, rowB;
        for (const auto &value : snapshot) {
            const auto row = value.toMap();
            QCOMPARE(row.value("title").toString(), QString::fromLatin1(documentTitle));
            QCOMPARE(row.value("appId").toString(), QString::fromLatin1(documentClass));
            QVERIFY(!row.value("minimized").toBool());
            QVERIFY(!row.value("id").toString().isEmpty());
            QVERIFY(!row.value("sessionKey").toString().isEmpty());
            if (sessionKey.isEmpty())
                sessionKey = row.value("sessionKey").toString();
            QCOMPARE(row.value("sessionKey").toString(), sessionKey);
            // A was independently proven to own both EWMH and actual keyboard focus
            // immediately before admission. Never decode opaque IDs or choose by title.
            if (row.value("active").toBool()) {
                QVERIFY(idA.isEmpty());
                idA = row.value("id").toString();
                rowA = row;
            } else {
                QVERIFY(idB.isEmpty());
                idB = row.value("id").toString();
                rowB = row;
            }
        }
        QVERIFY(!idA.isEmpty());
        if (!preMinimized && !offWorkspace)
            QVERIFY(!idB.isEmpty() && idA != idB);
        QPointer<QQuickItem> tileA, tileB;
        const auto tilesReady = [&] {
            tileA = item(portal, "deskGridTile_" + idA);
            tileB = idB.isEmpty() ? nullptr : item(portal, "deskGridTile_" + idB);
            return usable(tileA) && (idB.isEmpty() || usable(tileB));
        };
        QVERIFY(until(tilesReady));
        QCOMPARE(rowOnTile(tileA), rowA);
        if (tileB)
            QCOMPARE(rowOnTile(tileB), rowB);
        const auto gatePosition = center(gate);
        QVERIFY(drag.move(gatePosition + QPoint(2, 0)));
        QVERIFY(click(portal, "deskGridRefresh"));
        QCOMPARE(app.platform.windows(), snapshot); // Refresh must not replace either mode's session identities.
        QVERIFY(until(tilesReady)); // Model notification may recreate delegates, not snapshot identities.
        QCOMPARE(rowOnTile(tileA), rowA);
        if (tileB)
            QCOMPARE(rowOnTile(tileB), rowB);
        auto *grid = item(portal, "deskWindowGrid");
        QVERIFY(usable(grid));
        QVERIFY(app.platform.property("gridActive").toBool());
        if (action == "select-dwell") {
            QTest::qWait(grid->property("hoverDelay").toInt() + 80);
            QVERIFY(app.platform.property("gridActive").toBool());
            if (activeHost) QVERIFY(x.iconic(twins.a) && x.iconic(twins.b));
            else QVERIFY(x.visible(twins.a) && x.visible(twins.b));
            QCOMPARE(app.platform.windows(), snapshot); // Layout under an unmoved gate pointer cannot select a tile.
            QVERIFY(until(tilesReady));
        }
        witness(action + "/held-drag", x, twins,
            QStringLiteral("chooser=0x%1 transientFor=0x%2 iconifyRequests=%3 session=%4 rowA=%5 rowB=%6; refresh preserved snapshot")
                .arg(chooser, 0, 16).arg(owner, 0, 16).arg(admission.iconifyRequests.size()).arg(sessionKey, idA, idB));
        const auto held = x.events();
        QVERIFY(held.iconifyRequests.isEmpty() && held.normalRequests.isEmpty() && held.activations.isEmpty());
        const bool chooserKeepsFocus = !activeHost && (action == "escape" || action == "cancel-button");
        if (chooserKeepsFocus && action == "cancel-button") {
            // A passive cancellation must not restore A over the user's subsequent focus.
            QVERIFY(x.request(chooser, "_NET_ACTIVE_WINDOW", 2));
            QVERIFY(until([&] { return x.focused(chooser); }));
            (void)x.events();
        }

        const bool selected = action == "select-dwell" || action == "select-click";
        if (selected) {
            QSignalSpy activation(grid, SIGNAL(activated(QString)));
            if (action == "select-dwell") {
                // Traverse the first twin without dwelling, then deliberately choose B.
                QVERIFY(drag.move(center(tileA)));
                QVERIFY(app.platform.property("gridActive").toBool());
                QCOMPARE(app.platform.windows(), snapshot);
                QVERIFY(drag.move(center(tileB)));
            } else {
                QVERIFY(click(portal, "deskGridTile_" + idB));
            }
            QVERIFY(until([&] { return activation.count() == 1; }));
            QCOMPARE(activation.first().first().toString(), idB);
            QVERIFY(until([&] { return !portal->isVisible(); }));
        } else if (action == "leave-grid") {
            auto *outside = item(portal, "deskAddText");
            QVERIFY(usable(outside));
            drag.move(center(outside));
        } else if (action == "leave-window") {
            drag.leave();
        } else if (action == "drop-gate" || action == "drop-tile") {
            const auto position = action == "drop-tile" ? center(tileB) : gatePosition;
            QVERIFY(drag.move(position));
            const auto result = drag.drop(position); // Release before dwell, never delivery to the navigation grid.
            QVERIFY(!result.accepted);
            QCOMPARE(result.effectiveAction(), Qt::IgnoreAction);
        } else if (action == "escape") {
            portal->requestActivate();
            QVERIFY(until([&] { return x.focused(static_cast<xcb_window_t>(portal->winId())); }));
            (void)x.events();
            QTest::keyClick(portal, Qt::Key_Escape);
        } else if (action == "hide") {
            portal->hide();
        } else if (action == "close") {
            portal->close();
        } else if (action == "destroy") {
            QPointer<QQuickWindow> lifetime = portal;
            delete portal; // Destroy the actual QML Portal while AppEnvironment/PlatformBridge still live.
            portal = nullptr;
            QVERIFY(lifetime.isNull());
        } else if (action == "reused-XID") {
            QVERIFY(twins.command('C'));
            QVERIFY(until([&] {
                return x.mapState(twins.b) == -1
                    && !x.words(x.root(), "_NET_CLIENT_LIST", XCB_ATOM_WINDOW).contains(twins.b);
            }));
            QVERIFY(twins.command('R')); // W5 fixture recreates B with exactly the same XID, title, class and PID.
            QVERIFY(until([&] { return x.visible(twins.b); }));
            QCOMPARE(x.bytes(twins.b, "_NET_WM_NAME", x.atom("UTF8_STRING")), QByteArray(documentTitle));
            QCOMPARE(x.bytes(twins.b, "WM_CLASS", XCB_ATOM_STRING), nativeClass);
            QVERIFY(x.watch(twins.b, XCB_EVENT_MASK_FOCUS_CHANGE | XCB_EVENT_MASK_STRUCTURE_NOTIFY));
            QVERIFY(x.request(twins.b, "WM_CHANGE_STATE", 3));
            QVERIFY(until([&] { return x.iconic(twins.b); }));
            QVERIFY(click(portal, "deskGridRefresh"));
            QCOMPARE(app.platform.windows(), snapshot);
            QVERIFY(until(tilesReady));
            QCOMPARE(rowOnTile(tileB), rowB);
            if (!activeHost) {
                // Remapping B is a fixture action and may focus it. Measure the stale
                // click and cancellation from a known, visible A without touching B again.
                QVERIFY(x.request(twins.a, "_NET_ACTIVE_WINDOW", 2));
                QVERIFY(until([&] { return x.focused(twins.a); }));
            }
            (void)x.events();
            QSignalSpy failed(grid, SIGNAL(activationFailed()));
            QVERIFY(click(portal, "deskGridTile_" + idB));
            QVERIFY(until([&] { return failed.count() == 1; }));
            QVERIFY(portal->isVisible());
            QVERIFY(app.platform.property("gridActive").toBool());
            QVERIFY(!app.platform.property("gridStatus").toString().isEmpty());
            QVERIFY(!portal->property("noticeText").toString().isEmpty());
            const auto remaining = app.platform.windows();
            QCOMPARE(remaining.size(), 1);
            QCOMPARE(remaining.constFirst().toMap(), rowA); // Retire only B; never substitute its same-XID successor.
            if (activeHost) QVERIFY(x.iconic(twins.a) && x.iconic(twins.b));
            else QVERIFY(x.visible(twins.a) && x.iconic(twins.b));
            const auto rejected = x.events();
            QVERIFY(rejected.activations.isEmpty());
            QVERIFY(rejected.iconifyRequests.isEmpty() && rejected.normalRequests.isEmpty());
            QVERIFY(!rejected.focusIns.contains(twins.a) && !rejected.focusIns.contains(twins.b));
            witness("reused-XID/stale-tile", x, twins, "old row=" + idB + "; failed visibly; no activation; replacement untouched");
            QVERIFY(click(portal, "deskGridCancel"));
        } else {
            QVERIFY(click(portal, "deskGridCancel"));
        }

        QVERIFY(until([&] { return !app.platform.property("gridActive").toBool(); }));
        QVERIFY(app.platform.windows().isEmpty());
        const auto target = selected ? twins.b : chooserKeepsFocus ? chooser : twins.a;
        QVERIFY(until([&] { return x.visible(twins.a) && x.focused(target); }));
        if (preMinimized || action == "reused-XID") {
            QVERIFY(x.iconic(twins.b));
        } else if (offWorkspace) {
            QCOMPARE(x.words(twins.b, "_NET_WM_DESKTOP", XCB_ATOM_CARDINAL).value(0), 1u);
            QCOMPARE(x.wmState(twins.b), excludedWmState); // Off-workspace is not permission to iconify it.
            QCOMPARE(x.words(x.root(), "_NET_CURRENT_DESKTOP", XCB_ATOM_CARDINAL).value(0), 0u);
            QVERIFY(x.mapState(twins.b) != XCB_MAP_STATE_VIEWABLE);
        } else {
            QVERIFY(until([&] { return x.visible(twins.b); }));
        }
        const auto restored = x.events();
        QVERIFY(restored.iconifyRequests.isEmpty());
        QCOMPARE(restored.normalRequests.count(twins.a), activeHost ? 1 : 0);
        const bool restoreB = activeHost && admitB && action != "reused-XID";
        QCOMPARE(restored.normalRequests.count(twins.b), restoreB ? 1 : 0);
        QCOMPARE(restored.normalRequests.size(), activeHost ? 1 + int(restoreB) : 0);
        if (activeHost || selected) {
            QCOMPARE(restored.activations, QList<xcb_window_t>{target});
            QVERIFY(restored.focusIns.contains(target));
        } else {
            QVERIFY(restored.activations.isEmpty());
            QVERIFY(!restored.focusIns.contains(twins.a) && !restored.focusIns.contains(twins.b));
        }
        const auto peer = selected ? twins.a : twins.b;
        QVERIFY2(!restored.focusIns.contains(peer), "The unchosen peer must not receive keyboard focus");
        QCOMPARE(app.desk.items(), itemsBefore);
        QCOMPARE(changes.count(), 0);
        QCOMPARE(drafts.count(), 0);
        QCOMPARE(mime->text(), payloadBefore);
        QCOMPARE(mime->formats(), formatsBefore);
        QCOMPARE(mime->data("text/plain"), payloadBefore.toUtf8());
        QVERIFY(manifest.open(QIODevice::ReadOnly));
        QCOMPARE(manifest.readAll(), committedBefore);
        witness(action + "/finished", x, twins,
            QStringLiteral("target=0x%1 activations=%2 restores=%3; no peer focus; rows=0; service manifest, UI and MIME unchanged%4")
                .arg(target, 0, 16).arg(restored.activations.size()).arg(restored.normalRequests.size())
                .arg(action.startsWith("drop-") ? "; drop=Ignore" : ""));
    }

    void cleanupTestCase()
    {
        if (wm.state() != QProcess::NotRunning) {
            wm.terminate();
            if (!wm.waitForFinished(1000)) {
                wm.kill();
                wm.waitForFinished(1000);
            }
        }
    }
};

int main(int argc, char **argv)
{
    if (!privateDesktop()) {
        std::fprintf(stderr, "Run via the portalgrid_x11 private X11 CTest launcher.\n");
        return 2;
    }
    if (argc == 2 && QByteArray(argv[1]) == "--documents")
        return gxde_f031_documents_main(argc, argv);
    qputenv("QT_QUICK_BACKEND", "software");
    QApplication application(argc, argv);
    QApplication::setQuitOnLastWindowClosed(false);
    PortalGridX11Test test;
    return QTest::qExec(&test, argc, argv);
}

#include "tst_portalgrid_x11.moc"
