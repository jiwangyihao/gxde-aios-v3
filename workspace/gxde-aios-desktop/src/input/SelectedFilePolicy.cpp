#include "SelectedFilePolicy.h"

#include <QBuffer>
#include <QCryptographicHash>
#include <QFile>
#include <QFileInfo>
#include <QImageReader>
#include <QMimeDatabase>
#include <QRegularExpression>
#include <QStringDecoder>
#include <QTemporaryFile>
#include <QUrl>
#include <array>

namespace {
constexpr qint64 inlineTextLimit = 524288;
constexpr qint64 imageLimit = 20 * 1024 * 1024;
enum class Purpose { Describe, PreviewText, Authorize, Send };

QString fileLabel(QString name)
{
    name = name.mid(qMax(name.lastIndexOf('/'), name.lastIndexOf('\\')) + 1);
    static const QRegularExpression drive(QStringLiteral("^[a-z]:"), QRegularExpression::CaseInsensitiveOption);
    static const QRegularExpression controls(QStringLiteral("[\\p{Cc}\\p{Cf}\\p{Zl}\\p{Zp}]"));
    name.remove(drive).remove(controls);
    name = name.trimmed();
    return name.isEmpty() || name == "." || name == ".." ? QStringLiteral("attachment") : name;
}

bool inlineMime(const QString &mime)
{
    return mime.startsWith("text/") || mime == "application/json" || mime == "application/xml"
        || mime == "application/x-yaml" || mime == "application/javascript";
}

bool supportedImage(const QString &mime)
{
    return mime == "image/png" || mime == "image/jpeg" || mime == "image/gif" || mime == "image/webp";
}

bool inlineBody(const QByteArray &bytes, QString &body)
{
    // Stateless rejects an incomplete final code point; ConvertInitialBom keeps U+FEFF.
    QStringDecoder decoder(QStringDecoder::Utf8,
        QStringConverter::Flag::Stateless | QStringConverter::Flag::ConvertInitialBom);
    body = decoder.decode(bytes);
    if (decoder.hasError()) return false;
    for (const QChar ch : body) {
        const auto code = ch.unicode();
        if ((code < 0x20 && code != 9 && code != 10 && code != 13) || (code >= 0x7f && code <= 0x9f)) return false;
    }
    return true;
}

QString referenceText(const SelectedFilePolicy::Attachment &attachment)
{
    // Unlike a Portal item, a direct chip has only its selected bytes' identity.
    return QStringLiteral("【附件引用】%1\nLocal desktop reference: sha256:%2\nSize: %3 bytes\nMIME: %4\n"
                          "Reference only; file contents have not been provided. The provider cannot read this local desktop reference.")
        .arg(attachment.name, attachment.sha256, QString::number(attachment.size), attachment.mime);
}

bool prepareLocal(const QVariantMap &item, const QString &sessionId, const QString &scope, Purpose purpose,
                  SelectedFilePolicy::Attachment &attachment, QString &error)
{
    attachment = {};
    error.clear();
    attachment.name = fileLabel(item.value("name").toString());
    attachment.mime = item.value("mime", item.value("mediaType")).toString();
    const bool selected = item.contains("url") || item.contains("data");
    const bool granted = purpose == Purpose::Send && item.contains("originalGrant");
    if (!selected && item.contains("text")) {
        if (purpose == Purpose::Authorize || granted) {
            error = QObject::tr("普通文字不是可授权上传的文件原件");
            return false;
        }
        attachment.mode = QStringLiteral("text");
        attachment.size = item.value("text").toString().toUtf8().size();
        if (attachment.mime.isEmpty()) attachment.mime = QStringLiteral("text/plain");
        if (purpose == Purpose::Send) {
            attachment.content = {{"type", "text"}, {"text", item.value("text").toString()}};
            attachment.original = item;
        }
        return true; // Never interpret a text/path/URL string as a selected file.
    }
    const auto grant = item.value("originalGrant").toMap();
    if (granted && (sessionId.isEmpty() || scope.isEmpty() || grant.value("sessionId").toString() != sessionId
        || grant.value("scope").toString() != scope)) {
        error = QObject::tr("原件授权不属于当前主机、会话或工作区；未发送，请重新确认此项授权");
        return false;
    }
    QSharedPointer<QIODevice> source;
    if (item.contains("url")) {
        const QUrl url = item.value("url").toUrl();
        const QFileInfo info(url.toLocalFile());
        if (!url.isLocalFile() || (purpose == Purpose::PreviewText && !url.host().isEmpty()) || !info.isFile()) {
            error = QObject::tr("附件原件缺失或不是可读取的本地文件：%1；未发送，内容已保留").arg(attachment.name);
            return false;
        }
        auto file = QSharedPointer<QFile>::create(info.filePath());
        if (!file->open(QIODevice::ReadOnly)) {
            error = QObject::tr("无法读取附件原件：%1；未发送，内容已保留").arg(attachment.name);
            return false;
        }
        if (item.value("name").toString().isEmpty()) attachment.name = fileLabel(info.fileName());
        source = file;
    } else if (item.contains("data")) {
        auto buffer = QSharedPointer<QBuffer>::create();
        buffer->setData(item.value("data").toByteArray());
        buffer->open(QIODevice::ReadOnly);
        source = buffer;
    } else {
        error = QObject::tr("附件缺少原始数据；未发送，内容已保留");
        return false;
    }
    attachment.size = source->size();
    if (item.contains("size") && item.value("size").toLongLong() != attachment.size) {
        error = QObject::tr("附件原件的字节数已改变：%1；未发送，内容已保留").arg(attachment.name);
        return false;
    }
    const QMimeDatabase database;
    const auto detected = database.mimeTypeForData(source->peek(64 * 1024)).name();
    if (attachment.mime.isEmpty()) {
        // Missing picker MIME may use a known extension, not arbitrary readable bytes.
        attachment.mime = SelectedFilePolicy::mimeForLocalName(attachment.name);
        if (attachment.mime == "application/octet-stream" && detected.startsWith("image/")) attachment.mime = detected;
    }
    const bool image = attachment.mime.startsWith("image/") || detected.startsWith("image/")
        || item.value("type") == QStringLiteral("image") || item.value("kind") == QStringLiteral("image");
    if (image && !supportedImage(attachment.mime)) {
        error = QObject::tr("不支持或无法确认此图像格式（%1）；只接受原始 PNG、JPEG、GIF、WebP，不会改作普通文件发送").arg(attachment.mime);
        return false;
    }
    if (image && attachment.size > imageLimit) {
        error = QObject::tr("DSH 图像限制为每张 20 MiB；未缩放或截断");
        return false;
    }
    const bool textCandidate = !image && inlineMime(attachment.mime) && attachment.size <= inlineTextLimit;
    if (purpose == Purpose::PreviewText && !textCandidate) {
        error = QObject::tr("原件不适合本地文本预览。");
        return false;
    }
    QByteArray bytes;
    QCryptographicHash hash(QCryptographicHash::Sha256);
    QSharedPointer<QTemporaryFile> snapshot;
    if (granted && !image && item.contains("url")) {
        snapshot = QSharedPointer<QTemporaryFile>::create();
        if (!snapshot->open()) {
            error = QObject::tr("无法保存授权原件的临时快照；未发送，内容已保留");
            return false;
        }
    }
    if (image || (textCandidate && !snapshot)) {
        const auto limit = image ? imageLimit : inlineTextLimit;
        bytes = source->read(limit + 1);
        if (bytes.size() != attachment.size || source->size() != attachment.size) {
            error = QObject::tr("无法完整读取附件原件；未发送，内容已保留");
            return false;
        }
        hash.addData(bytes);
    } else {
        // Hash references without retaining their content. Authorized disk files get
        // one private snapshot, not a live QFile that can change during another upload.
        std::array<char, 64 * 1024> chunk;
        qint64 total = 0;
        while (total < attachment.size) {
            const auto count = source->read(chunk.data(), qMin<qint64>(chunk.size(), attachment.size - total));
            if (count <= 0 || (snapshot && snapshot->write(chunk.data(), count) != count)) {
                error = QObject::tr("无法完整读取或保存附件原件；未发送，内容已保留");
                return false;
            }
            hash.addData(QByteArrayView(chunk.data(), count));
            total += count;
        }
        if (source->size() != attachment.size || !source->atEnd()) {
            error = QObject::tr("附件原件在读取期间已改变；未发送，内容已保留");
            return false;
        }
    }
    attachment.sha256 = QString::fromLatin1(hash.result().toHex());
    if (item.contains("sha256") && item.value("sha256").toString().toLower() != attachment.sha256) {
        error = QObject::tr("附件原件的 SHA-256 不符，内容已改变；未发送，内容已保留");
        return false;
    }
    const auto grantSize = QJsonValue::fromVariant(grant.value("size"));
    if (granted && (grant.value("sha256").toString() != attachment.sha256
        || !grantSize.isDouble() || grantSize.toDouble() != double(attachment.size))) {
        error = QObject::tr("原件授权的 SHA-256 或字节数已改变；未发送，请重新确认此项授权");
        return false;
    }
    if (purpose == Purpose::Authorize && !image) return true;
    if (image) {
        QBuffer encoded(&bytes);
        encoded.open(QIODevice::ReadOnly);
        QImageReader reader(&encoded);
        reader.setDecideFormatFromContent(true);
        if (reader.format() != attachment.mime.mid(6).toLatin1() || reader.read().isNull()) {
            error = QObject::tr("图像原件损坏、类型不符或无法完整解码（%1）；未发送，内容已保留").arg(attachment.mime);
            return false;
        }
        attachment.mode = QStringLiteral("image");
        if (purpose == Purpose::Send) {
            attachment.content = {{"type", "image"}, {"mediaType", attachment.mime},
                                  {"data", QString::fromLatin1(bytes.toBase64())}, {"name", attachment.name}};
            attachment.original = item;
            attachment.original.remove("url");
            attachment.original.insert("data", bytes);
            attachment.original.insert("mime", attachment.mime);
            attachment.original.insert("name", attachment.name);
        }
    } else if (granted) {
        if (snapshot) {
            if (!snapshot->flush() || !snapshot->seek(0)) {
                error = QObject::tr("无法读取授权原件的临时快照；未发送，内容已保留");
                return false;
            }
            attachment.device = snapshot;
        } else {
            if (!source->seek(0)) {
                error = QObject::tr("无法读取授权原件；未发送，内容已保留");
                return false;
            }
            attachment.device = source;
        }
        attachment.sessionId = sessionId;
        attachment.scope = scope;
        attachment.original = item;
    } else {
        QString body;
        const bool text = textCandidate && inlineBody(bytes, body);
        attachment.mode = text ? QStringLiteral("inline-text") : QStringLiteral("reference");
        if (purpose == Purpose::PreviewText) {
            if (!text) {
                error = QObject::tr("原件不是可预览的 UTF-8 文本。");
                return false;
            }
            attachment.content.insert("text", body);
        }
        if (purpose == Purpose::Send) {
            attachment.content = {{"type", "text"}, {"text", text
                ? QStringLiteral("【附件】%1\n%2").arg(attachment.name, body) : referenceText(attachment)}};
            attachment.original = item;
        }
    }
    return true;
}
}

QString SelectedFilePolicy::mimeForLocalName(const QString &name)
{
    // W3's canonical mapping for a filename without a supplied MIME. Some
    // shared-mime-info versions report application/yaml, outside the inline allow-list.
    const auto suffix = QFileInfo(name).suffix();
    if (suffix.compare("yaml", Qt::CaseInsensitive) == 0 || suffix.compare("yml", Qt::CaseInsensitive) == 0)
        return QStringLiteral("application/x-yaml");
    return QMimeDatabase().mimeTypeForFile(name, QMimeDatabase::MatchExtension).name();
}

QVariantMap SelectedFilePolicy::describe(const QVariantMap &item) const
{
    Attachment attachment;
    QString error;
    const bool available = prepareLocal(item, {}, {}, Purpose::Describe, attachment, error);
    QVariantMap result{{"mode", available ? attachment.mode : QStringLiteral("unavailable")},
        {"name", attachment.name}, {"mime", attachment.mime}, {"size", attachment.size}};
    if (available && !attachment.sha256.isEmpty()) result.insert("sha256", attachment.sha256);
    if (!available) result.insert("error", error);
    return result;
}

QVariantMap SelectedFilePolicy::previewText(const QVariantMap &item) const
{
    Attachment attachment;
    QString error;
    if (!prepareLocal(item, {}, {}, Purpose::PreviewText, attachment, error))
        return {{"name", attachment.name}, {"previewError", error}};
    return {{"name", attachment.name}, {"text", attachment.content.value("text").toString()}};
}

QVariantMap SelectedFilePolicy::authorize(const QVariantMap &item, const QString &sessionId, const QString &scope) const
{
    if (sessionId.isEmpty() || scope.isEmpty()) return {{"error", tr("原件授权需要当前已连接会话的明确目标")}};
    Attachment attachment;
    QString error;
    if (!prepareLocal(item, {}, {}, Purpose::Authorize, attachment, error)) return {{"error", error}};
    return {{"grant", QVariantMap{{"sessionId", sessionId}, {"scope", scope},
        {"sha256", attachment.sha256}, {"size", attachment.size}}}};
}

bool SelectedFilePolicy::prepare(const QVariantMap &item, const QString &sessionId, const QString &scope,
                                Attachment &attachment, QString &error)
{
    return prepareLocal(item, sessionId, scope, Purpose::Send, attachment, error);
}
