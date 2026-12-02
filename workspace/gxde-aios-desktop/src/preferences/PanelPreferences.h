#pragma once

#include "PreferenceOutcome.h"
#include <QObject>

// Typed access to the existing panel Settings. Only Main's panelPreferences writes it.
class PanelPreferences final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool hideOnFullscreen READ hideOnFullscreen WRITE setHideOnFullscreen NOTIFY hideOnFullscreenChanged)
public:
    explicit PanelPreferences(QObject *parent = nullptr);
    bool hideOnFullscreen() const { return m_hide; }
    void setHideOnFullscreen(bool enabled);
    PreferenceOutcome previewHideOnFullscreen(bool proposed) const;
    PreferenceOutcome importHideOnFullscreen(bool proposed);
signals:
    void hideOnFullscreenChanged();
    void saveRequested(bool enabled);
    void manualSaveFailed();
private:
    PreferenceOutcome store(bool enabled, bool onlyIfAbsent);
    void publish(bool enabled);
    bool m_hide = false;
};
