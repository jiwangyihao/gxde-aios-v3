#include "PreferenceMigration.h"
#include "PanelPreferences.h"
#include "desk/DeskStore.h"
#include "platform/DesktopServices.h"
#include <QDir>
#include <QFile>
#include <QFileInfo>

PreferenceMigration::PreferenceMigration(PanelPreferences &panel, DeskStore &desk, QObject *parent)
    : QObject(parent), m_panel(panel), m_desk(desk) {}

QString PreferenceMigration::reason(PreferenceOutcome outcome) {
    switch (outcome) {
    case PreferenceOutcome::Eligible: return tr("可迁移");
    case PreferenceOutcome::Kept: return tr("目标已有相同设置，已保留");
    case PreferenceOutcome::Conflict: return tr("目标已有不同设置，已保留");
    case PreferenceOutcome::Unavailable: return tr("目标不可用");
    case PreferenceOutcome::Applied: return tr("已迁移");
    case PreferenceOutcome::WriteFailed: return tr("写入失败");
    }
    Q_UNREACHABLE();
}

void PreferenceMigration::choose(QWindow *window) {
    if (!window || m_phase != Phase::Idle) return;
    m_phase = Phase::Choosing;
    emit changed();
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::ImportPreferences, {}, this,
        [this](const QList<QUrl> &files) {
            if (files.isEmpty()) { m_phase = Phase::Idle; emit changed(); return; }
            LegacyIni::Selection selection;
            if (files.size() == 1 && files.first().isLocalFile() && files.first().host().isEmpty()) {
                const auto path = QDir::fromNativeSeparators(files.first().toLocalFile());
                const QFileInfo info(path);
                if (info.isAbsolute() && !path.startsWith(QStringLiteral("//")) && !info.isSymLink() && info.isFile()) {
                    QFile file(path);
                    if (file.open(QIODevice::ReadOnly) && !file.isSequential()) selection = LegacyIni::read(file);
                }
            }
            makePreview(selection);
        });
}

void PreferenceMigration::makePreview(const LegacyIni::Selection &input) {
    using Value = LegacyIni::Value;
    const auto row = [this, &input](Value value, bool isPanel) -> Row {
        if (!input.valid) return {tr("未读取")};
        switch (value) {
        case Value::Missing: return {tr("旧档缺少此项")};
        case Value::Invalid: return {tr("旧值无效")};
        case Value::Duplicate: return {tr("旧键重复")};
        case Value::True: case Value::False: {
            const bool proposed = value == Value::True;
            const auto state = isPanel ? m_panel.previewHideOnFullscreen(proposed) : m_desk.previewTodoOnTop(proposed);
            return {reason(state), state == PreferenceOutcome::Eligible, proposed};
        }
        }
        Q_UNREACHABLE();
    };
    m_phase = Phase::Preview;
    m_capacity = input.valid && input.capacity;
    m_panelRow = row(input.panel, true);
    m_todoRow = row(input.todo, false);
    m_summary = input.valid ? tr("仅预览，尚未更改设置。请勾选要迁移的偏好。") : tr("文件结构无法可靠识别，未应用。");
    emit changed();
    emit previewReady();
}

void PreferenceMigration::apply(bool panel, bool todo) {
    if (m_phase != Phase::Preview || (!(panel && m_panelRow.eligible) && !(todo && m_todoRow.eligible))) return;
    m_phase = Phase::Result; // A single confirmation consumes this preview.
    int applied = 0;
    const auto applyRow = [&applied](Row &row, bool selected, auto commit) {
        if (!row.eligible) return;
        if (selected) {
            const auto result = commit(row.proposed);
            row.reason = reason(result);
            if (result == PreferenceOutcome::Applied) ++applied;
        } else row.reason = tr("未选择");
        row.eligible = false;
        row.proposed = false;
    };
    applyRow(m_panelRow, panel, [this](bool value) { return m_panel.importHideOnFullscreen(value); });
    applyRow(m_todoRow, todo, [this](bool value) { return m_desk.importTodoOnTop(value); });
    m_summary = tr("已迁移 %1 项；其余项目未更改。").arg(applied);
    emit changed();
}

void PreferenceMigration::dismiss() {
    if (m_phase != Phase::Preview && m_phase != Phase::Result) return;
    m_phase = Phase::Idle;
    m_panelRow = {}; m_todoRow = {};
    m_capacity = false;
    m_summary.clear();
    emit changed();
}
