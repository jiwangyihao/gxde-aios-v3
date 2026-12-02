#pragma once

#include "native_channel.h"
#include <QDBusUnixFileDescriptor>
#include <QObject>
#include <QTimer>
#include <pipewire/pipewire.h>
#include <spa/param/video/format-utils.h>

namespace gxde::platform::detail {
// Converts only negotiated, bounded, CPU-mapped video. Used by the native
// capture path and by tests for hostile/renegotiated buffer metadata.
Status copyPipeWireFrame(const spa_buffer &buffer, const spa_video_info_raw &format,
                         QImage &frame);

class PipeWireCapture final : public QObject {
    Q_OBJECT
public:
    explicit PipeWireCapture(QObject *parent = nullptr);
    ~PipeWireCapture() override;
    Status open(const QDBusUnixFileDescriptor &remote, uint node, quint64 serial,
                const Permit &allow);
    Status capture(QImage &frame, const Permit &allow);
    void close();
    bool opened() const noexcept { return stream_ != nullptr; }

signals:
    void failed();

private:
    void pump();
    static void coreError(void *data, uint32_t id, int seq, int res, const char *message);
    static void stateChanged(void *data, pw_stream_state oldState,
                             pw_stream_state state, const char *error);
    static void formatChanged(void *data, uint32_t id, const spa_pod *param);
    static void process(void *data);
    static void removeBuffer(void *data, pw_buffer *buffer);

    pw_loop *loop_ = nullptr;
    pw_context *context_ = nullptr;
    pw_core *core_ = nullptr;
    pw_stream *stream_ = nullptr;
    spa_hook coreListener_{}, streamListener_{};
    spa_video_info_raw format_{};
    pw_buffer *latest_ = nullptr;
    QTimer pumpTimer_;
    Status terminal_{Code::Stopped, QStringLiteral("No PipeWire window stream")};
};
} // namespace gxde::platform::detail
