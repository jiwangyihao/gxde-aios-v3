#pragma once

#include "ManagedHostRuntime.h"
#if GXDE_DSH_MANAGED_RUNTIME
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSysInfo>

namespace ManagedHostFiles {
inline QString file(const QDir &root, const QJsonValue &value) {
    if (!value.isString()) return {};
    const auto relative = value.toString();
    if (relative.isEmpty() || QDir::isAbsolutePath(relative) || relative.contains(u'\\')
        || relative.contains(QChar::Null) || QDir::cleanPath(relative) != relative
        || relative.startsWith(QStringLiteral("../")) || relative == QStringLiteral("..")) return {};
    const QFileInfo info(root.filePath(relative));
    const auto canonical = info.canonicalFilePath();
    return info.isFile() && info.isReadable() && canonical.startsWith(root.path() + u'/') ? canonical : QString{};
}
inline QString executable(const QDir &root, const QJsonValue &value) {
    const auto path = file(root, value);
    return !path.isEmpty() && QFileInfo(path).isExecutable() ? path : QString{};
}
inline QString architecture() {
    const auto cpu = QSysInfo::buildCpuArchitecture();
    if (cpu == QStringLiteral("x86_64")) return QStringLiteral("x64");
    if (cpu == QStringLiteral("aarch64")) return QStringLiteral("arm64");
    if (cpu == QStringLiteral("i386")) return QStringLiteral("ia32");
    return cpu;
}
inline bool matches(const QJsonObject &metadata) {
    return metadata.value("schemaVersion").toDouble(-1) == 1
        && metadata.value("platform") == QStringLiteral(GXDE_DSH_RUNTIME_PLATFORM)
        && metadata.value("arch") == architecture();
}
inline QString root() {
    const QFileInfo info(QDir(QCoreApplication::applicationDirPath()).filePath(QStringLiteral(GXDE_DSH_RUNTIME_RELATIVE_DIR)));
    return info.isDir() ? info.canonicalFilePath() : QString{};
}
#ifdef Q_OS_MACOS
inline bool insideBundle(const QString &path) {
    const auto contents = QFileInfo(QCoreApplication::applicationDirPath()).dir().canonicalPath();
    return !contents.isEmpty() && path.startsWith(contents + u'/');
}
#endif
}
#endif
