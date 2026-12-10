#include "AccountExportTarget.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QTemporaryFile>
#include <QUuid>
#include <utility>

#if defined(Q_OS_UNIX)
#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#elif defined(Q_OS_WIN)
#include <qt_windows.h>
#endif

struct AccountExportTarget::Directory {
#if defined(Q_OS_UNIX)
    int handle = -1;
    ~Directory() { if (handle >= 0) ::close(handle); }
#elif defined(Q_OS_WIN)
    HANDLE handle = INVALID_HANDLE_VALUE;
    ~Directory() { if (handle != INVALID_HANDLE_VALUE) ::CloseHandle(handle); }
#endif
};

AccountExportTarget::AccountExportTarget(QString path)
    : m_path(std::move(path)), m_directory(std::make_unique<Directory>()) {}
AccountExportTarget::~AccountExportTarget() = default;

std::shared_ptr<AccountExportTarget> AccountExportTarget::select(const QUrl &url)
{
    if (!url.isValid() || !url.isLocalFile() || !url.authority().isEmpty()
        || url.hasQuery() || url.hasFragment()) return {};
    const QString path = url.toLocalFile();
    const QFileInfo target(path);
    if (path.isEmpty() || path.contains(u'\0') || !QDir::isAbsolutePath(path)
        || QDir::cleanPath(path) != path || !target.isNativePath() || target.fileName().isEmpty()
        || target.exists() || target.isSymLink()) return {};
    const QFileInfo parent(target.absolutePath());
    if (!parent.isDir() || parent.canonicalFilePath() != parent.absoluteFilePath()) return {};
    auto result = std::shared_ptr<AccountExportTarget>(new AccountExportTarget(path));
#if defined(Q_OS_UNIX)
    const auto nativeParent = QFile::encodeName(parent.absoluteFilePath());
    result->m_directory->handle = ::open(nativeParent.constData(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
#elif defined(Q_OS_WIN)
    // The directory cannot be renamed/replaced while this selection is alive.
    // OPEN_REPARSE_POINT prevents a substituted junction from redirecting it.
    const QString nativeParent = QDir::toNativeSeparators(parent.absoluteFilePath());
    result->m_directory->handle = ::CreateFileW(reinterpret_cast<LPCWSTR>(nativeParent.utf16()),
        FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY | FILE_TRAVERSE, FILE_SHARE_READ | FILE_SHARE_WRITE,
        nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
#endif
    return result->current() ? result : std::shared_ptr<AccountExportTarget>{};
}

bool AccountExportTarget::current() const
{
    const QFileInfo target(m_path);
    const QFileInfo parent(target.absolutePath());
    if (target.exists() || target.isSymLink() || !parent.isDir() || !parent.isWritable()
        || !(parent.permissions() & (QFile::WriteOwner | QFile::WriteGroup | QFile::WriteOther))
        || parent.canonicalFilePath() != parent.absoluteFilePath()) return false;
#if defined(Q_OS_UNIX)
    struct stat opened {}, named {}, leaf {};
    const auto nativeParent = QFile::encodeName(parent.absoluteFilePath());
    const auto name = QFile::encodeName(target.fileName());
    return m_directory->handle >= 0 && ::fstat(m_directory->handle, &opened) == 0
        && ::lstat(nativeParent.constData(), &named) == 0 && S_ISDIR(named.st_mode)
        && named.st_dev == opened.st_dev && named.st_ino == opened.st_ino
        && ::fstatat(m_directory->handle, name.constData(), &leaf, AT_SYMLINK_NOFOLLOW) != 0 && errno == ENOENT;
#elif defined(Q_OS_WIN)
    if (m_directory->handle == INVALID_HANDLE_VALUE) return false;
    BY_HANDLE_FILE_INFORMATION opened {}, named {};
    if (!::GetFileInformationByHandle(m_directory->handle, &opened)
        || !(opened.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)
        || (opened.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)) return false;
    const QString nativeParent = QDir::toNativeSeparators(parent.absoluteFilePath());
    const HANDLE handle = ::CreateFileW(reinterpret_cast<LPCWSTR>(nativeParent.utf16()), FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    if (handle == INVALID_HANDLE_VALUE) return false;
    const bool matches = ::GetFileInformationByHandle(handle, &named)
        && !(named.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)
        && opened.dwVolumeSerialNumber == named.dwVolumeSerialNumber
        && opened.nFileIndexHigh == named.nFileIndexHigh && opened.nFileIndexLow == named.nFileIndexLow;
    ::CloseHandle(handle);
    const QString nativeTarget = QDir::toNativeSeparators(m_path);
    return matches && ::GetFileAttributesW(reinterpret_cast<LPCWSTR>(nativeTarget.utf16())) == INVALID_FILE_ATTRIBUTES
        && ::GetLastError() == ERROR_FILE_NOT_FOUND;
#else
    return false;
#endif
}

bool AccountExportTarget::write(const QByteArray &bytes, const std::function<bool()> &authorized)
{
    if (bytes.isEmpty() || bytes.size() > 8 * 1024 * 1024 || !authorized() || !current()) return false;
#if defined(Q_OS_UNIX)
    // Create, publish and remove through the held directory, not through a path
    // which could be redirected after the picker/network guard. linkat is an
    // atomic no-replace publication; there is no copy/overwrite fallback.
    const auto temporaryName = QByteArrayLiteral(".gxde-account-export-") + QUuid::createUuid().toByteArray(QUuid::WithoutBraces);
    const int handle = ::openat(m_directory->handle, temporaryName.constData(),
        O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (handle < 0) return false;
    struct TemporaryEntry {
        int directory;
        const QByteArray &name;
        ~TemporaryEntry() { ::unlinkat(directory, name.constData(), 0); }
    } cleanup{m_directory->handle, temporaryName};
    QFile file;
    if (!file.open(handle, QIODevice::WriteOnly, QFileDevice::AutoCloseHandle)) {
        ::close(handle);
        return false;
    }
    if (!authorized() || !current() || file.write(bytes) != bytes.size() || !file.flush()
        || ::fsync(handle) != 0 || !authorized() || !current()) return false;
    const auto name = QFile::encodeName(QFileInfo(m_path).fileName());
    return ::linkat(m_directory->handle, temporaryName.constData(), m_directory->handle, name.constData(), 0) == 0;
#elif defined(Q_OS_WIN)
    QTemporaryFile file(QDir(QFileInfo(m_path).absolutePath()).filePath(QStringLiteral(".gxde-account-export-XXXXXX")));
    if (!file.open() || !file.setPermissions(QFile::ReadOwner | QFile::WriteOwner)
        || !authorized() || !current() || file.write(bytes) != bytes.size() || !file.flush()
        || !authorized() || !current()) return false;
    // QTemporaryFile::rename has no non-atomic copy fallback and never replaces.
    if (!file.rename(m_path)) return false;
    file.setAutoRemove(false);
    return true;
#else
    return false;
#endif
}
