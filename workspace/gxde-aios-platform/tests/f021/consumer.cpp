#include <gxde_platform/notifications.h>
#include <QGuiApplication>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSocketNotifier>
#include <QThread>
#include <cstdio>
#include <cstdlib>
#include <unistd.h>

using namespace gxde::platform;
namespace {
bool isolated(const char *env,const char *file) {
    char b[96]; const auto n=::readlink(file,b,sizeof b);const auto outer=qgetenv(env);
    return n>0 && n<ssize_t(sizeof b) && !outer.isEmpty() && outer!=QByteArray(b,n);
}
void report(const QJsonObject &o) {
    const auto bytes=QJsonDocument(o).toJson(QJsonDocument::Compact)+'\n';
    if (std::fwrite(bytes.constData(),1,size_t(bytes.size()),stdout)!=size_t(bytes.size()) || std::fflush(stdout)) std::exit(3);
}
const char *statusName(Code c) {
    switch(c) {
    case Code::Ok:return "Ok"; case Code::Unsupported:return "Unsupported"; case Code::NotFound:return "NotFound";
    case Code::Denied:return "Denied"; case Code::Invalid:return "Invalid"; case Code::Failed:return "Failed";
    default:return "unexpected";
    }
}
}
int main(int argc,char **argv) {
    if(argc!=1 || !isolated("F021_OUTER_NET","/proc/self/ns/net") || !isolated("F021_OUTER_PID","/proc/self/ns/pid") ||
       qgetenv("DISPLAY")!=":95" || qgetenv("HOME")!="/tmp/f021-home" || qgetenv("QT_QPA_PLATFORM")!="xcb" ||
       qgetenv("XDG_CURRENT_DESKTOP")!="W5-F021" || !qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:"))return 64;
    QGuiApplication app(argc,argv);
    auto provider=createNotifications();if(!provider)return 2;
    int count=0;
    QObject::connect(provider.get(),&INotifications::activated,&app,[&](const QString &key){
        ++count;report({{"e","activated"},{"key",key},{"guiThread",QThread::currentThread()==app.thread()},{"count",count}});
    });
    QObject::connect(provider.get(),&INotifications::closed,&app,[&](const QString &key){
        report({{"e","closed"},{"key",key},{"guiThread",QThread::currentThread()==app.thread()}});
    });
    QObject::connect(provider.get(),&INotifications::republishRequested,&app,[&](const QString &key){
        report({{"e","republishRequested"},{"key",key},{"guiThread",QThread::currentThread()==app.thread()}});
    });
    QByteArray pending;QSocketNotifier input(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&input,&QSocketNotifier::activated,&app,[&]{
        char buf[512];const auto n=::read(STDIN_FILENO,buf,sizeof buf);
        if(n<=0){input.setEnabled(false);app.quit();return;}
        pending.append(buf,n);
        while(pending.contains('\n')) {
            const auto pos=pending.indexOf('\n');const auto cmd=QJsonDocument::fromJson(pending.first(pos)).object();pending.remove(0,pos+1);
            if(cmd["op"]=="publish" && provider){
                const auto s=provider->publish(cmd["key"].toString(),QStringLiteral("GXDE AIOS"),QStringLiteral("A request is waiting."));
                report({{"e","publish"},{"status",statusName(s.code)}});
            } else if(cmd["op"]=="forget" && provider) {
                provider->forget(cmd["key"].toString());report({{"e","forgotten"}});
            } else if(cmd["op"]=="destroy") {provider.reset();report({{"e","destroyed"},{"activations",count}});}
            else if(cmd["op"]=="count") report({{"e","count"},{"activations",count}});
            else {app.exit(3);return;}
        }
    });
    report({{"e","ready"}});return app.exec();
}
