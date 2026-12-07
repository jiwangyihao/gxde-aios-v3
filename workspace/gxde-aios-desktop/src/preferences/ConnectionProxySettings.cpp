#include "ConnectionProxySettings.h"
#include "PreferenceTargetFile.h"
#include "net/DshTransport.h"
#include <QDir>
#include <QNetworkProxy>
#include <QSettings>
#include <algorithm>

namespace {
const QString group = QStringLiteral("connectionProxy/desktop");
bool clean(const QString &s) {
    return std::none_of(s.cbegin(), s.cend(), [](QChar c) { return c.isNull() || c.category() == QChar::Other_Control; });
}
bool endpoint(const QString &text, const QString &scheme, int defaultPort, QUrl &result) {
    if (text.isEmpty() || text.size() > 2048 || text != text.trimmed() || text.contains(u'@') || !clean(text)) return false;
    const QUrl url(text, QUrl::StrictMode);
    if (!url.isValid() || url.scheme() != scheme || url.host().isEmpty() || !url.userInfo().isEmpty()
        || (url.path() != QStringLiteral("/") && !url.path().isEmpty()) || url.hasQuery() || url.hasFragment()
        || url.port(defaultPort) <= 0) return false;
    result.setScheme(scheme);
    result.setHost(url.host().toLower());
    result.setPort(url.port(defaultPort));
    return true;
}
enum class RouteIssue { None, Mode, Authority, Address };
RouteIssue parseRoute(const QString &mode, const QString &authority, const QString &proxy, QUrl &target, QUrl &via) {
    if (mode == u"direct") return RouteIssue::None;
    if (mode != u"http") return RouteIssue::Mode;
    if (!endpoint(authority, QStringLiteral("https"), 443, target) || DshTransport::isLoopback(target))
        return RouteIssue::Authority;
    return endpoint(proxy, QStringLiteral("http"), 80, via) ? RouteIssue::None : RouteIssue::Address;
}
}

ConnectionProxySettings::ConnectionProxySettings(DshTransport &transport, QObject *parent)
    : QObject(parent), m_transport(transport) {
    QSettings settings;
    settings.setFallbacksEnabled(false);
    settings.beginGroup(group);
    const auto mode = settings.value(QStringLiteral("mode"), m_mode).toString();
    if (parseRoute(mode, settings.value(QStringLiteral("authority")).toString(), settings.value(QStringLiteral("proxy")).toString(),
                   m_authority, m_endpoint) == RouteIssue::None
        && settings.status() == QSettings::NoError) {
        m_mode = mode;
    } else {
        // An invalid or unreadable policy must never silently send a remote login directly.
        m_mode = QStringLiteral("http");
        m_authority.clear(); m_endpoint.clear();
        m_status = tr("已保存的连接代理不可用；远程登录已阻止，请重新设置。");
    }
    apply();
}
void ConnectionProxySettings::apply(const QString &username, const QString &password) {
    if (m_mode == u"direct") { m_transport.setProxyPolicy(DshTransport::ProxyPolicy::Direct); return; }
    m_transport.setProxyPolicy(DshTransport::ProxyPolicy::Explicit, m_authority,
        QNetworkProxy(QNetworkProxy::HttpProxy, m_endpoint.host(), quint16(m_endpoint.port(80)), username, password));
}
bool ConnectionProxySettings::fail(const QString &message) { m_status = message; emit changed(); return false; }
bool ConnectionProxySettings::save(const QString &mode, const QString &authority, const QString &address,
                                   const QString &username, const QString &password) {
    QUrl target, proxy;
    if (const auto issue = parseRoute(mode, authority, address, target, proxy); issue != RouteIssue::None) {
        if (issue == RouteIssue::Authority) emit authorityRejected();
        if (issue == RouteIssue::Address) emit addressRejected();
        return fail(tr("请输入准确的非回环 DSH HTTPS 地址和 HTTP 代理地址，仅可包含协议、主机和端口。"));
    }
    if (mode == u"http" && (username.size() > 1024 || password.size() > 4096 || username.contains(u':')
        || !clean(username) || !clean(password) || (username.isEmpty() && !password.isEmpty())))
        return fail(tr("代理认证字段无效，原路由未修改。"));
    QSettings settings;
    settings.setFallbacksEnabled(false);
    settings.sync();
    if (settings.status() != QSettings::NoError || !settings.isWritable()
        || (QDir::isAbsolutePath(settings.fileName()) && !preferenceTargetAllowsWrite(QFileInfo(settings.fileName()))))
        return fail(tr("无法保存连接代理，原路由未修改。"));
    settings.beginGroup(group);
    settings.setValue(QStringLiteral("mode"), mode);
    settings.setValue(QStringLiteral("authority"), target.toString(QUrl::FullyEncoded));
    settings.setValue(QStringLiteral("proxy"), proxy.toString(QUrl::FullyEncoded));
    settings.sync();
    if (settings.status() != QSettings::NoError) return fail(tr("连接代理未保存，原路由未修改。"));
    m_mode = mode; m_authority = target; m_endpoint = proxy;
    apply(username, password);
    m_status = tr("桌面连接代理已保存。"); emit changed(); return true;
}
