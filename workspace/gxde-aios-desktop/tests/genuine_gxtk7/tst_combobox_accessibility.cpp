#include <QAccessible>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QtTest>
#include <memory>

namespace {
QQuickItem *rowAt(QObject *popup, int index)
{
    auto *list = popup->property("contentItem").value<QQuickItem *>();
    QQuickItem *row = nullptr;
    if (list)
        QMetaObject::invokeMethod(list, "itemAtIndex", Q_RETURN_ARG(QQuickItem *, row), Q_ARG(int, index));
    return row;
}

void checkRows(QObject *popup, const QStringList &labels, int selected, const char *stage)
{
    QJsonArray observed;
    for (int i = 0; i < labels.size(); ++i) {
        QTRY_VERIFY(rowAt(popup, i));
        auto *row = rowAt(popup, i);
        auto *item = QAccessible::queryAccessibleInterface(row);
        QVERIFY(item);
        auto *label = row->property("contentItem").value<QQuickItem *>();
        QVERIFY(label);
        QCOMPARE(label->property("text").toString(), labels[i]);
        const auto name = item->text(QAccessible::Name);
        const auto state = item->state();
        observed.append(QJsonObject{{"index", i}, {"name", name}, {"role", int(item->role())},
            {"selectable", bool(state.selectable)}, {"selected", bool(state.selected)},
            {"disabled", bool(state.disabled)}});
        QCOMPARE(item->role(), QAccessible::ListItem);
        QCOMPARE(name, labels[i]);
        QCOMPARE(bool(state.disabled), !row->isEnabled());
        QCOMPARE(bool(state.selectable), row->isEnabled());
        QCOMPARE(bool(state.selected), i == selected);
    }
    qInfo().noquote() << stage << QJsonDocument(observed).toJson(QJsonDocument::Compact);
}
}

class ComboBoxAccessibility : public QObject {
    Q_OBJECT
private slots:
    void initTestCase()
    {
        QAccessible::setActive(true);
        QQuickStyle::setStyle(QStringLiteral("QtQuick.Controls.Gxde"));
    }

    void committedSelection_data()
    {
        QTest::addColumn<bool>("useRoles");
        QTest::addColumn<QStringList>("labels");
        QTest::newRow("string-list") << false << QStringList{"All", "Incomplete", "Completed"};
        QTest::newRow("named-role") << true << QStringList{"全部", "未完成", "已完成"};
    }

    void committedSelection()
    {
        QFETCH(bool, useRoles);
        QFETCH(QStringList, labels);
        QQmlEngine engine;
        QQmlComponent component(&engine);
        component.setData(R"(
import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
Window {
    id: testWindow
    required property bool useRoles
    width: 360; height: 300; visible: true
    ListModel { id: roles
        ListElement { caption: "全部"; code: "all" }
        ListElement { caption: "未完成"; code: "open" }
        ListElement { caption: "已完成"; code: "done" }
    }
    GX.ComboBox {
        objectName: "box"; x: 16; y: 16; width: 200; focus: true
        model: testWindow.useRoles ? roles : ["All", "Incomplete", "Completed"]
        textRole: testWindow.useRoles ? "caption" : ""
    }
})", QUrl(QStringLiteral("qrc:/option-accessibility.qml")));
        std::unique_ptr<QObject> root(component.createWithInitialProperties({{"useRoles", useRoles}}));
        QVERIFY2(root, qPrintable(component.errorString()));
        auto *window = qobject_cast<QQuickWindow *>(root.get());
        auto *box = root->findChild<QQuickItem *>("box");
        QVERIFY(window && box && QTest::qWaitForWindowExposed(window));
        auto *popup = box->property("popup").value<QObject *>();
        QVERIFY(popup);
        const auto open = [&] {
            box->forceActiveFocus();
            QTest::keyClick(window, Qt::Key_Space);
            QTRY_VERIFY(popup->property("opened").toBool());
        };
        open();
        checkRows(popup, labels, 0, "opened");
        QTest::keyClick(window, Qt::Key_Down);
        QTRY_COMPARE(box->property("highlightedIndex").toInt(), 1);
        QCOMPARE(box->property("currentIndex").toInt(), 0);
        checkRows(popup, labels, 0, "highlight-only");
        QTest::keyClick(window, Qt::Key_Return);
        QTRY_VERIFY(!popup->property("visible").toBool());
        QCOMPARE(box->property("currentIndex").toInt(), 1);
        open();
        checkRows(popup, labels, 1, "keyboard-commit");
        const auto click = [](QQuickItem *row) {
            QTest::mouseClick(row->window(), Qt::LeftButton, Qt::NoModifier,
                              row->mapToScene(row->boundingRect().center()).toPoint());
        };
        click(rowAt(popup, 2));
        QTRY_COMPARE(box->property("currentIndex").toInt(), 2);
        QTRY_VERIFY(!popup->property("visible").toBool());
        open();
        checkRows(popup, labels, 2, "mouse-commit");
        auto *disabled = rowAt(popup, 1);
        disabled->setEnabled(false);
        checkRows(popup, labels, 2, "disabled-option");
        click(disabled);
        QCOMPARE(box->property("currentIndex").toInt(), 2);
        if (popup->property("visible").toBool())
            QTest::keyClick(window, Qt::Key_Escape);
        QTRY_VERIFY(!popup->property("visible").toBool());
        box->setProperty("currentIndex", 0);
        open();
        checkRows(popup, labels, 0, "cleared");
    }
};

QTEST_MAIN(ComboBoxAccessibility)
#include "tst_combobox_accessibility.moc"
