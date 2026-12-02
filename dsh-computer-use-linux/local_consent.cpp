#include "local_consent.h"
#include <QMessageBox>

namespace gxde::platform::local {
const char *route(Channel c) { return c == Channel::Accessibility ? "atspi" : c == Channel::X11 ? "x11" : "portal"; }
QString displayText(QString s) {
    // Window titles and control labels are untrusted text, not dialog markup or button labels.
    for (auto &ch : s) if (ch.category() == QChar::Other_Control || ch.category() == QChar::Other_Format) ch = QChar::ReplacementCharacter;
    return s;
}
bool ask(const QString &message, const QString &detail) {
    QMessageBox dialog(QMessageBox::Question, QObject::tr("GXDE · Local desktop permission"), QString(),
                       QMessageBox::Yes | QMessageBox::No);
    dialog.setTextFormat(Qt::PlainText); dialog.setText(message); dialog.setDefaultButton(QMessageBox::No);
    dialog.setEscapeButton(QMessageBox::No); if (!detail.isEmpty()) dialog.setDetailedText(detail);
    return dialog.exec() == QMessageBox::Yes;
}
bool grant(const ComputerWindow &w, LeaseLevel level, int ttl) {
    return ask(QObject::tr("Allow %1 access for up to %2 seconds?\nApplication: %3\nWindow: %4\nRoute: %5\nControl requires separate confirmation for each input.")
        .arg(level == LeaseLevel::Control ? QObject::tr("control") : QObject::tr("read-only"))
        .arg(ttl / 1000., 0, 'f', 1).arg(displayText(w.application), displayText(w.title), route(w.channel)));
}
}
