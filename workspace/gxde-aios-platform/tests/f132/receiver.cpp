#include <QApplication>
#include <QCryptographicHash>
#include <QDragEnterEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QKeyEvent>
#include <QMimeData>
#include <QPainter>
#include <QScreen>
#include <QSocketNotifier>
#include <QWidget>
#include <QWindow>
#include <cstdio>
#include <sys/stat.h>
#include <unistd.h>

namespace {
const QRect anchor(18, 18, 160, 44);

bool isolated()
{
    const auto different = [](const char *key, const char *path) {
        char value[96];
        const auto count = readlink(path, value, sizeof value);
        const auto outer = qgetenv(key);
        return count > 0 && count < ssize_t(sizeof value) && !outer.isEmpty()
            && QByteArrayView(value, count) != outer;
    };
    struct stat socket{};
    return qgetenv("HOME") == "/tmp/f132-home" && qgetenv("XDG_RUNTIME_DIR") == "/run/f132"
        && qgetenv("XDG_CURRENT_DESKTOP") == "W5-F132" && qgetenv("QT_QPA_PLATFORM") == "wayland"
        && qgetenv("WAYLAND_DISPLAY") == "wayland-0" && qgetenv("WAYLAND_SOCKET").isEmpty()
        && qgetenv("DISPLAY").isEmpty() && qgetenv("WLR_BACKENDS") == "headless"
        && qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:")
        && different("F132_OUTER_PID", "/proc/self/ns/pid")
        && different("F132_OUTER_NET", "/proc/self/ns/net")
        && lstat("/run/f132/wayland-0", &socket) == 0 && S_ISSOCK(socket.st_mode)
        && socket.st_uid == geteuid();
}
QJsonArray jsonRect(const QRect &r) { return {r.x(), r.y(), r.width(), r.height()}; }

class Receiver final : public QWidget {
    QSocketNotifier input{STDIN_FILENO, QSocketNotifier::Read};
    qint64 enters = 0, drops = 0, reads = 0, accepts = 0, length = 0;
    QStringList offeredMime;
    QString receivedMime, bytes64, sha256, keyboardText;
    bool willing = false;

    void negotiate(QDropEvent *event)
    {
        offeredMime = event->mimeData()->formats();
        willing = reads == 0 && offeredMime.contains(QStringLiteral("text/plain"))
            && event->possibleActions().testFlag(Qt::CopyAction);
        if (willing) {
            event->setDropAction(Qt::CopyAction);
            event->accept();
        } else event->ignore();
    }
    void snapshot(bool capture)
    {
        auto *window = windowHandle();
        QJsonObject screens;
        for (auto *screen : QGuiApplication::screens())
            screens.insert(screen->name(), QJsonObject{{"geometry", jsonRect(screen->geometry())},
                                                      {"dpr", screen->devicePixelRatio()}});
        bool saved = false;
        if (capture && isVisible() && window && window->isExposed()) {
            const QPixmap image = grab(anchor); // Own bounded rendering, at its native pixel DPR.
            const qreal dpr = devicePixelRatioF();
            if (image.size() == QSize(qRound(anchor.width() * dpr), qRound(anchor.height() * dpr))
                && image.devicePixelRatio() == dpr)
                saved = image.save(QStringLiteral("/evidence/receiver-anchor.png"));
        }
        QJsonObject state{{"e", "state"}, {"pid", QCoreApplication::applicationPid()},
            {"role", "receiver"}, {"qpa", QGuiApplication::platformName()}, {"title", windowTitle()},
            {"screen", window && window->screen() ? QJsonValue(window->screen()->name()) : QJsonValue(QJsonValue::Null)},
            {"dpr", devicePixelRatioF()}, {"client", QJsonArray{width(), height()}}, {"screens", screens},
            {"visible", isVisible()}, {"exposed", window && window->isExposed()},
            {"anchor", jsonRect(anchor)}, {"anchorSaved", saved}, {"dropPoint", QJsonArray{width() / 2, height() / 2}},
            {"enters", enters}, {"drops", drops}, {"reads", reads}, {"accepts", accepts},
            {"offeredMime", QJsonArray::fromStringList(offeredMime)}, {"willing", willing},
            {"keyboardText", keyboardText}, {"focus", window && QGuiApplication::focusWindow() == window},
            {"widgetFocus", hasFocus()}};
        for (const auto *key : {"receivedMime", "bytes64", "length", "sha256"})
            state.insert(QLatin1String(key), QJsonValue::Null);
        if (accepts) {
            state.insert("receivedMime", receivedMime);
            state.insert("bytes64", bytes64);
            state.insert("length", length);
            state.insert("sha256", sha256);
        }
        const QByteArray line = QJsonDocument(state).toJson(QJsonDocument::Compact) + '\n';
        std::fwrite(line.constData(), 1, size_t(line.size()), stdout);
        std::fflush(stdout);
    }
protected:
    void dragEnterEvent(QDragEnterEvent *event) override { ++enters; negotiate(event); }
    void dragMoveEvent(QDragMoveEvent *event) override { negotiate(event); }
    void dropEvent(QDropEvent *event) override
    {
        ++drops;
        negotiate(event);
        if (!willing) return;
        ++reads; // Set before the one synchronous receive, including any nested event processing.
        const QByteArray bytes = event->mimeData()->data(QStringLiteral("text/plain"));
        receivedMime = QStringLiteral("text/plain");
        length = bytes.size();
        sha256 = QString::fromLatin1(QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex());
        bytes64 = QString::fromLatin1(bytes.toBase64());
        event->setDropAction(Qt::CopyAction);
        event->accept();
        ++accepts;
        update();
    }
    void keyPressEvent(QKeyEvent *event) override
    {
        if (event->modifiers() & (Qt::ControlModifier | Qt::AltModifier | Qt::MetaModifier)) {
            QWidget::keyPressEvent(event);
            return;
        }
        if (event->key() == Qt::Key_Backspace && !keyboardText.isEmpty()) {
            const bool pair = keyboardText.size() > 1 && keyboardText.back().isLowSurrogate()
                && keyboardText.at(keyboardText.size() - 2).isHighSurrogate();
            keyboardText.chop(pair ? 2 : 1);
        } else if (!event->text().isEmpty()) keyboardText += event->text();
        else { QWidget::keyPressEvent(event); return; }
        event->accept();
        update();
    }
    void paintEvent(QPaintEvent *) override
    {
        QPainter painter(this);
        painter.fillRect(QWidget::rect(), QColor("#edf1f5"));
        painter.fillRect(anchor, QColor("#142a47"));
        const QColor colors[]{"#ffb347", "#42c8bc", "#f4f6fa", "#db6577", "#759dec"};
        for (int column = 0; column < 10; ++column) {
            painter.fillRect(22 + column * 15, 22, 11, 12 + (column * 7 % 23), colors[column % 5]);
            painter.fillRect(22 + column * 15, 57, 11, 2, colors[(column + 2) % 5]);
        }
        painter.setPen(QColor("#142a47"));
        painter.drawText(QRect(190, 18, width() - 208, 44), Qt::AlignVCenter, QStringLiteral("F132 independent receiver"));
        painter.drawText(QRect(18, 90, width() - 36, 100), Qt::AlignCenter,
            accepts ? QStringLiteral("Received %1 bytes via text/plain").arg(length)
                    : QStringLiteral("Drop text anywhere in this window"));
        painter.drawText(QRect(18, height() - 58, width() - 36, 40), Qt::AlignLeft | Qt::AlignVCenter,
                         QStringLiteral("Keyboard: ") + keyboardText.right(80));
    }
public:
    Receiver()
    {
        setWindowTitle(QStringLiteral("F132 Receiver"));
        resize(520, 280); // Fits the 640x360 logical output with normal compositor decorations.
        setAcceptDrops(true);
        setFocusPolicy(Qt::StrongFocus);
        connect(&input, &QSocketNotifier::activated, this, [this] {
            char command;
            if (read(STDIN_FILENO, &command, 1) != 1 || command == 'q') {
                input.setEnabled(false);
                qApp->quit();
            } else if (command == 's' || command == 'v') snapshot(command == 'v');
            else if (command != '\n' && command != '\r') qApp->exit(64);
        });
    }
};
}
int main(int argc, char **argv)
{
    if (!isolated() || argc != 1) return 64;
    QApplication app(argc, argv);
    if (QGuiApplication::platformName() != QLatin1String("wayland")) return 64;
    QCoreApplication::setApplicationName(QStringLiteral("F132 Receiver"));
    QGuiApplication::setDesktopFileName(QStringLiteral("org.gxde.F132.Receiver"));
    Receiver receiver;
    receiver.show();
    return app.exec();
}
