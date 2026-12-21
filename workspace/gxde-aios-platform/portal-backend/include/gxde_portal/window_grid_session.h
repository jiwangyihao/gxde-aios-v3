#pragma once

#include <gxde_platform/portal.h>
#include <QDrag>
#include <functional>

namespace gxde::platform {
// Run a local Portal drag with Escape cancellation across a grid focus handoff.
// Only the nested exec() lifetime owns the gesture, not a pending drop receipt.
Qt::DropAction execWindowGridDrag(QDrag &drag, Qt::DropActions actions, Qt::DropAction preferred);

// Text offers can be read before the drop. A read alone never proves delivery.
QMimeData *createGridTextMimeData();

// On stock Wayland a grid request may raise the receiver without giving it
// keyboard focus. If armed, finish the selection only after the local drag exits.
bool deferWindowGridFocus(ITaskWindows &tasks, QWindow *host, const QString &id,
                          std::function<void(bool)> finished);

// Optional Linux desktop consumer of ITaskWindows, not a new platform vtable.
// GUI thread only. The task backend must outlive the session. Construction and rows() are passive.
class WindowGridSession final {
public:
    explicit WindowGridSession(ITaskWindows &tasks);
    ~WindowGridSession();
    WindowGridSession(const WindowGridSession &) = delete;
    WindowGridSession &operator=(const WindowGridSession &) = delete;

    Status begin();
    // Keep the visible top-level chooser mapped. Without a native host identity,
    // take a passive snapshot: cancel changes nothing; only select() activates.
    Status begin(QWindow &selectionHost);
    // A snapshot ID selected by the user, never a title, row index, MIME or drop receipt.
    // A stale/non-member choice before restoration leaves the session open for cancel().
    Status select(const QString &id);
    Status cancel();
    bool active() const;
    // Reverse of native listing (X11: topmost first in an EWMH stacking list).
    // Last snapshot remains available for fade-out; inactive rows cannot be selected.
    const QList<TaskWindow> &rows() const;
private:
    struct State;
    std::shared_ptr<State> state_;
};
} // namespace gxde::platform
