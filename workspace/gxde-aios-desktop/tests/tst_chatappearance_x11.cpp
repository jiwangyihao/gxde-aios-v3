#include "AppEnvironment.h"
#include "UiImports.h"
#include "surface_evidence.h"
#include <gxde_platform/theme.h>

#include <QAccessible>
#include <QApplication>
#include <QDBusArgument>
#include <QDBusConnectionInterface>
#include <QDBusContext>
#include <QDBusReply>
#include <QDBusVariant>
#include <QDeadlineTimer>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPalette>
#include <QProcess>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSaveFile>
#include <QScopeGuard>
#include <QSettings>
#include <QSGRendererInterface>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <algorithm>
#include <array>
#include <cstdio>
#include <utility>
#include <unistd.h>

using namespace gxde::platform;

namespace {
constexpr auto settingsService = "org.freedesktop.portal.Desktop";
constexpr auto appearanceService = "com.deepin.daemon.Appearance";
constexpr auto appearanceGroup = "org.freedesktop.appearance";
constexpr auto schemeKey = "ChatAppearance/scheme";

bool privateNamespace(const char *variable, const char *path)
{
    char current[128];
    const auto size = ::readlink(path, current, sizeof current);
    const auto outside = qgetenv(variable);
    return size > 0 && size < ssize_t(sizeof current) && !outside.isEmpty()
        && outside != QByteArray(current, size);
}

// This guard runs before QApplication in the coordinator AND both reexecutions.
// In particular, an offscreen run or an inherited login-session bus is not evidence.
bool isolated()
{
    const auto bus = qgetenv("DBUS_SESSION_BUS_ADDRESS");
    return qgetenv("XDG_CURRENT_DESKTOP") == "W5-F054"
        && qgetenv("DISPLAY") == ":97" && qgetenv("HOME") == "/tmp/f054-home"
        && qgetenv("XDG_RUNTIME_DIR") == "/run/f054"
        && qgetenv("XDG_DATA_DIRS") == "/run/f054/empty-share"
        && qEnvironmentVariableIsEmpty("XDG_CONFIG_HOME")
        && qEnvironmentVariableIsEmpty("XDG_DATA_HOME")
        && qgetenv("QT_QPA_PLATFORM") == "xcb"
        && qgetenv("QT_QUICK_BACKEND") == "software"
        && qgetenv("QT_SCALE_FACTOR") == "1"
        && qgetenv("GSETTINGS_BACKEND") == "memory"
        && qgetenv("F054_MODE") == "system" && qgetenv("F054_COMPARE_SYSTEM") == "1"
        && (bus.startsWith("unix:path=/tmp/") || bus.startsWith("unix:abstract=/tmp/"))
        && privateNamespace("F054_PARENT_NET", "/proc/self/ns/net")
        && privateNamespace("F054_PARENT_PID", "/proc/self/ns/pid");
}

template<typename Predicate>
bool until(Predicate predicate, int milliseconds = 2200)
{
    QDeadlineTimer deadline(milliseconds);
    while (!predicate()) {
        if (deadline.hasExpired())
            return false;
        QTest::qWait(8);
    }
    return true;
}

// These are real system-adapter inputs on the private session bus, just as in
// W5's SchemeSource. They neither write host preferences nor replace PlatformTheme.
class SchemeSource final : public QObject, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.freedesktop.portal.Settings")
public:
    uint scheme = 2;
    void announce(bool dark)
    {
        scheme = dark ? 1u : 2u;
        emit SettingChanged(appearanceGroup, "color-scheme", QDBusVariant(scheme));
    }
public slots:
    QDBusVariant ReadOne(const QString &group, const QString &key)
    {
        if (group == appearanceGroup && key == "color-scheme")
            return QDBusVariant(scheme);
        if (group == appearanceGroup && key == "accent-color") {
            QDBusArgument rgb;
            rgb.beginStructure();
            rgb << 0.2 << 0.4 << 0.6;
            rgb.endStructure();
            return QDBusVariant(QVariant::fromValue(rgb));
        }
        sendErrorReply("org.freedesktop.portal.Error.NotFound", "No such private fixture setting");
        return {};
    }
signals:
    void SettingChanged(const QString &group, const QString &key, const QDBusVariant &value);
};

class BackgroundSource final : public QObject {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "com.deepin.daemon.Appearance")
    Q_PROPERTY(QString Background READ background)
public:
    explicit BackgroundSource(const QUrl &url) : url_(url) {}
    QString background() const { return url_.toString(); }
    void announce(const QUrl &url)
    {
        url_ = url;
        emit Changed("background", background());
    }
signals:
    void Changed(const QString &type, const QString &value);
private:
    QUrl url_;
};

struct Wallpapers {
    QTemporaryDir directory{QDir::homePath() + "/w4-appearance-XXXXXX"};
    QUrl first, second, missing;
    bool create()
    {
        if (!directory.isValid())
            return false;
        // Two distinct, wholly generated local images, never an operator's wallpaper.
        QImage image(48, 48, QImage::Format_RGB32);
        for (int variant = 0; variant != 2; ++variant) {
            for (int y = 0; y < image.height(); ++y) {
                for (int x = 0; x < image.width(); ++x) {
                    const bool square = ((x / 6 + y / 6) & 1) != 0;
                    image.setPixel(x, y, variant == 0
                        ? (square ? qRgb(3, 9, 17) : qRgb(210, 25, 90))
                        : (square ? qRgb(248, 247, 239) : qRgb(20, 220, 190)));
                }
            }
            const auto path = directory.filePath(QStringLiteral("synthetic-%1.png").arg(variant));
            if (!image.save(path))
                return false;
            (variant == 0 ? first : second) = QUrl::fromLocalFile(path);
        }
        missing = QUrl::fromLocalFile(directory.filePath("deliberately-absent.png"));
        return !QFileInfo::exists(missing.toLocalFile());
    }
};

QQuickItem *heading(QQuickItem &parent, const QString &text)
{
    for (auto *item : parent.findChildren<QQuickItem *>()) {
        if (item->isVisible() && item->property("text").toString() == text
            && item->width() > 0 && item->height() > 0)
            return item;
    }
    return nullptr;
}

struct Fills {
    QColor sidebar, body;
    bool matches(const f054::Frame &frame) const
    {
        return sidebar == frame.sidebar.fill && body == frame.body.fill;
    }
};

QJsonObject regionJson(const f054::Region &region)
{
    return {{"fill", region.fill.name()}, {"contrast", region.contrast},
            {"inkPixels", region.inkPixels}, {"cardDelta", region.cardDelta}};
}

bool saveJson(const QString &name, const QJsonObject &object)
{
    QSaveFile file("/evidence/" + name);
    const auto bytes = QJsonDocument(object).toJson(QJsonDocument::Compact);
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size() && file.commit();
}

int pixelDelta(const QImage &first, const QImage &second)
{
    if (first.isNull() || first.size() != second.size() || first.format() != second.format())
        return 256;
    int maximum = 0;
    for (int y = 0; y < first.height(); ++y) {
        const auto *a = reinterpret_cast<const QRgb *>(first.constScanLine(y));
        const auto *b = reinterpret_cast<const QRgb *>(second.constScanLine(y));
        for (int x = 0; x < first.width(); ++x)
            maximum = std::max({maximum, qAbs(qRed(a[x]) - qRed(b[x])),
                                qAbs(qGreen(a[x]) - qGreen(b[x])), qAbs(qBlue(a[x]) - qBlue(b[x]))});
    }
    return maximum;
}

// Controls are driven only by real pointer events on the mapped production Main.
// No invokeMethod(clicked), setMode, QML property writes, settings writes or palette setters.
class SceneWitness {
public:
    SceneWitness(AppEnvironment &environment, PlatformTheme &theme, QQuickWindow &main,
                 QSignalSpy &nativeSignals, QSignalSpy &bridgeSignals, QString launch)
        : env(environment), native(theme), window(main), nativeChanges(nativeSignals),
          bridgeChanges(bridgeSignals), phase(std::move(launch)) {}

    QString error;
    QJsonArray stages, deliveries;
    f054::Frame frame;
    QImage strip;
    QString background = "synthetic-a";

    bool initialize()
    {
        navigation = window.findChild<QQuickItem *>("chatNavigation");
        workspace = window.findChild<QQuickItem *>("chatWorkspace");
        dialog = window.findChild<QObject *>("chatAppearanceDialog");
        desktopMenu = window.findChild<QObject *>("desktopMenu");
        if (window.objectName() != "workspaceWindow" || !navigation || !workspace || !dialog || !desktopMenu)
            return fail("Missing production Main/workspace/navigation/appearance/desktop-menu objectNames");
        sidebarHeading = heading(*navigation, QStringLiteral("会话"));
        bodyHeading = heading(*workspace, QStringLiteral("Chat / Code 工作区"));
        if (!sidebarHeading || !bodyHeading)
            return fail("Missing real W5 sidebar/body heading labels");
        menuOpener = control("desktopMenuButton");
        auto *accessible = menuOpener ? QAccessible::queryAccessibleInterface(menuOpener) : nullptr;
        if (!accessible || accessible->role() != QAccessible::Button
            || accessible->text(QAccessible::Name) != QStringLiteral("桌面菜单"))
            return fail("Desktop menu opener has no discoverable 桌面菜单 button");
        return true;
    }

    Fills fills() const { return {frame.sidebar.fill, frame.body.fill}; }
    QString status() const { return env.platform.property("chatBackdropStatus").toString(); }

    QString mode() const
    {
        QString result;
        for (const auto &entry : choices()) {
            auto *item = window.findChild<QQuickItem *>(entry.first);
            if (!item)
                return {};
            if (item->property("checked").toBool()) {
                if (!result.isEmpty())
                    return {}; // Radio exclusivity is part of the UI readback.
                result = entry.second;
            }
        }
        return result;
    }

    bool choose(const QString &choice)
    {
        const auto globalPalette = QApplication::palette();
        if (!open())
            return false;
        const auto options = choices();
        const auto option = std::find_if(options.cbegin(), options.cend(),
                                        [&](const auto &entry) { return entry.second == choice; });
        if (option == options.cend() || !click(option->first))
            return fail("Cannot select the requested native radio button");
        if (!until([&] { return mode() == choice; }))
            return fail("Radio selection did not read back the chosen mode");
        if (!close())
            return false;
        if (QApplication::palette() != globalPalette)
            return fail("A manual appearance action mutated the application-global palette");
        return true;
    }

    bool material(bool wanted)
    {
        const auto previousMode = mode();
        if (!open())
            return false;
        auto *preference = control("chatBackdropPreference");
        if (!preference)
            return false;
        if (preference->property("checked").toBool() != wanted && !click("chatBackdropPreference"))
            return false;
        if (!until([&] { return preference->property("checked").toBool() == wanted; })
            || mode() != previousMode)
            return fail("Material preference failed to toggle independently of color mode");
        return close();
    }

    bool readMenu(const QString &expectedMode, const QString &stage)
    {
        if (!open())
            return false;
        const std::pair<const char *, QString> labels[] = {
            {"chatAppearanceSystem", QStringLiteral("跟随系统")},
            {"chatAppearanceLight", QStringLiteral("浅色")},
            {"chatAppearanceDark", QStringLiteral("深色")},
            {"chatBackdropPreference", QStringLiteral("使用系统背景材质")},
            {"closeChatAppearance", QStringLiteral("完成")}
        };
        for (const auto &[name, text] : labels) {
            auto *item = control(name);
            if (!item || item->property("text").toString() != text)
                return fail(QStringLiteral("Missing visible native appearance label: %1").arg(name));
        }
        auto *reason = control("chatBackdropStatus");
        const auto active = env.platform.property("chatBackdropActive");
        if (dialog->property("title").toString() != QStringLiteral("聊天外观") || mode() != expectedMode)
            return fail("Reopened appearance dialog did not retain its selected mode/title");
        if (!reason || !active.isValid() || active.toBool() || status().isEmpty()
            || !reason->property("text").toString().contains(status()))
            return fail("Private unsupported material needs an inactive state and visible reason");
        if (expectedMode != QStringLiteral("system")) {
            auto *label = control("chatDecorationStatus");
            const auto text = label ? label->property("text").toString() : QString();
            const auto client = expectedMode == QStringLiteral("dark") ? QStringLiteral("聊天内容：深色")
                                                                      : QStringLiteral("聊天内容：浅色");
            if (!text.contains(client) || !text.contains(QStringLiteral("保留系统窗饰")))
                return fail(QStringLiteral("Explicit appearance must distinguish the client from the preserved system frame: %1").arg(text));
        }
        // Compact crop of the actual menu client, not an assembled or synthesized UI.
        QRectF area;
        for (const auto *name : {"chatAppearanceSystem", "chatAppearanceLight", "chatAppearanceDark",
                                 "chatBackdropPreference", "chatBackdropStatus", "closeChatAppearance"}) {
            auto *item = control(name);
            if (!item)
                return false;
            area = area.united(item->mapRectToScene(item->boundingRect()));
        }
        const auto pixels = window.grabWindow();
        const auto crop = area.adjusted(-16, -40, 16, 12).toAlignedRect().intersected(pixels.rect());
        if (pixels.isNull() || crop.isEmpty()
            || !pixels.copy(crop).save("/evidence/" + phase + '-' + stage + "-menu.png"))
            return fail("Cannot save owned-client appearance-menu evidence");
        return close();
    }

    bool record(const QString &stage, const QString &expectedMode, bool systemDark, bool surfaceDark,
                const Fills *expected = nullptr)
    {
        if (!readMenu(expectedMode, stage))
            return false;
        if (!until([&] {
                if (native.snapshot().dark != systemDark || env.platform.dark() != systemDark)
                    return false;
                if (!f054::inspectFrame(window, *navigation, *workspace, *sidebarHeading, *bodyHeading, frame, error))
                    return false;
                const bool shade = (frame.sidebar.fill.lightnessF() < 0.5) == surfaceDark
                    && (frame.body.fill.lightnessF() < 0.5) == surfaceDark;
                return shade && (!expected || expected->matches(frame));
            }))
            return fail(stage + ": actual fixed sidebar/body did not reach the requested appearance; " + error);
        for (const auto *region : {&frame.sidebar, &frame.body}) {
            if (!region->fill.isValid() || region->contrast < 4.5 || region->inkPixels < 12 || region->cardDelta != 0)
                return fail(stage + ": actual glyphs/background are unreadable or nonopaque; " + error);
        }
        if (env.transport.authenticated() || env.chat.connected())
            return fail("Appearance witness unexpectedly connected to a chat host");
        const auto roi = sidebarHeading->mapRectToScene(sidebarHeading->boundingRect())
            .united(bodyHeading->mapRectToScene(bodyHeading->boundingRect())).toAlignedRect()
            .intersected(frame.pixels.rect());
        strip = frame.pixels.copy(roi);
        const auto filename = phase + '-' + stage + ".png";
        if (roi.isEmpty() || !strip.save("/evidence/" + filename))
            return fail("Cannot save the measured owned XCB client heading/background ROI");
        auto *preference = window.findChild<QQuickItem *>("chatBackdropPreference");
        const QJsonObject row{{"stage", stage}, {"pid", QCoreApplication::applicationPid()},
            {"mode", expectedMode}, {"system", systemDark ? "dark" : "light"},
            {"background", background}, {"materialWanted", preference->property("checked").toBool()},
            {"materialActive", false}, {"materialReason", status()},
            {"nativeNotifications", nativeChanges.count()}, {"bridgeNotifications", bridgeChanges.count()},
            {"sidebar", regionJson(frame.sidebar)}, {"body", regionJson(frame.body)},
            {"clientRoi", QJsonArray{roi.x(), roi.y(), roi.width(), roi.height()}}, {"png", filename}};
        stages.append(row);
        qInfo().noquote() << QJsonDocument(row).toJson(QJsonDocument::Compact);
        return true;
    }

    bool notify(SchemeSource &source, bool dark, bool late = false)
    {
        if (native.snapshot().dark == dark || env.platform.dark() == dark)
            return fail("Notification witness requires a real opposite input, not an unchanged-state frame");
        const auto nativeBefore = nativeChanges.count(), bridgeBefore = bridgeChanges.count();
        const auto selected = mode();
        if (late)
            QTimer::singleShot(25, &source, [&source, dark] { source.announce(dark); });
        else
            source.announce(dark);
        if (!until([&] {
                return nativeChanges.count() > nativeBefore && bridgeChanges.count() > bridgeBefore
                    && native.snapshot().dark == dark && env.platform.dark() == dark;
            }))
            return fail("Private D-Bus notification did not reach both the real adapter and production bridge");
        if (mode() != selected)
            return fail("Delivered system notification replaced the user's selected mode");
        deliveries.append(QJsonObject{{"system", dark ? "dark" : "light"}, {"selectedMode", selected},
            {"deferredAfterSelection", late}, {"nativeBefore", nativeBefore}, {"nativeAfter", nativeChanges.count()},
            {"bridgeBefore", bridgeBefore}, {"bridgeAfter", bridgeChanges.count()}});
        return true;
    }

    bool wallpaper(BackgroundSource &source, const QUrl &url, const QString &kind)
    {
        const auto nativeBefore = nativeChanges.count(), bridgeBefore = bridgeChanges.count();
        source.announce(url);
        if (!until([&] {
                return native.snapshot().wallpaper == url && nativeChanges.count() > nativeBefore
                    && bridgeChanges.count() > bridgeBefore;
            }))
            return fail("Synthetic background notification did not reach the adapter and bridge");
        background = kind;
        return true;
    }

private:
    AppEnvironment &env;
    PlatformTheme &native;
    QQuickWindow &window;
    QSignalSpy &nativeChanges, &bridgeChanges;
    QString phase;
    QQuickItem *navigation = nullptr, *workspace = nullptr;
    QQuickItem *sidebarHeading = nullptr, *bodyHeading = nullptr;
    QQuickItem *menuOpener = nullptr;
    QObject *dialog = nullptr, *desktopMenu = nullptr;

    static std::array<std::pair<const char *, QString>, 3> choices()
    {
        return {{{"chatAppearanceSystem", "system"}, {"chatAppearanceLight", "light"}, {"chatAppearanceDark", "dark"}}};
    }
    bool fail(const QString &message) { error = message; return false; }
    QQuickItem *control(const char *name)
    {
        auto *item = window.findChild<QQuickItem *>(QString::fromLatin1(name));
        if (!item || !item->isVisible() || !item->isEnabled() || item->window() != &window
            || item->width() <= 0 || item->height() <= 0) {
            fail(QStringLiteral("Production control is not visibly usable in Main: %1").arg(name));
            return nullptr;
        }
        return item;
    }
    bool click(const char *name)
    {
        auto *item = control(name);
        if (!item)
            return false;
        const auto point = item->mapToScene(item->boundingRect().center()).toPoint();
        if (!QRect(QPoint(), window.size()).contains(point))
            return fail(QStringLiteral("Production control lies outside Main: %1").arg(name));
        QTest::mouseClick(&window, Qt::LeftButton, {}, point);
        return true;
    }
    bool open()
    {
        if (!dialog || dialog->property("visible").toBool() || desktopMenu->property("visible").toBool()
            || !click("desktopMenuButton"))
            return fail("Cannot open the real desktop menu");
        if (!until([&] { return desktopMenu->property("opened").toBool(); }))
            return fail("Desktop menu did not open after clicking its opener");
        auto *entry = desktopMenu->findChild<QQuickItem *>("chatAppearanceButton");
        if (!entry || entry != control("chatAppearanceButton"))
            return fail("Appearance action is not visibly usable in the root desktop menu");
        auto *accessible = QAccessible::queryAccessibleInterface(entry);
        if (!accessible || accessible->role() != QAccessible::MenuItem
            || accessible->text(QAccessible::Name) != QStringLiteral("外观")
            || entry->property("text").toString() != QStringLiteral("外观"))
            return fail("Desktop menu has no discoverable 外观 action");
        if (!click("chatAppearanceButton"))
            return false;
        return until([&] { return !desktopMenu->property("visible").toBool()
                              && dialog->property("opened").toBool(); })
            || fail("Appearance dialog did not open after selecting its desktop menu action");
    }
    bool close()
    {
        if (!click("closeChatAppearance"))
            return false;
        return until([&] { return !dialog->property("visible").toBool() && menuOpener->hasActiveFocus(); })
            || fail("Appearance dialog did not close through 完成 and restore focus to the desktop menu opener");
    }
};
} // namespace

class ConsumerAppearance final : public QObject {
    Q_OBJECT
public:
    explicit ConsumerAppearance(QString launch) : phase(std::move(launch)) {}
private:
    QString phase;
private slots:
    void visibleConsumer()
    {
        const bool reopen = phase == "reopen";
        QVERIFY(reopen || phase == "first");
        // Read-only observation, using exactly the production app identity and default
        // QSettings location. Only the native radio buttons may write the preference.
        const auto settingsLocation = QSettings().fileName();
        if (reopen)
            QCOMPARE(QSettings().value(schemeKey).toString(), QStringLiteral("dark"));
        else
            QVERIFY(!QSettings().contains(schemeKey));

        Wallpapers wallpapers;
        QVERIFY(wallpapers.create());
        SchemeSource settings;
        BackgroundSource background(wallpapers.first);
        auto bus = QDBusConnection::connectToBus(QDBusConnection::SessionBus, "w4-private-appearance");
        QVERIFY(bus.isConnected());
        for (const auto *service : {settingsService, appearanceService}) {
            const auto registered = bus.interface()->isServiceRegistered(service);
            QVERIFY(registered.isValid() && !registered.value());
        }
        QVERIFY(bus.registerObject("/org/freedesktop/portal/desktop", &settings,
                                   QDBusConnection::ExportAllSlots | QDBusConnection::ExportAllSignals));
        QVERIFY(bus.registerObject("/com/deepin/daemon/Appearance", &background,
                                   QDBusConnection::ExportAllProperties | QDBusConnection::ExportAllSignals));
        QVERIFY(bus.registerService(settingsService));
        QVERIFY(bus.registerService(appearanceService));
        const auto cleanup = qScopeGuard([&] {
            bus.unregisterService(settingsService);
            bus.unregisterService(appearanceService);
            QDBusConnection::disconnectFromBus("w4-private-appearance");
        });

        auto native = createPlatformTheme();
        auto host = createShellHost();
        AppEnvironment env(*host);
        // Settle the genuine adapter BEFORE constructing the scene. A reopened manual
        // dark window therefore starts with a known opposite (light) system input.
        QVERIFY(until([&] {
            return !native->snapshot().dark && !env.platform.dark()
                && native->snapshot().wallpaper == wallpapers.first
                && native->snapshot().accent == QColor::fromRgbF(0.2, 0.4, 0.6)
                && env.platform.accent() == QColor::fromRgbF(0.2, 0.4, 0.6);
        }));
        QSignalSpy nativeChanges(native.get(), &PlatformTheme::changed);
        QSignalSpy bridgeChanges(&env.platform, &PlatformBridge::themeChanged);
        QVERIFY(nativeChanges.isValid() && bridgeChanges.isValid());
        // AppEnvironment::load starts the remote controller; keep that unrelated service
        // stopped, while loading the identical production scene and initial properties.
        env.qml.setInitialProperties({{"appTransport", QVariant::fromValue(&env.transport)},
            {"appChatHosts", QVariant::fromValue(&env.chatHosts)},
            {"appEngine", QVariant::fromValue(&env.chat)}, {"appRemote", QVariant::fromValue(&env.remote)},
            {"appOwnedEngine", QVariant::fromValue(&env.ownedEngine)}, {"appApprovalNotices", QVariant::fromValue(&env.approvalNotices)},
            {"appModelRequestSettings", QVariant::fromValue(&env.modelRequestSettings)},
            {"appCatalogMetadata", QVariant::fromValue(&env.catalogMetadata)},
            {"appConnectionProxy", QVariant::fromValue(&env.connectionProxy)},
            {"appMcpStdio", QVariant::fromValue(&env.mcpStdio)},
            {"appAbout", QVariant::fromValue(&env.about)},
            {"appDesk", QVariant::fromValue(&env.desk)}, {"appHistory", QVariant::fromValue(&env.history)},
            {"appSharedTodos", QVariant::fromValue(&env.sharedTodos)},
            {"appPanelPreferences", QVariant::fromValue(&env.panelPreferences)},
            {"appKeepalivePreferences", QVariant::fromValue(&env.keepalive)},
            {"appPreferenceMigration", QVariant::fromValue(&env.preferenceMigration)},
            {"appPlatform", QVariant::fromValue(&env.platform)},
            {"appWindowLifetime", QVariant::fromValue(&env)},
            {"appExtensions", QVariant::fromValue(&env.extensions)}, {"appHost", QVariant::fromValue(host.get())}});
        env.qml.loadFromModule("Gxde.Desktop", "Main");
        QVERIFY(!env.qml.rootObjects().isEmpty());
        auto *main = qobject_cast<QQuickWindow *>(env.qml.rootObjects().first());
        QVERIFY(main);
        env.platform.bindChatMainWindow(*main);
        env.activate("chat");
        QVERIFY(QTest::qWaitForWindowExposed(main));
        QCOMPARE(main->rendererInterface()->graphicsApi(), QSGRendererInterface::Software);
        QCOMPARE(main->devicePixelRatio(), 1.0);
        SceneWitness scene(env, *native, *main, nativeChanges, bridgeChanges, phase);
        QVERIFY2(scene.initialize(), qPrintable(scene.error));

        QJsonObject comparisons;
        if (!reopen) {
            QVERIFY2(scene.record("default-light", "system", false, false), qPrintable(scene.error));
            const auto light = scene.fills();
            QVERIFY2(scene.notify(settings, true), qPrintable(scene.error));
            QVERIFY2(scene.record("follow-dark", "system", true, true), qPrintable(scene.error));
            const auto dark = scene.fills();
            QVERIFY(dark.sidebar.lightnessF() < light.sidebar.lightnessF());
            QVERIFY(dark.body.lightnessF() < light.body.lightnessF());
            QVERIFY2(scene.notify(settings, false), qPrintable(scene.error));
            QVERIFY2(scene.record("follow-light-return", "system", false, false, &light), qPrintable(scene.error));

            QVERIFY2(scene.notify(settings, true), qPrintable(scene.error));
            QVERIFY2(scene.choose("light"), qPrintable(scene.error));
            QVERIFY2(scene.record("manual-light-on-dark", "light", true, false, &light), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, false), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, true, true), qPrintable(scene.error));
            QVERIFY2(scene.record("manual-light-late-dark", "light", true, false, &light), qPrintable(scene.error));

            QVERIFY2(scene.notify(settings, false), qPrintable(scene.error));
            QVERIFY2(scene.choose("dark"), qPrintable(scene.error));
            QVERIFY2(scene.record("manual-dark-on-light", "dark", false, true, &dark), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, true), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, false, true), qPrintable(scene.error));
            QVERIFY2(scene.record("manual-dark-late-light", "dark", false, true, &dark), qPrintable(scene.error));

            QVERIFY2(scene.material(true), qPrintable(scene.error));
            QVERIFY2(scene.record("unsupported-background-a", "dark", false, true, &dark), qPrintable(scene.error));
            const auto unsupportedReason = scene.status();
            QVERIFY2(unsupportedReason.contains("Unsupported", Qt::CaseInsensitive)
                         || unsupportedReason.contains(QStringLiteral("不支持")), qPrintable(unsupportedReason));
            const auto firstStrip = scene.strip;
            QVERIFY2(scene.wallpaper(background, wallpapers.second, "synthetic-b"), qPrintable(scene.error));
            QVERIFY2(scene.record("unsupported-background-b", "dark", false, true, &dark), qPrintable(scene.error));
            const int backgroundDelta = pixelDelta(firstStrip, scene.strip);
            QCOMPARE(backgroundDelta, 0);
            comparisons.insert("twoSyntheticBackgroundsMaxRgbDelta", backgroundDelta);
            comparisons.insert("cardDeltaReplicatedForBothBackgrounds", true);

            QVERIFY2(scene.material(false), qPrintable(scene.error));
            QVERIFY2(scene.record("material-off-background-b", "dark", false, true, &dark), qPrintable(scene.error));
            QVERIFY(scene.status() != unsupportedReason);
            const auto offStrip = scene.strip;
            QVERIFY2(scene.wallpaper(background, wallpapers.first, "synthetic-a"), qPrintable(scene.error));
            QVERIFY2(scene.record("material-off-background-a", "dark", false, true, &dark), qPrintable(scene.error));
            QCOMPARE(pixelDelta(offStrip, scene.strip), 0);
            comparisons.insert("materialOffTwoBackgroundsMaxRgbDelta", 0);

            QVERIFY2(scene.material(true), qPrintable(scene.error));
            QVERIFY2(scene.wallpaper(background, {}, "none"), qPrintable(scene.error));
            QVERIFY2(scene.record("no-background", "dark", false, true, &dark), qPrintable(scene.error));
            QVERIFY(scene.status() != unsupportedReason);
            QVERIFY2(scene.wallpaper(background, wallpapers.missing, "missing-local-file"), qPrintable(scene.error));
            QVERIFY2(scene.record("missing-background", "dark", false, true, &dark), qPrintable(scene.error));
            QVERIFY(scene.status() != unsupportedReason);
            QVERIFY2(scene.wallpaper(background, wallpapers.first, "synthetic-a"), qPrintable(scene.error));
            QVERIFY2(scene.record("manual-dark-before-exit", "dark", false, true, &dark), qPrintable(scene.error));
        } else {
            QVERIFY2(scene.record("startup-manual-dark-on-light", "dark", false, true), qPrintable(scene.error));
            const auto dark = scene.fills();
            QVERIFY2(scene.notify(settings, true), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, false, true), qPrintable(scene.error));
            QVERIFY2(scene.record("startup-manual-survives-notification", "dark", false, true, &dark), qPrintable(scene.error));
            const auto nativeBefore = nativeChanges.count(), bridgeBefore = bridgeChanges.count();
            QVERIFY2(scene.choose("system"), qPrintable(scene.error));
            QVERIFY2(scene.record("return-system-latest-light", "system", false, false), qPrintable(scene.error));
            // No extra system event was used to make the return-to-system action work.
            QCOMPARE(nativeChanges.count(), nativeBefore);
            QCOMPARE(bridgeChanges.count(), bridgeBefore);
            const auto light = scene.fills();
            comparisons.insert("returnToSystemNeededNewNotification", false);
            QVERIFY2(scene.material(false), qPrintable(scene.error));
            QVERIFY2(scene.record("material-off-light", "system", false, false, &light), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, true), qPrintable(scene.error));
            QVERIFY2(scene.record("resumed-follow-dark", "system", true, true, &dark), qPrintable(scene.error));
            QVERIFY2(scene.notify(settings, false), qPrintable(scene.error));
            QVERIFY2(scene.record("resumed-follow-light", "system", false, false, &light), qPrintable(scene.error));
        }
        const QJsonObject report{{"launch", phase}, {"pid", QCoreApplication::applicationPid()},
            {"settingsLocation", settingsLocation}, {"modeAtExit", scene.mode()}, {"completed", true},
            {"capture", "owned mapped XCB client; unchanged W5 f054::inspectFrame"},
            {"physicalCompositorMaterialVerified", false}, {"stages", scene.stages},
            {"deliveredNotifications", scene.deliveries}, {"comparisons", comparisons}};
        QVERIFY(saveJson(phase + ".json", report));
        // Ordinary destruction and return from main, not terminate/kill or same-process
        // reconstruction: the coordinator must observe a successful normal process exit.
    }
};

class AppearanceRestart final : public QObject {
    Q_OBJECT
private slots:
    void privateConsumerAcrossNormalExit()
    {
        QJsonArray launches;
        qint64 firstPid = 0;
        QString settingsLocation;
        QJsonObject firstFinal;
        for (const auto &phase : {QStringLiteral("first"), QStringLiteral("reopen")}) {
            QProcess child;
            child.setProcessChannelMode(QProcess::MergedChannels);
            child.start(QCoreApplication::applicationFilePath(), {"--consumer", phase});
            QVERIFY2(child.waitForStarted(2500), qPrintable(child.errorString()));
            const auto pid = child.processId();
            const bool finished = child.waitForFinished(30000);
            if (!finished) {
                child.kill();
                child.waitForFinished(1500);
            }
            const auto log = child.readAll();
            QFile output("/evidence/" + phase + ".log");
            QVERIFY(output.open(QIODevice::WriteOnly | QIODevice::Truncate));
            QCOMPARE(output.write(log), log.size());
            output.close();
            if (!finished || child.exitStatus() != QProcess::NormalExit || child.exitCode() != 0)
                qWarning().noquote() << QString::fromUtf8(log);
            QVERIFY2(finished, "Private consumer exceeded its bounded runtime; not a successful restart witness");
            QCOMPARE(child.exitStatus(), QProcess::NormalExit);
            QCOMPARE(child.exitCode(), 0);
            QFile reportFile("/evidence/" + phase + ".json");
            QVERIFY(reportFile.open(QIODevice::ReadOnly));
            QJsonParseError error;
            const auto document = QJsonDocument::fromJson(reportFile.readAll(), &error);
            QCOMPARE(error.error, QJsonParseError::NoError);
            QVERIFY(document.isObject());
            auto report = document.object();
            QCOMPARE(report.value("pid").toInteger(), pid);
            QCOMPARE(report.value("launch").toString(), phase);
            QVERIFY(report.value("completed").toBool());
            const auto stages = report.value("stages").toArray();
            QVERIFY(!stages.isEmpty());
            if (phase == "first") {
                firstPid = pid;
                settingsLocation = report.value("settingsLocation").toString();
                firstFinal = stages.last().toObject();
                QCOMPARE(report.value("modeAtExit").toString(), QStringLiteral("dark"));
            } else {
                QVERIFY(pid != firstPid);
                QCOMPARE(report.value("settingsLocation").toString(), settingsLocation);
                const auto startup = stages.first().toObject();
                QCOMPARE(startup.value("mode").toString(), QStringLiteral("dark"));
                QCOMPARE(startup.value("system").toString(), QStringLiteral("light"));
                for (const auto *region : {"sidebar", "body"})
                    QCOMPARE(startup.value(region).toObject().value("fill").toString(),
                             firstFinal.value(region).toObject().value("fill").toString());
                QCOMPARE(report.value("modeAtExit").toString(), QStringLiteral("system"));
            }
            report.insert("normalExit", true);
            report.insert("exitCode", child.exitCode());
            launches.append(report);
            qInfo().noquote() << "W4 private consumer" << phase << "PID" << pid
                              << "exited normally; native-client stages:" << stages.size();
        }
        QVERIFY(saveJson("chat-appearance.json", {{"launches", launches},
            {"scope", "Private Xvfb/XCB software client and genuine platform D-Bus input, not physical compositor material"},
            {"hostPaletteOrSystemPreferencesWritten", false}, {"sameProductionSettings", true},
            {"firstExitedBeforeSecondStarted", true}}));
    }
};

int main(int argc, char **argv)
{
    if (!isolated()) {
        std::fputs("F054 requires W5 private-display.sh <exe> compare-system; refusing a nonisolated run\n", stderr);
        return 2;
    }
    const bool consumer = argc == 3 && QByteArray(argv[1]) == "--consumer"
        && (QByteArray(argv[2]) == "first" || QByteArray(argv[2]) == "reopen");
    if (argc != 1 && !consumer)
        return 2;
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    app.setOrganizationName("GXDE");
    app.setApplicationName("gxde-aios-desktop");
    QQuickStyle::setStyle("Fusion");
    if (consumer) {
        ConsumerAppearance test(QString::fromUtf8(argv[2]));
        return QTest::qExec(&test, 1, argv);
    }
    AppearanceRestart test;
    return QTest::qExec(&test, argc, argv);
}

#include "tst_chatappearance_x11.moc"
