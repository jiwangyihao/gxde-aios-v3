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
#include <QNetworkProxy>
#include <QPointer>
#include <QQmlComponent>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSaveFile>
#include <QSettings>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTest>
#include <QUrlQuery>
#include <QWebSocket>
#include <QWebSocketServer>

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

QString label(QQuickWindow *window, const char *name)
{
    auto *item = window->findChild<QObject *>(QString::fromLatin1(name));
    return item ? item->property("text").toString() : QString{};
}

// A real translation lookup exercises a caption wider than the narrow tab viewport.
class LongTabTranslation final : public QTranslator {
public:
    bool isEmpty() const override { return false; }
    QString translate(const char *context, const char *source, const char *, int) const override {
        if (qstrcmp(context, "Main") == 0 && qstrcmp(source, "社区扩展") == 0)
            return QStringLiteral("Extensions de la communauté — options d’accessibilité et de personnalisation "
                                  "des extensions installées dans cet espace de travail");
        return {};
    }
};

QString tabCaptionProblem(QQuickItem *tab, QQuickItem *bar, QQuickWindow *window)
{
    // The accessibility name still contains the whole string when the painted label is clipped.
    QList<QQuickItem *> pending{tab};
    while (!pending.isEmpty()) {
        auto *item = pending.takeLast();
        pending.append(item->childItems());
        if (!item->isVisible() || !item->property("truncated").isValid()
            || item->property("text").toString() != tab->property("text").toString()) continue;
        if (item->property("truncated").toBool() || item->width() <= 0 || item->height() <= 0
            || item->property("contentHeight").toReal() > item->height() + 0.5)
            return QStringLiteral("%1: text area %2x%3, painted height %4, truncated %5")
                .arg(tab->objectName()).arg(item->width()).arg(item->height())
                .arg(item->property("contentHeight").toReal()).arg(item->property("truncated").toBool());
        for (auto *ancestor = item->parentItem(); ancestor; ancestor = ancestor->parentItem()) {
            const auto bounds = item->mapRectToItem(ancestor, item->boundingRect());
            if ((ancestor == bar || ancestor->clip())
                && !ancestor->boundingRect().adjusted(-0.5, -0.5, 0.5, 0.5).contains(bounds))
                return QStringLiteral("%1: label %2 outside %3 %4; contentX %5")
                    .arg(tab->objectName(), QDebug::toString(bounds), ancestor->metaObject()->className(),
                         QDebug::toString(ancestor->boundingRect()),
                         bar->property("contentItem").value<QQuickItem *>()->property("contentX").toString());
        }
        const auto bounds = item->mapRectToScene(item->boundingRect());
        if (!QRectF(QPointF(), window->size()).contains(bounds))
            return QStringLiteral("%1: label %2 outside window %3").arg(tab->objectName(), QDebug::toString(bounds), QDebug::toString(window->size()));
        return {};
    }
    return tab->objectName() + QStringLiteral(": painted caption missing");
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
        auto *accessible = QAccessible::queryAccessibleInterface(item);
        QVERIFY(accessible);
        QCOMPARE(accessible->role(), QAccessible::MenuItem);
        if (!expectedName.isEmpty())
            QCOMPARE(accessible->text(QAccessible::Name), expectedName);
        for (int remaining = menu->property("count").toInt(); !item->hasActiveFocus() && remaining > 0; --remaining)
            QTest::keyClick(window, Qt::Key_Down);
        QTRY_VERIFY(item->hasActiveFocus());
        QTest::keyClick(window, Qt::Key_Space);
        QTRY_VERIFY(!menu->property("visible").toBool());
        auto *dialog = window->findChild<QObject *>(QStringLiteral("aboutDialog"));
        QVERIFY(dialog);
        QTRY_VERIFY(dialog->property("opened").toBool());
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
                            {"qtRuntime", QString::fromLatin1(qVersion())}};
        for (const char *field : {"aboutApplicationVersion", "aboutQtVersion", "aboutDshVersion", "aboutBridgeVersion",
                                  "aboutLicenseHeading", "aboutShellLicense", "aboutShellSource", "aboutLegacyReference"})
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
        QVERIFY(menu && settings);
        menu->forceActiveFocus(Qt::TabFocusReason);
        QTest::keyClick(win, Qt::Key_Space);
        QTRY_VERIFY(settings->hasActiveFocus());
        QTest::keyClick(win, Qt::Key_Return);

        // An authenticated external engine is usable, but the local Stop and Restart controls cannot act on it.
        app.transport.login(peer.launch());
        QTRY_VERIFY(app.chat.connected());
        const QString owner = chinese ? QStringLiteral("工作台未启动此引擎。要停止或重启外部引擎，请回到启动它的终端或应用。")
            : QStringLiteral("The workspace did not start this engine. To stop or restart an external engine, use the terminal or app that started it.");
        const auto visibleOwner = [&] {
            for (auto *item : win->findChildren<QQuickItem *>())
                if (item->isVisible() && item->width() > 0 && item->height() > 0 && item->property("text").toString() == owner) return true;
            return false;
        };
        QTRY_VERIFY2(visibleOwner(), qPrintable(app.ownedEngine.statusText()));
        for (const auto name : {"ownedEngineStop", "ownedEngineRestart"}) {
            auto *button = win->findChild<QQuickItem *>(QString::fromLatin1(name));
            QVERIFY(button && !button->isEnabled());
        }
        app.transport.logout();
        QTest::keyClick(win, Qt::Key_Escape);
        app.activate(QStringLiteral("portal"));
        QQuickWindow *portal = nullptr;
        for (QWindow *window : QGuiApplication::allWindows())
            if (window->objectName() == QStringLiteral("portalWindow")) portal = qobject_cast<QQuickWindow *>(window);
        QVERIFY(portal);
        QTRY_VERIFY(portal->isExposed());
        const auto previous = app.desk.items();
        QVERIFY(!app.desk.addAttachments({QVariantMap{{"text", "private test note"}}}));
        const QString refusal = chinese ? QStringLiteral("本机暂存服务尚未就绪，请连接本机服务后刷新暂存区。")
            : QStringLiteral("Local staging is not ready. Connect to the local service, then refresh staging.");
        auto *notice = portal->findChild<QQuickItem *>(QStringLiteral("deskRetentionStatus"));
        QVERIFY(notice);
        QTRY_VERIFY(notice->isVisible() && notice->width() > 0 && notice->height() > 0);
        QTRY_COMPARE(notice->property("text").toString(), refusal);
        // Exercise the actual draft dialog: the service reason has no prefix, the dialog adds it exactly once.
        auto *add = portal->findChild<QQuickItem *>(QStringLiteral("deskAddText"));
        auto *editor = portal->findChild<QQuickItem *>(QStringLiteral("deskNewText"));
        auto *save = portal->findChild<QQuickItem *>(QStringLiteral("deskSaveText"));
        auto *feedback = portal->findChild<QQuickItem *>(QStringLiteral("deskTextSaveError"));
        auto *refresh = portal->findChild<QQuickItem *>(QStringLiteral("deskRefreshTextStaging"));
        QVERIFY(add && editor && save && feedback && refresh);
        auto click = [portal](QQuickItem *item) {
            const auto center = item->mapToScene(QPointF(item->width() / 2, item->height() / 2));
            QTest::mouseClick(portal, Qt::LeftButton, Qt::NoModifier, center.toPoint());
        };
        click(add);
        QTRY_VERIFY(editor->isVisible() && editor->hasActiveFocus());
        QTest::keyClick(portal, Qt::Key_A);
        QTRY_VERIFY(save->isEnabled());
        click(save);
        const QString prefix = chinese ? QStringLiteral("未提交。") : QStringLiteral("Not submitted. ");
        QTRY_VERIFY(feedback->isVisible());
        QTRY_COMPARE(feedback->property("text").toString(), prefix + refusal);
        QVERIFY(refresh->isVisible());
        QCOMPARE(refresh->property("text").toString(), chinese ? QStringLiteral("刷新暂存区") : QStringLiteral("Refresh staging"));
        QCOMPARE(app.desk.items(), previous);
        QVERIFY(!app.ownedEngine.hasProcess());
    }
    void settingsTabNavigation_data()
    {
        QTest::addColumn<QString>("localeName");
        QTest::addColumn<bool>("narrow");
        QTest::addColumn<bool>("longCaption");
        QTest::newRow("fr_CA-wide") << QStringLiteral("fr_CA") << false << false;
        QTest::newRow("fr_CA-narrow") << QStringLiteral("fr_CA") << true << false;
        QTest::newRow("zh_CN-wide") << QStringLiteral("zh_CN") << false << false;
        QTest::newRow("zh_CN-narrow") << QStringLiteral("zh_CN") << true << false;
        QTest::newRow("long-translation-narrow") << QStringLiteral("fr_CA") << true << true;
    }

    void settingsTabNavigation()
    {
        QFETCH(QString, localeName); QFETCH(bool, narrow); QFETCH(bool, longCaption);
        DesktopTranslations translations;
        QVERIFY(translations.install(QLocale(localeName)));
        LongTabTranslation extra;
        if (longCaption) QVERIFY(QCoreApplication::installTranslator(&extra));
        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *win = qobject_cast<QQuickWindow *>(app.qml.rootObjects().first());
        QVERIFY(win);
        if (narrow) win->resize(win->minimumWidth(), win->height());
        app.activate(QStringLiteral("chat"));
        QTRY_VERIFY(win->isExposed());
        auto *menu = win->findChild<QQuickItem *>(QStringLiteral("desktopMenuButton"));
        auto *settings = win->findChild<QQuickItem *>(QStringLiteral("settingsMenuItem"));
        auto *bar = win->findChild<QQuickItem *>(QStringLiteral("settingsTabs"));
        QVERIFY(menu && settings && bar);
        menu->forceActiveFocus(Qt::TabFocusReason);
        QTest::keyClick(win, Qt::Key_Space);
        QTRY_VERIFY(settings->hasActiveFocus());
        QTest::keyClick(win, Qt::Key_Return);
        const char *tabs[] = {"engineSettingsTab", "remoteSettingsTab", "extensionsSettingsTab",
                              "modelSettingsTab", "dataSettingsTab", "proxySettingsTab"};
        const char *contexts[] = {"Main", "RemotePanel", "KitSettings", "ModelRequestSettingsPage", "DataDirectoryPage", "ConnectionProxyPage"};
        const char *titles[] = {"连接到 DSH", "Remote access", "Extensions", "模型请求参数", "桌面数据目录", "桌面到 DSH 的连接代理"};
        const auto checkPage = [&](int index) {
            auto *tab = win->findChild<QQuickItem *>(QString::fromLatin1(tabs[index]));
            QVERIFY(tab);
            QTRY_VERIFY(tab->hasActiveFocus() && tab->property("checked").toBool());
            QCOMPARE(bar->property("currentIndex").toInt(), index);
            auto *accessible = QAccessible::queryAccessibleInterface(tab);
            QVERIFY(accessible && accessible->role() == QAccessible::PageTab && accessible->state().selected);
            QCOMPARE(accessible->text(QAccessible::Name), tab->property("text").toString());
            QString problem;
            QTRY_VERIFY2((problem = tabCaptionProblem(tab, bar, win)).isEmpty(), qPrintable(problem));
            const auto heading = QCoreApplication::translate(contexts[index], titles[index]);
            const auto headingVisible = [&] {
                for (auto *item : win->findChildren<QQuickItem *>()) {
                    if (item->isVisible() && item->property("text").toString() == heading) {
                        auto *a = QAccessible::queryAccessibleInterface(item);
                        if (a && a->role() == QAccessible::Heading) return true;
                    }
                }
                return false;
            };
            QTRY_VERIFY2(headingVisible(), qPrintable(heading));
        };
        checkPage(0);
        if (!narrow) {
            // Shorter neighbors must not steal space from the English fallback on a wide window.
            for (const auto *id : tabs) {
                auto *item = win->findChild<QQuickItem *>(QString::fromLatin1(id));
                QVERIFY(item);
                QString problem;
                QTRY_VERIFY2((problem = tabCaptionProblem(item, bar, win)).isEmpty(), qPrintable(problem));
            }
        }
        for (int index = 1; index < 6; ++index) {
            QTest::keyClick(win, Qt::Key_Right); checkPage(index);
            if (index == 4) {
                // Enter the active page without invoking a directory picker or changing a setting.
                const auto fieldFocused = [&] {
                    auto *focus = win->activeFocusItem();
                    auto *a = focus ? QAccessible::queryAccessibleInterface(focus) : nullptr;
                    return a && a->role() == QAccessible::EditableText
                        && a->text(QAccessible::Name) == QCoreApplication::translate("DataDirectoryPage", "新数据目录");
                };
                int steps = 0;
                while (!fieldFocused() && steps < 3) { QTest::keyClick(win, Qt::Key_Tab); ++steps; }
                QVERIFY(fieldFocused());
                while (steps-- > 0) QTest::keyClick(win, Qt::Key_Backtab);
                checkPage(index);
            }
            if (index == 2) {
                auto *item = win->activeFocusItem(); QVERIFY(item);
                if (longCaption) {
                    QCOMPARE(item->property("text").toString(), extra.translate("Main", "社区扩展", nullptr, -1));
                    QVERIFY(item->implicitWidth() > bar->property("availableWidth").toReal());
                } else if (localeName == QStringLiteral("fr_CA")) {
                    QCOMPARE(item->property("text").toString(), QStringLiteral("Community extensions"));
                }
            }
        }
        QTest::keyClick(win, Qt::Key_Right); checkPage(0);
        QTest::keyClick(win, Qt::Key_Left); checkPage(5);
        QTest::keyClick(win, Qt::Key_Escape);
        QTRY_VERIFY(menu->hasActiveFocus());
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
        auto *dialog = window->findChild<QObject *>(QStringLiteral("aboutDialog"));
        QVERIFY(dialog);
        QCOMPARE(dialog->property("title").toString(), chinese ? QStringLiteral("关于 GXDE AIOS") : QStringLiteral("About GXDE AIOS"));
        QCOMPARE(label(window, "aboutLicenseHeading"), licenseHeading);
        QCOMPARE(label(window, "aboutApplicationVersion"),
                 (chinese ? QStringLiteral("应用版本：%1") : QStringLiteral("Application release: %1"))
                     .arg(QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE)));
        QCOMPARE(label(window, "aboutQtVersion"),
                 (chinese ? QStringLiteral("Qt 运行时：%1") : QStringLiteral("Qt runtime: %1")).arg(QString::fromLatin1(qVersion())));
        QCOMPARE(label(window, "aboutDshVersion"), chinese ? QStringLiteral("DSH 运行时：未知（未连接）")
                 : QStringLiteral("DSH runtime: Unknown (not connected)"));
        QCOMPARE(label(window, "aboutBridgeVersion"), chinese ? QStringLiteral("扩展桥接版本：未知")
                 : QStringLiteral("Extension bridge release: Unknown"));
        QCOMPARE(label(window, "aboutShellLicense"), chinese ? QStringLiteral("当前应用尚未声明许可证。")
                 : QStringLiteral("This application has not declared a license."));
        QCOMPARE(label(window, "aboutShellSource"), chinese
                 ? QStringLiteral("项目源码：https://github.com/jiwangyihao/gxde-aios-v3")
                 : QStringLiteral("Project source: https://github.com/jiwangyihao/gxde-aios-v3"));
        QCOMPARE(label(window, "aboutLegacyReference"), chinese
                 ? QStringLiteral("旧版参考项目：gxde-ai-see（GXDE OS Team，GPL-3.0-or-later）。")
                 : QStringLiteral("Legacy reference project: gxde-ai-see (GXDE OS Team, GPL-3.0-or-later)."));
        capture(window, localeName);
        auto *close = window->findChild<QQuickItem *>(QStringLiteral("aboutCloseButton"));
        QVERIFY(close && close->isVisible());
        QTRY_VERIFY(close->hasActiveFocus());
        QCOMPARE(close->property("text").toString(), chinese ? QStringLiteral("关闭") : QStringLiteral("Close"));
        QTest::keyClick(window, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->property("visible").toBool());
        QTRY_VERIFY(opener->hasActiveFocus());
        openAbout(window);
        QTRY_VERIFY(close->hasActiveFocus());
        QTest::keyClick(window, Qt::Key_Return);
        QTRY_VERIFY(!dialog->property("visible").toBool());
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
        QCOMPARE(hint->property("text").toString(), QStringLiteral("会话尚未就绪。请在同步完成后提交回答。"));
        QVERIFY(item->property("allAnswered").toBool() && !send->isEnabled());
        QCOMPARE(peer.sockets.size(), 1);
        QCOMPARE(peer.sockets.first()->state(), QAbstractSocket::ConnectedState);
        QVERIFY(chat.connected());
        const auto center = send->mapToScene(send->boundingRect().center()).toPoint();
        QVERIFY(QRect(QPoint(), window.size()).contains(center));
        QTest::mouseClick(&window, Qt::LeftButton, Qt::NoModifier, center);
        QVariant accepted;
        QVERIFY(QMetaObject::invokeMethod(item, "submitAnswers", Q_RETURN_ARG(QVariant, accepted)));
        QVERIFY(!accepted.toBool());
        QCOMPARE(peer.answers.size(), 0);

        peer.sendItem(peer.followStream, {{"type", "snapshot"}, {"header", QJsonObject{{"id", "s"}}},
                                         {"cursor", -1}, {"records", QJsonArray{}}});
        QTRY_VERIFY(session->ready() && send->isEnabled());
        QCOMPARE(chat.connectionEpoch(), epoch);
        QCOMPARE(peer.sockets.size(), 1);
        QCOMPARE(peer.answers.size(), 0); // Synchronization alone does not submit the retained answer.
        QTest::mouseClick(&window, Qt::LeftButton, Qt::NoModifier, send->mapToScene(send->boundingRect().center()).toPoint());
        QTRY_COMPARE(peer.answers.size(), 1);
        QCOMPARE(peer.answers.first().value("eventId").toString(), QStringLiteral("question-1"));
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
        environment.transport.login(peer.launch());
        QTRY_VERIFY_WITH_TIMEOUT(environment.chat.connected(), 2500);
        QTRY_COMPARE_WITH_TIMEOUT(label(window, "aboutBridgeVersion"),
            QStringLiteral("Extension bridge release: 7.8.9+private-peer"), 2500);
        QCOMPARE(label(window, "aboutApplicationVersion"),
            QStringLiteral("Application release: ") + QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE));
        QCOMPARE(label(window, "aboutQtVersion"), QStringLiteral("Qt runtime: ") + QString::fromLatin1(qVersion()));
        const auto connected = QStringLiteral("DSH runtime: Unknown (connected)");
        QCOMPARE(label(window, "aboutDshVersion"), connected);
        capture(window, QStringLiteral("connected-private-wire-peer"));

        // A blank release must not produce a label with an empty value.
        const auto unknownBridge = QStringLiteral("Extension bridge release: Unknown");
        peer.advertisedBridge = QStringLiteral(" \t ");
        environment.extensions.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(label(window, "aboutBridgeVersion"), unknownBridge, 2500);
        // A protocol number is not a bridge release either.
        peer.advertisedBridge = 1;
        environment.extensions.refresh();
        QTRY_VERIFY_WITH_TIMEOUT(!environment.extensions.busy(), 2500);
        QCOMPARE(label(window, "aboutBridgeVersion"), unknownBridge);
        QCOMPARE(label(window, "aboutDshVersion"), connected);
        peer.advertisedBridge = QStringLiteral("8.0.1+private-peer");
        environment.extensions.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(label(window, "aboutBridgeVersion"),
            QStringLiteral("Extension bridge release: 8.0.1+private-peer"), 2500);
        peer.unavailable = true;
        environment.extensions.refresh();
        QTRY_COMPARE_WITH_TIMEOUT(label(window, "aboutBridgeVersion"), unknownBridge, 2500);
        QCOMPARE(label(window, "aboutDshVersion"), connected);
        capture(window, QStringLiteral("connected-bridge-unavailable"));

        peer.unavailable = false;
        peer.advertisedBridge = QJsonValue(QJsonValue::Undefined);
        environment.transport.logout();
        QCOMPARE(label(window, "aboutDshVersion"), QStringLiteral("DSH runtime: Unknown (not connected)"));
        QCOMPARE(label(window, "aboutBridgeVersion"), unknownBridge);
        environment.transport.login(peer.launch());
        QTRY_VERIFY_WITH_TIMEOUT(environment.chat.connected(), 2500);
        QTRY_VERIFY_WITH_TIMEOUT(!environment.extensions.busy(), 2500);
        QCOMPARE(label(window, "aboutBridgeVersion"), unknownBridge);
        QCOMPARE(label(window, "aboutDshVersion"), connected);
        capture(window, QStringLiteral("connected-no-releases-advertised"));
        environment.transport.logout();
        QTest::keyClick(window, Qt::Key_Escape);
        auto *dialog = window->findChild<QObject *>(QStringLiteral("aboutDialog"));
        QVERIFY(dialog);
        QTRY_VERIFY(!dialog->property("visible").toBool());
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
    for (const char *name : {"DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "GXDE_DSH_LAUNCH_URL"}) qunsetenv(name);
    qputenv("QT_QPA_PLATFORM", "offscreen");
    qputenv("QT_QUICK_BACKEND", "software");
    qputenv("QT_QUICK_CONTROLS_STYLE", "Fusion");
    QSettings::setDefaultFormat(QSettings::IniFormat);
    for (auto scope : {QSettings::UserScope, QSettings::SystemScope})
        QSettings::setPath(QSettings::IniFormat, scope, qEnvironmentVariable("XDG_CONFIG_HOME"));
    QApplication app(argc, argv);
    QCoreApplication::setOrganizationName("GXDE-About-Test");
    QCoreApplication::setApplicationName("private-about-localization");
    QCoreApplication::setApplicationVersion(QStringLiteral(GXDE_EXPECTED_DESKTOP_RELEASE));
    QNetworkProxy::setApplicationProxy(QNetworkProxy(QNetworkProxy::NoProxy));
    QQuickStyle::setStyle("Fusion");
    AboutLocalizationTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "tst_about_localization.moc"
