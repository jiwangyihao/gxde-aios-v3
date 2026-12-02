#pragma once

#include "status.h"
#include <QObject>
#include <memory>

namespace gxde::platform {
// Optional v1 capability. Create, publish, consume signals and destroy on the GUI thread.
class INotifications : public QObject {
    Q_OBJECT
public:
    // Fresh, opaque navigation key for one original request; never reassign it. Use public,
    // generic title/body only. Ok means accepted and attributable, not displayed or clicked.
    virtual Status publish(const QString &opaqueKey, const QString &title, const QString &body) = 0;
Q_SIGNALS:
    // Only a verified action on that entry. Never an approval, dismissal or timeout.
    void activated(const QString &opaqueKey);
};
// Never null. Unsupported backends report their status from publish().
std::unique_ptr<INotifications> createNotifications();
// Ordinary notice: no action, key, callback or tray. Ok means accepted, not seen.
Status postNotice(const QString &title, const QString &body);
} // namespace gxde::platform
