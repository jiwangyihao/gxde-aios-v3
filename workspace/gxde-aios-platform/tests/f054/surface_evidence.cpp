#include "surface_evidence.h"

#include <QGuiApplication>
#include <QHash>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSGRendererInterface>
#include <QVariant>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <limits>
#include <memory>
#include <vector>

namespace f054 {
namespace {

template<typename T>
using XReply = std::unique_ptr<T, decltype(&std::free)>;

bool fail(QString &error, const QString &message)
{
    error = message;
    return false;
}

bool xcbFailure(QString &error, const char *request, xcb_generic_error_t *failure,
                xcb_connection_t *connection)
{
    const int code = failure ? failure->error_code : 0;
    std::free(failure);
    return fail(error, QStringLiteral("readback: XCB %1 failed (protocol error %2, connection error %3)")
                           .arg(QString::fromLatin1(request)).arg(code)
                           .arg(xcb_connection_has_error(connection)));
}

bool channelShift(quint32 mask, unsigned &shift)
{
    if (!mask)
        return false;
    shift = 0;
    while (!(mask & 1)) {
        mask >>= 1;
        ++shift;
    }
    return mask == 0xff;
}

bool readClient(QQuickWindow &window, QImage &pixels, QString &error)
{
#if QT_CONFIG(xcb)
    auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
    auto *connection = native ? native->connection() : nullptr;
#else
    xcb_connection_t *connection = nullptr;
#endif
    if (!connection || xcb_connection_has_error(connection))
        return fail(error, QStringLiteral("readback: no usable native XCB connection"));

    // The Qt connection preserves ordering with its queued backing-store uploads.
    // The drawable is exclusively this already-created QQuickWindow, never a root.
    const WId nativeId = window.winId();
    if (!nativeId || quint64(nativeId) > std::numeric_limits<xcb_window_t>::max())
        return fail(error, QStringLiteral("readback: invalid owned XCB client ID"));
    const auto drawable = xcb_window_t(nativeId);
    const auto *setup = xcb_get_setup(connection);
    for (auto screen = xcb_setup_roots_iterator(setup); screen.rem; xcb_screen_next(&screen)) {
        if (drawable == screen.data->root)
            return fail(error, QStringLiteral("readback: refusing a root-window drawable"));
    }

    xcb_generic_error_t *failure = nullptr;
    XReply<xcb_get_window_attributes_reply_t> attributes(
        xcb_get_window_attributes_reply(connection, xcb_get_window_attributes(connection, drawable),
                                        &failure), &std::free);
    if (!attributes || failure)
        return xcbFailure(error, "get_window_attributes", failure, connection);
    if (attributes->map_state != XCB_MAP_STATE_VIEWABLE
        || attributes->_class != XCB_WINDOW_CLASS_INPUT_OUTPUT)
        return fail(error, QStringLiteral("readback: owned XCB client is not mapped/viewable"));

    XReply<xcb_get_geometry_reply_t> geometry(
        xcb_get_geometry_reply(connection, xcb_get_geometry(connection, drawable), &failure), &std::free);
    if (!geometry || failure)
        return xcbFailure(error, "get_geometry", failure, connection);
    if (QSize(geometry->width, geometry->height) != window.size())
        return fail(error, QStringLiteral("readback: owned client geometry differs from the DPR=1 Qt window"));
    if (geometry->depth != 24 && geometry->depth != 32)
        return fail(error, QStringLiteral("readback: unsupported XCB depth %1 (expected 24 or 32)")
                               .arg(geometry->depth));

    const xcb_visualtype_t *visual = nullptr;
    for (auto screen = xcb_setup_roots_iterator(setup); screen.rem; xcb_screen_next(&screen)) {
        if (screen.data->root != geometry->root)
            continue;
        for (auto depth = xcb_screen_allowed_depths_iterator(screen.data); depth.rem;
             xcb_depth_next(&depth)) {
            if (depth.data->depth != geometry->depth)
                continue;
            for (auto candidate = xcb_depth_visuals_iterator(depth.data); candidate.rem;
                 xcb_visualtype_next(&candidate)) {
                if (candidate.data->visual_id == attributes->visual)
                    visual = candidate.data;
            }
        }
    }
    unsigned redShift = 0, greenShift = 0, blueShift = 0;
    if (!visual || visual->_class != XCB_VISUAL_CLASS_TRUE_COLOR
        || !channelShift(visual->red_mask, redShift)
        || !channelShift(visual->green_mask, greenShift)
        || !channelShift(visual->blue_mask, blueShift)
        || (visual->red_mask & visual->green_mask)
        || (visual->red_mask & visual->blue_mask)
        || (visual->green_mask & visual->blue_mask)
        || (geometry->depth == 24
            && ((visual->red_mask | visual->green_mask | visual->blue_mask) & 0xff000000u)))
        return fail(error, QStringLiteral("readback: unsupported XCB visual (requires disjoint 8-bit TrueColor RGB)"));

    const xcb_format_t *format = nullptr;
    for (auto candidate = xcb_setup_pixmap_formats_iterator(setup); candidate.rem;
         xcb_format_next(&candidate)) {
        if (candidate.data->depth == geometry->depth)
            format = candidate.data;
    }
    if (!format || (format->bits_per_pixel != 24 && format->bits_per_pixel != 32)
        || format->bits_per_pixel < geometry->depth
        || (format->scanline_pad != 8 && format->scanline_pad != 16 && format->scanline_pad != 32)
        || (setup->image_byte_order != XCB_IMAGE_ORDER_LSB_FIRST
            && setup->image_byte_order != XCB_IMAGE_ORDER_MSB_FIRST))
        return fail(error, QStringLiteral("readback: unsupported XCB ZPixmap packing/byte order"));

    XReply<xcb_get_image_reply_t> image(
        xcb_get_image_reply(connection,
                            xcb_get_image(connection, XCB_IMAGE_FORMAT_Z_PIXMAP, drawable, 0, 0,
                                          geometry->width, geometry->height, 0xffffffffu),
                            &failure), &std::free);
    if (!image || failure)
        return xcbFailure(error, "get_image(owned client)", failure, connection);
    if (image->depth != geometry->depth || image->visual != attributes->visual)
        return fail(error, QStringLiteral("readback: XCB image visual/depth disagrees with the owned client"));

    const size_t rowBits = size_t(geometry->width) * format->bits_per_pixel;
    const size_t stride = ((rowBits + format->scanline_pad - 1) / format->scanline_pad)
                          * (format->scanline_pad / 8);
    const size_t expectedBytes = stride * geometry->height;
    const int dataLength = xcb_get_image_data_length(image.get());
    if (dataLength < 0 || size_t(dataLength) < expectedBytes || size_t(dataLength) - expectedBytes > 3)
        return fail(error, QStringLiteral("readback: truncated or incorrectly packed XCB client image"));

    pixels = QImage(geometry->width, geometry->height, QImage::Format_RGB32);
    if (pixels.isNull())
        return fail(error, QStringLiteral("readback: cannot allocate the owned client image"));
    const auto *data = xcb_get_image_data(image.get());
    const unsigned bytesPerPixel = format->bits_per_pixel / 8;
    for (int y = 0; y < pixels.height(); ++y) {
        const auto *source = data + size_t(y) * stride;
        auto *destination = reinterpret_cast<QRgb *>(pixels.scanLine(y));
        for (int x = 0; x < pixels.width(); ++x, source += bytesPerPixel) {
            quint32 value = 0;
            for (unsigned byte = 0; byte < bytesPerPixel; ++byte) {
                if (setup->image_byte_order == XCB_IMAGE_ORDER_LSB_FIRST)
                    value |= quint32(source[byte]) << (8 * byte);
                else
                    value = (value << 8) | source[byte];
            }
            // Depth-24 padding and depth-32 non-RGB bits are not evidence of alpha.
            destination[x] = qRgb((value & visual->red_mask) >> redShift,
                                   (value & visual->green_mask) >> greenShift,
                                   (value & visual->blue_mask) >> blueShift);
        }
    }
    return true;
}

bool sceneRect(QQuickItem &item, const QRectF &local, QRectF &result, QString &error)
{
    const auto a = item.mapToScene(local.topLeft());
    const auto b = item.mapToScene(local.topRight());
    const auto c = item.mapToScene(local.bottomRight());
    const auto d = item.mapToScene(local.bottomLeft());
    constexpr qreal epsilon = 0.0001;
    if (!std::isfinite(a.x()) || !std::isfinite(a.y())
        || !std::isfinite(b.x()) || !std::isfinite(b.y())
        || !std::isfinite(c.x()) || !std::isfinite(c.y())
        || !std::isfinite(d.x()) || !std::isfinite(d.y())
        || std::abs(a.y() - b.y()) > epsilon || std::abs(b.x() - c.x()) > epsilon
        || std::abs(c.y() - d.y()) > epsilon || std::abs(d.x() - a.x()) > epsilon)
        return fail(error, QStringLiteral("geometry: unsupported non-axis-aligned visible item transform"));
    result = QRectF(a, c).normalized();
    return true;
}

bool visibleRect(QQuickWindow &window, QQuickItem &item, QRectF &result, QString &error)
{
    if (item.window() != &window || !item.isVisible() || item.width() <= 0 || item.height() <= 0)
        return fail(error, QStringLiteral("geometry: sampled item is not visible in the owned window"));
    if (!sceneRect(item, item.boundingRect(), result, error))
        return false;
    result = result.intersected(QRectF(QPointF(), window.size()));
    for (auto *ancestor = item.parentItem(); ancestor; ancestor = ancestor->parentItem()) {
        if (!ancestor->clip())
            continue;
        QRectF clip;
        if (!sceneRect(*ancestor, ancestor->boundingRect(), clip, error))
            return false;
        result = result.intersected(clip);
    }
    return true;
}

QRect containedPixels(const QRectF &rect)
{
    // Keep complete device pixels within visible geometry, not its rounded-out bounding box.
    if (rect.isEmpty())
        return {};
    const int left = int(std::ceil(rect.left()));
    const int top = int(std::ceil(rect.top()));
    return QRect(left, top, int(std::floor(rect.right())) - left,
                 int(std::floor(rect.bottom())) - top);
}

bool labelRect(QQuickWindow &window, QQuickItem &label, const QRect &interior,
               QRect &result, QString &error)
{
    QRectF visible;
    if (!visibleRect(window, label, visible, error))
        return false;
    const auto contentWidth = label.property("contentWidth");
    const auto contentHeight = label.property("contentHeight");
    if (!contentWidth.isValid() || !contentHeight.isValid())
        return fail(error, QStringLiteral("geometry: contrast sampling requires an actual Label item"));
    const qreal width = contentWidth.toDouble(), height = contentHeight.toDouble();
    if (!std::isfinite(width) || !std::isfinite(height) || width <= 0 || height <= 0)
        return fail(error, QStringLiteral("blank: label has no laid-out glyph content"));

    const qreal left = label.property("leftPadding").toDouble();
    const qreal right = label.property("rightPadding").toDouble();
    const qreal top = label.property("topPadding").toDouble();
    const qreal bottom = label.property("bottomPadding").toDouble();
    const QRectF available(left, top, label.width() - left - right, label.height() - top - bottom);
    const qreal textWidth = std::min(width, available.width());
    const qreal textHeight = std::min(height, available.height());
    auto horizontal = label.property("effectiveHorizontalAlignment");
    if (!horizontal.isValid())
        horizontal = label.property("horizontalAlignment");
    const int h = horizontal.toInt(), v = label.property("verticalAlignment").toInt();
    qreal x = available.left(), y = available.top();
    if (h & Qt::AlignHCenter)
        x += (available.width() - textWidth) / 2;
    else if (h & Qt::AlignRight)
        x += available.width() - textWidth;
    if (v & Qt::AlignVCenter)
        y += (available.height() - textHeight) / 2;
    else if (v & Qt::AlignBottom)
        y += available.height() - textHeight;

    // A little local background accompanies the actual text content; neither a
    // full-width label's unrelated surroundings nor its outer border is sampled.
    const QRectF local = QRectF(x, y, textWidth, textHeight).adjusted(-2, -2, 2, 2)
                             .intersected(label.boundingRect().adjusted(1, 1, -1, -1));
    if (available.isEmpty() || local.isEmpty())
        return fail(error, QStringLiteral("geometry: label has no visible text interior"));
    QRectF text;
    if (!sceneRect(label, local, text, error))
        return false;
    result = containedPixels(text.intersected(visible).intersected(QRectF(interior)));
    if (result.isEmpty())
        return fail(error, QStringLiteral("geometry: label text lies outside its visible panel interior"));
    return true;
}

int cardDelta(const QImage &frame, const QRect &rect)
{
    int maximum = 0;
    for (int y = rect.top(); y <= rect.bottom(); ++y) {
        const auto *row = reinterpret_cast<const QRgb *>(frame.constScanLine(y));
        for (int x = rect.left(); x <= rect.right(); ++x) {
            // For each rendered pixel, C_over_white - C_over_black = 255 - A
            // in every channel. This is the exact two-card composite experiment,
            // without allocating two images; no format/opaque flag is its result.
            maximum = std::max(maximum, 255 - qAlpha(row[x]));
        }
    }
    return maximum;
}

double luminance(QRgb color)
{
    static const auto linear = [] {
        std::array<double, 256> values{};
        for (size_t i = 0; i < values.size(); ++i) {
            const double s = double(i) / 255;
            values[i] = s <= 0.04045 ? s / 12.92 : std::pow((s + 0.055) / 1.055, 2.4);
        }
        return values;
    }();
    return 0.2126 * linear[qRed(color)] + 0.7152 * linear[qGreen(color)] + 0.0722 * linear[qBlue(color)];
}

double contrast(double first, double second)
{
    return (std::max(first, second) + 0.05) / (std::min(first, second) + 0.05);
}

bool measureLabel(const QImage &pixels, const QRect &rect, Region &region, QString &error)
{
    QHash<QRgb, int> colors;
    QRgb background = 0;
    int backgroundPixels = 0;
    for (int y = rect.top(); y <= rect.bottom(); ++y) {
        const auto *row = reinterpret_cast<const QRgb *>(pixels.constScanLine(y));
        for (int x = rect.left(); x <= rect.right(); ++x) {
            const int count = ++colors[row[x]];
            if (count > backgroundPixels) {
                background = row[x];
                backgroundPixels = count;
            }
        }
    }
    region.fill = QColor::fromRgb(background);
    const qint64 samplePixels = qint64(rect.width()) * rect.height();
    if (qint64(backgroundPixels) * 5 < samplePixels)
        return fail(error, QStringLiteral("contrast: label has no stable dominant rendered background"));

    struct Tone { double ratio; int count; bool light; };
    std::vector<Tone> tones;
    tones.reserve(size_t(colors.size()));
    const double base = luminance(background);
    int lightPixels = 0, darkPixels = 0;
    for (auto it = colors.cbegin(); it != colors.cend(); ++it) {
        if (it.key() == background)
            continue;
        const double ink = luminance(it.key());
        const bool light = ink >= base;
        (light ? lightPixels : darkPixels) += it.value();
        tones.push_back({contrast(ink, base), it.value(), light});
    }
    const bool light = lightPixels > darkPixels;
    const int candidates = light ? lightPixels : darkPixels;
    if (candidates < 12)
        return fail(error, QStringLiteral("blank/non-substantive: only %1 candidate glyph pixels; "
                                         "transparency cardDelta=%2")
                               .arg(candidates).arg(region.cardDelta));

    // Use the strongest tenth of the dominant ink polarity, with at least twelve
    // real pixels. The weighted quantile cannot promote a lone extreme outlier.
    const int required = std::max(12, (candidates + 9) / 10);
    std::sort(tones.begin(), tones.end(), [](const Tone &a, const Tone &b) { return a.ratio > b.ratio; });
    int supporting = 0;
    for (const auto &tone : tones) {
        if (tone.light != light)
            continue;
        supporting += tone.count;
        if (supporting >= required) {
            region.contrast = tone.ratio;
            break;
        }
    }

    int rows = 0, multiRunRows = 0;
    std::vector<bool> columns(size_t(rect.width()), false);
    for (int y = rect.top(); y <= rect.bottom(); ++y) {
        const auto *row = reinterpret_cast<const QRgb *>(pixels.constScanLine(y));
        int runs = 0;
        bool previous = false;
        for (int x = rect.left(); x <= rect.right(); ++x) {
            const double ink = luminance(row[x]);
            const bool supported = row[x] != background && (ink >= base) == light
                                   && contrast(ink, base) >= region.contrast;
            if (supported) {
                ++region.inkPixels;
                columns[size_t(x - rect.left())] = true;
                if (!previous)
                    ++runs;
            }
            previous = supported;
        }
        rows += runs > 0;
        multiRunRows += runs >= 2;
    }
    const auto occupiedColumns = std::count(columns.cbegin(), columns.cend(), true);
    if (region.inkPixels < required || rows < 3 || occupiedColumns < 3 || multiRunRows < 3)
        return fail(error, QStringLiteral("blank/non-substantive: glyph evidence has %1 supported pixels, "
                                         "%2 rows, %3 columns and %4 separated-run rows; "
                                         "contrast=%5, transparency cardDelta=%6")
                               .arg(region.inkPixels).arg(rows).arg(occupiedColumns).arg(multiRunRows)
                               .arg(region.contrast, 0, 'f', 3).arg(region.cardDelta));
    return true;
}

} // namespace

bool inspectFrame(QQuickWindow &window, QQuickItem &navigation, QQuickItem &workspace,
                  QQuickItem &sidebarLabel, QQuickItem &bodyLabel, Frame &out, QString &error)
{
    out = Frame{};
    error.clear();
    if (QGuiApplication::platformName() != QStringLiteral("xcb")
        || window.rendererInterface()->graphicsApi() != QSGRendererInterface::Software)
        return fail(error, QStringLiteral("readback: F054 evidence requires Qt software Quick on XCB"));
    if (!window.handle() || !window.isVisible() || !window.isExposed())
        return fail(error, QStringLiteral("readback: owned Qt Quick window is not created, visible and exposed"));
    if (window.devicePixelRatio() != 1)
        return fail(error, QStringLiteral("readback: unsupported device pixel ratio (F054 requires DPR=1)"));

    const QImage frame = window.grabWindow();
    if (frame.isNull() || frame.size() != window.size() || frame.devicePixelRatio() != 1)
        return fail(error, QStringLiteral("readback: grabWindow returned no complete DPR=1 owned client frame"));
    if (frame.format() != QImage::Format_RGB32 && frame.format() != QImage::Format_ARGB32
        && frame.format() != QImage::Format_ARGB32_Premultiplied)
        return fail(error, QStringLiteral("readback: unsupported Qt software frame format %1").arg(int(frame.format())));
    if (!readClient(window, out.pixels, error))
        return false;

    const bool straightAlpha = frame.format() == QImage::Format_ARGB32;
    for (int y = 0; y < frame.height(); ++y) {
        const auto *qt = reinterpret_cast<const QRgb *>(frame.constScanLine(y));
        const auto *xcb = reinterpret_cast<const QRgb *>(out.pixels.constScanLine(y));
        for (int x = 0; x < frame.width(); ++x) {
            const QRgb expected = straightAlpha ? qPremultiply(qt[x]) : qt[x];
            const int delta = std::max({std::abs(qRed(expected) - qRed(xcb[x])),
                                        std::abs(qGreen(expected) - qGreen(xcb[x])),
                                        std::abs(qBlue(expected) - qBlue(xcb[x]))});
            if (delta > 1)
                return fail(error, QStringLiteral("readback: owned XCB client disagrees with grabWindow "
                                                 "at (%1,%2), max RGB delta=%3; frame must be settled")
                                       .arg(x).arg(y).arg(delta));
        }
    }

    QRectF navVisible, bodyVisible;
    if (!visibleRect(window, navigation, navVisible, error)
        || !visibleRect(window, workspace, bodyVisible, error))
        return false;
    // ChatWorkspace owns both RowLayout columns, including ChatNavigation.
    // Remove the full navigation area first, not merely its inset sample, and
    // keep the remaining workspace on the actual body label's side.
    const QRectF navigationOverlap = bodyVisible.intersected(navVisible);
    if (!navigationOverlap.isEmpty()) {
        QRectF bodyLabelVisible;
        if (!visibleRect(window, bodyLabel, bodyLabelVisible, error))
            return false;
        if (bodyLabelVisible.left() >= navigationOverlap.right())
            bodyVisible.setLeft(navigationOverlap.right());
        else if (bodyLabelVisible.right() <= navigationOverlap.left())
            bodyVisible.setRight(navigationOverlap.left());
        else if (bodyLabelVisible.top() >= navigationOverlap.bottom())
            bodyVisible.setTop(navigationOverlap.bottom());
        else if (bodyLabelVisible.bottom() <= navigationOverlap.top())
            bodyVisible.setBottom(navigationOverlap.top());
        else
            return fail(error, QStringLiteral("geometry: body label overlaps the navigation area"));
    }
    const QRect navInterior = containedPixels(navVisible.adjusted(2, 2, -2, -2));
    const QRect bodyInterior = containedPixels(bodyVisible.adjusted(2, 2, -2, -2));
    if (navInterior.isEmpty() || bodyInterior.isEmpty() || navInterior.intersects(bodyInterior))
        return fail(error, QStringLiteral("geometry: navigation/content require nonempty separate visible interiors"));
    out.sidebar.cardDelta = cardDelta(frame, navInterior);
    out.body.cardDelta = cardDelta(frame, bodyInterior);

    QRect sidebarText, bodyText;
    if (!labelRect(window, sidebarLabel, navInterior, sidebarText, error)
        || !measureLabel(out.pixels, sidebarText, out.sidebar, error)) {
        error.prepend(QStringLiteral("sidebar: "));
        return false;
    }
    if (!labelRect(window, bodyLabel, bodyInterior, bodyText, error)
        || !measureLabel(out.pixels, bodyText, out.body, error)) {
        error.prepend(QStringLiteral("body: "));
        return false;
    }

    // Threshold-neutral diagnostics also accompany successful evidence, so the
    // caller's opacity and low-contrast assertions retain the measured reason.
    error = QStringLiteral("sidebar: transparency/cardDelta=%1, glyph/background contrast=%2 (%3 ink pixels); "
                           "body: transparency/cardDelta=%4, glyph/background contrast=%5 (%6 ink pixels)")
                .arg(out.sidebar.cardDelta).arg(out.sidebar.contrast, 0, 'f', 3).arg(out.sidebar.inkPixels)
                .arg(out.body.cardDelta).arg(out.body.contrast, 0, 'f', 3).arg(out.body.inkPixels);
    return true;
}

} // namespace f054
