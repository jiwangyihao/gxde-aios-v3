#include "PanelPreferences.h"
#include "PreferenceTargetFile.h"
#include <QDir>
#include <QFileInfo>
#include <QSettings>
#include <optional>

namespace {
const auto panelKey = QStringLiteral("panel/hideOnFullscreen");


PreferenceOutcome disposition(const std::optional<bool> &stored, bool proposed) {
    if (!stored.has_value()) return PreferenceOutcome::Eligible;
    return *stored == proposed ? PreferenceOutcome::Kept : PreferenceOutcome::Conflict;
}
}

PanelPreferences::PanelPreferences(QObject *parent) : QObject(parent) {
    QSettings settings;
    std::optional<bool> stored;
    if (readBooleanPreference(settings, panelKey, stored)) m_hide = stored.value_or(false);
}

PreferenceOutcome PanelPreferences::previewHideOnFullscreen(bool proposed) const {
    QSettings settings;
    std::optional<bool> stored;
    if (!readBooleanPreference(settings, panelKey, stored)) return PreferenceOutcome::Unavailable;
    if (!stored && QDir::isAbsolutePath(settings.fileName()) && !preferenceTargetAllowsWrite(QFileInfo(settings.fileName())))
        return PreferenceOutcome::Unavailable;
    return disposition(stored, proposed);
}

void PanelPreferences::publish(bool enabled) {
    if (m_hide == enabled) return;
    m_hide = enabled;
    emit hideOnFullscreenChanged();
}

PreferenceOutcome PanelPreferences::store(bool enabled, bool onlyIfAbsent) {
    QSettings settings;
    std::optional<bool> stored;
    if (!readBooleanPreference(settings, panelKey, stored)) return PreferenceOutcome::Unavailable;
    const auto state = disposition(stored, enabled);
    if (stored && (onlyIfAbsent || state == PreferenceOutcome::Kept)) {
        publish(*stored);
        return state;
    }
    if ((QDir::isAbsolutePath(settings.fileName()) && !preferenceTargetAllowsWrite(QFileInfo(settings.fileName())))
        || !settings.isWritable()) return PreferenceOutcome::WriteFailed;
    // Same GUI thread: the existing QtCore.Settings owner writes and syncs before returning.
    emit saveRequested(enabled);
    if (!readBooleanPreference(settings, panelKey, stored) || !stored || *stored != enabled) return PreferenceOutcome::WriteFailed;
    publish(enabled);
    return PreferenceOutcome::Applied;
}

PreferenceOutcome PanelPreferences::importHideOnFullscreen(bool proposed) {
    return store(proposed, true);
}

void PanelPreferences::setHideOnFullscreen(bool enabled) {
    const auto result = store(enabled, false);
    if (result == PreferenceOutcome::WriteFailed || result == PreferenceOutcome::Unavailable) {
        emit hideOnFullscreenChanged(); // Reset a toggled control to the last confirmed state.
        emit manualSaveFailed();
    }
}
