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

// Read on the active-to-inactive edge. A named positive compositor reply is not
// independent proof that the destination read the bytes. No receipt is the default.
enum class NativeGridOutcome { Unconfirmed, TargetRejected, TargetAccepted, CloseAcknowledged };
NativeGridOutcome nativeGridOutcome(const IOverlayWindow &overlay);

// A mapped drag source cannot become a layer-shell overlay. Ask the compositor
// to own this gesture without mapping a panel. Only NotFound permits a local grid.
Status beginManualWindowGrid(IDragWatcher &watcher);
NativeGridOutcome finishManualWindowGrid(IDragWatcher &watcher);
} // namespace gxde::platform
