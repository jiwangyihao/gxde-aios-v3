// SPDX-License-Identifier: GPL-3.0-or-later
#include <QDir>
#include <QGuiApplication>
#include <QQmlApplicationEngine>
#include <QQuickStyle>

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");

    // The superbuild puts the URI under its root; the installed SDK uses qml/.
    const QDir prefix(QCoreApplication::applicationDirPath() + "/" GX7_TO_PREFIX);
    const QString module = QStringLiteral("QtQuick/Controls/Gxde/qmldir");
    const QDir imports(prefix.exists("qml/" + module) ? prefix.filePath("qml") : prefix.path());
    if (!imports.exists(module)) {
        qCritical() << "GXTK7 module missing from" << prefix.absolutePath();
        return 1;
    }

    QQmlApplicationEngine engine;
    engine.addImportPath(imports.absolutePath());
    engine.load(QUrl(QStringLiteral("qrc:/gx7/window/AppearanceWindow.qml")));
    if (engine.rootObjects().isEmpty())
        return 1;
    return app.exec();
}
