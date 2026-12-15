#include "backend_p.h"
#include "emergency_p.h"
#include "local_consent.h"
#include "local_stop_gate.h"
#include "safety_window.h"
#include <QApplication>
#include <QBuffer>
#include <QDialog>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPushButton>
#include <QHash>
#include <QSocketNotifier>
#include <QTimer>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <fcntl.h>
#include <unistd.h>

using namespace gxde::platform;
namespace {
using namespace gxde::platform::local;
const char *codeName(Code code) {
    switch (code) {
    case Code::Ok: return "ok"; case Code::Unsupported: return "unsupported"; case Code::Denied: return "denied";
    case Code::Cancelled: return "cancelled"; case Code::NotFound: return "notFound"; case Code::Invalid: return "invalid";
    case Code::Busy: return "busy"; case Code::Stopped: return "stopped"; case Code::Failed: return "failed";
    }
    return "failed";
}
Consent localConsent(const QHash<QString, QString> &labels) {
    return {
        grant,
        [&labels](const ComputerWindow &w, const Input &i) {
            QString action;
            switch (i.kind) {
            case InputKind::ClickElement: action = QObject::tr("Click control %1").arg(labels.value(i.node, displayText(i.node))); break;
            case InputKind::SetText: action = QObject::tr("Replace text in control %1 (%2 characters; expand Details for full text)")
                                                 .arg(labels.value(i.node, displayText(i.node))).arg(i.text.size()); break;
            case InputKind::ClickPoint: action = QObject::tr("Click frame pixel (%1, %2)").arg(i.point.x()).arg(i.point.y()); break;
            case InputKind::Key: action = QObject::tr("Send key %1").arg(displayText(i.text)); break;
            }
            return ask(QObject::tr("Allow this input once?\nApplication: %1\nWindow: %2\nOperation: %3").arg(
                   displayText(w.application), displayText(w.title), action), i.kind == InputKind::SetText ? displayText(i.text) : QString());
        }
    };
}
constexpr qint64 frameLimit = 256 * 1024;
Status invalid() { return {Code::Invalid, QStringLiteral("Invalid request fields for GXDE desktop protocol v1")}; }
qint64 integer(const QJsonObject &p, const char *key) { return p.value(QLatin1String(key)).toInteger(-1); }
// Only the supervised helper owns this native monitor; external hosts retain their own stop lifetime.
class Server {
    std::shared_ptr<IEmergencyStop> stop;
    QHash<QString, QString> labels;
    std::unique_ptr<IComputerUseBackend> backend = createComputerUseBackend(stop, localConsent(labels));
    QPushButton stopButton;
    QFile output;
    QSocketNotifier input{STDIN_FILENO, QSocketNotifier::Read};
    QByteArray buffer;
    QTimer tick;
    QJsonObject lastState;
    bool handling = false;
    void send(const QJsonObject &frame) {
        const auto data = QJsonDocument(frame).toJson(QJsonDocument::Compact) + '\n';
        if (output.write(data) != data.size() || !output.flush()) { detail::retireHelperSession(*stop); qApp->quit(); }
    }
    void publish() {
        const auto view = detail::leaseView(*backend);
        const bool stopped = stop->tripped(), active = !stopped && view.expiresAt != 0;
        const bool lostLease = !active && lastState.value("state") == QLatin1String("active");
        if (!handling && !active && stop->armed()) detail::releaseIdleMonitor(*stop);
        const QJsonObject state{{"version",1},{"state",stopped ? "stopped" : active ? "active" : "idle"},
            {"level",active ? QJsonValue(view.level == LeaseLevel::Control ? "control" : "observe") : QJsonValue(QJsonValue::Null)},
            {"expiresAt",active ? QJsonValue(view.expiresAt) : QJsonValue(QJsonValue::Null)}};
        if (state != lastState) {
            lastState = state;
            if (active) stopButton.setText(view.level == LeaseLevel::Control
                ? QObject::tr("Control permitted for one window — Stop desktop access")
                : QObject::tr("Read-only access to one window — Stop desktop access"));
            stopButton.setVisible(active);
            send({{"event","safety"},{"value",state}});
        }
        if (stopped || lostLease) {
            if (auto *modal = qobject_cast<QDialog *>(QApplication::activeModalWidget())) modal->reject();
        }
        if (stopped) QTimer::singleShot(0, qApp, &QCoreApplication::quit);
    }
    Status dispatch(const QString &method, const QJsonObject &p, QJsonObject &result) {
        if (stop->tripped()) return {Code::Stopped, QStringLiteral("Desktop access stopped; local reset required")};
        if (method == "hello") {
            if (!p.isEmpty()) return invalid();
            result = {{"version", 1}, {"provider", "gxde-computer-use-linux"}, {"reset", "local-only"}};
            return {};
        }
        const auto lease = p.value("lease").toString();
        if (method == "list") {
            QList<ComputerWindow> windows; auto s = backend->list(windows); if (!s) return s;
            QJsonArray a; for (const auto &w : windows) a.append(QJsonObject{{"id",w.id},{"title",w.title},{"application",w.application},{"channel",route(w.channel)}});
            result = {{"windows",a}}; return {};
        }
        if (method == "acquire") {
            const auto l = p.value("level").toString(); const auto ttl = integer(p,"ttlMs"); QString token;
            if ((l != "control" && l != "observe") || ttl < 1 || ttl > 300000) return invalid();
            auto s = backend->acquire(p.value("windowId").toString(), l == "control" ? LeaseLevel::Control : LeaseLevel::Observe, int(ttl), token);
            if (s) { labels.clear(); result = {{"lease",token}}; }
            return s;
        }
        if (lease.isEmpty()) return invalid();
        if (method == "capabilities" || method == "release") {
            Channel channel; detail::LeaseView view{};
            if (auto s = detail::describeLease(*backend, lease, channel, view); !s) return s;
            if (method == "release") { backend->release(lease); return {}; }
            const bool semantic = channel == Channel::Accessibility, control = view.level == LeaseLevel::Control;
            QJsonArray inputs;
            if (control && semantic) inputs = {"clickElement", "setText"};
            if (control && channel == Channel::X11) inputs = {"clickPoint", "key"};
            result = {{"channel",route(channel)}, {"level",control ? "control" : "observe"}, {"expiresAt",view.expiresAt},
                      {"observations",QJsonArray{semantic ? "inspect" : "capture"}}, {"inputs",inputs}};
            return {};
        }
        if (method == "inspect") {
            QList<AccessibleNode> nodes; auto s = backend->inspect(lease,nodes); if (!s) return s;
            labels.clear();
            for (const auto &n : nodes) labels.insert(n.id, displayText(n.role + ": " + n.name));
            QJsonArray a; for (const auto &n : nodes) a.append(QJsonObject{{"id",n.id},{"parent",n.parent},{"role",n.role},{"name",n.name},
                {"bounds",QJsonArray{n.bounds.x(),n.bounds.y(),n.bounds.width(),n.bounds.height()}},{"actionable",n.actionable},{"editable",n.editable}});
            result = {{"nodes",a}}; return {};
        }
        if (method == "capture") {
            QImage img; auto s = backend->capture(lease,img); if (!s) return s;
            if (img.isNull() || qint64(img.width())*img.height() > 16*1024*1024) return {Code::Invalid,QStringLiteral("Frame too large")};
            QBuffer png; png.open(QIODevice::WriteOnly);
            if (!img.save(&png,"PNG") || png.size() > 12*1024*1024) return {Code::Failed,QStringLiteral("PNG exceeds response limit")};
            result = {{"mimeType","image/png"},{"width",img.width()},{"height",img.height()},{"data",QString::fromLatin1(png.data().toBase64())}}; return {};
        }
        Input event{};
        if (method == "clickElement" || method == "setText") {
            event.kind = method == "clickElement" ? InputKind::ClickElement : InputKind::SetText;
            event.node = p.value("node").toString(); if (event.node.isEmpty()) return invalid();
            if (method == "setText") { if (!p.value("text").isString()) return invalid(); event.text=p.value("text").toString(); }
        } else if (method == "clickPoint") {
            const auto x=integer(p,"x"), y=integer(p,"y"); if (x<0 || y<0 || x>65535 || y>65535) return invalid();
            event.kind = InputKind::ClickPoint; event.point={int(x),int(y)};
        } else if (method == "key") {
            event.kind = InputKind::Key; event.text = p.value("key").toString(); if (event.text.isEmpty() || event.text.size()>20) return invalid();
        } else return invalid();
        const auto s = backend->act(lease,event); if (s) result = {{"dispatched",true},{"verified",false}}; return s;
    }
    void line(const QByteArray &data) {
        handling = true;
        const auto frame = QJsonDocument::fromJson(data).object(); const auto id = integer(frame,"id");
        QJsonObject res; Status status = invalid();
        if (id > 0 && id <= 9007199254740991LL && frame.value("params").isObject())
            status = dispatch(frame.value("method").toString(),frame.value("params").toObject(),res);
        handling = false;
        publish();
        if (stop->tripped()) status = {Code::Stopped,QStringLiteral("Session stopped")};
        if (status) send({{"id",id},{"result",res}});
        else send({{"id",id},{"error",QJsonObject{{"code",codeName(status.code)},{"message",status.message}}}});
    }
public:
    explicit Server(bool supervised) : stop(detail::createHelperStop(supervised ? 3 : -1)) {
        if (!output.open(stdout,QIODevice::WriteOnly)) {
            qCritical("Cannot open native response pipe");
            std::exit(EXIT_FAILURE);
        }
        stopButton.setWindowFlags(Qt::Tool | Qt::WindowStaysOnTopHint | Qt::WindowDoesNotAcceptFocus);
        QObject::connect(&stopButton,&QPushButton::clicked,&stopButton,[this]{stop->trip(); publish();});
        QObject::connect(&tick,&QTimer::timeout,&tick,[this]{publish();}); tick.start(20);
        if (supervised) {
            auto *wake = new QSocketNotifier(3,QSocketNotifier::Read,&tick);
            QObject::connect(wake,&QSocketNotifier::activated,wake,[this,wake]{
                wake->setEnabled(false); publish();
            });
        }
        QObject::connect(&input,&QSocketNotifier::activated,&input,[this]{
            input.setEnabled(false); char chunk[8192]; ssize_t n = ::read(STDIN_FILENO,chunk,sizeof chunk);
            if (n < 0 && errno == EINTR) { input.setEnabled(true); return; }
            if (n <= 0) { detail::retireHelperSession(*stop); qApp->quit(); return; }
            buffer.append(chunk,n);
            while (!stop->tripped()) {
                auto end = buffer.indexOf('\n');
                if ((end < 0 ? buffer.size() : end) > frameLimit) { detail::retireHelperSession(*stop); qApp->quit(); break; }
                if (end < 0) break;
                auto data = buffer.left(end); buffer.remove(0,end+1); line(data);
            }
            input.setEnabled(true);
        });
        publish();
    }
};
}
int main(int argc, char **argv) {
    const QByteArray mode = argc == 2 ? QByteArray(argv[1]) : QByteArray();
    if (argc == 2 && mode == "--stop") {
        detail::LocalStopGate gate;
        if (!gate.trip()) { std::fputs("Cannot persist the local emergency stop.\n", stderr); return 1; }
        std::puts("Desktop access stopped. Reset is available only in the local safety window.");
        return 0;
    }
    const bool supervised = mode == "--supervised";
    if (argc != 1 && (argc != 2 || (!supervised && mode != "--safety"))) return 2;
    if (supervised && fcntl(3,F_GETFD) == -1) return 2;
    std::signal(SIGPIPE,SIG_IGN);
    QApplication app(argc,argv); app.setApplicationName("gxde-computer-use");
    if (mode == "--safety") return local::runSafetyWindow(app);
    app.setQuitOnLastWindowClosed(false);
    Server server(supervised); return app.exec();
}
