#pragma once

#include <gxde_platform/computer_use.h>

namespace gxde::platform::detail {
using Permit = std::function<bool()>;
// Private, single selected target per instance. No best-effort replay across channels.
// list appends; stable opaque IDs start with ax:, x11:, or portal:. Wayland may list a system picker.
class NativeChannel {
public:
    virtual ~NativeChannel() = default;
    // Target/session disappeared. GUI thread only; revoke the lease even when there is no pending call.
    std::function<void()> onTargetLost;
    virtual Status list(QList<ComputerWindow> &out) = 0;
    virtual Status bind(const ComputerWindow &target, LeaseLevel level, const Permit &allow) = 0;
    virtual void close() = 0;
    virtual Status inspect(QList<AccessibleNode> &nodes, const Permit &allow) = 0;
    virtual Status capture(QImage &frame, const Permit &allow) = 0;
    // After blocking calls, re-check allow immediately before every native side effect; always release down inputs.
    virtual Status act(const Input &input, const Permit &allow) = 0;
};
std::unique_ptr<NativeChannel> createAtSpiChannel();
std::unique_ptr<NativeChannel> createX11Channel();
std::unique_ptr<NativeChannel> createWaylandChannel();
} // namespace gxde::platform::detail
