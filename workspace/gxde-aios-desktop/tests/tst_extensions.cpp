#include <QtTest>
#include <QBuffer>
#include <QDir>
#include <QFile>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QPointer>
#include <QSignalSpy>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QUrlQuery>

#include "extensions/ExtensionHost.h"
#include "extensions/KitDocument.h"
#include "extensions/MascotPacks.h"
#include "net/DshTransport.h"
#include "MascotVectors.h"

namespace {
QJsonObject bound(const QString &path) { return {{"$", path}}; }
QJsonObject actionItem(const QString &id, const QJsonArray &effects = {})
{
    QJsonObject result{{"id", id}, {"label", id}, {"ready", true}};
    if (!effects.isEmpty()) result.insert("effect", effects);
    return result;
}
QJsonObject catalog()
{
    return {{"v", 1}, {"plugins", QJsonArray{QJsonObject{
        {"pkg", "@owned/test"}, {"version", "1.0.0"}, {"title", "Owned test extension"}, {"state", "ok"}, {"native", true},
        {"wants", QJsonArray{}}, {"issues", QJsonArray{}},
        {"contributes", QJsonObject{
            {"composer.actions", QJsonArray{actionItem("insert", QJsonArray{QJsonObject{{"type", "insert"}, {"text", "Draft only"}}})}},
            {"message.actions", QJsonArray{actionItem("message")}}, {"composer.tools", QJsonArray{actionItem("tool")}},
            {"session.actions", QJsonArray{actionItem("session")}},
            {"composer.strip", QJsonArray{QJsonObject{{"id", "status"}, {"ready", true}, {"text", "Status"}, {"panel", "detail"}, {"tappable", true}}}},
            {"panels", QJsonArray{QJsonObject{{"id", "detail"}, {"title", "Details"}, {"ready", true}, {"live", false},
                {"placement", QJsonArray{"session.tab", "features", "plugin", "chat.panel"}}}}}
        }}
    }}}};
}
QJsonObject viewResponse()
{
    const QJsonObject metric{{"type","metric"},{"label","Count"},{"value",bound("data.count")}};
    const QJsonObject action{{"id","pick"},{"args",QJsonObject{{"token",bound("data.token")}}}};
    const QJsonObject button{{"label","Use"},{"action",action}};
    const QJsonObject actions{{"type","actions"},{"items",QJsonArray{button}}};
    const QJsonObject view{{"type","stack"},{"children",QJsonArray{metric,actions}}};
    return {{"v",1},{"pkg","@owned/test"},{"id","detail"},{"live",false},{"rev","one"},
            {"data",QJsonObject{{"count",3},{"token","chosen"}}},{"view",view}};
}
QByteArray ownedRaster(QRgb color)
{
    QImage image(4, 4, QImage::Format_RGB32);
    image.fill(color); // Original test geometry only; no third-party art.
    QByteArray bytes;
    QBuffer buffer(&bytes);
    buffer.open(QIODevice::WriteOnly);
    image.save(&buffer, "PNG");
    return bytes;
}
bool writeBytes(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size();
}
QJsonObject asset(const QString &path, const QString &author, const QString &license)
{
    return {{"path", path}, {"author", author}, {"source", "https://example.invalid/owned-test-geometry"},
            {"license", license}, {"licenseUrl", "https://example.invalid/license/" + license}, {"changes", "Original four-pixel square fixture"}, {"copyright", "Copyright test authors"}};
}
bool makePack(const QString &root, const QString &id = QStringLiteral("owned"))
{
    const auto directory = root + "/owned";
    if (!QDir().mkpath(directory)) return false;
    const QJsonObject manifest{{"version", 2}, {"id", id}, {"name", "Owned squares"},
        {"assets", QJsonObject{{"light", asset("light.png", "Light author", "CC0-1.0")}, {"dark", asset("dark.png", "Dark author", "MIT")}}}};
    return writeBytes(directory + "/light.png", ownedRaster(qRgb(255, 0, 0))) &&
           writeBytes(directory + "/dark.png", ownedRaster(qRgb(0, 0, 255))) &&
           writeBytes(directory + "/mascot.json", QJsonDocument(manifest).toJson());
}
// Offline HTTP peer exercises the actual public bridge wire, never production fixtures.
class BridgePeer : public QTcpServer {
public:
    QList<QJsonObject> invocations;
    QList<QUrl> requests;
    QList<QByteArray> methods;
    QList<QByteArray> cookies;
    QList<QPointer<QTcpSocket>> pendingViews, pendingInvocations;
    bool holdViews = false, holdInvocations = false, loseNextInvocationAck = false;
    const QByteArray invocationResponse = QJsonDocument(QJsonObject{{"v", 1}, {"effects", QJsonArray{QJsonObject{{"type", "insert"}, {"text", "Invoked draft"}}}}, {"issues", QJsonArray{}}}).toJson(QJsonDocument::Compact);

    int requestCount(const QByteArray &method, const QString &path) const
    {
        int count = 0;
        for (qsizetype i = 0; i < requests.size(); ++i)
            if (methods[i] == method && requests[i].path() == path) ++count;
        return count;
    }
    static void reply(QTcpSocket *socket, const QByteArray &body, const QByteArray &status = "200 OK", const QByteArray &headers = {})
    {
        socket->write("HTTP/1.1 " + status + "\r\n" + headers + "Content-Type: application/json\r\nConnection: close\r\nContent-Length: " + QByteArray::number(body.size()) + "\r\n\r\n" + body);
        socket->disconnectFromHost();
    }
    void finishView(const QJsonObject &document = viewResponse(), bool succeeded = true)
    {
        const auto socket = pendingViews.takeFirst();
        if (!socket || socket->state() != QAbstractSocket::ConnectedState) return;
        if (succeeded) reply(socket, QJsonDocument(document).toJson(QJsonDocument::Compact));
        else reply(socket, "{\"error\":{\"code\":\"unavailable\",\"message\":\"Panel reload failed\"}}", "503 Service Unavailable");
    }
    void finishInvocation()
    {
        const auto socket = pendingInvocations.takeFirst();
        if (socket && socket->state() == QAbstractSocket::ConnectedState) reply(socket, invocationResponse);
    }
    BridgePeer()
    {
        connect(this, &QTcpServer::newConnection, this, [this] {
            while (auto *socket = nextPendingConnection()) {
                connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
                connect(socket, &QTcpSocket::readyRead, this, [this, socket] {
                    auto bytes = socket->property("requestBytes").toByteArray() + socket->readAll();
                    socket->setProperty("requestBytes", bytes);
                    if (socket->property("answered").toBool()) return;
                    const auto headEnd = bytes.indexOf("\r\n\r\n");
                    if (headEnd < 0) return;
                    const auto lines = bytes.left(headEnd).split('\n');
                    int length = 0;
                    QByteArray cookie;
                    for (const auto &line : lines) {
                        if (line.toLower().startsWith("content-length:")) length = line.mid(line.indexOf(':') + 1).trimmed().toInt();
                        if (line.toLower().startsWith("cookie:")) cookie = line.mid(line.indexOf(':') + 1).trimmed();
                    }
                    if (bytes.size() - headEnd - 4 < length) return;
                    socket->setProperty("answered", true);
                    const QUrl url = QUrl::fromEncoded(lines.first().split(' ').at(1));
                    requests.append(url);
                    methods.append(lines.first().split(' ').first());
                    cookies.append(cookie);
                    QByteArray response, status("200 OK"), headers;
                    if (QUrlQuery(url).hasQueryItem("token")) {
                        status = "302 Found";
                        headers = "Set-Cookie: dsh-auth-offline=yes; Path=/; HttpOnly\r\nLocation: /\r\n";
                    } else if (url.path() == "/dsh-go/v1/contributions") {
                        auto result = catalog();
                        auto plugins = result.value("plugins").toArray();
                        auto plugin = plugins[0].toObject();
                        auto contributions = plugin.value("contributes").toObject();
                        auto panels = contributions.value("panels").toArray();
                        auto panel = panels[0].toObject();
                        panel.insert("placement", QJsonArray{"plugin"});
                        panels[0] = panel;
                        contributions.insert("panels", panels);
                        plugin.insert("contributes", contributions);
                        plugins[0] = plugin;
                        result.insert("plugins", plugins);
                        response = QJsonDocument(result).toJson(QJsonDocument::Compact);
                    } else if (url.path() == "/dsh-go/v1/views/@owned/test/detail") {
                        if (holdViews) { pendingViews.append(socket); return; }
                        response = QJsonDocument(viewResponse()).toJson(QJsonDocument::Compact);
                    } else if (url.path() == "/dsh-go/v1/invoke") {
                        invocations.append(QJsonDocument::fromJson(bytes.mid(headEnd + 4, length)).object());
                        if (holdInvocations) { pendingInvocations.append(socket); return; }
                        if (loseNextInvocationAck) {
                            loseNextInvocationAck = false;
                            // The peer consumed the action, but its acknowledgment never finished.
                            socket->write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: 64\r\n\r\n{\"v\":");
                            socket->disconnectFromHost();
                            return;
                        }
                        response = invocationResponse;
                    } else {
                        status = "404 Not Found";
                        response = "{\"error\":{\"code\":\"not-found\",\"message\":\"Not used by this offline peer\"}}";
                    }
                    reply(socket, response, status, headers);
                });
            }
        });
    }
};
}

class ExtensionsTest : public QObject {
    Q_OBJECT
private slots:
    void bindingUsesOnlyJsonData()
    {
        const QJsonObject data{{"rows", QJsonArray{QJsonObject{{"name", "safe"}}}}, {"length", 7}, {"__proto__", QJsonObject{{"secret", "bad"}}}};
        QCOMPARE(KitDocument::binding("data.rows[0].name", data).toString(), "safe");
        QCOMPARE(KitDocument::binding("data.rows.0.name", data).toString(), "safe");
        QCOMPARE(KitDocument::binding("data.length", data).toInt(), 7);
        QVERIFY(KitDocument::binding("data.rows.length", data).isNull());
        QVERIFY(KitDocument::binding("data.rows[-1]", data).isNull());
        QVERIFY(KitDocument::binding("data.__proto__.secret", data).isNull());
        QVERIFY(KitDocument::binding("data.rows[0];Qt.quit()", data).isNull());
        const auto rendered = KitDocument::render({{"type", "text"}, {"text", bound("data.rows[0].name")}}, data);
        QCOMPARE(rendered.value("root").toMap().value("text").toString(), "safe");
        const auto missing = KitDocument::render({{"type", "text"}, {"text", bound("data.unknown")}}, data);
        QCOMPARE(missing.value("root").toMap().value("text").toString(), QString::fromUtf8("—"));
    }
    void chartBindingsKeepGapsAndPercentagePoints()
    {
        const QJsonObject view{{"type", "chart"}, {"categories", bound("data.days")}, {"series", QJsonArray{
            QJsonObject{{"values", bound("data.first")}},
            QJsonObject{{"name", bound("data.absent")}, {"values", QJsonArray{bound("data.absent"), 0}}}
        }}, {"unit", bound("data.unit")}};
        const QString prefix(210, 'X');
        const QJsonObject data{{"days", QJsonArray{prefix + "A", prefix + "B", "C", "D", "E", "F", "G"}},
                               {"first", QJsonArray{" -1,024.5 ", "2_500", "38 %", QJsonValue::Null, false, "1e999", "0", 9000}}};
        const auto node = KitDocument::render(view, data).value("root").toMap();
        QCOMPARE(node.value("categories").toList().mid(0, 2), (QVariantList{prefix + "A", prefix + "B"}));
        const auto series = node.value("series").toList();
        QCOMPARE(series.size(), 2);
        QCOMPARE(series.at(0).toMap().value("values").toList(), (QVariantList{-1024.5, 2500., 38., {}, {}, {}, 0.}));
        const auto second = series.at(1).toMap();
        QCOMPARE(second.value("values").toList(), (QVariantList{{}, 0., {}, {}, {}, {}, {}}));
        QVERIFY(second.value("name").toString().isEmpty());
        QVERIFY(!node.contains("unit"));
        const auto cleared = KitDocument::mergePatch(data, QJsonObject{{"days", QJsonArray{"new"}}, {"first", QJsonValue::Null}});
        const auto changed = KitDocument::render(view, cleared).value("root").toMap();
        QCOMPARE(changed.value("categories").toList(), (QVariantList{"new"}));
        QCOMPARE(changed.value("series").toList().first().toMap().value("values").toList(), (QVariantList{QVariant()}));
    }
    void boundedRenderingAndActions()
    {
        auto response = viewResponse();
        auto rendered = KitDocument::render(response.value("view").toObject(), response.value("data"));
        const auto children = rendered.value("root").toMap().value("children").toList();
        QCOMPARE(children[0].toMap().value("value").toString(), "3");
        const auto action = children[1].toMap().value("items").toList()[0].toMap().value("action").toMap();
        QCOMPARE(action.value("id").toString(), "pick");
        QCOMPARE(action.value("args").toMap().value("token").toString(), "chosen");
        QVERIFY(KitDocument::action(QJsonObject{{"id", "pick"}, {"args", QJsonObject{{"large", QString(1100, 'x')}}}}).isEmpty());
        QVERIFY(KitDocument::action("Qt.quit()").isEmpty());
        rendered = KitDocument::render({{"type", "WebEngineView"}, {"url", "file:///etc/passwd"}}, {});
        QCOMPARE(rendered.value("root").toMap().value("type").toString(), "unsupported");
        QVERIFY(!rendered.value("issues").toStringList().isEmpty());
        // A malformed schema version must not fall back to v1 and expose an action.
        for (const auto &version : QJsonArray{"1", 1.5, true, QJsonValue::Null}) {
            auto view = response.value("view").toObject();
            view.insert("v", version);
            const auto unsupported = KitDocument::render(view, response.value("data"));
            QCOMPARE(unsupported.value("root").toMap().value("type").toString(), "unsupported");
            QVERIFY(!unsupported.value("issues").toStringList().isEmpty());
        }
        rendered = KitDocument::render({{"type", "text"}, {"text", "Read me"}, {"role", "approval"}}, {});
        QCOMPARE(rendered.value("root").toMap().value("type").toString(), "unsupported");
        rendered = KitDocument::render({{"type", "text"}, {"text", "<img src='file:///etc/passwd'>"}, {"style", QJsonObject{{"width", 100000}, {"opacity", 0}}}}, {});
        const auto node = rendered.value("root").toMap();
        QCOMPARE(node.value("text").toString(), "<img src='file:///etc/passwd'>");
        QVERIFY(!node.contains("style"));
        QVERIFY(!node.contains("width"));
        QVERIFY(!rendered.value("issues").toStringList().isEmpty());
        rendered = KitDocument::render({{"type", "text"}, {"text", QJsonObject{{"=", "Qt.quit()"}}}}, {});
        QVERIFY(!rendered.value("issues").toStringList().isEmpty());
        QJsonArray rows;
        for (int i = 0; i < 60; ++i) rows.append(QJsonObject{{"title", QString::number(i)}});
        rendered = KitDocument::render({{"type", "list"}, {"items", rows}}, {});
        QCOMPARE(rendered.value("root").toMap().value("items").toList().size(), 50);
        QVERIFY(rendered.value("issues").toStringList().join('\n').contains("Truncated"));
    }
    void tableKeepsColumnIdentityAndCellValues()
    {
        const QString prefix(216, 'L');
        const auto first = prefix + "A", second = prefix + "B";
        const QJsonObject view{{"type", "table"}, {"columns", bound("data.headings")}, {"rows", bound("data.lines")}};
        const QJsonObject data{{"headings", QJsonArray{first, QJsonObject{{"label", second}, {"align", "end"}}, "note"}},
                               {"lines", QJsonArray{QJsonArray{0, false, first}, QJsonArray{QJsonValue::Null, "", second},
                                                   QJsonArray{QStringLiteral("—")}, QJsonArray{"kept", "only", "these", "surplus"}}}};
        const auto result = KitDocument::render(view, data);
        QVERIFY(result.value("issues").toStringList().isEmpty());
        const auto node = result.value("root").toMap();
        const auto columns = node.value("columns").toList(), rows = node.value("rows").toList();
        QCOMPARE(columns.size(), 3);
        QCOMPARE(columns.at(0).toMap().value("label").toString(), first);
        QCOMPARE(columns.at(1).toMap().value("label").toString(), second);
        QCOMPARE(columns.at(1).toMap().value("align").toString(), "end");
        QCOMPARE(rows.at(0).toList(), (QVariantList{"0", "false", first}));
        QCOMPARE(rows.at(1).toList(), (QVariantList{QVariant(), QStringLiteral(""), second}));
        QCOMPARE(rows.at(2).toList(), (QVariantList{QStringLiteral("—"), {}, {}}));
        QCOMPARE(rows.at(3).toList(), (QVariantList{"kept", "only", "these"}));
        const auto next = KitDocument::mergePatch(data, QJsonObject{{"lines", QJsonArray{QJsonArray{second}}}});
        QCOMPARE(KitDocument::render(view, next).value("root").toMap().value("rows").toList(),
                 (QVariantList{QVariant(QVariantList{second, {}, {}})}));
    }
    void realSurfacePlacement()
    {
        QCOMPARE(KitDocument::desktopSlots("session.actions", {}), QStringList{"topbar"});
        QCOMPARE(KitDocument::desktopSlots("message.actions", {}), QStringList{"message-footer"});
        for (const auto &surface : {"composer.actions", "composer.strip", "composer.tools"}) QCOMPARE(KitDocument::desktopSlots(surface, {}), QStringList{"composer"});
        QCOMPARE(KitDocument::desktopSlots("panels", {{"placement", QJsonArray{"session.tab"}}}), QStringList{"sidebar"});
        QCOMPARE(KitDocument::desktopSlots("panels", {{"placement", QJsonArray{"features", "plugin"}}}), QStringList{"settings"});
        QCOMPARE(KitDocument::desktopSlots("panels", {{"placement", QJsonArray{"chat.panel"}}}), QStringList{"floating-panel"});
        QVERIFY(KitDocument::desktopSlots("topbar", {}).isEmpty());
        QCOMPARE(KitDocument::desktopSlots("turn.note", {}), QStringList{"message-footer"});
        QVERIFY(KitDocument::desktopSlots("panels", {{"placement", QJsonArray{"unknown"}}}).isEmpty());
    }
    void frozenUiProjection_data()
    {
        QTest::addColumn<QJsonObject>("response");
        QTest::addColumn<QStringList>("expected");
        const QDir root(QString::fromUtf8(GXDE_CONTRACTS_DIR) + "/ui");
        QFile vectors(root.filePath("projection-cases.json"));
        QVERIFY2(vectors.open(QIODevice::ReadOnly), qPrintable(vectors.errorString()));
        const auto cases = QJsonDocument::fromJson(vectors.readAll()).object().value("cases").toArray();
        QVERIFY(!cases.isEmpty());
        for (const auto &value : cases) {
            const auto test = value.toObject();
            auto response = test.value("input").toObject();
            if (test.contains("fixture")) {
                const auto fixtureName = test.value("fixture").toString();
                const auto liveOverride = qEnvironmentVariable("GXDE_TEST_LIVE_CONTRIBUTIONS");
                QFile fixture(fixtureName == "live-contributions.json" && !liveOverride.isEmpty() ? liveOverride : root.filePath(fixtureName));
                QVERIFY2(fixture.open(QIODevice::ReadOnly), qPrintable(fixture.errorString()));
                response = QJsonDocument::fromJson(fixture.readAll()).object();
            }
            QVERIFY(!response.isEmpty());
            QStringList expected;
            for (const auto &entry : test.value("expected").toArray()) {
                const auto e = entry.toObject();
                // A note's text comes from a scoped live feed, never an actionable catalog entry.
                if (e.value("surface").toString() == "turn.note") continue;
                expected.append(QStringList{e.value("slot").toString(), e.value("surface").toString(), e.value("pkg").toString(), e.value("id").toString()}.join(QChar(0x1f)));
            }
            expected.sort();
            QTest::newRow(test.value("id").toString().toUtf8().constData()) << response << expected;
        }
    }
    void frozenUiProjection()
    {
        QFETCH(QJsonObject, response);
        QFETCH(QStringList, expected);
        QTemporaryDir directory;
        ExtensionHost host(nullptr, nullptr, directory.filePath("preferences.ini"));
        QVERIFY(host.ingestContributions(response));
        for (const auto &value : response.value("plugins").toArray()) {
            const auto plugin = value.toObject();
            if (plugin.value("native").toBool() && plugin.value("state").toString() == "ok") host.setPluginEnabled(plugin.value("pkg").toString(), true);
        }
        QStringList actual;
        for (const auto &slot : host.slotNames()) {
            for (const auto &value : host.entriesForSlot(slot, "fixture-session", "fixture-message")) {
                const auto entry = value.toMap();
                QVERIFY(entry.value("surface").toString() != "turn.note");
                actual.append(QStringList{slot, entry.value("surface").toString(), entry.value("pkg").toString(), entry.value("id").toString()}.join(QChar(0x1f)));
            }
        }
        actual.sort();
        QCOMPARE(actual, expected);
        QCOMPARE(QSet<QString>(actual.begin(), actual.end()).size(), actual.size());
        QSignalSpy external(&host, &ExtensionHost::openExternalRequested);
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        for (const auto &value : response.value("plugins").toArray()) {
            const auto plugin = value.toObject();
            for (const auto &note : plugin.value("contributes").toObject().value("turn.note").toArray()) {
                host.activateContribution(plugin.value("pkg").toString(), "turn.note", note.toObject().value("id").toString(), "fixture-session", "fixture-message");
                QVERIFY(host.lastError().contains("read-only"));
                QVERIFY(!host.panelVisible());
            }
        }
        QCOMPARE(external.count(), 0);
        QCOMPARE(inserts.count(), 0);
    }
    void frozenMascotConformance() { verifyMascotVectors(); }
    void effectAllowlistAndUserActivation()
    {
        QStringList issues;
        const auto allowed = KitDocument::allowedEffects(QJsonArray{
            QJsonObject{{"type", "exec"}, {"command", "sh -c bad"}},
            QJsonObject{{"type", "link"}, {"url", "file:///etc/passwd"}},
            QJsonObject{{"type", "link"}, {"url", "https://user:secret@example.invalid/"}},
            QJsonObject{{"type", "insert"}, {"text", "draft"}}}, &issues);
        QCOMPARE(allowed.size(), 1);
        QCOMPARE(allowed[0].toObject().value("type").toString(), "insert");
        QCOMPARE(issues.size(), 3);
        issues.clear();
        QVERIFY(KitDocument::allowedEffects(QJsonArray{QJsonObject{{"type", "link"}, {"url", "https://example.invalid/"}}}, &issues, true).isEmpty());
        QTemporaryDir directory;
        ExtensionHost host(nullptr, nullptr, directory.filePath("prefs.ini"));
        QVERIFY(host.ingestContributions(catalog()));
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        QVERIFY(host.entriesForSlot("composer", "session").isEmpty());
        host.activateContribution("@owned/test", "composer.actions", "insert", "session");
        QCOMPARE(inserts.count(), 0);
        host.setPluginEnabled("@owned/test", true);
        for (const auto &slot : {"topbar", "sidebar", "composer", "message-footer", "settings", "floating-panel"}) QVERIFY(!host.entriesForSlot(slot, "session", "message").isEmpty());
        host.activateContribution("@owned/test", "composer.actions", "insert", "session");
        QCOMPARE(inserts.count(), 1);
        QCOMPARE(inserts.at(0).at(0).toString(), "session");
        QCOMPARE(inserts.at(0).at(1).toString(), "Draft only");
        host.setPluginEnabled("@owned/test", false);
        host.activateContribution("@owned/test", "composer.actions", "insert", "session");
        QCOMPARE(inserts.count(), 1);
        QVERIFY(host.entriesForSlot("composer", "session").isEmpty());
    }
    void sessionOnlyPanelRequiresScopedActivation()
    {
        auto declaration = catalog().value("plugins").toArray().first().toObject();
        auto entries = declaration.value("contributes").toObject();
        auto detail = entries.value("panels").toArray().first().toObject();
        detail.insert("placement", QJsonArray{"session.tab"});
        entries.insert("panels", QJsonArray{detail});
        entries.insert("micro", QJsonArray{QJsonObject{{"id", "browser-only"}}});
        declaration.insert("contributes", entries);
        QTemporaryDir dir;
        ExtensionHost host(nullptr, nullptr, dir.filePath("prefs.ini"));
        QVERIFY(host.ingestContributions({{"v", 1}, {"plugins", QJsonArray{declaration}}}));
        host.setPluginEnabled("@owned/test", true);
        const auto withoutSession = host.entriesForSlot("sidebar");
        QCOMPARE(withoutSession.size(), 1);
        QVERIFY(!withoutSession.first().toMap().value("available").toBool());
        QVERIFY(!withoutSession.first().toMap().value("reason").toString().isEmpty());
        host.activateContribution("@owned/test", "panels", "detail");
        QVERIFY(!host.panelVisible());
        const auto withSession = host.entriesForSlot("sidebar", "session-a");
        QCOMPARE(withSession.size(), 1);
        QVERIFY(withSession.first().toMap().value("available").toBool());
        QVERIFY(host.plugins().first().toMap().value("unsupportedSurfaces").toString().contains("micro"));
        QSignalSpy external(&host, &ExtensionHost::openExternalRequested);
        host.activateContribution("@owned/test", "micro", "browser-only", "session-a");
        QVERIFY(!host.panelVisible());
        QCOMPARE(external.count(), 0);
    }
    void authenticatedHttpViewAndInvoke()
    {
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        const auto settingsPanels = host.entriesForSlot("settings", "session-1", "message-1");
        QCOMPARE(settingsPanels.size(), 1);
        QCOMPARE(settingsPanels[0].toMap().value("id").toString(), "detail");
        QVERIFY(host.entriesForSlot("sidebar", "session-1", "message-1").isEmpty());
        host.activateContribution("@owned/test", "plugin", "detail", "session-1", "message-1");
        QVERIFY(!host.panelVisible());
        QVERIFY(peer.invocations.isEmpty());
        host.activateContribution("@owned/test", "panels", "detail", "session-1", "message-1");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto confirmed = host.panel().value("rendered");
        const auto initialToken = host.panel().value("viewToken").toString();
        QVERIFY(!initialToken.isEmpty());
        host.refreshPanel();
        QVERIFY(host.panelBusy());
        QCOMPARE(host.panel().value("rendered"), confirmed);
        host.invokePanel(initialToken, "pick", {{"token", "chosen"}});
        QTRY_VERIFY_WITH_TIMEOUT(!host.panelBusy(), 1000);
        QVERIFY(peer.invocations.isEmpty());
        const auto viewToken = host.panel().value("viewToken").toString();
        QVERIFY(!viewToken.isEmpty());
        QVERIFY(viewToken != initialToken);
        const auto children = host.panel().value("rendered").toMap().value("children").toList();
        QCOMPARE(children[0].toMap().value("value").toString(), "3");
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        host.invokePanel(viewToken, "pick", {{"token", "forged"}});
        QVERIFY(peer.invocations.isEmpty());
        QVERIFY(host.lastError().contains("not declared"));
        host.invokePanel(viewToken, "pick", {{"token", "chosen"}});
        QTRY_COMPARE_WITH_TIMEOUT(inserts.count(), 1, 1000);
        QCOMPARE(peer.invocations.size(), 1);
        const auto invocation = peer.invocations.first();
        QCOMPARE(invocation.value("v").toInt(), 1);
        QCOMPARE(invocation.value("pkg").toString(), "@owned/test");
        QCOMPARE(invocation.value("surface").toString(), "panel");
        QCOMPARE(invocation.value("id").toString(), "detail");
        QCOMPARE(invocation.value("action").toString(), "pick");
        QCOMPARE(invocation.value("value").toObject().value("token").toString(), "chosen");
        QCOMPARE(invocation.value("scope").toObject().value("sessionId").toString(), "session-1");
        QCOMPARE(invocation.value("scope").toObject().value("messageId").toString(), "message-1");
        QVERIFY(!invocation.contains("context"));
        QCOMPARE(inserts.first()[1].toString(), "Invoked draft");
        bool sawView = false, sawContributions = false;
        for (int i = 0; i < peer.requests.size(); ++i) {
            const auto &url = peer.requests[i];
            if (url.path().startsWith("/dsh-go/")) QCOMPARE(peer.cookies[i], QByteArray("dsh-auth-offline=yes"));
            if (url.path() == "/dsh-go/v1/contributions" || url.path() == "/dsh-go/v1/views/@owned/test/detail") {
                const auto capabilities = QUrlQuery(url).queryItemValue("surfaces").split(',');
                QVERIFY(capabilities.contains("plugin"));
                QVERIFY(capabilities.contains("panels"));
                QVERIFY(!capabilities.contains("settings"));
                QVERIFY(capabilities.contains("turn.note"));
                if (url.path() == "/dsh-go/v1/contributions") sawContributions = true;
            }
            if (url.path() == "/dsh-go/v1/views/@owned/test/detail") {
                sawView = true;
                QCOMPARE(QUrlQuery(url).queryItemValue("sessionId"), "session-1");
                QVERIFY(QUrlQuery(url).queryItemValue("components").contains("metric"));
                QVERIFY(!QUrlQuery(url).queryItemValue("components").contains("WebEngine"));
            }
        }
        QVERIFY(sawView);
        QVERIFY(sawContributions);
        // A failed reload must not leave previously rendered values visible as current.
        peer.close();
        host.refreshPanel();
        QTRY_VERIFY_WITH_TIMEOUT(!host.panelBusy() && !host.panel().value("error").toString().isEmpty(), 2000);
        QVERIFY(!host.panel().contains("rendered"));
        host.invokePanel(viewToken, "pick", {{"token", "chosen"}});
        QCOMPARE(peer.invocations.size(), 1);
        transport.logout();
        QVERIFY(host.plugins().isEmpty());
        QVERIFY(!host.panelVisible());
    }
    void panelTokenCannotRetargetAnotherSession()
    {
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        host.activateContribution("@owned/test", "panels", "detail", "session-a", "message-a");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto oldToken = host.panel().value("viewToken").toString();
        const auto oldDocument = host.panel().value("rendered");
        QVERIFY(!oldToken.isEmpty());

        host.activateContribution("@owned/test", "panels", "detail", "session-b", "message-b");
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto currentToken = host.panel().value("viewToken").toString();
        QVERIFY(!currentToken.isEmpty());
        QVERIFY(currentToken != oldToken);
        QCOMPARE(host.panel().value("rendered"), oldDocument);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        host.invokePanel(QString(), "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));

        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        host.invokePanel(currentToken, "pick", {{"token", "chosen"}});
        QTRY_COMPARE_WITH_TIMEOUT(inserts.count(), 1, 1000);
        QCOMPARE(inserts.first()[0].toString(), "session-b");
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 2);
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 1);
        QCOMPARE(peer.invocations.size(), 1);
        const auto invocation = peer.invocations.first();
        QCOMPARE(invocation.value("scope").toObject(), (QJsonObject{{"sessionId", "session-b"}, {"messageId", "message-b"}}));
        QCOMPARE(invocation.value("action").toString(), "pick");
        QCOMPARE(invocation.value("value").toObject(), (QJsonObject{{"token", "chosen"}}));
        int viewIndex = 0;
        for (const auto &url : peer.requests) {
            if (url.path() != "/dsh-go/v1/views/@owned/test/detail") continue;
            const QUrlQuery query(url);
            QCOMPARE(query.queryItemValue("sessionId"), viewIndex == 0 ? "session-a" : "session-b");
            QCOMPARE(query.queryItemValue("messageId"), viewIndex == 0 ? "message-a" : "message-b");
            ++viewIndex;
        }
    }
    void panelTokensStayRetiredAfterLifecycleReset_data()
    {
        QTest::addColumn<QString>("reset");
        for (const auto &reset : {"close", "disable", "close-and-disable", "logout", "same-host-reconnect"})
            QTest::newRow(reset) << QString::fromLatin1(reset);
    }
    void panelTokensStayRetiredAfterLifecycleReset()
    {
        QFETCH(QString, reset);
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        const QUrl login(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort()));
        transport.login(login);
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        host.activateContribution("@owned/test", "panels", "detail", "session-old", "message-old");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto oldToken = host.panel().value("viewToken").toString();
        QVERIFY(!oldToken.isEmpty());
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        peer.holdInvocations = true;
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QTRY_COMPARE_WITH_TIMEOUT(peer.pendingInvocations.size(), 1, 1000);
        QCOMPARE(peer.invocations.size(), 1);

        if (reset == "close" || reset == "close-and-disable") host.closePanel();
        if (reset == "disable" || reset == "close-and-disable") host.setPluginEnabled("@owned/test", false);
        if (reset == "logout") transport.logout();
        if (reset == "same-host-reconnect") transport.login(login);
        QVERIFY(!host.panelVisible());
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));

        const bool reconnect = reset == "logout" || reset == "same-host-reconnect";
        if (reset == "logout") transport.login(login);
        if (reconnect) {
            QTRY_VERIFY_WITH_TIMEOUT(transport.authenticated(), 1000);
            QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
            QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/contributions"), 2);
            QVERIFY(!host.plugins().first().toMap().value("enabled").toBool());
        }
        if (reset != "close") {
            host.activateContribution("@owned/test", "panels", "detail", "session-new", "message-new");
            QVERIFY(!host.panelVisible());
            QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 1);
            host.setPluginEnabled("@owned/test", true);
        }
        QVERIFY(!host.panelVisible());
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        host.activateContribution("@owned/test", "panels", "detail", "session-new", "message-new");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto currentToken = host.panel().value("viewToken").toString();
        QVERIFY(!currentToken.isEmpty());
        QVERIFY(currentToken != oldToken);
        peer.holdInvocations = false;
        peer.finishInvocation();
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        host.invokePanel(currentToken, "pick", {{"token", "chosen"}});
        QTRY_VERIFY_WITH_TIMEOUT(!host.actionBusy("@owned/test", "detail", "pick"), 1000);
        QCOMPARE(inserts.count(), 1);
        QCOMPARE(inserts.first()[0].toString(), "session-new");
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 2);
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 2);
        QCOMPARE(peer.invocations.size(), 2);
        QCOMPARE(peer.invocations.first().value("scope").toObject(), (QJsonObject{{"sessionId", "session-old"}, {"messageId", "message-old"}}));
        QCOMPARE(peer.invocations.last().value("scope").toObject(), (QJsonObject{{"sessionId", "session-new"}, {"messageId", "message-new"}}));
    }
    void panelReloadRetiresPreviousControls_data()
    {
        QTest::addColumn<bool>("succeeded");
        QTest::newRow("finished-reload") << true;
        QTest::newRow("failed-reload-then-recovery") << false;
    }
    void panelReloadRetiresPreviousControls()
    {
        QFETCH(bool, succeeded);
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        host.activateContribution("@owned/test", "panels", "detail", "session-reload", "message-reload");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto oldToken = host.panel().value("viewToken").toString();
        const auto confirmed = host.panel().value("rendered");
        QVERIFY(!oldToken.isEmpty());
        peer.holdViews = true;
        host.refreshPanel();
        QVERIFY(host.panelBusy());
        QCOMPARE(host.panel().value("rendered"), confirmed);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QTRY_COMPARE_WITH_TIMEOUT(peer.pendingViews.size(), 1, 1000);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 2);
        peer.holdViews = false;
        peer.finishView(viewResponse(), succeeded);
        QTRY_VERIFY_WITH_TIMEOUT(!host.panelBusy(), 1000);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        if (!succeeded) {
            QVERIFY(!host.panel().value("error").toString().isEmpty());
            QVERIFY(!host.panel().contains("rendered"));
            host.refreshPanel();
            QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        }
        const auto currentToken = host.panel().value("viewToken").toString();
        QVERIFY(!currentToken.isEmpty());
        QVERIFY(currentToken != oldToken);
        QCOMPARE(host.panel().value("rendered"), confirmed);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        host.invokePanel(currentToken, "pick", {{"token", "chosen"}});
        QTRY_COMPARE_WITH_TIMEOUT(inserts.count(), 1, 1000);
        QCOMPARE(inserts.first()[0].toString(), "session-reload");
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), succeeded ? 2 : 3);
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 1);
        QCOMPARE(peer.invocations.size(), 1);
        QCOMPARE(peer.invocations.first().value("scope").toObject(), (QJsonObject{{"sessionId", "session-reload"}, {"messageId", "message-reload"}}));
    }
    void lateReloadCannotReplaceCurrentPanel()
    {
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        host.activateContribution("@owned/test", "panels", "detail", "session-old", "message-old");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto oldToken = host.panel().value("viewToken").toString();
        peer.holdViews = true;
        host.refreshPanel();
        QTRY_COMPARE_WITH_TIMEOUT(peer.pendingViews.size(), 1, 1000);
        peer.holdViews = false;
        host.activateContribution("@owned/test", "panels", "detail", "session-new", "message-new");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto currentToken = host.panel().value("viewToken").toString();
        const auto currentDocument = host.panel().value("rendered");
        QVERIFY(!currentToken.isEmpty());
        QVERIFY(currentToken != oldToken);
        auto stale = viewResponse();
        stale.insert("data", QJsonObject{{"count", 99}, {"token", "retired-target"}});
        peer.finishView(stale);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        host.invokePanel(currentToken, "pick", {{"token", "chosen"}});
        QTRY_COMPARE_WITH_TIMEOUT(inserts.count(), 1, 1000);
        QCOMPARE(host.panel().value("viewToken").toString(), currentToken);
        QCOMPARE(host.panel().value("rendered"), currentDocument);
        QCOMPARE(inserts.first()[0].toString(), "session-new");
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 3);
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 1);
        QCOMPARE(peer.invocations.size(), 1);
        QCOMPARE(peer.invocations.first().value("scope").toObject(), (QJsonObject{{"sessionId", "session-new"}, {"messageId", "message-new"}}));
    }
    void actionFailureCopyKeepsRefusalDistinct_data()
    {
        QTest::addColumn<QString>("code");
        for (const auto *code : {"not-found", "not-native", "rate-limited", "unsupported"})
            QTest::newRow(code) << QString::fromLatin1(code);
        QTest::newRow("lost-acknowledgement") << QString();
    }
    void actionFailureCopyKeepsRefusalDistinct()
    {
        QFETCH(QString, code);
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        peer.holdInvocations = !code.isEmpty();
        peer.loseNextInvocationAck = code.isEmpty();
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        host.activateContribution("@owned/test", "session.actions", "session", "copy-session");
        if (!code.isEmpty()) {
            QTRY_COMPARE_WITH_TIMEOUT(peer.pendingInvocations.size(), 1, 1000);
            const auto socket = peer.pendingInvocations.takeFirst();
            QVERIFY(socket);
            const QJsonObject failure{{"error", QJsonObject{{"code", code}, {"message", "Action rejected before dispatch"}}}};
            BridgePeer::reply(socket, QJsonDocument(failure).toJson(QJsonDocument::Compact), "409 Conflict");
        }
        QTRY_VERIFY_WITH_TIMEOUT(!host.actionBusy("@owned/test", "session"), 1000);
        if (code.isEmpty()) {
            QVERIFY(host.lastError().contains("not confirmed"));
            QVERIFY(host.lastError().contains("Check"));
        } else {
            QVERIFY(host.lastError().contains("refused"));
            QVERIFY(!host.lastError().contains("not confirmed"));
        }
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 1);
        QCOMPARE(inserts.count(), 0);
    }

    void panelLostAcknowledgementRequiresExplicitReload()
    {
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        host.setPluginEnabled("@owned/test", true);
        host.activateContribution("@owned/test", "panels", "detail", "session-unknown", "message-unknown");
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto oldToken = host.panel().value("viewToken").toString();
        QVERIFY(!oldToken.isEmpty());
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        peer.loseNextInvocationAck = true;
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().value("outcomeUnknown").toBool(), 1000);
        QTRY_VERIFY_WITH_TIMEOUT(!host.actionBusy("@owned/test", "detail", "pick"), 1000);
        QCOMPARE(host.panel().value("error").toString(), ExtensionHost::tr("扩展操作结果待确认。请在扩展面板中刷新并核对，再决定是否重试。"));
        QCOMPARE(peer.invocations.size(), 1);
        QCOMPARE(inserts.count(), 0);
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        host.invokePanel(host.panel().value("viewToken").toString(), "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 1);

        peer.holdViews = true;
        host.refreshPanel();
        QTRY_COMPARE_WITH_TIMEOUT(peer.pendingViews.size(), 1, 1000);
        QVERIFY(host.panelBusy());
        host.invokePanel(oldToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 1);
        auto recovered = viewResponse();
        recovered.insert("rev", "two");
        recovered.insert("data", QJsonObject{{"count", 4}, {"token", "new-target"}});
        peer.holdViews = false;
        peer.finishView(recovered);
        QTRY_VERIFY_WITH_TIMEOUT(host.panel().contains("rendered") && !host.panelBusy(), 1000);
        QVERIFY(!host.panel().value("outcomeUnknown").toBool());
        const auto currentToken = host.panel().value("viewToken").toString();
        QVERIFY(!currentToken.isEmpty());
        QVERIFY(currentToken != oldToken);
        QCOMPARE(peer.invocations.size(), 1);
        QCOMPARE(inserts.count(), 0);
        host.invokePanel(oldToken, "pick", {{"token", "new-target"}});
        host.invokePanel(currentToken, "pick", {{"token", "chosen"}});
        QVERIFY(!host.actionBusy("@owned/test", "detail", "pick"));
        host.invokePanel(currentToken, "pick", {{"token", "new-target"}});
        QTRY_COMPARE_WITH_TIMEOUT(inserts.count(), 1, 1000);
        QCOMPARE(inserts.first()[0].toString(), "session-unknown");
        QCOMPARE(peer.invocations.size(), 2);
        QCOMPARE(peer.requestCount("POST", "/dsh-go/v1/invoke"), 2);
        QCOMPARE(peer.requestCount("GET", "/dsh-go/v1/views/@owned/test/detail"), 2);
        QCOMPARE(peer.invocations.first().value("value").toObject(), (QJsonObject{{"token", "chosen"}}));
        QCOMPARE(peer.invocations.last().value("value").toObject(), (QJsonObject{{"token", "new-target"}}));
        QCOMPARE(peer.invocations.last().value("scope").toObject(), (QJsonObject{{"sessionId", "session-unknown"}, {"messageId", "message-unknown"}}));
    }
    void untrustedAssetsAreContained()
    {
        QVERIFY(KitDocument::validAsset("asset:icons/owned.png"));
        for (const auto &source : {"asset:../secret.png", "asset:/absolute.png", "asset:a/%2e%2e/secret.png", "asset:a\\secret.png", "https://example.invalid/a.png", "file:///a.png", "asset:vector.svg"}) QVERIFY(!KitDocument::validAsset(source));
        QString error;
        QVERIFY(KitDocument::rasterDataUrl("<svg xmlns='http://www.w3.org/2000/svg'/>", &error).isEmpty());
        QVERIFY(!error.isEmpty());
        QVERIFY(KitDocument::inlineImage("data:image/svg+xml;base64,PHN2Zy8+").isEmpty());
        const auto own = KitDocument::rasterDataUrl(ownedRaster(qRgb(1, 2, 3)));
        QVERIFY(own.startsWith("data:image/png;base64,"));
        QVERIFY(!KitDocument::inlineImage(own).isEmpty());
        QTemporaryDir root, outside;
        QVERIFY(makePack(root.path()));
        QVERIFY(writeBytes(outside.filePath("outside.png"), ownedRaster(qRgb(1, 2, 3))));
        QVERIFY(MascotPacks::containedAsset(root.filePath("owned"), "../outside.png").isEmpty());
        QVERIFY(QFile::remove(root.filePath("owned/dark.png")));
        QVERIFY(QFile::link(outside.filePath("outside.png"), root.filePath("owned/dark.png")));
        QStringList issues;
        QVERIFY(MascotPacks::discover(root.path(), &issues).isEmpty());
        QVERIFY(!issues.isEmpty());
    }
    void customSparkyIsNotTheInstalledDefault()
    {
        QTemporaryDir dir;
        QVERIFY(makePack(dir.path(), QStringLiteral("spark.sparky")));
        const auto preferences = dir.filePath("prefs.ini");
        {
            ExtensionHost host(nullptr, nullptr, preferences);
            host.setMascotDirectory(dir.path());
            QCOMPARE(host.mascotPacks().size(), 1);
            QVERIFY(host.selectedMascot().isEmpty());
            QVERIFY(host.mascotSource().isEmpty());
        }
        ExtensionHost reopened(nullptr, nullptr, preferences);
        QVERIFY(!reopened.mascotEnabled());
        QVERIFY(reopened.mascotSource().isEmpty());
    }
    void mascotThemeCreditAndOffPersistence()
    {
        QTemporaryDir directory;
        QVERIFY(makePack(directory.path()));
        const auto preferences = directory.filePath("prefs.ini");
        QString light;
        {
            ExtensionHost host(nullptr, nullptr, preferences);
            host.setMascotDirectory(directory.path());
            QCOMPARE(host.mascotPacks().size(), 1);
            QVERIFY(host.selectedMascot().isEmpty());
            QVERIFY(host.mascotSource().isEmpty());
            host.selectMascot("owned");
            QVERIFY(host.mascotSource().isEmpty());
            QVERIFY(host.mascotShortCredit().isEmpty());
            host.setMascotEnabled(true);
            light = host.mascotSource();
            QVERIFY(!light.isEmpty());
            QVERIFY(host.mascotCredit().contains("Light author"));
            QVERIFY(host.mascotCredit().contains("CC0-1.0"));
            QCOMPARE(host.mascotShortCredit(), QStringLiteral("Owned squares · Light author\nCC0-1.0"));
            QCOMPARE(host.mascotArtwork().value("path").toString(), QStringLiteral("light.png"));
            QCOMPARE(host.mascotArtwork().value("licenseUrl").toString(), QStringLiteral("https://example.invalid/license/CC0-1.0"));
            QVERIFY(host.mascotLicenseText().isEmpty()); // URL-only packs have no bundled notice to copy.
            host.setDarkTheme(true);
            QVERIFY(!host.mascotSource().isEmpty());
            QVERIFY(host.mascotSource() != light);
            QVERIFY(host.mascotCredit().contains("Dark author"));
            QVERIFY(host.mascotCredit().contains("MIT"));
            QVERIFY(!host.mascotCredit().contains("Light author"));
            QCOMPARE(host.mascotShortCredit(), QStringLiteral("Owned squares · Dark author\nMIT"));
            QCOMPARE(host.mascotArtwork().value("path").toString(), QStringLiteral("dark.png"));
        }
        {
            ExtensionHost host(nullptr, nullptr, preferences);
            QCOMPARE(host.selectedMascot(), "owned");
            QCOMPARE(host.mascotSource(), light);
            host.setMascotEnabled(false);
            host.setDarkTheme(true);
            QVERIFY(host.mascotSource().isEmpty());
            QVERIFY(host.mascotCredit().isEmpty());
            QVERIFY(host.mascotShortCredit().isEmpty());
            QVERIFY(host.mascotArtwork().isEmpty());
        }
        {
            ExtensionHost host(nullptr, nullptr, preferences);
            QCOMPARE(host.selectedMascot(), "owned");
            QVERIFY(!host.mascotEnabled());
            host.selectMascot("owned");
            QVERIFY(host.mascotSource().isEmpty());
            host.setMascotEnabled(true);
            QVERIFY(QFile::remove(directory.filePath("owned/light.png")));
            host.reloadMascots();
            QVERIFY(host.mascotSource().isEmpty());
            QVERIFY(host.mascotCredit().isEmpty());
            QVERIFY(host.mascotShortCredit().isEmpty());
            QVERIFY(host.mascotArtwork().isEmpty());
        }
    }
    void webEntryRequiresExplicitOptIn()
    {
        QTemporaryDir directory;
        ExtensionHost host(nullptr, nullptr, directory.filePath("prefs.ini"));
        QSignalSpy external(&host, &ExtensionHost::openExternalRequested);
        host.setWebExtensionUrl(QUrl("https://example.invalid/extensions"));
        host.openWebExtensions();
        QCOMPARE(external.count(), 0);
        host.setWebExtensionsEnabled(true);
        host.openWebExtensions();
        QCOMPARE(external.count(), 1);
        QCOMPARE(external.first()[0].toUrl(), QUrl("https://example.invalid/extensions"));
        host.setWebExtensionUrl(QUrl("file:///etc/passwd"));
        QVERIFY(host.lastError().contains("HTTPS"));
        QCOMPARE(host.webExtensionUrl(), QUrl("https://example.invalid/extensions"));
        host.openWebExtensionAddress("file:///etc/passwd");
        host.openWebExtensionAddress("");
        QCOMPARE(external.count(), 1); // Invalid edits must not open an older saved address.
    }
    void fourRemainingSlotsInvokeAndRejectInvalidStates()
    {
        BridgePeer peer;
        QVERIFY(peer.listen(QHostAddress::LocalHost, 0));
        QTemporaryDir directory;
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, directory.filePath("prefs.ini"));
        transport.login(QUrl(QString("http://127.0.0.1:%1/?token=offline").arg(peer.serverPort())));
        QTRY_COMPARE_WITH_TIMEOUT(host.plugins().size(), 1, 1000);
        // Inject full 6-slot catalog including settings (features+plugin dedup) and floating-panel (chat.panel).
        QVERIFY(host.ingestContributions(catalog()));
        host.setPluginEnabled("@owned/test", true);

        // 1. Topbar (session.actions): unavailable without session, rejected on empty session, invokes with session.
        const auto topbarEmpty = host.entriesForSlot("topbar", {});
        QCOMPARE(topbarEmpty.size(), 1);
        QVERIFY(!topbarEmpty.first().toMap().value("available").toBool());
        host.activateContribution("@owned/test", "session.actions", "session", {});
        QCOMPARE(peer.invocations.size(), 0);
        QSignalSpy inserts(&host, &ExtensionHost::insertRequested);
        host.activateContribution("@owned/test", "session.actions", "session", "session-top");
        QTRY_COMPARE_WITH_TIMEOUT(inserts.count(), 1, 1000);
        QCOMPARE(peer.invocations.last().value("surface").toString(), "session.actions");
        QCOMPARE(peer.invocations.last().value("scope").toObject().value("sessionId").toString(), "session-top");

        // 2. Composer (composer.actions static insert + composer.strip panel open).
        const auto composerEntries = host.entriesForSlot("composer", "session-comp");
        QCOMPARE(composerEntries.size(), 3);
        host.activateContribution("@owned/test", "composer.actions", "insert", "session-comp");
        QCOMPARE(inserts.count(), 2);
        QCOMPARE(inserts.last()[0].toString(), "session-comp");
        QCOMPARE(inserts.last()[1].toString(), "Draft only");
        host.activateContribution("@owned/test", "composer.strip", "status", "session-comp");
        QTRY_VERIFY_WITH_TIMEOUT(host.panelVisible() && host.panel().contains("rendered") && !host.panelBusy(), 1000);
        QCOMPARE(host.panel().value("id").toString(), "detail");
        host.closePanel();

        // 3. Settings (features + plugin deduplicated to one entry) and Floating panel (chat.panel).
        const auto settingsEntries = host.entriesForSlot("settings", {});
        QCOMPARE(settingsEntries.size(), 1);
        QVERIFY(settingsEntries.first().toMap().value("available").toBool());
        const auto floatingEntries = host.entriesForSlot("floating-panel", {});
        QCOMPARE(floatingEntries.size(), 1);
        QVERIFY(floatingEntries.first().toMap().value("available").toBool());
        host.activateContribution("@owned/test", "panels", "detail", {});
        QTRY_VERIFY_WITH_TIMEOUT(host.panelVisible() && host.panel().contains("rendered") && !host.panelBusy(), 1000);
        const auto floatingToken = host.panel().value("viewToken").toString();
        QVERIFY(!floatingToken.isEmpty());

        // Disabling plugin withdraws all 4 slots immediately and retires active panel token.
        host.setPluginEnabled("@owned/test", false);
        QVERIFY(!host.panelVisible());
        for (const auto &slot : {"topbar", "composer", "settings", "floating-panel"})
            QVERIFY(host.entriesForSlot(slot, "session-top").isEmpty());
        const int before = peer.invocations.size();
        host.invokePanel(floatingToken, "pick", {{"token", "chosen"}});
        host.activateContribution("@owned/test", "session.actions", "session", "session-top");
        QCOMPARE(peer.invocations.size(), before);
    }
};

QTEST_GUILESS_MAIN(ExtensionsTest)
#include "tst_extensions.moc"
