#pragma once

#include <QJsonObject>
#include <QObject>
#include <QPointer>
#include <QVariantList>

class DshTransport;

class CatalogMetadataSettings final : public QObject {
    Q_OBJECT
    Q_PROPERTY(QVariantList providers READ providers NOTIFY changed)
    Q_PROPERTY(int selectedIndex READ selectedIndex NOTIFY changed)
    Q_PROPERTY(QString provider READ provider NOTIFY changed)
    Q_PROPERTY(QString origin READ origin NOTIFY changed)
    Q_PROPERTY(QString revision READ revision NOTIFY changed)
    Q_PROPERTY(QString modelsJson READ modelsJson NOTIFY changed)
    Q_PROPERTY(bool modelsPresent READ modelsPresent NOTIFY changed)
    Q_PROPERTY(bool ready READ ready NOTIFY changed)
    Q_PROPERTY(bool busy READ busy NOTIFY changed)
    Q_PROPERTY(QString statusText READ statusText NOTIFY changed)
public:
    explicit CatalogMetadataSettings(DshTransport *transport, QObject *parent = nullptr);
    QVariantList providers() const { return m_providers; }
    int selectedIndex() const { return m_selected; }
    QString provider() const { return m_provider; }
    QString origin() const { return m_view.value("origin").toString(); }
    QString revision() const;
    QString modelsJson() const { return m_json; }
    bool modelsPresent() const { return m_view.value("modelsPresent").toBool(); }
    bool ready() const { return !m_view.isEmpty(); }
    bool busy() const { return m_busy; }
    QString statusText() const { return m_status; }
    Q_INVOKABLE void open(const QString &provider);
    Q_INVOKABLE void close();
    Q_INVOKABLE void refresh();
    Q_INVOKABLE void select(int index);
    Q_INVOKABLE void discover();
    Q_INVOKABLE void save(const QString &json);
signals:
    void changed();
    void loaded();
    void saveFinished();
private:
    bool current(quint64 generation) const;
    bool adopt(const QJsonValue &value);
    QJsonObject version() const;
    void resetHost();
    void invalidate();
    void reject(const QString &error);
    QPointer<DshTransport> m_transport;
    QString m_provider, m_json, m_status;
    QJsonObject m_view;
    QVariantList m_providers;
    int m_selected = -1;
    quint64 m_generation = 0;
    bool m_open = false;
    bool m_busy = false;
};
