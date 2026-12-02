#include "LegacyHistory.h"
#include "platform/DesktopServices.h"
#include <QDir>
#include <QFileInfo>
#include <QJsonObject>
#include <QProcess>
#include <QProcessEnvironment>
#include <QRegularExpression>
#include <QStandardPaths>
#include <algorithm>
#include <utility>

namespace {
bool isDigest(const QString &id) {
    static const QRegularExpression pattern(QStringLiteral("^[0-9a-f]{64}$"));
    return id.size() == 64 && pattern.match(id).hasMatch();
}

QString backend(QStringList &arguments) {
    const auto executable = QStandardPaths::findExecutable(QStringLiteral("gxde-chat-history"));
    if (executable.isEmpty()) return {};
    const QFileInfo bin(executable);
    if (bin.suffix().compare(QStringLiteral("cmd"), Qt::CaseInsensitive) != 0 &&
        bin.suffix().compare(QStringLiteral("bat"), Qt::CaseInsensitive) != 0) return executable;
    // npm on Windows publishes command-shell shims. Pass filenames to node as argv,
    // never interpolate the user's chosen source or destination into a shell line.
    const auto dir = bin.absoluteDir();
    for (const auto &relative : {"../gxde-plugin-workspace/chat-history.mjs", "node_modules/gxde-plugin-workspace/chat-history.mjs"}) {
        const QFileInfo entry(dir, QString::fromLatin1(relative));
        if (entry.isFile()) {
            arguments.prepend(entry.absoluteFilePath());
            return QStandardPaths::findExecutable(QStringLiteral("node"));
        }
    }
    return {};
}

QProcessEnvironment archiveEnvironment() {
    // The CLI resolves its own DSH_HOME and host-id. It does not need model credentials,
    // a login URL, a session bus, or arbitrary Node preload hooks to read a local archive.
    const auto source = QProcessEnvironment::systemEnvironment();
    QProcessEnvironment result;
    for (const auto *name : {"PATH", "HOME", "DSH_HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SystemRoot",
                              "PATHEXT", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "LC_CTYPE"}) {
        const auto key = QString::fromLatin1(name);
        if (source.contains(key)) result.insert(key, source.value(key));
    }
    return result;
}
}

void LegacyHistory::setBusy(bool busy) {
    if (m_busy == busy) return;
    m_busy = busy;
    emit busyChanged();
}

void LegacyHistory::setStatus(const QString &message, bool failed) {
    if (m_failed == failed && m_status == message) return;
    m_failed = failed;
    m_status = message;
    emit statusChanged();
}

void LegacyHistory::finish(const QString &message, bool failed) {
    setStatus(message, failed);
    setBusy(false);
}

void LegacyHistory::invalidReply() {
    finish(tr("本机归档后端返回了无法核对的数据；请检查 gxde-chat-history 的版本。"), true);
}

void LegacyHistory::run(QStringList args, Done done) {
    setBusy(true);
    const auto program = backend(args);
    if (program.isEmpty()) {
        finish(tr("未找到可运行的 gxde-chat-history。请安装本机 GXDE 工作区归档工具及 Node.js，并将命令加入 PATH。"), true);
        return;
    }
    auto *process = new QProcess(this);
    process->setProcessEnvironment(archiveEnvironment());
    process->setStandardInputFile(QProcess::nullDevice());
    connect(process, &QProcess::errorOccurred, this, [this, process](QProcess::ProcessError error) {
        if (error != QProcess::FailedToStart) return; // Other exits are handled by finished().
        finish(tr("本机归档后端无法启动：%1").arg(process->errorString()), true);
        process->deleteLater();
    });
    connect(process, &QProcess::finished, this, [this, process, done = std::move(done)](int code, QProcess::ExitStatus state) {
        process->deleteLater();
        if (state != QProcess::NormalExit || code != 0) {
            const auto reason = QString::fromUtf8(process->readAllStandardError()).trimmed();
            if (reason == QStringLiteral("Recovery target already exists; nothing was overwritten.")) {
                finish(tr("恢复被拒绝：目标已存在，未覆盖。请另选一个新文件。"), true);
            } else {
                finish(reason.isEmpty() ? tr("本机归档后端异常退出（%1）。").arg(code)
                                        : tr("本机归档操作失败：%1").arg(reason.left(1800)), true);
            }
            return;
        }
        QJsonParseError parse;
        const auto reply = QJsonDocument::fromJson(process->readAllStandardOutput(), &parse);
        if (parse.error != QJsonParseError::NoError) { invalidReply(); return; }
        done(reply);
    });
    process->start(program, args, QIODevice::ReadOnly);
}

void LegacyHistory::clearView() {
    m_id.clear();
    m_conversations.clear();
    m_transcripts.clear();
    m_messages.clear();
    m_current = -1;
    emit viewChanged();
    emit selectionChanged();
}

void LegacyHistory::refresh() {
    if (m_busy) return;
    clearView();
    m_archives.clear();
    emit archivesChanged();
    setStatus(tr("正在读取本机归档目录…"));
    run({QStringLiteral("list")}, [this](const QJsonDocument &doc) {
        if (!doc.isArray()) { invalidReply(); return; }
        QStringList ids;
        const auto array = doc.array();
        ids.reserve(array.size());
        for (const auto &value : array) {
            const auto id = value.toString();
            if (!isDigest(id)) { invalidReply(); return; }
            ids.append(id);
        }
        m_archives = std::move(ids);
        emit archivesChanged();
        finish(m_archives.isEmpty() ? tr("本机尚无旧版聊天归档。") : tr("本机归档：%1 份。").arg(m_archives.size()));
    });
}

void LegacyHistory::openArchive(const QString &id) {
    if (m_busy || !m_archives.contains(id)) return;
    showSnapshot(id, tr("已打开只读历史。"));
}

void LegacyHistory::showSnapshot(const QString &id, const QString &message) {
    // Clear stale content before showing a different digest, even if reading it fails.
    clearView();
    setStatus(tr("正在读取只读历史…"));
    run({QStringLiteral("show"), id}, [this, id, message](const QJsonDocument &doc) {
        const auto store = doc.object();
        if (!store.value("conversations").isArray() && !store.value("workspaces").isArray()) { invalidReply(); return; }
        auto append = [this](const QJsonArray &sessions, const QString &kind, const QString &workspace) {
            for (const auto &value : sessions) {
                const auto chat = value.toObject();
                m_conversations.append(QVariantMap{{"kind", kind}, {"workspace", workspace},
                    {"id", chat.value("id").toString()}, {"title", chat.value("title").toString()}});
                m_transcripts.append(chat.value("messages").toArray());
            }
        };
        append(store.value("conversations").toArray(), QStringLiteral("Chat"), {});
        const auto groups = store.value("workspaces").toArray();
        for (const auto &value : groups) {
            const auto workspace = value.toObject();
            append(workspace.value("sessions").toArray(), QStringLiteral("Code"), workspace.value("path").toString());
        }
        m_id = id;
        emit viewChanged();
        if (!m_conversations.isEmpty()) selectConversation(0);
        finish(message);
    });
}

void LegacyHistory::selectConversation(int index) {
    if (index < 0 || index >= m_transcripts.size() || index == m_current) return;
    const auto &raw = m_transcripts.at(index);
    QVariantList messages;
    messages.reserve(raw.size());
    for (const auto &value : raw) {
        auto extra = value.toObject();
        const auto role = extra.take("role").toString();
        const auto body = extra.take("content").toString();
        // Unknown fields, tool outputs and old approvals are display data, never commands.
        const auto details = extra.isEmpty() ? QString{} : QString::fromUtf8(QJsonDocument(extra).toJson(QJsonDocument::Indented)).trimmed();
        messages.append(QVariantMap{{"role", role}, {"content", body}, {"details", details}});
    }
    m_messages = std::move(messages);
    m_current = index;
    emit selectionChanged();
}

void LegacyHistory::chooseImport(QWindow *window) { chooseFile(window, false); }
void LegacyHistory::chooseRestore(QWindow *window) { chooseFile(window, true); }

void LegacyHistory::chooseFile(QWindow *window, bool restore) {
    if (m_busy || !window || (restore && m_id.isEmpty())) return;
    const auto id = m_id;
    setBusy(true);
    setStatus(restore ? tr("请选择一个新的恢复文件。") : tr("请选择要只读导入的旧版聊天文件。"));
    using Purpose = IDesktopServices::FilePurpose;
    desktopServices().chooseFiles(*window, restore ? Purpose::RestoreLegacyChat : Purpose::ImportLegacyChat, {}, this,
        [this, id, restore](const QList<QUrl> &files) {
            if (files.isEmpty()) { finish(restore ? tr("已取消恢复，未写入文件。") : tr("已取消导入。")); return; }
            const auto path = files.constFirst().toLocalFile();
            if (files.size() != 1 || !QDir::isAbsolutePath(path)) { finish(tr("请选择一个本地文件。"), true); return; }
            if (restore) {
                setStatus(tr("正在恢复归档原件…"));
                run({QStringLiteral("restore"), id, path}, [this, id, path](const QJsonDocument &doc) {
                    const auto receipt = doc.object();
                    const auto bytes = receipt.value("bytes").toInteger(-1);
                    if (receipt.value("id").toString() != id || bytes < 0) { invalidReply(); return; }
                    finish(tr("恢复完成：%1（%2 字节）。").arg(path).arg(bytes));
                });
                return;
            }
            const QFileInfo source(path);
            if (!source.isFile() || !source.isReadable()) { finish(tr("导入失败：所选路径不是可读的普通文件。"), true); return; }
            setStatus(tr("正在将所选旧档导入本机归档…"));
            run({QStringLiteral("import"), path}, [this](const QJsonDocument &doc) {
                const auto receipt = doc.object();
                const auto digest = receipt.value("id").toString();
                const auto added = receipt.value("added");
                if (!isDigest(digest) || !added.isBool()) { invalidReply(); return; }
                if (!m_archives.contains(digest)) {
                    m_archives.insert(std::lower_bound(m_archives.begin(), m_archives.end(), digest), digest);
                    emit archivesChanged();
                }
                showSnapshot(digest, added.toBool() ? tr("导入完成，原文件未改动。") : tr("此文件已在归档中，未重复导入。"));
            });
        });
}
