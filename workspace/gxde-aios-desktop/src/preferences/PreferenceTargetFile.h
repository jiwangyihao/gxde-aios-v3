#pragma once

#include <QFileInfo>
#include <QSettings>
#include <optional>

inline bool preferenceTargetIsAbsent(const QFileInfo &file)
{
    if (file.exists() || file.isSymLink())
        return false;
    QString path = file.absolutePath();
    for (;;) {
        const QFileInfo parent(path);
        if (parent.exists())
            return parent.isDir() && parent.isReadable() && parent.isExecutable();
        const QString next = parent.absolutePath();
        if (parent.isSymLink() || next == path)
            return false;
        path = next;
    }
}

// Absent, false and unreadable are distinct states, including after an INI round trip.
inline bool readBooleanPreference(QSettings &settings, const QString &key, std::optional<bool> &stored) {
    const QFileInfo file(settings.fileName());
    if ((file.exists() || file.isSymLink()) && (!file.isFile() || !file.isReadable()
        || !(file.permissions() & (QFile::ReadOwner | QFile::ReadGroup | QFile::ReadOther)))) return false;
    settings.sync();
    if (settings.status() != QSettings::NoError) return false;
    if (!settings.contains(key)) { stored.reset(); return true; }
    const QVariant value = settings.value(key);
    if (value.metaType().id() == QMetaType::Bool) stored = value.toBool();
    else if (value.metaType().id() == QMetaType::QString && value.toString() == QStringLiteral("false")) stored = false;
    else if (value.metaType().id() == QMetaType::QString && value.toString() == QStringLiteral("true")) stored = true;
    else return false;
    return settings.status() == QSettings::NoError;
}

// A preference owner must not use an atomic rename to defeat a read-only file or directory.
// Inspect only the owner's known target. This reads neither an INI source nor its contents.
inline bool preferenceTargetAllowsWrite(const QFileInfo &file) {
    const auto writable = [](const QFileInfo &entry) {
        return entry.isWritable() && bool(entry.permissions() & (QFile::WriteOwner | QFile::WriteGroup | QFile::WriteOther));
    };
    if (file.isSymLink() || (file.exists() && (!file.isFile() || !writable(file)))) return false;
    QFileInfo parent(file.absolutePath());
    while (!parent.exists()) {
        const auto next = parent.absolutePath();
        if (parent.isSymLink() || next == parent.filePath()) return false;
        parent.setFile(next);
    }
    return parent.isDir() && writable(parent);
}
