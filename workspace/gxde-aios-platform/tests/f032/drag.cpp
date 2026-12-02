#include <gxde_platform/portal.h>
#include <QApplication>
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QDeadlineTimer>
#include <QDrag>
#include <QDragEnterEvent>
#include <QFile>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>
#include <QProcess>
#include <QScopeGuard>
#include <QSocketNotifier>
#include <QTest>
#include <QWidget>
#include <xcb/xcb.h>
#include <xcb/xtest.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>

using namespace gxde::platform;
namespace {
bool differentNamespace(const char *env, const char *path) {
    char ns[128]; const auto length = ::readlink(path, ns, sizeof ns);
    const QByteArray parent = qgetenv(env);
    return length > 0 && length < ssize_t(sizeof ns) && !parent.isEmpty() && parent != QByteArray(ns,length);
}
bool isolated() {
    return qgetenv("DISPLAY") == ":96" && qgetenv("HOME") == "/tmp/f032-home" &&
        qgetenv("XDG_CURRENT_DESKTOP") == "W5-F032" && !qgetenv("DBUS_SESSION_BUS_ADDRESS").isEmpty() &&
        differentNamespace("F032_OUTER_NET", "/proc/self/ns/net") && differentNamespace("F032_OUTER_PID", "/proc/self/ns/pid");
}
void report(const QByteArray &message) { std::fwrite(message.constData(),1,size_t(message.size()),stdout); std::putchar('\n'); std::fflush(stdout); }
QByteArray mark(const char *what,int n) { return QByteArray(what)+' '+QByteArray::number(n); }
template<class F> bool waitFor(F &&predicate,int ms=2500) {
    QDeadlineTimer end(ms);
    while (!predicate()) { if (end.hasExpired()) return false; QTest::qWait(5); }
    return true;
}

// Advertise one opaque format, never store text, URLs, images or bytes. A request for
// data is observable as a test failure; no caller can receive payload from this fixture.
class Offer final : public QMimeData {
public:
    explicit Offer(int &requests) : requests_(requests) {}
    QStringList formats() const override { return {QStringLiteral("application/x-w5-f032-probe")}; }
    bool hasFormat(const QString &mime) const override { return mime == QLatin1String("application/x-w5-f032-probe"); }
protected:
    QVariant retrieveData(const QString &,QMetaType) const override { report(mark("data-request",++requests_));return {}; }
private:
    int &requests_;
};
class Source final : public QWidget {
public:
    int rounds=0, requests=0;
    bool running=false;
    void cancelOwnDrag() { if(running) {report(mark("cancel",rounds)); QDrag::cancel();} }
protected:
    void mousePressEvent(QMouseEvent *e) override {
        if(e->button()==Qt::LeftButton && !running){origin_=e->position().toPoint(); armed_=true; report(mark("press",rounds+1));}
    }
    void mouseReleaseEvent(QMouseEvent *) override {armed_=false;}
    void mouseMoveEvent(QMouseEvent *e) override {
        if(!armed_ || running || !(e->buttons() & Qt::LeftButton) ||
            (e->position().toPoint()-origin_).manhattanLength()<QApplication::startDragDistance())return;
        running=true; armed_=false; const int n=++rounds;
        auto *drag=new QDrag(this); drag->setMimeData(new Offer(requests));
        QPixmap icon(16,16);icon.fill(Qt::blue);drag->setPixmap(icon);drag->setHotSpot({3,3});
        connect(drag,&QDrag::actionChanged,this,[n](Qt::DropAction action){if(action==Qt::CopyAction)report(mark("can-drop",n));});
        report(mark("exec",n));
        const auto result=drag->exec(Qt::CopyAction,Qt::CopyAction);
        running=false;report(mark("return",n)+' '+QByteArray::number(int(result)));
    }
    void paintEvent(QPaintEvent *) override {QPainter p(this);p.fillRect(rect(),QColor(45,83,141));p.setPen(Qt::white);p.drawText(rect(),Qt::AlignCenter,"F032 source");}
private:
    QPoint origin_;
    bool armed_=false;
};
class Target final : public QWidget {
public:
    Target(){setAcceptDrops(true);}
    int enters=0, leaves=0, ignored=0;
protected:
    void dragEnterEvent(QDragEnterEvent *e) override {e->acceptProposedAction();report(mark("enter",++enters));}
    void dragMoveEvent(QDragMoveEvent *e) override {e->acceptProposedAction();}
    void dragLeaveEvent(QDragLeaveEvent *) override {report(mark("leave",++leaves));}
    void dropEvent(QDropEvent *e) override {e->setDropAction(Qt::IgnoreAction); e->ignore();report(mark("ignored-drop",++ignored));}
    void paintEvent(QPaintEvent *) override {QPainter p(this);p.fillRect(rect(),QColor(114,65,44));p.setPen(Qt::white);p.drawText(rect(),Qt::AlignCenter,"F032 target: no data accepted");}
};
int runWindow(QApplication &app,bool isSource) {
    std::unique_ptr<QWidget> window;
    Source *source=nullptr; Target *target=nullptr;
    if(isSource){source=new Source;window.reset(source);}else{target=new Target;window.reset(target);}
    window->setWindowTitle(isSource?"F032 own source":"F032 own target");
    window->setGeometry(isSource?65:625,160,240,150);window->show();
    report("ready "+QByteArray::number(window->winId()));
    QSocketNotifier life(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&life,&QSocketNotifier::activated,&app,[&]{
        char c;
        if(::read(STDIN_FILENO,&c,1)!=1){life.setEnabled(false);if(source)source->cancelOwnDrag();app.quit();return;}
        if(c=='c' && source && source->running)source->cancelOwnDrag();
        else if(c=='s' && source)report(mark("source-summary",source->rounds)+' '+QByteArray::number(source->requests)+' '+QByteArray::number(source->running));
        else if(c=='s' && target)report(mark("target-summary",target->enters)+' '+QByteArray::number(target->ignored));
        else app.exit(3);
    });
    return app.exec();
}
class Peer {
public:
    QProcess process;
    xcb_window_t window=0;
    QList<QByteArray> events;
    bool start(const char *role) {
        process.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        process.start(QCoreApplication::applicationFilePath(),{QString::fromLatin1(role)});
        if (!waitFor([&]{read();return !events.isEmpty() || process.state()==QProcess::NotRunning;})) return false;
        if(events.isEmpty() || !events.first().startsWith("ready "))return false;
        window=events.first().mid(6).toUInt();return window!=0;
    }
    void read(){while(process.canReadLine())events.append(process.readLine().trimmed());}
    bool has(const QByteArray &value){read();return events.contains(value);}
    bool returned(int n){read();const QByteArray prefix=mark("return",n)+' ';for(const auto &e:events)if(e.startsWith(prefix))return true;return false;}
    qsizetype count(const QByteArray &prefix) {read(); qsizetype n=0; for(const auto &e:events) if(e.startsWith(prefix))++n; return n;}
    bool command(char c){return process.write(&c,1)==1 && (process.bytesToWrite()==0 || process.waitForBytesWritten(800));}
    bool finish(){process.closeWriteChannel();return process.waitForFinished(1500) && process.exitStatus()==QProcess::NormalExit && process.exitCode()==0;}
    ~Peer(){if(process.state()!=QProcess::NotRunning && !finish()){process.kill();process.waitForFinished(1000);}}
};

// Test-only stimulus: no target/display/key/button parameters from a caller. Only
// left-button gestures between two PID-checked mapped fixture windows on this Xvfb.
class PrivateGesture {
    using Conn=std::unique_ptr<xcb_connection_t,decltype(&xcb_disconnect)>;
    Conn conn_{nullptr,xcb_disconnect}; xcb_window_t root_=0, lastTarget_=0;bool down_=false;
    xcb_atom_t atom(const char *s){auto *r=xcb_intern_atom_reply(conn_.get(),xcb_intern_atom(conn_.get(),false,std::strlen(s),s),nullptr);
        auto a=r?r->atom:xcb_atom_t(0);std::free(r);return a;}
    bool fake(uint8_t type,uint8_t detail,int16_t x=0,int16_t y=0){
        auto *e=xcb_request_check(conn_.get(),xcb_test_fake_input_checked(conn_.get(),type,detail,XCB_CURRENT_TIME,root_,x,y,0));
        const bool ok=!e && !xcb_connection_has_error(conn_.get());std::free(e);return ok;}
public:
    PrivateGesture(){if(!isolated())return;conn_.reset(xcb_connect(nullptr,nullptr));if(!xcb_connection_has_error(conn_.get()))root_=xcb_setup_roots_iterator(xcb_get_setup(conn_.get())).data->root;}
    bool ready(){const auto *e=root_?xcb_get_extension_data(conn_.get(),&xcb_test_id):nullptr;return e && e->present;}
    bool mapped(const Peer &app) {
        auto *attr=xcb_get_window_attributes_reply(conn_.get(),xcb_get_window_attributes(conn_.get(),app.window),nullptr);
        bool ok=attr && attr->map_state==XCB_MAP_STATE_VIEWABLE;std::free(attr);
        auto *r=xcb_get_property_reply(conn_.get(),xcb_get_property(conn_.get(),false,app.window,atom("_NET_WM_PID"),XCB_ATOM_CARDINAL,0,1),nullptr);
        ok=ok && r && r->type==XCB_ATOM_CARDINAL && r->format==32 && r->value_len==1 &&
            *static_cast<const uint32_t *>(xcb_get_property_value(r))==quint32(app.process.processId());std::free(r);return ok;
    }
    bool move(const Peer &app,bool pastThreshold=false){
        if(!mapped(app))return false;
        auto *r=xcb_translate_coordinates_reply(conn_.get(),xcb_translate_coordinates(conn_.get(),app.window,root_,pastThreshold?100:40,65),nullptr);
        const bool ok=r && r->same_screen && fake(XCB_MOTION_NOTIFY,0,r->dst_x,r->dst_y);
        lastTarget_=ok?app.window:0;std::free(r);return ok;
    }
    bool press(const Peer &source){if(down_ || lastTarget_!=source.window || !mapped(source))return false;down_=fake(XCB_BUTTON_PRESS,1);return down_;}
    bool release(){if(!down_)return false;if(!fake(XCB_BUTTON_RELEASE,1))return false;down_=false;return true;}
    xcb_window_t xdndOwner(){auto *r=xcb_get_selection_owner_reply(conn_.get(),xcb_get_selection_owner(conn_.get(),atom("XdndSelection")),nullptr);
        const auto w=r?r->owner:xcb_window_t(0);std::free(r);return w;}
    ~PrivateGesture(){if(down_)release();}
};
}

class NativeDragTest final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void releaseCancelRelease_data(){
        QTest::addColumn<bool>("immediate");
        QTest::newRow("settled-restart") << false;
        QTest::newRow("no-observer-turn-between-up-and-next-down") << true;
    }
    void releaseCancelRelease(){
        QFETCH(bool,immediate);
        const auto service=QDBusConnection::sessionBus().interface()->isServiceRegistered("org.gxde.Portal");
        QVERIFY(service.isValid() && !service.value());QCOMPARE(QGuiApplication::platformName(),QStringLiteral("xcb"));
        QFile rc("/tmp/openbox.xml");QVERIFY(rc.open(QIODevice::WriteOnly));
        rc.write("<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew></focus></openbox_config>");rc.close();
        QProcess wm;wm.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        const auto wmReady=QStringLiteral("/run/f032/wm-ready-%1").arg(int(immediate));
        wm.start("openbox",{"--sm-disable","--config-file",rc.fileName(),"--startup",QStringLiteral("/usr/bin/touch ")+wmReady});
        auto stopWm=qScopeGuard([&]{if(wm.state()!=QProcess::NotRunning){wm.terminate();if(!wm.waitForFinished(1000)){wm.kill();wm.waitForFinished(1000);}}});
        QVERIFY(wm.waitForStarted(1500) && waitFor([&]{return QFile::exists(wmReady);}));
        Peer target,source;QVERIFY(target.start("--target"));QVERIFY(source.start("--source"));
        QVERIFY(target.process.processId()!=source.process.processId() && target.window!=source.window);
        PrivateGesture pointer;QVERIFY(pointer.ready());QVERIFY(waitFor([&]{return pointer.mapped(source) && pointer.mapped(target);}));
        auto watcher=createDragWatcher();QByteArray timeline;int receipts=0;
        connect(watcher.get(),&IDragWatcher::dragStarted,this,[&]{timeline.append('S');}); // don't read even the offered names
        connect(watcher.get(),&IDragWatcher::dragEnded,this,[&]{timeline.append('E');});
        connect(watcher.get(),&IDragWatcher::dropped,this,[&]{++receipts;});
        const auto started=watcher->start();QVERIFY2(bool(started),qPrintable(started.message));
        QByteArray expected;int rejected=0; xcb_window_t previousOwner=XCB_NONE;
        for(int n=1;n<=3;++n){
            if (!immediate || n!=3) {
                QVERIFY(pointer.move(source));QVERIFY(pointer.press(source));
                QVERIFY2(waitFor([&]{return source.has(mark("press",n));}),"Private press did not reach source");
                QVERIFY(pointer.move(source,true));
            }
            QVERIFY(waitFor([&]{return source.has(mark("press",n)) && source.has(mark("exec",n));}));
            expected+='S';QVERIFY2(waitFor([&]{return timeline==expected;}),timeline.constData());
            const auto initialOwner=pointer.xdndOwner();QVERIFY(initialOwner!=XCB_NONE);
            if(n==3) qInfo().noquote()<<"At third genuine start: same source process, same native selection owner="<<(initialOwner==previousOwner)<<"watcher="<<timeline;
            previousOwner=initialOwner;
            QVERIFY(pointer.move(target));QVERIFY2(waitFor([&]{return target.has(mark("enter",n)) && source.has(mark("can-drop",n));}),"Missing native cross-process dragEnter/can-drop handshake");
            if (n==3) QTest::qWait(125); // Prior end/poll must not close the new drag while it is still held.
            QCOMPARE(timeline,expected);QCOMPARE(receipts,0);
            if(n==2){
                const auto leaves=target.count("leave ");
                QVERIFY(source.command('c'));
                QVERIFY(waitFor([&]{return source.has(mark("cancel",n)) && source.has(mark("return",n)+" 0") && target.count("leave ")>leaves;}));
                QTest::qWait(125); // observe the cancel boundary separately; do not fabricate a release, owner change, or timeout end
                qInfo()<<"Source cancelled with virtual button still held: owner retained="<<(pointer.xdndOwner()==initialOwner)<<"watcher ended before release="<<(timeline==expected+'E');
                QVERIFY(timeline==expected || timeline==expected+'E');
                if(immediate){
                    QVERIFY(source.command('s'));QVERIFY(waitFor([&]{return source.has("source-summary 2 0 0");}));
                    QVERIFY(target.command('s'));QVERIFY(waitFor([&]{return target.has("target-summary 2 1");}));
                    QVERIFY(pointer.release());QVERIFY(pointer.move(source));QVERIFY(pointer.press(source));QVERIFY(pointer.move(source,true));
                    // No event pumping above: a retained owner must not merge the two gestures
                    // or invert E2/S3 when the next genuine toolkit ownership claim arrives.
                    expected+='E';
                    qInfo()<<"Immediate re-drag requested without letting the watcher sample a button-up interval";
                    continue;
                }
                QVERIFY(pointer.release());
            } else {
                QVERIFY(pointer.release());++rejected;
                QVERIFY(waitFor([&]{return source.returned(n) && target.has(mark("ignored-drop",rejected));}));
            }
            expected+='E';QVERIFY2(waitFor([&]{return timeline==expected;}),timeline.constData());
            QTest::qWait(90);QCOMPARE(timeline,expected);QCOMPARE(receipts,0);
            QVERIFY(source.command('s'));QVERIFY(waitFor([&]{return source.has(mark("source-summary",n)+" 0 0");}));
            QVERIFY(target.command('s'));QVERIFY(waitFor([&]{return target.has(mark("target-summary",n)+' '+QByteArray::number(rejected));}));
            qInfo().noquote()<<"Real QDrag"<<n<<(n==2?"source cancel + release":"release on rejecting window")<<"watcher="<<timeline<<"ignoredDropEvents="<<rejected<<"data requests=0 watcher receipts=0";
        }
        // Both endpoints stay alive until every pair has ended; process destruction cannot account for the ends.
        QCOMPARE(timeline,QByteArray("SESESE"));QCOMPARE(receipts,0);
        watcher->stop();QVERIFY(source.finish());QVERIFY(target.finish());
        QCOMPARE(source.count("data-request "),0); // include any late toolkit transaction before source exit
    }
};
int main(int argc,char **argv){
    if(!isolated()){std::fputs("Run only through the F032 private Xvfb wrapper.\n",stderr);return 2;}
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);
    if(argc==2 && QByteArray(argv[1])=="--source")return runWindow(app,true);
    if(argc==2 && QByteArray(argv[1])=="--target")return runWindow(app,false);
    NativeDragTest test;return QTest::qExec(&test,argc,argv);
}
#include "drag.moc"
