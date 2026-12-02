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
    void originalReadsAndWritesFollowSwitch() {
        QTemporaryDir old(sandbox.filePath("old-XXXXXX")), next(sandbox.filePath("new-XXXXXX"));
        QVERIFY(old.isValid() && next.isValid());
        DeskStore store(old.filePath("desk"));
        const QByteArray original = QByteArray::fromHex("000102feff");
        const QVariantMap sample{{"data", original}, {"mime", "application/octet-stream"}, {"name", "F143.bin"}};
        const auto ids = store.addAttachments({sample});
        QCOMPARE(ids.size(), 1);
        const auto oldUrl = store.item(ids.first()).value("url").toUrl();
        QCOMPARE(bytes(oldUrl.toLocalFile()), original);
        const auto manifest = bytes(old.filePath("desk/desk.json"));
        QVERIFY(!manifest.isEmpty());
        QVERIFY2(store.switchDataDirectory(next.path()), qPrintable(store.error()));
        DeskStore fresh;
        const auto newUrl = fresh.item(ids.first()).value("url").toUrl();
        QVERIFY(newUrl != oldUrl && newUrl.toLocalFile().startsWith(next.filePath("desk/originals/")));
        QCOMPARE(bytes(newUrl.toLocalFile()), original);
        QVERIFY(fresh.setPinned(ids.first(), true));
        QCOMPARE(bytes(old.filePath("desk/desk.json")), manifest);
        QVERIFY(bytes(next.filePath("desk/desk.json")) != manifest);
        QCOMPARE(bytes(oldUrl.toLocalFile()), original);
    }
    void changedSourceIsNotPublished() {
        QTemporaryDir old(sandbox.filePath("old-XXXXXX")), next(sandbox.filePath("new-XXXXXX"));
        QVERIFY(old.isValid() && next.isValid());
        DeskStore store(old.filePath("desk"));
        const auto id = store.addTodo("F143 private"); QVERIFY(!id.isEmpty());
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
        const auto id = store.addTodo("F143 private"); QVERIFY(!id.isEmpty());
        const auto config = QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation);
        QVERIFY(config.startsWith(sandbox.path() + u'/'));
        QVERIFY(QDir().mkpath(config + "/desktop-data-root.json")); // Occupied by a directory; must not replace it.
        QVERIFY(!store.switchDataDirectory(next.path()));
        QCOMPARE(store.dataDirectory(), old.path());
        QVERIFY(QDir(next.path()).entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot).isEmpty());
        QVERIFY(store.setTodoDone(id, true));
        DeskStore restored(old.filePath("desk"));
        QCOMPARE(restored.todos().size(), 1);
        QCOMPARE(restored.todos().first().toMap().value("id").toString(), id);
        QVERIFY(restored.todos().first().toMap().value("done").toBool());
    }
};
QTEST_GUILESS_MAIN(DataDirectoryTest)
#include "tst_data_directory.moc"
