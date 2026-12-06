#include "DesktopDataPaths.h"

#include <QDir>
#include <QFileInfo>
#include <QObject>
#include <QSettings>
#include <QTemporaryFile>

namespace {
QString root;
}

const QString &DesktopDataPaths::explicitRoot() { return root; }

QString DesktopDataPaths::location(QStandardPaths::StandardLocation defaultLocation) {
    return root.isEmpty() ? QStandardPaths::writableLocation(defaultLocation) : root;
}

QString DesktopDataPaths::selectRoot(const QString &path) {
    const QString native = QDir::fromNativeSeparators(path);
    const QFileInfo requested(native);
    if (native.isEmpty() || native.contains(QChar::Null) || !requested.isNativePath() || !requested.isAbsolute())
        return QObject::tr("--data-dir 需要本机绝对目录路径；请指定可写目录。");
    if (!QDir().mkpath(native))
        return QObject::tr("--data-dir 无法建立目录 %1；请选择可创建、可写的目录。").arg(path);
    const QString canonical = QFileInfo(native).canonicalFilePath();
    if (canonical.isEmpty() || !QFileInfo(canonical).isDir())
        return QObject::tr("--data-dir 无法解析目录 %1；请选择可访问的本机目录。").arg(path);
    // QFileInfo::isWritable() cannot establish effective create/delete access on Windows.
    QTemporaryFile test(QDir(canonical).filePath(QStringLiteral(".gxde-write-XXXXXX")));
    if (!test.open() || test.write("1", 1) != 1 || !test.flush() || !test.remove())
        return QObject::tr("--data-dir 无法写入并清理 %1；请选择当前用户可写的目录。%2").arg(path, test.errorString());

    root = canonical;
    // QSettings and QtCore.Settings share the process defaults. Keep both lookup scopes
    // inside this root, including on Windows where NativeFormat would use the registry.
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, root);
    QSettings::setPath(QSettings::IniFormat, QSettings::SystemScope, root);
    qputenv("QML_DISK_CACHE_PATH", QFile::encodeName(QDir(root).filePath(QStringLiteral("qmlcache"))));
    return {};
}
