#include <gxde_platform/computer_use.h>
#include <QTest>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusMetaType>
#include <QDBusVirtualObject>
#include <QProcess>
#include <QScopeGuard>
#include <QElapsedTimer>
#include <QGuiApplication>
#include <X11/Xlib.h>
#include <X11/keysym.h>
#include <X11/extensions/XTest.h>
#undef Status
#undef None
using namespace gxde::platform;
namespace {
constexpr auto svc="org.freedesktop.portal.Desktop", base="/org/freedesktop/portal/desktop", iface="org.freedesktop.portal.GlobalShortcuts";
class Portal final : public QDBusVirtualObject {
public:
    QString session; bool deny=false;
    QString introspect(const QString &) const override {return {};}
    bool handleMessage(const QDBusMessage &m,const QDBusConnection &c) override {
        const auto args=m.arguments();
        if (m.member()=="Close") {c.send(m.createReply()); return true;}
        if (m.interface()=="test.Stop") {
            if(m.member()=="Deny") deny=true;
            if(m.member()=="Trigger") {auto sig=QDBusMessage::createSignal(base,iface,"Activated"); sig << QVariant::fromValue(QDBusObjectPath(session)) << QStringLiteral("gxde-stop") << qulonglong(0) << QVariantMap{};c.send(sig);}
            if(m.member()=="Revoke") {auto sig=QDBusMessage::createSignal(session,"org.freedesktop.portal.Session","Closed"); sig << QVariantMap{};c.send(sig);}
            c.send(m.createReply());return true;
        }
        if(m.interface()!=iface || (m.member()!="CreateSession" && m.member()!="BindShortcuts")) return false;
        const auto opts=qdbus_cast<QVariantMap>(args.last()); const auto user=m.service().mid(1).replace('.','_');
        const auto req=QString(base)+"/request/"+user+'/'+opts.value("handle_token").toString();
        QVariantMap results;
        if(m.member()=="CreateSession") {session=QString(base)+"/session/"+user+'/'+opts.value("session_handle_token").toString();results.insert("session_handle",session);}
        else { // Copy the advertised wire type from the request; report the negotiated physical trigger.
            QDBusArgument bound; bound.beginArray(qDBusRegisterMetaType<QPair<QString,QVariantMap>>());
            bound << qMakePair(QStringLiteral("gxde-stop"),QVariantMap{{"trigger_description","Ctrl+Alt+Esc"}});bound.endArray();results.insert("shortcuts",QVariant::fromValue(bound));
        }
        c.send(m.createReply(QVariant::fromValue(QDBusObjectPath(req))));
        auto response=QDBusMessage::createSignal(req,"org.freedesktop.portal.Request","Response");response << uint(deny?1:0) << results; c.send(response);return true;
    }
};
}
class EmergencyTests : public QObject {
    Q_OBJECT
    static void call(const QString &name) {QDBusConnection::sessionBus().call(QDBusMessage::createMethodCall(svc,base,"test.Stop",name));}
private Q_SLOTS:
    void initTestCase(){QVERIFY2(qgetenv("XDG_CURRENT_DESKTOP")=="GXDE-W5-TEST","Run only through isolated CTest");}
    void chordAndShake_data(){QTest::addColumn<bool>("shake");QTest::newRow("hotkey")<<false;QTest::newRow("shake")<<true;}
    void chordAndShake(){
        QFETCH(bool,shake);Display *d=XOpenDisplay(nullptr);QVERIFY(d);auto close=qScopeGuard([&]{XCloseDisplay(d);});
        int event,error,major,minor;QVERIFY(XTestQueryExtension(d,&event,&error,&major,&minor));
        auto stop=createEmergencyStop(); auto arm=stop->arm();QVERIFY2(arm,qPrintable(arm.message)); QVERIFY(stop->armed());QThread::msleep(10);
        QElapsedTimer t; t.start();
        if(shake){ for(int i=0;i<8 && !stop->tripped();++i){XTestFakeMotionEvent(d,DefaultScreen(d),i%2?250:100,250,0);XSync(d,False);QThread::msleep(10);} }
        else { int keys[]={XK_Control_L,XK_Alt_L,XK_Escape};for(auto k:keys)XTestFakeKeyEvent(d,XKeysymToKeycode(d,k),True,0);
            for(int i=2;i>=0;--i)XTestFakeKeyEvent(d,XKeysymToKeycode(d,keys[i]),False,0); XSync(d,False); }
        // Deliberately do not pump the Qt GUI event loop while timing the independent monitor.
        while(!stop->tripped() && t.elapsed()<200)QThread::msleep(1);
        qInfo("%s to terminal latch: %lld ms",shake?"pointer gesture":"stop chord",static_cast<long long>(t.elapsed()));
        QVERIFY(stop->tripped());QVERIFY(t.elapsed()<200);QVERIFY(!stop->armed());QCOMPARE(stop->arm().code,Code::Stopped);
    }
    void portalAuthorization_data(){QTest::addColumn<QString>("action");for(auto s:{"Deny","Trigger","Revoke"})QTest::newRow(s)<<QString(s);}
    void portalAuthorization(){QFETCH(QString,action);QProcess child;child.start(QCoreApplication::applicationFilePath(),{"--portal"});QVERIFY(child.waitForReadyRead(3000));
        auto cleanup=qScopeGuard([&]{child.terminate();child.waitForFinished(2000);qputenv("XDG_SESSION_TYPE","x11");});
        qputenv("XDG_SESSION_TYPE","wayland");if(action=="Deny")call(action);auto stop=createEmergencyStop();auto armed=stop->arm();
        if(action=="Deny"){QCOMPARE(armed.code,Code::Denied);QVERIFY(!stop->armed());return;}
        QVERIFY2(armed,qPrintable(armed.message));call(action);QTRY_VERIFY_WITH_TIMEOUT(stop->tripped(),500);QVERIFY(!stop->armed());
    }
};
int main(int argc,char **argv){
    QGuiApplication app(argc,argv);
    if(app.arguments().contains("--portal")){Portal portal;auto c=QDBusConnection::sessionBus();if(!c.registerVirtualObject(base,&portal,QDBusConnection::SubPath)||!c.registerService(svc))return 1;
        std::puts("ready");std::fflush(stdout);return app.exec();}
    EmergencyTests tests;return QTest::qExec(&tests,argc,argv);
}
#include "emergency.moc"
