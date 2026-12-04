#pragma once

#include "status.h"
#include <QObject>
#include <memory>

namespace gxde::platform {
// Optional v1 capability. Create, call, consume signals and destroy on the GUI thread.
class INotifications : public QObject {
    Q_OBJECT
public:
    // Fresh, opaque navigation key for one original request; never reassign it. Use public,
    // generic title/body only. Ok means accepted and attributable, not displayed or clicked.
    virtual Status publish(const QString &opaqueKey, const QString &title, const QString &body) = 0;
    // Drop local correlation and any pending restoration, even during a service outage.
    // Unknown keys are inert. This neither closes a remote notice nor decides its request.
    virtual void forget(const QString &opaqueKey) = 0;
Q_SIGNALS:
    // A verified action on the current entry, consumed once. Never an approval or closure.
    void activated(const QString &opaqueKey);
    // Terminal close, expiration or live-ID collision; never activation or owner loss.
    void closed(const QString &opaqueKey);
    // A previously live entry lost its service owner. Revalidate the original request
    // before publishing this key again; restoration never replays an old wire action.
    void republishRequested(const QString &opaqueKey);
};
// Never null. Unsupported backends report their status from publish().
std::unique_ptr<INotifications> createNotifications();
// Ordinary notice: no action, key, callback or tray. Ok means accepted, not seen.
Status postNotice(const QString &title, const QString &body);
} // namespace gxde::platform
