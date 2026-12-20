#include "UiImports.h"
#include <QtTest>

#include "desk/DeskStore.h"
#include "PortalServiceFixture.h"
#include "desk/FactoryFile.h"
#include "desk/LinkDownload.h"
#include "desk/PortalPopupGate.h"
#include "extensions/ExtensionHost.h"
#include "input/AttachmentDrop.h"
#include "input/LocalPreviewImage.h"

#include <QAccessible>
#include <QAbstractEventDispatcher>
#include <QApplication>
#include <QBuffer>
#include <QClipboard>
#include <QColor>
#include <QCryptographicHash>
#include <QDir>
#include <QDragEnterEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFile>
#include <QFileInfo>
#include <QHash>
#include <QHostAddress>
#include <QImage>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJSValue>
#include <QMimeData>
#include <QNetworkProxy>
#include <QSemaphore>
#include <QSettings>
#include <QSignalSpy>
#include <QStandardPaths>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTimer>
#include <QGuiApplication>
#include <QPointer>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QQuickItem>
#include <QQuickWindow>

#include <future>
#include <memory>

namespace {
QByteArray originalImage()
{
    QImage image(3, 2, QImage::Format_ARGB32);
    image.fill(QColor(15, 110, 205, 73));
    image.setPixelColor(1, 1, QColor(240, 5, 77, 190));
    image.setText(QStringLiteral("Description"), QStringLiteral("原始图片元数据，不应重新编码"));
    QByteArray bytes;
    QBuffer buffer(&bytes);
    buffer.open(QIODevice::WriteOnly);
    image.save(&buffer, "PNG");
    return bytes;
}

QByteArray readFile(const QString &path)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly))
        return {};
    return file.readAll();
}

template<typename Predicate>
bool waitForDownloadEvent(Predicate ready)
{
    if (ready())
        return true;
    QEventLoop loop;
    QTimer deadline;
    deadline.setSingleShot(true);
    QObject::connect(&deadline, &QTimer::timeout, &loop, &QEventLoop::quit);
    QObject::connect(QAbstractEventDispatcher::instance(), &QAbstractEventDispatcher::aboutToBlock,
                     &loop, [&] { if (ready()) loop.quit(); });
    deadline.start(5000); // A failure deadline, not a timing condition for success.
    loop.exec();
    return ready();
}

QStringList downloadTemporaryFiles(const QString &destination)
{
    const QFileInfo target(destination);
    const QDir directory(target.absolutePath());
    QStringList paths;
    for (const QFileInfo &entry : directory.entryInfoList(QDir::Files | QDir::Hidden | QDir::NoDotAndDotDot)) {
        if (entry.absoluteFilePath() != destination)
            paths.append(entry.absoluteFilePath());
    }
#ifdef Q_OS_LINUX
    // Qt can use unnamed temporary files. Observe their real bytes/descriptors,
    // without finding private transfer objects or materializing their file names.
    const QDir descriptors(QStringLiteral("/proc/self/fd"));
    for (const QString &name : descriptors.entryList(QDir::AllEntries | QDir::NoDotAndDotDot)) {
        const QString path = descriptors.filePath(name);
        const QString linked = QFileInfo(path).symLinkTarget();
        if (linked.startsWith(directory.absolutePath() + u'/') && linked != destination)
            paths.append(path);
    }
#endif
    return paths;
}

QVariantMap textAttachment(const QString &text)
{
    return {{QStringLiteral("text"), text}, {QStringLiteral("mime"), QStringLiteral("text/plain")}};
}

QVariantMap imageAttachment(const QByteArray &bytes)
{
    return {{QStringLiteral("name"), QStringLiteral("原图.png")},
            {QStringLiteral("mime"), QStringLiteral("image/png")}, {QStringLiteral("data"), bytes}};
}

QQuickItem *findVisualItem(QQuickItem *root, const QString &name)
{
    if (root->objectName() == name)
        return root;
    const auto children = root->childItems();
    for (QQuickItem *child : children) {
        if (QQuickItem *found = findVisualItem(child, name))
            return found;
    }
    return nullptr;
}
}

// Reproduces the native overlay's retained no-focus configuration using Qt windows,
// while keeping the real Portal, controls, storage and extension host under test.
class PortalBackendFixture : public QObject
{
    Q_OBJECT
    Q_PROPERTY(bool available READ available CONSTANT)
    Q_PROPERTY(bool manualPortalAboveUnconfirmed MEMBER manualPortalAboveUnconfirmed NOTIFY manualPortalAboveChanged)
    Q_PROPERTY(QVariantList windows READ windows CONSTANT)
    Q_PROPERTY(QString status READ status CONSTANT)
    Q_PROPERTY(bool fullscreen READ fullscreen CONSTANT)
    Q_PROPERTY(bool gridRequiresDrag READ gridRequiresDrag CONSTANT)
    Q_PROPERTY(bool nativeGridActive READ nativeGridActive CONSTANT)
    Q_PROPERTY(bool gridActive READ gridActive CONSTANT)
    Q_PROPERTY(bool gridBusy READ gridBusy CONSTANT)
    Q_PROPERTY(QString gridStatus READ gridStatus CONSTANT)
    Q_PROPERTY(QString nativeGridFeedback MEMBER nativeGridFeedback NOTIFY nativeGridActiveChanged)

public:
    explicit PortalBackendFixture(bool supported) : m_supported(supported) {}
    ~PortalBackendFixture() override { releasePortal(); }
    bool available() const { return m_supported; }
    bool fullscreen() const { return false; }
    bool gridRequiresDrag() const { return true; }
    bool nativeGridActive() const { return false; }
    bool gridActive() const { return false; }
    bool gridBusy() const { return false; }
    QString gridStatus() const { return {}; }
    QVariantList windows() const { return {}; }
    QString status() const { return m_supported ? QStringLiteral("测试浮层可用") : QStringLiteral("测试浮层不可用"); }
    Q_INVOKABLE void refreshWindows() {}
    Q_INVOKABLE bool beginWindowGrid(QWindow *) { return false; }
    Q_INVOKABLE bool selectGridWindow(const QString &, const QString &) { return false; }
    Q_INVOKABLE bool cancelWindowGrid() { return true; }
    bool dragStillActive = true;
    bool manualPortalAboveUnconfirmed = false;
    QString nativeGridFeedback;
    Q_INVOKABLE void activateManual(QWindow *window) { window->requestActivate(); }
    Q_INVOKABLE bool dragPopupStillActive() const { return dragStillActive; }
    Q_INVOKABLE bool showPortal(QWindow *window)
    {
        if (!m_supported)
            return false;
        if (!m_window) {
            m_window = window;
            m_savedFlags = window->flags();
            // QOffscreenWindow::setVisible activates every type except ToolTip, even a no-focus Tool.
            // Model W5's nonactivating overlay contract without restoring/staging focus in the test.
            window->setFlags(Qt::ToolTip | Qt::FramelessWindowHint | Qt::WindowDoesNotAcceptFocus);
        }
        window->show();
        return true;
    }
    Q_INVOKABLE void hidePortal(bool = false)
    {
        if (m_window)
            m_window->hide();
    }
    Q_INVOKABLE void releasePortal()
    {
        if (m_window) {
            m_window->hide();
            m_window->setFlags(m_savedFlags);
            m_window = nullptr;
        }
    }

signals:
    void dragEntered();
    void dragEnded();
    void manualPortalAboveChanged();
    void nativeGridActiveChanged();

private:
    bool m_supported;
    QPointer<QWindow> m_window;
    Qt::WindowFlags m_savedFlags;
};

// Only the native presentation boundary is substituted; admission and timing
// belong to the production PortalWindow and PortalPopupGate.
class PortalWindowFixture : public QObject
{
public:
    explicit PortalWindowFixture(const QString &directory)
        : store(directory + "/desk"), extensions(nullptr, nullptr, directory + "/extensions.ini"),
          backend(true)
    {
        clock.start();
        QQmlComponent component(&engine);
        component.loadFromModule("Gxde.Desktop", "PortalWindow");
        if (component.isReady()) {
            root.reset(component.createWithInitialProperties({
                {QStringLiteral("store"), QVariant::fromValue(&store)},
                {QStringLiteral("platform"), QVariant::fromValue(&backend)},
                {QStringLiteral("preferredManualSize"), QSize(940, 720)},
                {QStringLiteral("extensions"), QVariant::fromValue(&extensions)}}));
        }
        error = component.errorString();
        window = qobject_cast<QQuickWindow *>(root.get());
        if (!window)
            return;
        gate = qobject_cast<PortalPopupGate *>(window->property("autoPopup").value<QObject *>());
        if (!gate)
            error = QStringLiteral("PortalWindow must expose its production autoPopup gate");
        connect(window, &QWindow::visibleChanged, this, [this](bool visible) {
            if (visible)
                shownAt.append(clock.nsecsElapsed());
            else
                m_exposed = false;
        });
        window->installEventFilter(this);
    }

    bool valid() const { return window && gate; }
    QElapsedTimer clock;
    QList<qint64> shownAt, mappedAt;
    PortalTestStore store;
    ExtensionHost extensions;
    PortalBackendFixture backend;
    QQmlEngine engine;
    std::unique_ptr<QObject> root;
    QQuickWindow *window = nullptr;
    PortalPopupGate *gate = nullptr;
    QString error;

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (watched == window && event->type() == QEvent::Expose) {
            const bool exposed = window->isExposed();
            if (exposed && !m_exposed)
                mappedAt.append(clock.nsecsElapsed());
            m_exposed = exposed;
        }
        return false;
    }

private:
    bool m_exposed = false;
};

constexpr qint64 popupMinimumNs = 80 * 1000 * 1000;
// Negative cases leave ample event-loop time for an incorrectly retained 80 ms timer.
constexpr int cancelledPopupObservationMs = 160;

class DeskTest : public QObject
{
    Q_OBJECT

private slots:
    void initTestCase();
    void init();
    void narrowAskButtonReadsAndActivates();
    void inactiveAudioActionRegainsFocusAfterEscape();
    void portalOpeningPreservesKeyboardFocus_data();
    void portalOpeningPreservesKeyboardFocus();
    void portalHeldDragWaitsForMinimum();
    void portalReleaseBeforeDelayStaysHidden();
    void portalReleaseBeforeEndSignalStaysHidden();
    void portalCancelledTimerCannotReopenNextDrag();
    void portalNonemptyDragStaysHidden_data();
    void portalNonemptyDragStaysHidden();
    void portalPreferenceIsRereadForNewDrags();
    void portalDisablingCancelsPendingPopup();
    void portalManualVisibilitySupersedesPendingPopup_data();
    void portalManualVisibilitySupersedesPendingPopup();
    void portalDisablingPreservesRetainedPanel_data();
    void portalDisablingPreservesRetainedPanel();
    void multitypePersistenceKeepsOriginals();
    void duplicateMovesPreserveIdentityAndPin();
    void w1FileOriginalSurvivesSourceRemoval();
    void reusedImagePathKeepsBothOriginals();
    void imageCopySeparatesSourceAndOriginal();
    void imageSourceSurvivesQueuedRefreshOnlyForSameItem();
    void unavailableOriginalKeepsRecord_data();
    void unavailableOriginalKeepsRecord();
    void invalidAndOversizedImagesKeepState();
    void portalPreviewPreservesSelection();
    void nativeGridOutcomeInQuietPanel();
    void portalRemovalFeedback_data();
    void portalRemovalFeedback();
    void nativeDropsOverExistingList_data();
    void nativeDropsOverExistingList();
    void selectionSupersedesDrop_data();
    void selectionSupersedesDrop();
    void invalidBatchAndFailedWritesDoNotLoseState();
    void unreadableManifestIsNotOverwritten();
    void dragCompletion_data();
    void dragCompletion();
    void expiredDragCannotConsumeAnotherAttempt();
    void renewedItemSurvivesDragCompletion();
    void internalReorderDoesNotConsume();
    void deliveredOriginalRemainsReadable();
    void missingFilesRemainVisibleAndPinned();
    void factoryDraftsAreLosslessAndAtomic();
    void todoDraftsAreLosslessAndAtomic();
    void localActionsPreserveSource();
    void linkClipboardKeepsOriginalSpelling();
    void wrappedAddressIsReadOnly();
    void linkDownloadCancellationIsolatesRestart_data();
    void linkDownloadCancellationIsolatesRestart();
    void emptyBinaryOriginalRoundTrips();
    void unknownFactoryActionsStayLocal_data();
    void unknownFactoryActionsStayLocal();
    void originalExportIsVerifiedAndExclusive();
    void windowStatePersistsWithoutTodoRows();
    void capacityNeverEvictsExistingContent();
};

void DeskTest::initTestCase()
{
    QCoreApplication::setOrganizationName(QStringLiteral("GXDE-Test"));
    QCoreApplication::setApplicationName(QStringLiteral("desk"));
}

void DeskTest::init()
{
    QSettings settings;
    settings.clear();
    settings.sync();
    QCOMPARE(settings.status(), QSettings::NoError);
}

void DeskTest::narrowAskButtonReadsAndActivates()
{
    QTemporaryDir directory;
    PortalWindowFixture panel(directory.path());
    QVERIFY2(panel.valid(), qPrintable(panel.error));
    const QString original = QStringLiteral("窄窗里选择的原文");
    const QString title = QStringLiteral("问问小埃同学");
    panel.window->setProperty("preferredManualSize", QSize(368, 850));
    QVERIFY(QMetaObject::invokeMethod(panel.window, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(panel.window));
    const QStringList ids = panel.store.stageAndWait({textAttachment(original)});
    QCOMPARE(ids.size(), 1);
    QTRY_COMPARE(panel.window->width(), 368);
    auto *button = panel.window->findChild<QQuickItem *>(QStringLiteral("deskAskTile"));
    QVERIFY(button);
    auto *label = button->findChild<QQuickItem *>(QStringLiteral("deskActionTitle"));
    QVERIFY(label);
    QTRY_VERIFY(label->isVisible() && label->property("contentWidth").toReal() > 0);
    QCOMPARE(label->property("text").toString().remove(u'\n'), title);
    QVERIFY(!label->property("truncated").toBool());
    QVERIFY(label->property("contentWidth").toReal() <= label->width() + 1);
    QVERIFY(label->property("contentHeight").toReal() <= label->height() + 1);
    const QRectF inkBox = label->mapRectToItem(button, label->boundingRect());
    QVERIFY(button->boundingRect().adjusted(-1, -1, 1, 1).contains(inkBox));
    const QRectF buttonBox = button->mapRectToScene(button->boundingRect());
    QVERIFY(buttonBox.left() >= 0 && buttonBox.right() <= panel.window->width() + 1);
    auto *accessible = QAccessible::queryAccessibleInterface(button);
    QVERIFY(accessible);
    QCOMPARE(accessible->role(), QAccessible::Button);
    QCOMPARE(accessible->text(QAccessible::Name), title);
    QCOMPARE(accessible->text(QAccessible::Description), QStringLiteral("选中暂存内容后点击，或将文件、图片或文本拖到此处，准备聊天草稿。"));
    for (auto *child : button->findChildren<QQuickItem *>()) {
        if (child != label && child->isVisible() && child->property("contentWidth").isValid())
            QVERIFY(child->property("text").toString().isEmpty());
    }
    QSignalSpy drafts(&panel.store, &DeskStore::askRequested);
    button->forceActiveFocus(Qt::TabFocusReason);
    QTRY_VERIFY(button->hasActiveFocus());
    QTest::keyClick(panel.window, Qt::Key_A, Qt::ControlModifier);
    QTRY_COMPARE(panel.window->property("currentId").toString(), ids.first());
    QTest::keyClick(panel.window, Qt::Key_Space);
    QTRY_COMPARE(drafts.size(), 1);
    QCOMPARE(drafts.first().first().toString(), original);
    QCOMPARE(panel.store.items().size(), 1);
}

void DeskTest::inactiveAudioActionRegainsFocusAfterEscape()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    QFile wav(directory.filePath(QStringLiteral("sample.wav")));
    const auto pcm = QByteArray::fromHex("524946462500000057415645666d74201000000001000100401f0000401f000001000800646174610100000080");
    QVERIFY(wav.open(QIODevice::WriteOnly));
    QCOMPARE(wav.write(pcm), pcm.size());
    wav.close();

    PortalWindowFixture panel(directory.path());
    QVERIFY2(panel.valid(), qPrintable(panel.error));
    QVERIFY(QMetaObject::invokeMethod(panel.window, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(panel.window));
    const auto ids = panel.store.stageAndWait({QVariantMap{{QStringLiteral("url"), QUrl::fromLocalFile(wav.fileName())}}});
    QCOMPARE(ids.size(), 1);
    QVERIFY(QMetaObject::invokeMethod(panel.window, "selectOnly", Q_ARG(QVariant, ids.first())));
    auto *button = panel.window->findChild<QQuickItem *>(QStringLiteral("deskReadAudioProperties"));
    auto *dialog = panel.window->findChild<QQuickWindow *>(QStringLiteral("deskAudioDetails"));
    QVERIFY(button && dialog);
    QTRY_VERIFY(button->isVisible() && button->isEnabled());
    const auto items = panel.store.items();

    QQuickWindow foreground;
    foreground.resize(280, 100);
    foreground.show();
    foreground.requestActivate();
    QTRY_COMPARE(QGuiApplication::focusWindow(), &foreground);
    QVERIFY(!button->hasActiveFocus());
    auto *accessible = QAccessible::queryAccessibleInterface(button);
    QVERIFY(accessible && accessible->actionInterface());
    const auto press = QAccessibleActionInterface::pressAction();
    QVERIFY(accessible->actionInterface()->actionNames().contains(press));
    accessible->actionInterface()->doAction(press);
    QTRY_COMPARE(QGuiApplication::focusWindow(), dialog);
    QCOMPARE(dialog->transientParent(), panel.window);
    QTRY_VERIFY(button->isEnabled());
    QTest::keyClick(dialog, Qt::Key_Escape);
    QTRY_VERIFY(!dialog->isVisible());
    QTRY_COMPARE(QGuiApplication::focusWindow(), panel.window);
    QTRY_COMPARE(panel.window->activeFocusItem(), button);
    QCOMPARE(panel.window->property("currentId").toString(), ids.first());
    QCOMPARE(panel.store.items(), items);
}

void DeskTest::portalOpeningPreservesKeyboardFocus_data()
{
    QTest::addColumn<bool>("supported");
    QTest::newRow("native-overlay") << true;
    QTest::newRow("unsupported-overlay") << false;
}

void DeskTest::portalOpeningPreservesKeyboardFocus()
{
    QFETCH(bool, supported);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalTestStore store(directory.filePath(QStringLiteral("desk")));
    ExtensionHost extensions(nullptr, nullptr, directory.filePath(QStringLiteral("extensions.ini")));
    PortalBackendFixture backend(supported);
    backend.manualPortalAboveUnconfirmed = true;
    QQmlEngine engine;
    const QString portalPath = QStringLiteral(":/qt/qml/Gxde/Desktop/PortalWindow.qml");
    QVERIFY(QFile::exists(portalPath));
    QQmlComponent component(&engine, QUrl(QStringLiteral("qrc") + portalPath));
    QVERIFY2(component.isReady(), qPrintable(component.errorString()));
    std::unique_ptr<QObject> root(component.createWithInitialProperties({
        {QStringLiteral("store"), QVariant::fromValue(&store)},
        {QStringLiteral("platform"), QVariant::fromValue(&backend)},
        {QStringLiteral("preferredManualSize"), QSize(368, 184)},
        {QStringLiteral("extensions"), QVariant::fromValue(&extensions)}}));
    QVERIFY2(root, qPrintable(component.errorString()));
    auto *portal = qobject_cast<QQuickWindow *>(root.get());
    QVERIFY(portal);
    auto *warning = portal->findChild<QQuickItem *>(QStringLiteral("deskManualAboveWarning"));
    QVERIFY(warning);

    QQuickWindow foreground;
    foreground.resize(320, 100);
    QQmlComponent inputComponent(&engine);
    inputComponent.setData("import QtQuick\nTextInput { width: 300; height: 60 }", QUrl());
    std::unique_ptr<QObject> inputObject(inputComponent.create());
    QVERIFY2(inputObject, qPrintable(inputComponent.errorString()));
    auto *foregroundInput = qobject_cast<QQuickItem *>(inputObject.get());
    QVERIFY(foregroundInput);
    foregroundInput->setParentItem(foreground.contentItem());
    foreground.show();
    foreground.requestActivate();
    QVERIFY(QTest::qWaitForWindowExposed(&foreground));
    QTRY_COMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(&foreground));
    foregroundInput->forceActiveFocus();
    QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_A);
    QCOMPARE(foregroundInput->property("text").toString(), QStringLiteral("a"));

    emit backend.dragEntered();
    QTRY_COMPARE(portal->isVisible(), supported);
    if (supported) {
        QVERIFY(QTest::qWaitForWindowExposed(portal));
        QVERIFY(portal->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
        QVERIFY(!warning->isVisible());
    }
    QTest::qWait(30);
    QCOMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(&foreground));
    QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_B);
    QCOMPARE(foregroundInput->property("text").toString(), QStringLiteral("ab"));
    emit backend.dragEnded();
    QTRY_VERIFY(!portal->isVisible());
    QCOMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(&foreground));

    QVERIFY(QMetaObject::invokeMethod(portal, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(portal));
    QTRY_COMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(portal));
    QVERIFY(!portal->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
    QTRY_VERIFY(warning->isVisible());
    auto *alert = QAccessible::queryAccessibleInterface(warning);
    QVERIFY(alert);
    QCOMPARE(alert->role(), QAccessible::AlertMessage);
    QCOMPARE(alert->text(QAccessible::Name), warning->property("text").toString());
    QVERIFY(alert->text(QAccessible::Name).contains(QStringLiteral("置顶")));
    QVERIFY(alert->text(QAccessible::Name).contains(QStringLiteral("遮挡")));
    if (supported) {
        auto *ask = portal->findChild<QQuickItem *>(QStringLiteral("deskAskTile"));
        QVERIFY(ask && ask->isVisible());
        QTRY_VERIFY(portal->contentItem()->boundingRect().contains(warning->mapRectToScene(warning->boundingRect())));
        QTRY_VERIFY(ask->mapRectToScene(ask->boundingRect()).bottom()
                    <= warning->mapRectToScene(warning->boundingRect()).top());
    }
    auto *addText = portal->findChild<QQuickItem *>(QStringLiteral("deskAddText"));
    QTRY_VERIFY(addText && addText->isVisible() && addText->isEnabled());
    QTest::mouseClick(portal, Qt::LeftButton, {}, addText->mapToScene(addText->boundingRect().center()).toPoint());
    auto *draftInput = portal->findChild<QQuickItem *>(QStringLiteral("deskNewText"));
    QVERIFY(draftInput);
    QVERIFY(draftInput->window() && draftInput->window()->transientParent() == portal);
    QTRY_VERIFY(draftInput->isVisible() && draftInput->hasActiveFocus());
    QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_K);
    QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_B);
    QCOMPARE(draftInput->property("text").toString(), QStringLiteral("kb"));
    QTest::keyClick(draftInput->window(), Qt::Key_Escape);
    QTRY_VERIFY(!draftInput->window()->isVisible());
    QVERIFY(portal->isVisible());

    // Subsequent global drags cannot steal focus or downgrade the open manual window.
    foreground.requestActivate();
    QTRY_COMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(&foreground));
    foregroundInput->forceActiveFocus();
    QVERIFY(backend.setProperty("manualPortalAboveUnconfirmed", false));
    QTRY_VERIFY(!warning->isVisible());
    QVERIFY(backend.setProperty("manualPortalAboveUnconfirmed", true));
    QTRY_VERIFY(warning->isVisible());
    emit backend.dragEntered();
    QTest::qWait(30);
    QVERIFY(portal->isVisible());
    QVERIFY(!portal->property("automaticOpening").toBool());
    emit backend.dragEnded();
    QVERIFY(portal->isVisible()); // A drag ending elsewhere never dismisses a manual window.
    QVERIFY(!portal->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
    QCOMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(&foreground));
    QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_C);
    QCOMPARE(foregroundInput->property("text").toString(), QStringLiteral("abc"));

    // Closing the manual window and starting another drag reinstates the no-focus role.
    QVERIFY(QMetaObject::invokeMethod(portal, "dismissByUser"));
    QVERIFY(!portal->isVisible());
    emit backend.dragEntered();
    QTRY_COMPARE(portal->isVisible(), supported);
    if (supported) {
        QVERIFY(QTest::qWaitForWindowExposed(portal));
        QVERIFY(portal->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
        QVERIFY(!warning->isVisible());
        auto *pin = portal->findChild<QQuickItem *>(QStringLiteral("portalPanelPinned"));
        QVERIFY(pin && pin->isVisible());
        QTest::mouseClick(portal,Qt::LeftButton,{},pin->mapToScene(pin->boundingRect().center()).toPoint());
        QVERIFY(portal->property("panelPinned").toBool());
        emit backend.dragEnded(); QVERIFY(portal->isVisible());
        QTest::mouseClick(portal,Qt::LeftButton,{},pin->mapToScene(pin->boundingRect().center()).toPoint());
        QVERIFY(!portal->property("panelPinned").toBool());
        QCOMPARE(store.stageAndWait({textAttachment(QStringLiteral("keep staged"))}).size(),1);
        emit backend.dragEnded(); QVERIFY(portal->isVisible());
    }
    QTest::qWait(30);
    QCOMPARE(QGuiApplication::focusWindow(), static_cast<QWindow *>(&foreground));
    QTest::keyClick(QGuiApplication::focusWindow(), Qt::Key_D);
    QCOMPARE(foregroundInput->property("text").toString(), QStringLiteral("abcd"));
    QVERIFY(QMetaObject::invokeMethod(portal, "dismissByUser"));
}

void DeskTest::portalHeldDragWaitsForMinimum()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    QVERIFY(!QSettings().contains(QStringLiteral("portal/enabled")));
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    QVERIFY(QElapsedTimer::isMonotonic());
    QVERIFY(portal.gate->property("enabled").toBool());
    QSignalSpy starts(&portal.backend, &PortalBackendFixture::dragEntered);
    QTimer duplicateStarts;
    connect(&duplicateStarts, &QTimer::timeout, &portal.backend, &PortalBackendFixture::dragEntered);

    const qint64 started = portal.clock.nsecsElapsed();
    emit portal.backend.dragEntered();
    QVERIFY(!portal.window->isVisible());
    duplicateStarts.start(10); // A held gesture may be reported repeatedly; it must not starve admission.
    QTRY_VERIFY(portal.window->isExposed());
    duplicateStarts.stop();
    QVERIFY(starts.size() > 1);
    QCOMPARE(portal.shownAt.size(), 1);
    QCOMPARE(portal.mappedAt.size(), 1);
    QVERIFY(portal.shownAt.first() - started >= popupMinimumNs);
    QVERIFY(portal.mappedAt.first() - started >= popupMinimumNs);
    QVERIFY(portal.window->flags().testFlag(Qt::WindowDoesNotAcceptFocus));
    emit portal.backend.dragEnded();
    QTRY_VERIFY(!portal.window->isVisible() && !portal.window->isExposed());
}

void DeskTest::portalReleaseBeforeDelayStaysHidden()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    emit portal.backend.dragEntered();
    emit portal.backend.dragEnded();
    QTest::qWait(cancelledPopupObservationMs);
    QVERIFY(!portal.window->isVisible());
    QVERIFY(portal.shownAt.isEmpty());
    QVERIFY(portal.mappedAt.isEmpty());
}

void DeskTest::portalReleaseBeforeEndSignalStaysHidden()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    QSignalSpy due(portal.gate, &PortalPopupGate::popupDue);
    emit portal.backend.dragEntered();
    portal.backend.dragStillActive = false; // Physical release precedes delivery of dragEnded.
    QTRY_COMPARE(due.count(), 1);
    QVERIFY(!portal.window->isVisible());
    QVERIFY(portal.shownAt.isEmpty());
    QVERIFY(portal.mappedAt.isEmpty());
    emit portal.backend.dragEnded();
}

void DeskTest::portalCancelledTimerCannotReopenNextDrag()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    emit portal.backend.dragEntered();
    emit portal.backend.dragEnded();
    // Let the old deadline pass without dispatching timers. An uncancelled callback
    // would now see the next held gesture and expose it too early.
    QTest::qSleep(100);
    const qint64 restarted = portal.clock.nsecsElapsed();
    emit portal.backend.dragEntered();
    QTRY_VERIFY(portal.window->isExposed());
    QCOMPARE(portal.shownAt.size(), 1);
    QCOMPARE(portal.mappedAt.size(), 1);
    QVERIFY(portal.shownAt.first() - restarted >= popupMinimumNs);
    QVERIFY(portal.mappedAt.first() - restarted >= popupMinimumNs);
    emit portal.backend.dragEnded();
    QTRY_VERIFY(!portal.window->isVisible());
}

void DeskTest::portalNonemptyDragStaysHidden_data()
{
    QTest::addColumn<bool>("alreadyStaged");
    QTest::newRow("already-nonempty") << true;
    QTest::newRow("pending-becomes-nonempty") << false;
}

void DeskTest::portalNonemptyDragStaysHidden()
{
    QFETCH(bool, alreadyStaged);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    if (!alreadyStaged)
        emit portal.backend.dragEntered();
    const QByteArray original = originalImage();
    const auto ids = portal.store.stageAndWait({imageAttachment(original)});
    QCOMPARE(ids.size(), 1);
    QVERIFY(portal.store.prepareAndWait(ids.first()));
    const auto items = portal.store.items();
    if (alreadyStaged)
        emit portal.backend.dragEntered();
    QTest::qWait(cancelledPopupObservationMs);
    emit portal.backend.dragEnded();
    QVERIFY(!portal.window->isVisible());
    QVERIFY(portal.shownAt.isEmpty());
    QVERIFY(portal.mappedAt.isEmpty());
    QCOMPARE(portal.store.items(), items);
    QCOMPARE(readFile(portal.store.item(ids.first()).value("url").toUrl().toLocalFile()), original);
}

void DeskTest::portalPreferenceIsRereadForNewDrags()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    emit portal.backend.dragEntered(); // Missing preference defaults to enabled.
    QTRY_VERIFY(portal.window->isExposed());
    emit portal.backend.dragEnded();
    QTRY_VERIFY(!portal.window->isVisible());

    QSettings external;
    external.setValue(QStringLiteral("portal/enabled"), false);
    external.sync();
    QCOMPARE(external.status(), QSettings::NoError);
    emit portal.backend.dragEntered();
    QVERIFY(!portal.gate->property("enabled").toBool());
    QTest::qWait(cancelledPopupObservationMs);
    QVERIFY(!portal.window->isVisible());
    QCOMPARE(portal.shownAt.size(), 1);
    external.setValue(QStringLiteral("portal/enabled"), true);
    external.sync();
    QCOMPARE(external.status(), QSettings::NoError);
    emit portal.backend.dragEntered(); // Duplicate notification is not a new gesture.
    QTest::qWait(cancelledPopupObservationMs);
    QVERIFY(!portal.window->isVisible());
    QCOMPARE(portal.shownAt.size(), 1);
    emit portal.backend.dragEnded();

    const qint64 restarted = portal.clock.nsecsElapsed();
    emit portal.backend.dragEntered();
    QVERIFY(portal.gate->property("enabled").toBool());
    QTRY_VERIFY(portal.window->isExposed());
    QCOMPARE(portal.shownAt.size(), 2);
    QVERIFY(portal.shownAt.last() - restarted >= popupMinimumNs);
    emit portal.backend.dragEnded();
    QTRY_VERIFY(!portal.window->isVisible());
}

void DeskTest::portalDisablingCancelsPendingPopup()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    emit portal.backend.dragEntered();
    QVERIFY(portal.gate->setEnabled(false));
    QVERIFY(portal.gate->setEnabled(true));
    emit portal.backend.dragEntered();
    QTest::qWait(cancelledPopupObservationMs);
    QVERIFY(!portal.window->isVisible());
    QVERIFY(portal.shownAt.isEmpty());
    QVERIFY(portal.mappedAt.isEmpty());
    emit portal.backend.dragEnded();
    emit portal.backend.dragEntered();
    QTRY_VERIFY(portal.window->isExposed());
    emit portal.backend.dragEnded();
    QTRY_VERIFY(!portal.window->isVisible());
}

void DeskTest::portalManualVisibilitySupersedesPendingPopup_data()
{
    QTest::addColumn<QString>("action");
    QTest::newRow("manual-open") << QStringLiteral("open");
    QTest::newRow("manual-dismiss") << QStringLiteral("dismiss");
    QTest::newRow("manual-open-then-dismiss") << QStringLiteral("open-dismiss");
}

void DeskTest::portalManualVisibilitySupersedesPendingPopup()
{
    QFETCH(QString, action);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    QVERIFY(portal.backend.setProperty("manualPortalAboveUnconfirmed", true));
    auto *warning = portal.window->findChild<QQuickItem *>(QStringLiteral("deskManualAboveWarning"));
    QVERIFY(warning);
    emit portal.backend.dragEntered();
    if (action != "dismiss") {
        QVERIFY(QMetaObject::invokeMethod(portal.window, "openManual"));
        QTRY_VERIFY(portal.window->isExposed());
        QVERIFY(!portal.window->property("automaticOpening").toBool());
    }
    if (action != "open")
        QVERIFY(QMetaObject::invokeMethod(portal.window, "dismissByUser"));
    QTest::qWait(cancelledPopupObservationMs);
    QCOMPARE(portal.window->isVisible(), action == "open");
    QCOMPARE(warning->isVisible(), action == "open");
    QCOMPARE(portal.shownAt.size(), action == "dismiss" ? 0 : 1);
    QCOMPARE(portal.mappedAt.size(), action == "dismiss" ? 0 : 1);
    emit portal.backend.dragEnded();
    QCOMPARE(portal.window->isVisible(), action == "open");
}

void DeskTest::portalDisablingPreservesRetainedPanel_data()
{
    QTest::addColumn<QString>("retention");
    QTest::newRow("manual") << QStringLiteral("manual");
    QTest::newRow("staged-original") << QStringLiteral("staged");
    QTest::newRow("panel-pin") << QStringLiteral("pin");
}

void DeskTest::portalDisablingPreservesRetainedPanel()
{
    QFETCH(QString, retention);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    QVERIFY(portal.window->setProperty("hideOnFullscreen", true));
    if (retention == "manual")
        QVERIFY(QMetaObject::invokeMethod(portal.window, "openManual"));
    emit portal.backend.dragEntered();
    QTRY_VERIFY(portal.window->isExposed());
    QByteArray original;
    QUrl savedOriginal;
    if (retention == "staged") {
        original = originalImage();
        const auto ids = portal.store.stageAndWait({imageAttachment(original)});
        QCOMPARE(ids.size(), 1);
        QVERIFY(portal.store.pinAndWait(ids.first(), true));
        QVERIFY(portal.store.prepareAndWait(ids.first()));
        savedOriginal = portal.store.item(ids.first()).value("url").toUrl();
    } else if (retention == "pin") {
        auto *pin = portal.window->findChild<QQuickItem *>(QStringLiteral("portalPanelPinned"));
        QVERIFY(pin && pin->isVisible() && pin->isEnabled());
        QTest::mouseClick(portal.window, Qt::LeftButton, {}, pin->mapToScene(pin->boundingRect().center()).toPoint());
        QVERIFY(portal.window->property("panelPinned").toBool());
    }
    const auto items = portal.store.items();
    const auto flags = portal.window->flags();
    QVERIFY(portal.gate->setEnabled(false));
    emit portal.backend.dragEnded();
    emit portal.backend.dragEntered();
    emit portal.backend.dragEnded();
    QTest::qWait(cancelledPopupObservationMs);
    QVERIFY(portal.window->isVisible() && portal.window->isExposed());
    QCOMPARE(portal.shownAt.size(), 1);
    QCOMPARE(portal.mappedAt.size(), 1);
    QCOMPARE(portal.window->flags(), flags);
    QCOMPARE(portal.window->property("panelPinned").toBool(), retention == "pin");
    QVERIFY(portal.window->property("hideOnFullscreen").toBool());
    QCOMPARE(portal.store.items(), items);
    if (!savedOriginal.isEmpty())
        QCOMPARE(readFile(savedOriginal.toLocalFile()), original);
}

void DeskTest::multitypePersistenceKeepsOriginals()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QString storage = directory.filePath(QStringLiteral("state"));
    const QString filePath = directory.filePath(QStringLiteral("原文件.txt"));
    const QByteArray fileBytes("original file\r\n\0tail", 20);
    QFile file(filePath);
    QVERIFY(file.open(QIODevice::WriteOnly));
    QCOMPARE(file.write(fileBytes), fileBytes.size());
    file.close();
    const QByteArray image = originalImage();
    QVERIFY(!image.isEmpty());
    const QString text = QStringLiteral("  原文保留空白\r\n第二行\t  ");
    QStringList ids;
    QUrl cachedImage;
    {
        PortalTestStore store(storage);
        ids = store.stageAndWait({imageAttachment(image),
                                    QVariantMap{{QStringLiteral("url"), QUrl::fromLocalFile(filePath)}},
                                    textAttachment(text)});
        QCOMPARE(ids.size(), 3);
        QVERIFY(store.pinAndWait(ids.at(0), true));
        QVERIFY(store.moveAndWait(ids.at(1), 0));
        QVERIFY(store.prepareAndWait(ids.at(0)));
        cachedImage = store.item(ids.at(0)).value(QStringLiteral("url")).toUrl();
        QCOMPARE(readFile(cachedImage.toLocalFile()), image);
    }
    PortalTestStore restored(storage);
    QVERIFY(restored.error().isEmpty());
    QVERIFY(restored.prepareAndWait(ids.at(0)));
    QVERIFY(restored.prepareAndWait(ids.at(1)));
    cachedImage = restored.item(ids.at(0)).value(QStringLiteral("url")).toUrl();
    QCOMPARE(restored.items().size(), 3);
    QCOMPARE(restored.items().at(0).toMap().value(QStringLiteral("id")).toString(), ids.at(1));
    QVERIFY(restored.item(ids.at(0)).value(QStringLiteral("pinned")).toBool());
    QCOMPARE(restored.item(ids.at(2)).value(QStringLiteral("text")).toString(), text);
    QCOMPARE(restored.item(ids.at(1)).value(QStringLiteral("url")).toUrl(), QUrl::fromLocalFile(filePath));
    QCOMPARE(readFile(filePath), fileBytes);
    QCOMPARE(readFile(cachedImage.toLocalFile()), image);

    QSignalSpy drafts(&restored, &DeskStore::askRequested);
    QVERIFY(restored.askItems(ids));
    QCOMPARE(drafts.size(), 1);
    QCOMPARE(drafts.at(0).at(0).toString(), text);
    const QVariantList attachments = drafts.at(0).at(1).toList();
    QCOMPARE(attachments.size(), 2);
    const QVariantMap raw = attachments.at(0).toMap();
    QCOMPARE(readFile(raw.value(QStringLiteral("url")).toUrl().toLocalFile()), image);
    QVERIFY(!raw.contains(QStringLiteral("data")));
    QVERIFY(!raw.contains(QStringLiteral("text")));
    const QVariantMap reference = attachments.at(1).toMap();
    QCOMPARE(reference.value(QStringLiteral("url")).toUrl(), QUrl::fromLocalFile(filePath));
    QVERIFY(!reference.contains(QStringLiteral("data")));
    QCOMPARE(restored.items().size(), 3); // Draft preparation is not accepted drag-out.
}

void DeskTest::duplicateMovesPreserveIdentityAndPin()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const auto firstIds = store.stageAndWait({textAttachment(QStringLiteral("原文"))});
    QCOMPARE(firstIds.size(), 1);
    const QString first = firstIds.first();
    QVERIFY(store.pinAndWait(first, true));
    const auto secondIds = store.stageAndWait({textAttachment(QStringLiteral("另一段"))});
    QCOMPARE(secondIds.size(), 1);
    const QString second = secondIds.first();
    QCOMPARE(store.items().at(0).toMap().value(QStringLiteral("id")).toString(), second);
    QCOMPARE(store.stageAndWait({textAttachment(QStringLiteral("原文")), textAttachment(QStringLiteral("原文"))}), QStringList{first});
    QCOMPARE(store.items().size(), 2);
    QCOMPARE(store.items().at(0).toMap().value(QStringLiteral("id")).toString(), first);
    QVERIFY(store.item(first).value(QStringLiteral("pinned")).toBool());
    const auto whitespaceIds = store.stageAndWait({textAttachment(QStringLiteral(" 原文 "))});
    QCOMPARE(whitespaceIds.size(), 1);
    const QString differentWhitespace = whitespaceIds.first();
    QVERIFY(differentWhitespace != first);

    const QByteArray bytes = originalImage();
    const auto imageIds = store.stageAndWait({imageAttachment(bytes)});
    QCOMPARE(imageIds.size(), 1);
    const QString image = imageIds.first();
    QVERIFY(store.pinAndWait(image, true));
    QVariantMap renamed = imageAttachment(bytes);
    renamed.insert(QStringLiteral("name"), QStringLiteral("改名.png"));
    QCOMPARE(store.stageAndWait({renamed}), QStringList{image});
    QVERIFY(store.prepareAndWait(image));
    const QUrl cached = store.item(image).value(QStringLiteral("url")).toUrl();
    QCOMPARE(store.stageAndWait({QVariantMap{{QStringLiteral("url"), cached}}}), QStringList{image});
    QVERIFY(store.item(image).value(QStringLiteral("pinned")).toBool());
    QCOMPARE(store.item(image).value(QStringLiteral("name")).toString(), QStringLiteral("原图.png"));
    QCOMPARE(store.items().size(), 4);

    QVERIFY(QFile::remove(cached.toLocalFile()));
    QVERIFY(!store.item(image).value(QStringLiteral("available")).toBool());
    QCOMPARE(store.stageAndWait({imageAttachment(bytes)}), QStringList{image});
    QVERIFY(store.prepareAndWait(image));
    QCOMPARE(readFile(store.item(image).value(QStringLiteral("url")).toUrl().toLocalFile()), bytes);
    QVERIFY(store.item(image).value(QStringLiteral("pinned")).toBool());

    const QString source = directory.filePath(QStringLiteral("source.png"));
    QFile file(source);
    QVERIFY(file.open(QIODevice::WriteOnly));
    QCOMPARE(file.write(bytes), bytes.size());
    file.close();
    const QUrl sourceUrl = QUrl::fromLocalFile(source);
    QCOMPARE(store.stageAndWait({QVariantMap{{QStringLiteral("url"), sourceUrl}}}), QStringList{image});
    QCOMPARE(store.item(image).value(QStringLiteral("name")).toString(), QStringLiteral("原图.png"));
    QVERIFY(store.prepareAndWait(image));
    QCOMPARE(readFile(store.item(image).value(QStringLiteral("url")).toUrl().toLocalFile()), bytes);
    QVERIFY(store.item(image).value(QStringLiteral("pinned")).toBool());
}

void DeskTest::w1FileOriginalSurvivesSourceRemoval()
{
    const QString fixture = QFINDTESTDATA("../../contracts/attachments/source.png");
    const QString descriptor = QFINDTESTDATA("../../contracts/attachments/input.json");
    const QString textPath = QFINDTESTDATA("../../contracts/attachments/text.txt");
    QVERIFY(!fixture.isEmpty() && !descriptor.isEmpty() && !textPath.isEmpty());
    const QByteArray image = readFile(fixture);
    const QByteArray textBytes = readFile(textPath);
    const QJsonObject input = QJsonDocument::fromJson(readFile(descriptor)).object();
    const QJsonObject expectedImage = input.value(QStringLiteral("image")).toObject();
    const QJsonObject expectedText = input.value(QStringLiteral("text")).toObject();
    QCOMPARE(image.size(), expectedImage.value(QStringLiteral("bytes")).toInt());
    QCOMPARE(textBytes.size(), expectedText.value(QStringLiteral("bytes")).toInt());
    const QString digest = QString::fromLatin1(QCryptographicHash::hash(image, QCryptographicHash::Sha256).toHex());
    QCOMPARE(digest, expectedImage.value(QStringLiteral("sha256")).toString());
    QCOMPARE(QString::fromLatin1(QCryptographicHash::hash(textBytes, QCryptographicHash::Sha256).toHex()),
             expectedText.value(QStringLiteral("sha256")).toString());
    const QImage decoded = QImage::fromData(image);
    QCOMPARE(decoded.size(), QSize(expectedImage.value(QStringLiteral("width")).toInt(),
                                   expectedImage.value(QStringLiteral("height")).toInt()));
    QVERIFY(decoded.hasAlphaChannel());
    QVERIFY(!decoded.textKeys().isEmpty());
    QTemporaryDir directory;
    const QString source = directory.filePath(QStringLiteral("source.png"));
    QVERIFY(QFile::copy(fixture, source));
    const QString storage = directory.filePath(QStringLiteral("desk"));
    const QUrl sourceUrl = QUrl::fromLocalFile(source);
    QStringList ids;
    QUrl cached;
    {
        PortalTestStore store(storage);
        ids = store.stageAndWait({QVariantMap{{QStringLiteral("url"), sourceUrl},
                                                {QStringLiteral("mime"), QStringLiteral("image/jpeg")}},
                                    textAttachment(QString::fromUtf8(textBytes))});
        QCOMPARE(ids.size(), 2);
        QVERIFY(store.prepareAndWait(ids.first()));
        const QVariantMap entry = store.item(ids.first());
        QVERIFY(entry.value(QStringLiteral("owned")).toBool());
        QCOMPARE(entry.value(QStringLiteral("mime")).toString(), QStringLiteral("image/png"));
        QCOMPARE(entry.value(QStringLiteral("name")).toString(), QStringLiteral("source.png"));
        QCOMPARE(entry.value(QStringLiteral("sha256")).toString(), digest);
        cached = entry.value(QStringLiteral("url")).toUrl();
        QVERIFY(cached != sourceUrl);
        QCOMPARE(readFile(store.serviceBlob(digest)), image);
        QCOMPARE(readFile(cached.toLocalFile()), image);
        QVERIFY(store.pinAndWait(ids.first(), true));
    }
    QVERIFY(QFile::remove(source));
    PortalTestStore restored(storage);
    QVERIFY(restored.error().isEmpty());
    QVERIFY(restored.prepareAndWait(ids.first()));
    const QVariantMap entry = restored.item(ids.first());
    QVERIFY(entry.value(QStringLiteral("available")).toBool());
    QVERIFY(entry.value(QStringLiteral("pinned")).toBool());
    QCOMPARE(entry.value(QStringLiteral("storageState")).toString(), QStringLiteral("saved-original"));
    cached = entry.value(QStringLiteral("url")).toUrl();
    QVERIFY(cached != sourceUrl);
    QCOMPARE(restored.previewItem(ids.first()).value(QStringLiteral("url")).toUrl(), cached);
    QCOMPARE(restored.previewItem(ids.last()).value(QStringLiteral("text")).toString().toUtf8(), textBytes);
    QSignalSpy drafts(&restored, &DeskStore::askRequested);
    QVERIFY(restored.askItems(ids));
    QCOMPARE(drafts.size(), 1);
    QCOMPARE(drafts.first().first().toString().toUtf8(), textBytes);
    const QVariantMap handoff = drafts.first().at(1).toList().first().toMap();
    QCOMPARE(handoff.value(QStringLiteral("url")).toUrl(), cached);
    QCOMPARE(handoff.value(QStringLiteral("sha256")).toString(), digest);
    QCOMPARE(handoff.value(QStringLiteral("size")).toLongLong(), image.size());
    QCOMPARE(handoff.value(QStringLiteral("mime")).toString(), QStringLiteral("image/png"));
    QCOMPARE(handoff.value(QStringLiteral("name")).toString(), QStringLiteral("source.png"));
    QVERIFY(!handoff.contains(QStringLiteral("data")));
    QCOMPARE(readFile(cached.toLocalFile()), image);
    auto offer = restored.beginDrag(ids.first());
    const auto &outgoing = offer.mime;
    QVERIFY(outgoing);
    QCOMPARE(outgoing->data(QStringLiteral("image/png")), image);
    QCOMPARE(outgoing->urls(), QList<QUrl>{cached});
    QVERIFY(!restored.dragAndWait(offer.token, DeskStore::DragDelivery::ConfirmedExternal));
    QVERIFY(!restored.cleanAndWait());
    QCOMPARE(restored.items().size(), 2);
}

void DeskTest::reusedImagePathKeepsBothOriginals()
{
    const QString fixture = QFINDTESTDATA("../../contracts/attachments/source.png");
    QVERIFY(!fixture.isEmpty());
    QTemporaryDir directory;
    const QString source = directory.filePath(QStringLiteral("reused.png"));
    QVERIFY(QFile::copy(fixture, source));
    PortalTestStore store(directory.filePath(QStringLiteral("desk")));
    const QVariantMap attachment{{QStringLiteral("url"), QUrl::fromLocalFile(source)}};
    const QStringList firstIds = store.stageAndWait({attachment});
    QCOMPARE(firstIds.size(), 1);
    const QString first = firstIds.first();
    QVERIFY(store.pinAndWait(first, true));
    QVERIFY(store.prepareAndWait(first));
    const QUrl cachedFirst = store.item(first).value(QStringLiteral("url")).toUrl();
    const QByteArray replacement = originalImage();
    QFile changed(source);
    QVERIFY(changed.open(QIODevice::WriteOnly | QIODevice::Truncate));
    QCOMPARE(changed.write(replacement), replacement.size());
    changed.close();
    const QStringList nextIds = store.stageAndWait({attachment});
    QCOMPARE(nextIds.size(), 1);
    QVERIFY(store.prepareAndWait(nextIds.first()));
    QVERIFY(nextIds.first() != first);
    QCOMPARE(store.items().size(), 2);
    QCOMPARE(readFile(cachedFirst.toLocalFile()), readFile(fixture));
    QCOMPARE(readFile(store.item(nextIds.first()).value(QStringLiteral("url")).toUrl().toLocalFile()), replacement);
    QVERIFY(store.item(first).value(QStringLiteral("pinned")).toBool());
    PortalTestStore restored(directory.filePath(QStringLiteral("desk")));
    QCOMPARE(restored.items().size(), 2);
    QVERIFY(restored.prepareAndWait(first));
    QVERIFY(restored.prepareAndWait(nextIds.first()));
    QCOMPARE(readFile(restored.item(first).value(QStringLiteral("url")).toUrl().toLocalFile()), readFile(fixture));
    QCOMPARE(readFile(restored.item(nextIds.first()).value(QStringLiteral("url")).toUrl().toLocalFile()), replacement);
    QVERIFY(restored.item(first).value(QStringLiteral("pinned")).toBool());
}

void DeskTest::imageCopySeparatesSourceAndOriginal()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.filePath(QStringLiteral("desk")));
    const auto bytes = originalImage();
    const auto path = directory.filePath(QStringLiteral("色块 image.png"));
    QFile source(path);
    QVERIFY(source.open(QIODevice::WriteOnly));
    QCOMPARE(source.write(bytes), bytes.size());
    source.close();
    const QVariantMap selected{{"url", QUrl::fromLocalFile(path)}};
    const auto ids = store.stageAndWait({textAttachment(QStringLiteral("另一项")), selected, imageAttachment(bytes)});
    QCOMPARE(ids.size(), 2);
    const auto id = ids.last();
    QVERIFY(store.pinAndWait(id, true));
    QVERIFY(store.refreshAndWait());
    auto *clipboard = QGuiApplication::clipboard();
    QVERIFY(store.runAction(id, QStringLiteral("copy_path")));
    QCOMPARE(clipboard->text(), QFileInfo(path).canonicalFilePath());
    QVERIFY(!readFile(store.serviceManifest()).contains(path.toUtf8()));
    QVERIFY(source.rename(path + QStringLiteral(".moved")));
    clipboard->setText(QStringLiteral("unchanged"));
    QVERIFY(!store.runAction(id, QStringLiteral("copy_path")));
    QCOMPARE(clipboard->text(), QStringLiteral("unchanged"));
    QVERIFY(store.runAction(id, QStringLiteral("copy")));
    const auto *mime = clipboard->mimeData();
    QCOMPARE(mime->urls().size(), 1);
    const auto retained = mime->urls().first().toLocalFile();
    QVERIFY(retained != path && retained.startsWith(QStandardPaths::writableLocation(QStandardPaths::CacheLocation) + u'/'));
    QCOMPARE(QFileInfo(retained).fileName(), QFileInfo(path).fileName());
    QCOMPARE(mime->text(), retained);
    QCOMPARE(readFile(retained), bytes);
    QCOMPARE(mime->data(QStringLiteral("image/png")), bytes);

    QFile replacement(path);
    QVERIFY(replacement.open(QIODevice::WriteOnly));
    QByteArray changed = bytes;
    changed.back() ^= 1;
    QCOMPARE(replacement.write(changed), bytes.size());
    replacement.close();
    QVERIFY(!store.runAction(id, QStringLiteral("copy_path")));
    QCOMPARE(clipboard->text(), retained);
    QVERIFY(store.runAction(id, QStringLiteral("copy")));
    QCOMPARE(clipboard->mimeData()->data(QStringLiteral("image/png")), bytes);

    auto inlineImage = imageAttachment(bytes);
    inlineImage.insert(QStringLiteral("sourceUrl"), QUrl::fromLocalFile(source.fileName()));
    inlineImage.insert(QStringLiteral("name"), source.fileName());
    QCOMPARE(store.stageAndWait({inlineImage}), QStringList{id});
    QVERIFY(store.runAction(id, QStringLiteral("copy_path")));
    QCOMPARE(clipboard->text(), retained);
    QCOMPARE(readFile(clipboard->text()), bytes);
}

void DeskTest::imageSourceSurvivesQueuedRefreshOnlyForSameItem()
{
    QTemporaryDir directory;
    const auto storage = directory.filePath(QStringLiteral("desk"));
    const auto bytes = originalImage();
    QFile source(directory.filePath(QStringLiteral("selected.png")));
    QVERIFY(source.open(QIODevice::WriteOnly));
    QCOMPARE(source.write(bytes), bytes.size());
    source.close();
    const auto path = QFileInfo(source).canonicalFilePath();
    QString id;
    bool pinnedBeforeLoad = false;
    PortalTestStore store(storage);
    connect(&store, &DeskStore::attachmentsStaged, &store, [&](const QStringList &ids) {
        QCOMPARE(ids.size(), 1);
        id = ids.first();
        QVERIFY(store.item(id).value("url").toUrl().isEmpty());
        QVERIFY(store.setPinned(id, true));
        store.refreshAvailability();
    }, Qt::SingleShotConnection);
    connect(&store, &DeskStore::itemsChanged, &store, [&] {
        if (id.isEmpty() || pinnedBeforeLoad) return;
        const auto row = store.item(id);
        pinnedBeforeLoad = row.value("pinned").toBool() && row.value("url").toUrl().isEmpty();
    });
    QVERIFY(store.addAttachments({QVariantMap{{"url", QUrl::fromLocalFile(path)}}}));
    QTRY_VERIFY(pinnedBeforeLoad);
    QVERIFY(store.prepareAndWait(id));
    QVERIFY(store.runAction(id, QStringLiteral("copy_path")));
    auto *clipboard = QGuiApplication::clipboard();
    QCOMPARE(clipboard->text(), path);

    // The next snapshot replaces the row without showing this client the intermediate removal.
    PortalTestStore peer(storage);
    QVERIFY(peer.removeAndWait({id}));
    const auto fresh = peer.stageAndWait({imageAttachment(bytes)});
    QCOMPARE(fresh.size(), 1);
    QVERIFY(fresh.first() != id);
    QVERIFY(store.refreshAndWait());
    QVERIFY(store.prepareAndWait(fresh.first()));
    QVERIFY(store.runAction(fresh.first(), QStringLiteral("copy_path")));
    QCOMPARE(clipboard->text(), store.item(fresh.first()).value("url").toUrl().toLocalFile());
    QVERIFY(clipboard->text() != path);
    QCOMPARE(readFile(clipboard->text()), bytes);
}

void DeskTest::unavailableOriginalKeepsRecord_data()
{
    QTest::addColumn<QString>("damage");
    QTest::newRow("same-size-corruption") << QStringLiteral("corrupt");
    QTest::newRow("deleted-original") << QStringLiteral("missing");
    QTest::newRow("unreadable-original-directory") << QStringLiteral("directory");
}

void DeskTest::unavailableOriginalKeepsRecord()
{
    QFETCH(QString, damage);
    const QString fixture = QFINDTESTDATA("../../contracts/attachments/source.png");
    QVERIFY(!fixture.isEmpty());
    const QByteArray original = readFile(fixture);
    QTemporaryDir directory;
    const QString storage = directory.filePath(QStringLiteral("desk"));
    PortalTestStore store(storage);
    const QVariantMap incoming{{QStringLiteral("url"), QUrl::fromLocalFile(fixture)}};
    const QStringList ids = store.stageAndWait({incoming, textAttachment(QStringLiteral("保留草稿原文"))});
    QCOMPARE(ids.size(), 2);
    const QString id = ids.first();
    QVERIFY(store.prepareAndWait(id));
    const QString cached = store.item(id).value(QStringLiteral("url")).toUrl().toLocalFile();
    const QString stored = store.serviceBlob(store.item(id).value(QStringLiteral("sha256")).toString());
    const QByteArray manifest = readFile(store.serviceManifest());
    QVERIFY(!manifest.isEmpty());
    auto offer = store.beginDrag(id);
    const auto &outgoing = offer.mime;
    QVERIFY(outgoing);
    // Damage both the receiver's disposable view and the authoritative original.
    // Neither an in-flight MIME offer nor a new client may fall back to the source.
    for (const QString &path : {cached, stored}) {
        QVERIFY(QFile::remove(path));
        if (damage == QStringLiteral("corrupt")) {
            QFile file(path);
            QVERIFY(file.open(QIODevice::WriteOnly));
            QByteArray changed = original;
            changed[changed.size() - 1] ^= 1;
            QCOMPARE(file.write(changed), changed.size());
            QVERIFY(file.flush());
            // Make the changed-file fingerprint deterministic within one clock tick.
            QVERIFY(file.setFileTime(QFileInfo(path).lastModified().addSecs(1), QFileDevice::FileModificationTime));
        } else if (damage == QStringLiteral("directory")) {
            QVERIFY(QDir().mkpath(path));
        }
    }
    store.refreshAndWait();
    QTRY_VERIFY(store.portalReady() && !store.portalBusy());
    QVERIFY(!store.prepareAndWait(id));
    QVERIFY(!store.item(id).value(QStringLiteral("available")).toBool());
    QVERIFY(!store.item(id).value(QStringLiteral("availabilityError")).toString().isEmpty());
    QVERIFY(store.item(id).value(QStringLiteral("owned")).toBool());
    QVERIFY(outgoing->data(QStringLiteral("image/png")).isEmpty());
    QSignalSpy drafts(&store, &DeskStore::askRequested);
    QVERIFY(!store.askItems(ids));
    QVERIFY(store.previewItem(id).isEmpty());
    QCOMPARE(drafts.size(), 0);
    QVERIFY(store.createMimeData(id) == nullptr);
    QVERIFY(!store.completeDrag(offer.token, DeskStore::DragDelivery::ConfirmedExternal));
    QVERIFY(!store.cleanAndWait());
    QCOMPARE(store.items().size(), 2);
    QCOMPARE(readFile(store.serviceManifest()), manifest);
    PortalTestStore restored(storage);
    QVERIFY(!restored.item(id).value(QStringLiteral("available")).toBool());
    QVERIFY(!restored.askItems(ids));
    QCOMPARE(restored.items().size(), 2);
    if (damage != QStringLiteral("missing")) {
        QSignalSpy accepted(&restored, &DeskStore::attachmentsStaged);
        QSignalSpy denied(&restored, &DeskStore::attachmentsStageFailed);
        QVERIFY(restored.stageAndWait({incoming}).isEmpty());
        QCOMPARE(accepted.size(), 0);
        QCOMPARE(denied.size(), 1);
        QCOMPARE(readFile(restored.serviceManifest()), manifest);
        restored.refreshAndWait();
        QTRY_VERIFY(restored.portalReady() && !restored.portalBusy());
        QCOMPARE(restored.items().size(), 2);
        // Remove the fault injected above; failed staging must not claim to repair it.
        if (damage == QStringLiteral("directory"))
            QVERIFY(QDir().rmdir(stored));
        else
            QVERIFY(QFile::remove(stored));
    }
    QCOMPARE(restored.stageAndWait({incoming}), QStringList{id});
    QVERIFY(restored.prepareAndWait(id));
    QVERIFY(restored.item(id).value(QStringLiteral("available")).toBool());
    QCOMPARE(readFile(restored.item(id).value(QStringLiteral("url")).toUrl().toLocalFile()), original);
    QCOMPARE(readFile(restored.serviceBlob(restored.item(id).value(QStringLiteral("sha256")).toString())), original);
    QVERIFY(restored.askItems(ids));
}

void DeskTest::invalidAndOversizedImagesKeepState()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.filePath(QStringLiteral("desk")));
    const QStringList ids = store.stageAndWait({textAttachment(QStringLiteral("必须保留"))});
    QCOMPARE(ids.size(), 1);
    const QByteArray manifest = readFile(store.serviceManifest());
    QVERIFY(!manifest.isEmpty());
    QSignalSpy failures(&store, &DeskStore::operationFailed);
    QVERIFY(store.stageAndWait({imageAttachment(QByteArray("not an image"))}).isEmpty());
    const QString fixture = QFINDTESTDATA("../../contracts/attachments/source.png");
    QVERIFY(!fixture.isEmpty());
    const QString source = directory.filePath(QStringLiteral("too-large.png"));
    QVERIFY(QFile::copy(fixture, source));
    QFile file(source);
    QVERIFY(file.open(QIODevice::ReadWrite));
    QVERIFY(file.resize(20 * 1024 * 1024 + 1));
    file.close();
    class LazyImageMime final : public QMimeData {
    public:
        mutable int imageRetrievals = 0;
        QStringList formats() const override {
            QStringList result = QMimeData::formats();
            result.append(QStringLiteral("image/png"));
            result.append(QStringLiteral("application/x-qt-image"));
            return result;
        }
    protected:
        QVariant retrieveData(const QString &format, QMetaType type) const override {
            if (format == QStringLiteral("image/png") || format == QStringLiteral("application/x-qt-image")) {
                ++imageRetrievals;
                return {};
            }
            return QMimeData::retrieveData(format, type);
        }
    } mime;
    mime.setUrls({QUrl::fromLocalFile(source)});
    mime.setText(QStringLiteral("不可只接收这一部分文本"));
    QString dropError;
    QVERIFY(AttachmentDrop::collect(mime, dropError).isEmpty());
    QVERIFY(dropError.contains(QStringLiteral("20 MiB")));
    QCOMPARE(mime.imageRetrievals, 0);
    QVERIFY(store.stageAndWait({QVariantMap{{QStringLiteral("url"), QUrl::fromLocalFile(source)}}}).isEmpty());
    QVERIFY(store.error().contains(QStringLiteral("20 MiB")));
    QCOMPARE(failures.size(), 2);
    QCOMPARE(readFile(store.serviceManifest()), manifest);
    QCOMPARE(store.items().size(), 1);
    QCOMPARE(store.item(ids.first()).value(QStringLiteral("text")).toString(), QStringLiteral("必须保留"));
}

void DeskTest::portalPreviewPreservesSelection()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.filePath(QStringLiteral("desk")));
    const QString fixture = QFINDTESTDATA("../../contracts/attachments/source.png");
    const QString textPath = QFINDTESTDATA("../../contracts/attachments/text.txt");
    QVERIFY(!fixture.isEmpty() && !textPath.isEmpty());
    const QString text = QString::fromUtf8(readFile(textPath));
    const QStringList ids = store.stageAndWait({QVariantMap{{QStringLiteral("url"), QUrl::fromLocalFile(fixture)}},
                                                textAttachment(text)});
    QCOMPARE(ids.size(), 2);
    QVERIFY(store.prepareAndWait(ids.first()));
    ExtensionHost extensions(nullptr, nullptr, directory.filePath(QStringLiteral("extensions.ini")));
    PortalBackendFixture backend(false);
    QQmlEngine engine;
    const QString portalPath = QStringLiteral(":/qt/qml/Gxde/Desktop/PortalWindow.qml");
    QVERIFY(QFile::exists(portalPath));
    QQmlComponent component(&engine, QUrl(QStringLiteral("qrc") + portalPath));
    QVERIFY2(component.isReady(), qPrintable(component.errorString()));
    std::unique_ptr<QObject> root(component.createWithInitialProperties({
        {QStringLiteral("store"), QVariant::fromValue(&store)},
        {QStringLiteral("platform"), QVariant::fromValue(&backend)},
        {QStringLiteral("preferredManualSize"), QSize(940, 720)},
        {QStringLiteral("extensions"), QVariant::fromValue(&extensions)}}));
    QVERIFY2(root, qPrintable(component.errorString()));
    auto *portal = qobject_cast<QQuickWindow *>(root.get());
    QVERIFY(portal);
    QVERIFY(QMetaObject::invokeMethod(portal, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(portal));
    QTRY_VERIFY(store.portalReady() && !store.portalBusy());
    QVERIFY(QMetaObject::invokeMethod(portal, "selectOnly", Q_ARG(QVariant, ids.first())));
    QVERIFY(QMetaObject::invokeMethod(portal, "toggleSelection", Q_ARG(QVariant, ids.last())));
    const auto selection = [portal] {
        return portal->property("selectedIds").value<QJSValue>().toVariant().toStringList();
    };
    QCOMPARE(selection(), ids);
    QSignalSpy drafts(&store, &DeskStore::askRequested);
    QSignalSpy external(&store, &DeskStore::openExternalRequested);
    QSignalSpy localOpen(&store, &DeskStore::localOpenRequested);
    auto *menu = portal->findChild<QObject *>(QStringLiteral("deskItemMenu"));
    QVERIFY(menu);
    for (const QString &id : ids) {
        QQuickItem *button = nullptr;
        QTRY_VERIFY((button = findVisualItem(portal->contentItem(), QStringLiteral("deskPreview_") + id)));
        QTRY_VERIFY(button->isVisible() && button->isEnabled() && button->width() > 0 && button->height() > 0);
        for (int input = 0; input < 3; ++input) {
            button->forceActiveFocus(Qt::TabFocusReason);
            if (input == 0)
                QTest::mouseClick(portal, Qt::RightButton, {}, button->mapToScene(button->boundingRect().center()).toPoint());
            else
                QTest::keyClick(portal, input == 1 ? Qt::Key_Menu : Qt::Key_F10,
                                input == 1 ? Qt::NoModifier : Qt::ShiftModifier);
            QTRY_VERIFY(menu->property("opened").toBool());
            QCOMPARE(menu->property("itemId").toString(), id);
            QCOMPARE(selection(), ids);
            QTest::keyClick(portal, Qt::Key_Escape);
            QTRY_VERIFY(!menu->property("visible").toBool());
        }
        const bool keyboard = id == ids.last();
        if (keyboard) {
            button->forceActiveFocus(Qt::TabFocusReason);
            QTest::keyClick(portal, Qt::Key_Space);
        } else {
            QTest::mouseClick(portal, Qt::LeftButton, {}, button->mapToScene(button->boundingRect().center()).toPoint());
        }
        auto *dialog = portal->findChild<QQuickWindow *>(QStringLiteral("deskPreviewDialog"));
        QVERIFY(dialog);
        QTRY_VERIFY(dialog->isVisible() && dialog->isActive());
        QCOMPARE(dialog->transientParent(), portal);
        QCOMPARE(dialog->modality(), Qt::WindowModal);
        QCOMPARE(selection(), ids);
        if (id == ids.first()) {
            LocalPreviewImage *image = nullptr;
            QTRY_VERIFY((image = qobject_cast<LocalPreviewImage *>(findVisualItem(
                dialog->contentItem(), QStringLiteral("originalPreviewImage")))));
            QTRY_VERIFY(image->ready() && image->isVisible() && image->width() > 0 && image->height() > 0);
            QCOMPARE(image->attachment().value(QStringLiteral("url")).toUrl(), store.item(id).value(QStringLiteral("url")).toUrl());
        } else {
            QQuickItem *body = nullptr;
            QTRY_VERIFY((body = findVisualItem(dialog->contentItem(), QStringLiteral("originalPreviewText"))));
            QTRY_VERIFY(body->isVisible() && body->width() > 0 && body->height() > 0);
            QCOMPARE(body->property("text").toString(), text);
            QCOMPARE(body->property("textFormat").toInt(), int(Qt::PlainText));
            QVERIFY(body->property("readOnly").toBool());
        }
        QQuickItem *close = nullptr;
        QTRY_VERIFY((close = findVisualItem(dialog->contentItem(), QStringLiteral("closeAttachmentPreview"))));
        QTRY_VERIFY(close->isVisible() && close->isEnabled() && close->width() > 0 && close->height() > 0);
        QSignalSpy rejected(dialog, SIGNAL(rejected()));
        QVERIFY(rejected.isValid());
        if (id == ids.first()) {
            QTRY_VERIFY(close->hasActiveFocus());
            QTest::keyClick(dialog, Qt::Key_Escape);
        } else
            QTest::mouseClick(dialog, Qt::LeftButton, {}, close->mapToScene(close->boundingRect().center()).toPoint());
        QTRY_VERIFY(!dialog->isVisible());
        QCOMPARE(rejected.count(), 1);
        QTRY_VERIFY(portal->isActive());
        QTRY_COMPARE(portal->activeFocusItem(), button);
        QTRY_COMPARE(button->property("visualFocus").toBool(), keyboard);
        QCOMPARE(selection(), ids);
        QVERIFY(portal->isVisible());
    }
    QCOMPARE(drafts.size(), 0);
    QCOMPARE(external.size(), 0);
    QCOMPARE(localOpen.size(), 0);
    QCOMPARE(store.items().size(), 2);
    QVERIFY(QMetaObject::invokeMethod(portal, "hidePanel", Q_ARG(QVariant, false), Q_ARG(QVariant, false)));
}

void DeskTest::nativeGridOutcomeInQuietPanel()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture panel(directory.path());
    QVERIFY2(panel.valid(), qPrintable(panel.error));
    QVERIFY(panel.window->setProperty("engineConnected", true));
    QVERIFY(QMetaObject::invokeMethod(panel.window, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(panel.window));
    QTRY_VERIFY(panel.store.portalReady() && !panel.store.portalBusy());
    QVERIFY(panel.store.error().isEmpty());
    QVERIFY(panel.window->property("noticeText").toString().isEmpty());

    auto *label = findVisualItem(panel.window->contentItem(), QStringLiteral("deskNativeGridOutcome"));
    QVERIFY(label && label->parentItem());
    QTRY_VERIFY(!label->parentItem()->isVisible()); // No service/footer text is keeping the layout open.
    const QString refusal = QStringLiteral("目标应用未接收本次拖拽内容。");
    auto outcomeOnScreen = [&] {
        const QRectF box = label->mapRectToScene(label->boundingRect());
        return panel.window->isExposed() && label->isVisible() && !box.isEmpty()
            && panel.window->contentItem()->boundingRect().contains(box)
            && label->property("text").toString() == refusal;
    };
    // Drive only the platform's published outcome. The real Portal owns the label and layout.
    QVERIFY(panel.backend.setProperty("nativeGridFeedback", refusal));
    QTRY_VERIFY(outcomeOnScreen());
    QVERIFY(QMetaObject::invokeMethod(panel.window, "dismissByUser"));
    QTRY_VERIFY(!panel.window->isVisible());
    QVERIFY(QMetaObject::invokeMethod(panel.window, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(panel.window));
    QTRY_VERIFY(panel.store.portalReady() && !panel.store.portalBusy());
    QVERIFY(panel.store.error().isEmpty());
    QVERIFY(panel.window->property("noticeText").toString().isEmpty());
    QTRY_VERIFY(outcomeOnScreen());
    QVERIFY(panel.backend.setProperty("nativeGridFeedback", QString{}));
    QTRY_VERIFY(!label->parentItem()->isVisible());
}

void DeskTest::portalRemovalFeedback_data()
{
    QTest::addColumn<bool>("blocked");
    QTest::addColumn<bool>("refreshInDialog");
    QTest::newRow("cancel-then-confirm") << false << false;
    QTest::newRow("cancel-then-write-fails") << true << false;
    QTest::newRow("refresh-while-confirmation-open") << true << true;
}

void DeskTest::portalRemovalFeedback()
{
    QFETCH(bool, blocked);
    QFETCH(bool, refreshInDialog);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalWindowFixture portal(directory.path());
    QVERIFY2(portal.valid(), qPrintable(portal.error));
    QVERIFY(portal.backend.setProperty("manualPortalAboveUnconfirmed", true));
    const QStringList ids = portal.store.stageAndWait({textAttachment(QStringLiteral("保留原文"))});
    QCOMPARE(ids.size(), 1);
    const QString manifest = portal.store.serviceManifest();
    const QByteArray original = readFile(manifest);
    QVERIFY(!original.isEmpty());
    QVERIFY(QMetaObject::invokeMethod(portal.window, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(portal.window));
    QTRY_VERIFY(portal.store.portalReady() && !portal.store.portalBusy());
    QVERIFY(QMetaObject::invokeMethod(portal.window, "selectOnly", Q_ARG(QVariant, ids.first())));
    auto *dialog = portal.window->findChild<QQuickWindow *>(QStringLiteral("deskRemoveDialog"));
    auto *status = findVisualItem(portal.window->contentItem(), QStringLiteral("deskRetentionStatus"));
    QVERIFY(dialog && status);
    QTest::keyClick(portal.window, Qt::Key_Delete);
    QVERIFY(QTest::qWaitForWindowActive(dialog));
    QTest::keyClick(dialog, Qt::Key_Escape);
    QTRY_VERIFY(!dialog->isVisible());
    const QString cancelled = QStringLiteral("已取消移除。");
    QVERIFY(status->isVisible());
    QCOMPARE(status->property("text").toString(), cancelled);
    QCOMPARE(readFile(manifest), original);
    QVERIFY(!portal.store.item(ids.first()).isEmpty());

    // Another authenticated client commits a pin, so this window's revision becomes stale.
    QByteArray authoritative = original;
    if (blocked) {
        PortalTestStore other(directory.filePath(QStringLiteral("desk")));
        QVERIFY(other.pinAndWait(ids.first(), true));
        authoritative = readFile(manifest);
        QVERIFY(authoritative != original);
    }
    QSignalSpy failed(&portal.store, &DeskStore::operationFailed);
    QTest::keyClick(portal.window, Qt::Key_Delete);
    QVERIFY(QTest::qWaitForWindowActive(dialog));
    if (refreshInDialog) QVERIFY(portal.store.refreshAndWait());
    auto *confirm = findVisualItem(dialog->contentItem(), QStringLiteral("deskConfirmRemove"));
    QVERIFY(confirm && confirm->isVisible() && confirm->isEnabled());
    QTest::mouseClick(dialog, Qt::LeftButton, {}, confirm->mapToScene(confirm->boundingRect().center()).toPoint());
    if (refreshInDialog) {
        QTRY_VERIFY(status->isVisible() && status->property("text").toString().contains(QStringLiteral("重新确认")));
        QCOMPARE(failed.size(), 0);
        QVERIFY(portal.store.portalReady());
        QVERIFY(portal.store.item(ids.first()).value(QStringLiteral("pinned")).toBool());
        QCOMPARE(readFile(manifest), authoritative);
    } else if (blocked) {
        QTRY_COMPARE(failed.size(), 1);
        QVERIFY(!portal.store.portalReady());
        QVERIFY(status->isVisible() && !portal.store.error().isEmpty());
        QCOMPARE(status->property("text").toString(), portal.store.error());
        auto *warning = findVisualItem(portal.window->contentItem(), QStringLiteral("deskManualAboveWarning"));
        QVERIFY(warning && warning->isVisible());
        QTRY_VERIFY(!warning->mapRectToScene(warning->boundingRect()).intersects(
                    status->mapRectToScene(status->boundingRect())));
        QVERIFY(!portal.store.item(ids.first()).isEmpty());
        QCOMPARE(readFile(manifest), authoritative);
        QVERIFY(portal.store.refreshAndWait());
        QVERIFY(portal.store.item(ids.first()).value(QStringLiteral("pinned")).toBool());
    } else {
        QTRY_VERIFY(portal.store.items().isEmpty() && !portal.store.portalBusy());
        QCOMPARE(failed.size(), 0);
        PortalTestStore reopened(directory.filePath(QStringLiteral("desk")));
        QVERIFY(reopened.items().isEmpty() && reopened.error().isEmpty());
        // Check immediately: waiting for the old cancellation timer would hide the regression.
        QVERIFY(!status->isVisible() || status->property("text").toString() != cancelled);
    }
}

void DeskTest::nativeDropsOverExistingList_data()
{
    QTest::addColumn<bool>("fileUrl");
    QTest::addColumn<bool>("encodedImage");
    QTest::newRow("external-encoded-image-and-text") << false << true;
    QTest::newRow("external-file-url-and-text") << true << false;
    QTest::newRow("external-url-image-and-text") << true << true;
}

void DeskTest::nativeDropsOverExistingList()
{
    QFETCH(bool, fileUrl);
    QFETCH(bool, encodedImage);
    QTemporaryDir directory;
    PortalTestStore store(directory.filePath(QStringLiteral("desk")));
    const QStringList original = store.stageAndWait({textAttachment(QStringLiteral("列表中的现有内容"))});
    QCOMPARE(original.size(), 1);
    ExtensionHost extensions(nullptr, nullptr, directory.filePath(QStringLiteral("extensions.ini")));
    PortalBackendFixture backend(false);
    QQmlEngine engine;
    const QString portalPath = QStringLiteral(":/qt/qml/Gxde/Desktop/PortalWindow.qml");
    QVERIFY(QFile::exists(portalPath));
    QQmlComponent component(&engine, QUrl(QStringLiteral("qrc") + portalPath));
    QVERIFY2(component.isReady(), qPrintable(component.errorString()));
    std::unique_ptr<QObject> root(component.createWithInitialProperties({
        {QStringLiteral("store"), QVariant::fromValue(&store)},
        {QStringLiteral("platform"), QVariant::fromValue(&backend)},
        {QStringLiteral("preferredManualSize"), QSize(940, 720)},
        {QStringLiteral("extensions"), QVariant::fromValue(&extensions)}}));
    QVERIFY2(root, qPrintable(component.errorString()));
    auto *portal = qobject_cast<QQuickWindow *>(root.get());
    QVERIFY(portal);
    QVERIFY(QMetaObject::invokeMethod(portal, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(portal));
    QTRY_VERIFY(store.portalReady() && !store.portalBusy());
    QQuickItem *tile = nullptr;
    QTRY_VERIFY((tile = findVisualItem(portal->contentItem(), QStringLiteral("deskItem_") + original.first())));
    QTRY_VERIFY(tile->isVisible() && tile->width() > 0 && tile->height() > 0);
    const QPoint position = tile->mapToScene(tile->boundingRect().center()).toPoint();
    const QString fixture = QFINDTESTDATA("../../contracts/attachments/source.png");
    const QString textPath = QFINDTESTDATA("../../contracts/attachments/text.txt");
    QVERIFY(!fixture.isEmpty() && !textPath.isEmpty());
    const QByteArray image = readFile(fixture);
    const QString text = QString::fromUtf8(readFile(textPath));
    QMimeData mime;
    if (fileUrl)
        mime.setUrls({QUrl::fromLocalFile(fixture)});
    if (encodedImage)
        mime.setData(QStringLiteral("image/png"), image);
    mime.setText(text);
    QSignalSpy drafts(&store, &DeskStore::askRequested);
    QSignalSpy staged(&store, &DeskStore::attachmentsStaged);
    QDragEnterEvent enter(position, Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(portal, &enter);
    QVERIFY(enter.isAccepted());
    QDragMoveEvent move(position, Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(portal, &move);
    QVERIFY(move.isAccepted());
    QDropEvent drop(QPointF(position), Qt::CopyAction | Qt::MoveAction, &mime, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(portal, &drop);
    QVERIFY(drop.isAccepted());
    QCOMPARE(drop.dropAction(), Qt::CopyAction);
    QTRY_COMPARE(staged.size(), 1);
    QTRY_COMPARE(store.items().size(), 3);
    const QString importedId = store.items().at(0).toMap().value(QStringLiteral("id")).toString();
    QVERIFY(store.prepareAndWait(importedId));
    const QVariantMap imported = store.items().at(0).toMap();
    QCOMPARE(imported.value(QStringLiteral("mime")).toString(), QStringLiteral("image/png"));
    QCOMPARE(imported.value(QStringLiteral("name")).toString(), fileUrl ? QStringLiteral("source.png") : QStringLiteral("image.png"));
    QCOMPARE(readFile(imported.value(QStringLiteral("url")).toUrl().toLocalFile()), image);
    QCOMPARE(store.items().at(1).toMap().value(QStringLiteral("text")).toString(), text);
    QCOMPARE(store.item(original.first()).value(QStringLiteral("text")).toString(), QStringLiteral("列表中的现有内容"));
    QCOMPARE(readFile(fixture), image);
    QCOMPARE(drafts.size(), 0);
    QVERIFY(QMetaObject::invokeMethod(portal, "hidePanel"));
}

void DeskTest::selectionSupersedesDrop_data()
{
    QTest::addColumn<bool>("selectAll");
    QTest::addColumn<bool>("pending");
    QTest::newRow("clear-unchecked-drop") << false << false;
    QTest::newRow("invert-all-to-empty") << true << false;
    QTest::newRow("select-before-drop-ack") << true << true;
}

void DeskTest::selectionSupersedesDrop()
{
    QFETCH(bool, selectAll);
    QFETCH(bool, pending);
    QTemporaryDir directory;
    PortalWindowFixture panel(directory.path());
    QVERIFY2(panel.valid(), qPrintable(panel.error));
    auto *window = panel.window;
    QVERIFY(QMetaObject::invokeMethod(window, "openManual"));
    QVERIFY(QTest::qWaitForWindowExposed(window));
    QTRY_VERIFY(panel.store.portalReady() && !panel.store.portalBusy());
    auto *target = window->findChild<QQuickItem *>(QStringLiteral("deskStagingDrop"));
    auto *organize = window->findChild<QQuickItem *>(QStringLiteral("deskRetentionOrganize"));
    QVERIFY(target && organize);
    const auto center = [](QQuickItem *item) { return item->mapToScene(item->boundingRect().center()).toPoint(); };
    const QPoint position = center(target);
    QMimeData mime;
    mime.setText(QStringLiteral("拖入后取消选择的原文"));
    QSignalSpy staged(&panel.store, &DeskStore::attachmentsStaged);
    QDragEnterEvent enter(position, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(window, &enter);
    QVERIFY(enter.isAccepted());
    QDropEvent drop(QPointF(position), Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
    QCoreApplication::sendEvent(window, &drop);
    QVERIFY(drop.isAccepted());
    if (pending) {
        // Select the currently empty list before the service can acknowledge the drop.
        QKeyEvent key(QEvent::KeyPress, Qt::Key_A, Qt::ControlModifier);
        QCoreApplication::sendEvent(window, &key);
        QVERIFY(key.isAccepted());
        QVERIFY(staged.isEmpty());
    }
    QTRY_COMPARE(staged.size(), 1);
    const QString id = staged.first().first().toStringList().value(0);
    QVERIFY(!id.isEmpty());
    if (!pending) {
        QCOMPARE(window->property("factoryId").toString(), id);
        QVERIFY(window->property("currentId").toString().isEmpty());
        if (selectAll) {
            QTest::keyClick(window, Qt::Key_A, Qt::ControlModifier);
            QCOMPARE(window->property("currentId").toString(), id);
        }
        QTest::mouseMove(window, center(organize));
        QTest::mouseClick(window, Qt::LeftButton, {}, center(organize));
        const QString label = selectAll ? QStringLiteral("反选") : QStringLiteral("取消选择");
        const auto menuItem = [&]() -> QQuickItem * {
            for (auto *item : window->findChildren<QQuickItem *>()) {
                if (item->isVisible() && item->property("text").toString() == label)
                    return item;
            }
            return nullptr;
        };
        QTRY_VERIFY(menuItem());
        QTest::mouseClick(window, Qt::LeftButton, {}, center(menuItem()));
    }
    QTRY_VERIFY(window->property("currentId").toString().isEmpty());
    QVERIFY(window->property("factoryId").toString().isEmpty());
    QVERIFY(panel.store.prepareAndWait(id));
    QCOMPARE(panel.store.item(id).value(QStringLiteral("text")).toString(), mime.text());
    QTest::keyClick(window, Qt::Key_A, Qt::ControlModifier);
    QTRY_COMPARE(window->property("factoryId").toString(), id);
}

void DeskTest::invalidBatchAndFailedWritesDoNotLoseState()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.filePath(QStringLiteral("state")));
    const auto ids = store.stageAndWait({textAttachment(QStringLiteral("不能丢失的内容"))});
    QCOMPARE(ids.size(), 1);
    const QString id = ids.first();
    const QByteArray before = readFile(store.serviceManifest());
    QVERIFY(!before.isEmpty());
    const QVariantMap missing{{QStringLiteral("url"), QUrl::fromLocalFile(directory.filePath(QStringLiteral("missing.txt")))}};
    QVERIFY(store.stageAndWait({textAttachment(QStringLiteral("不应部分提交")), missing}).isEmpty());
    QCOMPARE(store.items().size(), 1);
    QCOMPARE(store.items().first().toMap().value(QStringLiteral("id")).toString(), id);
    QCOMPARE(readFile(store.serviceManifest()), before);
    QVERIFY(store.stageAndWait({QVariantMap{{QStringLiteral("text"), QStringLiteral("双重来源")},
                                             {QStringLiteral("data"), QByteArray("invalid")}}}).isEmpty());
    QCOMPARE(readFile(store.serviceManifest()), before);

    const QString blockedPath = directory.filePath(QStringLiteral("not-a-directory"));
    QFile blocked(blockedPath);
    QVERIFY(blocked.open(QIODevice::WriteOnly));
    blocked.write("preserve");
    blocked.close();
    DeskStore unwritable(blockedPath);
    QVERIFY(!unwritable.addAttachments({textAttachment(QStringLiteral("不能假装已保存"))}));
    unwritable.setTodoOnTop(false);
    QVERIFY(unwritable.todoOnTop());
    QVERIFY(unwritable.items().isEmpty());
    QVERIFY(!unwritable.error().isEmpty());
    QCOMPARE(readFile(blockedPath), QByteArray("preserve"));
}

void DeskTest::unreadableManifestIsNotOverwritten()
{
    QTemporaryDir directory;
    const QByteArray broken("{\"version\":1,\"items\":[not valid JSON");
    const QString path = directory.filePath(QStringLiteral("desk.json"));
    QFile file(path);
    QVERIFY(file.open(QIODevice::WriteOnly));
    QCOMPARE(file.write(broken), broken.size());
    file.close();
    DeskStore store(directory.path());
    QVERIFY(!store.error().isEmpty());
    QVERIFY(!store.addAttachments({textAttachment(QStringLiteral("new"))}));
    store.setTodoOnTop(false);
    QCOMPARE(readFile(path), broken);
}

void DeskTest::dragCompletion_data()
{
    using Delivery = DeskStore::DragDelivery;
    QTest::addColumn<int>("delivery");
    QTest::addColumn<bool>("pinned");
    QTest::addColumn<bool>("readPayload");
    QTest::addColumn<bool>("consumed");
    QTest::newRow("cancel-or-refusal") << int(Delivery::NotDelivered) << false << false << false;
    QTest::newRow("final-refusal-after-read") << int(Delivery::NotDelivered) << false << true << false;
    QTest::newRow("unconfirmed-without-read") << int(Delivery::Unconfirmed) << false << false << false;
    QTest::newRow("unconfirmed-after-read") << int(Delivery::Unconfirmed) << false << true << false;
    QTest::newRow("in-app-target") << int(Delivery::Internal) << false << true << false;
    QTest::newRow("confirmed-external") << int(Delivery::ConfirmedExternal) << false << true << true;
    QTest::newRow("confirmed-but-pinned") << int(Delivery::ConfirmedExternal) << true << true << false;
}

void DeskTest::dragCompletion()
{
    QFETCH(int, delivery);
    QFETCH(bool, pinned);
    QFETCH(bool, readPayload);
    QFETCH(bool, consumed);
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const QString text = QStringLiteral("原文\n不能丢失");
    const auto ids = store.stageAndWait({textAttachment(text), textAttachment(QStringLiteral("对照项"))});
    QCOMPARE(ids.size(), 2);
    const auto id = ids.first();
    QVERIFY(store.pinAndWait(id, pinned));
    auto offer = store.beginDrag(id);
    QVERIFY(offer.mime);
    if (readPayload)
        QCOMPARE(offer.mime->data(QStringLiteral("text/plain")), text.toUtf8());
    QSignalSpy notices(&store, &DeskStore::notice);
    const auto outcome = DeskStore::DragDelivery(delivery);
    QCOMPARE(store.dragAndWait(offer.token, outcome), consumed);
    if (outcome == DeskStore::DragDelivery::Unconfirmed || outcome == DeskStore::DragDelivery::NotDelivered) {
        QCOMPARE(notices.size(), 1);
        const auto message = notices.first().first().toString();
        if (outcome == DeskStore::DragDelivery::Unconfirmed)
            QCOMPARE(message, QStringLiteral("暂存项已保留。请先查看目标窗口，确认内容是否已送达。"));
        else
            QVERIFY(message.contains(QStringLiteral("拖动已取消或目标未接收")));
    }
    QCOMPARE(store.item(id).isEmpty(), consumed);
    PortalTestStore restored(directory.path());
    QCOMPARE(restored.item(id).isEmpty(), consumed);
    QCOMPARE(restored.item(ids.last()).value("text").toString(), QStringLiteral("对照项"));
    if (!consumed)
        QCOMPARE(restored.item(id).value(QStringLiteral("text")).toString(), text);
}

void DeskTest::expiredDragCannotConsumeAnotherAttempt()
{
    using Delivery = DeskStore::DragDelivery;
    QTemporaryDir dir;
    PortalTestStore store(dir.path());
    const auto ids = store.stageAndWait({textAttachment("selected"), textAttachment("guard")});
    QCOMPARE(ids.size(), 2);
    auto first = store.beginDrag(ids.first());
    auto second = store.beginDrag(ids.first());
    QVERIFY(first.mime && second.mime);
    QVERIFY(!store.reorderAndWait(first.token, 1));
    QVERIFY(!store.dragAndWait(first.token, Delivery::ConfirmedExternal));
    QVERIFY(!store.dragAndWait(second.token, Delivery::Unconfirmed));
    auto other = store.beginDrag(ids.last());
    QVERIFY(other.mime);
    QVERIFY(!store.dragAndWait(second.token, Delivery::ConfirmedExternal));
    QCOMPARE(store.items().size(), 2);
    QVERIFY(!store.dragAndWait(other.token, Delivery::NotDelivered));
    QVERIFY(!store.dragAndWait(other.token, Delivery::ConfirmedExternal));
    PortalTestStore cold(dir.path());
    QCOMPARE(cold.item(ids.first()).value("text").toString(), QStringLiteral("selected"));
    QCOMPARE(cold.item(ids.last()).value("text").toString(), QStringLiteral("guard"));
}

void DeskTest::renewedItemSurvivesDragCompletion()
{
    using Delivery = DeskStore::DragDelivery;
    QTemporaryDir dir;
    PortalTestStore store(dir.path());
    const auto original = textAttachment(QStringLiteral("留在这里"));
    const auto ids = store.stageAndWait({original});
    QCOMPARE(ids.size(), 1);
    const QString id = ids.first();
    auto first = store.beginDrag(id);
    QVERIFY(first.mime);
    QCOMPARE(store.stageAndWait({original}), ids);
    QVERIFY(!store.dragAndWait(first.token, Delivery::ConfirmedExternal));
    auto second = store.beginDrag(id);
    QVERIFY(second.mime);
    QVERIFY(store.pinAndWait(id, true));
    QVERIFY(store.pinAndWait(id, false));
    QVERIFY(!store.dragAndWait(second.token, Delivery::ConfirmedExternal));
    auto third = store.beginDrag(id);
    QVERIFY(third.mime);
    PortalTestStore peer(dir.path());
    QCOMPARE(peer.stageAndWait({original}), ids);
    QVERIFY(store.refreshAndWait());
    QVERIFY(!store.dragAndWait(third.token, Delivery::ConfirmedExternal));
    PortalTestStore cold(dir.path());
    QCOMPARE(cold.item(id).value("text").toString(), original.value("text").toString());
}

void DeskTest::internalReorderDoesNotConsume()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const QStringList ids = store.stageAndWait({textAttachment(QStringLiteral("first")), textAttachment(QStringLiteral("second"))});
    QCOMPARE(ids.size(), 2);
    auto offer = store.beginDrag(ids.first());
    QVERIFY(offer.mime);
    const QString marker = QString::fromUtf8(offer.mime->data(DeskStore::dragMimeType()));
    QVERIFY(store.reorderAndWait(marker, 1));
    QVERIFY(!store.dragAndWait(offer.token, DeskStore::DragDelivery::ConfirmedExternal));
    QCOMPARE(store.items().size(), 2);
    QCOMPARE(store.items().at(1).toMap().value(QStringLiteral("id")).toString(), ids.at(0));
    QVERIFY(!store.reorderAndWait(QStringLiteral("foreign/") + ids.at(0), 0));
    PortalTestStore restored(directory.path());
    QVERIFY(restored.internalItemId(marker).isEmpty());
    QCOMPARE(restored.items().at(1).toMap().value(QStringLiteral("id")).toString(), ids.at(0));
}

void DeskTest::deliveredOriginalRemainsReadable()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const QByteArray image = originalImage();
    const auto ids = store.stageAndWait({imageAttachment(image)});
    QCOMPARE(ids.size(), 1);
    const QString id = ids.first();
    QVERIFY(store.prepareAndWait(id));
    auto offer = store.beginDrag(id);
    const auto &mime = offer.mime;
    QVERIFY(mime);
    QVERIFY(mime->hasImage());
    QVERIFY(mime->hasUrls());
    QCOMPARE(mime->data(QStringLiteral("image/png")), image);
    const QImage decoded = qvariant_cast<QImage>(mime->imageData());
    QCOMPARE(decoded.size(), QSize(3, 2));
    QCOMPARE(decoded.pixelColor(1, 1), QColor(240, 5, 77, 190));
    const QUrl receiverUrl = mime->urls().first();
    QVERIFY(store.dragAndWait(offer.token, DeskStore::DragDelivery::ConfirmedExternal));
    QVERIFY(store.item(id).isEmpty());
    QCOMPARE(readFile(receiverUrl.toLocalFile()), image);
    // Some receivers read the file URI only after their drop handler has returned.
    PortalTestStore restored(directory.path());
    QVERIFY(restored.items().isEmpty());
    QCOMPARE(readFile(receiverUrl.toLocalFile()), image);
    QCOMPARE(mime->data(QStringLiteral("image/png")), image);
}

void DeskTest::missingFilesRemainVisibleAndPinned()
{
    QTemporaryDir directory;
    const QString path = directory.filePath(QStringLiteral("external.txt"));
    QFile file(path);
    QVERIFY(file.open(QIODevice::WriteOnly));
    file.write("original");
    file.close();
    const QString state = directory.filePath(QStringLiteral("state"));
    QString id;
    {
        PortalTestStore store(state);
        const auto ids = store.stageAndWait({QVariantMap{{QStringLiteral("url"), QUrl::fromLocalFile(path)}}});
        QCOMPARE(ids.size(), 1);
        id = ids.first();
        QVERIFY(store.pinAndWait(id, true));
    }
    QVERIFY(QFile::remove(path));
    PortalTestStore restored(state);
    QCOMPARE(restored.items().size(), 1);
    QVERIFY(!restored.item(id).value(QStringLiteral("available")).toBool());
    QVERIFY(!restored.cleanAndWait());
    QCOMPARE(restored.items().size(), 1);
    QSignalSpy drafts(&restored, &DeskStore::askRequested);
    QVERIFY(!restored.askItems({id}));
    QCOMPARE(drafts.size(), 0);
    QVERIFY(restored.createMimeData(id) == nullptr);
    QVERIFY(restored.pinAndWait(id, false));
    QVERIFY(restored.cleanAndWait());
    QVERIFY(restored.items().isEmpty());
}

void DeskTest::factoryDraftsAreLosslessAndAtomic()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    QSignalSpy drafts(&store, &DeskStore::askRequested);
    const QByteArray image = originalImage();
    const QString text = QStringLiteral("完整原文\n第二行");
    QVERIFY(store.applyToAttachments(QStringLiteral("ask"), {imageAttachment(image), textAttachment(text)}));
    QTRY_COMPARE(drafts.size(), 1);
    QVERIFY(PortalTest::idle(store));
    QCOMPARE(drafts.first().at(0).toString(), text);
    QCOMPARE(readFile(drafts.first().at(1).toList().first().toMap().value(QStringLiteral("url")).toUrl().toLocalFile()), image);
    drafts.clear();
    const auto textIds = store.stageAndWait({textAttachment(text)});
    QCOMPARE(textIds.size(), 1);
    const QString textId = textIds.first();
    QVERIFY(!store.applyToAttachments(QStringLiteral("ocr"), {textAttachment(text)}));
    QCOMPARE(drafts.size(), 0);
    const auto nextIds = store.stageAndWait({textAttachment(QStringLiteral("另一份材料"))});
    QCOMPARE(nextIds.size(), 1);
    const QString nextId = nextIds.first();
    QVERIFY(store.runActions({textId, nextId}, QStringLiteral("summarize")));
    QCOMPARE(drafts.size(), 1);
    const QString prompt = drafts.first().at(0).toString();
    QVERIFY(prompt.contains(text));
    QVERIFY(prompt.contains(QStringLiteral("另一份材料")));
    QVERIFY(prompt.contains(QStringLiteral("总结")));
    QVERIFY(drafts.first().at(1).toList().isEmpty());
    drafts.clear();
    QVERIFY(!store.askItems({textId, QStringLiteral("removed-id")}));
    QCOMPARE(drafts.size(), 0);
    QVERIFY(!store.item(textId).isEmpty());
}

void DeskTest::todoDraftsAreLosslessAndAtomic()
{
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    PortalTestStore store(directory.path());
    QSignalSpy drafts(&store, &DeskStore::todoRequested);
    const QString first = QStringLiteral("  第一项\n第二行  ");
    const QString second = QStringLiteral("\t另一项\n");
    QVERIFY(store.applyToAttachments(QStringLiteral("todo"), {textAttachment(first), textAttachment(second)}));
    QTRY_COMPARE(drafts.size(), 1);
    QCOMPARE(drafts.takeFirst().first().toString(), first + QStringLiteral("\n\n") + second);
    const QVariantList items = store.items();
    QCOMPARE(items.size(), 2);
    const QString firstId = items.at(0).toMap().value(QStringLiteral("id")).toString();
    const QString secondId = items.at(1).toMap().value(QStringLiteral("id")).toString();
    QCOMPARE(store.item(firstId).value(QStringLiteral("text")).toString(), first);
    QCOMPARE(store.item(secondId).value(QStringLiteral("text")).toString(), second);
    const QString manifestPath = directory.filePath(QStringLiteral("desk.json"));
    const QByteArray manifest = readFile(manifestPath);
    QVERIFY(!QJsonDocument::fromJson(manifest).object().contains(QStringLiteral("todos")));
    QVERIFY(store.runActions({secondId, firstId}, QStringLiteral("todo")));
    QCOMPARE(drafts.size(), 1);
    QCOMPARE(drafts.takeFirst().first().toString(), second + QStringLiteral("\n\n") + first);
    QCOMPARE(store.items(), items);
    QCOMPARE(readFile(manifestPath), manifest);
    QVERIFY(!store.runActions({firstId, QStringLiteral("removed-id")}, QStringLiteral("todo")));
    QVERIFY(drafts.isEmpty());

    const auto image = imageAttachment(originalImage());
    const auto imageIds = store.stageAndWait({image});
    QCOMPARE(imageIds.size(), 1);
    const auto revision = store.portalRevision();
    QVERIFY(store.runActions({imageIds.first(), firstId}, QStringLiteral("todo")));
    QCOMPARE(drafts.size(), 1);
    QCOMPARE(drafts.takeFirst().first().toString(), image.value(QStringLiteral("name")).toString() + QStringLiteral("\n\n") + first);
    QCOMPARE(store.portalRevision(), revision);
    QVERIFY(store.item(imageIds.first()).value(QStringLiteral("available")).toBool());

    const QByteArray invalidUtf8 = QByteArray::fromHex("fffe");
    QFile source(directory.filePath(QStringLiteral("invalid.txt")));
    QVERIFY(source.open(QIODevice::WriteOnly));
    QCOMPARE(source.write(invalidUtf8), invalidUtf8.size());
    source.close();
    const QStringList fileIds = store.stageAndWait({QVariantMap{
        {QStringLiteral("url"), QUrl::fromLocalFile(source.fileName())}}});
    QCOMPARE(fileIds.size(), 1);
    const QVariantList before = store.items();
    const QByteArray beforeManifest = readFile(manifestPath);
    // A later decoding failure must not deliver the earlier text as a partial draft.
    QVERIFY(!store.runActions({firstId, fileIds.first()}, QStringLiteral("todo")));
    QVERIFY(drafts.isEmpty());
    QCOMPARE(store.items(), before);
    QCOMPARE(readFile(manifestPath), beforeManifest);
    QCOMPARE(readFile(source.fileName()), invalidUtf8);
}

void DeskTest::localActionsPreserveSource()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const QString source = QStringLiteral("  文本 (https://example.com/path_(one)).\nhttps://example.com/path_(one)，"
                                          "联系 a%local+tag@example.org；[http://[::1]]. 'www.example.org/Path' www.；http://。  ");
    const auto ids = store.stageAndWait({textAttachment(source)});
    QCOMPARE(ids.size(), 1);
    const QString id = ids.first();
    QSignalSpy results(&store, &DeskStore::textResult);
    QSignalSpy external(&store, &DeskStore::openExternalRequested);
    QVERIFY(store.runAction(id, QStringLiteral("extract_links")));
    QCOMPARE(results.size(), 1);
    QCOMPARE(results.first().at(1).toString(), QStringLiteral("https://example.com/path_(one)\na%local+tag@example.org\nhttp://[::1]\nwww.example.org/Path"));
    QVERIFY(external.isEmpty());
    QVERIFY(store.runAction(id, QStringLiteral("trim")));
    QVERIFY(!results.last().at(1).toString().startsWith(u' '));
    QSignalSpy todoDrafts(&store, &DeskStore::todoRequested);
    const QVariantList before = store.items();
    const QByteArray manifest = readFile(directory.filePath(QStringLiteral("desk.json")));
    QVERIFY(store.runAction(id, QStringLiteral("todo")));
    QCOMPARE(todoDrafts.size(), 1);
    QCOMPARE(todoDrafts.first().first().toString(), source);
    QCOMPARE(store.items(), before);
    QCOMPARE(readFile(directory.filePath(QStringLiteral("desk.json"))), manifest);
    const QUrl url(QStringLiteral("https://example.com/%E4%B8%AD?x=1"));
    const auto linkIds = store.stageAndWait({textAttachment(url.toString(QUrl::FullyEncoded))});
    QCOMPARE(linkIds.size(), 1);
    const QString linkId = linkIds.first();
    QCOMPARE(store.item(linkId).value(QStringLiteral("kind")).toString(), QStringLiteral("link"));
    QVERIFY(store.runAction(linkId, QStringLiteral("open")));
    QCOMPARE(external.size(), 1);
    QCOMPARE(external.first().first().toUrl(), url);
    QVERIFY(!store.openConfirmedLocalItem(linkId));
    std::unique_ptr<QMimeData> linkMime(store.createMimeData(linkId));
    QVERIFY(linkMime);
    QVERIFY(!linkMime->hasFormat(DeskStore::dragMimeType()));
    QCOMPARE(linkMime->urls(), QList<QUrl>{url});
}

void DeskTest::linkClipboardKeepsOriginalSpelling()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const QString link = QStringLiteral("https://papers.invalid/Blue%20Notes.pdf?item=A%2FB#Leaf");
    const QString mixed = QStringLiteral("HtTpS://Example.invalid/%5BPart%5D%20A?q=%2f#Case");
    const QString home = QStringLiteral("https://papers.invalid/?q=1#top");
    const QString wrapped = QStringLiteral("thunder://") + QString::fromLatin1(("AA" + mixed.toUtf8() + "ZZ").toBase64());
    auto titled = textAttachment(link);
    titled.insert(QStringLiteral("name"), QStringLiteral("自选标题"));
    const auto ids = store.stageAndWait({textAttachment(link), textAttachment(mixed), textAttachment(home),
                                        textAttachment(wrapped), titled});
    QCOMPARE(ids.size(), 5);
    QVERIFY(store.refreshAndWait());
    auto *clipboard = QGuiApplication::clipboard();
    QVERIFY(store.runAction(ids[0], QStringLiteral("copy_name")));
    QCOMPARE(clipboard->text(), QStringLiteral("Blue Notes.pdf"));
    QVERIFY(store.runAction(ids[0], QStringLiteral("copy_markdown")));
    QCOMPARE(clipboard->text(), QStringLiteral("[Blue Notes.pdf](<") + link + QStringLiteral(">)"));
    QVERIFY(store.runAction(ids[1], QStringLiteral("copy_markdown")));
    QCOMPARE(clipboard->text(), QStringLiteral("[\\[Part\\] A](<") + mixed + QStringLiteral(">)"));
    QVERIFY(store.runAction(ids[1], QStringLiteral("copy")));
    QCOMPARE(clipboard->text(), mixed);
    QCOMPARE(store.item(ids[2]).value("name").toString(), QStringLiteral("papers.invalid"));
    QCOMPARE(store.item(ids[3]).value("name").toString(), QStringLiteral("[Part] A"));
    QCOMPARE(store.item(ids[4]).value("name").toString(), QStringLiteral("自选标题"));
}

void DeskTest::wrappedAddressIsReadOnly()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    const QString target = QStringLiteral("HtTpS://Paper.invalid/原稿%20A?q=%2f#P");
    const QString wrapped = QStringLiteral("thunder://") + QString::fromLatin1(("AA" + target.toUtf8() + "ZZ").toBase64());
    const QStringList inputs{wrapped, target, QStringLiteral("thunder://not!base64"),
                             QStringLiteral("thunder://"), QStringLiteral("thunder://QUFaWg==")};
    QSignalSpy viewed(&store, &DeskStore::decodedAddressRequested);
    QSignalSpy external(&store, &DeskStore::openExternalRequested);
    for (const auto &input : inputs) {
        const auto ids = store.stageAndWait({textAttachment(input)});
        QCOMPARE(ids.size(), 1);
        const auto &id = ids.constFirst();
        const bool valid = input == wrapped;
        QStringList actions;
        for (const auto &action : store.actionsFor(id)) {
            const auto entry = action.toMap();
            if (entry.value("enabled").toBool()) actions.append(entry.value("id").toString());
        }
        QCOMPARE(actions.contains("decode"), valid);
        QCOMPARE(actions.contains("copy_decoded"), valid);
        const auto revision = store.portalRevision();
        QCOMPARE(store.runAction(id, QStringLiteral("decode")), valid);
        QCOMPARE(viewed.size(), valid ? 1 : 0);
        if (valid) QCOMPARE(viewed.takeFirst().constFirst().toString(), target);
        QVERIFY(external.isEmpty());
        QCOMPARE(store.portalRevision(), revision);
    }
}

void DeskTest::linkDownloadCancellationIsolatesRestart_data()
{
    QTest::addColumn<bool>("replaceExisting");
    QTest::newRow("new-file") << false;
    QTest::newRow("replace-existing") << true;
}

void DeskTest::linkDownloadCancellationIsolatesRestart()
{
    QFETCH(bool, replaceExisting);
    QTemporaryDir directory, parallelDirectory, failureDirectory;
    QVERIFY(directory.isValid());
    QVERIFY(parallelDirectory.isValid());
    QVERIFY(failureDirectory.isValid());
    const QString target = directory.filePath(QStringLiteral("download.bin"));
    const QString parallelTarget = parallelDirectory.filePath(QStringLiteral("parallel.bin"));
    const QString failureTarget = failureDirectory.filePath(QStringLiteral("failed.bin"));
    const QByteArray original = QByteArray::fromHex("000102ff") + "original must survive cancellation";
    if (replaceExisting) {
        QFile file(target);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(original), original.size());
    }
    const auto destination = replaceExisting ? LinkDownload::Destination::Replace
                                             : LinkDownload::Destination::NewFile;

    QTcpServer server;
    server.setProxy(QNetworkProxy::NoProxy);
    QVERIFY(server.listen(QHostAddress::LocalHost, 0));
    QHash<QByteArray, QTcpSocket *> responses;
    QHash<QByteArray, int> requests;
    int connections = 0;
    connect(&server, &QTcpServer::newConnection, &server, [&] {
        while (QTcpSocket *socket = server.nextPendingConnection()) {
            ++connections;
            // Keep closed peers alive until the test ends so late-response
            // attempts can report the actual transport state, not invent it.
            connect(socket, &QTcpSocket::readyRead, &server,
                    [&, socket, bytes = QByteArray(), recorded = false]() mutable {
                bytes += socket->readAll();
                if (recorded || !bytes.contains("\r\n\r\n"))
                    return;
                recorded = true;
                const QByteArray path = bytes.split(' ').value(1);
                ++requests[path];
                responses.insert(path, socket);
            });
        }
    });
    const auto url = [&](const QString &path) {
        return QUrl(QStringLiteral("http://127.0.0.1:%1%2").arg(server.serverPort()).arg(path));
    };
    const auto sendPrefix = [](QTcpSocket *socket, const QByteArray &prefix, qsizetype total) {
        const QByteArray response = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/octet-stream\r\nContent-Length: "
            + QByteArray::number(total) + "\r\n\r\n" + prefix;
        return socket->write(response) == response.size();
    };

    LinkDownload download;
    QSignalSpy saved(&download, &LinkDownload::saved);
    QSignalSpy failed(&download, &LinkDownload::failed);
    QSignalSpy cancelled(&download, &LinkDownload::cancelled);
    QSignalSpy changed(&download, &LinkDownload::activeDownloadsChanged);
    const auto activeJob = [&](const QString &path) {
        for (const QVariant &entry : download.activeDownloads()) {
            const QVariantMap job = entry.toMap();
            if (job.value(QStringLiteral("path")).toString() == path)
                return job;
        }
        return QVariantMap();
    };
    download.start(url(QStringLiteral("/old")), target, destination);
    download.start(url(QStringLiteral("/parallel")), parallelTarget, LinkDownload::Destination::NewFile);
    QCOMPARE(download.activeDownloads().size(), 2);
    const QVariantMap oldJob = activeJob(target);
    const QVariantMap parallelJob = activeJob(parallelTarget);
    const QString oldId = oldJob.value(QStringLiteral("id")).toString();
    const QString parallelId = parallelJob.value(QStringLiteral("id")).toString();
    QVERIFY(!oldId.isEmpty());
    QVERIFY(!parallelId.isEmpty());
    QVERIFY(oldId != parallelId);
    QCOMPARE(oldJob.value(QStringLiteral("id")).metaType(), QMetaType::fromType<QString>());
    QCOMPARE(oldJob.value(QStringLiteral("path")).metaType(), QMetaType::fromType<QString>());
    QVERIFY(waitForDownloadEvent([&] { return responses.contains("/old") && responses.contains("/parallel"); }));
    QTcpSocket *oldSocket = responses.value("/old");
    QTcpSocket *parallelSocket = responses.value("/parallel");
    const QByteArray oldPrefix(128 * 1024, 'o');
    const QByteArray oldTailBefore = "cancelled bytes offered after restart";
    const QByteArray oldTailAfter = "cancelled bytes offered at saved notification";
    const QByteArray parallelPrefix = QByteArrayLiteral("independent partial\0bytes");
    const QByteArray parallelTail = "independent complete";
    QVERIFY(sendPrefix(oldSocket, oldPrefix, oldPrefix.size() + oldTailBefore.size() + oldTailAfter.size()));
    QVERIFY(sendPrefix(parallelSocket, parallelPrefix, parallelPrefix.size() + parallelTail.size()));
    QVERIFY2(waitForDownloadEvent([&] {
        for (const QString &path : downloadTemporaryFiles(target)) {
            QFile file(path);
            if (!file.open(QIODevice::ReadOnly))
                continue;
            const QByteArray bytes = file.read(oldPrefix.size());
            // The last QFile write can still be buffered; enough earlier bytes
            // must be on disk to prove this is a partial transfer, not a picker cancel.
            if (bytes.size() >= 64 * 1024 && oldPrefix.startsWith(bytes))
                return true;
        }
        return false;
    }), "The held HTTP response did not reach a real temporary file");
    QCOMPARE(oldSocket->state(), QAbstractSocket::ConnectedState);
    QCOMPARE(QFileInfo::exists(target), replaceExisting);
    QCOMPARE(readFile(target), replaceExisting ? original : QByteArray());
    QVERIFY(saved.isEmpty());
    QVERIFY(failed.isEmpty());
    QVERIFY(cancelled.isEmpty());

    bool removedBeforeRestart = false;
    bool cleanedBeforeRestart = false;
    bool originalPreserved = false;
    connect(&download, &LinkDownload::cancelled, &download, [&](const QString &path) {
        if (path != target)
            return;
        removedBeforeRestart = download.activeDownloads() == QVariantList{parallelJob};
        cleanedBeforeRestart = downloadTemporaryFiles(target).isEmpty();
        originalPreserved = QFileInfo::exists(target) == replaceExisting
            && readFile(target) == (replaceExisting ? original : QByteArray());
        // Re-enter immediately from cancellation, without an intervening event loop.
        download.start(url(QStringLiteral("/restart")), target, destination);
    });
    download.cancel(oldId);
    QVERIFY(removedBeforeRestart);
    QVERIFY(cleanedBeforeRestart);
    QVERIFY(originalPreserved);
    QCOMPARE(cancelled.size(), 1);
    QCOMPARE(cancelled.first().first().toString(), target);
    QVERIFY(saved.isEmpty());
    QVERIFY(failed.isEmpty());
    QCOMPARE(download.activeDownloads().size(), 2);
    const QVariantMap restartJob = activeJob(target);
    const QString restartId = restartJob.value(QStringLiteral("id")).toString();
    QVERIFY(!restartId.isEmpty());
    QVERIFY(restartId != oldId);
    QVERIFY(restartId != parallelId);
    QCOMPARE(activeJob(parallelTarget), parallelJob);
    const QVariantList restarted = download.activeDownloads();
    const auto restartChanges = changed.size();
    download.cancel(oldId);
    download.cancel(oldId);
    QCOMPARE(download.activeDownloads(), restarted);
    QCOMPARE(changed.size(), restartChanges);

    const auto offerOldTail = [&](const QByteArray &bytes, const char *phase) {
        if (oldSocket->state() != QAbstractSocket::ConnectedState) {
            qInfo("%s: original peer already closed; no late body delivery is claimed", phase);
            return;
        }
        const qint64 accepted = oldSocket->write(bytes);
        oldSocket->flush();
        qInfo("%s: old peer accepted %lld bytes for writing; client delivery is not assumed",
              phase, static_cast<long long>(accepted));
    };
    offerOldTail(oldTailBefore, "after immediate restart");
    QVERIFY(waitForDownloadEvent([&] {
        return responses.contains("/restart");
    }));
    QCOMPARE(download.activeDownloads(), restarted);
    QCOMPARE(changed.size(), restartChanges);
    QCOMPARE(cancelled.size(), 1);
    QVERIFY(saved.isEmpty());
    QVERIFY(failed.isEmpty());
    QCOMPARE(QFileInfo::exists(target), replaceExisting);
    QCOMPARE(readFile(target), replaceExisting ? original : QByteArray());

    QTcpSocket *restartSocket = responses.value("/restart");
    const QByteArray restartPrefix = QByteArray::fromHex("ff00017f") + "new transfer prefix";
    const QByteArray restartTail = "new transfer final bytes";
    QVERIFY(sendPrefix(restartSocket, restartPrefix, restartPrefix.size() + restartTail.size()));
    int queuedStaleCancels = 0;
    QMetaObject::invokeMethod(&download, [&] {
        download.cancel(oldId);
        ++queuedStaleCancels;
    }, Qt::QueuedConnection);
    connect(&download, &LinkDownload::saved, &download, [&](const QString &path) {
        if (path != target)
            return;
        offerOldTail(oldTailAfter, "at restart publication");
        download.cancel(oldId);
        QMetaObject::invokeMethod(&download, [&] {
            download.cancel(oldId);
            ++queuedStaleCancels;
        }, Qt::QueuedConnection);
    });
    QCOMPARE(restartSocket->write(restartTail), restartTail.size());
    restartSocket->disconnectFromHost();
    QVERIFY(waitForDownloadEvent([&] { return saved.size() == 1 && queuedStaleCancels == 2; }));
    QCOMPARE(saved.first().first().toString(), target);
    QCOMPARE(readFile(target), restartPrefix + restartTail);
    QCOMPARE(cancelled.size(), 1);
    QVERIFY(failed.isEmpty());
    QCOMPARE(download.activeDownloads(), QVariantList{parallelJob});
    QCOMPARE(parallelSocket->state(), QAbstractSocket::ConnectedState);
    QVERIFY(!QFileInfo::exists(parallelTarget));
    QVERIFY(downloadTemporaryFiles(target).isEmpty());

    const auto beforeStale = changed.size();
    download.cancel(oldId);
    download.cancel(restartId);
    QCOMPARE(changed.size(), beforeStale);
    QCOMPARE(download.activeDownloads(), QVariantList{parallelJob});
    QCOMPARE(parallelSocket->write(parallelTail), parallelTail.size());
    parallelSocket->disconnectFromHost();
    QVERIFY(waitForDownloadEvent([&] { return saved.size() == 2; }));
    QCOMPARE(saved.at(1).first().toString(), parallelTarget);
    QCOMPARE(readFile(parallelTarget), parallelPrefix + parallelTail);
    QVERIFY(download.activeDownloads().isEmpty());
    QCOMPARE(cancelled.size(), 1);
    QVERIFY(failed.isEmpty());

    // A genuine truncated response is failure, not cancellation or success.
    download.start(url(QStringLiteral("/failure")), failureTarget, LinkDownload::Destination::NewFile);
    QVERIFY(waitForDownloadEvent([&] { return responses.contains("/failure"); }));
    QTcpSocket *failureSocket = responses.value("/failure");
    QVERIFY(sendPrefix(failureSocket, QByteArrayLiteral("truncated"), 1024));
    failureSocket->disconnectFromHost();
    QVERIFY(waitForDownloadEvent([&] { return failed.size() == 1; }));
    QVERIFY(!failed.first().first().toString().isEmpty());
    QVERIFY(download.activeDownloads().isEmpty());
    QVERIFY(!QFileInfo::exists(failureTarget));
    QVERIFY(waitForDownloadEvent([&] {
        return restartSocket->state() == QAbstractSocket::UnconnectedState
            && parallelSocket->state() == QAbstractSocket::UnconnectedState
            && failureSocket->state() == QAbstractSocket::UnconnectedState;
    }));
    QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
    QCoreApplication::processEvents(QEventLoop::AllEvents);
    const auto terminalChanges = changed.size();
    download.cancel(oldId);
    download.cancel(oldId);
    download.cancel(restartId);
    download.cancel(parallelId);
    QCoreApplication::processEvents(QEventLoop::AllEvents);
    QCOMPARE(changed.size(), terminalChanges);
    QCOMPARE(cancelled.size(), 1);
    QCOMPARE(cancelled.first().first().toString(), target);
    QCOMPARE(saved.size(), 2);
    QCOMPARE(saved.at(0).first().toString(), target);
    QCOMPARE(saved.at(1).first().toString(), parallelTarget);
    QCOMPARE(failed.size(), 1);
    QCOMPARE(readFile(target), restartPrefix + restartTail);
    QCOMPARE(readFile(parallelTarget), parallelPrefix + parallelTail);
    QVERIFY(downloadTemporaryFiles(target).isEmpty());
    QVERIFY(downloadTemporaryFiles(parallelTarget).isEmpty());
    QVERIFY(downloadTemporaryFiles(failureTarget).isEmpty());
    const QDir::Filters entries = QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot;
    QCOMPARE(QDir(directory.path()).entryList(entries), QStringList{QStringLiteral("download.bin")});
    QCOMPARE(QDir(parallelDirectory.path()).entryList(entries), QStringList{QStringLiteral("parallel.bin")});
    QVERIFY(QDir(failureDirectory.path()).entryList(entries).isEmpty());
    QCOMPARE(requests, (QHash<QByteArray, int>{{"/old", 1}, {"/parallel", 1}, {"/restart", 1}, {"/failure", 1}}));
    QCOMPARE(connections, 4);
}

void DeskTest::emptyBinaryOriginalRoundTrips()
{
    QTemporaryDir directory;
    const QVariantMap empty{{QStringLiteral("data"), QByteArray()},
                            {QStringLiteral("mime"), QStringLiteral("application/octet-stream")},
                            {QStringLiteral("name"), QStringLiteral("empty.bin")}};
    PortalTestStore store(directory.path());
    const QStringList ids = store.stageAndWait({empty});
    QCOMPARE(ids.size(), 1);
    QVERIFY(store.prepareAndWait(ids.first()));
    QVERIFY(QFileInfo::exists(store.item(ids.first()).value(QStringLiteral("url")).toUrl().toLocalFile()));
    PortalTestStore restored(directory.path());
    QVERIFY(restored.prepareAndWait(ids.first()));
    QSignalSpy drafts(&restored, &DeskStore::askRequested);
    QVERIFY(!restored.askItems(ids)); // A factory action, not an explicit chat attachment selection.
    QVERIFY(drafts.isEmpty());
    std::unique_ptr<QMimeData> original(restored.createMimeData(ids.first()));
    QVERIFY(original);
    QCOMPARE(original->urls().size(), 1);
    QCOMPARE(QFileInfo(original->urls().first().toLocalFile()).size(), 0);
    QCOMPARE(readFile(original->urls().first().toLocalFile()), QByteArray());
}

void DeskTest::unknownFactoryActionsStayLocal_data()
{
    QTest::addColumn<QString>("mime");
    QTest::newRow("explicit-unregistered-pdf") << QStringLiteral("application/x-gxde-unregistered");
    QTest::newRow("unregistered-text-is-not-previewable") << QStringLiteral("text/x-gxde-unregistered");
}

void DeskTest::unknownFactoryActionsStayLocal()
{
    QFETCH(QString, mime);
    QTemporaryDir directory;
    QVERIFY(directory.isValid());
    const QVariantMap file{{"name", "report.pdf"}, {"mime", mime}, {"data", QByteArray::fromHex("040006")}};
    PortalTestStore store(directory.path());
    const auto ids = store.stageAndWait({file, textAttachment(QStringLiteral("普通草稿"))});
    QCOMPARE(ids.size(), 2);
    QVERIFY(store.prepareAndWait(ids.first()));
    auto actions = store.actionsFor(ids.first());
    QStringList allowed;
    for (const auto &action : actions) {
        const auto value = action.toMap();
        if (value.value("enabled").toBool()) allowed << value.value("id").toString();
    }
    QCOMPARE(allowed, (QStringList{"inspect_file", "save_as"}));
    QSignalSpy results(&store, &DeskStore::textResult), drafts(&store, &DeskStore::askRequested), opened(&store, &DeskStore::openExternalRequested);
    QSignalSpy todoDrafts(&store, &DeskStore::todoRequested);
    QVERIFY(store.runAction(ids.first(), "inspect_file"));
    QCOMPARE(results.size(), 1);
    const auto info = results.first().at(1).toString();
    QVERIFY(info.contains(QStringLiteral("MIME：") + mime + u'\n'));
    QVERIFY(info.contains(QStringLiteral("SHA-256：5b28665da165e82503fceefb99dd9857f7c30d2f7222382ae153a4845b7c83d4")));
    QVERIFY(info.endsWith(QStringLiteral("：040006")));
    QVERIFY(store.previewItem(ids.first()).isEmpty());
    QVERIFY(!store.openConfirmedLocalItem(ids.first()));
    for (const auto &action : {"open", "copy_path", "ask", "translate", "summarize", "ocr", "describe", "segment", "extract_links", "todo"})
        QVERIFY(!store.runAction(ids.first(), action));
    QVERIFY(!store.askItems(ids));
    QVERIFY(!store.runActions(ids, "summarize"));
    const auto before = store.items();
    QVERIFY(!store.applyToAttachments("ask", {textAttachment(QStringLiteral("批量拒绝时不得暂存")), file}));
    QCOMPARE(store.items(), before);
    QVERIFY(drafts.isEmpty());
    QVERIFY(opened.isEmpty());
    QVERIFY(todoDrafts.isEmpty());
}

void DeskTest::originalExportIsVerifiedAndExclusive()
{
    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    const QByteArray a(131107, 'a'), b(131107, 'b');
    const auto seed = [&](const QString &name, const QByteArray &bytes) {
        QFile f(dir.filePath(name));
        return f.open(QIODevice::WriteOnly | QIODevice::NewOnly) && f.write(bytes) == bytes.size() && f.flush();
    };
    QVERIFY(seed("a", a));
    QVERIFY(seed("b", b));
    QVERIFY(QDir(dir.path()).mkdir("out"));
    const QDir out(dir.filePath("out"));
    const auto target = QUrl::fromLocalFile(out.filePath("one-copy"));
    FactoryFile::Info first, second;
    QString error;
    QVERIFY2(FactoryFile::inspect(dir.filePath("a"), {}, first, error), qPrintable(error));
    QCOMPARE(first.head, a.first(32));
    QVERIFY2(FactoryFile::inspect(dir.filePath("b"), {}, second, error), qPrintable(error));
    QSemaphore ready, start;
    auto writer = [&](QString name, QString hash) {
        QString reason;
        ready.release(); start.acquire();
        return FactoryFile::saveAs(dir.filePath(name), hash, target, reason);
    };
    auto one = std::async(std::launch::async, writer, QStringLiteral("a"), first.sha256);
    auto two = std::async(std::launch::async, writer, QStringLiteral("b"), second.sha256);
    ready.acquire(2); start.release(2);
    const bool wonA = one.get(), wonB = two.get();
    QVERIFY(wonA != wonB);
    QCOMPARE(readFile(target.toLocalFile()), wonA ? a : b);
    QVERIFY(!FactoryFile::saveAs(dir.filePath("a"), first.sha256, QUrl::fromLocalFile(dir.filePath("a")), error));
    QCOMPARE(readFile(dir.filePath("a")), a);
    QFile changed(dir.filePath("a"));
    QVERIFY(changed.open(QIODevice::ReadWrite) && changed.seek(a.size() - 1) && changed.write("x", 1) == 1);
    changed.close();
    FactoryFile::Info damaged;
    QVERIFY(!FactoryFile::inspect(changed.fileName(), first.sha256, damaged, error));
    const auto refused = QUrl::fromLocalFile(out.filePath("not-published"));
    QVERIFY(!FactoryFile::saveAs(changed.fileName(), first.sha256, refused, error));
    QVERIFY(!FactoryFile::saveAs(dir.path(), {}, refused, error));
    QVERIFY(!FactoryFile::saveAs(dir.filePath("b"), second.sha256, QUrl("https://example.invalid/save"), error));
    QCOMPARE(out.entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot), QStringList{"one-copy"});
#ifdef Q_OS_UNIX
    const auto link = out.filePath("dangling");
    QVERIFY(QFile::link(dir.filePath("absent"), link));
    QVERIFY(!FactoryFile::saveAs(dir.filePath("b"), second.sha256, QUrl::fromLocalFile(link), error));
    QVERIFY(QFileInfo(link).isSymLink() && !QFileInfo::exists(dir.filePath("absent")));
#endif
}

void DeskTest::windowStatePersistsWithoutTodoRows()
{
    QTemporaryDir directory;
    const QVariantMap geometry{{QStringLiteral("x"), -100}, {QStringLiteral("y"), 200},
                               {QStringLiteral("width"), 320}, {QStringLiteral("height"), 144}};
    {
        DeskStore store(directory.path());
        store.setTodoOnTop(false);
        QVERIFY(store.saveTodoGeometry(geometry));
    }
    DeskStore restored(directory.path());
    QVERIFY(restored.error().isEmpty());
    QVERIFY(restored.items().isEmpty());
    QVERIFY(!restored.todoOnTop());
    QCOMPARE(restored.todoGeometry(), geometry);
    const QJsonObject saved = QJsonDocument::fromJson(readFile(directory.filePath(QStringLiteral("desk.json")))).object();
    QVERIFY(!saved.contains(QStringLiteral("todos")));
}

void DeskTest::capacityNeverEvictsExistingContent()
{
    QTemporaryDir directory;
    PortalTestStore store(directory.path());
    QVariantList attachments;
    for (int i = 0; i < store.maximumItems(); ++i)
        attachments.append(textAttachment(QStringLiteral("original-%1").arg(i)));
    const QStringList ids = store.stageAndWait(attachments);
    QCOMPARE(ids.size(), store.maximumItems());
    QVERIFY(store.pinAndWait(ids.first(), true));
    const QVariantList before = store.items();
    QSignalSpy staged(&store, &DeskStore::attachmentsStaged);
    QSignalSpy failed(&store, &DeskStore::attachmentsStageFailed);
    QVERIFY(store.stageAndWait({textAttachment(QStringLiteral("one too many"))}).isEmpty());
    QCOMPARE(staged.size(), 0);
    QCOMPARE(failed.size(), 1);
    store.refreshAndWait();
    QTRY_VERIFY(store.portalReady() && !store.portalBusy());
    QCOMPARE(store.items(), before);
    QCOMPARE(store.stageAndWait({attachments.last()}), QStringList{ids.last()});
    QVERIFY(store.item(ids.first()).value(QStringLiteral("pinned")).toBool());
    PortalTestStore restored(directory.path());
    QCOMPARE(restored.items().size(), store.maximumItems());
    QVERIFY(!restored.item(ids.first()).isEmpty());
}

int main(int argc, char **argv)
{
    QTemporaryDir environment;
    if (!environment.isValid()) return 1;
    for (const char *name : {"HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                             "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_DIRS"}) {
        const QString path = environment.filePath(QString::fromLatin1(name));
        if (!QDir().mkpath(path) || !QFile::setPermissions(path, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner))
            return 1;
        qputenv(name, path.toUtf8());
    }
    for (const char *name : {"DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "GXDE_DSH_LAUNCH_URL"})
        qunsetenv(name);
    const QByteArray privateBus = ("unix:path=" + environment.filePath("bus")).toUtf8();
    qputenv("DBUS_SESSION_BUS_ADDRESS", privateBus);
    qputenv("DBUS_SYSTEM_BUS_ADDRESS", privateBus);
    qputenv("QT_QPA_PLATFORM", "offscreen");
    qputenv("QT_QUICK_BACKEND", "software");
    qputenv("QT_QUICK_CONTROLS_STYLE", "Fusion");
    QSettings::setDefaultFormat(QSettings::IniFormat);
    for (auto scope : {QSettings::UserScope, QSettings::SystemScope})
        QSettings::setPath(QSettings::IniFormat, scope, qEnvironmentVariable("XDG_CONFIG_HOME"));
    QApplication app(argc, argv);
    // Accidental Qt network requests cannot reach a real remote endpoint.
    QNetworkProxy::setApplicationProxy(QNetworkProxy(QNetworkProxy::HttpProxy, QStringLiteral("127.0.0.1"), 0));
    DeskTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "tst_desk.moc"
