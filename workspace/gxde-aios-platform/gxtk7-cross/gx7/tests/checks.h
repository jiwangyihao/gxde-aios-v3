#pragma once

#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonObject>
#include <QQmlAbstractUrlInterceptor>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QtTest/QTest>

#include <functional>
#include <memory>
#include <stdexcept>

namespace gx7test {

struct Failure : std::runtime_error {
    explicit Failure(const QString &message) : std::runtime_error(message.toStdString()) {}
};

struct Report {
    QJsonObject data;
    QJsonArray checks;
    bool failed = false;
    QString evidenceFile;

    void record(const QString &name, const QString &status, const QString &detail,
                QJsonObject observations = {})
    {
        observations.insert("name", name);
        observations.insert("status", status);
        observations.insert("detail", detail);
        checks.append(observations);
        failed |= status == "fail";
    }

    void require(bool condition, const QString &name, const QString &detail,
                 QJsonObject observations = {})
    {
        record(name, condition ? "pass" : "fail", detail, observations);
        if (!condition)
            throw Failure(name + ": " + detail);
    }
};

inline bool eventually(const std::function<bool()> &condition, int timeout = 2500)
{
    QElapsedTimer timer;
    timer.start();
    while (!condition()) {
        if (timer.elapsed() >= timeout)
            return false;
        QTest::qWait(10);
    }
    return true;
}

inline QString componentErrors(const QQmlComponent &component)
{
    QStringList messages;
    for (const auto &error : component.errors())
        messages.append(error.toString());
    return messages.join('\n');
}

inline std::unique_ptr<QObject> create(QQmlEngine &engine, const QByteArray &source,
                                       const QString &name, Report &report)
{
    QQmlComponent component(&engine);
    component.setData(source, QUrl("qrc:/gx7/tests/" + name + ".qml"));
    eventually([&] { return component.status() != QQmlComponent::Loading; });
    report.require(component.isReady(), "compile-" + name, componentErrors(component));
    std::unique_ptr<QObject> object(component.create());
    report.require(bool(object), "instantiate-" + name, componentErrors(component));
    return object;
}

// Observational only: never redirects an import or supplies replacement QML.
class ImportTrace final : public QQmlAbstractUrlInterceptor {
public:
    QJsonArray urls;
    QUrl intercept(const QUrl &url, DataType type) override
    {
        if (url.toString().contains("QtQuick/Controls/Gxde")) {
            const QJsonObject entry{{"url", url.toString()}, {"kind", int(type)}};
            if (!urls.contains(entry))
                urls.append(entry);
        }
        return url;
    }
};

void inventory(QQmlEngine &engine, const QString &qmlRoot, Report &report);
void exercise(QQmlEngine &engine, const QString &settingsFile, Report &report,
              bool probeEffects, bool interactive);

} // namespace gx7test
