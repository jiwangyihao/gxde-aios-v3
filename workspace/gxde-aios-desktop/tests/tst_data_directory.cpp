#include "desk/DeskStore.h"
#include "platform/DesktopDataPaths.h"
#include "platform/DesktopDataPaths_p.h"
#include <QJsonDocument>
#include <QJsonObject>
#include <QDir>
#include <QFile>
#include <QStandardPaths>
#include <QTemporaryDir>
#include <QTemporaryFile>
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
    void rejectsEmbeddedNulBeforeCreatingAnything() {
        const auto prefix = sandbox.filePath("uncreated-prefix");
        QCOMPARE(QByteArray(DesktopDataPaths::selectRoot(prefix + QChar::Null + "tail")), QByteArray("path-nul"));
        QVERIFY(!QFileInfo::exists(prefix));
        QVERIFY(DesktopDataPaths::explicitRoot().isEmpty());
    }
    void canonicalLookupDistinguishesMissingAndNotDirectory() {
        QString canonical;
        QCOMPARE(QByteArray(DesktopDataPaths::detail::resolveDirectory(sandbox.filePath("missing"), canonical)),
                 QByteArray("canonical-empty"));
        QTemporaryFile file(sandbox.filePath("regular-XXXXXX"));
        QVERIFY(file.open());
        QCOMPARE(QByteArray(DesktopDataPaths::detail::resolveDirectory(file.fileName(), canonical)),
                 QByteArray("canonical-not-dir"));
    }
    void temporaryFileStopsAtFirstFailure_data() {
        QTest::addColumn<int>("stopAt");
        QTest::addColumn<QByteArray>("code");
        QTest::newRow("open") << 1 << QByteArray("temp-open");
        QTest::newRow("short-write") << 2 << QByteArray("temp-write");
        QTest::newRow("flush") << 3 << QByteArray("temp-flush");
        QTest::newRow("remove") << 4 << QByteArray("temp-remove");
    }
    void temporaryFileStopsAtFirstFailure() {
        QFETCH(int, stopAt);
        QFETCH(QByteArray, code);
        // Exercise the production probe's short-circuit decisions, without changing real permissions.
        struct Probe {
            int stopAt, calls = 0;
            bool open() { return ++calls != stopAt; }
            qint64 write(const char *, qint64 size) { return ++calls == stopAt ? 0 : size; }
            bool flush() { return ++calls != stopAt; }
            bool remove() { return ++calls != stopAt; }
        } probe{stopAt};
        QCOMPARE(QByteArray(DesktopDataPaths::detail::checkTemporaryFile(probe)), code);
        QCOMPARE(probe.calls, stopAt);
    }
    void missingSelectedDirectoryStaysWriteStopped() {
        QTemporaryDir selected(sandbox.filePath("selected-XXXXXX"));
        QVERIFY(selected.isValid());
        const auto config = QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation);
        QVERIFY(QDir().mkpath(config));
        QFile locator(config + "/desktop-data-root.json");
        QVERIFY(locator.open(QIODevice::WriteOnly | QIODevice::NewOnly));
        const auto document = QJsonDocument(QJsonObject{{"version", 1}, {"root", selected.path()}}).toJson();
        QCOMPARE(locator.write(document), document.size());
        locator.close();
        const auto defaultDesk = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation) + "/desk";
        QVERIFY(!QFileInfo::exists(defaultDesk));
        DeskStore store;
        QVERIFY(store.error().contains(QStringLiteral("已停止写入")));
        QVERIFY(store.error().contains(QStringLiteral("重新启动")));
        const auto hint = store.dataDirectoryRecoveryHint();
        QCOMPARE(hint, store.error());
        QCOMPARE(store.dataDirectory(), selected.path());
        QVERIFY(!store.saveTodoGeometry({{"width", 420}, {"height", 540}}));
        QVERIFY(!QFileInfo::exists(defaultDesk));
        QVERIFY(QDir(selected.path()).entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot).isEmpty());
        QCOMPARE(bytes(locator.fileName()), document);
        QCOMPARE(store.dataDirectoryRecoveryHint(), hint);

        QVERIFY(QDir().mkpath(selected.filePath("desk")));
        QFile manifest(selected.filePath("desk/desk.json"));
        const QByteArray original = R"({"version":1,"items":[],"todoOnTop":false})";
        QVERIFY(manifest.open(QIODevice::WriteOnly | QIODevice::NewOnly));
        QCOMPARE(manifest.write(original), original.size());
        manifest.close();
        QCOMPARE(store.dataDirectoryRecoveryHint(), hint);
        DeskStore reopened;
        QVERIFY(reopened.dataDirectoryRecoveryHint().isEmpty());
        QCOMPARE(reopened.dataDirectory(), selected.path());
        QVERIFY(!reopened.todoOnTop());
        QCOMPARE(bytes(manifest.fileName()), original);
        QVERIFY(!QFileInfo::exists(defaultDesk));
    }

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
