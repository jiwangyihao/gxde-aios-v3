#include "common.h"
#include <QDir>
#include <QGuiApplication>
#include <QScreen>
#include <QQuickWindow>
#include <QSocketNotifier>
#include <QStandardPaths>
#include <QTimer>

int f053ProductionMain(int, char **);
namespace {
class Observer final : public QObject {
    QSocketNotifier input{STDIN_FILENO,QSocketNotifier::Read};
public:
    explicit Observer(QObject *parent) : QObject(parent) {
        connect(&input,&QSocketNotifier::activated,this,[this] {
            char command; if (read(STDIN_FILENO,&command,1) != 1) { input.setEnabled(false); qApp->quit(); return; }
            if (command == 'q') { input.setEnabled(false); qApp->quit(); return; } // normal shutdown, never write settings or geometry
            if (command != 's') { QCoreApplication::exit(3); return; }
            QJsonObject row{{"pid",QCoreApplication::applicationPid()},{"e","snapshot"},{"qpa",QGuiApplication::platformName()},
                {"profile",QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation)},
                {"scaleEnv",qEnvironmentVariable("QT_SCALE_FACTOR")},{"screenCount",QGuiApplication::screens().size()}};
            for (auto *w: QGuiApplication::topLevelWindows()) if (w->objectName()==QLatin1String("portalWindow")) {
                row.insert("portal",true);row.insert("visible",w->isVisible());row.insert("exposed",w->isExposed());
                row.insert("windowDpr",w->devicePixelRatio());row.insert("qtGeometry",f053::rect(w->geometry()));
                row.insert("qtFrame",f053::rect(w->frameGeometry()));const auto m=w->frameMargins();
                row.insert("frameMargins",QJsonArray{m.left(),m.top(),m.right(),m.bottom()});
                const auto *screen=w->screen();if(screen){row.insert("screenDpr",screen->devicePixelRatio());
                    row.insert("qtScreen",f053::rect(screen->geometry()));row.insert("screenName",screen->name());}
                break;
            }
            f053::publish(row);
        });
    }
};
void install() { QTimer::singleShot(0,qGuiApp,[] {new Observer(qGuiApp);}); }
}
int main(int argc,char **argv) {
    if (!f053::isolated(true) || argc!=2 || QByteArray(argv[1])!="--portal") return 64;
    qAddPreRoutine(install);return f053ProductionMain(argc,argv);
}
