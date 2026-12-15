#include "../../local_consent.h"
#include <gxde_platform/computer_use.h>
#include <QApplication>
#include <QDBusConnectionInterface>
#include <QDBusMessage>
#include <QDBusReply>
#include <QDialog>
#include <QLabel>
#include <QMessageBox>
#include <QPointer>
#include <QProcess>
#include <QPushButton>
#include <QScopeGuard>
#include <QSocketNotifier>
#include <QTest>
#include <QTimer>
#include <QVBoxLayout>
#include <algorithm>
#include <cstdio>
#include <sys/stat.h>
#include <unistd.h>

using namespace gxde::platform;
namespace {
const QString title = QStringLiteral("W5 observation window"), sibling = QStringLiteral("W5 sibling window");
const QString before = QStringLiteral("Batch waiting"), after = QStringLiteral("Batch ready");
const QString buttonName = QStringLiteral("Review batch"), outside = QStringLiteral("Sibling-only marker");

bool privateNamespace(const char *env, const char *link) {
    char value[128]; const auto n = ::readlink(link, value, sizeof value);
    const auto initial = qgetenv(env);
    return n > 0 && !initial.isEmpty() && initial != QByteArray(value,n);
}
int runFixture(QApplication &app) {
    app.setQuitOnLastWindowClosed(false);
    QPointer<QDialog> window = new QDialog;
    window->setWindowTitle(title); window->setAttribute(Qt::WA_DeleteOnClose);
    auto *layout = new QVBoxLayout(window);
    int clicks = 0, siblingClicks = 0;
    auto *label = new QLabel(before); layout->addWidget(label);
    auto *button = new QPushButton(buttonName); layout->addWidget(button);
    QObject::connect(button, &QPushButton::clicked, &app, [&]{ ++clicks; });
    QDialog other; other.setWindowTitle(sibling); QVBoxLayout otherLayout(&other); otherLayout.addWidget(new QLabel(outside));
    auto *siblingButton = new QPushButton(buttonName); otherLayout.addWidget(siblingButton);
    QObject::connect(siblingButton, &QPushButton::clicked, &app, [&]{ ++siblingClicks; });
    // Xvfb has no window manager; keep the capture target clear of its sibling and the centered stop button.
    if (QGuiApplication::platformName() == QLatin1String("xcb")) {
        window->move(40, 40);
        other.move(480, 40);
    }
    window->show(); other.show();
    const auto say = [](const char *line){std::puts(line); std::fflush(stdout);};
    QObject::connect(window,&QObject::destroyed,&app,[say]{say("closed");});
    // This pipe reads application receipts; only a real button activation increments a counter.
    QSocketNotifier lifecycle(STDIN_FILENO,QSocketNotifier::Read);
    QObject::connect(&lifecycle,&QSocketNotifier::activated,&app,[&]{
        char cmd;
        if (::read(STDIN_FILENO,&cmd,1)!=1) { app.quit(); return; }
        if (cmd=='u' && window) { QTimer::singleShot(0,label,[=]{label->setText(after); say("updated");}); }
        else if (cmd=='c' && window) window->close();
        else if (cmd=='r') { std::printf("%d %d\n",clicks,siblingClicks); std::fflush(stdout); }
        else app.exit(2);
    });
    say("ready"); return app.exec();
}

bool isDistributionOwner(const QDBusConnection &bus, const QString &name, const char *path) {
    const QDBusReply<uint> pid = bus.interface()->servicePid(name);
    if (!pid.isValid() || !pid.value()) return false;
    struct stat running{}, staged{};
    const auto exe=QStringLiteral("/proc/%1/exe").arg(pid.value()).toLocal8Bit();
    return ::stat(exe.constData(),&running)==0 && ::stat(path,&staged)==0 &&
           running.st_dev==staged.st_dev && running.st_ino==staged.st_ino;
}
// A click() on the actual Yes/No QPushButton resolves the production modal. No fake grant,
// OS input event, D-Bus action, or write to a lease is used. This is not human approval.
Status answer(IComputerUseBackend &backend, const QString &id, QMessageBox::StandardButton choice, QString &lease) {
    bool resolved=false; QTimer driver;
    QObject::connect(&driver,&QTimer::timeout,&driver,[&]{
        auto *box=qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
        if (!box) return;
        driver.stop();
        if (box->windowTitle()!=QStringLiteral("GXDE · Local desktop permission") || box->defaultButton()!=box->button(QMessageBox::No) ||
            box->textFormat()!=Qt::PlainText || !box->text().contains("Allow read-only access") ||
            !box->text().contains("\nWindow: "+title+"\nRoute: atspi\n") || !box->button(choice)) {box->reject();return;}
        resolved=true; box->button(choice)->click();
    });
    driver.start(10);
    const auto status=backend.acquire(id,LeaseLevel::Observe,30000,lease);
    return resolved ? status : Status{Code::Failed,"Expected target-specific production observe prompt was not resolved: "+status.message};
}

QString lines(const QList<AccessibleNode> &nodes) {
    QStringList result; for(const auto &n:nodes) result.append(n.role+":"+n.name); return result.join(" | ");
}
bool publicNode(const QList<AccessibleNode> &nodes,const QString &name,const QStringList &roles) {
    return std::any_of(nodes.cbegin(),nodes.cend(),[&](const auto &n){return n.name==name && roles.contains(n.role);});
}
bool acknowledged(QProcess &p,const QByteArray &line) {
    return (p.canReadLine() || p.waitForReadyRead(2500)) && p.readLine().trimmed()==line;
}
}
class Observation : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void realWindowLease() {
        auto session=QDBusConnection::sessionBus(); QVERIFY(session.isConnected());
        auto get=QDBusMessage::createMethodCall("org.a11y.Bus","/org/a11y/bus","org.a11y.Bus","GetAddress");
        const QDBusReply<QString> addr=session.call(get,QDBus::Block,3000);
        QVERIFY2(addr.isValid() && addr.value().startsWith("unix:"), qPrintable(addr.error().message()));
        QVERIFY(isDistributionOwner(session,"org.a11y.Bus","/usr/libexec/at-spi-bus-launcher"));
        auto ax=QDBusConnection::connectToBus(addr.value(),"w5-observation-provenance"); QVERIFY(ax.isConnected());
        const QDBusReply<uint> registryRole=ax.call(QDBusMessage::createMethodCall("org.a11y.atspi.Registry","/org/a11y/atspi/accessible/root","org.a11y.atspi.Accessible","GetRole"),QDBus::Block,3000);
        QVERIFY2(registryRole.isValid(),qPrintable(registryRole.error().message()));
        QVERIFY(isDistributionOwner(ax,"org.a11y.atspi.Registry","/usr/libexec/at-spi2-registryd"));
        qInfo("Actual org.a11y.Bus and Registry owners match the staged distribution binaries (device/inode)");
        QProcess app; app.setProcessChannelMode(QProcess::ForwardedErrorChannel);
        app.start(QCoreApplication::applicationFilePath(),{"--fixture"});
        auto cleanup = qScopeGuard([&]{
            if (app.state() == QProcess::NotRunning) return;
            app.closeWriteChannel();
            if (!app.waitForFinished(1500)) { app.kill(); app.waitForFinished(1500); }
        });
        QVERIFY(acknowledged(app,"ready"));
        auto stop=createEmergencyStop(); auto backend=createComputerUseBackend(stop,{local::grant,{}});
        QList<AccessibleNode> nodes; QString lease;
        auto refused=backend->inspect({},nodes); QCOMPARE(refused.code,Code::Denied); QVERIFY(nodes.isEmpty());
        QList<ComputerWindow> windows;
        QString id, inventory;
        auto bothListed = [&]{
            const auto status = backend->list(windows);
            if (!status) { inventory = status.message; return false; }
            QStringList names;
            bool foundSibling = false;
            id.clear();
            for (const auto &w : windows) {
                names.append(QString::fromLatin1(local::route(w.channel)) + ":" + w.title);
                if (w.channel != Channel::Accessibility) continue;
                if (w.title == title) id = w.id;
                if (w.title == sibling) foundSibling = true;
            }
            inventory = names.join(" | ");
            return !id.isEmpty() && foundSibling;
        };
        QTRY_VERIFY2_WITH_TIMEOUT(bothListed(),qPrintable("No real AT-SPI inventory: "+inventory),3500);
        QCOMPARE(backend->inspect(id,nodes).code,Code::Denied); QVERIFY(nodes.isEmpty());
        QCOMPARE(answer(*backend,id,QMessageBox::No,lease).code,Code::Denied); QVERIFY(lease.isEmpty());
        qInfo("Before grant: empty lease and window ID denied, zero nodes; local No issued no lease");
        auto granted=answer(*backend,id,QMessageBox::Yes,lease); QVERIFY2(bool(granted),qPrintable(granted.message)); QVERIFY(!lease.isEmpty());
        auto status=backend->inspect(lease,nodes); QVERIFY2(bool(status),qPrintable(status.message));
        const auto first=lines(nodes); qInfo().noquote()<<"Granted:"<<first;
        const QStringList labels{"label","static"},buttons{"push button","button"};
        QVERIFY2(publicNode(nodes,before,labels),qPrintable(first)); QVERIFY(publicNode(nodes,buttonName,buttons));
        QVERIFY(!first.contains(outside) && !first.contains(sibling));
        QCOMPARE(app.write("u",1),1); QVERIFY(app.waitForBytesWritten(1000)); QVERIFY(acknowledged(app,"updated"));
        QTRY_VERIFY2_WITH_TIMEOUT(((status=backend->inspect(lease,nodes)) && publicNode(nodes,after,labels)),qPrintable(status.message+" "+lines(nodes)),1500);
        const auto updated=lines(nodes); qInfo().noquote()<<"App changed its label:"<<updated;
        QVERIFY(publicNode(nodes,buttonName,buttons)); QVERIFY(!updated.contains(before) && !updated.contains(outside) && !updated.contains(sibling));
        const auto old=lease; backend->release(old); QCOMPARE(backend->inspect(old,nodes).code,Code::Denied); QVERIFY(nodes.isEmpty());
        qInfo("Released lease: denied, zero nodes");
        granted=answer(*backend,id,QMessageBox::Yes,lease); QVERIFY2(bool(granted),qPrintable(granted.message)); QVERIFY(lease!=old);
        QCOMPARE(backend->inspect(old,nodes).code,Code::Denied); QVERIFY(nodes.isEmpty());
        QVERIFY(backend->inspect(lease,nodes)); QVERIFY(publicNode(nodes,after,labels));
        QCOMPARE(app.write("c",1),1); QVERIFY(app.waitForBytesWritten(1000)); QVERIFY(acknowledged(app,"closed"));
        status=backend->inspect(lease,nodes); QVERIFY(status.code==Code::Denied || status.code==Code::NotFound); QVERIFY(nodes.isEmpty());
        QVERIFY(backend->list(windows));
        QVERIFY(std::any_of(windows.cbegin(),windows.cend(),[](const auto &w){return w.channel==Channel::Accessibility && w.title==sibling;}));
        QVERIFY(std::none_of(windows.cbegin(),windows.cend(),[&](const auto &w){return w.id==id;}));
        QVERIFY(!backend->inspect(lease,nodes)); QVERIFY(nodes.isEmpty()); QVERIFY(!stop->armed());
        qInfo("Closed target, sibling still live: %s, zero nodes; physical input monitor never armed",
              status.code == Code::NotFound ? "NotFound" : "Denied");
        app.closeWriteChannel(); QVERIFY(app.waitForFinished(2000)); QCOMPARE(app.exitStatus(),QProcess::NormalExit); QCOMPARE(app.exitCode(),0);
        qInfo("Owned fixture exited normally; no keyboard, pointer, or accessibility action was dispatched");
    }
};
int main(int argc,char **argv) {
    if (argc == 2 && QByteArray(argv[1]) == "--wayland-fixture") {
        const auto display = qgetenv("WAYLAND_DISPLAY");
        if (!privateNamespace("N06_OUTER_NET", "/proc/self/ns/net") ||
            !privateNamespace("N06_OUTER_PID", "/proc/self/ns/pid") ||
            qgetenv("HOME") != "/tmp/home" || qgetenv("XDG_RUNTIME_DIR") != "/run/n06" ||
            qgetenv("QT_QPA_PLATFORM") != "wayland" || !qEnvironmentVariableIsEmpty("DISPLAY") ||
            !qEnvironmentVariableIsEmpty("WAYLAND_SOCKET") || !display.startsWith("wayland-") ||
            display.contains('/') || !qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:")) {
            std::fputs("Run through the private Wayland safety-center launcher only.\n", stderr);
            return 2;
        }
        QApplication app(argc, argv);
        return runFixture(app);
    }
    if (!privateNamespace("W5_PARENT_NET","/proc/self/ns/net") || !privateNamespace("W5_PARENT_PIDNS","/proc/self/ns/pid") ||
        qgetenv("HOME")!="/tmp/home" || qgetenv("DISPLAY")!=":93" || qgetenv("DBUS_SESSION_BUS_ADDRESS").isEmpty()) {
        std::fputs("Run through the isolated CTest session only.\n",stderr); return 2;
    }
    QApplication app(argc,argv); app.setQuitOnLastWindowClosed(false);
    if(argc==2 && QByteArray(argv[1])=="--fixture") return runFixture(app);
    Observation test; return QTest::qExec(&test,argc,argv);
}
#include "observation.moc"
