#pragma once
#include <windows.h>
#include <dwmapi.h>

namespace gxde::platform::detail {
// WinError.h: DWM_E_COMPOSITIONDISABLED (not named by all MinGW-w64 SDKs).
inline constexpr HRESULT dwmCompositionDisabled = static_cast<HRESULT>(0x80263001u);
}
