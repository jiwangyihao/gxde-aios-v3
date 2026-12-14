#pragma once

#include <gxde_platform/portal.h>
#include <functional>

namespace gxde::platform {
// Observe the existing Wayland task subscription. A state is known only for a
// unique activated handle with atomic fullscreen state (foreign-toplevel v2+).
// Unknown or revoked state is not a fullscreen exit. An empty connection means
// this is not the Wayland task backend; the caller can use its platform watcher.
QMetaObject::Connection observeForegroundFullscreen(ITaskWindows &tasks, QObject &context,
                                                   std::function<void(bool)> changed);
// Restore the host's hidden manual panel without activating it or starting a drag.
Status restoreWaylandPanel(QWindow &panel);
// Release only the passive role created for this window; never maps or requests focus.
bool releasePassiveWaylandPanel(QWindow &panel);
// Explicit user action, unlike restoration: allow the manual panel to take focus.
void activateManualPortal(QWindow &panel);
// Only X11 needs this warning. A client's ABOVE request is not a WM capability.
bool manualPortalAboveUnconfirmed(ITaskWindows &tasks);
QMetaObject::Connection observeManualPortalAbove(ITaskWindows &tasks, QObject &context,
                                                std::function<void()> changed);
} // namespace gxde::platform
