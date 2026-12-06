#include "KeepalivePreferences.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QSaveFile>
#include "ManagedHostRuntime.h"
#include "platform/DesktopDataPaths.h"
#ifdef Q_OS_LINUX
#include <glib.h>
#include <memory>
#endif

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

bool enabledMarker(const QFileInfo &marker) {
    return marker.isFile() && !marker.isSymLink() && sameOwner(marker, runtimeDirectory())
        && !(marker.permissions() & foreignAccess);
}

#ifdef Q_OS_LINUX
bool userSessionEntry() {
    // GXDE K9 2.0.0's packaged XDG entry is the user-session interface, not a
    // systemd unit or an arbitrary executable found through PATH.
    const QFileInfo scheduler(QStringLiteral("/usr/bin/gxde-k9"));
    if (!scheduler.isFile() || !scheduler.isReadable() || !scheduler.isExecutable()) return false;
    const auto path = QStandardPaths::locate(QStandardPaths::GenericConfigLocation,
                                           QStringLiteral("autostart/gxde-k9.desktop"));
    if (path.isEmpty()) return false;
    std::unique_ptr<GKeyFile, decltype(&g_key_file_unref)> entry(g_key_file_new(), g_key_file_unref);
    if (!g_key_file_load_from_file(entry.get(), QFile::encodeName(path).constData(), G_KEY_FILE_NONE, nullptr)
        || !g_key_file_has_group(entry.get(), "Desktop Entry")) return false;
    bool valid = true;
    const auto value = [&](const char *key) {
        if (!g_key_file_has_key(entry.get(), "Desktop Entry", key, nullptr)) return QString{};
        GError *error = nullptr;
        char *text = g_key_file_get_string(entry.get(), "Desktop Entry", key, &error);
        if (error) { valid = false; g_error_free(error); }
        const auto result = QString::fromUtf8(text ? text : "");
        g_free(text);
        return result;
    };
    const auto flag = [&](const char *key, bool fallback) {
        if (!g_key_file_has_key(entry.get(), "Desktop Entry", key, nullptr)) return fallback;
        GError *error = nullptr;
        const bool result = g_key_file_get_boolean(entry.get(), "Desktop Entry", key, &error);
        if (error) { valid = false; g_error_free(error); }
        return result;
    };
    if (value("Type") != QStringLiteral("Application")
        || value("Exec") != QStringLiteral("bash -c '/usr/bin/gxde-k9'")
        || flag("Hidden", false) || !flag("X-GNOME-Autostart-enabled", true)) return false;
    const auto desktops = qEnvironmentVariable("XDG_CURRENT_DESKTOP").split(u':', Qt::SkipEmptyParts);
    const auto only = value("OnlyShowIn").split(u';', Qt::SkipEmptyParts);
    const auto excluded = value("NotShowIn").split(u';', Qt::SkipEmptyParts);
    bool selected = only.isEmpty();
    for (const auto &desktop : desktops) {
        if (excluded.contains(desktop)) return false;
        if (only.contains(desktop)) selected = true;
    }
    const auto tryExec = value("TryExec");
    return valid && selected && (tryExec.isEmpty() || !QStandardPaths::findExecutable(tryExec).isEmpty());
}
#endif
}

KeepalivePreferences::KeepalivePreferences(QObject *parent) : QObject(parent),
    m_directory(DesktopDataPaths::location(QStandardPaths::AppConfigLocation)
                + QStringLiteral("/keepalive")) {
    refresh();
}

QString KeepalivePreferences::markerPath() const {
    return m_directory + QStringLiteral("/k9-enabled");
}

bool KeepalivePreferences::available() const {
    if (!DesktopDataPaths::explicitRoot().isEmpty()) return false;
#if defined(Q_OS_LINUX) && defined(GXDE_K9_HOOK_PATH) && GXDE_DSH_MANAGED_RUNTIME
    const auto runtime = runtimeDirectory();
    const QFileInfo hook(QString::fromUtf8(GXDE_K9_HOOK_PATH));
    return runtime.isDir() && runtime.ownerId() != 0
        && hook.absoluteFilePath() == QStringLiteral("/usr/share/gxde-k9/slimy/gxde-aios-desktop.slimy")
        && hook.isFile() && hook.isReadable() && userSessionEntry();
#else
    return false;
#endif
}

QString KeepalivePreferences::unavailableReason() const {
    if (available()) return {};
    if (!DesktopDataPaths::explicitRoot().isEmpty())
        return tr("自定义桌面数据目录不使用登录保活。仍可手动启动应用与本机引擎。");
    return tr("保活需要本安装的受管引擎、GXDE K9 普通用户登录入口及其桌面任务。仍可手动启动应用与本机引擎。");
}

void KeepalivePreferences::refresh() {
    m_enabled = enabledMarker(QFileInfo(markerPath()));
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
    m_enabled = enabledMarker(QFileInfo(markerPath()));
    m_error = error;
    emit changed();
    return false;
}

bool KeepalivePreferences::setEnabled(bool enabled) {
    QString error;
    const QFileInfo marker(markerPath());
    const bool exists = marker.exists() || marker.isSymLink();
    if (!validateDirectory(m_directory, DesktopDataPaths::location(QStandardPaths::GenericConfigLocation),
                           enabled && !exists, true, error)) return fail(error);
    if (exists && (marker.isSymLink() || !marker.isFile() || !sameOwner(marker, runtimeDirectory())
                   || bool(marker.permissions() & foreignAccess)))
        return fail(tr("无法修改保活标记：它不是当前用户的私有普通文件。"));
    if (!enabled && exists) {
        const QFileInfo parent(m_directory);
        if (!(parent.permissions() & QFile::WriteOwner) || !parent.isWritable() || !QFile::remove(markerPath()))
            return fail(tr("无法移除保活启用标记；保活请求仍然保留。"));
    } else if (enabled && !exists) {
        QSaveFile file(markerPath());
        file.setDirectWriteFallback(false);
        if (!file.open(QIODevice::WriteOnly) || !file.setPermissions(privateFile))
            return fail(tr("无法安全写入保活启用标记。"));
        const QByteArray content("# This user requested desktop and managed Host keepalive.\n");
        if (file.write(content) != content.size() || !file.commit())
            return fail(tr("无法保存保活启用标记；保活未启用。"));
    }
    refresh();
    return true;
}

bool KeepalivePreferences::schedulerLaunchAllowed() const {
    if (!available()) return false;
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
    return enabledMarker(QFileInfo(markerPath()));
#else
    return false;
#endif
}
