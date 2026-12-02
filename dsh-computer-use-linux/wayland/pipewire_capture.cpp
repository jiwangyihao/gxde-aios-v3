#include "pipewire_capture.h"

#include <QEventLoop>
#include <spa/buffer/meta.h>
#include <spa/param/buffers.h>
#include <spa/pod/builder.h>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

namespace gxde::platform::detail {
namespace {
constexpr uint32_t maxDimension = 8192;
constexpr uint64_t maxPixels = 16 * 1024 * 1024;

bool validSize(const spa_video_info_raw &format)
{
    return format.size.width && format.size.height &&
           format.size.width <= maxDimension && format.size.height <= maxDimension &&
           uint64_t(format.size.width) * format.size.height <= maxPixels;
}

int pixelBytes(spa_video_format format)
{
    switch (format) {
    case SPA_VIDEO_FORMAT_RGB: case SPA_VIDEO_FORMAT_BGR: return 3;
    case SPA_VIDEO_FORMAT_RGBA: case SPA_VIDEO_FORMAT_RGBx:
    case SPA_VIDEO_FORMAT_BGRA: case SPA_VIDEO_FORMAT_BGRx: return 4;
    default: return 0;
    }
}

Status nativeError(const QString &operation, int error)
{
    return {Code::Failed, operation + QStringLiteral(": ") +
                         QString::fromLocal8Bit(std::strerror(error))};
}
} // namespace

Status copyPipeWireFrame(const spa_buffer &buffer, const spa_video_info_raw &format,
                         QImage &frame)
{
    frame = QImage();
    const auto bpp = pixelBytes(format.format);
    if (!validSize(format) || !bpp)
        return {Code::Unsupported, QStringLiteral("Window stream must be bounded, packed RGB video")};
    if (buffer.n_datas != 1 || !buffer.datas)
        return {Code::Unsupported, QStringLiteral("Window stream is not a single mapped video plane")};
    const spa_data &data = buffer.datas[0];
    if ((data.type != SPA_DATA_MemPtr && data.type != SPA_DATA_MemFd) || !data.data || !data.chunk)
        return {Code::Unsupported, QStringLiteral("Compositor did not provide CPU-mapped window pixels")};
    const spa_chunk &chunk = *data.chunk;
    if (chunk.flags & (SPA_CHUNK_FLAG_CORRUPTED | SPA_CHUNK_FLAG_EMPTY))
        return {Code::Failed, QStringLiteral("Compositor supplied an empty or corrupted window frame")};
    if (chunk.stride < int64_t(format.size.width) * bpp ||
        chunk.offset > data.maxsize || chunk.size > data.maxsize - chunk.offset ||
        uint64_t(chunk.stride) * (format.size.height - 1) + uint64_t(format.size.width) * bpp > chunk.size)
        return {Code::Failed, QStringLiteral("Window frame exceeds its mapped buffer")};

    const auto *header = static_cast<const spa_meta_header *>(
        spa_buffer_find_meta_data(&buffer, SPA_META_Header, sizeof(spa_meta_header)));
    if (header && (header->flags & (SPA_META_HEADER_FLAG_CORRUPTED | SPA_META_HEADER_FLAG_GAP)))
        return {Code::Failed, QStringLiteral("Compositor marked the window frame as invalid")};
    const auto *transform = static_cast<const spa_meta_videotransform *>(
        spa_buffer_find_meta_data(&buffer, SPA_META_VideoTransform, sizeof(spa_meta_videotransform)));
    if (transform && transform->transform != SPA_META_TRANSFORMATION_None)
        return {Code::Unsupported, QStringLiteral("Transformed window buffers are not supported")};

    uint32_t x = 0, y = 0, width = format.size.width, height = format.size.height;
    const auto *crop = static_cast<const spa_meta_region *>(
        spa_buffer_find_meta_data(&buffer, SPA_META_VideoCrop, sizeof(spa_meta_region)));
    if (crop && spa_meta_region_is_valid(crop)) {
        if (crop->region.position.x < 0 || crop->region.position.y < 0 ||
            uint64_t(crop->region.position.x) + crop->region.size.width > width ||
            uint64_t(crop->region.position.y) + crop->region.size.height > height)
            return {Code::Failed, QStringLiteral("Window crop is outside its video buffer")};
        x = uint32_t(crop->region.position.x);
        y = uint32_t(crop->region.position.y);
        width = crop->region.size.width;
        height = crop->region.size.height;
    }
    QImage image(int(width), int(height), QImage::Format_RGBA8888);
    if (image.isNull())
        return {Code::Failed, QStringLiteral("Cannot allocate a bounded window frame")};
    const auto *pixels = static_cast<const uchar *>(data.data) + chunk.offset;
    const bool blueFirst = format.format == SPA_VIDEO_FORMAT_BGRA || format.format == SPA_VIDEO_FORMAT_BGRx || format.format == SPA_VIDEO_FORMAT_BGR;
    const bool alpha = format.format == SPA_VIDEO_FORMAT_BGRA || format.format == SPA_VIDEO_FORMAT_RGBA;
    for (uint32_t row = 0; row < height; ++row) {
        const uchar *source = pixels + uint64_t(row + y) * uint32_t(chunk.stride) + uint64_t(x) * bpp;
        uchar *destination = image.scanLine(int(row));
        if (!blueFirst && alpha) {
            std::memcpy(destination, source, size_t(width) * 4);
        } else {
            for (uint32_t column = 0; column < width; ++column) {
                destination[0] = source[blueFirst ? 2 : 0];
                destination[1] = source[1];
                destination[2] = source[blueFirst ? 0 : 2];
                destination[3] = alpha ? source[3] : 255;
                source += bpp;
                destination += 4;
            }
        }
    }
    frame = std::move(image);
    return {};
}

PipeWireCapture::PipeWireCapture(QObject *parent) : QObject(parent)
{
    pumpTimer_.setInterval(10);
    connect(&pumpTimer_, &QTimer::timeout, this, &PipeWireCapture::pump);
}

PipeWireCapture::~PipeWireCapture()
{
    close();
}

void PipeWireCapture::close()
{
    pumpTimer_.stop();
    if (terminal_)
        terminal_ = {Code::Stopped, QStringLiteral("PipeWire window stream was closed")};
    if (stream_) {
        spa_hook_remove(&streamListener_);
        if (latest_)
            pw_stream_queue_buffer(stream_, latest_);
        latest_ = nullptr;
        pw_stream_destroy(stream_);
        stream_ = nullptr;
    }
    if (core_) {
        spa_hook_remove(&coreListener_);
        pw_core_disconnect(core_);
        core_ = nullptr;
    }
    if (context_) {
        pw_context_destroy(context_);
        context_ = nullptr;
    }
    if (loop_) {
        pw_loop_destroy(loop_);
        loop_ = nullptr;
    }
    format_ = {};
}

Status PipeWireCapture::open(const QDBusUnixFileDescriptor &remote, uint node,
                            quint64 serial, const Permit &allow)
{
    close();
    auto fail = [this](Status status) { terminal_ = status; close(); return status; };
    if (!allow || !allow())
        return fail({Code::Stopped, QStringLiteral("Window-sharing permit was revoked")});
    if (!remote.isValid() || !node || node == PW_ID_ANY)
        return fail({Code::Invalid, QStringLiteral("No granted PipeWire window endpoint")});
    static const bool initialized = [] { pw_init(nullptr, nullptr); return true; }();
    Q_UNUSED(initialized);
    terminal_ = {};
    loop_ = pw_loop_new(nullptr);
    if (!loop_)
        return fail(nativeError(QStringLiteral("Creating PipeWire loop"), errno));
    context_ = pw_context_new(loop_, nullptr, 0);
    if (!context_)
        return fail(nativeError(QStringLiteral("Creating PipeWire context"), errno));
    const int fd = fcntl(remote.fileDescriptor(), F_DUPFD_CLOEXEC, 3);
    if (fd < 0)
        return fail(nativeError(QStringLiteral("Duplicating scoped PipeWire descriptor"), errno));
    if (!allow()) {
        ::close(fd);
        return fail({Code::Stopped, QStringLiteral("Window-sharing permit was revoked")});
    }
    // This API takes ownership even on error. Never connect to the default
    // PipeWire socket: the portal FD only exposes this session's window node.
    core_ = pw_context_connect_fd(context_, fd, nullptr, 0);
    if (!core_)
        return fail(nativeError(QStringLiteral("Connecting scoped PipeWire descriptor"), errno));
    static const pw_core_events coreEvents = [] {
        pw_core_events events{};
        events.version = PW_VERSION_CORE_EVENTS;
        events.error = &PipeWireCapture::coreError;
        return events;
    }();
    pw_core_add_listener(core_, &coreListener_, &coreEvents, this);
    pw_properties *properties = pw_properties_new(PW_KEY_MEDIA_TYPE, "Video",
        PW_KEY_MEDIA_CATEGORY, "Capture", PW_KEY_MEDIA_ROLE, "Screen", nullptr);
    if (!properties)
        return fail(nativeError(QStringLiteral("Creating PipeWire stream properties"), ENOMEM));
    if (serial) {
        const QByteArray target = QByteArray::number(serial);
        pw_properties_set(properties, PW_KEY_TARGET_OBJECT, target.constData());
    }
    stream_ = pw_stream_new(core_, "GXDE selected window", properties);
    if (!stream_)
        return fail(nativeError(QStringLiteral("Creating PipeWire window stream"), errno));
    static const pw_stream_events streamEvents = [] {
        pw_stream_events events{};
        events.version = PW_VERSION_STREAM_EVENTS;
        events.state_changed = &PipeWireCapture::stateChanged;
        events.param_changed = &PipeWireCapture::formatChanged;
        events.process = &PipeWireCapture::process;
        events.remove_buffer = &PipeWireCapture::removeBuffer;
        return events;
    }();
    pw_stream_add_listener(stream_, &streamListener_, &streamEvents, this);
    uint8_t storage[512];
    spa_pod_builder builder{};
    spa_pod_builder_init(&builder, storage, sizeof(storage));
    const spa_rectangle preferred{1920, 1080}, minimum{1, 1}, maximum{maxDimension, maxDimension};
    const spa_pod *format = static_cast<const spa_pod *>(spa_pod_builder_add_object(&builder,
        SPA_TYPE_OBJECT_Format, SPA_PARAM_EnumFormat,
        SPA_FORMAT_mediaType, SPA_POD_Id(SPA_MEDIA_TYPE_video),
        SPA_FORMAT_mediaSubtype, SPA_POD_Id(SPA_MEDIA_SUBTYPE_raw),
        SPA_FORMAT_VIDEO_format, SPA_POD_CHOICE_ENUM_Id(7, SPA_VIDEO_FORMAT_BGRx, SPA_VIDEO_FORMAT_BGRx,
            SPA_VIDEO_FORMAT_BGRA, SPA_VIDEO_FORMAT_RGBx, SPA_VIDEO_FORMAT_RGBA, SPA_VIDEO_FORMAT_RGB, SPA_VIDEO_FORMAT_BGR),
        SPA_FORMAT_VIDEO_size, SPA_POD_CHOICE_RANGE_Rectangle(&preferred, &minimum, &maximum)));
    if (!allow())
        return fail({Code::Stopped, QStringLiteral("Window-sharing permit was revoked")});
    const auto flags = static_cast<pw_stream_flags>(PW_STREAM_FLAG_AUTOCONNECT |
        PW_STREAM_FLAG_MAP_BUFFERS | PW_STREAM_FLAG_DONT_RECONNECT);
    // With v6 use the immutable serial, not a potentially recycled node ID.
    const int result = pw_stream_connect(stream_, PW_DIRECTION_INPUT,
                                        serial ? PW_ID_ANY : node, flags, &format, 1);
    if (result < 0)
        return fail(nativeError(QStringLiteral("Connecting selected window stream"), -result));
    if (!allow())
        return fail({Code::Stopped, QStringLiteral("Window-sharing permit was revoked")});
    pumpTimer_.start();
    return {};
}

void PipeWireCapture::coreError(void *data, uint32_t, int, int result, const char *message)
{
    auto *self = static_cast<PipeWireCapture *>(data);
    self->terminal_ = {result == -EACCES || result == -EPERM ? Code::Denied : Code::Failed,
        QStringLiteral("Scoped PipeWire connection failed: ") + QString::fromUtf8(message ? message : "unknown error")};
}

void PipeWireCapture::stateChanged(void *data, pw_stream_state oldState,
                                  pw_stream_state state, const char *error)
{
    auto *self = static_cast<PipeWireCapture *>(data);
    if (state == PW_STREAM_STATE_ERROR)
        self->terminal_ = {Code::Failed, QStringLiteral("Window stream failed: ") +
                                      QString::fromUtf8(error ? error : "unknown error")};
    else if (state == PW_STREAM_STATE_UNCONNECTED && oldState != PW_STREAM_STATE_UNCONNECTED)
        self->terminal_ = {Code::Stopped, QStringLiteral("Selected PipeWire window was removed")};
}

void PipeWireCapture::formatChanged(void *data, uint32_t id, const spa_pod *param)
{
    auto *self = static_cast<PipeWireCapture *>(data);
    if (id != SPA_PARAM_Format)
        return;
    if (self->latest_)
        pw_stream_queue_buffer(self->stream_, self->latest_);
    self->latest_ = nullptr;
    self->format_ = {};
    if (!param)
        return;
    uint32_t mediaType = 0, mediaSubtype = 0;
    if (spa_format_parse(param, &mediaType, &mediaSubtype) < 0 || mediaType != SPA_MEDIA_TYPE_video ||
        mediaSubtype != SPA_MEDIA_SUBTYPE_raw || spa_format_video_raw_parse(param, &self->format_) < 0 ||
        !validSize(self->format_) || !pixelBytes(self->format_.format)) {
        self->terminal_ = {Code::Unsupported, QStringLiteral("Compositor negotiated unsupported window video")};
        return;
    }
    uint8_t storage[512];
    spa_pod_builder builder{};
    spa_pod_builder_init(&builder, storage, sizeof(storage));
    const int stride = int(SPA_ROUND_UP_N(self->format_.size.width * pixelBytes(self->format_.format), 4));
    const spa_pod *params[3];
    params[0] = static_cast<const spa_pod *>(spa_pod_builder_add_object(&builder,
        SPA_TYPE_OBJECT_ParamBuffers, SPA_PARAM_Buffers,
        SPA_PARAM_BUFFERS_buffers, SPA_POD_CHOICE_RANGE_Int(8, 2, 16),
        SPA_PARAM_BUFFERS_blocks, SPA_POD_Int(1),
        SPA_PARAM_BUFFERS_size, SPA_POD_Int(stride * int(self->format_.size.height)),
        SPA_PARAM_BUFFERS_stride, SPA_POD_Int(stride),
        SPA_PARAM_BUFFERS_dataType, SPA_POD_CHOICE_FLAGS_Int((1 << SPA_DATA_MemFd) | (1 << SPA_DATA_MemPtr))));
    params[1] = static_cast<const spa_pod *>(spa_pod_builder_add_object(&builder,
        SPA_TYPE_OBJECT_ParamMeta, SPA_PARAM_Meta,
        SPA_PARAM_META_type, SPA_POD_Id(SPA_META_Header),
        SPA_PARAM_META_size, SPA_POD_Int(sizeof(spa_meta_header))));
    params[2] = static_cast<const spa_pod *>(spa_pod_builder_add_object(&builder,
        SPA_TYPE_OBJECT_ParamMeta, SPA_PARAM_Meta,
        SPA_PARAM_META_type, SPA_POD_Id(SPA_META_VideoCrop),
        SPA_PARAM_META_size, SPA_POD_Int(sizeof(spa_meta_region))));
    const int result = pw_stream_update_params(self->stream_, params, 3);
    if (result < 0)
        self->terminal_ = nativeError(QStringLiteral("Negotiating mapped window buffers"), -result);
}

void PipeWireCapture::process(void *data)
{
    auto *self = static_cast<PipeWireCapture *>(data);
    // No RT_PROCESS flag: callbacks run on our GUI-driven PipeWire loop.
    // Retain just the latest native buffer; copy only when capture is requested.
    for (int count = 0; count < 16; ++count) {
        pw_buffer *buffer = pw_stream_dequeue_buffer(self->stream_);
        if (!buffer)
            break;
        if (self->latest_)
            pw_stream_queue_buffer(self->stream_, self->latest_);
        self->latest_ = buffer;
    }
}

void PipeWireCapture::removeBuffer(void *data, pw_buffer *buffer)
{
    auto *self = static_cast<PipeWireCapture *>(data);
    if (self->latest_ == buffer)
        self->latest_ = nullptr;
}

void PipeWireCapture::pump()
{
    if (!loop_)
        return;
    pw_loop_enter(loop_);
    const int result = pw_loop_iterate(loop_, 0);
    pw_loop_leave(loop_);
    if (result < 0 && result != -EINTR)
        terminal_ = nativeError(QStringLiteral("Dispatching window stream"), -result);
    if (!terminal_) {
        close();
        emit failed();
    }
}

Status PipeWireCapture::capture(QImage &frame, const Permit &allow)
{
    frame = QImage();
    QEventLoop loop;
    QTimer poll, deadline;
    deadline.setSingleShot(true);
    Status result{Code::Failed, QStringLiteral("No window frame arrived within 2500 ms")};
    bool done = false;
    auto inspect = [&] {
        if (!allow || !allow()) {
            result = !terminal_ ? terminal_ : Status{Code::Stopped, QStringLiteral("Window-sharing permit was revoked")};
            done = true;
        } else if (!terminal_ || !stream_) {
            result = terminal_;
            done = true;
        } else if (latest_) {
            QImage image;
            result = copyPipeWireFrame(*latest_->buffer, format_, image);
            if (!allow())
                result = {Code::Stopped, QStringLiteral("Window-sharing permit was revoked")};
            if (result)
                frame = std::move(image);
            done = true;
        }
        if (done)
            loop.quit();
    };
    connect(&poll, &QTimer::timeout, &loop, inspect);
    connect(&deadline, &QTimer::timeout, &loop, [&] { done = true; loop.quit(); });
    pump();
    inspect();
    if (!done) {
        poll.start(10);
        deadline.start(2500);
        loop.exec();
    }
    if (!allow || !allow()) {
        frame = QImage();
        return !result ? result : Status{Code::Stopped, QStringLiteral("Window-sharing permit was revoked")};
    }
    return result;
}
} // namespace gxde::platform::detail
