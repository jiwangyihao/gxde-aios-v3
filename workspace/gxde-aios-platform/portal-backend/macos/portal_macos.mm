#include <gxde_platform/portal.h>

#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <CoreGraphics/CoreGraphics.h>

#include <QElapsedTimer>
#include <QGuiApplication>
#include <QHash>
#include <QPointer>
#include <QScreen>
#include <QSet>
#include <QStyleHints>
#include <QThread>
#include <QTimer>
#include <QUuid>
#include <algorithm>
#include <cmath>
#include <functional>
#include <map>
#include <utility>
#include <vector>

// This is a real nonactivating panel, not an NSWindow with a panel-only style bit.
@interface GXDEPortalPanel : NSPanel
@end
@implementation GXDEPortalPanel
- (BOOL)canBecomeKeyWindow { return NO; }
- (BOOL)canBecomeMainWindow { return NO; }
@end

namespace gxde::platform {
namespace {

template<class T> class Cf final {
public:
    explicit Cf(T value = nullptr) : value_(value) {}
    ~Cf() { if (value_) CFRelease(value_); }
    Cf(const Cf &) = delete;
    Cf &operator=(const Cf &) = delete;
    Cf(Cf &&other) noexcept : value_(std::exchange(other.value_, nullptr)) {}
    Cf &operator=(Cf &&other) noexcept {
        if (this != &other) {
            if (value_) CFRelease(value_);
            value_ = std::exchange(other.value_, nullptr);
        }
        return *this;
    }
    T get() const { return value_; }
    explicit operator bool() const { return value_ != nullptr; }
private:
    T value_;
};

Status guiStatus()
{
    auto *app = qobject_cast<QGuiApplication *>(QCoreApplication::instance());
    if (!app || QThread::currentThread() != app->thread())
        return {Code::Invalid, QStringLiteral("The portal requires the GUI thread.")};
    if (QGuiApplication::platformName() != QStringLiteral("cocoa"))
        return {Code::Unsupported, QStringLiteral("The Cocoa Qt platform plugin is required.")};
    return {};
}

Status axStatus(AXError error, const QString &operation)
{
    if (error == kAXErrorSuccess) return {};
    Code code = Code::Failed;
    if (error == kAXErrorAPIDisabled) code = Code::Denied;
    else if (error == kAXErrorInvalidUIElement) code = Code::NotFound;
    else if (error == kAXErrorAttributeUnsupported || error == kAXErrorActionUnsupported
             || error == kAXErrorNotImplemented) code = Code::Unsupported;
    return {code, operation + QStringLiteral(" (Accessibility error %1).").arg(int(error))};
}

Status accessibilityStatus()
{
    if (auto status = guiStatus(); !status) return status;
    if (!AXIsProcessTrusted())
        return {Code::Denied, QStringLiteral("Allow this application in macOS Privacy & Security > Accessibility.")};
    return {};
}

Cf<CFTypeRef> attribute(AXUIElementRef element, CFStringRef name, AXError *result = nullptr)
{
    CFTypeRef value = nullptr;
    const AXError error = AXUIElementCopyAttributeValue(element, name, &value);
    if (result) *result = error;
    return Cf<CFTypeRef>(value);
}

QString stringValue(CFTypeRef value)
{
    if (!value || CFGetTypeID(value) != CFStringGetTypeID()) return {};
    return QString::fromNSString((__bridge NSString *)value);
}

bool booleanValue(CFTypeRef value)
{
    return value && CFGetTypeID(value) == CFBooleanGetTypeID()
        && CFBooleanGetValue(static_cast<CFBooleanRef>(value));
}

class WorkspaceNotifications final {
public:
    explicit WorkspaceNotifications(std::function<void()> changed) {
        tokens_ = [NSMutableArray array];
        NSNotificationCenter *center = NSWorkspace.sharedWorkspace.notificationCenter;
        for (NSString *name in @[NSWorkspaceDidLaunchApplicationNotification,
                                NSWorkspaceDidTerminateApplicationNotification,
                                NSWorkspaceDidActivateApplicationNotification,
                                NSWorkspaceActiveSpaceDidChangeNotification]) {
            id token = [center addObserverForName:name object:nil queue:NSOperationQueue.mainQueue
                usingBlock:^(NSNotification *) { changed(); }];
            [tokens_ addObject:token];
        }
    }
    ~WorkspaceNotifications() {
        for (id token in tokens_)
            [NSWorkspace.sharedWorkspace.notificationCenter removeObserver:token];
    }
private:
    NSMutableArray *__strong tokens_;
};

// AX notifications are optional for individual applications. Unsupported notifications
// do not make their windows inaccessible; the authoritative snapshot is still list().
class AxSubscription final {
public:
    AxSubscription(pid_t pid, std::function<void(AXUIElementRef, CFStringRef)> changed)
        : changed_(std::move(changed)), application_(AXUIElementCreateApplication(pid)) {
        if (!application_) return;
        AXUIElementSetMessagingTimeout(application_.get(), 0.25f);
        AXObserverRef observer = nullptr;
        if (AXObserverCreate(pid, callback, &observer) != kAXErrorSuccess) return;
        observer_ = Cf<AXObserverRef>(observer);
        CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer), kCFRunLoopCommonModes);
        for (CFStringRef name : {kAXWindowCreatedNotification, kAXFocusedWindowChangedNotification,
                                 kAXMainWindowChangedNotification})
            AXObserverAddNotification(observer, application_.get(), name, this);
    }
    ~AxSubscription() {
        if (observer_)
            CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer_.get()),
                                  kCFRunLoopCommonModes);
    }
    AXUIElementRef application() const { return application_.get(); }
    void watch(const std::vector<AXUIElementRef> &windows) {
        if (!observer_) return;
        for (const auto &old : windows_) {
            if (std::none_of(windows.begin(), windows.end(), [&](AXUIElementRef value) {
                    return CFEqual(old.get(), value);
                })) {
                for (CFStringRef name : windowNotifications())
                    AXObserverRemoveNotification(observer_.get(), old.get(), name);
            }
        }
        std::vector<Cf<AXUIElementRef>> next;
        next.reserve(windows.size());
        for (AXUIElementRef window : windows) {
            if (std::none_of(windows_.begin(), windows_.end(), [&](const auto &old) {
                    return CFEqual(old.get(), window);
                })) {
                for (CFStringRef name : windowNotifications())
                    AXObserverAddNotification(observer_.get(), window, name, this);
            }
            next.emplace_back(static_cast<AXUIElementRef>(CFRetain(window)));
        }
        windows_ = std::move(next);
    }
private:
    static const std::vector<CFStringRef> &windowNotifications() {
        static const std::vector<CFStringRef> names{kAXUIElementDestroyedNotification,
            kAXWindowMiniaturizedNotification, kAXWindowDeminiaturizedNotification,
            kAXTitleChangedNotification, kAXMovedNotification, kAXResizedNotification};
        return names;
    }
    static void callback(AXObserverRef, AXUIElementRef element, CFStringRef name, void *context) {
        static_cast<AxSubscription *>(context)->changed_(element, name);
    }
    std::function<void(AXUIElementRef, CFStringRef)> changed_;
    Cf<AXUIElementRef> application_;
    Cf<AXObserverRef> observer_;
    std::vector<Cf<AXUIElementRef>> windows_;
};

bool mayListen()
{
    if (@available(macOS 10.15, *)) return CGPreflightListenEventAccess();
    return AXIsProcessTrusted();
}

class MacDragWatcher final : public IDragWatcher {
public:
    MacDragWatcher() {
        permissionTimer_.setInterval(1000);
        connect(&permissionTimer_, &QTimer::timeout, this, [this] {
            if (!mayListen() || !tap_ || !CGEventTapIsEnabled(tap_.get())) close();
        });
    }
    ~MacDragWatcher() override { stop(); }
    Status start() override {
        if (auto status = guiStatus(); !status) return status;
        if (tap_) return {};
        if (!mayListen())
            return {Code::Denied, QStringLiteral("Allow this application in macOS Privacy & Security > Input Monitoring.")};
        // Deliberately exclude all keyboard events and clipboard/pasteboard reads.
        const CGEventMask mask = CGEventMaskBit(kCGEventLeftMouseDown) | CGEventMaskBit(kCGEventLeftMouseUp)
            | CGEventMaskBit(kCGEventRightMouseDown) | CGEventMaskBit(kCGEventRightMouseUp)
            | CGEventMaskBit(kCGEventOtherMouseDown) | CGEventMaskBit(kCGEventOtherMouseUp)
            | CGEventMaskBit(kCGEventLeftMouseDragged) | CGEventMaskBit(kCGEventRightMouseDragged)
            | CGEventMaskBit(kCGEventOtherMouseDragged);
        tap_ = Cf<CFMachPortRef>(CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap,
                                               kCGEventTapOptionListenOnly, mask, event, this));
        if (!tap_)
            return {Code::Denied, QStringLiteral("macOS refused the mouse-only event tap.")};
        source_ = Cf<CFRunLoopSourceRef>(CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap_.get(), 0));
        if (!source_) { stop(); return {Code::Failed, QStringLiteral("Cannot create the event-tap run-loop source.")}; }
        CFRunLoopAddSource(CFRunLoopGetMain(), source_.get(), kCFRunLoopCommonModes);
        CGEventTapEnable(tap_.get(), true);
        if (!CGEventTapIsEnabled(tap_.get())) {
            stop();
            return {Code::Denied, QStringLiteral("macOS did not enable the mouse event tap.")};
        }
        ++generation_;
        permissionTimer_.start();
        workspace_ = std::make_unique<WorkspaceNotifications>([this] { queueFullscreen(); });
        queueFullscreen();
        return {};
    }
    void stop() override {
        ++generation_;
        permissionTimer_.stop();
        workspace_.reset();
        focusObserver_.reset();
        focusedPid_ = 0;
        if (tap_) CGEventTapEnable(tap_.get(), false);
        if (source_) CFRunLoopRemoveSource(CFRunLoopGetMain(), source_.get(), kCFRunLoopCommonModes);
        source_ = Cf<CFRunLoopSourceRef>();
        tap_ = Cf<CFMachPortRef>();
        button_ = -1;
        dragging_ = false;
        fullscreenKnown_ = false;
        if (announcedDrag_) { announcedDrag_ = false; Q_EMIT dragEnded(); }
    }
private:
    static CGEventRef event(CGEventTapProxy, CGEventType type, CGEventRef event, void *context) {
        auto *self = static_cast<MacDragWatcher *>(context);
        if (type == kCGEventTapDisabledByTimeout || type == kCGEventTapDisabledByUserInput) {
            const quint64 generation = self->generation_;
            QMetaObject::invokeMethod(self, [self, generation] {
                if (self->generation_ == generation && self->tap_) self->close();
            }, Qt::QueuedConnection);
            return event;
        }
        const int button = int(CGEventGetIntegerValueField(event, kCGMouseEventButtonNumber));
        const CGPoint point = CGEventGetLocation(event);
        if (type == kCGEventLeftMouseDown || type == kCGEventRightMouseDown || type == kCGEventOtherMouseDown) {
            if (self->button_ < 0) { self->button_ = button; self->origin_ = point; }
        } else if (type == kCGEventLeftMouseUp || type == kCGEventRightMouseUp || type == kCGEventOtherMouseUp) {
            if (button == self->button_) {
                self->button_ = -1;
                if (self->dragging_) { self->dragging_ = false; self->queueDrag(false); }
            }
        } else if (button == self->button_ && !self->dragging_) {
            // CGEvent positions are desktop points, not backing-store pixels.
            const qreal threshold = QGuiApplication::styleHints()->startDragDistance();
            if (std::hypot(point.x - self->origin_.x, point.y - self->origin_.y) >= threshold) {
                self->dragging_ = true;
                self->queueDrag(true);
            }
        }
        return event;
    }
    void queueDrag(bool dragging) {
        const quint64 generation = generation_;
        QMetaObject::invokeMethod(this, [this, generation, dragging] {
            if (generation != generation_ || !tap_ || dragging == announcedDrag_) return;
            announcedDrag_ = dragging;
            if (dragging) Q_EMIT dragStarted(QStringList{});
            else Q_EMIT dragEnded();
        }, Qt::QueuedConnection);
    }
    void close() { stop(); Q_EMIT portalClosed(); }
    void queueFullscreen() {
        if (fullscreenPending_) return;
        fullscreenPending_ = true;
        QMetaObject::invokeMethod(this, [this] {
            fullscreenPending_ = false;
            if (!tap_ || !AXIsProcessTrusted()) return;
            const pid_t pid = NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;
            if (pid != focusedPid_) {
                focusObserver_.reset();
                focusedPid_ = pid;
                if (pid > 0)
                    focusObserver_ = std::make_unique<AxSubscription>(pid,
                        [this](AXUIElementRef, CFStringRef) { queueFullscreen(); });
            }
            if (!focusObserver_ || !focusObserver_->application()) return;
            auto focused = attribute(focusObserver_->application(), kAXFocusedWindowAttribute);
            if (!focused || CFGetTypeID(focused.get()) != AXUIElementGetTypeID()) return;
            auto window = static_cast<AXUIElementRef>(focused.get());
            AXUIElementSetMessagingTimeout(window, 0.25f);
            focusObserver_->watch({window});
            // Report fullscreen only when the application exposes its AX fullscreen state.
            auto value = attribute(window, CFSTR("AXFullScreen"));
            if (!value || CFGetTypeID(value.get()) != CFBooleanGetTypeID()) return;
            const bool fullscreen = booleanValue(value.get());
            if (!fullscreenKnown_ || fullscreen != fullscreen_) {
                fullscreenKnown_ = true;
                fullscreen_ = fullscreen;
                Q_EMIT fullscreenChanged(fullscreen);
            }
        }, Qt::QueuedConnection);
    }
    Cf<CFMachPortRef> tap_;
    Cf<CFRunLoopSourceRef> source_;
    QTimer permissionTimer_;
    std::unique_ptr<WorkspaceNotifications> workspace_;
    std::unique_ptr<AxSubscription> focusObserver_;
    pid_t focusedPid_ = 0;
    quint64 generation_ = 0;
    CGPoint origin_{};
    int button_ = -1;
    bool dragging_ = false, announcedDrag_ = false;
    bool fullscreen_ = false, fullscreenKnown_ = false, fullscreenPending_ = false;
};

class MacOverlayWindow final : public IOverlayWindow {
public:
    explicit MacOverlayWindow(QWindow &window)
        : window_(&window), initiallyHidden_(!window.isVisible()), oldParent_(window.parent()),
          oldFlags_(window.flags()), oldGeometry_(window.geometry()) {}
    ~MacOverlayWindow() override {
        hide();
        if (attached_ && window_) {
            window_->setParent(oldParent_);
            window_->setFlags(oldFlags_);
            window_->setGeometry(oldGeometry_);
        }
        foreignHost_.reset();
        [panel_ close];
    }
    Status show(const QRect &geometry) override {
        if (auto status = guiStatus(); !status) return status;
        if (!window_) return {Code::NotFound, QStringLiteral("The overlay QWindow has been destroyed.")};
        if (!initiallyHidden_) return {Code::Invalid, QStringLiteral("The overlay QWindow must initially be hidden.")};
        if (geometry.isEmpty()) return {Code::Invalid, QStringLiteral("The overlay geometry is empty.")};
        if (window_->modality() != Qt::NonModal)
            return {Code::Invalid, QStringLiteral("A nonactivating overlay cannot be modal.")};
        if (!panel_) {
            panel_ = [[GXDEPortalPanel alloc] initWithContentRect:NSMakeRect(0, 0, 1, 1)
                styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
                backing:NSBackingStoreBuffered defer:NO];
            if (!panel_) return {Code::Failed, QStringLiteral("Cannot create the native overlay panel.")};
            panel_.releasedWhenClosed = NO;
            panel_.hidesOnDeactivate = NO;
            panel_.floatingPanel = YES;
            panel_.becomesKeyOnlyIfNeeded = YES;
            panel_.level = NSFloatingWindowLevel;
            panel_.opaque = NO;
            panel_.backgroundColor = NSColor.clearColor;
            panel_.animationBehavior = NSWindowAnimationBehaviorNone;
            panel_.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces
                | NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorIgnoresCycle;
            foreignHost_.reset(QWindow::fromWinId(reinterpret_cast<WId>((__bridge void *)panel_.contentView)));
            if (!foreignHost_) {
                [panel_ close]; panel_ = nil;
                return {Code::Unsupported, QStringLiteral("Qt cannot embed the QWindow into the native panel.")};
            }
            positioner_.setFlags(Qt::Tool | Qt::FramelessWindowHint | Qt::WindowDoesNotAcceptFocus);
            window_->setParent(foreignHost_.get());
            window_->setFlags((oldFlags_ & ~Qt::WindowType_Mask) | Qt::SubWindow
                              | Qt::FramelessWindowHint | Qt::WindowDoesNotAcceptFocus);
            attached_ = true;
        }
        // A never-shown Qt window performs Qt's public logical-to-native conversion,
        // including user scale factors, mixed Retina scales, and negative screen origins.
        // No private Qt screen APIs or guessed NSScreen/QScreen name matching is needed.
        if (QScreen *screen = QGuiApplication::screenAt(geometry.topLeft()))
            positioner_.setScreen(screen);
        positioner_.setGeometry(geometry);
        positioner_.create();
        NSView *reference = (__bridge NSView *)reinterpret_cast<void *>(positioner_.winId());
        if (!reference.window) return {Code::Failed, QStringLiteral("Qt did not create the geometry conversion window.")};
        const NSRect frame = [reference.window convertRectToScreen:reference.bounds];
        foreignHost_->setScreen(positioner_.screen());
        [panel_ setFrame:frame display:NO];
        window_->setGeometry(QRect(QPoint(0, 0), geometry.size()));
        foreignHost_->show();
        window_->show();
        [panel_ orderFrontRegardless];
        NSView *view = (__bridge NSView *)reinterpret_cast<void *>(window_->winId());
        if (view.window != panel_ || !panel_.visible || panel_.keyWindow || panel_.mainWindow) {
            hide();
            return {Code::Failed, QStringLiteral("The nonactivating panel could not host the QWindow safely.")};
        }
        return {};
    }
    void hide() override {
        if (attached_ && window_) window_->hide();
        if (foreignHost_) foreignHost_->hide();
        [panel_ orderOut:nil];
    }
private:
    QPointer<QWindow> window_;
    bool initiallyHidden_;
    QPointer<QWindow> oldParent_;
    Qt::WindowFlags oldFlags_;
    QRect oldGeometry_;
    bool attached_ = false;
    QWindow positioner_;
    std::unique_ptr<QWindow> foreignHost_;
    GXDEPortalPanel *__strong panel_ = nil;
};

struct MacWindow final {
    MacWindow(AXUIElementRef value, pid_t owner, QString token)
        : element(static_cast<AXUIElementRef>(CFRetain(value))), pid(owner), id(std::move(token)) {}
    Cf<AXUIElementRef> element;
    pid_t pid;
    QString id;
};

class MacTaskWindows final : public ITaskWindows {
public:
    MacTaskWindows() : prefix_(QUuid::createUuid().toString(QUuid::WithoutBraces)) {
        if (guiStatus()) workspace_ = std::make_unique<WorkspaceNotifications>([this] { changed(); });
    }
    ~MacTaskWindows() override {
        workspace_.reset();
        observers_.clear();
    }
    Status list(QList<TaskWindow> &windows) override {
        windows.clear();
        if (auto status = guiStatus(); !status) return status;
        const bool applicationOnly = !AXIsProcessTrusted();
        setProperty("applicationActivationOnly", applicationOnly);
        if (applicationOnly) {
            observers_.clear();
            entries_.clear();
            return listSingleWindows(windows);
        }
        singleWindows_.clear();
        Cf<CFArrayRef> cgWindows(CGWindowListCopyWindowInfo(kCGWindowListOptionAll | kCGWindowListExcludeDesktopElements,
                                                          kCGNullWindowID));
        if (!cgWindows) return {Code::Failed, QStringLiteral("WindowServer refused window enumeration.")};
        QSet<pid_t> candidates;
        for (CFIndex i = 0; i < CFArrayGetCount(cgWindows.get()); ++i) {
            auto dictionary = static_cast<CFDictionaryRef>(CFArrayGetValueAtIndex(cgWindows.get(), i));
            auto pidValue = static_cast<CFNumberRef>(CFDictionaryGetValue(dictionary, kCGWindowOwnerPID));
            auto layerValue = static_cast<CFNumberRef>(CFDictionaryGetValue(dictionary, kCGWindowLayer));
            int pid = 0, layer = 0;
            if (pidValue && layerValue && CFNumberGetValue(pidValue, kCFNumberIntType, &pid)
                && CFNumberGetValue(layerValue, kCFNumberIntType, &layer) && layer == 0 && pid > 0)
                candidates.insert(pid);
        }
        // A minimized application may have no remaining WindowServer surface.
        for (NSRunningApplication *app in NSWorkspace.sharedWorkspace.runningApplications)
            if (app.activationPolicy == NSApplicationActivationPolicyRegular && !app.terminated)
                candidates.insert(app.processIdentifier);
        const pid_t frontmost = NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;
        QList<TaskWindow> result;
        QHash<QString, std::shared_ptr<MacWindow>> next;
        for (pid_t pid : candidates) {
            auto &subscription = observers_[pid];
            if (!subscription)
                subscription = std::make_unique<AxSubscription>(pid, [this](AXUIElementRef element, CFStringRef notification) {
                    if (CFEqual(notification, kAXUIElementDestroyedNotification)) {
                        for (auto it = entries_.begin(); it != entries_.end();) {
                            if (CFEqual(it.value()->element.get(), element)) it = entries_.erase(it);
                            else ++it;
                        }
                    }
                    changed();
                });
            if (!subscription->application()) continue;
            AXError error = kAXErrorSuccess;
            auto values = attribute(subscription->application(), kAXWindowsAttribute, &error);
            // An unresponsive or non-AX process must not hide other applications.
            if (error == kAXErrorAttributeUnsupported || error == kAXErrorNoValue
                || error == kAXErrorNotImplemented || error == kAXErrorCannotComplete
                || error == kAXErrorInvalidUIElement) continue;
            if (error != kAXErrorSuccess)
                return axStatus(error, QStringLiteral("Cannot enumerate application %1").arg(pid));
            if (!values || CFGetTypeID(values.get()) != CFArrayGetTypeID())
                return {Code::Failed, QStringLiteral("An application returned an invalid Accessibility window list.")};
            auto array = static_cast<CFArrayRef>(values.get());
            auto focused = pid == frontmost ? attribute(subscription->application(), kAXFocusedWindowAttribute)
                                            : Cf<CFTypeRef>();
            NSRunningApplication *application = [NSRunningApplication runningApplicationWithProcessIdentifier:pid];
            const QString appId = QString::fromNSString(application.bundleIdentifier ?: application.executableURL.path);
            std::vector<AXUIElementRef> watched;
            watched.reserve(size_t(CFArrayGetCount(array)));
            for (CFIndex i = 0; i < CFArrayGetCount(array); ++i) {
                CFTypeRef value = CFArrayGetValueAtIndex(array, i);
                if (CFGetTypeID(value) != AXUIElementGetTypeID()) continue;
                auto element = static_cast<AXUIElementRef>(value);
                AXUIElementSetMessagingTimeout(element, 0.25f);
                auto role = attribute(element, kAXRoleAttribute);
                if (!role || !CFEqual(role.get(), kAXWindowRole)) continue;
                auto subrole = attribute(element, kAXSubroleAttribute);
                if (subrole && !CFEqual(subrole.get(), kAXStandardWindowSubrole)
                    && !CFEqual(subrole.get(), kAXDialogSubrole)) continue;
                watched.push_back(element);
                std::shared_ptr<MacWindow> entry;
                for (const auto &old : entries_)
                    if (old->pid == pid && CFEqual(old->element.get(), element)) { entry = old; break; }
                if (!entry) entry = std::make_shared<MacWindow>(element, pid,
                    QStringLiteral("macos:%1:%2").arg(prefix_).arg(++serial_));
                next.insert(entry->id, entry);
                auto title = attribute(element, kAXTitleAttribute);
                auto minimized = attribute(element, kAXMinimizedAttribute);
                result.push_back({entry->id, stringValue(title.get()), appId,
                    focused && CFEqual(focused.get(), element), booleanValue(minimized.get())});
            }
            subscription->watch(watched);
        }
        for (auto it = observers_.begin(); it != observers_.end();) {
            if (!candidates.contains(it->first)) it = observers_.erase(it);
            else ++it;
        }
        entries_ = std::move(next);
        windows = std::move(result);
        return {};
    }
    Status activate(const QString &id) override {
        if (auto status = guiStatus(); !status) return status;
        if (singleWindows_.contains(id)) {
            // Application activation cannot select among siblings. Recheck even
            // without a workspace notification (e.g. a second document opened).
            QList<TaskWindow> current;
            if (auto status = listSingleWindows(current); !status) return status;
            auto it = singleWindows_.constFind(id);
            if (it == singleWindows_.cend() || it->app.terminated)
                return {Code::NotFound, QStringLiteral("The selected window is no longer unambiguous.")};
            if (![it->app activateWithOptions:NSApplicationActivateIgnoringOtherApps])
                return {Code::Denied, QStringLiteral("macOS refused application activation.")};
            return {};
        }
        if (auto status = accessibilityStatus(); !status) return status;
        std::shared_ptr<MacWindow> entry;
        if (auto status = resolve(id, entry); !status) return status;
        auto minimized = attribute(entry->element.get(), kAXMinimizedAttribute);
        if (booleanValue(minimized.get())) {
            if (auto status = setMinimized(id, false); !status) return status;
        }
        NSRunningApplication *app = [NSRunningApplication runningApplicationWithProcessIdentifier:entry->pid];
        if (!app || app.terminated) return {Code::NotFound, QStringLiteral("The window's application has exited.")};
        // Raising only changes z-order. Select the document itself when the
        // application supports AXMain, even if a sibling is already frontmost.
        const auto window = entry->element.get();
        Boolean settable = false;
        AXError error = AXUIElementIsAttributeSettable(window, kAXMainAttribute, &settable);
        if (error == kAXErrorSuccess && settable) {
            error = AXUIElementSetAttributeValue(window, kAXMainAttribute, kCFBooleanTrue);
            if (error != kAXErrorSuccess) return axStatus(error, QStringLiteral("Cannot select the target window"));
        } else if (error != kAXErrorSuccess && error != kAXErrorAttributeUnsupported
                   && error != kAXErrorNotImplemented) {
            return axStatus(error, QStringLiteral("Cannot inspect window selection support"));
        }
        if (![app activateWithOptions:NSApplicationActivateIgnoringOtherApps])
            return {Code::Denied, QStringLiteral("macOS refused application activation.")};
        error = AXUIElementPerformAction(window, kAXRaiseAction);
        if (error != kAXErrorSuccess) return axStatus(error, QStringLiteral("Cannot raise the selected window"));
        changed();

        // AppKit activation is asynchronous and its local active flag can be
        // stale until the next run-loop turn. Read back the remote AX state.
        const auto application = observers_.at(entry->pid)->application();
        QElapsedTimer elapsed;
        elapsed.start();
        for (;;) {
            auto frontmost = attribute(application, kAXFrontmostAttribute, &error);
            if (error != kAXErrorSuccess) return axStatus(error, QStringLiteral("Cannot verify application activation"));
            if (booleanValue(frontmost.get())) {
                auto focused = attribute(application, kAXFocusedWindowAttribute, &error);
                if (error != kAXErrorSuccess && error != kAXErrorNoValue)
                    return axStatus(error, QStringLiteral("Cannot verify the focused window"));
                if (focused && CFEqual(focused.get(), window)) return {};
            }
            if (elapsed.elapsed() >= 150) break;
            QThread::msleep(10);
        }
        if (auto status = resolve(id, entry); !status) return status;
        return {Code::Failed, QStringLiteral("The selected window did not receive focus.")};
    }
    Status setMinimized(const QString &id, bool minimized) override {
        if (auto status = accessibilityStatus(); !status) return status;
        std::shared_ptr<MacWindow> entry;
        if (auto status = resolve(id, entry); !status) return status;
        Boolean settable = false;
        const AXError error = AXUIElementIsAttributeSettable(entry->element.get(), kAXMinimizedAttribute, &settable);
        if (error != kAXErrorSuccess) return axStatus(error, QStringLiteral("Cannot inspect minimization support"));
        if (!settable) return {Code::Unsupported, QStringLiteral("This window does not support minimization.")};
        return axStatus(AXUIElementSetAttributeValue(entry->element.get(), kAXMinimizedAttribute,
                                                    minimized ? kCFBooleanTrue : kCFBooleanFalse),
                        QStringLiteral("Cannot change the window's minimized state"));
    }
    Status preview(const QString &id, QWindow &, const QRect &) override {
        if (auto status = guiStatus(); !status) return status;
        if (id.isEmpty()) return {};
        return {Code::Unsupported, QStringLiteral("macOS does not provide a DWM-style native embedded live window preview.")};
    }
private:
    struct SingleWindow {
        NSRunningApplication *__strong app;
        CGWindowID number;
    };
    QHash<QString, SingleWindow> singleWindows_;

    Status listSingleWindows(QList<TaskWindow> &windows) {
        // WindowServer exposes owner and geometry without granting access to
        // document titles. Count off-screen siblings too, but never offer one.
        NSArray *info = CFBridgingRelease(CGWindowListCopyWindowInfo(
            kCGWindowListOptionAll | kCGWindowListExcludeDesktopElements, kCGNullWindowID));
        if (!info) {
            singleWindows_.clear();
            return {Code::Failed, QStringLiteral("WindowServer refused window enumeration.")};
        }
        // AppKit also registers hidden layer-zero menu bar surfaces per app.
        // Exclude only exact menu strips, not minimized document windows.
        std::vector<CGRect> menuBars;
        const CGFloat top = NSMaxY(NSScreen.screens.firstObject.frame);
        for (NSScreen *screen in NSScreen.screens) {
            const NSRect frame = screen.frame;
            const CGFloat height = NSMaxY(frame) - NSMaxY(screen.visibleFrame);
            if (height > 0)
                menuBars.push_back(CGRectMake(NSMinX(frame), top - NSMaxY(frame), NSWidth(frame), height));
        }
        QHash<pid_t, int> counts;
        for (NSDictionary *row in info) {
            if ([row[(__bridge NSString *)kCGWindowLayer] intValue] != 0) continue;
            if (![row[(__bridge NSString *)kCGWindowIsOnscreen] boolValue]) {
                CGRect bounds;
                auto value = (__bridge CFDictionaryRef)row[(__bridge NSString *)kCGWindowBounds];
                if (value && CGRectMakeWithDictionaryRepresentation(value, &bounds)
                    && std::any_of(menuBars.begin(), menuBars.end(), [&](CGRect bar) {
                        return CGRectEqualToRect(bar, bounds);
                    })) continue;
            }
            const pid_t pid = [row[(__bridge NSString *)kCGWindowOwnerPID] intValue];
            ++counts[pid];
        }
        QHash<QString, SingleWindow> next;
        for (NSDictionary *row in info) {
            if ([row[(__bridge NSString *)kCGWindowLayer] intValue] != 0
                || ![row[(__bridge NSString *)kCGWindowIsOnscreen] boolValue]
                || [row[(__bridge NSString *)kCGWindowAlpha] doubleValue] <= 0) continue;
            const pid_t pid = [row[(__bridge NSString *)kCGWindowOwnerPID] intValue];
            if (pid == QCoreApplication::applicationPid() || counts.value(pid) != 1) continue;
            NSRunningApplication *app = [NSRunningApplication runningApplicationWithProcessIdentifier:pid];
            if (!app || app.terminated || app.activationPolicy != NSApplicationActivationPolicyRegular) continue;
            const CGWindowID number = [row[(__bridge NSString *)kCGWindowNumber] unsignedIntValue];
            if (!number) continue;
            QString id;
            for (auto it = singleWindows_.cbegin(); it != singleWindows_.cend(); ++it) {
                if (it->number == number && [it->app isEqual:app]) { id = it.key(); break; }
            }
            if (id.isEmpty()) id = QStringLiteral("macos:%1:%2").arg(prefix_).arg(++serial_);
            next.insert(id, SingleWindow{app, number});
            windows.push_back({id, QString::fromNSString(app.localizedName),
                QString::fromNSString(app.bundleIdentifier ?: app.executableURL.path), bool(app.active), false});
        }
        singleWindows_ = std::move(next);
        return {};
    }

    Status resolve(const QString &id, std::shared_ptr<MacWindow> &entry) {
        auto it = entries_.find(id);
        if (it == entries_.end()) return {Code::NotFound, QStringLiteral("The window no longer exists.")};
        AXError error = kAXErrorSuccess;
        auto role = attribute(it.value()->element.get(), kAXRoleAttribute, &error);
        if (error != kAXErrorSuccess) {
            if (error == kAXErrorInvalidUIElement) {
                entries_.erase(it);
                changed();
            }
            return axStatus(error, QStringLiteral("Cannot resolve the selected window"));
        }
        if (!role || !CFEqual(role.get(), kAXWindowRole)) {
            entries_.erase(it);
            changed();
            return {Code::NotFound, QStringLiteral("The Accessibility object is no longer a window.")};
        }
        // A closed document can retain an AX role until its destruction
        // notification arrives. Never activate a surviving sibling in its place.
        auto windows = attribute(observers_.at(it.value()->pid)->application(), kAXWindowsAttribute, &error);
        if (error != kAXErrorSuccess && error != kAXErrorNoValue)
            return axStatus(error, QStringLiteral("Cannot inspect the application's current windows"));
        const auto array = windows && CFGetTypeID(windows.get()) == CFArrayGetTypeID()
            ? static_cast<CFArrayRef>(windows.get()) : nullptr;
        if (!array || !CFArrayContainsValue(array, CFRangeMake(0, CFArrayGetCount(array)), it.value()->element.get())) {
            entries_.erase(it);
            changed();
            return {Code::NotFound, QStringLiteral("The selected window is no longer listed by its application.")};
        }
        entry = it.value();
        return {};
    }
    void changed() {
        if (changePending_) return;
        changePending_ = true;
        QMetaObject::invokeMethod(this, [this] { changePending_ = false; Q_EMIT windowsChanged(); }, Qt::QueuedConnection);
    }
    QString prefix_;
    quint64 serial_ = 0;
    QHash<QString, std::shared_ptr<MacWindow>> entries_;
    std::map<pid_t, std::unique_ptr<AxSubscription>> observers_;
    std::unique_ptr<WorkspaceNotifications> workspace_;
    bool changePending_ = false;
};

} // namespace

std::unique_ptr<IDragWatcher> createDragWatcher() { return std::make_unique<MacDragWatcher>(); }
std::unique_ptr<IOverlayWindow> createOverlayWindow(QWindow &window) { return std::make_unique<MacOverlayWindow>(window); }
std::unique_ptr<ITaskWindows> createTaskWindows() { return std::make_unique<MacTaskWindows>(); }

} // namespace gxde::platform
