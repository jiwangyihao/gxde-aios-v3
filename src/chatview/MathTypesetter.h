#pragma once

#include <QColor>
#include <QFont>
#include <QImage>
#include <QStringView>

namespace MathTypesetter {
// A null image means that the complete expression must remain literal. No external
// fonts, files, URLs, TeX processes, or rich-text interpreters are used here.
QImage render(QStringView expression, const QFont &font, const QColor &color,
              bool display, qint64 pixelBudget);
}
