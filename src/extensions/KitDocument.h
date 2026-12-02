#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QJsonValue>
#include <QStringList>
#include <QVariantMap>

// Interpretation of the public dsh-go plugin-kit schema, never executable QML/JS.
namespace KitDocument {
QStringList components();
bool validPackage(const QString &value);
bool validId(const QString &value);
bool validActionId(const QString &value);
QStringList desktopSlots(const QString &surface, const QJsonObject &contribution);
QJsonValue binding(const QString &path, const QJsonValue &data);
QJsonValue mergePatch(const QJsonValue &target, const QJsonValue &patch);
QVariantMap render(const QJsonObject &view, const QJsonValue &data);
QJsonObject action(const QJsonValue &value);
QJsonArray allowedEffects(const QJsonArray &effects, QStringList *issues,
                          bool deferred = false, bool staticAction = false);
bool validAsset(const QString &source);
QString rasterDataUrl(const QByteArray &bytes, QString *error = nullptr);
QString inlineImage(const QString &source, QString *error = nullptr);
}
