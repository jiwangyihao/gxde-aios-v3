#include "FactoryFile.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QTemporaryFile>

#include <utility>

namespace {
bool openSource(QFile &source, QString &error)
{
    const QFileInfo file(source.fileName());
    if (source.fileName().isEmpty() || source.fileName().contains(u'\0')
        || !file.isNativePath() || file.isSymLink() || !file.isFile()) {
        error = QStringLiteral("原件缺失、是链接或不是本地普通文件；请重新选择原件：%1").arg(source.fileName());
        return false;
    }
    if (!source.open(QIODevice::ReadOnly)) {
        error = QStringLiteral("无法读取原件：%1；请检查读取权限或重新选择文件。").arg(source.errorString());
        return false;
    }
    if (source.isSequential()) {
        error = QStringLiteral("原件不是可读取的本地普通文件；请选择普通文件。");
        return false;
    }
    return true;
}

bool streamFile(QFile &source, const QString &expectedSha, QFile *copy, FactoryFile::Info *info, QString &error)
{
    const qint64 expectedSize = source.size();
    if (expectedSize < 0) {
        error = QStringLiteral("无法取得原件字节数；请检查读取权限或重新选择文件。");
        return false;
    }
    QCryptographicHash hash(QCryptographicHash::Sha256);
    FactoryFile::Info result;
    char buffer[64 * 1024];
    qint64 total = 0;
    for (;;) {
        const qint64 count = source.read(buffer, sizeof(buffer));
        if (count < 0) {
            error = QStringLiteral("原件读取失败：%1；未保存文件，请重新选择原件后重试。").arg(source.errorString());
            return false;
        }
        if (count == 0)
            break;
        if (count > expectedSize - total) {
            error = QStringLiteral("读取期间原件字节数已改变；未使用不完整的内容，请重新选择原件。");
            return false;
        }
        if (info && result.head.size() < 32)
            result.head.append(buffer, qMin<qint64>(count, 32 - result.head.size()));
        hash.addData(QByteArrayView(buffer, count));
        if (copy && copy->write(buffer, count) != count) {
            error = QStringLiteral("无法完整写入临时文件：%1；未保存文件，请检查目标目录权限和可用空间。")
                        .arg(copy->errorString());
            return false;
        }
        total += count;
    }
    if (total != expectedSize || source.size() != expectedSize) {
        error = QStringLiteral("无法完整读取原件，字节数已改变；未保存文件，请重新选择原件。");
        return false;
    }
    if (info || !expectedSha.isEmpty()) {
        result.sha256 = QString::fromLatin1(hash.result().toHex());
        if (!expectedSha.isEmpty() && result.sha256.compare(expectedSha, Qt::CaseInsensitive) != 0) {
            error = QStringLiteral("原件 SHA-256 校验不符，内容已改变；未保存文件，请重新导入原件。");
            return false;
        }
    }
    if (info) {
        result.size = total;
        *info = std::move(result);
    }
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
    error.clear();
    if (!destination.isValid() || !destination.isLocalFile() || !destination.authority().isEmpty()
        || destination.hasQuery() || destination.hasFragment()) {
        error = QStringLiteral("请选择本机的新文件路径；不能保存到远程网址或带查询参数、片段的地址。");
        return false;
    }
    const QString targetPath = destination.toLocalFile();
    const QFileInfo target(targetPath);
    if (targetPath.isEmpty() || targetPath.contains(u'\0') || !QDir::isAbsolutePath(targetPath)
        || !target.isNativePath()) {
        error = QStringLiteral("保存路径无效；请在文件选择器中选择本机的新文件名。");
        return false;
    }
    if (target.absoluteFilePath() == QFileInfo(path).absoluteFilePath()) {
        error = QStringLiteral("不能将原件保存到同一路径；请选择一个尚不存在的新文件名。");
        return false;
    }
    // Existing hard links and dangling symbolic links are not new destinations.
    if (target.exists() || target.isSymLink()) {
        error = QStringLiteral("目标文件已存在或是链接；不会覆盖，请选择一个尚不存在的新文件名。");
        return false;
    }
    QFile source(path);
    if (!openSource(source, error))
        return false;
    QTemporaryFile copy(QDir(target.absolutePath()).filePath(QStringLiteral(".gxde-factory-XXXXXX")));
    if (!copy.open()) {
        error = QStringLiteral("无法在目标目录创建临时文件：%1；请检查目录权限、可用空间或选择其他目录。")
                    .arg(copy.errorString());
        return false;
    }
    if (!streamFile(source, expectedSha, &copy, nullptr, error))
        return false;
    if (!copy.flush()) {
        error = QStringLiteral("临时文件写入失败：%1；未保存文件，请检查目标目录权限和可用空间。")
                    .arg(copy.errorString());
        return false;
    }
    // QTemporaryFile::rename is atomic and never replaces an existing entry;
    // unlike QFile::rename it cannot fall back to a partially visible copy.
    // Leave cleanup to this temporary file, never remove the destination on failure.
    if (!copy.rename(target.absoluteFilePath())) {
        error = QStringLiteral("无法保存为新文件：%1；目标可能已被占用，请选择其他新文件名或检查目录权限。")
                    .arg(copy.errorString());
        return false;
    }
    copy.setAutoRemove(false);
    return true;
}
