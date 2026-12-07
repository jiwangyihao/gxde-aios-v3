#include <QAccessible>
#include <QApplication>
#include <QInputMethodEvent>
#include <QJSValue>
#include <QKeyEvent>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSettings>
#include <QTextCharFormat>
#include <QtQml/qqmlextensionplugin.h>
#include <QtTest>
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
