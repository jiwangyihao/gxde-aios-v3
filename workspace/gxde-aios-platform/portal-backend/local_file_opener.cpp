#include <gxde_portal/local_file_opener.h>

#include <QCoreApplication>
#include <QDir>
#include <QFileInfo>
#include <QMimeDatabase>
#include <QMimeType>
#include <QStringView>
#include <QUrl>

#ifdef Q_OS_LINUX
#include <QFile>
// Qt's signals macro must not rewrite GLib structure members.
#pragma push_macro("signals")
#undef signals
#include <gio/gio.h>
#pragma pop_macro("signals")
#else
#include <QDesktopServices>
#endif

namespace gxde::platform {
namespace {
QString message(const char *source) { return QCoreApplication::translate("LocalFileOpener", source); }

bool isMimeName(QStringView name)
{
    if (name.isEmpty() || name.size() > 127)
        return false;
    for (qsizetype i = 0; i < name.size(); ++i) {
        const auto c = name[i].unicode();
        const bool alphanumeric = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
            || (c >= '0' && c <= '9');
        if (!alphanumeric && (i == 0 || !QStringView(u"!#$&^_.+-").contains(name[i])))
            return false;
    }
    return true;
}

bool isMimeType(QStringView type)
{
    const qsizetype slash = type.indexOf(u'/');
    return slash > 0 && isMimeName(type.first(slash)) && isMimeName(type.sliced(slash + 1));
}

bool isExecutableType(const QMimeType &type)
{
    return type.inherits(QStringLiteral("application/x-executable"))
        || type.inherits(QStringLiteral("application/x-sharedlib"))
        || type.inherits(QStringLiteral("application/x-ms-dos-executable"))
        || type.inherits(QStringLiteral("application/x-shellscript"))
        || type.inherits(QStringLiteral("application/x-desktop"))
        || type.inherits(QStringLiteral("application/x-ms-shortcut"));
}

#ifdef Q_OS_LINUX
Status noAssociation(const QString &mimeType)
{
    return {Code::NotFound, message("没有可用的关联应用（%1）；请安装可打开此类型的应用，并在系统设置中设置默认应用后重试。").arg(mimeType)};
}

Status launchFailure(const GError *error)
{
    // Native error text can contain paths, command lines or application data.
    // Classify errors without exposing that text or inspecting desktop entries.
    if (g_error_matches(error, G_IO_ERROR, G_IO_ERROR_PERMISSION_DENIED)
        || g_error_matches(error, G_SPAWN_ERROR, G_SPAWN_ERROR_ACCES)
        || g_error_matches(error, G_SPAWN_ERROR, G_SPAWN_ERROR_PERM)
        || g_error_matches(error, G_DBUS_ERROR, G_DBUS_ERROR_ACCESS_DENIED)
        || g_error_matches(error, G_DBUS_ERROR, G_DBUS_ERROR_AUTH_FAILED)) {
        return {Code::Denied, message("系统拒绝启动关联应用；请检查应用的执行权限和系统安全策略后重试。")};
    }
    if (g_error_matches(error, G_SPAWN_ERROR, G_SPAWN_ERROR_NOENT)
        || g_error_matches(error, G_IO_ERROR, G_IO_ERROR_NOT_FOUND)) {
        return {Code::Failed, message("关联应用的启动程序不存在；请重新安装该应用或更换默认应用后重试。")};
    }
    if (g_error_matches(error, G_SPAWN_ERROR, G_SPAWN_ERROR_NOEXEC)
        || g_error_matches(error, G_SPAWN_ERROR, G_SPAWN_ERROR_ISDIR)
        || g_error_matches(error, G_SPAWN_ERROR, G_SPAWN_ERROR_NOTDIR)
        || g_error_matches(error, G_DBUS_ERROR, G_DBUS_ERROR_SPAWN_EXEC_FAILED)) {
        return {Code::Failed, message("关联应用的启动程序无法执行；请重新安装该应用或更换默认应用后重试。")};
    }
    if (g_error_matches(error, G_DBUS_ERROR, G_DBUS_ERROR_SERVICE_UNKNOWN)
        || g_error_matches(error, G_DBUS_ERROR, G_DBUS_ERROR_NAME_HAS_NO_OWNER)) {
        return {Code::Failed, message("关联应用的桌面启动服务不可用；请重新安装该应用或更换默认应用后重试。")};
    }
    if (g_error_matches(error, G_IO_ERROR, G_IO_ERROR_CANCELLED))
        return {Code::Cancelled, message("系统取消了打开请求。")};
    if (error->domain == G_SPAWN_ERROR)
        return {Code::Failed, message("关联应用启动失败（进程启动错误 %1）；请检查应用安装和默认关联设置。").arg(error->code)};
    if (error->domain == G_DBUS_ERROR)
        return {Code::Failed, message("关联应用的桌面服务未接收打开请求（D-Bus 错误 %1）；请检查应用安装和默认关联设置。").arg(error->code)};
    return {Code::Failed, message("系统未接收关联应用的打开请求（错误代码 %1）；请检查应用安装和默认关联设置。").arg(error->code)};
}
#endif
} // namespace

Status openLocalFile(const QUrl &url, const QString &mimeType)
{
    const QString path = url.toLocalFile();
    if (!url.isValid() || !url.isLocalFile() || url.isRelative()
        || !url.authority().isEmpty() || url.hasQuery() || url.hasFragment()
        || !QDir::isAbsolutePath(path) || path.contains(QChar::Null)
        || QDir::fromNativeSeparators(path).startsWith(QStringLiteral("//"))) {
        return {Code::Invalid, message("仅可打开不含主机、查询参数或片段的绝对本地文件地址。")};
    }

    const QFileInfo fileInfo(path);
    if (!fileInfo.exists())
        return {Code::NotFound, message("本地文件或文件夹不存在或无法访问；请检查路径和访问权限后重试。")};
    const bool directory = fileInfo.isDir();
    if (!directory && !fileInfo.isFile())
        return {Code::Invalid, message("只能打开现有的普通文件或文件夹。")};
    if (!fileInfo.isReadable() || (directory && !fileInfo.isExecutable()))
        return {Code::Denied, message("没有访问此本地文件或文件夹的权限；请检查访问权限后重试。")};

    const QString effectiveMimeType = directory ? QStringLiteral("inode/directory") : mimeType.toLower();
    if (!isMimeType(effectiveMimeType))
        return {Code::Invalid, message("文件的 MIME 类型无效；请重新识别文件类型后重试。")};
    if (fileInfo.isBundle() || (!directory && fileInfo.isExecutable()))
        return {Code::Denied, message("此入口不能运行可执行文件或应用启动器；请选择文档或普通文件夹。")};
    if (!directory) {
        const QMimeDatabase database;
        if (isExecutableType(database.mimeTypeForName(effectiveMimeType))
            || isExecutableType(database.mimeTypeForFile(fileInfo))) {
            return {Code::Denied, message("此入口不能运行可执行文件、脚本或应用启动器；请选择文档或普通文件夹。")};
        }
    }

#ifdef Q_OS_LINUX
    const QByteArray mime = effectiveMimeType.toLatin1();
    gchar *contentType = g_content_type_from_mime_type(mime.constData());
    if (!contentType)
        return noAssociation(effectiveMimeType);
    // GIO owns alias normalization, parent-type matching and native default
    // preference. Do not require an exact match in an application's MIME list.
    GAppInfo *application = g_app_info_get_default_for_type(contentType, FALSE);
    g_free(contentType);
    if (!application)
        return noAssociation(effectiveMimeType);
    if (!g_app_info_supports_files(application) && !g_app_info_supports_uris(application)) {
        g_object_unref(application);
        return {Code::Failed, message("关联应用不接受本地文件参数；请更换此文件类型的默认应用后重试。")};
    }

    const QByteArray nativePath = QFile::encodeName(path);
    GFile *file = g_file_new_for_path(nativePath.constData());
    GList files{file, nullptr, nullptr};
    GError *error = nullptr;
    const bool accepted = g_app_info_launch(application, &files, nullptr, &error);
    g_object_unref(file);
    g_object_unref(application);
    if (!accepted) {
        const Status status = launchFailure(error);
        g_error_free(error);
        return status;
    }
#else
    if (!QDesktopServices::openUrl(url))
        return {Code::Failed, message("系统未接收打开文件的请求；请检查是否已安装并设置此文件类型的默认应用。")};
#endif
    return {Code::Ok, message("已向系统提交打开请求。")};
}
} // namespace gxde::platform
