#pragma once

#include <QPointer>
#include <QRect>
#include <QTimer>
#include <QWindow>

class QScreen;

// Local window placement. The presenter owns visibility and the native overlay lifetime.
class PortalPlacement : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool positionSupported READ positionSupported CONSTANT)
public:
    explicit PortalPlacement(QObject *parent = nullptr);
    bool positionSupported() const;
    Q_INVOKABLE bool pointerInsideManualWindow() const;
    Q_INVOKABLE QRect workAreaFor(QWindow *window) const;
    Q_INVOKABLE void fitAutomatic(QWindow *window, const QRect &opening, int contentHeight) const;
    // After manual flags/size have been restored, before show().
    Q_INVOKABLE void beginManual(QWindow *window, bool fitToContent);
    Q_INVOKABLE void activateManual(QWindow *window);
    Q_INVOKABLE void fitManualContent(int height, bool stagingOnly = false);
    // Keep the manual window binding during a policy hide, not a drag presentation.
    Q_INVOKABLE bool suspendManualForFullscreen();
    Q_INVOKABLE bool manualSuspendedForFullscreen() const { return m_fullscreenSuspended; }
    Q_INVOKABLE bool resumeManualAfterFullscreen();
    // Before hide() or reconfiguring the window as an automatic overlay.
    Q_INVOKABLE void endManual();

signals:
    void manualSizeAccepted(const QSize &logicalSize);

protected:
    bool eventFilter(QObject *object, QEvent *event) override;

private:
    void watchScreen(QScreen *screen);
    void scheduleFit();
    void fit(bool fromCurrentOrigin = false, bool keepBottomRight = false);
    void requestGeometry(const QPoint &position, const QSize &size, bool move);
    void settle();
    void remember(bool closing = false);
    bool normal() const;

    QPointer<QWindow> m_window;
    QPointer<QScreen> m_screen;
    QTimer m_settle;
    QSize m_normalMinimumSize; // Restore the presenter's resize hints when leaving manual mode.
    QSize m_size;
    qreal m_sizeDpr = 1; // Density at which native resizes can update the logical size.
    QSize m_contentFitSize; // Last bounded client size; invalid once the user owns sizing.
    QSize m_listOnlySize; // Temporary; never a saved user size.
    QPoint m_offset;
    QRect m_requested;
    QRect m_presented; // Last fitted or accepted client geometry, not the user's preference.
    QRect m_suspendedFrame; // X11 passive remap only; never a manual placement preference.
    bool m_nativeScreenMove = false;
    bool m_hasOffset = false;
    bool m_requestedPosition = false;
    bool m_postExpose = false;
    bool m_fitPending = false;
    bool m_fullscreenSuspended = false;
};
