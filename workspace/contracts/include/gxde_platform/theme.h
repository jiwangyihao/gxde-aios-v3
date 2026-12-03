#pragma once

#include "status.h"
#include <QColor>
#include <QObject>
#include <QUrl>
#include <QWindow>
#include <memory>

namespace gxde::platform {
struct ThemeSnapshot { bool dark = false; QColor accent; QUrl wallpaper; };
class PlatformTheme : public QObject {
    Q_OBJECT
public:
    virtual ThemeSnapshot snapshot() const = 0;
Q_SIGNALS:
    void changed();
};
enum class Backdrop { None, Blur, Mica };
enum class DecorationScheme { FollowSystem, Light, Dark };
class WindowEffects {
public:
    virtual ~WindowEffects() = default;
    // Set the frame policy before showing the window. Unsupported backdrop is reported separately.
    virtual Status setFrameless(QWindow &window, bool enabled) = 0;
    virtual Status setBackdrop(QWindow &window, Backdrop backdrop) = 0;
    // For the designated top-level main window, on the GUI thread. Never creates a surface.
    // Reapply after SurfaceCreated and on preference changes; FollowSystem withdraws our override.
    // Ok acknowledges the native hint (or a no-op), not a change in the rendered title bar.
    Status setDecorationScheme(QWindow &window, DecorationScheme scheme);
    virtual bool startMove(QWindow &window) = 0;
    virtual bool startResize(QWindow &window, Qt::Edges edges) = 0;
};
std::unique_ptr<PlatformTheme> createPlatformTheme();
std::unique_ptr<WindowEffects> createWindowEffects();
} // namespace gxde::platform
