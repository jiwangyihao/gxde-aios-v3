#include <gxde_platform/audio_metadata.h>

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QProcessEnvironment>
#include <QtEndian>

#ifdef Q_OS_LINUX
#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace gxde::platform {
namespace {
class AudioReader final : public IAudioMetadataReader {
public:
    AudioMetadata read(const QString &path, const QString &expectedSha256) const override;
};
QString text(const char *s) { return QCoreApplication::translate("AudioProperties", s); }
AudioMetadata missing(const QString &why) { return {std::nullopt, why}; }

#ifdef Q_OS_LINUX
struct Extent { qint64 dataBytes = 0; quint16 align = 0; };
// ffprobe can estimate a duration for a truncated WAV. Walk chunk headers, not
// sample data, so such an estimate cannot be mistaken for an exact measurement.
QString checkedExtent(QFile &file, qint64 size, Extent &extent) {
    const auto header = file.read(12);
    if (!header.startsWith("RIFF") || (header.size() == 12 && header.mid(8) != "WAVE"))
        return text("不支持此音频容器；当前只读取本地 RIFF/WAVE 整数 PCM 音频。");
    if (header.size() != 12 || qint64(qFromLittleEndian<quint32>(header.constData()+4)) + 8 != size)
        return text("WAV 已截断或文件长度与 RIFF 声明不一致。");
    qint64 pos = 12;
    for (int chunks = 0; pos < size; ++chunks) {
        if (chunks >= 4096) return text("WAV 块数超过支持范围。");
        if (!file.seek(pos)) return text("无法定位 WAV 数据块。");
        const auto chunk = file.read(8);
        if (chunk.size() != 8) return text("WAV 数据块头已截断。");
        const qint64 length = qFromLittleEndian<quint32>(chunk.constData()+4);
        const auto next = pos + 8 + length + (length & 1);
        if (next > size) return text("WAV 数据块已截断，不能确认完整音频时长。");
        if (chunk.startsWith("fmt ")) {
            if (extent.align || length < 16) return text("WAV 格式块缺失或无效。");
            const auto fmt = file.read(16);
            if (fmt.size() != 16) return text("WAV 格式块已截断。");
            const char *p = fmt.constData();
            if (qFromLittleEndian<quint16>(p) != 1) return text("不支持此 WAV 编码；当前只读取普通整数 PCM。");
            const quint16 channels = qFromLittleEndian<quint16>(p+2), bits = qFromLittleEndian<quint16>(p+14);
            const quint32 rate = qFromLittleEndian<quint32>(p+4);
            extent.align = qFromLittleEndian<quint16>(p+12);
            if (!channels || !rate || (bits != 8 && bits != 16 && bits != 24 && bits != 32)
                || extent.align != channels * (bits/8) || qint64(extent.align) * rate != qFromLittleEndian<quint32>(p+8))
                return text("PCM 声道、采样位宽或字节率不一致。");
        } else if (chunk.startsWith("data")) {
            if (!extent.align || extent.dataBytes || !length || length % extent.align)
                return text("WAV 没有可核对的完整 PCM 帧。");
            extent.dataBytes = length;
        }
        pos = next;
    }
    return extent.dataBytes ? QString{} : text("WAV 缺少音频数据块。");
}

bool unchanged(const struct stat &a, const struct stat &b) {
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino && a.st_size == b.st_size
        && a.st_mtim.tv_sec == b.st_mtim.tv_sec && a.st_mtim.tv_nsec == b.st_mtim.tv_nsec
        && a.st_ctim.tv_sec == b.st_ctim.tv_sec && a.st_ctim.tv_nsec == b.st_ctim.tv_nsec;
}
#endif
}

QString PcmAudioStream::durationText() const {
    const auto ms = (frames * 1000 + sampleRate / 2) / sampleRate;
    if (!ms) return QStringLiteral("<0.001 s"); // A non-empty sub-millisecond clip is not zero duration.
    return QStringLiteral("%1.%2 s").arg(ms/1000).arg(ms%1000, 3, 10, QChar('0'));
}
QString PcmAudioStream::bitRateText() const {
    const auto tenths = (bitsPerSecond + 50) / 100; // Decimal kbit/s; nearest tenth, ties up.
    return tenths ? QStringLiteral("%1.%2 kbit/s").arg(tenths/10).arg(tenths%10) : QStringLiteral("<0.1 kbit/s");
}

AudioMetadata AudioReader::read(const QString &path, const QString &expectedSha256) const {
#ifdef Q_OS_LINUX
    if (!QDir::isAbsolutePath(path) || path.contains(QChar::Null)) return missing(text("未选择有效的本地音频文件。"));
    const auto native = QFile::encodeName(path);
    const int handle = ::open(native.constData(), O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (handle < 0) return missing(text("本地音频不存在、是符号链接或没有读取权限。"));
    QFile file;
    if (!file.open(handle, QIODevice::ReadOnly | QIODevice::Unbuffered, QFileDevice::AutoCloseHandle)) {
        ::close(handle); return missing(text("无法读取所选音频。"));
    }
    struct stat before{};
    if (::fstat(handle, &before) || !S_ISREG(before.st_mode)) return missing(text("所选音频不是本地普通文件。"));
    Extent extent;
    if (const auto error = checkedExtent(file, before.st_size, extent); !error.isEmpty()) return missing(error);
    if (!expectedSha256.isEmpty()) {
        // Owned originals are content-addressed; never fall back to their former source URI.
        if (!file.seek(0)) return missing(text("无法校验暂存原件。"));
        QCryptographicHash hash(QCryptographicHash::Sha256); char buf[64 * 1024];
        for (qint64 left = before.st_size; left > 0;) {
            const auto n = file.read(buf, qMin<qint64>(left, sizeof buf));
            if (n <= 0) return missing(text("暂存原件校验未完成。"));
            hash.addData(QByteArrayView(buf,n)); left -= n;
        }
        if (hash.result().toHex() != expectedSha256.toLatin1()) return missing(text("暂存原件摘要不符。"));
    }
    if (::lseek(handle, 0, SEEK_SET) != 0) return missing(text("无法定位本地音频开头。"));
    QProcess probe;
    QProcessEnvironment env;
    for (const auto *k : {"HOME","DSH_HOME","TMPDIR","XDG_CONFIG_HOME","XDG_CACHE_HOME","XDG_DATA_HOME","XDG_STATE_HOME","XDG_RUNTIME_DIR"})
        if (qEnvironmentVariableIsSet(k)) env.insert(QString::fromLatin1(k), qEnvironmentVariable(k));
    env.insert("LC_ALL","C"); env.insert("PATH","/usr/bin:/bin"); probe.setProcessEnvironment(env);
    probe.setStandardErrorFile(QProcess::nullDevice()); probe.setStandardInputFile(QProcess::nullDevice());
    // Same inode as the length check. No path/URL/playlist or external resource reaches the demuxer.
    probe.setChildProcessModifier([handle,&probe] {
        if (::dup2(handle, STDIN_FILENO) < 0) probe.failChildProcessModifier("audio stdin", errno);
    });
    probe.start(QStringLiteral("/usr/bin/ffprobe"), {"-v","error","-f","wav","-protocol_whitelist","fd",
        "-select_streams","a:0","-show_entries","stream=codec_name,sample_rate,channels,bits_per_sample,duration_ts,time_base,bit_rate","-of","json","fd:"});
    if (!probe.waitForStarted(1500)) return missing(text("本机 ffprobe 不可用，未读取音频属性。"));
    if (!probe.waitForFinished(4500)) { probe.kill(); probe.waitForFinished(); return missing(text("本地音频属性读取超时。")); }
    if (probe.exitStatus()!=QProcess::NormalExit || probe.exitCode()!=0 || probe.bytesAvailable()>8192)
        return missing(text("本地读取器无法确认音频流属性。"));
    struct stat after{}, named{};
    if (::fstat(handle,&after) || ::lstat(native.constData(),&named) || !unchanged(before,after) || !unchanged(before,named))
        return missing(text("音频在读取期间已改变，请重新读取。"));
    const auto streams = QJsonDocument::fromJson(probe.readAllStandardOutput()).object().value("streams").toArray();
    if (streams.size()!=1) return missing(text("未找到唯一可核对的 PCM 音频流。"));
    const auto s = streams.first().toObject();
    const auto codec = s.value("codec_name").toString();
    const auto frames = s.value("duration_ts").toInteger(-1);
    bool hasRate=false, hasBitRate=false;
    const auto rate = s.value("sample_rate").toString().toLongLong(&hasRate);
    const auto bitsPerSecond = s.value("bit_rate").toString().toLongLong(&hasBitRate);
    const auto channels=s.value("channels").toInteger(-1), bits=s.value("bits_per_sample").toInteger(-1);
    if ((codec!="pcm_u8" && codec!="pcm_s16le" && codec!="pcm_s24le" && codec!="pcm_s32le")
        || !hasRate || rate<=0 || rate>UINT32_MAX || !hasBitRate || bitsPerSecond<=0 || channels<=0 || channels>UINT16_MAX
        || (bits!=8 && bits!=16 && bits!=24 && bits!=32) || channels*(bits/8)!=extent.align
        || s.value("time_base").toString() != QStringLiteral("1/%1").arg(rate) || frames != extent.dataBytes/extent.align
        || bitsPerSecond!=rate*extent.align*8) return missing(text("音频流的时长或码率缺失，或与实际 PCM 数据不一致。"));
    return {PcmAudioStream{frames,rate,bitsPerSecond}, {}};
#else
    Q_UNUSED(path); Q_UNUSED(expectedSha256);
    return missing(text("此平台尚无受支持的本地音频属性读取器。"));
#endif
}

const IAudioMetadataReader &audioMetadataReader() {
    static const AudioReader reader;
    return reader;
}
} // namespace gxde::platform
