#pragma once

#include <QObject>
#include <QPointer>
#include <QVariantList>
#include <gxde_platform/portal.h>
#include <gxde_platform/theme.h>
#include <gxde_portal/daemon_services.h>

class PlatformBridge final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool available READ available NOTIFY changed)
    Q_PROPERTY(bool applicationActivationOnly READ applicationActivationOnly NOTIFY changed)
    Q_PROPERTY(bool manualPortalAboveUnconfirmed READ manualPortalAboveUnconfirmed NOTIFY manualPortalAboveChanged)
    Q_PROPERTY(QString status READ status NOTIFY changed)
    Q_PROPERTY(QString settingsStatus READ settingsStatus NOTIFY changed)
    Q_PROPERTY(QVariantMap daemonServiceStates READ daemonServiceStates NOTIFY daemonServiceStatesChanged)
    Q_PROPERTY(QVariantList windows READ windows NOTIFY windowsChanged)
    Q_PROPERTY(bool gridRequiresDrag READ gridRequiresDrag CONSTANT)
    Q_PROPERTY(bool nativeGridActive READ nativeGridActive NOTIFY nativeGridActiveChanged)
    Q_PROPERTY(QString nativeGridFeedback READ nativeGridFeedback NOTIFY nativeGridActiveChanged)
    Q_PROPERTY(bool gridActive READ gridActive NOTIFY gridChanged)
    Q_PROPERTY(bool gridBusy READ gridBusy NOTIFY gridChanged)
    Q_PROPERTY(QString gridStatus READ gridStatus NOTIFY gridChanged)
    Q_PROPERTY(bool fullscreen READ fullscreen NOTIFY fullscreenChanged)
    Q_PROPERTY(bool dark READ dark NOTIFY themeChanged)
    Q_PROPERTY(QColor accent READ accent NOTIFY themeChanged)
    Q_PROPERTY(bool chatBackdropActive READ chatBackdropActive NOTIFY chatBackdropChanged)
    Q_PROPERTY(bool chatSurfaceReady READ chatSurfaceReady NOTIFY chatSurfaceReadyChanged)
    Q_PROPERTY(QString chatBackdropStatus READ chatBackdropStatus NOTIFY chatBackdropChanged)
    Q_PROPERTY(QString chatDecorationStatus READ chatDecorationStatus NOTIFY chatDecorationStatusChanged)
    Q_PROPERTY(QRect chatWorkArea READ chatWorkArea NOTIFY chatWorkAreaChanged)
public:
    explicit PlatformBridge(QObject *parent = nullptr);
    ~PlatformBridge() override;
    bool available() const { return m_available; }
    bool applicationActivationOnly() const { return m_applicationActivationOnly; }
    QString status() const { return m_windowErrorCode == gxde::platform::Code::Ok ? m_status : m_windowError; }
    QString settingsStatus() const;
    QVariantMap daemonServiceStates() const { return m_daemonServices.states(); }
    Q_INVOKABLE void refreshDaemonServiceStates() { m_daemonServices.refresh(); }
    QVariantList windows() const { return m_windows; }
    bool fullscreen() const { return m_fullscreen; }
    bool gridRequiresDrag() const;
    bool nativeGridActive() const { return m_nativeGridActive; }
    QString nativeGridFeedback() const { return m_nativeGridFeedback; }
    bool gridActive() const { return m_gridActive; }
    bool gridBusy() const { return m_gridBusy; }
    QString gridStatus() const { return m_gridStatus; }
    bool dark() const { return m_theme->snapshot().dark; }
    QColor accent() const { return m_theme->snapshot().accent; }
    bool chatBackdropActive() const;
    bool chatSurfaceReady() const { return m_chatSurfaceReady; }
    QString chatBackdropStatus() const;
    Q_INVOKABLE void configureChatBackdrop(QWindow *window, bool wanted);
    // C++ binds the loaded application root; QML chooses a scheme, never an arbitrary window.
    void bindChatMainWindow(QWindow &window);
    QRect chatWorkArea() const;
    Q_INVOKABLE void setChatDecorationScheme(Qt::ColorScheme scheme);
    QString chatDecorationStatus() const { return m_decorationStatus; }
    void startDaemonWindowCheck();
    Q_INVOKABLE void refreshWindows();
    Q_INVOKABLE void requestWindowAccessibility();
    Q_INVOKABLE bool openWindowAccessibilitySettings();
    Q_INVOKABLE bool beginWindowGrid(QWindow *portal);
    Q_INVOKABLE bool selectGridWindow(const QString &sessionKey, const QString &id);
    Q_INVOKABLE bool cancelWindowGrid();
    Q_INVOKABLE bool dragPopupStillActive() const;
    bool manualPortalAboveUnconfirmed() const;
    Q_INVOKABLE bool showPortal(QWindow *window);
    Q_INVOKABLE void hidePortal(bool userCancelledGrid = false);
    Q_INVOKABLE void releasePortal();
    Q_INVOKABLE bool openExternal(const QUrl &url);
    Q_INVOKABLE void copyText(const QString &text);
signals:
    void changed();
    void manualPortalAboveChanged();
    void daemonServiceStatesChanged();
    void windowsChanged();
    void gridChanged();
    void nativeGridActiveChanged();
    void themeChanged();
    void chatBackdropChanged();
    void chatSurfaceReadyChanged();
    void chatDecorationStatusChanged();
    void chatWorkAreaChanged();
    void dragEntered();
    void dragEnded();
    void portalDismissed();
    void fullscreenChanged(bool fullscreen);
private:
    bool eventFilter(QObject *object, QEvent *event) override;
    void applyChatDecoration();
    struct WindowNavigation;
    struct ChatBackdrop;
    enum class GridOperation { Begin, Select, Cancel };
    bool transitionGrid(GridOperation operation, QString id = {});
    void detachGridWindow();
    void setGridStatus(const QString &status);
    void setNativeGridActive(bool active);
    void setWindows(QVariantList rows);
    bool report(const gxde::platform::Status &result);
    gxde::platform::DaemonServices m_daemonServices;
    std::unique_ptr<gxde::platform::IDragWatcher> m_drag;
    std::shared_ptr<WindowNavigation> m_navigation;
    std::unique_ptr<gxde::platform::PlatformTheme> m_theme;
    std::unique_ptr<ChatBackdrop> m_chatBackdrop;
    QPointer<QWindow> m_chatWindow;
    QMetaObject::Connection m_workAreaConnection;
    std::unique_ptr<gxde::platform::WindowEffects> m_decorationEffects;
    gxde::platform::DecorationScheme m_decorationScheme = gxde::platform::DecorationScheme::FollowSystem;
    QString m_decorationStatus;
    bool m_chatSurfaceReady = false;
    std::unique_ptr<gxde::platform::IOverlayWindow> m_overlay;
    QMetaObject::Connection m_nativeGridObservation;
    bool m_nativeGridActive = false;
    bool m_userCancelledGrid = false;
    QString m_nativeGridFeedback;
    QPointer<QWindow> m_window;
    QVariantList m_windows;
    QString m_status;
    QString m_windowError;
    gxde::platform::Code m_windowErrorCode = gxde::platform::Code::Ok;
    enum class StatusSource { Drag, Overlay };
    StatusSource m_statusSource = StatusSource::Drag;
    gxde::platform::Code m_statusCode = gxde::platform::Code::Ok;
    QString m_gridKey, m_gridStatus;
    QPointer<QWindow> m_gridWindow;
    QMetaObject::Connection m_gridVisibility, m_gridDestruction;
    bool m_gridActive = false, m_gridBusy = false, m_cancelGridRequested = false;
    bool m_available = false;
    bool m_applicationActivationOnly = false;
#ifdef GXDE_DESKTOP_NOTIFICATIONS
    bool m_noticeOnUnsupportedNavigation = false;
#endif
    bool m_fullscreen = false;
};
