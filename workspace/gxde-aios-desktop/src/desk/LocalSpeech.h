#pragma once

#include <QObject>
#include <QString>
#include <QTimer>

class LocalSpeech : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool active READ active NOTIFY activeChanged)
    Q_PROPERTY(bool running READ running NOTIFY runningChanged)
    Q_PROPERTY(QString backend READ backend NOTIFY backendChanged)
    Q_PROPERTY(QString error READ error NOTIFY errorChanged)
public:
    explicit LocalSpeech(QObject *parent = nullptr);
    ~LocalSpeech() override;

    bool active() const { return m_state != State::Idle; }
    bool running() const { return m_state == State::Running; }
    QString backend() const;
    QString error() const { return m_error; }
    Q_INVOKABLE void refreshBackend();
    Q_INVOKABLE void start(const QString &text, int ratePercent);
    Q_INVOKABLE void stop();

signals:
    void activeChanged();
    void runningChanged();
    void backendChanged();
    void errorChanged();

private:
    class Utterance;
    enum class State { Idle, Starting, Running };
    static QString unavailableError();
    void launch();
    void finish(Utterance *utterance, const QString &error);
    void publish(State state, const QString &error);

    QTimer m_launch;
    Utterance *m_utterance = nullptr;
    QString m_program;
    QString m_error;
    QString m_pendingText;
    int m_pendingRate = 100;
    bool m_pendingChinese = false;
    bool m_flite = false;
    State m_state = State::Idle;
};
