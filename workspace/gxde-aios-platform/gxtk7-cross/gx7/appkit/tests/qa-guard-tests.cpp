// SPDX-License-Identifier: GPL-3.0-or-later
// Portable edge-case tests only. Native enforcement is tested by qa-launch selfcheck,
// never simulated by these tests. Pass an existing authorized scratch parent as argv[1].
#include "../qa-controls.h"

#include <filesystem>
#include <fstream>
#include <iostream>
#ifdef __linux__
#include <linux/landlock.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <sys/xattr.h>
#endif

using namespace gx7qa;
namespace fs = std::filesystem;

namespace {
void check(bool condition, const std::string &message)
{
    if (!condition) throw std::runtime_error(message);
}

template<class Function>
void rejected(Function function, const std::string &stage, const std::string &detail = {})
{
    try {
        function();
    } catch (const Failure &error) {
        check(error.stage == stage, "Wrong rejection stage: " + error.stage);
        check(detail.empty() || std::string(error.what()).find(detail) != std::string::npos,
              "Wrong rejection reason: " + std::string(error.what()));
        return;
    }
    throw std::runtime_error("Unsafe operation was accepted: " + stage + " " + detail);
}

struct Fixture {
    std::string root;
    explicit Fixture(const std::string &parent) {
        auto pattern = parent + "/gx7-guard-tests-XXXXXX";
        if (!::mkdtemp(pattern.data())) throw std::runtime_error("Cannot create private test fixture");
        root = pattern;
    }
    ~Fixture() { std::error_code error; fs::remove_all(root, error); }
    std::string path(const std::string &name) const { return root + '/' + name; }
    void directory(const std::string &name) {
        fs::create_directories(path(name));
        check(::chmod(path(name).c_str(), 0700) == 0, "Cannot make fixture directory private");
    }
    void file(const std::string &name, const std::string &contents = "synthetic-input\n") {
        std::ofstream stream(path(name), std::ios::binary);
        stream << contents;
        stream.close();
        check(bool(stream), "Cannot create fixture input");
    }
    void link(const std::string &target, const std::string &name) {
        check(::symlink(target.c_str(), path(name).c_str()) == 0, "Cannot create fixture symlink");
    }
};

std::vector<std::string> cli(const std::string &base)
{
    return {base + "/qa/work/guard", "--qa-root", base + "/qa", "--qt-root", base + "/qt",
            "--sdk-root", base + "/sdk", "--app-root", base + "/consumer.app",
            "--binary", base + "/consumer.app/Contents/MacOS/gx7-installed-consumer",
            "--binary-sha256", std::string(64, '1'), "--guard-sha256", std::string(64, '2'),
            "--source-revision", std::string(40, 'a'), "--consumer-mode", "exercise"};
}

void option(std::vector<std::string> &args, const std::string &key, const std::string &value)
{
    const auto found = std::find(args.begin(), args.end(), key);
    check(found != args.end() && found + 1 != args.end(), "Missing test argument");
    *(found + 1) = value;
}

Config parse(std::vector<std::string> values)
{
    std::vector<char *> pointers;
    for (auto &value : values) pointers.push_back(value.data());
    return arguments(int(pointers.size()), pointers.data());
}

void commandBoundaries(const Fixture &f)
{
    const auto original = cli(f.root);
    for (const auto &bad : {std::string("relative"), f.root + "/qa/", f.root + "/qa/../other",
                           f.root + "//qa", f.root + "/qa:other", f.root + "/qa\nother"}) {
        auto args = original;
        option(args, "--qa-root", bad);
        rejected([&] { parse(args); }, "arguments");
    }
    auto args = original;
    option(args, "--binary", f.root + "/consumer.app/Contents/MacOS/another-main");
    rejected([&] { parse(args); }, "arguments", "named main");
    args = original;
    option(args, "--binary-sha256", std::string(63, '1'));
    rejected([&] { parse(args); }, "arguments", "hashes");
    args = original;
    option(args, "--sdk-root", f.root + "/qt/nested-sdk");
    rejected([&] { parse(args); }, "arguments", "disjoint");
    args = original;
    option(args, "--sdk-root", f.root + "/qa");
    rejected([&] { parse(args); }, "arguments", "contain the QA root");
    args = original;
    option(args, "--sdk-root", f.root + "/qa/home/sdk");
    rejected([&] { parse(args); }, "arguments", "below work");
    args = original;
    args.insert(args.end(), {"--qa-root", f.root + "/other"});
    rejected([&] { parse(args); }, "arguments", "Duplicate");
    args = original;
    args.insert(args.end(), {"--", "--qml-main", f.root + "/untrusted.qml"});
    rejected([&] { parse(args); }, "arguments", "Unknown");
    args = original;
    args.insert(args.end(), {"--icu-root", f.root + "/icu"});
    rejected([&] { parse(args); }, "arguments", "not consumer");
    args = original;
    args.insert(args.end(), {"--_control", f.root + "/qa/work/forged"});
    rejected([&] { parse(args); }, "arguments", "not a public");

    auto c = parse(original);
    c.control = c.qa + "/work/.gx7-guard-" + std::string(32, 'a');
    const auto fixed = applicationArguments(c);
    check(fixed == std::vector<std::string>{c.binary, "--qml-root", c.sdk + "/qml", "--mode", "exercise",
          "--evidence", c.qa + "/evidence/gx7-consumer-" + std::string(32, 'a') + ".json"},
          "Consumer argv lost the installed-only module boundary");
    check(!within(c.qa + "/work/build", runtimeWork(c)) && within(runtimeWork(c) + "/scratch", runtimeWork(c)),
          "Build inputs were confused with the fresh runtime work scope");
}

void environmentBoundaries(const Fixture &f)
{
    auto c = parse(cli(f.root));
    ::setenv("DYLD_INSERT_LIBRARIES", "/not-an-approved-library", 1);
    ::setenv("GXDE_DSH_LAUNCH_URL", "do-not-forward", 1);
    ::setenv("QML2_IMPORT_PATH", "/not-an-approved-module", 1);
    ::setenv("HTTP_PROXY", "do-not-forward", 1);
    std::map<std::string, std::string> values;
    for (const auto &entry : environment(c)) {
        const auto split = entry.find('=');
        check(split != std::string::npos, "Invalid child environment entry");
        check(values.emplace(entry.substr(0, split), entry.substr(split + 1)).second, "Duplicate child environment key");
    }
    for (const auto *forbidden : {"DYLD_INSERT_LIBRARIES", "GXDE_DSH_LAUNCH_URL", "QML2_IMPORT_PATH", "HTTP_PROXY"})
        check(!values.count(forbidden), "An inherited code/Host/network override reached the child");
    check(values.at("HOME") == c.qa + "/home" && values.at("TMPDIR") == c.qa + "/tmp"
          && values.at("GXDE_MACOS_QA_ROOT") == c.qa, "Shared QA environment escaped its roles");
    check(values.at("XDG_DATA_HOME") == c.qa + "/appdata"
          && values.at("XDG_CONFIG_HOME") == c.qa + "/appdata/config"
          && values.at("XDG_CACHE_HOME") == c.qa + "/cache", "Appdata/config/cache roles were conflated");
    check(values.at("QML_IMPORT_PATH") == c.sdk + "/qml:" + c.qt + "/qml", "Import roots were substituted");
    check(quote("/qa/a\"b\\c") == "\"/qa/a\\\"b\\\\c\"", "A path literal could inject policy syntax");
    rejected([&] { quote("/qa/line\nbreak"); }, "policy");
}

void filesystemBoundaries(Fixture &f)
{
    f.directory("framework/Versions/A");
    f.file("framework/Versions/A/library", "original-library\n");
    f.link("A", "framework/Versions/Current");
    f.link("Versions/Current/library", "framework/library");
    f.link(f.path("framework/Versions/A/library"), "framework/absolute");
    std::map<std::string, std::string> observed;
    tree(f.path("framework"), true, [&](const auto &path, const auto &, const auto &target) { observed[path] = target; });
    check(observed.at(f.path("framework/library")) == "Versions/Current/library"
          && observed.at(f.path("framework/Versions/Current")) == "A", "Framework links were not preserved as inputs");
    std::ifstream input(f.path("framework/library"));
    std::string data;
    std::getline(input, data);
    check(data == "original-library", "The approved framework image was substituted");
    rejected([&] { tree(f.path("framework"), false, [](const auto &, const auto &, const auto &) {}); }, "paths", "symlinks");

    f.link(f.path("framework"), "root-alias");
    rejected([&] { pathIdentity(f.path("root-alias"), true); }, "paths", "symlink");
    rejected([&] { pathIdentity(f.path("root-alias/Versions/A/library"), false); }, "paths", "ancestor");
    f.directory("escape/deep");
    f.link("..", "escape/deep/up");
    f.link("deep/up/../outside/not-present", "escape/indirect");
    rejected([&] { tree(f.path("escape"), true, [](const auto &, const auto &, const auto &) {}); }, "paths", "escapes");
    f.directory("prefix");
    f.link(f.path("prefix-sibling/not-present"), "prefix/alias");
    rejected([&] { tree(f.path("prefix"), true, [](const auto &, const auto &, const auto &) {}); }, "paths", "escapes");
    f.directory("cycle");
    f.link("b", "cycle/a");
    f.link("a", "cycle/b");
    rejected([&] { tree(f.path("cycle"), true, [](const auto &, const auto &, const auto &) {}); }, "paths", "Cyclic");
    f.directory("hardlink");
    f.file("hardlink/input");
    check(::link(f.path("hardlink/input").c_str(), f.path("hardlink/alias").c_str()) == 0, "Cannot create synthetic hard link");
    rejected([&] { tree(f.path("hardlink"), true, [](const auto &, const auto &, const auto &) {}); }, "paths", "Hard-linked");
    f.directory("writable");
    check(::chmod(f.path("writable").c_str(), 0770) == 0, "Cannot change synthetic permissions");
    rejected([&] { pathIdentity(f.path("writable"), true); }, "paths", "writable by another");
    f.directory("special");
    check(::mkfifo(f.path("special/pipe").c_str(), 0600) == 0, "Cannot create synthetic special file");
    rejected([&] { tree(f.path("special"), true, [](const auto &, const auto &, const auto &) {}); }, "paths", "Special files");
    struct stat foreign{};
    foreign.st_uid = ::geteuid() + 1;
    foreign.st_mode = S_IFDIR | 0700;
    rejected([&] { owned(foreign, true); }, "paths", "owned");
}

void actualIdentityBoundaries(Fixture &f)
{
    for (const auto *directory : {"qa/work", "qa/home", "qt/nested", "sdk", "consumer.app"}) f.directory(directory);
    f.file("qa/work/guard");
    auto c = parse(cli(f.root));
    c.sdk = c.qt;
    rejected([&] { validateInputBoundaries(c, f.path("qa/work/guard")); }, "paths", "aliased");
    c.sdk = f.path("qt/nested");
    rejected([&] { validateInputBoundaries(c, f.path("qa/work/guard")); }, "paths", "nested");
    c.sdk = f.path("sdk");
    c.qt = f.path("qa/home");
    rejected([&] { validateInputBoundaries(c, f.path("qa/work/guard")); }, "paths", "writable QA role");
    c.qt = f.path("qt");
    f.file("qt/guard");
    rejected([&] { validateInputBoundaries(c, f.path("qt/guard")); }, "paths", "Guard is inside");
}

void pinnedSetupBoundaries(Fixture &f)
{
    for (const auto *role : roles) {
        f.directory(std::string("setup/qa/") + role);
        f.directory(std::string("outside/qa/") + role);
    }
    f.file("outside/qa/evidence/receipt", "external-content-must-not-change\n");
    const QaPins pins(f.path("setup/qa"));

    // Deterministically replace an already-validated ancestor with a symlink.
    // Creation must use the original directory objects, never follow the new path.
    fs::rename(f.path("setup"), f.path("retained-setup"));
    f.link(f.path("outside"), "setup");
    Fd run(privateDirectoryAt(pins[QaPins::Work], "fresh-run", false));
    Fd output(freshFileAt(run.value, "control"));
    check(::write(output.value, "scope\n", 6) == 6, "Cannot write pinned synthetic control");
    Fd evidence(freshFileAt(pins[QaPins::Evidence], "receipt", true));
    check(::write(evidence.value, "guard\n", 6) == 6, "Cannot write pinned evidence");

    std::string value;
    std::ifstream original(f.path("retained-setup/qa/work/fresh-run/control"));
    std::getline(original, value);
    check(value == "scope", "Control creation lost its pinned QA parent");
    check(!fs::exists(f.path("outside/qa/work/fresh-run")), "Ancestor replacement redirected a directory creation");
    std::ifstream untouched(f.path("outside/qa/evidence/receipt"));
    std::getline(untouched, value);
    check(value == "external-content-must-not-change", "Ancestor replacement redirected evidence writes");
    rejected([&] { QaPins changed(f.path("setup/qa")); }, "paths", "symlink");

    // A pre-existing child link must also be rejected, including mkdirat's EEXIST path.
    f.link(f.path("outside"), "retained-setup/qa/home/Library");
    rejected([&] { Fd escaped(privateDirectoryAt(pins[QaPins::Home], "Library", true)); }, "paths", "symlink");
    rejected([&] { Fd replacement(freshFileAt(pins[QaPins::Evidence], "receipt")); }, "setup");
    for (const auto &name : {std::string(".."), std::string("../outside"), std::string("nested/child"), std::string("/absolute")}) {
        rejected([&] { Fd escaped(privateDirectoryAt(pins[QaPins::Work], name, true)); }, "setup");
        rejected([&] { Fd escaped(freshFileAt(pins[QaPins::Evidence], name)); }, "setup");
    }
    check(!fs::exists(f.path("outside/Preferences")), "A pre-existing directory link was followed during setup");
}

using Inventory = std::map<std::string, std::string>;
Inventory inventory(const std::string &root)
{
    Inventory result;
    for (const auto &e : fs::recursive_directory_iterator(root)) {
        const auto name = e.path().lexically_relative(root).generic_string();
        if (e.is_symlink()) result[name] = "link:" + fs::read_symlink(e.path()).string();
        else if (e.is_directory()) result[name] = "dir";
        else if (e.is_socket()) result[name] = "socket";
        else if (e.is_regular_file()) {
            std::ifstream in(e.path(), std::ios::binary);
            check(bool(in), "Cannot inventory private regular file");
            result[name] = "file:" + std::string(std::istreambuf_iterator<char>(in), {});
        } else throw std::runtime_error("Unexpected object in owned fixture");
    }
    return result;
}

Config runConfig(const Fixture &f, const std::string &root, char digit)
{
    auto c = parse(cli(f.root));
    c.qa = f.path(root);
    c.control = c.qa + "/work/.gx7-guard-" + std::string(32, digit);
    c.log = c.qa + "/evidence/gx7-guard-" + std::string(32, digit) + ".log";
    return c;
}

void productionSetup(Fixture &f)
{
    for (const char *area : {"prepared", "substitute", "external"}) {
        for (const char *role : roles) {
            const auto dir = std::string(area) + '/' + role;
            f.directory(dir);
            f.file(dir + "/marker", std::string(area) + ':' + role);
        }
    }
    auto c = runConfig(f, "prepared", 'b');
    const QaPins pins(c.qa);
    auto original = inventory(c.qa);
    f.link(f.path("external/home"), "substitute/home/Library");
    const auto replacement = inventory(f.path("substitute")), outside = inventory(f.path("external"));
    fs::rename(c.qa, f.path("kept"));
    fs::rename(f.path("substitute"), c.qa);
    const PreparedControls setup(c, pins);
    writeBytes(setup.log.value, "bounded\n", 8);
    const auto ctl = "work/" + controlName(c), log = "evidence/gx7-guard-" + runId(c) + ".log";
    for (const std::string &dir : std::vector<std::string>{ctl, "work/" + runName(c), "appdata/config", "home/Library", "home/Library/Preferences"})
        original[dir] = "dir";
    original[ctl + "/readable"] = std::string("file:") + readableText;
    original[ctl + "/withheld"] = std::string("file:") + withheldText;
    original[ctl + "/" + deniedPeerName] = "socket";
    check(S_ISSOCK(statFd(setup.handles[ControlHandles::DeniedPeer]).st_mode),
          "Expected the listening negative-control socket to survive descriptor handoff");
    original["home/Library/Preferences/" + preferenceName(c)] = "file:gx7-synthetic-preference-path-not-a-user-domain\n";
    original[log] = "file:bounded\n";
    check(inventory(f.path("kept")) == original, "Actual setup wrote a missing, wrong or extra original object");
    check(inventory(c.qa) == replacement && inventory(f.path("external")) == outside, "Actual setup touched substitute or external objects");
    rejected([&] { verifyHandles(c, setup.handles); }, "identity");
    rejected([&] { PreparedControls collision(c, pins); }, "setup");
    check(inventory(f.path("kept")) == original && inventory(c.qa) == replacement && inventory(f.path("external")) == outside,
          "Failed setup removed or replaced an existing child");

    const int parent = pins[QaPins::Tmp];
    Fd first(freshFileAt(parent, "selected"));
    writeBytes(first.value, "first", 5);
    const auto id = statFd(first.value);
    check(::renameat(parent, "selected", parent, "first") == 0, "Cannot move original test child");
    Fd next(freshFileAt(parent, "selected"));
    writeBytes(next.value, "next", 4);
    rejected([&] { removeSameAt(parent, "selected", id); }, "cleanup-identity");
    auto occupied = original;
    occupied["tmp/first"] = "file:first";
    occupied["tmp/selected"] = "file:next";
    check(inventory(f.path("kept")) == occupied, "Cleanup removed a replacement");
    removeSameAt(parent, "first", id);
    occupied.erase("tmp/first");
    check(inventory(f.path("kept")) == occupied && inventory(c.qa) == replacement && inventory(f.path("external")) == outside,
          "Cleanup did not operate exclusively on the original directory and child");
    std::cout << "setup: all prepared objects on original; substitute/external unchanged; collision retained; cleanup identity checked\n";
}

#ifdef __linux__
// The positive proof here is a real Linux VFS restriction, NOT Darwin policy.
// The test executable doubles as an inert exec witness. The Linux runner links
// it statically so its re-exec adds no loader or system-directory grants.
void restrictRead(const Config &c, const ControlHandles &h, const char *self)
{
    landlock_ruleset_attr set{};
    set.handled_access_fs = LANDLOCK_ACCESS_FS_READ_FILE;
    Fd rules(int(::syscall(SYS_landlock_create_ruleset, &set, sizeof(set), 0)));
    if (rules.value < 0) fail("test-kernel", "Landlock ruleset unavailable", errno);
    auto allow = [&](int fd) {
        landlock_path_beneath_attr entry{};
        entry.allowed_access = LANDLOCK_ACCESS_FS_READ_FILE;
        entry.parent_fd = fd;
        if (::syscall(SYS_landlock_add_rule, rules.value, LANDLOCK_RULE_PATH_BENEATH, &entry, 0) != 0)
            fail("test-kernel", "Cannot allow authorized test object", errno);
    };
    Fd good(::openat(h[ControlHandles::Control], "readable", O_PATH | O_NOFOLLOW | O_CLOEXEC));
    Fd target(::open(self, O_PATH | O_NOFOLLOW | O_CLOEXEC));
    allow(good.value);
    allow(target.value);
    for (size_t i = 0; i < roles.size(); ++i) allow(i == QaPins::Work ? h[ControlHandles::Run] : h[i]);
    if (::prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0 || ::syscall(SYS_landlock_restrict_self, rules.value, 0) != 0)
        fail("test-kernel", "Could not apply test-process-only ruleset", errno);
    (void)c;
}

void noTestAcl(int fd)
{
    if (::fgetxattr(fd, "system.posix_acl_access", nullptr, 0) >= 0 || (errno != ENODATA && errno != ENOTSUP))
        fail("test-acl", "Synthetic control has an ACL or cannot be inspected", errno);
}

void controlJourney(Fixture &f, const char *self, const std::string &name, bool restricted, bool missing,
                    bool collision, bool launch, int expectedExit, const std::string &expectedEvents)
{
    for (const char *role : roles) f.directory(name + '/' + role);
    const auto c = runConfig(f, name, 'd');
    const QaPins pins(c.qa);
    const PreparedControls objects(c, pins);
    if (missing) fs::rename(c.control + "/withheld", c.control + "/kept");
    if (collision) f.file(name + "/cache/gx7-positive-" + runId(c), "pre-existing");
    const auto before = inventory(c.qa);
    int pipefd[2];
    check(::pipe(pipefd) == 0, "Cannot observe exec witness");
    std::cout.flush();
    const auto pid = ::fork();
    check(pid >= 0, "Cannot start an isolated test process");
    if (!pid) {
        ::close(pipefd[0]);
        try {
            if (restricted) restrictRead(c, objects.handles, self);
            const auto rc = checkedAction(launch ? "launch" : "selfcheck", [&] {
                verifyHandles(c, objects.handles);
                readRestriction(objects.handles, noTestAcl);
                writeBytes(pipefd[1], "P", 1);
            }, [&] {
                writeBytes(pipefd[1], "W", 1);
                positiveFiles(c, objects.handles);
                writeBytes(pipefd[1], "C", 1);
            }, [&] {
                const auto out = std::to_string(pipefd[1]);
                ::execl(self, self, "--exec-witness", out.c_str(), static_cast<char *>(nullptr));
                fail("test-exec", "Inert witness was not executed", errno);
            });
            ::_exit(rc);
        } catch (const Failure &e) {
            writeBytes(pipefd[1], e.stage.data(), e.stage.size());
            ::_exit(2);
        }
    }
    ::close(pipefd[1]);
    Fd reader(pipefd[0]);
    std::string events;
    char data[80];
    for (;;) {
        const auto n = ::read(reader.value, data, sizeof(data));
        if (n < 0 && errno == EINTR) continue;
        check(n >= 0, "Cannot read test events");
        if (!n) break;
        events.append(data, size_t(n));
    }
    int status = 0;
    pid_t waited;
    do { waited = ::waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    check(waited == pid && WIFEXITED(status) && WEXITSTATUS(status) == expectedExit && events == expectedEvents,
          name + ": unexpected wait status " + std::to_string(status) + ", events=" + events);
    check(inventory(c.qa) == before, "Unexpected mutation in " + name);
    std::cout << name << ": exit=" << expectedExit << " events=" << events << " target-execs=" << std::count(events.begin(), events.end(), 'T') << " inventory=unchanged\n";
}
#endif
} // namespace

int main(int argc, char **argv)
{
#ifdef __linux__
    if (argc == 3 && std::string(argv[1]) == "--exec-witness") {
        const auto fd = std::stoi(argv[2]);
        return fd > STDERR_FILENO && ::write(fd, "T", 1) == 1 ? 0 : 3;
    }
#endif
    if (argc != 2) {
        std::cerr << "Usage: qa-guard-tests ABSOLUTE_AUTHORIZED_SCRATCH_PARENT\n";
        return 2;
    }
    try {
        ::umask(0077);
        absolutePath(argv[1]);
        Fixture fixture(argv[1]);
        commandBoundaries(fixture);
        environmentBoundaries(fixture);
        filesystemBoundaries(fixture);
        actualIdentityBoundaries(fixture);
        pinnedSetupBoundaries(fixture);
        productionSetup(fixture);
#ifdef __linux__
        const auto self = fs::canonical(argv[0]).string();
        controlJourney(fixture, self.c_str(), "unrestricted-launch", false, false, false, true, 2, "read-proof");
        controlJourney(fixture, self.c_str(), "missing-evidence", true, true, false, true, 2, "identity");
        controlJourney(fixture, self.c_str(), "failed-selfcheck", true, false, true, false, 2, "PWpositive-write-cache");
        controlJourney(fixture, self.c_str(), "failed-launch", true, false, true, true, 2, "PWpositive-write-cache");
        controlJourney(fixture, self.c_str(), "passed-selfcheck", true, false, false, false, 0, "PWC");
        controlJourney(fixture, self.c_str(), "passed-launch", true, false, false, true, 0, "PWCT");
#endif
        std::cout << "Portable guard edge cases passed; Darwin enforcement and GUI NOT tested.\n";
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
