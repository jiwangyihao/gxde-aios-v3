#include "FactoryFile.h"

#include <QCoreApplication>
#include <QBuffer>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImageReader>
#include <QImageWriter>
#include <QMimeDatabase>
#include <QTemporaryFile>

#include <utility>

namespace {
bool openSource(QFile &source, QString &error)
{
    const QFileInfo file(source.fileName());
    if (source.fileName().isEmpty() || source.fileName().contains(u'\0')
        || !file.isNativePath() || file.isSymLink() || !file.isFile()) {
        error = QCoreApplication::translate("FactoryFile", "原件缺失、是链接或不是本地普通文件；请重新选择原件：%1").arg(source.fileName());
        return false;
    }
    if (!source.open(QIODevice::ReadOnly)) {
        error = QCoreApplication::translate("FactoryFile", "无法读取原件：%1；请检查读取权限或重新选择文件。").arg(source.errorString());
        return false;
    }
    if (source.isSequential()) {
        error = QCoreApplication::translate("FactoryFile", "原件不是可读取的本地普通文件；请选择普通文件。");
        return false;
    }
    return true;
}

bool streamFile(QFile &source, const QString &expectedSha, QFile *copy, FactoryFile::Info *info, QString &error)
{
    const qint64 expectedSize = source.size();
    if (expectedSize < 0) {
        error = QCoreApplication::translate("FactoryFile", "无法取得原件字节数；请检查读取权限或重新选择文件。");
        return false;
    }
    QCryptographicHash hash(QCryptographicHash::Sha256);
    FactoryFile::Info result;
    char buffer[64 * 1024];
    qint64 total = 0;
    for (;;) {
        const qint64 count = source.read(buffer, sizeof(buffer));
        if (count < 0) {
            error = QCoreApplication::translate("FactoryFile", "原件读取失败：%1；未保存文件，请重新选择原件后重试。").arg(source.errorString());
            return false;
        }
        if (count == 0)
            break;
        if (count > expectedSize - total) {
            error = QCoreApplication::translate("FactoryFile", "读取期间原件字节数已改变；未使用不完整的内容，请重新选择原件。");
            return false;
        }
        if (info && result.head.size() < 32)
            result.head.append(buffer, qMin<qint64>(count, 32 - result.head.size()));
        hash.addData(QByteArrayView(buffer, count));
        if (copy && copy->write(buffer, count) != count) {
            error = QCoreApplication::translate("FactoryFile", "无法完整写入临时文件：%1；未保存文件，请检查目标目录权限和可用空间。")
                        .arg(copy->errorString());
            return false;
        }
        total += count;
    }
    if (total != expectedSize || source.size() != expectedSize) {
        error = QCoreApplication::translate("FactoryFile", "无法完整读取原件，字节数已改变；未保存文件，请重新选择原件。");
        return false;
    }
    if (info || !expectedSha.isEmpty()) {
        result.sha256 = QString::fromLatin1(hash.result().toHex());
        if (!expectedSha.isEmpty() && result.sha256.compare(expectedSha, Qt::CaseInsensitive) != 0) {
            error = QCoreApplication::translate("FactoryFile", "原件 SHA-256 校验不符，内容已改变；未保存文件，请重新导入原件。");
            return false;
        }
    }
    if (info) {
        result.size = total;
        *info = std::move(result);
    }
    return true;
}

bool openDestination(QTemporaryFile &copy, const QString &path, const QUrl &destination, QString &error)
{
    error.clear();
    if (!destination.isValid() || !destination.isLocalFile() || !destination.authority().isEmpty()
        || destination.hasQuery() || destination.hasFragment()) {
        error = QCoreApplication::translate("FactoryFile", "请选择本机的新文件路径；不能保存到远程网址或带查询参数、片段的地址。");
        return false;
    }
    const QString targetPath = destination.toLocalFile();
    const QFileInfo target(targetPath);
    if (targetPath.isEmpty() || targetPath.contains(u'\0') || !QDir::isAbsolutePath(targetPath)
        || !target.isNativePath()) {
        error = QCoreApplication::translate("FactoryFile", "保存路径无效；请在文件选择器中选择本机的新文件名。");
        return false;
    }
    if (target.absoluteFilePath() == QFileInfo(path).absoluteFilePath()) {
        error = QCoreApplication::translate("FactoryFile", "不能将原件保存到同一路径；请选择一个尚不存在的新文件名。");
        return false;
    }
    // Existing hard links and dangling symbolic links are not new destinations.
    if (target.exists() || target.isSymLink()) {
        error = QCoreApplication::translate("FactoryFile", "目标文件已存在或是链接；不会覆盖，请选择一个尚不存在的新文件名。");
        return false;
    }
    copy.setFileTemplate(QDir(target.absolutePath()).filePath(QStringLiteral(".gxde-factory-XXXXXX")));
    if (!copy.open()) {
        error = QCoreApplication::translate("FactoryFile", "无法在目标目录创建临时文件：%1；请检查目录权限、可用空间或选择其他目录。")
                    .arg(copy.errorString());
        return false;
    }
    return true;
}

bool publish(QTemporaryFile &copy, const QUrl &destination, QString &error)
{
    if (!copy.flush()) {
        error = QCoreApplication::translate("FactoryFile", "临时文件写入失败：%1；未保存文件，请检查目标目录权限和可用空间。")
                    .arg(copy.errorString());
        return false;
    }
    // QTemporaryFile::rename is atomic and never replaces an existing entry;
    // unlike QFile::rename it cannot fall back to a partially visible copy.
    // Leave cleanup to this temporary file, never remove the destination on failure.
    if (!copy.rename(destination.toLocalFile())) {
        error = QCoreApplication::translate("FactoryFile", "无法保存为新文件：%1；目标可能已被占用，请选择其他新文件名或检查目录权限。")
                    .arg(copy.errorString());
        return false;
    }
    copy.setAutoRemove(false);
    return true;
}
}

bool FactoryFile::inspect(const QString &path, const QString &expectedSha, Info &info, QString &error)
{
    info = {};
    error.clear();
    QFile source(path);
    return openSource(source, error) && streamFile(source, expectedSha, nullptr, &info, error);
}

bool FactoryFile::saveAs(const QString &path, const QString &expectedSha, const QUrl &destination, QString &error)
{
    QFile source(path);
    QTemporaryFile copy;
    return openSource(source, error) && openDestination(copy, path, destination, error)
        && streamFile(source, expectedSha, &copy, nullptr, error) && publish(copy, destination, error);
}

bool FactoryFile::saveImageAs(const QString &path, const QString &expectedSha, const QString &mime,
                              const QUrl &destination, QString &error)
{
    const QString suffix = QFileInfo(destination.toLocalFile()).suffix().toLower();
    if (suffix.isEmpty() || QMimeDatabase().mimeTypeForName(mime).suffixes().contains(suffix, Qt::CaseInsensitive))
        return saveAs(path, expectedSha, destination, error); // Same format: preserve every original byte and frame.
    const QByteArray format = suffix == QStringLiteral("png") ? QByteArrayLiteral("png")
        : (suffix == QStringLiteral("jpeg") || suffix == QStringLiteral("jpg")) ? QByteArrayLiteral("jpeg") : QByteArray{};
    if (format.isEmpty()) {
        error = QStringLiteral("请选择原图扩展名、PNG 或 JPEG；没有写入文件，暂存原图已保留。");
        return false;
    }
    QFile source(path);
    if (!openSource(source, error)) return false;
    const qint64 size = source.size();
    if (size < 0 || size > maximumImageBytes) {
        error = QStringLiteral("原图超过转换限制或大小不可读；没有写入文件。");
        return false;
    }
    // Decode exactly the bytes verified, not a second open of a mutable path.
    const QByteArray original = source.read(size + 1);
    if (source.error() != QFileDevice::NoError || original.size() != size || expectedSha.isEmpty()
        || QCryptographicHash::hash(original, QCryptographicHash::Sha256).toHex() != expectedSha.toLatin1()) {
        error = QStringLiteral("暂存原图校验失败；没有写入文件，请重新选择原件。");
        return false;
    }
    QBuffer input;
    input.setData(original);
    input.open(QIODevice::ReadOnly);
    QImageReader reader(&input);
    reader.setAutoTransform(true);
    const int frames = reader.imageCount();
    if (frames > 1 || (reader.supportsAnimation() && frames != 1)) {
        error = QStringLiteral("多帧图像不能无损转换为单帧；请选择原图扩展名。");
        return false;
    }
    QTemporaryFile copy;
    if (!openDestination(copy, path, destination, error)) return false;
    const QImage image = reader.read();
    if (image.isNull()) {
        error = QStringLiteral("无法读取原图以转换格式：%1；没有写入文件。").arg(reader.errorString());
        return false;
    }
    QImageWriter writer(&copy, format);
    if (!writer.write(image)) {
        error = QStringLiteral("无法写入转换后的图片：%1；原图已保留，请选择新路径重试。").arg(writer.errorString());
        return false;
    }
    return publish(copy, destination, error);
}
