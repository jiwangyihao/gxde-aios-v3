// Private negative-control windows only; never a product or balance substitute.
#include <QApplication>
#include <QAccessible>
#include <QByteArray>
#include <QDialog>
#include <QLabel>
#include <QPushButton>
#include <QSocketNotifier>
#include <QVBoxLayout>
#include <unistd.h>

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    QAccessible::setActive(true);
    app.setApplicationName(QStringLiteral("balance-refresh-fixture"));
    app.setQuitOnLastWindowClosed(false);
    if (argc != 2) return 2;
    const QByteArray mode(argv[1]);
    if (mode != "hidden" && mode != "ambiguous" && mode != "reparented") return 2;
    const auto value = qgetenv("GXDE_BALANCE_REFRESH_DECOY");
    if (value.isEmpty()) return 2;
    QDialog main;
    main.setWindowTitle(QStringLiteral("Refresh witness outside window"));
    QVBoxLayout outsideLayout(&main);
    QLabel outside(QString::fromUtf8(value), &main);
    outsideLayout.addWidget(&outside);
    main.setGeometry(80, 80, 600, 400);
    main.show();

    QDialog panel;
    panel.setWindowTitle(QStringLiteral("Refresh witness panel"));
    QVBoxLayout panelLayout(&panel);
    QPushButton first(QStringLiteral("Refresh extension"), &panel);
    QPushButton second(QStringLiteral("Refresh extension"), &panel);
    panelLayout.addWidget(&first);
    panelLayout.addWidget(&second);
    second.setVisible(mode == "ambiguous");
    panel.setGeometry(150, 150, 320, 180);
    int clicks = 0;
    QObject::connect(&first, &QPushButton::clicked, &app, [&] { ++clicks; });
    QObject::connect(&second, &QPushButton::clicked, &app, [&] { ++clicks; });

    QByteArray pending;
    QSocketNotifier input(STDIN_FILENO, QSocketNotifier::Read);
    QObject::connect(&input, &QSocketNotifier::activated, &app, [&] {
        char bytes[128];
        const auto count = ::read(STDIN_FILENO, bytes, sizeof(bytes));
        if (count <= 0) { input.setEnabled(false); app.quit(); return; }
        pending.append(bytes, count);
        if (pending.size() > 128) { app.exit(2); return; }
        qsizetype newline;
        while ((newline = pending.indexOf('\n')) >= 0) {
            const auto command = pending.left(newline);
            pending.remove(0, newline + 1);
            QByteArray reply("ok\n");
            if (command == "open") {
                panel.show(); panel.raise(); panel.activateWindow();
                panelLayout.activate();
            } else if (command == "hide") {
                panel.hide();
            } else if (command == "reparent") {
                first.setParent(&main);
                outsideLayout.addWidget(&first);
                first.show();
                outsideLayout.activate(); panelLayout.activate();
            } else if (command == "count") {
                reply = QByteArray::number(clicks) + '\n';
            } else if (command == "quit") {
                panel.hide(); main.hide(); app.quit();
            } else {
                app.exit(2); return;
            }
            if (::write(STDOUT_FILENO, reply.constData(), reply.size()) != reply.size()) {
                app.exit(3); return;
            }
        }
    });
    return app.exec();
}
