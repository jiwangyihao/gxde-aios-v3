#!/usr/bin/env python3
"""Private Qt actor: read-only AT-SPI/XQueryPointer and real XTEST input."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import ctypes
import json
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import subprocess as sp
import sys
import time
import traceback
from urllib.parse import parse_qsl, urlsplit


ACCESSIBLE = "org.a11y.atspi.Accessible"
ROOT = "/org/a11y/atspi/accessible/root"
VISIBLE = (1 << 25) | (1 << 30)
ENABLED = (1 << 8) | (1 << 24)
SELECTED = 1 << 23
WINDOW_TITLE = "GXDE AIOS · 桌面工作台"
ROW_PREFIX = "打开会话："
CURRENT_PREFIX = "当前会话："
BLANK_NAME = "会话列表空白投递区"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def clock():
    return {"wallNs": time.time_ns(), "monotonicNs": time.monotonic_ns()}


def command(*args, timeout=8):
    completed = sp.run([str(arg) for arg in args], stdout=sp.PIPE, stderr=sp.PIPE,
                       text=True, timeout=timeout)
    require(completed.returncode == 0,
            f"Private command {args[0]} failed ({completed.returncode}): {completed.stderr}")
    return completed.stdout.strip()


@dataclass(frozen=True)
class Node:
    name: str
    description: str
    text: str
    rect: tuple
    states: int

    @property
    def visible(self):
        x, y, width, height = self.rect
        return self.states & VISIBLE == VISIBLE and x >= 0 and y >= 0 and width > 0 and height > 0


class Accessibility:
    """No action, editable-text, or focus interfaces are exposed to the actor."""

    def __init__(self, address):
        import dbus
        self.dbus = dbus
        self.bus = dbus.bus.BusConnection(address)
        self.root = None

    def call(self, bus, path, interface, method, *args):
        proxy = self.bus.get_object(bus, path, introspect=False)
        return proxy.get_dbus_method(method, interface)(*args, timeout=1.5)

    def nodes(self, pid):
        if self.root is None:
            for name in self.bus.list_names():
                if not name.startswith(":"):
                    continue
                try:
                    owner = int(self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                          "org.freedesktop.DBus", "GetConnectionUnixProcessID", name))
                    if owner != pid:
                        continue
                    self.call(name, ROOT, ACCESSIBLE, "GetChildren")
                    self.root = (str(name), ROOT)
                    break
                except self.dbus.DBusException:
                    continue  # Other connections belonging to Qt need not export AT-SPI.
        if self.root is None:
            return []
        pending, seen, result = [self.root], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            seen.add((bus, path))
            require(len(seen) < 2500, "Unexpectedly large desktop accessibility tree")
            try:
                name = self.call(bus, path, "org.freedesktop.DBus.Properties", "Get", ACCESSIBLE, "Name")
                description = self.call(bus, path, "org.freedesktop.DBus.Properties", "Get", ACCESSIBLE, "Description")
                children = self.call(bus, path, ACCESSIBLE, "GetChildren")
                pending.extend((str(child[0]) or bus, str(child[1])) for child in reversed(children))
                interfaces = {str(value).rsplit(".", 1)[-1]
                              for value in self.call(bus, path, ACCESSIBLE, "GetInterfaces")}
                state = self.call(bus, path, ACCESSIBLE, "GetState")
                states = sum(int(part) << (32 * index) for index, part in enumerate(state))
                rect = (0, 0, 0, 0)
                if "Component" in interfaces:
                    rect = tuple(int(value) for value in self.call(
                        bus, path, "org.a11y.atspi.Component", "GetExtents", self.dbus.UInt32(0)))
                text = ""
                if "Text" in interfaces:
                    count = int(self.call(bus, path, "org.freedesktop.DBus.Properties", "Get",
                                          "org.a11y.atspi.Text", "CharacterCount"))
                    text = str(self.call(bus, path, "org.a11y.atspi.Text", "GetText",
                                         self.dbus.Int32(0), self.dbus.Int32(count)))
            except self.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject",
                                             "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue  # A feed update may remove a delegate during the read.
                raise
            node = Node(str(name), str(description), text, rect, states)
            if node.visible:
                result.append(node)
        return result

    def close(self):
        self.bus.close()


class Actor:
    def __init__(self, label, generation):
        require(label in ("left", "right") and generation in (1, 2), "Invalid private actor identity")
        self.label, self.generation = label, generation
        self.state = Path(os.environ["F124_ACTOR_STATE"]).resolve(strict=True)
        self.artifacts = Path(os.environ["F124_ACTOR_EVIDENCE"]).resolve(strict=True)
        require(self.state.is_relative_to(Path(os.environ["F124_STATE"]).resolve()), "Actor state escaped profile")
        require(self.artifacts.is_relative_to(Path(os.environ["F124_RUN"]).resolve()), "Actor evidence escaped run")
        self.app = Path(os.environ["F124_DESKTOP"]).resolve(strict=True)
        self.process = self.wm = self.bus_process = self.accessibility = None
        self.window = self.held = self.xlib = self.xdisplay = None
        self.button_down = False
        self.secrets, self.logs = [], []
        self.evidence = {"client": label, "generation": generation, "actorPid": os.getpid(),
                         "started": clock(), "inputs": [], "gestures": [], "snapshots": [],
                         "errors": [], "exits": []}

    def scrub(self, value):
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "<redacted>")
            value = re.sub(r"dsh-auth-[^\s\"'<>]+", "<redacted-cookie>", value)
            return re.sub(r"(?i)(token|authorization|cookie)([=:\s]+)[^\s\"'&]+", r"\1\2<redacted>", value)
        if isinstance(value, dict):
            return {key: self.scrub(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.scrub(item) for item in value]
        return value

    def save(self):
        (self.artifacts / "actor.json").write_text(
            json.dumps(self.scrub(self.evidence), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def log(self, name):
        path = self.state / (name + ".log")
        stream = path.open("wb")
        self.logs.append((name, path, stream))
        return stream

    def wait(self, description, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        while True:
            for name, child in (("desktop", self.process), ("window manager", self.wm),
                                ("accessibility bus", self.bus_process)):
                require(child is None or child.poll() is None,
                        f"Private {name} exited ({child.returncode if child else None}) while {description}")
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, "Timed out: " + description)
            time.sleep(0.08)

    @staticmethod
    def process_identity(pid):
        proc = Path("/proc") / str(pid)
        exe = proc / "exe"
        with exe.open("rb") as stream:
            require(stream.read(4) == b"\x7fELF", "A private process is not an actual ELF executable")
        info = exe.stat()
        return {"pid": pid, "exe": str(exe.resolve(strict=True)), "device": info.st_dev,
                "inode": info.st_ino, "uid": proc.stat().st_uid,
                "namespaces": {name: os.readlink(proc / "ns" / name) for name in ("net", "mnt", "pid")}}

    def private_display(self):
        match = re.fullmatch(r":([0-9]+)(?:\.0)?", os.environ.get("DISPLAY", ""))
        require(match is not None, "Actor did not receive its own local Xvfb display")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.connect(b"\0/tmp/.X11-unix/X" + match.group(1).encode())
            pid, uid, _ = struct.unpack("3i", probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        identity = self.process_identity(pid)
        require(Path(identity["exe"]).name == "Xvfb" and uid == os.getuid(), "Display is not an owned Xvfb")
        args = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
        require(b"-auth" in args and b"-nolisten" in args and b"tcp" in args, "Xvfb must be authenticated and local-only")
        auth = Path(os.environ["XAUTHORITY"]).resolve(strict=True)
        require(auth == Path(os.fsdecode(args[args.index(b"-auth") + 1])).resolve(strict=True),
                "Xvfb and actor use different authorization files")
        require(auth.stat().st_uid == os.getuid() and stat.S_IMODE(auth.stat().st_mode) & 0o077 == 0,
                "Xauthority is not private")
        require(identity["namespaces"] == self.process_identity(os.getpid())["namespaces"],
                "Xvfb escaped the launcher's private namespaces")
        self.screen = [int(value) for value in command("xdotool", "getdisplaygeometry").split()]
        self.evidence["display"] = {"name": os.environ["DISPLAY"], "server": identity, "size": self.screen}
        address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
        require(address.startswith("unix:") and "/run/user/" not in address, "Actor inherited a personal session bus")
        import dbus
        bus = dbus.bus.BusConnection(address)
        try:
            pid = int(bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus").GetConnectionUnixProcessID(
                "org.freedesktop.DBus", dbus_interface="org.freedesktop.DBus", timeout=3))
            self.evidence["sessionBus"] = self.process_identity(pid)
        finally:
            bus.close()
        self.evidence["profile"] = {key: os.environ[key] for key in
                                    ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR")}
        require(os.environ["HOME"] == os.environ["M9_TEST_HOME"], "Client HOME is not its test HOME")
        for key, value in self.evidence["profile"].items():
            require(Path(value).resolve(strict=True).is_relative_to(Path("/mnt/profile")), key + " is not private")

    def start(self, fixture):
        require(self.process is None, "A client cannot start twice in one actor")
        self.ids, self.titles, self.workspace = fixture["ids"], fixture["titles"], fixture["workspaceId"]
        url = fixture["url"]
        self.secrets = sorted({url, *(value for _, value in parse_qsl(urlsplit(url).query) if value)},
                              key=len, reverse=True)
        self.private_display()
        self.wm = sp.Popen(["openbox", "--sm-disable"], stdout=self.log("openbox"), stderr=sp.STDOUT)

        def wm_ready():
            value = command("xprop", "-root", "_NET_SUPPORTING_WM_CHECK")
            match = re.search(r"window id # (0x[0-9a-fA-F]+)", value)
            return match.group(1) if match and int(match.group(1), 16) else None

        wm_window = self.wait("real window manager", wm_ready, 8)
        self.evidence["windowManager"] = dict(self.process_identity(self.wm.pid), window=wm_window)
        bus_address = "unix:path=" + str(self.state / "access-bus")
        self.bus_process = sp.Popen(["dbus-daemon", "--session", "--nofork", "--nopidfile",
                                     "--address=" + bus_address, "--print-address=1"],
                                    stdout=sp.PIPE, stderr=self.log("accessibility-bus"))
        require(select.select([self.bus_process.stdout], [], [], 5)[0], "Accessibility bus did not start")
        address = self.bus_process.stdout.readline().decode().strip()
        require(address.startswith(bus_address), "Accessibility bus is not at the owned path")
        self.evidence["accessibilityBus"] = self.process_identity(self.bus_process.pid)
        command("xprop", "-root", "-f", "AT_SPI_BUS", "8s", "-set", "AT_SPI_BUS", address)
        self.accessibility = Accessibility(address)
        env = dict(os.environ)
        for key in ("WAYLAND_DISPLAY", "NO_AT_BRIDGE", "QT_SCREEN_SCALE_FACTORS", "GXDE_DSH_LAUNCH_URL"):
            env.pop(key, None)
        env.update(GXDE_DSH_LAUNCH_URL=url, AT_SPI_BUS_ADDRESS=address,
                   LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8", LANGUAGE="zh_CN",
                   QT_QPA_PLATFORM="xcb", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1",
                   QT_AUTO_SCREEN_SCALE_FACTOR="0", QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1",
                   QT_ACCESSIBILITY="1", GTK_USE_PORTAL="0")
        launched = clock()
        self.process = sp.Popen([str(self.app), "--chat"], cwd=os.environ["HOME"], env=env,
                                stdout=self.log("desktop"), stderr=sp.STDOUT)
        identity = self.wait("private desktop ELF", self.desktop_identity)
        self.evidence["desktop"] = dict(identity, launched=launched, argv=[str(self.app), "--chat"])
        self.window = self.wait("visible desktop window", self.find_window)
        self.evidence["window"] = {"xid": self.window, "pid": self.process.pid,
                                   "title": command("xdotool", "getwindowname", self.window),
                                   "geometry": self.window_geometry()}
        # Starting and taking the first snapshot never focuses, resizes, clicks, or types.
        return {"actorPid": os.getpid(), "desktop": self.evidence["desktop"], "display": self.evidence["display"],
                "sessionBus": self.evidence["sessionBus"], "accessibilityBus": self.evidence["accessibilityBus"],
                "windowManager": self.evidence["windowManager"], "profile": self.evidence["profile"],
                "snapshot": self.snapshot("first-visible", None)}

    def desktop_identity(self):
        proc = Path("/proc") / str(self.process.pid) / "exe"
        if not proc.exists() or proc.resolve() != self.app:
            return None
        identity = self.process_identity(self.process.pid)
        require(identity["namespaces"] == self.process_identity(os.getpid())["namespaces"],
                "Desktop escaped the private namespaces")
        return identity

    def find_window(self):
        result = sp.run(["xdotool", "search", "--onlyvisible", "--pid", str(self.process.pid)],
                        stdout=sp.PIPE, stderr=sp.PIPE, text=True, timeout=4)
        require(result.returncode in (0, 1), "Cannot read private window list")
        windows = [wid for wid in result.stdout.split()
                   if command("xdotool", "getwindowname", wid).partition(" — ")[0] == WINDOW_TITLE]
        require(len(windows) <= 1, "A desktop exposed duplicate main windows")
        if not windows:
            return None
        require(int(command("xdotool", "getwindowpid", windows[0])) == self.process.pid,
                "Window does not belong to the launched desktop")
        return windows[0]

    def window_geometry(self):
        raw = command("xdotool", "getwindowgeometry", "--shell", self.window)
        fields = dict(line.split("=", 1) for line in raw.splitlines())
        return {key.lower(): int(fields[key]) for key in ("X", "Y", "WIDTH", "HEIGHT")}

    def pointer(self):
        if self.xlib is None:
            self.xlib = ctypes.CDLL("libX11.so.6")
            self.xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.xlib.XOpenDisplay.restype = ctypes.c_void_p
            self.xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            self.xlib.XDefaultRootWindow.restype = ctypes.c_ulong
            self.xlib.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_uint)]
            self.xlib.XQueryPointer.restype = ctypes.c_int
            self.xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
            self.xdisplay = self.xlib.XOpenDisplay(os.environ["DISPLAY"].encode())
            require(self.xdisplay, "Cannot observe the private X pointer")
        root, child = ctypes.c_ulong(), ctypes.c_ulong()
        x, y, wx, wy = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        mask = ctypes.c_uint()
        require(self.xlib.XQueryPointer(self.xdisplay, self.xlib.XDefaultRootWindow(self.xdisplay),
                    ctypes.byref(root), ctypes.byref(child), ctypes.byref(x), ctypes.byref(y),
                    ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(mask)), "Pointer is not on the private screen")
        return {"point": [x.value, y.value], "button1Down": bool(mask.value & (1 << 8)),
                "mask": mask.value, "root": root.value, "childWindow": child.value, "observed": clock()}

    def view(self):
        nodes = self.accessibility.nodes(self.process.pid)
        rows, grips = {}, {}
        if not any(node.name == "已连接" or node.text == "已连接" for node in nodes):
            return None
        for label, sid in self.ids.items():
            matches = [node for node in nodes if node.name == ROW_PREFIX + self.titles[label]
                       and node.description.endswith(" · " + sid)]
            handles = [node for node in nodes if node.name == "拖动排序：" + sid]
            require(len(matches) <= 1 and len(handles) <= 1, "Ambiguous visible stable session ID")
            if not matches or not handles:
                return None
            row, grip = matches[0], handles[0]
            require(grip.states & ENABLED == ENABLED, "A seeded session's grip is not movable")
            x, y, w, h = grip.rect
            rx, ry, rw, rh = row.rect
            require(rx <= x + w // 2 < rx + rw and ry <= y + h // 2 < ry + rh,
                    "Stable-ID grip is outside its corresponding session row")
            rows[sid], grips[sid] = asdict(row), asdict(grip)
        require(len([node for node in nodes if node.name.startswith(ROW_PREFIX)]) == len(rows),
                "Unexpected visible session outside the complete seeded IDs")
        order = sorted(rows, key=lambda sid: (rows[sid]["rect"][1], rows[sid]["rect"][0]))
        require(len({rows[sid]["rect"][1] for sid in order}) == len(order), "Session rows overlap vertically")
        headings = [node for node in nodes if node.name.startswith(CURRENT_PREFIX)]
        require(len(headings) <= 1, "Ambiguous current-session heading")
        selected = None
        if headings:
            matches = [self.ids[label] for label, title in self.titles.items()
                       if headings[0].name == CURRENT_PREFIX + title]
            require(len(matches) == 1, "Current selection is not one stable fixture session")
            selected = matches[0]
        else:
            headings = [node for node in nodes if node.name == "Chat / Code 工作区"]
            if len(headings) != 1:
                return None  # Selection is read only after its real heading has appeared.
        selection = {"sessionId": selected, "heading": headings[0].name,
                     "selectedRowIds": sorted(sid for sid, row in rows.items() if row["states"] & SELECTED)}
        return {"order": order, "rows": rows, "grips": grips, "connected": True,
                "selection": selection, "selectionNode": asdict(headings[0]), "nodes": nodes}

    def snapshot(self, phase, expected):
        def ready():
            view = self.view()
            return view if view and (expected is None or view["order"] == expected) else None
        view = self.wait("visible complete session order at " + phase, ready)
        view.pop("nodes")
        pointer = self.pointer()
        require(pointer["button1Down"] == self.button_down, "Actual X button state differs from held gesture")
        snapshot = dict(view, phase=phase, observed=clock(), pid=self.process.pid, window=self.window,
                        geometry=self.window_geometry(), inputCount=len(self.evidence["inputs"]),
                        pointerActionCount=sum(item["argv"][0] in ("mousemove", "mousedown", "mouseup", "click")
                                               for item in self.evidence["inputs"]),
                        pointerHeld=pointer["button1Down"], pointer=pointer,
                        heldGesture=dict(self.held) if self.held is not None else None)
        self.evidence["snapshots"].append(snapshot)
        self.save()
        return snapshot

    def input(self, *args):
        entry = {"argv": [str(arg) for arg in args], "started": clock(), "pid": self.process.pid,
                 "window": self.window, "display": os.environ["DISPLAY"]}
        self.evidence["inputs"].append(entry)
        try:
            command("xdotool", *args)
            entry["ok"] = True
        finally:
            entry["finished"] = clock()

    def press(self, source, phase, order):
        require(self.generation == 1, "Cold clients must remain passive until normal close")
        require(not self.button_down and source in self.ids.values(), "Invalid source or already-held pointer")
        view = self.wait("stable drag geometry", self.view)
        require(view["order"] == order, "Visual order changed before the physical press")
        grip = view["grips"][source]["rect"]
        point = [grip[0] + grip[2] // 2, grip[1] + grip[3] // 2]
        self.held = {"phase": phase, "workspaceId": self.workspace, "sessionId": source,
                     "orderAtPress": order, "selectionAtPress": view["selection"],
                     "sourceRow": view["rows"][source], "sourceGrip": view["grips"][source],
                     "from": point, "to": point, "pid": self.process.pid,
                     "window": self.window, "started": clock()}
        self.evidence["gestures"].append(self.held)
        self.input("windowactivate", "--sync", self.window)
        self.input("mousemove", *point)
        self.input("mousedown", 1)
        self.button_down = True
        self.held["pressed"] = clock()
        self.held["pressedPointer"] = self.pointer()
        require(self.held["pressedPointer"]["button1Down"]
                and self.held["pressedPointer"]["point"] == point, "X server did not receive the real grip press")
        self.save()
        return view

    def travel(self, target):
        start = self.pointer()["point"]
        for step in range(1, 9):
            self.input("mousemove", *(round(a + (b - a) * step / 8) for a, b in zip(start, target)))
            time.sleep(0.025)
        time.sleep(0.08)
        pointer = self.pointer()
        require(pointer["button1Down"] and pointer["point"] == target, "Held pointer missed its physical target")
        return pointer

    def begin(self, source, before, phase, order):
        require(before is None or (before in self.ids.values() and before != source), "Invalid stable drag anchor")
        view = self.press(source, phase, order)
        sx, sy = self.held["from"]
        if before is not None:
            rect = view["rows"][before]["rect"]
            target = [sx, rect[1] + max(2, rect[3] // 4)]
            require(rect[0] <= sx < rect[0] + rect[2], "Source grip and anchor are not in the same list column")
            destination = {"sessionId": before, "rect": rect, "edge": "before"}
        else:
            blanks = [node for node in view["nodes"] if node.name == BLANK_NAME]
            require(len(blanks) == 1, "Append requires the real visible session-list blank region")
            x, y, width, height = blanks[0].rect
            require(height >= 12 and x <= sx < x + width, "Append target has no usable list geometry")
            target = [sx, y + min(16, height // 2)]
            last = view["rows"][order[-1]]["rect"]
            require(target[1] >= last[1] + last[3], "Append point is not below the last full session row")
            destination = {"sessionId": None, "rect": blanks[0].rect, "edge": "append"}
        self.held.update(beforeSessionId=before, destination=destination, to=target)
        # 48 physical pixels exceed the shipping Fusion/X11 drag threshold; keep Button1 held.
        excursion = [sx, sy - 48 if sy >= 48 else sy + 48]
        self.input("mousemove", *excursion)
        time.sleep(0.08)
        self.held["thresholdPointer"] = self.pointer()
        self.held["thresholdTravelPixels"] = abs(excursion[1] - sy)
        require(self.held["thresholdPointer"]["button1Down"]
                and self.held["thresholdPointer"]["point"] == excursion, "Drag threshold excursion was not physical")
        self.held["heldPointer"] = self.travel(target)
        self.held["heldAtTarget"] = clock()
        self.save()
        return dict(self.held)

    def release(self, phase, mode="drop"):
        require(self.button_down and self.held is not None, "No physical pointer is held")
        require(mode in ("drop", "escape", "outside", "tap"), "Unknown physical release mode")
        gesture = self.held
        require(gesture["phase"] == phase, "Release does not belong to the original gesture")
        pointer = self.pointer()
        require(pointer["button1Down"] and pointer["point"] == gesture["to"], "Original held pointer moved or released")
        if mode == "escape":
            require("destination" in gesture, "Escape must be exercised over an otherwise valid destination")
            gesture["pointerBeforeEscape"] = pointer
            gesture["escapeStarted"] = clock()
            # --clearmodifiers also releases mouse buttons; the drag must stay held.
            self.input("key", "Escape")
            time.sleep(0.08)
            gesture["pointerAfterEscape"] = self.pointer()
            require(gesture["pointerAfterEscape"]["button1Down"]
                    and gesture["pointerAfterEscape"]["point"] == gesture["to"],
                    "Escape was not sent with Button1 held at the valid target")
        elif mode == "outside":
            geometry = self.window_geometry()
            points = [[self.screen[0] - 4, self.screen[1] - 4], [3, 3]]
            outside = next((point for point in points if not (
                geometry["x"] - 32 <= point[0] < geometry["x"] + geometry["width"] + 32
                and geometry["y"] - 32 <= point[1] < geometry["y"] + geometry["height"] + 32)), None)
            require(outside is not None, "No genuine outside-window release point on the private screen")
            gesture["outsideWindowGeometry"] = geometry
            gesture["outsidePointer"] = self.travel(outside)
            gesture["releaseTarget"] = outside
        gesture["mode"] = mode
        gesture["pointerBeforeRelease"] = self.pointer()
        require(gesture["pointerBeforeRelease"]["button1Down"], "Button1 was released before the cancellation barrier")
        gesture["releaseStarted"] = clock()
        self.input("mouseup", 1)
        self.button_down = False
        gesture["released"] = clock()
        gesture["pointerAfterRelease"] = self.pointer()
        require(not gesture["pointerAfterRelease"]["button1Down"], "X server did not receive real pointer release")
        self.held = None
        self.save()
        return dict(gesture)

    def tap(self, source, phase, order):
        self.press(source, phase, order)
        time.sleep(0.08)
        return self.release(phase, "tap")

    def close_desktop(self):
        require(self.process is not None and self.process.poll() is None, "Desktop exited before normal close")
        require(not self.button_down, "Normal close must not conceal an unfinished pointer gesture")
        started = clock()
        self.input("windowactivate", "--sync", self.window)
        self.input("key", "--clearmodifiers", "alt+F4")
        code = self.process.wait(timeout=12)
        record = {"name": "desktop", "pid": self.process.pid, "returncode": code,
                  "method": "Openbox Alt+F4 / WM_DELETE_WINDOW", "started": started, "exited": clock()}
        self.evidence["exits"].append(record)
        self.save()
        require(code == 0, "Qt did not exit successfully after normal window-manager close")
        return record

    def finish(self):
        if self.process is not None and self.process.poll() is None:
            try:
                if self.button_down:
                    self.input("key", "--clearmodifiers", "Escape")
                    self.input("mouseup", 1)
                    self.button_down = False
                    self.evidence["cancelledHeldGestureDuringFailureCleanup"] = True
                self.close_desktop()
            except Exception:
                self.evidence["errors"].append(self.scrub(traceback.format_exc()))
        for name, child in (("desktop", self.process), ("openbox", self.wm), ("accessibility", self.bus_process)):
            if child is None:
                continue
            method = "already-exited"
            if child.poll() is None:
                if name == "openbox":
                    try:
                        command("openbox", "--exit")
                        child.wait(timeout=4)
                        method = "openbox --exit"
                    except Exception:
                        method = "cleanup-terminate"
                else:
                    method = "cleanup-terminate"
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=4)
                    except sp.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=4)
                        method = "cleanup-kill"
            if not any(item["pid"] == child.pid for item in self.evidence["exits"]):
                self.evidence["exits"].append({"name": name, "pid": child.pid, "returncode": child.returncode,
                                               "method": method, "exited": clock()})
        if self.accessibility is not None:
            self.accessibility.close()
        if self.xdisplay:
            self.xlib.XCloseDisplay(self.xdisplay)
        for name, path, stream in self.logs:
            stream.close()
            (self.artifacts / (name + ".log")).write_text(self.scrub(path.read_text(errors="replace")), encoding="utf-8")
        self.evidence["finished"] = clock()
        self.save()


def main():
    os.umask(0o077)
    actor = Actor(sys.argv[1], int(sys.argv[2]))
    failed = False
    try:
        for line in sys.stdin:
            request = json.loads(line)
            op = request["op"]
            try:
                if op == "start":
                    value = actor.start(request["fixture"])
                elif op == "snapshot":
                    value = actor.snapshot(request["phase"], request.get("expectedOrder"))
                elif op == "begin":
                    value = actor.begin(request["sessionId"], request.get("beforeSessionId"),
                                        request["phase"], request["observedOrder"])
                elif op == "release":
                    value = actor.release(request["phase"], request.get("mode", "drop"))
                elif op == "tap":
                    value = actor.tap(request["sessionId"], request["phase"], request["observedOrder"])
                elif op == "close":
                    value = actor.close_desktop()
                else:
                    raise AssertionError("Unknown actor operation")
                print(json.dumps({"ok": True, "value": actor.scrub(value)}, ensure_ascii=False), flush=True)
                if op == "close":
                    break
            except Exception:
                failed = True
                error = actor.scrub(traceback.format_exc())
                actor.evidence["errors"].append(error)
                actor.save()
                print(json.dumps({"ok": False, "error": error}, ensure_ascii=False), flush=True)
                break
        else:
            failed = True
            actor.evidence["errors"].append("Driver pipe closed without normal close")
    except Exception:
        failed = True
        actor.evidence["errors"].append(actor.scrub(traceback.format_exc()))
    finally:
        actor.finish()
    return 1 if failed or actor.evidence["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
