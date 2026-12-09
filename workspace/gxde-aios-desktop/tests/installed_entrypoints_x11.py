#!/usr/bin/env python3
"""Installed XDG entrypoints and real XEmbed Todo tray, on a disposable desktop.

Uses a private Portal-only DSH service for acknowledged staging, never a host display or menu. Raw process output and
syscall traces stay in the disposable directory; artifacts contain observations,
not application logs. F026/F027/F028 results do not update W1's acceptance ledger.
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
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
import traceback
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display, line, records, require, stop


IDS = {"chat": "gxde-aios-desktop.desktop", "portal": "gxde-aios-portal.desktop", "todo": "gxde-aios-todo.desktop"}
TITLES = {"portal": "传送门 · GXDE AIOS", "todo": "待办 · GXDE AIOS",
          "chat": "小埃同学"}
NAMES = {"chat": ("GXDE AIOS Chat", "GXDE AIOS 聊天"),
         "portal": ("GXDE AIOS Portal", "GXDE AIOS 传送门"),
         "todo": ("GXDE AIOS Todo", "GXDE AIOS 待办")}
PORTAL_OFFLINE = "暂存区只读"
OWNED_TEXT = "W4 installed Portal 自有文本\n  保留空格与 UTF-8：λ  \n最后一行"
OFFLINE_DRAFT = "W8 installed Todo: retain this input"


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def wait(description, predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, "Timed out: " + description)
        time.sleep(0.08)


def installed_prefix(root):
    # Both paths are disposable. DESTDIR also catches accidental absolute install
    # destinations; the later containment check rejects them, never installs them.
    return root / "destdir" / (root / "prefix").relative_to("/")


def relative_directory(value):
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts,
            "--bindir and --datadir must be relative install directories")
    return path


def common_arguments(args):
    return ["--build", str(args.build), "--bindir", str(args.bindir),
            "--datadir", str(args.datadir), "--tray", str(args.tray), "--artifacts", str(args.artifacts),
            "--portal-runtime", str(args.portal_runtime),
            *(["--clipboard", str(args.clipboard)] if args.clipboard else []),
            *(["--chat-menu-only"] if args.chat_menu_only else []),
            *(["--tray-recovery", args.tray_recovery] if args.tray_recovery else [])]


def attest_namespace(root):
    require(os.readlink("/proc/self/ns/net") != os.environ["GXDE_ENTRYPOINT_OUTER_NET"],
            "Refusing the personal network namespace")
    require(os.readlink("/proc/self/ns/pid") != os.environ["GXDE_ENTRYPOINT_OUTER_PID"],
            "Refusing the personal PID namespace")
    require(os.readlink("/proc/1/ns/pid") == os.readlink("/proc/self/ns/pid"),
            "Private PID namespace requires its own proc mount")
    require(root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0
            and Path(os.environ["HOME"]).resolve() == root / "home",
            "Expected a test-owned private profile")
    require("GXDE_DSH_LAUNCH_URL" not in os.environ and "WAYLAND_DISPLAY" not in os.environ,
            "Refusing inherited DSH or Wayland settings")


def install(args, root):
    prefix, destdir = root / "prefix", root / "destdir"
    prefix.mkdir(mode=0o700)
    destdir.mkdir(mode=0o700)
    with (root / "install.output").open("wb") as log:
        result = sp.run(["cmake", "--install", str(args.build), "--component", "Desktop",
                         "--prefix", str(prefix)], env=dict(os.environ, DESTDIR=str(destdir)),
                        stdout=log, stderr=log, timeout=25)
    require(result.returncode == 0, "Desktop component installation failed")
    target = installed_prefix(root)
    require(target.is_dir() and not any(prefix.iterdir()), "DESTDIR guard was not respected")
    for entry in destdir.rglob("*"):
        if entry.is_file() or entry.is_symlink():
            require(entry.resolve().is_relative_to(target),
                    "Desktop component installed outside the disposable prefix")
    app = target / args.bindir / "gxde-aios-desktop"
    require(app.is_file() and os.access(app, os.X_OK), "Installed official executable is missing")
    os.environ["PATH"] = str(app.parent) + ":/usr/bin:/bin"
    os.environ["XDG_DATA_DIRS"] = str(target / args.datadir)
    return app


def gio_modules():
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix
        desktop_type = GioUnix.DesktopAppInfo
    except (ValueError, ImportError):
        # GLib before the namespace split exports the same Unix API in Gio.
        desktop_type = Gio.DesktopAppInfo
    return Gio, GLib, desktop_type


def discover(args, root):
    Gio, GLib, desktop_type = gio_modules()
    prefix = installed_prefix(root)
    app = prefix / args.bindir / "gxde-aios-desktop"
    all_apps = Gio.AppInfo.get_all()
    found, evidence = {}, {}
    for kind, desktop_id in IDS.items():
        matches = [entry for entry in all_apps if entry.get_id() == desktop_id]
        require(len(matches) == 1 and isinstance(matches[0], desktop_type),
                "Installed XDG menu entry is missing or ambiguous: " + desktop_id)
        entry = matches[0]
        expected = prefix / args.datadir / "applications" / desktop_id
        filename = Path(entry.get_filename()).resolve(strict=True)
        require(filename == expected and filename.is_relative_to(prefix),
                "XDG discovery escaped the installed prefix")
        resolved_id = desktop_type.new(desktop_id)
        require(resolved_id is not None and Path(resolved_id.get_filename()).resolve() == filename,
                "XDG ID resolution differs from menu enumeration")
        require(entry.should_show(), "Installed desktop entry is hidden from the application menu")
        keyfile = GLib.KeyFile()
        keyfile.load_from_file(str(filename), GLib.KeyFileFlags.KEEP_TRANSLATIONS)
        require(entry.get_name() == NAMES[kind][0]
                and keyfile.get_locale_string("Desktop Entry", "Name", "zh_CN") == NAMES[kind][1],
                "Unexpected installed menu name: " + desktop_id)
        icon_name = desktop_id.removesuffix(".desktop")
        icon = entry.get_icon()
        require(isinstance(icon, Gio.ThemedIcon) and icon_name in icon.get_names()
                and keyfile.get_string("Desktop Entry", "Icon") == icon_name,
                "Installed entry does not use its distributable named icon")
        icon_file = prefix / args.datadir / "icons/hicolor/scalable/apps" / (icon_name + ".svg")
        require(icon_file.resolve(strict=True).is_relative_to(prefix), "Installed icon escaped the prefix")
        executable = shutil.which(entry.get_executable())
        require(executable is not None and os.path.samefile(executable, app),
                "Installed desktop entry does not resolve to the installed official executable")
        command = keyfile.get_string("Desktop Entry", "Exec")
        require(command == "gxde-aios-desktop --" + kind, "Wrong installed entry action: " + desktop_id)
        found[kind] = entry
        evidence[kind] = {"desktopId": desktop_id, "filename": str(filename.relative_to(prefix)),
                          "name": entry.get_name(), "localizedName": NAMES[kind][1], "icon": icon_name, "exec": command,
                          "desktopSha256": digest(filename.read_bytes()),
                          "iconSha256": digest(icon_file.read_bytes()), "visibleInGioAppInfo": True}
    return found, evidence


def process_identity(pid, app):
    proc = Path("/proc") / str(pid)
    try:
        executable = (proc / "exe").stat()
        installed = app.stat()
        if (executable.st_dev, executable.st_ino) != (installed.st_dev, installed.st_ino):
            return None
        tail = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        require((proc / "ns/net").readlink() == Path("/proc/self/ns/net").readlink()
                and (proc / "ns/pid").readlink() == Path("/proc/self/ns/pid").readlink(),
                "Installed process escaped the private namespaces")
        return {"pid": pid, "startTicks": int(tail[19]),
                "exeDevice": executable.st_dev, "exeInode": executable.st_ino}
    except (FileNotFoundError, ProcessLookupError):
        return None


def installed_processes(app):
    result = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            identity = process_identity(int(entry.name), app)
            if identity is not None:
                result[identity["pid"]] = identity
    return result


def launch_worker(args, root):
    """Short-lived Gio launcher, traced with its children; never an exe+flag shim."""
    _private_environment(root)
    found, metadata = discover(args, root)
    kind = os.environ["GXDE_ENTRYPOINT_KIND"]
    sequence = os.environ["GXDE_ENTRYPOINT_SEQUENCE"]
    require(kind in IDS and sequence.isdecimal(), "Invalid private launch request")
    Gio, GLib, _ = gio_modules()
    context, receipts = Gio.AppLaunchContext(), []
    context.setenv("LOCPATH", str(root / "locale"))
    context.setenv("LANG", "zh_CN.UTF-8")
    context.setenv("LC_ALL", "zh_CN.UTF-8")
    launch_file = root / "private-host-launch"
    if launch_file.exists():
        context.setenv("GXDE_DSH_LAUNCH_URL", launch_file.read_text())

    def launched(_context, _info, platform_data):
        data = platform_data.unpack()
        pid = data.get("pid", 0)
        if hasattr(pid, "unpack"):
            pid = pid.unpack()
        require(int(pid) > 1, "Gio did not supply a launched-process receipt")
        receipts.append({"sequence": int(sequence), "desktopId": IDS[kind],
                         "pid": int(pid), "entry": metadata[kind]})

    context.connect("launched", launched)
    require(found[kind].launch([], context), "Discovered installed desktop entry failed to launch")
    main_context = GLib.MainContext.default()
    while main_context.pending():
        main_context.iteration(False)
    require(len(receipts) == 1, "Expected one transient Gio launched receipt")
    receipt = receipts[0]
    app = installed_prefix(root) / args.bindir / "gxde-aios-desktop"
    # Forwarders can exit before /proc is sampled. Their successful installed exec
    # is still independently required in strace; do not invent an inode witness.
    deadline = time.monotonic() + 0.12
    observed = process_identity(receipt["pid"], app)
    while observed is None and time.monotonic() < deadline:
        time.sleep(0.01)
        observed = process_identity(receipt["pid"], app)
    receipt["transientProcIdentity"] = observed
    save(root / ("launch-" + sequence + ".json"), receipt)


def selection_owner():
    # xprop cannot query selection ownership. This read-only Xlib query observes
    # the real XEmbed manager registration; it never sends tray/menu events.
    xlib = ctypes.CDLL("libX11.so.6")
    xlib.XOpenDisplay.argtypes, xlib.XOpenDisplay.restype = [ctypes.c_char_p], ctypes.c_void_p
    xlib.XDefaultScreen.argtypes, xlib.XDefaultScreen.restype = [ctypes.c_void_p], ctypes.c_int
    xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    xlib.XInternAtom.restype = ctypes.c_ulong
    xlib.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    xlib.XGetSelectionOwner.restype = ctypes.c_ulong
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = xlib.XOpenDisplay(None)
    require(bool(display), "Cannot observe the attested private tray selection")
    try:
        name = "_NET_SYSTEM_TRAY_S" + str(xlib.XDefaultScreen(display))
        atom = xlib.XInternAtom(display, name.encode(), 0)
        return name, xlib.XGetSelectionOwner(display, atom)
    finally:
        xlib.XCloseDisplay(display)


def boot_tray(stack, args, root, *, before_application=True):
    with args.tray.open("rb") as binary:
        require(binary.read(4) == b"\x7fELF", "--tray must be the extracted real stalonetray executable")
    log = stack.enter_context((root / "stalonetray.output").open("wb"))
    process = sp.Popen([str(args.tray), "--config", "/dev/null", "--geometry", "1x1+0+0",
                        "--icon-size", "32", "--grow-gravity", "W", "--window-type", "dock"],
                       stdout=log, stderr=log, cwd=root)
    stack.callback(stop, process)
    os.environ["GXDE_ENTRYPOINT_TRAY_PID"] = str(process.pid)

    def registered():
        require(process.poll() is None, "Real stalonetray exited before registration")
        name, owner = selection_owner()
        return (name, owner) if owner else None

    name, owner = wait("real XEmbed manager registration", registered, timeout=6)
    require(os.path.samefile(Path("/proc") / str(process.pid) / "exe", args.tray),
            "Tray process is not the supplied stalonetray executable")
    require('"stalonetray"' in _run("xprop", "-id", owner, "WM_CLASS").lower(),
            "Tray selection owner is not a stalonetray window")
    wait("mapped real tray", lambda: "Map State: IsViewable" in _run("xwininfo", "-id", owner), timeout=4)
    wm_pid = re.search(r"=\s*(\d+)", _run("xprop", "-id", owner, "_NET_WM_PID"))
    require(wm_pid is None or int(wm_pid[1]) == process.pid, "Tray selection has a different owner PID")
    return {"pid": process.pid, "selection": name, "selectionOwnerXid": hex(owner),
            "wmPid": int(wm_pid[1]) if wm_pid else None,
            "exeInode": args.tray.stat().st_ino, "exeSha256": digest(args.tray.read_bytes()),
            "frontend": "stalonetray/XEmbed", "registeredBeforeApplication": before_application}


class Desktop:
    def __init__(self, args, root, app, result):
        self.args, self.root, self.app, self.result = args, root, app, result
        self.identity = None
        self.portal_port = None
        self.accessibility = _Accessibility()
        self.traces = []
        self.launches = result["launches"]
        self.source = root / "owned-portal-text.txt"
        self.source.write_bytes(OWNED_TEXT.encode("utf-8"))
        cache = (args.build / "CMakeCache.txt").read_text()
        libexec = re.search(r"^CMAKE_INSTALL_LIBEXECDIR:[^=]+=(.+)$", cache, re.M)
        runtime = installed_prefix(root) / relative_directory(libexec[1] if libexec else "libexec") / "gxde-aios/host"
        self.portal_helper = runtime / "scripts/start-portal.mjs"
        self.local_staging = self.portal_helper.is_file()
        self.writer_ports = set()
        if self.local_staging:
            manifest = json.loads((runtime / "gxde-host-runtime.json").read_bytes())
            self.node = (runtime / manifest["node"]).resolve(strict=True)
            self.writer = (runtime / "node_modules/gxde-plugin-portal/dist/standalone.js").resolve(strict=True)
            require(all(p.resolve().is_relative_to(runtime) for p in (self.node, self.writer, self.portal_helper)),
                    "Staging client, writer and Node must belong to the installation")

    @property
    def pid(self):
        require(self.identity is not None, "No installed primary process has been observed")
        return self.identity["pid"]

    def stable(self):
        require(process_identity(self.pid, self.app) == self.identity,
                "Installed primary PID or executable identity changed")

    def windows(self, kind):
        query = sp.run(["xdotool", "search", "--all", "--onlyvisible", "--name",
                        "^" + re.escape(TITLES[kind]) + "$"], stdout=sp.PIPE,
                       stderr=sp.DEVNULL, text=True, timeout=3)
        require(query.returncode in (0, 1), "Native window lookup failed")
        windows = query.stdout.split()
        require(len(windows) <= 1, "Duplicate native " + kind + " windows")
        return windows

    def window(self, kind):
        xid = wait("native " + kind + " window", lambda: next(iter(self.windows(kind)), None))
        owner = re.search(r"=\s*(\d+)", _run("xprop", "-id", xid, "_NET_WM_PID"))
        require(owner is not None, "Native window does not advertise _NET_WM_PID")
        return {"title": TITLES[kind], "xid": xid, "netWmPid": int(owner[1])}

    def launch(self, kind):
        require(kind in IDS, "Unknown installed desktop ID")
        before = installed_processes(self.app)
        if self.identity is None:
            require(not before, "Cold installed launch already has an application process")
        else:
            self.stable()
            require(before == {self.pid: self.identity}, "More than one installed primary exists")
        sequence = len(self.launches) + 1
        trace = self.root / ("launch-trace-" + str(sequence))
        self.traces.append(trace)
        env = dict(os.environ, GXDE_ENTRYPOINT_MODE="launch", GXDE_ENTRYPOINT_KIND=kind,
                   GXDE_ENTRYPOINT_SEQUENCE=str(sequence))
        with (self.root / "application.output").open("ab") as log:
            command = ["strace", "-D", "-ff", "-qq", "-xx", "-s", "256", "-e",
                       "trace=socket,connect,sendto,sendmsg,execve,execveat,exit_group", "-o", str(trace), "--",
                       sys.executable, "-B", str(Path(__file__).resolve()), *common_arguments(self.args)]
            child = sp.Popen(command, env=env, cwd=self.root, stdout=log, stderr=log)
            try:
                require(child.wait(timeout=8) == 0, "Gio installed-entry launcher failed")
            finally:
                stop(child)
        receipt_file = self.root / ("launch-" + str(sequence) + ".json")
        require(receipt_file.is_file(), "Missing transient installed-launch receipt")
        receipt = json.loads(receipt_file.read_bytes())
        receipt_file.unlink()
        require(receipt["desktopId"] == IDS[kind] and receipt["sequence"] == sequence,
                "Installed-launch receipt belongs to another entry or request")
        window = self.window(kind)
        if self.identity is None:
            require(window["netWmPid"] == receipt["pid"], "Cold window differs from Gio's launched PID")
            self.identity = wait("installed executable inode", lambda: process_identity(receipt["pid"], self.app))
        else:
            require(window["netWmPid"] == self.pid and receipt["pid"] != self.pid,
                    "Warm installed launch did not forward to the existing primary")
        wait("single surviving installed primary", lambda: installed_processes(self.app) == {self.pid: self.identity})
        self.stable()
        receipt.update(mode="cold" if not before else "warm", window=window,
                       survivingPrimary=dict(self.identity), singleSurvivingPrimary=True)
        self.launches.append(receipt)
        return receipt

    def focus(self, kind):
        self.stable()
        window = self.window(kind)
        require(window["netWmPid"] == self.pid, "Surface belongs to a different primary")
        # Keep the scratch editor below Todo and away from the always-on-top Portal.
        geometry = {"chat": (12, 45, 765, 900), "portal": (805, 60, 765, 775),
                    "todo": (65, 65, 410, 570)}[kind]
        x, y, width, height = geometry
        _run("xdotool", "windowsize", "--sync", window["xid"], width, height,
             "windowmove", "--sync", window["xid"], x, y,
             "windowactivate", "--sync", window["xid"])
        return window

    def nodes(self):
        self.stable()
        return [node for node in self.accessibility.nodes(self.pid) if node.visible]

    def find(self, name, action=False):
        def located():
            matches = [node for node in self.nodes() if node.name == name
                       and (not action or (node.enabled and "Action" in node.interfaces))]
            require(not action or len(matches) <= 1, "Ambiguous visible action: " + name)
            return matches[0] if matches else None
        return wait("visible control " + name, located)

    def click(self, name, action=True):
        node = self.find(name, action)
        x, y, width, height = node.rect
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)

    def labels(self, *labels):
        def present():
            seen = {value for node in self.nodes() for value in (node.name, node.text)}
            return all(label in seen for label in labels)
        wait("visible offline explanation", present)
        return list(labels)

    def desk(self):
        files = list(Path(os.environ["XDG_DATA_HOME"]).rglob("desk.json"))
        require(len(files) <= 1, "Ambiguous private desk store")
        if not files:
            return {}
        require(files[0].resolve().is_relative_to(self.root), "Desk store escaped the private profile")
        return json.loads(files[0].read_bytes())

    def staged(self):
        require(not self.desk().get("items"), "Qt wrote a second Portal business list")
        if self.local_staging:
            home = Path(os.environ["DSH_HOME"]) / "gxde"
            identity = home / "host-id"
            if not identity.is_file():
                return None
            owner = home / "portal/hosts" / digest(identity.read_text().strip().encode())
            index = owner / "index.json"
            rendezvous = owner / "local-writer.json"
            if rendezvous.exists():
                self.writer_ports.add(json.loads(rendezvous.read_bytes())["port"])
        else:
            index = self.root / "portal-service" / "store" / "hosts" / digest(b"qt-portal-regression") / "index.json"
        if not index.exists():
            return None
        buckets = json.loads(index.read_bytes())["buckets"]
        matches = [entry for bucket in buckets for entry in bucket["items"]
                   if entry.get("kind") == "text" and entry.get("text", "").encode("utf-8") == self.source.read_bytes()]
        require(len(matches) <= 1, "Owned Portal text was duplicated")
        return matches[0] if matches else None

    def copy_editor(self, name):
        # AT-SPI may expose Qt paragraph boundaries differently from text/plain.
        # Read what an actual user can copy; discard the previous selection first.
        sp.run([self.args.clipboard, "--clear-clipboard"], check=True, timeout=4)
        require(not sp.check_output([self.args.clipboard, "--read-clipboard"], timeout=4),
                "Previous private selection was not cleared")
        self.click(name, action=False)
        _run("xdotool", "key", "--clearmodifiers", "ctrl+a", "ctrl+c")
        value = sp.check_output([self.args.clipboard, "--read-clipboard"], timeout=4)
        _run("xdotool", "key", "Right")
        if value != self.source.read_bytes():
            editor = self.find(name)
            geometry = {kind: [_run("xdotool", "getwindowgeometry", "--shell", xid) for xid in self.windows(kind)]
                        for kind in TITLES}
            raise AssertionError(f"{name}: copied {value!r}, accessible={editor.text!r} at {editor.rect}, "
                                 f"focused={_run('xdotool','getwindowfocus','getwindowname')}, "
                                 f"pointer={_run('xdotool','getmouselocation','--shell')}, windows={geometry}")

    def stage_text(self, *, offline=False):
        self.focus("portal")
        if offline:
            wait("visible service refusal", lambda: any(PORTAL_OFFLINE in (n.name or n.text) for n in self.nodes()))
            add = self.find("添加文本")
            require(not add.enabled and self.staged() is None, "Unavailable Portal offered a write")
            return {"readOnly": True, "noLocalItem": True}
        self.click("添加文本")
        self.click("待暂存文本", action=False)
        # The US XKB map cannot type arbitrary Unicode. Serve the fixture from
        # a separate selection owner and paste normally on this private X server.
        with sp.Popen([self.args.clipboard, "--offer-text", self.source], stdout=sp.PIPE) as owner:
            try:
                require(line(owner.stdout.fileno(), 4) == "ready", "Private clipboard owner did not start")
                _run("xdotool", "key", "--clearmodifiers", "ctrl+v")
                self.find("保存", action=True)  # Paste arrived and enabled the form.
            finally:
                stop(owner)
        self.copy_editor("待暂存文本")
        self.click("保存")
        wait("Portal text dialog closed", lambda: not any(node.name == "待暂存文本" for node in self.nodes()))
        entry = wait("persisted exact Portal text", self.staged)
        self.find("选择 " + entry["name"], action=True)
        return {"authority": "private Portal service", "itemId": entry["id"], "utf8Sha256": digest(self.source.read_bytes()),
                "utf8Bytes": len(self.source.read_bytes()), "persistedExactText": True}

    def scratch(self, *, after_transfer=False):
        if after_transfer:
            self.focus("chat")
            self.copy_editor("消息草稿")
        # Qt exposes QTextDocument paragraph separators over AT-SPI. Verify later
        # retention without moving focus or selecting text in another open window.
        displayed = self.find("消息草稿").text.replace("\u2029", "\n").encode("utf-8")
        require(displayed == self.source.read_bytes(), "Visible scratch differs from the owned original")
        # The Portal-only host has no chat session or model. Transfer must stay a draft.
        require(not any(node.name.startswith("当前会话：") for node in self.nodes()),
                "Scratch unexpectedly selected a remote session")
        require(self.source.read_bytes() == OWNED_TEXT.encode("utf-8") and self.staged() is not None,
                "Draft transfer changed the original owned source or staged text")
        return {"exactScratchUtf8": True, "copiedAfterTransfer": after_transfer, "utf8Sha256": digest(displayed),
                "sourceRetained": True, "stagedTextRetained": True,
                "remoteSessionSelected": False}

    def transfer(self):
        self.focus("portal")
        entry = wait("retained local Portal item", self.staged)
        selection = self.find("选择 " + entry["name"], action=True)
        if not selection.states & _CHECKED:
            self.click("选择 " + entry["name"])
        self.click("送入聊天")  # The selection footer, not a content-factory action.
        return self.scratch(after_transfer=True)

    def offline_todo(self, type_draft=False):
        self.focus("todo")
        self.find("连接待办主机", action=True)
        if type_draft:
            _run('xdotool', 'key', '--clearmodifiers', 'ctrl+n')
            self.click("新的待办内容", action=False)
            _run("xdotool", "type", "--clearmodifiers", "--delay", 1, "--", OFFLINE_DRAFT)
            _run("xdotool", "key", "--clearmodifiers", "Return")
        require(self.find("新的待办内容").text == OFFLINE_DRAFT and not self.find("添加").enabled,
                "Disconnected installed Todo cleared its input or enabled a write")
        require(not self.desk().get("todos") and not any(n.name.startswith("共享待办：") for n in self.nodes()),
                "Disconnected Todo wrote or displayed a business row")
        return {"draftSha256": digest(OFFLINE_DRAFT.encode()), "submitEnabled": False}

    def capture(self, stage, all_three=False):
        self.stable()
        windows = {kind: self.window(kind) for kind in TITLES if self.windows(kind)}
        require(all(window["netWmPid"] == self.pid for window in windows.values()),
                "Observed surfaces have different process owners")
        require(not all_three or set(windows) == set(TITLES), "Tray handoff requires all three native windows")
        value = {"stage": stage, "primary": dict(self.identity), "windows": windows}
        self.result["stages"].append(value)
        return value

    def audit(self):
        shipping, unix, ip, portal_helpers = 0, 0, 0, 0
        other = {}
        allowed_helpers = {str(Path(sys.executable).resolve())}
        launched = {row["pid"] for row in self.launches}
        gio_trampolines = set()
        for prefix in self.traces:
            for path in prefix.parent.glob(prefix.name + ".*"):
                pid, entered_app = int(path.suffix[1:]), False
                for line in path.read_text(encoding="utf-8").splitlines():
                    if any(call in line for call in ("connect(", "sendto(", "sendmsg(")):
                        # AF_INET inside an RTM_GETADDR netlink payload isn't an IP destination.
                        if re.search(r"sa_family=AF_INET6?\b", line):
                            ip += 1
                            decoded = re.sub(r"(?:\\x[0-9a-f]{2})+", lambda m: bytes.fromhex(m[0].replace("\\x", "")).decode("latin1"), line)
                            ports = self.writer_ports | ({self.portal_port} if self.portal_port else set())
                            require(any(f"htons({port})" in decoded for port in ports) and any(address in decoded for address in
                                    ('"127.0.0.1"', '"::ffff:127.0.0.1"')), "Non-staging IP destination")
                        unix += "connect(" in line and "AF_UNIX" in line
                    if line.startswith(("execve(", "execveat(")):
                        match = re.search(r'"((?:\\x[0-9a-f]{2})+)"', line)
                        require(match is not None, "Unrecognized private execution observation")
                        executable = bytes.fromhex(match[1].replace("\\x", "")).decode("utf-8")
                        if executable == str(self.app):
                            entered_app = re.search(r"= 0$", line) is not None
                            require(pid in launched and entered_app, "Installed exec is not a successful Gio launch")
                            shipping += 1
                        elif (Path(executable).name == "gio-launch-desktop" and Path(executable).resolve().is_relative_to("/usr")
                              and pid in launched and not entered_app and pid not in gio_trampolines and line.endswith("= 0")):
                            # GLib execs this trampoline in the PID it hands to AppLaunchContext.
                            gio_trampolines.add(pid)
                        elif self.local_staging and executable == str(self.node) and line.endswith("= 0"):
                            arguments = [bytes.fromhex(s.replace("\\x", "")).decode("utf-8") for s in
                                         re.findall(r'"((?:\\x[0-9a-f]{2})+)"', line)]
                            require(arguments[1:] in ([str(self.node), str(self.portal_helper)], [str(self.node), str(self.writer)]),
                                    "Bundled Node executed a non-staging entry or received extra arguments")
                            portal_helpers += 1
                        elif str(Path(executable).resolve()) not in allowed_helpers:
                            key = str(Path(executable).resolve())
                            other[key] = other.get(key, 0) + 1
        require(shipping == len(self.launches) and unix > 0,
                "Missing successful installed executable or Unix IPC syscall evidence")
        if self.portal_port is None and not self.writer_ports:
            require(ip == 0, f"Offline installed entry attempted {ip} IP connects/datagrams")
        require(not other, f"Additional exec attempts on the installed launch path: {other}")
        return {"successfulInstalledExecs": shipping, "unixConnects": unix,
                "gioLauncherPids": sorted(gio_trampolines), "portalHelperExecs": portal_helpers,
                "installedPortalHelper": self.local_staging,
                "ipConnectOrDatagramAttempts": ip, "unexpectedExecAttempts": sum(other.values()),
                "scope": "Gio launcher and descendants; raw traces remain disposable",
                "testOwnedPortalService": self.portal_port is not None}

    def shutdown(self):
        if self.identity is None:
            return
        self.stable()
        old = dict(self.identity)
        os.kill(self.pid, signal.SIGTERM)
        wait("controlled primary teardown", lambda: not installed_processes(self.app), timeout=5)
        self.accessibility.roots.pop(self.pid, None)
        self.identity = None
        return {"previousPrimary": old, "installedProcessesRemaining": 0,
                "method": "supervisor SIGTERM; not a graceful-quit assertion"}

    def close(self):
        try:
            if self.identity is not None and process_identity(self.pid, self.app) == self.identity:
                self.shutdown()
        finally:
            self.accessibility.close()


def start_portal(args, root, ui, stack):
    # The packaged app still starts through Gio. Only the private launcher can read this capability.
    home = root / "portal-service"
    home.mkdir(mode=0o700)
    node = args.portal_runtime / "node_modules/node/bin/node"
    script = args.portal_runtime / "packages/portal/test/qt-staging-client-host.mjs"
    proc = sp.Popen([node, script], cwd=home, env=dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                    DSH_HOME=str(home / "dsh"), DSH_AGENTS_HOME=str(home / "agents")),
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=stack.enter_context((home / "diagnostics").open("wb")))
    def close():
        proc.stdin.close()
        try:
            proc.wait(timeout=8)
        finally:
            stop(proc)
            proc.stdout.close()
    stack.callback(close)
    ready = line(proc.stdout.fileno(), 12)
    require(ready.startswith("PORTAL_TEST_READY "), "Private Portal did not start")
    launch = json.loads(ready.split(" ", 1)[1])["url"]
    provide_launch_url(root, ui, stack, launch)


def provide_launch_url(root, ui, stack, launch):
    origin = urlsplit(launch)
    require(origin.scheme == "http" and origin.hostname == "127.0.0.1" and origin.port, "Unexpected private host origin")
    ui.portal_port = origin.port
    cap = root / "private-host-launch"
    cap.write_text(launch); cap.chmod(0o600)
    stack.callback(cap.unlink)


def chat_menu_round_trip(args, root, ui, stack, recovery=None):
    """Both launches must go through Gio; the independent receiver sees no implicit turn."""
    receiver = root / "chat-receiver"
    node = args.portal_runtime / "node_modules/node/bin/node"
    supervisor = args.portal_runtime / "test/portal-host-cli.mjs"
    host = sp.Popen([node, supervisor, receiver], cwd=root, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=stack.enter_context((root / "chat-host.log").open("wb")))
    stack.callback(stop, host)
    require(line(host.stdout.fileno(), 24) == "PORTAL_HOST_READY", "Chat receiver did not start")
    ready = json.loads((receiver / "ready.json").read_bytes())
    provide_launch_url(root, ui, stack, ready["launchUrl"])

    def no_submission():
        wire = records(receiver / "wire.jsonl")
        events = records(receiver / "native-events.jsonl")
        require(all((receiver / f).is_file() for f in ("wire.jsonl", "native-events.jsonl", "receive.jsonl")),
                "Missing native chat receiver evidence")
        counts = {"promptOrUpload": sum(r["phase"] == "request" for r in wire),
                  "committed": sum(r.get("type") == "user/message" and (r.get("source") or {}).get("kind") == "user" for r in events),
                  "modelPrepared": sum(r["kind"] == "model-prepared" for r in events),
                  "modelReceived": len(records(receiver / "receive.jsonl"))}
        require(not any(counts.values()), "Menu activation or editing submitted the draft")
        return counts

    cold = ui.launch("chat")
    require(not ui.windows("portal") and not ui.windows("todo"), "Chat menu entry opened a different window")
    title = ready["titles"]["target"]
    ui.find("DSH 已连接", action=True)
    ui.click("打开会话：" + title)
    ui.find("当前会话：" + title)
    draft = "Menu draft: keep  two spaces"
    def read_draft():
        return ui.find("消息草稿").text
    ui.click("消息草稿", action=False)
    _run("xdotool", "type", "--clearmodifiers", "--", draft)
    wait("typed chat draft", lambda: read_draft() == draft)
    ui.find("发送", action=True)
    before = no_submission()
    xid = cold["window"]["xid"]
    if recovery:
        recovery.before_close(ui)
    _run("xdotool", "windowactivate", "--sync", xid)
    require(int(_run("xdotool", "getactivewindow")) == int(xid), "Chat is not the active close target")
    _run("xdotool", "key", "--clearmodifiers", "alt+F4")
    wait("WM close hides the chat surface", lambda: not ui.windows("chat"))
    ui.stable()
    require("Map State: IsUnMapped" in _run("xwininfo", "-id", xid), "Chat window was destroyed rather than hidden")
    hidden = no_submission()
    if recovery:
        recovery.while_hidden(ui, xid)
    warm = ui.launch("chat")
    require(warm["window"] == cold["window"] and warm["survivingPrimary"] == cold["survivingPrimary"],
            "Warm menu activation replaced the window or process")
    wait("reopened chat is active", lambda: int(_run("xdotool", "getactivewindow")) == int(xid))
    ui.find("当前会话：" + title)
    require(read_draft() == draft, "Warm menu activation changed the draft")
    after = no_submission()
    ui.click("消息草稿", action=False)
    _run("xdotool", "key", "--clearmodifiers", "ctrl+End")
    _run("xdotool", "type", "--clearmodifiers", "--", " / edited")
    wait("restored chat is editable", lambda: read_draft() == draft + " / edited")
    ui.find("发送", action=True)
    if recovery:
        recovery.close_without_manager(ui, xid)
    ui.shutdown()
    host.stdin.close()
    require(host.wait(timeout=12) == 0, "Synthetic chat host did not exit normally")
    return {"sessionId": ready["targetSessionId"], "draftSha256": digest(draft.encode()),
            "editedSha256": digest((draft + " / edited").encode()), "hiddenXid": xid,
            "counts": {"typed": before, "hidden": hidden, "restored": after, "final": no_submission()},
            "sideEffects": ui.audit()}


def profile_files(root):
    result = {}
    for directory in ("config", "data", "state", "dsh", "agents"):
        for path in (root / directory).rglob("*"):
            if path.is_file():
                require(path.resolve().is_relative_to(root), "Private profile file escaped its root")
                result[str(path.relative_to(root))] = digest(path.read_bytes())
    return result


def worker(args, root):
    require({row["ifname"] for row in json.loads(sp.check_output(["ip", "-j", "link", "show"]))} == {"lo"},
            "Private network contains a non-loopback interface")
    require("DISPLAY" not in os.environ, "Refusing an inherited display")
    features = ("D-TRAY-RECOVERY",) if args.tray_recovery else ("D-CHAT-MENU",) if args.chat_menu_only else ("F026", "F027", "F028")
    result = {"scenario": args.scenario,
              "status": "failed", "launches": [], "stages": [],
              "features": {key: {"status": "not-run", "observations": []} for key in features},
              "isolation": "disposable PREFIX+DESTDIR, HOME/XDG, user/network/PID/mount namespaces, private Xvfb/Openbox and D-Bus/AT-SPI",
              "limitations": ["W1 acceptance ledger is unchanged; these are separate run results.",
                              "Private Linux/X11 and real stalonetray/XEmbed only; no GXDE shell, Wayland, SNI, or host menu claim.",
                              "Offline refusal is separate from acknowledged local Portal staging; no external network, model or F029 claim.",
                              "The second cold start uses the same test profile, including observed installed-startup/local writes.",
                              "Controlled process teardown is not evidence of the global tray quit action."]}
    active = features[0]
    try:
        result["features"][active]["status"] = "running"
        locale_root = root / "locale"
        locale_root.mkdir(mode=0o700)
        sp.run(["localedef", "--no-archive", "-i", "zh_CN", "-f", "UTF-8", str(locale_root / "zh_CN.UTF-8")],
               check=True, timeout=15)
        app = install(args, root)
        _, result["installedEntries"] = discover(args, root)
        result["installation"] = {"component": "Desktop", "disposablePrefix": True, "destdirGuard": True,
                                  "builtDuringTest": False, "executableSha256": digest(app.read_bytes())}
        with ExitStack() as stack:
            if args.chat_menu_only or args.tray_recovery:
                # The isolated XDG config search path has no system Openbox shortcuts.
                # Openbox also uses XDG to find its system theme. Keep host applications out of Gio's search path.
                (Path(os.environ["XDG_DATA_HOME"]) / "themes").symlink_to("/usr/share/themes", target_is_directory=True)
                wm_config = Path(os.environ["XDG_CONFIG_HOME"]) / "openbox"
                wm_config.mkdir()
                (wm_config / "rc.xml").write_text(
                    '<openbox_config xmlns="http://openbox.org/3.4/rc">'
                    '<keyboard><keybind key="A-F4"><action name="Close"/></keybind></keyboard>'
                    '</openbox_config>\n', encoding="utf-8")
            boot_display(stack, root)
            _private_environment(root)
            recovery = None
            if args.tray_recovery:
                from tray_recovery import TrayRecovery
                recovery = TrayRecovery(args, root, stack, result["stages"], boot_tray, selection_owner)
            else:
                result["trayFrontend"] = boot_tray(stack, args, root)
            ui = Desktop(args, root, app, result)
            stack.callback(ui.close)
            if args.chat_menu_only or recovery:
                result["limitations"] = ["Private X11/XEmbed and XDG/Gio; not a physical desktop menu, Wayland, or cross-process draft recovery."]
                result["features"][active]["observations"].append(chat_menu_round_trip(args, root, ui, stack, recovery))
                result["features"][active]["status"] = result["status"] = "passed"
                return
            require(not profile_files(root), "Cold Portal profile is not fresh")
            ui.launch("portal")
            require(not ui.windows("chat") and not ui.windows("todo"), "Cold Portal opened another surface")
            result["offlinePortal"] = ui.stage_text(offline=not ui.local_staging)
            result["offlinePortal"]["audit"] = ui.audit()
            ui.shutdown()
            if not ui.local_staging:
                start_portal(args, root, ui, stack)
            ui.launch("portal")
            if ui.local_staging:
                staged = result["offlinePortal"]
                ui.find("选择 " + ui.staged()["name"], action=True)
                require(ui.staged()["id"] == staged["itemId"], "Cold reopen lost the offline entry")
            else:
                staged = ui.stage_text()
            scratch = ui.transfer()
            ui.launch("portal")
            ui.scratch()
            portal = result["features"]["F026"]
            portal["observations"].append({"stage": "cold-portal-and-warm-id", "serviceStaging": staged,
                                           "localScratch": scratch, "processes": ui.capture("portal-entry"),
                                           "sideEffects": ui.audit()})
            portal["status"] = "passed"
            result["writesBeforeSecondColdStart"] = profile_files(root)
            require(not ui.desk().get("todos"), "Todo already contains data before its cold installed launch")
            result["coldTransition"] = ui.shutdown()

            active = "F027"
            todo = result["features"][active]
            todo["status"] = "running"
            ui.launch("todo")
            require(ui.pid != result["coldTransition"]["previousPrimary"]["pid"], "Cold Todo reused the old PID")
            require(not ui.windows("chat") and not ui.windows("portal"), "Cold Todo opened another surface")
            cold = ui.offline_todo(type_draft=True)
            ui.launch("todo")
            require(ui.offline_todo() == cold, "Warm entry changed an unsaved offline draft")
            todo["observations"].append({"stage": "cold-todo-and-warm-id", "offline": cold,
                                         "processes": ui.capture("todo-entry"), "sideEffects": ui.audit()})
            todo["status"] = "passed"

            active = "F026"
            ui.launch("portal")
            require(ui.staged()["id"] == staged["itemId"], "Cold restart replaced the staged original")
            restored_scratch = ui.transfer()
            ui.launch("portal")
            ui.launch("todo")
            portal["observations"].append({"stage": "portal-warm-from-todo-primary", "localScratch": restored_scratch})
            todo["observations"].append({"stage": "todo-warm-after-portal", "samePrimary": dict(ui.identity)})

            active = "F028"
            tray = result["features"][active]
            tray["status"] = "running"
            ui.scratch()
            tray["before"] = ui.capture("real-tray-handoff", all_three=True)
            tray["ownedControls"] = {"portalItemId": staged["itemId"], "offlineTodo": cold,
                                     "scratchSha256": digest(ui.source.read_bytes())}
            from entrypoint_tray import exercise_tray
            evidence_dir = args.artifacts / "tray"
            evidence_dir.mkdir(mode=0o700)
            tray_observation = exercise_tray(ui.pid, ui.launch, evidence_dir, args.tray)
            require(isinstance(tray_observation, dict), "Tray helper did not return structured observations")
            # Serialize before marking anything passed; preserve the helper's own
            # original status and artifact names rather than rewriting them.
            json.dumps(tray_observation)
            tray["observations"].append(tray_observation)
            require(tray_observation.get("complete") is True, "Real tray helper did not finish all actions")
            ui.stable()
            ui.scratch()
            require(ui.staged()["id"] == staged["itemId"], "Todo tray discarded the Portal original")
            require(not ui.desk().get("todos"), "Offline tray actions wrote a local Todo list")
            tray["after"] = ui.capture("real-tray-return")
            tray["sideEffects"] = ui.audit()
            tray["status"] = "passed"
            result["finalTeardown"] = ui.shutdown()
            result["sideEffects"] = ui.audit()
            result["status"] = "passed"
    except Exception as error:
        result["features"][active]["status"] = "failed"
        stack = traceback.extract_tb(error.__traceback__)
        result["failure"] = {"feature": active, "type": type(error).__name__,
                             "where": [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in stack],
                             "check": str(error).replace(str(root), "<private>")}
        app_log = root / "application.output"
        if app_log.is_file():
            (args.artifacts / "failure-application.log").write_text(
                app_log.read_text(errors="replace")[-6000:].replace(str(root), "<private>"), encoding="utf-8")
        raise RuntimeError("Installed entrypoint witness failed; inspect sanitized result.json") from None
    finally:
        save(args.artifacts / "result.json", result)
        for feature, observation in result["features"].items():
            save(args.artifacts / (feature + ".json"), observation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--bindir", required=True, type=relative_directory)
    parser.add_argument("--datadir", required=True, type=relative_directory)
    parser.add_argument("--tray", required=True, type=Path)
    parser.add_argument("--clipboard", type=Path, help="Clipboard helper for the Portal/Todo tray scenario")
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--chat-menu-only", action="store_true", help="Test only chat activation and discovery of all three menu entries")
    scenario.add_argument("--tray-recovery", choices=("late", "restart"), help="Exercise changing XEmbed ownership with the installed chat entry")
    parser.add_argument("--portal-runtime", type=Path, default=os.environ.get("GXDE_PORTAL_TEST_RUNTIME")
                        or Path(__file__).resolve().parents[2] / "gxde-aios-plugins")
    parser.add_argument("--artifacts", required=True, type=Path)
    args = parser.parse_args()
    args.scenario = ("installed-tray-" + args.tray_recovery + "-x11" if args.tray_recovery else
                     "installed-chat-menu-x11" if args.chat_menu_only else "installed-entrypoints-x11")
    os.umask(0o077)
    args.build = args.build.resolve(strict=True)
    if args.clipboard:
        args.clipboard = args.clipboard.resolve(strict=True)
    elif not (args.chat_menu_only or args.tray_recovery):
        parser.error("--clipboard is required for the Portal/Todo scenario")
    args.portal_runtime = args.portal_runtime.resolve(strict=True)
    require(args.tray.is_absolute(), "--tray must be an absolute path to real stalonetray")
    args.tray = args.tray.resolve(strict=True)
    mode = os.environ.get("GXDE_ENTRYPOINT_MODE")
    if mode:
        root = Path(os.environ["GXDE_ENTRYPOINT_ROOT"]).resolve(strict=True)
        attest_namespace(root)
        if mode == "net":
            sp.run(["ip", "link", "set", "lo", "up"], check=True, timeout=3)
            os.environ["GXDE_ENTRYPOINT_MODE"] = "ui"
            os.execvp("dbus-run-session", ["dbus-run-session", "--", sys.executable, "-B", *sys.argv])
        require(mode in ("ui", "launch"), "Unknown private worker mode")
        (worker if mode == "ui" else launch_worker)(args, root)
        return

    for name in ("cmake", "unshare", "ip", "dbus-run-session", "dbus-daemon", "strace", "Xvfb",
                 "openbox", "xdotool", "xprop", "xwininfo", "xdpyinfo", "tesseract", "localedef"):
        require(shutil.which(name, path="/usr/bin:/bin"), "Missing private GUI prerequisite: " + name)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=args.artifacts.resolve()))
    with tempfile.TemporaryDirectory(prefix="ep-") as temporary:
        root = Path(temporary)
        guest = Path("/mnt/profile")
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "1",
               "M9_LANE": "/mnt", "M9_TEST_HOME": str(guest / "home"),
               "HOME": str(guest / "home"), "USERPROFILE": str(guest / "home"),
               "USER": "entrypoint-test", "LOGNAME": "entrypoint-test",
               "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_QUICK_CONTROLS_STYLE": "Fusion",
               "QT_SCALE_FACTOR": "1", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1",
               "GTK_USE_PORTAL": "0", "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
               "PYTHONDONTWRITEBYTECODE": "1", "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(guest / "no-system-bus"),
               "GXDE_ENTRYPOINT_MODE": "net", "GXDE_ENTRYPOINT_ROOT": str(guest),
               "GXDE_ENTRYPOINT_OUTER_NET": os.readlink("/proc/self/ns/net"),
               "GXDE_ENTRYPOINT_OUTER_PID": os.readlink("/proc/self/ns/pid")}
        for key, directory in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                               ("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state"),
                               ("XDG_RUNTIME_DIR", "runtime"), ("XDG_CONFIG_DIRS", "config-dirs"),
                               ("XDG_DATA_DIRS", "data-dirs"), ("TMPDIR", "tmp"),
                               ("DSH_HOME", "dsh"), ("DSH_AGENTS_HOME", "agents")):
            (root / directory).mkdir(mode=0o700)
            env[key] = str(guest / directory)
        command = ["unshare", "--user", "--map-root-user", "--mount", "--propagation", "private", "--net", "--pid", "--fork",
                   "--mount-proc", "--kill-child=KILL", "/bin/sh", "-ec",
                   'mount -t tmpfs -o mode=0700,nodev,nosuid tmpfs /mnt; mkdir -m 700 /mnt/profile; '
                   'mount --bind "$1" /mnt/profile; cd /mnt/profile; shift; exec "$@"',
                   "private-entrypoint", str(root), sys.executable, "-B", str(Path(__file__).resolve()),
                   *common_arguments(args)]
        with (root / "launcher.output").open("wb") as log:
            process = sp.Popen(command, env=env, cwd=root, stdout=log, stderr=log, start_new_session=True)
            timed_out = False
            try:
                succeeded = process.wait(timeout=135) == 0
            except sp.TimeoutExpired:
                succeeded, timed_out = False, True
            finally:
                # Killing namespace PID 1 also kills detached Gio children/tracers.
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                else:
                    time.sleep(0.15)
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait(timeout=3)
        summary = args.artifacts / "result.json"
        if not summary.exists():
            keys = ("D-TRAY-RECOVERY",) if args.tray_recovery else ("D-CHAT-MENU",) if args.chat_menu_only else ("F026", "F027", "F028")
            features = {feature: {"status": "not-run", "observations": []} for feature in keys}
            save(summary, {"scenario": args.scenario,
                           "status": "failed", "features": features,
                           "failure": {"type": "Timeout" if timed_out else "IsolatedWorkerExit",
                                       "exitCode": process.returncode}})
            for feature, observation in features.items():
                save(args.artifacts / (feature + ".json"), observation)
        require(succeeded, "Installed entrypoint witness failed; inspect " + str(summary))
    print("PASS: installed XDG entrypoint witness; evidence:", args.artifacts)


if __name__ == "__main__":
    main()
