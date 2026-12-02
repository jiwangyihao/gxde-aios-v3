// Non-installed fixture. No production code consults a flag, test hook or alternate grant.
#include <QApplication>
#include <QFile>
#include <QMessageBox>
#include <QPushButton>
#include <QTimer>
#include <cstring>
#include <cstdio>
#include <sys/stat.h>
#include <unistd.h>

int n06SupervisedMain(int, char **);
namespace {
bool sameExecutable(pid_t pid, const char *path) {
    struct stat actual{}, expected{};
    const auto proc = "/proc/" + QByteArray::number(pid) + "/exe";
    return ::stat(proc.constData(), &actual) == 0 && ::stat(path, &expected) == 0 &&
           actual.st_dev == expected.st_dev && actual.st_ino == expected.st_ino;
}
QByteArray procFile(const QByteArray &path) {
    QFile f(QString::fromLocal8Bit(path));
    return f.open(QIODevice::ReadOnly) ? f.read(8192) : QByteArray{};
}
bool privateNamespace(const char *env, const char *file) {
    char buf[96]; const auto size = ::readlink(file, buf, sizeof buf);
    const auto outer = qgetenv(env);
    return size > 0 && size < qint64(sizeof buf) && !outer.isEmpty() && outer != QByteArray(buf, size);
}
bool ownedFixture() {
    const auto parent = QByteArray::number(::getppid());
    const auto siblings = procFile("/proc/" + parent + "/task/" + parent + "/children").simplified().split(' ');
    unsigned count = 0;
    for (const auto &word : siblings) {
        bool ok = false; const auto pid = word.toInt(&ok);
        if (!ok || pid <= 1 || !sameExecutable(pid, "/w5/observation")) continue;
        const auto args = procFile("/proc/" + word + "/cmdline").split('\0');
        if (args == QList<QByteArray>{"/w5/observation", "--fixture", ""}) ++count;
    }
    return count == 1;
}
bool privateRun(int argc, char **argv) {
    struct stat channel{};
    return argc == 2 && !std::strcmp(argv[1], "--supervised") &&
           qgetenv("XDG_CURRENT_DESKTOP") == "W5-N06" && qgetenv("DISPLAY") == ":93" &&
           qgetenv("QT_QPA_PLATFORM") == "xcb" && qgetenv("HOME") == "/tmp/home" &&
           qgetenv("XDG_RUNTIME_DIR") == "/run/w5" && qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:") &&
           privateNamespace("W5_PARENT_PIDNS", "/proc/self/ns/pid") && privateNamespace("W5_PARENT_NET", "/proc/self/ns/net") &&
           sameExecutable(::getpid(), "/w5/n06-helper") && sameExecutable(::getppid(), "/host/node_modules/node/bin/node") &&
           ::fstat(3, &channel) == 0 && (S_ISSOCK(channel.st_mode) || S_ISFIFO(channel.st_mode)) && ownedFixture();
}
void watchPrivateDialog() {
    // Run after QApplication initialization. Resolve the real widget, not a lease or dialog result.
    QTimer::singleShot(0, QCoreApplication::instance(), [] {
        auto *timer = new QTimer(qApp);
        QObject::connect(timer, &QTimer::timeout, timer, [answered = false]() mutable {
            auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
            if (!box || !box->isVisible()) return;
            const QString expected = QStringLiteral("Allow read-only access for up to 30.0 seconds?\n"
                "Application: observation\nWindow: W5 observation window\nRoute: atspi\n"
                "Control requires separate confirmation for each input.");
            auto *yes = box->button(QMessageBox::Yes), *no = box->button(QMessageBox::No);
            if (answered || !ownedFixture() || box->textFormat() != Qt::PlainText || box->text() != expected ||
                box->windowTitle() != QStringLiteral("GXDE · Local desktop permission") || !yes || !no ||
                box->standardButtons() != (QMessageBox::Yes | QMessageBox::No) ||
                box->defaultButton() != no || box->escapeButton() != no || !yes->isEnabled()) {
                std::fputs("N06: refusing unexpected consent dialog\n", stderr);
                box->reject(); return;
            }
            answered = true;
            std::fputs("N06: one local read-only dialog confirmed by isolated fixture; not human approval\n", stderr);
            yes->click();
        });
        timer->start(15);
    });
}
} // namespace
int main(int argc, char **argv) {
    if (!privateRun(argc, argv)) return 64;
    qAddPreRoutine(watchPrivateDialog);
    return n06SupervisedMain(argc, argv);
}
