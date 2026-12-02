#pragma once
#include <QColor>
#include <QImage>
#include <QString>
class QQuickItem;
class QQuickWindow;
namespace f054 {
struct Region {
    QColor fill;         // dominant rendered background underneath the sampled label
    double contrast = 0; // rendered glyph contrast supported by multiple pixels
    int inkPixels = 0;
    int cardDelta = 0;   // maximum RGB difference when composited onto two contrasting synthetic cards
};
struct Frame {
    QImage pixels;       // only the owned Qt Quick client, no desktop/root capture
    Region sidebar, body;
};
// Inspect only a mapped real Qt Quick window belonging to the current test, running
// in the dedicated F054 sandbox. Native-drawable observations must not read root pixels.
bool inspectFrame(QQuickWindow &window, QQuickItem &navigation, QQuickItem &workspace,
                  QQuickItem &sidebarLabel, QQuickItem &bodyLabel, Frame &out, QString &error);
}
