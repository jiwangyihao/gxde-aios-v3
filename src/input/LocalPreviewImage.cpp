#include "LocalPreviewImage.h"
#include <QBuffer>
#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QImageReader>
#include <QMimeDatabase>
#include <QPainter>
#include <QUrl>

void LocalPreviewImage::setAttachment(const QVariantMap &item) {
    if (m_attachment == item) return;
    m_attachment = item;
    m_pixels = {};
    m_details.clear();
    if (!item.isEmpty()) readLocal();
    emit changed();
    update();
}

void LocalPreviewImage::readLocal() {
    const auto &a = m_attachment;
    if (a.contains("available") && !a.value("available").toBool()) {
        m_details = tr("原件不可用；暂存记录和草稿没有删除。"); return;
    }
    if (a.value("kind") == "text" || a.value("kind") == "link" ||
        (a.contains("text") && !a.contains("url") && !a.contains("data"))) return;
    const auto url = a.value("url").toUrl();
    const QFileInfo info(url.toLocalFile());
    QString mime = a.value("mime").toString();
    if (mime.isEmpty() && url.isLocalFile()) mime = QMimeDatabase().mimeTypeForFile(info, QMimeDatabase::MatchExtension).name();
    if (!mime.startsWith("image/")) { m_details = tr("%1 · 仅显示文件信息，不执行或打开文件内容。").arg(mime); return; }
    // Restrict the decoder before presenting untrusted input (not SVG, documents or URLs).
    QByteArray format;
    if (mime == "image/png") format = "png";
    else if (mime == "image/jpeg") format = "jpeg";
    else if (mime == "image/gif") format = "gif";
    else if (mime == "image/webp") format = "webp";
    else { m_details = tr("此类型不支持本地位图预览：%1。原件仍保留。").arg(mime); return; }
    constexpr qsizetype limit = 20 * 1024 * 1024;
    QByteArray bytes;
    if (a.contains("data")) bytes = a.value("data").toByteArray();
    else {
        if (!url.isLocalFile() || !url.host().isEmpty() || !info.isFile()) { m_details = tr("找不到可预览的本地原件。"); return; }
        QFile file(info.absoluteFilePath());
        if (!file.open(QIODevice::ReadOnly)) { m_details = tr("无法读取原件：%1").arg(file.errorString()); return; }
        if (file.size() > limit) { m_details = tr("图像大于 20 MiB，本地预览未读取原件。"); return; }
        bytes = file.read(limit + 1);
        if (file.error() != QFileDevice::NoError) { m_details = tr("原件读取失败：%1").arg(file.errorString()); return; }
    }
    if (bytes.isEmpty() || bytes.size() > limit) { m_details = tr("原件为空或超过 20 MiB 预览限制。"); return; }
    const auto wanted = a.value("sha256").toByteArray();
    if (!wanted.isEmpty() && (bytes.size() != a.value("size").toLongLong() ||
        QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex() != wanted)) {
        m_details = tr("原件大小或摘要已改变，未用其他文件替代。"); return;
    }
    QBuffer input(&bytes); input.open(QIODevice::ReadOnly);
    QImageReader reader(&input, format);
    reader.setAutoDetectImageFormat(false); reader.setAutoTransform(true);
    const auto size = reader.size();
    if (!size.isValid() || size.isEmpty() || qint64(size.width()) * size.height() > 64LL * 1024 * 1024) {
        m_details = tr("图像无效或尺寸超过安全预览限制。"); return;
    }
    if (size.width() > 1280 || size.height() > 900) reader.setScaledSize(size.scaled(1280,900,Qt::KeepAspectRatio));
    m_pixels = reader.read();
    if (m_pixels.isNull()) { m_details = tr("无法解码图像原件：%1").arg(reader.errorString()); return; }
    m_details = tr("%1 × %2 · %3 · %4 字节").arg(size.width()).arg(size.height()).arg(mime).arg(bytes.size());
}

void LocalPreviewImage::paint(QPainter *painter) {
    if (!ready()) return;
    const auto scaled = QSizeF(m_pixels.size()).scaled(boundingRect().size(), Qt::KeepAspectRatio);
    QRectF target(QPointF{}, scaled); target.moveCenter(boundingRect().center());
    painter->save(); painter->setClipRect(target);
    painter->fillRect(target, QColor(237,237,237));
    constexpr int tile=12;
    for (int y=0; y<target.height(); y+=tile)
        for(int x=(y/tile % 2)*tile; x<target.width(); x+=2*tile)
            painter->fillRect(QRectF(target.x()+x,target.y()+y,tile,tile), QColor(204,204,204));
    painter->setRenderHint(QPainter::SmoothPixmapTransform, target.width() < m_pixels.width());
    painter->drawImage(target, m_pixels); painter->restore();
}
