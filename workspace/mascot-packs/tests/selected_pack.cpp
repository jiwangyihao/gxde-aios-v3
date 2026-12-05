// File-level witness for the Debian transaction test, not a GUI or a second pack loader.
#include "MascotPacks.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSettings>
#include <QTextStream>

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    app.setOrganizationName("GXDE");
    app.setApplicationName("gxde-aios-desktop");
    const auto args = app.arguments();
    if (args.size() != 2 && args.size() != 4) return 1;
    const QString root = args.at(1);
    QSettings prefs;
    if (args.size() == 4) {
        prefs.setValue("extensions/mascotDirectory", root);
        prefs.setValue("extensions/mascot", args.at(2));
        prefs.setValue("extensions/mascotEnabled", args.at(3) == "on");
        prefs.sync();
        if (prefs.status() != QSettings::NoError) return 2;
    }
    const QString directory = prefs.value("extensions/mascotDirectory", root).toString();
    const QString selected = prefs.value("extensions/mascot").toString();
    const bool enabled = prefs.value("extensions/mascotEnabled").toBool();
    QJsonArray ids;
    QJsonObject themes;
    for (const auto &entry : MascotPacks::discover(directory, nullptr)) {
        const auto pack = entry.toMap();
        const QString id = pack.value("id").toString();
        ids.append(id);
        if (id != selected || !enabled) continue;
        for (bool dark : {false, true}) {
            const QString theme = dark ? "dark" : "light";
            QString error;
            const auto url = MascotPacks::image(pack, dark, &error);
            const QString prefix = QStringLiteral("data:image/png;base64,");
            if (!error.isEmpty() || !url.startsWith(prefix)) return 3;
            const auto bytes = QByteArray::fromBase64(url.mid(prefix.size()).toLatin1());
            const auto art = pack.value("assets").toMap().value(theme).toMap();
            const auto hash = [](const QByteArray &data) {
                return QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
            };
            themes[theme] = QJsonObject{{"image", hash(bytes)}, {"credit", MascotPacks::credit(pack, dark)},
                                        {"notice", hash(art.value("licenseText").toString().toUtf8())}};
        }
    }
    QTextStream(stdout) << QJsonDocument(QJsonObject{{"ids", ids}, {"selected", selected}, {"enabled", enabled},
        {"rootMatches", directory == root}, {"settingsFile", prefs.fileName()}, {"themes", themes}}).toJson(QJsonDocument::Compact);
}
