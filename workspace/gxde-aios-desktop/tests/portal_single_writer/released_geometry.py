#!/usr/bin/env python3
"""Released Portal carrier/geometry witness; invoke run-isolated.sh --geometry.

Only physical XTest input changes the shipping UI. The stock DSH host observes
its real registered Portal service; it cannot issue a business mutation. A
separate capless controller temporarily removes write permission from the private
service directory. No DeskStore fixture, mount privilege, or synthetic reply.
"""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
from dataclasses import replace
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import struct
import sys
import threading
import time
from types import SimpleNamespace

from PIL import Image, ImageGrab, PngImagePlugin

HERE = Path(__file__).resolve().parent
# Do not import this driver as "desktop": native_portal imports attachments/desktop.py.
SPEC = importlib.util.spec_from_file_location("single_writer_witness", HERE / "desktop.py")
w = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(w)
from attachments.desktop import _CHECKED
from attachments.verify import line

require, save, event = w.require, w.save, w.event
OUTPUT, PROFILE = w.OUTPUT, w.PROFILE
SCALE = 1.75
PIN, MORE, LESS = "固定传送门面板", "更多操作", "收起操作"
CANCELLED = "已取消移除。"
REFUSAL = "所选 1 项的移除结果待核对。请刷新原暂存区，再决定是否重试。"
RELOAD = "重新读取暂存区"
FOCUSED, CHECKABLE = 1 << 12, 1 << 41
LIBC = ctypes.CDLL(None, use_errno=True)


def inside(inner, outer):
    x, y, width, height = inner
    a, b, w_, h = outer
    return width > 0 and height > 0 and a <= x and b <= y and x + width <= a + w_ and y + height <= b + h


def read_json(child, timeout=8):
    raw = bytearray()
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        require(left > 0 and select.select([child.stdout.fileno()], [], [], max(0, left))[0],
                "Private helper response timed out")
        byte = os.read(child.stdout.fileno(), 1)
        require(byte, "Private helper exited before its receipt")
        if byte == b"\n":
            return json.loads(raw)
        raw += byte
        require(len(raw) <= 8192, "Unbounded private helper response")


def capabilities(pid):
    status = (Path("/proc") / str(pid) / "status").read_text()
    keys = ("CapInh", "CapPrm", "CapEff", "CapAmb", "NoNewPrivs")
    return {key: int(re.search(r"^" + key + r":\s*(\w+)", status, re.M)[1],
                     10 if key == "NoNewPrivs" else 16) for key in keys}


def drop_capabilities():
    require(len(os.listdir("/proc/self/task")) == 1,
            "Drop capabilities before starting any helper/drain thread")
    class Header(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

    class Data(ctypes.Structure):
        _fields_ = [("effective", ctypes.c_uint32), ("permitted", ctypes.c_uint32), ("inheritable", ctypes.c_uint32)]

    require(LIBC.prctl(38, 1, 0, 0, 0) == 0, "Could not set no-new-privileges for the witness actors")
    header, data = Header(0x20080522, 0), (Data * 2)()
    require(LIBC.capset(ctypes.byref(header), ctypes.byref(data)) == 0, "Could not drop witness capabilities")
    require(capabilities(os.getpid()) == {"CapInh": 0, "CapPrm": 0, "CapEff": 0, "CapAmb": 0, "NoNewPrivs": 1},
            "Witness actors must inherit no capabilities and no-new-privileges")


class ActorChildren(w.Children):
    def start(self, argv, **kwargs):
        child = super().start(argv, **kwargs)
        observed = capabilities(child.pid)
        require(observed == {"CapInh": 0, "CapPrm": 0, "CapEff": 0, "CapAmb": 0, "NoNewPrivs": 1},
                "A DSH/Qt/display/controller actor retained privileges")
        self.live[-1][1]["capabilities"] = observed
        return child


class WriteFault:
    def __init__(self):
        pid = int(os.environ["W7_FAULT_PID"])
        incoming = int(os.environ["W7_FAULT_READ_FD"])
        outgoing = int(os.environ["W7_FAULT_WRITE_FD"])
        require(incoming > 2 and outgoing > 2 and incoming != outgoing,
                "No inherited private controller pipes")
        # The bootstrap attests the capless sibling before handing its two private
        # anonymous pipes directly to this driver.
        for fd in (incoming, outgoing):
            require(os.readlink(f"/proc/self/fd/{fd}").startswith("pipe:["), "Controller endpoint is not an inherited pipe")
            os.set_inheritable(fd, False)
        self.child = SimpleNamespace(pid=pid, stdout=os.fdopen(incoming, "rb", buffering=0),
                                     stdin=os.fdopen(outgoing, "wb", buffering=0))
        ready = read_json(self.child)
        require(ready.get("ready") and ready.get("pid") == pid, "Wrong private write-fault controller")
        self.closed = False

    def command(self, op, **fields):
        self.child.stdin.write((json.dumps(dict(op=op, **fields)) + "\n").encode())
        self.child.stdin.flush()
        result = read_json(self.child)
        event("private-write-fault", op=op, controllerPid=self.child.pid, receipt=result)
        require(result.get("ok") is True, "Private write-fault controller failed")
        return result

    @contextmanager
    def refuse(self, path):
        receipt = self.command("read-only", path=str(path))
        require(receipt.get("readOnly") is True, "Service failure boundary was not installed")
        try:
            yield receipt
        finally:
            require(self.command("restore").get("restored") is True, "Service write boundary was not restored")

    def close(self):
        if not self.closed:
            try:
                require(self.command("quit").get("bye") is True, "Write-fault controller did not acknowledge shutdown")
            finally:
                self.child.stdin.close()
                self.child.stdout.close()
                self.closed = True
            # The unprivileged bootstrap owns/waits this sibling and records its real exit.


class LocalBusinessWatch:
    """Observe local data creation, including short-lived legacy business files."""
    def __init__(self, roots):
        self.fd = LIBC.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        require(self.fd >= 0, "Could not watch the private Qt data roots")
        self.paths, self.events, self.seen = {}, [], set()
        self.overflow = False
        self.stopped = threading.Event()
        for root in roots:
            self.add_tree(root)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def add_tree(self, root):
        if root in self.seen or root.is_symlink() or not root.is_dir():
            return
        self.seen.add(root)
        wd = LIBC.inotify_add_watch(self.fd, os.fsencode(root), 0x100 | 0x80 | 0x200 | 0x2 | 0x8)
        require(wd >= 0, "Could not watch a private Qt data directory")
        self.paths[wd] = root
        for child in root.iterdir():
            self.events.append(str(child.relative_to(PROFILE)))
            if child.is_dir():
                self.add_tree(child)

    def run(self):
        try:
            while not self.stopped.is_set():
                if not select.select([self.fd], [], [], .05)[0]:
                    continue
                data = os.read(self.fd, 65536)
                offset = 0
                while offset < len(data):
                    wd, mask, _, length = struct.unpack_from("iIII", data, offset)
                    name = os.fsdecode(data[offset + 16:offset + 16 + length].split(b"\0", 1)[0])
                    offset += 16 + length
                    if mask & 0x4000:
                        self.overflow = True
                    if wd not in self.paths:
                        continue
                    path = self.paths[wd] / name
                    self.events.append(str(path.relative_to(PROFILE)))
                    if mask & 0x40000000 and mask & (0x100 | 0x80):
                        self.add_tree(path)
        except Exception:
            self.overflow = True

    def assert_clean(self):
        require(not self.overflow, "Private local-business write observation was incomplete")
        names = list(self.events)
        for root in (PROFILE / "home", PROFILE / "data", PROFILE / "portal/desktop-home"):
            names.extend(str(path.relative_to(PROFILE)) for path in root.rglob("*") if root.exists())
        require(not any("desk.json" in Path(name).name or "desk" in Path(name).parts for name in names),
                "Qt created or modified local DeskStore business data")
        return {"method": "recursive inotify plus filesystem inventory", "roots": ["home", "data"],
                "events": len(names), "legacyBusinessWrites": 0}

    def close(self):
        time.sleep(.06)
        self.stopped.set()
        self.thread.join(timeout=2)
        require(not self.thread.is_alive(), "Local write observer did not stop")
        os.close(self.fd)


def boot_display(children, scene):
    root = PROFILE / "x11"
    auth = root / "Xauthority"
    cookie = secrets.token_bytes(16)
    w.SECRETS.add(cookie.hex())
    field = lambda value: struct.pack("!H", len(value)) + value
    auth.write_bytes(struct.pack("!H", 65535) + field(b"") + field(b"")
                     + field(b"MIT-MAGIC-COOKIE-1") + field(cookie))
    bottom = 950 if scene == "limited" else 50
    y = "100" if scene == "roomy" else "-0"
    # Initial placement is private WM policy, not an action on the mapped Portal.
    rule = ('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins>'
            f'<left>37</left><right>19</right><top>24</top><bottom>{bottom}</bottom>'
            '</margins><applications><application class="*"><position force="yes">'
            f'<x>80</x><y>{y}</y><monitor>1</monitor></position></application>'
            '</applications></openbox_config>')
    config = PROFILE / "config/openbox"
    config.mkdir(mode=0o700)
    (config / "rc.xml").write_text(rule)
    save(OUTPUT / "wm-policy.json", {"scene": scene, "xml": rule, "postMapPortalMoveOrResize": False})
    server = children.start(["Xvfb", "-displayfd", "1", "-auth", auth, "-nolisten", "tcp",
                             "-screen", "0", "2560x1600x24", "-dpi", "168", "-noreset", "-nolock"], protocol=True)
    number = line(server.stdout.fileno(), 15)
    require(number.isdecimal(), "Xvfb did not allocate a private display")
    os.environ.update(DISPLAY=":" + number, XAUTHORITY=str(auth), GXDE_ATTACHMENT_XVFB_PID=str(server.pid))
    commands = w.RecordedCommands(children.report)
    commands.run("xdpyinfo")
    wm = children.start(["openbox", "--sm-disable"])
    deadline = time.monotonic() + 5
    while True:
        wm_properties = commands.text("xprop", "-root", "_NET_SUPPORTING_WM_CHECK", "_NET_WORKAREA", "_NET_CURRENT_DESKTOP")
        if ("window id #" in wm_properties
                and re.search(r"^_NET_WORKAREA\(CARDINAL\) = \d+, \d+, [1-9]\d*, [1-9]\d*", wm_properties, re.M)
                and re.search(r"^_NET_CURRENT_DESKTOP\(CARDINAL\) = \d+", wm_properties, re.M)):
            break
        require(wm.poll() is None and time.monotonic() < deadline, "Private WM did not publish its work area")
        time.sleep(.05)
    bus = children.start(["dbus-daemon", "--session", "--nofork", "--nopidfile",
                          "--address=unix:path=" + str(root / "access-bus"), "--print-address=1"], protocol=True)
    address = line(bus.stdout.fileno(), 5)
    require(address.startswith("unix:path=" + str(root / "access-bus")), "Wrong private accessibility bus")
    os.environ["AT_SPI_BUS_ADDRESS"] = address
    commands.run("xprop", "-root", "-f", "AT_SPI_BUS", "8s", "-set", "AT_SPI_BUS", address)
    dpi = re.search(r"resolution:\s*(\d+x\d+) dots per inch", commands.text("xdpyinfo"))
    require(dpi and dpi[1] == "168x168", "The private server is not actually 168 DPI")
    require(commands.text("xdotool", "getdisplaygeometry") == "2560 1600", "Wrong physical screen geometry")
    return {"xvfbPid": server.pid, "wmPid": wm.pid, "a11yPid": bus.pid, "dpi": dpi[1],
            "pixels": [2560, 1600], "wmProperties": wm_properties}


class ReleasedUI(w.UI):
    def __init__(self, children, report):
        args = SimpleNamespace(app=Path(os.environ["W3_APP"]), source=Path(os.environ["W3_CLIPBOARD"]), artifacts=OUTPUT)
        # Reuse the read-only AT-SPI/physical-input infrastructure, not UI.seed_legacy or UI.launch.
        w.Portal.__init__(self, args, PROFILE)
        self.children, self.report = children, report
        self.commands, self.shot, self.launches = w.RecordedCommands(report), 0, 0
        self.home = Path(os.environ["M9_TEST_HOME"])
        for key in ("HOME", "USERPROFILE", "DSH_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                    "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "QT_SCALE_FACTOR", "QT_FONT_DPI", "QT_SCALE_FACTOR_ROUNDING_POLICY"):
            self.env[key] = os.environ[key]
        self.probe = Path(os.environ["W7_SCREEN_PROBE"])
        for executable in (self.app, self.source, self.probe):
            with executable.open("rb") as stream:
                require(stream.read(4) == b"\x7fELF", "Real compiled Qt executables are required")
        report["executables"] = [w.file_record(path, path.parent) for path in (self.app, self.source, self.probe)]

    def nodes(self, pid=None):
        return [replace(node, rect=tuple(round(value * SCALE) for value in node.rect))
                for node in super().nodes(pid)]

    def natural_window(self, pid, title):
        def lookup():
            result = self.commands.text("xdotool", "search", "--all", "--onlyvisible", "--pid", pid,
                                        "--name", "^" + re.escape(title) + "$", allowed=(0, 1)).split()
            require(len(result) <= 1, "Duplicate native windows in the owned process")
            return result[0] if result else None
        xid = self.wait("naturally mapped " + title, lookup)
        require(int(self.commands.text("xdotool", "getwindowpid", xid)) == pid, "Wrong native window owner")
        return xid

    def launch(self, host):
        self.launches += 1
        self.main = self.children.start([self.app, "--portal"], env=dict(self.env, GXDE_DSH_LAUNCH_URL=host.launch_url))
        self.xid = self.natural_window(self.main.pid, w.TITLE)
        require((Path("/proc") / str(self.main.pid) / "exe").resolve() == self.app, "Wrong shipping Qt executable")
        self.find("添加文本", action=True)
        self.wait("authenticated Qt staging read", lambda: any(row["source"] == "qt" and row["method"] == "GET"
                  and row["path"] == w.ROUTE and row.get("status") == 200
                  for row in host.observe("native-attachment")["requests"]))
        self.find("暂存区放置区")
        self.settle()

    def geometry(self):
        raw = self.commands.text("xwininfo", "-id", self.xid)
        require('Map State: IsViewable' in raw and 'Override Redirect State: no' in raw,
                'Manual Portal is not a mapped managed client')
        labels = ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height")
        client = tuple(int(re.search(r"^\s*" + label + r":\s*(-?\d+)", raw, re.M)[1]) for label in labels)
        def cardinals(*argv):
            return [int(n) for n in re.findall(r"-?\d+", self.commands.text("xprop", *argv).split("=", 1)[1])]
        left, right, top, bottom = cardinals("-id", self.xid, "_NET_FRAME_EXTENTS")
        desktop, = cardinals("-root", "_NET_CURRENT_DESKTOP")
        area = cardinals("-root", "_NET_WORKAREA")[desktop * 4:desktop * 4 + 4]
        require(len(area) == 4, "No measured native work area")
        require([left, right, top, bottom] == [0, 0, 0, 0], "Manual Portal still has native WM decorations")
        x, y, width, height = client
        return {"client": client, "frame": (x-left, y-top, width+left+right, height+top+bottom),
                "workarea": area, "frameExtents": [left, right, top, bottom], "desktop": desktop}

    def logical_client(self):
        frames = [node.rect for node in self.accessibility.nodes(self.main.pid, role="frame")
                  if node.visible and node.name == w.TITLE]
        require(len(frames) == 1, "No unambiguous logical Qt window frame")
        return frames[0]

    def settle(self):
        last = [None, time.monotonic()]
        def settled():
            geometry = self.geometry()
            if geometry != last[0]:
                last[:] = [geometry, time.monotonic()]
            return geometry if time.monotonic() - last[1] >= .55 else None
        return self.wait("stationary managed frameless Portal", settled)

    def capture(self, phase):
        self.shot += 1
        key = f"{self.shot:03d}-{phase}"
        geometry = self.geometry()
        logical = self.logical_client()
        x, y, width, height = logical
        screen = json.loads(self.commands.run(self.probe, x + width / 2, y + height / 2).stdout)
        ox, oy, _, _ = screen["geometry"]
        projected = (ox+(x-ox)*SCALE, oy+(y-oy)*SCALE, width*SCALE, height*SCALE)
        ax, ay, aw, ah = screen["availableGeometry"]
        # QScreen scales this rectangle's size, but preserves its native top-left.
        # AT-SPI window coordinates above instead scale relative to the screen origin.
        work = (ax, ay, aw*SCALE, ah*SCALE)
        nodes = self.nodes()
        row = dict(phase=phase, qtPid=self.main.pid, xid=self.xid, **geometry,
                   qtLogicalClient=logical, currentScreen=screen, frameFits=inside(geometry["frame"], geometry["workarea"]),
                   projectedNative={"client": projected, "workarea": work},
                   orderedRows=self.rows(), checked=sorted(self.checked()),
                   focusXid=self.commands.text("xdotool", "getwindowfocus"),
                   nodes=[{"name": n.name, "text": n.text, "rect": n.rect, "states": n.states,
                           "interfaces": sorted(n.interfaces)} for n in nodes])
        w.encoded(row)
        with ImageGrab.grab(xdisplay=os.environ["DISPLAY"]) as pixels:
            pixels.save(OUTPUT / (key + "-screen.png"))
            fx, fy, fw, fh = geometry["frame"]
            clip = (max(0, fx), max(0, fy), min(pixels.width, fx+fw), min(pixels.height, fy+fh))
            pixels.crop(clip).save(OUTPUT / (key + "-visible-frame.png"))
        row["screenshots"] = [w.file_record(OUTPUT / (key + suffix), OUTPUT)
                              for suffix in ("-screen.png", "-visible-frame.png")]
        save(OUTPUT / (key + ".json"), row)
        self.report["captures"].append(row)
        require(screen["qpa"] == "xcb" and screen["dpr"] == SCALE and len(screen["screens"]) == 1,
                "Wrong actual Qt platform/current screen/DPR")
        require(all(abs(a-b) <= 2 for a, b in zip(geometry["client"], projected)),
                "Native client does not match the actual logical Qt frame")
        require(all(abs(a-b) <= 2 for a, b in zip(geometry["workarea"], work)),
                "Native work area does not match current QScreen availability")
        require(geometry["workarea"][0] > ox and geometry["workarea"][1] > oy,
                "Both native work-area origin insets must be nonzero")
        require(row["frameFits"], "Frameless Portal escaped the current work area")
        return row

    def focus(self, name):
        return next((node for node in self.nodes() if node.name == name and node.states & FOCUSED), None)

    def tab_to(self, name, limit=50):
        for _ in range(limit):
            if self.focus(name):
                return
            self.key("Tab")
        require(self.focus(name), "Keyboard could not reach the intended visible control")

    def notice(self, prefix):
        geometry = self.geometry()
        return next((node for node in self.nodes() if (node.text or node.name).startswith(prefix)
                     and inside(node.rect, geometry["client"]) and inside(node.rect, geometry["workarea"])), None)

    def drop(self, png):
        self.drag_source = self.children.start([self.source, "--drag-file", png], env=self.env, protocol=True)
        ready = read_json(self.drag_source)
        require(ready.get("event") == "source-ready" and ready["fileUrl"] == png.as_uri()
                and ready["sourcePid"] == self.drag_source.pid != self.main.pid, "Wrong independent native drag source")
        xid = self.natural_window(self.drag_source.pid, "W4 attachment drag source")
        raw = self.commands.text("xwininfo", "-id", xid)
        source_width = int(re.search(r"^\s*Width:\s*(\d+)", raw, re.M)[1])
        px, _, pw, _ = self.geometry()["client"]
        x = 16 if px >= source_width + 48 else 2560 - source_width - 32
        require(x + source_width < px or px + pw < x, "Natural Portal leaves no unobstructed independent drag source")
        # Only the independent producer moves. Never request product placement or size.
        self.commands.run("xdotool", "windowmove", "--sync", xid, x, 48, "windowraise", xid,
                          "windowactivate", "--sync", xid)
        focused = self.commands.text("xdotool", "getwindowfocus")
        origin = self.find("拖入原始文件", pid=self.drag_source.pid, action=True).rect
        target = self.find("暂存区放置区").rect
        sx, sy = origin[0] + origin[2] // 2, origin[1] + origin[3] // 2
        tx, ty = target[0] + target[2] // 2, target[1] + target[3] // 2
        require(not inside((tx, ty, 1, 1), origin), "Drag target is obscured by the source")
        self.commands.run("xdotool", "mousemove", sx, sy, "mousedown", 1)
        try:
            self.commands.run("xdotool", "mousemove", sx-32, sy)
            offered = read_json(self.drag_source)
            require(offered["event"] == "drag-started" and offered["formats"] == ["text/uri-list"]
                    and offered["urls"] == [png.as_uri()], "The native drag did not offer exactly one real file URI")
            for step in range(1, 13):
                self.commands.run("xdotool", "mousemove", round(sx+(tx-sx)*step/12), round(sy+(ty-sy)*step/12))
                time.sleep(.025)
            self.capture("drag-hover")
        finally:
            self.commands.run("xdotool", "mouseup", 1)
        returned = read_json(self.drag_source)
        require(returned["event"] == "drag-finished" and returned["dropAction"] == "copy"
                and returned["sourcePid"] == self.drag_source.pid, "Native receiver did not accept CopyAction")
        self.wait("first service-backed PNG row", lambda: self.rows() == [png.name] and self.checked() == {png.name})
        self.settle()
        require(self.commands.text("xdotool", "getwindowfocus") == focused,
                "Automatic content growth stole focus from the independent source")
        receipt = dict(ready=ready, offered=offered, returned=returned, sourceXid=xid, sourceRect=origin,
                       targetRect=target, focusBefore=focused, focusAfter=focused)
        save(OUTPUT / "native-drag.json", receipt)
        return receipt

    def factory(self, limited):
        def button(label):
            geometry = self.geometry()
            nodes = self.nodes()
            footer = next(node for node in nodes if node.name == PIN and "Action" in node.interfaces)
            header = next(node for node in nodes if node.name == "添加文本" and "Action" in node.interfaces)
            return next((node for node in nodes if node.name == label and "Action" in node.interfaces
                         and node.enabled and node.states & CHECKABLE and inside(node.rect, geometry["client"])
                         and inside(node.rect, geometry["workarea"])
                         and header.rect[1]+header.rect[3] <= node.rect[1]
                         and node.rect[1]+node.rect[3] <= footer.rect[1]), None)
        first = self.wait("visible factory toggle", lambda: button(MORE)).rect
        if limited:
            x, y, width, height = self.geometry()["client"]
            self.commands.run("xdotool", "mousemove", x+width//16, y+height//2,
                              "click", "--repeat", 8, "--delay", 35, 5)
        last = [None, time.monotonic()]
        def stationary(label):
            def ready():
                node = button(label)
                rect = node.rect if node else None
                if rect != last[0]:
                    last[:] = [rect, time.monotonic()]
                return node if node and time.monotonic()-last[1] >= .3 else None
            return self.wait("stationary physical factory toggle", ready)
        reached = stationary(MORE).rect
        require(not limited or reached[1] < first[1], "Physical wheel did not scroll the actual page")
        for label, after in ((MORE, LESS), (LESS, MORE)):
            self.click_node(stationary(label))
            self.wait("factory expansion state", lambda: (node := button(after))
                      and bool(node.states & _CHECKED) == (after == LESS))
            self.capture("factory-expanded" if after == LESS else "factory-collapsed")
        self.report["factory"] = dict(before=first, reached=reached, physicalWheel=limited, toggledBothWays=True)

    def remove_dialog(self):
        self.key("Delete")
        self.find("移除 1 项暂存记录？")
        self.wait("safe removal default", lambda: self.focus("取消"))
        require(not self.focus("确认移除"), "Destructive removal became the default action")

    def confirm(self):
        self.remove_dialog()
        self.tab_to("确认移除", 5)
        self.key("space")
        self.absent("确认移除")


def build_inputs():
    source = w.TESTS.parent.parent / "gxde-aios-plugins"
    runtime = Path("/mnt/runtime")
    packages = {}
    for name in ("portal", "workspace", "plugin-kit"):
        package = source / "packages" / name
        relative = [Path("package.json"), *sorted(path.relative_to(package) for path in (package / "src").rglob("*") if path.is_file())]
        if (package / "cordis.patch.yml").exists():
            relative.append(Path("cordis.patch.yml"))
        records = []
        for rel in relative:
            expected, installed = package / rel, runtime / "packages" / name / rel
            require(installed.is_file() and expected.read_bytes() == installed.read_bytes(),
                    "Runtime sources do not correspond to this public release; build lane-local packages first")
            records.append(w.file_record(expected, source))
        dist = runtime / "packages" / name / "dist"
        require(dist.is_dir(), "Build the real lane-local Portal/workspace/plugin-kit runtime first")
        packages[name] = dict(source=records, dist=[w.file_record(path, runtime) for path in sorted(dist.rglob("*")) if path.is_file()])
    save(OUTPUT / "runtime-build-inputs.json", packages)


class Proof:
    def __init__(self, report):
        self.report = report
        self.children = ActorChildren(report)
        self.ui = self.host = self.fault = self.watch = None
        self.posts = 0
        self.snapshot = None
        self.input_digest = None

    def checkpoint(self, phase, *, revision, names, selection, posts=0, statuses=()):
        ui = self.ui
        ui.wait("acknowledged rows and selection", lambda: ui.rows() == names and ui.checked() == set(selection))
        view = self.host.observe(phase)
        snapshot = view["snapshot"]
        require(snapshot is not None and snapshot["revision"] == revision, "Unexpected actual service revision")
        scope = snapshot["scope"]
        require(scope["workspaceId"] is None and scope["sessionId"] is None, "Service left the host-global desktop scope")
        if self.snapshot is not None:
            require(scope == self.snapshot["scope"], "UI action or reload changed service scope")
        require([item["name"] for item in snapshot["items"]] == names, "Real service rows differ from the UI")
        all_posts = [row for row in view["requests"] if row["source"] == "qt" and row["method"] == "POST" and row["path"] == w.ROUTE]
        new = all_posts[self.posts:]
        require(len(new) == posts and [row.get("status") for row in new] == list(statuses),
                "Authenticated carrier POST count/status differs from the independent UI action")
        if self.snapshot is not None and self.snapshot["revision"] == revision:
            require(snapshot == self.snapshot, "A read/cancel/refusal rewrote the acknowledged service snapshot")
        self.posts = len(all_posts)
        self.snapshot = snapshot
        require(w.digest(self.png.read_bytes()) == self.input_digest, "Original input PNG was modified")
        for item in snapshot["items"]:
            require(item["id"] == self.item_id and item["blob"] == self.blob, "Stable service row or original blob identity changed")
            path = self.index.parent / "blobs" / self.blob["sha256"]
            require(path.read_bytes() == self.png.read_bytes(), "Durable real service CAS differs from the source PNG")
        require(view["originals"] == [{"itemId": item["id"], **item["blob"]} for item in snapshot["items"]],
                "Registered service cannot verify its real originals")
        if self.index is not None:
            durable = json.loads(self.index.read_bytes())
            buckets = [row for row in durable["buckets"] if row["scope"] == scope]
            require(len(buckets) == 1 and buckets[0]["revision"] == revision and buckets[0]["items"] == snapshot["items"],
                    "Actual durable service index differs from the authenticated projection")
        local = self.watch.assert_clean()
        record = dict(phase=phase, revision=revision, scope=scope, itemIds=[item["id"] for item in snapshot["items"]],
                      checked=sorted(selection), carrierPosts=new, serviceStorage=w.business_storage(), noLocalBusinessWrites=local)
        self.report["checkpoints"].append(record)
        save(OUTPUT / (phase + "-authority.json"), record)
        return view

    def same_window(self):
        require(self.ui.main.pid == self.report["window"]["pid"] and self.ui.xid == self.report["window"]["xid"]
                and self.ui.natural_window(self.ui.main.pid, w.TITLE) == self.ui.xid
                and self.ui.commands.text("xdotool", "getwindowfocus") == self.ui.xid,
                "The journey replaced or defocused its official window or Qt process")

    def cancel(self, phase, *, fast=False):
        self.ui.remove_dialog()
        since = time.monotonic()
        self.ui.key("Escape")
        self.ui.absent("确认移除")
        self.ui.wait("accurate cancellation notice", lambda: self.ui.notice(CANCELLED))
        self.checkpoint(phase, revision=1, names=[self.png.name], selection=[self.png.name])
        require(w.business_storage() == self.committed_storage, "Cancel changed durable service bytes or metadata")
        self.ui.wait("selected-row focus after cancellation", lambda: self.ui.focus("选择 " + self.png.name))
        self.same_window()
        if not fast:
            self.ui.capture(phase)
        return since

    def run(self, scene):
        build_inputs()
        require(capabilities(os.getpid()) == {"CapInh": 0, "CapPrm": 0, "CapEff": 0, "CapAmb": 0, "NoNewPrivs": 1},
                "The session supervisor must drop privileges before launching the witness")
        self.fault = WriteFault()
        self.report["actorCapabilities"] = capabilities(os.getpid())
        self.report["supervisorEvidence"] = "supervisor.json"
        self.report["display"] = boot_display(self.children, scene)
        self.watch = LocalBusinessWatch([PROFILE / "home", PROFILE / "data"])
        self.host = w.Host(self.children, "present", 1)
        require(Path(self.host.initial["runtime"]["portalEntry"]).resolve() == Path("/mnt/runtime/packages/portal/dist/index.js"),
                "Host did not register the supplied release Portal package")
        self.ui = ui = ReleasedUI(self.children, self.report)
        self.png = ui.work / "released-original.png"
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("witness", "Benign original PNG: exact metadata and bytes must survive service staging.")
        with Image.new("RGB", (24, 18)) as image:
            image.putdata([((x*17)%256, (x*29)%256, (x*43)%256) for x in range(24*18)])
            image.save(self.png, pnginfo=metadata)
        self.input_digest = w.digest(self.png.read_bytes())
        (OUTPUT / "submitted-original.png").write_bytes(self.png.read_bytes())
        self.index = None
        ui.launch(self.host)
        self.report["window"] = dict(pid=ui.main.pid, xid=ui.xid)
        self.checkpoint("initial-empty", revision=0, names=[], selection=[])
        before = ui.capture("initial-empty")
        gap = before["workarea"][1]+before["workarea"][3]-before["frame"][1]-before["frame"][3]
        require((0 <= gap < 90) if scene in ("edge", "limited") else gap > 300,
                "Private WM did not naturally place the empty frame in the requested scene")
        self.report["initialBottomGap"] = gap
        self.report["drag"] = ui.drop(self.png)
        view = self.host.observe("drop-completed")
        require(len(view["snapshot"]["items"]) == 1, "First drag did not commit exactly one real item")
        item = view["snapshot"]["items"][0]
        require(item["kind"] == "image" and item["mediaType"] == "image/png" and item["name"] == self.png.name,
                "The real service did not classify the benign PNG correctly")
        self.item_id, self.blob = item["id"], item["blob"]
        require(self.blob == {"sha256": self.input_digest, "byteLength": self.png.stat().st_size}, "Service changed original bytes")
        indices = list((PROFILE / "dsh/gxde/portal/hosts").glob("*/index.json"))
        require(len(indices) == 1, "No unique test-owned real Portal service index")
        self.index = indices[0]
        # The acknowledged image queues its verified thumbnail bytes through the same
        # authenticated POST route; only stage changes the business revision.
        self.checkpoint("first-png", revision=1, names=[self.png.name], selection=[self.png.name], posts=2, statuses=[200, 200])
        self.committed_storage = w.business_storage()
        after = ui.capture("first-png")
        if scene == "roomy":
            require(after["qtLogicalClient"][:2] == before["qtLogicalClient"][:2]
                    and all(abs(a-b) < SCALE for a, b in zip(after["frame"][:2], before["frame"][:2]))
                    and after["client"][3] > before["client"][3],
                    "Roomy first-image growth moved its origin or failed to grow")
        elif scene == "edge":
            require(after["client"][3] > before["client"][3] and after["frame"][1] < before["frame"][1],
                    "Edge first-image growth did not move the frame above the work-area bottom")
        for checked in (True, False):
            ui.click(PIN)
            ui.wait("physical footer pin change", lambda: bool(ui.find(PIN, action=True).states & _CHECKED) == checked)
        ui.factory(scene == "limited")
        # The producer stays independent through the no-focus-growth check, then yields for keyboard actions.
        self.children.terminate(ui.drag_source, "independent-drag-complete")
        ui.drag_source = None
        ui.tab_to("选择 " + self.png.name)
        self.checkpoint("independent-actions", revision=1, names=[self.png.name], selection=[self.png.name])
        require(w.business_storage() == self.committed_storage, "Footer/scroll/factory changed business storage")
        ui.capture("independent-actions")
        if os.environ.get("W7_PREVIEW") == "1":
            ui.click("预览 " + self.png.name)
            ui.find("原图预览：" + self.png.name)
            # The original was already verified and materialized for the thumbnail.
            self.checkpoint("preview-on-demand", revision=1, names=[self.png.name], selection=[self.png.name])
            ui.capture("preview-on-demand")
            ui.click("关闭预览")
            ui.absent("关闭预览")
            ui.tab_to("选择 " + self.png.name)
        self.cancel("cancel-before-refusal")
        with self.fault.refuse(self.index) as fault:
            self.report["fault"] = fault
            ui.confirm()
            ui.wait("real service refusal notice", lambda: ui.notice(REFUSAL))
            require(not ui.notice(CANCELLED), "Refused confirmation left stale cancellation feedback")
            self.checkpoint("service-refused", revision=1, names=[self.png.name], selection=[self.png.name], posts=1, statuses=[500])
            require(w.business_storage() == self.committed_storage, "Refused real write changed durable state/original")
            removals = [node for node in ui.nodes() if node.name == "移除" and "Action" in node.interfaces]
            require(len(removals) == 1 and not removals[0].enabled,
                    "Service refusal left destructive mutation authority enabled")
            ui.find(RELOAD, action=True)
            self.same_window()
            ui.capture("service-refused")
        # No implicit retry: waiting briefly at the restored boundary cannot submit a second POST.
        time.sleep(.25)
        self.checkpoint("no-automatic-retry", revision=1, names=[self.png.name], selection=[self.png.name])
        reads_before = len([r for r in self.host.observe("before-explicit-reload")["requests"]
                            if r["source"] == "qt" and r["method"] == "GET" and r["path"] == w.ROUTE])
        ui.click(RELOAD)
        ui.wait("explicit service reload restores mutation authority", lambda: any(n.name == "移除" and n.enabled for n in ui.nodes()))
        reloaded = self.checkpoint("explicit-reload", revision=1, names=[self.png.name], selection=[self.png.name])
        require(len([r for r in reloaded["requests"] if r["source"] == "qt" and r["method"] == "GET"
                     and r["path"] == w.ROUTE and r.get("status") == 200]) > reads_before,
                "Reload did not read the real authenticated service")
        require(w.business_storage() == self.committed_storage, "Reload rewrote the actual service store")
        ui.tab_to("选择 " + self.png.name)
        self.same_window()
        ui.capture("explicit-reload")
        since = self.cancel("cancel-before-success", fast=True)
        require(ui.notice(CANCELLED), "Cancellation was not visible before the next confirmation")
        ui.confirm()
        ui.wait("acknowledged removal and empty selection", lambda: ui.rows() == [] and ui.checked() == set())
        elapsed = time.monotonic()-since
        require(elapsed < 7 and not ui.notice(CANCELLED) and not ui.notice(REFUSAL),
                "Successful removal did not clear stale feedback inside its lifetime")
        self.report["successSecondsSinceCancel"] = elapsed
        self.checkpoint("confirmed-empty", revision=2, names=[], selection=[], posts=1, statuses=[200])
        self.same_window()
        ui.wait("empty-state keyboard focus", lambda: ui.focus("添加文本"))
        ui.capture("confirmed-empty")
        ui.key("space")
        ui.wait("empty add action opens focused editor", lambda: ui.focus("待暂存文本"))
        ui.key("Escape")
        ui.absent("待暂存文本")
        self.checkpoint("empty-editor-cancelled", revision=2, names=[], selection=[])
        require(self.posts == 4, "Unexpected total authenticated staging POSTs")
        require(not list(self.index.parent.glob("index.json.*.tmp")), "Service left an atomic-write temporary behind")
        self.report["scope"] = {"authority": "real authenticated DSH and registered gxde-plugin-portal",
            "successfulBusinessMutations": 2, "refusedBusinessMutations": 1, "cancelBusinessMutations": 0,
            "thumbnailReadPosts": 1, "previewReadPosts": 0, "automaticRetry": False,
            "reload": "explicit same-window authenticated GET after real I/O refusal; same scope/revision/row/selection",
            "availability": "refusal removes readiness; explicit reload restores it; absent/offline hosts covered by desktop.py, not repeated here",
            "preview": "visible original preview reuses verified thumbnail bytes" if os.environ.get("W7_PREVIEW") == "1" else "not requested; use --preview",
            "independentActions": ["URI-only QDrag from another PID", "footer pin on/off", "factory expand/collapse", "physical page wheel in limited scene", "keyboard safe cancel/confirm and empty editor"],
            "exclusions": ["no real desktop", "no browser relay", "no remote I/O", "no model request", "no legacy DeskStore stager", "no style signoff"]}
        ui.close_qt()
        self.host.close()
        self.report["noLocalBusinessWrites"] = self.watch.assert_clean()

    def cleanup(self):
        if self.host and not self.host.closed and self.host.child.poll() is None:
            try:
                self.host.close()
            except Exception:
                self.report["cleanupErrors"].append("real-host-shutdown-failed")
        if self.fault:
            try:
                self.fault.close()
            except Exception:
                self.report["cleanupErrors"].append("write-controller-shutdown-failed")
        self.children.cleanup()
        if self.ui:
            self.ui.accessibility.close()
        if self.watch:
            self.watch.close()
            self.report["noLocalBusinessWrites"] = self.watch.assert_clean()


def secret_scan():
    needles = [secret.encode() for secret in w.SECRETS]
    leaked = False
    for path in OUTPUT.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            if any(needle in raw for needle in needles):
                # A failed witness must not retain the offending capability either.
                path.unlink()
                leaked = True
    require(not leaked, "A launch capability entered witness artifacts; affected files were removed")


def main():
    os.umask(0o077)
    scene = os.environ["W7_PORTAL_SCENE"]
    report = dict(test="released-portal-single-writer-geometry", scene=scene, status="failed",
                  children=[], infrastructure=[], captures=[], checkpoints=[], cleanupErrors=[])
    proof = Proof(report)
    try:
        require(scene in ("edge", "roomy", "limited"), "Unknown private scene")
        for name in ("user", "net", "mnt", "pid"):
            require(os.readlink("/proc/self/ns/" + name) != os.environ["W3_OUTER_" + name.upper()], "Unshared namespace attestation failed")
        require(os.environ["HOME"] == os.environ["M9_TEST_HOME"] == "/mnt/profile/home"
                and os.environ["DSH_HOME"] == str(Path(os.environ["M9_LANE"]) / "profile/dsh"), "Wrong lane-local profile")
        require({name for _, name in socket.if_nameindex()} == {"lo"}, "Private network contains more than loopback")
        (OUTPUT / "snapshots").mkdir(mode=0o700)
        save(OUTPUT / "isolation.json", {"process": w.process(os.getpid()), "userNamespace": os.readlink("/proc/self/ns/user"),
             "home": os.environ["HOME"], "dshHome": os.environ["DSH_HOME"], "network": "private dynamic loopback only"})
        proof.run(scene)
        report["status"] = "passed"
    except Exception as error:
        report["error"] = {"type": type(error).__name__, "message": str(error) if isinstance(error, AssertionError)
                           else "Private witness failed; inspect the last action and owned process exits"}
        if proof.ui and proof.ui.main and proof.ui.main.poll() is None:
            try:
                proof.ui.capture("failure")
            except Exception:
                event("failure-observation-unavailable", observation="ui")
        if proof.host and not proof.host.closed and proof.host.child.poll() is None:
            try:
                proof.host.observe("failure")
            except Exception:
                event("failure-observation-unavailable", observation="host")
    finally:
        try:
            proof.cleanup()
        except Exception:
            report["cleanupErrors"].append("owned-actor-cleanup-failed")
        if report["cleanupErrors"] or any(row.get("forcedKill") for row in report["children"]):
            report["status"] = "failed"
        save(OUTPUT / "result.json", report)
    try:
        secret_scan()
    except AssertionError:
        report["status"] = "failed"
        report["error"] = {"type": "AssertionError", "message": "Capability-free evidence check failed"}
        save(OUTPUT / "result.json", report)
    print("PASS" if report["status"] == "passed" else "FAIL", "released Portal", scene, flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
