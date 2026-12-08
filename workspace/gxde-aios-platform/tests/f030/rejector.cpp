// SPDX-License-Identifier: GPL-3.0-or-later
// A separate owned window: advertise no supported drop action and never request data.
#include <QApplication>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMimeData>
#include <QPainter>
#include <QSocketNotifier>
#include <QWindow>
#include <QWidget>
#include <cstdio>
#include <unistd.h>

namespace {
constexpr auto title = "F030 Declining Receiver";
constexpr auto appId = "org.gxde.F030.DecliningReceiver";
class Receiver final : public QWidget {
public:
    int enters = 0, drops = 0;
    QStringList formats;
    void snapshot() {
        const QJsonObject entry{{"e", "state"}, {"pid", QCoreApplication::applicationPid()},
            {"title", windowTitle()}, {"appId", QApplication::desktopFileName()},
            {"qpa", QApplication::platformName()}, {"visible", isVisible()},
            {"exposed", windowHandle() && windowHandle()->isExposed()},
            {"enters", enters}, {"dropNotifications", drops}, {"offeredFormats", QJsonArray::fromStringList(formats)}};
        const auto line = QJsonDocument(entry).toJson(QJsonDocument::Compact);
        std::puts(line.constData()); std::fflush(stdout);
    }
protected:
    void paintEvent(QPaintEvent *) override { QPainter(this).fillRect(rect(), QColor(172, 83, 46)); }
    void dragEnterEvent(QDragEnterEvent *event) override {
        ++enters;
        formats = event->mimeData()->formats();
        event->ignore();
    }
    void dragMoveEvent(QDragMoveEvent *event) override { event->ignore(); }
    void dropEvent(QDropEvent *event) override { ++drops; event->ignore(); }
};
} // namespace

int main(int argc, char **argv)
{
    if (argc != 1 || qgetenv("F030_CASE") != "batch" || qgetenv("WAYLAND_DISPLAY") != "wayland-0" ||
        qgetenv("XDG_RUNTIME_DIR") != "/run/f030" || qEnvironmentVariableIsSet("F030_TEXT") ||
        QFileInfo("/proc/self/exe").canonicalFilePath() != QStringLiteral("/probe/rejector")) return 64;
    QApplication app(argc, argv);
    if (QApplication::platformName() != QStringLiteral("wayland")) return 64;
    QApplication::setDesktopFileName(QString::fromLatin1(appId));
    Receiver window;
    // Match the native accepting peer: window-manager decorations are not drop targets.
    window.setWindowFlag(Qt::FramelessWindowHint);
    window.setWindowTitle(QString::fromLatin1(title));
    window.setAcceptDrops(true);
    window.resize(420, 260);
    QSocketNotifier in(STDIN_FILENO, QSocketNotifier::Read);
    QObject::connect(&in, &QSocketNotifier::activated, &window, [&] {
        char c;
        if (::read(STDIN_FILENO, &c, 1) != 1 || c == 'q') app.quit();
        else if (c == 's') window.snapshot();
        else app.exit(64);
    });
    window.show();
    return app.exec();
}
