#pragma once

#include <QByteArray>
#include <QString>
#include <QUrl>

namespace FactoryFile {
struct Info {
    qint64 size = 0;
    QString sha256;
    QByteArray head;
};

bool inspect(const QString &path, const QString &expectedSha, Info &info, QString &error);
bool saveAs(const QString &path, const QString &expectedSha, const QUrl &destination, QString &error);
}
