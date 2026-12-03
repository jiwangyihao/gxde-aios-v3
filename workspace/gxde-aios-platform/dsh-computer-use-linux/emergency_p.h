#pragma once

#include <gxde_platform/computer_use.h>
#include <atomic>
#include <functional>

namespace gxde::platform::detail {
enum class Latch { Cold, Armed, Tripped };
using Ready = std::function<void(Status)>;
void watchShortcuts(std::atomic<Latch> &state, const Ready &ready);
// Non-owning, stop-only descriptor; its lifetime must cover the session. Bytes, EOF and errors all latch stop.
std::shared_ptr<IEmergencyStop> createSupervisedStop(int stopFd);
void releaseIdleMonitor(IEmergencyStop &native);
} // namespace gxde::platform::detail
