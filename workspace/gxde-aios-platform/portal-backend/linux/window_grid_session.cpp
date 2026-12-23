#include <gxde_portal/window_grid_session.h>
#include "native.h"
#ifdef GXDE_PORTAL_LAYERSHELL
#include <LayerShellQt/Window>
#endif
#include <QDBusConnectionInterface>
#include <QDBusReply>
#include <QDeadlineTimer>
#include <QEventLoop>
#include <QPointer>
#include <QScopedValueRollback>
#include <QSet>
#include <QTimer>
#include <algorithm>
#include <utility>

namespace gxde::platform {
namespace {
Status busy() { return {Code::Busy, QStringLiteral("A window-grid transition is in progress")}; }
Status gone() { return {Code::NotFound, QStringLiteral("The selected grid window is no longer available")}; }
Status unavailable() { return {Code::Unsupported, QStringLiteral("The task-window backend is unavailable")}; }
Status cancelled() { return {Code::Cancelled, QStringLiteral("The window grid was cancelled")}; }
Status fallbackAllowed() {
    auto bus = QDBusConnection::sessionBus();
    if (!bus.isConnected()) return {Code::Unsupported, QStringLiteral("Cannot establish that the compositor Portal is absent")};
    const auto registered = bus.interface()->isServiceRegistered(QStringLiteral("org.gxde.Portal"));
    if (!registered.isValid()) return {Code::Failed, registered.error().message()};
    if (registered.value()) return {Code::Busy, QStringLiteral("The compositor owns org.gxde.Portal; do not replace it with a grid")};
    return {};
}
bool containsId(const QList<TaskWindow> &windows, const QString &id) {
    return std::any_of(windows.cbegin(), windows.cend(), [&](const auto &w){ return w.id == id; });
}
}

struct WindowGridSession::State {
    explicit State(ITaskWindows &backend) : tasks(&backend) {}
    QPointer<ITaskWindows> tasks;
    QList<TaskWindow> rows;
    QSet<QString> members;
    QString previous;
    QPointer<QWindow> selectionHost;
    bool passive = false;
    bool active = false, ready = false, working = false, cancelRequested = false;

    QEventLoop *focusWait = nullptr;

    // WM requests are asynchronous. In particular, mapping an already mapped
    // window before its iconify request was processed is NOT an undo operation.
    template<class Predicate> Status observe(QList<TaskWindow> &live, Predicate reached, const QString &failure,
                                             const QString &focusId = {}) {
        if (!tasks) return unavailable();
        QEventLoop loop;
        QScopedValueRollback<QEventLoop *> waiting(focusWait, focusId.isEmpty() ? nullptr : &loop);
        QTimer timeout;
        timeout.setSingleShot(true);
        QObject::connect(tasks, &ITaskWindows::windowsChanged, &loop, &QEventLoop::quit, Qt::QueuedConnection);
        QObject::connect(tasks, &QObject::destroyed, &loop, &QEventLoop::quit);
        QObject::connect(&timeout, &QTimer::timeout, &loop, &QEventLoop::quit);
        QDeadlineTimer deadline(1200, Qt::PreciseTimer);
        timeout.setTimerType(Qt::PreciseTimer);
        timeout.start(1200);
        bool deferred = false;
#ifdef GXDE_PORTAL_WAYLAND
        QDeadlineTimer limit(12000, Qt::PreciseTimer);
#endif
        for (;;) {
            if (!tasks) return unavailable();
            if (auto s = tasks->list(live); !s) return s;
            if (focusWait && cancelRequested) return cancelled();
#ifdef GXDE_PORTAL_WAYLAND
            // A v2 compositor owns the gesture lifetime and bounds offer completion
            // after release. Older grants still have an absolute expiry.
            if (focusWait) {
                const auto grant = linuxportal::waylandDropGrant(*tasks, focusId);
                const bool pending = grant != linuxportal::DropGrant::None;
                if (grant == linuxportal::DropGrant::Gesture)
                    limit = QDeadlineTimer(QDeadlineTimer::Forever);
                if (limit.hasExpired()) return {Code::Failed, failure};
                if (pending != deferred) {
                    deferred = pending;
                    deadline = pending ? limit : std::min(limit, QDeadlineTimer(1200, Qt::PreciseTimer));
                    if (deadline.isForever()) timeout.stop();
                    else timeout.start(int(deadline.remainingTime()));
                }
            }
#endif
            if (!deferred && reached(live)) return {};
            if (deadline.hasExpired()) return {Code::Failed, failure};
            // A button press can end the grant before its release delivers cancel.
            loop.exec(focusWait ? QEventLoop::AllEvents : QEventLoop::ExcludeUserInputEvents);
        }
    }
    Status settled(QList<TaskWindow> &live, bool minimized) {
        return observe(live, [&](const auto &windows) {
            return std::none_of(windows.cbegin(), windows.cend(), [&](const auto &w){
                return members.contains(w.id) && w.minimized != minimized;
            });
        }, minimized ? QStringLiteral("Window manager did not confirm grid minimization")
                     : QStringLiteral("Window manager did not confirm grid restoration"));
    }
    Status activateConfirmed(const QString &id, QList<TaskWindow> &live) {
        if (auto s = tasks->activate(id); !s) return s;
        const auto focus = observe(live, [&](const auto &windows){
            auto w = std::find_if(windows.cbegin(), windows.cend(), [&](const auto &item){ return item.id == id; });
            return w == windows.cend() || w->active;
        }, QStringLiteral("Window manager did not confirm focus on the requested window"), passive ? id : QString{});
#ifdef GXDE_PORTAL_WAYLAND
        if (passive && tasks) linuxportal::revokeWaylandDrop(*tasks, id);
#endif
        if (!focus) return focus;
        return containsId(live, id) ? Status{} : gone();
    }
    void close() {
        active = ready = false;
        members.clear();
    }
    Status restore(QString front, bool selection) {
        if (passive && !selection) { close(); return {}; } // No requests to undo, including focus.
        if (!tasks) return unavailable();
        if (selection && !members.contains(front)) return gone();
        QList<TaskWindow> live;
        if (auto s = tasks->list(live); !s) { ready = false; return s; }
        if (selection && !containsId(live, front)) return gone();
        if (selection) {
            if (auto s = linuxportal::prepareGridDragSelection(*tasks, selectionHost, front); !s) return s;
        }
        if (passive) {
            const auto chosen = cancelRequested ? cancelled() : activateConfirmed(front, live);
            if (chosen.code != Code::NotFound || cancelRequested) close();
            return chosen;
        }
        ready = false; // If restoration fails, only cancel/cleanup may retry this snapshot.

        Status firstError;
        // The snapshot is top-first. Deiconify peers bottom-first; request
        // explicit activation only for the front, never for every visible row.
        auto unminimize = [&](const QString &id) {
            auto s = tasks->setMinimized(id, false);
            if (!s && s.code != Code::NotFound && firstError) firstError = s;
        };
        for (auto it = rows.crbegin(); it != rows.crend(); ++it)
            if (members.contains(it->id) && it->id != front) unminimize(it->id);
        if (members.contains(front)) unminimize(front);
        if (auto s = settled(live, false); !s) return firstError ? s : firstError;
        // All surviving snapshot windows are back. No newly opened or previously
        // minimized window has received any request. Missing focus is not guessed.
        if (cancelRequested) { front = previous; selection = false; }
        close();
        if (front.isEmpty() || !containsId(live, front)) return selection ? gone() : firstError;
        if (auto s = activateConfirmed(front, live); !s && (selection || s.code != Code::NotFound)) return s;
        return firstError;
    }
    Status begin(QWindow *host) {
        if (working) return busy();
        if (active) return ready && (!host || host == selectionHost) ? Status{} : busy();
        QScopedValueRollback<bool> guard(working, true);
        cancelRequested = false; rows.clear(); members.clear(); previous.clear();
        selectionHost = host;
        if (!tasks) return unavailable();
        if (auto s = fallbackAllowed(); !s) return s;
        QList<TaskWindow> live;
        if (auto s = tasks->list(live); !s) return s;
        if (cancelRequested || (host && (!selectionHost || !selectionHost->isVisible() || selectionHost->visibility() == QWindow::Minimized)))
            return cancelled();
        const auto hostId = host ? linuxportal::x11GridHostId(*tasks, *selectionHost) : std::nullopt;
        passive = host && !hostId;
#ifdef GXDE_PORTAL_LAYERSHELL
        // A layer surface cannot be a foreign toplevel, so minimizing the
        // snapshot cannot hide the chooser. Keep the passive gesture path
        // for compositors that own drop focus and for ordinary xdg windows.
        if (passive && linuxportal::needsLocalDropFocus(*tasks)) {
            const auto *layer = host->findChild<LayerShellQt::Window *>(Qt::FindDirectChildrenOnly);
            if (layer && layer->layer() == LayerShellQt::Window::LayerOverlay)
                passive = false;
        }
#endif
        for (const auto &w : std::as_const(live)) {
            if (w.active && !w.minimized) { previous = w.id; break; }
        }
        Status admission;
        for (const auto &w : std::as_const(live)) {
            if (w.minimized || (hostId && w.id == *hostId)) continue;
            if (!passive) {
                auto s = tasks->setMinimized(w.id, true);
                if (s.code == Code::NotFound) continue; // closed during admission
                if (!s) { admission = s; break; }
            }
            rows.append(w); members.insert(w.id);
            if (cancelRequested) break;
        }
        std::reverse(rows.begin(), rows.end());
        if (rows.isEmpty()) return admission ? Status{Code::NotFound, QStringLiteral("There are no expanded task windows")} : admission;
        active = true;
        if (passive) { ready = true; return {}; }
        const auto hidden = settled(live, true);
        if (!admission || !hidden || cancelRequested) {
            const auto undone = restore(previous, false);
            if (!undone) return undone; // keep a still-unrestored snapshot available for cancel
            rows.clear();
            if (!admission) return admission;
            if (!hidden) return hidden;
            return {Code::Cancelled, QStringLiteral("The grid was cancelled during admission")};
        }
        QSet<QString> surviving;
        for (const auto &w : std::as_const(live)) if (members.contains(w.id)) surviving.insert(w.id);
        rows.removeIf([&](const TaskWindow &w){ return !surviving.contains(w.id); });
        members = std::move(surviving);
        if (members.isEmpty()) { active = false; return gone(); }
        ready = true;
        return {};
    }
    Status finish(const QString &id, bool selection) {
        if (working) {
            if (!selection) cancelRequested = true;
            if (cancelRequested && focusWait) focusWait->quit();
            return busy();
        }
        if (!active) return selection ? gone() : Status{};
        if (selection && !ready) return busy();
        QScopedValueRollback<bool> guard(working, true);
        cancelRequested = false;
        return restore(selection ? id : previous, selection);
    }
};

WindowGridSession::WindowGridSession(ITaskWindows &tasks) : state_(std::make_shared<State>(tasks)) {}
// A WM acknowledgement may dispatch a host teardown during begin(). Keep
// State alive until the outer transition has rolled back its own requests.
WindowGridSession::~WindowGridSession() {
    const auto restored = state_->finish({}, false);
    if (!restored && restored.code != Code::Busy)
        qWarning().noquote() << "Window grid could not complete teardown:" << restored.message;
}
Status WindowGridSession::begin() { auto state = state_; return state->begin(nullptr); }
Status WindowGridSession::begin(QWindow &host) { auto state = state_; return state->begin(&host); }
Status WindowGridSession::select(const QString &id) { auto state = state_; return state->finish(id, true); }
Status WindowGridSession::cancel() { auto state = state_; return state->finish({}, false); }
bool WindowGridSession::active() const { return state_->active; }
const QList<TaskWindow> &WindowGridSession::rows() const { return state_->rows; }
} // namespace gxde::platform
