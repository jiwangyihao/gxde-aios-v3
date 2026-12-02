#pragma once

#include "status.h"
#include <QImage>
#include <QList>
#include <QObject>
#include <QRect>
#include <QStringList>
#include <QWindow>
#include <memory>

namespace gxde::platform {
// UI-thread interfaces. The host owns its QWindow; destroy the adapter before that window.
class IDragWatcher : public QObject {
    Q_OBJECT
public:
    virtual Status start() = 0;
    virtual void stop() = 0;
Q_SIGNALS:
    void dragStarted(const QStringList &mimeTypes); // empty if metadata isn't available
    void dragEnded();
    void dropped(const QString &id, bool accepted);
    void portalClosed();
    void fullscreenChanged(bool fullscreen);
};
class IOverlayWindow {
public:
    virtual ~IOverlayWindow() = default;
    // Global logical coordinates, never activate. The window must initially be hidden.
    virtual Status show(const QRect &geometry) = 0;
    virtual void hide() = 0;
};
struct TaskWindow { QString id, title, appId; bool active = false, minimized = false; };
class ITaskWindows : public QObject {
    Q_OBJECT
public:
    virtual Status list(QList<TaskWindow> &windows) = 0; // replaces output; IDs live only as long as their windows
    virtual Status activate(const QString &id) = 0; // only in response to a user choice
    virtual Status setMinimized(const QString &id, bool minimized) = 0;
    // Native live preview inside a host window (logical rect); empty id detaches. Unsupported on some platforms.
    virtual Status preview(const QString &id, QWindow &host, const QRect &rect) = 0;
Q_SIGNALS:
    void windowsChanged();
};
std::unique_ptr<IDragWatcher> createDragWatcher();
std::unique_ptr<IOverlayWindow> createOverlayWindow(QWindow &window);
std::unique_ptr<ITaskWindows> createTaskWindows();
} // namespace gxde::platform
