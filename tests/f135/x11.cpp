#include "isolation.h"
#include "samples.h"
#include <QCryptographicHash>
#include <QDeadlineTimer>
#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <QJsonArray>
#include <QProcess>
#include <QSaveFile>
#include <QScopeGuard>
#include <QStyleHints>
#include <QTemporaryDir>
#include <QTest>
#include <QUuid>
#include <xcb/xcb.h>
#include <xcb/xtest.h>
#include <cstdlib>
#include <cstring>
#include <memory>

namespace {
QString digest(const QByteArray &b){return QString::fromLatin1(QCryptographicHash::hash(b,QCryptographicHash::Sha256).toHex());}
bool save(const QString &path,const QJsonObject &object){QSaveFile f(path);if(!f.open(QIODevice::WriteOnly))return false;
    const auto bytes=QJsonDocument(object).toJson(QJsonDocument::Indented);return f.write(bytes)==bytes.size() && f.commit();}
template<class F> bool until(F f,int ms=4000){QDeadlineTimer deadline(ms);while(!f()){if(deadline.hasExpired())return false;QTest::qWait(5);}return true;}
QProcessEnvironment profile(const QString &root){auto e=QProcessEnvironment::systemEnvironment();
    for(const auto &p:{qMakePair("XDG_DATA_HOME","data"),qMakePair("XDG_CONFIG_HOME","config"),qMakePair("XDG_CACHE_HOME","cache")}){
        const auto dir=root+'/'+p.second;QDir().mkpath(dir);e.insert(p.first,dir);
    }return e;}
class Peer {
    QList<QJsonObject> records_;
    void drain(){while(process.canReadLine()){
        const auto row=QJsonDocument::fromJson(process.readLine()).object();
        if(!row.value("e").isString()){error="Invalid peer JSONL event";return;}
        records_.append(row);if(row.value("e")=="error")error=QString::fromUtf8(QJsonDocument(row).toJson(QJsonDocument::Compact));
    }}
public:
    QProcess process;QString error;QJsonObject ready;
    void start(const QString &bin,const QStringList &args,const QProcessEnvironment &env){
        process.setProcessEnvironment(env);process.setProcessChannelMode(QProcess::ForwardedErrorChannel);process.start(bin,args);
    }
    bool wait(const QString &key,QJsonObject &found,int ms=5000){
        const bool done=until([&]{drain();if(!error.isEmpty())return true;
            for(const auto &r:std::as_const(records_))if(r.value("e")==key){found=r;return true;}
            return process.state()==QProcess::NotRunning;},ms);
        if(!done||!error.isEmpty()||found.value("e")!=key){if(error.isEmpty())error=QString("Missing %1, peer state=%2, exit=%3").arg(key).arg(int(process.state())).arg(process.exitCode());return false;}return true;
    }
    bool waitReady(){return wait("ready",ready,8000);}
    bool command(char c){return process.write(&c,1)==1 && (process.bytesToWrite()==0||process.waitForBytesWritten(1000));}
    bool finish(){if(process.state()!=QProcess::NotRunning){process.closeWriteChannel();if(!process.waitForFinished(2200))return false;}drain();return process.exitStatus()==QProcess::NormalExit && process.exitCode()==0 && error.isEmpty();}
    xcb_window_t window() const {return xcb_window_t(ready.value("win").toInteger());}
    ~Peer(){if(process.state()!=QProcess::NotRunning && !finish()){process.kill();process.waitForFinished(1000);}}
};
// No general input interface: positions are resolved only for the two mapped client XIDs from owned children.
class PrivatePointer {
    std::unique_ptr<xcb_connection_t,decltype(&xcb_disconnect)> c_{nullptr,xcb_disconnect};
    xcb_window_t root_=0; xcb_atom_t pidAtom_=0;bool down_=false;
    bool fake(uint8_t type,uint8_t detail,QPoint p={}){
        auto *err=xcb_request_check(c_.get(),xcb_test_fake_input_checked(c_.get(),type,detail,XCB_CURRENT_TIME,root_,p.x(),p.y(),0));
        const bool ok=!err&&!xcb_connection_has_error(c_.get());free(err);return ok;
    }
    bool hits(xcb_window_t target,QPoint point){
        auto w=root_; // Follow the private WM frame to the client, never accept a title as identity.
        for(int i=0;i<16 && w;++i){
            if(w==target)return true;
            auto *r=xcb_translate_coordinates_reply(c_.get(),xcb_translate_coordinates(c_.get(),root_,w,point.x(),point.y()),nullptr);
            w=r&&r->same_screen?r->child:xcb_window_t(0);free(r);
        }return false;
    }
public:
    PrivatePointer(){if(!f135::isolated()||qgetenv("QT_QPA_PLATFORM")!="xcb")return;c_.reset(xcb_connect(nullptr,nullptr));if(xcb_connection_has_error(c_.get()))return;
        root_=xcb_setup_roots_iterator(xcb_get_setup(c_.get())).data->root;
        constexpr char pid[]="_NET_WM_PID";auto *r=xcb_intern_atom_reply(c_.get(),xcb_intern_atom(c_.get(),true,sizeof(pid)-1,pid),nullptr);if(r)pidAtom_=r->atom;free(r);
    }
    bool ready(){const auto *e=root_?xcb_get_extension_data(c_.get(),&xcb_test_id):nullptr;return e&&e->present&&pidAtom_;}
    bool position(const Peer &peer,QPoint local,QPoint &out){const auto w=peer.window();if(!w||w==root_||peer.process.state()!=QProcess::Running)return false;
        auto *p=xcb_get_property_reply(c_.get(),xcb_get_property(c_.get(),false,w,pidAtom_,XCB_ATOM_CARDINAL,0,1),nullptr);
        bool ok=p && p->type==XCB_ATOM_CARDINAL && p->format==32 && p->value_len==1 && *static_cast<const uint32_t*>(xcb_get_property_value(p))==quint32(peer.process.processId());free(p);
        auto *a=xcb_get_window_attributes_reply(c_.get(),xcb_get_window_attributes(c_.get(),w),nullptr);ok=ok&&a&&a->map_state==XCB_MAP_STATE_VIEWABLE;free(a);
        auto *g=xcb_get_geometry_reply(c_.get(),xcb_get_geometry(c_.get(),w),nullptr);ok=ok&&g&&local.x()>=0&&local.y()>=0&&local.x()<g->width&&local.y()<g->height;free(g);
        if(!ok)return false;
        auto *r=xcb_translate_coordinates_reply(c_.get(),xcb_translate_coordinates(c_.get(),w,root_,local.x(),local.y()),nullptr);
        ok=r&&r->same_screen;if(ok)out={r->dst_x,r->dst_y};free(r);return ok;
    }
    bool pressHandle(const Peer &source,QPoint local){QPoint global;if(down_||!position(source,local,global)||!hits(source.window(),global))return false;
        if(!fake(XCB_MOTION_NOTIFY,0,global))return false;down_=fake(XCB_BUTTON_PRESS,1);return down_;}
    bool moveInside(const Peer &peer,QPoint local){QPoint global;return down_&&position(peer,local,global)&&fake(XCB_MOTION_NOTIFY,0,global);}
    bool release(){if(!down_||!fake(XCB_BUTTON_RELEASE,1))return false;down_=false;return true;}
    ~PrivatePointer(){if(down_)release();}
};
}

class OutgoingText final : public QObject {
    Q_OBJECT
    QProcess wm;QString run;
private Q_SLOTS:
    void initTestCase(){QCOMPARE(QGuiApplication::platformName(),QStringLiteral("xcb"));
        run=QUuid::createUuid().toString(QUuid::WithoutBraces);
        QVERIFY(save("/evidence/run.json",{{"schema",1},{"run",run},{"backend","private Xvfb/Openbox"}}));
        QFile rc("/tmp/f135-openbox.xml");QVERIFY(rc.open(QIODevice::WriteOnly));
        rc.write("<openbox_config xmlns=\"http://openbox.org/3.4/rc\"><focus><focusNew>yes</focusNew></focus></openbox_config>");rc.close();
        auto wmEnv=QProcessEnvironment::systemEnvironment();wmEnv.insert("XDG_DATA_DIRS","/usr/share");
        wm.setProcessEnvironment(wmEnv);wm.setProcessChannelMode(QProcess::MergedChannels);
        wm.start("openbox",{"--sm-disable","--config-file",rc.fileName(),"--startup","/usr/bin/touch /run/f135/wm-ready"});
        QVERIFY2(wm.waitForStarted(1800)&&until([&]{return QFile::exists("/run/f135/wm-ready")||wm.state()==QProcess::NotRunning;})&&wm.state()==QProcess::Running,
                 wm.readAll().constData());
    }
    void viaPortalHandle_data(){QTest::addColumn<QString>("scenario");
        for(const auto *s:{"accept-unpinned","accept-pinned","cancel","reject-enter","reject-drop"})QTest::newRow(s)<<QString::fromLatin1(s);}
    void viaPortalHandle(){QFETCH(QString,scenario);const auto variant=scenario.toLatin1();
        const QByteArray expected=f135::sample(variant);const bool accepts=scenario.startsWith("accept-");
        const bool pinned=scenario=="accept-pinned",cancel=scenario=="cancel",earlyNo=scenario=="reject-enter";
        QTemporaryDir profileDir("/tmp/f135-home/row-XXXXXX");QVERIFY(profileDir.isValid());
        const auto srcEnv=profile(profileDir.filePath("source")),sinkEnv=profile(profileDir.filePath("receiver"));
        QJsonObject record{{"schema",1},{"run",run},{"case",scenario},{"complete",false},
            {"input",QJsonObject{{"mime","text/plain"},{"bytes64",QString::fromLatin1(expected.toBase64())},{"length",expected.size()},{"sha256",digest(expected)}}}};
        const auto path=QStringLiteral("/evidence/")+scenario+".json";
        auto incomplete=qScopeGuard([&]{if(!save(path,record))qWarning()<<"Could not preserve incomplete row"<<scenario;});
        Peer sink,source;sink.start("/w5/sink",{scenario},sinkEnv);QVERIFY2(sink.waitReady(),qPrintable(sink.error));
        source.start("/w5/source",{scenario},srcEnv);QVERIFY2(source.waitReady(),qPrintable(source.error));
        const QString id=source.ready["id"].toString(),guard=source.ready["guard"].toString();
        record["sourceBefore"]=source.ready;record["sourcePid"]=source.process.processId();record["receiverPid"]=sink.process.processId();
        QVERIFY(!id.isEmpty()&&!guard.isEmpty()&&id!=guard&&source.process.processId()!=sink.process.processId());
        QCOMPARE(source.ready["count"].toInt(-1),2);QVERIFY(source.ready["pinned"].isBool());QCOMPARE(source.ready["pinned"].toBool(),pinned);
        QVERIFY(source.ready["selected"].toBool());QVERIFY(source.ready["hx"].isDouble()&&source.ready["hy"].isDouble());
        const QPoint handle=QPointF(source.ready["hx"].toDouble(),source.ready["hy"].toDouble()).toPoint();
        PrivatePointer pointer;QVERIFY(pointer.ready());QPoint start,top;
        QVERIFY(until([&]{return pointer.position(source,handle,start)&&pointer.position(sink,{0,0},top);}));
        const int y=qBound(20,start.y()-top.y(),sink.ready["height"].toInt()-20);
        const QPoint destination(sink.ready["width"].toInt()/2,y);QPoint destRoot;
        QVERIFY(pointer.position(sink,destination,destRoot));QVERIFY(destRoot.x()-start.x()>QGuiApplication::styleHints()->startDragDistance());
        QVERIFY2(pointer.pressHandle(source,handle),"Actual selected drag handle is not mapped/owned at its position");
        // Horizontal threshold crossing towards the external receiver, no in-app reorder or content target.
        QVERIFY(pointer.moveInside(sink,destination));
        QJsonObject pre,active,hover;QVERIFY2(source.wait("preview",pre),qPrintable(source.error));record["clientPreviewBeforeExec"]=pre;
        QVERIFY2(source.wait("active",active),qPrintable(source.error));record["clientPreviewInExec"]=active;
        QVERIFY(pre["pixmapNull"].isBool() && active["pixmapNull"].isBool());
        QVERIFY(pointer.moveInside(sink,destination+QPoint(8,0)));QVERIFY2(sink.wait("hover",hover),qPrintable(sink.error));
        record["targetHover"]=hover;QCOMPARE(hover["offered"].toString(),QStringLiteral("text/plain"));QCOMPARE(hover["reads"].toInt(-1),0);
        QCOMPARE(hover["willing"].toBool(),!earlyNo);
        QJsonObject settled,drop;
        if(cancel){
            QVERIFY(source.command('c'));QVERIFY2(source.wait("settled",settled),qPrintable(source.error));
            QJsonObject left;QVERIFY2(sink.wait("leave",left),qPrintable(sink.error));QCOMPARE(left["reads"].toInt(-1),0);
            QVERIFY(pointer.release());
        }else{
            QVERIFY(pointer.release());
            if(!earlyNo){QVERIFY2(sink.wait("drop",drop),qPrintable(sink.error));record["targetDrop"]=drop;}
            QVERIFY2(source.wait("settled",settled),qPrintable(source.error));
        }
        record["sourceAfter"]=settled;
        QVERIFY(sink.command('s'));QJsonObject counts;QVERIFY2(sink.wait("summary",counts),qPrintable(sink.error));record["targetCounts"]=counts;
        QCOMPARE(counts["accepts"].toInt(-1),accepts?1:0);QCOMPARE(counts["reads"].toInt(-1),accepts?1:0);
        QCOMPARE(counts["drops"].toInt(-1),(cancel||earlyNo)?0:1);
        if(accepts){
            QVERIFY(drop["accepted"].toBool());QCOMPARE(drop["action"].toInt(),int(Qt::CopyAction));
            QCOMPARE(drop["mime"].toString(),QStringLiteral("text/plain"));const auto got=QByteArray::fromBase64(drop["bytes64"].toString().toLatin1());
            QCOMPARE(got,expected);QCOMPARE(drop["length"].toInteger(-1),qint64(expected.size()));QCOMPARE(drop["sha256"].toString(),digest(expected));
        } else {QVERIFY(!drop["accepted"].toBool());QVERIFY(!drop.contains("bytes64"));}
        QVERIFY(sink.finish());QVERIFY(source.finish());
        Peer restarted;restarted.start("/w5/source",{"--cold",id,guard},srcEnv);QJsonObject cold;
        QVERIFY2(restarted.wait("cold",cold),qPrintable(restarted.error));record["sourceCold"]=cold;QVERIFY(restarted.finish());
        for(const QString &key:{QStringLiteral("kept"),QStringLiteral("guardKept"),QStringLiteral("pinned"),QStringLiteral("count")}){
            QVERIFY(settled.contains(key)&&cold.contains(key));QCOMPARE(settled[key],cold[key]);}
        QVERIFY(settled["kept"].isBool() && settled["guardKept"].toBool());
        const bool kept=settled["kept"].toBool();QCOMPARE(settled["count"].toInt(),kept?2:1);
        if(kept)QCOMPARE(settled["pinned"].toBool(),pinned);
        const bool expectKept=pinned || !accepts;
        record["expectedKept"]=expectKept;record["retentionMatches"]=kept==expectKept;
        record["complete"]=true;QVERIFY(save(path,record));incomplete.dismiss();
        qInfo().noquote()<<scenario<<"pixmap null (source/pre-exec,native loop)"<<pre["pixmapNull"].toBool()<<active["pixmapNull"].toBool()
            <<"target: hover reads=0; drop reads="<<counts["reads"].toInt()<<"accepted="<<accepts<<"bytes="<<drop["length"].toInt()
            <<"real source finished classification="<<settled["finished"]<<"kept/live+cold="<<kept<<"guard=true; F035 expectation="<<(kept==expectKept?"matches":"MISMATCH");
    }
    void cleanupTestCase(){if(wm.state()!=QProcess::NotRunning){wm.terminate();if(!wm.waitForFinished(1000)){wm.kill();wm.waitForFinished(1000);}}}
};
int main(int argc,char **argv){if(!f135::isolated()||qgetenv("QT_QPA_PLATFORM")!="xcb")return 2;QGuiApplication app(argc,argv);OutgoingText t;return QTest::qExec(&t,argc,argv);}
#include "x11.moc"
