#pragma once
#include <QHash>
#include <QHostAddress>
#include <QTcpServer>
#include <QTcpSocket>
#include <QUrl>
#include <functional>

// In-process peer for testing HTTP transport boundaries, not a product backend.
struct HttpMessage {
    QByteArray method, target, body;
    QHash<QByteArray, QByteArray> headers;
    quint16 peerPort = 0;
};
struct HttpAnswer {
    int status = 200;
    QByteArray body, headers;
    bool closeWithoutResponse = false;
    bool keepAlive = false;
};
class HttpPeer : public QTcpServer {
public:
    std::function<HttpAnswer(const HttpMessage &)> handler;
    QList<HttpMessage> requests;
    HttpPeer() {
        connect(this, &QTcpServer::newConnection, this, [this] {
            while (auto *socket = nextPendingConnection()) {
                connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
                connect(socket, &QTcpSocket::readyRead, socket, [this, socket, buffer = QByteArray{}]() mutable {
                    buffer += socket->readAll();
                    const auto split = buffer.indexOf("\r\n\r\n");
                    if (split < 0) return;
                    const auto lines = buffer.left(split).split('\n');
                    const auto start = lines.front().split(' ');
                    HttpMessage req{start.value(0),start.value(1),{}, {},socket->peerPort()};
                    for (const auto &line : lines.sliced(1)) {
                        const auto colon = line.indexOf(':');
                        if (colon > 0) req.headers.insert(line.left(colon).trimmed().toLower(), line.sliced(colon+1).trimmed());
                    }
                    req.body = buffer.sliced(split+4);
                    if (req.body.size() < req.headers.value("content-length").toLongLong()) return;
                    requests << req;
                    const auto ans = handler(req);
                    if (!ans.closeWithoutResponse) {
                        const QByteArray connection = ans.keepAlive ? "keep-alive" : "close";
                        socket->write("HTTP/1.1 " + QByteArray::number(ans.status) + " Reply\r\nConnection: " + connection + "\r\nContent-Type: application/json\r\n" + ans.headers +
                                      "Content-Length: " + QByteArray::number(ans.body.size()) + "\r\n\r\n" + ans.body);
                        if (ans.keepAlive) {
                            buffer.clear();
                            return;
                        }
                    }
                    socket->disconnectFromHost();
                });
            }
        });
    }
    QUrl launch() const { return QUrl(QStringLiteral("http://127.0.0.1:%1/?token=unit-token").arg(serverPort())); }
    static HttpAnswer login() { return {303, {}, "Location: ./\r\nSet-Cookie: dsh-auth-unit=v1.test; Path=/; HttpOnly\r\n"}; }
};
