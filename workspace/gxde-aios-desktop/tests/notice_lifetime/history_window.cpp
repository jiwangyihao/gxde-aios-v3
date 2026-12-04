// Private X11 test frontend. The pipe updates the displayed history; only a
// button click on that history may request an action, close or service change.
#include <QApplication>
#include <QHash>
#include <QLabel>
#include <QPushButton>
#include <QScreen>
#include <QSocketNotifier>
#include <QTimer>
#include <QVBoxLayout>
#include <cstdio>
#include <utility>
#include <unistd.h>

namespace {
bool privateNamespace(const char *outer, const char *path)
{
    char name[96];
    const auto n = ::readlink(path, name, sizeof name);
    const auto original = qgetenv(outer);
    return n > 0 && n < ssize_t(sizeof name) && !original.isEmpty() && original != QByteArrayView(name, n);
}

class HistoryWindow final : public QWidget {
public:
    HistoryWindow() : QWidget(nullptr, Qt::Tool | Qt::FramelessWindowHint | Qt::WindowStaysOnTopHint
                                       | Qt::WindowDoesNotAcceptFocus | Qt::BypassWindowManagerHint),
                      input(STDIN_FILENO, QSocketNotifier::Read, this)
    {
        setWindowTitle(QStringLiteral("W1 test-owned notification history"));
        setAttribute(Qt::WA_ShowWithoutActivating);
        setFixedSize(430, 380);
        const auto screen = QGuiApplication::primaryScreen()->availableGeometry();
        move(screen.right() + 1 - width() - 20, screen.top() + 40);
        layout = new QVBoxLayout(this);
        layout->setAlignment(Qt::AlignTop);
        label(QStringLiteral("Test-owned notification history"));
        auto *row = new QHBoxLayout;
        layout->addLayout(row);
        retire = button(row, "retire", "-", QStringLiteral("Retire current owner"));
        replace = button(row, "replace", "-", QStringLiteral("Start replacement owner"));
        replace->setEnabled(false);
        connect(replace, &QPushButton::clicked, replace, [this] { replace->setEnabled(false); });
        connect(&input, &QSocketNotifier::activated, this, [this] { readInput(); });
        show();
        QTimer::singleShot(0, this, [this] {
            reportGeometry();
            std::printf("ready %llu %s\n", static_cast<unsigned long long>(winId()), qVersion());
            std::fflush(stdout);
        });
    }

private:
    struct Control { QByteArray kind, key; QPushButton *widget; };
    QVBoxLayout *layout;
    QPushButton *retire, *replace;
    QSocketNotifier input;
    QByteArray pending;
    QList<Control> controls;
    QHash<QByteArray, QPushButton *> entries;

    void label(const QString &text)
    {
        auto *item = new QLabel(this);
        item->setTextFormat(Qt::PlainText);
        item->setText(text);
        layout->addWidget(item);
    }

    QPushButton *button(QHBoxLayout *row, const QByteArray &kind, const QByteArray &key, const QString &text)
    {
        auto *b = new QPushButton(text, this);
        b->setFocusPolicy(Qt::NoFocus);
        row->addWidget(b);
        controls.append({kind, key, b});
        connect(b, &QPushButton::clicked, this, [kind, key] {
            std::printf("click %s %s\n", kind.constData(), key.constData());
            std::fflush(stdout);
        });
        return b;
    }

    void reportGeometry()
    {
        layout->activate();
        for (const auto &c : std::as_const(controls)) {
            const auto point = c.widget->mapToGlobal(QPoint());
            std::printf("control %s %s %llu %d %d %d %d\n", c.kind.constData(), c.key.constData(),
                        static_cast<unsigned long long>(winId()), point.x(), point.y(),
                        c.widget->width(), c.widget->height());
        }
        std::fflush(stdout);
    }

    bool display(const QByteArray &line)
    {
        const auto parts = line.split(' ');
        if (parts.size() == 5 && parts[0] == "add" && !entries.contains(parts[1])) {
            label(QStringLiteral("%1 / native %2: %3").arg(QString::fromLatin1(parts[2]),
                  QString::fromLatin1(parts[3]), QString::fromUtf8(QByteArray::fromBase64(parts[4]))));
            auto *row = new QHBoxLayout;
            layout->addLayout(row);
            entries.insert(parts[1], button(row, "action", parts[1], QStringLiteral("Open original entry")));
            button(row, "close", parts[1], QStringLiteral("Close entry"));
        } else if (parts.size() == 2 && parts[0] == "retained" && entries.contains(parts[1])) {
            entries.value(parts[1])->setText(QStringLiteral("Deliver delayed original action"));
        } else if (line == "retired") {
            retire->setEnabled(false);
            replace->setEnabled(true);
        } else {
            return false;
        }
        QTimer::singleShot(0, this, &HistoryWindow::reportGeometry);
        return true;
    }

    void readInput()
    {
        char buf[4096];
        const auto n = ::read(STDIN_FILENO, buf, sizeof buf);
        if (n <= 0) { input.setEnabled(false); QCoreApplication::exit(n == 0 ? 0 : 2); return; }
        pending.append(buf, n);
        for (auto end = pending.indexOf('\n'); end >= 0; end = pending.indexOf('\n')) {
            if (!display(pending.first(end))) { input.setEnabled(false); QCoreApplication::exit(2); return; }
            pending.remove(0, end + 1);
        }
    }
};
} // namespace

int main(int argc, char **argv)
{
    if (argc != 1 || qgetenv("HOME") != "/tmp/g/HOME" || !qgetenv("DISPLAY").startsWith(':')
        || !qgetenv("WAYLAND_DISPLAY").isEmpty() || qgetenv("QT_QPA_PLATFORM") != "xcb"
        || !privateNamespace("W1_OUTER_NET", "/proc/self/ns/net") || !privateNamespace("W1_OUTER_MNT", "/proc/self/ns/mnt")) return 64;
    QApplication app(argc, argv);
    HistoryWindow window;
    return app.exec();
}
