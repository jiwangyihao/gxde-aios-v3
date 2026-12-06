#include "DesktopDataPaths.h"
#include "DesktopDataPaths_p.h"

#include <QDir>
#include <QFileInfo>
#include <QSettings>
#include <QTemporaryFile>

namespace {
QString root;
}

const QString &DesktopDataPaths::explicitRoot() { return root; }

QString DesktopDataPaths::location(QStandardPaths::StandardLocation defaultLocation) {
    return root.isEmpty() ? QStandardPaths::writableLocation(defaultLocation) : root;
}

const char *DesktopDataPaths::selectRoot(const QString &path) {
    const QString native = QDir::fromNativeSeparators(path);
    const QFileInfo requested(native);
    if (native.isEmpty()) return "path-empty";
    if (native.contains(QChar::Null)) return "path-nul";
    if (!requested.isNativePath()) return "path-nonnative";
    if (!requested.isAbsolute()) return "path-relative";
    if (!QDir().mkpath(native)) return "mkpath";
    QString canonical;
    if (const char *reason = detail::resolveDirectory(native, canonical)) return reason;
    // QFileInfo::isWritable() cannot establish effective create/delete access on Windows.
    QTemporaryFile test(QDir(canonical).filePath(QStringLiteral(".gxde-write-XXXXXX")));
    if (const char *reason = detail::checkTemporaryFile(test)) return reason;

    root = canonical;
    // QSettings and QtCore.Settings share the process defaults. Keep both lookup scopes
    // inside this root, including on Windows where NativeFormat would use the registry.
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, root);
    QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, root);
    qputenv("QML_DISK_CACHE_PATH", QFile::encodeName(QDir(root).filePath(QStringLiteral("qmlcache"))));
    return nullptr;
}
