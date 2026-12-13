#pragma once

#include <QHash>
#include <QRegularExpression>
#include <QString>

namespace AccountLabel {
inline bool managed(const QString &id) {
    static const QRegularExpression pattern(QStringLiteral("^gxde-account-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"));
    return pattern.match(id).hasMatch();
}

// Keep a replacement distinguishable even when it is now the only account.
// Expand colliding suffixes, never use the abbreviation as a lookup key.
inline QString name(const QString &id, const QString &displayName, const QHash<QString, QString> &names) {
    qsizetype width = 6;
    for (auto it = names.cbegin(); it != names.cend(); ++it) {
        if (it.key() == id || it.value() != displayName) continue;
        while (QStringView(id).right(width) == QStringView(it.key()).right(width)) ++width;
    }
    return displayName + QStringLiteral(" · ") + id.right(width);
}
} // namespace AccountLabel
