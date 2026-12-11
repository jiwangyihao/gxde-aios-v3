#pragma once

#include "input/SelectedFilePolicy.h"
#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QNetworkProxy>
#include <QSet>
#include <QSharedPointer>
#include <QUrl>
#include <QVariantMap>
#include <functional>

class QAuthenticator;
class QWebSocket;

// One login to one DSH authority. Cookies are memory-only. A host reset retires
// all in-flight reads and writes; no prompt/decision is replayed on reconnect.
class DshTransport : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool authenticated READ authenticated NOTIFY authenticatedChanged)
    Q_PROPERTY(bool authenticating READ authenticating NOTIFY statusChanged)
    Q_PROPERTY(QString statusText READ statusText NOTIFY statusChanged)
    Q_PROPERTY(QUrl origin READ origin NOTIFY statusChanged)
public:
    using Callback = std::function<void(QJsonValue, QString)>;
    using RpcCallback = std::function<void(QJsonValue, QString, QVariantMap)>;
    using Attachment = SelectedFilePolicy::Attachment;
    enum class ProxyPolicy { Direct, Explicit };
    enum class JsonReply { Standard, Receipt, AccountExport }; // Guarded replies require bounded HTTP 200 JSON.
    enum class RpcDelivery { Standard, SinglePass };
    explicit DshTransport(QObject *parent = nullptr);
    ~DshTransport() override;
    bool authenticated() const { return !m_cookie.isEmpty(); }
    bool authenticating() const { return m_loggingIn; }
    QString statusText() const { return m_status; }
    QUrl origin() const { return m_origin; }
    Q_INVOKABLE void login(const QUrl &launchUrl);
    Q_INVOKABLE void logout();
    void rpc(const QString &endpoint, const QJsonObject &args, QObject *owner, Callback done);
    void rpcWithDetails(const QString &endpoint, const QJsonObject &args, QObject *owner, RpcCallback done,
                        RpcDelivery delivery = RpcDelivery::Standard);
    void json(const QByteArray &method, const QUrl &relative, const QJsonObject &body, QObject *owner, Callback done,
              JsonReply policy = JsonReply::Standard);
    void postJsonOnce(const QUrl &relative, const QJsonObject &body, QObject *owner, Callback done,
                      JsonReply policy = JsonReply::Standard);
    void asset(const QUrl &relative, QObject *owner, std::function<void(QByteArray, QString)> done);
    void upload(const QString &sessionId, const QVariantMap &attachment, QObject *owner, Callback done);
    QString fileGrantScope(const QString &sessionId, const QString &workspaceId = {}, quint64 lifetime = 0) const;
    static bool prepareAttachment(const QVariantMap &item, const QString &sessionId, const QString &scope,
                                  Attachment &attachment, QString &error);
    void uploadPrepared(const QString &sessionId, const QString &scope, const Attachment &attachment, QObject *owner,
                        Callback done, std::function<bool()> current = {});
    QNetworkRequest socketRequest(const QString &path) const;
    void setProxyPolicy(ProxyPolicy policy, const QUrl &authority = {},
                        const QNetworkProxy &proxy = QNetworkProxy(QNetworkProxy::NoProxy));
    void followProxyPolicy(const DshTransport &source);
    void openSocket(QWebSocket &socket, const QString &path);
    static bool isLoopback(const QUrl &url);
    static QUrl authorityOf(const QUrl &url);
signals:
    // Every explicit connection choice revokes process control, even an invalid login attempt.
    void connectionRequested();
    void proxyPolicyChanged();
    void hostReset();
    void authenticatedChanged();
    void authReady();
    void statusChanged();
private:
    friend class EngineTest;
    using ReplyFn = std::function<void(QNetworkReply &, int)>;
    void reset(QString status);
    void observe(QNetworkReply *reply, QObject *owner, qint64 limit, ReplyFn done);
    void sendJson(const QByteArray &method, const QUrl &relative, const QJsonObject &body, QObject *owner,
                  Callback done, JsonReply policy, bool singlePass);
    QUrl resolve(const QUrl &relative) const;
    QNetworkRequest request(const QUrl &url) const;
    QNetworkProxy proxyFor(const QUrl &url) const;
    void authenticateProxy(const QNetworkProxy &challenger, QAuthenticator *auth) const;
    QNetworkAccessManager *m_network = nullptr; // One manager (and proxy-auth cache) per login.
    QHash<QWebSocket *, quint64> m_sockets;
    QNetworkProxy m_proxy{QNetworkProxy::NoProxy};
    QUrl m_boundAuthority;
    ProxyPolicy m_policy = ProxyPolicy::Direct;
    QSet<QNetworkReply *> m_replies;
    QUrl m_origin;
    QByteArray m_cookie;
    quint64 m_epoch = 0;
    bool m_loggingIn = false;
    bool m_legacyUpload = false;
    QString m_fileGrantEpoch;
    QString m_status = tr("尚未连接 DSH");
};
