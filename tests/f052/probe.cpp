#include "AppEnvironment.h"
#include "UiImports.h"
#include <gxde_platform/portal.h>
#include <QApplication>
#include <QDBusConnection>
#include <QDBusConnectionInterface>
#include <QDeadlineTimer>
#include <QDir>
#include <QFile>
#include <QProcess>
#include <QQuickStyle>
#include <QQuickItem>
#include <QQuickWindow>
#include <QScreen>
#include <QSettings>
#include <QSignalSpy>
#include <QSocketNotifier>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>
#include <xcb/xcb.h>
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <unistd.h>

using namespace gxde::platform;
namespace {
const QString service = QStringLiteral("org.gxde.Portal");
class DisplayState {
    std::unique_ptr<xcb_connection_t,decltype(&xcb_disconnect)> conn{xcb_connect(nullptr,nullptr),xcb_disconnect};
    QHash<QByteArray,xcb_atom_t> atoms;
public:
    xcb_atom_t atom(const QByteArray &name) {
        auto found=atoms.constFind(name); if(found!=atoms.cend())return *found;
        auto *r=xcb_intern_atom_reply(conn.get(),xcb_intern_atom(conn.get(),false,name.size(),name.constData()),nullptr);
        const auto a=r?r->atom:xcb_atom_t(XCB_NONE); free(r); atoms.insert(name,a);return a;
    }
    xcb_window_t root() const { return xcb_setup_roots_iterator(xcb_get_setup(conn.get())).data->root; }
    QList<uint32_t> words(xcb_window_t w,const QByteArray &key,xcb_atom_t type) {
        QList<uint32_t> result;
        auto *r=xcb_get_property_reply(conn.get(),xcb_get_property(conn.get(),false,w,atom(key),type,0,256),nullptr);
        if (r && r->format==32 && r->type==type) {
            const auto *v=static_cast<const uint32_t *>(xcb_get_property_value(r));
            for(int i=0;i<xcb_get_property_value_length(r)/4;++i) result.append(v[i]);
        }
        free(r);return result;
    }
    bool active(xcb_window_t w) {return words(root(),"_NET_ACTIVE_WINDOW",XCB_ATOM_WINDOW).value(0)==w;}
    bool requestForeground(xcb_window_t w) {
        xcb_client_message_event_t e{};
        e.response_type=XCB_CLIENT_MESSAGE; e.window=w; e.type=atom("_NET_ACTIVE_WINDOW"); e.format=32;
        e.data.data32[0]=2; // private desktop switcher request; the WM, not this client, changes focus.
        e.data.data32[1]=XCB_CURRENT_TIME;
        e.data.data32[2]=words(root(),"_NET_ACTIVE_WINDOW",XCB_ATOM_WINDOW).value(0);
        auto *error=xcb_request_check(conn.get(),xcb_send_event_checked(conn.get(),false,root(),
            XCB_EVENT_MASK_SUBSTRUCTURE_REDIRECT|XCB_EVENT_MASK_SUBSTRUCTURE_NOTIFY,reinterpret_cast<const char *>(&e)));
        const bool ok=!error; free(error);return ok;
    }
    bool fullscreen(xcb_window_t w) {return words(w,"_NET_WM_STATE",XCB_ATOM_ATOM).contains(atom("_NET_WM_STATE_FULLSCREEN"));}
    QSize geometry(xcb_window_t w) {
        auto *r=xcb_get_geometry_reply(conn.get(),xcb_get_geometry(conn.get(),w),nullptr);
        const QSize size=r?QSize(r->width,r->height):QSize();free(r);return size;
    }
    // Do not create a surface just to inspect it. Mapped is not a claim about occlusion.
    int map(QWindow *window) {
        if (!window->handle()) return XCB_MAP_STATE_UNMAPPED;
        auto *r=xcb_get_window_attributes_reply(conn.get(),xcb_get_window_attributes(conn.get(),window->winId()),nullptr);
        const int state=r?r->map_state:-1;free(r);return state;
    }
    bool shown(QWindow *w) {return w->isVisible() && map(w)==XCB_MAP_STATE_VIEWABLE;}
    bool hidden(QWindow *w) {return !w->isVisible() && map(w)==XCB_MAP_STATE_UNMAPPED;}
};

template<typename F> bool waitUntil(F condition,int ms=2200) {
    QDeadlineTimer deadline(ms);
    while (!condition()) { if(deadline.hasExpired())return false; QTest::qWait(8); }
    return true;
}
void say(const QByteArray &s) { std::fwrite(s.constData(),1,size_t(s.size()),stdout);std::puts("");std::fflush(stdout); }

// Controlled wire source in the ordinary application's process, not a GXDE compositor.
class Wire final : public QObject {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface","org.gxde.Portal")
    QRect panel;
public Q_SLOTS:
    bool BeginPortal(int x,int y,int w,int h) {panel=QRect(x,y,w,h);return panel.isValid();}
    void CancelPortal() {panel={};}
Q_SIGNALS:
    void FullscreenChanged(bool value);
};
int ordinary(QApplication &app,bool wire) {
    DisplayState x; Wire source; auto bus=QDBusConnection::sessionBus();
    if(wire && (!bus.registerObject("/org/gxde/Portal",&source,QDBusConnection::ExportAllSlots|QDBusConnection::ExportAllSignals) ||
                !bus.registerService(service))) return 3;
    QWindow window; const QSize small(420,250);
    window.setTitle("W5 ordinary fullscreen fixture"); window.resize(small);
    const auto id=xcb_window_t(window.winId());
    say("ready"); // Service is available; map the ordinary app only after the shell has finished its own activations.
    QSocketNotifier control(STDIN_FILENO,QSocketNotifier::Read);
    bool full=false;
    QObject::connect(&control,&QSocketNotifier::activated,&app,[&]{
        control.setEnabled(false);
        char c;
        if (::read(STDIN_FILENO,&c,1)!=1){app.quit();return;}
        if(c=='M' && !window.isVisible()) {
            window.showNormal();window.raise();window.requestActivate();
            if(!waitUntil([&]{return x.shown(&window) && x.geometry(id)==small && x.active(id);})) {
                qCritical()<<"Ordinary application not foreground/mapped at baseline"<<x.active(id)<<x.map(&window)<<x.geometry(id);app.exit(4);return;
            }
            say("mapped normal");
        } else if(c=='I') {
            say(x.active(id) && !x.fullscreen(id) && x.geometry(id)==small ? "normal focused" : "focus changed");
        } else if(c=='P' && wire) {
            // The observer supplies no boolean. Publish only the actual state of this active window.
            if(!x.active(id) || x.fullscreen(id)!=full){app.exit(5);return;}
            Q_EMIT source.FullscreenChanged(x.fullscreen(id));say(full?"published 1":"published 0");
        } else if(c=='F' || c=='N') {
            if(!x.active(id) && (!x.requestForeground(id) || !waitUntil([&]{return x.active(id);}))) {
                qCritical()<<"Private WM did not activate the ordinary window";app.exit(6);return;
            }
            full=c=='F'; if(full)window.showFullScreen();else window.showNormal();
            window.raise();
            const QSize expected=full?window.screen()->geometry().size():small;
            if(!waitUntil([&]{return x.active(id) && x.fullscreen(id)==full && x.geometry(id)==expected;})){
                qCritical()<<"Openbox did not confirm transition"<<full<<"active"<<x.active(id)<<"atom"<<x.fullscreen(id)<<x.geometry(id);app.exit(6);return;
            }
            say(full?"wm full":"wm normal");
        } else {app.exit(7);return;}
        control.setEnabled(true);
    });
    return app.exec();
}
class OwnedProcess : public QProcess {
public:
    ~OwnedProcess() override {if(state()!=NotRunning){terminate();if(!waitForFinished(1200)){kill();waitForFinished(1200);}}}
};
class Source : public OwnedProcess {
public:
    bool startFixture(bool wire) {
        setProcessChannelMode(QProcess::ForwardedErrorChannel);
        start(QCoreApplication::applicationFilePath(),{wire?"--wire-app":"--native-app"});
        if(!waitUntil([&]{return canReadLine() || state()==NotRunning;},5000))return false;
        return readLine().trimmed()=="ready";
    }
    bool command(char cmd,const char *ack) {
        if(write(&cmd,1)!=1)return false;
        if(!waitUntil([&]{return canReadLine() || state()==NotRunning;},5200))return false;
        return readLine().trimmed()==ack;
    }
};
bool hasEdge(const QSignalSpy &edges,bool full) {
    return std::any_of(edges.cbegin(),edges.cend(),[&](const auto &e){return e[0].toBool()==full;});
}
bool edge(Source &app, QSignalSpy &edges,bool full,bool wire) {
    edges.clear();
    if(!app.command(full?'F':'N',full?"wm full":"wm normal"))return false;
    if(wire) {
        // No native fallback leak while the controlled service owns the name.
        QTest::qWait(35);
        if(hasEdge(edges,full) || !app.command('P',full?"published 1":"published 0"))return false;
    }
    return waitUntil([&]{return hasEdge(edges,full);});
}
bool isolated(const char *name,const char *path) {
    char buf[96];const auto n=::readlink(path,buf,sizeof buf);const auto outer=qgetenv(name);
    return n>0 && !outer.isEmpty() && outer!=QByteArray(buf,n);
}
}

class FullscreenProbe final : public QObject {
    Q_OBJECT
    OwnedProcess wm;
private Q_SLOTS:
    void initTestCase() {
        wm.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        QFile config("/tmp/w5-openbox.xml");QVERIFY(config.open(QIODevice::WriteOnly));
        config.write("<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew></focus></openbox_config>");config.close();
        wm.start("openbox",{"--sm-disable","--config-file",config.fileName(),"--startup","/usr/bin/touch /run/w5/wm-ready"});
        QVERIFY(wm.waitForStarted(2000));
        DisplayState x;
        QVERIFY2(waitUntil([&]{return QFile::exists("/run/w5/wm-ready") &&
            x.words(x.root(),"_NET_SUPPORTED",XCB_ATOM_ATOM).contains(x.atom("_NET_WM_STATE_FULLSCREEN"));}),"Private EWMH WM not ready");
    }
    void providerEdges_data() {
        QTest::addColumn<bool>("wire"); QTest::newRow("Openbox-EWMH")<<false; QTest::newRow("controlled-org.gxde.Portal")<<true;
    }
    void providerEdges() {
        QFETCH(bool,wire); Source ordinary;QVERIFY(ordinary.startFixture(wire));
        QVERIFY(ordinary.command('M',"mapped normal"));
        auto watcher=createDragWatcher(); QSignalSpy edges(watcher.get(),&IDragWatcher::fullscreenChanged);
        QSignalSpy closes(watcher.get(),&IDragWatcher::portalClosed),drops(watcher.get(),&IDragWatcher::dropped);
        const auto state=watcher->start();QVERIFY2(bool(state),qPrintable(state.message));QTest::qWait(40);
        QVERIFY(edge(ordinary,edges,true,wire));QVERIFY(edge(ordinary,edges,false,wire));
        QCOMPARE(closes.count(),0);QCOMPARE(drops.count(),0);
        qInfo("W5 %s: active ordinary window 420x250 -> 1280x900 -> 420x250, fullscreenChanged(true,false), zero PortalClosed/drop events",wire?"controlled D-Bus":"native EWMH");
    }
    void shellObservation_data() {
        QTest::addColumn<bool>("wire"); QTest::addColumn<bool>("enabled"); QTest::addColumn<bool>("pinned");
        QTest::addColumn<bool>("staged"); QTest::addColumn<bool>("initiallyVisible");
        for (bool bus : {false,true}) {
            const QByteArray prefix = bus ? "DBus/" : "EWMH/";
            QTest::newRow((prefix+"on-pin-only").constData()) << bus << true << true << false << true;
            QTest::newRow((prefix+"on-stage-only").constData()) << bus << true << false << true << true;
            QTest::newRow((prefix+"on-neither").constData()) << bus << true << false << false << true;
            QTest::newRow((prefix+"off-visible").constData()) << bus << false << false << false << true;
            QTest::newRow((prefix+"off-hidden-with-stage").constData()) << bus << false << false << true << false;
        }
    }
    void shellObservation() {
        QFETCH(bool,wire); QFETCH(bool,enabled); QFETCH(bool,pinned); QFETCH(bool,staged); QFETCH(bool,initiallyVisible);
        QTemporaryDir profile;QVERIFY(profile.isValid());
        qputenv("XDG_DATA_HOME",profile.filePath("data").toUtf8());qputenv("XDG_CONFIG_HOME",profile.filePath("config").toUtf8());
        QSettings::setPath(QSettings::NativeFormat,QSettings::UserScope,profile.filePath("config"));
        qApp->setApplicationName("gxde-aios-desktop");
        Source foreground;QVERIFY(foreground.startFixture(wire));
        auto host=createShellHost(); AppEnvironment env(*host);
        // Load the genuine Main, PortalWindow, bridge and stores, without AppEnvironment::load's remote.start().
        env.qml.setInitialProperties({{"appTransport",QVariant::fromValue(&env.transport)},{"appEngine",QVariant::fromValue(&env.chat)},
            {"appRemote",QVariant::fromValue(&env.remote)},{"appDesk",QVariant::fromValue(&env.desk)},
            {"appPlatform",QVariant::fromValue(&env.platform)},{"appExtensions",QVariant::fromValue(&env.extensions)},{"appHost",QVariant::fromValue(host.get())}});
        env.qml.loadFromModule("Gxde.Desktop","Main");QVERIFY(!env.qml.rootObjects().isEmpty());
        auto *main=qobject_cast<QQuickWindow *>(env.qml.rootObjects().first());QVERIFY(main);
        auto *panel=main->findChild<QQuickWindow *>("portalWindow"), *todo=main->findChild<QQuickWindow *>("todoWindow");QVERIFY(panel && todo);
        DisplayState x; env.activate("chat"); QVERIFY(waitUntil([&]{return x.shown(main);}));
        auto click=[](QQuickWindow *owner, const char *name) {
            auto *item = owner->findChild<QQuickItem *>(QString::fromLatin1(name));
            if (!item || !item->isVisible() || !item->isEnabled() || item->window()!=owner) return false;
            const QPoint at=item->mapToScene(item->boundingRect().center()).toPoint();
            if (!QRect(QPoint(),owner->size()).contains(at)) return false;
            QTest::mouseClick(owner,Qt::LeftButton,Qt::NoModifier,at); // local Qt event; never XTest or host input
            return true;
        };
        QVERIFY(click(main,"connectionButton"));
        auto *settings=main->findChild<QObject *>("settingsDialog");
        QVERIFY(settings && waitUntil([&]{return settings->property("opened").toBool();}));
        auto *option=main->findChild<QQuickItem *>("portalHideOnFullscreen");
        QVERIFY(option && !option->property("checked").toBool()); // genuine application default in an empty profile
        QVERIFY(click(main,"portalHideOnFullscreen"));
        QVERIFY(waitUntil([&]{return option->property("checked").toBool() && panel->property("hideOnFullscreen").toBool();}));
        if (!enabled) {
            QVERIFY(click(main,"portalHideOnFullscreen"));
            QVERIFY(waitUntil([&]{return !option->property("checked").toBool() && !panel->property("hideOnFullscreen").toBool();}));
        }
        QVERIFY(QMetaObject::invokeMethod(settings,"close"));
        QVERIFY(waitUntil([&]{return !settings->property("visible").toBool();}));
        env.activate("todo"); QVERIFY(waitUntil([&]{return x.shown(todo);}));
        if(staged)QCOMPARE(env.desk.addAttachments({QVariantMap{{"text","F052 private staging item"}}}).size(),1);
        const auto items=env.desk.items();QCOMPARE(items.size(),staged?1:0);
        if(initiallyVisible){
            if(pinned || !enabled)env.activate("portal"); else QVERIFY(QMetaObject::invokeMethod(panel,"present",Q_ARG(QVariant,true)));
            QVERIFY2(waitUntil([&]{return x.shown(panel);}),qPrintable(env.platform.status()));
        } else QVERIFY(x.hidden(panel));
        auto *pin=panel->findChild<QQuickItem *>("portalPanelPinned");
        QVERIFY(pin && !pin->property("checked").toBool() && !panel->property("panelPinned").toBool());
        if (pinned) {
            QVERIFY(click(panel,"portalPanelPinned"));
            QVERIFY(waitUntil([&]{return pin->property("checked").toBool() && panel->property("panelPinned").toBool();}));
        }
        // A genuine, unresolved safety prompt in Main.qml. Never accept it and never open a URL.
        const QString sentinel="https://f052.invalid/not-opened";
        QVERIFY(QMetaObject::invokeMethod(main,"confirmUrl",Q_ARG(QVariant,sentinel)));
        QObject *prompt=nullptr;
        for(auto *o:main->findChildren<QObject *>()) if(o->metaObject()->indexOfProperty("targetUrl")>=0 && o->property("targetUrl").toString()==sentinel) {prompt=o;break;}
        QVERIFY(prompt && waitUntil([&]{return prompt->property("opened").toBool();}));
        QVERIFY(foreground.command('M',"mapped normal"));
        QVERIFY(initiallyVisible ? x.shown(panel) : x.hidden(panel));
        QSignalSpy reset(&env.transport,&DshTransport::hostReset),auth(&env.transport,&DshTransport::authenticatedChanged);
        QSignalSpy selection(&env.chat,&ChatEngine::selectedSessionChanged),dismiss(&env.platform,&PlatformBridge::portalDismissed);
        const auto sessions=env.chat.rowCount(); const auto selected=env.chat.selectedSessionId();
        auto watcher=createDragWatcher();QSignalSpy edges(watcher.get(),&IDragWatcher::fullscreenChanged);
        QVERIFY(watcher->start());QSignalSpy panelChanges(panel,&QWindow::visibleChanged);
        QVERIFY(edge(foreground,edges,true,wire));QTest::qWait(250);QVERIFY(env.platform.fullscreen());
        const bool entered=x.shown(panel);QVERIFY(entered || x.hidden(panel));
        const int entryChanges=panelChanges.count();
        QVERIFY(x.shown(main)&&x.shown(todo)&&prompt->property("opened").toBool());
        // Never manufacture a hidden baseline: an entry failure must fail even if exit looks correct.
        const bool beforeExit=x.shown(panel);panelChanges.clear();
        QVERIFY(edge(foreground,edges,false,wire));QTest::qWait(250);QVERIFY(!env.platform.fullscreen());
        const bool exited=x.shown(panel);QVERIFY(exited || x.hidden(panel));
        QVERIFY(x.shown(main)&&x.shown(todo)&&prompt->property("opened").toBool());QCOMPARE(prompt->property("targetUrl").toString(),sentinel);
        QCOMPARE(reset.count(),0);QCOMPARE(auth.count(),0);QCOMPARE(selection.count(),0);QCOMPARE(dismiss.count(),0);
        QCOMPARE(env.chat.rowCount(),sessions);QCOMPARE(env.chat.selectedSessionId(),selected);QCOMPARE(env.desk.items(),items);
        const auto state=[](bool v){return v?"mapped":"hidden";};
        QCOMPARE(panel->property("panelPinned").toBool(),pinned);QCOMPARE(panel->property("hideOnFullscreen").toBool(),enabled);
        QVERIFY(foreground.command('I',"normal focused"));
        qInfo().nospace()<<"F052 observation: option="<<enabled<<" panelPinned="<<pinned<<" stage="<<items.size()
            <<" before="<<state(initiallyVisible)<<" enter="<<state(entered)<<" beforeExit="<<state(beforeExit)<<" exit="<<state(exited)
            <<" visibleChanged enter/exit="<<entryChanges<<"/"<<panelChanges.count()<<"; workspace/todo/URL confirmation and foreground retained; no auth/reset/session-selection events";
        if(!enabled){QCOMPARE(entered,initiallyVisible);QCOMPARE(exited,beforeExit);QCOMPARE(entryChanges,0);QCOMPARE(panelChanges.count(),0);}
        const bool entryMatches = entered == (enabled ? false : initiallyVisible);
        const bool exitMatches = exited == (enabled ? (pinned || staged) : beforeExit);
        qInfo("Legacy comparison with real controls: enter=%s exit=%s",entryMatches ? "matches" : "MISMATCH",exitMatches ? "matches" : "MISMATCH");
        if (qgetenv("F052_COMPARE") == "1") {
            QVERIFY2(!enabled || !beforeExit, "The enabled policy did not establish the hidden exit baseline");
            QVERIFY2(entryMatches, "W4 panel mapping on entry differs from the requested legacy policy");
            QVERIFY2(exitMatches, "W4 panel mapping on exit differs from the requested legacy policy");
        }
    }
};
int main(int argc,char **argv) {
    if(!isolated("F052_PARENT_NET","/proc/self/ns/net")||!isolated("F052_PARENT_PID","/proc/self/ns/pid") || qgetenv("DISPLAY")!=":94" || qgetenv("HOME")!="/tmp/w5-home"){
        std::fputs("Use the private F052 desktop wrapper only.\n",stderr);return 2;
    }
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);app.setOrganizationName("GXDE");
    if(argc==2 && (QByteArray(argv[1])=="--wire-app" || QByteArray(argv[1])=="--native-app"))return ordinary(app,QByteArray(argv[1])=="--wire-app");
    QQuickStyle::setStyle("Fusion");FullscreenProbe test;return QTest::qExec(&test,argc,argv);
}
#include "probe.moc"
