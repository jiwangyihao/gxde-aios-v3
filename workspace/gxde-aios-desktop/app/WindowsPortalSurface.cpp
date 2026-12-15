#include "WindowsPortalSurface.h"

#include <QCoreApplication>
#include <QDebug>
#include <QElapsedTimer>
#include <QPlatformSurfaceEvent>
#include <QQuickWindow>
#include <QSGRendererInterface>
#include <QTimer>

namespace {
const char *graphicsApiName(QSGRendererInterface::GraphicsApi api)
{
    switch (api) {
    case QSGRendererInterface::Software: return "Software";
    case QSGRendererInterface::OpenVG: return "OpenVG";
    case QSGRendererInterface::OpenGL: return "OpenGL";
    case QSGRendererInterface::Direct3D11: return "Direct3D11";
    case QSGRendererInterface::Direct3D12: return "Direct3D12";
    case QSGRendererInterface::Vulkan: return "Vulkan";
    case QSGRendererInterface::Metal: return "Metal";
    case QSGRendererInterface::Null: return "Null";
    default: return "Unknown";
    }
}

class PortalSurface final : public QObject {
public:
    explicit PortalSurface(QQuickWindow &portal) : QObject(&portal), window(portal)
    {
        if (qEnvironmentVariableIntValue("QSG_INFO") == 1) {
            clock.start();
            pulse = new QTimer(this);
            pulse->setInterval(1000);
            connect(pulse, &QTimer::timeout, this, [this] {
                const auto now = clock.elapsed();
                record("guiTick", now - lastTick);
                lastTick = now;
            });
            connect(&window, &QWindow::visibleChanged, this, [this](bool visible) {
                record(visible ? "shown" : "hidden");
                if (visible) startTicks(); else pulse->stop();
            });
        }
        window.installEventFilter(this);
        if (window.handle()) created();
        connect(&window, &QQuickWindow::colorChanged, this, [this] { matchAlpha(); });
        matchAlpha();
        if (pulse && window.isVisible()) startTicks();
    }

private:
    void matchAlpha()
    {
        const bool needsAlpha = window.color().alpha() != 255;
        auto format = window.requestedFormat();
        if ((format.alphaBufferSize() > 0) != needsAlpha) {
            format.setAlphaBufferSize(needsAlpha ? 8 : 0);
            window.setFormat(format);
        }
        // Qt chooses the swapchain flags at creation, not on a color change.
        // Both presentation paths change mode while hidden, before show().
        if (window.handle() && !window.isVisible() && surfaceUsesAlpha != needsAlpha) {
            if (pulse) record("hiddenFormatChange");
            window.destroy();
        }
    }

    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::PlatformSurface) {
            if (static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType() == QPlatformSurfaceEvent::SurfaceCreated) {
                created();
            } else if (pulse) {
                record("surfaceDestroying");
                disconnect(swap);
                ++generation;
                id = 0;
            }
        } else if (pulse && event->type() == QEvent::Expose) {
            record(window.isExposed() ? "exposed" : "unexposed");
        } else if (pulse && event->type() == QEvent::Close) {
            record("closeRequested");
        }
        return false;
    }

    void created()
    {
        surfaceUsesAlpha = window.requestedFormat().alphaBufferSize() > 0;
        if (!pulse) return;
        // Called only after native creation. Observing a hidden QWindow must
        // never create an HWND, change visibility, or take focus.
        id = window.winId();
        ++generation;
        surfaceSwapped = false;
        record("surfaceCreated");
        swap = connect(&window, &QQuickWindow::frameSwapped, this, [this, epoch = generation] {
            // Disconnecting a queued connection does not cancel queued calls.
            if (epoch != generation || surfaceSwapped || !window.isVisible() || !window.handle() || window.winId() != id) return;
            surfaceSwapped = true;
            disconnect(swap);
            record("surfaceSwapped");
            if (firstReported) return;
            firstReported = true;
            qInfo("GXDE_PORTAL_FRAME {\"event\":\"firstFrameSwapped\",\"pid\":%lld,"
                  "\"hwnd\":\"0x%llx\",\"qwindow\":\"0x%llx\",\"graphicsApi\":\"%s\"}",
                  static_cast<long long>(QCoreApplication::applicationPid()),
                  static_cast<unsigned long long>(id),
                  static_cast<unsigned long long>(reinterpret_cast<quintptr>(&window)),
                  graphicsApiName(window.rendererInterface()->graphicsApi()));
        }, Qt::QueuedConnection);
    }

    void startTicks()
    {
        lastTick = clock.elapsed();
        pulse->start();
    }

    void record(const char *event, qint64 guiGap = 0) const
    {
        qInfo("GXDE_PORTAL_SURFACE {\"event\":\"%s\",\"pid\":%lld,\"hwnd\":\"0x%llx\","
              "\"qwindow\":\"0x%llx\",\"generation\":%llu,\"elapsedMs\":%lld,\"guiGapMs\":%lld,"
              "\"requestedAlphaBits\":%d,\"visible\":%s,\"exposed\":%s,\"active\":%s}",
              event, static_cast<long long>(QCoreApplication::applicationPid()),
              static_cast<unsigned long long>(id), static_cast<unsigned long long>(reinterpret_cast<quintptr>(&window)),
              static_cast<unsigned long long>(generation), static_cast<long long>(clock.elapsed()),
              static_cast<long long>(guiGap), window.requestedFormat().alphaBufferSize(),
              window.isVisible() ? "true" : "false", window.isExposed() ? "true" : "false",
              window.isActive() ? "true" : "false");
    }

    QQuickWindow &window;
    bool surfaceUsesAlpha = false;
    QTimer *pulse = nullptr;
    QElapsedTimer clock;
    qint64 lastTick = 0;
    quint64 generation = 0;
    WId id = 0;
    QMetaObject::Connection swap;
    bool surfaceSwapped = false;
    bool firstReported = false;
};
} // namespace

void bindWindowsPortalSurface(QQuickWindow &window)
{
    new PortalSurface(window); // Lifetime follows this QQuickWindow, not a reusable HWND.
}
