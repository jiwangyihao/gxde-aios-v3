#include "AppEnvironment.h"
#include "UiImports.h"
#include <QApplication>
#include <QDialogButtonBox>
#include <QDir>
#include <QFile>
#include <QFileDialog>
#include <QFileInfo>
#include <QPushButton>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QSettings>
#include <QTemporaryDir>
#include <QTest>

class MigrationTest : public QObject {
    Q_OBJECT
    QTemporaryDir root;
    QString source;
    const QString panelKey = QStringLiteral("panel/hideOnFullscreen");

    void preview(AppEnvironment &app, bool fromSettings = false) {
        QVERIFY(app.load());
        app.activate("chat");
        auto *window = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(window); QTRY_VERIFY(window->isExposed());
        QVERIFY(!window->findChild<QQuickWindow *>("settingsDialog"));
        auto *migration = window->findChild<QQuickWindow *>("preferenceMigrationDialog");
        QVERIFY(migration);
        QCOMPARE(migration->transientParent(), window);
        QQuickWindow *owner = window;
        if (fromSettings) {
            QTest::keyClick(window, Qt::Key_Comma, Qt::ControlModifier);
            QTRY_VERIFY((owner = window->findChild<QQuickWindow *>("settingsDialog"))
                        && owner->isActive() && owner->isExposed());
            QTRY_COMPARE(migration->transientParent(), owner);
        }
        app.preferenceMigration.choose(owner);
        QFileDialog *dialog = nullptr;
        QTRY_VERIFY((dialog = qobject_cast<QFileDialog *>(QApplication::activeModalWidget())) && dialog->isVisible());
        QCOMPARE(dialog->fileMode(), QFileDialog::ExistingFile);
        dialog->selectFile(source);
        auto *buttons = dialog->findChild<QDialogButtonBox *>(); QVERIFY(buttons);
        auto *open = buttons->button(QDialogButtonBox::Open); QVERIFY(open);
        QTRY_VERIFY(open->isEnabled()); QTest::mouseClick(open, Qt::LeftButton);
        QTRY_VERIFY(!app.preferenceMigration.choosing());
        QVERIFY(app.preferenceMigration.capacityNotice());
        QTRY_VERIFY(migration->isExposed());
        QCOMPARE(migration->transientParent(), owner);
    }
private slots:
    void initTestCase() {
        QVERIFY(root.isValid());
        qputenv("HOME", QFile::encodeName(root.path()));
        qputenv("XDG_CONFIG_HOME", QFile::encodeName(root.filePath("config")));
        qputenv("XDG_DATA_HOME", QFile::encodeName(root.filePath("data")));
        QCoreApplication::setOrganizationName("GXDE-Preference-Test");
        QQuickStyle::setStyle("Fusion");
        source = root.filePath("selected copy.ini");
        QVERIFY(QFile::copy(QStringLiteral(GXDE_PREFERENCE_FIXTURE), source));
    }
    void init() { QCoreApplication::setApplicationName(QString::fromLatin1(QTest::currentTestFunction())); }

    void targetSavedFalseAfterPreviewIsNotOverwritten() {
        auto host = createShellHost(); AppEnvironment app(*host);
        preview(app);
        QVERIFY(app.preferenceMigration.panelEligible()); QVERIFY(app.preferenceMigration.todoEligible());
        QVERIFY(!QSettings().contains(panelKey)); // Loading Main/preview must not materialize its default.
        app.panelPreferences.setHideOnFullscreen(true);
        app.panelPreferences.setHideOnFullscreen(false);
        QVERIFY(QSettings().contains(panelKey)); QVERIFY(!QSettings().value(panelKey).toBool());
        app.preferenceMigration.apply(true, true);
        QVERIFY(app.preferenceMigration.finished());
        QCOMPARE(app.preferenceMigration.panelReason(), QStringLiteral("目标已有不同设置，已保留"));
        QCOMPARE(app.preferenceMigration.todoReason(), QStringLiteral("已迁移"));
        QVERIFY(!app.panelPreferences.hideOnFullscreen()); QVERIFY(!QSettings().value(panelKey).toBool());
        QVERIFY(!app.desk.todoOnTop()); QVERIFY(!DeskStore().todoOnTop());
    }

    void readOnlyPanelDoesNotRollBackOrMisreportTodo() {
        QSettings settings; settings.setValue("unrelated/keep", QStringLiteral("unchanged")); settings.sync();
        QCOMPARE(settings.status(), QSettings::NoError);
        const auto path = settings.fileName();
        // File-permission test for native file-backed settings only, not registry/preferences domains.
        if (!QFileInfo(path).isFile()) QSKIP("Platform settings are not a native file");
        auto host = createShellHost(); AppEnvironment app(*host); preview(app);
        QVERIFY(app.preferenceMigration.panelEligible()); QVERIFY(app.preferenceMigration.todoEligible());
        const auto permissions = QFile::permissions(path);
        QVERIFY(QFile::setPermissions(path, QFileDevice::ReadOwner));
        app.preferenceMigration.apply(true, true);
        QVERIFY(QFile::setPermissions(path, permissions));
        QCOMPARE(app.preferenceMigration.panelReason(), QStringLiteral("写入失败"));
        QCOMPARE(app.preferenceMigration.todoReason(), QStringLiteral("已迁移"));
        QVERIFY(!QSettings().contains(panelKey)); QCOMPARE(QSettings().value("unrelated/keep").toString(), QStringLiteral("unchanged"));
        QVERIFY(!DeskStore().todoOnTop());
    }
    void previewFromSettingsReturnsToItsOwner() {
        auto host = createShellHost(); AppEnvironment app(*host);
        preview(app, true);
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        auto *settings = main->findChild<QQuickWindow *>("settingsDialog");
        auto *migration = main->findChild<QQuickWindow *>("preferenceMigrationDialog");
        QVERIFY(settings && migration);
        QCOMPARE(migration->transientParent(), settings);
        auto *cancel = migration->findChild<QQuickItem *>("cancelPreferenceMigration");
        QTRY_VERIFY(cancel && cancel->hasActiveFocus());
        QTest::keyClick(migration, Qt::Key_Space);
        QTRY_VERIFY(!migration->isVisible() && settings->isActive());
        QVERIFY(!QSettings().contains(panelKey));
        QCOMPARE(main->findChild<QQuickWindow *>("settingsDialog"), settings);
        QTest::keyClick(settings, Qt::Key_Escape);
        QTRY_VERIFY(!settings->isVisible() && main->isActive());
    }

    void keyboardCanReadLastNoticeBeforeApplying() {
        const QFont previous = QApplication::font();
        const auto restoreFont = qScopeGuard([previous] { QApplication::setFont(previous); });
        QFont large = previous;
        large.setPointSize(30);
        QApplication::setFont(large);

        auto host = createShellHost(); AppEnvironment app(*host); preview(app);
        auto *dialog = app.qml.rootObjects().first()->findChild<QQuickWindow *>(QStringLiteral("preferenceMigrationDialog"));
        QVERIFY(dialog);
        QTRY_VERIFY(dialog->isExposed());
        auto *notice = dialog->findChild<QQuickItem *>(QStringLiteral("migrationCapacityNotice"));
        auto *panel = dialog->findChild<QQuickItem *>(QStringLiteral("migrateFullscreenChoice"));
        auto *todo = dialog->findChild<QQuickItem *>(QStringLiteral("migrateTodoChoice"));
        auto *apply = dialog->findChild<QQuickItem *>(QStringLiteral("applySelectedPreferences"));
        auto *close = dialog->findChild<QQuickItem *>(QStringLiteral("cancelPreferenceMigration"));
        QVERIFY(notice && panel && todo && apply && close);
        auto *view = notice->parentItem();
        while (view && !view->property("contentY").isValid()) view = view->parentItem();
        QVERIFY(view);
        const auto fullyVisible = [view](QQuickItem *item) {
            const auto bounds = item->mapRectToItem(view, item->boundingRect());
            return bounds.top() >= -1 && bounds.bottom() <= view->height() + 1;
        };
        QTRY_VERIFY(view->height() > 0 && !fullyVisible(notice));
        const qreal top = view->property("contentY").toReal();
        QCOMPARE(dialog->activeFocusItem(), close);
        QTest::keyClick(dialog, Qt::Key_PageDown);
        QTRY_VERIFY(view->property("contentY").toReal() > top + 1);
        QTest::keyClick(dialog, Qt::Key_End);
        QTRY_VERIFY(fullyVisible(notice));
        QVERIFY(!panel->property("checked").toBool() && !todo->property("checked").toBool() && !apply->isEnabled());
        QTest::keyClick(dialog, Qt::Key_Home);
        QTRY_VERIFY(qAbs(view->property("contentY").toReal() - top) < 1);
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTRY_VERIFY(panel->hasActiveFocus() && fullyVisible(panel));
        QTest::keyClick(dialog, Qt::Key_Space);
        QTRY_VERIFY(apply->isEnabled());
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTRY_VERIFY(todo->hasActiveFocus() && fullyVisible(todo));

        // A workarea change reflows the preview without another focus event.
        const QRect area(30, 40, 360, 460);
        QVERIFY(dialog->setProperty("availableArea", area));
        QTRY_VERIFY(area.contains(dialog->geometry()));
        QTRY_VERIFY(todo->hasActiveFocus() && fullyVisible(todo));
        const auto footerFits = [&] {
            const QRectF client(QPointF(), dialog->size());
            const auto cancelBounds = close->mapRectToScene(close->boundingRect());
            const auto applyBounds = apply->mapRectToScene(apply->boundingRect());
            return client.contains(cancelBounds) && client.contains(applyBounds)
                   && !cancelBounds.intersects(applyBounds);
        };
        QTRY_VERIFY(footerFits());
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTRY_VERIFY(close->hasActiveFocus());
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTRY_VERIFY(apply->hasActiveFocus());
        QTest::keyClick(dialog, Qt::Key_Space);
        QTRY_VERIFY(app.preferenceMigration.finished() && close->hasActiveFocus());
        QCOMPARE(app.preferenceMigration.todoReason(), QStringLiteral("未选择"));
        QVERIFY(QSettings().value(panelKey).toBool());
    }

    void reportOnlyLegacyLimitDoesNotCreateOfflineStaging() {
        auto host = createShellHost(); AppEnvironment app(*host);
        QVariantList entries;
        for (int i = 0; i < 4; ++i) entries.append(QVariantMap{{"text", QStringLiteral("test item %1").arg(i)}});
        QVERIFY(!app.desk.addAttachments(entries));
        const auto before = app.desk.items(); const auto limit = app.desk.maximumItems();
        preview(app);
        QVERIFY(app.preferenceMigration.panelEligible());
        // A refused Portal write must not materialize another owner's preference.
        QVERIFY(app.preferenceMigration.todoEligible());
        app.preferenceMigration.apply(true, false);
        QCOMPARE(app.preferenceMigration.panelReason(), QStringLiteral("已迁移"));
        QCOMPARE(app.desk.maximumItems(), limit); QCOMPARE(app.desk.items(), before);
        QCOMPARE(DeskStore().items(), before);
        QVERIFY(app.desk.todoOnTop());
    }
};
QTEST_MAIN(MigrationTest)
#include "tst_preference_migration.moc"
