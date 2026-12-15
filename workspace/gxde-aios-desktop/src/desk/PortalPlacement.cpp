#include "PortalPlacement.h"
#include "preferences/PreferenceTargetFile.h"
#ifdef Q_OS_LINUX
#include <gxde_portal/foreground_fullscreen.h>
#endif

#include <QCursor>
#include <QDir>
#include <QEvent>
#include <QGuiApplication>
#include <QLibraryInfo>
#include <QResizeEvent>
#include <QScreen>
#include <QVariantMap>
#include <algorithm>

namespace {
const auto placementKey = QStringLiteral("panel/manualPlacement");

bool isX11()
{
    const auto platform = QGuiApplication::platformName();
    return platform == QStringLiteral("xcb") || platform == QStringLiteral("dxcb");
}

// On a scaled X11 screen Qt advertises its default one-DIP resize increment
// in whole pixels. KWin snaps down from the ICCCM base (the minimum size
// when no base is set). Match that exact reply, not an arbitrary nearby size.
bool isAlignedManualSize(const QWindow &window, QSize requested, QSize actual, qreal scale)
{
    const int step = qRound(scale);
    if (step < 2 || !window.sizeIncrement().isEmpty()) return false;
    const auto base = window.baseSize();
    const auto origin = (base.isValid() && !base.isNull() ? base : window.minimumSize()) * scale;
    auto pixels = requested * scale;
    pixels.rwidth() -= (pixels.width() - origin.width()) % step;
    pixels.rheight() -= (pixels.height() - origin.height()) % step;
    return pixels / scale == actual;
}

struct ManualArea {
    QRect bounds;
    QPoint offsetOrigin; // Reference used by existing panel/manualPlacement preferences.
};

QPoint boundedOrigin(QPoint origin, QSize size, const QRect &bounds)
{
    return {std::clamp(origin.x(), bounds.x(), bounds.x() + std::max(0, bounds.width() - size.width())),
            std::clamp(origin.y(), bounds.y(), bounds.y() + std::max(0, bounds.height() - size.height()))};
}

ManualArea manualWorkArea(const QScreen &screen)
{
    const QRect work = screen.availableGeometry();
    const qreal scale = screen.devicePixelRatio();
    if (!isX11() || scale == 1 || work.isEmpty()) return {work, work.topLeft()};
    const QRect full = screen.geometry();
    const QPoint origin = full.topLeft();
    const QPointF inset = QPointF(work.topLeft() - origin) / scale;
    const QPoint first(qCeil(inset.x()), qCeil(inset.y()));
    const QPoint offsetOrigin = origin + first;
    // QScreenPrivate::updateGeometry in Qt 6.8 scales both the inset and size.
    // Do not scale the inset a second time. Both were rounded to logical pixels,
    // so keep one logical pixel inside each reserved edge at non-unit DPR.
    static const bool logicalInset = QLibraryInfo::version() < QVersionNumber(6, 9);
    if (logicalInset) {
        const QMargins rounding(work.left() > full.left(), work.top() > full.top(),
                                work.right() < full.right(), work.bottom() < full.bottom());
        return {work.marginsRemoved(rounding), offsetOrigin};
    }
    // Qt 6.9+ keeps the native work-area origin but scales its size.
    const int width = qFloor(inset.x() + work.width()) - first.x();
    const int height = qFloor(inset.y() + work.height()) - first.y();
    return {QRect(offsetOrigin, QSize(width, height)), offsetOrigin};
}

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
    return platform == QStringLiteral("windows") || platform == QStringLiteral("cocoa") || isX11();
}

bool PortalPlacement::pointerInsideManualWindow() const
{
    return m_window && QRect(QPoint(), m_window->size()).contains(m_window->mapFromGlobal(QCursor::pos()));
}

QRect PortalPlacement::workAreaFor(QWindow *window) const
{
    return window && window->screen() ? manualWorkArea(*window->screen()).bounds : QRect();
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

void PortalPlacement::activateManual(QWindow *window)
{
    if (!window) return;
#ifdef Q_OS_LINUX
    gxde::platform::activateManualPortal(*window);
#else
    window->requestActivate();
#endif
}

void PortalPlacement::beginManual(QWindow *window, bool fitToContent)
{
    m_fullscreenSuspended = false;
    if (m_window == window) return; // Raising an already-manual window is not a restore.
    endManual();
    if (!window) return;
    // An unmapped Wayland surface need not receive leave for its old output.
    // Start a fresh native lifetime on reopen, not during a mapped screen change.
    if (!window->isVisible() && window->handle()
        && QGuiApplication::platformName().startsWith(QLatin1String("wayland")))
        window->destroy();
    m_window = window;
    m_normalMinimumSize = window->minimumSize();
    m_size = window->size();
    m_sizeDpr = window->devicePixelRatio();
    m_contentFitSize = fitToContent ? m_size : QSize{};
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
        // A native move to another live screen needs accepting even if the subsequent
        // DPI refit puts the client at exactly the same position. Removing an output
        // or confirming one of our own layout requests is not a new selection.
        const bool lostOutput = m_screen && !QGuiApplication::screens().contains(m_screen);
        m_nativeScreenMove = positionSupported() && screen && m_screen && !lostOutput && normal()
            && !m_postExpose && !m_requested.isValid() && m_presented.isValid()
            && m_window->position() != m_presented.topLeft();
        if (m_nativeScreenMove) {
            m_offset = m_window->frameGeometry().topLeft() - manualWorkArea(*screen).offsetOrigin;
            m_hasOffset = true;
        }
        watchScreen(screen);
        // X11 can expose the WM's temporary rescue position before a zero timer
        // runs. Project the old preference now; later DPI updates still coalesce.
        if (lostOutput && isX11() && normal()) fit();
        scheduleFit();
    });
    fit(); // Refit once exposed, when native decoration margins are available.
    if (window->isExposed()) scheduleFit();
}

void PortalPlacement::fitManualContent(int height, bool stagingOnly)
{
    if (!m_window) return;
    const QSize summary = stagingOnly ? QSize(320, height) : QSize{};
    const bool modeChanged = m_listOnlySize.isValid() != summary.isValid();
    if (!modeChanged) {
        if (stagingOnly && m_listOnlySize == summary) return;
        if (!stagingOnly && (!m_contentFitSize.isValid() || height == m_size.height())) return;
        if (!stagingOnly && normal() && !m_requested.isValid() && m_window->size() != m_contentFitSize) return;
    }
    // A real move/resize may still be waiting for its debounce when the pointer leaves.
    if (modeChanged && !m_listOnlySize.isValid()) remember();
    m_listOnlySize = summary;
    if (!stagingOnly && m_contentFitSize.isValid()) m_size.setHeight(height);
    // The compact viewport may have been clamped or raised to its minimum size.
    // Its bottom-right corner cannot reconstruct an explicitly chosen full frame.
    const bool restoreOffset = modeChanged && !stagingOnly && m_hasOffset;
    fit(!restoreOffset, modeChanged && !restoreOffset);
}

bool PortalPlacement::suspendManualForFullscreen()
{
    if (!m_window || !m_window->isVisible()) return false;
    if (!isX11() && !QGuiApplication::platformName().startsWith(QLatin1String("wayland"))) return false;
    remember(true);
    if (isX11())
        m_suspendedFrame = m_window->visibility() == QWindow::Windowed ? m_window->frameGeometry() : QRect{};
    m_fullscreenSuspended = true;
    return true;
}

bool PortalPlacement::resumeManualAfterFullscreen()
{
    if (!m_fullscreenSuspended) return false;
    m_fullscreenSuspended = false;
    const QPointer<QWindow> window = m_window;
    if (!window || window->isVisible()) return false;
#ifdef Q_OS_LINUX
    if (!isX11()) {
        const auto result = gxde::platform::restoreWaylandPanel(*window);
        if (!result) qWarning().noquote() << result.message;
        return bool(result);
    }
#endif
    // XCB publishes WM_NORMAL_HINTS at show(). Supply the actual frame even
    // when Qt still reports that position, or the WM can place it as a new
    // window. Leave a displaced frame to the normal work-area refit.
    if (workAreaFor(window).contains(m_suspendedFrame))
        window->setFramePosition(m_suspendedFrame.topLeft());
    // Qt's xcb backend uses this hint to map with _NET_WM_USER_TIME=0.
    // Unlike WindowDoesNotAcceptFocus it does not disable a later user click.
    constexpr auto hint = "_q_showWithoutActivating";
    const QVariant previous = window->property(hint);
    window->setProperty(hint, true);
    window->show();
    if (window) window->setProperty(hint, previous);
    return true;
}

void PortalPlacement::endManual()
{
    m_fullscreenSuspended = false;
    remember(true);
    m_settle.stop();
    if (m_window) {
        m_window->removeEventFilter(this);
#ifdef Q_OS_LINUX
        gxde::platform::releasePassiveWaylandPanel(*m_window);
#endif
        disconnect(m_window, nullptr, this, nullptr);
        if (m_window->minimumSize() != m_normalMinimumSize)
            m_window->setMinimumSize(m_normalMinimumSize);
    }
    if (m_screen) disconnect(m_screen, nullptr, this, nullptr);
    m_window = nullptr;
    m_screen = nullptr;
    m_fitPending = false;
    m_presented = {};
    m_nativeScreenMove = false;
    m_listOnlySize = {};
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

void PortalPlacement::fit(bool fromCurrentOrigin, bool keepBottomRight)
{
    if (!m_window || !m_screen || m_window->windowStates() != Qt::WindowNoState) return;
    const auto area = manualWorkArea(*m_screen);
    const auto margins = m_window->frameMargins();
    const auto space = area.bounds.marginsRemoved(margins);
    if (space.isEmpty()) return;
    // A native minimum-size hint also constrains the WM. A bounded client rectangle
    // alone cannot fit a decorated frame if that hint exceeds the remaining work area.
    const QSize lower = m_listOnlySize.isValid() ? m_normalMinimumSize.boundedTo(m_listOnlySize) : m_normalMinimumSize;
    const QSize minimum = lower.boundedTo(space.size());
    if (m_window->minimumSize() != minimum)
        m_window->setMinimumSize(minimum);
    m_sizeDpr = m_window->devicePixelRatio();
    const QSize desired = m_listOnlySize.isValid() ? m_listOnlySize : m_size;
    const auto size = desired.boundedTo(space.size()).boundedTo(m_window->maximumSize()).expandedTo(minimum);
    if (!m_listOnlySize.isValid() && m_contentFitSize.isValid()) m_contentFitSize = size;
    QPoint position;
    bool move = false;
    if (positionSupported() && (m_hasOffset || m_window->isExposed())) {
        // Leave first placement to the WM. When content grows, clamp the actual native
        // origin (not a saved offset) inside the space left by the current decorations.
        const auto here = m_window->position();
        auto origin = (fromCurrentOrigin || !m_hasOffset) && m_window->isExposed()
            ? here : area.offsetOrigin + QPoint(margins.left(), margins.top()) + m_offset;
        if (keepBottomRight) origin += QPoint(m_window->width() - size.width(), m_window->height() - size.height());
        position = boundedOrigin(origin, size, space);
        move = position != here;
    }
    requestGeometry(position, size, move);

    // A mapped transient is a separate native window: refitting its owner does not move it.
    if (positionSupported()) {
        auto *dialog = QGuiApplication::modalWindow();
        if (dialog && dialog->transientParent() == m_window && dialog->screen() && dialog->isVisible()) {
            const auto bounds = dialog->screen() == m_screen ? area.bounds : manualWorkArea(*dialog->screen()).bounds;
            const auto frame = dialog->frameGeometry();
            if (!bounds.isEmpty() && !bounds.contains(frame))
                dialog->setFramePosition(boundedOrigin(frame.topLeft(), frame.size(), bounds));
        }
    }
}

void PortalPlacement::requestGeometry(const QPoint &position, const QSize &size, bool move)
{
    // Keep this baseline after native acknowledgement: acknowledging a projected
    // viewport does not make its clamped position or transient size a user choice.
    m_presented = QRect(positionSupported() && !move ? m_window->position() : position, size);
    if (!move && size == m_window->size()) return;
    m_requestedPosition = move;
    m_requested = QRect(position, size);
    if (move) {
        m_window->setGeometry(m_requested);
    } else {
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
    if (!m_presented.isValid() || m_listOnlySize.isValid() || !normal() || m_requested.isValid()
        || m_postExpose || m_fitPending) return;
    const auto area = manualWorkArea(*m_screen);
    const auto &work = area.bounds;
    const auto space = work.marginsRemoved(m_window->frameMargins());
    const auto size = m_window->size();
    const bool resized = size != m_presented.size();
    if (space.isEmpty() || size.isEmpty()) return;
    if (positionSupported()) {
        const auto frame = m_window->frameGeometry();
        if (!work.contains(frame)) {
            if (closing) return;
            // Only an axis limited by the work area has no room for a deliberate offset.
            // Native title moves may put even that axis outside the WM's usable rectangle.
            const auto here = m_window->geometry();
            auto target = here;
            if (m_normalMinimumSize.width() >= space.width()) {
                target.moveLeft(space.left());
                target.setWidth(space.width());
            }
            if (m_normalMinimumSize.height() >= space.height()) {
                target.moveTop(space.top());
                target.setHeight(space.height());
            }
            if (target == here) return;
            if (QGuiApplication::mouseButtons() != Qt::NoButton)
                m_settle.start(250); // Do not fight an active native move or resize.
            else
                requestGeometry(target.topLeft(), target.size(), target.topLeft() != here.topLeft());
            return;
        }
        if (m_nativeScreenMove || m_window->position() != m_presented.topLeft() || (!m_hasOffset && resized)) {
            m_offset = frame.topLeft() - area.offsetOrigin;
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
        m_nativeScreenMove = false;
        m_presented.moveTopLeft(m_window->position());
    }
    if (!resized || size.width() > space.width() || size.height() > space.height()) return;
    m_presented.setSize(size);
    // Remember the frame offset above, but do not save content growth (including a
    // work-area-limited viewport) as an explicit manual size or freeze later reflow.
    if (m_contentFitSize == size) return;
    m_contentFitSize = {};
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
        // A native configure can still describe the old pixel size as Qt changes outputs.
        // Refit in logical units before accepting user resizes at the new density.
        if (!m_listOnlySize.isValid() && event->type() == QEvent::Resize && event->spontaneous()
            && !m_postExpose && !m_fitPending && !m_requested.isValid() && normal() && m_window->screen() == m_screen
            && qFuzzyCompare(m_sizeDpr, m_window->devicePixelRatio())) {
            const auto *resize = static_cast<QResizeEvent *>(event);
            if (resize->oldSize().isValid() && resize->size() != m_presented.size() && resize->size() != m_contentFitSize) {
                // A queued fit must honor a newer native resize, even before
                // the preference debounce runs. Our own fits are acknowledged below.
                m_size = resize->size();
                m_contentFitSize = {};
            }
        }
        if (event->spontaneous() && m_requested.isValid() && m_window
            && (!m_requestedPosition || m_requested.topLeft() == m_window->position())) {
            const auto actual = m_window->size();
            const auto requested = m_requested.size();
            const qreal scale = m_window->devicePixelRatio();
            // A fractional-DPR native configure can round the fitted content size
            // by one logical unit. Do not leave later user moves waiting for it.
            const bool roundedContent = isX11() && scale != qRound(scale) && requested == m_contentFitSize
                && qAbs(actual.width() - requested.width()) <= 1 && qAbs(actual.height() - requested.height()) <= 1;
            // The restored manual preference stays in m_size. Only the presented
            // baseline follows the WM, so the next real resize can be accepted.
            const bool alignedManual = actual != requested && !m_contentFitSize.isValid()
                && !m_listOnlySize.isValid() && scale != qRound(scale) && isX11()
                && isAlignedManualSize(*m_window, requested, actual, scale);
            if (actual == requested || roundedContent || alignedManual) {
                // A newer fit can already match the current window while an older
                // resize is still in flight. Do not adopt that late reply as the
                // new baseline; refit outside the native configure handler.
                if (requested != m_presented.size()) {
                    scheduleFit();
                } else {
                    if (roundedContent) m_contentFitSize = actual;
                    m_presented.setSize(actual);
                }
                m_requested = {};
            }
        }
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
