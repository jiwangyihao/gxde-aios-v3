#include "history/MessageVersionIndex.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QTemporaryDir>
#include <QTest>
#include <utility>
#ifdef Q_OS_UNIX
#include <unistd.h>
#endif

namespace {
const QUrl authority(QStringLiteral("http://127.0.0.1:31459/dsh"));
const MessageVersionRef original{QStringLiteral("source-session"), QStringLiteral("original-message"), 12};
const MessageVersionRef edited{QStringLiteral("a-child"), QStringLiteral("committed-message"), 8};
const MessageVersionRef sibling{QStringLiteral("b-child"), QStringLiteral("sibling-message"), 9};
const MessageVersionRef descendant{QStringLiteral("grandchild"), QStringLiteral("next-message"), 5};
const MessageVersionEdge edit{original, edited, 6, QStringLiteral("edit-request")};
const MessageVersionEdge otherEdit{original, sibling, 6, QStringLiteral("sibling-request")};
const MessageVersionEdge nextEdit{edited, descendant, 3, QStringLiteral("next-request")};
constexpr auto privateDirectory = QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner;
constexpr auto privateFile = QFile::ReadOwner | QFile::WriteOwner;

QVariantMap nodeMap(const MessageVersionRef &node, const MessageVersionRef &parent = {}, int cut = -1, int depth = 0) {
    return {{QStringLiteral("sessionId"), node.sessionId}, {QStringLiteral("messageId"), node.messageId},
            {QStringLiteral("seq"), node.seq}, {QStringLiteral("parentSessionId"), parent.sessionId},
            {QStringLiteral("parentMessageId"), parent.messageId}, {QStringLiteral("cutSeq"), cut},
            {QStringLiteral("depth"), depth}};
}

bool equalRef(const MessageVersionRef &a, const MessageVersionRef &b) {
    return a.sessionId == b.sessionId && a.messageId == b.messageId && a.seq == b.seq;
}

QString stateFile(const QString &directory) {
    const QStringList files = QDir(directory).entryList({QStringLiteral("*.json")}, QDir::Files);
    return files.size() == 1 ? QDir(directory).filePath(files.first()) : QString();
}

QByteArray contents(const QString &path) {
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}

bool replace(const QString &path, const QByteArray &bytes) {
    QFile file(path);
    if (!file.open(QIODevice::WriteOnly | QIODevice::Truncate)) return false;
    if (file.write(bytes) != bytes.size()) return false;
    file.close();
    return file.setPermissions(privateFile);
}
}

class MessageVersionIndexTest : public QObject {
    Q_OBJECT
private slots:
    void coldReopenPreservesReceiptsAndIndependentSelection() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        QString error;
        {
            MessageVersionIndex index(profile.path());
            QVERIFY2(index.open(authority, &error), qPrintable(error));
            QVERIFY2(index.record(edit, true, &error), qPrintable(error));
            QVERIFY(equalRef(index.selected(), edited));
        }
        const QVariantList expected{nodeMap(original), nodeMap(edited, original, 6, 1)};
        {
            MessageVersionIndex reopened(profile.path());
            QVERIFY2(reopened.open(authority, &error), qPrintable(error));
            QCOMPARE(reopened.family(original.sessionId, original.messageId), expected);
            QCOMPARE(reopened.family(edited.sessionId, edited.messageId), expected);
            QVERIFY(equalRef(reopened.selected(), edited));
            QVERIFY2(reopened.select(original, &error), qPrintable(error));
            QVERIFY2(reopened.record(edit, false, &error), qPrintable(error));
            QVERIFY(equalRef(reopened.selected(), original));
        }
        {
            MessageVersionIndex reopened(profile.path());
            QVERIFY2(reopened.open(authority, &error), qPrintable(error));
            QVERIFY(equalRef(reopened.selected(), original));
            QVERIFY2(reopened.record(edit, true, &error), qPrintable(error));
            QCOMPARE(reopened.family(edited.sessionId, edited.messageId), expected);
        }
        {
            MessageVersionIndex reopened(profile.path());
            QVERIFY2(reopened.open(authority, &error), qPrintable(error));
            QVERIFY(equalRef(reopened.selected(), edited));
            QVERIFY2(reopened.select({}, &error), qPrintable(error));
        }
        MessageVersionIndex cleared(profile.path());
        QVERIFY2(cleared.open(authority, &error), qPrintable(error));
        QVERIFY(equalRef(cleared.selected(), {}));
        QCOMPARE(cleared.family(edited.sessionId, edited.messageId), expected);
        cleared.reset();
        QVERIFY(cleared.family(original.sessionId, original.messageId).isEmpty());
        QVERIFY(!cleared.record(otherEdit, true, &error));
        QVERIFY(!error.isEmpty());
        QVERIFY2(cleared.open(authority, &error), qPrintable(error));
        QCOMPARE(cleared.family(original.sessionId, original.messageId), expected);
    }

    void familiesHaveRealParentsRegardlessOfReceiptOrder() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        QString error;
        MessageVersionIndex first(profile.filePath(QStringLiteral("first")));
        MessageVersionIndex second(profile.filePath(QStringLiteral("second")));
        QVERIFY2(first.open(authority, &error), qPrintable(error));
        QVERIFY2(second.open(authority, &error), qPrintable(error));
        for (const MessageVersionEdge &edge : {nextEdit, otherEdit, edit})
            QVERIFY2(first.record(edge, false, &error), qPrintable(error));
        for (const MessageVersionEdge &edge : {edit, otherEdit, nextEdit})
            QVERIFY2(second.record(edge, false, &error), qPrintable(error));
        const QVariantList expected{nodeMap(original), nodeMap(edited, original, 6, 1),
                                   nodeMap(descendant, edited, 3, 2), nodeMap(sibling, original, 6, 1)};
        QCOMPARE(first.family(descendant.sessionId, descendant.messageId), expected);
        QCOMPARE(second.family(sibling.sessionId, sibling.messageId), expected);
        MessageVersionIndex reopened(profile.filePath(QStringLiteral("first")));
        QVERIFY2(reopened.open(authority, &error), qPrintable(error));
        QCOMPARE(reopened.family(original.sessionId, original.messageId), expected);
    }

    void distinctMessagesWithinOneSessionNeverMerge() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        QString error;
        MessageVersionIndex index(profile.path());
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(edit, false, &error), qPrintable(error));
        const MessageVersionRef separate{original.sessionId, QStringLiteral("different-user-message"), 20};
        const MessageVersionEdge separateEdit{separate, sibling, 6, QStringLiteral("separate-request")};
        QVERIFY2(index.record(separateEdit, true, &error), qPrintable(error));
        // Even a different edit originating inside an existing child session remains a separate family.
        const MessageVersionRef inChild{edited.sessionId, QStringLiteral("another-message"), 18};
        const MessageVersionEdge separateChain{inChild, descendant, 3, QStringLiteral("another-request")};
        QVERIFY2(index.record(separateChain, false, &error), qPrintable(error));
        QCOMPARE(index.family(original.sessionId, original.messageId),
                 (QVariantList{nodeMap(original), nodeMap(edited, original, 6, 1)}));
        QCOMPARE(index.family(sibling.sessionId, sibling.messageId),
                 (QVariantList{nodeMap(separate), nodeMap(sibling, separate, 6, 1)}));
        QCOMPARE(index.family(descendant.sessionId, descendant.messageId),
                 (QVariantList{nodeMap(inChild), nodeMap(descendant, inChild, 3, 1)}));
        QVERIFY(index.family(original.sessionId, QStringLiteral("unknown-message")).isEmpty());
    }

    void canonicalOriginsMountsPortsAndProfilesAreIsolated() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        QString error;
        MessageVersionIndex index(profile.path());
        QVERIFY2(index.open(QUrl(QStringLiteral("https://EXAMPLE.invalid:443/mount/")), &error), qPrintable(error));
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        const auto expected = index.family(original.sessionId, original.messageId);
        QVERIFY2(index.open(QUrl(QStringLiteral("https://example.invalid/mount")), &error), qPrintable(error));
        QCOMPARE(index.family(original.sessionId, original.messageId), expected);
        QVERIFY(equalRef(index.selected(), edited));
        for (const QString &url : {QStringLiteral("https://example.invalid:444/mount"),
                                  QStringLiteral("https://example.invalid/other"),
                                  QStringLiteral("https://other.invalid/mount"),
                                  QStringLiteral("http://example.invalid/mount")}) {
            QVERIFY2(index.open(QUrl(url), &error), qPrintable(error));
            QVERIFY(index.family(original.sessionId, original.messageId).isEmpty());
            QVERIFY(equalRef(index.selected(), {}));
            QVERIFY2(index.record(otherEdit, true, &error), qPrintable(error));
            QCOMPARE(index.family(original.sessionId, original.messageId),
                     (QVariantList{nodeMap(original), nodeMap(sibling, original, 6, 1)}));
        }
        QVERIFY2(index.open(QUrl(QStringLiteral("https://example.invalid/mount")), &error), qPrintable(error));
        QCOMPARE(index.family(original.sessionId, original.messageId), expected);
        QVERIFY(equalRef(index.selected(), edited));
        MessageVersionIndex otherProfile(profile.filePath(QStringLiteral("another-profile")));
        QVERIFY2(otherProfile.open(QUrl(QStringLiteral("https://example.invalid/mount")), &error), qPrintable(error));
        QVERIFY(otherProfile.family(original.sessionId, original.messageId).isEmpty());
        QVERIFY2(otherProfile.open(QUrl(QStringLiteral("http://localhost:80/")), &error), qPrintable(error));
        QVERIFY2(otherProfile.record(edit, true, &error), qPrintable(error));
        QVERIFY2(otherProfile.open(QUrl(QStringLiteral("http://localhost")), &error), qPrintable(error));
        QVERIFY(equalRef(otherProfile.selected(), edited));
    }

    void unsafeAuthorities_data() {
        QTest::addColumn<QByteArray>("url");
        for (const QByteArray &url : {QByteArray("https:///mount"),
                                     QByteArray("ftp://example.invalid/mount"),
                                     QByteArray("https://example.invalid/mount?view=compact"),
                                     QByteArray("https://example.invalid/mount#fragment"),
                                     QByteArray("https://example.invalid/mount/../elsewhere"),
                                     QByteArray("https://example.invalid/mount/%2e%2e/elsewhere"),
                                     QByteArray("https://example.invalid/mount%2felsewhere"),
                                     QByteArray("https://example.invalid/mount%5celsewhere"),
                                     QByteArray("https://example.invalid/mount/%252e%252e"),
                                     QByteArray("https://example.invalid//mount"),
                                     QByteArray("https://example.invalid/mount%00"),
                                     QByteArray("https://example.invalid/mount%20name"),
                                     QByteArray("https://example.invalid/%zz"),
                                     QByteArray("https://example.invalid:0/mount"),
                                     QByteArray("https://example.invalid:65536/mount"),
                                     QByteArray("file:///mount"), QByteArray("/mount")})
            QTest::newRow(url.constData()) << url;
    }

    void unsafeAuthorities() {
        QFETCH(QByteArray, url);
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        MessageVersionIndex index(profile.path());
        QString error;
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        const QString path = stateFile(profile.path());
        const QByteArray before = contents(path);
        QVERIFY(!index.open(QUrl::fromEncoded(url, QUrl::StrictMode), &error));
        QVERIFY(!error.isEmpty());
        QVERIFY(equalRef(index.selected(), {}));
        QVERIFY(index.family(original.sessionId, original.messageId).isEmpty());
        QVERIFY(!index.record(otherEdit, true, &error));
        QCOMPARE(contents(path), before);
    }

    void conflictingReceiptsAreAtomic() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        MessageVersionIndex index(profile.path());
        QString error;
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        const auto family = index.family(original.sessionId, original.messageId);
        const QString path = stateFile(profile.path());
        QVERIFY(!path.isEmpty());
        const QByteArray before = contents(path);
        QList<MessageVersionEdge> invalid;
        auto candidate = edit; candidate.requestId = QStringLiteral("different-request"); invalid.append(candidate);
        candidate = edit; candidate.cutSeq = 5; invalid.append(candidate);
        candidate = edit; candidate.child.messageId = QStringLiteral("another-child-message"); invalid.append(candidate);
        candidate = edit; candidate.parent.messageId = QStringLiteral("different-parent"); invalid.append(candidate);
        candidate = edit; candidate.child.sessionId = original.sessionId; invalid.append(candidate);
        candidate = otherEdit; candidate.parent.seq++; invalid.append(candidate);
        candidate = otherEdit; candidate.parent.messageId = QStringLiteral("same-position"); invalid.append(candidate);
        candidate = edit; candidate.child = original; candidate.parent = edited; invalid.append(candidate);
        candidate = otherEdit; candidate.cutSeq = -1; invalid.append(candidate);
        candidate = otherEdit; candidate.cutSeq = candidate.parent.seq; invalid.append(candidate);
        candidate = otherEdit; candidate.child.seq = candidate.cutSeq; invalid.append(candidate);
        candidate = otherEdit; candidate.parent.seq = -1; invalid.append(candidate);
        candidate = otherEdit; candidate.child.seq = -1; invalid.append(candidate);
        candidate = otherEdit; candidate.requestId.clear(); invalid.append(candidate);
        candidate = otherEdit; candidate.parent.messageId.clear(); invalid.append(candidate);
        candidate = otherEdit; candidate.child.sessionId = QStringLiteral("bad\nidentifier"); invalid.append(candidate);
        for (const auto &receipt : std::as_const(invalid)) {
            QVERIFY(!index.record(receipt, true, &error));
            QVERIFY(!error.isEmpty());
            QCOMPARE(contents(path), before);
            QCOMPARE(index.family(original.sessionId, original.messageId), family);
            QVERIFY(equalRef(index.selected(), edited));
        }
        QVERIFY(!index.select({original.sessionId, original.messageId, original.seq + 1}, &error));
        QVERIFY(!index.select({original.sessionId, QStringLiteral("unknown"), 20}, &error));
        QVERIFY(!index.select({QString(), QString(), 0}, &error));
        QCOMPARE(contents(path), before);
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        QVERIFY(error.isEmpty());
        QCOMPARE(contents(path), before);
    }

    void cyclesAreRejectedInEitherArrivalOrder_data() {
        QTest::addColumn<bool>("reverse");
        QTest::addColumn<bool>("separateMessages");
        QTest::newRow("forward-message-cycle") << false << false;
        QTest::newRow("reverse-message-cycle") << true << false;
        QTest::newRow("forward-session-cycle") << false << true;
        QTest::newRow("reverse-session-cycle") << true << true;
    }

    void cyclesAreRejectedInEitherArrivalOrder() {
        QFETCH(bool, reverse);
        QFETCH(bool, separateMessages);
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        MessageVersionIndex index(profile.path());
        QString error;
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        MessageVersionEdge first = edit;
        MessageVersionEdge second = nextEdit;
        MessageVersionEdge closing{descendant, original, 0, QStringLiteral("closing-request")};
        if (separateMessages) {
            second.parent.messageId = QStringLiteral("independent-child-message");
            second.parent.seq = 20;
            closing.parent.messageId = QStringLiteral("independent-grandchild-message");
            closing.parent.seq = 21;
        }
        QVERIFY2(index.record(reverse ? second : first, true, &error), qPrintable(error));
        QVERIFY2(index.record(reverse ? closing : second, true, &error), qPrintable(error));
        const QString path = stateFile(profile.path());
        const QByteArray before = contents(path);
        const auto selection = index.selected();
        QVERIFY(!index.record(reverse ? first : closing, true, &error));
        QVERIFY(error.contains(QStringLiteral("cycle")));
        QCOMPARE(contents(path), before);
        QVERIFY(equalRef(index.selected(), selection));
    }

    void failedWritesPreserveDiskGraphAndSelection() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        MessageVersionIndex index(profile.path());
        QString error;
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        const QString path = stateFile(profile.path());
        const QByteArray before = contents(path);
        const auto family = index.family(original.sessionId, original.messageId);
        QVERIFY(QFile::setPermissions(profile.path(), QFile::ReadOwner | QFile::ExeOwner));
        const bool recorded = index.record(otherEdit, true, &error);
        const QString recordError = error;
        const bool selected = index.select(original, &error);
        QVERIFY(QFile::setPermissions(profile.path(), privateDirectory));
        QVERIFY(!recorded);
        QVERIFY(!recordError.isEmpty());
        QVERIFY(!selected);
        QVERIFY(!error.isEmpty());
        QCOMPARE(contents(path), before);
        QCOMPARE(index.family(original.sessionId, original.messageId), family);
        QVERIFY(equalRef(index.selected(), edited));
        QVERIFY(QFile::setPermissions(path, QFile::ReadOwner));
        const bool readOnlySave = index.select(original, &error);
        QVERIFY(QFile::setPermissions(path, privateFile));
        QVERIFY(!readOnlySave);
        QCOMPARE(contents(path), before);
        {
            QLockFile lock(path + QStringLiteral(".lock"));
            QVERIFY(lock.tryLock(0));
            QVERIFY(QFile::setPermissions(path + QStringLiteral(".lock"), privateFile));
            QVERIFY(!index.record(otherEdit, true, &error));
            QVERIFY(error.contains(QStringLiteral("locked")));
            QCOMPARE(contents(path), before);
        }
        MessageVersionIndex reopened(profile.path());
        QVERIFY2(reopened.open(authority, &error), qPrintable(error));
        QCOMPARE(reopened.family(original.sessionId, original.messageId), family);
        QVERIFY(equalRef(reopened.selected(), edited));
        QVERIFY2(index.record(otherEdit, true, &error), qPrintable(error));
    }

    void staleWritersAndMetadataReplacementAreNotOverwritten() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        MessageVersionIndex first(profile.path());
        MessageVersionIndex stale(profile.path());
        QString error;
        QVERIFY2(first.open(authority, &error), qPrintable(error));
        QVERIFY2(stale.open(authority, &error), qPrintable(error));
        QVERIFY2(first.record(edit, true, &error), qPrintable(error));
        const QString path = stateFile(profile.path());
        const QByteArray firstState = contents(path);
        QVERIFY(!stale.record(otherEdit, true, &error));
        QVERIFY(!error.isEmpty());
        QVERIFY(stale.family(original.sessionId, original.messageId).isEmpty());
        QCOMPARE(contents(path), firstState);
        QVERIFY2(stale.open(authority, &error), qPrintable(error));
        QVERIFY2(first.record(otherEdit, true, &error), qPrintable(error));
        const QByteArray latest = contents(path);
        QVERIFY(!stale.select(original, &error));
        QCOMPARE(contents(path), latest);
        QVERIFY(equalRef(stale.selected(), edited));
        const QByteArray damaged("{truncated metadata");
        QVERIFY(replace(path, damaged));
        QVERIFY(!first.record(nextEdit, true, &error));
        QCOMPARE(contents(path), damaged);
        QVERIFY(equalRef(first.selected(), sibling));
        QVERIFY(!first.open(authority, &error));
        QVERIFY(!first.select({}, &error));
        QVERIFY(!first.record(nextEdit, true, &error));
        QCOMPARE(contents(path), damaged);
    }

    void malformedMetadata_data() {
        QTest::addColumn<QString>("damage");
        for (const char *name : {"schema", "authority", "fractional-sequence", "unknown-selection",
                                 "selection-sequence", "duplicate", "cycle", "relinked-child", "plaintext-field"})
            QTest::newRow(name) << QString::fromLatin1(name);
    }

    void malformedMetadata() {
        QFETCH(QString, damage);
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        MessageVersionIndex index(profile.path());
        QString error;
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        const QString path = stateFile(profile.path());
        QJsonObject state = QJsonDocument::fromJson(contents(path)).object();
        QJsonArray edges = state.value(QStringLiteral("edges")).toArray();
        QJsonObject edge = edges.first().toObject();
        if (damage == QStringLiteral("schema")) state[QStringLiteral("version")] = 2;
        else if (damage == QStringLiteral("authority")) state[QStringLiteral("authority")] = QStringLiteral("http://127.0.0.1:31460/dsh");
        else if (damage == QStringLiteral("fractional-sequence")) {
            auto child = edge.value(QStringLiteral("child")).toObject(); child[QStringLiteral("seq")] = 8.5;
            edge[QStringLiteral("child")] = child; edges[0] = edge; state[QStringLiteral("edges")] = edges;
        } else if (damage == QStringLiteral("unknown-selection") || damage == QStringLiteral("selection-sequence")) {
            auto selected = state.value(QStringLiteral("selected")).toObject();
            if (damage == QStringLiteral("unknown-selection")) selected[QStringLiteral("messageId")] = QStringLiteral("unknown");
            else selected[QStringLiteral("seq")] = 99;
            state[QStringLiteral("selected")] = selected;
        } else if (damage == QStringLiteral("plaintext-field")) {
            state[QStringLiteral("prompt")] = QStringLiteral("Untrusted extra text must never be retained by the receipt index.");
        } else {
            if (damage == QStringLiteral("cycle")) {
                const QJsonValue parent = edge.value(QStringLiteral("parent"));
                edge[QStringLiteral("parent")] = edge.value(QStringLiteral("child"));
                edge[QStringLiteral("child")] = parent;
                edge[QStringLiteral("cutSeq")] = 0;
            } else if (damage == QStringLiteral("relinked-child")) edge[QStringLiteral("requestId")] = QStringLiteral("other-request");
            edges.append(edge); state[QStringLiteral("edges")] = edges;
        }
        const QByteArray damaged = QJsonDocument(state).toJson(QJsonDocument::Compact);
        QVERIFY(replace(path, damaged));
        MessageVersionIndex reopened(profile.path());
        QVERIFY(!reopened.open(authority, &error));
        QVERIFY(!error.isEmpty());
        QVERIFY(reopened.family(original.sessionId, original.messageId).isEmpty());
        QVERIFY(equalRef(reopened.selected(), {}));
        QVERIFY(!reopened.record(otherEdit, true, &error));
        QCOMPARE(contents(path), damaged);
    }

    void unsafeStorageIsRejectedWithoutChangingIt() {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        QString error;
        const QString traversal = profile.path() + QStringLiteral("/../not-a-profile");
        MessageVersionIndex dirty(traversal);
        QVERIFY(!dirty.open(authority, &error));
        QVERIFY(!error.isEmpty());
        const QString publicPath = profile.filePath(QStringLiteral("public"));
        QVERIFY(QDir().mkdir(publicPath));
        QVERIFY(QFile::setPermissions(publicPath, privateDirectory | QFile::ReadOther | QFile::ExeOther));
        MessageVersionIndex publicIndex(publicPath);
        QVERIFY(!publicIndex.open(authority, &error));
        QVERIFY(QDir(publicPath).entryList(QDir::Files).isEmpty());
        MessageVersionIndex index(profile.path());
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(edit, true, &error), qPrintable(error));
        const QString path = stateFile(profile.path());
        const QByteArray before = contents(path);
        QVERIFY(QFile::setPermissions(path, QFile::WriteOwner));
        MessageVersionIndex unreadable(profile.path());
        const bool opened = unreadable.open(authority, &error);
        const QString openError = error;
        const bool overwritten = index.record(otherEdit, true, &error);
        QVERIFY(QFile::setPermissions(path, privateFile));
        QVERIFY(!opened);
        QVERIFY(!openError.isEmpty());
        QVERIFY(!overwritten);
        QCOMPARE(contents(path), before);
        const QString moved = path + QStringLiteral(".saved");
        QVERIFY(QFile::rename(path, moved));
        QVERIFY(!index.record(otherEdit, true, &error));
        QVERIFY(!QFileInfo::exists(path));
        QVERIFY(QFile::rename(moved, path));
#ifdef Q_OS_UNIX
        const QString alias = profile.filePath(QStringLiteral("alias"));
        QVERIFY(QFile::link(profile.path(), alias));
        MessageVersionIndex linkedParent(alias + QStringLiteral("/versions"));
        QVERIFY(!linkedParent.open(authority, &error));
        QVERIFY(!QFileInfo::exists(profile.filePath(QStringLiteral("versions"))));
        QVERIFY(QFile::remove(alias));
        QVERIFY(QFile::rename(path, moved));
        QVERIFY(QFile::link(moved, path));
        MessageVersionIndex linkedFile(profile.path());
        QVERIFY(!linkedFile.open(authority, &error));
        QVERIFY(!index.record(otherEdit, true, &error));
        QCOMPARE(contents(moved), before);
        QVERIFY(QFile::remove(path));
        QVERIFY(::link(QFile::encodeName(moved).constData(), QFile::encodeName(path).constData()) == 0);
        QVERIFY(!linkedFile.open(authority, &error));
        QVERIFY(!index.record(otherEdit, true, &error));
        QCOMPARE(contents(moved), before);
        QVERIFY(QFile::remove(path));
        QVERIFY(QFile::rename(moved, path));
#endif
        QVERIFY2(index.open(authority, &error), qPrintable(error));
        QVERIFY2(index.record(otherEdit, true, &error), qPrintable(error));
    }
};

QTEST_GUILESS_MAIN(MessageVersionIndexTest)
#include "index_test.moc"
