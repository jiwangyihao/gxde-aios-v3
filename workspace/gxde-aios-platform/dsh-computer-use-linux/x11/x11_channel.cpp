#include "native_channel.h"

#include <QGuiApplication>
#include <QHash>
#include <QRegion>
#include <QScopeGuard>
#include <QSocketNotifier>
#include <QSet>
#include <QUuid>
#include <QWindow>

#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <sys/ipc.h>
#include <sys/shm.h>
#include <sys/types.h>
#include <unistd.h>
#include <xcb/xcb.h>
#include <xcb/randr.h>
#include <xcb/res.h>
#include <xcb/shape.h>
#include <xcb/shm.h>
#include <xcb/xtest.h>
#include <xkbcommon/xkbcommon-x11.h>
#include <xkbcommon/xkbcommon-keysyms.h>
#include <unicode/ucnv.h>
#include <unicode/ucnv_err.h>

namespace gxde::platform::detail {
namespace {
constexpr size_t maxImageBytes = 128 * 1024 * 1024;
constexpr int maxTreeChildren = 16384;
constexpr int maxTreeDepth = 64;

Status denied(const char *message) { return {Code::Denied, QString::fromLatin1(message)}; }
Status failed(const char *message) { return {Code::Failed, QString::fromLatin1(message)}; }
Status unsupported(const char *message) { return {Code::Unsupported, QString::fromLatin1(message)}; }

QByteArray normalizeCompoundText(const char *bytes, int length)
{
    // X Consortium Compound Text 1.1: G0 invokes GL and G1 invokes GR,
    // independently. ICU supports GR designations but not their GL equivalents.
    const QByteArray latin1("\x1b-A", 3);
    QByteArray left = latin1, right = latin1, emitted = latin1, normalized;
    bool leftNeedsHighBit = false;
    normalized.reserve(length);
    const qsizetype limit = qsizetype(length) * 8;
    for (int offset = 0; offset < length;) {
        const auto byte = static_cast<unsigned char>(bytes[offset]);
        if (byte == 0x1b) {
            int end = offset + 1;
            while (end < length && static_cast<unsigned char>(bytes[end]) >= 0x20
                   && static_cast<unsigned char>(bytes[end]) <= 0x2f)
                ++end;
            if (end >= length || static_cast<unsigned char>(bytes[end]) < 0x40
                || static_cast<unsigned char>(bytes[end]) > 0x7e)
                return {};
            QByteArray designation(bytes + offset, end - offset + 1);
            if (designation == QByteArray("\x1b(B", 3)) {
                left = latin1;
                leftNeedsHighBit = false;
            } else if (designation.size() >= 3 && designation[1] == '(') {
                designation[1] = ')';
                left = designation;
                leftNeedsHighBit = true;
            } else if (designation.size() >= 4 && designation[1] == '$' && designation[2] == '(') {
                designation[2] = ')';
                left = designation;
                leftNeedsHighBit = true;
            } else if ((designation.size() >= 3 && (designation[1] == ')' || designation[1] == '-'))
                       || (designation.size() >= 4 && designation[1] == '$' && designation[2] == ')')) {
                right = designation;
            } else {
                return {}; // Unsupported metadata is absent, never a fabricated title.
            }
            offset = end + 1;
            continue;
        }
        const bool spacing = byte == 0x20 || byte == 0x09 || byte == 0x0a;
        if ((!spacing && byte < 0x20) || byte == 0x7f || (byte >= 0x80 && byte < 0xa0))
            return {};
        const auto &designation = spacing ? latin1 : byte < 0x80 ? left : right;
        if (normalized.size() + designation.size() + 1 > limit)
            return {};
        if (designation != emitted) {
            normalized.append(designation);
            emitted = designation;
        }
        normalized.append(char(!spacing && byte < 0x80 && leftNeedsHighBit ? byte | 0x80 : byte));
        ++offset;
    }
    return normalized;
}

template<class T> using Reply = std::unique_ptr<T, decltype(&std::free)>;
template<class T> Reply<T> owned(T *value) { return {value, &std::free}; }

// XCB reports both protocol errors and terminal transport errors to the caller.
// No process-global Xlib error/IO handler, exception escape, or longjmp is used.
template<class Cookie, class Reader>
auto reply(xcb_connection_t *connection, Cookie cookie, Reader reader)
{
    xcb_generic_error_t *error = nullptr;
    auto result = owned(reader(connection, cookie, &error));
    if (error) {
        std::free(error);
        result.reset();
    }
    return result;
}
bool checked(xcb_connection_t *connection, xcb_void_cookie_t cookie)
{
    const auto error = owned(xcb_request_check(connection, cookie));
    return !error && !xcb_connection_has_error(connection);
}

class ServerLock {
public:
    ServerLock(xcb_connection_t *connection, const Permit &allow) : connection(connection)
    {
        locked = allow() && checked(connection, xcb_grab_server_checked(connection));
    }
    ~ServerLock()
    {
        if (locked && !xcb_connection_has_error(connection))
            checked(connection, xcb_ungrab_server_checked(connection));
    }
    explicit operator bool() const { return locked; }
private:
    xcb_connection_t *connection;
    bool locked = false;
};

class InputRelease {
public:
    InputRelease(xcb_connection_t *connection, uint8_t detail, bool key)
        : connection(connection), detail(detail), type(key ? XCB_KEY_RELEASE : XCB_BUTTON_RELEASE) {}
    ~InputRelease() { if (held) release(); }
    bool release()
    {
        held = false;
        return checked(connection, xcb_test_fake_input_checked(connection, type, detail, XCB_CURRENT_TIME,
                                                               XCB_NONE, 0, 0, 0));
    }
private:
    xcb_connection_t *connection;
    uint8_t detail, type;
    bool held = true;
};

struct WindowInfo {
    xcb_window_t root = XCB_NONE;
    xcb_visualid_t visual = XCB_NONE;
    uint32_t eventMask = 0;
    uint16_t width = 0, height = 0, border = 0;
    uint16_t windowClass = 0;
    uint8_t depth = 0, mapState = 0;
    bool overrideRedirect = false;
};

class SharedImage {
public:
    explicit SharedImage(xcb_connection_t *connection) : connection(connection) {}
    ~SharedImage() { clear(); }
    void clear()
    {
        if (attached && !xcb_connection_has_error(connection))
            checked(connection, xcb_shm_detach_checked(connection, segment));
        attached = false;
        if (data)
            shmdt(data);
        if (shmid >= 0)
            shmctl(shmid, IPC_RMID, nullptr);
        shmid = -1;
        data = nullptr;
        segment = XCB_NONE;
    }
    Status prepare(const WindowInfo &attributes, const Permit &allow)
    {
        if (data && width == attributes.width && height == attributes.height
            && depth == attributes.depth && visual == attributes.visual)
            return {};
        clear();
        const auto *setup = xcb_get_setup(connection);
        if (!setup || xcb_connection_has_error(connection))
            return failed("The X11 capture connection was lost");
        int padding = 0;
        for (auto formats = xcb_setup_pixmap_formats_iterator(setup); formats.rem; xcb_format_next(&formats)) {
            if (formats.data->depth == attributes.depth) {
                bitsPerPixel = formats.data->bits_per_pixel;
                padding = formats.data->scanline_pad;
                break;
            }
        }
        if ((bitsPerPixel != 16 && bitsPerPixel != 24 && bitsPerPixel != 32)
            || (padding != 8 && padding != 16 && padding != 32))
            return unsupported("Unsupported X11 pixel representation");
        width = attributes.width;
        height = attributes.height;
        depth = attributes.depth;
        visual = attributes.visual;
        byteOrder = setup->image_byte_order;
        stride = ((size_t(width) * bitsPerPixel + padding - 1) / padding) * (padding / 8);
        const size_t bytes = stride * height;
        if (!bytes || bytes > maxImageBytes || size_t(width) * height > maxImageBytes / sizeof(QRgb))
            return unsupported("Selected X11 window exceeds the capture size limit");
        shmid = shmget(IPC_PRIVATE, bytes, IPC_CREAT | 0600);
        if (shmid < 0)
            return failed("Cannot allocate private X11 shared memory");
        void *mapping = shmat(shmid, nullptr, 0);
        if (mapping == reinterpret_cast<void *>(-1)) {
            clear();
            return failed("Cannot map private X11 shared memory");
        }
        data = static_cast<unsigned char *>(mapping);
        if (!allow()) {
            clear();
            return denied("X11 observation was revoked before shared-memory attachment");
        }
        segment = xcb_generate_id(connection);
        attached = checked(connection, xcb_shm_attach_checked(connection, segment, uint32_t(shmid), false));
        if (!attached) {
            clear();
            return unsupported("The X11 server did not permit MIT-SHM attachment");
        }
        // Mark only after the server attaches; local cleanup also works after transport loss.
        if (shmctl(shmid, IPC_RMID, nullptr) != 0) {
            clear();
            return failed("Cannot mark X11 shared memory for deletion");
        }
        shmid = -1;
        return {};
    }
    bool capture(xcb_window_t window)
    {
        if (!attached || !data || xcb_connection_has_error(connection))
            return false;
        const auto image = reply(connection, xcb_shm_get_image(connection, window, 0, 0, width, height,
                                 ~uint32_t(0), XCB_IMAGE_FORMAT_Z_PIXMAP, segment, 0), xcb_shm_get_image_reply);
        return image && image->depth == depth && image->visual == visual && image->size == stride * height;
    }
    bool convert(const xcb_visualtype_t &colors, QImage *destination, const QImage *expected) const
    {
        if (!data)
            return false;
        struct Component {
            uint32_t mask;
            unsigned int shift = 0;
            uint32_t maximum = 0;
            explicit Component(uint32_t value) : mask(value)
            {
                if (!value) return;
                while (!(value & 1U)) { ++shift; value >>= 1; }
                maximum = value;
            }
            bool valid() const { return maximum && (maximum & (maximum + 1)) == 0; }
            int get(uint32_t pixel) const { return int((uint64_t((pixel & mask) >> shift) * 255 + maximum / 2) / maximum); }
        };
        const Component red(colors.red_mask), green(colors.green_mask), blue(colors.blue_mask);
        if (!red.valid() || !green.valid() || !blue.valid())
            return false;
        const int bytes = bitsPerPixel / 8;
        for (int y = 0; y < height; ++y) {
            const auto *source = data + size_t(y) * stride;
            auto *output = destination ? reinterpret_cast<QRgb *>(destination->scanLine(y)) : nullptr;
            const auto *prior = expected ? reinterpret_cast<const QRgb *>(expected->constScanLine(y)) : nullptr;
            for (int x = 0; x < width; ++x, source += bytes) {
                uint32_t pixel = 0;
                for (int b = 0; b < bytes; ++b)
                    pixel |= uint32_t(source[b]) << (8 * (byteOrder == XCB_IMAGE_ORDER_LSB_FIRST ? b : bytes - 1 - b));
                const auto rgb = qRgb(red.get(pixel), green.get(pixel), blue.get(pixel));
                if (prior && prior[x] != rgb)
                    return false;
                if (output)
                    output[x] = rgb;
            }
        }
        return true;
    }
private:
    xcb_connection_t *connection;
    xcb_shm_seg_t segment = XCB_NONE;
    int shmid = -1;
    unsigned char *data = nullptr;
    size_t stride = 0;
    uint16_t width = 0, height = 0;
    xcb_visualid_t visual = XCB_NONE;
    uint8_t depth = 0, byteOrder = 0, bitsPerPixel = 0;
    bool attached = false;
};

struct Target {
    xcb_window_t window = XCB_NONE;
    xcb_window_t root = XCB_NONE;
    int screen = 0;
    pid_t pid = -1;
    QString id;
};
struct Geometry {
    QRect rectangle;
    xcb_window_t root = XCB_NONE;
    int screen = 0;
    int depth = 0;
    xcb_visualid_t visual = XCB_NONE;
    bool operator==(const Geometry &other) const
    {
        return rectangle == other.rectangle && root == other.root && screen == other.screen
            && depth == other.depth && visual == other.visual;
    }
};
using Keymap = std::unique_ptr<xkb_keymap, decltype(&xkb_keymap_unref)>;
using KeyboardState = std::unique_ptr<xkb_state, decltype(&xkb_state_unref)>;

class X11Channel final : public NativeChannel {
public:
    ~X11Channel() override
    {
        events.reset();
        close();
        pixels.reset();
        if (keyboardContext)
            xkb_context_unref(keyboardContext);
        if (connection)
            xcb_disconnect(connection);
    }

    Status list(QList<ComputerWindow> &out) override
    {
        const auto pump = qScopeGuard([this] { queueEvents(); });
        if (auto status = connect(); !status)
            return status;
        drain();
        if (transportLost)
            return connectionStatus;
        QList<ComputerWindow> result;
        QSet<xcb_window_t> seen;
        for (qsizetype screen = 0; screen < roots.size(); ++screen) {
            const auto root = roots[screen];
            QList<xcb_window_t> candidates;
            if (auto status = clients(root, candidates); !status)
                return status;
            for (const auto window : candidates) {
                if (seen.contains(window))
                    continue;
                seen.insert(window);
                WindowInfo attributes;
                if (!windowInfo(window, attributes) || !selectable(window, attributes))
                    continue;
                const auto pid = owner(window);
                if (pid <= 0 || pid == getpid() || qtOwned(window))
                    continue;
                if (!selectEvents(window, attributes.eventMask | XCB_EVENT_MASK_STRUCTURE_NOTIFY | XCB_EVENT_MASK_PROPERTY_CHANGE))
                    continue;
                const auto title = name(window);
                const auto application = appName(window);
                auto it = targets.find(window);
                if (it == targets.end() || it->pid != pid) {
                    Target target{window, root, int(screen), pid,
                                  QStringLiteral("x11:%1:%2:%3").arg(instance).arg(qulonglong(window), 0, 16).arg(++generation)};
                    it = targets.insert(window, target);
                }
                result.append({it->id, title, application, Channel::X11});
            }
        }
        if (xcb_connection_has_error(connection))
            return failed("The X11 connection was lost while enumerating windows");
        out.append(result);
        return {};
    }

    Status bind(const ComputerWindow &target, LeaseLevel level, const Permit &allow) override
    {
        const auto pump = qScopeGuard([this] { queueEvents(); });
        close();
        if (!allow || !allow())
            return denied("X11 lease is not permitted");
        if (auto status = connect(); !status)
            return status;
        drain();
        if (transportLost)
            return connectionStatus;
        if (target.channel != Channel::X11)
            return {Code::Invalid, QStringLiteral("Not an X11 target")};
        const auto it = std::find_if(targets.cbegin(), targets.cend(), [&](const Target &entry) { return entry.id == target.id; });
        if (it == targets.cend())
            return {Code::NotFound, QStringLiteral("X11 target is no longer in this channel's inventory")};
        if (!shmAvailable || !randrAvailable)
            return unsupported("X11 capture requires MIT-SHM and XRandR 1.3 or newer");
        if (level == LeaseLevel::Control && (!testAvailable || !xkbAvailable))
            return unsupported("X11 control requires XTEST and XKB");
        ServerLock server(connection, allow);
        if (!server)
            return denied("Cannot lock the permitted X11 target for binding");
        WindowInfo attributes;
        if (!windowInfo(it->window, attributes) || !selectable(it->window, attributes)
            || owner(it->window) != it->pid || it->pid == getpid() || qtOwned(it->window))
            return denied("X11 target identity or ownership changed");
        Geometry geometry;
        if (auto status = describe(*it, attributes, geometry); !status)
            return status;
        if (!allow())
            return denied("X11 lease was revoked while binding");
        selected = *it;
        permission = level;
        return {};
    }

    void close() override
    {
        selected = {};
        observation = {};
        observed = false;
        if (pixels)
            pixels->clear();
    }

    Status inspect(QList<AccessibleNode> &, const Permit &) override
    {
        return unsupported("X11 pixels do not provide accessibility nodes");
    }

    Status capture(QImage &frame, const Permit &allow) override
    {
        const auto pump = qScopeGuard([this] { queueEvents(); });
        frame = {};
        observed = false;
        observation = {};
        if (auto status = ready(allow, false); !status)
            return status;
        ServerLock server(connection, allow);
        if (!server)
            return denied("Cannot lock the permitted X11 target for capture");
        WindowInfo attributes;
        Geometry geometry;
        if (auto status = validate(attributes, geometry); !status)
            return status;
        if (auto status = visible(geometry); !status)
            return status;
        if (auto status = pixels->prepare(attributes, allow); !status)
            return status;
        if (!allow())
            return denied("X11 observation was revoked");
        if (!pixels->capture(selected.window))
            return failed("The selected X11 window could not be captured");
        QImage image(attributes.width, attributes.height, QImage::Format_RGB32);
        if (image.isNull())
            return failed("Cannot allocate the selected-window frame");
        if (!pixels->convert(*visuals.value(attributes.visual), &image, nullptr))
            return unsupported("Unsupported X11 pixel representation");
        if (!allow())
            return denied("X11 observation was revoked during capture");
        observation = image;
        observedGeometry = geometry;
        observed = true;
        frame = std::move(image);
        return {};
    }

    Status act(const Input &input, const Permit &allow) override
    {
        const auto pump = qScopeGuard([this] { queueEvents(); });
        if (auto status = ready(allow, true); !status)
            return status;
        if (input.kind != InputKind::ClickPoint && input.kind != InputKind::Key)
            return unsupported("X11 only supports bounded point clicks and restricted named keys");
        const auto key = input.kind == InputKind::Key ? namedKey(input.text) : XKB_KEY_NoSymbol;
        if (input.kind == InputKind::Key && key == XKB_KEY_NoSymbol)
            return unsupported("The requested X11 key is not in the restricted named-key set");
        if (!observed)
            return denied("An unused selected-window frame is required before X11 input");
        observed = false;
        if (input.kind == InputKind::ClickPoint && !observation.rect().contains(input.point))
            return {Code::Invalid, QStringLiteral("Click point is outside the selected-window frame")};
        ServerLock server(connection, allow);
        if (!server)
            return denied("Cannot lock the permitted X11 target for input");
        WindowInfo attributes;
        Geometry geometry;
        if (auto status = validate(attributes, geometry); !status)
            return status;
        if (!(geometry == observedGeometry))
            return denied("X11 window geometry no longer matches the frame");
        if (auto status = visible(geometry); !status)
            return status;
        if (!focused())
            return denied("The selected X11 window does not own keyboard focus");
        const int device = xkb_x11_get_core_keyboard_device_id(connection);
        Keymap keymap(device >= 0 ? xkb_x11_keymap_new_from_device(keyboardContext, connection, device, XKB_KEYMAP_COMPILE_NO_FLAGS)
                                  : nullptr, &xkb_keymap_unref);
        if (!keymap)
            return unsupported("Cannot inspect the current X11 keyboard layout");
        if (!idleInput(keymap.get(), device))
            return denied("Existing X11 modifiers, keys or buttons make input unsafe");
        if (!allow())
            return denied("X11 input permission expired");
        if (!pixels->capture(selected.window))
            return failed("Cannot revalidate the selected X11 frame");
        if (!pixels->convert(*visuals.value(attributes.visual), nullptr, &observation))
            return denied("X11 window pixels no longer match the observed frame");
        if (!allow())
            return denied("X11 input permission expired");
        if (auto status = ungrabbed(input.kind == InputKind::ClickPoint, allow); !status)
            return status;
        if (input.kind == InputKind::Key)
            return keyInput(key, keymap.get(), device, allow);
        return click(input.point + geometry.rectangle.topLeft(), keymap.get(), device, allow);
    }

private:
    bool extension(xcb_extension_t *id, uint8_t *event = nullptr)
    {
        const auto *info = xcb_get_extension_data(connection, id);
        if (!info || !info->present)
            return false;
        if (event) *event = info->first_event;
        return true;
    }
    xcb_atom_t atom(const char *name)
    {
        const auto value = reply(connection, xcb_intern_atom(connection, false, uint16_t(std::strlen(name)), name), xcb_intern_atom_reply);
        return value ? value->atom : xcb_atom_t(XCB_NONE);
    }
    Status connect()
    {
        if (connection)
            return connectionStatus;
        if (qEnvironmentVariableIsEmpty("DISPLAY"))
            return unsupported("No X11 display is available");
        connection = xcb_connect(nullptr, nullptr);
        if (xcb_connection_has_error(connection))
            return connectionStatus = unsupported("The X11 display could not be opened");
        pixels = std::make_unique<SharedImage>(connection);
        const auto *setup = xcb_get_setup(connection);
        for (auto screen = xcb_setup_roots_iterator(setup); screen.rem; xcb_screen_next(&screen)) {
            roots.append(screen.data->root);
            for (auto depth = xcb_screen_allowed_depths_iterator(screen.data); depth.rem; xcb_depth_next(&depth))
                for (auto visual = xcb_depth_visuals_iterator(depth.data); visual.rem; xcb_visualtype_next(&visual))
                    visuals.insert(visual.data->visual_id, visual.data);
        }
        if (!extension(&xcb_res_id))
            return connectionStatus = unsupported("XRes 1.2 is required to establish local X11 target ownership");
        const auto res = reply(connection, xcb_res_query_version(connection, 1, 2), xcb_res_query_version_reply);
        if (!res || res->server_major < 1 || (res->server_major == 1 && res->server_minor < 2))
            return connectionStatus = unsupported("XRes 1.2 is required to establish local X11 target ownership");
        shmAvailable = extension(&xcb_shm_id);
        randrAvailable = extension(&xcb_randr_id, &randrEvent);
        if (randrAvailable) {
            const auto version = reply(connection, xcb_randr_query_version(connection, 1, 3), xcb_randr_query_version_reply);
            randrAvailable = version && (version->major_version > 1 || (version->major_version == 1 && version->minor_version >= 3));
        }
        testAvailable = extension(&xcb_test_id);
        xkbAvailable = xkb_x11_setup_xkb_extension(connection, XKB_X11_MIN_MAJOR_XKB_VERSION, XKB_X11_MIN_MINOR_XKB_VERSION,
                                                  XKB_X11_SETUP_XKB_EXTENSION_NO_FLAGS, nullptr, nullptr, nullptr, nullptr);
        keyboardContext = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
        xkbAvailable = xkbAvailable && keyboardContext;
        shapeAvailable = extension(&xcb_shape_id);
        atomClients = atom("_NET_CLIENT_LIST");
        atomName = atom("_NET_WM_NAME");
        atomUtf8 = atom("UTF8_STRING");
        atomCompoundText = atom("COMPOUND_TEXT");
        atomState = atom("WM_STATE");
        atomWindowType = atom("_NET_WM_WINDOW_TYPE");
        atomNormal = atom("_NET_WM_WINDOW_TYPE_NORMAL");
        atomDialog = atom("_NET_WM_WINDOW_TYPE_DIALOG");
        atomUtility = atom("_NET_WM_WINDOW_TYPE_UTILITY");
        for (const auto root : roots) {
            if (!selectEvents(root, XCB_EVENT_MASK_STRUCTURE_NOTIFY | XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY))
                return connectionStatus = failed("Cannot subscribe to native X11 geometry events");
            if (randrAvailable && !checked(connection, xcb_randr_select_input_checked(connection, root,
                    XCB_RANDR_NOTIFY_MASK_SCREEN_CHANGE | XCB_RANDR_NOTIFY_MASK_CRTC_CHANGE | XCB_RANDR_NOTIFY_MASK_OUTPUT_CHANGE)))
                return connectionStatus = failed("Cannot subscribe to native XRandR geometry events");
        }
        if (xcb_connection_has_error(connection))
            return connectionStatus = failed("The X11 connection was lost during setup");
        events = std::make_unique<QSocketNotifier>(xcb_get_file_descriptor(connection), QSocketNotifier::Read);
        QObject::connect(events.get(), &QSocketNotifier::activated, events.get(), [this] { drain(); });
        return {};
    }

    void queueEvents()
    {
        if (!events || eventsQueued || transportLost)
            return;
        eventsQueued = true;
        QMetaObject::invokeMethod(events.get(), [this] {
            eventsQueued = false;
            drain();
        }, Qt::QueuedConnection);
    }
    void drain()
    {
        if (!connection || transportLost)
            return;
        bool lost = false;
        while (auto event = owned(xcb_poll_for_event(connection))) {
            const uint8_t type = event->response_type & ~0x80;
            if (randrAvailable && (type == randrEvent + XCB_RANDR_SCREEN_CHANGE_NOTIFY || type == randrEvent + XCB_RANDR_NOTIFY))
                observed = false;
            if (type == XCB_DESTROY_NOTIFY) {
                const auto *destroy = reinterpret_cast<const xcb_destroy_notify_event_t *>(event.get());
                targets.remove(destroy->window);
                if (destroy->window == selected.window) {
                    selected = {};
                    lost = true;
                }
            }
            if (type == XCB_CONFIGURE_NOTIFY || type == XCB_REPARENT_NOTIFY || type == XCB_UNMAP_NOTIFY
                || type == XCB_MAP_NOTIFY || type == XCB_DESTROY_NOTIFY || type == XCB_CIRCULATE_NOTIFY)
                observed = false;
        }
        if (xcb_connection_has_error(connection)) {
            transportLost = true; // Terminal: never reconnect or replay onto a replacement X server.
            lost = lost || selected.window != XCB_NONE;
            selected = {};
            targets.clear();
            observation = {};
            observed = false;
            connectionStatus = failed("The X11 server connection was lost");
            if (events)
                events->setEnabled(false);
            if (pixels)
                pixels->clear(); // Local shmdt remains safe; no request is made on the dead connection.
        }
        if (lost && onTargetLost) {
            const auto notify = onTargetLost;
            notify();
        }
    }
    Status ready(const Permit &allow, bool control)
    {
        if (!allow || !allow())
            return denied("X11 lease is not permitted");
        drain();
        if (transportLost)
            return denied("The X11 connection was lost; the lease cannot be used again");
        if (!connection || selected.window == XCB_NONE)
            return {Code::NotFound, QStringLiteral("No selected X11 window")};
        if (control && permission != LeaseLevel::Control)
            return denied("An observation lease does not permit X11 input");
        return {};
    }

    bool windowInfo(xcb_window_t window, WindowInfo &out)
    {
        const auto attributesCookie = xcb_get_window_attributes(connection, window);
        const auto geometryCookie = xcb_get_geometry(connection, window);
        const auto attributes = reply(connection, attributesCookie, xcb_get_window_attributes_reply);
        const auto geometry = reply(connection, geometryCookie, xcb_get_geometry_reply);
        if (!attributes || !geometry)
            return false;
        out = {geometry->root, attributes->visual, attributes->your_event_mask, geometry->width, geometry->height,
               geometry->border_width, attributes->_class, geometry->depth, attributes->map_state, bool(attributes->override_redirect)};
        return true;
    }
    bool selectEvents(xcb_window_t window, uint32_t mask)
    {
        return checked(connection, xcb_change_window_attributes_checked(connection, window, XCB_CW_EVENT_MASK, &mask));
    }
    QList<uint32_t> property(xcb_window_t window, xcb_atom_t atom, xcb_atom_t type, uint32_t limit = 16384)
    {
        const auto value = reply(connection, xcb_get_property(connection, false, window, atom, type, 0, limit), xcb_get_property_reply);
        QList<uint32_t> result;
        if (value && value->type == type && value->format == 32 && value->bytes_after == 0) {
            const auto *items = static_cast<const uint32_t *>(xcb_get_property_value(value.get()));
            result.reserve(value->value_len);
            for (uint32_t i = 0; i < value->value_len; ++i)
                result.append(items[i]);
        }
        return result;
    }
    QByteArray textProperty(xcb_window_t window, xcb_atom_t atom, xcb_atom_t type)
    {
        const auto value = reply(connection, xcb_get_property(connection, false, window, atom, type, 0, 4096), xcb_get_property_reply);
        if (!value || value->type != type || value->format != 8)
            return {};
        return QByteArray(static_cast<const char *>(xcb_get_property_value(value.get())), xcb_get_property_value_length(value.get()));
    }
    Status children(xcb_window_t window, QList<xcb_window_t> &out)
    {
        const auto tree = reply(connection, xcb_query_tree(connection, window), xcb_query_tree_reply);
        if (!tree)
            return {Code::NotFound, QStringLiteral("X11 window tree changed")};
        const int count = xcb_query_tree_children_length(tree.get());
        if (count > maxTreeChildren)
            return unsupported("X11 window tree exceeds the inspection bound");
        const auto *items = xcb_query_tree_children(tree.get());
        out.reserve(count);
        for (int i = 0; i < count; ++i)
            out.append(items[i]);
        return {};
    }
    Status clients(xcb_window_t root, QList<xcb_window_t> &out)
    {
        const auto advertised = property(root, atomClients, XCB_ATOM_WINDOW);
        if (!advertised.isEmpty()) {
            out.append(advertised);
            return {};
        }
        QList<xcb_window_t> pending;
        if (auto status = children(root, pending); !status)
            return status;
        for (qsizetype index = 0; index < pending.size(); ++index) {
            if (pending.size() > maxTreeChildren)
                return unsupported("X11 client discovery exceeds the inspection bound");
            const auto window = pending[index];
            WindowInfo attributes;
            if (!windowInfo(window, attributes) || attributes.overrideRedirect)
                continue;
            const bool icccm = !property(window, atomState, atomState, 2).isEmpty();
            if (icccm || !textProperty(window, XCB_ATOM_WM_CLASS, XCB_ATOM_STRING).isEmpty()) {
                out.append(window);
                continue;
            }
            QList<xcb_window_t> nested;
            if (auto status = children(window, nested); !status)
                continue;
            pending.append(nested);
        }
        return {};
    }
    bool selectable(xcb_window_t window, const WindowInfo &attributes)
    {
        if (window == attributes.root || attributes.windowClass != XCB_WINDOW_CLASS_INPUT_OUTPUT
            || attributes.mapState != XCB_MAP_STATE_VIEWABLE || attributes.overrideRedirect || !attributes.width || !attributes.height)
            return false;
        const auto types = property(window, atomWindowType, XCB_ATOM_ATOM, 32);
        return types.isEmpty() || types.first() == atomNormal || types.first() == atomDialog || types.first() == atomUtility;
    }
    pid_t owner(xcb_window_t window)
    {
        const xcb_res_client_id_spec_t spec{window, XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID};
        const auto ids = reply(connection, xcb_res_query_client_ids(connection, 1, &spec), xcb_res_query_client_ids_reply);
        if (!ids)
            return -1;
        for (auto id = xcb_res_query_client_ids_ids_iterator(ids.get()); id.rem; xcb_res_client_id_value_next(&id))
            if ((id.data->spec.mask & XCB_RES_CLIENT_ID_MASK_LOCAL_CLIENT_PID)
                && xcb_res_client_id_value_value_length(id.data) == 1)
                return pid_t(*xcb_res_client_id_value_value(id.data));
        return -1;
    }
    bool qtOwned(xcb_window_t window) const
    {
        if (!qobject_cast<QGuiApplication *>(QCoreApplication::instance()))
            return false;
        for (auto *local : QGuiApplication::allWindows())
            if (local->handle() && local->winId() == window)
                return true;
        return false;
    }
    QString name(xcb_window_t window)
    {
        const auto utf8 = textProperty(window, atomName, atomUtf8);
        if (!utf8.isEmpty())
            return QString::fromUtf8(utf8);
        const auto value = reply(connection, xcb_get_property(connection, false, window, XCB_ATOM_WM_NAME,
                                 XCB_GET_PROPERTY_TYPE_ANY, 0, 4096), xcb_get_property_reply);
        if (!value || value->format != 8)
            return {};
        const auto *bytes = static_cast<const char *>(xcb_get_property_value(value.get()));
        const int length = xcb_get_property_value_length(value.get());
        if (value->type == atomUtf8)
            return QString::fromUtf8(bytes, length);
        if (value->type == XCB_ATOM_STRING)
            return QString::fromLatin1(bytes, length);
        if (value->type != atomCompoundText || !length)
            return {};
        const auto canonical = normalizeCompoundText(bytes, length);
        if (canonical.isEmpty())
            return {};
        // ICU's Compound Text reset hook does not reset its designation state.
        // Independent documents (and the sizing pass) therefore need fresh converters.
        UErrorCode error = U_ZERO_ERROR;
        std::unique_ptr<UConverter, decltype(&ucnv_close)> converter(ucnv_open("x11-compound-text", &error), &ucnv_close);
        if (U_FAILURE(error))
            return {};
        ucnv_setToUCallBack(converter.get(), UCNV_TO_U_CALLBACK_STOP, nullptr, nullptr, nullptr, &error);
        const int required = ucnv_toUChars(converter.get(), nullptr, 0, canonical.constData(), int(canonical.size()), &error);
        if (U_FAILURE(error) && error != U_BUFFER_OVERFLOW_ERROR)
            return {};
        QString decoded;
        decoded.resizeForOverwrite(required);
        error = U_ZERO_ERROR;
        converter.reset(ucnv_open("x11-compound-text", &error));
        if (U_FAILURE(error))
            return {};
        ucnv_setToUCallBack(converter.get(), UCNV_TO_U_CALLBACK_STOP, nullptr, nullptr, nullptr, &error);
        const int written = ucnv_toUChars(converter.get(), reinterpret_cast<UChar *>(decoded.data()),
                                         required, canonical.constData(), int(canonical.size()), &error);
        if (U_FAILURE(error))
            return {};
        decoded.resize(written);
        return decoded;
    }
    QString appName(xcb_window_t window)
    {
        const auto value = textProperty(window, XCB_ATOM_WM_CLASS, XCB_ATOM_STRING);
        const auto firstEnd = value.indexOf('\0');
        if (firstEnd >= 0 && firstEnd + 1 < value.size()) {
            const auto secondEnd = value.indexOf('\0', firstEnd + 1);
            return QString::fromLocal8Bit(value.constData() + firstEnd + 1,
                                          (secondEnd >= 0 ? secondEnd : value.size()) - firstEnd - 1);
        }
        return QString::fromLocal8Bit(value.constData(), firstEnd >= 0 ? firstEnd : value.size());
    }
    bool position(xcb_window_t window, xcb_window_t root, int16_t x, int16_t y, QPoint &out)
    {
        const auto translated = reply(connection, xcb_translate_coordinates(connection, window, root, x, y), xcb_translate_coordinates_reply);
        if (!translated || !translated->same_screen)
            return false;
        out = {translated->dst_x, translated->dst_y};
        return true;
    }
    Status describe(const Target &target, const WindowInfo &attributes, Geometry &geometry)
    {
        if (attributes.root != target.root)
            return denied("The X11 target moved to a different root");
        QPoint origin;
        if (!position(target.window, target.root, 0, 0, origin))
            return denied("Cannot establish X11 frame coordinates");
        geometry = {QRect(origin, QSize(attributes.width, attributes.height)), attributes.root, target.screen,
                    attributes.depth, attributes.visual};
        const auto *visual = visuals.value(attributes.visual);
        if (!visual || visual->_class != XCB_VISUAL_CLASS_TRUE_COLOR)
            return unsupported("X11 capture requires a TrueColor visual");
        const auto root = reply(connection, xcb_get_geometry(connection, target.root), xcb_get_geometry_reply);
        if (!root || !QRect(0, 0, root->width, root->height).contains(geometry.rectangle))
            return denied("The selected X11 frame is outside the current root geometry");
        const auto resources = reply(connection, xcb_randr_get_screen_resources_current(connection, target.root),
                                     xcb_randr_get_screen_resources_current_reply);
        if (!resources)
            return denied("Cannot establish the current XRandR output geometry");
        QRegion outputs;
        const auto *crtcs = xcb_randr_get_screen_resources_current_crtcs(resources.get());
        for (int index = 0; index < xcb_randr_get_screen_resources_current_crtcs_length(resources.get()); ++index) {
            const auto crtc = reply(connection, xcb_randr_get_crtc_info(connection, crtcs[index], resources->config_timestamp),
                                    xcb_randr_get_crtc_info_reply);
            if (!crtc || crtc->status != XCB_RANDR_SET_CONFIG_SUCCESS)
                return denied("Cannot establish the current XRandR output geometry");
            if (crtc->mode != XCB_NONE && crtc->num_outputs)
                outputs += QRect(crtc->x, crtc->y, crtc->width, crtc->height);
        }
        if (!QRegion(geometry.rectangle).subtracted(outputs).isEmpty())
            return denied("The selected X11 frame is outside the active XRandR outputs");
        return {};
    }
    Status validate(WindowInfo &attributes, Geometry &geometry)
    {
        if (!windowInfo(selected.window, attributes))
            return {Code::NotFound, QStringLiteral("The selected X11 window no longer exists")};
        if (!selectable(selected.window, attributes) || owner(selected.window) != selected.pid
            || selected.pid == getpid() || qtOwned(selected.window))
            return denied("The selected X11 window is no longer eligible or has changed owner");
        QList<xcb_window_t> descendants{selected.window};
        for (qsizetype index = 0; index < descendants.size(); ++index) {
            if (descendants.size() > maxTreeChildren)
                return unsupported("X11 target descendants exceed the inspection bound");
            QList<xcb_window_t> nested;
            if (auto status = children(descendants[index], nested); !status)
                return status;
            for (const auto child : nested) {
                WindowInfo childAttributes;
                if (!windowInfo(child, childAttributes))
                    return denied("The X11 target subtree changed");
                if (childAttributes.mapState != XCB_MAP_STATE_VIEWABLE)
                    continue;
                if (owner(child) != selected.pid || qtOwned(child))
                    return denied("The selected X11 window contains another process's window");
                descendants.append(child);
            }
        }
        return describe(selected, attributes, geometry);
    }
    Status visible(const Geometry &geometry)
    {
        xcb_window_t current = selected.window;
        for (int depth = 0; depth < maxTreeDepth; ++depth) {
            WindowInfo attributes;
            if (!windowInfo(current, attributes) || attributes.mapState != XCB_MAP_STATE_VIEWABLE)
                return denied("An X11 target ancestor is not visible");
            if (!selectEvents(current, attributes.eventMask | XCB_EVENT_MASK_STRUCTURE_NOTIFY))
                return denied("Cannot observe the selected X11 hierarchy");
            QPoint origin;
            if (!position(current, geometry.root, 0, 0, origin)
                || !QRect(origin, QSize(attributes.width, attributes.height)).contains(geometry.rectangle))
                return denied("The selected X11 frame is clipped by an ancestor");
            if (shapeAvailable) {
                const auto extents = reply(connection, xcb_shape_query_extents(connection, current), xcb_shape_query_extents_reply);
                if (!extents || extents->bounding_shaped || extents->clip_shaped)
                    return denied("Shaped or clipped X11 targets are not safe rectangular frames");
                const auto input = reply(connection, xcb_shape_get_rectangles(connection, current, XCB_SHAPE_SK_INPUT),
                                          xcb_shape_get_rectangles_reply);
                if (!input || xcb_shape_get_rectangles_rectangles_length(input.get()) != 1)
                    return denied("The X11 target input region is not a complete rectangle");
                const auto *rectangle = xcb_shape_get_rectangles_rectangles(input.get());
                if (rectangle->x > 0 || rectangle->y > 0 || int(rectangle->x) + rectangle->width < attributes.width
                    || int(rectangle->y) + rectangle->height < attributes.height)
                    return denied("The X11 target input region is not a complete rectangle");
            }
            if (current == geometry.root)
                return {};
            const auto tree = reply(connection, xcb_query_tree(connection, current), xcb_query_tree_reply);
            if (!tree)
                return denied("The X11 target hierarchy changed");
            QList<xcb_window_t> stacking;
            if (auto status = children(tree->parent, stacking); !status)
                return status;
            const auto index = stacking.indexOf(current);
            if (index < 0)
                return denied("The X11 target hierarchy changed");
            for (qsizetype i = index + 1; i < stacking.size(); ++i) {
                WindowInfo sibling;
                if (!windowInfo(stacking[i], sibling))
                    return denied("X11 occlusion validation failed");
                if (sibling.mapState != XCB_MAP_STATE_VIEWABLE)
                    continue;
                if (sibling.border > std::numeric_limits<int16_t>::max()
                    || !position(stacking[i], geometry.root, -int16_t(sibling.border), -int16_t(sibling.border), origin))
                    return denied("Cannot establish X11 occluder coordinates");
                if (QRect(origin, QSize(sibling.width + 2 * sibling.border, sibling.height + 2 * sibling.border)).intersects(geometry.rectangle))
                    return denied("The selected X11 frame is obscured by another window");
            }
            current = tree->parent;
        }
        return unsupported("X11 target ancestry exceeds the inspection bound");
    }
    bool focused()
    {
        const auto input = reply(connection, xcb_get_input_focus(connection), xcb_get_input_focus_reply);
        if (!input || input->focus == XCB_NONE || input->focus == XCB_INPUT_FOCUS_POINTER_ROOT
            || owner(input->focus) != selected.pid || qtOwned(input->focus))
            return false;
        auto focus = input->focus;
        for (int depth = 0; depth < maxTreeDepth && focus != XCB_NONE && focus != XCB_INPUT_FOCUS_POINTER_ROOT; ++depth) {
            if (focus == selected.window)
                return true;
            const auto tree = reply(connection, xcb_query_tree(connection, focus), xcb_query_tree_reply);
            if (!tree)
                return false;
            focus = tree->parent;
        }
        return false;
    }
    Status ungrabbed(bool pointer, const Permit &allow)
    {
        if (!allow())
            return denied("X11 input was revoked before grab validation");
        const auto keyboard = reply(connection, xcb_grab_keyboard(connection, false, selected.window, XCB_CURRENT_TIME,
                                     XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC), xcb_grab_keyboard_reply);
        if (!keyboard || keyboard->status != XCB_GRAB_STATUS_SUCCESS)
            return denied("Another X11 client owns or freezes keyboard input");
        if (!checked(connection, xcb_ungrab_keyboard_checked(connection, XCB_CURRENT_TIME)))
            return failed("X11 keyboard grab validation failed");
        if (pointer) {
            if (!allow())
                return denied("X11 pointer input was revoked before grab validation");
            const auto mouse = reply(connection, xcb_grab_pointer(connection, false, selected.window, 0, XCB_GRAB_MODE_ASYNC,
                                      XCB_GRAB_MODE_ASYNC, XCB_NONE, XCB_NONE, XCB_CURRENT_TIME), xcb_grab_pointer_reply);
            if (!mouse || mouse->status != XCB_GRAB_STATUS_SUCCESS)
                return denied("Another X11 client owns or freezes pointer input");
            if (!checked(connection, xcb_ungrab_pointer_checked(connection, XCB_CURRENT_TIME)))
                return failed("X11 pointer grab validation failed");
        }
        return {};
    }
    KeyboardState keyboardState(xkb_keymap *keymap, int device)
    {
        return KeyboardState(xkb_x11_state_new_from_device(keymap, connection, device), &xkb_state_unref);
    }
    bool idleInput(xkb_keymap *keymap, int device)
    {
        const auto keys = reply(connection, xcb_query_keymap(connection), xcb_query_keymap_reply);
        if (!keys || std::any_of(std::begin(keys->keys), std::end(keys->keys), [](uint8_t value) { return value != 0; }))
            return false;
        const auto state = keyboardState(keymap, device);
        if (!state || xkb_state_serialize_mods(state.get(), XKB_STATE_MODS_EFFECTIVE))
            return false;
        const auto pointer = reply(connection, xcb_query_pointer(connection, selected.root), xcb_query_pointer_reply);
        return pointer && pointer->mask == 0;
    }
    static xkb_keysym_t namedKey(const QString &name)
    {
        struct Named { const char *name; xkb_keysym_t symbol; };
        static constexpr Named names[] = {
            {"Return", XKB_KEY_Return}, {"Tab", XKB_KEY_Tab}, {"Escape", XKB_KEY_Escape}, {"Backspace", XKB_KEY_BackSpace},
            {"Delete", XKB_KEY_Delete}, {"Left", XKB_KEY_Left}, {"Right", XKB_KEY_Right}, {"Up", XKB_KEY_Up}, {"Down", XKB_KEY_Down},
            {"Home", XKB_KEY_Home}, {"End", XKB_KEY_End}, {"PageUp", XKB_KEY_Page_Up}, {"PageDown", XKB_KEY_Page_Down}, {"Space", XKB_KEY_space}
        };
        for (const auto &entry : names)
            if (name == QLatin1String(entry.name))
                return entry.symbol;
        return XKB_KEY_NoSymbol;
    }
    Status keyInput(xkb_keysym_t symbol, xkb_keymap *keymap, int device, const Permit &allow)
    {
        if (!focused() || !idleInput(keymap, device))
            return denied("X11 keyboard focus or input state changed");
        const auto state = keyboardState(keymap, device);
        if (!state || xkb_state_serialize_mods(state.get(), XKB_STATE_MODS_EFFECTIVE))
            return denied("X11 keyboard modifiers changed");
        xkb_keycode_t keycode = 0;
        const auto maximum = std::min<xkb_keycode_t>(xkb_keymap_max_keycode(keymap), 255);
        for (auto candidate = xkb_keymap_min_keycode(keymap); candidate <= maximum; ++candidate) {
            if (xkb_state_key_get_one_sym(state.get(), candidate) == symbol) {
                keycode = candidate;
                break;
            }
        }
        if (!keycode)
            return unsupported("The named key is unavailable without modifiers in the current X11 layout");
        if (!allow())
            return denied("X11 key permission expired");
        InputRelease release(connection, uint8_t(keycode), true);
        const bool pressed = checked(connection, xcb_test_fake_input_checked(connection, XCB_KEY_PRESS, uint8_t(keycode),
                                     XCB_CURRENT_TIME, XCB_NONE, 0, 0, 0));
        const bool permitted = allow();
        const bool released = release.release();
        if (!pressed || !released)
            return failed("XTEST key dispatch failed; a release was attempted");
        return permitted && allow() ? Status{} : denied("X11 input revoked; the key was released");
    }
    Status click(const QPoint &point, xkb_keymap *keymap, int device, const Permit &allow)
    {
        if (point.x() < 0 || point.y() < 0 || point.x() > std::numeric_limits<int16_t>::max()
            || point.y() > std::numeric_limits<int16_t>::max())
            return unsupported("The X11 click exceeds the native coordinate range");
        const auto mapping = reply(connection, xcb_get_pointer_mapping(connection), xcb_get_pointer_mapping_reply);
        int button = 0;
        if (mapping) {
            const auto *buttons = xcb_get_pointer_mapping_map(mapping.get());
            for (int i = 0; i < xcb_get_pointer_mapping_map_length(mapping.get()); ++i)
                if (buttons[i] == 1) { button = i + 1; break; }
        }
        if (!button)
            return unsupported("X11 primary pointer button is unavailable");
        if (!allow())
            return denied("X11 pointer permission expired");
        if (!checked(connection, xcb_test_fake_input_checked(connection, XCB_MOTION_NOTIFY, 0, XCB_CURRENT_TIME,
                                        selected.root, int16_t(point.x()), int16_t(point.y()), 0)))
            return failed("XTEST bounded pointer motion failed");
        const auto pointer = reply(connection, xcb_query_pointer(connection, selected.window), xcb_query_pointer_reply);
        if (!pointer || !pointer->same_screen || pointer->root != selected.root || QPoint(pointer->root_x, pointer->root_y) != point
            || !focused() || !idleInput(keymap, device))
            return denied("X11 pointer position, focus or held-input state changed");
        if (!allow())
            return denied("X11 click permission expired after pointer motion");
        InputRelease release(connection, uint8_t(button), false);
        const bool pressed = checked(connection, xcb_test_fake_input_checked(connection, XCB_BUTTON_PRESS, uint8_t(button),
                                     XCB_CURRENT_TIME, XCB_NONE, 0, 0, 0));
        const bool permitted = allow();
        const bool released = release.release();
        if (!pressed || !released)
            return failed("XTEST click dispatch failed; a release was attempted");
        return permitted && allow() ? Status{} : denied("X11 input revoked; the button was released");
    }

    xcb_connection_t *connection = nullptr;
    std::unique_ptr<SharedImage> pixels;
    std::unique_ptr<QSocketNotifier> events;
    xkb_context *keyboardContext = nullptr;
    bool eventsQueued = false, transportLost = false;
    Status connectionStatus;
    const QString instance = QUuid::createUuid().toString(QUuid::Id128);
    quint64 generation = 0;
    QList<xcb_window_t> roots;
    QHash<xcb_visualid_t, const xcb_visualtype_t *> visuals;
    QHash<xcb_window_t, Target> targets;
    Target selected;
    LeaseLevel permission = LeaseLevel::Observe;
    bool shmAvailable = false, randrAvailable = false, testAvailable = false, xkbAvailable = false, shapeAvailable = false;
    uint8_t randrEvent = 0;
    xcb_atom_t atomClients = XCB_NONE, atomName = XCB_NONE, atomUtf8 = XCB_NONE, atomState = XCB_NONE, atomWindowType = XCB_NONE;
    xcb_atom_t atomNormal = XCB_NONE, atomDialog = XCB_NONE, atomUtility = XCB_NONE;
    xcb_atom_t atomCompoundText = XCB_NONE;
    QImage observation;
    Geometry observedGeometry;
    bool observed = false;
};
} // namespace

std::unique_ptr<NativeChannel> createX11Channel()
{
    return std::make_unique<X11Channel>();
}
} // namespace gxde::platform::detail
