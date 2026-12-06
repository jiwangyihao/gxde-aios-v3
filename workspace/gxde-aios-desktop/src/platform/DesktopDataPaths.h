#pragma once

#include <QStandardPaths>

// Selected once by the desktop entry point, before constructing any storage owner.
// No override means each owner keeps its original Qt location and settings format.
namespace DesktopDataPaths {
// nullptr on success; otherwise a fixed, untranslated first-failure token (never path or OS text).
const char *selectRoot(const QString &path);
const QString &explicitRoot();
QString location(QStandardPaths::StandardLocation defaultLocation);
}
