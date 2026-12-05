#pragma once

#include <windows.h>
#include <shellapi.h>
#include <QString>

namespace gxde::platform::detail {
using WindowStoreQuery = decltype(&::SHGetPropertyStoreForWindow);

WindowStoreQuery systemWindowStoreQuery();
// Descriptive metadata only. An empty result must never confer or revoke ownership.
QString taskApplicationId(HWND window, DWORD pid, WindowStoreQuery query = systemWindowStoreQuery());
} // namespace gxde::platform::detail
