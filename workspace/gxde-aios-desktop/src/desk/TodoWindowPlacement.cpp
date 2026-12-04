#include "TodoWindowPlacement.h"
#include <gxde_platform/theme.h>

#include <QEvent>
#include <QGuiApplication>
#include <QPlatformSurfaceEvent>
#include <QScreen>
#include <QSurfaceFormat>
#include <QWindow>
#include <algorithm>
#include <utility>

namespace {
// All rectangles are in Qt global logical coordinates. Keep a still-present
// saved screen; if it disappeared, use the window's current screen.
QScreen *restoreScreen(const QRect &saved, QScreen *current)
{
    const auto overlap = [&saved](QScreen *screen) -> qint64 {
        if (!screen) return 0;
        const auto r = screen->geometry().intersected(saved);
        return qint64(r.width()) * r.height();
    };
    auto best = overlap(current);
    for (auto *screen : QGuiApplication::screens()) {
        const auto area = overlap(screen);
        if (area > best) { best = area; current = screen; }
    }
    return current;
}

QRect fitClient(const QWindow &window, const QRect &client, const QRect &work)
{
    const auto space = work.marginsRemoved(window.frameMargins());
    if (space.isEmpty()) return {};
    const auto size = client.size().boundedTo(space.size()).boundedTo(window.maximumSize()).expandedTo(window.minimumSize());
    // If even the native minimum does not fit, keep the title/leading edge
    // accessible; such a partial frame is never persisted as a valid placement.
    // A fractional-scale WM can round native size and origin independently. One
    // logical unit at the far edge keeps the last native pixel inside the work area.
    const auto scale = window.devicePixelRatio();
    const int inset = qFuzzyCompare(scale, qreal(qRound(scale))) ? 0 : 1;
    const auto x = std::clamp(client.x(), space.x(), space.x() + std::max(0, space.width() - size.width() - inset));
    const auto y = std::clamp(client.y(), space.y(), space.y() + std::max(0, space.height() - size.height() - inset));
    return QRect(QPoint(x, y), size);
}
}

TodoWindowPlacement::TodoWindowPlacement(QObject *parent)
    : QObject(parent), m_effects(gxde::platform::createWindowEffects())
{
    m_fit.setSingleShot(true);
    m_save.setSingleShot(true);
    m_save.setInterval(300);
    // The effects contract has no composition-change signal. Probe only while this
    // Todo is exposed; a compositor can exit or return without remapping the client.
    m_compositionCheck.setInterval(1500);
    m_compositionCheck.setTimerType(Qt::VeryCoarseTimer);
    connect(&m_compositionCheck, &QTimer::timeout, this, &TodoWindowPlacement::updateBackdrop);
    connect(&m_fit, &QTimer::timeout, this, [this] { updateBackdrop(); reconcile(false); });
    connect(&m_save, &QTimer::timeout, this, [this] { reconcile(true); });
}

TodoWindowPlacement::~TodoWindowPlacement() = default;

bool TodoWindowPlacement::startMove()
{
    return m_window && m_effects->startMove(*m_window);
}

void TodoWindowPlacement::setBackdropActive(bool active)
{
    if (m_backdropActive != active) {
        m_backdropActive = active;
        emit backdropActiveChanged();
    }
}

void TodoWindowPlacement::clearBackdrop()
{
    m_compositionCheck.stop();
    if (std::exchange(m_blurApplied, false) && m_window && m_window->handle())
        m_effects->setBackdrop(*m_window, gxde::platform::Backdrop::None);
    setBackdropActive(false);
}

void TodoWindowPlacement::updateBackdrop()
{
    using namespace gxde::platform;
    if (!m_window || !m_window->handle() || !m_window->isVisible() || !m_window->isExposed()
        || m_window->visibility() == QWindow::Minimized) {
        clearBackdrop();
        return;
    }
    if (!m_compositionCheck.isActive()) m_compositionCheck.start();
    if (!translucentWindowStatus(*m_window)) {
        if (std::exchange(m_blurApplied, false)) m_effects->setBackdrop(*m_window, Backdrop::None);
        setBackdropActive(false);
        return;
    }
    if (m_backdropActive) return;
    const auto blur = m_effects->setBackdrop(*m_window, Backdrop::Blur);
    m_blurApplied = bool(blur);
    // A basic compositor can blend the client even without a native blur protocol.
    setBackdropActive(m_blurApplied || blur.code == Code::Unsupported);
}

void TodoWindowPlacement::restore(QWindow *window, const QVariantMap &saved)
{
    Q_ASSERT(window && !m_window);
    m_window = window;
    if (!window->handle()) {
        auto format = window->requestedFormat();
        if (format.alphaBufferSize() < 8) {
            format.setAlphaBufferSize(8);
            window->setFormat(format); // Only this Todo; do not create a native handle here.
        }
    }
    window->installEventFilter(this);
    connect(window, &QWindow::screenChanged, this, &TodoWindowPlacement::watchScreen);
    watchScreen(window->screen());
    m_restore = QRect(saved.value("x").toInt(), saved.value("y").toInt(),
                      saved.value("width").toInt(), saved.value("height").toInt());
    if (m_restore.isEmpty()) return; // First launch: let the WM choose the initial position.
    if (auto *screen = restoreScreen(m_restore, window->screen())) {
        if (window->screen() != screen) window->setScreen(screen);
        const auto target = fitClient(*window, m_restore, screen->availableGeometry());
        if (target.isValid()) window->setGeometry(target);
    }
    // Decorations may not exist until the WM maps the window. Keep the original
    // client rectangle for a single post-expose fit with the measured margins.
}

void TodoWindowPlacement::watchScreen(QScreen *screen)
{
    if (m_screen) disconnect(m_screen, nullptr, this, nullptr);
    clearBackdrop();
    m_screen = screen;
    if (screen) {
        connect(screen, &QScreen::availableGeometryChanged, this, &TodoWindowPlacement::layoutChanged);
        connect(screen, &QScreen::geometryChanged, this, &TodoWindowPlacement::layoutChanged);
    }
    layoutChanged();
}

void TodoWindowPlacement::layoutChanged()
{
    m_requested = {};
    if (!m_window || !m_window->isVisible()) return;
    m_fit.start(); // Coalesce related screen/WM notifications outside their event handler.
    m_save.start();
}

bool TodoWindowPlacement::eventFilter(QObject *, QEvent *event)
{
    switch (event->type()) {
    case QEvent::PlatformSurface:
        if (static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType() == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed)
            clearBackdrop();
        else
            layoutChanged();
        break;
    case QEvent::ThemeChange:
        if (m_window && m_window->isVisible()) m_fit.start();
        break;
    case QEvent::Expose:
    case QEvent::Show:
    case QEvent::WindowStateChange:
    case QEvent::DevicePixelRatioChange:
        layoutChanged();
        break;
    case QEvent::Move:
    case QEvent::Resize:
        if (m_window && m_window->isVisible()) m_save.start();
        break;
    case QEvent::Hide:
        clearBackdrop();
        m_fit.stop();
        m_save.stop();
        break;
    default: break;
    }
    return false;
}

void TodoWindowPlacement::reconcile(bool save)
{
    if (!m_window || !m_screen || !m_window->isExposed() || m_window->visibility() != QWindow::Windowed) return;
    const auto work = m_screen->availableGeometry();
    if (work.isEmpty()) return;
    const auto actual = m_window->geometry();
    const auto preferred = std::exchange(m_restore, QRect{});
    const auto target = fitClient(*m_window, preferred.isValid() ? preferred : actual, work);
    if (!target.isValid()) return;
    if (target != actual) {
        if (target != m_requested) {
            m_requested = target;
            m_window->setGeometry(target);
            // A newly mapped panel can cover the relocated client even within
            // the announced work area. Reassert only its existing foreground layer.
            if (QGuiApplication::focusWindow() == m_window && m_window->flags().testFlag(Qt::WindowStaysOnTopHint))
                m_window->raise();
            m_save.start(); // Read back when native configure/move/resize has settled.
        }
        return;
    }
    m_requested = {};
    if (save) saveBeforeHide();
}

void TodoWindowPlacement::saveBeforeHide()
{
    if (!m_window || !m_screen || !m_window->isExposed() || m_window->visibility() != QWindow::Windowed) return;
    if (m_restore.isValid() || (m_requested.isValid() && m_requested != m_window->geometry())) return;
    if (m_screen->availableGeometry().contains(m_window->frameGeometry()))
        emit geometrySettled(m_window->geometry());
}
