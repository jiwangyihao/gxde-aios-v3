#include "breeze_scheme.h"

#include <cstdlib>
#include <memory>
#ifdef GXDE_HAVE_FRAME_XRES
#include <QDBusConnectionInterface>
#include <QDBusMessage>
#include <QDBusReply>
#include <QFileInfo>
#include <QStandardPaths>
#include <xcb/res.h>
#endif

namespace gxde::platform::detail {
namespace {
template<class T> auto take(T *p) { return std::unique_ptr<T, decltype(&std::free)>(p, &std::free); }
#ifdef GXDE_HAVE_FRAME_XRES
xcb_window_t checkWindow(xcb_connection_t *c, xcb_window_t window, xcb_atom_t key)
{
    auto r = take(xcb_get_property_reply(c, xcb_get_property(c, false, window, key, XCB_ATOM_WINDOW, 0, 1), nullptr));
    if (!r || r->type != XCB_ATOM_WINDOW || r->format != 32 || r->value_len != 1 || r->bytes_after)
        return XCB_WINDOW_NONE;
    return *static_cast<const xcb_window_t *>(xcb_get_property_value(r.get()));
}

quint32 windowManagerPid(xcb_connection_t *c, xcb_window_t window)
{
    // EWMH self-check on the target screen. Do not trust a client-supplied _NET_WM_PID.
    constexpr char check[] = "_NET_SUPPORTING_WM_CHECK";
    auto atom = take(xcb_intern_atom_reply(c, xcb_intern_atom(c, true, sizeof(check) - 1, check), nullptr));
    if (!atom || !atom->atom) return 0;
    auto geom = take(xcb_get_geometry_reply(c, xcb_get_geometry(c, window), nullptr));
    if (!geom) return 0;
    const auto wm = checkWindow(c, geom->root, atom->atom);
    if (!wm || wm == geom->root || checkWindow(c, wm, atom->atom) != wm) return 0;
    const auto *ext = xcb_get_extension_data(c, &xcb_res_id);
    if (!ext || !ext->present) return 0;
    const auto version = take(xcb_res_query_version_reply(c, xcb_res_query_version(c, 1, 2), nullptr));
    if (!version || version->server_major < 1 || (version->server_major == 1 && version->server_minor < 2)) return 0;
    const xcb_res_client_id_spec_t spec{wm, XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID};
    const auto ids = take(xcb_res_query_client_ids_reply(c, xcb_res_query_client_ids(c, 1, &spec), nullptr));
    if (ids) {
        for (auto it = xcb_res_query_client_ids_ids_iterator(ids.get()); it.rem; xcb_res_client_id_value_next(&it)) {
            if (it.data->spec.mask == XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID && xcb_res_client_id_value_value_length(it.data) == 1)
                return *xcb_res_client_id_value_value(it.data);
        }
    }
    return 0;
}
#endif
} // namespace

QByteArray breezeSchemePath(xcb_connection_t *c, xcb_window_t window, DecorationScheme scheme)
{
#ifdef GXDE_HAVE_FRAME_XRES
    // KWin's X11Window reads a STRING path. Breeze::Decoration paints the resulting
    // per-window TitleBar color; other KWin plugins (notably Chameleon) need not.
    const QString name = scheme == DecorationScheme::Dark ? QStringLiteral("color-schemes/BreezeDark.colors")
                                                          : QStringLiteral("color-schemes/BreezeLight.colors");
    const QFileInfo file(QStandardPaths::locate(QStandardPaths::GenericDataLocation, name));
    if (!file.isFile() || !file.isReadable()) return {};
    const auto pid = windowManagerPid(c, window);
    if (!pid) return {};
    const auto bus = QDBusConnection::sessionBus();
    auto *iface = bus.interface();
    if (!iface) return {};
    const auto owner = iface->serviceOwner(QStringLiteral("org.kde.KWin"));
    if (!owner.isValid() || owner.value().isEmpty()) return {};
    const auto peer = iface->servicePid(owner.value());
    if (!peer.isValid() || peer.value() != pid) return {};
    // Address the verified unique owner, not whichever service wins a later name race.
    auto query = QDBusMessage::createMethodCall(owner.value(), QStringLiteral("/KWin"),
                                                QStringLiteral("org.kde.KWin"), QStringLiteral("supportInformation"));
    query.setAutoStartService(false);
    const QDBusReply<QString> report = bus.call(query, QDBus::Block, 350);
    if (report.isValid() && report.value().contains(QStringLiteral("\nDecoration\n==========\nPlugin: org.kde.breeze\n")))
        return file.canonicalFilePath().toUtf8();
#else
    Q_UNUSED(c)
    Q_UNUSED(window)
    Q_UNUSED(scheme)
#endif
    return {};
}

Status updateBreezeHint(xcb_connection_t *c, xcb_window_t window, const QByteArray &path,
                        std::optional<BreezeOverride> &owned)
{
    const bool withdraw = path.isEmpty();
    if (withdraw && !owned) return {};
    constexpr char name[] = "_KDE_NET_WM_COLOR_SCHEME";
    const auto atom = take(xcb_intern_atom_reply(c, xcb_intern_atom(c, false, sizeof(name) - 1, name), nullptr));
    if (!atom) return {Code::Failed, QStringLiteral("Cannot resolve KWin's window color property")};
    const auto key = atom->atom;
    const auto r = take(xcb_get_property_reply(c, xcb_get_property(c, false, window, key, XCB_GET_PROPERTY_TYPE_ANY, 0, 10000), nullptr));
    if (!r) return {Code::Failed, QStringLiteral("Cannot read the KWin window color property")};
    const bool present = r->type != XCB_ATOM_NONE;
    if (present && (r->type != XCB_ATOM_STRING || r->format != 8 || r->bytes_after))
        return {Code::Busy, QStringLiteral("Incompatible KWin window color property; left unchanged")};
    const QByteArrayView current(static_cast<const char *>(xcb_get_property_value(r.get())), xcb_get_property_value_length(r.get()));
    if (owned && (!present || current != owned->installed)) {
        owned.reset();
        return {Code::Busy, QStringLiteral("Another writer replaced the KWin window color property; left unchanged")};
    }
    if (!withdraw && present && current == path) return {}; // Do not adopt someone else's matching hint.
    xcb_void_cookie_t request;
    if (withdraw && !owned->original) {
        request = xcb_delete_property_checked(c, window, key);
    } else {
        const QByteArray &value = withdraw ? *owned->original : path;
        request = xcb_change_property_checked(c, XCB_PROP_MODE_REPLACE, window, key, XCB_ATOM_STRING, 8,
                                              uint32_t(value.size()), value.constData());
    }
    if (take(xcb_request_check(c, request)) || xcb_connection_has_error(c))
        return {Code::Failed, QStringLiteral("Cannot update the KWin window color property")};
    if (withdraw) owned.reset();
    else if (owned) owned->installed = path;
    else owned = BreezeOverride{present ? std::optional{current.toByteArray()} : std::nullopt, path};
    return {Code::Ok, QStringLiteral("KWin window decoration hint submitted; rendering is not confirmed")};
}
} // namespace gxde::platform::detail
