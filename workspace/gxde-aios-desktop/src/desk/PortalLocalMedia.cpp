#include "DeskStore.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QProcess>
#include <QTimer>
#include <utility>
#ifdef GXDE_PORTAL_MEDIA_DIR
#include <fcntl.h>
#include <signal.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace {
constexpr qint64 maxOutput = 20 * 1024 * 1024;
constexpr qint64 maxInput = 30 * 1024 * 1024;

QString processor()
{
#ifdef GXDE_PORTAL_MEDIA_DIR
    const QDir bin(QCoreApplication::applicationDirPath());
    return bin.absoluteFilePath(QStringLiteral(GXDE_PORTAL_MEDIA_DIR "/gxde-portal-media"));
#else
    return {};
#endif
}

// Bind local references to the file seen before consent, not merely its path.
// Service-owned blobs are instead bound by their immutable digest.
struct Original {
#ifdef GXDE_PORTAL_MEDIA_DIR
    struct stat info{};
    bool capture(const QString &path) {
        return ::lstat(QFile::encodeName(path).constData(), &info) == 0 && S_ISREG(info.st_mode);
    }
    bool matches(const struct stat &other) const {
        return info.st_dev == other.st_dev && info.st_ino == other.st_ino && info.st_size == other.st_size
            && info.st_ctim.tv_sec == other.st_ctim.tv_sec && info.st_ctim.tv_nsec == other.st_ctim.tv_nsec;
    }
    bool unchanged(const QString &path) const {
        Original current;
        return current.capture(path) && matches(current.info);
    }
    QByteArray read(const QString &path) const {
        const int fd = ::open(QFile::encodeName(path).constData(), O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
        if (fd < 0) return {};
        QFile file;
        if (!file.open(fd, QIODevice::ReadOnly, QFileDevice::AutoCloseHandle)) {
            ::close(fd);
            return {};
        }
        struct stat opened{};
        if (::fstat(fd, &opened) != 0 || !matches(opened)) return {};
        auto bytes = file.read(info.st_size + 1);
        if (file.error() != QFileDevice::NoError || bytes.size() != info.st_size || !unchanged(path)) return {};
        return bytes;
    }
#endif
};
} // namespace

class PortalMedia final : public QObject {
public:
    explicit PortalMedia(DeskStore *owner) : QObject(owner) {}
    ~PortalMedia() override { stop(); }

    void stop() {
        auto *child = std::exchange(process, nullptr);
        if (!child) return;
        child->disconnect(this);
        if (child->state() != QProcess::NotRunning) {
#ifdef GXDE_PORTAL_MEDIA_DIR
            // ffmpeg and the managed recognizer share this job's private session.
            if (child->processId() > 0) ::kill(-pid_t(child->processId()), SIGKILL);
#endif
            child->kill();
            // The job may be destroyed before Qt observes SIGKILL. Give a slow
            // child an independent lifetime rather than blocking the UI.
            child->waitForFinished(50);
            if (child->state() != QProcess::NotRunning) {
                child->setParent(QCoreApplication::instance());
                connect(child, &QProcess::stateChanged, child, [child](QProcess::ProcessState state) {
                    if (state == QProcess::NotRunning) child->deleteLater();
                });
                return;
            }
        }
        child->deleteLater();
    }

    void start(const QStringList &args, const QByteArray &bytes, std::function<void(int, QByteArray)> done) {
        const bool probe = bytes.isEmpty();
        process = new QProcess(this);
        auto *child = process;
        child->setStandardErrorFile(QProcess::nullDevice());
        child->setWorkingDirectory(QFileInfo(processor()).absolutePath());
        QProcessEnvironment environment;
        environment.insert("PATH", "/usr/bin:/bin");
        environment.insert("LANG", "C.UTF-8");
        child->setProcessEnvironment(environment);
#ifdef GXDE_PORTAL_MEDIA_DIR
        child->setUnixProcessParameters(QProcess::UnixProcessFlag::CreateNewSession
                                        | QProcess::UnixProcessFlag::CloseFileDescriptors);
#endif
        const auto finish = [this, child, done = std::move(done), probe](int code) {
            if (process != child) return;
            const auto limit = probe ? 4096 : maxOutput;
            QByteArray output;
            if (!code && child->bytesAvailable() <= limit) output = child->readAllStandardOutput();
            stop();
            done(code, std::move(output));
        };
        connect(child, &QProcess::finished, this, [finish](int code, QProcess::ExitStatus status) {
            finish(status == QProcess::NormalExit ? code : -1);
        });
        connect(child, &QProcess::errorOccurred, this, [finish](QProcess::ProcessError error) {
            if (error == QProcess::FailedToStart) finish(-1);
        });
        connect(child, &QProcess::readyReadStandardOutput, this, [child, finish, probe] {
            if (child->bytesAvailable() > (probe ? 4096 : maxOutput)) finish(-1);
        });
        QTimer::singleShot(probe ? 30000 : 150000, child, [owner = QPointer<PortalMedia>(this), finish] {
            if (owner) finish(-1);
        });
        child->start(processor(), args);
        if (!probe) child->write(bytes);
        child->closeWriteChannel();
    }

    QString id, key, kind;
    qint64 revision = -1;
    Original original;
    QVariantList actions;
    bool running = false;
    QProcess *process = nullptr;
};

QVariantList DeskStore::mediaActions() const
{
    return m_media ? m_media->actions : QVariantList{};
}

bool DeskStore::mediaRunning() const
{
    return m_media && m_media->running;
}

void DeskStore::cancelMedia()
{
    if (!mediaRunning()) return;
    m_media->stop();
    m_media->running = false;
    emit mediaChanged();
    emit notice(tr("已取消处理，未保存结果。"));
}

void DeskStore::inspectMedia(const QString &id)
{
#ifdef GXDE_PORTAL_MEDIA_DIR
    if (m_media && id == m_media->id && m_media->revision == portalRevision()) return;
    if (m_media) {
        auto *old = std::exchange(m_media, nullptr);
        old->stop();
        old->deleteLater();
        emit mediaChanged();
    }
    if (id.isEmpty() || !portalReady() || !QFileInfo(processor()).isExecutable()) return;
    const int index = itemIndex(id);
    if (index < 0) return;
    const auto &entry = m_entries.at(index);
    QString kind;
    if (entry.kind == "image" && !entry.inspectOnly) kind = "image";
    else if (entry.kind == "file" && !entry.inspectOnly && entry.mime.startsWith("audio/")) kind = "audio";
    else if (entry.kind == "file" && !entry.inspectOnly && entry.mime.startsWith("video/")) kind = "video";
    else return;
    if (entry.key.isEmpty() || !entry.payloadError.isEmpty()) return;
    Original original;
    if (entry.localReference && (!original.capture(entry.url.toLocalFile()) || !available(entry))) return;
    const auto size = entry.localReference ? original.info.st_size : entry.size;
    if (size <= 0) return;
    auto *job = m_media = new PortalMedia(this);
    job->original = original;
    job->id = id;
    job->key = entry.key;
    job->revision = portalRevision();
    job->kind = kind;
    const bool wav = entry.mime == "audio/wav" || entry.mime == "audio/x-wav" || entry.mime == "audio/vnd.wave";
    job->start({"probe", kind}, {}, [this, job, size, wav, name = entry.name](int code, const QByteArray &data) {
        if (code || m_media != job || job->revision != portalRevision()) return;
        const auto limits = QJsonDocument::fromJson(data).object();
        const auto add = [&](const QString &action, const QString &label, const QString &detail) {
            const auto limit = limits.value(action).toInteger();
            if (limit <= 0 || limit > maxInput) return;
            const auto reason = size > limit ? tr("%1：文件为 %2 字节，超过本机处理上限 %3 字节。")
                .arg(label).arg(size).arg(limit) : QString();
            job->actions.append(QVariantMap{{"itemId", job->id}, {"revision", job->revision}, {"name", name},
                {"action", action}, {"label", label}, {"detail", detail}, {"reason", reason}, {"limit", limit}});
        };
        if (job->kind == "image") {
            add("remove_background", tr("去除背景"), tr("使用本机离线模型识别主体并移除背景。另存透明 PNG 到暂存区，保留原图。"));
        } else {
            add("transcribe", tr("本地转写"), tr("仅在本机转写音轨（最长 120 秒）。结果可预览，不会自动发送。"));
            if (wav)
                add("extract_vocals", tr("提取人声"), tr("使用离线 Demucs 分离音乐人声（单声道或立体声 WAV，最长 120 秒）。可能有残留或失真。另存 WAV 到暂存区，保留原件。"));
        }
        if (!job->actions.isEmpty()) emit mediaChanged();
    });
#else
    Q_UNUSED(id);
#endif
}

void DeskStore::confirmMedia(const QString &id, const QString &action, qint64 revision)
{
#ifdef GXDE_PORTAL_MEDIA_DIR
    auto *job = m_media;
    if (!job || job->running || job->process || job->id != id || job->revision != revision
        || portalRevision() != revision || !requirePortal()) return;
    qint64 limit = 0;
    for (const auto &value : std::as_const(job->actions)) {
        const auto row = value.toMap();
        if (row.value("action").toString() == action && row.value("reason").toString().isEmpty())
            limit = row.value("limit").toLongLong();
    }
    if (!limit) return;
    job->running = true;
    emit mediaChanged();
    prepareItem(id, [this, job = QPointer<PortalMedia>(job), action, limit](bool ok) {
        if (!job || job != m_media || !job->running) return;
        const auto stale = [this] {
            inspectMedia({});
            fail(tr("所选原件或暂存区已变化，未采用处理结果。请重新选择文件。"));
        };
        const int index = itemIndex(job->id);
        if (!ok || index < 0 || portalRevision() != job->revision) return stale();
        const auto &entry = m_entries.at(index);
        const auto path = entry.url.toLocalFile();
        if (entry.key != job->key || (!entry.localReference && !job->original.capture(path))
            || job->original.info.st_size <= 0 || job->original.info.st_size > limit) return stale();
        const auto bytes = job->original.read(path);
        if (bytes.isEmpty()) return stale();
        const auto hash = QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
        if (!entry.localReference && hash != job->key) return stale();
        job->start({"run", job->kind, action, hash}, bytes, [this, job, path, action, stale](int code, const QByteArray &output) {
            if (job != m_media) return;
            job->running = false;
            emit mediaChanged();
            const int pos = itemIndex(job->id);
            if (pos < 0 || portalRevision() != job->revision || m_entries.at(pos).key != job->key
                || !job->original.unchanged(path)) return stale();
            if (code || output.isEmpty()) {
                if (code == 75) fail(tr("超过本机处理器的文件大小或时长上限，未截断原件。"));
                else if (code == 66) fail(tr("未识别到可分离的主体，原图未改变。"));
                else if (code == 67) fail(tr("未识别到语音，未生成转写结果。"));
                else if (code == 68) fail(tr("需要 16–48 kHz、16 位 PCM 单声道或立体声 WAV（至少 0.25 秒）。"));
                else if (code == 69 && action == "remove_background") fail(tr("本机去背景模型或推理依赖不可用，原图未改变。"));
                else if (code == 69) fail(tr("离线人声模型或依赖缺失、损坏或不兼容。请重新安装媒体组件；不会联网下载。"));
                else fail(tr("本机处理失败。请检查文件格式和已安装的处理组件。"));
                return;
            }
            if (action == "transcribe") {
                if (output.size() > 1024 * 1024 || !output.isValidUtf8() || output.trimmed().isEmpty()) {
                    fail(tr("转写结果无效。"));
                    return;
                }
                emit textResult(tr("本地转写"), QString::fromUtf8(output));
                return;
            }
            const bool image = action == "remove_background";
            if (image ? !output.startsWith("\x89PNG\r\n\x1a\n")
                      : !(output.size() >= 44 && output.startsWith("RIFF") && output.sliced(8, 4) == "WAVE")) {
                fail(tr("处理结果格式无效，未保存。"));
                return;
            }
            const auto base = QFileInfo(m_entries.at(pos).name).completeBaseName().left(200);
            const QVariantMap attachment{{"name", base + (image ? "-transparent.png" : "-vocals.wav")},
                {"mime", image ? "image/png" : "audio/wav"}, {"data", output}};
            addAttachments({attachment});
        });
    });
#else
    Q_UNUSED(id);
    Q_UNUSED(action);
    Q_UNUSED(revision);
#endif
}
