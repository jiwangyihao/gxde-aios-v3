#pragma once

#include <QObject>
#include <QString>
#include <QUrl>
#include <QVariantList>

class QNetworkAccessManager;

class LinkDownload : public QObject {
    Q_OBJECT
public:
    enum class Destination { AutoRename, NewFile, Replace };

    explicit LinkDownload(QObject *parent = nullptr);
    ~LinkDownload() override;
    static bool supports(const QUrl &url);
    static QString suggestedName(const QUrl &url);
    void start(const QUrl &url, const QString &absolutePath, Destination destination);
    QVariantList activeDownloads() const;
    void cancel(const QString &id);

signals:
    void saved(const QString &absolutePath);
    void failed(const QString &reason);
    void cancelled(const QString &absolutePath);
    void activeDownloadsChanged();

private:
    class Transfer;
    QList<Transfer *> m_active;
    QNetworkAccessManager *m_network;
};
