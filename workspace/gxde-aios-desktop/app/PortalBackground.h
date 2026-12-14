#pragma once

#include <QtQuick/private/qquickrectangle_p.h>
#include <QtQml/qqmlregistration.h>

// The Portal's full-window background, including its automatic-opening border.
class PortalBackground : public QQuickRectangle {
    Q_OBJECT
    QML_ELEMENT

public:
    using QQuickRectangle::QQuickRectangle;

protected:
    QSGNode *updatePaintNode(QSGNode *old, UpdatePaintNodeData *data) override;
};
