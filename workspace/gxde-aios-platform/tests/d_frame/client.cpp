#include <gxde_platform/theme.h>

#include <QBackingStore>
#include <QCoreApplication>
#include <QExposeEvent>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainter>
#include <QPlatformSurfaceEvent>
#include <QSocketNotifier>
#include <QTimer>
#include <cstdio>
#include <optional>
#include <unistd.h>

using namespace gxde::platform;

static void output(const QJsonObject &value)
{
    const QByteArray line = QJsonDocument(value).toJson(QJsonDocument::Compact) + '\n';
    std::fwrite(line.constData(), 1, size_t(line.size()), stdout);
    std::fflush(stdout);
}

static QString codeName(Code code)
{
    switch (code) {
    case Code::Ok: return QStringLiteral("Ok");
    case Code::Unsupported: return QStringLiteral("Unsupported");
    case Code::Denied: return QStringLiteral("Denied");
    case Code::Cancelled: return QStringLiteral("Cancelled");
    case Code::NotFound: return QStringLiteral("NotFound");
    case Code::Invalid: return QStringLiteral("Invalid");
    case Code::Busy: return QStringLiteral("Busy");
    case Code::Stopped: return QStringLiteral("Stopped");
    case Code::Failed: return QStringLiteral("Failed");
    }
    return QStringLiteral("Unknown");
}

class Client final : public QWindow {
public:
    explicit Client(bool control)
        : m_control(control), m_backing(this)
    {
        setSurfaceType(QSurface::RasterSurface);
        setFlags(Qt::Window);
        setTitle(control ? QStringLiteral("D-FRAME control") : QStringLiteral("D-FRAME target"));
        setGeometry(control ? QRect(760, 180, 440, 260) : QRect(90, 180, 440, 260));
        if (!control)
            m_effects = createWindowEffects();
    }

    QJsonObject snapshot(const QString &operation)
    {
        QJsonObject reply{{"op", operation}, {"role", m_control ? "control" : "target"},
                          {"pid", qint64(QCoreApplication::applicationPid())},
                          {"xid", handle() ? qint64(winId()) : 0},
                          {"generation", m_generation}, {"requests", m_requests},
                          {"surfaceEvents", m_surfaceEvents}};
        if (m_last)
            reply.insert("status", QJsonObject{{"code", codeName(m_last->code)}, {"message", m_last->message}});
        return reply;
    }

    void command(const QJsonObject &command)
    {
        const QString op = command.value("op").toString();
        if (op == "snapshot") {
            output(snapshot(op));
        } else if (op == "quit") {
            output(snapshot(op));
            QCoreApplication::quit();
        } else if (m_control) {
            output(QJsonObject{{"error", "Control never calls WindowEffects or recreates its surface"}});
        } else if (op == "set") {
            const QString scheme = command.value("scheme").toString();
            if (scheme == "light") m_scheme = DecorationScheme::Light;
            else if (scheme == "dark") m_scheme = DecorationScheme::Dark;
            else if (scheme == "follow") m_scheme = DecorationScheme::FollowSystem;
            else {
                output(QJsonObject{{"error", "Expected light, dark, or follow"}});
                return;
            }
            m_managed = true;
            apply("preference");
            output(snapshot(op));
        } else if (op == "recreate" && m_managed) {
            const qint64 previous = qint64(winId());
            hide();
            destroy();
            show();
            QTimer::singleShot(80, this, [this, previous, op] {
                auto reply = snapshot(op);
                reply.insert("previousXid", previous);
                output(reply);
            });
        } else {
            output(QJsonObject{{"error", "Unknown operation or recreation before a preference"}});
        }
    }

protected:
    bool event(QEvent *event) override
    {
        if (event->type() == QEvent::PlatformSurface) {
            const auto type = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType();
            if (type == QPlatformSurfaceEvent::SurfaceCreated) {
                ++m_generation;
                m_surfaceEvents.append(QJsonObject{{"event", "created"}, {"generation", m_generation}});
                if (m_managed) {
                    const int generation = m_generation;
                    QTimer::singleShot(0, this, [this, generation] {
                        if (handle() && generation == m_generation)
                            apply("surface-created");
                    });
                }
            } else {
                m_surfaceEvents.append(QJsonObject{{"event", "about-to-destroy"}, {"generation", m_generation}});
            }
        }
        return QWindow::event(event);
    }

    void exposeEvent(QExposeEvent *) override
    {
        if (!isExposed()) return;
        m_backing.resize(size());
        const QRegion region(QRect(QPoint(), size()));
        m_backing.beginPaint(region);
        {
            QPainter painter(m_backing.paintDevice());
            // Client area only. Native decoration pixels are supplied by the external WM.
            painter.fillRect(QRect(QPoint(), size()), QColor(18, 164, 186));
        }
        m_backing.endPaint();
        m_backing.flush(region);
    }

private:
    void apply(const char *reason)
    {
        m_last = m_effects->setDecorationScheme(*this, m_scheme);
        m_requests.append(QJsonObject{{"reason", reason}, {"generation", m_generation},
                                      {"scheme", int(m_scheme)}, {"code", codeName(m_last->code)}});
    }

    bool m_control;
    QBackingStore m_backing;
    std::unique_ptr<WindowEffects> m_effects;
    DecorationScheme m_scheme = DecorationScheme::FollowSystem;
    bool m_managed = false;
    int m_generation = 0;
    std::optional<Status> m_last;
    QJsonArray m_requests;
    QJsonArray m_surfaceEvents;
};

int main(int argc, char **argv)
{
    // Fail before constructing QGuiApplication: no accidental connection to a personal display.
    const QByteArray root = qgetenv("D_FRAME_OUT");
    if (root.isEmpty() || qgetenv("HOME") != root + "/home"
        || !qgetenv("DBUS_SESSION_BUS_ADDRESS").startsWith("unix:path=/run/d-frame/bus")
        || qgetenv("QT_QPA_PLATFORM") != "xcb" || !qgetenv("DISPLAY").startsWith(':')) {
        std::fputs("Use session.py's private namespace launcher.\n", stderr);
        return 2;
    }
    QGuiApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    const auto arguments = app.arguments();
    if (arguments.size() != 2 || (arguments[1] != "target" && arguments[1] != "control"))
        return 2;
    Client window(arguments[1] == "control");
    window.show();
    QTimer::singleShot(80, &window, [&] { output(window.snapshot("ready")); });

    QByteArray pending;
    QSocketNotifier input(STDIN_FILENO, QSocketNotifier::Read);
    QObject::connect(&input, &QSocketNotifier::activated, &app, [&] {
        char bytes[4096];
        const ssize_t count = ::read(STDIN_FILENO, bytes, sizeof(bytes));
        if (count <= 0) { app.quit(); return; }
        pending.append(bytes, qsizetype(count));
        qsizetype newline;
        while ((newline = pending.indexOf('\n')) >= 0) {
            const QByteArray line = pending.left(newline);
            pending.remove(0, newline + 1);
            QJsonParseError error;
            const auto document = QJsonDocument::fromJson(line, &error);
            if (error.error != QJsonParseError::NoError || !document.isObject())
                output(QJsonObject{{"error", "Expected one JSON object per line"}});
            else
                window.command(document.object());
        }
    });
    return app.exec();
}
