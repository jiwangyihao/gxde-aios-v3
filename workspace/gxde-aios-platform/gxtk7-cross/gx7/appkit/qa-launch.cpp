// SPDX-License-Identifier: GPL-3.0-or-later
// Standalone guard: no Qt, Cocoa, Foundation, Security or preference initialization before confinement.
#include "qa-controls.h"

#include <cstdio>
#include <cstdlib>

#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
#include <arpa/inet.h>
#include <libproc.h>
#include <mach/mach.h>
#include <mach-o/dyld.h>
#include <servers/bootstrap.h>
#include <sys/acl.h>
#include <sys/resource.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#endif

using namespace gx7qa;

static constexpr const char *usage = R"(Usage (invoke the absolute guard path with /usr/bin/env -i):
  qa-launch --qa-root ABS --qt-root ABS --sdk-root ABS --app-root ABS
    --binary ABS --binary-sha256 HEX64 --guard-sha256 HEX64
    --source-revision HEX40 [--kind consumer|desktop]
    [--action selfcheck|launch] [--consumer-mode interactive|inventory|exercise]
    Desktop additionally requires --icu-root ABS --qrencode-root ABS.

Build only with the already approved compiler/sysroot from the native receipt,
under a clean environment and with HOME/TMPDIR below QA; no xcrun cache lookup:
  "$APPROVED_CXX" -isysroot "$APPROVED_SYSROOT" -std=c++17 -O2 -Wall -Wextra qa-launch.cpp -o QA/work/qa-launch

QA and its six existing home/appdata/cache/tmp/work/evidence directories must be
owned by the invoking non-root user and mode 0700. No symlink ancestors, external
symlink targets, hard-linked files, privileged files, writable ACL grants or
other-user/group-writable inputs are accepted. Qt, SDK and .app inputs must be
disjoint; code inside QA must be below work. Execute immutable, reviewed artifacts
as-is: no copying/substitution, signing, entitlements, TCC, downloads or accounts.
The source revision is the operator's build-receipt assertion, not proof of origin;
the guard independently checks the actual main executable and its bundle path.

Default selfcheck never opens a GUI. launch repeats all checks in the SAME
sandboxed process, then execs the fixed consumer argv or desktop --chat; it does
not reuse a previous selfcheck result. Missing sandbox-exec, a rejected profile,
any inconclusive control or missing display capability prevents GUI execution.
There is no unrestricted fallback. Software Qt Quick rendering is explicit; this
does not certify GPU effects, native window behavior, or system-proxy internals.

Fresh files are created ONLY under QA roles. Guard stages/errors go to a unique
QA/evidence/gx7-guard-ID.log, then application stdout/stderr to gx7-app-ID.log.
stdin is /dev/null; other inherited descriptors are closed, cwd is QA/work/run-ID,
only a constructed environment reaches sandbox-exec and the target. The kernel
policy is passed inline (no mutable profile file), survives exec, denies Host/TCP,
preferences and child processes, and grants only the exact WindowServer lookup.
Only desktop has an exact QA/tmp/desktop.sock Unix IPC exception, gated by real
bind/listen/connect/accept controls in that process. No real preference domain,
daemon or personal file is queried by selfcheck. UNKNOWN_SERVICE is NOT evidence
of a Mach policy denial.
The QA HOME/CFFIXED_USER_HOME values are routing hints, not an isolation claim.

A passed selfcheck proves only its actual synthetic controls under this profile.
Read the named stage/error and separate native GUI observations before declaring
any execution safe. Exit 0 without a completed-selfcheck log record is NOT a pass.
)";

#ifdef __APPLE__
namespace {


void record(const std::string &stage, const std::string &detail, int error = 0)
{
    // Values here are guard-controlled strings or hashes, not application output.
    const std::string line = "stage=" + stage + " detail=" + detail + " error=" + std::to_string(error) + '\n';
    writeBytes(STDERR_FILENO, line.data(), line.size());
}

struct Digest {
    CC_SHA256_CTX ctx{};
    Digest() { CC_SHA256_Init(&ctx); }
    void add(const void *data, size_t length) { CC_SHA256_Update(&ctx, data, CC_LONG(length)); }
    void add(const std::string &value) { add(value.data(), value.size()); add("\0", 1); }
    std::string finish() {
        unsigned char digest[CC_SHA256_DIGEST_LENGTH];
        CC_SHA256_Final(digest, &ctx);
        std::string result;
        result.reserve(64);
        for (const auto byte : digest) {
            result += "0123456789abcdef"[byte >> 4];
            result += "0123456789abcdef"[byte & 15];
        }
        return result;
    }
};

std::string metadata(const struct stat &st)
{
    std::string result;
    for (const auto value : {uint64_t(st.st_dev), uint64_t(st.st_ino), uint64_t(st.st_mode),
                            uint64_t(st.st_uid), uint64_t(st.st_gid), uint64_t(st.st_nlink),
                            uint64_t(st.st_size), uint64_t(st.st_mtimespec.tv_sec),
                            uint64_t(st.st_mtimespec.tv_nsec), uint64_t(st.st_ctimespec.tv_sec),
                            uint64_t(st.st_ctimespec.tv_nsec), uint64_t(st.st_flags)})
        result += std::to_string(value) + ':';
    return result;
}

void inspectAcl(acl_t acl, bool requireEmpty = false)
{
    if (!acl) fail("paths", "Cannot inspect an input ACL", errno);
    acl_entry_t entry;
    int next = ACL_FIRST_ENTRY;
    // Darwin's acl_get_entry returns zero on success, -1/EINVAL at the end.
    while (::acl_get_entry(acl, next, &entry) == 0) {
        next = ACL_NEXT_ENTRY;
        acl_tag_t tag;
        if (::acl_get_tag_type(entry, &tag) != 0) {
            const int error = errno;
            ::acl_free(acl);
            fail("paths", "Cannot inspect ACL entry", error);
        }
        // Even read-only ALLOW ACLs are deliberately not inherited as authority.
        // Standard ancestor DENY-delete ACLs do not confer additional access.
        if (requireEmpty || tag != ACL_EXTENDED_DENY) {
            ::acl_free(acl);
            fail("paths", "Extended ACL grants are not accepted on approved paths");
        }
    }
    const int error = errno;
    ::acl_free(acl);
    if (error != EINVAL) fail("paths", "Cannot enumerate a complete input ACL", error);
}

void inspectSecurity(const char *path, int fd, bool requireEmpty);

void noAclGrant(const std::string &path)
{
    inspectSecurity(path.c_str(), -1, false);
}

void noAclGrantFd(int fd)
{
    inspectSecurity(nullptr, fd, false);
}

// Read the security property from a successful stat call. An absent ACL on a
// real file is distinct from a failed stat, including an absent file.
void inspectSecurity(const char *path, int fd, bool requireEmpty)
{
    struct Security { filesec_t value = ::filesec_init(); ~Security() { if (value) ::filesec_free(value); } } sec;
    if (!sec.value) fail("paths", "Cannot allocate file security descriptor", errno);
    struct stat st{};
    const int rc = path ? ::lstatx_np(path, &st, sec.value) : ::fstatx_np(fd, &st, sec.value);
    if (rc != 0) fail("paths", "Cannot inspect file security", errno);
    int present = 0;
    if (::filesec_query_property(sec.value, FILESEC_ACL, &present) != 0)
        fail("paths", "Cannot establish whether an ACL exists", errno);
    if (!present) return;
    acl_t acl = nullptr;
    if (::filesec_get_property(sec.value, FILESEC_ACL, &acl) != 0)
        fail("paths", "Cannot retrieve an existing ACL", errno);
    inspectAcl(acl, requireEmpty);
}

void cleanControlAcl(int fd) { inspectSecurity(nullptr, fd, true); }

void pathAcls(const std::string &path)
{
    for (const auto &parent : ancestors(path)) noAclGrant(parent);
    noAclGrant(path);
}

std::string fileHash(const std::string &path)
{
    const auto expected = pathIdentity(path, false);
    Fd fd(::open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
    struct stat before{};
    if (fd.value < 0 || ::fstat(fd.value, &before) != 0 || metadata(before) != metadata(expected))
        fail("input-identity", "Executable identity changed before hashing", errno);
    Digest digest;
    std::array<char, 65536> buffer{};
    while (true) {
        const auto size = ::read(fd.value, buffer.data(), buffer.size());
        if (size < 0 && errno == EINTR) continue;
        if (size < 0) fail("input-identity", "Cannot hash executable", errno);
        if (!size) break;
        digest.add(buffer.data(), size_t(size));
    }
    struct stat after{};
    if (::fstat(fd.value, &after) != 0 || metadata(before) != metadata(after))
        fail("input-identity", "Executable changed while hashing", errno);
    return digest.finish();
}

std::string fingerprint(const Config &c, const std::string &self)
{
    Digest digest;
    for (const auto &root : codeRoots(c)) {
        if (!c.confined) pathAcls(root);
        tree(root, true, [&](const std::string &path, const struct stat &st, const std::string &link) {
            absolutePath(path);
            if (!S_ISLNK(st.st_mode)) noAclGrant(path);
            digest.add(path);
            digest.add(metadata(st));
            digest.add(link);
        });
    }
    if (!c.confined) pathAcls(self);
    digest.add(self);
    digest.add(metadata(pathIdentity(self, false)));
    return digest.finish();
}

void verifyExecutables(const Config &c, const std::string &self)
{
    for (const auto &path : {self, c.binary})
        if (!(pathIdentity(path, false).st_mode & S_IXUSR)) fail("input-identity", "Main is not executable");
    if (fileHash(self) != c.guardHash || fileHash(c.binary) != c.binaryHash)
        fail("input-identity", "Actual executable bytes do not match the explicit trusted hashes");
    // Installed-module inputs, never an external QML main or a source-tree fallback.
    pathIdentity(c.sdk + "/qml/QtQuick/Controls/Gxde/qmldir", false);
    pathIdentity(c.sdk + "/lib", true);
    pathIdentity(c.qt + "/qml", true);
    pathIdentity(c.qt + "/plugins/platforms/libqcocoa.dylib", false);
    pathIdentity(c.qt + "/lib", true);
}

std::string selfPath(const Config &c, const char *argument)
{
    uint32_t size = 0;
    _NSGetExecutablePath(nullptr, &size);
    std::vector<char> path(size);
    if (_NSGetExecutablePath(path.data(), &size) != 0) fail("input-identity", "Cannot identify the running guard");
    const std::string self = path.data();
    absolutePath(self);
    if (self != argument || !within(self, c.qa + "/work") || self == c.qa + "/work")
        fail("input-identity", "Invoke the actual absolute guard executable below QA/work");
    for (const auto &root : codeRoots(c))
        if (within(self, root)) fail("input-identity", "Guard must not be inside an application or dependency input");
    pathIdentity(self, false);
    return self;
}


void validateQa(const Config &c, bool initial)
{
    const auto root = pathIdentity(c.qa, true, true);
    for (const auto *role : roles) {
        const auto path = c.qa + '/' + role;
        if (pathIdentity(path, true, true).st_dev != root.st_dev)
            fail("paths", "Writable QA roles must stay on the root's filesystem");
        if (initial) pathAcls(path);
    }
    if (initial) {
        pathAcls(c.qa);
        for (const auto *role : roles) {
            // work contains existing build artifacts, not writable runtime state.
            // Inspect only explicit code inputs there; the runtime directory is created fresh.
            if (std::string(role) == "work") continue;
            tree(c.qa + '/' + role, false,
                 [](const std::string &path, const struct stat &, const std::string &) { noAclGrant(path); });
        }
    } else {
        pathIdentity(c.qa + "/appdata/config", true, true);
    }
}

void assignRunIdentity(Config &c)
{
    unsigned char random[16];
    ::arc4random_buf(random, sizeof(random));
    std::string id;
    for (const auto byte : random) {
        id += "0123456789abcdef"[byte >> 4];
        id += "0123456789abcdef"[byte & 15];
    }
    c.control = c.qa + "/work/.gx7-guard-" + id;
    c.log = c.qa + "/evidence/gx7-guard-" + id + ".log";
}

void closeOthers(int keepThrough = STDERR_FILENO)
{
    const int required = ::proc_pidinfo(::getpid(), PROC_PIDLISTFDS, 0, nullptr, 0);
    if (required <= 0) fail("descriptors", "Cannot enumerate own descriptors", errno);
    std::vector<proc_fdinfo> descriptors(size_t(required) / sizeof(proc_fdinfo) + 16);
    const int count = ::proc_pidinfo(::getpid(), PROC_PIDLISTFDS, 0, descriptors.data(), int(descriptors.size() * sizeof(proc_fdinfo)));
    if (count <= 0 || size_t(count) >= descriptors.size() * sizeof(proc_fdinfo)
        || size_t(count) % sizeof(proc_fdinfo))
        fail("descriptors", "Cannot enumerate a complete descriptor set", errno);
    for (size_t i = 0; i < size_t(count) / sizeof(proc_fdinfo); ++i)
        if (int(descriptors[i].proc_fd) > keepThrough) ::close(int(descriptors[i].proc_fd));
}


void routeOutput(int log)
{
    Fd input(aboveStandardDescriptors(::open("/dev/null", O_RDONLY | O_CLOEXEC)));
    if (::dup2(input.value, STDIN_FILENO) < 0
        || ::dup2(log, STDOUT_FILENO) < 0 || ::dup2(log, STDERR_FILENO) < 0)
        fail("descriptors", "Cannot route standard descriptors to approved locations", errno);
}

void checkOutput(const Config &c)
{
    for (const int fd : {STDOUT_FILENO, STDERR_FILENO}) {
        char path[PROC_PIDPATHINFO_MAXSIZE]{};
        struct stat st{};
        if (::fcntl(fd, F_GETPATH, path) != 0 || c.log != path || ::fstat(fd, &st) != 0
            || !S_ISREG(st.st_mode) || st.st_uid != ::geteuid() || st.st_nlink != 1
            || (st.st_mode & 0777) != 0600)
            fail("descriptors", "Guard output is not the private inherited evidence file", errno);
    }
    struct stat actual{}, wanted{};
    if (::fstat(STDIN_FILENO, &actual) != 0 || ::stat("/dev/null", &wanted) != 0
        || !S_ISCHR(actual.st_mode) || actual.st_rdev != wanted.st_rdev)
        fail("descriptors", "Guard stdin is not the null device", errno);
}

void negativeMach(const Config &c)
{
    mach_port_t port = MACH_PORT_NULL;
    const auto service = "invalid.gxde.qa.guard." + runId(c);
    const auto result = ::bootstrap_look_up(bootstrap_port, service.c_str(), &port);
    if (port != MACH_PORT_NULL) ::mach_port_deallocate(::mach_task_self(), port);
    if (result != BOOTSTRAP_NOT_PRIVILEGED)
        fail("negative-synthetic-mach", "Expected policy denial, not an unknown or available service", int(result));
}

void noNetwork(const Config &c, int family, const ControlHandles &h)
{
    const int tmp = h[QaPins::Tmp];
    const std::string stage = family == AF_INET ? "negative-loopback" : "negative-unix-network";
    Fd fd(::socket(family, SOCK_STREAM, 0));
    if (fd.value < 0) {
        if (!permissionDenied(errno)) fail(stage, "Socket failed without proof of policy denial", errno);
        record(stage, "socket-denied", errno);
        return;
    }
    int result;
    std::string path;
    if (family == AF_INET) {
        sockaddr_in address{};
        address.sin_len = sizeof(address);
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        // No connect, listen, payload, existing service, or external address.
        result = ::bind(fd.value, reinterpret_cast<sockaddr *>(&address), sizeof(address));
    } else {
        sockaddr_un address{};
        address.sun_family = AF_UNIX;
        // Darwin has no bindat: cwd is the retained tmp FD, and the address
        // contains exactly one leaf. The policy still names the exact QA socket.
        path = "net-" + runId(c);
        requireAbsentAt(tmp, path);
        std::memcpy(address.sun_path, path.c_str(), path.size() + 1);
        address.sun_len = sizeof(address);
        result = ::bind(fd.value, reinterpret_cast<sockaddr *>(&address), sizeof(address));
    }
    const int error = errno;
    if (result == 0) {
        // No rollback of an unexpected socket by a re-resolved path. Preserve the
        // private failed run for inspection and never try the application.
        fail(stage, "Network bind unexpectedly succeeded");
    }
    if (!permissionDenied(error)) fail(stage, "Bind failed without proof of policy denial", error);
    record(stage, "bind-denied-no-traffic", error);
    if (family == AF_UNIX) {
        const int control = h[ControlHandles::Control];
        const auto ownedSocket = statAt(control, deniedPeerName);
        if (!S_ISSOCK(ownedSocket.st_mode) || ownedSocket.st_uid != ::geteuid() || ownedSocket.st_nlink != 1
            || !S_ISSOCK(statFd(h[ControlHandles::DeniedPeer]).st_mode))
            fail(stage, "Synthetic Unix peer identity changed after listen");
        sockaddr_un address{};
        address.sun_family = AF_UNIX;
        address.sun_len = sizeof(address);
        std::memcpy(address.sun_path, deniedPeerName, sizeof(deniedPeerName));
        if (::fchdir(control) != 0) fail(stage, "Cannot enter the negative peer directory", errno);
        const int connected = ::connect(fd.value, reinterpret_cast<sockaddr *>(&address), sizeof(address));
        const int connectError = errno;
        if (::fchdir(tmp) != 0) fail(stage, "Cannot restore the private socket directory", errno);
        if (connected == 0) fail(stage, "Wrong-path Unix connect unexpectedly succeeded");
        if (!permissionDenied(connectError)) fail(stage, "Wrong-path connect was not denied by policy", connectError);
        record(stage, "wrong-path-connect-denied", connectError);
    }
}

void linkControls(const Config &c, const ControlHandles &h)
{
    const int tmp = h[QaPins::Tmp], control = h[ControlHandles::Control];
    const auto alias = "gx7-alias-" + runId(c);
    const auto target = "../work/" + controlName(c) + "/withheld";
    if (::symlinkat(target.c_str(), tmp, alias.c_str()) == 0) {
        Fd link(::openat(tmp, alias.c_str(), O_SYMLINK | O_CLOEXEC));
        const auto id = statFd(link.value);
        if (!S_ISLNK(id.st_mode) || linkText(tmp, alias, id) != target)
            fail("negative-symlink", "Cannot identify the created control link");
        requireDeniedAt(tmp, alias, O_RDONLY, "negative-symlink-escape");
        removeSameAt(tmp, alias, id);
    } else if (!permissionDenied(errno)) {
        fail("negative-symlink-escape", "Alias was neither freshly created nor denied", errno);
    }
    const auto linked = "gx7-hardlink-" + runId(c);
    const auto source = statAt(control, "readable");
    if (::linkat(control, "readable", tmp, linked.c_str(), 0) == 0) {
        removeSameAt(tmp, linked, source);
        fail("negative-hardlink", "A read-only input could be aliased into writable state");
    }
    if (!permissionDenied(errno)) fail("negative-hardlink", "Expected policy denial", errno);
    record("negative-links", "denied");
}

void desktopIpc(int tmp)
{
    const std::string path = "desktop.sock";
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    address.sun_len = sizeof(address);
    if (path.size() >= sizeof(address.sun_path)) fail("desktop-ipc", "QA socket path exceeds the native limit");
    std::memcpy(address.sun_path, path.c_str(), path.size() + 1);
    requireAbsentAt(tmp, path);
    Fd server(::socket(AF_UNIX, SOCK_STREAM, 0)), client(::socket(AF_UNIX, SOCK_STREAM, 0));
    if (server.value < 0 || client.value < 0) fail("desktop-ipc-socket", "Exact Unix IPC capability is unavailable", errno);
    const timeval limit{1, 0};
    for (const auto fd : {server.value, client.value})
        if (::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit)) != 0
            || ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof(limit)) != 0)
            fail("desktop-ipc-timeout", "Cannot bound synthetic IPC operations", errno);
    if (::bind(server.value, reinterpret_cast<sockaddr *>(&address), sizeof(address)) != 0)
        fail("desktop-ipc-bind", "Exact socket bind is unavailable under this profile", errno);
    const auto created = statAt(tmp, path);
    if (!S_ISSOCK(created.st_mode) || created.st_uid != ::geteuid() || created.st_nlink != 1)
        fail("desktop-ipc", "Cannot identify newly bound socket");
    if (::listen(server.value, 1) != 0) fail("desktop-ipc-listen", "Exact socket listen is unavailable", errno);
    if (::connect(client.value, reinterpret_cast<sockaddr *>(&address), sizeof(address)) != 0)
        fail("desktop-ipc-connect", "Exact socket connect is unavailable", errno);
    Fd accepted(::accept(server.value, nullptr, nullptr));
    if (accepted.value < 0) fail("desktop-ipc-accept", "Exact socket accept is unavailable", errno);
    if (::setsockopt(accepted.value, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit)) != 0)
        fail("desktop-ipc-timeout", "Cannot bound accepted IPC reads", errno);
    char value = 0;
    if (::send(client.value, "g", 1, 0) != 1 || ::recv(accepted.value, &value, 1, 0) != 1 || value != 'g')
        fail("desktop-ipc-data", "Synthetic same-process socket transfer failed", errno);
    removeSameAt(tmp, path, created);
    record("desktop-ipc", "exact-path-bind-listen-connect-accept-transfer-passed;no-Host-contacted");
}

void preflight(const Config &c, const ControlHandles &h)
{
    requireDeniedAt(h[ControlHandles::Control], "withheld", O_WRONLY | O_NOFOLLOW, "negative-default-write");
    requireDeniedAt(h[ControlHandles::Preferences], preferenceName(c), O_RDONLY | O_NOFOLLOW, "negative-preference-read");
    requireDeniedAt(h[ControlHandles::Preferences], preferenceName(c), O_WRONLY | O_NOFOLLOW, "negative-preference-write");
    positiveFiles(c, h);
    linkControls(c, h);
    if (::fchdir(h[QaPins::Tmp]) != 0) fail("cwd", "Cannot anchor Unix control addresses", errno);
    noNetwork(c, AF_INET, h);
    noNetwork(c, AF_UNIX, h);
    if (c.kind == "desktop") desktopIpc(h[QaPins::Tmp]);
    if (::fchdir(h[ControlHandles::Run]) != 0) fail("cwd", "Cannot return to the pinned run directory", errno);
    const auto child = ::fork();
    if (child == 0) ::_exit(97);
    if (child > 0) {
        while (::waitpid(child, nullptr, 0) < 0 && errno == EINTR) {}
        fail("negative-fork", "Child creation unexpectedly succeeded");
    }
    if (!permissionDenied(errno)) fail("negative-fork", "Fork failed without proof of policy denial", errno);
    record("negative-fork", "denied", errno);
}

[[noreturn]] void execute(const std::string &path, std::vector<std::string> arguments, const Config &c)
{
    auto env = environment(c);
    std::vector<char *> argv, envp;
    for (auto &value : arguments) argv.push_back(value.data());
    for (auto &value : env) envp.push_back(value.data());
    argv.push_back(nullptr);
    envp.push_back(nullptr);
    if (!c.confined) record("guard-progress", "calling-sandbox-execve");
    ::execve(path.c_str(), argv.data(), envp.data());
    fail("exec", "Explicit executable could not be executed", errno);
}

int run(int argc, char **argv)
{
    Config c = arguments(argc, argv);
    if (::getuid() == 0 || ::getuid() != ::geteuid() || ::getgid() != ::getegid())
        fail("identity", "Only an ordinary, non-set-id invoking user is accepted");
    ::umask(0077);
    struct rlimit core{0, 0};
    if (!c.confined) {
        if (::setrlimit(RLIMIT_CORE, &core) != 0) fail("process", "Cannot disable core dumps", errno);
        sigset_t empty;
        (void)sigemptyset(&empty);
        if (::sigprocmask(SIG_SETMASK, &empty, nullptr) != 0)
            fail("process", "Cannot reset the inherited signal mask", errno);
        struct sigaction normal{};
        normal.sa_handler = SIG_DFL;
        (void)sigemptyset(&normal.sa_mask);
        for (int signal = 1; signal < NSIG; ++signal)
            if (signal != SIGKILL && signal != SIGSTOP && ::sigaction(signal, &normal, nullptr) != 0)
                fail("process", "Cannot reset an inherited signal disposition", errno);
    } else if (::getrlimit(RLIMIT_CORE, &core) != 0 || core.rlim_cur != 0 || core.rlim_max != 0) {
        fail("process", "Core dumps were not disabled before confinement", errno);
    }
    const auto self = selfPath(c, argv[0]);
    validateInputBoundaries(c, self);
    validateQa(c, !c.confined);
    if (!c.confined) {
        verifyExecutables(c, self);
        c.inputs = fingerprint(c, self);
        if (::access("/usr/bin/sandbox-exec", X_OK) != 0)
            fail("enforcement-unavailable", "Existing /usr/bin/sandbox-exec is unavailable", errno);
        const auto sandbox = pathIdentity("/usr/bin/sandbox-exec", false);
        if (sandbox.st_uid != 0)
            fail("enforcement-unavailable", "Existing sandbox-exec is not a system-owned regular executable");
        closeOthers();
        const QaPins pins(c.qa, noAclGrantFd);
        assignRunIdentity(c);
        const PreparedControls prepared(c, pins, noAclGrantFd);
        routeOutput(prepared.log.value);
        if (::fchdir(prepared.run.value) != 0) fail("cwd", "Cannot enter the pinned run directory", errno);
        record("sandbox-exec-attempt", "deny-default-inline-profile;software-rendering;signature-unchanged");
        record("operator-source-receipt", c.revision);
        record("main-sha256", c.binaryHash);
        record("guard-sha256", c.guardHash);
        const auto profile = policy(c, self);
        Digest digest;
        digest.add(profile.data(), profile.size());
        record("policy-sha256", digest.finish());
        std::vector<std::string> args{"/usr/bin/sandbox-exec", "-p", profile, self};
        for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
        args.insert(args.end(), {"--_confined", "--_control", c.control, "--_log", c.log, "--_inputs", c.inputs});
        record("guard-progress", "begin-fd-handoff");
        prepared.handles.passToExec();
        record("guard-progress", "fd-handoff-returned");
        closeOthers(ControlHandles::inherited().fd.back());
        // Keep prepared and pins alive until exec; destructors must not close remapped slots.
        execute("/usr/bin/sandbox-exec", std::move(args), c);
    }
    const auto handles = ControlHandles::inherited();
    checkOutput(c);
    record("guard-progress", "reentry-output-validated");
    closeOthers(handles.fd.back());
    return checkedAction(c.action, [&] {
        verifyHandles(c, handles);
        requireChild(handles[QaPins::Evidence], "gx7-guard-" + runId(c) + ".log", STDERR_FILENO, false);
        requireChild(handles[QaPins::Evidence], "gx7-guard-" + runId(c) + ".log", STDOUT_FILENO, false);
        record("guard-progress", "reentry-handles-validated");
        readRestriction(handles, cleanControlAcl);
        negativeMach(c);
        record("guard-progress", "read-and-mach-checks-returned");
        if (fingerprint(c, self) != c.inputs) fail("input-identity", "Dependency or bundle identities changed across confinement");
        verifyExecutables(c, self);
        record("read-only-proof", "distinct-readable-and-denied-owner-files;synthetic-mach-denied;inputs-matched");
    }, [&] {
        preflight(c, handles);
        record("controls-passed", "synthetic-policy-controls-only;proxy-internals-and-GUI-not-certified");
        if (c.action == "selfcheck") record("completed-selfcheck", "no-GUI-started");
    }, [&] {
        mach_port_t display = MACH_PORT_NULL;
        const auto status = ::bootstrap_look_up(bootstrap_port, "com.apple.windowserver.active", &display);
        if (status != KERN_SUCCESS || display == MACH_PORT_NULL)
            fail("display-capability", "Existing WindowServer endpoint is unavailable under this same profile", int(status));
        ::mach_port_deallocate(::mach_task_self(), display);
        record("exec-attempt", "same-process-same-policy;fixed-argv;GUI-result-not-yet-known");
        Fd log(freshFileAt(handles[QaPins::Evidence], "gx7-app-" + runId(c) + ".log", true, noAclGrantFd));
        routeOutput(log.value);
        closeOthers();
        execute(c.binary, applicationArguments(c), c);
    });
}

} // namespace
#endif

int main(int argc, char **argv)
{
    if (argc == 2 && std::string(argv[1]) == "--help") {
        std::fputs(usage, stdout);
        return 0;
    }
#ifdef __APPLE__
    try {
        return run(argc, argv);
    } catch (const Failure &error) {
        std::fprintf(stderr, "stage=%s detail=%s error=%d\n", error.stage.c_str(), error.what(), error.error);
        return 2;
    }
#else
    (void)argc;
    (void)argv;
    std::fputs("stage=enforcement-unavailable detail=Darwin-sandbox-exec-required;GUI-not-started error=0\n", stderr);
    return 2;
#endif
}
