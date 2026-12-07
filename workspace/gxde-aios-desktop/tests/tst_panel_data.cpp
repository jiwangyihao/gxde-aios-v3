#include "extensions/ExtensionHost.h"
#include "net/DshTransport.h"
#include <QJsonArray>
#include <QJsonDocument>
#include <QPointer>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTest>
#include <QUrlQuery>
#include <QWebSocket>
#include <QWebSocketServer>

namespace {
class DataPeer : public QObject {
public:
    QTcpServer listener;
    QWebSocketServer websocket{QStringLiteral("panel-data-peer"), QWebSocketServer::NonSecureMode};
    QPointer<QWebSocket> socket;
    QList<QJsonObject> subscriptions;
    QStringList unsubscriptions;
    int views = 0, invokes = 0;
    bool automaticData = true;
    DataPeer()
    {
        connect(&listener, &QTcpServer::newConnection, this, [this] {
            while (auto *client = listener.nextPendingConnection()) {
                connect(client, &QTcpSocket::disconnected, client, &QObject::deleteLater);
                connect(client, &QTcpSocket::readyRead, this, [this, client] { http(client); });
            }
        });
        connect(&websocket, &QWebSocketServer::newConnection, this, [this] {
            socket = websocket.nextPendingConnection();
            connect(socket, &QWebSocket::disconnected, socket, &QObject::deleteLater);
            connect(socket, &QWebSocket::textMessageReceived, this, [this](const QString &text) {
                const auto frame = QJsonDocument::fromJson(text.toUtf8()).object();
                if (frame.value("t") == "hello") send({{"t", "welcome"}, {"v", 1}, {"conn", "owned"}, {"hb", 25}});
                else if (frame.value("t") == "sub") {
                    subscriptions.append(frame);
                    if (automaticData) data(frame.value("sub").toString(), frame.value("scope").toObject().value("sessionId").toString());
                } else if (frame.value("t") == "unsub") unsubscriptions.append(frame.value("sub").toString());
            });
        });
    }
    QUrl launch() const { return QUrl(QStringLiteral("http://127.0.0.1:%1/?token=unit-token").arg(listener.serverPort())); }
    void send(const QJsonObject &frame)
    {
        if (socket) socket->sendTextMessage(QString::fromUtf8(QJsonDocument(frame).toJson(QJsonDocument::Compact)));
    }
    void data(const QString &id, const QString &value)
    {
        send({{"t", "data"}, {"sub", id}, {"rev", "observed"}, {"data", QJsonObject{{"value", value}}}});
    }
    void http(QTcpSocket *client)
    {
        const auto bytes = client->peek(client->bytesAvailable());
        const auto split = bytes.indexOf("\r\n\r\n");
        if (split < 0) return;
        const auto head = bytes.left(split);
        if (head.toLower().contains("upgrade: websocket")) {
            client->disconnect(this);
            websocket.handleConnection(client);
            return;
        }
        qint64 length = 0;
        for (const auto &line : head.split('\n'))
            if (line.toLower().startsWith("content-length:")) length = line.mid(15).trimmed().toLongLong();
        if (bytes.size() < split + 4 + length) return;
        client->read(split + 4 + length);
        const QUrl url(QString::fromUtf8(head.left(head.indexOf("\r\n")).split(' ').value(1)));
        QJsonObject response;
        QByteArray status("200 OK"), headers;
        if (QUrlQuery(url).hasQueryItem("token")) {
            status = "303 Found";
            headers = "Set-Cookie: dsh-auth-unit=owned; Path=/; HttpOnly\r\nLocation: /\r\n";
        } else if (url.path() == "/dsh-go/v1/contributions") {
            response = {{"v", 1}, {"plugins", QJsonArray{QJsonObject{
                {"pkg", "owned-data"}, {"version", "1.0.0"}, {"native", true}, {"state", "ok"},
                {"contributes", QJsonObject{{"panels", QJsonArray{QJsonObject{
                    {"id", "detail"}, {"title", "Owned data"}, {"ready", true}, {"live", true},
                    {"placement", QJsonArray{"session.tab"}}}}}}}}}}};
        } else if (url.path() == "/dsh-go/v1/views/owned-data/detail") {
            ++views;
            response = {{"v", 1}, {"pkg", "owned-data"}, {"id", "detail"}, {"live", true}, {"rev", "view"},
                {"data", QJsonObject{{"value", "view"}}}, {"view", QJsonObject{{"type", "text"}, {"text", "Owned detail"}}}};
        } else {
            if (url.path() == "/dsh-go/v1/invoke") ++invokes;
            status = "404 Not Found";
        }
        const auto body = QJsonDocument(response).toJson(QJsonDocument::Compact);
        client->write("HTTP/1.1 " + status + "\r\nConnection: close\r\nContent-Type: application/json\r\n"
            + headers + "Content-Length: " + QByteArray::number(body.size()) + "\r\n\r\n" + body);
        client->disconnectFromHost();
    }
};
}

class PanelDataTest : public QObject {
    Q_OBJECT
private slots:
    void passiveObserverDoesNotTakeOverTheVisiblePanel()
    {
        DataPeer peer;
        QVERIFY(peer.listener.listen(QHostAddress::LocalHost));
        QTemporaryDir home;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, home.filePath("settings.ini"));
        transport.login(peer.launch());
        QTRY_VERIFY_WITH_TIMEOUT(!host.plugins().isEmpty(), 1000);
        const auto observer = host.watchPanelData("owned-data", "detail", "a");
        QVERIFY(!observer.isEmpty() && host.panelData(observer).isEmpty());
        QCOMPARE(peer.views, 0); // Observing does not opt in to a plugin.
        host.setPluginEnabled("owned-data", true);
        QTRY_COMPARE_WITH_TIMEOUT(host.panelData(observer).value("value").toString(), "a", 1000);
        QVERIFY(!host.panelVisible());
        QCOMPARE(peer.invokes, 0);
        host.activateContribution("owned-data", "panels", "detail", "b");
        QTRY_COMPARE_WITH_TIMEOUT(host.panel().value("data").toMap().value("value").toString(), "b", 1000);
        const auto viewToken = host.panel().value("viewToken");
        const auto key = peer.subscriptions.first().value("sub").toString();
        peer.data(key, "observer-only");
        QTRY_COMPARE_WITH_TIMEOUT(host.panelData(observer).value("value").toString(), "observer-only", 1000);
        QCOMPARE(host.panel().value("sessionId").toString(), "b");
        QCOMPARE(host.panel().value("data").toMap().value("value").toString(), "b");
        QCOMPARE(host.panel().value("viewToken"), viewToken);
        QCOMPARE(peer.invokes, 0);
        host.unwatchPanelData(observer);
        QVERIFY(host.panelData(observer).isEmpty() && host.panelVisible());
    }
    void retiredAndReboundObserversRejectOldWireFrames()
    {
        DataPeer peer;
        peer.automaticData = false;
        QVERIFY(peer.listener.listen(QHostAddress::LocalHost));
        QTemporaryDir home;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, home.filePath("settings.ini"));
        transport.login(peer.launch());
        QTRY_VERIFY_WITH_TIMEOUT(!host.plugins().isEmpty(), 1000);
        host.setPluginEnabled("owned-data", true);
        const auto first = host.watchPanelData("owned-data", "detail", "a");
        QTRY_COMPARE_WITH_TIMEOUT(peer.subscriptions.size(), 1, 1000);
        const auto oldKey = peer.subscriptions[0].value("sub").toString();
        QVERIFY(host.panelData(first).isEmpty()); // A view response is not a live baseline.
        host.unwatchPanelData(first);
        const auto current = host.watchPanelData("owned-data", "detail", "b");
        QTRY_COMPARE_WITH_TIMEOUT(peer.subscriptions.size(), 2, 1000);
        const auto currentKey = peer.subscriptions[1].value("sub").toString();
        QVERIFY(currentKey != oldKey);
        peer.data(oldKey, "late-a");
        peer.data(currentKey, "fresh-b");
        QTRY_COMPARE_WITH_TIMEOUT(host.panelData(current).value("value").toString(), "fresh-b", 1000);
        QVERIFY(host.panelData(first).isEmpty());
        peer.send({{"t", "stale"}, {"sub", currentKey}});
        QTRY_COMPARE_WITH_TIMEOUT(peer.subscriptions.size(), 3, 1000);
        const auto rebound = peer.subscriptions[2].value("sub").toString();
        QVERIFY(rebound != currentKey && host.panelData(current).isEmpty());
        peer.data(currentKey, "late-before-refresh");
        peer.data(rebound, "fresh-after-refresh");
        QTRY_COMPARE_WITH_TIMEOUT(host.panelData(current).value("value").toString(), "fresh-after-refresh", 1000);
        transport.logout();
        QVERIFY(host.panelData(current).isEmpty());
        QCOMPARE(peer.invokes, 0);
    }
};
QTEST_GUILESS_MAIN(PanelDataTest)
#include "tst_panel_data.moc"
