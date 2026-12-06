#pragma once
#include <QObject>
#include <QUrl>

class DshTransport;

// Routing is a preference; proxy authentication is a write-only input for the current transport.
class ConnectionProxySettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString mode READ mode NOTIFY changed)
    Q_PROPERTY(QString authority READ authority NOTIFY changed)
    Q_PROPERTY(QString address READ address NOTIFY changed)
    Q_PROPERTY(QString status READ status NOTIFY changed)
public:
    explicit ConnectionProxySettings(DshTransport &transport, QObject *parent = nullptr);
    QString mode() const { return m_mode; }
    QString authority() const { return m_authority.toString(QUrl::FullyEncoded); }
    QString address() const { return m_endpoint.toString(QUrl::FullyEncoded); }
    QString status() const { return m_status; }
    Q_INVOKABLE bool save(const QString &mode, const QString &authority, const QString &address,
                          const QString &username, const QString &password);
signals:
    void changed();
    void authorityRejected();
    void addressRejected();
private:
    void apply(const QString &username = {}, const QString &password = {});
    bool fail(const QString &message);
    DshTransport &m_transport;
    QString m_mode = QStringLiteral("direct");
    QUrl m_authority, m_endpoint;
    QString m_status;
};
