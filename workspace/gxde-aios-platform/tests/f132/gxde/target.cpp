#include "native_private.h"
#include "f132-xdg-shell-client.h"

#include <QCryptographicHash>
#include <QElapsedTimer>
#include <QHash>
#include <QJsonArray>
#include <QSet>
#include <QStringList>
#include <algorithm>
#include <map>
#include <poll.h>
#include <sys/mman.h>
#include <wayland-client.h>

namespace {
constexpr char title[] = "F132 cross receiver";
constexpr char appId[] = "org.gxde.F132.CrossReceiver";
constexpr qsizetype byteLimit = 1024 * 1024;
constexpr qint64 transferTimeout = 2000;

// The receive-on-drop, single native pipe mechanism is adapted from the locked
// F030 pipe-surface.dDcz7o/fixture/peer.cpp (receipt SHA-256
// 445752817dcb1e5d78e3b94a7ec9dcdbfa94de5ec397a6f7d855960db0e75853).
// This peer neither links a Qt drop widget nor receives an expected payload.
class Target {
    struct Output {
        wl_output *handle = nullptr;
        QString name;
        int scale = 1;
        int modeWidth = 0, modeHeight = 0;
    };
    struct Offer {
        QStringList formats;
        uint32_t sourceActions = 0, action = 0;
    };
    wl_display *display = nullptr;
    wl_registry *registry = nullptr;
    wl_compositor *compositor = nullptr;
    wl_shm *shm = nullptr;
    wl_seat *seat = nullptr;
    wl_data_device_manager *manager = nullptr;
    wl_data_device *device = nullptr;
    xdg_wm_base *shell = nullptr;
    wl_surface *surface = nullptr;
    xdg_surface *xdg = nullptr;
    xdg_toplevel *top = nullptr;
    wl_buffer *buffer = nullptr;
    wl_callback *frame = nullptr;
    std::map<uint32_t, Output> outputs;
    QSet<wl_output *> enteredOutputs;
    wl_output *assigned = nullptr;
    QHash<wl_data_offer *, Offer> offers;
    wl_data_offer *activeOffer = nullptr, *receivingOffer = nullptr;
    uint32_t enterSerial = 0, offerId = 0, receiveOfferId = 0;
    uint32_t sourceActions = 0, negotiatedAction = 0;
    int width = 0, height = 0;
    int bufferWidth = 0, bufferHeight = 0;
    int backing = -1, readFd = -1, receiveFd = -1, originalReadFd = -1;
    void *pixels = MAP_FAILED;
    size_t bufferBytes = 0;
    qint64 pipeDevice = 0, pipeInode = 0;
    bool mapped = false, fullscreen = false, willing = false;
    bool ready = false, quit = false, enteredHere = false, eof = false, finishSent = false;
    qint64 enters = 0, drops = 0, reads = 0, accepts = 0, receiveStarted = 0;
    const QString requestedOutput;
    const pid_t compositorPid;
    QElapsedTimer clock;
    QJsonArray offered;
    QJsonValue receivedMime = QJsonValue::Null, error = QJsonValue::Null;
    QByteArray bytes;

    static Target &self(void *data) { return *static_cast<Target *>(data); }
    static qint64 id(const void *proxy)
    {
        return proxy ? wl_proxy_get_id(reinterpret_cast<wl_proxy *>(const_cast<void *>(proxy))) : 0;
    }

    void fail(const char *reason)
    {
        if (error.isNull()) error = QString::fromLatin1(reason);
        std::fprintf(stderr, "F132 native receiver: %s\n", reason);
    }

    QJsonArray actualOutputs() const
    {
        QJsonArray names;
        for (const auto &[global, output] : outputs) {
            (void)global;
            if (enteredOutputs.contains(output.handle))
                names.append(output.name.isEmpty() ? QJsonValue(QJsonValue::Null) : QJsonValue(output.name));
        }
        return names;
    }

    bool snapshot(const char *event) const
    {
        const auto names = actualOutputs();
        QJsonArray outputIds;
        int scale = 0;
        for (const auto &[global, output] : outputs) {
            (void)global;
            if (enteredOutputs.contains(output.handle)) {
                outputIds.append(id(output.handle));
                scale = output.scale;
            }
        }
        const QJsonObject state{{"e", event}, {"role", "target"}, {"pid", qint64(::getpid())},
            {"title", title}, {"appId", appId}, {"qpa", "libwayland"},
            {"visible", mapped}, {"mapped", mapped}, {"exposed", mapped}, {"fullscreen", fullscreen},
            {"requestedOutput", requestedOutput}, {"outputs", names},
            {"output", names.size() == 1 ? names.at(0) : QJsonValue(QJsonValue::Null)},
            {"outputIds", outputIds}, {"outputBinding", "wl_surface.enter/leave"},
            {"outputScale", names.size() == 1 ? scale : 0},
            {"width", width}, {"height", height}, {"center", QJsonArray{width / 2, height / 2}},
            {"surfaceId", id(surface)}, {"dataDeviceId", id(device)},
            {"enters", enters}, {"drops", drops}, {"reads", reads}, {"accepts", accepts},
            {"offered", offered}, {"willing", willing}, {"receivedMime", receivedMime},
            {"bytes64", reads ? QJsonValue(QString::fromLatin1(bytes.toBase64())) : QJsonValue(QJsonValue::Null)},
            {"length", bytes.size()}, {"eof", eof}, {"error", error},
            {"sha256", eof ? QJsonValue(QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex()))
                            : QJsonValue(QJsonValue::Null)},
            {"offerId", qint64(offerId)}, {"receiveOfferId", qint64(receiveOfferId)},
            {"sourceActions", qint64(sourceActions)}, {"negotiatedAction", qint64(negotiatedAction)},
            {"finishSent", finishSent}, {"readFd", originalReadFd}, {"receiveFd", receiveFd},
            {"pipeDevice", pipeDevice}, {"pipeInode", pipeInode},
            {"method", "wl_data_offer.receive"}, {"boundOfferVersion", 3},
            {"compositorPid", qint64(compositorPid)}};
        return f132::writeState(state);
    }

    void forget(wl_data_offer *offer)
    {
        if (!offer) return;
        if (offer == activeOffer) { activeOffer = nullptr; willing = false; }
        if (offer == receivingOffer) receivingOffer = nullptr;
        offers.remove(offer);
        wl_data_offer_destroy(offer);
    }

    void negotiate()
    {
        const auto found = offers.constFind(activeOffer);
        if (found == offers.cend()) { willing = false; return; }
        offered = QJsonArray::fromStringList(found->formats);
        sourceActions = found->sourceActions;
        negotiatedAction = found->action;
        willing = enteredHere && mapped && reads == 0 && drops == 0
            && enteredOutputs.size() == 1 && enteredOutputs.contains(assigned)
            && found->formats.contains(QStringLiteral("text/plain"))
            && (sourceActions & WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY);
        wl_data_offer_accept(activeOffer, enterSerial, willing ? "text/plain" : nullptr);
        wl_data_offer_set_actions(activeOffer,
            willing ? WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY : WL_DATA_DEVICE_MANAGER_DND_ACTION_NONE,
            willing ? WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY : WL_DATA_DEVICE_MANAGER_DND_ACTION_NONE);
    }

    void endRead(bool complete)
    {
        if (readFd >= 0) { ::close(readFd); readFd = -1; }
        willing = false;
        if (complete) {
            wl_data_offer_finish(receivingOffer);
            finishSent = true;
            ++accepts;
        }
        forget(receivingOffer);
    }

    void receive()
    {
        ++drops;
        const auto found = offers.constFind(activeOffer);
        if (drops != 1 || reads != 0 || !willing || found == offers.cend()
            || found->action != WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY) {
            fail("drop without one accepted text/plain offer and negotiated COPY");
            return;
        }
        int pipe[2];
        if (::pipe2(pipe, O_CLOEXEC) != 0) { fail("cannot create receive pipe"); return; }
        struct stat reader{}, writer{};
        if (::fstat(pipe[0], &reader) != 0 || ::fstat(pipe[1], &writer) != 0
            || !S_ISFIFO(reader.st_mode) || !S_ISFIFO(writer.st_mode)
            || reader.st_dev != writer.st_dev || reader.st_ino != writer.st_ino
            || ::fcntl(pipe[0], F_SETFL, O_NONBLOCK) != 0) {
            ::close(pipe[0]); ::close(pipe[1]);
            fail("cannot identify a single nonblocking receive stream");
            return;
        }
        readFd = originalReadFd = pipe[0];
        receiveFd = pipe[1];
        pipeDevice = qint64(reader.st_dev);
        pipeInode = qint64(reader.st_ino);
        receivingOffer = activeOffer;
        receiveOfferId = uint32_t(id(receivingOffer));
        receivedMime = QStringLiteral("text/plain");
        receiveStarted = clock.elapsed();
        ++reads;
        // This function is called only by the actual wl_data_device.drop event.
        wl_data_offer_receive(receivingOffer, "text/plain", pipe[1]);
        ::close(pipe[1]);
    }

    void drain()
    {
        while (readFd >= 0) {
            char block[8192];
            const size_t remaining = size_t(std::min<qsizetype>(sizeof block, byteLimit + 1 - bytes.size()));
            const ssize_t size = ::read(readFd, block, remaining);
            if (size == 0) {
                eof = true;
                endRead(true);
                return;
            }
            if (size < 0) {
                if (errno == EINTR) continue;
                if (errno == EAGAIN || errno == EWOULDBLOCK) return;
                fail("native receive stream read failed");
                endRead(false);
                return;
            }
            bytes.append(block, qsizetype(size));
            if (bytes.size() > byteLimit) {
                fail("native receive stream exceeds one MiB");
                endRead(false);
            }
        }
    }

    void releaseBuffer()
    {
        if (buffer) { wl_buffer_destroy(buffer); buffer = nullptr; }
        if (pixels != MAP_FAILED) { ::munmap(pixels, bufferBytes); pixels = MAP_FAILED; }
        if (backing >= 0) { ::close(backing); backing = -1; }
    }

    bool mapBuffer()
    {
        if (width <= 0 || height <= 0 || qint64(width) * height > 16 * 1024 * 1024) {
            fail("invalid native fullscreen configure dimensions");
            return false;
        }
        if (buffer && width == bufferWidth && height == bufferHeight) {
            wl_surface_commit(surface);
            return true;
        }
        // Never reuse the old shm storage while the compositor could still read it.
        releaseBuffer();
        bufferBytes = size_t(width) * size_t(height) * 4;
        backing = ::memfd_create("f132-receiver-pixels", MFD_CLOEXEC);
        if (backing < 0 || ::ftruncate(backing, off_t(bufferBytes)) != 0) {
            fail("cannot allocate anonymous receiver pixels");
            return false;
        }
        pixels = ::mmap(nullptr, bufferBytes, PROT_READ | PROT_WRITE, MAP_SHARED, backing, 0);
        if (pixels == MAP_FAILED) { fail("cannot map anonymous receiver pixels"); return false; }
        std::fill_n(static_cast<uint32_t *>(pixels), size_t(width) * size_t(height), 0xff235442u);
        auto *pool = wl_shm_create_pool(shm, backing, int(bufferBytes));
        buffer = wl_shm_pool_create_buffer(pool, 0, width, height, width * 4, WL_SHM_FORMAT_XRGB8888);
        wl_shm_pool_destroy(pool);
        xdg_surface_set_window_geometry(xdg, 0, 0, width, height);
        wl_surface_attach(surface, buffer, 0, 0);
        wl_surface_damage(surface, 0, 0, width, height);
        if (!frame) {
            frame = wl_surface_frame(surface);
            wl_callback_add_listener(frame, &painted, this);
        }
        bufferWidth = width;
        bufferHeight = height;
        wl_surface_commit(surface);
        return true;
    }

    inline static const wl_output_listener outputEvents{
        [](void *, wl_output *, int32_t, int32_t, int32_t, int32_t, int32_t, const char *, const char *, int32_t) {},
        [](void *data, wl_output *, uint32_t flags, int32_t w, int32_t h, int32_t) {
            if (flags & WL_OUTPUT_MODE_CURRENT) {
                auto &output = *static_cast<Output *>(data);
                output.modeWidth = w;
                output.modeHeight = h;
            }
        },
        [](void *, wl_output *) {},
        [](void *data, wl_output *, int32_t scale) { static_cast<Output *>(data)->scale = scale; },
        [](void *data, wl_output *, const char *name) { static_cast<Output *>(data)->name = QString::fromUtf8(name); },
        [](void *, wl_output *, const char *) {}
    };
    inline static const wl_registry_listener globals{
        [](void *data, wl_registry *registry, uint32_t name, const char *interface, uint32_t version) {
            auto &w = self(data);
            const auto bind = [&](const wl_interface &kind, uint32_t cap) {
                return wl_registry_bind(registry, name, &kind, std::min(version, cap));
            };
            if (!std::strcmp(interface, "wl_compositor")) w.compositor = static_cast<wl_compositor *>(bind(wl_compositor_interface, 4));
            else if (!std::strcmp(interface, "wl_shm")) w.shm = static_cast<wl_shm *>(bind(wl_shm_interface, 1));
            else if (!std::strcmp(interface, "wl_seat") && !w.seat) w.seat = static_cast<wl_seat *>(bind(wl_seat_interface, 1));
            else if (!std::strcmp(interface, "wl_data_device_manager") && version >= 3)
                w.manager = static_cast<wl_data_device_manager *>(bind(wl_data_device_manager_interface, 3));
            else if (!std::strcmp(interface, "xdg_wm_base")) w.shell = static_cast<xdg_wm_base *>(bind(xdg_wm_base_interface, 1));
            else if (!std::strcmp(interface, "wl_output") && version >= 4) {
                auto &output = w.outputs[name];
                output.handle = static_cast<wl_output *>(bind(wl_output_interface, 4));
                wl_output_add_listener(output.handle, &outputEvents, &output);
            }
        },
        [](void *data, wl_registry *, uint32_t name) {
            auto &w = self(data);
            const auto found = w.outputs.find(name);
            if (found == w.outputs.end()) return;
            auto *output = found->second.handle;
            w.enteredOutputs.remove(output);
            if (output == w.assigned) { w.assigned = nullptr; w.fail("assigned output was removed"); }
            wl_output_release(output);
            w.outputs.erase(found);
        }
    };
    inline static const wl_surface_listener surfaceEvents{
        [](void *data, wl_surface *, wl_output *output) { self(data).enteredOutputs.insert(output); },
        [](void *data, wl_surface *, wl_output *output) { self(data).enteredOutputs.remove(output); }
    };
    inline static const wl_data_offer_listener offerEvents{
        [](void *data, wl_data_offer *offer, const char *mime) {
            self(data).offers[offer].formats.append(QString::fromUtf8(mime));
        },
        [](void *data, wl_data_offer *offer, uint32_t actions) {
            auto &w = self(data);
            w.offers[offer].sourceActions = actions;
            if (offer == w.activeOffer && w.drops == 0) w.negotiate();
        },
        [](void *data, wl_data_offer *offer, uint32_t action) {
            auto &w = self(data);
            w.offers[offer].action = action;
            if (offer == w.activeOffer || offer == w.receivingOffer) w.negotiatedAction = action;
        }
    };
    inline static const wl_data_device_listener dragEvents{
        [](void *data, wl_data_device *, wl_data_offer *offer) {
            auto &w = self(data);
            w.offers.insert(offer, Offer{QStringList{}, 0, 0});
            wl_data_offer_add_listener(offer, &offerEvents, data);
        },
        [](void *data, wl_data_device *, uint32_t serial, wl_surface *surface, wl_fixed_t x, wl_fixed_t y, wl_data_offer *offer) {
            auto &w = self(data);
            ++w.enters;
            if (w.activeOffer && w.activeOffer != offer && w.activeOffer != w.receivingOffer) w.forget(w.activeOffer);
            w.activeOffer = offer;
            w.offerId = uint32_t(id(offer));
            w.enterSerial = serial;
            w.enteredHere = surface == w.surface && wl_fixed_to_double(x) >= 0 && wl_fixed_to_double(x) < w.width
                && wl_fixed_to_double(y) >= 0 && wl_fixed_to_double(y) < w.height;
            w.negotiate();
        },
        [](void *data, wl_data_device *) {
            auto &w = self(data);
            if (w.activeOffer != w.receivingOffer) w.forget(w.activeOffer);
            w.activeOffer = nullptr;
            w.enteredHere = w.willing = false;
        },
        [](void *, wl_data_device *, uint32_t, wl_fixed_t, wl_fixed_t) {},
        [](void *data, wl_data_device *) { self(data).receive(); },
        [](void *data, wl_data_device *, wl_data_offer *selection) { self(data).forget(selection); }
    };
    inline static const xdg_wm_base_listener ping{
        [](void *, xdg_wm_base *shell, uint32_t serial) { xdg_wm_base_pong(shell, serial); }
    };
    inline static const wl_callback_listener painted{
        [](void *data, wl_callback *callback, uint32_t) {
            auto &w = self(data);
            w.mapped = true;
            w.frame = nullptr;
            wl_callback_destroy(callback);
        }
    };
    inline static const xdg_surface_listener configure{
        [](void *data, xdg_surface *surface, uint32_t serial) {
            auto &w = self(data);
            xdg_surface_ack_configure(surface, serial);
            if (!w.mapBuffer()) w.quit = true;
        }
    };
    inline static const xdg_toplevel_listener topEvents{
        [](void *data, xdg_toplevel *, int32_t width, int32_t height, wl_array *states) {
            auto &w = self(data);
            w.fullscreen = false;
            const auto *items = static_cast<const uint32_t *>(states->data);
            for (size_t i = 0; i < states->size / sizeof(uint32_t); ++i)
                if (items[i] == XDG_TOPLEVEL_STATE_FULLSCREEN) w.fullscreen = true;
            // Zero means the client chooses this dimension, not a zero-sized buffer.
            if (width > 0) w.width = width;
            if (height > 0) w.height = height;
        },
        [](void *data, xdg_toplevel *) { self(data).quit = true; }
    };

    bool initialize(int verifiedDisplay)
    {
        display = wl_display_connect_to_fd(verifiedDisplay);
        if (!display) { fail("cannot adopt verified display"); return false; }
        registry = wl_display_get_registry(display);
        wl_registry_add_listener(registry, &globals, this);
        if (wl_display_roundtrip(display) < 0 || !compositor || !shm || !seat || !manager || !shell) {
            fail("missing compositor, shm, seat, data-device v3 or xdg-shell globals");
            return false;
        }
        xdg_wm_base_add_listener(shell, &ping, this);
        if (wl_display_roundtrip(display) < 0) { fail("cannot enumerate output names"); return false; }
        for (const auto &[name, output] : outputs) {
            (void)name;
            if (output.name != requestedOutput) continue;
            if (assigned) { fail("ambiguous receiver output name"); return false; }
            assigned = output.handle;
            if (output.modeWidth <= 0 || output.modeHeight <= 0 || output.scale <= 0) {
                fail("no current mode for the requested receiver output"); return false;
            }
            // A normal owned window leaves a neutral route onto the destination
            // output: the original drag must enter the receiver via its grid tile.
            width = std::min(320, output.modeWidth / output.scale / 2);
            height = std::min(200, output.modeHeight / output.scale / 2);
        }
        if (!assigned) { fail("requested receiver output is not advertised with wl_output v4"); return false; }
        device = wl_data_device_manager_get_data_device(manager, seat);
        wl_data_device_add_listener(device, &dragEvents, this);
        surface = wl_compositor_create_surface(compositor);
        wl_surface_add_listener(surface, &surfaceEvents, this);
        xdg = xdg_wm_base_get_xdg_surface(shell, surface);
        xdg_surface_add_listener(xdg, &configure, this);
        top = xdg_surface_get_toplevel(xdg);
        xdg_toplevel_add_listener(top, &topEvents, this);
        xdg_toplevel_set_title(top, title);
        xdg_toplevel_set_app_id(top, appId);
        wl_surface_commit(surface);
        return true;
    }

public:
    Target(const char *output, pid_t peer) : requestedOutput(QString::fromUtf8(output)), compositorPid(peer) {}
    ~Target()
    {
        if (readFd >= 0) ::close(readFd);
        for (auto it = offers.cbegin(); it != offers.cend(); ++it) wl_data_offer_destroy(it.key());
        if (frame) wl_callback_destroy(frame);
        if (top) xdg_toplevel_destroy(top);
        if (xdg) xdg_surface_destroy(xdg);
        if (surface) wl_surface_destroy(surface);
        releaseBuffer();
        if (device) wl_data_device_release(device);
        if (manager) wl_data_device_manager_destroy(manager);
        if (seat) wl_seat_destroy(seat);
        for (const auto &[name, output] : outputs) { (void)name; wl_output_release(output.handle); }
        if (shell) xdg_wm_base_destroy(shell);
        if (shm) wl_shm_destroy(shm);
        if (compositor) wl_compositor_destroy(compositor);
        if (registry) wl_registry_destroy(registry);
        if (display) { wl_display_flush(display); wl_display_disconnect(display); }
    }

    int run(int verifiedDisplay)
    {
        clock.start();
        if (!initialize(verifiedDisplay)) return snapshot("ready") ? 4 : 74;
        while (!quit) {
            while (wl_display_prepare_read(display) < 0)
                if (wl_display_dispatch_pending(display) < 0) { fail("native dispatch failed"); quit = true; break; }
            if (quit) break;
            const int sent = wl_display_flush(display);
            if (sent < 0 && errno != EAGAIN) {
                wl_display_cancel_read(display); fail("native flush failed"); break;
            }
            int timeout = ready ? -1 : int(std::max<qint64>(0, 5000 - clock.elapsed()));
            if (readFd >= 0) {
                const int remaining = int(std::max<qint64>(0, transferTimeout - (clock.elapsed() - receiveStarted)));
                timeout = timeout < 0 ? remaining : std::min(timeout, remaining);
            }
            pollfd fds[]{{wl_display_get_fd(display), short(POLLIN | (sent < 0 ? POLLOUT : 0)), 0},
                {STDIN_FILENO, POLLIN, 0}, {readFd, POLLIN, 0}};
            const int count = ::poll(fds, 3, timeout);
            if (count < 0 || !(fds[0].revents & POLLIN)) wl_display_cancel_read(display);
            else if (wl_display_read_events(display) < 0) { fail("native event read failed"); break; }
            if (count < 0 && errno == EINTR) continue;
            if (count < 0 || (fds[0].revents & (POLLERR | POLLHUP | POLLNVAL))
                || wl_display_dispatch_pending(display) < 0) { fail("native display disconnected"); break; }
            if (!ready && ((mapped && !fullscreen && enteredOutputs.size() == 1 && enteredOutputs.contains(assigned))
                           || clock.elapsed() >= 5000 || quit)) {
                ready = true;
                if (!mapped || fullscreen || enteredOutputs.size() != 1 || !enteredOutputs.contains(assigned))
                    fail("receiver did not map normally on exactly its requested output");
                if (!snapshot("ready")) return 74;
                if (!error.isNull()) return 4;
            }
            if (readFd >= 0 && fds[2].fd == readFd && (fds[2].revents & (POLLIN | POLLHUP))) drain();
            if (readFd >= 0 && fds[2].fd == readFd && (fds[2].revents & (POLLERR | POLLNVAL))) {
                fail("native receive stream poll failed"); endRead(false);
            }
            if (readFd >= 0 && clock.elapsed() - receiveStarted >= transferTimeout) {
                fail("native receive stream did not reach EOF within two seconds"); endRead(false);
            }
            if (fds[1].revents & (POLLIN | POLLHUP)) {
                char command = 0;
                const ssize_t size = f132::command(command);
                if (size == 0 || (size == 1 && command == 'q')) {
                    if (size && !snapshot("quitting")) return 74;
                    quit = true;
                } else if (size == 1 && command == 's') {
                    if (!snapshot("state")) return 74;
                } else if (size == 1 && command == 't') {
                    // A receiving client can legitimately have no drag events at all.
                    // Fence its actual display queue without selecting or reading any data.
                    if (wl_display_roundtrip(display) < 0) { fail("native receiver sync failed"); return 4; }
                    if (!snapshot("synced")) return 74;
                } else if (!(size == 1 && (command == '\n' || command == '\r'))
                           && !(size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))) {
                    fail("invalid receiver stdin command"); return 64;
                }
            }
        }
        if (!ready && !snapshot("ready")) return 74;
        return error.isNull() ? 0 : 4;
    }
};
} // namespace

int main(int argc, char **argv)
{
    if (argc != 2 || std::strcmp(argv[1], "WL-2") != 0 || std::getenv("F132_TEXT")) return 64;
    const int display = f132::connectDisplay("/probe/target", argv[0]);
    if (display < 0) return 64;
    const pid_t peer = f132::verifyPeer(display, "/run/f132/wayland-0", "/gx/usr/bin/gxde-wlcom");
    ::setenv("WAYLAND_DEBUG", "1", 1);
    Target target(argv[1], peer);
    return target.run(display);
}
