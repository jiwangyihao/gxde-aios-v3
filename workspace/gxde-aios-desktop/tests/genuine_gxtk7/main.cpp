#include <QCommandLineParser>
#include <QCryptographicHash>
#include <QFile>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickStyle>
#include <QSaveFile>
#include <QScreen>
#include <QTimer>
#include <QWindow>
#include <QtQml/qqml.h>
#include <bernese/window_geometry.h>

namespace {
QJsonObject geometry(const QRect &rect)
{
    return {{"x", rect.x()}, {"y", rect.y()}, {"width", rect.width()}, {"height", rect.height()}};
}

QJsonObject describe(QObject *object)
{
    QJsonArray classes;
    for (auto meta = object->metaObject(); meta; meta = meta->superClass())
        classes.append(QString::fromLatin1(meta->className()));
    auto *context = QQmlEngine::contextForObject(object);
    return {{"objectName", object->objectName()}, {"classes", classes},
            {"contextUrl", context ? context->baseUrl().toString() : QString()}};
}
} // namespace

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    QCoreApplication::setApplicationName("genuine-gxtk7-probe");
    QCoreApplication::setOrganizationName("GXDE-Genuine-Probe");
    QCommandLineParser parser;
    parser.setApplicationDescription("Original GXTK7 API consumer; use verify.py for private X11 evidence.");
    parser.addHelpOption();
    parser.addOption({"case", "Window to expose: main, settings, dialog", "case", "main"});
    parser.addOption({"theme", "GxdeTheme preference: system, light, dark", "theme", "light"});
    parser.addOption({"evidence", "Write observed API/resource/native-window evidence", "file"});
    parser.process(app);
    const QString caseName = parser.value("case");
    const QString theme = parser.value("theme");
    if (!QStringList{"main", "settings", "dialog"}.contains(caseName)
        || !QStringList{"system", "light", "dark"}.contains(theme)
        || !parser.isSet("evidence") || QGuiApplication::platformName() != "xcb") {
        qCritical("Expected --case main|settings|dialog --theme system|light|dark --evidence FILE on native xcb");
        return 2;
    }

    // The full URI is the upstream API. A hostile Basic/Fusion environment must
    // not replace it. Basic is still a legitimate internal dependency of GXTK7.
    QQuickStyle::setStyle(QStringLiteral("QtQuick.Controls.Gxde"));
    QQmlApplicationEngine engine;
    engine.rootContext()->setContextProperty("probeCase", caseName);
    engine.rootContext()->setContextProperty("probeTheme", theme);
    engine.load(QUrl(QStringLiteral("qrc:/probe/Probe.qml")));
    if (engine.rootObjects().isEmpty())
        return 3;
    QObject *root = engine.rootObjects().constFirst();
    const QString targetName = QStringLiteral("gx7-probe-") + caseName;

    QTimer capture;
    capture.setInterval(50);
    QObject::connect(&capture, &QTimer::timeout, &app, [&] {
        if (!root->property("probeReady").toBool())
            return;
        QWindow *target = nullptr;
        for (auto *window : QGuiApplication::allWindows()) {
            if (window->objectName() == targetName && window->isVisible() && window->isExposed())
                target = window;
        }
        if (!target)
            return;
        capture.stop();
        const auto state = QJsonDocument::fromJson(root->property("probeEvidence").toString().toUtf8()).object();
        if (!state.value("settingsRoundTrip").toBool()
            || (caseName == "settings" && !state.value("settingsOpened").toBool())
            || (caseName == "dialog" && !state.value("dialogOpened").toBool())
            || (theme != "system" && (state.value("isDark").toBool() != (theme == "dark")
                                       || state.value("followSystem").toBool()))) {
            qCritical("Genuine GXTK7 API round-trip failed");
            app.exit(4);
            return;
        }
        QJsonObject exports;
        for (const auto *name : {"GXMainWindow", "GXSettingsDialog", "GXAbstractDialog", "GxdeTheme",
                                 "GxdePalette", "Button", "Label", "TextField", "Switch"}) {
            const int type = qmlTypeId("QtQuick.Controls.Gxde", 1, 0, name);
            if (type < 0) {
                qCritical("Missing original GXTK7 export: %s", name);
                app.exit(5);
                return;
            }
            exports.insert(QString::fromLatin1(name), type);
        }
        QJsonObject resources;
        for (const auto *name : {"GXMainWindow", "GXSettingsDialog", "GXAbstractDialog", "GxdePalette",
                                 "Button", "Label", "TextField", "Switch"}) {
            const QString path = QStringLiteral(":/qt-project.org/imports/QtQuick/Controls/Gxde/")
                + QString::fromLatin1(name) + QStringLiteral(".qml");
            QFile file(path);
            if (!file.open(QIODevice::ReadOnly)) {
                qCritical("Original GXTK7 resource is missing: %s", qPrintable(path));
                app.exit(6);
                return;
            }
            QCryptographicHash hash(QCryptographicHash::Sha256);
            if (!hash.addData(&file)) {
                app.exit(6);
                return;
            }
            resources.insert(QString::fromLatin1(name), QJsonObject{
                {"path", path}, {"sha256", QString::fromLatin1(hash.result().toHex())}, {"size", file.size()}});
        }
        QJsonArray windows;
        for (auto *window : QGuiApplication::allWindows()) {
            if (!window->isVisible() || !window->isExposed())
                continue;
            auto record = describe(window);
            record.insert("xid", QStringLiteral("0x") + QString::number(window->winId(), 16));
            record.insert("title", window->title());
            record.insert("logicalGeometry", geometry(window->geometry()));
            // Real linked Bernese call, preventing --as-needed from removing it.
            record.insert("berneseNativeGeometry", geometry(bernese::window_utils::NativeWindowGeometry(window)));
            record.insert("devicePixelRatio", window->devicePixelRatio());
            record.insert("screen", window->screen()->name());
            windows.append(record);
        }
        QJsonArray objects;
        for (const auto *name : {"gx7-probe-button", "gx7-probe-style-button", "gx7-probe-textfield"}) {
            auto *object = root->findChild<QObject *>(QString::fromLatin1(name));
            if (!object) {
                app.exit(7);
                return;
            }
            objects.append(describe(object));
        }
        const auto type = exports.value("GxdeTheme").toInt();
        auto *themeObject = engine.singletonInstance<QObject *>(type);
        if (!themeObject) {
            app.exit(7);
            return;
        }
        QJsonObject evidence{{"pid", QCoreApplication::applicationPid()}, {"qtVersion", qVersion()},
                             {"platform", QGuiApplication::platformName()}, {"style", QQuickStyle::name()},
                             {"state", state}, {"exports", exports}, {"resources", resources},
                             {"windows", windows}, {"objects", objects}, {"themeObject", describe(themeObject)}};
        QSaveFile file(parser.value("evidence"));
        const QByteArray json = QJsonDocument(evidence).toJson();
        if (!file.open(QIODevice::WriteOnly) || file.write(json) != json.size() || !file.commit()) {
            qCritical("Cannot save genuine probe evidence");
            app.exit(8);
        }
    });
    capture.start();
    return app.exec();
}
