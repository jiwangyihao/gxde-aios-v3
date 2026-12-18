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
constexpr auto ForeignAccess = QFile::ReadGroup | QFile::WriteGroup | QFile::ExeGroup
    | QFile::ReadOther | QFile::WriteOther | QFile::ExeOther;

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
    if (!info.isFile() || info.size() > MaxDocument || (info.permissions() & ForeignAccess)) return false;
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

bool ownedId(const QString &id) {
    static const QRegularExpression pattern(QStringLiteral("^gxde-stdio-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"));
    return pattern.match(id).hasMatch();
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
QString patchFile(const QString &root) { return QDir(root).filePath(QStringLiteral("gxde-desktop-mcp-stdio.json")); }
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
QJsonObject getEntry(const QJsonArray &patches, int pos) {
    return patches[pos].toObject().value("insert").toArray().first().toObject();
}
QJsonObject insertEntry(const QJsonObject &entry) {
    return QJsonObject{{"insert", QJsonArray{entry}}};
}
QByteArray entryFingerprint(const QJsonObject &entry) {
    return QCryptographicHash::hash(QJsonDocument(entry).toJson(QJsonDocument::Compact), QCryptographicHash::Sha256);
}


bool parseOverlay(const QByteArray &config, QJsonArray &patches) {
    const auto document = QJsonDocument::fromJson(config);
    if (!document.isArray() || !uniqueJsonKeys(config)) return false;
    patches = document.array();
    QSet<QString> ids, names;
    for (const auto &value : patches) {
        const auto insert = value.toObject().value("insert").toArray();
        if (value.toObject().size() != 1 || insert.size() != 1) return false;
        const auto entry = insert.first().toObject();
        const auto id = entry.value("id").toString();
        const auto cfg = entry.value("config").toObject();
        const auto name = cfg.value("serverName").toString();
        const auto command = cfg.value("command").toString();
        if (!ownedId(id) || entry.size() != 4 || entry.value("name") != moduleName || !entry.value("disabled").isBool()
            || !((cfg.size() == 6 && !cfg.contains("failOnStartupError"))
                 || (cfg.size() == 7 && cfg.value("failOnStartupError") == QJsonValue(true)))
            || cfg.value("transport").toString() != u"stdio" || !validName(name)
            || !QDir::isAbsolutePath(command) || !validText(command)
            || !cfg.value("args").isArray() || !validArguments(cfg.value("args").toArray())
            || !cfg.value("env").isObject() || !validEnvironment(cfg.value("env").toObject())
            || cfg.value("reconnect").toObject() != QJsonObject{{"enabled", false}}
            || ids.contains(id) || names.contains(name)) return false;
        ids.insert(id);
        names.insert(name);
    }
    return true;
}

bool readOverlay(const QString &root, QJsonArray &patches, QByteArray &bytes, bool &exists) {
    return !root.isEmpty() && plainDirectory(root, false) && readFile(patchFile(root), bytes, exists)
        && (!exists || parseOverlay(bytes, patches));
}
}

McpStdioSettings::McpStdioSettings(OwnedEngine &engine, QObject *parent) : QObject(parent), m_engine(engine) {
    connect(&engine, &OwnedEngine::changed, this, [this] {
        if (!m_root.isEmpty() && m_root != profileHome()) { close(); return; }
        emit changed();
    });
}
QString McpStdioSettings::localHome(const QString &configured) {
    const auto home = QDir::home();
    auto root = configured;
    if (root.trimmed().isEmpty()) root = home.filePath(QStringLiteral(".dsh"));
    else if (root == u"~") root = home.absolutePath();
    else if (root.startsWith(u"~/") || root.startsWith(u"~\\")) root = home.filePath(root.mid(2));
    if (!QDir::isAbsolutePath(root)) return {};
    root = QDir::cleanPath(root);
    return root == QDir::rootPath() ? QString() : root;
}

McpStdioSettings::LaunchOverlayStatus McpStdioSettings::launchOverlay(const QString &root, LaunchOverlay &overlay) {
    overlay = {};
    if (root.isEmpty()) return LaunchOverlayStatus::Ready;
    QJsonArray patches;
    QByteArray bytes;
    bool exists = false;
    if (!readOverlay(root, patches, bytes, exists)) {
        const QFileInfo info(patchFile(root));
        return info.exists() || info.isSymLink() ? LaunchOverlayStatus::InvalidOverlay : LaunchOverlayStatus::Ready;
    }
    bool changed = false;
    for (qsizetype i = 0; i < patches.size(); ++i) {
        auto entry = getEntry(patches, i);
        if (entry.value("disabled").toBool()) continue;
        auto config = entry.value("config").toObject();
        const auto fingerprint = entryFingerprint(entry);
        if (!directExecutable(config.value("command").toString())) {
            // Isolate only this launch. Keep its saved enable and original fingerprint
            // so the UI reports the failure and an explicit restart checks it again.
            entry.insert("disabled", true);
            patches[i] = insertEntry(entry);
            overlay.unavailable.insert(fingerprint);
            overlay.failed.insert(fingerprint);
            changed = true;
            continue;
        }
        overlay.enabled.insert(QStringLiteral("include:") + entry.value("id").toString(), fingerprint);
        if (!config.contains("failOnStartupError")) {
            config.insert("failOnStartupError", true);
            entry.insert("config", config);
            patches[i] = insertEntry(entry);
            changed = true;
        }
    }
    if (changed) {
        // Only unavailable rows and legacy failure reporting differ in this private
        // launch input. Never rewrite saved configuration or change valid modern rows.
        auto file = std::make_unique<QTemporaryFile>(QDir(root).filePath(QStringLiteral(".gxde-mcp-XXXXXX.json")));
        const auto body = QJsonDocument(patches).toJson(QJsonDocument::Compact);
        if (!file->open() || !file->setPermissions(PrivateFile) || file->write(body) != body.size() || !file->flush())
            return LaunchOverlayStatus::InvalidOverlay;
        file->close();
        overlay.path = file->fileName();
        overlay.launchCopy = std::move(file);
    } else if (exists) {
        overlay.path = patchFile(root);
    }
    return LaunchOverlayStatus::Ready;
}

void McpStdioSettings::LaunchOverlay::readInventory(const QJsonValue &reply) {
    // Never use the diagnostic, config or metadata as UI text. An active plugin can export zero tools.
    failed = unavailable;
    QSet<QString> confirmed;
    const auto entries = reply.toObject().value("entries").toArray();
    for (const auto &value : entries) {
        const auto row = value.toObject();
        const auto id = row.value("entryId").toString();
        if (!enabled.contains(id) || row.value("moduleName") != moduleName || row.value("enabled") != QJsonValue(true))
            continue;
        const auto phase = row.value("fiberPhase").toString();
        if (phase == u"failed") failed.insert(enabled.value(id));
        if (phase == u"failed" || phase == u"active") confirmed.insert(id);
    }
    unconfirmed = confirmed.size() != enabled.size();
}

QString McpStdioSettings::profileHome() const { return m_engine.localMcpHome(); }
QVariantList McpStdioSettings::entries() const {
    QVariantList result;
    for (const auto &r : m_snapshot.rows) {
        QVariantMap item{{"name", r.name}, {"enabled", r.enabled}};
        const auto failure = r.enabled ? m_engine.mcpStartupFailure(r.fingerprint) : QString();
        if (!failure.isEmpty()) item.insert("startupFailure", failure);
        result.append(item);
    }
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
    QByteArray bytes;
    bool exists = false;
    if (!readOverlay(m_root, state.patches, bytes, exists))
        return fail(tr("桌面的 MCP 配置不可读、权限不安全或格式异常。"));
    for (int p = 0; p < state.patches.size(); ++p) {
        const auto entry = getEntry(state.patches, p);
        const auto name = entry.value("config").toObject().value("serverName").toString();
        state.rows.append({name, p, !entry.value("disabled").toBool(), entryFingerprint(entry)});
    }
    state.fingerprint = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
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
    if (!authorized() || !plainDirectory(m_root, true)) return fail(tr("配置目录不可安全写入，未保存。"));
    const auto path = patchFile(m_root);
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
    m_status = tr("已保存配置。下次启动或重启本机引擎时加载。"); emit changed(); return true;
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
        const auto id = saved ? getEntry(next, saved->patch).value("id").toString()
                              : idPrefix + QUuid::createUuid().toString(QUuid::WithoutBraces);
        const QJsonObject cfg{{"transport", "stdio"}, {"serverName", name}, {"command", executable}, {"args", args.toArray()},
                              {"env", env.toObject()}, {"reconnect", QJsonObject{{"enabled", false}}}, {"failOnStartupError", true}};
        const QJsonObject entry{{"id", id}, {"name", moduleName}, {"disabled", true}, {"config", cfg}};
        if (saved) next[saved->patch] = insertEntry(entry);
        else next.append(insertEntry(entry));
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
    auto entry = getEntry(next, saved->patch);
    if (enabled && !directExecutable(entry.value("config").toObject().value("command").toString()))
        return fail(tr("已保存的程序不可直接执行；未启用。"));
    entry.insert("disabled", !enabled);
    next[saved->patch] = insertEntry(entry);
    if (!publish(next)) return false;
    qCInfo(mcpSettingsLog, "%s", enabled ? "enabled" : "disabled");
    return true;
}
bool McpStdioSettings::remove(const QString &name, bool consent) {
    if (!authorized() || !consent) return fail(tr("删除前请确认本机目标和条目。"));
    const auto *saved = row(name);
    if (!saved) return fail(tr("条目不存在。"));
    auto next = m_snapshot.patches;
    next.removeAt(saved->patch);
    if (!publish(next)) return false;
    qCInfo(mcpSettingsLog, "removed");
    return true;
}
