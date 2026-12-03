#include "AppEnvironment.h"
#include "UiImports.h"

#include <QApplication>
#include <QDataStream>
#include <QDBusConnection>
#include <QFile>
#include <QPalette>
#include <QPlatformSurfaceEvent>
#include <QProcess>
#include <QStyleHints>
#include <QSurfaceFormat>
#include <QTest>
#include <QWindow>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <optional>
#include <unistd.h>

namespace {
QByteArray namespaceId(const char *path)
{
    char value[128];
    const auto size = ::readlink(path, value, sizeof value);
    return size > 0 && size < ssize_t(sizeof value) ? QByteArray(value, size) : QByteArray();
}

bool isolated()
{
    const auto net = namespaceId("/proc/self/ns/net"), pid = namespaceId("/proc/self/ns/pid");
    const auto bus = qgetenv("DBUS_SESSION_BUS_ADDRESS");
    return qgetenv("W4_CHATDECORATION_PRIVATE") == "1"
        && !net.isEmpty() && !pid.isEmpty()
        && !qEnvironmentVariableIsEmpty("W4_PARENT_NET") && qgetenv("W4_PARENT_NET") != net
        && !qEnvironmentVariableIsEmpty("W4_PARENT_PID") && qgetenv("W4_PARENT_PID") != pid
        && qgetenv("DISPLAY") == ":97" && qgetenv("HOME") == "/tmp/w4-chatdecoration-home"
        && qgetenv("XDG_RUNTIME_DIR") == "/run/w4-chatdecoration"
        && qgetenv("XDG_CURRENT_DESKTOP") == "W4-DecorationProtocol"
        && qgetenv("QT_QPA_PLATFORM") == "xcb" && qgetenv("GSETTINGS_BACKEND") == "memory"
        && (bus.startsWith("unix:path=/tmp/") || bus.startsWith("unix:abstract=/tmp/"));
}

// The same bwrap/Xvfb isolation as the appearance witness, but a separate server
// used exclusively for synthetic protocol acceptance. Forward Qt test selectors
// verbatim; neither a host display nor a user-session shell is used as a fallback.
int runPrivate(const QStringList &testArguments)
{
    const auto net = namespaceId("/proc/self/ns/net"), pid = namespaceId("/proc/self/ns/pid");
    if (net.isEmpty() || pid.isEmpty())
        return 2;
    QStringList arguments{
        "--die-with-parent", "--new-session", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--tmpfs", "/run", "--dir", "/var/lib/xkb", "--dir", "/etc",
        "--ro-bind", "/etc/alternatives", "/etc/alternatives", "--ro-bind", "/etc/fonts", "/etc/fonts",
        "--ro-bind", "/etc/machine-id", "/etc/machine-id", "--ro-bind", "/etc/passwd", "/etc/passwd",
        "--ro-bind", "/etc/group", "/etc/group", "--tmpfs", "/usr/share/dbus-1/services",
        "--tmpfs", "/usr/share/glib-2.0/schemas", "--ro-bind", QCoreApplication::applicationFilePath(), "/w4/test",
        "--dir", "/tmp/w4-chatdecoration-home", "--dir", "/run/w4-chatdecoration",
        "--dir", "/run/w4-chatdecoration/empty-share", "--chdir", "/tmp", "--cap-drop", "ALL",
        "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp/w4-chatdecoration-home",
        "--setenv", "XDG_RUNTIME_DIR", "/run/w4-chatdecoration",
        "--setenv", "XDG_DATA_DIRS", "/run/w4-chatdecoration/empty-share",
        "--setenv", "XDG_CURRENT_DESKTOP", "W4-DecorationProtocol", "--setenv", "XDG_SESSION_TYPE", "x11",
        "--setenv", "GSETTINGS_BACKEND", "memory", "--setenv", "QT_QPA_PLATFORM", "xcb",
        "--setenv", "QT_QUICK_BACKEND", "software", "--setenv", "QT_QUICK_CONTROLS_STYLE", "Fusion",
        "--setenv", "QT_SCALE_FACTOR", "1", "--setenv", "LC_ALL", "C.UTF-8",
        "--setenv", "W4_CHATDECORATION_PRIVATE", "1",
        "--setenv", "W4_PARENT_NET", QString::fromLatin1(net), "--setenv", "W4_PARENT_PID", QString::fromLatin1(pid),
        "xvfb-run", "-n", "97", "-e", "/dev/stderr", "-s", "-screen 0 800x600x24 -nolisten tcp",
        "dbus-run-session", "--", "/w4/test", "--private-x11"
    };
    arguments.append(testArguments);
    QProcess child;
    child.setProcessChannelMode(QProcess::ForwardedChannels);
    child.start("bwrap", arguments);
    if (!child.waitForStarted(2500)) {
        qCritical().noquote() << "Cannot start private decoration fixture:" << child.errorString();
        return 2;
    }
    if (!child.waitForFinished(25000)) {
        child.kill();
        child.waitForFinished(1500);
        qCritical("Private decoration fixture exceeded its bounded runtime");
        return 2;
    }
    return child.exitStatus() == QProcess::NormalExit ? child.exitCode() : 2;
}

template<class T> auto reply(T *value)
{
    return std::unique_ptr<T, decltype(&std::free)>(value, &std::free);
}

struct WindowSettings {
    bool present = false;
    QVariantMap entries;
    QByteArray bytes;
};

// Independent observation of the actual window's X property. No preference,
// bridge status, Qt-side echo, or W5 serializer is used as the result oracle.
class SyntheticDecorationProtocol {
public:
    bool start()
    {
#if QT_CONFIG(xcb)
        auto *native = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        connection = native ? native->connection() : nullptr;
#endif
        if (!connection || xcb_connection_has_error(connection))
            return false;
        const auto screens = xcb_setup_roots_iterator(xcb_get_setup(connection));
        if (!screens.rem)
            return false;
        root = screens.data->root;
        supported = intern("_NET_SUPPORTED");
        settings = intern("_XSETTINGS_SETTINGS");
        const auto capability = intern("_DEEPIN_CHAMELEON");
        if (!supported || !settings || !capability)
            return false;
        const auto previous = property(root, supported);
        if (!previous || previous->type != XCB_ATOM_NONE)
            return false; // A fresh test-owned server, never an existing WM session.
        advertised = checked(xcb_change_property_checked(connection, XCB_PROP_MODE_REPLACE,
            root, supported, XCB_ATOM_ATOM, 32, 1, &capability));
        return advertised;
    }

    ~SyntheticDecorationProtocol()
    {
        if (advertised)
            checked(xcb_delete_property_checked(connection, root, supported));
    }

    xcb_window_t root = XCB_WINDOW_NONE;

    std::optional<WindowSettings> read(xcb_window_t window) const
    {
        const auto data = property(window, settings);
        if (!data || data->bytes_after)
            return std::nullopt;
        WindowSettings result;
        if (data->type == XCB_ATOM_NONE)
            return result; // Actual absence, not a failed read treated as success.
        if (data->type != settings || data->format != 8)
            return std::nullopt;
        result.present = true;
        result.bytes = QByteArray(static_cast<const char *>(xcb_get_property_value(data.get())),
                                  xcb_get_property_value_length(data.get()));
        if (result.bytes.size() < 12 || (result.bytes[0] != 0 && result.bytes[0] != 1))
            return std::nullopt;
        QDataStream stream(result.bytes);
        stream.setByteOrder(result.bytes[0] == 0 ? QDataStream::LittleEndian : QDataStream::BigEndian);
        stream.skipRawData(4);
        quint32 serial = 0, count = 0;
        stream >> serial >> count;
        if (count > quint32(result.bytes.size() / 8))
            return std::nullopt;
        auto padded = [&](quint32 length) {
            if (length > 65536 || ((length + 3u) & ~3u) > stream.device()->bytesAvailable()) {
                stream.setStatus(QDataStream::ReadCorruptData);
                return QByteArray();
            }
            QByteArray value(length, '\0');
            stream.readRawData(value.data(), int(length));
            stream.skipRawData(int((4 - length % 4) % 4));
            return value;
        };
        for (quint32 index = 0; index < count; ++index) {
            quint8 type = 0, unused = 0;
            quint16 nameLength = 0;
            stream >> type >> unused >> nameLength;
            const auto name = QString::fromLatin1(padded(nameLength));
            stream >> serial;
            if (result.entries.contains(name))
                return std::nullopt;
            if (type == 0) {
                qint32 value = 0;
                stream >> value;
                result.entries.insert(name, value);
            } else if (type == 1) {
                quint32 length = 0;
                stream >> length;
                result.entries.insert(name, padded(length));
            } else if (type == 2) {
                result.entries.insert(name, padded(8));
            } else {
                return std::nullopt;
            }
            if (stream.status() != QDataStream::Ok)
                return std::nullopt;
        }
        return stream.status() == QDataStream::Ok && stream.atEnd()
            ? std::optional<WindowSettings>(std::move(result)) : std::nullopt;
    }

    bool put(xcb_window_t window, const QByteArray &bytes) const
    {
        return checked(xcb_change_property_checked(connection, XCB_PROP_MODE_REPLACE,
            window, settings, settings, 8, uint32_t(bytes.size()), bytes.constData()));
    }

private:
    xcb_connection_t *connection = nullptr;
    xcb_atom_t supported = XCB_ATOM_NONE, settings = XCB_ATOM_NONE;
    bool advertised = false;

    xcb_atom_t intern(const char *name) const
    {
        const auto value = reply(xcb_intern_atom_reply(connection,
            xcb_intern_atom(connection, false, uint16_t(std::strlen(name)), name), nullptr));
        return value ? value->atom : xcb_atom_t(XCB_ATOM_NONE);
    }
    std::unique_ptr<xcb_get_property_reply_t, decltype(&std::free)> property(xcb_window_t window, xcb_atom_t key) const
    {
        return reply(xcb_get_property_reply(connection,
            xcb_get_property(connection, false, window, key, XCB_GET_PROPERTY_TYPE_ANY, 0, 16384), nullptr));
    }
    bool checked(xcb_void_cookie_t operation) const
    {
        return !reply(xcb_request_check(connection, operation)) && !xcb_connection_has_error(connection);
    }
};

QByteArray existingSettings()
{
    // A foreign producer's legitimate per-window radius and theme, not a W4 preference.
    QByteArray bytes;
    QDataStream stream(&bytes, QIODevice::WriteOnly);
    stream.setByteOrder(QDataStream::LittleEndian);
    stream << quint32(0) << quint32(7) << quint32(2);
    stream << quint8(0) << quint8(0) << quint16(12);
    stream.writeRawData("windowRadius", 12);
    stream << quint32(7) << qint32(18);
    stream << quint8(1) << quint8(0) << quint16(5);
    stream.writeRawData("theme\0\0\0", 8);
    stream << quint32(7) << quint32(8);
    stream.writeRawData("previous", 8);
    return bytes;
}

class SurfaceEvents final : public QObject {
public:
    int created = 0, destroyed = 0;
    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::PlatformSurface) {
            const auto kind = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType();
            if (kind == QPlatformSurfaceEvent::SurfaceCreated)
                ++created;
            else if (kind == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed)
                ++destroyed;
        }
        return false;
    }
};
} // namespace

class ChatDecorationConsumer final : public QObject {
    Q_OBJECT
private slots:
    void initTestCase()
    {
        QVERIFY2(isolated(), "The test must own its private X server and session bus");
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("xcb"));
        QVERIFY(QDBusConnection::sessionBus().isConnected());
        qInfo("SYNTHETIC protocol acceptance only: no compositor, titlebar renderer, or rendered color proof");
    }

    void explicitModeTracksNativeSurfaces()
    {
        SyntheticDecorationProtocol protocol;
        QVERIFY2(protocol.start(), "Cannot advertise synthetic capability on a fresh private X server");
        auto host = createShellHost();
        AppEnvironment env(*host);
        QWindow subject, unrelated;
        subject.setTitle("W4 bound chat protocol subject");
        unrelated.setTitle("W4 unrelated normal window");
        subject.resize(240, 160);
        unrelated.resize(200, 140);
        SurfaceEvents surfaces;
        subject.installEventFilter(&surfaces);
        const auto palette = QApplication::palette();
        const auto systemScheme = QGuiApplication::styleHints()->colorScheme();
        const auto flags = subject.flags();

        // QML can select its explicit mode before AppEnvironment binds the root.
        // The W4 caller must retain that mode without forcing alpha-format creation.
        env.platform.setChatDecorationScheme(Qt::ColorScheme::Dark);
        QVERIFY(!subject.handle());
        env.platform.bindChatMainWindow(subject);
        QCoreApplication::processEvents();
        QVERIFY(!subject.handle());
        QCOMPARE(surfaces.created, 0);
        QSurfaceFormat format;
        format.setAlphaBufferSize(8);
        subject.setFormat(format);
        subject.show();
        unrelated.show();
        QVERIFY(QTest::qWaitForWindowExposed(&subject));
        QVERIFY(QTest::qWaitForWindowExposed(&unrelated));
        QCOMPARE(surfaces.created, 1);
        QVERIFY(subject.format().alphaBufferSize() >= 8);
        const auto first = xcb_window_t(subject.winId()), peer = xcb_window_t(unrelated.winId());
        const auto firstSettings = protocol.read(first);
        QVERIFY(firstSettings && firstSettings->present);
        QCOMPARE(firstSettings->entries.value("theme").toByteArray(), QByteArray("dark"));
        auto untouched = [&] {
            const auto other = protocol.read(peer), root = protocol.read(protocol.root);
            return other && !other->present && root && !root->present;
        };
        QVERIFY(untouched());

        env.platform.setChatDecorationScheme(Qt::ColorScheme::Light);
        const auto light = protocol.read(first);
        QVERIFY(light && light->present);
        QCOMPARE(light->entries.value("theme").toByteArray(), QByteArray("light"));
        QVERIFY(light->entries != firstSettings->entries);
        QVERIFY(untouched());

        env.platform.setChatDecorationScheme(Qt::ColorScheme::Unknown); // FollowSystem
        const auto following = protocol.read(first);
        QVERIFY(following && !following->present);
        QVERIFY(untouched());

        env.platform.setChatDecorationScheme(Qt::ColorScheme::Dark);
        const auto retained = protocol.read(first);
        QVERIFY(retained && retained->entries.value("theme").toByteArray() == "dark");
        subject.destroy();
        QCoreApplication::processEvents();
        QVERIFY(!subject.handle());
        QCOMPARE(surfaces.destroyed, 1);
        // Same QWindow and retained mode; no setter or rebind after destruction.
        subject.show();
        QVERIFY(QTest::qWaitForWindowExposed(&subject));
        QCOMPARE(surfaces.created, 2);
        const auto recreated = xcb_window_t(subject.winId());
        QVERIFY(recreated != first);
        const auto replayed = protocol.read(recreated);
        QVERIFY(replayed && replayed->present);
        QCOMPARE(replayed->entries.value("theme").toByteArray(), QByteArray("dark"));
        env.platform.setChatDecorationScheme(Qt::ColorScheme::Unknown);
        const auto released = protocol.read(recreated);
        QVERIFY(released && !released->present);
        QVERIFY(untouched());
        QCOMPARE(subject.flags(), flags);
        QVERIFY(subject.isVisible() && !subject.flags().testFlag(Qt::FramelessWindowHint));
        QCOMPARE(QApplication::palette(), palette);
        QCOMPARE(QGuiApplication::styleHints()->colorScheme(), systemScheme);
    }

    void followSystemRestoresOnlyBoundWindow()
    {
        SyntheticDecorationProtocol protocol;
        QVERIFY2(protocol.start(), "Cannot advertise synthetic capability on a fresh private X server");
        auto host = createShellHost();
        AppEnvironment env(*host);
        QWindow subject, unrelated;
        subject.resize(240, 160);
        unrelated.resize(200, 140);
        subject.show();
        unrelated.show();
        QVERIFY(QTest::qWaitForWindowExposed(&subject));
        QVERIFY(QTest::qWaitForWindowExposed(&unrelated));
        const auto id = xcb_window_t(subject.winId()), peer = xcb_window_t(unrelated.winId());
        const auto original = existingSettings();
        QVERIFY(protocol.put(id, original));
        QVERIFY(protocol.put(peer, original));
        const auto baseline = protocol.read(id);
        QVERIFY(baseline && baseline->present);
        QCOMPARE(baseline->entries.value("theme").toByteArray(), QByteArray("previous"));
        QCOMPARE(baseline->entries.value("windowRadius").toInt(), 18);
        auto untouched = [&] {
            const auto other = protocol.read(peer), root = protocol.read(protocol.root);
            return other && other->present && other->bytes == original && root && !root->present;
        };
        QVERIFY(untouched());

        env.platform.bindChatMainWindow(subject);
        env.platform.setChatDecorationScheme(Qt::ColorScheme::Unknown);
        const auto initiallyFollowing = protocol.read(id);
        QVERIFY(initiallyFollowing && initiallyFollowing->bytes == original);
        QVERIFY(untouched());
        for (const auto mode : {Qt::ColorScheme::Dark, Qt::ColorScheme::Light}) {
            env.platform.setChatDecorationScheme(mode);
            const auto changed = protocol.read(id);
            QVERIFY(changed && changed->present);
            auto expected = baseline->entries;
            expected.insert("theme", mode == Qt::ColorScheme::Dark ? QByteArray("dark") : QByteArray("light"));
            QCOMPARE(changed->entries, expected);
            QVERIFY(untouched());
        }
        env.platform.setChatDecorationScheme(Qt::ColorScheme::Unknown);
        const auto restored = protocol.read(id);
        QVERIFY(restored && restored->present);
        QCOMPARE(restored->entries, baseline->entries); // Ignore protocol bookkeeping serials.
        QVERIFY(untouched());
        QCOMPARE(subject.winId(), WId(id));
        QVERIFY(subject.isVisible());
    }
};

int main(int argc, char **argv)
{
    const bool child = argc >= 2 && QByteArray(argv[1]) == "--private-x11";
    if (!child) {
        QCoreApplication app(argc, argv);
        return runPrivate(app.arguments().mid(1));
    }
    // Refuse before QApplication could connect to any inherited/user display.
    if (!isolated() || !QFile::setPermissions("/run/w4-chatdecoration",
            QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner)) {
        std::fputs("Refusing a nonisolated decoration-protocol run\n", stderr);
        return 2;
    }
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    app.setOrganizationName("GXDE");
    app.setApplicationName("gxde-aios-desktop");
    auto arguments = app.arguments();
    arguments.removeAt(1);
    ChatDecorationConsumer test;
    return QTest::qExec(&test, arguments);
}

#include "tst_chatdecoration_x11.moc"
