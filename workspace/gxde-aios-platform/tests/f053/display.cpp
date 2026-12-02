#include "common.h"
#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <QHash>
#include <QImage>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QQuickWindow>
#include <QSaveFile>
#include <QScopeGuard>
#include <QScreen>
#include <QSettings>
#include <QTest>
#include <QTimer>
#include <QWaylandClient>
#include <QWaylandOutputMode>
#include <QWaylandQuickCompositor>
#include <QWaylandQuickOutput>
#include <QWaylandQuickShellSurfaceItem>
#include <QWaylandSeat>
#include <QWaylandXdgShell>
#include <wayland-server-core.h>
#include <xcb/xcb.h>
#include <xcb/xtest.h>
#include <cstring>
#include <memory>
#include <vector>

namespace {
const QSize mode(2560,1800);
struct Wire {
    QHash<const wl_client *, QJsonArray> scale;
    QHash<const wl_client *, int> buttons;
    static void record(void *user, wl_protocol_logger_type dir, const wl_protocol_logger_message *m) {
        if (dir == WL_PROTOCOL_LOGGER_EVENT && !std::strcmp(wl_resource_get_class(m->resource), "wl_output") &&
            !std::strcmp(m->message->name, "scale") && m->arguments_count == 1)
            static_cast<Wire *>(user)->scale[wl_resource_get_client(m->resource)].append(m->arguments[0].i);
        else if (dir == WL_PROTOCOL_LOGGER_EVENT && !std::strcmp(wl_resource_get_class(m->resource), "wl_pointer") &&
                 !std::strcmp(m->message->name, "button")) ++static_cast<Wire *>(user)->buttons[wl_resource_get_client(m->resource)];
    }
};
struct Client {
    QProcess p;
    QJsonObject last;
    int snapshots = 0;
    explicit Client(const QProcessEnvironment &env) {
        p.setProcessEnvironment(env); p.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        QObject::connect(&p,&QProcess::readyReadStandardOutput,&p,[this] {
            while (p.canReadLine()) {
                auto row=QJsonDocument::fromJson(p.readLine()).object();
                if (row.value("e")=="snapshot") {last=row;++snapshots;}
            }
        });
    }
    void start() {p.start(QStringLiteral("/probe/desktop"),{QStringLiteral("--portal")});}
    bool sample() {
        const int before=snapshots;
        return p.state()==QProcess::Running && p.write("s",1)==1 && QTest::qWaitFor([&]{return snapshots>before;},1200) &&
               last.value("pid").toInteger()==p.processId() && last.value("qpa")=="wayland" && last.value("screenCount").toInt()==1 &&
               last.value("portal").toBool() && last.value("scaleEnv").toString().isEmpty();
    }
    bool quit() {
        if(p.state()==QProcess::NotRunning)return false;
        if(p.write("q",1)!=1 || !QTest::qWaitFor([&]{return p.state()==QProcess::NotRunning;},2200))return false;
        return p.exitStatus()==QProcess::NormalExit && p.exitCode()==0;
    }
};
struct Node {
    qint64 pid=0;
    QPointer<QWaylandXdgToplevel> top;
    QPointer<QWaylandXdgSurface> xdg;
    QPointer<QWaylandSurface> surface;
    QPointer<QWaylandQuickShellSurfaceItem> item;
    int moves=0, resizes=0;
    bool mapped() const {return top && xdg && surface && item && surface->hasContent() && item->view()->currentBuffer().hasContent();}
    QPointF scene(QPointF surfaceLocal) const {return item->mapToScene(item->mapFromSurface(surfaceLocal));}
    QRect sceneRect() const {const auto r=QRectF(xdg->windowGeometry());return QRectF(scene(r.topLeft()),scene(r.bottomRight())).toAlignedRect();}
};
// Input goes to the private nested compositor's actual X window, not to the product by QTest or IPC.
class Pointer {
    std::unique_ptr<xcb_connection_t, decltype(&xcb_disconnect)> connection{xcb_connect(nullptr,nullptr),xcb_disconnect};
    QQuickWindow &window;
    bool send(uint8_t type, uint8_t button, QPoint scene) {
        auto *c=connection.get(); if(!c || xcb_connection_has_error(c) || !QRect(QPoint(),window.size()).contains(scene))return false;
        auto screen=xcb_setup_roots_iterator(xcb_get_setup(c)); if(!screen.rem)return false;
        const auto pt=window.mapToGlobal(scene);
        auto *err=xcb_request_check(c,xcb_test_fake_input_checked(c,type,button,0,screen.data->root,pt.x(),pt.y(),0));
        const bool ok=!err;std::free(err);xcb_flush(c);return ok;
    }
public:
    explicit Pointer(QQuickWindow &w):window(w){}
    bool drag(QPoint p, QPoint distance) {
        if(!send(XCB_MOTION_NOTIFY,0,p))return false; QTest::qWait(80);
        if(!send(XCB_BUTTON_PRESS,1,p))return false; QTest::qWait(100);
        bool moved=true;
        for (int i=1;i<=8;++i) {moved &= send(XCB_MOTION_NOTIFY,0,p+distance*i/8);QTest::qWait(35);}
        const bool released=send(XCB_BUTTON_RELEASE,1,p+distance);QTest::qWait(100);return moved && released;
    }
};
QRect asRect(QJsonValue v) {const auto a=v.toArray();return a.size()==4?QRect(a[0].toInt(),a[1].toInt(),a[2].toInt(),a[3].toInt()):QRect();}
int run() {
    QJsonObject data{{"case","F053"},{"qt",qVersion()},{"scope","one private Qt Wayland output; ordinary manual Portal xdg_toplevel"},
        {"sceneCoordinates","nested output pixels, frame excludes decoration shadows"},
        {"qtCoordinates","client logical units; x/y do not establish global Wayland placement"}};
    const auto finish=[&](int code,const QString &reason){
        data.insert("exitCode",code);data.insert("reason",reason);
        QSaveFile f(QStringLiteral("/evidence/result.json"));const auto bytes=QJsonDocument(data).toJson(QJsonDocument::Indented);
        const bool saved=f.open(QIODevice::WriteOnly) && f.write(bytes)==bytes.size() && f.commit();
        f053::publish({{"e","result"},{"exitCode",code},{"reason",reason},{"saved",saved}});return saved?code:1;
    };
    Wire wire;std::vector<std::unique_ptr<Node>> nodes;
    QQuickWindow window;window.setFlags(Qt::Window|Qt::FramelessWindowHint);window.setTitle("F053 private display");window.resize(mode);window.setColor(QColor("#253442"));
    QWaylandQuickCompositor compositor;compositor.setSocketName("f053-private");compositor.setRetainedSelectionEnabled(false);compositor.setUseHardwareIntegrationExtension(false);
    QWaylandQuickOutput out(&compositor,&window);out.setSizeFollowsWindow(false);out.setScaleFactor(1);out.setPhysicalSize(QSize(600,420));
    const QWaylandOutputMode fixed(mode,60000);out.addMode(fixed,true);out.setCurrentMode(fixed);compositor.setDefaultOutput(&out);
    QWaylandXdgShell shell(&compositor);
    QObject::connect(&shell,&QWaylandXdgShell::toplevelCreated,&window,[&](QWaylandXdgToplevel *t,QWaylandXdgSurface *x){
        auto node=std::make_unique<Node>();auto *n=node.get();nodes.push_back(std::move(node));
        n->pid=x->surface()->client()->processId();n->top=t;n->xdg=x;n->surface=x->surface();
        n->item=new QWaylandQuickShellSurfaceItem(window.contentItem());n->item->setOutput(&out);n->item->setShellSurface(x);n->item->setPrimary();n->item->setMoveItem(n->item);
        n->item->setInputEventsEnabled(true); n->item->setAcceptedMouseButtons(Qt::AllButtons); n->item->setAcceptHoverEvents(true);
        QObject::connect(t,&QWaylandXdgToplevel::startMove,t,[n](QWaylandSeat *){++n->moves;});
        QObject::connect(t,&QWaylandXdgToplevel::startResize,t,[n](QWaylandSeat *,Qt::Edges){++n->resizes;});
        QObject::connect(n->surface,&QWaylandSurface::hasContentChanged,t,[&,n]{
            // QWaylandQuickOutput already sends surface.enter for this mapped view.
            if(n->surface && n->surface->hasContent()) compositor.defaultSeat()->setKeyboardFocus(n->surface);
        });
        t->sendConfigure(QSize(0,0),QList<QWaylandXdgToplevel::State>{}); // client selects its natural size
    });
    window.show();compositor.create();
    // qWaitFor pumps Qt without necessarily entering the normal aboutToBlock flush.
    QTimer transport; QObject::connect(&transport,&QTimer::timeout,&window,[&]{wl_display_flush_clients(compositor.display());}); transport.start(8);
    const std::unique_ptr<wl_protocol_logger,decltype(&wl_protocol_logger_destroy)> logger(wl_display_add_protocol_logger(compositor.display(),Wire::record,&wire),wl_protocol_logger_destroy);
    if(!compositor.isCreated() || !logger || !QTest::qWaitForWindowExposed(&window,1500) || window.size()!=mode)return finish(1,"private single output did not start at the fixed pixel mode");
    auto env=QProcessEnvironment::systemEnvironment();env.remove("DISPLAY");env.remove("XAUTHORITY");env.remove("WAYLAND_SOCKET");
    env.insert("WAYLAND_DISPLAY","f053-private");env.insert("QT_QPA_PLATFORM","wayland");env.insert("XDG_SESSION_TYPE","wayland");
    env.insert("QT_WAYLAND_SHELL_INTEGRATION","xdg-shell");env.insert("QT_WAYLAND_DECORATION","adwaita");
    env.insert("QT_QUICK_CONTROLS_STYLE","Fusion");env.insert("GSETTINGS_BACKEND","memory");
    env.insert("XDG_CONFIG_HOME","/tmp/f053-home/config");env.insert("XDG_DATA_HOME","/tmp/f053-home/data");env.insert("XDG_CACHE_HOME","/tmp/f053-home/cache");
    Client primary(env),cold(env),forward(env);Pointer pointer(window);
    auto cleanup=qScopeGuard([&]{for(auto *c:{&forward,&cold,&primary}) if(c->p.state()!=QProcess::NotRunning){if(!c->quit()){c->p.kill();c->p.waitForFinished(600);}}
        for(auto &n:nodes) if(n->item){n->item->setShellSurface(nullptr);delete n->item.data();}});
    const auto mapped=[&](qint64 pid)->Node *{for(auto it=nodes.rbegin();it!=nodes.rend();++it){auto *n=it->get();if(n->pid==pid && n->mapped() && n->top->title().contains(QStringLiteral("传送门")))return n;}return nullptr;};
    const auto snap=[&](const QString &stage,Client &app,int scale,Node *&n){
        if(!QTest::qWaitFor([&]{n=mapped(app.p.processId());return n && !n->xdg->windowGeometry().isEmpty();},3500)) return false;
        const bool screenObserved=QTest::qWaitFor([&]{return app.sample() && app.last.value("exposed").toBool() && app.last.value("visible").toBool() &&
            app.last.value("screenDpr").toDouble()==scale && out.currentMode()==fixed && out.scaleFactor()==scale &&
            wire.scale.value(n->surface->waylandClient()).contains(scale);},2200);
        const bool renderedAtScale=screenObserved && QTest::qWaitFor([&]{return app.sample() && app.last.value("windowDpr").toDouble()==scale &&
            n->surface->bufferSize()==n->surface->destinationSize()*scale;},1500);
        const QJsonObject row{{"qt",app.last},{"outputModePx",f053::size(out.currentMode().size())},{"outputScale",out.scaleFactor()},
            {"wireOutputScales",wire.scale.value(n->surface->waylandClient())},{"surfaceBufferPx",f053::size(n->surface->bufferSize())},
            {"surfaceBufferScale",n->surface->bufferScale()},{"surfaceLogicalSize",f053::size(n->surface->destinationSize())},
            {"xdgWindowGeometry",f053::rect(n->xdg->windowGeometry())},{"sceneFramePx",f053::rect(n->sceneRect())},
            {"nativeMoveRequests",n->moves},{"nativeResizeRequests",n->resizes},{"pointerButtonEvents",wire.buttons.value(n->surface->waylandClient())},
            {"screenObservedScale",screenObserved},{"windowRenderedAtScale",renderedAtScale},
            {"bufferMatchesOutputDpr",n->surface->bufferSize()==n->surface->destinationSize()*scale}};
        data.insert(stage,row);f053::publish({{"e",stage},{"row",row}});return screenObserved;
    };
    const auto capture=[&](Node *n,const QString &name){
        const QRect r=n->sceneRect().intersected(QRect(QPoint(),window.size())); if(r.isEmpty())return false;
        const auto band=QRect(r.topLeft(),QSize(std::min(620,r.width()),std::min(62,r.height())));
        return window.screen()->grabWindow(window.winId(),band.x(),band.y(),band.width(),band.height()).save("/evidence/"+name+".png");
    };
    Node *n=nullptr;primary.start();
    if(!snap("initial",primary,1,n))return finish(1,"production --portal did not map an observable, 1x ordinary Wayland toplevel");
    capture(n,"initial-chrome");
    const auto initialFrame=n->sceneRect();const auto initialSize=asRect(primary.last.value("qtGeometry")).size();
    const auto margins=primary.last.value("frameMargins").toArray();const auto native=n->surface->destinationSize();
    const int top=margins.size()==4?margins[1].toInt():0;
    // No client geometry setter, compositor placement override or synthetic xdg resize; the CSD must request the operation.
    if(top>0) pointer.drag(n->scene(QPointF(native.width()/2.0,qMax(3,top/2))).toPoint(),QPoint(96,55));
    const auto current=n->surface->destinationSize();
    const auto frameEdge=n->xdg->windowGeometry().bottomRight();
    pointer.drag(n->scene(QPointF(qMin(current.width()-1,frameEdge.x()),qMin(current.height()-1,frameEdge.y()))).toPoint(),QPoint(63,39));
    if(!snap("afterUserGestures",primary,1,n))return finish(1,"lost the product surface during user geometry changes");
    const QSize chosen=asRect(primary.last.value("qtGeometry")).size();const QRect placed=n->sceneRect();
    const bool moved=n->moves && placed.topLeft()!=initialFrame.topLeft(), resized=n->resizes && chosen!=initialSize;
    data.insert("userMoveObserved",moved);data.insert("userResizeObserved",resized);
    out.setScaleFactor(2);wl_display_flush_clients(compositor.display());
    if(!snap("scaled",primary,2,n))return finish(77,"no confirmed 2x product screen on the same fixed-mode output");
    const QRect scaled=n->sceneRect();const QSize scaledSize=asRect(primary.last.value("qtGeometry")).size();data.insert("scaleChangeVerified",true);
    capture(n,"scaled-chrome");const qint64 originalPid=primary.p.processId();const auto profile=primary.last.value("profile");
    n->top->sendClose();wl_display_flush_clients(compositor.display());
    const bool unmapped=QTest::qWaitFor([&]{return !mapped(originalPid);},2000);
    if(!unmapped || !primary.sample() || primary.last.value("visible").toBool(true))return finish(1,"production close did not hide/unmap the portal in its original process");
    data.insert("closed",primary.last);
    forward.start();if(!QTest::qWaitFor([&]{return forward.p.state()==QProcess::NotRunning;},2500) || forward.p.exitStatus()!=QProcess::NormalExit || forward.p.exitCode()!=0 ||
        !snap("reopened",primary,2,n))return finish(1,"second --portal invocation did not reopen the original primary");
    const QRect reopened=n->sceneRect();const QSize reopenedSize=asRect(primary.last.value("qtGeometry")).size();
    if(!primary.quit())return finish(1,"original primary did not exit normally");
    cold.start();if(!snap("coldRestart",cold,2,n) || cold.p.processId()==originalPid || cold.last.value("profile")!=profile)
        return finish(1,"cold production process did not map with the same private profile and 2x output");
    const QRect restarted=n->sceneRect();const QSize restartedSize=asRect(cold.last.value("qtGeometry")).size();capture(n,"restart-chrome");
    if(!cold.quit())return finish(1,"cold primary did not exit normally");
    data.insert("sizeRetainedOnScale",resized?QJsonValue(scaledSize==chosen):QJsonValue(QJsonValue::Null));
    data.insert("sizeRetainedOnReopen",resized?QJsonValue(reopenedSize==chosen):QJsonValue(QJsonValue::Null));
    data.insert("sizeRestoredOnRestart",resized?QJsonValue(restartedSize==chosen):QJsonValue(QJsonValue::Null));
    data.insert("placementRetainedOnReopen",moved?QJsonValue(reopened.topLeft()==scaled.topLeft()):QJsonValue(QJsonValue::Null));
    data.insert("placementRestoredOnRestart",moved?QJsonValue(restarted.topLeft()==scaled.topLeft()):QJsonValue(QJsonValue::Null));
    data.insert("completedAllStages",true);
    if(!resized || !moved)return finish(77,"scale, reopen and restart observed; non-default client decoration change not demonstrated on both axes");
    if(scaledSize!=chosen || reopenedSize!=chosen || restartedSize!=chosen || reopened.topLeft()!=scaled.topLeft() || restarted.topLeft()!=scaled.topLeft())
        return finish(2,"non-default Portal geometry not fully restored; see independent per-stage native and client measurements");
    for(const auto *phase : {"scaled","reopened","coldRestart"})
        if(!data.value(phase).toObject().value("windowRenderedAtScale").toBool())
            return finish(2,QStringLiteral("geometry retained, but the Portal did not submit a full-resolution frame at ")+QLatin1String(phase));
    return finish(0,"resized and moved Portal retained geometry across this output-scale transition, reopen and cold restart");
}
}
int main(int argc,char **argv){if(argc!=1 || !f053::isolated(false))return 64;QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);QGuiApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);return run();}
