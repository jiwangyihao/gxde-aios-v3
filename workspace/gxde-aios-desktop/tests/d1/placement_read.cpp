#include <QCoreApplication>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPoint>
#include <QSettings>
#include <QSize>
#include <cstdio>

// Read the shipping application's on-disk Qt types, without opening its window or setting any key.
int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    if (argc != 2 || !QFileInfo::exists(app.arguments().at(1))) return 1;
    QSettings file(app.arguments().at(1), QSettings::IniFormat);
    const auto placement = file.value(QStringLiteral("panel/manualPlacement")).toMap();
    const auto offset = placement.value(QStringLiteral("offset"));
    const auto size = file.value(QStringLiteral("panel/manualSize"));
    if (file.status() != QSettings::NoError || offset.metaType().id() != QMetaType::QPoint) return 1;
    QJsonObject row{{"output", QJsonObject::fromVariantMap(placement.value(QStringLiteral("screen")).toMap())},
                    {"offset", QJsonArray{offset.toPoint().x(), offset.toPoint().y()}}};
    if (size.metaType().id() == QMetaType::QSizeF || size.metaType().id() == QMetaType::QSize) {
        const auto logical = size.toSizeF();
        row.insert("size", QJsonArray{logical.width(), logical.height()});
    }
    const auto bytes = QJsonDocument(row).toJson(QJsonDocument::Compact);
    return std::fwrite(bytes.constData(), 1, size_t(bytes.size()), stdout) == size_t(bytes.size()) ? 0 : 1;
}
