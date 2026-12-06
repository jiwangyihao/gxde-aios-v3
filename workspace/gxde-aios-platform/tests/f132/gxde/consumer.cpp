// Real v1 consumer for the isolated service-present cross-output case.
#include <gxde_platform/portal.h>
#include <gxde_portal/native_window_grid.h>
#include <QBackingStore>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainter>
#include <QScreen>
#include <QSocketNotifier>
#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <sys/stat.h>
#include <unistd.h>

using namespace gxde::platform;
namespace {
bool sameFile(const QByteArray &left, const char *right) {
    struct stat a{}, b{};
    return !::stat(left.constData(),&a) && !::stat(right,&b) && a.st_dev==b.st_dev && a.st_ino==b.st_ino;
}
bool isolated() {
    if (qgetenv("HOME")!="/tmp/f132-home" || qgetenv("XDG_RUNTIME_DIR")!="/run/f132" ||
        qgetenv("WAYLAND_DISPLAY")!="wayland-0" || qgetenv("QT_QPA_PLATFORM")!="wayland" ||
        !qEnvironmentVariableIsEmpty("DISPLAY") || !qEnvironmentVariableIsEmpty("WAYLAND_SOCKET") ||
        qgetenv("DBUS_SESSION_BUS_ADDRESS")!="unix:path=/run/f132/bus" || !sameFile("/proc/self/exe","/probe/consumer")) return false;
    for(const char *kind:{"pid","net","mnt"}) {
        const auto outer=qgetenv((QByteArray("F132_OUTER_")+QByteArray(kind).toUpper()).constData());
        const auto path=QByteArray("/proc/self/ns/")+kind; char link[96];
        const auto n=::readlink(path.constData(),link,sizeof link);
        if(!outer.startsWith(QByteArray(kind)+":[") || n<1 || n>=ssize_t(sizeof link) || outer==QByteArrayView(link,n))return false;
    }
    return true;
}
class Panel final : public QWindow {
    QBackingStore backing{this};
    QColor color_;
    void exposeEvent(QExposeEvent *) override {
        if(!isExposed() || size().isEmpty())return;
        backing.resize(size()); const QRegion area(QRect(QPoint(),size()));backing.beginPaint(area);
        { QPainter painter(backing.paintDevice()); painter.fillRect(area.boundingRect(), color_); }
        backing.endPaint();backing.flush(area);
    }
public:
    explicit Panel(QColor color) : color_(color) {}
};
}
int main(int argc,char **argv) {
    if(argc!=1 || !isolated())return 64;
    QGuiApplication app(argc,argv); app.setQuitOnLastWindowClosed(false);
    QGuiApplication::setDesktopFileName(QStringLiteral("org.gxde.F132.CrossChooser"));
    auto bus=QDBusConnection::sessionBus();if(!bus.isConnected() || !bus.interface())return 65;
    auto owner=bus.interface()->serviceOwner(QStringLiteral("org.gxde.Portal"));
    if(!owner.isValid() || owner.value().isEmpty())return 65;
    auto peer=bus.interface()->servicePid(owner.value());
    if(!peer.isValid() || peer.value()<2 || !sameFile("/proc/"+QByteArray::number(peer.value())+"/exe","/gx/usr/bin/gxde-wlcom"))return 65;
    Panel panel(QColor(39,73,96)); panel.setTitle(QStringLiteral("F132 cross platform overlay"));
    Panel alternate(QColor(128,65,38)); alternate.setTitle(QStringLiteral("F132 other choice"));
    alternate.setFlags(Qt::Window | Qt::FramelessWindowHint);
    Panel companion(QColor(68,104,53)); companion.setTitle(QStringLiteral("F132 source choice 2"));
    companion.setFlags(Qt::Window | Qt::FramelessWindowHint);
    bool nativeGrid=false;QJsonArray nativeGridTransitions;
    auto watcher=createDragWatcher();auto overlay=createOverlayWindow(panel);
    const auto nativeGridObserver=observeNativeWindowGrid(*overlay,&app,[&](bool active){
        nativeGrid=active;nativeGridTransitions.append(active);
    });
    if(!nativeGridObserver)return 68;
    int starts=0, ends=0, drops=0, closes=0, beginCount=0, hideCount=0;
    bool called=false, accepted=false, sourceChoices=false;Status last;QString dropped;QStringList types;QRect beginRect;
    QObject::connect(watcher.get(),&IDragWatcher::dragStarted,&app,[&](const QStringList &m){++starts;types=m;});
    QObject::connect(watcher.get(),&IDragWatcher::dragEnded,&app,[&]{++ends;});
    QObject::connect(watcher.get(),&IDragWatcher::dropped,&app,[&](const QString &id,bool ok){++drops;dropped=id;accepted=ok;});
    QObject::connect(watcher.get(),&IDragWatcher::portalClosed,&app,[&]{++closes;});
    if(!watcher->start())return 66;
    const auto reply=[&](const char *e) {
        const QJsonObject row{{"e",e},{"pid",qint64(getpid())},{"caller",bus.baseService()},{"owner",owner.value()},
            {"mapped",panel.isVisible()},{"exposed",panel.isExposed()},{"starts",starts},{"ends",ends},{"drops",drops},
            {"alternateMapped",alternate.isExposed()},{"alternateTitle",alternate.title()},
            {"companionMapped",companion.isExposed()},{"companionTitle",companion.title()},
            {"alternateOutput",alternate.screen() ? alternate.screen()->name() : QString()},
            {"companionOutput",companion.screen() ? companion.screen()->name() : QString()},
            {"closes",closes},{"beginCount",beginCount},{"hideCount",hideCount},
            {"nativeGrid",nativeGrid},{"nativeGridTransitions",nativeGridTransitions},
            {"beginRect",QJsonArray{beginRect.x(),beginRect.y(),beginRect.width(),beginRect.height()}},
            {"contractVersion",contractVersion},{"qtRuntime",qVersion()},{"qtBuild",QT_VERSION_STR},
            {"types",QJsonArray::fromStringList(types)},{"called",called},{"granted",called && bool(last)},
            {"code",int(last.code)},{"reason",last.message},{"droppedUuid",dropped},{"accepted",accepted}};
        const auto line=QJsonDocument(row).toJson(QJsonDocument::Compact)+'\n';
        if(std::fwrite(line.constData(),1,size_t(line.size()),stdout)!=size_t(line.size()) || std::fflush(stdout))app.exit(1);
    };
    QSocketNotifier commands(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&commands,&QSocketNotifier::activated,&app,[&]{char c;ssize_t n;
        do {n=::read(STDIN_FILENO,&c,1);} while(n<0 && errno==EINTR);
        if(n!=1){app.exit(1);return;}
        if(((c=='g' || c=='a') && !alternate.isVisible() && starts==0) ||
           ((c=='b' || c=='l') && !called && starts==1 && !ends && (c=='l')==sourceChoices)) {
            const auto output=(c=='a' || c=='l') ? QStringLiteral("WL-1") : QStringLiteral("WL-2");
            const auto screens=app.screens();const auto it=std::find_if(screens.cbegin(),screens.cend(),[&](QScreen *s){return s->name()==output;});
            if(it==screens.cend()){app.exit(67);return;}
            if(c=='g' || c=='a') { // Ordinary choices are mapped before the sole press, never activated during a drag.
                sourceChoices=c=='a';
                alternate.setScreen(*it); const auto size=(*it)->geometry().size();
                alternate.resize(qMin(440,size.width()*2/3),qMin(280,size.height()*2/3));
                alternate.show();
                if(sourceChoices) {
                    companion.setScreen(*it);companion.resize(qMin(320,size.width()/2),qMin(200,size.height()/2));
                    companion.show();
                }
                reply("candidate");
            } else {
                called=true;++beginCount;beginRect=QRect((*it)->geometry().topLeft()+QPoint(8,8),QSize(120,56));
                last=overlay->show(beginRect);reply("begin");
            }
        } else if(c=='s')reply("state");
        else if(c=='h' && called && !hideCount){++hideCount;overlay->hide();reply("hide");}
        else if(c=='q'){reply("quit");commands.setEnabled(false);app.quit();}
        else if(c!='\n')app.exit(64);
    });
    reply("ready");return app.exec();
}
