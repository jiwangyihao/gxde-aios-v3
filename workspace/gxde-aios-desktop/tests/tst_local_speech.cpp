#include "AppEnvironment.h"
#include "PortalServiceFixture.h"
#include "UiImports.h"
#include "desk/LocalSpeech.h"

#include <QApplication>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QProcessEnvironment>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QScopeGuard>
#include <QRegularExpression>
#include <QSignalSpy>
#include <QStandardPaths>
#include <QTemporaryDir>
#include <QTest>
#include <array>
#include <cstdio>
#include <utility>

#ifdef Q_OS_LINUX
#include <unistd.h>
#endif

namespace {
QString testRoot() { return qEnvironmentVariable("GXDE_SPEECH_TEST_ROOT"); }

// Checked before QApplication, and again before either audio process starts.
// The runner supplies a fresh X server and bus inside private namespaces. SDL
// disk is mandatory, not a fallback; PATH cannot discover eSpeak or a wrapper.
QString safetyError()
{
#ifndef Q_OS_LINUX
    return QStringLiteral("The disk-audio proof requires Linux isolation.");
#else
    const QString root = testRoot();
    if (root.isEmpty() || QFileInfo(root).canonicalFilePath() != root
        || (QFileInfo(root).permissions() & (QFileDevice::ReadGroup | QFileDevice::WriteGroup
            | QFileDevice::ExeGroup | QFileDevice::ReadOther | QFileDevice::WriteOther | QFileDevice::ExeOther)))
        return QStringLiteral("A private, canonical test root is required.");
    for (const char *key : {"HOME", "USERPROFILE", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                           "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "TMPDIR",
                           "DSH_HOME", "DSH_AGENTS_HOME", "SDL_DISKAUDIOFILE"}) {
        const QString value = qEnvironmentVariable(key);
        if (!value.startsWith(root + u'/') || QDir::cleanPath(value) != value)
            return QStringLiteral("Every profile, temporary and audio path must be private.");
    }
    if (qgetenv("QT_QPA_PLATFORM") != "xcb" || !qgetenv("DISPLAY").startsWith(':')
        || qgetenv("XDG_CURRENT_DESKTOP") != "GXDE-F044-PRIVATE"
        || qgetenv("SDL_AUDIODRIVER") != "disk" || qgetenv("SDL_VIDEODRIVER") != "dummy"
        || qgetenv("SDL_DISKAUDIODELAY") != "20" || QFileInfo::exists(QStringLiteral("/dev/snd")))
        return QStringLiteral("Private X11 and device-free SDL disk routing are mandatory.");
    const auto environment = QProcessEnvironment::systemEnvironment();
    for (const QString &key : environment.keys()) {
        if (key.startsWith(QStringLiteral("PULSE_")) || key.startsWith(QStringLiteral("PIPEWIRE_"))
            || key.startsWith(QStringLiteral("JACK_")) || key == QStringLiteral("AUDIODEV")
            || key == QStringLiteral("ALSA_CONFIG_PATH") || key == QStringLiteral("WAYLAND_DISPLAY")
            || key == QStringLiteral("LD_PRELOAD"))
            return QStringLiteral("An inherited audio, display or preload override is forbidden.");
    }
    for (const auto &entry : {std::pair{"net", "GXDE_SPEECH_OUTER_NET"},
                              std::pair{"mnt", "GXDE_SPEECH_OUTER_MNT"},
                              std::pair{"pid", "GXDE_SPEECH_OUTER_PID"}}) {
        std::array<char, 128> target{};
        const QByteArray path = QByteArrayLiteral("/proc/self/ns/") + entry.first;
        const auto size = ::readlink(path.constData(), target.data(), target.size());
        const QByteArray outer = qgetenv(entry.second);
        if (size <= 0 || outer.isEmpty() || QByteArray(target.data(), size) == outer)
            return QStringLiteral("The runner must isolate network, mount and PID namespaces.");
    }
    const QString bin = root + QStringLiteral("/bin");
    const QFileInfo link(bin + QStringLiteral("/ffplay"));
    const QString real = qEnvironmentVariable("GXDE_SPEECH_TEST_FFPLAY");
    if (qEnvironmentVariable("PATH") != bin
        || QDir(bin).entryList(QDir::AllEntries | QDir::Hidden | QDir::System | QDir::NoDotAndDotDot)
            != QStringList{QStringLiteral("ffplay")}
        || !link.isSymLink() || !link.isExecutable() || link.canonicalFilePath() != real
        || !real.startsWith(QStringLiteral("/usr/"))
        || !QStandardPaths::findExecutable(QStringLiteral("espeak-ng")).isEmpty()
        || QStandardPaths::findExecutable(QStringLiteral("ffplay")) != link.absoluteFilePath())
        return QStringLiteral("PATH must contain only the symlink to installed FFplay.");
    QFile executable(real);
    if (!executable.open(QIODevice::ReadOnly) || executable.read(4) != QByteArray("\x7f" "ELF", 4))
        return QStringLiteral("The selected engine must be the installed ELF executable, not a script.");
    return {};
#endif
}

template<typename Predicate>
QQuickItem *findItem(QQuickItem *root, const Predicate &matches)
{
    if (matches(root)) return root;
    for (auto *child : root->childItems()) {
        if (auto *found = findItem(child, matches)) return found;
    }
    return nullptr;
}

QQuickItem *namedItem(QQuickWindow *window, const QString &name)
{
    return findItem(window->contentItem(), [&name](QQuickItem *item) { return item->objectName() == name; });
}

bool click(QQuickItem *item)
{
    if (!item || !item->isVisible() || !item->isEnabled() || !item->window()
        || item->width() <= 0 || item->height() <= 0) return false;
    auto *window = item->window();
    const auto point = item->mapToScene(item->boundingRect().center()).toPoint();
    if (!QRect(QPoint(), window->size()).contains(point)) return false;
    QTest::mouseClick(window, Qt::LeftButton, Qt::NoModifier, point);
    return true;
}

bool pressSpace(QQuickItem *item)
{
    if (!item || !item->isVisible() || !item->isEnabled() || !item->window()) return false;
    item->forceActiveFocus(Qt::TabFocusReason);
    if (!QTest::qWaitFor([&] { return item->hasActiveFocus(); }, 1000)) return false;
    QTest::keyClick(item->window(), Qt::Key_Space);
    return true;
}

qint64 byteCount(const QString &path)
{
    const QFileInfo file(path);
    return file.exists() ? file.size() : 0;
}

// Inspect only newly written PCM, bounded to 64 KiB. Growing zero-filled SDL
// buffers alone are not evidence that either engine generated audible samples.
qint64 nonzeroBytes(const QString &path, qint64 begin, qint64 end)
{
    if (end <= begin) return 0;
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly) || !file.seek(qMax(begin, end - 65536))) return -1;
    qint64 nonzero = 0;
    std::array<char, 4096> buffer{};
    while (file.pos() < end) {
        const auto size = file.read(buffer.data(), qMin<qint64>(buffer.size(), end - file.pos()));
        if (size <= 0) return -1;
        for (qint64 i = 0; i < size; ++i) nonzero += buffer[i] != 0;
    }
    return nonzero;
}

struct Sample {
    qint64 ms = 0, owned = 0, control = 0, ownedNonzero = 0, controlNonzero = 0;
};

Sample sample(const QString &phase, const QString &owned, const QString &control,
              const QElapsedTimer &clock, const Sample &previous = {})
{
    Sample value{clock.elapsed(), byteCount(owned), byteCount(control)};
    value.ownedNonzero = nonzeroBytes(owned, previous.owned, value.owned);
    value.controlNonzero = nonzeroBytes(control, previous.control, value.control);
    const QJsonObject fields{{"case", QString::fromLatin1(QTest::currentDataTag())}, {"phase", phase},
        {"elapsed_ms", value.ms}, {"owned_bytes", value.owned}, {"control_bytes", value.control},
        {"owned_nonzero_bytes", value.ownedNonzero}, {"control_nonzero_bytes", value.controlNonzero}};
    qInfo().noquote() << "F044_AUDIO" << QJsonDocument(fields).toJson(QJsonDocument::Compact);
    return value;
}

class ReferenceStream {
public:
    bool start(const QString &path)
    {
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.insert(QStringLiteral("SDL_DISKAUDIOFILE"), path);
        process.setProcessEnvironment(environment);
        process.setStandardInputFile(QProcess::nullDevice());
        process.setStandardOutputFile(QProcess::nullDevice());
        process.start(testRoot() + QStringLiteral("/bin/ffplay"),
            {QStringLiteral("-hide_banner"), QStringLiteral("-loglevel"), QStringLiteral("error"),
             QStringLiteral("-nostats"), QStringLiteral("-nodisp"), QStringLiteral("-autoexit"),
             QStringLiteral("-f"), QStringLiteral("lavfi"), QStringLiteral("-i"),
             QStringLiteral("sine=frequency=440:sample_rate=16000")});
        started = process.waitForStarted(2000);
        return started;
    }
    bool running() const { return process.state() == QProcess::Running; }
    bool join()
    {
        if (joined) return true;
        if (process.state() != QProcess::NotRunning) {
            process.terminate();
            if (!process.waitForFinished(2000)) {
                process.kill();
                if (!process.waitForFinished(2000)) return false;
            }
        }
        joined = true;
        qInfo().noquote() << "F044_REFERENCE"
                         << QJsonDocument(QJsonObject{{"case", QString::fromLatin1(QTest::currentDataTag())},
                                {"started", started}, {"reaped", true}}).toJson(QJsonDocument::Compact);
        return true;
    }
    ~ReferenceStream()
    {
        if (!join()) qFatal("Could not reap the owned reference audio process");
    }
private:
    QProcess process;
    bool started = false, joined = false;
};
}

class LocalSpeechTest final : public QObject {
    Q_OBJECT
private slots:
    void initTestCase()
    {
        QVERIFY2(safetyError().isEmpty(), qPrintable(safetyError()));
        // Metadata-only invocation: no input, audio device, or speech start.
        QProcess filters;
        filters.setStandardInputFile(QProcess::nullDevice());
        filters.start(testRoot() + QStringLiteral("/bin/ffplay"),
                      {QStringLiteral("-hide_banner"), QStringLiteral("-filters")});
        QVERIFY2(filters.waitForFinished(3000), "Installed FFplay filter discovery did not finish");
        QCOMPARE(filters.exitStatus(), QProcess::NormalExit);
        QCOMPARE(filters.exitCode(), 0);
        const QString listing = QString::fromUtf8(filters.readAllStandardOutput());
        if (!listing.contains(QRegularExpression(QStringLiteral("^\\s*\\S+\\s+flite\\s"),
                                                  QRegularExpression::MultilineOption)))
            QSKIP("The installed FFplay genuinely lacks the Flite source filter");
    }

    void missingEngineNeverReportsRunning()
    {
        QTemporaryDir bin(testRoot() + QStringLiteral("/discovery-XXXXXX"));
        QVERIFY(bin.isValid());
        const auto executable = bin.filePath(QStringLiteral("ffplay"));
        QVERIFY(QFile::link(qEnvironmentVariable("GXDE_SPEECH_TEST_FFPLAY"), executable));
        const auto oldPath = qgetenv("PATH");
        const auto restorePath = qScopeGuard([oldPath] { qputenv("PATH", oldPath); });
        QVERIFY(qputenv("PATH", QFile::encodeName(bin.path())));

        LocalSpeech voice;
        QVERIFY(!voice.backend().isEmpty());
        QSignalSpy running(&voice, &LocalSpeech::runningChanged);
        QVERIFY(QFile::remove(executable)); // Only the test-owned discovery link.
        voice.start(QStringLiteral("Short local note."), 100);
        QVERIFY(voice.active()); // Can still be cancelled before the queued launch.
        QVERIFY(!voice.running());
        QTRY_VERIFY(!voice.active());
        QCOMPARE(running.count(), 0);
        QVERIFY(voice.backend().isEmpty());
        QVERIFY(!voice.error().isEmpty());
    }

    void portalStopsOnlyOwnedOutput_data()
    {
        QTest::addColumn<QString>("edge");
        QTest::addColumn<int>("source");
        QTest::newRow("stop-button") << QStringLiteral("stop") << 0;
        QTest::newRow("close-button") << QStringLiteral("close") << 1;
        QTest::newRow("escape-cancel") << QStringLiteral("escape") << 0;
        QTest::newRow("host-add") << QStringLiteral("host-add") << 1;
        QTest::newRow("host-select") << QStringLiteral("host-select") << 0;
        QTest::newRow("different-item") << QStringLiteral("item") << 1;
        QTest::newRow("portal-hide") << QStringLiteral("hide") << 0;
        QTest::newRow("transport-offline") << QStringLiteral("offline") << 1;
    }

    void portalStopsOnlyOwnedOutput()
    {
        QFETCH(QString, edge);
        QFETCH(int, source);
        const QString directory = testRoot() + QStringLiteral("/case-") + QString::fromLatin1(QTest::currentDataTag());
        QVERIFY(QDir().mkpath(directory));
        for (const char *key : {"XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"}) {
            const QString path = directory + u'/' + QString::fromLatin1(key);
            QVERIFY(QDir().mkpath(path));
            qputenv(key, path.toUtf8());
        }
        const QString owned = directory + QStringLiteral("/owned.pcm");
        const QString control = directory + QStringLiteral("/control.pcm");
        QVERIFY(!QFileInfo::exists(owned) && !QFileInfo::exists(control));
        qputenv("SDL_DISKAUDIOFILE", owned.toUtf8());
        QVERIFY2(safetyError().isEmpty(), qPrintable(safetyError()));

        auto stagingHost = PortalTest::acquire(directory);
        auto shell = createShellHost();
        AppEnvironment app(*shell);
        QVERIFY(app.load());
        app.transport.login(stagingHost->url); // The real private DSH/Portal service, never a fake transport.
        QVERIFY(QTest::qWaitFor([&] { return app.desk.portalReady(); }, 6000));
        const QStringList originals{
            QStringLiteral("Amber foxes cross the quiet meadow. This is the first synthetic English reading. ").repeated(40),
            QStringLiteral("Blue birds circle the sunny garden. This is a different synthetic English reading. ").repeated(40)};
        const auto ids = PortalTest::stage(app.desk, {
            QVariantMap{{QStringLiteral("text"), originals[0]}, {QStringLiteral("mime"), QStringLiteral("text/plain")}},
            QVariantMap{{QStringLiteral("text"), originals[1]}, {QStringLiteral("mime"), QStringLiteral("text/plain")}}});
        QCOMPARE(ids.size(), 2);
        QVERIFY(ids[0] != ids[1]);
        QVERIFY(originals[0] != originals[1]);
        for (int i = 0; i != 2; ++i) QCOMPARE(app.desk.item(ids[i]).value(QStringLiteral("text")).toString(), originals[i]);

        if (edge == QStringLiteral("host-select")) {
            app.chatHosts.add();
            QCOMPARE(app.chatHosts.currentIndex(), 1);
            app.chatHosts.select(0);
        }
        auto *portal = app.qml.rootObjects().first()->findChild<QQuickWindow *>(QStringLiteral("portalWindow"));
        QVERIFY(portal);
        app.activate(QStringLiteral("portal"));
        QVERIFY(QTest::qWaitForWindowExposed(portal));
        // Select one real row, then activate the existing action using real key input.
        QQuickItem *row = nullptr;
        QVERIFY(QTest::qWaitFor([&] { return (row = namedItem(portal, QStringLiteral("deskItem_") + ids[source])); }));
        QVERIFY(click(row));
        QTRY_COMPARE(portal->property("currentId").toString(), ids[source]);
        QQuickItem *speak = nullptr;
        QVERIFY(QTest::qWaitFor([&] {
            speak = findItem(portal->contentItem(), [](QQuickItem *item) {
                return item->property("actionId").toString() == QStringLiteral("speak");
            });
            return speak && speak->isEnabled();
        }));
        QSignalSpy requested(&app.desk, &DeskStore::speechRequested);
        QVERIFY(requested.isValid());
        QVERIFY(pressSpace(speak));
        QTRY_COMPARE(requested.size(), 1);
        QCOMPARE(requested.first().at(0).toString(), ids[source]);
        QCOMPARE(requested.first().at(1).toString(), originals[source]);
        QVERIFY(!requested.first().at(2).toBool());
        auto *dialog = portal->findChild<QObject *>(QStringLiteral("portalSpeechDialog"));
        QVERIFY(dialog);
        QTRY_VERIFY(dialog->property("visible").toBool());
        QTRY_VERIFY(dialog->property("opened").toBool());
        QVERIFY(!dialog->property("modal").toBool());
        auto *voice = qobject_cast<LocalSpeech *>(dialog->property("voice").value<QObject *>());
        QVERIFY(voice);
        QVERIFY(voice->backend().startsWith(QStringLiteral("Flite")));
        QVERIFY(!voice->active());
        QVERIFY(voice->error().isEmpty());
        QVERIFY2(safetyError().isEmpty(), qPrintable(safetyError()));
        qInfo().noquote() << "F044_ROUTE" << QJsonDocument(QJsonObject{
            {"case", QString::fromLatin1(QTest::currentDataTag())}, {"backend", voice->backend()},
            {"audio_driver", QStringLiteral("disk")}, {"source_slot", source},
            {"source_utf16_units", qint64(originals[source].size())}, {"truncated", false}}).toJson(QJsonDocument::Compact);

        QVERIFY(!QFileInfo::exists(owned));
        ReferenceStream reference;
        QVERIFY(reference.start(control));
        QElapsedTimer clock;
        clock.start();
        QQuickItem *start = nullptr;
        QVERIFY(QTest::qWaitFor([&] { return (start = namedItem(portal, QStringLiteral("portalSpeechStart"))); }));
        QVERIFY(click(start));
        QVERIFY(QTest::qWaitFor([&] { return byteCount(owned) > 0 && byteCount(control) > 0; }, 6000));
        const auto first = sample(QStringLiteral("first-audio"), owned, control, clock);
        QTest::qWait(500);
        const auto playing = sample(QStringLiteral("playing"), owned, control, clock, first);
        QVERIFY(playing.owned > first.owned && playing.control > first.control);
        QVERIFY(playing.ownedNonzero > 0 && playing.controlNonzero > 0);
        QVERIFY(voice->active());
        QVERIFY(voice->error().isEmpty());
        QVERIFY(reference.running());

        // These are the real user cancellation and public desktop-selection paths.
        if (edge == QStringLiteral("stop")) {
            QVERIFY(click(namedItem(portal, QStringLiteral("portalSpeechStop"))));
        } else if (edge == QStringLiteral("close")) {
            QVERIFY(click(namedItem(portal, QStringLiteral("portalSpeechClose"))));
        } else if (edge == QStringLiteral("escape")) {
            auto *close = namedItem(portal, QStringLiteral("portalSpeechClose"));
            QVERIFY(close);
            close->forceActiveFocus(Qt::TabFocusReason);
            QTest::keyClick(portal, Qt::Key_Escape);
        } else if (edge == QStringLiteral("host-add")) {
            app.chatHosts.add();
            QCOMPARE(app.chatHosts.currentIndex(), 1);
        } else if (edge == QStringLiteral("host-select")) {
            app.chatHosts.select(1);
            QCOMPARE(app.chatHosts.currentIndex(), 1);
        } else if (edge == QStringLiteral("item")) {
            // Keyboard activation avoids an outside-click popup dismissal masking
            // the selection-change cancellation connection.
            QVERIFY(pressSpace(namedItem(portal, QStringLiteral("deskSelection_") + ids[1 - source])));
            QTRY_COMPARE(portal->property("currentId").toString(), ids[1 - source]);
        } else if (edge == QStringLiteral("hide")) {
            portal->hide();
            QVERIFY(!portal->isVisible());
        } else {
            QCOMPARE(edge, QStringLiteral("offline"));
            app.transport.logout();
            QTRY_VERIFY(!app.desk.portalReady());
        }
        const auto cancelled = sample(QStringLiteral("cancel-edge"), owned, control, clock, playing);
        QVERIFY(QTest::qWaitFor([&] { return !voice->active(); }, 2000));
        if (edge == QStringLiteral("stop")) QTRY_VERIFY(dialog->property("visible").toBool());
        else QTRY_VERIFY(!dialog->property("visible").toBool());
        QTest::qWait(300); // Allow buffered output and process-exit delivery to settle.
        const auto settled = sample(QStringLiteral("settled"), owned, control, clock, cancelled);
        QVERIFY2(settled.owned >= playing.owned, "The owned audio sink disappeared or was truncated during cancellation");
        QTest::qWait(600);
        const auto after = sample(QStringLiteral("after-stop"), owned, control, clock, settled);
        QTest::qWait(400);
        const auto later = sample(QStringLiteral("still-stopped"), owned, control, clock, after);
        QCOMPARE(after.owned, settled.owned);
        QCOMPARE(later.owned, settled.owned);
        QVERIFY(after.control > settled.control && later.control > after.control);
        QVERIFY(after.controlNonzero > 0 && later.controlNonzero > 0);
        QVERIFY(reference.running());
        QVERIFY(!voice->active());
        if (edge == QStringLiteral("offline")) {
            app.transport.login(stagingHost->url);
            QVERIFY(QTest::qWaitFor([&] { return app.desk.portalReady(); }, 6000));
            for (const QString &id : ids) QVERIFY(PortalTest::prepare(app.desk, id));
            QVERIFY(!voice->active());
            QCOMPARE(byteCount(owned), settled.owned);
        }
        for (int i = 0; i != 2; ++i) QCOMPARE(app.desk.item(ids[i]).value(QStringLiteral("text")).toString(), originals[i]);
        QVERIFY(reference.join());
    }

    void cleanup()
    {
        // Deliver terminal QProcess/deferred-delete events after any early assertion.
        QTest::qWait(50);
    }
};

int main(int argc, char **argv)
{
    const QString error = safetyError();
    if (!error.isEmpty()) {
        std::fprintf(stderr, "F044 safety refusal: %s\n", qPrintable(error));
        return 2;
    }
    QApplication app(argc, argv);
    QCoreApplication::setOrganizationName(QStringLiteral("GXDE-Test"));
    QCoreApplication::setApplicationName(QStringLiteral("local-speech"));
    QGuiApplication::setQuitOnLastWindowClosed(false);
    QQuickStyle::setStyle(QStringLiteral("Fusion"));
    LocalSpeechTest test;
    return QTest::qExec(&test, argc, argv);
}

#include "tst_local_speech.moc"
