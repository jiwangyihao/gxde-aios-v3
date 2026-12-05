#include "backend_p.h"
#include "emergency_p.h"
#include "local_stop_gate.h"
#include <QGuiApplication>
#include <QThread>
#include <xcb/xcb.h>
#include <xcb/xcbext.h>
#include <chrono>
#include <cstdlib>
#include <future>
#include <thread>

#include <cerrno>
#include <poll.h>
#include <sys/ioctl.h>
namespace gxde::platform::detail {
namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
template<class T> using XReply = std::unique_ptr<T, decltype(&std::free)>;

class Shake {
    struct Axis {
        int extreme = 0, direction = 0;
        bool started = false;
        Clock::time_point older{}, newer{};
        bool sample(int p, Clock::time_point now) {
            if (!started) { extreme = p; started = true; return false; }
            const int delta = p - extreme;
            if (!direction) {
                if (qAbs(delta) >= 28) { direction = delta > 0 ? 1 : -1; extreme = p; }
            } else if (direction * delta >= 0) extreme = p;
            else if (direction * delta <= -28) {
                direction = -direction; extreme = p;
                const bool rapid = older != Clock::time_point{} && now - older <= 350ms;
                older = newer; newer = now;
                return rapid;
            }
            return false;
        }
    } x, y;
public:
    bool sample(QPoint p, Clock::time_point now) { return x.sample(p.x(), now) || y.sample(p.y(), now); }
};

void watchX11(std::atomic<Latch> &state, const Ready &ready, const OnPhysicalStop &persist) {
    int screen = 0;
    std::unique_ptr<xcb_connection_t, decltype(&xcb_disconnect)> conn(xcb_connect(nullptr, &screen), xcb_disconnect);
    auto *c = conn.get();
    if (xcb_connection_has_error(c)) return ready({Code::Unsupported, QStringLiteral("Cannot arm the local X11 stop monitor")});
    const auto *setup = xcb_get_setup(c);
    auto it = xcb_setup_roots_iterator(setup);
    for (int i = 0; i < screen && it.rem; ++i) xcb_screen_next(&it);
    if (!it.rem) return ready({Code::Failed, QStringLiteral("No X11 screen for stop chord")});
    const auto root = it.data->root;
    const int count = setup->max_keycode - setup->min_keycode + 1;
    XReply<xcb_get_keyboard_mapping_reply_t> keys(xcb_get_keyboard_mapping_reply(c,
        xcb_get_keyboard_mapping(c, setup->min_keycode, count), nullptr), std::free);
    if (!keys) return ready({Code::Failed, QStringLiteral("Cannot resolve the physical stop chord")});
    const auto *map = xcb_get_keyboard_mapping_keysyms(keys.get());
    xcb_keycode_t esc = 0;
    for (int i = 0; i < count && !esc; ++i)
        if (keys->keysyms_per_keycode && map[i*keys->keysyms_per_keycode] == 0xff1b) esc = setup->min_keycode+i;
    if (!esc) return ready({Code::Unsupported, QStringLiteral("Escape is not mapped on this screen")});
    // Passive grabs receive only the safety chord, never a stream of typed keys.
    for (int locks : {0, int(XCB_MOD_MASK_LOCK), int(XCB_MOD_MASK_2), int(XCB_MOD_MASK_LOCK | XCB_MOD_MASK_2)}) {
        auto cookie = xcb_grab_key_checked(c, 0, root, XCB_MOD_MASK_CONTROL | XCB_MOD_MASK_1 | locks, esc,
                                           XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC);
        XReply<xcb_generic_error_t> err(xcb_request_check(c, cookie), std::free);
        if (err) return ready({Code::Denied, QStringLiteral("Ctrl+Alt+Escape is unavailable; control disabled")});
    }
    Shake shake;
    auto pending = xcb_query_pointer(c, root); xcb_flush(c);
    auto sent = Clock::now();
    ready({});
    while (state.load() == Latch::Armed && !xcb_connection_has_error(c)) {
        bool trip = false;
        while (auto *raw = xcb_poll_for_event(c)) {
            XReply<xcb_generic_event_t> event(raw, std::free);
            const auto kind = event->response_type & 0x7f;
            if (kind == XCB_KEY_PRESS || kind == XCB_MAPPING_NOTIFY || kind == 0) { trip = true; break; }
        }
        if (trip) break;
        void *raw = nullptr; xcb_generic_error_t *error = nullptr;
        if (xcb_poll_for_reply(c, pending.sequence, &raw, &error)) {
            XReply<xcb_query_pointer_reply_t> pos(static_cast<xcb_query_pointer_reply_t *>(raw), std::free);
            XReply<xcb_generic_error_t> err(error, std::free);
            if (err || !pos || !pos->same_screen || shake.sample({pos->root_x, pos->root_y}, Clock::now())) break;
            pending = xcb_query_pointer(c, root); xcb_flush(c); sent = Clock::now();
        } else if (Clock::now() - sent > 150ms) break; // unresponsive server: cannot promise a physical stop
        std::this_thread::sleep_for(4ms);
    }
    auto expected = Latch::Armed;
    if (state.compare_exchange_strong(expected, Latch::Tripped)) persist();
}

class Stop final : public IEmergencyStop {
    mutable std::atomic<Latch> state{Latch::Cold};
    const int stopFd;
    std::unique_ptr<LocalStopGate> gate;
    void persistStop() const noexcept {
        if (gate && !gate->trip()) qWarning("Cannot persist desktop emergency stop; this session remains blocked");
    }
    std::unique_ptr<QThread> thread;
public:
    explicit Stop(int fd = -1, std::unique_ptr<LocalStopGate> local = {}) : stopFd(fd), gate(std::move(local)) {}
    void retire() noexcept { state.store(Latch::Tripped); }
    ~Stop() override { retire(); if (thread) thread->wait(); }
    void releaseIdle() {
        auto expected = Latch::Armed;
        if (state.compare_exchange_strong(expected, Latch::Cold) && thread) { thread->wait(); thread.reset(); }
    }
    Status arm() override {
        if (tripped()) return {Code::Stopped, QStringLiteral("Physical stop already tripped")};
        if (armed()) return {};
        const bool wayland = waylandSession();
        if (!wayland && QGuiApplication::platformName() != QLatin1String("xcb"))
            return {Code::Unsupported, QStringLiteral("No independent physical stop channel")};
        std::promise<Status> result;
        auto future = result.get_future();
        thread.reset(QThread::create([this, wayland, promise = std::move(result)]() mutable {
            const Ready ready = [this, &promise](Status s) {
                auto before = Latch::Cold;
                if (s && !state.compare_exchange_strong(before, Latch::Armed))
                    s = {Code::Stopped, QStringLiteral("Stop tripped during setup")};
                promise.set_value(s);
            };
            const OnPhysicalStop persist = [this] { persistStop(); };
            if (wayland) watchShortcuts(state, ready, persist); else watchX11(state, ready, persist);
        }));
        thread->start();
        const auto status = future.get();
        if (!status) { thread->wait(); thread.reset(); }
        return status;
    }
    bool armed() const noexcept override { return state.load() == Latch::Armed; }
    bool tripped() const noexcept override {
        if (state.load() == Latch::Tripped) return true;
        if (gate && gate->blocked()) { state.store(Latch::Tripped); return true; }
        if (stopFd < 0) return false;
        // Check at each native permit too: queued GUI work may beat the fd notifier.
        // Do not drain fd 3: concurrent permit checks must see a terminal stop.
        pollfd fd{stopFd, POLLIN, 0};
        int result;
        do { result = ::poll(&fd, 1, 0); } while (result < 0 && errno == EINTR);
        if (result != 0 && state.exchange(Latch::Tripped) != Latch::Tripped) {
            int queued = 0;
            if (result > 0 && (fd.revents & POLLIN) && ::ioctl(stopFd, FIONREAD, &queued) == 0 && queued > 0)
                persistStop();
        }
        return state.load() == Latch::Tripped;
    }
    void trip() noexcept override { if (state.exchange(Latch::Tripped) != Latch::Tripped) persistStop(); }
};
} // namespace
void releaseIdleMonitor(IEmergencyStop &native) { static_cast<Stop &>(native).releaseIdle(); }
std::shared_ptr<IEmergencyStop> createHelperStop(int fd) { return std::make_shared<Stop>(fd, std::make_unique<LocalStopGate>()); }
void retireHelperSession(IEmergencyStop &native) { static_cast<Stop &>(native).retire(); }
} // namespace gxde::platform::detail
namespace gxde::platform {
std::shared_ptr<IEmergencyStop> createEmergencyStop() { return std::make_shared<detail::Stop>(); }
} // namespace gxde::platform
