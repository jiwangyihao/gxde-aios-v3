#include "ChatWindowBackground.h"
#include "platform/DesktopDataPaths.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QImageReader>
#include <QSaveFile>

ChatWindowBackground::ChatWindowBackground(QObject *parent) : QObject(parent) {
    const QString root = DesktopDataPaths::location(QStandardPaths::AppDataLocation);
    if (root.isEmpty()) return;
    prefix = QDir(root).filePath(QStringLiteral("appearance/background"));
    // GXMainWindowBackground takes a prefix, and appends its place and extension.
    visibleFile = prefix + QStringLiteral("-FullWindow.png");
    hiddenFile = prefix + QStringLiteral("-disabled.png");
    if (QFileInfo(visibleFile).isFile()) state = Visible;
    else if (QFileInfo(hiddenFile).isFile()) state = Hidden;
}

QString ChatWindowBackground::selectImage(const QUrl &url) {
    const QString path = url.toLocalFile();
    if (!url.isLocalFile() || !url.host().isEmpty() || path.startsWith(QStringLiteral("//")) || !QFileInfo(path).isFile())
        return tr("请选择本机上的图片。");
    QImageReader reader(path);
    reader.setAutoTransform(true);
    const auto codec = reader.format().toLower();
    if (codec != "png" && codec != "jpeg" && codec != "bmp" && codec != "webp")
        return tr("无法读取这张图片。请使用 PNG、JPEG、BMP 或 WebP。");
    const QImage image = reader.read();
    if (image.isNull()) return tr("图片未能读取，原背景未更改。");
    if (prefix.isEmpty() || !QDir().mkpath(QFileInfo(prefix).absolutePath()))
        return tr("无法创建窗口背景目录。");
    QSaveFile output(visibleFile);
    if (!output.open(QIODevice::WriteOnly) || !image.save(&output, "PNG") || !output.commit())
        return tr("窗口背景未能保存，原背景未更改。");
    if (state == Visible) {
        emit imageReplaced();
    } else {
        if (state == Hidden) QFile::remove(hiddenFile);
        state = Visible;
        emit changed();
    }
    return {};
}

QString ChatWindowBackground::setEnabled(bool wanted) {
    if (wanted == enabled()) return {};
    if (!configured()) return tr("请先选择一张窗口背景图片。");
    // The filename stores the switch as well as the picture. Never re-read the source.
    if (!wanted && QFile::exists(hiddenFile) && !QFile::remove(hiddenFile))
        return tr("无法关闭当前窗口背景。");
    if (!QFile::rename(wanted ? hiddenFile : visibleFile, wanted ? visibleFile : hiddenFile))
        return tr("无法更改窗口背景，当前设置已保留。");
    state = wanted ? Visible : Hidden;
    emit changed();
    return {};
}
