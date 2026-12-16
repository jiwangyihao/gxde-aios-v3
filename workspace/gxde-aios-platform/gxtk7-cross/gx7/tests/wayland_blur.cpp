// SPDX-License-Identifier: GPL-3.0-or-later
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QTest>
#include <QtWaylandClient/private/qwaylandwindow_p.h>

class WaylandBlur final : public QObject {
    Q_OBJECT

    // The surface-less interval cannot produce a frame. Observe the very
    // rectangle that paints it, then compare actual pixels once mapped again.
    static QQuickItem *background(QQuickItem *item, QSize size)
    {
        if (!item->isVisible())
            return nullptr;
        if (item->inherits("QQuickRectangle") && item->width() > size.width() / 2
            && item->height() > size.height() / 2
            && item->property("color").value<QColor>().alpha() == 255)
            return item;
        for (auto *child : item->childItems()) {
            if (auto *fill = background(child, size))
                return fill;
        }
        return nullptr;
    }

private slots:
    void initTestCase()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("wayland"));
        QQuickStyle::setStyle("QtQuick.Controls.Gxde");
        // Resetting the native surface under a live Qt Quick window requires
        // SHM: an EGL swapchain would still own the old wl_surface.
        QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);
    }

    void surfaceLifetime_data()
    {
        QTest::addColumn<bool>("dialog");
        QTest::addColumn<int>("alpha");
        QTest::newRow("main") << false << qRound(255 * 0.70);
        QTest::newRow("dialog") << true << qRound(255 * 0.78);
    }

    void surfaceLifetime()
    {
        QFETCH(bool, dialog);
        QFETCH(int, alpha);
        QQmlEngine engine;
        engine.addImportPath(qEnvironmentVariable("GX7_QML_ROOT"));
        QQmlComponent component(&engine);
        if (dialog) {
            component.setData("import QtQuick.Controls.Gxde 1.0 as GX\n"
                              "GX.GXAbstractDialog { visible: true; enableBlurWindow: false }", QUrl());
        } else {
            component.loadUrl(QUrl("qrc:/gx7/window/AppearanceWindow.qml"));
        }
        QVERIFY2(component.isReady(), qPrintable(component.errorString()));
        QScopedPointer<QObject> owner(component.create());
        auto *window = qobject_cast<QQuickWindow *>(owner.data());
        QVERIFY(window && QTest::qWaitForWindowExposed(window));
        auto *fill = background(window->contentItem(), window->size());
        QVERIFY(fill);
        const auto color = [fill] { return fill->property("color").value<QColor>(); };
        const auto pixel = [window, fill] {
            const auto point = fill->mapToScene(QPointF(14, fill->height() / 2));
            const auto image = window->grabWindow();
            return image.pixelColor((point * window->devicePixelRatio()).toPoint());
        };
        const QColor opaque = color();
        QCOMPARE(pixel().alpha(), 255);
        auto *native = dynamic_cast<QtWaylandClient::QWaylandWindow *>(window->handle());
        QVERIFY(native && native->surface());
        auto *effects = engine.singletonInstance<QObject *>("QtQuick.Controls.Gxde", "WindowEffects");
        QVERIFY(effects);
        bool supported = false;
        QVERIFY(QMetaObject::invokeMethod(effects, "isBlurSupported", qReturnArg(supported)));
        QVERIFY2(supported, "Requires a private compositor advertising org_kde_kwin_blur_manager");

        // Hiding alone drops the xdg role but can keep the wl_surface alive.
        // Exercise both halves of the QtWayland native lifecycle without
        // changing the QML visibility or the compositor's blur capability.
        const auto release = [native] {
            native->setVisible(false);
            native->reset();
        };
        const auto restore = [native] {
            native->initializeWlSurface();
            native->setVisible(true);
        };
        release();
        QVERIFY(window->isVisible() && !native->surface());
        bool sent = true;
        QVERIFY(QMetaObject::invokeMethod(effects, "setBlurBehind", qReturnArg(sent),
            Q_ARG(QWindow *, window), Q_ARG(QRectF, fill->boundingRect()), Q_ARG(int, 8)));
        QVERIFY(!sent);
        QVERIFY(window->setProperty("enableBlurWindow", true));
        QCoreApplication::sendPostedEvents(nullptr, QEvent::MetaCall);
        QCOMPARE(color(), opaque);
        QVERIFY(!window->property("blurActive").toBool());

        restore();
        QVERIFY(QTest::qWaitForWindowExposed(window));
        QTRY_VERIFY(window->property("blurActive").toBool());
        QVERIFY(qAbs(color().alpha() - alpha) <= 1);
        QTRY_VERIFY(qAbs(pixel().alpha() - alpha) <= 1);

        release();
        QVERIFY(!native->surface());
        QCOMPARE(color(), opaque);
        QVERIFY(!window->property("blurActive").toBool());
        restore();
        QVERIFY(QTest::qWaitForWindowExposed(window));
        QTRY_VERIFY(window->property("blurActive").toBool());
        QSignalSpy painted(window, &QQuickWindow::frameSwapped);
        QVERIFY(window->setProperty("enableBlurWindow", false));
        QTRY_VERIFY(!painted.isEmpty());
        QTRY_COMPARE(color(), opaque);
        QTRY_COMPARE(pixel().alpha(), 255);
        QVERIFY(!window->property("blurActive").toBool());
    }
};

QTEST_MAIN(WaylandBlur)
#include "wayland_blur.moc"
