#include "WindowsPortalSurface.h"

#include <QCoreApplication>
#include <QImage>
#include <QQuickWindow>
#include <QtTest>

class PortalSurfaceTest final : public QObject {
    Q_OBJECT
private slots:
    void hiddenModeChangeRecreatesOnlyAnIncompatibleSurface()
    {
        QQuickWindow window;
        auto format = window.requestedFormat();
        format.setAlphaBufferSize(8); // An inherited preference must not force an opaque manual swapchain to use alpha.
        window.setFormat(format);
        window.setColor(Qt::white);
        bindWindowsPortalSurface(window);
        QVERIFY(!window.handle());
        QVERIFY(window.requestedFormat().alphaBufferSize() <= 0);
        window.create();
        QVERIFY(window.handle());
        window.setColor(Qt::transparent);
        QVERIFY(!window.handle());
        QVERIFY(!window.isVisible());
        QVERIFY(window.requestedFormat().alphaBufferSize() > 0);
        window.create();
        auto *overlay = window.handle();
        QVERIFY(overlay);
        window.setColor(QColor(10, 20, 30, 120));
        QCOMPARE(window.handle() == overlay, true);
        window.setColor(Qt::black);
        QVERIFY(!window.handle());
        QVERIFY(!window.isVisible());
        QVERIFY(window.requestedFormat().alphaBufferSize() <= 0);
    }
    void visibleSwapBelongsToTheShownSurface()
    {
        QQuickWindow window;
        const QColor fill(21, 96, 137);
        window.setColor(fill);
        window.resize(160, 96);
        bindWindowsPortalSurface(window);
        window.create();
        const auto id = window.winId();
        const auto frame = QStringLiteral("GXDE_PORTAL_FRAME {\"event\":\"firstFrameSwapped\",\"pid\":%1,"
                                          "\"hwnd\":\"0x%2\",\"qwindow\":\"0x%3\",\"graphicsApi\":\"Software\"}")
                               .arg(QCoreApplication::applicationPid()).arg(quintptr(id), 0, 16)
                               .arg(reinterpret_cast<quintptr>(&window), 0, 16).toUtf8();
        QTest::ignoreMessage(QtInfoMsg, frame.constData());
        // The product observes swaps on the GUI thread. Wait for that queue,
        // not just for the render loop to emit the signal, before hiding it.
        bool guiSwapDelivered = false;
        connect(&window, &QQuickWindow::frameSwapped, &window,
                [&guiSwapDelivered] { guiSwapDelivered = true; }, Qt::QueuedConnection);
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        QTRY_VERIFY(guiSwapDelivered);
        const QImage image = window.grabWindow();
        QVERIFY(!image.isNull());
        QCOMPARE(image.pixelColor(image.width()/2, image.height()/2), fill);
        window.hide();
    }
};

QTEST_MAIN(PortalSurfaceTest)
#include "tst_windows_portal_surface.moc"
