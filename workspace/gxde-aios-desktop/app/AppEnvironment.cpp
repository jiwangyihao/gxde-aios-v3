#include "AppEnvironment.h"
#include "LaunchLinkAccessibility.h"
#include <QGuiApplication>
#include <QQmlEngine>
#include <QWindow>
#ifdef Q_OS_WIN
#include "WindowsPortalSurface.h"
#include <QQuickWindow>
#endif

AppEnvironment::AppEnvironment(ShellHost &host) : m_host(host) {
    const auto updateStagingConnection = [this] { portalStaging.setStreamOffline(!chat.connected()); };
    QObject::connect(&chat, &ChatEngine::changed, &portalStaging, updateStagingConnection);
    updateStagingConnection();
    desk.bindPortal(&portalStaging);
    QObject::connect(&remote, &RemoteController::sessionStateRefreshRequested, &chat, &ChatEngine::refresh);
    QObject::connect(chatHosts.accountSettings(), &AccountSettings::providersRemoved,
                     &modelRequestSettings, &ModelRequestSettings::removeProviders);
    QObject::connect(&modelRequestSettings, &ModelRequestSettings::selectionConfirmed,
                     chatHosts.accountSettings(), &AccountSettings::confirmModelSelection);
}
AppEnvironment::~AppEnvironment() { platform.releasePortal(); }
bool AppEnvironment::load() {
    installLaunchLinkAccessibility();
    qml.setInitialProperties({{"appTransport", QVariant::fromValue(&transport)}, {"appEngine", QVariant::fromValue(&chat)},
        {"appChatHosts", QVariant::fromValue(&chatHosts)},
        {"appOwnedEngine", QVariant::fromValue(&ownedEngine)},
        {"appModelRequestSettings", QVariant::fromValue(&modelRequestSettings)},
        {"appCatalogMetadata", QVariant::fromValue(&catalogMetadata)},
        {"appConnectionProxy", QVariant::fromValue(&connectionProxy)},
        {"appMcpStdio", QVariant::fromValue(&mcpStdio)},
        {"appAbout", QVariant::fromValue(&about)},
        {"appApprovalNotices", QVariant::fromValue(&approvalNotices)},
        {"appRemote", QVariant::fromValue(&remote)}, {"appDesk", QVariant::fromValue(&desk)},
        {"appSharedTodos", QVariant::fromValue(&sharedTodos)},
        {"appHistory", QVariant::fromValue(&history)},
        {"appPanelPreferences", QVariant::fromValue(&panelPreferences)},
        {"appKeepalivePreferences", QVariant::fromValue(&keepalive)},
        {"appPreferenceMigration", QVariant::fromValue(&preferenceMigration)},
        {"appPlatform", QVariant::fromValue(&platform)}, {"appExtensions", QVariant::fromValue(&extensions)},
        {"appWindowLifetime", QVariant::fromValue(this)},
        {"appHost", QVariant::fromValue(&m_host)}});
    qml.loadFromModule("Gxde.Desktop", "Main");
    auto *window = qobject_cast<QWindow *>(qml.rootObjects().value(0));
    if (!window) return false;
#ifdef Q_OS_WIN
    if (auto *portal = window->findChild<QQuickWindow *>(QStringLiteral("portalWindow")))
        bindWindowsPortalSurface(*portal);
#endif
    platform.bindChatMainWindow(*window);
    chatHosts.bindWindow(*window);
    remote.start();
    return true;
}
void AppEnvironment::activate(const QString &intent) { emit m_host.activated(intent); }
void AppEnvironment::configureWindowClose(const QString &intent) {
    m_launchMode = intent == QStringLiteral("daemon") ? LaunchMode::Daemon : LaunchMode::Interactive;
    QObject::connect(&ownedEngine, &OwnedEngine::changed, this, &AppEnvironment::updateWindowClosePolicy,
                     Qt::UniqueConnection);
    updateWindowClosePolicy();
}
bool AppEnvironment::needsBackgroundProcess() const {
    return !m_quitting && (m_launchMode == LaunchMode::Daemon || ownedEngine.hasProcess());
}
bool AppEnvironment::hideOnClose() const {
    return needsBackgroundProcess() || (!m_quitting && m_launchMode == LaunchMode::Interactive && m_host.trayAvailable());
}
bool AppEnvironment::keepCompactOnClose() const {
    // A connection alone is not a job or an owned process. Check all sessions at the close edge.
    return hideOnClose() || (!m_quitting && chatHosts.hasActiveTurn());
}
void AppEnvironment::updateWindowClosePolicy() {
    // A tray-backed WM close is rejected and hides the surface; it is never a last-window close.
    QGuiApplication::setQuitOnLastWindowClosed(!needsBackgroundProcess());
}
void AppEnvironment::quit() {
    m_quitting = true;
    updateWindowClosePolicy();
    // QApplication::quit() leaves Quick windows open. Close the Portal while its
    // QML owner and bindings are still alive, before tearing down the workspace.
    if (auto *workspace = qobject_cast<QWindow *>(qml.rootObjects().value(0))) {
        if (auto *portal = workspace->findChild<QWindow *>(QStringLiteral("portalWindow")); portal && portal->isVisible())
            portal->close();
        if (workspace->isVisible()) workspace->close();
    }
    QCoreApplication::quit();
}
