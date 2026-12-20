// SPDX-License-Identifier: GPL-3.0-or-later
// Windows implementation of the pinned Bernese ABI. QWK remains the only
// window agent: this file never subclasses an HWND or handles non-client input.
//
// Integration contract: _gx7_qwkNativeFrame is true only while a real QWK
// Win32WindowContext manages this QWindow. QWK system borders must be disabled;
// its initial extra-margins are (1,1,1,1). Do not also enable QWK's material or
// dark-mode attributes: Bernese owns those per-window requests, never app mode.
// Observe _gx7_berneseEffectsRevision to re-query actual results after native
// policy changes. A failed frame/radius request leaves the QML frame/shadow in
// charge. Clearing the frame request does not detach QWK or restore a caption.

#include <bernese/window_effects.h>
#include <bernese/window_stack.h>

#include <QtCore/QAbstractNativeEventFilter>
#include <QtCore/QCoreApplication>
#include <QtCore/QEvent>
#include <QtCore/QOperatingSystemVersion>
#include <QtCore/QPointer>
#include <QtCore/QThread>
#include <QtCore/QTimer>
#include <QtCore/QVariant>
#include <QtGui/QGuiApplication>
#include <QtGui/QPalette>
#include <QtGui/QPlatformSurfaceEvent>
#include <QtGui/QStyleHints>
#include <QtGui/private/qhighdpiscaling_p.h>

#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>
#include <dwmapi.h>

#include <limits>

namespace {

constexpr char qwkReadyProperty[] = "_gx7_qwkNativeFrame";
constexpr char revisionProperty[] = "_gx7_berneseEffectsRevision";
constexpr wchar_t ownerProperty[] = L"GX7.Bernese.DwmState";
// Values from the Windows 11 SDK, also usable with older MinGW headers.
constexpr DWORD immersiveDarkAttribute = 20;
constexpr DWORD cornerAttribute = 33;
constexpr DWORD backdropAttribute = 38;
constexpr int cornerDefault = 0;
constexpr int cornerSquare = 1;
constexpr int cornerRound = 2;
constexpr int cornerSmall = 3;
constexpr int backdropAcrylic = 3; // DWMSBT_TRANSIENTWINDOW, not wallpaper Mica.
// GUID_POWER_SAVING_STATUS; local constant avoids an extra UUID import library.
constexpr GUID powerSavingStatus{0xe00958c0, 0xc213, 0x4ace,
                                 {0xac, 0x77, 0xfe, 0xcc, 0xed, 0x2e, 0xee, 0xa5}};

struct WindowsVersion {
    DWORD major = 0;
    DWORD build = 0;
    bool wine = false;
};

const WindowsVersion &windowsVersion()
{
    static const WindowsVersion value = [] {
        WindowsVersion result;
        const HMODULE ntdll = GetModuleHandleW(L"ntdll.dll");
        if (!ntdll)
            return result;
        result.wine = GetProcAddress(ntdll, "wine_get_version") != nullptr;
        // Qt uses RtlGetVersion on Windows, rather than the manifest-sensitive
        // GetVersionEx result. Windows exposes its build as microVersion().
        const auto version = QOperatingSystemVersion::current();
        if (version.type() == QOperatingSystemVersionBase::Windows) {
            result.major = DWORD(version.majorVersion());
            if (version.microVersion() > 0)
                result.build = DWORD(version.microVersion());
        }
        return result;
    }();
    return value;
}

bool realWindowsBuild(DWORD minimum)
{
    const auto &version = windowsVersion();
    return !version.wine && version.major >= 10 && version.build >= minimum;
}

bool guiThread()
{
    const auto app = qobject_cast<QGuiApplication *>(QCoreApplication::instance());
    return app && QThread::currentThread() == app->thread()
        && QGuiApplication::platformName() == QStringLiteral("windows");
}

HWND nativeWindow(QWindow *window)
{
    // Checking handle() first is essential: winId() otherwise creates a surface.
    if (!guiThread() || !window || window->thread() != QThread::currentThread()
        || !window->isTopLevel() || !window->handle())
        return nullptr;
    const auto hwnd = reinterpret_cast<HWND>(window->winId());
    DWORD process = 0;
    if (!hwnd || GetWindowThreadProcessId(hwnd, &process) != GetCurrentThreadId()
        || process != GetCurrentProcessId() || !IsWindow(hwnd)
        || (GetWindowLongPtrW(hwnd, GWL_STYLE) & WS_CHILD))
        return nullptr;
    return hwnd;
}

bool compositing()
{
    BOOL enabled = FALSE;
    return !windowsVersion().wine && SUCCEEDED(DwmIsCompositionEnabled(&enabled))
        && enabled;
}

bool normalContrast()
{
    HIGHCONTRASTW contrast{};
    contrast.cbSize = sizeof(contrast);
    return SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof(contrast), &contrast, 0)
        && !(contrast.dwFlags & HCF_HIGHCONTRASTON);
}

bool blurPolicyAllows()
{
    if (!realWindowsBuild(22621) || !compositing() || !normalContrast()
        || GetSystemMetrics(SM_REMOTESESSION))
        return false;

    // Windows' Transparency effects preference. Missing means the OS default
    // (enabled); access/type errors do not justify claiming that blur works.
    DWORD enabled = 1;
    DWORD bytes = sizeof(enabled);
    const LSTATUS status = RegGetValueW(
        HKEY_CURRENT_USER,
        L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
        L"EnableTransparency", RRF_RT_REG_DWORD, nullptr, &enabled, &bytes);
    if (status != ERROR_SUCCESS && status != ERROR_FILE_NOT_FOUND
        && status != ERROR_PATH_NOT_FOUND)
        return false;
    if (!enabled)
        return false;

    SYSTEM_POWER_STATUS power{};
    return GetSystemPowerStatus(&power) && power.SystemStatusFlag == 0;
}

bool eligibleSurface(QWindow *window, HWND hwnd)
{
    if (window->opacity() != 1.0)
        return false;
    const LONG_PTR style = GetWindowLongPtrW(hwnd, GWL_STYLE);
    const LONG_PTR extended = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
    // Layered, no-redirection and explicitly masked Qt windows cannot use
    // the native rounded frame. Check the Win32 region after restoring DWM.
    if ((style & (WS_CAPTION | WS_THICKFRAME)) != (WS_CAPTION | WS_THICKFRAME)
        || (extended & (WS_EX_LAYERED | WS_EX_NOREDIRECTIONBITMAP))
        || !window->mask().isEmpty())
        return false;
    DWORD cloaked = 0;
    return SUCCEEDED(DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED,
                                         &cloaked, sizeof(cloaked))) && !cloaked;
}

// DWMWCP_ROUND is only 8 DIP. For the GXTK7 default, let User32 clip the
// whole HWND instead, leaving DWM non-client composition and acrylic enabled.
// SetWindowRgn transfers ownership. Keep a reference shape so we never clear
// a replacement mask installed by Qt or another owner.
class RoundClip {
public:
    ~RoundClip() { forget(); }

    void forget()
    {
        if (shape_)
            DeleteObject(shape_);
        if (probe_)
            DeleteObject(probe_);
        shape_ = probe_ = nullptr;
    }

    bool owns(HWND hwnd)
    {
        if (!shape_)
            return false;
        if (GetWindowRgn(hwnd, probe_) != ERROR && EqualRgn(probe_, shape_))
            return true;
        forget();
        return false;
    }

    bool clear(HWND hwnd)
    {
        if (owns(hwnd) && !SetWindowRgn(hwnd, nullptr, TRUE))
            return false;
        forget();
        return true;
    }

    bool apply(HWND hwnd, int radius)
    {
        RECT bounds{};
        if (radius <= 0 || !GetWindowRect(hwnd, &bounds))
            return false;
        const QSize size(bounds.right - bounds.left, bounds.bottom - bounds.top);
        if (shape_ && size_ == size && radius_ == radius)
            return true;
        if (size.width() < 2 * radius || size.height() < 2 * radius)
            return false;

        if (!shape_) {
            shape_ = CreateRectRgn(0, 0, 0, 0);
            probe_ = CreateRectRgn(0, 0, 0, 0);
            if (!shape_ || !probe_) {
                forget();
                return false;
            }
        }
        // GDI excludes the bottom and right bounds of the rounded rectangle.
        const HRGN next = CreateRoundRectRgn(0, 0, size.width() + 1, size.height() + 1,
                                             2 * radius, 2 * radius);
        if (!next)
            return false;
        if (CombineRgn(probe_, next, nullptr, RGN_COPY) == ERROR
            || !SetWindowRgn(hwnd, next, TRUE)) {
            DeleteObject(next);
            return false;
        }
        qSwap(shape_, probe_);
        size_ = size;
        radius_ = radius;
        return true;
    }

private:
    HRGN shape_ = nullptr;
    HRGN probe_ = nullptr;
    QSize size_;
    int radius_ = 0;
};

int nativeCorner(QWindow *window, HWND hwnd, int radius)
{
    if (radius == 0)
        return cornerSquare;
    if (radius < 0)
        return -1;
    // The native choices are the Windows 11 4/8-DIP corner styles, not an
    // arbitrary radius API. Account for both monitor DPI and Qt scale overrides.
    const UINT dpi = GetDpiForWindow(hwnd);
    if (!dpi)
        return -1;
    const qreal physical = radius * window->devicePixelRatio();
    const qreal nativeScale = qreal(dpi) / 96;
    if (qFuzzyCompare(physical, 4 * nativeScale))
        return cornerSmall;
    if (qFuzzyCompare(physical, 8 * nativeScale))
        return cornerRound;
    return -1;
}

enum class Placement { Floating, Tiled, Unknown };

Placement placement(HWND hwnd)
{
    using IsWindowArrangedFunction = BOOL (WINAPI *)(HWND);
    // Snapped windows are not maximized, but DWM never rounds them. Resolve
    // dynamically so older User32 versions can still use the square fallback.
    static const auto isWindowArranged = reinterpret_cast<IsWindowArrangedFunction>(
        reinterpret_cast<QFunctionPointer>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "IsWindowArranged")));
    // Without a supported query, do not claim an exact rounded native clip.
    if (!isWindowArranged)
        return Placement::Unknown;
    return isWindowArranged(hwnd) ? Placement::Tiled : Placement::Floating;
}

// Set-only DWM attributes have no documented getters. Their release values
// below are the unmodified QWK/default-DWM baseline required by the integration
// contract. Backdrop, which does have a getter, is saved and restored exactly.
struct Attribute {
    DWORD id;
    int baseline;
    int value = 0;
    bool touched = false;
    bool valid = false;

    bool set(HWND hwnd, int next)
    {
        if (valid && value == next)
            return true;
        if (FAILED(DwmSetWindowAttribute(hwnd, id, &next, sizeof(next))))
            return false;
        value = next;
        touched = valid = true;
        return true;
    }

    void restore(HWND hwnd)
    {
        if (touched)
            DwmSetWindowAttribute(hwnd, id, &baseline, sizeof(baseline));
        touched = valid = false;
    }
};

class WindowEffectsState final : public QObject, public QAbstractNativeEventFilter {
public:
    explicit WindowEffectsState(QWindow *window)
        : QObject(window), window_(window)
    {
        window->installEventFilter(this);
        QCoreApplication::instance()->installNativeEventFilter(this);
        connect(window, &QWindow::screenChanged, this, [this] { scheduleRefresh(); });
        connect(QGuiApplication::styleHints(), &QStyleHints::colorSchemeChanged,
                this, [this] { scheduleRefresh(); });
    }

    ~WindowEffectsState() override
    {
        if (auto app = QCoreApplication::instance())
            app->removeNativeEventFilter(this);
        releaseSurface();
    }

    static WindowEffectsState *get(QWindow *window, bool create)
    {
        for (QObject *child : window->children()) {
            if (auto state = dynamic_cast<WindowEffectsState *>(child))
                return state;
        }
        return create ? new WindowEffectsState(window) : nullptr;
    }

    bool setFrame(bool requested)
    {
        frameRequested_ = requested;
        refresh();
        // The caption is QWK's responsibility. We can release native decoration,
        // but cannot truthfully claim to restore a title bar while QWK is attached.
        return requested && frameActive_;
    }

    bool setRadius(int radius)
    {
        radius_ = radius;
        frameRequested_ = true;
        refresh();
        return frameActive_;
    }

    bool setBlur(const QList<QRect> &areas, int radius)
    {
        const QRect entire(QPoint(), window_->size());
        // Whole-window DWM acrylic cannot represent arbitrary partial regions,
        // even if transparent QML content happens to hide some of the material.
        if (radius < 0 || (!areas.isEmpty()
            && (areas.size() != 1 || areas.front() != entire))) {
            clearBlur();
            return false;
        }
        blurRequested_ = true;
        blurWholeWindow_ = areas.isEmpty();
        blurRect_ = blurWholeWindow_ ? QRect() : areas.front();
        blurRadius_ = radius;
        refresh();
        return blurActive_;
    }

    bool clearBlur()
    {
        blurRequested_ = false;
        blurActive_ = false;
        if (!ownsSurface())
            return nativeWindow(window_) != nullptr;
        const bool restored = restoreBackdrop();
        const bool margins = setMargins(frameActive_ ? 1 : 0, false);
        return restored && margins;
    }

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (watched != window_)
            return false;
        switch (event->type()) {
        case QEvent::PlatformSurface: {
            const auto surface = static_cast<QPlatformSurfaceEvent *>(event);
            surfaceDying_ = surface->surfaceEventType()
                == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed;
            if (surfaceDying_)
                releaseSurface();
            else
                scheduleRefresh();
            break;
        }
        case QEvent::DynamicPropertyChange: {
            const auto name = static_cast<QDynamicPropertyChangeEvent *>(event)->propertyName();
            if (name == qwkReadyProperty) {
                if (!window_->property(qwkReadyProperty).toBool())
                    releaseSurface();
                scheduleRefresh();
            } else if (name == "_gx7_darkAppearance") {
                scheduleRefresh();
            }
            break;
        }
        case QEvent::Show:
        case QEvent::Hide:
        case QEvent::Resize:
        case QEvent::WindowStateChange:
        case QEvent::WindowActivate:
        case QEvent::WindowDeactivate:
        case QEvent::ApplicationPaletteChange:
        case QEvent::PaletteChange:
        case QEvent::ThemeChange:
        case QEvent::DevicePixelRatioChange:
            scheduleRefresh();
            break;
        default:
            break;
        }
        return false;
    }

    bool nativeEventFilter(const QByteArray &type, void *message, qintptr *) override
    {
        if (!message || type != "windows_generic_MSG")
            return false;
        const auto msg = static_cast<const MSG *>(message);
        if (!hwnd_ || msg->hwnd != hwnd_)
            return false;
        switch (msg->message) {
        case WM_DESTROY:
        case WM_NCDESTROY:
            // Never restore attributes on a dying/reused HWND. The QWindow and
            // its logical requests may survive a platform-surface recreation.
            surfaceDying_ = true;
            if (ownsSurface())
                RemovePropW(hwnd_, ownerProperty);
            forgetSurface();
            break;
        case WM_DWMCOMPOSITIONCHANGED:
            policy_.valid = corner_.valid = dark_.valid = marginsValid_ = false;
            scheduleRefresh();
            break;
        case WM_DWMNCRENDERINGCHANGED:
        case WM_SETTINGCHANGE:
        case WM_THEMECHANGED:
        case WM_SYSCOLORCHANGE:
        case WM_DWMCOLORIZATIONCOLORCHANGED:
        case WM_DISPLAYCHANGE:
        case WM_POWERBROADCAST:
        case WM_DPICHANGED:
        case WM_SIZE:
        case WM_WINDOWPOSCHANGED:
        case WM_SHOWWINDOW:
        case WM_ACTIVATE:
        case WM_ACTIVATEAPP:
        case WM_STYLECHANGED:
            scheduleRefresh();
            break;
        default:
            break;
        }
        // QWK/Qt must receive every message, including activation and DPI.
        return false;
    }

private:
    bool ownsSurface() const
    {
        return hwnd_ && GetPropW(hwnd_, ownerProperty) == reinterpret_cast<HANDLE>(
            const_cast<WindowEffectsState *>(this));
    }

    bool attachSurface()
    {
        if (!window_ || surfaceDying_ || !window_->property(qwkReadyProperty).toBool())
            return false;
        const HWND next = nativeWindow(window_);
        if (!next)
            return false;
        if (next == hwnd_ && ownsSurface())
            return true;
        releaseSurface();
        if (GetPropW(next, ownerProperty)
            || !SetPropW(next, ownerProperty, reinterpret_cast<HANDLE>(this)))
            return false;
        hwnd_ = next;
        return true;
    }

    void forgetSurface()
    {
        hwnd_ = nullptr;
        if (powerNotification_) {
            UnregisterPowerSettingNotification(powerNotification_);
            powerNotification_ = nullptr;
        }
        policy_.touched = policy_.valid = false;
        clip_.forget();
        corner_.touched = corner_.valid = false;
        dark_.touched = dark_.valid = false;
        marginsTouched_ = marginsValid_ = false;
        backdropOwned_ = false;
        frameActive_ = blurActive_ = false;
    }

    bool watchPowerStatus()
    {
        if (!powerNotification_)
            powerNotification_ = RegisterPowerSettingNotification(
                hwnd_, &powerSavingStatus, DEVICE_NOTIFY_WINDOW_HANDLE);
        return powerNotification_ != nullptr;
    }

    void releaseSurface()
    {
        if (ownsSurface()) {
            restoreBackdrop();
            clip_.clear(hwnd_);
            if (marginsTouched_) {
                const MARGINS baseline{1, 1, 1, 1};
                DwmExtendFrameIntoClientArea(hwnd_, &baseline);
            }
            dark_.restore(hwnd_);
            corner_.restore(hwnd_);
            policy_.restore(hwnd_);
            RemovePropW(hwnd_, ownerProperty);
        }
        forgetSurface();
    }

    void scheduleRefresh()
    {
        if (refreshQueued_)
            return;
        refreshQueued_ = true;
        QTimer::singleShot(0, this, [this] {
            refreshQueued_ = false;
            refresh();
            if (window_) {
                // A value change is intentional even when support is unchanged:
                // the caller may have to resubmit its new logical frame rectangle.
                revision_ = revision_ == std::numeric_limits<int>::max() ? 0 : revision_ + 1;
                window_->setProperty(revisionProperty, revision_);
            }
        });
    }

    bool setMargins(int width, bool fullWindow)
    {
        if (marginsValid_ && marginWidth_ == width && marginsFull_ == fullWindow)
            return true;
        // Extend from the left only. Negative/all-edge glass margins can expose
        // the hidden accent-coloured native caption (also noted by pinned QWK).
        const MARGINS margins = fullWindow ? MARGINS{width, 0, 0, 0}
                                          : MARGINS{width, width, width, width};
        if (FAILED(DwmExtendFrameIntoClientArea(hwnd_, &margins)))
            return false;
        marginWidth_ = width;
        marginsFull_ = fullWindow;
        marginsTouched_ = marginsValid_ = true;
        return true;
    }

    bool restoreBackdrop()
    {
        if (!backdropOwned_)
            return true;
        int current = 0;
        if (FAILED(DwmGetWindowAttribute(hwnd_, backdropAttribute, &current, sizeof(current))))
            return false;
        // Do not overwrite another owner's later change on the same window.
        if (current == backdropAcrylic
            && FAILED(DwmSetWindowAttribute(hwnd_, backdropAttribute,
                                            &previousBackdrop_, sizeof(previousBackdrop_))))
            return false;
        backdropOwned_ = false;
        return true;
    }

    bool applyBackdrop()
    {
        int current = 0;
        if (FAILED(DwmGetWindowAttribute(hwnd_, backdropAttribute, &current, sizeof(current))))
            return false;
        if (backdropOwned_)
            return current == backdropAcrylic;
        const int next = backdropAcrylic;
        if (FAILED(DwmSetWindowAttribute(hwnd_, backdropAttribute, &next, sizeof(next))))
            return false;
        previousBackdrop_ = current;
        backdropOwned_ = true;
        // A successful request alone does not establish the effective material.
        return SUCCEEDED(DwmGetWindowAttribute(hwnd_, backdropAttribute, &current, sizeof(current)))
            && current == backdropAcrylic;
    }

    void refresh()
    {
        blurActive_ = false;
        if (!attachSurface()) {
            frameActive_ = false;
            return;
        }

        // A minimized HWND has iconic bounds, not the restored frame size.
        // Suspend only the material. Tearing down the clip and disabling NC
        // here creates a system region that races the first restored frame.
        if (frameRequested_ && (!window_->isVisible() || !IsWindowVisible(hwnd_) || IsIconic(hwnd_))) {
            restoreBackdrop();
            if (marginsFull_)
                setMargins(frameActive_ ? 1 : 0, false);
            return;
        }
        frameActive_ = false;

        const bool composed = compositing();
        const auto state = IsZoomed(hwnd_) || window_->windowState() == Qt::WindowFullScreen
            ? Placement::Tiled : placement(hwnd_);
        const bool floating = state == Placement::Floating;
        // Round the DWM material separately from the exact User32 clip.
        // Replace the region directly when switching sizes: removing it at
        // 8 DIP lets the standard resize frame bleed through the acrylic.
        const bool needsRegion = radius_ == 12 || radius_ == 8;
        const bool customClip = needsRegion && floating;
        const int requestedCorner = state == Placement::Tiled ? cornerSquare
            : needsRegion ? cornerRound : nativeCorner(window_, hwnd_, radius_);
        const bool nativeFrame = frameRequested_ && realWindowsBuild(22000)
            && composed && normalContrast() && !GetSystemMetrics(SM_REMOTESESSION)
            && requestedCorner >= 0 && (state != Placement::Unknown || radius_ == 0)
            && eligibleSurface(window_, hwnd_);
        bool waitingForRegion = false;
        if (nativeFrame && (customClip || clip_.clear(hwnd_))) {
            // DWMNCRP_DISABLED creates a system region. Windows removes it
            // asynchronously after NC rendering resumes. Stay opaque until
            // the notification and never clear a region owned by the app.
            const bool enabled = policy_.set(hwnd_, DWMNCRP_ENABLED);
            RECT region{};
            waitingForRegion = enabled && !clip_.owns(hwnd_)
                && GetWindowRgnBox(hwnd_, &region) != ERROR;
            const bool applied = enabled && !waitingForRegion && corner_.set(hwnd_, requestedCorner)
                && (!customClip || clip_.apply(hwnd_, qRound(radius_ * window_->devicePixelRatio())));
            BOOL rendered = FALSE;
            // A custom region suppresses DWM's standard non-client drawing.
            // Verify the installed clip itself instead of toggling the NC policy.
            frameActive_ = applied && (customClip ? clip_.owns(hwnd_)
                : SUCCEEDED(DwmGetWindowAttribute(hwnd_, DWMWA_NCRENDERING_ENABLED,
                                                  &rendered, sizeof(rendered))) && rendered);
        }
        if (!frameActive_) {
            clip_.clear(hwnd_);
            // QWK's default extended frame otherwise still casts a second shadow
            // around the transparent padding of the client-drawn QML fallback.
            if (composed && !waitingForRegion)
                policy_.set(hwnd_, DWMNCRP_DISABLED);
            if (realWindowsBuild(22000))
                corner_.set(hwnd_, cornerSquare);
        }

        if (realWindowsBuild(22000)) {
            const auto appearance = window_->property("_gx7_darkAppearance");
            const auto scheme = QGuiApplication::styleHints()->colorScheme();
            const bool dark = normalContrast() && (appearance.isValid() ? appearance.toBool()
                : scheme == Qt::ColorScheme::Dark || (scheme == Qt::ColorScheme::Unknown
                    && QGuiApplication::palette().color(QPalette::Window).lightness() < 128));
            dark_.set(hwnd_, dark ? TRUE : FALSE);
        }

        const QRect entire(QPoint(), window_->size());
        // A rounded requested region must coincide with the native window clip.
        // Rectangle radius zero permits the HWND's existing (narrower) clip.
        const bool shapeMatches = blurRadius_ == 0 || blurRadius_ == radius_;
        // Qt can report an active window on a background desktop. Windows
        // substitutes a solid fill for transient acrylic outside the foreground.
        const bool wantBlur = blurRequested_ && frameActive_ && floating
            && window_->isActive() && GetForegroundWindow() == hwnd_
            && (blurWholeWindow_ || blurRect_ == entire) && !entire.isEmpty()
            && shapeMatches && blurPolicyAllows() && watchPowerStatus();
        RECT client{};
        if (wantBlur && GetClientRect(hwnd_, &client) && client.right > client.left
            && setMargins(client.right - client.left, true) && applyBackdrop()) {
            blurActive_ = true;
        } else {
            restoreBackdrop();
            if (composed && !setMargins(frameActive_ ? 1 : 0, false)) {
                frameActive_ = false;
                clip_.clear(hwnd_);
                policy_.set(hwnd_, DWMNCRP_DISABLED);
                if (realWindowsBuild(22000))
                    corner_.set(hwnd_, cornerSquare);
            }
        }
    }

    QPointer<QWindow> window_;
    HWND hwnd_ = nullptr; // Borrowed, authenticated by a per-HWND cookie.
    RoundClip clip_;
    HPOWERNOTIFY powerNotification_ = nullptr;
    Attribute policy_{DWMWA_NCRENDERING_POLICY, DWMNCRP_USEWINDOWSTYLE};
    Attribute corner_{cornerAttribute, cornerDefault};
    Attribute dark_{immersiveDarkAttribute, FALSE};
    QRect blurRect_;
    int radius_ = 8;
    int blurRadius_ = 0;
    int previousBackdrop_ = 0;
    int marginWidth_ = 0;
    int revision_ = 0;
    bool frameRequested_ = false;
    bool blurRequested_ = false;
    bool blurWholeWindow_ = true;
    bool frameActive_ = false;
    bool blurActive_ = false;
    bool backdropOwned_ = false;
    bool marginsTouched_ = false;
    bool marginsValid_ = false;
    bool marginsFull_ = false;
    bool surfaceDying_ = false;
    bool refreshQueued_ = false;
};

struct WindowAtPoint {
    POINT point;
    HWND hwnd = nullptr;
    bool failed = false;
};

BOOL CALLBACK findVisibleWindow(HWND hwnd, LPARAM data)
{
    auto &search = *reinterpret_cast<WindowAtPoint *>(data);
    if (!IsWindowVisible(hwnd) || IsIconic(hwnd))
        return TRUE;
    DWORD cloaked = 0;
    if (!windowsVersion().wine
        && SUCCEEDED(DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, &cloaked, sizeof(cloaked)))
        && cloaked)
        return TRUE;
    RECT bounds{};
    if (!GetWindowRect(hwnd, &bounds) || !PtInRect(&bounds, search.point))
        return TRUE;
    RECT visible{};
    if (!windowsVersion().wine
        && SUCCEEDED(DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                         &visible, sizeof(visible)))
        && !PtInRect(&visible, search.point))
        return TRUE;

    const int x = search.point.x - bounds.left;
    const int y = search.point.y - bounds.top;
    RECT box{};
    const int kind = GetWindowRgnBox(hwnd, &box);
    if (kind == NULLREGION || (kind == SIMPLEREGION && !PtInRect(&box, POINT{x, y})))
        return TRUE;
    if (kind == COMPLEXREGION) {
        const HRGN region = CreateRectRgn(0, 0, 0, 0);
        if (!region) {
            search.failed = true;
            return FALSE;
        }
        const int copied = GetWindowRgn(hwnd, region);
        const bool contains = copied != ERROR && PtInRegion(region, x, y);
        DeleteObject(region);
        if (copied == ERROR) {
            search.failed = true;
            return FALSE;
        }
        if (!contains)
            return TRUE;
    }
    if (GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_LAYERED) {
        COLORREF key = 0;
        BYTE alpha = 255;
        DWORD flags = 0;
        if (GetLayeredWindowAttributes(hwnd, &key, &alpha, &flags)
            && (flags & LWA_ALPHA) && alpha == 0)
            return TRUE;
    }
    search.hwnd = hwnd;
    return FALSE;
}

} // namespace

namespace bernese::window_effects {

bool SetBlurBehind(QWindow *window, const QList<QRect> &areas, int radius)
{
    if (!nativeWindow(window)) {
        ClearBlurBehind(window);
        return false;
    }
    return WindowEffectsState::get(window, true)->setBlur(areas, radius);
}

bool ClearBlurBehind(QWindow *window)
{
    // Cancel the logical request even between platform-surface lifetimes, so
    // a later HWND cannot resurrect blur that the caller has already cleared.
    if (!guiThread() || !window || window->thread() != QThread::currentThread()
        || !window->isTopLevel())
        return false;
    if (auto state = WindowEffectsState::get(window, false))
        return state->clearBlur();
    // An idempotent clear must not overwrite another effect owner.
    return nativeWindow(window) != nullptr;
}

bool SetWindowRadius(QWindow *window, int radius)
{
    if (!nativeWindow(window))
        return false;
    return WindowEffectsState::get(window, true)->setRadius(radius);
}

bool SetNoTitleBar(QWindow *window, bool no_title_bar)
{
    if (!no_title_bar) {
        if (guiThread() && window && window->thread() == QThread::currentThread()
            && window->isTopLevel()) {
            if (auto state = WindowEffectsState::get(window, false))
                state->setFrame(false);
        }
        return false; // Detaching QWK, not a DWM attribute, restores the caption.
    }
    if (!nativeWindow(window))
        return false;
    return WindowEffectsState::get(window, true)->setFrame(no_title_bar);
}

bool SetWindowPosition(QWindow *window, const QPoint &position)
{
    const HWND hwnd = nativeWindow(window);
    if (!hwnd || !window->isVisible())
        return false;
    // Qt's private transform handles mixed-DPI/negative-origin screens and Qt
    // scale overrides; multiplying the desktop position by DPR would be wrong.
    const QPoint native = QHighDpi::toNativeGlobalPosition(position, window);
    RECT frame{};
    POINT clientOrigin{};
    if (!GetWindowRect(hwnd, &frame) || !ClientToScreen(hwnd, &clientOrigin))
        return false;
    const qint64 x = qint64(native.x()) - (qint64(clientOrigin.x) - frame.left);
    const qint64 y = qint64(native.y()) - (qint64(clientOrigin.y) - frame.top);
    if (x < std::numeric_limits<int>::min() || x > std::numeric_limits<int>::max()
        || y < std::numeric_limits<int>::min() || y > std::numeric_limits<int>::max())
        return false;
    return SetWindowPos(hwnd, nullptr, int(x), int(y), 0, 0,
                        SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOOWNERZORDER);
}

bool IsWindowPositionSupported()
{
    return guiThread();
}

bool HasCompositingManager()
{
    return guiThread() && compositing();
}

bool IsBlurBehindSupported()
{
    // Capability only. The per-window call still checks its active, unlayered
    // native frame, exact region, and the HRESULT of the actual DWM request.
    return guiThread() && blurPolicyAllows();
}

} // namespace bernese::window_effects

namespace bernese::window_utils {

QStringList TopLevelWindowClassAt(const QPoint &native_pos)
{
    if (!guiThread())
        return {};
    // EnumWindows includes disabled top-level windows, unlike WindowFromPoint.
    // Use physical coordinates even if a caller configured Qt as system-DPI-aware.
    // Only this thread's coordinate interpretation changes, then is restored;
    // no window is moved, activated, queried by message, or otherwise modified.
    const auto previous = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (!previous)
        return {};
    WindowAtPoint search{{native_pos.x(), native_pos.y()}};
    EnumWindows(findVisibleWindow, reinterpret_cast<LPARAM>(&search));
    SetThreadDpiAwarenessContext(previous);
    if (!search.hwnd || search.failed)
        return {};
    wchar_t className[257]{};
    const int size = GetClassNameW(search.hwnd, className, int(sizeof(className) / sizeof(wchar_t)));
    if (!size)
        return {};
    // Win32 has a native class but no X11 instance name. Preserve the ABI's
    // instance/class pair without inventing an executable name or WM_CLASS.
    // Bounds/HRGN/constant-alpha are respected; DWM rounded and per-pixel-alpha
    // corner pixels have no public region query and are not sampled here.
    return {QString(), QString::fromWCharArray(className, size)};
}

} // namespace bernese::window_utils
