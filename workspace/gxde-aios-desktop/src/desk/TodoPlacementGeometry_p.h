#pragma once

#include <QMargins>
#include <QRect>
#include <QtMath>
#include <algorithm>

namespace TodoPlacementGeometry {
// On xcb Qt reports the output origin in global desktop coordinates and the
// work-area inset in native pixels, but its size in logical units.
inline QRect xcbWorkArea(QRect reported, QPoint origin, qreal scale)
{
    if (scale == 1 || reported.isEmpty()) return reported;
    const QPointF inset = QPointF(reported.topLeft() - origin) / scale;
    const QPoint first(qCeil(inset.x()), qCeil(inset.y()));
    return {origin + first, QSize(qFloor(inset.x() + reported.width()) - first.x(),
                                  qFloor(inset.y() + reported.height()) - first.y())};
}

inline QRect fitClient(const QRect &client, const QRect &work, QMargins margins,
                       QSize minimum, QSize maximum, qreal scale)
{
    const auto space = work.marginsRemoved(margins);
    if (space.isEmpty()) return {};
    const auto size = client.size().boundedTo(space.size()).boundedTo(maximum).expandedTo(minimum);
    // Native rounding may need one logical unit of slack when pulling an axis
    // back from beyond the far edge. Never move an axis that is already in range.
    const int inset = qFuzzyCompare(scale, qreal(qRound(scale))) ? 0 : 1;
    const auto fit = [inset](int pos, int first, int extent, int length) {
        const int last = first + std::max(0, extent - length);
        return pos > last ? std::max(first, last - inset) : std::max(pos, first);
    };
    return {QPoint(fit(client.x(), space.x(), space.width(), size.width()),
                   fit(client.y(), space.y(), space.height(), size.height())), size};
}
} // namespace TodoPlacementGeometry
