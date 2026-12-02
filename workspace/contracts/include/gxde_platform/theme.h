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
class WindowEffects {
public:
    virtual ~WindowEffects() = default;
    // Set the frame policy before showing the window. Unsupported backdrop is reported separately.
    virtual Status setFrameless(QWindow &window, bool enabled) = 0;
    virtual Status setBackdrop(QWindow &window, Backdrop backdrop) = 0;
    virtual bool startMove(QWindow &window) = 0;
    virtual bool startResize(QWindow &window, Qt::Edges edges) = 0;
};
std::unique_ptr<PlatformTheme> createPlatformTheme();
std::unique_ptr<WindowEffects> createWindowEffects();
} // namespace gxde::platform
