#pragma once

#include <QImage>
#include <QQuickPaintedItem>
#include <QVariantMap>

// Paints a bounded raster decoded from a local attachment. It neither resolves
// network URLs nor manufactures a new attachment from the displayed pixels.
class LocalPreviewImage : public QQuickPaintedItem {
    Q_OBJECT
    Q_PROPERTY(QVariantMap attachment READ attachment WRITE setAttachment NOTIFY changed)
    Q_PROPERTY(bool ready READ ready NOTIFY changed)
    Q_PROPERTY(QString details READ details NOTIFY changed)
public:
    explicit LocalPreviewImage(QQuickItem *parent = nullptr) : QQuickPaintedItem(parent) {}
    QVariantMap attachment() const { return m_attachment; }
    void setAttachment(const QVariantMap &item);
    bool ready() const { return !m_pixels.isNull(); }
    QString details() const { return m_details; }
    void paint(QPainter *painter) override;
signals:
    void changed();
private:
    void readLocal();
    QVariantMap m_attachment;
    QImage m_pixels;
    QString m_details;
};
