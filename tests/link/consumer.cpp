#include <gxde_platform/theme.h>
#include <gxde_platform/portal.h>
#ifdef GXDE_LINK_NOTIFICATIONS
#include <gxde_platform/notifications.h>
#endif
#include <QGuiApplication>

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    QWindow window;
    auto theme = gxde::platform::createPlatformTheme();
    auto effects = gxde::platform::createWindowEffects();
    auto tasks = gxde::platform::createTaskWindows();
    auto watcher = gxde::platform::createDragWatcher();
    auto overlay = gxde::platform::createOverlayWindow(window);
#ifdef GXDE_LINK_NOTIFICATIONS
    auto notifications = gxde::platform::createNotifications();
    if (!notifications) return 1;
#endif
    return !(theme && effects && tasks && watcher && overlay);
}
