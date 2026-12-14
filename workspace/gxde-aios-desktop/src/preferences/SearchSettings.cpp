#include "SearchSettings.h"
#include "AccountExportTarget.h"
#include "net/DshTransport.h"
#include "platform/DesktopServices.h"
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QQuickItem>
#include <QQuickWindow>
#include <QRegularExpression>
#include <QUuid>

namespace {
// Do not mutate DEEPSEEK_API_KEY or administrator-selected names. Both
// search providers ship with the same default as the model adapter.
const QString Prefix = QStringLiteral("GXDE_SEARCH_");
const QRegularExpression SearchRef(QStringLiteral("\\AGXDE_SEARCH_[0-9A-F]{32}\\z"));

bool references(const QJsonValue &node, const QString &ref) {
    if (node.isArray()) {
        for (const auto &item : node.toArray()) if (references(item, ref)) return true;
    } else if (node.isObject()) {
        const auto object = node.toObject();
        for (auto it = object.begin(); it != object.end(); ++it)
            if (references(it.value(), ref)) return true;
    } else if (node.isString()) return node.toString() == ref;
    return false;
}
}

bool SearchSettings::State::matches(const State &other) const {
    return provider == other.provider && webRevision == other.webRevision && revision == other.revision
        && ref == other.ref && dedicated == other.dedicated && configured == other.configured
        && writable == other.writable && canSwitch == other.canSwitch;
}

QString SearchSettings::providerLabel() const {
    if (m_state.provider.isEmpty()) return {};
    return m_state.provider == "deepseek-official" ? tr("DeepSeek 消息搜索") : tr("DeepSeek 搜索与抓取 API");
}

QString SearchSettings::switchLabel() const {
    if (!m_state.canSwitch) return {};
    return m_state.provider == "deepseek-official" ? tr("改用 DeepSeek 搜索 API") : tr("改用 DeepSeek 消息搜索");
}

void SearchSettings::setTransport(DshTransport *transport) {
    if (m_transport == transport) return;
    if (m_transport) disconnect(m_transport, nullptr, this, nullptr);
    m_transport = transport;
    connect(transport, &DshTransport::connectionRequested, this, &SearchSettings::reset);
    connect(transport, &DshTransport::hostReset, this, &SearchSettings::reset);
    connect(transport, &DshTransport::authReady, this, [this] { if (m_open) open(); });
    connect(transport, &QObject::destroyed, this, &SearchSettings::reset);
    if (m_open) open();
}

void SearchSettings::reset() {
    m_request.reset();
    emit clearInput();
    finish({}, tr("请连接 DSH 后读取搜索授权。"));
}

void SearchSettings::close() {
    m_open = false;
    reset();
}

void SearchSettings::request() {
    m_request = std::make_unique<QObject>();
    m_busy = true;
    m_status = tr("正在核对宿主搜索设置…");
    emit clearInput();
    emit changed();
}

void SearchSettings::open() {
    m_open = true;
    if (!m_transport || !m_transport->authenticated()) { reset(); return; }
    m_state = {};
    request();
    read([this](State state) { finish(state); });
}

void SearchSettings::finish(State state, const QString &message) {
    m_busy = false;
    m_state = std::move(state);
    if (!message.isEmpty()) m_status = message;
    else if (!writable()) m_status = tr("当前授权由宿主或环境管理，不可在此修改。");
    else if (!dedicated()) m_status = tr("当前使用宿主原有引用。启用独立授权后，搜索不再使用该引用，原凭据不变。");
    else m_status = configured() ? tr("搜索密钥已保存") : tr("尚未保存搜索密钥");
    emit changed();
}

void SearchSettings::uncertain() {
    finish({}, tr("未能确认宿主状态。请重新读取搜索授权，不会自动重发。"));
}

void SearchSettings::read(Next next, const QString &newRef) {
    if (!m_request) return;
    m_transport->rpc("settings/describe", {}, m_request.get(),
        [this, newRef, next = std::move(next)](QJsonValue result, QString error) {
        const auto description = result.toObject();
        const auto sections = description.value("namespaces").toArray();
        if (!error.isEmpty() || sections.isEmpty()) { uncertain(); return; }
        const auto section = [&sections](const QString &name) {
            QJsonObject found;
            for (const auto &row : sections) {
                const auto item = row.toObject();
                if (item.value("ns") != name) continue;
                if (!found.isEmpty()) return QJsonObject{};
                found = item;
            }
            return found;
        };
        const auto web = section("web");
        State state;
        state.provider = web.value("value").toObject().value("searchProvider").toString();
        if (state.provider == "deepseek-official") state.ns = "web-search-deepseek";
        else if (state.provider == "deepseek-search-api") state.ns = "web-deepseek-api";
        else { finish({}, tr("当前宿主未选用支持独立授权的 DSH 搜索服务。")); return; }
        const auto service = section(state.ns);
        const auto alternative = section(state.provider == "deepseek-official" ? "web-deepseek-api" : "web-search-deepseek");
        state.canSwitch = description.value("writable").toBool() && web.value("applies") == "live"
            && alternative.value("applies") == "live" && alternative.value("revision").toInteger(-1) >= 0;
        const auto config = service.value("value").toObject();
        state.webRevision = web.value("revision").toInteger(-1);
        state.revision = service.value("revision").toInteger(-1);
        state.ref = config.value("apiKeyEnv").toString();
        if (state.webRevision < 0 || state.revision < 0 || state.ref.isEmpty()
            || service.value("applies") != "live" || !service.value("secrets").isArray()) {
            finish({}, tr("宿主没有提供可核对的搜索设置。")); return;
        }
        // A literal configured by the administrator takes precedence over any reference.
        if (config.contains("apiKey")) { finish({}); return; }
        for (const auto &secret : service.value("secrets").toArray()) {
            if (secret.toObject().value("set").toBool(true)) {
                finish({}, tr("宿主已配置直接密钥，不能用独立引用覆盖。")); return;
            }
        }
        if (!newRef.isEmpty()) {
            for (const auto &entry : sections) {
                if (references(entry.toObject().value("value"), newRef)) {
                    finish(m_state, tr("此引用在目标宿主已被使用。未修改搜索设置。")); return;
                }
            }
        }
        state.dedicated = SearchRef.match(state.ref).hasMatch();
        if (state.dedicated) {
            for (const auto &entry : sections) {
                const auto row = entry.toObject();
                if (row.value("ns") != state.ns && references(row.value("value"), state.ref)) {
                    state.dedicated = false;
                    break;
                }
            }
        }
        if (!state.dedicated) {
            state.writable = description.value("writable").toBool();
            next(state);
            return;
        }
        m_transport->rpc("credentials/describe", {{"refs", QJsonArray{state.ref}}}, m_request.get(),
            [this, state, next = std::move(next)](QJsonValue data, QString error) mutable {
            const auto info = data.toObject().value(state.ref).toObject();
            if (!error.isEmpty() || !info.value("configured").isBool() || !info.value("writable").isBool()) {
                uncertain(); return;
            }
            state.configured = info.value("configured").toBool();
            const auto source = info.value("source").toString();
            state.writable = info.value("writable").toBool() && source != "env" && !source.endsWith("-env");
            next(state);
        });
    });
}

void SearchSettings::confirm(Next next) {
    read([this, next = std::move(next)](State current) {
        if (!m_state.matches(current)) {
            finish(current, tr("搜索服务或凭据状态已变化。已取消操作，请重新核对。"));
        } else next(current);
    });
}

void SearchSettings::switchProvider() {
    if (m_busy || !m_state.canSwitch) return;
    request();
    confirm([this](State before) {
        const QString target = before.provider == "deepseek-official" ? "deepseek-search-api" : "deepseek-official";
        const QJsonObject args{{"ns", "web"}, {"expectedRevision", before.webRevision},
                               {"patch", QJsonObject{{"searchProvider", target}}}};
        m_transport->rpcWithDetails("settings/update", args, m_request.get(),
            [this, target, revision = before.webRevision](QJsonValue value, QString error, const QVariantMap &) {
                const auto view = value.toObject();
                const auto updated = view.value("revision").toInteger(-1);
                if (!error.isEmpty() || view.value("ns") != "web" || updated <= revision
                    || view.value("value").toObject().value("searchProvider") != target) {
                    uncertain(); return;
                }
                read([this, target, updated](State after) {
                    if (after.provider != target || after.webRevision != updated) { uncertain(); return; }
                    finish(after);
                });
            }, DshTransport::RpcDelivery::SinglePass);
    });
}

void SearchSettings::isolate() {
    if (!writable() || dedicated()) return;
    request();
    bindReference(Prefix + QUuid::createUuid().toString(QUuid::Id128).toUpper());
}

void SearchSettings::bindReference(const QString &ref) {
    // Never import authority by attaching an existing target-side credential.
    m_transport->rpc("credentials/describe", {{"refs", QJsonArray{ref}}}, m_request.get(),
        [this, ref](QJsonValue result, QString error) {
        const auto info = result.toObject().value(ref).toObject();
        if (!error.isEmpty() || !info.value("configured").isBool() || !info.value("writable").toBool()) {
            uncertain(); return;
        }
        if (info.value("configured").toBool()) {
            finish(m_state, tr("此引用在目标宿主已被使用。未修改搜索设置。")); return;
        }
        read([this, ref](State before) {
            if (!before.matches(m_state)) {
                finish(before, tr("搜索服务或凭据状态已变化。已取消操作，请重新核对。")); return;
            }
            const QJsonObject args{{"ns", before.ns}, {"expectedRevision", before.revision},
                                   {"patch", QJsonObject{{"apiKeyEnv", ref}}}};
            m_transport->rpcWithDetails("settings/update", args, m_request.get(),
                [this, before, ref](QJsonValue value, QString error, const QVariantMap &) {
                const auto view = value.toObject();
                if (!error.isEmpty() || view.value("ns") != before.ns || view.value("value").toObject().value("apiKeyEnv") != ref) {
                    uncertain(); return;
                }
                read([this, before, ref](State after) {
                    if (after.ref != ref || !after.dedicated || after.configured || after.provider != before.provider
                        || after.revision <= before.revision) { uncertain(); return; }
                    finish(after);
                });
            }, DshTransport::RpcDelivery::SinglePass);
        }, ref);
    });
}

void SearchSettings::save(const QString &key) {
    if (key.trimmed().isEmpty() || key.size() > 16384 || key.contains('\r') || key.contains('\n')) return;
    writeCredential(key, false);
}

void SearchSettings::remove() {
    if (configured()) writeCredential({}, true);
}

void SearchSettings::writeCredential(const QString &key, bool removing) {
    if (!dedicated() || !writable()) return;
    const auto commit = [this, removing, key](State before) {
        QJsonObject args{{"ref", before.ref}};
        if (!removing) args.insert("value", key);
        m_transport->rpcWithDetails(removing ? "credentials/unset" : "credentials/set", args, m_request.get(),
            [this, before, removing](QJsonValue, QString error, const QVariantMap &) mutable {
            if (!error.isEmpty()) { uncertain(); return; }
            before.configured = !removing;
            read([this, before, removing](State after) {
                if (!before.matches(after)) { uncertain(); return; }
                finish(after, removing ? tr("搜索密钥已移除") : tr("搜索密钥已保存"));
            });
        }, DshTransport::RpcDelivery::SinglePass);
    };
    request();
    confirm(commit);
}

QJsonArray SearchSettings::portable(const QString &ref) const {
    return {QJsonObject{{"id", "web"}, {"config", QJsonObject{{"searchProvider", m_state.provider}}}},
            QJsonObject{{"id", m_state.ns}, {"config", QJsonObject{{"apiKeyEnv", ref}}}}};
}

void SearchSettings::importConfiguration(QQuickItem *opener) {
    if (!writable() || dedicated() || !opener || !opener->isVisible() || !opener->window()) return;
    const QPointer<QQuickItem> view(opener);
    const QPointer<QQuickWindow> window(opener->window());
    request();
    if (!m_request || !window || !window->isVisible()) return;
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::ImportSearchConfiguration, {}, m_request.get(),
        [this, view, window](const QList<QUrl> &urls) {
        if (!view || !view->isVisible() || !window || !window->isVisible() || urls.isEmpty()) {
            finish(m_state, tr("已取消导入。")); return;
        }
        const auto url = urls.size() == 1 ? urls.first() : QUrl{};
        QFile file(url.toLocalFile());
        const QFileInfo info(file);
        if (url.isLocalFile() && url.host().isEmpty() && info.isAbsolute() && !info.isSymLink()
            && info.isFile() && info.size() <= 2048 && file.open(QIODevice::ReadOnly)) {
            const auto data = file.read(2049);
            const auto patch = QJsonDocument::fromJson(data).array();
            const auto ref = patch.at(1).toObject().value("config").toObject().value("apiKeyEnv").toString();
            // Cordis startup overlays replace the whole section. Merge only the
            // approved reference through settings/update to retain local URLs.
            if (data.size() <= 2048 && SearchRef.match(ref).hasMatch() && patch == portable(ref)) {
                bindReference(ref); return;
            }
        }
        finish(m_state, tr("请选择同一搜索服务导出的无密设置文件。"));
    });
}

void SearchSettings::exportConfiguration(QQuickItem *opener) {
    if (!dedicated() || m_busy || !opener || !opener->isVisible() || !opener->window()) return;
    const QPointer<QQuickItem> view(opener);
    const QPointer<QQuickWindow> window(opener->window());
    request();
    const auto active = [view, window] { return view && view->isVisible() && window && window->isVisible(); };
    if (!m_request || !active()) { finish(m_state, tr("已取消导出。")); return; }
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::ExportSearchConfiguration, {}, m_request.get(),
        [this, active](const QList<QUrl> &urls) {
        if (!active() || urls.isEmpty()) { finish(m_state, tr("已取消导出。")); return; }
        const auto target = urls.size() == 1 ? AccountExportTarget::select(urls.first()) : nullptr;
        if (!target) { finish(m_state, tr("请选择尚不存在的本机新文件。")); return; }
        confirm([this, target, active](State state) {
            const auto patch = portable(state.ref);
            const bool written = target->write(QJsonDocument(patch).toJson(QJsonDocument::Compact), active);
            finish(state, written ? tr("搜索设置已导出，目标宿主需单独授权。") : tr("未写入搜索设置。请检查导出位置。"));
        });
    });
}
