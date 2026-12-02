#include "RemoteQrCode.h"
#include <QPainter>
#include <cmath>

RemoteQrCode::RemoteQrCode(QQuickItem *parent) : QQuickPaintedItem(parent)
{
    setImplicitWidth(288);
    setImplicitHeight(288);
    setAntialiasing(false);
    setOpaquePainting(true);
    setFillColor(Qt::white);
}

void RemoteQrCode::setRemote(RemoteController *remote)
{
    if (m_remote == remote)
        return;
    if (m_remote)
        disconnect(m_remote, nullptr, this, nullptr);
    m_remote = remote;
    if (remote) {
        connect(remote, &RemoteController::qrChanged, this, [this] { update(); });
        connect(remote, &QObject::destroyed, this, [this] {
            m_remote.clear();
            update();
            emit remoteChanged();
        });
    }
    update();
    emit remoteChanged();
}

void RemoteQrCode::paint(QPainter *painter)
{
    painter->fillRect(boundingRect(), Qt::white);
    if (!m_remote || m_remote->qrImage().isNull())
        return;
    const QImage &image = m_remote->qrImage();
    const int scale = int(std::floor(qMin(width(), height()) / image.width()));
    if (scale < 1)
        return; // Never interpolate an unreadable fractional-module QR.
    const int side = image.width() * scale;
    const QRect rect(int((width() - side) / 2), int((height() - side) / 2), side, side);
    painter->setRenderHint(QPainter::SmoothPixmapTransform, false);
    painter->drawImage(rect, image);
}
