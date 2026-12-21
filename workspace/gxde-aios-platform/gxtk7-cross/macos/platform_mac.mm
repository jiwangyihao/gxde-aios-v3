#include "../window_common.h"

#include <QEvent>
#include <QFileInfo>
#include <QFileSystemWatcher>
#include <QHash>
#include <QPlatformSurfaceEvent>
#include <QPointer>
#include <QSurfaceFormat>
#include <QTimer>
#include <QVariant>
#import <AppKit/AppKit.h>

#if MAC_OS_X_VERSION_MAX_ALLOWED < 101400
#error WindowEffects requires a macOS 10.14 or newer SDK
#endif

// An effect never becomes a hit-test target or steals a Qt control's input.
@interface GXDEPassiveMaterialView : NSVisualEffectView
@end
@implementation GXDEPassiveMaterialView
- (NSView *)hitTest:(NSPoint)point { (void)point; return nil; }
@end

@interface GXDEAppearanceObserver : NSObject
@property(nonatomic, copy) void (^notifyChange)(void);
@end
@implementation GXDEAppearanceObserver
- (void)changed:(NSNotification *)notification
{
    (void)notification;
    if (self.notifyChange)
        self.notifyChange();
}
- (void)observeValueForKeyPath:(NSString *)keyPath ofObject:(id)object
                       change:(NSDictionary<NSKeyValueChangeKey, id> *)change context:(void *)context
{
    (void)keyPath; (void)object; (void)change; (void)context;
    if (self.notifyChange)
        self.notifyChange();
}
@end

namespace gxde::platform {
namespace {
class MacTheme final : public detail::ThemeState {
public:
    MacTheme()
    {
        observer_ = [GXDEAppearanceObserver new];
        const QPointer<MacTheme> guard(this);
        observer_.notifyChange = ^{
            if (guard)
                QMetaObject::invokeMethod(guard.data(), [guard] { if (guard) guard->refresh(); }, Qt::QueuedConnection);
        };
        [NSApp addObserver:observer_ forKeyPath:@"effectiveAppearance" options:NSKeyValueObservingOptionNew context:nullptr];
        [[NSNotificationCenter defaultCenter] addObserver:observer_ selector:@selector(changed:)
            name:NSSystemColorsDidChangeNotification object:nil];
        [[NSNotificationCenter defaultCenter] addObserver:observer_ selector:@selector(changed:)
            name:NSApplicationDidChangeScreenParametersNotification object:nil];
        [[NSWorkspace sharedWorkspace].notificationCenter addObserver:observer_ selector:@selector(changed:)
            name:NSWorkspaceActiveSpaceDidChangeNotification object:nil];
        // NSWorkspace has a public wallpaper getter, but no public notification
        // for replacing a wallpaper selection. Native space/screen notifications
        // plus a low-frequency getter cover that change without private APIs.
        wallpaperRefresh_.setInterval(2000);
        wallpaperRefresh_.setTimerType(Qt::VeryCoarseTimer);
        connect(&wallpaperRefresh_, &QTimer::timeout, this, [this] { refresh(); });
        connect(&wallpaperFiles_, &QFileSystemWatcher::fileChanged, this, [this] {
            refresh();
            const QString path = snapshot().wallpaper.toLocalFile();
            if (!path.isEmpty() && QFileInfo::exists(path) && !wallpaperFiles_.files().contains(path))
                wallpaperFiles_.addPath(path);
            Q_EMIT changed();
        });
        refresh();
        wallpaperRefresh_.start();
    }
    ~MacTheme() override
    {
        observer_.notifyChange = nil;
        [NSApp removeObserver:observer_ forKeyPath:@"effectiveAppearance"];
        [[NSNotificationCenter defaultCenter] removeObserver:observer_];
        [[NSWorkspace sharedWorkspace].notificationCenter removeObserver:observer_];
    }
private:
    void refresh()
    {
        @autoreleasepool {
            ThemeSnapshot next = detail::paletteTheme();
            if (@available(macOS 10.14, *)) {
                NSString *appearance = [NSApp.effectiveAppearance bestMatchFromAppearancesWithNames:
                    @[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]];
                next.dark = [appearance isEqualToString:NSAppearanceNameDarkAqua];
                NSColor *accent = [NSColor.controlAccentColor colorUsingColorSpace:NSColorSpace.sRGBColorSpace];
                if (accent)
                    next.accent = QColor::fromRgbF(accent.redComponent, accent.greenComponent,
                        accent.blueComponent, accent.alphaComponent);
            }
            // The frozen snapshot is a single wallpaper; use the primary output,
            // not mainScreen (which changes when the active window changes).
            NSScreen *screen = NSScreen.screens.firstObject;
            NSURL *url = screen ? [[NSWorkspace sharedWorkspace] desktopImageURLForScreen:screen] : nil;
            if (url.fileURL)
                next.wallpaper = QUrl::fromLocalFile(QString::fromUtf8(url.path.UTF8String));
            if (next.wallpaper != snapshot().wallpaper) {
                if (!wallpaperFiles_.files().isEmpty())
                    wallpaperFiles_.removePaths(wallpaperFiles_.files());
                const QString path = next.wallpaper.toLocalFile();
                if (!path.isEmpty() && QFileInfo::exists(path))
                    wallpaperFiles_.addPath(path);
            }
            publish(std::move(next));
        }
    }
    GXDEAppearanceObserver *observer_ = nil;
    QTimer wallpaperRefresh_;
    QFileSystemWatcher wallpaperFiles_;
};

struct NativeMaterial {
    QPointer<QWindow> window;
    __weak NSView *view = nil;
    __weak NSWindow *native = nil;
    GXDEPassiveMaterialView *material = nil;
    NSColor *background = nil;
    bool opaque = true;
    bool blur = false;
    bool frameless = false;
    NSWindowStyleMask frameStyle = NSWindowStyleMaskBorderless;
    bool frameStyleChanged = false;
    QMetaObject::Connection destroyed;
};

void removeMaterial(NativeMaterial &state)
{
    if (!state.material)
        return;
    [state.material removeFromSuperview];
    state.material = nil;
    if (state.native) {
        state.native.opaque = state.opaque;
        state.native.backgroundColor = state.background;
    }
    state.background = nil;
}

void restoreNative(NativeMaterial &state)
{
    removeMaterial(state);
    if (state.native && state.frameStyleChanged)
        state.native.styleMask = state.frameStyle;
    state.frameStyleChanged = false;
    state.view = nil;
    state.native = nil;
}

class MacEffects final : public QObject, public WindowEffects {
public:
    ~MacEffects() override
    {
        for (const auto &state : windows_) {
            if (state->window)
                state->window->removeEventFilter(this);
            disconnect(state->destroyed);
            restoreNative(*state);
        }
    }
    Status setFrameless(QWindow &window, bool enabled) override
    {
        if (const auto status = detail::windowAccess(window); !status)
            return status;
        if (window.isVisible() && window.flags().testFlag(Qt::FramelessWindowHint) != enabled)
            return {Code::Busy, QStringLiteral("Set the frame policy before showing the window")};
        if (!enabled) {
            const auto existing = windows_.value(&window);
            if (existing) {
                if (existing->native && existing->frameStyleChanged)
                    existing->native.styleMask = existing->frameStyle;
                existing->frameStyleChanged = false;
                existing->frameless = false;
            }
            return detail::framePolicy(window, false);
        }
        if (const auto status = detail::framePolicy(window, true); !status)
            return status;
        if (!window.handle()) {
            QSurfaceFormat format = window.requestedFormat();
            format.setAlphaBufferSize(8);
            window.setFormat(format);
        }
        window.create();
        auto state = bind(window);
        if (!state->native)
            return {Code::Failed, QStringLiteral("Qt has not created an NSWindow")};
        state->frameless = true;
        applyFrame(*state);
        return {};
    }
    Status setBackdrop(QWindow &window, Backdrop backdrop) override
    {
        if (const auto status = detail::windowAccess(window); !status)
            return status;
        if (backdrop != Backdrop::None && backdrop != Backdrop::Blur && backdrop != Backdrop::Mica)
            return {Code::Invalid, QStringLiteral("Unknown backdrop")};
        if (backdrop == Backdrop::Mica)
            return {Code::Unsupported, QStringLiteral("Mica is a Windows material; request Blur for native macOS vibrancy")};
        if (backdrop == Backdrop::None) {
            const auto state = windows_.value(&window);
            if (state) {
                state->blur = false;
                removeMaterial(*state);
            }
            return {};
        }
        if (NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceTransparency)
            return {Code::Denied, QStringLiteral("macOS Reduce Transparency is enabled")};
        if (!window.handle()) {
            QSurfaceFormat format = window.requestedFormat();
            format.setAlphaBufferSize(8);
            window.setFormat(format);
            window.create();
        }
        if (window.format().alphaBufferSize() <= 0)
            return {Code::Invalid, QStringLiteral("Request an alpha buffer before creating the Cocoa window")};
        auto state = bind(window);
        if (!state->native || !state->view.superview)
            return {Code::Failed, QStringLiteral("The native Cocoa window hierarchy is unavailable")};
        if (!state->material) {
            state->background = state->native.backgroundColor;
            state->opaque = state->native.opaque;
            state->material = [[GXDEPassiveMaterialView alloc] initWithFrame:state->view.frame];
            // Qt's transparent corners do not clip the sibling material. Stretch
            // only the mask centre so the radius stays fixed as the list grows.
            const CGFloat radius = window.property("gxdeBackdropRadius").toReal();
            if (radius > 0) {
                const CGFloat side = 2 * radius + 1;
                NSImage *mask = [NSImage imageWithSize:NSMakeSize(side, side) flipped:NO
                    drawingHandler:^BOOL(NSRect rect) {
                        [NSColor.whiteColor setFill];
                        [[NSBezierPath bezierPathWithRoundedRect:rect xRadius:radius yRadius:radius] fill];
                        return YES;
                    }];
                mask.capInsets = NSEdgeInsetsMake(radius, radius, radius, radius);
                mask.resizingMode = NSImageResizingModeStretch;
                state->material.maskImage = mask;
            }
            state->material.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
            state->material.blendingMode = NSVisualEffectBlendingModeBehindWindow;
            state->material.state = NSVisualEffectStateFollowsWindowActiveState;
            if (@available(macOS 10.14, *))
                state->material.material = NSVisualEffectMaterialUnderWindowBackground;
            else
                state->material.material = NSVisualEffectMaterialWindowBackground;
            // A sibling behind the Qt view, not a child over its rendered content.
            [state->view.superview addSubview:state->material positioned:NSWindowBelow relativeTo:state->view];
        }
        state->native.opaque = NO;
        state->native.backgroundColor = NSColor.clearColor;
        state->blur = true;
        return {};
    }
    bool startMove(QWindow &window) override { return detail::systemMove(window); }
    bool startResize(QWindow &window, Qt::Edges edges) override { return detail::systemResize(window, edges); }
protected:
    bool eventFilter(QObject *object, QEvent *event) override
    {
        auto *window = qobject_cast<QWindow *>(object);
        const auto state = windows_.value(window);
        if (!state)
            return false;
        if (event->type() == QEvent::PlatformSurface) {
            auto *surface = static_cast<QPlatformSurfaceEvent *>(event);
            if (surface->surfaceEventType() == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed)
                restoreNative(*state);
            else
                scheduleRestore(state);
        } else if (event->type() == QEvent::Show) {
            scheduleRestore(state);
        } else if (event->type() == QEvent::Resize && state->material && state->view) {
            state->material.frame = state->view.frame;
        }
        return false;
    }
private:
    std::shared_ptr<NativeMaterial> bind(QWindow &window)
    {
        auto state = windows_.value(&window);
        if (!state) {
            state = std::make_shared<NativeMaterial>();
            state->window = &window;
            state->destroyed = connect(&window, &QObject::destroyed, this, [this, key = &window] {
                const auto removed = windows_.take(key);
                if (removed)
                    restoreNative(*removed);
            });
            windows_.insert(&window, state);
            window.installEventFilter(this);
        }
        NSView *view = (__bridge NSView *)reinterpret_cast<void *>(window.winId());
        if (state->view != view || state->native != view.window) {
            restoreNative(*state);
            state->view = view;
            state->native = view.window;
        }
        return state;
    }
    static void applyFrame(NativeMaterial &state)
    {
        if (state.frameless && state.native && !state.frameStyleChanged) {
            state.frameStyle = state.native.styleMask;
            // Keep Cocoa's native resize/fullscreen capability on a borderless
            // Qt window. Interactive movement still uses the initiating event.
            state.native.styleMask |= NSWindowStyleMaskResizable;
            state.frameStyleChanged = true;
        }
    }
    void scheduleRestore(const std::shared_ptr<NativeMaterial> &state)
    {
        QTimer::singleShot(0, this, [this, state] {
            if (!state->window || !state->window->handle())
                return;
            bind(*state->window);
            applyFrame(*state);
            if (state->blur)
                setBackdrop(*state->window, Backdrop::Blur);
        });
    }
    QHash<QWindow *, std::shared_ptr<NativeMaterial>> windows_;
};
} // namespace

Status translucentWindowStatus(QWindow &window)
{
    if (const auto status = detail::windowAccess(window); !status)
        return status;
    if (QGuiApplication::platformName() != QLatin1String("cocoa"))
        return {Code::Unsupported, QStringLiteral("This Qt platform has no native Cocoa translucency backend")};
    // Guard winId() so the query cannot create a view/window. Borrow the Cocoa
    // hierarchy only for this call; do not bind effects or change its opacity.
    if (!window.handle())
        return {Code::Busy, QStringLiteral("Translucency requires an existing native surface")};
    NSView *view = (__bridge NSView *)reinterpret_cast<void *>(window.winId());
    NSWindow *native = view.window;
    if (!native)
        return {Code::Busy, QStringLiteral("Qt has no native NSWindow")};
    if (window.format().alphaBufferSize() <= 0 || native.opaque)
        return {Code::Invalid, QStringLiteral("The existing Cocoa surface does not provide native alpha")};
    if (NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceTransparency)
        return {Code::Denied, QStringLiteral("macOS Reduce Transparency is enabled")};
    // Cocoa's WindowServer composites this existing non-opaque alpha window;
    // native vibrancy/blur is independent and is not requested by this query.
    return {};
}

std::unique_ptr<PlatformTheme> createPlatformTheme() { return std::make_unique<MacTheme>(); }
std::unique_ptr<WindowEffects> createWindowEffects() { return std::make_unique<MacEffects>(); }
} // namespace gxde::platform
