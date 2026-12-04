#!/usr/bin/env python3
"""Isolated native GXTK7 evidence, never a personal display or profile.

Build only this standalone consumer (the SDK must already be installed):
  cmake -S tests/genuine_gxtk7 -B "$LANE/probe-build" -DCMAKE_PREFIX_PATH="$SDK"
  cmake --build "$LANE/probe-build" --target genuine-gxtk7-probe -j2

Examples (each --output must be new; prefix/library locations are explicit):
  python3 tests/genuine_gxtk7/verify.py --prefix "$SDK" \
    --qml-root "$SDK/lib/qt6/qml" --library-dir "$SDK/lib" \
    --probe "$LANE/probe-build/genuine-gxtk7-probe" --case settings --theme dark \
    --output "$LANE/evidence/gx7-settings-dark"
  python3 tests/genuine_gxtk7/verify.py --prefix "$SDK" \
    --qml-root "$SDK/lib/qt6/qml" --library-dir "$SDK/lib" \
    --app "$INSTALL/bin/gxde-aios-desktop" \
    --reference "$LANE/evidence/gx7-settings-dark/result.json" \
    --output "$LANE/evidence/gx7-installed-chat"

Repeat --case main/settings/dialog, --theme light/dark/system and --style
Basic/Fusion for hostile ambient styles. --negative missing-import,
missing-plugin, missing-backing or missing-library masks only the selected
SDK files inside the mount namespace; it never edits or renames installed files.
A negative pass requires a dependency diagnostic and nonzero application exit,
not a timeout, signal, surviving Basic window, or verifier/preflight failure.

Requires Linux user/mount/PID/network namespaces, bwrap, Xvfb, openbox,
dbus-run-session, xprop, xwininfo and ImageMagick import/identify. Optionally pass
--compositor /private/path/to/xcompmgr for actual composited CSD evidence.
Without it the original library's non-composited fallback is explicitly recorded.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess as sp
import sys
import time
from urllib.parse import unquote

URI = "QtQuick.Controls.Gxde"
HERE = Path(__file__).resolve().parent
NAMESPACES = ("mnt", "pid", "net")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def identity(path):
    path = path.resolve(strict=True)
    stat = path.stat()
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"path": str(path), "sha256": digest, "size": stat.st_size,
            "device": stat.st_dev, "inode": stat.st_ino}


def invoke(argv, *, check=True, timeout=5):
    result = sp.run(argv, stdout=sp.PIPE, stderr=sp.PIPE, text=True, errors="replace", timeout=timeout)
    require(not check or result.returncode == 0,
            f"{Path(argv[0]).name} failed: {result.stderr.strip()}")
    return result.stdout


def until(description, predicate, timeout):
    deadline = time.monotonic() + timeout
    while True:
        result = predicate()
        if result:
            return result
        require(time.monotonic() < deadline, "Timed out: " + description)
        time.sleep(0.05)


def stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=2)
        except sp.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=2)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", type=Path, required=True, help="Read-only genuine private SDK prefix")
    parser.add_argument("--qml-root", type=Path, required=True, help="Import root containing QtQuick/Controls/Gxde")
    parser.add_argument("--library-dir", type=Path, action="append", required=True,
                        help="Bernese library directory under prefix; repeat if needed")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--app", type=Path, help="Installed shipping ELF; launched with exactly --chat")
    target.add_argument("--probe", type=Path, help="Standalone genuine-gxtk7-probe ELF")
    parser.add_argument("--app-root", type=Path, help="Read-only install root; defaults to parent of bin/")
    parser.add_argument("--chat-title", default="GXDE AIOS · Desktop workspace",
                        help="Exact native Chat title in the fixture's C.UTF-8 profile; override for another build")
    parser.add_argument("--reference", type=Path, help="Successful probe result; compare all library/resource provenance")
    parser.add_argument("--case", choices=("main", "settings", "dialog"), default="main")
    parser.add_argument("--theme", choices=("system", "light", "dark"), default="light")
    parser.add_argument("--style", choices=(URI, "Basic", "Fusion"), default=URI,
                        help="Ambient style request; the probe must still choose the full genuine URI")
    parser.add_argument("--negative", choices=("missing-import", "missing-plugin", "missing-backing", "missing-library"))
    parser.add_argument("--compositor", type=Path, help="Real xcompmgr executable; never fabricated compositing")
    parser.add_argument("--timeout", type=float, default=15, help="Application observation deadline in seconds")
    parser.add_argument("--output", type=Path, required=True, help="New private evidence directory")
    args = parser.parse_args()
    require(args.timeout > 0, "--timeout must be positive")
    require(not args.app or (args.case == "main" and args.theme == "light"),
            "--case/--theme control only the standalone probe, not the shipping application")
    return args


def prepare(args):
    for command in ("bwrap", "Xvfb", "openbox", "dbus-run-session", "xprop", "xwininfo", "import", "identify"):
        require(shutil.which(command), "Missing fixture prerequisite: " + command)
    prefix = args.prefix.resolve(strict=True)
    qml_root = args.qml_root.resolve(strict=True)
    libraries = sorted({p.resolve(strict=True) for p in args.library_dir})
    require(prefix.is_dir() and qml_root.is_dir(), "SDK prefix and QML root must be directories")
    require(qml_root.is_relative_to(prefix) and all(p.is_dir() and p.is_relative_to(prefix) for p in libraries),
            "QML root and every library directory must resolve inside the supplied prefix")
    module = qml_root / "QtQuick/Controls/Gxde"
    qmldir = module / "qmldir"
    text = qmldir.read_text(encoding="utf-8")
    require(re.search(r"^module\s+QtQuick\.Controls\.Gxde\s*$", text, re.M), "Wrong installed QML module")
    plugin_names = re.findall(r"^(?:optional\s+)?plugin\s+(\S+)\s*$", text, re.M)
    require(len(plugin_names) == 1, "Expected the original qmldir plugin directive")
    roles = {"plugin": module / ("lib" + plugin_names[0] + ".so"),
             "backing": module / "libgxde_style_plugin.so"}
    bernese = {p.resolve(strict=True) for directory in libraries for p in directory.glob("libgxde-bernese-qt6.so*")}
    require(len(bernese) == 1, "Expected one genuine Bernese shared library (and its symlinks)")
    roles["bernese"] = bernese.pop()
    require(qmldir.resolve().is_relative_to(prefix)
            and all(p.resolve(strict=True).is_relative_to(prefix) for p in roles.values()),
            "A module/library symlink escapes the supplied prefix")
    executable = (args.app or args.probe).resolve(strict=True)
    with executable.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(executable, os.X_OK), "Target must be an executable native ELF")
    if args.app:
        require(args.app_root or executable.parent.name == "bin", "For a non-bin install layout, pass --app-root")
        app_root = (args.app_root or executable.parent.parent).resolve(strict=True)
    else:
        app_root = executable.parent
    require(executable.is_relative_to(app_root), "Executable escapes --app-root")
    broad = {Path("/"), Path.home(), Path("/home"), Path("/root"), Path("/usr"), Path("/tmp"), Path("/var"), Path("/opt"), Path("/mnt")}
    require(prefix not in broad and app_root not in broad, "Refusing a broad/private-home input mount")
    output = args.output.absolute()
    require(not output.exists(), "--output must be a new directory")
    output.mkdir(mode=0o700, parents=True)
    output = output.resolve()
    api_map = load(HERE / "api-map.json")
    source_lock = load(HERE.parent.parent / "cmake/gxtk7/sources.json")
    require(source_lock == api_map["sources"], "API/source lock changed; regenerate the audited source mapping")
    expected = {role: identity(path) for role, path in roles.items()}
    reference = load(args.reference.resolve(strict=True)) if args.reference else None
    if reference:
        require(reference.get("status") == "pass" and reference.get("mode") == "probe"
                and not reference.get("negative") and reference.get("sourceResourcesVerified") is True,
                "--reference must be a successful positive genuine standalone probe")
        require(reference["sourceLock"] == source_lock, "Reference used a different source lock")
        require(all(reference["libraries"][role]["sha256"] == record["sha256"] for role, record in expected.items()),
                "Reference probe and requested runtime have different library hashes")
    request = {"output": str(output), "prefix": str(prefix), "qmlRoot": str(qml_root),
               "libraryDirs": [str(p) for p in libraries], "module": str(module),
               "executable": identity(executable), "libraries": expected,
               "qmldir": dict(identity(qmldir), contents=text), "sourceLock": source_lock, "apiMap": api_map,
               "mode": "app" if args.app else "probe", "case": args.case, "theme": args.theme,
               "ambientStyle": args.style, "negative": args.negative, "timeout": args.timeout,
               "chatTitle": args.chat_title if args.app else None,
               "reference": identity(args.reference) if args.reference else None,
               "referenceResourcesVerified": bool(reference),
               "outerNamespaces": {key: os.readlink("/proc/self/ns/" + key) for key in NAMESPACES}}
    command = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
               "--symlink", "usr/sbin", "/sbin", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib64", "/lib64", "--ro-bind", "/etc", "/etc",
               "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/dev/shm", "--tmpfs", "/tmp", "--tmpfs", "/run"]
    roots = sorted({HERE, prefix, app_root}, key=lambda p: (len(p.parts), str(p)))
    bound = []
    for path in roots:
        if not any(path.is_relative_to(parent) for parent in bound):
            command += ["--ro-bind", str(path), str(path)]
            bound.append(path)
    request["compositor"] = str(args.compositor.resolve(strict=True)) if args.compositor else None
    if args.compositor:
        require(os.access(request["compositor"], os.X_OK), "Compositor is not executable")
        command += ["--ro-bind", request["compositor"], request["compositor"]]
    request["missingPaths"] = []
    if args.negative == "missing-import":
        command += ["--tmpfs", str(module)]
        request["missingPaths"] = [str(qmldir)]
    elif args.negative:
        role = {"missing-plugin": "plugin", "missing-backing": "backing", "missing-library": "bernese"}[args.negative]
        removed = Path(expected[role]["path"])
        parents = {removed.parent}
        if role == "bernese":
            parents.update(libraries)
        for parent in sorted(parents):
            entries = list(parent.iterdir())
            hidden = [entry for entry in entries if entry.resolve() == removed]
            if not hidden:
                continue
            # Bind back the original siblings, not a copy of a module or fake .so.
            command += ["--tmpfs", str(parent)]
            for entry in entries:
                if entry in hidden:
                    request["missingPaths"].append(str(entry))
                elif entry.is_symlink():
                    command += ["--symlink", os.readlink(entry), str(entry)]
                else:
                    command += ["--ro-bind", str(entry), str(entry)]
    command += ["--bind", str(output), str(output), "--chdir", str(output)]
    runtime = output / "private"
    paths = {key: runtime / subdir for key, subdir in {
        "HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data", "XDG_STATE_HOME": "state",
        "XDG_CACHE_HOME": "cache", "XDG_RUNTIME_DIR": "run", "TMPDIR": "tmp",
        "DSH_HOME": "dsh", "DSH_AGENTS_HOME": "agents"}.items()}
    for path in paths.values():
        path.mkdir(mode=0o700, parents=True)
    # Keep filesystem socket names below sockaddr_un's limit even in a deep evidence tree.
    short_profile = Path("/run/gx7")
    command += ["--bind", str(runtime), str(short_profile)]
    environment = {key: str(short_profile / value.name) for key, value in paths.items()}
    environment.update({"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                        "QT_QPA_PLATFORM": "xcb", "QT_SCALE_FACTOR": "1", "QT_OPENGL": "software",
                        "LIBGL_ALWAYS_SOFTWARE": "1", "QSG_RHI_BACKEND": "opengl",
                        "QT_QUICK_CONTROLS_STYLE": args.style, "QML_IMPORT_PATH": str(qml_root),
                        "QML2_IMPORT_PATH": str(qml_root), "LD_LIBRARY_PATH": ":".join(map(str, [module, *libraries])),
                        "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/no-genuine-system-bus",
                        "GTK_USE_PORTAL": "0", "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
                        "PYTHONDONTWRITEBYTECODE": "1"})
    for key, value in environment.items():
        command += ["--setenv", key, value]
    save(output / "request.json", request)
    command += ["--", "dbus-run-session", "--", sys.executable, "-B", str(HERE / "verify.py"), "--inside", str(output / "request.json")]
    return output, command


def compositor_owner():
    xlib = ctypes.CDLL("libX11.so.6")
    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    xlib.XInternAtom.restype = ctypes.c_ulong
    xlib.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    xlib.XGetSelectionOwner.restype = ctypes.c_ulong
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = xlib.XOpenDisplay(None)
    require(display, "Cannot connect to the private X server")
    try:
        return xlib.XGetSelectionOwner(display, xlib.XInternAtom(display, b"_NET_WM_CM_S0", 0))
    finally:
        xlib.XCloseDisplay(display)


def windows_for(pid):
    clients = invoke(["xprop", "-root", "_NET_CLIENT_LIST_STACKING"])
    windows = []
    for xid in dict.fromkeys(re.findall(r"0x[0-9a-fA-F]+", clients)):
        properties = invoke(["xprop", "-id", xid, "_NET_WM_PID", "_NET_WM_NAME", "WM_CLASS",
                             "WM_TRANSIENT_FOR", "_NET_WM_WINDOW_TYPE", "_MOTIF_WM_HINTS"], check=False)
        owner = re.search(r"^_NET_WM_PID\([^\n]*?=\s*(\d+)", properties, re.M)
        if not owner or int(owner[1]) != pid:
            continue
        info = invoke(["xwininfo", "-id", xid], check=False)
        if "Map State: IsViewable" not in info:
            continue
        geometry = {}
        for field, label in (("x", "Absolute upper-left X"), ("y", "Absolute upper-left Y"),
                             ("width", "Width"), ("height", "Height")):
            match = re.search(r"^\s*" + label + r":\s*(-?\d+)", info, re.M)
            require(match, "Missing native geometry: " + xid)
            geometry[field] = int(match[1])
        require(geometry["width"] > 0 and geometry["height"] > 0, "Empty mapped window")
        title = re.search(r'^_NET_WM_NAME\([^\n]*?\)\s*=\s*"(.*)"$', properties, re.M)
        types = re.search(r"^_NET_WM_WINDOW_TYPE\([^\n]*?\)\s*=\s*(.*)$", properties, re.M)
        windows.append({"xid": xid.lower(), "pid": pid, "geometry": geometry,
                        "title": title[1] if title else None,
                        "windowTypes": re.findall(r"_NET_WM_WINDOW_TYPE_[A-Z_]+", types[1]) if types else [],
                        "xprop": properties, "xwininfo": info})
    return windows


def chat_windows(windows, title):
    # Portal and Todo can share the shipping PID. Process-wide imports cannot
    # establish that a photographed window is Chat: require its native identity.
    matches = [window for window in windows if window["title"] == title
               and "_NET_WM_WINDOW_TYPE_NORMAL" in window["windowTypes"]]
    require(len(matches) <= 1, "Ambiguous mapped shipping Chat window identity")
    return matches


def screenshot(output, xid, timeout, geometry=None):
    path = output / ("screen.png" if xid == "root" else "window-" + xid + ".png")

    def rendered_frame():
        invoke(["import", "-window", xid, str(path)])
        width, height, colors = map(int, invoke(["identify", "-format", "%w %h %k", str(path)]).split())
        return (width, height, colors) if colors > 4 else None

    width, height, colors = until("nonblank rendered pixels for " + xid, rendered_frame, timeout)
    if geometry:
        require((width, height) == (geometry["width"], geometry["height"]), "Image and native geometry disagree")
    return dict(identity(path), width=width, height=height, distinctColors=colors)


def runtime_evidence(request, process, output):
    proc = Path("/proc") / str(process.pid)
    executable = identity(proc / "exe")
    require(executable["path"] == request["executable"]["path"]
            and executable["sha256"] == request["executable"]["sha256"], "Native window PID runs a different executable")
    maps = (proc / "maps").read_text(encoding="utf-8")
    (output / "application.maps").write_text(maps, encoding="utf-8")
    mapped = {}
    for line in maps.splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) != 6 or not fields[5].startswith("/"):
            continue
        path = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[5])
        if "libgxde_style_plugin" not in path and "libgxde-bernese-qt6" not in path:
            continue
        require(not path.endswith(" (deleted)"), "A mapped genuine library was deleted")
        canonical = str(Path(path).resolve(strict=True))
        actual = mapped.get(canonical)
        if actual is None:
            actual = identity(Path(path))
        major, minor = (int(part, 16) for part in fields[3].split(":"))
        require(actual["inode"] == int(fields[4]) and actual["device"] == os.makedev(major, minor),
                "Mapped library inode differs from the hashed file")
        mapped[actual["path"]] = actual
    require(set(mapped) == {record["path"] for record in request["libraries"].values()},
            "Plugin, backing library and Bernese must all be mapped, with no alternate copies")
    libraries = {}
    for role, expected in request["libraries"].items():
        actual = mapped[expected["path"]]
        require(actual["sha256"] == expected["sha256"], "Runtime library changed: " + role)
        require(Path(actual["path"]).is_relative_to(Path(request["prefix"])), "Mapped library escaped the supplied prefix")
        libraries[role] = actual
    stderr = (output / "application.stderr").read_text(encoding="utf-8", errors="replace")
    trace_lines = stderr.splitlines()
    qmldir_lines = [line for line in trace_lines
                   if request["qmldir"]["path"] in unquote(line)
                   and ("locateLocalQmldir" in line or "importExtension" in line)]
    require(qmldir_lines, "No actual QML import trace for the supplied qmldir")
    require(identity(Path(request["qmldir"]["path"]))["sha256"] == request["qmldir"]["sha256"], "Runtime qmldir changed")
    # GxdeTheme is a native singleton, checked via its actual metaobject in check_probe().
    # Qt need not emit a QML resolveType line for it.
    names = ("GXMainWindow",)
    if request["mode"] == "probe":
        names += ("GXSettingsDialog", "GXAbstractDialog", "Button")
    resolved_types = {}
    for name in names:
        lines = [line for line in trace_lines if "resolveType" in line and re.search(r"\b" + name + r"\b", line)]
        require(lines, "No runtime resolution of original " + name)
        resolved_types[name] = list(dict.fromkeys(lines))
    require("QQmlApplicationEngine failed to load component" not in stderr, "The shipping/probe QML engine reported a failed component")
    loader_path = output / ("loader." + str(process.pid))
    loader = loader_path.read_text(encoding="utf-8", errors="replace")
    initialized = {}
    for path in re.findall(r"calling init:\s*(.+)", loader):
        path = Path(path.strip())
        if path.is_absolute():
            initialized[str(path.resolve())] = str(path)
    require(all(record["path"] in initialized for record in libraries.values()),
            "Loader trace does not attest initialization of every genuine library")
    stat_tail = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    return {"libraries": libraries, "executable": executable,
            "process": {"pid": process.pid, "startTicks": int(stat_tail[19]),
                        "namespaces": {key: os.readlink(proc / "ns" / key) for key in NAMESPACES}},
            "imports": {"qmldir": request["qmldir"], "witnesses": qmldir_lines, "types": resolved_types},
            "loader": {"log": str(loader_path), "initializedPaths": {role: initialized[record["path"]]
                       for role, record in libraries.items()}}}


def check_probe(request, output, pid, native):
    evidence = load(output / "probe-api.json")
    require(evidence["pid"] == pid and evidence["platform"] == "xcb" and evidence["style"] == URI,
            "Probe did not use native xcb and the genuine selected style")
    require(evidence["state"]["settingsRoundTrip"] and evidence["state"]["optionChanges"] == 2,
            "Original settings value/setValue/restoreDefaults round-trip failed")
    require("gxde::GxdeTheme" in evidence["themeObject"]["classes"], "Not the original GxdeTheme C++ singleton")
    for name, entry in request["apiMap"]["exports"].items():
        if "resource" in entry:
            resource = evidence["resources"][name]
            require(resource["path"] == entry["resource"] and resource["sha256"] == entry["sha256"],
                    "Loaded QML resource differs from locked upstream source: " + name)
    target = "gx7-probe-" + request["case"]
    native_by_id = {window["xid"]: window for window in native}
    require(any(window["objectName"] == target for window in evidence["windows"]), "Requested genuine window was not exposed")
    for window in evidence["windows"]:
        require(window["xid"] in native_by_id, "QWindow has no independently observed mapped native XID")
        require(window["berneseNativeGeometry"] == native_by_id[window["xid"]]["geometry"],
                "Actual Bernese native geometry and X server geometry disagree")
    return evidence


def observe(request):
    output = Path(request["output"])
    result = {"status": "fail", "mode": request["mode"], "negative": request["negative"],
              "sourceLock": request["sourceLock"], "ambientStyle": request["ambientStyle"],
              "sourceResourcesVerified": False, "reference": request["reference"]}
    try:
        require(all(os.readlink("/proc/self/ns/" + key) != value for key, value in request["outerNamespaces"].items()),
                "Refusing non-private mount/PID/network namespaces")
        require(os.readlink("/proc/1/ns/pid") == os.readlink("/proc/self/ns/pid"), "Expected a private proc mount")
        require(Path(os.environ["HOME"]).samefile(output / "private/home")
                and os.environ.get("DBUS_SESSION_BUS_ADDRESS") and "DISPLAY" not in os.environ
                and "WAYLAND_DISPLAY" not in os.environ, "Refusing an inherited display/profile/session bus")
        require(all(not Path(path).exists() for path in request["missingPaths"]), "Negative mount mask was not applied")
        with ExitStack() as stack:
            def start(argv, name, *, stdout=None):
                log = stack.enter_context((output / (name + ".log")).open("wb"))
                process = sp.Popen(argv, stdout=log if stdout is None else stdout,
                                   stderr=log, start_new_session=True)
                stack.callback(stop, process)
                return process

            # X servers can close auxiliary fds. Use stdout for the complete displayfd line
            # and keep its read end open for the lifetime of this private X server.
            server = start(["Xvfb", "-displayfd", "1", "-screen", "0", "1440x1000x24",
                            "-dpi", "96", "-nolisten", "tcp", "-noreset"], "xvfb", stdout=sp.PIPE)
            stack.enter_context(server.stdout)
            require(select.select([server.stdout], [], [], 8)[0], "Xvfb did not allocate a private display")
            number = server.stdout.readline().decode("ascii").strip()
            require(number.isdecimal() and server.poll() is None, "Private Xvfb failed")
            os.environ["DISPLAY"] = ":" + number
            manager = start(["openbox", "--sm-disable"], "openbox")
            until("private window manager", lambda: "window id #" in invoke(["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"]), 5)
            compositor = None
            if request["compositor"]:
                compositor = start([request["compositor"], "-n"], "compositor")
                until("real compositor selection owner", compositor_owner, 5)
            owner = compositor_owner()
            require(bool(owner) == bool(compositor), "Compositing does not match the requested isolated session")
            result["display"] = {"name": os.environ["DISPLAY"], "serverPid": server.pid, "managerPid": manager.pid,
                                 "compositorPid": compositor.pid if compositor else None, "compositorSelectionOwner": hex(owner),
                                 "composited": bool(owner), "renderer": "OpenGL with LIBGL_ALWAYS_SOFTWARE=1"}
            argv = [request["executable"]["path"]]
            if request["mode"] == "app":
                argv += ["--chat"]
            else:
                argv += ["--case", request["case"], "--theme", request["theme"], "--evidence", str(output / "probe-api.json")]
            result["argv"] = argv
            environment = dict(os.environ, QML_IMPORT_TRACE="1", QT_DEBUG_PLUGINS="1", LD_DEBUG="libs,files",
                               LD_DEBUG_OUTPUT=str(output / "loader"))
            stdout = stack.enter_context((output / "application.stdout").open("wb"))
            stderr = stack.enter_context((output / "application.stderr").open("wb"))
            process = sp.Popen(argv, stdout=stdout, stderr=stderr, env=environment, start_new_session=True)
            stack.callback(stop, process)
            seen = []

            def ready():
                require(server.poll() is None and manager.poll() is None and (not compositor or compositor.poll() is None),
                        "Private desktop service exited")
                native = windows_for(process.pid)
                seen.extend(native)
                if request["negative"]:
                    require(not native, "Missing genuine dependency produced a visible window; fallback is not a pass")
                    return process.poll() is not None
                require(process.poll() is None, "Application exited before genuine native evidence")
                if request["mode"] == "app":
                    return chat_windows(native, request["chatTitle"]) or None
                return native if native and (output / "probe-api.json").is_file() else None

            description = ("application dependency refusal" if request["negative"] else
                           "mapped shipping Chat window titled " + repr(request["chatTitle"])
                           if request["mode"] == "app" else "genuine mapped probe window")
            native = until(description, ready, request["timeout"])
            if request["negative"]:
                code = process.wait(timeout=1)
                require(code > 0, "Negative case must exit nonzero without a signal or timeout")
                diagnostic = (output / "application.stderr").read_text(encoding="utf-8", errors="replace")
                token = {"missing-import": r"QtQuick[./]Controls[./]Gxde|GXMainWindow",
                         "missing-plugin": r"gxde_style_pluginplugin",
                         "missing-backing": r"libgxde_style_plugin\.so",
                         "missing-library": r"libgxde-bernese-qt6"}[request["negative"]]
                witnesses = [line for line in diagnostic.splitlines() if re.search(token, line)
                             and re.search(r"not installed|not found|No such file|cannot|could not|missing|unavailable|failed", line, re.I)]
                require(witnesses, "Nonzero exit lacks the expected missing-genuine-dependency diagnostic")
                result.update(status="pass", dependencyRefused=True, applicationExit=code,
                              dependencyDiagnostic=witnesses, observedVisibleWindows=seen,
                              maskedPaths=request["missingPaths"])
            else:
                native = ready()
                require(native, "Genuine native window disappeared before capture")
                result.update(runtime_evidence(request, process, output))
                for window in native:
                    window["image"] = screenshot(output, window["xid"], request["timeout"], window["geometry"])
                result["windows"] = native
                if request["mode"] == "app":
                    result["chatWindow"] = {"xid": native[0]["xid"], "pid": process.pid,
                                            "expectedTitle": request["chatTitle"],
                                            "windowType": "_NET_WM_WINDOW_TYPE_NORMAL"}
                result["screen"] = screenshot(output, "root", request["timeout"])
                if request["mode"] == "probe":
                    result["probe"] = check_probe(request, output, process.pid, native)
                    require(result["probe"]["state"]["decorated"] == bool(owner),
                            "GXMainWindow decoration does not reflect the actual compositor")
                    result["sourceResourcesVerified"] = True
                else:
                    result["sourceResourcesVerified"] = request["referenceResourcesVerified"]
                require(process.poll() is None, "Application exited during evidence capture")
                result["status"] = "pass"
    except Exception as error:
        result["error"] = str(error)
    save(output / "result.json", result)
    print(json.dumps({"status": result["status"], "mode": result["mode"], "negative": result["negative"],
                      "result": str(output / "result.json"), "error": result.get("error")}))
    return 0 if result["status"] == "pass" else 1


def main():
    os.umask(0o077)
    if len(sys.argv) == 3 and sys.argv[1] == "--inside":
        return observe(load(Path(sys.argv[2])))
    args = arguments()
    output, command = prepare(args)
    with (output / "launcher.stdout").open("wb") as stdout, (output / "launcher.stderr").open("wb") as stderr:
        process = sp.Popen(command, stdout=stdout, stderr=stderr, start_new_session=True)
        try:
            code = process.wait(timeout=args.timeout + 35)
        except (sp.TimeoutExpired, KeyboardInterrupt):
            stop(process)
            code = 1
    (output / "launcher.exit").write_text(str(code) + "\n", encoding="ascii")
    if not (output / "result.json").exists():
        save(output / "result.json", {"status": "fail", "error": "Isolated launcher failed; inspect launcher.stderr", "launcherExit": code})
    result = load(output / "result.json")
    print(json.dumps({"status": result["status"], "result": str(output / "result.json"), "launcherExit": code}))
    return 0 if code == 0 and result["status"] == "pass" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print("genuine-gxtk7 verifier: " + str(error), file=sys.stderr)
        sys.exit(1)
