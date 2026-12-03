#include <gxde_platform/portal.h>
#include <gxde_portal/window_grid_session.h>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QDeadlineTimer>
#include <QFile>
#include <QGuiApplication>
#include <QHash>
#include <QProcess>
#include <QScopeGuard>
#include <QSignalSpy>
#include <QTest>
#include <QTimer>
#include <xcb/xcb.h>
#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>

using namespace gxde::platform;
namespace {
constexpr auto title = "F031 twin document";
constexpr auto appClass = "F031Document";
template<typename F> bool until(F predicate, int ms=2500) {
    QDeadlineTimer end(ms);
    while (!predicate()) { if(end.hasExpired()) return false; QTest::qWait(8); }
    return true;
}
struct WindowRequests {
    QList<xcb_window_t> activate, minimize, restore;
    bool empty() const { return activate.isEmpty() && minimize.isEmpty() && restore.isEmpty(); }
};
class X {
    QHash<QByteArray,xcb_atom_t> atoms;
public:
    std::unique_ptr<xcb_connection_t,decltype(&xcb_disconnect)> c{xcb_connect(nullptr,nullptr),xcb_disconnect};
    xcb_window_t root() { return xcb_setup_roots_iterator(xcb_get_setup(c.get())).data->root; }
    xcb_atom_t atom(const QByteArray &s) {
        auto found=atoms.constFind(s); if(found!=atoms.cend())return *found;
        auto *r=xcb_intern_atom_reply(c.get(),xcb_intern_atom(c.get(),false,s.size(),s.constData()),nullptr);
        xcb_atom_t a=r?r->atom:0; free(r); atoms.insert(s,a);return a;
    }
    bool checked(xcb_void_cookie_t ck) {
        auto *e=xcb_request_check(c.get(),ck); bool ok=!e && !xcb_connection_has_error(c.get()); free(e);return ok;
    }
    QList<uint32_t> words(xcb_window_t w,const char *key,xcb_atom_t type) {
        QList<uint32_t> out;
        auto *r=xcb_get_property_reply(c.get(),xcb_get_property(c.get(),false,w,atom(key),type,0,1024),nullptr);
        if(r && r->type==type && r->format==32){auto *p=static_cast<const uint32_t *>(xcb_get_property_value(r));
            for(uint32_t i=0;i<r->value_len;++i)out.append(p[i]);}
        free(r);return out;
    }
    int mapped(xcb_window_t w) {
        auto *r=xcb_get_window_attributes_reply(c.get(),xcb_get_window_attributes(c.get(),w),nullptr);
        int result=r?r->map_state:-1;free(r);return result;
    }
    xcb_window_t focus() {
        auto *r=xcb_get_input_focus_reply(c.get(),xcb_get_input_focus(c.get()),nullptr);
        xcb_window_t result=r?r->focus:0;free(r);return result;
    }
    bool focused(xcb_window_t w){return words(root(),"_NET_ACTIVE_WINDOW",XCB_ATOM_WINDOW).value(0)==w && focus()==w;}
    bool visible(xcb_window_t w){return mapped(w)==XCB_MAP_STATE_VIEWABLE && words(w,"WM_STATE",atom("WM_STATE")).value(0)==1;}
    bool iconic(xcb_window_t w){return mapped(w)!=XCB_MAP_STATE_VIEWABLE && words(w,"WM_STATE",atom("WM_STATE")).value(0)==3
        && words(w,"_NET_WM_STATE",XCB_ATOM_ATOM).contains(atom("_NET_WM_STATE_HIDDEN"));}
    bool wmRequest(xcb_window_t w,const char *key,uint32_t first,uint32_t second=0) {
        xcb_client_message_event_t msg{};msg.response_type=XCB_CLIENT_MESSAGE;msg.format=32;msg.window=w;msg.type=atom(key);
        msg.data.data32[0]=first;msg.data.data32[1]=second;
        return checked(xcb_send_event_checked(c.get(),false,root(),XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY|XCB_EVENT_MASK_SUBSTRUCTURE_REDIRECT,reinterpret_cast<const char *>(&msg)));
    }
    void watch(xcb_window_t w,uint32_t mask){QVERIFY(checked(xcb_change_window_attributes_checked(c.get(),w,XCB_CW_EVENT_MASK,&mask)));}
    WindowRequests requests(QList<xcb_window_t> *focusIns=nullptr) {
        (void)focus(); // synchronous X-server fence; read only our private observation connection
        WindowRequests out;
        while(auto *raw=xcb_poll_for_event(c.get())){
            if ((raw->response_type & 0x7f) == XCB_CLIENT_MESSAGE) {
                const auto *e = reinterpret_cast<xcb_client_message_event_t *>(raw);
                if (e->format == 32 && e->type == atom("_NET_ACTIVE_WINDOW")) out.activate << e->window;
                if (e->format == 32 && e->type == atom("WM_CHANGE_STATE")) {
                    if (e->data.data32[0] == 3) out.minimize << e->window;
                    if (e->data.data32[0] == 1) out.restore << e->window;
                }
            }
            if(focusIns && (raw->response_type&0x7f)==XCB_FOCUS_IN) {
                auto *event=reinterpret_cast<xcb_focus_in_event_t *>(raw);
                if(event->mode==XCB_NOTIFY_MODE_NORMAL && event->detail!=XCB_NOTIFY_DETAIL_POINTER)
                    focusIns->append(event->event);
            }
            free(raw);
        }
        return out;
    }
    bool createDocument(xcb_window_t id,bool second) {
        const uint32_t color=second?0x985b24:0x245b98;
        if(!checked(xcb_create_window_checked(c.get(),XCB_COPY_FROM_PARENT,id,root(),second?345:40,95,230,155,0,XCB_WINDOW_CLASS_INPUT_OUTPUT,
                                              XCB_COPY_FROM_PARENT,XCB_CW_BACK_PIXEL,&color)))return false;
        const auto normal=atom("_NET_WM_WINDOW_TYPE_NORMAL"); const uint32_t pid=::getpid();
        const char cl[]="f031-document\0F031Document";
        xcb_change_property(c.get(),XCB_PROP_MODE_REPLACE,id,XCB_ATOM_WM_CLASS,XCB_ATOM_STRING,8,sizeof cl,cl);
        xcb_change_property(c.get(),XCB_PROP_MODE_REPLACE,id,atom("_NET_WM_NAME"),atom("UTF8_STRING"),8,std::strlen(title),title);
        xcb_change_property(c.get(),XCB_PROP_MODE_REPLACE,id,atom("_NET_WM_WINDOW_TYPE"),XCB_ATOM_ATOM,32,1,&normal);
        xcb_change_property(c.get(),XCB_PROP_MODE_REPLACE,id,atom("_NET_WM_PID"),XCB_ATOM_CARDINAL,32,1,&pid);
        return checked(xcb_map_window_checked(c.get(),id));
    }
};
// Two ordinary ICCCM/EWMH applications windows, visually distinct but deliberately
// identical in title and class. No keyboard/mouse API, synthetic WM, or root property writes.
int documents(){
    X x;const auto a=xcb_generate_id(x.c.get()),b=xcb_generate_id(x.c.get());
    if(!x.createDocument(a,false)||!x.createDocument(b,true))return 2;
    std::printf("%u %u\n",a,b);std::fflush(stdout);
    for(char command;::read(STDIN_FILENO,&command,1)==1;){
        if(command=='C'){if(!x.checked(xcb_destroy_window_checked(x.c.get(),b)))return 3;}
        else if(command=='R'){if(!x.createDocument(b,true))return 4;} // exact same native resource ID, new lifetime
        else return 5;
        std::puts("OK");std::fflush(stdout);
    }
    return 0;
}
class Twins : public QProcess {
public:
    xcb_window_t a=0,b=0;
    bool launch(){setProcessChannelMode(QProcess::ForwardedErrorChannel);start(QCoreApplication::applicationFilePath(),{"--documents"});
        if(!waitForReadyRead(2500))return false;auto cells=readLine().trimmed().split(' ');
        if(cells.size()!=2)return false;a=cells[0].toUInt();b=cells[1].toUInt();return a && b && a!=b;}
    bool command(char cmd){return write(&cmd,1)==1 && waitForBytesWritten(1000) && (canReadLine()||waitForReadyRead(1500)) && readLine().trimmed()=="OK";}
    ~Twins() override {if(state()!=NotRunning){closeWriteChannel();if(!waitForFinished(1200)){kill();waitForFinished(1200);}}}
};
// Inject one refusal only; all other requests and observed states go through real Openbox.
class RefuseOne final : public ITaskWindows {
public:
    RefuseOne(ITaskWindows &t, QString id) : tasks(t), refused(std::move(id)) {
        connect(&tasks,&ITaskWindows::windowsChanged,this,&ITaskWindows::windowsChanged);
    }
    Status list(QList<TaskWindow> &out) override { return tasks.list(out); }
    Status activate(const QString &id) override { return tasks.activate(id); }
    Status setMinimized(const QString &id, bool m) override {
        ++minimizeRequests;
        if (id==refused && m) return {Code::Denied,"injected refusal"};
        const auto s=tasks.setMinimized(id,m); if(s && m) ++accepted; return s;
    }
    Status preview(const QString &id,QWindow &host,const QRect &rect) override { return tasks.preview(id,host,rect); }
    int accepted=0;
    int minimizeRequests=0;
private:
    ITaskWindows &tasks;
    QString refused;
};
bool newNamespace(const char *name,const char *path){char buf[96];const auto n=readlink(path,buf,sizeof buf);const auto outer=qgetenv(name);
    return n>0&&!outer.isEmpty()&&outer!=QByteArray(buf,n);}
}

class GridTest final : public QObject {
    Q_OBJECT
    QProcess wm;
    bool startWm(X &x) {
        if(wm.state()==QProcess::Running)return true;
        QFile config("/tmp/f031-openbox.xml");if(!config.open(QIODevice::WriteOnly))return false;
        config.write("<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew></focus><desktops><number>2</number></desktops></openbox_config>");config.close();
        wm.setProcessChannelMode(QProcess::ForwardedErrorChannel);wm.start("openbox",{"--sm-disable","--config-file",config.fileName(),"--startup","/usr/bin/touch /run/w5/grid-wm-ready"});
        return wm.waitForStarted(2000) && until([&]{return QFile::exists("/run/w5/grid-wm-ready") && x.words(x.root(),"_NET_SUPPORTED",XCB_ATOM_ATOM).contains(x.atom("_NET_CLIENT_LIST_STACKING"));});
    }
private Q_SLOTS:
    void initTestCase(){
        const auto owner=QDBusConnection::sessionBus().interface()->isServiceRegistered("org.gxde.Portal");
        QVERIFY(owner.isValid() && !owner.value());
    }
    void unsupportedIsNotAnEmptyOrInventedDesktop(){
        X x;Twins windows;QVERIFY(windows.launch());QVERIFY(until([&]{return x.mapped(windows.a)==XCB_MAP_STATE_VIEWABLE && x.mapped(windows.b)==XCB_MAP_STATE_VIEWABLE;}));
        auto tasks=createTaskWindows();QList<TaskWindow> rows{{"stale-output","must clear",{}}};
        const auto s=tasks->list(rows);QCOMPARE(s.code,Code::Unsupported);QVERIFY(rows.isEmpty());
        WindowGridSession grid(*tasks);QCOMPARE(grid.begin().code,Code::Unsupported);QVERIFY(!grid.active());QVERIFY(grid.rows().isEmpty());
        QCOMPARE(x.mapped(windows.a),int(XCB_MAP_STATE_VIEWABLE));QCOMPARE(x.mapped(windows.b),int(XCB_MAP_STATE_VIEWABLE));
        qInfo()<<"Two mapped windows without a WM:"<<s.message<<"; unsupported, zero rows";
    }
    void realOpenbox_data(){
        QTest::addColumn<QString>("action");
        for(const char *s:{"select","cancel","immediate-cancel","destructor","previously-minimized","closed-and-reused-XID","different-desktop","owner-present","partial-refusal","none-expanded"})
            QTest::newRow(s)<<QString::fromLatin1(s);
    }
    void realOpenbox(){
        QFETCH(QString,action); X x;QVERIFY(startWm(x));Twins windows;QVERIFY(windows.launch());
        QVERIFY(until([&]{return x.visible(windows.a)&&x.visible(windows.b);}));
        x.watch(x.root(),XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY);
        x.watch(windows.a,XCB_EVENT_MASK_FOCUS_CHANGE); x.watch(windows.b,XCB_EVENT_MASK_FOCUS_CHANGE);
        auto tasks=createTaskWindows(); QList<TaskWindow> live;
        // Independently associate each opaque row with its actual focused X client; never decode IDs or select by title.
        auto identify=[&](xcb_window_t xid,QString &out){
            if(!x.wmRequest(xid,"_NET_ACTIVE_WINDOW",2)||!until([&]{return x.focused(xid);}))return false;
            auto s=tasks->list(live);if(!s||live.size()!=2)return false;
            for(const auto &w:live){if(w.title!=title||w.appId!=appClass)return false;if(w.active)out=w.id;}
            return !out.isEmpty();
        };
        QString a,b;QVERIFY(identify(windows.b,b));QVERIFY(identify(windows.a,a));QVERIFY(a!=b);
        QCOMPARE(x.words(x.root(),"_NET_CLIENT_LIST_STACKING",XCB_ATOM_WINDOW),QList<uint32_t>({windows.b,windows.a}));
        QCOMPARE(live[0].id,b);QCOMPARE(live[1].id,a);
        if(action=="previously-minimized"){
            QVERIFY(tasks->setMinimized(b,true));QVERIFY(until([&]{return x.iconic(windows.b)&&x.focused(windows.a);}));
        } else if(action=="different-desktop"){
            QVERIFY(x.wmRequest(windows.b,"_NET_WM_DESKTOP",1,2));
            QVERIFY(until([&]{return x.words(windows.b,"_NET_WM_DESKTOP",XCB_ATOM_CARDINAL).value(0)==1;}));
        }
        if(action=="partial-refusal"){
            RefuseOne fault(*tasks,a); WindowGridSession grid(fault);
            QCOMPARE(grid.begin().code,Code::Denied); QCOMPARE(fault.accepted,1); QVERIFY(!grid.active());
            QVERIFY(x.visible(windows.a) && x.visible(windows.b) && x.focused(windows.a));
            qInfo("Injected second admission refusal: actual first window restored, original A focused");return;
        }
        if(action=="none-expanded"){
            QVERIFY(tasks->setMinimized(b,true));QVERIFY(tasks->setMinimized(a,true));
            QVERIFY(until([&]{return x.iconic(windows.a)&&x.iconic(windows.b);}));
            WindowGridSession grid(*tasks);QCOMPARE(grid.begin().code,Code::NotFound);
            QVERIFY(grid.rows().isEmpty() && !grid.active()); QVERIFY(x.iconic(windows.a)&&x.iconic(windows.b));return;
        }
        auto grid=std::make_unique<WindowGridSession>(*tasks);
        if(action=="owner-present"){
            auto bus=QDBusConnection::sessionBus();QVERIFY(bus.registerService("org.gxde.Portal"));
            auto release=qScopeGuard([&]{bus.unregisterService("org.gxde.Portal");});
            QCOMPARE(grid->begin().code,Code::Busy);QVERIFY(!grid->active());QVERIFY(grid->rows().isEmpty());
            QVERIFY(x.visible(windows.a)&&x.visible(windows.b)&&x.focused(windows.a));return;
        }
        auto s=grid->begin();QVERIFY2(bool(s),qPrintable(s.message));
        if(action=="immediate-cancel") {
            s=grid->cancel();QVERIFY2(bool(s),qPrintable(s.message));
            QVERIFY(until([&]{return x.visible(windows.a)&&x.visible(windows.b)&&x.focused(windows.a);}));
            qInfo("Immediate cancel, no intervening test-side settle: both restored, actual focus A");return;
        }
        QVERIFY(grid->active());QVERIFY(until([&]{return x.iconic(windows.a);}));
        const bool two=action!="previously-minimized" && action!="different-desktop";
        QCOMPARE(grid->rows().size(),two?2:1);QCOMPARE(grid->rows().front().id,a);
        if(two){QCOMPARE(grid->rows().back().id,b);QVERIFY(until([&]{return x.iconic(windows.b);}));}
        QCOMPARE(grid->select(title).code,Code::NotFound);QVERIFY(grid->active()); // a title is not a choice
        QVERIFY(grid->begin()); // repeated open must not replace the original focus snapshot
        (void)x.requests();
        const bool selected=action=="select";
        if(action=="closed-and-reused-XID"){
            QVERIFY(windows.command('C'));QVERIFY(until([&]{return !x.words(x.root(),"_NET_CLIENT_LIST",XCB_ATOM_WINDOW).contains(windows.b);}));
            QVERIFY(windows.command('R'));QVERIFY(until([&]{return x.visible(windows.b);}));
            QCOMPARE(tasks->activate(b).code,Code::NotFound);QCOMPARE(grid->select(b).code,Code::NotFound);
            QVERIFY(grid->active());QVERIFY(x.requests().activate.isEmpty());
            QVERIFY(tasks->list(live));QString replacement;
            for(const auto &w:live)if(w.id!=a && w.title==title)replacement=w.id;
            QVERIFY(!replacement.isEmpty() && replacement!=b);
            auto another=createTaskWindows();QList<TaskWindow> relisted;QVERIFY(another->list(relisted));
            QCOMPARE(another->activate(b).code,Code::NotFound);QCOMPARE(another->activate(a).code,Code::NotFound);
            QVERIFY(x.requests().activate.isEmpty());
            QVERIFY(tasks->setMinimized(replacement,true));QVERIFY(until([&]{return x.iconic(windows.b);}));
            qInfo()<<"Same XID, title and class reopened, old/current IDs"<<b<<replacement<<"; stale select NotFound; no activation request";
        }
        if(action=="destructor")grid.reset();
        else {
            s=selected?grid->select(b):grid->cancel();QVERIFY2(bool(s),qPrintable(s.message));QVERIFY(!grid->active());
            QCOMPARE(grid->select(b).code,Code::NotFound);QVERIFY(grid->cancel());
        }
        const auto target=selected?windows.b:windows.a;
        QVERIFY(until([&]{return x.visible(windows.a) && x.focused(target);}));
        if(action=="previously-minimized" || action=="closed-and-reused-XID")QVERIFY(x.iconic(windows.b));
        else if(action=="different-desktop")QCOMPARE(x.words(windows.b,"_NET_WM_DESKTOP",XCB_ATOM_CARDINAL).value(0),1u);
        else QVERIFY(until([&]{return x.visible(windows.b);}));
        QList<xcb_window_t> focusIns;
        const auto explicitActivations=x.requests(&focusIns).activate;QCOMPARE(explicitActivations,QList<xcb_window_t>{target});
        if (two && action!="closed-and-reused-XID") {
            QVERIFY(focusIns.contains(target));
            QVERIFY2(!focusIns.contains(selected ? windows.a : windows.b), "The WM gave the unchosen peer keyboard focus during restoration");
        }
        qInfo().noquote()<<action<<": active + actual keyboard focus"<<(selected?"B":"A")<<"; explicit peer activations=0; peer FocusIn events="<<focusIns.count(selected?windows.a:windows.b);
    }
    void hostedGrid_data(){
        QTest::addColumn<QString>("kind"); QTest::addColumn<QString>("action");
        for (const auto *host : {"native-xid", "qt-transient", "wm-transient", "opaque"}) {
            for (const auto *op : {"cancel", "select", "reused-target"}) {
                const auto label = QByteArray(host) + '-' + op;
                QTest::newRow(label.constData()) << QString::fromLatin1(host) << QString::fromLatin1(op);
            }
        }
        QTest::newRow("native-xid-moved-during-grid") << QStringLiteral("native-xid") << QStringLiteral("move");
    }
    void hostedGrid(){
        QFETCH(QString,kind); QFETCH(QString,action);
        const bool activeMode = kind == "native-xid", opaqueMode = kind == "opaque";
        const bool transient = !activeMode && !opaqueMode;
        X x; QVERIFY(startWm(x)); Twins twins; QVERIFY(twins.launch());
        QWindow owner, away, host;
        for (auto *w : {&owner, &away, &host}) { w->setTitle(title); w->resize(160,100); }
        owner.show(); away.show();
        const auto ownerXid = xcb_window_t(owner.winId()), awayXid = xcb_window_t(away.winId());
        QVERIFY(until([&]{return x.visible(ownerXid) && x.visible(awayXid) && x.visible(twins.a) && x.visible(twins.b);}));
        auto native = createTaskWindows(); QList<TaskWindow> live;
        auto focus = [&](xcb_window_t xid) {
            return x.wmRequest(xid,"_NET_ACTIVE_WINDOW",2) && until([&]{return x.focused(xid);});
        };
        auto identify = [&](xcb_window_t xid) {
            if (focus(xid) && native->list(live)) for (const auto &row : live) if (row.active) return row;
            return TaskWindow{};
        };
        // Identify the real managed clients before they acquire any relationships.
        // No token is decoded or obtained from a window title.
        const auto a = identify(ownerXid), b = identify(twins.b);
        QVERIFY(!a.id.isEmpty() && !b.id.isEmpty() && a.id != b.id);
        if (kind == "qt-transient") { host.setFlags(Qt::Dialog); host.setTransientParent(&owner); }
        host.show(); const auto hostXid = xcb_window_t(host.winId());
        QVERIFY(until([&]{return x.visible(hostXid);}));
        if (kind == "wm-transient") {
            QVERIFY(x.checked(xcb_change_property_checked(x.c.get(),XCB_PROP_MODE_REPLACE,hostXid,
                XCB_ATOM_WM_TRANSIENT_FOR,XCB_ATOM_WINDOW,32,1,&ownerXid)));
        }
        const auto relation = x.words(hostXid,"WM_TRANSIENT_FOR",XCB_ATOM_WINDOW);
        QCOMPARE(relation, transient ? QList<uint32_t>{ownerXid} : QList<uint32_t>{});
        QCOMPARE(host.transientParent(), kind == "qt-transient" ? &owner : nullptr);
        const QString chooser = transient ? QString{} : identify(hostXid).id;
        if (!transient) QVERIFY(!chooser.isEmpty() && chooser != a.id && chooser != b.id);

        // These guards must receive neither an admission request nor a later rollback.
        QVERIFY(x.wmRequest(twins.a,"WM_CHANGE_STATE",3));
        QVERIFY(x.wmRequest(awayXid,"_NET_WM_DESKTOP",1,2));
        auto elsewhere = [&](xcb_window_t xid) {
            return x.words(xid,"_NET_WM_DESKTOP",XCB_ATOM_CARDINAL) == QList<uint32_t>{1}
                && x.mapped(xid) == XCB_MAP_STATE_UNMAPPED;
        };
        QVERIFY(until([&]{return x.iconic(twins.a) && elsewhere(awayXid);}));
        const auto originalFocus = activeMode ? ownerXid : twins.b;
        QVERIFY(focus(originalFocus));
        RefuseOne opaque(*native,{}); // Only the explicit v1 compatibility rows use a wrapper.
        WindowGridSession grid(opaqueMode ? static_cast<ITaskWindows &>(opaque) : *native);
        x.watch(x.root(),XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY); (void)x.requests();
        const auto opened = grid.begin(host); QVERIFY2(bool(opened),qPrintable(opened.message)); QVERIFY(grid.active());
        QSet<QString> ids; for (const auto &row : grid.rows()) ids.insert(row.id);
        QSet<QString> expected{a.id,b.id}; if (opaqueMode) expected.insert(chooser);
        QCOMPARE(ids,expected); QCOMPARE(grid.rows().size(),expected.size());
        const auto sorted = [](QList<xcb_window_t> v) { std::sort(v.begin(),v.end()); return v; };
        const QList<xcb_window_t> targets{ownerXid,twins.b};
        const auto admission = x.requests();
        QCOMPARE(sorted(admission.minimize),activeMode ? sorted(targets) : QList<xcb_window_t>{});
        QVERIFY(admission.restore.isEmpty() && admission.activate.isEmpty());
        QVERIFY(x.visible(hostXid) && x.iconic(twins.a) && elsewhere(awayXid));
        if (activeMode) {
            QVERIFY(x.iconic(ownerXid) && x.iconic(twins.b));
            QCOMPARE(grid.select(chooser).code,Code::NotFound); QVERIFY(grid.active());
        } else {
            QVERIFY(x.visible(ownerXid) && x.visible(twins.b) && x.focused(originalFocus));
        }
        QList<xcb_window_t> restorable = activeMode ? targets : QList<xcb_window_t>{};
        if (action == "reused-target") {
            QVERIFY(twins.command('C'));
            QVERIFY(until([&]{return !x.words(x.root(),"_NET_CLIENT_LIST",XCB_ATOM_WINDOW).contains(twins.b);}));
            QVERIFY(twins.command('R')); QVERIFY(until([&]{return x.visible(twins.b);}));
            const auto replacement = identify(twins.b);
            QVERIFY(!replacement.id.isEmpty() && !ids.contains(replacement.id));
            QCOMPARE(replacement.title,b.title); QCOMPARE(replacement.appId,b.appId);
            QVERIFY(x.wmRequest(twins.b,"WM_CHANGE_STATE",3)); QVERIFY(until([&]{return x.iconic(twins.b);}));
            (void)x.requests();
            QCOMPARE(grid.select(b.id).code,Code::NotFound);          // Same XID, dead lifetime.
            QCOMPARE(grid.select(replacement.id).code,Code::NotFound); // New lifetime, not a member.
            QVERIFY(grid.active() && x.requests().empty() && x.iconic(twins.b));
            restorable.removeAll(twins.b);
            qInfo() << "reused XID" << twins.b << "snapshot" << b.id << "replacement" << replacement.id;
        } else if (action == "move") {
            QVERIFY(x.wmRequest(twins.b,"_NET_WM_DESKTOP",1,2));
            QVERIFY(until([&]{return elsewhere(twins.b);}));
            restorable.removeAll(twins.b);
        }
        // Passive cancellation must preserve the *new* focus. Make selection a real focus change, too.
        if (!activeMode) QVERIFY(focus(hostXid));
        (void)x.requests();
        const bool choose = action == "select";
        const auto finished = choose ? grid.select(b.id) : grid.cancel();
        QVERIFY2(bool(finished),qPrintable(finished.message)); QVERIFY(!grid.active());
        const auto front = choose ? twins.b : activeMode ? originalFocus : hostXid;
        QVERIFY(until([&]{return x.focused(front);}));
        const auto end = x.requests();
        QCOMPARE(sorted(end.restore),sorted(restorable)); QVERIFY(end.minimize.isEmpty());
        QCOMPARE(end.activate,(activeMode || choose) ? QList<xcb_window_t>{front} : QList<xcb_window_t>{});
        QVERIFY(x.visible(hostXid) && x.visible(ownerXid) && x.iconic(twins.a) && elsewhere(awayXid));
        if (action == "reused-target") QVERIFY(x.iconic(twins.b));
        else if (action == "move") QVERIFY(elsewhere(twins.b));
        else QVERIFY(x.visible(twins.b));
        QCOMPARE(x.words(x.root(),"_NET_CURRENT_DESKTOP",XCB_ATOM_CARDINAL),QList<uint32_t>{0});
        QCOMPARE(opaque.minimizeRequests,0);
        qInfo() << kind << action << "host" << hostXid << "transient-for" << relation << "minimized" << admission.minimize
                << "restored" << end.restore << "activated" << end.activate << "focus" << x.focus()
                << "parked" << twins.a << "other desktop" << awayXid;
    }
    void cleanupTestCase(){if(wm.state()!=QProcess::NotRunning){wm.terminate();if(!wm.waitForFinished(1000)){wm.kill();wm.waitForFinished(1000);}}}
};
int main(int argc,char **argv){
    if(qgetenv("XDG_CURRENT_DESKTOP")!="W5-F031" || qgetenv("DISPLAY")!=":95" ||
       !newNamespace("F031_PARENT_NET","/proc/self/ns/net") || !newNamespace("F031_PARENT_PID","/proc/self/ns/pid"))return 2;
    if(argc==2 && QByteArray(argv[1])=="--documents")return documents();
    QGuiApplication app(argc,argv);GridTest test;return QTest::qExec(&test,argc,argv);
}
#include "grid.moc"
