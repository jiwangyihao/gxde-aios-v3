#pragma once

#include <QByteArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <cerrno>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string_view>
#include <fcntl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace f132 {
inline int refuse(const char *reason)
{
    std::fprintf(stderr, "F132 private peer: %s\n", reason);
    return -1;
}

inline bool environment(const char *key, const char *expected)
{
    const char *value = std::getenv(key);
    return value && std::strcmp(value, expected) == 0;
}

inline bool privateNamespace(const char *key, const char *kind)
{
    const char *value = std::getenv(key);
    if (!value) return false;
    const std::string_view outer(value), prefix(kind);
    if (outer.size() <= prefix.size() + 3 || outer.substr(0, prefix.size()) != prefix
        || outer.substr(prefix.size(), 2) != ":[" || outer.back() != ']') return false;
    for (char digit : outer.substr(prefix.size() + 2, outer.size() - prefix.size() - 3))
        if (digit < '0' || digit > '9') return false;
    char path[64], current[128];
    std::snprintf(path, sizeof path, "/proc/self/ns/%s", kind);
    const ssize_t size = ::readlink(path, current, sizeof current);
    return size > 0 && size < ssize_t(sizeof current)
        && std::string_view(current, size_t(size)) != outer;
}

inline bool sameNamespace(pid_t pid, const char *kind)
{
    char ownPath[64], peerPath[96];
    std::snprintf(ownPath, sizeof ownPath, "/proc/self/ns/%s", kind);
    std::snprintf(peerPath, sizeof peerPath, "/proc/%ld/ns/%s", long(pid), kind);
    struct stat own{}, peer{};
    return ::stat(ownPath, &own) == 0 && ::stat(peerPath, &peer) == 0
        && own.st_dev == peer.st_dev && own.st_ino == peer.st_ino;
}

inline bool sameExecutable(pid_t pid, const char *expectedPath)
{
    char path[64];
    std::snprintf(path, sizeof path, "/proc/%ld/exe", long(pid));
    struct stat actual{}, expected{};
    return ::stat(path, &actual) == 0 && ::stat(expectedPath, &expected) == 0
        && S_ISREG(expected.st_mode) && (expected.st_mode & 0111)
        && actual.st_dev == expected.st_dev && actual.st_ino == expected.st_ino;
}

inline bool noCapabilities()
{
    FILE *status = std::fopen("/proc/self/status", "re");
    if (!status) return false;
    char line[256], key[32], value[32];
    unsigned count = 0;
    bool zero = true;
    while (std::fgets(line, sizeof line, status)) {
        if (std::sscanf(line, "%31s %31s", key, value) != 2) continue;
        if (std::strcmp(key, "CapInh:") && std::strcmp(key, "CapPrm:")
            && std::strcmp(key, "CapEff:") && std::strcmp(key, "CapBnd:")
            && std::strcmp(key, "CapAmb:")) continue;
        ++count;
        zero = zero && std::strspn(value, "0") == std::strlen(value);
    }
    const bool readOk = !std::ferror(status);
    std::fclose(status);
    return readOk && zero && count == 5;
}

inline pid_t verifyPeer(int fd, const char *path, const char *executable)
{
    sockaddr_un address{};
    socklen_t addressSize = sizeof address;
    struct ucred peer{};
    socklen_t peerSize = sizeof peer;
    if (::getpeername(fd, reinterpret_cast<sockaddr *>(&address), &addressSize) != 0
        || address.sun_family != AF_UNIX
        || addressSize != offsetof(sockaddr_un, sun_path) + std::strlen(path) + 1
        || std::strcmp(address.sun_path, path) != 0
        || ::getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &peerSize) != 0
        || peerSize != sizeof peer || peer.pid <= 0 || peer.uid != ::geteuid()
        || !sameNamespace(peer.pid, "pid") || !sameNamespace(peer.pid, "net")
        || !sameNamespace(peer.pid, "mnt")
        || (executable && !sameExecutable(peer.pid, executable))) return -1;
    return peer.pid;
}

inline int connectPeer(const char *path, const char *executable)
{
    struct stat info{};
    if (::lstat(path, &info) != 0 || !S_ISSOCK(info.st_mode) || info.st_uid != ::geteuid()) return -1;
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    const size_t size = std::strlen(path) + 1;
    if (size > sizeof address.sun_path) return -1;
    std::memcpy(address.sun_path, path, size);
    const int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return -1;
    if (::connect(fd, reinterpret_cast<sockaddr *>(&address),
                  socklen_t(offsetof(sockaddr_un, sun_path) + size)) != 0
        || verifyPeer(fd, path, executable) < 0 || ::fcntl(fd, F_SETFL, 0) != 0) {
        ::close(fd);
        return -1;
    }
    return fd;
}

// Admission derives from the retained F030 private_client.h; F132 also checks
// the mount namespace, exact bus path, cwd, dropped capabilities and own binary.
inline int connectDisplay(const char *program, const char *argv0)
{
    char cwd[64];
    struct stat runtime{};
    if (std::strcmp(program, argv0) != 0 || !sameExecutable(::getpid(), program)
        || !environment("HOME", "/tmp/f132-home")
        || !environment("XDG_RUNTIME_DIR", "/run/f132")
        || !environment("WAYLAND_DISPLAY", "wayland-0")
        || !environment("QT_QPA_PLATFORM", "wayland")
        || !environment("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/f132/bus")
        || std::getenv("DISPLAY") || std::getenv("WAYLAND_SOCKET")
        || !::getcwd(cwd, sizeof cwd) || std::strcmp(cwd, "/tmp") != 0
        || !privateNamespace("F132_OUTER_PID", "pid")
        || !privateNamespace("F132_OUTER_NET", "net")
        || !privateNamespace("F132_OUTER_MNT", "mnt") || !noCapabilities()
        || ::lstat("/run/f132", &runtime) != 0 || !S_ISDIR(runtime.st_mode)
        || runtime.st_uid != ::geteuid() || (runtime.st_mode & 0077))
        return refuse("refusing non-private process, namespace or environment");
    const int bus = connectPeer("/run/f132/bus", nullptr);
    if (bus < 0) return refuse("session bus is not a same-namespace private unix peer");
    ::close(bus);
    const int display = connectPeer("/run/f132/wayland-0", "/gx/usr/bin/gxde-wlcom");
    if (display < 0) return refuse("Wayland SO_PEERCRED or GXDE executable identity mismatch");
    return display;
}

inline bool writeState(const QJsonObject &state)
{
    const QByteArray line = QJsonDocument(state).toJson(QJsonDocument::Compact);
    return std::fwrite(line.constData(), 1, size_t(line.size()), stdout) == size_t(line.size())
        && std::fputc('\n', stdout) != EOF && std::fflush(stdout) == 0;
}

inline ssize_t command(char &command)
{
    ssize_t size;
    do { size = ::read(STDIN_FILENO, &command, 1); } while (size < 0 && errno == EINTR);
    return size;
}
} // namespace f132
