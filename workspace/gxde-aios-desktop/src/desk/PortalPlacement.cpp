#include "PortalPlacement.h"
#include "preferences/PreferenceTargetFile.h"

#include <QDir>
#include <QEvent>
#include <QGuiApplication>
#include <QScreen>
#include <QVariantMap>
#include <algorithm>

namespace {
const auto placementKey = QStringLiteral("panel/manualPlacement");

QVariantMap screenIdentity(const QScreen &screen)
{
    return {{"name", screen.name()}, {"manufacturer", screen.manufacturer()},
            {"model", screen.model()}, {"serial", screen.serialNumber()}};
}

QScreen *savedScreen(const QVariantMap &identity, QScreen *fallback)
{
    for (auto *screen : QGuiApplication::screens()) {
        const auto current = screenIdentity(*screen);
        // A serial survives connector renaming. Without one, keep the named
        // output only when its other published identity fields still agree.
        if (current == identity || (!identity.value("serial").toString().isEmpty()
            && current.value("serial") == identity.value("serial")
            && current.value("manufacturer") == identity.value("manufacturer")
            && current.value("model") == identity.value("model"))) return screen;
    }
    return fallback ? fallback : QGuiApplication::primaryScreen();
}
}

PortalPlacement::PortalPlacement(QObject *parent) : QObject(parent)
{
    m_settle.setSingleShot(true);
    connect(&m_settle, &QTimer::timeout, this, &PortalPlacement::settle);
}

bool PortalPlacement::positionSupported() const
{
    // Public Qt has no global-position capability query. Only enable it on
    // desktop QPAs with global window coordinates; in particular an ordinary
    // Wayland xdg_toplevel neither reports nor accepts a global position.
    const auto platform = QGuiApplication::platformName();
    return platform == QStringLiteral("xcb") || platform == QStringLiteral("windows")
        || platform == QStringLiteral("cocoa");
}

void PortalPlacement::fitAutomatic(QWindow *window, const QRect &opening, int contentHeight) const
{
    if (!window || !window->screen() || !opening.isValid()) return;
    // A layer-shell surface or embedded native panel owns its global placement. Keep its
    // initial, already fitted viewport; excess content scrolls rather than spilling below it.
    if (!window->isTopLevel() || (!positionSupported() && !window->flags().testFlag(Qt::BypassWindowManagerHint))) return;
    const QRect work = window->screen()->availableGeometry();
    if (work.isEmpty()) return;
    const QSize size = QSize(opening.width(), contentHeight).boundedTo(work.size());
    const int x = std::clamp(opening.x(), work.x(), work.x() + work.width() - size.width());
    const int y = std::clamp(opening.y(), work.y(), work.y() + work.height() - size.height());
    const QRect target(QPoint(x, y), size);
    if (target != window->geometry()) window->setGeometry(target);
}

void PortalPlacement::beginManual(QWindow *window)
{
    if (m_window == window) return; // Raising an already-manual window is not a restore.
    endManual();
    if (!window) return;
    m_window = window;
    m_size = window->size();
    m_hasOffset = false;
    m_postExpose = true;
    m_requested = {};
    if (positionSupported()) {
        QSettings settings;
        settings.sync();
        const auto saved = settings.status() == QSettings::NoError
            ? settings.value(placementKey).toMap() : QVariantMap{};
        const auto offset = saved.value("offset");
        const auto identity = saved.value("screen").toMap();
        if (offset.metaType().id() == QMetaType::QPoint && !identity.isEmpty()) {
            m_offset = offset.toPoint();
            m_hasOffset = true;
            if (auto *screen = savedScreen(identity, window->screen()))
                if (screen != window->screen()) window->setScreen(screen);
        }
    }
    watchScreen(window->screen());
    window->installEventFilter(this);
    connect(window, &QWindow::screenChanged, this, [this](QScreen *screen) {
        // A user crossing to another extant screen has already chosen a new
        // position. A removed screen instead retains the last relative offset.
        if (positionSupported() && screen && m_screen
            && QGuiApplication::screens().contains(m_screen)) {
            m_offset = m_window->frameGeometry().topLeft() - screen->availableGeometry().topLeft();
            m_hasOffset = true;
        }
        watchScreen(screen);
        scheduleFit();
    });
    fit(); // Refit once exposed, when native decoration margins are available.
    if (window->isExposed()) scheduleFit();
}

void PortalPlacement::endManual()
{
    remember(true);
    m_settle.stop();
    if (m_window) {
        m_window->removeEventFilter(this);
        disconnect(m_window, nullptr, this, nullptr);
    }
    if (m_screen) disconnect(m_screen, nullptr, this, nullptr);
    m_window = nullptr;
    m_screen = nullptr;
    m_fitPending = false;
    m_postExpose = false;
    m_requested = {};
}

void PortalPlacement::watchScreen(QScreen *screen)
{
    if (m_screen) disconnect(m_screen, nullptr, this, nullptr);
    m_screen = screen;
    if (!screen) return;
    connect(screen, &QScreen::availableGeometryChanged, this, &PortalPlacement::scheduleFit);
    connect(screen, &QScreen::geometryChanged, this, &PortalPlacement::scheduleFit);
    connect(screen, &QScreen::logicalDotsPerInchChanged, this, &PortalPlacement::scheduleFit);
    connect(screen, &QScreen::physicalDotsPerInchChanged, this, &PortalPlacement::scheduleFit);
}

bool PortalPlacement::normal() const
{
    return m_window && m_screen && m_window->isExposed()
        && m_window->visibility() == QWindow::Windowed
        && m_window->windowStates() == Qt::WindowNoState;
}

void PortalPlacement::scheduleFit()
{
    m_fitPending = true;
    m_settle.start(0); // Coalesce screen/DPR notifications outside their handler.
}

void PortalPlacement::fit()
{
    if (!m_window || !m_screen || m_window->windowStates() != Qt::WindowNoState) return;
    const auto space = m_screen->availableGeometry().marginsRemoved(m_window->frameMargins());
    if (space.isEmpty()) return;
    const auto size = m_size.boundedTo(space.size()).boundedTo(m_window->maximumSize())
        .expandedTo(m_window->minimumSize());
    m_requestedPosition = positionSupported() && m_hasOffset;
    if (m_requestedPosition) {
        const QPoint offset(std::clamp(m_offset.x(), 0, std::max(0, space.width() - size.width())),
                            std::clamp(m_offset.y(), 0, std::max(0, space.height() - size.height())));
        const QRect target(space.topLeft() + offset, size);
        if (target == m_window->geometry()) return;
        m_requested = target;
        m_window->setGeometry(target);
    } else {
        if (size == m_window->size()) return;
        m_requested = QRect(QPoint(), size);
        m_window->resize(size); // No global coordinate read or request on Wayland.
    }
    m_settle.start(250);
}

void PortalPlacement::settle()
{
    if (!normal()) return;
    if (m_fitPending) {
        m_fitPending = false;
        m_postExpose = false;
        fit();
        m_settle.start(250);
        return;
    }
    remember();
}

void PortalPlacement::remember(bool closing)
{
    // In particular do not save a request from optimistic QWindow properties
    // while its native configure is pending, or a refused/clipped placement.
    if (!normal() || m_requested.isValid() || (!closing && (m_postExpose || m_fitPending))) return;
    const auto work = m_screen->availableGeometry();
    const auto space = work.marginsRemoved(m_window->frameMargins());
    const auto size = m_window->size();
    if (space.isEmpty() || size.isEmpty() || size.width() > space.width() || size.height() > space.height()) return;
    if (positionSupported()) {
        if (!work.contains(m_window->frameGeometry())) return;
        m_offset = m_window->frameGeometry().topLeft() - work.topLeft();
        m_hasOffset = true;
        const QVariantMap saved{{"screen", screenIdentity(*m_screen)}, {"offset", m_offset}};
        QSettings settings;
        settings.sync();
        if (settings.status() == QSettings::NoError && settings.isWritable()
            && (!QDir::isAbsolutePath(settings.fileName())
                || preferenceTargetAllowsWrite(QFileInfo(settings.fileName())))
            && settings.value(placementKey).toMap() != saved) {
            settings.setValue(placementKey, saved);
            settings.sync();
        }
    }
    m_size = size;
    emit manualSizeAccepted(size); // Existing owner retains panel/manualSize and its validation.
}

bool PortalPlacement::eventFilter(QObject *, QEvent *event)
{
    switch (event->type()) {
    case QEvent::Expose:
        if ((m_postExpose || m_fitPending) && m_window && m_window->isExposed()) scheduleFit();
        break;
    case QEvent::DevicePixelRatioChange:
    case QEvent::WindowStateChange:
        scheduleFit();
        break;
    case QEvent::Move:
    case QEvent::Resize:
        if (event->spontaneous() && m_requested.isValid() && m_window
            && m_requested.size() == m_window->size()
            && (!m_requestedPosition || m_requested == m_window->geometry()))
            m_requested = {}; // A real native geometry notification, not setGeometry's optimistic value.
        if (!m_fitPending) m_settle.start(250);
        break;
    case QEvent::Hide:
        // The presenter ends the manual lifetime explicitly. Native screen
        // migration/minimization may temporarily unmap the same manual window.
        m_settle.stop();
        m_postExpose = true;
        break;
    default: break;
    }
    return false;
}
