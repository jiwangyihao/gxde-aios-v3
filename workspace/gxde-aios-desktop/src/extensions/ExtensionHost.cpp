#include "ExtensionHost.h"
#include "KitDocument.h"
#include "MascotPacks.h"
#include "net/DshTransport.h"
#include "FrozenSlots.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QLocale>
#include <QStandardPaths>
#include "platform/DesktopDataPaths.h"
#include <QUrlQuery>
#include <algorithm>

namespace {
// gxde-ai-see f7f8afda installs these hicolor files. Only verified local bytes
// may identify the original assistant; an unrelated theme alias is not proof.
QUrl installedXiaoaiIcon(const QString &relative, qint64 size, const char *sha256)
{
    const QStringList files = QStandardPaths::locateAll(QStandardPaths::GenericDataLocation, relative);
    for (const QString &path : files) {
        QFile file(path);
        if (file.size() != size || !file.open(QIODevice::ReadOnly)) continue;
        const QByteArray bytes = file.read(size + 1);
        if (bytes.size() == size && QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex() == sha256)
            return QUrl::fromEncoded("data:image/png;base64," + bytes.toBase64());
    }
    return {};
}

// The original application itself falls back to the installed 256px hicolor asset.
QUrl installedLargeXiaoaiIcon()
{
    static const QUrl source = installedXiaoaiIcon(
        QStringLiteral("icons/hicolor/256x256/apps/gxde-ai-see.png"), 78318,
        "3ab537eb0e8222e694478f520de2292c69594554e5397e2d66cfbd4ef32bc7d0");
    return source;
}

const QString sparkyId = QStringLiteral("spark.sparky");
QString installedMascotRoot()
{
    return QDir::cleanPath(QDir(QCoreApplication::applicationDirPath()).filePath(QStringLiteral(GXDE_INSTALLED_MASCOT_ROOT)));
}
const QStringList surfaces{"composer.actions", "message.actions", "composer.strip", "panels", "composer.tools", "session.actions"};
// Placement negotiation and passive turn notes never enter the action dispatch allowlist.
const QString turnNoteSurface = QStringLiteral("turn.note");
const QString negotiatedSurfaces = surfaces.join(',') + QStringLiteral(",plugin,") + turnNoteSurface;
QString issueText(const QJsonArray &issues)
{
    QStringList result;
    for (const auto &value : issues) {
        const auto issue = value.toObject();
        result.append(issue.value("path").toString() + ": " + issue.value("message").toString(issue.value("code").toString()));
        if (result.size() == 32) break;
    }
    return result.join('\n');
}
QString subIdentity(const QString &pkg, const QString &id, const QString &session, const QString &message)
{
    return pkg + QChar(0x1f) + id + QChar(0x1f) + session + QChar(0x1f) + message;
}
}

QUrl ExtensionHost::xiaoaiTitleAvatar() const
{
    static const QUrl source = installedXiaoaiIcon(
        QStringLiteral("icons/hicolor/24x24/apps/gxde-ai-see.png"), 1556,
        "8fb6b4c973c3f7859b5c937cdadfa291476e800fe97e050cd6c6620e73bd5c95");
    return source.isEmpty() ? installedLargeXiaoaiIcon() : source;
}

QUrl ExtensionHost::xiaoaiHeroAvatar() const
{
    static const QUrl source = installedXiaoaiIcon(
        QStringLiteral("icons/hicolor/128x128/apps/gxde-ai-see.png"), 23334,
        "7aa42d26ce5b02f2ec20c01a580add2b2b0d4ae6b106bd887ffaef6b6e063d13");
    return source.isEmpty() ? installedLargeXiaoaiIcon() : source;
}

ExtensionHost::ExtensionHost(DshTransport *transport, QObject *parent, const QString &settingsFile)
    : QObject(parent), m_transport(transport),
      m_settings(settingsFile.isEmpty() ? std::make_unique<QSettings>() : std::make_unique<QSettings>(settingsFile, QSettings::IniFormat))
{
    m_clock.start();
    const auto selected = m_settings->value("extensions/mascot");
    // Before the data component existed, an explicitly selected pack without a saved
    // directory came from the user's app-data directory, not the installation.
    const auto defaultRoot = selected.isValid()
        ? DesktopDataPaths::location(QStandardPaths::AppDataLocation) + QStringLiteral("/mascots")
        : installedMascotRoot();
    m_packDirectory = m_settings->value("extensions/mascotDirectory", defaultRoot).toString();
    m_selectedPack = selected.toString();
    m_mascotEnabled = m_settings->value("extensions/mascotEnabled", false).toBool();
    m_webEnabled = m_settings->value("extensions/webEnabled", false).toBool();
    m_webUrl = m_settings->value("extensions/webUrl").toUrl();
    reloadMascots();
    m_socket.setMaxAllowedIncomingMessageSize(49152);
    m_socket.setMaxAllowedIncomingFrameSize(49152);
    m_reconnect.setSingleShot(true);
    connect(&m_reconnect, &QTimer::timeout, this, &ExtensionHost::connectStream);
    m_refreshDebounce.setSingleShot(true);
    m_refreshDebounce.setInterval(300);
    connect(&m_refreshDebounce, &QTimer::timeout, this, &ExtensionHost::refresh);
    connect(&m_socket, &QWebSocket::connected, this, [this] {
        m_lastFrame = m_clock.elapsed();
        sendFrame({{"t", "hello"}, {"v", QJsonArray{1}}, {"locale", QLocale().bcp47Name()}});
        m_heartbeat.start(25000);
    });
    connect(&m_socket, &QWebSocket::textMessageReceived, this, &ExtensionHost::streamMessage);
    connect(&m_socket, &QWebSocket::disconnected, this, [this] {
        m_connection.clear();
        if (m_streamReady && m_transport && m_transport->authenticated() && !m_enabled.isEmpty()) {
            m_streamInterrupted = true;
            if (m_panelVisible) invalidatePanel(tr("扩展连接已中断。重新连接后请刷新面板。"));
        }
        m_streamReady = false;
        // A new socket must obtain its own note and strip baselines.
        m_subscriptions.removeIf([](const auto &it) { return it.value().kind == Subscription::TurnNote || it.value().kind == Subscription::Strip; });
        for (auto &watch : m_panelDataWatches) watch.live = false;
        m_heartbeat.stop();
        if (!m_pending.isEmpty()) fail(tr("The extension connection closed; outstanding results are unknown. Reconnect and check the affected conversation or extension before retrying."));
        m_pending.clear();
        m_earlyCompletions.clear();
        touch();
        if (m_transport && m_transport->authenticated() && !m_enabled.isEmpty()) {
            const int delay = std::min(30, 1 << std::min(m_backoff++, 5));
            m_reconnect.start(delay * 1000);
        }
    });
    connect(&m_socket, &QWebSocket::errorOccurred, this, [this](QAbstractSocket::SocketError) {
        if (!m_enabled.isEmpty()) fail(tr("Extension live connection: %1").arg(m_socket.errorString()));
    });
    connect(&m_heartbeat, &QTimer::timeout, this, [this] {
        if (m_clock.elapsed() - m_lastFrame > 60000) m_socket.close();
        else sendFrame({{"t", "ping"}});
    });
    m_expiry.setInterval(1000);
    connect(&m_expiry, &QTimer::timeout, this, [this] {
        const auto now = m_clock.elapsed();
        for (auto it = m_earlyCompletions.begin(); it != m_earlyCompletions.end();) {
            if (it.value().first < now) it = m_earlyCompletions.erase(it); else ++it;
        }
        bool expired = false;
        bool panelExpired = false;
        for (auto it = m_pending.begin(); it != m_pending.end();) {
            if (it->deadline <= now) {
                sendFrame({{"t", "cancel"}, {"pending", it.key()}});
                panelExpired |= it->surface == "panel";
                it = m_pending.erase(it);
                expired = true;
            } else ++it;
        }
        for (auto it = m_inflight.begin(); it != m_inflight.end();) {
            if (it->deadline <= now) {
                panelExpired |= it->surface == "panel";
                it = m_inflight.erase(it);
                expired = true;
            } else ++it;
        }
        if (panelExpired) invalidatePanel();
        else if (expired) fail(tr("An extension action timed out. Its result is unknown; check the affected conversation or extension before retrying."));
        if (m_pending.isEmpty() && m_earlyCompletions.isEmpty() && m_inflight.isEmpty()) m_expiry.stop();
    });
    if (m_transport) {
        connect(m_transport, &DshTransport::hostReset, this, &ExtensionHost::resetHost);
        connect(m_transport, &DshTransport::authReady, this, &ExtensionHost::refresh);
        if (m_transport->authenticated()) QTimer::singleShot(0, this, &ExtensionHost::refresh);
    }
}
ExtensionHost::~ExtensionHost()
{
    disconnect(&m_socket, nullptr, this, nullptr);
    m_socket.abort();
}
void ExtensionHost::touch() { ++m_revision; emit changed(); }
void ExtensionHost::fail(const QString &message)
{
    m_error = message.left(4096);
    touch();
    emit noticeRequested(tr("Extension: %1").arg(m_error));
}
void ExtensionHost::dismissError() { m_error.clear(); touch(); }
void ExtensionHost::resetHost()
{
    ++m_epoch;
    ++m_catalogGeneration;
    m_enabled.clear();
    m_reconnect.stop();
    m_refreshDebounce.stop();
    m_error.clear();
    m_streamInterrupted = false;
    closePanel();
    m_socket.abort();
    m_connection.clear();
    m_streamReady = false;
    m_pending.clear();
    m_inflight.clear();
    m_earlyCompletions.clear();
    m_subscriptions.clear();
    m_imageBytes = 0;
    m_plugins = {};
    m_bridgeVersion.clear();
    m_images.clear();
    m_loading = false;
    touch();
}
QVariantList ExtensionHost::plugins() const
{
    QVariantList result;
    for (const auto &value : m_plugins) {
        auto plugin = value.toObject().toVariantMap();
        plugin.insert("enabled", enabled(plugin.value("pkg").toString()));
        plugin.insert("issuesText", issueText(value.toObject().value("issues").toArray()));
        QStringList unsupported;
        const auto contributions = value.toObject().value("contributes").toObject();
        for (auto it = contributions.begin(); it != contributions.end(); ++it) {
            if (!surfaces.contains(it.key()) && it.key() != turnNoteSurface && !it.value().toArray().isEmpty())
                unsupported.append(it.key().left(80));
        }
        if (!unsupported.isEmpty())
            plugin.insert("unsupportedSurfaces", unsupported.join(QStringLiteral(", ")));
        result.append(plugin);
    }
    return result;
}
bool ExtensionHost::enabled(const QString &package) const { return m_enabled.contains(package); }
void ExtensionHost::invalidateCatalog(const QString &reason)
{
    // A bridge change names no package. Keep local opt-ins, but no old declaration
    // or earlier catalog GET may authorize another gesture or a late UI effect.
    ++m_catalogGeneration;
    m_plugins = {};
    m_bridgeVersion.clear();
    if (m_panelVisible) invalidatePanel(reason);
    for (auto it = m_pending.cbegin(); it != m_pending.cend(); ++it)
        sendFrame({{"t", "cancel"}, {"pending", it.key()}});
    m_pending.clear();
    m_inflight.clear();
    m_earlyCompletions.clear();
    reconcileSubscriptions();
    if (!m_panelVisible) touch();
}
bool ExtensionHost::ingestContributions(const QJsonObject &response)
{
    m_bridgeVersion.clear(); // Invalid, missing or old metadata is not a release report.
    if (response.value("v").toInt() != 1 || !response.value("plugins").isArray() || response.value("plugins").toArray().size() > 128 || QJsonDocument(response).toJson(QJsonDocument::Compact).size() > 1048576) {
        if (m_panelVisible) invalidatePanel(tr("无法核实扩展状态。请刷新面板。"));
        fail(tr("Invalid extension contributions response (expected protocol v1 and at most 128 plugins)."));
        return false;
    }
    QJsonArray clean;
    QSet<QString> found;
    for (const auto &value : response.value("plugins").toArray()) {
        const auto plugin = value.toObject();
        const auto package = plugin.value("pkg").toString();
        if (!KitDocument::validPackage(package) || found.contains(package)) {
            if (m_panelVisible) invalidatePanel(tr("无法核实扩展状态。请刷新面板。"));
            fail(tr("Invalid or duplicate extension package identifier."));
            return false;
        }
        found.insert(package);
        clean.append(plugin);
        if (!plugin.value("native").toBool() || plugin.value("state").toString() != "ok") m_enabled.remove(package);
    }
    m_plugins = clean;
    m_bridgeVersion = response.value(QStringLiteral("bridge")).toString().trimmed();
    m_enabled.intersect(found);
    if (m_panelVisible && contribution(m_panel.value("pkg").toString(), "panels", m_panel.value("id").toString()).isEmpty()) closePanel();
    reconcileSubscriptions();
    if (m_enabled.isEmpty()) { m_reconnect.stop(); m_socket.close(); }
    touch();
    return true;
}
QUrl ExtensionHost::endpoint(const QString &path, const QString &sessionId, const QString &messageId) const
{
    QUrl url(path);
    QUrlQuery query;
    query.addQueryItem("v", "1");
    query.addQueryItem("app", QCoreApplication::applicationVersion().isEmpty() ? "0.0.0" : QCoreApplication::applicationVersion());
    query.addQueryItem("locale", QLocale().bcp47Name());
    query.addQueryItem("surfaces", negotiatedSurfaces);
    query.addQueryItem("components", KitDocument::components().join(','));
    if (!sessionId.isEmpty()) query.addQueryItem("sessionId", sessionId);
    if (!messageId.isEmpty()) query.addQueryItem("messageId", messageId);
    url.setQuery(query);
    return url;
}
void ExtensionHost::refresh()
{
    if (!m_transport || !m_transport->authenticated()) { fail(tr("Connect to DSH to discover native extensions.")); return; }
    m_loading = true;
    touch();
    const auto generation = ++m_catalogGeneration;
    const auto epoch = m_epoch;
    m_transport->json("GET", endpoint("/dsh-go/v1/contributions"), {}, this,
        [this, epoch, generation](QJsonValue value, QString error) {
        if (epoch != m_epoch || generation != m_catalogGeneration) return;
        m_loading = false;
        if (!error.isEmpty()) {
            m_bridgeVersion.clear();
            if (m_panelVisible) invalidatePanel(tr("无法核实扩展状态。请刷新面板。"));
            fail(tr("Extension discovery failed: %1").arg(error));
        } else if (ingestContributions(value.toObject())) { m_error.clear(); touch(); }
    });
}
void ExtensionHost::setPluginEnabled(const QString &package, bool active)
{
    bool present = false;
    for (const auto &value : m_plugins) {
        const auto p = value.toObject();
        if (p.value("pkg").toString() == package && p.value("native").toBool() && p.value("state").toString() == "ok") present = true;
    }
    if (active && !present) { fail(tr("This extension has no compatible native contribution.")); return; }
    if (enabled(package) == active) return;
    if (active) m_enabled.insert(package);
    else {
        m_enabled.remove(package);
        if (m_panelVisible && m_panel.value("pkg").toString() == package) closePanel();
    }
    for (auto it = m_inflight.begin(); it != m_inflight.end();) {
        if (it->package == package) it = m_inflight.erase(it); else ++it;
    }
    for (auto it = m_pending.begin(); it != m_pending.end();) {
        if (it->package == package) { sendFrame({{"t", "cancel"}, {"pending", it.key()}}); it = m_pending.erase(it); }
        else ++it;
    }
    reconcileSubscriptions();
    if (m_enabled.isEmpty()) { m_reconnect.stop(); m_socket.close(); }
    else connectStream();
    touch();
}
const QJsonObject ExtensionHost::contribution(const QString &package, const QString &surface, const QString &id) const
{
    if (!enabled(package) || !surfaces.contains(surface) || !KitDocument::validId(id)) return {};
    for (const auto &value : m_plugins) {
        const auto plugin = value.toObject();
        if (plugin.value("pkg").toString() != package) continue;
        for (const auto &c : plugin.value("contributes").toObject().value(surface).toArray()) {
            const auto item = c.toObject();
            if (item.value("id").toString() == id && item.value("ready").toBool() && item.value("requires").toArray().isEmpty()) return item;
        }
    }
    return {};
}
QStringList ExtensionHost::slotNames() const
{
    QStringList result;
    for (const auto &value : frozenSlotPolicy().value("slots").toArray()) result.append(value.toString());
    return result;
}
QVariantList ExtensionHost::entriesForSlot(const QString &slot, const QString &sessionId, const QString &messageId) const
{
    if (!frozenSlotPolicy().value("slots").toArray().contains(slot)) return {};
    QVariantList entries;
    for (const auto &value : m_plugins) {
        const auto plugin = value.toObject();
        const auto package = plugin.value("pkg").toString();
        if (!enabled(package)) continue;
        const auto contributes = plugin.value("contributes").toObject();
        for (const auto &surface : surfaces) {
            int count = 0;
            for (const auto &entry : contributes.value(surface).toArray()) {
                if (++count > (surface == "panels" ? 4 : surface == "composer.strip" ? 1 : 2)) break;
                const auto item = entry.toObject();
                if (!item.value("ready").toBool() || !KitDocument::validId(item.value("id").toString()) || !KitDocument::desktopSlots(surface, item).contains(slot)) continue;
                auto out = item.toVariantMap();
                out.insert("pkg", package);
                out.insert("surface", surface);
                out.insert("pluginTitle", plugin.value("title").toString(package).left(200));
                QString label = item.value("label").toString(item.value("title").toString(item.value("text").toString()));
                if (surface == "composer.strip") {
                    if (m_streamReady && !m_streamInterrupted) {
                        for (const auto &sub : m_subscriptions) {
                            if (sub.kind == Subscription::Strip && sub.package == package && sub.id == item.value("id").toString() && sub.sessionId == sessionId && sub.messageId == messageId && !sub.revision.isEmpty() && sub.data.isObject())
                                label = sub.data.toObject().value("text").toString();
                        }
                    }
                    if (label.isEmpty()) continue;
                }
                out.insert("label", label.left(surface == "composer.strip" ? 24 : 200));
                const bool needsSession = surface == "session.actions" || (surface == "panels" && slot == "sidebar");
                const bool context = (!needsSession || !sessionId.isEmpty()) &&
                    (surface != "message.actions" || (!sessionId.isEmpty() && !messageId.isEmpty()));
                const bool supported = item.value("requires").toArray().isEmpty();
                out.insert("available", supported && context && (surface != "composer.strip" || item.value("tappable").toBool()));
                out.insert("reason", !supported ? tr("Requires capabilities unavailable in this native host") : !context ? tr("Select a conversation/message first") : QString());
                entries.append(out);
            }
        }
    }
    return entries;
}
QVariantList ExtensionHost::turnNotes(const QString &sessionId, const QString &turn) const
{
    QVariantList notes;
    if (sessionId.isEmpty() || turn.isEmpty() || !m_streamReady || m_streamInterrupted) return notes;
    // Use catalog order, not QHash iteration order, when multiple plugins annotate a turn.
    for (const auto &value : m_plugins) {
        const auto plugin = value.toObject();
        const auto package = plugin.value("pkg").toString();
        if (!enabled(package)) continue;
        for (const auto &sub : m_subscriptions) {
            if (sub.kind != Subscription::TurnNote || sub.sessionId != sessionId || sub.package != package || sub.revision.isEmpty()) continue;
            const auto note = sub.data.toObject().value(turn).toObject();
            const auto text = note.value("text").toString();
            if (text.isEmpty()) continue;
            notes.append(QVariantMap{{"text", text}, {"tone", note.value("tone").toString()},
                                     {"pluginTitle", plugin.value("title").toString(package)}});
            if (notes.size() == 2) return notes;
        }
    }
    return notes;
}
QJsonObject ExtensionHost::scope(const QString &sessionId, const QString &messageId)
{
    QJsonObject result;
    if (!sessionId.isEmpty()) result.insert("sessionId", sessionId);
    if (!messageId.isEmpty()) result.insert("messageId", messageId);
    return result;
}
QString ExtensionHost::invocationKey(const Invocation &i)
{
    return subIdentity(i.package, i.id, i.sessionId, i.messageId) + QChar(0x1f) + i.action;
}
bool ExtensionHost::actionBusy(const QString &package, const QString &id, const QString &action) const
{
    for (const auto &i : m_inflight) if (i.package == package && i.id == id && i.action == action) return true;
    for (const auto &i : m_pending) if (i.package == package && i.id == id && i.action == action) return true;
    return false;
}
void ExtensionHost::activateContribution(const QString &package, const QString &surface, const QString &id, const QString &sessionId, const QString &messageId)
{
    if (surface == turnNoteSurface) { fail(tr("Turn notes are read-only and cannot be invoked.")); return; }
    const auto item = contribution(package, surface, id);
    if (item.isEmpty()) { fail(tr("Enable a compatible, ready extension before using its contributions.")); return; }
    if ((surface == "message.actions" && (sessionId.isEmpty() || messageId.isEmpty())) || (surface == "session.actions" && sessionId.isEmpty())) {
        fail(tr("This extension action needs a selected conversation or message.")); return;
    }
    if (surface == "panels") { openPanel(package, id, sessionId, messageId); return; }
    if (surface == "composer.strip" && !item.value("tappable").toBool()) return;
    if (surface == "composer.strip" && item.value("panel").isString()) { openPanel(package, item.value("panel").toString(), sessionId, messageId); return; }
    Invocation i{package, id, surface, sessionId, messageId, {}, m_epoch, m_panelGeneration, m_clock.elapsed() + 3000};
    if (item.contains("effect")) applyEffects(i, item.value("effect").toArray(), false, true);
    else invoke(i);
}
void ExtensionHost::invokePanel(const QString &viewToken, const QString &action, const QVariantMap &args)
{
    if (!m_panelVisible || m_panelLoading || m_panel.contains("error") || viewToken.isEmpty() ||
        viewToken != m_panel.value("viewToken").toString() || !KitDocument::validActionId(action)) return;
    const auto object = QJsonObject::fromVariantMap(args);
    if (QJsonDocument(object).toJson(QJsonDocument::Compact).size() > 1024) { fail(tr("Extension action arguments exceed 1 KiB.")); return; }
    const auto package = m_panel.value("pkg").toString(), id = m_panel.value("id").toString();
    if (contribution(package, "panels", id).isEmpty()) { fail(tr("The panel is no longer enabled.")); return; }
    // Only actual control nodes can declare actions, never objects inside action arguments.
    const auto serialized = QJsonDocument::fromVariant(m_rendered.value("root")).object();
    std::function<bool(const QJsonObject &)> declared = [&](const QJsonObject &o) {
        const auto type = o.value("type").toString();
        if (type == "actions" || type == "list") {
            for (const auto &entry : o.value("items").toArray()) {
                const auto reference = entry.toObject().value("action").toObject();
                if (reference.value("id").toString() == action && reference.value("args").toObject() == object) return true;
            }
        } else if (type == "confirm" && o.value("id").toString() == action) {
            return object.size() == 1 && object.value("confirmed").isBool();
        } else if (type == "options" && o.value("id").toString() == action) {
            QSet<QString> values;
            for (const auto &option : o.value("options").toArray()) values.insert(option.toObject().value("value").toString());
            if (object.size() != 1) return false;
            if (!o.value("multi").toBool()) return object.value("value").isString() && values.contains(object.value("value").toString());
            if (!object.value("values").isArray() || object.value("values").toArray().size() > 8) return false;
            for (const auto &value : object.value("values").toArray()) if (!value.isString() || !values.remove(value.toString())) return false;
            return true;
        } else if (type == "stack" || type == "row") {
            for (const auto &child : o.value("children").toArray()) if (declared(child.toObject())) return true;
        }
        return false;
    };
    if (!declared(serialized)) { fail(tr("The action is not declared in the displayed panel.")); return; }
    Invocation i{package, id, "panel", m_panel.value("sessionId").toString(), m_panel.value("messageId").toString(), action, m_epoch, m_panelGeneration, m_clock.elapsed() + 3000};
    invoke(i, object);
}
void ExtensionHost::invoke(const Invocation &i, const QJsonObject &args)
{
    if (actionBusy(i.package, i.id, i.action)) return;
    if (!m_transport || !m_transport->authenticated()) { fail(tr("Extension actions require an authenticated DSH connection.")); return; }
    int running = 0;
    for (const auto &other : m_inflight) if (other.package == i.package) ++running;
    if (running >= 4) { fail(tr("This extension already has four actions in progress.")); return; }
    QJsonObject body{{"v", 1}, {"pkg", i.package}, {"id", i.id}, {"surface", i.surface}, {"scope", scope(i.sessionId, i.messageId)},
                     {"locale", QLocale().bcp47Name()}, {"userGesture", true}};
    if (i.surface == "panel") { body.insert("action", i.action); body.insert("value", args); }
    if (!m_connection.isEmpty()) body.insert("stream", m_connection);
    const auto key = invocationKey(i) + QChar(0x1f) + QString::number(++m_serial);
    m_inflight.insert(key, i);
    m_expiry.start();
    touch();
    m_transport->json("POST", QUrl("/dsh-go/v1/invoke"), body, this, [this, i, key](QJsonValue value, QString error) {
        if (i.epoch != m_epoch || !m_inflight.contains(key)) return;
        m_inflight.remove(key);
        if (!enabled(i.package) || (i.surface == "panel" && i.panelGeneration != m_panelGeneration)) { touch(); return; }
        const auto unconfirmed = [this, &i](const QString &diagnostic) {
            if (i.surface == "panel") invalidatePanel();
            else fail(diagnostic);
        };
        if (!error.isEmpty()) {
            // These bridge rejections precede dispatch. A lost reply or a handler timeout does not prove rollback.
            const auto code = value.toObject().value("error").toObject().value("code").toString();
            const bool refused = code == "not-found" || code == "not-native" || code == "rate-limited" || code == "unsupported";
            if (i.surface == "panel" && refused)
                invalidatePanel(tr("Extension action refused: %1").arg(error));
            else unconfirmed(refused ? tr("Extension action refused: %1").arg(error)
                                     : tr("Extension action was not confirmed: %1. Check the affected conversation or extension before retrying.").arg(error));
            return;
        }
        if (m_clock.elapsed() > i.deadline) { unconfirmed(tr("Extension response arrived too late; its result is unconfirmed. Check the affected conversation or extension before retrying.")); return; }
        const auto response = value.toObject();
        if (response.value("v").toInt() != 1 || !response.value("effects").isArray()) { unconfirmed(tr("The extension returned an invalid action response; its result is unconfirmed. Check the affected conversation or extension before retrying.")); return; }
        if (response.contains("pending")) {
            const auto pending = response.value("pending").toObject();
            const auto id = pending.value("id").toString();
            if (id.isEmpty() || id.size() > 64 || m_connection.isEmpty() || m_pending.size() >= 256) { unconfirmed(tr("The extension returned invalid deferred-action details; its result is unconfirmed. Check the affected conversation or extension before retrying.")); return; }
            auto waiting = i;
            waiting.deadline = m_clock.elapsed() + qBound(1000, pending.value("timeoutMs").toInt(30000), 60000);
            m_pending.insert(id, waiting);
            m_expiry.start();
            if (m_earlyCompletions.contains(id)) finishPending(id, m_earlyCompletions.take(id).second);
        }
        applyEffects(i, response.value("effects").toArray());
        const auto issues = issueText(response.value("issues").toArray());
        if (!issues.isEmpty()) fail(issues); else touch();
    });
}
void ExtensionHost::applyEffects(const Invocation &i, const QJsonArray &effects, bool deferred, bool staticAction)
{
    if (i.epoch != m_epoch || !enabled(i.package) || (!deferred && m_clock.elapsed() > i.deadline)) return;
    QStringList issues;
    const auto safe = KitDocument::allowedEffects(effects, &issues, deferred, staticAction);
    for (const auto &value : safe) {
        const auto e = value.toObject();
        const auto type = e.value("type").toString();
        if (type == "insert") {
            if (i.sessionId.isEmpty()) issues.append(tr("Insert requires a selected conversation."));
            else emit insertRequested(i.sessionId, e.value("text").toString());
        } else if (type == "copy") emit copyRequested(e.value("text").toString());
        else if (type == "toast") emit noticeRequested(e.value("text").toString());
        else if (type == "link") emit openExternalRequested(QUrl(e.value("url").toString()));
        else if (type == "command") issues.append(tr("Unsupported native slash command: %1").arg(e.value("name").toString()));
        else if (type == "open") {
            const auto page = e.value("page").toString();
            if (page.startsWith("panel:")) openPanel(i.package, page.mid(6), i.sessionId, i.messageId);
            else emit pageRequested(page);
        } else if (type == "patch" || type == "refresh") {
            const auto target = e.value("id").toString(i.surface == "panel" ? i.id : QString());
            if (target.isEmpty() || m_panelLoading || m_panel.contains("error") || m_panel.value("pkg").toString() != i.package ||
                m_panel.value("id").toString() != target || m_panel.value("sessionId").toString() != i.sessionId ||
                m_panel.value("messageId").toString() != i.messageId || (i.surface == "panel" && i.panelGeneration != m_panelGeneration)) continue;
            if (type == "refresh") refreshPanel();
            else {
                const auto data = KitDocument::mergePatch(m_panel.value("data"), e.value("data"));
                if (QJsonDocument(data.toObject()).toJson(QJsonDocument::Compact).size() > 32768) { issues.append(tr("Patched panel data exceeds 32 KiB.")); continue; }
                m_panel.insert("data", data);
                if (auto sub = m_subscriptions.find(panelSubscriptionKey()); sub != m_subscriptions.end()) sub->data = data;
                updatePanelRendering();
                touch();
            }
        }
    }
    if (!issues.isEmpty()) fail(issues.join('\n'));
}
QVariantMap ExtensionHost::panel() const
{
    auto result = m_panel.toVariantMap();
    // A refresh replaces the document only on receipt. Keep its confirmed content
    // readable, but not actionable, while the new generation is loading.
    if (m_panel.contains("view") && !m_panel.contains("error")) result.insert("rendered", m_rendered.value("root"));
    result.insert("issues", m_rendered.value("issues"));
    result.insert("canReload", canReloadPanel());
    return result;
}
void ExtensionHost::openPanel(const QString &package, const QString &id, const QString &sessionId, const QString &messageId)
{
    const auto item = contribution(package, "panels", id);
    if (item.isEmpty()) { fail(tr("The requested panel does not belong to an enabled extension.")); return; }
    if (sessionId.isEmpty() && KitDocument::desktopSlots("panels", item) == QStringList{QStringLiteral("sidebar")}) {
        fail(tr("Select a conversation before opening this session panel."));
        return;
    }
    closePanel();
    m_panel = {{"pkg", package}, {"id", id}, {"title", item.value("title")}, {"sessionId", sessionId}, {"messageId", messageId}};
    m_panelVisible = true;
    requestPanel();
}
QString ExtensionHost::panelSubscriptionKey() const
{
    return QStringLiteral("panel%1").arg(m_panelGeneration);
}

bool ExtensionHost::retirePanelGeneration()
{
    const auto key = panelSubscriptionKey();
    if (m_subscriptions.remove(key)) sendFrame({{"t", "unsub"}, {"sub", key}});
    ++m_panelGeneration;
    bool outstanding = false;
    for (auto it = m_pending.begin(); it != m_pending.end();) {
        if (it->surface != "panel") { ++it; continue; }
        outstanding = true;
        sendFrame({{"t", "cancel"}, {"pending", it.key()}});
        it = m_pending.erase(it);
    }
    for (auto it = m_inflight.begin(); it != m_inflight.end();) {
        if (it->surface != "panel") { ++it; continue; }
        outstanding = true;
        it = m_inflight.erase(it);
    }
    return outstanding;
}
void ExtensionHost::invalidatePanel(const QString &reason)
{
    const bool outstanding = retirePanelGeneration();
    const bool unknown = reason.isEmpty() || outstanding || m_panel.value("outcomeUnknown").toBool();
    m_panelLoading = false;
    m_panel.remove("viewToken");
    m_panel.insert("outcomeUnknown", unknown);
    m_panel.insert("error", unknown ? tr("扩展操作结果待确认。请在扩展面板中刷新并核对，再决定是否重试。") : reason);
    touch();
}

void ExtensionHost::closePanel()
{
    const bool outstanding = retirePanelGeneration();
    m_panelVisible = false;
    m_panelLoading = false;
    m_panel = {};
    m_rendered.clear();
    touch();
    if (outstanding) emit noticeRequested(tr("扩展操作结果待确认。请在扩展面板中刷新并核对，再决定是否重试。"));
}
bool ExtensionHost::canReloadPanel() const
{
    return m_panelVisible && !m_streamInterrupted &&
        !contribution(m_panel.value("pkg").toString(), "panels", m_panel.value("id").toString()).isEmpty();
}
void ExtensionHost::refreshPanel() { if (canReloadPanel()) requestPanel(); }
void ExtensionHost::requestPanel()
{
    if (!m_transport || !m_transport->authenticated() || m_streamInterrupted) {
        invalidatePanel(tr("Connect to DSH to open an extension panel."));
        return;
    }
    retirePanelGeneration();
    const auto generation = m_panelGeneration;
    const auto epoch = m_epoch;
    const auto pkg = m_panel.value("pkg").toString(), id = m_panel.value("id").toString();
    m_panelLoading = true;
    touch();
    m_transport->json("GET", endpoint("/dsh-go/v1/views/" + pkg + '/' + id, m_panel.value("sessionId").toString(), m_panel.value("messageId").toString()), {}, this,
        [this, generation, epoch, pkg, id](QJsonValue value, QString error) {
        if (epoch != m_epoch || generation != m_panelGeneration || !m_panelVisible || !enabled(pkg)) return;
        m_panelLoading = false;
        if (!error.isEmpty()) { invalidatePanel(tr("Extension panel failed: %1").arg(error)); return; }
        const auto response = value.toObject();
        if (response.value("v").toInt() != 1 || response.value("pkg").toString() != pkg || response.value("id").toString() != id || !response.value("view").isObject()) {
            invalidatePanel(tr("Invalid extension panel response. Please reload the panel.")); return;
        }
        if (QJsonDocument(QJsonObject{{"data", response.value("data")}}).toJson(QJsonDocument::Compact).size() > 32780) {
            invalidatePanel(tr("Panel data exceeds 32 KiB.")); return;
        }
        m_panel.remove("error");
        m_panel.remove("outcomeUnknown");
        // Local presentation identity: shared by data patches, never by a new view request.
        m_panel.insert("readingScope", QString::number(generation));
        m_panel.insert("view", response.value("view"));
        m_panel.insert("data", response.value("data"));
        m_panel.insert("rev", response.value("rev"));
        m_panel.insert("live", response.value("live"));
        m_panel.insert("serverIssues", issueText(response.value("issues").toArray()));
        updatePanelRendering();
        reconcileSubscriptions();
        touch();
    });
}
void ExtensionHost::updatePanelRendering()
{
    m_rendered = KitDocument::render(m_panel.value("view").toObject(), m_panel.value("data"));
    m_panel.insert("viewToken", QString::number(++m_serial)); // Local UI identity, not part of the bridge protocol.
}
QString ExtensionHost::watchPanelData(const QString &package, const QString &id,
                                     const QString &sessionId, const QString &messageId)
{
    if (!KitDocument::validPackage(package) || !KitDocument::validId(id) || m_panelDataWatches.size() >= 64) return {};
    const auto token = QStringLiteral("observer") + QString::number(++m_serial);
    PanelDataWatch watch;
    watch.target = {package, id, sessionId, messageId, {}, {}, Subscription::PanelObserver, token};
    m_panelDataWatches.insert(token, std::move(watch));
    reconcileSubscriptions();
    return token;
}
QVariantMap ExtensionHost::panelData(const QString &token) const
{
    const auto watch = m_panelDataWatches.constFind(token);
    if (watch == m_panelDataWatches.cend() || !watch->live || !m_streamReady || m_streamInterrupted
        || watch->catalogGeneration != m_catalogGeneration || !m_transport || !m_transport->authenticated()
        || contribution(watch->target.package, "panels", watch->target.id).isEmpty()) return {};
    const auto sub = m_subscriptions.constFind(watch->key);
    return sub != m_subscriptions.cend() ? sub->data.toObject().toVariantMap() : QVariantMap{};
}
void ExtensionHost::unwatchPanelData(const QString &token)
{
    m_panelDataWatches.remove(token);
    reconcileSubscriptions();
}
void ExtensionHost::requestPanelData(const QString &token)
{
    auto &watch = m_panelDataWatches[token];
    watch.attempted = true;
    watch.live = false;
    const auto request = watch.request = ++m_serial;
    // Fresh wire identity also rejects late frames from an earlier catalog/read.
    const auto key = watch.key = QStringLiteral("data") + QString::number(request);
    const auto target = watch.target;
    const auto generation = watch.catalogGeneration;
    const auto epoch = m_epoch;
    m_transport->json("GET", endpoint("/dsh-go/v1/views/" + target.package + '/' + target.id,
                                     target.sessionId, target.messageId), {}, this,
        [this, token, key, target, generation, epoch, request](QJsonValue value, QString error) {
        auto found = m_panelDataWatches.find(token);
        if (found == m_panelDataWatches.end() || found->request != request || epoch != m_epoch
            || generation != m_catalogGeneration || found->catalogGeneration != generation
            || contribution(target.package, "panels", target.id).isEmpty()) return;
        const auto response = value.toObject();
        if (!error.isEmpty() || response.value("v").toInt() != 1 || response.value("pkg").toString() != target.package
            || response.value("id").toString() != target.id || !response.value("view").isObject()
            || !response.value("live").toBool() || !response.value("data").isObject()
            || QJsonDocument(QJsonObject{{"data", response.value("data")}}).toJson(QJsonDocument::Compact).size() > 32780) {
            touch();
            return;
        }
        // A view read is passive and refreshes the provider's credential identity.
        // Require a subsequent full live baseline; the view cannot execute actions.
        m_subscriptions.insert(key, target);
        sendSubscription(key);
        touch();
    });
}

QString ExtensionHost::watchSlot(const QString &slot, const QString &sessionId, const QString &messageId)
{
    const auto token = QString::number(++m_serial);
    m_watches.insert(token, {{"slot", slot}, {"sessionId", sessionId}, {"messageId", messageId}});
    reconcileSubscriptions();
    return token;
}
void ExtensionHost::unwatchSlot(const QString &token) { m_watches.remove(token); reconcileSubscriptions(); }
void ExtensionHost::reconcileSubscriptions()
{
    QHash<QString, Subscription> wanted;
    if (m_panelVisible && !m_panelLoading && !m_panel.contains("error") && m_panel.value("live").toBool() && enabled(m_panel.value("pkg").toString()))
        wanted.insert(panelSubscriptionKey(), {m_panel.value("pkg").toString(), m_panel.value("id").toString(), m_panel.value("sessionId").toString(), m_panel.value("messageId").toString(), m_panel.value("rev").toString(), m_panel.value("data"), Subscription::Panel});
    for (auto it = m_panelDataWatches.begin(); it != m_panelDataWatches.end(); ++it) {
        auto &watch = it.value();
        if (watch.catalogGeneration != m_catalogGeneration) {
            watch.catalogGeneration = m_catalogGeneration;
            watch.attempted = watch.live = false;
            watch.request = 0;
            watch.key.clear();
        }
        const auto item = contribution(watch.target.package, "panels", watch.target.id);
        if (!m_transport || !m_transport->authenticated() || m_streamInterrupted
            || item.isEmpty() || !item.value("live").toBool()) {
            watch.attempted = watch.live = false;
            watch.request = 0;
            watch.key.clear();
            continue;
        }
        if (wanted.size() >= 64) continue;
        const auto sub = m_subscriptions.constFind(watch.key);
        if (sub != m_subscriptions.cend()) wanted.insert(watch.key, sub.value());
        else if (!watch.attempted) requestPanelData(it.key());
    }
    QSet<QString> identities;
    QSet<QString> noteSessions;
    const auto ordinary = frozenSlotPolicy().value("ordinary").toObject();
    for (const auto &watch : m_watches) {
        const auto slot = watch.value("slot").toString(), session = watch.value("sessionId").toString();
        const bool note = slot == ordinary.value(turnNoteSurface).toString();
        if (note) {
            if (session.isEmpty() || noteSessions.contains(session)) continue;
            noteSessions.insert(session);
        } else if (slot != ordinary.value("composer.strip").toString()) continue;
        const auto surface = note ? turnNoteSurface : QStringLiteral("composer.strip");
        int noteFeeds = 0;
        for (const auto &p : m_plugins) {
            const auto plugin = p.toObject();
            const auto package = plugin.value("pkg").toString();
            if (!enabled(package)) continue;
            for (const auto &value : plugin.value("contributes").toObject().value(surface).toArray()) {
                const auto c = value.toObject();
                if (!c.value("ready").toBool() || (!note && !c.value("live").toBool()) ||
                    !c.value("requires").toArray().isEmpty() || !KitDocument::validId(c.value("id").toString())) continue;
                Subscription sub{package, c.value("id").toString(), session, note ? QString{} : watch.value("messageId").toString(),
                                 {}, {}, note ? Subscription::TurnNote : Subscription::Strip};
                const auto identity = subIdentity(sub.package, sub.id, sub.sessionId, sub.messageId);
                if (identities.contains(identity) || wanted.size() >= 32 || (note && noteFeeds >= 8)) continue;
                if (note) ++noteFeeds;
                identities.insert(identity);
                QString key;
                for (auto it = m_subscriptions.begin(); it != m_subscriptions.end(); ++it)
                    if (it->kind == sub.kind && subIdentity(it->package, it->id, it->sessionId, it->messageId) == identity) { key = it.key(); sub = it.value(); break; }
                if (key.isEmpty()) key = (note ? QStringLiteral("note") : QStringLiteral("strip")) + QString::number(++m_serial);
                wanted.insert(key, sub);
            }
        }
    }
    for (auto it = m_subscriptions.begin(); it != m_subscriptions.end(); ++it)
        if (!wanted.contains(it.key())) sendFrame({{"t", "unsub"}, {"sub", it.key()}});
    const auto old = m_subscriptions;
    m_subscriptions = wanted;
    for (auto it = wanted.begin(); it != wanted.end(); ++it)
        if (!old.contains(it.key())) sendSubscription(it.key());
}
void ExtensionHost::connectStream()
{
    if (!m_transport || !m_transport->authenticated() || m_enabled.isEmpty() || m_socket.state() != QAbstractSocket::UnconnectedState) return;
    m_transport->openSocket(m_socket, QStringLiteral("/dsh-go/v1/stream"));
}
void ExtensionHost::sendFrame(const QJsonObject &frame)
{
    if (m_socket.state() == QAbstractSocket::ConnectedState) m_socket.sendTextMessage(QString::fromUtf8(QJsonDocument(frame).toJson(QJsonDocument::Compact)));
}
void ExtensionHost::sendSubscription(const QString &key)
{
    if (!m_streamReady || !m_subscriptions.contains(key)) return;
    const auto &sub = m_subscriptions[key];
    QJsonObject frame{{"t", "sub"}, {"sub", key}, {"pkg", sub.package}, {"id", sub.id}, {"scope", scope(sub.sessionId, sub.messageId)}};
    if (!sub.revision.isEmpty()) frame.insert("rev", sub.revision);
    sendFrame(frame);
}
void ExtensionHost::streamMessage(const QString &text)
{
    m_lastFrame = m_clock.elapsed();
    if (text.toUtf8().size() > 49152) { fail(tr("Oversized extension stream frame rejected.")); m_socket.close(); return; }
    const auto document = QJsonDocument::fromJson(text.toUtf8());
    if (!document.isObject()) { fail(tr("Malformed extension stream frame.")); return; }
    const auto frame = document.object();
    const auto type = frame.value("t").toString();
    if (type == "welcome") {
        if (frame.value("v").toInt() != 1) { fail(tr("Unsupported extension stream version.")); m_socket.close(); return; }
        m_connection = frame.value("conn").toString();
        m_streamReady = true;
        if (m_streamInterrupted) { m_streamInterrupted = false; refresh(); }
        m_backoff = 0;
        const int interval = qBound(1, frame.value("hb").toInt(25), 30);
        m_heartbeat.start(interval * 1000);
        for (auto it = m_subscriptions.begin(); it != m_subscriptions.end(); ++it) sendSubscription(it.key());
    } else if (type == "changed") {
        invalidateCatalog(tr("扩展已更改。请刷新面板。"));
        m_refreshDebounce.start();
    }
    else if (type == "error") fail(tr("Extension stream: %1").arg(frame.value("message").toString(frame.value("code").toString())));
    else if (type == "done" || type == "void") {
        const auto id = frame.value("pending").toString();
        if (m_pending.contains(id)) finishPending(id, frame);
        else if (!id.isEmpty() && m_earlyCompletions.size() < 64) { m_earlyCompletions.insert(id, {m_clock.elapsed() + 5000, frame}); m_expiry.start(); }
    } else {
        const auto key = frame.value("sub").toString();
        if (!m_subscriptions.contains(key)) return;
        auto &sub = m_subscriptions[key];
        if (!enabled(sub.package)) return;
        auto observer = m_panelDataWatches.find(sub.observerToken);
        if (!sub.observerToken.isEmpty() && (observer == m_panelDataWatches.end()
            || observer->key != key || observer->catalogGeneration != m_catalogGeneration)) return;
        QJsonValue next;
        if (type == "data") next = frame.value("data");
        else if (type == "patch") {
            if (sub.revision != frame.value("base").toString()
                || (!sub.observerToken.isEmpty() && !observer->live)) {
                if (!sub.observerToken.isEmpty()) { observer->live = false; sub.revision.clear(); touch(); }
                if (sub.kind == Subscription::TurnNote || sub.kind == Subscription::Strip) { sub.data = {}; sub.revision.clear(); touch(); }
                sendSubscription(key);
                return;
            }
            next = KitDocument::mergePatch(sub.data, frame.value("merge"));
        } else if (type == "stale") {
            if (!sub.observerToken.isEmpty()) {
                observer->attempted = observer->live = false;
                observer->request = 0;
                observer->key.clear();
                reconcileSubscriptions();
                touch();
            } else if (sub.kind == Subscription::Panel) refreshPanel();
            else if (sub.kind == Subscription::TurnNote || sub.kind == Subscription::Strip) { sub.data = {}; sub.revision.clear(); sendSubscription(key); touch(); }
            return;
        }
        else if (type == "end") {
            const QString reason = tr("Extension data stopped: %1").arg(frame.value("reason").toString());
            if (!sub.observerToken.isEmpty()) observer->live = false;
            if (sub.kind == Subscription::Panel) invalidatePanel(reason);
            else { m_subscriptions.remove(key); fail(reason); }
            return;
        }
        else return;
        if (QJsonDocument(QJsonObject{{"data", next}}).toJson(QJsonDocument::Compact).size() > 32780) {
            if (!sub.observerToken.isEmpty()) observer->live = false;
            if (sub.kind == Subscription::TurnNote || sub.kind == Subscription::Strip) { sub.data = {}; sub.revision.clear(); }
            fail(tr("Extension live data exceeds 32 KiB."));
            return;
        }
        sub.data = next;
        sub.revision = frame.value("rev").toString();
        if (!sub.observerToken.isEmpty()) observer->live = true;
        if (sub.kind == Subscription::Panel) { m_panel.insert("data", sub.data); m_panel.insert("rev", sub.revision); updatePanelRendering(); }
        touch();
    }
}
void ExtensionHost::finishPending(const QString &id, const QJsonObject &message)
{
    if (!m_pending.contains(id)) return;
    const auto i = m_pending.take(id);
    if (i.epoch != m_epoch || !enabled(i.package) || (i.surface == "panel" && i.panelGeneration != m_panelGeneration)) { touch(); return; }
    if (message.value("t") == "done" && m_clock.elapsed() <= i.deadline) applyEffects(i, message.value("effects").toArray(), true);
    else if (i.surface == "panel") invalidatePanel();
    else fail(tr("Extension action completion is unconfirmed: %1. Check the affected conversation or extension before retrying.").arg(message.value("reason").toString()));
    touch();
}
QString ExtensionHost::imageSource(const QString &package, const QString &source)
{
    if (!enabled(package)) return {};
    const auto key = package + '/' + source;
    if (m_images.contains(key)) return m_images.value(key);
    if (m_images.size() >= 128 || m_imageBytes >= 8 * 1048576) { fail(tr("Extension image cache limit reached.")); return {}; }
    m_images.insert(key, {});
    if (source.startsWith("data:")) {
        QString error;
        const auto image = KitDocument::inlineImage(source, &error);
        m_imageBytes += image.size();
        m_images.insert(key, image);
        if (!error.isEmpty()) fail(error);
        return image;
    }
    if (!KitDocument::validPackage(package) || !KitDocument::validAsset(source) || !m_transport || !m_transport->authenticated()) return {};
    const auto epoch = m_epoch;
    m_transport->asset(QUrl("/dsh-go/v1/assets/" + package + '/' + source.mid(6)), this, [this, epoch, package, key](QByteArray bytes, QString error) {
        if (epoch != m_epoch || !enabled(package)) return;
        QString image;
        if (error.isEmpty()) image = KitDocument::rasterDataUrl(bytes, &error);
        if (m_imageBytes + image.size() > 8 * 1048576) { error = tr("Image cache exceeds 8 MiB"); image.clear(); }
        m_imageBytes += image.size();
        m_images.insert(key, image);
        if (!error.isEmpty()) fail(tr("Extension image rejected: %1").arg(error)); else touch();
    });
    return {};
}
void ExtensionHost::setMascotDirectory(const QString &directory)
{
    const auto url = QUrl(directory);
    const auto path = url.isLocalFile() ? url.toLocalFile() : directory;
    if (!QDir::isAbsolutePath(path)) { m_mascotError = tr("Choose an absolute local pack directory."); emit mascotChanged(); return; }
    m_packDirectory = QDir::cleanPath(path);
    m_settings->setValue("extensions/mascotDirectory", m_packDirectory);
    reloadMascots();
}
void ExtensionHost::reloadMascots() { updateMascot(); }
void ExtensionHost::selectMascot(const QString &id)
{
    m_selectedPack = id;
    m_settings->setValue("extensions/mascot", id);
    m_settings->setValue("extensions/mascotDirectory", m_packDirectory);
    m_settings->setValue("extensions/mascotEnabled", m_mascotEnabled);
    if (m_mascotEnabled) updateMascot(); else emit mascotChanged();
}
void ExtensionHost::setDarkTheme(bool dark)
{
    if (m_dark == dark) return;
    m_dark = dark;
    if (m_mascotEnabled) updateMascot(); else emit mascotChanged();
}
void ExtensionHost::setMascotEnabled(bool enabled)
{
    if (m_mascotEnabled == enabled) return;
    m_mascotEnabled = enabled;
    m_settings->setValue("extensions/mascotEnabled", enabled);
    if (enabled) updateMascot();
    else {
        m_mascotSource.clear();
        m_mascotCredit.clear();
        m_mascotArtwork.clear();
        emit mascotChanged();
    }
}
QString ExtensionHost::mascotShortCredit() const
{
    if (m_mascotArtwork.isEmpty()) return {};
    const auto alias = m_mascotArtwork.constFind(QStringLiteral("shortCredit"));
    if (alias != m_mascotArtwork.cend()) return alias->toString();
    return QStringLiteral("%1 · %2\n%3").arg(m_mascotArtwork.value("name").toString().simplified(),
        m_mascotArtwork.value("author").toString().simplified(), m_mascotArtwork.value("license").toString().simplified());
}

void ExtensionHost::updateMascot()
{
    QStringList issues;
    m_packs = MascotPacks::discover(m_packDirectory, &issues);
    if (!m_settings->contains("extensions/mascot")) {
        m_selectedPack.clear();
        const QDir installed(installedMascotRoot());
        if (QDir(m_packDirectory) == installed) {
            const auto expected = QDir::cleanPath(installed.canonicalPath() + '/' + sparkyId);
            for (const auto &candidate : std::as_const(m_packs)) {
                const auto pack = candidate.toMap();
                if (pack.value("id").toString() == sparkyId && pack.value("directory").toString() == expected) {
                    m_selectedPack = sparkyId;
                    break;
                }
            }
        }
        m_mascotEnabled = m_settings->value("extensions/mascotEnabled", !m_selectedPack.isEmpty()).toBool();
    }
    m_mascotError = issues.join('\n');
    m_mascotSource.clear();
    m_mascotCredit.clear();
    m_mascotArtwork.clear();
    if (m_mascotEnabled && !m_selectedPack.isEmpty()) {
        bool found = false;
        for (const auto &value : m_packs) {
            const auto pack = value.toMap();
            if (pack.value("id").toString() != m_selectedPack) continue;
            found = true;
            QString error;
            m_mascotSource = MascotPacks::image(pack, m_dark, &error, &m_mascotArtwork);
            if (!m_mascotSource.isEmpty()) m_mascotCredit = MascotPacks::credit(pack, m_dark);
            if (!error.isEmpty()) m_mascotError = error;
            break;
        }
        if (!found) m_mascotError = tr("The selected mascot pack is unavailable. Choose another pack or Off.");
    }
    emit mascotChanged();
}
void ExtensionHost::setWebExtensionsEnabled(bool enabled)
{
    if (m_webEnabled == enabled) return;
    m_webEnabled = enabled;
    m_settings->setValue("extensions/webEnabled", enabled);
    emit preferencesChanged();
}
void ExtensionHost::setWebExtensionUrl(const QUrl &url)
{
    if (!url.isEmpty() && (!url.isValid() || url.scheme() != "https" || url.host().isEmpty() || !url.userInfo().isEmpty())) {
        fail(tr("Web extension URL must be a credential-free HTTPS address.")); return;
    }
    m_webUrl = url;
    m_settings->setValue("extensions/webUrl", url);
    emit preferencesChanged();
}
void ExtensionHost::openWebExtensions()
{
    if (!m_webEnabled || m_webUrl.isEmpty()) { fail(tr("Enable Web extensions and enter an HTTPS URL in extension settings first.")); return; }
    if (m_webUrl.scheme() != "https" || m_webUrl.host().isEmpty() || !m_webUrl.userInfo().isEmpty()) { fail(tr("The saved Web extension URL is invalid.")); return; }
    emit openExternalRequested(m_webUrl);
}
void ExtensionHost::openWebExtensionAddress(const QString &address)
{
    const QUrl url(address, QUrl::StrictMode);
    if (address.isEmpty() || !url.isValid() || url.scheme() != "https" || url.host().isEmpty() || !url.userInfo().isEmpty()) {
        fail(tr("Web extension URL must be a credential-free HTTPS address."));
        return;
    }
    setWebExtensionUrl(url);
    openWebExtensions();
}
