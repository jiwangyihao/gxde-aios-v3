#include "AppEnvironment.h"
#include "MascotVectors.h"
#include "PortalServiceFixture.h"
#include "UiImports.h"
#include <QApplication>
#include <QAccessible>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QFileDialog>
#include <QJSValue>
#include <QTemporaryFile>
#include <QPointer>
#include <QProcess>
#include <QNetworkProxy>
#include <QGuiApplication>
#include <QPlatformSurfaceEvent>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QSettings>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <cmath>

namespace {
class SurfaceEvents final : public QObject {
public:
    int destroyed = 0;
protected:
    bool eventFilter(QObject *object, QEvent *event) override {
        if (event->type() == QEvent::PlatformSurface
            && static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType()
                == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed) ++destroyed;
        return QObject::eventFilter(object, event);
    }
};

int exerciseWindowClose(QApplication &application, const QString &mode) {
    application.setOrganizationName("GXDE-Test");
    application.setApplicationName("window-close");
    QQuickStyle::setStyle("Fusion");
    const bool resident = mode.startsWith("daemon-");
    const bool embedded = mode == "embedded-close";
    const bool portalChat = mode == "portal-chat-quit";
    const bool quitDirectly = portalChat || mode == "no-tray-quit" || mode == "daemon-quit";
    const bool quitHidden = mode == "daemon-hidden-quit";
    auto host = createShellHost();
    if (host->trayAvailable()) return 1; // This process uses the private offscreen platform.
    AppEnvironment environment(*host);
    if (!environment.load()) return 1;
    host->installTray();
    if (embedded) {
        application.setQuitOnLastWindowClosed(false);
        environment.transport.logout(); // An external connection change must not take lifetime authority.
    } else {
        environment.configureWindowClose(resident ? QStringLiteral("daemon") : QStringLiteral("chat"));
    }
    auto *main = qobject_cast<QQuickWindow *>(environment.qml.rootObjects().first());
    if (!main) return 1;
    SurfaceEvents surfaces;
    main->installEventFilter(&surfaces);
    QSignalSpy lastClosed(&application, &QGuiApplication::lastWindowClosed);
    bool checked = false;
    const auto require = [&](bool condition, const char *message) {
        if (!condition) {
            qCritical() << mode << message;
            application.exit(1);
        }
        return condition;
    };
    QTimer::singleShot(3000, &application, [&] {
        qCritical() << mode << "did not exit through normal close or explicit Quit";
        application.exit(1);
    });
    bool portalClosedFirst = false;
    if (portalChat) {
        environment.activate("portal");
        auto *portal = main->findChild<QQuickWindow *>("portalWindow");
        if (!portal || !QTest::qWaitForWindowExposed(portal, 1000)) return 1;
        QObject::connect(main, &QWindow::visibleChanged, &surfaces, [&, portal](bool visible) {
            if (!visible) portalClosedFirst = !portal->handle();
        });
    }
    environment.activate("chat");
    QTimer::singleShot(0, main, [&] {
        if (!require(QTest::qWaitForWindowExposed(main, 1000), "window was not exposed")) return;
        auto *workspace = main->findChild<QQuickItem *>("chatWorkspace");
        auto *editor = main->findChild<QQuickItem *>("chatInput");
        if (!require(workspace && editor, "composer was not constructed")) return;
        auto *draft = workspace->property("currentDraft").value<QObject *>();
        editor->forceActiveFocus();
        for (const auto key : {Qt::Key_D, Qt::Key_R, Qt::Key_A, Qt::Key_F, Qt::Key_T})
            QTest::keyClick(main, key);
        if (!require(draft && editor->property("text").toString() == "draft", "draft was not typed")) return;
        if (quitDirectly) {
            checked = true;
            emit host->quitRequested();
            return;
        }
        auto *surface = main->handle();
        if (!require(surface, "native surface was not created")) return;
        const auto id = main->winId();
        const bool accepted = main->close();
        if (!resident) {
            checked = require(accepted && !main->isVisible() && !main->handle()
                && surfaces.destroyed == 1 && lastClosed.size() == 1,
                "ordinary close did not destroy the native surface");
            if (embedded && checked) {
                checked = false;
                // An accidental last-window quit must run before this explicit Quit.
                QTimer::singleShot(25, main, [&] {
                    checked = true;
                    emit host->quitRequested();
                });
            }
            return; // In configured no-tray mode only Qt's last-window policy may end the process.
        }
        if (!require(!accepted && main->visibility() == QWindow::Hidden
            && main->handle() == surface && surfaces.destroyed == 0 && lastClosed.isEmpty(),
            "resident close did not hide the existing surface")) return;
        QTimer::singleShot(0, main, [&, workspace, editor, draft, surface, id] {
            if (!quitHidden) {
                environment.activate("chat");
                if (!require(QTest::qWaitForWindowExposed(main, 1000), "window did not reopen")) return;
            }
            if (!require(main->handle() == surface && main->winId() == id
                && surfaces.destroyed == 0 && lastClosed.isEmpty()
                && environment.qml.rootObjects().first() == main
                && workspace->property("currentDraft").value<QObject *>() == draft
                && editor->property("text").toString() == "draft",
                "resident close lost the native surface, view, or volatile draft")) return;
            checked = true;
            emit host->quitRequested();
        });
    });
    const int result = application.exec();
    if (portalChat && (!portalClosedFirst || surfaces.destroyed != 1)) {
        qCritical() << mode << "Quit did not release the Portal then the workspace before QML teardown";
        return 1;
    }
    return result == 0 && checked ? 0 : 1;
}
}

class ShellTest : public QObject {
    Q_OBJECT
    QTemporaryDir data;
    static QQuickItem *visibleItem(QQuickWindow *window, const QString &name) {
        QList<QQuickItem *> pending{window->contentItem()};
        while (!pending.isEmpty()) {
            auto *item = pending.takeLast();
            if (!item->isVisible()) continue;
            if (item->objectName() == name) return item;
            pending.append(item->childItems());
        }
        return nullptr;
    }
    static bool visibleText(QQuickWindow *window, const QString &text) {
        QList<QQuickItem *> pending{window->contentItem()};
        while (!pending.isEmpty()) {
            auto *item = pending.takeLast();
            if (!item->isVisible()) continue;
            if (item->property("text").toString() == text) return true;
            pending.append(item->childItems());
        }
        return false;
    }
    static void click(QQuickWindow *window, const char *name) {
        auto *item = visibleItem(window, QString::fromLatin1(name));
        QVERIFY2(item, name); QVERIFY2(item->isVisible() && item->isEnabled(),name);
        QTest::mouseClick(window,Qt::LeftButton,{},item->mapToScene(item->boundingRect().center()).toPoint());
    }
    static void selectDesktopMenuAction(QQuickWindow *window, const char *name) {
        selectMenuAction(window, "desktopMenuButton", "desktopMenu", name);
    }
    static void selectSidebarMenuAction(QQuickWindow *window, const char *name) {
        if (!visibleItem(window, QStringLiteral("chatNavigation"))) {
            click(window, "toggleChatNavigation");
            QSignalSpy frame(window, &QQuickWindow::frameSwapped);
            window->update();
            QTRY_VERIFY(!frame.isEmpty());
        }
        selectMenuAction(window, "sidebarMore", "sidebarMoreMenu", name);
    }
    static void selectMenuAction(QQuickWindow *window, const char *opener, const char *menuName, const char *name) {
        auto *menu = window->findChild<QObject *>(QString::fromLatin1(menuName));
        QVERIFY(menu && !menu->property("visible").toBool());
        click(window, opener);
        QTRY_VERIFY(menu->property("opened").toBool());
        auto *item = menu->findChild<QQuickItem *>(QString::fromLatin1(name));
        QVERIFY2(item && item->isVisible() && item->isEnabled() && item->window(), name);
        auto *accessible = QAccessible::queryAccessibleInterface(item);
        QVERIFY(accessible);
        QCOMPARE(accessible->role(), QAccessible::MenuItem);
        QTest::mouseClick(item->window(), Qt::LeftButton, {}, item->mapToScene(item->boundingRect().center()).toPoint());
        QTRY_VERIFY(!menu->property("visible").toBool());
    }
    static void selectDesktopIntegration(QQuickWindow *dialog) {
        QQuickItem *navigation = nullptr;
        QTRY_VERIFY((navigation = visibleItem(dialog, QStringLiteral("settingsNavigation")))
                    && navigation->hasActiveFocus());
        QTest::keyClick(dialog, Qt::Key_Down);
        QTRY_COMPARE(dialog->property("selectedGroup").toString(), QStringLiteral("desktop"));
    }
    static void tabToSetting(QQuickWindow *dialog, QQuickItem *control) {
        QQuickItem *navigation = nullptr;
        QTRY_VERIFY((navigation = visibleItem(dialog, QStringLiteral("settingsNavigation"))) && navigation->hasActiveFocus());
        for (int i = 0; !control->hasActiveFocus() && i < 64; ++i)
            QTest::keyClick(dialog, Qt::Key_Tab);
        QCOMPARE(dialog->activeFocusItem(), control);
    }
    static void verifyDesktopMenuFocus(QQuickWindow *window) {
        auto *opener = window->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        QVERIFY(opener);
        QTRY_VERIFY(opener->hasActiveFocus());
    }
    static void capture(QQuickWindow *window, const QString &name) {
        QImage image;
        QTRY_VERIFY(!(image=window->grabWindow()).isNull());
        const auto dir = qEnvironmentVariable("GXDE_CAPTURE_DIR");
        if (!dir.isEmpty()) { QVERIFY(QDir().mkpath(dir)); QVERIFY(image.save(dir+"/"+name+".png")); }
    }
private slots:
    void initTestCase() {
        QVERIFY(data.isValid()); qputenv("XDG_DATA_HOME", data.path().toUtf8());
        QCoreApplication::setOrganizationName("GXDE-Test"); QCoreApplication::setApplicationName("shell-"+QFileInfo(data.path()).fileName());
        QQuickStyle::setStyle("Fusion");
    }
    void init() {
        QSettings settings;
        settings.clear(); settings.sync();
        QCOMPARE(settings.status(), QSettings::NoError);
    }
    void compactManualSizePreference_data() {
        QTest::addColumn<QSize>("saved");
        QTest::newRow("absent") << QSize();
        QTest::newRow("saved-940x720") << QSize(940, 720);
        QTest::newRow("previously-migrated-size") << QSize(803, 527);
    }
    void compactManualSizePreference() {
        QFETCH(QSize, saved);
        QSettings prefs;
        const QString key = QStringLiteral("panel/manualSize");
        if (saved.isValid()) { prefs.setValue(key, saved); prefs.sync(); }
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(main);
        auto *portal = main->findChild<QQuickWindow *>("portalWindow");
        QVERIFY(portal);
        QCOMPARE(portal->property("preferredManualSize").toSize(), saved);
        QCOMPARE(prefs.contains(key), saved.isValid());
        if (saved.isValid()) QCOMPARE(prefs.value(key).toSize(), saved);
    }
    void titleMenuUsesActualOpeningGesture() {
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate("chat");
        auto *window = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        QVERIFY(window);
        QTRY_VERIFY(window->isExposed() && window->isActive());
        auto *menu = window->findChild<QObject *>("desktopMenu");
        auto *opener = visibleItem(window, "desktopMenuButton");
        auto *first = window->findChild<QQuickItem *>("settingsMenuItem");
        QPointer<QQuickWindow> settings;
        QVERIFY(menu && opener && first);
        QVERIFY(!window->findChild<QQuickWindow *>("settingsDialog"));

        // A mouse press on the already keyboard-focused opener is still a pointer open.
        opener->forceActiveFocus(Qt::TabFocusReason);
        click(window, "desktopMenuButton");
        QTRY_VERIFY(menu->property("opened").toBool());
        QCOMPARE(menu->property("currentIndex").toInt(), -1);
        QVERIFY(!first->property("highlighted").toBool());
        QTest::mouseMove(window, first->mapToScene(first->boundingRect().center()).toPoint());
        QTRY_VERIFY(first->property("highlighted").toBool());
        QTest::keyClick(window, Qt::Key_Escape);
        verifyDesktopMenuFocus(window);
        QVERIFY(!window->findChild<QQuickWindow *>("settingsDialog"));

        for (auto key : {Qt::Key_Space, Qt::Key_Return}) {
            QTest::mouseMove(window, opener->mapToScene(opener->boundingRect().center()).toPoint());
            QTest::keyClick(window, key);
            QTRY_VERIFY(menu->property("opened").toBool());
            QTRY_VERIFY(first->hasActiveFocus() && first->property("highlighted").toBool());
            QTest::keyClick(window, Qt::Key_Down);
            QTRY_COMPARE(menu->property("currentIndex").toInt(), 1);
            QTest::keyClick(window, Qt::Key_Up);
            QTRY_VERIFY(first->hasActiveFocus());
            QTest::keyClick(window, key);
            QQuickWindow *opened = nullptr;
            QTRY_VERIFY((opened = window->findChild<QQuickWindow *>("settingsDialog"))
                        && opened->isActive() && opened->isExposed());
            if (settings) QCOMPARE(opened, settings.data());
            else settings = opened;
            QVERIFY(!settings->property("fromChatConnection").toBool());
            QTest::keyClick(settings, Qt::Key_Escape);
            QTRY_VERIFY(settings && !settings->isVisible());
            QVERIFY(settings);
            QCOMPARE(window->findChild<QQuickWindow *>("settingsDialog"), settings.data());
            verifyDesktopMenuFocus(window);
        }
    }
    void settingsShortcutCreatesOnceAndReturnsToEditor() {
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate("chat");
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        QTRY_VERIFY(main && main->isActive() && main->isExposed());
        QVERIFY(!main->findChild<QQuickWindow *>("settingsDialog"));
        auto *editor = visibleItem(main, "chatInput");
        QVERIFY(editor && editor->isEnabled());
        editor->forceActiveFocus(Qt::TabFocusReason);
        for (auto key : {Qt::Key_D, Qt::Key_R, Qt::Key_A, Qt::Key_F, Qt::Key_T})
            QTest::keyClick(main, key);
        QPointer<QQuickWindow> settings;
        for (int opening = 0; opening < 2; ++opening) {
            QTRY_VERIFY(editor->hasActiveFocus());
            QTest::keyClick(main, Qt::Key_Comma, Qt::ControlModifier);
            QQuickWindow *opened = nullptr;
            QTRY_VERIFY((opened = main->findChild<QQuickWindow *>("settingsDialog"))
                        && opened->isActive() && opened->isExposed());
            if (settings) QCOMPARE(opened, settings.data());
            else settings = opened;
            QVERIFY(!settings->property("fromChatConnection").toBool());
            QQuickItem *navigation = nullptr;
            QTRY_VERIFY((navigation = visibleItem(settings, QStringLiteral("settingsNavigation")))
                        && navigation->hasActiveFocus());
            QTest::keyClick(settings, Qt::Key_Escape);
            QTRY_VERIFY(settings && !settings->isVisible() && main->isActive());
            QTRY_COMPARE(main->activeFocusItem(), editor);
            QCOMPARE(editor->property("text").toString(), QStringLiteral("draft"));
        }
    }
    void manualPreferenceFailureUsesVisibleOwner_data() {
        QTest::addColumn<bool>("openSettings");
        QTest::newRow("before-first-settings") << false;
        QTest::newRow("inside-settings") << true;
    }
    void manualPreferenceFailureUsesVisibleOwner() {
        QFETCH(bool, openSettings);
        QSettings preferences;
        preferences.setValue("panel/hideOnFullscreen", false);
        preferences.sync();
        QCOMPARE(preferences.status(), QSettings::NoError);
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate("chat");
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        QTRY_VERIFY(main && main->isActive() && main->isExposed());
        QVERIFY(!main->findChild<QQuickWindow *>("settingsDialog"));
        QQuickWindow *owner = main;
        if (openSettings) {
            QTest::keyClick(main, Qt::Key_Comma, Qt::ControlModifier);
            QTRY_VERIFY((owner = main->findChild<QQuickWindow *>("settingsDialog"))
                        && owner->isActive() && owner->isExposed());
        }
        const auto path = preferences.fileName();
        const auto permissions = QFile::permissions(path);
        const auto restore = qScopeGuard([&] { QFile::setPermissions(path, permissions); });
        QVERIFY(QFile::setPermissions(path, QFileDevice::ReadOwner));
        app.panelPreferences.setHideOnFullscreen(true);
        QTRY_VERIFY(visibleText(owner, QStringLiteral("全屏隐藏偏好未能保存。")));
        QVERIFY(!app.panelPreferences.hideOnFullscreen());
        QVERIFY(!QSettings().value("panel/hideOnFullscreen").toBool());
        if (!openSettings) QVERIFY(!main->findChild<QQuickWindow *>("settingsDialog"));
        capture(owner, openSettings ? "lazy-save-failure-settings" : "lazy-save-failure-chat");
        if (openSettings) owner->close();
    }
    void appearanceMenuKeepsExactlyOneSchemeChecked() {
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate("chat");
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        QVERIFY(main);
        QTRY_VERIFY(main->isExposed());
        auto *desktopMenu = main->findChild<QObject *>("desktopMenu");
        auto *menu = main->findChild<QObject *>("appearanceMenu");
        auto *dialog = main->findChild<QQuickWindow *>("chatAppearanceDialog");
        QVERIFY(desktopMenu && menu && dialog);
        const QStringList modes{"system", "light", "dark"};
        const QStringList labels{tr("跟随系统"), tr("浅色"), tr("深色")};
        QList<QQuickItem *> choices;
        for (const auto &label : labels) {
            QQuickItem *choice = nullptr;
            for (auto *item : menu->findChildren<QQuickItem *>()) {
                if (item->property("checkable").toBool() && item->property("text").toString() == label) {
                    QVERIFY(!choice);
                    choice = item;
                }
            }
            QVERIFY2(choice, qPrintable(label));
            choices.append(choice);
        }
        const auto openChoices = [&] {
            click(main, "desktopMenuButton");
            QTRY_VERIFY(desktopMenu->property("opened").toBool());
            QCOMPARE(desktopMenu->property("currentIndex").toInt(), -1);
            QTest::keyClick(main, Qt::Key_Down);
            QCOMPARE(desktopMenu->property("currentIndex").toInt(), 0);
            QTest::keyClick(main, Qt::Key_Down);
            QTest::keyClick(main, Qt::Key_Right);
            QTRY_VERIFY(menu->property("opened").toBool());
        };
        int selected = 0;
        for (const int next : {0, 1, 1, 2, 2, 0, 0}) {
            openChoices();
            for (int i = 0; i < choices.size(); ++i)
                QCOMPARE(choices[i]->property("checked").toBool(), i == selected);
            auto *item = choices[next];
            QVERIFY(item->isVisible() && item->isEnabled() && item->window());
            QTest::mouseClick(item->window(), Qt::LeftButton, {}, item->mapToScene(item->boundingRect().center()).toPoint());
            QTRY_VERIFY(!desktopMenu->property("visible").toBool());
            QCOMPARE(dialog->property("scheme").toString(), modes[next]);
            selected = next;
        }
        openChoices();
        for (int i = 0; i < choices.size(); ++i)
            QCOMPARE(choices[i]->property("checked").toBool(), i == selected);
    }
    void singleInstanceForwardsIntent() {
        auto primary = createShellHost(); QString error;
        QCOMPARE(primary->start("chat",error),ShellHost::Start::Primary);
        QSignalSpy forwarded(primary.get(),&ShellHost::activated);
        QProcess child;
        child.start(QCoreApplication::applicationFilePath(), {"--forward-todo",QCoreApplication::applicationName()});
        QVERIFY(child.waitForStarted());
        QTRY_COMPARE_WITH_TIMEOUT(child.state(),QProcess::NotRunning,3500);
        QCOMPARE(child.exitCode(),0); QCOMPARE(forwarded.size(),1);
        QCOMPARE(forwarded.first().first().toString(),QStringLiteral("todo"));
    }
    void singleInstanceForwardsIntentUnderLongTmpdir() {
#ifndef Q_OS_UNIX
        QSKIP("Unix domain socket sun_path limit applies to Unix hosts.");
#else
        const QString longTmp = data.filePath(
            QStringLiteral("long-tmpdir-segment-0123456789/nested-segment-0123456789/extra-segment-0123456789"));
        QVERIFY(QDir().mkpath(longTmp));
        QVERIFY2(longTmp.toUtf8().size() > 90, qPrintable(longTmp));
        const QByteArray previousTmp = qgetenv("TMPDIR");
        const bool hadTmp = qEnvironmentVariableIsSet("TMPDIR");
        const auto restoreTmp = qScopeGuard([&] {
            if (hadTmp) qputenv("TMPDIR", previousTmp);
            else qunsetenv("TMPDIR");
        });
        qputenv("TMPDIR", longTmp.toUtf8());
        QVERIFY2(QDir::tempPath().toUtf8().size() > 90, qPrintable(QDir::tempPath()));
        auto primary = createShellHost(); QString error;
        QCOMPARE(primary->start("chat", error), ShellHost::Start::Primary);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QSignalSpy forwarded(primary.get(), &ShellHost::activated);
        QProcess child;
        child.start(QCoreApplication::applicationFilePath(), {"--forward-todo", QCoreApplication::applicationName()});
        QVERIFY(child.waitForStarted());
        QTRY_COMPARE_WITH_TIMEOUT(child.state(), QProcess::NotRunning, 3500);
        QCOMPARE(child.exitCode(), 0); QCOMPARE(forwarded.size(), 1);
        QCOMPARE(forwarded.first().first().toString(), QStringLiteral("todo"));
#endif
    }
    void mainWindowCloseLifecycle_data() {
        QTest::addColumn<QString>("mode");
        for (const char *mode : {"no-tray-close", "no-tray-quit", "portal-chat-quit", "daemon-close", "daemon-quit", "daemon-hidden-quit", "embedded-close"})
            QTest::newRow(mode) << QString::fromLatin1(mode);
    }
    void mainWindowCloseLifecycle() {
        QFETCH(QString, mode);
        QProcess child;
        child.start(QCoreApplication::applicationFilePath(), {"--window-close", mode});
        QVERIFY(child.waitForStarted());
        QTRY_COMPARE_WITH_TIMEOUT(child.state(), QProcess::NotRunning, 5000);
        const auto diagnostics = child.readAllStandardError();
        QCOMPARE(child.exitStatus(), QProcess::NormalExit);
        QVERIFY2(child.exitCode() == 0, diagnostics.constData());
    }
    void reopenedPortalCloseShortcut() {
        const auto previous = QGuiApplication::quitOnLastWindowClosed();
        const auto restore = qScopeGuard([previous] { QGuiApplication::setQuitOnLastWindowClosed(previous); });
        for (const bool resident : {false, true}) {
            auto host = createShellHost();
            AppEnvironment app(*host);
            QVERIFY(app.load());
            app.configureWindowClose(resident ? QStringLiteral("daemon") : QStringLiteral("portal"));
            auto *portal = app.qml.rootObjects().first()->findChild<QQuickWindow *>("portalWindow");
            QVERIFY(portal);
            app.activate("portal");
            QTRY_VERIFY(portal->isExposed());
            auto *surface = portal->handle();
            QTest::keyClick(portal, Qt::Key_Escape);
            QTRY_VERIFY(!portal->isVisible());
            QCOMPARE(portal->handle(), surface);
            app.activate("portal");
            QTRY_VERIFY(portal->isExposed());
            QTest::keyClick(portal, Qt::Key_W, Qt::ControlModifier);
            QTRY_VERIFY(!portal->isVisible());
            QCOMPARE(portal->handle(), resident ? surface : nullptr);
        }
    }
    void unavailableKeepaliveDoesNotClaimActivation() {
#ifndef Q_OS_LINUX
        QSKIP("The keepalive setting is Linux-only.");
#else
        const auto path = qgetenv("PATH");
        const bool hadPath = qEnvironmentVariableIsSet("PATH");
        const auto restore = qScopeGuard([&] {
            if (hadPath) qputenv("PATH", path);
            else qunsetenv("PATH");
        });
        qputenv("PATH", data.path().toUtf8()); // No scheduler is installed in this private directory.
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.keepalive.setEnabled(true));
        QVERIFY(app.keepalive.enabled()); // A saved request is not an active capability.
        QVERIFY(!app.keepalive.available());
        QVERIFY(app.load());
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(main);
        app.activate("chat");
        QTRY_VERIFY(main->isExposed());
        selectDesktopMenuAction(main, "settingsMenuItem");
        QQuickWindow *dialog = nullptr;
        QTRY_VERIFY((dialog = main->findChild<QQuickWindow *>("settingsDialog")) && dialog->isExposed());
        auto *option = visibleItem(dialog, "desktopKeepalive");
        auto *hint = visibleItem(dialog, "desktopKeepaliveHint");
        auto *start = visibleItem(dialog, "ownedEngineStart");
        QVERIFY(option && hint && start);
        QVERIFY(start->isEnabled());
        selectDesktopIntegration(dialog);
        auto *fullscreen = visibleItem(dialog, QStringLiteral("portalHideOnFullscreen"));
        auto *popup = visibleItem(dialog, QStringLiteral("chatPortalAutoPopup"));
        QVERIFY(fullscreen && popup);
        const auto rowLeft = fullscreen->mapToScene(QPointF()).x();
        for (auto *box : {fullscreen, popup, option}) {
            auto *indicator = box->property("indicator").value<QQuickItem *>();
            QVERIFY(indicator && indicator->isVisible() && indicator->width() > 0);
            QCOMPARE(box->mapToScene(QPointF()).x(), rowLeft);
            QCOMPARE(indicator->mapToScene(QPointF()).x(), rowLeft);
        }
        QVERIFY(!option->isEnabled());
        QVERIFY(!option->property("checked").toBool());
        QVERIFY(!hint->property("text").toString().isEmpty());
        QCOMPARE(hint->property("text").toString(), app.keepalive.unavailableReason());
        QVERIFY(!start->isEnabled());
#endif
    }

    void fullscreenPreferencePersistsIndependentlyOfPanelPin() {
        const auto key = QStringLiteral("panel/hideOnFullscreen");
        for (int launch = 0; launch < 2; ++launch) {
            auto host = createShellHost();
            AppEnvironment app(*host);
            QVERIFY(app.load());
            auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
            QVERIFY(main);
            auto *panel = main->findChild<QQuickWindow *>("portalWindow");
            QVERIFY(panel);
            app.activate("chat"); QTRY_VERIFY(main->isExposed());
            selectDesktopMenuAction(main, "settingsMenuItem");
            QQuickWindow *dialog = nullptr;
            QTRY_VERIFY((dialog = main->findChild<QQuickWindow *>("settingsDialog"))
                        && dialog->isActive() && dialog->isExposed());
            QCOMPARE(dialog->transientParent(), main);
            selectDesktopIntegration(dialog);
            QQuickItem *option = nullptr;
            QTRY_VERIFY((option = visibleItem(dialog, QStringLiteral("portalHideOnFullscreen"))));
            // First launch is opt-in; the next shell sees the choice made in the first one.
            QCOMPARE(option->property("checked").toBool(), launch != 0);
            QCOMPARE(panel->property("hideOnFullscreen").toBool(), launch != 0);
            tabToSetting(dialog, option);
            QTest::keyClick(dialog, Qt::Key_Space);
            const bool enabled = launch == 0;
            QTRY_COMPARE(panel->property("hideOnFullscreen").toBool(), enabled);
            QTRY_VERIFY_WITH_TIMEOUT(QSettings().contains(key) && QSettings().value(key).toBool() == enabled, 2500);
            QTest::keyClick(dialog, Qt::Key_Escape); QTRY_VERIFY(!dialog->isVisible());
            verifyDesktopMenuFocus(main);

            app.activate("portal"); QTRY_VERIFY(panel->isExposed());
            QVERIFY(!panel->property("panelPinned").toBool()); // Neither manual opening nor a previous pin sets it.
            const auto items = app.desk.items();
            click(panel, "portalPanelPinned"); QTRY_VERIFY(panel->property("panelPinned").toBool());
            QCOMPARE(app.desk.items(), items);
            if (launch == 1) {
                QTest::keyClick(panel, Qt::Key_Escape);
                QTRY_VERIFY(!panel->isVisible());
                QVERIFY(!panel->property("panelPinned").toBool());
            }
        }
    }

    void portalAutoPopupControlsSharePreference_data() {
        QTest::addColumn<bool>("fromPortal");
        QTest::newRow("workspace-control") << false;
        QTest::newRow("portal-control") << true;
    }
    void portalAutoPopupControlsSharePreference() {
        QFETCH(bool, fromPortal);
        const auto key = QStringLiteral("portal/enabled");
        const auto fullscreenKey = QStringLiteral("panel/hideOnFullscreen");
        QSettings settings;
        QVERIFY(!settings.contains(key));
        settings.setValue(fullscreenKey, true); settings.sync();
        QCOMPARE(settings.status(), QSettings::NoError);
        for (int launch = 0; launch < 2; ++launch) {
            auto host = createShellHost(); AppEnvironment app(*host);
            QVERIFY(app.load());
            auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
            QVERIFY(main);
            auto *panel = main->findChild<QQuickWindow *>("portalWindow");
            QVERIFY(panel);
            app.activate("portal"); QTRY_VERIFY(panel->isExposed());
            auto *panelSwitch = panel->findChild<QQuickItem *>("portalAutoPopupSwitch");
            QVERIFY(panelSwitch);
            QCOMPARE(panelSwitch->window(), panel);
            QVERIFY(!panel->property("panelPinned").toBool());
            click(panel, "portalPanelPinned");
            QTRY_VERIFY(panel->property("panelPinned").toBool());
            app.activate("chat"); QTRY_VERIFY(main->isExposed());
            selectDesktopMenuAction(main, "settingsMenuItem");
            QQuickWindow *dialog = nullptr;
            QTRY_VERIFY((dialog = main->findChild<QQuickWindow *>("settingsDialog"))
                        && dialog->isActive() && dialog->isExposed());
            selectDesktopIntegration(dialog);
            QQuickItem *workspaceSwitch = nullptr, *fullscreen = nullptr;
            QTRY_VERIFY((workspaceSwitch = visibleItem(dialog, QStringLiteral("chatPortalAutoPopup"))));
            QTRY_VERIFY((fullscreen = visibleItem(dialog, QStringLiteral("portalHideOnFullscreen"))));
            QCOMPARE(workspaceSwitch->window(), dialog);
            for (auto *control : {workspaceSwitch, panelSwitch}) {
                auto *accessible = QAccessible::queryAccessibleInterface(control);
                QVERIFY(accessible);
                QCOMPARE(accessible->role(), QAccessible::CheckBox);
                QCOMPARE(accessible->text(QAccessible::Name), QStringLiteral("拖动时自动弹出传送门"));
                QCOMPARE(control->property("checked").toBool(), launch == 0);
            }
            if (fromPortal) {
                QTRY_COMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(dialog));
                QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_Escape);
                QTRY_VERIFY(!dialog->property("visible").toBool());
                verifyDesktopMenuFocus(main);
                QVERIFY(panel->isVisible() && panel->property("panelPinned").toBool());
                app.activate("portal");
                click(panel, "deskMoreFactoryActions");
                QTRY_VERIFY(panelSwitch->isVisible());
            }
            auto *control = fromPortal ? panelSwitch : workspaceSwitch;
            auto *owner = fromPortal ? panel : dialog;
            QVERIFY(control->isVisible() && control->isEnabled());
            if (fromPortal) {
                control->forceActiveFocus(Qt::TabFocusReason);
                QTRY_VERIFY(control->hasActiveFocus());
            } else {
                tabToSetting(dialog, workspaceSwitch);
            }
            QTest::keyClick(owner, Qt::Key_Space); // Exercise the visible checkbox, not a settings-file write.
            const bool enabled = launch != 0;
            QTRY_COMPARE(workspaceSwitch->property("checked").toBool(), enabled);
            QTRY_COMPARE(panelSwitch->property("checked").toBool(), enabled);
            QTRY_VERIFY(QSettings().contains(key) && QSettings().value(key).toBool() == enabled);
            QVERIFY(panel->isVisible() && panel->isExposed());
            QVERIFY(panel->property("panelPinned").toBool());
            QVERIFY(fullscreen->property("checked").toBool());
            QVERIFY(panel->property("hideOnFullscreen").toBool());
            QVERIFY(QSettings().value(fullscreenKey).toBool());
            QVERIFY(!app.chat.connected());
            // The next fresh AppEnvironment must read the value saved by this control.
        }
    }

#ifdef Q_OS_WIN
    void windowsPortalGridRebindsOnAccessChange() {
        if (QGuiApplication::platformName() != QStringLiteral("windows"))
            QSKIP("Requires an isolated Windows desktop (-platform windows)");
        PlatformBridge next;
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *panel = app.qml.rootObjects().first()->findChild<QQuickWindow *>("portalWindow");
        QVERIFY(panel);
        app.activate("portal");
        QVERIFY(QTest::qWaitForWindowExposed(panel));
        QVERIFY(app.platform.available());
        auto *staging = visibleItem(panel, "deskStagingDrop");
        QVERIFY(staging && visibleItem(panel, "deskGridEntry"));
        QSignalSpy visibility(panel, &QWindow::visibleChanged);

        // Rebind to a real bridge before its first enumeration, then refresh it in place.
        QVERIFY(!next.available());
        QVERIFY(panel->setProperty("platform", QVariant::fromValue(&next)));
        QVERIFY(!visibleItem(panel, "deskWindowGrid"));
        QVERIFY(staging->isVisible());
        QVERIFY(panel->setProperty("stagingOnly", true));
        next.refreshWindows();
        QVERIFY(next.available());
        QVERIFY(!visibleItem(panel, "deskWindowGrid"));
        QVERIFY(staging->isVisible());
        QVERIFY(panel->setProperty("stagingOnly", false));
        QTRY_VERIFY(visibleItem(panel, "deskGridEntry"));
        QCOMPARE(visibleItem(panel, "deskStagingDrop"), staging);
        QVERIFY(staging->width() > 0 && staging->height() > 0);
        QVERIFY(visibility.isEmpty() && panel->isExposed() && !panel->property("automaticOpening").toBool());
    }
#endif

    void portalRemembersNormalClientSize() {
        const QSize chosen(764, 603), hiddenSize(736, 573);
        for (int launch = 0; launch < 2; ++launch) {
            auto host = createShellHost();
            AppEnvironment app(*host);
            QVERIFY(app.load());
            auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
            QVERIFY(main);
            auto *panel = main->findChild<QQuickWindow *>("portalWindow");
            QVERIFY(panel);
            app.activate("portal");
            QTRY_VERIFY(panel->isExposed());
            if (launch == 1) {
                QCOMPARE(panel->size(), chosen);
                return;
            }
            // Exposure queues the initial content fit. Simulate a user resize only
            // after that presentation, but still hide immediately after resizing.
            QSignalSpy frames(panel, &QQuickWindow::frameSwapped);
            panel->update();
            QTRY_VERIFY(!frames.isEmpty());
            panel->resize(chosen);
            QVERIFY(QMetaObject::invokeMethod(panel, "hidePanel", Q_ARG(QVariant, false), Q_ARG(QVariant, false)));
            QTRY_VERIFY(!panel->isVisible());
            panel->resize(hiddenSize);
            QCoreApplication::processEvents();
            app.activate("portal");
            QTRY_VERIFY(panel->isExposed());
            QCOMPARE(panel->size(), chosen);
            panel->showMaximized();
            QTRY_COMPARE(panel->visibility(), QWindow::Maximized);
            QTRY_VERIFY(panel->size() != chosen);
            QVERIFY(QMetaObject::invokeMethod(panel, "hidePanel", Q_ARG(QVariant, false), Q_ARG(QVariant, false)));
            QTRY_VERIFY(!panel->isVisible());
        }
    }

    void artworkLicenseKeyboard() {
        QFile vectors(QStringLiteral(GXDE_CONTRACTS_DIR "/mascot/conformance.json"));
        QVERIFY(vectors.open(QIODevice::ReadOnly));
        const auto suite = QJsonDocument::fromJson(vectors.readAll()).object();
        MascotVectors::Install pack(suite, {});
        QVERIFY2(pack.error.isEmpty(), qPrintable(pack.error));
        // Repeat only the approved notice in this temporary pack to exercise a multi-page document.
        QFile notice(QDir(pack.pack).filePath(QStringLiteral("licenses/light.txt")));
        QVERIFY(notice.open(QIODevice::ReadWrite));
        const QByteArray paragraph = notice.readAll();
        QVERIFY(!paragraph.isEmpty());
        const QByteArray tail = paragraph.repeated(23);
        QCOMPARE(notice.write(tail), tail.size());
        notice.close();
        const QString original = QString::fromUtf8(paragraph + tail);

        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate(QStringLiteral("chat"));
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(main);
        QTRY_VERIFY(main->isExposed());
        app.extensions.setMascotDirectory(pack.root);
        app.extensions.setDarkTheme(false);
        app.extensions.setMascotEnabled(true);
        app.extensions.selectMascot(pack.manifest.value("id").toString());
        QCOMPARE(app.extensions.mascotLicenseText(), original);
        emit app.extensions.pageRequested(QStringLiteral("plugins"));
        QQuickWindow *settings = nullptr;
        QTRY_VERIFY((settings = main->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")))
                    && settings->isExposed());
        auto *opener = visibleItem(settings, QStringLiteral("artworkLicenseButton"));
        QVERIFY(opener);
        tabToSetting(settings, opener);
        QTest::keyClick(settings, Qt::Key_Space);
        QTRY_VERIFY(QGuiApplication::focusWindow() && QGuiApplication::focusWindow()->transientParent() == settings);
        auto *license = qobject_cast<QQuickWindow *>(QGuiApplication::focusWindow());
        QVERIFY(license);
        QTRY_VERIFY(license->activeFocusItem() && license->activeFocusItem()->property("readOnly").toBool());
        auto *text = license->activeFocusItem();
        auto *accessible = QAccessible::queryAccessibleInterface(text);
        QVERIFY(accessible && accessible->state().readOnly && !accessible->state().editable);
        QCOMPARE(accessible->text(QAccessible::Value), original);
        auto *identity = visibleItem(license, QStringLiteral("artworkLicenseIdentity"));
        QVERIFY(identity);
        const auto art = pack.manifest.value("assets").toObject().value("light").toObject();
        const auto caption = identity->property("text").toString();
        QVERIFY(caption.contains(pack.manifest.value("name").toString()));
        for (const auto *field : {"author", "license"})
            QVERIFY2(caption.contains(art.value(field).toString()), field);
        auto *viewport = text->parentItem();
        while (viewport && !viewport->property("contentY").isValid()) viewport = viewport->parentItem();
        QVERIFY(viewport && viewport->property("contentHeight").toReal() > viewport->height());
        const auto scrollY = [viewport] { return viewport->property("contentY").toReal(); };
        const qreal top = scrollY();
        QTest::keyClick(license, Qt::Key_PageDown);
        QTRY_VERIFY(scrollY() > top + 1);
        QTest::keyClick(license, Qt::Key_PageUp);
        QTRY_VERIFY(qAbs(scrollY() - top) < 1);

        QTest::keySequence(license, QKeySequence(QKeySequence::SelectAll));
        QTest::keySequence(license, QKeySequence(QKeySequence::Copy));
        QCOMPARE(QGuiApplication::clipboard()->text(), original);
        QTest::keyClick(license, Qt::Key_X);
        QCOMPARE(text->property("text").toString(), original);
        auto *copy = visibleItem(license, QStringLiteral("artworkLicenseCopy"));
        QVERIFY(copy);
        QTest::keyClick(license, Qt::Key_Tab);
        QTRY_VERIFY(copy->hasActiveFocus());
        QGuiApplication::clipboard()->setText(QStringLiteral("before copying the license"));
        QTest::keyClick(license, Qt::Key_Space);
        QTRY_COMPARE(QGuiApplication::clipboard()->text().toUtf8(), original.toUtf8());
        QTest::keyClick(license, Qt::Key_Backtab);
        QTRY_VERIFY(text->hasActiveFocus());

        QTest::keyClick(license, Qt::Key_Home, Qt::ControlModifier);
        QTRY_VERIFY(qAbs(scrollY() - top) < 1);
        auto *bar = visibleItem(license, QStringLiteral("artworkLicenseScrollBar"));
        QVERIFY(bar);
        auto *thumb = bar->property("contentItem").value<QQuickItem *>();
        QVERIFY(thumb);
        const QPoint grab = thumb->mapToScene(thumb->boundingRect().center()).toPoint();
        const QPoint bottom = bar->mapToScene(QPointF(bar->width() / 2, bar->height() - 1)).toPoint();
        QTest::mousePress(license, Qt::LeftButton, {}, grab);
        QTest::mouseMove(license, (grab + bottom) / 2);
        QTest::mouseMove(license, bottom);
        QTest::mouseRelease(license, Qt::LeftButton, {}, bottom);
        QTRY_VERIFY(viewport->property("atYEnd").toBool());
        QTest::keyClick(license, Qt::Key_Escape);
        QTRY_VERIFY(!license->isVisible());
        QTRY_VERIFY(settings->isActive() && settings->activeFocusItem() == opener);
    }

    void mascotSettingsDarkContrastAndLiveTheme() {
        const auto verifyContrast = [](const QColor &background, const QColor &ink) {
            QVERIFY(background.isValid() && ink.isValid());
            const auto luminance = [](const QColor &c) {
                const auto linear = [](double v) { return v <= 0.04045 ? v / 12.92 : std::pow((v + 0.055) / 1.055, 2.4); };
                return 0.2126 * linear(c.redF()) + 0.7152 * linear(c.greenF()) + 0.0722 * linear(c.blueF());
            };
            const double a = luminance(background), b = luminance(ink);
            const double ratio = (std::max(a, b) + 0.05) / (std::min(a, b) + 0.05);
            QVERIFY2(ratio >= 4.5, qPrintable(QStringLiteral("%1 on %2: %3").arg(ink.name(), background.name()).arg(ratio)));
        };
        QFile vectors(QStringLiteral(GXDE_CONTRACTS_DIR "/mascot/conformance.json"));
        QVERIFY(vectors.open(QIODevice::ReadOnly));
        const auto suite = QJsonDocument::fromJson(vectors.readAll()).object();
        // Like the released pair, different artwork records share one multi-page notice.
        const QJsonObject darkPatch{{"licenseFile", "licenses/light.txt"}};
        const QJsonObject patch{{"assets", QJsonObject{{"dark", darkPatch}}}};
        MascotVectors::Install pack(suite, {{"manifestPatch", patch}});
        QVERIFY2(pack.error.isEmpty(), qPrintable(pack.error));
        QFile notice(QDir(pack.pack).filePath(QStringLiteral("licenses/light.txt")));
        QVERIFY(notice.open(QIODevice::ReadWrite));
        const auto tail = notice.readAll().repeated(20);
        QCOMPARE(notice.write(tail), tail.size());
        notice.close();

        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate(QStringLiteral("chat"));
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(main);
        QTRY_VERIFY(main->isExposed());
        auto *appearance = main->findChild<QObject *>(QStringLiteral("chatAppearanceDialog"));
        QVERIFY(appearance);
        const auto setScheme = [appearance](const char *mode) {
            QVERIFY(QMetaObject::invokeMethod(appearance, "choose", Q_ARG(QVariant, QString::fromLatin1(mode))));
        };
        const auto restore = qScopeGuard([&] { setScheme("system"); });
        setScheme("light");
        app.extensions.setMascotDirectory(pack.root);
        app.extensions.setMascotEnabled(true);
        app.extensions.selectMascot(pack.manifest.value("id").toString());
        emit app.extensions.pageRequested(QStringLiteral("plugins"));
        QQuickWindow *settings = nullptr;
        QTRY_VERIFY((settings = main->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")))
                    && settings->isExposed());
        auto *combo = visibleItem(settings, QStringLiteral("mascotPackChoice"));
        QVERIFY(combo);
        tabToSetting(settings, combo);
        auto *popup = combo->property("popup").value<QObject *>();
        QVERIFY(popup);
        for (bool dark : {false, true}) {
            setScheme(dark ? "dark" : "light");
            QTRY_COMPARE(app.extensions.darkTheme(), dark);
            QTest::keyClick(settings, Qt::Key_Space);
            QTRY_VERIFY(popup->property("visible").toBool());
            auto *list = popup->property("contentItem").value<QQuickItem *>();
            QVERIFY(list);
            // Navigate away without changing the saved pack. ListView delegates are visual children.
            for (int index : {1, 0}) {
                if (!index) QTest::keyClick(settings, Qt::Key_Up);
                QTRY_COMPARE(combo->property("highlightedIndex").toInt(), index);
                QCOMPARE(combo->property("currentIndex").toInt(), 1);
                QQuickItem *row = nullptr;
                QTRY_VERIFY((row = list->property("currentItem").value<QQuickItem *>()) && row->isVisible());
                auto *label = row->property("contentItem").value<QQuickItem *>();
                auto *background = row->property("background").value<QQuickItem *>();
                QVERIFY(label && background);
                verifyContrast(background->property("color").value<QColor>(), label->property("color").value<QColor>());
            }
            QTest::keyClick(settings, Qt::Key_Escape);
            QTRY_VERIFY(!popup->property("visible").toBool() && combo->hasActiveFocus());
        }

        setScheme("light");
        QTRY_VERIFY(!app.extensions.darkTheme());
        auto *opener = visibleItem(settings, QStringLiteral("artworkLicenseButton"));
        QVERIFY(opener);
        QTest::keyClick(settings, Qt::Key_Tab);
        QTRY_VERIFY(opener->hasActiveFocus());
        QTest::keyClick(settings, Qt::Key_Space);
        QTRY_VERIFY(QGuiApplication::focusWindow() && QGuiApplication::focusWindow()->transientParent() == settings);
        auto *license = qobject_cast<QQuickWindow *>(QGuiApplication::focusWindow());
        QVERIFY(license);
        QCOMPARE(license->objectName(), QStringLiteral("artworkLicenseDialog"));
        QTRY_VERIFY(license->isExposed() && license->activeFocusItem() && license->activeFocusItem()->property("readOnly").toBool());
        QCOMPARE(license->modality(), Qt::WindowModal);
        auto *close = visibleItem(license, QStringLiteral("artworkLicenseClose"));
        QVERIFY(close);
        QCOMPARE(close->property("text").toString(), QCoreApplication::translate("MascotLicenseDialog", "关闭"));
        auto *text = license->activeFocusItem();
        auto *viewport = text->parentItem();
        while (viewport && !viewport->property("contentY").isValid()) viewport = viewport->parentItem();
        QVERIFY(viewport);
        auto *identity = visibleItem(license, QStringLiteral("artworkLicenseIdentity"));
        QVERIFY(identity);
        const qreal top = viewport->property("originY").toReal();
        for (bool dark : {false, true}) {
            setScheme(dark ? "dark" : "light");
            QTRY_COMPARE(app.extensions.darkTheme(), dark);
            const auto art = pack.manifest.value("assets").toObject().value(dark ? "dark" : "light").toObject();
            QTRY_VERIFY(identity->property("text").toString().contains(art.value("author").toString()));
            QTRY_VERIFY(qAbs(viewport->property("contentY").toReal() - top) <= 1);
            verifyContrast(text->property("selectionColor").value<QColor>(), text->property("selectedTextColor").value<QColor>());
            QTest::keyClick(license, Qt::Key_PageDown);
            QTRY_VERIFY(viewport->property("contentY").toReal() > top + 1);
        }
        QTest::keyClick(license, Qt::Key_Escape);
        QTRY_VERIFY(!license->isVisible());
        QTRY_VERIFY(settings->isActive() && settings->activeFocusItem() == opener);
    }

    void duplicateAttachmentActionsIdentifyTheirDraftPosition() {
        QTemporaryDir files;
        QVERIFY(files.isValid());
        QVariantList attachments;
        for (const auto &folder : {QStringLiteral("alpha"), QStringLiteral("bravo")}) {
            QVERIFY(QDir(files.path()).mkdir(folder));
            QFile file(files.filePath(folder + "/report.txt"));
            QVERIFY(file.open(QIODevice::WriteOnly));
            QCOMPARE(file.write(folder.toUtf8()), 5);
            attachments.append(QVariantMap{{"url", QUrl::fromLocalFile(file.fileName())}, {"name", "report.txt"}});
        }
        auto host = createShellHost(); AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first()); QVERIFY(win);
        app.activate("chat"); QTRY_VERIFY(win->isExposed());
        auto *workspace = win->findChild<QQuickItem *>("chatWorkspace"); QVERIFY(workspace);
        QVERIFY(QMetaObject::invokeMethod(workspace, "compose", Q_ARG(QVariant, QStringLiteral("draft")),
                                          Q_ARG(QVariant, attachments)));
        auto checkActions = [&](int index, const QString &label) {
            const auto check = [&](const QString &prefix, QAccessible::Role role, const QString &expected) {
                auto *control = visibleItem(win, prefix + QString::number(index));
                QVERIFY(control);
                auto *accessible = QAccessible::queryAccessibleInterface(control);
                QVERIFY(accessible);
                QCOMPARE(accessible->role(), role);
                QCOMPARE(accessible->text(QAccessible::Name), expected);
            };
            check("previewChatAttachment_", QAccessible::Button, QStringLiteral("预览草稿附件：") + label);
            check("removeChatAttachment_", QAccessible::Button, QStringLiteral("移除附件 ") + label);
            check("allowOriginalAttachment_", QAccessible::CheckBox, QStringLiteral("允许上传原件：") + label);
        };
        QTRY_VERIFY(visibleItem(win, "previewChatAttachment_1"));
        checkActions(0, QStringLiteral("第 1 项，共 2 项，report.txt"));
        checkActions(1, QStringLiteral("第 2 项，共 2 项，report.txt"));
        auto *remove = visibleItem(win, "removeChatAttachment_0"); QVERIFY(remove);
        remove->forceActiveFocus(Qt::TabFocusReason);
        QTest::keyClick(win, Qt::Key_Space);
        QTRY_VERIFY(!visibleItem(win, "previewChatAttachment_1"));
        checkActions(0, QStringLiteral("report.txt"));
    }

    void attachmentPreviewReturnsToItsSource() {
        QTemporaryDir files;
        QVERIFY(files.isValid());
        const QString picture = files.filePath("first.png"), note = files.filePath("second.txt"), bad = files.filePath("not-an-image.png");
        QImage pixels(32, 16, QImage::Format_RGB32);
        pixels.fill(QColor(32, 116, 184));
        QVERIFY(pixels.save(picture));
        const QString text = QStringLiteral("<b>local only</b> · 第二项\n").repeated(160) + QStringLiteral("last line Ω");
        const auto write = [](const QString &path, const QByteArray &bytes) {
            QFile file(path);
            return file.open(QIODevice::WriteOnly | QIODevice::Truncate) && file.write(bytes) == bytes.size() && file.flush();
        };
        QVERIFY(write(note, text.toUtf8()));
        QVERIFY(write(bad, "Ordinary text, not a decodable PNG."));
        QVariantList filesSelected;
        for (const auto &path : {picture, note, bad})
            filesSelected.append(QVariantMap{{"url", QUrl::fromLocalFile(path)}, {"name", QFileInfo(path).fileName()}});
        auto host = createShellHost(); AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first()); QVERIFY(win);
        win->resize(win->minimumWidth(), win->minimumHeight());
        app.activate("chat"); QTRY_VERIFY(win->isExposed() && win->isActive());
        auto *workspace = win->findChild<QQuickItem *>("chatWorkspace"); QVERIFY(workspace);
        QVERIFY(QMetaObject::invokeMethod(workspace,"compose", Q_ARG(QVariant,QStringLiteral("keep my draft")), Q_ARG(QVariant,filesSelected)));
        auto *editor = workspace->findChild<QQuickItem *>("chatInput"); QVERIFY(editor);
        auto *draft = workspace->property("currentDraft").value<QObject *>(); QVERIFY(draft);
        auto *dialog = win->findChild<QQuickWindow *>("chatAttachmentPreview"); QVERIFY(dialog);
        QCOMPARE(dialog->transientParent(), win);
        const auto visible = [win](const QString &name) { return visibleItem(win, name); };
        const auto previewItem = [dialog](const QString &name) { return visibleItem(dialog, name); };
        const auto open = [&](int index, Qt::Key key) {
            const auto name = QStringLiteral("previewChatAttachment_%1").arg(index);
            QQuickItem *button = nullptr;
            QTRY_VERIFY((button = visible(name)));
            for (int i = 0; !button->hasActiveFocus() && i < 64; ++i) QTest::keyClick(win, Qt::Key_Tab);
            QVERIFY2(button->hasActiveFocus(), qPrintable(name));
            QCOMPARE(QAccessible::queryAccessibleInterface(button)->role(), QAccessible::Button);
            QTest::keyClick(win, key);
            QTRY_VERIFY(dialog->isActive() && dialog->isExposed());
        };
        auto closeTo = [&](QQuickItem *target) {
            QVERIFY(target);
            QTest::keyClick(dialog, Qt::Key_Escape);
            QTRY_VERIFY(!dialog->property("visible").toBool());
            QTRY_VERIFY(target->hasActiveFocus());
            QCOMPARE(win->activeFocusItem(), target);
            QVERIFY(win->isActive() && !QApplication::activeModalWidget());
            QCOMPARE(editor->property("text").toString(), QStringLiteral("keep my draft"));
        };
        const auto chips = [draft] { return draft->property("attachments").value<QJSValue>().toVariant().toList(); };
        const auto initial = chips(); QCOMPARE(initial.size(), 3);
        auto *second = visible("previewChatAttachment_1"); QVERIFY(second);
        open(1, Qt::Key_Return);
        auto *body = previewItem("originalPreviewText"); QVERIFY(body && body->hasActiveFocus());
        QCOMPARE(body->property("text").toString(), text);
        QCOMPARE(body->property("textFormat").toInt(), int(Qt::PlainText));
        QVERIFY(body->property("readOnly").toBool());
        QVERIFY(!previewItem("originalPreviewImage"));
        QTest::keyClick(dialog, Qt::Key_X);
        QCOMPARE(body->property("text").toString(), text);
        auto *viewport = body->parentItem();
        while (viewport && !viewport->property("contentY").isValid()) viewport = viewport->parentItem();
        QVERIFY(viewport);
        QTRY_VERIFY(viewport->property("contentHeight").toReal() > viewport->height());
        const auto caretInView = [&] {
            return viewport->boundingRect().contains(body->mapRectToItem(
                viewport, body->property("cursorRectangle").toRectF()).center());
        };
        QTRY_VERIFY(caretInView());
        const auto initialY = viewport->property("contentY").toReal();
        QTest::keyClick(dialog, Qt::Key_End, Qt::ControlModifier);
        QTRY_COMPARE(body->property("cursorPosition").toInt(), text.size());
        QTRY_VERIFY(viewport->property("contentY").toReal() > initialY);
        QTRY_VERIFY(caretInView());
        QTest::keyClick(dialog, Qt::Key_Home, Qt::ControlModifier);
        QTRY_COMPARE(body->property("cursorPosition").toInt(), 0);
        QTRY_COMPARE(viewport->property("contentY").toReal(), initialY);
        closeTo(second);

        open(0, Qt::Key_Space);
        auto *image = previewItem("originalPreviewImage"); QVERIFY(image && image->property("ready").toBool());
        QVERIFY(image->property("details").toString().contains(QStringLiteral("32 × 16")));
        QVERIFY(!previewItem("originalPreviewText"));
        closeTo(visible("previewChatAttachment_0"));
        open(2, Qt::Key_Enter);
        QVERIFY(!previewItem("originalPreviewImage") && !previewItem("originalPreviewText"));
        auto *notice = previewItem("attachmentPreviewDetails"); QVERIFY(notice);
        QCOMPARE(notice->property("text").toString(), initial[2].toMap().value("fileError").toString());
        QVERIFY(!notice->property("text").toString().isEmpty());
        closeTo(visible("previewChatAttachment_2"));
        QCOMPARE(chips(), initial);

        // A different file with the same name and length must not silently replace the selected original.
        auto replacement = text.toUtf8(); replacement[0] = '!';
        QVERIFY(write(note, replacement));
        open(1, Qt::Key_Space);
        QVERIFY(!previewItem("originalPreviewImage") && !previewItem("originalPreviewText"));
        notice = previewItem("attachmentPreviewDetails"); QVERIFY(notice);
        QVERIFY(notice->property("text").toString().contains("SHA-256"));
        closeTo(second);
        QVERIFY(write(note, text.toUtf8()));
        open(1, Qt::Key_Return);
        body = previewItem("originalPreviewText"); QVERIFY(body);
        QCOMPARE(body->property("text").toString(), text);
        QCOMPARE(body->property("cursorPosition").toInt(), 0);
        QPointer<QQuickItem> removed = second;
        QVERIFY(QMetaObject::invokeMethod(draft, "removeAttachment", Q_ARG(QVariant, 1)));
        QTRY_VERIFY(removed.isNull());
        closeTo(editor);
        QCOMPARE(chips(), QVariantList({initial[0], initial[2]}));
        QVERIFY(!draft->property("submitting").toBool());
    }

    void cancelledDirectPickerPreservesDraft() {
        QTemporaryFile note(data.filePath("chosen-XXXXXX.txt"));
        QVERIFY(note.open()); QVERIFY(note.write("existing body") == 13); note.close();
        auto host = createShellHost(); AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first()); QVERIFY(main);
        app.activate("chat"); QTRY_VERIFY(main->isExposed());
        auto *workspace = main->findChild<QQuickItem *>("chatWorkspace"); QVERIFY(workspace);
        const QVariantMap item{{"url",QUrl::fromLocalFile(note.fileName())},{"name",QFileInfo(note.fileName()).fileName()}};
        QVERIFY(QMetaObject::invokeMethod(workspace,"compose",Q_ARG(QVariant,QStringLiteral("keep this draft")),Q_ARG(QVariant,QVariantList{item})));
        auto *editor = workspace->findChild<QQuickItem *>("chatInput"); QVERIFY(editor);
        auto *draft = workspace->property("currentDraft").value<QObject *>(); QVERIFY(draft);
        auto chips = [draft] { return draft->property("attachments").value<QJSValue>().toVariant().toList(); };
        const auto initial = chips(); QCOMPARE(initial.size(),1);
        QCOMPARE(initial.first().toMap().value("deliveryMode").toString(),QStringLiteral("inline-text"));
        click(main,"addChatAttachment");
        auto *pick = main->findChild<QQuickItem *>("pickChatAttachment");
        QVERIFY(pick);
        QTRY_VERIFY(pick->isVisible() && pick->window());
        QTest::mouseClick(pick->window(), Qt::LeftButton, {},
                          pick->mapToScene(pick->boundingRect().center()).toPoint());
        QFileDialog *dialog=nullptr;
        QTRY_VERIFY((dialog=qobject_cast<QFileDialog *>(QApplication::activeModalWidget())) && dialog->isVisible());
        QCOMPARE(dialog->fileMode(),QFileDialog::ExistingFiles);
        QTest::keyClick(dialog,Qt::Key_Escape);
        QTRY_VERIFY(QApplication::activeModalWidget()==nullptr);
        QCOMPARE(editor->property("text").toString(),QStringLiteral("keep this draft"));
        QCOMPARE(chips(),initial);
    }

    void connectionSettingsReturnToActiveHost() {
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate("chat");
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        QVERIFY(main);
        QTRY_VERIFY(main->isExposed());
        auto *original = visibleItem(main, "connectionButton");
        QVERIFY(original);
        QVERIFY(!main->findChild<QQuickWindow *>("settingsDialog"));
        click(main, "connectionButton");
        QQuickWindow *dialog = nullptr;
        QTRY_VERIFY((dialog = main->findChild<QQuickWindow *>("settingsDialog"))
                    && dialog->isActive() && dialog->isExposed());
        QVERIFY(dialog->property("fromChatConnection").toBool());
        click(dialog, "addChatHost");
        QQuickItem *current = nullptr;
        QTRY_VERIFY((current = visibleItem(main, "connectionButton")) && current != original);
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible() && main->isActive());
        QTRY_COMPARE(main->activeFocusItem(), current);
        QTest::keyClick(main, Qt::Key_Space);
        QTRY_VERIFY(dialog->isActive() && dialog->isExposed());
        QCOMPARE(main->findChild<QQuickWindow *>("settingsDialog"), dialog);
        QVERIFY(dialog->property("fromChatConnection").toBool());
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible() && main->isActive());
        QTest::keyClick(main, Qt::Key_Comma, Qt::ControlModifier);
        QTRY_VERIFY(dialog->isActive() && dialog->isExposed());
        QCOMPARE(main->findChild<QQuickWindow *>("settingsDialog"), dialog);
        QVERIFY(!dialog->property("fromChatConnection").toBool());
        dialog->close();
    }

    void todoRowDescriptionPreservesLiteralId() {
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate("todo");
        auto *todo = app.qml.rootObjects().constFirst()->findChild<QQuickWindow *>("todoWindow");
        QVERIFY(todo);
        QTRY_VERIFY(todo->isExposed());
        auto *list = todo->findChild<QQuickItem *>("todoList");
        QVERIFY(list);
        const QVariantMap item{{"id", "task%2"}, {"revision", 1}, {"text", "Example"}, {"done", false}};
        QVERIFY(list->setProperty("model", QVariantList{item}));
        QQuickItem *row = nullptr;
        QTRY_VERIFY((row = list->property("currentItem").value<QQuickItem *>()));
        auto *accessible = QAccessible::queryAccessibleInterface(row);
        QVERIFY(accessible);
        QCOMPARE(accessible->text(QAccessible::Description), QStringLiteral("ID=task%2; revision=1"));
    }

    void actualWindowsAndDraftTransfer() {
        QStringList warnings;
        auto host = createShellHost(); AppEnvironment app(*host);
        connect(&app.qml,&QQmlEngine::warnings,this,[&warnings](const QList<QQmlError> &errors){for (const auto &e : errors) warnings << e.toString();});
        QVERIFY2(app.load(),qPrintable(warnings.join('\n')));
        auto *main=qobject_cast<QQuickWindow *>(app.qml.rootObjects().first()); QVERIFY(main);
        app.activate("chat"); QTRY_VERIFY(main->isExposed());
        capture(main,"workspace");
        selectDesktopMenuAction(main, "settingsMenuItem");
        QQuickWindow *dialog = nullptr;
        QTRY_VERIFY((dialog = main->findChild<QQuickWindow *>("settingsDialog"))
                    && dialog->isActive() && dialog->isExposed());
        QTRY_VERIFY(visibleItem(dialog, QStringLiteral("launchUrl")));
        QTest::keyClick(dialog, Qt::Key_Escape); QTRY_VERIFY(!dialog->isVisible());
        verifyDesktopMenuFocus(main);
        selectSidebarMenuAction(main, "todoSidebarButton");
        auto *todo=main->findChild<QQuickWindow *>("todoWindow"); QVERIFY(todo); QTRY_VERIFY(todo->isExposed());
        QTest::keyClick(todo, Qt::Key_N, Qt::ControlModifier);
        auto *input=todo->findChild<QQuickItem *>("todoNewText"); QVERIFY(input);
        QTRY_VERIFY(input->isVisible() && input->hasActiveFocus());
        QTest::keyClick(todo,Qt::Key_A); QTest::keyClick(todo,Qt::Key_B); QTest::keyClick(todo,Qt::Key_Return);
        QVERIFY(!app.sharedTodos.ready());
        QCOMPARE(input->property("text").toString(),QStringLiteral("ab"));
        QVERIFY(app.sharedTodos.todos().isEmpty()); capture(todo,"todo"); todo->hide();
        QTemporaryDir portalHome;
        QVERIFY(portalHome.isValid());
        PortalTestSession service(portalHome.path()); service.bind(app.desk);
        const auto ids = PortalTest::stage(app.desk, {QVariantMap{{"text","keep exact text"},{"name","原始文本"},{"mime","text/plain"}}});
        QCOMPARE(ids.size(), 1);
        selectSidebarMenuAction(main, "portalSidebarButton");
        auto *portal=main->findChild<QQuickWindow *>("portalWindow"); QVERIFY(portal); QTRY_VERIFY(portal->isExposed()); capture(portal,"portal");
        QVERIFY(app.desk.askItems(ids,"Inspect without sending"));
        auto *editor=main->findChild<QQuickItem *>("chatInput"); QVERIFY(editor);
        QTRY_VERIFY(editor->property("text").toString().contains("Inspect without sending"));
        QVERIFY(!app.chat.connected()); // This transfer must not prompt implicitly.
        QVERIFY2(warnings.isEmpty(),qPrintable(warnings.join('\n')));
    }
};
int main(int argc, char **argv) {
    const bool forwarding = argc == 3 && QByteArray(argv[1]) == "--forward-todo";
    const bool windowClose = argc == 3 && QByteArray(argv[1]) == "--window-close";
    QTemporaryDir environment;
    if (!environment.isValid()) return 1;
    if (!forwarding) {
        for (const char *name : {"HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                                 "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_DIRS"}) {
            const QString path = environment.filePath(QString::fromLatin1(name));
            if (!QDir().mkpath(path) || !QFile::setPermissions(path, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner))
                return 1;
            qputenv(name, path.toUtf8());
        }
        const QByteArray privateBus = ("unix:path=" + environment.filePath("bus")).toUtf8();
        qputenv("DBUS_SESSION_BUS_ADDRESS", privateBus);
        qputenv("DBUS_SYSTEM_BUS_ADDRESS", privateBus);
    }
    for (const char *name : {"DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "GXDE_DSH_LAUNCH_URL"})
        qunsetenv(name);
    qputenv("QT_QPA_PLATFORM", "offscreen");
    qputenv("QT_QUICK_BACKEND", "software");
    qputenv("QT_QUICK_CONTROLS_STYLE", "Fusion");
    // The offscreen platform has no mouse hover hint, unlike a desktop pointer seat.
    qputenv("QT_QUICK_CONTROLS_HOVER_ENABLED", "1");
    QSettings::setDefaultFormat(QSettings::IniFormat);
    for (auto scope : {QSettings::UserScope, QSettings::SystemScope})
        QSettings::setPath(QSettings::IniFormat, scope, qEnvironmentVariable("XDG_CONFIG_HOME"));
    QApplication app(argc,argv);
    // Keep accidental Qt network requests away from real endpoints, including in the forwarding child.
    QNetworkProxy::setApplicationProxy(QNetworkProxy(QNetworkProxy::HttpProxy, QStringLiteral("127.0.0.1"), 0));
    if (forwarding) {
        app.setOrganizationName("GXDE-Test"); app.setApplicationName(QString::fromUtf8(argv[2]));
        auto secondary = createShellHost(); QString error;
        return secondary->start("todo",error)==ShellHost::Start::Forwarded ? 0 : 1;
    }
    if (windowClose) return exerciseWindowClose(app, QString::fromUtf8(argv[2]));
    ShellTest test; return QTest::qExec(&test,argc,argv);
}
#include "tst_shell.moc"
