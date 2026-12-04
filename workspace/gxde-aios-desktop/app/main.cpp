#include "AppEnvironment.h"
#include "DesktopTranslations.h"
#include "UiImports.h"
#include <QApplication>
#include <QCommandLineParser>
#include <QIcon>
#include <QQuickStyle>
#ifdef GXDE_DESKTOP_GXTK7
#include <QQmlComponent>
#endif

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    app.setOrganizationName("GXDE");
    app.setApplicationName("gxde-aios-desktop");
    DesktopTranslations translations;
    translations.install(QLocale::system());
    app.setApplicationDisplayName(QCoreApplication::translate("Main", "GXDE AIOS · 桌面工作台"));
    app.setApplicationVersion(AboutInfo::applicationRelease());
    app.setWindowIcon(QIcon(":/app/icon.svg"));
#ifdef GXDE_DESKTOP_GXTK7
    const auto gxStyle = QStringLiteral("QtQuick.Controls.Gxde");
    QQuickStyle::setStyle(gxStyle);
#else
    QQuickStyle::setStyle("GxdeKit");
#endif
    QQuickStyle::setFallbackStyle("Basic");
    QCommandLineParser parser;
    parser.setApplicationDescription(QObject::tr("GXDE 原生 AI 工作台。用 dsh web 的启动链接连接；也可设置 GXDE_DSH_LAUNCH_URL。"));
    parser.addHelpOption(); parser.addVersionOption();
    parser.addOptions({{"chat", QObject::tr("打开 Chat / Code 工作区（默认）")},
                       {"portal", QObject::tr("打开传送门")}, {"todo", QObject::tr("打开置顶待办窗")},
                       {"daemon", QObject::tr("仅启动桌面集成，等待拖放或唤醒")}});
    QCommandLineOption scheduledLaunch(QStringLiteral("k9"));
    scheduledLaunch.setFlags(QCommandLineOption::HiddenFromHelp);
    parser.addOption(scheduledLaunch);
    parser.process(app);
    QString intent("chat");
    int count = 0;
    for (const auto &option : {"chat", "portal", "todo", "daemon"}) if (parser.isSet(option)) { intent = option; ++count; }
    if (count > 1) parser.showHelp(2);
    if (parser.isSet(scheduledLaunch)) {
        if (intent != QStringLiteral("daemon")) parser.showHelp(2);
        if (!KeepalivePreferences().schedulerLaunchAllowed()) return 0;
    }
    auto host = createShellHost();
    QString error;
    const auto start = host->start(intent, error);
    if (start == ShellHost::Start::Forwarded) return 0;
    if (start == ShellHost::Start::Failure) { qCritical().noquote() << error; return 1; }
    AppEnvironment window(*host);
#ifdef GXDE_DESKTOP_GXTK7
    // Basic supplies controls not implemented by GXTK7; it must not hide a missing installation.
    if (QQmlComponent module(&window.qml, gxStyle, u"GXMainWindow", QQmlComponent::PreferSynchronous); !module.isReady()) {
        qCritical().noquote() << QObject::tr("无法加载 QtQuick.Controls.Gxde。请安装 qml6-module-qtquick-controls-gxde 和 libgxde-bernese-qt6-0；私有安装请检查 QML_IMPORT_PATH。")
                              << module.errorString();
        return 1;
    }
#endif
    if (!window.load()) return 1;
    if (intent == "daemon") window.platform.startDaemonWindowCheck();
    host->installTray();
    window.configureWindowClose(intent);
    const auto launch = qEnvironmentVariable("GXDE_DSH_LAUNCH_URL");
    qunsetenv("GXDE_DSH_LAUNCH_URL");
    if (!launch.isEmpty()) window.transport.login(QUrl(launch, QUrl::StrictMode));
    window.activate(intent);
    return app.exec();
}
