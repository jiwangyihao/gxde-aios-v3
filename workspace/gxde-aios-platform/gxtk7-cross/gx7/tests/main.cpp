#include "checks.h"

#include <QCommandLineParser>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QGuiApplication>
#include <QJsonDocument>
#include <QLibraryInfo>
#include <QLocale>
#include <QQuickStyle>
#include <QSaveFile>
#include <QScreen>
#include <QStandardPaths>
#include <QSysInfo>
#include <QTemporaryDir>

#include <cstdio>

namespace {
QString linuxIsolationError()
{
#ifdef Q_OS_LINUX
    const QString display = qEnvironmentVariable("DISPLAY");
    const QString runtime = qEnvironmentVariable("XDG_RUNTIME_DIR");
    const QString pid = qEnvironmentVariable("GX7_PRIVATE_XVFB_PID");
    QFile marker(runtime + "/.gx7-private-display");
    QFile command("/proc/" + pid + "/cmdline");
    if (display.isEmpty() || !display.startsWith(':') || runtime.isEmpty() || pid.isEmpty()
        || qEnvironmentVariable("GX7_PRIVATE_DISPLAY") != display
        || qEnvironmentVariable("GX7_PRIVATE_DBUS") != "1"
        || qEnvironmentVariable("DBUS_SESSION_BUS_ADDRESS").isEmpty()
        || qEnvironmentVariable("QT_QPA_PLATFORM") != "xcb"
        || !marker.open(QIODevice::ReadOnly) || marker.readAll().trimmed() != display.toUtf8()
        || QFileInfo("/proc/" + pid + "/exe").symLinkTarget().section('/', -1) != "Xvfb"
        || !command.open(QIODevice::ReadOnly) || !command.readAll().contains("-displayfd"))
        return "Linux execution requires tests/run-private-linux.sh (owned Xvfb and dbus session); refusing the user's display.";
#endif
    return {};
}

void printJson(const QJsonObject &document)
{
    const auto bytes = QJsonDocument(document).toJson(QJsonDocument::Indented);
    std::fwrite(bytes.constData(), 1, size_t(bytes.size()), stdout);
    std::fflush(stdout);
}
} // namespace

int main(int argc, char **argv)
{
    QCoreApplication::setApplicationName("gx7-installed-consumer");
    QCoreApplication::setOrganizationName("GX7InstalledConsumer");
    QCoreApplication::setOrganizationDomain("gx7-consumer.invalid");
    QCoreApplication::setApplicationVersion("1.0");
    QCommandLineParser parser;
    parser.setApplicationDescription("Tests only an installed genuine QtQuick.Controls.Gxde plugin.\n"
        "Linux: run-private-linux.sh <executable> [options]. No inherited desktop is permitted.\n"
        "inventory instantiates every public type; exercise additionally uses visible controls.\n"
        "interactive displays the same consumer. Native effects are opt-in and never visually certified by an API return value.");
    parser.addHelpOption();
    parser.addOption({"qml-root", "Installed QML import root (or GX7_QML_ROOT).", "path"});
    parser.addOption({"mode", "inventory, exercise, or interactive", "mode", "exercise"});
    parser.addOption({"evidence", "Write JSON plus client-content PNGs beside it; otherwise JSON goes to stdout only.", "file"});
    parser.addOption({"probe-effects", "Opt in to per-window native API requests on test-owned windows; results remain OS-unverified."});
    QStringList arguments;
    for (int index = 0; index < argc; ++index)
        arguments.append(QString::fromLocal8Bit(argv[index]));
    if (!parser.parse(arguments)) {
        std::fprintf(stderr, "%s\n", qPrintable(parser.errorText()));
        return 2;
    }
    if (parser.isSet("help")) {
        std::fprintf(stdout, "%s", qPrintable(parser.helpText()));
        return 0;
    }
    const QString mode = parser.value("mode");
    if (mode != "inventory" && mode != "exercise" && mode != "interactive") {
        std::fprintf(stderr, "--mode must be inventory, exercise, or interactive\n");
        return 2;
    }
    const QString requestedRoot = parser.isSet("qml-root") ? parser.value("qml-root")
                                                            : qEnvironmentVariable("GX7_QML_ROOT");
    const QString qmlRoot = QFileInfo(requestedRoot).canonicalFilePath();
    if (requestedRoot.isEmpty() || qmlRoot.isEmpty()
        || !QFileInfo::exists(qmlRoot + "/QtQuick/Controls/Gxde/qmldir")) {
        std::fprintf(stderr, "--qml-root or GX7_QML_ROOT must contain installed QtQuick/Controls/Gxde/qmldir\n");
        return 2;
    }
    const QString isolationError = linuxIsolationError();
    if (!isolationError.isEmpty()) {
        std::fprintf(stderr, "%s\n", qPrintable(isolationError));
        return 2;
    }

    // Do not allow a developer's QML import environment to substitute source files.
    qunsetenv("QML_IMPORT_PATH");
    qunsetenv("QML2_IMPORT_PATH");
    QGuiApplication application(argc, argv);
    application.setQuitOnLastWindowClosed(false);
    QLocale::setDefault(QLocale::c());
    QStandardPaths::setTestModeEnabled(true);
    QQuickStyle::setStyle("QtQuick.Controls.Gxde");

    gx7test::Report report;
    report.data = {{"schema", 1}, {"mode", mode}, {"qtCompileVersion", QT_VERSION_STR},
                   {"qtRuntimeVersion", qVersion()}, {"os", QSysInfo::prettyProductName()},
                   {"architecture", QSysInfo::currentCpuArchitecture()},
                   {"qpa", QGuiApplication::platformName()}, {"qmlRoot", qmlRoot},
                   {"nativeEffectsOptIn", parser.isSet("probe-effects")},
                   {"evidenceLimits", "Client-content captures are not OS-composited screenshots. API success, type registration and DSO loading do not establish native blur, frame, shadow, hit testing or desktop compatibility."}};
    QJsonArray screens;
    for (const auto *screen : application.screens()) {
        screens.append(QJsonObject{{"name", screen->name()}, {"dpr", screen->devicePixelRatio()},
                       {"width", screen->geometry().width()}, {"height", screen->geometry().height()}});
    }
    report.data.insert("screens", screens);
    if (parser.isSet("evidence")) {
        report.evidenceFile = QFileInfo(parser.value("evidence")).absoluteFilePath();
        if (!QDir().mkpath(QFileInfo(report.evidenceFile).absolutePath())) {
            std::fprintf(stderr, "Cannot create evidence directory\n");
            return 2;
        }
    }

    QTemporaryDir settingsDirectory(QDir::tempPath() + "/gx7-consumer-settings-XXXXXX");
    gx7test::ImportTrace trace;
    QQmlEngine engine;
    engine.setImportPathList({qmlRoot, QLibraryInfo::path(QLibraryInfo::QmlImportsPath),
                              "qrc:/qt-project.org/imports", "qrc:/qt/qml"});
    engine.addUrlInterceptor(&trace);
    QJsonArray warnings;
    QObject::connect(&engine, &QQmlEngine::warnings, &engine, [&](const QList<QQmlError> &errors) {
        for (const auto &error : errors)
            warnings.append(error.toString());
    });
    try {
        report.require(settingsDirectory.isValid(), "private-settings-directory", "No application/user settings are modified");
        gx7test::inventory(engine, qmlRoot, report);
        if (mode != "inventory") {
            const qsizetype firstConsumerWarning = warnings.size();
            gx7test::exercise(engine, settingsDirectory.filePath("consumer.ini"), report,
                              parser.isSet("probe-effects"), mode == "interactive");
            QJsonArray consumerErrors;
            for (qsizetype index = firstConsumerWarning; index < warnings.size(); ++index) {
                const QString warning = warnings[index].toString();
                for (const auto *marker : {"ReferenceError:", "TypeError:", "Unable to assign", "Cannot assign",
                                            "Cannot open:", "Error decoding", "Binding loop detected"}) {
                    if (warning.contains(QString::fromLatin1(marker))) {
                        consumerErrors.append(warning);
                        break;
                    }
                }
            }
            report.require(consumerErrors.isEmpty(), "consumer-qml-runtime-errors",
                           "Visible consumer must not hide binding, script or asset-decoding errors", {{"errors", consumerErrors}});
        }
    } catch (const gx7test::Failure &failure) {
        report.failed = true;
        report.data.insert("failure", QString::fromUtf8(failure.what()));
    }
    report.data.insert("checks", report.checks);
    report.data.insert("qmlWarnings", warnings);
    report.data.insert("moduleUrlsObserved", trace.urls);
    report.data.insert("result", report.failed ? "fail" : "pass");
    report.data.insert("nativePlatformCertification", "not-performed");
    if (!report.evidenceFile.isEmpty()) {
        QSaveFile output(report.evidenceFile);
        const auto json = QJsonDocument(report.data).toJson(QJsonDocument::Indented);
        if (!output.open(QIODevice::WriteOnly) || output.write(json) != json.size() || !output.commit()) {
            std::fprintf(stderr, "Cannot write evidence: %s\n", qPrintable(output.errorString()));
            return 2;
        }
    }
    printJson(report.data);
    return report.failed ? 1 : 0;
}
