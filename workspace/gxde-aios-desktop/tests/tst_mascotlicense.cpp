#include "AppEnvironment.h"
#include "UiImports.h"
#include <QApplication>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QImage>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQmlComponent>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QTemporaryDir>
#include <QtTest>

namespace {
QByteArray contents(const QString &path)
{
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}

bool writeUrlPack(const QString &root)
{
    const QDir dir(root + "/test-shape");
    if (!QDir().mkpath(dir.path())) return false;
    QImage image(4, 4, QImage::Format_RGB32);
    image.fill(Qt::blue);
    if (!image.save(dir.filePath("square.png"))) return false;
    const QJsonObject asset{{"path", "square.png"}, {"author", "Square author"},
        {"source", "https://example.invalid/square"}, {"license", "Square terms"},
        {"copyright", "Test artist"}, {"changes", "Original test square"},
        {"licenseUrl", "https://example.invalid/square-terms"}};
    const QJsonObject pack{{"version", 2}, {"id", "test.square"}, {"name", "Blue square"},
        {"assets", QJsonObject{{"light", asset}, {"dark", asset}}}};
    QFile file(dir.filePath("mascot.json"));
    const auto bytes = QJsonDocument(pack).toJson();
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size();
}
}

class MascotLicenseTest : public QObject {
    Q_OBJECT
private slots:
    void unreviewedArtworkKeepsDeclaredCredit_data()
    {
        QTest::addColumn<QString>("field");
        QTest::addColumn<QString>("replacement");
        QTest::newRow("other pack id") << QStringLiteral("id") << QStringLiteral("community.sparky");
        QTest::newRow("different attributed author") << QStringLiteral("author") << QStringLiteral("另一位作者（联合设计）");
        QTest::newRow("explicit license version") << QStringLiteral("license") << QStringLiteral("CC BY-SA 4.0（仅此作品）");
        QTest::newRow("different provenance") << QStringLiteral("source") << QStringLiteral("https://example.invalid/another-edition");
        QTest::newRow("unreviewed notice") << QStringLiteral("notice") << QStringLiteral("A different bundled notice.\n");
        QTest::newRow("dark image substituted for light") << QStringLiteral("image") << QString();
    }

    void unreviewedArtworkKeepsDeclaredCredit()
    {
        QFETCH(QString, field);
        QFETCH(QString, replacement);
        const QDir original(qEnvironmentVariable("GXDE_TEST_MASCOT_ROOT", QStringLiteral(GXDE_TEST_MASCOT_ROOT)) + "/spark.sparky");
        auto bytes = contents(original.filePath("mascot.json"));
        auto manifest = QJsonDocument::fromJson(bytes).object();
        auto assets = manifest.value("assets").toObject();
        auto light = assets.value("light").toObject();
        const auto dark = assets.value("dark").toObject();
        if (field == "id") manifest.insert(field, replacement);
        else if (light.contains(field)) {
            light.insert(field, replacement);
            assets.insert("light", light);
            manifest.insert("assets", assets);
        }
        if (field != "image" && field != "notice") bytes = QJsonDocument(manifest).toJson();

        QTemporaryDir sandbox;
        QVERIFY(sandbox.isValid());
        const QDir pack(sandbox.filePath("spark.sparky"));
        QVERIFY(pack.mkpath("art") && pack.mkpath("licenses"));
        const auto lightPath = light.value("path").toString(), darkPath = dark.value("path").toString();
        QVERIFY(QFile::copy(original.filePath(field == "image" ? darkPath : lightPath), pack.filePath(lightPath)));
        QVERIFY(QFile::copy(original.filePath(darkPath), pack.filePath(darkPath)));
        const auto noticePath = light.value("licenseFile").toString();
        if (field == "notice") {
            QFile file(pack.filePath(noticePath));
            QVERIFY(file.open(QIODevice::WriteOnly));
            QCOMPARE(file.write(replacement.toUtf8()), replacement.toUtf8().size());
        } else QVERIFY(QFile::copy(original.filePath(noticePath), pack.filePath(noticePath)));
        QFile file(pack.filePath("mascot.json"));
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(bytes), bytes.size());
        file.close();

        ExtensionHost host(nullptr, nullptr, sandbox.filePath("prefs.ini"));
        host.setMascotDirectory(sandbox.path());
        host.selectMascot(manifest.value("id").toString());
        host.setMascotEnabled(true);
        QVERIFY2(!host.mascotSource().isEmpty(), qPrintable(host.mascotError()));
        QCOMPARE(host.mascotShortCredit(), manifest.value("name").toString() + " · " + light.value("author").toString()
                                           + '\n' + light.value("license").toString());
        QCOMPARE(host.mascotArtwork().value("author").toString(), light.value("author").toString());
        QCOMPARE(host.mascotArtwork().value("license").toString(), light.value("license").toString());
        if (field == "image") {
            host.setDarkTheme(true);
            QCOMPARE(host.mascotShortCredit(), QStringLiteral("星小火 Sparky · Tyson Tan\nCC BY-SA"));
        }
    }

    void currentArtworkNoticeAndFocus()
    {
        const QString packRoot = qEnvironmentVariable("GXDE_TEST_MASCOT_ROOT", QStringLiteral(GXDE_TEST_MASCOT_ROOT));
        const QDir pack(packRoot + "/spark.sparky");
        const auto manifest = QJsonDocument::fromJson(contents(pack.filePath("mascot.json"))).object();
        const auto assets = manifest.value("assets").toObject();
        QVERIFY(!assets.isEmpty());
        auto shell = createShellHost();
        AppEnvironment env(*shell);
        QVERIFY(env.load()); // Main owns the real extension → platform clipboard connection.
        auto &host = env.extensions;
        host.setMascotDirectory(packRoot);
        host.selectMascot(manifest.value("id").toString());
        host.setMascotEnabled(true);

        // Exercise the component contract without depending on the sidebar layout.
        QQmlComponent fixture(&env.qml);
        fixture.setData(R"QML(
import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import Gxde.Desktop
Window {
    id: owner; required property var extensions
    visible: true; width: 530; height: 360
    GX.Button { id: details; objectName: "opener"; text: "Details"; focus: true; onClicked: viewer.open() }
    MascotLicenseDialog { id: viewer; host: owner.extensions; opener: details; transientParent: owner }
})QML", QUrl(QStringLiteral("qrc:/mascot-license-fixture.qml")));
        QVERIFY2(fixture.isReady(), qPrintable(fixture.errorString()));
        std::unique_ptr<QObject> owner(fixture.createWithInitialProperties({{"extensions", QVariant::fromValue(&host)}}));
        QVERIFY2(owner, qPrintable(fixture.errorString()));
        auto *window = qobject_cast<QQuickWindow *>(owner.get());
        auto *dialog = owner->findChild<QQuickWindow *>("mascotLicenseDialog");
        auto *opener = owner->findChild<QQuickItem *>("opener");
        QVERIFY(window && dialog && opener);
        QCOMPARE(dialog->transientParent(), window);
        window->requestActivate();
        QTRY_VERIFY(window->isActive() && opener->hasActiveFocus());
        QTest::keyClick(window, Qt::Key_Space);
        QTRY_VERIFY(dialog->isActive() && dialog->isExposed());
        auto *body = dialog->findChild<QQuickItem *>("mascotLicenseDetails");
        auto *copy = dialog->findChild<QQuickItem *>("mascotLicenseCopy");
        auto *scroll = dialog->findChild<QQuickItem *>("mascotLicenseScroll");
        QVERIFY(body && copy && scroll);
        auto *viewport = scroll->property("contentItem").value<QQuickItem *>();
        QVERIFY(viewport);
        const auto y = [&] { return viewport->property("contentY").toReal(); };
        const auto top = [&] { return viewport->property("originY").toReal(); };
        const auto text = [&] { return body->property("text").toString(); };
        QTRY_VERIFY(body->hasActiveFocus());
        for (const bool dark : {false, true}) {
            host.setDarkTheme(dark);
            const auto art = assets.value(dark ? "dark" : "light").toObject();
            const auto notice = contents(pack.filePath(art.value("licenseFile").toString()));
            QVERIFY(!notice.isEmpty());
            const QString noticeText = QString::fromUtf8(notice);
            QTRY_VERIFY(text().endsWith(noticeText));
            const QString metadata = text().chopped(noticeText.size());
            for (const auto *key : {"author", "copyright", "license", "source", "changes", "path", "licenseFile"})
                QVERIFY2(metadata.contains(art.value(key).toString()), key);
            QCOMPARE(host.mascotShortCredit(), QStringLiteral("星小火 Sparky · Tyson Tan\nCC BY-SA"));
            QTRY_VERIFY(qAbs(y() - top()) <= 1);
            if (copy->hasActiveFocus()) QTest::keyClick(dialog, Qt::Key_Backtab);
            QTRY_VERIFY(body->hasActiveFocus());
            QTest::keyClick(dialog, Qt::Key_PageDown);
            QTRY_VERIFY(y() > top() + 1);
            QTest::keyClick(dialog, Qt::Key_PageUp);
            QTRY_VERIFY(qAbs(y() - top()) <= 1);
            QTest::keyClick(dialog, Qt::Key_End, Qt::ControlModifier);
            QTRY_COMPARE(body->property("cursorPosition").toInt(), int(text().size()));
            QTRY_VERIFY(y() + viewport->height() >= top() + viewport->property("contentHeight").toReal() - 2);
            QTest::keyClick(dialog, Qt::Key_Tab);
            QTRY_VERIFY(copy->hasActiveFocus());
            QApplication::clipboard()->setText("not the bundled notice");
            QTest::keyClick(dialog, Qt::Key_Space);
            QTRY_COMPARE(QApplication::clipboard()->text().toUtf8(), notice);
        }
        QTest::keyClick(dialog, Qt::Key_Escape);
        QTRY_VERIFY(!dialog->isVisible() && window->isActive() && opener->hasActiveFocus());

        QTemporaryDir custom;
        QVERIFY(custom.isValid() && writeUrlPack(custom.path()));
        host.setMascotDirectory(custom.path());
        host.selectMascot(QStringLiteral("test.square"));
        QCOMPARE(host.mascotShortCredit(), QStringLiteral("Blue square · Square author\nSquare terms"));
        QTest::keyClick(window, Qt::Key_Space);
        QTRY_VERIFY(dialog->isActive() && body->hasActiveFocus());
        QVERIFY(text().contains("https://example.invalid/square-terms"));
        QVERIFY(text().contains("Square author"));
        QVERIFY(!text().contains("Tyson Tan"));
        QVERIFY(!copy->isVisible());
        QTest::keyClick(dialog, Qt::Key_Tab);
        QTRY_VERIFY(dialog->activeFocusItem() && dialog->activeFocusItem()->objectName() == "mascotLicenseClose");
        QTest::keyClick(dialog, Qt::Key_Space);
        QTRY_VERIFY(!dialog->isVisible() && window->isActive() && opener->hasActiveFocus());
    }
};

int main(int argc, char **argv)
{
    QTemporaryDir profile;
    if (!profile.isValid()) return 2;
    for (auto *key : {"HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"})
        qputenv(key, profile.path().toUtf8());
    if (qEnvironmentVariableIsEmpty("QT_QPA_PLATFORM")) qputenv("QT_QPA_PLATFORM", "offscreen");
    QApplication app(argc, argv);
    app.setApplicationName("mascot-license-test"); app.setOrganizationName("GXDE-Test");
    QQuickStyle::setStyle("QtQuick.Controls.Gxde"); QQuickStyle::setFallbackStyle("Basic");
    MascotLicenseTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "tst_mascotlicense.moc"
