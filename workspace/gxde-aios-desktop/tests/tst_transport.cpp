#include "HttpPeer.h"
#include "net/DshTransport.h"
#include "input/AttachmentDrop.h"
#include "input/SelectedFilePolicy.h"
#include <QBuffer>
#include <QCryptographicHash>
#include <QFile>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QMimeData>
#include <QTemporaryDir>
#include <QTemporaryFile>
#include <QTest>
#include <QUrlQuery>

namespace {
QJsonObject fileReceipt(const QByteArray &bytes, const QString &id = QStringLiteral("real-file-token"))
{
    return {{"receiptId", id}, {"file", QJsonObject{
        {"attachmentId", "sha256:" + QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex())},
        {"bytes", bytes.size()}}}};
}
QVariantMap authorized(DshTransport &transport, QVariantMap item, const QString &sessionId = QStringLiteral("s"))
{
    const auto result = SelectedFilePolicy().authorize(item, sessionId, transport.fileGrantScope(sessionId));
    item.insert("originalGrant", result.value("grant"));
    return item;
}
}

class TransportTest : public QObject {
    Q_OBJECT
private slots:
    void loginAndCorrelate() {
        HttpPeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &m) -> HttpAnswer {
            if (m.target.startsWith("/?")) return HttpPeer::login();
            auto r = QJsonDocument::fromJson(m.body).object();
            const auto echoed = r["method"] == "session/list" ? r["rpcId"].toString() : QStringLiteral("unrelated");
            return {200, QJsonDocument(QJsonObject{{"type","server-response"},{"rpcId",echoed},{"result",QJsonObject{{"ok",true},{"value","bound"}}}}).toJson(), {}};
        };
        DshTransport client;
        client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QCOMPARE(peer.requests.size(), 1); // didn't follow the token redirect
        QVERIFY(!client.origin().hasQuery());
        const auto socket = client.socketRequest("/api/remote.mux");
        QCOMPARE(socket.url().scheme(), "ws"); QCOMPARE(socket.rawHeader("Cookie"), "dsh-auth-unit=v1.test");
        QVERIFY(client.socketRequest("//other.example/stolen").url().isEmpty());
        QVERIFY(client.socketRequest("https://other.example/stolen").url().isEmpty());
        QString error; QJsonValue result; int settled = 0;
        auto cb = [&](QJsonValue v, QString e) { ++settled; result = v; error = e; };
        client.rpc("session/list", {{"_request",QJsonObject{}}}, this, cb);
        QTRY_COMPARE(settled, 1); QCOMPARE(result.toString(), "bound"); QVERIFY(error.isEmpty());
        const auto &request = peer.requests.last(); QCOMPARE(request.method, "POST"); QCOMPARE(request.target, "/api/session/list");
        QCOMPARE(request.headers.value("cookie"), socket.rawHeader("Cookie"));
        QCOMPARE(QJsonDocument::fromJson(request.body).object()["payload"].toObject()["args"].toObject(), QJsonObject({{"_request",QJsonObject{}}}));
        client.rpc("session/create", {}, this, cb); QTRY_COMPARE(settled, 2); QVERIFY(!error.isEmpty()); QVERIFY(result.isNull());
        client.logout(); QVERIFY(!client.authenticated()); QVERIFY(client.socketRequest("/api/remote.mux").url().isEmpty());
    }
    void jsonValues_data() {
        QTest::addColumn<QByteArray>("body");
        QTest::addColumn<QJsonValue>("expected");
        QTest::newRow("object") << QByteArray("{\"value\":1}") << QJsonValue(QJsonObject{{"value", 1}});
        QTest::newRow("array") << QByteArray("[false,null]") << QJsonValue(QJsonArray{false, QJsonValue()});
        QTest::newRow("empty-array") << QByteArray("[]") << QJsonValue(QJsonArray{});
        QTest::newRow("string") << QByteArray("\"\\u4f60\\u597d\"") << QJsonValue(QStringLiteral("你好"));
        QTest::newRow("null") << QByteArray("null") << QJsonValue();
        QTest::newRow("true") << QByteArray("true") << QJsonValue(true);
        QTest::newRow("false") << QByteArray("false") << QJsonValue(false);
        QTest::newRow("integer") << QByteArray("9007199254740993") << QJsonValue(qint64(9007199254740993LL));
        QTest::newRow("fraction") << QByteArray("-1.25e2") << QJsonValue(-125.0);
        QTest::newRow("whitespace") << QByteArray(" \t\r\nnull \t\n") << QJsonValue();
        QTest::newRow("bom-scalar") << QByteArray("\xef\xbb\xbfnull") << QJsonValue();
        QTest::newRow("bom-object") << QByteArray("\xef\xbb\xbf{}") << QJsonValue(QJsonObject{});
        QTest::newRow("bom-array") << QByteArray("\xef\xbb\xbf[]") << QJsonValue(QJsonArray{});
        for (const QByteArray &body : {QByteArray(), QByteArray(" \t\n"), QByteArray("null,true"),
                 QByteArray("true false"), QByteArray("[1,]"), QByteArray("{\"value\":"),
                 QByteArray("{} []"), QByteArray("[1]false"), QByteArray("01"), QByteArray("null garbage"),
                 QByteArray("\vnull"), QByteArray("null\f"), QByteArray(" \xef\xbb\xbfnull"), QByteArray("\"\xff\"")})
            QTest::addRow("invalid-%s", body.toHex().constData()) << body << QJsonValue(QJsonValue::Undefined);
    }
    void jsonValues() {
        QFETCH(QByteArray, body);
        QFETCH(QJsonValue, expected);
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        int status = 200;
        peer.handler = [body, &status](const HttpMessage &request) -> HttpAnswer {
            return request.target.startsWith("/?") ? HttpPeer::login() : HttpAnswer{status, body, {}};
        };
        DshTransport client;
        client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        for (const int responseStatus : {200, 400}) {
            status = responseStatus;
            QJsonValue result;
            QString error;
            bool settled = false;
            client.json("GET", QUrl("/json-value"), {}, this, [&](QJsonValue value, QString failure) {
                result = value; error = failure; settled = true;
            });
            QTRY_VERIFY(settled);
            QCOMPARE(error.isEmpty(), status == 200 && !expected.isUndefined());
            if (status == 400) QVERIFY(error.contains(QStringLiteral("400")));
            QCOMPARE(result, expected);
        }
    }
    void postJsonOnceDoesNotReplayAfterLostAcknowledgement_data() {
        QTest::addColumn<bool>("receipt");
        QTest::newRow("explicit-single-pass") << false;
        QTest::newRow("guarded-delete-receipt") << true;
    }
    void postJsonOnceDoesNotReplayAfterLostAcknowledgement() {
        QFETCH(bool, receipt);
        const QUrl relative(receipt ? "/dsh-go/v1/sessions/delete" : "/json-post-once");
        const QJsonObject body = receipt ? QJsonObject{{"sessionId", "synthetic-selected-session"}}
            : QJsonObject{{"content", QStringLiteral("新增待办：中文 e\u0301 \U0001f642\r\n").repeated(8192)}};
        const auto expectedBody = QJsonDocument(body).toJson(QJsonDocument::Compact);
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        int posts = 0;
        peer.handler = [&](const HttpMessage &request) -> HttpAnswer {
            if (request.target.startsWith("/?")) return HttpPeer::login();
            // HttpPeer calls the handler only after the complete body has arrived.
            // The first POST receives FIN without even an HTTP status line.
            if (++posts == 1) return {200, {}, {}, true};
            return {200, "{\"accepted\":true}", {}};
        };
        DshTransport client;
        client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QCOMPARE(peer.requests.size(), 1);
        int settled = 0;
        QJsonValue result;
        QString error;
        const auto done = [&](QJsonValue value, QString failure) {
            result = value; error = failure; ++settled;
        };
        for (int submission = 1; submission <= 3; ++submission) {
            if (receipt) client.json("POST", relative, body, this, done, DshTransport::JsonReply::Receipt);
            else client.postJsonOnce(relative, body, this, done);
            QTRY_COMPARE(settled, submission);
            QCOMPARE(posts, submission);
            QCOMPARE(peer.requests.size(), submission + 1);
            const auto &request = peer.requests.constLast();
            QCOMPARE(request.method, "POST");
            QCOMPARE(request.target, relative.toEncoded());
            QCOMPARE(request.headers.value("cookie"), "dsh-auth-unit=v1.test");
            QCOMPARE(request.body, expectedBody);
            if (submission == 1) {
                QVERIFY(!error.isEmpty());
            } else {
                // Equal text in later explicit submissions must not be deduplicated.
                QVERIFY2(error.isEmpty(), qPrintable(error));
                QCOMPARE(result.toObject(), QJsonObject({{"accepted", true}}));
            }
        }
    }
    void promptSurvivesExpiredKeepAlive() {
        HttpPeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost));
        QSet<quint16> idle;
        peer.handler = [&](const HttpMessage &message) -> HttpAnswer {
            // The peer advertised keep-alive but has stopped accepting work on
            // that connection. Discard any attempt to use it without a reply.
            if (idle.contains(message.peerPort)) return {200, {}, {}, true};
            idle.insert(message.peerPort);
            if (message.method == "GET") {
                auto login = HttpPeer::login();
                login.keepAlive = true;
                return login;
            }
            const auto id = QJsonDocument::fromJson(message.body).object().value("rpcId");
            const QJsonObject receipt{{"type", "server-response"}, {"rpcId", id},
                {"result", QJsonObject{{"ok", true}, {"value", "accepted"}}}};
            return {200, QJsonDocument(receipt).toJson(QJsonDocument::Compact), {}, false, true};
        };
        DshTransport client;
        client.login(peer.launch());
        QTRY_VERIFY(client.authenticated());
        for (int intent = 1; intent <= 2; ++intent) {
            bool settled = false;
            client.rpc("session/prompt", {{"requestId", QString::number(intent)}, {"text", "same text"}},
                       this, [&](QJsonValue value, QString error) {
                settled = true;
                QVERIFY2(error.isEmpty(), qPrintable(error));
                QCOMPARE(value.toString(), QStringLiteral("accepted"));
            });
            QTRY_VERIFY(settled);
            QCOMPARE(peer.requests.size(), intent + 1);
            QCOMPARE(peer.requests.constLast().headers.value("cookie"), "dsh-auth-unit=v1.test");
        }
    }
    void promptRpcDoesNotReplayAfterLostAcknowledgement() {
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        int posts = 0;
        peer.handler = [&](const HttpMessage &message) -> HttpAnswer {
            if (message.method == "GET") return HttpPeer::login();
            if (++posts == 1) return {200, {}, {}, true};
            const auto rpcId = QJsonDocument::fromJson(message.body).object().value("rpcId");
            const QJsonObject receipt{{"type", "server-response"}, {"rpcId", rpcId},
                {"result", QJsonObject{{"ok", true}, {"value", QJsonObject{{"accepted", true}}}}}};
            return {200, QJsonDocument(receipt).toJson(QJsonDocument::Compact), {}};
        };
        DshTransport client;
        client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        int settled = 0;
        QString error;
        QJsonValue value;
        const auto done = [&](QJsonValue result, QString failure, const QVariantMap &) {
            value = result; error = failure; ++settled;
        };
        const QJsonArray content{QJsonObject{{"type", "text"}, {"text", "same intentional text"}}};
        QString firstRpcId;
        for (const QString &requestId : {QStringLiteral("first-intent"), QStringLiteral("second-intent")}) {
            const QJsonObject request{{"sessionId", "same-session"}, {"requestId", requestId}, {"content", content}};
            client.rpcWithDetails(QStringLiteral("session/prompt"), {{"request", request}}, this, done);
            const int expectedPosts = firstRpcId.isEmpty() ? 1 : 2;
            QTRY_COMPARE(settled, expectedPosts);
            QCOMPARE(posts, expectedPosts);
            const auto &message = peer.requests.constLast();
            QCOMPARE(message.target, "/api/session/prompt");
            const auto sent = QJsonDocument::fromJson(message.body).object();
            QCOMPARE(sent.value("payload").toObject().value("args").toObject().value("request").toObject(), request);
            const auto rpcId = sent.value("rpcId").toString();
            QVERIFY(!rpcId.isEmpty());
            if (expectedPosts == 1) {
                QVERIFY(!error.isEmpty());
                firstRpcId = rpcId;
            } else {
                QVERIFY2(error.isEmpty(), qPrintable(error));
                QVERIFY(value.toObject().value("accepted").toBool());
                QVERIFY(rpcId != firstRpcId);
            }
        }
    }
    void proxyMountSurvivesHttpAndWebSocketResolution() {
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler=[](const HttpMessage &r) -> HttpAnswer {
            return r.target.startsWith("/mount/dsh/?token=") ? HttpPeer::login() : HttpAnswer{200,"{}",{}};
        };
        QUrl launch=peer.launch(); launch.setPath("/mount/dsh/");
        DshTransport client; client.login(launch); QTRY_VERIFY(client.authenticated());
        QCOMPARE(client.socketRequest("/api/remote.mux").url().path(),QStringLiteral("/mount/dsh/api/remote.mux"));
        bool done=false; QString error;
        client.json("GET", QUrl("/dsh-go/v1/contributions?v=1"), {}, this, [&](QJsonValue,QString e){ done=true; error=e; });
        QTRY_VERIFY(done); QVERIFY(error.isEmpty()); QCOMPARE(peer.requests.last().target,"/mount/dsh/dsh-go/v1/contributions?v=1");
    }

    void rejectsInsecureLoginAndHttpRefusal() {
        DshTransport client;
        client.login(QUrl("http://203.0.113.4/?token=secret-value"));
        QVERIFY(!client.authenticated()); QVERIFY(!client.authenticating()); QVERIFY(!client.statusText().contains("secret-value"));
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &req) -> HttpAnswer { return req.method == "GET" ? HttpPeer::login() : HttpAnswer{401, "denied", {}}; };
        client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QString error; client.rpc("session/list", {}, this, [&](QJsonValue, QString e){error=e;});
        QTRY_VERIFY(!client.authenticated()); QVERIFY(error.contains("401"));
    }
    void fileBytesAndSessionReceipt() {
        const QByteArray original("A\0B\xff\r\n", 6);
        QTemporaryFile file; QVERIFY(file.open()); QCOMPARE(file.write(original), original.size()); file.close();
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &req) -> HttpAnswer {
            return req.method == "GET" ? HttpPeer::login()
                : HttpAnswer{200, QJsonDocument(QJsonObject{{"ok", true}, {"value", fileReceipt(req.body)}}).toJson(), {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const auto a = authorized(client, {{"url",QUrl::fromLocalFile(file.fileName())},{"name","a & b.bin"},{"mime","application/octet-stream"}}, "session B/+");
        QJsonValue block; QString error; int settled = 0;
        auto cb = [&](QJsonValue v, QString e){block=v; error=e; ++settled;};
        client.upload("session B/+", a, this, cb); QTRY_COMPARE(settled, 1); QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(block.toObject(), QJsonObject({{"type","file"},{"receiptId","real-file-token"}}));
        const auto &post = peer.requests.last(); QCOMPARE(post.body, original);
        const auto url = QUrl::fromEncoded(post.target); QCOMPARE(url.path(), "/api/session/uploadFileBinary");
        QCOMPARE(QUrlQuery(url).queryItemValue("sessionId",QUrl::FullyDecoded), "session B/+");
        QCOMPARE(QUrlQuery(url).queryItemValue("name",QUrl::FullyDecoded), "a & b.bin");
        file.remove(); client.upload("session B/+",a,this,cb); QCOMPARE(settled,2); QVERIFY(!error.isEmpty()); QCOMPARE(peer.requests.size(),2);
    }
    void inlineFallbackOnlyOn404() {
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &m) -> HttpAnswer {
            if (m.method == "GET") return HttpPeer::login();
            if (m.target.startsWith("/api/session/upload")) return {404,{}, {}};
            const auto req = QJsonDocument::fromJson(m.body).object();
            const auto data = req["payload"].toObject()["args"].toObject()["request"].toObject()["data"].toString();
            return {200,QJsonDocument(QJsonObject{{"type","server-response"},{"rpcId",req["rpcId"]},{"result",QJsonObject{{"ok",true},
                {"value",fileReceipt(QByteArray::fromBase64(data.toLatin1()), QStringLiteral("old-host"))}}}}).toJson(),{}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const QByteArray bytes = QByteArray::fromHex("0001ff");
        int done = 0; QString error; QJsonValue result;
        const auto item = authorized(client, {{"data",bytes},{"name","a.bin"}});
        auto stage = [&]{client.upload("s", item, this, [&](QJsonValue v, QString e){result=v;error=e;++done;});};
        stage(); QTRY_COMPARE(done,1); QCOMPARE(error,QString{}); QCOMPARE(result.toObject()["receiptId"], "old-host");
        QCOMPARE(peer.requests.size(),3); const auto &r = peer.requests.last(); QCOMPARE(r.target,"/api/fileUploads/upload");
        const auto args = QJsonDocument::fromJson(r.body).object()["payload"].toObject()["args"].toObject();
        QCOMPARE(args["agentId"],"s"); QCOMPARE(QByteArray::fromBase64(args["request"].toObject()["data"].toString().toLatin1()), bytes);
        stage(); QTRY_COMPARE(done,2); QCOMPARE(peer.requests.size(),4);
    }
    void nativeMimeLossless() {
        QImage image(2,2,QImage::Format_ARGB32); image.fill(qRgba(42,93,123,197));
        QByteArray encoded; QBuffer buffer(&encoded); buffer.open(QIODevice::WriteOnly); QVERIFY(image.save(&buffer,"PNG"));
        QTemporaryFile file; QVERIFY(file.open()); auto url=QUrl::fromLocalFile(file.fileName());
        QMimeData mixed; mixed.setUrls({url}); mixed.setData("image/png",encoded); mixed.setText("正文");
        QString error; const auto items = AttachmentDrop::collect(mixed,error); QVERIFY(error.isEmpty()); QCOMPARE(items.size(),3);
        QCOMPARE(items[0].toMap()["url"].toUrl(),url); QCOMPARE(items[1].toMap()["data"].toByteArray(),encoded); QCOMPARE(items[2].toMap()["text"].toString(),"正文");
        QMimeData raster; raster.setImageData(image); const auto fromBitmap=AttachmentDrop::collect(raster,error);
        QCOMPARE(QImage::fromData(fromBitmap[0].toMap()["data"].toByteArray()).pixel(0,0),image.pixel(0,0));
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost)); peer.handler=[](const HttpMessage &){return HttpPeer::login();};
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QJsonObject content; client.upload("s",items[1].toMap(),this,[&](QJsonValue v,QString e){content=v.toObject();error=e;});
        QVERIFY(error.isEmpty()); QCOMPARE(content["type"],"image"); QCOMPARE(content["mediaType"],"image/png");
        QCOMPARE(QByteArray::fromBase64(content["data"].toString().toLatin1()),encoded); QCOMPARE(peer.requests.size(),1);
    }
    void droppedUnknownExtensionRemainsReference() {
        QTemporaryDir directory; QVERIFY(directory.isValid());
        const QByteArray bytes("READABLE_UNKNOWN_FILE_MUST_NOT_INLINE\r\n");
        for (const QString &name : {QStringLiteral("unknown.gxde-f018"), QStringLiteral("known.txt")}) {
            QFile file(directory.filePath(name)); QVERIFY(file.open(QIODevice::WriteOnly));
            QCOMPARE(file.write(bytes), bytes.size()); file.close();
            QMimeData drop; drop.setUrls({QUrl::fromLocalFile(file.fileName())});
            for (bool snapshotImages : {false, true}) {
                QString error;
                const auto items = AttachmentDrop::collect(drop, error, snapshotImages);
                QVERIFY2(error.isEmpty(), qPrintable(error)); QCOMPARE(items.size(), 1);
                const auto item = items.front().toMap();
                const bool knownText = name == QStringLiteral("known.txt");
                QCOMPARE(item.value("mime").toString(), knownText ? QStringLiteral("text/plain") : QStringLiteral("application/octet-stream"));
                QCOMPARE(SelectedFilePolicy().describe(item).value("mode").toString(),
                         knownText ? QStringLiteral("inline-text") : QStringLiteral("reference"));
                DshTransport::Attachment prepared;
                QVERIFY2(DshTransport::prepareAttachment(item, "s", "scope", prepared, error), qPrintable(error));
                QVERIFY(!prepared.device);
                QCOMPARE(prepared.content.value("type").toString(), QStringLiteral("text"));
                const auto text = prepared.content.value("text").toString();
                if (knownText) QCOMPARE(text, QStringLiteral("【附件】known.txt\n") + QString::fromUtf8(bytes));
                else {
                    QVERIFY(text.contains(QStringLiteral("Reference only")));
                    QVERIFY(text.contains(QStringLiteral("MIME: application/octet-stream")));
                    QVERIFY(text.contains(QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex())));
                    QVERIFY(!text.contains(QString::fromUtf8(bytes)) && !text.contains(QString::fromLatin1(bytes.toBase64())));
                    QVERIFY(!text.contains(directory.path()));
                }
            }
        }
        // A content-detected image with no known extension must keep the existing
        // image validation/snapshot path, not become an ordinary file or text.
        QImage image(2, 2, QImage::Format_ARGB32); image.fill(qRgba(42, 93, 123, 197));
        QByteArray png; QBuffer encoded(&png); QVERIFY(encoded.open(QIODevice::WriteOnly));
        QVERIFY(image.save(&encoded, "PNG"));
        QFile imageFile(directory.filePath(QStringLiteral("image.gxde-f018")));
        QVERIFY(imageFile.open(QIODevice::WriteOnly)); QCOMPARE(imageFile.write(png), png.size()); imageFile.close();
        QMimeData drop; drop.setUrls({QUrl::fromLocalFile(imageFile.fileName())});
        QString error;
        const auto items = AttachmentDrop::collect(drop, error, true);
        QVERIFY2(error.isEmpty(), qPrintable(error)); QCOMPARE(items.size(), 1);
        DshTransport::Attachment prepared;
        QVERIFY2(DshTransport::prepareAttachment(items.front().toMap(), "s", "scope", prepared, error), qPrintable(error));
        QCOMPARE(prepared.content.value("type").toString(), QStringLiteral("image"));
        QCOMPARE(prepared.content.value("mediaType").toString(), QStringLiteral("image/png"));
        QCOMPARE(QByteArray::fromBase64(prepared.content.value("data").toString().toLatin1()), png);
        QVERIFY(!prepared.device);
    }
    void canonicalImageRetainsExactBytesAndIntegrity() {
        QFile metadata(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/input.json"));
        QVERIFY(metadata.open(QIODevice::ReadOnly));
        const auto image = QJsonDocument::fromJson(metadata.readAll()).object().value("image").toObject();
        QFile original(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/") + image.value("file").toString());
        QVERIFY(original.open(QIODevice::ReadOnly));
        const auto bytes = original.readAll();
        QCOMPARE(bytes.size(), image.value("bytes").toInteger());
        QCOMPARE(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex(), image.value("sha256").toString().toLatin1());
        const QVariantMap attachment{{"url", QUrl::fromLocalFile(original.fileName())}, {"name", image.value("file").toString()},
            {"mime", image.value("mediaType").toString()}, {"size", image.value("bytes").toVariant()},
            {"sha256", image.value("sha256").toString()}, {"owned", true}};
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &message) -> HttpAnswer {
            return message.method == "GET" ? HttpPeer::login() : HttpAnswer{500, {}, {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QJsonValue block; QString error; int settled = 0;
        const auto done = [&](QJsonValue value, QString failure) { block = value; error = failure; ++settled; };
        client.upload(QStringLiteral("chosen-session"), attachment, this, done);
        QCOMPARE(settled, 1); QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(block.toObject().value("type").toString(), QStringLiteral("image"));
        QCOMPARE(block.toObject().value("mediaType"), image.value("mediaType"));
        QCOMPARE(QByteArray::fromBase64(block.toObject().value("data").toString().toLatin1()), bytes);
        QCOMPARE(peer.requests.size(), 1); // Image bytes only leave in the explicit complete prompt.
        auto changed = attachment;
        changed.remove("url");
        auto altered = bytes;
        altered[altered.size() - 1] = char(altered.at(altered.size() - 1) ^ 1);
        changed.insert("data", altered);
        client.upload(QStringLiteral("chosen-session"), changed, this, done);
        QCOMPARE(settled, 2); QVERIFY(error.contains(QStringLiteral("SHA-256"))); QVERIFY(block.isNull());
        changed.insert("data", bytes.left(bytes.size() - 1));
        client.upload(QStringLiteral("chosen-session"), changed, this, done);
        QCOMPARE(settled, 3); QVERIFY(error.contains(QStringLiteral("字节数已改变"))); QVERIFY(block.isNull());
        auto missing = attachment;
        QTemporaryFile vanished; QVERIFY(vanished.open());
        const auto missingUrl = QUrl::fromLocalFile(vanished.fileName());
        QVERIFY(vanished.remove());
        missing.insert("url", missingUrl);
        missing.insert("sourceUrl", attachment.value("url"));
        client.upload(QStringLiteral("chosen-session"), missing, this, done);
        QCOMPARE(settled, 4); QVERIFY(error.contains(QStringLiteral("原件缺失"))); QVERIFY(block.isNull());
        QCOMPARE(peer.requests.size(), 1); // Never fall back to sourceUrl or upload a partial image.
    }
    void unsupportedAndCorruptImagesNeverBecomeFiles() {
        QFile original(QStringLiteral(GXDE_CONTRACTS_DIR "/attachments/source.png"));
        QVERIFY(original.open(QIODevice::ReadOnly));
        const auto png = original.readAll();
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &) { return HttpPeer::login(); };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const QVariantList invalid{
            QVariantMap{{"name", "vector.svg"}, {"mime", "image/svg+xml"}, {"data", QByteArray("<svg xmlns='http://www.w3.org/2000/svg'/>")}},
            QVariantMap{{"name", "bitmap.bmp"}, {"mime", "image/bmp"}, {"data", png}},
            QVariantMap{{"name", "corrupt.png"}, {"mime", "image/png"}, {"data", png.left(50)}},
            QVariantMap{{"name", "mismatch.jpg"}, {"mime", "image/jpeg"}, {"data", png}},
            QVariantMap{{"name", "disguised.bin"}, {"mime", "application/octet-stream"}, {"data", png}}};
        int settled = 0;
        for (const auto &attachment : invalid) {
            QString error; QJsonValue result;
            client.upload(QStringLiteral("s"), attachment.toMap(), this, [&](QJsonValue value, QString failure) {
                result = value; error = failure; ++settled;
            });
            QVERIFY2(!error.isEmpty(), qPrintable(attachment.toMap().value("name").toString()));
            QVERIFY(result.isNull());
        }
        QCOMPARE(settled, invalid.size());
        QCOMPARE(peer.requests.size(), 1);
    }
    void selectedTextProjection_data() {
        QTest::addColumn<QString>("mime");
        QTest::addColumn<QByteArray>("bytes");
        QTest::addColumn<bool>("inlineText");
        const QByteArray ordinary = QStringLiteral("  中文 e\u0301 \U0001f642\t\r\nnext  \n\n").toUtf8();
        for (const QString &mime : {"text/plain", "text/markdown", "text/html", "text/csv", "text/x-source",
                                   "application/json", "application/xml", "application/x-yaml", "application/javascript"})
            QTest::newRow(qPrintable(mime)) << mime << ordinary << true;
        for (const QString &mime : {"", "text", "Text/plain", " text/plain", "application/JSON", "application/json; charset=utf-8",
                                   "application/ld+json", "application/xhtml+xml", "application/yaml", "application/x-javascript",
                                   "application/octet-stream", "application/pdf", "audio/mpeg", "video/mp4"})
            QTest::newRow(qPrintable("excluded-" + mime)) << mime << ordinary << false;
        QTest::newRow("empty") << QStringLiteral("text/plain") << QByteArray() << true;
        QTest::newRow("valid-replacement-character") << QStringLiteral("text/plain") << QStringLiteral("\ufffd\u2028line\u2029end").toUtf8() << true;
        QTest::newRow("bom-whitespace") << QStringLiteral("text/plain") << QStringLiteral("\ufeff \r\ntext\ufeff tail\t\r\n").toUtf8() << true;
        QTest::newRow("limit") << QStringLiteral("text/plain") << QByteArray(524288, 'a') << true;
        QTest::newRow("limit-plus-one") << QStringLiteral("text/plain") << QByteArray(524289, 'a') << false;
        const auto multibyte = (QString(174762, QChar(0x754c)) + QChar(0xe9)).toUtf8();
        QTest::newRow("multibyte-limit") << QStringLiteral("text/plain") << multibyte << true;
        QTest::newRow("multibyte-plus-one") << QStringLiteral("text/plain") << multibyte + 'a' << false;
        const auto bom = QByteArray::fromHex("efbbbf") + QByteArray(524285, 'a');
        QTest::newRow("bom-limit") << QStringLiteral("text/plain") << bom << true;
        QTest::newRow("bom-plus-one") << QStringLiteral("text/plain") << bom + 'a' << false;
        for (const QByteArray &hex : {"80", "c3", "c328", "c0af", "e228a1", "eda080", "f09f92", "f4908080", "fffe6100", "504b03040000"})
            QTest::newRow(qPrintable("invalid-" + QString::fromLatin1(hex))) << QStringLiteral("text/plain") << QByteArray::fromHex(hex) << false;
        for (ushort code = 0; code <= 0x9f; ++code) {
            if ((code >= 0x20 && code < 0x7f) || code == 9 || code == 10 || code == 13) continue;
            QTest::newRow(qPrintable(QStringLiteral("control-%1").arg(code))) << QStringLiteral("text/plain")
                << (QStringLiteral("before") + QChar(code) + QStringLiteral("after")).toUtf8() << false;
        }
    }
    void selectedTextProjection() {
        QFETCH(QString, mime);
        QFETCH(QByteArray, bytes);
        QFETCH(bool, inlineText);
        const QVariantMap item{{"name", "C:\\private\\note.gxde-f018"}, {"mime", mime}, {"data", bytes}};
        const auto description = SelectedFilePolicy().describe(item);
        QCOMPARE(description.value("mode").toString(), inlineText ? QStringLiteral("inline-text") : QStringLiteral("reference"));
        QCOMPARE(description.value("name").toString(), QStringLiteral("note.gxde-f018"));
        QCOMPARE(description.value("size").toLongLong(), bytes.size());
        const auto digest = QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
        QCOMPARE(description.value("sha256").toString(), digest);
        QVERIFY(!description.contains("data") && !description.contains("url") && !description.contains("text"));
        DshTransport::Attachment prepared;
        QString error;
        QVERIFY2(DshTransport::prepareAttachment(item, "s", "scope", prepared, error), qPrintable(error));
        QVERIFY(!prepared.device);
        QCOMPARE(prepared.content.value("type").toString(), QStringLiteral("text"));
        const auto text = prepared.content.value("text").toString();
        if (inlineText) {
            const auto prefix = QStringLiteral("【附件】note.gxde-f018\n");
            QVERIFY(text.startsWith(prefix));
            QCOMPARE(text.mid(prefix.size()).toUtf8(), bytes);
        } else {
            QVERIFY(text.startsWith(QStringLiteral("【附件引用】note.gxde-f018\n")));
            QVERIFY(text.contains("Local desktop reference: sha256:" + digest));
            QVERIFY(text.contains(QStringLiteral("Size: %1 bytes").arg(bytes.size())));
            QVERIFY(text.contains("MIME: " + prepared.mime));
            QVERIFY(text.contains(QStringLiteral("Reference only; file contents have not been provided.")));
            QVERIFY(!text.contains(QString::fromLatin1(bytes.toBase64())));
            QVERIFY(!text.contains(QStringLiteral("private")) && !text.contains(QStringLiteral("portal:")));
        }
    }
    void inferredYamlMatchesTheSelectedFilePolicy() {
        const QByteArray bytes("name: beta\r\n");
        for (const auto &name : {QStringLiteral("sample.yaml"), QStringLiteral("sample.YML")}) {
            DshTransport::Attachment prepared; QString error;
            QVERIFY2(DshTransport::prepareAttachment({{"name",name},{"data",bytes}}, "s", "scope", prepared, error), qPrintable(error));
            QCOMPARE(prepared.mime,QStringLiteral("application/x-yaml"));
            QCOMPARE(prepared.content.value("text").toString(), QStringLiteral("【附件】%1\n").arg(name)+QString::fromUtf8(bytes));
            QVERIFY(!prepared.device);
        }
    }
    void labelsAndManualPathsStayLocal() {
        const QList<QPair<QString, QString>> labels{
            {QStringLiteral("/private/report.txt"), QStringLiteral("report.txt")},
            {QStringLiteral("C:\\private/report.txt"), QStringLiteral("report.txt")},
            {QStringLiteral("C:report.txt"), QStringLiteral("report.txt")},
            {QStringLiteral("report\r\nMIME: fake\t\u0085\u2028\u2029.txt"), QStringLiteral("reportMIME: fake.txt")},
            {QStringLiteral("\u2066safe\u202etxt.exe\u2069"), QStringLiteral("safetxt.exe")},
            {QStringLiteral("  report.txt  "), QStringLiteral("report.txt")},
            {QStringLiteral("C:\\private\\"), QStringLiteral("attachment")},
            {QStringLiteral(".."), QStringLiteral("attachment")}};
        for (const auto &label : labels) {
            const auto description = SelectedFilePolicy().describe({{"name", label.first}, {"mime", "text/plain"}, {"data", QByteArray("body")}});
            QCOMPARE(description.value("name").toString(), label.second);
        }
        const QString manual = QStringLiteral("  [文件] /private/unselected.txt\nfile:///private/unselected.txt\r\n");
        DshTransport::Attachment prepared;
        QString error;
        QVERIFY(DshTransport::prepareAttachment({{"text", manual}}, "s", "scope", prepared, error));
        QCOMPARE(prepared.content, QJsonObject({{"type", "text"}, {"text", manual}}));
        QVERIFY(SelectedFilePolicy().authorize({{"text", manual}}, "s", "scope").contains("error"));
    }
    void consentIsLocalScopedAndByteBound() {
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &) { return HttpPeer::login(); };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        SelectedFilePolicy policy;
        QVariantMap item{{"name", "selected.txt"}, {"mime", "text/plain"}, {"data", QByteArray("original")}};
        const auto description = policy.describe(item);
        QCOMPARE(description.value("mode").toString(), QStringLiteral("inline-text"));
        const auto scope = client.fileGrantScope("s");
        const auto consent = policy.authorize(item, "s", scope);
        QVERIFY2(consent.contains("grant"), qPrintable(consent.value("error").toString()));
        QCOMPARE(peer.requests.size(), 1); // Describe and consent perform no transfer.
        item.insert("originalGrant", consent.value("grant"));
        DshTransport::Attachment prepared;
        QString error;
        QVERIFY(DshTransport::prepareAttachment(item, "s", scope, prepared, error));
        QVERIFY(prepared.content.isEmpty() && prepared.device); // Explicit consent overrides small text.
        QCOMPARE(prepared.device->readAll(), QByteArray("original"));
        QVERIFY(!DshTransport::prepareAttachment(item, "other", scope, prepared, error));
        QVERIFY(!DshTransport::prepareAttachment(item, "s", scope + "stale", prepared, error));
        auto altered = item;
        altered.insert("data", QByteArray("modified"));
        QVERIFY(!DshTransport::prepareAttachment(altered, "s", scope, prepared, error));
        altered.insert("data", QByteArray("original!"));
        QVERIFY(!DshTransport::prepareAttachment(altered, "s", scope, prepared, error));
        altered = item;
        altered.insert("originalGrant", true);
        QVERIFY(!DshTransport::prepareAttachment(altered, "s", scope, prepared, error));
        altered.remove("originalGrant");
        altered.insert("uploadOriginal", true);
        altered.insert("mime", "application/octet-stream");
        QVERIFY(DshTransport::prepareAttachment(altered, "s", scope, prepared, error));
        QVERIFY(!prepared.device && prepared.content.value("text").toString().contains("Reference only"));
        altered = item;
        altered.remove("originalGrant");
        altered.insert("sha256", description.value("sha256"));
        altered.insert("size", description.value("size"));
        altered.insert("data", QByteArray("modified"));
        QVERIFY(!DshTransport::prepareAttachment(altered, "s", scope, prepared, error));
        QVERIFY(policy.describe(altered).contains("error"));
        client.logout();
        client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QVERIFY(scope != client.fileGrantScope("s"));
        QVERIFY(!DshTransport::prepareAttachment(item, "s", client.fileGrantScope("s"), prepared, error));
        QCOMPARE(peer.requests.size(), 2); // Login only, including all negative grant cases.
    }
    void authorizedDiskFileUsesStableSnapshot() {
        const QByteArray bytes = QByteArray(1024 * 1024 + 3, 'a') + QByteArray::fromHex("00ff");
        QTemporaryFile file; QVERIFY(file.open()); QCOMPARE(file.write(bytes), bytes.size()); file.close();
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &request) -> HttpAnswer {
            if (request.method == "GET") return HttpPeer::login();
            return {200, QJsonDocument(QJsonObject{{"ok", true}, {"value", fileReceipt(request.body)}}).toJson(), {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const auto item = authorized(client, {{"url", QUrl::fromLocalFile(file.fileName())}, {"name", "payload.bin"}, {"mime", "application/octet-stream"}});
        DshTransport::Attachment prepared;
        QString error;
        QVERIFY2(DshTransport::prepareAttachment(item, "s", client.fileGrantScope("s"), prepared, error), qPrintable(error));
        QVERIFY(dynamic_cast<QTemporaryFile *>(prepared.device.data()));
        QFile replacement(file.fileName()); QVERIFY(replacement.open(QIODevice::WriteOnly | QIODevice::Truncate));
        QCOMPARE(replacement.write("changed"), 7); replacement.close();
        int settled = 0;
        client.uploadPrepared("s", client.fileGrantScope("s"), prepared, this, [&](QJsonValue value, QString failure) {
            ++settled; error = failure; QCOMPARE(value.toObject().value("receiptId").toString(), QStringLiteral("real-file-token"));
        });
        QTRY_COMPARE(settled, 1); QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(peer.requests.last().body, bytes);
        QVERIFY(replacement.open(QIODevice::ReadOnly)); QCOMPARE(replacement.readAll(), QByteArray("changed"));
    }
    void invalidReceipts_data() {
        QTest::addColumn<QString>("fault");
        for (const QString &fault : {"missing-id", "missing-file", "wrong-hash", "wrong-length", "fractional-length", "text-length", "wrong-session"})
            QTest::newRow(qPrintable(fault)) << fault;
    }
    void invalidReceipts() {
        QFETCH(QString, fault);
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [&](const HttpMessage &request) -> HttpAnswer {
            if (request.method == "GET") return HttpPeer::login();
            auto value = fileReceipt(request.body);
            auto file = value.value("file").toObject();
            if (fault == "missing-id") value.remove("receiptId");
            if (fault == "wrong-hash") file.insert("attachmentId", "sha256:" + QString(64, '0'));
            if (fault == "wrong-length") file.insert("bytes", request.body.size() + 1);
            if (fault == "fractional-length") file.insert("bytes", request.body.size() + 0.5);
            if (fault == "text-length") file.insert("bytes", QString::number(request.body.size()));
            value.insert("file", file);
            if (fault == "missing-file") value.remove("file");
            if (fault == "wrong-session") value.insert("sessionId", "other");
            return {200, QJsonDocument(QJsonObject{{"ok", true}, {"value", value}}).toJson(), {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const auto item = authorized(client, {{"name", "payload.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("original")}});
        int done = 0; QString error; QJsonValue result;
        client.upload("s", item, this, [&](QJsonValue value, QString failure) { result = value; error = failure; ++done; });
        QTRY_COMPARE(done, 1);
        QVERIFY(!error.isEmpty()); QVERIFY(result.toObject().isEmpty());
        QCOMPARE(peer.requests.size(), 2); // No compatibility fallback on a malformed success.
    }
    void refusedUploadsNeverReplay_data() {
        QTest::addColumn<int>("status");
        for (int status : {200, 400, 403, 404, 409, 500}) QTest::newRow(qPrintable(QString::number(status))) << status;
    }
    void refusedUploadsNeverReplay() {
        QFETCH(int, status);
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [&](const HttpMessage &request) -> HttpAnswer {
            if (request.method == "GET") return HttpPeer::login();
            return {status, R"({"ok":false,"error":{"code":"session/not-found","message":"Refused target"}})", {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const auto item = authorized(client, {{"name", "payload.bin"}, {"mime", "application/octet-stream"}, {"data", QByteArray("original")}});
        int done = 0; QString error;
        client.upload("s", item, this, [&](QJsonValue, QString failure) { error = failure; ++done; });
        QTRY_COMPARE(done, 1); QVERIFY(!error.isEmpty());
        QCOMPARE(peer.requests.size(), 2);
    }
    void selectedFilesUploadOnlyWithExplicitConsent() {
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        peer.handler = [](const HttpMessage &request) -> HttpAnswer {
            if (request.method == "GET") return HttpPeer::login();
            return {200, QJsonDocument(QJsonObject{{"ok", true}, {"value", fileReceipt(request.body)}}).toJson(), {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        const QList<QByteArray> files{QByteArray::fromHex("c32800ff"), QByteArray(524289, 'a')};
        int settled = 0;
        QString error;
        QJsonValue result;
        const auto done = [&](QJsonValue value, QString failure) { result = value; error = failure; ++settled; };
        for (int index = 0; index < files.size(); ++index) {
            const QVariantMap item{{"name", "selected.txt"}, {"mime", "text/plain"}, {"data", files.at(index)}};
            client.upload("s", item, this, done);
            QCOMPARE(settled, index * 2 + 1); QVERIFY2(error.isEmpty(), qPrintable(error));
            QCOMPARE(result.toObject().value("type").toString(), QStringLiteral("text"));
            QVERIFY(result.toObject().value("text").toString().contains("Reference only"));
            QCOMPARE(peer.requests.size(), index + 1);
            client.upload("s", authorized(client, item), this, done);
            QTRY_COMPARE(settled, index * 2 + 2); QVERIFY2(error.isEmpty(), qPrintable(error));
            QCOMPARE(result.toObject(), QJsonObject({{"type", "file"}, {"receiptId", "real-file-token"}}));
            QCOMPARE(peer.requests.last().body, files.at(index));
            QCOMPARE(peer.requests.size(), index + 2);
        }
    }
    void businessRejectionsRequireMatchingRequest() {
        HttpPeer peer; QVERIFY(peer.listen(QHostAddress::LocalHost));
        bool mismatch = false;
        peer.handler = [&](const HttpMessage &message) -> HttpAnswer {
            if (message.method == "GET") return HttpPeer::login();
            const auto request = QJsonDocument::fromJson(message.body).object();
            const auto id = mismatch ? QJsonValue(QStringLiteral("another-request")) : request.value("rpcId");
            return {200, QJsonDocument(QJsonObject{{"type", "server-response"}, {"rpcId", id}, {"result", QJsonObject{
                {"ok", false}, {"error", QJsonObject{{"code", "session/attachment-invalid"}, {"message", "Image rejected"},
                    {"details", QJsonObject{{"reason", "MODEL_DOES_NOT_SUPPORT_IMAGES"}}}}}}}}).toJson(), {}};
        };
        DshTransport client; client.login(peer.launch()); QTRY_VERIFY(client.authenticated());
        QString error; QJsonValue result; QVariantMap details; int settled = 0;
        const auto done = [&](QJsonValue value, QString failure, QVariantMap native) {
            result = value; error = failure; details = native; ++settled;
        };
        client.rpcWithDetails(QStringLiteral("session/prompt"), {}, this, done);
        QTRY_COMPARE(settled, 1);
        QVERIFY(result.isNull());
        QVERIFY(error.contains(QStringLiteral("session/attachment-invalid")));
        QVERIFY(error.contains(QStringLiteral("MODEL_DOES_NOT_SUPPORT_IMAGES")));
        QVERIFY(error.contains(QStringLiteral("不支持图像")));
        QCOMPARE(details.value("code").toString(), QStringLiteral("session/attachment-invalid"));
        QCOMPARE(details.value("reason").toString(), QStringLiteral("MODEL_DOES_NOT_SUPPORT_IMAGES"));
        mismatch = true;
        client.rpcWithDetails(QStringLiteral("session/prompt"), {}, this, done);
        QTRY_COMPARE(settled, 2);
        QVERIFY(result.isNull());
        QVERIFY(error.contains(QStringLiteral("ID 不匹配")));
        QVERIFY(!error.contains(QStringLiteral("MODEL_DOES_NOT_SUPPORT_IMAGES")));
        QVERIFY(details.isEmpty());
    }
};
QTEST_MAIN(TransportTest)
#include "tst_transport.moc"
