#include "AttachmentDrop.h"
#include "SelectedFilePolicy.h"
#include "platform/DesktopServices.h"
#include <QBuffer>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QJSEngine>
#include <QMimeData>
#include <QMimeDatabase>
#include <QPixmap>
#include <QStringDecoder>
#include <QStringTokenizer>
#include <QtQml>

namespace {
constexpr qint64 maximumImageBytes = 20 * 1024 * 1024;

bool plainTextFormat(const QString &format) {
    const QStringView view(format);
    const auto separator = view.indexOf(u';');
    const auto name = separator < 0 ? view : view.first(separator);
    return name.trimmed().compare(u"text/plain", Qt::CaseInsensitive) == 0;
}
QString explicitPlainText(const QMimeData &mime, QString &error) {
    if (mime.hasFormat(QStringLiteral("text/plain"))) return mime.text();
    for (const auto &format : mime.formats()) {
        if (!plainTextFormat(format)) continue;
        QByteArray charset = QByteArrayLiteral("UTF-8");
        for (const auto parameter : QStringView(format).tokenize(u';')) {
            const auto equals = parameter.indexOf(u'=');
            if (equals < 0 || parameter.first(equals).trimmed().compare(u"charset", Qt::CaseInsensitive) != 0) continue;
            auto value = parameter.sliced(equals + 1).trimmed();
            if (value.size() >= 2 && value.front() == u'"' && value.back() == u'"') value = value.sliced(1, value.size() - 2);
            charset = value.toLatin1();
        }
        QStringDecoder decoder(charset.constData(),
            QStringConverter::Flag::Stateless | QStringConverter::Flag::ConvertInitialBom);
        if (!decoder.isValid()) {
            error = AttachmentDrop::tr("不支持所投递纯文本的字符编码；未接收任何项目。");
            return {};
        }
        const QString text = decoder.decode(mime.data(format));
        if (decoder.hasError()) {
            error = AttachmentDrop::tr("无法完整解码所投递的纯文本；未接收任何项目。");
            return {};
        }
        return text;
    }
    return {}; // Never synthesize text from the URI-list alternative.
}

bool canTake(const QMimeData &mime, const QString &ignoredFormat) {
    if (!ignoredFormat.isEmpty() && mime.hasFormat(ignoredFormat)) return false;
    if (mime.hasUrls() || mime.hasImage() || mime.hasText()) return true;
    for (const QString &format : mime.formats())
        if (format.startsWith("image/") || plainTextFormat(format)) return true;
    return false;
}
void ignoreDrop(QDropEvent *event) {
    event->setDropAction(Qt::IgnoreAction);
    event->ignore();
}
void acceptCopy(QDropEvent *event) {
    // The source still owns its files. Accepting Move here could delete them.
    if (!event->possibleActions().testFlag(Qt::CopyAction)) { ignoreDrop(event); return; }
    event->setDropAction(Qt::CopyAction);
    event->accept();
}
}
AttachmentDrop::AttachmentDrop(QQuickItem *parent) : QQuickItem(parent) { setFlag(ItemAcceptsDrops); }
bool AttachmentDrop::filter(QDropEvent *event, const QString &phase) {
    if (!isEnabled() || !event->possibleActions().testFlag(Qt::CopyAction)
        || !canTake(*event->mimeData(), m_ignoredFormat)) return false;
    if (!m_dragFilter.isCallable()) return true;
    const auto point = event->position();
    const auto result = m_dragFilter.call({point.x(), point.y(), phase});
    return result.isBool() && result.toBool();
}
void AttachmentDrop::dragEnterEvent(QDragEnterEvent *e) {
    m_dragActive = filter(e, QStringLiteral("enter"));
    if (m_dragActive) acceptCopy(e); else ignoreDrop(e);
}
void AttachmentDrop::dragMoveEvent(QDragMoveEvent *e) {
    if (filter(e, QStringLiteral("move"))) {
        acceptCopy(e);
    } else {
        ignoreDrop(e);
        // Keep the already-entered routing item, but advertise no allowed
        // action. Releasing a stale row must not rediscover blank underneath.
        if (m_dragActive && m_dragFilter.isCallable()) e->accept();
    }
}
void AttachmentDrop::dragLeaveEvent(QDragLeaveEvent *e) {
    m_dragActive = false;
    emit dragExited();
    e->accept();
}
void AttachmentDrop::dropEvent(QDropEvent *e) {
    if (!filter(e, QStringLiteral("drop"))) {
        ignoreDrop(e);
        emit rejected(tr("此位置或会话无法接收投递；原件仍在来源，未创建会话或发送消息。"));
    } else if (take(e->mimeData())) {
        acceptCopy(e);
    } else {
        ignoreDrop(e);
    }
    m_dragActive = false;
    emit dragExited();
}
void AttachmentDrop::paste() { take(desktopServices().clipboard()); }
bool AttachmentDrop::take(const QMimeData *data) {
    QString error;
    auto items = data ? collect(*data, error, m_snapshotImages, m_inferMimeFromName) : QVariantList{};
    if (!error.isEmpty()) { emit rejected(error); return false; }
    if (items.isEmpty()) {
        if (error.isEmpty()) emit rejected(tr("没有可用的文本、图像或文件"));
        return false;
    }
    if (m_dropHandler.isCallable()) {
        auto *engine = qjsEngine(this);
        const auto result = engine ? m_dropHandler.call({engine->toScriptValue(items)}) : QJSValue();
        if (!result.isBool() || !result.toBool()) {
            // A handler may reject with this operation's precise reason. False
            // (and invalid return types) keep the default rejection for other targets.
            const QString reason = result.isString() ? result.toString() : QString();
            emit rejected(reason.isEmpty() ? tr("目标已改变或无法接收投递；原件仍在来源，未发送消息。") : reason);
            return false;
        }
        return true;
    }
    emit received(items);
    return true;
}
QVariantList AttachmentDrop::collect(const QMimeData &mime, QString &error, bool snapshotImages, bool inferMimeFromName) {
    error.clear();
    QVariantList items;
    QStringList urls;
    bool hasImageFile = false;
    QList<qsizetype> imageFiles;
    const QMimeDatabase database;
    for (const QUrl &url : mime.urls()) {
        urls << url.toString();
        if (url.isLocalFile()) {
            const QFileInfo info(url.toLocalFile());
            if (!info.isFile() || !info.isReadable()) {
                error = tr("无法使用文件：%1").arg(info.fileName()); continue;
            }
            const QString detected = database.mimeTypeForFile(info, QMimeDatabase::MatchContent).name();
            // Image content must retain the image safeguards, even under a
            // misleading suffix. Ordinary files get only their declared type:
            // readable bytes alone must not authorize inline text projection.
            const QString type = detected.startsWith(QStringLiteral("image/"))
                ? detected : inferMimeFromName ? SelectedFilePolicy::mimeForLocalName(info.fileName()) : QString();
            const bool imageFile = type.startsWith(QStringLiteral("image/"));
            if (imageFile && info.size() > maximumImageBytes) {
                error = tr("图像限制为每张 20 MiB；未读取、缩放或截断原件：%1").arg(info.fileName());
                return {};
            }
            hasImageFile = hasImageFile || imageFile;
            QVariantMap item{{"url", url.toString(QUrl::FullyEncoded)}, {"name", info.fileName()}, {"mime", type}};
            if (snapshotImages && imageFile) {
                QFile file(info.filePath());
                if (!file.open(QIODevice::ReadOnly)) {
                    error = tr("无法完整复制图像原件：%1").arg(info.fileName());
                    return {};
                }
                const auto bytes = file.read(maximumImageBytes + 1);
                if (file.error() != QFile::NoError || bytes.size() != info.size()
                    || file.size() != info.size() || bytes.size() > maximumImageBytes) {
                    error = tr("图像原件无法完整复制或已改变：%1").arg(info.fileName());
                    return {};
                }
                // Keep the encoded source identity, but send/recover the captured
                // bytes even if the source is later removed or replaced.
                item.insert(QStringLiteral("sourceUrl"), item.take(QStringLiteral("url")));
                item.insert(QStringLiteral("data"), bytes);
                item.insert(QStringLiteral("size"), bytes.size());
                imageFiles.append(items.size());
            }
            items << item;
        } else if (url.isValid() && (url.scheme() == "http" || url.scheme() == "https")) {
            items << QVariantMap{{"text", url.toString()},{"name",url.toString()},{"mime","text/uri-list"}};
        } else error = tr("不支持此链接类型");
    }
    if (!error.isEmpty()) return {};
    bool hasEncodedImage = false;
    for (const auto &format : mime.formats()) {
        if (!format.startsWith("image/")) continue;
        const QByteArray bytes = mime.data(format);
        if (bytes.isEmpty()) continue;
        if (bytes.size() > maximumImageBytes) {
            error = tr("图像限制为每张 20 MiB；未缩放或截断原件。");
            return {};
        }
        bool alternative = false;
        for (const auto index : imageFiles) {
            const auto original = items.at(index).toMap();
            if (original.value(QStringLiteral("mime")) == format
                && original.value(QStringLiteral("data")).toByteArray() == bytes) {
                alternative = true;
                break;
            }
        }
        if (!alternative) {
            const auto suffix = database.mimeTypeForName(format).preferredSuffix();
            items << QVariantMap{{"data",bytes}, {"mime",format}, {"name", QStringLiteral("image.") + (suffix.isEmpty() ? QStringLiteral("bin") : suffix)}};
        }
        hasEncodedImage = true;
        break; // Other image formats represent the same clipboard item.
    }
    if (!hasEncodedImage && (snapshotImages || !hasImageFile) && mime.hasImage()) {
        const auto pixels = mime.imageData();
        QImage image = qvariant_cast<QImage>(pixels);
        if (image.isNull() && pixels.canConvert<QPixmap>()) image = qvariant_cast<QPixmap>(pixels).toImage();
        bool alternative = false;
        if (!image.isNull()) {
            for (const auto index : imageFiles) {
                if (QImage::fromData(items.at(index).toMap().value(QStringLiteral("data")).toByteArray()) == image) {
                    alternative = true;
                    break;
                }
            }
        }
        if (!alternative) {
            QByteArray png;
            QBuffer stream(&png);
            stream.open(QIODevice::WriteOnly);
            if (image.isNull() || !image.save(&stream,"PNG")) error = tr("无法无损读取剪贴板图像");
            else if (png.size() > maximumImageBytes) error = tr("图像限制为每张 20 MiB；未缩放或截断原件。");
            else items << QVariantMap{{"data",png},{"mime","image/png"},{"name","clipboard.png"}};
        }
    }
    const auto text = explicitPlainText(mime, error);
    // Only explicitly offered text is decoded; retain the legacy Portal URI
    // de-duplication while direct drafts preserve even matching literal text.
    if (!text.isEmpty() && (urls.isEmpty() || snapshotImages || text != urls.join('\n')))
        items << QVariantMap{{"text",text},{"mime","text/plain"},{"name",tr("文本")}};
    return error.isEmpty() ? items : QVariantList{};
}
