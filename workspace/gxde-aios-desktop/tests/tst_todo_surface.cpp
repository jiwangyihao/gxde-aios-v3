#include "desk/TodoWindowPlacement.h"

#include <QSignalSpy>
#include <QSurfaceFormat>
#include <QTest>
#include <QWindow>

class TodoSurfaceTest : public QObject {
    Q_OBJECT
private slots:
    void reservesAlphaOnlyForTheUnmappedTodo()
    {
        const auto processDefault = QSurfaceFormat::defaultFormat();
        QSurfaceFormat original = processDefault;
        original.setAlphaBufferSize(0);
        original.setDepthBufferSize(16);
        QWindow todo, peer;
        todo.setFormat(original);
        peer.setFormat(original);
        TodoWindowPlacement placement;
        QSignalSpy material(&placement, &TodoWindowPlacement::backdropActiveChanged);
        placement.restore(&todo, {});
        QVERIFY(!todo.handle());
        auto expected = original;
        expected.setAlphaBufferSize(8);
        QCOMPARE(todo.requestedFormat(), expected);
        QVERIFY(!placement.backdropActive());
        QVERIFY(!placement.startMove());
        QCOMPARE(material.count(), 0);
        QVERIFY(!peer.handle());
        QCOMPARE(peer.requestedFormat(), original);
        QCOMPARE(QSurfaceFormat::defaultFormat(), processDefault);
    }
};

QTEST_MAIN(TodoSurfaceTest)
#include "tst_todo_surface.moc"
