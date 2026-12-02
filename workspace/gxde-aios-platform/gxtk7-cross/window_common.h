#pragma once

#include <gxde_platform/theme.h>
#include <QGuiApplication>
#include <QPalette>
#include <QStyleHints>
#include <QThread>
#include <utility>

namespace gxde::platform::detail {

inline ThemeSnapshot paletteTheme()
{
    ThemeSnapshot result;
    const QPalette palette = QGuiApplication::palette();
    result.dark = palette.color(QPalette::Window).lightnessF()
        < palette.color(QPalette::WindowText).lightnessF();
#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0)
    if (qGuiApp && QGuiApplication::styleHints()->colorScheme() != Qt::ColorScheme::Unknown)
        result.dark = QGuiApplication::styleHints()->colorScheme() == Qt::ColorScheme::Dark;
#endif
    result.accent = palette.color(QPalette::Highlight);
    return result;
}

class ThemeState : public PlatformTheme {
public:
    ThemeSnapshot snapshot() const final { return value_; }
protected:
    void publish(ThemeSnapshot next)
    {
        if (value_.dark == next.dark && value_.accent == next.accent && value_.wallpaper == next.wallpaper)
            return;
        value_ = std::move(next);
        Q_EMIT changed();
    }
private:
    ThemeSnapshot value_;
};

inline Status windowAccess(const QWindow &window)
{
    if (!qGuiApp || QThread::currentThread() != qGuiApp->thread()
        || window.thread() != qGuiApp->thread())
        return {Code::Invalid, QStringLiteral("Window effects require the GUI thread")};
    if (!window.isTopLevel())
        return {Code::Invalid, QStringLiteral("Window effects require a top-level window")};
    return {};
}

inline Status framePolicy(QWindow &window, bool enabled)
{
    if (const Status status = windowAccess(window); !status)
        return status;
    if (window.flags().testFlag(Qt::FramelessWindowHint) == enabled)
        return {};
    if (window.isVisible())
        return {Code::Busy, QStringLiteral("Set the frame policy before showing the window")};
    window.setFlag(Qt::FramelessWindowHint, enabled);
    return {};
}

inline bool systemMove(QWindow &window)
{
    return bool(windowAccess(window)) && window.isVisible()
        && window.visibility() != QWindow::FullScreen && window.startSystemMove();
}

inline bool systemResize(QWindow &window, Qt::Edges edges)
{
    if (!windowAccess(window) || !window.isVisible()
        || window.visibility() == QWindow::FullScreen || window.visibility() == QWindow::Maximized)
        return false;
    const Qt::Edges horizontal = edges & (Qt::LeftEdge | Qt::RightEdge);
    const Qt::Edges vertical = edges & (Qt::TopEdge | Qt::BottomEdge);
    if (!edges || (edges & ~(Qt::LeftEdge | Qt::RightEdge | Qt::TopEdge | Qt::BottomEdge))
        || horizontal == (Qt::LeftEdge | Qt::RightEdge)
        || vertical == (Qt::TopEdge | Qt::BottomEdge))
        return false;
    if ((horizontal && window.minimumWidth() >= window.maximumWidth())
        || (vertical && window.minimumHeight() >= window.maximumHeight()))
        return false;
    // Qt retains the initiating Wayland serial and the native interactive loop.
    // Never emulate this with global mouse input or manual geometry changes.
    return window.startSystemResize(edges);
}

} // namespace gxde::platform::detail
