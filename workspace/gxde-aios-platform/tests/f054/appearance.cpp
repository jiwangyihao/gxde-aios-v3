#include "AppEnvironment.h"
#include "UiImports.h"
#include "surface_evidence.h"
#include <gxde_platform/theme.h>
#include <QApplication>
#include <QDBusArgument>
#include <QDBusConnectionInterface>
#include <QDBusContext>
#include <QDBusReply>
#include <QDBusVariant>
#include <QDeadlineTimer>
#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPalette>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QSGRendererInterface>
#include <QSignalSpy>
#include <QStyleHints>
#include <QTemporaryDir>
#include <QTest>
#include <cmath>
#include <cstdio>
#include <unistd.h>

using namespace gxde::platform;
namespace {
constexpr auto settingsName="org.freedesktop.portal.Desktop";
constexpr auto appearanceName="com.deepin.daemon.Appearance";
constexpr auto group="org.freedesktop.appearance";
const QColor lightCard("#26ad72"), darkCard("#f07733");

bool privateNs(const char *name, const char *path) {
    char buf[128]; const auto len=::readlink(path,buf,sizeof buf); const auto outer=qgetenv(name);
    return len>0 && len<ssize_t(sizeof buf) && !outer.isEmpty() && outer!=QByteArray(buf,len);
}
template<class F> bool until(F done,int ms=2200) {
    QDeadlineTimer limit(ms);
    while(!done()) { if(limit.hasExpired()) return false; QTest::qWait(8); }
    return true;
}
// A private, controlled system-setting input, not a real user's desktop preference.
class SchemeSource final : public QObject, protected QDBusContext {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface","org.freedesktop.portal.Settings")
public:
    uint scheme=2;
    void announce(bool dark){scheme=dark?1u:2u; Q_EMIT SettingChanged(group,"color-scheme",QDBusVariant(scheme));}
public Q_SLOTS:
    QDBusVariant ReadOne(const QString &ns,const QString &key) {
        if(ns==group && key=="color-scheme") return QDBusVariant(scheme);
        if(ns==group && key=="accent-color") {
            QDBusArgument rgb; rgb.beginStructure();rgb<<0.2<<0.4<<0.6;rgb.endStructure();
            return QDBusVariant(QVariant::fromValue(rgb));
        }
        sendErrorReply("org.freedesktop.portal.Error.NotFound","No such fixture setting");return {};
    }
Q_SIGNALS:
    void SettingChanged(const QString &ns,const QString &key,const QDBusVariant &value);
};
class BackgroundSource final : public QObject {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface","com.deepin.daemon.Appearance")
    Q_PROPERTY(QString Background READ background CONSTANT)
public:
    explicit BackgroundSource(QString uri):uri_(std::move(uri)){}
    QString background()const{return uri_;}
private:
    QString uri_;
};
struct Cards {
    QTemporaryDir base{QDir::homePath()+"/cards-XXXXXX"};
    QUrl wallpaper;
    bool make() {
        const QString pack=base.filePath("f054");
        if(!base.isValid() || !QDir().mkpath(pack))return false;
        QJsonObject assets;
        for(bool dark:{false,true}) {
            const QString variant=dark?"dark":"light", name=variant+".png";
            QImage image(32,32,QImage::Format_RGB32); image.fill(dark?darkCard:lightCard);
            if(!image.save(pack+'/'+name))return false;
            assets.insert(variant,QJsonObject{{"path",name},{"author","W5"},{"source","https://f054.invalid/owned"},
                {"license","CC0-1.0"},{"licenseUrl","https://creativecommons.org/publicdomain/zero/1.0/"},
                {"copyright","W5 test fixture"},{"changes","Generated solid swatch"}});
        }
        QFile out(pack+"/mascot.json");
        const auto bytes=QJsonDocument(QJsonObject{{"version",2},{"id","f054"},{"name","F054 card"},{"assets",assets}}).toJson(QJsonDocument::Compact);
        if(!out.open(QIODevice::WriteOnly) || out.write(bytes)!=bytes.size() || !out.flush())return false;
        QImage checker(32,32,QImage::Format_RGB32);
        for(int y=0;y<checker.height();++y)for(int x=0;x<checker.width();++x)
            checker.setPixelColor(x,y,((x/8+y/8)&1)?Qt::magenta:Qt::green);
        const QString path=base.filePath("checker.png");if(!checker.save(path))return false;
        wallpaper=QUrl::fromLocalFile(path);return true;
    }
};
QQuickItem *label(QQuickItem &parent,const QString &text) {
    for(auto *i:parent.findChildren<QQuickItem *>())
        if(i->isVisible() && i->property("text").toString()==text && i->width()>0 && i->height()>0)return i;
    return nullptr;
}
QColor center(const QImage &frame, QQuickWindow &window, QQuickItem &item) {
    if(frame.isNull() || !item.isVisible() || !window.width() || !window.height()) return {};
    const auto p=item.mapToScene(item.boundingRect().center());
    const QPoint at(qFloor(p.x()*frame.width()/window.width()),qFloor(p.y()*frame.height()/window.height()));
    return frame.rect().contains(at)?frame.pixelColor(at):QColor{};
}
bool same(const QColor &a,const QColor &b) {
    return a.isValid() && b.isValid() && qAbs(a.red()-b.red())<=2 && qAbs(a.green()-b.green())<=2 && qAbs(a.blue()-b.blue())<=2;
}
QString name(Qt::ColorScheme scheme){return scheme==Qt::ColorScheme::Dark?"dark":scheme==Qt::ColorScheme::Light?"light":"unknown";}
QPalette cardPalette(const QPalette &base,bool dark) {
    QPalette p=base;
    const QColor fill(dark?"#233145":"#ecf1f7"),text(dark?"#f2f5f9":"#152438");
    for(auto g:{QPalette::Active,QPalette::Inactive}) {
        for(auto r:{QPalette::Window,QPalette::Button})p.setColor(g,r,fill);
        for(auto r:{QPalette::Text,QPalette::WindowText,QPalette::ButtonText})p.setColor(g,r,text);
        p.setColor(g,QPalette::Base,QColor(dark?"#1b2736":"#fafcfd"));
        p.setColor(g,QPalette::AlternateBase,QColor(dark?"#304057":"#e0e7ed"));
        p.setColor(g,QPalette::PlaceholderText,QColor(dark?"#c3cdd9":"#4b5868"));
    }
    return p;
}
}

class AppearanceObservation final : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void realChatSurface(){
        const QByteArray mode=qgetenv("F054_MODE");
        QVERIFY(mode=="system" || mode=="host-light" || mode=="host-dark");
        const bool manual=mode!="system",requestDark=mode=="host-dark";
        // Start manual cases opposite the requested mode so an application override cannot
        // be mistaken for a coincident system notification.
        const bool initialDark=manual && !requestDark;
        Cards cards;QVERIFY(cards.make());
        SchemeSource settings;settings.scheme=initialDark?1:2;
        BackgroundSource background(cards.wallpaper.toString());
        auto bus=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"f054-private-settings");
        QVERIFY(bus.isConnected());
        for(const auto *s:{settingsName,appearanceName}) {
            const auto known=bus.interface()->isServiceRegistered(s);QVERIFY(known.isValid() && !known.value());
        }
        QVERIFY(bus.registerObject("/org/freedesktop/portal/desktop",&settings,QDBusConnection::ExportAllSlots|QDBusConnection::ExportAllSignals));
        QVERIFY(bus.registerObject("/com/deepin/daemon/Appearance",&background,QDBusConnection::ExportAllProperties));
        QVERIFY(bus.registerService(settingsName));QVERIFY(bus.registerService(appearanceName));
        const auto cleanup=qScopeGuard([&]{bus.unregisterService(settingsName);bus.unregisterService(appearanceName);
            QDBusConnection::disconnectFromBus("f054-private-settings");});

        auto native=createPlatformTheme();auto effects=createWindowEffects();auto host=createShellHost();AppEnvironment env(*host);
        // No DSH URL/login, remote.start(), tray or external asset service. Use the unmodified W4 scene and actual bridge.
        env.qml.setInitialProperties({{"appTransport",QVariant::fromValue(&env.transport)},{"appEngine",QVariant::fromValue(&env.chat)},
            {"appRemote",QVariant::fromValue(&env.remote)},{"appDesk",QVariant::fromValue(&env.desk)},
            {"appHistory",QVariant::fromValue(&env.history)},
            {"appPanelPreferences",QVariant::fromValue(&env.panelPreferences)},
            {"appPreferenceMigration",QVariant::fromValue(&env.preferenceMigration)},
            {"appPlatform",QVariant::fromValue(&env.platform)},{"appExtensions",QVariant::fromValue(&env.extensions)},{"appHost",QVariant::fromValue(host.get())}});
        env.extensions.setMascotDirectory(cards.base.path());env.extensions.selectMascot("f054");env.extensions.setMascotEnabled(true);
        QVERIFY2(!env.extensions.mascotSource().isEmpty(),qPrintable(env.extensions.mascotError()));
        env.qml.loadFromModule("Gxde.Desktop","Main");QVERIFY(!env.qml.rootObjects().isEmpty());
        auto *main=qobject_cast<QQuickWindow *>(env.qml.rootObjects().first());QVERIFY(main);
        auto *const originalSurface = main->handle();
        const auto originalFormat = main->requestedFormat();
        const auto material = effects->setBackdrop(*main,Backdrop::Blur); // probe request, not a W4 preference
        QCOMPARE(material.code,Code::Unsupported); QVERIFY(!material.message.isEmpty());
        QCOMPARE(main->handle(),originalSurface); QCOMPARE(main->requestedFormat(),originalFormat);
        QVERIFY(!main->isVisible());
        qInfo().noquote()<<"Pre-show Blur: Unsupported:"<<material.message<<"; native surface before/after="
            <<bool(originalSurface)<<bool(main->handle())<<"; caller format preserved. No QML surface modified.";
        env.activate("chat");QVERIFY(QTest::qWaitForWindowExposed(main));
        QCOMPARE(main->rendererInterface()->graphicsApi(),QSGRendererInterface::Software);
        auto *workspace=main->findChild<QQuickItem *>("chatWorkspace"),*nav=main->findChild<QQuickItem *>("chatNavigation");
        auto *marker=main->findChild<QQuickItem *>("mascot-image");QVERIFY(workspace && nav && marker);
        auto *sideText=label(*nav,"会话"),*bodyText=label(*workspace,"Chat / Code 工作区");QVERIFY(sideText && bodyText);
        QVERIFY(until([&]{return native->snapshot().wallpaper==cards.wallpaper && native->snapshot().accent==QColor::fromRgbF(0.2,0.4,0.6)
                    && native->snapshot().dark==initialDark && env.platform.dark()==initialDark;}));
        QSignalSpy nativeChanges(native.get(),&PlatformTheme::changed),bridgeChanges(&env.platform,&PlatformBridge::themeChanged);
        QSignalSpy hintChanges(QGuiApplication::styleHints(),&QStyleHints::colorSchemeChanged);
        const auto initialPalette=QApplication::palette();
        f054::Frame observed;QString error;
        auto record=[&](const QString &stage,bool expectedDark,QColor expectedBody=QColor{}) {
            if(!until([&]{return native->snapshot().dark==expectedDark && env.platform.dark()==expectedDark &&
                    env.extensions.darkTheme()==expectedDark && marker->isVisible() && marker->property("status").toInt()==1;})){
                error="System/bridge/bound card did not settle: "+env.extensions.mascotError();return false;
            }
            const auto expected=expectedDark?darkCard:lightCard;
            // QML images load asynchronously. Wait for real marked pixels, not just a changed URL.
            if(!until([&]{return same(center(main->grabWindow(),*main,*marker),expected);})){error="Expected synthetic card did not become visible";return false;}
            auto sample = [&]{ return f054::inspectFrame(*main,*nav,*workspace,*sideText,*bodyText,observed,error); };
            if (expectedBody.isValid()) {
                // A pending palette change must reach the mapped client, not merely a palette property.
                if (!until([&]{return sample() && same(observed.body.fill,expectedBody);})) {
                    error=stage+": native body did not reach "+expectedBody.name()+"; observed "+observed.body.fill.name()+"; "+error;
                    return false;
                }
            } else if (!sample()) return false;
            if(!same(center(observed.pixels,*main,*marker),expected)){error="Card not present in measured W4 frame";return false;}
            if(!observed.pixels.save("/evidence/"+stage+".png")){error="Could not save private-client evidence";return false;}
            qInfo().noquote()<<stage<<"system="<<(expectedDark?"dark":"light")<<"native/bridge="<<(native->snapshot().dark?"dark":"light")<<"/"<<(env.platform.dark()?"dark":"light")
                <<"Qt hint="<<name(QGuiApplication::styleHints()->colorScheme())<<"Qt window="<<QApplication::palette().color(QPalette::Window).name()
                <<"visible card="<<expected.name()<<"notifications(native/bridge/hint)="<<nativeChanges.count()<<bridgeChanges.count()<<hintChanges.count();
            for (const auto &pair:{qMakePair(QStringLiteral("sidebar"),observed.sidebar),qMakePair(QStringLiteral("body"),observed.body)}) {
                const auto &region=pair.second;
                qInfo().noquote()<<stage<<pair.first<<"fill="<<region.fill.name()<<"contrast="<<QString::number(region.contrast,'f',2)
                                 <<"inkPixels="<<region.inkPixels<<"cardDelta="<<region.cardDelta;
                if(!region.fill.isValid() || region.inkPixels<12 || region.contrast<4.5 || region.cardDelta!=0){
                    error=stage+": unreadable or nonopaque "+pair.first;return false;
                }
            }
            return true;
        };
        QVERIFY2(record("initial",initialDark),qPrintable(error));
        if(manual){
            const int priorNative = nativeChanges.count(), priorBridge = bridgeChanges.count();
            auto *hints=QGuiApplication::styleHints();
            hints->setColorScheme(requestDark?Qt::ColorScheme::Dark:Qt::ColorScheme::Light);
            // A platform may ignore this hint. An unchanged scene owes no frameSwapped signal.
            QCoreApplication::processEvents(QEventLoop::ExcludeUserInputEvents);
            QVERIFY2(record("qt-hint",initialDark),qPrintable(error));
            // Explicit Qt host palette, NOT a W4 settings action or an intercepted system notification.
            const auto chosen=cardPalette(initialPalette,requestDark);
            const auto expected=chosen.color(QPalette::Window);
            QApplication::setPalette(chosen);
            QCOMPARE(QApplication::palette().color(QPalette::Window),expected);
            QVERIFY2(record("application-palette",initialDark,expected),qPrintable(error));
            QCOMPARE(nativeChanges.count(),priorNative); QCOMPARE(bridgeChanges.count(),priorBridge);
        }
        const auto sidebarBefore=observed.sidebar.fill,bodyBefore=observed.body.fill;
        int n=nativeChanges.count(),b=bridgeChanges.count();
        settings.announce(!initialDark);
        QVERIFY2(record("system-changed",!initialDark),qPrintable(error));
        QVERIFY(nativeChanges.count()>n && bridgeChanges.count()>b);
        const auto movedWithSystem = [initialDark](QColor now,QColor before) {
            return initialDark ? now.lightnessF() > before.lightnessF() : now.lightnessF() < before.lightnessF();
        };
        const bool chatFollowed = movedWithSystem(observed.sidebar.fill,sidebarBefore) && movedWithSystem(observed.body.fill,bodyBefore);
        qInfo().noquote()<<"System notification changed visible sidebar/body fills:"
            <<(observed.sidebar.fill!=sidebarBefore)<<(observed.body.fill!=bodyBefore)<<"; mode"<<mode;
        if(manual){QCOMPARE(observed.sidebar.fill,sidebarBefore);QCOMPARE(observed.body.fill,bodyBefore);}
        n=nativeChanges.count();b=bridgeChanges.count();settings.announce(initialDark);
        QVERIFY2(record("system-returned",initialDark),qPrintable(error));
        QVERIFY(nativeChanges.count()>n && bridgeChanges.count()>b);
        QCOMPARE(observed.sidebar.fill,sidebarBefore);QCOMPARE(observed.body.fill,bodyBefore);
        QVERIFY(!env.transport.authenticated() && !env.chat.connected());
        if(qgetenv("F054_COMPARE_SYSTEM")=="1")
            QVERIFY2(chatFollowed,"W4 received the system change but its visible chat sidebar/content did not change shade with it");
    }
};
int main(int argc,char **argv) {
    if(qgetenv("XDG_CURRENT_DESKTOP")!="W5-F054" || qgetenv("DISPLAY")!=":97" || qgetenv("HOME")!="/tmp/f054-home" ||
       !privateNs("F054_PARENT_NET","/proc/self/ns/net") || !privateNs("F054_PARENT_PID","/proc/self/ns/pid"))return 2;
    QApplication app(argc,argv);app.setQuitOnLastWindowClosed(false);app.setOrganizationName("GXDE");app.setApplicationName("gxde-aios-desktop");
    QQuickStyle::setStyle("Fusion");AppearanceObservation test;return QTest::qExec(&test,argc,argv);
}
#include "appearance.moc"
