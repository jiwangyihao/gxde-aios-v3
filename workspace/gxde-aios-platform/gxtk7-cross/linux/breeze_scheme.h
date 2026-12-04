#pragma once

#include <gxde_platform/theme.h>
#include <xcb/xcb.h>
#include <optional>

namespace gxde::platform::detail {
struct BreezeOverride {
    std::optional<QByteArray> original;
    QByteArray installed;
};

// Empty when the decorator on this surface's X screen or its color file cannot be verified.
QByteArray breezeSchemePath(xcb_connection_t *connection, xcb_window_t window, DecorationScheme scheme);
Status updateBreezeHint(xcb_connection_t *connection, xcb_window_t window, const QByteArray &path,
                        std::optional<BreezeOverride> &owned);
} // namespace gxde::platform::detail
