#include "platform/DesktopServices.h"
#include "UiImports.h"
#include <QApplication>
#include <QFile>
#include <QFileDialog>
#include <QPointer>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickWindow>
#include <QRegularExpression>
#include <QTemporaryDir>
#include <QTest>
#include <memory>

namespace {
std::unique_ptr<QObject> ownerWindow(QQmlEngine &engine)
{
    QQmlComponent component(&engine);
    component.setData("import QtQuick\nWindow { width: 640; height: 480; visible: true }", QUrl());
    return std::unique_ptr<QObject>(component.create());
}

QFileDialog *savePicker()
{
    for (auto *widget : QApplication::topLevelWidgets()) {
        auto *picker = qobject_cast<QFileDialog *>(widget);
        if (picker && picker->isVisible() && picker->windowTitle() == QStringLiteral("下载另存为")) return picker;
    }
    return nullptr;
}

QWindow *confirmation()
{
    for (auto *window : QGuiApplication::allWindows()) {
        if (window->isVisible() && window->objectName() == QStringLiteral("downloadReplaceDialog")) return window;
    }
    return nullptr;
}

void selectTarget(const QString &path)
{
    QTRY_VERIFY_WITH_TIMEOUT(savePicker(), 1500);
    savePicker()->selectFile(path);
    QVERIFY(QMetaObject::invokeMethod(savePicker(), "accept", Qt::DirectConnection));
    QTRY_VERIFY_WITH_TIMEOUT(confirmation(), 1500);
}

QString existingFile(const QTemporaryDir &directory)
{
    const QString path = directory.filePath(QStringLiteral("existing.txt"));
    QFile file(path);
    if (!file.open(QIODevice::WriteOnly) || file.write("original target\n") != 16) return {};
    return path;
}

QByteArray contents(const QString &path)
{
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray{};
}
}

class DownloadConfirmationTest final : public QObject {
    Q_OBJECT
private slots:
    void initTestCase()
    {
        QApplication::setQuitOnLastWindowClosed(false);
    }

    void init()
    {
        QTest::failOnWarning(QRegularExpression(QStringLiteral(".*(TypeError|Cannot access|Cannot read).*")));
    }

    void defaultReturnCancels_data()
    {
        QTest::addColumn<int>("key");
        QTest::addColumn<int>("modifiers");
        QTest::newRow("Return") << int(Qt::Key_Return) << int(Qt::NoModifier);
        QTest::newRow("KeypadEnter") << int(Qt::Key_Enter) << int(Qt::KeypadModifier);
    }

    void defaultReturnCancels()
    {
        QFETCH(int, key);
        QFETCH(int, modifiers);
        QTemporaryDir directory;
        const auto path = existingFile(directory);
        QVERIFY(!path.isEmpty());
        QQmlEngine engine;
        auto windowObject = ownerWindow(engine);
        auto *window = qobject_cast<QWindow *>(windowObject.get());
        QVERIFY(window);
        QObject owner;
        int calls = 0; QString selected; bool replace = true;
        desktopServices().chooseDownloadTarget(*window, path, &owner, [&](const QString &value, bool allowed) {
            ++calls; selected = value; replace = allowed;
        });
        selectTarget(path);
        QPointer<QWindow> dialog = confirmation();
        QVERIFY(dialog);
        auto *cancel = dialog->findChild<QQuickItem *>(QStringLiteral("download-replace-cancel"));
        QVERIFY(cancel);
        dialog->requestActivate();
        QVERIFY(QTest::qWaitForWindowActive(dialog, 1000));
        QTRY_VERIFY_WITH_TIMEOUT(cancel->hasActiveFocus(), 1000);
        QTest::keyClick(dialog, static_cast<Qt::Key>(key), Qt::KeyboardModifiers::fromInt(modifiers));
        QTRY_COMPARE_WITH_TIMEOUT(calls, 1, 1500);
        QTRY_VERIFY_WITH_TIMEOUT(dialog.isNull(), 1500);
        QCoreApplication::processEvents();
        QCOMPARE(calls, 1);
        QVERIFY(selected.isEmpty());
        QVERIFY(!replace);
        QCOMPARE(contents(path), QByteArray("original target\n"));
    }

    void ownerDestructionDoesNotInvokeItsCallback()
    {
        QTemporaryDir directory;
        const auto path = existingFile(directory);
        QVERIFY(!path.isEmpty());
        QQmlEngine engine;
        auto windowObject = ownerWindow(engine);
        auto *window = qobject_cast<QWindow *>(windowObject.get());
        QVERIFY(window);
        auto owner = std::make_unique<QObject>();
        int calls = 0;
        desktopServices().chooseDownloadTarget(*window, path, owner.get(), [&](const QString &, bool) { ++calls; });
        selectTarget(path);
        QPointer<QWindow> dialog = confirmation();
        QVERIFY(dialog);
        owner.reset();
        QTRY_VERIFY_WITH_TIMEOUT(dialog.isNull(), 1500);
        QCOMPARE(calls, 0);
        QCOMPARE(contents(path), QByteArray("original target\n"));
    }

    void hiddenParentCancelsOnce()
    {
        QTemporaryDir directory;
        const auto path = existingFile(directory);
        QVERIFY(!path.isEmpty());
        QQmlEngine engine;
        auto windowObject = ownerWindow(engine);
        auto *window = qobject_cast<QWindow *>(windowObject.get());
        QVERIFY(window);
        QObject owner;
        int calls = 0; QString selected; bool replace = true;
        desktopServices().chooseDownloadTarget(*window, path, &owner, [&](const QString &value, bool allowed) {
            ++calls; selected = value; replace = allowed;
        });
        selectTarget(path);
        QPointer<QWindow> dialog = confirmation();
        QVERIFY(dialog);
        window->hide();
        QTRY_COMPARE_WITH_TIMEOUT(calls, 1, 1500);
        QTRY_VERIFY_WITH_TIMEOUT(dialog.isNull(), 1500);
        QVERIFY(selected.isEmpty());
        QVERIFY(!replace);
        QCOMPARE(contents(path), QByteArray("original target\n"));
    }

    void destroyedParentCancelsOnce()
    {
        QTemporaryDir directory;
        const auto path = existingFile(directory);
        QVERIFY(!path.isEmpty());
        QQmlEngine engine;
        auto windowObject = ownerWindow(engine);
        auto *window = qobject_cast<QWindow *>(windowObject.get());
        QVERIFY(window);
        QObject owner;
        int calls = 0; QString selected; bool replace = true;
        desktopServices().chooseDownloadTarget(*window, path, &owner, [&](const QString &value, bool allowed) {
            ++calls; selected = value; replace = allowed;
        });
        selectTarget(path);
        QPointer<QWindow> dialog = confirmation();
        QVERIFY(dialog);
        windowObject.reset();
        QTRY_COMPARE_WITH_TIMEOUT(calls, 1, 1500);
        QTRY_VERIFY_WITH_TIMEOUT(dialog.isNull(), 1500);
        QVERIFY(selected.isEmpty());
        QVERIFY(!replace);
        QCOMPARE(contents(path), QByteArray("original target\n"));
    }

    void confirmedCallbackMayDestroyItsOwner()
    {
        QTemporaryDir directory;
        const auto path = existingFile(directory);
        QVERIFY(!path.isEmpty());
        QQmlEngine engine;
        auto windowObject = ownerWindow(engine);
        auto *window = qobject_cast<QWindow *>(windowObject.get());
        QVERIFY(window);
        auto owner = std::make_unique<QObject>();
        int calls = 0; QString selected; bool replace = false;
        desktopServices().chooseDownloadTarget(*window, path, owner.get(), [&](const QString &value, bool allowed) {
            ++calls; selected = value; replace = allowed; owner.reset();
        });
        selectTarget(path);
        QPointer<QWindow> dialog = confirmation();
        QVERIFY(dialog);
        QVERIFY(QMetaObject::invokeMethod(dialog, "accept", Qt::DirectConnection));
        QTRY_COMPARE_WITH_TIMEOUT(calls, 1, 1500);
        QTRY_VERIFY_WITH_TIMEOUT(dialog.isNull(), 1500);
        QCOMPARE(selected, path);
        QVERIFY(replace);
        QVERIFY(!owner);
    }

    void queuedConfirmationIsAbandonedWithOwner()
    {
        QTemporaryDir directory;
        const auto path = existingFile(directory);
        QVERIFY(!path.isEmpty());
        QQmlEngine engine;
        auto windowObject = ownerWindow(engine);
        auto *window = qobject_cast<QWindow *>(windowObject.get());
        QVERIFY(window);
        auto owner = std::make_unique<QObject>();
        int calls = 0;
        desktopServices().chooseDownloadTarget(*window, path, owner.get(), [&](const QString &, bool) { ++calls; });
        selectTarget(path);
        QPointer<QWindow> dialog = confirmation();
        QVERIFY(dialog);
        QVERIFY(QMetaObject::invokeMethod(dialog, "accept", Qt::DirectConnection));
        owner.reset();
        QCoreApplication::processEvents();
        QTRY_VERIFY_WITH_TIMEOUT(dialog.isNull(), 1500);
        QCOMPARE(calls, 0);
        QCOMPARE(contents(path), QByteArray("original target\n"));
    }
};
QTEST_MAIN(DownloadConfirmationTest)
#include "tst_download_confirmation.moc"
