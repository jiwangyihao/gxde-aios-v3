#include "portal_fixture.h"

#include <QBuffer>
#include <QCryptographicHash>
#include <QDir>
#include <QDirIterator>
#include <QFile>
#include <QFileInfo>
#include <QHash>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJSValue>
#include <QMap>
#include <QMimeData>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QtTest>

namespace {
constexpr int capacity = 200;

struct Sample {
    QString path;
    QByteArray bytes;
    QString id;
    bool owned = false;
    bool pinned = false;
};

using Disk = QMap<QString, QByteArray>;

QString sha256(const QByteArray &bytes)
{
    return QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
}

QByteArray tinyBitmap(QRgb color)
{
    // Uncompressed BMP gives the two different pictures exactly the same size.
    QImage image(2, 2, QImage::Format_RGB32);
    image.fill(color);
    QByteArray bytes;
    QBuffer buffer(&bytes);
    if (!buffer.open(QIODevice::WriteOnly) || !image.save(&buffer, "BMP"))
        return {};
    return bytes;
}

bool writeBytes(const QString &path, const QByteArray &bytes, QString &error)
{
    if (!QDir().mkpath(QFileInfo(path).absolutePath())) {
        error = QStringLiteral("Cannot create parent of %1").arg(path);
        return false;
    }
    QFile file(path);
    if (!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size() || !file.flush()) {
        error = path + QStringLiteral(": ") + file.errorString();
        return false;
    }
    return true;
}

bool readBytes(const QString &path, QByteArray &bytes, QString &error)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) {
        error = path + QStringLiteral(": ") + file.errorString();
        return false;
    }
    bytes = file.readAll();
    if (file.error() != QFileDevice::NoError) {
        error = path + QStringLiteral(": ") + file.errorString();
        return false;
    }
    return true;
}

bool readDisk(const QString &directory, Disk &files, QString &error)
{
    files.clear();
    QByteArray index;
    if (!readBytes(QDir(directory).filePath(QStringLiteral("index.json")), index, error))
        return false;
    files.insert(QStringLiteral("index.json"), index);
    const QDir root(directory);
    QDirIterator it(root.filePath(QStringLiteral("blobs")), QDir::Files | QDir::Hidden | QDir::NoDotAndDotDot,
                    QDirIterator::Subdirectories);
    while (it.hasNext()) {
        const QString path = it.next();
        QByteArray bytes;
        if (!readBytes(path, bytes, error))
            return false;
        files.insert(root.relativeFilePath(path), bytes);
    }
    return true;
}

Disk blobs(const Disk &files)
{
    Disk result;
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        if (it.key().startsWith(QStringLiteral("blobs/")))
            result.insert(it.key(), it.value());
    }
    return result;
}

QVariantList durableRows(const DeskStore &store)
{
    QVariantList result;
    for (const QVariant &entry : store.items()) {
        QVariantMap row = entry.toMap();
        if (row.value(QStringLiteral("owned")).toBool())
            row.remove(QStringLiteral("url")); // A verified delivery view is disposable.
        result.append(row);
    }
    return result;
}

QStringList selection(const PortalFixture &portal)
{
    QVariant value = portal.window->property("selectedIds");
    if (value.metaType() == QMetaType::fromType<QJSValue>())
        value = value.value<QJSValue>().toVariant();
    QStringList result;
    for (const QVariant &id : value.toList())
        result.append(id.toString());
    return result;
}

QString labelText(const PortalFixture &portal, const QString &name)
{
    const auto *item = portal.item(name);
    return item ? item->property("text").toString() : QString();
}

bool onScreen(const PortalFixture &portal, const QString &name)
{
    const auto *item = portal.item(name);
    return portal.window && portal.window->isExposed() && item && item->isVisible()
        && item->opacity() > 0 && item->width() > 0 && item->height() > 0
        && QRectF(QPointF(0, 0), QSizeF(portal.window->size()))
               .contains(item->mapRectToScene(item->boundingRect()));
}

bool showsCount(const PortalFixture &portal, int count)
{
    return onScreen(portal, QStringLiteral("deskRetentionCount"))
        && labelText(portal, QStringLiteral("deskRetentionCount"))
            == QStringLiteral("%1 / 200").arg(count);
}

bool showsCapacityRefusal(const PortalFixture &portal, const QString &reason)
{
    return onScreen(portal, QStringLiteral("deskRetentionStatus"))
        && reason.contains(QStringLiteral("暂存区最多 200 项"))
        && reason.contains(QStringLiteral("本次未保存"))
        && reason.contains(QStringLiteral("现有内容未被移除"))
        && portal.store.error() == reason
        && labelText(portal, QStringLiteral("deskRetentionStatus")) == reason;
}

bool pasteUris(PortalFixture &portal, const QList<QUrl> &urls, QByteArray &offered)
{
    auto *mime = new QMimeData;
    mime->setUrls(urls);
    offered = mime->data(QStringLiteral("text/uri-list"));
    // The fixture owns the MIME data and dispatches the real clipboard shortcut.
    // Its return value confirms interaction, not successful admission.
    return portal.paste(mime);
}

bool checkSamples(const PortalFixture &portal, const QList<Sample> &samples, QString &error)
{
    const QVariantList entries = portal.store.items();
    QHash<QString, QVariantMap> rows;
    rows.reserve(entries.size());
    for (const QVariant &entry : entries) {
        const QVariantMap row = entry.toMap();
        rows.insert(row.value(QStringLiteral("id")).toString(), row);
    }
    if (rows.size() != samples.size() || rows.size() != entries.size()) {
        error = QStringLiteral("Rows were lost, duplicated or unexpectedly admitted");
        return false;
    }
    for (const Sample &sample : samples) {
        const auto it = rows.constFind(sample.id);
        if (it == rows.cend()) {
            error = QStringLiteral("Stable ID disappeared: %1 (%2)").arg(sample.id, sample.path);
            return false;
        }
        const QVariantMap &row = it.value();
        const QUrl source = row.value(QStringLiteral("sourceUrl")).toUrl();
        const QUrl payload = row.value(QStringLiteral("url")).toUrl();
        if (row.value(QStringLiteral("name")).toString() != QFileInfo(sample.path).fileName()
            || row.value(QStringLiteral("size")).toLongLong() != sample.bytes.size()
            || row.value(QStringLiteral("pinned")).toBool() != sample.pinned
            || row.value(QStringLiteral("owned")).toBool() != sample.owned
            || !row.value(QStringLiteral("available")).toBool()
            || !payload.isLocalFile()
            || (!sample.owned && (!source.isLocalFile() || payload != source
                || QFileInfo(source.toLocalFile()).canonicalFilePath() != QFileInfo(sample.path).canonicalFilePath()))
            || (sample.owned && (!source.isEmpty() || payload.toLocalFile() == sample.path
                || row.value(QStringLiteral("sha256")).toString() != sha256(sample.bytes)))) {
            error = QStringLiteral("Retained row changed: %1 (%2)").arg(sample.id, sample.path);
            return false;
        }
        QByteArray sourceBytes;
        if (!readBytes(sample.path, sourceBytes, error))
            return false;
        QByteArray payloadBytes = sourceBytes;
        if (payload != source && !readBytes(payload.toLocalFile(), payloadBytes, error))
            return false;
        if (sample.owned) {
            QByteArray serviceBytes;
            if (!readBytes(portal.store.serviceBlob(sha256(sample.bytes)), serviceBytes, error))
                return false;
            if (serviceBytes != sample.bytes) {
                error = QStringLiteral("Service original changed: %1").arg(sample.id);
                return false;
            }
        }
        if (sourceBytes != sample.bytes || payloadBytes != sample.bytes) {
            error = QStringLiteral("Exact source/original bytes changed: %1 (%2)").arg(sample.id, sample.path);
            return false;
        }
    }
    return true;
}

bool capture(const QString &directory, const QString &stage, const PortalFixture &portal,
             const QByteArray &offered, QString &error)
{
    QCoreApplication::processEvents();
    QJsonArray rows;
    const QVariantList entries = portal.store.items();
    for (const QVariant &entry : entries) {
        const QVariantMap row = entry.toMap();
        const QUrl payload = row.value(QStringLiteral("url")).toUrl();
        const QUrl source = row.value(QStringLiteral("sourceUrl")).toUrl();
        QByteArray payloadBytes;
        if (!readBytes(payload.toLocalFile(), payloadBytes, error))
            return false;
        QByteArray sourceBytes;
        if (source.isLocalFile() && !readBytes(source.toLocalFile(), sourceBytes, error))
            return false;
        QJsonObject observed = QJsonObject::fromVariantMap(row);
        observed.insert(QStringLiteral("observedPayloadBase64"), QString::fromLatin1(payloadBytes.toBase64()));
        observed.insert(QStringLiteral("observedPayloadSha256"), sha256(payloadBytes));
        if (source.isLocalFile()) {
            observed.insert(QStringLiteral("observedSourceBase64"), QString::fromLatin1(sourceBytes.toBase64()));
            observed.insert(QStringLiteral("observedSourceSha256"), sha256(sourceBytes));
        }
        rows.append(observed);
    }
    Disk files;
    if (!readDisk(portal.storageDirectory, files, error))
        return false;
    QJsonObject disk;
    for (auto it = files.cbegin(); it != files.cend(); ++it) {
        disk.insert(it.key(), QJsonObject{{QStringLiteral("bytes"), int(it.value().size())},
                                         {QStringLiteral("sha256"), sha256(it.value())}});
    }
    const QJsonObject state{
        {QStringLiteral("stage"), stage},
        {QStringLiteral("storageDirectory"), portal.storageDirectory},
        {QStringLiteral("clipboardUriList"), QString::fromUtf8(offered)},
        {QStringLiteral("visibleCount"), labelText(portal, QStringLiteral("deskRetentionCount"))},
        {QStringLiteral("countOnScreen"), onScreen(portal, QStringLiteral("deskRetentionCount"))},
        {QStringLiteral("visibleStatus"), labelText(portal, QStringLiteral("deskRetentionStatus"))},
        {QStringLiteral("statusOnScreen"), onScreen(portal, QStringLiteral("deskRetentionStatus"))},
        {QStringLiteral("storeError"), portal.store.error()},
        {QStringLiteral("selectedIds"), QJsonArray::fromStringList(selection(portal))},
        {QStringLiteral("orderedIds"), QJsonArray::fromStringList(portal.ids())},
        {QStringLiteral("rows"), rows},
        {QStringLiteral("diskFiles"), disk}};
    const QDir root(directory);
    if (!writeBytes(root.filePath(stage + QStringLiteral(".json")),
                    QJsonDocument(state).toJson(QJsonDocument::Indented), error))
        return false;
    const QImage screen = portal.window->grabWindow();
    if (screen.isNull() || !screen.save(root.filePath(stage + QStringLiteral(".png")))) {
        error = QStringLiteral("Cannot capture actual portal window at %1").arg(stage);
        return false;
    }
    return true;
}
}

class F036Capacity final : public QObject
{
    Q_OBJECT
public:
    QString evidenceDirectory;

private slots:
    void capacityIsAtomicAndDurable();
};

void F036Capacity::capacityIsAtomicAndDurable()
{
    const QString evidenceRoot = qEnvironmentVariable("W7_F036_EVIDENCE");
    QVERIFY2(!evidenceRoot.isEmpty(), "The isolated private runner must set W7_F036_EVIDENCE");
    QVERIFY(QDir().mkpath(evidenceRoot));
    QTemporaryDir directory(QDir(evidenceRoot).filePath(QStringLiteral("capacity-XXXXXX")));
    QVERIFY(directory.isValid());
    // Keep only our tiny sources, real generated store and observed evidence.
    directory.setAutoRemove(false);
    evidenceDirectory = directory.path();
    const QString storage = directory.filePath(QStringLiteral("store"));
    QString error;
    QByteArray offered;

    QList<Sample> samples{
        {directory.filePath(QStringLiteral("inputs/甲 目录/同名.bmp")), tinyBitmap(qRgb(17, 34, 51)), {}, true},
        {directory.filePath(QStringLiteral("inputs/乙 目录/同名.bmp")), tinyBitmap(qRgb(51, 34, 17)), {}, true}};
    QVERIFY(!samples.at(0).bytes.isEmpty());
    QCOMPARE(samples.at(0).bytes.size(), samples.at(1).bytes.size());
    QVERIFY(samples.at(0).bytes != samples.at(1).bytes);
    QCOMPARE(QFileInfo(samples.at(0).path).fileName(), QFileInfo(samples.at(1).path).fileName());
    for (const Sample &sample : samples)
        QVERIFY2(writeBytes(sample.path, sample.bytes, error), qPrintable(error));

    Sample lastSlot{directory.filePath(QStringLiteral("inputs/边界/最后一项.bmp")),
                    tinyBitmap(qRgb(70, 130, 40)), {}, true};
    Sample refused{directory.filePath(QStringLiteral("inputs/边界/不应被加入.bmp")),
                   tinyBitmap(qRgb(130, 40, 70)), {}, true};
    QVERIFY(!lastSlot.bytes.isEmpty() && !refused.bytes.isEmpty());
    QVERIFY2(writeBytes(lastSlot.path, lastSlot.bytes, error), qPrintable(error));
    QVERIFY2(writeBytes(refused.path, refused.bytes, error), qPrintable(error));

    QVariantList persistedRows;
    QStringList durableIds;
    Disk durableDisk;
    {
        PortalFixture portal(storage);
        QVERIFY2(portal.open(), qPrintable(portal.error));
        QVERIFY2(portal.store.error().isEmpty(), qPrintable(portal.store.error()));
        QCOMPARE(portal.store.maximumItems(), capacity);
        QVERIFY(portal.ids().isEmpty());
        QTRY_VERIFY_WITH_TIMEOUT(showsCount(portal, 0), 2000);

        QVERIFY(pasteUris(portal, {QUrl::fromLocalFile(samples.at(0).path),
                                  QUrl::fromLocalFile(samples.at(1).path)}, offered));
        QTRY_COMPARE_WITH_TIMEOUT(portal.ids().size(), 2, 2000);
        samples[0].id = portal.ids().at(0);
        samples[1].id = portal.ids().at(1);
        QVERIFY(!samples.at(0).id.isEmpty() && !samples.at(1).id.isEmpty());
        QVERIFY(samples.at(0).id != samples.at(1).id);
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));

        const QString pinName = QStringLiteral("deskPin_") + samples.at(0).id;
        QTRY_VERIFY_WITH_TIMEOUT(onScreen(portal, pinName), 2000);
        QVERIFY(portal.click(pinName));
        QTRY_VERIFY_WITH_TIMEOUT(portal.store.item(samples.at(0).id).value(QStringLiteral("pinned")).toBool(), 2000);
        samples[0].pinned = true;
        QTRY_COMPARE_WITH_TIMEOUT(labelText(portal, pinName), QStringLiteral("已固定"), 2000);
        const QStringList guardIds = portal.ids();
        const QVariantList guardRows = portal.store.items();
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("01-pinned-guards"), portal, offered, error), qPrintable(error));

        QList<QUrl> batch;
        const int batchSize = capacity - int(samples.size()) - 1;
        batch.reserve(batchSize);
        for (int i = 0; i < batchSize; ++i) {
            Sample sample{
                directory.filePath(QStringLiteral("inputs/日常 批次/文件 %1.txt").arg(i + 1, 3, 10, QLatin1Char('0'))),
                QStringLiteral("F036 tiny reference %1\r\n完整原文 %1\n").arg(i + 1).toUtf8(), {}};
            QVERIFY2(writeBytes(sample.path, sample.bytes, error), qPrintable(error));
            batch.append(QUrl::fromLocalFile(sample.path));
            samples.append(sample);
        }
        QVERIFY(pasteUris(portal, batch, offered));
        QTRY_COMPARE_WITH_TIMEOUT(portal.ids().size(), capacity - 1, 2000);
        QTRY_VERIFY_WITH_TIMEOUT(showsCount(portal, capacity - 1), 2000);
        const QStringList ids199 = portal.ids();
        QCOMPARE(ids199.mid(batchSize), guardIds);
        QCOMPARE(portal.store.items().mid(batchSize), guardRows);
        for (int i = 0; i < batchSize; ++i)
            samples[i + 2].id = ids199.at(i);
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));
        const QVariantList rows199 = portal.store.items();
        const QStringList selected199 = selection(portal);
        Disk disk199;
        QVERIFY2(readDisk(portal.storageDirectory, disk199, error), qPrintable(error));
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("02-one-slot-left"), portal, offered, error), qPrintable(error));

        // At 199, normalization reaches a duplicate and one new original before
        // the last URI overflows. Neither the duplicate move nor that prefix may commit.
        QSignalSpy overfillFailure(&portal.store, &DeskStore::operationFailed);
        QVERIFY(overfillFailure.isValid());
        QVERIFY(pasteUris(portal, {QUrl::fromLocalFile(samples.at(0).path),
                                  QUrl::fromLocalFile(lastSlot.path), QUrl::fromLocalFile(refused.path)}, offered));
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("03-overfill-rejected"), portal, offered, error), qPrintable(error));
        QCOMPARE(overfillFailure.size(), 1);
        QVERIFY2(showsCapacityRefusal(portal, overfillFailure.first().first().toString()),
                 qPrintable(labelText(portal, QStringLiteral("deskRetentionStatus"))));
        QVERIFY(showsCount(portal, capacity - 1));
        QCOMPARE(portal.ids(), ids199);
        QVERIFY(portal.store.portalReady() && !portal.store.portalBusy());
        QCOMPARE(portal.store.items(), rows199);
        QVERIFY(!QFileInfo::exists(QDir(storage).filePath(QStringLiteral("desk.json"))));
        QCOMPARE(selection(portal), selected199);
        Disk after;
        QVERIFY2(readDisk(portal.storageDirectory, after, error), qPrintable(error));
        QVERIFY2(after == disk199, "Overfilling paste changed the manifest or created/deleted/changed a saved original");
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));

        QVERIFY(pasteUris(portal, {QUrl::fromLocalFile(lastSlot.path)}, offered));
        QTRY_COMPARE_WITH_TIMEOUT(portal.ids().size(), capacity, 2000);
        QTRY_VERIFY_WITH_TIMEOUT(showsCount(portal, capacity), 2000);
        QVERIFY2(portal.store.error().isEmpty(), qPrintable(portal.store.error()));
        lastSlot.id = portal.ids().first();
        QVERIFY(!ids199.contains(lastSlot.id));
        samples.append(lastSlot);
        QCOMPARE(portal.ids().mid(1), ids199);
        QCOMPARE(portal.store.items().mid(1), rows199);
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));
        const QVariantList fullRows = portal.store.items();
        const QStringList fullIds = portal.ids();
        const QStringList fullSelection = selection(portal);
        Disk fullDisk;
        QVERIFY2(readDisk(portal.storageDirectory, fullDisk, error), qPrintable(error));
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("04-full"), portal, offered, error), qPrintable(error));

        QSignalSpy fullNewFailure(&portal.store, &DeskStore::operationFailed);
        QVERIFY(fullNewFailure.isValid());
        QVERIFY(pasteUris(portal, {QUrl::fromLocalFile(refused.path)}, offered));
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("05-full-new-rejected"), portal, offered, error), qPrintable(error));
        QCOMPARE(fullNewFailure.size(), 1);
        QVERIFY2(showsCapacityRefusal(portal, fullNewFailure.first().first().toString()),
                 qPrintable(labelText(portal, QStringLiteral("deskRetentionStatus"))));
        QVERIFY(showsCount(portal, capacity));
        QCOMPARE(portal.ids(), fullIds);
        QVERIFY(portal.store.portalReady() && !portal.store.portalBusy());
        QCOMPARE(portal.store.items(), fullRows);
        QCOMPARE(selection(portal), fullSelection);
        QVERIFY2(readDisk(portal.storageDirectory, after, error), qPrintable(error));
        QVERIFY2(after == fullDisk, "Full-capacity rejection changed existing storage or left an orphan blob");

        QSignalSpy fullMixedFailure(&portal.store, &DeskStore::operationFailed);
        QVERIFY(fullMixedFailure.isValid());
        QVERIFY(pasteUris(portal, {QUrl::fromLocalFile(samples.at(0).path),
                                  QUrl::fromLocalFile(refused.path)}, offered));
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("06-full-mixed-rejected"), portal, offered, error), qPrintable(error));
        QCOMPARE(fullMixedFailure.size(), 1);
        QVERIFY2(showsCapacityRefusal(portal, fullMixedFailure.first().first().toString()),
                 qPrintable(labelText(portal, QStringLiteral("deskRetentionStatus"))));
        QVERIFY(showsCount(portal, capacity));
        QCOMPARE(portal.ids(), fullIds);
        QVERIFY(portal.store.portalReady() && !portal.store.portalBusy());
        QCOMPARE(portal.store.items(), fullRows);
        QCOMPARE(selection(portal), fullSelection);
        QVERIFY2(readDisk(portal.storageDirectory, after, error), qPrintable(error));
        QVERIFY2(after == fullDisk, "Rejected mixed paste moved/mutated a duplicate or changed saved files");
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));
        QByteArray refusedBytes;
        QVERIFY2(readBytes(refused.path, refusedBytes, error), qPrintable(error));
        QCOMPARE(refusedBytes, refused.bytes);

        // A duplicate alone is admitted even at 200. Only its ordinary move to
        // the front is allowed: its ID, pin, metadata and all other rows survive.
        const int guardIndex = fullIds.indexOf(samples.at(0).id);
        QVERIFY(guardIndex > 0);
        QVariantList duplicateRows = fullRows;
        const QVariant pinnedGuard = duplicateRows.takeAt(guardIndex);
        duplicateRows.prepend(pinnedGuard);
        QStringList duplicateIds = fullIds;
        duplicateIds.removeAt(guardIndex);
        duplicateIds.prepend(samples.at(0).id);
        QVERIFY(pasteUris(portal, {QUrl::fromLocalFile(samples.at(0).path)}, offered));
        QTRY_COMPARE_WITH_TIMEOUT(portal.ids(), duplicateIds, 2000);
        QTRY_VERIFY_WITH_TIMEOUT(showsCount(portal, capacity), 2000);
        QVERIFY2(portal.store.error().isEmpty(), qPrintable(portal.store.error()));
        QCOMPARE(portal.store.items(), duplicateRows);
        QCOMPARE(selection(portal), QStringList{samples.at(0).id});
        QTRY_VERIFY_WITH_TIMEOUT(onScreen(portal, pinName), 2000);
        QCOMPARE(labelText(portal, pinName), QStringLiteral("已固定"));
        QVERIFY2(checkSamples(portal, samples, error), qPrintable(error));
        QVERIFY2(readDisk(portal.storageDirectory, after, error), qPrintable(error));
        QCOMPARE(after.keys(), fullDisk.keys());
        QVERIFY2(blobs(after) == blobs(fullDisk), "A true duplicate added, evicted or rewrote a service blob");
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("07-full-duplicate-reused"), portal, offered, error), qPrintable(error));
        persistedRows = durableRows(portal.store);
        durableIds = portal.ids();
        durableDisk = after;
    }

    {
        PortalFixture reopened(storage);
        QVERIFY2(reopened.open(), qPrintable(reopened.error));
        QVERIFY2(reopened.store.error().isEmpty(), qPrintable(reopened.store.error()));
        QTRY_VERIFY_WITH_TIMEOUT(showsCount(reopened, capacity), 2000);
        QCOMPARE(reopened.ids(), durableIds);
        QCOMPARE(durableRows(reopened.store), persistedRows);
        QVERIFY2(checkSamples(reopened, samples, error), qPrintable(error));
        const QString pinName = QStringLiteral("deskPin_") + samples.at(0).id;
        QTRY_VERIFY_WITH_TIMEOUT(onScreen(reopened, pinName), 2000);
        QCOMPARE(labelText(reopened, pinName), QStringLiteral("已固定"));
        Disk after;
        QVERIFY2(readDisk(reopened.storageDirectory, after, error), qPrintable(error));
        QVERIFY2(after == durableDisk, "Reopening changed the persisted rows or saved originals");
        QVERIFY2(capture(evidenceDirectory, QStringLiteral("08-reopened"), reopened, {}, error), qPrintable(error));
    }
}

int runF036Capacity(int argc, char **argv)
{
    F036Capacity test;
    const int result = QTest::qExec(&test, argc, argv);
    const QString evidence = qEnvironmentVariable("W7_F036_EVIDENCE");
    const QJsonObject exit{{QStringLiteral("qtestExitCode"), result},
                           {QStringLiteral("evidenceDirectory"), test.evidenceDirectory}};
    QString error;
    if (evidence.isEmpty()
        || !writeBytes(QDir(evidence).filePath(QStringLiteral("capacity-exit.json")),
                       QJsonDocument(exit).toJson(QJsonDocument::Indented), error)) {
        qWarning().noquote() << "Cannot save F036 capacity exit evidence:" << error;
        return result == 0 ? 1 : result;
    }
    qInfo().noquote() << "F036 capacity QTest exit:" << result << "evidence:" << test.evidenceDirectory;
    return result;
}

#include "capacity.moc"
