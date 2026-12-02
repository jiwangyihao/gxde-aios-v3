#pragma once

#include "status.h"
#include <QImage>
#include <QList>
#include <QPoint>
#include <QRect>
#include <functional>
#include <memory>

namespace gxde::platform {
enum class Channel { Accessibility, X11, WaylandPortal };
enum class LeaseLevel { Observe, Control };
struct ComputerWindow { QString id, title, application; Channel channel; };
struct AccessibleNode { QString id, parent, role, name; QRect bounds; bool actionable = false, editable = false; };
enum class InputKind { ClickElement, SetText, ClickPoint, Key };
// ClickPoint uses frame-local pixels from the last observation. Key is one named key, not a shell/hotkey string.
struct Input { InputKind kind; QString node, text; QPoint point; };
struct Consent {
    // Trusted local UI, never model-provided booleans. Missing callbacks deny. Both may run a nested event loop.
    std::function<bool(const ComputerWindow &, LeaseLevel, int ttlMs)> grant;
    std::function<bool(const ComputerWindow &, const Input &)> confirmInput;
};
class IEmergencyStop {
public:
    virtual ~IEmergencyStop() = default;
    // Arm from trusted UI. A tripped instance is terminal: create a new session, never remotely reset it.
    virtual Status arm() = 0;
    virtual bool armed() const noexcept = 0;
    virtual bool tripped() const noexcept = 0;
    virtual void trip() noexcept = 0;
};
class IComputerUseBackend {
public:
    virtual ~IComputerUseBackend() = default;
    // Operations run on the GUI thread. One finite lease; revocation/expiry/stop never implies replay.
    virtual Status list(QList<ComputerWindow> &windows) = 0;
    virtual Status acquire(const QString &windowId, LeaseLevel level, int ttlMs, QString &lease) = 0;
    virtual void release(const QString &lease) = 0;
    virtual Status inspect(const QString &lease, QList<AccessibleNode> &nodes) = 0;
    virtual Status capture(const QString &lease, QImage &frame) = 0;
    virtual Status act(const QString &lease, const Input &input) = 0;
};
// Linux native factories. Windows/macOS use their Cordis providers, not these two factories.
std::shared_ptr<IEmergencyStop> createEmergencyStop();
std::unique_ptr<IComputerUseBackend> createComputerUseBackend(std::shared_ptr<IEmergencyStop> stop, Consent consent);
} // namespace gxde::platform
