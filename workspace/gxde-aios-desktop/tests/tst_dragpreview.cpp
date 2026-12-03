#include "desk/DeskDragSource.h"
#include "PortalServiceFixture.h"
#include <QDir>
#include <QDrag>
#include <QFile>
#include <QGuiApplication>
#include <QImage>
#include <QPalette>
#include <QPixmap>
#include <QQuickWindow>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>

namespace {
// Observe the production handle at its real dragStarted boundary; no drop target,
// clipboard, external window or screen capture is involved in this client-side test.
void capture(PortalTestStore &store, const QString &id, QPixmap &pixmap) {
    QVERIFY(store.prepareAndWait(id));
    QQuickWindow window;
    window.resize(200, 100);
    DeskDragSource handle(window.contentItem());
    handle.setSize(window.size());
    handle.setStore(&store);
    handle.setItemId(id);
    bool observed = false, released = false;
    const QPoint end(120, 45);
    QObject::connect(&handle, &DeskDragSource::dragStarted, &window, [&] {
        QTimer::singleShot(0, &window, [&] {
            QTest::keyClick(&window, Qt::Key_Escape);
            QTest::mouseRelease(&window, Qt::LeftButton, Qt::NoModifier, end);
            released = true;
        });
        const auto drags = window.findChildren<QDrag *>(QString(), Qt::FindDirectChildrenOnly);
        QCOMPARE(drags.size(), 1);
        QCOMPARE(drags.first()->source(), &window);
        pixmap = drags.first()->pixmap();
        if (!pixmap.isNull())
            QCOMPARE(pixmap.devicePixelRatio(), qMin<qreal>(window.devicePixelRatio(), 4));
        observed = true;
    });
    window.show();
    QVERIFY(QTest::qWaitForWindowExposed(&window));
    QTest::mousePress(&window, Qt::LeftButton, Qt::NoModifier, QPoint(32, 45));
    QTest::mouseMove(&window, end);
    QTRY_VERIFY_WITH_TIMEOUT(observed && released, 2500);
}

// Count distinct lines of text ink, not the tinted card or its outline. Normalized
// crops let us compare glyphs when different lines give the preview a different width.
QList<QImage> inkLines(const QPixmap &pixmap) {
    const QImage image = pixmap.toImage().convertToFormat(QImage::Format_ARGB32);
    const int gap = qCeil(2 * pixmap.devicePixelRatio());
    QList<QImage> lines;
    QRect band;
    for (int y = 0; y < image.height(); ++y) {
        const auto *row = reinterpret_cast<const QRgb *>(image.constScanLine(y));
        int left = image.width(), right = -1;
        for (int x = 0; x < image.width(); ++x) {
            if (qAlpha(row[x]) >= 200 && qGray(row[x]) < 96) {
                left = qMin(left, x); right = x;
            }
        }
        if (right < left) continue;
        if (!band.isEmpty() && y > band.bottom() + gap + 1) {
            lines.append(image.copy(band));
            band = {};
        }
        band |= QRect(left, y, right - left + 1, 1);
    }
    if (!band.isEmpty()) lines.append(image.copy(band));
    return lines;
}

void saveSample(const QPixmap &pixmap, const QString &name) {
    const auto directory = qEnvironmentVariable("GXDE_CAPTURE_DIR");
    if (directory.isEmpty()) return;
    QVERIFY(QDir().mkpath(directory));
    QVERIFY(pixmap.save(QDir(directory).filePath(name + QStringLiteral(".png"))));
}
}

class DragPreviewTest final : public QObject {
    Q_OBJECT
private slots:
    void initTestCase() {
        auto font = QGuiApplication::font();
        font.setPixelSize(18);
        QGuiApplication::setFont(font);
        auto palette = QGuiApplication::palette();
        palette.setColor(QPalette::Base, Qt::white);
        palette.setColor(QPalette::Text, Qt::black);
        palette.setColor(QPalette::Mid, Qt::lightGray);
        QGuiApplication::setPalette(palette);
    }

    void selectedBodyChangesButCommonLinesStayIntact() {
        QTemporaryDir dir; QVERIFY(dir.isValid());
        PortalTestStore store(dir.path());
        const auto first = QStringLiteral("  Field   notes\n山茶  GARDEN\n尾行\tΩ cafe\u0301  \n");
        const auto second = QStringLiteral("  Field   notes\n星火  HARBOR\n尾行\tΩ cafe\u0301  \n");
        const auto ids = store.stageAndWait({QVariantMap{{"text", first}}, QVariantMap{{"text", second}}});
        QCOMPARE(ids.size(), 2);
        QPixmap a, b;
        capture(store, ids[0], a);
        capture(store, ids[1], b);
        const auto aLines = inkLines(a), bLines = inkLines(b);
        QCOMPARE(aLines.size(), 3); QCOMPARE(bLines.size(), 3);
        QCOMPARE(aLines[0], bLines[0]);
        QVERIFY(aLines[1] != bLines[1]);
        QCOMPARE(aLines[2], bLines[2]);
        saveSample(a, QStringLiteral("garden")); saveSample(b, QStringLiteral("harbor"));
        // Separate preflight on our own fixture, not a MIME read during a native hover.
        const auto offer = store.beginDrag(ids[1]);
        QVERIFY(offer.mime);
        QCOMPARE(offer.mime->data("text/plain"), second.toUtf8());
    }

    void longTextBoundsOnlyTheIcon() {
        QTemporaryDir dir; QVERIFY(dir.isValid());
        PortalTestStore store(dir.path());
        // A surrogate pair straddles the bounded-prefix boundary; suffixes are payload only.
        const auto prefix = QString(511, u'W') + QStringLiteral("\U0001d11e");
        const auto longText = prefix + QString(20000, u'界') + QStringLiteral("\r\n  完整结尾  ");
        const auto other = prefix + QStringLiteral("完全不同的结尾");
        const auto ids = store.stageAndWait({QVariantMap{{"text", longText}}, QVariantMap{{"text", other}}});
        QCOMPARE(ids.size(), 2);
        QPixmap a, b;
        capture(store, ids[0], a); capture(store, ids[1], b);
        QVERIFY(!a.isNull());
        const auto logical = a.deviceIndependentSize();
        QVERIFY(logical.width() <= 320 && logical.height() <= 220);
        QCOMPARE(a.toImage(), b.toImage());
        const auto bands = inkLines(a);
        QVERIFY(bands.size() >= 2 && bands.size() <= 4);
        QVERIFY(bands.last().width() < bands.first().width()); // visible continuation on the last line
        const auto offer = store.beginDrag(ids[0]);
        QVERIFY(offer.mime);
        QCOMPARE(offer.mime->data("text/plain"), longText.toUtf8());
    }

    void filePathIsNotTextPreviewContent() {
        QTemporaryDir dir; QVERIFY(dir.isValid());
        QFile file(dir.filePath(QStringLiteral("local-only.txt")));
        QVERIFY(file.open(QIODevice::WriteOnly)); QCOMPARE(file.write("file body"), 9); file.close();
        PortalTestStore store(dir.filePath(QStringLiteral("desk")));
        const auto ids = store.stageAndWait({QVariantMap{{"url", QUrl::fromLocalFile(file.fileName())}}});
        QCOMPARE(ids.size(), 1);
        QPixmap icon;
        capture(store, ids.first(), icon);
        QVERIFY(icon.isNull());
        const auto offer = store.beginDrag(ids.first());
        QVERIFY(offer.mime); QVERIFY(offer.previewText.isEmpty());
        QVERIFY(offer.mime->hasUrls());
    }
};
QTEST_MAIN(DragPreviewTest)
#include "tst_dragpreview.moc"
