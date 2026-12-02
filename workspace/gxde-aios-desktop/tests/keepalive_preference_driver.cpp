#include "preferences/KeepalivePreferences.h"
#include <QCoreApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <cstdio>

// Isolated tests use the production preference service, without installing k9
// or adding mutation/debug commands to the shipping application's IPC surface.
int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    app.setOrganizationName("GXDE");
    app.setApplicationName("gxde-aios-desktop");
    const auto arguments = app.arguments();
    if (arguments.size() != 2 || (arguments[1] != "enable" && arguments[1] != "disable")) return 2;
    KeepalivePreferences preference;
    const bool saved = preference.setEnabled(arguments[1] == "enable");
    const auto result = QJsonDocument(QJsonObject{{"saved", saved}, {"enabled", preference.enabled()},
                                                {"error", preference.error()}}).toJson(QJsonDocument::Compact);
    std::fwrite(result.constData(), 1, size_t(result.size()), stdout);
    std::fputc('\n', stdout);
    return saved ? 0 : 1;
}
