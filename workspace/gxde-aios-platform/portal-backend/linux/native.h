#pragma once

#include <gxde_platform/portal.h>
#include <QGuiApplication>
#include <QUuid>
#include <optional>

namespace gxde::platform::linuxportal {
inline bool isX11()
{
    const QString name = QGuiApplication::platformName();
    return name == QLatin1String("xcb") || name == QLatin1String("dxcb");
}
inline bool isWayland()
{
    return QGuiApplication::platformName().startsWith(QLatin1String("wayland"));
}

// A new backend or a new native handle lifetime must never recreate an old tile ID.
class TaskIds final {
public:
    explicit TaskIds(QStringView family)
        : prefix_(family.toString() + ':' + QUuid::createUuid().toString(QUuid::WithoutBraces) + ':') {}
    QString next() { return prefix_ + QString::number(++generation_); }
    Q_DISABLE_COPY_MOVE(TaskIds)
private:
    const QString prefix_;
    quint64 generation_ = 0;
};

// Preparation must not map or activate the caller-owned window.
class NativeOverlay : public IOverlayWindow {
public:
    virtual Status prepare(const QRect &geometry) = 0;
};

std::unique_ptr<IDragWatcher> x11Drag();
bool x11DragPopupStillActive(const IDragWatcher &watcher);
std::unique_ptr<ITaskWindows> x11Tasks();
// After list(): nullopt if the chooser cannot be identified safely; an empty
// token means its known XID is not among the backend's task windows.
std::optional<QString> x11GridHostId(ITaskWindows &tasks, const QWindow &host);
Status prepareGridDragSelection(ITaskWindows &tasks, QWindow *host, const QString &id);
std::unique_ptr<NativeOverlay> x11Overlay(QWindow &window);
#ifdef GXDE_PORTAL_WAYLAND
std::unique_ptr<IDragWatcher> waylandDrag();
std::unique_ptr<ITaskWindows> waylandTasks();
bool needsLocalDropFocus(ITaskWindows &tasks);
enum class DropGrant { None, Bounded, Gesture };
DropGrant waylandDropGrant(ITaskWindows &tasks, const QString &id);
void revokeWaylandDrop(ITaskWindows &tasks, const QString &id);
std::unique_ptr<NativeOverlay> waylandOverlay(QWindow &window);
#endif
} // namespace gxde::platform::linuxportal
