#include "preferences/ChatWindowBackground.h"
#include "platform/DesktopDataPaths.h"
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QTest>

class WindowBackgroundTest : public QObject {
    Q_OBJECT
private slots:
    void localPictureSurvivesReplacementFailureAndColdToggle() {
        QTemporaryDir profile, inputs;
        QVERIFY(profile.isValid() && inputs.isValid());
        QVERIFY(!DesktopDataPaths::selectRoot(profile.path()));
        const QString source = inputs.filePath("source image.bmp");
        QImage first(3, 2, QImage::Format_RGB32);
        first.fill(Qt::blue);
        first.setPixelColor(0, 1, Qt::yellow);
        QVERIFY(first.save(source));
        QFile original(source);
        QVERIFY(original.open(QIODevice::ReadOnly));
        const QByteArray bytes = original.readAll();
        original.close();
        QString stored;
        {
            ChatWindowBackground app;
            QVERIFY(!app.configured());
            QVERIFY(app.selectImage(QUrl::fromLocalFile(source)).isEmpty());
            QVERIFY(app.enabled());
            QCOMPARE(app.paths().size(), 1);
            stored = app.paths().front() + "-FullWindow.png";
            QVERIFY(QFileInfo(stored).absoluteFilePath().startsWith(profile.path() + '/'));
            QCOMPARE(QImage(stored).convertToFormat(first.format()), first);
            QVERIFY(original.open(QIODevice::ReadOnly));
            QCOMPARE(original.readAll(), bytes);
            original.close();
            QFile bad(inputs.filePath("broken.png"));
            QVERIFY(bad.open(QIODevice::WriteOnly));
            QCOMPARE(bad.write("not an image"), 12);
            bad.close();
            QSignalSpy replaced(&app, &ChatWindowBackground::imageReplaced);
            QVERIFY(!app.selectImage(QUrl::fromLocalFile(bad.fileName())).isEmpty());
            QVERIFY(!app.selectImage(QUrl("https://example.invalid/picture.png")).isEmpty());
            QCOMPARE(replaced.count(), 0);
            QCOMPARE(QImage(stored).convertToFormat(first.format()), first);
            QVERIFY(original.remove());
            QVERIFY(app.setEnabled(false).isEmpty());
            QVERIFY(app.paths().isEmpty());
        }
        {
            ChatWindowBackground cold;
            QVERIFY(cold.configured());
            QVERIFY(!cold.enabled());
            QVERIFY(cold.setEnabled(true).isEmpty());
            QCOMPARE(QImage(stored).convertToFormat(first.format()), first);
        }
        ChatWindowBackground reopened;
        QVERIFY(reopened.enabled());
        QImage second(2, 3, QImage::Format_ARGB32);
        second.fill(Qt::transparent);
        second.setPixelColor(1, 2, Qt::red);
        const QString replacement = inputs.filePath("second.png");
        QVERIFY(second.save(replacement));
        QSignalSpy replaced(&reopened, &ChatWindowBackground::imageReplaced);
        QVERIFY(reopened.selectImage(QUrl::fromLocalFile(replacement)).isEmpty());
        QCOMPARE(replaced.count(), 1);
        QCOMPARE(QImage(stored).convertToFormat(second.format()), second);
    }
};

QTEST_GUILESS_MAIN(WindowBackgroundTest)
#include "tst_chat_window_background.moc"
