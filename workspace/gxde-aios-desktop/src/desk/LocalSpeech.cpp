#include "LocalSpeech.h"

#include <QDir>
#include <QFile>
#include <QProcess>
#include <QProcessEnvironment>
#include <QStandardPaths>
#include <QStringList>
#include <QStringView>
#include <QTemporaryDir>
#include <utility>

namespace {
bool containsHan(QStringView text) {
    for (qsizetype i = 0; i < text.size(); ++i) {
        const QChar first = text.at(i);
        char32_t point = first.unicode();
        if (first.isHighSurrogate() && i + 1 < text.size() && text.at(i + 1).isLowSurrogate())
            point = QChar::surrogateToUcs4(first.unicode(), text.at(++i).unicode());
        if (QChar::script(point) == QChar::Script_Han) return true;
    }
    return false;
}
}

// Parentless so cancellation/destruction never waits for a child. Terminal signals
// reap it independently of LocalSpeech; text is erased immediately on cancellation.
class LocalSpeech::Utterance final : public QProcess {
public:
    explicit Utterance(bool taggedDiagnostics)
        : directory(QDir::temp().filePath(QStringLiteral("gxde-local-speech-XXXXXX"))),
          m_taggedDiagnostics(taggedDiagnostics) {
        setStandardInputFile(nullDevice());
        setStandardOutputFile(nullDevice());
        auto environment = QProcessEnvironment::systemEnvironment();
        environment.remove(QStringLiteral("FFREPORT"));
        environment.remove(QStringLiteral("AV_LOG_FORCE_COLOR"));
        environment.insert(QStringLiteral("AV_LOG_FORCE_NOCOLOR"), QStringLiteral("1"));
        setProcessEnvironment(environment);
        connect(this, &QProcess::readyReadStandardError, this, [this] { drainDiagnostics(); });
        connect(this, &QProcess::started, this, [this] {
            if (cancelled) kill(); // Includes cancellation while QProcess was still starting.
        });
        connect(this, &QProcess::errorOccurred, this, [this](QProcess::ProcessError error) {
            failed = true;
            if (error == QProcess::FailedToStart) {
                directory.remove();
                deleteLater();
            }
        });
        connect(this, &QProcess::finished, this, [this] {
            drainDiagnostics();
            directory.remove();
            deleteLater();
        });
    }

    bool prepare(const QString &text) {
        if (!directory.isValid()) return false;
        QFile file(directory.filePath(QStringLiteral("speech.txt")));
        if (!file.open(QIODevice::WriteOnly | QIODevice::NewOnly)
            || !file.setPermissions(QFileDevice::ReadOwner | QFileDevice::WriteOwner)) return false;
        const QByteArray utf8 = text.toUtf8();
        if (file.write(utf8) != utf8.size() || !file.flush()) return false;
        file.close();
        setWorkingDirectory(directory.path());
        return true;
    }

    void cancel() {
        cancelled = true;
        kill(); // SIGKILL on Linux: only this QProcess, never a process group or platform-wide stop.
        directory.remove();
    }

    bool cancelled = false;
    bool failed = false;

private:
    void drainDiagnostics() {
        const QByteArray diagnostic = readAllStandardError();
        if (failed || diagnostic.isEmpty()) return;
        if (!m_taggedDiagnostics) {
            // eSpeak can return zero after an audio write/drain failure. Its fixed
            // error prefix is distinct from nonfatal dictionary warnings.
            static constexpr char audioError[] = "error: ";
            for (char c : diagnostic) {
                if (c == '\n' || c == '\r') {
                    m_audioErrorPrefix = 0;
                } else if (m_audioErrorPrefix >= 0) {
                    if (c != audioError[m_audioErrorPrefix]) {
                        m_audioErrorPrefix = -1;
                    } else if (++m_audioErrorPrefix == 7) {
                        failed = true;
                        return;
                    }
                }
            }
            return;
        }
        // FFplay may return zero after an error. Match its explicit severity tags,
        // not native libraries' informational output (such as SDL's disk driver).
        // Retain only prefix lengths across reads, never diagnostic/input text.
        static constexpr char levels[][8] = {"[error]", "[fatal]", "[panic]"};
        for (char c : diagnostic) {
            for (int i = 0; i < 3; ++i) {
                int &prefix = m_levelPrefixes[i];
                prefix = c == levels[i][prefix] ? prefix + 1 : (c == '[' ? 1 : 0);
                if (prefix == 7) {
                    failed = true;
                    return;
                }
            }
        }
    }

    QTemporaryDir directory;
    const bool m_taggedDiagnostics;
    int m_levelPrefixes[3] = {};
    int m_audioErrorPrefix = 0;
};

LocalSpeech::LocalSpeech(QObject *parent) : QObject(parent) {
    m_launch.setSingleShot(true);
    m_launch.setInterval(0);
    connect(&m_launch, &QTimer::timeout, this, &LocalSpeech::launch);
    refreshBackend();
    if (m_program.isEmpty()) m_error = unavailableError();
}

QString LocalSpeech::backend() const {
    if (m_program.isEmpty()) return {};
    return m_flite ? tr("Flite（英语）") : QStringLiteral("eSpeak NG");
}

void LocalSpeech::refreshBackend() {
#ifdef Q_OS_LINUX
    QString program = QStandardPaths::findExecutable(QStringLiteral("espeak-ng"));
    const bool flite = program.isEmpty();
    if (flite) program = QStandardPaths::findExecutable(QStringLiteral("ffplay"));
    if (program == m_program) return;
    m_program = std::move(program);
    m_flite = flite && !m_program.isEmpty();
    emit backendChanged();
#endif
}

LocalSpeech::~LocalSpeech() {
    if (m_utterance) {
        disconnect(m_utterance, nullptr, this, nullptr);
        m_utterance->cancel();
    }
}

QString LocalSpeech::unavailableError() {
#ifdef Q_OS_LINUX
    return tr("未安装可用的本地语音引擎。请安装 eSpeak NG 或带 Flite 的 FFplay。");
#else
    return tr("此平台暂不支持本地朗读。");
#endif
}

void LocalSpeech::publish(State state, const QString &error) {
    const bool activeChangedValue = active() != (state != State::Idle);
    const bool runningChangedValue = running() != (state == State::Running);
    const bool errorChangedValue = m_error != error;
    m_state = state;
    m_error = error;
    // Set all state before notifying: a consumer may synchronously start or stop again.
    if (errorChangedValue) emit errorChanged();
    if (activeChangedValue) emit activeChanged();
    if (runningChangedValue) emit runningChanged();
}

void LocalSpeech::start(const QString &text, int ratePercent) {
    m_launch.stop();
    m_pendingText.clear();
    if (m_utterance) m_utterance->cancel();

    QString error;
    m_pendingChinese = containsHan(text);
    if (m_program.isEmpty()) {
        error = unavailableError();
    } else if (QStringView(text).trimmed().isEmpty()) {
        error = tr("没有可朗读的文字。");
    } else if (m_flite && m_pendingChinese) {
        error = tr("Flite 仅支持英语。请安装 eSpeak NG 以朗读中文。");
    } else {
        m_pendingText = text;
        m_pendingRate = qBound(50, ratePercent, 200);
        if (!m_utterance) m_launch.start();
    }
    publish(m_pendingText.isEmpty() ? State::Idle : State::Starting, error);
}

void LocalSpeech::stop() {
    m_launch.stop();
    m_pendingText.clear();
    if (m_utterance) m_utterance->cancel();
    publish(State::Idle, {});
}

void LocalSpeech::launch() {
    if (m_utterance || m_pendingText.isEmpty()) return;
    const QString text = std::exchange(m_pendingText, {});
    auto *utterance = new Utterance(m_flite);
    if (!utterance->prepare(text)) {
        delete utterance;
        publish(State::Idle, tr("无法准备本地朗读所需的私有文本。"));
        return;
    }
    m_utterance = utterance;
    connect(utterance, &QProcess::started, this, [this, utterance] {
        if (m_utterance == utterance && !utterance->cancelled) publish(State::Running, {});
    });
    connect(utterance, &QProcess::errorOccurred, this, [this, utterance](QProcess::ProcessError error) {
        if (error == QProcess::FailedToStart) {
            if (!utterance->cancelled) refreshBackend();
            finish(utterance, tr("无法启动所选本地语音引擎。请检查它是否仍已安装且可执行。"));
        }
    });
    connect(utterance, &QProcess::finished, this, [this, utterance](int code, QProcess::ExitStatus status) {
        const bool failed = utterance->failed || code != 0 || status != QProcess::NormalExit;
        finish(utterance, failed ? tr("朗读失败。请检查本地语音引擎和音频输出。") : QString());
    });

    QStringList arguments;
    if (m_flite) {
        arguments = {QStringLiteral("-hide_banner"), QStringLiteral("-loglevel"), QStringLiteral("level+error"),
                     QStringLiteral("-nostats"), QStringLiteral("-autoexit"), QStringLiteral("-nodisp"),
                     QStringLiteral("-vn"), QStringLiteral("-f"), QStringLiteral("lavfi"),
                     QStringLiteral("-i"), QStringLiteral("flite=textfile=speech.txt:voice=slt"),
                     QStringLiteral("-af"), QStringLiteral("atempo=") + QString::number(m_pendingRate / 100.0, 'f', 2)};
    } else {
        arguments = {QStringLiteral("-b"), QStringLiteral("1"),
                     QStringLiteral("-v"), m_pendingChinese ? QStringLiteral("cmn") : QStringLiteral("en"),
                     QStringLiteral("-s"), QString::number((175 * m_pendingRate + 50) / 100),
                     QStringLiteral("-f"), QStringLiteral("speech.txt")};
    }
    utterance->start(m_program, arguments);
}

void LocalSpeech::finish(Utterance *utterance, const QString &error) {
    if (m_utterance != utterance) return;
    m_utterance = nullptr;
    // A replacement starts only after the old process has exited. Cancelled or stale
    // callbacks cannot clear its active state or replace its error.
    if (!m_pendingText.isEmpty()) {
        m_launch.start();
    } else if (!utterance->cancelled) {
        publish(State::Idle, error);
    }
}
