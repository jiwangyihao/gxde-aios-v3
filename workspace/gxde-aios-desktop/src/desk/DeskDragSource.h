#pragma once

#include <QPointer>
#include <QQuickItem>

#include "DeskStore.h"

class DeskDragSource : public QQuickItem
{
    Q_OBJECT
    Q_PROPERTY(DeskStore *store READ store WRITE setStore NOTIFY storeChanged)
    Q_PROPERTY(QString itemId READ itemId WRITE setItemId NOTIFY itemIdChanged)
    Q_PROPERTY(bool dragging READ dragging NOTIFY draggingChanged)

public:
    explicit DeskDragSource(QQuickItem *parent = nullptr);
    DeskStore *store() const { return m_store; }
    void setStore(DeskStore *store);
    QString itemId() const { return m_itemId; }
    void setItemId(const QString &id);
    bool dragging() const { return m_dragging; }

signals:
    void storeChanged();
    void itemIdChanged();
    void draggingChanged();
    void clicked();
    void dragStarted();
    void dragFinished(bool confirmedExternal); // false also covers unconfirmed delivery.

protected:
    void mousePressEvent(QMouseEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void mouseUngrabEvent() override;

private:
    void startNativeDrag();
    void executeNativeDrag();
    QPointer<DeskStore> m_store;
    QString m_itemId;
    QPointF m_pressPosition;
    bool m_pressed = false;
    bool m_preparing = false;
    bool m_dragging = false;
};
