#pragma once

class QQuickWindow;

// Bind only the formal Portal. Diagnostics observe its own surface, never another window.
void bindWindowsPortalSurface(QQuickWindow &window);
