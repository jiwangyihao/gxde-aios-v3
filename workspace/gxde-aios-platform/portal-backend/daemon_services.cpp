#include <gxde_portal/daemon_services.h>

#ifdef Q_OS_LINUX
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDBusServiceWatcher>
#include <QStringList>
#include <QTimer>
#include <array>
#include <memory>
#include <utility>
#endif

namespace gxde::platform {
namespace {
const QString stateKeys[] = {
    QStringLiteral("ocr"),
    QStringLiteral("tts"),
    QStringLiteral("translate"),
};

QVariantMap uniformStates(const QString &state)
{
    QVariantMap result;
    for (const auto &key : stateKeys)
        result.insert(key, state);
    return result;
}

#ifdef Q_OS_LINUX
const QStringList serviceNames = {
    QStringLiteral("com.gxde.Ocr"),
    QStringLiteral("com.gxde.daemon.ai.speaker"),
    QStringLiteral("com.gxde.daemon.ai.translate"),
};
constexpr int lookupTimeoutMs = 1000;
#endif
} // namespace

#ifdef Q_OS_LINUX
struct DaemonServices::Watch final : QObject {
    struct RegistryResult {
        bool valid = false;
        std::array<bool, 3> present{};
    };

    explicit Watch(DaemonServices *owner)
        : QObject(owner), owner(owner), bus(QDBusConnection::sessionBus()),
          names(this), refreshTimer(this)
    {
        names.setConnection(bus);
        names.setWatchMode(QDBusServiceWatcher::WatchForOwnerChange);
        names.setWatchedServices(serviceNames);
        connect(&names, &QDBusServiceWatcher::serviceOwnerChanged,
                owner, &DaemonServices::refresh);

        refreshTimer.setSingleShot(true);
        connect(&refreshTimer, &QTimer::timeout, this, &Watch::begin);
        bus.connect(QStringLiteral("org.freedesktop.DBus"),
                    QStringLiteral("/org/freedesktop/DBus"),
                    QStringLiteral("org.freedesktop.DBus"),
                    QStringLiteral("ActivatableServicesChanged"), owner, SLOT(refresh()));
        bus.connect(QString(), QStringLiteral("/org/freedesktop/DBus/Local"),
                    QStringLiteral("org.freedesktop.DBus.Local"),
                    QStringLiteral("Disconnected"), owner, SLOT(refresh()));
    }

    void request()
    {
        // Only one pair runs at a time. Any later request invalidates that pair
        // and is coalesced into a single replacement, regardless of reply order.
        dirty = true;
        if (!bus.isConnected()) {
            refreshTimer.stop();
            publish(uniformStates(QStringLiteral("unknown")));
            return;
        }
        if (pending == 0 && !refreshTimer.isActive())
            refreshTimer.start(0);
    }

    void begin()
    {
        if (!bus.isConnected()) {
            request();
            return;
        }
        dirty = false;
        directories = {};
        pending = 2;
        query(0, QStringLiteral("ListNames"));
        query(1, QStringLiteral("ListActivatableNames"));
    }

    void query(int directory, const QString &method)
    {
        auto message = QDBusMessage::createMethodCall(
                QStringLiteral("org.freedesktop.DBus"),
                QStringLiteral("/org/freedesktop/DBus"),
                QStringLiteral("org.freedesktop.DBus"), method);
        message.setAutoStartService(false);
        auto *call = new QDBusPendingCallWatcher(bus.asyncCall(message, lookupTimeoutMs), this);
        connect(call, &QDBusPendingCallWatcher::finished, this,
                [this, directory](QDBusPendingCallWatcher *finished) {
            complete(directory, finished);
        });
    }

    void complete(int directory, QDBusPendingCallWatcher *call)
    {
        if (!dirty) {
            const QDBusPendingReply<QStringList> reply = *call;
            if (reply.isValid()) {
                auto &result = directories[directory];
                result.valid = true;
                const auto registered = reply.value();
                for (int index = 0; index < serviceNames.size(); ++index)
                    result.present[index] = registered.contains(serviceNames[index]);
            }
        }
        call->deleteLater();
        if (--pending != 0)
            return;
        if (!bus.isConnected()) {
            request();
            return;
        }
        if (dirty) {
            refreshTimer.start(0);
            return;
        }

        QVariantMap next;
        for (int index = 0; index < serviceNames.size(); ++index) {
            // Either positive directory answer is useful on its own. Absence
            // requires both answers; an error must not become a negative.
            const auto state = directories[0].present[index] ? QStringLiteral("owned")
                    : directories[1].present[index] ? QStringLiteral("activatable")
                    : directories[0].valid && directories[1].valid ? QStringLiteral("absent")
                    : QStringLiteral("unknown");
            next.insert(stateKeys[index], state);
        }
        publish(std::move(next));
    }

    void publish(QVariantMap next)
    {
        if (owner->m_states == next)
            return;
        owner->m_states = std::move(next);
        Q_EMIT owner->changed();
    }

    DaemonServices *const owner;
    QDBusConnection bus;
    QDBusServiceWatcher names;
    QTimer refreshTimer;
    std::array<RegistryResult, 2> directories{};
    int pending = 0;
    bool dirty = false;
};
#endif

DaemonServices::DaemonServices(QObject *parent)
    : QObject(parent)
#ifdef Q_OS_LINUX
    , m_states(uniformStates(QStringLiteral("unknown")))
#else
    , m_states(uniformStates(QStringLiteral("unsupported")))
#endif
{
}

DaemonServices::~DaemonServices() = default;

void DaemonServices::refresh()
{
#ifdef Q_OS_LINUX
    if (!m_watch)
        m_watch = std::make_unique<Watch>(this);
    m_watch->request();
#endif
}
} // namespace gxde::platform
