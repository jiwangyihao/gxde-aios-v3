// Native, dependency-free Windows boot evidence collector (C++17, x64).
// Build (join this and the next line): x86_64-w64-mingw32-g++ -std=c++17 -O2 -Wall -Wextra -municode
//          -static -static-libgcc -static-libstdc++ boot_probe.cpp -o boot-probe.exe -lgdi32
// Usage: boot-probe.exe <absolute gxde-aios-desktop.exe> <--chat|--portal|--todo>
//                       <absolute existing empty output directory> [--data-dir <absolute profile directory>]
// The caller MUST provide a fresh isolated desktop/profile, no network or host
// credentials, and GXDE_BOOT_PROBE_CLEAN_ENV=1. This marker is an assertion, not
// a sandbox: the caller is responsible for enforcing isolation. Only an explicitly
// labelled diagnostic may set BOTH GXDE_BOOT_PROBE_RENDERER=software and
// QT_QUICK_BACKEND=software. All other Qt/QML overrides are discarded; QSG_INFO
// records Qt renderer diagnostics without selecting a renderer.
//
// receipt.json is UTF-8, schema_version=1; paths/HWNDs/PID/modules bind the capture.
// The parent must independently bind the EXE/package and BMP hashes and assess
// screen content. A matching title or nonblank image is NOT a UI-content claim.
// window.bmp is a top-down, opaque BGRA BMP of actual unoccluded client pixels.
// stdout.log/stderr.log preserve product diagnostics verbatim (not re-encoded).
// Exit: 0 qualified capture + module binding; 2 input/environment; 3 launch;
//       4 premature exit; 5 timeout; 6 capture/module/runtime; 7 cleanup/evidence I/O.
// No product binary, QML, flags, focus, geometry or input is modified. WM_NULL is
// only a bounded responsiveness check. WM_CLOSE/termination target our own child.

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#define NOMINMAX
#include <windows.h>
#include <tlhelp32.h>
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <cwchar>
#include <exception>
#include <iomanip>
#include <locale>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
constexpr DWORD kRenderTimeoutMs = 45000;
constexpr DWORD kPollMs = 250;
constexpr DWORD kStableMs = 2000;
constexpr DWORD kCloseMs = 2500;
constexpr DWORD kTerminateMs = 2500;
constexpr UINT kControlledExit = 0x42500001;
constexpr int kGridWidth = 128, kGridHeight = 96;
constexpr std::size_t kSamples = kGridWidth * kGridHeight;
constexpr std::array<const wchar_t *, 5> kRequiredModules = {
    L"Qt6Core.dll", L"Qt6Gui.dll", L"Qt6Qml.dll", L"Qt6Quick.dll", L"qwindows.dll"
};

class Handle {
public:
    Handle() = default;
    explicit Handle(HANDLE value) : value_(value) {}
    ~Handle() { reset(); }
    Handle(const Handle &) = delete;
    Handle &operator=(const Handle &) = delete;
    HANDLE get() const { return value_; }
    explicit operator bool() const { return value_ && value_ != INVALID_HANDLE_VALUE; }
    void reset(HANDLE value = nullptr) {
        if (*this) CloseHandle(value_);
        value_ = value;
    }
private:
    HANDLE value_ = nullptr;
};

// Replace unpaired UTF-16 surrogates instead of emitting malformed UTF-8. This
// also keeps a hostile/ill-formed window title from destroying failure evidence.
std::string utf8(const std::wstring &text) {
    std::string result;
    result.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i) {
        std::uint32_t c = static_cast<std::uint16_t>(text[i]);
        if (c >= 0xd800 && c <= 0xdbff) {
            if (i + 1 < text.size() && text[i + 1] >= 0xdc00 && text[i + 1] <= 0xdfff)
                c = 0x10000 + ((c - 0xd800) << 10) + (text[++i] - 0xdc00);
            else c = 0xfffd;
        } else if (c >= 0xdc00 && c <= 0xdfff) c = 0xfffd;
        if (c < 0x80) result += static_cast<char>(c);
        else if (c < 0x800) {
            result += static_cast<char>(0xc0 | (c >> 6));
            result += static_cast<char>(0x80 | (c & 63));
        } else if (c < 0x10000) {
            result += static_cast<char>(0xe0 | (c >> 12));
            result += static_cast<char>(0x80 | ((c >> 6) & 63));
            result += static_cast<char>(0x80 | (c & 63));
        } else {
            result += static_cast<char>(0xf0 | (c >> 18));
            result += static_cast<char>(0x80 | ((c >> 12) & 63));
            result += static_cast<char>(0x80 | ((c >> 6) & 63));
            result += static_cast<char>(0x80 | (c & 63));
        }
    }
    return result;
}
std::string json(const std::string &text) {
    constexpr char hex[] = "0123456789abcdef";
    std::string out = "\"";
    for (unsigned char c : text) {
        if (c == '"' || c == '\\') { out += '\\'; out += static_cast<char>(c); }
        else if (c < 32) { out += "\\u00"; out += hex[c >> 4]; out += hex[c & 15]; }
        else out += static_cast<char>(c);
    }
    return out + '"';
}
std::string json(const std::wstring &text) { return json(utf8(text)); }
const char *boolean(bool value) { return value ? "true" : "false"; }
std::string hex(std::uintptr_t value) {
    std::ostringstream out;
    out << "0x" << std::hex << value;
    return out.str();
}
std::string winError(const char *operation, DWORD error = GetLastError()) {
    wchar_t message[1024]{};
    const DWORD n = FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
                                  nullptr, error, 0, message, 1024, nullptr);
    return std::string(operation) + " (Win32 " + std::to_string(error) + "): " +
           utf8(std::wstring(message, n));
}
struct Failure : std::runtime_error {
    std::string status;
    int code;
    Failure(std::string state, std::string reason, int exitCode)
        : std::runtime_error(std::move(reason)), status(std::move(state)), code(exitCode) {}
};
[[noreturn]] void failWin(const char *status, const char *operation, int code) {
    throw Failure(status, winError(operation), code);
}
bool equalPath(const std::wstring &a, const std::wstring &b) {
    return CompareStringOrdinal(a.c_str(), static_cast<int>(a.size()), b.c_str(),
                                static_cast<int>(b.size()), TRUE) == CSTR_EQUAL;
}
std::wstring lowerAscii(std::wstring value) {
    for (wchar_t &c : value) if (c >= L'A' && c <= L'Z') c += L'a' - L'A';
    return value;
}
std::wstring plainPath(std::wstring path) {
    if (path.compare(0, 4, L"\\\\?\\") == 0) path.erase(0, 4);
    std::replace(path.begin(), path.end(), L'/', L'\\');
    while (path.size() > 3 && path.back() == L'\\') path.pop_back();
    return path;
}
bool absoluteLocalPath(const std::wstring &input) {
    const auto path = plainPath(input);
    return path.size() >= 3 && ((path[0] >= L'A' && path[0] <= L'Z') ||
           (path[0] >= L'a' && path[0] <= L'z')) && path[1] == L':' && path[2] == L'\\' &&
           path.find(L':', 2) == std::wstring::npos && path.find(L'"') == std::wstring::npos;
}
std::wstring fileApiPath(const std::wstring &path) { return L"\\\\?\\" + plainPath(path); }
std::wstring finalPath(HANDLE file) {
    const DWORD n = GetFinalPathNameByHandleW(file, nullptr, 0, FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!n) failWin("path_error", "GetFinalPathNameByHandleW", 2);
    std::wstring value(n, L'\0');
    const DWORD written = GetFinalPathNameByHandleW(file, value.data(), n,
                                                   FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!written || written >= n) failWin("path_error", "GetFinalPathNameByHandleW", 2);
    value.resize(written);
    value = plainPath(value);
    if (!absoluteLocalPath(value)) throw Failure("path_error", "Only local drive-qualified paths are allowed", 2);
    return value;
}
std::wstring parentPath(const std::wstring &path) {
    const auto slash = path.find_last_of(L'\\');
    return path.substr(0, slash == 2 ? 3 : slash);
}
std::wstring leafPath(const std::wstring &path) { return path.substr(path.find_last_of(L'\\') + 1); }
bool under(const std::wstring &path, const std::wstring &root) {
    if (equalPath(path, root)) return true;
    const std::wstring prefix = root.back() == L'\\' ? root : root + L'\\';
    return path.size() > prefix.size() && equalPath(path.substr(0, prefix.size()), prefix);
}
std::wstring environmentValue(const wchar_t *name) {
    const DWORD n = GetEnvironmentVariableW(name, nullptr, 0);
    if (!n) return {};
    std::wstring value(n, L'\0');
    const DWORD written = GetEnvironmentVariableW(name, value.data(), n);
    if (written >= n) throw Failure("environment_error", "Environment changed while reading", 2);
    value.resize(written);
    return value;
}
std::wstring windowsDirectory(bool system) {
    std::wstring value(32768, L'\0');
    const UINT n = system ? GetSystemDirectoryW(value.data(), static_cast<UINT>(value.size()))
                          : GetWindowsDirectoryW(value.data(), static_cast<UINT>(value.size()));
    if (!n || n >= value.size()) failWin("environment_error", "Windows directory lookup", 2);
    value.resize(n);
    return plainPath(value);
}
std::wstring desktopName() {
    const HDESK desktop = GetThreadDesktop(GetCurrentThreadId());
    DWORD size = 0;
    GetUserObjectInformationW(desktop, UOI_NAME, nullptr, 0, &size);
    if (!size) failWin("environment_error", "Desktop name size", 2);
    std::wstring value(size / sizeof(wchar_t), L'\0');
    if (!GetUserObjectInformationW(desktop, UOI_NAME, value.data(), size, &size))
        failWin("environment_error", "Desktop name", 2);
    if (!value.empty() && value.back() == L'\0') value.pop_back();
    return value;
}
void writeAll(HANDLE file, const void *data, std::size_t size) {
    const auto *bytes = static_cast<const BYTE *>(data);
    while (size) {
        DWORD written = 0;
        const DWORD request = static_cast<DWORD>(std::min<std::size_t>(size, 1u << 24));
        if (!WriteFile(file, bytes, request, &written, nullptr) || !written)
            failWin("evidence_io_error", "WriteFile", 7);
        bytes += written;
        size -= written;
    }
}
void writeText(const std::wstring &path, const std::string &text) {
    Handle file(CreateFileW(fileApiPath(path).c_str(), GENERIC_WRITE, FILE_SHARE_READ,
                            nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file) failWin("evidence_io_error", "Create evidence file", 7);
    writeAll(file.get(), text.data(), text.size());
    if (!FlushFileBuffers(file.get())) failWin("evidence_io_error", "Flush evidence file", 7);
}

struct Window {
    HWND hwnd = nullptr, root = nullptr, owner = nullptr;
    DWORD pid = 0;
    LONG_PTR style = 0, exStyle = 0;
    RECT client{}, screen{};
    bool visible = false, iconic = false;
    std::wstring title, className;
    std::string rejection;
};
bool titleMatches(const std::wstring &title, const std::wstring &intent) {
    const auto value = lowerAscii(title);
    if (value.find(L"gxde aios") == std::wstring::npos) return false;
    // Qt may append the localized display name after the product title.
    const bool portal = value.find(L"\u4f20\u9001\u95e8") != std::wstring::npos ||
        value == L"portal \u00b7 gxde aios" || value.rfind(L"portal \u00b7 gxde aios - ", 0) == 0;
    const bool todo = value.find(L"\u5f85\u529e") != std::wstring::npos;
    if (intent == L"portal") return portal && !todo;
    if (intent == L"todo") return todo && !portal;
    return !portal && !todo && (value.find(L"desktop") != std::wstring::npos ||
        value.find(L"workbench") != std::wstring::npos ||
        value.find(L"\u684c\u9762") != std::wstring::npos ||
        value.find(L"\u5de5\u4f5c\u53f0") != std::wstring::npos);
}
Window inspectWindow(HWND hwnd, DWORD pid, const std::wstring &intent) {
    Window w;
    w.hwnd = hwnd;
    GetWindowThreadProcessId(hwnd, &w.pid);
    w.root = GetAncestor(hwnd, GA_ROOT);
    w.owner = GetWindow(hwnd, GW_OWNER);
    w.style = GetWindowLongPtrW(hwnd, GWL_STYLE);
    w.exStyle = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
    w.visible = IsWindowVisible(hwnd) != FALSE;
    w.iconic = IsIconic(hwnd) != FALSE;
    wchar_t className[256]{};
    const int classLength = GetClassNameW(hwnd, className, 256);
    if (classLength > 0) w.className.assign(className, classLength);
    // Cross-process GetWindowText reads the caption without sending WM_GETTEXT.
    std::wstring title(4096, L'\0');
    const int titleLength = GetWindowTextW(hwnd, title.data(), static_cast<int>(title.size()));
    title.resize(std::max(0, titleLength));
    w.title = std::move(title);
    const bool geometry = GetClientRect(hwnd, &w.client) != FALSE;
    POINT top{w.client.left, w.client.top}, bottom{w.client.right, w.client.bottom};
    const bool screenGeometry = geometry && ClientToScreen(hwnd, &top) && ClientToScreen(hwnd, &bottom);
    if (screenGeometry) w.screen = {top.x, top.y, bottom.x, bottom.y};
    const auto cls = lowerAscii(w.className);
    if (w.pid != pid || !IsWindow(hwnd)) w.rejection = "not_owned_process";
    else if (w.root != hwnd || (w.style & WS_CHILD)) w.rejection = "not_top_level_root";
    else if (!w.visible) w.rejection = "hidden";
    else if (w.iconic) w.rejection = "minimized";
    else if (w.style & WS_DISABLED) w.rejection = "disabled_or_modal_blocked";
    else if (w.exStyle & WS_EX_DLGMODALFRAME) w.rejection = "dialog_modal_frame";
    else if (cls.compare(0, 2, L"qt") != 0 || cls.find(L"qwindow") == std::wstring::npos ||
             cls.find(L"splash") != std::wstring::npos || cls.find(L"popup") != std::wstring::npos ||
             cls.find(L"tooltip") != std::wstring::npos) w.rejection = "not_qt_application_window";
    else if (!titleMatches(w.title, intent)) w.rejection = "wrong_mode_title";
    // PortalWindow.qml deliberately uses Qt.Tool; TodoWindow and Main do not.
    else if (intent != L"portal" && (w.exStyle & WS_EX_TOOLWINDOW)) w.rejection = "tool_window_only";
    else if (intent != L"portal" && w.owner) w.rejection = "owned_dialog_or_popup";
    else if (w.exStyle & WS_EX_NOACTIVATE) w.rejection = "nonactivating_overlay";
    else if (!screenGeometry) w.rejection = "client_geometry_unavailable";
    else if (w.client.right < 160 || w.client.bottom < 80) w.rejection = "client_too_small";
    // Source minimum sizes distinguish the real workbench/panel from startup
    // message boxes. The runner supplies a normal-size private desktop.
    else if (intent == L"chat" && (w.client.right < 740 || w.client.bottom < 520))
        w.rejection = "smaller_than_workbench_minimum";
    else if (intent == L"portal" && (w.client.right < 368 || w.client.bottom < 184))
        w.rejection = "smaller_than_portal_minimum";
    else if (w.client.right > 8192 || w.client.bottom > 8192 ||
             static_cast<std::uint64_t>(w.client.right) * w.client.bottom > 16777216)
        w.rejection = "client_exceeds_capture_limit";
    return w;
}
struct Enumeration {
    DWORD pid;
    const std::wstring *intent;
    std::vector<Window> windows;
    unsigned total = 0;
    bool overflow = false;
    bool failed = false;
};
BOOL CALLBACK enumerateOwned(HWND hwnd, LPARAM argument) {
    auto &enumeration = *reinterpret_cast<Enumeration *>(argument);
    ++enumeration.total;
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid != enumeration.pid) return TRUE;
    if (enumeration.windows.size() == 128) { enumeration.overflow = true; return TRUE; }
    try { enumeration.windows.push_back(inspectWindow(hwnd, pid, *enumeration.intent)); }
    catch (...) { enumeration.failed = true; return FALSE; }
    return TRUE;
}
struct Occlusion {
    HWND target;
    RECT client;
    HWND blocker = nullptr;
    DWORD blockerPid = 0;
    bool found = false;
};
BOOL CALLBACK findOcclusion(HWND hwnd, LPARAM argument) {
    auto &test = *reinterpret_cast<Occlusion *>(argument);
    if (hwnd == test.target) { test.found = true; return TRUE; }
    if (!IsWindowVisible(hwnd) || IsIconic(hwnd)) return TRUE;
    // A changing window BEHIND a transparent target could otherwise supply
    // apparent UI pixels. Only the actual desktop/shell may be its backdrop.
    if (test.found && (hwnd == GetDesktopWindow() || hwnd == GetShellWindow())) return TRUE;
    RECT frame{}, overlap{};
    if (GetWindowRect(hwnd, &frame) && IntersectRect(&overlap, &test.client, &frame)) {
        test.blocker = hwnd;
        GetWindowThreadProcessId(hwnd, &test.blockerPid);
        return FALSE;
    }
    return TRUE;
}
bool unoccluded(const Window &w, std::string &reason) {
    MONITORINFO monitor{};
    monitor.cbSize = sizeof(monitor);
    const auto display = MonitorFromRect(&w.screen, MONITOR_DEFAULTTONULL);
    if (!display || !GetMonitorInfoW(display, &monitor) ||
        w.screen.left < monitor.rcMonitor.left || w.screen.top < monitor.rcMonitor.top ||
        w.screen.right > monitor.rcMonitor.right || w.screen.bottom > monitor.rcMonitor.bottom) {
        reason = "client_not_fully_on_one_monitor";
        return false;
    }
    Occlusion test{w.hwnd, w.screen};
    EnumWindows(findOcclusion, reinterpret_cast<LPARAM>(&test));
    if (test.blocker) {
        reason = "client_occluded_by_hwnd=" + hex(reinterpret_cast<std::uintptr_t>(test.blocker)) +
                 ",pid=" + std::to_string(test.blockerPid);
        return false;
    }
    if (!test.found) { reason = "target_missing_from_desktop_z_order"; return false; }
    return true;
}
bool sameGeometry(const Window &a, const Window &b) {
    return a.hwnd == b.hwnd && a.title == b.title && EqualRect(&a.client, &b.client) &&
           EqualRect(&a.screen, &b.screen);
}

struct Pixels {
    bool nonblank = false;
    unsigned contrastEdges = 0, occupiedTiles = 0, quantizedColors = 0;
    unsigned luminanceRange = 0;
    unsigned backgroundDifferentSamples = 0;
    double dominantFraction = 1, changedFraction = 1, meanDifference = 255;
};
class Capture {
public:
    Capture() {
        screen_ = GetDC(nullptr);
        if (!screen_) failWin("capture_error", "GetDC(screen)", 6);
        memory_ = CreateCompatibleDC(screen_);
        if (!memory_) { ReleaseDC(nullptr, screen_); screen_ = nullptr;
            failWin("capture_error", "CreateCompatibleDC", 6); }
    }
    ~Capture() {
        if (bitmap_) { SelectObject(memory_, original_); DeleteObject(bitmap_); }
        if (backgroundBitmap_) DeleteObject(backgroundBitmap_);
        if (memory_) DeleteDC(memory_);
        if (screen_) ReleaseDC(nullptr, screen_);
    }
    Capture(const Capture &) = delete;
    Capture &operator=(const Capture &) = delete;
    RECT recordBackground() {
        backgroundRect_.left = GetSystemMetrics(SM_XVIRTUALSCREEN);
        backgroundRect_.top = GetSystemMetrics(SM_YVIRTUALSCREEN);
        const int width = GetSystemMetrics(SM_CXVIRTUALSCREEN);
        const int height = GetSystemMetrics(SM_CYVIRTUALSCREEN);
        if (width <= 0 || height <= 0 || width > 8192 || height > 8192 ||
            static_cast<std::uint64_t>(width) * height > 16777216)
            throw Failure("capture_error", "Private desktop exceeds background capture limit", 6);
        backgroundRect_.right = backgroundRect_.left + width;
        backgroundRect_.bottom = backgroundRect_.top + height;
        resize(width, height);
        if (!BitBlt(memory_, 0, 0, width, height, screen_, backgroundRect_.left, backgroundRect_.top,
                    SRCCOPY | CAPTUREBLT) || !GdiFlush())
            failWin("capture_error", "Capture prelaunch desktop background", 6);
        // Retain the original DIB without copying it; the capture DC is reused
        // for the target after launch. No background pixels are written to disk.
        SelectObject(memory_, original_);
        backgroundBitmap_ = bitmap_; backgroundPixels_ = pixels_;
        bitmap_ = nullptr; pixels_ = nullptr; original_ = nullptr;
        width_ = 0; height_ = 0;
        return backgroundRect_;
    }
    bool grab(const Window &w, const std::wstring &intent, std::string &reason) {
        if (!backgroundPixels_ || w.screen.left < backgroundRect_.left ||
            w.screen.top < backgroundRect_.top || w.screen.right > backgroundRect_.right ||
            w.screen.bottom > backgroundRect_.bottom) {
            reason = "client_outside_prelaunch_background";
            return false;
        }
        if (!unoccluded(w, reason)) return false;
        DWORD_PTR response = 0;
        SetLastError(ERROR_SUCCESS);
        if (!SendMessageTimeoutW(w.hwnd, WM_NULL, 0, 0, SMTO_ABORTIFHUNG | SMTO_BLOCK,
                                 100, &response)) {
            reason = winError("WM_NULL responsiveness check");
            return false;
        }
        resize(w.client.right, w.client.bottom);
        if (!BitBlt(memory_, 0, 0, width_, height_, screen_, w.screen.left, w.screen.top,
                    SRCCOPY | CAPTUREBLT) || !GdiFlush()) {
            reason = winError("BitBlt/GdiFlush");
            return false;
        }
        const auto after = inspectWindow(w.hwnd, w.pid, intent);
        if (!after.rejection.empty() || !sameGeometry(w, after)) {
            reason = "window_changed_during_capture";
            return false;
        }
        if (!unoccluded(after, reason)) return false;
        captureOrigin_ = {w.screen.left, w.screen.top};
        // BI_RGB's fourth byte is not surface alpha. Make the evidence opaque;
        // never synthesize, repaint or replace any RGB component.
        for (std::size_t i = 0; i < static_cast<std::size_t>(width_) * height_; ++i)
            pixels_[i] |= 0xff000000u;
        return true;
    }
    Pixels analyze(bool compare) {
        Pixels result;
        std::array<unsigned, 4096> histogram{};
        std::array<bool, 48> tiles{};
        unsigned minLuma = 255, maxLuma = 0, changed = 0;
        std::uint64_t differences = 0;
        for (int gy = 0; gy < kGridHeight; ++gy) {
            const int y = (2 * gy + 1) * height_ / (2 * kGridHeight);
            for (int gx = 0; gx < kGridWidth; ++gx) {
                const int x = (2 * gx + 1) * width_ / (2 * kGridWidth);
                const auto color = pixels_[static_cast<std::size_t>(y) * width_ + x];
                const unsigned b = color & 255, g = (color >> 8) & 255, r = (color >> 16) & 255;
                const auto index = static_cast<std::size_t>(gy) * kGridWidth + gx;
                const int backgroundX = captureOrigin_.x + x - backgroundRect_.left;
                const int backgroundY = captureOrigin_.y + y - backgroundRect_.top;
                const auto backdrop = backgroundPixels_[static_cast<std::size_t>(backgroundY) *
                    (backgroundRect_.right - backgroundRect_.left) + backgroundX];
                const int backgroundDistance = std::max({
                    std::abs(static_cast<int>(b) - static_cast<int>(backdrop & 255)),
                    std::abs(static_cast<int>(g) - static_cast<int>((backdrop >> 8) & 255)),
                    std::abs(static_cast<int>(r) - static_cast<int>((backdrop >> 16) & 255))});
                foreground_[index] = backgroundDistance > 12;
                // Wallpaper visible through a blank transparent client must
                // contribute neither colors nor contrast/structure evidence.
                if (foreground_[index]) {
                    ++result.backgroundDifferentSamples;
                    ++histogram[((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)];
                    const unsigned luma = (77 * r + 150 * g + 29 * b) >> 8;
                    minLuma = std::min(minLuma, luma); maxLuma = std::max(maxLuma, luma);
                }
                if (compare) {
                    const auto previous = samples_[index];
                    const int db = std::abs(static_cast<int>(b) - static_cast<int>(previous & 255));
                    const int dg = std::abs(static_cast<int>(g) - static_cast<int>((previous >> 8) & 255));
                    const int dr = std::abs(static_cast<int>(r) - static_cast<int>((previous >> 16) & 255));
                    if (std::max({db, dg, dr}) > 12) ++changed;
                    differences += db + dg + dr;
                }
                samples_[index] = color;
                bool edge = false;
                for (const auto neighbor : {gx > 0 ? index - 1 : index,
                                           gy > 0 ? index - kGridWidth : index}) {
                    if (!foreground_[index] || !foreground_[neighbor]) continue;
                    const auto c = samples_[neighbor];
                    const int distance = std::abs(static_cast<int>(b) - static_cast<int>(c & 255)) +
                        std::abs(static_cast<int>(g) - static_cast<int>((c >> 8) & 255)) +
                        std::abs(static_cast<int>(r) - static_cast<int>((c >> 16) & 255));
                    if (distance >= 60) { ++result.contrastEdges; edge = true; }
                }
                if (edge) tiles[(gy * 6 / kGridHeight) * 8 + gx * 8 / kGridWidth] = true;
            }
        }
        unsigned dominant = 0;
        for (const auto count : histogram) {
            if (count) ++result.quantizedColors;
            dominant = std::max(dominant, count);
        }
        for (const bool tile : tiles) if (tile) ++result.occupiedTiles;
        if (result.backgroundDifferentSamples) {
            result.dominantFraction = static_cast<double>(dominant) / result.backgroundDifferentSamples;
            result.luminanceRange = maxLuma - minLuma;
        }
        result.nonblank = result.backgroundDifferentSamples >= 64 && result.luminanceRange >= 24 &&
                          result.quantizedColors >= 4 && result.dominantFraction < 0.997 &&
                          result.contrastEdges >= 24 && result.occupiedTiles >= 6;
        if (compare) {
            result.changedFraction = static_cast<double>(changed) / kSamples;
            result.meanDifference = static_cast<double>(differences) / (kSamples * 3);
        }
        return result;
    }
    void save(const std::wstring &path) const {
        Handle file(CreateFileW(fileApiPath(path).c_str(), GENERIC_WRITE, FILE_SHARE_READ,
                                nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
        if (!file) failWin("evidence_io_error", "Create BMP", 7);
        BITMAPFILEHEADER header{};
        header.bfType = 0x4d42;
        header.bfOffBits = sizeof(header) + sizeof(BITMAPINFOHEADER);
        header.bfSize = header.bfOffBits + width_ * height_ * 4;
        const auto info = bitmapInfo(width_, height_);
        writeAll(file.get(), &header, sizeof(header));
        writeAll(file.get(), &info.bmiHeader, sizeof(info.bmiHeader));
        writeAll(file.get(), pixels_, static_cast<std::size_t>(width_) * height_ * 4);
        if (!FlushFileBuffers(file.get())) failWin("evidence_io_error", "Flush BMP", 7);
    }
private:
    static BITMAPINFO bitmapInfo(int width, int height) {
        BITMAPINFO info{};
        info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        info.bmiHeader.biWidth = width;
        info.bmiHeader.biHeight = -height;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        info.bmiHeader.biCompression = BI_RGB;
        info.bmiHeader.biSizeImage = width * height * 4;
        return info;
    }
    void resize(int width, int height) {
        if (width == width_ && height == height_) return;
        if (bitmap_) { SelectObject(memory_, original_); DeleteObject(bitmap_); bitmap_ = nullptr; }
        const auto info = bitmapInfo(width, height);
        bitmap_ = CreateDIBSection(screen_, &info, DIB_RGB_COLORS,
                                   reinterpret_cast<void **>(&pixels_), nullptr, 0);
        if (!bitmap_) failWin("capture_error", "CreateDIBSection", 6);
        original_ = SelectObject(memory_, bitmap_);
        if (!original_ || original_ == HGDI_ERROR) failWin("capture_error", "SelectObject", 6);
        width_ = width; height_ = height;
    }
    HDC screen_ = nullptr, memory_ = nullptr;
    HBITMAP bitmap_ = nullptr;
    HGDIOBJ original_ = nullptr;
    std::uint32_t *pixels_ = nullptr;
    HBITMAP backgroundBitmap_ = nullptr;
    std::uint32_t *backgroundPixels_ = nullptr;
    RECT backgroundRect_{};
    POINT captureOrigin_{};
    int width_ = 0, height_ = 0;
    std::array<std::uint32_t, kSamples> samples_{};
    std::array<bool, kSamples> foreground_{};
};

struct Module {
    std::wstring name, path, resolved;
    std::string origin, resolutionError;
    std::uintptr_t base = 0;
    DWORD size = 0;
};
struct Candidate {
    Window window;
    ULONGLONG firstSeen = 0, lastSeen = 0;
    unsigned observations = 0;
    std::vector<std::string> rejections;
};
struct EnvironmentOrder {
    bool operator()(const std::wstring &a, const std::wstring &b) const {
        return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_LESS_THAN;
    }
};
struct State {
    ULONGLONG start = GetTickCount64(), launchAt = 0, capturedAt = 0, modulesAt = 0;
    ULONGLONG stableFor = 0;
    ULONGLONG backgroundAt = 0;
    bool backgroundRecorded = false;
    RECT backgroundRect{};
    std::wstring requested, resolved, processImage, stage, out, intent, flag, desktop;
    std::wstring dataDir;
    std::wstring windows, system, renderer = L"default";
    std::string status = "initializing", reason;
    int exit = 6;
    bool outputReady = false, clean = false, dpiAware = false, imageBound = false;
    bool captured = false, moduleOK = false, modulesComplete = false, observedExit = false;
    bool cleanupOK = true, closePosted = false, controlled = false, jobTerminated = false;
    bool terminationAttempted = false, terminationApiSucceeded = false;
    DWORD terminationError = ERROR_SUCCESS;
    bool natural = false, haveExitCode = false, candidatesTruncated = false;
    DWORD pid = 0, processExitCode = 0, jobActiveBeforeClose = 0;
    std::string cleanupMethod = "not_launched";
    BY_HANDLE_FILE_INFORMATION fileInfo{};
    std::map<std::wstring, std::wstring, EnvironmentOrder> childEnvironment;
    std::vector<std::wstring> removedEnvironment;
    std::vector<std::string> errors, moduleErrors;
    std::vector<Module> modules;
    std::vector<Candidate> candidates;
    Window selected, lastWindow;
    Pixels pixels;
    unsigned polls = 0, captureAttempts = 0, stableSamples = 0, desktopWindowCount = 0;
    std::string lastCaptureReason;
    ULONGLONG elapsed() const { return GetTickCount64() - start; }
};
struct Process {
    Handle process, thread, job;
    ~Process() {
        // Exception safety, including a child still suspended at a launch failure.
        if (process && WaitForSingleObject(process.get(), 0) == WAIT_TIMEOUT)
            TerminateProcess(process.get(), kControlledExit);
        // The job contains only the child created below and its descendants.
    }
};

void prepareOutput(State &s, Handle &directory) {
    if (!absoluteLocalPath(s.out)) throw Failure("invalid_arguments", "Output must be an absolute local path", 2);
    directory.reset(CreateFileW(fileApiPath(s.out).c_str(), FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES,
                                FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                                FILE_FLAG_BACKUP_SEMANTICS, nullptr));
    if (!directory) failWin("invalid_arguments", "Open existing output directory", 2);
    s.out = finalPath(directory.get());
    BY_HANDLE_FILE_INFORMATION info{};
    if (!GetFileInformationByHandle(directory.get(), &info) || !(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY))
        throw Failure("invalid_arguments", "Output is not a directory", 2);
    WIN32_FIND_DATAW entry{};
    const HANDLE search = FindFirstFileW(fileApiPath(s.out + L"\\*").c_str(), &entry);
    if (search == INVALID_HANDLE_VALUE) {
        if (GetLastError() != ERROR_FILE_NOT_FOUND) failWin("invalid_arguments", "Inspect empty output", 2);
    } else {
        bool empty = true;
        do {
            if (std::wcscmp(entry.cFileName, L".") && std::wcscmp(entry.cFileName, L"..")) { empty = false; break; }
        } while (FindNextFileW(search, &entry));
        const DWORD error = GetLastError();
        FindClose(search);
        if (!empty) throw Failure("invalid_arguments", "Output directory must be empty; refusing to overwrite evidence", 2);
        if (error != ERROR_NO_MORE_FILES) throw Failure("invalid_arguments", winError("Inspect output", error), 2);
    }
    s.outputReady = true;
}
void bindExecutable(State &s, Handle &exe) {
    if (!absoluteLocalPath(s.requested) || !equalPath(leafPath(plainPath(s.requested)), L"gxde-aios-desktop.exe"))
        throw Failure("invalid_arguments", "Only an absolute local gxde-aios-desktop.exe may be launched", 2);
    // Keep this handle open through capture. Denying write/delete prevents EXE
    // replacement between path validation, CreateProcess and parent hash binding.
    exe.reset(CreateFileW(fileApiPath(s.requested).c_str(), GENERIC_READ, FILE_SHARE_READ,
                          nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!exe) failWin("invalid_arguments", "Open shipped EXE", 2);
    s.resolved = finalPath(exe.get());
    if (!equalPath(leafPath(s.resolved), L"gxde-aios-desktop.exe"))
        throw Failure("invalid_arguments", "Resolved executable name differs from shipped EXE", 2);
    s.stage = parentPath(s.resolved);
    if (under(s.out, s.stage) || under(s.stage, s.out))
        throw Failure("invalid_arguments", "Output and release directories must not overlap", 2);
    if (!GetFileInformationByHandle(exe.get(), &s.fileInfo)) failWin("invalid_arguments", "EXE file identity", 2);
    IMAGE_DOS_HEADER dos{};
    DWORD n = 0;
    if (!ReadFile(exe.get(), &dos, sizeof(dos), &n, nullptr) || n != sizeof(dos) ||
        dos.e_magic != IMAGE_DOS_SIGNATURE || dos.e_lfanew < static_cast<LONG>(sizeof(dos)))
        throw Failure("invalid_arguments", "Executable has no valid DOS/PE header", 2);
    LARGE_INTEGER offset{};
    offset.QuadPart = dos.e_lfanew;
    if (!SetFilePointerEx(exe.get(), offset, nullptr, FILE_BEGIN)) failWin("invalid_arguments", "Read PE offset", 2);
    IMAGE_NT_HEADERS64 pe{};
    if (!ReadFile(exe.get(), &pe, sizeof(pe), &n, nullptr) || n != sizeof(pe) || pe.Signature != IMAGE_NT_SIGNATURE ||
        pe.FileHeader.Machine != IMAGE_FILE_MACHINE_AMD64 || pe.OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC ||
        !(pe.FileHeader.Characteristics & IMAGE_FILE_EXECUTABLE_IMAGE) || (pe.FileHeader.Characteristics & IMAGE_FILE_DLL))
        throw Failure("invalid_arguments", "Expected a native x64 Windows executable", 2);
}
void prepareEnvironment(State &s) {
    s.clean = environmentValue(L"GXDE_BOOT_PROBE_CLEAN_ENV") == L"1";
    if (!s.clean) throw Failure("environment_error", "Require GXDE_BOOT_PROBE_CLEAN_ENV=1 from an explicit clean isolated runner", 2);
    const auto renderer = environmentValue(L"GXDE_BOOT_PROBE_RENDERER");
    if (!renderer.empty() && renderer != L"default" && renderer != L"software")
        throw Failure("environment_error", "Unknown explicit renderer request", 2);
    if (renderer == L"software") {
        if (environmentValue(L"QT_QUICK_BACKEND") != L"software")
            throw Failure("environment_error", "Software diagnostic requires exact QT_QUICK_BACKEND=software", 2);
        s.renderer = renderer;
    }
    s.desktop = desktopName();
    s.windows = windowsDirectory(false);
    s.system = windowsDirectory(true);
    s.dpiAware = SetProcessDPIAware() != FALSE;
    if (!s.dpiAware) failWin("environment_error", "SetProcessDPIAware(probe only)", 2);
    // Only caller-attested private transport/font/runtime variables cross into
    // the child. Do not inherit DSH URLs/tokens, PATH, WINEPATH, Qt/QML paths,
    // style switches, or unrelated application configuration.
    constexpr const wchar_t *allowed[] = {
        L"DISPLAY", L"XAUTHORITY", L"WINEPREFIX", L"WINEARCH", L"WINELOADER", L"WINESERVER", L"WINEDEBUG",
        L"HOME", L"XDG_RUNTIME_DIR", L"XDG_CONFIG_HOME", L"XDG_CACHE_HOME", L"XDG_DATA_HOME", L"TMPDIR",
        L"FONTCONFIG_FILE", L"FONTCONFIG_PATH", L"LIBGL_ALWAYS_SOFTWARE", L"LP_NUM_THREADS",
        L"LANG", L"LC_ALL", L"LC_CTYPE", L"TZ"
    };
    for (const auto *name : allowed) {
        auto value = environmentValue(name);
        if (!value.empty()) s.childEnvironment.emplace(name, std::move(value));
    }
    s.childEnvironment[L"SystemRoot"] = s.windows;
    s.childEnvironment[L"WINDIR"] = s.windows;
    s.childEnvironment[L"SystemDrive"] = s.windows.substr(0, 2);
    s.childEnvironment[L"PATH"] = s.system + L";" + s.windows;
    s.childEnvironment[L"OS"] = L"Windows_NT";
    s.childEnvironment[L"TEMP"] = s.out + L"\\temp";
    s.childEnvironment[L"TMP"] = s.out + L"\\temp";
    if (!CreateDirectoryW(fileApiPath(s.out + L"\\temp").c_str(), nullptr))
        failWin("evidence_io_error", "Create private temporary directory", 7);
    // Profile registry/known folders belong to the clean prefix. Preserve only
    // these Windows profile paths, never arbitrary environment credentials.
    for (const auto *name : {L"USERPROFILE", L"APPDATA", L"LOCALAPPDATA", L"PROGRAMDATA"}) {
        const auto value = environmentValue(name);
        if (!value.empty()) s.childEnvironment[name] = value;
    }
    s.childEnvironment[L"QSG_INFO"] = L"1";
    if (s.renderer == L"software") s.childEnvironment[L"QT_QUICK_BACKEND"] = L"software";
    LPWCH block = GetEnvironmentStringsW();
    if (!block) failWin("environment_error", "Read inherited environment names", 2);
    try {
        for (const wchar_t *p = block; *p; p += std::wcslen(p) + 1) {
            const wchar_t *equals = std::wcschr(p + (*p == L'=' ? 1 : 0), L'=');
            if (!equals) continue;
            std::wstring name(p, equals);
            bool kept = false;
            for (const auto &item : s.childEnvironment) if (equalPath(name, item.first)) { kept = true; break; }
            if (!kept) s.removedEnvironment.push_back(std::move(name));
        }
    } catch (...) { FreeEnvironmentStringsW(block); throw; }
    FreeEnvironmentStringsW(block);
}
void launch(State &s, Process &p) {
    p.job.reset(CreateJobObjectW(nullptr, nullptr));
    if (!p.job) failWin("launch_error", "Create owned job", 3);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(p.job.get(), JobObjectExtendedLimitInformation, &limits, sizeof(limits)))
        failWin("launch_error", "Set kill-on-close job", 3);
    SECURITY_ATTRIBUTES security{sizeof(security), nullptr, TRUE};
    Handle stdoutFile(CreateFileW(fileApiPath(s.out + L"\\stdout.log").c_str(), GENERIC_WRITE,
                                 FILE_SHARE_READ | FILE_SHARE_WRITE, &security, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    Handle stderrFile(CreateFileW(fileApiPath(s.out + L"\\stderr.log").c_str(), GENERIC_WRITE,
                                 FILE_SHARE_READ | FILE_SHARE_WRITE, &security, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    Handle stdinFile(CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!stdoutFile || !stderrFile || !stdinFile) failWin("evidence_io_error", "Open child diagnostic streams", 7);
    SIZE_T attributeSize = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &attributeSize);
    if (!attributeSize) failWin("launch_error", "Size inherited-handle attributes", 3);
    std::vector<BYTE> attributes(attributeSize);
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = stdinFile.get();
    startup.StartupInfo.hStdOutput = stdoutFile.get();
    startup.StartupInfo.hStdError = stderrFile.get();
    startup.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attributes.data());
    if (!InitializeProcThreadAttributeList(startup.lpAttributeList, 1, 0, &attributeSize))
        failWin("launch_error", "Initialize inherited-handle attributes", 3);
    const HANDLE inherited[] = {stdinFile.get(), stdoutFile.get(), stderrFile.get()};
    if (!UpdateProcThreadAttribute(startup.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   const_cast<HANDLE *>(inherited), sizeof(inherited), nullptr, nullptr)) {
        const DWORD error = GetLastError();
        DeleteProcThreadAttributeList(startup.lpAttributeList);
        throw Failure("launch_error", winError("Restrict inherited handles", error), 3);
    }
    std::vector<wchar_t> environment;
    // Windows requires case-insensitively sorted environment entries.
    for (const auto &item : s.childEnvironment) {
        environment.insert(environment.end(), item.first.begin(), item.first.end()); environment.push_back(L'=');
        environment.insert(environment.end(), item.second.begin(), item.second.end()); environment.push_back(L'\0');
    }
    environment.push_back(L'\0');
    std::wstring command = L"\"" + s.resolved + L"\" " + s.flag;
    if (!s.dataDir.empty()) {
        // Quotes are invalid in local paths. Double trailing backslashes before the CRT closing quote.
        command += L" --data-dir \"" + s.dataDir;
        command.append(s.dataDir.size() - s.dataDir.find_last_not_of(L'\\') - 1, L'\\');
        command += L'"';
    }
    PROCESS_INFORMATION child{};
    const BOOL created = CreateProcessW(s.resolved.c_str(), command.data(), nullptr, nullptr, TRUE,
        CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
        environment.data(), s.out.c_str(), &startup.StartupInfo, &child);
    const DWORD error = GetLastError();
    DeleteProcThreadAttributeList(startup.lpAttributeList);
    if (!created) throw Failure("launch_error", winError("CreateProcessW(explicit EXE)", error), 3);
    p.process.reset(child.hProcess); p.thread.reset(child.hThread); s.pid = child.dwProcessId;
    s.launchAt = s.elapsed();
    if (!AssignProcessToJobObject(p.job.get(), p.process.get())) failWin("launch_error", "Assign only owned child to job", 3);
    std::wstring image(32768, L'\0');
    DWORD size = static_cast<DWORD>(image.size());
    if (!QueryFullProcessImageNameW(p.process.get(), 0, image.data(), &size)) failWin("launch_error", "Query child image path", 3);
    image.resize(size); s.processImage = plainPath(image);
    Handle processImage(CreateFileW(fileApiPath(s.processImage).c_str(), GENERIC_READ, FILE_SHARE_READ,
                                   nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!processImage) failWin("launch_error", "Bind process image file", 3);
    BY_HANDLE_FILE_INFORMATION identity{};
    if (!GetFileInformationByHandle(processImage.get(), &identity)) failWin("launch_error", "Query process image identity", 3);
    s.imageBound = equalPath(finalPath(processImage.get()), s.resolved) &&
        identity.dwVolumeSerialNumber == s.fileInfo.dwVolumeSerialNumber &&
        identity.nFileIndexHigh == s.fileInfo.nFileIndexHigh && identity.nFileIndexLow == s.fileInfo.nFileIndexLow;
    if (!s.imageBound) throw Failure("launch_error", "Launched process image does not match locked shipped EXE", 3);
    if (ResumeThread(p.thread.get()) == static_cast<DWORD>(-1)) failWin("launch_error", "Resume owned child", 3);
    p.thread.reset();
}
void collectModules(State &s) {
    s.modulesAt = s.elapsed(); s.modules.clear(); s.moduleErrors.clear();
    s.moduleOK = false; s.modulesComplete = false;
    Handle snapshot(CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, s.pid));
    if (!snapshot) failWin("module_error", "Create target module snapshot", 6);
    MODULEENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    if (!Module32FirstW(snapshot.get(), &entry)) failWin("module_error", "Read first target module", 6);
    std::array<bool, kRequiredModules.size()> required{};
    bool imageFound = false;
    do {
        Module module;
        module.name = entry.szModule; module.path = plainPath(entry.szExePath);
        module.base = reinterpret_cast<std::uintptr_t>(entry.modBaseAddr); module.size = entry.modBaseSize;
        Handle file(CreateFileW(fileApiPath(module.path).c_str(), FILE_READ_ATTRIBUTES,
                               FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                               nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
        if (file) {
            try { module.resolved = finalPath(file.get()); }
            catch (const std::exception &error) { module.resolutionError = error.what(); }
        } else module.resolutionError = winError("Resolve loaded module");
        const bool stage = !module.resolved.empty() && under(module.resolved, s.stage);
        // OS DLLs are reported separately by the Windows loader's system path;
        // Wine may back these paths with its own Unix-side builtin DLL files.
        const bool system = under(module.path, s.system) || under(module.path, s.windows + L"\\SysWOW64") ||
                            under(module.path, s.windows + L"\\WinSxS");
        module.origin = stage ? "stage" : system ? "windows" : "unexpected";
        if (module.origin == "unexpected") s.moduleErrors.push_back("Loaded module outside release/Windows: " + utf8(module.path));
        if (stage && equalPath(module.resolved, s.resolved)) imageFound = true;
        for (std::size_t i = 0; i < kRequiredModules.size(); ++i) {
            if (equalPath(module.name, kRequiredModules[i])) {
                required[i] = stage;
                if (!stage) s.moduleErrors.push_back("Required Qt module not stage-local: " + utf8(module.path));
            }
        }
        // No Qt/QML DLL is allowed to masquerade as a Windows OS library.
        const auto name = lowerAscii(module.name);
        if (!stage && (name.compare(0, 2, L"qt") == 0 || name == L"qwindows.dll"))
            s.moduleErrors.push_back("Qt module resolved outside release: " + utf8(module.path));
        s.modules.push_back(std::move(module));
    } while (Module32NextW(snapshot.get(), &entry));
    if (GetLastError() != ERROR_NO_MORE_FILES) failWin("module_error", "Read complete target module snapshot", 6);
    s.modulesComplete = true;
    if (!imageFound) s.moduleErrors.push_back("Locked EXE absent from target module snapshot");
    for (std::size_t i = 0; i < required.size(); ++i)
        if (!required[i]) s.moduleErrors.push_back("Missing stage-local module: " + utf8(kRequiredModules[i]));
    s.moduleOK = s.moduleErrors.empty();
}
void remember(State &s, const Window &window) {
    auto found = std::find_if(s.candidates.begin(), s.candidates.end(), [&](const Candidate &c) {
        return c.window.hwnd == window.hwnd;
    });
    if (found == s.candidates.end()) {
        if (s.candidates.size() >= 128) { s.candidatesTruncated = true; return; }
        Candidate candidate; candidate.firstSeen = s.elapsed(); candidate.window = window;
        s.candidates.push_back(std::move(candidate)); found = s.candidates.end() - 1;
    }
    found->window = window; found->lastSeen = s.elapsed(); ++found->observations;
    if (!window.rejection.empty() &&
        std::find(found->rejections.begin(), found->rejections.end(), window.rejection) == found->rejections.end())
        found->rejections.push_back(window.rejection);
}
bool exited(State &s, const Process &p) {
    const DWORD wait = WaitForSingleObject(p.process.get(), 0);
    if (wait == WAIT_FAILED) failWin("process_error", "Check owned process", 6);
    if (wait != WAIT_OBJECT_0) return false;
    s.observedExit = !s.captured;
    s.haveExitCode = GetExitCodeProcess(p.process.get(), &s.processExitCode) != FALSE;
    return true;
}
void waitForCapture(State &s, Process &p, Capture &capture) {
    Window previous;
    bool previousNonblank = false, sawMatching = false, sawWrongMode = false;
    ULONGLONG stableSince = 0;
    const auto deadline = GetTickCount64() + kRenderTimeoutMs;
    while (GetTickCount64() < deadline) {
        if (exited(s, p)) throw Failure("process_exited", "Product exited before a qualified capture", 4);
        Enumeration enumeration{s.pid, &s.intent, {}};
        if (!EnumWindows(enumerateOwned, reinterpret_cast<LPARAM>(&enumeration)) || enumeration.failed)
            throw Failure("window_error", "Cannot enumerate owned desktop windows", 6);
        ++s.polls; s.desktopWindowCount = enumeration.total;
        s.candidatesTruncated = s.candidatesTruncated || enumeration.overflow;
        Window *candidate = nullptr;
        unsigned matches = 0;
        for (auto &window : enumeration.windows) {
            if (window.rejection == "wrong_mode_title") sawWrongMode = true;
            if (window.rejection.empty()) { candidate = &window; ++matches; sawMatching = true; }
            else remember(s, window);
        }
        if (matches == 1 && !enumeration.overflow) {
            s.lastWindow = *candidate; ++s.captureAttempts;
            std::string problem;
            if (capture.grab(*candidate, s.intent, problem)) {
                const bool comparable = previousNonblank && sameGeometry(previous, *candidate);
                s.pixels = capture.analyze(comparable);
                const bool steady = comparable && s.pixels.nonblank &&
                    s.pixels.changedFraction <= 0.005 && s.pixels.meanDifference <= 0.75;
                if (!steady) { stableSince = GetTickCount64(); s.stableSamples = 1; }
                else ++s.stableSamples;
                s.stableFor = GetTickCount64() - stableSince;
                previous = *candidate; previousNonblank = s.pixels.nonblank;
                candidate->rejection = s.pixels.nonblank ? "waiting_for_stable_pixels" : "blank_or_insufficient_pixel_structure";
                s.lastCaptureReason = candidate->rejection;
                if (steady && s.stableFor >= kStableMs && s.stableSamples >= 6) {
                    // Take the real module snapshot BEFORE the saved final frame,
                    // not after cleanup when PID/HWND may no longer exist.
                    collectModules(s);
                    const auto finalWindow = inspectWindow(candidate->hwnd, s.pid, s.intent);
                    if (finalWindow.rejection.empty() && sameGeometry(*candidate, finalWindow) &&
                        capture.grab(finalWindow, s.intent, problem)) {
                        const auto finalPixels = capture.analyze(true);
                        if (finalPixels.nonblank && finalPixels.changedFraction <= 0.005 && finalPixels.meanDifference <= 0.75) {
                            if (exited(s, p)) throw Failure("process_exited", "Product exited during final capture", 4);
                            s.selected = finalWindow; s.pixels = finalPixels;
                            s.capturedAt = s.elapsed();
                            capture.save(s.out + L"\\window.bmp");
                            s.captured = true;
                            s.lastCaptureReason = "qualified_background_distinct_pixels";
                            candidate->rejection.clear(); remember(s, *candidate);
                            s.status = s.moduleOK ? "ok" : "module_validation_failed";
                            s.reason = s.moduleOK ? "Owned requested window has stable nonblank unoccluded client pixels and stage-local Qt modules"
                                                  : "Captured real pixels, but module binding failed";
                            s.exit = s.moduleOK ? 0 : 6;
                            return;
                        }
                        problem = "pixels_changed_after_module_snapshot";
                    } else if (problem.empty()) problem = "window_changed_after_module_snapshot";
                    previousNonblank = false; s.stableFor = 0; s.stableSamples = 0;
                    candidate->rejection = problem; s.lastCaptureReason = problem;
                }
            } else {
                previousNonblank = false; s.stableFor = 0; s.stableSamples = 0;
                candidate->rejection = problem; s.lastCaptureReason = problem;
            }
            remember(s, *candidate);
        } else {
            previousNonblank = false; s.stableFor = 0; s.stableSamples = 0;
            s.lastCaptureReason = matches > 1 ? "ambiguous_requested_windows" : "no_eligible_requested_window";
            for (auto &window : enumeration.windows) if (window.rejection.empty()) {
                window.rejection = s.lastCaptureReason; remember(s, window);
            }
        }
        const auto now = GetTickCount64();
        if (now >= deadline) break;
        const DWORD remaining = static_cast<DWORD>(std::min<ULONGLONG>(kPollMs, deadline - now));
        const DWORD waited = WaitForSingleObject(p.process.get(), remaining);
        if (waited == WAIT_FAILED) failWin("process_error", "Bounded process wait", 6);
    }
    if (exited(s, p)) throw Failure("process_exited", "Product exited at render deadline", 4);
    const std::string reason = !sawMatching ? (sawWrongMode ? "wrong_mode_only" : "no_requested_root_hwnd")
                                           : "requested_window_never_reached_stable_nonblank_unoccluded_pixels";
    throw Failure("timeout", reason + ": " + s.lastCaptureReason, 5);
}
void cleanup(State &s, Process &p) {
    if (!p.process) return;
    DWORD wait = WaitForSingleObject(p.process.get(), 0);
    if (wait == WAIT_OBJECT_0) {
        s.cleanupMethod = "already_exited";
        if (!s.captured) s.observedExit = true;
    }
    else {
        // Never send WM_CLOSE to a splash, unknown candidate, another PID, or
        // HWND recycled after our capture. A hung/no-window child is terminated
        // through the retained process handle instead.
        HWND hwnd = s.captured ? s.selected.hwnd : s.lastWindow.hwnd;
        if (wait == WAIT_TIMEOUT && hwnd) {
            const auto window = inspectWindow(hwnd, s.pid, s.intent);
            if (window.rejection.empty()) {
                s.closePosted = PostMessageW(hwnd, WM_CLOSE, 0, 0) != FALSE;
                if (!s.closePosted) s.errors.push_back(winError("Post owned WM_CLOSE"));
                else wait = WaitForSingleObject(p.process.get(), kCloseMs);
            }
        }
        if (wait == WAIT_OBJECT_0) s.cleanupMethod = "wm_close_exit";
        else {
            s.terminationAttempted = true;
            s.cleanupMethod = "termination_attempted";
            s.terminationApiSucceeded = TerminateProcess(p.process.get(), kControlledExit) != FALSE;
            if (!s.terminationApiSucceeded) {
                s.terminationError = GetLastError();
                if (WaitForSingleObject(p.process.get(), 0) != WAIT_OBJECT_0)
                    s.errors.push_back(winError("Terminate owned process", s.terminationError));
            }
            wait = WaitForSingleObject(p.process.get(), kTerminateMs);
            if (wait != WAIT_OBJECT_0) { s.cleanupOK = false; s.errors.push_back("Owned process did not exit within termination bound"); }
        }
    }
    if (WaitForSingleObject(p.process.get(), 0) == WAIT_OBJECT_0) {
        s.haveExitCode = GetExitCodeProcess(p.process.get(), &s.processExitCode) != FALSE;
        if (!s.haveExitCode) {
            s.cleanupOK = false;
            s.errors.push_back(winError("Read final owned process exit code"));
        }
    }
    // A process may exit or crash between the timed wait and TerminateProcess.
    // API success alone is not a termination claim; preserve its actual code.
    s.controlled = s.terminationApiSucceeded && s.haveExitCode && s.processExitCode == kControlledExit;
    s.natural = s.haveExitCode && s.processExitCode == 0 && !s.terminationApiSucceeded;
    if (s.terminationAttempted) {
        if (s.controlled) s.cleanupMethod = "controlled_termination";
        else if (s.haveExitCode && !s.terminationApiSucceeded) s.cleanupMethod = "unforced_exit_during_termination_attempt";
        else s.cleanupMethod = "termination_unconfirmed";
    }
    if (p.job) {
        JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting{};
        if (QueryInformationJobObject(p.job.get(), JobObjectBasicAccountingInformation, &accounting, sizeof(accounting), nullptr)) {
            s.jobActiveBeforeClose = accounting.ActiveProcesses;
            if (accounting.ActiveProcesses) {
                s.jobTerminated = TerminateJobObject(p.job.get(), kControlledExit) != FALSE;
                if (!s.jobTerminated) { s.cleanupOK = false; s.errors.push_back(winError("Terminate only owned job descendants")); }
            }
        } else s.errors.push_back(winError("Query owned job cleanup"));
        p.job.reset();
    }
    if (!s.cleanupOK) { s.status = "cleanup_failed"; s.reason = "Could not confirm bounded cleanup of owned process"; s.exit = 7; }
}

void emitRect(std::ostream &out, const RECT &r) {
    out << "{\"left\":" << r.left << ",\"top\":" << r.top << ",\"right\":" << r.right
        << ",\"bottom\":" << r.bottom << ",\"width\":" << r.right - r.left << ",\"height\":" << r.bottom - r.top << '}';
}
void emitWindow(std::ostream &out, const Window &w) {
    out << "{\"hwnd\":" << json(hex(reinterpret_cast<std::uintptr_t>(w.hwnd)))
        << ",\"root_hwnd\":" << json(hex(reinterpret_cast<std::uintptr_t>(w.root)))
        << ",\"owner_hwnd\":" << json(hex(reinterpret_cast<std::uintptr_t>(w.owner)))
        << ",\"pid\":" << w.pid << ",\"title\":" << json(w.title) << ",\"class_name\":" << json(w.className)
        << ",\"style\":" << json(hex(static_cast<std::uintptr_t>(w.style)))
        << ",\"ex_style\":" << json(hex(static_cast<std::uintptr_t>(w.exStyle)))
        << ",\"visible\":" << boolean(w.visible) << ",\"minimized\":" << boolean(w.iconic)
        << ",\"rejection\":" << json(w.rejection) << ",\"client_rect\":";
    emitRect(out, w.client); out << ",\"screen_client_rect\":"; emitRect(out, w.screen); out << '}';
}
void emitPixels(std::ostream &out, const Pixels &p) {
    out << "{\"nonblank\":" << boolean(p.nonblank) << ",\"sample_count\":" << kSamples
        << ",\"background_different_samples\":" << p.backgroundDifferentSamples
        << ",\"background_channel_threshold\":12,\"required_background_different_samples\":64"
        << ",\"contrast_edges\":" << p.contrastEdges << ",\"occupied_tiles\":" << p.occupiedTiles
        << ",\"quantized_colors\":" << p.quantizedColors << ",\"luminance_range\":" << p.luminanceRange
        << ",\"dominant_fraction\":" << p.dominantFraction << ",\"changed_fraction\":" << p.changedFraction
        << ",\"mean_channel_difference\":" << p.meanDifference << '}';
}
template <typename T> void emitStrings(std::ostream &out, const T &values) {
    out << '[';
    bool first = true;
    for (const auto &value : values) { if (!first) out << ','; first = false; out << json(value); }
    out << ']';
}
std::string receipt(const State &s) {
    std::ostringstream out;
    out.imbue(std::locale::classic()); out << std::setprecision(8);
    out << "{\n\"schema_version\":1,\"status\":" << json(s.status) << ",\"reason\":" << json(s.reason)
        << ",\"probe_exit_code\":" << s.exit << ",\"intent\":" << json(s.intent)
        << ",\"arguments\":[" << json(s.requested) << ',' << json(s.flag) << ',' << json(s.out) << ']'
        << ",\"data_dir_argument_supplied\":" << boolean(!s.dataDir.empty())
        << ",\"elapsed_ms\":" << s.elapsed() << ",\"render_timeout_ms\":" << kRenderTimeoutMs
        << ",\n\"executable\":{\"requested_path\":" << json(s.requested) << ",\"resolved_path\":" << json(s.resolved)
        << ",\"stage_root\":" << json(s.stage) << ",\"process_image_path\":" << json(s.processImage)
        << ",\"pid\":" << s.pid << ",\"identity_bound\":" << boolean(s.imageBound)
        << ",\"sha256_binding\":\"parent-required\",\"file_identity\":{\"volume_serial\":"
        << s.fileInfo.dwVolumeSerialNumber << ",\"file_index\":"
        << json(hex((static_cast<std::uint64_t>(s.fileInfo.nFileIndexHigh) << 32) | s.fileInfo.nFileIndexLow))
        << ",\"size\":" << ((static_cast<std::uint64_t>(s.fileInfo.nFileSizeHigh) << 32) | s.fileInfo.nFileSizeLow) << "}}"
        << ",\n\"environment\":{\"clean_assertion\":" << boolean(s.clean)
        << ",\"isolation_enforced_by\":\"caller\",\"desktop\":" << json(s.desktop)
        << ",\"probe_dpi_aware\":" << boolean(s.dpiAware) << ",\"current_directory\":" << json(s.out)
        << ",\"renderer_request\":" << json(s.renderer) << ",\"child\":{";
    bool first = true;
    for (const auto &item : s.childEnvironment) {
        if (!first) out << ',';
        first = false;
        out << json(item.first) << ':' << json(item.second);
    }
    out << "},\"removed_names\":"; emitStrings(out, s.removedEnvironment); out << '}'
        << ",\n\"window\":";
    if (s.captured) emitWindow(out, s.selected); else out << "null";
    out << ",\"capture\":{\"saved\":" << boolean(s.captured)
        << ",\"file\":" << (s.captured ? "\"window.bmp\"" : "null")
        << ",\"method\":\"GDI screen BitBlt; fully on-monitor client; z-order unoccluded before and after\""
        << ",\"format\":\"top-down opaque BGRA32 BI_RGB BMP\",\"ui_content_claim\":false"
        << ",\"captured_at_ms\":" << s.capturedAt << ",\"stable_for_ms\":" << s.stableFor
        << ",\"background_recorded\":" << boolean(s.backgroundRecorded)
        << ",\"background_rect\":"; emitRect(out, s.backgroundRect); out
        << ",\"background_captured_before_launch\":" << boolean(s.backgroundRecorded && s.pid != 0)
        << ",\"background_captured_at_ms\":" << s.backgroundAt
        << ",\"background_policy\":\"Exclude unchanged prelaunch backdrop samples from all nonblank structure statistics; reject other intersecting windows above or below target\""
        << ",\"required_stable_ms\":" << kStableMs << ",\"stable_samples\":" << s.stableSamples
        << ",\"attempts\":" << s.captureAttempts << ",\"last_reason\":" << json(s.lastCaptureReason)
        << ",\"pixels\":"; emitPixels(out, s.pixels); out << '}'
        << ",\n\"module_validation\":{\"ok\":" << boolean(s.moduleOK)
        << ",\"complete\":" << boolean(s.modulesComplete) << ",\"snapshot_at_ms\":" << s.modulesAt
        << ",\"required\":"; emitStrings(out, kRequiredModules);
    out << ",\"errors\":"; emitStrings(out, s.moduleErrors); out << "},\"modules\":[";
    first = true;
    for (const auto &m : s.modules) {
        if (!first) out << ',';
        first = false;
        out << "{\"name\":" << json(m.name) << ",\"path\":" << json(m.path)
            << ",\"resolved_path\":" << json(m.resolved) << ",\"origin\":" << json(m.origin)
            << ",\"base_address\":" << json(hex(m.base)) << ",\"size\":" << m.size
            << ",\"resolution_error\":" << json(m.resolutionError) << '}';
    }
    out << "],\n\"window_candidates\":[";
    first = true;
    for (const auto &candidate : s.candidates) {
        if (!first) out << ',';
        first = false;
        out << "{\"first_seen_ms\":" << candidate.firstSeen << ",\"last_seen_ms\":" << candidate.lastSeen
            << ",\"observations\":" << candidate.observations << ",\"rejections_seen\":";
        emitStrings(out, candidate.rejections); out << ",\"window\":";
        emitWindow(out, candidate.window); out << '}';
    }
    out << "],\"window_enumeration\":{\"polls\":" << s.polls
        << ",\"last_desktop_window_count\":" << s.desktopWindowCount
        << ",\"candidate_history_truncated\":" << boolean(s.candidatesTruncated) << '}'
        << ",\n\"process\":{\"pid\":" << s.pid << ",\"launch_at_ms\":" << s.launchAt
        << ",\"exit_code\":";
    if (s.haveExitCode) out << s.processExitCode; else out << "null";
    out << ",\"exit_observed_before_capture\":" << boolean(s.observedExit)
        << ",\"cleanup\":{\"ok\":" << boolean(s.cleanupOK) << ",\"method\":" << json(s.cleanupMethod)
        << ",\"wm_close_posted\":" << boolean(s.closePosted) << ",\"natural_exit\":" << boolean(s.natural)
        << ",\"controlled_termination\":" << boolean(s.controlled)
        << ",\"termination_attempted\":" << boolean(s.terminationAttempted)
        << ",\"termination_api_succeeded\":" << boolean(s.terminationApiSucceeded)
        << ",\"termination_api_error\":";
    if (s.terminationAttempted && !s.terminationApiSucceeded) out << s.terminationError; else out << "null";
    out
        << ",\"controlled_exit_code\":" << kControlledExit
        << ",\"job_active_before_close\":" << s.jobActiveBeforeClose
        << ",\"owned_descendants_terminated\":" << boolean(s.jobTerminated) << "}}"
        << ",\n\"errors\":"; emitStrings(out, s.errors); out << "\n}\n";
    return out.str();
}
void stderrUtf8(const std::string &message) {
    std::fwrite(message.data(), 1, message.size(), stderr);
    std::fputc('\n', stderr);
}
} // namespace

int wmain(int argc, wchar_t **argv) {
    if (argc != 4 && (argc != 6 || std::wcscmp(argv[4], L"--data-dir") != 0)) {
        stderrUtf8("Usage: boot-probe.exe <absolute gxde-aios-desktop.exe> <--chat|--portal|--todo> <absolute existing empty output directory> [--data-dir <absolute profile directory>]");
        return 2;
    }
    State state;
    state.requested = argv[1]; state.flag = argv[2]; state.out = argv[3];
    Handle outputDirectory, executable;
    Process process;
    try {
        prepareOutput(state, outputDirectory);
        if (state.flag != L"--chat" && state.flag != L"--portal" && state.flag != L"--todo")
            throw Failure("invalid_arguments", "Expected exactly --chat, --portal or --todo", 2);
        state.intent = state.flag.substr(2);
        if (argc == 6) {
            state.dataDir = argv[5];
            if (!absoluteLocalPath(state.dataDir))
                throw Failure("invalid_arguments", "--data-dir needs an absolute local directory", 2);
        }
        bindExecutable(state, executable);
        prepareEnvironment(state);
        Capture capture;
        state.backgroundRect = capture.recordBackground();
        state.backgroundAt = state.elapsed();
        state.backgroundRecorded = true;
        launch(state, process);
        waitForCapture(state, process, capture);
    } catch (const Failure &error) {
        state.status = error.status; state.reason = error.what(); state.exit = error.code;
        state.errors.push_back(error.what());
    } catch (const std::exception &error) {
        state.status = "runtime_error"; state.reason = error.what(); state.exit = 6;
        state.errors.push_back(error.what());
    }
    if (process.process) {
        // Preserve a snapshot even when there was never a usable HWND. If the
        // process has already exited, keep that snapshot failure as evidence.
        if (state.modules.empty()) {
            try { collectModules(state); }
            catch (const std::exception &error) {
                state.errors.push_back(error.what()); state.moduleErrors.push_back(error.what());
            }
        }
        try { cleanup(state, process); }
        catch (const std::exception &error) {
            state.cleanupOK = false; state.status = "cleanup_failed";
            state.reason = error.what(); state.exit = 7; state.errors.push_back(error.what());
            // Process's RAII guard still terminates only our retained child/job.
        }
    }
    if (state.outputReady) {
        try { writeText(state.out + L"\\receipt.json", receipt(state)); }
        catch (const std::exception &error) { stderrUtf8(error.what()); return 7; }
    }
    stderrUtf8(state.status + ": " + state.reason);
    return state.exit;
}