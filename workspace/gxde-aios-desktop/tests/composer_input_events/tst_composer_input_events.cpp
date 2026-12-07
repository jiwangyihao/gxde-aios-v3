#include <QAccessible>
#include <QApplication>
#include <QDir>
#include <QFile>
#include <QImage>
#include <QInputMethodEvent>
#include <QJSValue>
#include <QKeyEvent>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QScreen>
#include <QSettings>
#include <QTextCharFormat>
#include <QtQml/qqmlextensionplugin.h>
#include <QtTest>
#include <cmath>
#include <memory>

// Identical static production-module registrations to app/UiImports.h.
Q_IMPORT_QML_PLUGIN(GxdeNativePlugin)
Q_IMPORT_QML_PLUGIN(GxdeDesktopPlugin)

class ComposerInputEvents : public QObject {
    Q_OBJECT
    std::unique_ptr<QQmlEngine> engine;
    std::unique_ptr<QQuickWindow> window;
    QQuickItem *composer = nullptr;
    QQuickItem *editor = nullptr;
    QObject *sessionA = nullptr;
    QObject *sessionB = nullptr;
    QObject *draft = nullptr;
    QString loadError;
    QStringList warnings;

    static QVariant plain(const QVariant &value)
    {
        return value.metaType() == QMetaType::fromType<QJSValue>()
            ? value.value<QJSValue>().toVariant() : value;
    }
    static QVariantList sent(QObject *session)
    {
        return plain(session->property("sent")).toList();
    }
    QString text() const { return editor->property("text").toString(); }
    QQuickItem *button(const char *name) const
    {
        return window->findChild<QQuickItem *>(QString::fromLatin1(name));
    }
    QQuickItem *settingsSwitch() const
    {
        return qobject_cast<QQuickItem *>(window->findChild<QObject *>("settingsLoader")
                                            ->property("item").value<QObject *>());
    }
    static QPoint center(QQuickItem *item)
    {
        return item->mapToScene(item->boundingRect().center()).toPoint();
    }
    void closeScene()
    {
        window.reset();
        engine.reset();
        composer = editor = nullptr;
        sessionA = sessionB = draft = nullptr;
    }
    bool openScene()
    {
        engine = std::make_unique<QQmlEngine>();
        connect(engine.get(), &QQmlEngine::warnings, this, [this](const QList<QQmlError> &errors) {
            for (const auto &error : errors) warnings.append(error.toString());
        });
        QQmlComponent component(engine.get(), QUrl::fromLocalFile(qEnvironmentVariable("GXDE_COMPOSER_FIXTURE")));
        std::unique_ptr<QObject> root(component.create());
        loadError = component.errorString();
        auto *view = qobject_cast<QQuickWindow *>(root.get());
        if (!view) return false;
        window.reset(view);
        root.release();
        composer = button("chatComposerCard");
        editor = button("chatInput");
        sessionA = window->findChild<QObject *>("sessionA");
        sessionB = window->findChild<QObject *>("sessionB");
        draft = window->findChild<QObject *>("draftA");
        if (!composer || !editor || !sessionA || !sessionB || !draft) {
            loadError = "Shipping composer/editor or fixture boundary missing";
            return false;
        }
        window->requestActivate();
        if (!QTest::qWaitForWindowExposed(window.get(), 1000)) {
            loadError = "Private X11 window was not exposed";
            return false;
        }
        editor->forceActiveFocus();
        return true;
    }
    void typeAscii(const QByteArray &value)
    {
        editor->forceActiveFocus();
        for (const char key : value) QTest::keyClick(window.get(), key);
    }
    void preedit(const QString &value)
    {
        // Real Qt IM protocol: underlined preedit and selected candidate segment.
        // This is deliberately NOT an IBus/Fcitx candidate-window/device claim.
        QTextCharFormat underline;
        underline.setFontUnderline(true);
        QTextCharFormat selected;
        selected.setFontUnderline(true);
        selected.setBackground(Qt::blue);
        selected.setForeground(Qt::white);
        const QList<QInputMethodEvent::Attribute> attributes = {
            {QInputMethodEvent::TextFormat, 0, 1, selected},
            {QInputMethodEvent::TextFormat, 1, int(value.size()) - 1, underline},
            {QInputMethodEvent::Cursor, int(value.size()), 1, {}}
        };
        QInputMethodEvent event(value, attributes);
        QCoreApplication::sendEvent(editor, &event);
    }
    void commitText(const QString &value)
    {
        QInputMethodEvent event;
        event.setCommitString(value);
        QCoreApplication::sendEvent(editor, &event);
    }
    void repeat(int key, Qt::KeyboardModifiers modifiers = Qt::NoModifier)
    {
        // X11 repeats include an auto-repeat release. Neither part is a fresh press.
        for (const auto type : {QEvent::KeyRelease, QEvent::KeyPress}) {
            QKeyEvent event(type, key, modifiers, QStringLiteral("\r"), true, 1);
            QCoreApplication::sendEvent(window.get(), &event);
        }
    }
    static void keyRows()
    {
        QTest::addColumn<int>("key");
        QTest::addColumn<Qt::KeyboardModifiers>("modifiers");
        QTest::newRow("Return") << int(Qt::Key_Return) << Qt::KeyboardModifiers(Qt::NoModifier);
        QTest::newRow("Enter") << int(Qt::Key_Enter) << Qt::KeyboardModifiers(Qt::NoModifier);
        QTest::newRow("keypad-Enter") << int(Qt::Key_Enter) << Qt::KeyboardModifiers(Qt::KeypadModifier);
    }
    QImage captureFrame(const QString &name)
    {
        QSignalSpy frames(window.get(), &QQuickWindow::frameSwapped);
        window->update();
        if (frames.isEmpty() && !frames.wait(1000)) {
            loadError = "No rendered frame on the exposed private X11 window";
            return {};
        }
        QGuiApplication::sync();
        // Read the real X11 window, not a recreated control or offscreen mock.
        // Xvfb has no desktop compositor: these are not OS-shadow measurements.
        const QImage image = window->screen()->grabWindow(window->winId()).toImage();
        if (image.isNull() || !image.save(QDir(qEnvironmentVariable("GXDE_COMPOSER_EVIDENCE"))
                                             .filePath(name + ".png"))) {
            loadError = "Could not capture/save the private X11 window";
            return {};
        }
        return image;
    }
    static QRect pixels(QQuickItem *item)
    {
        // Shape and TextEdit override boundingRect() with their ink bounds.
        return item->mapRectToScene(QRectF(0, 0, item->width(), item->height())).toAlignedRect();
    }
    static QJsonArray rectJson(const QRect &rect)
    {
        return {rect.x(), rect.y(), rect.width(), rect.height()};
    }
    static int colorDistance(const QColor &a, const QColor &b)
    {
        const int r = a.red() - b.red(), g = a.green() - b.green(), bdiff = a.blue() - b.blue();
        return r * r + g * g + bdiff * bdiff;
    }
    static bool nearColor(const QColor &a, const QColor &b, int tolerance = 1)
    {
        return std::abs(a.red() - b.red()) <= tolerance && std::abs(a.green() - b.green()) <= tolerance
            && std::abs(a.blue() - b.blue()) <= tolerance && a.alpha() == b.alpha();
    }
    bool solidLine(const QImage &image, QPoint point, const QPoint &step, int count, const QColor &expected)
    {
        for (int i = 0; i < count; ++i, point += step) {
            const QColor actual = image.pixelColor(point);
            if (actual != expected) {
                loadError = QString("Frame/solid-color mismatch at (%1,%2): %3, expected %4")
                    .arg(point.x()).arg(point.y()).arg(actual.name(), expected.name());
                return false;
            }
        }
        return true;
    }
    bool roundedCorner(const QImage &image, const QRect &rect, const QColor &fill, const QColor &backdrop)
    {
        // Check the rendered silhouette against an 8-DIP quarter-circle. Ignore
        // only the 1-pixel antialias/hairline band, not the whole corner.
        for (int y = 0; y < 12; ++y) {
            for (int x = 0; x < 12; ++x) {
                const qreal distance = std::hypot(qMax(0.0, 8 - (x + 0.5)), qMax(0.0, 8 - (y + 0.5)));
                if (std::abs(distance - 8) <= 1.1) continue;
                const bool inside = distance < 8;
                const QColor actual = image.pixelColor(rect.topLeft() + QPoint(x, y));
                if ((colorDistance(actual, fill) < colorDistance(actual, backdrop)) != inside) {
                    loadError = QString("Rendered 8-DIP corner mismatch at local (%1,%2): %3")
                        .arg(x).arg(y).arg(actual.name());
                    return false;
                }
            }
        }
        return true;
    }
    static QJsonArray cornerProfile(const QImage &image, const QRect &rect, const QColor &fill, const QColor &backdrop)
    {
        QJsonArray rows;
        for (int y = 0; y < 8; ++y) {
            int x = 0;
            while (x < 12) {
                const QColor color = image.pixelColor(rect.topLeft() + QPoint(x, y));
                if (colorDistance(color, fill) < colorDistance(color, backdrop)) break;
                ++x;
            }
            rows.append(x);
        }
        return rows;
    }
    bool saveMeasurements(const QString &name, const QJsonObject &values)
    {
        QFile file(QDir(qEnvironmentVariable("GXDE_COMPOSER_EVIDENCE")).filePath(name + ".json"));
        const QByteArray json = QJsonDocument(values).toJson();
        return file.open(QIODevice::WriteOnly) && file.write(json) == json.size();
    }

private slots:
    void initTestCase()
    {
        QCOMPARE(QGuiApplication::platformName(), QStringLiteral("xcb"));
        qInfo("BOUNDARY: candidate-compiled ChatComposer + ChatDraft; fixture session only, no Host/model. "
              "QWindow key delivery and editor QInputMethodEvents on isolated X11; NOT a physical Chinese IME/device test.");
    }
    void init()
    {
        QSettings settings;
        settings.remove("ChatInput");
        settings.sync();
        warnings.clear();
        QVERIFY2(openScene(), qPrintable(loadError));
        QVERIFY(editor->hasActiveFocus());
        QCOMPARE(composer->property("enterToSend"), QVariant(true));
    }
    void cleanup()
    {
        closeScene();
        QVERIFY2(warnings.isEmpty(), qPrintable(warnings.join('\n')));
    }
    void surfaceFrames_data()
    {
        QTest::addColumn<bool>("dark");
        QTest::newRow("light") << false;
        QTest::newRow("dark") << true;
    }
    void surfaceFrames()
    {
        QFETCH(bool, dark);
        window->setProperty("darkTheme", dark);
        QTRY_COMPARE(window->property("actualDarkTheme").toBool(), dark);
        QCOMPARE(window->devicePixelRatio(), qreal(1));
        auto *surface = button("chatComposerSurface");
        auto *action = button("sendMessage");
        auto *arrow = button("composerSendArrow");
        auto *plus = button("addChatAttachment");
        auto *permission = button("composerPermission");
        auto *model = button("composerModel");
        auto *reasoning = button("composerReasoning");
        QVERIFY(surface && action && arrow && plus && permission && model && reasoning);
        auto *actionSurface = qobject_cast<QQuickItem *>(action->property("background").value<QObject *>());
        QVERIFY(actionSurface);
        QTest::mouseMove(window.get(), QPoint(window->width() - 1, window->height() - 1));
        window->contentItem()->forceActiveFocus();
        const QString theme = dark ? QStringLiteral("dark") : QStringLiteral("light");
        const QColor panel(dark ? "#2c2c2c" : "#ffffff");
        const QColor base(dark ? "#0c5c94" : "#0b79b3");
        const QColor hover(dark ? "#0e6baa" : "#096697");
        const QColor backdrop(dark ? "#181818" : "#d8d8d8");
        const QImage empty = captureFrame(theme + "-empty");
        QVERIFY2(!empty.isNull(), qPrintable(loadError));
        QCOMPARE(empty.size(), QSize(window->width(), window->height()));
        const QRect cardRect = pixels(surface), actionRect = pixels(action), editorRect = pixels(editor);
        const QPoint swatch = actionRect.topLeft() + QPoint(5, actionRect.height() / 2);
        const QColor disabledPixel = empty.pixelColor(swatch);
        const QColor expectedDisabled(qRound(0.4 * base.red() + 0.6 * panel.red()),
                                     qRound(0.4 * base.green() + 0.6 * panel.green()),
                                     qRound(0.4 * base.blue() + 0.6 * panel.blue()));
        const qreal disabledOpacity = action->opacity();
        const int dr = base.red() - panel.red(), dg = base.green() - panel.green(), db = base.blue() - panel.blue();
        const qreal effectiveOpacity = qreal((disabledPixel.red() - panel.red()) * dr
            + (disabledPixel.green() - panel.green()) * dg + (disabledPixel.blue() - panel.blue()) * db)
            / (dr * dr + dg * dg + db * db);
        typeAscii("frame");
        const QImage ready = captureFrame(theme + "-ready");
        QVERIFY2(!ready.isNull(), qPrintable(loadError));
        QVERIFY(action->isEnabled());
        QVERIFY(!action->property("hovered").toBool());
        QTest::mouseMove(window.get(), center(action));
        QTRY_VERIFY(action->property("hovered").toBool());
        const QImage hovered = captureFrame(theme + "-hover");
        QVERIFY2(!hovered.isNull(), qPrintable(loadError));
        const QRect arrowRect = pixels(arrow);
        const QRect arrowInkArea = actionRect.adjusted(4, 4, -4, -4);
        QRect blueBody;
        for (int y = actionRect.top(); y <= actionRect.bottom(); ++y) {
            for (int x = actionRect.left(); x <= actionRect.right(); ++x) {
                if (ready.pixelColor(x, y) == base) blueBody |= QRect(x, y, 1, 1);
            }
        }
        QRect arrowInk;
        for (int y = arrowInkArea.top(); y <= arrowInkArea.bottom(); ++y) {
            for (int x = arrowInkArea.left(); x <= arrowInkArea.right(); ++x) {
                // A thin antialiased stem need not contain a fully white pixel.
                const QColor pixel = ready.pixelColor(x, y);
                if (colorDistance(pixel, QColor(Qt::white)) < colorDistance(pixel, base))
                    arrowInk |= QRect(x, y, 1, 1);
            }
        }
        QJsonArray shadow;
        for (int offset = 1; offset <= 20; ++offset)
            shadow.append(ready.pixelColor(cardRect.left() - offset, cardRect.center().y()).name());
        QJsonArray toolGaps;
        QJsonArray toolPixelGaps;
        QJsonArray toolPixelRects;
        const QList<QQuickItem *> tools{plus, permission, model, reasoning};
        for (int i = 1; i < tools.size(); ++i)
            toolGaps.append(tools[i]->mapToScene(QPointF()).x()
                            - tools[i - 1]->mapToScene(QPointF(tools[i - 1]->width(), 0)).x());
        for (int i = 0; i < tools.size(); ++i) {
            toolPixelRects.append(rectJson(pixels(tools[i])));
            if (i > 0)
                toolPixelGaps.append(pixels(tools[i]).left() - pixels(tools[i - 1]).right() - 1);
        }
        const QJsonObject measured{
            {"theme", theme}, {"capture", "QScreen.grabWindow; exposed isolated X11 window; no OS compositor"},
            {"dpr", window->devicePixelRatio()}, {"window_px", QJsonArray{ready.width(), ready.height()}},
            {"card_px", rectJson(cardRect)}, {"action_px", rectJson(actionRect)},
            {"action_blue_ink_px", rectJson(blueBody)},
            {"plus_px", rectJson(pixels(plus))}, {"arrow_item_px", rectJson(arrowRect)},
            {"arrow_white_ink_px", rectJson(arrowInk)}, {"editor_px", rectJson(editorRect)},
            {"card_radius_DIP", surface->property("radius").toDouble()},
            {"action_radius_DIP", actionSurface->property("radius").toDouble()},
            {"tool_gaps_DIP", toolGaps}, {"panel_RGB", ready.pixelColor(cardRect.center().x(), cardRect.top() + 8).name()},
            {"tool_gap_px", toolPixelGaps}, {"tool_rects_px", toolPixelRects},
            {"toolbar_spacing_DIP", plus->parentItem()->property("spacing").toDouble()},
            {"base_RGB", ready.pixelColor(swatch).name()}, {"hover_RGB", hovered.pixelColor(swatch).name()},
            {"empty_RGB", disabledPixel.name()}, {"empty_expected_RGB", expectedDisabled.name()},
            {"empty_item_opacity", disabledOpacity}, {"empty_measured_effective_opacity", effectiveOpacity},
            {"card_corner_first_body_x_px", cornerProfile(ready, cardRect, panel, backdrop)},
            {"action_corner_first_body_x_px", cornerProfile(ready, actionRect, base, panel)},
            {"left_shadow_RGB_offsets_1_to_20_px", shadow},
            {"editor_perimeter_samples", 2 * editorRect.width() + 2 * editorRect.height()},
            {"geometry_scope", "Component-local dimensions only; fixture placement is not a reference/W4/W9 assertion"}
        };
        QVERIFY(saveMeasurements(theme + "-measurements", measured));
        qInfo().noquote() << QJsonDocument(measured).toJson(QJsonDocument::Compact);
        QCOMPARE(surface->property("radius").toDouble(), 8.0);
        QCOMPARE(actionSurface->property("radius").toDouble(), 8.0);
        QCOMPARE(QSizeF(action->width(), action->height()), QSizeF(34, 34));
        QCOMPARE(actionRect.size(), QSize(34, 34));
        QCOMPARE(blueBody, actionRect);
        QCOMPARE(QSizeF(plus->width(), plus->height()), QSizeF(28, 28));
        QCOMPARE(QSizeF(arrow->width(), arrow->height()), QSizeF(18, 18));
        QCOMPARE(arrowRect.center(), actionRect.center());
        QVERIFY(arrowInk.width() >= 6 && arrowInk.height() >= 10 && arrowRect.contains(arrowInk));
        QCOMPARE(plus->parentItem()->property("spacing").toDouble(), 12.0);
        // Check logical and raster gaps independently: pixel rounding must not
        // hide a regression in the font-based pill-width allocation.
        for (const auto gap : toolGaps) QCOMPARE(gap.toDouble(), 12.0);
        for (const auto gap : toolPixelGaps) QCOMPARE(gap.toInt(), 12);
        QCOMPARE(disabledOpacity, qreal(0.4));
        QVERIFY2(nearColor(disabledPixel, expectedDisabled), qPrintable(disabledPixel.name()));
        QVERIFY(std::abs(effectiveOpacity - 0.4) < 0.01);
        QCOMPARE(ready.pixelColor(swatch), base);
        QCOMPARE(hovered.pixelColor(swatch), hover);
        int previousShadow = -1;
        for (const auto value : shadow) {
            const QColor sample(value.toString());
            QVERIFY(sample.red() >= previousShadow && sample.red() <= backdrop.red());
            QCOMPARE(sample.red(), sample.green());
            QCOMPARE(sample.red(), sample.blue());
            previousShadow = sample.red();
        }
        QVERIFY(QColor(shadow.first().toString()).red() < QColor(shadow.last().toString()).red());
        QVERIFY2(solidLine(ready, cardRect.topLeft() + QPoint(12, 8), QPoint(1, 0), cardRect.width() - 24, panel), qPrintable(loadError));
        QVERIFY2(solidLine(ready, QPoint(cardRect.right() - 4, cardRect.top() + 12), QPoint(0, 1), cardRect.height() - 24, panel), qPrintable(loadError));
        QVERIFY2(roundedCorner(ready, cardRect, panel, backdrop), qPrintable(loadError));
        QVERIFY2(roundedCorner(ready, actionRect, base, panel), qPrintable(loadError));
        // A frame regression is visible even when background remains null on the
        // editor but a parent ScrollView accidentally draws its own inner border.
        QVERIFY2(solidLine(empty, editorRect.topLeft(), QPoint(1, 0), editorRect.width(), panel), qPrintable(loadError));
        QVERIFY2(solidLine(empty, editorRect.bottomLeft(), QPoint(1, 0), editorRect.width(), panel), qPrintable(loadError));
        QVERIFY2(solidLine(empty, editorRect.topLeft(), QPoint(0, 1), editorRect.height(), panel), qPrintable(loadError));
        QVERIFY2(solidLine(empty, editorRect.topRight(), QPoint(0, 1), editorRect.height(), panel), qPrintable(loadError));
    }
    void editorDescriptionTracksInputState_data()
    {
        QTest::addColumn<bool>("alternate");
        QTest::newRow("default") << false;
        QTest::newRow("alternate") << true;
    }
    void editorDescriptionTracksInputState()
    {
        QFETCH(bool, alternate);
        if (alternate) {
            settingsSwitch()->forceActiveFocus(Qt::TabFocusReason);
            QTest::keyClick(window.get(), Qt::Key_Space);
        }
        QCOMPARE(composer->property("enterToSend").toBool(), !alternate);
        auto *accessible = QAccessible::queryAccessibleInterface(editor);
        QVERIFY(accessible);
        const QString idle = alternate ? QStringLiteral("Ctrl+Enter 发送，Enter 换行")
                                       : QStringLiteral("Enter 发送，Shift+Enter 换行");
        QJsonObject descriptions;
        const auto record = [&](const QString &state) {
            const QString description = accessible->text(QAccessible::Description);
            descriptions.insert(state, QJsonObject{{"description", description},
                {"placeholder", editor->property("placeholderText").toString()}});
            return description;
        };
        QCOMPARE(record("idle"), idle);
        QVERIFY(editor->property("placeholderText").toString().contains(idle));
        typeAscii("prefix ");
        preedit(QStringLiteral("你好"));
        QVERIFY(editor->property("inputMethodComposing").toBool());
        QCOMPARE(record("preedit"), QStringLiteral("按 Enter 确认输入，不会发送。"));
        QTest::keyClick(window.get(), Qt::Key_Return);
        QCOMPARE(sent(sessionA).size(), 0);
        commitText(QStringLiteral("你好"));
        QVERIFY(!editor->property("inputMethodComposing").toBool());
        QCOMPARE(record("committed"), idle);
        QTest::keyClick(window.get(), Qt::Key_Return, alternate ? Qt::ControlModifier : Qt::NoModifier);
        QCOMPARE(sent(sessionA).size(), 1);
        QVERIFY(draft->property("submitting").toBool());
        const QString submitting = record("submitting");
        QVERIFY(!submitting.isEmpty() && !submitting.contains("Enter"));
        QVERIFY(!editor->property("placeholderText").toString().contains(idle));
        bool submittingNotice = false;
        for (auto *item : window->findChildren<QQuickItem *>())
            submittingNotice |= item->isVisible() && item->property("text").toString() == QStringLiteral("正在提交…");
        QVERIFY(submittingNotice);
        QVERIFY(QMetaObject::invokeMethod(sessionA, "accept"));
        sessionA->setProperty("running", true);
        QCOMPARE(record("running"), QStringLiteral("可以先写草稿，等本次回复结束后再发送。"));
        QVERIFY(!editor->property("placeholderText").toString().contains(idle));
        editor->forceActiveFocus();
        preedit(QStringLiteral("继续"));
        QVERIFY(editor->property("inputMethodComposing").toBool());
        QCOMPARE(record("running-preedit"), QStringLiteral("按 Enter 确认输入，不会发送。"));
        QTest::keyClick(window.get(), Qt::Key_Return);
        QCOMPARE(sent(sessionA).size(), 1);
        commitText(QStringLiteral("继续"));
        QCOMPARE(record("running-committed"), QStringLiteral("可以先写草稿，等本次回复结束后再发送。"));
        sessionA->setProperty("cancellationPending", true);
        const QString cancelling = record("cancelling");
        QVERIFY(!cancelling.isEmpty() && !cancelling.contains("Enter"));
        QVERIFY(!editor->property("placeholderText").toString().contains(idle));
        sessionA->setProperty("cancellationPending", false);
        sessionA->setProperty("running", false);
        QCOMPARE(record("idle-again"), idle);
        QVERIFY(saveMeasurements(alternate ? "description-alternate" : "description-default", descriptions));
        qInfo().noquote() << QJsonDocument(descriptions).toJson(QJsonDocument::Compact);
    }
    void returnAndShift_data() { keyRows(); }
    void returnAndShift()
    {
        QFETCH(int, key);
        QFETCH(Qt::KeyboardModifiers, modifiers);
        auto *accessible = QAccessible::queryAccessibleInterface(editor);
        QVERIFY(accessible);
        QCOMPARE(accessible->text(QAccessible::Name), QStringLiteral("消息草稿"));
        typeAscii("first");
        QTest::keyClick(window.get(), Qt::Key(key), modifiers | Qt::ShiftModifier);
        typeAscii("second");
        QCOMPARE(text(), QStringLiteral("first\nsecond"));
        QCOMPARE(sent(sessionA).size(), 0);
        QTest::keyClick(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 1);
        QCOMPARE(sent(sessionA).first().toMap().value("text").toString(), QStringLiteral("first\nsecond"));
        QVERIFY(draft->property("submitting").toBool());
        QCOMPARE(text(), QStringLiteral("first\nsecond")); // Original ChatDraft retains pending text.
        QVERIFY(QMetaObject::invokeMethod(sessionA, "accept"));
        QCOMPARE(text(), QString());
        QVERIFY(!draft->property("submitting").toBool());
    }
    void chineseConfirmation_data() { keyRows(); }
    void chineseConfirmation()
    {
        QFETCH(int, key);
        QFETCH(Qt::KeyboardModifiers, modifiers);
        typeAscii("prefix: replace");
        QTest::keyClick(window.get(), Qt::Key_Left, Qt::ControlModifier | Qt::ShiftModifier);
        QCOMPARE(editor->property("selectedText").toString(), QStringLiteral("replace"));
        preedit(QStringLiteral("你好"));
        QVERIFY(editor->property("inputMethodComposing").toBool());
        QCOMPARE(editor->property("preeditText").toString(), QStringLiteral("你好"));
        preedit(QStringLiteral("您好"));
        QCOMPARE(editor->property("preeditText").toString(), QStringLiteral("您好"));
        QCOMPARE(sent(sessionA).size(), 0);
        // The confirming press reaches the editor before the IME delivers commit.
        // The unselected prefix keeps submission eligible: zero sends cannot be
        // explained by the blank-draft guard instead of IME confirmation handling.
        QVERIFY(composer->property("canSubmit").toBool());
        QTest::keyPress(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 0);
        commitText(QStringLiteral("您好，中国"));
        QVERIFY(!editor->property("inputMethodComposing").toBool());
        QCOMPARE(text(), QStringLiteral("prefix: 您好，中国"));
        QCOMPARE(draft->property("text").toString(), text());
        repeat(key, modifiers);
        QCOMPARE(sent(sessionA).size(), 0);
        QCOMPARE(text(), QStringLiteral("prefix: 您好，中国"));
        QTest::keyRelease(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 0);
        QTest::keyClick(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 1);
        QCOMPARE(sent(sessionA).first().toMap().value("text").toString(), QStringLiteral("prefix: 您好，中国"));
    }
    void consumedImeReturnDoesNotEatFreshReturn()
    {
        preedit(QStringLiteral("中文候选"));
        QVERIFY(editor->property("inputMethodComposing").toBool());
        // Another legitimate delivery order: the IME consumes its Return, so no
        // confirming QKeyEvent reaches the editor at all. No timing grace period.
        commitText(QStringLiteral("中文候选"));
        QVERIFY(!editor->property("inputMethodComposing").toBool());
        QCOMPARE(text(), QStringLiteral("中文候选"));
        QCOMPARE(sent(sessionA).size(), 0);
        QTest::keyClick(window.get(), Qt::Key_Return);
        QCOMPARE(sent(sessionA).size(), 1);
        QCOMPARE(sent(sessionA).first().toMap().value("text").toString(), QStringLiteral("中文候选"));
    }
    void heldAcrossBusyAndAcceptance_data() { keyRows(); }
    void heldAcrossBusyAndAcceptance()
    {
        QFETCH(int, key);
        QFETCH(Qt::KeyboardModifiers, modifiers);
        typeAscii("first");
        QTest::keyPress(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 1);
        QVERIFY(draft->property("submitting").toBool());
        repeat(key, modifiers);
        QCOMPARE(sent(sessionA).size(), 1);
        typeAscii("-edited");
        QVERIFY(QMetaObject::invokeMethod(sessionA, "accept"));
        QVERIFY(!draft->property("submitting").toBool());
        QCOMPARE(text(), QStringLiteral("first-edited"));
        repeat(key, modifiers);
        repeat(key, modifiers);
        QCOMPARE(sent(sessionA).size(), 1);
        QCOMPARE(text(), QStringLiteral("first-edited"));
        QTest::keyRelease(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 1);
        QTest::keyClick(window.get(), Qt::Key(key), modifiers);
        QCOMPARE(sent(sessionA).size(), 2);
        QCOMPARE(sent(sessionA).at(1).toMap().value("text").toString(), QStringLiteral("first-edited"));
    }
    void heldWhileUnavailable()
    {
        typeAscii("wait for ready");
        sessionA->setProperty("ready", false);
        QTest::keyPress(window.get(), Qt::Key_Return);
        QCOMPARE(sent(sessionA).size(), 0);
        sessionA->setProperty("ready", true);
        repeat(Qt::Key_Return);
        QCOMPARE(sent(sessionA).size(), 0);
        QCOMPARE(text(), QStringLiteral("wait for ready"));
        QTest::keyRelease(window.get(), Qt::Key_Return);
        QTest::keyClick(window.get(), Qt::Key_Return);
        QCOMPARE(sent(sessionA).size(), 1);
    }
    void disabledAndBlank_data()
    {
        QTest::addColumn<QString>("state");
        for (const auto *state : {"empty", "whitespace", "disconnected", "not-ready", "disabled", "running", "cancelling"})
            QTest::newRow(state) << QString::fromLatin1(state);
    }
    void disabledAndBlank()
    {
        QFETCH(QString, state);
        if (state == "whitespace") commitText(QStringLiteral(" \t\n　"));
        else if (state != "empty") typeAscii("preserve me");
        if (state == "disconnected") composer->setProperty("connected", false);
        if (state == "not-ready") sessionA->setProperty("ready", false);
        if (state == "disabled") composer->setEnabled(false);
        if (state == "running") sessionA->setProperty("running", true);
        if (state == "cancelling") sessionA->setProperty("cancellationPending", true);
        const QString before = text();
        QTest::keyClick(window.get(), Qt::Key_Return);
        QTest::keyClick(window.get(), Qt::Key_Enter, Qt::KeypadModifier);
        QCOMPARE(sent(sessionA).size(), 0);
        QCOMPARE(sessionA->property("cancelCount").toInt(), 0);
        QCOMPARE(text(), before);
    }
    void settingsSwitchAccessibility()
    {
        auto *control = settingsSwitch();
        QVERIFY(control);
        QVERIFY(control->inherits("QQuickSwitch"));
        auto *accessible = QAccessible::queryAccessibleInterface(control);
        QVERIFY(accessible);
        QCOMPARE(accessible->text(QAccessible::Name), QStringLiteral("Enter 发送"));
        QVERIFY(control->property("activeFocusOnTab").toBool());
    }
    void realSwitchPersistsAlternative_data() { keyRows(); }
    void realSwitchPersistsAlternative()
    {
        QFETCH(int, key);
        QFETCH(Qt::KeyboardModifiers, modifiers);
        auto *control = settingsSwitch();
        QVERIFY(control);
        QVERIFY(control->inherits("QQuickSwitch"));
        control->forceActiveFocus(Qt::TabFocusReason);
        QVERIFY(control->hasActiveFocus());
        QTest::keyClick(window.get(), Qt::Key_Space);
        QCOMPARE(composer->property("enterToSend"), QVariant(false));
        QVERIFY(!control->property("checked").toBool());
        typeAscii("left");
        QTest::keyClick(window.get(), Qt::Key(key), modifiers);
        typeAscii("right");
        QCOMPARE(text(), QStringLiteral("left\nright"));
        QCOMPARE(sent(sessionA).size(), 0);
        QTest::keyClick(window.get(), Qt::Key(key), modifiers | Qt::ControlModifier);
        QCOMPARE(sent(sessionA).size(), 1);
        QCOMPARE(sent(sessionA).first().toMap().value("text").toString(), QStringLiteral("left\nright"));
        closeScene(); // Destroys the Settings owner and engine; not a property echo.
        QSettings stored;
        stored.sync();
        QVERIFY(stored.contains("ChatInput/enterToSend"));
        QVERIFY(!stored.value("ChatInput/enterToSend").toBool());
        QVERIFY2(openScene(), qPrintable(loadError));
        QCOMPARE(composer->property("enterToSend"), QVariant(false));
        QVERIFY(settingsSwitch() && !settingsSwitch()->property("checked").toBool());
        typeAscii("new instance");
        QTest::keyClick(window.get(), Qt::Key(key), modifiers);
        typeAscii("still newline");
        QCOMPARE(sent(sessionA).size(), 0);
        QTest::keyClick(window.get(), Qt::Key(key), modifiers | Qt::ControlModifier);
        QCOMPARE(sent(sessionA).size(), 1);
        QCOMPARE(sent(sessionA).first().toMap().value("text").toString(), QStringLiteral("new instance\nstill newline"));
    }
    void staleButtonGesture_data()
    {
        QTest::addColumn<QString>("transition");
        QTest::addColumn<bool>("keyboard");
        for (const auto *transition : {"send-to-stop", "stop-to-send", "send-session", "stop-session", "turn"}) {
            QTest::newRow(qPrintable(QString(transition) + "-mouse")) << QString(transition) << false;
            QTest::newRow(qPrintable(QString(transition) + "-Space")) << QString(transition) << true;
        }
    }
    void staleButtonGesture()
    {
        QFETCH(QString, transition);
        QFETCH(bool, keyboard);
        const bool initiallyRunning = !transition.startsWith("send-");
        if (transition == "send-session") {
            window->setProperty("activeSession", QVariant::fromValue(sessionB));
            typeAscii("other session draft");
            window->setProperty("activeSession", QVariant::fromValue(sessionA));
        }
        typeAscii("ready draft");
        sessionA->setProperty("running", initiallyRunning);
        auto *oldButton = button(initiallyRunning ? "stopGeneration" : "sendMessage");
        QVERIFY(oldButton && oldButton->isVisible() && oldButton->isEnabled());
        auto *accessible = QAccessible::queryAccessibleInterface(oldButton);
        QVERIFY(accessible);
        QCOMPARE(accessible->text(QAccessible::Name), initiallyRunning ? QStringLiteral("停止") : QStringLiteral("发送"));
        const QPoint position = center(oldButton);
        if (keyboard) {
            oldButton->forceActiveFocus();
            QTest::keyPress(window.get(), Qt::Key_Space);
        } else {
            QTest::mousePress(window.get(), Qt::LeftButton, Qt::NoModifier, position);
        }
        QVERIFY(oldButton->property("pressed").toBool());
        QObject *owner = sessionA;
        if (transition.endsWith("-session")) {
            sessionB->setProperty("running", initiallyRunning);
            window->setProperty("activeSession", QVariant::fromValue(sessionB));
            owner = sessionB;
        } else if (transition == "turn") {
            sessionA->setProperty("running", false);
            sessionA->setProperty("running", true);
        } else {
            sessionA->setProperty("running", !initiallyRunning);
        }
        const bool nowRunning = owner->property("running").toBool();
        auto *newButton = button(nowRunning ? "stopGeneration" : "sendMessage");
        QVERIFY(newButton && newButton->isVisible() && newButton->isEnabled());
        QCOMPARE(center(newButton), position); // Same-position action, not a second target.
        if (keyboard) QTest::keyRelease(window.get(), Qt::Key_Space);
        else QTest::mouseRelease(window.get(), Qt::LeftButton, Qt::NoModifier, position);
        QCOMPARE(sent(sessionA).size(), 0);
        QCOMPARE(sent(sessionB).size(), 0);
        QCOMPARE(sessionA->property("cancelCount").toInt(), 0);
        QCOMPARE(sessionB->property("cancelCount").toInt(), 0);
        QCOMPARE(window->findChild<QObject *>("draftA")->property("text").toString(), QStringLiteral("ready draft"));
        if (transition == "send-session")
            QCOMPARE(window->findChild<QObject *>("draftB")->property("text").toString(), QStringLiteral("other session draft"));
        // A new, independently aimed gesture must still work after rejection.
        if (keyboard) {
            newButton->forceActiveFocus();
            QTest::keyClick(window.get(), Qt::Key_Space);
        } else {
            QTest::mouseClick(window.get(), Qt::LeftButton, Qt::NoModifier, center(newButton));
        }
        if (nowRunning) QCOMPARE(owner->property("cancelCount").toInt(), 1);
        else QCOMPARE(sent(owner).size(), 1);
    }
};

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    QCoreApplication::setOrganizationName("GXDE-Composer-Component-Test");
    QCoreApplication::setApplicationName("input-events");
    QAccessible::setActive(true);
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");
    QQuickStyle::setFallbackStyle("Basic");
    ComposerInputEvents test;
    return QTest::qExec(&test, argc, argv);
}
#include "tst_composer_input_events.moc"
