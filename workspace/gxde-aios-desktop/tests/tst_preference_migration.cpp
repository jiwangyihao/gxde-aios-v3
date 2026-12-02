#include "AppEnvironment.h"
#include "UiImports.h"
#include <QApplication>
#include <QDialogButtonBox>
#include <QDir>
#include <QFile>
#include <QFileDialog>
#include <QFileInfo>
#include <QPushButton>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSettings>
#include <QTemporaryDir>
#include <QTest>

class MigrationTest : public QObject {
    Q_OBJECT
    QTemporaryDir root;
    QString source;
    const QString panelKey = QStringLiteral("panel/hideOnFullscreen");

    void preview(AppEnvironment &app) {
        QVERIFY(app.load());
        app.activate("chat");
        auto *window = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(window); QTRY_VERIFY(window->isExposed());
        app.preferenceMigration.choose(window);
        QFileDialog *dialog = nullptr;
        QTRY_VERIFY((dialog = qobject_cast<QFileDialog *>(QApplication::activeModalWidget())) && dialog->isVisible());
        QCOMPARE(dialog->fileMode(), QFileDialog::ExistingFile);
        dialog->selectFile(source);
        auto *buttons = dialog->findChild<QDialogButtonBox *>(); QVERIFY(buttons);
        auto *open = buttons->button(QDialogButtonBox::Open); QVERIFY(open);
        QTRY_VERIFY(open->isEnabled()); QTest::mouseClick(open, Qt::LeftButton);
        QTRY_VERIFY(!app.preferenceMigration.choosing());
        QVERIFY(app.preferenceMigration.capacityNotice());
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

    void reportOnlyLegacyLimitPreservesItemsBeyondThatLimit() {
        auto host = createShellHost(); AppEnvironment app(*host);
        QVariantList entries;
        for (int i = 0; i < 4; ++i) entries.append(QVariantMap{{"text", QStringLiteral("test item %1").arg(i)}});
        QCOMPARE(app.desk.addAttachments(entries).size(), 4);
        const auto before = app.desk.items(); const auto limit = app.desk.maximumItems();
        preview(app);
        QVERIFY(app.preferenceMigration.panelEligible());
        // A normal staging save already persisted todoOnTop, so the other owner's value is protected.
        QVERIFY(!app.preferenceMigration.todoEligible());
        app.preferenceMigration.apply(true, false);
        QCOMPARE(app.preferenceMigration.panelReason(), QStringLiteral("已迁移"));
        QCOMPARE(app.desk.maximumItems(), limit); QCOMPARE(app.desk.items(), before);
        QCOMPARE(DeskStore().items(), before);
        QVERIFY(app.desk.todoOnTop());
    }
};
QTEST_MAIN(MigrationTest)
#include "tst_preference_migration.moc"
