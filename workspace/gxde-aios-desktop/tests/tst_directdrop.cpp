#include "UiImports.h"
#include "engine/ChatEngine.h"
#include "input/AttachmentDrop.h"
#include "net/DshTransport.h"

#include <QAbstractItemModel>
#include <QBuffer>
#include <QDragEnterEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QFile>
#include <QImage>
#include <QJsonDocument>
#include <QLocale>
#include <QMimeData>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QSignalSpy>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTest>
#include <memory>

namespace {
QByteArray fixture(const QString &name)
{
    QFile file(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/") + name);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray{};
}

bool save(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size();
}

QQuickItem *row(QQuickItem *item, const QString &id)
{
    if (item->property("sessionId").toString() == id && item->isVisible()) return item;
    for (auto *child : item->childItems())
        if (auto *found = row(child, id)) return found;
    return nullptr;
}

struct Navigation {
    QQmlEngine qml;
    QQuickWindow window;
    std::unique_ptr<QObject> extensions, root;
    QString error;

    explicit Navigation(ChatEngine *engine)
    {
        // newQObject otherwise gives the JS engine ownership of this parentless stack object.
        QJSEngine::setObjectOwnership(engine, QJSEngine::CppOwnership);
        QQmlComponent extensionComponent(&qml);
        extensionComponent.setData(R"(
            import QtQml
            QtObject {
                property int revision: 0
                function entriesForSlot(slot, sessionId, messageId) { return [] }
                function watchSlot(slot, sessionId, messageId) { return "direct-drop" }
                function unwatchSlot(token) {}
            }
        )", {});
        extensions.reset(extensionComponent.create());
        QQmlComponent component(&qml);
        component.loadFromModule("Gxde.Desktop", "ChatNavigation");
        root.reset(component.createWithInitialProperties({
            {QStringLiteral("engine"), QVariant::fromValue(engine)},
            {QStringLiteral("extensions"), QVariant::fromValue(extensions.get())}}));
        if (!root) { error = component.errorString(); return; }
        qml.globalObject().setProperty(QStringLiteral("deliveries"), qml.newArray());
        qml.globalObject().setProperty(QStringLiteral("acceptDelivery"), true);
        qml.globalObject().setProperty(QStringLiteral("chatEngine"), qml.newQObject(engine));
        root->setProperty("dropReceiver", QVariant::fromValue(qml.evaluate(R"(
            (function(target, items) {
                if (!acceptDelivery) return false;
                if (target) chatEngine.selectSession(target.sessionId);
                deliveries.push({sessionId: target ? target.sessionId : "", items: items});
                return true;
            })
        )")));
        auto *item = qobject_cast<QQuickItem *>(root.get());
        item->setParentItem(window.contentItem());
        item->setSize({280, 620});
        window.resize(280, 620);
        window.show();
    }
    QVariantList deliveries() const { return qml.globalObject().property(QStringLiteral("deliveries")).toVariant().toList(); }
    QQuickItem *list() const { return root->findChild<QQuickItem *>(QStringLiteral("sessionList")); }
    QPoint blank() const
    {
        auto *region = root->findChild<QQuickItem *>(QStringLiteral("sessionListBlank"));
        return region->mapToScene({region->width() / 3, region->height() / 2}).toPoint();
    }
};

// Small loopback peer with held session/create replies. The real transport must
// match each RPC envelope; completion order is deliberately independent of issue order.
class CreatePeer : public QTcpServer {
public:
    struct Pending { QPointer<QTcpSocket> socket; QJsonObject envelope; };
    QList<Pending> creates;
    QList<QJsonObject> calls;
    QJsonArray sessions{QJsonObject{{"sessionId", "a"}, {"title", "A"}},
                        QJsonObject{{"sessionId", "b"}, {"title", "B"}}};

    CreatePeer()
    {
        connect(this, &QTcpServer::newConnection, this, [this] {
            while (auto *socket = nextPendingConnection()) {
                connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
                connect(socket, &QTcpSocket::readyRead, socket,
                        [this, socket, buffer = QByteArray{}, parsed = false]() mutable {
                    if (parsed) return;
                    buffer += socket->readAll();
                    const auto split = buffer.indexOf("\r\n\r\n");
                    if (split < 0) return;
                    const auto lines = buffer.left(split).split('\n');
                    qsizetype length = 0;
                    for (const auto &line : lines)
                        if (line.toLower().startsWith("content-length:")) length = line.mid(15).trimmed().toLongLong();
                    const auto body = buffer.mid(split + 4);
                    if (body.size() < length) return;
                    parsed = true;
                    if (lines.first().startsWith("GET ")) {
                        socket->write("HTTP/1.1 303 See Other\r\nLocation: ./\r\nSet-Cookie: dsh-auth-drop=v1.test; Path=/; HttpOnly\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                        socket->disconnectFromHost();
                        return;
                    }
                    const auto envelope = QJsonDocument::fromJson(body).object();
                    calls.append(envelope);
                    if (envelope.value("method") == QStringLiteral("session/create")) creates.append({socket, envelope});
                    else respond({socket, envelope}, {{"ok", true}, {"value", QJsonObject{{"items", sessions}}}});
                });
            }
        });
    }
    QUrl launch() const { return QUrl(QStringLiteral("http://127.0.0.1:%1/?token=direct-drop").arg(serverPort())); }
    static void respond(const Pending &pending, const QJsonObject &result)
    {
        if (!pending.socket) return;
        const auto body = QJsonDocument(QJsonObject{{"type", "server-response"},
            {"rpcId", pending.envelope.value("rpcId")}, {"result", result}}).toJson(QJsonDocument::Compact);
        pending.socket->write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                              + QByteArray::number(body.size()) + "\r\n\r\n" + body);
        pending.socket->disconnectFromHost();
    }
    void complete(int index, const QString &id)
    {
        if (!id.isEmpty()) sessions.append(QJsonObject{{"sessionId", id}, {"title", id}});
        respond(creates.at(index), {{"ok", true}, {"value", QJsonObject{{"sessionId", id}}}});
    }
    void refuse(int index)
    {
        respond(creates.at(index), {{"ok", false}, {"error", QJsonObject{{"code", "create/refused"}, {"message", "No new session"}}}});
    }
    int count(const QString &method) const
    {
        int result = 0;
        for (const auto &call : calls) if (call.value("method") == method) ++result;
        return result;
    }
};
}

class DirectDropTest final : public QObject {
    Q_OBJECT
private:
    static void seed(ChatEngine &engine)
    {
        engine.m_connected = true;
        ++engine.m_epoch;
        engine.ensureSession(QStringLiteral("a"));
        engine.ensureSession(QStringLiteral("b"));
        engine.m_workspaces = {QVariantMap{{"workspaceId", "wb"}, {"title", "Code"},
                                          {"sessionIds", QVariantList{QStringLiteral("b")}}}};
        engine.reconcileWorkspaces();
        engine.selectSession(QStringLiteral("a"));
    }
private slots:
    void sessionSearchUsesDefaultLocale_data()
    {
        QTest::addColumn<QString>("title");
        QTest::addColumn<QString>("cwd");
        QTest::addColumn<QString>("query");
        QTest::addColumn<int>("matches");
        QTest::newRow("title-dotless-query") << QStringLiteral("I") << QStringLiteral("/work") << QStringLiteral("ı") << 1;
        QTest::newRow("title-uppercase-query") << QStringLiteral("ı") << QStringLiteral("/work") << QStringLiteral("I") << 1;
        QTest::newRow("title-dotted-query") << QStringLiteral("I") << QStringLiteral("/work") << QStringLiteral("i") << 0;
        QTest::newRow("cwd-dotless-query") << QStringLiteral("work") << QStringLiteral("/I") << QStringLiteral("ı") << 1;
        QTest::newRow("cwd-uppercase-query") << QStringLiteral("work") << QStringLiteral("/ı") << QStringLiteral("I") << 1;
        QTest::newRow("cwd-dotted-query") << QStringLiteral("work") << QStringLiteral("/I") << QStringLiteral("i") << 0;
    }
    void sessionSearchUsesDefaultLocale()
    {
        QFETCH(QString, title);
        QFETCH(QString, cwd);
        QFETCH(QString, query);
        QFETCH(int, matches);
        const QLocale previousLocale;
        const auto restoreLocale = qScopeGuard([previousLocale] { QLocale::setDefault(previousLocale); });
        QLocale::setDefault(QLocale(QStringLiteral("tr_TR")));
        QQmlEngine engine;
        QQmlComponent component(&engine);
        component.setData(R"(
            import QtQml
            import QtQml.Models
            import Gxde.Desktop
            ChatSessionFilter {
                id: root
                required property string rowTitle
                required property string rowCwd
                model: ListModel { id: sessions }
                Component.onCompleted: sessions.append({sessionId: "one", title: root.rowTitle,
                    pinRank: 2147483647,
                    cwd: root.rowCwd, workspaceId: "work", archived: false, manualRank: 0})
            }
        )", {});
        const std::unique_ptr<QObject> object(component.createWithInitialProperties({
            {QStringLiteral("rowTitle"), title}, {QStringLiteral("rowCwd"), cwd}}));
        QVERIFY2(object, qPrintable(component.errorString()));
        auto *filtered = qobject_cast<QAbstractItemModel *>(object.get());
        QVERIFY(filtered);
        QCOMPARE(filtered->rowCount(), 1);
        QVERIFY(filtered->setProperty("query", query));
        QTRY_COMPARE(filtered->rowCount(), matches);
        if (matches) {
            const int idRole = filtered->roleNames().key(QByteArrayLiteral("sessionId"), -1);
            QCOMPARE(filtered->index(0, 0).data(idRole).toString(), QStringLiteral("one"));
        }
    }
    void encodedAndRawAlternativesKeepOneOriginal_data()
    {
        QTest::addColumn<QString>("textFormat");
        QTest::newRow("plain-text") << QStringLiteral("text/plain");
        QTest::newRow("explicit-utf8-text") << QStringLiteral("text/plain;charset=utf-8");
    }
    void encodedAndRawAlternativesKeepOneOriginal()
    {
        QFETCH(QString, textFormat);
        QTemporaryDir directory;
        const auto bytes = fixture(QStringLiteral("source.png"));
        const auto text = QString::fromUtf8(fixture(QStringLiteral("text.txt")));
        QVERIFY(!bytes.isEmpty());
        QVERIFY(!text.isEmpty());
        const auto path = directory.filePath(QStringLiteral("原图 a#%.png"));
        QVERIFY(save(path, bytes));
        const auto url = QUrl::fromLocalFile(path);
        QMimeData mime;
        mime.setUrls({url});
        mime.setData(QStringLiteral("image/png"), bytes);
        mime.setImageData(QImage::fromData(bytes));
        mime.setData(textFormat, text.toUtf8());
        QString error;
        const auto items = AttachmentDrop::collect(mime, error, true);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(items.size(), 2);
        const auto image = items.first().toMap();
        QCOMPARE(image.value("data").toByteArray(), bytes);
        QCOMPARE(image.value("name").toString(), QStringLiteral("原图 a#%.png"));
        QCOMPARE(image.value("sourceUrl").toString(), url.toString(QUrl::FullyEncoded));
        QVERIFY(!image.contains("url"));
        QCOMPARE(items.last().toMap().value("text").toString(), text);
        QVERIFY(QFile::remove(path));
        DshTransport::Attachment prepared;
        QVERIFY2(DshTransport::prepareAttachment(image, QStringLiteral("drop-session"), QStringLiteral("direct-drop-scope"),
                                                prepared, error), qPrintable(error));
        QCOMPARE(prepared.content.value("type").toString(), QStringLiteral("image"));
        QCOMPARE(QByteArray::fromBase64(prepared.content.value("data").toString().toLatin1()), bytes);
    }
    void distinctFilesAndImagesAreNotCoalesced()
    {
        QTemporaryDir directory;
        const auto bytes = fixture(QStringLiteral("source.png"));
        const auto first = directory.filePath(QStringLiteral("first.png"));
        const auto second = directory.filePath(QStringLiteral("second.png"));
        QVERIFY(save(first, bytes));
        QVERIFY(save(second, bytes));
        QMimeData mime;
        mime.setUrls({QUrl::fromLocalFile(first), QUrl::fromLocalFile(second)});
        mime.setData(QStringLiteral("image/png"), bytes);
        QString error;
        auto items = AttachmentDrop::collect(mime, error, true);
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(items.size(), 2); // Equal content does not collapse separate URL items.
        QCOMPARE(items[0].toMap().value("name").toString(), QStringLiteral("first.png"));
        QCOMPARE(items[1].toMap().value("name").toString(), QStringLiteral("second.png"));
        QImage other(2, 3, QImage::Format_ARGB32);
        other.fill(Qt::cyan);
        QByteArray encoded;
        QBuffer stream(&encoded);
        QVERIFY(stream.open(QIODevice::WriteOnly));
        QVERIFY(other.save(&stream, "PNG"));
        mime.setData(QStringLiteral("image/png"), encoded);
        items = AttachmentDrop::collect(mime, error, true);
        QCOMPARE(items.size(), 3);
        QCOMPARE(items.last().toMap().value("data").toByteArray(), encoded);
        mime.removeFormat(QStringLiteral("image/png"));
        mime.setImageData(QImage::fromData(bytes));
        items = AttachmentDrop::collect(mime, error, true);
        QCOMPARE(items.size(), 2); // Pixel-only alternative keeps the URL's original PNG encoding.
        QCOMPARE(items.first().toMap().value("data").toByteArray(), bytes);
        mime.setImageData(other);
        items = AttachmentDrop::collect(mime, error, true);
        QCOMPARE(items.size(), 3);
        QCOMPARE(QImage::fromData(items.last().toMap().value("data").toByteArray()), other);
    }
    void explicitTextAndInvalidBatchRemainLiteralAndAtomic()
    {
        QTemporaryDir directory;
        const auto path = directory.filePath(QStringLiteral("original.png"));
        QVERIFY(save(path, fixture(QStringLiteral("source.png"))));
        QMimeData mime;
        const auto url = QUrl::fromLocalFile(path);
        mime.setUrls({url});
        QString error;
        QCOMPARE(AttachmentDrop::collect(mime, error, true).size(), 1);
        mime.setText(url.toString());
        auto items = AttachmentDrop::collect(mime, error, true);
        QCOMPARE(items.size(), 2);
        QCOMPARE(items.last().toMap().value("text").toString(), url.toString());
        const QString literal = QStringLiteral("<script>file:///private</script>\n  https://example.invalid/no-fetch  ");
        mime.setText(literal);
        QCOMPARE(AttachmentDrop::collect(mime, error, true).last().toMap().value("text").toString(), literal);
        mime.setUrls({url, QUrl::fromLocalFile(directory.filePath(QStringLiteral("missing.png")))});
        QVERIFY(AttachmentDrop::collect(mime, error, true).isEmpty());
        QVERIFY(!error.isEmpty());
        QVERIFY(QFile::exists(path));
    }
    void nativeVisibleRows_data()
    {
        QTest::addColumn<bool>("filtered");
        QTest::newRow("all-sessions") << false;
        QTest::newRow("visible-workspace-row") << true;
    }
    void nativeVisibleRows()
    {
        QFETCH(bool, filtered);
        DshTransport transport;
        ChatEngine engine(&transport);
        seed(engine);
        if (filtered) engine.setSelectedWorkspaceId(QStringLiteral("wb"));
        Navigation navigation(&engine);
        QVERIFY2(navigation.root, qPrintable(navigation.error));
        QVERIFY(QTest::qWaitForWindowExposed(&navigation.window));
        QQuickItem *target = nullptr;
        QTRY_VERIFY((target = row(navigation.window.contentItem(), QStringLiteral("b"))));
        const auto point = target->mapToScene(target->boundingRect().center()).toPoint();
        QMimeData mime;
        mime.setUrls({QUrl::fromLocalFile(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/source.png"))});
        mime.setData(QStringLiteral("image/png"), fixture(QStringLiteral("source.png")));
        const auto text = QString::fromUtf8(fixture(QStringLiteral("text.txt")));
        mime.setText(text);
        QDragEnterEvent enter(point, Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
        QCoreApplication::sendEvent(&navigation.window, &enter);
        QVERIFY(enter.isAccepted());
        QDropEvent drop(point, Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
        QCoreApplication::sendEvent(&navigation.window, &drop);
        QVERIFY(drop.isAccepted());
        QCOMPARE(drop.dropAction(), Qt::CopyAction);
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
        const auto deliveries = navigation.deliveries();
        QCOMPARE(deliveries.size(), 1);
        QCOMPARE(deliveries.first().toMap().value("sessionId").toString(), QStringLiteral("b"));
        const auto items = deliveries.first().toMap().value("items").toList();
        QCOMPARE(items.size(), 2);
        QCOMPARE(items.first().toMap().value("data").toByteArray(), fixture(QStringLiteral("source.png")));
        QCOMPARE(items.last().toMap().value("text").toString(), text);
        QVERIFY(engine.m_creates.isEmpty());
        QVERIFY(engine.sessionForId(QStringLiteral("a")));
        // A drag-only item must not steal ordinary row activation.
        engine.selectSession(QStringLiteral("a"));
        QTest::mouseClick(&navigation.window, Qt::LeftButton, Qt::NoModifier, point);
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("b"));
    }
    void nativeBlankAndRejectedDelivery_data()
    {
        QTest::addColumn<QString>("mode");
        for (const auto *mode : {"blank", "workspace-blank", "consumer-refused", "stale-row", "filtered-row-to-blank", "move-only"})
            QTest::newRow(mode) << QString::fromLatin1(mode);
    }
    void nativeBlankAndRejectedDelivery()
    {
        QFETCH(QString, mode);
        DshTransport transport;
        ChatEngine engine(&transport);
        seed(engine);
        if (mode == "workspace-blank" || mode == "filtered-row-to-blank") engine.setSelectedWorkspaceId(QStringLiteral("wb"));
        Navigation navigation(&engine);
        QVERIFY2(navigation.root, qPrintable(navigation.error));
        QVERIFY(QTest::qWaitForWindowExposed(&navigation.window));
        QQuickItem *target = nullptr;
        QTRY_VERIFY((target = row(navigation.window.contentItem(), QStringLiteral("b"))));
        const bool rowTarget = mode == "stale-row" || mode == "consumer-refused" || mode == "filtered-row-to-blank";
        auto point = rowTarget ? target->mapToScene(target->boundingRect().center()).toPoint() : navigation.blank();
        QMimeData mime;
        mime.setText(QStringLiteral("untouched  text\n"));
        const auto actions = mode == "move-only" ? Qt::DropActions(Qt::MoveAction) : Qt::DropActions(Qt::CopyAction | Qt::MoveAction);
        QDragEnterEvent enter(point, actions, &mime, Qt::LeftButton, Qt::NoModifier);
        QCoreApplication::sendEvent(&navigation.window, &enter);
        if (mode == "workspace-blank" || mode == "move-only") QVERIFY(!enter.isAccepted());
        else QVERIFY(enter.isAccepted());
        if (mode == "consumer-refused") navigation.qml.globalObject().setProperty(QStringLiteral("acceptDelivery"), false);
        if (mode == "stale-row") {
            engine.removeSession(QStringLiteral("b"));
            QTRY_COMPARE(navigation.list()->property("count").toInt(), 1);
            QDragMoveEvent move(point, actions, &mime, Qt::LeftButton, Qt::NoModifier);
            QCoreApplication::sendEvent(&navigation.window, &move);
            QCOMPARE(move.dropAction(), Qt::IgnoreAction);
        }
        if (mode == "filtered-row-to-blank") {
            point = navigation.blank();
            QDragMoveEvent move(point, actions, &mime, Qt::LeftButton, Qt::NoModifier);
            QCoreApplication::sendEvent(&navigation.window, &move);
            QCOMPARE(move.dropAction(), Qt::IgnoreAction);
            QVERIFY(navigation.deliveries().isEmpty());
        }
        QDropEvent drop(point, actions, &mime, Qt::LeftButton, Qt::NoModifier);
        QCoreApplication::sendEvent(&navigation.window, &drop);
        if (mode == "blank") {
            QVERIFY(drop.isAccepted());
            QCOMPARE(drop.dropAction(), Qt::CopyAction);
            QCOMPARE(navigation.deliveries().size(), 1);
            QCOMPARE(navigation.deliveries().first().toMap().value("sessionId").toString(), QString());
        } else {
            QVERIFY(!drop.isAccepted());
            if (rowTarget) QCOMPARE(drop.dropAction(), Qt::IgnoreAction);
            QVERIFY(navigation.deliveries().isEmpty());
        }
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("a"));
        QVERIFY(engine.m_creates.isEmpty());
    }
    void createResponsesHaveExactTokensAndNoPrompt()
    {
        CreatePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        QObject::disconnect(&transport, nullptr, &engine, nullptr);
        transport.login(peer.launch());
        QTRY_VERIFY(transport.authenticated());
        seed(engine);
        QSignalSpy created(&engine, &ChatEngine::sessionCreated);
        const auto first = engine.createSession({}, {}, false);
        QTRY_COMPARE(peer.creates.size(), 1);
        const auto second = engine.createSession({}, {}, false);
        QTRY_COMPARE(peer.creates.size(), 2);
        const auto ordinary = engine.createSession();
        QVERIFY(!first.isEmpty() && first != second && ordinary != first && ordinary != second);
        QTRY_COMPARE(peer.creates.size(), 3);
        peer.complete(2, QStringLiteral("independent"));
        QTRY_COMPARE(created.size(), 1);
        QCOMPARE(created[0][0].toString(), ordinary);
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("independent"));
        peer.complete(1, QStringLiteral("second"));
        QTRY_COMPARE(created.size(), 2);
        QCOMPARE(created[1][0].toString(), second);
        QCOMPARE(qvariant_cast<ChatSession *>(created[1][1]), engine.sessionForId(QStringLiteral("second")));
        peer.complete(0, QStringLiteral("first"));
        QTRY_COMPARE(created.size(), 3);
        QCOMPARE(created[2][0].toString(), first);
        QCOMPARE(qvariant_cast<ChatSession *>(created[2][1]), engine.sessionForId(QStringLiteral("first")));
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("independent"));
        for (const auto &pending : peer.creates)
            QVERIFY(pending.envelope.value("payload").toObject().value("args").toObject().value("request").toObject().isEmpty());
        QCOMPARE(peer.count(QStringLiteral("session/create")), 3);
        QCOMPARE(peer.count(QStringLiteral("session/prompt")), 0);
        QCOMPARE(peer.count(QStringLiteral("session/uploadFileBinary")), 0);
        QCOMPARE(peer.calls.size(), peer.count(QStringLiteral("session/create")) + peer.count(QStringLiteral("session/list")));
    }
    void createErrorsAndRetiredEpochsNeverTransferToNewHost_data()
    {
        QTest::addColumn<bool>("hostReset");
        QTest::newRow("host-reset") << true;
        QTest::newRow("socket-reconnect") << false;
    }
    void createErrorsAndRetiredEpochsNeverTransferToNewHost()
    {
        QFETCH(bool, hostReset);
        CreatePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost));
        DshTransport transport;
        ChatEngine engine(&transport);
        QObject::disconnect(&transport, nullptr, &engine, nullptr);
        transport.login(peer.launch());
        QTRY_VERIFY(transport.authenticated());
        seed(engine);
        QSignalSpy created(&engine, &ChatEngine::sessionCreated);
        QSignalSpy failed(&engine, &ChatEngine::sessionCreateFailed);
        const auto refused = engine.createSession({}, {}, false);
        QTRY_COMPARE(peer.creates.size(), 1);
        const auto malformed = engine.createSession({}, {}, false);
        QTRY_COMPARE(peer.creates.size(), 2);
        const auto stale = engine.createSession({}, {}, false);
        QTRY_COMPARE(peer.creates.size(), 3);
        peer.refuse(0);
        QTRY_COMPARE(failed.size(), 1);
        QCOMPARE(failed[0][0].toString(), refused);
        peer.complete(1, {});
        QTRY_COMPARE(failed.size(), 2);
        QCOMPARE(failed[1][0].toString(), malformed);
        const auto epoch = engine.connectionEpoch();
        if (hostReset) engine.resetHost();
        else engine.loseSocket(QStringLiteral("Disconnected during create"), false);
        QCOMPARE(failed.size(), 3);
        QCOMPARE(failed[2][0].toString(), stale);
        QVERIFY(engine.connectionEpoch() != epoch);
        seed(engine);
        peer.complete(2, QStringLiteral("wrong-host-session"));
        const auto current = engine.createSession({}, {}, false);
        QTRY_COMPARE(peer.creates.size(), 4);
        peer.complete(3, QStringLiteral("current-host-session"));
        QTRY_COMPARE(created.size(), 1);
        QCOMPARE(created[0][0].toString(), current);
        QCOMPARE(qvariant_cast<ChatSession *>(created[0][1]), engine.sessionForId(QStringLiteral("current-host-session")));
        QCOMPARE(engine.selectedSessionId(), QStringLiteral("a"));
        QCOMPARE(failed.size(), 3);
        QCOMPARE(peer.count(QStringLiteral("session/create")), 4);
        QCOMPARE(peer.count(QStringLiteral("session/prompt")), 0);
        QCOMPARE(peer.count(QStringLiteral("session/uploadFileBinary")), 0);
        QCOMPARE(peer.calls.size(), peer.count(QStringLiteral("session/create")) + peer.count(QStringLiteral("session/list")));
    }
};

QTEST_MAIN(DirectDropTest)
#include "tst_directdrop.moc"
