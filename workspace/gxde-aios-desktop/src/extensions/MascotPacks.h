#pragma once

#include <QString>
#include <QStringList>
#include <QVariantList>
#include <QVariantMap>

namespace MascotPacks {
// Frozen mascot.json v2: id/name plus light/dark artwork objects, each containing
// path, author, source, license, copyright, changes and licenseUrl or licenseFile.
// Only contained, static PNGs are accepted. Discovery never installs or enables a pack.
QVariantList discover(const QString &root, QStringList *issues);
// When requested, returns the corresponding display metadata alongside the validated image.
QString image(const QVariantMap &pack, bool dark, QString *error, QVariantMap *displayedArtwork = nullptr);
QString credit(const QVariantMap &pack, bool dark);
QString containedAsset(const QString &directory, const QString &relative);
}
