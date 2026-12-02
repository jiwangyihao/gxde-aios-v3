#pragma once

#include <QPointer>
#include <QQuickPaintedItem>
#include "RemoteController.h"

// A native raster item, not an image URL/provider: scan secrets never enter a
// file, clipboard, QML string, browser, image cache key, or external renderer.
class RemoteQrCode : public QQuickPaintedItem {
    Q_OBJECT
    Q_PROPERTY(RemoteController *remote READ remote WRITE setRemote NOTIFY remoteChanged)
public:
    explicit RemoteQrCode(QQuickItem *parent = nullptr);
    RemoteController *remote() const { return m_remote; }
    void setRemote(RemoteController *remote);
    void paint(QPainter *painter) override;
signals:
    void remoteChanged();
private:
    QPointer<RemoteController> m_remote;
};
