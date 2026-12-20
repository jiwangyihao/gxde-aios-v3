// AppKit implementation of the unchanged Bernese public API.
// Compile as Objective-C++ with ARC. QWindowKit remains the window agent:
// no event swizzling, replacement content view, or synthetic window controls.
#if defined(__arm64__)
// Qt 6.10 uses __yield before Apple Clang 21 sees its declaration.
#include <arm_acle.h>
#endif

#include <bernese/window_effects.h>
#include <bernese/window_stack.h>

#include "mac_native_menu.h"

#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#import <QuartzCore/QuartzCore.h>

#include <QtCore/QCoreApplication>
#include <QtCore/QEvent>
#include <QtCore/QHash>
#include <QtCore/QPointer>
#include <QtCore/QThread>
#include <QtCore/QVariant>
#include <QtGui/QGuiApplication>
#include <QtGui/QPlatformSurfaceEvent>
#include <QtGui/QWindow>

#include <algorithm>

#if !__has_feature(objc_arc)
#error "mac_bernese.mm requires Objective-C ARC"
#endif

namespace {
class MacWindowState;

bool onCocoaGuiThread() {
    auto *app = qobject_cast<QGuiApplication *>(QCoreApplication::instance());
    return app && QThread::currentThread() == app->thread()
        && [NSThread isMainThread] && NSApp
        && QGuiApplication::platformName() == QStringLiteral("cocoa");
}

struct NativeWindow {
    __unsafe_unretained NSView *view = nil;
    __unsafe_unretained NSWindow *window = nil;
    explicit operator bool() const { return view && window; }
};

NativeWindow nativeWindow(QWindow *window) {
    // winId() creates a platform surface if called without this handle check.
    // Cocoa's WId is an NSView, NEVER an NSWindow.
    if (!onCocoaGuiThread() || !window || !window->isTopLevel()
        || window->thread() != QThread::currentThread() || !window->handle())
        return {};
    NSView *view = (__bridge NSView *)reinterpret_cast<void *>(window->winId());
    if (!view || ![view isKindOfClass:[NSView class]] || !view.window)
        return {};
    return {view, view.window};
}

bool transparencyAllowed() {
    return ![NSWorkspace sharedWorkspace].accessibilityDisplayShouldReduceTransparency;
}

bool fullScreen(NSWindow *window) {
    return (window.styleMask & NSWindowStyleMaskFullScreen) != 0;
}

QHash<QWindow *, MacWindowState *> states;
int viewObservationContext;
} // namespace

// An effect is strictly behind the Qt view and must never receive a click,
// enter the responder chain, or initiate a native drag in QWK's place.
@interface GX7PassiveVisualEffectView : NSVisualEffectView
@end
@implementation GX7PassiveVisualEffectView
- (NSView *)hitTest:(NSPoint)point { (void)point; return nil; }
- (BOOL)acceptsFirstResponder { return NO; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { (void)event; return NO; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
@end

#if __has_include(<AppKit/NSGlassEffectView.h>)
API_AVAILABLE(macos(26.0))
@interface GX7PassiveGlassView : NSGlassEffectView
@end
@implementation GX7PassiveGlassView
- (NSView *)hitTest:(NSPoint)point { (void)point; return nil; }
- (BOOL)acceptsFirstResponder { return NO; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
@end
#endif

@interface GX7MacEffectObserver : NSObject {
    MacWindowState *_owner;
    __weak NSView *_view;
}
- (instancetype)initWithOwner:(MacWindowState *)owner;
- (void)observeView:(NSView *)view window:(NSWindow *)window;
- (void)detachWindow;
- (void)invalidate;
@end

namespace {
class MacWindowState final : public QObject {
public:
    explicit MacWindowState(QWindow *window)
        : QObject(window), key_(window), window_(window),
          observer_([[GX7MacEffectObserver alloc] initWithOwner:this]) {
        window->installEventFilter(this);
    }

    ~MacWindowState() override {
        [observer_ invalidate];
        detach();
        states.remove(key_);
    }

    bool setBlur(const QList<QRect> &areas, int radius) {
        if (blurAreas_ != areas || blurRadius_ != radius) {
            blurAreas_ = areas;
            blurRadius_ = radius;
            maskDirty_ = true;
        }
        blurWanted_ = true;
        refresh();
        return blurApplied_;
    }

    bool clearBlur() {
        blurWanted_ = false;
        refresh();
        return view_ && native_ && !effect_;
    }

    bool setRadius(int radius) {
        if (!radiusWanted_ || radius_ != radius) {
            radius_ = radius;
            radiusWanted_ = true;
            maskDirty_ = true;
        }
        refresh();
        return radiusApplied_;
    }

    bool setNoTitleBar(bool hide) {
        frameWanted_ = hide;
        refresh();
        // Restoring our snapshot must not claim to have restored a title bar
        // which QWK itself still owns/hides.
        return hide ? frameApplied_ : frameRestored_ && native_
            && native_.titleVisibility == NSWindowTitleVisible
            && !native_.titlebarAppearsTransparent;
    }

    void nativeChanged(bool appearanceChanged = false, bool geometryChanged = false) {
        maskDirty_ = maskDirty_ || geometryChanged;
        scheduleRefresh();
        if (appearanceChanged && window_) {
            // The QML adapter can refresh its per-window blur result on this
            // event, including when Reduce Transparency changes independently
            // of the application's palette. No application-wide setting is set.
            QCoreApplication::postEvent(window_, new QEvent(QEvent::ThemeChange));
        }
    }

    void nativeNotification(NSString *name) {
        if ([name isEqualToString:NSWindowWillCloseNotification]) {
            surfaceSuspended_ = true;
            detach();
            return;
        }
        const bool fullScreenWillChange = [name isEqualToString:NSWindowWillEnterFullScreenNotification]
            || [name isEqualToString:NSWindowWillExitFullScreenNotification];
        const bool fullScreenDidChange = [name isEqualToString:NSWindowDidEnterFullScreenNotification]
            || [name isEqualToString:NSWindowDidExitFullScreenNotification];
        if (fullScreenWillChange)
            fullScreenTransition_ = true;
        else if (fullScreenDidChange)
            fullScreenTransition_ = false;
        const bool geometryChanged = fullScreenWillChange || fullScreenDidChange
            || [name isEqualToString:NSWindowDidResizeNotification]
            || [name isEqualToString:NSWindowDidChangeScreenNotification]
            || [name isEqualToString:NSWindowDidChangeBackingPropertiesNotification];
        nativeChanged(false, geometryChanged);
    }

protected:
    bool eventFilter(QObject *watched, QEvent *event) override {
        if (watched != window_)
            return false;
        switch (event->type()) {
        case QEvent::PlatformSurface: {
            auto *surface = static_cast<QPlatformSurfaceEvent *>(event);
            if (surface->surfaceEventType()
                == QPlatformSurfaceEvent::SurfaceAboutToBeDestroyed) {
                // Restore while the old physical NSView/NSWindow still exist.
                surfaceSuspended_ = true;
                detach();
            } else {
                surfaceSuspended_ = false;
                scheduleRefresh();
            }
            break;
        }
        case QEvent::Show:
            surfaceSuspended_ = false;
            [[fallthrough]];
        case QEvent::WinIdChange:
        case QEvent::Resize:
        case QEvent::Hide:
        case QEvent::WindowStateChange:
        case QEvent::ScreenChangeInternal:
        case QEvent::DevicePixelRatioChange:
            maskDirty_ = true;
            [[fallthrough]];
        case QEvent::ThemeChange:
        case QEvent::ApplicationPaletteChange:
            scheduleRefresh();
            break;
        case QEvent::DynamicPropertyChange: {
            const auto name = static_cast<QDynamicPropertyChangeEvent *>(event)->propertyName();
            if (name == "_gx7_qwkNativeFrame" || name == "_gx7_darkAppearance")
                scheduleRefresh();
            break;
        }
        default:
            break;
        }
        return false;
    }

private:
    void scheduleRefresh() {
        if (refreshQueued_)
            return;
        refreshQueued_ = true;
        QMetaObject::invokeMethod(this, [this] {
            refreshQueued_ = false;
            refresh();
        }, Qt::QueuedConnection);
    }

    bool bind() {
        const NativeWindow current = surfaceSuspended_ ? NativeWindow{}
                                                       : nativeWindow(window_);
        if (!current) {
            detach();
            return false;
        }
        if (view_ == current.view && native_ == current.window)
            return true;
        detach();
        view_ = current.view;
        native_ = current.window;
        maskDirty_ = true;
        [observer_ observeView:current.view window:current.window];
        return true;
    }

    bool expanded() const {
        return fullScreenTransition_ || fullScreen(native_) || native_.zoomed
            || (window_->windowStates() & (Qt::WindowFullScreen | Qt::WindowMaximized));
    }

    void saveFrame() {
        if (frameSaved_)
            return;
        frameSaved_ = true;
        oldFullSize_ = (native_.styleMask & NSWindowStyleMaskFullSizeContentView) != 0;
        oldTitleVisibility_ = native_.titleVisibility;
        oldTitleTransparent_ = native_.titlebarAppearsTransparent;
        oldShadow_ = native_.hasShadow;
        appliedShadow_ = oldShadow_;
    }

    bool restoreFrame() {
        if (!frameSaved_)
            return true;
        NSWindow *native = native_;
        if (native) {
            if (frameChanged_) {
                const auto mask = native.styleMask;
                const auto restoredMask = oldFullSize_
                    ? mask | NSWindowStyleMaskFullSizeContentView
                    : mask & ~NSWindowStyleMaskFullSizeContentView;
                if (mask != restoredMask)
                    native.styleMask = restoredMask;
                if (native.titleVisibility != oldTitleVisibility_)
                    native.titleVisibility = oldTitleVisibility_;
                if (native.titlebarAppearsTransparent != oldTitleTransparent_)
                    native.titlebarAppearsTransparent = oldTitleTransparent_;
            }
            if (native.hasShadow == appliedShadow_)
                native.hasShadow = oldShadow_;
            [native invalidateShadow];
        }
        const bool restored = native && (!frameChanged_
            || (((native.styleMask & NSWindowStyleMaskFullSizeContentView) != 0)
                    == oldFullSize_
                && native.titleVisibility == oldTitleVisibility_
                && native.titlebarAppearsTransparent == oldTitleTransparent_));
        frameSaved_ = false;
        frameChanged_ = false;
        return restored;
    }

    void applyFrame() {
        frameApplied_ = false;
        if (!frameWanted_) {
            frameRestored_ = restoreFrame();
            return;
        }
        saveFrame();
        // A borderless NSWindow does not acquire AppKit's native rounded frame
        // by merely hiding its title. Only the QWK-owned titled path qualifies.
        const bool viable = window_->property("_gx7_qwkNativeFrame").toBool()
            && (native_.styleMask & NSWindowStyleMaskTitled)
            && native_.contentView == view_ && (!radiusWanted_ || radius_ == 0);
        if (viable) {
            if (!fullScreenTransition_) {
                if (!(native_.styleMask & NSWindowStyleMaskFullSizeContentView))
                    native_.styleMask |= NSWindowStyleMaskFullSizeContentView;
                if (!native_.titlebarAppearsTransparent)
                    native_.titlebarAppearsTransparent = YES;
                // Do not fight QWK/AppKit's temporary title in native fullscreen.
                if (!fullScreen(native_) && native_.titleVisibility != NSWindowTitleHidden)
                    native_.titleVisibility = NSWindowTitleHidden;
                frameChanged_ = true;
            }
            frameApplied_ = (native_.styleMask & NSWindowStyleMaskFullSizeContentView)
                && native_.titlebarAppearsTransparent
                && (fullScreen(native_) || fullScreenTransition_
                    || native_.titleVisibility == NSWindowTitleHidden);
        }
        // A failed native-frame request leaves the upstream client-drawn
        // shadow in charge. Never render both that shadow and a native shadow.
        appliedShadow_ = frameApplied_ && !expanded();
        if (native_.hasShadow != appliedShadow_) {
            native_.hasShadow = appliedShadow_;
            [native_ invalidateShadow];
        }
    }

    void restoreLayer() {
        CALayer *layer = layer_;
        if (layer.mask == cornerMask_ && cornerMask_)
            layer.mask = nil;
        cornerMask_ = nil;
        if (layerTransparencySaved_ && layer) {
            if (!layer.opaque)
                layer.opaque = oldLayerOpaque_;
            CGColorRef current = layer.backgroundColor;
            if (current && CGColorEqualToColor(current, NSColor.clearColor.CGColor))
                layer.backgroundColor = oldLayerBackground_;
        }
        if (oldLayerBackground_)
            CGColorRelease(oldLayerBackground_);
        oldLayerBackground_ = nullptr;
        layerTransparencySaved_ = false;
        layer_ = nil;
    }

    CALayer *ensureLayer() {
        if (!view_.wantsLayer) {
            madeLayerBacked_ = true;
            view_.wantsLayer = YES;
        }
        CALayer *current = view_.layer;
        if (current != layer_) {
            restoreLayer();
            layer_ = current;
            maskDirty_ = true;
        }
        return current;
    }

    void makeTransparent() {
        if (!windowTransparencySaved_) {
            oldOpaque_ = native_.opaque;
            oldBackground_ = native_.backgroundColor;
            windowTransparencySaved_ = true;
        }
        if (native_.opaque)
            native_.opaque = NO;
        if (![native_.backgroundColor isEqual:NSColor.clearColor])
            native_.backgroundColor = NSColor.clearColor;
        if (!layerTransparencySaved_) {
            oldLayerOpaque_ = layer_.opaque;
            CGColorRef background = layer_.backgroundColor;
            oldLayerBackground_ = background ? CGColorRetain(background) : nullptr;
            layerTransparencySaved_ = true;
        }
        if (layer_.opaque)
            layer_.opaque = NO;
        if (!layer_.backgroundColor
            || !CGColorEqualToColor(layer_.backgroundColor, NSColor.clearColor.CGColor))
            layer_.backgroundColor = NSColor.clearColor.CGColor;
    }

    void restoreTransparency() {
        CALayer *oldLayer = layer_;
        restoreLayer();
        if (madeLayerBacked_ && view_.layer == oldLayer)
            view_.wantsLayer = NO;
        madeLayerBacked_ = false;
        if (windowTransparencySaved_ && native_) {
            if (!native_.opaque)
                native_.opaque = oldOpaque_;
            if ([native_.backgroundColor isEqual:NSColor.clearColor])
                native_.backgroundColor = oldBackground_;
        }
        windowTransparencySaved_ = false;
        oldBackground_ = nil;
    }

    void removeBlur() {
        if (!effect_)
            return;
        [effect_ removeFromSuperview];
        effect_ = nil;
        maskDirty_ = true;
    }

    bool hasBlurArea() const {
        const QRect surface(QPoint(), window_->size());
        if (surface.isEmpty())
            return false;
        if (blurAreas_.isEmpty())
            return true;
        for (const QRect &area : blurAreas_) {
            if (!area.isEmpty() && area.intersects(surface))
                return true;
        }
        // A nonempty list of empty/off-window rectangles is NOT whole-window.
        return false;
    }

    bool applyRadius() {
        const CGFloat effectiveRadius = radiusWanted_ && !expanded() ? radius_ : 0;
        clientRadius_ = 0;
        if (!radiusWanted_ || effectiveRadius == 0
            || (native_.styleMask & NSWindowStyleMaskTitled)) {
            if (layer_.mask == cornerMask_ && cornerMask_)
                layer_.mask = nil;
            cornerMask_ = nil;
            // AppKit has no public setter for its compositor-owned outer
            // radius. Zero releases our mask; a nonzero native radius is not
            // silently approximated by masking only the client contents.
            return radiusWanted_ && (radius_ == 0
                || !(native_.styleMask & NSWindowStyleMaskTitled));
        }
        CALayer *layer = ensureLayer();
        if (!layer || (layer.mask && layer.mask != cornerMask_)
            || (layer.masksToBounds && layer.cornerRadius > 0)) {
            if (layer.mask == cornerMask_ && cornerMask_)
                layer.mask = nil;
            cornerMask_ = nil;
            return false;
        }
        if (!cornerMask_)
            cornerMask_ = [CAShapeLayer layer];
        const NSRect bounds = view_.bounds;
        const CGFloat sx = bounds.size.width / window_->width();
        const CGFloat sy = bounds.size.height / window_->height();
        const CGFloat radius = std::min<CGFloat>(effectiveRadius,
            std::min(window_->width(), window_->height()) / 2.0);
        if (maskDirty_ || layer.mask != cornerMask_) {
            CGPathRef path = CGPathCreateWithRoundedRect(NSRectToCGRect(bounds),
                                                        radius * sx, radius * sy, nullptr);
            if (!path)
                return false;
            cornerMask_.frame = layer.bounds;
            cornerMask_.bounds = NSRectToCGRect(bounds);
            cornerMask_.path = path;
            cornerMask_.contentsScale = native_.backingScaleFactor;
            CGPathRelease(path);
            layer.mask = cornerMask_;
            [native_ invalidateShadow];
        }
        clientRadius_ = radius;
        return true;
    }

    NSImage *blurMask(NSSize size) const {
        const CGFloat sx = size.width / window_->width();
        const CGFloat sy = size.height / window_->height();
        NSBezierPath *areas = [NSBezierPath bezierPath];
        const auto add = [&](const QRect &rect) {
            if (rect.isEmpty())
                return;
            const CGFloat radius = std::min<CGFloat>(blurRadius_,
                std::min(rect.width(), rect.height()) / 2.0);
            const NSRect nativeRect = NSMakeRect(rect.x() * sx,
                size.height - (CGFloat(rect.y()) + rect.height()) * sy,
                rect.width() * sx, rect.height() * sy);
            [areas appendBezierPathWithRoundedRect:nativeRect
                                          xRadius:radius * sx yRadius:radius * sy];
        };
        if (blurAreas_.isEmpty())
            add(QRect(QPoint(), window_->size()));
        else
            for (const QRect &rect : blurAreas_)
                add(rect);
        NSBezierPath *outer = clientRadius_ > 0
            ? [NSBezierPath bezierPathWithRoundedRect:NSMakeRect(0, 0, size.width, size.height)
                                             xRadius:clientRadius_ * sx
                                             yRadius:clientRadius_ * sy]
            : nil;
        // NSVisualEffectView's supported maskImage clips the actual backdrop,
        // not just a decoration layer. Same-winding paths union overlaps; the
        // image clips outside areas without re-rounding their clipped edges.
        // Vector drawing is rasterized by AppKit at the current backing scale.
        return [NSImage imageWithSize:size flipped:NO drawingHandler:^BOOL(NSRect destination) {
            (void)destination;
            [NSGraphicsContext saveGraphicsState];
            if (outer)
                [outer addClip];
            [NSColor.whiteColor setFill];
            [areas fill];
            [NSGraphicsContext restoreGraphicsState];
            return YES;
        }];
    }

#if __has_include(<AppKit/NSGlassEffectView.h>)
    bool applyGlass(const QRect &area, NSAppearance *appearance) API_AVAILABLE(macos(26.0)) {
        // NSGlassEffectView samples the actual backdrop within its own frame.
        // Convert from Qt's top-left logical coordinates, not backing pixels.
        const NSRect bounds = view_.bounds;
        const CGFloat sx = NSWidth(bounds) / window_->width();
        const CGFloat sy = NSHeight(bounds) / window_->height();
        const CGFloat y = view_.flipped ? NSMinY(bounds) + area.y() * sy
                                       : NSMaxY(bounds) - (area.y() + area.height()) * sy;
        const NSRect local = NSMakeRect(NSMinX(bounds) + area.x() * sx, y,
                                        area.width() * sx, area.height() * sy);
        const NSRect frame = [view_ convertRect:local toView:view_.superview];
        if (![effect_ isKindOfClass:GX7PassiveGlassView.class]) {
            removeBlur();
            GX7PassiveGlassView *glass = [[GX7PassiveGlassView alloc] initWithFrame:frame];
            if (!glass)
                return false;
            glass.contentView = [[NSView alloc] initWithFrame:glass.bounds];
            [glass setAccessibilityElement:NO];
            [view_.superview addSubview:glass positioned:NSWindowBelow relativeTo:view_];
            effect_ = glass;
        }
        GX7PassiveGlassView *glass = (GX7PassiveGlassView *)effect_;
        if (!NSEqualRects(glass.frame, frame))
            glass.frame = frame;
        const CGFloat radius = std::min<CGFloat>(blurRadius_ * std::min(sx, sy),
                                                std::min(NSWidth(frame), NSHeight(frame)) / 2);
        if (glass.cornerRadius != radius)
            glass.cornerRadius = radius;
        if (glass.appearance != appearance)
            glass.appearance = appearance;
        return glass.window == native_;
    }
#endif

    bool applyBlur() {
        if (!blurWanted_ || !window_->isVisible() || !native_.visible
            || native_.miniaturized || !transparencyAllowed() || !view_.superview
            || view_.window != native_ || !hasBlurArea()) {
            removeBlur();
            return false;
        }
        CALayer *layer = ensureLayer();
        // Do not broaden an unrelated view mask into an unmasked backdrop.
        if (!layer || (layer.mask && layer.mask != cornerMask_)
            || (layer.masksToBounds && layer.cornerRadius > 0)) {
            removeBlur();
            return false;
        }
        if (effect_ && effect_.superview != view_.superview)
            removeBlur();
        NSAppearance *appearance = view_.effectiveAppearance;
        const auto local = window_->property("_gx7_darkAppearance");
        if (local.isValid() && ![NSWorkspace sharedWorkspace].accessibilityDisplayShouldIncreaseContrast)
            appearance = [NSAppearance appearanceNamed:(local.toBool() ? NSAppearanceNameDarkAqua
                                                                       : NSAppearanceNameAqua)];
#if __has_include(<AppKit/NSGlassEffectView.h>)
        // A glass view can express a single rounded rectangle, not a union
        // or an intersection with a separate client mask. Keep those exact.
        if (@available(macOS 26.0, *)) {
            const QRect surface(QPoint(), window_->size());
            if (clientRadius_ == 0 && blurAreas_.size() <= 1) {
                const QRect area = blurAreas_.isEmpty() ? surface : blurAreas_.first();
                // A failed glass attachment can still use the masked visual effect below.
                if (surface.contains(area) && applyGlass(area, appearance))
                    return true;
            }
        }
#endif
        if (effect_ && ![effect_ isKindOfClass:GX7PassiveVisualEffectView.class])
            removeBlur();
        if (!effect_) {
            auto *material = [[GX7PassiveVisualEffectView alloc] initWithFrame:view_.frame];
            if (!material)
                return false;
            material.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
            material.material = NSVisualEffectMaterialUnderWindowBackground;
            material.blendingMode = NSVisualEffectBlendingModeBehindWindow;
            material.state = NSVisualEffectStateActive;
            [material setAccessibilityElement:NO];
            [view_.superview addSubview:material positioned:NSWindowBelow relativeTo:view_];
            effect_ = material;
            maskDirty_ = true;
        }
        if (!NSEqualRects(effect_.frame, view_.frame)) {
            effect_.frame = view_.frame;
            maskDirty_ = true;
        }
        if (effect_.appearance != appearance)
            effect_.appearance = appearance;
        const bool needsMask = !blurAreas_.isEmpty() || blurRadius_ > 0 || clientRadius_ > 0;
        if (maskDirty_) {
            NSImage *mask = needsMask ? blurMask(effect_.bounds.size) : nil;
            if (needsMask && !mask) {
                removeBlur();
                return false;
            }
            ((NSVisualEffectView *)effect_).maskImage = mask;
        }
        if (effect_.window != native_) {
            removeBlur();
            return false;
        }
        return true;
    }

    void refresh() {
        if (refreshing_ || !window_ || !onCocoaGuiThread())
            return;
        refreshing_ = true;
        blurApplied_ = radiusApplied_ = frameApplied_ = false;
        frameRestored_ = false;
        if (bind()) {
            [CATransaction begin];
            [CATransaction setDisableActions:YES];
            applyFrame();
            if (window_->width() > 0 && window_->height() > 0
                && view_.bounds.size.width > 0 && view_.bounds.size.height > 0) {
                radiusApplied_ = applyRadius();
                blurApplied_ = applyBlur();
            } else {
                removeBlur();
            }
            // GXTK7 draws the opaque fallback *inside* its rounded client frame.
            // A native fill underneath would also paint the outer shadow margins.
            const bool clientFrame = frameWanted_ && !frameApplied_
                && window_->property("_gx7_qwkNativeFrame").toBool();
            if (blurApplied_ || cornerMask_ || (clientFrame && ensureLayer()))
                makeTransparent();
            else
                restoreTransparency();
            maskDirty_ = false;
            [CATransaction commit];
        }
        refreshing_ = false;
    }

    void detach() {
        [observer_ detachWindow];
        removeBlur();
        restoreTransparency();
        restoreFrame();
        view_ = nil;
        native_ = nil;
        fullScreenTransition_ = false;
        blurApplied_ = radiusApplied_ = frameApplied_ = false;
    }

    QWindow *const key_; // Identity only; never dereferenced after destruction.
    QPointer<QWindow> window_;
    __weak NSView *view_ = nil;
    __weak NSWindow *native_ = nil;
    __weak CALayer *layer_ = nil;
    GX7MacEffectObserver *observer_;
    NSView *effect_ = nil;
    CAShapeLayer *cornerMask_ = nil;
    NSColor *oldBackground_ = nil;
    CGColorRef oldLayerBackground_ = nullptr;
    QList<QRect> blurAreas_;
    int blurRadius_ = 0;
    int radius_ = 0;
    CGFloat clientRadius_ = 0;
    bool blurWanted_ = false;
    bool radiusWanted_ = false;
    bool frameWanted_ = false;
    bool blurApplied_ = false;
    bool radiusApplied_ = false;
    bool frameApplied_ = false;
    bool frameRestored_ = false;
    bool frameSaved_ = false;
    bool frameChanged_ = false;
    bool oldFullSize_ = false;
    NSWindowTitleVisibility oldTitleVisibility_ = NSWindowTitleVisible;
    BOOL oldTitleTransparent_ = NO;
    BOOL oldShadow_ = NO;
    BOOL appliedShadow_ = NO;
    BOOL oldOpaque_ = NO;
    BOOL oldLayerOpaque_ = NO;
    bool windowTransparencySaved_ = false;
    bool layerTransparencySaved_ = false;
    bool madeLayerBacked_ = false;
    bool maskDirty_ = true;
    bool refreshQueued_ = false;
    bool refreshing_ = false;
    bool surfaceSuspended_ = false;
    bool fullScreenTransition_ = false;
};

MacWindowState *stateFor(QWindow *window) {
    auto it = states.constFind(window);
    if (it != states.cend())
        return it.value();
    auto *state = new MacWindowState(window);
    states.insert(window, state);
    return state;
}
} // namespace

@implementation GX7MacEffectObserver
- (instancetype)initWithOwner:(MacWindowState *)owner {
    self = [super init];
    if (self) {
        _owner = owner;
        [[[NSWorkspace sharedWorkspace] notificationCenter]
            addObserver:self selector:@selector(accessibilityChanged:)
            name:NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification object:nil];
    }
    return self;
}
- (void)observeView:(NSView *)view window:(NSWindow *)window {
    [self detachWindow];
    _view = view;
    [view addObserver:self forKeyPath:@"window" options:0 context:&viewObservationContext];
    [view addObserver:self forKeyPath:@"effectiveAppearance" options:0 context:&viewObservationContext];
    for (NSNotificationName name in @[
        NSWindowDidResizeNotification, NSWindowDidMoveNotification,
        NSWindowDidChangeScreenNotification, NSWindowDidChangeBackingPropertiesNotification,
        NSWindowDidBecomeKeyNotification, NSWindowDidResignKeyNotification,
        NSWindowDidMiniaturizeNotification, NSWindowDidDeminiaturizeNotification,
        NSWindowWillEnterFullScreenNotification, NSWindowDidEnterFullScreenNotification,
        NSWindowWillExitFullScreenNotification, NSWindowDidExitFullScreenNotification,
        NSWindowWillCloseNotification]) {
        [[NSNotificationCenter defaultCenter] addObserver:self
            selector:@selector(windowChanged:) name:name object:window];
    }
}
- (void)detachWindow {
    [[NSNotificationCenter defaultCenter] removeObserver:self];
    NSView *view = _view;
    if (view) {
        [view removeObserver:self forKeyPath:@"window" context:&viewObservationContext];
        [view removeObserver:self forKeyPath:@"effectiveAppearance" context:&viewObservationContext];
    }
    _view = nil;
}
- (void)invalidate {
    _owner = nullptr;
    [self detachWindow];
    [[[NSWorkspace sharedWorkspace] notificationCenter] removeObserver:self];
}
- (void)dealloc { [self invalidate]; }
- (void)windowChanged:(NSNotification *)notification {
    if (_owner)
        _owner->nativeNotification(notification.name);
}
- (void)accessibilityChanged:(NSNotification *)notification {
    (void)notification;
    if (_owner)
        _owner->nativeChanged(true);
}
- (void)observeValueForKeyPath:(NSString *)keyPath ofObject:(id)object
                       change:(NSDictionary *)change context:(void *)context {
    if (context == &viewObservationContext) {
        if (_owner)
            _owner->nativeChanged([keyPath isEqualToString:@"effectiveAppearance"]);
    } else {
        [super observeValueForKeyPath:keyPath ofObject:object change:change context:context];
    }
}
@end

namespace bernese::window_effects {
bool SetBlurBehind(QWindow *window, const QList<QRect> &areas, int radius) {
    if (radius < 0 || !nativeWindow(window))
        return false;
    return stateFor(window)->setBlur(areas, radius);
}

bool ClearBlurBehind(QWindow *window) {
    if (!onCocoaGuiThread() || !window || window->thread() != QThread::currentThread())
        return false;
    auto it = states.constFind(window);
    // Cancel retained intent even between physical surfaces. The return value
    // remains false without a surface, but a later show must not revive blur.
    if (it != states.cend())
        return it.value()->clearBlur();
    return bool(nativeWindow(window));
}

bool SetWindowRadius(QWindow *window, int radius) {
    if (radius < 0 || !onCocoaGuiThread() || !window
        || window->thread() != QThread::currentThread())
        return false;
    if (radius == 0) {
        auto it = states.constFind(window);
        if (it != states.cend())
            return it.value()->setRadius(0);
    }
    if (!nativeWindow(window))
        return false;
    return stateFor(window)->setRadius(radius);
}

bool SetNoTitleBar(QWindow *window, bool no_title_bar) {
    if (!onCocoaGuiThread() || !window || window->thread() != QThread::currentThread())
        return false;
    if (!no_title_bar) {
        auto it = states.constFind(window);
        if (it != states.cend())
            return it.value()->setNoTitleBar(false);
    }
    if (!nativeWindow(window))
        return false;
    return stateFor(window)->setNoTitleBar(no_title_bar);
}

bool SetWindowPosition(QWindow *window, const QPoint &position) {
    const NativeWindow native = nativeWindow(window);
    if (!native || !window->isVisible() || !native.window.visible
        || native.window.miniaturized || fullScreen(native.window) || native.window.zoomed
        || (window->windowStates() & (Qt::WindowMaximized | Qt::WindowFullScreen)))
        return false;
    // Cocoa QPA performs the logical-global -> NSScreen-point conversion,
    // including per-screen scale overrides and the content/frame offset.
    // Unlike a manual main-screen Y flip this also respects Qt's DPI policy.
    window->setPosition(position);
    return true;
}

bool IsWindowPositionSupported() {
    return onCocoaGuiThread() && [NSScreen screens].count != 0;
}

bool HasCompositingManager() {
    // AppKit desktop windows are always composited by WindowServer.
    return onCocoaGuiThread() && [NSScreen screens].count != 0;
}

bool IsBlurBehindSupported() {
    return HasCompositingManager() && transparencyAllowed();
}
} // namespace bernese::window_effects

namespace bernese::window_utils {
QStringList TopLevelWindowClassAt(const QPoint &native_pos) {
    if (!onCocoaGuiThread())
        return {};
    NSScreen *primary = [NSScreen screens].firstObject;
    if (!primary)
        return {};
    // Native macOS input here is Quartz global desktop POINTS (top-left of
    // the primary display), not backing pixels or Qt scale-factor coordinates.
    // AppKit's hit query accounts for transparent regions and ignores windows
    // which ignore mouse events, including when another application is on top.
    const NSPoint point = NSMakePoint(native_pos.x(), NSMaxY(primary.frame) - native_pos.y());
    const NSInteger number = [NSWindow windowNumberAtPoint:point belowWindowWithWindowNumber:0];
    NSWindow *window = number > 0 ? [NSApp windowWithWindowNumber:number] : nil;
    if (!window)
        return {};
    // Cocoa has no cross-process WM_CLASS. Return the real Objective-C class
    // only for an in-process NSWindow; never substitute its title/owner/bundle.
    return {QString::fromNSString(NSStringFromClass([window class]))};
}
} // namespace bernese::window_utils

@interface GX7MacMenuTarget : NSObject <NSMenuItemValidation> {
    QPointer<QWindow> _window;
    __weak NSView *_view;
    __weak NSWindow *_native;
}
- (instancetype)initWithWindow:(QWindow *)window native:(NativeWindow)native;
- (void)performMiniaturize:(NSMenuItem *)sender;
- (void)performZoom:(NSMenuItem *)sender;
- (void)toggleFullScreen:(NSMenuItem *)sender;
- (void)performClose:(NSMenuItem *)sender;
@end

@implementation GX7MacMenuTarget
- (instancetype)initWithWindow:(QWindow *)window native:(NativeWindow)native {
    self = [super init];
    if (self) {
        _window = window;
        _view = native.view;
        _native = native.window;
    }
    return self;
}
- (BOOL)validateMenuItem:(NSMenuItem *)item {
    const NativeWindow current = nativeWindow(_window);
    if (!current || current.view != _view || current.window != _native
        || !current.window.visible || current.window.attachedSheet
        || (NSApp.modalWindow && NSApp.modalWindow != current.window))
        return NO;
    NSWindow *window = current.window;
    const SEL action = item.action;
    if (action == @selector(performClose:))
        return (window.styleMask & NSWindowStyleMaskClosable)
            && [window standardWindowButton:NSWindowCloseButton].enabled;
    const bool resizable = (window.styleMask & NSWindowStyleMaskResizable)
        && _window->minimumSize() != _window->maximumSize();
    if (action == @selector(toggleFullScreen:))
        return fullScreen(window) || (resizable && !window.sheetParent
            && (window.collectionBehavior & NSWindowCollectionBehaviorFullScreenPrimary)
            && !(window.collectionBehavior & NSWindowCollectionBehaviorFullScreenAuxiliary));
    if (fullScreen(window) || window.miniaturized || window.sheetParent)
        return NO;
    if (action == @selector(performMiniaturize:))
        return (window.styleMask & NSWindowStyleMaskMiniaturizable)
            && [window standardWindowButton:NSWindowMiniaturizeButton].enabled;
    if (action == @selector(performZoom:))
        return resizable && [window standardWindowButton:NSWindowZoomButton].enabled;
    return NO;
}
- (void)performMiniaturize:(NSMenuItem *)sender {
    if ([self validateMenuItem:sender])
        [_native performMiniaturize:sender];
}
- (void)performZoom:(NSMenuItem *)sender {
    if ([self validateMenuItem:sender])
        [_native performZoom:sender];
}
- (void)toggleFullScreen:(NSMenuItem *)sender {
    if ([self validateMenuItem:sender])
        [_native toggleFullScreen:sender];
}
- (void)performClose:(NSMenuItem *)sender {
    if ([self validateMenuItem:sender])
        [_native performClose:sender];
}
@end

bool gx7ShowMacSystemMenu(QWindow *window, const QPoint &globalPosition) {
    const NativeWindow native = nativeWindow(window);
    if (!native || !window->isVisible() || !native.window.visible || native.window.miniaturized
        || window->width() <= 0 || window->height() <= 0)
        return false;
    NSMenu *menu = [[NSMenu alloc] initWithTitle:@""];
    // NSMenuItem does not retain its target. ARC may otherwise end this
    // local's lifetime before the synchronous popup enters its nested loop.
    GX7MacMenuTarget *target __attribute__((objc_precise_lifetime)) =
        [[GX7MacMenuTarget alloc] initWithWindow:window native:native];
    const auto add = [&](const char *title, SEL action) {
        NSMenuItem *item = [[NSMenuItem alloc]
            initWithTitle:QCoreApplication::translate("GX7MacSystemMenu", title).toNSString()
            action:action keyEquivalent:@""];
        item.target = target;
        item.enabled = [target validateMenuItem:item];
        [menu addItem:item];
    };
    add("Minimize", @selector(performMiniaturize:));
    add(native.window.zoomed ? "Restore" : "Zoom", @selector(performZoom:));
    add(fullScreen(native.window) ? "Exit Full Screen" : "Enter Full Screen",
        @selector(toggleFullScreen:));
    [menu addItem:[NSMenuItem separatorItem]];
    add("Close", @selector(performClose:));
    const QPoint local = window->mapFromGlobal(globalPosition);
    const NSRect bounds = native.view.bounds;
    const CGFloat x = NSMinX(bounds) + local.x() * bounds.size.width / window->width();
    const CGFloat y = local.y() * bounds.size.height / window->height();
    const NSPoint anchor = NSMakePoint(x, native.view.flipped ? NSMinY(bounds) + y
                                                            : NSMaxY(bounds) - y);
    // No activateIgnoringOtherApps, makeKeyWindow, level change, or app-global
    // menu replacement. Validation also rechecks the physical surface when a
    // nested native menu loop outlives the original QWindow/surface.
    return [menu popUpMenuPositioningItem:nil atLocation:anchor inView:native.view];
}
