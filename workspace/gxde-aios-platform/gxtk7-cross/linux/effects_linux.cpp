#include "../window_common.h"

#include <QEvent>
#include <QHash>
#include <QPlatformSurfaceEvent>
#include <QPointer>
#include <QScopeGuard>
#include <QSurfaceFormat>
#include <QTimer>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <algorithm>
#include <cstdlib>
#include <cstring>

#ifdef GXDE_HAVE_BERNESE
#include <bernese/window_effects.h>
#endif

namespace gxde::platform {
namespace {
// Protocol layouts and capability advertisement verified against:
// https://github.com/GXDE-OS/gxde-bernese/blob/dd60c1188281a88333e26158e75cb26ce12d376a/src/window_effects/window_effects.cc
constexpr auto kdeBlur = "_KDE_NET_WM_BLUR_BEHIND_REGION";
constexpr auto deepinBlur = "_NET_WM_DEEPIN_BLUR_REGION_ROUNDED";

template<typename T> using XReply = std::unique_ptr<T, decltype(&std::free)>;

xcb_connection_t *xConnection()
{
#if QT_CONFIG(xcb)
    auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
    return native ? native->connection() : nullptr;
#else
    return nullptr;
#endif
}

Status atom(xcb_connection_t *connection, const char *name, xcb_atom_t &value)
{
    XReply<xcb_intern_atom_reply_t> reply(xcb_intern_atom_reply(connection,
        xcb_intern_atom(connection, true, uint16_t(std::strlen(name)), name), nullptr), &std::free);
    if (!reply)
        return {Code::Failed, QStringLiteral("Cannot query the X11 atom %1").arg(QLatin1String(name))};
    value = reply->atom;
    return {};
}

Status checked(xcb_connection_t *connection, xcb_void_cookie_t request)
{
    XReply<xcb_generic_error_t> error(xcb_request_check(connection, request), &std::free);
    if (error)
        return {Code::Failed, QStringLiteral("X11 rejected the window effect (error %1)").arg(error->error_code)};
    if (xcb_connection_has_error(connection))
        return {Code::Failed, QStringLiteral("The X11 connection was lost")};
    return {};
}

Status nativeRoot(xcb_connection_t *connection, xcb_window_t window, xcb_window_t &root)
{
    XReply<xcb_get_geometry_reply_t> geometry(xcb_get_geometry_reply(connection,
        xcb_get_geometry(connection, window), nullptr), &std::free);
    if (!geometry)
        return {Code::Failed, QStringLiteral("Cannot inspect the native X11 window")};
    root = geometry->root;
    return {};
}

Status compositionStatus(xcb_connection_t *connection, xcb_window_t root)
{
    int screenIndex = 0;
    auto screen = xcb_setup_roots_iterator(xcb_get_setup(connection));
    while (screen.rem && screen.data->root != root) {
        ++screenIndex;
        xcb_screen_next(&screen);
    }
    if (!screen.rem)
        return {Code::Failed, QStringLiteral("Cannot identify the X11 screen")};
    const QByteArray selectionName = "_NET_WM_CM_S" + QByteArray::number(screenIndex);
    xcb_atom_t selection = XCB_ATOM_NONE;
    if (const auto status = atom(connection, selectionName.constData(), selection); !status)
        return status;
    if (selection == XCB_ATOM_NONE)
        return {Code::Unsupported, QStringLiteral("No X11 compositing manager owns this screen")};
    // An atom or a blur advertisement is not a compositor: require a live
    // selection owner for the actual client root's X screen, not a Qt output.
    XReply<xcb_get_selection_owner_reply_t> owner(xcb_get_selection_owner_reply(connection,
        xcb_get_selection_owner(connection, selection), nullptr), &std::free);
    if (!owner)
        return {Code::Failed, QStringLiteral("Cannot query the X11 compositing manager")};
    if (owner->owner == XCB_WINDOW_NONE)
        return {Code::Unsupported, QStringLiteral("No X11 compositing manager owns this screen")};
    return {};
}

struct XCapability {
    Status status;
    xcb_atom_t kde = XCB_ATOM_NONE;
    xcb_atom_t deepin = XCB_ATOM_NONE;
};

XCapability capability(xcb_connection_t *connection, xcb_window_t root)
{
    // Blur still requires its advertised protocol in addition to composition.
    if (const auto status = compositionStatus(connection, root); !status)
        return {status};
    XCapability result;
    xcb_atom_t kde = XCB_ATOM_NONE, deepin = XCB_ATOM_NONE, supported = XCB_ATOM_NONE;
    for (auto entry : {std::pair{kdeBlur, &kde}, std::pair{deepinBlur, &deepin},
             std::pair{"_NET_SUPPORTED", &supported}}) {
        if (const auto status = atom(connection, entry.first, *entry.second); !status)
            return {status};
    }
    if (supported != XCB_ATOM_NONE) {
        XReply<xcb_get_property_reply_t> reply(xcb_get_property_reply(connection,
            xcb_get_property(connection, false, root, supported, XCB_ATOM_ATOM, 0, 4096), nullptr), &std::free);
        if (!reply)
            return {{Code::Failed, QStringLiteral("Cannot query the X11 compositor protocols")}};
        if (reply->type == XCB_ATOM_ATOM && reply->format == 32 && reply->value_len) {
            const auto *values = static_cast<const xcb_atom_t *>(xcb_get_property_value(reply.get()));
            const auto *end = values + reply->value_len;
            if (kde != XCB_ATOM_NONE && std::find(values, end, kde) != end)
                result.kde = kde;
            if (deepin != XCB_ATOM_NONE && std::find(values, end, deepin) != end)
                result.deepin = deepin;
        }
    }
    if (kde != XCB_ATOM_NONE && result.kde == XCB_ATOM_NONE) {
        XReply<xcb_get_property_reply_t> reply(xcb_get_property_reply(connection,
            xcb_get_property(connection, false, root, kde, XCB_GET_PROPERTY_TYPE_ANY, 0, 0), nullptr), &std::free);
        if (!reply)
            return {{Code::Failed, QStringLiteral("Cannot query the X11 KDE blur advertisement")}};
        if (reply->type != XCB_ATOM_NONE)
            result.kde = kde;
    }
    if (result.kde == XCB_ATOM_NONE && result.deepin == XCB_ATOM_NONE)
        result.status = {Code::Unsupported, QStringLiteral("The X11 compositor does not advertise a supported blur protocol")};
    return result;
}

Status clearX11(QWindow &window)
{
    if (!window.handle())
        return {};
    auto *connection = xConnection();
    if (!connection)
        return {Code::Failed, QStringLiteral("The Qt X11 connection is unavailable")};
    for (const char *name : {kdeBlur, deepinBlur}) {
        xcb_atom_t property = XCB_ATOM_NONE;
        if (const auto status = atom(connection, name, property); !status)
            return status;
        if (property != XCB_ATOM_NONE) {
            const auto status = checked(connection,
                xcb_delete_property_checked(connection, xcb_window_t(window.winId()), property));
            if (!status)
                return status;
        }
    }
    return {};
}

Status applyBlurX11(xcb_connection_t *connection, QWindow &window, bool ownsSurface)
{
    const auto id = xcb_window_t(window.winId());
    xcb_window_t root = XCB_WINDOW_NONE;
    if (const auto status = nativeRoot(connection, id, root); !status)
        return status;
    const auto caps = capability(connection, root);
    if (!caps.status)
        return caps.status;
    if (window.format().alphaBufferSize() <= 0) {
        if (ownsSurface)
            return {Code::Failed, QStringLiteral("X11 did not provide the requested alpha surface")};
        return {Code::Invalid, QStringLiteral("Blur requires an alpha surface; request an alpha buffer before creating the window")};
    }
    // Only the first of two writes can need undoing. On a host-owned window
    // bound the read before either write; never overwrite a truncated backup.
    XReply<xcb_get_property_reply_t> previousDeepin(nullptr, &std::free);
    if (!ownsSurface && caps.deepin != XCB_ATOM_NONE && caps.kde != XCB_ATOM_NONE) {
        constexpr uint32_t maxRollbackWords = 4096; // 16 KiB, in X11 property units
        previousDeepin.reset(xcb_get_property_reply(connection, xcb_get_property(connection, false,
            id, caps.deepin, XCB_GET_PROPERTY_TYPE_ANY, 0, maxRollbackWords), nullptr));
        if (!previousDeepin)
            return {Code::Failed, QStringLiteral("Cannot preserve the native window's existing blur property")};
        if (previousDeepin->bytes_after)
            return {Code::Busy, QStringLiteral("Existing native blur region exceeds the safe rollback limit; left unchanged")};
    }
    const uint32_t values[] = {0, 0,
        uint32_t(qMax(1, qRound(window.width() * window.devicePixelRatio()))),
        uint32_t(qMax(1, qRound(window.height() * window.devicePixelRatio()))), 0, 0};
    if (caps.deepin != XCB_ATOM_NONE) {
        const auto status = checked(connection, xcb_change_property_checked(connection, XCB_PROP_MODE_REPLACE,
            id, caps.deepin, XCB_ATOM_CARDINAL, 32, 6, values));
        if (!status)
            return status;
    }
    if (caps.kde != XCB_ATOM_NONE) {
        const auto status = checked(connection, xcb_change_property_checked(connection, XCB_PROP_MODE_REPLACE,
            id, caps.kde, XCB_ATOM_CARDINAL, 32, 4, values));
        if (!status) {
            if (previousDeepin) {
                const auto restored = checked(connection, previousDeepin->type == XCB_ATOM_NONE
                    ? xcb_delete_property_checked(connection, id, caps.deepin)
                    : xcb_change_property_checked(connection, XCB_PROP_MODE_REPLACE, id, caps.deepin,
                        previousDeepin->type, previousDeepin->format, previousDeepin->value_len,
                        xcb_get_property_value(previousDeepin.get())));
                if (!restored)
                    return {Code::Failed, status.message + QStringLiteral("; cannot restore the previous blur property: ") + restored.message};
            }
            return status;
        }
    }
    return {};
}

Status blurX11(QWindow &window)
{
    auto *connection = xConnection();
    if (!connection)
        return {Code::Unsupported, QStringLiteral("Qt has no native X11 connection")};
    if (xcb_connection_has_error(connection))
        return {Code::Failed, QStringLiteral("The X11 connection was lost")};
    if (window.handle())
        return applyBlurX11(connection, window, false);

    const auto screens = xcb_setup_roots_iterator(xcb_get_setup(connection));
    if (!screens.rem)
        return {Code::Failed, QStringLiteral("The X11 connection has no screens")};
    xcb_window_t root = screens.data->root;
    if (screens.rem > 1) {
        // Qt screens can be RandR outputs sharing a root, not X screen indices.
        // Public Qt has no X11 root accessor. Resolve only the ambiguous case
        // using a separate, unmapped window on the caller's chosen Qt screen.
        QWindow probe(window.screen());
        probe.create();
        if (!probe.handle())
            return {Code::Failed, QStringLiteral("Cannot resolve the window's X11 screen")};
        if (const auto status = nativeRoot(connection, xcb_window_t(probe.winId()), root); !status)
            return status;
    }
    if (const auto caps = capability(connection, root); !caps.status)
        return caps.status;

    const QSurfaceFormat originalFormat = window.requestedFormat();
    auto rollback = qScopeGuard([&] {
        window.destroy();
        window.setFormat(originalFormat);
    });
    QSurfaceFormat format = originalFormat;
    format.setAlphaBufferSize(8);
    window.setFormat(format);
    window.create();
    if (!window.handle())
        return {Code::Failed, QStringLiteral("Cannot create the X11 blur surface")};
    // Surface creation invokes application event filters. Recheck the actual
    // root and advertisement in case the screen or compositor changed there.
    const auto status = applyBlurX11(connection, window, true);
    if (status)
        rollback.dismiss();
    return status;
}

struct TrackedWindow {
    bool blur = false;
    bool frameManaged = false;
    bool frameless = false;
    QMetaObject::Connection destroyed;
};

class LinuxEffects final : public QObject, public WindowEffects {
public:
    ~LinuxEffects() override
    {
        const auto windows = windows_.keys();
        for (QWindow *window : windows) {
            if (windows_.value(window).blur)
                setBackdrop(*window, Backdrop::None);
        }
        for (auto it = windows_.cbegin(); it != windows_.cend(); ++it) {
            it.key()->removeEventFilter(this);
            disconnect(it->destroyed);
        }
    }
    Status setFrameless(QWindow &window, bool enabled) override
    {
        if (const auto status = detail::framePolicy(window, enabled); !status)
            return status;
#ifdef GXDE_HAVE_BERNESE
        if (QGuiApplication::platformName().startsWith(QLatin1String("wayland"))) {
            auto &state = watch(window);
            state.frameManaged = true;
            state.frameless = enabled;
            // Qt handles xdg-decoration normally; GXDE's dde-shell additionally
            // suppresses its compositor titlebar only after the surface exists.
            if (window.handle() && window.isVisible())
                bernese::window_effects::SetNoTitleBar(&window, enabled);
        }
#endif
        return {};
    }
    Status setBackdrop(QWindow &window, Backdrop backdrop) override
    {
        if (const auto status = detail::windowAccess(window); !status)
            return status;
        if (backdrop != Backdrop::None && backdrop != Backdrop::Blur && backdrop != Backdrop::Mica)
            return {Code::Invalid, QStringLiteral("Unknown backdrop")};
        if (backdrop == Backdrop::Mica)
            return {Code::Unsupported, QStringLiteral("Mica is a Windows system material; Linux has no equivalent protocol")};
        const QString platform = QGuiApplication::platformName();
        Status result;
        if (platform == QLatin1String("xcb")) {
            result = backdrop == Backdrop::None ? clearX11(window) : blurX11(window);
        } else if (platform.startsWith(QLatin1String("wayland"))) {
            if (backdrop == Backdrop::None && !windows_.value(&window).blur)
                return {};
#ifdef GXDE_HAVE_BERNESE
            if (backdrop == Backdrop::None) {
                if (window.handle() && window.isVisible() && !bernese::window_effects::ClearBlurBehind(&window))
                    result = {Code::Failed, QStringLiteral("The compositor did not accept blur removal")};
            } else if (!bernese::window_effects::IsBlurBehindSupported()) {
                result = {Code::Unsupported, QStringLiteral("The Wayland compositor does not advertise org_kde_kwin_blur_manager")};
            } else if (!window.handle() || !window.isVisible()) {
                result = {Code::Invalid, QStringLiteral("Wayland blur requires a shown native surface with an alpha buffer")};
            } else if (window.format().alphaBufferSize() <= 0) {
                result = {Code::Invalid, QStringLiteral("Request an alpha buffer before creating the Wayland surface")};
            } else if (!bernese::window_effects::SetBlurBehind(&window)) {
                result = {Code::Failed, QStringLiteral("The compositor did not accept the Wayland blur request")};
            }
#else
            result = {Code::Unsupported, QStringLiteral("Wayland blur requires the optional GXDE Bernese Qt6 backend and a compositor blur protocol")};
#endif
        } else if (backdrop != Backdrop::None) {
            result = {Code::Unsupported, QStringLiteral("This Qt platform has no native backdrop backend")};
        }
        if (!result)
            return result;
        if (backdrop == Backdrop::None) {
            auto it = windows_.find(&window);
            if (it != windows_.end()) {
                it->blur = false;
                if (!it->frameManaged) {
                    window.removeEventFilter(this);
                    disconnect(it->destroyed);
                    windows_.erase(it);
                }
            }
        } else {
            watch(window).blur = true;
        }
        return {};
    }
    bool startMove(QWindow &window) override { return detail::systemMove(window); }
    bool startResize(QWindow &window, Qt::Edges edges) override { return detail::systemResize(window, edges); }
protected:
    bool eventFilter(QObject *object, QEvent *event) override
    {
        auto *window = qobject_cast<QWindow *>(object);
        bool reapply = event->type() == QEvent::Resize || event->type() == QEvent::Show
            || event->type() == QEvent::ScreenChangeInternal;
        if (event->type() == QEvent::PlatformSurface)
            reapply = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType() == QPlatformSurfaceEvent::SurfaceCreated;
        if (window && reapply && windows_.contains(window)) {
            const QPointer<QWindow> guard(window);
            QTimer::singleShot(0, this, [this, guard] {
                if (!guard || !windows_.contains(guard.data()))
                    return;
                const auto state = windows_.value(guard.data());
#ifdef GXDE_HAVE_BERNESE
                if (state.frameManaged && guard->handle() && guard->isVisible())
                    bernese::window_effects::SetNoTitleBar(guard.data(), state.frameless);
#endif
                if (state.blur)
                    setBackdrop(*guard, Backdrop::Blur);
            });
        }
        return false;
    }
private:
    TrackedWindow &watch(QWindow &window)
    {
        auto it = windows_.find(&window);
        if (it == windows_.end()) {
            TrackedWindow state;
            state.destroyed = connect(&window, &QObject::destroyed, this,
                [this, key = &window] { windows_.remove(key); });
            window.installEventFilter(this);
            it = windows_.insert(&window, state);
        }
        return it.value();
    }
    QHash<QWindow *, TrackedWindow> windows_;
};
} // namespace

Status translucentWindowStatus(QWindow &window)
{
    if (const auto status = detail::windowAccess(window); !status)
        return status;
    const QString platform = QGuiApplication::platformName();
    const bool wayland = platform.startsWith(QLatin1String("wayland"));
    if (platform != QLatin1String("xcb") && !wayland)
        return {Code::Unsupported, QStringLiteral("This Qt platform has no native translucency backend")};
    // winId() can create a window. Guard it, and use format(), which reports
    // the existing native surface rather than a pre-creation alpha request.
    if (!window.handle())
        return {Code::Busy, QStringLiteral("Translucency requires an existing native surface")};
    if (wayland && !window.isVisible())
        return {Code::Busy, QStringLiteral("Translucency requires a shown Wayland surface")};
    if (window.format().alphaBufferSize() <= 0)
        return {Code::Invalid, QStringLiteral("The existing native surface has no alpha buffer")};
    // Wayland always composites. Qt can retain its platform window after a
    // hidden wl_surface is destroyed, hence the shown-surface guard above.
    // No blur protocol or desktop preference is evidence for composition.
    if (wayland)
        return {};
    auto *connection = xConnection();
    if (!connection)
        return {Code::Unsupported, QStringLiteral("Qt has no native X11 connection")};
    if (xcb_connection_has_error(connection))
        return {Code::Failed, QStringLiteral("The X11 connection was lost")};
    const auto id = xcb_window_t(window.winId());
    if (id == XCB_WINDOW_NONE)
        return {Code::Busy, QStringLiteral("Qt has no native X11 window")};
    xcb_window_t root = XCB_WINDOW_NONE;
    if (const auto status = nativeRoot(connection, id, root); !status)
        return status;
    return compositionStatus(connection, root);
}

std::unique_ptr<WindowEffects> createWindowEffects() { return std::make_unique<LinuxEffects>(); }
} // namespace gxde::platform
