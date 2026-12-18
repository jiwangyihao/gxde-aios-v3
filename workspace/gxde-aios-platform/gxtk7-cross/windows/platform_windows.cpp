#include "../window_common.h"

#include <QAbstractNativeEventFilter>
#include <QEvent>
#include <QDateTime>
#include <QFileInfo>
#include <QFileSystemWatcher>
#include <QHash>
#include <QPlatformSurfaceEvent>
#include <QPointer>
#include <QSurfaceFormat>
#include <QTimer>
#include <windows.h>
#include <windowsx.h>
#include "../../native/dwm.h"
#include <array>

namespace gxde::platform {
namespace {
constexpr auto preferenceKey = L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize";
// Windows 11 22H2 DWM ABI, also usable with the Qt MinGW 13 kit's older headers.
constexpr DWORD backdropAttribute = 38; // DWMWA_SYSTEMBACKDROP_TYPE
constexpr int backdropNone = 1, backdropMain = 2, backdropTransient = 3;

bool preference(const wchar_t *name, bool fallback)
{
    DWORD value = 0, size = sizeof(value);
    return RegGetValueW(HKEY_CURRENT_USER, preferenceKey, name, RRF_RT_REG_DWORD,
        nullptr, &value, &size) == ERROR_SUCCESS ? value != 0 : fallback;
}

bool highContrast()
{
    HIGHCONTRASTW value{};
    value.cbSize = sizeof(value);
    return SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof(value), &value, 0)
        && (value.dwFlags & HCF_HIGHCONTRASTON);
}

Status winError(const QString &operation)
{
    return {Code::Failed, operation + QStringLiteral(" (Win32 error %1)").arg(GetLastError())};
}

Status dwmError(HRESULT error, const QString &operation)
{
    const Code code = error == E_INVALIDARG || error == E_NOTIMPL || error == detail::dwmCompositionDisabled
        ? Code::Unsupported : error == E_ACCESSDENIED ? Code::Denied : Code::Failed;
    return {code, operation + QStringLiteral(" (HRESULT 0x%1)").arg(quint32(error), 8, 16, QLatin1Char('0'))};
}

Status compositionStatus()
{
    if (highContrast() || !preference(L"EnableTransparency", true))
        return {Code::Denied, QStringLiteral("Windows high contrast or disabled transparency prevents a translucent backdrop")};
    BOOL composition = FALSE;
    const HRESULT query = DwmIsCompositionEnabled(&composition);
    if (FAILED(query))
        return dwmError(query, QStringLiteral("Cannot query DWM composition"));
    if (!composition)
        return {Code::Unsupported, QStringLiteral("DWM composition is disabled")};
    return {};
}

class WindowsTheme final : public detail::ThemeState {
public:
    WindowsTheme()
    {
        // A hidden top-level window receives system broadcasts. Message-only
        // HWNDs do not receive WM_SETTINGCHANGE. This window is never shown.
        static const ATOM windowClass = [] {
            WNDCLASSW value{};
            value.lpfnWndProc = &WindowsTheme::windowProc;
            value.hInstance = GetModuleHandleW(nullptr);
            value.lpszClassName = L"GXDEPlatformThemeNotificationWindow";
            return RegisterClassW(&value);
        }();
        if (windowClass)
            listener_ = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                MAKEINTATOM(windowClass), L"", WS_POPUP, 0, 0, 0, 0, nullptr, nullptr,
                GetModuleHandleW(nullptr), this);
        if (!listener_)
            qWarning("Native theme broadcast subscription failed (Win32 error %lu)", GetLastError());
        if (qGuiApp)
            connect(qGuiApp, &QGuiApplication::paletteChanged, this, [this] { refresh(); });
        connect(&wallpaperFiles_, &QFileSystemWatcher::fileChanged, this, [this] { wallpaperChanged(true); });
        connect(&wallpaperFiles_, &QFileSystemWatcher::directoryChanged, this, [this] { wallpaperChanged(false); });
        refresh();
    }
    ~WindowsTheme() override
    {
        if (listener_)
            DestroyWindow(listener_);
    }
private:
    static LRESULT CALLBACK windowProc(HWND window, UINT message, WPARAM wParam, LPARAM lParam)
    {
        if (message == WM_NCCREATE) {
            const auto *create = reinterpret_cast<CREATESTRUCTW *>(lParam);
            SetWindowLongPtrW(window, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(create->lpCreateParams));
        }
        auto *self = reinterpret_cast<WindowsTheme *>(GetWindowLongPtrW(window, GWLP_USERDATA));
        if (self && (message == WM_THEMECHANGED || message == WM_SETTINGCHANGE
            || message == WM_DWMCOLORIZATIONCOLORCHANGED || message == WM_DISPLAYCHANGE)) {
            QMetaObject::invokeMethod(self, [self] { self->refresh(); }, Qt::QueuedConnection);
        }
        return DefWindowProcW(window, message, wParam, lParam);
    }
    void refresh()
    {
        ThemeSnapshot next = detail::paletteTheme();
        if (highContrast()) {
            const COLORREF background = GetSysColor(COLOR_WINDOW);
            const COLORREF text = GetSysColor(COLOR_WINDOWTEXT);
            next.dark = QColor(GetRValue(background), GetGValue(background), GetBValue(background)).lightnessF()
                < QColor(GetRValue(text), GetGValue(text), GetBValue(text)).lightnessF();
            const COLORREF accent = GetSysColor(COLOR_HIGHLIGHT);
            next.accent = QColor(GetRValue(accent), GetGValue(accent), GetBValue(accent));
        } else {
            next.dark = !preference(L"AppsUseLightTheme", true);
            DWORD accent = 0;
            BOOL opaque = FALSE;
            if (SUCCEEDED(DwmGetColorizationColor(&accent, &opaque)))
                next.accent = QColor::fromRgb(accent & 0x00ffffffu);
        }
        std::array<wchar_t, 32768> path{};
        if (SystemParametersInfoW(SPI_GETDESKWALLPAPER, UINT(path.size()), path.data(), 0) && path[0])
            next.wallpaper = QUrl::fromLocalFile(QString::fromWCharArray(path.data()));
        if (next.wallpaper != snapshot().wallpaper) {
            if (!wallpaperFiles_.files().isEmpty())
                wallpaperFiles_.removePaths(wallpaperFiles_.files());
            if (!wallpaperFiles_.directories().isEmpty())
                wallpaperFiles_.removePaths(wallpaperFiles_.directories());
            const QString path = next.wallpaper.toLocalFile();
            wallpaperStamp_ = QFileInfo(path).lastModified();
            if (!path.isEmpty()) {
                if (QFileInfo::exists(path))
                    wallpaperFiles_.addPath(path);
                const QString directory = QFileInfo(path).absolutePath();
                if (QFileInfo::exists(directory))
                    wallpaperFiles_.addPath(directory);
            }
        }
        publish(std::move(next));
    }
    void wallpaperChanged(bool contentChanged)
    {
        const QString path = snapshot().wallpaper.toLocalFile();
        const QFileInfo info(path);
        if (info.exists() && !wallpaperFiles_.files().contains(path))
            wallpaperFiles_.addPath(path);
        if (contentChanged || wallpaperStamp_ != info.lastModified()) {
            wallpaperStamp_ = info.lastModified();
            Q_EMIT changed();
        }
    }
    QFileSystemWatcher wallpaperFiles_;
    QDateTime wallpaperStamp_;
    HWND listener_ = nullptr;
};

struct WindowState {
    QPointer<QWindow> window;
    HWND native = nullptr;
    LONG_PTR style = 0;
    bool styleChanged = false;
    bool frameless = false;
    Backdrop backdrop = Backdrop::None;
    bool materialApplied = false;
    QMetaObject::Connection destroyed;
};

class WindowsEffects final : public QObject, public WindowEffects, public QAbstractNativeEventFilter {
public:
    WindowsEffects()
    {
        if (qGuiApp)
            qGuiApp->installNativeEventFilter(this);
    }
    ~WindowsEffects() override
    {
        for (const auto &state : windows_) {
            if (state->window)
                state->window->removeEventFilter(this);
            disconnect(state->destroyed);
            release(*state);
        }
        if (qGuiApp)
            qGuiApp->removeNativeEventFilter(this);
    }
    Status setFrameless(QWindow &window, bool enabled) override
    {
        if (const auto status = detail::windowAccess(window); !status)
            return status;
        if (window.isVisible() && window.flags().testFlag(Qt::FramelessWindowHint) != enabled)
            return {Code::Busy, QStringLiteral("Set the frame policy before showing the window")};
        if (!enabled) {
            const auto state = windows_.value(&window);
            if (state) {
                state->frameless = false;
                if (state->native && state->styleChanged) {
                    if (const auto status = changeStyle(state->native, state->style); !status)
                        return status;
                    state->styleChanged = false;
                }
            }
            return detail::framePolicy(window, false);
        }
        if (const auto status = detail::framePolicy(window, true); !status)
            return status;
        createAlphaWindow(window);
        auto state = bind(window);
        state->frameless = true;
        return applyFrame(*state);
    }
    Status setBackdrop(QWindow &window, Backdrop backdrop) override
    {
        if (const auto status = detail::windowAccess(window); !status)
            return status;
        if (backdrop != Backdrop::None && backdrop != Backdrop::Blur && backdrop != Backdrop::Mica)
            return {Code::Invalid, QStringLiteral("Unknown backdrop")};
        if (backdrop == Backdrop::None) {
            const auto state = windows_.value(&window);
            if (!state)
                return {};
            if (state->native && state->materialApplied) {
                const auto status = clearMaterial(*state);
                if (!status)
                    return status;
            }
            state->backdrop = Backdrop::None;
            return {};
        }
        if (const auto status = compositionStatus(); !status)
            return status;
        createAlphaWindow(window);
        if (window.format().alphaBufferSize() <= 0)
            return {Code::Invalid, QStringLiteral("Request an alpha buffer before creating the Windows surface")};
        auto state = bind(window);
        if (!state->native)
            return {Code::Failed, QStringLiteral("Qt has not created a native HWND")};
        // These are documented Windows 11 22H2 SDK values. Older Windows returns
        // E_INVALIDARG: no undocumented accent policy or fake blur fallback.
        const int material = backdrop == Backdrop::Mica ? backdropMain : backdropTransient;
        HRESULT error = DwmSetWindowAttribute(state->native, backdropAttribute, &material, sizeof(material));
        if (FAILED(error))
            return dwmError(error, QStringLiteral("This Windows version does not accept the requested system backdrop"));
        const MARGINS glass{-1, -1, -1, -1};
        error = DwmExtendFrameIntoClientArea(state->native, &glass);
        if (FAILED(error)) {
            const int previous = state->materialApplied
                ? state->backdrop == Backdrop::Mica ? backdropMain : backdropTransient : backdropNone;
            DwmSetWindowAttribute(state->native, backdropAttribute, &previous, sizeof(previous));
            return dwmError(error, QStringLiteral("DWM could not extend the material into the client area"));
        }
        state->backdrop = backdrop;
        state->materialApplied = true;
        return {};
    }
    bool startMove(QWindow &window) override { return detail::systemMove(window); }
    bool startResize(QWindow &window, Qt::Edges edges) override { return detail::systemResize(window, edges); }
    bool nativeEventFilter(const QByteArray &type, void *message, qintptr *result) override
    {
        if (type != "windows_generic_MSG" && type != "windows_dispatcher_MSG")
            return false;
        const auto *event = static_cast<const MSG *>(message);
        WindowState *state = native_.value(event->hwnd, nullptr);
        if (!state || !state->window || !state->frameless)
            return false;
        if (event->message == WM_NCCALCSIZE) {
            RECT *area = event->wParam
                ? &reinterpret_cast<NCCALCSIZE_PARAMS *>(event->lParam)->rgrc[0]
                : reinterpret_cast<RECT *>(event->lParam);
            if (IsZoomed(event->hwnd) && state->window->visibility() != QWindow::FullScreen) {
                MONITORINFO monitor{};
                monitor.cbSize = sizeof(monitor);
                if (GetMonitorInfoW(MonitorFromWindow(event->hwnd, MONITOR_DEFAULTTONEAREST), &monitor))
                    *area = monitor.rcWork;
            }
            *result = 0;
            return true;
        }
        if (event->message != WM_NCHITTEST || IsZoomed(event->hwnd)
            || state->window->visibility() == QWindow::FullScreen)
            return false;
        RECT rect{};
        if (!GetWindowRect(event->hwnd, &rect))
            return false;
        const UINT dpi = GetDpiForWindow(event->hwnd);
        const int border = GetSystemMetricsForDpi(SM_CXSIZEFRAME, dpi)
            + GetSystemMetricsForDpi(SM_CXPADDEDBORDER, dpi);
        const int x = GET_X_LPARAM(event->lParam), y = GET_Y_LPARAM(event->lParam);
        const bool canX = state->window->minimumWidth() < state->window->maximumWidth();
        const bool canY = state->window->minimumHeight() < state->window->maximumHeight();
        const bool left = canX && x >= rect.left && x < rect.left + border;
        const bool right = canX && x < rect.right && x >= rect.right - border;
        const bool top = canY && y >= rect.top && y < rect.top + border;
        const bool bottom = canY && y < rect.bottom && y >= rect.bottom - border;
        const LRESULT hit = top ? (left ? HTTOPLEFT : right ? HTTOPRIGHT : HTTOP)
            : bottom ? (left ? HTBOTTOMLEFT : right ? HTBOTTOMRIGHT : HTBOTTOM)
            : left ? HTLEFT : right ? HTRIGHT : HTCLIENT;
        if (hit == HTCLIENT)
            return false; // Client controls retain their own input and hit tests.
        *result = hit;
        return true;
    }
protected:
    bool eventFilter(QObject *object, QEvent *event) override
    {
        auto *window = qobject_cast<QWindow *>(object);
        const auto state = windows_.value(window);
        if (!state)
            return false;
        if (event->type() == QEvent::PlatformSurface) {
            const auto kind = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType();
            if (kind == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed)
                release(*state);
            else
                scheduleRestore(state);
        } else if (event->type() == QEvent::Show) {
            scheduleRestore(state);
        }
        return false;
    }
private:
    static void createAlphaWindow(QWindow &window)
    {
        if (!window.handle()) {
            QSurfaceFormat format = window.requestedFormat();
            format.setAlphaBufferSize(8);
            window.setFormat(format);
            window.create();
        }
    }
    static Status changeStyle(HWND window, LONG_PTR style)
    {
        SetLastError(ERROR_SUCCESS);
        if (!SetWindowLongPtrW(window, GWL_STYLE, style) && GetLastError() != ERROR_SUCCESS)
            return winError(QStringLiteral("Cannot update native window style"));
        if (!SetWindowPos(window, nullptr, 0, 0, 0, 0,
            SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER))
            return winError(QStringLiteral("Cannot update the non-client frame"));
        return {};
    }
    static Status applyFrame(WindowState &state)
    {
        if (!state.native)
            return {Code::Failed, QStringLiteral("Qt has not created a native HWND")};
        if (!state.frameless || state.styleChanged)
            return {};
        state.style = GetWindowLongPtrW(state.native, GWL_STYLE);
        // Retain native snap, system menu and resizing while WM_NCCALCSIZE
        // removes the visual caption. No global hooks or focus changes.
        const auto status = changeStyle(state.native, state.style | WS_THICKFRAME | WS_CAPTION | WS_SYSMENU);
        if (status)
            state.styleChanged = true;
        return status;
    }
    static Status clearMaterial(WindowState &state)
    {
        HRESULT error = DwmSetWindowAttribute(state.native, backdropAttribute, &backdropNone, sizeof(backdropNone));
        if (FAILED(error))
            return dwmError(error, QStringLiteral("Cannot remove the system backdrop"));
        const MARGINS normal{};
        error = DwmExtendFrameIntoClientArea(state.native, &normal);
        if (FAILED(error))
            return dwmError(error, QStringLiteral("Cannot restore the client frame"));
        state.materialApplied = false;
        return {};
    }
    void release(WindowState &state)
    {
        if (state.native && IsWindow(state.native)) {
            if (state.materialApplied)
                clearMaterial(state);
            if (state.styleChanged)
                changeStyle(state.native, state.style);
        }
        native_.remove(state.native);
        state.native = nullptr;
        state.styleChanged = false;
        state.materialApplied = false;
    }
    std::shared_ptr<WindowState> bind(QWindow &window)
    {
        auto state = windows_.value(&window);
        if (!state) {
            state = std::make_shared<WindowState>();
            state->window = &window;
            state->destroyed = connect(&window, &QObject::destroyed, this, [this, key = &window] {
                const auto removed = windows_.take(key);
                if (removed)
                    release(*removed);
            });
            windows_.insert(&window, state);
            window.installEventFilter(this);
        }
        const auto native = reinterpret_cast<HWND>(window.winId());
        if (state->native != native) {
            release(*state);
            state->native = native;
            native_.insert(native, state.get());
        }
        return state;
    }
    void scheduleRestore(const std::shared_ptr<WindowState> &state)
    {
        QTimer::singleShot(0, this, [this, state] {
            if (!state->window || !state->window->handle())
                return;
            bind(*state->window);
            applyFrame(*state);
            if (state->backdrop != Backdrop::None)
                setBackdrop(*state->window, state->backdrop);
        });
    }
    QHash<QWindow *, std::shared_ptr<WindowState>> windows_;
    QHash<HWND, WindowState *> native_;
};
} // namespace

Status translucentWindowStatus(QWindow &window)
{
    if (const auto status = detail::windowAccess(window); !status)
        return status;
    if (QGuiApplication::platformName() != QLatin1String("windows"))
        return {Code::Unsupported, QStringLiteral("This Qt platform has no native Windows translucency backend")};
    // Never call createAlphaWindow or bind: this query must not create an HWND,
    // set a DWM attribute, change styles, or attach lifetime/event tracking.
    if (!window.handle())
        return {Code::Busy, QStringLiteral("Translucency requires an existing native surface")};
    const auto native = reinterpret_cast<HWND>(window.winId());
    if (!native || !IsWindow(native))
        return {Code::Busy, QStringLiteral("Qt has no live native HWND")};
    if (window.format().alphaBufferSize() <= 0)
        return {Code::Invalid, QStringLiteral("The existing Windows surface has no alpha buffer")};
    // Share the backdrop's policy and DWM check, not its material mutation or
    // Windows 11 material requirement. Ordinary alpha needs composition only.
    return compositionStatus();
}

std::unique_ptr<PlatformTheme> createPlatformTheme() { return std::make_unique<WindowsTheme>(); }
std::unique_ptr<WindowEffects> createWindowEffects() { return std::make_unique<WindowsEffects>(); }
} // namespace gxde::platform
