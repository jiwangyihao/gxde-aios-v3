#include "PortalPopupGate.h"
#include "preferences/PreferenceTargetFile.h"
#include <QDir>
#include <QSettings>
#include <utility>

namespace {
const auto portalEnabledKey = QStringLiteral("portal/enabled");
}

PortalPopupGate::PortalPopupGate(QObject *parent) : QObject(parent) {
    m_delay.setSingleShot(true);
    m_delay.setTimerType(Qt::PreciseTimer); // Never fire early, even on a coarse desktop animation clock.
    m_delay.setInterval(80);
    connect(&m_delay, &QTimer::timeout, this, &PortalPopupGate::popupDue);
    refreshEnabled();
}

void PortalPopupGate::publish(bool enabled) {
    if (!enabled) cancelPending();
    if (enabled == m_enabled) return;
    m_enabled = enabled;
    emit enabledChanged();
}

void PortalPopupGate::refreshEnabled() {
    QSettings settings;
    std::optional<bool> stored;
    // Only a missing key is enabled by default. A broken or unreadable file cannot authorize an overlay.
    publish(readBooleanPreference(settings, portalEnabledKey, stored) && stored.value_or(true));
}

bool PortalPopupGate::setEnabled(bool enabled) {
    QSettings settings;
    std::optional<bool> stored;
    if (!readBooleanPreference(settings, portalEnabledKey, stored)) return false;
    if (stored.value_or(true) != enabled) {
        if (!settings.isWritable() || (QDir::isAbsolutePath(settings.fileName())
            && !preferenceTargetAllowsWrite(QFileInfo(settings.fileName())))) return false;
        settings.setValue(portalEnabledKey, enabled);
        if (!readBooleanPreference(settings, portalEnabledKey, stored) || !stored || *stored != enabled) return false;
    }
    publish(enabled);
    return true;
}

void PortalPopupGate::beginDrag(bool emptyAndHidden) {
    if (m_gesture != Gesture::Idle) return;
    refreshEnabled();
    m_gesture = m_enabled ? Gesture::Enabled : Gesture::Disabled;
    if (m_enabled && emptyAndHidden) m_delay.start();
}

bool PortalPopupGate::endDrag() {
    cancelPending();
    return std::exchange(m_gesture, Gesture::Idle) == Gesture::Enabled;
}
