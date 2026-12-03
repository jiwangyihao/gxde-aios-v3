#include <QCoreApplication>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QScreen>
#include <QSocketNotifier>
#include <QWindow>
#include <sys/socket.h>
#include <unistd.h>

namespace {
QJsonArray rect(const QRect &r) { return {r.x(), r.y(), r.width(), r.height()}; }
QJsonObject screen(const QScreen *s) {
    return {{"name", s->name()}, {"logical", rect(s->geometry())}, {"work", rect(s->availableGeometry())},
            {"dpr", s->devicePixelRatio()}, {"logicalDpi", s->logicalDotsPerInch()},
            {"millimetres", QJsonArray{s->physicalSize().width(), s->physicalSize().height()}}};
}

// Test-only preload. One read-only query on an inherited private socket. Never
// calls winId() (which could map a window), writes settings, or drives a gesture.
void installObserver() {
    bool ok = false;
    const int fd = qEnvironmentVariableIntValue("GXDE_TEST_PLACEMENT_FD", &ok);
    if (!ok || fd < 3) return;
    auto *input = new QSocketNotifier(fd, QSocketNotifier::Read, QCoreApplication::instance());
    QObject::connect(input, &QSocketNotifier::activated, input, [fd, input] {
        char request;
        if (::recv(fd, &request, 1, 0) != 1 || request != 's') { input->setEnabled(false); return; }
        QJsonArray screens;
        for (const auto *s : QGuiApplication::screens()) screens.append(screen(s));
        QJsonObject result{{"pid", QCoreApplication::applicationPid()}, {"qpa", QGuiApplication::platformName()},
                           {"screens", screens}};
        for (const auto *w : QGuiApplication::topLevelWindows()) {
            if (w->objectName() != QStringLiteral("portalWindow") || !w->isExposed() || !w->isVisible() || !w->screen()) continue;
            result.insert("window", QJsonObject{{"screen", w->screen()->name()}, {"logical", rect(w->geometry())},
                          {"logicalFrame", rect(w->frameGeometry())}, {"dpr", w->devicePixelRatio()}});
        }
        const auto bytes = QJsonDocument(result).toJson(QJsonDocument::Compact);
        if (::send(fd, bytes.constData(), size_t(bytes.size()), MSG_NOSIGNAL) < 0) input->setEnabled(false);
    });
}
}
Q_COREAPP_STARTUP_FUNCTION(installObserver)
