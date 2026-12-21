#include "PortalBackground.h"

#ifdef GXDE_PORTAL_XCB_FRAME
#include <QBackingStore>
#include <QGuiApplication>
#include <QPainter>
#include <QQuickWindow>
#include <QSGRenderNode>
#include <QtGui/qpa/qplatformbackingstore.h>
#include <QtGui/qpa/qplatformwindow.h>
#include <QtQuick/private/qsgrenderloop_p.h>
#include <QtQuick/private/qsgsoftwarerenderloop_p.h>
#include <xcb/xcb.h>

namespace {
// QXcbBackingStore::flush clips even a native damage region to the rounded
// logical size. Submit only the remaining damage from the same ARGB surface.
void presentDamage(QWindow *window, QPlatformBackingStore *store, const QRegion &region)
{
    auto *connection = qGuiApp->nativeInterface<QNativeInterface::QX11Application>()->connection();
    const auto xid = xcb_window_t(window->winId());
    const QImage image = store->toImage();
    const auto gc = xcb_generate_id(connection);
    xcb_create_gc(connection, gc, xid, 0, nullptr);
    for (const QRect &part : region) {
        const QImage data = image.copy(part); // XPutImage rows must be tightly packed.
        xcb_put_image(connection, XCB_IMAGE_FORMAT_Z_PIXMAP, xid, gc, part.width(), part.height(),
                      part.x(), part.y(), 0, data.depth(), data.sizeInBytes(), data.constBits());
    }
    xcb_free_gc(connection, gc);
    xcb_flush(connection);
}

// Qt's software loop sizes the backing store from whole DIPs. A 734 px
// XCB client at 1.75x reports 419 DIPs, which round back to only 733 px.
class PortalFrameNode final : public QObject, public QSGRenderNode {
public:
    PortalFrameNode(QQuickWindow *window, QSGSoftwareRenderLoop *loop) : window(window)
    {
        window->installEventFilter(this);
        connect(window, &QQuickWindow::beforeRendering, this, [this, loop, window] {
            auto *store = loop->m_backingStores.value(window);
            if (!store || !window->handle()) return;
            const QSize native = window->handle()->geometry().size();
            if (!changed && native == previousSize) return;
            previousSize = native;
            changed = false;
            const qreal dpr = window->devicePixelRatio();
            // Keep Qt's logical size and layout; allocate the actual X drawable.
            auto *platform = store->handle();
            platform->resize(native, {});
            // Qt Quick truncates the software viewport to whole DIPs. Its
            // damage can be smaller than both the store and the XCB client.
            const QSize viewport(int(native.width() / dpr), int(native.height() / dpr));
            const QSize extent(qCeil(native.width() / dpr), qCeil(native.height() / dpr));
            repaint = QRegion(QRect({}, extent)) - QRect({}, viewport);
            extra = QRegion(QRect({}, native)) - QRect({}, viewport * dpr);
            if (!extra.isEmpty()) {
                platform->beginPaint(extra);
                platform->endPaint();
                submit = true;
            }
        }, Qt::DirectConnection);
        connect(window, &QQuickWindow::frameSwapped, this, [this, loop, window] {
            if (submit && !extra.isEmpty()) {
                if (auto *store = loop->m_backingStores.value(window))
                    presentDamage(window, store->handle(), extra);
            }
            submit = false;
        }, Qt::DirectConnection);
    }
    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::Expose) submit = true;
        return false;
    }
    RenderingFlags flags() const override { return BoundedRectRendering; }
    QRectF rect() const override { return bounds; }
    void render(const RenderState *state) override
    {
        auto *p = static_cast<QPainter *>(window->rendererInterface()->getResource(window, QSGRendererInterface::PainterResource));
        const qreal scale = p->device()->devicePixelRatioF();
        const QRect pixels(0, 0, p->device()->width(), p->device()->height());
        // Use the renderer's logical clip for interior items. Rounding every
        // dirty rectangle outwards would overpaint adjacent controls.
        p->setClipRegion(*state->clipRegion() | repaint);
        repaint = {}; // Never blend antialiased corners again on unrelated updates.
        p->scale(1 / scale, 1 / scale);
        p->setRenderHint(QPainter::Antialiasing);
        p->setBrush(fill);
        const qreal inset = borderWidth * scale / 2;
        p->setPen(borderWidth ? QPen(stroke, inset * 2) : QPen(Qt::NoPen));
        const qreal r = qMax(0., radius * scale - inset);
        p->drawRoundedRect(QRectF(pixels).adjusted(inset, inset, -inset, -inset), r, r);
    }
    QQuickWindow *window;
    bool changed = true, submit = false;
    QRectF bounds;
    QSize previousSize;
    QRegion extra, repaint;
    QColor fill, stroke;
    qreal radius = 0, borderWidth = 0;
};
} // namespace
#endif

QSGNode *PortalBackground::updatePaintNode(QSGNode *old, UpdatePaintNodeData *data)
{
#ifdef GXDE_PORTAL_XCB_FRAME
    auto *w = window();
    const auto dpr = w->devicePixelRatio();
    // QQuickWindowPrivate::windowManager moves between Qt minor releases.
    QSGRenderLoop *loop = nullptr;
    if (dpr != qRound(dpr) && QGuiApplication::platformName() == QLatin1String("xcb")
            && w->rendererInterface()->graphicsApi() == QSGRendererInterface::Software)
        loop = QSGRenderLoop::instance();
    const bool native = loop && loop->inherits("QSGSoftwareRenderLoop");
    if (old && (old->type() == QSGNode::RenderNodeType) != native) {
        delete old;
        old = nullptr;
    }
    if (native) {
        auto *node = old ? static_cast<PortalFrameNode *>(old)
                         : new PortalFrameNode(w, static_cast<QSGSoftwareRenderLoop *>(loop));
        node->changed = true;
        node->bounds = boundingRect();
        node->fill = color();
        node->radius = radius();
        node->stroke = border()->color();
        node->borderWidth = border()->width();
        node->markDirty(QSGNode::DirtyGeometry | QSGNode::DirtyMaterial);
        return node;
    }
#endif
    return QQuickRectangle::updatePaintNode(old, data);
}
