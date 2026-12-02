#pragma once

#include <QObject>
#include <QString>

class ChatEngine;
class ExtensionHost;

// Runtime facts only. A build/contract pin is not the connected host's release.
class AboutInfo final : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString appVersion READ appVersion CONSTANT)
    Q_PROPERTY(QString qtRuntimeVersion READ qtRuntimeVersion CONSTANT)
    Q_PROPERTY(bool dshConnected READ dshConnected NOTIFY runtimeChanged)
    Q_PROPERTY(QString bridgeVersion READ bridgeVersion NOTIFY runtimeChanged)
public:
    explicit AboutInfo(ChatEngine *engine, ExtensionHost *extensions, QObject *parent = nullptr);
    static QString applicationRelease();
    QString appVersion() const { return applicationRelease(); }
    QString qtRuntimeVersion() const;
    bool dshConnected() const { return m_dshConnected; }
    QString bridgeVersion() const { return m_bridgeVersion; }

signals:
    void runtimeChanged();

private:
    bool m_dshConnected = false;
    QString m_bridgeVersion;
};
