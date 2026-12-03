#include "backend_p.h"

#include <QGuiApplication>
#include <QScopeGuard>
#include <QTimer>
#include <QUuid>
#include <chrono>

namespace gxde::platform::detail {
namespace {
using Clock = std::chrono::steady_clock;
Status denied() { return {Code::Denied, QStringLiteral("No current lease for this operation")}; }
Status busy() { return {Code::Busy, QStringLiteral("Another desktop operation is pending")}; }
Status stopped() { return {Code::Stopped, QStringLiteral("Emergency stop latched; local restart required")}; }

class Backend final : public IComputerUseBackend {
    std::shared_ptr<IEmergencyStop> stop;
    Consent consent;
    Channels channels;
    NativeChannel *selected = nullptr;
    ComputerWindow window;
    LeaseLevel level = LeaseLevel::Observe;
    Clock::time_point deadline;
    qint64 expiresAt = 0;
    QString token;
    quint64 epoch = 0;
    bool inCall = false, revoked = false, treeReady = false, frameReady = false;
    QTimer watchdog;

    bool permitted(quint64 generation) const {
        return selected && !revoked && epoch == generation && stop && !stop->tripped() &&
               (level != LeaseLevel::Control || stop->armed()) && Clock::now() < deadline;
    }
    Status authority() const { return stop && stop->tripped() ? stopped() : denied(); }
    void collect() {
        if (inCall || !selected || permitted(epoch)) return;
        // close() may dispatch D-Bus events; no nested operation may acquire during teardown.
        inCall = true;
        watchdog.stop();
        token.clear();
        treeReady = frameReady = false;
        auto *ch = selected;
        selected = nullptr;
        ch->close();
        inCall = false;
    }
    auto enter() {
        inCall = true;
        return qScopeGuard([this]{ inCall = false; collect(); });
    }
    Status check(const QString &lease) const {
        if (stop && stop->tripped()) return stopped();
        if (lease.isEmpty() || lease != token || !permitted(epoch)) return denied();
        return {};
    }
public:
    LeaseView view() const { return {level, !token.isEmpty() && permitted(epoch) ? expiresAt : 0}; }
    Status describe(const QString &lease, Channel &channel, LeaseView &out) const {
        if (auto s = check(lease); !s) return s;
        channel = window.channel;
        out = {level, expiresAt};
        return {};
    }
    Backend(std::shared_ptr<IEmergencyStop> s, Consent c, Channels cs)
        : stop(std::move(s)), consent(std::move(c)), channels(std::move(cs)) {
        watchdog.setInterval(20);
        QObject::connect(&watchdog, &QTimer::timeout, &watchdog, [this]{ collect(); });
    }
    ~Backend() override { revoked = true; collect(); }

    Status list(QList<ComputerWindow> &out) override {
        out.clear();
        if (inCall) return busy();
        if (stop && stop->tripped()) return stopped();
        auto guard = enter();
        Status failure{Code::Unsupported, QStringLiteral("No native channels available")};
        bool available = false;
        for (const auto &channel : channels) {
            QList<ComputerWindow> batch;
            const auto status = channel->list(batch);
            if (status) { available = true; out.append(std::move(batch)); }
            else if (status.code != Code::Unsupported || failure.code == Code::Unsupported) failure = status;
        }
        if (stop && stop->tripped()) { out.clear(); return stopped(); }
        return available ? Status{} : failure;
    }
    Status acquire(const QString &id, LeaseLevel requested, int ttlMs, QString &result) override {
        result.clear();
        if (inCall) return busy();
        collect();
        if (!stop || stop->tripped()) return stopped();
        if (selected) return busy();
        if (ttlMs <= 0 || ttlMs > 300000 || id.isEmpty() ||
            (requested != LeaseLevel::Control && requested != LeaseLevel::Observe))
            return {Code::Invalid, QStringLiteral("Select one window and a lease of 1..300000 ms")};
        if (!consent.grant || (requested == LeaseLevel::Control && !consent.confirmInput)) return denied();
        auto guard = enter();
        Status failure{Code::NotFound, QStringLiteral("Selected window is no longer available")};
        for (const auto &channel : channels) {
            QList<ComputerWindow> windows;
            auto status = channel->list(windows);
            if (!status) { if (status.code != Code::Unsupported) failure = status; continue; }
            for (const auto &candidate : windows) {
                if (candidate.id != id) continue;
                if (candidate.channel == Channel::WaylandPortal && requested == LeaseLevel::Control)
                    return {Code::Unsupported, QStringLiteral("Portal input is not window-bound. Select an AT-SPI window for control.")};
                if (!consent.grant(candidate, requested, ttlMs)) return denied();
                if (stop->tripped()) return stopped();
                if (requested == LeaseLevel::Control) {
                    if (auto armed = stop->arm(); !armed) return armed;
                    if (!stop->armed()) return stopped();
                }
                selected = channel.get(); window = candidate; level = requested;
                revoked = false; treeReady = frameReady = false;
                deadline = Clock::now() + std::chrono::milliseconds(ttlMs);
                expiresAt = std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()).count() + ttlMs;
                const Permit allow = [this, ticket = ++epoch]{ return permitted(ticket); };
                selected->onTargetLost = [this, ticket = epoch]{ if (ticket == epoch) revoked = true; };
                status = selected->bind(window, level, allow);
                if (!allow()) return authority();
                if (!status) { revoked = true; return status; }
                result = token = QUuid::createUuid().toString(QUuid::WithoutBraces);
                watchdog.start();
                return {};
            }
        }
        return failure;
    }
    void release(const QString &lease) override {
        if (!lease.isEmpty() && lease == token) { revoked = true; collect(); }
    }
    Status inspect(const QString &lease, QList<AccessibleNode> &nodes) override {
        nodes.clear();
        if (inCall) return busy();
        if (auto s = check(lease); !s) return s;
        auto guard = enter(); treeReady = false;
        const Permit allow = [this, ticket = epoch]{ return permitted(ticket); };
        auto status = selected->inspect(nodes, allow);
        if (!allow()) status = authority();
        if (!status) nodes.clear(); else treeReady = true;
        return status;
    }
    Status capture(const QString &lease, QImage &frame) override {
        frame = {};
        if (inCall) return busy();
        if (auto s = check(lease); !s) return s;
        auto guard = enter(); frameReady = false;
        const Permit allow = [this, ticket = epoch]{ return permitted(ticket); };
        auto status = selected->capture(frame, allow);
        if (!allow()) status = authority();
        if (!status) frame = {}; else frameReady = !frame.isNull();
        return status;
    }
    Status act(const QString &lease, const Input &input) override {
        if (inCall) return busy();
        if (auto s = check(lease); !s) return s;
        if (level != LeaseLevel::Control || !consent.confirmInput) return denied();
        bool observed = false;
        switch (input.kind) {
        case InputKind::ClickElement: case InputKind::SetText:
            observed = treeReady && !input.node.isEmpty(); break;
        case InputKind::ClickPoint: case InputKind::Key: observed = frameReady; break;
        }
        if (!observed) return {Code::Invalid, QStringLiteral("Observe this window again before using the requested route")};
        auto guard = enter();
        // Consume even on refusal or dispatch failure. Never replay a possibly delivered action.
        frameReady = treeReady = false;
        const Permit allow = [this, ticket = epoch]{ return permitted(ticket); };
        if (!consent.confirmInput(window, input)) return denied();
        if (!allow()) return authority();
        const auto status = selected->act(input, allow);
        return allow() ? status : authority();
    }
};
} // namespace

LeaseView leaseView(const IComputerUseBackend &native) { return static_cast<const Backend &>(native).view(); }
Status describeLease(const IComputerUseBackend &native, const QString &token, Channel &channel, LeaseView &view) {
    return static_cast<const Backend &>(native).describe(token, channel, view);
}
bool waylandSession() {
    return QGuiApplication::platformName().startsWith(QLatin1String("wayland")) ||
           qgetenv("XDG_SESSION_TYPE").toLower() == "wayland";
}
std::unique_ptr<IComputerUseBackend> guardedBackend(std::shared_ptr<IEmergencyStop> stop, Consent consent, Channels channels) {
    return std::make_unique<Backend>(std::move(stop), std::move(consent), std::move(channels));
}
} // namespace gxde::platform::detail

namespace gxde::platform {
std::unique_ptr<IComputerUseBackend> createComputerUseBackend(std::shared_ptr<IEmergencyStop> stop, Consent consent) {
    detail::Channels channels;
    channels.push_back(detail::createAtSpiChannel()); // preferred; visual access never inherits a semantic grant
    if (detail::waylandSession()) channels.push_back(detail::createWaylandChannel());
    else if (QGuiApplication::platformName() == QLatin1String("xcb")) channels.push_back(detail::createX11Channel());
    return detail::guardedBackend(std::move(stop), std::move(consent), std::move(channels));
}
} // namespace gxde::platform
