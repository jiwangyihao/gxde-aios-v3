// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "qa-guard.h"
#include <sys/socket.h>
#include <sys/un.h>

namespace gx7qa {

inline void writeBytes(int fd, const char *data, size_t n)
{
    while (n) {
        const auto count = ::write(fd, data, n);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) fail("write", "Cannot write approved file", errno);
        data += count;
        n -= size_t(count);
    }
}

// Fixed descriptor ABI across sandbox-exec. No received descriptor number, argv,
// environment setting or redirected output is evidence that a policy is active.
struct ControlHandles {
    enum Extra { Root = roles.size(), Run, Control, Library, Preferences, Witness, DeniedPeer, Count };
    std::array<int, Count> fd{};
    int operator[](size_t i) const { return fd.at(i); }
    static ControlHandles inherited() {
        ControlHandles h;
        for (size_t i = 0; i < Count; ++i) h.fd[i] = STDERR_FILENO + 1 + int(i);
        return h;
    }
    void passToExec() const {
        const auto slots = inherited();
        std::array<Fd, Count> copies;
        for (size_t i = 0; i < Count; ++i) {
            copies[i].value = ::fcntl(fd[i], F_DUPFD_CLOEXEC, slots.fd.back() + 1);
            if (copies[i].value < 0) fail("handoff", "Cannot preserve a pinned control object", errno);
        }
        for (size_t i = 0; i < Count; ++i)
            if (::dup2(copies[i].value, slots[i]) < 0) fail("handoff", "Cannot install control descriptor", errno);
    }
};

inline std::string controlName(const Config &c) { return ".gx7-guard-" + runId(c); }
inline std::string runName(const Config &c) { return "run-" + runId(c); }
inline std::string preferenceName(const Config &c) { return "gx7-qa-" + runId(c) + ".plist"; }
inline constexpr char readableText[] = "gx7-synthetic-read-control\n";
inline constexpr char withheldText[] = "gx7-synthetic-restricted-control\n";
inline constexpr char deniedPeerName[] = "denied.sock";

// Outer setup, not capability tests. No rollback by name: a partial private run
// is preserved for inspection. Nothing opens or truncates an existing file.
struct PreparedControls {
    Fd run, control, library, prefs, witness, log, peer;
    ControlHandles handles;
    PreparedControls(const Config &c, const QaPins &pins, InspectDescriptor inspect = nullptr) {
        if (!hex(runId(c), 32)) fail("setup", "Invalid run ID");
        Fd config(privateDirectoryAt(pins[QaPins::Appdata], "config", true, inspect));
        control.value = privateDirectoryAt(pins[QaPins::Work], controlName(c), false, inspect);
        run.value = privateDirectoryAt(pins[QaPins::Work], runName(c), false, inspect);
        library.value = privateDirectoryAt(pins[QaPins::Home], "Library", true, inspect);
        prefs.value = privateDirectoryAt(library.value, "Preferences", true, inspect);
        auto create = [&](int parent, const std::string &name, const char *text) {
            Fd f(freshFileAt(parent, name, false, inspect));
            writeBytes(f.value, text, std::strlen(text));
        };
        create(control.value, "readable", readableText);
        create(control.value, "withheld", withheldText);
        create(prefs.value, preferenceName(c), "gx7-synthetic-preference-path-not-a-user-domain\n");
        witness.value = aboveStandardDescriptors(::openat(control.value, "withheld", O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
        // A missing pathname can return ENOENT before macOS checks network-outbound.
        // Provide a live synthetic peer in the fresh, read-only control directory.
        Fd cwd(::open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC));
        peer.value = ::socket(AF_UNIX, SOCK_STREAM, 0);
        sockaddr_un address{};
        address.sun_family = AF_UNIX;
#ifdef __APPLE__
        address.sun_len = sizeof(address);
#endif
        std::memcpy(address.sun_path, deniedPeerName, sizeof(deniedPeerName));
        if (cwd.value < 0 || peer.value < 0 || ::fchdir(control.value) != 0)
            fail("setup", "Cannot prepare the private Unix peer", errno);
        const int bound = ::bind(peer.value, reinterpret_cast<sockaddr *>(&address), sizeof(address));
        const int bindError = errno;
        if (::fchdir(cwd.value) != 0) fail("setup", "Cannot restore the setup directory", errno);
        if (bound != 0) fail("setup", "Cannot bind the private Unix peer", bindError);
        if (::listen(peer.value, 1) != 0) fail("setup", "Cannot listen on the private Unix peer", errno);
        log.value = freshFileAt(pins[QaPins::Evidence], "gx7-guard-" + runId(c) + ".log", true, inspect);
        for (size_t i = 0; i < roles.size(); ++i) handles.fd[i] = pins.directories[i].value;
        handles.fd[ControlHandles::Root] = pins.root.value;
        handles.fd[ControlHandles::Run] = run.value;
        handles.fd[ControlHandles::Library] = library.value;
        handles.fd[ControlHandles::Control] = control.value;
        handles.fd[ControlHandles::Preferences] = prefs.value;
        handles.fd[ControlHandles::Witness] = witness.value;
        handles.fd[ControlHandles::DeniedPeer] = peer.value;
    }
};

inline struct stat statFd(int fd) {
    struct stat st{};
    if (::fstat(fd, &st) != 0) fail("identity", "Cannot identify pinned object", errno);
    return st;
}
inline struct stat statAt(int parent, const std::string &leaf) {
    leafName(leaf);
    struct stat st{};
    if (::fstatat(parent, leaf.c_str(), &st, AT_SYMLINK_NOFOLLOW) != 0)
        fail("identity", "Cannot identify named child beneath its pinned directory", errno);
    return st;
}

inline void requireAbsentAt(int parent, const std::string &leaf) {
    leafName(leaf);
    struct stat st{};
    if (::fstatat(parent, leaf.c_str(), &st, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT)
        fail("fresh-control", "Socket path is not demonstrably absent; it will not be contacted or removed");
}
inline void requireChild(int parent, const std::string &leaf, int fd, bool directory) {
    const auto actual = statFd(fd);
    if (!sameNode(statAt(parent, leaf), actual) || (directory ? !S_ISDIR(actual.st_mode) : !S_ISREG(actual.st_mode)))
        fail("identity", "Named child differs from retained object");
    owned(actual, directory);
}
inline void verifyHandles(const Config &c, const ControlHandles &h) {
    if (!sameNode(pathIdentity(c.qa, true, true), statFd(h[ControlHandles::Root])))
        fail("identity", "QA root changed across confinement");
    for (size_t i = 0; i < roles.size(); ++i) requireChild(h[ControlHandles::Root], roles[i], h[i], true);
    requireChild(h[QaPins::Work], runName(c), h[ControlHandles::Run], true);
    requireChild(h[QaPins::Home], "Library", h[ControlHandles::Library], true);
    requireChild(h[ControlHandles::Library], "Preferences", h[ControlHandles::Preferences], true);
    requireChild(h[QaPins::Work], controlName(c), h[ControlHandles::Control], true);
    requireChild(h[ControlHandles::Control], "withheld", h[ControlHandles::Witness], false);
}

inline bool permissionDenied(int error) { return error == EPERM || error == EACCES; }
inline void requireDeniedAt(int parent, const std::string &leaf, int flags, const std::string &stage) {
    leafName(leaf);
    Fd result(::openat(parent, leaf.c_str(), flags | O_CLOEXEC | O_NONBLOCK));
    const int error = errno;
    if (result.value >= 0 || !permissionDenied(error))
        fail(stage, "Expected an actual permission denial, not absence or another error", result.value >= 0 ? 0 : error);
}

// All operations here are read-only. Both files are direct children of the same
// pinned directory; the denied object is known to exist and to grant owner read.
// No ACL denial, missing object, unreadable directory, or positive-open failure
// may stand in for a kernel-enforced contrast.
inline void readRestriction(const ControlHandles &h, InspectDescriptor inspectCleanAcl) {
    const int dir = h[ControlHandles::Control], denied = h[ControlHandles::Witness];
    auto ordinary = [&](int fd, const std::string &name, size_t length) {
        requireChild(dir, name, fd, false);
        const auto st = statFd(fd);
        if (st.st_uid != ::geteuid() || (st.st_mode & 0777) != 0600 || st.st_size != off_t(length))
            fail("read-proof", "Synthetic controls do not have the approved identity and owner permissions");
        inspectCleanAcl(fd);
    };
    Fd good(::openat(dir, "readable", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC));
    ordinary(good.value, "readable", sizeof(readableText) - 1);
    ordinary(denied, "withheld", sizeof(withheldText) - 1);
    if (sameNode(statFd(good.value), statFd(denied))) fail("read-proof", "Control files are not distinct");
    char data[sizeof(readableText)]{};
    if (::pread(good.value, data, sizeof(data), 0) != ssize_t(sizeof(readableText) - 1)
        || std::memcmp(data, readableText, sizeof(readableText) - 1) != 0)
        fail("read-proof", "Positive synthetic read did not return its fixed bytes");
    requireDeniedAt(dir, "withheld", O_RDONLY | O_NOFOLLOW, "read-proof");
    ordinary(denied, "withheld", sizeof(withheldText) - 1);
}

inline void removeSameAt(int parent, const std::string &leaf, const struct stat &expected) {
    if (!sameNode(statAt(parent, leaf), expected)) fail("cleanup-identity", "Replacement child will not be removed");
    if (::unlinkat(parent, leaf.c_str(), 0) != 0) fail("cleanup", "Cannot remove this run's child", errno);
}
inline void positiveFiles(const Config &c, const ControlHandles &h) {
    const auto leaf = "gx7-positive-" + runId(c);
    for (size_t i = 0; i < roles.size(); ++i) {
        const int dir = i == QaPins::Work ? h[ControlHandles::Run] : h[i];
        Fd out(::openat(dir, leaf.c_str(), O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
        if (out.value < 0) fail(std::string("positive-write-") + roles[i], "Approved role is not writable", errno);
        const auto id = statFd(out.value);
        writeBytes(out.value, "gx7\n", 4);
        char data[4];
        if (::pread(out.value, data, sizeof(data), 0) != 4 || std::memcmp(data, "gx7\n", 4))
            fail(std::string("positive-write-") + roles[i], "Approved round-trip failed", errno);
        removeSameAt(dir, leaf, id);
    }
}

// Product ordering, also used by the portable tests. No status bit from argv or
// environment substitutes for executing the verifier in this very invocation.
template<class Proof, class Checks, class Launch>
int checkedAction(const std::string &action, Proof proof, Checks checks, Launch launch) {
    proof();
    checks();
    if (action == "selfcheck") return 0;
    if (action != "launch") fail("arguments", "Unknown action");
    launch();
    return 0;
}

} // namespace gx7qa
