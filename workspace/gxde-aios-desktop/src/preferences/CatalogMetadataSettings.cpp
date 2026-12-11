#include "CatalogMetadataSettings.h"
#include "net/DshTransport.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonParseError>
#include <cmath>

CatalogMetadataSettings::CatalogMetadataSettings(DshTransport *transport, QObject *parent)
    : QObject(parent), m_transport(transport), m_status(tr("请选择提供者并读取官方目录")) {
    if (!transport) return;
    connect(transport, &DshTransport::connectionRequested, this, &CatalogMetadataSettings::resetHost);
    connect(transport, &DshTransport::hostReset, this, &CatalogMetadataSettings::resetHost);
    connect(transport, &QObject::destroyed, this, &CatalogMetadataSettings::resetHost);
    connect(transport, &DshTransport::authReady, this, [this] { if (m_open) refresh(); });
}

QString CatalogMetadataSettings::revision() const {
    return ready() ? QString::number(qint64(m_view.value("revision").toDouble())) : QString{};
}

bool CatalogMetadataSettings::current(quint64 generation) const {
    return m_open && generation == m_generation && m_transport && m_transport->authenticated();
}

void CatalogMetadataSettings::invalidate() {
    m_view = {};
    m_json.clear();
    m_busy = false;
}

void CatalogMetadataSettings::resetHost() {
    ++m_generation;
    invalidate();
    m_providers.clear();
    m_selected = -1;
    m_status = tr("连接或主体已改变，请重新读取目录；不会自动重试保存");
    emit changed();
    emit loaded();
}

void CatalogMetadataSettings::close() {
    ++m_generation;
    m_open = false;
    m_provider.clear();
    invalidate();
    m_providers.clear();
    m_selected = -1;
    emit changed();
    emit loaded();
}

void CatalogMetadataSettings::open(const QString &provider) {
    ++m_generation;
    m_open = true;
    m_provider = provider;
    invalidate();
    m_providers.clear();
    m_selected = -1;
    emit loaded();
    if (!m_transport || !m_transport->authenticated()) {
        m_status = tr("请连接 DSH 设置服务，目录权限由宿主核验");
        emit changed();
        return;
    }
    m_busy = true;
    m_status = tr("正在读取有权查看的已配置提供者…");
    emit changed();
    const auto generation = m_generation;
    m_transport->rpc("catalogMetadata/list", {}, this,
        [this, generation, suggested = provider](QJsonValue value, const QString &error) {
            if (!current(generation)) return;
            m_busy = false;
            if (!error.isEmpty() || !value.toObject().value("providers").isArray()) { reject(error); return; }
            int initial = 0;
            for (const auto &item : value.toObject().value("providers").toArray()) {
                const auto row = item.toObject();
                if (row.value("provider").toString().isEmpty() || row.value("label").toString().isEmpty()) { reject({}); return; }
                if (row.value("provider").toString() == suggested) initial = int(m_providers.size());
                m_providers.append(row.toVariantMap());
            }
            if (m_providers.isEmpty()) {
                m_provider.clear();
                m_status = tr("当前宿主没有可编辑目录的已配置提供者；不会自动创建或激活厂商");
                emit changed();
                return;
            }
            select(initial);
        });
}

void CatalogMetadataSettings::select(int index) {
    if (!m_open || m_busy || index < 0 || index >= m_providers.size()) return;
    ++m_generation;
    invalidate();
    m_selected = index;
    m_provider = m_providers.at(index).toMap().value("provider").toString();
    m_busy = true;
    m_status = tr("正在读取官方模型目录与设置主体…");
    emit changed();
    emit loaded();
    const auto generation = m_generation;
    m_transport->rpc("catalogMetadata/read", {{"request", QJsonObject{{"provider", m_provider}}}}, this,
        [this, generation](QJsonValue value, const QString &error) {
            if (!current(generation)) return;
            m_busy = false;
            if (!error.isEmpty() || !adopt(value)) { reject(error); return; }
            m_status = modelsPresent() ? tr("已读取声明的元数据；未声明字段仍为未知。保存权限由宿主核验。")
                                      : tr("此提供者未声明模型目录。可发现模型或填写目录；不会补猜元数据。请勿直接保存空数组。");
            emit changed();
            emit loaded();
        });
}

void CatalogMetadataSettings::refresh() {
    if (m_open && !m_busy) open(m_provider);
}

bool CatalogMetadataSettings::adopt(const QJsonValue &value) {
    if (!value.isObject()) return false;
    const auto view = value.toObject();
    const auto revision = view.value("revision");
    if (view.value("provider").toString() != m_provider || view.value("settingsNs").toString().isEmpty()
        || !view.value("settingsPath").isArray() || view.value("origin").toString().isEmpty()
        || view.value("subject").toString().isEmpty() || view.value("snapshot").toString().isEmpty()
        || !revision.isDouble() || !std::isfinite(revision.toDouble()) || revision.toDouble() < 0
        || revision.toDouble() > 9007199254740991.0 || std::floor(revision.toDouble()) != revision.toDouble()
        || !view.value("modelsPresent").isBool() || !view.value("models").isArray()) return false;
    for (const auto &row : view.value("models").toArray()) {
        if (!row.isObject() || row.toObject().value("id").toString().trimmed().isEmpty()) return false;
    }
    m_view = view;
    m_json = QString::fromUtf8(QJsonDocument(view.value("models").toArray()).toJson(QJsonDocument::Indented));
    return true;
}

QJsonObject CatalogMetadataSettings::version() const {
    QJsonObject result;
    for (const auto &key : {"provider", "subject", "revision", "snapshot"}) result.insert(key, m_view.value(key));
    if (m_view.value("discoveryTokens").isObject()) result.insert("discoveryTokens", m_view.value("discoveryTokens"));
    return result;
}

void CatalogMetadataSettings::reject(const QString &error) {
    // Keep a failed editor draft in QML, but retire its write token. Never repeat a refused write.
    m_view = {};
    m_busy = false;
    const auto code = error.section(QLatin1Char(':'), 0, 0);
    if (error.isEmpty() || code == QStringLiteral("catalog/save-unconfirmed"))
        m_status = tr("未能确认保存结果，配置可能已写入。请先重新读取目录，不会自动重试。");
    else if (code == QStringLiteral("catalog/conflict") || code == QStringLiteral("settings/conflict"))
        m_status = tr("目录版本已过期，未保存。请重新读取后再编辑。");
    else if (code == QStringLiteral("catalog/subject-changed") || code.startsWith(QStringLiteral("remote-access/denied")))
        m_status = tr("当前主体无权执行此目录操作。请核对连接并重新读取。");
    else m_status = tr("目录操作未获确认：%1。请重新读取。").arg(error);
    emit changed();
}

void CatalogMetadataSettings::discover() {
    if (!ready() || m_busy || !current(m_generation)) return;
    const auto generation = m_generation;
    const auto request = version();
    m_busy = true;
    m_status = tr("正在通过官方提供者发现目录；不会自动保存…");
    emit changed();
    m_transport->rpc("catalogMetadata/discover", {{"request", request}}, this,
        [this, generation](QJsonValue value, const QString &error) {
            if (!current(generation)) return;
            m_busy = false;
            if (!error.isEmpty() || !adopt(value)) { reject(error); return; }
            m_status = value.toObject().value("models").toArray().isEmpty()
                ? tr("官方发现返回空目录；原有设置未变。保存空目录需要明确确认。")
                : tr("已发现候选元数据，尚未保存。请核对后提交；报价须同时保留币种、分母和来源。");
            emit changed();
            emit loaded();
        });
}

void CatalogMetadataSettings::save(const QString &json) {
    if (!ready() || m_busy || !current(m_generation)) return;
    QJsonParseError parseError;
    const auto document = QJsonDocument::fromJson(json.toUtf8(), &parseError);
    if (parseError.error != QJsonParseError::NoError || !document.isArray()) {
        m_status = tr("目录必须是 JSON 数组；未知字段应省略，不能用猜测值或 null 代替。");
        emit changed();
        emit saveFinished();
        return;
    }
    auto request = version();
    request.insert("models", document.array());
    const auto generation = m_generation;
    m_busy = true;
    m_status = tr("正在提交目录；宿主将核验设置权限、主体和修订…");
    emit changed();
    m_transport->rpc("catalogMetadata/save", {{"request", request}}, this,
        [this, generation](QJsonValue value, const QString &error) {
            if (!current(generation)) return;
            m_busy = false;
            if (!error.isEmpty() || !adopt(value)) reject(error);
            else {
                m_status = tr("官方设置已保存并读回目录。只修改此提供者的模型行；未知字段未补猜。");
                emit changed();
                emit loaded();
            }
            emit saveFinished();
        });
}
