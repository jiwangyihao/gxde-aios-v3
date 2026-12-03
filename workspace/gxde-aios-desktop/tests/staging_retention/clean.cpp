#include "portal_fixture.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMimeData>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>

#include <sys/stat.h>
#include <unistd.h>

namespace {

bool writeBytes(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.flush();
}

QByteArray readBytes(const QString &path)
{
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}

QString pasteOne(PortalFixture &portal, QMimeData *mime)
{
    const QStringList before = portal.ids();
    if (!portal.paste(mime))
        return {};
    const QStringList after = portal.ids();
    if (after.size() != before.size() + 1)
        return {};
    for (const QString &id : after) {
        if (!before.contains(id))
            return id;
    }
    return {};
}

QString pasteText(PortalFixture &portal, const QString &text)
{
    auto *mime = new QMimeData;
    mime->setText(text);
    return pasteOne(portal, mime);
}

QString visibleText(const PortalFixture &portal, const QString &name)
{
    const auto *item = portal.item(name);
    return item && item->isVisible() ? item->property("text").toString() : QString();
}

bool saveView(PortalFixture &portal, const QString &path)
{
    const QImage image = portal.window->grabWindow();
    return !image.isNull() && image.save(path);
}

} // namespace

class F036Cleanup : public QObject
{
    Q_OBJECT

private slots:
    void confirmedMissingOnly();
    void coldCleanupUsesObservedParent();
    void unreadableManifestDoesNotAnnounceCleanup();
};

void F036Cleanup::confirmedMissingOnly()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString evidence = qEnvironmentVariable("W7_F036_EVIDENCE");
    QVERIFY2(!evidence.isEmpty(), "The private F036 runner must provide its evidence directory.");
    QVERIFY(QDir().mkpath(evidence));
    const QDir artifacts(evidence);
    const QString sources = directory.filePath(QStringLiteral("sources"));
    const QString storage = directory.filePath(QStringLiteral("store"));
    QVERIFY(QDir().mkpath(sources));
    const QDir sourceDir(sources);
    const QString absentParent = sourceDir.filePath(QStringLiteral("absent-parent"));
    const QString replacedParent = sourceDir.filePath(QStringLiteral("replaced-parent"));
    const QString freshParent = sourceDir.filePath(QStringLiteral("fresh-parent"));
    const QString aliasedParent = sourceDir.filePath(QStringLiteral("aliased-parent"));
    QVERIFY(QDir().mkpath(absentParent));
    QVERIFY(QDir().mkpath(replacedParent));
    QVERIFY(QDir().mkpath(freshParent));
    QVERIFY(QDir().mkpath(aliasedParent + QStringLiteral("/nested")));

    const QString absentParentSource = absentParent + QStringLiteral("/source.txt");
    const QString replacedParentSource = replacedParent + QStringLiteral("/source.txt");
    const QString freshParentSource = freshParent + QStringLiteral("/source.txt");
    const QString aliasedParentSource = aliasedParent + QStringLiteral("/nested/source.txt");
    const QString dangling = sourceDir.filePath(QStringLiteral("dangling.txt"));
    const QString changedType = sourceDir.filePath(QStringLiteral("changed-type.txt"));
    const QString originalSource = sourceDir.filePath(QStringLiteral("owned.png"));
    const QString guard = sourceDir.filePath(QStringLiteral("healthy.txt"));
    const QString pinned = sourceDir.filePath(QStringLiteral("pinned.txt"));
    const QString missing = sourceDir.filePath(QStringLiteral("missing.txt"));
    const QByteArray sourceBytes("F036 self-created source bytes\n");
    const QByteArray replacementBytes("F036 replacement, not a directory\n");
    const QByteArray nestedBytes("F036 guard inside the replacement directory\n");
    const QStringList references{absentParentSource, replacedParentSource, freshParentSource, aliasedParentSource,
                                 dangling, changedType, guard, pinned, missing};
    for (const QString &path : references)
        QVERIFY(writeBytes(path, sourceBytes));
    QImage image(3, 2, QImage::Format_ARGB32);
    image.fill(qRgba(27, 83, 149, 255));
    QVERIFY(image.save(originalSource, "PNG"));
    const QByteArray originalBytes = readBytes(originalSource);
    QVERIFY(!originalBytes.isEmpty());
    QVERIFY(writeBytes(artifacts.filePath(QStringLiteral("cleanup-input-original.png")), originalBytes));

    const QString text = QStringLiteral("F036 locally pasted text remains intact.\nSecond line.");
    const QString link = QStringLiteral("https://retention.invalid/self-created-link");
    const QString manifest = QDir(storage).filePath(QStringLiteral("desk.json"));
    const QString countName = QStringLiteral("deskRetentionCount");
    const QString statusName = QStringLiteral("deskRetentionStatus");
    QHash<QString, QString> ids;
    QString textId, linkId, savedPath;
    QStringList retained;
    QByteArray cleanedManifest;
    struct stat committed {};
    {
        PortalFixture portal(storage);
        QVERIFY2(portal.open(), qPrintable(portal.error));
        textId = pasteText(portal, text);
        QVERIFY2(!textId.isEmpty(), qPrintable(portal.error));
        linkId = pasteText(portal, link);
        QVERIFY2(!linkId.isEmpty(), qPrintable(portal.error));

        // Pin while its real control is on screen. The final rows keep the
        // pinned reference, healthy guard and saved original visible together.
        const QStringList paths{absentParentSource, replacedParentSource, freshParentSource, aliasedParentSource,
                                dangling, changedType, originalSource, guard, pinned, missing};
        for (const QString &path : paths) {
            auto *mime = new QMimeData;
            mime->setUrls({QUrl::fromLocalFile(path)});
            const QString id = pasteOne(portal, mime);
            QVERIFY2(!id.isEmpty(), qPrintable(portal.error));
            ids.insert(path, id);
            if (path == pinned) {
                QVERIFY(portal.click(QStringLiteral("deskPin_") + id));
                QTRY_VERIFY(portal.store.item(id).value(QStringLiteral("pinned")).toBool());
                QTRY_COMPARE(visibleText(portal, QStringLiteral("deskPin_") + id), QStringLiteral("已固定"));
            }
        }
        for (const QString &path : references)
            QVERIFY(!portal.store.item(ids.value(path)).value(QStringLiteral("owned")).toBool());
        const QVariantMap saved = portal.store.item(ids.value(originalSource));
        QVERIFY(saved.value(QStringLiteral("owned")).toBool());
        savedPath = saved.value(QStringLiteral("url")).toUrl().toLocalFile();
        QVERIFY(!savedPath.isEmpty());
        QVERIFY(savedPath != originalSource);
        QCOMPARE(readBytes(savedPath), originalBytes);
        const QStringList staged = portal.ids();
        QTRY_COMPARE(visibleText(portal, countName), QStringLiteral("%1 / %2").arg(staged.size()).arg(portal.store.maximumItems()));

        // Only self-created sources are changed. Keep backup bytes for all
        // counterexamples, so cleanup must preserve both their rows and data.
        QVERIFY(QFile::remove(missing));
        QVERIFY(QFile::remove(pinned));
        QVERIFY(QFile::remove(originalSource));
        QVERIFY(QFile::rename(changedType, changedType + QStringLiteral(".kept")));
        QVERIFY(QDir().mkdir(changedType));
        QVERIFY(writeBytes(changedType + QStringLiteral("/guard.txt"), nestedBytes));
        QVERIFY(QFile::rename(dangling, dangling + QStringLiteral(".kept")));
        const QByteArray absentTarget = QFile::encodeName(sourceDir.filePath(QStringLiteral("absent-symlink-target")));
        const QByteArray danglingName = QFile::encodeName(dangling);
        QCOMPARE(::symlink(absentTarget.constData(), danglingName.constData()), 0);
        QVERIFY(QFileInfo(dangling).isSymLink());
        QVERIFY(!QFileInfo(dangling).exists());
        QVERIFY(QDir().rename(absentParent, absentParent + QStringLiteral(".kept")));
        QVERIFY(QDir().rename(replacedParent, replacedParent + QStringLiteral(".kept")));
        QVERIFY(writeBytes(replacedParent, replacementBytes));
        QVERIFY(QDir().rename(freshParent, freshParent + QStringLiteral(".kept")));
        QVERIFY(QDir().mkdir(freshParent));
        QVERIFY(QDir().rename(aliasedParent, aliasedParent + QStringLiteral(".kept")));
        const QString alternateParent = sourceDir.filePath(QStringLiteral("alternate-parent"));
        QVERIFY(QDir().mkpath(alternateParent + QStringLiteral("/nested")));
        const QByteArray aliasTarget = QFile::encodeName(alternateParent);
        const QByteArray aliasName = QFile::encodeName(aliasedParent);
        QCOMPARE(::symlink(aliasTarget.constData(), aliasName.constData()), 0);
        QVERIFY(!portal.store.item(ids.value(changedType)).value(QStringLiteral("available")).toBool());
        QVERIFY(!portal.store.item(ids.value(freshParentSource)).value(QStringLiteral("available")).toBool());
        QVERIFY(!portal.store.item(ids.value(dangling)).value(QStringLiteral("available")).toBool());
        QVERIFY(!portal.store.item(ids.value(pinned)).value(QStringLiteral("available")).toBool());
        QVERIFY(portal.store.item(ids.value(originalSource)).value(QStringLiteral("available")).toBool());
        QVERIFY(!portal.store.item(ids.value(originalSource)).value(QStringLiteral("sourceAvailable")).toBool());

        // A real storage failure must not remove a row or announce success.
        // A directory at the manifest path works even under a privileged runner.
        const QByteArray beforeFailure = readBytes(manifest);
        QVERIFY(!beforeFailure.isEmpty());
        QVERIFY(writeBytes(artifacts.filePath(QStringLiteral("cleanup-before.json")), beforeFailure));
        const QString manifestBackup = manifest + QStringLiteral(".kept");
        QVERIFY(QFile::rename(manifest, manifestBackup));
        QVERIFY(QDir().mkdir(manifest));
        QSignalSpy notices(&portal.store, &DeskStore::notice);
        QSignalSpy failures(&portal.store, &DeskStore::operationFailed);
        QVERIFY(portal.cleanMissing());
        QTRY_COMPARE(failures.size(), 1);
        QCOMPARE(notices.size(), 0);
        QCOMPARE(portal.ids(), staged);
        QVERIFY(!portal.store.error().isEmpty());
        QTRY_VERIFY(visibleText(portal, statusName).contains(portal.store.error()));
        QCOMPARE(visibleText(portal, countName), QStringLiteral("%1 / %2").arg(staged.size()).arg(portal.store.maximumItems()));
        QVERIFY(saveView(portal, artifacts.filePath(QStringLiteral("cleanup-storage-failure.png"))));
        QCOMPARE(readBytes(manifestBackup), beforeFailure);
        QVERIFY(QDir().rmdir(manifest));
        QVERIFY(QFile::rename(manifestBackup, manifest));

        retained = staged;
        QCOMPARE(retained.removeAll(ids.value(missing)), 1);
        QVERIFY(portal.cleanMissing());
        QTRY_COMPARE(portal.ids(), retained);
        QTRY_VERIFY(visibleText(portal, statusName).contains(QStringLiteral("已清理 1 项已确认缺失且未固定的引用")));
        QVERIFY(visibleText(portal, statusName).contains(QStringLiteral("已保存原件")));
        QVERIFY(visibleText(portal, statusName).contains(QStringLiteral("均已保留")));
        QTRY_COMPARE(visibleText(portal, countName), QStringLiteral("%1 / %2").arg(retained.size()).arg(portal.store.maximumItems()));
        QCOMPARE(notices.size(), 1);
        QVERIFY(portal.store.error().isEmpty());
        QVERIFY(portal.store.item(ids.value(missing)).isEmpty());
        QVERIFY(portal.store.item(ids.value(pinned)).value(QStringLiteral("pinned")).toBool());
        QCOMPARE(portal.store.item(textId).value(QStringLiteral("text")).toString(), text);
        QCOMPARE(portal.store.item(linkId).value(QStringLiteral("text")).toString(), link);
        QCOMPARE(readBytes(savedPath), originalBytes);
        QCOMPARE(readBytes(guard), sourceBytes);
        QVERIFY(QFileInfo(changedType).isDir());
        QCOMPARE(readBytes(changedType + QStringLiteral(".kept")), sourceBytes);
        QCOMPARE(readBytes(changedType + QStringLiteral("/guard.txt")), nestedBytes);
        QVERIFY(QFileInfo(dangling).isSymLink());
        QCOMPARE(readBytes(dangling + QStringLiteral(".kept")), sourceBytes);
        QCOMPARE(readBytes(absentParent + QStringLiteral(".kept/source.txt")), sourceBytes);
        QCOMPARE(readBytes(replacedParent + QStringLiteral(".kept/source.txt")), sourceBytes);
        QCOMPARE(readBytes(replacedParent), replacementBytes);
        QVERIFY(QFileInfo(freshParent).isDir());
        QCOMPARE(readBytes(freshParent + QStringLiteral(".kept/source.txt")), sourceBytes);
        QVERIFY(QFileInfo(aliasedParent).isSymLink());
        QCOMPARE(readBytes(aliasedParent + QStringLiteral(".kept/nested/source.txt")), sourceBytes);
        QVERIFY(saveView(portal, artifacts.filePath(QStringLiteral("cleanup-confirmed-missing.png"))));

        cleanedManifest = readBytes(manifest);
        QVERIFY(!cleanedManifest.isEmpty());
        const QByteArray manifestName = QFile::encodeName(manifest);
        QCOMPARE(::stat(manifestName.constData(), &committed), 0);
        QSignalSpy changes(&portal.store, &DeskStore::itemsChanged);
        QVERIFY(portal.cleanMissing());
        QTRY_VERIFY(visibleText(portal, statusName).startsWith(QStringLiteral("没有可清理的已确认缺失且未固定的引用")));
        QCOMPARE(notices.size(), 2);
        QCOMPARE(changes.size(), 0);
        QCOMPARE(portal.ids(), retained);
        QCOMPARE(readBytes(manifest), cleanedManifest);
        struct stat unchanged {};
        QCOMPARE(::stat(manifestName.constData(), &unchanged), 0);
        QCOMPARE(unchanged.st_dev, committed.st_dev);
        QCOMPARE(unchanged.st_ino, committed.st_ino);
        QCOMPARE(unchanged.st_mtim.tv_sec, committed.st_mtim.tv_sec);
        QCOMPARE(unchanged.st_mtim.tv_nsec, committed.st_mtim.tv_nsec);
        QCOMPARE(unchanged.st_ctim.tv_sec, committed.st_ctim.tv_sec);
        QCOMPARE(unchanged.st_ctim.tv_nsec, committed.st_ctim.tv_nsec);
        QVERIFY(saveView(portal, artifacts.filePath(QStringLiteral("cleanup-noop.png"))));
    }

    // Construct a new product store and PortalWindow, not a reused model.
    PortalFixture reopened(storage);
    QVERIFY2(reopened.open(), qPrintable(reopened.error));
    QCOMPARE(reopened.ids(), retained);
    QTRY_COMPARE(visibleText(reopened, countName), QStringLiteral("%1 / %2").arg(retained.size()).arg(reopened.store.maximumItems()));
    QVERIFY(reopened.store.item(ids.value(missing)).isEmpty());
    QVERIFY(reopened.store.item(ids.value(pinned)).value(QStringLiteral("pinned")).toBool());
    QVERIFY(!reopened.store.item(ids.value(changedType)).value(QStringLiteral("available")).toBool());
    QVERIFY(!reopened.store.item(ids.value(dangling)).value(QStringLiteral("available")).toBool());
    const QVariantMap saved = reopened.store.item(ids.value(originalSource));
    QVERIFY(saved.value(QStringLiteral("owned")).toBool());
    QVERIFY(saved.value(QStringLiteral("available")).toBool());
    QVERIFY(!saved.value(QStringLiteral("sourceAvailable")).toBool());
    QCOMPARE(saved.value(QStringLiteral("url")).toUrl().toLocalFile(), savedPath);
    QCOMPARE(reopened.store.item(textId).value(QStringLiteral("text")).toString(), text);
    QCOMPARE(reopened.store.item(linkId).value(QStringLiteral("text")).toString(), link);
    QVERIFY(reopened.cleanMissing());
    QTRY_VERIFY(visibleText(reopened, statusName).startsWith(QStringLiteral("没有可清理的已确认缺失且未固定的引用")));
    QCOMPARE(reopened.ids(), retained);
    QCOMPARE(readBytes(manifest), cleanedManifest);
    struct stat reopenedState {};
    QCOMPARE(::stat(QFile::encodeName(manifest).constData(), &reopenedState), 0);
    QCOMPARE(reopenedState.st_ino, committed.st_ino);
    QCOMPARE(reopenedState.st_mtim.tv_sec, committed.st_mtim.tv_sec);
    QCOMPARE(reopenedState.st_mtim.tv_nsec, committed.st_mtim.tv_nsec);
    QCOMPARE(readBytes(savedPath), originalBytes);
    QCOMPARE(readBytes(guard), sourceBytes);
    QCOMPARE(readBytes(changedType + QStringLiteral("/guard.txt")), nestedBytes);
    QVERIFY(QFileInfo(dangling).isSymLink());
    QCOMPARE(readBytes(replacedParent), replacementBytes);
    QVERIFY(QFileInfo(freshParent).isDir());
    QCOMPARE(readBytes(freshParent + QStringLiteral(".kept/source.txt")), sourceBytes);
    QVERIFY(saveView(reopened, artifacts.filePath(QStringLiteral("cleanup-cold-reopen.png"))));
    QVERIFY(writeBytes(artifacts.filePath(QStringLiteral("cleanup-desk.json")), cleanedManifest));
    QVERIFY(writeBytes(artifacts.filePath(QStringLiteral("cleanup-preserved-original.png")), readBytes(savedPath)));
}

void F036Cleanup::coldCleanupUsesObservedParent()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString storage = directory.filePath(QStringLiteral("store"));
    const QString knownParent = directory.filePath(QStringLiteral("known-parent"));
    const QString replacedParent = directory.filePath(QStringLiteral("replaced-parent"));
    QVERIFY(QDir().mkpath(knownParent));
    QVERIFY(QDir().mkpath(replacedParent));
    const QString missing = knownParent + QStringLiteral("/missing.txt");
    const QString moved = replacedParent + QStringLiteral("/moved.txt");
    const QString legacy = knownParent + QStringLiteral("/legacy.txt");
    const QByteArray bytes("F036 cold parent identity source\n");
    QVERIFY(writeBytes(missing, bytes));
    QVERIFY(writeBytes(moved, bytes));
    QVERIFY(writeBytes(legacy, bytes));
    QString missingId, movedId, legacyId;
    {
        PortalFixture portal(storage);
        QVERIFY2(portal.open(), qPrintable(portal.error));
        auto *missingMime = new QMimeData;
        missingMime->setUrls({QUrl::fromLocalFile(missing)});
        missingId = pasteOne(portal, missingMime);
        QVERIFY2(!missingId.isEmpty(), qPrintable(portal.error));
        auto *movedMime = new QMimeData;
        movedMime->setUrls({QUrl::fromLocalFile(moved)});
        movedId = pasteOne(portal, movedMime);
        QVERIFY2(!movedId.isEmpty(), qPrintable(portal.error));
        auto *legacyMime = new QMimeData;
        legacyMime->setUrls({QUrl::fromLocalFile(legacy)});
        legacyId = pasteOne(portal, legacyMime);
        QVERIFY2(!legacyId.isEmpty(), qPrintable(portal.error));
    }
    // Reproduce a version-1 row written before optional parent witnesses existed.
    // All rows and payloads still originate from the real native-paste path.
    const QString manifest = QDir(storage).filePath(QStringLiteral("desk.json"));
    QJsonObject state = QJsonDocument::fromJson(readBytes(manifest)).object();
    QJsonArray rows = state.value(QStringLiteral("items")).toArray();
    for (qsizetype index = 0; index < rows.size(); ++index) {
        QJsonObject row = rows.at(index).toObject();
        if (row.value(QStringLiteral("id")).toString() == legacyId) {
            row.remove(QStringLiteral("sourceParentIdentity"));
            rows.replace(index, row);
        }
    }
    state.insert(QStringLiteral("items"), rows);
    QVERIFY(writeBytes(manifest, QJsonDocument(state).toJson(QJsonDocument::Compact)));
    // All three leaves are absent on a cold load; only one still has its
    // observed parent. A missing legacy witness must not be guessed on reload.
    QVERIFY(QFile::remove(missing));
    QVERIFY(QFile::remove(legacy));
    QVERIFY(QDir().rename(replacedParent, replacedParent + QStringLiteral(".kept")));
    QVERIFY(QDir().mkdir(replacedParent));
    PortalFixture reopened(storage);
    QVERIFY2(reopened.open(), qPrintable(reopened.error));
    QVERIFY(reopened.ids().contains(missingId));
    QVERIFY(reopened.ids().contains(movedId));
    QVERIFY(reopened.ids().contains(legacyId));
    QVERIFY(reopened.cleanMissing());
    QTRY_COMPARE(reopened.ids(), QStringList({legacyId, movedId}));
    QTRY_VERIFY(visibleText(reopened, QStringLiteral("deskRetentionStatus"))
                    .contains(QStringLiteral("已清理 1 项已确认缺失且未固定的引用")));
    QTRY_COMPARE(visibleText(reopened, QStringLiteral("deskRetentionCount")),
                 QStringLiteral("2 / %1").arg(reopened.store.maximumItems()));
    QVERIFY(QFileInfo(replacedParent).isDir());
    QCOMPARE(readBytes(replacedParent + QStringLiteral(".kept/moved.txt")), bytes);
    const QString evidence = qEnvironmentVariable("W7_F036_EVIDENCE");
    QVERIFY(!evidence.isEmpty());
    QVERIFY(QDir().mkpath(evidence));
    QVERIFY(saveView(reopened, QDir(evidence).filePath(QStringLiteral("cleanup-cold-parent-identity.png"))));
    QVERIFY(reopened.cleanMissing());
    QTRY_VERIFY(visibleText(reopened, QStringLiteral("deskRetentionStatus"))
                    .startsWith(QStringLiteral("没有可清理的已确认缺失且未固定的引用")));
    QCOMPARE(reopened.ids(), QStringList({legacyId, movedId}));

    // Only an explicit native re-stage of a now-existing legacy source can
    // establish a new witness. Cleanup can then confirm that leaf's absence.
    QVERIFY(writeBytes(legacy, bytes));
    auto *restaged = new QMimeData;
    restaged->setUrls({QUrl::fromLocalFile(legacy)});
    QVERIFY(reopened.paste(restaged));
    QVERIFY(reopened.store.item(legacyId).value(QStringLiteral("available")).toBool());
    QVERIFY(QFile::remove(legacy));
    QVERIFY(reopened.cleanMissing());
    QTRY_COMPARE(reopened.ids(), QStringList{movedId});
    QTRY_VERIFY(visibleText(reopened, QStringLiteral("deskRetentionStatus"))
                    .contains(QStringLiteral("已清理 1 项已确认缺失且未固定的引用")));
    QCOMPARE(readBytes(replacedParent + QStringLiteral(".kept/moved.txt")), bytes);
    QVERIFY(saveView(reopened, QDir(evidence).filePath(QStringLiteral("cleanup-restaged-identity.png"))));
}

void F036Cleanup::unreadableManifestDoesNotAnnounceCleanup()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString storage = directory.filePath(QStringLiteral("store"));
    const QString source = directory.filePath(QStringLiteral("source.txt"));
    const QByteArray bytes("F036 unreadable-manifest source guard\n");
    QVERIFY(writeBytes(source, bytes));
    {
        PortalFixture portal(storage);
        QVERIFY2(portal.open(), qPrintable(portal.error));
        auto *mime = new QMimeData;
        mime->setUrls({QUrl::fromLocalFile(source)});
        QVERIFY2(!pasteOne(portal, mime).isEmpty(), qPrintable(portal.error));
    }
    const QString manifest = QDir(storage).filePath(QStringLiteral("desk.json"));
    const QByteArray validManifest = readBytes(manifest);
    QVERIFY(!validManifest.isEmpty());
    const QString backup = manifest + QStringLiteral(".kept");
    QVERIFY(QFile::rename(manifest, backup));
    const QByteArray unreadable("{F036 incomplete manifest");
    QVERIFY(writeBytes(manifest, unreadable));
    PortalFixture reopened(storage);
    QVERIFY2(reopened.open(), qPrintable(reopened.error));
    QVERIFY(!reopened.store.error().isEmpty());
    QSignalSpy notices(&reopened.store, &DeskStore::notice);
    QSignalSpy failures(&reopened.store, &DeskStore::operationFailed);
    QVERIFY(reopened.cleanMissing());
    QTRY_COMPARE(failures.size(), 1);
    QCOMPARE(notices.size(), 0);
    QTRY_VERIFY(visibleText(reopened, QStringLiteral("deskRetentionStatus"))
                    .contains(QStringLiteral("未清理任何引用")));
    QCOMPARE(readBytes(manifest), unreadable);
    QCOMPARE(readBytes(backup), validManifest);
    QCOMPARE(readBytes(source), bytes);
    const QString evidence = qEnvironmentVariable("W7_F036_EVIDENCE");
    QVERIFY(!evidence.isEmpty());
    QVERIFY(QDir().mkpath(evidence));
    QVERIFY(saveView(reopened, QDir(evidence).filePath(QStringLiteral("cleanup-unreadable-manifest.png"))));
}

int runF036Cleanup(int argc, char **argv)
{
    F036Cleanup test;
    return QTest::qExec(&test, argc, argv);
}

#include "clean.moc"
