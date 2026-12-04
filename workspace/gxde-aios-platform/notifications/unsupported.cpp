#include <gxde_platform/notifications.h>

namespace gxde::platform {
namespace {
class UnsupportedNotifications final : public INotifications {
public:
    Status publish(const QString &key, const QString &, const QString &) override {
        if (key.isEmpty()) return {Code::Invalid, tr("An empty navigation key cannot identify a request")};
        return {Code::Unsupported, tr("Per-notification navigation is not implemented on this platform")};
    }
    void forget(const QString &) override {}
};
}
std::unique_ptr<INotifications> createNotifications() { return std::make_unique<UnsupportedNotifications>(); }

Status postNotice(const QString &, const QString &) {
    return {Code::Unsupported, QObject::tr("System notices are not implemented on this platform")};
}
} // namespace gxde::platform
