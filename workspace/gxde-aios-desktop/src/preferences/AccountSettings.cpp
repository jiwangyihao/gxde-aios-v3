#include "AccountSettings.h"
#include "net/DshTransport.h"

#include <QJsonArray>
#include <QRegularExpression>
#include <QSet>
#include <cmath>
#include <utility>

namespace {
const QUrl AccountsPath(QStringLiteral("/api/gxde/accounts?catalog=1&selection=1"));
constexpr int MaxAccounts = 64;
constexpr int MaxModels = 64;
constexpr qint64 MaxSafeInteger = 9007199254740991LL;

bool revision(const QJsonValue &value, qint64 &result) {
    if (!value.isDouble()) return false;
    const double number = value.toDouble();
    if (!std::isfinite(number) || number < 0 || number > MaxSafeInteger || std::floor(number) != number) return false;
    result = qint64(number);
    return true;
}

bool boundedText(const QJsonValue &value, int limit) {
    if (!value.isString()) return false;
    const auto text = value.toString();
    return !text.isEmpty() && text.size() <= limit && text == text.trimmed();
}

bool modelIds(const QJsonValue &value, QStringList &models) {
    if (!value.isArray()) return false;
    const auto array = value.toArray();
    if (array.isEmpty() || array.size() > MaxModels) return false;
    QSet<QString> seen;
    models.reserve(array.size());
    for (const auto &item : array) {
        if (!boundedText(item, 256)) return false;
        const auto id = item.toString();
        if (seen.contains(id)) return false;
        for (const auto c : id) if (c.unicode() < 0x20 || c.unicode() == 0x7f) return false;
        seen.insert(id);
        models.append(id);
    }
    return true;
}

bool validEndpoint(const QString &text) {
    const QUrl url(text, QUrl::StrictMode);
    return !text.isEmpty() && text.size() <= 2048 && url.isValid() && !url.isRelative() && !url.host().isEmpty()
        && !url.authority(QUrl::FullyEncoded).contains('@') && !url.hasQuery() && !url.hasFragment()
        && (url.scheme() == "https" || (url.scheme() == "http" && DshTransport::isLoopback(url)));
}

QUrl endpointIdentity(const QString &text) {
    auto url = QUrl(text, QUrl::StrictMode).adjusted(QUrl::NormalizePathSegments);
    if ((url.scheme() == "https" && url.port() == 443) || (url.scheme() == "http" && url.port() == 80)) url.setPort(-1);
    if (url.path().isEmpty()) url.setPath(QStringLiteral("/"));
    return url;
}
}

AccountSettings::AccountSettings(QObject *parent) : QObject(parent), m_status(tr("请打开模型账号设置。")) {}
AccountSettings::~AccountSettings() {
    ++m_generation;
    m_request.reset();
}

void AccountSettings::setTransport(DshTransport *transport) {
    if (m_transport == transport) return;
    if (m_transport) disconnect(m_transport, nullptr, this, nullptr);
    m_transport = transport;
    resetHost();
    if (!transport) return;
    connect(transport, &DshTransport::connectionRequested, this, &AccountSettings::resetHost);
    connect(transport, &DshTransport::hostReset, this, &AccountSettings::resetHost);
    connect(transport, &DshTransport::authReady, this, [this] { if (m_open) reload(); });
    connect(transport, &QObject::destroyed, this, [this] { m_transport = nullptr; resetHost(); });
    if (m_open && transport->authenticated()) reload();
}

bool AccountSettings::current(quint64 generation) const {
    return m_open && m_transport && m_transport->authenticated() && m_request && generation == m_generation;
}

bool AccountSettings::ready() const {
    return m_open && m_available && !m_busy && m_transport && m_transport->authenticated();
}

QString AccountSettings::snapshotToken() const {
    return m_available ? QString::number(m_generation) : QString();
}

const AccountSettings::Account *AccountSettings::find(const Snapshot &snapshot, const QString &id) {
    for (const auto &account : snapshot.accounts) if (account.id == id) return &account;
    return nullptr;
}

QVariantMap AccountSettings::row(const Account &account, const QString &activeId) {
    return {{"id", account.id}, {"name", account.name}, {"baseURL", account.baseURL}, {"model", account.model},
            {"configured", account.configured}, {"label", account.name + (account.id == activeId ? tr(" · 默认") : QString())}};
}

QVariantMap AccountSettings::selectedAccount() const {
    const auto *account = find(m_snapshot, m_selectedId);
    return account ? row(*account, m_snapshot.activeId) : QVariantMap{};
}

QString AccountSettings::activeName() const {
    const auto *account = find(m_snapshot, m_snapshot.activeId);
    return account ? account->name : QString();
}

QString AccountSettings::draftMode() const {
    switch (m_draft) {
    case Draft::Create: return QStringLiteral("create");
    case Draft::Edit: return QStringLiteral("edit");
    case Draft::Delete: return QStringLiteral("delete");
    case Draft::None: return {};
    }
    return {};
}

QVariantMap AccountSettings::draftAccount() const {
    const auto *account = find(m_draftSnapshot, m_draftId);
    if (!account) return {};
    auto result = row(*account, m_draftSnapshot.activeId);
    if (account->id == m_draftSnapshot.activeId) result.insert("defaultModel", m_draftSnapshot.defaultSelection.value("model").toString());
    return result;
}

void AccountSettings::clearDraft() {
    clearCatalog();
    m_draft = Draft::None;
    m_draftId.clear();
    m_draftSnapshot = {};
    m_requiresSecret = false;
    emit draftChanged(); // Also erases the QML password editor and its undo history.
}

void AccountSettings::clear() {
    ++m_generation;
    m_request.reset();
    m_busy = false;
    m_discovering = false;
    m_available = false;
    m_snapshot = {};
    m_accounts.clear();
    m_selectedId.clear();
    clearDraft();
}

void AccountSettings::resetHost() {
    clear();
    m_status = tr("连接已改变，账号草稿和密钥输入已清除。请登录当前宿主后重新读取。正在执行的操作不会重发。");
    emit changed();
}

void AccountSettings::open() {
    if (m_open) return;
    m_open = true;
    reload();
}

void AccountSettings::close() {
    m_open = false;
    clear();
    m_status = tr("请打开模型账号设置。");
    emit changed();
}

void AccountSettings::reload() {
    if (!m_open || m_busy) return;
    const auto selectedId = m_selectedId;
    clear();
    if (!m_transport || !m_transport->authenticated()) {
        m_status = tr("尚未登录当前宿主。请先在“引擎连接”中连接 DSH；账号只由该连接的宿主管理。");
        emit changed();
        return;
    }
    m_busy = true;
    m_status = tr("正在读取当前宿主的原生模型账号…");
    m_request = std::make_unique<QObject>(this);
    const auto generation = m_generation;
    emit changed();
    readSnapshot(generation, [this, selectedId](Snapshot snapshot, QString error) {
        m_busy = false;
        if (error.isEmpty()) {
            adopt(std::move(snapshot), selectedId);
            m_status = m_accounts.isEmpty() ? tr("已读取宿主：尚无已管理账号。可添加 OpenAI 兼容账号。")
                                          : tr("已读取宿主中的 %1 个模型账号。").arg(m_accounts.size());
        } else {
            m_status = std::move(error);
        }
        emit changed();
    });
}

bool AccountSettings::parseSnapshot(const QJsonValue &value, Snapshot &snapshot) {
    if (!value.isObject()) return false;
    const auto object = value.toObject();
    if (object.size() != 5 || !object.value("accounts").isArray() || !object.value("activeId").isString()
        || !object.value("defaultSelection").isObject() || !revision(object.value("revision"), snapshot.revision)
        || !revision(object.value("defaultRevision"), snapshot.defaultRevision)) return false;
    const auto accounts = object.value("accounts").toArray();
    if (accounts.size() > MaxAccounts) return false;
    static const QRegularExpression stableId(QStringLiteral("^gxde-account-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"));
    QSet<QString> seen;
    snapshot.accounts.reserve(accounts.size());
    for (const auto &value : accounts) {
        if (!value.isObject()) return false;
        const auto object = value.toObject();
        if (object.size() != 6 || !object.value("id").isString() || !object.value("configured").isBool()
            || !boundedText(object.value("name"), 128) || !boundedText(object.value("baseURL"), 2048)
            || !boundedText(object.value("model"), 256)) return false;
        Account account{object.value("id").toString(), object.value("name").toString(), object.value("baseURL").toString(),
                        object.value("model").toString(), object.value("configured").toBool()};
        if (!stableId.match(account.id).hasMatch() || seen.contains(account.id) || !validEndpoint(account.baseURL)
            || !modelIds(object.value("models"), account.models) || account.models.first() != account.model) return false;
        seen.insert(account.id);
        snapshot.accounts.append(std::move(account));
    }
    snapshot.defaultSelection = object.value("defaultSelection").toObject();
    const auto &selection = snapshot.defaultSelection;
    if ((selection.size() != 2 && selection.size() != 3) || !boundedText(selection.value("provider"), 256)
        || !boundedText(selection.value("model"), 256)
        || (selection.contains("reasoningEffort") ? !boundedText(selection.value("reasoningEffort"), 256) : selection.size() != 2)) return false;
    snapshot.activeId = object.value("activeId").toString();
    const auto *active = find(snapshot, selection.value("provider").toString());
    return snapshot.activeId == (active ? active->id : QString());
}

QString AccountSettings::failure(const QJsonValue &value, const QString &error, bool mutation) {
    const auto code = value.toObject().value("error").toObject().value("code").toString();
    // Only closed, known codes are presented. Never echo a server message, request
    // body, exception, or credential. Standard transport errors contain only status.
    if (code == "forbidden" || error.contains(QStringLiteral("HTTP 403")))
        return tr("当前连接未获桌面账号管理授权。请使用宿主认可的桌面连接；不能代其他宿主管理账号。");
    if (code == "unavailable" || error.contains(QStringLiteral("HTTP 503")))
        return tr("当前宿主的原生提供者配置或凭据写入 API 不可用。无法管理账号，未使用本地替代存储。");
    if (code == "conflict")
        return tr("宿主配置已改变，旧草稿已失效。请核对最新状态，重新选择账号后编辑。");
    if (code == "active-account")
        return tr("当前默认模型受保护。更换模型须明确选择新会话默认；删除账号前请先切换默认账号。");
    if (code == "not-found")
        return mutation ? tr("目标账号已不存在。旧操作未确认，请重新选择账号。") : tr("当前宿主未提供原生模型账号接口。");
    if (code == "invalid-request")
        return tr("宿主拒绝了账号字段。请检查名称、服务地址、模型标识和密钥；更换服务地址必须提供新密钥。");
    if (code == "invalid-selection")
        return tr("宿主无法使用所选模型。默认选择未获确认，请重新读取账号并检查模型。");
    if (code == "catalog-credential-change")
        return tr("更换密钥不能同时保存发现清单。请先单独保存新密钥，再重新编辑并发现模型。");
    if (code == "catalog-empty")
        return tr("所选账号未返回任何模型。未修改已保存清单，可检查账号后重新发现。");
    if (code == "catalog-invalid" || code == "discovery-failed" || error.contains(QStringLiteral("HTTP 502")))
        return tr("所选账号的模型发现失败或清单无效。未修改账号或已保存模型，请检查该账号的地址和凭据。");
    if (code == "limit" || error.contains(QStringLiteral("HTTP 413")))
        return tr("超过宿主限制：最多 64 个账号、每个账号 64 个模型，密钥最多 16384 字节，单次请求最多 24 KiB。");
    if (code == "mutation-failed" || (mutation && error.contains(QStringLiteral("HTTP 500"))))
        return tr("宿主未能确认原生写入，可能已有部分更改。请核对实际状态；不会自动重发操作。");
    if (error.contains(QStringLiteral("HTTP 404")))
        return tr("当前宿主未提供原生模型账号接口，请使用已安装账号管理服务的 DSH。");
    if (error.contains(QStringLiteral("HTTP 401")))
        return tr("当前宿主登录已失效。请重新连接；账号草稿和密钥输入已清除。");
    return error.isEmpty() ? tr("宿主返回的账号响应格式无效，未确认操作结果。")
                          : tr("账号请求未完成：%1。请重新读取实际状态；不会自动重发操作。").arg(error);
}

void AccountSettings::readSnapshot(quint64 generation, std::function<void(Snapshot, QString)> done) {
    if (!current(generation)) return;
    m_transport->json(QByteArrayLiteral("GET"), AccountsPath, {}, m_request.get(),
        [this, generation, done = std::move(done)](QJsonValue value, QString error) {
        if (!current(generation)) return;
        Snapshot snapshot;
        if (!error.isEmpty() || !parseSnapshot(value, snapshot)) {
            done({}, failure(value, error, false));
            return;
        }
        done(std::move(snapshot), {});
    });
}

void AccountSettings::adopt(Snapshot snapshot, const QString &preferredId) {
    m_snapshot = std::move(snapshot);
    m_accounts.clear();
    m_accounts.reserve(m_snapshot.accounts.size());
    for (const auto &account : m_snapshot.accounts) m_accounts.append(row(account, m_snapshot.activeId));
    m_selectedId = find(m_snapshot, preferredId) ? preferredId : m_snapshot.activeId;
    if (m_selectedId.isEmpty() && !m_snapshot.accounts.isEmpty()) m_selectedId = m_snapshot.accounts.first().id;
    m_available = true;
}

void AccountSettings::reject(const QString &message, const QString &field) {
    m_status = message;
    emit changed();
    if (!field.isEmpty()) emit inputRejected(field);
    else emit operationFinished(false);
}

bool AccountSettings::acceptAction(const QString &id, const QString &token, bool needsSelection) {
    if (!ready() || m_draft != Draft::None) return false;
    if (token != snapshotToken() || (needsSelection && (id != m_selectedId || !find(m_snapshot, id)))) {
        reject(tr("账号或宿主已改变。请重新选择后再操作，本次操作未发送。"));
        return false;
    }
    return true;
}

void AccountSettings::select(const QString &id) {
    if (!ready() || m_draft != Draft::None || id == m_selectedId || !find(m_snapshot, id)) return;
    clearCatalog();
    m_selectedId = id;
    emit changed();
}

void AccountSettings::beginDraft(Draft mode, const QString &id) {
    clearCatalog();
    m_draft = mode;
    m_draftId = id;
    m_draftSnapshot = m_snapshot;
    m_status = mode == Draft::Create ? tr("填写 OpenAI 兼容账号。密钥只发送给当前宿主，不在桌面保存。")
             : mode == Draft::Edit ? tr("正在编辑所选账号。密钥留空保留原凭据；更换服务地址必须填写新密钥。")
                                   : tr("请确认删除所选非默认账号。此操作不会改动其他账号或会话。");
    emit draftChanged();
    emit changed();
}

void AccountSettings::beginCreate(const QString &token) {
    if (!acceptAction({}, token, false)) return;
    if (m_snapshot.accounts.size() >= MaxAccounts) { reject(tr("已达到 64 个账号上限，请先删除不再使用的非默认账号。")); return; }
    beginDraft(Draft::Create, {});
}

void AccountSettings::beginEdit(const QString &id, const QString &token) {
    if (acceptAction(id, token, true)) beginDraft(Draft::Edit, id);
}

void AccountSettings::beginDelete(const QString &id, const QString &token) {
    if (!acceptAction(id, token, true)) return;
    if (id == m_snapshot.activeId) { reject(tr("不能删除当前默认账号。请先将其他账号设为默认。")); return; }
    beginDraft(Draft::Delete, id);
}

void AccountSettings::cancel() {
    if ((m_busy && !m_discovering) || m_draft == Draft::None) return;
    clearDraft();
    m_status = tr("已取消，未发送账号修改；密钥输入已清除。");
    emit changed();
}

bool AccountSettings::catalogReady() const {
    return !m_catalog.proof.isEmpty() && !m_catalog.choices.isEmpty() && m_draft == Draft::Edit
        && m_catalog.generation == m_generation && m_catalog.id == m_draftId && m_catalog.id == m_selectedId
        && m_catalog.revision == m_draftSnapshot.revision && m_catalog.defaultRevision == m_draftSnapshot.defaultRevision;
}

void AccountSettings::clearCatalog() {
    const bool cancelled = m_discovering;
    if (cancelled) {
        ++m_generation;
        m_request.reset();
        m_discovering = false;
        m_busy = false;
        m_status = tr("已取消模型发现，未修改账号或已保存模型。");
    }
    m_catalog = {};
    emit catalogChanged();
    if (cancelled) emit changed();
}

void AccountSettings::discoverCatalog(const QString &draftBaseURL) {
    if (!ready() || m_draft != Draft::Edit) return;
    clearCatalog();
    const auto *saved = find(m_draftSnapshot, m_draftId);
    if (!saved || saved->id != m_selectedId || draftBaseURL.trimmed() != saved->baseURL) {
        m_status = tr("只能发现所选账号已保存地址的模型。请先保存地址和新密钥，再重新编辑并发现。");
        emit changed();
        return;
    }
    if (!saved->configured) {
        m_status = tr("所选账号尚无可用凭据。请先保存该账号的密钥，再发现模型。");
        emit changed();
        return;
    }
    const Account account = *saved;
    const auto before = m_draftSnapshot;
    ++m_generation;
    m_request.reset();
    m_request = std::make_unique<QObject>(this);
    const auto generation = m_generation;
    m_busy = true;
    m_discovering = true;
    m_status = tr("正在发现所选账号已保存地址的模型；只读取，不保存…");
    emit changed();
    if (!current(generation) || !m_discovering) return;
    const QJsonObject body{{"op", "discover"}, {"id", account.id}, {"baseURL", account.baseURL},
                           {"revision", before.revision}, {"defaultRevision", before.defaultRevision}};
    m_transport->postJsonOnce(AccountsPath, body, m_request.get(),
        [this, generation, account, before](QJsonValue value, QString error) {
        if (!current(generation) || !m_discovering || m_draft != Draft::Edit || m_draftId != account.id
            || m_selectedId != account.id || !sameSnapshot(before, m_draftSnapshot)) return;
        const auto object = value.toObject();
        Catalog catalog;
        QStringList models;
        static const QRegularExpression proofPattern(QStringLiteral("^[0-9a-f]{48}$"));
        const bool valid = error.isEmpty() && object.size() == 6 && object.value("id").toString() == account.id
            && object.value("baseURL").toString() == account.baseURL
            && revision(object.value("revision"), catalog.revision) && catalog.revision == before.revision
            && revision(object.value("defaultRevision"), catalog.defaultRevision) && catalog.defaultRevision == before.defaultRevision
            && proofPattern.match(object.value("proof").toString()).hasMatch() && modelIds(object.value("models"), models);
        m_discovering = false;
        m_busy = false;
        if (valid) {
            catalog.id = account.id;
            catalog.baseURL = account.baseURL;
            catalog.proof = object.value("proof").toString();
            catalog.generation = generation;
            catalog.choices.reserve(models.size());
            for (const auto &model : models) catalog.choices.append(model);
            m_catalog = std::move(catalog);
            m_status = tr("已发现此账号的 %1 个模型，尚未保存。请选择模型后点击“保存”；保存将采用本次完整清单。").arg(models.size());
        } else {
            m_catalog = {};
            m_status = failure(value, error, false);
        }
        emit catalogChanged();
        emit changed();
    });
}

void AccountSettings::save(const QString &name, const QString &baseURL, const QString &model, const QString &secret, bool changeDefault) {
    if (!ready() || (m_draft != Draft::Create && m_draft != Draft::Edit)) return;
    const bool freshSecret = !secret.trimmed().isEmpty();
    if (freshSecret && !m_catalog.proof.isEmpty()) {
        clearDraft();
        reject(tr("更换密钥不能同时保存发现清单。草稿已清除；请重新编辑并单独保存新密钥，再发现模型。")); return;
    }
    // QML clears the password after every Save, including local validation refusal.
    // Keep only the replacement intent so a second Save cannot silently use the old key.
    if (freshSecret) m_requiresSecret = true;
    if (m_requiresSecret && !freshSecret) {
        reject(tr("本次草稿需要重新输入新 API 密钥；如需保留原凭据，请取消后重新编辑。"), QStringLiteral("secret")); return;
    }
    Account account{m_draftId, name.trimmed(), baseURL.trimmed(), model.trimmed(), false};
    if (account.name.isEmpty() || account.name.size() > 128) {
        reject(tr("账号名称须为 1–128 个字符。"), QStringLiteral("name")); return;
    }
    if (!validEndpoint(account.baseURL)) {
        reject(tr("服务地址须为有效的 HTTPS 地址（仅回环地址可用 HTTP），最长 2048 个字符；不能包含用户名、密码、查询或片段。"), QStringLiteral("baseURL")); return;
    }
    if (account.model.isEmpty() || account.model.size() > 256) {
        reject(tr("模型标识须为 1–256 个字符。"), QStringLiteral("model")); return;
    }
    if (secret.toUtf8().size() > 16384 || (m_draft == Draft::Create && !freshSecret)) {
        reject(tr("添加账号必须填写新 API 密钥，密钥最多 16384 字节。"), QStringLiteral("secret")); return;
    }
    if (!m_catalog.proof.isEmpty() && m_catalog.baseURL != account.baseURL) {
        const auto generation = m_generation;
        const auto draft = m_draft;
        clearCatalog();
        if (!ready() || generation != m_generation || draft != m_draft || m_draftId != account.id) return;
    }
    const auto *previous = find(m_draftSnapshot, m_draftId);
    const bool sameEndpoint = previous && endpointIdentity(previous->baseURL) == endpointIdentity(account.baseURL);
    const bool active = previous && previous->id == m_draftSnapshot.activeId;
    const auto defaultModel = m_draftSnapshot.defaultSelection.value("model").toString();
    if (changeDefault && !active) {
        reject(tr("只有当前默认账号可在编辑时更改默认模型。"), QStringLiteral("model")); return;
    }
    if (previous && !sameEndpoint && !freshSecret) {
        reject(tr("服务地址已更改。请填写用于新地址的新 API 密钥，不能沿用原凭据。"), QStringLiteral("secret")); return;
    }
    account.configured = freshSecret || (previous && previous->configured);
    account.models.append(account.model);
    if (catalogReady()) {
        if (!m_catalog.choices.contains(account.model)) {
            reject(tr("请选择本次发现清单中的模型，或清除发现结果后手动编辑。"), QStringLiteral("model")); return;
        }
        if (active && !changeDefault && !m_catalog.choices.contains(defaultModel)) {
            reject(tr("发现清单未包含当前默认模型。请明确选择更改默认模型，或取消本次清单。"), QStringLiteral("model")); return;
        }
        for (const auto &choice : m_catalog.choices) if (choice.toString() != account.model) account.models.append(choice.toString());
    } else if (sameEndpoint && !freshSecret) {
        for (const auto &id : previous->models) if (id != account.model) account.models.append(id);
    }
    if (active && !changeDefault && !account.models.contains(defaultModel)) account.models.append(defaultModel);
    if (account.models.size() > MaxModels) {
        reject(tr("每个账号最多保存 64 个模型。请先发现并采用有效清单。"), QStringLiteral("model")); return;
    }
    Intent intent{m_draft == Draft::Create ? QStringLiteral("create") : QStringLiteral("edit"), m_draftId, account, m_draftSnapshot};
    if (changeDefault) intent.defaultModel = account.model;
    intent.replacesModels = freshSecret || catalogReady() || !sameEndpoint;
    intent.replacesCredential = freshSecret;
    QJsonObject body{{"op", intent.op}, {"revision", intent.before.revision}, {"defaultRevision", intent.before.defaultRevision},
                     {"name", account.name}, {"baseURL", account.baseURL}, {"model", account.model}};
    if (m_draft == Draft::Edit) body.insert("id", intent.id);
    if (changeDefault) body.insert("defaultModel", intent.defaultModel);
    if (freshSecret) body.insert("secret", secret);
    if (catalogReady()) body.insert("catalog", QJsonObject{{"proof", m_catalog.proof}, {"models", QJsonArray::fromStringList(account.models)}});
    mutate(std::move(body), std::move(intent));
}

void AccountSettings::confirmDelete() {
    if (!ready() || m_draft != Draft::Delete || m_draftId == m_draftSnapshot.activeId) return;
    const auto *account = find(m_draftSnapshot, m_draftId);
    if (!account) return;
    Intent intent{QStringLiteral("delete"), m_draftId, *account, m_draftSnapshot};
    QJsonObject body{{"op", intent.op}, {"id", intent.id}, {"revision", intent.before.revision}, {"defaultRevision", intent.before.defaultRevision}};
    mutate(std::move(body), std::move(intent));
}

void AccountSettings::switchDefault(const QString &id, const QString &token) {
    if (!acceptAction(id, token, true)) return;
    const auto *account = find(m_snapshot, id);
    if (!account || id == m_snapshot.activeId) return;
    if (!account->configured) { reject(tr("此账号缺少可用凭据。请先编辑并填写 API 密钥。")); return; }
    Intent intent{QStringLiteral("switch"), id, *account, m_snapshot};
    QJsonObject body{{"op", intent.op}, {"id", intent.id}, {"revision", intent.before.revision}, {"defaultRevision", intent.before.defaultRevision}};
    mutate(std::move(body), std::move(intent));
}

bool AccountSettings::sameAccount(const Account &left, const Account &right) {
    return left.id == right.id && left.name == right.name && left.baseURL == right.baseURL
        && left.model == right.model && left.configured == right.configured && left.models == right.models;
}

bool AccountSettings::sameSnapshot(const Snapshot &left, const Snapshot &right) {
    if (left.revision != right.revision || left.defaultRevision != right.defaultRevision || left.activeId != right.activeId
        || left.defaultSelection != right.defaultSelection || left.accounts.size() != right.accounts.size()) return false;
    for (const auto &account : left.accounts) {
        const auto *other = find(right, account.id);
        if (!other || !sameAccount(account, *other)) return false;
    }
    return true;
}

bool AccountSettings::confirms(const Snapshot &after, Intent &intent) {
    const auto &before = intent.before;
    // A fresh reference changes the native account revision even when every visible
    // field is unchanged. Two old snapshots cannot acknowledge a credential rotation.
    if (intent.replacesCredential && after.revision == before.revision) return false;
    const int delta = intent.op == "create" ? 1 : intent.op == "delete" ? -1 : 0;
    if (after.accounts.size() != before.accounts.size() + delta
        || after.activeId != (intent.op == "switch" ? intent.id : before.activeId)) return false;
    const bool selecting = intent.op == "switch" || !intent.defaultModel.isEmpty();
    const auto provider = selecting ? intent.id : before.defaultSelection.value("provider").toString();
    const auto model = selecting ? (intent.defaultModel.isEmpty() ? intent.account.model : intent.defaultModel)
                                 : before.defaultSelection.value("model").toString();
    if (after.defaultSelection.value("provider").toString() != provider || after.defaultSelection.value("model").toString() != model) return false;
    const bool normalizeEffort = selecting || (intent.op == "edit" && intent.id == before.activeId && intent.replacesModels);
    if (after.defaultSelection.value("reasoningEffort") != before.defaultSelection.value("reasoningEffort")
        && (!normalizeEffort || after.defaultSelection.contains("reasoningEffort"))) return false;
    if (intent.op == "create") {
        for (const auto &account : after.accounts) {
            if (find(before, account.id)) continue;
            if (!intent.id.isEmpty()) return false;
            intent.id = account.id;
        }
        if (intent.id.isEmpty()) return false;
        intent.account.id = intent.id;
    }
    for (const auto &account : before.accounts) {
        if (account.id == intent.id && (intent.op == "edit" || intent.op == "delete")) continue;
        const auto *other = find(after, account.id);
        if (!other || !sameAccount(account, *other)) return false;
    }
    const auto *target = find(after, intent.id);
    return intent.op == "delete" ? target == nullptr : target && sameAccount(intent.account, *target);
}

QString AccountSettings::successMessage(const Intent &intent) {
    if (intent.op == "create") return tr("已添加账号“%1”，并从宿主重新读取确认。默认账号未改变。").arg(intent.account.name);
    if (intent.op == "edit") return tr("已保存账号“%1”，并从宿主重新读取确认。").arg(intent.account.name);
    if (intent.op == "delete") return tr("已删除账号“%1”，并从宿主重新读取确认。其他账号和已有会话未改动。").arg(intent.account.name);
    return tr("已将“%1”设为新会话默认账号，并从宿主重新读取确认。已有会话保持原模型。").arg(intent.account.name);
}

void AccountSettings::mutate(QJsonObject body, Intent intent) {
    ++m_generation;
    m_request.reset();
    m_request = std::make_unique<QObject>(this);
    const auto generation = m_generation;
    m_busy = true;
    m_available = false;
    clearDraft();
    if (!current(generation)) return;
    m_status = tr("正在提交账号操作；只发送一次，随后重新读取宿主确认…");
    emit changed();
    // The callback retains only public metadata. The secret exists only in this
    // bounded POST body and DshTransport's non-rewindable in-flight upload.
    // Direct signal handlers may have closed the page or selected another host.
    // Never hand a revoked body to the replacement connection or request owner.
    if (!current(generation)) return;
    m_transport->postJsonOnce(AccountsPath, body, m_request.get(),
        [this, generation, intent = std::move(intent)](QJsonValue value, QString error) mutable {
        if (!current(generation)) return;
        Snapshot receipt;
        const bool acknowledged = error.isEmpty() && parseSnapshot(value, receipt) && confirms(receipt, intent);
        const auto outcome = acknowledged ? QString() : failure(value, error, true);
        m_status = tr("正在重新读取宿主实际状态，尚未确认操作结果…");
        emit changed();
        readSnapshot(generation, [this, intent = std::move(intent), receipt = std::move(receipt), acknowledged, outcome]
                     (Snapshot actual, QString readError) {
            const bool confirmed = acknowledged && readError.isEmpty() && sameSnapshot(receipt, actual);
            m_busy = false;
            if (readError.isEmpty()) adopt(std::move(actual), intent.id);
            else {
                m_available = false;
                m_snapshot = {};
                m_accounts.clear();
                m_selectedId.clear();
            }
            if (confirmed) m_status = successMessage(intent);
            else if (!readError.isEmpty())
                m_status = (outcome.isEmpty() ? tr("操作结果尚未确认。") : outcome) + QLatin1Char('\n') + readError
                         + QLatin1Char('\n') + tr("请先重新读取账号，核对后再决定下一步；不要重复提交。");
            else if (!acknowledged)
                m_status = outcome + QLatin1Char('\n') + tr("已重新读取宿主实际状态。旧草稿及密钥输入已清除，请核对后重新操作。");
            else
                m_status = tr("宿主在操作核对期间发生了变化，未确认成功。已显示最新实际状态，请重新选择账号；不会自动重发。");
            emit changed();
            emit operationFinished(confirmed);
        });
    });
}
