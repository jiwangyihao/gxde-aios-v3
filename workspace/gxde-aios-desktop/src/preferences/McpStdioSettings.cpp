#include "McpStdioSettings.h"
#include "engine/OwnedEngine.h"
#include "preferences/PreferenceTargetFile.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLoggingCategory>
#include <QLockFile>
#include <QRegularExpression>
#include <QSaveFile>
#include <QSet>
#include <QStandardPaths>
#include <QUuid>
#include <utility>

namespace {
// Fixed outcome events only. Never pass the draft, endpoint, command, environment or a host error here.
Q_LOGGING_CATEGORY(mcpSettingsLog, "gxde.desktop.mcp.settings")
const QString moduleName = QStringLiteral("@deepseek-ai/dsh-mcp-client");
const QString idPrefix = QStringLiteral("gxde-stdio-");
constexpr qint64 MaxDocument = 1024 * 1024;
constexpr auto PrivateFile = QFile::ReadOwner | QFile::WriteOwner;
constexpr auto PrivateDirectory = PrivateFile | QFile::ExeOwner;
constexpr auto ForeignWrite = QFile::WriteGroup | QFile::WriteOther;

bool plainDirectory(const QString &path, bool create) {
    const QFileInfo info(path);
    if (info.isSymLink() || info.isJunction()) return false;
    if (!info.exists()) return !create || QDir().mkdir(path, PrivateDirectory);
    return info.isDir() && info.canonicalFilePath() == info.absoluteFilePath()
        && !(info.permissions() & ForeignWrite);
}

bool readFile(const QString &path, QByteArray &bytes, bool &exists) {
    const QFileInfo info(path);
    exists = info.exists();
    if (info.isSymLink() || info.isJunction()) return false;
    if (!exists) { bytes.clear(); return true; }
    if (!info.isFile() || info.size() > MaxDocument || (info.permissions() & ForeignWrite)) return false;
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return false;
    bytes = file.read(MaxDocument + 1);
    return bytes.size() <= MaxDocument && file.error() == QFileDevice::NoError && file.atEnd();
}

// QJsonDocument accepts duplicate object keys, whereas the pinned YAML loader
// refuses them. Do not normalize an ambiguous document and lose another value.
// Syntax has already been validated by QJsonDocument before this scan.
bool uniqueJsonKeys(const QByteArray &json) {
    struct Frame { bool object, key; QSet<QString> keys; };
    QList<Frame> stack;
    for (qsizetype offset = 0; offset < json.size(); ++offset) {
        const char c = json.at(offset);
        if (c == '{' || c == '[') { stack.append({c == '{', c == '{', {}}); continue; }
        if (c == '}' || c == ']') { stack.removeLast(); continue; }
        if (c == ',') { if (!stack.isEmpty()) stack.last().key = stack.last().object; continue; }
        if (c != '"') continue;
        const auto start = offset++;
        bool escaped = false;
        while (offset < json.size()) {
            if (json.at(offset) == '\\') { escaped = true; offset += 2; }
            else if (json.at(offset) == '"') break;
            else ++offset;
        }
        if (stack.isEmpty() || !stack.last().object || !stack.last().key) continue;
        const auto key = escaped ? QJsonDocument::fromJson("[" + json.mid(start, offset - start + 1) + "]").array().first().toString()
                                 : QString::fromUtf8(json.constData() + start + 1, offset - start - 1);
        auto &frame = stack.last();
        if (frame.keys.contains(key)) return false;
        frame.keys.insert(key); frame.key = false;
    }
    return true;
}

// JSON is a strict, native subset of DSH's YAML patch format. Accept the shipped
// comment + [] template as well, without attempting to rewrite general YAML,
// anchors, tags or expressions. Unsupported documents are left untouched.
bool patchArray(const QByteArray &bytes, bool exists, QJsonArray &array) {
    if (!exists) { array = {}; return true; }
    QByteArray json;
    for (const auto &line : bytes.split('\n')) {
        if (!line.trimmed().startsWith('#')) json += line;
        json += '\n';
    }
    QJsonParseError error;
    const auto document = QJsonDocument::fromJson(json, &error);
    if (error.error != QJsonParseError::NoError || !document.isArray() || !uniqueJsonKeys(json)) return false;
    array = document.array();
    for (const auto &patch : array) if (!patch.isObject()) return false;
    return true;
}

bool ownedId(const QString &id) {
    static const QRegularExpression pattern(QStringLiteral("^gxde-stdio-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"));
    return pattern.match(id).hasMatch();
}

bool hasExpression(const QJsonValue &value, int depth = 0) {
    if (depth > 64) return true;
    if (value.isArray()) {
        for (const auto &item : value.toArray()) if (hasExpression(item, depth + 1)) return true;
    } else if (value.isObject()) {
        const auto object = value.toObject();
        if (object.contains("__jsExpr")) return true;
        for (const auto &item : object) if (hasExpression(item, depth + 1)) return true;
    }
    return false;
}

// A later override or nested duplicate must not silently redefine a managed
// entry. Scan structure only; neither expressions nor commands are evaluated.
bool mentionsManaged(const QJsonValue &value, int depth = 0) {
    if (depth > 64) return true;
    if (value.isArray()) {
        for (const auto &item : value.toArray()) if (mentionsManaged(item, depth + 1)) return true;
    } else if (value.isObject()) {
        const auto object = value.toObject();
        if (object.value("id").toString().startsWith(idPrefix)) return true;
        for (const auto &item : object) if (mentionsManaged(item, depth + 1)) return true;
    }
    return false;
}

bool validText(const QString &text) { return text.size() <= 65536 && !text.contains(QChar::Null); }
bool validName(const QString &name) {
    static const QRegularExpression pattern(QStringLiteral("^[A-Za-z0-9_-]{1,32}$"));
    return pattern.match(name).hasMatch();
}
bool directExecutable(const QString &command) {
    if (!validText(command) || !QDir::isAbsolutePath(command)) return false;
    const QFileInfo info(command);
    static const QSet<QString> shells{QStringLiteral("sh"), QStringLiteral("bash"), QStringLiteral("dash"),
        QStringLiteral("zsh"), QStringLiteral("ksh"), QStringLiteral("fish"), QStringLiteral("csh"),
        QStringLiteral("tcsh"), QStringLiteral("cmd"), QStringLiteral("powershell"), QStringLiteral("pwsh")};
    return info.isFile() && info.isExecutable() && !shells.contains(info.completeBaseName().toLower())
        && !shells.contains(QFileInfo(info.canonicalFilePath()).completeBaseName().toLower());
}
bool validArguments(const QJsonArray &args) {
    if (args.size() > 128) return false;
    for (const auto &arg : args) if (!arg.isString() || !validText(arg.toString())) return false;
    return true;
}
bool validEnvironment(const QJsonObject &environment) {
    static const QRegularExpression key(QStringLiteral("^[A-Za-z_][A-Za-z0-9_]*$"));
    if (environment.size() > 128) return false;
    for (auto it = environment.begin(); it != environment.end(); ++it) {
        if (!key.match(it.key()).hasMatch() || it.key() == u"__proto__" || it.key() == u"prototype"
            || it.key() == u"constructor" || it.key() == u"__jsExpr" || !it.value().isString() || !validText(it.value().toString())) return false;
    }
    return true;
}
QString webDir(const QString &root) { return QDir(root).filePath(QStringLiteral("profiles/web")); }
QString patchFile(const QString &root) { return QDir(webDir(root)).filePath(QStringLiteral("cordis.patch.yml")); }
QString resolveCommand(const QString &input) {
    if (input.isEmpty() || !validText(input)) return {};
    QString path = input;
    if (!QDir::isAbsolutePath(path)) {
        if (path.contains(u'/') || path.contains(u'\\') || path == u"." || path == u"..") return {};
        QStringList dirs;
        for (const auto &dir : qEnvironmentVariable("PATH").split(QDir::listSeparator(), Qt::SkipEmptyParts))
            if (QDir::isAbsolutePath(dir)) dirs.append(dir);
        if (dirs.isEmpty()) return {};
        path = QStandardPaths::findExecutable(path, dirs);
    }
    return directExecutable(path) ? QFileInfo(path).absoluteFilePath() : QString();
}
QJsonObject getEntry(const QJsonArray &patches, int patch, int slot) {
    return patches[patch].toObject().value("insert").toArray()[slot].toObject();
}
void replace(QJsonArray &patches, int pos, int slot, const QJsonObject &entry) {
    auto patch = patches[pos].toObject();
    auto entries = patch.value("insert").toArray();
    if (entry.isEmpty()) entries.removeAt(slot); else entries[slot] = entry;
    if (entries.isEmpty()) patches.removeAt(pos);
    else { patch.insert("insert", entries); patches[pos] = patch; }
}
}

McpStdioSettings::McpStdioSettings(OwnedEngine &engine, QObject *parent) : QObject(parent), m_engine(engine) {
    connect(&engine, &OwnedEngine::changed, this, [this] {
        if (!m_root.isEmpty() && m_root != profileHome()) { close(); return; }
        emit changed();
    });
}
QString McpStdioSettings::profileHome() const { return m_engine.localMcpHome(); }
QVariantList McpStdioSettings::entries() const {
    QVariantList result;
    for (const auto &r : m_snapshot.rows) result.append(QVariantMap{{"name", r.name}, {"enabled", r.enabled}});
    return result;
}
const McpStdioSettings::Row *McpStdioSettings::row(const QString &name) const {
    for (const auto &r : m_snapshot.rows) if (r.name == name) return &r;
    return nullptr;
}
bool McpStdioSettings::fail(const QString &message) {
    qCWarning(mcpSettingsLog, "rejected");
    m_status = message; emit changed(); return false;
}
void McpStdioSettings::close() {
    m_root.clear(); m_snapshot = {}; m_status.clear(); emit clearDraft(); emit changed();
}
bool McpStdioSettings::scan(Snapshot &state) {
    if (!authorized()) return fail(tr("仅可编辑已明确选择的本机 DSH 目录；外部连接不授予权限。"));
    const QString profiles = QDir(m_root).filePath(QStringLiteral("profiles"));
    if (!plainDirectory(m_root, false) || !plainDirectory(profiles, false) || !plainDirectory(webDir(m_root), false))
        return fail(tr("配置目录不可用、可由其他用户写入或包含链接；未修改。"));
    QByteArray config, global;
    bool exists, globalExists;
    QJsonArray overrides;
    if (!readFile(patchFile(m_root), config, exists) || !patchArray(config, exists, state.patches)
        || !readFile(QDir(m_root).filePath(QStringLiteral("cordis.patch.yml")), global, globalExists)
        || !patchArray(global, globalExists, overrides) || mentionsManaged(overrides))
        return fail(tr("配置不可读、不是可安全编辑的 JSON 数组，或高优先级配置覆盖受管条目；已保留原件。"));
    QSet<QString> ids, names;
    for (int p = 0; p < state.patches.size(); ++p) {
        auto rest = state.patches[p].toObject();
        const auto insertion = rest.take("insert");
        if (mentionsManaged(rest) || (!insertion.isUndefined() && !insertion.isArray()))
            return fail(tr("受管条目被其他规则引用；不覆盖原配置。"));
        const auto inserted = insertion.toArray();
        for (int i = 0; i < inserted.size(); ++i) {
            const auto entry = inserted[i].toObject(); const auto id = entry.value("id").toString();
            if (!id.startsWith(idPrefix)) {
                if (mentionsManaged(entry)) return fail(tr("受管条目被嵌套引用；未修改。"));
                continue;
            }
            const auto cfg = entry.value("config").toObject(); const auto name = cfg.value("serverName").toString();
            if (!rest.isEmpty() || !ownedId(id) || entry.size() != 4 || entry.value("name") != moduleName
                || !entry.value("disabled").isBool() || cfg.value("transport").toString() != u"stdio" || !validName(name)
                || cfg.value("command").toString().isEmpty() || !cfg.value("args").isArray() || !validArguments(cfg.value("args").toArray())
                || !cfg.value("env").isObject() || !validEnvironment(cfg.value("env").toObject()) || hasExpression(cfg)
                || ids.contains(id) || names.contains(name)) return fail(tr("受管条目冲突或格式异常；未修改。"));
            ids.insert(id); names.insert(name); state.rows.append({name, p, i, !entry.value("disabled").toBool()});
        }
    }
    QCryptographicHash fingerprint(QCryptographicHash::Sha256);
    for (const auto *part : {&config, &global}) {
        fingerprint.addData(QByteArray::number(part->size())); fingerprint.addData(":"); fingerprint.addData(*part);
    }
    state.fingerprint = fingerprint.result();
    return true;
}
bool McpStdioSettings::readLocal() {
    close(); m_root = profileHome();
    Snapshot snapshot;
    if (!scan(snapshot)) { m_root.clear(); emit changed(); return false; }
    m_snapshot = std::move(snapshot);
    qCInfo(mcpSettingsLog, "read");
    m_status = tr("已读取本机配置；只显示名称和设置状态，不代表工具已加载。"); emit changed(); return true;
}
bool McpStdioSettings::publish(const QJsonArray &patches) {
    if (!authorized() || !plainDirectory(m_root, true) || !plainDirectory(QDir(m_root).filePath(QStringLiteral("profiles")), true)
        || !plainDirectory(webDir(m_root), true)) return fail(tr("配置目录不可安全写入，未保存。"));
    const auto path = patchFile(m_root);
    QLockFile lock(path + QStringLiteral(".gxde-lock"));
    if (!lock.tryLock(0)) return fail(tr("其他桌面操作正在修改配置；未保存。"));
    Snapshot current;
    if (!scan(current)) return false;
    if (current.fingerprint != m_snapshot.fingerprint) return fail(tr("配置已在其他位置改变；请重新读取后再操作。"));
    if (!preferenceTargetAllowsWrite(QFileInfo(path))) return fail(tr("配置目标不可写；已保留原文件。"));
    const auto bytes = QJsonDocument(patches).toJson(QJsonDocument::Indented);
    if (bytes.size() > MaxDocument) return fail(tr("配置超过大小限制；已保留原文件。"));
    QSaveFile file(path); file.setDirectWriteFallback(false);
    if (!file.open(QIODevice::WriteOnly) || !file.setPermissions(PrivateFile) || file.write(bytes) != bytes.size() || !file.commit())
        return fail(tr("无法完整保存 MCP 配置；未替换原文件。"));
    Snapshot saved;
    if (!scan(saved)) { m_root.clear(); m_snapshot = {}; emit changed(); return false; }
    m_snapshot = std::move(saved); emit clearDraft();
    m_status = tr("已保存配置。自有宿主按其重载能力应用；仅当工具注册后才可发现。"); emit changed(); return true;
}
bool McpStdioSettings::saveDisabled(const QString &input) {
    if (!authorized()) return fail(tr("请先读取并确认本机配置目标。"));
    if (input.size() > MaxDocument) return fail(tr("输入过大，未保存。"));
    const auto bytes = input.toUtf8();
    QJsonParseError err; const auto document = QJsonDocument::fromJson(bytes, &err);
    if (err.error != QJsonParseError::NoError || !document.isArray() || !uniqueJsonKeys(bytes)
        || document.array().isEmpty() || document.array().size() > 128) return fail(tr("请输入非空 JSON 数组，不能含重复键；删除请使用条目的删除按钮。"));
    auto next = m_snapshot.patches;
    QSet<QString> seen;
    const auto servers = document.array();
    for (const auto &v : servers) {
        auto obj = v.toObject(); const auto nv = obj.take("name"); const auto cmd = obj.take("command");
        const auto args = obj.take("args"); const auto env = obj.take("env");
        const QString name = nv.isUndefined() ? QStringLiteral("mcp%1").arg(seen.size() + 1) : nv.toString();
        const auto executable = resolveCommand(cmd.toString());
        if (!obj.isEmpty() || !validName(name) || seen.contains(name) || executable.isEmpty()
            || (!args.isUndefined() && !args.isArray()) || (!env.isUndefined() && !env.isObject())
            || !validArguments(args.toArray()) || !validEnvironment(env.toObject()))
            return fail(tr("名称、可执行程序、参数或环境无效；只接受 stdio，不接受 URL、shell 命令行或重复名称。整批未保存。"));
        seen.insert(name);
        const auto *saved = row(name);
        const auto id = saved ? getEntry(next, saved->patch, saved->slot).value("id").toString()
                              : idPrefix + QUuid::createUuid().toString(QUuid::WithoutBraces);
        const QJsonObject cfg{{"transport", "stdio"}, {"serverName", name}, {"command", executable}, {"args", args.toArray()},
                              {"env", env.toObject()}, {"cwd", ""}, {"failOnStartupError", true}, {"reconnect", QJsonObject{{"enabled", false}}}};
        const QJsonObject entry{{"id", id}, {"name", moduleName}, {"disabled", true}, {"config", cfg}};
        if (saved) replace(next, saved->patch, saved->slot, entry);
        else next.append(QJsonObject{{"insert", QJsonArray{entry}}});
    }
    if (!publish(next)) return false;
    qCInfo(mcpSettingsLog, "saved-disabled");
    return true;
}
bool McpStdioSettings::setEnabled(const QString &name, bool enabled, bool consent) {
    if (!authorized()) return fail(tr("本机编辑授权已失效。"));
    const auto *saved = row(name);
    if (!saved || (enabled && !consent)) return fail(tr("启用本机程序需要明确确认。"));
    auto next = m_snapshot.patches;
    auto entry = getEntry(next, saved->patch, saved->slot);
    if (enabled && !directExecutable(entry.value("config").toObject().value("command").toString()))
        return fail(tr("已保存的程序不可直接执行；未启用。"));
    entry.insert("disabled", !enabled);
    replace(next, saved->patch, saved->slot, entry);
    if (!publish(next)) return false;
    qCInfo(mcpSettingsLog, "%s", enabled ? "enabled" : "disabled");
    return true;
}
bool McpStdioSettings::remove(const QString &name, bool consent) {
    if (!authorized() || !consent) return fail(tr("删除前请确认本机目标和条目。"));
    const auto *saved = row(name);
    if (!saved) return fail(tr("条目不存在。"));
    auto next = m_snapshot.patches;
    replace(next, saved->patch, saved->slot, {});
    if (!publish(next)) return false;
    qCInfo(mcpSettingsLog, "removed");
    return true;
}
