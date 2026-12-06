#include "KeepalivePreferences.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QSaveFile>
#include "platform/DesktopDataPaths.h"

namespace {
constexpr auto privateDirectory = QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner;
constexpr auto privateFile = QFile::ReadOwner | QFile::WriteOwner;
constexpr auto foreignWrite = QFile::WriteGroup | QFile::WriteOther;
constexpr auto foreignAccess = QFile::ReadGroup | QFile::WriteGroup | QFile::ExeGroup
    | QFile::ReadOther | QFile::WriteOther | QFile::ExeOther;

// Qt validates RuntimeLocation against the calling user on Unix. Do not infer
// identity from USER, LOGNAME, SUDO_UID, HOME ownership, or a caller-supplied PID.
QFileInfo runtimeDirectory() {
    return QFileInfo(QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation));
}

bool sameOwner(const QFileInfo &entry, const QFileInfo &runtime) {
#ifdef Q_OS_UNIX
    return !runtime.filePath().isEmpty() && runtime.isDir() && !runtime.isSymLink()
        && entry.ownerId() == runtime.ownerId();
#else
    Q_UNUSED(entry)
    Q_UNUSED(runtime)
    return true; // QFileInfo has no portable numeric owner on these platforms.
#endif
}
}

KeepalivePreferences::KeepalivePreferences(QObject *parent) : QObject(parent),
    m_directory(DesktopDataPaths::location(QStandardPaths::AppConfigLocation)
                + QStringLiteral("/keepalive")) {
    refresh();
}

QString KeepalivePreferences::markerPath() const {
    return m_directory + QStringLiteral("/k9-disabled");
}

bool KeepalivePreferences::available() const {
    if (!DesktopDataPaths::explicitRoot().isEmpty()) return false; // The installed k9 hook starts only the default profile.
#if defined(Q_OS_LINUX) && defined(GXDE_K9_HOOK_PATH)
    const auto runtime = runtimeDirectory();
    return runtime.isDir() && runtime.ownerId() != 0
        && QFileInfo(QString::fromUtf8(GXDE_K9_HOOK_PATH)).isFile()
        && !QStandardPaths::findExecutable(QStringLiteral("gxde-k9")).isEmpty();
#else
    return false;
#endif
}

QString KeepalivePreferences::unavailableReason() const {
    if (available()) return {};
    return tr("当前无法保活。设置会保留，仍可手动启动应用。");
}

void KeepalivePreferences::refresh() {
    const QFileInfo marker(markerPath());
    m_enabled = !marker.exists() && !marker.isSymLink();
    m_error.clear();
    emit changed();
}

bool KeepalivePreferences::validateDirectory(const QString &directory, const QString &base, bool create,
                                            bool privateAccess, QString &error) const {
    const auto runtime = runtimeDirectory();
    const QString config = QDir::cleanPath(base);
    if (!QDir::isAbsolutePath(config) || !QDir::isAbsolutePath(directory)
        || !directory.startsWith(config + QLatin1Char('/'))) {
        error = tr("保活目录必须是当前用户的绝对路径。");
        return false;
    }
    QStringList missing;
    QFileInfo nearest(directory);
    while (!nearest.exists() && !nearest.isSymLink()) {
        missing.prepend(nearest.absoluteFilePath());
        const QString parent = nearest.absolutePath();
        if (parent == nearest.absoluteFilePath()) break;
        nearest.setFile(parent);
    }
    // Refuse links anywhere in the existing prefix, foreign-owned directories,
    // and directories another user can replace. Never chmod unrelated parents.
    for (QFileInfo entry = nearest;; entry.setFile(entry.absolutePath())) {
        if (!entry.isDir() || entry.isSymLink() || !sameOwner(entry, runtime)
            || entry.canonicalFilePath() != entry.absoluteFilePath()
            || bool(entry.permissions() & foreignWrite)) {
            error = tr("保活配置目录不安全：需要当前用户所有、非符号链接且其他用户不可写的目录。");
            return false;
        }
        if (entry.absoluteFilePath() == config || entry.absoluteFilePath().size() < config.size()) break;
    }
    if (create) {
        if (!(nearest.permissions() & QFile::WriteOwner) || !nearest.isWritable()) {
            error = tr("无法写入保活配置目录。");
            return false;
        }
        for (const QString &path : missing) {
            if (!QDir().mkdir(path, privateDirectory)) {
                error = tr("无法建立私有保活配置目录。");
                return false;
            }
        }
    }
    const QFileInfo leaf(directory);
    if (leaf.exists() && (privateAccess && bool(leaf.permissions() & foreignAccess))) {
        error = tr("保活配置目录必须仅允许当前用户访问。");
        return false;
    }
    return true;
}

bool KeepalivePreferences::fail(const QString &error) {
    const QFileInfo marker(markerPath());
    m_enabled = !marker.exists() && !marker.isSymLink();
    m_error = error;
    emit changed();
    return false;
}

bool KeepalivePreferences::setEnabled(bool enabled) {
    QString error;
    const QFileInfo marker(markerPath());
    const bool exists = marker.exists() || marker.isSymLink();
    if (!validateDirectory(m_directory, DesktopDataPaths::location(QStandardPaths::GenericConfigLocation),
                           !enabled && !exists, true, error)) return fail(error);
    if (exists && (marker.isSymLink() || !marker.isFile() || !sameOwner(marker, runtimeDirectory())
                   || bool(marker.permissions() & foreignAccess)))
        return fail(tr("无法修改保活标记：它不是当前用户的私有普通文件。"));
    if (enabled && exists) {
        const QFileInfo parent(m_directory);
        if (!(parent.permissions() & QFile::WriteOwner) || !parent.isWritable() || !QFile::remove(markerPath()))
            return fail(tr("无法移除保活禁用标记；保活仍然关闭。"));
    } else if (!enabled && !exists) {
        QSaveFile file(markerPath());
        file.setDirectWriteFallback(false);
        if (!file.open(QIODevice::WriteOnly) || !file.setPermissions(privateFile))
            return fail(tr("无法安全写入保活禁用标记。"));
        const QByteArray content("# Desktop keepalive disabled by this user.\n");
        if (file.write(content) != content.size() || !file.commit())
            return fail(tr("无法保存保活禁用标记；请重试后再退出。"));
    }
    refresh();
    return true;
}

bool KeepalivePreferences::schedulerLaunchAllowed() const {
    if (!DesktopDataPaths::explicitRoot().isEmpty()) return false;
#ifdef Q_OS_LINUX
    if (!qobject_cast<QGuiApplication *>(QCoreApplication::instance())) return false;
    const auto platform = QGuiApplication::platformName();
    if (platform != QStringLiteral("xcb") && !platform.startsWith(QStringLiteral("wayland"))) return false;
    const auto runtime = runtimeDirectory();
    if (!runtime.isDir() || runtime.ownerId() == 0) return false;
    QString error;
    const QString data = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
    if (!validateDirectory(m_directory, QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation),
                           false, true, error)
        || !validateDirectory(data, QStandardPaths::writableLocation(QStandardPaths::GenericDataLocation),
                              false, false, error)) return false;
    const QFileInfo lock(data + QStringLiteral("/desktop.lock"));
    if (lock.isSymLink() || (lock.exists() && (!lock.isFile() || !sameOwner(lock, runtime)
                                              || bool(lock.permissions() & foreignWrite)))) return false;
    const QFileInfo marker(markerPath());
    return !marker.exists() && !marker.isSymLink();
#else
    return false;
#endif
}
