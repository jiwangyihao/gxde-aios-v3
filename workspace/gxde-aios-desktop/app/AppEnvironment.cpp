#include "AppEnvironment.h"
#include <QQmlEngine>
#include <QWindow>

AppEnvironment::AppEnvironment(ShellHost &host) : m_host(host) {
    QObject::connect(&remote, &RemoteController::sessionStateRefreshRequested, &chat, &ChatEngine::refresh);
}
AppEnvironment::~AppEnvironment() { platform.releasePortal(); }
bool AppEnvironment::load() {
    qml.setInitialProperties({{"appTransport", QVariant::fromValue(&transport)}, {"appEngine", QVariant::fromValue(&chat)},
        {"appOwnedEngine", QVariant::fromValue(&ownedEngine)},
        {"appModelRequestSettings", QVariant::fromValue(&modelRequestSettings)},
        {"appConnectionProxy", QVariant::fromValue(&connectionProxy)},
        {"appMcpStdio", QVariant::fromValue(&mcpStdio)},
        {"appAbout", QVariant::fromValue(&about)},
        {"appApprovalNotices", QVariant::fromValue(&approvalNotices)},
        {"appRemote", QVariant::fromValue(&remote)}, {"appDesk", QVariant::fromValue(&desk)},
        {"appHistory", QVariant::fromValue(&history)},
        {"appPanelPreferences", QVariant::fromValue(&panelPreferences)},
        {"appKeepalivePreferences", QVariant::fromValue(&keepalive)},
        {"appPreferenceMigration", QVariant::fromValue(&preferenceMigration)},
        {"appPlatform", QVariant::fromValue(&platform)}, {"appExtensions", QVariant::fromValue(&extensions)},
        {"appHost", QVariant::fromValue(&m_host)}});
    qml.loadFromModule("Gxde.Desktop", "Main");
    auto *window = qobject_cast<QWindow *>(qml.rootObjects().value(0));
    if (!window) return false;
    QObject::connect(&chat, &ChatEngine::approvalPending, window,
        [this, window](const QString &session, const QString &event, quint64 epoch) {
            const bool viewingSession = window->isActive() && window->isVisible()
                && window->visibility() != QWindow::Minimized && chat.selectedSessionId() == session;
            if (!viewingSession) approvalNotices.publish(session, event, epoch);
        });
    remote.start();
    return true;
}
void AppEnvironment::activate(const QString &intent) { emit m_host.activated(intent); }
