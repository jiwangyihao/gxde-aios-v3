#include "../local_stop_gate.h"

#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QProcess>
#include <QTemporaryDir>
#include <QTest>
#include <atomic>
#include <csignal>
#include <sys/resource.h>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>

using gxde::platform::detail::LocalStopGate;

namespace {
class Profile final {
public:
    Profile() {
        if (!temporary_.isValid()) return;
        ready_ = QDir().mkdir(root() + "/home");
        qputenv("HOME", QFile::encodeName(root() + "/home"));
        qputenv("XDG_STATE_HOME", QFile::encodeName(stateHome()));
    }
    ~Profile() {
        if (hadHome_) qputenv("HOME", oldHome_); else qunsetenv("HOME");
        if (hadState_) qputenv("XDG_STATE_HOME", oldState_); else qunsetenv("XDG_STATE_HOME");
    }
    bool valid() const { return temporary_.isValid() && ready_; }
    QString root() const { return temporary_.path(); }
    QString stateHome() const { return root() + "/state"; }
    QString directory() const { return stateHome() + "/gxde-computer-use"; }
    QString journal() const { return directory() + "/stop.journal"; }
private:
    QTemporaryDir temporary_{QDir::tempPath() + "/gxde-local-stop-XXXXXX"};
    const bool hadHome_ = qEnvironmentVariableIsSet("HOME");
    const bool hadState_ = qEnvironmentVariableIsSet("XDG_STATE_HOME");
    const QByteArray oldHome_ = qgetenv("HOME");
    const QByteArray oldState_ = qgetenv("XDG_STATE_HOME");
    bool ready_ = false;
};

bool child(const Profile &profile, const QString &action) {
    QProcess process;
    process.start(QCoreApplication::applicationFilePath(), {"--gate-child", action, profile.root()});
    if (!process.waitForFinished(5000)) {
        qWarning() << action << process.errorString();
        return false;
    }
    if (process.exitStatus() != QProcess::NormalExit || process.exitCode() != 0) {
        qWarning() << action << process.exitCode() << process.readAllStandardError();
        return false;
    }
    return true;
}

bool permissions(const QString &path, mode_t mode) {
    return ::chmod(QFile::encodeName(path).constData(), mode) == 0;
}

bool symlink(const QString &target, const QString &path) {
    return ::symlink(QFile::encodeName(target).constData(), QFile::encodeName(path).constData()) == 0;
}

int childMain(const QString &action, const QString &root) {
    // Child modes never inherit a real user's state/home. The parent passes only
    // its private QTemporaryDir; accidental standalone child invocation is refused.
    const QFileInfo info(root);
    if (!info.isDir() || info.isSymLink() || !info.fileName().startsWith("gxde-local-stop-")
        || info.ownerId() != ::getuid()) return 90;
    qputenv("HOME", QFile::encodeName(root + "/home"));
    if (action == "fallback-blocked") qunsetenv("XDG_STATE_HOME");
    else qputenv("XDG_STATE_HOME", QFile::encodeName(root + "/state"));
    const bool racing = action == "race-open" || action == "race-trip";
    if (racing) {
        char command;
        if (::write(STDOUT_FILENO, "ready\n", 6) != 6 || ::read(STDIN_FILENO, &command, 1) != 1) return 11;
    }
    LocalStopGate gate;
    if (action == "unusable") return !gate.valid() && gate.blocked() ? 0 : 1;
    if (!gate.valid()) return 2;
    if (action == "race-open") {
        char command;
        if (::read(STDIN_FILENO, &command, 1) != 1) return 12;
        return gate.valid() && gate.blocked() ? 0 : 13;
    }
    if (action == "clear") return !gate.blocked() ? 0 : 3;
    if (action == "blocked" || action == "fallback-blocked") return gate.blocked() ? 0 : 4;
    if (action == "trip" || action == "race-trip") return gate.trip() && gate.blocked() ? 0 : 5;
    if (action == "reset") return gate.blocked() && gate.reset() && gate.blocked() ? 0 : 6;
    if (action == "write-failure") {
        // Deterministic append failure confined to this child and private journal.
        // The failed stop must poison, not leave the old clear record usable.
        if (std::signal(SIGXFSZ, SIG_IGN) == SIG_ERR) return 7;
        const struct rlimit limit{0, 0};
        if (::setrlimit(RLIMIT_FSIZE, &limit) != 0) return 8;
        return !gate.trip() && gate.blocked() && !gate.valid() ? 0 : 9;
    }
    return 10;
}
} // namespace

class LocalStopGateTests : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void healthyInitialProfile() {
        Profile profile;
        QVERIFY(profile.valid());
        LocalStopGate gate;
        QVERIFY(gate.valid());
        QVERIFY(!gate.blocked());
        QVERIFY(child(profile, "clear"));
    }

    void independentProcessCanStopBeforeAnyHelper() {
        Profile profile;
        QVERIFY(profile.valid());
        QVERIFY(child(profile, "trip"));
        LocalStopGate relaunched;
        QVERIFY(relaunched.valid());
        QVERIFY(relaunched.blocked());
        QVERIFY(child(profile, "blocked"));
    }

    void concurrentFirstOpenCannotPublishClearAfterStop() {
        for (int iteration = 0; iteration < 4; ++iteration) {
            Profile profile;
            QVERIFY(profile.valid());
            QProcess opener, stopper;
            opener.start(QCoreApplication::applicationFilePath(), {"--gate-child", "race-open", profile.root()});
            stopper.start(QCoreApplication::applicationFilePath(), {"--gate-child", "race-trip", profile.root()});
            QVERIFY(opener.waitForReadyRead(5000));
            QCOMPARE(opener.readLine(), QByteArray("ready\n"));
            QVERIFY(stopper.waitForReadyRead(5000));
            QCOMPARE(stopper.readLine(), QByteArray("ready\n"));
            // Both processes are waiting before their first LocalStopGate. They
            // race to publish one profile, and neither may see partial state.
            QCOMPARE(opener.write("g", 1), qint64(1));
            QVERIFY(opener.bytesToWrite() == 0 || opener.waitForBytesWritten(5000));
            QCOMPARE(stopper.write("g", 1), qint64(1));
            QVERIFY(stopper.bytesToWrite() == 0 || stopper.waitForBytesWritten(5000));
            QVERIFY(stopper.waitForFinished(5000));
            QCOMPARE(stopper.exitStatus(), QProcess::NormalExit);
            QCOMPARE(stopper.exitCode(), 0);
            // The provider must be blocked after the completed independent stop,
            // regardless of which constructor won the initial publication.
            QCOMPARE(opener.write("c", 1), qint64(1));
            QVERIFY(opener.bytesToWrite() == 0 || opener.waitForBytesWritten(5000));
            QVERIFY(opener.waitForFinished(5000));
            QCOMPARE(opener.exitStatus(), QProcess::NormalExit);
            QCOMPARE(opener.exitCode(), 0);
            QVERIFY(child(profile, "blocked"));
        }
    }

    void immediateResetCannotRevivePendingOrOldGrants() {
        Profile profile;
        QVERIFY(profile.valid());
        LocalStopGate pending;
        QVERIFY(pending.valid());
        QVERIFY(!pending.blocked());
        QVERIFY(child(profile, "trip"));
        LocalStopGate duringStop;
        QVERIFY(duringStop.valid());
        // Do not poll either gate between the stop and the independent reset.
        QVERIFY(child(profile, "reset"));
        QVERIFY(pending.blocked());
        QVERIFY(duringStop.blocked());
        QVERIFY(!pending.reset());
        QVERIFY(!duringStop.reset());
        LocalStopGate fresh;
        QVERIFY(fresh.valid());
        QVERIFY(!fresh.blocked());
        QVERIFY(child(profile, "clear"));
    }

    void staleConfirmationCannotClearRepeatedOrNewerStop() {
        Profile profile;
        QVERIFY(profile.valid());
        LocalStopGate oldProvider;
        QVERIFY(oldProvider.trip());
        LocalStopGate confirmation;
        QVERIFY(confirmation.valid());
        QVERIFY(confirmation.blocked());
        // Even another stop while already stopped invalidates the confirmation.
        QVERIFY(oldProvider.trip());
        QVERIFY(!confirmation.reset());
        LocalStopGate latest;
        QVERIFY(latest.blocked());
        QVERIFY(latest.reset());
        QVERIFY(latest.blocked());
        QVERIFY(oldProvider.trip()); // An old instance still stops the new generation.
        QVERIFY(!confirmation.reset());
        QVERIFY(child(profile, "blocked"));
    }

    void simultaneousThreadStopAlwaysWinsOverReset() {
        Profile profile;
        QVERIFY(profile.valid());
        LocalStopGate stopper;
        QVERIFY(stopper.trip());
        for (int iteration = 0; iteration < 4; ++iteration) {
            LocalStopGate confirmation;
            QVERIFY(confirmation.valid());
            QVERIFY(confirmation.blocked());
            std::atomic_bool start{false};
            bool tripped = false;
            std::thread resetter([&] {
                while (!start.load()) std::this_thread::yield();
                confirmation.reset();
            });
            std::thread stopThread([&] {
                while (!start.load()) std::this_thread::yield();
                tripped = confirmation.trip();
            });
            start.store(true);
            resetter.join();
            stopThread.join();
            QVERIFY(tripped);
            LocalStopGate after;
            QVERIFY(after.valid());
            QVERIFY(after.blocked());
            QVERIFY(confirmation.blocked());
        }
    }

    void standardStateHomeFallback() {
        Profile profile;
        QVERIFY(profile.valid());
        qunsetenv("XDG_STATE_HOME");
        LocalStopGate gate;
        QVERIFY(gate.valid());
        QVERIFY(!gate.blocked());
        QVERIFY(gate.trip());
        QVERIFY(child(profile, "fallback-blocked"));
        // The XDG specification ignores non-absolute environment paths.
        qputenv("XDG_STATE_HOME", "relative-path-is-not-a-state-home");
        LocalStopGate confirmation;
        QVERIFY(confirmation.valid());
        QVERIFY(confirmation.blocked());
        QVERIFY(confirmation.reset());
        LocalStopGate fresh;
        QVERIFY(fresh.valid());
        QVERIFY(!fresh.blocked());
    }

    void rejectsUnsafeState_data() {
        QTest::addColumn<QString>("fault");
        for (const char *fault : {"home-symlink", "home-permissions", "directory-symlink", "directory-permissions",
                                  "file-symlink", "file-permissions", "hardlink", "missing", "empty", "partial", "corrupt", "fifo"})
            QTest::newRow(fault) << QString::fromLatin1(fault);
    }

    void rejectsUnsafeState() {
        QFETCH(QString, fault);
        Profile profile;
        QVERIFY(profile.valid());
        QString protectedTarget;
        QByteArray protectedContents;
        if (fault == "home-symlink") {
            const QString target = profile.root() + "/real-state";
            QVERIFY(QDir().mkdir(target));
            QVERIFY(symlink(target, profile.stateHome()));
        } else if (fault == "home-permissions") {
            QVERIFY(QDir().mkdir(profile.stateHome()));
            QVERIFY(permissions(profile.stateHome(), 0777));
        } else {
            {
                LocalStopGate seed;
                QVERIFY(seed.valid());
                QVERIFY(!seed.blocked());
            }
            if (fault == "directory-symlink") {
                const QString saved = profile.root() + "/saved-state";
                QVERIFY(QDir().rename(profile.directory(), saved));
                QVERIFY(symlink(saved, profile.directory()));
            } else if (fault == "directory-permissions") {
                QVERIFY(permissions(profile.directory(), 0777));
            } else if (fault == "file-symlink") {
                protectedTarget = profile.root() + "/saved-journal";
                QVERIFY(QFile::rename(profile.journal(), protectedTarget));
                QFile saved(protectedTarget);
                QVERIFY(saved.open(QIODevice::ReadOnly));
                protectedContents = saved.readAll();
                QVERIFY(symlink(protectedTarget, profile.journal()));
            } else if (fault == "file-permissions") {
                QVERIFY(permissions(profile.journal(), 0644));
            } else if (fault == "hardlink") {
                QVERIFY(::link(QFile::encodeName(profile.journal()).constData(),
                               QFile::encodeName(profile.root() + "/extra-link").constData()) == 0);
            } else if (fault == "missing" || fault == "fifo") {
                QVERIFY(QFile::remove(profile.journal()));
                if (fault == "fifo") QVERIFY(::mkfifo(QFile::encodeName(profile.journal()).constData(), 0600) == 0);
            } else {
                QFile file(profile.journal());
                if (fault == "empty") {
                    QVERIFY(file.open(QIODevice::WriteOnly));
                } else if (fault == "partial") {
                    QVERIFY(file.open(QIODevice::Append));
                    QCOMPARE(file.write("x", 1), qint64(1));
                } else {
                    QVERIFY(file.open(QIODevice::ReadWrite));
                    QCOMPARE(file.write("broken", 6), qint64(6));
                }
            }
        }
        LocalStopGate unsafe;
        QVERIFY(!unsafe.valid());
        QVERIFY(unsafe.blocked());
        QVERIFY(!unsafe.trip());
        QVERIFY(!unsafe.reset());
        if (fault == "missing") QVERIFY(!QFileInfo::exists(profile.journal()));
        if (!protectedTarget.isEmpty()) {
            QFile saved(protectedTarget);
            QVERIFY(saved.open(QIODevice::ReadOnly));
            QCOMPARE(saved.readAll(), protectedContents);
        }
    }

    void replacingTheJournalInvalidatesAnOpenGate() {
        Profile profile;
        QVERIFY(profile.valid());
        LocalStopGate pending;
        QVERIFY(pending.valid());
        QVERIFY(!pending.blocked());
        const QString saved = profile.root() + "/old-journal";
        QVERIFY(QFile::rename(profile.journal(), saved));
        QVERIFY(QFile::copy(saved, profile.journal()));
        QVERIFY(permissions(profile.journal(), 0600));
        QVERIFY(pending.blocked());
        QVERIFY(!pending.valid());
        QVERIFY(!pending.trip());
    }

    void ioFailureDoesNotLeaveAHealthyClearProfile() {
        Profile profile;
        QVERIFY(profile.valid());
        LocalStopGate pending;
        QVERIFY(pending.valid());
        QVERIFY(!pending.blocked());
        QVERIFY(child(profile, "write-failure"));
        QVERIFY(pending.blocked());
        QVERIFY(!pending.valid());
        QVERIFY(!pending.reset());
        QVERIFY(child(profile, "unusable"));
    }
};

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    const auto args = app.arguments();
    if (args.size() == 4 && args[1] == "--gate-child") return childMain(args[2], args[3]);
    LocalStopGateTests tests;
    return QTest::qExec(&tests, argc, argv);
}
#include "local_stop_gate.moc"
