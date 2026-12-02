#include "common.h"
#include <QGuiApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQuickItem>
#include <QQuickWindow>
#include <QScreen>
#include <QSocketNotifier>
#include <QStandardPaths>
#include <QTimer>
#include <cstdio>
#include <cstring>

int f051ProductionMain(int, char **);
namespace {
using f051::rect;
QQuickWindow *todo() {
    for (auto *w : QGuiApplication::topLevelWindows())
        if (w->objectName() == "todoWindow") return qobject_cast<QQuickWindow *>(w);
    return nullptr;
}
class Observer final : public QObject {
    int geometryEvents = 0, availableEvents = 0;
    QJsonArray lastGeometry, lastAvailable;
    QSocketNotifier input{STDIN_FILENO, QSocketNotifier::Read};
public:
    explicit Observer(QObject *parent) : QObject(parent) {
        // All observed changes originate in QPA; the probe never sets window or screen geometry.
        const auto watch = [this](QScreen *screen) {
            connect(screen,&QScreen::geometryChanged,this,[this](QRect r){++geometryEvents;lastGeometry=rect(r);});
            connect(screen,&QScreen::availableGeometryChanged,this,[this](QRect r){++availableEvents;lastAvailable=rect(r);});
        };
        for (auto *s : QGuiApplication::screens()) watch(s);
        connect(qGuiApp,&QGuiApplication::screenAdded,this,watch);
        connect(&input,&QSocketNotifier::activated,this,[this]{command();});
    }
private:
    void command() {
        char c;
        if (::read(STDIN_FILENO,&c,1)!=1) {input.setEnabled(false);QCoreApplication::exit(2);return;}
        auto *w = todo();
        QJsonObject v{{"pid",QCoreApplication::applicationPid()},{"todo",bool(w)}};
        if (c=='q' && w) {w->close();v["closedThroughProduction"]=!w->isVisible();}
        else if(c!='s') {QCoreApplication::exit(2);return;}
        if(w) {
            const auto *screen=w->screen();
            v["xid"]=qint64(w->winId());v["visible"]=w->isVisible();v["exposed"]=w->isExposed();
            v["geometry"]=rect(w->geometry());v["frame"]=rect(w->frameGeometry());
            v["client"]=rect(QRect(w->mapToGlobal(QPoint(0,0)),w->size()));v["qtAboveFlag"]=w->flags().testFlag(Qt::WindowStaysOnTopHint);
            v["screen"]=rect(screen->geometry());v["available"]=rect(screen->availableGeometry());
            v["screenCount"]=QGuiApplication::screens().size();v["dpr"]=w->devicePixelRatio();v["logicalDpi"]=screen->logicalDotsPerInch();
            v["geometryEvents"]=geometryEvents;v["availableEvents"]=availableEvents;v["lastGeometryEvent"]=lastGeometry;v["lastAvailableEvent"]=lastAvailable;
            v["manifest"]=QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation)+"/desk/desk.json";
            QJsonObject controls;
            for(const auto *name:{"todoOnTop","todoNewText","todoFilter"}) {
                auto *item=w->findChild<QQuickItem *>(QString::fromLatin1(name));
                if(!item) continue;
                const auto local=item->mapRectToScene(item->boundingRect()).toAlignedRect();
                QJsonObject info{{"rect",rect(QRect(w->mapToGlobal(local.topLeft()),local.size()))},
                    {"enabled",item->isEnabled()},{"visible",item->isVisible()},{"activeFocus",item->hasActiveFocus()}};
                if(item->objectName()=="todoOnTop") info["checked"]=item->property("checked").toBool();
                controls[QString::fromLatin1(name)]=info;
            }
            v["controls"]=controls;
        }
        const auto bytes=QJsonDocument(v).toJson(QJsonDocument::Compact)+'\n';
        if(std::fwrite(bytes.constData(),1,size_t(bytes.size()),stdout)!=size_t(bytes.size()) || std::fflush(stdout)!=0) {QCoreApplication::exit(2);return;}
        if(c=='q') {input.setEnabled(false);QCoreApplication::quit();}
    }
};
void observeAfterStartup() {QTimer::singleShot(0,QCoreApplication::instance(),[]{new Observer(qGuiApp);});}
}
int main(int argc,char **argv) {
    if(!f051::isolated() || argc!=2 || std::strcmp(argv[1],"--todo")) return 64;
    qAddPreRoutine(observeAfterStartup);
    return f051ProductionMain(argc,argv);
}
