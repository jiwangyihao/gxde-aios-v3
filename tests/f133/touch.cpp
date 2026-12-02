#include "../f135/isolation.h"
#include "../f135/samples.h"
#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <QJsonArray>
#include <QPointer>
#include <QProcess>
#include <QProcessEnvironment>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QSGRendererInterface>
#include <QTest>
#include <QWaylandQuickCompositor>
#include <QWaylandQuickItem>
#include <QWaylandQuickOutput>
#include <QWaylandOutputMode>
#include <QWaylandClient>
#include <QWaylandSeat>
#include <QWaylandDrag>
#include <QWaylandXdgShell>
#include <wayland-server-core.h>
#include <cstring>
#include <memory>

namespace {
struct Peer {
    QProcess process;
    QPointer<QWaylandSurface> surface;
    QWaylandQuickItem *item = nullptr;
    QHash<QString,QJsonObject> rows;
    QJsonArray touches;
    void start(const char *exe, const char *arg, const QProcessEnvironment &env) {
        process.setProcessEnvironment(env);
        process.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        QObject::connect(&process, &QProcess::readyReadStandardOutput, &process, [this,exe] {
            while (process.canReadLine()) {
                const auto row=QJsonDocument::fromJson(process.readLine()).object();
                const auto tag=row.value("e").toString();
                rows.insert(tag,row);
                if(tag=="portal-touch") touches.append(row);
                f135::publish({{"peer",exe},{"record",row}});
            }
        });
        process.start(QString::fromLatin1(exe), {QString::fromLatin1(arg)});
    }
    bool mapped() const {return surface && surface->hasContent() && item && item->view()->currentBuffer().hasContent();}
    bool touch(const char *phase,int id=-1) const {
        for (const auto &v:touches) {const auto r=v.toObject(); if(r.value("phase").toString()==QLatin1String(phase) &&
            (id<0 || r.value("id").toInt(-1)==id) && r.value("window")=="portalWindow" &&
            r.value("touchscreen").toBool() && r.value("spontaneous").toBool())return true;}
        return false;
    }
    QJsonObject sample(char command,const char *tag) {
        rows.remove(tag);
        if(process.write(&command,1)!=1 || !QTest::qWaitFor([&]{return rows.contains(tag);},1200))return {};
        return rows.value(tag);
    }
    bool close() {
        process.closeWriteChannel();
        if(!QTest::qWaitFor([&]{return process.state()==QProcess::NotRunning;},1500)) {process.kill();process.waitForFinished(600);return false;}
        return process.exitStatus()==QProcess::NormalExit && !process.exitCode();
    }
};
struct Wire {
    const wl_client *source=nullptr,*sink=nullptr;
    QJsonArray touchEvents;
    int pointerButtons=0,starts=0,offers=0,receives=0,drops=0;
    QHash<int,uint32_t> downs,ups;
    uint32_t startSerial=0;
    int dataSourceCancelled=0;
    static void event(void *data,wl_protocol_logger_type dir,const wl_protocol_logger_message *m) {
        auto &w=*static_cast<Wire*>(data);
        const auto *peer=wl_resource_get_client(m->resource);
        if(!peer || (peer!=w.source && peer!=w.sink))return;
        const char *name=m->message->name, *type=wl_resource_get_class(m->resource);
        if(dir==WL_PROTOCOL_LOGGER_EVENT && peer==w.source && !std::strcmp(type,"wl_touch")) {
            w.touchEvents.append(QString::fromLatin1(name));
            if(!std::strcmp(name,"down")) w.downs[m->arguments[3].i]=m->arguments[0].u;
            else if(!std::strcmp(name,"up")) w.ups[m->arguments[2].i]=m->arguments[0].u;
        } else if(dir==WL_PROTOCOL_LOGGER_EVENT && !std::strcmp(type,"wl_pointer") && !std::strcmp(name,"button")) ++w.pointerButtons;
        else if(dir==WL_PROTOCOL_LOGGER_REQUEST && peer==w.source && !std::strcmp(type,"wl_data_device") && !std::strcmp(name,"start_drag")) {
            ++w.starts;w.startSerial=m->arguments[3].u;
        } else if(peer==w.source && dir==WL_PROTOCOL_LOGGER_EVENT && !std::strcmp(type,"wl_data_source") && !std::strcmp(name,"cancelled")) {
            ++w.dataSourceCancelled;
        } else if(peer==w.sink && dir==WL_PROTOCOL_LOGGER_EVENT && !std::strcmp(type,"wl_data_device")) {
            if(!std::strcmp(name,"enter"))++w.offers;else if(!std::strcmp(name,"drop"))++w.drops;
        } else if(peer==w.sink && dir==WL_PROTOCOL_LOGGER_REQUEST && !std::strcmp(type,"wl_data_offer") && !std::strcmp(name,"receive"))++w.receives;
    }
};
int run(const QByteArray &mode) {
    constexpr int contact=7;
    const bool follow=mode=="touch-after-cancel", cancel=mode!="touch-release";
    const QString ending=follow?QStringLiteral("cancel-then-independent-tap"):cancel?QStringLiteral("cancel"):QStringLiteral("release");
    Wire wire; Peer src,dst;
    QJsonObject result{{"case","F133"},{"ending",ending},{"qt",qVersion()},{"scope","private Wayland wl_touch; not physical touchscreen hardware"}};
    int nativeStarts=0;
    const auto finish=[&](int rc,const QString &reason){
        result.insert("exitCode",rc);result.insert("reason",reason);result.insert("nativeDragStarts",nativeStarts);
        result.insert("qtTouchEvents",src.touches);result.insert("wlTouchEvents",wire.touchEvents);
        result.insert("nativePointerButtons",wire.pointerButtons);result.insert("startDragRequests",wire.starts);
        result.insert("touchDownSerial",qint64(wire.downs.value(contact)));result.insert("startDragSerial",qint64(wire.startSerial));
        result.insert("wireTargetEnter",wire.offers); result.insert("wireTargetDrop",wire.drops); result.insert("wireTargetReceive",wire.receives);
        for (const auto *s:{"ready","preview","active","settled","touch-state","error"}) if(src.rows.contains(s)) result.insert(QStringLiteral("source-")+s,src.rows.value(s));
        for (const auto *s:{"ready","hover","summary","drop","error"}) if(dst.rows.contains(s)) result.insert(QStringLiteral("target-")+s,dst.rows.value(s));
        QFile f(QStringLiteral("/evidence/result.json"));const auto bytes=QJsonDocument(result).toJson(QJsonDocument::Indented);
        const bool saved=f.open(QIODevice::WriteOnly) && f.write(bytes)==bytes.size() && f.flush();
        f135::publish({{"e","f133-result"},{"ending",ending},{"exitCode",rc},{"reason",reason},{"saved",saved}});return saved?rc:1;
    };
    QQuickWindow window;window.resize(1580,860);window.setTitle("F133 private Wayland touch");
    QWaylandQuickCompositor compositor;compositor.setSocketName("f135-touch");
    compositor.setRetainedSelectionEnabled(false);compositor.setUseHardwareIntegrationExtension(false);
    QWaylandQuickOutput output(&compositor,&window);output.setSizeFollowsWindow(true);output.setScaleFactor(1);
    output.addMode(QWaylandOutputMode(window.size(),60000),true);output.setCurrentMode(output.modes().first());compositor.setDefaultOutput(&output);
    QWaylandXdgShell shell(&compositor);
    QObject::connect(&shell,&QWaylandXdgShell::toplevelCreated,&window,[&](QWaylandXdgToplevel *top,QWaylandXdgSurface *xdg){
        auto *s=xdg->surface();const auto pid=s->client()->processId();
        Peer *p=pid==src.process.processId()?&src:pid==dst.process.processId()?&dst:nullptr;
        if(!p || p->surface)return;
        p->surface=s;p->item=new QWaylandQuickItem(window.contentItem());p->item->setInputEventsEnabled(false);p->item->setOutput(&output);
        p->item->setPosition(p==&src?QPointF(10,20):QPointF(1050,100));p->item->setSurface(s);p->item->setPrimary();
        top->sendConfigure(QSize(0,0),p==&src?QList<QWaylandXdgToplevel::State>{QWaylandXdgToplevel::ActivatedState}:QList<QWaylandXdgToplevel::State>{});
    });
    window.show();compositor.create();auto *seat=compositor.defaultSeat();
    const std::unique_ptr<wl_protocol_logger,decltype(&wl_protocol_logger_destroy)> log(wl_display_add_protocol_logger(compositor.display(),Wire::event,&wire),wl_protocol_logger_destroy);
    if(!log || !seat || !seat->touch() || !seat->drag() || !QTest::qWaitForWindowExposed(&window,1500))return finish(77,"no private native Wayland touch seat or rendered output");
    QObject::connect(seat->drag(),&QWaylandDrag::dragStarted,&window,[&]{++nativeStarts;});
    auto env=QProcessEnvironment::systemEnvironment();env.remove("DISPLAY");env.remove("XAUTHORITY");env.remove("WAYLAND_SOCKET");
    env.insert("QT_QPA_PLATFORM","wayland");env.insert("XDG_SESSION_TYPE","wayland");env.insert("WAYLAND_DISPLAY","f135-touch");
    env.insert("QT_WAYLAND_SHELL_INTEGRATION","xdg-shell");env.insert("QT_WAYLAND_DISABLE_WINDOWDECORATION","1");
    for(const char *k:{"XDG_DATA_HOME","XDG_CONFIG_HOME","XDG_CACHE_HOME"}) {const auto path=QStringLiteral("/tmp/")+QLatin1String(k);if(!QDir().mkpath(path))return finish(1,"private profile creation failed");env.insert(k,path);}
    dst.start("/w5/sink","observe-touch",env);env.insert("W5_OBSERVE_NATIVE_TOUCH","1");
    if(follow)env.insert("W5_OBSERVE_TOUCH_TAP","1");
    src.start("/w5/source","accept-unpinned",env);
    auto cleanup=qScopeGuard([&]{if(src.process.state()!=QProcess::NotRunning)src.close(); if(dst.process.state()!=QProcess::NotRunning)dst.close();
        if(src.item)src.item->setSurface(nullptr);if(dst.item)dst.item->setSurface(nullptr);});
    if(!QTest::qWaitFor([&]{return src.mapped() && dst.mapped() && src.rows.contains("ready") && dst.rows.contains("ready");},6500))return finish(1,"both independent source and receiving xdg toplevels must be mapped before touching");
    wire.source=src.surface->waylandClient();wire.sink=dst.surface->waylandClient();const auto ready=src.rows.value("ready");
    const QPointF handle(ready.value("hx").toDouble(),ready.value("hy").toDouble());
    if(wire.source==wire.sink || !ready.value("selected").toBool() || ready.value("pinned").toBool(true) || !src.item->contains(handle) ||
       src.surface->destinationSize()!=QSize(ready.value("width").toInt(),ready.value("height").toInt()))return finish(1,"selected unpinned production handle or target identity not established");
    const auto frame = [&] {
        seat->sendTouchFrameEvent(src.surface->client());
        wl_display_flush_clients(compositor.display());
    };
    seat->setKeyboardFocus(src.surface);
    // Only the compositor sends this contact. Never route a data-device drop, mouse
    // button or an up for the cancelled drag as part of the independent tap.
    const auto tap=[&](int id,const QJsonArray &xy){
        QJsonObject r{{"contact",id},{"point",xy}};
        if(xy.size()!=2 || !xy[0].isDouble() || !xy[1].isDouble())return r;
        const QPointF p(xy[0].toDouble(),xy[1].toDouble());
        if(!src.item->contains(p) || wire.downs.contains(id))return r;
        const auto serial=seat->sendTouchPointPressed(src.surface,id,p);frame();
        const bool downSeen=QTest::qWaitFor([&]{return src.touch("down",id);},220);
        seat->sendTouchPointReleased(src.surface,id,p);frame();
        const bool upSeen=QTest::qWaitFor([&]{return src.touch("up",id);},650);
        r.insert("downSerial",qint64(wire.downs.value(id)));r.insert("upSerial",qint64(wire.ups.value(id)));
        r.insert("wirePair",serial && wire.downs.value(id)==serial && wire.ups.value(id)!=0);
        r.insert("qtDown",downSeen);r.insert("qtUp",upSeen);r.insert("snapshot",src.sample('p',"touch-state"));
        return r;
    };
    if(follow){
        const auto guard=tap(18,ready.value("guardTap").toArray());
        const auto gs=guard.value("snapshot").toObject();result.insert("ordinaryTapToGuard",guard);
        if(!guard.value("wirePair").toBool() || !guard.value("qtDown").toBool() || !guard.value("qtUp").toBool() || !gs.value("guardOnly").toBool())
            return finish(1,"ordinary native touch did not select the independently identified guard tile");
        const auto source=tap(19,gs.value("sourceTap").toArray());const auto ss=source.value("snapshot").toObject();
        result.insert("ordinaryTapBackToSource",source);
        if(!source.value("wirePair").toBool() || !source.value("qtDown").toBool() || !source.value("qtUp").toBool() || !ss.value("sourceOnly").toBool() ||
           wire.starts || wire.drops || wire.receives || wire.pointerButtons)return finish(1,"ordinary native touch did not restore the source selection without starting a drag");
    }
    const auto down=seat->sendTouchPointPressed(src.surface,contact,handle);frame();
    if(!QTest::qWaitFor([&]{return src.touch("down",contact);},1600)) return finish(77,"no spontaneous native touch-down observed on the actual production window");
    for(int delta:{5,18,44,76}) {seat->sendTouchPointMoved(src.surface,contact,handle+QPointF(delta,0));frame();QTest::qWait(35);}
    const QPointF local(55,85), scene=dst.item->mapToScene(local), sourceLocal=src.item->mapFromScene(scene);
    if(!dst.item->contains(local) || !QRectF(QPointF(),window.size()).contains(scene) || src.item->contains(sourceLocal))return finish(1,"touch hit testing did not identify a distinct receiver");
    seat->sendTouchPointMoved(src.surface,contact,sourceLocal);frame();
    const bool started=QTest::qWaitFor([&]{return nativeStarts==1 && seat->drag()->origin()==src.surface && src.rows.contains("active");},750);
    const bool serialBound=down && wire.downs.value(contact)==down && wire.startSerial==down && wire.starts==1;
    if(started) seat->drag()->dragMove(dst.surface,local); // actual compositor hit test above; send an offer, not a payload
    wl_display_flush_clients(compositor.display()); // queued enter is not proof the independent client has seen it
    const bool negotiated=started && QTest::qWaitFor([&]{return dst.rows.value("hover").value("willing").toBool();},1000);
    result.insert("dragActiveBeforeEnding",started);result.insert("touchSerialBound",serialBound);result.insert("hoverBeforeEnding",negotiated);
    if(follow && (src.touch("cancel") || wire.touchEvents.contains(QStringLiteral("cancel"))))
        return finish(1,"a cancellation preceded the tested terminal event");
    // On cancellation only send the native touch cancellation. Do not cancel the data-device here, drop, or release a mouse button.
    if(cancel) seat->sendTouchCancelEvent(src.surface->client());
    else {seat->sendTouchPointReleased(src.surface,contact,sourceLocal);frame();
          if(negotiated && seat->drag()->origin()==src.surface && src.rows.value("settled").isEmpty()) seat->drag()->drop();}
    wl_display_flush_clients(compositor.display());
    QTest::qWaitFor([&]{return src.touch(cancel?"cancel":"up") && (!started || src.rows.contains("settled"));},1100);
    const auto st=src.sample('p',"touch-state"), sums=dst.sample('s',"summary");
    if(st.isEmpty() || sums.isEmpty())return finish(1,"missing fresh source or receiver readback after terminal touch");
    const auto hover=dst.rows.value("hover"), drop=dst.rows.value("drop");
    result.insert("sampledBeforeCleanup",true);
    const bool retained=st.value("id")==ready.value("id") && st.value("guard")==ready.value("guard") && st.value("kept").toBool() && st.value("guardKept").toBool() &&
        st.value("count").toInt()==2 && st.value("cancelRequests").toInt(-1)==0;
    const bool ended=src.touch(cancel?"cancel":"up");
    const bool unexpected=cancel && (wire.drops || wire.receives || sums.value("drops").toInt(-1)!=0 || sums.value("reads").toInt(-1)!=0 || sums.value("accepts").toInt(-1)!=0);
    if(unexpected || !retained || wire.pointerButtons)return finish(1,"unintended delivery, missing original row, or mouse substitution");
    if(!src.touch("motion") || !started || !serialBound || !negotiated || hover.value("reads").toInt(-1)!=0)
        return finish(77,"native touch drag and independent target negotiation not established before its ending");
    if(!ended) return finish(77,"compositor dispatched terminal touch but the production window did not observe that terminal Qt touch event before cleanup");
    if(follow){
        result.insert("beforeIndependentTap",st);result.insert("targetBeforeIndependentTap",sums);
        if(!st.value("sourceOnly").toBool() || wire.ups.contains(contact))return finish(1,"cancelled contact was released or the source was no longer the sole selection");
        const auto second=tap(21,st.value("guardTap").toArray()), after=second.value("snapshot").toObject(), target=dst.sample('s',"summary");
        result.insert("afterCancelTapToGuard",second);result.insert("targetAfterIndependentTap",target);
        result.insert("wlDataSourceCancelled",wire.dataSourceCancelled);
        result.insert("originStillReported",seat->drag()->origin()==src.surface);
        const bool complete=second.value("wirePair").toBool() && !after.isEmpty() && !target.isEmpty() && wire.starts==1 &&
            !wire.ups.contains(contact) && !wire.pointerButtons && after.value("cancelRequests").toInt(-1)==0;
        if(!complete)return finish(1,"missing independent wire contact or live, unmodified source/receiver readback; no final-state claim");
        const bool noTransfer=wire.drops==0 && wire.receives==0 && target.value("drops").toInt(-1)==0 &&
            target.value("reads").toInt(-1)==0 && target.value("accepts").toInt(-1)==0;
        const bool originalIntact=after.value("kept").toBool() && after.value("guardKept").toBool() && after.value("count").toInt(-1)==2;
        const bool recovered=second.value("qtDown").toBool() && second.value("qtUp").toBool() && after.value("guardOnly").toBool() &&
            after.value("deliveryReturned").toBool() && !after.value("dragging").toBool() && originalIntact && noTransfer;
        result.insert("observedBeforeTeardown",true);result.insert("gestureRecoveryObserved",recovered);
        if(!noTransfer || !originalIntact)return finish(1,"delivery or loss observed after cancellation; independent tap was not a drop");
        // The CTest name denotes a completed observation, not a product pass. A still-live
        // drag is reportable evidence; never stop it to manufacture a recovery result.
        return finish(0,recovered?"new touch selected the guard after the old drag returned, without transfer":
                      "cancel and independent tap observed; full recovery not observed before teardown");
    }
    if(st.value("dragging").toBool() || !st.value("deliveryReturned").toBool()) return finish(77,"touch reached the product, but did not terminate its native drag before teardown; no inferred cancellation");
    if(!cancel && (sums.value("accepts").toInt()!=1 || sums.value("reads").toInt()!=1 || sums.value("drops").toInt()!=1 ||
       wire.drops!=1 || wire.receives!=1 || !drop.value("eof").toBool() || drop.value("mime")!="text/plain" ||
       drop.value("bytes64").toString().toLatin1()!=f135::sample("accept-unpinned").toBase64())) return finish(1,"normal native touch release did not deliver one complete original text/plain payload");
    if(!src.close() || !dst.close())return finish(1,"native participants did not exit cleanly");
    return finish(0,cancel?"real touch cancelled without delivery or consuming source":"real touch released to one independent receiver");
}
}
int main(int argc,char **argv){
    if(argc!=2 || !f135::isolated() || qgetenv("QT_QPA_PLATFORM")!="xcb") return 64;
    const QByteArray which(argv[1]);if(which!="touch-cancel" && which!="touch-release" && which!="touch-after-cancel")return 64;
    QQuickWindow::setGraphicsApi(QSGRendererInterface::Software);QGuiApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);
    return run(which);
}
