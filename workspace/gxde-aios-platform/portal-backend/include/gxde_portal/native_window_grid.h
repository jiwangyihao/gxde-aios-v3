#pragma once

#include <gxde_platform/portal.h>
#include <QMetaObject>
#include <functional>

namespace gxde::platform {
// Optional Linux UI-thread observation of this overlay's live native window grid.
// Subscribe just after createOverlayWindow: changed immediately receives the
// current state, then only transitions. True requires a current-owner BeginPortal
// grant and a successful native show; a passive fallback overlay is always false.
// The UI-thread context or overlay's destruction disconnects the subscription;
// QObject::disconnect also accepts the returned connection. Other implementations
// report false and return an empty connection. No grant is requested by observing.
QMetaObject::Connection observeNativeWindowGrid(IOverlayWindow &overlay, QObject *context,
                                               std::function<void(bool)> changed);
} // namespace gxde::platform
