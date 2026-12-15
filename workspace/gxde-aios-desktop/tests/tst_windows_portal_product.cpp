#include "AppEnvironment.h"
#include "UiImports.h"
#include "platform/DesktopDataPaths.h"

#include <QApplication>
#include <QDir>
#include <QFile>
#include <QLockFile>
#include <QQuickItem>
#include <QQuickStyle>
#include <QScopeGuard>
#include <QQuickWindow>
#include <QTemporaryDir>
#include <QtTest>
#include <qt_windows.h>
#include <algorithm>

namespace {
QQuickItem *visibleItem(QQuickItem *item, const QString &name)
{
    if (!item->isVisible()) return nullptr;
    if (item->objectName() == name && item->width() > 0 && item->height() > 0) return item;
    for (auto *child : item->childItems())
        if (auto *match = visibleItem(child, name)) return match;
    return nullptr;
}
}

class WindowsPortalProductTest final : public QObject {
    Q_OBJECT
    QTemporaryDir data;

    static void checkFrame(QQuickWindow *window, const QString &name)
    {
        QSignalSpy presented(window, &QQuickWindow::frameSwapped);
        window->update();
        QTRY_VERIFY(!presented.isEmpty());
        const auto image = window->grabWindow();
        QVERIFY(!image.isNull());
        QVERIFY(image.pixelColor(image.width() / 2, image.height() / 2).alpha() > 0);
        const auto captures = qEnvironmentVariable("GXDE_CAPTURE_DIR");
        if (!captures.isEmpty()) {
            QVERIFY(QDir().mkpath(captures));
            QVERIFY(image.save(QDir(captures).filePath(name + ".png")));
        }
    }

private slots:
    void initTestCase()
    {
        QVERIFY(data.isValid());
        QCoreApplication::setOrganizationName("GXDE-Test");
        QCoreApplication::setApplicationName("windows-portal-product");
        QGuiApplication::setQuitOnLastWindowClosed(false);
        QVERIFY(!DesktopDataPaths::selectRoot(data.path()));
        QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
        QQuickStyle::setStyle("QtQuick.Controls.Gxde");
        QQuickStyle::setFallbackStyle("Basic");
    }

    void restartWithReusedPid()
    {
        const auto path = data.filePath(QStringLiteral("desktop.lock"));
        QLockFile owner(path);
        QVERIFY(owner.tryLock());
        QFile record(path);
        QVERIFY(record.open(QIODevice::ReadOnly));
        const auto contents = record.readAll();
        record.close();

        // Same PID and image, but a real owner is still holding the file.
        QString error;
        QCOMPARE(createShellHost()->start("portal", error), ShellHost::Start::Failure);
        owner.unlock();

        // Reproduce the bytes left by an interrupted previous process, with no handle.
        QVERIFY(record.open(QIODevice::WriteOnly | QIODevice::NewOnly));
        QCOMPARE(record.write(contents), contents.size());
        record.close();
        auto restarted = createShellHost();
        QCOMPARE(restarted->start("portal", error), ShellHost::Start::Primary);
        QVERIFY(!owner.tryLock());
        restarted.reset();
        QVERIFY(!record.exists());
    }

    void unavailable()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("offscreen"));
        exercisePortal(false);
    }

    void nativeNavigation()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("windows"));
        exercisePortal(true);
    }

    void taskbarFiltering_data()
    {
        QTest::addColumn<QString>("windowClass");
        QTest::addColumn<bool>("listed");
        QTest::newRow("primary-taskbar") << QStringLiteral("Shell_TrayWnd") << false;
        QTest::newRow("secondary-taskbar") << QStringLiteral("Shell_SecondaryTrayWnd") << false;
        QTest::newRow("ordinary-window") << QStringLiteral("F134_TaskWindow") << true;
    }

    void taskbarFiltering()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("windows"));
        QFETCH(QString, windowClass);
        QFETCH(bool, listed);
        const auto name = windowClass.toStdWString();
        WNDCLASSW klass{};
        klass.lpfnWndProc = DefWindowProcW;
        klass.hInstance = GetModuleHandleW(nullptr);
        klass.lpszClassName = name.c_str();
        QVERIFY(RegisterClassW(&klass));
        const auto unregister = qScopeGuard([&] { UnregisterClassW(name.c_str(), klass.hInstance); });
        const auto title = QStringLiteral("F134 task %1").arg(QCoreApplication::applicationPid());
        const HWND task = CreateWindowExW(WS_EX_WINDOWEDGE, name.c_str(), title.toStdWString().c_str(),
            WS_VISIBLE | WS_CAPTION | WS_CLIPSIBLINGS, 10, 10, 180, 90, nullptr, nullptr, klass.hInstance, nullptr);
        QVERIFY(task);
        const auto close = qScopeGuard([task] { DestroyWindow(task); });
        QVERIFY(IsWindowVisible(task));
        const auto tasks = gxde::platform::createTaskWindows();
        QList<gxde::platform::TaskWindow> rows;
        QVERIFY(tasks->list(rows));
        QCOMPARE(std::any_of(rows.cbegin(), rows.cend(), [&](const auto &row) { return row.title == title; }), listed);
    }

private:
    void exercisePortal(bool native)
    {
        QQuickWindow target;
        target.setTitle(QStringLiteral("F134 owned target %1").arg(QCoreApplication::applicationPid()));
        target.resize(240, 150);
        target.show();
        QVERIFY(QTest::qWaitForWindowExposed(&target));

        auto host = createShellHost();
        AppEnvironment app(*host);
        QVERIFY(app.load());
        auto *panel = app.qml.rootObjects().first()->findChild<QQuickWindow *>("portalWindow");
        QVERIFY(panel);
        QVERIFY(!panel->isVisible());
        if (native) {
            // Loading the shell is synchronous. Let the target present a frame
            // and process its pending map/focus events before opening Portal.
            QSignalSpy presented(&target, &QQuickWindow::frameSwapped);
            target.update();
            QTRY_VERIFY(!presented.isEmpty());
            QTRY_COMPARE(QGuiApplication::focusWindow(), &target);
        }
        app.activate("portal");
        QVERIFY(QTest::qWaitForWindowExposed(panel));
        // Exposure can precede Win32 activation. The target may still own
        // keyboard focus and would satisfy isActive() without a selection.
        if (native) QTRY_COMPARE(QGuiApplication::focusWindow(), panel);
        auto *body = panel->contentItem();
        QTRY_VERIFY(visibleItem(body, "portalPanelPinned"));
        QVERIFY(!panel->property("automaticOpening").toBool());
        QCOMPARE(panel->color().alpha(), 255);
        QCOMPARE(app.platform.available(), native);
        checkFrame(panel, native ? "manual" : "unavailable");
        QString targetId;
        if (native) {
            QTRY_VERIFY(visibleItem(body, "deskGridEntry"));
            for (const auto &row : app.platform.windows()) {
                const auto info = row.toMap();
                if (info.value("title").toString() == target.title()) targetId = info.value("id").toString();
            }
            QVERIFY2(!targetId.isEmpty(), qPrintable(app.platform.gridStatus()));
            QTRY_VERIFY(visibleItem(body, "deskGridTile_" + targetId));
        } else {
            QVERIFY(!app.platform.gridStatus().isEmpty());
            QVERIFY(!visibleItem(body, "deskGridEntry"));
            QVERIFY(!visibleItem(body, "deskGridRefresh"));
            QVERIFY(!visibleItem(body, "deskWindowList"));
        }
        QVERIFY(panel->setProperty("stagingOnly", true));
        QTRY_VERIFY(!visibleItem(body, "deskGridEntry"));
        QVERIFY(panel->setProperty("stagingOnly", false));
        QTRY_COMPARE(visibleItem(body, "deskGridEntry") != nullptr, native);
        if (native) {
            auto *grid = visibleItem(body, "deskWindowGrid");
            QVERIFY(grid);
            QSignalSpy activated(grid, SIGNAL(activated(QString)));
            QVERIFY(activated.isValid());
            const auto tileName = "deskGridTile_" + targetId;
            QQuickItem *tile = nullptr;
            QTRY_VERIFY((tile = visibleItem(body, tileName)) && tile->isEnabled());
            tile->forceActiveFocus(Qt::TabFocusReason);
            QTRY_VERIFY(panel->activeFocusItem() && panel->activeFocusItem()->objectName() == tileName);
            QCOMPARE(QGuiApplication::focusWindow(), panel);
            QVERIFY(!target.isActive());
            QTest::keyClick(panel, Qt::Key_Return);
            QTRY_COMPARE(activated.size(), 1);
            QCOMPARE(activated.first().first().toString(), targetId);
            QTRY_VERIFY(target.isActive());
            QTRY_COMPARE(QGuiApplication::focusWindow(), &target);
        } else {
            QTest::keyClick(panel, Qt::Key_Escape);
        }
        QTRY_VERIFY(!panel->isVisible());
        if (native) {
            QVERIFY(QMetaObject::invokeMethod(panel, "present", Q_ARG(QVariant, true)));
            QTRY_VERIFY(panel->isExposed());
            QVERIFY(panel->property("automaticOpening").toBool());
            QVERIFY(panel->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
            QVERIFY(panel->requestedFormat().alphaBufferSize() > 0);
            checkFrame(panel, "overlay");
            QVERIFY(!panel->isActive());
            QCOMPARE(QGuiApplication::focusWindow(), &target);
        }
        app.activate("portal");
        QTRY_VERIFY(panel->isExposed());
        if (native) QTRY_COMPARE(QGuiApplication::focusWindow(), panel);
        QVERIFY(!panel->property("automaticOpening").toBool());
        QVERIFY(!panel->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
        QVERIFY(panel->requestedFormat().alphaBufferSize() <= 0);
        QTRY_VERIFY(visibleItem(body, "portalPanelPinned"));
        QCOMPARE(visibleItem(body, "deskGridEntry") != nullptr, native);
        checkFrame(panel, native ? "manual-restored" : "unavailable-restored");
    }
};

QTEST_MAIN(WindowsPortalProductTest)
#include "tst_windows_portal_product.moc"
