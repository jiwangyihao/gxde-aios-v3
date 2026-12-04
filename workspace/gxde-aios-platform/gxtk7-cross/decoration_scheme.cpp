#include "window_common.h"

#if defined(Q_OS_LINUX) && defined(QT_FEATURE_xcb) && QT_FEATURE_xcb == 1
#include "linux/breeze_scheme.h"
#include <QPlatformSurfaceEvent>
#include <QtEndian>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <cstdlib>
#include <cstring>
#include <optional>
#endif

namespace gxde::platform {
#if defined(Q_OS_LINUX) && defined(QT_FEATURE_xcb) && QT_FEATURE_xcb == 1
namespace {
// GXDE-OS/gxde-kwin-x11@bf0e0ca4: DecorationBridge::updateDeepinSupport,
// X11Window::readDeepinWindowTheme, Chameleon::updateTheme. The short names
// select a variant of the current decoration family, not a new system theme.
constexpr char capability[] = "_DEEPIN_CHAMELEON";
constexpr char setting[] = "_XSETTINGS_SETTINGS";
constexpr int maxBytes = 65536; // KWin reads at most 16384 four-byte units.
constexpr char emptyHeader[12] = {}; // little-endian, serial 0, no records

template<class T> auto reply(T *p) { return std::unique_ptr<T, decltype(&std::free)>(p, &std::free); }
template<class T> T load(const char *p, bool little)
{
    return little ? qFromLittleEndian<T>(p) : qFromBigEndian<T>(p);
}
template<class T> void store(char *p, T value, bool little)
{
    if (little) qToLittleEndian(value, p); else qToBigEndian(value, p);
}
int padded(int size) { return (size + 3) & ~3; }

struct Settings {
    bool little = true;
    quint32 serial = 0, count = 0, themeSerial = 0;
    int start = -1, end = -1;
    QByteArrayView theme;

    bool parse(QByteArrayView data)
    {
        const auto size = data.size();
        if (size < 12 || size > maxBytes || (data[0] != 0 && data[0] != 1)) return false;
        little = data[0] == 0;
        const char *p = data.data();
        serial = load<quint32>(p + 4, little);
        count = load<quint32>(p + 8, little);
        int at = 12;
        for (quint32 index = 0; index < count; ++index) {
            if (size - at < 4) return false;
            const int record = at, type = uchar(p[at]);
            const int nameLen = load<quint16>(p + at + 2, little);
            at += 4;
            if (size - at < padded(nameLen) + 4) return false;
            const bool isTheme = QByteArrayView(p + at, nameLen) == "theme";
            at += padded(nameLen);
            const quint32 change = load<quint32>(p + at, little);
            at += 4;
            if (isTheme && (type != 1 || start >= 0)) return false;
            if (type == 1) {
                if (size - at < 4) return false;
                const quint32 valueLen = load<quint32>(p + at, little);
                at += 4;
                if (valueLen > quint32(size - at) || padded(int(valueLen)) > size - at) return false;
                if (isTheme) {
                    start = record;
                    end = at + padded(int(valueLen));
                    theme = QByteArrayView(p + at, valueLen);
                    themeSerial = change;
                }
                at += padded(int(valueLen));
            } else {
                const int width = type == 0 ? 4 : type == 2 ? 8 : 0; // integer or color
                if (!width || size - at < width) return false;
                at += width;
            }
        }
        return at == size;
    }
};

QByteArray themeRecord(QByteArrayView value, quint32 serial, bool little)
{
    QByteArray out(20 + padded(int(value.size())), '\0');
    out[0] = 1; // XSettings string
    store<quint16>(out.data() + 2, 5, little);
    std::memcpy(out.data() + 4, "theme", 5);
    store(out.data() + 12, serial, little);
    store(out.data() + 16, quint32(value.size()), little);
    if (!value.empty()) std::memcpy(out.data() + 20, value.data(), size_t(value.size()));
    return out;
}

struct Saved {
    bool hadDocument;
    std::optional<QByteArray> original;
    QByteArray installed;
    quint32 serial;
};
class WindowOverride final : public QObject {
public:
    explicit WindowOverride(QWindow &window) : QObject(&window) { window.installEventFilter(this); }
    std::optional<Saved> saved;
    std::optional<detail::BreezeOverride> breeze;
    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::PlatformSurface && static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType()
                == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed) {
            saved.reset(); // Even a subsequently reused XID is a different surface.
            breeze.reset();
        }
        return false;
    }
};

Status xFailure() { return {Code::Failed, QStringLiteral("Cannot access the X11 decoration hint")}; }
Status atom(xcb_connection_t *c, const char *name, bool existingOnly, xcb_atom_t &id)
{
    const auto a = reply(xcb_intern_atom_reply(c, xcb_intern_atom(c, existingOnly, uint16_t(std::strlen(name)), name), nullptr));
    if (!a) return xFailure();
    id = a->atom;
    return {};
}
Status checkDecorator(xcb_connection_t *c, xcb_window_t id)
{
    xcb_atom_t supported = XCB_ATOM_NONE, chameleon = XCB_ATOM_NONE;
    if (auto s = atom(c, "_NET_SUPPORTED", true, supported); !s) return s;
    if (auto s = atom(c, capability, true, chameleon); !s) return s;
    if (supported && chameleon) {
        const auto geometry = reply(xcb_get_geometry_reply(c, xcb_get_geometry(c, id), nullptr));
        if (!geometry) return xFailure();
        const auto caps = reply(xcb_get_property_reply(c, xcb_get_property(c, false, geometry->root,
            supported, XCB_ATOM_ATOM, 0, maxBytes / 4), nullptr));
        if (!caps) return xFailure();
        if (caps->type == XCB_ATOM_ATOM && caps->format == 32) {
            const auto *values = static_cast<const xcb_atom_t *>(xcb_get_property_value(caps.get()));
            for (quint32 i = 0; i < caps->value_len; ++i) if (values[i] == chameleon) return {};
        }
    }
    // The older _DEEPIN_CHAMELEON_THEME and generic KWin blur atoms do not
    // establish that this decorator consumes a per-window variant.
    return {Code::Unsupported, QStringLiteral("The X11 decorator does not advertise the GXDE per-window theme protocol")};
}

Status applyChameleon(QWindow &window, WindowOverride *state, xcb_connection_t *c, xcb_window_t id, DecorationScheme scheme)
{
    const bool withdraw = scheme == DecorationScheme::FollowSystem;
    Saved *saved = state && state->saved ? &*state->saved : nullptr;
    if (withdraw && !saved) return {};
    xcb_atom_t key = XCB_ATOM_NONE;
    if (auto s = atom(c, setting, false, key); !s) return s;
    const auto current = reply(xcb_get_property_reply(c, xcb_get_property(c, false, id, key,
        XCB_GET_PROPERTY_TYPE_ANY, 0, maxBytes / 4), nullptr));
    if (!current) return xFailure();
    const bool present = current->type != XCB_ATOM_NONE;
    Settings doc;
    const QByteArrayView bytes = present
        ? QByteArrayView(static_cast<const char *>(xcb_get_property_value(current.get())), xcb_get_property_value_length(current.get()))
        : QByteArrayView(emptyHeader, sizeof(emptyHeader));
    if ((present && (current->type != key || current->format != 8 || current->bytes_after)) || !doc.parse(bytes))
        return {Code::Busy, QStringLiteral("Window has incompatible or incomplete XSettings; left unchanged")};
    if (saved && (doc.start < 0 || doc.theme != saved->installed || doc.themeSerial != saved->serial)) {
        state->saved.reset();
        return {Code::Busy, QStringLiteral("Another writer replaced the window decoration theme; left unchanged")};
    }
    const bool remove = withdraw && !saved->original.has_value();
    const QByteArrayView wanted = withdraw ? (remove ? QByteArrayView() : QByteArrayView(*saved->original))
        : (scheme == DecorationScheme::Dark ? QByteArrayView("dark") : QByteArrayView("light"));
    if (!withdraw && doc.start >= 0 && doc.theme == wanted)
        return {Code::Ok, QStringLiteral("The matching window hint is already present; rendering is not confirmed")};
    const quint32 serial = doc.serial + 1;
    const quint32 count = remove ? doc.count - 1 : doc.count + (doc.start < 0 ? 1u : 0u);
    xcb_void_cookie_t write;
    if (remove && !count && !saved->hadDocument) {
        write = xcb_delete_property_checked(c, id, key);
    } else {
        const QByteArray entry = remove ? QByteArray() : themeRecord(wanted, serial, doc.little);
        if (bytes.size() - (doc.end - doc.start) + entry.size() > maxBytes)
            return {Code::Busy, QStringLiteral("Window XSettings would exceed the decorator's read limit")};
        QByteArray next = bytes.toByteArray();
        next.replace(doc.start < 0 ? next.size() : doc.start, doc.end - doc.start, entry);
        store(next.data() + 4, serial, doc.little);
        store(next.data() + 8, count, doc.little);
        write = xcb_change_property_checked(c, XCB_PROP_MODE_REPLACE, id, key, key, 8, uint32_t(next.size()), next.constData());
    }
    if (reply(xcb_request_check(c, write)) || xcb_connection_has_error(c)) return xFailure();
    if (withdraw) {
        state->saved.reset();
    } else {
        if (!state) state = new WindowOverride(window);
        if (!saved) state->saved = Saved{present, doc.start < 0 ? std::nullopt : std::optional{doc.theme.toByteArray()}, {}, 0};
        state->saved->installed = wanted.toByteArray();
        state->saved->serial = serial;
    }
    return {Code::Ok, QStringLiteral("Window decoration hint submitted; rendering is not confirmed")};
}

Status requestX11(QWindow &window, DecorationScheme scheme)
{
    WindowOverride *state = nullptr;
    for (auto *child : window.children()) {
        if ((state = dynamic_cast<WindowOverride *>(child))) break;
    }
    const bool withdraw = scheme == DecorationScheme::FollowSystem;
    if (withdraw && (!state || (!state->saved && !state->breeze))) return {};
    auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
    auto *c = native ? native->connection() : nullptr;
    if (!c || xcb_connection_has_error(c)) return xFailure();
    const auto id = xcb_window_t(window.winId()); // caller already has a surface
    if (withdraw) {
        if (state->breeze) return detail::updateBreezeHint(c, id, {}, state->breeze);
        return applyChameleon(window, state, c, id, scheme);
    }
    const Status chameleon = checkDecorator(c, id);
    if (chameleon) {
        if (state && state->breeze) {
            if (const auto s = detail::updateBreezeHint(c, id, {}, state->breeze); !s) return s;
        }
        return applyChameleon(window, state, c, id, scheme);
    }
    if (chameleon.code != Code::Unsupported) return chameleon;
    if (state && state->saved) {
        if (const auto s = applyChameleon(window, state, c, id, DecorationScheme::FollowSystem); !s) return s;
    }
    const QByteArray path = detail::breezeSchemePath(c, id, scheme);
    if (path.isEmpty()) {
        if (state && state->breeze) {
            if (const auto s = detail::updateBreezeHint(c, id, {}, state->breeze); !s) return s;
        }
        return {Code::Unsupported, QStringLiteral("No verified per-window decoration scheme on this X11 screen")};
    }
    std::optional<detail::BreezeOverride> first;
    const Status result = detail::updateBreezeHint(c, id, path, state ? state->breeze : first);
    if (first) {
        state = new WindowOverride(window);
        state->breeze = std::move(first);
    }
    return result;
}
} // namespace
#endif

Status WindowEffects::setDecorationScheme(QWindow &window, DecorationScheme scheme)
{
    if (const auto s = detail::windowAccess(window); !s) return s;
    if (window.type() != Qt::Window || window.transientParent())
        return {Code::Invalid, QStringLiteral("Decoration scheme is only for the designated normal top-level window")};
    if (scheme != DecorationScheme::FollowSystem && scheme != DecorationScheme::Light && scheme != DecorationScheme::Dark)
        return {Code::Invalid, QStringLiteral("Unknown window decoration scheme")};
    if (!window.handle()) {
        if (scheme == DecorationScheme::FollowSystem) return {};
        return {Code::Busy, QStringLiteral("Create the native surface before requesting a decoration scheme")};
    }
#if defined(Q_OS_LINUX) && defined(QT_FEATURE_xcb) && QT_FEATURE_xcb == 1
    if (QGuiApplication::platformName() == QLatin1String("xcb")) return requestX11(window, scheme);
#endif
    if (scheme == DecorationScheme::FollowSystem) return {}; // no override on these backends
    return {Code::Unsupported, QStringLiteral("This backend has no verified per-window decoration scheme protocol")};
}
} // namespace gxde::platform
