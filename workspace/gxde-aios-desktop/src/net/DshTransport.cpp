#include "DshTransport.h"
#include <QAuthenticator>
#include <QWebSocket>
#include <cstring>
#include <utility>

#include <QByteArrayView>
#include <QHostAddress>
#include <QJsonArray>
#include <QJsonDocument>
#include <QNetworkCookie>
#include <QNetworkReply>
#include <QPointer>
#include <QRegularExpression>
#include <QSharedPointer>
#include <QUrlQuery>
#include <QUuid>

namespace {
constexpr qint64 MiB = 1024 * 1024;

// A lost response does not mean the server failed to commit. Unlike the QByteArray
// POST overload, this device cannot rewind its payload when Qt retries a connection.
class SinglePassBody final : public QIODevice {
public:
    explicit SinglePassBody(QByteArray bytes) : m_bytes(std::move(bytes)) { open(ReadOnly | Unbuffered); }
    bool isSequential() const override { return true; }
    bool reset() override { return false; }
    qint64 bytesAvailable() const override { return m_bytes.size() - m_offset + QIODevice::bytesAvailable(); }

private:
    qint64 readData(char *out, qint64 maxSize) override {
        if (m_offset == m_bytes.size()) return -1;
        const auto count = qMin<qint64>(maxSize, m_bytes.size() - m_offset);
        std::memcpy(out, m_bytes.constData() + m_offset, size_t(count));
        m_offset += count;
        return count;
    }
    qint64 writeData(const char *, qint64) override { return -1; }

    QByteArray m_bytes;
    qint64 m_offset = 0;
};

QString httpError(QNetworkReply &reply, int status) {
    if (reply.property("overLimit").toBool()) return QObject::tr("DSH 响应超过大小限制");
    if (status < 200 || status >= 300)
        return status ? QObject::tr("DSH 返回 HTTP %1").arg(status) : QObject::tr("无法连接 DSH（网络错误 %1）").arg(int(reply.error()));
    if (reply.error() != QNetworkReply::NoError) return QObject::tr("DSH 响应中断（%1）").arg(int(reply.error()));
    return {};
}
QJsonValue decode(QNetworkReply &reply, QString &error) {
    QJsonParseError parse;
#if QT_VERSION >= QT_VERSION_CHECK(6, 9, 0)
    const auto result = QJsonValue::fromJson(reply.readAll(), &parse);
#else
    const auto bytes = reply.readAll();
    QByteArrayView json(bytes);
    if (json.startsWith("\xef\xbb\xbf"))
        json = json.sliced(3);
    const auto token = json.trimmed();
    QJsonValue result(QJsonValue::Undefined);
    if (token.startsWith('{') || token.startsWith('[')) {
        const auto document = QJsonDocument::fromJson(bytes, &parse);
        if (parse.error == QJsonParseError::NoError)
            result = document.isObject() ? QJsonValue(document.object()) : QJsonValue(document.array());
    } else {
        // Qt 6.8's public parser requires a document. Wrap only scalar input,
        // retaining whitespace so invalid JSON is not silently normalized.
        QByteArray wrapped;
        wrapped.reserve(json.size() + 2);
        wrapped.append('[').append(json.data(), json.size()).append(']');
        const auto document = QJsonDocument::fromJson(wrapped, &parse);
        if (parse.error == QJsonParseError::NoError) {
            const auto values = document.array();
            if (values.size() == 1)
                result = values.first();
            else
                parse.error = QJsonParseError::IllegalValue;
        }
    }
#endif
    if (parse.error != QJsonParseError::NoError) error = QObject::tr("DSH 返回了无效 JSON");
    return result;
}
QString rejection(const QJsonObject &error) {
    const auto code = error.value("code").toString();
    const auto reason = error.value("details").toObject().value("reason").toString();
    QString message = error.value("message").toString(QObject::tr("DSH 拒绝了操作"));
    if (reason == "MODEL_DOES_NOT_SUPPORT_IMAGES")
        message = QObject::tr("目标会话的模型不支持图像；原图和文字已保留，请选择支持图像的模型后明确重试。");
    else if (code == "session/attachment-invalid")
        message = QObject::tr("DSH 拒绝了附件；原图和文字已保留：%1").arg(message);
    QString identity = code;
    if (!reason.isEmpty()) identity += (identity.isEmpty() ? QString() : QStringLiteral(" / ")) + reason;
    return (identity.isEmpty() ? message : identity + QStringLiteral(": ") + message).left(2048);
}
}

DshTransport::DshTransport(QObject *parent) : QObject(parent) {}
DshTransport::~DshTransport() {
    // Do not dispatch completion callbacks while the network manager and its owners tear down.
    for (auto *socket : m_sockets.keys()) {
        disconnect(socket, nullptr, this, nullptr);
        socket->abort();
    }
    for (auto *reply : std::as_const(m_replies)) {
        disconnect(reply, nullptr, this, nullptr);
        reply->abort();
    }
}

void DshTransport::reset(QString status) {
    ++m_epoch;
    const bool wasAuthenticated = authenticated();
    m_cookie.fill('\0');
    m_cookie.clear();
    m_origin.clear();
    auto *retired = std::exchange(m_network, nullptr);
    if (retired) disconnect(retired, nullptr, this, nullptr);
    m_legacyUpload = false;
    m_fileGrantEpoch = QUuid::createUuid().toString(QUuid::WithoutBraces);
    m_loggingIn = false;
    m_status = std::move(status);
    const auto retiring = std::exchange(m_replies, {});
    for (auto *reply : retiring) reply->abort();
    for (auto *socket : m_sockets.keys()) {
        if (m_sockets.contains(socket)) socket->abort();
    }
    if (retired) { retired->clearAccessCache(); retired->deleteLater(); }
    emit hostReset();
    if (wasAuthenticated) emit authenticatedChanged();
    emit statusChanged();
}
void DshTransport::logout() {
    emit connectionRequested();
    reset(tr("尚未连接 DSH"));
}

bool DshTransport::isLoopback(const QUrl &url) {
    const QHostAddress address(url.host());
    bool hasIpv4 = false;
    const auto ipv4 = address.toIPv4Address(&hasIpv4);
    return address.isLoopback() || (hasIpv4 && (ipv4 & 0xff000000u) == 0x7f000000u)
        || url.host().compare(QStringLiteral("localhost"), Qt::CaseInsensitive) == 0
        || url.host().compare(QStringLiteral("localhost."), Qt::CaseInsensitive) == 0;
}

QUrl DshTransport::authorityOf(const QUrl &url) {
    QUrl authority;
    auto scheme = url.scheme().toLower();
    if (scheme == QStringLiteral("wss")) scheme = QStringLiteral("https");
    else if (scheme == QStringLiteral("ws")) scheme = QStringLiteral("http");
    authority.setScheme(scheme);
    authority.setHost(url.host().toLower());
    authority.setPort(url.port(scheme == QStringLiteral("https") ? 443 : 80));
    return authority;
}

void DshTransport::setProxyPolicy(ProxyPolicy policy, const QUrl &authority, const QNetworkProxy &proxy) {
    const QUrl bound = policy == ProxyPolicy::Explicit ? authorityOf(authority) : QUrl{};
    const QNetworkProxy next = policy == ProxyPolicy::Explicit ? proxy : QNetworkProxy(QNetworkProxy::NoProxy);
    if (m_policy == policy && m_boundAuthority == bound && m_proxy == next) return;
    emit connectionRequested();
    m_policy = policy;
    m_boundAuthority = bound;
    m_proxy = next;
    reset(tr("桌面连接代理已更改，请重新登录 DSH。"));
    emit proxyPolicyChanged();
}

void DshTransport::followProxyPolicy(const DshTransport &source) {
    // The desktop proxy is authority-bound; every login, cookie and manager stays local to its transport.
    const auto sync = [this, &source] { setProxyPolicy(source.m_policy, source.m_boundAuthority, source.m_proxy); };
    connect(&source, &DshTransport::proxyPolicyChanged, this, sync);
    sync();
}

QNetworkProxy DshTransport::proxyFor(const QUrl &url) const {
    if (m_policy != ProxyPolicy::Explicit || isLoopback(url) || authorityOf(url) != m_boundAuthority)
        return QNetworkProxy(QNetworkProxy::NoProxy);
    // Credentials are supplied to this proxy's challenge only, never to an origin or HTTP header.
    return QNetworkProxy(QNetworkProxy::HttpProxy, m_proxy.hostName(), m_proxy.port());
}

void DshTransport::authenticateProxy(const QNetworkProxy &challenger, QAuthenticator *auth) const {
    if (!auth || m_proxy.user().isEmpty() || m_origin.isEmpty() || isLoopback(m_origin)
        || m_policy != ProxyPolicy::Explicit || authorityOf(m_origin) != m_boundAuthority
        || challenger.type() != QNetworkProxy::HttpProxy || challenger.port() != m_proxy.port()
        || challenger.hostName().compare(m_proxy.hostName(), Qt::CaseInsensitive) != 0) return;
    auth->setUser(m_proxy.user());
    auth->setPassword(m_proxy.password());
}

void DshTransport::openSocket(QWebSocket &socket, const QString &path) {
    const auto req = socketRequest(path);
    if (req.url().isEmpty()) { socket.abort(); return; }
    if (!m_sockets.contains(&socket)) {
        auto *tracked = &socket;
        connect(tracked, &QObject::destroyed, this, [this, tracked] { m_sockets.remove(tracked); });
        connect(tracked, &QWebSocket::proxyAuthenticationRequired, this,
                [this, tracked](const QNetworkProxy &challenger, QAuthenticator *auth) {
            if (m_sockets.value(tracked) == m_epoch && authenticated()
                && authorityOf(tracked->requestUrl()) == authorityOf(m_origin)) authenticateProxy(challenger, auth);
        });
    }
    m_sockets.insert(&socket, m_epoch);
    socket.setProxy(proxyFor(req.url()));
    socket.open(req);
}

QNetworkRequest DshTransport::request(const QUrl &url) const {
    QNetworkRequest req(url);
    req.setAttribute(QNetworkRequest::RedirectPolicyAttribute, QNetworkRequest::ManualRedirectPolicy);
    req.setAttribute(QNetworkRequest::CookieLoadControlAttribute, QNetworkRequest::Manual);
    req.setAttribute(QNetworkRequest::CookieSaveControlAttribute, QNetworkRequest::Manual);
    req.setAttribute(QNetworkRequest::AuthenticationReuseAttribute, QNetworkRequest::Manual);
    req.setAttribute(QNetworkRequest::CacheSaveControlAttribute, false);
    req.setTransferTimeout(30000);
    if (authenticated()) req.setRawHeader("Cookie", m_cookie);
    return req;
}

void DshTransport::observe(QNetworkReply *reply, QObject *owner, qint64 limit, ReplyFn done) {
    m_replies.insert(reply);
    reply->setReadBufferSize(limit + 1);
    connect(reply, &QIODevice::readyRead, reply, [reply, limit] {
        if (reply->bytesAvailable() > limit) {
            reply->setProperty("overLimit", true);
            reply->abort();
        }
    });
    connect(owner, &QObject::destroyed, reply, &QNetworkReply::abort);
    connect(reply, &QNetworkReply::finished, this, [this, reply, epoch = m_epoch, owner = QPointer<QObject>(owner), done = std::move(done)] {
        m_replies.remove(reply);
        reply->deleteLater();
        if (epoch != m_epoch || !owner) return;
        const int status = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
        done(*reply, status);
        if (status == 401 && epoch == m_epoch && authenticated()) reset(tr("登录已失效，请重新粘贴 DSH 启动链接"));
    });
}

void DshTransport::login(const QUrl &launchUrl) {
    emit connectionRequested();
    const QUrlQuery query(launchUrl);
    const auto tokens = query.allQueryItemValues("token", QUrl::FullyDecoded);
    const bool loopback = isLoopback(launchUrl);
    if (!launchUrl.isValid() || launchUrl.host().isEmpty() || !launchUrl.userInfo().isEmpty() || launchUrl.hasFragment() ||
        (launchUrl.scheme() != "https" && !(launchUrl.scheme() == "http" && loopback)) ||
        tokens.size() != 1 || tokens.front().isEmpty() || query.queryItems().size() != 1) {
        m_status = tr("请输入 dsh web 的启动链接（含 token；非本机连接需 HTTPS）");
        emit statusChanged();
        return;
    }
    if (!loopback && m_policy == ProxyPolicy::Explicit && authorityOf(launchUrl) != m_boundAuthority) {
        reset(tr("启动链接不属于当前代理绑定的 DSH；未发送请求。"));
        return;
    }
    reset(tr("正在登录 DSH…"));
    m_origin = launchUrl.adjusted(QUrl::RemoveQuery | QUrl::RemoveFragment | QUrl::StripTrailingSlash);
    m_network = new QNetworkAccessManager(this);
    m_network->setProxy(proxyFor(m_origin));
    connect(m_network, &QNetworkAccessManager::proxyAuthenticationRequired, this,
            [this, epoch = m_epoch](const QNetworkProxy &challenger, QAuthenticator *auth) {
        if (epoch == m_epoch) authenticateProxy(challenger, auth);
    });
    m_loggingIn = true;
    emit statusChanged();
    observe(m_network->get(request(launchUrl)), this, 64 * 1024, [this](QNetworkReply &reply, int status) {
        m_loggingIn = false;
        if ((status == 302 || status == 303) && reply.error() == QNetworkReply::NoError) {
            for (const auto &cookie : reply.header(QNetworkRequest::SetCookieHeader).value<QList<QNetworkCookie>>()) {
                if (cookie.name().startsWith("dsh-auth-") && !cookie.value().isEmpty()) {
                    m_cookie = cookie.toRawForm(QNetworkCookie::NameAndValueOnly);
                    break;
                }
            }
        }
        m_status = authenticated() ? tr("已登录 DSH") : tr("DSH 登录失败（HTTP %1），请检查启动链接").arg(status);
        emit statusChanged();
        if (authenticated()) { emit authenticatedChanged(); emit authReady(); }
    });
}

QUrl DshTransport::resolve(const QUrl &relative) const {
    // Only a path in this authenticated host's mount. Never hand a cookie to a plugin-provided origin.
    if (!authenticated() || !relative.isValid() || !relative.isRelative() || !relative.authority().isEmpty() ||
        relative.hasFragment() || !relative.path().startsWith('/') || relative.path().startsWith("//") ||
        relative.path().contains('\\') || relative.path().split('/').contains("..")) return {};
    QUrl result = m_origin;
    auto path = m_origin.path(QUrl::FullyEncoded);
    if (path.endsWith('/')) path.chop(1); // QUrl::StripTrailingSlash preserves the root slash.
    path += relative.path(QUrl::FullyEncoded);
    result.setPath(path, QUrl::StrictMode);
    result.setQuery(relative.query(QUrl::FullyEncoded), QUrl::StrictMode);
    return result;
}
QNetworkRequest DshTransport::socketRequest(const QString &path) const {
    auto url = resolve(QUrl(path));
    if (url.isEmpty()) return QNetworkRequest();
    url.setScheme(url.scheme() == "https" ? "wss" : "ws");
    return request(url);
}
void DshTransport::json(const QByteArray &method, const QUrl &relative, const QJsonObject &body, QObject *owner, Callback done, JsonReply policy) {
    // A guarded mutation must not be retried by QNetworkAccessManager after a lost receipt.
    sendJson(method, relative, body, owner, std::move(done), policy, policy == JsonReply::Receipt);
}
void DshTransport::postJsonOnce(const QUrl &relative, const QJsonObject &body, QObject *owner, Callback done, JsonReply policy) {
    sendJson(QByteArrayLiteral("POST"), relative, body, owner, std::move(done), policy, true);
}
void DshTransport::sendJson(const QByteArray &method, const QUrl &relative, const QJsonObject &body, QObject *owner,
                            Callback done, JsonReply policy, bool singlePass) {
    const auto url = resolve(relative);
    if (url.isEmpty()) { done({}, tr("未登录或请求路径无效")); return; }
    auto req = request(url);
    req.setRawHeader("Accept", "application/json");
    QNetworkReply *reply;
    if (method == "GET") reply = m_network->get(req);
    else if (method == "POST") {
        req.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
        auto bytes = QJsonDocument(body).toJson(QJsonDocument::Compact);
        const bool prompt = relative.path() == QStringLiteral("/api/session/prompt");
        if (singlePass || prompt) {
            req.setHeader(QNetworkRequest::ContentLengthHeader, bytes.size());
            req.setAttribute(QNetworkRequest::DoNotBufferUploadDataAttribute, true);
            auto *upload = new SinglePassBody(std::move(bytes));
            // Qt can consume the upload before detecting an idle peer's FIN. A
            // rewind is unsafe even then: the same error follows a lost receipt.
            auto *network = m_network;
            if (prompt && isLoopback(url)) {
                network = new QNetworkAccessManager(m_network);
                network->setProxy(m_network->proxy());
            }
            reply = network->post(req, upload);
            if (network != m_network)
                connect(reply, &QObject::destroyed, network, &QObject::deleteLater);
            upload->setParent(reply);
        } else {
            reply = m_network->post(req, bytes);
        }
    } else { done({}, tr("不支持的请求方法")); return; }
    const qint64 limit = policy == JsonReply::Receipt ? 8192 : policy == JsonReply::AccountExport ? 8 * MiB : 64 * MiB;
    observe(reply, owner, limit, [policy, done = std::move(done)](QNetworkReply &r, int code) {
        QString error = httpError(r, code);
        const auto isJson = [&r] {
            return r.header(QNetworkRequest::ContentTypeHeader).toString().section(';', 0, 0).trimmed()
                .compare("application/json", Qt::CaseInsensitive) == 0;
        };
        if (policy != JsonReply::Standard && error.isEmpty() && (code != 200 || !isJson())) {
            done({}, QObject::tr("DSH 返回了无效 JSON"));
            return;
        }
        QJsonValue value;
        if (error.isEmpty() && code != 204) value = decode(r, error);
        else if (code >= 400 && (code < 500 || (policy != JsonReply::Standard && code == 503)) && !r.property("overLimit").toBool() && r.bytesAvailable() <= 4096
                 && isJson()) {
            // Preserve bounded business refusal details without turning the HTTP error into success.
            QString parseError;
            value = decode(r, parseError);
        }
        done(value, error);
    });
}
void DshTransport::rpc(const QString &endpoint, const QJsonObject &args, QObject *owner, Callback done) {
    rpcWithDetails(endpoint, args, owner, [done = std::move(done)](QJsonValue value, QString error, const QVariantMap &) {
        done(std::move(value), std::move(error));
    });
}

void DshTransport::rpcWithDetails(const QString &endpoint, const QJsonObject &args, QObject *owner, RpcCallback done,
                                  RpcDelivery delivery) {
    static const QRegularExpression valid(QStringLiteral(R"(^[A-Za-z0-9_$.-]+(?:/[A-Za-z0-9_$.-]+)*$)"));
    if (!valid.match(endpoint).hasMatch() || endpoint.split('/').contains(".") || endpoint.split('/').contains("..")) {
        done({}, tr("DSH RPC 名称无效"), {}); return;
    }
    const auto id = QUuid::createUuid().toString(QUuid::WithoutBraces);
    const QJsonObject body{{"type", "client-request"}, {"rpcId", id}, {"method", endpoint},
                           {"payload", QJsonObject{{"args", args}}}};
    sendJson("POST", QUrl("/api/" + endpoint), body, owner,
        [id, done = std::move(done)](QJsonValue value, QString error) {
            const auto envelope = value.toObject(), result = envelope.value("result").toObject();
            QVariantMap details;
            if (error.isEmpty()) {
                if (envelope.value("type") != "server-response" || !result.value("ok").isBool()) error = tr("DSH RPC 响应格式无效");
                else if (envelope.value("rpcId") != id) error = tr("DSH RPC 响应 ID 不匹配");
                else if (!result.value("ok").toBool()) {
                    const auto refusal = result.value("error").toObject();
                    error = rejection(refusal);
                    const auto code = refusal.value("code").toString();
                    const auto reason = refusal.value("details").toObject().value("reason").toString();
                    if (!code.isEmpty()) details.insert(QStringLiteral("code"), code);
                    if (!reason.isEmpty()) details.insert(QStringLiteral("reason"), reason);
                }
            }
            const auto payload = error.isEmpty() ? result.value("value") : QJsonValue();
            done(payload, std::move(error), std::move(details));
        }, JsonReply::Standard, delivery == RpcDelivery::SinglePass);
}

void DshTransport::asset(const QUrl &relative, QObject *owner, std::function<void(QByteArray, QString)> done) {
    const auto url = resolve(relative);
    if (url.isEmpty() || !relative.path().startsWith("/dsh-go/v1/assets/")) {
        done({}, tr("不允许的插件资源路径")); return;
    }
    observe(m_network->get(request(url)), owner, 8 * MiB, [done = std::move(done)](QNetworkReply &r, int status) {
        const auto error = httpError(r, status);
        done(error.isEmpty() ? r.readAll() : QByteArray{}, error);
    });
}

QString DshTransport::fileGrantScope(const QString &sessionId, const QString &workspaceId, quint64 lifetime) const {
    if (!authenticated() || sessionId.isEmpty()) return {};
    return m_fileGrantEpoch + ':' + QString::fromUtf8(QJsonDocument(QJsonArray{
        sessionId, workspaceId, QString::number(lifetime)}).toJson(QJsonDocument::Compact));
}

bool DshTransport::prepareAttachment(const QVariantMap &item, const QString &sessionId, const QString &scope,
                                     Attachment &attachment, QString &error) {
    return SelectedFilePolicy::prepare(item, sessionId, scope, attachment, error);
}

void DshTransport::upload(const QString &sessionId, const QVariantMap &item, QObject *owner, Callback done) {
    if (!authenticated() || sessionId.isEmpty()) { done({}, tr("附件需要一个已连接的会话")); return; }
    Attachment attachment;
    QString error;
    const auto scope = fileGrantScope(sessionId);
    if (!prepareAttachment(item, sessionId, scope, attachment, error)) { done({}, error); return; }
    uploadPrepared(sessionId, scope, attachment, owner, std::move(done));
}

void DshTransport::uploadPrepared(const QString &sessionId, const QString &scope, const Attachment &attachment, QObject *owner,
                                  Callback done, std::function<bool()> current) {
    if (!authenticated() || sessionId.isEmpty()) { done({}, tr("附件需要一个已连接的会话")); return; }
    if (current && !current()) { done({}, tr("附件发送目标已改变；内容已保留")); return; }
    if (!attachment.content.isEmpty()) { done(attachment.content, {}); return; }
    const auto device = attachment.device;
    if (!device || attachment.sessionId != sessionId || attachment.scope != scope
        || !scope.startsWith(m_fileGrantEpoch + ':') || device->size() != attachment.size || !device->seek(0)) {
        done({}, tr("原件授权、目标或快照已失效；未发送，内容已保留")); return;
    }
    const auto name = attachment.name;
    auto receipt = [done = std::move(done), digest = attachment.sha256, size = attachment.size, sessionId](QJsonValue value, QString error) {
        const auto result = value.toObject();
        const auto id = result.value("receiptId").toString();
        const auto file = result.value("file").toObject();
        if (error.isEmpty() && (id.isEmpty() || file.value("attachmentId").toString() != "sha256:" + digest
            || !file.value("bytes").isDouble() || file.value("bytes").toDouble() != double(size)
            || (result.contains("sessionId") && result.value("sessionId").toString() != sessionId)))
            error = tr("DSH 附件收据与授权原件的 SHA-256、字节数或会话不符；未提交请求，内容已保留");
        done(error.isEmpty() ? QJsonObject{{"type","file"},{"receiptId",id}} : QJsonObject{}, error);
    };
    auto legacy = [this, device, sessionId, name, owner, receipt, current] {
        if (current && !current()) { receipt({}, tr("附件发送目标已改变；未重试上传，内容已保留")); return; }
        if (device->size() > 30 * MiB || !device->seek(0)) { receipt({}, tr("此 DSH 不支持流式上传；单文件上限为 30 MiB")); return; }
        const auto bytes = device->read(30 * MiB + 1);
        if (bytes.size() != device->size() || bytes.size() > 30 * MiB) { receipt({}, tr("无法完整读取文件")); return; }
        rpc("fileUploads/upload", {{"agentId",sessionId},{"request",QJsonObject{{"name",name},{"data",QString::fromLatin1(bytes.toBase64())}}}}, owner, receipt);
    };
    if (m_legacyUpload) { legacy(); return; }
    QUrl route(QStringLiteral("/api/session/uploadFileBinary"));
    route.setQuery(QUrlQuery{{"sessionId",sessionId},{"name",name}});
    auto req = request(resolve(route));
    req.setHeader(QNetworkRequest::ContentTypeHeader, "application/octet-stream");
    req.setHeader(QNetworkRequest::ContentLengthHeader, attachment.size);
    req.setAttribute(QNetworkRequest::DoNotBufferUploadDataAttribute, true);
    req.setTransferTimeout(600000);
    observe(m_network->post(req, device.data()), owner, 64 * 1024, [this, legacy, receipt](QNetworkReply &r, int status) {
        // Only confirmed absence of the stock route permits its stock compatibility endpoint.
        if (status == 404 && (r.error() == QNetworkReply::ContentNotFoundError || r.error() == QNetworkReply::NoError)) {
            const auto response = QJsonDocument::fromJson(r.peek(64 * 1024)).object();
            if (!response.contains("ok") && !response.contains("result")) {
                m_legacyUpload = true; legacy(); return;
            }
        }
        QString error = httpError(r, status);
        QJsonObject body;
        if (error.isEmpty()) body = decode(r, error).toObject();
        if (error.isEmpty() && body.value("ok") != true) error = rejection(body.value("error").toObject());
        receipt(body.value("value"), error);
    });
}
