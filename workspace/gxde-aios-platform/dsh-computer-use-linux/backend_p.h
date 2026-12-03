#pragma once

#include "native_channel.h"
#include <vector>

namespace gxde::platform::detail {
using Channels = std::vector<std::unique_ptr<NativeChannel>>;
std::unique_ptr<IComputerUseBackend> guardedBackend(std::shared_ptr<IEmergencyStop>, Consent, Channels);
struct LeaseView { LeaseLevel level; qint64 expiresAt; }; // zero when no usable lease
LeaseView leaseView(const IComputerUseBackend &native);
Status describeLease(const IComputerUseBackend &native, const QString &token, Channel &channel, LeaseView &view);
bool waylandSession();
} // namespace gxde::platform::detail
