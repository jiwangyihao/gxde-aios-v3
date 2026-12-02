#pragma once

#include <QObject>
#include <QTimer>

// Admission only. The window owns visibility, content and focus; the platform owns drag observation.
class PortalPopupGate : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool enabled READ enabled NOTIFY enabledChanged)
public:
    explicit PortalPopupGate(QObject *parent = nullptr);
    bool enabled() const { return m_enabled; }
    Q_INVOKABLE bool setEnabled(bool enabled);
    Q_INVOKABLE void beginDrag(bool emptyAndHidden);
    Q_INVOKABLE bool endDrag();
    Q_INVOKABLE void cancelPending() { m_delay.stop(); }
signals:
    void enabledChanged();
    void popupDue();
private:
    void refreshEnabled();
    void publish(bool enabled);
    enum class Gesture { Idle, Enabled, Disabled };
    Gesture m_gesture = Gesture::Idle;
    QTimer m_delay;
    bool m_enabled = true;
};
