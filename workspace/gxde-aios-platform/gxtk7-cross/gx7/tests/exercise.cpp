#include "checks.h"

#include <QColor>
#include <QFileInfo>
#include <QGuiApplication>
#include <QImage>
#include <QJsonDocument>
#include <QMetaMethod>
#include <QProcess>
#include <QQmlContext>
#include <QQuickItem>
#include <QQuickWindow>
#include <QSettings>
#include <QSignalSpy>
#include <QStandardPaths>
#include <utility>

namespace gx7test {
namespace {
QObject *objectProperty(QObject *object, const char *name)
{
    return object->property(name).value<QObject *>();
}

bool hasQmlClass(QObject *object, const QString &name)
{
    for (auto meta = object->metaObject(); meta; meta = meta->superClass()) {
        if (QString::fromLatin1(meta->className()).startsWith(name + "_QMLTYPE_"))
            return true;
    }
    return false;
}

QQuickItem *findItem(QQuickItem *root, const std::function<bool(QQuickItem *)> &predicate)
{
    if (predicate(root))
        return root;
    for (auto *child : root->childItems()) {
        if (auto *found = findItem(child, predicate))
            return found;
    }
    return nullptr;
}

bool visible(QQuickItem *item)
{
    if (!item || !item->window() || !item->window()->isExposed() || !item->isVisible()
        || item->width() <= 0 || item->height() <= 0)
        return false;
    const QPointF center = item->mapToScene(QPointF(item->width() / 2, item->height() / 2));
    if (!QRectF(QPointF(), item->window()->size()).contains(center))
        return false;
    for (auto *ancestor = item; ancestor; ancestor = ancestor->parentItem()) {
        if (ancestor->opacity() <= 0 || (ancestor->clip()
            && !ancestor->boundingRect().contains(ancestor->mapFromScene(center))))
            return false;
    }
    return true;
}

QQuickItem *named(QQuickWindow *window, const QString &name, Report &report)
{
    auto *item = findItem(window->contentItem(), [&](QQuickItem *candidate) {
        return candidate->objectName() == name;
    });
    report.require(item && visible(item), "visible-control-" + name,
                   "Control must be exposed, have positive geometry and lie inside its clipping ancestors");
    return item;
}

QJsonObject geometry(QWindow *window)
{
    return {{"x", window->x()}, {"y", window->y()}, {"width", window->width()},
            {"height", window->height()}, {"dpr", window->devicePixelRatio()},
            {"visibility", int(window->visibility())}};
}

class Input {
public:
    explicit Input(Report &report) : report_(report)
    {
#ifdef Q_OS_LINUX
        if (qEnvironmentVariable("GX7_PRIVATE_WM") == "openbox") {
            xdotool_ = QStandardPaths::findExecutable("xdotool");
            report_.require(!xdotool_.isEmpty(), "private-native-input-tool", "Private Openbox session requires xdotool");
        }
#endif
        report_.data.insert("inputDelivery", native() ? "XTest through xdotool, owned private Xvfb/Openbox only"
                                                     : "QtTest events delivered to consumer windows; native hit tests not established");
    }

    bool native() const { return !xdotool_.isEmpty(); }

    QString run(const QString &executable, const QStringList &arguments)
    {
        QProcess process;
        process.start(executable, arguments);
        report_.require(process.waitForStarted(1000), "native-input-start", process.errorString());
        const bool finished = eventually([&] { return process.state() == QProcess::NotRunning; }, 6000);
        if (!finished) {
            process.kill();
            process.waitForFinished(1000);
        }
        const QString output = QString::fromLocal8Bit(process.readAllStandardOutput());
        const QString error = QString::fromLocal8Bit(process.readAllStandardError());
        report_.require(finished && process.exitStatus() == QProcess::NormalExit && process.exitCode() == 0,
                        "private-native-command", executable + " " + arguments.join(' '), {{"stderr", error}});
        return output;
    }

    bool activate(QQuickWindow *window)
    {
        window->raise();
        window->requestActivate();
        if (native())
            run(xdotool_, {"windowactivate", "--sync", QString::number(qulonglong(window->winId()))});
        return eventually([&] { return window->isActive(); });
    }

    void click(QQuickItem *item)
    {
        report_.require(visible(item) && item->isEnabled(), "click-visible-enabled-control", item->objectName());
        auto *window = item->window();
        const QPoint point = item->mapToScene(QPointF(item->width() / 2, item->height() / 2)).toPoint();
        if (native()) {
            const QPoint global = window->mapToGlobal(point);
            run(xdotool_, {"mousemove", QString::number(global.x()), QString::number(global.y()),
                           "click", "1"});
        } else {
            QTest::mouseClick(window, Qt::LeftButton, Qt::NoModifier, point);
        }
    }

    void escape(QQuickWindow *window)
    {
        if (native())
            run(xdotool_, {"key", "--clearmodifiers", "Escape"});
        else
            QTest::keyClick(window, Qt::Key_Escape);
    }

    void drag(QQuickWindow *window, const QPoint &point, const QPoint &delta)
    {
        report_.require(native(), "native-drag-prerequisite", "A real private X11 event path is required");
        const QPoint start = window->mapToGlobal(point);
        const QPoint intermediate = start + QPoint(12, 8);
        const QPoint end = start + delta;
        run(xdotool_, {"mousemove", QString::number(start.x()), QString::number(start.y()),
                       "mousedown", "1", "sleep", "0.08",
                       "mousemove", QString::number(intermediate.x()), QString::number(intermediate.y()), "sleep", "0.08",
                       "mousemove", QString::number(end.x()), QString::number(end.y()), "sleep", "0.12", "mouseup", "1"});
    }

private:
    Report &report_;
    QString xdotool_;
};

QImage capture(QQuickWindow *window, const QString &label, Report &report)
{
    QSignalSpy rendered(window, &QQuickWindow::frameSwapped);
    window->update();
    report.require(eventually([&] { return !rendered.isEmpty(); }), "render-frame-" + label,
                   "A live scene-graph frame must complete before capture");
    const QImage image = window->grabWindow();
    report.require(!image.isNull(), "capture-client-content-" + label, "Actual QQuickWindow client content, not an OS compositor capture");
    QString path;
    if (!report.evidenceFile.isEmpty()) {
        const QFileInfo evidence(report.evidenceFile);
        path = evidence.absolutePath() + '/' + evidence.completeBaseName() + '-' + label + ".png";
        report.require(image.save(path), "save-client-capture-" + label, path);
    }
    report.record("visible-frame-" + label, "pass", "Observed scene-graph output; no claim about compositor-owned decoration",
                  {{"path", path}, {"pixelWidth", image.width()}, {"pixelHeight", image.height()}, {"window", geometry(window)}});
    return image;
}

template<class... Args>
bool effectBoolean(QObject *effects, const char *method, Report &report, Args &&...args)
{
    bool result = false;
    report.require(QMetaObject::invokeMethod(effects, method, Qt::DirectConnection,
                                             qReturnArg(result), std::forward<Args>(args)...),
                   "invoke-effect-api", QString::fromLatin1(method));
    return result;
}

void nativeEffects(QObject *effects, QQuickWindow *main, QQuickWindow *dialog,
                   Input &input, Report &report, bool requested)
{
    const bool support = effectBoolean(effects, "isBlurSupported", report);
    const bool composition = effectBoolean(effects, "hasCompositing", report);
    report.data.insert("reportedNativeCapabilities", QJsonObject{{"blurSupported", support}, {"compositing", composition},
                       {"mainCompositorFrame", main->property("compositorFrame").toBool()},
                       {"dialogCompositorFrame", dialog->property("compositorFrame").toBool()},
                       {"evidence", "API-reported only; not visual/native certification"}});
    if (!requested) {
        report.record("native-effect-requests", "os-unverified", "Not requested; use --probe-effects to exercise only test-owned windows");
        return;
    }

    QWindow *nullWindow = nullptr;
    const QRectF region(12, 12, 120, 80);
    report.require(!effectBoolean(effects, "setBlurBehind", report, Q_ARG(QWindow *, nullWindow), Q_ARG(QRectF, region), Q_ARG(int, 8))
                   && !effectBoolean(effects, "clearBlurBehind", report, Q_ARG(QWindow *, nullWindow))
                   && !effectBoolean(effects, "setNoTitleBar", report, Q_ARG(QWindow *, nullWindow), Q_ARG(bool, true))
                   && !effectBoolean(effects, "setWindowRadius", report, Q_ARG(QWindow *, nullWindow), Q_ARG(int, 8))
                   && !effectBoolean(effects, "setWindowMargins", report, Q_ARG(QWindow *, nullWindow),
                                     Q_ARG(int, 0), Q_ARG(int, 0), Q_ARG(int, 0), Q_ARG(int, 0)),
                   "null-window-effects-fail", "Null per-window requests must not become desktop/global effects");
    const QString xprop = input.native() ? QStandardPaths::findExecutable("xprop") : QString();
    const QStringList atoms{"_KDE_NET_WM_BLUR_BEHIND_REGION", "_DEEPIN_BLUR_REGION_ROUNDED", "_DEEPIN_NO_TITLEBAR", "_NET_WM_WINDOW_OPACITY"};
    const QStringList mainQuery = QStringList{"-id", QString::number(qulonglong(main->winId()))} + atoms;
    const QString before = xprop.isEmpty() ? QString() : input.run(xprop, mainQuery);
    QWindow *target = dialog;
    const bool applied = effectBoolean(effects, "setBlurBehind", report, Q_ARG(QWindow *, target), Q_ARG(QRectF, region), Q_ARG(int, 8));
    const bool cleared = effectBoolean(effects, "clearBlurBehind", report, Q_ARG(QWindow *, target));
    const bool frame = effectBoolean(effects, "setNoTitleBar", report, Q_ARG(QWindow *, target), Q_ARG(bool, true));
    const bool radius = effectBoolean(effects, "setWindowRadius", report, Q_ARG(QWindow *, target), Q_ARG(int, 8));
    const bool margins = effectBoolean(effects, "setWindowMargins", report, Q_ARG(QWindow *, target),
                                       Q_ARG(int, 0), Q_ARG(int, 0), Q_ARG(int, 0), Q_ARG(int, 0));
    report.record("scoped-native-api-results", "os-unverified", "Actual returned results; even true does not prove compositor appearance or precision",
                  {{"targetWindow", QString::number(qulonglong(dialog->winId()))}, {"setBlurBehind", applied},
                   {"clearBlurBehind", cleared}, {"setNoTitleBar", frame}, {"setWindowRadius", radius}, {"setWindowMargins", margins}});
    if (applied && !xprop.isEmpty()) {
        report.require(input.run(xprop, mainQuery) == before, "other-window-x11-properties-unchanged",
                       "Only the listed X11 properties on the non-target main window were observed; this is not proof of visual effect isolation",
                       {{"properties", QJsonArray::fromStringList(atoms)}});
    } else {
        report.record("other-window-native-scope", "os-unverified", "No accepted effect plus inspectable native property path on this host");
    }
    report.record("popup-offset-native-position", "os-unverified",
                  "Void setPopupOffset API is inventoried but not certified without a supported native popup-position observation");
}

void checkTitlebarWindowManager(QQuickWindow *window, QQuickItem *titlebar, Input &input, Report &report)
{
    if (!input.native()) {
        for (const auto &name : {"native-titlebar-drag", "native-edge-resize", "native-maximize-restore", "native-minimize"})
            report.record(name, "os-unverified", "Requires the owned private Xvfb/Openbox/XTest session; Qt-delivered events are not native evidence");
        return;
    }
    report.require(input.activate(window), "native-main-activation", "Private WM activated the actual consumer window");
    const QPoint oldPosition = window->position();
    const QPoint titlePoint = titlebar->mapToScene(QPointF(42, titlebar->height() / 2)).toPoint();
    input.drag(window, titlePoint, QPoint(78, 52));
    report.require(eventually([&] { return (window->position() - oldPosition).manhattanLength() >= 30; }),
                   "native-titlebar-drag", "XTest drag on the genuine titlebar moved the WM-managed window", {{"after", geometry(window)}});
    const QSize oldSize = window->size();
    input.drag(window, QPoint(window->width() - 2, window->height() - 2), QPoint(64, 44));
    report.require(eventually([&] { return window->width() >= oldSize.width() + 20 && window->height() >= oldSize.height() + 15; }),
                   "native-edge-resize", "Real edge input changed both native window dimensions", {{"after", geometry(window)}});
    const QSize normalSize = window->size();
    auto *maximize = qobject_cast<QQuickItem *>(objectProperty(titlebar, "maximizeButton"));
    input.click(maximize);
    report.require(eventually([&] { return window->visibility() == QWindow::Maximized && window->width() > normalSize.width(); }),
                   "native-maximize", "Genuine CSD maximize button produced WM maximize state and geometry");
    input.click(maximize);
    report.require(eventually([&] { return window->visibility() == QWindow::Windowed && window->size() == normalSize; }),
                   "native-maximize-restore", "Genuine CSD restore button restored prior geometry");
    input.click(qobject_cast<QQuickItem *>(objectProperty(titlebar, "minimizeButton")));
    report.require(eventually([&] { return window->visibility() == QWindow::Minimized && !window->isExposed(); }),
                   "native-minimize", "Genuine CSD minimize button hid the native client surface");
    // Recovery is setup for subsequent checks, not evidence of a restore click.
    window->showNormal();
    report.require(input.activate(window) && QTest::qWaitForWindowExposed(window),
                   "recover-after-minimize", "Restored the test-owned window for the final close-button check");
}

void exerciseAppearance(QQmlEngine &engine, Input &input, QObject *theme, Report &report, bool probeEffects)
{
    QQmlComponent component(&engine, QUrl("qrc:/gx7/window/AppearanceWindow.qml"));
    std::unique_ptr<QObject> owner(component.create());
    auto *window = qobject_cast<QQuickWindow *>(owner.get());
    report.require(window && QTest::qWaitForWindowExposed(window), "appearance-window", componentErrors(component));
    auto *agent = objectProperty(window, "windowAgent");
    report.require(agent && eventually([&] { return agent->property("ready").toBool(); }) && input.activate(window),
                   "appearance-agent", "QWindowKit attached to the exposed GXMainWindow");

    const auto background = [&](const QString &mode, bool dark) {
        input.click(named(window, "theme-" + mode, report));
        report.require(eventually([&] { return !theme->property("followSystem").toBool()
                       && theme->property("isDark").toBool() == dark; }), "appearance-" + mode,
                       "The radio button selects a local theme");
        const QImage image = capture(window, "appearance-" + mode, report);
        const QRectF frame = window->property("frameRect").toRectF();
        const QPointF point(frame.left() + 14, frame.center().y());
        return image.pixelColor((point * window->devicePixelRatio()).toPoint()).lightness();
    };
    const int light = background("light", false);
    const int dark = background("dark", true);
    report.require(light > dark + 80, "appearance-frame-repaint", "The frame fill itself changed, not just the selection");
    input.click(named(window, "theme-follow", report));
    report.require(eventually([&] { return theme->property("followSystem").toBool()
                   && theme->property("isDark").toBool() == theme->property("systemDark").toBool(); }),
                   "appearance-follow", "The window resumes the system theme");

    if (probeEffects) {
        auto *glass = named(window, "window-blur", report);
        auto *corners = named(window, "small-corners", report);
        input.click(glass);
        report.require(eventually([&] { return window->property("enableBlurWindow").toBool(); }),
                       "appearance-request-blur", "Requested blur on this window only");
        input.click(corners);
        report.require(eventually([&] { return window->property("windowRadius").toInt() == 8; }),
                       "appearance-small-radius", "Explicitly requested the smaller frame");
        input.click(glass);
        input.click(corners);
        report.require(eventually([&] { return !window->property("enableBlurWindow").toBool()
                       && !window->property("blurActive").toBool() && window->property("windowRadius").toInt() == 12; }),
                       "appearance-clear-blur", "Returned to opaque GXTK7 decoration, including after a declined request");
    }
    window->close();
}
} // namespace

void exercise(QQmlEngine &engine, const QString &settingsFile, Report &report,
              bool probeEffects, bool interactive)
{
    engine.rootContext()->setContextProperty("consumerSettingsFile", QUrl::fromLocalFile(settingsFile));
    QQmlComponent component(&engine, QUrl("qrc:/gx7/tests/Consumer.qml"));
    eventually([&] { return component.status() != QQmlComponent::Loading; });
    report.require(component.isReady(), "consumer-qml-load", componentErrors(component));
    std::unique_ptr<QObject> owner(component.create());
    report.require(bool(owner), "consumer-create", componentErrors(component));
    auto *window = qobject_cast<QQuickWindow *>(owner.get());
    report.require(window && hasQmlClass(window, "GXMainWindow"), "genuine-main-window",
                   "Consumer inherits the installed GXMainWindow rather than reproducing it");
    window->setPosition(90, 70);
    report.require(QTest::qWaitForWindowExposed(window), "main-window-exposed", "Actual native surface became exposed");
    auto *titlebar = qobject_cast<QQuickItem *>(objectProperty(window, "titlebar"));
    auto *agent = objectProperty(window, "windowAgent");
    report.require(titlebar && hasQmlClass(titlebar, "GXTitleBar") && visible(titlebar),
                   "genuine-titlebar-visible", "The upstream titlebar is part of the visible main window");
    report.require(agent && eventually([&] { return agent->property("ready").toBool(); }),
                   "genuine-qwindowkit-agent-ready", "GXWindowAgent reported successful setup; this alone does not prove native hit testing");
    for (const auto *name : {"optionButton", "minimizeButton", "maximizeButton", "closeButton"}) {
        auto *button = qobject_cast<QQuickItem *>(objectProperty(titlebar, name));
        report.require(button && visible(button), "genuine-csd-control-visible", QString::fromLatin1(name),
                       {{"objectName", button ? button->objectName() : QString()}});
        auto *image = qobject_cast<QQuickItem *>(objectProperty(button, "contentItem"));
        report.require(image && visible(image)
                       && eventually([&] { return image->property("status").toInt() == 1; })
                       && image->property("source").toUrl().toString().startsWith(
                           "qrc:/qt-project.org/imports/QtQuick/Controls/Gxde/assets/"),
                       "genuine-csd-asset-decoded", "The visible CSD glyph is a decoded image from the genuine embedded assets",
                       {{"button", QString::fromLatin1(name)},
                        {"source", image ? image->property("source").toUrl().toString() : QString()}});
    }
    auto *settings = qobject_cast<QQuickWindow *>(objectProperty(window, "settingsDialog"));
    auto *modal = qobject_cast<QQuickWindow *>(objectProperty(window, "abstractDialog"));
    auto *theme = objectProperty(window, "theme");
    auto *palette = objectProperty(window, "paletteObject");
    auto *effects = objectProperty(window, "effects");
    report.require(settings && modal && theme && palette && effects, "consumer-public-object-bindings", "Genuine dialog and singleton references resolve");
    report.require(hasQmlClass(settings, "GXSettingsDialog") && hasQmlClass(modal, "GXAbstractDialog"),
                   "genuine-dialog-types", "Installed dialog implementations, not consumer replicas");
    Input input(report);

    if (interactive) {
        report.record("interactive-consumer", "os-unverified", "Displayed for native manual observation; no automated behavior claim");
        QObject::connect(window, &QWindow::visibleChanged, &engine, [&](bool shown) {
            if (!shown) QCoreApplication::quit();
        });
        QCoreApplication::exec();
        return;
    }

    input.activate(window);
    const QPoint beforeHitTest = window->position();
    const int titleClicks = window->property("titleClicks").toInt();
    input.click(named(window, "title-action", report));
    report.require(eventually([&] { return window->property("titleClicks").toInt() == titleClicks + 1; })
                   && window->position() == beforeHitTest, "titlebar-interactive-item",
                   input.native() ? "Native input reached the custom titlebar control without moving the window"
                                  : "Qt-delivered input reached the custom control; native hit-test exclusion is unverified");
    auto *menu = objectProperty(titlebar, "currentMenu");
    report.require(menu != nullptr, "genuine-titlebar-menu", "Public titlebar menu resolves");
    input.click(qobject_cast<QQuickItem *>(objectProperty(titlebar, "optionButton")));
    report.require(eventually([&] { return menu->property("opened").toBool(); }),
                   "titlebar-option-menu-open", "The genuine option button opened the genuine menu");
    auto *menuWindow = qobject_cast<QQuickWindow *>(QGuiApplication::focusWindow());
    input.escape(menuWindow ? menuWindow : window);
    report.require(eventually([&] { return !menu->property("opened").toBool(); }),
                   "titlebar-menu-escape", "Escape closed the opened option menu");

    input.click(named(window, "theme-light", report));
    report.require(eventually([&] { return !theme->property("isDark").toBool() && !theme->property("followSystem").toBool(); }),
                   "explicit-light-theme", "The visible light control disables follow-system and selects light");
    const QColor light = palette->property("window").value<QColor>();
    const QImage lightImage = capture(window, "main-light", report);
    input.click(named(window, "theme-dark", report));
    report.require(eventually([&] { return theme->property("isDark").toBool() && !theme->property("followSystem").toBool()
                       && palette->property("window").value<QColor>() != light; }),
                   "explicit-dark-theme", "The visible dark control changes the shared palette and disables follow-system");
    const QImage darkImage = capture(window, "main-dark", report);
    report.require(lightImage != darkImage, "theme-visible-render-change", "Client rendering changes as well as singleton state");
    input.click(named(window, "theme-follow", report));
    report.require(eventually([&] { return theme->property("followSystem").toBool()
                       && theme->property("isDark").toBool() == theme->property("systemDark").toBool(); }),
                   "follow-system-theme", "Following resumes and applies the currently reported system preference");
    report.record("external-system-appearance-transition", "os-unverified", "No host appearance setting is changed; asynchronous OS appearance delivery is not certified");

    input.click(named(window, "open-settings", report));
    report.require(QTest::qWaitForWindowExposed(settings) && settings->modality() == Qt::WindowModal
                   && settings->transientParent() == window, "settings-window-modal-parent",
                   "The genuine settings dialog is a separate, exposed, window-modal child of the main window");
    auto *checkBox = findItem(settings->contentItem(), [](QQuickItem *item) {
        return hasQmlClass(item, "CheckBox") && item->property("text").toString() == "Consumer preference";
    });
    report.require(checkBox && visible(checkBox) && !checkBox->property("checked").toBool(),
                   "settings-genuine-editor", "The settings JSON created a visible genuine checkbox editor with its specified value");
    const int changes = window->property("settingsChanges").toInt();
    input.click(checkBox);
    report.require(eventually([&] { return window->property("preference").toBool()
                   && window->property("settingsChanges").toInt() == changes + 1; }),
                   "settings-control-to-value", "Clicking the generated editor changes the public value and emits one option change");
    auto *store = objectProperty(window, "settingsStore");
    report.require(store && QMetaObject::invokeMethod(store, "sync"), "settings-backend-sync", "Sync only the test-owned INI file");
    {
        QSettings saved(settingsFile, QSettings::IniFormat);
        report.require(saved.value("consumer.view.enabled").toBool(), "settings-change-persisted", "The generated editor writes through the real QtCore Settings backend");
    }
    capture(settings, "settings-changed", report);
    auto *restore = findItem(settings->contentItem(), [](QQuickItem *item) {
        return hasQmlClass(item, "Button") && item->property("text").toString() == "Restore Defaults";
    });
    report.require(restore && visible(restore), "settings-restore-visible", "The upstream Restore Defaults button is visible");
    input.click(restore);
    report.require(eventually([&] { return !window->property("preference").toBool() && !checkBox->property("checked").toBool(); }),
                   "settings-restore-defaults", "The genuine restore button updates both the stored value and the generated editor");
    report.require(QMetaObject::invokeMethod(store, "sync"), "settings-restore-sync", "Flush restored test-owned state");
    {
        QSettings saved(settingsFile, QSettings::IniFormat);
        report.require(saved.contains("consumer.view.enabled") && !saved.value("consumer.view.enabled").toBool(),
                       "settings-restore-persisted", "Restored defaults reach the real backend, not just UI state");
    }
    report.require(input.activate(settings), "settings-dialog-activation", "Actual settings window acquired focus before Escape");
    input.escape(settings);
    report.require(eventually([&] { return !settings->isVisible(); }), "settings-modal-escape", "Escape closes the genuine settings window");

    input.activate(window);
    input.click(named(window, "open-modal", report));
    report.require(QTest::qWaitForWindowExposed(modal) && modal->modality() == Qt::WindowModal
                   && modal->transientParent() == window, "abstract-window-modal-parent",
                   "The actual GXAbstractDialog is exposed and modal to the correct parent");
    capture(modal, "abstract-modal", report);
    if (input.native()) {
        const int before = window->property("bodyClicks").toInt();
        auto *body = named(window, "body-action", report);
        const QPoint bodyGlobal = window->mapToGlobal(body->mapToScene(QPointF(body->width() / 2, body->height() / 2)).toPoint());
        report.require(!modal->geometry().contains(bodyGlobal), "modal-probe-not-occluded", "The probe point must be outside the modal window");
        input.click(body);
        QTest::qWait(100);
        report.require(window->property("bodyClicks").toInt() == before && modal->isVisible(),
                       "native-modal-parent-blocked", "Native input at an unoccluded parent control was blocked while the modal remained visible");
    } else {
        report.record("native-modal-parent-blocked", "os-unverified", "QtTest delivery may bypass native modality; no false-positive blocking assertion is made");
    }
    nativeEffects(effects, window, modal, input, report, probeEffects);
    report.require(input.activate(modal), "abstract-dialog-activation", "Actual modal window acquired focus before Escape");
    input.escape(modal);
    report.require(eventually([&] { return !modal->isVisible() && window->isVisible(); }),
                   "abstract-modal-escape", "Escape closes only the modal and leaves its parent alive");
    input.activate(window);
    const int beforeBody = window->property("bodyClicks").toInt();
    input.click(named(window, "body-action", report));
    report.require(eventually([&] { return window->property("bodyClicks").toInt() == beforeBody + 1; }),
                   "parent-input-restored", "The parent content works again after the modal closes");
    report.require(!window->property("blurActive").toBool() && !settings->property("blurActive").toBool()
                   && !modal->property("blurActive").toBool(), "no-unrequested-blur",
                   "The fixture does not enable unverified blur or display a fake enabled state");

    checkTitlebarWindowManager(window, titlebar, input, report);
    report.record("multi-screen-dpr-transition", "os-unverified", "Current screen/DPR is recorded; no physical multi-screen transition was observed");
    report.record("desktop-native-integration", "os-unverified", "Private Xvfb/Openbox evidence does not certify a real desktop, Windows/macOS snap UI, compositor shadows, precision blur or occlusion");
    input.click(qobject_cast<QQuickItem *>(objectProperty(titlebar, "closeButton")));
    report.require(eventually([&] { return !window->isVisible(); }), "genuine-csd-close", "The actual CSD close button closed the main window");
    exerciseAppearance(engine, input, theme, report, probeEffects);
}
} // namespace gx7test
