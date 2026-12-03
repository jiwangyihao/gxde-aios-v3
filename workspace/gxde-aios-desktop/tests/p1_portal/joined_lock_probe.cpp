// Test peer: no window, no access to file contents. Only holds the staging writer's Qt lock.
#include <QDir>
#include <QFileInfo>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLockFile>
#include <QScreen>
#include <cstdio>

static QJsonArray xywh(const QRect &r) { return {r.x(), r.y(), r.width(), r.height()}; }

int main(int argc, char **argv)
{
    if (argc != 4 || qEnvironmentVariable("M9_TEST_HOME").isEmpty()
        || qEnvironmentVariable("HOME") != qEnvironmentVariable("M9_TEST_HOME")
        || qEnvironmentVariableIsEmpty("GXDE_ATTACHMENT_XVFB_PID")) return 2;
    QGuiApplication app(argc, argv);
    const QFileInfo manifest(QString::fromLocal8Bit(argv[1]));
    const auto data = QFileInfo(qEnvironmentVariable("XDG_DATA_HOME")).canonicalFilePath();
    const auto path = manifest.canonicalFilePath();
    if (data.isEmpty() || !path.startsWith(data + u'/') || manifest.fileName() != u"desk.json") return 2;
    bool xOK = false, yOK = false;
    const QPoint center(QString::fromLatin1(argv[2]).toInt(&xOK), QString::fromLatin1(argv[3]).toInt(&yOK));
    auto *screen = app.screenAt(center);
    if (!xOK || !yOK || !screen) return 2;
    QLockFile writer(path + QStringLiteral(".lock"));
    if (!writer.tryLock()) return 3;
    const QJsonObject report{{"pid", app.applicationPid()}, {"logicalQueryPoint", QJsonArray{center.x(), center.y()}},
        {"screenName", screen->name()}, {"screenCount", app.screens().size()}, {"qpa", app.platformName()},
        {"qtScreenGeometry", xywh(screen->geometry())}, {"qtAvailableGeometry", xywh(screen->availableGeometry())},
        {"dpr", screen->devicePixelRatio()}, {"lockedManifest", path}};
    const auto bytes = QJsonDocument(report).toJson(QJsonDocument::Compact);
    std::puts(bytes.constData()); std::fflush(stdout);
    std::getchar(); // The coordinator closes stdin after the actual failed confirmation is observed.
    return 0;
}
