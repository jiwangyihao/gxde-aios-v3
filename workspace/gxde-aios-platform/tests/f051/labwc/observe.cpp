#include "../common.h"
#include <QGuiApplication>
#include <QImage>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQuickItem>
#include <QQuickWindow>
#include <QScreen>
#include <QSocketNotifier>
#include <QStandardPaths>
#include <QTimer>
#include <cstdio>

int f051WaylandProductionMain(int,char **);
namespace {
using f051::rect;
bool privateDisplay() {
    const auto changed=[](const char *key,const char *path){char b[96]; const auto n=readlink(path,b,sizeof b);const auto outer=qgetenv(key);
        return !outer.isEmpty() && n>0 && n<ssize_t(sizeof b) && QByteArrayView(b,n)!=outer;};
    return qgetenv("HOME")=="/tmp/f051-home" && qgetenv("XDG_RUNTIME_DIR")=="/run/f051" && qgetenv("XDG_CURRENT_DESKTOP")=="W5-F051-DUAL" &&
        qgetenv("QT_QPA_PLATFORM")=="wayland" && qgetenv("DISPLAY").isEmpty() && qgetenv("WAYLAND_DISPLAY")=="wayland-0" &&
        qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:") && changed("F051_OUTER_NET","/proc/self/ns/net") && changed("F051_OUTER_PID","/proc/self/ns/pid");
}
class Observe final: public QObject {
    QSocketNotifier input{STDIN_FILENO,QSocketNotifier::Read};
    QStringList removed;
public:
    explicit Observe(QObject *parent):QObject(parent) {
        connect(qGuiApp,&QGuiApplication::screenRemoved,this,[this](QScreen *s){removed.append(s->name());});
        connect(&input,&QSocketNotifier::activated,this,[this]{sample();});
    }
    void sample() {
        char c;if(read(STDIN_FILENO,&c,1)!=1 || (c!='s' && c!='v' && c!='q')){input.setEnabled(false);QCoreApplication::exit(64);return;}
        QQuickWindow *w=nullptr;for(auto *v:QGuiApplication::topLevelWindows())if(v->objectName()==QLatin1String("todoWindow")){w=qobject_cast<QQuickWindow*>(v);break;}
        QJsonObject row{{"pid",QCoreApplication::applicationPid()},{"qpa",QGuiApplication::platformName()},{"title",w?w->title():QString{}},
            {"removed",QJsonArray::fromStringList(removed)},{"manifest",QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation)+"/desk/desk.json"}};
        QJsonObject screens;for(auto *s:QGuiApplication::screens()){QStringList names;for(auto *sibling:s->virtualSiblings())names<<sibling->name();
            screens[s->name()]=QJsonObject{{"geometry",rect(s->geometry())},{"available",rect(s->availableGeometry())},{"siblings",QJsonArray::fromStringList(names)},{"dpr",s->devicePixelRatio()}};}
        row["screens"]=screens;
        if(w && w->screen()){
            if(c=='q'){w->close();row["productionCloseHid"]=!w->isVisible();}
            row["visible"]=w->isVisible();row["exposed"]=w->isExposed();row["screen"]=w->screen()->name();row["active"]=w->isActive();
            row["geometry"]=rect(w->geometry());row["frame"]=rect(w->frameGeometry());row["clientSize"]=QJsonArray{w->width(),w->height()};
            const auto m=w->frameMargins();row["frameMargins"]=QJsonArray{m.left(),m.top(),m.right(),m.bottom()};
            QJsonObject controls;for(const auto *s:{"todoOnTop","todoNewText","todoFilter"})if(auto *item=w->findChild<QQuickItem*>(QString::fromLatin1(s))){
                const auto r=item->mapRectToScene(item->boundingRect()).toAlignedRect();QJsonObject out{{"local",rect(r)},{"visible",item->isVisible()},{"enabled",item->isEnabled()},{"focus",item->hasActiveFocus()}};
                if(item->objectName()==QLatin1String("todoOnTop"))out["checked"]=item->property("checked").toBool();controls[s]=out;}
            row["controls"]=controls;
            if(c=='v' && w->isExposed()){
                // A bounded piece of the app's own header (no input field). It identifies the client in the compositor's output, not vice versa.
                const auto image=w->grabWindow();const QRect anchor(18,16,178,44);
                row["anchor"]=rect(anchor);row["anchorSaved"]=w->devicePixelRatio()==1 && image.size()==w->size() &&
                    image.copy(anchor).save(QStringLiteral("/evidence/app-anchor.png"));
            }
        }
        const auto bytes=QJsonDocument(row).toJson(QJsonDocument::Compact)+'\n';std::fwrite(bytes.constData(),1,size_t(bytes.size()),stdout);std::fflush(stdout);
        if(c=='q'){input.setEnabled(false);QCoreApplication::quit();}
    }
};
void install(){QTimer::singleShot(0,qGuiApp,[]{new Observe(qGuiApp);});}
}
int main(int argc,char **argv){if(!privateDisplay() || argc!=2 || QByteArray(argv[1])!="--todo")return 64;qAddPreRoutine(install);return f051WaylandProductionMain(argc,argv);}
