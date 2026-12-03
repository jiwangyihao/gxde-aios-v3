#include "desk/DeskStore.h"
#include <QDir>
#include <QFile>
#include <QStandardPaths>
#include <QTemporaryDir>
#include <QtTest>

class DataDirectoryTest : public QObject {
    Q_OBJECT
    QTemporaryDir sandbox;
    static QByteArray bytes(const QString &path) {
        QFile f(path);
        return f.open(QIODevice::ReadOnly) ? f.readAll() : QByteArray();
    }
private slots:
    void initTestCase() {
        QVERIFY(sandbox.isValid());
        qputenv("XDG_DATA_HOME", QFile::encodeName(sandbox.filePath("data")));
        qputenv("XDG_CONFIG_HOME", QFile::encodeName(sandbox.filePath("config")));
        QCoreApplication::setOrganizationName(QStringLiteral("F143-private"));
    }
    void init() { QCoreApplication::setApplicationName(QString::fromLatin1(QTest::currentTestFunction())); }
    void switchingDirectoryDoesNotEnableALocalPortalWriter() {
        QTemporaryDir old(sandbox.filePath("old-XXXXXX")), next(sandbox.filePath("new-XXXXXX"));
        QVERIFY(old.isValid() && next.isValid());
        const auto manifestPath = old.filePath("desk/desk.json");
        const QByteArray manifest = R"({"version":1,"items":[{"id":"old-row","key":"text:old","name":"old","mime":"text/plain","kind":"text","text":"legacy only"}],"todos":[]})";
        QVERIFY(QDir().mkpath(old.filePath("desk")));
        QFile seed(manifestPath);
        QVERIFY(seed.open(QIODevice::WriteOnly | QIODevice::NewOnly));
        QCOMPARE(seed.write(manifest), manifest.size());
        seed.close();
        DeskStore store(old.filePath("desk"));
        QVERIFY(store.items().isEmpty());
        QVERIFY2(store.switchDataDirectory(next.path()), qPrintable(store.error()));
        DeskStore fresh;
        QCOMPARE(fresh.dataDirectory(), next.path());
        QVERIFY(fresh.items().isEmpty());
        const QVariantMap input{{"text", "no local fallback"}};
        QVERIFY(!fresh.addAttachments({input}));
        QCOMPARE(bytes(manifestPath), manifest);
        QCOMPARE(bytes(next.filePath("desk/desk.json")), manifest);
    }
    void changedSourceIsNotPublished() {
        QTemporaryDir old(sandbox.filePath("old-XXXXXX")), next(sandbox.filePath("new-XXXXXX"));
        QVERIFY(old.isValid() && next.isValid());
        DeskStore store(old.filePath("desk"));
        store.setTodoOnTop(false); QVERIFY(!store.todoOnTop());
        QFile changed(old.filePath("desk/desk.json"));
        QVERIFY(changed.open(QIODevice::Append)); QCOMPARE(changed.write("\n"), 1); changed.close();
        const auto original = bytes(changed.fileName());
        QVERIFY(!store.switchDataDirectory(next.path()));
        QCOMPARE(store.dataDirectory(), old.path());
        QVERIFY(QDir(next.path()).entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot).isEmpty());
        QCOMPARE(bytes(changed.fileName()), original);
    }
    void failedPreferencePublicationKeepsOldWriter() {
        QTemporaryDir old(sandbox.filePath("old-XXXXXX")), next(sandbox.filePath("new-XXXXXX"));
        QVERIFY(old.isValid() && next.isValid());
        DeskStore store(old.filePath("desk"));
        store.setTodoOnTop(false);
        QVERIFY(!store.todoOnTop());
        const auto config = QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation);
        QVERIFY(config.startsWith(sandbox.path() + u'/'));
        QVERIFY(QDir().mkpath(config + "/desktop-data-root.json")); // Occupied by a directory; must not replace it.
        QVERIFY(!store.switchDataDirectory(next.path()));
        QCOMPARE(store.dataDirectory(), old.path());
        QVERIFY(QDir(next.path()).entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot).isEmpty());
        const QVariantMap geometry{{"x", 10}, {"y", 20}, {"width", 420}, {"height", 540}};
        QVERIFY(store.saveTodoGeometry(geometry));
        DeskStore restored(old.filePath("desk"));
        QCOMPARE(restored.todoGeometry(), geometry);
        QVERIFY(!restored.todoOnTop());
        QVERIFY(!restored.addAttachments({QVariantMap{{"text", "no local fallback"}}}));
    }
};
QTEST_GUILESS_MAIN(DataDirectoryTest)
#include "tst_data_directory.moc"
