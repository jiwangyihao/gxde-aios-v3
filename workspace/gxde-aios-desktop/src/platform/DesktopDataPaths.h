#pragma once

#include <QStandardPaths>

// Selected once by the desktop entry point, before constructing any storage owner.
// No override means each owner keeps its original Qt location and settings format.
namespace DesktopDataPaths {
QString selectRoot(const QString &path); // empty on success, actionable error otherwise
const QString &explicitRoot();
QString location(QStandardPaths::StandardLocation defaultLocation);
}
