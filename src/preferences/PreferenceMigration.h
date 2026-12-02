#pragma once

#include "LegacyIni.h"
#include "PreferenceOutcome.h"
#include <QObject>
#include <QString>
#include <QWindow>

class DeskStore;
class PanelPreferences;

// Holds only the two classified booleans for the lifetime of the visible preview.
// No generic path, settings key, raw INI, network or plugin API is exposed to QML.
class PreferenceMigration final : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool choosing READ choosing NOTIFY changed)
    Q_PROPERTY(bool finished READ finished NOTIFY changed)
    Q_PROPERTY(bool panelEligible READ panelEligible NOTIFY changed)
    Q_PROPERTY(bool todoEligible READ todoEligible NOTIFY changed)
    Q_PROPERTY(bool capacityNotice READ capacityNotice NOTIFY changed)
    Q_PROPERTY(QString panelReason READ panelReason NOTIFY changed)
    Q_PROPERTY(QString todoReason READ todoReason NOTIFY changed)
    Q_PROPERTY(QString summary READ summary NOTIFY changed)
public:
    PreferenceMigration(PanelPreferences &panel, DeskStore &desk, QObject *parent = nullptr);
    bool choosing() const { return m_phase == Phase::Choosing; }
    bool finished() const { return m_phase == Phase::Result; }
    bool panelEligible() const { return m_phase == Phase::Preview && m_panelRow.eligible; }
    bool todoEligible() const { return m_phase == Phase::Preview && m_todoRow.eligible; }
    bool capacityNotice() const { return m_capacity; }
    QString panelReason() const { return m_panelRow.reason; }
    QString todoReason() const { return m_todoRow.reason; }
    QString summary() const { return m_summary; }
    Q_INVOKABLE void choose(QWindow *window);
    Q_INVOKABLE void apply(bool panel, bool todo);
    Q_INVOKABLE void dismiss();
signals:
    void changed();
    void previewReady();
private:
    enum class Phase { Idle, Choosing, Preview, Result };
    struct Row { QString reason; bool eligible = false; bool proposed = false; };
    void makePreview(const LegacyIni::Selection &input);
    static QString reason(PreferenceOutcome outcome);
    PanelPreferences &m_panel;
    DeskStore &m_desk;
    Phase m_phase = Phase::Idle;
    Row m_panelRow, m_todoRow;
    QString m_summary;
    bool m_capacity = false;
};
