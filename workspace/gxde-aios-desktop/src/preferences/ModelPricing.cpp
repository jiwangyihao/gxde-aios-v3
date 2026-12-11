#include "ModelRequestSettings.h"
#include "net/DshTransport.h"

#include <QJsonArray>
#include <QUuid>
#include <algorithm>
#include <cmath>

namespace {
constexpr qint64 maxSafe = 9007199254740991LL;

bool currencyCode(const QString &text) {
    return text.size() == 3 && std::all_of(text.cbegin(), text.cend(), [](QChar c) { return c >= u'A' && c <= u'Z'; });
}

bool safeUnit(const QJsonValue &value) {
    if (!value.isDouble()) return false;
    const double n = value.toDouble();
    return n >= 1 && n <= maxSafe && std::floor(n) == n;
}

bool validQuote(const QJsonObject &q, const QString &origin) {
    if (origin.isEmpty() || q.value("origin") != origin || !currencyCode(q.value("currency").toString())
        || !safeUnit(q.value("perTokens")) || q.value("revision").toString().isEmpty()
        || (q.value("source") != "custom" && q.value("source") != "provider")) return false;
    for (const auto key : {"input", "output", "cachedRead", "cachedWrite"}) {
        const auto v = q.value(QLatin1String(key));
        if (v.isUndefined() && (QLatin1String(key) == QLatin1String("cachedRead") || QLatin1String(key) == QLatin1String("cachedWrite"))) continue;
        if (!v.isDouble() || !std::isfinite(v.toDouble()) || v.toDouble() < 0) return false;
    }
    return true;
}
}

bool ModelRequestSettings::quoteForm(const QJsonObject &form) {
    const auto refs = form.value("refs").toObject();
    const auto ref = [&refs](const QJsonValue &id) { return refs.value(QString::number(id.toInt(-1))).toObject(); };
    const auto field = [&ref](const QJsonObject &node, const char *key) { return ref(node.value("dict").toObject().value(QLatin1String(key))); };
    const auto providers = field(ref(form.value("uid")), "providers");
    const auto models = field(ref(providers.value("inner")), "models");
    const auto price = field(ref(models.value("inner")), "pricing");
    if (price.value("type") != "object") return false;
    // Schemastery serializes bounded amounts and URL-origin validators as transforms. Inspect their input types, never their callbacks.
    const auto fieldType = [&](const char *key) {
        auto node = field(price, key);
        if (node.value("type") == "transform") node = ref(node.value("inner"));
        return node.value("type").toString();
    };
    for (const auto key : {"perTokens", "input", "output", "cachedRead", "cachedWrite"})
        if (fieldType(key) != "number") return false;
    for (const auto key : {"origin", "currency", "revision"})
        if (fieldType(key) != "string") return false;
    const auto source = fieldType("source");
    return source == "union" || source == "string";
}

QString ModelRequestSettings::quoteOrigin(const QJsonObject &profile, const QJsonObject &owner) {
    const QUrl url(profile.value("baseURL").toString(owner.value("defaultBaseURL").toString()), QUrl::StrictMode);
    if (!url.isValid() || url.host().isEmpty() || (url.scheme() != "http" && url.scheme() != "https")
        || !url.userInfo().isEmpty() || url.hasQuery() || url.hasFragment()) return {};
    auto origin = url.adjusted(QUrl::RemovePath);
    if (origin.port() == (url.scheme() == "https" ? 443 : 80)) origin.setPort(-1);
    return origin.toString(QUrl::FullyEncoded);
}

QString ModelRequestSettings::pricingOrigin() const {
    return m_selected < 0 ? QString{} : m_rows.at(m_selected).pricingOrigin;
}

QVariantMap ModelRequestSettings::pricing() const {
    if (m_selected < 0) return {};
    const auto &target = m_rows.at(m_selected);
    const auto quote = target.contextRow.value("pricing").toObject();
    return validQuote(quote, target.pricingOrigin) ? quote.toVariantMap() : QVariantMap{};
}

bool ModelRequestSettings::pricingWritable() const {
    if (!m_writable || m_selected < 0) return false;
    const auto &target = m_rows.at(m_selected);
    if (target.pricingOrigin.isEmpty() || !target.contextValid || target.keyed) return false;
    const auto v = target.contextRow.value("pricing");
    return v.isUndefined() || (v.isObject() && validQuote(v.toObject(), target.pricingOrigin));
}

bool ModelRequestSettings::confirmPricing(const Target &target, const QJsonObject &receipt, const QJsonObject &quote, Target &confirmed) {
    const auto revision = receipt.value("revision");
    if (receipt.value("ns") != target.ns || receipt.value("applies") != "live" || !safeUnit(revision)
        || revision.toInteger() <= target.revision) return false;
    const auto profile = receipt.value("value").toObject().value("providers").toObject().value(target.provider).toObject();
    if (quoteOrigin(profile, {{"defaultBaseURL", target.pricingOrigin}}) != target.pricingOrigin) return false;
    const auto rows = profile.value("models").toArray();
    if (std::count_if(rows.cbegin(), rows.cend(), [&](const QJsonValue &v) { return v.toObject().value("id") == target.model; }) != 1) return false;
    confirmed = target;
    confirmed.revision = revision.toInteger();
    readContext(confirmed, receipt);
    auto expected = target.contextRow;
    expected.insert("pricing", quote);
    return confirmed.contextValid && confirmed.contextRow == expected;
}

void ModelRequestSettings::savePricing(const QString &currency, const QString &perTokens, const QString &input,
                                       const QString &output, const QString &cachedRead, const QString &cachedWrite) {
    if (!m_open || m_busy) return;
    const auto finish = [this](QString status) {
        m_status = std::move(status);
        const auto generation = m_generation;
        emit changed();
        if (current(generation)) emit saveFinished();
    };
    if (!pricingWritable() || !m_transport || !m_transport->authenticated()) {
        finish(tr("当前来源没有可写的模型报价")); return;
    }
    const auto target = m_rows.at(m_selected);
    bool ok = false;
    const auto units = perTokens.toLongLong(&ok, 10);
    if (!ok || units < 1 || units > maxSafe || !std::all_of(perTokens.cbegin(), perTokens.cend(), [](QChar c) { return c >= u'0' && c <= u'9'; })) {
        finish(tr("计价分母必须是 1 至 9007199254740991 的整数")); return;
    }
    if (!currencyCode(currency)) { finish(tr("币种必须是三位大写字母")); return; }
    QJsonObject quote{{"origin", target.pricingOrigin}, {"currency", currency}, {"perTokens", units}};
    const auto addPrice = [&quote](const char *key, const QString &text) {
        bool ok = false;
        const double value = text.toDouble(&ok);
        if (ok && std::isfinite(value) && value >= 0) quote.insert(QLatin1String(key), value);
        else return false;
        return true;
    };
    if (!addPrice("input", input) || !addPrice("output", output)
        || (!cachedRead.isEmpty() && !addPrice("cachedRead", cachedRead))
        || (!cachedWrite.isEmpty() && !addPrice("cachedWrite", cachedWrite))) {
        finish(tr("单价必须是非负有限数；可选缓存价格可以留空")); return;
    }
    auto previous = target.contextRow.value("pricing").toObject();
    previous.remove("revision"); previous.remove("source");
    if (quote == previous) { finish(tr("报价未改变，未写入")); return; }
    quote.insert("revision", QUuid::createUuid().toString(QUuid::WithoutBraces));
    quote.insert("source", QStringLiteral("custom"));
    const auto generation = ++m_generation;
    m_writable = m_contextWritable = false;
    m_busy = true;
    m_status = tr("正在核对报价来源与设置修订…");
    emit changed();
    readSnapshot(generation, [this, target, generation, quote](Snapshot snapshot, QString error) {
        const auto reject = [this, generation](QString message) {
            m_busy = false; m_status = std::move(message);
            emit changed();
            if (current(generation)) emit saveFinished();
        };
        const auto found = std::find_if(snapshot.rows.cbegin(), snapshot.rows.cend(), [&](const Target &t) {
            return t.provider == target.provider && t.model == target.model;
        });
        if (!error.isEmpty()) { reject(std::move(error)); return; }
        if (!snapshot.writable || found == snapshot.rows.cend() || !found->contextValid || found->keyed
            || found->ns != target.ns || found->rowPath != target.rowPath || found->revision != target.revision
            || found->pricingOrigin != target.pricingOrigin || found->contextRow != target.contextRow) {
            reject(tr("报价来源、权限或配置修订已改变；未保存，请重新读取")); return;
        }
        QJsonArray path;
        for (const auto &part : target.rowPath) path.append(part);
        path.append(QStringLiteral("pricing"));
        const QJsonObject op{{"op", "set"}, {"path", path}, {"value", quote}};
        // The official gateway authorizes settings/mutate for the actual peer; the provider checks the revision under its writer lock.
        m_transport->rpc("settings/mutate", {{"ns", target.ns}, {"expectedRevision", target.revision}, {"ops", QJsonArray{op}}}, this,
            [this, generation, target, quote](QJsonValue value, QString error) {
                if (!current(generation)) return;
                m_busy = false; Target confirmed;
                if (error == QStringLiteral("remote-access/denied") || error.startsWith(QStringLiteral("remote-access/denied:")))
                    m_status = tr("宿主未授权修改报价，未保存");
                else if (error.startsWith(QStringLiteral("settings/conflict")))
                    m_status = tr("报价来源、权限或配置修订已改变；未保存，请重新读取");
                else if (!error.isEmpty() || !confirmPricing(target, value.toObject(), quote, confirmed))
                    m_status = tr("宿主未确认此报价；请重新读取，不会自动重试");
                else {
                    m_rows[m_selected] = std::move(confirmed);
                    m_writable = m_contextWritable = true;
                    m_status = tr("已保存新报价；既有记录保留原费率");
                }
                emit changed();
                if (m_writable && current(generation)) emit loaded();
                if (current(generation)) emit saveFinished();
            });
    });
}
