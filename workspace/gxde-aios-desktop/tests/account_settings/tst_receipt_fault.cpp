// Qt-only HTTP fault injection, not a native Host proof. The genuine rotation
// positive control is account_settings/window.py --owner-regressions.
#include "HttpPeer.h"
#include "net/DshTransport.h"
#include "preferences/AccountSettings.h"
#include <QJsonArray>
#include <QJsonDocument>
#include <QSignalSpy>
#include <QTest>
#include <QUrlQuery>
#include <QUuid>

namespace {
struct AccountReceiptPeer : HttpPeer {
    const QString id = QStringLiteral("gxde-account-") + QUuid::createUuid().toString(QUuid::WithoutBraces);
    const QString name = QStringLiteral("Owned receipt fault fixture");
    const QString model = QStringLiteral("shared");
    const QByteArray token = QUuid::createUuid().toByteArray(QUuid::WithoutBraces);
    const QByteArray cookie = QUuid::createUuid().toByteArray(QUuid::WithoutBraces);
    const QString replacement = QUuid::createUuid().toString(QUuid::WithoutBraces);
    bool freshReceipt = false, invalidRequest = false, receivedReplacement = false;
    int revision = 31, posts = 0, readsAfterPost = 0;
    QByteArray postReceipt, lastReadback;

    QUrl launchUrl() const {
        QUrl url(QStringLiteral("http://127.0.0.1:%1/").arg(serverPort()));
        QUrlQuery query; query.addQueryItem(QStringLiteral("token"), QString::fromUtf8(token));
        url.setQuery(query); return url;
    }
    QString endpoint() const { return QStringLiteral("http://127.0.0.1:%1/catalog/v1").arg(serverPort()); }
    QJsonObject snapshot() const {
        return {{"accounts", QJsonArray{QJsonObject{{"id", id}, {"name", name}, {"baseURL", endpoint()},
                    {"model", model}, {"models", QJsonArray{model}}, {"configured", true}}}},
                {"activeId", id}, {"defaultSelection", QJsonObject{{"provider", id}, {"model", model}}},
                {"revision", revision}, {"defaultRevision", 7}};
    }
    AccountReceiptPeer() {
        handler = [this](const HttpMessage &request) -> HttpAnswer {
            const QUrl target(QString::fromUtf8(request.target));
            const QUrlQuery query(target);
            if (request.method == "GET" && target.path() == QStringLiteral("/")
                && query.queryItemValue(QStringLiteral("token")).toUtf8() == token) {
                return {303, {}, "Location: /\r\nSet-Cookie: dsh-auth-unit=" + cookie + "; Path=/; HttpOnly\r\n"};
            }
            if (target.path() != QStringLiteral("/api/gxde/accounts")
                || query.queryItemValue(QStringLiteral("catalog")) != QStringLiteral("1")
                || query.queryItemValue(QStringLiteral("selection")) != QStringLiteral("1")
                || request.headers.value("cookie") != "dsh-auth-unit=" + cookie) {
                invalidRequest = true; return {403, "{}", {}};
            }
            if (request.method == "GET") {
                const auto body = QJsonDocument(snapshot()).toJson(QJsonDocument::Compact);
                if (posts) { ++readsAfterPost; lastReadback = body; }
                return {200, body, {}};
            }
            if (request.method != "POST") { invalidRequest = true; return {405, "{}", {}}; }
            ++posts;
            const auto body = QJsonDocument::fromJson(request.body).object();
            receivedReplacement = body.value("secret").toString() == replacement;
            if (!receivedReplacement || body.value("op") != "edit" || body.value("id") != id
                || body.value("name") != name || body.value("baseURL") != endpoint() || body.value("model") != model
                || body.value("revision").toInt(-1) != revision || body.value("defaultRevision").toInt(-1) != 7) {
                invalidRequest = true; return {400, "{}", {}};
            }
            // Deliberately return the cached pre-edit shape, or advance only the account revision.
            // This peer does not represent a credential store or a native mutation.
            if (freshReceipt) ++revision;
            postReceipt = QJsonDocument(snapshot()).toJson(QJsonDocument::Compact);
            return {200, postReceipt, {}};
        };
    }
};
}

class AccountReceiptFaultTest : public QObject {
    Q_OBJECT
private slots:
    void gatewayFailureUsesRequestContext_data() {
        QTest::addColumn<QString>("operation");
        QTest::addColumn<bool>("failRead");
        QTest::newRow("list") << QString() << true;
        QTest::newRow("discover") << QStringLiteral("discover") << false;
        for (const auto &op : {QStringLiteral("edit"), QStringLiteral("delete")}) {
            QTest::newRow(qPrintable(op + "-post")) << op << false;
            QTest::newRow(qPrintable(op + "-readback")) << op << true;
        }
    }

    void gatewayFailureUsesRequestContext() {
        QFETCH(QString, operation);
        QFETCH(bool, failRead);
        AccountReceiptPeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost));
        auto state = peer.snapshot();
        state.insert("activeId", "");
        state.insert("defaultSelection", QJsonObject{{"provider", "other"}, {"model", "other"}});
        int reads = 0;
        QStringList posts;
        peer.handler = [&](const HttpMessage &request) -> HttpAnswer {
            if (QUrl::fromEncoded(request.target).path() != "/api/gxde/accounts") return HttpPeer::login();
            if (request.method == "GET") {
                ++reads;
                if (failRead && reads == (operation.isEmpty() ? 1 : 2)) return {502, {}, {}};
            } else {
                const auto body = QJsonDocument::fromJson(request.body).object();
                posts.append(body.value("op").toString());
                if (body.value("id") != peer.id) return {400, {}, {}};
                if (operation == "discover") return {502, {}, {}};
                // A gateway can fail after the owner has committed the change.
                auto account = state.value("accounts").toArray().first().toObject();
                account.insert("name", body.value("name"));
                state.insert("accounts", operation == "delete" ? QJsonArray{} : QJsonArray{account});
                state.insert("revision", ++peer.revision);
                if (!failRead) return {502, {}, {}};
            }
            return {200, QJsonDocument(state).toJson(QJsonDocument::Compact), {}};
        };
        DshTransport transport;
        AccountSettings page;
        page.setTransport(&transport);
        transport.login(peer.launch());
        QTRY_VERIFY(transport.authenticated());
        page.open();
        QTRY_VERIFY(!page.busy());
        QSignalSpy finished(&page, &AccountSettings::operationFinished);
        if (!operation.isEmpty()) {
            QCOMPARE(page.selectedId(), peer.id);
            if (operation == "delete") {
                page.beginDelete(peer.id, page.snapshotToken());
                page.confirmDelete();
            } else {
                page.beginEdit(peer.id, page.snapshotToken());
                if (operation == "discover") page.discoverCatalog(peer.endpoint());
                else page.save("Renamed", peer.endpoint(), peer.model, {});
            }
            QTRY_VERIFY(!page.busy());
        }
        const bool discovery = operation == "discover";
        const bool mutation = !operation.isEmpty() && !discovery;
        const auto status = page.statusText();
        QCOMPARE(status.contains("模型发现失败"), discovery);
        QCOMPARE(status.contains("未修改"), discovery);
        QCOMPARE(status.contains("读取账号列表失败"), failRead);
        QCOMPARE(status.contains("尚未确认"), mutation);
        QCOMPARE(page.available(), !failRead);
        QCOMPARE(finished.size(), int(mutation));
        if (mutation) QVERIFY(!finished.first().first().toBool());
        QCOMPARE(reads, mutation ? 2 : 1);
        const QStringList expectedPosts = operation.isEmpty() ? QStringList{} : QStringList{operation};
        QCOMPARE(posts, expectedPosts);
        if (discovery) {
            QCOMPARE(page.draftMode(), QStringLiteral("edit"));
            QVERIFY(!page.catalogReady());
        }
        page.reload();
        QTRY_VERIFY(page.available() && !page.busy());
        QCOMPARE(reads, mutation ? 3 : 2);
        QCOMPARE(posts, expectedPosts);
        if (operation == "delete") QVERIFY(page.accounts().isEmpty());
        else QCOMPARE(page.selectedAccount().value("name").toString(), operation == "edit" ? QStringLiteral("Renamed") : peer.name);
    }

    void oneModelRotationRequiresFreshRevision_data() {
        QTest::addColumn<bool>("freshReceipt");
        QTest::newRow("cached-old-post-and-identical-old-get") << false;
        QTest::newRow("fresh-revision-unit-control-not-native-proof") << true;
    }
    void oneModelRotationRequiresFreshRevision() {
        QFETCH(bool, freshReceipt);
        AccountReceiptPeer peer; peer.freshReceipt = freshReceipt;
        QVERIFY(peer.listen(QHostAddress::LocalHost));
        const auto before = peer.snapshot();
        DshTransport transport;
        AccountSettings page; page.setTransport(&transport);
        transport.login(peer.launchUrl()); QTRY_VERIFY(transport.authenticated());
        page.open(); QTRY_VERIFY(page.available() && !page.busy());
        QCOMPARE(page.activeId(), peer.id);
        page.beginEdit(peer.id, page.snapshotToken()); QCOMPARE(page.draftMode(), QStringLiteral("edit"));
        QSignalSpy finished(&page, &AccountSettings::operationFinished);
        page.save(peer.name, peer.endpoint(), peer.model, peer.replacement);
        QTRY_COMPARE(finished.size(), 1);
        QVERIFY(!page.busy()); QVERIFY(!peer.invalidRequest); QVERIFY(peer.receivedReplacement);
        QCOMPARE(peer.posts, 1); QVERIFY(peer.readsAfterPost >= 1);
        QCOMPARE(peer.postReceipt, peer.lastReadback);
        QCOMPARE(finished.first().first().toBool(), freshReceipt);
        QCOMPARE(page.statusText().contains(QStringLiteral("从宿主重新读取确认")), freshReceipt);
        QCOMPARE(page.activeId(), peer.id);
        auto after = peer.snapshot();
        if (freshReceipt) {
            QCOMPARE(after.value("revision").toInt(), before.value("revision").toInt() + 1);
            after.insert("revision", before.value("revision"));
        }
        QCOMPARE(after, before); // Every visible field is identical; only a fresh revision can confirm rotation.
    }
};
QTEST_GUILESS_MAIN(AccountReceiptFaultTest)
#include "tst_receipt_fault.moc"
