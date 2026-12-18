#include "AppEnvironment.h"
#include "DesktopTranslations.h"
#include "UiImports.h"
#include "platform/DesktopDataPaths.h"
#include <QApplication>
#include <QCommandLineParser>
#include <QDir>
#include <QIcon>
#include <QLoggingCategory>
#include <QQuickStyle>
#include <QQmlComponent>
#include <QSettings>

namespace {
Q_LOGGING_CATEGORY(lcTodoLaunch, "gxde.todo.launch", QtWarningMsg)
Q_LOGGING_CATEGORY(lcDesktopData, "gxde.desktop.data", QtWarningMsg)
}

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    app.setOrganizationName("GXDE");
    app.setApplicationName("gxde-aios-desktop");
    DesktopTranslations translations;
    translations.install(QLocale::system());
    app.setApplicationDisplayName(QCoreApplication::translate("Main", "小埃同学"));
    app.setApplicationVersion(AboutInfo::applicationRelease());
    app.setWindowIcon(QIcon(":/app/icon.svg"));
    const auto gxStyle = QStringLiteral("QtQuick.Controls.Gxde");
    QQuickStyle::setStyle(gxStyle);
    QQuickStyle::setFallbackStyle("Basic");
    QCommandLineParser parser;
    parser.setApplicationDescription(QObject::tr("GXDE 原生 AI 工作台。用 dsh web 的启动链接连接；也可设置 GXDE_DSH_LAUNCH_URL。"));
    parser.addHelpOption(); parser.addVersionOption();
    parser.addOptions({{"chat", QObject::tr("打开 Chat / Code 工作区（默认）")},
                       {"portal", QObject::tr("打开传送门")}, {"todo", QObject::tr("打开置顶待办窗")},
                       {"todo-add", QCoreApplication::translate("TodoWindow", "新建待办")},
                       {"daemon", QObject::tr("仅启动桌面集成，等待拖放或唤醒")}});
    const QCommandLineOption dataDir(QStringLiteral("data-dir"),
        QObject::tr("使用指定的绝对目录保存桌面数据和设置；同一目录复用一个实例。"), QObject::tr("目录"));
    parser.addOption(dataDir);
    QCommandLineOption scheduledLaunch(QStringLiteral("k9"));
    scheduledLaunch.setFlags(QCommandLineOption::HiddenFromHelp);
    parser.addOption(scheduledLaunch);
    parser.process(app);
    QString intent("chat");
    int count = 0;
    for (const auto &option : {"chat", "portal", "todo", "todo-add", "daemon"}) if (parser.isSet(option)) { intent = option; ++count; }
    if (count > 1) parser.showHelp(2);
    if (parser.isSet(dataDir)) {
        if (const char *reason = DesktopDataPaths::selectRoot(parser.value(dataDir))) {
            qCInfo(lcTodoLaunch, "role.failure");
            qCWarning(lcDesktopData, "root.reject=%s", reason);
            qCritical().noquote() << QObject::tr("--data-dir 无法使用。请指定当前用户能访问、创建、写入和清理临时文件的本机绝对目录。");
            return 2;
        }
    }
    if (parser.isSet(scheduledLaunch)) {
        if (intent != QStringLiteral("daemon")) parser.showHelp(2);
        if (!KeepalivePreferences().schedulerLaunchAllowed()) return 0;
    }
    auto host = createShellHost();
    QString error;
    const auto start = host->start(intent, error);
    if (start == ShellHost::Start::Forwarded) {
        qCInfo(lcTodoLaunch, "role.forwarded-ack");
        return 0;
    }
    if (start == ShellHost::Start::Failure) {
        qCInfo(lcTodoLaunch, "role.failure");
        qCritical().noquote() << (parser.isSet(dataDir)
            ? QObject::tr("--data-dir 已选定，但无法启动或唤醒实例。请检查目录是否可写，或正常退出该目录的现有实例后重试。") : error);
        return 1;
    }
    qCInfo(lcTodoLaunch, "role.primary");
    AppEnvironment window(*host);
    if (lcDesktopData().isInfoEnabled() && parser.isSet(dataDir)) {
        const auto &root = DesktopDataPaths::explicitRoot();
        const auto settings = QSettings().fileName();
        const auto relative = QDir(root).relativeFilePath(settings);
        const bool settingsInRoot = !relative.isEmpty() && QDir::isRelativePath(relative)
            && relative != QStringLiteral("..") && !relative.startsWith(QStringLiteral("../"));
        qCInfo(lcDesktopData, "settings.in-root=%d desk.same-root=%d", int(settingsInRoot), int(window.desk.dataDirectory() == root));
    }
    // Basic supplies controls not implemented by GXTK7; it must not hide a missing installation.
    if (QQmlComponent module(&window.qml, gxStyle, u"GXMainWindow", QQmlComponent::PreferSynchronous); !module.isReady()) {
        qCritical().noquote() << QObject::tr("无法加载 QtQuick.Controls.Gxde。请安装 qml6-module-qtquick-controls-gxde 和 libgxde-bernese-qt6-0；私有安装请检查 QML_IMPORT_PATH。")
                              << module.errorString();
        return 1;
    }
    if (!window.load()) return 1;
    if (intent == "daemon") window.platform.startDaemonWindowCheck();
    host->installTray();
    window.configureWindowClose(intent);
    const auto launch = qEnvironmentVariable("GXDE_DSH_LAUNCH_URL");
    qunsetenv("GXDE_DSH_LAUNCH_URL");
    if (!launch.isEmpty()) window.transport.login(QUrl(launch, QUrl::StrictMode));
#ifdef GXDE_WINDOWS_MANAGED_HOST
    // The portable desktop owns one loopback Host across all three interactive entries.
    else if (intent != "daemon") window.ownedEngine.start();
#endif
    else if (window.keepalive.enabled() && window.keepalive.available()) window.ownedEngine.start();
    window.activate(intent);
    return app.exec();
}
