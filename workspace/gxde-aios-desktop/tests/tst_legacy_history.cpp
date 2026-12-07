#include "history/LegacyHistory.h"
#include <QApplication>
#include <QDialogButtonBox>
#include <QDirIterator>
#include <QFileDialog>
#include <QPushButton>
#include <QTemporaryDir>
#include <QTest>

class HistoryTest : public QObject {
    Q_OBJECT
    QTemporaryDir root;
    QString source;
    QByteArray originalBytes;

    static void selectFile(const QString &path, QDialogButtonBox::StandardButton action) {
        QFileDialog *dialog = nullptr;
        QTRY_VERIFY((dialog = qobject_cast<QFileDialog *>(QApplication::activeModalWidget())) && dialog->isVisible());
        dialog->selectFile(path);
        auto *box = dialog->findChild<QDialogButtonBox *>(); QVERIFY(box);
        auto *button = box->button(action); QVERIFY(button);
        QTRY_VERIFY(button->isEnabled());
        QTest::mouseClick(button, Qt::LeftButton);
        QTRY_VERIFY(!QApplication::activeModalWidget());
    }
    static QByteArray fileBytes(const QString &path) {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray{};
    }
private slots:
    void initTestCase() {
        QVERIFY(root.isValid());
        const auto cli = QFileInfo(qEnvironmentVariable("GXDE_TEST_HISTORY_CLI"));
        QVERIFY(cli.isExecutable());
        qputenv("PATH", QFile::encodeName(cli.absolutePath()) + QDir::listSeparator().toLatin1() + qgetenv("PATH"));
        qputenv("HOME", QFile::encodeName(root.path()));
        qputenv("XDG_CONFIG_HOME", QFile::encodeName(root.filePath("config")));
        source = root.filePath("original.json");
        QVERIFY(QFile::copy(qEnvironmentVariable("GXDE_TEST_HISTORY_FIXTURE"), source));
        originalBytes = fileBytes(source);
        QVERIFY(!originalBytes.isEmpty());
    }
    void init() {
        qputenv("DSH_HOME", QFile::encodeName(root.filePath(QString::fromLatin1(QTest::currentTestFunction()))));
    }
    void rejectedImportDoesNotAppearOnRefresh() {
        const auto path = root.filePath("not-a-chat.json");
        const QByteArray invalid = R"({"version":2,"conversations":[]})";
        QFile file(path); QVERIFY(file.open(QIODevice::WriteOnly)); QCOMPARE(file.write(invalid), invalid.size()); file.close();
        QWindow window; window.show(); LegacyHistory archive;
        archive.chooseImport(&window); selectFile(path, QDialogButtonBox::Open);
        QTRY_VERIFY(!archive.busy()); QVERIFY(archive.failed());
        QVERIFY2(archive.status().contains("Invalid GXDE chat.json"), qPrintable(archive.status()));
        QVERIFY(file.open(QIODevice::ReadOnly)); QCOMPARE(file.readAll(), invalid);
        archive.refresh(); QTRY_VERIFY(!archive.busy()); QVERIFY(!archive.failed());
        QVERIFY(archive.archives().isEmpty()); QVERIFY(archive.archiveId().isEmpty());
    }
    void corruptSnapshotCannotRestoreOrMasqueradeAsReadableHistory() {
        QWindow window; window.show(); LegacyHistory archive;
        archive.chooseImport(&window); selectFile(source, QDialogButtonBox::Open);
        QTRY_VERIFY(!archive.busy()); QVERIFY2(!archive.failed(), qPrintable(archive.status()));
        const auto id = archive.archiveId(); QVERIFY(!id.isEmpty()); QVERIFY(!archive.messages().isEmpty());
        // Change only the test-owned W3 snapshot after the consumer has opened it.
        QDirIterator snapshot(qEnvironmentVariable("DSH_HOME"), {id + ".json"}, QDir::Files, QDirIterator::Subdirectories);
        QVERIFY(snapshot.hasNext()); QFile damaged(snapshot.next()); QVERIFY(!snapshot.hasNext());
        QVERIFY(damaged.open(QIODevice::WriteOnly | QIODevice::Append)); QCOMPARE(damaged.write(" "), 1); damaged.close();
        const auto target = root.filePath("must-not-exist.json");
        archive.chooseRestore(&window); selectFile(target, QDialogButtonBox::Save);
        QTRY_VERIFY(!archive.busy()); QVERIFY(archive.failed());
        QVERIFY2(archive.status().contains("integrity", Qt::CaseInsensitive), qPrintable(archive.status()));
        QVERIFY(!QFileInfo::exists(target));
        archive.openArchive(id); QTRY_VERIFY(!archive.busy()); QVERIFY(archive.failed());
        QVERIFY(archive.archiveId().isEmpty()); QVERIFY(archive.conversations().isEmpty()); QVERIFY(archive.messages().isEmpty());
    }
    void restoreNewFileKeepsSelection_data() {
        QTest::addColumn<QString>("outcome");
        QTest::newRow("cancel") << QStringLiteral("cancel");
        QTest::newRow("existing") << QStringLiteral("existing");
        QTest::newRow("new") << QStringLiteral("new");
    }
    void restoreNewFileKeepsSelection() {
        QFETCH(QString, outcome);
        QWindow window; window.show(); LegacyHistory archive;
        archive.chooseImport(&window); selectFile(source, QDialogButtonBox::Open);
        QTRY_VERIFY(!archive.busy()); QVERIFY2(!archive.failed(), qPrintable(archive.status()));
        QVERIFY(archive.conversations().size() > 1);
        archive.selectConversation(archive.conversations().size() - 1);
        const auto selected = archive.currentConversation();
        QVERIFY(selected > 0);
        const auto id = archive.archiveId();
        const auto conversations = archive.conversations(), messages = archive.messages();
        const auto archives = archive.archives();
        QDirIterator snapshots(qEnvironmentVariable("DSH_HOME"), {id + ".json"}, QDir::Files, QDirIterator::Subdirectories);
        QVERIFY(snapshots.hasNext()); const auto snapshot = snapshots.next(); QVERIFY(!snapshots.hasNext());
        QCOMPARE(fileBytes(snapshot), originalBytes);

        const auto target = root.filePath(QStringLiteral("restore-%1.json").arg(outcome));
        const QByteArray guard("SE-34 existing target must survive\n");
        if (outcome != "new") {
            QFile existing(target); QVERIFY(existing.open(QIODevice::WriteOnly | QIODevice::NewOnly));
            QCOMPARE(existing.write(guard), guard.size());
        } else {
            QVERIFY(!QFileInfo::exists(target));
        }
        archive.chooseRestore(&window);
        selectFile(target, outcome == "cancel" ? QDialogButtonBox::Cancel : QDialogButtonBox::Save);
        QTRY_VERIFY(!archive.busy());
        QCOMPARE(archive.archiveId(), id);
        QCOMPARE(archive.archives(), archives);
        QCOMPARE(archive.currentConversation(), selected);
        QCOMPARE(archive.conversations(), conversations);
        QCOMPARE(archive.messages(), messages);
        QCOMPARE(fileBytes(source), originalBytes);
        QCOMPARE(fileBytes(snapshot), originalBytes);
        if (outcome == "existing") {
            QVERIFY(archive.failed());
            QVERIFY(archive.status().contains(QStringLiteral("未覆盖")));
            QCOMPARE(fileBytes(target), guard);
        } else {
            QVERIFY2(!archive.failed(), qPrintable(archive.status()));
            QCOMPARE(fileBytes(target), outcome == "new" ? originalBytes : guard);
            QVERIFY(archive.status().contains(outcome == "new" ? QStringLiteral("恢复完成") : QStringLiteral("已取消恢复")));
        }
    }
};
QTEST_MAIN(HistoryTest)
#include "tst_legacy_history.moc"
