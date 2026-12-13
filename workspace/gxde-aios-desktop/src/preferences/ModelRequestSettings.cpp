#include "ModelRequestSettings.h"
#include "AccountLabel.h"
#include "net/DshTransport.h"

#include <QHash>
#include <QJsonArray>
#include <algorithm>
#include <cmath>
#include <utility>

namespace {
constexpr qint64 MaxSafeInteger = 9007199254740991LL;

bool integer(const QJsonValue &value, qint64 minimum, qint64 &result) {
    if (!value.isDouble()) return false;
    const double number = value.toDouble();
    if (!std::isfinite(number) || number < minimum || number > MaxSafeInteger || std::floor(number) != number) return false;
    result = qint64(number);
    return true;
}

bool decimal(const QString &text, qint64 &result) {
    if (text.isEmpty()) return false;
    qint64 number = 0;
    for (const QChar c : text) {
        const int digit = c.unicode() - ushort('0');
        if (digit < 0 || digit > 9 || number > (MaxSafeInteger - digit) / 10) return false;
        number = number * 10 + digit;
    }
    result = number;
    return number > 0;
}

QJsonValue at(QJsonValue value, const QStringList &path) {
    for (const auto &key : path) {
        if (value.isObject()) value = value.toObject().value(key);
        else if (value.isArray()) {
            bool ok = false;
            const int index = key.toInt(&ok);
            const auto rows = value.toArray();
            if (!ok || index < 0 || index >= rows.size()) return QJsonValue::Undefined;
            value = rows.at(index);
        } else return QJsonValue::Undefined;
    }
    return value;
}

QString storedLimit(const QJsonObject &row, const char *field, bool &valid) {
    if (!row.contains(QLatin1String(field))) return {};
    qint64 value;
    if (!integer(row.value(QLatin1String(field)), 1, value)) { valid = false; return {}; }
    return QString::number(value);
}

// Only the pinned pi-ai form's per-model contract is supported. A compatible
// schema is not authorization: the settings service still owns every write.
bool piAiForm(const QJsonValue &value, const QStringList &path, const QString &provider) {
    if (path != QStringList{QStringLiteral("providers"), provider}) return false;
    const auto envelope = value.toObject(), refs = envelope.value("refs").toObject();
    const auto node = [&refs](const QJsonValue &ref) {
        qint64 id;
        return integer(ref, 0, id) ? refs.value(QString::number(id)).toObject() : QJsonObject{};
    };
    const auto field = [&node](const QJsonObject &object, const char *key) {
        return node(object.value("dict").toObject().value(QLatin1String(key)));
    };
    const auto positive = [](const QJsonObject &schema) {
        const auto meta = schema.value("meta").toObject();
        return schema.value("type") == "number" && meta.value("min") == 1 && meta.value("step") == 1
            && meta.value("role") != "secret";
    };
    const auto root = node(envelope.value("uid")), providers = field(root, "providers");
    const auto profile = node(providers.value("inner"));
    const auto models = field(profile, "models"), overrides = field(profile, "modelOverrides");
    const auto row = node(models.value("inner")), keyed = node(overrides.value("inner"));
    const auto id = field(row, "id"), credential = field(profile, "apiKeyEnv");
    return root.value("type") == "object" && providers.value("type") == "dict" && profile.value("type") == "object"
        && models.value("type") == "array" && overrides.value("type") == "dict"
        && row.value("type") == "object" && keyed.value("type") == "object"
        && id.value("type") == "string" && id.value("meta").toObject().value("required") == true
        && !keyed.value("dict").toObject().contains("id")
        && positive(field(row, "maxTokens")) && positive(field(keyed, "maxTokens"))
        && positive(field(row, "contextWindow")) && positive(field(keyed, "contextWindow"))
        && positive(field(profile, "defaultMaxTokens")) && positive(field(profile, "defaultContextWindow"))
        && credential.value("type") == "string" && credential.value("meta").toObject().value("role") == "credential-ref"
        && field(profile, "api").value("type") == "union" && field(profile, "compat").value("type") == "object"
        && field(row, "reasoningEfforts").value("type") == "union";
}
}

ModelRequestSettings::ModelRequestSettings(DshTransport *transport, QObject *parent)
    : QObject(parent), m_transport(transport), m_status(tr("请打开模型请求设置")) {
    if (!transport) return;
    connect(transport, &DshTransport::connectionRequested, this, &ModelRequestSettings::resetHost);
    connect(transport, &DshTransport::hostReset, this, &ModelRequestSettings::resetHost);
    connect(transport, &QObject::destroyed, this, &ModelRequestSettings::resetHost);
    connect(transport, &DshTransport::authReady, this, [this] { if (m_open) open(); });
}

bool ModelRequestSettings::current(quint64 generation) const {
    return m_open && generation == m_generation && m_transport && m_transport->authenticated();
}

void ModelRequestSettings::clear() {
    m_rows.clear();
    m_targets.clear();
    m_selected = -1;
    m_cap.clear();
    m_contextWindow.clear();
    m_hasContextOverride = false;
    m_contextWritable = false;
    m_writable = false;
    m_loadingTargets = false;
    m_busy = false;
}

void ModelRequestSettings::resetHost() {
    ++m_generation;
    clear();
    m_provider.clear();
    m_model.clear();
    m_status = tr("DSH 连接已改变或断开，请连接后重新读取模型设置");
    emit changed();
    emit loaded();
}

void ModelRequestSettings::close() {
    ++m_generation;
    m_open = false;
    clear();
    m_status = tr("模型请求设置已关闭");
    emit changed();
    emit loaded();
}

void ModelRequestSettings::removeProviders(DshTransport *source, const QStringList &ids) {
    if (!m_open || source != m_transport) return;
    if (ids.contains(m_provider) || m_loadingTargets) {
        // Keep the provider/model identity, never the old rows or write authority.
        // open() supersedes pending replies; adopt() cannot select a namesake.
        clear();
        open();
        return;
    }

    // Removing another account must not reload the current editor's draft or
    // replace the revision against which the user started editing.
    const auto count = m_rows.size();
    for (qsizetype i = count; i-- > 0;) {
        if (!ids.contains(m_rows.at(i).provider)) continue;
        m_rows.removeAt(i);
        m_targets.removeAt(i);
        if (m_selected > i) --m_selected;
    }
    if (count != m_rows.size()) emit changed();
}

void ModelRequestSettings::open() {
    loadTargets(false);
}

void ModelRequestSettings::loadTargets(bool explicitChoice) {
    m_open = true;
    const auto generation = ++m_generation;
    m_writable = false;
    m_contextWritable = false;
    if (!m_transport || !m_transport->authenticated()) {
        clear();
        m_status = tr("尚未连接 DSH，无法读取模型请求设置");
        emit changed();
        emit loaded();
        return;
    }
    m_loadingTargets = true;
    m_busy = true;
    m_status = tr("正在读取宿主模型请求设置…");
    emit changed();
    readSnapshot(generation, [this, generation, explicitChoice](Snapshot snapshot, QString error) {
        m_loadingTargets = false;
        const bool confirmChoice = explicitChoice && error.isEmpty() && !snapshot.catalogUnavailable;
        if (!error.isEmpty()) { clear(); m_status = std::move(error); }
        else adopt(std::move(snapshot));
        emit changed();
        if (current(generation)) emit loaded();
        if (confirmChoice && current(generation) && m_writable && m_contextWritable)
            emit selectionConfirmed(m_transport, m_provider, m_model);
    });
}

void ModelRequestSettings::select(int index) {
    if (!m_open || index < 0 || index >= m_rows.size()) return;
    const auto &target = m_rows.at(index);
    if (target.provider == m_provider && target.model == m_model) return;
    m_provider = target.provider;
    m_model = target.model;
    m_selected = index;
    m_cap.clear();
    m_contextWindow.clear();
    m_hasContextOverride = false;
    loadTargets(true); // A different target always gets its own fresh namespace revision.
}

QJsonValue ModelRequestSettings::modelRow(const Target &target, const QJsonValue &layer, bool &valid) {
    const auto profileValue = at(layer, target.profilePath);
    if (profileValue.isUndefined()) return QJsonValue::Undefined;
    const auto profile = profileValue.toObject();
    const auto models = profile.value("models"), overrides = profile.value("modelOverrides");
    if (!profileValue.isObject() || (!models.isUndefined() && !models.isArray())
        || (!overrides.isUndefined() && !overrides.isObject())
        || (target.keyed ? !models.toArray().isEmpty() : !overrides.toObject().isEmpty())) valid = false;
    const auto row = at(layer, target.rowPath);
    if (!row.isUndefined() && (!row.isObject()
        || (target.keyed ? row.toObject().contains("id") : row.toObject().value("id") != target.model))) valid = false;
    return row;
}

bool ModelRequestSettings::sameContextSiblings(const QJsonObject &before, const QJsonObject &after) {
    const auto field = QLatin1String("contextWindow");
    if (before.size() - before.contains(field) != after.size() - after.contains(field)) return false;
    for (auto it = before.constBegin(); it != before.constEnd(); ++it)
        if (it.key() != field && it.value() != after.value(it.key())) return false;
    return true;
}

void ModelRequestSettings::readContext(Target &target, const QJsonObject &section) {
    bool valid = section.value("base").isObject() && section.value("user").isObject();
    target.contextRow = modelRow(target, section.value("value"), valid).toObject();
    target.contextWindow = storedLimit(target.contextRow, "contextWindow", valid);
    target.userWindow = storedLimit(modelRow(target, section.value("user"), valid).toObject(), "contextWindow", valid);
    target.baseWindow = storedLimit(modelRow(target, section.value("base"), valid).toObject(), "contextWindow", valid);
    // A canonical full-profile patch can retain a restored base field. It is
    // not a distinct override, and unsetting it again would be a no-op.
    if (target.contextWindow != (target.userWindow.isEmpty() ? target.baseWindow : target.userWindow)) valid = false;
    target.contextValid = valid;
    target.hasContextOverride = valid && !target.userWindow.isEmpty() && target.userWindow != target.baseWindow;
}

void ModelRequestSettings::readSnapshot(quint64 generation, std::function<void(Snapshot, QString)> done) {
    if (!current(generation)) return;
    m_transport->rpc("llm/listConfigurableProviders", {}, this,
        [this, generation, done = std::move(done)](QJsonValue value, QString error) {
        if (!current(generation)) return;
        if (!error.isEmpty() || !value.isArray()) { done({}, tr("无法读取宿主的可配置模型提供方，请重新读取模型设置")); return; }
        m_transport->rpc("settings/describe", {}, this,
            [this, generation, directory = value.toArray(), done = std::move(done)](QJsonValue value, QString error) {
            if (!current(generation)) return;
            const auto description = value.toObject();
            if (!error.isEmpty() || !description.value("writable").isBool() || !description.value("namespaces").isArray()) {
                done({}, tr("宿主模型设置不可用，无法读取配置及版本；请重新读取模型设置")); return;
            }
            QHash<QString, QJsonObject> sections;
            for (const auto &item : description.value("namespaces").toArray()) {
                const auto section = item.toObject();
                sections.insert(section.value("ns").toString(), section);
            }
            Snapshot snapshot;
            snapshot.writable = description.value("writable").toBool();
            QList<QPair<Target, QJsonObject>> shipped;
            for (const auto &item : directory) {
                const auto owner = item.toObject();
                Target target;
                target.provider = owner.value("provider").toString();
                target.ns = owner.value("settingsNs").toString();
                if (target.provider.isEmpty() || target.ns.isEmpty() || !owner.value("declared").isBool()
                    || !owner.value("settingsPath").isArray() || owner.contains("error")) continue;
                for (const auto &part : owner.value("settingsPath").toArray()) target.profilePath.append(part.toString());
                const auto section = sections.value(target.ns);
                if (section.value("applies") != "live" || !integer(section.value("revision"), 0, target.revision)
                    || !piAiForm(section.value("schema"), target.profilePath, target.provider)) continue;
                const auto profileValue = at(section.value("value"), target.profilePath);
                if (!profileValue.isObject()) continue; // Do not activate dormant shipped providers.
                const auto profile = profileValue.toObject();
                if ((profile.contains("models") && !profile.value("models").isArray())
                    || (profile.contains("modelOverrides") && !profile.value("modelOverrides").isObject())) continue;
                const auto models = profile.value("models").toArray();
                const auto overrides = profile.value("modelOverrides").toObject();
                if (!models.isEmpty()) {
                    if (AccountLabel::managed(target.provider)) {
                        const auto name = profile.value("displayName").toString().trimmed();
                        if (!name.isEmpty()) snapshot.accountNames.insert(target.provider, name);
                    }
                    target.pricingOrigin = quoteForm(section.value("schema").toObject()) ? quoteOrigin(profile, owner) : QString{};
                    if (!overrides.isEmpty()) continue; // pi-ai rejects mixing these two catalog modes.
                    QHash<QString, int> counts;
                    for (const auto &row : models) ++counts[row.toObject().value("id").toString()];
                    for (qsizetype index = 0; index < models.size(); ++index) {
                        const auto row = models.at(index).toObject();
                        target.model = row.value("id").toString();
                        if (target.model.isEmpty() || counts.value(target.model) != 1) continue;
                        target.valid = true;
                        target.cap = storedLimit(row, "maxTokens", target.valid);
                        target.rowPath = target.profilePath + QStringList{QStringLiteral("models"), QString::number(index)};
                        readContext(target, section);
                        snapshot.rows.append(target);
                    }
                } else if (!owner.value("declared").toBool()) {
                    target.keyed = true;
                    shipped.append({target, section});
                }
            }
            if (shipped.isEmpty()) { done(std::move(snapshot), {}); return; }
            m_transport->rpc("session/modelCatalog", {}, this,
                [this, generation, snapshot = std::move(snapshot), shipped = std::move(shipped), done = std::move(done)]
                (QJsonValue value, QString error) mutable {
                if (!current(generation)) return;
                if (!error.isEmpty() || !value.toObject().value("groups").isArray()) {
                    snapshot.catalogUnavailable = true;
                } else {
                    QHash<QString, QJsonArray> groups;
                    for (const auto &entry : value.toObject().value("groups").toArray()) {
                        const auto group = entry.toObject();
                        groups.insert(group.value("id").toString(), group.value("models").toArray());
                    }
                    for (const auto &candidate : shipped) {
                        const auto models = groups.value(candidate.first.provider);
                        if (models.isEmpty()) snapshot.catalogUnavailable = true;
                        QHash<QString, int> counts;
                        for (const auto &model : models) ++counts[model.toObject().value("id").toString()];
                        for (const auto &model : models) {
                            auto target = candidate.first;
                            target.model = model.toObject().value("id").toString();
                            if (target.model.isEmpty() || counts.value(target.model) != 1) continue;
                            target.rowPath = target.profilePath + QStringList{QStringLiteral("modelOverrides"), target.model};
                            const auto override = at(candidate.second.value("value"), target.rowPath);
                            target.valid = override.isUndefined() || (override.isObject() && !override.toObject().contains("id"));
                            target.cap = storedLimit(override.toObject(), "maxTokens", target.valid);
                            readContext(target, candidate.second);
                            snapshot.rows.append(std::move(target));
                        }
                    }
                }
                done(std::move(snapshot), {});
            });
        });
    });
}

void ModelRequestSettings::adopt(Snapshot snapshot) {
    std::sort(snapshot.rows.begin(), snapshot.rows.end(), [](const Target &a, const Target &b) {
        return a.provider == b.provider ? a.model < b.model : a.provider < b.provider;
    });
    m_rows = std::move(snapshot.rows);
    m_targets.clear();
    m_selected = -1;
    QString accountLabel;
    for (qsizetype index = 0; index < m_rows.size(); ++index) {
        const auto &target = m_rows.at(index);
        if (!index || target.provider != m_rows.at(index - 1).provider) {
            const auto name = snapshot.accountNames.constFind(target.provider);
            accountLabel = name == snapshot.accountNames.cend() ? QString()
                : AccountLabel::name(target.provider, name.value(), snapshot.accountNames);
        }
        const auto &caption = accountLabel.isEmpty() ? target.provider : accountLabel;
        m_targets.append(QVariantMap{{"provider", target.provider}, {"model", target.model},
                                    {"accountLabel", accountLabel}, {"label", caption + QStringLiteral(" / ") + target.model}});
        if (target.provider == m_provider && target.model == m_model) m_selected = int(index);
    }
    // Only the initial load may pick a default; a refresh must not retarget an edit.
    if (m_selected < 0 && m_provider.isEmpty() && m_model.isEmpty() && !m_rows.isEmpty()) m_selected = 0;
    m_busy = false;
    m_writable = false;
    m_cap.clear();
    m_contextWindow.clear();
    m_hasContextOverride = false;
    m_contextWritable = false;
    if (m_selected < 0) {
        m_status = !m_provider.isEmpty() ? tr("当前模型设置不可写，请重新读取模型设置")
            : snapshot.catalogUnavailable ? tr("宿主的内置模型目录暂不可用，请重新读取模型设置")
            : tr("宿主没有可编辑请求设置的已配置模型");
        return;
    }
    const auto &target = m_rows.at(m_selected);
    m_provider = target.provider;
    m_model = target.model;
    m_cap = target.cap;
    m_contextWindow = target.contextWindow;
    m_hasContextOverride = target.hasContextOverride;
    m_contextWritable = snapshot.writable && target.valid && target.contextValid;
    m_writable = snapshot.writable && target.valid;
    if (!snapshot.writable) m_status = tr("宿主设置为只读，无法保存模型请求设置");
    else if (!target.valid) m_status = tr("宿主保存的模型输出上限无效，无法编辑；请修复宿主配置后重新读取");
    else if (!target.contextValid) m_status = tr("宿主的上下文窗口来源或数值无法确认，无法编辑；请重新读取模型设置");
    else if (snapshot.catalogUnavailable) m_status = tr("已读取可用模型；部分内置模型目录暂不可用");
    else m_status = tr("已读取所选模型的宿主设置");
}

bool ModelRequestSettings::confirm(const Target &target, const QJsonObject &receipt, qint64 cap, qint64 &revision) {
    if (receipt.value("ns") != target.ns || receipt.value("applies") != "live"
        || !integer(receipt.value("revision"), 0, revision) || revision < target.revision
        || (target.cap != QString::number(cap) && revision == target.revision)
        || !piAiForm(receipt.value("schema"), target.profilePath, target.provider)) return false;
    const auto profile = at(receipt.value("value"), target.profilePath).toObject();
    const auto models = profile.value("models").toArray();
    const auto rowValue = at(receipt.value("value"), target.rowPath);
    if (!rowValue.isObject()) return false;
    const auto row = rowValue.toObject();
    if (target.keyed) {
        if (!models.isEmpty() || row.contains("id")) return false;
    } else {
        if (row.value("id") != target.model || !profile.value("modelOverrides").toObject().isEmpty()) return false;
        int matches = 0;
        for (const auto &item : models) if (item.toObject().value("id") == target.model) ++matches;
        if (matches != 1) return false;
    }
    qint64 stored;
    return integer(row.value("maxTokens"), 1, stored) && stored == cap;
}

void ModelRequestSettings::save(const QString &limit) {
    if (!m_open || m_busy) return;
    if (!m_writable || m_selected < 0 || !m_transport || !m_transport->authenticated()) {
        m_status = tr("当前模型设置不可写，请重新读取模型设置");
        emit changed();
        emit saveFinished();
        return;
    }
    qint64 requested;
    if (!decimal(limit, requested)) {
        m_status = tr("最大输出 token 数必须是 1 至 9007199254740991 的完整十进制整数");
        emit changed();
        emit saveFinished();
        return;
    }
    const auto target = m_rows.at(m_selected);
    const auto generation = ++m_generation;
    m_busy = true;
    m_writable = false;
    m_contextWritable = false;
    m_status = tr("正在核对模型与配置版本…");
    emit changed();
    readSnapshot(generation, [this, generation, target, requested](Snapshot snapshot, QString error) {
        const auto fail = [this, generation](QString message) {
            m_busy = false;
            m_writable = false;
            m_contextWritable = false;
            m_status = std::move(message);
            emit changed(); // Preserve the unsaved input; only an explicit reload refreshes it.
            if (current(generation)) emit saveFinished();
        };
        if (!error.isEmpty()) { fail(std::move(error)); return; }
        if (!snapshot.writable) { fail(tr("宿主设置为只读，未保存输出上限")); return; }
        const auto found = std::find_if(snapshot.rows.cbegin(), snapshot.rows.cend(), [&target](const Target &row) {
            return row.provider == target.provider && row.model == target.model;
        });
        if (found == snapshot.rows.cend() || !found->valid || found->ns != target.ns || found->profilePath != target.profilePath
            || found->rowPath != target.rowPath || found->keyed != target.keyed || found->revision != target.revision || found->cap != target.cap) {
            fail(tr("模型目标或宿主配置版本已改变，未保存；请重新读取模型设置后明确重试")); return;
        }
        QJsonArray path;
        for (const auto &part : target.rowPath) path.append(part);
        path.append(QStringLiteral("maxTokens"));
        const QJsonObject op{{"op", "set"}, {"path", path}, {"value", requested}};
        m_transport->rpc("settings/mutate", {{"ns", target.ns}, {"expectedRevision", target.revision}, {"ops", QJsonArray{op}}}, this,
            [this, generation, target, requested](QJsonValue value, QString error) {
            if (!current(generation)) return;
            m_busy = false;
            qint64 revision;
            if (!error.isEmpty()) {
                m_status = error.startsWith(QStringLiteral("settings/conflict"))
                    ? tr("宿主配置版本已改变，未保存；请重新读取模型设置后明确重试")
                    : tr("宿主未确认保存输出上限；请重新读取模型设置检查结果");
            } else if (!confirm(target, value.toObject(), requested, revision)) {
                m_status = tr("宿主返回的命名空间、模型、版本或输出上限不匹配；未确认保存，请重新读取模型设置");
            } else {
                auto &row = m_rows[m_selected];
                row.revision = revision;
                row.cap = QString::number(requested);
                readContext(row, value.toObject());
                m_contextWindow = row.contextWindow;
                m_hasContextOverride = row.hasContextOverride;
                m_contextWritable = row.contextValid;
                m_cap = row.cap;
                m_writable = true;
                m_status = tr("已保存并确认所选模型的输出上限：%1 token").arg(m_cap);
            }
            emit changed();
            if (m_writable && current(generation)) emit loaded(); // Only a confirmed receipt replaces the draft.
            if (current(generation)) emit saveFinished();
        });
    });
}

bool ModelRequestSettings::confirmContext(const Target &target, const QJsonObject &receipt,
                                         const QString &requested, bool unset, Target &confirmed) {
    qint64 revision;
    if (receipt.value("ns") != target.ns || receipt.value("applies") != "live"
        || !integer(receipt.value("revision"), 0, revision) || revision <= target.revision
        || !piAiForm(receipt.value("schema"), target.profilePath, target.provider)) return false;
    const auto profile = at(receipt.value("value"), target.profilePath);
    if (!profile.isObject()) return false;
    bool valid = true;
    const auto row = modelRow(target, receipt.value("value"), valid);
    if (!target.keyed) {
        if (!row.isObject()) return false;
        int matches = 0;
        for (const auto &item : profile.toObject().value("models").toArray())
            if (item.toObject().value("id") == target.model) ++matches;
        if (matches != 1) return false;
    }
    if (!valid) return false;
    confirmed = target;
    confirmed.revision = revision;
    readContext(confirmed, receipt);
    return confirmed.contextValid && confirmed.baseWindow == target.baseWindow
        && sameContextSiblings(target.contextRow, confirmed.contextRow)
        && confirmed.contextWindow == (unset ? target.baseWindow : requested)
        && (!unset || !confirmed.hasContextOverride);
}

void ModelRequestSettings::saveContextWindow(const QString &limit) {
    if (!m_open || m_busy) return;
    qint64 requested;
    if (!decimal(limit, requested)) {
        const auto generation = m_generation;
        m_status = tr("上下文窗口 token 数必须是 1 至 9007199254740991 的完整十进制整数");
        emit changed();
        if (current(generation)) emit saveFinished();
        return;
    }
    changeContextWindow(QString::number(requested), false);
}

void ModelRequestSettings::clearContextWindow() {
    changeContextWindow({}, true);
}

void ModelRequestSettings::changeContextWindow(const QString &requested, bool unset) {
    if (!m_open || m_busy) return;
    const auto finishWithoutWrite = [this](QString message) {
        const auto generation = m_generation;
        m_status = std::move(message);
        emit changed();
        if (current(generation)) emit saveFinished();
    };
    if (!m_contextWritable || m_selected < 0 || !m_transport || !m_transport->authenticated()) {
        finishWithoutWrite(tr("当前模型的上下文窗口不可写，请重新读取模型设置"));
        return;
    }
    const auto target = m_rows.at(m_selected);
    if (unset ? !target.hasContextOverride : requested == target.contextWindow) {
        finishWithoutWrite(unset ? tr("当前模型没有可清除的上下文窗口覆盖") : tr("上下文窗口未改变，未提交修改"));
        return;
    }
    const auto generation = ++m_generation;
    m_busy = true;
    m_writable = false;
    m_contextWritable = false;
    m_status = tr("正在核对模型与配置版本…");
    emit changed();
    readSnapshot(generation, [this, generation, target, requested, unset](Snapshot snapshot, QString error) {
        const auto fail = [this, generation](QString message) {
            m_busy = false;
            m_writable = false;
            m_contextWritable = false;
            m_status = std::move(message);
            emit changed();
            if (current(generation)) emit saveFinished();
        };
        if (!error.isEmpty()) { fail(std::move(error)); return; }
        if (!snapshot.writable) { fail(tr("宿主设置为只读，未修改上下文窗口")); return; }
        const auto found = std::find_if(snapshot.rows.cbegin(), snapshot.rows.cend(), [&target](const Target &row) {
            return row.provider == target.provider && row.model == target.model;
        });
        if (found == snapshot.rows.cend() || !found->valid || !found->contextValid || found->ns != target.ns
            || found->profilePath != target.profilePath || found->rowPath != target.rowPath || found->keyed != target.keyed
            || found->contextRow != target.contextRow
            || found->revision != target.revision || found->cap != target.cap || found->contextWindow != target.contextWindow
            || found->userWindow != target.userWindow || found->baseWindow != target.baseWindow
            || found->hasContextOverride != target.hasContextOverride) {
            fail(tr("模型目标或宿主配置版本已改变，未修改上下文窗口；请重新读取模型设置后明确重试")); return;
        }
        QJsonArray path;
        for (const auto &part : target.rowPath) path.append(part);
        path.append(QStringLiteral("contextWindow"));
        QJsonObject op{{"op", unset ? "unset" : "set"}, {"path", path}};
        if (!unset) op.insert("value", requested.toLongLong());
        m_transport->rpc("settings/mutate", {{"ns", target.ns}, {"expectedRevision", target.revision}, {"ops", QJsonArray{op}}}, this,
            [this, generation, target, requested, unset](QJsonValue value, QString error) {
            if (!current(generation)) return;
            m_busy = false;
            Target confirmed;
            if (!error.isEmpty()) {
                m_status = error.startsWith(QStringLiteral("settings/conflict"))
                    ? tr("宿主配置版本已改变，未修改上下文窗口；请重新读取模型设置后明确重试")
                    : tr("宿主未确认上下文窗口修改；请重新读取模型设置检查结果");
            } else if (!confirmContext(target, value.toObject(), requested, unset, confirmed)) {
                m_status = tr("宿主返回的命名空间、模型、版本或上下文窗口不匹配；未确认修改，请重新读取模型设置");
            } else {
                m_rows[m_selected] = std::move(confirmed);
                const auto &row = m_rows.at(m_selected);
                m_contextWindow = row.contextWindow;
                m_hasContextOverride = row.hasContextOverride;
                m_contextWritable = true;
                m_writable = true;
                m_status = !unset ? tr("已保存并确认所选模型的上下文窗口：%1 token").arg(m_contextWindow)
                    : m_contextWindow.isEmpty() ? tr("已清除所选模型的上下文窗口覆盖；上下文窗口未配置")
                    : tr("已清除所选模型的上下文窗口覆盖；继承的上下文窗口：%1 token").arg(m_contextWindow);
            }
            emit changed();
            if (m_contextWritable && current(generation)) emit loaded();
            if (current(generation)) emit saveFinished();
        });
    });
}
