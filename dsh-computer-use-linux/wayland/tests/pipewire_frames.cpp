#include "../pipewire_capture.h"
#include <QEventLoop>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QScopeGuard>
#include <QTemporaryDir>
#include <QTest>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
using namespace gxde::platform::detail;
namespace {
QJsonArray graph(const QProcessEnvironment &environment) {
    QProcess dump; dump.setProcessEnvironment(environment);
    QEventLoop loop; QTimer timer; timer.setSingleShot(true);
    QObject::connect(&dump,&QProcess::finished,&loop,&QEventLoop::quit);
    QObject::connect(&timer,&QTimer::timeout,&loop,&QEventLoop::quit);
    dump.start(QStringLiteral("pw-dump"),{}); timer.start(1200); loop.exec();
    if (dump.state()!=QProcess::NotRunning) { dump.kill(); dump.waitForFinished(); return {}; }
    return QJsonDocument::fromJson(dump.readAllStandardOutput()).array();
}
}
class PipeWireFrames : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void privateColorBars() {
        QVERIFY(qgetenv("XDG_CURRENT_DESKTOP")=="GXDE-W5-TEST");
        QTemporaryDir dir; QVERIFY(dir.isValid());
        QProcessEnvironment env=QProcessEnvironment::systemEnvironment();
        env.insert("PIPEWIRE_RUNTIME_DIR",dir.path()); env.insert("XDG_RUNTIME_DIR",dir.path()); env.insert("PIPEWIRE_REMOTE","w5-private");
        QProcess daemon; daemon.setProcessEnvironment(env); daemon.start(QStringLiteral("pipewire"),{"-c",GXDE_PW_CONF});
        const auto cleanup=qScopeGuard([&]{daemon.terminate();if (!daemon.waitForFinished(1500)){daemon.kill();daemon.waitForFinished();}});
        const auto name=dir.filePath("w5-private").toLocal8Bit();
        QTRY_VERIFY_WITH_TIMEOUT(QFileInfo::exists(QString::fromLocal8Bit(name)),2000);
        uint node=0; quint64 serial=0; int output=-1;
        for (const auto &entry : graph(env)) {
            const auto row=entry.toObject(), props=row["info"].toObject()["props"].toObject();
            if (props["node.name"]=="w5-bars") { node=row["id"].toInt(); serial=props["object.serial"].toInteger(); }
            if (props["port.direction"]=="out") output=row["id"].toInt();
        }
        QVERIFY(node && serial && output>=0);
        sockaddr_un address{}; address.sun_family=AF_UNIX; QVERIFY(name.size()<qsizetype(sizeof address.sun_path));
        memcpy(address.sun_path,name.constData(),size_t(name.size()));
        const int socket=::socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0); QVERIFY(socket>=0);
        QDBusUnixFileDescriptor fd; fd.giveFileDescriptor(socket);
        QVERIFY(::connect(fd.fileDescriptor(),reinterpret_cast<sockaddr *>(&address),sizeof address)==0);
        PipeWireCapture stream; bool granted=true; const Permit permit=[&]{return granted;};
        const auto opened=stream.open(fd,node,serial,permit); QVERIFY2(bool(opened),qPrintable(opened.message));
        int input=-1;
        auto discover=[&]{for(const auto &entry:graph(env)){const auto row=entry.toObject();const auto props=row["info"].toObject()["props"].toObject();
            if(props["port.direction"]=="in"){input=row["id"].toInt();return true;}}return false;};
        QTRY_VERIFY_WITH_TIMEOUT(discover(),1800);
        // No system session manager. Link just these two synthetic ports, as the compositor would do.
        QProcess link;link.setProcessEnvironment(env);link.start(QStringLiteral("pw-link"),{QString::number(output),QString::number(input)});
        QImage image; const auto captured=stream.capture(image,permit);
        QVERIFY2(bool(captured),qPrintable(captured.message+"; "+QString::fromUtf8(link.readAllStandardError())));
        QVERIFY(image.width()>=8 && image.height()>=2);
        QSet<QRgb> bars;for(int x=0;x<image.width();x+=qMax(1,image.width()/64))bars.insert(image.pixel(x,image.height()/4));
        QVERIFY2(bars.size()>=4,"Negotiated buffer must contain distinct real color bars, not a black or uninitialized frame");
        granted=false;QVERIFY(!stream.capture(image,permit));QVERIFY(image.isNull());
        stream.close();if(link.state()!=QProcess::NotRunning)link.waitForFinished(1000);
    }
};
QTEST_GUILESS_MAIN(PipeWireFrames)
#include "pipewire_frames.moc"
