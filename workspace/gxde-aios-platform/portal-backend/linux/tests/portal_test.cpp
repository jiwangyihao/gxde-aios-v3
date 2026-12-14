#include <gxde_platform/portal.h>
#include <gxde_portal/foreground_fullscreen.h>
#include <gxde_portal/native_window_grid.h>
#include <gxde_portal/window_grid_session.h>

#include <QCoreApplication>
#include <QDBusConnection>
#include <QDBusConnectionInterface>
#include <QDBusContext>
#include <QDBusMessage>
#include <QDBusReply>
#include <QDBusServiceWatcher>
#include <QGuiApplication>
#include <QProcess>
#include <QSet>
#include <QSignalSpy>
#include <QSocketNotifier>
#include <QTest>
#include <QVariantMap>
#include <xcb/xcb.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>

using namespace gxde::platform;

class FakePortal final : public QObject, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.gxde.Portal")
public Q_SLOTS:
    bool BeginPortal(int x, int y, int width, int height)
    {
        ++begins_;
        geometry_ = QRect(x, y, width, height);
        if (decision_ == 2) {
            sendErrorReply(QDBusError::AccessDenied, QStringLiteral("isolated consent denial"));
            return false;
        }
        if (decision_ == 3) {
            setDelayedReply(true);
            return false;
        }
        if (decision_ == 4) {
            sendErrorReply(QDBusError::UnknownMethod, QStringLiteral("This test service does not implement BeginPortal"));
            return false;
        }
        if (decision_ == 5) {
            setDelayedReply(true);
            connection().send(message().createReply(QVariantList{QStringLiteral("not-a-grant")}));
            return false;
        }
        if (decision_ == 6) {
            connection().unregisterService(QStringLiteral("org.gxde.Portal"));
            return true;
        }
        return decision_ == 0;
    }
    void CancelPortal() { ++cancels_; }
    void SetDecision(int decision) { decision_ = decision; }
    bool CycleOwner()
    {
        auto bus = connection();
        return bus.unregisterService(QStringLiteral("org.gxde.Portal"))
                && bus.registerService(QStringLiteral("org.gxde.Portal"));
    }
    QVariantMap Snapshot() const
    {
        return {{QStringLiteral("begins"), begins_}, {QStringLiteral("cancels"), cancels_},
                {QStringLiteral("x"), geometry_.x()}, {QStringLiteral("y"), geometry_.y()},
                {QStringLiteral("width"), geometry_.width()}, {QStringLiteral("height"), geometry_.height()}};
    }
    void EmitStart(const QString &mimeTypes) { Q_EMIT DragStarted(mimeTypes); }
    void EmitEnd() { Q_EMIT DragEnded(); }
    void EmitDrop(const QString &id, bool accepted) { Q_EMIT PortalDropped(id, accepted); }
    void EmitClosed() { Q_EMIT PortalClosed(); }
    void EmitFullscreen(bool fullscreen) { Q_EMIT FullscreenChanged(fullscreen); }
Q_SIGNALS:
    void DragStarted(const QString &mimeTypes);
    void DragEnded();
    void PortalDropped(const QString &id, bool accepted);
    void PortalClosed();
    void FullscreenChanged(bool fullscreen);
private:
    int begins_ = 0;
    int cancels_ = 0;
    int decision_ = 0;
    QRect geometry_;
};

class ServiceProcess final {
public:
    bool start()
    {
        process_.setProgram(QCoreApplication::applicationFilePath());
        process_.setArguments({QStringLiteral("--fake-portal")});
        process_.start();
        return process_.waitForStarted(2000) && process_.waitForReadyRead(2000)
                && process_.readLine().trimmed() == QByteArrayLiteral("READY");
    }
    ~ServiceProcess() { stop(); }
    void stop()
    {
        if (process_.state() != QProcess::NotRunning) {
            process_.terminate();
            if (!process_.waitForFinished(2000)) {
                process_.kill();
                process_.waitForFinished(2000);
            }
        }
    }
    static QDBusMessage call(const QString &method, const QVariantList &arguments = {})
    {
        auto request = QDBusMessage::createMethodCall(QStringLiteral("org.gxde.Portal"),
                QStringLiteral("/org/gxde/Portal"), QStringLiteral("org.gxde.Portal"), method);
        request.setArguments(arguments);
        return QDBusConnection::sessionBus().call(request, QDBus::Block, 1000);
    }
    static QVariantMap snapshot()
    {
        const QDBusReply<QVariantMap> result(call(QStringLiteral("Snapshot")));
        return result.isValid() ? result.value() : QVariantMap{};
    }
private:
    QProcess process_;
};

// A small, real X11 WM fixture. It only exists in the private Xvfb display,
// publishes EWMH properties and applies the native requests to test windows.
class XServer final : public QObject {
public:
    XServer()
    {
        int screen = 0;
        connection_ = xcb_connect(nullptr, &screen);
        if (xcb_connection_has_error(connection_))
            return;
        auto it = xcb_setup_roots_iterator(xcb_get_setup(connection_));
        while (screen-- && it.rem)
            xcb_screen_next(&it);
        if (!it.rem)
            return;
        root_ = it.data->root;
        notifier_ = std::make_unique<QSocketNotifier>(xcb_get_file_descriptor(connection_), QSocketNotifier::Read);
        connect(notifier_.get(), &QSocketNotifier::activated, this, [this] { pump(); });
    }
    ~XServer() override
    {
        notifier_.reset();
        if (wm_) {
            for (const auto *name : {"_NET_SUPPORTING_WM_CHECK", "_NET_SUPPORTED", "_NET_CLIENT_LIST", "_NET_ACTIVE_WINDOW"})
                xcb_delete_property(connection_, root_, atom(name));
        }
        for (auto window : owned_)
            xcb_destroy_window(connection_, window);
        sync();
        xcb_disconnect(connection_);
    }
    bool valid() const { return root_ && !xcb_connection_has_error(connection_); }
    xcb_connection_t *connection() const { return connection_; }
    xcb_window_t root() const { return root_; }
    xcb_atom_t atom(const char *name)
    {
        auto *value = xcb_intern_atom_reply(connection_,
                xcb_intern_atom(connection_, false, uint16_t(std::strlen(name)), name), nullptr);
        const xcb_atom_t result = value ? value->atom : xcb_atom_t(XCB_NONE);
        std::free(value);
        return result;
    }
    void words(xcb_window_t window, xcb_atom_t name, xcb_atom_t type, const QList<uint32_t> &values)
    {
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window, name, type, 32,
                            uint32_t(values.size()), values.constData());
        xcb_flush(connection_);
    }
    void text(xcb_window_t window, const char *name, xcb_atom_t type, const QByteArray &value)
    {
        xcb_change_property(connection_, XCB_PROP_MODE_REPLACE, window, atom(name), type, 8,
                            uint32_t(value.size()), value.constData());
        xcb_flush(connection_);
    }
    xcb_window_t createWindow(const QString &title = QStringLiteral("Fixture"))
    {
        const auto window = xcb_generate_id(connection_);
        xcb_create_window(connection_, XCB_COPY_FROM_PARENT, window, root_, 20, 20, 160, 90, 0,
                          XCB_WINDOW_CLASS_INPUT_OUTPUT, XCB_COPY_FROM_PARENT, 0, nullptr);
        owned_.insert(window);
        text(window, "_NET_WM_NAME", atom("UTF8_STRING"), title.toUtf8());
        text(window, "WM_CLASS", XCB_ATOM_STRING, QByteArray("fixture\0FixtureApp\0", 19));
        words(window, atom("WM_STATE"), atom("WM_STATE"), {1, XCB_NONE});
        xcb_map_window(connection_, window);
        sync();
        return window;
    }
    void destroyWindow(xcb_window_t window)
    {
        owned_.remove(window);
        xcb_destroy_window(connection_, window);
        sync();
    }
    bool enableWm()
    {
        const uint32_t events = XCB_EVENT_MASK_SUBSTRUCTURE_REDIRECT | XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY
                                | XCB_EVENT_MASK_PROPERTY_CHANGE;
        auto *error = xcb_request_check(connection_,
                xcb_change_window_attributes_checked(connection_, root_, XCB_CW_EVENT_MASK, &events));
        if (error) {
            std::free(error);
            return false;
        }
        wm_ = createWindow(QStringLiteral("Isolated WM check"));
        words(root_, atom("_NET_SUPPORTING_WM_CHECK"), XCB_ATOM_WINDOW, {wm_});
        words(wm_, atom("_NET_SUPPORTING_WM_CHECK"), XCB_ATOM_WINDOW, {wm_});
        words(root_, atom("_NET_SUPPORTED"), XCB_ATOM_ATOM,
              {atom("_NET_CLIENT_LIST"), atom("_NET_ACTIVE_WINDOW"), atom("_NET_WM_STATE"), atom("_NET_WM_STATE_HIDDEN")});
        clients({});
        sync();
        return true;
    }
    void clients(const QList<uint32_t> &windows)
    {
        words(root_, atom("_NET_CLIENT_LIST"), XCB_ATOM_WINDOW, windows);
    }
    void focus(xcb_window_t window)
    {
        xcb_set_input_focus(connection_, XCB_INPUT_FOCUS_POINTER_ROOT, window, XCB_CURRENT_TIME);
        if (wm_)
            words(root_, atom("_NET_ACTIVE_WINDOW"), XCB_ATOM_WINDOW, {window});
        sync();
    }
    xcb_window_t focus() const
    {
        auto *value = xcb_get_input_focus_reply(connection_, xcb_get_input_focus(connection_), nullptr);
        const auto result = value ? value->focus : xcb_window_t(XCB_NONE);
        std::free(value);
        return result;
    }
    void selection(xcb_window_t owner)
    {
        xcb_set_selection_owner(connection_, owner, atom("XdndSelection"), XCB_CURRENT_TIME);
        sync();
    }
    void sync() const
    {
        std::free(xcb_get_input_focus_reply(connection_, xcb_get_input_focus(connection_), nullptr));
    }
    void pump()
    {
        while (auto *event = xcb_poll_for_event(connection_)) {
            const auto type = event->response_type & 0x7f;
            if (type == XCB_CLIENT_MESSAGE) {
                const auto *message = reinterpret_cast<xcb_client_message_event_t *>(event);
                if (message->type == atom("_NET_ACTIVE_WINDOW")) {
                    ++activationRequests;
                    lastSource = message->data.data32[0];
                    xcb_map_window(connection_, message->window);
                    focus(message->window);
                } else if (message->type == atom("WM_CHANGE_STATE") && message->data.data32[0] == 3) {
                    ++minimizeRequests;
                    words(message->window, atom("_NET_WM_STATE"), XCB_ATOM_ATOM, {atom("_NET_WM_STATE_HIDDEN")});
                    words(message->window, atom("WM_STATE"), atom("WM_STATE"), {3, XCB_NONE});
                    xcb_unmap_window(connection_, message->window);
                }
            } else if (type == XCB_MAP_REQUEST) {
                const auto *request = reinterpret_cast<xcb_map_request_event_t *>(event);
                words(request->window, atom("_NET_WM_STATE"), XCB_ATOM_ATOM, {});
                words(request->window, atom("WM_STATE"), atom("WM_STATE"), {1, XCB_NONE});
                xcb_map_window(connection_, request->window);
            }
            std::free(event);
        }
        xcb_flush(connection_);
    }
    int activationRequests = 0;
    int minimizeRequests = 0;
    uint32_t lastSource = 0;
private:
    xcb_connection_t *connection_ = nullptr;
    xcb_window_t root_ = XCB_NONE;
    xcb_window_t wm_ = XCB_NONE;
    QSet<xcb_window_t> owned_;
    std::unique_ptr<QSocketNotifier> notifier_;
};

class PortalTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void initTestCase()
    {
        // Refuse accidental execution against the developer's desktop/session.
        QCOMPARE(qEnvironmentVariable("XDG_CURRENT_DESKTOP"), QStringLiteral("GXDE-W5-TEST"));
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("xcb"));
        QVERIFY(QDBusConnection::sessionBus().isConnected());
        QVERIFY(!QDBusConnection::sessionBus().interface()->isServiceRegistered(QStringLiteral("org.gxde.Portal")).value());
    }

    void selectionLifecycleAndMimeMetadata()
    {
        XServer server;
        QVERIFY(server.valid());
        auto watcher = createDragWatcher();
        QSignalSpy starts(watcher.get(), &IDragWatcher::dragStarted);
        QSignalSpy ends(watcher.get(), &IDragWatcher::dragEnded);
        QVERIFY(watcher->start());
        const auto source = server.createWindow();
        server.words(source, server.atom("XdndTypeList"), XCB_ATOM_ATOM,
                     {server.atom("text/plain"), server.atom("text/uri-list")});
        server.selection(source);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 1, 1000);
        QCOMPARE(starts.front().front().toStringList(), QStringList({QStringLiteral("text/plain"), QStringLiteral("text/uri-list")}));
        server.selection(XCB_NONE);
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 1, 1000);
        server.selection(source);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 2, 1000);
        server.destroyWindow(source);
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 2, 1000);
        watcher->stop();
        const auto other = server.createWindow();
        server.selection(other);
        QTest::qWait(30);
        QCOMPARE(starts.count(), 2);
        QVERIFY(watcher->start());
        server.selection(XCB_NONE);
        server.selection(other);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 3, 1000);
        QVERIFY(starts.back().front().toStringList().isEmpty());
    }

    void compositorServiceSignalsAndDynamicFallback()
    {
        XServer server;
        auto watcher = createDragWatcher();
        QSignalSpy starts(watcher.get(), &IDragWatcher::dragStarted);
        QSignalSpy ends(watcher.get(), &IDragWatcher::dragEnded);
        QSignalSpy drops(watcher.get(), &IDragWatcher::dropped);
        QSignalSpy closes(watcher.get(), &IDragWatcher::portalClosed);
        QSignalSpy fullscreen(watcher.get(), &IDragWatcher::fullscreenChanged);
        QVERIFY(watcher->start());
        const auto first = server.createWindow();
        const auto second = server.createWindow();
        server.selection(first);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 1, 1000);
        ServiceProcess service;
        QVERIFY(service.start());
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 1, 1000);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitStart"), {QStringLiteral("text/plain;;image/png")}).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 2, 1000);
        QCOMPARE(starts.back().front().toStringList(), QStringList({QStringLiteral("text/plain"), QStringLiteral("image/png")}));
        server.selection(second);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitDrop"), {QStringLiteral("drop-token"), true}).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitFullscreen"), {true}).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(drops.count(), 1, 1000);
        QTRY_VERIFY_WITH_TIMEOUT(!fullscreen.isEmpty() && fullscreen.back().front().toBool(), 1000);
        QCOMPARE(drops.front().front().toString(), QStringLiteral("drop-token"));
        QVERIFY(drops.front().at(1).toBool());
        QCOMPARE(starts.count(), 2); // native selection events must be suppressed
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitEnd")).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 2, 1000);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitClosed")).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(closes.count(), 1, 1000);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitStart"), {QStringLiteral("text/uri-list")}).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 3, 1000);
        service.stop();
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 3, 1000); // owner loss completes the old lifecycle
        server.selection(first);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 4, 1000); // fallback uses real XFixes events
        server.selection(XCB_NONE);
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 4, 1000);
    }

    void overlayNeverActivatesAndRestoresHost()
    {
        XServer server;
        QVERIFY(server.enableWm());
        const auto foreground = server.createWindow();
        server.focus(foreground);
        QWindow window;
        const auto originalFlags = window.flags();
        const auto originalGeometry = window.geometry();
        QList<bool> nativeGrid;
        {
            auto overlay = createOverlayWindow(window);
            const auto observation = observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
            QVERIFY(observation);
            QCOMPARE(nativeGrid, QList<bool>({false}));
            const QRect requested(100, 80, 220, 120);
            QVERIFY(overlay->show(requested));
            QTRY_VERIFY_WITH_TIMEOUT(window.isExposed(), 1000);
            server.pump();
            QCOMPARE(window.geometry(), requested);
            QCOMPARE(server.focus(), foreground);
            QCOMPARE(server.activationRequests, 0);
            auto *attributes = xcb_get_window_attributes_reply(server.connection(),
                    xcb_get_window_attributes(server.connection(), xcb_window_t(window.winId())), nullptr);
            QVERIFY(attributes);
            const bool noWmActivation = attributes->override_redirect;
            const auto mapped = attributes->map_state;
            std::free(attributes);
            QVERIFY(noWmActivation);
            QCOMPARE(mapped, uint8_t(XCB_MAP_STATE_VIEWABLE));
            auto *hints = xcb_get_property_reply(server.connection(),
                    xcb_get_property(server.connection(), false, xcb_window_t(window.winId()),
                                     XCB_ATOM_WM_HINTS, XCB_ATOM_WM_HINTS, 0, 9), nullptr);
            QVERIFY(hints && hints->format == 32 && hints->value_len == 9);
            const auto *values = static_cast<const uint32_t *>(xcb_get_property_value(hints));
            const bool refusesFocus = (values[0] & 1) && values[1] == 0;
            std::free(hints);
            QVERIFY(refusesFocus);
            overlay->hide();
            QVERIFY(!window.isVisible());
            QCOMPARE(server.focus(), foreground);
            QVERIFY(overlay->show(QRect(130, 100, 180, 100)));
            QTRY_VERIFY_WITH_TIMEOUT(window.isExposed(), 1000);
            QCOMPARE(server.focus(), foreground);
        }
        QVERIFY(!window.isVisible());
        QCOMPARE(window.flags(), originalFlags);
        QCOMPARE(window.geometry(), originalGeometry);
        QCOMPARE(nativeGrid, QList<bool>({false})); // Mapping a fallback never grants a native grid.
    }

    void overlayRejectsVisibleHostAndInvalidGeometry()
    {
        QWindow visible;
        visible.resize(100, 80);
        visible.show();
        QTRY_VERIFY_WITH_TIMEOUT(visible.isExposed(), 1000);
        {
            auto overlay = createOverlayWindow(visible);
            QCOMPARE(overlay->show(QRect(1, 2, 30, 40)).code, Code::Invalid);
        }
        QVERIFY(visible.isVisible());
        QWindow hidden;
        auto overlay = createOverlayWindow(hidden);
        QCOMPARE(overlay->show(QRect(1, 2, 0, 40)).code, Code::Invalid);
        QVERIFY(!hidden.isVisible());
    }

    void overlayPortalConsentAndCancellation()
    {
        ServiceProcess service;
        QVERIFY(service.start());
        XServer server;
        const auto foreground = server.createWindow();
        server.focus(foreground);
        QWindow window;
        QList<bool> nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
        QCOMPARE(nativeGrid, QList<bool>({false}));
        const QRect geometry(41, 52, 180, 90);
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {1}).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(overlay->show(geometry).code, Code::Denied);
        QVERIFY(!window.isVisible());
        QCOMPARE(server.focus(), foreground);
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("begins")).toInt(), 1);
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {2}).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(overlay->show(geometry).code, Code::Denied);
        QVERIFY(!window.isVisible());
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {4}).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(overlay->show(geometry).code, Code::Unsupported);
        QVERIFY(!window.isVisible());
        QCOMPARE(server.focus(), foreground);
        QCOMPARE(nativeGrid, QList<bool>({false}));
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {0}).type(), QDBusMessage::ReplyMessage);
        QVERIFY(overlay->show(geometry));
        QTRY_VERIFY_WITH_TIMEOUT(window.isExposed(), 1000);
        QCOMPARE(nativeGrid, QList<bool>({false, true}));
        const auto snapshot = ServiceProcess::snapshot();
        QCOMPARE(snapshot.value(QStringLiteral("x")).toInt(), geometry.x());
        QCOMPARE(snapshot.value(QStringLiteral("y")).toInt(), geometry.y());
        QCOMPARE(snapshot.value(QStringLiteral("width")).toInt(), geometry.width());
        QCOMPARE(snapshot.value(QStringLiteral("height")).toInt(), geometry.height());
        QCOMPARE(server.focus(), foreground);
        overlay->hide();
        QTRY_COMPARE_WITH_TIMEOUT(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1, 1000);
        QVERIFY(!window.isVisible());
        overlay->hide();
        QCOMPARE(nativeGrid, QList<bool>({false, true, false}));
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1);
        QVERIFY(overlay->show(geometry));
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitClosed")).type(), QDBusMessage::ReplyMessage);
        QTRY_VERIFY_WITH_TIMEOUT(!window.isVisible(), 1000);
        QCOMPARE(nativeGrid, QList<bool>({false, true, false, true, false}));
        QVERIFY(overlay->show(geometry));
        service.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!window.isVisible(), 1000);
        QVERIFY(overlay->show(geometry)); // the absent service permits native fallback
        QCOMPARE(server.focus(), foreground);
        QCOMPARE(nativeGrid, QList<bool>({false, true, false, true, false, true, false}));
    }

    void unansweredBeginIsCancelledWithoutNativeFallback()
    {
        ServiceProcess service;
        QVERIFY(service.start());
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {3}).type(), QDBusMessage::ReplyMessage);
        QWindow window;
        QList<bool> nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
        QCOMPARE(overlay->show(QRect(30, 40, 150, 100)).code, Code::Failed);
        QVERIFY(!window.isVisible());
        QTRY_COMPARE_WITH_TIMEOUT(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1, 1000);
        QCOMPARE(nativeGrid, QList<bool>({false}));
    }

    void nativeGridTerminalEvents_data()
    {
        QTest::addColumn<QString>("method");
        QTest::addColumn<QVariantList>("arguments");
        QTest::newRow("end") << QStringLiteral("EmitEnd") << QVariantList{};
        QTest::newRow("cancelled-drop") << QStringLiteral("EmitDrop") << QVariantList{QString{}, false};
        QTest::newRow("accepted-drop") << QStringLiteral("EmitDrop") << QVariantList{QStringLiteral("target"), true};
        QTest::newRow("closed") << QStringLiteral("EmitClosed") << QVariantList{};
    }

    void nativeGridTerminalEvents()
    {
        QFETCH(QString, method);
        QFETCH(QVariantList, arguments);
        ServiceProcess service;
        QVERIFY(service.start());
        QWindow window;
        QList<bool> nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
        QVERIFY(overlay->show(QRect(30, 40, 150, 100)));
        QTRY_VERIFY_WITH_TIMEOUT(window.isExposed(), 1000);
        QCOMPARE(nativeGrid, QList<bool>({false, true}));
        QCOMPARE(ServiceProcess::call(method, arguments).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(ServiceProcess::call(method, arguments).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(nativeGrid, QList<bool>({false, true, false}), 1000);
        const bool closed = method == QLatin1String("EmitClosed");
        QCOMPARE(window.isVisible(), !closed);
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 0);
        overlay->hide();
        QCOMPARE(nativeGrid, QList<bool>({false, true, false}));
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), closed ? 0 : 1);
    }

    void nativeGridRejectsMalformedAndStaleGrants_data()
    {
        QTest::addColumn<int>("decision");
        QTest::newRow("malformed-reply") << 5;
        QTest::newRow("departed-owner") << 6;
    }

    void nativeGridRejectsMalformedAndStaleGrants()
    {
        QFETCH(int, decision);
        ServiceProcess service;
        QVERIFY(service.start());
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {decision}).type(), QDBusMessage::ReplyMessage);
        QWindow window;
        QList<bool> nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
        QCOMPARE(overlay->show(QRect(30, 40, 150, 100)).code, Code::Failed);
        QVERIFY(!window.isVisible());
        QCOMPARE(nativeGrid, QList<bool>({false}));
        if (decision == 5)
            QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1);
    }

    void manualGridOwnerCycle_data()
    {
        QTest::addColumn<bool>("lateDrop");
        QTest::newRow("no-stale-cancel") << false;
        QTest::newRow("no-inherited-drop") << true;
    }

    void manualGridOwnerCycle()
    {
        QFETCH(bool, lateDrop);
        ServiceProcess service;
        QVERIFY(service.start());
        auto watcher = createDragWatcher();
        QSignalSpy starts(watcher.get(), &IDragWatcher::dragStarted);
        QSignalSpy ends(watcher.get(), &IDragWatcher::dragEnded);
        QSignalSpy fullscreen(watcher.get(), &IDragWatcher::fullscreenChanged);
        QSignalSpy drops(watcher.get(), &IDragWatcher::dropped);
        NativeGridOutcome atEnd = NativeGridOutcome::Unconfirmed;
        connect(watcher.get(), &IDragWatcher::dragEnded, this, [&] {
            atEnd = finishManualWindowGrid(*watcher);
        });
        QVERIFY(watcher->start());
        const auto start = [] { return ServiceProcess::call(QStringLiteral("EmitStart"), {QStringLiteral("text/plain")}); };
        QCOMPARE(start().type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 1, 1000);
        QVERIFY(beginManualWindowGrid(*watcher));
        const QDBusReply<bool> cycled(ServiceProcess::call(QStringLiteral("CycleOwner")));
        QVERIFY(cycled.isValid() && cycled.value());
        if (lateDrop)
            QCOMPARE(ServiceProcess::call(QStringLiteral("EmitDrop"), {QStringLiteral("other-target"), true}).type(), QDBusMessage::ReplyMessage);
        // A subsequent signal on this same connection is the ordering barrier.
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitFullscreen"), {true}).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(fullscreen.count(), 1, 1000);
        const auto outcome = finishManualWindowGrid(*watcher);
        const auto counters = ServiceProcess::snapshot();
        QCOMPARE(counters.value(QStringLiteral("cancels")).toInt(), 0);
        QCOMPARE(outcome, NativeGridOutcome::Unconfirmed);
        QCOMPARE(atEnd, NativeGridOutcome::Unconfirmed);
        QCOMPARE(drops.count(), 0);
        QCOMPARE(ends.count(), 1);
        QVERIFY(!beginManualWindowGrid(*watcher));
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("begins")).toInt(), 1);
        QCOMPARE(start().type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 2, 1000);
        QVERIFY(beginManualWindowGrid(*watcher));
        QCOMPARE(finishManualWindowGrid(*watcher), NativeGridOutcome::CloseAcknowledged);
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1);
    }

    void manualGridDeniedWhileHeld_data()
    {
        QTest::addColumn<bool>("closeFirst");
        QTest::newRow("lost-service") << false;
        QTest::newRow("closed-then-lost") << true;
    }

    void manualGridDeniedWhileHeld()
    {
        QFETCH(bool, closeFirst);
        ServiceProcess service;
        QVERIFY(service.start());
        auto watcher = createDragWatcher();
        QSignalSpy starts(watcher.get(), &IDragWatcher::dragStarted);
        QSignalSpy ends(watcher.get(), &IDragWatcher::dragEnded);
        QVERIFY(watcher->start());
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {1}).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitStart"), {QStringLiteral("text/plain")}).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 1, 1000);
        QCOMPARE(beginManualWindowGrid(*watcher).code, Code::Denied);
        if (closeFirst) {
            QCOMPARE(ServiceProcess::call(QStringLiteral("EmitClosed")).type(), QDBusMessage::ReplyMessage);
            QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 1, 1000);
        }
        QDBusServiceWatcher names(QStringLiteral("org.gxde.Portal"), QDBusConnection::sessionBus(),
                                  QDBusServiceWatcher::WatchForUnregistration);
        QSignalSpy lost(&names, &QDBusServiceWatcher::serviceUnregistered);
        service.stop();
        QTRY_COMPARE_WITH_TIMEOUT(lost.count(), 1, 1000);
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 1, 1000);
        QCOMPARE(starts.count(), 1);
        QCOMPARE(beginManualWindowGrid(*watcher).code, Code::Busy);
    }

    void manualGridNewLocalDragAfterEnd()
    {
        XServer server;
        QVERIFY(server.enableWm());
        const auto target = server.createWindow(QStringLiteral("Local receiver"));
        server.clients({target});
        server.focus(target);
        ServiceProcess service;
        QVERIFY(service.start());
        auto watcher = createDragWatcher();
        QSignalSpy starts(watcher.get(), &IDragWatcher::dragStarted);
        QSignalSpy ends(watcher.get(), &IDragWatcher::dragEnded);
        QVERIFY(watcher->start());
        QCOMPARE(ServiceProcess::call(QStringLiteral("SetDecision"), {1}).type(), QDBusMessage::ReplyMessage);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitStart"), {QStringLiteral("text/plain")}).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(starts.count(), 1, 1000);
        QCOMPARE(beginManualWindowGrid(*watcher).code, Code::Denied);
        QCOMPARE(beginManualWindowGrid(*watcher).code, Code::Busy);
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("begins")).toInt(), 1);
        QCOMPARE(ServiceProcess::call(QStringLiteral("EmitEnd")).type(), QDBusMessage::ReplyMessage);
        QTRY_COMPARE_WITH_TIMEOUT(ends.count(), 1, 1000);
        QDBusServiceWatcher names(QStringLiteral("org.gxde.Portal"), QDBusConnection::sessionBus(),
                                  QDBusServiceWatcher::WatchForUnregistration);
        QSignalSpy lost(&names, &QDBusServiceWatcher::serviceUnregistered);
        service.stop();
        QTRY_COMPARE_WITH_TIMEOUT(lost.count(), 1, 1000);
        // A local gate can be entered without a second global drag notification.
        QCOMPARE(starts.count(), 1);
        QCOMPARE(beginManualWindowGrid(*watcher).code, Code::NotFound);
        auto tasks = createTaskWindows();
        WindowGridSession grid(*tasks);
        QVERIFY(grid.begin());
        QCOMPARE(grid.rows().size(), 1);
        QCOMPARE(grid.rows().front().title, QStringLiteral("Local receiver"));
        QVERIFY(grid.cancel());
    }

    void nativeGridOwnerReplacementDoesNotInheritGrant_data()
    {
        QTest::addColumn<bool>("sameConnection");
        QTest::newRow("new-owner") << false;
        QTest::newRow("same-owner-reacquired-name") << true;
    }

    void nativeGridOwnerReplacementDoesNotInheritGrant()
    {
        QFETCH(bool, sameConnection);
        ServiceProcess service;
        QVERIFY(service.start());
        QWindow window;
        QList<bool> nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
        const QRect geometry(30, 40, 150, 100);
        QVERIFY(overlay->show(geometry));
        QTRY_VERIFY_WITH_TIMEOUT(window.isExposed(), 1000);
        if (sameConnection) {
            const QDBusReply<bool> cycled(ServiceProcess::call(QStringLiteral("CycleOwner")));
            QVERIFY(cycled.isValid() && cycled.value());
        } else {
            service.stop();
            QVERIFY(service.start());
        }
        QTRY_VERIFY_WITH_TIMEOUT(!window.isVisible(), 1000);
        QCOMPARE(nativeGrid, QList<bool>({false, true, false}));
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("begins")).toInt(), sameConnection ? 1 : 0);
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 0);
        QVERIFY(overlay->show(geometry));
        QCOMPARE(nativeGrid, QList<bool>({false, true, false, true}));
        overlay->hide();
        QCOMPARE(nativeGrid, QList<bool>({false, true, false, true, false}));
    }

    void nativeGridObserverConnectionLifetimes()
    {
        ServiceProcess service;
        QVERIFY(service.start());
        QWindow window;
        QList<bool> disconnected, destroyed, surviving;
        auto overlay = createOverlayWindow(window);
        auto context = std::make_unique<QObject>();
        const auto connection = observeNativeWindowGrid(*overlay, this, [&](bool active) { disconnected.append(active); });
        observeNativeWindowGrid(*overlay, context.get(), [&](bool active) { destroyed.append(active); });
        observeNativeWindowGrid(*overlay, this, [&](bool active) { surviving.append(active); });
        QObject::disconnect(connection);
        context.reset();
        QVERIFY(overlay->show(QRect(30, 40, 150, 100)));
        QCOMPARE(surviving, QList<bool>({false, true}));
        overlay.reset();
        QVERIFY(!window.isVisible());
        QCOMPARE(surviving, QList<bool>({false, true, false}));
        QCOMPARE(disconnected, QList<bool>({false}));
        QCOMPARE(destroyed, QList<bool>({false}));
    }

    void nativeGridObserverReentrantClose()
    {
        ServiceProcess service;
        QVERIFY(service.start());
        QWindow window;
        QList<bool> closingReceiver, laterReceiver;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) {
            closingReceiver.append(active);
            if (active)
                overlay->hide();
        });
        observeNativeWindowGrid(*overlay, this, [&](bool active) { laterReceiver.append(active); });
        QVERIFY(overlay->show(QRect(30, 40, 150, 100)));
        QVERIFY(!window.isVisible());
        QCOMPARE(closingReceiver, QList<bool>({false, true, false}));
        QCOMPARE(laterReceiver, QList<bool>({false})); // No stale true after the first receiver closed it.
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1);
    }

    void nativeGridClosedWhileMappingNeverPublishesGrant()
    {
        ServiceProcess service;
        QVERIFY(service.start());
        QWindow window;
        QList<bool> nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) { nativeGrid.append(active); });
        connect(&window, &QWindow::visibleChanged, this, [&](bool visible) {
            if (visible)
                overlay->hide();
        });
        QCOMPARE(overlay->show(QRect(30, 40, 150, 100)).code, Code::Failed);
        QVERIFY(!window.isVisible());
        QCOMPARE(nativeGrid, QList<bool>({false}));
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1);
    }

    void nativeGridObserverCanDestroyOverlay()
    {
        ServiceProcess service;
        QVERIFY(service.start());
        QWindow window;
        QList<bool> initial, nativeGrid;
        auto overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) {
            initial.append(active);
            overlay.reset();
        });
        QVERIFY(!overlay);
        QCOMPARE(initial, QList<bool>({false}));
        overlay = createOverlayWindow(window);
        observeNativeWindowGrid(*overlay, this, [&](bool active) {
            nativeGrid.append(active);
            if (active)
                overlay.reset();
        });
        const Status shown = overlay->show(QRect(30, 40, 150, 100));
        QVERIFY(shown);
        QVERIFY(!overlay);
        QVERIFY(!window.isVisible());
        QCOMPARE(nativeGrid, QList<bool>({false, true, false}));
        QCOMPARE(ServiceProcess::snapshot().value(QStringLiteral("cancels")).toInt(), 1);
    }

    void manualAboveIsIndependentOfWindowNavigation()
    {
        XServer server;
        QVERIFY(server.enableWm());
        const auto panel = server.createWindow();
        const auto above = server.atom("_NET_WM_STATE_ABOVE");
        server.words(panel, server.atom("_NET_WM_STATE"), XCB_ATOM_ATOM, {above});
        auto tasks = createTaskWindows();
        QList<TaskWindow> windows;
        QVERIFY(tasks->list(windows));
        QVERIFY(manualPortalAboveUnconfirmed(*tasks));

        bool warning = true;
        QVERIFY(observeManualPortalAbove(*tasks, server, [&] { warning = manualPortalAboveUnconfirmed(*tasks); }));
        server.words(server.root(), server.atom("_NET_SUPPORTED"), XCB_ATOM_ATOM, {above});
        QTRY_VERIFY(!warning);
        QCOMPARE(tasks->list(windows).code, Code::Unsupported);

        // A stale root advertisement is not a running EWMH manager.
        server.words(server.root(), server.atom("_NET_SUPPORTING_WM_CHECK"), XCB_ATOM_WINDOW, {panel});
        QTRY_VERIFY(warning);
    }

    void taskWindowsUseEwmhAndInvalidateClosedIds()
    {
        XServer server;
        QVERIFY(server.enableWm());
        const auto first = server.createWindow(QStringLiteral("First document"));
        const auto second = server.createWindow(QStringLiteral("Second document"));
        const auto dock = server.createWindow(QStringLiteral("Dock"));
        const auto skipped = server.createWindow(QStringLiteral("Not a task"));
        server.words(dock, server.atom("_NET_WM_WINDOW_TYPE"), XCB_ATOM_ATOM, {server.atom("_NET_WM_WINDOW_TYPE_DOCK")});
        server.words(skipped, server.atom("_NET_WM_STATE"), XCB_ATOM_ATOM, {server.atom("_NET_WM_STATE_SKIP_TASKBAR")});
        server.clients({first, second, dock, skipped});
        server.focus(first);
        auto tasks = createTaskWindows();
        QSignalSpy changes(tasks.get(), &ITaskWindows::windowsChanged);
        QList<TaskWindow> windows{{QStringLiteral("stale-output"), {}, {}, false, false}};
        QVERIFY(tasks->list(windows));
        QCOMPARE(windows.size(), 2);
        QCOMPARE(windows.at(0).title, QStringLiteral("First document"));
        QCOMPARE(windows.at(0).appId, QStringLiteral("FixtureApp"));
        QVERIFY(windows.at(0).active);
        QVERIFY(!windows.at(1).active);
        const QString firstId = windows.at(0).id;
        const QString secondId = windows.at(1).id;
        server.text(second, "_NET_WM_NAME", server.atom("UTF8_STRING"), QByteArrayLiteral("Changed title"));
        QTRY_VERIFY_WITH_TIMEOUT(!changes.isEmpty(), 1000);
        QVERIFY(tasks->list(windows));
        QCOMPARE(windows.at(1).title, QStringLiteral("Changed title"));
        QVERIFY(tasks->activate(secondId));
        QTRY_COMPARE_WITH_TIMEOUT(server.activationRequests, 1, 1000);
        QCOMPARE(server.lastSource, uint32_t(2));
        QCOMPARE(server.focus(), second);
        QVERIFY(tasks->list(windows));
        QVERIFY(windows.at(1).active);
        QVERIFY(tasks->setMinimized(firstId, true));
        QTRY_COMPARE_WITH_TIMEOUT(server.minimizeRequests, 1, 1000);
        QVERIFY(tasks->list(windows));
        QVERIFY(windows.at(0).minimized);
        QVERIFY(tasks->setMinimized(firstId, false));
        QTRY_VERIFY_WITH_TIMEOUT(([&] {
            QList<TaskWindow> current;
            return tasks->list(current) && !current.isEmpty() && !current.front().minimized;
        })(), 1000);
        QCOMPARE(server.focus(), second); // restoring is not activation
        server.destroyWindow(first);
        server.clients({second});
        QTRY_VERIFY_WITH_TIMEOUT(([&] {
            QList<TaskWindow> current;
            return tasks->list(current) && current.size() == 1;
        })(), 1000);
        QCOMPARE(tasks->activate(firstId).code, Code::NotFound);
        QCOMPARE(tasks->setMinimized(firstId, false).code, Code::NotFound);
        QCOMPARE(tasks->activate(QStringLiteral("x11:123:123")).code, Code::NotFound);
        QWindow host;
        QCOMPARE(tasks->preview(secondId, host, QRect(0, 0, 80, 60)).code, Code::Unsupported);
        QVERIFY(tasks->preview({}, host, {}));
    }

    void fullscreenUsesNativePropertyEvents()
    {
        XServer server;
        QVERIFY(server.enableWm());
        const auto first = server.createWindow();
        const auto second = server.createWindow();
        server.focus(first);
        auto watcher = createDragWatcher();
        QSignalSpy changes(watcher.get(), &IDragWatcher::fullscreenChanged);
        QVERIFY(watcher->start());
        server.words(first, server.atom("_NET_WM_STATE"), XCB_ATOM_ATOM, {server.atom("_NET_WM_STATE_FULLSCREEN")});
        QTRY_VERIFY_WITH_TIMEOUT(!changes.isEmpty() && changes.back().front().toBool(), 1000);
        server.focus(second);
        QTRY_VERIFY_WITH_TIMEOUT(!changes.back().front().toBool(), 1000);
    }

    void missingWindowManagerIsExplicit()
    {
        auto tasks = createTaskWindows();
        QVERIFY(manualPortalAboveUnconfirmed(*tasks));
        QList<TaskWindow> windows{{QStringLiteral("previous-output"), {}, {}, false, false}};
        QCOMPARE(tasks->list(windows).code, Code::Unsupported);
        QVERIFY(windows.isEmpty());
        QCOMPARE(tasks->activate(QStringLiteral("not-a-real-window")).code, Code::Unsupported);
    }
};

int main(int argc, char **argv)
{
    if (qEnvironmentVariable("XDG_CURRENT_DESKTOP") != QLatin1String("GXDE-W5-TEST")) {
        std::fputs("Run this test through the private dbus/Xvfb isolation wrapper.\n", stderr);
        return 2;
    }
    if (argc == 2 && QByteArray(argv[1]) == "--fake-portal") {
        QCoreApplication app(argc, argv);
        FakePortal portal;
        auto bus = QDBusConnection::sessionBus();
        if (!bus.registerObject(QStringLiteral("/org/gxde/Portal"), &portal,
                                QDBusConnection::ExportAllSlots | QDBusConnection::ExportAllSignals)
                || !bus.registerService(QStringLiteral("org.gxde.Portal")))
            return 2;
        std::fputs("READY\n", stdout);
        std::fflush(stdout);
        return app.exec();
    }
    QGuiApplication app(argc, argv);
    PortalTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "portal_test.moc"
