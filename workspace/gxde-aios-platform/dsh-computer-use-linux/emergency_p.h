#pragma once

#include <gxde_platform/computer_use.h>
#include <atomic>
#include <functional>

namespace gxde::platform::detail {
enum class Latch { Cold, Armed, Tripped };
using Ready = std::function<void(Status)>;
void watchShortcuts(std::atomic<Latch> &state, const Ready &ready);
void releaseIdleMonitor(IEmergencyStop &native);
} // namespace gxde::platform::detail
