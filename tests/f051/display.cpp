#include "display.h"
#include "common.h"
#include <QList>
#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/extensions/Xrandr.h>
#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace {
void require(bool test, const char *why) { if(!test) throw std::runtime_error(why); }
using Resources = std::unique_ptr<XRRScreenResources,decltype(&XRRFreeScreenResources)>;
using Output = std::unique_ptr<XRROutputInfo,decltype(&XRRFreeOutputInfo)>;
using Crtc = std::unique_ptr<XRRCrtcInfo,decltype(&XRRFreeCrtcInfo)>;
}
struct DisplayProbe::State {
    Display *d=nullptr; Window root=0,dock=0;
    RROutput output=0; RRCrtc crtc=0; RRMode original=0,small=0;
    int major=0,minor=0,mmW=0,mmH=0;
    QSize large;
    Atom atom(const char *name) const { return XInternAtom(d,name,False); }
    Resources resources() const {
        Resources p(XRRGetScreenResources(d,root),XRRFreeScreenResources);
        require(bool(p),"cannot query RandR resources"); return p;
    }
    QList<unsigned long> words(Window w, const char *key, Atom type) const {
        Atom actual=None; int format=0; unsigned long n=0,after=0; unsigned char *raw=nullptr;
        const int rc=XGetWindowProperty(d,w,atom(key),0,1024,False,type,&actual,&format,&n,&after,&raw);
        QList<unsigned long> out;
        if(rc==Success && actual==type && format==32 && !after && raw) {
            const auto *p=reinterpret_cast<const unsigned long *>(raw);out.assign(p,p+n);
        }
        if(raw) XFree(raw);
        return out;
    }
    QRect geometry(Window w) const {
        Window rootOf=0,under=0;int ignoredX=0,ignoredY=0,x=0,y=0;unsigned width=0,height=0,border=0,depth=0;
        if(!XGetGeometry(d,w,&rootOf,&ignoredX,&ignoredY,&width,&height,&border,&depth) ||
           !XTranslateCoordinates(d,w,root,0,0,&x,&y,&under)) return {};
        return QRect(x,y,int(width),int(height));
    }
    Window frameOf(Window w) const {
        for(int depth=0;w!=root && depth<16;++depth) {
            Window r=0,parent=0,*children=nullptr;unsigned count=0;
            if(!XQueryTree(d,w,&r,&parent,&children,&count)) return None;
            if(children) XFree(children);
            if(parent==root) return w;
            if(!parent) break;
            w=parent;
        }
        return None;
    }
    bool owned(Window w,qint64 pid) const {
        return pid>1 && words(w,"_NET_WM_PID",XA_CARDINAL)==QList<unsigned long>{static_cast<unsigned long>(pid)} &&
               words(root,"_NET_CLIENT_LIST",XA_WINDOW).contains(w);
    }
    QRect work() const {
        const auto index=words(root,"_NET_CURRENT_DESKTOP",XA_CARDINAL), a=words(root,"_NET_WORKAREA",XA_CARDINAL);
        if(index.size()!=1 || index[0]>=static_cast<unsigned long>(a.size()/4)) return {};
        const auto i=qsizetype(index[0]*4);return {int(a[i]),int(a[i+1]),int(a[i+2]),int(a[i+3])};
    }
    void framebuffer(QSize size) {
        XRRSetScreenSize(d,root,size.width(),size.height(),std::max(1,qRound(double(mmW)*size.width()/large.width())),
                         std::max(1,qRound(double(mmH)*size.height()/large.height())));
        XSync(d,False);
        require(geometry(root).size()==size,"X server did not adopt requested framebuffer size");
    }
    ~State() { if(d) XCloseDisplay(d); }
};
DisplayProbe::DisplayProbe():s(std::make_unique<State>()) {
    require(f051::isolated(),"private F051 namespaces required");
    s->d=XOpenDisplay(nullptr);require(s->d,"private X display unavailable");s->root=DefaultRootWindow(s->d);
    s->large=s->geometry(s->root).size();require(s->large==QSize(1600,1000),"unexpected initial server geometry");
    require(XRRQueryVersion(s->d,&s->major,&s->minor),"private server has no RandR");
    auto r=s->resources();require(r->noutput==1 && r->ncrtc==1,"test needs exactly one native output and CRTC");
    s->output=r->outputs[0];Output out(XRRGetOutputInfo(s->d,r.get(),s->output),XRRFreeOutputInfo);
    require(out && out->connection==RR_Connected && out->crtc,"virtual output not connected");s->crtc=out->crtc;
    Crtc c(XRRGetCrtcInfo(s->d,r.get(),s->crtc),XRRFreeCrtcInfo);require(c && c->mode && c->rotation==RR_Rotate_0,"unexpected CRTC");s->original=c->mode;
    s->mmW=DisplayWidthMM(s->d,DefaultScreen(s->d));s->mmH=DisplayHeightMM(s->d,DefaultScreen(s->d));
}
DisplayProbe::~DisplayProbe()=default;
bool DisplayProbe::wmReady() const {
    const auto wm=s->words(s->root,"_NET_SUPPORTING_WM_CHECK",XA_WINDOW);
    return wm.size()==1 && s->words(wm[0],"_NET_SUPPORTING_WM_CHECK",XA_WINDOW)==wm &&
           s->words(s->root,"_NET_SUPPORTED",XA_ATOM).contains(s->atom("_NET_MOVERESIZE_WINDOW")) && !s->work().isEmpty();
}
QJsonObject DisplayProbe::layout() const {
    auto r=s->resources();Output o(XRRGetOutputInfo(s->d,r.get(),s->output),XRRFreeOutputInfo);
    Crtc c(XRRGetCrtcInfo(s->d,r.get(),s->crtc),XRRFreeCrtcInfo);
    require(c && o,"RandR output disappeared");
    XWindowAttributes dock{}; const bool dockMapped=s->dock && XGetWindowAttributes(s->d,s->dock,&dock) && dock.map_state==IsViewable;
    return {{"root",f051::rect(s->geometry(s->root))},{"work",f051::rect(s->work())},
        {"randr",QStringLiteral("%1.%2").arg(s->major).arg(s->minor)},{"outputs",r->noutput},{"crtcs",r->ncrtc},
        {"outputName",QString::fromLatin1(o->name,o->nameLen)},{"connected",o->connection==RR_Connected},
        {"crtc",f051::rect(QRect(c->x,c->y,int(c->width),int(c->height)))},{"mode",qint64(c->mode)},
        {"dockMapped",dockMapped},{"dockRect",dockMapped?f051::rect(s->geometry(s->dock)):QJsonArray{}}};
}
QJsonObject DisplayProbe::client(qint64 xid,qint64 pid,const QJsonObject &controls) const {
    const Window w=Window(xid);if(!w || !s->owned(w,pid)) return {{"owned",false}};
    XWindowAttributes a{};const Window f=s->frameOf(w);if(!f || !XGetWindowAttributes(s->d,w,&a)) return {{"owned",false}};
    const auto client=s->geometry(w),frame=s->geometry(f),work=s->work(),root=s->geometry(s->root);
    Window focus=0;int revert=0;XGetInputFocus(s->d,&focus,&revert);
    bool operable=!controls.isEmpty();QJsonObject hits;
    for(auto it=controls.begin();it!=controls.end();++it) {
        const auto item=it.value().toObject();const auto bounds=f051::rect(item["rect"].toArray());const QPoint at=bounds.center();
        Window child=None;int x=0,y=0;
        const bool screen=root.contains(at),available=work.contains(at);
        const bool hit=screen && XTranslateCoordinates(s->d,s->root,s->root,at.x(),at.y(),&x,&y,&child) && child==f && client.contains(at);
        const bool usable=item["enabled"].toBool() && item["visible"].toBool() && !bounds.isEmpty() && available && hit;
        hits[it.key()] = QJsonObject{{"center",QJsonArray{at.x(),at.y()}},{"insideScreen",screen},{"insideWork",available},
            {"ownClientTopmostAtCenter",hit},{"reachableCenter",usable}};
        operable=operable && usable;
    }
    return {{"owned",true},{"mapped",a.map_state==IsViewable},{"client",f051::rect(client)},{"frame",f051::rect(frame)},
        {"frameInWorkspace",work.contains(frame)},{"clientInWorkspace",work.contains(client)},
        {"visibleIntersection",f051::rect(client.intersected(root))},{"workIntersection",f051::rect(client.intersected(work))},
        {"above",s->words(w,"_NET_WM_STATE",XA_ATOM).contains(s->atom("_NET_WM_STATE_ABOVE"))},
        {"focusOnTodo",focus==w},{"activeTodo",s->words(s->root,"_NET_ACTIVE_WINDOW",XA_WINDOW).contains(w)},
        {"hitTests",hits},{"controlCentersReachable",operable && controls.size()==3}};
}
void DisplayProbe::move(qint64 xid,qint64 pid,QPoint pos) {
    const auto w=Window(xid);require(s->owned(w,pid),"refusing to move anything but this owned Todo client");
    XEvent event{};auto &m=event.xclient;m.type=ClientMessage;m.display=s->d;m.window=w;m.message_type=s->atom("_NET_MOVERESIZE_WINDOW");m.format=32;
    m.data.l[0]=NorthWestGravity | (1L<<8) | (1L<<9) | (2L<<12);m.data.l[1]=pos.x();m.data.l[2]=pos.y();
    require(XSendEvent(s->d,s->root,False,SubstructureNotifyMask|SubstructureRedirectMask,&event),"WM refused move request");XFlush(s->d);
}
void DisplayProbe::reserveRight(int width) {
    const auto g=s->geometry(s->root);require(!s->dock && width>0 && width<g.width(),"invalid private panel width");
    s->dock=XCreateSimpleWindow(s->d,s->root,g.width()-width,0,width,g.height(),0,0,0);
    const auto type=s->atom("_NET_WM_WINDOW_TYPE_DOCK");
    XChangeProperty(s->d,s->dock,s->atom("_NET_WM_WINDOW_TYPE"),XA_ATOM,32,PropModeReplace,reinterpret_cast<const unsigned char *>(&type),1);
    unsigned long strut[12]{};strut[1]=width;strut[7]=g.height()-1;
    XChangeProperty(s->d,s->dock,s->atom("_NET_WM_STRUT_PARTIAL"),XA_CARDINAL,32,PropModeReplace,reinterpret_cast<unsigned char *>(strut),12);
    XChangeProperty(s->d,s->dock,s->atom("_NET_WM_STRUT"),XA_CARDINAL,32,PropModeReplace,reinterpret_cast<unsigned char *>(strut),4);
    // Only this owned dock's hints are set; Openbox, not the test, publishes _NET_WORKAREA.
    XStoreName(s->d,s->dock,"F051 private reserved panel");XMapWindow(s->d,s->dock);XFlush(s->d);
}
void DisplayProbe::releaseReservation() {if(s->dock) {XDestroyWindow(s->d,s->dock);s->dock=0;XSync(s->d,False);}}
void DisplayProbe::setCompact(bool compact) {
    require(!s->dock,"do not mix dock reservation with RandR modeset");
    const QSize size=compact?QSize(1024,768):s->large;
    if(compact && !s->small) {
        char name[]="F051-1024x768";XRRModeInfo m{};m.name=name;m.nameLength=sizeof(name)-1;
        m.width=1024;m.height=768;m.dotClock=65000000;m.hSyncStart=1048;m.hSyncEnd=1184;m.hTotal=1344;
        m.vSyncStart=771;m.vSyncEnd=777;m.vTotal=806;s->small=XRRCreateMode(s->d,s->root,&m);require(s->small,"RandR CreateMode failed");
        XRRAddOutputMode(s->d,s->output,s->small);XSync(s->d,False);
    }
    // Shrink the CRTC before the framebuffer. On expansion the enclosing framebuffer comes first.
    if(!compact) s->framebuffer(size);
    auto r=s->resources();const auto mode=compact?s->small:s->original;
    require(XRRSetCrtcConfig(s->d,r.get(),s->crtc,CurrentTime,0,0,mode,RR_Rotate_0,&s->output,1)==RRSetConfigSuccess,"RandR modeset denied");
    XSync(s->d,False);if(compact) s->framebuffer(size);
}
