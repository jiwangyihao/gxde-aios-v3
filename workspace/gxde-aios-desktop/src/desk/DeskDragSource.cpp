#include "DeskDragSource.h"
#ifdef GXDE_DESKTOP_WINDOW_GRID
#include <gxde_portal/window_grid_session.h>
#endif

#include <QDrag>
#include <QFontMetricsF>
#include <QGuiApplication>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>
#include <QPalette>
#include <QStyleHints>
#include <QQuickWindow>
#include <QTextLayout>
#include <QtMath>

#include "DeskDragReceipt_p.h"

namespace {
QPixmap textDragPixmap(QStringView original, qreal deviceScale)
{
    // Bound shaping as well as the image allocation; the full MIME data is never elided.
    constexpr int maxUnits = 512, maxLines = 3, textWidth = 280, padX = 12, padY = 8;
    qsizetype count = qMin<qsizetype>(original.size(), maxUnits);
    const bool cutPrefix = count < original.size();
    if (cutPrefix && original[count - 1].isHighSurrogate() && original[count].isLowSurrogate())
        --count;
    QString excerpt = original.first(count).toString();
    excerpt.replace(QStringLiteral("\r\n"), QStringLiteral("\n"));
    excerpt.replace(u'\r', QChar::LineSeparator).replace(u'\n', QChar::LineSeparator)
           .replace(QChar::ParagraphSeparator, QChar::LineSeparator);
    if (!cutPrefix && excerpt.size() > 1 && excerpt.endsWith(QChar::LineSeparator))
        excerpt.chop(1); // Do not spend a line on a final terminator.

    QFont font = QGuiApplication::font();
    if (font.pixelSize() > 0)
        font.setPixelSize(qBound(15, font.pixelSize(), 24));
    else
        font.setPointSizeF(qBound<qreal>(11, font.pointSizeF(), 18));
    const QFontMetricsF metrics(font);
    QTextOption option(Qt::AlignLeft | Qt::AlignAbsolute);
    option.setWrapMode(QTextOption::WrapAtWordBoundaryOrAnywhere);
    option.setTabStopDistance(4 * metrics.horizontalAdvance(u' '));
    option.setFlags(QTextOption::IncludeTrailingSpaces);
    if (QStringView(excerpt).trimmed().isEmpty())
        option.setFlags(option.flags() | QTextOption::ShowTabsAndSpaces | QTextOption::ShowLineAndParagraphSeparators);
    QTextLayout layout(excerpt, font);
    layout.setTextOption(option);
    layout.beginLayout();
    qreal width = 1, height = 0;
    int end = 0;
    for (int i = 0; i < maxLines; ++i) {
        auto line = layout.createLine();
        if (!line.isValid()) break;
        line.setLineWidth(textWidth);
        line.setPosition(QPointF(0, height));
        width = qMax(width, line.naturalTextWidth());
        height += qCeil(line.height());
        end = line.textStart() + line.textLength();
    }
    layout.endLayout();
    const bool more = cutPrefix || end < excerpt.size();
    if (more) width = qMax(width, metrics.horizontalAdvance(QChar(0x2026)));
    const QSize size(2 * padX + qCeil(qMin<qreal>(width, textWidth)),
                     2 * padY + qCeil(height + (more ? metrics.height() : 0)));
    const qreal scale = qMin<qreal>(deviceScale, 4);
    QPixmap pixmap(qCeil(size.width() * scale), qCeil(size.height() * scale));
    pixmap.setDevicePixelRatio(scale);
    pixmap.fill(Qt::transparent);
    QPainter painter(&pixmap);
    painter.setRenderHints(QPainter::Antialiasing | QPainter::TextAntialiasing);
    const auto palette = QGuiApplication::palette();
    painter.setPen(palette.color(QPalette::Mid));
    painter.setBrush(palette.color(QPalette::Base));
    painter.drawRoundedRect(QRectF(0.5, 0.5, size.width() - 1, size.height() - 1), 6, 6);
    painter.setPen(palette.color(QPalette::Text));
    painter.setFont(font);
    layout.draw(&painter, QPointF(padX, padY));
    if (more)
        painter.drawText(QPointF(padX, padY + height + metrics.ascent()), QStringLiteral("…"));
    painter.end();
    return pixmap;
}
} // namespace

DeskDragSource::DeskDragSource(QQuickItem *parent)
    : QQuickItem(parent)
{
    setAcceptedMouseButtons(Qt::LeftButton);
}

void DeskDragSource::setStore(DeskStore *store)
{
    if (m_store == store)
        return;
    m_store = store;
    emit storeChanged();
}

void DeskDragSource::setItemId(const QString &id)
{
    if (m_itemId == id)
        return;
    m_itemId = id;
    emit itemIdChanged();
}

void DeskDragSource::mousePressEvent(QMouseEvent *event)
{
    m_pressed = event->button() == Qt::LeftButton && m_store && !m_itemId.isEmpty();
    m_pressPosition = event->position();
    event->setAccepted(m_pressed);
}

void DeskDragSource::mouseMoveEvent(QMouseEvent *event)
{
    if (!m_pressed || m_dragging || m_preparing) {
        event->ignore();
        return;
    }
    event->accept();
    if ((event->position() - m_pressPosition).manhattanLength()
        < QGuiApplication::styleHints()->startDragDistance())
        return;
    m_pressed = false;
    setKeepMouseGrab(true);
    startNativeDrag();
}

void DeskDragSource::mouseReleaseEvent(QMouseEvent *event)
{
    const bool click = m_pressed;
    m_pressed = false;
    setKeepMouseGrab(false);
    event->accept();
    if (click)
        emit clicked();
}

void DeskDragSource::mouseUngrabEvent()
{
    m_pressed = false;
    setKeepMouseGrab(false);
}

void DeskDragSource::startNativeDrag()
{
    if (!m_store || !window() || m_preparing) return;
    m_preparing = true;
    const auto id = m_itemId;
    QPointer<DeskDragSource> alive(this);
    m_store->prepareItem(id, [alive, id](bool ok) {
        if (!alive) return;
        alive->m_preparing = false;
        // Qt Quick synthesizes presses for touch without setting global mouse buttons.
        // Release and ungrab revoke this gesture while preparation is pending.
        if (!ok || alive->m_itemId != id || !alive->keepMouseGrab()) {
            alive->setKeepMouseGrab(false);
            return;
        }
        alive->executeNativeDrag();
    });
}

void DeskDragSource::executeNativeDrag()
{
    QPointer<DeskStore> store = m_store;
    QPointer<DeskDragSource> alive(this);
    if (!store || !window())
        return;
    auto offer = store->beginDrag(m_itemId);
    if (!offer.mime)
        return;
    // A list reorder can destroy this delegate during QDrag's nested event loop.
    // Keep the native drag alive independently of the visual item.
    QPointer<QDrag> drag = new QDrag(window());
    drag->setMimeData(offer.mime.release());
    if (!offer.previewText.isEmpty()) {
        drag->setPixmap(textDragPixmap(offer.previewText, window()->devicePixelRatio()));
        drag->setHotSpot(QPoint(-8, -8)); // Keep the text beside, not underneath, the pointer.
    }
    auto formats = drag->mimeData()->formats();
    formats.removeAll(DeskStore::dragMimeType());
    formats.removeAll(QStringLiteral("application/x-qt-image"));
    if (offer.previewText.isEmpty()) {
        formats.removeAll(QStringLiteral("text/plain")); // Not evidence of file transfer.
    } else {
        formats.append(QStringLiteral("UTF8_STRING"));
        formats.append(QStringLiteral("text/plain;charset=utf-8"));
    }
    auto *receipt = DeskDragReceipt::begin(window(), offer.token, formats,
        [store, alive, token = offer.token](DeskStore::DragDelivery delivery) {
            if (store) store->completeDrag(token, delivery);
            if (alive) emit alive->dragFinished(delivery == DeskStore::DragDelivery::ConfirmedExternal);
        });
    m_dragging = true;
    emit draggingChanged();
    if (alive)
        emit dragStarted();
    // Removing a staging record must not let a target move or delete the source file.
    // Qt owns completion cleanup: native receivers may request MIME data after exec() returns.
    Qt::DropAction result = Qt::IgnoreAction;
    if (alive && drag) {
#ifdef GXDE_DESKTOP_WINDOW_GRID
        result = gxde::platform::execWindowGridDrag(*drag, Qt::CopyAction | Qt::LinkAction, Qt::CopyAction);
#else
        result = drag->exec(Qt::CopyAction | Qt::LinkAction, Qt::CopyAction);
#endif
    } else if (drag)
        drag->deleteLater();
    // Ignore and in-process targets veto consumption; a negotiated Copy does not confirm it.
    receipt->returned(result, drag && drag->target());
    if (!alive)
        return;
    m_dragging = false;
    setKeepMouseGrab(false);
    emit draggingChanged();
}
