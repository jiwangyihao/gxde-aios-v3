#pragma once

#include "native_channel.h"
#include <QDBusArgument>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusServiceWatcher>
#include <QDBusUnixFileDescriptor>
#include <QObject>
#include <QSet>
#include <QTimer>
#include <QVariantMap>
#include <optional>

namespace gxde::platform::detail {
struct PortalStream {
    uint node = 0;
    QVariantMap properties;
};
using PortalStreams = QList<PortalStream>;
QDBusArgument &operator<<(QDBusArgument &argument, const PortalStream &stream);
const QDBusArgument &operator>>(const QDBusArgument &argument, PortalStream &stream);

// One dedicated bus connection per grant. Disconnecting also cancels requests
// whose method reply/session handle has not arrived yet.
class PortalSession final : public QObject {
    Q_OBJECT
public:
    explicit PortalSession(QObject *parent = nullptr);
    ~PortalSession() override;
    Status available();
    Status open(const Permit &allow);
    Status check(const Permit &allow);
    void close();
    bool active() const noexcept { return active_; }
    uint node() const noexcept { return node_; }
    quint64 serial() const noexcept { return serial_; }
    const QDBusUnixFileDescriptor &remote() const noexcept { return remote_; }

signals:
    void invalidated();
    void revoked();

private slots:
    void sessionClosed(const QVariantMap &details, const QDBusMessage &message);
    void ownerChanged(const QString &name, const QString &oldOwner, const QString &newOwner);

private:
    Status connectPortal(const Permit &allow);
    Status capabilities(uint &version);
    Status continuing();
    Status call(const QDBusMessage &message, QDBusMessage &reply, int timeoutMs = 5000);
    Status request(const QString &method, QVariantList arguments,
                   QVariantMap options, QVariantMap &results);
    void invalidate(Status status);
    QDBusMessage method(const QString &interface, const QString &name) const;

    std::optional<QDBusConnection> bus_;
    QDBusServiceWatcher *watcher_ = nullptr;
    QString connectionName_, owner_, sender_, session_;
    std::optional<QString> observedOwner_;
    QSet<QString> requests_;
    Permit permit_;
    QTimer permitTimer_;
    QDBusUnixFileDescriptor remote_;
    Status terminal_{Code::Stopped, QStringLiteral("No portal session")};
    uint node_ = 0;
    quint64 serial_ = 0;
    bool active_ = false;
};
} // namespace gxde::platform::detail

Q_DECLARE_METATYPE(gxde::platform::detail::PortalStream)
Q_DECLARE_METATYPE(gxde::platform::detail::PortalStreams)
