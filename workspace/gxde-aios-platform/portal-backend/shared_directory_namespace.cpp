#include <gxde_portal/shared_directory_namespace.h>

#ifdef Q_OS_LINUX
#include <QByteArray>
#include <sys/stat.h>
#endif

namespace gxde::platform {
bool sharesDirectoryNamespace(qint64 processId)
{
#ifdef Q_OS_LINUX
    if (processId <= 0) return false;
    const QByteArray peer = "/proc/" + QByteArray::number(processId);
    const auto sameObject = [&peer](const char *suffix) {
        struct stat self{}, child{};
        return ::stat((QByteArrayLiteral("/proc/self") + suffix).constData(), &self) == 0
            && ::stat((peer + suffix).constData(), &child) == 0
            && self.st_dev == child.st_dev && self.st_ino == child.st_ino;
    };
    // A chroot can share the mount namespace without sharing absolute path names.
    return sameObject("/ns/mnt") && sameObject("/root");
#else
    Q_UNUSED(processId);
    return false;
#endif
}
}
