#include "display.h"
#include "common.h"
#include <QCoreApplication>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QProcess>
#include <QThread>
#include <cstdio>
#include <stdexcept>

namespace {
using f051::rect;
void need(bool ok,const char *why) {if(!ok) throw std::runtime_error(why);}
template<class F> bool until(F predicate,int timeout=3000) {
    QElapsedTimer timer;timer.start();
    do {if(predicate()) return true;QThread::msleep(25);} while(timer.elapsed()<timeout);
    return predicate();
}
class Child : public QProcess {
public:
    ~Child() override {if(state()!=NotRunning) {terminate();if(!waitForFinished(1200)) {kill();waitForFinished(1200);}}}
};
class Todo : public Child {
public:
    Todo() {
        setProcessChannelMode(QProcess::ForwardedErrorChannel);start("/w5/todo",{"--todo"});
        need(waitForStarted(3000),"could not start production --todo with observer");
    }
    QJsonObject ask(char c='s') {
        const auto pid=processId();need(pid>1 && write(&c,1)==1 && waitForBytesWritten(1000),"cannot reach owned application");
        QElapsedTimer t;t.start();
        while(!canReadLine() && t.elapsed()<5000 && state()!=NotRunning) waitForReadyRead(100);
        const auto o=QJsonDocument::fromJson(readLine()).object();
        need(o["pid"].toInteger()==pid,"missing observation from requested application process");return o;
    }
    void closeNormally() {
        const auto closed=ask('q');need(closed["closedThroughProduction"].toBool(),"Todo did not handle close by hiding");
        need((state()==NotRunning || waitForFinished(2500)) && exitStatus()==NormalExit && exitCode()==0,"abnormal application exit");
    }
};
class Log final {
    QFile f{"/evidence/observations.jsonl"};
public:
    Log() {need(f.open(QIODevice::WriteOnly|QIODevice::NewOnly),"cannot create fresh evidence log");}
    void put(const QJsonObject &o) {
        const auto bytes=QJsonDocument(o).toJson(QJsonDocument::Compact)+'\n';
        need(f.write(bytes)==bytes.size() && f.flush(),"could not persist evidence");
    }
};
const QString manifest=QStringLiteral("/tmp/f051-home/.local/share/GXDE/gxde-aios-desktop/desk/desk.json");
QJsonObject saved() {
    QFile f(manifest);if(!f.exists()) return {{"present",false}};
    need(f.open(QIODevice::ReadOnly),"cannot read app-owned DeskStore manifest");
    QJsonParseError error;const auto doc=QJsonDocument::fromJson(f.readAll(),&error);
    need(error.error==QJsonParseError::NoError && doc.isObject(),"malformed app-owned manifest");
    const auto obj=doc.object(), g=obj["todoGeometry"].toObject();
    return {{"present",true},{"abovePreference",obj["todoOnTop"]},
            {"geometry",g.isEmpty()?QJsonArray{}:QJsonArray{g["x"],g["y"],g["width"],g["height"]}}};
}
struct Sample {
    QJsonObject qt, native, server, disk;
    QRect work() const {return rect(server["work"].toArray());}
    QRect screen() const {return rect(server["root"].toArray());}
    QRect client() const {return rect(native["client"].toArray());}
    QRect frame() const {return rect(native["frame"].toArray());}
    QRect stored() const {return rect(disk["geometry"].toArray());}
    bool savedInside() const {return !stored().isEmpty() && work().contains(stored());}
    bool nativeUsable() const {return native["frameInWorkspace"].toBool() && native["controlCentersReachable"].toBool();}
};
Sample readSample(DisplayProbe &x,Todo &app) {
    Sample s;s.qt=app.ask();s.server=x.layout();
    if(s.qt["todo"].toBool()) {
        need(s.qt["manifest"].toString()==manifest,"private application data path mismatch");
        s.native=x.client(s.qt["xid"].toInteger(),app.processId(),s.qt["controls"].toObject());
        s.disk=saved();
    }
    return s;
}
bool recorded(const Sample &s) {
    return s.native["owned"].toBool() && s.native["mapped"].toBool() && s.qt["visible"].toBool() &&
        s.qt["controls"].toObject().size()==3 && !s.frame().isEmpty() && s.client()==rect(s.qt["client"].toArray());
}
Sample settle(DisplayProbe &x,Todo &app) {
    // Let both the WM configure sequence and the real 300 ms save coalesce.
    QElapsedTimer quiet;quiet.start();Sample previous,current;
    const bool ok=until([&]{
        current=readSample(x,app);
        if(!recorded(current) || current.qt!=previous.qt || current.native!=previous.native ||
            current.server!=previous.server || current.disk!=previous.disk) quiet.restart();
        previous=current;return recorded(current) && quiet.elapsed()>=420;
    },5000);
    need(ok,"no stable production Todo mapping, matching client coordinates and three controls");return current;
}
void note(Log &log,const QString &stage,const Sample &s) {
    log.put({{"stage",stage},{"app",s.qt},{"native",s.native},{"display",s.server},{"saved",s.disk},
        {"savedInWork",s.savedInside()},{"savedMatchesQt",s.stored()==rect(s.qt["geometry"].toArray())}});
    qInfo().noquote()<<stage<<"pid"<<s.qt["pid"].toInteger()<<"root/work"<<s.screen()<<s.work()
        <<"native frame"<<s.frame()<<"saved"<<s.stored()<<"controls reachable"<<s.native["controlCentersReachable"].toBool()
        <<"Qt screen/work events"<<s.qt["geometryEvents"].toInt()<<s.qt["availableEvents"].toInt();
}
void waitServer(DisplayProbe &x,QRect root,QRect work,bool dock) {
    need(until([&]{const auto r=x.layout();return rect(r["root"].toArray())==root && rect(r["crtc"].toArray())==root &&
        rect(r["work"].toArray())==work && r["connected"].toBool() && r["dockMapped"].toBool()==dock;}),
        "display service/WM did not acknowledge requested root, CRTC and workarea");
}
bool seenNow(const Sample &s) {
    return s.screen()==rect(s.qt["screen"].toArray()) && s.work()==rect(s.qt["available"].toArray());
}
bool delivered(const Sample &before,const Sample &after,bool modeChange) {
    if(!seenNow(after) || after.qt["pid"]!=before.qt["pid"] ||
        after.qt["availableEvents"].toInt()<=before.qt["availableEvents"].toInt() ||
        rect(after.qt["lastAvailableEvent"].toArray())!=after.work()) return false;
    return !modeChange || (after.qt["geometryEvents"].toInt()>before.qt["geometryEvents"].toInt() &&
        rect(after.qt["lastGeometryEvent"].toArray())==after.screen());
}
Sample place(DisplayProbe &x,Todo &app,QPoint pos) {
    const auto before=settle(x,app);x.move(before.qt["xid"].toInteger(),app.processId(),pos);
    const auto s=settle(x,app);
    // NorthWestGravity names the managed frame. Accommodate its measured decoration ONLY for confirming placement;
    // unchanged-layout restoration below compares actual rectangles exactly, not with a rounding threshold.
    const auto margins=s.client().topLeft()-s.frame().topLeft();const auto delta=s.frame().topLeft()-pos;
    need(qAbs(delta.x())<=qAbs(margins.x())+1 && qAbs(delta.y())<=qAbs(margins.y())+1 &&
        s.nativeUsable() && s.savedInside() && s.stored()==rect(s.qt["geometry"].toArray()),"large-layout WM move did not reach/persist the chosen location");
    return s;
}
void closeAndCheck(Log &log,Todo &app,const Sample &last,const QString &stage) {
    const auto pid=app.processId();app.closeNormally();const auto disk=saved();
    log.put({{"stage",stage},{"pid",pid},{"normalExit",true},{"saved",disk}});
    need(disk["geometry"]==last.disk["geometry"],"closing changed last stable saved geometry");
}
int run(Log &log) {
    need(!QFileInfo::exists(manifest),"refusing nonempty fixture profile");
    DisplayProbe x;Child wm;wm.setProcessChannelMode(QProcess::ForwardedErrorChannel);
    QFile rc("/tmp/f051-openbox.xml");need(rc.open(QIODevice::WriteOnly),"cannot create private Openbox rc");
    rc.write("<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew></focus></openbox_config>");rc.close();
    wm.start("openbox",{"--sm-disable","--config-file",rc.fileName(),"--startup","/usr/bin/touch /run/f051/wm-ready"});
    need(wm.waitForStarted(2000) && until([&]{return QFileInfo::exists("/run/f051/wm-ready") && x.wmReady();}),"private Openbox not ready");
    const QRect large(0,0,1600,1000),compact(0,0,1024,768),reserved(0,0,1080,1000);
    waitServer(x,large,large,false);
    log.put({{"stage","initial-display"},{"privateHomeEmpty",true},{"display",x.layout()},
        {"placement","_NET_MOVERESIZE_WINDOW addressed to the PID-checked Todo; no input events"},
        {"interactionEvidence","native map, focus and topmost hit tests at real control centers; no clicks or screenshots"}});
    Sample seed;QPoint intended;QJsonObject verdicts;bool passed=true;
    const auto classify=[&](const QString &stage,const Sample &s,bool layoutEvidence,bool identityOrLocation=true) {
        const bool policy=layoutEvidence && identityOrLocation && s.nativeUsable() && s.savedInside();
        const QJsonObject observation{{"displaySeenByApp",layoutEvidence},{"locationOrIdentityMatches",identityOrLocation},
            {"frameInside",s.native["frameInWorkspace"]},{"clientInside",s.native["clientInWorkspace"]},
            {"requiredCentersReachable",s.native["controlCentersReachable"]},{"persistedInside",s.savedInside()},
            {"mapped",s.native["mapped"]},{"pass",policy}};
        verdicts[stage]=observation;passed=passed && policy;
    };
    {Todo app;const Sample initial=settle(x,app);note(log,"initial-open",initial);
        intended={large.width()-initial.frame().width()-20,large.height()-initial.frame().height()-24};
        seed=place(x,app,intended);need(seed.frame()!=initial.frame(),"seed was not a real WM move");
        note(log,"chosen-large",seed);closeAndCheck(log,app,seed,"closed-large");}
    Sample savedForDock,savedForCompact;
    {Todo app;auto s=settle(x,app);note(log,"same-layout-cold",s);
        const bool same=s.qt["pid"]!=seed.qt["pid"] && s.frame()==seed.frame() && s.client()==seed.client() && s.stored()==seed.stored();
        classify("same-layout-cold",s,seenNow(s),same);
        x.reserveRight(large.width()-reserved.width());waitServer(x,large,reserved,true);
        auto changed=settle(x,app);note(log,"live-workarea",changed);classify("live-workarea",changed,delivered(s,changed,false));
        x.releaseReservation();waitServer(x,large,large,false);
        savedForDock=place(x,app,intended);note(log,"restaged-for-cold-workarea",savedForDock);
        closeAndCheck(log,app,savedForDock,"closed-before-workarea");}
    // No process with this profile is running during either cold layout change. No test writes to the profile.
    x.reserveRight(large.width()-reserved.width());waitServer(x,large,reserved,true);
    log.put({{"stage","before-cold-workarea"},{"saved",saved()},{"display",x.layout()}});
    {Todo app;auto cold=settle(x,app);note(log,"cold-workarea",cold);classify("cold-workarea",cold,seenNow(cold),cold.qt["pid"]!=savedForDock.qt["pid"]);
        x.releaseReservation();waitServer(x,large,large,false);
        const auto before=place(x,app,intended);note(log,"before-live-mode",before);
        x.setCompact(true);waitServer(x,compact,compact,false);
        const auto changed=settle(x,app);note(log,"live-mode",changed);classify("live-mode",changed,delivered(before,changed,true));
        x.setCompact(false);waitServer(x,large,large,false);
        savedForCompact=place(x,app,intended);note(log,"restaged-for-cold-mode",savedForCompact);
        closeAndCheck(log,app,savedForCompact,"closed-before-mode");}
    x.setCompact(true);waitServer(x,compact,compact,false);
    log.put({{"stage","before-cold-mode"},{"saved",saved()},{"display",x.layout()}});
    {Todo app;auto cold=settle(x,app);note(log,"cold-mode",cold);classify("cold-mode",cold,seenNow(cold),cold.qt["pid"]!=savedForCompact.qt["pid"]);
        // A legitimate consumer may only repair its persisted record during close. Record that separately.
        app.closeNormally();log.put({{"stage","final-close"},{"saved",saved()},{"normalExit",true}});}
    log.put({{"stage","summary"},{"checks",verdicts},{"exit",passed?0:2}});
    qInfo().noquote()<<QJsonDocument(verdicts).toJson(QJsonDocument::Compact);
    return passed?0:2;
}
}
int main(int argc,char **argv) {
    if(!f051::isolated() || argc!=1) return 64;
    QCoreApplication app(argc,argv);
    try {Log log;try {return run(log);} catch(const std::exception &e) {
        log.put({{"stage","incomplete"},{"reason",QString::fromUtf8(e.what())}});throw;
    }} catch(const std::exception &e) {qCritical("F051 incomplete: %s",e.what());return 1;}
}
