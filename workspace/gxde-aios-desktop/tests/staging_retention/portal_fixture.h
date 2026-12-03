#pragma once
#include "../PortalServiceFixture.h"
#include "extensions/ExtensionHost.h"
#include "platform/PlatformBridge.h"
#include <QQmlApplicationEngine>
#include <QQuickItem>
#include <QQuickWindow>

class PortalFixture {
public:
    explicit PortalFixture(const QString &directory);
    PortalTestStore store;
    const QString storageDirectory; // Service-owned index and blobs, never desk.json or delivery views.
    QQuickWindow *window=nullptr;
    QString error;
    bool open();
    QQuickItem *item(const QString &name) const;
    bool click(const QString &name);
    bool paste(QMimeData *mime); // The shortcut was handled, including a visible rejection.
    bool cleanMissing();
    QStringList ids() const;
private:
    PlatformBridge platform;
    ExtensionHost extensions;
    QQmlApplicationEngine engine;
};
