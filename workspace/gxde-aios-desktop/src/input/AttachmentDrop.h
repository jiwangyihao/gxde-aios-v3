#pragma once

#include <QJSValue>
#include <QQuickItem>
#include <QVariantList>
class QMimeData;

class AttachmentDrop : public QQuickItem {
    Q_OBJECT
    Q_PROPERTY(QString ignoredFormat MEMBER m_ignoredFormat)
    Q_PROPERTY(QJSValue dragFilter READ dragFilter WRITE setDragFilter)
    Q_PROPERTY(QJSValue dropHandler READ dropHandler WRITE setDropHandler)
    Q_PROPERTY(bool snapshotImages MEMBER m_snapshotImages)
    Q_PROPERTY(bool inferMimeFromName MEMBER m_inferMimeFromName)
public:
    explicit AttachmentDrop(QQuickItem *parent = nullptr);
    QJSValue dragFilter() const { return m_dragFilter; }
    void setDragFilter(const QJSValue &filter) { m_dragFilter = filter; }
    QJSValue dropHandler() const { return m_dropHandler; }
    void setDropHandler(const QJSValue &handler) { m_dropHandler = handler; }
    Q_INVOKABLE void paste();
    static QVariantList collect(const QMimeData &mime, QString &error, bool snapshotImages = false, bool inferMimeFromName = true);
signals:
    void received(const QVariantList &items);
    void rejected(const QString &reason);
    void dragExited();
protected:
    void dragEnterEvent(QDragEnterEvent *event) override;
    void dragMoveEvent(QDragMoveEvent *event) override;
    void dragLeaveEvent(QDragLeaveEvent *event) override;
    void dropEvent(QDropEvent *event) override;
private:
    bool filter(QDropEvent *event, const QString &phase);
    bool take(const QMimeData *data);
    QString m_ignoredFormat;
    QJSValue m_dragFilter, m_dropHandler;
    bool m_snapshotImages = false;
    bool m_inferMimeFromName = true;
    bool m_dragActive = false;
};
