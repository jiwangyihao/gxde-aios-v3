#include "AboutInfo.h"
#include "AppEnvironment.h"
#include "DesktopTranslations.h"
#include "UiImports.h"

#include <QAccessible>
#include <QApplication>
#include <QDir>
#include <QFile>
#include <QHostAddress>
#include <QJsonArray>
#include <QJsonDocument>
#include <QKeyEvent>
#include <QNetworkProxy>
#include <QPointer>
#include <QQmlComponent>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSaveFile>
#include <QScopeGuard>
#include <QSettings>
#include <QTcpServer>
#include <QSignalSpy>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTest>
#include <QUrlQuery>
#include <QWebSocket>
#include <QWebSocketServer>
#include <iterator>

namespace {
// A private wire peer, not a product backend or a claim about an installed DSH
// release. Ready uses the captured gateway shape; contributions uses the frozen
// schema fixture. Distinct advertised bridge values expose accidental app/pin reuse.
class AboutPeer final : public QObject
{
public:
    QTcpServer listener;
    QWebSocketServer websocket{QStringLiteral("about-private-peer"), QWebSocketServer::NonSecureMode};
    QJsonObject contributions;
    QJsonValue advertisedBridge{QStringLiteral("7.8.9+private-peer")};
    bool unavailable = false;
    QList<QPointer<QWebSocket>> sockets;
    QJsonArray sessionItems;
    QString eventsStream, followStream;
    QList<QJsonObject> answers;

    void sendItem(const QString &stream, const QJsonObject &value) {
        sockets.last()->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
            {"type", "item"}, {"streamId", stream}, {"value", value}
        }).toJson(QJsonDocument::Compact)));
    }

    AboutPeer()
    {
        connect(&listener, &QTcpServer::newConnection, this, [this] {
            while (auto *socket = listener.nextPendingConnection()) {
                connect(socket, &QTcpSocket::disconnected, socket, &QObject::deleteLater);
                connect(socket, &QTcpSocket::readyRead, this, [this, socket] { receive(socket); });
            }
        });
        connect(&websocket, &QWebSocketServer::newConnection, this, [this] {
            auto *socket = websocket.nextPendingConnection();
            sockets.append(socket);
            connect(socket, &QWebSocket::disconnected, socket, &QObject::deleteLater);
            connect(socket, &QWebSocket::textMessageReceived, this, [this, socket](const QString &text) {
                const auto request = QJsonDocument::fromJson(text.toUtf8()).object();
                if (request.value("type") != QStringLiteral("open")) return;
                const auto endpoint = request.value("endpoint").toString();
                QJsonObject value;
                if (endpoint == QStringLiteral("$events")) {
                    eventsStream = request.value("streamId").toString();
                    value = {{"type", "ready"}, {"clientId", "about-private-client"},
                             {"host", QJsonObject{{"home", "/private-host"}}}};
                } else if (endpoint == QStringLiteral("session/follow")) {
                    followStream = request.value("streamId").toString();
                    return; // The card test releases this snapshot on the same open socket.
                } else if (endpoint == QStringLiteral("workspace/follow"))
                    value = {{"type", "baseline"}, {"value", QJsonObject{
                        {"items", QJsonArray{}}, {"archivedSessionIds", QJsonArray{}}}}};
                else if (endpoint == QStringLiteral("session/control"))
                    value = {{"type", "baseline"}, {"value", QJsonObject{{"projections", QJsonObject{}}}}};
                else return;
                socket->sendTextMessage(QString::fromUtf8(QJsonDocument(QJsonObject{
                    {"type", "item"}, {"streamId", request.value("streamId")}, {"value", value}
                }).toJson(QJsonDocument::Compact)));
            });
        });
    }
    ~AboutPeer() override
    {
        for (const auto &socket : sockets) {
            if (socket) { socket->disconnect(this); socket->abort(); }
        }
    }
    bool start()
    {
        QFile fixture(QStringLiteral(GXDE_CONTRACTS_DIR "/ui/contributions.json"));
        if (!fixture.open(QIODevice::ReadOnly)) return false;
        contributions = QJsonDocument::fromJson(fixture.readAll()).object();
        if (contributions.value("v").toInt() != 1) return false;
        contributions.insert("plugins", QJsonArray{});
        return listener.listen(QHostAddress::LocalHost, 0);
    }
    QUrl launch() const
    {
        return QUrl(QStringLiteral("http://127.0.0.1:%1/?token=private-about-token").arg(listener.serverPort()));
    }

private:
    static void respond(QTcpSocket *socket, int status, const QByteArray &body, const QByteArray &extra = {})
    {
        socket->write("HTTP/1.1 " + QByteArray::number(status)
            + " Reply\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: "
            + QByteArray::number(body.size()) + "\r\n" + extra + "\r\n" + body);
        socket->disconnectFromHost();
    }
    void receive(QTcpSocket *socket)
    {
        const auto bytes = socket->peek(socket->bytesAvailable());
        const auto split = bytes.indexOf("\r\n\r\n");
        if (split < 0) return;
        const auto headers = bytes.left(split);
        const auto first = headers.left(headers.indexOf("\r\n")).split(' ');
        if (first.size() < 2) return;
        qint64 length = 0;
        for (const auto &line : headers.split('\n')) {
            if (line.toLower().startsWith("content-length:")) length = line.mid(15).trimmed().toLongLong();
        }
        if (bytes.size() < split + 4 + length) return;
        if (headers.toLower().contains("upgrade: websocket")) {
            if (!headers.contains("dsh-auth-about=")) { respond(socket, 401, "{}"); return; }
            socket->disconnect(this);
            websocket.handleConnection(socket);
            return;
        }
        socket->read(split + 4);
        const auto body = socket->read(length);
        const QUrl target(QString::fromUtf8(first.at(1)));
        if (QUrlQuery(target).queryItemValue("token") == QStringLiteral("private-about-token")) {
            respond(socket, 303, {}, "Location: /\r\nSet-Cookie: dsh-auth-about=v1.private; Path=/; HttpOnly\r\n");
            return;
        }
        if (!headers.contains("dsh-auth-about=")) { respond(socket, 401, "{}"); return; }
        if (target.path() == QStringLiteral("/dsh-go/v1/contributions")) {
            if (unavailable) { respond(socket, 503, "{}"); return; }
            auto reply = contributions;
            if (advertisedBridge.isUndefined()) reply.remove("bridge");
            else reply.insert("bridge", advertisedBridge);
            respond(socket, 200, QJsonDocument(reply).toJson(QJsonDocument::Compact));
            return;
        }
        const auto envelope = QJsonDocument::fromJson(body).object();
        const auto method = envelope.value("method").toString();
        QJsonObject value;
        if (method == QStringLiteral("session/list")) value = {{"items", sessionItems}};
        else if (method == QStringLiteral("$events/result")) {
            answers.append(envelope.value("payload").toObject().value("args").toObject());
            value = {{"accepted", true}};
        }
        else if (method == QStringLiteral("session/modelCatalog")) value = {{"groups", QJsonArray{}}};
        else if (method == QStringLiteral("permissionPresets/catalog"))
            value = {{"options", QJsonArray{}}, {"defaultPreset", "read-only"}};
        else if (method != QStringLiteral("credentials/describe")) { respond(socket, 404, "{}"); return; }
        respond(socket, 200, QJsonDocument(QJsonObject{
            {"type", "server-response"}, {"rpcId", envelope.value("rpcId")},
            {"result", QJsonObject{{"ok", true}, {"value", value}}}
        }).toJson(QJsonDocument::Compact));
    }
};

template<typename Predicate>
QQuickItem *findVisualItem(QQuickItem *root, const Predicate &matches)
{
    if (matches(root)) return root;
    for (auto *child : root->childItems())
        if (auto *found = findVisualItem(child, matches)) return found;
    return nullptr;
}

QQuickItem *windowItem(QQuickWindow *window, const QString &name)
{
    return findVisualItem(window->contentItem(), [&](QQuickItem *item) { return item->objectName() == name; });
}

QString label(QQuickWindow *window, const char *name)
{
    auto *item = windowItem(window, QString::fromLatin1(name));
    return item && item->window() == window ? item->property("text").toString() : QString{};
}

// A geometry stress translation, not evidence of shipped French language coverage.
class LongGroupTranslation final : public QTranslator {
public:
    bool isEmpty() const override { return false; }
    QString translate(const char *context, const char *source, const char *, int) const override {
        if (qstrcmp(context, "WorkbenchSettings") == 0 && qstrcmp(source, "社区扩展") == 0)
            return QStringLiteral("Extensions de la communauté — options d’accessibilité et de personnalisation "
                                  "des extensions installées dans cet espace de travail");
        return {};
    }
};

QString itemBoundsProblem(QQuickItem *item, QQuickWindow *window)
{
    if (!item || item->window() != window || !item->isVisible() || item->width() <= 0 || item->height() <= 0)
        return QStringLiteral("Missing visible item in the owning window");
    for (auto *ancestor = item->parentItem(); ancestor; ancestor = ancestor->parentItem()) {
        const auto bounds = item->mapRectToItem(ancestor, item->boundingRect());
        if (ancestor->clip() && !ancestor->boundingRect().adjusted(-0.5, -0.5, 0.5, 0.5).contains(bounds))
            return QStringLiteral("%1: %2 clipped by %3 %4")
                .arg(item->objectName(), QDebug::toString(bounds), ancestor->metaObject()->className(),
                     QDebug::toString(ancestor->boundingRect()));
    }
    const auto bounds = item->mapRectToScene(item->boundingRect());
    if (!QRectF(QPointF(), window->size()).adjusted(-0.5, -0.5, 0.5, 0.5).contains(bounds))
        return QStringLiteral("%1: %2 outside window %3")
            .arg(item->objectName(), QDebug::toString(bounds), QDebug::toString(window->size()));
    return {};
}

QString captionProblem(QQuickItem *caption, QQuickWindow *window)
{
    const auto bounds = itemBoundsProblem(caption, window);
    if (!bounds.isEmpty()) return bounds;
    if (!caption->property("truncated").isValid() || caption->property("text").toString().isEmpty())
        return QStringLiteral("Painted caption missing");
    if (caption->property("truncated").toBool()
        || caption->property("contentHeight").toReal() > caption->height() + 0.5
        || caption->property("contentWidth").toReal() > caption->width() + 0.5)
        return QStringLiteral("%1: caption does not fit %2x%3")
            .arg(caption->objectName()).arg(caption->width()).arg(caption->height());
    return {};
}
}

class AboutLocalizationTest final : public QObject
{
    Q_OBJECT
    static void openAbout(QQuickWindow *window, const QString &expectedName = {})
    {
        auto *opener = window->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        auto *menu = window->findChild<QObject *>(QStringLiteral("desktopMenu"));
        QVERIFY(opener && opener->isVisible() && opener->isEnabled());
        QVERIFY(menu && !menu->property("visible").toBool());
        opener->forceActiveFocus(Qt::TabFocusReason);
        QTRY_VERIFY(opener->hasActiveFocus());
        QTest::keyClick(window, Qt::Key_Space);
        QTRY_VERIFY(menu->property("opened").toBool());
        auto *item = menu->findChild<QQuickItem *>(QStringLiteral("aboutButton"));
        QVERIFY(item && item->isVisible() && item->isEnabled());
        QVERIFY(item->window());
        auto *accessible = QAccessible::queryAccessibleInterface(item);
        QVERIFY(accessible);
        QCOMPARE(accessible->role(), QAccessible::MenuItem);
        if (!expectedName.isEmpty())
            QCOMPARE(accessible->text(QAccessible::Name), expectedName);
        for (int remaining = menu->property("count").toInt(); !item->hasActiveFocus() && remaining > 0; --remaining)
            QTest::keyClick(item->window(), Qt::Key_Down);
        QTRY_VERIFY(item->hasActiveFocus());
        auto *dialog = window->findChild<QQuickWindow *>(QStringLiteral("aboutDialog"));
        QVERIFY(dialog && dialog != window);
        QCOMPARE(dialog->transientParent(), window);
        QSignalSpy opened(dialog, SIGNAL(opened()));
        QVERIFY(opened.isValid());
        QTest::keyClick(item->window(), Qt::Key_Space);
        QTRY_VERIFY(!menu->property("visible").toBool());
        QTRY_VERIFY(dialog->isVisible() && dialog->isExposed());
        QCOMPARE(opened.size(), 1);
    }
    static void capture(QQuickWindow *window, const QString &name)
    {
        const QString directory = qEnvironmentVariable("GXDE_ABOUT_ARTIFACTS");
        if (directory.isEmpty()) return;
        QVERIFY(QDir().mkpath(directory));
        QImage image;
        QTRY_VERIFY(!(image = window->grabWindow()).isNull());
        QVERIFY(image.save(directory + '/' + name + ".png"));
        QJsonObject receipt{{"case", name}, {"platform", QGuiApplication::platformName()},
                            {"appRelease", QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE)},
                            {"qtRuntime", QString::fromLatin1(qVersion())},
                            {"window", window->objectName()}, {"title", window->title()},
                            {"devicePixelRatio", window->devicePixelRatio()}};
        for (const char *field : {"aboutApplicationVersion", "aboutQtVersion", "aboutDshVersion", "aboutBridgeVersion",
                                  "aboutLicenseHeading", "aboutShellLicense", "aboutShellSource",
                                  "aboutLegacyReference", "aboutUpstreamSource"})
            receipt.insert(QString::fromLatin1(field), label(window, field));
        QSaveFile output(directory + '/' + name + ".json");
        QVERIFY(output.open(QIODevice::WriteOnly));
        const auto bytes = QJsonDocument(receipt).toJson();
        QCOMPARE(output.write(bytes), bytes.size());
        QVERIFY(output.commit());
    }

private slots:
    void init()
    {
        QSettings settings;
        settings.clear();
        settings.sync();
        QCOMPARE(settings.status(), QSettings::NoError);
    }
    void engineAndStagingMessages_data()
    {
        QTest::addColumn<QString>("localeName");
        QTest::newRow("Chinese") << QStringLiteral("zh_CN");
        QTest::newRow("English") << QStringLiteral("en_US");
        QTest::newRow("British-English-fallback") << QStringLiteral("en_GB");
    }

    void engineAndStagingMessages()
    {
        QFETCH(QString, localeName);
        const bool chinese = localeName == QStringLiteral("zh_CN");
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(localeName)));
        AboutPeer peer;
        QVERIFY(peer.start());
        auto shell = createShellHost();
        AppEnvironment app(*shell);
        QVERIFY(app.load());
        app.activate(QStringLiteral("chat"));
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(win);
        QTRY_VERIFY(win->isExposed());
        auto *menu = win->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        auto *settings = win->findChild<QQuickItem *>(QStringLiteral("settingsMenuItem"));
        QQuickWindow *dialog = nullptr;
        QVERIFY(menu && settings);
        QVERIFY(!win->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")));
        menu->forceActiveFocus(Qt::TabFocusReason);
        QTest::keyClick(win, Qt::Key_Space);
        QTRY_VERIFY(settings->hasActiveFocus());
        QVERIFY(settings->window());
        QTest::keyClick(settings->window(), Qt::Key_Return);
        QTRY_VERIFY((dialog = win->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")))
                    && dialog != win && dialog->isVisible() && dialog->isExposed());

        auto *computer = windowItem(dialog, QStringLiteral("computerUseEnabled"));
        QVERIFY(computer && !computer->property("checked").toBool());
        auto *accessible = QAccessible::queryAccessibleInterface(computer);
        QVERIFY(accessible);
        QCOMPARE(accessible->text(QAccessible::Name), chinese ? QStringLiteral("本次启用电脑控制工具")
                                                          : QStringLiteral("Enable Computer Use for this run"));
        QVERIFY(!accessible->text(QAccessible::Description).isEmpty());

        // An authenticated external engine is usable, but the local Stop and Restart controls cannot act on it.
        app.transport.login(peer.launch());
        QTRY_VERIFY(app.chat.connected());
        const QString owner = chinese ? QStringLiteral("工作台未启动此引擎。要停止或重启外部引擎，请回到启动它的终端或应用。")
            : QStringLiteral("The workspace did not start this engine. To stop or restart an external engine, use the terminal or app that started it.");
        const auto visibleOwner = [&](QQuickItem *item) {
            return item->isVisible() && item->width() > 0 && item->height() > 0
                && item->property("text").toString() == owner;
        };
        QTRY_VERIFY2(findVisualItem(dialog->contentItem(), visibleOwner), qPrintable(app.ownedEngine.statusText()));
        for (const auto name : {"ownedEngineStop", "ownedEngineRestart"}) {
            auto *button = windowItem(dialog, QString::fromLatin1(name));
            QVERIFY(button && !button->isEnabled());
        }
        app.transport.logout();
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible());
        app.activate(QStringLiteral("portal"));
        QQuickWindow *portal = nullptr;
        for (QWindow *window : QGuiApplication::allWindows())
            if (window->objectName() == QStringLiteral("portalWindow")) portal = qobject_cast<QQuickWindow *>(window);
        QVERIFY(portal);
        QTRY_VERIFY(portal->isExposed());
        // Icon buttons expose their translated caption through accessibility, not painted text.
        const struct { const char *id; const char *zh; const char *en; } portalControls[] = {
            {"deskRetentionOrganize", "暂存区批量操作", "Staging actions"},
            {"deskGridEntry", "窗口跃迁区", "Window switcher"},
            {"deskGridRefresh", "刷新", "Refresh"},
            {"deskStagingDrop", "暂存区放置区", "Staging drop area"},
            {"deskMoreFactoryActions", "更多操作", "More actions"},
            {"deskReloadStaging", "重新读取暂存区", "Reload staging area"}
        };
        for (const auto &control : portalControls) {
            auto *item = windowItem(portal, QString::fromLatin1(control.id));
            QVERIFY2(item && item->isVisible(), control.id);
            auto *accessible = QAccessible::queryAccessibleInterface(item);
            QVERIFY2(accessible, control.id);
            QCOMPARE(accessible->text(QAccessible::Name), QString::fromUtf8(chinese ? control.zh : control.en));
        }
        const auto previous = app.desk.items();
        QVERIFY(!app.desk.addAttachments({QVariantMap{{"text", "private test note"}}}));
        const QString refusal = chinese ? QStringLiteral("本机暂存服务未就绪。请连接后刷新暂存区。")
            : QStringLiteral("Local staging is not ready. Connect to the local service, then refresh staging.");
        auto *notice = portal->findChild<QQuickItem *>(QStringLiteral("deskRetentionStatus"));
        QVERIFY(notice);
        QTRY_VERIFY(notice->isVisible() && notice->width() > 0 && notice->height() > 0);
        QTRY_COMPARE(notice->property("text").toString(), refusal);
        // With no working staging service there is no editable draft or retryable save.
        auto *add = portal->findChild<QQuickItem *>(QStringLiteral("deskAddText"));
        auto *editor = portal->findChild<QQuickItem *>(QStringLiteral("deskNewText"));
        QVERIFY(add && !add->isEnabled());
        QVERIFY(editor && editor->window() && editor->window()->transientParent() == portal);
        QVERIFY(!editor->window()->isVisible());
        QTest::keySequence(portal, QKeySequence::New);
        QVERIFY(!editor->window()->isVisible());
        QCOMPARE(app.desk.items(), previous);
        QVERIFY(!app.ownedEngine.hasProcess());
    }

    void approvalNoticeSetting_data() { engineAndStagingMessages_data(); }

    void approvalNoticeSetting()
    {
        QFETCH(QString, localeName);
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(localeName)));
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate(QStringLiteral("chat"));
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QTRY_VERIFY(win && win->isExposed());
        QTest::keyClick(win, Qt::Key_Comma, Qt::ControlModifier);
        QQuickWindow *dialog = nullptr;
        QTRY_VERIFY((dialog = win->findChild<QQuickWindow *>(QStringLiteral("settingsDialog"))) && dialog->isExposed());
        QQuickItem *navigation = nullptr;
        QTRY_VERIFY((navigation = windowItem(dialog, QStringLiteral("settingsNavigation"))) && navigation->hasActiveFocus());
        QTest::keyClick(dialog, Qt::Key_Down);
        QTRY_COMPARE(dialog->property("selectedGroup").toString(), QStringLiteral("desktop"));
        auto *status = windowItem(dialog, QStringLiteral("approvalNoticeStatus"));
        QString problem;
        QTRY_VERIFY2((problem = itemBoundsProblem(status, dialog)).isEmpty(), qPrintable(problem));
        const auto text = status->property("text").toString();
        const bool chinese = localeName == QStringLiteral("zh_CN");
#ifdef GXDE_DESKTOP_NOTIFICATIONS
        QVERIFY(text.contains(chinese ? "尝试发送系统通知" : "tries to send a system notification"));
        QVERIFY(text.contains(chinese ? "只定位原请求" : "without approving or rejecting"));
#else
        QVERIFY(text.contains(chinese ? "不支持系统通知" : "System notifications are unavailable"));
        QVERIFY(text.contains(chinese ? "在聊天中查看和处理" : "respond to approval requests in chat"));
#endif
        auto *accessible = QAccessible::queryAccessibleInterface(status);
        QVERIFY(accessible);
        QCOMPARE(accessible->text(QAccessible::Name), text);
    }

    void settingsGroupWrapFromContent()
    {
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate(QStringLiteral("chat"));
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QTRY_VERIFY(win && win->isExposed());
        QTest::keyClick(win, Qt::Key_Comma, Qt::ControlModifier);
        QQuickWindow *dialog = nullptr;
        QTRY_VERIFY((dialog = win->findChild<QQuickWindow *>(QStringLiteral("settingsDialog"))) && dialog->isExposed());
        QQuickItem *navigation = nullptr;
        QTRY_VERIFY((navigation = windowItem(dialog, QStringLiteral("settingsNavigation"))) && navigation->hasActiveFocus());
        QCOMPARE(dialog->property("selectedGroup").toString(), QStringLiteral("engine"));

        // Unlike the list's arrow keys, the window shortcuts must also wrap from an editor.
        for (const bool paging : {false, true}) {
            QTest::keyClick(dialog, Qt::Key_Tab);
            QTRY_VERIFY(dialog->activeFocusItem() && dialog->activeFocusItem()->objectName() == QStringLiteral("launchUrl"));
            if (paging) QTest::keyClick(dialog, Qt::Key_PageUp, Qt::ControlModifier);
            else QTest::keyClick(dialog, Qt::Key_Tab, Qt::ControlModifier | Qt::ShiftModifier);
            QTRY_VERIFY(navigation->hasActiveFocus());
            QCOMPARE(dialog->property("selectedGroup").toString(), QStringLiteral("mcpStdio"));
            auto *mcp = windowItem(dialog, QStringLiteral("settingsSection_mcpStdio"));
            QVERIFY(mcp);
            QTest::keyClick(dialog, Qt::Key_Tab);
            QTRY_VERIFY(dialog->activeFocusItem() && mcp->isAncestorOf(dialog->activeFocusItem()));
            auto *focused = dialog->activeFocusItem();
            const auto originalSize = win->size();
            const int originalHeight = dialog->height();
            win->resize(700, 460);
            QTRY_VERIFY(dialog->height() < originalHeight);
            QString problem;
            QTRY_VERIFY2((problem = itemBoundsProblem(focused, dialog)).isEmpty(), qPrintable(problem));
            QCOMPARE(dialog->activeFocusItem(), focused);
            win->resize(originalSize);
            QTRY_COMPARE(dialog->height(), originalHeight);
            QTest::keyClick(dialog, paging ? Qt::Key_PageDown : Qt::Key_Tab, Qt::ControlModifier);
            QTRY_VERIFY(navigation->hasActiveFocus());
            QCOMPARE(dialog->property("selectedGroup").toString(), QStringLiteral("engine"));
            QVERIFY(!app.mcpStdio.authorized());
            QVERIFY(!app.ownedEngine.hasProcess());
        }
    }

    void dataDirectoryFeedback_data()
    {
        QTest::addColumn<QString>("localeName");
        QTest::addColumn<bool>("narrow");
        QTest::addColumn<bool>("longCaption");
        QTest::addColumn<bool>("largeFont");
        QTest::newRow("zh_CN-narrow") << QStringLiteral("zh_CN") << true << false << false;
        QTest::newRow("fr_CA-narrow") << QStringLiteral("fr_CA") << true << false << false;
        QTest::newRow("zh_CN-large-font") << QStringLiteral("zh_CN") << true << false << true;
        QTest::newRow("fr_CA-large-font") << QStringLiteral("fr_CA") << true << false << true;
    }

    void settingsGroupNavigation_data()
    {
        dataDirectoryFeedback_data();
        QTest::newRow("fr_CA-wide") << QStringLiteral("fr_CA") << false << false << false;
        QTest::newRow("zh_CN-wide") << QStringLiteral("zh_CN") << false << false << false;
        QTest::newRow("long-translation-wide") << QStringLiteral("fr_CA") << false << true << false;
        QTest::newRow("long-translation-narrow") << QStringLiteral("fr_CA") << true << true << false;
        QTest::newRow("long-translation-large-font") << QStringLiteral("fr_CA") << true << true << true;
    }

    void dataDirectoryFeedback() { exerciseSettings(true); }
    void settingsGroupNavigation() { exerciseSettings(false); }

private:
    static void exerciseSettings(bool dataOnly)
    {
        QFETCH(QString, localeName); QFETCH(bool, narrow); QFETCH(bool, longCaption);
        QFETCH(bool, largeFont);
        const QFont systemFont = QApplication::font();
        const auto restoreSystemFont = qScopeGuard([&] { if (largeFont) QApplication::setFont(systemFont); });
        if (largeFont) {
            QFont enlarged = systemFont;
            enlarged.setPixelSize(24);
            QApplication::setFont(enlarged);
        }
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(localeName)));
        LongGroupTranslation extra;
        if (longCaption) QVERIFY(QCoreApplication::installTranslator(&extra));
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(win);
        win->resize(narrow ? win->minimumWidth() : 1180, narrow ? 520 : 780);
        app.activate(QStringLiteral("chat"));
        QTRY_VERIFY(win->isExposed());
        auto *menu = win->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        auto *settings = win->findChild<QQuickItem *>(QStringLiteral("settingsMenuItem"));
        QQuickWindow *dialog = nullptr;
        QVERIFY(menu && settings);
        QVERIFY(!win->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")));
        menu->forceActiveFocus(Qt::TabFocusReason);
        QTest::keyClick(win, Qt::Key_Space);
        QTRY_VERIFY(settings->hasActiveFocus());
        auto *menuAccessibility = QAccessible::queryAccessibleInterface(settings);
        QVERIFY(menuAccessibility && menuAccessibility->role() == QAccessible::MenuItem);
        QCOMPARE(menuAccessibility->text(QAccessible::Name), QCoreApplication::translate("ChatWorkspace", "设置"));
        QVERIFY(menuAccessibility->state().focused && !menuAccessibility->state().disabled);
        QVERIFY(settings->window());
        QTest::keyClick(settings->window(), Qt::Key_Return);
        QTRY_VERIFY((dialog = win->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")))
                    && dialog != win && dialog->isVisible() && dialog->isExposed());
        QCOMPARE(dialog->transientParent(), win);
        QCOMPARE(dialog->modality(), Qt::WindowModal);
        QQuickItem *navigation = nullptr;
        QTRY_VERIFY((navigation = windowItem(dialog, QStringLiteral("settingsNavigation")))
                    && navigation->window() == dialog);
        auto *list = QAccessible::queryAccessibleInterface(navigation);
        QVERIFY(list && list->role() == QAccessible::List);
        QCOMPARE(list->text(QAccessible::Name), QCoreApplication::translate("WorkbenchSettings", "设置分区"));
        enum { Engine, Desktop, Remote, Extensions, Model, Data, Proxy, McpStdio, GroupCount };
        struct Page {
            const char *key;
            const char *title;
            const char *controlContext;
            const char *control;
            QAccessible::Role role;
        };
        static constexpr Page pages[] = {
            {"engine", "引擎连接", "WorkbenchSettings", "DSH 启动链接", QAccessible::EditableText},
            {"desktop", "桌面集成", "LegacyHistoryDialog", "旧版聊天归档", QAccessible::Button},
            {"remote", "远程设备", nullptr, nullptr, QAccessible::Grouping},
            {"extensions", "社区扩展", "KitSettings", "刷新扩展", QAccessible::Button},
            {"model", "模型请求", "ModelRequestSettingsPage", "输出上限", QAccessible::RadioButton},
            {"data", "数据目录", "DataDirectoryPage", "当前目录", QAccessible::EditableText},
            {"proxy", "连接代理", "ConnectionProxyPage", "直接连接", QAccessible::RadioButton},
            {"mcpStdio", "MCP stdio", "McpStdioPage", "读取本机 MCP 配置", QAccessible::Button},
        };
        static_assert(std::size(pages) == GroupCount);
        for (const auto &page : pages) {
            auto *section = windowItem(dialog, QStringLiteral("settingsSection_") + QLatin1String(page.key));
            QVERIFY2(section && section->window() == dialog, page.key);
            auto *group = QAccessible::queryAccessibleInterface(section);
            QVERIFY(group && group->role() == QAccessible::Grouping);
            QCOMPARE(group->text(QAccessible::Name), QCoreApplication::translate("WorkbenchSettings", page.title));
            QVERIFY2(!findVisualItem(section, [](QQuickItem *item) {
                auto *accessible = QAccessible::queryAccessibleInterface(item);
                return item->isVisible() && accessible && accessible->role() == QAccessible::Heading;
            }), page.key); // Only GXSettingsDialog owns a section heading, not the option delegate.
        }
        auto *firstCaption = windowItem(dialog, QStringLiteral("settingsNavigationLabel_engine"));
        QVERIFY(firstCaption);
        const auto leadingEdge = firstCaption->mapToItem(navigation, QPointF()).x();
        const auto checkPage = [&](int index) {
            const auto &page = pages[index];
            const QLatin1String key(page.key);
            QTRY_VERIFY(navigation->hasActiveFocus());
            QCOMPARE(dialog->property("selectedGroup").toString(), key);
            auto *entry = windowItem(dialog, QStringLiteral("settingsNavigation_") + key);
            QVERIFY(entry);
            QCOMPARE(entry->property("level").toInt(), 1);
            auto *accessible = QAccessible::queryAccessibleInterface(entry);
            QVERIFY(accessible && accessible->role() == QAccessible::ListItem && accessible->state().selected);
            QCOMPARE(accessible->text(QAccessible::Name), QCoreApplication::translate("WorkbenchSettings", page.title));
            auto *caption = windowItem(dialog, QStringLiteral("settingsNavigationLabel_") + key);
            QVERIFY(caption);
            QCOMPARE(caption->mapToItem(navigation, QPointF()).x(), leadingEdge);
            QCOMPARE(caption->property("text").toString(), accessible->text(QAccessible::Name));
            QString problem;
            QTRY_VERIFY2((problem = captionProblem(caption, dialog)).isEmpty(), qPrintable(problem));
            auto *groupHeading = windowItem(dialog, QStringLiteral("settingsHeading_") + key);
            QTRY_VERIFY2((problem = captionProblem(groupHeading, dialog)).isEmpty(), qPrintable(problem));
            auto *headingInterface = QAccessible::queryAccessibleInterface(groupHeading);
            QVERIFY(headingInterface);
            QCOMPARE(headingInterface->role(), QAccessible::Heading);
            QCOMPARE(headingInterface->text(QAccessible::Name), caption->property("text").toString());
            // A caption that fits stays on one line without taking space from the rule.
            const bool fits = groupHeading->implicitWidth() <= groupHeading->parentItem()->width() - 16;
            QVERIFY2(fits ? groupHeading->property("lineCount").toInt() == 1
                          : groupHeading->property("lineCount").toInt() > 1, page.key);
            if (longCaption && index == Extensions) QVERIFY(!fits);
            if (largeFont) QCOMPARE(groupHeading->property("font").value<QFont>().pixelSize(), 24);
            QVERIFY(groupHeading->width() <= groupHeading->implicitWidth() + 1);
            if (index == Extensions) {
                if (longCaption) {
                    QCOMPARE(caption->property("text").toString(), extra.translate("WorkbenchSettings", "社区扩展", nullptr, -1));
                    QVERIFY(caption->implicitWidth() > caption->width());
                    QVERIFY(caption->property("lineCount").toInt() > 1);
                } else if (localeName == QStringLiteral("fr_CA")) {
                    QCOMPARE(caption->property("text").toString(), QStringLiteral("Community extensions"));
                }
            }
        };
        const auto enterPage = [&](int index) {
            const auto &page = pages[index];
            QTest::keyClick(dialog, Qt::Key_Tab);
            QTRY_VERIFY(dialog->activeFocusItem() && dialog->activeFocusItem() != navigation);
            auto *section = windowItem(dialog, QStringLiteral("settingsSection_") + QLatin1String(page.key));
            QVERIFY(section);
            struct {
                const char *context;
                const char *name;
                QQuickItem *item = nullptr;
            } modelToggles[] = {{"SearchSettingsPage", "搜索授权"}, {"ChatComposer", "Enter 发送"}};
            if (index == Model) {
                // Offline account controls are disabled. Both following toggles expose CheckBox.
                for (auto &toggle : modelToggles) {
                    toggle.item = dialog->activeFocusItem();
                    QVERIFY(toggle.item && section->isAncestorOf(toggle.item) && toggle.item->isEnabled());
                    auto *accessible = QAccessible::queryAccessibleInterface(toggle.item);
                    QVERIFY(accessible);
                    QCOMPARE(accessible->role(), QAccessible::CheckBox);
                    QCOMPARE(accessible->text(QAccessible::Name), QCoreApplication::translate(toggle.context, toggle.name));
                    QString problem;
                    QTRY_VERIFY2((problem = itemBoundsProblem(toggle.item, dialog)).isEmpty(), qPrintable(problem));
                    QTest::keyClick(dialog, Qt::Key_Tab);
                }
            }
            auto *focus = dialog->activeFocusItem();
            QVERIFY(focus && (focus == section || section->isAncestorOf(focus)));
            QVERIFY(focus->isEnabled());
            auto *a = QAccessible::queryAccessibleInterface(focus);
            QVERIFY(a && a->role() == page.role);
            QCOMPARE(a->text(QAccessible::Name), page.control
                     ? QCoreApplication::translate(page.controlContext, page.control)
                     : QCoreApplication::translate("WorkbenchSettings", page.title));
            // Offline remote management has no enabled action. It must retain
            // focus in its real group, not jump into another group's editor.
            if (page.control) {
                QString problem;
                QTRY_VERIFY2((problem = itemBoundsProblem(focus, dialog)).isEmpty(), qPrintable(problem));
            } else {
                QCOMPARE(focus, section);
            }
            if (index == Data) {
                QVERIFY(a->state().readOnly && !a->state().editable);
                QTest::keyClick(dialog, Qt::Key_Tab);
                auto *editor = QAccessible::queryAccessibleInterface(dialog->activeFocusItem());
                QVERIFY(editor && editor->role() == QAccessible::EditableText && !editor->state().readOnly);
                QCOMPARE(editor->text(QAccessible::Name), QCoreApplication::translate("DataDirectoryPage", "新数据目录"));
                const bool exerciseFeedback = narrow && !longCaption;
                if (exerciseFeedback) QTest::keyClick(dialog, Qt::Key_X);
                QTest::keyClick(dialog, Qt::Key_Tab);
                auto *browse = QAccessible::queryAccessibleInterface(dialog->activeFocusItem());
                QVERIFY(browse && browse->role() == QAccessible::Button);
                QCOMPARE(browse->text(QAccessible::Name), QCoreApplication::translate("DataDirectoryPage", "浏览目录…"));
                if (exerciseFeedback) {
                    QTest::keyClick(dialog, Qt::Key_Tab);
                    auto *submit = dialog->activeFocusItem();
                    auto *submitRole = QAccessible::queryAccessibleInterface(submit);
                    QVERIFY(submitRole && submitRole->role() == QAccessible::Button);
                    QCOMPARE(submitRole->text(QAccessible::Name), QCoreApplication::translate("DataDirectoryPage", "切换桌面数据目录"));
                    QTest::keyClick(dialog, Qt::Key_Space);
                    const QString rejection = localeName == QStringLiteral("zh_CN")
                        ? QStringLiteral("请选择已存在的本地目录，不能使用相对路径或符号链接。")
                        : QStringLiteral("Choose an existing local folder using its absolute path. Symbolic links are not supported.");
                    QQuickItem *alert = nullptr;
                    QTRY_VERIFY((alert = findVisualItem(section, [&](QQuickItem *item) {
                        return item->property("text").toString() == rejection;
                    })) != nullptr);
                    auto *alertRole = QAccessible::queryAccessibleInterface(alert);
                    QVERIFY(alertRole && alertRole->role() == QAccessible::AlertMessage);
                    QCOMPARE(alertRole->text(QAccessible::Name), rejection);
                    auto *caption = submit->property("contentItem").value<QQuickItem *>();
                    QVERIFY(caption);
                    QString problem;
                    const auto feedbackFits = [&] {
                        problem = itemBoundsProblem(submit, dialog);
                        if (problem.isEmpty()) problem = captionProblem(caption, dialog);
                        if (problem.isEmpty()) problem = captionProblem(alert, dialog);
                        return problem.isEmpty();
                    };
                    // Also change the font after the rejection is already visible.
                    if (dataOnly) QVERIFY2(QTest::qWaitFor(feedbackFits), qPrintable(problem));
                    const QFont originalFont = QApplication::font();
                    const auto restoreFont = qScopeGuard([&] { QApplication::setFont(originalFont); });
                    const auto initialWidth = submit->implicitWidth();
                    QFont large = originalFont;
                    if (originalFont.pixelSize() > 0)
                        large.setPixelSize(qRound(originalFont.pixelSize() * 1.6));
                    else
                        large.setPointSizeF(qMax<qreal>(18.0, originalFont.pointSizeF() * 1.6));
                    QApplication::setFont(large);
                    QTRY_VERIFY(submit->implicitWidth() > initialWidth);
                    // Check both controls in the same layout pass. QTRY stops polling after
                    // any previous group failed in this row, before the queued reveal runs.
                    QVERIFY2(QTest::qWaitFor(feedbackFits), qPrintable(problem));
                    QCOMPARE(dialog->activeFocusItem(), submit);
                    QTest::keyClick(dialog, Qt::Key_Backtab);
                    QTRY_COMPARE(QAccessible::queryAccessibleInterface(dialog->activeFocusItem()), browse);
                }
                QTest::keyClick(dialog, Qt::Key_Backtab);
                QCOMPARE(QAccessible::queryAccessibleInterface(dialog->activeFocusItem()), editor);
                QTest::keyClick(dialog, Qt::Key_Backtab);
                QTRY_VERIFY(focus->hasActiveFocus());
            }
            if (index == Model) {
                for (auto it = std::rbegin(modelToggles); it != std::rend(modelToggles); ++it) {
                    QTest::keyClick(dialog, Qt::Key_Backtab);
                    QTRY_COMPARE(dialog->activeFocusItem(), it->item);
                }
            }
            QTest::keyClick(dialog, Qt::Key_Backtab);
            QTRY_VERIFY(navigation->hasActiveFocus());
        };
        if (dataOnly) {
            QTRY_VERIFY(navigation->hasActiveFocus());
            for (int index = 0; index < Data; ++index) QTest::keyClick(dialog, Qt::Key_Down);
            checkPage(Data);
            enterPage(Data);
            return;
        }
        for (int index = 0; index < GroupCount; ++index) {
            if (index) QTest::keyClick(dialog, Qt::Key_Down);
            checkPage(index);
            enterPage(index);
            // Returning from a deep field must also reveal the selected heading.
            QTest::keyClick(dialog, Qt::Key_Tab, Qt::ControlModifier);
            checkPage((index + 1) % GroupCount);
            QTest::keyClick(dialog, Qt::Key_Tab, Qt::ControlModifier | Qt::ShiftModifier);
            checkPage(index);
        }
        QTest::keyClick(dialog, Qt::Key_PageDown, Qt::ControlModifier);
        checkPage(Engine);
        QTest::keyClick(dialog, Qt::Key_PageUp, Qt::ControlModifier);
        checkPage(McpStdio);
        QTest::keyClick(dialog, Qt::Key_PageUp, Qt::ControlModifier);
        checkPage(Proxy);
        if (longCaption && largeFont) {
            const auto directory = qEnvironmentVariable("GXDE_SETTINGS_STRESS_CAPTURE");
            if (!directory.isEmpty()) {
                QVERIFY(QDir().mkpath(directory));
                QVERIFY(dialog->grabWindow().save(directory + QStringLiteral("/long-label-large-font-proxy.png")));
            }
        }
        QTest::keyClick(dialog, Qt::Key_Down); checkPage(McpStdio);
        QTest::keyClick(dialog, Qt::Key_Down); checkPage(Engine);
        QTest::keyClick(dialog, Qt::Key_Up); checkPage(McpStdio);
        QTest::keyClick(dialog, Qt::Key_Up); checkPage(Proxy);
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible());
        QTRY_VERIFY(menu->hasActiveFocus());
        QTRY_VERIFY(win->isActive());
    }

private slots:
    void workspaceExtensionNameUsesPackageAndTitle() {
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(QStringLiteral("zh_CN"))));
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        app.activate(QStringLiteral("chat"));
        auto *main = qobject_cast<QQuickWindow *>(app.qml.rootObjects().constFirst());
        QTRY_VERIFY(main && main->isExposed());
        emit app.extensions.pageRequested(QStringLiteral("plugins"));
        QQuickWindow *dialog = nullptr;
        QTRY_VERIFY((dialog = main->findChild<QQuickWindow *>(QStringLiteral("settingsDialog")))
                    && dialog->isExposed());
        auto *section = windowItem(dialog, QStringLiteral("settingsSection_extensions"));
        QVERIFY(section);
        auto row = [](const char *pkg, const QString &title) {
            return QJsonObject{{"pkg", QString::fromLatin1(pkg)}, {"title", title}, {"native", true}, {"state", "ok"}};
        };
        auto hasText = [section](const QString &value) {
            return findVisualItem(section, [&](QQuickItem *item) {
                return item->isVisible() && item->property("text").toString() == value;
            }) != nullptr;
        };
        const auto external = row("test-other", QStringLiteral("Workspace"));
        QVERIFY(app.extensions.ingestContributions({{"v", 1}, {"plugins", QJsonArray{
            row("gxde-plugin-workspace", QStringLiteral("Workspace")), external}}}));
        QTRY_VERIFY(hasText(QStringLiteral("工作区")) && hasText(QStringLiteral("Workspace")));
        QVERIFY(hasText(QStringLiteral("gxde-plugin-workspace · 可用")));
        QVERIFY(app.extensions.ingestContributions({{"v", 1}, {"plugins", QJsonArray{
            row("gxde-plugin-workspace", QStringLiteral("Custom workspace title")), external}}}));
        QTRY_VERIFY(hasText(QStringLiteral("Custom workspace title")) && !hasText(QStringLiteral("工作区")));
    }

    void localizedAbout_data()
    {
        QTest::addColumn<QString>("localeName");
        QTest::addColumn<QString>("licenseHeading");
        QTest::addColumn<bool>("chinese");
        QTest::newRow("english-language") << QStringLiteral("en_US") << QStringLiteral("License") << false;
        QTest::newRow("british-region") << QStringLiteral("en_GB") << QStringLiteral("Licence") << false;
        QTest::newRow("missing-region") << QStringLiteral("en_NZ") << QStringLiteral("License") << false;
        QTest::newRow("missing-language") << QStringLiteral("fr_CA") << QStringLiteral("License") << false;
        QTest::newRow("unknown-locale") << QStringLiteral("zz_ZZ") << QStringLiteral("License") << false;
        QTest::newRow("chinese") << QStringLiteral("zh_CN") << QStringLiteral("许可证") << true;
        QTest::newRow("chinese-region") << QStringLiteral("zh_HK") << QStringLiteral("许可证") << true;
    }
    void localizedAbout()
    {
        QFETCH(QString, localeName);
        QFETCH(QString, licenseHeading);
        QFETCH(bool, chinese);
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(localeName)));
        auto host = createShellHost();
        AppEnvironment environment(*host);
        QVERIFY(environment.load());
        auto *window = qobject_cast<QQuickWindow *>(environment.qml.rootObjects().first());
        QVERIFY(window);
        environment.activate(QStringLiteral("chat"));
        QTRY_VERIFY(window->isExposed());
        auto *opener = window->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        QVERIFY(opener);
        QCOMPARE(label(window, "connectionButton"), chinese ? QStringLiteral("连接 DSH") : QStringLiteral("Connect DSH"));
        openAbout(window, chinese ? QStringLiteral("关于") : QStringLiteral("About"));
        auto *dialog = window->findChild<QQuickWindow *>(QStringLiteral("aboutDialog"));
        QVERIFY(dialog && dialog != window);
        QCOMPARE(dialog->property("title").toString(), chinese ? QStringLiteral("关于 GXDE AIOS") : QStringLiteral("About GXDE AIOS"));
        QCOMPARE(label(dialog, "aboutLicenseHeading"), licenseHeading);
        QCOMPARE(label(dialog, "aboutApplicationVersion"),
                 (chinese ? QStringLiteral("应用版本：%1") : QStringLiteral("Application release: %1"))
                     .arg(QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE)));
        QCOMPARE(label(dialog, "aboutQtVersion"),
                 (chinese ? QStringLiteral("Qt 运行时：%1") : QStringLiteral("Qt runtime: %1")).arg(QString::fromLatin1(qVersion())));
        QCOMPARE(label(dialog, "aboutDshVersion"), chinese ? QStringLiteral("DSH 运行时：未知（未连接）")
                 : QStringLiteral("DSH runtime: Unknown (not connected)"));
        QCOMPARE(label(dialog, "aboutBridgeVersion"), chinese ? QStringLiteral("扩展桥接版本：未知")
                 : QStringLiteral("Extension bridge release: Unknown"));
        QCOMPARE(label(dialog, "aboutShellLicense"), chinese ? QStringLiteral("本版 GXDE AIOS 未声明应用许可证。")
                 : QStringLiteral("This release of GXDE AIOS does not declare an application license."));
        QCOMPARE(label(dialog, "aboutShellSource"), chinese ? QStringLiteral("本应用源码：https://github.com/jiwangyihao/gxde-aios-v3")
                 : QStringLiteral("Source for this application: https://github.com/jiwangyihao/gxde-aios-v3"));
        QCOMPARE(label(dialog, "aboutLegacyHeading"), chinese ? QStringLiteral("旧版参考：gxde-ai-see")
                 : QStringLiteral("Legacy reference: gxde-ai-see"));
        QCOMPARE(label(dialog, "aboutLegacyReference"), QStringLiteral("© 2026 GXDE OS Team · GPL-3.0-or-later"));
        capture(dialog, localeName);
        auto *close = windowItem(dialog, QStringLiteral("aboutCloseButton"));
        QVERIFY(close && close->isVisible() && close->window() == dialog);
        QTRY_VERIFY(close->hasActiveFocus());
        QCOMPARE(close->property("text").toString(), chinese ? QStringLiteral("关闭") : QStringLiteral("Close"));
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible());
        QTRY_VERIFY2_WITH_TIMEOUT(opener->hasActiveFocus(), qPrintable(QStringLiteral("owner active=%1 focus=%2 native focus=%3")
            .arg(window->isActive()).arg(window->activeFocusItem() ? window->activeFocusItem()->objectName() : QStringLiteral("none"))
            .arg(QGuiApplication::focusWindow() ? QGuiApplication::focusWindow()->objectName() : QStringLiteral("none"))), 2000);
        openAbout(window);
        QTRY_VERIFY(close->hasActiveFocus());
        QTest::keyClick(dialog, Qt::Key_Return);
        QTRY_VERIFY(!dialog->isVisible());
        QTRY_VERIFY(opener->hasActiveFocus());

        openAbout(window);
        auto *source = windowItem(dialog, QStringLiteral("aboutUpstreamSource"));
        QVERIFY(source && source->window() == dialog);
        QCOMPARE(source->property("text").toString(), chinese
                 ? QStringLiteral("旧版参考源码：github.com/GXDE-OS/gxde-ai-see")
                 : QStringLiteral("Legacy reference source: github.com/GXDE-OS/gxde-ai-see"));
        QSignalSpy external(dialog, SIGNAL(openExternalRequested(QUrl)));
        QVERIFY(external.isValid());
        QTest::keyClick(dialog, Qt::Key_Backtab);
        QTRY_VERIFY(source->hasActiveFocus());
        QString problem;
        QTRY_VERIFY2((problem = itemBoundsProblem(source, dialog)).isEmpty(), qPrintable(problem));
        QTest::keyClick(dialog, Qt::Key_Space);
        QCOMPARE(external.size(), 1);
        QCOMPARE(external.first().first().toUrl(), QUrl(QStringLiteral("https://github.com/GXDE-OS/gxde-ai-see")));
        const auto findConfirmation = [&]() -> QQuickWindow * {
            for (auto *candidate : QGuiApplication::topLevelWindows())
                if (candidate->transientParent() == dialog && candidate->isVisible())
                    return qobject_cast<QQuickWindow *>(candidate);
            return nullptr;
        };
        QQuickWindow *confirmation = nullptr;
        QTRY_VERIFY((confirmation = findConfirmation()));
        QTRY_VERIFY(confirmation->isExposed() && confirmation->isActive());
        QTest::keyClick(confirmation, Qt::Key_Escape);
        QTRY_VERIFY_WITH_TIMEOUT(!confirmation->isVisible(), 2000);
        QTRY_VERIFY_WITH_TIMEOUT(source->hasActiveFocus(), 2000);
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTRY_VERIFY(close->hasActiveFocus());
        QTest::keyClick(dialog, Qt::Key_Return);
        QTRY_VERIFY(!dialog->isVisible());
        QTRY_VERIFY(opener->hasActiveFocus());
    }
    void onlineQuestionAwaitsFollow()
    {
        AboutPeer peer;
        peer.sessionItems = {QJsonObject{{"sessionId", "s"}, {"agentAvailable", true}}};
        QVERIFY(peer.start());
        DshTransport transport;
        ChatEngine chat(&transport);
        transport.login(peer.launch());
        QTRY_VERIFY(chat.connected() && chat.selectedSession() && !peer.eventsStream.isEmpty() && !peer.followStream.isEmpty());
        auto *session = chat.selectedSession();
        QCOMPARE(session->sessionId(), QStringLiteral("s"));
        const auto epoch = chat.connectionEpoch();
        const QJsonArray questions{QJsonObject{{"id", "note"}, {"question", "Your answer?"}}};
        peer.sendItem(peer.eventsStream, {{"type", "waterfall"}, {"event", "user-questions/request"},
            {"eventId", "question-1"}, {"agentId", "s"}, {"request", QJsonObject{{"questions", questions}}}});
        QTRY_COMPARE(session->pendingRequests().size(), 1);
        QVERIFY(!session->ready());

        QQmlEngine qml;
        QQmlComponent component(&qml);
        component.setData(R"(
            import QtQuick
            import Gxde.Desktop
            ChatRequestCard {
                required property var liveSession
                width: 500
                session: liveSession
                request: session.pendingRequests[0] || ({})
                draft: ChatDraft { session: liveSession }
                Component.onCompleted: draft.setAnswer(request.eventId, "note", {selected: [], custom: "retained"})
            })", QUrl());
        QQuickWindow window;
        window.resize(540, 440);
        std::unique_ptr<QObject> card(component.createWithInitialProperties({{"liveSession", QVariant::fromValue(session)}}));
        QVERIFY2(card, qPrintable(component.errorString()));
        auto *item = qobject_cast<QQuickItem *>(card.get());
        QVERIFY(item);
        item->setParentItem(window.contentItem());
        window.show();
        QTRY_VERIFY(window.isExposed());
        auto *hint = item->findChild<QQuickItem *>("answerHint");
        auto *send = item->findChild<QQuickItem *>("submitAnswers");
        QVERIFY(hint && send && hint->isVisible() && hint->width() > 0 && hint->height() > 0);
        QCOMPARE(hint->property("text").toString(), QStringLiteral("连接恢复后可提交"));
        QVERIFY(item->property("allAnswered").toBool() && !send->isEnabled());
        QCOMPARE(peer.sockets.size(), 1);
        QCOMPARE(peer.sockets.first()->state(), QAbstractSocket::ConnectedState);
        QVERIFY(chat.connected());
        const auto center = send->mapToScene(send->boundingRect().center()).toPoint();
        QVERIFY(QRect(QPoint(), window.size()).contains(center));
        QTest::mouseClick(&window, Qt::LeftButton, Qt::NoModifier, center);
        QVariant owner, accepted;
        QVERIFY(QMetaObject::invokeMethod(item, "questionOwner", Q_RETURN_ARG(QVariant, owner)));
        QVERIFY(QMetaObject::invokeMethod(item, "submitAnswers", Q_RETURN_ARG(QVariant, accepted), Q_ARG(QVariant, owner)));
        QVERIFY(!accepted.toBool());
        QCOMPARE(peer.answers.size(), 0);

        peer.sendItem(peer.followStream, {{"type", "snapshot"}, {"header", QJsonObject{{"id", "s"}}},
                                         {"cursor", -1}, {"records", QJsonArray{}}});
        QTRY_VERIFY(session->ready() && send->isEnabled());
        QCOMPARE(hint->property("text").toString(), QStringLiteral("待提交"));
        QCOMPARE(chat.connectionEpoch(), epoch);
        QCOMPARE(peer.sockets.size(), 1);
        QCOMPARE(peer.answers.size(), 0); // Synchronization alone does not submit the retained answer.
        QTest::mouseClick(&window, Qt::LeftButton, Qt::NoModifier, send->mapToScene(send->boundingRect().center()).toPoint());
        QTRY_COMPARE(peer.answers.size(), 1);
        QCOMPARE(peer.answers.first().value("eventId").toString(), QStringLiteral("question-1"));
    }

    void approvalHeldKeysAndAccessibleActivation_data()
    {
        QTest::addColumn<bool>("accessible");
        QTest::newRow("fresh-key-press") << false;
        QTest::newRow("click-only-accessibility") << true;
    }

    void approvalHeldKeysAndAccessibleActivation()
    {
        QFETCH(bool, accessible);
        AboutPeer peer;
        peer.sessionItems = {QJsonObject{{"sessionId", "s"}, {"agentAvailable", true}}};
        QVERIFY(peer.start());
        DshTransport transport;
        ChatEngine chat(&transport);
        transport.login(peer.launch());
        QTRY_VERIFY(chat.connected() && chat.selectedSession() && !peer.eventsStream.isEmpty() && !peer.followStream.isEmpty());
        auto *session = chat.selectedSession();
        peer.sendItem(peer.eventsStream, {{"type", "waterfall"}, {"event", "approval/request"},
            {"eventId", "approval-1"}, {"agentId", "s"},
            {"request", QJsonObject{{"toolName", "read_file"}, {"callId", "call-1"}}}});
        peer.sendItem(peer.followStream, {{"type", "snapshot"}, {"header", QJsonObject{{"id", "s"}}},
                                         {"cursor", -1}, {"records", QJsonArray{}}});
        QTRY_VERIFY(session->ready() && session->pendingRequests().size() == 1);

        QQmlEngine qml;
        QQmlComponent component(&qml);
        component.setData(R"(
            import QtQuick
            import Gxde.Desktop
            ChatRequestCard {
                required property var liveSession
                width: 500
                session: liveSession
                notificationTarget: true
                request: session.pendingRequests[0] || ({})
                draft: ChatDraft { session: liveSession }
            })", QUrl());
        QQuickWindow window;
        window.resize(540, 440);
        std::unique_ptr<QObject> card(component.createWithInitialProperties({{"liveSession", QVariant::fromValue(session)}}));
        QVERIFY2(card, qPrintable(component.errorString()));
        auto *item = qobject_cast<QQuickItem *>(card.get());
        QVERIFY(item);
        item->setParentItem(window.contentItem());
        window.show();
        window.requestActivate();
        QTRY_VERIFY(window.isExposed());
        auto *heading = item->findChild<QQuickItem *>("notifiedApprovalHeading");
        QVERIFY(heading && heading->isVisible());
        QCOMPARE(heading->property("text").toString(), QStringLiteral("查看审批请求"));
        QVERIFY(QMetaObject::invokeMethod(item, "focusNotifiedApproval"));
        QTRY_VERIFY(heading->hasActiveFocus());
        {
            const bool wasActive = QAccessible::isActive();
            const auto restore = qScopeGuard([wasActive] { QAccessible::setActive(wasActive); });
            QAccessible::setActive(true);
            auto *accessibleHeading = QAccessible::queryAccessibleInterface(heading);
            QVERIFY(accessibleHeading);
            QCOMPARE(accessibleHeading->text(QAccessible::Name), QStringLiteral("查看审批请求"));
            QCOMPARE(accessibleHeading->text(QAccessible::Description), QStringLiteral("会话：s；请求：approval-1"));
        }
        QTest::keyClick(&window, Qt::Key_Return);
        QTest::keyClick(&window, Qt::Key_Space);
        QCOMPARE(peer.answers.size(), 0);
        auto *allow = item->findChild<QQuickItem *>("approvalAllow");
        QVERIFY(allow && allow->isEnabled());
        allow->forceActiveFocus(Qt::TabFocusReason);
        QTRY_VERIFY(allow->hasActiveFocus());
        QTest::keyPress(&window, Qt::Key_Space);
        QVERIFY(allow->property("pressed").toBool());
        const auto repeat = [&window](QEvent::Type type) {
            QKeyEvent event(type, Qt::Key_Space, Qt::NoModifier, QStringLiteral(" "), true);
            QCoreApplication::sendEvent(&window, &event);
        };
        repeat(QEvent::KeyPress);
        repeat(QEvent::KeyRelease);
        QCOMPARE(session->pendingRequests().first().toMap().value("state").toString(), QStringLiteral("pending"));
        QTest::qWait(20);
        QCOMPARE(peer.answers.size(), 0);

        // Keep the physical key and original card alive across an owner-intent boundary.
        chat.selectSession({});
        chat.selectSession("s");
        repeat(QEvent::KeyPress);
        repeat(QEvent::KeyRelease);
        QTest::keyRelease(&window, Qt::Key_Space);
        QCOMPARE(session->pendingRequests().first().toMap().value("state").toString(), QStringLiteral("pending"));
        QTest::qWait(20);
        QCOMPARE(peer.answers.size(), 0);
        QVERIFY(allow->isEnabled());
        if (accessible) {
            // The isolated offscreen test has no screen reader to activate Qt Quick's accessible objects.
            const bool wasActive = QAccessible::isActive();
            const auto restoreAccessibility = qScopeGuard([wasActive] { QAccessible::setActive(wasActive); });
            QAccessible::setActive(true);
            auto *interface = QAccessible::queryAccessibleInterface(allow);
            QVERIFY(interface && interface->actionInterface());
            interface->actionInterface()->doAction(QAccessibleActionInterface::pressAction());
        } else QTest::keyClick(&window, Qt::Key_Space);
        QTRY_COMPARE(peer.answers.size(), 1);
        QCOMPARE(peer.answers.first().value("eventId").toString(), QStringLiteral("approval-1"));
        QCOMPARE(peer.answers.first().value("outcome").toObject().value("value").toString(), QStringLiteral("allowed-once"));
    }

    void connectedMetadataAndInvalidation()
    {
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(QStringLiteral("en_GB"))));
        AboutPeer peer;
        QVERIFY(peer.start());
        auto host = createShellHost();
        AppEnvironment environment(*host);
        QVERIFY(environment.load());
        auto *window = qobject_cast<QQuickWindow *>(environment.qml.rootObjects().first());
        QVERIFY(window);
        environment.activate(QStringLiteral("chat"));
        QTRY_VERIFY(window->isExposed());
        openAbout(window);
        auto *dialog = window->findChild<QQuickWindow *>(QStringLiteral("aboutDialog"));
        QVERIFY(dialog);
        environment.transport.login(peer.launch());
        QTRY_VERIFY_WITH_TIMEOUT(environment.chat.connected(), 2500);
        QTRY_COMPARE_WITH_TIMEOUT(label(dialog, "aboutBridgeVersion"),
            QStringLiteral("Extension bridge release: 7.8.9+private-peer"), 2500);
        QCOMPARE(label(dialog, "aboutApplicationVersion"),
            QStringLiteral("Application release: ") + QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE));
        QCOMPARE(label(dialog, "aboutQtVersion"), QStringLiteral("Qt runtime: ") + QString::fromLatin1(qVersion()));
        const auto connected = QStringLiteral("DSH runtime: Unknown (connected)");
        QCOMPARE(label(dialog, "aboutDshVersion"), connected);
        capture(dialog, QStringLiteral("connected-private-wire-peer"));

        // A blank release must not produce a label with an empty value.
        const auto unknownBridge = QStringLiteral("Extension bridge release: Unknown");
        peer.advertisedBridge = QStringLiteral(" \t ");
        environment.extensions.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(label(dialog, "aboutBridgeVersion"), unknownBridge, 2500);
        // A protocol number is not a bridge release either.
        peer.advertisedBridge = 1;
        environment.extensions.refresh();
        QTRY_VERIFY_WITH_TIMEOUT(!environment.extensions.busy(), 2500);
        QCOMPARE(label(dialog, "aboutBridgeVersion"), unknownBridge);
        QCOMPARE(label(dialog, "aboutDshVersion"), connected);
        peer.advertisedBridge = QStringLiteral("8.0.1+private-peer");
        environment.extensions.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(label(dialog, "aboutBridgeVersion"),
            QStringLiteral("Extension bridge release: 8.0.1+private-peer"), 2500);
        peer.unavailable = true;
        environment.extensions.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(label(dialog, "aboutBridgeVersion"), unknownBridge, 2500);
        QCOMPARE(label(dialog, "aboutDshVersion"), connected);
        capture(dialog, QStringLiteral("connected-bridge-unavailable"));

        peer.unavailable = false;
        peer.advertisedBridge = QJsonValue(QJsonValue::Undefined);
        environment.transport.logout();
        QCOMPARE(label(dialog, "aboutDshVersion"), QStringLiteral("DSH runtime: Unknown (not connected)"));
        QCOMPARE(label(dialog, "aboutBridgeVersion"), unknownBridge);
        environment.transport.login(peer.launch());
        QTRY_VERIFY_WITH_TIMEOUT(environment.chat.connected(), 2500);
        QTRY_VERIFY_WITH_TIMEOUT(!environment.extensions.busy(), 2500);
        QCOMPARE(label(dialog, "aboutBridgeVersion"), unknownBridge);
        QCOMPARE(label(dialog, "aboutDshVersion"), connected);
        capture(dialog, QStringLiteral("connected-no-releases-advertised"));
        environment.transport.logout();
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible());
        auto *opener = window->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        QVERIFY(opener);
        QTRY_VERIFY(opener->hasActiveFocus());
    }
};

int main(int argc, char **argv)
{
    // This executable never borrows an operator display, home, bus or credentials.
    QTemporaryDir privateHome;
    if (!privateHome.isValid()) return 1;
    for (const char *name : {"HOME", "USERPROFILE", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                             "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_DIRS", "XDG_DATA_DIRS"}) {
        const QString path = privateHome.filePath(QString::fromLatin1(name));
        if (!QDir().mkpath(path) || !QFile::setPermissions(path, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner)) return 1;
        qputenv(name, path.toUtf8());
    }
    const auto privateBus = ("unix:path=" + privateHome.filePath("unavailable-bus")).toUtf8();
    qputenv("DBUS_SESSION_BUS_ADDRESS", privateBus);
    qputenv("DBUS_SYSTEM_BUS_ADDRESS", privateBus);
    for (const char *name : {"DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "GXDE_DSH_LAUNCH_URL", "DSH_HOME"}) qunsetenv(name);
    qputenv("QT_QPA_PLATFORM", "offscreen");
    qputenv("QT_QUICK_BACKEND", "software");
    qputenv("QT_QUICK_CONTROLS_STYLE", "QtQuick.Controls.Gxde");
    QSettings::setDefaultFormat(QSettings::IniFormat);
    for (auto scope : {QSettings::UserScope, QSettings::SystemScope})
        QSettings::setPath(QSettings::IniFormat, scope, qEnvironmentVariable("XDG_CONFIG_HOME"));
    QApplication app(argc, argv);
    QCoreApplication::setOrganizationName("GXDE-About-Test");
    QCoreApplication::setApplicationName("private-about-localization");
    QCoreApplication::setApplicationVersion(QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE));
    QNetworkProxy::setApplicationProxy(QNetworkProxy(QNetworkProxy::NoProxy));
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");
    QQuickStyle::setFallbackStyle("Basic");
    AboutLocalizationTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "tst_about_localization.moc"
