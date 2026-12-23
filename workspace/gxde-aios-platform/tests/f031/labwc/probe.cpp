#include "desk/DeskStore.h"
#include "extensions/ExtensionHost.h"
#include "platform/PlatformBridge.h"
#include <QApplication>
#include <QDragEnterEvent>
#include <QDragLeaveEvent>
#include <QDragMoveEvent>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJSValue>
#include <QLineEdit>
#include <QMimeData>
#include <QQmlApplicationEngine>
#include <QQuickItem>
#include <QQuickItemGrabResult>
#include <QQuickWindow>
#include <QSignalSpy>
#include <QSocketNotifier>
#include <QTest>
#include <QtQml/qqmlextensionplugin.h>
#include <cstdio>
#include <unistd.h>

Q_IMPORT_QML_PLUGIN(GxdeNativePlugin)
Q_IMPORT_QML_PLUGIN(GxdeDesktopPlugin)

namespace {
bool isolated() {
    const auto different = [](const char *key,const char *path) {
        char link[96]; auto n=readlink(path,link,sizeof(link)); auto host=qgetenv(key);
        return n>0 && n<ssize_t(sizeof link) && !host.isEmpty() && QByteArrayView(link,n)!=host;
    };
    return qgetenv("HOME")=="/tmp/f031-home" && qgetenv("XDG_RUNTIME_DIR")=="/run/f031" &&
        qgetenv("WAYLAND_DISPLAY")=="wayland-0" && qgetenv("QT_QPA_PLATFORM")=="wayland" && qgetenv("DISPLAY").isEmpty() &&
        qgetenv("XDG_CURRENT_DESKTOP")=="W5-F031" && qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:") &&
        different("F031_OUTER_PID","/proc/self/ns/pid") && different("F031_OUTER_NET","/proc/self/ns/net");
}
void emitRow(QJsonObject row) {
    row["pid"]=qint64(getpid()); const auto bytes=QJsonDocument(row).toJson(QJsonDocument::Compact)+'\n';
    std::fwrite(bytes.constData(),1,size_t(bytes.size()),stdout); std::fflush(stdout);
}
int editor(QApplication &app,const QByteArray &role) {
    const auto id=QStringLiteral("org.gxde.F031.")+QString::fromLatin1(role);
    app.setDesktopFileName(id); app.setApplicationDisplayName(QStringLiteral("F031"));
    QLineEdit field;field.setWindowTitle(role=="G" ? QStringLiteral("F031 preserved document") : QStringLiteral("F031 twin document"));
    field.resize(280,85);field.show();field.setFocus();
    const auto snapshot=[&](const char *event) {
        emitRow({{"e",event},{"role",QString::fromLatin1(role)},{"appId",id},{"title",field.windowTitle()},
            {"text",field.text()},{"fieldFocus",field.hasFocus()},{"windowFocus",app.focusWindow()==field.windowHandle()},
            {"active",field.isActiveWindow()},{"qpa",app.platformName()}});
    };
    QObject::connect(&field,&QLineEdit::textEdited,&field,[&]{snapshot("typed");});
    QSocketNotifier commands(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&commands,&QSocketNotifier::activated,&app,[&]{char c;
        if(read(STDIN_FILENO,&c,1)!=1 || c=='q'){commands.setEnabled(false);app.quit();}
        else if(c=='s')snapshot("editor");else app.exit(64);
    });
    snapshot("ready");return app.exec();
}
QQuickItem *findItem(QQuickItem *root,const QString &name) {
    if(!root)return nullptr;
    if(root->objectName()==name)return root;
    for(auto *child:root->childItems())if(auto *item=findItem(child,name))return item;
    return nullptr;
}
bool usable(QQuickItem *item) {return item && item->isVisible() && item->isEnabled() && item->width()>0 && item->height()>0;}
QPoint center(QQuickItem *item){return item->mapToScene(item->boundingRect().center()).toPoint();}
class OpaqueOffer final:public QMimeData {
public:
    mutable int requests=0;
    QStringList formats() const override {return {QStringLiteral("application/x-f031-navigation-only")};}
    bool hasFormat(const QString &kind) const override {return kind==QLatin1String("application/x-f031-navigation-only");}
protected:
    QVariant retrieveData(const QString &,QMetaType) const override {++requests;return {};}
};
int grid(QApplication &app) {
    app.setDesktopFileName(QStringLiteral("org.gxde.F031.Portal"));
    DeskStore store;ExtensionHost extensions;PlatformBridge platform;
    QQmlApplicationEngine qml;
    qml.setInitialProperties({{"store",QVariant::fromValue(&store)},{"extensions",QVariant::fromValue(&extensions)},
                              {"platform",QVariant::fromValue(&platform)},{"preferredManualSize",QSize(900,680)}});
    qml.loadFromModule("Gxde.Desktop","PortalWindow");
    auto *window=qobject_cast<QQuickWindow*>(qml.rootObjects().value(0));
    if(!window || window->objectName()!=QLatin1String("portalWindow") || !store.items().isEmpty())return 2;
    QVariant returned;
    const bool invoked=QMetaObject::invokeMethod(window,"present",Q_RETURN_ARG(QVariant,returned),Q_ARG(QVariant,QVariant(true)));
    const auto item=[&](const QString &name){return findItem(window->contentItem(),name);};
    const bool exposed=invoked && returned.toBool() && QTest::qWaitFor([&]{return window->isExposed() && usable(item("deskGridEntry"));},2200);
    emitRow({{"e","ready"},{"qpa",app.platformName()},{"presented",exposed},{"automatic",window->property("automaticOpening").toBool()},
        {"available",platform.available()},{"requiresDrag",platform.gridRequiresDrag()},{"status",platform.status()},
        {"gridActive",platform.gridActive()},{"staging",store.items().size()}});
    if(!exposed || !platform.available() || !platform.gridRequiresDrag())return 3;
    auto *control=item("deskWindowGrid");if(!control)return 3;
    QSignalSpy activated(control,SIGNAL(activated(QString))),failure(control,SIGNAL(activationFailed()));
    OpaqueOffer offer; bool entered=false; QString target,session; QVariantList snapshot;
    QSocketNotifier commands(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&commands,&QSocketNotifier::activated,&app,[&]{
        commands.setEnabled(false);char cmd;
        if(read(STDIN_FILENO,&cmd,1)!=1 || cmd=='q'){app.quit();return;}
        if(cmd=='g' && !entered){
            auto *gate=item("deskGridEntry");if(!usable(gate)){app.exit(4);return;}
            // Same input boundary as the frozen frontend's grid test. The production DropArea, not this probe, admits the grid.
            QDragEnterEvent enter(center(gate),Qt::CopyAction, &offer,Qt::LeftButton,Qt::NoModifier);
            QApplication::sendEvent(window,&enter);entered=enter.isAccepted();
            QTest::qWaitFor([&]{return platform.gridActive() && !platform.gridBusy() && !platform.windows().isEmpty();},1600);
            snapshot=platform.windows();
            for(const auto &v:snapshot){auto r=v.toMap();if(r.value("appId").toString()==QLatin1String("org.gxde.F031.B")){
                    target=r.value("id").toString();session=r.value("sessionKey").toString();}}
            auto tile=[&]{return item(QStringLiteral("deskGridTile_")+target);};
            const bool laidOut=!target.isEmpty() && QTest::qWaitFor([&]{
                auto *candidate=tile();
                if(!usable(candidate) || !usable(item("deskGridCancel")))return false;
                const auto point=center(candidate);
                return control->contains(control->mapFromScene(point)) && window->contentItem()->contains(point);
            },1200);
            QVariantMap tileRow;
            if(laidOut){auto v=tile()->property("windowInfo");tileRow=(v.metaType()==QMetaType::fromType<QJSValue>())?v.value<QJSValue>().toVariant().toMap():v.toMap();}
            bool captured=false;
            if(laidOut){auto image=control->grabToImage();if(image && QTest::qWaitFor([&]{return !image->image().isNull();},750))captured=image->image().save("/evidence/grid.png");}
            emitRow({{"e","held"},{"enterAccepted",entered},{"gridActive",platform.gridActive()},{"busy",platform.gridBusy()},
                {"status",platform.gridStatus()},{"rows",QJsonArray::fromVariantList(snapshot)},{"tile",QJsonObject::fromVariantMap(tileRow)},
                {"selectedCandidate",target},{"sessionKey",session},{"laidOut",laidOut},{"gridCaptured",captured},{"contentRequests",offer.requests}});
        }else if((cmd=='s'||cmd=='c') && entered && platform.gridActive() && !platform.gridBusy()){
            bool inputAccepted=false;
            if(cmd=='s'){
                auto *tile=item(QStringLiteral("deskGridTile_")+target);
                if(!usable(tile)){app.exit(5);return;}
                QDragMoveEvent move(center(tile),Qt::CopyAction,&offer,Qt::LeftButton,Qt::NoModifier);
                QApplication::sendEvent(window,&move);inputAccepted=move.isAccepted(); // real QML dwell timer chooses the row
            }else{
                auto *cancel=item("deskGridCancel");if(!usable(cancel)){app.exit(5);return;}
                QSignalSpy clicked(cancel,SIGNAL(clicked()));QTest::mouseClick(window,Qt::LeftButton,Qt::NoModifier,center(cancel));
                inputAccepted=clicked.count()==1;
            }
            QTest::qWaitFor([&]{return !platform.gridActive() && !platform.gridBusy();},2400);
            QString resultingId=activated.isEmpty()?QString{}:activated.first().value(0).toString();
            emitRow({{"e","terminal"},{"action",cmd=='s'?"select":"cancel"},{"inputAccepted",inputAccepted},
                {"active",platform.gridActive()},{"busy",platform.gridBusy()},{"rowsRemaining",platform.windows().size()},
                {"activationCount",activated.count()},{"activatedId",resultingId},{"failureCount",failure.count()},
                {"status",platform.gridStatus()},{"panelVisible",window->isVisible()},{"staging",store.items().size()},{"contentRequests",offer.requests}});
        }else {app.exit(64);return;}
        commands.setEnabled(true);
    });
    return app.exec();
}
}
int main(int argc,char **argv) {
    if(!isolated() || argc!=2)return 64;
    const QByteArray role(argv[1]);QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);
    if(role=="A" || role=="B" || role=="G")return editor(app,role);
    return role=="grid" ? grid(app) : 64;
}
