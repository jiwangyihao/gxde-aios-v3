#include <gxde_platform/portal.h>

#include <windows.h>
#include "../../native/dwm.h"
#include <shellapi.h>
#include <shobjidl.h>
#include <shellscalingapi.h>
#include <propkey.h>
#include <propvarutil.h>

#include <QAbstractNativeEventFilter>
#include <QGuiApplication>
#include <QHash>
#include <QPlatformSurfaceEvent>
#include <QPointer>
#include <QThread>
#include <QUuid>
#include <algorithm>
#include <cmath>
#include <map>
#include <utility>
#include <vector>

namespace gxde::platform {
namespace {

Status guiStatus()
{
    auto *app = qobject_cast<QGuiApplication *>(QCoreApplication::instance());
    if (!app || QThread::currentThread() != app->thread())
        return {Code::Invalid, QStringLiteral("The portal requires the GUI thread.")};
    if (QGuiApplication::platformName() != QStringLiteral("windows"))
        return {Code::Unsupported, QStringLiteral("The Windows Qt platform plugin is required.")};
    return {};
}

Status winError(const QString &operation, DWORD error = GetLastError())
{
    Code code = Code::Failed;
    if (error == ERROR_ACCESS_DENIED || error == ERROR_PRIVILEGE_NOT_HELD) code = Code::Denied;
    else if (error == ERROR_INVALID_WINDOW_HANDLE) code = Code::NotFound;
    else if (error == ERROR_NOT_SUPPORTED || error == ERROR_CALL_NOT_IMPLEMENTED) code = Code::Unsupported;
    return {code, operation + QStringLiteral(" (Windows error %1).").arg(error)};
}

Status dwmError(const QString &operation, HRESULT error)
{
    if (SUCCEEDED(error)) return {};
    Code code = Code::Failed;
    if (error == E_ACCESSDENIED) code = Code::Denied;
    else if (error == detail::dwmCompositionDisabled || error == E_NOTIMPL) code = Code::Unsupported;
    else if (error == E_INVALIDARG) code = Code::Invalid;
    return {code, operation + QStringLiteral(" (HRESULT 0x%1).").arg(quint32(error), 8, 16, QLatin1Char('0'))};
}

QString desktopName(HDESK desktop)
{
    DWORD size = 0;
    GetUserObjectInformationW(desktop, UOI_NAME, nullptr, 0, &size);
    if (!size) return {};
    std::vector<wchar_t> buffer(size / sizeof(wchar_t) + 1);
    if (!GetUserObjectInformationW(desktop, UOI_NAME, buffer.data(), size, &size)) return {};
    return QString::fromWCharArray(buffer.data());
}

Status inputDesktopStatus()
{
    HDESK input = OpenInputDesktop(0, FALSE, DESKTOP_READOBJECTS);
    if (!input) return winError(QStringLiteral("Cannot access the interactive desktop"));
    const QString inputName = desktopName(input);
    CloseDesktop(input);
    const QString ownName = desktopName(GetThreadDesktop(GetCurrentThreadId()));
    if (inputName.isEmpty() || ownName.isEmpty())
        return {Code::Denied, QStringLiteral("Cannot identify the interactive desktop.")};
    if (inputName != ownName)
        return {Code::Denied, QStringLiteral("The application is not on the active input desktop.")};
    return {};
}

// Do not change process-wide DPI awareness owned by Qt. Native rectangles below
// are physical pixels, scoped to the duration of the Win32 call sequence.
class PhysicalCoordinates final {
public:
    PhysicalCoordinates() : previous_(SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) {}
    ~PhysicalCoordinates() { if (previous_) SetThreadDpiAwarenessContext(previous_); }
    bool valid() const { return previous_ != nullptr; }
private:
    DPI_AWARENESS_CONTEXT previous_;
};

class NativeEventSink {
public:
    virtual ~NativeEventSink() = default;
    virtual void nativeEvent(DWORD event, HWND window) = 0;
};

class NativeEvents final {
public:
    static NativeEvents &instance() { static NativeEvents events; return events; }
    Status add(NativeEventSink *sink) {
        if (std::find(sinks_.begin(), sinks_.end(), sink) != sinks_.end()) return {};
        if (sinks_.empty()) {
            const std::pair<DWORD, DWORD> ranges[] = {
                {EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND},
                {EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND},
                {EVENT_SYSTEM_DESKTOPSWITCH, EVENT_SYSTEM_DESKTOPSWITCH},
                {EVENT_OBJECT_CREATE, EVENT_OBJECT_NAMECHANGE}};
            for (const auto &range : ranges) {
                HWINEVENTHOOK hook = SetWinEventHook(range.first, range.second, nullptr, callback,
                                                     0, 0, WINEVENT_OUTOFCONTEXT);
                if (!hook) {
                    const auto status = winError(QStringLiteral("Cannot subscribe to native window events"));
                    for (HWINEVENTHOOK previous : hooks_) UnhookWinEvent(previous);
                    hooks_.clear();
                    return status;
                }
                hooks_.push_back(hook);
            }
        }
        sinks_.push_back(sink);
        return {};
    }
    void remove(NativeEventSink *sink) {
        sinks_.erase(std::remove(sinks_.begin(), sinks_.end(), sink), sinks_.end());
        if (sinks_.empty()) {
            for (HWINEVENTHOOK hook : hooks_) UnhookWinEvent(hook);
            hooks_.clear();
        }
    }
private:
    static void CALLBACK callback(HWINEVENTHOOK, DWORD event, HWND window,
                                  LONG object, LONG child, DWORD, DWORD) {
        if (event >= EVENT_OBJECT_CREATE && (object != OBJID_WINDOW || child != CHILDID_SELF)) return;
        // Callbacks only invalidate caches / enqueue Qt notifications; user code is
        // never invoked inside a WinEvent or low-level mouse hook.
        for (NativeEventSink *sink : instance().sinks_) sink->nativeEvent(event, window);
    }
    std::vector<NativeEventSink *> sinks_;
    std::vector<HWINEVENTHOOK> hooks_;
};

class MouseSink {
public:
    virtual ~MouseSink() = default;
    virtual void mouseEvent(WPARAM message, const MSLLHOOKSTRUCT &event) = 0;
};

class MouseHook final {
public:
    static MouseHook &instance() { static MouseHook hook; return hook; }
    Status add(MouseSink *sink) {
        if (std::find(sinks_.begin(), sinks_.end(), sink) != sinks_.end()) return {};
        if (sinks_.empty()) {
            HMODULE module = nullptr;
            if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                                   reinterpret_cast<LPCWSTR>(&callback), &module))
                return winError(QStringLiteral("Cannot locate the mouse-hook module"));
            hook_ = SetWindowsHookExW(WH_MOUSE_LL, callback, module, 0);
            if (!hook_) return winError(QStringLiteral("Windows refused the mouse-only hook"));
        }
        sinks_.push_back(sink);
        return {};
    }
    void remove(MouseSink *sink) {
        sinks_.erase(std::remove(sinks_.begin(), sinks_.end(), sink), sinks_.end());
        if (sinks_.empty() && hook_) { UnhookWindowsHookEx(hook_); hook_ = nullptr; }
    }
private:
    static LRESULT CALLBACK callback(int code, WPARAM message, LPARAM data) {
        if (code == HC_ACTION)
            for (MouseSink *sink : instance().sinks_)
                sink->mouseEvent(message, *reinterpret_cast<const MSLLHOOKSTRUCT *>(data));
        return CallNextHookEx(nullptr, code, message, data);
    }
    HHOOK hook_ = nullptr;
    std::vector<MouseSink *> sinks_;
};

class WindowsDragWatcher final : public IDragWatcher, private MouseSink, private NativeEventSink {
public:
    ~WindowsDragWatcher() override { stop(); }
    Status start() override {
        if (auto status = guiStatus(); !status) return status;
        if (running_) return {};
        if (auto status = inputDesktopStatus(); !status) return status;
        if (auto status = NativeEvents::instance().add(this); !status) return status;
        if (auto status = MouseHook::instance().add(this); !status) {
            NativeEvents::instance().remove(this);
            return status;
        }
        ++generation_;
        running_ = true;
        queueFullscreen();
        return {};
    }
    void stop() override {
        ++generation_;
        if (running_) {
            MouseHook::instance().remove(this);
            NativeEvents::instance().remove(this);
        }
        running_ = false;
        button_ = 0;
        dragging_ = false;
        fullscreenKnown_ = false;
        if (announcedDrag_) { announcedDrag_ = false; Q_EMIT dragEnded(); }
    }
private:
    void mouseEvent(WPARAM message, const MSLLHOOKSTRUCT &event) override {
        int down = 0, up = 0;
        switch (message) {
        case WM_LBUTTONDOWN: down = 1; break;
        case WM_RBUTTONDOWN: down = 2; break;
        case WM_MBUTTONDOWN: down = 3; break;
        case WM_XBUTTONDOWN: down = HIWORD(event.mouseData) == XBUTTON1 ? 4 : 5; break;
        case WM_LBUTTONUP: up = 1; break;
        case WM_RBUTTONUP: up = 2; break;
        case WM_MBUTTONUP: up = 3; break;
        case WM_XBUTTONUP: up = HIWORD(event.mouseData) == XBUTTON1 ? 4 : 5; break;
        default: break;
        }
        if (down && !button_) {
            button_ = down;
            origin_ = event.pt;
            UINT xDpi = USER_DEFAULT_SCREEN_DPI, yDpi = USER_DEFAULT_SCREEN_DPI;
            const HMONITOR monitor = MonitorFromPoint(event.pt, MONITOR_DEFAULTTONEAREST);
            if (FAILED(GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &xDpi, &yDpi))) {
                const HWND underPointer = WindowFromPoint(event.pt);
                const UINT dpi = underPointer ? GetDpiForWindow(underPointer) : GetDpiForSystem();
                if (dpi) xDpi = yDpi = dpi;
            }
            thresholdX_ = std::max(1, GetSystemMetricsForDpi(SM_CXDRAG, xDpi) / 2);
            thresholdY_ = std::max(1, GetSystemMetricsForDpi(SM_CYDRAG, yDpi) / 2);
        } else if (up && up == button_) {
            button_ = 0;
            if (dragging_) { dragging_ = false; queueDrag(false); }
        } else if (message == WM_MOUSEMOVE && button_ && !dragging_) {
            if (std::abs(qint64(event.pt.x) - origin_.x) > thresholdX_
                || std::abs(qint64(event.pt.y) - origin_.y) > thresholdY_) {
                dragging_ = true;
                queueDrag(true);
            }
        }
    }
    void queueDrag(bool dragging) {
        const quint64 generation = generation_;
        QMetaObject::invokeMethod(this, [this, generation, dragging] {
            if (!running_ || generation_ != generation || announcedDrag_ == dragging) return;
            announcedDrag_ = dragging;
            // A mouse hook cannot know OLE data formats or the drop target's result.
            if (dragging) Q_EMIT dragStarted(QStringList{});
            else Q_EMIT dragEnded();
        }, Qt::QueuedConnection);
    }
    void nativeEvent(DWORD event, HWND window) override {
        if (event == EVENT_SYSTEM_DESKTOPSWITCH) {
            const quint64 generation = generation_;
            QMetaObject::invokeMethod(this, [this, generation] {
                if (running_ && generation == generation_ && !inputDesktopStatus()) {
                    stop();
                    Q_EMIT portalClosed();
                }
            }, Qt::QueuedConnection);
        }
        if (event == EVENT_SYSTEM_FOREGROUND || event == EVENT_SYSTEM_MINIMIZESTART
            || event == EVENT_SYSTEM_MINIMIZEEND || window == GetForegroundWindow()) queueFullscreen();
    }
    void queueFullscreen() {
        if (fullscreenPending_) return;
        fullscreenPending_ = true;
        QMetaObject::invokeMethod(this, [this] {
            fullscreenPending_ = false;
            if (!running_) return;
            PhysicalCoordinates physical;
            if (!physical.valid()) return;
            const HWND window = GetForegroundWindow();
            bool fullscreen = false;
            if (window && IsWindowVisible(window) && !IsIconic(window)
                && !(GetWindowLongPtrW(window, GWL_STYLE) & WS_CAPTION)) {
                RECT bounds{};
                MONITORINFO monitor{sizeof(MONITORINFO)};
                if (GetWindowRect(window, &bounds)
                    && GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &monitor)) {
                    fullscreen = EqualRect(&bounds, &monitor.rcMonitor);
                }
            }
            if (!fullscreenKnown_ || fullscreen_ != fullscreen) {
                fullscreenKnown_ = true;
                fullscreen_ = fullscreen;
                Q_EMIT fullscreenChanged(fullscreen);
            }
        }, Qt::QueuedConnection);
    }
    bool running_ = false, dragging_ = false, announcedDrag_ = false;
    bool fullscreenKnown_ = false, fullscreen_ = false, fullscreenPending_ = false;
    int button_ = 0, thresholdX_ = 1, thresholdY_ = 1;
    POINT origin_{};
    quint64 generation_ = 0;
};

class WindowsOverlayWindow final : public QObject, public IOverlayWindow, public QAbstractNativeEventFilter {
public:
    explicit WindowsOverlayWindow(QWindow &window)
        : window_(&window), initiallyHidden_(!window.isVisible()), oldParent_(window.parent()),
          oldFlags_(window.flags()), oldGeometry_(window.geometry()) {
        window.installEventFilter(this);
    }
    ~WindowsOverlayWindow() override {
        hide();
        if (filterInstalled_ && QCoreApplication::instance())
            QCoreApplication::instance()->removeNativeEventFilter(this);
        if (window_) {
            window_->removeEventFilter(this);
            if (configured_) {
                window_->setParent(oldParent_);
                window_->setFlags(oldFlags_);
                window_->setGeometry(oldGeometry_);
            }
        }
    }
    Status show(const QRect &geometry) override {
        if (auto status = guiStatus(); !status) return status;
        if (!window_) return {Code::NotFound, QStringLiteral("The overlay QWindow has been destroyed.")};
        if (!initiallyHidden_) return {Code::Invalid, QStringLiteral("The overlay QWindow must initially be hidden.")};
        if (geometry.isEmpty()) return {Code::Invalid, QStringLiteral("The overlay geometry is empty.")};
        if (window_->modality() != Qt::NonModal)
            return {Code::Invalid, QStringLiteral("A nonactivating overlay cannot be modal.")};
        if (!configured_) {
            window_->setParent(nullptr);
            window_->setFlags((oldFlags_ & ~Qt::WindowType_Mask) | Qt::Tool | Qt::FramelessWindowHint
                              | Qt::WindowStaysOnTopHint | Qt::WindowDoesNotAcceptFocus);
            configured_ = true;
        }
        // Qt owns all logical/global geometry conversion, including mixed-DPI origins.
        window_->setGeometry(geometry);
        window_->create();
        handle_ = reinterpret_cast<HWND>(window_->winId());
        if (!IsWindow(handle_)) return {Code::Failed, QStringLiteral("Qt did not create the overlay HWND.")};
        SetLastError(ERROR_SUCCESS);
        const LONG_PTR style = GetWindowLongPtrW(handle_, GWL_EXSTYLE);
        const DWORD readError = GetLastError();
        if (!style && readError) return winError(QStringLiteral("Cannot inspect the overlay style"), readError);
        SetLastError(ERROR_SUCCESS);
        if (!SetWindowLongPtrW(handle_, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
            && GetLastError() != ERROR_SUCCESS)
            return winError(QStringLiteral("Cannot configure a nonactivating overlay"));
        if (!filterInstalled_) {
            QCoreApplication::instance()->installNativeEventFilter(this);
            filterInstalled_ = true;
        }
        window_->show();
        if (!SetWindowPos(handle_, HWND_TOPMOST, 0, 0, 0, 0,
                          SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED)) {
            const auto status = winError(QStringLiteral("Cannot show the topmost overlay"));
            hide();
            return status;
        }
        const LONG_PTR applied = GetWindowLongPtrW(handle_, GWL_EXSTYLE);
        if (!(applied & WS_EX_NOACTIVATE) || !(applied & WS_EX_TOPMOST) || !IsWindowVisible(handle_)) {
            hide();
            return {Code::Failed, QStringLiteral("Windows did not apply the nonactivating topmost overlay state.")};
        }
        return {};
    }
    void hide() override { if (configured_ && window_) window_->hide(); }
private:
    bool nativeEventFilter(const QByteArray &, void *message, qintptr *result) override {
        const auto *event = static_cast<const MSG *>(message);
        if (event->hwnd == handle_ && event->message == WM_MOUSEACTIVATE) {
            *result = MA_NOACTIVATE;
            return true;
        }
        return false;
    }
    bool eventFilter(QObject *watched, QEvent *event) override {
        if (watched == window_ && event->type() == QEvent::PlatformSurface
            && static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType()
                == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed) handle_ = nullptr;
        return QObject::eventFilter(watched, event);
    }
    QPointer<QWindow> window_;
    bool initiallyHidden_, configured_ = false, filterInstalled_ = false;
    QPointer<QWindow> oldParent_;
    Qt::WindowFlags oldFlags_;
    QRect oldGeometry_;
    HWND handle_ = nullptr;
};

struct WindowIdentity {
    HWND handle = nullptr;
    DWORD pid = 0, thread = 0;
    QString id;
};

bool sameWindow(const WindowIdentity &identity)
{
    DWORD pid = 0;
    const DWORD thread = GetWindowThreadProcessId(identity.handle, &pid);
    return thread && thread == identity.thread && pid == identity.pid && IsWindow(identity.handle);
}

QString windowTitle(HWND window)
{
    const int count = std::clamp(GetWindowTextLengthW(window), 0, 32767);
    if (!count) return {};
    std::vector<wchar_t> buffer(size_t(count) + 1);
    const int length = GetWindowTextW(window, buffer.data(), int(buffer.size()));
    return QString::fromWCharArray(buffer.data(), length);
}

QString applicationId(HWND window, DWORD pid)
{
    IPropertyStore *store = nullptr;
    if (SUCCEEDED(SHGetPropertyStoreForWindow(window, IID_PPV_ARGS(&store)))) {
        PROPVARIANT value{};
        QString appId;
        if (SUCCEEDED(store->GetValue(PKEY_AppUserModel_ID, &value)) && value.vt == VT_LPWSTR && value.pwszVal)
            appId = QString::fromWCharArray(value.pwszVal);
        PropVariantClear(&value);
        store->Release();
        if (!appId.isEmpty()) return appId;
    }
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return {};
    std::vector<wchar_t> path(32768);
    DWORD count = DWORD(path.size());
    const BOOL success = QueryFullProcessImageNameW(process, 0, path.data(), &count);
    CloseHandle(process);
    return success ? QString::fromWCharArray(path.data(), int(count)) : QString{};
}

bool taskWindow(HWND window)
{
    if (!IsWindowVisible(window) || GetAncestor(window, GA_ROOT) != window) return false;
    const LONG_PTR style = GetWindowLongPtrW(window, GWL_STYLE);
    const LONG_PTR extended = GetWindowLongPtrW(window, GWL_EXSTYLE);
    if ((style & WS_CHILD) || (extended & WS_EX_TOOLWINDOW)) return false;
    if (GetWindow(window, GW_OWNER) && !(extended & WS_EX_APPWINDOW)) return false;
    DWORD cloaked = 0;
    if (SUCCEEDED(DwmGetWindowAttribute(window, DWMWA_CLOAKED, &cloaked, sizeof(cloaked))) && cloaked) return false;
    return true;
}

struct Thumbnail final {
    ~Thumbnail() { if (handle) DwmUnregisterThumbnail(handle); }
    HTHUMBNAIL handle = nullptr;
    QPointer<QWindow> host;
    HWND destination = nullptr;
    QString source;
    QRect logicalRect;
    QMetaObject::Connection destroyed;
    QMetaObject::Connection screenChanged;
};

class WindowsTaskWindows final : public ITaskWindows, private NativeEventSink {
public:
    WindowsTaskWindows() : prefix_(QUuid::createUuid().toString(QUuid::WithoutBraces)) {}
    ~WindowsTaskWindows() override {
        if (observing_) NativeEvents::instance().remove(this);
        while (!thumbnails_.empty()) detach(thumbnails_.begin()->first);
    }
    Status list(QList<TaskWindow> &windows) override {
        windows.clear();
        if (auto status = ready(); !status) return status;
        std::vector<HWND> handles;
        SetLastError(ERROR_SUCCESS);
        if (!EnumWindows([](HWND window, LPARAM context) -> BOOL {
                if (taskWindow(window)) reinterpret_cast<std::vector<HWND> *>(context)->push_back(window);
                return TRUE;
            }, reinterpret_cast<LPARAM>(&handles)))
            return winError(QStringLiteral("Cannot enumerate desktop windows"));
        const HWND foreground = GetForegroundWindow();
        QHash<QString, WindowIdentity> next;
        QHash<quintptr, QString> byHandle;
        QList<TaskWindow> result;
        result.reserve(qsizetype(handles.size()));
        for (HWND handle : handles) {
            DWORD pid = 0;
            const DWORD thread = GetWindowThreadProcessId(handle, &pid);
            if (!thread) continue; // It closed between EnumWindows and this snapshot.
            WindowIdentity identity{handle, pid, thread, {}};
            const auto oldId = ids_.constFind(reinterpret_cast<quintptr>(handle));
            if (oldId != ids_.cend()) {
                const auto old = entries_.constFind(*oldId);
                if (old != entries_.cend() && old->pid == pid && old->thread == thread) identity.id = old->id;
            }
            if (identity.id.isEmpty()) identity.id = QStringLiteral("windows:%1:%2").arg(prefix_).arg(++serial_);
            TaskWindow window{identity.id, windowTitle(handle), applicationId(handle, pid),
                              foreground == handle, IsIconic(handle) != FALSE};
            if (!sameWindow(identity)) continue;
            byHandle.insert(reinterpret_cast<quintptr>(handle), identity.id);
            next.insert(identity.id, identity);
            result.push_back(std::move(window));
        }
        entries_ = std::move(next);
        ids_ = std::move(byHandle);
        for (auto it = thumbnails_.begin(); it != thumbnails_.end();) {
            QWindow *host = it->first;
            const bool gone = !entries_.contains(it->second->source);
            ++it;
            if (gone) detach(host);
        }
        windows = std::move(result);
        return {};
    }
    Status activate(const QString &id) override {
        if (auto status = ready(); !status) return status;
        const auto entry = find(id);
        if (!entry.handle) return {Code::NotFound, QStringLiteral("The window no longer exists.")};
        if (IsIconic(entry.handle) && !ShowWindowAsync(entry.handle, SW_RESTORE))
            return winError(QStringLiteral("Windows refused to restore the selected window"));
        // Never bypass foreground-lock restrictions with AttachThreadInput or synthetic input.
        if (!SetForegroundWindow(entry.handle))
            return {Code::Denied, QStringLiteral("Windows foreground-activation policy denied this user choice.")};
        return {};
    }
    Status setMinimized(const QString &id, bool minimized) override {
        if (auto status = ready(); !status) return status;
        const auto entry = find(id);
        if (!entry.handle) return {Code::NotFound, QStringLiteral("The window no longer exists.")};
        if ((IsIconic(entry.handle) != FALSE) == minimized) return {};
        // Async is intentional: an unresponsive foreign GUI must not hang our GUI thread.
        if (!ShowWindowAsync(entry.handle, minimized ? SW_SHOWMINNOACTIVE : SW_SHOWNOACTIVATE))
            return winError(QStringLiteral("Windows refused the minimize/restore request"));
        return {Code::Ok, QStringLiteral("Windows accepted the asynchronous minimize/restore request.")};
    }
    Status preview(const QString &id, QWindow &host, const QRect &rect) override {
        if (auto status = guiStatus(); !status) return status;
        if (id.isEmpty()) { detach(&host); return {}; }
        if (auto status = ready(); !status) return status;
        if (host.thread() != thread()) return {Code::Invalid, QStringLiteral("The preview host must belong to the GUI thread.")};
        if (rect.isEmpty()) return {Code::Invalid, QStringLiteral("The preview rectangle is empty.")};
        const auto entry = find(id);
        if (!entry.handle) return {Code::NotFound, QStringLiteral("The preview source no longer exists.")};
        BOOL composition = FALSE;
        const HRESULT compositionResult = DwmIsCompositionEnabled(&composition);
        if (FAILED(compositionResult)) return dwmError(QStringLiteral("Cannot inspect DWM composition"), compositionResult);
        if (!composition) return {Code::Unsupported, QStringLiteral("DWM composition is required for live previews.")};
        host.create();
        const HWND destination = reinterpret_cast<HWND>(host.winId());
        DWORD owner = 0;
        GetWindowThreadProcessId(destination, &owner);
        if (owner != GetCurrentProcessId() || GetAncestor(destination, GA_ROOT) != destination)
            return {Code::Invalid, QStringLiteral("DWM requires an application-owned top-level preview host.")};
        if (destination == entry.handle) return {Code::Invalid, QStringLiteral("A window cannot preview itself.")};
        auto existing = thumbnails_.find(&host);
        if (existing != thumbnails_.end() && existing->second->source == id
            && existing->second->destination == destination) {
            existing->second->logicalRect = rect;
            auto status = update(*existing->second);
            if (!status) detach(&host);
            return status;
        }
        auto thumbnail = std::make_unique<Thumbnail>();
        thumbnail->host = &host;
        thumbnail->destination = destination;
        thumbnail->source = id;
        thumbnail->logicalRect = rect;
        const HRESULT result = DwmRegisterThumbnail(destination, entry.handle, &thumbnail->handle);
        if (FAILED(result)) return dwmError(QStringLiteral("Cannot register the native DWM thumbnail"), result);
        if (auto status = update(*thumbnail); !status) return status;
        detach(&host);
        host.installEventFilter(this);
        thumbnail->destroyed = connect(&host, &QObject::destroyed, this, [this, pointer = &host] { detach(pointer); });
        thumbnail->screenChanged = connect(&host, &QWindow::screenChanged, this, [this, pointer = &host] { updateHost(pointer); });
        thumbnails_.emplace(&host, std::move(thumbnail));
        return {};
    }
private:
    Status ready() {
        if (auto status = guiStatus(); !status) return status;
        if (auto status = inputDesktopStatus(); !status) return status;
        if (!observing_) {
            if (auto status = NativeEvents::instance().add(this); !status) return status;
            observing_ = true;
        }
        return {};
    }
    WindowIdentity find(const QString &id) {
        const auto it = entries_.constFind(id);
        if (it == entries_.cend()) return {};
        if (!sameWindow(*it)) { invalidate(it->handle); return {}; }
        return *it;
    }
    void invalidate(HWND handle) {
        const auto it = ids_.find(reinterpret_cast<quintptr>(handle));
        if (it == ids_.end()) return;
        const QString id = it.value();
        ids_.erase(it);
        entries_.remove(id);
        for (auto thumbnail = thumbnails_.begin(); thumbnail != thumbnails_.end();) {
            QWindow *host = thumbnail->first;
            const bool matches = thumbnail->second->source == id;
            ++thumbnail;
            if (matches) detach(host);
        }
    }
    void nativeEvent(DWORD event, HWND window) override {
        if (event == EVENT_OBJECT_DESTROY) invalidate(window);
        if (event == EVENT_SYSTEM_DESKTOPSWITCH) {
            // IDs and preview resources must not survive a desktop/permission boundary.
            entries_.clear();
            ids_.clear();
            while (!thumbnails_.empty()) detach(thumbnails_.begin()->first);
        }
        if (changePending_) return;
        changePending_ = true;
        QMetaObject::invokeMethod(this, [this] { changePending_ = false; Q_EMIT windowsChanged(); }, Qt::QueuedConnection);
    }
    Status update(Thumbnail &thumbnail) {
        if (!thumbnail.host || !IsWindow(thumbnail.destination))
            return {Code::NotFound, QStringLiteral("The preview host has been destroyed.")};
        PhysicalCoordinates physical;
        if (!physical.valid()) return winError(QStringLiteral("Cannot use physical-pixel preview coordinates"));
        RECT client{};
        if (!GetClientRect(thumbnail.destination, &client)) return winError(QStringLiteral("Cannot inspect the preview host client area"));
        SIZE source{};
        const HRESULT query = DwmQueryThumbnailSourceSize(thumbnail.handle, &source);
        if (FAILED(query)) return dwmError(QStringLiteral("Cannot inspect the thumbnail source"), query);
        DWM_THUMBNAIL_PROPERTIES properties{};
        properties.dwFlags = DWM_TNP_VISIBLE | DWM_TNP_OPACITY | DWM_TNP_SOURCECLIENTAREAONLY;
        properties.opacity = 255;
        properties.fSourceClientAreaOnly = FALSE;
        properties.fVisible = FALSE;
        const int width = thumbnail.host->width(), height = thumbnail.host->height();
        if (width > 0 && height > 0 && client.right > 0 && client.bottom > 0 && source.cx > 0 && source.cy > 0) {
            // The measured client/logical ratio also handles Qt scale overrides and
            // fractional scaling; multiplying global screen coordinates by DPI does not.
            const qreal sx = qreal(client.right) / width, sy = qreal(client.bottom) / height;
            const QRectF logical(thumbnail.logicalRect);
            const QRectF available(logical.x() * sx, logical.y() * sy, logical.width() * sx, logical.height() * sy);
            const qreal fit = std::min(available.width() / source.cx, available.height() / source.cy);
            const QSizeF fitted(source.cx * fit, source.cy * fit);
            const QRectF full(available.center() - QPointF(fitted.width() / 2, fitted.height() / 2), fitted);
            const QRectF clipped = full.intersected(QRectF(0, 0, client.right, client.bottom));
            if (!clipped.isEmpty() && fit > 0) {
                properties.dwFlags |= DWM_TNP_RECTDESTINATION | DWM_TNP_RECTSOURCE;
                properties.rcDestination = {LONG(std::ceil(clipped.left())), LONG(std::ceil(clipped.top())),
                                            LONG(std::floor(clipped.right())), LONG(std::floor(clipped.bottom()))};
                // Clip the corresponding source region, not just the destination:
                // a partially out-of-bounds preview must not become squeezed.
                properties.rcSource = {LONG(std::floor((clipped.left() - full.left()) / fit)),
                                       LONG(std::floor((clipped.top() - full.top()) / fit)),
                                       LONG(std::ceil((clipped.right() - full.left()) / fit)),
                                       LONG(std::ceil((clipped.bottom() - full.top()) / fit))};
                properties.rcSource.left = std::clamp<LONG>(properties.rcSource.left, 0, source.cx);
                properties.rcSource.top = std::clamp<LONG>(properties.rcSource.top, 0, source.cy);
                properties.rcSource.right = std::clamp<LONG>(properties.rcSource.right, 0, source.cx);
                properties.rcSource.bottom = std::clamp<LONG>(properties.rcSource.bottom, 0, source.cy);
                properties.fVisible = thumbnail.host->isVisible() && thumbnail.host->visibility() != QWindow::Minimized
                    && properties.rcDestination.right > properties.rcDestination.left
                    && properties.rcDestination.bottom > properties.rcDestination.top;
            }
        }
        return dwmError(QStringLiteral("Cannot update the native thumbnail"), DwmUpdateThumbnailProperties(thumbnail.handle, &properties));
    }
    void updateHost(QWindow *host) {
        const auto it = thumbnails_.find(host);
        if (it != thumbnails_.end() && !update(*it->second)) detach(host);
    }
    void detach(QWindow *host) {
        const auto it = thumbnails_.find(host);
        if (it == thumbnails_.end()) return;
        if (it->second->host) it->second->host->removeEventFilter(this);
        disconnect(it->second->destroyed);
        disconnect(it->second->screenChanged);
        thumbnails_.erase(it);
    }
    bool eventFilter(QObject *watched, QEvent *event) override {
        auto *host = qobject_cast<QWindow *>(watched);
        if (!host || thumbnails_.find(host) == thumbnails_.end()) return false;
        if (event->type() == QEvent::PlatformSurface
            && static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType()
                == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed) detach(host);
        else if (event->type() == QEvent::Resize || event->type() == QEvent::Show
                 || event->type() == QEvent::Hide || event->type() == QEvent::WindowStateChange
#if QT_VERSION >= QT_VERSION_CHECK(6, 6, 0)
                 || event->type() == QEvent::DevicePixelRatioChange
#endif
        ) {
            // Resize/show events can precede the native client-size update.
            const QPointer<QWindow> guard(host);
            QMetaObject::invokeMethod(this, [this, guard] { if (guard) updateHost(guard); }, Qt::QueuedConnection);
        }
        return false;
    }
    QString prefix_;
    quint64 serial_ = 0;
    bool observing_ = false, changePending_ = false;
    QHash<QString, WindowIdentity> entries_;
    QHash<quintptr, QString> ids_;
    std::map<QWindow *, std::unique_ptr<Thumbnail>> thumbnails_;
};

} // namespace

std::unique_ptr<IDragWatcher> createDragWatcher() { return std::make_unique<WindowsDragWatcher>(); }
std::unique_ptr<IOverlayWindow> createOverlayWindow(QWindow &window) { return std::make_unique<WindowsOverlayWindow>(window); }
std::unique_ptr<ITaskWindows> createTaskWindows() { return std::make_unique<WindowsTaskWindows>(); }

} // namespace gxde::platform
