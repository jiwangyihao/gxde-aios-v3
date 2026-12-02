#include <gxde_platform/theme.h>
#include <QGuiApplication>
#include <QPlatformSurfaceEvent>
#include <QScopeGuard>
#include <QScreen>
#include <QSurfaceFormat>
#include <QTest>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <memory>
#include <unistd.h>

using namespace gxde::platform;

namespace {
constexpr auto kdeBlur = "_KDE_NET_WM_BLUR_BEHIND_REGION";
template<typename T> using XReply = std::unique_ptr<T, decltype(&std::free)>;

bool differentNamespace(const char *name, const char *path)
{
    char value[128];
    const auto length = ::readlink(path, value, sizeof value);
    const auto parent = qgetenv(name);
    return length > 0 && length < ssize_t(sizeof value) && !parent.isEmpty()
        && parent != QByteArray(value, length);
}

bool isolated()
{
    return qgetenv("XDG_CURRENT_DESKTOP") == "W5-F054" && qgetenv("DISPLAY") == ":97"
        && qgetenv("HOME") == "/tmp/f054-home"
        && differentNamespace("F054_PARENT_NET", "/proc/self/ns/net")
        && differentNamespace("F054_PARENT_PID", "/proc/self/ns/pid");
}

bool checked(xcb_connection_t *connection, xcb_void_cookie_t cookie)
{
    XReply<xcb_generic_error_t> error(xcb_request_check(connection, cookie), &std::free);
    return !error && !xcb_connection_has_error(connection);
}

xcb_atom_t atom(xcb_connection_t *connection, const char *name)
{
    XReply<xcb_intern_atom_reply_t> reply(xcb_intern_atom_reply(connection,
        xcb_intern_atom(connection, false, uint16_t(std::strlen(name)), name), nullptr), &std::free);
    return reply ? reply->atom : xcb_atom_t(XCB_ATOM_NONE);
}

XReply<xcb_get_geometry_reply_t> geometry(xcb_connection_t *connection, xcb_window_t window)
{
    return {xcb_get_geometry_reply(connection, xcb_get_geometry(connection, window), nullptr), &std::free};
}

XReply<xcb_get_property_reply_t> xProperty(xcb_connection_t *connection, xcb_window_t window, xcb_atom_t name)
{
    return {xcb_get_property_reply(connection,
        xcb_get_property(connection, false, window, name, XCB_GET_PROPERTY_TYPE_ANY, 0, 16), nullptr), &std::free};
}

class SurfaceEvents final : public QObject {
public:
    explicit SurfaceEvents(QWindow &window) { window.installEventFilter(this); }
    int created = 0;
    int destroyed = 0;
    std::function<void()> onCreated;
protected:
    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::PlatformSurface) {
            const auto type = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType();
            if (type == QPlatformSurfaceEvent::SurfaceCreated) {
                ++created;
                if (onCreated)
                    onCreated();
            } else if (type == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed) {
                ++destroyed;
            }
        }
        return false;
    }
};

// A protocol advertisement on one private root, NOT a rendering compositor.
// This only exercises root selection and the preflight/create race.
class RootAdvertisement {
public:
    RootAdvertisement(xcb_connection_t *connection, xcb_screen_t *screen, int index)
        : connection_(connection), root_(screen->root),
          selection_(atom(connection, ("_NET_WM_CM_S" + QByteArray::number(index)).constData())),
          blur_(atom(connection, kdeBlur))
    {
        XReply<xcb_get_selection_owner_reply_t> owner(xcb_get_selection_owner_reply(connection_,
            xcb_get_selection_owner(connection_, selection_), nullptr), &std::free);
        const auto existing = xProperty(connection_, root_, blur_);
        if (!selection_ || !blur_ || !owner || owner->owner != XCB_WINDOW_NONE
            || !existing || existing->type != XCB_ATOM_NONE)
            return;
        owner_ = xcb_generate_id(connection_);
        if (!checked(connection_, xcb_create_window_checked(connection_, XCB_COPY_FROM_PARENT,
                owner_, root_, 0, 0, 1, 1, 0, XCB_WINDOW_CLASS_INPUT_ONLY, XCB_COPY_FROM_PARENT, 0, nullptr))) {
            owner_ = XCB_WINDOW_NONE;
            return;
        }
        if (!checked(connection_, xcb_set_selection_owner_checked(connection_, owner_, selection_, XCB_CURRENT_TIME)))
            return;
        advertised_ = checked(connection_, xcb_change_property_checked(connection_, XCB_PROP_MODE_REPLACE,
            root_, blur_, XCB_ATOM_CARDINAL, 32, 0, nullptr));
    }
    ~RootAdvertisement()
    {
        withdraw();
        if (owner_ != XCB_WINDOW_NONE)
            checked(connection_, xcb_destroy_window_checked(connection_, owner_));
    }
    bool ready() const { return advertised_; }
    bool withdraw()
    {
        bool ok = true;
        if (advertised_) {
            ok = checked(connection_, xcb_delete_property_checked(connection_, root_, blur_));
            if (ok)
                advertised_ = false;
        }
        if (owner_ != XCB_WINDOW_NONE)
            ok = checked(connection_, xcb_set_selection_owner_checked(connection_, XCB_WINDOW_NONE,
                selection_, XCB_CURRENT_TIME)) && ok;
        return ok;
    }
private:
    xcb_connection_t *connection_;
    xcb_window_t root_;
    xcb_atom_t selection_;
    xcb_atom_t blur_;
    xcb_window_t owner_ = XCB_WINDOW_NONE;
    bool advertised_ = false;
};
} // namespace

class MaterialTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void initTestCase()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("xcb"));
#if QT_CONFIG(xcb)
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        connection_ = native ? native->connection() : nullptr;
#endif
        QVERIFY(connection_);
        QCOMPARE(xcb_connection_has_error(connection_), 0);
        auto roots = xcb_setup_roots_iterator(xcb_get_setup(connection_));
        QCOMPARE(roots.rem, 2);
        for (int index = 0; roots.rem; ++index, xcb_screen_next(&roots)) {
            roots_[index] = roots.data;
            const auto selection = atom(connection_, ("_NET_WM_CM_S" + QByteArray::number(index)).constData());
            QVERIFY(selection != XCB_ATOM_NONE);
            XReply<xcb_get_selection_owner_reply_t> owner(xcb_get_selection_owner_reply(connection_,
                xcb_get_selection_owner(connection_, selection), nullptr), &std::free);
            QVERIFY(owner);
            QCOMPARE(owner->owner, xcb_window_t(XCB_WINDOW_NONE));
            for (const char *name : {"_NET_SUPPORTED", "_NET_SUPPORTING_WM_CHECK", kdeBlur}) {
                const auto existing = xProperty(connection_, roots.data->root, atom(connection_, name));
                QVERIFY(existing);
                QCOMPARE(existing->type, xcb_atom_t(XCB_ATOM_NONE));
            }
        }
        // Discover the mapping from native geometry, never Qt's list index.
        for (auto *screen : QGuiApplication::screens()) {
            QWindow probe(screen);
            probe.create();
            QVERIFY(probe.handle());
            const auto native = geometry(connection_, xcb_window_t(probe.winId()));
            QVERIFY(native);
            for (size_t index = 0; index < roots_.size(); ++index)
                if (native->root == roots_[index]->root)
                    screens_[index] = screen;
        }
        QVERIFY(screens_[0]);
        QVERIFY(screens_[1]);
    }

    void unsupportedPreservesUncreated_data()
    {
        QTest::addColumn<int>("rootIndex");
        QTest::addColumn<int>("alpha");
        for (int root = 0; root < 2; ++root)
            for (int alpha : {-1, 0, 8})
                QTest::newRow(qPrintable(QStringLiteral("root-%1-alpha-%2").arg(root).arg(alpha))) << root << alpha;
    }
    void unsupportedPreservesUncreated()
    {
        QFETCH(int, rootIndex);
        QFETCH(int, alpha);
        auto effects = createWindowEffects();
        QWindow window(screens_[rootIndex]);
        window.setFlags(Qt::Window | Qt::FramelessWindowHint);
        window.setGeometry(24, 32, 240, 160);
        QSurfaceFormat requested;
        requested.setAlphaBufferSize(alpha);
        requested.setDepthBufferSize(16);
        requested.setStencilBufferSize(8);
        window.setFormat(requested);
        const auto originalFormat = window.format();
        const auto flags = window.flags();
        const auto surfaceType = window.surfaceType();
        const auto rect = window.geometry();
        SurfaceEvents events(window);
        const auto status = effects->setBackdrop(window, Backdrop::Blur);
        QCOMPARE(status.code, Code::Unsupported);
        QVERIFY(!status.message.isEmpty());
        QVERIFY(!window.handle());
        QCOMPARE(events.created, 0);
        QCOMPARE(events.destroyed, 0);
        QCOMPARE(window.requestedFormat(), requested);
        QCOMPARE(window.format(), originalFormat);
        QCOMPARE(window.surfaceType(), surfaceType);
        QCOMPARE(window.flags(), flags);
        QCOMPARE(window.geometry(), rect);
        QCOMPARE(window.screen(), screens_[rootIndex]);
        QCOMPARE(window.visibility(), QWindow::Hidden);
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window, 1000));
        const auto native = geometry(connection_, xcb_window_t(window.winId()));
        QVERIFY(native);
        QCOMPARE(native->root, roots_[rootIndex]->root);
        if (alpha == 0) {
            QVERIFY(window.format().alphaBufferSize() <= 0);
            QCOMPARE(native->depth, roots_[rootIndex]->root_depth);
        }
    }

    void unsupportedPreservesNative_data()
    {
        QTest::addColumn<int>("rootIndex");
        QTest::addColumn<bool>("shown");
        for (int root = 0; root < 2; ++root) {
            QTest::newRow(qPrintable(QStringLiteral("root-%1-hidden").arg(root))) << root << false;
            QTest::newRow(qPrintable(QStringLiteral("root-%1-shown").arg(root))) << root << true;
        }
    }
    void unsupportedPreservesNative()
    {
        QFETCH(int, rootIndex);
        QFETCH(bool, shown);
        auto effects = createWindowEffects();
        QWindow window(screens_[rootIndex]);
        window.setFlags(Qt::Window | Qt::FramelessWindowHint | Qt::WindowStaysOnTopHint);
        window.resize(240, 160);
        QSurfaceFormat requested;
        requested.setAlphaBufferSize(0);
        window.setFormat(requested);
        window.create();
        QVERIFY(window.handle());
        if (shown) {
            window.show();
            QVERIFY(QTest::qWaitForWindowExposed(&window, 1000));
        }
        auto *handle = window.handle();
        const auto id = window.winId();
        const auto actualFormat = window.format();
        const auto flags = window.flags();
        const auto rect = window.geometry();
        const auto visibility = window.visibility();
        SurfaceEvents events(window);
        const auto status = effects->setBackdrop(window, Backdrop::Blur);
        QCOMPARE(status.code, Code::Unsupported);
        QVERIFY(!status.message.isEmpty());
        QVERIFY(window.handle() == handle);
        QCOMPARE(window.winId(), id);
        QCOMPARE(window.requestedFormat(), requested);
        QCOMPARE(window.format(), actualFormat);
        QCOMPARE(window.flags(), flags);
        QCOMPARE(window.geometry(), rect);
        QCOMPARE(window.visibility(), visibility);
        QCOMPARE(events.created, 0);
        QCOMPARE(events.destroyed, 0);
        effects.reset();
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window, 1000));
        const auto native = geometry(connection_, xcb_window_t(id));
        QVERIFY(native);
        QCOMPARE(native->root, roots_[rootIndex]->root);
        QCOMPARE(native->depth, roots_[rootIndex]->root_depth);
    }

    void unsupportedPreservesForeignHost()
    {
        const auto host = xcb_generate_id(connection_);
        const uint32_t overrideRedirect = 1;
        QVERIFY(checked(connection_, xcb_create_window_checked(connection_, XCB_COPY_FROM_PARENT,
            host, roots_[1]->root, 0, 0, 240, 160, 0, XCB_WINDOW_CLASS_INPUT_OUTPUT,
            roots_[1]->root_visual, XCB_CW_OVERRIDE_REDIRECT, &overrideRedirect)));
        const auto cleanup = qScopeGuard([&] { checked(connection_, xcb_destroy_window_checked(connection_, host)); });
        auto effects = createWindowEffects();
        std::unique_ptr<QWindow> window(QWindow::fromWinId(host));
        QVERIFY(window);
        QVERIFY(window->handle());
        auto *handle = window->handle();
        const auto flags = window->flags();
        const auto requested = window->requestedFormat();
        const auto format = window->format();
        QCOMPARE(effects->setBackdrop(*window, Backdrop::Blur).code, Code::Unsupported);
        QVERIFY(window->handle() == handle);
        QCOMPARE(window->winId(), WId(host));
        QCOMPARE(window->flags(), flags);
        QCOMPARE(window->requestedFormat(), requested);
        QCOMPARE(window->format(), format);
        window.reset();
        effects.reset();
        const auto native = geometry(connection_, host);
        QVERIFY(native); // Neither a rejected effect nor its wrapper may destroy the host.
        QCOMPARE(native->root, roots_[1]->root);
        QVERIFY(checked(connection_, xcb_map_window_checked(connection_, host)));
        XReply<xcb_get_window_attributes_reply_t> attributes(xcb_get_window_attributes_reply(connection_,
            xcb_get_window_attributes(connection_, host), nullptr), &std::free);
        QVERIFY(attributes);
        QCOMPARE(attributes->map_state, uint8_t(XCB_MAP_STATE_VIEWABLE));
        QCOMPARE(attributes->override_redirect, uint8_t(1));
    }

    void mixedRootPreflight_data()
    {
        QTest::addColumn<int>("supportedRoot");
        QTest::newRow("only-root-0") << 0;
        QTest::newRow("only-root-1") << 1;
    }
    void mixedRootPreflight()
    {
        QFETCH(int, supportedRoot);
        RootAdvertisement advertisement(connection_, roots_[supportedRoot], supportedRoot);
        QVERIFY(advertisement.ready());
        auto effects = createWindowEffects();
        QWindow unsupported(screens_[1 - supportedRoot]);
        const auto originalFormat = unsupported.requestedFormat();
        SurfaceEvents events(unsupported);
        QCOMPARE(effects->setBackdrop(unsupported, Backdrop::Blur).code, Code::Unsupported);
        QVERIFY(!unsupported.handle());
        QCOMPARE(unsupported.requestedFormat(), originalFormat);
        QCOMPARE(events.created, 0);
        QWindow supported(screens_[supportedRoot]);
        supported.resize(240, 160);
        const auto status = effects->setBackdrop(supported, Backdrop::Blur);
        QVERIFY2(bool(status), qPrintable(status.message));
        QVERIFY(supported.handle());
        QVERIFY(supported.format().alphaBufferSize() > 0);
        const auto native = geometry(connection_, xcb_window_t(supported.winId()));
        QVERIFY(native);
        QCOMPARE(native->root, roots_[supportedRoot]->root);
        const auto blur = xProperty(connection_, xcb_window_t(supported.winId()), atom(connection_, kdeBlur));
        QVERIFY(blur);
        QCOMPARE(blur->type, xcb_atom_t(XCB_ATOM_CARDINAL));
        QCOMPARE(blur->format, uint8_t(32));
        QCOMPARE(blur->value_len, uint32_t(4));
        QVERIFY(effects->setBackdrop(supported, Backdrop::None));
        const auto cleared = xProperty(connection_, xcb_window_t(supported.winId()), atom(connection_, kdeBlur));
        QVERIFY(cleared);
        QCOMPARE(cleared->type, xcb_atom_t(XCB_ATOM_NONE));
    }

    void largeExistingRegionIsNotPartiallyOverwritten()
    {
        RootAdvertisement advertisement(connection_, roots_[0], 0);
        QVERIFY(advertisement.ready());
        const auto supported = atom(connection_, "_NET_SUPPORTED");
        const auto deepin = atom(connection_, "_NET_WM_DEEPIN_BLUR_REGION_ROUNDED");
        QVERIFY(checked(connection_, xcb_change_property_checked(connection_, XCB_PROP_MODE_REPLACE,
            roots_[0]->root, supported, XCB_ATOM_ATOM, 32, 1, &deepin)));
        const auto clear = qScopeGuard([&]{ checked(connection_, xcb_delete_property_checked(connection_, roots_[0]->root, supported)); });
        QWindow window(screens_[0]); QSurfaceFormat format; format.setAlphaBufferSize(8);
        window.setFormat(format); window.create(); QVERIFY(window.handle());
        const xcb_window_t id = xcb_window_t(window.winId());
        std::array<uint32_t, 4098> hostRegion{};
        hostRegion.front() = 25; hostRegion.back() = 37;
        QVERIFY(checked(connection_, xcb_change_property_checked(connection_, XCB_PROP_MODE_REPLACE,
            id, deepin, XCB_ATOM_CARDINAL, 32, hostRegion.size(), hostRegion.data())));
        const auto result = createWindowEffects()->setBackdrop(window, Backdrop::Blur);
        QCOMPARE(result.code, Code::Busy);
        XReply<xcb_get_property_reply_t> preserved(xcb_get_property_reply(connection_,
            xcb_get_property(connection_, false, id, deepin, XCB_ATOM_CARDINAL, 0, hostRegion.size()), nullptr), &std::free);
        QVERIFY(preserved); QCOMPARE(preserved->bytes_after, 0u); QCOMPARE(preserved->value_len, hostRegion.size());
        QCOMPARE(std::memcmp(xcb_get_property_value(preserved.get()),hostRegion.data(),sizeof(hostRegion)),0);
        const auto kde = xProperty(connection_,id,atom(connection_,kdeBlur));
        QVERIFY(kde); QCOMPARE(kde->type, xcb_atom_t(XCB_ATOM_NONE));
    }

    void compositorWithdrawalRollsBackCreation()
    {
        RootAdvertisement advertisement(connection_, roots_[1], 1);
        QVERIFY(advertisement.ready());
        auto effects = createWindowEffects();
        QWindow window(screens_[1]);
        window.setFlags(Qt::Window | Qt::FramelessWindowHint);
        window.setGeometry(24, 32, 240, 160);
        QSurfaceFormat requested;
        requested.setAlphaBufferSize(0);
        requested.setDepthBufferSize(16);
        window.setFormat(requested);
        const auto flags = window.flags();
        const auto surfaceType = window.surfaceType();
        const auto rect = window.geometry();
        SurfaceEvents events(window);
        bool withdrawn = false;
        xcb_window_t attempted = XCB_WINDOW_NONE;
        events.onCreated = [&] {
            attempted = xcb_window_t(window.winId());
            withdrawn = advertisement.withdraw();
        };
        const auto status = effects->setBackdrop(window, Backdrop::Blur);
        QCOMPARE(status.code, Code::Unsupported);
        QVERIFY(!status.message.isEmpty());
        QVERIFY(withdrawn);
        QVERIFY(attempted != XCB_WINDOW_NONE);
        QVERIFY(!window.handle());
        QCOMPARE(events.created, 1);
        QCOMPARE(events.destroyed, 1);
        QCOMPARE(window.requestedFormat(), requested);
        QCOMPARE(window.format(), requested);
        QCOMPARE(window.surfaceType(), surfaceType);
        QCOMPARE(window.flags(), flags);
        QCOMPARE(window.geometry(), rect);
        QCOMPARE(window.screen(), screens_[1]);
        QCOMPARE(window.visibility(), QWindow::Hidden);
        xcb_generic_error_t *rawError = nullptr;
        XReply<xcb_get_geometry_reply_t> gone(xcb_get_geometry_reply(connection_,
            xcb_get_geometry(connection_, attempted), &rawError), &std::free);
        XReply<xcb_generic_error_t> error(rawError, &std::free);
        QVERIFY(!gone);
        QVERIFY(error);
        QCOMPARE(error->error_code, uint8_t(XCB_DRAWABLE));
        events.onCreated = {};
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window, 1000));
        QVERIFY(window.format().alphaBufferSize() <= 0);
        const auto native = geometry(connection_, xcb_window_t(window.winId()));
        QVERIFY(native);
        QCOMPARE(native->root, roots_[1]->root);
        QCOMPARE(native->depth, roots_[1]->root_depth);
    }
private:
    xcb_connection_t *connection_ = nullptr;
    std::array<xcb_screen_t *, 2> roots_{};
    std::array<QScreen *, 2> screens_{};
};

int main(int argc, char **argv)
{
    if (!isolated()) {
        std::fputs("Run only through the F054 private two-screen Xvfb wrapper.\n", stderr);
        return 2;
    }
    QGuiApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    MaterialTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "material.moc"
