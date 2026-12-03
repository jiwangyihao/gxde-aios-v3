#include "portal_fixture.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMap>
#include <QProcess>
#include <QProcessEnvironment>
#include <QSet>
#include <QSignalSpy>
#include <QTest>
#include <cstdio>
#include <memory>

enum class Schedule { AppendFirst, NoCandidate, CleanFirst, CompetingWriter };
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

QJsonObject snapshot(const QByteArray &json)
{
    const auto buckets = object(json).value("buckets").toArray();
    return buckets.size() == 1 ? buckets.first().toObject() : QJsonObject{};
}

QMap<QString, QByteArray> blobFiles(const QString &manifest)
{
    QMap<QString, QByteArray> result;
    const QDir blobs(QFileInfo(manifest).absolutePath() + QStringLiteral("/blobs"));
    for (const auto &file : blobs.entryInfoList(QDir::Files | QDir::Hidden | QDir::NoDotAndDotDot))
        result.insert(file.fileName(), bytes(file.absoluteFilePath()));
    return result;
}

bool verifiedBlobs(const QByteArray &index, const QMap<QString, QByteArray> &blobs)
{
    const auto state = snapshot(index);
    if (state.isEmpty()) return false;
    QSet<QString> referenced;
    for (const auto &value : state.value("items").toArray()) {
        const auto row = value.toObject();
        if (!row.contains("blob")) continue;
        const auto blob = row.value("blob").toObject();
        const auto hash = blob.value("sha256").toString();
        const auto stored = blobs.constFind(hash);
        if (stored == blobs.cend() || stored->size() != blob.value("byteLength").toInteger()
            || digest(*stored) != hash) return false;
        referenced.insert(hash);
    }
    return referenced.size() == blobs.size(); // No unindexed partial batch or orphan original.
}

bool reply(const QJsonObject &record)
{
    const auto data = encoded(record) + '\n';
    return std::fwrite(data.constData(), 1, size_t(data.size()), stdout) == size_t(data.size()) && std::fflush(stdout) == 0;
}

// The pipe only schedules calls. Both OS processes use the same authenticated Portal service.
int writer(const QString &casePath)
{
    const QString evidence = QFileInfo(qEnvironmentVariable("W7_F036_EVIDENCE")).canonicalFilePath();
    const QDir dir(QFileInfo(casePath).canonicalFilePath());
    if (evidence.isEmpty() || QFileInfo(dir.absolutePath()).absolutePath() != evidence) return 2;
    const QString source = dir.filePath("incoming/note.txt");
    if (!QFileInfo(source).isFile()) return 2;
    PortalTestStore store(dir.filePath("desk"));
    const QString manifest = store.serviceManifest();
    const auto loaded = bytes(manifest);
    if (!store.portalReady() || !store.error().isEmpty() || loaded.isEmpty()
        || !reply({{"pid", QCoreApplication::applicationPid()},
            {"loadedIds", QJsonArray::fromStringList(rowIds(store))}, {"loadedRevision", digest(loaded)},
            {"serviceRevision", snapshot(loaded).value("revision")}})) return 2;
    char command[16];
    if (!std::fgets(command, int(sizeof(command)), stdin) || QByteArrayView(command) != "stage\n") return 2;
    QSignalSpy failed(&store, &DeskStore::operationFailed), notices(&store, &DeskStore::notice);
    QSignalSpy accepted(&store, &DeskStore::attachmentsStaged), denied(&store, &DeskStore::attachmentsStageFailed);
    const auto ids = store.stageAndWait({QVariantMap{{"url", QUrl::fromLocalFile(source)}}});
    if (!reply({{"admittedIds", QJsonArray::fromStringList(ids)}, {"failures", failed.size()},
        {"acknowledged", accepted.size()}, {"rejected", denied.size()}, {"ready", store.portalReady()},
        {"notices", notices.size()}, {"error", store.error()}, {"diskRevision", digest(bytes(manifest))}})) return 2;
    return ids.isEmpty() ? 1 : 0;
}

QJsonObject nextReply(QProcess &process)
{
    if (!QTest::qWaitFor([&] { return process.canReadLine() || process.state() == QProcess::NotRunning; }, 12000)) return {};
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

QJsonObject withItems(const QByteArray &json, const QJsonArray &items)
{
    auto root = object(json);
    auto buckets = root.value("buckets").toArray();
    if (buckets.size() != 1) return {};
    auto bucket = buckets.first().toObject();
    bucket.insert("items", items);
    bucket.insert("revision", bucket.value("revision").toInteger() + 1);
    buckets.replace(0, bucket);
    root.insert("buckets", buckets);
    return root;
}

QJsonObject without(const QByteArray &json, const QString &id)
{
    QJsonArray kept;
    for (const auto &row : snapshot(json).value("items").toArray())
        if (row.toObject().value("id").toString() != id) kept.append(row);
    return withItems(json, kept);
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
        QTest::newRow("service-writer-busy") << Schedule::CompetingWriter;
    }
    void twoWriters();
};

void CleanupRevisionTest::twoWriters()
{
    QFETCH(Schedule, schedule);
    const QDir out(qEnvironmentVariable("W7_F036_EVIDENCE"));
    const QString tag = QString::fromLatin1(QTest::currentDataTag());
    QVERIFY(out.mkdir(tag)); // Never overwrite earlier evidence, including a failed run.
    const QDir dir(out.filePath(tag));
    QVERIFY(dir.mkdir("desk") && dir.mkdir("source") && dir.mkdir("incoming"));
    const QString storage = dir.filePath("desk");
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
    const QString manifest = panel->store.serviceManifest();
    const QByteArray loaded = bytes(manifest);
    const auto loadedBlobs = blobFiles(manifest);
    QVERIFY(!loaded.isEmpty() && create(dir.filePath("01-loaded.json"), loaded));
    QVERIFY(verifiedBlobs(loaded, loadedBlobs));
    QVERIFY(!QFileInfo::exists(dir.filePath("desk/desk.json")));

    // The second client must attach to this host, not launch another writer.
    QProcess other;
    auto environment = QProcessEnvironment::systemEnvironment();
    panel->store.attachEnvironment(environment);
    other.setProcessEnvironment(environment);
    other.setStandardErrorFile(dir.filePath("writer.stderr"));
    other.start(QCoreApplication::applicationFilePath(), {"--admit", dir.absolutePath()});
    QVERIFY(other.waitForStarted(4000));
    const auto writerPid = other.processId();
    const auto ready = nextReply(other);
    QVERIFY(writerPid != QCoreApplication::applicationPid() && writerPid > 0);
    QCOMPARE(ready.value("pid").toInteger(), writerPid);
    QCOMPARE(ready.value("loadedRevision").toString(), digest(loaded));
    QCOMPARE(ready.value("serviceRevision"), snapshot(loaded).value("revision"));
    QCOMPARE(ready.value("loadedIds").toArray(), QJsonArray::fromStringList(loadedIds));
    QVERIFY(create(dir.filePath("writer-ready.json"), encoded(ready)));
    const bool competing = schedule == Schedule::CompetingWriter;
    if (competing) {
        // A real second host cannot acquire the active service's lifetime writer
        // lock; existing authenticated clients must remain usable afterwards.
        QVERIFY(panel->store.competingWriterRefused());
        QCOMPARE(bytes(manifest), loaded);
        QCOMPARE(blobFiles(manifest), loadedBlobs);
    }
    const bool missing = schedule != Schedule::NoCandidate;
    if (missing) QVERIFY(QFile::rename(oldFile, moved));
    const bool appendFirst = schedule == Schedule::AppendFirst || schedule == Schedule::NoCandidate;

    QJsonObject admission, observed;
    QByteArray afterWriter, afterClick;
    QMap<QString, QByteArray> afterWriterBlobs, afterClickBlobs;
    auto admit = [&] {
        if (other.write("stage\n") != 6) return false;
        other.closeWriteChannel();
        if (!other.waitForFinished(10000) || other.exitStatus() != QProcess::NormalExit) return false;
        admission = nextReply(other);
        if (admission.isEmpty()) return false;
        admission.insert("exit", other.exitCode());
        afterWriter = bytes(manifest);
        afterWriterBlobs = blobFiles(manifest);
        return !afterWriter.isEmpty() && admission.value("diskRevision").toString() == digest(afterWriter)
            && create(dir.filePath("after-admission.json"), afterWriter);
    };
    if (appendFirst) QVERIFY(admit());
    QVERIFY(clean(*panel, dir.filePath("original-window.png"), observed));
    afterClick = bytes(manifest);
    afterClickBlobs = blobFiles(manifest);
    QVERIFY(!afterClick.isEmpty() && create(dir.filePath("after-first-cleanup.json"), afterClick));
    if (!appendFirst) QVERIFY(admit());

    const bool cleanedFirst = !appendFirst;
    const bool staleCleanup = schedule == Schedule::AppendFirst;
    QCOMPARE(other.exitCode(), appendFirst ? 0 : 1);
    QCOMPARE(admission.value("failures").toInt(), appendFirst ? 0 : 1);
    QCOMPARE(admission.value("notices").toInt(), appendFirst ? 1 : 0);
    QCOMPARE(admission.value("acknowledged").toInt(), appendFirst ? 1 : 0);
    QCOMPARE(admission.value("rejected").toInt(), appendFirst ? 0 : 1);
    QCOMPARE(admission.value("ready").toBool(), appendFirst);
    QCOMPARE(observed.value("failures").toInt(), staleCleanup ? 1 : 0);
    QCOMPARE(observed.value("notices").toInt(), staleCleanup ? 0 : 1);
    const auto added = admission.value("admittedIds").toArray();
    if (appendFirst) {
        QCOMPARE(added.size(), 1);
        const QString newId = added.first().toString();
        QVERIFY(!newId.isEmpty() && !loadedIds.contains(newId));
        auto rows = snapshot(afterWriter).value("items").toArray();
        QCOMPARE(rows.size(), 3);
        QCOMPARE(rows.first().toObject().value("id").toString(), newId);
        QCOMPARE(rows.first().toObject().value("name").toString(), QStringLiteral("note.txt"));
        QCOMPARE(object(afterWriter), withItems(loaded, rows));
        rows.removeFirst();
        QCOMPARE(rows, snapshot(loaded).value("items").toArray());
        QCOMPARE(afterClick, afterWriter);
        QCOMPARE(afterClickBlobs, afterWriterBlobs);
        QCOMPARE(panel->ids(), loadedIds);
        if (staleCleanup) {
            QVERIFY(!panel->store.portalReady());
            QCOMPARE(observed.value("visibleStatus").toString(), panel->store.error());
            QVERIFY(!panel->store.error().isEmpty());
        } else {
            // No candidate means no transaction, not an attempt to serialize a
            // stale visible list over the newer service snapshot.
            QVERIFY(panel->store.portalReady());
            QCOMPARE(observed.value("itemsChanged").toInt(), 0);
            QVERIFY(observed.value("visibleStatus").toString().startsWith(QStringLiteral("没有可清理")));
        }
    } else {
        QVERIFY(added.isEmpty());
        QVERIFY(!admission.value("error").toString().isEmpty());
        QCOMPARE(afterWriter, afterClick); // A stale admission cannot resurrect the cleaned row.
        QCOMPARE(afterWriterBlobs, afterClickBlobs);
        QCOMPARE(object(afterClick), without(loaded, oldId));
        QCOMPARE(panel->ids(), QStringList{guardId});
        QVERIFY(observed.value("visibleStatus").toString().contains(QStringLiteral("已清理 1 项")));
    }
    QVERIFY(verifiedBlobs(afterWriter, afterWriterBlobs));
    QVERIFY(verifiedBlobs(afterClick, afterClickBlobs));
    const QByteArray beforeRetry = bytes(manifest);
    panel.reset(); // Last local owner exits: the next fixture cold-starts the service from its index.
    PortalFixture reopened(storage);
    QVERIFY2(reopened.open(), qPrintable(reopened.error));
    QJsonObject retried;
    QVERIFY(clean(reopened, dir.filePath("reloaded-window.png"), retried));
    const bool removeOnRetry = missing && !cleanedFirst;
    QCOMPARE(retried.value("failures").toInt(), 0);
    QCOMPARE(retried.value("notices").toInt(), 1);
    QVERIFY(retried.value("visibleStatus").toString().contains(removeOnRetry ? QStringLiteral("已清理 1 项") : QStringLiteral("没有可清理")));
    const QByteArray final = bytes(manifest);
    if (removeOnRetry) QCOMPARE(object(final), without(beforeRetry, oldId));
    else QCOMPARE(final, beforeRetry);
    QVERIFY(verifiedBlobs(final, blobFiles(manifest)));
    QVERIFY(create(dir.filePath("final.json"), final));
    QStringList survivors;
    if (appendFirst) survivors << added.first().toString();
    if (!missing) survivors << oldId;
    survivors << guardId;
    QCOMPARE(reopened.ids(), survivors);
    PortalTestStore cold(storage);
    QVERIFY(cold.error().isEmpty());
    QCOMPARE(rowIds(cold), survivors);
    QCOMPARE(bytes(manifest), final);
    QVERIFY(!QFileInfo::exists(dir.filePath("desk/desk.json")));
    QCOMPARE(bytes(missing ? moved : oldFile), oldBytes);
    QCOMPARE(bytes(guard), guardBytes);
    QCOMPARE(bytes(incoming), newBytes);
    const QJsonObject evidence{{"case", tag}, {"writer", ready}, {"admission", admission}, {"firstCleanup", observed},
        {"competingWriterRefused", competing}, {"freshCleanup", retried}, {"originalId", oldId}, {"guardId", guardId},
        {"loadedRevision", digest(loaded)}, {"afterWriterRevision", digest(afterWriter)},
        {"afterFirstCleanupRevision", digest(afterClick)}, {"finalRevision", digest(final)},
        {"coldIds", QJsonArray::fromStringList(survivors)},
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
