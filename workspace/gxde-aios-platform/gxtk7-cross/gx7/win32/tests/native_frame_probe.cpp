// SPDX-License-Identifier: GPL-3.0-or-later
#include <QDir>
#include <QFileInfo>
#include <QGuiApplication>
#include <QLibraryInfo>
#include <QQmlComponent>
#include <QQmlContext>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSettings>
#include <QTemporaryDir>
#include <QTest>
#include <QUrl>

#include <windows.h>
#include <cstdio>
#include <limits>
#include <memory>

namespace {
bool owns(QQuickWindow &window, HWND hwnd)
{
    DWORD pid = 0;
    return window.handle() && reinterpret_cast<HWND>(window.winId()) == hwnd &&
           GetWindowThreadProcessId(hwnd, &pid) == GetCurrentThreadId() && pid == GetCurrentProcessId();
}

bool sample(QQuickWindow &window, HWND hwnd, QQuickItem &title, QQuickItem &action,
            const char *stage, bool maximized)
{
    RECT rect{};
    if (!owns(window, hwnd) || !window.property("_gx7_qwkNativeFrame").toBool() ||
        bool(IsZoomed(hwnd)) != maximized || !GetClientRect(hwnd, &rect))
        return false;
    const UINT dpi = GetDpiForWindow(hwnd);
    if (!dpi || !AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(hwnd),
                                               DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
        return false;
    const int pad = GetSystemMetricsForDpi(SM_CXPADDEDBORDER, dpi);
    const int cx = GetSystemMetricsForDpi(SM_CXSIZEFRAME, dpi) + pad;
    const int cy = GetSystemMetricsForDpi(SM_CYSIZEFRAME, dpi) + pad;
    const int w = rect.right, h = rect.bottom;
    if (cx < 1 || cy < 1 || w <= 2 * cx || h <= 2 * cy)
        return false;
    std::printf("%s: dpi=%u zoomed=%d client=%dx%d border=%dx%d\n", stage, dpi, maximized, w, h, cx, cy);
    bool ok = true;
    auto hit = [&](const char *label, int x, int y, int expected, int alternative = -1) {
        POINT p{x, y};
        if (x < 0 || x >= w || y < 0 || y >= h || !ClientToScreen(hwnd, &p) ||
            p.x < (std::numeric_limits<short>::min)() || p.x > (std::numeric_limits<short>::max)() ||
            p.y < (std::numeric_limits<short>::min)() || p.y > (std::numeric_limits<short>::max)()) {
            std::fprintf(stderr, "%s: invalid WM_NCHITTEST point for %s\n", stage, label);
            ok = false;
            return;
        }
        const LRESULT actual = SendMessageW(hwnd, WM_NCHITTEST, 0, MAKELPARAM(p.x, p.y));
        std::printf("  %s client=(%d,%d) hit=%lld\n", label, x, y, static_cast<long long>(actual));
        ok &= actual == expected || (alternative >= 0 && actual == alternative);
    };
    if (!maximized) {
        hit("left-last", cx - 1, h / 2, HTLEFT);
        hit("left-inward", cx, h / 2, HTCLIENT);
        hit("right-first", w - cx, h / 2, HTRIGHT);
        hit("right-inward", w - cx - 1, h / 2, HTCLIENT);
        hit("top-last", w / 4, cy - 1, HTTOP);
        hit("top-inward", w / 4, cy, HTCLIENT, HTCAPTION);
        hit("bottom-first", w / 2, h - cy, HTBOTTOM);
        hit("bottom-inward", w / 2, h - cy - 1, HTCLIENT);
        hit("bottom-right", w - cx, h - cy, HTBOTTOMRIGHT);
    } else {
        hit("maximized-left", 0, h / 2, HTCLIENT);
        hit("maximized-top", w / 4, 0, HTCLIENT, HTCAPTION);
        hit("maximized-bottom-right", w - 1, h - 1, HTCLIENT);
    }
    const auto itemHit = [&](const char *label, QQuickItem &item, qreal fraction, int expected) {
        const QPointF p = item.mapToScene(QPointF(item.width() * fraction, item.height() / 2));
        const qreal dpr = window.devicePixelRatio();
        hit(label, qRound(p.x() * dpr), qRound(p.y() * dpr), expected);
    };
    itemHit("empty-title", title, 0.25, HTCAPTION);
    itemHit("interactive-title-control", action, 0.5, HTCLIENT);
    return ok;
}
} // namespace

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    const auto args = QCoreApplication::arguments();
    const bool mixed = args.size() == 3 && args[2] == "--wait-for-dpi-change";
    if ((args.size() != 2 && !mixed) || QGuiApplication::platformName() != "windows") {
        std::fputs("Usage: gx7-win32-frame-probe ABSOLUTE_INSTALLED_QML_ROOT [--wait-for-dpi-change]\n", stderr);
        return 2;
    }
    const QString root = QFileInfo(args[1]).canonicalFilePath();
    if (!QDir::isAbsolutePath(args[1]) || root.isEmpty() ||
        !QFileInfo(root + "/QtQuick/Controls/Gxde/qmldir").isFile())
        return 2;
    QTemporaryDir profile;
    if (!profile.isValid())
        return 2;
    QCoreApplication::setOrganizationName("GX7FrameProbe");
    QSettings::setDefaultFormat(QSettings::IniFormat);
    QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, profile.path());
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");
    QQmlEngine engine;
    engine.setImportPathList({root, QLibraryInfo::path(QLibraryInfo::QmlImportsPath),
                              "qrc:/qt-project.org/imports", "qrc:/qt/qml"});
    engine.rootContext()->setContextProperty("consumerSettingsFile", QUrl::fromLocalFile(profile.filePath("consumer.ini")));
    QQmlComponent component(&engine, QUrl("qrc:/gx7/tests/Consumer.qml"));
    if (!QTest::qWaitFor([&] { return component.status() != QQmlComponent::Loading; }) || !component.isReady()) {
        std::fprintf(stderr, "%s\n", qPrintable(component.errorString()));
        return 1;
    }
    std::unique_ptr<QObject> instance(component.create());
    auto *window = qobject_cast<QQuickWindow *>(instance.get());
    if (!window || !QTest::qWaitForWindowExposed(window) ||
        !QTest::qWaitFor([&] { return window->property("_gx7_qwkNativeFrame").toBool(); }))
        return 1;
    auto *bar = qobject_cast<QQuickItem *>(window->property("titlebar").value<QObject *>());
    auto *action = bar ? qobject_cast<QQuickItem *>(bar->property("customItem").value<QObject *>()) : nullptr;
    if (!bar || !action || !action->isVisible() || action->width() <= 0 || action->objectName() != "title-action")
        return 1;
    const HWND hwnd = reinterpret_cast<HWND>(window->winId());
    auto roundTrip = [&] {
        if (!sample(*window, hwnd, *bar, *action, "normal", false))
            return false;
        window->showMaximized();
        if (!QTest::qWaitFor([&] { return owns(*window, hwnd) && IsZoomed(hwnd) && window->visibility() == QWindow::Maximized; }) ||
            !sample(*window, hwnd, *bar, *action, "maximized", true))
            return false;
        window->showNormal();
        return QTest::qWaitFor([&] { return owns(*window, hwnd) && !IsZoomed(hwnd) && window->visibility() == QWindow::Windowed; }) &&
               sample(*window, hwnd, *bar, *action, "restored", false);
    };
    if (!roundTrip())
        return 1;
    if (mixed) {
        const UINT originalDpi = GetDpiForWindow(hwnd);
        const HMONITOR originalMonitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL);
        std::puts("Move only this test window to an existing monitor with different scaling. Do not change system settings.");
        std::fflush(stdout);
        if (!originalDpi || !originalMonitor)
            return 1;
        if (!QTest::qWaitFor([&] {
                const UINT dpi = GetDpiForWindow(hwnd);
                const HMONITOR monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL);
                return owns(*window, hwnd) && dpi && monitor && dpi != originalDpi && monitor != originalMonitor;
            }, 60000)) {
            std::fputs("No real monitor and DPI transition observed on the original HWND.\n", stderr);
            return owns(*window, hwnd) ? 77 : 1;
        }
        if (!roundTrip())
            return 1;
    }
    return 0;
}
