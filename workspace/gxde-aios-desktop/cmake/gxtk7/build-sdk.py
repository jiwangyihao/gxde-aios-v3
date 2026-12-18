#!/usr/bin/env python3
"""Build the pinned, project-patched Linux GXTK7 SDK without installing on the host.

Requires Python 3.10+, CMake 3.24+, Ninja, Git, Bubblewrap with --ro-overlay,
Qt 6 development tools/headers, and the upstream X11/XCB/Wayland dependencies.
Private Qt headers must match the installed public development packages. Supply
original Debian/Ubuntu .debs with --qt-private-deb when they are not installed.
This command never downloads anything; prepare packages separately, for example:

  apt-get download qt6-base-private-dev="$(dpkg-query -W -f='${Version}' qt6-base-dev)" \
                   qt6-declarative-private-dev="$(dpkg-query -W -f='${Version}' qt6-declarative-dev)"

Both source checkouts are read-only inputs. Their working files, attributes,
filters, submodules and Git replacement objects are never used as source code.
Each invocation requires a new SDK prefix. Existing destinations are refused so
neither payloads nor receipts can follow pre-existing symlinks or hard links.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


QML_ROOT = Path("lib/qt6/qml")
QML_MODULE = QML_ROOT / "QtQuick/Controls/Gxde"
PRIVATE_PACKAGES = {
    "qt6-base-private-dev": "qt6-base-dev",
    "qt6-declarative-private-dev": "qt6-declarative-dev",
}

# QtInstallPaths.cmake overwrites a command-line -DQT6_INSTALL_QML. Use CMake's
# dependency-provider interface to set the install destination AFTER the real
# Qt package was found, including on subsequent find_package(Qt6) calls.
# This changes build configuration, not either upstream source or Qt's files.
PROVIDER = '''macro(gxtk7_sdk_dependency method package)
    if("${package}" STREQUAL "Qt6")
        find_package(${package} ${ARGN} BYPASS_PROVIDER)
        set(QT6_INSTALL_QML "lib/qt6/qml")
        file(WRITE "${CMAKE_BINARY_DIR}/sdk-qt-discovery.json"
            "{\\\"version\\\":\\\"${Qt6_VERSION}\\\",\\\"cmake_dir\\\":\\\"${Qt6_DIR}\\\"}\\n")
    endif()
endmacro()
cmake_language(SET_DEPENDENCY_PROVIDER gxtk7_sdk_dependency
    SUPPORTED_METHODS FIND_PACKAGE)
'''


def capture(command, **kwargs):
    return subprocess.check_output(
        [str(arg) for arg in command], stderr=subprocess.STDOUT, **kwargs
    )


def text(command):
    return capture(command).decode().strip()


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def user_path(value):
    path = Path(value).expanduser().resolve()
    forbidden = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/var", "/proc", "/sys", "/dev", "/run", "/boot")
    if path == Path("/") or any(path.is_relative_to(root) for root in forbidden):
        raise ValueError(f"Use a private user directory, not {path}")
    return path


def extract_source(checkout, destination, pin):
    git = ["git", "--no-replace-objects", "-C", str(checkout)]
    commit, tree = pin["commit"], pin["tree"]
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (commit, tree)):
        raise ValueError("The source lock must contain full SHA-1 commit and tree IDs")
    commit_data = capture([*git, "cat-file", "commit", commit])
    actual_commit = hashlib.sha1(
        f"commit {len(commit_data)}\0".encode() + commit_data
    ).hexdigest()
    actual_tree = commit_data.splitlines()[0].decode().removeprefix("tree ")
    if actual_commit != commit or actual_tree != tree:
        raise ValueError(f"Source lock mismatch for {checkout}: {actual_commit}, {actual_tree}")

    # Include tree objects themselves, so all objects reachable from the locked
    # root are hash-checked. cat-file bypasses checkout filters and attributes.
    entries = [(b"040000", b"tree", tree.encode(), b"")]
    for entry in capture([*git, "ls-tree", "-r", "-t", "-z", tree]).split(b"\0"):
        if entry:
            fields, name = entry.split(b"\t", 1)
            mode, kind, oid = fields.split()
            if kind not in (b"blob", b"tree"):
                raise ValueError(f"Unresolved Git submodule in locked source: {os.fsdecode(name)}")
            entries.append((mode, kind, oid, name))

    destination.mkdir()
    files = 0
    with subprocess.Popen([*git, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as objects:
        for mode, kind, oid, name in entries:
            objects.stdin.write(oid + b"\n")
            objects.stdin.flush()
            header = objects.stdout.readline().split()
            if len(header) != 3 or header[:2] != [oid, kind]:
                raise ValueError(f"Cannot read locked Git object {oid.decode()}")
            size = int(header[2])
            payload = objects.stdout.read(size)
            if len(payload) != size or objects.stdout.read(1) != b"\n":
                raise ValueError(f"Truncated Git object {oid.decode()}")
            actual = hashlib.sha1(kind + b" " + str(size).encode() + b"\0" + payload).hexdigest()
            if actual != oid.decode():
                raise ValueError(f"Corrupt Git object {oid.decode()}")
            if kind == b"tree":
                continue
            path = destination / os.fsdecode(name)
            if not path.resolve().is_relative_to(destination):
                raise ValueError(f"Source path escapes its verified tree: {path}")
            path.parent.mkdir(parents=True, exist_ok=True)
            if mode == b"120000":
                target = os.fsdecode(payload)
                if not (path.parent / target).resolve().is_relative_to(destination):
                    raise ValueError(f"Source symlink escapes its verified tree: {path}")
                path.symlink_to(target)
            else:
                path.write_bytes(payload)
                path.chmod(0o755 if mode == b"100755" else 0o644)
            files += 1
        objects.stdin.close()
        if objects.wait() != 0:
            raise RuntimeError(f"Git object extraction failed: {checkout}")
    epoch = int(text([*git, "show", "-s", "--format=%ct", commit]))
    return {**pin, "checkout": str(checkout), "snapshot": str(destination), "verified_files": files, "commit_epoch": epoch}


def extract_private_packages(packages, root):
    receipts = []
    seen = set()
    for package in packages:
        fields = dict(line.split(": ", 1) for line in text([
            "dpkg-deb", "--field", package, "Package", "Version", "Architecture"
        ]).splitlines())
        name, version = fields["Package"], fields["Version"]
        if name not in PRIVATE_PACKAGES or name in seen:
            raise ValueError(f"Unexpected or duplicate private header package: {name}")
        seen.add(name)
        installed = text(["dpkg-query", "-W", "-f=${Version}", PRIVATE_PACKAGES[name]])
        if version != installed:
            raise ValueError(f"{name} {version} does not match installed public headers {installed}")
        digest = sha256(package)
        # apt-cache is local-only. Verify against the distribution package index;
        # apt-get download/extraction never runs as part of CMake configuration.
        metadata = text(["apt-cache", "show", f"{name}={version}"])
        candidates = [dict(line.split(": ", 1) for line in paragraph.splitlines() if ": " in line)
                      for paragraph in metadata.split("\n\n")]
        record = next((item for item in candidates if item.get("Architecture") == fields["Architecture"]
                       and item.get("SHA256") == digest), None)
        if record is None:
            raise ValueError(f"Package hash is absent from the local apt index: {package}")
        subprocess.run(["dpkg-deb", "--extract", str(package), str(root)], check=True)
        receipts.append({**fields, "file": str(package), "sha256": digest,
                         "distribution_filename": record["Filename"]})
    return receipts


def publish(stage, prefix):
    staged_prefix = stage / prefix.relative_to("/")
    files = []
    for source in sorted(stage.rglob("*")):
        if source.is_dir() and not source.is_symlink():
            continue
        if not source.is_relative_to(staged_prefix):
            raise ValueError(f"Upstream installation escaped the private prefix: {source}")
        relative = source.relative_to(staged_prefix)
        target = prefix / relative
        if not target.parent.resolve().is_relative_to(prefix):
            raise ValueError(f"Installed path escapes the private prefix: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.unlink()
        if source.is_symlink():
            link = os.readlink(source)
            if not (target.parent / link).resolve().is_relative_to(prefix):
                raise ValueError(f"Installed symlink escapes the private prefix: {target}")
            if target.exists():
                target.unlink()
            target.symlink_to(link)
        else:
            shutil.copy2(source, target)
        files.append(relative.as_posix())
    return files


def default_jobs():
    try:
        available = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available = os.cpu_count()
    return max(1, available or 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gxtk7-source", required=True, type=Path, help="Read-only GXTK7 Git checkout")
    parser.add_argument("--bernese-source", required=True, type=Path, help="Read-only gxde-bernese Git checkout")
    parser.add_argument("--prefix", required=True, type=user_path, help="New private SDK prefix; must not already exist")
    parser.add_argument("--work-dir", required=True, type=user_path, help="Private directory for fresh build runs and receipts")
    parser.add_argument("--qt-private-deb", action="append", default=[], type=Path, help="Original matching private-header .deb; repeat for base and declarative")
    parser.add_argument("--jobs", type=int, help="Parallel build jobs (default: available CPUs, at least 1)")
    args = parser.parse_args()
    if args.jobs is None:
        args.jobs = default_jobs()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    prefix, work = args.prefix, args.work_dir
    if prefix.exists():
        parser.error("--prefix must not already exist; choose a fresh private SDK directory")
    if prefix.is_relative_to(work) or work.is_relative_to(prefix):
        parser.error("--prefix and --work-dir must be separate directories")
    checkouts = {"GXTK7": args.gxtk7_source.resolve(), "gxde-bernese": args.bernese_source.resolve()}
    for checkout in checkouts.values():
        if prefix.is_relative_to(checkout) or work.is_relative_to(checkout):
            parser.error("Output directories must not be inside an upstream checkout")
    for tool in ("git", "cmake", "ninja", "bwrap", "cc", "c++", "qtpaths6", "pkg-config", "wayland-scanner"):
        if shutil.which(tool) is None:
            raise ValueError(f"Required build tool is missing: {tool}")

    lock_path = Path(__file__).resolve().with_name("sources.json")
    pins = json.loads(lock_path.read_text())
    prefix.mkdir(parents=True)
    work.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="build-", dir=work))
    print(f"SDK build receipts: {run}", flush=True)
    (run / "sources").mkdir()
    (run / "logs").mkdir()
    (run / "home").mkdir()
    provider = run / "sdk-provider.cmake"
    provider.write_text(PROVIDER)
    manifest = {
        "schema_version": 1,
        "builder": {"path": str(Path(__file__).resolve()), "sha256": sha256(Path(__file__))},
        "invocation": [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
        "source_lock": {"path": str(lock_path), "sha256": sha256(lock_path)},
        "prefix": str(prefix), "qml_import_root": str(prefix / QML_ROOT),
        "library_root": str(prefix / "lib"), "run_directory": str(run),
        "source_changes": [], "network": "disabled by Bubblewrap for all configure/build/install commands",
        "sources": {}, "commands": [], "installed": {},
    }
    for name, checkout in checkouts.items():
        manifest["sources"][name] = extract_source(checkout, run / "sources" / name, pins[name])
    patches = Path(__file__).resolve().parents[3] / "gxde-aios-platform" / "gxtk7-cross" / "gx7" / "patches"
    for filename in ("GXTK7-empty-footer.patch", "GXTK7-combobox-accessibility.patch", "GXTK7-menu-opaque-x11.patch"):
        patch = patches / filename
        subprocess.run(["git", "apply", "--no-index", str(patch)], cwd=run / "sources" / "GXTK7", check=True)
        manifest["source_changes"].append({"source": "GXTK7", "patch": filename, "sha256": sha256(patch)})
    private = run / "qt-private"
    private.mkdir()
    manifest["private_header_packages"] = extract_private_packages(
        [path.resolve() for path in args.qt_private_deb], private
    )
    version_commands = {
        "python": [sys.executable, "--version"], "cmake": ["cmake", "--version"],
        "ninja": ["ninja", "--version"], "git": ["git", "--version"],
        "bubblewrap": ["bwrap", "--version"], "c_compiler": ["cc", "--version"],
        "cxx_compiler": ["c++", "--version"], "qt": ["qtpaths6", "--query", "QT_VERSION"],
        "wayland_scanner": ["wayland-scanner", "--version"],
    }
    manifest["tools"] = {name: text(command) for name, command in version_commands.items()}
    manifest["dependencies"] = {name: text(["pkg-config", "--modversion", name]) for name in (
        "Qt6Core", "Qt6Gui", "Qt6Qml", "Qt6Quick", "Qt6QuickControls2", "x11", "xcb", "xcb-randr", "wayland-client"
    )}
    epoch = max(item["commit_epoch"] for item in manifest["sources"].values())
    environment = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(run / "home"),
                   "LC_ALL": "C.UTF-8", "TZ": "UTC", "SOURCE_DATE_EPOCH": str(epoch)}
    sandbox = ["bwrap", "--die-with-parent", "--unshare-net", "--unshare-pid", "--ro-bind", "/", "/",
               "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    if args.qt_private_deb:
        sandbox += ["--overlay-src", str(private / "usr"), "--overlay-src", "/usr", "--ro-overlay", "/usr"]
    # Mount outputs after the private /tmp, including prefixes located there.
    # The SDK is read-only to build commands; only publish() writes to it.
    sandbox += ["--bind", str(run), str(run), "--ro-bind", str(run / "sources"), str(run / "sources"),
                "--ro-bind", str(prefix), str(prefix), "--clearenv"]
    for key, value in environment.items():
        sandbox += ["--setenv", key, value]
    manifest["build_environment"] = environment
    manifest["sandbox_command_prefix"] = sandbox

    def execute(label, command, destdir=None):
        wrapped = sandbox[:]
        if destdir:
            wrapped += ["--setenv", "DESTDIR", str(destdir)]
        wrapped += ["--chdir", str(run), "--", *map(str, command)]
        log = run / "logs" / f"{label}.log"
        manifest["commands"].append({"label": label, "argv": wrapped, "log": str(log)})
        save_json(run / "sdk-manifest.json", manifest)
        print(f"\n[{label}] {shlex.join(list(map(str, command)))}", flush=True)
        with log.open("w") as output, subprocess.Popen(wrapped, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as process:
            for line in process.stdout:
                output.write(line)
                print(line, end="", flush=True)
            if process.wait() != 0:
                raise RuntimeError(f"{label} failed; see {log}")

    common = ["-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_INSTALL_PREFIX={prefix}",
              "-DCMAKE_INSTALL_LIBDIR=lib", f"-DCMAKE_PREFIX_PATH={prefix}",
              f"-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES={provider}",
              f"-DCMAKE_CXX_COMPILER={shutil.which('c++')}",
              "-DCMAKE_FIND_USE_PACKAGE_REGISTRY=OFF", "-DCMAKE_FIND_USE_SYSTEM_PACKAGE_REGISTRY=OFF"]
    for name, options in (
        ("gxde-bernese", ["-DBERNESE_QT_MAJOR_VERSION=6", "-DBUILD_TESTING=OFF", f"-DCMAKE_C_COMPILER={shutil.which('cc')}"]),
        ("GXTK7", ["-DGXTK7_BUILD_EXAMPLES=OFF", "-DCMAKE_INSTALL_RPATH=$ORIGIN;$ORIGIN/../../../../.."]),
    ):
        build, stage = run / name, run / f"stage-{name}"
        execute(f"{name}-configure", ["cmake", "-S", run / "sources" / name, "-B", build, *common, *options])
        discovered = json.loads((build / "sdk-qt-discovery.json").read_text())
        if discovered["version"] != manifest["tools"]["qt"]:
            raise ValueError(f"CMake found Qt {discovered['version']}, not the selected Qt {manifest['tools']['qt']}")
        manifest["sources"][name]["qt_discovery"] = discovered
        execute(f"{name}-build", ["cmake", "--build", build, "--parallel", args.jobs])
        stage.mkdir()
        execute(f"{name}-install", ["cmake", "--install", build], destdir=stage)
        manifest["installed"][name] = publish(stage, prefix)

    qmldir = prefix / QML_MODULE / "qmldir"
    module_text = qmldir.read_text()
    if "module QtQuick.Controls.Gxde\n" not in module_text:
        raise ValueError(f"Unexpected upstream QML module: {qmldir}")
    targets = prefix / "lib/cmake/GxdeBerneseQt6/GxdeBerneseTargets.cmake"
    manifest["cmake_exports"] = re.findall(r"add_library\(([^ ]+) [^\n]*IMPORTED\)", targets.read_text())
    manifest["qml"] = {"uri": "QtQuick.Controls.Gxde", "version": "1.0", "qmldir": str(qmldir),
                       "qmldir_contents": module_text, "cmake_package_export": None}
    receipts = {}
    for name, files in manifest["installed"].items():
        for relative in files:
            installed = prefix / relative
            receipt = {"source": name, "sha256": sha256(installed)}
            if installed.is_symlink():
                receipt["symlink"] = os.readlink(installed)
            receipts[relative] = receipt
    manifest["installed_hashes"] = receipts
    manifest["status"] = "installed"
    save_json(run / "sdk-manifest.json", manifest)
    receipt_dir = prefix / "share/gxtk7"
    receipt_dir.mkdir(parents=True, exist_ok=True)
    save_json(receipt_dir / "sdk-manifest.json", manifest)
    print(f"\nSDK installed: {prefix}\nQML import root: {prefix / QML_ROOT}\n"
          f"Library root: {prefix / 'lib'}\nManifest: {receipt_dir / 'sdk-manifest.json'}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"SDK build failed: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.output:
            print(error.output.decode(errors="replace"), file=sys.stderr)
        sys.exit(1)
