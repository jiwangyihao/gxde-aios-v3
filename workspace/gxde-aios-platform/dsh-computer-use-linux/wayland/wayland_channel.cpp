#include "native_channel.h"
#include "pipewire_capture.h"
#include "portal_session.h"
#include <QScopedValueRollback>

namespace gxde::platform::detail {
namespace {
const QString pickerId = QStringLiteral("portal:window-picker");

class WaylandChannel final : public NativeChannel {
public:
    WaylandChannel()
    {
        QObject::connect(&session_, &PortalSession::invalidated,
                         &capture_, &PipeWireCapture::close);
        QObject::connect(&session_, &PortalSession::revoked, &session_, [this] {
            if (onTargetLost)
                onTargetLost();
        });
        QObject::connect(&capture_, &PipeWireCapture::failed, &session_, [this] {
            session_.close();
            if (onTargetLost)
                onTargetLost();
        });
    }

    ~WaylandChannel() override { close(); }

    Status list(QList<ComputerWindow> &out) override
    {
        if (busy_)
            return {Code::Busy, QStringLiteral("A Wayland operation is already pending")};
        QScopedValueRollback<bool> busy(busy_, true);
        PortalSession probe;
        const Status status = probe.available();
        if (!status)
            return status;
        out.append({pickerId, QStringLiteral("Choose one window in the system sharing dialog"),
                    QStringLiteral("Desktop portal"), Channel::WaylandPortal});
        return {};
    }

    Status bind(const ComputerWindow &target, LeaseLevel level, const Permit &allow) override
    {
        if (busy_)
            return {Code::Busy, QStringLiteral("A Wayland operation is already pending")};
        QScopedValueRollback<bool> busy(busy_, true);
        if (target.id != pickerId || target.channel != Channel::WaylandPortal)
            return {Code::NotFound, QStringLiteral("Unknown portal window chooser")};
        close();
        if (!allow || !allow())
            return {Code::Stopped, QStringLiteral("Window-sharing permit was revoked")};
        // RemoteDesktop's absolute pointer/touch stream argument is only a
        // coordinate reference. Button/key injection has no target argument;
        // even touch injection does not guarantee routing to an unobscured
        // selected window. Never request seat-wide devices for window capture.
        if (level != LeaseLevel::Observe)
            return {Code::Unsupported,
                    QStringLiteral("RemoteDesktop cannot guarantee window-only input; use scoped accessibility actions")};
        return session_.open(allow);
    }

    void close() override
    {
        session_.close();
        capture_.close();
    }

    Status inspect(QList<AccessibleNode> &nodes, const Permit &allow) override
    {
        nodes.clear();
        if (busy_)
            return {Code::Busy, QStringLiteral("A Wayland operation is already pending")};
        const Status status = session_.check(allow);
        if (!status)
            return status;
        return {Code::Unsupported, QStringLiteral("ScreenCast does not expose an accessibility tree")};
    }

    Status capture(QImage &frame, const Permit &allow) override
    {
        frame = QImage();
        if (busy_)
            return {Code::Busy, QStringLiteral("A Wayland operation is already pending")};
        QScopedValueRollback<bool> busy(busy_, true);
        Status status = session_.check(allow);
        if (!status)
            return status;
        const Permit permitted = [this, &allow] { return bool(session_.check(allow)); };
        if (!capture_.opened()) {
            status = capture_.open(session_.remote(), session_.node(), session_.serial(), permitted);
            if (!status) {
                close();
                return status;
            }
        }
        status = capture_.capture(frame, permitted);
        if (!status)
            close();
        return status;
    }

    Status act(const Input &, const Permit &allow) override
    {
        if (busy_)
            return {Code::Busy, QStringLiteral("A Wayland operation is already pending")};
        const Status status = session_.check(allow);
        if (!status)
            return status;
        return {Code::Unsupported,
                QStringLiteral("Portal input is not provably confined to the selected window; no input was sent")};
    }

private:
    PortalSession session_;
    PipeWireCapture capture_;
    bool busy_ = false;
};
} // namespace

std::unique_ptr<NativeChannel> createWaylandChannel()
{
    return std::make_unique<WaylandChannel>();
}
} // namespace gxde::platform::detail
