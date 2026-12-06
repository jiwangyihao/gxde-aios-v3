#pragma once

#include <gxde_platform/portal.h>

namespace gxde::platform {
// Optional Linux GUI-thread check for delayed drag popups, not an overlay grant.
// Uses the selected source's lifecycle; native X11 also rechecks owner and buttons.
// Other watcher implementations and unavailable X11 metadata return false.
bool dragPopupStillActive(const IDragWatcher &watcher);
} // namespace gxde::platform
