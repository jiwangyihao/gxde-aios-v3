#include "PlatformBridge.h"
#include "DesktopServices.h"
#ifdef Q_OS_MACOS
#include <ApplicationServices/ApplicationServices.h>
#include <QDesktopServices>
#include <QUrl>
#endif
#include <QCursor>
#include <QFileInfo>
#include <QGuiApplication>
#include <QPlatformSurfaceEvent>
#include <QTimer>
#include <QUuid>
#include <algorithm>
#include <optional>
#include <utility>
#ifdef GXDE_DESKTOP_NOTIFICATIONS
#include <gxde_platform/notifications.h>
#endif
#ifdef Q_OS_LINUX
#include <gxde_portal/drag_popup.h>
#include <gxde_portal/foreground_fullscreen.h>
#include <gxde_portal/native_window_grid.h>
#endif
#ifdef GXDE_DESKTOP_WINDOW_GRID
#include <gxde_portal/window_grid_session.h>
#endif
#include <QScreen>

using namespace gxde::platform;

struct PlatformBridge::WindowNavigation {
    std::unique_ptr<ITaskWindows> tasks{createTaskWindows()};
#ifdef GXDE_DESKTOP_WINDOW_GRID
    // Same backend from admission through restoration. Its opaque IDs are instance-local.
    std::optional<WindowGridSession> session;
#endif
};

namespace {
QVariantList displayRows(const QList<TaskWindow> &windows, const QString &sessionKey) {
    QVariantList rows;
    rows.reserve(windows.size());
    for (const auto &w : windows)
        rows.append(QVariantMap{{"id", w.id}, {"sessionKey", sessionKey}, {"title", w.title},
                                {"appId", w.appId}, {"active", w.active}, {"minimized", w.minimized}});
    return rows;
}
}

struct PlatformBridge::ChatBackdrop final : QObject {
    enum class Background { Missing, Invalid, Unavailable, Ready };
    struct Input {
        QUrl wallpaper;
        QScreen *screen = nullptr;
        QPlatformWindow *surface = nullptr;
        Background background = Background::Missing;
        bool wanted = false, suitable = false, surfaceLost = false;
        bool operator==(const Input &other) const {
            return wallpaper == other.wallpaper && screen == other.screen && surface == other.surface
                && background == other.background && wanted == other.wanted
                && suitable == other.suitable && surfaceLost == other.surfaceLost;
        }
    };

    ChatBackdrop(PlatformBridge &bridge, PlatformTheme &theme) : bridge(bridge), theme(theme) {
        retry.setSingleShot(true);
        connect(&retry, &QTimer::timeout, this, [this] { evaluate(); });
        connect(&theme, &PlatformTheme::changed, this, [this] { evaluate(); });
    }
    ~ChatBackdrop() override { detach(); }

    static const char *codeName(Code code) {
        switch (code) {
        case Code::Ok: return "Ok";
        case Code::Unsupported: return "Unsupported";
        case Code::Denied: return "Denied";
        case Code::Cancelled: return "Cancelled";
        case Code::NotFound: return "NotFound";
        case Code::Invalid: return "Invalid";
        case Code::Busy: return "Busy";
        case Code::Stopped: return "Stopped";
        case Code::Failed: return "Failed";
        }
        return "Failed";
    }
    static QString failure(const Status &result) {
        return PlatformBridge::tr("不透明回退：系统材质请求未接受（%1）：%2")
            .arg(QLatin1String(codeName(result.code)), result.message);
    }
    static Background background(const QUrl &url) {
        if (url.isEmpty()) return Background::Missing;
        if (!url.isValid() || !url.isLocalFile() || !url.host().isEmpty()
            || url.hasQuery() || url.hasFragment()) return Background::Invalid;
        // Metadata only: never open, decode, copy or report the user's wallpaper.
        const QFileInfo file(url.toLocalFile());
        if (!file.isAbsolute()) return Background::Invalid;
        return file.isFile() && file.isReadable() && file.size() > 0
            ? Background::Ready : Background::Unavailable;
    }
    bool suitable() const {
        return window && qGuiApp && window->thread() == qGuiApp->thread()
            && window->thread() == thread() && window->isTopLevel()
            && window->type() == Qt::Window && !window->transientParent()
            && window->objectName() == QLatin1String("workspaceWindow");
    }
    void publish(bool enabled, QString reason) {
        if (active == enabled && status == reason) return;
        active = enabled;
        status = std::move(reason);
        emit bridge.chatBackdropChanged();
    }
    Status retire() {
        const auto retired = std::move(effects);
        const bool wasApplied = std::exchange(applied, false);
        if (retired && wasApplied && window)
            return retired->setBackdrop(*window, Backdrop::None);
        return {};
    }
    void fallback(QString reason) {
        const QPointer<ChatBackdrop> alive(this);
        const auto result = retire();
        if (!alive) return;
        if (!result)
            reason += PlatformBridge::tr("；移除原材质请求未完成（%1）：%2")
                .arg(QLatin1String(codeName(result.code)), result.message);
        publish(false, std::move(reason));
    }
    Status detach() {
        retry.stop();
        if (window) {
            window->removeEventFilter(this);
            disconnect(window, nullptr, this, nullptr);
        }
        // The effects instance belongs only to this binding. Its destructor also
        // cancels its queued restores/event filters, including after a refusal.
        const auto result = retire();
        window = nullptr;
        last.reset();
        surfaceLost = false;
        return result;
    }
    void configure(QWindow *next, bool enabled) {
        Status removal;
        if (window != next) {
            ++revision;
            removal = detach();
            window = next;
            if (window && window->thread() == thread()) {
                window->installEventFilter(this);
                connect(window, &QWindow::visibilityChanged, this, [this](QWindow::Visibility visibility) {
                    if (visibility == QWindow::Hidden || visibility == QWindow::Minimized) return;
                    surfaceLost = false;
                    last.reset();
                    retry.start();
                });
                connect(window, &QWindow::screenChanged, this, [this] { retry.start(); });
                connect(window, &QWindow::transientParentChanged, this, [this] { retry.start(); });
                connect(window, &QObject::objectNameChanged, this, [this] { retry.start(); });
                // Native cleanup is done at SurfaceAboutToBeDestroyed, while the
                // QWindow is still usable. Let backend destroyed slots finish first.
                connect(window, &QObject::destroyed, this, [this] {
                    if (!window) evaluate();
                }, Qt::QueuedConnection);
            }
        }
        if (wanted != enabled) {
            ++revision;
            wanted = enabled;
        }
        if (!removal) {
            publish(false, PlatformBridge::tr("不透明回退：移除原背景材质请求未完成（%1）：%2")
                .arg(QLatin1String(codeName(removal.code)), removal.message));
            return;
        }
        evaluate();
    }
    void evaluate() {
        if (updating) { retry.start(); return; }
        Input next;
        next.wanted = wanted;
        next.suitable = suitable();
        next.surfaceLost = surfaceLost;
        if (window) {
            next.screen = window->screen();
            next.surface = window->handle();
        }
        if (wanted && next.suitable && !surfaceLost) {
            next.wallpaper = theme.snapshot().wallpaper;
            next.background = background(next.wallpaper);
        }
        // Dark/accent notifications may reveal changed file availability, but do
        // not re-request native material when its actual inputs are unchanged.
        if (last && *last == next) return;
        last = next;
        if (!window) { fallback(PlatformBridge::tr("不透明回退：尚未绑定聊天窗口。")); return; }
        if (!wanted) { fallback(PlatformBridge::tr("不透明回退：已关闭系统背景材质。")); return; }
        if (!next.suitable) {
            fallback(PlatformBridge::tr("不透明回退：背景材质仅用于主聊天顶层窗口（Invalid）。"));
            return;
        }
        if (surfaceLost || !next.screen) {
            fallback(PlatformBridge::tr("不透明回退：聊天窗口表面或屏幕尚未就绪。"));
            return;
        }
        if (next.background != Background::Ready) {
            switch (next.background) {
            case Background::Missing:
                fallback(PlatformBridge::tr("不透明回退：系统未提供背景。")); break;
            case Background::Invalid:
                fallback(PlatformBridge::tr("不透明回退：系统背景不是有效的本地文件。")); break;
            case Background::Unavailable:
                fallback(PlatformBridge::tr("不透明回退：系统背景文件不存在、为空或不可读取。")); break;
            case Background::Ready: break;
            }
            return;
        }

        if (!effects) effects = createWindowEffects();
        // Native creation may deliver Qt events. Keep the backend alive if a
        // callback unbinds/destroys the bridge, and never publish its stale result.
        auto operation = effects;
        const QPointer<ChatBackdrop> alive(this);
        const QPointer<QWindow> target(window);
        const auto version = revision;
        updating = true;
        const auto result = operation->setBackdrop(*target, Backdrop::Blur);
        if (!alive) return;
        updating = false;
        if (effects == operation) applied = applied || bool(result);
        if (version != revision || window != target || effects != operation) {
            retry.start();
            return;
        }
        operation.reset();
        // The existing backend alone may legitimately prepare a pre-show alpha
        // surface. Do not create handles, change formats/frames, or retry Invalid
        // with a replacement surface in this bridge.
        next.surface = target ? target->handle() : nullptr;
        last = next;
        if (!target) { fallback(PlatformBridge::tr("不透明回退：聊天窗口已关闭。")); return; }
        if (!result) { fallback(failure(result)); return; }
        publish(true, PlatformBridge::tr("系统已接受背景材质请求；实际模糊效果由合成器决定。"));
    }
    bool eventFilter(QObject *object, QEvent *event) override {
        if (object != window || event->type() != QEvent::PlatformSurface || updating) return false;
        const auto type = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType();
        if (type == QPlatformSurfaceEvent::SurfaceCreated) {
            surfaceLost = false;
            retry.start();
            return false;
        }
        surfaceLost = true;
        last.reset();
        retry.stop();
        const QPointer<QWindow> target(window);
        fallback(PlatformBridge::tr("不透明回退：聊天窗口表面已释放。"));
        return !target;
    }

    PlatformBridge &bridge;
    PlatformTheme &theme;
    QPointer<QWindow> window;
    std::shared_ptr<WindowEffects> effects;
    std::optional<Input> last;
    QTimer retry;
    quint64 revision = 0;
    bool wanted = false, active = false, applied = false, updating = false, surfaceLost = false;
    QString status = PlatformBridge::tr("不透明回退：尚未绑定聊天窗口。");
};

PlatformBridge::PlatformBridge(QObject *parent) : QObject(parent), m_drag(createDragWatcher()),
    m_navigation(std::make_shared<WindowNavigation>()), m_theme(createPlatformTheme()),
    m_chatBackdrop(std::make_unique<ChatBackdrop>(*this, *m_theme)) {
    connect(&m_daemonServices, &DaemonServices::changed, this, &PlatformBridge::daemonServiceStatesChanged);
    connect(m_drag.get(), &IDragWatcher::dragStarted, this, &PlatformBridge::dragEntered);
    connect(m_drag.get(), &IDragWatcher::dropped, this, [this] {
        if (m_nativeGridActive && !m_overlay) setNativeGridActive(false);
    });
    connect(m_drag.get(), &IDragWatcher::dragEnded, this, [this] {
        const QPointer<PlatformBridge> alive(this);
        cancelWindowGrid();
        if (alive) emit dragEnded();
    });
    connect(m_drag.get(), &IDragWatcher::portalClosed, this, [this] {
        const QPointer<PlatformBridge> alive(this);
        cancelWindowGrid();
        if (alive) emit portalDismissed();
    });
    const auto updateFullscreen = [this](bool fullscreen) {
        if (m_fullscreen == fullscreen) return;
        m_fullscreen = fullscreen;
        emit fullscreenChanged(fullscreen);
    };
#ifdef Q_OS_LINUX
    observeManualPortalAbove(*m_navigation->tasks, *this, [this] { emit manualPortalAboveChanged(); });
    if (!observeForegroundFullscreen(*m_navigation->tasks, *this, updateFullscreen))
#endif
        connect(m_drag.get(), &IDragWatcher::fullscreenChanged, this, updateFullscreen);
    connect(m_navigation->tasks.get(), &ITaskWindows::windowsChanged, this, &PlatformBridge::refreshWindows);
    connect(m_theme.get(), &PlatformTheme::changed, this, &PlatformBridge::themeChanged);
    const auto state = m_drag->start();
    m_statusCode = state.code;
    m_status = state ? tr("全局拖拽已启用") : state.message;
}
PlatformBridge::~PlatformBridge() {
    if (m_chatWindow) {
        m_chatWindow->removeEventFilter(this);
        if (m_chatSurfaceReady && m_decorationEffects)
            m_decorationEffects->setDecorationScheme(*m_chatWindow, DecorationScheme::FollowSystem);
    }
    m_chatBackdrop.reset();
    detachGridWindow();
    disconnect(m_drag.get(), nullptr, this, nullptr);
    disconnect(m_navigation->tasks.get(), nullptr, this, nullptr);
#ifdef GXDE_DESKTOP_WINDOW_GRID
    if (m_navigation->session) m_navigation->session->cancel();
#endif
    disconnect(m_nativeGridObservation);
    m_drag->stop();
    m_overlay.reset();
}
bool PlatformBridge::chatBackdropActive() const {
    return m_chatBackdrop && m_chatBackdrop->window && m_chatBackdrop->active;
}
QString PlatformBridge::chatBackdropStatus() const {
    return m_chatBackdrop ? m_chatBackdrop->status : QString{};
}
void PlatformBridge::configureChatBackdrop(QWindow *window, bool wanted) {
    m_chatBackdrop->configure(window, wanted);
}
QRect PlatformBridge::chatWorkArea() const {
    const auto *screen = m_chatWindow ? m_chatWindow->screen() : nullptr;
    return screen ? screen->availableGeometry() : QRect{};
}
void PlatformBridge::bindChatMainWindow(QWindow &window) {
    if (m_chatWindow) {
        Q_ASSERT(m_chatWindow == &window);
        return;
    }
    m_chatWindow = &window;
    const auto watchScreen = [this](QScreen *screen) {
        disconnect(m_workAreaConnection);
        if (screen) m_workAreaConnection = connect(screen, &QScreen::availableGeometryChanged,
                                                  this, &PlatformBridge::chatWorkAreaChanged);
        emit chatWorkAreaChanged();
    };
    connect(&window, &QWindow::screenChanged, this, watchScreen);
    watchScreen(window.screen());
    window.installEventFilter(this);
    m_chatSurfaceReady = window.handle() != nullptr;
    if (m_chatSurfaceReady) emit chatSurfaceReadyChanged();
    applyChatDecoration();
}

void PlatformBridge::setChatDecorationScheme(Qt::ColorScheme scheme) {
    DecorationScheme choice;
    switch (scheme) {
    case Qt::ColorScheme::Unknown: choice = DecorationScheme::FollowSystem; break;
    case Qt::ColorScheme::Light: choice = DecorationScheme::Light; break;
    case Qt::ColorScheme::Dark: choice = DecorationScheme::Dark; break;
    default: return;
    }
    if (choice == m_decorationScheme) return;
    m_decorationScheme = choice;
    applyChatDecoration();
}

bool PlatformBridge::eventFilter(QObject *object, QEvent *event) {
    if (object == m_chatWindow && event->type() == QEvent::PlatformSurface) {
        const auto kind = static_cast<QPlatformSurfaceEvent *>(event)->surfaceEventType();
        m_chatSurfaceReady = kind == QPlatformSurfaceEvent::SurfaceCreated;
        emit chatSurfaceReadyChanged();
        applyChatDecoration();
    }
    return false;
}

void PlatformBridge::applyChatDecoration() {
    QString message;
    if (m_chatWindow && m_chatSurfaceReady) {
        if (!m_decorationEffects) m_decorationEffects = createWindowEffects();
        const Status result = m_decorationEffects->setDecorationScheme(*m_chatWindow, m_decorationScheme);
        if (result.code == Code::Unsupported)
            message = tr("当前窗口管理器不支持逐窗标题栏配色，保留系统窗饰。");
        else if (!result)
            message = tr("未能更改原生标题栏配色：%1").arg(result.message);
        else if (m_decorationScheme == DecorationScheme::FollowSystem)
            message = tr("标题栏沿用窗口管理器设置，本应用不指定配色。");
        else
            message = tr("已请求本窗口的标题栏配色，实际颜色由窗口管理器决定。");
    }
    if (message != m_decorationStatus) {
        m_decorationStatus = std::move(message);
        emit chatDecorationStatusChanged();
    }
}

QString PlatformBridge::settingsStatus() const {
    const bool windowError = m_windowErrorCode != Code::Ok;
    const auto code = windowError ? m_windowErrorCode : m_statusCode;
    if (code == Code::Ok) return tr("全局拖拽已启用");
    QString reason;
    switch (code) {
    case Code::Unsupported: reason = tr("当前平台不支持"); break;
    case Code::Denied: reason = tr("权限被拒绝"); break;
    case Code::Cancelled: reason = tr("操作已取消"); break;
    case Code::NotFound: reason = tr("未找到所需资源"); break;
    case Code::Invalid: reason = tr("请求无效"); break;
    case Code::Busy: reason = tr("服务忙"); break;
    case Code::Stopped: reason = tr("服务已停止"); break;
    default: reason = tr("操作失败"); break;
    }
    if (windowError) return tr("未能读取窗口列表：%1").arg(reason);
    if (m_statusSource == StatusSource::Overlay) return tr("未能显示传送门：%1").arg(reason);
    return tr("全局拖拽未启用：%1").arg(reason);
}

bool PlatformBridge::report(const Status &state) {
    if (!state) {
        m_status = state.message;
        m_statusCode = state.code;
        m_statusSource = StatusSource::Overlay;
        emit changed();
    }
    return bool(state);
}
bool PlatformBridge::gridRequiresDrag() const {
#ifdef GXDE_DESKTOP_WINDOW_GRID
    return true;
#else
    return false;
#endif
}

void PlatformBridge::setGridStatus(const QString &status) {
    if (m_gridStatus != status) { m_gridStatus = status; emit gridChanged(); }
}

void PlatformBridge::setWindows(QVariantList rows) {
    if (m_windows != rows) { m_windows = std::move(rows); emit windowsChanged(); }
}

void PlatformBridge::startDaemonWindowCheck() {
    // Called only when the primary process actually starts in daemon mode, never on IPC activation.
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    m_noticeOnUnsupportedNavigation = true;
#endif
    refreshWindows();
}

void PlatformBridge::requestWindowAccessibility() {
#ifdef Q_OS_MACOS
    if (!m_applicationActivationOnly) return;
    // Prompt only on a user gesture, from the same process that enumerates windows.
    // The system dialog is asynchronous; its immediate result is not a refusal.
    const void *key = kAXTrustedCheckOptionPrompt;
    const void *value = kCFBooleanTrue;
    const auto options = CFDictionaryCreate(kCFAllocatorDefault, &key, &value, 1,
                                             &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    const bool alreadyTrusted = AXIsProcessTrustedWithOptions(options);
    CFRelease(options);
    if (alreadyTrusted) refreshWindows();
#endif
}

bool PlatformBridge::openWindowAccessibilitySettings() {
#ifdef Q_OS_MACOS
    return m_applicationActivationOnly && QDesktopServices::openUrl(
        QUrl(QStringLiteral("x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")));
#else
    return false;
#endif
}

void PlatformBridge::refreshWindows() {
    // A WM may emit windowsChanged while begin/select/cancel is waiting for its own
    // requests. Never replace an open snapshot with a new live task list or start another.
    if (m_gridBusy) return;
    const QPointer<PlatformBridge> alive(this);
    QList<TaskWindow> live;
    const auto state = m_navigation->tasks->list(live);
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    if (state.code == Code::Unsupported && std::exchange(m_noticeOnUnsupportedNavigation, false)) {
        // Consume the one attempt before publication: a failed/ambiguous delivery is not retried.
        const auto posted = postNotice(tr("传送门：窗口跃迁不可用"),
            tr("当前桌面不支持窗口跃迁。暂存区、内容工厂和聊天仍可使用。"));
        if (!posted) qWarning().noquote() << tr("窗口跃迁提醒未发送：%1").arg(posted.message);
    }
#endif
    // The macOS backend checks trust before enumeration, which may independently fail.
    const bool applicationOnly = m_navigation->tasks->property("applicationActivationOnly").toBool();
    const bool availabilityChanged = m_available != bool(state) || m_applicationActivationOnly != applicationOnly;
    m_applicationActivationOnly = applicationOnly;
    const bool statusChanged = m_windowErrorCode != state.code || (!state && m_windowError != state.message);
    m_windowErrorCode = state.code;
    m_available = bool(state);
    if (!state) {
        m_windowError = state.message;
        m_gridKey.clear(); // The original session can still be cancelled; its cards are no longer safe.
        setWindows({});
        if (alive) setGridStatus(tr("窗口跃迁不可用：%1").arg(state.message));
    } else if (!gridRequiresDrag()) {
        setWindows(displayRows(live, {}));
        if (alive && availabilityChanged) setGridStatus({});
    } else if (availabilityChanged && !m_gridActive) {
        setGridStatus({});
    }
    if (alive && (availabilityChanged || statusChanged)) emit changed();
}

void PlatformBridge::detachGridWindow() {
    disconnect(m_gridVisibility);
    disconnect(m_gridDestruction);
    m_gridWindow = nullptr;
}

bool PlatformBridge::beginWindowGrid(QWindow *portal) {
#ifdef GXDE_DESKTOP_WINDOW_GRID
    if (m_nativeGridActive || !portal || !portal->isVisible() || portal->visibility() == QWindow::Minimized || m_gridBusy)
        return false;
    if (m_gridActive) return m_gridWindow == portal && !m_gridKey.isEmpty();
    m_gridWindow = portal;
    m_gridVisibility = connect(portal, &QWindow::visibilityChanged, this, [this](QWindow::Visibility visibility) {
        if (visibility == QWindow::Hidden || visibility == QWindow::Minimized) cancelWindowGrid();
    });
    m_gridDestruction = connect(portal, &QObject::destroyed, this, &PlatformBridge::cancelWindowGrid);
    if (!m_overlay) {
        const QPointer<PlatformBridge> alive(this);
        const auto grant = beginManualWindowGrid(*m_drag);
        if (!alive) return false;
        if (grant.code != Code::NotFound) {
            if (!grant) {
                detachGridWindow();
                setGridStatus(grant.code == Code::Denied ? tr("权限被拒绝") : tr("操作失败"));
                return false;
            }
            setGridStatus({});
            if (alive) setNativeGridActive(true);
            return true;
        }
    }
    m_navigation->session.emplace(*m_navigation->tasks);
    return transitionGrid(GridOperation::Begin);
#else
    Q_UNUSED(portal);
    return false; // This platform's task list is navigated directly, without minimization.
#endif
}

bool PlatformBridge::selectGridWindow(const QString &sessionKey, const QString &id) {
    if (m_nativeGridActive || m_gridBusy) return false;
    bool valid = !id.isEmpty();
    if (gridRequiresDrag()) {
        // select() independently checks membership and the native window's lifetime.
        valid = valid && m_gridActive && !sessionKey.isEmpty() && sessionKey == m_gridKey;
    } else {
        valid = valid && sessionKey.isEmpty() && std::any_of(m_windows.cbegin(), m_windows.cend(),
            [&](const QVariant &row) { return row.toMap().value("id").toString() == id; });
    }
    if (!valid) {
        setGridStatus(tr("这张窗口卡片已失效，未切换窗口。"));
        return false;
    }
#ifdef GXDE_DESKTOP_WINDOW_GRID
    if (m_navigation->session && std::any_of(m_navigation->session->rows().cbegin(),
            m_navigation->session->rows().cend(), [&](const auto &row) { return row.id == id; })
        && deferWindowGridFocus(*m_navigation->tasks, m_gridWindow, id,
            [self = QPointer<PlatformBridge>(this), sessionKey, id](bool copied) {
                // A retired gesture must not clear busy or cancel a newer chooser.
                if (!self || self->m_gridKey != sessionKey || !self->m_navigation->session) return;
                self->m_gridBusy = false;
                if (!copied || self->m_cancelGridRequested) {
                    self->transitionGrid(GridOperation::Cancel);
                    return;
                }
                // windowsChanged/gridChanged can synchronously start another session.
                if (self->transitionGrid(GridOperation::Select, id) && self && !self->m_navigation->session
                    && !self->m_nativeGridActive)
                    emit self->portalDismissed();
            })) {
        m_gridBusy = true;
        emit gridChanged();
        return true;
    }
    return transitionGrid(GridOperation::Select, id);
#else
    const auto state = m_navigation->tasks->activate(id);
    setGridStatus(state ? QString{} : state.message);
    return bool(state);
#endif
}

bool PlatformBridge::cancelWindowGrid() {
#ifdef GXDE_DESKTOP_WINDOW_GRID
    if (m_nativeGridActive && !m_overlay) {
        setNativeGridActive(false);
        return true;
    }
    if (m_navigation->session) {
        if (m_gridBusy) {
            // WindowGridSession records cancellation even in its nested WM event loop.
            m_cancelGridRequested = true;
            m_navigation->session->cancel();
            return false;
        }
        return transitionGrid(GridOperation::Cancel);
    }
#endif
    return true;
}

#ifdef GXDE_DESKTOP_WINDOW_GRID
bool PlatformBridge::transitionGrid(GridOperation op, QString id) {
    // Platform operations may process window-change and teardown events. Keep the
    // backend AND the session alive until the outermost operation has unwound.
    const auto navigation = m_navigation;
    auto &session = *navigation->session;
    QPointer<PlatformBridge> alive(this);
    m_gridBusy = true;
    m_cancelGridRequested = false;
    emit gridChanged();
    if (!alive) return false;
    Status state;
    if (op == GridOperation::Cancel) state = session.cancel();
    else if (m_cancelGridRequested) state = {Code::Cancelled, tr("窗口选择已取消。")};
    else if (op == GridOperation::Begin) state = session.begin(*m_gridWindow);
    else state = session.select(id);
    if (!alive) return false;
    if (m_cancelGridRequested && op != GridOperation::Cancel) {
        if (session.active()) state = session.cancel();
        if (!alive) return false;
        if (state) state = {Code::Cancelled, tr("窗口选择已取消。")};
    }

    m_gridActive = session.active();
    QVariantList next;
    if (m_gridActive && op == GridOperation::Begin && state) {
        m_gridKey = QUuid::createUuid().toString(QUuid::WithoutBraces);
        next = displayRows(session.rows(), m_gridKey);
    } else if (m_gridActive && op == GridOperation::Select && state.code == Code::NotFound) {
        // Disappeared (possibly reopened with the same title/native ID). Do not promote a replacement.
        next = m_windows;
        next.removeIf([&](const QVariant &v) { return v.toMap().value("id").toString() == id; });
    } else {
        m_gridKey.clear(); // Failed rollback: leave only cancellation available, not stale choices.
    }
    if (!m_gridActive) {
        detachGridWindow();
        navigation->session.reset();
    }
    m_gridStatus = state ? QString{} : state.message;
    m_gridBusy = false;
    setWindows(std::move(next));
    if (alive) emit gridChanged();
    return bool(state);
}
#endif
bool PlatformBridge::manualPortalAboveUnconfirmed() const {
#ifdef Q_OS_LINUX
    return gxde::platform::manualPortalAboveUnconfirmed(*m_navigation->tasks);
#else
    return false;
#endif
}

bool PlatformBridge::dragPopupStillActive() const {
#ifdef Q_OS_LINUX
    return gxde::platform::dragPopupStillActive(*m_drag);
#else
    // These watchers cancel the popup deadline via their drag-ended event.
    return true;
#endif
}
void PlatformBridge::setNativeGridActive(bool active) {
    if (m_nativeGridActive == active) return;
    m_nativeGridActive = active;
    m_nativeGridFeedback.clear();
    if (!active) {
#ifdef Q_OS_LINUX
        const auto result = m_overlay ? nativeGridOutcome(*m_overlay) : finishManualWindowGrid(*m_drag);
        if (!m_overlay) detachGridWindow();
        if (result == NativeGridOutcome::TargetRejected)
            m_nativeGridFeedback = tr("目标应用未接收本次拖拽内容。");
        else if (result == NativeGridOutcome::CloseAcknowledged && m_userCancelledGrid)
            m_nativeGridFeedback = tr("已取消本次窗口选择。");
        else if (result != NativeGridOutcome::TargetAccepted)
            m_nativeGridFeedback = tr("未确认投递结果，请到目标应用查看。");
#endif
    }
    m_userCancelledGrid = false;
    emit nativeGridActiveChanged();
}
bool PlatformBridge::showPortal(QWindow *window) {
    if (!window) return false;
    if (m_window != window) {
        releasePortal();
        m_window = window;
        m_overlay = createOverlayWindow(*window);
#ifdef Q_OS_LINUX
        m_nativeGridObservation = observeNativeWindowGrid(*m_overlay, this, [this](bool active) {
            setNativeGridActive(active);
        });
#endif
    }
    const QPoint point = QCursor::pos();
    auto *screen = QGuiApplication::screenAt(point);
    if (!screen) screen = window->screen();
    if (!screen) return false;
    const auto bounds = screen->availableGeometry();
    const auto size = window->size().boundedTo(bounds.size());
    const auto x = qBound(bounds.left(), point.x()+16, bounds.right()-size.width()+1);
    const auto y = qBound(bounds.top(), point.y()+16, bounds.bottom()-size.height()+1);
    return report(m_overlay->show(QRect(QPoint(x,y), size)));
}
void PlatformBridge::hidePortal(bool userCancelledGrid) {
    if (userCancelledGrid && m_nativeGridActive)
        m_userCancelledGrid = true;
    const QPointer<PlatformBridge> alive(this);
    cancelWindowGrid();
    if (alive && m_overlay) m_overlay->hide();
}
void PlatformBridge::releasePortal() {
    const QPointer<PlatformBridge> alive(this);
    cancelWindowGrid();
    if (!alive) return;
    disconnect(m_nativeGridObservation);
    m_window = nullptr;
    m_overlay.reset();
    if (alive) setNativeGridActive(false);
}
bool PlatformBridge::openExternal(const QUrl &url) { return desktopServices().openExternal(url); }
void PlatformBridge::copyText(const QString &text) { desktopServices().copyText(text); }
