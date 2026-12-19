#include "AppEnvironment.h"
#include "DesktopTranslations.h"
#include "UiImports.h"
#include <QAccessible>
#include <QApplication>
#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QSettings>
#include <QTest>

namespace {
QRectF sceneRect(QQuickItem *item)
{
    return item->mapRectToScene(item->boundingRect());
}

QRectF clipRect(QQuickItem *item)
{
    QRectF clip(QPointF(), item->window()->size());
    for (auto *p = item->parentItem(); p; p = p->parentItem())
        if (p->clip()) clip = clip.intersected(sceneRect(p));
    return clip;
}

bool inView(QQuickItem *item)
{
    return item && item->window() && item->window()->isExposed() && item->isVisible()
        && !item->size().isEmpty() && clipRect(item).adjusted(-1, -1, 1, 1).contains(sceneRect(item));
}

bool tabTo(QQuickWindow *window, QQuickItem *target, Qt::Key key = Qt::Key_Tab)
{
    for (int i = 0; i < 160 && !target->hasActiveFocus(); ++i)
        QTest::keyClick(window, key);
    return target->hasActiveFocus();
}

bool openMenuAction(QQuickWindow *main, const char *action)
{
    auto *opener = main->findChild<QQuickItem *>("desktopMenuButton");
    auto *menu = main->findChild<QObject *>("desktopMenu");
    const auto failed = [&](const char *step) {
        qWarning() << action << step << "focused window/item" << QGuiApplication::focusWindow() << main->activeFocusItem()
                   << "menu open/index" << (menu && menu->property("opened").toBool())
                   << (menu ? menu->property("currentIndex").toInt() : -1);
        return false;
    };
    if (!opener || !menu || !tabTo(main, opener)) return failed("menu opener unreachable");
    QTest::keyClick(main, Qt::Key_Space);
    if (!QTest::qWaitFor([&] { return menu->property("opened").toBool() && menu->property("activeFocus").toBool(); }))
        return failed("menu did not acquire focus");
    auto *item = menu->findChild<QQuickItem *>(action);
    auto *owner = item ? item->property("menu").value<QObject *>() : nullptr;
    if (!owner) return failed("action has no menu");
    if (owner != menu) {
        // Popup.Item attaches its actions to Main only when the submenu opens.
        QTest::keyClick(main, Qt::Key_Down);
        auto *entry = main->activeFocusItem();
        if (!entry || entry->property("subMenu").value<QObject *>() != owner)
            return failed("Down did not focus the action's submenu");
        QTest::keyClick(main, Qt::Key_Right);
        menu = owner;
        if (!QTest::qWaitFor([&] { return menu->property("opened").toBool() && menu->property("activeFocus").toBool(); }))
            return failed("submenu did not acquire focus");
    }
    if (item->window() != main || QGuiApplication::focusWindow() != main)
        return failed("action does not belong to focused Main");
    for (int i = 0; i < menu->property("count").toInt() && !item->hasActiveFocus(); ++i) {
        const auto previous = menu->property("currentIndex").toInt();
        const auto *previousFocus = main->activeFocusItem();
        QTest::keyClick(item->window(), Qt::Key_Down);
        if (!QTest::qWaitFor([&] { return main->activeFocusItem() != previousFocus
                                       || menu->property("currentIndex").toInt() != previous; }))
            return failed("Down changed neither focus nor menu index");
    }
    if (!item->hasActiveFocus()) return failed("menu action unreachable");
    QTest::keyClick(item->window(), Qt::Key_Space);
    return true;
}

QMap<QString, QString> preferences()
{
    QSettings settings;
    settings.beginGroup("ChatAppearance");
    QMap<QString, QString> values;
    for (const auto &key : settings.allKeys()) values.insert(key, settings.value(key).toString());
    return values;
}

QJsonArray bounds(const QRectF &r) { return {r.x(), r.y(), r.width(), r.height()}; }

class Navigation : public QObject {
    Q_OBJECT
private slots:
    void appearance();
};

void Navigation::appearance()
{
    const bool narrow = qgetenv("APPEARANCE_LAYOUT") == "narrow";
    const bool reopen = qgetenv("APPEARANCE_PHASE") == "reopen";
    const auto dir = qEnvironmentVariable("APPEARANCE_OUTPUT");
    auto host = createShellHost();
    AppEnvironment env(*host);
    QVERIFY(env.load());
    env.activate("chat");
    auto *main = qobject_cast<QQuickWindow *>(env.qml.rootObjects().value(0));
    QVERIFY(main);
    QTRY_VERIFY(main->isActive() && main->isExposed());
    if (narrow) { QTRY_COMPARE(main->size(), QSize(420, 360)); QCOMPARE(qApp->font().pixelSize(), 24); }
    else { QTRY_VERIFY(main->width() >= 1000 && main->height() >= 600); }
    auto *opener = main->findChild<QQuickItem *>("desktopMenuButton");
    QVERIFY(opener);
    QVERIFY(openMenuAction(main, "settingsMenuItem"));
    QQuickWindow *settings = nullptr;
    QTRY_VERIFY((settings = main->findChild<QQuickWindow *>("settingsDialog")) && settings->isExposed());
    QTest::keyClick(settings, Qt::Key_Escape);
    QTRY_VERIFY(!settings->isVisible() && QGuiApplication::focusWindow() == main && opener->hasActiveFocus());
    QVERIFY(openMenuAction(main, "chatAppearanceButton"));
    auto *dialog = main->findChild<QQuickWindow *>("chatAppearanceDialog");
    QVERIFY(dialog);
    QTRY_VERIFY(dialog->isActive() && dialog->isExposed());
    const auto find = [dialog](const char *id) { return dialog->findChild<QQuickItem *>(id); };
    auto *done = find("closeChatAppearance"), *system = find("chatAppearanceSystem"),
         *light = find("chatAppearanceLight"), *dark = find("chatAppearanceDark"),
         *motion = find("chatReduceMotion"), *material = find("chatBackdropPreference"),
         *status = find("chatBackdropStatus");
    QVERIFY(done && system && light && dark && motion && material && status);
    QTRY_VERIFY(done->hasActiveFocus());
    const auto text = [](QObject *o) { return o->property("text").toString(); };
    const auto ax = [](QObject *o) { return QAccessible::queryAccessibleInterface(o); };
    QVERIFY(ax(done));
    QCOMPARE(ax(done)->text(QAccessible::Name), text(done));
    QCOMPARE(text(motion), QLocale().language() == QLocale::English ? QStringLiteral("Reduce conversation-switching animation") : QStringLiteral("减少会话切换动画"));
    auto *viewport = material->parentItem();
    while (viewport && !viewport->property("contentY").isValid()) viewport = viewport->parentItem();
    QVERIFY(viewport);
    const auto y = [&] { return viewport->property("contentY").toDouble(); };
    const auto checked = [](QQuickItem *i) { return i->property("checked").toBool(); };
    const auto state = [&](QQuickItem *choice, bool reduce, bool backdrop) {
        for (auto *radio : {system, light, dark})
            if (checked(radio) != (radio == choice)) return false;
        return checked(motion) == reduce && checked(material) == backdrop;
    };
    QTRY_VERIFY(state(reopen ? dark : system, reopen, !reopen));
    auto expected = preferences();
    QJsonArray observations;
    auto observeOption = [&](QQuickItem *item, QAccessible::Role role, const QString &stage) {
        auto *label = item->property("contentItem").value<QQuickItem *>();
        auto *indicator = item->property("indicator").value<QQuickItem *>();
        auto *a = ax(item);
        if (!label || !indicator || !a || a->role() != role || a->text(QAccessible::Name) != text(item)) return false;
        const auto fits = [&] {
            const auto space = [&](const char *p) { return label->property(p).toDouble(); };
            return inView(item) && inView(label) && inView(indicator) && item->hasActiveFocus()
                && text(label) == text(item) && !label->property("truncated").toBool()
                && space("contentWidth") <= label->width() - space("leftPadding") - space("rightPadding") + 1
                && space("contentHeight") <= label->height() - space("topPadding") - space("bottomPadding") + 1;
        };
        if (!QTest::qWaitFor(fits, 2000)) {
            qWarning() << stage << text(item) << sceneRect(item) << clipRect(item) << sceneRect(label)
                       << label->property("contentWidth") << label->property("contentHeight");
            return false;
        }
        observations.append(QJsonObject{{"stage", stage}, {"label", text(item)}, {"row", bounds(sceneRect(item))},
            {"viewport", bounds(clipRect(item))}, {"caption", bounds(sceneRect(label))}, {"indicator", bounds(sceneRect(indicator))},
            {"textWidth", label->property("contentWidth").toDouble()}, {"textHeight", label->property("contentHeight").toDouble()},
            {"checked", checked(item)}, {"scrollY", y()}});
        return dialog->grabWindow().save(dir + "/" + stage + ".png");
    };
    if (!reopen) {
        QVERIFY(tabTo(dialog, system));
        QVERIFY(observeOption(system, QAccessible::RadioButton, "system"));
        QTest::keyClick(dialog, Qt::Key_Down);
        QTRY_VERIFY(light->hasActiveFocus() && state(light, false, true));
        expected.insert("scheme", "light"); QCOMPARE(preferences(), expected);
        QTest::keyClick(dialog, Qt::Key_Down);
        QTRY_VERIFY(dark->hasActiveFocus() && state(dark, false, true));
        expected.insert("scheme", "dark"); QCOMPARE(preferences(), expected);
    }
    QVERIFY(tabTo(dialog, motion));
    QVERIFY(observeOption(motion, QAccessible::CheckBox, "motion"));
    if (!reopen) {
        QTest::keyClick(dialog, Qt::Key_Space);
        QTRY_VERIFY(state(dark, true, true));
        expected.insert("reduceMotion", "true"); QCOMPARE(preferences(), expected);
    }
    QVERIFY(tabTo(dialog, material));
    QVERIFY(observeOption(material, QAccessible::CheckBox, "material"));
    if (!reopen) {
        QTest::keyClick(dialog, Qt::Key_Space);
        QTRY_VERIFY(state(dark, true, false));
        expected.insert("useBackdrop", "false"); QCOMPARE(preferences(), expected);
    }
    QTRY_VERIFY(!text(status).isEmpty());
    QCOMPARE(ax(material)->text(QAccessible::Description), text(status));
    const auto overflows = viewport->property("contentHeight").toDouble() > viewport->height() + 1;
    if (narrow) QVERIFY(overflows);
    if (overflows) {
        QVERIFY(tabTo(dialog, status));
        QTest::keyClick(dialog, Qt::Key_Home);
        QTRY_VERIFY(qAbs(y() - viewport->property("originY").toDouble()) < 1);
        const auto top = y();
        QTest::keyClick(dialog, Qt::Key_PageDown);
        QTRY_VERIFY(y() > top + 1);
        QTest::keyClick(dialog, Qt::Key_End);
        QTRY_VERIFY(sceneRect(status).bottom() <= clipRect(status).bottom() + 1);
        QVERIFY(sceneRect(status).bottom() > clipRect(status).top());
        QVERIFY(dialog->grabWindow().save(dir + "/status-end.png"));
        const auto bottom = y();
        QTest::keyClick(dialog, Qt::Key_PageUp);
        QTRY_VERIFY(y() < bottom - 1);
        QVERIFY(tabTo(dialog, material, Qt::Key_Backtab));
        QVERIFY(observeOption(material, QAccessible::CheckBox, "reverse-material"));
    }
    QCOMPARE(preferences(), expected);
    if (reopen) {
        QCOMPARE(expected.value("scheme"), "dark"); QCOMPARE(expected.value("reduceMotion"), "true");
        QCOMPARE(expected.value("useBackdrop"), "false");
        QVERIFY(tabTo(dialog, done));
        QTest::keyClick(dialog, Qt::Key_Space);
    } else QTest::keyClick(dialog, Qt::Key_Escape);
    QTRY_VERIFY(!dialog->isVisible() && opener->hasActiveFocus());
    QFile report(dir + "/result.json");
    QVERIFY(report.open(QIODevice::WriteOnly | QIODevice::Truncate));
    QJsonObject stored;
    for (auto it = expected.cbegin(); it != expected.cend(); ++it) stored.insert(it.key(), it.value());
    const auto data = QJsonDocument(QJsonObject{{"pid", QCoreApplication::applicationPid()}, {"qt", qVersion()},
        {"locale", QLocale().name()}, {"fontPx", QFontInfo(qApp->font()).pixelSize()}, {"main", bounds(QRectF(QPointF(), main->size()))},
        {"viewportHeight", viewport->height()}, {"contentHeight", viewport->property("contentHeight").toDouble()},
        {"options", observations}, {"preferences", stored}, {"returnedFocus", opener->objectName()}}).toJson();
    QCOMPARE(report.write(data), data.size());
}
} // namespace

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    app.setOrganizationName("GXDE"); app.setApplicationName("gxde-aios-desktop");
    const QLocale locale(qEnvironmentVariable("APPEARANCE_LOCALE"));
    QLocale::setDefault(locale);
    if (qgetenv("APPEARANCE_LAYOUT") == "narrow") { auto font = app.font(); font.setPixelSize(24); app.setFont(font); }
    DesktopTranslations translations;
    if (!translations.install(locale)) return 2;
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");
    QQuickStyle::setFallbackStyle("Basic");
    Navigation test;
    return QTest::qExec(&test, argc, argv);
}

#include "tst_chatappearance_navigation.moc"
