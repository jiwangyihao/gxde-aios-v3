#include "AppEnvironment.h"
#include "UiImports.h"
#include <QApplication>
#include <QAccessible>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QFileDialog>
#include <QJSValue>
#include <QTemporaryFile>
#include <QProcess>
#include <QNetworkProxy>
#include <QGuiApplication>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSettings>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>

class ShellTest : public QObject {
    Q_OBJECT
    QTemporaryDir data;
    static void click(QQuickWindow *window, const char *name) {
        auto *item = window->findChild<QQuickItem *>(QString::fromLatin1(name));
        QVERIFY2(item, name); QVERIFY2(item->isVisible() && item->isEnabled(),name);
        QTest::mouseClick(window,Qt::LeftButton,{},item->mapToScene(item->boundingRect().center()).toPoint());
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
            click(main, "connectionButton");
            auto *dialog = main->findChild<QObject *>("settingsDialog");
            auto *option = main->findChild<QQuickItem *>("portalHideOnFullscreen");
            QVERIFY(dialog && option); QTRY_VERIFY(dialog->property("opened").toBool());
            // First launch is opt-in; the next shell sees the choice made in the first one.
            QCOMPARE(option->property("checked").toBool(), launch != 0);
            QCOMPARE(panel->property("hideOnFullscreen").toBool(), launch != 0);
            click(main, "portalHideOnFullscreen");
            const bool enabled = launch == 0;
            QTRY_COMPARE(panel->property("hideOnFullscreen").toBool(), enabled);
            QTRY_VERIFY_WITH_TIMEOUT(QSettings().contains(key) && QSettings().value(key).toBool() == enabled, 2500);
            QTest::keyClick(main, Qt::Key_Escape); QTRY_VERIFY(!dialog->property("visible").toBool());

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
            click(main, "connectionButton");
            auto *dialog = main->findChild<QObject *>("settingsDialog");
            QVERIFY(dialog); QTRY_VERIFY(dialog->property("opened").toBool());
            auto *workspaceSwitch = main->findChild<QQuickItem *>("chatPortalAutoPopup");
            auto *fullscreen = main->findChild<QQuickItem *>("portalHideOnFullscreen");
            QVERIFY(workspaceSwitch && fullscreen);
            QCOMPARE(workspaceSwitch->window(), main);
            for (auto *control : {workspaceSwitch, panelSwitch}) {
                auto *accessible = QAccessible::queryAccessibleInterface(control);
                QVERIFY(accessible);
                QCOMPARE(accessible->role(), QAccessible::CheckBox);
                QCOMPARE(accessible->text(QAccessible::Name), QStringLiteral("拖动时自动弹出传送门"));
                QCOMPARE(control->property("checked").toBool(), launch == 0);
            }
            if (fromPortal) {
                QTRY_COMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(main));
                QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_Escape);
                QTRY_VERIFY(!dialog->property("visible").toBool());
                QVERIFY(panel->isVisible() && panel->property("panelPinned").toBool());
                app.activate("portal");
            }
            auto *control = fromPortal ? panelSwitch : workspaceSwitch;
            auto *owner = fromPortal ? panel : main;
            QVERIFY(control->isVisible() && control->isEnabled());
            control->forceActiveFocus(); QTRY_VERIFY(control->hasActiveFocus());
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
            panel->resize(chosen);
            QVERIFY(QMetaObject::invokeMethod(panel, "hidePanel"));
            QTRY_VERIFY(!panel->isVisible());
            panel->resize(hiddenSize);
            QCoreApplication::processEvents();
            app.activate("portal");
            QTRY_VERIFY(panel->isExposed());
            QCOMPARE(panel->size(), chosen);
            panel->showMaximized();
            QTRY_COMPARE(panel->visibility(), QWindow::Maximized);
            QTRY_VERIFY(panel->size() != chosen);
            QVERIFY(QMetaObject::invokeMethod(panel, "hidePanel"));
            QTRY_VERIFY(!panel->isVisible());
        }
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
        QFileDialog *dialog=nullptr;
        QTRY_VERIFY((dialog=qobject_cast<QFileDialog *>(QApplication::activeModalWidget())) && dialog->isVisible());
        QCOMPARE(dialog->fileMode(),QFileDialog::ExistingFiles);
        QTest::keyClick(dialog,Qt::Key_Escape);
        QTRY_VERIFY(QApplication::activeModalWidget()==nullptr);
        QCOMPARE(editor->property("text").toString(),QStringLiteral("keep this draft"));
        QCOMPARE(chips(),initial);
    }

    void actualWindowsAndDraftTransfer() {
        QStringList warnings;
        auto host = createShellHost(); AppEnvironment app(*host);
        connect(&app.qml,&QQmlEngine::warnings,this,[&warnings](const QList<QQmlError> &errors){for (const auto &e : errors) warnings << e.toString();});
        QVERIFY2(app.load(),qPrintable(warnings.join('\n')));
        auto *main=qobject_cast<QQuickWindow *>(app.qml.rootObjects().first()); QVERIFY(main);
        app.activate("chat"); QTRY_VERIFY(main->isExposed());
        capture(main,"workspace");
        click(main,"connectionButton");
        auto *dialog = main->findChild<QObject *>("settingsDialog"); QVERIFY(dialog);
        QTRY_VERIFY(dialog->property("opened").toBool());
        auto *field=main->findChild<QQuickItem *>("launchUrl"); QVERIFY(field); QTRY_VERIFY(field->isVisible());
        QTest::keyClick(main,Qt::Key_Escape); QTRY_VERIFY(!dialog->property("visible").toBool());
        click(main,"todoButton");
        auto *todo=main->findChild<QQuickWindow *>("todoWindow"); QVERIFY(todo); QTRY_VERIFY(todo->isExposed());
        auto *input=todo->findChild<QQuickItem *>("todoNewText"); QVERIFY(input); input->forceActiveFocus();
        QTest::keyClick(todo,Qt::Key_A); QTest::keyClick(todo,Qt::Key_B); QTest::keyClick(todo,Qt::Key_Return);
        QTRY_COMPARE(app.desk.todos().size(),1); QCOMPARE(app.desk.todos().first().toMap()["text"].toString(),"ab"); capture(todo,"todo"); todo->hide();
        auto ids=app.desk.addAttachments({QVariantMap{{"text","keep exact text"},{"name","原始文本"},{"mime","text/plain"}}}); QCOMPARE(ids.size(),1);
        click(main,"portalButton"); auto *portal=main->findChild<QQuickWindow *>("portalWindow"); QVERIFY(portal); QTRY_VERIFY(portal->isExposed()); capture(portal,"portal");
        QVERIFY(app.desk.askItems(ids,"Inspect without sending"));
        auto *editor=main->findChild<QQuickItem *>("chatInput"); QVERIFY(editor);
        QTRY_VERIFY(editor->property("text").toString().contains("Inspect without sending"));
        QVERIFY(!app.chat.connected()); // This transfer must not prompt implicitly.
        QVERIFY2(warnings.isEmpty(),qPrintable(warnings.join('\n')));
    }
};
int main(int argc, char **argv) {
    const bool forwarding = argc == 3 && QByteArray(argv[1]) == "--forward-todo";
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
    ShellTest test; return QTest::qExec(&test,argc,argv);
}
#include "tst_shell.moc"
