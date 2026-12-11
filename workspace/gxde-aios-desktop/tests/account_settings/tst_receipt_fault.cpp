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
