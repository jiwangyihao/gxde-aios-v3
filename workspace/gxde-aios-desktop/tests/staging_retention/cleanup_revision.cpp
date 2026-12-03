#include "portal_fixture.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QProcess>
#include <QSignalSpy>
#include <QTest>
#include <cstdio>
#include <memory>

enum class Schedule { AppendFirst, NoCandidate, CleanFirst, HeldLock };
Q_DECLARE_METATYPE(Schedule)

namespace {
QByteArray bytes(const QString &path)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return {};
    const auto data = file.readAll();
    return file.error() == QFileDevice::NoError ? data : QByteArray{};
}

bool create(const QString &path, const QByteArray &data)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly | QIODevice::NewOnly) && file.write(data) == data.size() && file.flush();
}

QString digest(const QByteArray &data)
{
    return QString::fromLatin1(QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex());
}

QStringList rowIds(const DeskStore &store)
{
    QStringList result;
    const auto items = store.items();
    for (const auto &item : items) result.append(item.toMap().value("id").toString());
    return result;
}

QJsonObject object(const QByteArray &json) { return QJsonDocument::fromJson(json).object(); }
QByteArray encoded(const QJsonObject &record) { return QJsonDocument(record).toJson(QJsonDocument::Compact); }

bool reply(const QJsonObject &record)
{
    const auto data = encoded(record) + '\n';
    return std::fwrite(data.constData(), 1, size_t(data.size()), stdout) == size_t(data.size()) && std::fflush(stdout) == 0;
}

// The pipe controls only the order. This second OS process writes solely through DeskStore::addAttachments.
int writer(const QString &casePath)
{
    const QString evidence = QFileInfo(qEnvironmentVariable("W7_F036_EVIDENCE")).canonicalFilePath();
    const QDir dir(QFileInfo(casePath).canonicalFilePath());
    if (evidence.isEmpty() || QFileInfo(dir.absolutePath()).absolutePath() != evidence) return 2;
    const QString source = dir.filePath("incoming/note.txt"), manifest = dir.filePath("desk/desk.json");
    if (!QFileInfo(source).isFile() || !QFileInfo(manifest).isFile()) return 2;
    DeskStore store(dir.filePath("desk"));
    if (!store.error().isEmpty() || !reply({{"pid", QCoreApplication::applicationPid()},
        {"loadedIds", QJsonArray::fromStringList(rowIds(store))}, {"loadedRevision", digest(bytes(manifest))}})) return 2;
    char command[16];
    if (!std::fgets(command, int(sizeof(command)), stdin) || QByteArrayView(command) != "stage\n") return 2;
    QSignalSpy failed(&store, &DeskStore::operationFailed), notices(&store, &DeskStore::notice);
    const auto ids = store.addAttachments({QVariantMap{{"url", QUrl::fromLocalFile(source)}}});
    if (!reply({{"admittedIds", QJsonArray::fromStringList(ids)}, {"failures", failed.size()},
        {"notices", notices.size()}, {"error", store.error()}, {"diskRevision", digest(bytes(manifest))}})) return 2;
    return ids.isEmpty() ? 1 : 0;
}

QJsonObject nextReply(QProcess &process)
{
    while (!process.canReadLine() && process.waitForReadyRead(5000)) {}
    return object(process.readLine());
}

bool clean(PortalFixture &portal, const QString &capture, QJsonObject &record)
{
    QSignalSpy failed(&portal.store, &DeskStore::operationFailed), notices(&portal.store, &DeskStore::notice);
    QSignalSpy changed(&portal.store, &DeskStore::itemsChanged);
    if (!portal.cleanMissing() || !QTest::qWaitFor([&] { return !failed.isEmpty() || !notices.isEmpty(); }, 2000))
        return false;
    const QString message = !failed.isEmpty() ? failed.first().first().toString() : notices.first().first().toString();
    if (message.isEmpty() || !QTest::qWaitFor([&] {
        const auto *label = portal.item("deskRetentionStatus");
        return label && label->isVisible() && label->property("text").toString() == message;
    }, 2000)) return false;
    record = {{"pid", QCoreApplication::applicationPid()}, {"failures", failed.size()}, {"notices", notices.size()},
              {"itemsChanged", changed.size()}, {"visibleStatus", message}, {"ids", QJsonArray::fromStringList(portal.ids())}};
    return portal.window->grabWindow().save(capture);
}

QJsonObject without(const QByteArray &json, const QString &id)
{
    auto root = object(json);
    QJsonArray kept;
    for (const auto &row : root.value("items").toArray()) if (row.toObject().value("id").toString() != id) kept.append(row);
    root.insert("items", kept);
    return root;
}
}

class CleanupRevisionTest : public QObject
{
    Q_OBJECT
private slots:
    void twoWriters_data()
    {
        QTest::addColumn<Schedule>("schedule");
        QTest::newRow("addition-before-cleanup") << Schedule::AppendFirst;
        QTest::newRow("addition-before-empty-scan") << Schedule::NoCandidate;
        QTest::newRow("cleanup-before-addition") << Schedule::CleanFirst;
        QTest::newRow("shared-lock-busy") << Schedule::HeldLock;
    }
    void twoWriters();
};

void CleanupRevisionTest::twoWriters()
{
    QFETCH(Schedule, schedule);
    const QDir out(qEnvironmentVariable("W7_F036_EVIDENCE"));
    const QString tag = QString::fromLatin1(QTest::currentDataTag());
    QVERIFY(out.mkdir(tag)); // Do not overwrite any earlier run, including a failed one.
    const QDir dir(out.filePath(tag));
    QVERIFY(dir.mkdir("desk") && dir.mkdir("source") && dir.mkdir("incoming"));
    const QString storage = dir.filePath("desk"), manifest = dir.filePath("desk/desk.json");
    const QString oldFile = dir.filePath("source/note.txt"), guard = dir.filePath("source/keep.txt");
    const QString moved = dir.filePath("source/note.kept"), incoming = dir.filePath("incoming/note.txt");
    const QByteArray oldBytes = tag.toUtf8() + ": old reference\n", newBytes = tag.toUtf8() + ": new reference\n";
    const QByteArray guardBytes = "guard original\n";
    QVERIFY(create(oldFile, oldBytes) && create(guard, guardBytes) && create(incoming, newBytes));
    auto panel = std::make_unique<PortalFixture>(storage);
    QVERIFY2(panel->open(), qPrintable(panel->error));
    auto *mime = new QMimeData;
    mime->setUrls({QUrl::fromLocalFile(oldFile), QUrl::fromLocalFile(guard)});
    QVERIFY(panel->paste(mime));
    const QStringList loadedIds = panel->ids();
    QCOMPARE(loadedIds.size(), 2);
    const QString oldId = loadedIds[0], guardId = loadedIds[1];
    QCOMPARE(panel->store.item(oldId).value("url").toUrl().toLocalFile(), oldFile);
    QCOMPARE(panel->store.item(guardId).value("url").toUrl().toLocalFile(), guard);
    const QByteArray loaded = bytes(manifest);
    QVERIFY(!loaded.isEmpty() && create(dir.filePath("01-loaded.json"), loaded));

    QProcess other;
    other.setStandardErrorFile(dir.filePath("writer.stderr"));
    other.start(QCoreApplication::applicationFilePath(), {"--admit", dir.absolutePath()});
    QVERIFY(other.waitForStarted(4000));
    const auto writerPid = other.processId();
    const auto ready = nextReply(other);
    QVERIFY(writerPid != QCoreApplication::applicationPid() && writerPid > 0);
    QCOMPARE(ready.value("pid").toInteger(), writerPid);
    QCOMPARE(ready.value("loadedRevision").toString(), digest(loaded));
    QCOMPARE(ready.value("loadedIds").toArray(), QJsonArray::fromStringList(loadedIds));
    QVERIFY(create(dir.filePath("writer-ready.json"), encoded(ready)));
    const bool missing = schedule != Schedule::NoCandidate;
    if (missing) QVERIFY(QFile::rename(oldFile, moved)); // Keep the actual sample bytes, make only its original path missing.
    const bool appendFirst = schedule == Schedule::AppendFirst || schedule == Schedule::NoCandidate;
    const bool contended = schedule == Schedule::HeldLock;
    QLockFile gate(manifest + QStringLiteral(".lock"));
    if (contended) QVERIFY(gate.tryLock()); // Explicit scheduling gate, not the writer's product transaction.

    QJsonObject admission, observed;
    QByteArray afterWriter, afterClick;
    auto admit = [&] {
        if (other.write("stage\n") != 6) return false;
        other.closeWriteChannel();
        if (!other.waitForFinished(5000) || other.exitStatus() != QProcess::NormalExit) return false;
        admission = nextReply(other);
        if (admission.isEmpty()) return false;
        admission.insert("exit", other.exitCode());
        afterWriter = bytes(manifest);
        return !afterWriter.isEmpty() && admission.value("diskRevision").toString() == digest(afterWriter)
            && create(dir.filePath("after-admission.json"), afterWriter);
    };
    if (appendFirst) QVERIFY(admit());
    QVERIFY(clean(*panel, dir.filePath("original-window.png"), observed));
    afterClick = bytes(manifest);
    QVERIFY(!afterClick.isEmpty() && create(dir.filePath("after-first-cleanup.json"), afterClick));
    if (!appendFirst) QVERIFY(admit());
    if (contended) gate.unlock();

    const bool cleanedFirst = schedule == Schedule::CleanFirst;
    QCOMPARE(other.exitCode(), appendFirst ? 0 : 1); // Real product admission/refusal, never a supplied result enum.
    QCOMPARE(admission.value("failures").toInt(), appendFirst ? 0 : 1);
    QCOMPARE(admission.value("notices").toInt(), appendFirst ? 1 : 0);
    QCOMPARE(observed.value("failures").toInt(), cleanedFirst ? 0 : 1);
    QCOMPARE(observed.value("notices").toInt(), cleanedFirst ? 1 : 0);
    QCOMPARE(observed.value("itemsChanged").toInt(), cleanedFirst ? 1 : 0);
    const auto added = admission.value("admittedIds").toArray();
    if (appendFirst) {
        QCOMPARE(added.size(), 1);
        const QString newId = added.first().toString();
        QVERIFY(!newId.isEmpty() && !loadedIds.contains(newId));
        const auto rows = object(afterWriter).value("items").toArray();
        QCOMPARE(rows.size(), 3);
        QCOMPARE(rows.first().toObject().value("id").toString(), newId);
        QCOMPARE(rows.first().toObject().value("name").toString(), QStringLiteral("note.txt"));
        QCOMPARE(without(afterWriter, newId), object(loaded));
        QCOMPARE(afterClick, afterWriter); // Exact current manifest, including the other process's same-name new ID.
        QCOMPARE(panel->ids(), loadedIds);
        QVERIFY(observed.value("visibleStatus").toString().contains(QStringLiteral("其他窗口更改")));
    } else {
        QVERIFY(added.isEmpty());
        QVERIFY(admission.value("error").toString().contains(contended ? QStringLiteral("加锁") : QStringLiteral("其他窗口更改")));
        QCOMPARE(afterWriter, afterClick); // Stale/locked admission cannot bring back a cleaned row or insert its own.
        if (contended) {
            QCOMPARE(afterClick, loaded);
            QVERIFY(observed.value("visibleStatus").toString().contains(QStringLiteral("加锁")));
        } else {
            QCOMPARE(object(afterClick), without(loaded, oldId));
            QVERIFY(observed.value("visibleStatus").toString().contains(QStringLiteral("已清理 1 项")));
        }
    }
    const QByteArray beforeRetry = bytes(manifest);
    panel.reset();
    PortalFixture reopened(storage);
    QVERIFY2(reopened.open(), qPrintable(reopened.error));
    QJsonObject retried;
    QVERIFY(clean(reopened, dir.filePath("reloaded-window.png"), retried));
    const bool removeOnRetry = missing && !cleanedFirst;
    QCOMPARE(retried.value("failures").toInt(), 0);
    QCOMPARE(retried.value("notices").toInt(), 1);
    QCOMPARE(retried.value("itemsChanged").toInt(), removeOnRetry ? 1 : 0);
    QVERIFY(retried.value("visibleStatus").toString().contains(removeOnRetry ? QStringLiteral("已清理 1 项") : QStringLiteral("没有可清理")));
    const QByteArray final = bytes(manifest);
    if (removeOnRetry) QCOMPARE(object(final), without(beforeRetry, oldId));
    else QCOMPARE(final, beforeRetry);
    QVERIFY(create(dir.filePath("final.json"), final));
    QStringList survivors;
    if (appendFirst) survivors << added.first().toString();
    if (!missing) survivors << oldId;
    survivors << guardId;
    QCOMPARE(reopened.ids(), survivors);
    DeskStore cold(storage);
    QVERIFY(cold.error().isEmpty());
    QCOMPARE(rowIds(cold), survivors);
    QCOMPARE(bytes(missing ? moved : oldFile), oldBytes);
    QCOMPARE(bytes(guard), guardBytes);
    QCOMPARE(bytes(incoming), newBytes);
    const QJsonObject evidence{{"case", tag}, {"writer", ready}, {"admission", admission}, {"firstCleanup", observed},
        {"freshCleanup", retried}, {"originalId", oldId}, {"guardId", guardId}, {"loadedRevision", digest(loaded)},
        {"afterWriterRevision", digest(afterWriter)}, {"afterFirstCleanupRevision", digest(afterClick)},
        {"finalRevision", digest(final)}, {"coldIds", QJsonArray::fromStringList(survivors)},
        {"sourceSha256", QJsonObject{{"old", digest(oldBytes)}, {"guard", digest(guardBytes)}, {"incoming", digest(newBytes)}}}};
    QVERIFY(create(dir.filePath("result.json"), QJsonDocument(evidence).toJson(QJsonDocument::Indented)));
}

int runCleanupRevision(int argc, char **argv)
{
    if (argc == 3 && QByteArrayView(argv[1]) == "--admit") return writer(QString::fromLocal8Bit(argv[2]));
    CleanupRevisionTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "cleanup_revision.moc"
