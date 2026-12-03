#pragma once

#include <QByteArray>
#include <QString>
#include <QUrl>

namespace FactoryFile {
inline constexpr qint64 maximumImageBytes = 20 * 1024 * 1024;
struct Info {
    qint64 size = 0;
    QString sha256;
    QByteArray head;
};

bool inspect(const QString &path, const QString &expectedSha, Info &info, QString &error);
bool saveAs(const QString &path, const QString &expectedSha, const QUrl &destination, QString &error);
bool saveImageAs(const QString &path, const QString &expectedSha, const QString &mime,
                 const QUrl &destination, QString &error);
}
