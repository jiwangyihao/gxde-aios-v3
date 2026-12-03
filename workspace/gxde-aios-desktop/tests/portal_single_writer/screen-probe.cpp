// Standalone test helper: c++ -std=c++17 screen-probe.cpp -o screen-probe $(pkg-config --cflags --libs Qt6Gui Qt6Core)
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QScreen>
#include <QFile>
#include <QFileInfo>
#include <QRegularExpression>
#include <cstddef>
#include <cstring>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <cmath>

static bool privateDisplay()
{
    if (qgetenv("HOME") != "/mnt/profile/home" || qgetenv("M9_TEST_HOME") != qgetenv("HOME")) return false;
    for (const auto *name : {"user", "net", "mnt", "pid"}) {
        const QByteArray path = QByteArray("/proc/self/ns/") + name;
        char actual[128];
        const auto size = ::readlink(path.constData(), actual, sizeof(actual));
        const QByteArray outer = qgetenv((QByteArray("W3_OUTER_") + QByteArray(name).toUpper()).constData());
        if (size <= 0 || outer.isEmpty() || QByteArray(actual, size) == outer) return false;
    }
    const auto match = QRegularExpression(QStringLiteral("^:([0-9]+)$")).match(qEnvironmentVariable("DISPLAY"));
    bool ok = false;
    const auto pid = qEnvironmentVariable("GXDE_ATTACHMENT_XVFB_PID").toLongLong(&ok);
    if (!match.hasMatch() || !ok || pid <= 1
        || QFileInfo(QFileInfo(QStringLiteral("/proc/%1/exe").arg(pid)).symLinkTarget()).fileName() != QStringLiteral("Xvfb")) return false;
    const QByteArray address = "/tmp/.X11-unix/X" + match.captured(1).toLatin1();
    sockaddr_un server{};
    server.sun_family = AF_UNIX;
    if (address.size() + 1 > qsizetype(sizeof(server.sun_path))) return false;
    std::memcpy(server.sun_path + 1, address.constData(), size_t(address.size()));
    const int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return false;
    ucred credential{};
    socklen_t length = sizeof(credential);
    const bool owned = ::connect(fd, reinterpret_cast<sockaddr *>(&server),
        socklen_t(offsetof(sockaddr_un, sun_path) + 1 + address.size())) == 0
        && ::getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &credential, &length) == 0
        && credential.pid == pid && credential.uid == ::getuid();
    ::close(fd);
    return owned;
}

static QJsonArray rectangle(const QRect &r)
{
    return {r.x(), r.y(), r.width(), r.height()};
}

int main(int argc, char **argv)
{
    if (!privateDisplay()) return 2;
    QGuiApplication app(argc, argv);
    if (argc != 3 || QGuiApplication::platformName() != QStringLiteral("xcb")) return 2;
    bool xOk = false, yOk = false;
    const double x = QString::fromLocal8Bit(argv[1]).toDouble(&xOk);
    const double y = QString::fromLocal8Bit(argv[2]).toDouble(&yOk);
    if (!xOk || !yOk || !std::isfinite(x) || !std::isfinite(y)) return 2;
    auto *screen = QGuiApplication::screenAt(QPoint(qRound(x), qRound(y)));
    if (!screen) return 3;
    QJsonArray screens;
    for (auto *candidate : QGuiApplication::screens()) {
        screens.append(QJsonObject{{"name", candidate->name()}, {"geometry", rectangle(candidate->geometry())},
                                  {"availableGeometry", rectangle(candidate->availableGeometry())},
                                  {"dpr", candidate->devicePixelRatio()}});
    }
    const QJsonObject result{{"pid", QCoreApplication::applicationPid()},
                            {"qpa", QGuiApplication::platformName()}, {"dpr", screen->devicePixelRatio()},
                            {"name", screen->name()}, {"geometry", rectangle(screen->geometry())},
                            {"availableGeometry", rectangle(screen->availableGeometry())},
                            {"logicalDpi", screen->logicalDotsPerInch()},
                            {"physicalDpi", screen->physicalDotsPerInch()}, {"screens", screens}};
    QFile out;
    if (!out.open(stdout, QIODevice::WriteOnly)) return 4;
    const auto bytes = QJsonDocument(result).toJson(QJsonDocument::Compact) + '\n';
    return out.write(bytes) == bytes.size() && out.flush() ? 0 : 4;
}
