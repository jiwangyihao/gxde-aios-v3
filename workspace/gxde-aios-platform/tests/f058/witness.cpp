#include <gxde_platform/portal.h>
#include <QAbstractNativeEventFilter>
#include <QApplication>
#include <QClipboard>
#include <QDBusConnectionInterface>
#include <QDBusContext>
#include <QDBusMessage>
#include <QDBusReply>
#include <QDrag>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMimeData>
#include <QMouseEvent>
#include <QPushButton>
#include <QScreen>
#include <QStyleHints>
#include <QTimer>
#include <QDateTime>
#include <xcb/xcb.h>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include <sys/stat.h>

using namespace gxde::platform;
namespace {
void writeEvent(QJsonObject event) {
    static QFile log("/evidence/native.jsonl");
    if (!log.isOpen() && !log.open(QIODevice::WriteOnly|QIODevice::NewOnly)) std::exit(3);
    event["atMs"]=QDateTime::currentMSecsSinceEpoch();
    const auto data=QJsonDocument(event).toJson(QJsonDocument::Compact)+'\n';
    if (log.write(data)!=data.size() || !log.flush()) std::exit(3);
}
bool privateNs(const char *env,const char *path) {
    char b[96]; const auto n=readlink(path,b,sizeof b);const auto parent=qgetenv(env);
    return n>0 && n<ssize_t(sizeof b) && !parent.isEmpty() && parent!=QByteArray(b,n);
}
class Notifications final : public QObject, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface","org.freedesktop.Notifications")
    uint seq=0;
    QLabel notice;
public:
    Notifications() {
        notice.setWindowFlags(Qt::ToolTip|Qt::WindowTransparentForInput|Qt::WindowDoesNotAcceptFocus|Qt::BypassWindowManagerHint);
        notice.setAttribute(Qt::WA_ShowWithoutActivating);notice.setTextFormat(Qt::PlainText);notice.setWordWrap(true);notice.resize(490,100);notice.move(8,1030);
    }
public Q_SLOTS:
    QStringList GetCapabilities() { return {"body"}; }
    QString GetServerInformation(QString &vendor,QString &version,QString &spec) {vendor="W5 local";version="1";spec="1.2";return "F058 private notification display";}
    uint Notify(const QString &app,uint replace,const QString &,const QString &title,const QString &body,const QStringList &,const QVariantMap &,int timeout) {
        const auto pid=connection().interface()->servicePid(message().service());const uint id=replace?replace:++seq;
        notice.setText(title+'\n'+body);notice.show();notice.raise();
        writeEvent({{"e","notification"},{"senderPid",pid.isValid()?int(pid.value()):-1},{"app",app},{"title",title},{"body",body},{"id",int(id)},{"visible",notice.isVisible()}});
        if(timeout!=0) QTimer::singleShot(timeout<0?5000:timeout,&notice,&QLabel::hide);
        return id;
    }
    void CloseNotification(uint) {notice.hide();}
};
class Pad final : public QPushButton, public QAbstractNativeEventFilter {
    QByteArray text;QPoint origin;bool active=false;int seq=0;xcb_connection_t *c; xcb_atom_t status; xcb_window_t root;
    xcb_atom_t atom(const char *n) const {
        auto *r=xcb_intern_atom_reply(c,xcb_intern_atom(c,0,quint16(std::strlen(n)),n),nullptr);
        const xcb_atom_t a=r?r->atom:xcb_atom_t(XCB_ATOM_NONE);std::free(r);return a;
    }
public:
    explicit Pad(QByteArray value):QPushButton("F058 owned drag source"),text(std::move(value)) {
        c=qGuiApp->nativeInterface<QNativeInterface::QX11Application>()->connection();root=xcb_setup_roots_iterator(xcb_get_setup(c)).data->root;status=atom("XdndStatus");
        setWindowTitle("F058 owned drag source");setAccessibleName("F058 owned drag source");resize(210,90);move(1520,100);show();qApp->installNativeEventFilter(this);
    }
    ~Pad() override {qApp->removeNativeEventFilter(this);}
    bool nativeEventFilter(const QByteArray &type,void *event,qintptr *) override {
        auto *ev=static_cast<xcb_generic_event_t *>(event);
        if(!active || type!="xcb_generic_event_t" || (ev->response_type&127)!=XCB_CLIENT_MESSAGE) return false;
        auto *m=reinterpret_cast<xcb_client_message_event_t *>(ev);if(m->type!=status || m->format!=32)return false;
        auto *p=xcb_query_pointer_reply(c,xcb_query_pointer(c,root),nullptr);if(!p)return false;
        writeEvent({{"e","xdnd-status"},{"gesture",seq},{"fromTarget",qint64(m->data.data32[0])},{"position",QJsonArray{p->root_x,p->root_y}},{"willing",bool(m->data.data32[1]&1)}});
        std::free(p);return false;
    }
protected:
    void mousePressEvent(QMouseEvent *e) override {origin=e->position().toPoint();QPushButton::mousePressEvent(e);}
    void mouseMoveEvent(QMouseEvent *e) override {
        if(active || !(e->buttons()&Qt::LeftButton) || (e->position().toPoint()-origin).manhattanLength()<qApp->styleHints()->startDragDistance()){QPushButton::mouseMoveEvent(e);return;}
        auto *drag=new QDrag(this);auto *mime=new QMimeData;mime->setData("text/plain",text);drag->setMimeData(mime);
        active=true;++seq;writeEvent({{"e","gesture-start"},{"gesture",seq}});
        const auto outcome=drag->exec(Qt::CopyAction,Qt::CopyAction);active=false;setDown(false);
        writeEvent({{"e","gesture-finished"},{"gesture",seq},{"sourceActionDiagnosticOnly",int(outcome)}});
    }
};
int capturePortal(char **argv) {
    // Refuse anything except a bounded crop of the verified private production Portal client.
    const auto arg=[argv](int i){return QByteArray(argv[i]);};
    const auto pid=arg(2).toLongLong(), xid=arg(3).toLongLong();const auto key=arg(8);
    const QRect onScreen(arg(4).toInt(),arg(5).toInt(),arg(6).toInt(),arg(7).toInt());
    if(pid<=1 || xid<=0 || !onScreen.isValid() || onScreen.width()>1250 || onScreen.height()>255 || (key!="grid-1" && key!="grid-2"))return 69;
    struct stat live{},expected{};const auto proc="/proc/"+QByteArray::number(pid)+"/exe";
    if(::stat(proc.constData(),&live) || ::stat("/w5/desktop",&expected) || live.st_dev!=expected.st_dev || live.st_ino!=expected.st_ino)return 70;
    auto *c=qGuiApp->nativeInterface<QNativeInterface::QX11Application>()->connection();
    auto property=[&](const char *key,xcb_atom_t type){
        auto *a=xcb_intern_atom_reply(c,xcb_intern_atom(c,1,quint16(std::strlen(key)),key),nullptr);
        if(!a)return QByteArray{};const auto atom=a->atom;std::free(a);if(!atom)return QByteArray{};
        auto *r=xcb_get_property_reply(c,xcb_get_property(c,0,xid,atom,type,0,256),nullptr);if(!r)return QByteArray{};
        const auto bytes=QByteArray(static_cast<const char *>(xcb_get_property_value(r)),xcb_get_property_value_length(r));std::free(r);return bytes;
    };
    quint32 owner=0;const auto bytes=property("_NET_WM_PID",XCB_ATOM_CARDINAL);if(bytes.size()!=sizeof owner)return 71;
    std::memcpy(&owner,bytes.constData(),sizeof owner);if(owner!=pid)return 71;
    // The caller revalidates this exact XID by ICCCM title and PID. _NET_WM_NAME
    // is a separate, optional decorated title. Never substitute a different drawable.
    auto *g=xcb_get_geometry_reply(c,xcb_get_geometry(c,xid),nullptr);if(!g)return 73;
    const QRect bounds(0,0,g->width,g->height);const auto root=g->root;const int depth=g->depth;std::free(g);
    auto *at=xcb_translate_coordinates_reply(c,xcb_translate_coordinates(c,xid,root,0,0),nullptr);
    if(!at)return 73;const auto crop=onScreen.translated(-at->dst_x,-at->dst_y).intersected(bounds);std::free(at);
    if(crop.isEmpty() || (depth!=24 && depth!=32) || xcb_get_setup(c)->image_byte_order!=XCB_IMAGE_ORDER_LSB_FIRST)return 73;
    // Read only the verified Portal drawable, never a screenshot of the X root.
    auto *image=xcb_get_image_reply(c,xcb_get_image(c,XCB_IMAGE_FORMAT_Z_PIXMAP,xid,crop.x(),crop.y(),crop.width(),crop.height(),~0U),nullptr);
    if(!image)return 74;const int n=xcb_get_image_data_length(image);
    const bool valid=image->depth==depth && n==crop.width()*crop.height()*4;
    const bool saved=valid && QImage(xcb_get_image_data(image),crop.width(),crop.height(),crop.width()*4,QImage::Format_RGB32)
        .save(QStringLiteral("/evidence/")+QString::fromLatin1(key)+".png");
    std::free(image);return saved ? 0 : 74;
}
}
int main(int argc,char **argv) {
    const bool capture=argc==9 && QByteArray(argv[1])=="--crop";
    if((argc!=2 && !capture) || !privateNs("F058_OUTER_PID","/proc/self/ns/pid") || !privateNs("F058_OUTER_NET","/proc/self/ns/net") ||
       qgetenv("DISPLAY")!=":94" || qgetenv("QT_QPA_PLATFORM")!="xcb" || qgetenv("XDG_CURRENT_DESKTOP")!="W5-F058" || qgetenv("HOME")!="/tmp/f058-home" || !qEnvironmentVariableIsEmpty("WAYLAND_DISPLAY")) return 64;
    QApplication app(argc,argv);if(capture)return capturePortal(argv);
    if(argc==2 && QByteArray(argv[1])=="--read-owned-copy") {
        // Only the disposable, namespace-attested X display is accessible here.
        const auto bytes=QApplication::clipboard()->text().toUtf8();QFile out;
        return bytes.size()<=1024 && out.open(stdout,QIODevice::WriteOnly) && out.write(bytes)==bytes.size() && out.flush() ? 0 : 75;
    }
    QFile sample(QString::fromLocal8Bit(argv[1]));if(!sample.open(QIODevice::ReadOnly)||sample.size()<=0||sample.size()>512)return 65;
    auto bus=QDBusConnection::sessionBus();Notifications notifications;
    if(!bus.registerObject("/org/freedesktop/Notifications",&notifications,QDBusConnection::ExportAllSlots) || !bus.registerService("org.freedesktop.Notifications"))return 66;
    Pad pad(sample.readAll());auto tasks=createTaskWindows();QList<TaskWindow> list;const auto task=tasks->list(list);
    auto watcher=createDragWatcher();const auto drag=watcher->start();watcher->stop();
    const auto owner=bus.interface()->isServiceRegistered("org.gxde.Portal");const auto activatable=bus.interface()->activatableServiceNames();
    const bool absent=owner.isValid() && !owner.value() && activatable.isValid() && !activatable.value().contains("org.gxde.Portal");
    writeEvent({{"e","backend"},{"qpa",app.platformName()},{"gxdeServiceAbsent",absent},{"waylandDisplayAbsent",qEnvironmentVariableIsEmpty("WAYLAND_DISPLAY") && qEnvironmentVariableIsEmpty("WAYLAND_SOCKET")},
        {"taskUnsupported",task.code==Code::Unsupported},{"taskReason",task.message},{"rows",qsizetype(list.size())},{"dragMonitorAvailable",bool(drag)},{"dragMonitorReason",drag.message},
        {"sourceXid",qint64(pad.winId())},{"pid",qint64(getpid())}});
    // XFixes can observe native drags, but cannot enumerate/activate windows in lieu of a WM.
    if(!absent || task.code!=Code::Unsupported) return 67;
    return app.exec();
}
#include "witness.moc"
