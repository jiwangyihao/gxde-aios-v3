#include "common.h"
#include "desk/DeskStore.h"
#include "extensions/ExtensionHost.h"
#include "platform/PlatformBridge.h"
#include <QApplication>
#include <QDBusConnection>
#include <QDBusConnectionInterface>
#include <QLineEdit>
#include <QQmlApplicationEngine>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSocketNotifier>
#include <QTest>
#include <QtQml/qqmlextensionplugin.h>

Q_IMPORT_QML_PLUGIN(GxdeNativePlugin)
Q_IMPORT_QML_PLUGIN(GxdeDesktopPlugin)

namespace {
QQuickItem *label(QQuickItem *item, const QString &text) {
    if (!item->isVisible()) return nullptr;
    if (item->property("text").toString() == text && item->height() > 0 && item->width() > 0) return item;
    for (auto *child : item->childItems()) if (auto *found = label(child, text)) return found;
    return nullptr;
}
int guard(QApplication &app) {
    QLineEdit field;
    field.setWindowTitle(QStringLiteral("F055 independent foreground editor"));
    field.resize(220, 70); field.show(); field.setFocus();
    QObject::connect(&field, &QLineEdit::textEdited, &app, [&](const QString &text) {
        f055::emitRecord({{"e", "edit"}, {"text", text}, {"hasInputFocus", field.hasFocus()},
            {"isActive", field.isActiveWindow()}, {"windowIsFocus", app.focusWindow() == field.windowHandle()}});
    });
    QSocketNotifier stop(STDIN_FILENO, QSocketNotifier::Read);
    QObject::connect(&stop, &QSocketNotifier::activated, &app, [&] { char c; if (!read(STDIN_FILENO,&c,1)) app.quit(); else app.exit(3); });
    const bool ready = QTest::qWaitFor([&] {
        return field.hasFocus() && field.isActiveWindow() && app.focusWindow() == field.windowHandle();
    }, 5000);
    f055::emitRecord({{"e", "editor-focus"}, {"ready", ready}, {"hasInputFocus", field.hasFocus()},
        {"windowIsFocus", app.focusWindow() == field.windowHandle()}, {"isActive", field.isActiveWindow()}});
    if (!ready) return 4;
    return app.exec();
}
int portal(QApplication &app) {
    app.setOrganizationName(QStringLiteral("GXDE")); app.setApplicationName(QStringLiteral("f055-owned-portal"));
    PlatformBridge bridge;
    DeskStore store;
    ExtensionHost extensions;
    QQmlApplicationEngine qml;
    qml.setInitialProperties({{"store", QVariant::fromValue(&store)}, {"platform", QVariant::fromValue(&bridge)},
                              {"extensions", QVariant::fromValue(&extensions)}});
    qml.loadFromModule("Gxde.Desktop", "PortalWindow");
    auto *w = qobject_cast<QQuickWindow *>(qml.rootObjects().value(0));
    if (!w || w->objectName() != QStringLiteral("portalWindow") || !store.items().isEmpty()) return 2;
    const auto *bus = QDBusConnection::sessionBus().interface();
    if (!bus) return 2;
    const auto owner = bus->isServiceRegistered(QStringLiteral("org.gxde.Portal"));
    const auto services = bus->activatableServiceNames();
    if (!owner.isValid() || !services.isValid()) return 2;
    int shown = 0;
    QObject::connect(w, &QWindow::visibleChanged, &app, [&](bool visible) { if (visible) ++shown; });
    f055::emitRecord({{"e", "ready"}, {"pid", qint64(getpid())}, {"qpa", app.platformName()}, {"visible", w->isVisible()},
        {"watchStatus", bridge.status()}, {"gxdeOwner", owner.value()}, {"gxdeActivatable", services.value().contains("org.gxde.Portal")}});
    int step = 0;
    QSocketNotifier commands(STDIN_FILENO, QSocketNotifier::Read);
    QObject::connect(&commands, &QSocketNotifier::activated, &app, [&] {
        char cmd;
        if (read(STDIN_FILENO, &cmd, 1) != 1) { app.exit(step == 2 ? 0 : 3); return; }
        QVariant returned;
        if (cmd == 'a' && step == 0) {
            ++step;
            // Invoke the compiled business entry, not a fake drag broadcast. No layer/drag protocol is advertised.
            const bool invoked = QMetaObject::invokeMethod(w, "present", Q_RETURN_ARG(QVariant, returned), Q_ARG(QVariant, QVariant(true)));
            f055::emitRecord({{"e", "automatic"}, {"invoked", invoked}, {"boolReturn", returned.metaType().id() == QMetaType::Bool},
                {"returned", returned.toBool()}, {"visible", w->isVisible()}, {"exposed", w->isExposed()}, {"shows", shown},
                {"status", bridge.status()}, {"notice", w->property("noticeText").toString()}, {"automatic", w->property("automaticOpening").toBool()}});
        } else if (cmd == 'm' && step == 1) {
            ++step;
            const QString denied = w->property("noticeText").toString();
            const bool invoked = QMetaObject::invokeMethod(w, "openManual", Q_RETURN_ARG(QVariant, returned));
            QQuickItem *reason = nullptr;
            QTest::qWaitFor([&] { return w->isExposed() && w->isVisible() && !denied.isEmpty() && (reason = label(w->contentItem(), denied)); }, 1800);
            const QRect r = reason ? reason->mapRectToScene(reason->boundingRect()).toAlignedRect() : QRect{};
            f055::emitRecord({{"e", "manual"}, {"invoked", invoked}, {"returned", returned.toBool()}, {"boolReturn", returned.metaType().id() == QMetaType::Bool},
                {"visible", w->isVisible()}, {"exposed", w->isExposed()}, {"shows", shown}, {"manual", !w->property("automaticOpening").toBool()},
                {"reasonLabel", reason ? denied : QString{}}, {"x", r.x()}, {"y", r.y()}, {"w", r.width()}, {"h", r.height()}});
        } else app.exit(3);
    });
    return app.exec();
}
}
int main(int argc, char **argv) {
    if (!f055::isolated(true) || argc != 2) return 64;
    const QByteArray role(argv[1]);
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    if (role == "guard") return guard(app);
    if (role == "portal") return portal(app);
    return 64;
}
