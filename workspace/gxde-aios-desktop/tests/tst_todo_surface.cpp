#include "desk/TodoWindowPlacement.h"
#include "desk/TodoPlacementGeometry_p.h"

#include <QSignalSpy>
#include <QSurfaceFormat>
#include <QTest>
#include <QWindow>

class TodoSurfaceTest : public QObject {
    Q_OBJECT
private slots:
    void signedCoordinatesAndVisibleEdges()
    {
        using namespace TodoPlacementGeometry;
        // Only the reserved inset is scaled; the negative output origin stays global.
        const QRect work = xcbWorkArea({-1550, 115, 890, 520}, {-1600, 40}, 2.0);
        QCOMPARE(work, QRect(-1575, 78, 890, 519));
        const QMargins margins(3, 20, 5, 4);
        const auto space = work.marginsRemoved(margins);
        const QSize size(320, 150);
        const auto bottomRight = space.bottomRight() - QPoint(size.width() - 1, size.height() - 1);
        const QRect visible(bottomRight, size);
        const auto fit = [&](QRect rect) {
            return fitClient(rect, work, margins, {100, 62}, {1000, 1000}, 1.75);
        };
        QCOMPARE(fit(visible), visible); // flush at both edges; do not nudge a visible window
        const auto oneAxis = fit(visible.translated(2000, 0));
        QVERIFY(work.contains(oneAxis.marginsAdded(margins)));
        QCOMPARE(oneAxis.y(), visible.y());
        QCOMPARE(oneAxis.size(), size);
        const auto oldOutput = fit({1600, -400, size.width(), size.height()});
        QVERIFY(work.contains(oldOutput.marginsAdded(margins)));
        QCOMPARE(oldOutput.top(), space.top());
    }

    void remapPreservesUserPositionAndAcceptsLaterMoves()
    {
        QWindow todo;
        todo.setFlags(Qt::Window | Qt::FramelessWindowHint);
        todo.resize(320, 136);
        TodoWindowPlacement placement;
        QSignalSpy settled(&placement, &TodoWindowPlacement::geometrySettled);
        placement.restore(&todo, {});
        todo.show();
        QVERIFY(QTest::qWaitForWindowExposed(&todo));
        QTRY_VERIFY(!settled.isEmpty());
        const QRect initial = todo.geometry();
        QCOMPARE(settled.takeLast().first().toRect(), initial);

        const QPoint moved(145, 120);
        todo.setPosition(moved);
        placement.saveBeforeHide();
        QCOMPARE(settled.last().first().toRect().topLeft(), moved);
        todo.hide();
        // Simulate the platform resetting the native origin while unmapped.
        todo.setGeometry(0, 0, 320, 180);
        settled.clear();
        todo.show();
        const QRect expected(moved, QSize(320, 180));
        QCOMPARE(todo.geometry(), expected);
        QVERIFY(QTest::qWaitForWindowExposed(&todo));
        QTRY_VERIFY(!settled.isEmpty());
        QCOMPARE(todo.geometry(), expected);
        for (const auto &event : settled) QCOMPARE(event.first().toRect(), expected);

        settled.clear();
        todo.setPosition(260, 190);
        QTRY_VERIFY(!settled.isEmpty());
        QCOMPARE(settled.last().first().toRect().topLeft(), QPoint(260, 190));
    }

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
