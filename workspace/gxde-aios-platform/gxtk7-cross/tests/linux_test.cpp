#include <gxde_platform/theme.h>

#include <QDBusArgument>
#include <QDBusConnection>
#include <QDBusContext>
#include <QDBusError>
#include <QDBusMessage>
#include <QDBusMetaType>
#include <QDBusVariant>
#include <QDir>
#include <QDateTime>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QSaveFile>
#include <QGuiApplication>
#include <QPalette>
#include <QSignalSpy>
#include <QSurfaceFormat>
#include <QStyleHints>
#include <QTemporaryDir>
#include <QTest>
#include <QUuid>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <cstdlib>
#include <cstring>
#include <thread>
#include <vector>

using namespace gxde::platform;

struct AccentValue { double red = 0.2, green = 0.4, blue = 0.6; };
Q_DECLARE_METATYPE(AccentValue)
QDBusArgument &operator<<(QDBusArgument &argument, const AccentValue &value)
{
    argument.beginStructure();
    argument << value.red << value.green << value.blue;
    argument.endStructure();
    return argument;
}
const QDBusArgument &operator>>(const QDBusArgument &argument, AccentValue &value)
{
    argument.beginStructure();
    argument >> value.red >> value.green >> value.blue;
    argument.endStructure();
    return argument;
}

class SettingsService final : public QObject, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.freedesktop.portal.Settings")
public:
    uint scheme = 1;
    QVariant accent = QVariant::fromValue(AccentValue{});
    bool legacy = false;
    void notifyScheme()
    {
        Q_EMIT SettingChanged(QStringLiteral("org.freedesktop.appearance"), QStringLiteral("color-scheme"), QDBusVariant(scheme));
    }
    void notifyAccent()
    {
        Q_EMIT SettingChanged(QStringLiteral("org.freedesktop.appearance"), QStringLiteral("accent-color"), QDBusVariant(accent));
    }
public Q_SLOTS:
    QDBusVariant ReadOne(const QString &group, const QString &key)
    {
        if (legacy) {
            sendErrorReply(QDBusError::UnknownMethod, QStringLiteral("Only Settings v1 is available"));
            return {};
        }
        return QDBusVariant(value(group, key));
    }
    QDBusVariant Read(const QString &group, const QString &key)
    {
        return QDBusVariant(QVariant::fromValue(QDBusVariant(value(group, key))));
    }
Q_SIGNALS:
    void SettingChanged(const QString &group, const QString &key, const QDBusVariant &value);
private:
    QVariant value(const QString &group, const QString &key) const
    {
        if (group != QLatin1String("org.freedesktop.appearance"))
            return {};
        return key == QLatin1String("color-scheme") ? QVariant::fromValue(scheme) : accent;
    }
};

class AppearanceService final : public QObject {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "com.deepin.daemon.Appearance")
    Q_PROPERTY(QString Background READ background)
    Q_PROPERTY(QString GtkTheme READ gtkTheme)
public:
    QString wallpaper = QStringLiteral("file:///isolated/wallpaper-one.png");
    QString theme = QStringLiteral("gxde");
    QString background() const { return wallpaper; }
    QString gtkTheme() const { return theme; }
    void notifyWallpaper() { Q_EMIT Changed(QStringLiteral("background"), wallpaper); }
Q_SIGNALS:
    void Changed(const QString &type, const QString &value);
};

class Services {
public:
    Services()
        : name_(QUuid::createUuid().toString()), bus(QDBusConnection::connectToBus(QDBusConnection::SessionBus, name_)) {}
    ~Services()
    {
        stopPortal();
        stopAppearance();
        bus.unregisterObject(QStringLiteral("/org/freedesktop/portal/desktop"));
        bus.unregisterObject(QStringLiteral("/com/deepin/daemon/Appearance"));
        QDBusConnection::disconnectFromBus(name_);
    }
    bool start()
    {
        const auto flags = QDBusConnection::ExportAllSlots | QDBusConnection::ExportAllSignals | QDBusConnection::ExportAllProperties;
        if (!bus.isConnected()
            || !bus.registerObject(QStringLiteral("/org/freedesktop/portal/desktop"), &settings, flags)
            || !bus.registerObject(QStringLiteral("/com/deepin/daemon/Appearance"), &appearance, flags))
            return false;
        ownsAppearance_ = bus.registerService(QStringLiteral("com.deepin.daemon.Appearance"));
        return ownsAppearance_ && startPortal();
    }
    bool startPortal()
    {
        ownsPortal_ = bus.registerService(QStringLiteral("org.freedesktop.portal.Desktop"));
        return ownsPortal_;
    }
    void stopPortal()
    {
        if (ownsPortal_)
            bus.unregisterService(QStringLiteral("org.freedesktop.portal.Desktop"));
        ownsPortal_ = false;
    }
    void stopAppearance()
    {
        if (ownsAppearance_)
            bus.unregisterService(QStringLiteral("com.deepin.daemon.Appearance"));
        ownsAppearance_ = false;
    }
    void invalidateWallpaper()
    {
        auto signal = QDBusMessage::createSignal(QStringLiteral("/com/deepin/daemon/Appearance"),
            QStringLiteral("org.freedesktop.DBus.Properties"), QStringLiteral("PropertiesChanged"));
        signal << QStringLiteral("com.deepin.daemon.Appearance") << QVariantMap{}
               << QStringList{QStringLiteral("Background")};
        bus.send(signal);
    }
private:
    QString name_;
public:
    QDBusConnection bus;
    SettingsService settings;
    AppearanceService appearance;
private:
    bool ownsPortal_ = false, ownsAppearance_ = false;
};

// This advertises compositor protocols on the private Xvfb server. It tests
// negotiation and real X11 window properties, not rendered blur pixels.
class CompositorFixture {
public:
    CompositorFixture()
    {
#if QT_CONFIG(xcb)
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        connection = native ? native->connection() : nullptr;
#endif
        if (!connection)
            return;
        auto screens = xcb_setup_roots_iterator(xcb_get_setup(connection));
        if (!screens.rem)
            return;
        root = screens.data->root;
        selection = intern("_NET_WM_CM_S0");
        auto *reply = xcb_get_selection_owner_reply(connection, xcb_get_selection_owner(connection, selection), nullptr);
        const bool vacant = reply && reply->owner == XCB_WINDOW_NONE;
        std::free(reply);
        // Refuse to replace an existing WM/compositor, even if invoked manually.
        if (!vacant || hasProperty(root, "_NET_SUPPORTING_WM_CHECK")
            || hasProperty(root, "_NET_SUPPORTED") || hasProperty(root, "_KDE_NET_WM_BLUR_BEHIND_REGION"))
            return;
        owner = xcb_generate_id(connection);
        const uint32_t overrideRedirect = 1;
        auto *error = xcb_request_check(connection, xcb_create_window_checked(connection, XCB_COPY_FROM_PARENT,
            owner, root, 0, 0, 1, 1, 0, XCB_WINDOW_CLASS_INPUT_OUTPUT, screens.data->root_visual,
            XCB_CW_OVERRIDE_REDIRECT, &overrideRedirect));
        ready = error == nullptr;
        std::free(error);
    }
    ~CompositorFixture()
    {
        if (!ready)
            return;
        xcb_delete_property(connection, root, intern("_NET_SUPPORTED"));
        xcb_delete_property(connection, root, intern("_KDE_NET_WM_BLUR_BEHIND_REGION"));
        xcb_set_selection_owner(connection, XCB_WINDOW_NONE, selection, XCB_CURRENT_TIME);
        xcb_destroy_window(connection, owner);
        sync();
    }
    xcb_atom_t intern(const char *name)
    {
        auto *reply = xcb_intern_atom_reply(connection,
            xcb_intern_atom(connection, false, uint16_t(std::strlen(name)), name), nullptr);
        const auto result = reply ? reply->atom : xcb_atom_t(XCB_ATOM_NONE);
        std::free(reply);
        return result;
    }
    void claim(bool enabled)
    {
        xcb_set_selection_owner(connection, enabled ? owner : xcb_window_t(XCB_WINDOW_NONE), selection, XCB_CURRENT_TIME);
        sync();
    }
    void advertiseKde()
    {
        xcb_change_property(connection, XCB_PROP_MODE_REPLACE, root,
            intern("_KDE_NET_WM_BLUR_BEHIND_REGION"), XCB_ATOM_CARDINAL, 32, 0, nullptr);
        sync();
    }
    void advertiseDeepin()
    {
        xcb_delete_property(connection, root, intern("_KDE_NET_WM_BLUR_BEHIND_REGION"));
        const xcb_atom_t supported = intern("_NET_WM_DEEPIN_BLUR_REGION_ROUNDED");
        xcb_change_property(connection, XCB_PROP_MODE_REPLACE, root, intern("_NET_SUPPORTED"),
            XCB_ATOM_ATOM, 32, 1, &supported);
        sync();
    }
    bool hasProperty(xcb_window_t window, const char *name)
    {
        auto *reply = xcb_get_property_reply(connection, xcb_get_property(connection, false,
            window, intern(name), XCB_GET_PROPERTY_TYPE_ANY, 0, 0), nullptr);
        const bool result = reply && reply->type != XCB_ATOM_NONE;
        std::free(reply);
        return result;
    }
    std::vector<uint32_t> cardinals(xcb_window_t window, const char *name)
    {
        auto *reply = xcb_get_property_reply(connection, xcb_get_property(connection, false,
            window, intern(name), XCB_ATOM_CARDINAL, 0, 16), nullptr);
        std::vector<uint32_t> result;
        if (reply && reply->type == XCB_ATOM_CARDINAL && reply->format == 32 && reply->value_len) {
            const auto *values = static_cast<const uint32_t *>(xcb_get_property_value(reply));
            result.assign(values, values + reply->value_len);
        }
        std::free(reply);
        return result;
    }
    void sync()
    {
        auto *reply = xcb_get_input_focus_reply(connection, xcb_get_input_focus(connection), nullptr);
        std::free(reply);
    }
    xcb_connection_t *connection = nullptr;
    xcb_window_t root = XCB_WINDOW_NONE, owner = XCB_WINDOW_NONE;
    xcb_atom_t selection = XCB_ATOM_NONE;
    bool ready = false;
};

// Window data and WM capability live on different XIDs. The reader checks the
// actual property type and format, not a Qt-side cache or the setter's result.
class DecorationFixture : public CompositorFixture {
public:
    void advertise(const char *protocol = "_DEEPIN_CHAMELEON") {
        const xcb_atom_t value = intern(protocol);
        xcb_change_property(connection, XCB_PROP_MODE_REPLACE, root, intern("_NET_SUPPORTED"), XCB_ATOM_ATOM, 32, 1, &value);
        sync();
    }
    void put(xcb_window_t window, const QByteArray &data, xcb_atom_t type = XCB_ATOM_NONE) {
        const auto key = intern("_XSETTINGS_SETTINGS");
        xcb_change_property(connection, XCB_PROP_MODE_REPLACE, window, key, type ? type : key,
                            8, uint32_t(data.size()), data.constData());
        sync();
    }
    QByteArray get(xcb_window_t window, xcb_atom_t type = XCB_ATOM_NONE) {
        const auto key = intern("_XSETTINGS_SETTINGS");
        auto *r = xcb_get_property_reply(connection, xcb_get_property(connection, false, window, key,
                                          XCB_GET_PROPERTY_TYPE_ANY, 0, 32768), nullptr);
        QByteArray data;
        if (r && r->type == (type ? type : key) && r->format == 8 && !r->bytes_after)
            data = QByteArray(static_cast<const char *>(xcb_get_property_value(r)), xcb_get_property_value_length(r));
        std::free(r);
        return data;
    }
};

class LinuxTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void initTestCase()
    {
        QVERIFY2(qEnvironmentVariableIntValue("GXDE_ISOLATED_WINDOW_TEST") == 1,
            "Run through the CTest private dbus-run-session/xvfb-run wrapper; never on a live desktop");
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("xcb"));
        QVERIFY(QDBusConnection::sessionBus().isConnected());
        qDBusRegisterMetaType<AccentValue>();
    }
    void decorationIsWindowLocal() {
        DecorationFixture x;
        QVERIFY2(x.ready, "requires a new private X server without a WM");
        auto effects = createWindowEffects();
        QWindow main, other;
        QWindow child(&main);
        QWindow transient;
        transient.setTransientParent(&main);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Busy);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Ok);
        QVERIFY(!main.handle()); // no premature creation before the caller picks its alpha format
        QCOMPARE(effects->setDecorationScheme(child, DecorationScheme::Light).code, Code::Invalid);
        QCOMPARE(effects->setDecorationScheme(transient, DecorationScheme::Dark).code, Code::Invalid);
        QSurfaceFormat format;
        format.setAlphaBufferSize(8);
        main.setFormat(format);
        main.show(); other.show();
        QVERIFY(QTest::qWaitForWindowExposed(&main));
        const auto id = xcb_window_t(main.winId()), peer = xcb_window_t(other.winId());
        const auto flags = main.flags(); const auto actualFormat = main.format();
        const auto scheme = QGuiApplication::styleHints()->colorScheme();
        const auto peerProperty = QByteArray::fromHex("00000000 12000000 00000000");
        x.put(peer, peerProperty);
        x.advertise("_DEEPIN_CHAMELEON_THEME"); // the legacy marker is not enough
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Unsupported);
        QVERIFY(!x.hasProperty(id, "_XSETTINGS_SETTINGS"));
        x.advertise();
        const auto dark = QByteArray::fromHex("00000000 01000000 01000000 01000500 7468656d65000000 01000000 04000000 6461726b");
        const auto light = QByteArray::fromHex("00000000 02000000 01000000 01000500 7468656d65000000 02000000 05000000 6c69676874000000");
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Ok);
        QCOMPARE(x.get(id), dark);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Ok);
        QCOMPARE(x.get(id), dark); // the serial was not advanced by a duplicate request
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Light).code, Code::Ok);
        QCOMPARE(x.get(id), light);
        x.advertise("_DEEPIN_CHAMELEON_THEME"); // WM changed; withdrawal must still work
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Ok);
        QVERIFY(!x.hasProperty(id, "_XSETTINGS_SETTINGS"));
        QCOMPARE(x.get(peer), peerProperty);
        QVERIFY(!x.hasProperty(x.root, "_XSETTINGS_SETTINGS"));
        QCOMPARE(QGuiApplication::styleHints()->colorScheme(), scheme);
        QCOMPARE(main.winId(), WId(id)); QCOMPARE(main.flags(), flags); QCOMPARE(main.format(), actualFormat);
        QVERIFY(main.isVisible() && !main.flags().testFlag(Qt::FramelessWindowHint));
    }
    void decorationPreservesExistingWindowSettings() {
        DecorationFixture x;
        QVERIFY(x.ready); x.advertise();
        auto effects = createWindowEffects();
        QWindow main; main.create(); const auto id = xcb_window_t(main.winId());
        const auto radius = QByteArray::fromHex("0000000c") + "windowRadius" + QByteArray::fromHex("00000006 00000012");
        const auto name = QByteArray::fromHex("01000005 7468656d65000000");
        const auto old = name + QByteArray::fromHex("00000007 00000008") + "previous";
        const auto ink = QByteArray::fromHex("02000003 696e6b00 00000006 111122223333ffff");
        x.put(id, QByteArray::fromHex("01000000 00000007 00000003") + radius + old + ink);
        const auto changed = name + QByteArray::fromHex("00000008 00000004") + "dark";
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Ok);
        QCOMPARE(x.get(id), QByteArray::fromHex("01000000 00000008 00000003") + radius + changed + ink);
        // A second XSettings producer changes the color *after* we set the theme.
        const auto newInk = QByteArray::fromHex("02000003 696e6b00 00000009 777788889999ffff");
        x.put(id, QByteArray::fromHex("01000000 00000009 00000003") + radius + changed + newInk);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Ok);
        const auto restored = name + QByteArray::fromHex("0000000a 00000008") + "previous";
        QCOMPARE(x.get(id), QByteArray::fromHex("01000000 0000000a 00000003") + radius + restored + newInk);
        // A preexisting document without a theme must not disappear on withdrawal.
        x.put(id, QByteArray::fromHex("01000000 0000000b 00000001") + radius);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Light).code, Code::Ok);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Ok);
        QCOMPARE(x.get(id), QByteArray::fromHex("01000000 0000000d 00000001") + radius);
    }
    void decorationReleasesOnlyItsOwnOverride() {
        DecorationFixture x;
        QVERIFY(x.ready); x.advertise();
        auto effects = createWindowEffects(); QWindow main; main.create();
        const auto id = xcb_window_t(main.winId());
        const auto foreign = QByteArray::fromHex("00000000 09000000 01000000 01000500 7468656d65000000 09000000 05000000 6c69676874000000");
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Ok);
        x.put(id, foreign);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Busy);
        QCOMPARE(x.get(id), foreign);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Light).code, Code::Ok);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Ok);
        QCOMPARE(x.get(id), foreign); // matching foreign value was not adopted
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Ok);
        main.destroy();
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Busy);
        main.create();
        const auto next = xcb_window_t(main.winId());
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Ok);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::FollowSystem).code, Code::Ok);
        QVERIFY(!x.hasProperty(next, "_XSETTINGS_SETTINGS")); // no saved theme from the destroyed surface
    }
    void decorationRefusesUnsafeWindowData() {
        DecorationFixture x;
        QVERIFY(x.ready); x.advertise();
        auto effects = createWindowEffects(); QWindow main; main.create(); const auto id = xcb_window_t(main.winId());
        for (const auto &broken : {QByteArray("short"), QByteArray(65537, 'x'),
                 QByteArray::fromHex("00000000 01000000 01000000 01000500 7468656d65000000 01000000 ffffffff")}) {
            x.put(id, broken);
            QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Light).code, Code::Busy);
            QCOMPARE(x.get(id), broken);
        }
        x.put(id, "other protocol", XCB_ATOM_STRING);
        QCOMPARE(effects->setDecorationScheme(main, DecorationScheme::Dark).code, Code::Busy);
        QCOMPARE(x.get(id, XCB_ATOM_STRING), QByteArray("other protocol"));
        QCOMPARE(effects->setDecorationScheme(main, static_cast<DecorationScheme>(99)).code, Code::Invalid);
        Status offThread;
        std::thread t([&] { offThread = effects->setDecorationScheme(main, DecorationScheme::Light); });
        t.join(); QCOMPARE(offThread.code, Code::Invalid);
    }
    void fallbackTracksApplicationPalette()
    {
        const QPalette original = QGuiApplication::palette();
        struct RestorePalette {
            const QPalette &value;
            ~RestorePalette() { QGuiApplication::setPalette(value); }
        } restore{original};
        auto theme = createPlatformTheme();
        QSignalSpy changed(theme.get(), &PlatformTheme::changed);
        QPalette palette = original;
        palette.setColor(QPalette::Highlight, QColor(17, 121, 203));
        palette.setColor(QPalette::Window, QColor(24, 24, 24));
        palette.setColor(QPalette::WindowText, Qt::white);
        QGuiApplication::setPalette(palette);
        QTRY_COMPARE(theme->snapshot().accent, QColor(17, 121, 203));
#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0)
        const auto preference = QGuiApplication::styleHints()->colorScheme();
        QCOMPARE(theme->snapshot().dark, preference != Qt::ColorScheme::Light);
#else
        QVERIFY(theme->snapshot().dark);
#endif
        QVERIFY(!changed.isEmpty());
    }
    void portalAndGxdeUpdates()
    {
        Services service;
        QVERIFY(service.start());
        auto theme = createPlatformTheme();
        QSignalSpy changed(theme.get(), &PlatformTheme::changed);
        QTRY_VERIFY(theme->snapshot().dark);
        QTRY_COMPARE(theme->snapshot().accent, QColor::fromRgbF(0.2, 0.4, 0.6));
        QTRY_COMPARE(theme->snapshot().wallpaper, QUrl(service.appearance.wallpaper));
        service.settings.scheme = 2;
        service.settings.notifyScheme();
        QTRY_VERIFY(!theme->snapshot().dark);
        service.appearance.wallpaper = QStringLiteral("file:///isolated/another%20wallpaper.png");
        service.appearance.notifyWallpaper();
        QTRY_COMPARE(theme->snapshot().wallpaper, QUrl(service.appearance.wallpaper));
        service.appearance.wallpaper = QStringLiteral("file:///isolated/invalidated.png");
        service.invalidateWallpaper();
        QTRY_COMPARE(theme->snapshot().wallpaper, QUrl(service.appearance.wallpaper));
        service.settings.accent = QVariant::fromValue(AccentValue{-1.0, 0.5, 0.5});
        service.settings.notifyAccent();
        QTRY_COMPARE(theme->snapshot().accent, QGuiApplication::palette().color(QPalette::Highlight));
        service.settings.scheme = 1;
        service.settings.notifyScheme();
        QTRY_VERIFY(theme->snapshot().dark);
        service.stopPortal();
        QTRY_VERIFY(!theme->snapshot().dark); // GXDE's still-present light theme.
        QVERIFY(service.startPortal());
        QTRY_VERIFY(theme->snapshot().dark);
        QVERIFY(!changed.isEmpty());
        service.stopAppearance();
        QTRY_VERIFY(theme->snapshot().wallpaper != QUrl(service.appearance.wallpaper));
    }
    void oldPortalNestedVariants()
    {
        Services service;
        service.settings.legacy = true;
        QVERIFY(service.start());
        auto theme = createPlatformTheme();
        QTRY_VERIFY(theme->snapshot().dark);
        QTRY_COMPARE(theme->snapshot().accent, QColor::fromRgbF(0.2, 0.4, 0.6));
        service.settings.scheme = 2;
        service.settings.notifyScheme();
        QTRY_VERIFY(!theme->snapshot().dark);
        service.settings.scheme = 1;
        service.settings.notifyScheme();
        QTRY_VERIFY(theme->snapshot().dark);
        service.settings.SettingChanged(QStringLiteral("org.freedesktop.appearance"),
            QStringLiteral("color-scheme"), QDBusVariant(QStringLiteral("1")));
        QTRY_VERIFY(!theme->snapshot().dark); // Wrong D-Bus type must not override the native light theme.
    }
    void wallpaperReplacementNotifiesWithPreservedTimestamp()
    {
        QTemporaryDir directory;
        QVERIFY(directory.isValid());
        const QString path = directory.filePath(QStringLiteral("wallpaper.png"));
        QImage image(2, 2, QImage::Format_RGB32);
        image.fill(Qt::red);
        QVERIFY(image.save(path));
        const QDateTime originalStamp = QFileInfo(path).lastModified();
        Services service;
        service.appearance.wallpaper = QUrl::fromLocalFile(path).toString();
        QVERIFY(service.start());
        auto theme = createPlatformTheme();
        QTRY_COMPARE(theme->snapshot().wallpaper, QUrl::fromLocalFile(path));
        QTRY_VERIFY(theme->snapshot().dark);
        QTRY_COMPARE(theme->snapshot().accent, QColor::fromRgbF(0.2, 0.4, 0.6));
        QSignalSpy changed(theme.get(), &PlatformTheme::changed);
        QSaveFile replacement(path);
        QVERIFY(replacement.open(QIODevice::WriteOnly));
        image.fill(Qt::blue);
        QVERIFY(image.save(&replacement, "PNG"));
        QVERIFY(replacement.commit());
        QFile retainedTimestamp(path);
        QVERIFY(retainedTimestamp.open(QIODevice::ReadWrite));
        QVERIFY(retainedTimestamp.setFileTime(originalStamp, QFileDevice::FileModificationTime));
        retainedTimestamp.close();
        QTRY_VERIFY(!changed.isEmpty());
        QCOMPARE(theme->snapshot().wallpaper, QUrl::fromLocalFile(path));
        QCOMPARE(QImage(path).pixelColor(0, 0), QColor(Qt::blue));
    }
    void actualWindowFallbackAndFramePolicy()
    {
        CompositorFixture compositor;
        QVERIFY2(compositor.ready, "The test requires a pristine private Xvfb display");
        auto effects = createWindowEffects();
        QWindow window;
        window.setFlags(Qt::Window | Qt::WindowMinimizeButtonHint | Qt::WindowCloseButtonHint);
        window.resize(240, 150);
        QVERIFY(effects->setFrameless(window, true));
        QVERIFY(window.flags().testFlag(Qt::WindowMinimizeButtonHint));
        QVERIFY(window.flags().testFlag(Qt::FramelessWindowHint));
        QVERIFY(!effects->startMove(window));
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        const auto blur = effects->setBackdrop(window, Backdrop::Blur);
        QCOMPARE(blur.code, Code::Unsupported);
        QVERIFY(!blur.message.isEmpty());
        QCOMPARE(effects->setBackdrop(window, Backdrop::Mica).code, Code::Unsupported);
        QCOMPARE(effects->setFrameless(window, false).code, Code::Busy);
        QVERIFY(window.flags().testFlag(Qt::FramelessWindowHint));
        QVERIFY(!effects->startResize(window, {}));
        QVERIFY(!effects->startResize(window, Qt::LeftEdge | Qt::RightEdge));
        QVERIFY(!effects->startResize(window, Qt::TopEdge | Qt::BottomEdge));
        window.setMinimumWidth(window.width());
        window.setMaximumWidth(window.width());
        QVERIFY(!effects->startResize(window, Qt::LeftEdge));
        QVERIFY(effects->setBackdrop(window, Backdrop::None));
        window.hide();
        QVERIFY(effects->setFrameless(window, false));
        QVERIFY(!window.flags().testFlag(Qt::FramelessWindowHint));
        QWindow child(&window);
        QCOMPARE(effects->setFrameless(child, true).code, Code::Invalid);
        Status offThread;
        std::thread worker([&] { offThread = effects->setBackdrop(window, Backdrop::Blur); });
        worker.join();
        QCOMPARE(offThread.code, Code::Invalid);
    }
    void compositorNegotiationAndResize()
    {
        CompositorFixture compositor;
        QVERIFY(compositor.ready);
        auto effects = createWindowEffects();
        QWindow window;
        window.resize(320, 180);
        // Atom existence and a root property alone cannot make blur supported.
        compositor.advertiseKde();
        QCOMPARE(effects->setBackdrop(window, Backdrop::Blur).code, Code::Unsupported);
        compositor.claim(true);
        QVERIFY(effects->setBackdrop(window, Backdrop::Blur));
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        const auto id = xcb_window_t(window.winId());
        auto expected = [&] {
            return std::vector<uint32_t>{0, 0,
                uint32_t(qRound(window.width() * window.devicePixelRatio())),
                uint32_t(qRound(window.height() * window.devicePixelRatio()))};
        };
        QTRY_VERIFY(compositor.cardinals(id, "_KDE_NET_WM_BLUR_BEHIND_REGION") == expected());
        window.resize(410, 220);
        QTRY_VERIFY(compositor.cardinals(id, "_KDE_NET_WM_BLUR_BEHIND_REGION") == expected());
        QVERIFY(effects->setBackdrop(window, Backdrop::None));
        QVERIFY(!compositor.hasProperty(id, "_KDE_NET_WM_BLUR_BEHIND_REGION"));
        compositor.advertiseDeepin();
        QVERIFY(effects->setBackdrop(window, Backdrop::Blur));
        auto rounded = expected();
        rounded.push_back(0);
        rounded.push_back(0);
        QCOMPARE(compositor.cardinals(id, "_NET_WM_DEEPIN_BLUR_REGION_ROUNDED"), rounded);
        compositor.claim(false);
        QCOMPARE(effects->setBackdrop(window, Backdrop::Blur).code, Code::Unsupported);
        effects.reset();
        QVERIFY(!compositor.hasProperty(id, "_NET_WM_DEEPIN_BLUR_REGION_ROUNDED"));
    }
};

int main(int argc, char **argv)
{
    if (qEnvironmentVariableIntValue("GXDE_ISOLATED_WINDOW_TEST") != 1)
        return 2;
    QTemporaryDir home;
    if (!home.isValid())
        return 2;
    qputenv("HOME", home.path().toUtf8());
    qputenv("XDG_CONFIG_HOME", home.path().toUtf8());
    qputenv("GSETTINGS_BACKEND", "memory");
    QGuiApplication app(argc, argv);
    LinuxTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "linux_test.moc"
