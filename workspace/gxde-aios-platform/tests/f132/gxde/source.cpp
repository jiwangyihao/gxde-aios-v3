#include "native_private.h"

#include <QApplication>
#include <QCryptographicHash>
#include <QDrag>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>
#include <QPointer>
#include <QScreen>
#include <QSocketNotifier>
#include <QTimer>
#include <QWidget>
#include <QWindow>
#include <QtGui/qguiapplication_platform.h>
#include <QtGui/qscreen_platform.h>
#include <wayland-client.h>

namespace {
constexpr char title[] = "F132 cross source";
constexpr char appId[] = "org.gxde.F132.CrossSource";

class Source final : public QWidget {
    QNativeInterface::QWaylandApplication *native;
    const QString requestedOutput;
    const QString originalBytes64;
    const QString originalSha256;
    const qsizetype originalLength;
    const pid_t compositorPid;
    QPointer<QDrag> drag;
    QSocketNotifier input{STDIN_FILENO, QSocketNotifier::Read};
    QTimer readyTimer;
    QElapsedTimer startup;
    QPoint pressPosition;
    bool armed = false, dragging = false, ready = false, quitting = false;
    qint64 presses = 0, starts = 0, finishes = 0;
    uint pressSerial = 0, startSerial = 0;
    QString action = QStringLiteral("none");
    QJsonValue error = QJsonValue::Null;

    QScreen *observedScreen() const
    {
        const auto *window = windowHandle();
        // QWindow.screen is Qt's current Wayland screen, not our startup request.
        return window && window->isExposed() ? window->screen() : nullptr;
    }

    bool snapshot(const char *event) const
    {
        const auto *window = windowHandle();
        const auto *screen = observedScreen();
        auto *waylandScreen = screen ? screen->nativeInterface<QNativeInterface::QWaylandScreen>() : nullptr;
        const auto *output = waylandScreen ? waylandScreen->output() : nullptr;
        const QJsonValue outputName = screen ? QJsonValue(screen->name()) : QJsonValue(QJsonValue::Null);
        const QJsonObject state{{"e", event}, {"role", "source"}, {"pid", qint64(::getpid())},
            {"title", title}, {"appId", appId}, {"qpa", QGuiApplication::platformName()},
            {"visible", isVisible()}, {"mapped", window && window->isExposed()},
            {"exposed", window && window->isExposed()}, {"fullscreen", isFullScreen()},
            {"requestedOutput", requestedOutput}, {"output", outputName},
            {"outputs", screen ? QJsonArray{screen->name()} : QJsonArray{}},
            {"outputBinding", "QWindow.screen"},
            {"outputId", output ? qint64(wl_proxy_get_id(reinterpret_cast<wl_proxy *>(const_cast<wl_output *>(output)))) : 0},
            {"outputScale", screen ? screen->devicePixelRatio() : 0.0},
            {"width", width()}, {"height", height()}, {"center", QJsonArray{width() / 2, height() / 2}},
            {"presses", presses}, {"starts", starts}, {"finishes", finishes},
            {"dragging", dragging}, {"action", action}, {"finishBasis", "QDrag.exec return"},
            {"pressSerial", qint64(pressSerial)}, {"startSerial", qint64(startSerial)},
            {"originalMime", "text/plain"}, {"originalBytes64", originalBytes64},
            {"originalSha256", originalSha256}, {"originalLength", originalLength},
            {"compositorPid", qint64(compositorPid)}, {"error", error}};
        return f132::writeState(state);
    }

    void readCommand()
    {
        char command = 0;
        const ssize_t size = f132::command(command);
        if (size == 1 && (command == '\n' || command == '\r')) return;
        if (size == 1 && command == 's') {
            if (!snapshot("state")) QCoreApplication::exit(74);
            return;
        }
        if (size == 0 || (size == 1 && command == 'q')) {
            input.setEnabled(false);
            quitting = true;
            const bool written = size == 0 || snapshot("quitting");
            // Quit the application's event loops, without manufacturing a drop,
            // calling QDrag::cancel or emitting any drag completion signal.
            QCoreApplication::exit(written ? 0 : 74);
            return;
        }
        if (size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return;
        f132::refuse("invalid source stdin command");
        QCoreApplication::exit(64);
    }

protected:
    void mousePressEvent(QMouseEvent *event) override
    {
        if (!event->spontaneous() || event->source() != Qt::MouseEventNotSynthesized
            || event->button() != Qt::LeftButton || !rect().contains(event->position().toPoint())) return;
        ++presses;
        const auto *screen = observedScreen();
        armed = ready && !quitting && presses == 1 && starts == 0 && screen
            && screen->name() == requestedOutput && native->lastInputSeat() == native->seat();
        pressPosition = event->position().toPoint();
        pressSerial = native->lastInputSerial();
        event->accept();
    }

    void mouseMoveEvent(QMouseEvent *event) override
    {
        if (!armed || dragging || starts != 0 || !drag || quitting
            || !event->spontaneous() || event->source() != Qt::MouseEventNotSynthesized
            || event->buttons() != Qt::LeftButton || !rect().contains(event->position().toPoint())
            || (event->position().toPoint() - pressPosition).manhattanLength() < QApplication::startDragDistance()) return;
        armed = false;
        dragging = true;
        startSerial = native->lastInputSerial();
        ++starts;
        event->accept();
        const Qt::DropAction result = drag->exec(Qt::CopyAction, Qt::CopyAction);
        // This is the actual Qt return, not a receiver or Portal success claim.
        ++finishes;
        action = result == Qt::CopyAction ? QStringLiteral("copy") : QStringLiteral("ignore");
        dragging = false;
    }

    void mouseReleaseEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton) armed = false;
        event->accept();
    }

    void paintEvent(QPaintEvent *) override
    {
        QPainter painter(this);
        painter.fillRect(rect(), QColor(35, 64, 92));
        painter.setPen(Qt::white);
        painter.drawText(rect(), Qt::AlignCenter, QStringLiteral("F132 cross source\nPress and drag from the center"));
    }

public:
    Source(QScreen *screen, const QByteArray &payload, QNativeInterface::QWaylandApplication *wayland, pid_t peer)
        : native(wayland), requestedOutput(screen->name()),
          originalBytes64(QString::fromLatin1(payload.toBase64())),
          originalSha256(QString::fromLatin1(QCryptographicHash::hash(payload, QCryptographicHash::Sha256).toHex())),
          originalLength(payload.size()), compositorPid(peer)
    {
        setWindowFlags(Qt::Window | Qt::FramelessWindowHint);
        setWindowTitle(QString::fromLatin1(title));
        setScreen(screen);
        resize(420, 260);
        drag = new QDrag(this);
        auto *mime = new QMimeData;
        mime->setData(QStringLiteral("text/plain"), payload);
        drag->setMimeData(mime);
        connect(&input, &QSocketNotifier::activated, this, [this] { readCommand(); });
        connect(&readyTimer, &QTimer::timeout, this, [this] {
            const auto *screen = observedScreen();
            ready = screen && screen->name() == requestedOutput && isFullScreen();
            if (!ready && startup.elapsed() < 5000) return;
            readyTimer.stop();
            if (!ready) error = QStringLiteral("source did not map fullscreen on its requested output");
            if (!snapshot("ready")) QCoreApplication::exit(74);
            else if (!ready) QCoreApplication::exit(4);
        });
        startup.start();
        // This is the sole placement request, before any input. Qt sends
        // xdg_toplevel.set_fullscreen with the screen's native wl_output.
        showFullScreen();
        readyTimer.start(10);
    }
};
} // namespace

int main(int argc, char **argv)
{
    if (argc != 2 || std::strcmp(argv[1], "WL-1") != 0) return 64;
    const int checked = f132::connectDisplay("/probe/source", argv[0]);
    if (checked < 0) return 64;
    ::close(checked);
    const QByteArray payload = qgetenv("F132_TEXT");
    if (payload.isEmpty() || payload.size() > 1024 * 1024 || QString::fromUtf8(payload).toUtf8() != payload) {
        f132::refuse("source requires nonempty bounded UTF-8 F132_TEXT");
        return 64;
    }
    ::unsetenv("F132_TEXT");
    ::setenv("WAYLAND_DEBUG", "1", 1);
    QCoreApplication::setApplicationName(QString::fromLatin1(title));
    QApplication app(argc, argv);
    QGuiApplication::setDesktopFileName(QString::fromLatin1(appId));
    if (QGuiApplication::platformName() != QLatin1String("wayland")) return 64;
    auto *native = app.nativeInterface<QNativeInterface::QWaylandApplication>();
    const pid_t peer = native && native->display()
        ? f132::verifyPeer(wl_display_get_fd(native->display()), "/run/f132/wayland-0", "/gx/usr/bin/gxde-wlcom") : -1;
    if (peer <= 0) { f132::refuse("Qt did not connect to the authenticated private GXDE peer"); return 64; }
    QScreen *assigned = nullptr;
    for (auto *screen : app.screens()) {
        if (screen->name() != QLatin1String(argv[1])) continue;
        if (assigned) { f132::refuse("ambiguous source output name"); return 64; }
        assigned = screen;
    }
    if (!assigned) { f132::refuse("requested source output is not advertised"); return 64; }
    Source source(assigned, payload, native, peer);
    return app.exec();
}
