#include "DeskStore.h"
#include "FactoryFile.h"
#include "LinkDownload.h"
#include "PortalStagingClient.h"
#include "input/SelectedFilePolicy.h"
#include "platform/DesktopServices.h"
#include "preferences/PreferenceTargetFile.h"
#include <gxde_platform/audio_metadata.h>
#include <gxde_portal/local_file_opener.h>
#ifdef GXDE_DESKTOP_WINDOW_GRID
#include <gxde_portal/window_grid_session.h>
#endif

#include <QBuffer>
#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QFutureWatcher>
#include <QImage>
#include <QImageReader>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QMimeData>
#include <QMessageAuthenticationCode>
#include <QMimeDatabase>
#include <QPromise>
#include <QRegularExpression>
#include <QRandomGenerator>
#include <QSaveFile>
#include <QSet>
#include "platform/DesktopDataPaths.h"
#include <QStandardPaths>
#include <QStringDecoder>
#include <QThreadPool>
#include <QTimer>
#include <QUuid>
#include <unicode/ubrk.h>

#include <algorithm>
#include <limits>
#include <cstring>
#include <utility>
#if defined(Q_OS_UNIX)
#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#elif defined(Q_OS_WIN)
#include <qt_windows.h>
#endif

namespace {
using FactoryFile::maximumImageBytes;
constexpr qint64 maximumOriginalBytes = 30 * 1024 * 1024;
constexpr qint64 maximumStageBytes = 30 * 1024 * 1024;
constexpr qint64 maximumTextBytes = 1024 * 1024;
const QString localReferenceType = QStringLiteral("application/vnd.gxde.portal-local-reference+json");

#if defined(Q_OS_UNIX)
QString nativeParentIdentity(const QString &path, bool requireMissing)
{
    const QByteArray nativePath = QFile::encodeName(path);
    struct stat leaf {};
    const int result = ::lstat(nativePath.constData(), &leaf);
    // Never follow a dangling symlink or confuse access/I/O errors with absence.
    if (requireMissing ? result == 0 || errno != ENOENT : result != 0)
        return {};

    const QFileInfo file(path);
    const QFileInfo parent(file.absolutePath());
    // Admitted native paths are canonical; substituted parent symlinks are uncertain.
    if (parent.canonicalFilePath() != parent.absoluteFilePath())
        return {};
    const QByteArray parentPath = QFile::encodeName(parent.absoluteFilePath());
    const int directory = ::open(parentPath.constData(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (directory < 0)
        return {};
    const QByteArray name = QFile::encodeName(file.fileName());
    struct stat opened {}, current {};
    QString identity;
    // Opening the directory required read access; the actual fstatat below also requires traversal.
    if (::fstat(directory, &opened) == 0 && opened.st_ino != 0) {
        const int leafResult = ::fstatat(directory, name.constData(), &leaf, AT_SYMLINK_NOFOLLOW);
        const bool matches = requireMissing ? leafResult != 0 && errno == ENOENT : leafResult == 0;
        // Also reject a parent that was removed/replaced during this observation.
        if (matches && ::lstat(parentPath.constData(), &current) == 0 && S_ISDIR(current.st_mode)
            && current.st_dev == opened.st_dev && current.st_ino == opened.st_ino)
            identity = QStringLiteral("unix:%1:%2").arg(qulonglong(opened.st_dev)).arg(qulonglong(opened.st_ino));
    }
    ::close(directory);
    return identity;
}
#elif defined(Q_OS_WIN)
QString nativeParentIdentity(const QString &path, bool requireMissing)
{
    const QString nativePath = QDir::toNativeSeparators(path);
    const auto leafMatches = [&] {
        // GetFileAttributes reports the reparse entry itself, including a dangling link.
        const DWORD attributes = ::GetFileAttributesW(reinterpret_cast<LPCWSTR>(nativePath.utf16()));
        return requireMissing ? attributes == INVALID_FILE_ATTRIBUTES && ::GetLastError() == ERROR_FILE_NOT_FOUND
                              : attributes != INVALID_FILE_ATTRIBUTES;
    };
    if (!leafMatches())
        return {};
    const QFileInfo file(path);
    const QFileInfo parent(file.absolutePath());
    if (parent.canonicalFilePath() != parent.absoluteFilePath())
        return {};
    const QString parentPath = QDir::toNativeSeparators(parent.absoluteFilePath());
    const auto openParent = [&] {
        return ::CreateFileW(reinterpret_cast<LPCWSTR>(parentPath.utf16()),
                             FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY | FILE_TRAVERSE,
                             FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
                             FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    };
    const auto knownDirectory = [](const BY_HANDLE_FILE_INFORMATION &info) {
        return (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)
            && !(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT);
    };
    const HANDLE directory = openParent();
    if (directory == INVALID_HANDLE_VALUE)
        return {};
    BY_HANDLE_FILE_INFORMATION opened {}, current {};
    QString identity;
    if (::GetFileInformationByHandle(directory, &opened) && knownDirectory(opened)
        && (opened.nFileIndexHigh != 0 || opened.nFileIndexLow != 0) && leafMatches()) {
        const HANDLE checked = openParent();
        if (checked != INVALID_HANDLE_VALUE) {
            if (::GetFileInformationByHandle(checked, &current) && knownDirectory(current)
                && current.dwVolumeSerialNumber == opened.dwVolumeSerialNumber
                && current.nFileIndexHigh == opened.nFileIndexHigh && current.nFileIndexLow == opened.nFileIndexLow)
                identity = QStringLiteral("win:%1:%2:%3").arg(qulonglong(opened.dwVolumeSerialNumber))
                               .arg(qulonglong(opened.nFileIndexHigh)).arg(qulonglong(opened.nFileIndexLow));
            ::CloseHandle(checked);
        }
    }
    ::CloseHandle(directory);
    return identity;
}
#else
QString nativeParentIdentity(const QString &, bool)
{
    // Without a native directory witness, retention is the only safe outcome.
    return {};
}
#endif

bool confirmedMissingLeaf(const QString &path, const QString &observedParent)
{
    // Unknown (including legacy) identities are not backfilled from a missing path.
    return !observedParent.isEmpty() && nativeParentIdentity(path, true) == observedParent;
}

bool registeredFactoryType(const QString &mime)
{
    if (mime == QStringLiteral("application/x-yaml")) return true;
    const auto type = QMimeDatabase().mimeTypeForName(mime);
    if (!type.isValid() || type.isDefault()) return false;
    const auto suffixes = type.suffixes();
    if (mime.startsWith(QStringLiteral("text/"))) return !suffixes.isEmpty();
    static const QSet<QString> supported = [] {
        const auto names = QStringLiteral("jpg jpeg png gif webp svg bmp tif tiff avif heic ico mp3 flac wav ogg oga m4a aac opus wma "
                                          "mp4 mkv webm avi mov flv m4v ts pdf doc docx xls xlsx ppt pptx odt ods txt md rtf epub "
                                          "zip 7z rar tar gz bz2 xz zst deb rpm apk iso json xml html htm js css py c cpp h sh go rs java yaml yml").split(u' ');
        return QSet<QString>(names.cbegin(), names.cend());
    }();
    return std::any_of(suffixes.cbegin(), suffixes.cend(), [](const QString &s) { return supported.contains(s); });
}

// A file URI supplies a name, not a MIME declaration. Printable bytes do not turn
// an unmapped name into text; a binary suffix alone does not prove an image or PDF.
QString fileReferenceMime(const QString &name, const QMimeType &content)
{
    if (content.name().startsWith(QStringLiteral("image/"))) return content.name();
    const QString named = SelectedFilePolicy::mimeForLocalName(name);
    if (named.startsWith(QStringLiteral("text/")) || named == QStringLiteral("application/json")
        || named == QStringLiteral("application/xml") || named == QStringLiteral("application/x-yaml")
        || named == QStringLiteral("application/javascript")) return named;
    const auto type = QMimeDatabase().mimeTypeForName(named);
    if (!named.startsWith(QStringLiteral("image/")) && type.isValid() && !type.isDefault()
        && content.isValid() && !content.isDefault() && (content.inherits(type.name()) || type.inherits(content.name())))
        return named;
    return QStringLiteral("application/octet-stream");
}

bool offers(const QVariantList &actions, const QString &id)
{
    return std::any_of(actions.cbegin(), actions.cend(), [&id](const QVariant &value) {
        const auto item = value.toMap();
        return item.value(QStringLiteral("id")).toString() == id && item.value(QStringLiteral("enabled")).toBool();
    });
}

bool singleFileAction(const QString &action)
{
    return action == QStringLiteral("inspect_file") || action == QStringLiteral("save_as");
}


QString fileDigest(QFile &file, qint64 expectedSize, QString &error)
{
    QCryptographicHash hash(QCryptographicHash::Sha256);
    char buffer[64 * 1024];
    qint64 total = 0;
    for (;;) {
        const qint64 count = file.read(buffer, sizeof(buffer));
        if (count < 0) {
            error = QStringLiteral("原件读取失败：%1").arg(file.errorString());
            return {};
        }
        if (count == 0)
            break;
        total += count;
        if (total > expectedSize) {
            error = QStringLiteral("原件大小已改变，未使用不完整的内容。");
            return {};
        }
        hash.addData(QByteArrayView(buffer, count));
    }
    if (total != expectedSize) {
        error = QStringLiteral("无法完整读取原件，原件大小已改变。");
        return {};
    }
    return QString::fromLatin1(hash.result().toHex());
}

QString newId()
{
    return QUuid::createUuid().toString(QUuid::WithoutBraces);
}

bool isLink(const QString &text)
{
    const QUrl url(text.trimmed(), QUrl::StrictMode);
    return url.isValid() && ((url.scheme() == QStringLiteral("https")
                             || url.scheme() == QStringLiteral("http"))
                                ? !url.host().isEmpty()
                                : url.scheme() == QStringLiteral("mailto") && !url.path().isEmpty());
}

QString decodedThunderTarget(QStringView original)
{
    constexpr QStringView prefix = u"thunder://";
    const QStringView trimmed = original.trimmed();
    if (!trimmed.startsWith(prefix, Qt::CaseInsensitive)) return {};
    // The case-sensitive payload occupies the URI authority. Do not round-trip it through QUrl.
    auto token = trimmed.sliced(prefix.size()).toLatin1();
    token.replace('-', '+').replace('_', '/');
    const auto decoded = QByteArray::fromBase64Encoding(token, QByteArray::AbortOnBase64DecodingErrors);
    if (!decoded || decoded.decoded.isEmpty()) return {};
    const auto padding = token.endsWith('=') ? QByteArray::KeepTrailingEquals : QByteArray::OmitTrailingEquals;
    if (decoded.decoded.toBase64(padding) != token) return {};
    QByteArrayView bytes(decoded.decoded);
    if (bytes.startsWith("AA")) {
        if (!bytes.endsWith("ZZ")) return {};
        bytes = bytes.sliced(2, bytes.size() - 4);
    }
    QStringDecoder utf8(QStringDecoder::Utf8, QStringDecoder::Flag::Stateless | QStringDecoder::Flag::ConvertInitialBom);
    const QString target = utf8(bytes);
    if (utf8.hasError() || std::any_of(target.cbegin(), target.cend(), [](QChar c) {
            return c.isSpace() || c.category() == QChar::Other_Control || c == u'\\';
        })) return {};
    const QUrl url(target, QUrl::StrictMode);
    if (!url.isValid() || url.host().isEmpty() || !url.userInfo().isEmpty()
        || (url.scheme() != u"http" && url.scheme() != u"https" && url.scheme() != u"ftp")) return {};
    return target;
}

QStringView withoutProseTail(QStringView candidate)
{
    constexpr QStringView punctuation = u".,;:!?";
    constexpr QStringView opening = u"([{", closing = u")]}";
    qsizetype excess[] = {-1, -1, -1};
    while (!candidate.isEmpty()) {
        const QChar last = candidate.back();
        if (!punctuation.contains(last)) {
            const auto index = closing.indexOf(last);
            if (index < 0) break;
            // Count only a delimiter found at the tail. Never strip balanced path or IPv6 delimiters.
            auto &extra = excess[index];
            if (extra < 0) extra = qMax(qsizetype(0), candidate.count(last) - candidate.count(opening[index]));
            if (extra == 0) break;
            --extra;
        }
        candidate.chop(1);
    }
    return candidate;
}

QString extractedLinks(const QString &text)
{
    static const QRegularExpression candidates(QStringLiteral(
        R"((https?://|www\.)[^\s<>"'\x{3000}，。；：！？、（）【】《》]+|(?<![\p{L}\p{N}._%+\-])[\p{L}\p{N}._%+\-]+@[\p{L}\p{N}.\-]+\.[\p{L}]{2,})"),
        QRegularExpression::CaseInsensitiveOption);
    QSet<QStringView> seen;
    QString result;
    auto matches = candidates.globalMatch(text);
    while (matches.hasNext()) {
        const auto match = matches.next();
        auto value = match.capturedView();
        if (match.hasCaptured(1)) {
            value = withoutProseTail(value);
            if (value.size() <= match.capturedLength(1)) continue;
            QString address;
            if (value.startsWith(u"www.", Qt::CaseInsensitive)) address = QStringLiteral("http://");
            address += value;
            if (!isLink(address)) continue; // Parse locally; never open or normalize the returned spelling.
        }
        if (seen.contains(value)) continue;
        seen.insert(value);
        if (!result.isEmpty()) result += u'\n';
        result += value;
    }
    return result;
}

QString textName(const QString &text)
{
    const QString firstLine = text.section(u'\n', 0, 0).simplified();
    return firstLine.isEmpty() ? QStringLiteral("文本片段") : firstLine.left(100);
}

QString escapedMarkdown(QString value)
{
    value.replace(u'\\', QStringLiteral("\\\\"));
    value.replace(u'[', QStringLiteral("\\["));
    value.replace(u']', QStringLiteral("\\]"));
    return value;
}

class OriginalMimeData final : public QMimeData
{
public:
    OriginalMimeData(QUrl url, QString mime, bool exposeBytes, QString digest, qint64 size)
        : m_url(std::move(url)), m_mime(std::move(mime)), m_exposeBytes(exposeBytes),
          m_digest(std::move(digest)), m_size(size)
    {
        setUrls({m_url});
        setText(m_url.toLocalFile());
    }

    QStringList formats() const override
    {
        QStringList result = QMimeData::formats();
        if (m_exposeBytes && !result.contains(m_mime))
            result.append(m_mime);
        if (m_mime.startsWith(QStringLiteral("image/")))
            result.append(QStringLiteral("application/x-qt-image"));
        return result;
    }

    bool hasFormat(const QString &format) const override
    {
        return (m_exposeBytes && format == m_mime)
            || (m_mime.startsWith(QStringLiteral("image/"))
                && format == QStringLiteral("application/x-qt-image"))
            || QMimeData::hasFormat(format);
    }

protected:
    QVariant retrieveData(const QString &format, QMetaType type) const override
    {
        if ((m_exposeBytes && format == m_mime)
            || (m_mime.startsWith(QStringLiteral("image/"))
                && format == QStringLiteral("application/x-qt-image"))) {
            if (!m_loaded) {
                QFile file(m_url.toLocalFile());
                if (file.open(QIODevice::ReadOnly) && file.size() == m_size) {
                    m_bytes = file.read(m_size + 1);
                    if (file.error() != QFileDevice::NoError || m_bytes.size() != m_size
                        || (!m_digest.isEmpty() && QString::fromLatin1(
                            QCryptographicHash::hash(m_bytes, QCryptographicHash::Sha256).toHex()) != m_digest))
                        m_bytes.clear();
                }
                m_loaded = true;
            }
            if (format == QStringLiteral("application/x-qt-image"))
                return QImage::fromData(m_bytes);
            return m_bytes;
        }
        return QMimeData::retrieveData(format, type);
    }

private:
    QUrl m_url;
    QString m_mime;
    bool m_exposeBytes;
    QString m_digest;
    qint64 m_size;
    mutable bool m_loaded = false;
    mutable QByteArray m_bytes;
};
}

void DeskStore::Entry::classifyText()
{
    decodedTarget = decodedThunderTarget(text);
    const bool link = !decodedTarget.isEmpty() || isLink(text);
    kind = link ? QStringLiteral("link") : QStringLiteral("text");
    // Older desktop rows used the URL's first line as the label. Keep explicit titles.
    if (link && (name.isEmpty() || name == text || name == textName(text))) {
        const QUrl target(decodedTarget.isEmpty() ? text.trimmed() : decodedTarget, QUrl::StrictMode);
        name = target.fileName(QUrl::FullyDecoded);
        if (name.isEmpty() || name.size() > 1024 || std::any_of(name.cbegin(), name.cend(), [](QChar c) {
                return c.category() == QChar::Other_Control || c.category() == QChar::Other_Format;
            })) name = target.host();
    }
    if (name.isEmpty()) name = textName(text);
}

void DeskStore::Entry::classifyFactory()
{
    inspectOnly = (kind == QStringLiteral("file") || kind == QStringLiteral("image")) && !registeredFactoryType(mime);
    if (inspectOnly) kind = QStringLiteral("file"); // A legacy image hint is not a decoder grant.
}

bool DeskStore::Entry::audioCandidate() const
{
    // A filename can offer inspection, never a duration or a bitrate.
    return kind == QStringLiteral("file") && (mime.startsWith("audio/") || (inspectOnly
        && QMimeDatabase().mimeTypeForFile(name, QMimeDatabase::MatchExtension).name().startsWith("audio/")));
}

DeskStore::DeskStore(const QString &storageDirectory, QObject *parent)
    : QObject(parent), m_directory(QDir(storageDirectory).absolutePath())
{
    load();
}

bool DeskStore::hasPortalSnapshot() const
{
    return m_portal && m_portal->revision() >= 0;
}

bool DeskStore::portalReady() const
{
    return m_portal && m_portal->ready();
}

bool DeskStore::portalBusy() const
{
    return m_staging || !m_loadingOriginal.isEmpty() || (m_portal && m_portal->busy());
}

qint64 DeskStore::portalRevision() const
{
    return portalReady() ? m_portal->revision() : -1;
}

bool DeskStore::requirePortal()
{
    if (!portalReady()) return fail(tr("本机暂存服务未就绪。请连接后刷新暂存区。"));
    if (portalBusy()) return fail(tr("暂存区正忙。请等当前操作结束。"));
    return true;
}

void DeskStore::clearProjection()
{
    ++m_projectionEpoch;
    inspectMedia({});
    cancelSpeechPreparation();
    m_entries.clear();
    m_drag = {};
    m_originalQueue.clear();
    m_loadingOriginal.clear();
    m_refreshRequested = false;
    m_originalChecks.clear();
    auto waiters = std::move(m_originalWaiters);
    m_originalWaiters.clear();
    for (auto &callbacks : waiters)
        for (auto &callback : callbacks) callback(false);
    if (m_staging) {
        m_staging = false;
        const auto token = std::exchange(m_stagingToken, {});
        const bool unconfirmed = std::exchange(m_stagingSubmitted, false);
        emit attachmentsStageFailed(token, unconfirmed
            ? tr("保存结果未确认，请刷新暂存区核对。")
            : tr("未提交。%1").arg(tr("暂存连接已更改。请重连本机服务，再刷新暂存区。")), unconfirmed);
    }
    emit itemsChanged();
    emit portalStateChanged();
}

void DeskStore::bindPortal(PortalStagingClient *client)
{
    if (m_portal) disconnect(m_portal, nullptr, this, nullptr);
    m_portal = nullptr;
    clearProjection();
    m_portal = client;
    if (!client) return;
    connect(client, &PortalStagingClient::snapshotChanged, this, &DeskStore::projectSnapshot);
    connect(client, &PortalStagingClient::removalReconciled, this, &DeskStore::removalReconciled);
    connect(client, &PortalStagingClient::operationFailed, this, [this](const QString &message) {
        if (!m_loadingOriginal.isEmpty()) {
            const auto id = std::exchange(m_loadingOriginal, {});
            const auto index = itemIndex(id);
            if (index >= 0) m_entries[index].payloadError = message;
            finishOriginal(id, false);
            emit itemsChanged();
        }
        fail(message);
        emit portalStateChanged();
        QTimer::singleShot(0, this, &DeskStore::drainOriginals);
    });
    connect(client, &PortalStagingClient::stateChanged, this, [this, lastReady = portalReady()]() mutable {
        const bool ready = portalReady();
        const bool changed = std::exchange(lastReady, ready) != ready;
        emit portalStateChanged();
        if (changed && !m_entries.isEmpty()) emit itemsChanged();
        QTimer::singleShot(0, this, &DeskStore::drainOriginals);
    });
    connect(client, &QObject::destroyed, this, [this] { m_portal = nullptr; clearProjection(); });
    client->refresh();
}

void DeskStore::projectSnapshot(const QJsonArray &items)
{
    if (!hasPortalSnapshot()) { clearProjection(); return; }
    QList<Entry> entries;
    entries.reserve(items.size());
    for (const auto &value : items) {
        const auto row = value.toObject();
        const auto id = row.value(QStringLiteral("id")).toString();
        const auto kind = row.value(QStringLiteral("kind")).toString();
        const auto mediaType = row.value(QStringLiteral("mediaType")).toString();
        const auto blob = row.value(QStringLiteral("blob")).toObject();
        const auto digest = blob.value(QStringLiteral("sha256")).toString();
        Entry entry;
        const auto previous = itemIndex(id);
        if (previous >= 0 && !digest.isEmpty() && m_entries.at(previous).key == digest) {
            const auto &old = m_entries.at(previous);
            const bool samePayload = old.kind == kind && old.mime == mediaType
                && old.size == blob.value(QStringLiteral("byteLength")).toInteger();
            if (!old.url.isEmpty() && (old.localReference ? mediaType == localReferenceType
                                                         : samePayload && available(old)))
                entry = old;
            else if (samePayload && kind == QStringLiteral("image"))
                // Pin or refresh can arrive before the verified delivery file is ready.
                entry.imageSource = old.imageSource;
        }
        entry.id = id;
        entry.name = row.value(QStringLiteral("name")).toString();
        entry.pinned = row.value(QStringLiteral("pinned")).toBool();
        if (entry.url.isEmpty()) {
            entry.kind = kind;
            entry.mime = mediaType;
            entry.key = digest;
            entry.blob = digest;
            entry.size = blob.value(QStringLiteral("byteLength")).toInteger();
            entry.localReference = mediaType == localReferenceType;
            if (kind == QStringLiteral("text")) {
                entry.text = row.value(QStringLiteral("text")).toString();
                entry.size = entry.text.toUtf8().size();
                entry.classifyText();
            }
            entry.classifyFactory();
        }
        entries.append(std::move(entry));
    }
    m_entries = std::move(entries);
    if (!m_drag.itemId.isEmpty() && itemIndex(m_drag.itemId) < 0) m_drag = {};
    // References need authentication before exposing a path; images need a verified thumbnail source.
    for (const auto &entry : std::as_const(m_entries)) {
        if ((entry.localReference || entry.kind == QStringLiteral("image")) && entry.url.isEmpty()
            && !m_originalQueue.contains(entry.id) && entry.id != m_loadingOriginal)
            m_originalQueue.append(entry.id);
    }
    clearError();
    emit itemsChanged();
    QTimer::singleShot(0, this, &DeskStore::drainOriginals);
}

void DeskStore::finishOriginal(const QString &id, bool success)
{
    const auto callbacks = m_originalWaiters.take(id);
    QPointer<DeskStore> alive(this);
    for (const auto &callback : callbacks) {
        callback(success);
        if (!alive) return;
    }
}

bool DeskStore::prepareItem(const QString &id, std::function<void(bool)> done)
{
    const auto index = itemIndex(id);
    if (!portalReady() || index < 0) {
        fail(tr("暂存服务或所选内容不可用，未读取原件。"));
        if (done) done(false);
        return false;
    }
    const auto &entry = m_entries.at(index);
    if (!entry.url.isEmpty() || entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
        const auto error = availabilityError(entry, true);
        if (!error.isEmpty()) fail(error);
        if (done) done(error.isEmpty());
        return error.isEmpty();
    }
    if (!entry.payloadError.isEmpty()) {
        fail(entry.payloadError);
        if (done) done(false);
        return false;
    }
    if (done) m_originalWaiters[id].append(std::move(done));
    if (m_loadingOriginal != id && !m_originalQueue.contains(id)) m_originalQueue.prepend(id);
    QTimer::singleShot(0, this, &DeskStore::drainOriginals);
    return true;
}

void DeskStore::drainOriginals()
{
    if (portalBusy()) return;
    if (m_refreshRequested && m_portal) {
        m_refreshRequested = false;
        m_portal->refresh();
        return;
    }
    if (!portalReady()) return;
    while (!m_originalQueue.isEmpty()) {
        if (!portalReady() || portalBusy()) return;
        const auto id = m_originalQueue.takeFirst();
        const auto index = itemIndex(id);
        if (index < 0) { finishOriginal(id, false); continue; }
        const auto &entry = m_entries.at(index);
        if (!entry.url.isEmpty()) { finishOriginal(id, available(entry)); continue; }
        if (entry.size > maximumOriginalBytes || (entry.localReference && entry.size > 16384)) {
            m_entries[index].payloadError = tr("暂存原件超出安全读取限制，未读取或改用源路径。");
            fail(m_entries.at(index).payloadError);
            finishOriginal(id, false);
            emit itemsChanged();
            continue;
        }
        const auto epoch = m_projectionEpoch;
        const auto key = entry.key;
        m_loadingOriginal = id;
        emit portalStateChanged();
        QPointer<DeskStore> self(this);
        const bool queued = m_portal->bytes(id, [self, id, epoch, key](const QByteArray &bytes) {
            if (!self || epoch != self->m_projectionEpoch || self->m_loadingOriginal != id) return;
            self->m_loadingOriginal.clear();
            const auto index = self->itemIndex(id);
            if (!self->portalReady() || index < 0 || self->m_entries.at(index).key != key) {
                self->finishOriginal(id, false);
            } else {
                const bool ok = self->materialize(self->m_entries[index], bytes);
                self->finishOriginal(id, ok);
                if (!self) return;
                emit self->itemsChanged();
            }
            if (!self) return;
            emit self->portalStateChanged();
            QTimer::singleShot(0, self, &DeskStore::drainOriginals);
        });
        if (!queued && m_loadingOriginal == id) {
            m_loadingOriginal.clear();
            fail(tr("暂存原件读取未提交，请刷新暂存区后重试。"));
            finishOriginal(id, false);
            emit portalStateChanged();
        }
        return;
    }
}

bool DeskStore::referenceKey(bool create)
{
    if (!m_referenceKey.isEmpty()) return true;
    const auto directory = DesktopDataPaths::location(QStandardPaths::AppConfigLocation);
    const auto path = QDir(directory).filePath(QStringLiteral("portal-local-reference.key"));
    if (create && !QDir().mkpath(directory)) return fail(tr("无法建立本机引用签名目录，未暂存引用。"));
    QLockFile lock(path + QStringLiteral(".lock"));
    if (!lock.tryLock()) return fail(tr("本机引用签名密钥不可访问，未使用引用路径。"));
    QFile file(path);
    const QFileInfo info(file);
    if (preferenceTargetIsAbsent(info) && create) {
        QByteArray key(32, Qt::Uninitialized);
        for (int offset = 0; offset < key.size(); offset += sizeof(quint32)) {
            const quint32 random = QRandomGenerator::system()->generate();
            std::memcpy(key.data() + offset, &random, sizeof(random));
        }
        QSaveFile target(path);
        if (!target.open(QIODevice::WriteOnly) || !target.setPermissions(QFileDevice::ReadOwner | QFileDevice::WriteOwner)
            || target.write(key) != key.size() || !target.commit())
            return fail(tr("无法保存本机引用签名密钥，未暂存引用。"));
        m_referenceKey = std::move(key);
        return true;
    }
    if (!info.isFile() || info.isSymLink() || info.size() != 32 || !file.open(QIODevice::ReadOnly))
        return fail(tr("本机引用签名密钥不可用，此引用保持不可用，未访问服务提供的路径。"));
#if defined(Q_OS_UNIX)
    if (info.permissions() & (QFileDevice::ReadGroup | QFileDevice::WriteGroup | QFileDevice::ExeGroup
                             | QFileDevice::ReadOther | QFileDevice::WriteOther | QFileDevice::ExeOther))
        return fail(tr("本机引用签名密钥权限不安全，未使用引用路径。"));
#endif
    const auto key = file.read(33);
    if (key.size() != 32 || file.error() != QFileDevice::NoError)
        return fail(tr("本机引用签名密钥读取失败，未使用引用路径。"));
    m_referenceKey = key;
    return true;
}

bool DeskStore::encodeReference(const Entry &entry, QByteArray &bytes)
{
    if (!referenceKey(true)) return false;
    const auto payload = QJsonDocument(QJsonObject{{"version", 1}, {"path", entry.url.toLocalFile()},
        {"kind", entry.kind}, {"mediaType", entry.mime}, {"size", entry.size},
        {"parent", entry.sourceParentIdentity}}).toJson(QJsonDocument::Compact);
    const auto mac = QMessageAuthenticationCode::hash(QByteArrayLiteral("gxde-portal-local-reference-v1:") + payload,
                                                     m_referenceKey, QCryptographicHash::Sha256).toHex();
    bytes = QJsonDocument(QJsonObject{{"payload", QString::fromLatin1(payload.toBase64())},
                                     {"mac", QString::fromLatin1(mac)}}).toJson(QJsonDocument::Compact);
    return bytes.size() <= 16384 || fail(tr("本机引用描述超出安全限制，未暂存。"));
}

bool DeskStore::decodeReference(Entry &entry, const QByteArray &bytes)
{
    if (!referenceKey(false)) return false;
    const auto envelope = QJsonDocument::fromJson(bytes).object();
    const auto decoded = QByteArray::fromBase64Encoding(envelope.value("payload").toString().toLatin1(),
                                                       QByteArray::AbortOnBase64DecodingErrors);
    if (!decoded) return fail(tr("本机引用描述无效，未使用引用路径。"));
    const auto mac = QMessageAuthenticationCode::hash(QByteArrayLiteral("gxde-portal-local-reference-v1:") + decoded.decoded,
                                                     m_referenceKey, QCryptographicHash::Sha256).toHex();
    const auto supplied = envelope.value("mac").toString().toLatin1();
    unsigned difference = unsigned(mac.size() ^ supplied.size());
    if (mac.size() == supplied.size())
        for (qsizetype i = 0; i < mac.size(); ++i) difference |= unsigned(uchar(mac[i]) ^ uchar(supplied[i]));
    if (difference) return fail(tr("此引用未通过本机签名验证，未访问服务提供的路径。"));
    const auto payload = QJsonDocument::fromJson(decoded.decoded).object();
    const auto path = payload.value("path").toString();
    const auto kind = payload.value("kind").toString();
    const auto mime = payload.value("mediaType").toString();
    const QFileInfo info(path);
    if (payload.value("version").toInt() != 1 || !QDir::isAbsolutePath(path) || path.contains(QChar::Null)
        || !info.isNativePath() || (kind != QStringLiteral("file") && kind != QStringLiteral("folder"))
        || mime.isEmpty() || mime == localReferenceType || payload.value("parent").toString().isEmpty()
        || (info.exists() && info.canonicalFilePath() != path))
        return fail(tr("本机引用描述或路径身份已改变，未访问该路径。"));
    entry.url = QUrl::fromLocalFile(path);
    entry.kind = kind;
    entry.mime = mime;
    entry.size = payload.value("size").toInteger();
    entry.sourceParentIdentity = payload.value("parent").toString();
    entry.blob.clear(); // The service blob is an authenticated descriptor, not original file bytes.
    entry.classifyFactory();
    return true;
}

bool DeskStore::materialize(Entry &entry, const QByteArray &bytes)
{
    if (entry.localReference) {
        if (decodeReference(entry, bytes)) return true;
        entry.payloadError = m_error;
        return false;
    }
    if (entry.kind == QStringLiteral("image")) {
        QBuffer buffer;
        buffer.setData(bytes);
        buffer.open(QIODevice::ReadOnly);
        QImageReader reader(&buffer);
        if (bytes.size() > maximumImageBytes || !reader.canRead() || !reader.size().isValid()) {
            entry.payloadError = tr("暂存图片过大或无法解码。请检查图片后重新暂存。");
            return fail(entry.payloadError);
        }
    }
    if (!m_views) {
        const auto cache = DesktopDataPaths::location(QStandardPaths::CacheLocation);
        if (!cache.isEmpty() && QDir().mkpath(cache))
            m_views = std::make_unique<QTemporaryDir>(QDir(cache).filePath(QStringLiteral("portal-XXXXXX")));
    }
    if (!m_views || !m_views->isValid()) {
        entry.payloadError = tr("本机临时目录不可用，暂时无法打开这份原件。");
        return fail(entry.payloadError);
    }
    const auto type = QMimeDatabase().mimeTypeForName(entry.mime);
    QString suffix = type.preferredSuffix();
    if (suffix.isEmpty()) suffix = QStringLiteral("bin");
    QString path = m_views->filePath(entry.blob + u'.' + suffix);
    if (entry.kind == QStringLiteral("image")) {
        // A service label is not a filename. Only use the leaf of an admitted local image.
        const QFileInfo source(entry.imageSource.path);
        const QString leaf = !entry.imageSource.path.isEmpty() && type.suffixes().contains(source.suffix(), Qt::CaseInsensitive)
            ? source.fileName() : QStringLiteral("image.") + suffix;
        const QDir directory(m_views->filePath(entry.blob));
        if (!directory.mkpath(QStringLiteral(".")) || QFileInfo(directory.path()).isSymLink()) {
            entry.payloadError = tr("本机临时目录不可用，暂时无法打开这份原件。");
            return fail(entry.payloadError);
        }
        path = directory.filePath(leaf);
    }
    QSaveFile file(path);
    if (!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size() || !file.commit()) {
        entry.payloadError = tr("无法建立已验证原件的临时视图：%1").arg(file.errorString());
        return fail(entry.payloadError);
    }
    entry.url = QUrl::fromLocalFile(path);
    return true;
}

bool DeskStore::fail(const QString &message)
{
    if (m_error != message) {
        m_error = message;
        emit errorChanged();
    }
    emit operationFailed(message);
    return false;
}

void DeskStore::clearError()
{
    if (m_error.isEmpty())
        return;
    m_error.clear();
    emit errorChanged();
}

void DeskStore::load()
{
    QFile file(QDir(m_directory).filePath(QStringLiteral("desk.json")));
    if (!file.exists())
        return;
    auto corrupt = [this](const QString &reason) {
        m_unreadableState = true;
        fail(QStringLiteral("暂存数据未载入，已保留原文件，停止写入以防覆盖：%1").arg(reason));
    };
    if (!QFileInfo(file).isFile()) {
        corrupt(QStringLiteral("本地数据路径不是普通文件"));
        return;
    }
    if (!file.open(QIODevice::ReadOnly)) {
        corrupt(file.errorString());
        return;
    }
    const QByteArray bytes = file.readAll();
    if (file.error() != QFileDevice::NoError) {
        corrupt(file.errorString());
        return;
    }
    QJsonParseError error;
    const QJsonDocument document = QJsonDocument::fromJson(bytes, &error);
    const QJsonObject root = document.object();
    if (error.error != QJsonParseError::NoError || !document.isObject()
        || root.value(QStringLiteral("version")).toInt() != 1
        || !root.value(QStringLiteral("items")).isArray()) {
        corrupt(QStringLiteral("文件格式或版本无法识别"));
        return;
    }
    // Keep only the window preferences and revision; neither legacy list is a live projection.
    m_todoOnTop = root.value(QStringLiteral("todoOnTop")).toBool(true);
    m_todoGeometry = root.value(QStringLiteral("todoGeometry")).toObject().toVariantMap();
    m_stateDigest = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
}

bool DeskStore::saveWindowPreferences(bool onTop, const QVariantMap *geometry)
{
    const QString path = QDir(m_directory).filePath(QStringLiteral("desk.json"));
    if (m_unreadableState)
        return fail(QStringLiteral("本地数据文件无法读取；请先备份并修复 %1，重新启动后再试。").arg(path));
    if (!QDir().mkpath(m_directory))
        return fail(QStringLiteral("无法创建本地暂存目录：%1").arg(m_directory));

    // Every writer of this manifest holds the same lock from comparison through commit.
    // Release it before publishing errors or changes: signal handlers may enter the store again.
    const auto transact = [&]() -> QString {
        QLockFile lock(path + QStringLiteral(".lock"));
        if (!lock.tryLock()) return tr("暂存清单正在写入或无法加锁；本次操作未保存，请稍后重试。");
        QJsonObject state;
        const QFileInfo info(path);
        if (preferenceTargetIsAbsent(info)) {
            if (!m_stateDigest.isEmpty()) return tr("原暂存清单已移走，未用旧记录覆盖。请重新启动桌面工作台后重试。");
            state = {{QStringLiteral("version"), 1}, {QStringLiteral("items"), QJsonArray{}}};
        } else {
            QFile current(path);
            if (!info.isFile() || info.isSymLink() || !current.open(QIODevice::ReadOnly))
                return tr("当前暂存清单无法读取；本次操作未保存。");
            const QByteArray prior = current.readAll();
            if (current.error() != QFileDevice::NoError)
                return tr("无法核对暂存清单版本；本次操作未保存。");
            if (QCryptographicHash::hash(prior, QCryptographicHash::Sha256) != m_stateDigest)
                return tr("暂存清单已在其他窗口更改；本次操作未保存。请重新启动桌面工作台，载入最新清单后重试。");
            // These bytes match the validated manifest. Preserve every field this write does not own.
            state = QJsonDocument::fromJson(prior).object();
        }
        state.insert(QStringLiteral("todoOnTop"), onTop);
        if (geometry) {
            auto stored = state.value(QStringLiteral("todoGeometry")).toObject();
            for (auto it = geometry->cbegin(); it != geometry->cend(); ++it)
                stored.insert(it.key(), it.value().toInt());
            state.insert(QStringLiteral("todoGeometry"), stored);
        }
        QSaveFile file(path);
        if (!file.open(QIODevice::WriteOnly))
            return QStringLiteral("无法保存本地数据：%1").arg(file.errorString());
        const QByteArray bytes = QJsonDocument(state).toJson(QJsonDocument::Compact);
        if (file.write(bytes) != bytes.size() || !file.commit())
            return QStringLiteral("本地数据保存失败，原有数据未改动：%1").arg(file.errorString());
        m_stateDigest = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
        return {};
    };
    const QString error = transact();
    if (!error.isEmpty()) return fail(error);
    clearError();
    return true;
}


QUrl DeskStore::entryUrl(const Entry &entry) const
{
    return entry.url; // Only a verified temporary view or a locally authenticated reference.
}

QString DeskStore::availabilityError(const Entry &entry, bool verify) const
{
    if (!portalReady()) return tr("暂存服务未连接。请连接后刷新暂存区。");
    if (!entry.payloadError.isEmpty()) return entry.payloadError;
    if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link"))
        return {};
    if (entry.url.isEmpty()) return entry.localReference ? tr("本机引用尚未验证，未使用引用路径。")
                                                       : tr("原件尚未从暂存服务读取并验证。");
    const QString path = entryUrl(entry).toLocalFile();
    const QFileInfo info(path);
    if (!info.exists())
        return entry.blob.isEmpty() ? tr("找不到引用的文件或文件夹。请检查原路径。")
                                    : tr("暂存原件缺失。请刷新暂存区；仍找不到时，重新添加原件。");
    if (entry.localReference && (info.canonicalFilePath() != path
        || nativeParentIdentity(path, false) != entry.sourceParentIdentity))
        return tr("引用路径身份已改变，未使用该路径。");
    if (entry.kind == QStringLiteral("folder"))
        return info.isDir() && info.isReadable() ? QString() : QStringLiteral("文件夹不可读取。");
    if (!info.isFile() || !info.isReadable())
        return tr("原件不可读取。请检查文件及其读取权限。");
    if (entry.kind == QStringLiteral("image") && info.size() > maximumImageBytes)
        return QStringLiteral("图像限制为每张 20 MiB；未缩放或截断原件。");
    if (!entry.blob.isEmpty() && info.size() != entry.size)
        return tr("暂存原件的大小与记录不符。请核对源文件后重新暂存。");
    const QDateTime modified = info.lastModified();
    const QDateTime changed = info.fileTime(QFileDevice::FileMetadataChangeTime);
    const auto checked = m_originalChecks.constFind(path);
    if (!entry.blob.isEmpty() && !verify && checked != m_originalChecks.cend()
        && checked->size == info.size() && checked->modified == modified && checked->changed == changed)
        return checked->error;
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly))
        return QStringLiteral("原件不可读取：%1").arg(file.errorString());
    if (entry.blob.isEmpty())
        return {};
    QString error;
    const QString digest = fileDigest(file, entry.size, error);
    if (error.isEmpty() && digest != entry.blob.left(64))
        error = tr("暂存原件未通过完整性校验。请核对源文件后重新暂存。");
    m_originalChecks.insert(path, {info.size(), modified, changed, error});
    return error;
}

bool DeskStore::available(const Entry &entry) const
{
    return availabilityError(entry).isEmpty();
}

QVariantMap DeskStore::entryMap(const Entry &entry) const
{
    const QString error = availabilityError(entry);
    const bool owned = !entry.localReference && !entry.blob.isEmpty();
    const bool sourceAvailable = entry.localReference && error.isEmpty();
    const bool textual = entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link");
    const QString state = textual ? QStringLiteral("local-text")
        : owned ? error.isEmpty() ? QStringLiteral("saved-original") : QStringLiteral("original-unavailable")
                : error.isEmpty() ? QStringLiteral("reference") : QStringLiteral("reference-missing");
    return {{QStringLiteral("id"), entry.id}, {QStringLiteral("name"), entry.name},
            {QStringLiteral("mime"), entry.mime}, {QStringLiteral("kind"), entry.kind},
            {QStringLiteral("inspectOnly"), entry.inspectOnly},
            {QStringLiteral("audioPropertiesCandidate"), entry.audioCandidate()},
            {QStringLiteral("text"), entry.text}, {QStringLiteral("url"), entryUrl(entry)},
            {QStringLiteral("sourceUrl"), entry.localReference ? entry.url : QUrl()}, {QStringLiteral("sourceAvailable"), sourceAvailable},
            {QStringLiteral("sha256"), owned ? entry.blob.left(64) : QString()},
            {QStringLiteral("size"), entry.size}, {QStringLiteral("pinned"), entry.pinned},
            {QStringLiteral("available"), error.isEmpty()}, {QStringLiteral("availabilityError"), error},
            {QStringLiteral("fetchable"), portalReady() && entry.url.isEmpty() && !entry.blob.isEmpty() && entry.payloadError.isEmpty()},
            {QStringLiteral("storageState"), state}, {QStringLiteral("owned"), owned}};
}

QVariantList DeskStore::items() const
{
    QVariantList result;
    result.reserve(m_entries.size());
    for (const Entry &entry : m_entries)
        result.append(entryMap(entry));
    return result;
}

int DeskStore::itemIndex(const QString &id) const
{
    for (int i = 0; i < m_entries.size(); ++i) {
        if (m_entries.at(i).id == id)
            return i;
    }
    return -1;
}

QVariantMap DeskStore::item(const QString &id) const
{
    const int index = itemIndex(id);
    return index < 0 ? QVariantMap() : entryMap(m_entries.at(index));
}

QVariantMap DeskStore::previewItem(const QString &id)
{
    const int index = itemIndex(id);
    if (index < 0) {
        fail(QStringLiteral("选择的暂存内容已被移除。"));
        return {};
    }
    const Entry &entry = m_entries.at(index);
    if (entry.url.isEmpty() && !entry.blob.isEmpty()) {
        prepareItem(id, [this, id](bool ok) {
            if (!ok) return;
            const auto preview = previewItem(id);
            if (!preview.isEmpty()) emit previewReady(preview);
        });
        return {};
    }
    if (entry.inspectOnly) {
        fail(QStringLiteral("未知文件不提供内容预览；请选择查看文件信息。"));
        return {};
    }
    const QString error = availabilityError(entry, true);
    if (!error.isEmpty()) {
        fail(QStringLiteral("%1：%2").arg(entry.name, error));
        emit itemsChanged();
        return {};
    }
    QVariantMap preview = entryMap(entry);
    if (entry.kind != QStringLiteral("image")) {
        const bool textual = entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")
            || entry.mime.startsWith(QStringLiteral("text/")) || entry.mime == QStringLiteral("application/json");
        QString text;
        if (!textual) {
            fail(QStringLiteral("此文件没有本地图片或纯文本预览；未打开外部程序。"));
            return {};
        }
        if (!readText(entry, text))
            return {};
        preview.insert(QStringLiteral("kind"), QStringLiteral("text"));
        preview.insert(QStringLiteral("text"), text);
    }
    clearError();
    return preview;
}

bool DeskStore::normalize(const QVariantMap &attachment, Entry &entry)
{
    const int sources = int(attachment.contains(QStringLiteral("url")))
        + int(attachment.contains(QStringLiteral("data"))) + int(attachment.contains(QStringLiteral("text")));
    if (sources != 1) return fail(tr("每个附件必须且只能包含原始文件、原始字节或文本中的一种。"));
    entry.name = attachment.value(QStringLiteral("name")).toString();
    entry.mime = attachment.value(QStringLiteral("mime")).toString();
    if (entry.mime == localReferenceType) return fail(tr("本机引用只能由本机文件选择或拖放创建，不能导入引用描述字节。"));
    if (attachment.contains(QStringLiteral("text"))) {
        entry.text = attachment.value(QStringLiteral("text")).toString();
        entry.size = entry.text.toUtf8().size();
        if (entry.text.isEmpty() || entry.size > maximumTextBytes) return fail(tr("暂存文本不能为空且每项不能超过 1 MiB。"));
        entry.classifyText();
        entry.mime = QStringLiteral("text/plain");
        return true;
    }
    QMimeDatabase database;
    if (attachment.contains(QStringLiteral("url"))) {
        const auto url = attachment.value(QStringLiteral("url")).toUrl();
        if (!url.isLocalFile()) {
            if (isLink(url.toString())) return normalize({{"text", url.toString()}, {"name", entry.name}}, entry);
            return fail(tr("这里只能暂存本地文件或 HTTP(S) / 邮件链接。"));
        }
        const QFileInfo info(url.toLocalFile());
        if (!info.exists() || !info.isReadable() || (!info.isFile() && !info.isDir()))
            return fail(tr("文件不存在或不可读取：%1").arg(info.filePath()));
        if (entry.name.isEmpty()) entry.name = info.fileName();
        const auto detected = database.mimeTypeForFile(info, QMimeDatabase::MatchContent);
        if (detected.name().startsWith(QStringLiteral("image/"))) entry.mime = detected.name();
        else if (entry.mime.startsWith(QStringLiteral("image/"))) return fail(tr("文件内容不是可识别的图像：%1").arg(entry.name));
        else if (entry.mime.isEmpty()) entry.mime = fileReferenceMime(info.fileName(), detected);
        entry.kind = info.isDir() ? QStringLiteral("folder")
            : entry.mime.startsWith(QStringLiteral("image/")) ? QStringLiteral("image") : QStringLiteral("file");
        entry.size = info.size();
        entry.classifyFactory();
        if (entry.kind != QStringLiteral("image") && !entry.inspectOnly) {
            entry.url = QUrl::fromLocalFile(info.canonicalFilePath());
            entry.sourceParentIdentity = nativeParentIdentity(entry.url.toLocalFile(), false);
            if (entry.sourceParentIdentity.isEmpty()) return fail(tr("无法验证本机引用路径，未暂存。"));
            entry.localReference = true;
            return true;
        }
        if (entry.size > maximumOriginalBytes || (entry.kind == QStringLiteral("image") && entry.size > maximumImageBytes))
            return fail(tr("原件超过暂存限制（图片 20 MiB，文件 30 MiB），未截断或改存引用。"));
        if (entry.kind == QStringLiteral("image") && info.isNativePath() && info.isAbsolute()
            && !info.isSymLink() && url.authority().isEmpty() && !url.hasQuery() && !url.hasFragment()) {
            const auto path = info.canonicalFilePath();
            if (!path.isEmpty() && (!m_views || !path.startsWith(m_views->path() + u'/'))) {
                const auto parent = nativeParentIdentity(path, false);
                if (!parent.isEmpty()) entry.imageSource = {path, parent};
            }
        }
        QFile source(info.absoluteFilePath());
        if (!source.open(QIODevice::ReadOnly)) return fail(tr("无法读取原件：%1").arg(source.errorString()));
        entry.pendingBytes = source.read(entry.size + 1);
        if (source.error() != QFileDevice::NoError || entry.pendingBytes.size() != entry.size || source.size() != entry.size)
            return fail(tr("原件读取失败或大小已改变，未暂存不完整内容。"));
    } else {
        entry.pendingBytes = attachment.value(QStringLiteral("data")).toByteArray();
        entry.size = entry.pendingBytes.size();
        if (entry.size > maximumOriginalBytes) return fail(tr("原始附件超过 30 MiB，未截断内容。"));
        const auto detected = database.mimeTypeForData(entry.pendingBytes);
        if (detected.name().startsWith(QStringLiteral("image/"))) entry.mime = detected.name();
        else if (entry.mime.startsWith(QStringLiteral("image/"))) return fail(tr("原始字节不是可识别的图像：%1").arg(entry.name));
        else if (entry.mime.isEmpty()) entry.mime = fileReferenceMime(entry.name, detected);
        entry.kind = entry.mime.startsWith(QStringLiteral("image/")) ? QStringLiteral("image") : QStringLiteral("file");
        entry.classifyFactory();
    }
    if (entry.kind == QStringLiteral("image")) {
        if (entry.size > maximumImageBytes) return fail(tr("图像限制为每张 20 MiB；未缩放、截断或替换原件。"));
        QBuffer buffer(&entry.pendingBytes);
        buffer.open(QIODevice::ReadOnly);
        QImageReader reader(&buffer);
        if (!reader.canRead() || !reader.size().isValid()) return fail(tr("无法读取图像格式：%1").arg(entry.name));
    }
    if (entry.name.isEmpty()) entry.name = QStringLiteral("原始附件");
    return true;
}


void DeskStore::chooseStagingFiles(QWindow *window)
{
    if (!window || m_choosingFiles || !requirePortal()) return;
    m_choosingFiles = true;
    emit choosingFilesChanged();
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::PortalAttachments, {}, this,
        [this, epoch = m_projectionEpoch](const QList<QUrl> &files) {
            m_choosingFiles = false;
            emit choosingFilesChanged();
            if (files.isEmpty() || epoch != m_projectionEpoch) return;
            QVariantList attachments;
            attachments.reserve(files.size());
            for (const auto &url : files) {
                if (!url.isLocalFile() || !QFileInfo(url.toLocalFile()).isFile()) {
                    fail(tr("请选择本地普通文件，未暂存。"));
                    return;
                }
                attachments.append(QVariantMap{{QStringLiteral("url"), url}});
            }
            addAttachments(attachments);
        });
}

bool DeskStore::addAttachments(const QVariantList &attachments, const QString &requestToken)
{
    return stageAttachments(attachments, {}, nullptr, requestToken);
}

bool DeskStore::stageAttachments(const QVariantList &attachments, const QString &requiredAction,
                                 QWindow *window, const QString &requestToken)
{
    const auto refused = [this, &requestToken] {
        emit attachmentsStageFailed(requestToken, tr("未提交。%1").arg(m_error), false);
        return false;
    };
    if (!requirePortal()) return refused();
    if (attachments.isEmpty() || attachments.size() > maximumItems()) {
        fail(tr("暂存批次必须包含 1 至 %1 项，未发送。 ").arg(maximumItems()));
        return refused();
    }
    if (requiredAction == QStringLiteral("speak") && attachments.size() != 1) {
        fail(tr("请一次选择一项朗读。"));
        return refused();
    }
    if (singleFileAction(requiredAction) && attachments.size() != 1) {
        fail(tr("请一次选择一个原件查看或另存。"));
        return refused();
    }
    QJsonArray inputs;
    QHash<QString, ImageSource> imageSources;
    qint64 total = 0;
    for (const auto &value : attachments) {
        Entry entry;
        if (!normalize(value.toMap(), entry)) return refused();
        if (!requiredAction.isEmpty() && !offers(factoryActions(entry, true), requiredAction)) {
            fail(tr("投递的内容不支持此动作；未暂存、打开或发送。"));
            return refused();
        }
        QJsonObject input{{"name", entry.name}};
        if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
            input.insert("kind", "text"); input.insert("text", entry.text);
            total += entry.size;
        } else {
            if (entry.localReference && !encodeReference(entry, entry.pendingBytes)) return refused();
            if (!entry.imageSource.path.isEmpty()) {
                const auto digest = QString::fromLatin1(QCryptographicHash::hash(entry.pendingBytes, QCryptographicHash::Sha256).toHex());
                if (!imageSources.contains(digest)) imageSources.insert(digest, std::move(entry.imageSource));
            }
            total += entry.pendingBytes.size();
            input.insert("kind", entry.kind == QStringLiteral("image") ? "image" : "file");
            input.insert("mediaType", entry.localReference ? localReferenceType : entry.mime);
            input.insert("data", QString::fromLatin1(entry.pendingBytes.toBase64()));
        }
        if (total > maximumStageBytes) {
            fail(tr("单次暂存原始内容总量不能超过 30 MiB，未发送部分批次。"));
            return refused();
        }
        inputs.append(std::move(input));
    }
    m_staging = true;
    m_stagingSubmitted = false;
    m_stagingToken = requestToken;
    QPointer<DeskStore> self(this);
    QPointer<QWindow> owner(window);
    const auto serial = ++m_stagingSerial;
    const bool queued = m_portal->stage(inputs, [self, owner, requiredAction, requestToken, serial, imageSources = std::move(imageSources)](
        PortalStagingClient::StageOutcome outcome, const QStringList &ids, const QString &message) {
        if (!self || !self->m_staging || serial != self->m_stagingSerial) return;
        self->m_staging = false;
        self->m_stagingSubmitted = false;
        self->m_stagingToken.clear();
        if (outcome != PortalStagingClient::StageOutcome::Saved) {
            emit self->attachmentsStageFailed(requestToken, message, outcome == PortalStagingClient::StageOutcome::Unconfirmed);
            self->fail(message);
            emit self->portalStateChanged();
            return;
        }
        // Deduplication can collapse several inputs to one receipt. Never pair paths by position.
        for (const auto &id : ids) {
            const auto index = self->itemIndex(id);
            if (index < 0) continue;
            auto &item = self->m_entries[index];
            if (item.kind == QStringLiteral("image")) item.imageSource = imageSources.value(item.blob);
        }
        if (!self->m_drag.token.isEmpty() && ids.contains(self->m_drag.itemId)) self->m_drag.protectedItem = true;
        self->clearError();
        emit self->portalStateChanged();
        emit self->attachmentsStaged(ids, requestToken);
        emit self->notice(tr("已保存到暂存区：%1 项。").arg(ids.size()));
        if (!requiredAction.isEmpty()) self->runActions(ids, requiredAction, owner);
    });
    if (m_staging && serial == m_stagingSerial) m_stagingSubmitted = queued;
    return queued;
}

bool DeskStore::setPinned(const QString &id, bool pinned)
{
    if (!requirePortal()) return false;
    if (itemIndex(id) < 0) return fail(tr("选择的暂存内容已被移除。"));
    if (pinned && m_drag.itemId == id) m_drag.protectedItem = true;
    return m_portal->pin(id, pinned);
}

bool DeskStore::moveItem(const QString &id, int index)
{
    if (!requirePortal()) return false;
    const int source = itemIndex(id);
    if (source < 0 || index < 0 || index >= m_entries.size()) return fail(tr("暂存排序目标无效，未发送修改。"));
    QStringList order;
    order.reserve(m_entries.size());
    for (const auto &entry : std::as_const(m_entries)) order.append(entry.id);
    order.move(source, index);
    return m_portal->reorder(order);
}

bool DeskStore::removeItems(const QStringList &ids)
{
    if (!requirePortal()) return false;
    if (ids.isEmpty()) return false;
    for (const auto &id : ids)
        if (itemIndex(id) < 0) return fail(tr("选择的暂存内容已改变，未移除记录。"));
    return m_portal->remove(ids, [self = QPointer<DeskStore>(this), count = ids.size()](const QStringList &) {
        if (self) emit self->notice(tr("已确认移除 %1 项暂存记录，磁盘上的原件未删除。").arg(count));
    });
}

bool DeskStore::removeMissing()
{
    if (!requirePortal()) return false;
    QStringList ids;
    for (const auto &entry : std::as_const(m_entries)) {
        if (!entry.pinned && entry.localReference && entry.url.isLocalFile()
            && confirmedMissingLeaf(entry.url.toLocalFile(), entry.sourceParentIdentity)) ids.append(entry.id);
    }
    if (ids.isEmpty()) {
        emit notice(tr("没有可清理的已确认缺失且未固定的本机引用；其他内容均已保留。"));
        return false; // No write was submitted.
    }
    return m_portal->remove(ids, [self = QPointer<DeskStore>(this), count = ids.size()](const QStringList &) {
        if (self) emit self->notice(tr("已清理 %1 项失效引用；其他内容均已保留。").arg(count));
    });
}

void DeskStore::openManualStaging()
{
    if (m_portal) m_portal->openManual();
}

void DeskStore::refreshAvailability()
{
    if (!m_portal) { fail(tr("本机暂存服务未绑定，未载入本地旧记录。")); return; }
    m_refreshRequested = true;
    QTimer::singleShot(0, this, &DeskStore::drainOriginals);
    emit itemsChanged();
}

QString DeskStore::dragMimeType()
{
    return QStringLiteral("application/x-gxde-desk-item");
}

QMimeData *DeskStore::createMimeData(const QString &id)
{
    const int index = itemIndex(id);
    return index < 0 ? nullptr : makeMimeData(m_entries.at(index));
}

QMimeData *DeskStore::makeMimeData(const Entry &entry)
{
    const QString error = availabilityError(entry, true);
    if (!error.isEmpty()) {
        fail(QStringLiteral("无法拖出或复制 %1：%2").arg(entry.name, error));
        emit itemsChanged();
        return nullptr;
    }
    QMimeData *mime;
    if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
#ifdef GXDE_DESKTOP_WINDOW_GRID
        mime = gxde::platform::createGridTextMimeData();
#else
        mime = new QMimeData;
#endif
        mime->setText(entry.text);
        if (entry.kind == QStringLiteral("link") && entry.decodedTarget.isEmpty())
            mime->setUrls({QUrl(entry.text.trimmed())});
    } else {
        mime = new OriginalMimeData(entryUrl(entry), entry.mime,
                                    !entry.blob.isEmpty() || entry.kind == QStringLiteral("image"),
                                    entry.blob.left(64), QFileInfo(entryUrl(entry).toLocalFile()).size());
    }
    return mime;
}

DeskStore::DragOffer DeskStore::beginDrag(const QString &id)
{
    m_drag = {}; // Retire the preceding attempt, even when the same row is dragged again.
    const int index = itemIndex(id);
    if (index < 0)
        return {};
    const Entry &entry = m_entries.at(index);
    std::unique_ptr<QMimeData> mime(makeMimeData(entry));
    if (!mime)
        return {};
    m_drag = {newId(), id, entry.pinned, false, portalRevision()};
    // Existing internal reorder marker; external applications do not have to return it.
    mime->setData(dragMimeType(), m_drag.token.toUtf8());
    // An implicitly shared snapshot of this entry, never a path from a file's MIME fallback.
    const bool textual = entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link");
    return {m_drag.token, std::move(mime), textual ? entry.text : QString{}};
}

QString DeskStore::internalItemId(const QString &marker) const
{
    if (marker.isEmpty() || marker != m_drag.token || itemIndex(m_drag.itemId) < 0)
        return {};
    return m_drag.itemId;
}

bool DeskStore::reorderDrop(const QString &marker, int index)
{
    const QString id = internalItemId(marker);
    if (id.isEmpty())
        return false;
    m_drag.reordered = true;
    return moveItem(id, index);
}

bool DeskStore::completeDrag(const QString &token, DragDelivery delivery)
{
    if (token.isEmpty() || token != m_drag.token)
        return false;
    const auto drag = std::exchange(m_drag, ActiveDrag{}); // One use, before any signal or save.
    const int index = itemIndex(drag.itemId);
    if (index < 0 || drag.reordered || delivery == DragDelivery::Internal)
        return false;
    if (delivery == DragDelivery::Unconfirmed) {
        emit notice(tr("暂存项已保留。请先查看目标窗口，确认内容是否已送达。"));
        return false;
    }
    if (delivery == DragDelivery::NotDelivered) {
        emit notice(tr("拖动已取消或目标未接收。可以从暂存区再拖一次。"));
        return false;
    }
    if (delivery != DragDelivery::ConfirmedExternal) return false;
    if (drag.protectedItem || m_entries.at(index).pinned) {
        emit notice(tr("目标已确认收件，受固定保护的暂存项已保留。"));
        return false;
    }
    // A refreshed projection does not authorize consuming a renewed item at a later revision.
    if (drag.revision != portalRevision()) {
        emit notice(tr("拖动期间暂存区已更新；已保留该项，请核对后再移除。"));
        return false;
    }
    const QString error = availabilityError(m_entries.at(index), true);
    if (!error.isEmpty()) {
        fail(tr("已收到接收确认，但暂存项未移除：%1").arg(error));
        emit itemsChanged();
        return false;
    }
    return removeItems({drag.itemId});
}

bool DeskStore::originalAttachment(const Entry &entry, QVariantMap &attachment)
{
    const QString error = availabilityError(entry, true);
    if (!error.isEmpty()) {
        fail(QStringLiteral("%1：%2").arg(entry.name, error));
        emit itemsChanged();
        return false;
    }
    if (entry.kind == QStringLiteral("folder"))
        return fail(QStringLiteral("文件夹不能直接作为聊天附件，请选择其中的文件。"));
    attachment = {{QStringLiteral("name"), entry.name}, {QStringLiteral("mime"), entry.mime}};
    if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
        attachment.insert(QStringLiteral("text"), entry.text);
    } else {
        attachment.insert(QStringLiteral("url"), entryUrl(entry));
        if (!entry.blob.isEmpty()) {
            attachment.insert(QStringLiteral("sha256"), entry.blob.left(64));
            attachment.insert(QStringLiteral("size"), entry.size);
            attachment.insert(QStringLiteral("owned"), true);
        }
    }
    return true;
}

bool DeskStore::askItems(const QStringList &ids, const QString &prompt)
{
    if (!portalReady()) return fail(tr("暂存服务未连接，本次操作未提交。请连接后刷新暂存区。"));
    QVariantList attachments;
    QStringList texts;
    for (const auto &id : ids) {
        const auto index = itemIndex(id);
        if (index >= 0 && m_entries.at(index).url.isEmpty() && !m_entries.at(index).blob.isEmpty())
            return prepareItem(id, [this, ids, prompt](bool ok) { if (ok) askItems(ids, prompt); });
    }
    QSet<QString> seen;
    if (!prompt.isEmpty())
        texts.append(prompt);
    for (const QString &id : ids) {
        if (seen.contains(id))
            continue;
        seen.insert(id);
        const int index = itemIndex(id);
        if (index < 0)
            return fail(QStringLiteral("选择的暂存内容已被移除。"));
        const Entry &entry = m_entries.at(index);
        if (entry.inspectOnly)
            return fail(QStringLiteral("未知文件只能查看信息或另存为新文件，不能送入聊天草稿。"));
        if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
            texts.append(entry.text);
        } else {
            QVariantMap attachment;
            if (!originalAttachment(entry, attachment))
                return false;
            attachments.append(attachment);
        }
    }
    if (ids.isEmpty())
        return false;
    emit askRequested(texts.join(QStringLiteral("\n\n")), attachments);
    return true;
}

QString DeskStore::modelPrompt(const QString &action) const
{
    if (action == QStringLiteral("summarize"))
        return QStringLiteral("请总结以下内容的要点，保留重要事实与待办事项。");
    if (action == QStringLiteral("translate"))
        return QStringLiteral("请将以下内容翻译成中文；若原文为中文，请翻译成英文。保留原有格式。");
    if (action == QStringLiteral("ocr"))
        return QStringLiteral("请提取图片中的全部文字，尽量保留版式。看不清的内容请明确标注，不要猜测。");
    if (action == QStringLiteral("describe"))
        return QStringLiteral("请描述这张图片中可以直接观察到的内容，并区分观察与推测。");
    return {};
}

QVariantList DeskStore::actionsFor(const QString &id) const
{
    const int index = itemIndex(id);
    if (index < 0) return {};
    const Entry &entry = m_entries.at(index);
    const bool fetchable = portalReady() && entry.url.isEmpty() && !entry.blob.isEmpty() && entry.payloadError.isEmpty();
    return factoryActions(entry, available(entry) || fetchable);
}

QVariantList DeskStore::factoryActions(const Entry &entry, bool exists)
{
    const bool text = entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link");
    const bool readableText = text || entry.mime.startsWith(QStringLiteral("text/"))
        || entry.mime == QStringLiteral("application/json");
    QVariantList actions;
    auto add = [&actions](const QString &key, const QString &label, bool enabled, bool model = false) {
        actions.append(QVariantMap{{QStringLiteral("id"), key}, {QStringLiteral("label"), label},
                                   {QStringLiteral("enabled"), enabled}, {QStringLiteral("model"), model}});
    };
    const bool inspectReference = entry.localReference && !entry.url.isEmpty()
        && entry.kind == QStringLiteral("file") && !readableText;
    if (entry.inspectOnly || inspectReference)
        add(QStringLiteral("inspect_file"), tr("查看文件信息"), exists || inspectReference);
    if (entry.inspectOnly) {
        add(QStringLiteral("save_as"), QStringLiteral("另存为"), exists);
        return actions;
    }
    add(QStringLiteral("copy"), text ? tr("复制原文") : tr("复制原件"), exists);
    add(QStringLiteral("copy_name"), tr("复制名称"), true);
    if (!text) {
        add(QStringLiteral("copy_path"), tr("复制文件路径"), true);
        const bool media = entry.mime.startsWith(QStringLiteral("audio/")) || entry.mime.startsWith(QStringLiteral("video/"));
        const auto label = media ? tr("用默认应用播放")
            : entry.mime == QStringLiteral("application/pdf") ? tr("用默认应用预览") : tr("用默认应用打开");
        add(QStringLiteral("open"), label, exists);
    }
    if (!entry.decodedTarget.isEmpty()) {
        add(QStringLiteral("decode"), tr("查看真实地址"), true);
        add(QStringLiteral("copy_decoded"), tr("复制真实地址"), true);
    } else if (entry.kind == QStringLiteral("link")) {
        add(QStringLiteral("open"), QStringLiteral("打开链接"), true);
        add(QStringLiteral("copy_markdown"), QStringLiteral("复制 Markdown 链接"), true);
        if (LinkDownload::supports(QUrl(entry.text.trimmed(), QUrl::StrictMode))) {
            add(QStringLiteral("download"), tr("下载"), true);
            add(QStringLiteral("save_as"), tr("另存为"), true);
        }
    }
    if (readableText) {
        add(QStringLiteral("speak"), tr("朗读"), exists);
        add(QStringLiteral("trim"), tr("整理首尾空白"), exists);
        add(QStringLiteral("extract_links"), tr("提取链接与邮箱"), exists);
        add(QStringLiteral("segment"), tr("本地分词"), exists);
        add(QStringLiteral("todo"), tr("送入待办草稿"), exists);
    }
    if (entry.kind != QStringLiteral("folder")) {
        add(QStringLiteral("ask"), QStringLiteral("问小埃"), exists, true);
        add(QStringLiteral("summarize"), tr("请模型总结"), exists, true);
        add(QStringLiteral("translate"), tr("请模型翻译"), exists, true);
    }
    if (entry.kind == QStringLiteral("image")) {
        add(QStringLiteral("save_as"), tr("图片另存为"), exists);
        add(QStringLiteral("ocr"), tr("请模型提取文字"), exists, true);
        add(QStringLiteral("describe"), tr("请模型描述图片"), exists, true);
        add(QStringLiteral("todo"), tr("送入待办草稿"), exists);
    }
    return actions;
}

bool DeskStore::readText(const Entry &entry, QString &text, bool preserveBom)
{
    if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
        text = entry.text;
        return true;
    }
    const QString error = availabilityError(entry, true);
    if (!error.isEmpty())
        return fail(error);
    QFile file(entryUrl(entry).toLocalFile());
    if (!file.open(QIODevice::ReadOnly))
        return fail(QStringLiteral("无法读取文本：%1").arg(file.errorString()));
    constexpr qint64 maximumTextBytes = 8 * 1024 * 1024;
    if (file.size() > maximumTextBytes)
        return fail(QStringLiteral("本地文本工具限 8 MiB；可将完整原件送入聊天草稿。"));
    const QByteArray bytes = file.read(maximumTextBytes + 1);
    if (bytes.size() > maximumTextBytes)
        return fail(QStringLiteral("本地文本工具限 8 MiB；未截断原文。"));
    if (file.error() != QFileDevice::NoError || bytes.size() != file.size())
        return fail(QStringLiteral("文本读取失败：%1").arg(file.errorString()));
    QStringDecoder::Flags flags = QStringDecoder::Flag::Stateless;
    if (preserveBom) flags |= QStringDecoder::Flag::ConvertInitialBom;
    QStringDecoder decoder(QStringDecoder::Utf8, flags);
    text = decoder(bytes);
    if (decoder.hasError())
        return fail(QStringLiteral("此文件不是有效 UTF-8 文本；为避免损坏内容，未执行文本操作。"));
    return true;
}

bool DeskStore::segmentText(const QString &text)
{
    return segment(text, {});
}

bool DeskStore::segment(const QString &text, const QString &itemId)
{
    if (text.size() > std::numeric_limits<int32_t>::max())
        return fail(tr("原文超出分词器的位置范围；未截断或修改原文。"));
    UErrorCode status = U_ZERO_ERROR;
    const std::unique_ptr<UBreakIterator, decltype(&ubrk_close)> iterator(
        ubrk_open(UBRK_WORD, "zh", reinterpret_cast<const UChar *>(text.utf16()),
                  static_cast<int32_t>(text.size()), &status), &ubrk_close);
    if (U_FAILURE(status) || !iterator)
        return fail(tr("无法启动本地中文分词：%1").arg(QString::fromLatin1(u_errorName(status))));

    const QStringView original(text);
    QVariantList words;
    for (int32_t start = ubrk_first(iterator.get()), end = ubrk_next(iterator.get());
         end != UBRK_DONE; start = end, end = ubrk_next(iterator.get())) {
        if (ubrk_getRuleStatus(iterator.get()) < UBRK_WORD_NONE_LIMIT) continue;
        words.append(QVariantMap{{QStringLiteral("text"), original.sliced(start, end - start).toString()},
                                 {QStringLiteral("start"), start}, {QStringLiteral("end"), end}});
    }
    clearError();
    emit segmentationReady(words, itemId);
    return true;
}

QVariantList DeskStore::activeDownloads() const
{
    return m_linkDownload ? m_linkDownload->activeDownloads() : QVariantList{};
}

void DeskStore::cancelDownload(const QString &id)
{
    if (m_linkDownload) m_linkDownload->cancel(id);
}

bool DeskStore::downloadLink(const QUrl &url, bool chooseTarget, QWindow *window)
{
    const QString directory = QStandardPaths::writableLocation(QStandardPaths::DownloadLocation);
    const QString name = LinkDownload::suggestedName(url);
    auto start = [this, url](const QString &path, LinkDownload::Destination policy) {
        if (!m_linkDownload) {
            m_linkDownload = new LinkDownload(this);
            connect(m_linkDownload, &LinkDownload::activeDownloadsChanged, this, &DeskStore::activeDownloadsChanged);
            connect(m_linkDownload, &LinkDownload::cancelled, this, [this](const QString &path) {
                clearError();
                emit notice(tr("已取消下载：%1").arg(path));
            });
            connect(m_linkDownload, &LinkDownload::saved, this, [this](const QString &dest) {
                clearError();
                emit notice(tr("下载完成：%1").arg(dest));
            });
            connect(m_linkDownload, &LinkDownload::failed, this, [this](const QString &reason) {
                fail(tr("下载失败：%1").arg(reason));
            });
        }
        m_linkDownload->start(url, path, policy);
    };
    if (!chooseTarget) {
        if (directory.isEmpty() || !QDir().mkpath(directory))
            return fail(tr("下载失败：无法创建下载目录。"));
        start(QDir(directory).filePath(name), LinkDownload::Destination::AutoRename);
        return true;
    }
    if (!window) return fail(tr("请从传送门窗口选择下载位置。"));
    const QString suggested = QDir(directory.isEmpty() ? QDir::homePath() : directory).filePath(name);
    desktopServices().chooseDownloadTarget(*window, suggested, this, [this, start](const QString &path, bool replace) {
        if (path.isEmpty()) { emit notice(tr("已取消下载，未写入文件。")); return; }
        start(path, replace ? LinkDownload::Destination::Replace : LinkDownload::Destination::NewFile);
    });
    return true;
}

bool DeskStore::chooseSaveAs(const Entry &entry, QWindow *window)
{
    if (!window) return fail(QStringLiteral("请从传送门窗口选择另存位置。"));
    const auto source = entryUrl(entry).toLocalFile();
    QString expected = entry.blob.left(64);
    if (expected.isEmpty()) {
        // Bind a live reference to the bytes offered before the user chooses a destination.
        FactoryFile::Info info;
        QString error;
        if (!FactoryFile::inspect(source, {}, info, error)) return fail(error);
        expected = info.sha256;
    }
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::SaveFactoryOriginal, {}, this,
        [this, id = entry.id, key = entry.key, source, expected, mime = entry.mime,
         epoch = m_projectionEpoch, image = entry.kind == QStringLiteral("image")](const QList<QUrl> &files) {
            if (files.isEmpty()) { clearError(); emit notice(tr("已取消另存，未写入文件。")); return; }
            const int index = itemIndex(id);
            if (epoch != m_projectionEpoch || !portalReady() || index < 0 || m_entries.at(index).key != key
                || !offers(actionsFor(id), QStringLiteral("save_as"))) {
                fail(QStringLiteral("所选暂存原件已改变，未写入文件。")); return;
            }
            QString error;
            if (files.size() != 1) { fail(QStringLiteral("请选择一个新的本地文件。")); return; }
            const bool saved = image ? FactoryFile::saveImageAs(source, expected, mime, files.first(), error)
                                     : FactoryFile::saveAs(source, expected, files.first(), error);
            if (!saved) {
                fail(image ? tr("%1 暂存项未移除，可更换路径重试。").arg(error) : error);
                return;
            }
            clearError();
            emit notice((image ? tr("已另存图片：%1") : tr("已另存原件：%1")).arg(files.first().toLocalFile()));
        });
    return true;
}

void DeskStore::readAudioProperties(const QString &id, const QString &token)
{
    const int index = itemIndex(id);
    if (m_readingAudio || index < 0 || !m_entries.at(index).audioCandidate()) {
        emit audioPropertiesRead(token, {{"reason", tr("未能读取所选音频。")}});
        return;
    }
    const auto epoch = m_projectionEpoch;
    const auto key = m_entries.at(index).key;
    const auto current = [this, id, key, epoch]() -> const Entry * {
        const int pos = itemIndex(id);
        return portalReady() && epoch == m_projectionEpoch && pos >= 0 && m_entries.at(pos).key == key
            ? &m_entries.at(pos) : nullptr;
    };
    const auto finish = [this, token](const QVariantMap &report) {
        m_readingAudio = false;
        emit readingAudioPropertiesChanged();
        emit audioPropertiesRead(token, report);
    };
    m_readingAudio = true;
    emit readingAudioPropertiesChanged();
    prepareItem(id, [this, current, finish](bool prepared) {
        const auto *entry = current();
        if (!prepared || !entry || !entry->audioCandidate()) {
            finish({{"reason", tr("暂存原件不可用或已改变。")}});
            return;
        }
        // prepareItem resolves authenticated references and verifies service-owned bytes.
        // Never interpret a reference descriptor digest as the digest of its audio file.
        const auto path = entryUrl(*entry).toLocalFile();
        const auto digest = entry->localReference ? QString{} : entry->blob;
        using gxde::platform::AudioMetadata;
        auto *watcher = new QFutureWatcher<AudioMetadata>(this);
        connect(watcher, &QFutureWatcherBase::finished, this, [this, watcher, current, finish] {
            const auto result = watcher->result();
            watcher->deleteLater();
            const auto *entry = current();
            if (!entry || !availabilityError(*entry).isEmpty()) {
                finish({{"reason", tr("暂存原件不可用或已改变。")}});
            } else if (!result.stream) {
                finish({{"reason", result.reason}});
            } else {
                finish({{"duration", result.stream->durationText()}, {"bitRate", result.stream->bitRateText()}});
            }
        });
        QPromise<AudioMetadata> promise;
        promise.start();
        watcher->setFuture(promise.future());
        QThreadPool::globalInstance()->start([path, digest, promise = std::move(promise)]() mutable {
            promise.addResult(gxde::platform::audioMetadataReader().read(path, digest));
            promise.finish();
        });
    });
}

bool DeskStore::openConfirmedLocalItem(const QString &id)
{
    const int index = itemIndex(id);
    if (index < 0) return fail(tr("所选暂存项已移除，未打开文件。"));
    const Entry &entry = m_entries.at(index);
    const QUrl target = entryUrl(entry);
    if (entry.inspectOnly || !target.isLocalFile())
        return fail(tr("此暂存项不支持使用本地关联应用打开。"));
    const QString error = availabilityError(entry, true);
    if (!error.isEmpty()) return fail(tr("无法打开「%1」：%2").arg(entry.name, error));
    const auto mime = entry.kind == QStringLiteral("folder") ? QStringLiteral("inode/directory") : entry.mime;
    const auto status = gxde::platform::openLocalFile(target, mime);
    if (!status) return fail(tr("无法打开「%1」：%2").arg(entry.name, status.message));
    clearError();
    emit notice(tr("已向系统提交打开请求：%1").arg(entry.name));
    return true;
}

bool DeskStore::prepareSpeech(const QString &id)
{
    const auto current = [self = QPointer<DeskStore>(this), serial = ++m_speechSerial, revision = portalRevision()] {
        return self && self->m_speechSerial == serial && self->portalRevision() == revision;
    };
    const bool queued = m_portal->prepareSpeech(id, [this, id, current](std::optional<QString> text, const QString &error) {
        if (!current()) return;
        if (!error.isEmpty()) { fail(error); return; }
        if (text) { openSpeechPreview(id, std::move(*text)); return; }
        // The receipt identifies a blob, never a pathname. Resolve it through the usual local checks.
        prepareItem(id, [this, id, current](bool ok) {
            if (!ok || !current()) return;
            const auto index = itemIndex(id);
            if (index < 0 || !offers(actionsFor(id), QStringLiteral("speak"))) {
                fail(tr("所选原件不支持朗读。"));
                return;
            }
            QString body;
            if (readText(m_entries.at(index), body)) openSpeechPreview(id, std::move(body));
        });
    });
    return queued || fail(tr("朗读准备未提交，请在暂存服务就绪后重试。"));
}

void DeskStore::openSpeechPreview(const QString &id, QString text)
{
    constexpr qsizetype limit = 4000;
    const bool truncated = text.size() > limit;
    if (truncated) {
        const bool splitPair = text.at(limit - 1).isHighSurrogate() && text.at(limit).isLowSurrogate();
        text.truncate(limit - (splitPair ? 1 : 0));
    }
    if (text.trimmed().isEmpty()) { fail(tr("所选内容没有可朗读的文字。")); return; }
    clearError();
    emit speechRequested(id, text, truncated);
}

bool DeskStore::runAction(const QString &id, const QString &action, QWindow *window)
{
    if (!portalReady()) return fail(tr("暂存服务未连接，本次操作未提交。请连接后刷新暂存区。"));
    if (action == QStringLiteral("todo"))
        return runActions({id}, action, window);
    const int index = itemIndex(id);
    if (index < 0)
        return false;
    if (action == QStringLiteral("speak")) return prepareSpeech(id);
    if (m_entries.at(index).url.isEmpty() && !m_entries.at(index).blob.isEmpty()) {
        QPointer<QWindow> owner(window);
        return prepareItem(id, [this, id, action, owner](bool ok) { if (ok) runAction(id, action, owner); });
    }
    if (!offers(actionsFor(id), action))
        return fail(QStringLiteral("该操作不适用于当前内容，或原始文件已不可用。"));
    const Entry entry = m_entries.at(index);
    if (entry.kind == QStringLiteral("link") && (action == QStringLiteral("download") || action == QStringLiteral("save_as")))
        return downloadLink(QUrl(entry.text.trimmed(), QUrl::StrictMode), action == QStringLiteral("save_as"), window);
    if (action == QStringLiteral("save_as")) return chooseSaveAs(entry, window);
    if (action == QStringLiteral("inspect_file")) {
        FactoryFile::Info info;
        QString error;
        // A signed reference names a live file, not a verified copy of its bytes.
        if (entry.localReference) error = availabilityError(entry);
        if (!error.isEmpty() || !FactoryFile::inspect(entryUrl(entry).toLocalFile(), entry.blob.left(64), info, error))
            return fail(tr("无法查看「%1」的文件信息：%2").arg(entry.name, error));
        clearError();
        emit textResult(tr("查看文件信息"),
            tr("文件名：%1\nMIME：%2\n字节数：%3\nSHA-256：%4\n前 32 字节（十六进制）：%5")
                .arg(entry.name, entry.mime, QString::number(info.size), info.sha256, QString::fromLatin1(info.head.toHex())));
        return true;
    }
    if (action == QStringLiteral("ask") || !modelPrompt(action).isEmpty())
        return askItems({id}, modelPrompt(action));
    if (action == QStringLiteral("open")) {
        if (entry.kind == QStringLiteral("link"))
            emit openExternalRequested(QUrl(entry.text.trimmed()));
        else
            emit localOpenRequested(entry.id, entry.name, entryUrl(entry).toLocalFile());
        return true;
    }
    if (action == QStringLiteral("decode")) {
        clearError();
        emit decodedAddressRequested(entry.decodedTarget);
        return true;
    }
    if (action == QStringLiteral("copy")) {
        if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link")) {
            desktopServices().copyText(entry.text);
        } else {
            QMimeData *mime = createMimeData(id);
            if (!mime) return false;
            desktopServices().setClipboard(mime);
        }
        emit notice(QStringLiteral("已复制原始内容"));
        return true;
    }
    QString copied;
    if (action == QStringLiteral("copy_name"))
        copied = entry.name;
    else if (action == QStringLiteral("copy_path")) {
        const auto &source = entry.imageSource;
        if (!source.path.isEmpty()) {
            const QFileInfo info(source.path);
            FactoryFile::Info verified;
            QString error;
            if (!info.isFile() || info.size() != entry.size || info.canonicalFilePath() != source.path
                || nativeParentIdentity(source.path, false) != source.parentIdentity
                || !FactoryFile::inspect(source.path, entry.blob, verified, error))
                return fail(tr("引用路径身份已改变，未使用该路径。"));
            copied = source.path;
        } else {
            // Byte-only images have a verified delivery file, not a user-supplied source path.
            const auto error = availabilityError(entry, true);
            if (!error.isEmpty()) return fail(error);
            copied = entryUrl(entry).toLocalFile();
        }
    } else if (action == QStringLiteral("copy_decoded"))
        copied = entry.decodedTarget;
    else if (action == QStringLiteral("copy_markdown"))
        copied = QStringLiteral("[%1](<%2>)").arg(escapedMarkdown(entry.name), entry.text.trimmed());
    if (!copied.isNull()) {
        desktopServices().copyText(copied);
        emit notice(QStringLiteral("已复制"));
        return true;
    }
    QString text;
    if (!readText(entry, text, action == QStringLiteral("segment")))
        return false;
    if (action == QStringLiteral("trim")) {
        QStringList lines = text.split(u'\n');
        for (QString &line : lines)
            line = line.trimmed();
        emit textResult(QStringLiteral("整理后的文本（原文保留）"), lines.join(u'\n').trimmed());
        return true;
    }
    if (action == QStringLiteral("extract_links")) {
        emit textResult(tr("提取的链接与邮箱"), extractedLinks(text));
        return true;
    }
    if (action == QStringLiteral("segment"))
        return segment(text, id);
    return false;
}

bool DeskStore::runActions(const QStringList &ids, const QString &action, QWindow *window)
{
    if (!portalReady()) return fail(tr("暂存服务未连接，本次操作未提交。请连接后刷新暂存区。"));
    if (ids.isEmpty())
        return false;
    if (action == QStringLiteral("speak"))
        return ids.size() == 1 ? runAction(ids.first(), action, window) : fail(tr("请一次选择一项朗读。"));
    if (singleFileAction(action) && ids.size() != 1)
        return fail(QStringLiteral("请一次选择一个原件查看或另存。"));
    for (const auto &id : ids) {
        const auto index = itemIndex(id);
        if (index < 0) continue; // The action eligibility check below rejects a removed item.
        const Entry &entry = m_entries.at(index);
        if (action == QStringLiteral("todo") && entry.kind == QStringLiteral("image")) continue;
        if (entry.url.isEmpty() && !entry.blob.isEmpty()) {
            QPointer<QWindow> owner(window);
            return prepareItem(id, [this, ids, action, owner](bool ok) { if (ok) runActions(ids, action, owner); });
        }
    }
    for (const QString &id : ids) {
        if (!offers(actionsFor(id), action))
            return fail(QStringLiteral("所选内容不支持此操作；原始内容已保留。"));
    }
    if (action == QStringLiteral("ask") || !modelPrompt(action).isEmpty())
        return askItems(ids, modelPrompt(action));
    if (action == QStringLiteral("todo")) {
        QString draft;
        for (qsizetype i = 0; i < ids.size(); ++i) {
            const Entry &entry = m_entries.at(itemIndex(ids.at(i)));
            QString text;
            if (entry.kind == QStringLiteral("image")) text = entry.name;
            else if (!readText(entry, text, true)) return false;
            if (i > 0) draft += QStringLiteral("\n\n");
            draft += text;
        }
        clearError();
        emit todoRequested(draft);
        return true;
    }
    bool success = true;
    for (const QString &id : ids)
        success = runAction(id, action, window) && success;
    return success;
}

bool DeskStore::applyToAttachments(const QString &action, const QVariantList &attachments, QWindow *window)
{
    return stageAttachments(attachments, action, window);
}

void DeskStore::setTodoOnTop(bool enabled)
{
    if (m_todoOnTop == enabled || !saveWindowPreferences(enabled))
        return;
    m_todoOnTop = enabled;
    emit todoOnTopChanged();
}

PreferenceOutcome DeskStore::todoOnTopImportStatus(bool proposed) const
{
    if (m_unreadableState)
        return PreferenceOutcome::Unavailable;
    QFile file(QDir(m_directory).filePath(QStringLiteral("desk.json")));
    const QFileInfo info(file);
    if (!info.exists()) {
        return m_stateDigest.isEmpty() && preferenceTargetIsAbsent(info)
            ? PreferenceOutcome::Eligible : PreferenceOutcome::Unavailable;
    }
    if (info.isSymLink() || !info.isFile() || !file.open(QIODevice::ReadOnly))
        return PreferenceOutcome::Unavailable;
    const QByteArray bytes = file.readAll();
    if (file.error() != QFileDevice::NoError)
        return PreferenceOutcome::Unavailable;
    QJsonParseError error;
    const QJsonDocument document = QJsonDocument::fromJson(bytes, &error);
    const QJsonObject root = document.object();
    if (error.error != QJsonParseError::NoError || !document.isObject()
        || root.value(QStringLiteral("version")).toInt() != 1
        || !root.value(QStringLiteral("items")).isArray())
        return PreferenceOutcome::Unavailable;
    const QJsonValue onTop = root.value(QStringLiteral("todoOnTop"));
    if (onTop.isBool())
        return onTop.toBool() == proposed ? PreferenceOutcome::Kept : PreferenceOutcome::Conflict;
    if (!onTop.isUndefined() || m_stateDigest.isEmpty()
        || QCryptographicHash::hash(bytes, QCryptographicHash::Sha256) != m_stateDigest)
        return PreferenceOutcome::Unavailable;
    return PreferenceOutcome::Eligible;
}

PreferenceOutcome DeskStore::previewTodoOnTop(bool proposed) const
{
    const auto outcome = todoOnTopImportStatus(proposed);
    if (outcome == PreferenceOutcome::Eligible
        && !preferenceTargetAllowsWrite(QFileInfo(QDir(m_directory).filePath(QStringLiteral("desk.json")))))
        return PreferenceOutcome::Unavailable;
    return outcome;
}

PreferenceOutcome DeskStore::importTodoOnTop(bool proposed)
{
    const PreferenceOutcome outcome = todoOnTopImportStatus(proposed);
    if (outcome != PreferenceOutcome::Eligible) {
        if (outcome == PreferenceOutcome::Unavailable)
            fail(QStringLiteral("本地待办设置无法安全读取或已发生变化，未迁移。"));
        return outcome;
    }
    if (!preferenceTargetAllowsWrite(QFileInfo(QDir(m_directory).filePath(QStringLiteral("desk.json"))))) {
        fail(QStringLiteral("待办设置目标只读，未迁移。"));
        return PreferenceOutcome::WriteFailed;
    }
    if (!saveWindowPreferences(proposed))
        return PreferenceOutcome::WriteFailed;
    if (m_todoOnTop != proposed) {
        m_todoOnTop = proposed;
        emit todoOnTopChanged();
    }
    return PreferenceOutcome::Applied;
}

bool DeskStore::saveTodoGeometry(const QVariantMap &geometry)
{
    QVariantMap changes;
    for (const auto &key : {QStringLiteral("x"), QStringLiteral("y"),
                            QStringLiteral("width"), QStringLiteral("height")}) {
        const int value = geometry.value(key).toInt();
        if (value <= 0 && (key == QStringLiteral("width") || key == QStringLiteral("height")))
            return false;
        if (m_todoGeometry.value(key) != value)
            changes.insert(key, value);
    }
    if (changes.isEmpty())
        return true;
    if (!saveWindowPreferences(m_todoOnTop, &changes))
        return false;
    m_todoGeometry.insert(changes);
    emit todoGeometryChanged();
    return true;
}
