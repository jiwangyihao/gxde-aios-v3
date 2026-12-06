// The probe does not calculate a discovery root. ExtensionHost handles first launch and preferences.
#include "extensions/ExtensionHost.h"
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    if (args.size() != 2 && args.size() != 3) return 1;
    ExtensionHost host(nullptr, nullptr, args.at(1)); // isolated settings; no DSH calls
    if (args.size() == 3) {
        if (args.at(2) == "off") host.setMascotEnabled(false);
        else {
            host.setMascotDirectory(args.at(2));
            host.selectMascot(QStringLiteral("spark.sparky"));
            host.setMascotEnabled(true);
        }
    }
    QJsonObject themes;
    const auto prefix = QStringLiteral("data:image/png;base64,");
    for (bool dark : {false, true}) {
        host.setDarkTheme(dark);
        const auto url = host.mascotSource();
        if (url.isEmpty()) continue;
        if (!url.startsWith(prefix)) return 2;
        const auto bytes = QByteArray::fromBase64(QStringView(url).sliced(prefix.size()).toLatin1());
        auto art = QJsonObject::fromVariantMap(host.mascotArtwork());
        art.insert(QStringLiteral("shortCredit"), host.mascotShortCredit());
        art.insert(QStringLiteral("licenseText"), host.mascotLicenseText());
        art.insert(QStringLiteral("displaySha256"), QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex()));
        themes.insert(dark ? QStringLiteral("dark") : QStringLiteral("light"), art);
    }
    const QJsonObject state{{"root", host.mascotDirectory()}, {"id", host.selectedMascot()},
        {"enabled", host.mascotEnabled()}, {"hasLicenseText", !host.mascotLicenseText().isEmpty()},
        {"themes", themes}, {"error", host.mascotError()}};
    QFile output;
    if (!output.open(stdout, QIODevice::WriteOnly)) return 3;
    output.write(QJsonDocument(state).toJson(QJsonDocument::Compact));
}
