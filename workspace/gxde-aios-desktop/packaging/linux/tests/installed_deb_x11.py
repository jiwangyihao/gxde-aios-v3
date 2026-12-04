#!/usr/bin/env python3
"""Observe the three real .deb desktop entries on a disposable offline X11 desktop.

This is extracted-package runtime evidence, not a dpkg installation transaction.
No product service is started, no application state is injected, and no host
profile, display, session bus, or package database is modified.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import secrets
import shutil
import signal
import stat
import struct
import subprocess as sp
import sys
import tarfile
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT / "tests"))
from attachments.desktop import _Accessibility, _private_environment
from attachments.verify import line, require, stop
from installed_entrypoints_x11 import IDS, NAMES, TITLES, gio_modules

SYSTEM_PATH = "/usr/bin:/bin"
EDITABLE_STATE = 1 << 7
GUEST = Path("/mnt/profile")
EXECUTABLE = Path("usr/bin/gxde-aios-desktop")
DATA = Path("usr/share")
REQUIRED_TOOLS = ("unshare", "mount", "dpkg-deb", "strace", "dbus-run-session",
                  "dbus-daemon", "Xvfb", "openbox", "xdotool", "xprop", "xwininfo",
                  "xdpyinfo", "localedef", "ip")
LIMITATIONS = [
    "The actual deb is inspected and extracted privately with dpkg-deb; no native dpkg install, upgrade, removal, maintainer script, or dependency installation occurs.",
    "Qt, QPA/SVG plugins, fonts, Python observation modules, and other system dependencies are supplied by the current environment; this does not prove clean-system dependency resolution.",
    "Gio resolves the unmodified packaged desktop IDs through the extracted XDG data directory and the extracted executable through PATH; this is not a host menu or /usr installation claim.",
    "Only disconnected initial Chat, Portal, and Todo screens are observed on Xvfb/Openbox; no model, DSH service, tray lifecycle, persistence, business operation, Wayland, or native-device behavior is tested.",
    "Cleanup uses supervisor termination and a private PID namespace, not an application graceful-quit action.",
]
RESOURCE_ERRORS = re.compile(
    r"QQmlApplicationEngine failed to load component|"
    r"(?:ReferenceError|TypeError|SyntaxError):|"
    r"module [^\n]+ is not installed|Type [^\n]+ unavailable|"
    r"(?:could not|cannot|failed to) (?:find|load)[^\n]*(?:Qt platform|platform plugin|library)|"
    r"no Qt platform plugin could be initialized|"
    r"qt\.qpa\.[^\n]*(?:could not|cannot|failed|not found)|"
    r"(?:QML |qrc:/|qt\.svg)[^\n]*(?:cannot|unable|failed|error|not found|no such file)|"
    r"(?:\.qml|\.svg)[^\n]*(?:not found|no such file|cannot open|cannot read|error loading)|"
    r"(?:cannot open|cannot read|failed to load|error loading)[^\n]*(?:\.qml|\.svg)",
    re.IGNORECASE,
)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def tool(name):
    executable = shutil.which(name, path=SYSTEM_PATH)
    require(executable is not None, "Missing private smoke prerequisite: " + name)
    return executable


def wait_for(description, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, "Timed out waiting for " + description)
        time.sleep(0.08)


class Commands:
    """Keep exact argv, exit status, and separate output streams, including probes."""

    def __init__(self, artifacts, scope):
        self.artifacts, self.scope = artifacts, scope
        self.directory = artifacts / "commands" / scope
        self.directory.mkdir(parents=True, exist_ok=True)
        self.sequence = 0

    def record(self, value):
        value = dict(value, scope=self.scope, timeNs=time.time_ns())
        raw = (json.dumps(value, ensure_ascii=False) + "\n").encode()
        fd = os.open(self.artifacts / "commands.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            require(os.write(fd, raw) == len(raw), "Incomplete command receipt")
        finally:
            os.close(fd)

    def spawn(self, stack, argv, label, *, pipe=False, env=None, session=False):
        self.sequence += 1
        stem = self.directory / (f"{self.sequence:03d}-" + label)
        argv = [str(part) for part in argv]
        if not os.path.isabs(argv[0]):
            argv[0] = tool(argv[0])
        stdout = stem.with_suffix(".stdout.log")
        stderr = stem.with_suffix(".stderr.log")
        out = sp.PIPE if pipe else stack.enter_context(stdout.open("wb"))
        err = stack.enter_context(stderr.open("wb"))
        self.record({"event": "command", "id": stem.name, "argv": argv, "cwd": os.getcwd(),
                     "stdout": "readiness/archive pipe" if pipe else str(stdout.relative_to(self.artifacts)),
                     "stderr": str(stderr.relative_to(self.artifacts))})
        process = sp.Popen(argv, stdin=sp.DEVNULL, stdout=out, stderr=err, env=env,
                           start_new_session=session)

        def finish():
            supervised = process.poll() is None
            try:
                stop(process)
            finally:
                self.record({"event": "exit", "id": stem.name, "pid": process.pid,
                             "exitCode": process.poll(), "supervisorTermination": supervised})
                if pipe:
                    process.stdout.close()

        stack.callback(finish)
        return process, stdout

    def run(self, argv, label, *, timeout=10, allowed=(0,), env=None):
        with ExitStack() as stack:
            process, output = self.spawn(stack, argv, label, env=env)
            try:
                code = process.wait(timeout=timeout)
            except sp.TimeoutExpired as error:
                raise AssertionError(f"Command timed out ({label}); see commands/{self.scope}") from error
            require(code in allowed,
                    f"Command failed ({label}, exit {code}); see commands/{self.scope}")
        return code, output.read_text(encoding="utf-8", errors="replace")


def failure(error):
    return {"type": type(error).__name__, "message": str(error)}


def namespaces():
    return {name: os.readlink("/proc/self/ns/" + name) for name in ("net", "pid", "mnt")}


def attest(root):
    current = namespaces()
    for name, value in current.items():
        require(value != os.environ["GXDE_DEB_OUTER_" + name.upper()],
                "Refusing the host " + name + " namespace")
    require(os.readlink("/proc/1/ns/pid") == current["pid"], "Private PID namespace needs its own proc mount")
    require(root == GUEST and root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077,
            "Expected a private, test-owned root")
    home = Path(os.environ["HOME"]).resolve(strict=True)
    require(home.is_relative_to(root) and home.stat().st_uid == os.getuid()
            and not home.stat().st_mode & 0o077, "Refusing a non-private profile")
    require(not any(key in os.environ for key in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
                                                 "GXDE_DSH_LAUNCH_URL", "LD_PRELOAD",
                                                 "LD_LIBRARY_PATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH")),
            "Refusing inherited display, runtime, or library settings")
    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    require(all(any(row.split()[4] == path and " - tmpfs " in row for row in mounts)
                for path in ("/tmp", "/run", "/mnt")), "Private socket and runtime mounts are missing")
    return current


def profile_environment(root, *, guest=None):
    """Create, rather than reuse, every writable application search directory."""
    destination = guest or root
    values = {}
    for key, directory in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                           ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                           ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "runtime"),
                           ("XDG_CONFIG_DIRS", "config-dirs"), ("XDG_DATA_DIRS", "data-dirs"),
                           ("TMPDIR", "tmp"), ("DSH_HOME", "dsh"), ("DSH_AGENTS_HOME", "agents")):
        (root / directory).mkdir(mode=0o700)
        values[key] = str(destination / directory)
    values["USERPROFILE"] = values["HOME"]
    return values


def inspect_archive(commands, deb, artifacts):
    """Reject traversal and special-file payloads before dpkg-deb writes anything."""
    manifest = {}
    with ExitStack() as stack:
        process, _ = commands.spawn(stack, ["dpkg-deb", "--fsys-tarfile", deb], "data-tar", pipe=True)
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                name = PurePosixPath(member.name)
                require(not name.is_absolute() and ".." not in name.parts, "Unsafe archive path: " + member.name)
                key = str(name)
                require(key not in manifest, "Duplicate archive path: " + key)
                require(member.isdir() or member.isfile() or member.issym() or member.islnk(),
                        "Unsupported special file in deb payload: " + key)
                entry = {"path": key, "size": member.size, "mode": oct(member.mode),
                         "type": "directory" if member.isdir() else "symlink" if member.issym()
                         else "hardlink" if member.islnk() else "file"}
                if member.issym() or member.islnk():
                    target = PurePosixPath(member.linkname)
                    require(not target.is_absolute(), "Absolute archive link: " + key)
                    resolved = posixpath.normpath(str(name.parent / target) if member.issym() else str(target))
                    require(resolved != ".." and not resolved.startswith("../"), "Escaping archive link: " + key)
                    entry.update(link=member.linkname, target=resolved)
                manifest[key] = entry
        # Consume tar padding as well: the producer must not block on a full pipe.
        while process.stdout.read(65536):
            pass
        require(process.wait(timeout=15) == 0, "dpkg-deb data inspection failed")
    for entry in manifest.values():
        paths = [entry["path"]] + ([entry["target"]] if "target" in entry else [])
        for path in paths:
            require(all(manifest.get(str(parent), {}).get("type", "directory") == "directory"
                        for parent in PurePosixPath(path).parents), "Archive writes through a link: " + path)
        if entry["type"] == "hardlink":
            require(manifest.get(entry["target"], {}).get("type") == "file",
                    "Archive hardlink does not name a regular member: " + entry["path"])
    save(artifacts / "payload-manifest.json", list(manifest.values()))


def extract_package(args, root, commands):
    before = digest(args.deb)
    commands.run(["dpkg-deb", "--info", args.deb], "deb-info")
    commands.run(["dpkg-deb", "--contents", args.deb], "deb-contents")
    _, raw_control = commands.run(["dpkg-deb", "--field", args.deb], "deb-control")
    control = Parser().parsestr(raw_control)
    require(all(control.get(key) for key in ("Package", "Version", "Architecture", "Depends")),
            "Deb control lacks package, version, architecture, or dependency metadata")
    inspect_archive(commands, args.deb, args.artifacts)
    payload = root / "payload"
    payload.mkdir(mode=0o700)
    commands.run(["dpkg-deb", "--extract", args.deb, payload], "deb-extract", timeout=30)
    require(digest(args.deb) == before, "Deb changed during inspection/extraction")
    for path in payload.rglob("*"):
        require(path.resolve().is_relative_to(payload), "Extracted payload escaped its private root")
    app = payload / EXECUTABLE
    require(app.is_file() and os.access(app, os.X_OK), "Packaged executable is missing or not executable")
    with app.open("rb") as binary:
        header = binary.read(20)
    require(len(header) == 20 and header[:4] == b"\x7fELF" and header[4] in (1, 2) and header[5] in (1, 2),
            "Packaged executable is not an ELF")
    actual = digest(app)
    require(actual == args.expected_elf_sha256,
            f"Extracted ELF hash mismatch: expected {args.expected_elf_sha256}, got {actual}")
    require({path.name for path in (payload / DATA / "applications").glob("*.desktop")} == set(IDS.values()),
            "The deb does not contain exactly the three formal desktop IDs")
    return {"sha256": before, "control": dict(control.items()), "payloadManifest": "payload-manifest.json",
            "executable": str(EXECUTABLE), "executableSha256": actual,
            "expectedElfSha256": args.expected_elf_sha256, "elfClass": 32 if header[4] == 1 else 64,
            "elfMachine": struct.unpack(("<" if header[5] == 1 else ">") + "H", header[18:20])[0],
            "extractionOnly": True, "nativeInstallationPerformed": False}


def discover(root, artifacts):
    Gio, GLib, desktop_type = gio_modules()
    payload, found, metadata = root / "payload", {}, {}
    entries = Gio.AppInfo.get_all()
    for kind, desktop_id in IDS.items():
        matches = [entry for entry in entries if entry.get_id() == desktop_id]
        require(len(matches) == 1 and isinstance(matches[0], desktop_type),
                "Gio discovery is missing or ambiguous: " + desktop_id)
        entry = matches[0]
        filename = payload / DATA / "applications" / desktop_id
        require(Path(entry.get_filename()).resolve(strict=True) == filename and entry.should_show(),
                "Gio did not discover the visible packaged desktop file: " + desktop_id)
        by_id = desktop_type.new(desktop_id)
        require(by_id is not None and Path(by_id.get_filename()).resolve() == filename,
                "Gio desktop ID lookup differs from enumeration")
        keyfile = GLib.KeyFile()
        keyfile.load_from_file(str(filename), GLib.KeyFileFlags.KEEP_TRANSLATIONS)
        require(entry.get_name() == NAMES[kind][0]
                and keyfile.get_locale_string("Desktop Entry", "Name", "zh_CN") == NAMES[kind][1],
                "Unexpected packaged menu names: " + desktop_id)
        icon_name = desktop_id.removesuffix(".desktop")
        icon = entry.get_icon()
        require(isinstance(icon, Gio.ThemedIcon) and icon_name in icon.get_names()
                and keyfile.get_string("Desktop Entry", "Icon") == icon_name,
                "Packaged menu entry lacks its named icon")
        icon_file = payload / DATA / "icons/hicolor/scalable/apps" / (icon_name + ".svg")
        require(icon_file.resolve(strict=True).is_relative_to(payload)
                and ET.parse(icon_file).getroot().tag == "{http://www.w3.org/2000/svg}svg",
                "Packaged icon is not a contained SVG")
        executable = shutil.which(entry.get_executable())
        require(executable is not None and os.path.samefile(executable, payload / EXECUTABLE),
                "Gio executable resolution did not select the extracted ELF")
        command = keyfile.get_string("Desktop Entry", "Exec")
        require(command == "gxde-aios-desktop --" + kind, "Unexpected packaged Exec action: " + desktop_id)
        evidence = artifacts / "packaged-entries"
        evidence.mkdir(exist_ok=True)
        # Small original assets are receipts; neither they nor Exec are rewritten.
        for source in (filename, icon_file):
            destination = evidence / source.name
            if not destination.exists():
                shutil.copyfile(source, destination)
            require(digest(destination) == digest(source), "Packaged asset changed between entry launches")
        found[kind] = entry
        metadata[kind] = {"desktopId": desktop_id, "file": str(filename.relative_to(payload)),
                          "name": entry.get_name(), "localizedName": NAMES[kind][1], "exec": command,
                          "desktopSha256": digest(filename), "icon": icon_name,
                          "iconFile": str(icon_file.relative_to(payload)), "iconSha256": digest(icon_file),
                          "visibleInGioAppInfo": True, "resolvedByDesktopId": True}
    return found, metadata


def process_identity(pid, app):
    proc = Path("/proc") / str(pid)
    try:
        actual, expected = (proc / "exe").stat(), app.stat()
        if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
            return None
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        owned = {name: os.readlink(proc / "ns" / name) for name in ("net", "pid", "mnt")}
        require(owned == namespaces(), "Application escaped the private namespaces")
        return {"pid": pid, "startTicks": int(fields[19]), "exeDevice": actual.st_dev,
                "exeInode": actual.st_ino, "exe": os.readlink(proc / "exe"), "namespaces": owned}
    except (FileNotFoundError, ProcessLookupError):
        return None


def owned_processes(app):
    return [int(path.name) for path in Path("/proc").iterdir()
            if path.name.isdecimal() and process_identity(int(path.name), app) is not None]


def boot_desktop(stack, profile, commands):
    # Follow attachments.verify's authenticated Xvfb/readiness and private AT-SPI protocol,
    # while retaining every command and stderr stream instead of discarding WM output.
    auth = profile / "Xauthority"
    def field(value):
        return struct.pack("!H", len(value)) + value
    auth.write_bytes(struct.pack("!H", 65535) + field(b"") + field(b"")
                     + field(b"MIT-MAGIC-COOKIE-1") + field(secrets.token_bytes(16)))
    x, _ = commands.spawn(stack, ["Xvfb", "-displayfd", "1", "-auth", auth, "-nolisten", "tcp",
                                  "-screen", "0", "1600x1000x24", "-dpi", "96", "-noreset", "-nolock"],
                          "xvfb", pipe=True)
    number = line(x.stdout.fileno(), 16)
    require(number.isdecimal(), "Xvfb did not return a display number")
    os.environ.update(DISPLAY=":" + number, XAUTHORITY=str(auth), GXDE_ATTACHMENT_XVFB_PID=str(x.pid))
    commands.record({"event": "readiness", "service": "Xvfb", "pid": x.pid, "display": ":" + number})
    commands.run(["xdpyinfo"], "display-ready", timeout=4)
    wm, _ = commands.spawn(stack, ["openbox", "--sm-disable"], "openbox")
    def wm_ready():
        require(wm.poll() is None, "Private Openbox exited during startup")
        return "window id #" in commands.run(["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"], "wm-ready")[1]
    wait_for("private window manager", wm_ready, timeout=5)
    bus, _ = commands.spawn(stack, ["dbus-daemon", "--session", "--nofork", "--nopidfile",
                                     "--address=unix:path=" + str(profile / "access-bus"), "--print-address=1"],
                            "accessibility-bus", pipe=True)
    address = line(bus.stdout.fileno(), 4)
    require(address.startswith("unix:path=" + str(profile / "access-bus")), "Wrong accessibility bus address")
    os.environ["AT_SPI_BUS_ADDRESS"] = address
    commands.record({"event": "readiness", "service": "AT-SPI bus", "pid": bus.pid, "address": address})
    commands.run(["xprop", "-root", "-f", "AT_SPI_BUS", "8s", "-set", "AT_SPI_BUS", address], "publish-accessibility")
    _private_environment(profile)
    return {"xvfbPid": x.pid, "display": os.environ["DISPLAY"], "openboxPid": wm.pid,
            "accessibilityBusPid": bus.pid, "sessionBus": os.environ["DBUS_SESSION_BUS_ADDRESS"],
            "accessibilityBus": address, "authenticated": True}


def stop_application(app, receipt):
    pids = owned_processes(app)
    for pid in pids:
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 3
    while owned_processes(app) and time.monotonic() < deadline:
        time.sleep(0.05)
    killed = owned_processes(app)
    for pid in killed:
        os.kill(pid, signal.SIGKILL)
    wait_for("supervised application teardown", lambda: not owned_processes(app), timeout=3)
    receipt.update(method="supervisor SIGTERM, then SIGKILL if needed", signalledPids=pids,
                   killedPids=killed, ownedProcessesRemaining=0, gracefulQuitTested=False)


def window_ids(commands, title):
    return commands.run(["xdotool", "search", "--all", "--onlyvisible", "--name",
                         "^" + re.escape(title) + "$"], "window-search", allowed=(0, 1), timeout=3)[1].split()


def window_geometry(commands, xid):
    _, info = commands.run(["xwininfo", "-id", xid, "-stats"], "window-geometry")
    require("Map State: IsViewable" in info, "The owned X11 window is not viewable")
    rectangle = []
    for key in ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height"):
        match = re.search(r"^\s*" + re.escape(key) + r":\s*(-?\d+)", info, re.MULTILINE)
        require(match is not None, "Missing X11 geometry field: " + key)
        rectangle.append(int(match[1]))
    return rectangle


def observe_window(commands, kind, pid):
    def located():
        matches = window_ids(commands, TITLES[kind])
        require(len(matches) <= 1, "Duplicate visible " + kind + " windows")
        return matches[0] if matches else None
    xid = wait_for("visible " + kind + " window", located)
    _, properties = commands.run(["xprop", "-id", xid, "_NET_WM_PID", "WM_CLASS", "_NET_WM_NAME"], "window-properties")
    owner = re.search(r"_NET_WM_PID[^=]*=\s*(\d+)", properties)
    require(owner is not None and int(owner[1]) == pid, "Visible window is not owned by the Gio-launched process")
    for other in IDS:
        require(other == kind or not window_ids(commands, TITLES[other]), "Cold entry opened an additional formal surface")
    commands.run(["xdotool", "windowmove", "--sync", xid, "30", "45", "windowactivate", "--sync", xid], "position-window")
    return {"xid": xid, "title": TITLES[kind], "netWmPid": pid, "rect": window_geometry(commands, xid),
            "properties": properties.strip(), "viewable": True}


# Expected first-screen semantics, not mutable counts, incidental layout, or click-through wiring.
CONTROLS = {
    "chat": {"connect": ("连接 DSH", "Action", True, True),
             "menu": ("桌面菜单", "Action", True, True),
             "draft": ("消息草稿", "Text", True, False)},
    "portal": {"drop": ("暂存区放置区", "Component", None, False),
               "addText": ("添加文本", "Action", True, True),
               "offline": ("暂存区只读", None, None, True),
               "empty": ("把内容放在这里", None, None, False)},
    "todo": {"draft": ("新的待办内容", "Text", True, False),
             "add": ("添加", "Action", False, False),
             "connect": ("连接待办主机", "Action", True, True),
             "offline": ("共享待办未就绪", None, None, True)},
}


def node_record(node):
    return {"name": node.name, "text": node.text, "rect": list(node.rect), "states": node.states,
            "interfaces": sorted(node.interfaces), "enabled": node.enabled, "visible": node.visible}


def observe_controls(commands, accessibility, pid, app, identity, kind, window, result):
    def present():
        require(process_identity(pid, app) == identity, "Gio-launched process exited or changed during observation")
        window["rect"] = window_geometry(commands, window["xid"])
        x, y, width, height = window["rect"]
        nodes = [node for node in accessibility.nodes(pid) if node.visible]
        result["visibleAccessibility"] = [node_record(node) for node in nodes]
        roots = [node for node in nodes if node.name == TITLES[kind] and "Component" in node.interfaces]
        if len(roots) != 1 or list(roots[0].rect) != window["rect"]:
            return None
        witnesses = {}
        for key, (name, interface, enabled, _pixels) in CONTROLS[kind].items():
            matches = [node for node in nodes if node.name == name
                       and (interface is None or interface in node.interfaces)]
            if not matches:
                return None
            require(len(matches) == 1, "Ambiguous initial control: " + name)
            node = matches[0]
            if enabled is not None and node.enabled != enabled:
                return None
            nx, ny, nw, nh = node.rect
            require(x <= nx + nw / 2 < x + width and y <= ny + nh / 2 < y + height,
                    "Accessible control lies outside the owned window: " + name)
            witnesses[key] = node_record(node)
        if "draft" in witnesses:
            require(witnesses["draft"]["text"] == "", "A fresh entry unexpectedly contains a draft")
            require(witnesses["draft"]["states"] & EDITABLE_STATE, "The disconnected draft is not editable")
        return witnesses
    return wait_for("meaningful disconnected " + kind + " controls", present)


def capture_pixels(commands, artifacts, kind, window, controls):
    from PIL import ImageGrab, ImageStat
    x, y, width, height = window["rect"]

    def painted():
        shot = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("RGB")
        require(window_geometry(commands, window["xid"]) == window["rect"],
                "The owned window moved or resized during pixel capture")
        require(width >= 200 and height >= 150 and x >= 0 and y >= 0
                and x + width <= shot.width and y + height <= shot.height,
                "Owned window is outside the private screenshot")
        pixels = {}
        for key, (_name, _interface, _enabled, required) in CONTROLS[kind].items():
            if not required:
                continue
            nx, ny, nw, nh = controls[key]["rect"]
            require(nx >= x and ny >= y and nx + nw <= x + width and ny + nh <= y + height,
                    "Pixel witness is clipped outside its window: " + key)
            stats = ImageStat.Stat(shot.crop((nx, ny, nx + nw, ny + nh)))
            if max(high - low for low, high in stats.extrema) < 16 or max(stats.stddev) < 2:
                return None
            pixels[key] = {"rect": [nx, ny, nw, nh], "channelExtrema": stats.extrema,
                           "channelStddev": stats.stddev}
        return shot, pixels

    # AT-SPI can publish a control just before its first frame is painted.
    shot, pixels = wait_for("painted " + kind + " controls", painted, timeout=5)
    directory = artifacts / kind
    full, cropped = directory / "screen.png", directory / "window.png"
    shot.save(full)
    shot.crop((x, y, x + width, y + height)).save(cropped)
    for key, evidence in pixels.items():
        nx, ny, nw, nh = evidence["rect"]
        path = directory / ("control-" + key + ".png")
        shot.crop((nx, ny, nx + nw, ny + nh)).save(path)
        evidence.update(file=str(path.relative_to(artifacts)), sha256=digest(path))
    return {"screen": str(full.relative_to(artifacts)), "screenSha256": digest(full),
            "window": str(cropped.relative_to(artifacts)), "windowSha256": digest(cropped),
            "screenSize": list(shot.size), "controls": pixels,
            "method": "X11 framebuffer capture, with nonuniform pixels inside owned accessible controls"}


def entry_worker(args, root):
    kind = os.environ["GXDE_DEB_KIND"]
    require(kind in IDS, "Unknown private entry request")
    result = {"status": "failed", "desktopId": IDS[kind], "cleanup": {}}
    destination = args.artifacts / kind
    destination.mkdir(exist_ok=True)
    commands = Commands(args.artifacts, kind)
    try:
        result["namespaces"] = attest(root)
        profile = Path(os.environ["HOME"]).parent
        require(profile == root / "profiles" / kind, "Wrong fresh entry profile")
        result["profile"] = {key: os.environ[key] for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                                              "XDG_CACHE_HOME", "XDG_RUNTIME_DIR")}
        app = root / "payload" / EXECUTABLE
        require(not owned_processes(app), "Cold entry already has an application process")
        with ExitStack() as stack:
            result["desktop"] = boot_desktop(stack, profile, commands)
            entries, result["packagedEntries"] = discover(root, args.artifacts)
            accessibility = _Accessibility()
            stack.callback(accessibility.close)
            stack.callback(stop_application, app, result["cleanup"])
            def failure_surface(error_type, _error, _traceback):
                if error_type is not None:
                    try:
                        from PIL import ImageGrab
                        _private_environment(profile)
                        path = destination / "failure-screen.png"
                        ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(path)
                        result["failureScreenshot"] = {"file": str(path.relative_to(args.artifacts)),
                                                       "sha256": digest(path)}
                    except Exception as capture_error:
                        result["failureScreenshotError"] = failure(capture_error)
                return False
            stack.push(failure_surface)
            Gio, GLib, _ = gio_modules()
            context, launched = Gio.AppLaunchContext(), []
            for key, value in (("LOCPATH", str(root / "locale")), ("LANG", "zh_CN.UTF-8"), ("LC_ALL", "zh_CN.UTF-8")):
                context.setenv(key, value)
            def received(_context, _info, platform_data):
                data = platform_data.unpack()
                pid = data.get("pid", 0)
                if hasattr(pid, "unpack"):
                    pid = pid.unpack()
                launched.append(int(pid))
            context.connect("launched", received)
            commands.record({"event": "gio-launch", "api": "Gio.DesktopAppInfo.launch",
                             "desktopId": IDS[kind], "desktopFile": entries[kind].get_filename(),
                             "exec": result["packagedEntries"][kind]["exec"], "uris": []})
            require(entries[kind].launch([], context), "Gio rejected the packaged entry launch")
            main_context = GLib.MainContext.default()
            while main_context.pending():
                main_context.iteration(False)
            require(len(launched) == 1 and launched[0] > 1, "Gio did not provide exactly one launched PID")
            pid = launched[0]
            result["launch"] = {"api": "Gio.DesktopAppInfo.launch", "desktopId": IDS[kind], "pid": pid,
                                "mode": "cold", "desktopFileRewritten": False, "syntheticExecSubstitute": False}
            save(destination / "launch.json", result["launch"])
            identity = wait_for("Gio PID executing the extracted ELF", lambda: process_identity(pid, app))
            result["process"] = dict(identity, executableSha256=digest(Path("/proc") / str(pid) / "exe"),
                                     cmdline=(Path("/proc") / str(pid) / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0"))
            require(result["process"]["executableSha256"] == args.expected_elf_sha256,
                    "Running /proc executable hash differs from the expected ELF")
            require(result["process"]["cmdline"][1:] == ["--" + kind], "Running argv differs from the packaged entry")
            result["window"] = observe_window(commands, kind, pid)
            result["controls"] = observe_controls(commands, accessibility, pid, app, identity, kind, result["window"], result)
            result["pixels"] = capture_pixels(commands, args.artifacts, kind, result["window"], result["controls"])
            require(process_identity(pid, app) == identity and owned_processes(app) == [pid],
                    "The observed entry does not have exactly one stable owned process")
            result["firstScreen"] = {"disconnected": True, "freshProfile": True, "productActionsInvoked": False,
                                     "qmlStateInjected": False, "modelOrServiceStartedByHarness": False}
        result["status"] = "passed"
    except Exception as error:
        result["failure"] = failure(error)
        traceback.print_exc()
    finally:
        save(destination / "result.json", result)
    return result["status"] == "passed"


def reap_children():
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def sweep_namespace():
    """PID 1 owns all these children, including detached Gio/DBus descendants."""
    require(os.getpid() == 1, "Only the private namespace supervisor may sweep children")
    def children():
        reap_children()
        return [int(path.name) for path in Path("/proc").iterdir()
                if path.name.isdecimal() and int(path.name) > 1]
    seen = children()
    for sig, duration in ((signal.SIGTERM, 1.5), (signal.SIGKILL, 2)):
        for pid in children():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + duration
        while children() and time.monotonic() < deadline:
            time.sleep(0.05)
    remaining = children()
    require(not remaining, "Private namespace children survived supervisor cleanup: " + str(remaining))
    return {"remainingPids": remaining, "additionalSupervisedPids": seen, "gracefulQuitTested": False}


def audit_application_trace(prefix, pid, app):
    pending, seen, execs, network = [pid], set(), [], []
    entered = False
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        path = prefix.with_name(prefix.name + "." + str(current))
        require(path.is_file(), "Missing application syscall trace for PID " + str(current))
        active = current != pid
        for row in path.read_text(errors="replace").splitlines():
            match = re.match(r'(?:execve\(|execveat\([^,]+,\s*)"((?:\\x[0-9a-f]{2})*)"', row)
            if match:
                executable = bytes.fromhex(match[1].replace("\\x", "")).decode("utf-8", errors="replace")
                if not active and executable == str(app) and re.search(r"= 0$", row):
                    active = entered = True
                    execs.append({"pid": current, "executable": executable, "successful": True})
                    continue
                require(not active, "Application attempted to execute another program: " + executable)
            if not active:
                continue
            child = re.search(r"\b(?:clone3?|fork|vfork)\b.*=\s*(\d+)$", row)
            if child:
                pending.append(int(child[1]))
            if any(call in row for call in ("connect(", "sendto(", "sendmsg(")) and re.search(r"sa_family=AF_INET6?\b", row):
                network.append({"pid": current, "syscall": row})
    require(entered and len(execs) == 1, "No successful extracted ELF exec matches the Gio receipt")
    require(not network, "Disconnected application attempted IP traffic: " + json.dumps(network[:5]))
    return {"successfulExecs": execs, "tracedApplicationPidsAndThreads": sorted(seen),
            "ipConnectOrDatagramAttempts": 0, "additionalApplicationExecAttempts": 0,
            "scope": "Gio-reported application PID after its actual exec, plus all traced descendants"}


def diagnostics(artifacts):
    errors = []
    for path in sorted((artifacts / "commands").rglob("*.log")):
        for number, text in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if RESOURCE_ERRORS.search(text):
                errors.append({"file": str(path.relative_to(artifacts)), "line": number, "text": text})
    return errors


def namespace_worker(args, root):
    result = {"scenario": "linux-deb-extracted-x11", "status": "failed", "limitations": LIMITATIONS,
              "entries": {kind: {"status": "not-run", "desktopId": desktop_id} for kind, desktop_id in IDS.items()}}
    commands = Commands(args.artifacts, "namespace")
    try:
        result["isolation"] = {"namespaces": attest(root), "freshProfiles": True, "privateTmpAndRunMounts": True}
        require(os.getpid() == 1, "Expected the private PID namespace supervisor")
        _, links = commands.run(["ip", "-j", "link", "show"], "network-interfaces")
        require({row["ifname"] for row in json.loads(links)} == {"lo"}, "Private network contains a non-loopback interface")
        result["isolation"]["interfaces"] = json.loads(links)
        result["environment"] = {"osRelease": Path("/etc/os-release").read_text(),
                                 "python": sys.version, "systemDependenciesSuppliedByCurrentEnvironment": True,
                                 "dependencyInstallationPerformed": False}
        result["package"] = extract_package(args, root, commands)
        locale = root / "locale"
        locale.mkdir(mode=0o700)
        commands.run(["localedef", "--no-archive", "-i", "zh_CN", "-f", "UTF-8", locale / "zh_CN.UTF-8"],
                     "private-locale", timeout=15)
        (root / "profiles").mkdir(mode=0o700)
        for kind in IDS:
            directory = args.artifacts / kind
            directory.mkdir()
            profile = root / "profiles" / kind
            profile.mkdir(mode=0o700)
            env = dict(os.environ, **profile_environment(profile))
            env.update(GXDE_DEB_MODE="entry", GXDE_DEB_KIND=kind,
                       PATH=str(root / "payload/usr/bin") + ":" + SYSTEM_PATH,
                       XDG_DATA_DIRS=str(root / "payload" / DATA))
            # Openbox may read the system theme, but Gio must not enumerate host applications.
            (profile / "data/themes").symlink_to("/usr/share/themes", target_is_directory=True)
            prefix = directory / "syscalls"
            command = ["strace", "-ff", "-qq", "-xx", "-s", "256", "-e",
                       "trace=process,connect,sendto,sendmsg", "-o", prefix, "--",
                       tool("dbus-run-session"), "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
                       *arguments(args)]
            command_error = None
            try:
                commands.run(command, kind + "-session", timeout=75, env=env)
            except Exception as error:
                command_error = failure(error)
            finally:
                cleanup = sweep_namespace()
            path = directory / "result.json"
            entry = json.loads(path.read_bytes()) if path.exists() else {
                "status": "failed", "desktopId": IDS[kind], "failure": command_error or {
                    "type": "MissingReceipt", "message": "Private entry worker produced no result"}}
            entry["namespaceCleanup"] = cleanup
            if command_error:
                entry["status"] = "failed"
                entry["supervisorFailure"] = command_error
            if entry["status"] == "passed":
                try:
                    entry["syscalls"] = audit_application_trace(prefix, entry["launch"]["pid"], root / "payload" / EXECUTABLE)
                except Exception as error:
                    entry.update(status="failed", failure=failure(error))
            save(path, entry)
            result["entries"][kind] = entry
        result["resourceErrors"] = diagnostics(args.artifacts)
        require(not result["resourceErrors"], "QPA/QML/SVG resource errors were logged; see resourceErrors")
        require(all(entry["status"] == "passed" for entry in result["entries"].values()),
                "One or more formal desktop entry observations failed; see entries")
        result["status"] = "passed"
    except Exception as error:
        result["failure"] = failure(error)
        traceback.print_exc()
    finally:
        try:
            result["supervisorCleanup"] = sweep_namespace()
        except Exception as error:
            result.update(status="failed", cleanupFailure=failure(error))
        save(args.artifacts / "result.json", result)
    return result["status"] == "passed"


def arguments(args):
    return ["--deb", str(args.deb), "--expected-elf-sha256", args.expected_elf_sha256,
            "--artifacts", str(args.artifacts)]


def terminate_outer(process):
    # --kill-child=KILL couples the private PID 1 lifetime to unshare, even for detached children.
    for sig, delay in ((signal.SIGTERM, 0.2), (signal.SIGKILL, 0)):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        if delay:
            time.sleep(delay)
    process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deb", required=True, type=Path)
    parser.add_argument("--expected-elf-sha256", required=True)
    parser.add_argument("--artifacts", required=True, type=Path, help="New, non-existing receipt directory")
    args = parser.parse_args()
    os.umask(0o077)
    require(re.fullmatch(r"[0-9a-fA-F]{64}", args.expected_elf_sha256) is not None, "Expected a 64-digit ELF SHA-256")
    args.expected_elf_sha256 = args.expected_elf_sha256.lower()
    mode = os.environ.get("GXDE_DEB_MODE")
    if mode:
        require(mode in ("namespace", "entry"), "Unknown private smoke mode")
        return 0 if (namespace_worker if mode == "namespace" else entry_worker)(args, GUEST) else 1

    # NEWDIR avoids mixing receipts with an older success or overwriting user data.
    args.artifacts = args.artifacts.absolute()
    args.artifacts.mkdir(parents=True, mode=0o700, exist_ok=False)
    args.artifacts = args.artifacts.resolve(strict=True)
    result = {"scenario": "linux-deb-extracted-x11", "status": "failed", "limitations": LIMITATIONS,
              "entries": {kind: {"status": "not-run", "desktopId": desktop_id} for kind, desktop_id in IDS.items()}}
    commands = Commands(args.artifacts, "supervisor")
    summary = args.artifacts / "result.json"
    try:
        args.deb = args.deb.resolve(strict=True)
        require(stat.S_ISREG(args.deb.stat().st_mode), "--deb must name a regular file")
        for name in REQUIRED_TOOLS:
            tool(name)
        require(Path("/usr/bin/python3").is_file(), "System Python 3 is required for Gio, D-Bus, and Pillow")
        with tempfile.TemporaryDirectory(prefix="w6-deb-") as temporary:
            root = Path(temporary)
            for name in ("artifacts", "source"):
                (root / name).mkdir(mode=0o700)
            (root / "package.deb").touch(mode=0o600)
            env = {"PATH": SYSTEM_PATH, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "1",
                   "USER": "deb-smoke", "LOGNAME": "deb-smoke", "PYTHONDONTWRITEBYTECODE": "1",
                   "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "LIBGL_ALWAYS_SOFTWARE": "1",
                   "QT_QUICK_CONTROLS_STYLE": "Fusion", "QT_SCALE_FACTOR": "1",
                   "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1", "GTK_USE_PORTAL": "0",
                   "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
                   "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(GUEST / "no-system-bus"),
                   "GXDE_DEB_MODE": "namespace", **profile_environment(root, guest=GUEST)}
            for name, value in namespaces().items():
                env["GXDE_DEB_OUTER_" + name.upper()] = value
            inner = argparse.Namespace(deb=GUEST / "package.deb", artifacts=GUEST / "artifacts",
                                       expected_elf_sha256=args.expected_elf_sha256)
            script = GUEST / "source" / Path(__file__).resolve().relative_to(PROJECT)
            mount_script = (
                'mount -t tmpfs -o mode=0700,nodev,nosuid tmpfs /mnt; mkdir -m 700 /mnt/profile; '
                'mount --bind "$1" /mnt/profile; '
                'mount --bind "$2" /mnt/profile/package.deb; mount -o remount,bind,ro /mnt/profile/package.deb; '
                'mount --bind "$3" /mnt/profile/artifacts; '
                'mount --bind "$4" /mnt/profile/source; mount -o remount,bind,ro /mnt/profile/source; '
                'mount -t tmpfs -o mode=1777,nodev,nosuid tmpfs /tmp; '
                'mount -t tmpfs -o mode=0755,nodev,nosuid tmpfs /run; '
                'cd /mnt/profile; shift 4; exec "$@"'
            )
            command = ["unshare", "--user", "--map-root-user", "--mount", "--propagation", "private",
                       "--net", "--pid", "--fork", "--mount-proc", "--kill-child=KILL", "/bin/sh", "-ec",
                       mount_script, "private-deb-smoke", root, args.deb, args.artifacts, PROJECT,
                       "/usr/bin/python3", "-B", script, *arguments(inner)]
            with ExitStack() as stack:
                process, _ = commands.spawn(stack, command, "namespace", env=env, session=True)
                try:
                    code = process.wait(timeout=260)
                finally:
                    terminate_outer(process)
                if summary.exists():
                    result = json.loads(summary.read_bytes())
                require(code == 0, f"Isolated smoke supervisor exited {code}; see commands/supervisor")
                require(result["status"] == "passed", "Isolated supervisor did not produce a passing result")
        result["outerCleanup"] = {"privateNamespaceExited": True, "temporaryExtractionRemoved": True,
                                  "nativeInstallationPerformed": False, "gracefulQuitTested": False}
        result["resourceErrors"] = diagnostics(args.artifacts)
        require(not result["resourceErrors"], "QPA/QML/SVG resource errors were logged; see resourceErrors")
    except (Exception, KeyboardInterrupt) as error:
        if summary.exists():
            result = json.loads(summary.read_bytes())
        result.update(status="failed", supervisorFailure=failure(error))
        result["resourceErrors"] = diagnostics(args.artifacts)
        traceback.print_exc()
    finally:
        result["input"] = {"deb": str(args.deb), "expectedElfSha256": args.expected_elf_sha256,
                           "witnessSha256": digest(Path(__file__).resolve())}
        save(summary, result)
    print(("PASS" if result["status"] == "passed" else "FAIL") + ": extracted-deb X11 entrypoints; " + str(summary))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
