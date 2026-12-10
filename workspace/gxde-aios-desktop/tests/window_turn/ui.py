"""Physical input and read-only native/AT-SPI witnesses for the F014 journey."""
from __future__ import annotations

import csv
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from PIL import Image, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility


class Failure(AssertionError):
    """Only fixed, credential-free diagnostics are allowed in evidence."""


def require(condition, message):
    if not condition:
        raise Failure(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def wait_for(description, predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, "Not observed: " + description)
        time.sleep(0.08)


def process(pid):
    directory = Path("/proc") / str(pid)
    try:
        fields = (directory / "stat").read_text().rsplit(") ", 1)[1].split()
        result = {"pid": int(pid), "parentPid": int(fields[1]), "startTicks": int(fields[19]),
                  "state": fields[0], "exe": os.readlink(directory / "exe"),
                  "namespaces": {name: os.readlink(directory / "ns" / name)
                                 for name in ("net", "mnt", "pid")}}
        after = (directory / "stat").read_text().rsplit(") ", 1)[1].split()
        require(fields[19] == after[19], "Process identity changed during observation")
        return result
    except (FileNotFoundError, ProcessLookupError):
        return None


def same_process(before, after):
    return bool(before and after and all(before[key] == after[key]
                                        for key in ("pid", "startTicks", "exe", "namespaces")))


def process_arguments(pid):
    # Never read environ: the launch link is intentionally ephemeral and private.
    return [os.fsdecode(value) for value in (Path("/proc") / str(pid) / "cmdline")
            .read_bytes().rstrip(b"\0").split(b"\0")]


class Commands:
    def __init__(self, report):
        self.records = report.setdefault("commands", [])

    def run(self, *args, allowed=(0,), data=None, timeout=6):
        record = {"startNs": time.monotonic_ns(), "argv": list(map(str, args))}
        self.records.append(record)
        try:
            result = subprocess.run(list(map(str, args)), input=data, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=timeout)
        except subprocess.TimeoutExpired:
            record.update(endNs=time.monotonic_ns(), timedOut=True)
            raise Failure("Private observation/input command timed out") from None
        record.update(endNs=time.monotonic_ns(), exitCode=result.returncode,
                      stdoutBytes=len(result.stdout), stdoutSha256=digest(result.stdout),
                      stderrBytes=len(result.stderr), stderrSha256=digest(result.stderr))
        require(result.returncode in allowed, "Private observation/input command failed")
        return result

    def text(self, *args, **kwargs):
        return self.run(*args, **kwargs).stdout.decode("utf-8", "replace").strip()


def attest_environment(commands, state, output):
    current = process(os.getpid())
    require(current is not None, "Cannot attest the private driver process")
    for name in ("net", "mnt", "pid"):
        outer = os.environ.get("F014_OUTER_" + name.upper())
        require(outer and current["namespaces"][name] != outer,
                "F014 requires fresh network, mount and PID namespaces")
    require({name for _, name in socket.if_nameindex()} == {"lo"},
            "Private network must be loopback-only")
    require(os.environ.get("M9_LANE") == "/mnt", "Unexpected private lane root")
    for key in ("HOME", "M9_TEST_HOME", "DSH_HOME", "DSH_AGENTS_HOME", "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        path = Path(os.environ[key]).resolve()
        require(path.is_relative_to("/mnt/profile"), "Profile path is outside the private lane")
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(Path(os.environ["HOME"]) == Path(os.environ["M9_TEST_HOME"]),
            "Desktop and driver must share the assigned private HOME")
    require(Path(os.environ["TMPDIR"]).resolve() == Path("/mnt/tmp"), "Unexpected private TMPDIR")
    require(state.resolve().is_relative_to("/mnt/profile") and
            output.resolve().is_relative_to("/mnt/evidence"), "Evidence/state escaped the lane")
    display = re.fullmatch(r":([0-9]+)(?:\.0)?", os.environ.get("DISPLAY", ""))
    require(display is not None, "A local private Xvfb display is required")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(b"\0/tmp/.X11-unix/X" + display[1].encode())
        pid, uid, _ = struct.unpack("3i", connection.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    xvfb = process(pid)
    require(xvfb and Path(xvfb["exe"]).name == "Xvfb" and uid == os.getuid(),
            "The display socket is not owned by this private Xvfb")
    require(xvfb["namespaces"] == current["namespaces"], "Xvfb escaped the private namespaces")
    argv = process_arguments(pid)
    require("-auth" in argv, "Private Xvfb needs its own authentication file")
    auth = Path(os.environ["XAUTHORITY"]).resolve(strict=True)
    require(auth == Path(argv[argv.index("-auth") + 1]).resolve(strict=True),
            "Xauthority does not belong to the observed Xvfb")
    require(auth.stat().st_uid == os.getuid() and not auth.stat().st_mode & 0o077,
            "Xauthority must be owned and private")
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    require(address.startswith("unix:") and "/run/user/" not in address,
            "Refusing a personal or non-Unix session bus")
    import dbus
    bus = dbus.SessionBus()
    # fromfd duplicates the descriptor; closing this probe must not close D-Bus.
    with socket.fromfd(bus.get_unix_fd(), socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        daemon, uid, _ = struct.unpack("3i", connection.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    session_bus = process(daemon)
    require(uid == os.getuid() and session_bus and Path(session_bus["exe"]).name == "dbus-daemon"
            and session_bus["namespaces"] == current["namespaces"],
            "Session bus is not the private launcher bus")
    screen = [int(part) for part in commands.text("xdotool", "getdisplaygeometry").split()]
    require(len(screen) == 2 and screen[0] >= 1180 and screen[1] >= 800,
            "Private Xvfb is too small for the shipping workspace")
    return {"driver": current, "xvfb": xvfb, "sessionBus": session_bus, "screen": screen,
            "display": os.environ["DISPLAY"], "loopbackOnly": True,
            "xvfbExitCode": None, "sessionBusExitCode": None,
            "launcherOwnedServices": "still running; launcher records their eventual exit codes"}


class Native:
    def __init__(self, commands):
        self.commands = commands
        self.xlib = ctypes.CDLL("libX11.so.6")
        signatures = {
            "XOpenDisplay": (ctypes.c_void_p, [ctypes.c_char_p]),
            "XDefaultScreen": (ctypes.c_int, [ctypes.c_void_p]),
            "XInternAtom": (ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]),
            "XGetSelectionOwner": (ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_ulong]),
            "XCloseDisplay": (ctypes.c_int, [ctypes.c_void_p]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.xlib, name)
            function.restype, function.argtypes = result, args

    def resource_pid(self, xid):
        # The EWMH supporting window need not advertise _NET_WM_PID. XRes
        # identifies the client that actually allocated the resource.
        class Spec(ctypes.Structure):
            _fields_ = [("client", ctypes.c_ulong), ("mask", ctypes.c_uint)]

        class Value(ctypes.Structure):
            _fields_ = [("spec", Spec), ("length", ctypes.c_long), ("value", ctypes.c_void_p)]

        lib = ctypes.CDLL("libXRes.so.1")
        values_type = ctypes.POINTER(Value)
        lib.XResQueryClientIds.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.POINTER(Spec),
                                           ctypes.POINTER(ctypes.c_long), ctypes.POINTER(values_type)]
        lib.XResGetClientPid.argtypes = [values_type]
        lib.XResGetClientPid.restype = ctypes.c_int
        lib.XResClientIdsDestroy.argtypes = [ctypes.c_long, values_type]
        lib.XResClientIdsDestroy.restype = None
        display = self.xlib.XOpenDisplay(None)
        require(display, "Cannot open private display for X-Resource ownership")
        count, values = ctypes.c_long(), values_type()
        try:
            lib.XResQueryClientIds(display, 1, ctypes.byref(Spec(xid, 2)), ctypes.byref(count), ctypes.byref(values))
            require(count.value > 0 and values, "No X-Resource identity for the supporting window")
            pids = {lib.XResGetClientPid(ctypes.byref(values[i])) for i in range(count.value)}
            require(len(pids) == 1 and min(pids) > 0, "Ambiguous X-Resource PID for the supporting window")
            return pids.pop()
        finally:
            if values:
                lib.XResClientIdsDestroy(count, values)
            self.xlib.XCloseDisplay(display)

    def tray(self):
        import dbus
        display = self.xlib.XOpenDisplay(None)
        require(display, "Cannot observe the private tray selection")
        try:
            name = "_NET_SYSTEM_TRAY_S" + str(self.xlib.XDefaultScreen(display))
            atom = self.xlib.XInternAtom(display, name.encode(), 1)
            owner = int(self.xlib.XGetSelectionOwner(display, atom)) if atom else 0
        finally:
            self.xlib.XCloseDisplay(display)
        bus = dbus.SessionBus()
        watcher = "org.kde.StatusNotifierWatcher"
        has_watcher = bool(bus.name_has_owner(watcher))
        names = [str(name) for name in bus.list_names()
                 if str(name).startswith(("org.kde.StatusNotifier", "org.freedesktop.StatusNotifier"))]
        value = {"atNs": time.monotonic_ns(), "selection": name,
                 "x11SelectionOwner": owner, "statusNotifierWatcherOwner":
                 str(bus.get_name_owner(watcher)) if has_watcher else None,
                 "statusNotifierBusNames": names}
        require(owner == 0 and not has_watcher and not names, "A tray owner is present in this no-tray case")
        return value

    def windows(self, pid, title, *, visible=True):
        result = self.commands.run("xdotool", "search", "--all", *( ["--onlyvisible"] if visible else [] ),
                                   "--pid", pid, "--name", "^" + re.escape(title) + "$", allowed=(0, 1))
        return sorted({int(value) for value in result.stdout.split()})

    def state(self, pid, xid, title):
        info = self.commands.run("xwininfo", "-id", xid, allowed=(0, 1))
        exists = info.returncode == 0
        if not exists:
            require(b"BadWindow" in info.stderr or b"No such" in info.stderr or b"No window" in info.stderr,
                    "Native query failed for a reason other than a destroyed XID")
        props = self.commands.run("xprop", "-id", xid, "WM_STATE", "_NET_WM_STATE",
                                  "WM_PROTOCOLS", "_NET_WM_PID", allowed=(0, 1)) if exists else None
        root = self.commands.text("xprop", "-root", "_NET_CLIENT_LIST", "_NET_ACTIVE_WINDOW")
        text = info.stdout.decode("utf-8", "replace")
        properties = props.stdout.decode("utf-8", "replace") if props else ""
        mapping = re.search(r"Map State:\s*(\w+)", text)
        wm = re.search(r"window state:\s*(\w+)", properties, re.I)
        owner = re.search(r"_NET_WM_PID\([^\n]*\) = (\d+)", properties)
        clients = re.search(r"^_NET_CLIENT_LIST[^\n]*", root, re.M)
        active = re.search(r"^_NET_ACTIVE_WINDOW[^\n]*?(0x[0-9a-fA-F]+)", root, re.M)
        managed = {int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]+", clients[0])} if clients else set()
        rect = None
        if exists:
            values = []
            for label in ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height"):
                match = re.search(r"^\s*" + re.escape(label) + r":\s*(-?\d+)\s*$", text, re.M)
                require(match is not None, "Incomplete native window geometry")
                values.append(int(match[1]))
            rect = values
        return {"atNs": time.monotonic_ns(), "xid": xid, "exists": exists,
                "mapState": mapping[1] if mapping else None, "wmState": wm[1] if wm else None,
                "iconic": bool(wm and wm[1].lower() == "iconic"),
                "netHidden": "_NET_WM_STATE_HIDDEN" in properties, "managed": xid in managed,
                "hasWmDelete": "WM_DELETE_WINDOW" in properties,
                "activeXid": int(active[1], 16) if active else None,
                "ownerPid": int(owner[1]) if owner else None, "rect": rect,
                "mappedChatXids": self.windows(pid, title), "process": process(pid),
                "xwininfoExitCode": info.returncode, "xpropExitCode": props.returncode if props else None}


class ReadOnlyAccessibility(_Accessibility):
    def descriptions(self, pid, names):
        root = self._root(pid)
        if root is None:
            return []
        pending, seen, result = [root], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            seen.add((bus, path))
            require(len(seen) < 2500, "Unexpectedly large private accessibility tree")
            try:
                children = self._call(bus, path, "org.a11y.atspi.Accessible", "GetChildren")
                pending.extend((str(child[0]) or bus, str(child[1])) for child in children)
                name = str(self._call(bus, path, "org.freedesktop.DBus.Properties", "Get",
                                      "org.a11y.atspi.Accessible", "Name"))
                if name in names:
                    description = str(self._call(bus, path, "org.freedesktop.DBus.Properties", "Get",
                                                  "org.a11y.atspi.Accessible", "Description"))
                    result.append({"name": name, "description": description})
            except self.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject",
                                             "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue
                raise
        return result


class UI:
    def __init__(self, commands, native, output, source, report):
        self.commands, self.native, self.output = commands, native, output
        self.accessibility = ReadOnlyAccessibility()
        self.inputs = report.setdefault("physicalInputs", [])
        self.pid = None
        self.labels = {}
        catalog = ET.parse(source / "translations/gxde_desktop_en.ts").getroot()
        for context in catalog.findall("context"):
            for message in context.findall("message"):
                translation = message.find("translation")
                if translation is not None and translation.get("type") != "unfinished" and translation.text:
                    self.labels[(context.findtext("name"), message.findtext("source"))] = translation.text
        self.title = self.label("Main", "小埃同学")
        self.draft_name = self.label("ChatComposer", "消息草稿")
        self.jump_name = self.label("ChatTranscript", "回到最新消息 ↓")
        self.stop_name = self.label("ChatComposer", "停止")

    def label(self, context, source):
        # C.UTF-8 installs the English catalog; untranslated source strings stay Chinese.
        return self.labels.get((context, source), source)

    def nodes(self):
        require(self.pid is not None and process(self.pid), "The observed Qt primary disappeared")
        return [node for node in self.accessibility.nodes(self.pid) if node.visible]

    def find(self, name, *, action=False, timeout=12):
        def lookup():
            matches = [node for node in self.nodes() if node.name == name and
                       (not action or ("Action" in node.interfaces and node.enabled))]
            require(len(matches) <= 1, "Ambiguous visible control")
            return matches[0] if matches else None
        return wait_for("visible control " + name, lookup, timeout)

    def input(self, kind, **fields):
        record = {"serial": len(self.inputs) + 1, "atNs": time.monotonic_ns(), "kind": kind, **fields}
        self.inputs.append(record)
        return record

    def click(self, name, *, action=True):
        node = self.find(name, action=action)
        x, y, width, height = node.rect
        self.input("mouse-click", label=name, rect=list(node.rect))
        self.commands.run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)

    def key(self, sequence):
        self.input("key", sequence=sequence)
        self.commands.run("xdotool", "key", "--clearmodifiers", sequence)

    def put_draft(self, text, purpose):
        self.click(self.draft_name, action=False)
        self.key("ctrl+a")
        self.input("type", purpose=purpose, characters=len(text), sha256=digest(text.encode()))
        # Stdin, not argv; this is physical typing into the genuine Qt composer.
        self.commands.run("xdotool", "type", "--clearmodifiers", "--delay", 2, "--file", "-",
                          data=text.encode(), timeout=12)
        wait_for("exact physical composer text", lambda: self.find(self.draft_name).text == text)

    def mapped(self):
        def lookup():
            windows = self.native.windows(self.pid, self.title)
            require(len(windows) <= 1, "A primary exposed duplicate workspace windows")
            return windows[0] if windows else None
        return wait_for("mapped shipping workspace", lookup)

    def row_bindings(self, spec):
        names = {self.label("ChatNavigation", "打开会话：%1").replace("%1", spec[key])
                 for key in ("title", "guardTitle")}
        return self.accessibility.descriptions(self.pid, names)

    def choose(self, title):
        self.click(self.label("ChatNavigation", "打开会话：%1").replace("%1", title))
        self.find(self.label("ChatWorkspace", "当前会话：%1").replace("%1", title))

    def state(self, spec):
        nodes = self.nodes()
        drafts = [node for node in nodes if node.name == self.draft_name and "Text" in node.interfaces]
        require(len(drafts) == 1, "Expected one visible genuine composer")
        draft = drafts[0]
        header = self.label("ChatWorkspace", "当前会话：%1").split("%1", 1)[0]
        normalize = lambda value: " ".join(value.split())
        fragments = []
        needles = [normalize(spec[key]) for key in ("prompt", "middle", "suffix")]
        first_line = normalize(spec["prefix"].splitlines()[0])
        for node in nodes:
            if node.name == self.draft_name or "Text" not in node.interfaces or node.rect[0] < draft.rect[0] - 12:
                continue
            for text in {node.name, node.text} - {""}:
                normal = normalize(text)
                if first_line in normal or any(needle in normal for needle in needles) or "Folio " in text:
                    fragments.append({"text": text, "rect": list(node.rect), "sha256": digest(text.encode())})
        exposed = [normalize(part["text"]) for part in fragments]
        controls = [{"name": node.name, "enabled": node.enabled, "rect": list(node.rect)}
                    for node in nodes if "Action" in node.interfaces and node.name in {
                        self.stop_name, self.jump_name, self.label("ChatComposer", "发送"),
                        self.label("ChatComposer", "加入队列")}]
        return {"atNs": time.monotonic_ns(), "inputSerial": len(self.inputs), "draft": draft.text,
                "draftRect": list(draft.rect), "currentTitles": [node.name[len(header):] for node in nodes
                                                                  if node.name.startswith(header)],
                "stoppable": any(node.name == self.stop_name and node.enabled for node in nodes),
                "jump": any(node.name == self.jump_name for node in nodes), "controls": controls,
                "connected": any(node.name == self.label("ChatNavigation", "打开会话：%1").replace("%1", spec["title"])
                                 and node.enabled for node in nodes),
                "transcriptExports": fragments,
                "exposed": {key: any(normalize(spec[key]) in text for text in exposed)
                            for key in ("prompt", "prefix", "middle", "suffix")},
                "rowBindings": self.row_bindings(spec)}

    def image(self, name):
        start = time.monotonic_ns()
        image = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("RGB")
        file = self.output / (name + ".png")
        image.save(file)
        return image, {"file": file.name, "startNs": start, "endNs": time.monotonic_ns(),
                       "size": list(image.size), "sha256": digest(file.read_bytes()),
                       "pixelsSha256": digest(image.tobytes())}

    def snapshot(self, name, spec, native, *, present=True):
        state = self.state(spec) if present else None
        image, capture = self.image(name)
        result = {"screen": capture, "ui": state, "native": native,
                  "inputSerial": len(self.inputs)}
        if not present:
            return result
        require(native["exists"] and native["mapState"] == "IsViewable", "Screenshot client is not viewable")
        x, y, width, height = native["rect"]
        require(0 <= x < x + width <= image.width and 0 <= y < y + height <= image.height,
                "Workspace lies outside the attested screen")
        dx, dy, _, _ = state["draftRect"]
        left, top, right, bottom = dx - 4, y + 220, x + width - 20, dy - 35
        require(x <= left < right <= x + width and y <= top < bottom <= y + height,
                "Transcript crop is outside the genuine workspace")
        crop = image.crop((left, top, right, bottom))
        file = self.output / (name + "-transcript.png")
        crop.save(file)
        result["transcript"] = {"file": file.name, "rect": [left - x, top - y, right - left, bottom - top],
                                "sha256": digest(file.read_bytes()), "pixelsSha256": digest(crop.tobytes())}
        buffer = io.BytesIO()
        crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BICUBIC).save(buffer, format="PNG")
        ocr = self.commands.run("env", "OMP_THREAD_LIMIT=1", "tesseract", "stdin", "stdout", "-l", "eng",
                                "--psm", 6, "tsv", data=buffer.getvalue(), timeout=15)
        lines = {}
        for word in csv.DictReader(io.StringIO(ocr.stdout.decode("utf-8", "replace")),
                                   delimiter="\t", quoting=csv.QUOTE_NONE):
            if word["level"] == "5" and word["text"].strip():
                lines.setdefault(tuple(word[key] for key in ("block_num", "par_num", "line_num")), []).append(word)
        anchors, text_lines = [], []
        for words in lines.values():
            text = " ".join(word["text"] for word in words)
            text_lines.append(text)
            if not re.search(r"Folio|Amber|Cedar|Linen|Indigo|orchard|garden|meadow", text, re.I):
                continue
            for word in words:
                match = re.fullmatch(r"(1\d{2})[.,:;]?", word["text"])
                if match:
                    anchors.append({"folio": int(match[1]), "x": left - x + round(int(word["left"]) / 2),
                                    "y": top - y + round(int(word["top"]) / 2), "line": text})
                    break
        result["anchors"], result["ocrLines"] = anchors, text_lines
        return result

    def establish_anchor(self, spec, xid, report):
        tail = self.snapshot("running-tail", spec, self.native.state(self.pid, xid, self.title))
        report["tail"] = tail
        folios = [int(number) for number in re.findall(r"Folio\s+(1\d{2})", spec["prefix"])]
        require(len(folios) >= 12 and len(tail["anchors"]) >= 3,
                "The held prefix did not expose enough visible transcript anchors")
        dx, dy, width, _ = tail["ui"]["draftRect"]
        wx, wy, ww, _ = tail["native"]["rect"]
        tracks = []
        for node in self.nodes():
            x, y, w, h = node.rect
            if (dx + width - 16 <= x < wx + ww and 3 <= w <= 26 and h > 160
                    and wy + 140 < y and y + h <= dy and {"Value", "Action"}.intersection(node.interfaces)):
                tracks.append((x + w // 2, y + 3, y + h - 3))
        # Fusion can fade the thumb or omit its accessible bounds. The transcript reserves its right gutter.
        tracks.append((dx + width + 7, wy + 210, dy - 38))
        samples = report.setdefault("scrollSamples", [])
        for index, (x, top, bottom) in enumerate(dict.fromkeys(tracks), 1):
            span = bottom - top
            start = bottom - round(span * 0.13)
            end = start - round(span * 0.24)
            self.input("scrollbar-drag", x=x, fromY=start, toY=end)
            self.commands.run("xdotool", "mousemove", x, start, "sleep", "0.18", "mousedown", 1)
            try:
                steps = [arg for step in range(1, 9) for arg in
                         ("mousemove", x, round(start + (end - start) * step / 8), "sleep", "0.025")]
                self.commands.run("xdotool", *steps)
            finally:
                self.commands.run("xdotool", "mouseup", 1)
            time.sleep(0.2)
            sample = self.snapshot("anchor-" + str(index), spec, self.native.state(self.pid, xid, self.title))
            samples.append(sample)
            values = [anchor["folio"] for anchor in sample["anchors"]]
            if len(values) >= 3 and min(folios) < min(values) and max(values) < max(folios) and sample["ui"]["jump"]:
                return sample
        raise Failure("Physical scrolling did not establish a non-tail transcript anchor")

    def close_window(self, xid):
        before = self.native.state(self.pid, xid, self.title)
        require(before["ownerPid"] == self.pid and before["hasWmDelete"] and before["managed"]
                and before["mapState"] == "IsViewable" and before["activeXid"] == xid,
                "Refusing Alt+F4 on an unrelated or inactive client")
        self.key("alt+F4")
        return before

    def close(self):
        self.accessibility.close()
