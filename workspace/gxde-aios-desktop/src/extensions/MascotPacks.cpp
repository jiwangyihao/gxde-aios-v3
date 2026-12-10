#include "MascotPacks.h"
#include "KitDocument.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSet>
#include <QUrl>

#include <QBuffer>
#include <QImageReader>
#include <QImage>
#include <QRegularExpression>
#include <QStringDecoder>
#include <QtEndian>

namespace {
// Display aliases for this reviewed release only. A new release keeps its own
// attribution unless the alias is reviewed again (see spark.sparky.approval.json).
constexpr auto sparkyManifest = "b24d71f4217e87aa5abaf3803f4888d6a8e2e837e8bb0364120016511921f21f";
constexpr auto sparkyNotice = "b6d6c1705e17f7c2e31e5156856a5ee55dcc18c84f4b0479bef3c4ddba582e9c";
constexpr auto sparkyLight = "f9a9369af36dbfc97495272f1490214a674a66fd9b783a7d0ab5005b5db5dcb7";
constexpr auto sparkyDark = "2b8f48b69248ee0a808c1cbb1958baf5104a1244795306957227579d597bc245";

bool matchesPin(QByteArrayView bytes, const char *pin)
{
    return QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex() == pin;
}

bool citation(const QJsonValue &value)
{
    static const QRegularExpression pattern(QStringLiteral("^https://[^\\s/@:?#]+(?::[0-9]+)?(?:[/?#][^\\s]*)?$"));
    const auto text = value.toString();
    const QUrl url(text, QUrl::StrictMode);
    return value.isString() && text.toUcs4().size() <= 2000 && pattern.match(text).hasMatch() && url.isValid() && !url.host().isEmpty() && url.userInfo().isEmpty();
}
bool portablePath(const QString &path, const QString &suffix)
{
    static const QRegularExpression shape(QStringLiteral("^(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)*[A-Za-z0-9_-][A-Za-z0-9._-]*$"));
    return path.size() <= 240 && path.endsWith(suffix, Qt::CaseSensitive) && shape.match(path).hasMatch();
}
bool onlyFields(const QJsonObject &object, const QSet<QString> &allowed)
{
    for (auto it = object.begin(); it != object.end(); ++it) if (!allowed.contains(it.key())) return false;
    return true;
}
QByteArray staticPng(const QString &path, QString *error)
{
    auto fail = [error](const QString &message) { if (error) *error = message; return QByteArray(); };
    QFile file(path);
    if (path.isEmpty() || file.size() > 1048576 || !file.open(QIODevice::ReadOnly)) return fail(QCoreApplication::translate("MascotPacks", "PNG is missing, unreadable, or exceeds 1 MiB"));
    const auto bytes = file.read(1048577);
    if (bytes.size() > 1048576 || !bytes.startsWith(QByteArray::fromHex("89504e470d0a1a0a"))) return fail(QCoreApplication::translate("MascotPacks", "Artwork must be a PNG file"));
    qsizetype offset = 8;
    bool end = false;
    while (offset + 12 <= bytes.size()) {
        const auto length = qFromBigEndian<quint32>(bytes.constData() + offset);
        if (length > quint64(bytes.size() - offset - 12)) return fail(QCoreApplication::translate("MascotPacks", "Truncated PNG chunk"));
        const auto type = bytes.mid(offset + 4, 4);
        if (type == "acTL" || type == "fcTL" || type == "fdAT") return fail(QCoreApplication::translate("MascotPacks", "Animated PNG artwork is not permitted"));
        quint32 crc = 0xffffffffU;
        for (qsizetype i = offset + 4; i < offset + 8 + length; ++i) {
            crc ^= quint8(bytes.at(i));
            for (int bit = 0; bit < 8; ++bit) crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320U : 0);
        }
        if ((crc ^ 0xffffffffU) != qFromBigEndian<quint32>(bytes.constData() + offset + 8 + length)) return fail(QCoreApplication::translate("MascotPacks", "PNG checksum is invalid"));
        offset += qsizetype(length) + 12;
        if (type == "IEND") { end = length == 0 && offset == bytes.size(); break; }
    }
    if (!end) return fail(QCoreApplication::translate("MascotPacks", "PNG is incomplete or has trailing data"));
    QBuffer buffer;
    buffer.setData(bytes);
    buffer.open(QIODevice::ReadOnly);
    QImageReader reader(&buffer, "png");
    const auto size = reader.size();
    if (!size.isValid() || size.width() > 4096 || size.height() > 4096 || qint64(size.width()) * size.height() * 4 > 16 * 1048576)
        return fail(QCoreApplication::translate("MascotPacks", "PNG exceeds the 4096-side or 16 MiB decoded-image budget"));
    if (reader.read().isNull()) return fail(QCoreApplication::translate("MascotPacks", "PNG decoder rejected the artwork"));
    return bytes;
}
}

namespace MascotPacks {
QString containedAsset(const QString &directory, const QString &relative)
{
    if (relative.isEmpty() || QDir::isAbsolutePath(relative) || relative.contains('\\') || relative.contains(':')) return {};
    for (const auto &part : relative.split('/'))
        if (part.isEmpty() || part == "." || part == "..") return {};
    const QFileInfo base(directory), file(QDir(directory).filePath(relative));
    const QString root = base.canonicalFilePath(), path = file.canonicalFilePath();
    if (root.isEmpty() || !file.isFile() || !file.isReadable() || !path.startsWith(root + '/')) return {};
    return path;
}
QVariantList discover(const QString &root, QStringList *issues)
{
    QVariantList packs;
    if (root.isEmpty()) return packs;
    const QDir directory(root);
    if (!directory.exists()) return packs;
    const auto canonicalRoot = directory.canonicalPath();
    QSet<QString> ids;
    const auto children = directory.entryInfoList(QDir::Dirs | QDir::NoDotAndDotDot, QDir::Name);
    int examined = 0;
    for (const auto &child : children) {
        if (packs.size() >= 64 || ++examined > 256) { if (issues) issues->append(QCoreApplication::translate("MascotPacks", "Pack discovery limit reached")); break; }
        const auto base = child.canonicalFilePath();
        if (!base.startsWith(canonicalRoot + '/')) {
            if (issues) issues->append(QCoreApplication::translate("MascotPacks", "%1: pack directory escapes the selected root").arg(child.fileName()));
            continue;
        }
        const QString manifest = containedAsset(base, "mascot.json");
        if (manifest.isEmpty()) { if (issues) issues->append(QCoreApplication::translate("MascotPacks", "%1: missing or escaping mascot.json").arg(child.fileName())); continue; }
        QFile file(manifest);
        if (file.size() > 16384 || !file.open(QIODevice::ReadOnly)) {
            if (issues) issues->append(QCoreApplication::translate("MascotPacks", "%1: manifest is unreadable or exceeds 16 KiB").arg(child.fileName()));
            continue;
        }
        QJsonParseError parseError;
        const auto manifestBytes = file.read(16385);
        const auto document = QJsonDocument::fromJson(manifestBytes, &parseError);
        const auto object = document.object();
        QString error;
        if (parseError.error != QJsonParseError::NoError || !document.isObject() || object.value("version").toDouble() != 2)
            error = QCoreApplication::translate("MascotPacks", "expected a frozen version 2 JSON object");
        static const QRegularExpression idPattern(QStringLiteral("^[a-z][a-z0-9.-]{0,63}$"));
        const auto id = object.value("id").toString(), name = object.value("name").toString();
        if (!idPattern.match(id).hasMatch() || ids.contains(id) || name.trimmed().isEmpty() || name.toUcs4().size() > 2000) error = QCoreApplication::translate("MascotPacks", "invalid name or invalid/duplicate pack id");
        if (!onlyFields(object, {"version", "id", "name", "assets"})) error = QCoreApplication::translate("MascotPacks", "unknown manifest fields are not allowed");
        const auto assets = object.value("assets").toObject();
        if (!onlyFields(assets, {"light", "dark"})) error = QCoreApplication::translate("MascotPacks", "unknown theme fields are not allowed");
        const bool reviewedManifest = id == QStringLiteral("spark.sparky") && matchesPin(manifestBytes, sparkyManifest);
        QVariantMap artworks;
        QStringList canonicalAssets;
        for (const auto &theme : {"light", "dark"}) {
            const auto artwork = assets.value(theme).toObject();
            if (!onlyFields(artwork, {"path", "author", "source", "license", "copyright", "changes", "licenseUrl", "licenseFile"})) error = QCoreApplication::translate("MascotPacks", "%1 artwork has unknown fields").arg(theme);
            QVariantMap safe;
            for (const auto &field : {"path", "author", "source", "license", "copyright", "changes"}) {
                const auto value = artwork.value(field);
                if (!value.isString() || value.toString().trimmed().isEmpty() || value.toString().toUcs4().size() > 2000)
                    error = QCoreApplication::translate("MascotPacks", "%1 artwork is missing valid %2 metadata").arg(theme, field);
                safe.insert(field, value.toString());
            }
            if (!citation(artwork.value("source"))) error = QCoreApplication::translate("MascotPacks", "%1 source must be a credential-free HTTPS URL").arg(theme);
            const auto relative = artwork.value("path").toString();
            const auto path = portablePath(relative, ".png") ? containedAsset(base, relative) : QString();
            canonicalAssets.append(path);
            QString pngError;
            if (staticPng(path, &pngError).isEmpty()) error = QString("%1: %2").arg(theme, pngError);
            if (!artwork.contains("licenseUrl") && !artwork.contains("licenseFile")) error = QCoreApplication::translate("MascotPacks", "%1 needs a licenseUrl or licenseFile").arg(theme);
            if (artwork.contains("licenseUrl")) {
                if (!citation(artwork.value("licenseUrl"))) error = QCoreApplication::translate("MascotPacks", "%1 licenseUrl must be a credential-free HTTPS URL").arg(theme);
                safe.insert("licenseUrl", artwork.value("licenseUrl").toString());
            }
            if (artwork.contains("licenseFile")) {
                const auto relativeLicense = artwork.value("licenseFile").toString();
                const auto licensePath = portablePath(relativeLicense, ".txt") ? containedAsset(base, relativeLicense) : QString();
                QFile license(licensePath);
                if (licensePath.isEmpty() || license.size() > 16384 || !license.open(QIODevice::ReadOnly)) error = QCoreApplication::translate("MascotPacks", "%1 licenseFile is not a contained readable file of at most 16 KiB").arg(theme);
                else {
                    QStringDecoder decoder(QStringDecoder::Utf8);
                    const auto bytes = license.read(16385);
                    const QString licenseText = decoder(bytes);
                    if (bytes.size() > 16384 || decoder.hasError()) error = QCoreApplication::translate("MascotPacks", "%1 licenseFile must be bounded UTF-8 text").arg(theme);
                    safe.insert("licenseText", licenseText);
                    safe.insert("licenseFile", relativeLicense);
                    if (reviewedManifest && matchesPin(bytes, sparkyNotice))
                        safe.insert(QStringLiteral("reviewedSparkyCredit"), true);
                }
            }
            artworks.insert(theme, safe);
        }
        if (canonicalAssets.size() == 2 && canonicalAssets[0] == canonicalAssets[1]) {
            auto light = artworks.value("light").toMap(), dark = artworks.value("dark").toMap();
            light.remove("path"); dark.remove("path");
            if (light != dark) error = QCoreApplication::translate("MascotPacks", "A shared artwork file must have identical attribution in both themes");
        }
        if (!error.isEmpty()) { if (issues) issues->append(child.fileName() + ": " + error); continue; }
        ids.insert(id);
        packs.append(QVariantMap{{"id", id}, {"name", name}, {"root", canonicalRoot}, {"directory", base}, {"assets", artworks}});
    }
    return packs;
}
QString image(const QVariantMap &pack, bool dark, QString *error, QVariantMap *displayedArtwork)
{
    if (displayedArtwork) displayedArtwork->clear();
    const auto directory = pack.value("directory").toString();
    if (QFileInfo(directory).canonicalFilePath() != directory || !directory.startsWith(pack.value("root").toString() + '/')) {
        if (error) *error = QCoreApplication::translate("MascotPacks", "The pack directory is no longer contained in the selected root");
        return {};
    }
    const auto artwork = pack.value("assets").toMap().value(dark ? "dark" : "light").toMap();
    const auto path = containedAsset(directory, artwork.value("path").toString());
    if (artwork.contains("licenseFile") && containedAsset(directory, artwork.value("licenseFile").toString()).isEmpty()) {
        if (error) *error = QCoreApplication::translate("MascotPacks", "The active artwork's license file is unavailable");
        return {};
    }
    const auto bytes = staticPng(path, error);
    if (bytes.isEmpty()) return {};
    if (displayedArtwork) {
        *displayedArtwork = artwork;
        displayedArtwork->insert(QStringLiteral("name"), pack.value("name"));
        // Check the bytes actually displayed, not a filename or a discovery-time image.
        if (displayedArtwork->take(QStringLiteral("reviewedSparkyCredit")).toBool()
            && matchesPin(bytes, dark ? sparkyDark : sparkyLight)) {
            displayedArtwork->insert(QStringLiteral("shortCredit"), QStringLiteral("星小火 Sparky · Tyson Tan\nCC BY-SA"));
        }
    }
    return QStringLiteral("data:image/png;base64,") + QString::fromLatin1(bytes.toBase64());
}
QString credit(const QVariantMap &pack, bool dark)
{
    const auto artwork = pack.value("assets").toMap().value(dark ? "dark" : "light").toMap();
    QString result = QCoreApplication::translate("MascotPacks", "%1 · %2\n%3\nLicense: %4\nSource: %5\nChanges: %6")
        .arg(pack.value("name").toString(), artwork.value("author").toString(), artwork.value("copyright").toString(),
             artwork.value("license").toString(), artwork.value("source").toString(), artwork.value("changes").toString());
    result += u'\n' + QCoreApplication::translate("MascotPacks", "Artwork: %1").arg(artwork.value("path").toString());
    if (artwork.contains("licenseUrl")) result += "\n" + artwork.value("licenseUrl").toString();
    if (artwork.contains("licenseFile")) result += u'\n' + QCoreApplication::translate("MascotPacks", "License file: %1").arg(artwork.value("licenseFile").toString());
    return result;
}
}
