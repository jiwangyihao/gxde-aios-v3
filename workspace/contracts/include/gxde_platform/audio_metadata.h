#pragma once

#include <QString>
#include <optional>

namespace gxde::platform {
struct PcmAudioStream {
    qint64 frames;
    qint64 sampleRate;
    qint64 bitsPerSecond;
    QString durationText() const;
    QString bitRateText() const;
};
struct AudioMetadata {
    std::optional<PcmAudioStream> stream;
    QString reason;
};
class IAudioMetadataReader {
public:
    virtual ~IAudioMetadataReader() = default;
    // Worker-thread read of a local regular file. An owned original must match
    // expectedSha256; an unavailable or incomplete stream has no numeric fields.
    virtual AudioMetadata read(const QString &path, const QString &expectedSha256) const = 0;
};
// Process-lifetime, stateless reader. Unsupported platforms report unavailable.
const IAudioMetadataReader &audioMetadataReader();
} // namespace gxde::platform
