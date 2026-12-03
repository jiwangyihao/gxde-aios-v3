#pragma once

#include <QObject>
#include <QString>
#include <QUrl>

class QNetworkAccessManager;

class LinkDownload : public QObject {
    Q_OBJECT
public:
    enum class Destination { AutoRename, NewFile, Replace };

    explicit LinkDownload(QObject *parent = nullptr);
    static bool supports(const QUrl &url);
    static QString suggestedName(const QUrl &url);
    void start(const QUrl &url, const QString &absolutePath, Destination destination);

signals:
    void saved(const QString &absolutePath);
    void failed(const QString &reason);

private:
    QNetworkAccessManager *m_network;
};
