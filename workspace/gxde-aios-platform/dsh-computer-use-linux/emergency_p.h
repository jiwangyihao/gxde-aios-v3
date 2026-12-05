#pragma once

#include <gxde_platform/computer_use.h>
#include <atomic>
#include <functional>

namespace gxde::platform::detail {
enum class Latch { Cold, Armed, Tripped };
using Ready = std::function<void(Status)>;
using OnPhysicalStop = std::function<void()>;
void watchShortcuts(std::atomic<Latch> &state, const Ready &ready, const OnPhysicalStop &persist);
// A helper also consults the user's durable stop generation. A supervisor EOF
// retires this session; an explicit stop byte also locks future sessions.
std::shared_ptr<IEmergencyStop> createHelperStop(int stopFd);
void retireHelperSession(IEmergencyStop &native);
void releaseIdleMonitor(IEmergencyStop &native);
} // namespace gxde::platform::detail
