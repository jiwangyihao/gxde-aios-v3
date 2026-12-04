#include <QtTest>

#include "desk/DeskStore.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QSignalSpy>
#include <QTemporaryDir>

namespace {
QByteArray readFile(const QString &path)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly))
        return {};
    return file.readAll();
}

bool writeFile(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.flush();
}

QJsonObject legacyState()
{
    const QJsonArray items{
        QJsonObject{{QStringLiteral("id"), QStringLiteral("pinned-note")},
                    {QStringLiteral("key"), QStringLiteral("text:original")},
                    {QStringLiteral("name"), QStringLiteral("保留的暂存记录")},
                    {QStringLiteral("mime"), QStringLiteral("text/plain")},
                    {QStringLiteral("kind"), QStringLiteral("text")},
                    {QStringLiteral("text"), QStringLiteral("不可丢失的原始文本\n第二行")},
                    {QStringLiteral("size"), 37}, {QStringLiteral("pinned"), true},
                    {QStringLiteral("legacySource"), QStringLiteral("clipboard")}},
        QJsonObject{{QStringLiteral("id"), QStringLiteral("second-note")},
                    {QStringLiteral("key"), QStringLiteral("text:second")},
                    {QStringLiteral("name"), QStringLiteral("第二条")},
                    {QStringLiteral("mime"), QStringLiteral("text/plain")},
                    {QStringLiteral("kind"), QStringLiteral("text")},
                    {QStringLiteral("text"), QStringLiteral("保留顺序")},
                    {QStringLiteral("size"), 12}, {QStringLiteral("pinned"), false}}};
    const QJsonArray todos{
        QJsonObject{{QStringLiteral("id"), QStringLiteral("todo-open")},
                    {QStringLiteral("text"), QStringLiteral("准备材料")},
                    {QStringLiteral("done"), false},
                    {QStringLiteral("createdAt"), QStringLiteral("2026-01-02T03:04:05Z")},
                    {QStringLiteral("legacyNote"), QStringLiteral("保留未知字段")}},
        QJsonObject{{QStringLiteral("id"), QStringLiteral("todo-done")},
                    {QStringLiteral("text"), QStringLiteral("发送邮件")},
                    {QStringLiteral("done"), true}}};
    const QJsonObject geometry{{QStringLiteral("x"), -100}, {QStringLiteral("y"), 210},
                               {QStringLiteral("width"), 410}, {QStringLiteral("height"), 540},
                               {QStringLiteral("legacyScreen"), QStringLiteral("left")}};
    return {{QStringLiteral("version"), 1}, {QStringLiteral("items"), items},
            {QStringLiteral("todos"), todos}, {QStringLiteral("todoGeometry"), geometry},
            {QStringLiteral("legacyMetadata"), QJsonObject{{QStringLiteral("revision"), 7}}}};
}

void addProposedValues()
{
    QTest::addColumn<bool>("proposed");
    QTest::newRow("explicit-default-true") << true;
    QTest::newRow("explicit-false") << false;
}
}

class TodoPreferenceTest : public QObject
{
    Q_OBJECT

private slots:
    void missingPreferencePersists_data();
    void missingPreferencePersists();
    void persistedPreferenceIsKept_data();
    void persistedPreferenceIsKept();
    void ordinarySaveDuringPreviewWins_data();
    void ordinarySaveDuringPreviewWins();
    void legacyRecordsSurviveImport_data();
    void legacyRecordsSurviveImport();
    void geometryUpdatesOnlyManagedKeys_data();
    void geometryUpdatesOnlyManagedKeys();
    void changedStateIsNotOverwritten_data();
    void changedStateIsNotOverwritten();
    void malformedStateIsNotEmpty_data();
    void malformedStateIsNotEmpty();
    void unknownLegacyStagingRowsArePreserved();
    void badPreferenceDoesNotBlockOrdinarySaves();
    void unsafePathsAreNotEmpty();
    void readOnlyManifestIsNotReplaced();
    void failedWriteDoesNotApply();
};

void TodoPreferenceTest::missingPreferencePersists_data()
{
    addProposedValues();
}

void TodoPreferenceTest::missingPreferencePersists()
{
    QFETCH(bool, proposed);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString storage = directory.filePath(QStringLiteral("new/desk"));
    const QString path = QDir(storage).filePath(QStringLiteral("desk.json"));
    DeskStore store(storage);
    QSignalSpy changed(&store, &DeskStore::todoOnTopChanged);
    QSignalSpy failed(&store, &DeskStore::operationFailed);
    const DeskStore &preview = store;
    QVERIFY(store.todoOnTop());
    QCOMPARE(preview.previewTodoOnTop(proposed), PreferenceOutcome::Eligible);
    QVERIFY(!QFileInfo::exists(storage));
    QCOMPARE(store.importTodoOnTop(proposed), PreferenceOutcome::Applied);
    QCOMPARE(store.todoOnTop(), proposed);
    QCOMPARE(changed.count(), proposed ? 0 : 1);
    QCOMPARE(failed.count(), 0);
    QVERIFY(store.error().isEmpty());
    const QByteArray saved = readFile(path);
    const QJsonObject root = QJsonDocument::fromJson(saved).object();
    QVERIFY(root.value(QStringLiteral("todoOnTop")).isBool());
    QCOMPARE(root.value(QStringLiteral("todoOnTop")).toBool(), proposed);
    DeskStore restored(storage);
    QCOMPARE(restored.todoOnTop(), proposed);
    QCOMPARE(restored.previewTodoOnTop(proposed), PreferenceOutcome::Kept);
    QCOMPARE(store.importTodoOnTop(proposed), PreferenceOutcome::Kept);
    QCOMPARE(store.importTodoOnTop(!proposed), PreferenceOutcome::Conflict);
    QCOMPARE(readFile(path), saved);
    QCOMPARE(changed.count(), proposed ? 0 : 1);
}

void TodoPreferenceTest::persistedPreferenceIsKept_data()
{
    QTest::addColumn<bool>("persisted");
    QTest::newRow("persisted-false") << false;
    QTest::newRow("persisted-default-true") << true;
}

void TodoPreferenceTest::persistedPreferenceIsKept()
{
    QFETCH(bool, persisted);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    QJsonObject root = legacyState();
    root.insert(QStringLiteral("todoOnTop"), persisted);
    const QByteArray before = QJsonDocument(root).toJson();
    QVERIFY(writeFile(path, before));
    DeskStore store(directory.path());
    const QVariantList items = store.items();
    const QVariantMap geometry = store.todoGeometry();
    QSignalSpy changed(&store, &DeskStore::todoOnTopChanged);
    QCOMPARE(store.previewTodoOnTop(persisted), PreferenceOutcome::Kept);
    QCOMPARE(store.previewTodoOnTop(!persisted), PreferenceOutcome::Conflict);
    QCOMPARE(store.importTodoOnTop(!persisted), PreferenceOutcome::Conflict);
    QCOMPARE(store.importTodoOnTop(persisted), PreferenceOutcome::Kept);
    QCOMPARE(store.todoOnTop(), persisted);
    QCOMPARE(store.items(), items);
    QCOMPARE(store.todoGeometry(), geometry);
    QCOMPARE(changed.count(), 0);
    QCOMPARE(readFile(path), before);
}

void TodoPreferenceTest::ordinarySaveDuringPreviewWins_data()
{
    QTest::addColumn<QString>("operation");
    QTest::newRow("unbound-portal-does-not-save-a-preference") << QStringLiteral("item");
    QTest::newRow("geometry-save") << QStringLiteral("geometry");
    QTest::newRow("ordinary-preference-save") << QStringLiteral("preference");
}

void TodoPreferenceTest::ordinarySaveDuringPreviewWins()
{
    QFETCH(QString, operation);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    DeskStore store(directory.path());
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Eligible);
    if (operation == QStringLiteral("item")) {
        QVERIFY(!store.addAttachments({QVariantMap{{QStringLiteral("text"), QStringLiteral("未保存的暂存草稿")}}}));
        QVERIFY(!QFileInfo::exists(path));
        QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Eligible);
        return;
    } else if (operation == QStringLiteral("geometry")) {
        QVERIFY(store.saveTodoGeometry({{QStringLiteral("x"), 20}, {QStringLiteral("y"), 30},
                                         {QStringLiteral("width"), 410}, {QStringLiteral("height"), 540}}));
    } else {
        store.setTodoOnTop(false);
    }
    const bool persisted = operation != QStringLiteral("preference");
    const QByteArray before = readFile(path);
    const QJsonObject root = QJsonDocument::fromJson(before).object();
    QVERIFY(root.value(QStringLiteral("todoOnTop")).isBool());
    QCOMPARE(root.value(QStringLiteral("todoOnTop")).toBool(), persisted);
    QVERIFY(!root.contains(QStringLiteral("todos")));
    const QVariantList items = store.items();
    const QVariantMap geometry = store.todoGeometry();
    QSignalSpy changed(&store, &DeskStore::todoOnTopChanged);
    QCOMPARE(store.importTodoOnTop(false), persisted ? PreferenceOutcome::Conflict : PreferenceOutcome::Kept);
    QCOMPARE(store.previewTodoOnTop(persisted), PreferenceOutcome::Kept);
    QCOMPARE(store.importTodoOnTop(!persisted), PreferenceOutcome::Conflict);
    QCOMPARE(store.todoOnTop(), persisted);
    QCOMPARE(store.items(), items);
    QCOMPARE(store.todoGeometry(), geometry);
    QCOMPARE(changed.count(), 0);
    QCOMPARE(readFile(path), before);
}

void TodoPreferenceTest::legacyRecordsSurviveImport_data()
{
    QTest::addColumn<bool>("proposed");
    QTest::addColumn<QJsonValue>("legacyTodos");
    const QJsonValue legacy = legacyState().value(QStringLiteral("todos"));
    QTest::newRow("explicit-default-true") << true << legacy;
    QTest::newRow("explicit-false") << false << legacy;
    QTest::newRow("incomplete-legacy-row") << false << QJsonValue(QJsonArray{QJsonObject{
        {QStringLiteral("id"), QStringLiteral("incomplete")}, {QStringLiteral("text"), QStringLiteral("不能丢失")}}});
    QTest::newRow("opaque-legacy-value") << false << QJsonValue(QJsonObject{{QStringLiteral("retired"), true}});
    QTest::newRow("null-legacy-value") << false << QJsonValue(QJsonValue::Null);
    QTest::newRow("no-legacy-list") << false << QJsonValue(QJsonValue::Undefined);
}

void TodoPreferenceTest::legacyRecordsSurviveImport()
{
    QFETCH(bool, proposed);
    QFETCH(QJsonValue, legacyTodos);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    QJsonObject expected = legacyState();
    expected.insert(QStringLiteral("todos"), legacyTodos);
    QVERIFY(writeFile(path, QJsonDocument(expected).toJson()));
    DeskStore store(directory.path());
    QVERIFY(store.error().isEmpty());
    const QVariantList items = store.items();
    const QVariantMap geometry = store.todoGeometry();
    QSignalSpy itemsChanged(&store, &DeskStore::itemsChanged);
    QSignalSpy geometryChanged(&store, &DeskStore::todoGeometryChanged);
    QSignalSpy preferenceChanged(&store, &DeskStore::todoOnTopChanged);
    QCOMPARE(store.previewTodoOnTop(proposed), PreferenceOutcome::Eligible);
    QCOMPARE(store.importTodoOnTop(proposed), PreferenceOutcome::Applied);
    expected.insert(QStringLiteral("todoOnTop"), proposed);
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object(), expected);
    QCOMPARE(store.todoOnTop(), proposed);
    QCOMPARE(store.items(), items);
    QCOMPARE(store.todoGeometry(), geometry);
    QCOMPARE(itemsChanged.count(), 0);
    QCOMPARE(geometryChanged.count(), 0);
    QCOMPARE(preferenceChanged.count(), proposed ? 0 : 1);
    DeskStore restored(directory.path());
    QCOMPARE(restored.todoOnTop(), proposed);
    QCOMPARE(restored.items(), items);
    QCOMPARE(restored.todoGeometry(), geometry);
    QCOMPARE(restored.importTodoOnTop(!proposed), PreferenceOutcome::Conflict);
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object(), expected);

    QVERIFY(!restored.addAttachments({QVariantMap{
        {QStringLiteral("text"), QStringLiteral("新的暂存文本")},
        {QStringLiteral("mime"), QStringLiteral("text/plain")}}}));
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object(), expected);
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object().value(QStringLiteral("todos")), legacyTodos);
    restored.setTodoOnTop(!proposed);
    QCOMPARE(restored.todoOnTop(), !proposed);
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object().value(QStringLiteral("todos")), legacyTodos);
    const QVariantMap moved{{QStringLiteral("x"), 30}, {QStringLiteral("y"), 40},
                            {QStringLiteral("width"), 420}, {QStringLiteral("height"), 550}};
    QVERIFY(restored.saveTodoGeometry(moved));
    auto expectedGeometry = geometry;
    expectedGeometry.insert(moved);
    const QJsonObject saved = QJsonDocument::fromJson(readFile(path)).object();
    expected.insert(QStringLiteral("todoOnTop"), !proposed);
    expected.insert(QStringLiteral("todoGeometry"), QJsonObject::fromVariantMap(expectedGeometry));
    QCOMPARE(saved, expected);
    DeskStore afterWrites(directory.path());
    QVERIFY(afterWrites.error().isEmpty());
    QCOMPARE(afterWrites.items(), restored.items());
    QCOMPARE(afterWrites.todoOnTop(), !proposed);
    QCOMPARE(afterWrites.todoGeometry(), expectedGeometry);
}

void TodoPreferenceTest::geometryUpdatesOnlyManagedKeys_data()
{
    QTest::addColumn<bool>("move");
    QTest::newRow("same-four-keys-no-write") << false;
    QTest::newRow("one-coordinate-changed-keeps-unknown-keys") << true;
}

void TodoPreferenceTest::geometryUpdatesOnlyManagedKeys()
{
    QFETCH(bool, move);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    auto expected = legacyState(); // Includes legacyScreen, staging rows, todos and unrelated metadata.
    expected.insert(QStringLiteral("todoOnTop"), false);
    auto geometry = expected.value(QStringLiteral("todoGeometry")).toObject();
    geometry.insert(QStringLiteral("futureLayout"), QJsonObject{{"scales", QJsonArray{1, 2}}});
    expected.insert(QStringLiteral("todoGeometry"), geometry);
    const auto before = QJsonDocument(expected).toJson(QJsonDocument::Indented);
    QVERIFY(writeFile(path, before));

    DeskStore store(directory.path());
    QSignalSpy changed(&store, &DeskStore::todoGeometryChanged);
    const QVariantMap placement{{"x", move ? -99 : -100}, {"y", 210}, {"width", 410}, {"height", 540}};
    {
        QLockFile busy(path + QStringLiteral(".lock"));
        QVERIFY(busy.tryLock(0));
        // An unchanged placement needs no write lock; a real move must not bypass it.
        QCOMPARE(store.saveTodoGeometry(placement), !move);
        QCOMPARE(changed.count(), 0);
        QCOMPARE(store.todoGeometry(), geometry.toVariantMap());
        QCOMPARE(readFile(path), before);
    }
    if (move) {
        DeskStore stale(directory.path());
        QVERIFY2(store.saveTodoGeometry(placement), qPrintable(store.error()));
        QCOMPARE(changed.count(), 1);
        geometry.insert(QStringLiteral("x"), -99);
        expected.insert(QStringLiteral("todoGeometry"), geometry);
        const auto committed = readFile(path);
        auto competing = placement;
        competing.insert(QStringLiteral("y"), 211);
        QVERIFY(!stale.saveTodoGeometry(competing));
        QCOMPARE(readFile(path), committed);
    }
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object(), expected);
    QCOMPARE(store.todoGeometry(), geometry.toVariantMap());
    DeskStore reopened(directory.path());
    QCOMPARE(reopened.todoGeometry(), geometry.toVariantMap());
    QVERIFY(!reopened.todoOnTop());
}

void TodoPreferenceTest::changedStateIsNotOverwritten_data()
{
    QTest::addColumn<QString>("change");
    QTest::addColumn<int>("expected");
    QTest::newRow("new-state-without-field") << QStringLiteral("created") << int(PreferenceOutcome::Unavailable);
    QTest::newRow("fresher-records-without-field") << QStringLiteral("records") << int(PreferenceOutcome::Unavailable);
    QTest::newRow("field-became-same") << QStringLiteral("same") << int(PreferenceOutcome::Kept);
    QTest::newRow("field-became-conflicting") << QStringLiteral("different") << int(PreferenceOutcome::Conflict);
    QTest::newRow("field-became-invalid") << QStringLiteral("invalid") << int(PreferenceOutcome::Unavailable);
    QTest::newRow("state-became-malformed") << QStringLiteral("malformed") << int(PreferenceOutcome::Unavailable);
    QTest::newRow("state-was-removed") << QStringLiteral("removed") << int(PreferenceOutcome::Unavailable);
}

void TodoPreferenceTest::changedStateIsNotOverwritten()
{
    QFETCH(QString, change);
    QFETCH(int, expected);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    QJsonObject newer = legacyState();
    if (change != QStringLiteral("created"))
        QVERIFY(writeFile(path, QJsonDocument(newer).toJson()));
    DeskStore store(directory.path());
    const QVariantList items = store.items();
    const QVariantMap geometry = store.todoGeometry();
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Eligible);
    if (change == QStringLiteral("same") || change == QStringLiteral("different"))
        newer.insert(QStringLiteral("todoOnTop"), change == QStringLiteral("different"));
    else if (change == QStringLiteral("invalid"))
        newer.insert(QStringLiteral("todoOnTop"), QStringLiteral("private-legacy-value"));
    else {
        newer.insert(QStringLiteral("todos"), QJsonArray{QJsonObject{
            {QStringLiteral("id"), QStringLiteral("new-todo")},
            {QStringLiteral("text"), QStringLiteral("外部更新不得被覆盖")}, {QStringLiteral("done"), false}}});
        newer.insert(QStringLiteral("externalRevision"), 8);
    }
    QByteArray external;
    if (change == QStringLiteral("removed")) {
        QVERIFY(QFile::remove(path));
    } else {
        external = change == QStringLiteral("malformed") ? QByteArray("{broken") : QJsonDocument(newer).toJson();
        QVERIFY(writeFile(path, external));
    }
    QSignalSpy changed(&store, &DeskStore::todoOnTopChanged);
    QCOMPARE(store.importTodoOnTop(false), static_cast<PreferenceOutcome>(expected));
    QCOMPARE(store.previewTodoOnTop(false), static_cast<PreferenceOutcome>(expected));
    QCOMPARE(QFileInfo::exists(path), change != QStringLiteral("removed"));
    QCOMPARE(readFile(path), external);
    QVERIFY(store.todoOnTop());
    QCOMPARE(store.items(), items);
    QCOMPARE(store.todoGeometry(), geometry);
    QCOMPARE(changed.count(), 0);
    QVERIFY(!store.error().contains(QStringLiteral("private-legacy-value")));
}

void TodoPreferenceTest::malformedStateIsNotEmpty_data()
{
    QTest::addColumn<QByteArray>("bytes");
    QTest::newRow("broken-json") << QByteArray("{\"version\":1,broken");
    QTest::newRow("empty-file") << QByteArray();
    QTest::newRow("wrong-root") << QByteArray("[]");
    QJsonObject root = legacyState();
    root.insert(QStringLiteral("todoOnTop"), QStringLiteral("private-legacy-value"));
    QTest::newRow("string-field") << QJsonDocument(root).toJson();
    root.insert(QStringLiteral("todoOnTop"), 0);
    QTest::newRow("numeric-field") << QJsonDocument(root).toJson();
    root.insert(QStringLiteral("todoOnTop"), QJsonValue(QJsonValue::Null));
    QTest::newRow("null-field") << QJsonDocument(root).toJson();
    root = legacyState();
    root.insert(QStringLiteral("version"), 2);
    QTest::newRow("unknown-version") << QJsonDocument(root).toJson();
    root = legacyState();
    root.insert(QStringLiteral("items"), QJsonObject{});
    QTest::newRow("invalid-items-array") << QJsonDocument(root).toJson();
}

void TodoPreferenceTest::malformedStateIsNotEmpty()
{
    QFETCH(QByteArray, bytes);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    QVERIFY(writeFile(path, bytes));
    DeskStore store(directory.path());
    QSignalSpy changed(&store, &DeskStore::todoOnTopChanged);
    QSignalSpy failed(&store, &DeskStore::operationFailed);
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(store.importTodoOnTop(false), PreferenceOutcome::Unavailable);
    QVERIFY(store.todoOnTop());
    QCOMPARE(readFile(path), bytes);
    QCOMPARE(changed.count(), 0);
    QCOMPARE(failed.count(), 1);
    QVERIFY(!store.error().isEmpty());
    QVERIFY(!store.error().contains(QStringLiteral("private-legacy-value")));
}

void TodoPreferenceTest::unknownLegacyStagingRowsArePreserved()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    auto initial = legacyState();
    initial.insert(QStringLiteral("items"), QJsonArray{QJsonObject{{"id", "old-row"}, {"unknown-field", 17}}});
    initial.insert(QStringLiteral("todoGeometry"), QStringLiteral("legacy placement not understood by Qt"));
    QVERIFY(writeFile(path, QJsonDocument(initial).toJson()));
    DeskStore store(directory.path());
    QVERIFY(store.items().isEmpty()); // Not a service snapshot.
    QCOMPARE(store.importTodoOnTop(false), PreferenceOutcome::Applied);
    initial.insert(QStringLiteral("todoOnTop"), false);
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object(), initial);
    store.setTodoOnTop(true);
    initial.insert(QStringLiteral("todoOnTop"), true);
    QCOMPARE(QJsonDocument::fromJson(readFile(path)).object(), initial);
}

void TodoPreferenceTest::badPreferenceDoesNotBlockOrdinarySaves()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    QJsonObject root = legacyState();
    root.insert(QStringLiteral("todoOnTop"), QStringLiteral("private-legacy-value"));
    const QByteArray before = QJsonDocument(root).toJson();
    QVERIFY(writeFile(path, before));
    DeskStore store(directory.path());
    QVERIFY(store.error().isEmpty());
    const QVariantList items = store.items();
    const QJsonValue legacyTodos = root.value(QStringLiteral("todos"));
    const QVariantMap geometry = root.value(QStringLiteral("todoGeometry")).toObject().toVariantMap();
    QVERIFY(items.isEmpty()); // Old rows belong to the preserved manifest, not the live Portal.
    QCOMPARE(store.todoGeometry(), geometry);
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(store.importTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(readFile(path), before);
    QCOMPARE(store.items(), items);
    QCOMPARE(store.todoGeometry(), geometry);

    const QVariantMap moved{{QStringLiteral("x"), 30}, {QStringLiteral("y"), 40},
                            {QStringLiteral("width"), 420}, {QStringLiteral("height"), 550}};
    QVERIFY(store.saveTodoGeometry(moved));
    QVERIFY(store.error().isEmpty());
    QCOMPARE(store.items(), items);
    auto expectedGeometry = geometry;
    expectedGeometry.insert(moved);
    QCOMPARE(store.todoGeometry(), expectedGeometry);
    const QJsonObject saved = QJsonDocument::fromJson(readFile(path)).object();
    QCOMPARE(saved.value(QStringLiteral("items")), root.value(QStringLiteral("items")));
    QVERIFY(saved.value(QStringLiteral("todoOnTop")).isBool());
    QVERIFY(saved.value(QStringLiteral("todoOnTop")).toBool());
    QCOMPARE(saved.value(QStringLiteral("todos")), legacyTodos);
    DeskStore restored(directory.path());
    QCOMPARE(restored.items(), items);
    QCOMPARE(restored.todoGeometry(), expectedGeometry);
    QCOMPARE(restored.previewTodoOnTop(true), PreferenceOutcome::Kept);
}

void TodoPreferenceTest::unsafePathsAreNotEmpty()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString blocked = directory.filePath(QStringLiteral("not-a-directory"));
    QVERIFY(writeFile(blocked, QByteArray("preserve-blocker")));
    DeskStore blockedStore(QDir(blocked).filePath(QStringLiteral("desk")));
    QCOMPARE(blockedStore.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(blockedStore.importTodoOnTop(false), PreferenceOutcome::Unavailable);
    QVERIFY(blockedStore.todoOnTop());
    QVERIFY(!blockedStore.error().isEmpty());
    QCOMPARE(readFile(blocked), QByteArray("preserve-blocker"));

    const QString stateDirectory = directory.filePath(QStringLiteral("desk.json"));
    QVERIFY(QDir().mkpath(stateDirectory));
    const QString sentinel = QDir(stateDirectory).filePath(QStringLiteral("sentinel"));
    QVERIFY(writeFile(sentinel, QByteArray("preserve-directory")));
    DeskStore directoryStore(directory.path());
    QCOMPARE(directoryStore.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(directoryStore.importTodoOnTop(false), PreferenceOutcome::Unavailable);
    QVERIFY(directoryStore.todoOnTop());
    QCOMPARE(readFile(sentinel), QByteArray("preserve-directory"));

#ifdef Q_OS_UNIX
    const QString linkedStorage = directory.filePath(QStringLiteral("linked"));
    QVERIFY(QDir().mkpath(linkedStorage));
    const QString target = directory.filePath(QStringLiteral("outside-state.json"));
    const QString link = QDir(linkedStorage).filePath(QStringLiteral("desk.json"));
    const QByteArray original = QJsonDocument(legacyState()).toJson();
    QVERIFY(writeFile(target, original));
    QVERIFY(QFile::link(target, link));
    DeskStore linkedStore(linkedStorage);
    QCOMPARE(linkedStore.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(linkedStore.importTodoOnTop(false), PreferenceOutcome::Unavailable);
    QVERIFY(linkedStore.todoOnTop());
    QVERIFY(QFileInfo(link).isSymLink());
    QCOMPARE(readFile(target), original);
    QVERIFY(QFile::remove(target));
    DeskStore danglingStore(linkedStorage);
    QCOMPARE(danglingStore.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(danglingStore.importTodoOnTop(false), PreferenceOutcome::Unavailable);
    QVERIFY(QFileInfo(link).isSymLink());
    QVERIFY(!QFileInfo::exists(target));
#endif
}

void TodoPreferenceTest::readOnlyManifestIsNotReplaced()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const auto path = directory.filePath(QStringLiteral("desk.json"));
    const auto original = QJsonDocument(legacyState()).toJson();
    QVERIFY(writeFile(path, original));
    DeskStore store(directory.path());
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Eligible);
    const auto permissions = QFile::permissions(path);
    QVERIFY(QFile::setPermissions(path, QFileDevice::ReadOwner));
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Unavailable);
    QCOMPARE(store.importTodoOnTop(false), PreferenceOutcome::WriteFailed);
    QVERIFY(QFile::setPermissions(path, permissions));
    QCOMPARE(readFile(path), original);
    QVERIFY(store.todoOnTop());
}

void TodoPreferenceTest::failedWriteDoesNotApply()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    // An overlong directory component cannot be created, including by root.
    const QString storage = directory.filePath(QString(1024, u'x'));
    DeskStore store(storage);
    QSignalSpy changed(&store, &DeskStore::todoOnTopChanged);
    QSignalSpy failed(&store, &DeskStore::operationFailed);
    QCOMPARE(store.previewTodoOnTop(false), PreferenceOutcome::Eligible);
    QCOMPARE(store.importTodoOnTop(false), PreferenceOutcome::WriteFailed);
    QVERIFY(store.todoOnTop());
    QVERIFY(store.items().isEmpty());
    QVERIFY(store.todoGeometry().isEmpty());
    QCOMPARE(changed.count(), 0);
    QCOMPARE(failed.count(), 1);
    QVERIFY(!store.error().isEmpty());
    QVERIFY(!QFileInfo::exists(QDir(storage).filePath(QStringLiteral("desk.json"))));
    QCOMPARE(QDir(directory.path()).entryList(QDir::AllEntries | QDir::NoDotAndDotDot), QStringList{});
}

QTEST_GUILESS_MAIN(TodoPreferenceTest)
#include "tst_todo_preference.moc"
