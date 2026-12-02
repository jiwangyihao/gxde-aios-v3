#include "../../native_channel.h"

#include <QCoreApplication>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QScopeGuard>
#include <QSet>
#include <QtTest>

#include <cerrno>
#include <chrono>
#include <cstdio>
#include <iostream>
#include <poll.h>
#include <signal.h>
#include <sys/prctl.h>
#include <sys/types.h>
#include <thread>
#include <unistd.h>
#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/keysym.h>
#include <X11/extensions/XTest.h>
#include <X11/extensions/Xrandr.h>
#undef Status

using namespace gxde::platform;
using namespace gxde::platform::detail;

namespace {
constexpr int fixtureWidth = 163;
constexpr int fixtureHeight = 103;
const Permit allowed = [] { return true; };

void identify(Display *display, Window window, const char *name)
{
    XStoreName(display, window, name);
    XClassHint hint{const_cast<char *>(name), const_cast<char *>("GxdeX11Fixture")};
    XSetClassHint(display, window, &hint);
    const unsigned long pid = getpid();
    XChangeProperty(display, window, XInternAtom(display, "_NET_WM_PID", False), XA_CARDINAL,
                    32, PropModeReplace, reinterpret_cast<const unsigned char *>(&pid), 1);
}

void send(const QJsonObject &object)
{
    const auto bytes = QJsonDocument(object).toJson(QJsonDocument::Compact);
    std::cout.write(bytes.constData(), bytes.size());
    std::cout << '\n' << std::flush;
}

int fixture(const char *displayName)
{
    Display *display = XOpenDisplay(displayName);
    if (!display)
        return 10;
    QJsonArray windows;
    for (int index = 0; index < 3; ++index) {
        const int screen = index == 2 ? 1 : 0;
        if (screen >= ScreenCount(display))
            return 11;
        const auto window = XCreateSimpleWindow(display, RootWindow(display, screen), index == 1 ? 350 : 40,
                                                60, fixtureWidth, fixtureHeight, 0, 0, 0);
        const auto name = QByteArray("gxde-x11-fixture-") + QByteArray::number(index);
        identify(display, window, name.constData());
        XSelectInput(display, window, ButtonPressMask | ButtonReleaseMask | KeyPressMask | KeyReleaseMask | PointerMotionMask);
        XMapWindow(display, window);
        windows.append(qint64(window));
    }
    XSync(display, False);
    send({{QStringLiteral("windows"), windows}});
    QJsonArray events;
    const auto collect = [&] {
        while (XEventsQueued(display, QueuedAfterReading)) {
            XEvent event{};
            XNextEvent(display, &event);
            if (event.type == ButtonPress || event.type == ButtonRelease || event.type == KeyPress
                || event.type == KeyRelease || event.type == MotionNotify) {
                QJsonObject record{{QStringLiteral("type"), event.type}, {QStringLiteral("window"), qint64(event.xany.window)},
                                   {QStringLiteral("x"), event.xbutton.x}, {QStringLiteral("y"), event.xbutton.y}};
                if (event.type == ButtonPress || event.type == ButtonRelease)
                    record.insert(QStringLiteral("detail"), int(event.xbutton.button));
                if (event.type == KeyPress || event.type == KeyRelease)
                    record.insert(QStringLiteral("detail"), int(event.xkey.keycode));
                events.append(record);
            }
        }
    };
    for (;;) {
        pollfd descriptors[] = {{STDIN_FILENO, POLLIN, 0}, {ConnectionNumber(display), POLLIN, 0}};
        const int ready = poll(descriptors, 2, -1);
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready < 0)
            return 12;
        collect();
        if (descriptors[0].revents & (POLLIN | POLLHUP)) {
            std::string command;
            if (!std::getline(std::cin, command) || command == "quit")
                break;
            if (command == "grab-server") {
                XGrabServer(display);
                XSync(display, False);
                send({{QStringLiteral("grabbed"), true}});
                continue;
            }
            if (command != "events")
                return 13;
            // This performs no X request: Permit can inspect receipt while the backend
            // holds its short server grab, without deadlocking a second X client.
            pollfd native{ConnectionNumber(display), POLLIN, 0};
            poll(&native, 1, 5);
            collect();
            send({{QStringLiteral("events"), events}});
            events = {};
        }
    }
    XCloseDisplay(display);
    return 0;
}

QSet<int> ownShmSegments()
{
    QFile file(QStringLiteral("/proc/sysvipc/shm"));
    if (!file.open(QIODevice::ReadOnly))
        qFatal("Cannot read Linux shared-memory accounting");
    const auto rows = file.readAll().split('\n');
    const auto fields = QString::fromLatin1(rows.first()).simplified().split(' ');
    const int id = fields.indexOf(QStringLiteral("shmid"));
    const int creator = fields.indexOf(QStringLiteral("cpid"));
    if (id < 0 || creator < 0)
        qFatal("Unexpected Linux shared-memory accounting format");
    QSet<int> result;
    for (qsizetype i = 1; i < rows.size(); ++i) {
        const auto row = QString::fromLatin1(rows[i]).simplified().split(' ');
        if (row.size() > creator && row[creator].toLongLong() == getpid())
            result.insert(row[id].toInt());
    }
    return result;
}
} // namespace

class X11ChannelTest final : public QObject {
    Q_OBJECT
private:
    QProcess server, application;
    QByteArray previousDisplay, previousAuthority;
    bool hadDisplay = false, hadAuthority = false;
    Display *display = nullptr;
    QList<Window> windows, localWindows;
    std::unique_ptr<NativeChannel> channel;
    ComputerWindow target;
    KeyCode heldKey = 0;

    QJsonObject reply(QProcess &process)
    {
        while (!process.canReadLine()) {
            if (!process.waitForReadyRead(5000))
                qFatal("Native fixture did not reply: %s", process.readAllStandardError().constData());
        }
        QJsonParseError error{};
        const auto document = QJsonDocument::fromJson(process.readLine(), &error);
        if (error.error != QJsonParseError::NoError || !document.isObject())
            qFatal("Native fixture returned an invalid response");
        return document.object();
    }

    QJsonArray events()
    {
        if (application.write("events\n") != 7 || !application.waitForBytesWritten(1000))
            qFatal("Cannot communicate with the native fixture");
        return reply(application).value(QStringLiteral("events")).toArray();
    }

    static QJsonArray inputs(const QJsonArray &all)
    {
        QJsonArray filtered;
        for (const auto &value : all) {
            const int type = value.toObject().value(QStringLiteral("type")).toInt();
            if (type == ButtonPress || type == ButtonRelease || type == KeyPress || type == KeyRelease)
                filtered.append(value);
        }
        return filtered;
    }

    ComputerWindow choice(int index)
    {
        QList<ComputerWindow> list;
        const auto status = channel->list(list);
        if (!status)
            qFatal("Cannot enumerate private fixture windows: %s", qPrintable(status.message));
        const auto title = QStringLiteral("gxde-x11-fixture-%1").arg(index);
        for (const auto &item : list)
            if (item.title == title)
                return item;
        qFatal("Private fixture window was not selectable: %s", qPrintable(title));
    }

    void paint(Window window)
    {
        XWindowAttributes attributes{};
        if (!XGetWindowAttributes(display, window, &attributes))
            qFatal("Cannot inspect private fixture drawable");
        GC gc = XCreateGC(display, window, 0, nullptr);
        const unsigned long colors[] = {attributes.visual->red_mask, attributes.visual->green_mask,
                                       attributes.visual->blue_mask,
                                       attributes.visual->red_mask | attributes.visual->green_mask | attributes.visual->blue_mask};
        for (int i = 0; i < 4; ++i) {
            XSetForeground(display, gc, colors[i]);
            XFillRectangle(display, window, gc, (i % 2) * (fixtureWidth / 2), (i / 2) * (fixtureHeight / 2),
                           unsigned(fixtureWidth / 2 + 1), unsigned(fixtureHeight / 2 + 1));
        }
        XFreeGC(display, gc);
        XSync(display, False);
    }

    void focus(Window window)
    {
        XSetInputFocus(display, window, RevertToParent, CurrentTime);
        XSync(display, False);
    }

    QPoint pointerPosition()
    {
        Window root = None, child = None;
        int rx = 0, ry = 0, wx = 0, wy = 0;
        unsigned int mask = 0;
        if (!XQueryPointer(display, RootWindow(display, 0), &root, &child, &rx, &ry, &wx, &wy, &mask))
            qFatal("Cannot query the private fixture pointer");
        return {rx, ry};
    }

    Input point(QPoint coordinate = QPoint(23, 31)) const { return {InputKind::ClickPoint, {}, {}, coordinate}; }
    Input key(const QString &name = QStringLiteral("Return")) const { return {InputKind::Key, {}, name, {}}; }

private slots:
    void initTestCase()
    {
        const auto dieWithTest = [] { if (prctl(PR_SET_PDEATHSIG, SIGTERM) != 0) _exit(125); };
        server.setChildProcessModifier(dieWithTest);
        application.setChildProcessModifier(dieWithTest);
        hadDisplay = qEnvironmentVariableIsSet("DISPLAY");
        hadAuthority = qEnvironmentVariableIsSet("XAUTHORITY");
        previousDisplay = qgetenv("DISPLAY");
        previousAuthority = qgetenv("XAUTHORITY");
        // Never open the invoking display. Xvfb chooses a new unused display itself.
        server.start(QStringLiteral("Xvfb"), {QStringLiteral("-displayfd"), QStringLiteral("1"),
                     QStringLiteral("-screen"), QStringLiteral("0"), QStringLiteral("800x600x24"),
                     QStringLiteral("-screen"), QStringLiteral("1"), QStringLiteral("640x480x16"),
                     QStringLiteral("-nolisten"), QStringLiteral("tcp"), QStringLiteral("-noreset")});
        QVERIFY2(server.waitForStarted(5000), qPrintable(server.errorString()));
        while (!server.canReadLine())
            QVERIFY2(server.waitForReadyRead(5000), server.readAllStandardError().constData());
        const auto number = server.readLine().trimmed();
        bool valid = false;
        const int displayNumber = number.toInt(&valid);
        QVERIFY(valid && displayNumber >= 0);
        qputenv("DISPLAY", QByteArray(":") + number);
        qunsetenv("XAUTHORITY");
        display = XOpenDisplay(qgetenv("DISPLAY").constData());
        QVERIFY(display);
        QCOMPARE(ScreenCount(display), 2);
    }

    void init()
    {
        application.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--x11-fixture"),
                                                                   QString::fromLatin1(qgetenv("DISPLAY"))});
        QVERIFY(application.waitForStarted(5000));
        const auto data = reply(application).value(QStringLiteral("windows")).toArray();
        QCOMPARE(data.size(), 3);
        for (const auto &value : data)
            windows.append(Window(value.toInteger()));
        for (const auto window : windows)
            paint(window);
        focus(windows[0]);
        XWarpPointer(display, None, RootWindow(display, 0), 0, 0, 0, 0, 700, 500);
        XSync(display, False);
        events();
        channel = createX11Channel();
        target = choice(0);
        const auto status = channel->bind(target, LeaseLevel::Control, allowed);
        QVERIFY2(bool(status), qPrintable(status.message));
    }

    void cleanup()
    {
        if (heldKey && display) {
            XTestFakeKeyEvent(display, heldKey, False, CurrentTime);
            XSync(display, False);
            heldKey = 0;
        }
        channel.reset();
        for (const auto window : localWindows)
            XDestroyWindow(display, window);
        if (display)
            XSync(display, False);
        localWindows.clear();
        if (application.state() != QProcess::NotRunning) {
            application.write("quit\n");
            application.waitForBytesWritten(1000);
            if (!application.waitForFinished(5000)) {
                application.kill();
                application.waitForFinished(5000);
            }
        }
        windows.clear();
    }

    void cleanupTestCase()
    {
        if (display) {
            XCloseDisplay(display);
            display = nullptr;
        }
        server.terminate();
        if (!server.waitForFinished(5000)) {
            server.kill();
            server.waitForFinished(5000);
        }
        if (hadDisplay) qputenv("DISPLAY", previousDisplay); else qunsetenv("DISPLAY");
        if (hadAuthority) qputenv("XAUTHORITY", previousAuthority); else qunsetenv("XAUTHORITY");
    }

    void inventoryAndOwnProcessExclusion()
    {
        QCOMPARE(choice(0).id, target.id);
        QVERIFY(target.id.startsWith(QStringLiteral("x11:")));
        QCOMPARE(target.channel, Channel::X11);
        QCOMPARE(target.application, QStringLiteral("GxdeX11Fixture"));
        const auto local = XCreateSimpleWindow(display, RootWindow(display, 0), 550, 60, 100, 100, 0, 0, 0);
        localWindows.append(local);
        identify(display, local, "gxde-own-approval-ui");
        // A forged WM PID must not bypass server-verified ownership.
        const unsigned long forged = application.processId();
        XChangeProperty(display, local, XInternAtom(display, "_NET_WM_PID", False), XA_CARDINAL, 32,
                        PropModeReplace, reinterpret_cast<const unsigned char *>(&forged), 1);
        XMapWindow(display, local);
        XSync(display, False);
        QList<ComputerWindow> list;
        QVERIFY(bool(channel->list(list)));
        for (const auto &item : list)
            QVERIFY(item.title != QStringLiteral("gxde-own-approval-ui"));
        auto forgedTarget = target;
        forgedTarget.id += QStringLiteral("-not-the-window");
        QCOMPARE(channel->bind(forgedTarget, LeaseLevel::Control, allowed).code, Code::NotFound);
    }

    void advertisedScreenRootsAreNeverSelectable()
    {
        const auto secondary = choice(2);
        const Atom clients = XInternAtom(display, "_NET_CLIENT_LIST", False);
        const auto restore = qScopeGuard([&] {
            for (int screen = 0; screen < ScreenCount(display); ++screen)
                XDeleteProperty(display, RootWindow(display, screen), clients);
            XSync(display, False);
        });
        // Advertised XIDs are untrusted, even when the resource belongs to the
        // server rather than this process. No screen root may become a target.
        for (int screen = 0; screen < ScreenCount(display); ++screen) {
            const Window root = RootWindow(display, screen);
            const Window advertised[] = {root, windows[screen == 0 ? 0 : 2]};
            XChangeProperty(display, root, clients, XA_WINDOW, 32, PropModeReplace,
                            reinterpret_cast<const unsigned char *>(advertised), 2);
        }
        XSync(display, False);
        QList<ComputerWindow> listed;
        const auto status = channel->list(listed);
        QVERIFY2(bool(status), qPrintable(status.message));
        QCOMPARE(listed.size(), 2);
        QSet<QString> ids;
        for (const auto &window : listed)
            ids.insert(window.id);
        const QSet<QString> expected{target.id, secondary.id};
        QCOMPARE(ids, expected);
    }

    void legacyWindowTitles_data()
    {
        QTest::addColumn<int>("style");
        QTest::addColumn<QString>("title");
        const auto multilingual = QString::fromUtf8("GXDE café Ελληνικά 日本語 tail");
        QTest::newRow("latin1-wm-name") << int(XStringStyle) << QString::fromUtf8("GXDE café");
        QTest::newRow("utf8-wm-name") << int(XUTF8StringStyle) << multilingual;
        QTest::newRow("compound-text-wm-name") << int(XCompoundTextStyle) << multilingual;
    }

    void legacyWindowTitles()
    {
        QFETCH(int, style);
        QFETCH(QString, title);
        auto bytes = title.toUtf8();
        char *names[] = {bytes.data()};
        XTextProperty text{};
        QCOMPARE(Xutf8TextListToTextProperty(display, names, 1, XICCEncodingStyle(style), &text), Success);
        const auto freeText = qScopeGuard([&] { XFree(text.value); });
        XSetWMName(display, windows[0], &text);
        XSync(display, False);
        QList<ComputerWindow> listed;
        QVERIFY(bool(channel->list(listed)));
        bool found = false;
        for (const auto &window : listed) {
            if (window.id == target.id) {
                QCOMPARE(window.title, title);
                found = true;
            }
        }
        QVERIFY(found);
    }

    void trueColorCapture_data()
    {
        QTest::addColumn<int>("index");
        QTest::addColumn<int>("depth");
        QTest::newRow("24-bit-rgb-with-padded-pixels") << 0 << 24;
        QTest::newRow("16-bit-rgb-with-padded-scanlines") << 2 << 16;
    }

    void trueColorCapture()
    {
        QFETCH(int, index);
        QFETCH(int, depth);
        const auto selected = choice(index);
        QVERIFY(bool(channel->bind(selected, LeaseLevel::Observe, allowed)));
        XWindowAttributes attributes{};
        QVERIFY(XGetWindowAttributes(display, windows[index], &attributes));
        QCOMPARE(attributes.depth, depth);
        QImage frame;
        const auto status = channel->capture(frame, allowed);
        QVERIFY2(bool(status), qPrintable(status.message));
        QCOMPARE(frame.size(), QSize(fixtureWidth, fixtureHeight));
        QCOMPARE(frame.format(), QImage::Format_RGB32);
        QCOMPARE(frame.pixelColor(4, 4), QColor(Qt::red));
        QCOMPARE(frame.pixelColor(fixtureWidth - 4, 4), QColor(Qt::green));
        QCOMPARE(frame.pixelColor(4, fixtureHeight - 4), QColor(Qt::blue));
        QCOMPARE(frame.pixelColor(fixtureWidth - 4, fixtureHeight - 4), QColor(Qt::white));
        QCOMPARE(frame.pixelColor(fixtureWidth - 1, fixtureHeight - 1).alpha(), 255);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
    }

    void realClickAndNamedKeyReceipt()
    {
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        const auto clicked = channel->act(point(), allowed);
        QVERIFY2(bool(clicked), qPrintable(clicked.message));
        auto received = inputs(events());
        QCOMPARE(received.size(), 2);
        QCOMPARE(received[0].toObject().value(QStringLiteral("type")).toInt(), ButtonPress);
        QCOMPARE(received[1].toObject().value(QStringLiteral("type")).toInt(), ButtonRelease);
        for (const auto &value : received) {
            const auto event = value.toObject();
            QCOMPARE(Window(event.value(QStringLiteral("window")).toInteger()), windows[0]);
            QCOMPARE(event.value(QStringLiteral("x")).toInt(), 23);
            QCOMPARE(event.value(QStringLiteral("y")).toInt(), 31);
            QCOMPARE(event.value(QStringLiteral("detail")).toInt(), 1);
        }
        QVERIFY(bool(channel->capture(frame, allowed)));
        const auto pressed = channel->act(key(), allowed);
        QVERIFY2(bool(pressed), qPrintable(pressed.message));
        received = inputs(events());
        QCOMPARE(received.size(), 2);
        QCOMPARE(received[0].toObject().value(QStringLiteral("type")).toInt(), KeyPress);
        QCOMPARE(received[1].toObject().value(QStringLiteral("type")).toInt(), KeyRelease);
        for (const auto &value : received) {
            QCOMPARE(Window(value.toObject().value(QStringLiteral("window")).toInteger()), windows[0]);
            QCOMPARE(value.toObject().value(QStringLiteral("detail")).toInt(), int(XKeysymToKeycode(display, XK_Return)));
        }
        QVERIFY(!channel->act(key(), allowed));
        QVERIFY(inputs(events()).isEmpty());
    }

    void wrongFocusAndTargetAreDenied()
    {
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        focus(windows[1]);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(events().isEmpty());
        focus(windows[0]);
        QVERIFY(bool(channel->capture(frame, allowed)));
        QVERIFY(bool(channel->bind(choice(1), LeaseLevel::Control, allowed)));
        focus(windows[1]);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(events().isEmpty());
        QVERIFY(bool(channel->capture(frame, allowed)));
        focus(windows[0]);
        QCOMPARE(channel->act(key(), allowed).code, Code::Denied);
        QVERIFY(events().isEmpty());
        QCOMPARE(pointerPosition(), QPoint(700, 500));
    }

    void boundedCoordinatesAndRevocation()
    {
        QImage frame;
        for (const auto coordinate : {QPoint(-1, 0), QPoint(0, -1), QPoint(fixtureWidth, 0), QPoint(0, fixtureHeight)}) {
            QVERIFY(bool(channel->capture(frame, allowed)));
            QCOMPARE(channel->act(point(coordinate), allowed).code, Code::Invalid);
        }
        QVERIFY(bool(channel->capture(frame, allowed)));
        const Permit revoked = [] { return false; };
        QCOMPARE(channel->act(point(), revoked).code, Code::Denied);
        QVERIFY(events().isEmpty());
        QCOMPARE(pointerPosition(), QPoint(700, 500));
    }

    void unchangedFrameSurvivesConfirmationDelay()
    {
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        QTest::qWait(1100);
        const auto status = channel->act(point(), allowed);
        QVERIFY2(bool(status), qPrintable(status.message));
        const auto received = inputs(events());
        QCOMPARE(received.size(), 2);
        QCOMPARE(received[0].toObject().value(QStringLiteral("type")).toInt(), ButtonPress);
        QCOMPARE(received[1].toObject().value(QStringLiteral("type")).toInt(), ButtonRelease);
        for (const auto &value : received) {
            const auto event = value.toObject();
            QCOMPARE(Window(event.value(QStringLiteral("window")).toInteger()), windows[0]);
            QCOMPARE(event.value(QStringLiteral("x")).toInt(), 23);
            QCOMPARE(event.value(QStringLiteral("y")).toInt(), 31);
        }
    }

    void changedPixelsGeometryAndOcclusion()
    {
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        GC gc = XCreateGC(display, windows[0], 0, nullptr);
        XSetForeground(display, gc, 0);
        XDrawPoint(display, windows[0], gc, 2, 2);
        XFreeGC(display, gc);
        XSync(display, False);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(bool(channel->capture(frame, allowed)));
        XMoveWindow(display, windows[0], 90, 90);
        XSync(display, False);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(bool(channel->capture(frame, allowed)));
        XMoveWindow(display, windows[1], 100, 100);
        XRaiseWindow(display, windows[1]);
        XSync(display, False);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QCOMPARE(channel->capture(frame, allowed).code, Code::Denied);
        QVERIFY(frame.isNull());
        QVERIFY(inputs(events()).isEmpty());
    }

    void ownProcessEmbeddedWindowIsDenied()
    {
        const auto child = XCreateSimpleWindow(display, windows[0], 5, 5, 30, 30, 0, 0, 0);
        localWindows.append(child);
        XMapWindow(display, child);
        XSync(display, False);
        QImage frame;
        QCOMPARE(channel->capture(frame, allowed).code, Code::Denied);
        QVERIFY(frame.isNull());
        QVERIFY(inputs(events()).isEmpty());
    }

    void destructionIsNotAnXlibFatalError()
    {
        int lost = 0;
        channel->onTargetLost = [&] { ++lost; };
        const auto disconnect = qScopeGuard([&] { channel->onTargetLost = {}; });
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        XDestroyWindow(display, windows[0]);
        XSync(display, False);
        QTRY_COMPARE_WITH_TIMEOUT(lost, 1, 1000);
        QCOMPARE(channel->act(point(), allowed).code, Code::NotFound);
        QCOMPARE(channel->capture(frame, allowed).code, Code::NotFound);
        QCOMPARE(channel->bind(target, LeaseLevel::Control, allowed).code, Code::NotFound);
        QList<ComputerWindow> list;
        QVERIFY(bool(channel->list(list)));
        for (const auto &item : list)
            QVERIFY(item.id != target.id);
    }

    void ordinaryCloseDoesNotReportTargetLoss()
    {
        int lost = 0;
        channel->onTargetLost = [&] { ++lost; };
        channel->close();
        QCOMPARE(lost, 0);
        channel->onTargetLost = {};
    }

    void existingInputGrabsAreDenied()
    {
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        QCOMPARE(XGrabKeyboard(display, windows[1], False, GrabModeAsync, GrabModeAsync, CurrentTime), GrabSuccess);
        const auto releaseKeyboard = qScopeGuard([&] { XUngrabKeyboard(display, CurrentTime); XSync(display, False); });
        QCOMPARE(channel->act(key(), allowed).code, Code::Denied);
        QVERIFY(inputs(events()).isEmpty());
        XUngrabKeyboard(display, CurrentTime);
        XSync(display, False);
        QVERIFY(bool(channel->capture(frame, allowed)));
        QCOMPARE(XGrabPointer(display, windows[1], False, 0, GrabModeAsync, GrabModeAsync, None, None, CurrentTime), GrabSuccess);
        const auto releasePointer = qScopeGuard([&] { XUngrabPointer(display, CurrentTime); XSync(display, False); });
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(inputs(events()).isEmpty());
    }

    void restrictedKeysAndHeldModifiers()
    {
        QImage frame;
        const QStringList rejected{QStringLiteral("a"), QStringLiteral("Ctrl+L"), QStringLiteral("Alt+F4"),
                                   QStringLiteral("Super"), QStringLiteral("F1"), QStringLiteral("Return;sh"),
                                   QStringLiteral("xdotool key Return"), QString{}};
        for (const auto &name : rejected) {
            QVERIFY(bool(channel->capture(frame, allowed)));
            QCOMPARE(channel->act(key(name), allowed).code, Code::Unsupported);
        }
        heldKey = XKeysymToKeycode(display, XK_Control_L);
        QVERIFY(heldKey);
        XTestFakeKeyEvent(display, heldKey, True, CurrentTime);
        XSync(display, False);
        events();
        QVERIFY(bool(channel->capture(frame, allowed)));
        QCOMPARE(channel->act(key(), allowed).code, Code::Denied);
        QVERIFY(bool(channel->capture(frame, allowed)));
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(inputs(events()).isEmpty());
    }

    void revokeBetweenEffects_data()
    {
        QTest::addColumn<int>("revokeOn");
        QTest::newRow("after-motion-before-button") << MotionNotify;
        QTest::newRow("after-button-down-release-mandatory") << ButtonPress;
        QTest::newRow("after-key-down-release-mandatory") << KeyPress;
    }

    void revokeBetweenEffects()
    {
        QFETCH(int, revokeOn);
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        bool revoked = false;
        QJsonArray observed;
        const Permit permit = [&] {
            const auto received = events();
            for (const auto &value : received) {
                observed.append(value);
                if (value.toObject().value(QStringLiteral("type")).toInt() == revokeOn)
                    revoked = true;
            }
            return !revoked;
        };
        const auto status = channel->act(revokeOn == KeyPress ? key() : point(), permit);
        QCOMPARE(status.code, Code::Denied);
        QVERIFY(revoked);
        for (const auto &value : events())
            observed.append(value);
        const auto received = inputs(observed);
        if (revokeOn == MotionNotify) {
            QVERIFY(received.isEmpty());
        } else {
            QCOMPARE(received.size(), 2);
            QCOMPARE(received[0].toObject().value(QStringLiteral("type")).toInt(), revokeOn);
            QCOMPARE(received[1].toObject().value(QStringLiteral("type")).toInt(), revokeOn == KeyPress ? KeyRelease : ButtonRelease);
        }
        char keys[32]{};
        XQueryKeymap(display, keys);
        for (const auto value : keys)
            QCOMPARE(value, char(0));
        Window root = None, child = None;
        int rx = 0, ry = 0, wx = 0, wy = 0;
        unsigned int mask = 0;
        XQueryPointer(display, RootWindow(display, 0), &root, &child, &rx, &ry, &wx, &wy, &mask);
        QCOMPARE(mask, 0u);
    }

    void randrRootChangesInvalidateCoordinates()
    {
        const auto root = RootWindow(display, 0);
        XRRScreenResources *resources = XRRGetScreenResourcesCurrent(display, root);
        QVERIFY(resources);
        const auto freeResources = qScopeGuard([&] { XRRFreeScreenResources(resources); });
        QVERIFY(resources->ncrtc > 0);
        XRRCrtcInfo *crtc = XRRGetCrtcInfo(display, resources, resources->crtcs[0]);
        QVERIFY(crtc);
        const auto freeCrtc = qScopeGuard([&] { XRRFreeCrtcInfo(crtc); });
        QVERIFY(crtc->mode != None);
        const int width = DisplayWidth(display, 0), height = DisplayHeight(display, 0);
        const int widthMm = DisplayWidthMM(display, 0), heightMm = DisplayHeightMM(display, 0);
        QImage frame;
        QVERIFY(bool(channel->capture(frame, allowed)));
        QCOMPARE(XRRSetCrtcConfig(display, resources, resources->crtcs[0], CurrentTime, 0, 0, None,
                                 RR_Rotate_0, nullptr, 0), Success);
        const auto restore = qScopeGuard([&] {
            XRRSetScreenSize(display, root, width, height, widthMm, heightMm);
            XRRScreenResources *current = XRRGetScreenResourcesCurrent(display, root);
            QVERIFY(current);
            const int restored = XRRSetCrtcConfig(display, current, current->crtcs[0], CurrentTime, crtc->x, crtc->y,
                                                  crtc->mode, crtc->rotation, crtc->outputs, crtc->noutput);
            XRRFreeScreenResources(current);
            XSync(display, False);
            QCOMPARE(restored, Success);
        });
        XRRSetScreenSize(display, root, 640, 480, 160, 120);
        XSync(display, False);
        QCOMPARE(channel->act(point(), allowed).code, Code::Denied);
        QVERIFY(inputs(events()).isEmpty());
    }

    void missingSharedMemoryDoesNotFallBackToScreenshots()
    {
        QProcess isolatedServer, isolatedApplication;
        const auto dieWithTest = [] { if (prctl(PR_SET_PDEATHSIG, SIGTERM) != 0) _exit(125); };
        isolatedServer.setChildProcessModifier(dieWithTest);
        isolatedApplication.setChildProcessModifier(dieWithTest);
        const auto stop = qScopeGuard([&] {
            if (isolatedApplication.state() != QProcess::NotRunning) {
                isolatedApplication.write("quit\n");
                isolatedApplication.waitForBytesWritten(1000);
                if (!isolatedApplication.waitForFinished(1000)) {
                    isolatedApplication.kill();
                    isolatedApplication.waitForFinished(1000);
                }
            }
            isolatedServer.terminate();
            if (!isolatedServer.waitForFinished(1000)) {
                isolatedServer.kill();
                isolatedServer.waitForFinished(1000);
            }
        });
        isolatedServer.start(QStringLiteral("Xvfb"), {QStringLiteral("-displayfd"), QStringLiteral("1"),
                             QStringLiteral("-screen"), QStringLiteral("0"), QStringLiteral("800x600x24"),
                             QStringLiteral("-screen"), QStringLiteral("1"), QStringLiteral("640x480x16"),
                             QStringLiteral("-nolisten"), QStringLiteral("tcp"), QStringLiteral("-noreset"),
                             QStringLiteral("-extension"), QStringLiteral("MIT-SHM")});
        QVERIFY(isolatedServer.waitForStarted(5000));
        while (!isolatedServer.canReadLine())
            QVERIFY(isolatedServer.waitForReadyRead(5000));
        const auto number = isolatedServer.readLine().trimmed();
        bool valid = false;
        QVERIFY(number.toInt(&valid) >= 0 && valid);
        const auto isolatedDisplay = QByteArray(":") + number;
        isolatedApplication.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--x11-fixture"),
                                                                           QString::fromLatin1(isolatedDisplay)});
        QVERIFY(isolatedApplication.waitForStarted(5000));
        QCOMPARE(reply(isolatedApplication).value(QStringLiteral("windows")).toArray().size(), 3);
        const auto original = qgetenv("DISPLAY");
        const auto restoreDisplay = qScopeGuard([&] { qputenv("DISPLAY", original); });
        qputenv("DISPLAY", isolatedDisplay);
        auto isolated = createX11Channel();
        QList<ComputerWindow> listed;
        QVERIFY(bool(isolated->list(listed)));
        QVERIFY(!listed.isEmpty());
        QCOMPARE(isolated->bind(listed.first(), LeaseLevel::Observe, allowed).code, Code::Unsupported);
        QImage frame;
        QVERIFY(!isolated->capture(frame, allowed));
        QVERIFY(frame.isNull());
    }

    void serverDisconnectIsNonfatal_data()
    {
        QTest::addColumn<bool>("pendingRequest");
        QTest::newRow("idle-native-socket") << false;
        QTest::newRow("blocked-native-request") << true;
    }

    void serverDisconnectIsNonfatal()
    {
        QFETCH(bool, pendingRequest);
        QProcess isolatedServer, isolatedApplication;
        const auto dieWithTest = [] { if (prctl(PR_SET_PDEATHSIG, SIGTERM) != 0) _exit(125); };
        isolatedServer.setChildProcessModifier(dieWithTest);
        isolatedApplication.setChildProcessModifier(dieWithTest);
        const auto stop = qScopeGuard([&] {
            for (auto *process : {&isolatedApplication, &isolatedServer}) {
                if (process->state() != QProcess::NotRunning) {
                    process->kill();
                    process->waitForFinished(1000);
                }
            }
        });
        isolatedServer.start(QStringLiteral("Xvfb"), {QStringLiteral("-displayfd"), QStringLiteral("1"),
                             QStringLiteral("-screen"), QStringLiteral("0"), QStringLiteral("800x600x24"),
                             QStringLiteral("-screen"), QStringLiteral("1"), QStringLiteral("640x480x16"),
                             QStringLiteral("-nolisten"), QStringLiteral("tcp"), QStringLiteral("-noreset")});
        QVERIFY(isolatedServer.waitForStarted(5000));
        while (!isolatedServer.canReadLine())
            QVERIFY(isolatedServer.waitForReadyRead(5000));
        const auto number = isolatedServer.readLine().trimmed();
        bool valid = false;
        QVERIFY(number.toInt(&valid) >= 0 && valid);
        const auto isolatedDisplay = QByteArray(":") + number;
        isolatedApplication.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--x11-fixture"),
                                                                           QString::fromLatin1(isolatedDisplay)});
        QVERIFY(isolatedApplication.waitForStarted(5000));
        QCOMPARE(reply(isolatedApplication).value(QStringLiteral("windows")).toArray().size(), 3);
        const auto original = qgetenv("DISPLAY");
        const auto restoreDisplay = qScopeGuard([&] { qputenv("DISPLAY", original); });
        qputenv("DISPLAY", isolatedDisplay);
        auto isolated = createX11Channel();
        QList<ComputerWindow> listed;
        QVERIFY(bool(isolated->list(listed)));
        QVERIFY(!listed.isEmpty());
        QVERIFY(bool(isolated->bind(listed.first(), LeaseLevel::Control, allowed)));
        const auto before = ownShmSegments();
        QImage frame;
        QVERIFY(bool(isolated->capture(frame, allowed)));
        int lost = 0;
        isolated->onTargetLost = [&] { ++lost; };
        if (pendingRequest) {
            QVERIFY(isolatedApplication.write("grab-server\n") > 0);
            QVERIFY(isolatedApplication.waitForBytesWritten(1000));
            QVERIFY(reply(isolatedApplication).value(QStringLiteral("grabbed")).toBool());
            const auto pid = pid_t(isolatedServer.processId());
            std::thread disconnect([pid] {
                std::this_thread::sleep_for(std::chrono::milliseconds(30));
                kill(pid, SIGTERM);
            });
            const auto status = isolated->capture(frame, allowed);
            disconnect.join();
            QVERIFY(!status);
            QVERIFY(frame.isNull());
        } else {
            isolatedServer.terminate();
        }
        QVERIFY(isolatedServer.waitForFinished(3000));
        QTRY_COMPARE_WITH_TIMEOUT(lost, 1, 1000);
        QCOMPARE(ownShmSegments(), before);
        QCOMPARE(isolated->act(point(), allowed).code, Code::Denied);
        QCOMPARE(isolated->capture(frame, allowed).code, Code::Denied);
        QVERIFY(frame.isNull());
        listed.clear();
        QVERIFY(!isolated->list(listed));
        QVERIFY(listed.isEmpty());
        isolated->close();
        QCoreApplication::processEvents();
        QCOMPARE(lost, 1);
        isolated->onTargetLost = {};
        // The channel on the other private server is unaffected by the lost connection.
        QVERIFY(bool(channel->capture(frame, allowed)));
        QCOMPARE(frame.pixelColor(4, 4), QColor(Qt::red));
    }

    void sharedMemoryIsReleasedOnCloseAndResize()
    {
        const auto before = ownShmSegments();
        QImage frame;
        for (int i = 0; i < 4; ++i) {
            XResizeWindow(display, windows[0], unsigned(fixtureWidth + i), unsigned(fixtureHeight + i));
            XSync(display, False);
            const auto status = channel->capture(frame, allowed);
            QVERIFY2(bool(status), qPrintable(status.message));
        }
        channel->close();
        QCOMPARE(ownShmSegments(), before);
    }
};

int main(int argc, char **argv)
{
    if (argc == 3 && QByteArray(argv[1]) == "--x11-fixture")
        return fixture(argv[2]);
    QCoreApplication application(argc, argv);
    X11ChannelTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "x11_channel_test.moc"
