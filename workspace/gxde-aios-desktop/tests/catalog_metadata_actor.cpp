// Private real-host actor: no fake HTTP endpoint and no visual claim.
#include "preferences/CatalogMetadataSettings.h"
#include "net/DshTransport.h"

#include <QCoreApplication>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTextStream>
#include <QTimer>

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    QFile input;
    if (!input.open(stdin, QIODevice::ReadOnly)) return 2;
    const auto bootstrap = QJsonDocument::fromJson(input.readAll()).object();
    const auto provider = bootstrap.value("provider").toString();
    const QUrl url(bootstrap.value("url").toString());
    if (provider.isEmpty() || !DshTransport::isLoopback(url)) return 2;
    DshTransport transport;
    CatalogMetadataSettings catalog(&transport);
    QString expected;
    int stage = 0;
    bool firstSave = true;
    auto failed = [&] { QTextStream(stderr) << "F078_QT_CATALOG_FAILED stage=" << stage << '\n'; app.exit(1); };
    QTimer timer;
    timer.setSingleShot(true);
    QObject::connect(&timer, &QTimer::timeout, &app, failed);
    timer.start(10000);
    QObject::connect(&transport, &DshTransport::authReady, &app, [&] { catalog.open(provider); });
    QObject::connect(&catalog, &CatalogMetadataSettings::changed, &app, [&] {
        if (!catalog.busy() && !catalog.ready() && stage > 0 && stage < 4) failed();
    });
    QObject::connect(&catalog, &CatalogMetadataSettings::loaded, &app, [&] {
        if (!catalog.ready() || catalog.busy()) return;
        const auto rows = QJsonDocument::fromJson(catalog.modelsJson().toUtf8()).array();
        if (rows.size() != 2 || rows[1].toObject() != QJsonObject{{"id", "catalog-id-only"}}
            || rows[0].toObject().value("contextWindow") != 73531
            || rows[0].toObject().value("pricing").toObject().value("currency") != "CAD") { failed(); return; }
        if (stage == 0) {
            if (bootstrap.value("discover").toBool(true)) {
                stage = 1;
                catalog.discover();
            } else {
                expected = catalog.modelsJson();
                stage = 2;
                catalog.save(expected);
            }
        } else if (stage == 1) {
            expected = catalog.modelsJson();
            stage = 2;
            // The UI submits all metadata, not an id/name projection.
            catalog.save(expected);
        } else if (stage == 3) {
            if (catalog.modelsJson() != expected) { failed(); return; }
            stage = 4;
            catalog.close();
            if (catalog.ready() || !catalog.modelsJson().isEmpty()) { failed(); return; }
            QTextStream(stdout) << "F078_QT_CATALOG_PASS\n";
            app.quit();
        }
    });
    QObject::connect(&catalog, &CatalogMetadataSettings::saveFinished, &app, [&] {
        if (!firstSave) return;
        firstSave = false;
        if (stage != 2 || !catalog.ready() || catalog.modelsJson() != expected) { failed(); return; }
        stage = 3;
        catalog.refresh();
    });
    transport.login(url);
    return app.exec();
}
