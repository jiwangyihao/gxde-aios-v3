#include "LinkDownload.h"

#include <QDir>
#include <QFileDevice>
#include <QFileInfo>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QPointer>
#include <QSaveFile>
#include <QTemporaryFile>
#include <QUuid>

#include <cerrno>
#include <filesystem>
#include <memory>
#include <system_error>
#include <utility>

#ifdef Q_OS_LINUX
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

namespace {
constexpr qint64 ReadBufferSize = 256 * 1024;
constexpr int TransferTimeoutMs = 30 * 1000;
constexpr int MaximumRedirects = 10;
constexpr qsizetype MaximumSuggestedNameBytes = 180;

bool unsafeNameCharacter(QChar character)
{
    return character.category() == QChar::Other_Control
        || character.category() == QChar::Other_Format
        || QStringView(u"<>:\"/\\|?*").contains(character);
}

bool reservedName(const QString &name)
{
    QStringView stem(name);
    const qsizetype dot = stem.indexOf(u'.');
    if (dot >= 0)
        stem = stem.first(dot);
    stem = stem.trimmed();
    for (const QStringView reserved : {QStringView(u"CON"), QStringView(u"PRN"),
             QStringView(u"AUX"), QStringView(u"NUL"), QStringView(u"CLOCK$"),
             QStringView(u"CONIN$"), QStringView(u"CONOUT$")}) {
        if (stem.compare(reserved, Qt::CaseInsensitive) == 0)
            return true;
    }
    if (stem.size() != 4
        || (stem.first(3).compare(QStringView(u"COM"), Qt::CaseInsensitive) != 0
            && stem.first(3).compare(QStringView(u"LPT"), Qt::CaseInsensitive) != 0))
        return false;
    const QChar digit = stem.at(3);
    return (digit >= u'1' && digit <= u'9')
        || digit == u'¹' || digit == u'²' || digit == u'³';
}

bool safeFileName(const QString &name)
{
    if (name.isEmpty() || name == QStringLiteral(".") || name == QStringLiteral("..")
        || name.endsWith(u'.') || name.back().isSpace() || reservedName(name))
        return false;
    for (const QChar character : name) {
        if (unsafeNameCharacter(character))
            return false;
    }
    return true;
}

std::error_code publishNoReplace(const std::filesystem::path &source,
                                 const std::filesystem::path &target, bool &moved)
{
    moved = false;
#if defined(Q_OS_LINUX) && defined(SYS_renameat2)
    if (::syscall(SYS_renameat2, AT_FDCWD, source.c_str(), AT_FDCWD, target.c_str(), RENAME_NOREPLACE) == 0) {
        moved = true;
        return {};
    }
    const int code = errno;
    if (code != ENOSYS && code != EINVAL && code != EOPNOTSUPP)
        return {code, std::generic_category()};
#endif
    // Unsupported no-replace rename may fall back to an atomic hard link, never a copy.
    std::error_code error;
    std::filesystem::create_hard_link(source, target, error);
    return error;
}

bool successStatus(int status)
{
    // No Range was requested, so a partial response is not a complete download.
    return status >= 200 && status < 300 && status != 206;
}

bool redirectStatus(int status)
{
    return status == 301 || status == 302 || status == 303 || status == 307 || status == 308;
}
} // namespace

class LinkDownload::Transfer final : public QObject {
public:
    Transfer(LinkDownload *owner, const QString &path, Destination destination)
        : QObject(owner), m_owner(owner), m_path(path), m_destination(destination)
    {
    }

    ~Transfer() override
    {
        releaseReply();
    }

    const QString id = QUuid::createUuid().toString(QUuid::WithoutBraces);
    const QString &path() const { return m_path; }

    void cancel() { settle(&LinkDownload::cancelled, m_path); }

    void start(const QUrl &url)
    {
        bool opened;
        if (m_destination == LinkDownload::Destination::Replace) {
            auto file = std::make_unique<QSaveFile>(m_path);
            file->setDirectWriteFallback(false);
            opened = file->open(QIODevice::WriteOnly);
            m_output = std::move(file);
        } else {
            auto file = std::make_unique<QTemporaryFile>(
                QDir(QFileInfo(m_path).absolutePath()).filePath(QStringLiteral(".gxde-download-XXXXXX")));
            opened = file->open();
            m_output = std::move(file);
        }
        if (!opened) {
            fail(QStringLiteral("无法在目标目录创建临时文件：%1").arg(m_output->errorString()));
            return;
        }
        if (m_destination == LinkDownload::Destination::Replace && QFileInfo(m_path).isSymLink()) {
            fail(QStringLiteral("目标已变为符号链接；未替换文件，请重新选择保存路径。"));
            return;
        }
        request(url);
        m_owner->m_active.append(this);
        emit m_owner->activeDownloadsChanged();
    }

private:
    void request(const QUrl &url)
    {
        QNetworkRequest request(url);
        // Follow manually so every hop is checked before any request is sent.
        request.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
        request.setAttribute(QNetworkRequest::CacheLoadControlAttribute, QNetworkRequest::AlwaysNetwork);
        request.setAttribute(QNetworkRequest::CacheSaveControlAttribute, false);
        request.setTransferTimeout(TransferTimeoutMs);
        auto *reply = m_owner->m_network->get(request);
        m_reply = reply;
        reply->setReadBufferSize(ReadBufferSize);
        connect(reply, &QIODevice::readyRead, this, [this, reply] {
            if (m_reply == reply) drain();
        });
        connect(reply, &QNetworkReply::finished, this, [this, reply] {
            if (m_reply == reply) finish();
        });
    }

    bool drain()
    {
        const int status = m_reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        const bool saveBody = successStatus(status);
        if ((!saveBody && !redirectStatus(status))
            || (saveBody && m_reply->hasRawHeader(QByteArrayLiteral("Content-Range")))) {
            fail(QStringLiteral("HTTP %1：服务器未返回完整文件。").arg(status));
            return false;
        }
        char buffer[64 * 1024];
        while (m_reply->bytesAvailable() > 0) {
            const qint64 count = m_reply->read(buffer, sizeof(buffer));
            if (count < 0) {
                fail(QStringLiteral("网络读取失败：%1").arg(m_reply->errorString()));
                return false;
            }
            if (count == 0)
                break;
            // A redirect body must be drained, but is never part of the saved file.
            if (!saveBody)
                continue;
            if (m_output->write(buffer, count) != count) {
                fail(QStringLiteral("临时文件写入不完整：%1").arg(m_output->errorString()));
                return false;
            }
            m_received += count;
        }
        return true;
    }

    void finish()
    {
        const int status = m_reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        if (m_reply->error() != QNetworkReply::NoError) {
            const QString reason = m_reply->errorString();
            fail(status >= 400 ? QStringLiteral("HTTP %1：%2").arg(status).arg(reason)
                               : QStringLiteral("网络请求失败：%1").arg(reason));
            return;
        }
        if (redirectStatus(status)) {
            const QUrl location = m_reply->attribute(QNetworkRequest::RedirectionTargetAttribute).toUrl();
            const QUrl target = m_reply->url().resolved(location);
            if (location.isEmpty() || !LinkDownload::supports(target)) {
                fail(QStringLiteral("重定向地址无效；仅允许不含凭据的 HTTP(S) 地址。"));
                return;
            }
            if (m_reply->url().scheme() == QStringLiteral("https")
                && target.scheme() != QStringLiteral("https")) {
                fail(QStringLiteral("不允许从 HTTPS 重定向到不安全的 HTTP 地址。"));
                return;
            }
            if (++m_redirects > MaximumRedirects) {
                fail(QStringLiteral("重定向次数过多。"));
                return;
            }
            releaseReply();
            request(target);
            return;
        }
        if (!drain())
            return;
        bool hasLength = false;
        const qint64 expected = m_reply->header(QNetworkRequest::ContentLengthHeader).toLongLong(&hasLength);
        // Qt removes the wire length when it transparently decompresses a response.
        if (hasLength && expected >= 0
            && !m_reply->attribute(QNetworkRequest::OriginalContentLengthAttribute).isValid()
            && m_received != expected) {
            fail(QStringLiteral("下载内容不完整：应有 %1 字节，实际收到 %2 字节。").arg(expected).arg(m_received));
            return;
        }
        if (m_destination == LinkDownload::Destination::Replace) {
            if (!m_output->flush()) {
                fail(QStringLiteral("临时文件刷新失败：%1").arg(m_output->errorString()));
                return;
            }
            if (QFileInfo(m_path).isSymLink()) {
                fail(QStringLiteral("目标已变为符号链接；未替换文件，请重新选择保存路径。"));
                return;
            }
            if (!static_cast<QSaveFile *>(m_output.get())->commit()) {
                fail(QStringLiteral("无法原子替换目标文件：%1").arg(m_output->errorString()));
                return;
            }
            settle(&LinkDownload::saved, m_path);
            return;
        }
        publishNewFile();
    }

    void publishNewFile()
    {
        auto *temporary = static_cast<QTemporaryFile *>(m_output.get());
        // Materialize before closing; collision retries retain this sibling source.
        const QString temporaryPath = temporary->fileName();
        if (temporaryPath.isEmpty()) {
            fail(QStringLiteral("无法为临时文件创建路径：%1").arg(temporary->errorString()));
            return;
        }
        if (!temporary->flush()) {
            fail(QStringLiteral("临时文件刷新失败：%1").arg(temporary->errorString()));
            return;
        }
        temporary->close();
        if (temporary->error() != QFileDevice::NoError) {
            fail(QStringLiteral("临时文件关闭失败：%1").arg(temporary->errorString()));
            return;
        }
        const auto source = QFileInfo(temporaryPath).filesystemFilePath();
        QString candidate = m_path;
        const QFileInfo target(m_path);
        const QString name = target.fileName();
        const qsizetype dot = name.lastIndexOf(u'.');
        const QString stem = dot > 0 ? name.first(dot) : name;
        const QString extension = dot > 0 ? name.sliced(dot) : QString();
        const QDir directory(target.absolutePath());
        quint64 number = 0;
        for (;;) {
            bool moved = false;
            const std::error_code error = publishNoReplace(source, QFileInfo(candidate).filesystemFilePath(), moved);
            if (!error) {
                // A rename vacates the source name; never remove a later occupant.
                // A hard link leaves the source for QTemporaryFile to clean up.
                if (moved)
                    temporary->setAutoRemove(false);
                settle(&LinkDownload::saved, candidate);
                return;
            }
            if (m_destination != LinkDownload::Destination::AutoRename || error != std::errc::file_exists) {
                fail(QStringLiteral("无法原子保存为新文件：%1；未覆盖任何文件。")
                         .arg(QString::fromLocal8Bit(error.message().c_str())));
                return;
            }
            candidate = directory.filePath(QStringLiteral("%1 (%2)%3").arg(stem).arg(++number).arg(extension));
        }
    }

    void releaseReply()
    {
        if (!m_reply)
            return;
        QNetworkReply *reply = m_reply.data();
        m_reply.clear();
        disconnect(reply, nullptr, this, nullptr);
        if (!reply->isFinished())
            reply->abort();
        reply->deleteLater();
    }

    void settle(void (LinkDownload::*outcome)(const QString &), QString value)
    {
        QPointer<LinkDownload> owner(m_owner);
        releaseReply(); // Disconnect before abort: abort can emit finished synchronously.
        m_output.reset();
        deleteLater();
        if (owner->m_active.removeOne(this))
            emit owner->activeDownloadsChanged();
        if (owner)
            (owner.data()->*outcome)(value);
    }

    void fail(const QString &reason) { settle(&LinkDownload::failed, reason); }

    LinkDownload *m_owner;
    QString m_path;
    LinkDownload::Destination m_destination;
    QPointer<QNetworkReply> m_reply;
    std::unique_ptr<QFileDevice> m_output;
    qint64 m_received = 0;
    int m_redirects = 0;
};

LinkDownload::LinkDownload(QObject *parent)
    : QObject(parent), m_network(new QNetworkAccessManager(this))
{
}

LinkDownload::~LinkDownload()
{
    // Disconnect live replies before QObject destroys the shared network manager.
    qDeleteAll(m_active);
}

QVariantList LinkDownload::activeDownloads() const
{
    QVariantList jobs;
    jobs.reserve(m_active.size());
    for (const Transfer *job : m_active)
        jobs.append(QVariantMap{{QStringLiteral("id"), job->id}, {QStringLiteral("path"), job->path()}});
    return jobs;
}

void LinkDownload::cancel(const QString &id)
{
    for (auto *job : std::as_const(m_active)) {
        if (job->id == id) {
            job->cancel();
            return;
        }
    }
}

bool LinkDownload::supports(const QUrl &url)
{
    return url.isValid() && !url.host().isEmpty()
        && (url.scheme() == QStringLiteral("http") || url.scheme() == QStringLiteral("https"))
        && !url.authority(QUrl::FullyEncoded).contains(u'@');
}

QString LinkDownload::suggestedName(const QUrl &url)
{
    QString name = supports(url) ? url.fileName(QUrl::FullyDecoded) : QString();
    for (QChar &character : name) {
        if (unsafeNameCharacter(character))
            character = u'_';
    }
    qsizetype begin = 0;
    qsizetype end = name.size();
    while (begin < end && (name.at(begin) == u'.' || name.at(begin).isSpace()))
        ++begin;
    while (end > begin && (name.at(end - 1) == u'.' || name.at(end - 1).isSpace()))
        --end;
    if (begin != 0 || end != name.size())
        name = name.sliced(begin, end - begin);
    const QByteArray encoded = name.toUtf8();
    if (encoded.size() > MaximumSuggestedNameBytes) {
        qsizetype length = MaximumSuggestedNameBytes;
        while ((static_cast<unsigned char>(encoded.at(length)) & 0xc0) == 0x80)
            --length;
        name = QString::fromUtf8(encoded.constData(), length);
        while (!name.isEmpty() && (name.back() == u'.' || name.back().isSpace()))
            name.chop(1);
    }
    if (name.isEmpty())
        return QStringLiteral("download");
    if (reservedName(name))
        name.prepend(u'_');
    return name;
}

void LinkDownload::start(const QUrl &url, const QString &absolutePath, Destination destination)
{
    if (!supports(url)) {
        emit failed(QStringLiteral("仅支持不含用户名或密码的有效 HTTP(S) 下载地址。"));
        return;
    }
    const QFileInfo target(absolutePath);
    if (absolutePath.isEmpty() || absolutePath.contains(u'\0')
        || !QDir::isAbsolutePath(absolutePath) || !target.isNativePath()
        || !safeFileName(target.fileName())) {
        emit failed(QStringLiteral("请选择本机的有效绝对文件路径，文件名不能包含不安全字符。"));
        return;
    }
    if (!QFileInfo(target.absolutePath()).isDir()) {
        emit failed(QStringLiteral("目标目录不存在或不是本机目录。"));
        return;
    }
    if (destination == Destination::NewFile && (target.exists() || target.isSymLink())) {
        emit failed(QStringLiteral("目标文件已存在或是链接；未覆盖，请重新选择保存路径。"));
        return;
    }
    if (destination == Destination::Replace
        && (target.isSymLink() || (target.exists() && !target.isFile()))) {
        emit failed(QStringLiteral("不能替换目录、链接或特殊文件；请选择普通文件路径。"));
        return;
    }
    (new Transfer(this, target.absoluteFilePath(), destination))->start(url);
}
