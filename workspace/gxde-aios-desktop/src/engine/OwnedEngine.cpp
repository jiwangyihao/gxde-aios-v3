#include "OwnedEngine.h"

#include "ChatEngine.h"
#include "net/DshTransport.h"
#include "ManagedHostFiles.h"
#include "platform/DesktopServices.h"
#include "preferences/McpStdioSettings.h"
#include <gxde_portal/shared_directory_namespace.h>

#include <QByteArrayView>
#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQuickItem>
#include <QQuickWindow>
#include <QScopedValueRollback>
#include <QStandardPaths>
#include <QSysInfo>
#include <QUrl>
#include <algorithm>
#include <utility>
#ifdef Q_OS_LINUX
#include <signal.h>
#include <sys/prctl.h>
#include <unistd.h>
#endif

namespace {
#if defined(Q_OS_WIN) && GXDE_DSH_MANAGED_RUNTIME
// Cold loading the packaged Node modules can exceed 30 seconds on Windows.
constexpr int StartupTimeout = 90000;
#else
constexpr int StartupTimeout = 30000;
#endif
// Stock dsh gives its whole-app disposer 5s after SIGTERM. Do not interrupt it
// twice: its second signal forces exit. Exit 0 alone is not proof of disposal.
constexpr int TerminateTimeout = 7000;
constexpr int KillTimeout = 2000;
constexpr qint64 StartupOutputLimit = 1024 * 1024;
constexpr qint64 PendingOutputLimit = 256 * 1024;
constexpr qint64 DrainPerTurn = 64 * 1024;
constexpr qsizetype LineLimit = 8192;

class DirectoryChoice final : public QObject {
public:
    using QObject::QObject;
    bool pending = true;
    void retire() { if (std::exchange(pending, false)) deleteLater(); }
};

bool scriptFile(const QFileInfo &file)
{
    const auto suffix = file.suffix().toLower();
    return file.isFile() && file.isReadable()
        && (suffix == "js" || suffix == "mjs" || suffix == "cjs");
}

// Both the read-only capability check and the Host must use this installation.
void sanitizeManagedEnvironment(QProcessEnvironment &environment)
{
    for (const auto *name : {"GXDE_DSH_NODE", "GXDE_DSH_CLI", "NODE_PATH", "NODE_OPTIONS"})
        environment.remove(QString::fromLatin1(name));
}

// The shipped web profile prints exactly this root URL. Requiring the explicit
// numeric bind address avoids DNS, proxy roots, URL normalization and ambiguity.
// Its process-local token is 32 random bytes encoded as unpadded base64url.
bool launchCredential(const QByteArray &line, QUrl &url, QByteArray &tokenHash)
{
    const QByteArrayView input(line);
    const QByteArrayView prefix("dsh web: http://127.0.0.1:");
    if (!input.startsWith(prefix)) return false;
    qsizetype offset = prefix.size();
    int port = 0, digits = 0;
    if (offset == input.size() || input[offset] == '0') return false;
    while (offset < input.size() && input[offset] >= '0' && input[offset] <= '9') {
        if (++digits > 5) return false;
        port = port * 10 + input[offset++] - '0';
    }
    const auto suffix = input.sliced(offset);
    if (digits == 0 || port < 1 || port > 65535
        || suffix.size() != 8 + 43 || !suffix.startsWith("/?token=")) return false;
    const auto token = suffix.sliced(8);
    for (const char c : token) {
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
              || (c >= '0' && c <= '9') || c == '-' || c == '_')) return false;
    }
    if (!QByteArrayView("AEIMQUYcgkosw048").contains(token.back())) return false;
    tokenHash = QCryptographicHash::hash(token, QCryptographicHash::Sha256);
    url = QUrl::fromEncoded(QByteArray::fromRawData(line.constData() + 9, line.size() - 9), QUrl::StrictMode);
    return url.isValid();
}
}

OwnedEngine::OwnedEngine(DshTransport *transport, ChatEngine *engine, QObject *parent)
    : QObject(parent), m_transport(transport), m_engine(engine)
{
    Q_ASSERT(transport && engine);
    readInstallation();
#ifdef Q_OS_UNIX
    m_status = tr("本机引擎尚未启动。你可以在这里启动引擎，也可以粘贴已有引擎的启动链接。");
#else
    m_status = tr("本机引擎尚未启动。启动后，停止引擎可能会强制结束未完成的任务；此平台不支持自动重启。");
#endif
    m_startup.setSingleShot(true);
    m_shutdown.setSingleShot(true);
    connect(transport, &DshTransport::connectionRequested, this, [this] {
        // Consume only our next entry signal, not every request made reentrantly
        // while login/logout emits other signals. Even same-URL requests revoke.
        if (m_expectedConnectionRequest) { m_expectedConnectionRequest = false; return; }
        revokeConnection();
    });
    connect(transport, &DshTransport::hostReset, this, [this] {
        if (!m_connectionCallActive && m_connectionOwned) revokeConnection();
    });
    connect(transport, &DshTransport::statusChanged, this, [this] {
        if (m_phase == Phase::Connecting && m_connectionOwned && !m_connectionCallActive
            && !m_transport->authenticating() && !m_transport->authenticated())
            fail(tr("无法登录本机引擎。请重新启动引擎后再连接。"));
        // An external login also changes which local profile may be edited.
        emit changed();
    });
    connect(engine, &ChatEngine::sessionInventoryReady, this, &OwnedEngine::inventoryReady);
    connect(engine, &ChatEngine::selectedSessionChanged, this, [this] {
        // A new selection wins over deferred restart restoration. resetHost()
        // clears the selection; the inventory hook precedes automatic selection.
        if (!m_engine->selectedSessionId().isEmpty()) m_restoreSession.clear();
    });
    connect(transport, &QObject::destroyed, this, &OwnedEngine::revokeConnection);
    connect(engine, &QObject::destroyed, this, &OwnedEngine::revokeConnection);
    connect(&m_startup, &QTimer::timeout, this, [this] {
        if (m_phase == Phase::Starting || m_phase == Phase::Connecting)
            fail(tr("本机引擎未能在 %1 秒内就绪。连接已取消，请检查引擎后重新启动。").arg(StartupTimeout / 1000));
    });
    connect(&m_shutdown, &QTimer::timeout, this, [this] {
        if (!m_process || m_phase != Phase::Stopping) return;
        if (!m_forcedStop) {
            m_forcedStop = true;
            m_restartPending = false;
            m_allowConnect = false;
            m_restoreSession.clear();
            m_shutdown.start(KillTimeout);
            m_process->kill();
            setStatus(tr("本机引擎未及时退出，正在强制结束自有进程；自动重启已取消，未完成操作的结果可能无法确认。"));
        } else {
            m_phase = Phase::StopFailed;
            setStatus(tr("未能确认自有进程已退出；自动重启已取消。请检查进程或再次停止；已完成的工具操作不会回滚。"));
        }
    });
}

OwnedEngine::~OwnedEngine()
{
    cancelProbe();
    m_startup.stop();
    m_shutdown.stop();
    if (m_transport) disconnect(m_transport, nullptr, this, nullptr);
    if (m_engine) disconnect(m_engine, nullptr, this, nullptr);
    disconnectOwned();
    if (!m_process) return;
    auto *process = m_process.data();
    disconnect(process, nullptr, this, nullptr);
    if (process->state() != QProcess::NotRunning) {
        if (!m_forcedStop) terminateChild();
        if (!process->waitForFinished(m_forcedStop ? KillTimeout : TerminateTimeout)) {
            process->kill();
            process->waitForFinished(KillTimeout);
        }
    }
    if (process->state() == QProcess::NotRunning) {
        delete process;
    } else {
        // QProcess destruction itself waits for a running child. Do not turn an
        // unconfirmed OS-level exit into an unbounded application shutdown.
        process->setParent(nullptr);
        connect(process, &QProcess::finished, process, &QObject::deleteLater);
    }
    clearLine();
}

bool OwnedEngine::canStart() const
{
    return !m_process && m_phase == Phase::Idle && m_transport && m_engine;
}

QString OwnedEngine::localMcpHome() const
{
    if (!m_transport) return {};
    const bool ours = m_phase == Phase::Running && m_connectionOwned && m_allowConnect && m_transport->authenticated();
    const bool offline = canStart() && !m_transport->authenticated() && !m_transport->authenticating() && m_transport->origin().isEmpty();
    if (!ours && !offline) return {};
    return McpStdioSettings::localHome(ours ? m_environment.value(QStringLiteral("DSH_HOME"))
                                          : qEnvironmentVariable("DSH_HOME"));
}

bool OwnedEngine::canRestart() const
{
#ifdef Q_OS_UNIX
    return m_process && m_process->state() == QProcess::Running && m_phase == Phase::Running
        && m_connectionOwned && m_allowConnect && m_transport && m_engine;
#else
    // QProcess::terminate on Windows posts WM_CLOSE, not SIGTERM to Node.
    return false;
#endif
}

bool OwnedEngine::canStop() const
{
    return m_process && m_phase != Phase::Stopping && m_phase != Phase::Idle;
}

bool OwnedEngine::sharesWorkspaceDirectories() const
{
    // Only the installed in-process web profile binds the launch credential to this
    // child. A user-supplied Node/CLI can also launch a tunnel or a different host.
    return GXDE_DSH_MANAGED_RUNTIME && m_connectionOwned && m_allowConnect && m_phase == Phase::Running
        && m_process && m_process->state() == QProcess::Running && m_transport && m_transport->authenticated()
        && m_engine && m_engine->connected() && m_inventoryFloor == m_engine->connectionEpoch()
        && gxde::platform::sharesDirectoryNamespace(m_process->processId());
}

bool OwnedEngine::chooseWorkspaceDirectory(QQuickItem *opener, const QString &startDirectory)
{
    if (!sharesWorkspaceDirectories()) return false;
    if (!opener || !opener->isVisible() || !opener->isEnabled() || !opener->window()
        || !opener->window()->isVisible()) return true;

    auto *choice = new DirectoryChoice(opener);
    const auto epoch = m_engine->connectionEpoch();
    const auto workspace = m_engine->selectedWorkspaceId();
    connect(this, &QObject::destroyed, choice, &DirectoryChoice::retire);
    connect(opener, &QQuickItem::visibleChanged, choice, &DirectoryChoice::retire);
    connect(opener, &QQuickItem::enabledChanged, choice, &DirectoryChoice::retire);
    connect(m_transport, &DshTransport::connectionRequested, choice, &DirectoryChoice::retire);
    connect(m_engine, &ChatEngine::selectedSessionChanged, choice, &DirectoryChoice::retire);
    connect(m_engine, &ChatEngine::changed, choice, [this, choice, epoch, workspace] {
        if (!m_engine->connected() || m_engine->connectionEpoch() != epoch || m_engine->selectedWorkspaceId() != workspace)
            choice->retire();
    });
    desktopServices().chooseFiles(*opener->window(), IDesktopServices::FilePurpose::WorkspaceDirectory, startDirectory,
        choice, [owner = QPointer<OwnedEngine>(this), choice = QPointer<DirectoryChoice>(choice), epoch](const QList<QUrl> &files) {
            if (!choice || !choice->pending) return;
            choice->retire();
            if (files.size() != 1 || !owner || !owner->sharesWorkspaceDirectories()
                || owner->m_engine->connectionEpoch() != epoch) return;
            const auto &url = files.constFirst();
            if (!url.isLocalFile() || !url.authority().isEmpty() || url.hasQuery() || url.hasFragment()) return;
            const QFileInfo directory(url.toLocalFile());
            if (directory.isAbsolute() && directory.isDir()) owner->m_engine->createWorkspace(directory.filePath());
        });
    return true;
}

QString OwnedEngine::readInstallation()
{
    m_browserUseSupported = false;
    m_computerUseIdentity = {};
#if GXDE_DSH_MANAGED_RUNTIME
    const auto rootPath = ManagedHostFiles::root();
    if (rootPath.isEmpty()) return tr("本安装的受管运行时缺失；请修复桌面安装。");
#ifdef Q_OS_MACOS
    if (!ManagedHostFiles::insideBundle(rootPath))
        return tr("本安装的受管运行时路径越出应用包；请修复桌面安装。");
#endif
    const QDir root(rootPath);
    const auto manifestPath = ManagedHostFiles::file(root, QStringLiteral("gxde-host-runtime.json"));
    QFile manifest(manifestPath);
    if (manifestPath.isEmpty() || !manifest.open(QIODevice::ReadOnly))
        return tr("本安装的受管运行时清单缺失或路径越界；请修复桌面安装。");
    const auto metadata = QJsonDocument::fromJson(manifest.readAll()).object();
    if (!ManagedHostFiles::matches(metadata))
        return tr("本安装的受管运行时清单无效或不适用于此桌面；请修复桌面安装。");
    m_node = ManagedHostFiles::executable(root, metadata.value("node"));
    m_cli = ManagedHostFiles::file(root, metadata.value("entry"));
    if (m_node.isEmpty() || !scriptFile(QFileInfo(m_cli)))
        return tr("本安装的受管运行时缺少可执行 Node 或 JavaScript 入口，或其路径越界；请修复桌面安装。");

    m_browserUseSupported = !ManagedHostFiles::executable(root, metadata.value("browserExecutable")).isEmpty();
    const auto computer = metadata.value("computerUse").toObject();
    if (computer.value("schemaVersion").toDouble() == 2 && !computer.value("package").toString().isEmpty()
        && !computer.value("provider").toString().isEmpty()) {
        m_computerUseIdentity = {{"schemaVersion", 2}, {"platform", metadata.value("platform")},
            {"arch", metadata.value("arch")}, {"package", computer.value("package")},
            {"provider", computer.value("provider")}};
    }
#endif
    return {};
}

void OwnedEngine::refreshCapabilities()
{
    if (!canStart() || m_probe) return;
    readInstallation();
    m_browserUseEnabled &= m_browserUseSupported;
    if (m_computerUseIdentity.isEmpty())
        m_computerUseSupported = m_computerUseEnabled = false;
    else
        checkComputerUse();
    emit changed();
}

void OwnedEngine::cancelProbe()
{
    if (!m_probe) return;
    auto *probe = std::exchange(m_probe, nullptr);
    probe->disconnect(this);
    probe->kill();
    probe->deleteLater();
}

void OwnedEngine::checkComputerUse()
{
    // The installed Host owns the native package, helper and version checks.
    // This probe neither starts a web profile nor requests local authorization.
    auto *probe = new QProcess(this);
    m_probe = probe;
    auto environment = m_phase == Phase::Checking ? m_environment : QProcessEnvironment::systemEnvironment();
    sanitizeManagedEnvironment(environment);
    probe->setProcessEnvironment(environment);
    probe->setStandardInputFile(QProcess::nullDevice());
    probe->setStandardErrorFile(QProcess::nullDevice());
    const auto complete = [this, probe](bool ok) {
        probe->deleteLater();
        m_probe = nullptr;
        m_computerUseSupported = ok;
        m_computerUseEnabled &= ok;
        if (m_phase == Phase::Checking) startProcess();
        else emit changed();
    };
    connect(probe, &QProcess::errorOccurred, this, [complete](QProcess::ProcessError error) {
        if (error == QProcess::FailedToStart) complete(false);
    });
    connect(probe, &QProcess::finished, this, [this, probe, complete](int code, QProcess::ExitStatus status) {
        complete(status == QProcess::NormalExit && code == 0 && probe->bytesAvailable() <= 4096
                 && QJsonDocument::fromJson(probe->readAllStandardOutput()).object() == m_computerUseIdentity);
    });
    QTimer::singleShot(5000, probe, &QProcess::kill);
    probe->start(m_node, {m_cli, QStringLiteral("--check-computer-use")}, QIODevice::ReadOnly);
}

void OwnedEngine::setBrowserUseEnabled(bool enabled)
{
    if (!canStart() || (enabled && !browserUseSupported()) || m_browserUseEnabled == enabled) return;
    m_browserUseEnabled = enabled;
    emit changed();
}

void OwnedEngine::setComputerUseEnabled(bool enabled)
{
    if (!canStart() || checkingComputerUse() || (enabled && !computerUseSupported()) || m_computerUseEnabled == enabled) return;
    m_computerUseEnabled = enabled;
    emit changed();
}

void OwnedEngine::setStatus(QString status)
{
    m_status = std::move(status);
    emit changed();
}

QString OwnedEngine::runningStatus() const
{
#ifdef Q_OS_UNIX
    return tr("本机引擎已连接；仅管理本桌面直接启动的进程。停止不会回滚已完成的工具操作。");
#else
    return tr("本机引擎已连接；此平台不支持自动重启，停止可能强制结束并丢失未完成操作。");
#endif
}

QString OwnedEngine::statusText() const
{
    if (m_phase != Phase::Running || !m_connectionOwned || !m_allowConnect) return m_status;
    if (!m_mcpOverlay.failed.isEmpty())
        return m_status + u'\n' + tr("本次启动时有 MCP stdio 服务加载失败。请在 MCP stdio 页检查配置，保存并启用后重启本机引擎。");
    if (m_mcpOverlay.unconfirmed)
        return m_status + u'\n' + tr("未能确认 MCP stdio 启动状态。请检查配置后重启本机引擎。");
    return m_status;
}

QString OwnedEngine::mcpStartupFailure(const QByteArray &fingerprint) const
{
    if (m_phase != Phase::Running || !m_connectionOwned || !m_allowConnect || !m_mcpOverlay.failed.contains(fingerprint)) return {};
    return m_mcpOverlay.unavailable.contains(fingerprint) ? QStringLiteral("executable-unavailable")
                                                       : QStringLiteral("activation-failed");
}

bool OwnedEngine::prepareLaunch(bool restarting)
{
    // A deliberate restart keeps the launch environment and explicit feature
    // choice. Neither this API nor the manifest accepts a shell command line.
    if (!restarting) {
        m_environment = QProcessEnvironment::systemEnvironment();
        m_workingDirectory = QDir::currentPath();
    }
    const auto localHome = McpStdioSettings::localHome(m_environment.value(QStringLiteral("DSH_HOME")));
    McpStdioSettings::LaunchOverlay overlay;
    switch (McpStdioSettings::launchOverlay(localHome, overlay)) {
    case McpStdioSettings::LaunchOverlayStatus::Ready:
        break;
    case McpStdioSettings::LaunchOverlayStatus::InvalidOverlay:
        setStatus(tr("本机 MCP stdio 配置无法安全读取。请在工作台设置中检查配置后重试。"));
        return false;
    }
#if GXDE_DSH_MANAGED_RUNTIME
    cancelProbe();
    const auto error = readInstallation();
    if (!error.isEmpty()) {
        setStatus(error);
        return false;
    }
    // A missing optional component revokes that choice, never the ordinary
    // engine. Reinstalling it must not silently restore a previous opt-in.
    m_browserUseEnabled &= m_browserUseSupported;
    if (m_computerUseIdentity.isEmpty()) m_computerUseSupported = m_computerUseEnabled = false;
    sanitizeManagedEnvironment(m_environment);
#else
    if (restarting) {
        m_mcpOverlay = std::move(overlay);
        return true;
    }
    QString node = m_environment.value(QStringLiteral("GXDE_DSH_NODE"));
    QString cli = m_environment.value(QStringLiteral("GXDE_DSH_CLI"));
    if (m_environment.contains(QStringLiteral("GXDE_DSH_NODE"))
        || m_environment.contains(QStringLiteral("GXDE_DSH_CLI"))) {
        if (node.isEmpty() || cli.isEmpty() || !QDir::isAbsolutePath(node) || !QDir::isAbsolutePath(cli)) {
            setStatus(tr("GXDE_DSH_NODE 和 GXDE_DSH_CLI 必须同时配置为受信任的绝对文件路径，不能填写命令或参数。"));
            return false;
        }
    } else {
        // Trust the launch environment's installed tools, but never search a
        // relative/current-directory PATH entry or run a .cmd/.sh wrapper.
        QStringList paths;
        for (const auto &path : m_environment.value(QStringLiteral("PATH")).split(QDir::listSeparator()))
            if (QDir::isAbsolutePath(path)) paths.append(path);
        if (!paths.isEmpty()) {
            node = QStandardPaths::findExecutable(QStringLiteral("node"), paths);
            cli = QStandardPaths::findExecutable(QStringLiteral("dsh"), paths);
        }
    }
    const QFileInfo nodeFile(node.isEmpty() ? QString() : QFileInfo(node).canonicalFilePath());
    const QFileInfo cliFile(cli.isEmpty() ? QString() : QFileInfo(cli).canonicalFilePath());
    if (!nodeFile.isFile() || !nodeFile.isExecutable() || !scriptFile(cliFile)
#ifdef Q_OS_WIN
        || nodeFile.suffix().compare(QStringLiteral("exe"), Qt::CaseInsensitive) != 0
#endif
    ) {
        setStatus(tr("未找到可直接运行的 Node 和 dsh JavaScript 入口。请安装受信任的 dsh/Node，或配置绝对路径 GXDE_DSH_NODE 与 GXDE_DSH_CLI；不执行 shell 包装器。"));
        return false;
    }
    m_node = nodeFile.absoluteFilePath();
    m_cli = cliFile.absoluteFilePath();
#endif
    m_mcpOverlay = std::move(overlay);
    m_environment.insert(QStringLiteral("NO_COLOR"), QStringLiteral("1"));
    return true;
}

void OwnedEngine::start()
{
    if (!canStart() || !prepareLaunch()) return;
    m_restoreSession.clear();
    m_allowConnect = true;
    launch();
}

void OwnedEngine::launch()
{
    if (m_computerUseEnabled) {
        m_phase = Phase::Checking;
        m_restartPending = false;
        checkComputerUse();
        setStatus(tr("正在启动本机引擎…"));
        return;
    }
    startProcess();
}

void OwnedEngine::startProcess()
{
    auto *process = new QProcess(this);
    m_process = process;
    const auto generation = ++m_generation;
    m_phase = Phase::Starting;
    m_connectionOwned = false;
    m_restartPending = false;
    m_terminateSent = false;
    m_forcedStop = false;
    m_drainScheduled = false;
    m_startupBytes = 0;
    m_stopResult.clear();
    clearLine();
    process->setProcessEnvironment(m_environment);
    process->setWorkingDirectory(m_workingDirectory);
#ifdef Q_OS_LINUX
    const auto parentPid = ::getpid();
    process->setChildProcessModifier([process, parentPid] {
        // K9 may restart a crashed desktop. Its former child must not survive
        // as an unowned Host; never find or signal processes by a saved PID.
        if (::prctl(PR_SET_PDEATHSIG, SIGTERM) != 0)
            process->failChildProcessModifier("PR_SET_PDEATHSIG");
        if (::getppid() != parentPid) ::_exit(127);
    });
#endif
    process->setProgram(m_node);
    QStringList arguments{m_cli, QStringLiteral("web"), QStringLiteral("--no-open"),
                          QStringLiteral("--host"), QStringLiteral("127.0.0.1"),
                          QStringLiteral("--port"), QStringLiteral("0")};
    if (!m_mcpOverlay.path.isEmpty()) arguments.append({QStringLiteral("--patch"), m_mcpOverlay.path});
    if (m_browserUseEnabled) arguments.append(QStringLiteral("--browser-use"));
    if (m_computerUseEnabled) arguments.append(QStringLiteral("--computer-use"));
#if defined(Q_OS_WIN) && GXDE_DSH_MANAGED_RUNTIME
    // EOF on this private pipe also notifies the Host if its parent disappears.
    arguments.insert(1, QStringLiteral("--windows-desktop-stdin"));
#else
    process->setStandardInputFile(QProcess::nullDevice());
#endif
    process->setArguments(arguments);
    process->setStandardErrorFile(QProcess::nullDevice());
    process->setProcessChannelMode(QProcess::SeparateChannels);
    process->setReadChannel(QProcess::StandardOutput);
    connect(process, &QProcess::started, this, [this, process, generation] {
        if (m_process == process && m_generation == generation && m_phase == Phase::Stopping) terminateChild();
    });
    connect(process, &QProcess::readyReadStandardOutput, this, [this, process, generation] {
        readOutput(process, generation);
    });
    connect(process, &QProcess::finished, this, [this, process, generation](int code, QProcess::ExitStatus status) {
        finish(process, generation, code, status);
    });
    connect(process, &QProcess::errorOccurred, this, [this, process, generation](QProcess::ProcessError error) {
        if (m_process != process || m_generation != generation) return;
        if (error == QProcess::FailedToStart) {
            m_restartPending = false;
            m_phase = Phase::Stopping;
            m_stopResult = tr("无法启动本机引擎；请检查受信任的 Node/CLI 安装。");
            finish(process, generation, -1, QProcess::CrashExit);
        } else if (error == QProcess::ReadError || error == QProcess::WriteError) {
            fail(tr("本机引擎的私有进程通道失败，已取消连接。"));
        }
    });
    m_status = tr("正在启动本机引擎…");
    m_startup.start(StartupTimeout);
    process->start(QIODevice::ReadOnly);
    if (m_process == process) emit changed();
}

void OwnedEngine::clearLine()
{
    m_line.fill('\0');
    m_line.clear();
}

void OwnedEngine::readOutput(QProcess *process, quint64 generation)
{
    if (m_process != process || m_generation != generation) return;
    if (process->bytesAvailable() > PendingOutputLimit) {
        process->closeReadChannel(QProcess::StandardOutput);
        fail(tr("本机引擎输出超过私有通道大小限制，已取消连接。"));
        return;
    }
    char buffer[4096];
    qint64 remaining = std::min(process->bytesAvailable(), DrainPerTurn);
    while (remaining > 0) {
        const auto size = process->read(buffer, std::min(remaining, qint64(sizeof(buffer))));
        if (size <= 0) break;
        remaining -= size;
        if (m_phase == Phase::Starting) {
            m_startupBytes += size;
            if (m_startupBytes > StartupOutputLimit) {
                fail(tr("本机引擎在就绪前输出过多，已取消连接。"));
            } else for (qint64 i = 0; i < size && m_phase == Phase::Starting; ++i) {
                if (buffer[i] == '\n') {
                    if (m_line.endsWith('\r')) m_line.chop(1);
                    readyLine();
                    clearLine();
                } else if (m_line.size() == LineLimit) {
                    fail(tr("本机引擎启动输出行超过大小限制，已取消连接。"));
                } else {
                    m_line.append(buffer[i]);
                }
            }
        }
        // No stdout history, diagnostics, URL property, clipboard or log sink.
        // After the one ready line, stdout is only drained and discarded.
        std::fill_n(buffer, size, '\0');
    }
    if (process->bytesAvailable() > 0 && !m_drainScheduled) {
        m_drainScheduled = true;
        QTimer::singleShot(0, this, [this, child = QPointer<QProcess>(process), generation] {
            if (!child || m_process != child || m_generation != generation) return;
            m_drainScheduled = false;
            readOutput(child, generation);
        });
    }
}

void OwnedEngine::readyLine()
{
    if (!m_line.startsWith("dsh web: ")) return;
    QUrl url;
    QByteArray hash;
    if (!launchCredential(m_line, url, hash) || hash == m_previousTokenHash) {
        fail(tr("本机引擎未提供当前进程的新回环启动凭据，已拒绝连接。"));
        return;
    }
    m_previousTokenHash = std::move(hash);
    m_mcpOverlay.launchCopy.reset();
    clearLine();
    if (!m_allowConnect || !m_transport || !m_engine) {
        m_startup.stop();
        m_phase = Phase::Running;
        setStatus(tr("本机引擎已启动，但连接目标已由其他操作接管。停止仅作用于本桌面启动的进程。"));
        return;
    }
    m_phase = Phase::Connecting;
    m_inventoryFloor = m_engine->connectionEpoch();
    m_connectionOwned = true;
    m_expectedConnectionRequest = true;
    {
        QScopedValueRollback<bool> ownCall(m_connectionCallActive, true);
        m_transport->login(url);
    }
    m_expectedConnectionRequest = false;
    if (m_connectionOwned && m_phase == Phase::Connecting)
        setStatus(tr("本机引擎已启动，正在连接并读取会话列表…"));
}

void OwnedEngine::inventoryReady(quint64 connectionEpoch)
{
    if (!m_process || m_process->state() != QProcess::Running || !m_connectionOwned || !m_allowConnect
        || !m_transport || !m_transport->authenticated() || !m_engine || !m_engine->connected()
        || (m_phase != Phase::Connecting && m_phase != Phase::Running)
        || connectionEpoch != m_engine->connectionEpoch() || connectionEpoch <= m_inventoryFloor) return;
    m_inventoryFloor = connectionEpoch;
    m_startup.stop();
    m_phase = Phase::Running;
    const auto restore = std::exchange(m_restoreSession, {});
    QString status = runningStatus();
    if (!restore.isEmpty() && m_engine->selectedSessionId().isEmpty()) {
        if (m_engine->sessionForId(restore)) {
            m_engine->selectSession(restore);
            status = tr("本机引擎已重启并恢复原会话。停止不会回滚已完成的工具操作。");
        } else {
            status = tr("本机引擎已重启，但原会话不在新的会话列表中。请选择会话后继续。");
        }
    }
    if (!m_connectionOwned || !m_allowConnect) return;
    setStatus(std::move(status));
    if (m_mcpOverlay.enabled.isEmpty() || !m_connectionOwned || !m_allowConnect) return;
    m_transport->rpc(QStringLiteral("pluginInventory/list"), {}, this,
                     [this, generation = m_generation, connectionEpoch](const QJsonValue &value, const QString &error) {
        if (generation != m_generation || !m_process || !m_connectionOwned || !m_allowConnect
            || m_phase != Phase::Running || !m_transport || !m_transport->authenticated()
            || !m_engine || m_engine->connectionEpoch() != connectionEpoch) return;
        m_mcpOverlay.readInventory(error.isEmpty() ? value : QJsonValue());
        emit changed();
    });
}

void OwnedEngine::revokeConnection()
{
    const bool restarting = m_restartPending;
    m_allowConnect = false;
    m_connectionOwned = false;
    m_restartPending = false;
    m_restoreSession.clear();
    if (m_phase == Phase::Checking) {
        cancelProbe();
        m_phase = Phase::Idle;
    }
    if (m_phase == Phase::Connecting) {
        m_startup.stop();
        m_phase = Phase::Running;
    }
    if (!m_process) {
        setStatus(tr("工作台未启动此引擎。要停止或重启外部引擎，请回到启动它的终端或应用。"));
    } else if (m_phase == Phase::Stopping || m_phase == Phase::StopFailed) {
        if (restarting) m_stopResult = tr("本机引擎已停止；自动重启已取消。");
        emit changed();
    } else {
        setStatus(tr("当前连接与工作台启动的本机引擎分开管理。点“停止本机引擎”只会停止该进程，不会切换当前连接。"));
    }
}

void OwnedEngine::disconnectOwned()
{
    if (!m_connectionOwned || !m_transport) return;
    m_connectionOwned = false;
    m_expectedConnectionRequest = true;
    {
        QScopedValueRollback<bool> ownCall(m_connectionCallActive, true);
        m_transport->logout();
    }
    m_expectedConnectionRequest = false;
}

void OwnedEngine::stop()
{
    if (!canStop()) return;
    m_restartPending = false;
    m_allowConnect = false;
    m_restoreSession.clear();
    requestStop(tr("本机引擎已停止；已完成的工具操作不会回滚。"));
}

void OwnedEngine::restart()
{
    if (!canRestart()) return;
    m_restoreSession = m_engine->selectedSessionId();
    m_restartPending = true;
    requestStop(tr("本机引擎已停止。"));
}

void OwnedEngine::fail(QString message)
{
    if (!m_process || m_phase == Phase::Stopping || m_phase == Phase::StopFailed) return;
    m_restartPending = false;
    m_allowConnect = false;
    m_restoreSession.clear();
    requestStop(std::move(message));
}

void OwnedEngine::requestStop(QString result)
{
    m_phase = Phase::Stopping;
    m_stopResult = std::move(result);
    m_startup.stop();
    clearLine();
    disconnectOwned();
    m_shutdown.start(m_forcedStop ? KillTimeout : TerminateTimeout);
    if (m_forcedStop) m_process->kill();
    else terminateChild();
#ifdef Q_OS_UNIX
    setStatus(m_restartPending ? tr("正在停止自有引擎；确认正常退出后将重新启动…")
                              : tr("正在停止本桌面启动的引擎；已完成的工具操作不会回滚…"));
#else
    setStatus(tr("正在停止本桌面启动的引擎；超时将强制结束，未完成操作可能丢失…"));
#endif
}

void OwnedEngine::terminateChild()
{
    if (m_process && m_process->state() == QProcess::Running && !m_terminateSent) {
        m_terminateSent = true;
#if defined(Q_OS_WIN) && GXDE_DSH_MANAGED_RUNTIME
        m_process->closeWriteChannel();
#else
        m_process->terminate();
#endif
    }
}

void OwnedEngine::finish(QProcess *process, quint64 generation, int code, QProcess::ExitStatus status)
{
    if (m_process != process || m_generation != generation) return;
    const bool stopping = m_phase == Phase::Stopping || m_phase == Phase::StopFailed;
    const bool wantedRestart = m_restartPending;
    const bool clean = status == QProcess::NormalExit && code == 0 && !m_forcedStop;
    m_startup.stop();
    m_shutdown.stop();
    disconnectOwned();
    clearLine();
    m_process = nullptr;
    m_mcpOverlay = {};
    process->deleteLater();
    m_phase = Phase::Idle;
    if (wantedRestart && m_restartPending && m_allowConnect && clean && m_transport && m_engine) {
        // Keep the environment and only the choices still supported after shutdown.
        // Never switch hosts, replay a cached URL or repeat a tool operation.
        if (prepareLaunch(true)) {
            launch();
        } else {
            m_restartPending = false;
            m_allowConnect = false;
            m_restoreSession.clear();
        }
        return;
    }
    m_restartPending = false;
    m_allowConnect = false;
    m_restoreSession.clear();
    if (m_forcedStop) {
        setStatus(tr("自有进程已强制结束，未自动重启。请重新启动并核对未确认的操作结果；已完成的工具操作不会回滚。"));
    } else if (wantedRestart && !clean) {
        setStatus(tr("自有本机进程未正常退出（代码 %1），已取消自动重启；可明确重新启动。").arg(code));
    } else if (stopping) {
        setStatus(m_stopResult);
    } else {
        setStatus(tr("本机引擎意外退出（代码 %1）。如需继续，请手动启动引擎，核对会话记录后再重试。").arg(code));
    }
}
