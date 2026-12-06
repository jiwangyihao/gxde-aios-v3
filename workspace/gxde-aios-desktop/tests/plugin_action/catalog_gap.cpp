#include "UiImports.h"
#include "extensions/ExtensionHost.h"
#include "net/DshTransport.h"
#include <QApplication>
#include <QFile>
#include <QJsonDocument>
#include <QProcess>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QTemporaryDir>
#include <QtTest>

namespace {
const QString package = QStringLiteral("gxde-plugin-workspace");
const QString viewPath = QStringLiteral("/dsh-go/v1/views/gxde-plugin-workspace/session-pin");
const QString catalogPath = QStringLiteral("/dsh-go/v1/contributions");
const QString invokePath = QStringLiteral("/dsh-go/v1/invoke");

QJsonObject object(const QString &path)
{
    QFile f(path);
    return f.open(QIODevice::ReadOnly) ? QJsonDocument::fromJson(f.readAll()).object() : QJsonObject{};
}

int count(const QString &journal, const QString &phase, const QString &path, int after = 0)
{
    QFile f(journal);
    if (!f.open(QIODevice::ReadOnly)) return 0;
    int result = 0;
    while (!f.atEnd()) {
        const auto row = QJsonDocument::fromJson(f.readLine()).object();
        if (row.value("phase") == phase && row.value("path") == path && row.value("sequence").toInt() > after) ++result;
    }
    return result;
}

QQuickItem *visibleItem(QQuickItem *root, const QString &name)
{
    if (!root || !root->isVisible()) return nullptr;
    if (root->objectName() == name) return root;
    for (auto *child : root->childItems())
        if (auto *hit = visibleItem(child, name)) return hit;
    return nullptr;
}

QPoint center(QQuickItem *item)
{
    return item->mapToScene(item->boundingRect().center()).toPoint();
}
}

class CatalogGapTest : public QObject {
    Q_OBJECT
private slots:
    void retiredWhileCatalogIsPending()
    {
        QTemporaryDir profile;
        QVERIFY(profile.isValid());
        const auto state = profile.filePath("host"), evidence = profile.filePath("observations");
        const auto journal = evidence + "/events.jsonl";
        const auto runtime = qEnvironmentVariable("GXDE_CATALOG_TEST_RUNTIME");
        QProcess owner;
        owner.setWorkingDirectory(profile.path());
        owner.start(runtime + "/node_modules/node/bin/node", {qEnvironmentVariable("GXDE_CATALOG_TEST_HOST"), runtime, state, evidence});
        QVERIFY(owner.waitForStarted());
        const auto cleanup = qScopeGuard([&] {
            if (owner.state() == QProcess::NotRunning) return;
            owner.write("quit\n");
            if (!owner.waitForFinished(5000)) { owner.kill(); owner.waitForFinished(); }
        });
        const auto command = [&](const QByteArray &name) {
            const QString file = evidence + '/' + QString::fromLatin1(name) + ".json";
            owner.write(name + '\n');
            if (!QTest::qWaitFor([&] { return QFile::exists(file) || owner.state() == QProcess::NotRunning; }, 8000))
                return QJsonObject{};
            return object(file);
        };
        const auto readyFile = state + "/ready.json";
        QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(readyFile) || owner.state() == QProcess::NotRunning, 30000);
        const auto ready = object(readyFile);
        QVERIFY2(!ready.isEmpty(), owner.readAllStandardError().constData());
        const QString sid = ready.value("sessionId").toString();
        QVERIFY(!sid.isEmpty());
        DshTransport transport;
        ExtensionHost host(&transport, nullptr, profile.filePath("preferences.ini"));
        transport.login(QUrl(ready.value("launchUrl").toString()));
        const auto offersPin = [&] {
            for (const auto &row : host.plugins()) {
                const auto plugin = row.toMap();
                if (plugin.value("pkg") != package || plugin.value("state") != "ok") continue;
                for (const auto &entry : plugin.value("contributes").toMap().value("panels").toList())
                    if (entry.toMap().value("id") == "session-pin" && entry.toMap().value("ready").toBool()) return true;
            }
            return false;
        };
        QTRY_VERIFY_WITH_TIMEOUT(offersPin(), 6000);
        host.setPluginEnabled(package, true);
        QQmlEngine engine;
        QQmlComponent component(&engine);
        component.setData(R"QML(
import QtQuick
import Gxde.Desktop
Window {
    id: shell; visible: true; width: 800; height: 600
    required property var extensions
    required property string sid
    ExtensionSlot { width: parent.width; slotName: "sidebar"; host: shell.extensions; sessionId: shell.sid }
    KitPanel { objectName: "actualKitPanel"; transientParent: shell; host: shell.extensions; selectedSessionId: shell.sid }
})QML", QUrl("qrc:/catalog-gap-test.qml"));
        QVERIFY2(component.isReady(), qPrintable(component.errorString()));
        std::unique_ptr<QObject> parent(component.createWithInitialProperties({{"extensions", QVariant::fromValue(&host)}, {"sid",sid}}));
        QVERIFY2(parent, qPrintable(component.errorString()));
        auto *shell = qobject_cast<QQuickWindow *>(parent.get());
        auto *panel = parent->findChild<QQuickWindow *>("actualKitPanel");
        QVERIFY(shell && panel);
        const auto opener = [&] { return visibleItem(shell->contentItem(), "extension-sidebar-session-pin"); };
        const auto pin = [&] { return visibleItem(panel->contentItem(), "kit-action-pin-session"); };
        const auto reload = [&] { return visibleItem(panel->contentItem(), "reloadExtensionPanel"); };
        QTRY_VERIFY(shell->isExposed() && opener() && opener()->isEnabled());
        const auto openerPoint = center(opener());
        QTest::mouseClick(shell, Qt::LeftButton, Qt::NoModifier, openerPoint);
        QTRY_VERIFY(panel->isExposed() && pin() && pin()->isEnabled() && reload());
        const auto pinPoint = center(pin());
        QTest::mousePress(panel, Qt::LeftButton, Qt::NoModifier, pinPoint);
        QVERIFY(pin()->property("pressed").toBool());
        const auto gate = command("hold-catalog");
        QCOMPARE(gate.value("phase").toString(), "hold-catalog");
        const int seq = gate.value("sequence").toInt();
        const auto disabled = command("disable").value("ownerOperation").toObject().value("after").toObject();
        QCOMPARE(disabled.value("workspaceServiceActive"), QJsonValue(false));
        const bool held = QTest::qWaitFor([&] {
            return count(journal, "catalog-held", catalogPath, seq) > 0 || owner.state() == QProcess::NotRunning;
        }, 6000);
        QVERIFY2(held && owner.state() != QProcess::NotRunning,
                 qPrintable(QStringLiteral("catalog requests=%1 responses=%2 aborted=%3; hostRunning=%4 opener=%5 pin=%6")
                     .arg(count(journal, "request", catalogPath, seq)).arg(count(journal, "response", catalogPath, seq))
                     .arg(count(journal, "aborted", catalogPath, seq)).arg(owner.state() != QProcess::NotRunning)
                     .arg(bool(opener())).arg(bool(pin()))));
        QCOMPARE(count(journal, "response", catalogPath, seq), 0);
        QTRY_VERIFY(!pin());
        QTest::mouseRelease(panel, Qt::LeftButton, Qt::NoModifier, pinPoint);
        QVERIFY(reload());
        QVERIFY(!reload()->isEnabled());
        QTest::mouseClick(panel, Qt::LeftButton, Qt::NoModifier, center(reload()));
        QVERIFY(!opener());
        QTest::keyClick(panel, Qt::Key_Escape);
        QTRY_VERIFY(!panel->isVisible());
        QTest::mouseClick(shell, Qt::LeftButton, Qt::NoModifier, openerPoint);
        QVERIFY(!host.panelVisible());
        QCOMPARE(command("release-catalog").value("phase").toString(), "release-catalog");
        QTRY_VERIFY_WITH_TIMEOUT(count(journal, "response", catalogPath, seq) > 0 && !host.busy(), 6000);
        QCOMPARE(count(journal, "request", viewPath, seq), 0);
        QCOMPARE(count(journal, "request", invokePath, seq), 0);
        const auto enabled = command("enable").value("ownerOperation").toObject().value("after").toObject();
        QCOMPARE(enabled.value("workspaceServiceActive"), QJsonValue(true));
        host.refresh();
        QTRY_VERIFY_WITH_TIMEOUT(offersPin() && !host.busy(), 6000);
        host.setPluginEnabled(package, true);
        QTRY_VERIFY(opener() && opener()->isEnabled());
        QTest::mouseClick(shell, Qt::LeftButton, Qt::NoModifier, center(opener()));
        QTRY_VERIFY(panel->isExposed() && pin() && pin()->isEnabled());
        QTest::mouseClick(panel, Qt::LeftButton, Qt::NoModifier, center(pin()));
        QTRY_VERIFY_WITH_TIMEOUT(visibleItem(panel->contentItem(), "kit-action-unpin-session"), 6000);
        const auto after = command("after");
        QCOMPARE(after.value("selectedPinned"), QJsonValue(true));
        QCOMPARE(after.value("controlPinned"), QJsonValue(false));
        QCOMPARE(count(journal, "request", invokePath, seq), 1);
        QCOMPARE(after.value("counters").toObject().value("successfulActionResponses").toInt(), 1);
        qInfo("Held catalog: old entry and pin removed, reload disabled, 0 view reads / 0 invokes; fresh click: 1 accepted pin, control unchanged.");
        owner.write("quit\n");
        QVERIFY(owner.waitForFinished(10000));
        QCOMPARE(owner.exitStatus(), QProcess::NormalExit);
        QCOMPARE(owner.exitCode(), 0);
    }
};

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");
    QQuickStyle::setFallbackStyle("Basic");
    CatalogGapTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "catalog_gap.moc"
