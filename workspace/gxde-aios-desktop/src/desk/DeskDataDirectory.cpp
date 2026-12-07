#include "DeskStore.h"
#include "FactoryFile.h"
#include "platform/DesktopServices.h"
#include "platform/DesktopDataPaths.h"
#include "preferences/PreferenceTargetFile.h"

#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QDirIterator>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSaveFile>
#include <QStandardPaths>
#include <QTemporaryDir>
#include <utility>

namespace {
QString locatorFile()
{
    return QDir(QStandardPaths::writableLocation(QStandardPaths::AppConfigLocation)).filePath(QStringLiteral("desktop-data-root.json"));
}
QString deskIn(const QString &root) { return QDir(root).filePath(QStringLiteral("desk")); }
QString manifestIn(const QString &dir) { return QDir(dir).filePath(QStringLiteral("desk.json")); }
}

DeskStore::DeskStore(QObject *parent) : QObject(parent)
{
    if (dataDirectoryFixed()) {
        m_directory = deskIn(DesktopDataPaths::explicitRoot());
        load();
        return;
    }
    QFile locator(locatorFile());
    const QFileInfo info(locator);
    if (preferenceTargetIsAbsent(info)) {
        m_directory = deskIn(QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation));
    } else {
        QJsonObject record;
        if (info.isFile() && !info.isSymLink() && locator.open(QIODevice::ReadOnly))
            record = QJsonDocument::fromJson(locator.readAll()).object();
        const QString root = record.value(QStringLiteral("root")).toString();
        if (record.value(QStringLiteral("version")).toInt() == 1 && QDir::isAbsolutePath(root))
            m_directory = deskIn(root);
        const QFileInfo manifest(manifestIn(m_directory));
        if (m_directory.isEmpty() || !manifest.isFile() || manifest.isSymLink() || QFileInfo(m_directory).isSymLink()) {
            m_unreadableState = true;
            fail(dataDirectoryRecoveryHint());
            return;
        }
    }
    load();
}

QString DeskStore::dataDirectory() const
{
    return m_directory.isEmpty() ? QString() : QFileInfo(m_directory).absolutePath();
}

bool DeskStore::dataDirectoryFixed() const
{
    return !DesktopDataPaths::explicitRoot().isEmpty();
}

QString DeskStore::dataDirectoryRecoveryHint() const
{
    // Load failures last for this instance. Other operations can replace error().
    return m_unreadableState ? tr("所选桌面数据目录不可用，已停止写入。请检查目录后重新启动桌面工作台。") : QString{};
}

void DeskStore::chooseDataDirectory(QWindow *window)
{
    if (!window || dataDirectoryFixed()) return;
    desktopServices().chooseFiles(*window, IDesktopServices::FilePurpose::DesktopDataDirectory, dataDirectory(), this,
        [this](const QList<QUrl> &urls) {
            if (urls.size() == 1 && urls.first().isLocalFile()) emit dataDirectoryChosen(urls.first().toLocalFile());
        });
}

bool DeskStore::switchDataDirectory(const QString &path)
{
    if (dataDirectoryFixed()) return fail(tr("本次由 --data-dir 指定目录；请用新的绝对目录重新启动。"));
    if (m_unreadableState) return fail(tr("当前桌面数据不可读取，未切换目录。"));
    const QFileInfo root(path);
    if (!QDir::isAbsolutePath(path) || path.contains(QChar::Null) || !root.isNativePath() || !root.isDir() || root.isSymLink())
        return fail(tr("请选择已存在的本地目录，不能使用相对路径或符号链接。"));
    const auto target = root.canonicalFilePath();
    const QString next = deskIn(target);
    const auto source = QFileInfo(m_directory).canonicalFilePath();
    if (target.isEmpty()) return fail(tr("无法访问目标目录，未切换。"));
    if (next == m_directory || (!source.isEmpty() && next == source)) { clearError(); return true; }
    if (!source.isEmpty() && (target == source || target.startsWith(source + u'/')))
        return fail(tr("不能把当前桌面数据库的子目录用作目标。"));
    if (QFileInfo(next).exists() || QFileInfo(next).isSymLink())
        return fail(tr("目标已有 desk 目录或同名文件，未覆盖；仍使用原目录。"));
    if (!preferenceTargetAllowsWrite(QFileInfo(next))) return fail(tr("目标目录不可写；仍使用原目录。"));

    // Only publish a complete dataset. No event loop runs while this single writer switches roots.
    QTemporaryDir staged(QDir(target).filePath(QStringLiteral(".gxde-desk-XXXXXX")));
    if (!staged.isValid()) return fail(tr("目标目录不可写；仍使用原目录。%1").arg(staged.errorString()));
    const auto stage = staged.path();
    QString reason;
    const auto copy = [&](const QString &from, const QString &sha, const QString &to) {
        return FactoryFile::saveAs(from, sha, QUrl::fromLocalFile(to), reason);
    };
    QByteArray revision = m_stateDigest;
    if (!revision.isEmpty()) {
        if (!copy(manifestIn(m_directory), QString::fromLatin1(revision.toHex()), manifestIn(stage)))
            return fail(tr("桌面数据与已载入版本不一致或无法复制，仍使用原目录。%1").arg(reason));
    } else {
        const QFileInfo previous(manifestIn(m_directory));
        if (!preferenceTargetIsAbsent(previous)) return fail(tr("原目录的数据已改变或不可读，未切换目录。"));
        const auto bytes = QJsonDocument(QJsonObject{{"version", 1}, {"items", QJsonArray{}},
            {"todoOnTop", m_todoOnTop}, {"todoGeometry", QJsonObject::fromVariantMap(m_todoGeometry)}}).toJson(QJsonDocument::Compact);
        QSaveFile manifest(manifestIn(stage));
        if (!manifest.open(QIODevice::WriteOnly) || manifest.write(bytes) != bytes.size() || !manifest.commit())
            return fail(tr("无法建立目标数据库；仍使用原目录。%1").arg(manifest.errorString()));
        revision = QCryptographicHash::hash(bytes, QCryptographicHash::Sha256);
    }
    const QDir legacyOriginals(QDir(m_directory).filePath(QStringLiteral("originals")));
    const QFileInfo legacyInfo(legacyOriginals.absolutePath());
    if (legacyInfo.exists() || legacyInfo.isSymLink()) {
        if (!legacyInfo.isDir() || legacyInfo.isSymLink())
            return fail(tr("旧版原件目录不可安全复制；仍使用原目录。"));
        const auto originals = QDir(stage).filePath(QStringLiteral("originals"));
        if (!QDir().mkpath(originals)) return fail(tr("无法建立旧版原件备份目录；仍使用原目录。"));
        // Preserve the entire opaque legacy tree, including unreferenced originals.
        // Current Portal records and temporary delivery views never participate in this copy.
        QDirIterator files(legacyOriginals.absolutePath(), QDir::AllEntries | QDir::NoDotAndDotDot
            | QDir::Hidden | QDir::System, QDirIterator::Subdirectories);
        while (files.hasNext()) {
            const auto from = files.next();
            const auto info = files.fileInfo();
            const auto to = QDir(originals).filePath(legacyOriginals.relativeFilePath(from));
            if (info.isSymLink() || (!info.isFile() && !info.isDir()))
                return fail(tr("旧版原件备份含符号链接或非普通文件，未切换目录或改变原文件。"));
            if (info.isDir()) {
                if (!QDir().mkpath(to)) return fail(tr("无法完整复制旧版原件目录；仍使用原目录。"));
            } else if (!copy(from, {}, to)) {
                return fail(reason);
            }
        }
    }

    const QFileInfo pointer(locatorFile());
    if (!preferenceTargetAllowsWrite(pointer) || !QDir().mkpath(pointer.absolutePath()))
        return fail(tr("无法保存目录设置；仍使用原目录。"));
    QSaveFile locator(pointer.absoluteFilePath());
    const auto bytes = QJsonDocument(QJsonObject{{"version", 1}, {"root", target}}).toJson(QJsonDocument::Compact);
    if (!locator.open(QIODevice::WriteOnly) || locator.write(bytes) != bytes.size())
        return fail(tr("无法保存目录设置；仍使用原目录。%1").arg(locator.errorString()));
    if (!QDir().rename(stage, next)) return fail(tr("无法发布目标数据库，未覆盖已有内容；仍使用原目录。"));
    if (!locator.commit()) {
        // Restore the private staging name for cleanup; never remove a pre-existing target.
        if (!QDir().rename(next, stage))
            return fail(tr("目录设置未保存，仍使用原目录；未启用的副本留在 %1。").arg(next));
        return fail(tr("目录设置未保存；仍使用原目录。%1").arg(locator.errorString()));
    }
    staged.setAutoRemove(false);
    m_directory = next;
    m_stateDigest = std::move(revision);
    clearError();
    emit dataDirectoryChanged();
    return true;
}
