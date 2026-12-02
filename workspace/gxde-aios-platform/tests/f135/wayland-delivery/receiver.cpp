// Standalone, mapped xdg-shell client. No expected sample, Qt drag plugin, store or source IPC.
#include "../isolation.h"
#include "xdg-shell-client.h"
#include <wayland-client.h>
#include <QCryptographicHash>
#include <QElapsedTimer>
#include <QTemporaryFile>
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <poll.h>

namespace {
constexpr int width = 320, height = 240;
constexpr char mime[] = "text/plain";
struct Window {
    wl_display *display = nullptr;
    wl_compositor *compositor = nullptr;
    wl_shm *shm = nullptr;
    wl_seat *seat = nullptr;
    wl_data_device_manager *manager = nullptr;
    wl_data_device *device = nullptr;
    wl_surface *surface = nullptr;
    wl_buffer *buffer = nullptr;
    xdg_wm_base *shell = nullptr;
    xdg_surface *xdg = nullptr;
    xdg_toplevel *top = nullptr;
    wl_data_offer *offer = nullptr;
    bool offersPlain = false, entered = false, mapped = false, quit = false, failed = false;
    int enters = 0, drops = 0, reads = 0, accepts = 0;
    void error(const char *reason) {
        failed = true;
        f135::publish({{"e", "error"}, {"reason", reason}});
    }
    void forget() {
        if (offer) wl_data_offer_destroy(offer);
        offer = nullptr; offersPlain = entered = false;
    }
    void receive() {
        ++drops;
        if (!entered || !offer || reads != 0) { error("drop without one negotiated native offer"); return; }
        int ends[2];
        if (pipe2(ends, O_CLOEXEC) < 0) { error("cannot create offer pipe"); return; }
        ++reads;
        wl_data_offer_receive(offer, mime, ends[1]);
        close(ends[1]);
        const bool flushed = wl_display_flush(display) >= 0;
        QByteArray bytes;
        bool eof = false;
        QElapsedTimer clock; clock.start();
        while (flushed && clock.elapsed() < 2000 && bytes.size() <= 4096) {
            pollfd fd{ends[0], POLLIN, 0};
            const int status = poll(&fd, 1, int(2000 - clock.elapsed()));
            if (status < 0 && errno == EINTR) continue;
            if (status < 1 || !(fd.revents & (POLLIN | POLLHUP))) break;
            char block[1024];
            const auto n = read(ends[0], block, sizeof block);
            if (n == 0) { eof = true; break; }
            if (n < 0) { if (errno == EINTR) continue; break; }
            bytes.append(block, n);
        }
        close(ends[0]);
        if (!eof || bytes.isEmpty() || bytes.size() > 4096) { error("no bounded complete MIME transfer"); return; }
        ++accepts;
        f135::publish({{"e", "drop"}, {"accepted", true}, {"mime", mime}, {"reads", reads}, {"eof", true},
            {"method", "wl_data_offer.receive"}, {"boundOfferVersion", int(wl_data_offer_get_version(offer))},
            {"length", bytes.size()}, {"bytes64", QString::fromLatin1(bytes.toBase64())},
            {"sha256", QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex())}});
        // Version 1 has no finish or set_actions request. The consumer has bytes, not a source-side receipt.
        forget();
    }
};
Window &win(void *data) { return *static_cast<Window *>(data); }
const wl_registry_listener globals{
    [](void *d, wl_registry *registry, uint32_t name, const char *iface, uint32_t) {
        const auto bind = [&](const wl_interface &i) { return wl_registry_bind(registry, name, &i, 1); };
        auto &w = win(d);
        if (!strcmp(iface, "wl_compositor")) w.compositor = static_cast<wl_compositor *>(bind(wl_compositor_interface));
        else if (!strcmp(iface, "wl_shm")) w.shm = static_cast<wl_shm *>(bind(wl_shm_interface));
        else if (!strcmp(iface, "wl_seat")) w.seat = static_cast<wl_seat *>(bind(wl_seat_interface));
        else if (!strcmp(iface, "wl_data_device_manager")) w.manager = static_cast<wl_data_device_manager *>(bind(wl_data_device_manager_interface));
        else if (!strcmp(iface, "xdg_wm_base")) w.shell = static_cast<xdg_wm_base *>(bind(xdg_wm_base_interface));
    }, [](void *, wl_registry *, uint32_t) {}
};
const wl_data_offer_listener offered{
    [](void *d, wl_data_offer *offer, const char *kind) { auto &w = win(d); if (offer == w.offer && !strcmp(kind, mime)) w.offersPlain = true; }
};
const wl_data_device_listener drag{
    [](void *d, wl_data_device *, wl_data_offer *offer) {
        auto &w = win(d); w.forget(); w.offer = offer; wl_data_offer_add_listener(offer, &offered, d);
    },
    [](void *d, wl_data_device *, uint32_t serial, wl_surface *surface, wl_fixed_t x, wl_fixed_t y, wl_data_offer *offer) {
        auto &w = win(d); ++w.enters;
        w.entered = offer && offer == w.offer && w.offersPlain && surface == w.surface && w.mapped &&
            wl_fixed_to_double(x) >= 0 && wl_fixed_to_double(x) < width && wl_fixed_to_double(y) >= 0 && wl_fixed_to_double(y) < height;
        if (offer) wl_data_offer_accept(offer, serial, w.entered ? mime : nullptr);
        f135::publish({{"e", "hover"}, {"offered", w.offersPlain ? mime : ""}, {"willing", w.entered}, {"reads", w.reads}});
    },
    [](void *d, wl_data_device *) { win(d).forget(); },
    [](void *, wl_data_device *, uint32_t, wl_fixed_t, wl_fixed_t) {},
    [](void *d, wl_data_device *) { win(d).receive(); },
    [](void *d, wl_data_device *, wl_data_offer *selection) { if (selection && selection == win(d).offer) win(d).forget(); }
};
const xdg_wm_base_listener ping{[](void *, xdg_wm_base *s, uint32_t serial) { xdg_wm_base_pong(s, serial); }};
const xdg_surface_listener configure{[](void *d, xdg_surface *xdg, uint32_t serial) {
    auto &w = win(d); xdg_surface_ack_configure(xdg, serial);
    if (!w.mapped) {
        w.mapped = true;
        wl_surface_attach(w.surface, w.buffer, 0, 0);
        wl_surface_damage(w.surface, 0, 0, width, height);
        wl_surface_commit(w.surface);
        f135::publish({{"e", "ready"}, {"width", width}, {"height", height}, {"role", "xdg_toplevel"},
                       {"receiver", "independent libwayland client"}, {"dataDeviceVersion", int(wl_data_device_get_version(w.device))}});
    }
}};
const xdg_toplevel_listener topEvents{
    [](void *, xdg_toplevel *, int32_t, int32_t, wl_array *) {},
    [](void *d, xdg_toplevel *) { win(d).quit = true; }
};
}
int main(int argc, char **argv) {
    if (!f135::isolated() || qgetenv("QT_QPA_PLATFORM") != "wayland" || argc != 2) return 64;
    const bool observe = !strcmp(argv[1], "observe-touch");
    if (!observe && strcmp(argv[1], "accept-pinned")) return 64;
    Window w;
    w.display = wl_display_connect(nullptr);
    if (!w.display) return 2;
    auto *registry = wl_display_get_registry(w.display);
    wl_registry_add_listener(registry, &globals, &w);
    if (wl_display_roundtrip(w.display) < 0 || !w.compositor || !w.shm || !w.shell || !w.seat || !w.manager) return 2;
    xdg_wm_base_add_listener(w.shell, &ping, &w);
    w.device = wl_data_device_manager_get_data_device(w.manager, w.seat);
    wl_data_device_add_listener(w.device, &drag, &w);
    QTemporaryFile backing(QStringLiteral("/tmp/f135-target-XXXXXX"));
    constexpr int length = width * height * 4;
    if (!backing.open() || !backing.resize(length)) return 3;
    auto *pixels = reinterpret_cast<uint32_t *>(backing.map(0, length));
    if (!pixels) return 3;
    std::fill_n(pixels, width * height, 0xff316077u);
    for (int y = 8; y < height-8; ++y) std::fill(pixels + y*width + 8, pixels + (y+1)*width - 8, 0xff274453u);
    auto *pool = wl_shm_create_pool(w.shm, backing.handle(), length);
    w.buffer = wl_shm_pool_create_buffer(pool, 0, width, height, width*4, WL_SHM_FORMAT_XRGB8888);
    wl_shm_pool_destroy(pool);
    w.surface = wl_compositor_create_surface(w.compositor);
    w.xdg = xdg_wm_base_get_xdg_surface(w.shell, w.surface);
    xdg_surface_add_listener(w.xdg, &configure, &w);
    w.top = xdg_surface_get_toplevel(w.xdg);
    xdg_toplevel_add_listener(w.top, &topEvents, &w);
    xdg_toplevel_set_title(w.top, "F135 independent text receiver");
    xdg_toplevel_set_app_id(w.top, "org.gxde.probe.F135Receiver");
    wl_surface_commit(w.surface);
    while (!w.failed && !w.quit) {
        while (wl_display_prepare_read(w.display) < 0) if (wl_display_dispatch_pending(w.display) < 0) return 4;
        const int sent = wl_display_flush(w.display);
        if (sent < 0 && errno != EAGAIN) { wl_display_cancel_read(w.display); return 4; }
        pollfd fds[]{{wl_display_get_fd(w.display), short(POLLIN | (sent < 0 ? POLLOUT : 0)), 0}, {STDIN_FILENO, POLLIN, 0}};
        const int rc = poll(fds, 2, 8000);
        if (rc < 1 || !(fds[0].revents & POLLIN)) wl_display_cancel_read(w.display);
        else if (wl_display_read_events(w.display) < 0) return 4;
        if (rc < 0 && errno == EINTR) continue;
        if (rc < 1 || fds[0].revents & (POLLERR|POLLHUP|POLLNVAL) || wl_display_dispatch_pending(w.display) < 0) return 4;
        if (fds[1].revents & (POLLIN|POLLHUP)) {
            char command;
            if (read(STDIN_FILENO, &command, 1) != 1) break;
            if (command != 's') return 5;
            f135::publish({{"e", "summary"}, {"reads", w.reads}, {"drops", w.drops}, {"accepts", w.accepts}, {"enters", w.enters}});
        }
    }
    w.forget(); xdg_toplevel_destroy(w.top); xdg_surface_destroy(w.xdg); wl_surface_destroy(w.surface);
    wl_buffer_destroy(w.buffer); wl_data_device_destroy(w.device); wl_data_device_manager_destroy(w.manager);
    wl_seat_destroy(w.seat); xdg_wm_base_destroy(w.shell); wl_shm_destroy(w.shm); wl_compositor_destroy(w.compositor);
    wl_registry_destroy(registry);
    const bool healthy = wl_display_roundtrip(w.display) >= 0;
    wl_display_disconnect(w.display);
    // In observation mode, the verifier (not the target) judges zero versus one delivery.
    return healthy && !w.failed && (observe || w.accepts == 1) ? 0 : 6;
}
