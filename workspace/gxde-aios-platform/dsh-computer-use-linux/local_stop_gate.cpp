#include "local_stop_gate.h"

#include <array>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <limits>
#include <limits.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

namespace gxde::platform::detail {
namespace {
constexpr char Directory[] = "gxde-computer-use";
constexpr char Journal[] = "stop.journal";
constexpr std::uint64_t Magic = 0x4758444553545031ULL; // GXDESTP1
constexpr std::uint64_t Initial = 0, Stop = 1, Reset = 2;
using Record = std::array<std::uint64_t, 4>;
constexpr off_t RecordSize = sizeof(Record);
constexpr int DirectoryFlags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC;
constexpr int JournalFlags = O_RDWR | O_APPEND | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK;

class Descriptor final {
public:
    explicit Descriptor(int fd = -1) noexcept : fd_(fd) {}
    ~Descriptor() { if (fd_ >= 0) ::close(fd_); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
    int get() const noexcept { return fd_; }
    int release() noexcept { const int fd = fd_; fd_ = -1; return fd; }
    void reset(int fd) noexcept { if (fd_ >= 0) ::close(fd_); fd_ = fd; }
private:
    int fd_;
};

bool sync(int fd) noexcept {
    int result;
    do { result = ::fsync(fd); } while (result < 0 && errno == EINTR);
    return result == 0;
}

bool pathDirectory(const struct stat &st, uid_t user) noexcept {
    // Root's sticky /tmp is safe to traverse to a user-owned private directory.
    return S_ISDIR(st.st_mode) && st.st_nlink != 0 && (st.st_uid == user || st.st_uid == 0)
        && (!(st.st_mode & 0022) || (st.st_uid == 0 && (st.st_mode & S_ISVTX)));
}

bool stateDirectory(const struct stat &st, uid_t user) noexcept {
    return S_ISDIR(st.st_mode) && st.st_nlink != 0 && st.st_uid == user && !(st.st_mode & 0022);
}

bool privateDirectory(const struct stat &st, uid_t user) noexcept {
    return stateDirectory(st, user) && (st.st_mode & 07777) == 0700;
}

bool privateFile(const struct stat &st, uid_t user) noexcept {
    return S_ISREG(st.st_mode) && st.st_uid == user && st.st_nlink == 1 && (st.st_mode & 07777) == 0600;
}

bool statePath(char (&path)[PATH_MAX]) noexcept {
    const char *base = std::getenv("XDG_STATE_HOME");
    const bool fallback = !base || base[0] != '/';
    if (fallback) base = std::getenv("HOME");
    if (!base || base[0] != '/') return false;
    const auto size = ::strnlen(base, sizeof(path));
    constexpr char Suffix[] = "/.local/state";
    const auto suffixSize = fallback ? sizeof(Suffix) : std::size_t(1);
    if (size >= sizeof(path) || suffixSize > sizeof(path) - size) return false;
    std::memcpy(path, base, size);
    if (fallback) std::memcpy(path + size, Suffix, sizeof(Suffix));
    else path[size] = '\0';
    return true;
}

int openStateDirectory(char *path, uid_t user) noexcept {
    Descriptor current(::open("/", DirectoryFlags));
    struct stat st{};
    if (current.get() < 0 || ::fstat(current.get(), &st) != 0 || !pathDirectory(st, user)) return -1;
    for (char *part = path + 1; *part;) {
        if (*part == '/') { ++part; continue; }
        char *end = std::strchr(part, '/');
        if (end) *end = '\0';
        if (std::strcmp(part, ".") == 0 || std::strcmp(part, "..") == 0) return -1;
        Descriptor next(::openat(current.get(), part, DirectoryFlags));
        if (next.get() < 0 && errno == ENOENT) {
            const bool created = ::mkdirat(current.get(), part, 0700) == 0;
            if (!created && errno != EEXIST) return -1;
            if (created && !sync(current.get())) return -1;
            next.reset(::openat(current.get(), part, DirectoryFlags));
        }
        if (next.get() < 0 || ::fstat(next.get(), &st) != 0 || !pathDirectory(st, user)) return -1;
        current.reset(next.release());
        if (!end) break;
        part = end + 1;
    }
    if (::fstat(current.get(), &st) != 0 || !stateDirectory(st, user)) return -1;
    return current.release();
}

bool atomicAppendFilesystem(int fd) noexcept {
    struct statfs fs{};
    if (::fstatfs(fd, &fs) != 0) return false;
    // Remote/FUSE filesystems can emulate O_APPEND with a racy seek + write.
    // Do not silently weaken the stop/reset protocol on an unknown filesystem.
    switch (fs.f_type) {
    case EXT4_SUPER_MAGIC:
    case BTRFS_SUPER_MAGIC:
    case XFS_SUPER_MAGIC:
    case F2FS_SUPER_MAGIC:
    case TMPFS_MAGIC:
    case RAMFS_MAGIC:
    case OVERLAYFS_SUPER_MAGIC:
        return true;
    default:
        return false;
    }
}

Record record(std::uint64_t kind, std::uint64_t predecessor = 0) noexcept {
    return {Magic, kind, predecessor, ~(Magic ^ kind ^ predecessor)};
}

bool writeRecord(int fd, const Record &value) noexcept {
    ssize_t count;
    // Exactly one append; completing a short write could interleave two records.
    do { count = ::write(fd, value.data(), sizeof(value)); } while (count < 0 && errno == EINTR);
    return count == RecordSize;
}

bool readRecord(int fd, off_t offset, Record &value) noexcept {
    ssize_t count;
    do { count = ::pread(fd, value.data(), sizeof(value), offset); } while (count < 0 && errno == EINTR);
    return count == RecordSize && value[0] == Magic && value[3] == ~(value[0] ^ value[1] ^ value[2]);
}

int publishInitialDirectory(int parent, uid_t user) noexcept {
    if (!atomicAppendFilesystem(parent)) return -1;
    std::array<unsigned char, 16> nonce{};
    ssize_t count;
    do { count = ::getrandom(nonce.data(), nonce.size(), 0); } while (count < 0 && errno == EINTR);
    if (count != static_cast<ssize_t>(nonce.size())) return -1;
    constexpr char Prefix[] = ".gxde-stop-";
    constexpr char Hex[] = "0123456789abcdef";
    char name[sizeof(Prefix) + 2 * sizeof(nonce)]{};
    std::memcpy(name, Prefix, sizeof(Prefix) - 1);
    for (std::size_t i = 0; i < nonce.size(); ++i) {
        name[sizeof(Prefix) - 1 + 2 * i] = Hex[nonce[i] >> 4];
        name[sizeof(Prefix) + 2 * i] = Hex[nonce[i] & 15];
    }
    if (::mkdirat(parent, name, 0700) != 0) return -1;
    Descriptor staging(::openat(parent, name, DirectoryFlags));
    Descriptor journal;
    struct stat st{};
    bool complete = staging.get() >= 0 && ::fstat(staging.get(), &st) == 0 && privateDirectory(st, user);
    if (complete) {
        journal.reset(::openat(staging.get(), Journal, JournalFlags | O_CREAT | O_EXCL, 0600));
        complete = journal.get() >= 0 && ::fstat(journal.get(), &st) == 0 && privateFile(st, user)
            && writeRecord(journal.get(), record(Initial)) && sync(journal.get()) && sync(staging.get());
    }
    int winner = -1;
    if (complete) {
        // A paused initializer exposes no partially initialized canonical state.
        // An independent stop can publish its own complete profile; a resumed
        // initializer must then use that winner, never replace it with clear.
        if (::syscall(SYS_renameat2, parent, name, parent, Directory, RENAME_NOREPLACE) == 0) {
            if (!sync(parent)) {
                if (::ftruncate(journal.get(), 0) == 0) sync(journal.get());
                return -1;
            }
            return staging.release();
        }
        if (errno == EEXIST) winner = ::openat(parent, Directory, DirectoryFlags);
    }
    // Only our unpublished staging entries are removed; crash leftovers are
    // harmless and are never mistaken for permission to reset canonical state.
    if (staging.get() >= 0) ::unlinkat(staging.get(), Journal, 0);
    ::unlinkat(parent, name, AT_REMOVEDIR);
    return winner;
}
} // namespace

LocalStopGate::LocalStopGate() noexcept {
    user_ = ::getuid();
    if (user_ != ::geteuid() || ::getgid() != ::getegid()) return;
    char path[PATH_MAX];
    if (!statePath(path)) return;
    parent_ = openStateDirectory(path, user_);
    if (parent_ < 0) return;
    directory_ = ::openat(parent_, Directory, DirectoryFlags);
    if (directory_ < 0 && errno == ENOENT) directory_ = publishInitialDirectory(parent_, user_);
    struct stat st{};
    if (directory_ < 0 || ::fstat(directory_, &st) != 0 || !privateDirectory(st, user_)
        || !atomicAppendFilesystem(directory_)) return;
    directoryDevice_ = st.st_dev;
    directoryInode_ = st.st_ino;
    // Existing namespaces are never initialized or repaired implicitly.
    journal_ = ::openat(directory_, Journal, JournalFlags);
    if (journal_ < 0 || ::fstat(journal_, &st) != 0 || !privateFile(st, user_)) return;
    // Another initializer may have published and then paused before syncing the
    // rename. Every opener makes that publication durable without waiting on it.
    if (!sync(directory_) || !sync(parent_)) return;
    journalDevice_ = st.st_dev;
    journalInode_ = st.st_ino;
    unusable_.store(false);
    View view;
    if (!inspect(view)) return;
    generation_ = view.generation;
    wasStopped_ = view.stopped;
    latched_.store(view.stopped);
}

LocalStopGate::~LocalStopGate() {
    if (journal_ >= 0) ::close(journal_);
    if (directory_ >= 0) ::close(directory_);
    if (parent_ >= 0) ::close(parent_);
}

bool LocalStopGate::fail() const noexcept {
    unusable_.store(true);
    latched_.store(true);
    return false;
}

bool LocalStopGate::inspect(View &view) const noexcept {
    if (unusable_.load()) return false;
    struct stat parent{}, directory{}, named{}, file{};
    if (::fstat(parent_, &parent) != 0 || !stateDirectory(parent, user_)
        || ::fstatat(parent_, Directory, &directory, AT_SYMLINK_NOFOLLOW) != 0
        || !privateDirectory(directory, user_) || directory.st_dev != directoryDevice_ || directory.st_ino != directoryInode_
        || ::fstatat(directory_, Journal, &named, AT_SYMLINK_NOFOLLOW) != 0 || !privateFile(named, user_)
        || named.st_dev != journalDevice_ || named.st_ino != journalInode_
        || ::fstat(journal_, &file) != 0 || !privateFile(file, user_)
        || file.st_size < RecordSize || file.st_size % RecordSize != 0
        || file.st_size > std::numeric_limits<off_t>::max() - RecordSize) return fail();
    Record first{}, last{};
    if (!readRecord(journal_, 0, first) || first != record(Initial)) return fail();
    if (file.st_size == RecordSize) last = first;
    else if (!readRecord(journal_, file.st_size - RecordSize, last)) return fail();
    view.generation = static_cast<std::uint64_t>(file.st_size);
    if (last[1] == Initial && file.st_size == RecordSize) view.stopped = false;
    else if (last[1] == Stop && last[2] == 0) view.stopped = true;
    else if (last[1] == Reset && last[2] >= static_cast<std::uint64_t>(RecordSize)
             && last[2] % RecordSize == 0 && last[2] <= view.generation - RecordSize) {
        // An append is atomic, not a compare-and-swap. A reset clears only if
        // NOTHING was appended after the stopped snapshot the user confirmed.
        // A racing/stale reset record therefore remains a stop, not a clear.
        view.stopped = last[2] != view.generation - RecordSize;
    } else return fail();
    return true;
}

bool LocalStopGate::valid() const noexcept {
    View view;
    if (!inspect(view)) return false;
    if (view.generation != generation_ || view.stopped) latched_.store(true);
    return true;
}

bool LocalStopGate::blocked() const noexcept {
    if (latched_.load()) return true;
    View view;
    if (!inspect(view)) return true;
    if (view.generation != generation_ || view.stopped) latched_.store(true);
    return latched_.load();
}

bool LocalStopGate::append(bool clearing, std::uint64_t expected) noexcept {
    if (writeRecord(journal_, record(clearing ? Reset : Stop, expected)) && sync(journal_)) return true;
    // ENOSPC/short writes must not leave an apparently clear healthy journal.
    // Truncation needs no new data blocks and deliberately makes every reader
    // fail closed. If storage cannot even do that, report failure to the caller;
    // never claim that a global stop was persisted on unwritable storage.
    if (::ftruncate(journal_, 0) == 0) sync(journal_);
    return fail();
}

bool LocalStopGate::trip() noexcept {
    latched_.store(true);
    View view;
    if (!inspect(view) || !append(false, 0)) return false;
    return inspect(view);
}

bool LocalStopGate::reset() noexcept {
    if (!wasStopped_) return false;
    View view;
    if (!inspect(view) || !view.stopped || view.generation != generation_) return false;
    if (!append(true, generation_) || !inspect(view)) return false;
    // A concurrent stop wins even when it landed between the precheck and append.
    return !view.stopped && view.generation == generation_ + RecordSize;
}

} // namespace gxde::platform::detail
