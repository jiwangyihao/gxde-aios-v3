#pragma once

#include <QIODevice>
#include <QJsonObject>
#include <QObject>
#include <QSharedPointer>
#include <QVariantMap>

// Local classification and consent only. No method on this object sends data.
class SelectedFilePolicy final : public QObject
{
    Q_OBJECT
public:
    struct Attachment {
        QJsonObject content;
        QString mode, name, mime, sha256, sessionId, scope;
        qint64 size = 0;
        QSharedPointer<QIODevice> device;
        QVariantMap original;
    };

    explicit SelectedFilePolicy(QObject *parent = nullptr) : QObject(parent) {}
    Q_INVOKABLE QVariantMap describe(const QVariantMap &item) const;
    Q_INVOKABLE QVariantMap previewText(const QVariantMap &item) const;
    Q_INVOKABLE QVariantMap authorize(const QVariantMap &item, const QString &sessionId, const QString &scope) const;

    static QString mimeForLocalName(const QString &name);
    static bool prepare(const QVariantMap &item, const QString &sessionId, const QString &scope,
                        Attachment &attachment, QString &error);
};
