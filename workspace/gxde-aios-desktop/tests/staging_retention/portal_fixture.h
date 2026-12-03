#pragma once
#include "desk/DeskStore.h"
#include "extensions/ExtensionHost.h"
#include "platform/PlatformBridge.h"
#include <QQmlApplicationEngine>
#include <QQuickItem>
#include <QQuickWindow>

class PortalFixture {
public:
    explicit PortalFixture(const QString &directory);
    DeskStore store;
    const QString storageDirectory; // Exact manifest directory, not the preference root.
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
