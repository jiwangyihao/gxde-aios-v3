#include "KitDocument.h"
#include "FrozenSlots.h"

#include <QCoreApplication>
#include <QBuffer>
#include <QImageReader>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QRegularExpression>
#include <QSet>
#include <QUrl>
#include <cmath>
#include <algorithm>
#include <QHash>

namespace {
QString text(const QJsonValue &v, int limit = 200)
{
    if (v.isString()) return v.toString().left(limit);
    if (v.isBool()) return v.toBool() ? QStringLiteral("true") : QStringLiteral("false");
    if (v.isDouble() && std::isfinite(v.toDouble())) return QString::number(v.toDouble(), 'g', 12);
    return QStringLiteral("—");
}
// The resolved document has a byte budget. Do not lose label suffixes, or
// conflate an absent cell with an authored empty string or dash.
QVariant tableValue(const QJsonValue &v)
{
    if (v.isString() || v.isDouble() || v.isBool()) return v.toVariant().toString();
    return {};
}
QString chartLabel(const QJsonValue &v)
{
    // The expanded document is already bounded. Keep distinguishing suffixes in the readout.
    return v.isString() ? v.toString() : text(v);
}
// The plugin-kit number is a finite numeric value or decimal string. A percent
// suffix denotes percentage points; absent/invalid readings are gaps, not zero.
QVariant chartNumber(const QJsonValue &v)
{
    if (v.isDouble()) return std::isfinite(v.toDouble()) ? QVariant(v.toDouble()) : QVariant();
    if (!v.isString()) return {};
    QString s = v.toString().trimmed();
    s.remove(',').remove('_');
    if (s.endsWith('%')) s.chop(1);
    bool ok;
    const double number = s.toDouble(&ok);
    return ok && std::isfinite(number) ? QVariant(number) : QVariant();
}
QJsonArray array(const QJsonValue &v)
{
    return v.isObject() ? v.toObject().value("item").toArray() : v.toArray();
}
QVariantMap placeholder(const QString &message)
{
    return {{"type", "unsupported"}, {"text", message}};
}
struct Parser {
    QStringList issues;
    int nodes = 0;
    int values = 0;
    void issue(const QString &path, const QString &message) { issues.append(path + ": " + message); }
    QJsonValue resolve(const QJsonValue &v, const QJsonValue &data, const QString &path, int depth = 0)
    {
        if (++values > 8192 || depth > 64) {
            issue(path, "JSON nesting or value budget exceeded");
            return {};
        }
        if (v.isObject()) {
            const auto obj = v.toObject();
            if (obj.size() == 1 && obj.value("$").isString())
                return KitDocument::binding(obj.value("$").toString(), data);
            if (obj.size() == 1 && obj.contains("=")) {
                issue(path, "Formula expressions are not a negotiated capability");
                return {};
            }
            QJsonObject out;
            for (auto it = obj.begin(); it != obj.end(); ++it)
                out.insert(it.key(), it.key() == "type" ? it.value() : resolve(it.value(), data, path + "." + it.key(), depth + 1));
            return out;
        }
        if (v.isArray()) {
            QJsonArray out;
            const auto input = v.toArray();
            for (qsizetype i = 0; i < input.size() && values <= 8192; ++i)
                out.append(resolve(input[i], data, path + "[" + QString::number(i) + "]", depth + 1));
            return out;
        }
        return v;
    }
    QJsonArray bounded(const QJsonValue &v, int limit, const QString &path)
    {
        QJsonArray result = array(v);
        if (result.size() > limit) {
            issue(path, QString("Truncated: %1 items not displayed").arg(result.size() - limit));
            while (result.size() > limit) result.removeLast();
        }
        return result;
    }
    QVariantList pairs(const QJsonValue &value, int limit, const QString &path)
    {
        QVariantList out;
        if (value.isObject() && !value.toObject().contains("item")) {
            const auto obj = value.toObject();
            for (auto it = obj.begin(); it != obj.end() && out.size() < limit; ++it)
                out.append(QVariantMap{{"label", it.key().left(200)}, {"value", text(it.value())}});
            if (obj.size() > limit) issue(path, "Additional rows were truncated");
        } else {
            for (const auto &v : bounded(value, limit, path)) {
                const auto obj = v.toObject();
                const auto a = v.toArray();
                out.append(QVariantMap{{"label", text(v.isArray() ? (a.isEmpty() ? QJsonValue() : a.at(0)) : obj.value("label"))},
                                       {"value", text(v.isArray() ? (a.size() < 2 ? QJsonValue() : a.at(1)) : obj.value("value"))}});
            }
        }
        return out;
    }
    QVariantMap node(const QJsonValue &value, const QString &path, int depth = 0)
    {
        if (++nodes > 120 || depth >= 8) {
            issue(path, "Component budget exceeded");
            return placeholder("Plugin content truncated");
        }
        const auto n = value.toObject();
        const QString type = n.value("type").toString();
        static const QSet<QString> roles{"system", "approval", "authorization", "dialog", "permission"};
        if (!KitDocument::components().contains(type) || roles.contains(n.value("role").toString())) {
            issue(path, "Unsupported component or reserved host role: " + type);
            return placeholder("Unsupported plugin component: " + type.left(80));
        }
        static const QHash<QString, QStringList> required{
            {"stack", {"children"}}, {"row", {"children"}}, {"text", {"text"}}, {"callout", {"text"}},
            {"metric", {"label", "value"}}, {"progress", {"value"}}, {"image", {"src"}}, {"confirm", {"id"}},
            {"options", {"id", "options"}}, {"keyValue", {"items"}}, {"table", {"columns", "rows"}},
            {"chart", {"categories", "series"}}, {"actions", {"items"}}, {"list", {"items"}}, {"steps", {"items"}}, {"compare", {"items"}}};
        for (const auto &key : required.value(type)) {
            if (!n.contains(key)) {
                issue(path + "." + key, "Required component property is missing");
                return placeholder("Invalid plugin component: " + type);
            }
        }
        QVariantMap out{{"type", type}};
        // All author data is rendered as plain text. Host labels are outside this tree.
        for (const auto &key : {"title", "label", "caption", "tone", "unit", "alt"})
            if (n.contains(key) && !(type == "chart" && n.value(key).isNull())) out.insert(key, text(n.value(key)));
        if (n.contains("style")) issue(path + ".style", "Author styling ignored; native theme and geometry are used");
        if (type == "stack" || type == "row") {
            QVariantList children;
            const auto list = bounded(n.value("children"), 32, path + ".children");
            for (qsizetype i = 0; i < list.size() && nodes <= 120; ++i)
                children.append(node(list[i], path + ".children[" + QString::number(i) + "]", depth + 1));
            if (!children.isEmpty() && std::all_of(children.begin(), children.end(), [](const QVariant &child) { return child.toMap().value("type") == "unsupported"; })) {
                issue(path, "No supported child components");
                return placeholder("Plugin view cannot be displayed");
            }
            out.insert("children", children);
        } else if (type == "text" || type == "callout") {
            out.insert("text", text(n.value("text"), 2000));
        } else if (type == "metric") {
            out.insert("value", text(n.value("value")));
        } else if (type == "progress") {
            bool ok = false;
            double maximum = n.contains("max") ? n.value("max").toVariant().toDouble(&ok) : 100;
            if ((!ok && n.contains("max")) || !std::isfinite(maximum) || maximum <= 0) maximum = 100;
            double current = n.value("value").toVariant().toDouble(&ok);
            if (!ok || !std::isfinite(current)) current = 0;
            out.insert("max", maximum);
            out.insert("value", qBound(0.0, current, maximum));
        } else if (type == "image") {
            const auto source = n.value("src").toString();
            if (KitDocument::validAsset(source) || !KitDocument::inlineImage(source).isEmpty()) out.insert("src", source);
            else issue(path + ".src", "Image source rejected (only own assets and bounded raster data are allowed)");
            out.insert("aspect", qBound(0.25, n.value("aspect").toDouble(1.5), 4.0));
        } else if (type == "confirm") {
            out.insert("id", KitDocument::validActionId(n.value("id").toString()) ? n.value("id").toString() : QString());
            out.insert("confirmLabel", n.contains("confirmLabel") ? text(n.value("confirmLabel"), 12) : QStringLiteral("Confirm"));
            out.insert("cancelLabel", n.contains("cancelLabel") ? text(n.value("cancelLabel"), 12) : QStringLiteral("Cancel"));
        } else if (type == "options") {
            out.insert("id", KitDocument::validActionId(n.value("id").toString()) ? n.value("id").toString() : QString());
            out.insert("multi", n.value("multi").toBool());
            out.insert("selected", n.value("selected").toVariant());
            QVariantList options;
            for (const auto &v : bounded(n.value("options"), 8, path + ".options")) {
                const auto obj = v.toObject();
                const QString label = v.isString() ? text(v) : text(obj.value("label"));
                options.append(QVariantMap{{"label", label}, {"value", obj.value("value").isString() ? obj.value("value").toString().left(2000) : label},
                                           {"description", obj.contains("description") ? text(obj.value("description")) : QString()}});
            }
            out.insert("options", options);
        } else if (type == "keyValue") {
            out.insert("items", pairs(n.value("items"), 24, path + ".items"));
        } else if (type == "table") {
            QVariantList columns, rows;
            for (const auto &v : bounded(n.value("columns"), 8, path + ".columns")) {
                const auto column = v.toObject();
                columns.append(QVariantMap{{"label", tableValue(v.isObject() ? column.value("label") : v)},
                                          {"align", column.value("align") == "end" ? QStringLiteral("end") : QStringLiteral("start")}});
            }
            if (columns.isEmpty()) { issue(path + ".columns", "Table columns must not be empty"); return placeholder("Invalid plugin table"); }
            const auto sourceRows = bounded(n.value("rows"), 50, path + ".rows");
            for (qsizetype row = 0; row < sourceRows.size(); ++row) {
                if (!sourceRows.at(row).isArray()) {
                    issue(path + ".rows[" + QString::number(row) + "]", "Skipped a non-array table row");
                    continue;
                }
                const auto values = sourceRows.at(row).toArray();
                QVariantList cells;
                cells.reserve(columns.size());
                for (qsizetype i = 0; i < columns.size(); ++i)
                    cells.append(i < values.size() ? tableValue(values.at(i)) : QVariant());
                rows.append(QVariant(cells));
            }
            out.insert("columns", columns);
            out.insert("rows", rows);
        } else if (type == "chart") {
            const QString kind = n.value("kind").toString("bar");
            out.insert("kind", QStringList{"bar", "hbar", "line", "donut"}.contains(kind) ? kind : QStringLiteral("bar"));
            QVariantList categories, series;
            for (const auto &v : bounded(n.value("categories"), 60, path + ".categories")) categories.append(chartLabel(v));
            for (const auto &s : bounded(n.value("series"), 6, path + ".series")) {
                const auto obj = s.toObject();
                QVariantList vals;
                const auto values = bounded(obj.value("values"), 60, path + ".values");
                vals.reserve(categories.size());
                for (qsizetype i = 0; i < categories.size(); ++i)
                    vals.append(i < values.size() ? chartNumber(values.at(i)) : QVariant());
                const auto name = obj.value("name");
                series.append(QVariantMap{{"name", name.isUndefined() || name.isNull() ? QString() : chartLabel(name)}, {"values", vals}});
            }
            out.insert("categories", categories);
            out.insert("series", series);
        } else {
            const int limit = type == "actions" || type == "compare" ? 4 : type == "steps" ? 12 : 50;
            QVariantList items;
            for (const auto &v : bounded(n.value("items"), limit, path + ".items")) {
                const auto item = v.toObject();
                QVariantMap rendered;
                for (const auto &key : {"label", "title", "subtitle", "trailing", "badge", "detail", "status"})
                    if (item.contains(key)) rendered.insert(key, text(item.value(key)));
                if (item.contains("action")) {
                    const auto a = KitDocument::action(item.value("action"));
                    rendered.insert("action", a.toVariantMap());
                    if (a.isEmpty()) issue(path + ".action", "Invalid action id or oversized arguments");
                }
                if (type == "compare") rendered.insert("rows", pairs(item.value("rows"), 8, path + ".rows"));
                items.append(rendered);
            }
            out.insert("items", items);
        }
        return out;
    }
};
}

namespace KitDocument {
QStringList components()
{
    return {"stack", "row", "text", "metric", "chart", "compare", "steps", "callout", "options", "confirm", "list", "keyValue", "progress", "table", "actions", "image"};
}
bool validPackage(const QString &s)
{
    static const QRegularExpression re(QStringLiteral("^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$"));
    return s.size() <= 214 && re.match(s).hasMatch();
}
bool validId(const QString &s)
{
    static const QRegularExpression re(QStringLiteral("^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$"));
    return re.match(s).hasMatch();
}
bool validActionId(const QString &s)
{
    static const QRegularExpression re(QStringLiteral("^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"));
    return re.match(s).hasMatch();
}
QStringList desktopSlots(const QString &surface, const QJsonObject &item)
{
    const auto &policy = frozenSlotPolicy();
    const auto destinations = policy.value("slots").toArray();
    QStringList out;
    if (surface == "panels") {
        const auto placementMap = policy.value("placements").toObject();
        for (const auto &placement : item.value("placement").toArray()) {
            const auto slot = placementMap.value(placement.toString()).toString();
            if (!slot.isEmpty() && destinations.contains(slot) && !out.contains(slot)) out.append(slot);
        }
    } else {
        static const QSet<QString> supported{"session.actions", "message.actions", "composer.actions", "composer.tools", "composer.strip", "turn.note"};
        if (!supported.contains(surface)) return {};
        const auto slot = policy.value("ordinary").toObject().value(surface).toString();
        if (!slot.isEmpty() && destinations.contains(slot)) out.append(slot);
    }
    return out;
}
QJsonValue binding(const QString &path, const QJsonValue &data)
{
    if (path.size() > 512 || !path.startsWith("data")) return {};
    if (path == "data") return data;
    static const QRegularExpression segment(QStringLiteral("\\G(?:\\.([A-Za-z0-9_-]+)|\\[([0-9]+)\\])"));
    QJsonValue value = data;
    qsizetype offset = 4;
    int count = 0;
    while (offset < path.size()) {
        const auto match = segment.match(path, offset);
        if (!match.hasMatch() || match.capturedStart() != offset || ++count > 16) return {};
        const auto key = match.captured(1).isEmpty() ? match.captured(2) : match.captured(1);
        if (key == "__proto__" || key == "constructor" || key == "prototype") return {};
        if (value.isObject()) value = value.toObject().value(key);
        else if (value.isArray()) {
            bool ok;
            const int index = key.toInt(&ok);
            if (!ok || index < 0 || QString::number(index) != key || index >= value.toArray().size()) return {};
            value = value.toArray().at(index);
        } else return {};
        offset = match.capturedEnd();
    }
    return value.isUndefined() ? QJsonValue() : value;
}
QJsonValue mergePatch(const QJsonValue &target, const QJsonValue &patch)
{
    if (!patch.isObject()) return patch;
    auto result = target.toObject();
    const auto changes = patch.toObject();
    for (auto it = changes.begin(); it != changes.end(); ++it) {
        if (it.value().isNull()) result.remove(it.key());
        else result.insert(it.key(), mergePatch(result.value(it.key()), it.value()));
    }
    return result;
}
QVariantMap render(const QJsonObject &view, const QJsonValue &data)
{
    Parser parser;
    if (QJsonDocument(view).toJson(QJsonDocument::Compact).size() > 32768)
        return {{"root", placeholder("Plugin view exceeds 32 KiB")}, {"issues", QStringList{"view: size limit exceeded"}}};
    const auto version = view.value("v");
    if (!version.isUndefined() && version != QJsonValue(1) && version != QJsonValue(2))
        return {{"root", placeholder("Unsupported plugin view version")}, {"issues", QStringList{"view.v: unsupported version"}}};
    const auto resolved = parser.resolve(view, data, "view").toObject();
    if (QJsonDocument(resolved).toJson(QJsonDocument::Compact).size() > 131072)
        return {{"root", placeholder("Expanded plugin view exceeds budget")}, {"issues", QStringList{"view: binding expansion limit exceeded"}}};
    const auto root = parser.node(resolved, "view");
    return {{"root", root}, {"issues", parser.issues}};
}
QJsonObject action(const QJsonValue &value)
{
    const auto object = value.toObject();
    const QString id = value.isString() ? value.toString() : object.value("id").toString();
    if (!validActionId(id) || (object.contains("args") && !object.value("args").isObject())) return {};
    const auto args = object.value("args").toObject();
    if (QJsonDocument(args).toJson(QJsonDocument::Compact).size() > 1024) return {};
    return {{"id", id}, {"args", args}};
}
QJsonArray allowedEffects(const QJsonArray &effects, QStringList *issues, bool deferred, bool staticAction)
{
    QJsonArray out;
    if (effects.size() > 4 && issues) issues->append(QCoreApplication::translate("KitDocument", "Effect count exceeds four; additional effects were discarded"));
    for (qsizetype i = 0; i < qMin(effects.size(), qsizetype(4)); ++i) {
        const auto effect = effects[i].toObject();
        const auto type = effect.value("type").toString();
        QString error;
        QJsonObject safe{{"type", type}};
        if (deferred && !QStringList{"insert", "copy", "toast", "patch"}.contains(type)) error = QCoreApplication::translate("KitDocument", "Effect is not allowed after a deferred action");
        else if (staticAction && (type == "patch" || type == "refresh")) error = QCoreApplication::translate("KitDocument", "Static action cannot patch or refresh");
        else if (type == "insert" || type == "copy" || type == "toast") {
            const auto value = effect.value("text");
            const int max = type == "insert" ? 2000 : type == "copy" ? 8000 : 40;
            if (!value.isString() || value.toString().isEmpty() || value.toString().size() > max * 2 || value.toString().toUcs4().size() > max) error = QCoreApplication::translate("KitDocument", "Effect text has an invalid length");
            else safe.insert("text", value);
        } else if (type == "command") {
            if (!validActionId(effect.value("name").toString()) || (effect.contains("args") && !effect.value("args").isString()) || effect.value("args").toString().size() > 500) error = QCoreApplication::translate("KitDocument", "Invalid command data");
            else { safe.insert("name", effect.value("name")); safe.insert("args", effect.value("args").toString()); }
        } else if (type == "open") {
            const auto page = effect.value("page").toString();
            if (!(page.startsWith("panel:") && validId(page.mid(6))) && !QStringList{"settings", "plugins", "sessions"}.contains(page)) error = QCoreApplication::translate("KitDocument", "Page is not supported by this native host");
            else safe.insert("page", page);
        } else if (type == "link") {
            const auto value = effect.value("url").toString();
            const QUrl url(value, QUrl::StrictMode);
            if (value.size() > 2048 || !url.isValid() || url.scheme() != "https" || url.host().isEmpty() || !url.userInfo().isEmpty()) error = QCoreApplication::translate("KitDocument", "Only credential-free HTTPS links are allowed");
            else safe.insert("url", url.toString());
        } else if (type == "refresh" || type == "patch") {
            if (effect.contains("id") && !validId(effect.value("id").toString())) error = QCoreApplication::translate("KitDocument", "Invalid target contribution");
            else if (type == "patch" && (!effect.value("data").isObject() || QJsonDocument(effect.value("data").toObject()).toJson(QJsonDocument::Compact).size() > 16384)) error = QCoreApplication::translate("KitDocument", "Patch must be an object of at most 16 KiB");
            else {
                if (effect.contains("id")) safe.insert("id", effect.value("id"));
                if (type == "patch") safe.insert("data", effect.value("data"));
            }
        } else error = QCoreApplication::translate("KitDocument", "Unsupported effect: %1").arg(type.left(80));
        if (error.isEmpty()) out.append(safe);
        else if (issues) issues->append(QString("effects[%1]: %2").arg(i).arg(error));
    }
    return out;
}
bool validAsset(const QString &source)
{
    static const QRegularExpression re(QStringLiteral("^asset:[A-Za-z0-9_~-][A-Za-z0-9._~-]*(/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*\\.([Pp][Nn][Gg]|[Jj][Pp][Ee]?[Gg]|[Ww][Ee][Bb][Pp]|[Gg][Ii][Ff])$"));
    return source.size() <= 512 && re.match(source).hasMatch();
}
QString rasterDataUrl(const QByteArray &bytes, QString *error)
{
    auto fail = [error](const QString &message) { if (error) *error = message; return QString(); };
    if (bytes.isEmpty() || bytes.size() > 1048576) return fail(QCoreApplication::translate("KitDocument", "Image exceeds the 1 MiB limit or is empty"));
    QBuffer buffer;
    buffer.setData(bytes);
    buffer.open(QIODevice::ReadOnly);
    QImageReader reader(&buffer);
    const QByteArray format = reader.format().toLower();
    if (format != "png" && format != "jpeg" && format != "jpg" && format != "webp" && format != "gif") return fail(QCoreApplication::translate("KitDocument", "Only PNG, JPEG, WebP and GIF raster images are supported"));
    const auto size = reader.size();
    if (!size.isValid() || size.width() > 4096 || size.height() > 4096 || qint64(size.width()) * size.height() > 4000000) return fail(QCoreApplication::translate("KitDocument", "Image pixel budget exceeded"));
    if (reader.read().isNull()) return fail(QCoreApplication::translate("KitDocument", "Image decoder rejected the file"));
    const auto mime = format == "jpg" ? QByteArray("jpeg") : format;
    return "data:image/" + QString::fromLatin1(mime) + ";base64," + QString::fromLatin1(bytes.toBase64());
}
QString inlineImage(const QString &source, QString *error)
{
    static const QRegularExpression re(QStringLiteral("^data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=\\s]+)$"));
    if (source.size() > 65536) { if (error) *error = QCoreApplication::translate("KitDocument", "Inline image exceeds 64 KiB"); return {}; }
    const auto match = re.match(source);
    if (!match.hasMatch()) { if (error) *error = QCoreApplication::translate("KitDocument", "Not an allowed inline raster image"); return {}; }
    const auto decoded = QByteArray::fromBase64Encoding(match.captured(2).toLatin1(), QByteArray::AbortOnBase64DecodingErrors);
    if (!decoded) { if (error) *error = QCoreApplication::translate("KitDocument", "Invalid base64 image"); return {}; }
    return rasterDataUrl(decoded.decoded, error);
}
}
