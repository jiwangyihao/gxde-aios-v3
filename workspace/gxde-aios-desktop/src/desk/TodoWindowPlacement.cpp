#include "TodoWindowPlacement.h"
#include "TodoPlacementGeometry_p.h"
#include <gxde_platform/theme.h>

#include <QEvent>
#include <QGuiApplication>
#include <QKeyEvent>
#include <QPlatformSurfaceEvent>
#include <QScreen>
#include <QSurfaceFormat>
#include <QWindow>
#include <utility>

namespace {
QRect workArea(const QScreen &screen)
{
    const auto area = screen.availableGeometry();
    const auto platform = QGuiApplication::platformName();
    return platform == QStringLiteral("xcb") || platform == QStringLiteral("dxcb")
        ? TodoPlacementGeometry::xcbWorkArea(area, screen.geometry().topLeft(), screen.devicePixelRatio())
        : area;
}

QScreen *placementScreen(const QRect &frame, QScreen *current)
{
    auto *best = current ? current : QGuiApplication::primaryScreen();
    if (!best) return nullptr;
    const auto overlap = [&frame](const QRect &area) -> qint64 {
        const QRect part = frame.intersected(area);
        return qint64(part.width()) * part.height();
    };
    const auto initial = workArea(*best);
    if (initial.contains(frame)) return best;
    auto bestArea = overlap(initial);
    for (auto *screen : best->virtualSiblings()) {
        if (screen == current) continue;
        const auto area = workArea(*screen);
        if (area.contains(frame)) return screen;
        const auto size = overlap(area);
        if (size > bestArea) { best = screen; bestArea = size; }
    }
    return best;
}

QRect fitClient(const QWindow &window, const QRect &client, const QScreen &screen)
{
    return TodoPlacementGeometry::fitClient(client, workArea(screen), window.frameMargins(),
                                            window.minimumSize(), window.maximumSize(), screen.devicePixelRatio());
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
    connect(&m_fit, &QTimer::timeout, this, [this] { updateBackdrop(); reconcile(false); fitEditor(); });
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
    applyRestore();
}

void TodoWindowPlacement::applyRestore()
{
    if (m_restore.isEmpty()) return; // First launch: let the WM choose the initial position.
    if (auto *screen = placementScreen(m_restore.marginsAdded(m_window->frameMargins()), m_window->screen())) {
        if (m_window->screen() != screen) m_window->setScreen(screen);
        const auto target = fitClient(*m_window, m_restore, *screen);
        // Even an unchanged rectangle tells Qt this position is explicit, not WM-selected.
        if (target.isValid()) m_window->setGeometry(target);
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

void TodoWindowPlacement::watchEditor(QWindow *window)
{
    if (window == m_window) window = nullptr; // An in-window popup has no independent frame.
    if (m_editor == window) return;
    if (m_editor) m_editor->removeEventFilter(this);
    m_editor = window;
    if (m_editor) {
        m_editor->installEventFilter(this);
        m_fit.start();
    }
}

void TodoWindowPlacement::fitEditor()
{
    if (!m_editor || !m_editor->isExposed() || !m_window || !m_window->screen()) return;
    const QRect actual = m_editor->geometry();
    QRect centered = actual;
    centered.moveCenter(m_window->geometry().center());
    const auto target = fitClient(*m_editor, centered, *m_window->screen());
    if (target.isValid() && target != actual) m_editor->setGeometry(target);
}

void TodoWindowPlacement::guardOpeningKey(int key)
{
    m_openingKey = key;
    m_openingRelease.reset();
}

bool TodoWindowPlacement::eventFilter(QObject *object, QEvent *event)
{
    if (object == m_editor) {
        switch (event->type()) {
        case QEvent::Expose:
        case QEvent::Move:
        case QEvent::Resize:
        case QEvent::DevicePixelRatioChange:
            m_fit.start(); // Run after Qt/WM have applied the transient's native geometry.
            break;
        default: break;
        }
        return false; // Never persist editor geometry as the Todo window's placement.
    }
    if (m_openingKey && (event->type() == QEvent::KeyPress || event->type() == QEvent::KeyRelease)) {
        const auto *key = static_cast<QKeyEvent *>(event);
        if (key->key() == m_openingKey) {
            // X11 can split an autorepeat release/press pair across event-loop turns.
            // Both halves have the same server time even when Qt reports a normal press.
            if (event->type() == QEvent::KeyRelease) {
                if (!key->isAutoRepeat()) m_openingRelease = key->timestamp();
            } else if (key->isAutoRepeat() || !m_openingRelease
                       || (key->timestamp() && key->timestamp() == *m_openingRelease)) {
                m_openingRelease.reset();
            } else {
                guardOpeningKey(0);
                return false; // A distinct press after release belongs to the focused control.
            }
            event->accept();
            return true;
        }
    }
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
    case QEvent::Show:
        if (m_lastPosition) {
            // Reuse the last settled origin, not the WM's unmapped coordinates.
            // The list's content can have changed size while it was hidden.
            m_restore = QRect(*m_lastPosition, m_window->size());
            applyRestore();
        }
        [[fallthrough]];
    case QEvent::Expose:
    case QEvent::WindowStateChange:
    case QEvent::DevicePixelRatioChange:
        layoutChanged();
        break;
    case QEvent::Move:
    case QEvent::Resize:
        if (m_editor) m_fit.start();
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
    if (!m_window || !m_window->isExposed() || m_window->visibility() != QWindow::Windowed) return;
    const auto actual = m_window->geometry();
    const auto preferred = m_restore.isValid() ? m_restore : actual;
    auto *screen = placementScreen(preferred.marginsAdded(m_window->frameMargins()), m_window->screen());
    if (!screen) return;
    const auto target = fitClient(*m_window, preferred, *screen);
    if (!target.isValid()) return;
    m_restore = {};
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
    const auto frame = m_window->frameGeometry();
    auto *screen = placementScreen(frame, m_window->screen());
    if (screen && workArea(*screen).contains(frame)) {
        const auto client = m_window->geometry();
        m_lastPosition = client.topLeft();
        emit geometrySettled(client);
    }
}
