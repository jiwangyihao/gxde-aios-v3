// Run on a private Xvfb + KWin display. Compare the actual placement controller
// with a plain Qt client; the window manager, not the test, constrains sizes.
#include "desk/PortalPlacement.h"
#include <QAbstractNativeEventFilter>
#include <QFile>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSettings>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>
#include <QWindow>
#include <QtGui/qguiapplication_platform.h>
#include <xcb/xcb.h>
#include <cstdlib>
#include <memory>

namespace {
QJsonArray pairOf(QSize size) { return {size.width(), size.height()}; }

struct Configures : QAbstractNativeEventFilter {
    xcb_window_t id = XCB_WINDOW_NONE;
    QJsonArray sizes;
    bool nativeEventFilter(const QByteArray &type, void *message, qintptr *) override
    {
        if (type != "xcb_generic_event_t") return false;
        const auto *e = static_cast<xcb_generic_event_t *>(message);
        if ((e->response_type & 0x7f) == XCB_CONFIGURE_NOTIFY) {
            const auto *c = static_cast<xcb_configure_notify_event_t *>(message);
            if (c->window == id) sizes.append(QJsonArray{int(c->width), int(c->height)});
        }
        return false;
    }
};

struct Native {
    xcb_connection_t *connection;
    xcb_window_t xid;

    QSize size() const
    {
        const auto cookie = xcb_get_geometry(connection, xid);
        std::unique_ptr<xcb_get_geometry_reply_t, decltype(&std::free)> reply(
            xcb_get_geometry_reply(connection, cookie, nullptr), std::free);
        return reply ? QSize(reply->width, reply->height) : QSize();
    }

    QJsonObject hints() const
    {
        const auto cookie = xcb_get_property(connection, false, xid, XCB_ATOM_WM_NORMAL_HINTS,
                                             XCB_ATOM_WM_SIZE_HINTS, 0, 18);
        std::unique_ptr<xcb_get_property_reply_t, decltype(&std::free)> reply(
            xcb_get_property_reply(connection, cookie, nullptr), std::free);
        if (!reply || reply->format != 32 || reply->value_len != 18) return {};
        const auto *v = static_cast<const int32_t *>(xcb_get_property_value(reply.get()));
        // ICCCM WM_SIZE_HINTS: USSize/PSize, PMinSize, PResizeInc, PBaseSize.
        if (!(v[0] & 10) || !(v[0] & 16) || !(v[0] & 64)) return {};
        const int base = (v[0] & 256) ? 15 : 5;
        return {{"requestPx", QJsonArray{v[3], v[4]}}, {"minPx", QJsonArray{v[5], v[6]}},
                {"stepPx", QJsonArray{v[9], v[10]}}, {"basePx", QJsonArray{v[base], v[base + 1]}}};
    }
};

class FractionalSize : public QObject {
    Q_OBJECT
private slots:
    void restore_data()
    {
        QTest::addColumn<QSize>("chosen");
        QTest::addColumn<bool>("managed");
        for (const QSize chosen : {QSize(499, 299), QSize(502, 302)}) {
            QTest::addRow("qt-%d", chosen.width()) << chosen << false;
            QTest::addRow("portal-%d", chosen.width()) << chosen << true;
        }
    }

    void restore()
    {
        QFETCH(QSize, chosen);
        QFETCH(bool, managed);
        QSettings().clear();
        const auto x11 = qGuiApp->nativeInterface<QNativeInterface::QX11Application>();
        QVERIFY(x11);
        QWindow window;
        window.setFlags(Qt::Tool | Qt::FramelessWindowHint | Qt::WindowStaysOnTopHint);
        const QSize minimum(368, 184), idle(320, 116);
        window.setMinimumSize(minimum);
        window.setGeometry(QRect(QPoint(120, 120), chosen));
        PortalPlacement placement;
        QSignalSpy accepted(&placement, &PortalPlacement::manualSizeAccepted);
        if (managed) placement.beginManual(&window, false);
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        const auto dpr = window.devicePixelRatio();
        QCOMPARE(dpr, qEnvironmentVariable("QT_SCALE_FACTOR").toDouble());
        Native native{x11->connection(), xcb_window_t(window.winId())};
        Configures received;
        received.id = native.xid;
        qGuiApp->installNativeEventFilter(&received);
        QTest::qWait(350); // pass the production placement debounce before the transition
        const int step = qRound(dpr);
        const QSize request = chosen * dpr;
        const QSize origin = minimum * dpr;
        const auto align = [step](int target, int base) { return base + (target - base) / step * step; };
        const QSize expected(align(request.width(), origin.width()), align(request.height(), origin.height()));
        const QSize readback = expected / dpr;
        QJsonObject row{{"case", QTest::currentDataTag()}, {"qt", qVersion()}, {"scale", dpr},
                        {"chosenDip", pairOf(chosen)}, {"beforePx", pairOf(native.size())},
                        {"beforeDip", pairOf(window.size())}, {"qtIncrement", pairOf(window.sizeIncrement())}};
        if (managed) placement.fitManualContent(idle.height(), true);
        else {
            window.setMinimumSize(idle);
            window.resize(idle);
        }
        QTRY_COMPARE(native.size(), idle * dpr);
        QTRY_COMPARE(window.size(), idle);
        row["idleHints"] = native.hints();
        received.sizes = {};
        if (managed) placement.fitManualContent(chosen.height(), false);
        else {
            window.setMinimumSize(minimum);
            window.resize(chosen);
        }
        QTRY_VERIFY(!received.sizes.isEmpty());
        QTest::qWait(350);
        const auto hints = native.hints();
        row["restoreHints"] = hints;
        row["configurePx"] = received.sizes;
        row["returnedPx"] = pairOf(native.size());
        row["returnedDip"] = pairOf(window.size());
        row["writesOnReturn"] = accepted.size();
        qInfo().noquote() << QJsonDocument(row).toJson(QJsonDocument::Compact);
        QCOMPARE(hints.value("requestPx").toArray(), pairOf(request));
        QCOMPARE(hints.value("stepPx").toArray(), pairOf(QSize(step, step)));
        QCOMPARE(hints.value("basePx").toArray(), pairOf(origin));
        QCOMPARE(native.size(), expected);
        QCOMPARE(window.size(), readback);
        QVERIFY(received.sizes.contains(pairOf(expected)));
        QCOMPARE(accepted.size(), 0);
        if (!managed) return;

        // An external native configure on the same client is a distinct new
        // size, not an acknowledgement of the previous programmatic request.
        const QSize next(544, 344);
        const QSize pixels = next * dpr;
        const uint32_t values[] = {uint32_t(pixels.width()), uint32_t(pixels.height())};
        xcb_configure_window(native.connection, native.xid,
                             XCB_CONFIG_WINDOW_WIDTH | XCB_CONFIG_WINDOW_HEIGHT, values);
        xcb_flush(native.connection);
        QTRY_COMPARE(native.size(), pixels);
        QTRY_COMPARE(window.size(), next);
        QTRY_COMPARE_WITH_TIMEOUT(accepted.size(), 1, 1500);
        QCOMPARE(accepted.first().first().toSize(), next);
        qInfo().noquote() << QJsonDocument(QJsonObject{{"secondResize", QTest::currentDataTag()},
            {"nativePx", pairOf(native.size())}, {"logicalDip", pairOf(window.size())},
            {"acceptedDip", pairOf(accepted.first().first().toSize())}}).toJson(QJsonDocument::Compact);
        placement.endManual();
        QCOMPARE(accepted.size(), 1);
    }
};
} // namespace

int main(int argc, char **argv)
{
    if (qEnvironmentVariableIsEmpty("W3_OUTER_NET") || qEnvironmentVariableIsEmpty("W3_OUTER_PID")
        || QFile::symLinkTarget("/proc/self/ns/net").endsWith(qEnvironmentVariable("W3_OUTER_NET"))
        || QFile::symLinkTarget("/proc/self/ns/pid").endsWith(qEnvironmentVariable("W3_OUTER_PID"))) return 2;
    QTemporaryDir profile;
    if (!profile.isValid()) return 2;
    qputenv("XDG_CONFIG_HOME", profile.path().toUtf8());
    QGuiApplication app(argc, argv);
    app.setOrganizationName("GXDE-Test");
    app.setApplicationName("portal-fractional-size");
    FractionalSize test;
    return QTest::qExec(&test, argc, argv);
}

#include "portal_fractional_size.moc"
