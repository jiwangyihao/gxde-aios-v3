#include "safety_window.h"
#include "local_stop_gate.h"
#include <QApplication>
#include <QDialog>
#include <QLabel>
#include <QMessageBox>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>

namespace gxde::platform::local {
int runSafetyWindow(QApplication &app)
{
    QDialog window;
    window.setWindowTitle(QObject::tr("GXDE desktop access safety"));
    auto *layout = new QVBoxLayout(&window);
    QLabel status;
    status.setObjectName(QStringLiteral("desktopAccessSafetyState"));
    status.setWordWrap(true);
    status.setTextFormat(Qt::PlainText);
    layout->addWidget(&status);
    QPushButton stop(QObject::tr("Stop desktop access"));
    QPushButton reset(QObject::tr("Reset stopped access…"));
    stop.setObjectName(QStringLiteral("stopDesktopAccess"));
    reset.setObjectName(QStringLiteral("resetDesktopAccess"));
    stop.setDefault(true);
    reset.setAutoDefault(false);
    layout->addWidget(&stop);
    layout->addWidget(&reset);
    const auto refresh = [&] {
        // An open safety window must also reflect another local window or --stop.
        detail::LocalStopGate snapshot;
        const bool blocked = snapshot.blocked();
        status.setText(!snapshot.valid() ? QObject::tr("Safety storage unavailable. Desktop access is blocked.")
            : blocked ? QObject::tr("Desktop access is stopped. Existing permissions cannot be restored.")
                      : QObject::tr("Desktop access may be requested. This is not permission to access any window."));
        reset.setEnabled(snapshot.valid() && blocked);
    };
    QObject::connect(&stop, &QPushButton::clicked, &window, [&] {
        detail::LocalStopGate gate;
        const bool saved = gate.trip();
        refresh();
        if (!saved) QMessageBox::warning(&window, window.windowTitle(), QObject::tr("Could not save the emergency stop. Check local safety storage."));
    });
    QObject::connect(&reset, &QPushButton::clicked, &window, [&] {
        // Confirmation belongs to exactly the stopped generation the user saw.
        detail::LocalStopGate gate;
        if (!gate.valid() || !gate.blocked()) { refresh(); return; }
        if (QMessageBox::question(&window, window.windowTitle(),
                QObject::tr("Allow new requests for desktop access? Old sessions stay stopped. Each new window needs a fresh local grant."),
                QMessageBox::Yes | QMessageBox::No, QMessageBox::No) == QMessageBox::Yes && !gate.reset())
            QMessageBox::warning(&window, window.windowTitle(), QObject::tr("The safety state changed or could not be saved. No permissions were restored."));
        refresh();
    });
    QTimer poll;
    QObject::connect(&poll, &QTimer::timeout, &window, refresh);
    poll.start(500);
    refresh();
    window.show();
    return app.exec();
}
} // namespace gxde::platform::local
