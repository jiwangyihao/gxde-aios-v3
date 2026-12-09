#include "LocalStagingPipe.h"
#include "engine/ManagedHostFiles.h"
#include <QJsonDocument>
#include <QPointer>
#include <utility>

namespace {
constexpr qsizetype MaxFrame = 64 * 1024 * 1024;
constexpr int TimeoutMs = 15000;
}

LocalStagingPipe::~LocalStagingPipe() {
    if (!process) return;
    process->disconnect(this);
    process->closeWriteChannel(); // Quit the pipe client, not the shared writer.
    if (!process->waitForFinished(600)) { process->kill(); process->waitForFinished(600); }
}

bool LocalStagingPipe::start() {
    if (process) return true;
#if GXDE_DSH_MANAGED_RUNTIME
    const auto path = ManagedHostFiles::root();
    if (path.isEmpty()) return false;
#ifdef Q_OS_MACOS
    if (!ManagedHostFiles::insideBundle(path)) return false;
#endif
    const QDir root(path);
    QFile manifest(ManagedHostFiles::file(root, QStringLiteral("gxde-host-runtime.json")));
    if (manifest.fileName().isEmpty() || !manifest.open(QIODevice::ReadOnly)) return false;
    const auto metadata = QJsonDocument::fromJson(manifest.readAll()).object();
    if (!ManagedHostFiles::matches(metadata)) return false;
    const auto node = ManagedHostFiles::file(root, metadata.value("node"));
    const auto entry = ManagedHostFiles::file(root, QStringLiteral("scripts/start-portal.mjs"));
    if (node.isEmpty() || !QFileInfo(node).isExecutable() || entry.isEmpty()) return false;
    auto *p = new QProcess(this);
    process = p;
    // Keep the same user's DSH store selection; do not pass login capabilities, agents,
    // providers, proxy settings, loader options, or shell hooks to the staging-only client.
    const auto system = QProcessEnvironment::systemEnvironment();
    QProcessEnvironment env;
    for (const auto *key : {"HOME", "USERPROFILE", "DSH_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR",
                            "TMPDIR", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "SystemRoot", "WINDIR", "LANG", "LC_ALL"})
        if (system.contains(key)) env.insert(key, system.value(key));
    p->setProcessEnvironment(env);
    p->setWorkingDirectory(root.absolutePath());
    p->setStandardErrorFile(QProcess::nullDevice());
    connect(p, &QProcess::readyReadStandardOutput, this, [this, p] { if (p == process) receive(); });
    connect(p, &QProcess::finished, this, [this, p] { if (p == process) { receive(); if (process == p) discard(); } });
    connect(p, &QProcess::errorOccurred, this, [this, p](QProcess::ProcessError) { if (p == process) discard(); });
    deadline.setSingleShot(true);
    connect(&deadline, &QTimer::timeout, this, &LocalStagingPipe::discard, Qt::UniqueConnection);
    deadline.start(TimeoutMs);
    p->start(node, {entry});
    return true;
#else
    return false;
#endif
}

void LocalStagingPipe::discard() {
    if (!process) return;
    deadline.stop();
    auto *old = std::exchange(process, nullptr);
    old->disconnect(this);
    if (old->state() != QProcess::NotRunning) old->kill();
    old->deleteLater();
    host.clear(); buffer.clear(); serial = 0;
    auto callbacks = std::exchange(pending, {});
    emit lost();
    for (auto &done : callbacks) done({}, tr("本机暂存服务未就绪。请连接后刷新暂存区。"));
}

void LocalStagingPipe::receive() {
    auto *p = process;
    if (!p) return;
    while (p == process && p->bytesAvailable()) {
        // Bound incomplete frames as well as complete responses; never buffer unbounded stdout.
        const auto part = p->readLine(qMin<qsizetype>(65536, MaxFrame + 1 - buffer.size()));
        if (part.isEmpty() || buffer.size() + part.size() > MaxFrame) { discard(); return; }
        buffer += part;
        if (!part.endsWith('\n')) continue;
        const auto message = QJsonDocument::fromJson(buffer).object();
        buffer.clear();
        if (host.isEmpty()) {
            host = message.value("hostId").toString();
            if (message.value("ready") != true || host.isEmpty() || host.size() > 1024) { discard(); return; }
            deadline.stop(); emit available();
        } else {
            const auto id = message.value("id").toInteger(-1);
            auto it = pending.find(id);
            const auto status = message.value("status").toInt();
            if (it == pending.end() || !message.value("body").isObject() || status < 200 || status > 599) { discard(); return; }
            auto callback = std::move(it.value()); pending.erase(it);
            if (pending.isEmpty()) deadline.stop(); else deadline.start(TimeoutMs);
            callback(message.value("body"), status == 200 ? QString{} : tr("本机暂存服务拒绝了请求。"));
        }
    }
}

void LocalStagingPipe::request(const QByteArray &method, const QJsonObject &body, Reply done) {
    if (!process || host.isEmpty() || pending.size() >= 32) { done({}, tr("本机暂存服务未就绪。请连接后刷新暂存区。")); return; }
    const auto id = ++serial;
    QJsonObject message{{"id", id}, {"method", QString::fromLatin1(method)}};
    if (method == "POST") message.insert("body", body);
    auto frame = QJsonDocument(message).toJson(QJsonDocument::Compact);
    if (frame.size() > 48 * 1024 * 1024 + 1024) { done(QJsonObject{{"ok", false}, {"code", "portal/limit"}}, tr("暂存请求过大。")); return; }
    frame += '\n';
    if (pending.isEmpty()) deadline.start(TimeoutMs);
    pending.insert(id, std::move(done));
    if (process->write(frame) != frame.size()) discard();
}
