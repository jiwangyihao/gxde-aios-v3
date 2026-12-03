#include "DeskStore.h"
#include "FactoryFile.h"
#include "LinkDownload.h"
#include "input/SelectedFilePolicy.h"
#include "platform/DesktopServices.h"
#include "preferences/PreferenceTargetFile.h"
#include <gxde_portal/local_file_opener.h>

#include <QBuffer>
#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QImageReader>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QMimeData>
#include <QMimeDatabase>
#include <QRegularExpression>
#include <QSaveFile>
#include <QSet>
#include <QStandardPaths>
#include <QStringDecoder>
#include <QUuid>
#include <unicode/ubrk.h>

#include <algorithm>
#include <limits>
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
            const QString address = value.startsWith(u"www.", Qt::CaseInsensitive)
                ? QStringLiteral("http://") + value : value.toString();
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

void DeskStore::Entry::classifyFactory()
{
    inspectOnly = (kind == QStringLiteral("file") || kind == QStringLiteral("image")) && !registeredFactoryType(mime);
    if (inspectOnly) kind = QStringLiteral("file"); // A legacy image hint is not a decoder grant.
}

DeskStore::DeskStore(const QString &storageDirectory, QObject *parent)
    : QObject(parent), m_directory(QDir(storageDirectory).absolutePath())
{
    load();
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
        || !root.value(QStringLiteral("items")).isArray()
        || !root.value(QStringLiteral("todos")).isArray()) {
        corrupt(QStringLiteral("文件格式或版本无法识别"));
        return;
    }
    QList<Entry> entries;
    QSet<QString> ids;
    QSet<QString> keys;
    const QRegularExpression blobPattern(QStringLiteral("^[a-f0-9]{64}\\.[A-Za-z0-9][A-Za-z0-9.+-]*$"));
    for (const QJsonValue &value : root.value(QStringLiteral("items")).toArray()) {
        const QJsonObject object = value.toObject();
        Entry entry;
        entry.id = object.value(QStringLiteral("id")).toString();
        entry.key = object.value(QStringLiteral("key")).toString();
        entry.name = object.value(QStringLiteral("name")).toString();
        entry.mime = object.value(QStringLiteral("mime")).toString();
        entry.kind = object.value(QStringLiteral("kind")).toString();
        entry.text = object.value(QStringLiteral("text")).toString();
        entry.url = QUrl(object.value(QStringLiteral("url")).toString());
        entry.sourceParentIdentity = object.value(QStringLiteral("sourceParentIdentity")).toString();
        entry.blob = object.value(QStringLiteral("blob")).toString();
        entry.size = object.value(QStringLiteral("size")).toVariant().toLongLong();
        entry.pinned = object.value(QStringLiteral("pinned")).toBool();
        const bool textual = entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link");
        const bool fileKind = entry.kind == QStringLiteral("file") || entry.kind == QStringLiteral("image")
            || entry.kind == QStringLiteral("folder");
        if (entry.id.isEmpty() || entry.key.isEmpty() || ids.contains(entry.id) || keys.contains(entry.key)
            || (!textual && !fileKind)
            || (textual && (entry.text.isEmpty() || !entry.blob.isEmpty() || !entry.url.isEmpty()))
            || (fileKind && (entry.blob.isEmpty() ? !entry.url.isLocalFile()
                                                 : !blobPattern.match(entry.blob).hasMatch()))) {
            corrupt(QStringLiteral("暂存项目不完整"));
            return;
        }
        if (textual) {
            entry.decodedTarget = decodedThunderTarget(entry.text);
            if (!entry.decodedTarget.isEmpty()) entry.kind = QStringLiteral("link");
        }
        entry.classifyFactory();
        ids.insert(entry.id);
        keys.insert(entry.key);
        entries.append(std::move(entry));
    }
    QVariantList todos;
    ids.clear();
    for (const QJsonValue &value : root.value(QStringLiteral("todos")).toArray()) {
        const QVariantMap todo = value.toObject().toVariantMap();
        const QString id = todo.value(QStringLiteral("id")).toString();
        if (id.isEmpty() || ids.contains(id) || todo.value(QStringLiteral("text")).toString().trimmed().isEmpty()
            || !value.toObject().value(QStringLiteral("done")).isBool()) {
            corrupt(QStringLiteral("待办项目不完整"));
            return;
        }
        ids.insert(id);
        todos.append(todo);
    }
    m_entries = std::move(entries);
    m_todos = std::move(todos);
    m_todoOnTop = root.value(QStringLiteral("todoOnTop")).toBool(true);
    m_todoGeometry = root.value(QStringLiteral("todoGeometry")).toObject().toVariantMap();
    m_stateDigest = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
}

bool DeskStore::saveState(const QList<Entry> &entries, const QVariantList &todos,
                          bool onTop, const QVariantMap &geometry)
{
    QJsonArray items;
    for (const Entry &entry : entries) {
        QJsonObject row{{QStringLiteral("id"), entry.id},
                                 {QStringLiteral("key"), entry.key},
                                 {QStringLiteral("name"), entry.name},
                                 {QStringLiteral("mime"), entry.mime},
                                 {QStringLiteral("kind"), entry.kind},
                                 {QStringLiteral("text"), entry.text},
                                 {QStringLiteral("url"), entry.url.toString(QUrl::FullyEncoded)},
                                 {QStringLiteral("blob"), entry.blob},
                                 {QStringLiteral("size"), entry.size},
                                 {QStringLiteral("pinned"), entry.pinned}};
        if (!entry.sourceParentIdentity.isEmpty()) row.insert(QStringLiteral("sourceParentIdentity"), entry.sourceParentIdentity);
        items.append(std::move(row));
    }
    const QJsonObject state{
        {QStringLiteral("version"), 1}, {QStringLiteral("items"), items},
        {QStringLiteral("todos"), QJsonArray::fromVariantList(todos)},
        {QStringLiteral("todoOnTop"), onTop},
        {QStringLiteral("todoGeometry"), QJsonObject::fromVariantMap(geometry)}};
    return commitCurrentManifest(&state);
}

bool DeskStore::commitCurrentManifest(const QJsonObject *replacement)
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
        const QFileInfo info(path);
        if (preferenceTargetIsAbsent(info)) {
            if (!m_stateDigest.isEmpty()) return tr("原暂存清单已移走，未用旧记录覆盖。请重新启动桌面工作台后重试。");
        } else {
            QFile current(path);
            if (!info.isFile() || info.isSymLink() || !current.open(QIODevice::ReadOnly))
                return tr("当前暂存清单无法读取；本次操作未保存。");
            QCryptographicHash hash(QCryptographicHash::Sha256);
            if (!hash.addData(&current) || current.error() != QFileDevice::NoError)
                return tr("无法核对暂存清单版本；本次操作未保存。");
            if (hash.result() != m_stateDigest)
                return tr("暂存清单已在其他窗口更改；本次操作未保存。请重新启动桌面工作台，载入最新清单后重试。");
        }
        if (!replacement) return {};
        QSaveFile file(path);
        if (!file.open(QIODevice::WriteOnly))
            return QStringLiteral("无法保存本地数据：%1").arg(file.errorString());
        const QByteArray bytes = QJsonDocument(*replacement).toJson(QJsonDocument::Compact);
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

bool DeskStore::replaceItems(QList<Entry> entries)
{
    if (!saveState(entries, m_todos, m_todoOnTop, m_todoGeometry))
        return false;
    m_entries = std::move(entries);
    emit itemsChanged();
    return true;
}

bool DeskStore::replaceTodos(QVariantList todos)
{
    if (!saveState(m_entries, todos, m_todoOnTop, m_todoGeometry))
        return false;
    m_todos = std::move(todos);
    emit todosChanged();
    return true;
}

QUrl DeskStore::entryUrl(const Entry &entry) const
{
    return entry.blob.isEmpty() ? entry.url
        : QUrl::fromLocalFile(QDir(m_directory).filePath(QStringLiteral("originals/") + entry.blob));
}

QString DeskStore::availabilityError(const Entry &entry, bool verify) const
{
    if (entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link"))
        return {};
    const QString path = entryUrl(entry).toLocalFile();
    const QFileInfo info(path);
    if (!info.exists())
        return entry.blob.isEmpty() ? QStringLiteral("暂时无法访问引用的源路径，未保存原件；暂存记录已保留。")
                                    : QStringLiteral("已保存的原件缺失；暂存记录已保留。");
    if (entry.kind == QStringLiteral("folder"))
        return info.isDir() && info.isReadable() ? QString() : QStringLiteral("文件夹不可读取。");
    if (!info.isFile() || !info.isReadable())
        return QStringLiteral("原件不可读取；暂存记录已保留。");
    if (entry.kind == QStringLiteral("image") && info.size() > maximumImageBytes)
        return QStringLiteral("图像限制为每张 20 MiB；未缩放或截断原件。");
    if (!entry.blob.isEmpty() && info.size() != entry.size)
        return QStringLiteral("已保存的原件大小不符，可能已损坏；暂存记录已保留。");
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
        error = QStringLiteral("已保存的原件校验失败，内容已损坏；未改用源路径，暂存记录已保留。");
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
    const bool owned = !entry.blob.isEmpty();
    const bool sourceAvailable = entry.url.isLocalFile() && QFileInfo(entry.url.toLocalFile()).isReadable();
    const bool textual = entry.kind == QStringLiteral("text") || entry.kind == QStringLiteral("link");
    const QString state = textual ? QStringLiteral("local-text")
        : owned ? !error.isEmpty() ? QStringLiteral("original-unavailable")
                  : !entry.url.isEmpty() && !sourceAvailable ? QStringLiteral("saved-original-source-missing")
                                                            : QStringLiteral("saved-original")
                : error.isEmpty() ? QStringLiteral("reference") : QStringLiteral("reference-missing");
    return {{QStringLiteral("id"), entry.id}, {QStringLiteral("name"), entry.name},
            {QStringLiteral("mime"), entry.mime}, {QStringLiteral("kind"), entry.kind},
            {QStringLiteral("inspectOnly"), entry.inspectOnly},
            {QStringLiteral("text"), entry.text}, {QStringLiteral("url"), entryUrl(entry)},
            {QStringLiteral("sourceUrl"), entry.url}, {QStringLiteral("sourceAvailable"), sourceAvailable},
            {QStringLiteral("sha256"), owned ? entry.blob.left(64) : QString()},
            {QStringLiteral("size"), entry.size}, {QStringLiteral("pinned"), entry.pinned},
            {QStringLiteral("available"), error.isEmpty()}, {QStringLiteral("availabilityError"), error},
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
    if (sources != 1)
        return fail(QStringLiteral("每个附件必须且只能包含原始文件、原始字节或文本中的一种。"));
    entry.id = newId();
    entry.name = attachment.value(QStringLiteral("name")).toString();
    entry.mime = attachment.value(QStringLiteral("mime")).toString();
    QMimeDatabase mimeDatabase;
    if (attachment.contains(QStringLiteral("text"))) {
        entry.text = attachment.value(QStringLiteral("text")).toString();
        if (entry.text.isEmpty())
            return fail(QStringLiteral("不能暂存空文本。"));
        entry.decodedTarget = decodedThunderTarget(entry.text);
        entry.kind = !entry.decodedTarget.isEmpty() || isLink(entry.text) ? QStringLiteral("link") : QStringLiteral("text");
        entry.mime = QStringLiteral("text/plain");
        const QByteArray utf8 = entry.text.toUtf8();
        entry.key = QStringLiteral("text:")
            + QString::fromLatin1(QCryptographicHash::hash(utf8, QCryptographicHash::Sha256).toHex());
        if (entry.name.isEmpty() && entry.kind == QStringLiteral("link")) {
            const QUrl target(entry.decodedTarget.isEmpty() ? entry.text.trimmed() : entry.decodedTarget);
            entry.name = target.fileName(QUrl::FullyDecoded);
            if (entry.name.isEmpty()) entry.name = target.host();
        }
        if (entry.name.isEmpty())
            entry.name = textName(entry.text);
        entry.size = utf8.size();
        return true;
    }
    QString hash;
    if (attachment.contains(QStringLiteral("url"))) {
        const QUrl url = attachment.value(QStringLiteral("url")).toUrl();
        if (!url.isLocalFile()) {
            if (isLink(url.toString()))
                return normalize({{QStringLiteral("text"), url.toString()},
                                  {QStringLiteral("name"), entry.name}}, entry);
            return fail(QStringLiteral("这里只能暂存本地文件或 HTTP(S) / 邮件链接。"));
        }
        const QFileInfo file(url.toLocalFile());
        if (!file.exists() || !file.isReadable() || (!file.isFile() && !file.isDir()))
            return fail(QStringLiteral("文件不存在或不可读取：%1").arg(file.filePath()));
        entry.url = QUrl::fromLocalFile(file.absoluteFilePath());
        if (entry.name.isEmpty())
            entry.name = file.fileName();
        const auto detected = mimeDatabase.mimeTypeForFile(file, QMimeDatabase::MatchContent);
        if (detected.name().startsWith(QStringLiteral("image/")))
            entry.mime = detected.name();
        else if (entry.mime.startsWith(QStringLiteral("image/")))
            return fail(QStringLiteral("文件内容不是可识别的图像：%1").arg(entry.name));
        else if (entry.mime.isEmpty())
            entry.mime = fileReferenceMime(file.fileName(), detected);
        entry.kind = file.isDir() ? QStringLiteral("folder")
            : entry.mime.startsWith(QStringLiteral("image/")) ? QStringLiteral("image") : QStringLiteral("file");
        entry.classifyFactory();
        entry.size = file.size();
        if (entry.kind != QStringLiteral("image") && !entry.inspectOnly) {
            entry.url = QUrl::fromLocalFile(file.canonicalFilePath());
            entry.key = QStringLiteral("file:") + entry.url.toString(QUrl::FullyEncoded);
            entry.sourceParentIdentity = nativeParentIdentity(entry.url.toLocalFile(), false);
            return true;
        }
        if (entry.kind == QStringLiteral("image")) {
            if (entry.size > maximumImageBytes)
                return fail(QStringLiteral("图像限制为每张 20 MiB；未缩放、截断或替换原件：%1").arg(entry.name));
            QImageReader reader(file.absoluteFilePath());
            if (!reader.canRead() || !reader.size().isValid())
                return fail(QStringLiteral("无法读取图像格式：%1").arg(entry.name));
        }
        QFile source(file.absoluteFilePath());
        if (!source.open(QIODevice::ReadOnly))
            return fail(QStringLiteral("无法读取原件：%1").arg(source.errorString()));
        QString error;
        hash = fileDigest(source, entry.size, error);
        if (!error.isEmpty())
            return fail(error);
        entry.pendingFile = file.absoluteFilePath();
    } else {
        entry.pendingBytes = attachment.value(QStringLiteral("data")).toByteArray();
        entry.size = entry.pendingBytes.size();
        const auto detected = mimeDatabase.mimeTypeForData(entry.pendingBytes);
        if (detected.name().startsWith(QStringLiteral("image/")))
            entry.mime = detected.name();
        else if (entry.mime.startsWith(QStringLiteral("image/")))
            return fail(QStringLiteral("原始字节不是可识别的图像：%1").arg(entry.name));
        else if (entry.mime.isEmpty())
            entry.mime = fileReferenceMime(entry.name, detected);
        entry.kind = entry.mime.startsWith(QStringLiteral("image/")) ? QStringLiteral("image") : QStringLiteral("file");
        entry.classifyFactory();
        if (entry.kind == QStringLiteral("image")) {
            if (entry.size > maximumImageBytes)
                return fail(QStringLiteral("图像限制为每张 20 MiB；未缩放、截断或替换原件。"));
            QBuffer buffer(&entry.pendingBytes);
            buffer.open(QIODevice::ReadOnly);
            QImageReader reader(&buffer);
            if (!reader.canRead() || !reader.size().isValid())
                return fail(QStringLiteral("无法读取图像格式：%1").arg(entry.name));
        }
        hash = QString::fromLatin1(QCryptographicHash::hash(entry.pendingBytes, QCryptographicHash::Sha256).toHex());
    }
    entry.pendingOriginal = true;
    entry.key = QStringLiteral("data:") + hash;
    QString suffix = mimeDatabase.mimeTypeForName(entry.mime).preferredSuffix();
    if (suffix.isEmpty())
        suffix = QStringLiteral("bin");
    entry.blob = hash + u'.' + suffix;
    if (entry.name.isEmpty())
        entry.name = QStringLiteral("原始附件.") + suffix;
    return true;
}

bool DeskStore::writeOriginal(Entry &entry)
{
    if (!entry.pendingOriginal)
        return true;
    if (m_unreadableState) return fail(tr("当前桌面数据不可读取，未写入原件。"));
    const QString directory = QDir(m_directory).filePath(QStringLiteral("originals"));
    if (!QDir().mkpath(directory))
        return fail(QStringLiteral("无法创建原件保存目录。"));
    const QString path = QDir(directory).filePath(entry.blob);
    if (!availabilityError(entry, true).isEmpty()) {
        QFile source(entry.pendingFile);
        QBuffer bytes(&entry.pendingBytes);
        QIODevice *input = entry.pendingFile.isEmpty() ? static_cast<QIODevice *>(&bytes) : &source;
        if (!input->open(QIODevice::ReadOnly))
            return fail(QStringLiteral("无法读取附件原件：%1").arg(input->errorString()));
        QSaveFile file(path);
        if (!file.open(QIODevice::WriteOnly))
            return fail(QStringLiteral("无法保存附件原件：%1").arg(file.errorString()));
        QCryptographicHash hash(QCryptographicHash::Sha256);
        char buffer[64 * 1024];
        qint64 total = 0;
        for (;;) {
            const qint64 count = input->read(buffer, sizeof(buffer));
            if (count < 0)
                return fail(QStringLiteral("附件原件读取失败：%1").arg(input->errorString()));
            if (count == 0)
                break;
            total += count;
            if (total > entry.size)
                return fail(QStringLiteral("读取期间原件大小已改变；未保存不完整的内容。"));
            hash.addData(QByteArrayView(buffer, count));
            if (file.write(buffer, count) != count)
                return fail(QStringLiteral("无法保存附件原件：%1").arg(file.errorString()));
        }
        if (total != entry.size || QString::fromLatin1(hash.result().toHex()) != entry.blob.left(64))
            return fail(QStringLiteral("读取期间原件内容已改变；未替换已保存的内容，请重新导入。"));
        if (!file.commit())
            return fail(QStringLiteral("无法保存附件原件：%1").arg(file.errorString()));
        const QFileInfo info(path);
        m_originalChecks.insert(path, {info.size(), info.lastModified(),
                                      info.fileTime(QFileDevice::FileMetadataChangeTime), {}});
    }
    entry.pendingBytes.clear();
    entry.pendingFile.clear();
    entry.pendingOriginal = false;
    return true;
}

QStringList DeskStore::addAttachments(const QVariantList &attachments)
{
    return stageAttachments(attachments, {});
}

QStringList DeskStore::stageAttachments(const QVariantList &attachments, const QString &requiredAction)
{
    if (singleFileAction(requiredAction) && attachments.size() != 1) {
        fail(QStringLiteral("请一次选择一个原件查看或另存。"));
        return {};
    }
    if (attachments.isEmpty())
        return {};
    QList<Entry> entries = m_entries;
    QStringList ids;
    int insertionIndex = 0;
    for (const QVariant &value : attachments) {
        Entry entry;
        if (!normalize(value.toMap(), entry))
            return {};
        if (!requiredAction.isEmpty() && !offers(factoryActions(entry, true), requiredAction)) {
            fail(QStringLiteral("投递的内容不支持此动作；未暂存、打开或发送。"));
            return {};
        }
        auto existing = std::find_if(entries.begin(), entries.end(), [&entry](const Entry &candidate) {
            return candidate.key == entry.key;
        });
        if (existing != entries.end()) {
            if (ids.contains(existing->id))
                continue;
            entry.id = existing->id;
            entry.pinned = existing->pinned;
            if (!existing->url.isEmpty() || entry.url.isEmpty() || entry.url == entryUrl(*existing)) {
                // Preserve source/name on repeated imports and drops of our own cache URI.
                entry.name = existing->name;
                entry.url = existing->url;
            }
            entries.erase(existing);
        } else {
            if (entries.size() >= maximumItems()) {
                fail(QStringLiteral("暂存区已达 %1 项；请移除不需要的内容后重试，现有内容不会被自动丢弃。")
                         .arg(maximumItems()));
                return {};
            }
        }
        ids.append(entry.id);
        entries.insert(insertionIndex++, std::move(entry));
    }
    for (Entry &entry : entries) {
        if (!writeOriginal(entry))
            return {};
    }
    // Re-staging identical content reuses its row ID, not the old transfer's custody.
    if (!m_drag.token.isEmpty() && ids.contains(m_drag.itemId))
        m_drag.protectedItem = true;
    if (!replaceItems(std::move(entries)))
        return {};
    emit notice(QStringLiteral("已保存 %1 项原始内容").arg(ids.size()));
    return ids;
}

bool DeskStore::setPinned(const QString &id, bool pinned)
{
    const int index = itemIndex(id);
    if (index < 0)
        return false;
    if (m_entries.at(index).pinned == pinned)
        return true;
    if (pinned && m_drag.itemId == id)
        m_drag.protectedItem = true;
    QList<Entry> entries = m_entries;
    entries[index].pinned = pinned;
    return replaceItems(std::move(entries));
}

bool DeskStore::moveItem(const QString &id, int index)
{
    const int source = itemIndex(id);
    if (source < 0 || index < 0 || index >= m_entries.size())
        return false;
    if (source == index)
        return true;
    QList<Entry> entries = m_entries;
    entries.move(source, index);
    return replaceItems(std::move(entries));
}

bool DeskStore::removeItems(const QStringList &ids)
{
    const QSet<QString> selected(ids.begin(), ids.end());
    QList<Entry> entries = m_entries;
    entries.removeIf([&selected](const Entry &entry) { return selected.contains(entry.id); });
    if (entries.size() == m_entries.size())
        return true;
    // Original paths remain stable for receivers reading URIs asynchronously and chat drafts.
    // Removing a staging reference must never delete the source file or its preserved bytes.
    return replaceItems(std::move(entries));
}

bool DeskStore::removeMissing()
{
    if (m_unreadableState)
        return fail(QStringLiteral("暂存数据未载入，未清理任何引用；请先修复本地数据文件后重新启动。"));
    QList<Entry> entries = m_entries;
    const auto removed = entries.removeIf([](const Entry &entry) {
        return !entry.pinned && entry.blob.isEmpty()
            && entry.kind != QStringLiteral("text") && entry.kind != QStringLiteral("link")
            && entry.url.isLocalFile() && confirmedMissingLeaf(entry.url.toLocalFile(), entry.sourceParentIdentity);
    });
    if (removed == 0) {
        if (!commitCurrentManifest(nullptr)) return false;
        emit notice(QStringLiteral("没有可清理的已确认缺失且未固定的引用；其他暂存内容均已保留。"));
        return true;
    }
    if (!replaceItems(std::move(entries)))
        return false;
    emit notice(QStringLiteral("已清理 %1 项已确认缺失且未固定的引用；固定项、已保存原件及无法确认缺失的引用均已保留。")
                    .arg(removed));
    return true;
}

void DeskStore::refreshAvailability()
{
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
        mime = new QMimeData;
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
    m_drag = {newId(), id, entry.pinned, false};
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
        emit notice(tr("交付未确认，暂存原件已保留。请在目标应用核对后再手动移除。"));
        return false;
    }
    if (delivery == DragDelivery::NotDelivered) {
        emit notice(tr("拖动已取消或未被接收，暂存原件已保留。"));
        return false;
    }
    if (delivery != DragDelivery::ConfirmedExternal || drag.protectedItem || m_entries.at(index).pinned)
        return false;
    const QString error = availabilityError(m_entries.at(index), true);
    if (!error.isEmpty()) {
        fail(QStringLiteral("原件交付未完成，暂存记录已保留：%1").arg(error));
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
            attachment.insert(QStringLiteral("sourceUrl"), entry.url);
            attachment.insert(QStringLiteral("owned"), true);
        }
    }
    return true;
}

bool DeskStore::askItems(const QStringList &ids, const QString &prompt)
{
    QVariantList attachments;
    QStringList texts;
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
    return factoryActions(entry, available(entry));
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
    if (entry.inspectOnly) {
        add(QStringLiteral("inspect_file"), QStringLiteral("查看文件信息"), exists);
        add(QStringLiteral("save_as"), QStringLiteral("另存为"), exists);
        return actions;
    }
    add(QStringLiteral("copy"), text ? QStringLiteral("复制原文") : QStringLiteral("复制原件"), exists);
    add(QStringLiteral("copy_name"), QStringLiteral("复制名称"), true);
    if (!text) {
        add(QStringLiteral("copy_path"), QStringLiteral("复制文件路径"), true);
        const bool media = entry.mime.startsWith(QStringLiteral("audio/")) || entry.mime.startsWith(QStringLiteral("video/"));
        const auto label = media ? tr("用默认应用播放")
            : entry.mime == QStringLiteral("application/pdf") ? tr("用默认应用预览") : tr("用默认应用打开");
        add(QStringLiteral("open"), label, exists);
    }
    if (!entry.decodedTarget.isEmpty()) {
        add(QStringLiteral("copy_decoded"), QStringLiteral("复制真实地址"), true);
    } else if (entry.kind == QStringLiteral("link")) {
        add(QStringLiteral("open"), QStringLiteral("打开链接"), true);
        add(QStringLiteral("copy_markdown"), QStringLiteral("复制 Markdown 链接"), true);
        if (LinkDownload::supports(QUrl(entry.text.trimmed(), QUrl::StrictMode))) {
            add(QStringLiteral("download"), tr("下载"), true);
            add(QStringLiteral("save_as"), tr("另存为"), true);
        }
    }
    if (readableText) {
        add(QStringLiteral("trim"), QStringLiteral("整理首尾空白"), exists);
        add(QStringLiteral("extract_links"), QStringLiteral("提取链接与邮箱"), exists);
        add(QStringLiteral("segment"), QStringLiteral("本地分词"), exists);
        add(QStringLiteral("todo"), QStringLiteral("加入待办"), exists);
    }
    if (entry.kind != QStringLiteral("folder")) {
        add(QStringLiteral("ask"), QStringLiteral("送入聊天草稿"), exists, true);
        add(QStringLiteral("summarize"), QStringLiteral("请模型总结"), exists, true);
        add(QStringLiteral("translate"), QStringLiteral("请模型翻译"), exists, true);
    }
    if (entry.kind == QStringLiteral("image")) {
        add(QStringLiteral("save_as"), tr("图片另存为"), exists);
        add(QStringLiteral("ocr"), QStringLiteral("请模型提取文字"), exists, true);
        add(QStringLiteral("describe"), QStringLiteral("请模型描述图片"), exists, true);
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
    if (text.size() > std::numeric_limits<int32_t>::max())
        return fail(tr("原文超出分词器的位置范围；未截断或修改原文。"));
    UErrorCode status = U_ZERO_ERROR;
    const std::unique_ptr<UBreakIterator, decltype(&ubrk_close)> iterator(
        ubrk_open(UBRK_WORD, "zh", reinterpret_cast<const UChar *>(text.utf16()),
                  static_cast<int32_t>(text.size()), &status), &ubrk_close);
    if (U_FAILURE(status) || !iterator)
        return fail(tr("无法启动本地中文分词：%1").arg(QString::fromLatin1(u_errorName(status))));

    const QStringView original(text);
    QString lines;
    for (int32_t start = ubrk_first(iterator.get()), end = ubrk_next(iterator.get());
         end != UBRK_DONE; start = end, end = ubrk_next(iterator.get())) {
        if (ubrk_getRuleStatus(iterator.get()) < UBRK_WORD_NONE_LIMIT) continue;
        if (!lines.isEmpty()) lines += u'\n';
        lines += original.sliced(start, end - start);
        lines += QStringLiteral("\t[%1, %2)").arg(start).arg(end);
    }
    clearError();
    emit textResult(tr("中文分词 · 原文区间 UTF-16 [起点, 终点)"), lines);
    return true;
}

bool DeskStore::downloadLink(const QUrl &url, bool chooseTarget, QWindow *window)
{
    const QString directory = QStandardPaths::writableLocation(QStandardPaths::DownloadLocation);
    const QString name = LinkDownload::suggestedName(url);
    auto start = [this, url](const QString &path, LinkDownload::Destination policy) {
        if (!m_linkDownload) {
            m_linkDownload = new LinkDownload(this);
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
         image = entry.kind == QStringLiteral("image")](const QList<QUrl> &files) {
            if (files.isEmpty()) { clearError(); emit notice(tr("已取消另存，未写入文件。")); return; }
            const int index = itemIndex(id);
            if (index < 0 || m_entries.at(index).key != key || !offers(actionsFor(id), QStringLiteral("save_as"))) {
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
    if (!status) return fail(tr("无法打开「%1」：%2 暂存原件已保留。").arg(entry.name, status.message));
    clearError();
    emit notice(tr("已向系统提交打开请求：%1").arg(entry.name));
    return true;
}

bool DeskStore::runAction(const QString &id, const QString &action, QWindow *window)
{
    const int index = itemIndex(id);
    if (index < 0)
        return false;
    if (!offers(actionsFor(id), action))
        return fail(QStringLiteral("该操作不适用于当前内容，或原始文件已不可用。"));
    const Entry entry = m_entries.at(index);
    if (entry.kind == QStringLiteral("link") && (action == QStringLiteral("download") || action == QStringLiteral("save_as")))
        return downloadLink(QUrl(entry.text.trimmed(), QUrl::StrictMode), action == QStringLiteral("save_as"), window);
    if (action == QStringLiteral("save_as")) return chooseSaveAs(entry, window);
    if (action == QStringLiteral("inspect_file")) {
        FactoryFile::Info info;
        QString error;
        if (!FactoryFile::inspect(entryUrl(entry).toLocalFile(), entry.blob.left(64), info, error)) return fail(error);
        clearError();
        emit textResult(QStringLiteral("查看文件信息"),
            QStringLiteral("文件名：%1\nMIME：%2\n字节数：%3\nSHA-256：%4\n前 32 字节（十六进制）：%5")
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
    else if (action == QStringLiteral("copy_path"))
        copied = (entry.url.isLocalFile() ? entry.url : entryUrl(entry)).toLocalFile();
    else if (action == QStringLiteral("copy_decoded"))
        copied = entry.decodedTarget;
    else if (action == QStringLiteral("copy_markdown"))
        copied = QStringLiteral("[%1](<%2>)").arg(escapedMarkdown(entry.name),
                    QUrl(entry.text.trimmed()).toString(QUrl::FullyEncoded));
    if (!copied.isNull()) {
        desktopServices().copyText(copied);
        emit notice(QStringLiteral("已复制"));
        return true;
    }
    QString text;
    if (!readText(entry, text, action == QStringLiteral("segment")))
        return false;
    if (action == QStringLiteral("todo")) {
        if (addTodo(text).isEmpty())
            return false;
        emit todoRequested();
        return true;
    }
    if (action == QStringLiteral("trim")) {
        QStringList lines = text.split(u'\n');
        for (QString &line : lines)
            line = line.trimmed();
        emit textResult(QStringLiteral("整理后的文本（原文保留）"), lines.join(u'\n').trimmed());
        return true;
    }
    if (action == QStringLiteral("extract_links")) {
        emit textResult(QStringLiteral("提取的链接与邮箱"), extractedLinks(text));
        return true;
    }
    if (action == QStringLiteral("segment"))
        return segmentText(text);
    return false;
}

bool DeskStore::runActions(const QStringList &ids, const QString &action, QWindow *window)
{
    if (ids.isEmpty())
        return false;
    if (singleFileAction(action) && ids.size() != 1)
        return fail(QStringLiteral("请一次选择一个原件查看或另存。"));
    for (const QString &id : ids) {
        if (!offers(actionsFor(id), action))
            return fail(QStringLiteral("所选内容不支持此操作；原始内容已保留。"));
    }
    if (action == QStringLiteral("ask") || !modelPrompt(action).isEmpty())
        return askItems(ids, modelPrompt(action));
    bool success = true;
    for (const QString &id : ids)
        success = runAction(id, action, window) && success;
    return success;
}

bool DeskStore::applyToAttachments(const QString &action, const QVariantList &attachments, QWindow *window)
{
    return runActions(stageAttachments(attachments, action), action, window);
}

int DeskStore::todoIndex(const QString &id) const
{
    for (int i = 0; i < m_todos.size(); ++i) {
        if (m_todos.at(i).toMap().value(QStringLiteral("id")).toString() == id)
            return i;
    }
    return -1;
}

QString DeskStore::addTodo(const QString &text)
{
    if (text.trimmed().isEmpty()) {
        fail(QStringLiteral("请先输入待办内容。"));
        return {};
    }
    const QString id = newId();
    QVariantList todos = m_todos;
    todos.prepend(QVariantMap{{QStringLiteral("id"), id}, {QStringLiteral("text"), text.trimmed()},
                             {QStringLiteral("done"), false},
                             {QStringLiteral("createdAt"), QDateTime::currentDateTimeUtc().toString(Qt::ISODateWithMs)}});
    return replaceTodos(std::move(todos)) ? id : QString();
}

bool DeskStore::editTodo(const QString &id, const QString &text)
{
    const int index = todoIndex(id);
    if (index < 0)
        return false;
    if (text.trimmed().isEmpty())
        return fail(QStringLiteral("待办内容不能为空。"));
    QVariantList todos = m_todos;
    QVariantMap todo = todos.at(index).toMap();
    todo.insert(QStringLiteral("text"), text.trimmed());
    todos[index] = todo;
    return replaceTodos(std::move(todos));
}

bool DeskStore::setTodoDone(const QString &id, bool done)
{
    const int index = todoIndex(id);
    if (index < 0)
        return false;
    QVariantList todos = m_todos;
    QVariantMap todo = todos.at(index).toMap();
    if (todo.value(QStringLiteral("done")).toBool() == done)
        return true;
    todo.insert(QStringLiteral("done"), done);
    todos[index] = todo;
    return replaceTodos(std::move(todos));
}

bool DeskStore::removeTodo(const QString &id)
{
    const int index = todoIndex(id);
    if (index < 0)
        return false;
    QVariantList todos = m_todos;
    todos.removeAt(index);
    return replaceTodos(std::move(todos));
}

bool DeskStore::moveTodo(const QString &id, int index)
{
    const int source = todoIndex(id);
    if (source < 0 || index < 0 || index >= m_todos.size())
        return false;
    if (source == index)
        return true;
    QVariantList todos = m_todos;
    todos.move(source, index);
    return replaceTodos(std::move(todos));
}

bool DeskStore::clearCompletedTodos()
{
    QVariantList todos = m_todos;
    todos.removeIf([](const QVariant &value) { return value.toMap().value(QStringLiteral("done")).toBool(); });
    if (todos.size() == m_todos.size())
        return true;
    return replaceTodos(std::move(todos));
}

void DeskStore::setTodoOnTop(bool enabled)
{
    if (m_todoOnTop == enabled || !saveState(m_entries, m_todos, enabled, m_todoGeometry))
        return;
    m_todoOnTop = enabled;
    emit todoOnTopChanged();
}

PreferenceOutcome DeskStore::todoOnTopImportStatus(bool proposed, QJsonObject *state) const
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
        || !root.value(QStringLiteral("items")).isArray()
        || !root.value(QStringLiteral("todos")).isArray())
        return PreferenceOutcome::Unavailable;
    const QJsonValue onTop = root.value(QStringLiteral("todoOnTop"));
    if (onTop.isBool())
        return onTop.toBool() == proposed ? PreferenceOutcome::Kept : PreferenceOutcome::Conflict;
    if (!onTop.isUndefined() || m_stateDigest.isEmpty()
        || QCryptographicHash::hash(bytes, QCryptographicHash::Sha256) != m_stateDigest)
        return PreferenceOutcome::Unavailable;
    if (state)
        *state = root;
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
    QJsonObject state;
    const PreferenceOutcome outcome = todoOnTopImportStatus(proposed, &state);
    if (outcome != PreferenceOutcome::Eligible) {
        if (outcome == PreferenceOutcome::Unavailable)
            fail(QStringLiteral("本地待办设置无法安全读取或已发生变化，未迁移。"));
        return outcome;
    }
    if (!preferenceTargetAllowsWrite(QFileInfo(QDir(m_directory).filePath(QStringLiteral("desk.json"))))) {
        fail(QStringLiteral("待办设置目标只读，未迁移。"));
        return PreferenceOutcome::WriteFailed;
    }
    bool saved;
    if (state.isEmpty()) {
        saved = saveState(m_entries, m_todos, proposed, m_todoGeometry);
    } else {
        // Preserve all legacy fields, including fields this version does not interpret.
        state.insert(QStringLiteral("todoOnTop"), proposed);
        saved = commitCurrentManifest(&state);
    }
    if (!saved)
        return PreferenceOutcome::WriteFailed;
    if (m_todoOnTop != proposed) {
        m_todoOnTop = proposed;
        emit todoOnTopChanged();
    }
    return PreferenceOutcome::Applied;
}

bool DeskStore::saveTodoGeometry(const QVariantMap &geometry)
{
    const int width = geometry.value(QStringLiteral("width")).toInt();
    const int height = geometry.value(QStringLiteral("height")).toInt();
    if (width < 280 || height < 260)
        return false;
    const QVariantMap normalized{{QStringLiteral("x"), geometry.value(QStringLiteral("x")).toInt()},
                                 {QStringLiteral("y"), geometry.value(QStringLiteral("y")).toInt()},
                                 {QStringLiteral("width"), width}, {QStringLiteral("height"), height}};
    if (normalized == m_todoGeometry)
        return true;
    if (!saveState(m_entries, m_todos, m_todoOnTop, normalized))
        return false;
    m_todoGeometry = normalized;
    emit todoGeometryChanged();
    return true;
}
