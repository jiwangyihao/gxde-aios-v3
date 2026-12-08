#!/usr/bin/env python3
"""One private Wayland run: fullscreen changes neither a job nor an approval."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import time
from urllib.parse import unquote, urlsplit


APP = "/app/gxde-aios-desktop"
NODE = "/runtime/node_modules/node/bin/node"
HOST = "/probe/host.mjs"
PEER = "/probe/foreground"
WLRCTL = "/lab/usr/bin/wlrctl"
TITLE = "小埃同学"
PEER_TITLE = "F052 owned foreground"
PEER_APP_ID = "org.gxde.F052.Foreground"
ACCESSIBLE = "org.a11y.atspi.Accessible"
COMPONENT = "org.a11y.atspi.Component"
PROPERTIES = "org.freedesktop.DBus.Properties"
ROOT = "/org/a11y/atspi/accessible/root"
ACTIVE, ENABLED, FOCUSED, SELECTED, SENSITIVE, SHOWING, VISIBLE = (
    1 << n for n in (1, 8, 12, 23, 24, 25, 30))
A_KEYS = {"sessionId", "taskId", "status", "authority", "starts", "finishes", "cancels", "resultMatches"}
B_COUNTS = ("asks", "decisions", "reads", "modelSteps", "userMessages", "cursor")
B_KEYS = {"sessionId", "approvalId", *B_COUNTS, "ended", "outcome"}
READY_KEYS = {"ok", "launchUrl", "sessionA", "sessionB", "titleA", "titleB", "promptB"}
PEER_KEYS = {"e", "pid", "enters", "exits", "frames", "visible", "exposed", "active", "fullscreen", "width", "height"}


class Failure(AssertionError):
    """Only fixed diagnostic codes may leave this controller."""


def require(value, code):
    if not value:
        raise Failure(code)


def wait_for(code, predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, code)
        time.sleep(0.08)


def bounded_string(value, limit=256):
    return isinstance(value, str) and 0 < len(value) <= limit and "\x00" not in value


def namespaces(pid="self"):
    return {kind: os.readlink(f"/proc/{pid}/ns/{kind}") for kind in ("pid", "mnt", "net")}


def process_identity(process, executable, space):
    require(process.poll() is None, "owned-process-exited")
    root = Path("/proc") / str(process.pid)
    require((root / "exe").samefile(executable), "owned-executable-mismatch")
    require(namespaces(process.pid) == space, "owned-process-left-namespace")
    # stat field 22 is the kernel's start time; PID reuse must not pass ownership.
    ticks = (root / "stat").read_text().rsplit(") ", 1)[1].split()[19]
    return process.pid, ticks


def fresh_home(path):
    home = Path(path)
    home.mkdir(mode=0o700, exist_ok=True)
    info = home.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and not any(home.iterdir()), "profile-not-fresh-private")
    return home


def home_environment(home):
    # Do not forward provider credentials, Node preload options or a personal profile.
    names = ("PATH", "LD_LIBRARY_PATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH",
             "QML_IMPORT_PATH", "QML2_IMPORT_PATH", "XDG_DATA_DIRS", "FONTCONFIG_FILE",
             "FONTCONFIG_PATH", "XKB_CONFIG_ROOT", "LIBGL_DRIVERS_PATH", "LIBGL_ALWAYS_SOFTWARE",
             "QT_QUICK_BACKEND", "QT_OPENGL", "QSG_RHI_BACKEND", "QSG_RENDER_LOOP")
    env = {key: os.environ[key] for key in names if key in os.environ}
    env.update(HOME=str(home), USERPROFILE=str(home), M9_TEST_HOME=str(home),
               LANG="C.UTF-8", LC_ALL="C.UTF-8", PATH=env.get("PATH", "/usr/bin:/bin"))
    for key, suffix in (("DSH_HOME", "dsh"), ("DSH_AGENTS_HOME", "agents"),
                        ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                        ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                        ("XDG_RUNTIME_DIR", "run")):
        directory = home / suffix
        directory.mkdir(mode=0o700)
        env[key] = str(directory)
    return env


class PrivateSession:
    def __init__(self):
        require(sys.platform == "linux" and len(sys.argv) == 1, "private-linux-run-required")
        require(os.environ.get("F052_INFLIGHT_PRIVATE") == "1", "private-launcher-required")
        require(not any(key in os.environ for key in ("DISPLAY", "WAYLAND_SOCKET", "GXDE_DSH_LAUNCH_URL")),
                "inherited-display-or-launch-data")
        self.space = namespaces()
        for kind, actual in self.space.items():
            outer = os.environ.get("F052_OUTER_" + kind.upper(), "")
            require(re.fullmatch(kind + r":\[[0-9]+\]", outer) and actual != outer,
                    "private-namespace-not-attested")
        require(namespaces(1) == self.space, "private-proc-mount-required")
        require(os.environ.get("XDG_RUNTIME_DIR") == "/run/f052"
                and os.environ.get("WAYLAND_DISPLAY") == "wayland-0", "private-wayland-address-required")
        runtime = Path("/run/f052").lstat()
        require(stat.S_ISDIR(runtime.st_mode) and runtime.st_uid == os.getuid()
                and not runtime.st_mode & 0o077, "runtime-not-private")
        self.wayland_pid = self.socket_owner("/run/f052/wayland-0")
        self.buses = {}
        for key in ("DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS"):
            address = os.environ.get(key, "")
            require(address.startswith("unix:path=") and ";" not in address,
                    "private-unix-bus-required")
            path = unquote(address.split(",", 1)[0][len("unix:path="):])
            require(path.startswith(("/run/f052/", "/tmp/")), "bus-outside-private-runtime")
            self.buses[key] = (path, self.socket_owner(path))
        require(self.buses["DBUS_SESSION_BUS_ADDRESS"][0] != self.buses["AT_SPI_BUS_ADDRESS"][0],
                "accessibility-bus-not-separate")
        require(Path("/input/note.txt").is_file() and Path("/input/note.txt").stat().st_size <= 8192,
                "bounded-read-fixture-required")
        require(os.statvfs("/input/note.txt").f_flag & os.ST_RDONLY, "read-fixture-not-read-only")
        require(all(Path(path).is_file() and os.access(path, os.X_OK)
                    for path in (APP, NODE, PEER, WLRCTL)), "installed-executable-missing")
        require(Path(HOST).is_file(), "host-driver-missing")
        self.control_env = {key: os.environ[key] for key in (
            "PATH", "LD_LIBRARY_PATH", "XKB_CONFIG_ROOT", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY")
                            if key in os.environ}
        self.control_env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8")

    def socket_owner(self, path):
        info = Path(path).lstat()
        require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), "private-socket-owner-mismatch")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(2)
            connection.connect(path)
            pid, uid, _ = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(pid > 0 and uid == os.getuid() and namespaces(pid) == self.space,
                "socket-peer-outside-private-namespace")
        return pid

    def attest(self):
        require(namespaces() == self.space and self.socket_owner("/run/f052/wayland-0") == self.wayland_pid,
                "wayland-server-replaced")
        for path, pid in self.buses.values():
            require(self.socket_owner(path) == pid, "private-bus-replaced")

    def gui_environment(self, home, desktop=False):
        env = home_environment(home)
        if desktop:
            # This is the formal executable's loader configuration, not the peer's Qt version.
            extra = json.loads(os.environ.get("F052_DESKTOP_ENV", "{}"))
            require(isinstance(extra, dict) and len(extra) <= 64
                    and all(isinstance(key, str) and isinstance(value, str) and len(value) <= 8192
                            for key, value in extra.items()), "invalid-desktop-environment")
            require(not any(key in extra for key in ("DISPLAY", "WAYLAND_SOCKET", "GXDE_DSH_LAUNCH_URL",
                                                     "LD_PRELOAD", "QT_DEBUG_PLUGINS", "WAYLAND_DEBUG")),
                    "unsafe-desktop-environment")
            protected = {key: value for key, value in env.items()
                         if key in ("HOME", "USERPROFILE", "M9_TEST_HOME", "DSH_HOME", "DSH_AGENTS_HOME")
                         or key.startswith("XDG_") and key != "XDG_DATA_DIRS"}
            env.update(extra)
            env.update(protected)
        for key in ("DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY",
                    "F052_INFLIGHT_PRIVATE", "F052_OUTER_PID", "F052_OUTER_MNT", "F052_OUTER_NET"):
            env[key] = os.environ[key]
        env.update(QT_QPA_PLATFORM="wayland", QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1", QT_ACCESSIBILITY="1",
                   LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8", LANGUAGE="zh_CN", QT_SCALE_FACTOR="1")
        env.pop("NO_AT_BRIDGE", None)
        return env

    def command(self, executable, *args, data=None, allowed=(0,)):
        self.attest()
        try:
            result = sp.run([executable, *args], input=data, stdout=sp.PIPE, stderr=sp.DEVNULL,
                            env=self.control_env, timeout=4, check=False)
        except sp.TimeoutExpired:
            raise Failure("wayland-command-timeout") from None
        require(result.returncode in allowed and len(result.stdout) <= 8192, "wayland-command-failed")
        return result


class Child:
    def __init__(self, argv, env, home, space, pipe=False, *, stderr=sp.DEVNULL):
        self.executable = argv[0]
        self.space = space
        self.process = sp.Popen(argv, cwd=home, env=env, stdin=sp.PIPE if pipe else sp.DEVNULL,
                                stdout=sp.PIPE if pipe else sp.DEVNULL, stderr=stderr,
                                close_fds=True, start_new_session=True, bufsize=0)
        self.identity = process_identity(self.process, self.executable, self.space)
        self.buffer = bytearray()

    def owned(self):
        require(process_identity(self.process, self.executable, self.space) == self.identity,
                "owned-process-identity-changed")

    def receive(self, timeout=8, prefix=b""):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([self.process.stdout], [], [], remaining)[0],
                    "private-pipe-reply-timeout")
            chunk = os.read(self.process.stdout.fileno(), 4096)
            require(chunk and len(self.buffer) + len(chunk) <= 32768, "invalid-private-pipe-reply")
            self.buffer.extend(chunk)
        line, _, rest = self.buffer.partition(b"\n")
        self.buffer = bytearray(rest)
        require(line.startswith(prefix), "private-pipe-prefix-mismatch")
        try:
            return json.loads(line[len(prefix):])
        except (ValueError, UnicodeError):
            raise Failure("invalid-private-pipe-json") from None

    def send(self, data):
        self.owned()
        require(len(data) <= 128, "private-pipe-command-too-large")
        require(self.process.stdin.write(data) == len(data), "private-pipe-write-failed")

    def exited(self):
        try:
            code = self.process.wait(timeout=6)
        except sp.TimeoutExpired:
            raise Failure("child-graceful-exit-timeout") from None
        require(code == 0, "child-graceful-exit-failed")
        return code

    def stop(self):
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=3)
            except sp.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait(timeout=3)
        for stream in (self.process.stdin, self.process.stdout):
            if stream is not None:
                stream.close()
        return self.process.returncode


class Host(Child):
    def __init__(self, private, children):
        home = fresh_home("/tmp/f052-host")
        # The host validates an untouched empty HOME and creates its own directories.
        # Loader settings, display/bus access and credentials belong to neither pipe.
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
        env.update({"F052_OUTER_" + kind.upper(): os.environ["F052_OUTER_" + kind.upper()]
                    for kind in ("pid", "mnt", "net")})
        super().__init__([NODE, HOST], env, home, private.space, pipe=True)
        children.append(self)
        self.ready = self.receive(40)
        require(isinstance(self.ready, dict) and set(self.ready) == READY_KEYS and self.ready["ok"] is True
                and all(bounded_string(self.ready[key], 8192) for key in READY_KEYS - {"ok"}),
                "invalid-host-ready-contract")
        require(self.ready["sessionA"] != self.ready["sessionB"] and self.ready["titleA"] != self.ready["titleB"]
                and all(bounded_string(self.ready[key]) for key in ("sessionA", "sessionB", "titleA", "titleB"))
                and len(self.ready["promptB"]) <= 4096, "invalid-host-session-contract")
        endpoint = urlsplit(self.ready["launchUrl"])
        require(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1" and endpoint.port
                and not endpoint.username and not endpoint.password, "host-launch-not-loopback")
        self.cursor = 0

    def ask(self, op):
        require(op in ("start", "request", "observe", "finish", "quit"), "invalid-host-operation")
        self.send((json.dumps({"op": op}) + "\n").encode())
        row = self.receive(25 if op in ("finish", "quit") else 10)
        if isinstance(row, dict) and row.get("ok") is False and isinstance(row.get("error"), dict):
            code = row["error"].get("code")
            if isinstance(code, str) and re.fullmatch(r"F052_[A-Z0-9_]{1,72}", code):
                raise Failure(code)
        require(isinstance(row, dict) and set(row) == {"ok", "A", "B"} and row["ok"] is True,
                "invalid-host-receipt")
        a, b = row["A"], row["B"]
        require(isinstance(a, dict) and set(a) == A_KEYS and isinstance(b, dict) and set(b) == B_KEYS,
                "invalid-native-row-shape")
        require(a["sessionId"] == self.ready["sessionA"] and b["sessionId"] == self.ready["sessionB"]
                and a["status"] in ("idle", "running", "completed")
                and isinstance(a["authority"], str) and re.fullmatch(r"[0-9a-f]{64}", a["authority"])
                and (a["taskId"] is None or bounded_string(a["taskId"]))
                and (b["approvalId"] is None or bounded_string(b["approvalId"]))
                and (a["resultMatches"] is None or type(a["resultMatches"]) is bool)
                and type(b["ended"]) is bool and b["outcome"] in (None, "rejected")
                and all(type(a[key]) is int and a[key] >= 0 for key in ("starts", "finishes", "cancels"))
                and all(type(b[key]) is int and b[key] >= 0 for key in B_COUNTS), "invalid-native-row-values")
        require(b["cursor"] >= self.cursor, "native-cursor-regressed")
        require(b["reads"] == 0 and b["asks"] <= 1 and b["decisions"] <= 1 and b["userMessages"] <= 1,
                "read-executed-or-business-input-repeated")
        self.cursor = b["cursor"]
        return row


class Foreground(Child):
    def __init__(self, private, children):
        home = fresh_home("/tmp/f052-foreground")
        super().__init__([PEER], private.gui_environment(home), home, private.space, pipe=True)
        children.append(self)
        self.app_id, self.title = PEER_APP_ID, PEER_TITLE
        self.read_state("ready")

    def read_state(self, event):
        row = self.receive(prefix=b"F052 ")
        require(isinstance(row, dict) and set(row) == PEER_KEYS and row["e"] == event
                and row["pid"] == self.process.pid
                and all(type(row[key]) is bool for key in ("visible", "exposed", "active", "fullscreen"))
                and all(type(row[key]) is int and row[key] >= 0
                        for key in ("enters", "exits", "frames", "width", "height")), "invalid-foreground-receipt")
        return row

    def request(self, op):
        require(op in ("F", "N", "s", "q"), "invalid-foreground-command")
        self.send(op.encode())
        return self.read_state({"F": "enter", "N": "exit", "s": "state", "q": "quit"}[op])


@dataclass(frozen=True)
class AccessibleNode:
    bus: str
    path: str
    name: str
    description: str
    text: str
    states: int
    interfaces: frozenset[str]
    rect: tuple[int, int, int, int]

    @property
    def visible(self):
        # Wayland does not promise global screen coordinates; never use them for input.
        return bool(self.states & SHOWING and self.states & VISIBLE and self.rect[2] > 0 and self.rect[3] > 0)

    @property
    def enabled(self):
        return bool(self.states & ENABLED and self.states & SENSITIVE)


class Accessibility:
    """Qt's real AT-SPI tree and Component focus, not a product IPC/API client."""
    def __init__(self, private, desktop):
        import dbus
        self.dbus = dbus
        self.private, self.desktop = private, desktop
        self.bus = dbus.bus.BusConnection(os.environ["AT_SPI_BUS_ADDRESS"])
        self.root = None
        self.frame = None

    def call(self, bus, path, interface, method, *args):
        proxy = self.bus.get_object(bus, path, introspect=False)
        return proxy.get_dbus_method(method, interface)(*args, timeout=1.5)

    def owner(self, bus):
        return int(self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                             "GetConnectionUnixProcessID", bus))

    def bind(self):
        self.desktop.owned()
        roots = []
        names = self.bus.list_names()
        require(len(names) < 256, "unexpected-private-bus-size")
        for name in names:
            if not name.startswith(":") or self.owner(name) != self.desktop.process.pid:
                continue
            try:
                self.call(name, ROOT, ACCESSIBLE, "GetChildren")
            except self.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject",
                                             "org.freedesktop.DBus.Error.UnknownMethod",
                                             "org.freedesktop.DBus.Error.UnknownInterface"):
                    continue  # Another connection of this same Qt process need not export AT-SPI.
                raise
            roots.append((str(name), ROOT))
        require(len(roots) <= 1, "ambiguous-desktop-accessibility-owner")
        if not roots:
            return False
        self.root = roots[0]
        frames = []
        for bus, path in self.call(*self.root, ACCESSIBLE, "GetChildren"):
            node = self.node(str(bus) or self.root[0], str(path))
            if node.name == TITLE and node.visible:
                frames.append((node.bus, node.path))
        require(len(frames) <= 1, "ambiguous-native-desktop-frame")
        if not frames:
            return False
        self.frame = frames[0]
        return True

    def owned(self):
        self.desktop.owned()
        require(self.root and self.frame and self.frame[0] == self.root[0]
                and self.owner(self.root[0]) == self.desktop.process.pid, "desktop-accessibility-owner-changed")
        frames = {(str(bus) or self.root[0], str(path))
                  for bus, path in self.call(*self.root, ACCESSIBLE, "GetChildren")}
        require(self.frame in frames, "native-desktop-frame-replaced")
        node = self.node(*self.frame)
        require(node.name == TITLE and node.visible, "native-desktop-frame-not-visible")
        return node

    def node(self, bus, path):
        name = str(self.call(bus, path, PROPERTIES, "Get", ACCESSIBLE, "Name"))
        description = str(self.call(bus, path, PROPERTIES, "Get", ACCESSIBLE, "Description"))
        interfaces = frozenset(str(value).rsplit(".", 1)[-1]
                               for value in self.call(bus, path, ACCESSIBLE, "GetInterfaces"))
        states = sum(int(value) << (32 * index)
                     for index, value in enumerate(self.call(bus, path, ACCESSIBLE, "GetState")))
        rect = (0, 0, 0, 0)
        if "Component" in interfaces:
            rect = tuple(int(value) for value in self.call(bus, path, COMPONENT, "GetExtents", self.dbus.UInt32(0)))
        text = ""
        if "Text" in interfaces and states & SHOWING and states & VISIBLE:
            count = int(self.call(bus, path, PROPERTIES, "Get", "org.a11y.atspi.Text", "CharacterCount"))
            require(0 <= count <= 8192, "unexpected-visible-text-size")
            text = str(self.call(bus, path, "org.a11y.atspi.Text", "GetText", self.dbus.Int32(0), self.dbus.Int32(count)))
        require(len(name) <= 8192 and len(description) <= 8192, "unexpected-accessibility-field-size")
        return AccessibleNode(bus, path, name, description, text, states, interfaces, rect)

    def nodes(self):
        self.owned()
        pending, seen, result = [self.frame], set(), []
        deadline = time.monotonic() + 10
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            require(bus == self.root[0], "foreign-accessibility-child")
            seen.add((bus, path))
            require(len(seen) <= 1500 and time.monotonic() < deadline, "accessibility-traversal-bound")
            try:
                node = self.node(bus, path)
                children = self.call(bus, path, ACCESSIBLE, "GetChildren")
            except self.dbus.DBusException as error:
                if error.get_dbus_name() == "org.freedesktop.DBus.Error.UnknownObject":
                    return []  # A normal delegate update needs a new coherent snapshot.
                raise
            pending.extend((str(child[0]) or bus, str(child[1])) for child in children)
            if node.visible:
                result.append(node)
        return result

    def close(self):
        self.bus.close()


class Wayland:
    def __init__(self, private):
        self.private = private
        self.clients = []

    def listing(self):
        result = self.private.command(WLRCTL, "toplevel", "list")
        lines = result.stdout.decode("utf-8", "strict").splitlines()
        require(len(lines) <= 8 and all(": " in line for line in lines), "invalid-compositor-toplevel-list")
        return [tuple(line.split(": ", 1)) for line in lines]

    def owned(self):
        for client in self.clients:
            client.owned()
        expected = [(client.app_id, client.title) for client in self.clients]
        actual = self.listing()
        require(len(actual) == len(expected) and sorted(actual) == sorted(expected),
                "compositor-toplevel-owner-set-changed")

    def state(self, client, state):
        result = self.private.command(WLRCTL, "toplevel", "find", "app_id:" + client.app_id,
                                      "title:" + client.title, "state:" + state, allowed=(0, 1))
        return result.returncode == 0

    def focus(self, client):
        self.owned()
        self.private.command(WLRCTL, "toplevel", "focus", "app_id:" + client.app_id, "title:" + client.title)
        wait_for("native-focus-transition-timeout", lambda:
                 self.state(client, "active") and all(not self.state(other, "active")
                                                       for other in self.clients if other is not client))
        self.owned()

    def flags(self):
        self.owned()
        return {client.app_id: {flag: self.state(client, flag) for flag in ("active", "fullscreen", "minimized")}
                for client in self.clients}


class Desktop(Child):
    def __init__(self, private, host, children):
        home = fresh_home("/tmp/f052-home")
        env = private.gui_environment(home, desktop=True)
        env["GXDE_DSH_LAUNCH_URL"] = host.ready.pop("launchUrl")
        try:
            super().__init__([APP, "--chat"], env, home, private.space)
        finally:
            env.pop("GXDE_DSH_LAUNCH_URL", None)
        children.append(self)
        self.app_id, self.title = "gxde-aios-desktop", TITLE


class UI:
    def __init__(self, private, desktop, accessibility, wayland, ready, inputs):
        self.private, self.desktop, self.a11y, self.wm = private, desktop, accessibility, wayland
        self.ready, self.inputs = ready, inputs

    def focused_window(self):
        self.wm.owned()
        node = self.a11y.owned()
        require(self.wm.state(self.desktop, "active") and node.states & ACTIVE
                and not self.wm.state(self.desktop, "fullscreen"), "desktop-input-focus-unproven")

    @staticmethod
    def one(nodes, name):
        matches = [node for node in nodes if node.name == name]
        require(len(matches) <= 1, "ambiguous-visible-qt-control")
        return matches[0] if matches else None

    def find(self, name, enabled=False):
        def match():
            node = self.one(self.a11y.nodes(), name)
            return node if node and (node.enabled or not enabled) else None
        return wait_for("native-qt-control-not-ready", match, 20)

    def pointer_press(self, name):
        node = self.find(name, enabled=True)
        self.focused_window()
        frame = self.a11y.owned()
        # Wayland clients need not know their global position. Translate just the
        # Qt-local displacement using the real private compositor's window bounds.
        dbus = self.a11y.dbus
        bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
        try:
            service = "org.gxde.Portal"
            daemon = dbus.Interface(bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus", introspect=False), "org.freedesktop.DBus")
            owner = daemon.GetNameOwner(service, timeout=2)
            require(int(daemon.GetConnectionUnixProcessID(owner, timeout=2)) == self.private.wayland_pid,
                    "window-list-not-from-compositor")
            native = dbus.Interface(bus.get_object(owner, "/org/gxde/Portal", introspect=False), service)
            rows = [r for r in native.ListWindows(timeout=2) if (str(r[1]), str(r[2])) == (self.desktop.title, self.desktop.app_id)]
            require(len(rows) == 1, "desktop-geometry-ambiguous")
            wx, wy, width, height = map(int, rows[0][3:7])
        finally:
            bus.close()
        nx, ny, nw, nh = node.rect
        self.inputs.setdefault("hitGeometry", []).append({"rect": node.rect, "frame": frame.rect, "native": [wx, wy, width, height]})
        x, y = nx - frame.rect[0] + nw // 2, ny - frame.rect[1] + nh // 2
        require(0 <= x < width and 0 <= y < height and 0 < wx + x < 16384 and 0 < wy + y < 16384,
                "control-outside-native-window")
        # Single owned output. Clamp to its top-left, then move in logical pixels.
        self.private.command(WLRCTL, "pointer", "move", "-16384", "-16384")
        self.private.command(WLRCTL, "pointer", "move", str(wx + x), str(wy + y))
        self.focused_window()
        current = self.a11y.node(node.bus, node.path)
        require(current.visible and current.enabled and current.rect == node.rect and current.name == name,
                "control-moved-before-click")
        self.private.command(WLRCTL, "pointer", "click")
        self.inputs["pointerClicks"] = self.inputs.get("pointerClicks", 0) + 1
        return node

    def select_session(self):
        self.find("DSH 已连接")
        row_name = "打开会话：" + self.ready["titleB"]
        row = self.find(row_name, enabled=True)
        require(row.description.endswith(" · " + self.ready["sessionB"]), "prompt-destination-row-mismatch")
        self.pointer_press(row_name)
        self.inputs["sessionSelections"] += 1
        self.find("当前会话：" + self.ready["titleB"])
        def selected():
            current = self.one(self.a11y.nodes(), row_name)
            return current and current.description.endswith(" · " + self.ready["sessionB"]) and current.states & SELECTED
        wait_for("prompt-destination-not-selected", selected)

    def card(self, rejected=False):
        def ready():
            nodes = self.a11y.nodes()
            row = self.one(nodes, "打开会话：" + self.ready["titleB"])
            current = self.one(nodes, "当前会话：" + self.ready["titleB"])
            connected = self.one(nodes, "DSH 已连接")
            draft = self.one(nodes, "消息草稿")
            if not all((row, current, connected, draft)):
                return False
            require(row.description.endswith(" · " + self.ready["sessionB"]) and row.states & SELECTED,
                    "visible-session-binding-mismatch")
            require(not any(node.name == "当前会话：" + self.ready["titleA"] for node in nodes),
                    "wrong-current-session")
            if draft.text != "":
                return False
            prompt = " ".join(self.ready["promptB"].split())
            if not any(prompt in " ".join(value.split()) for node in nodes if node.name != "消息草稿"
                       for value in (node.name, node.text)):
                return False
            histories = [node for node in nodes if node.name == "版本历史"]
            if not histories:
                return False
            require(all(node.description.startswith(self.ready["sessionB"] + " · ") for node in histories),
                    "visible-message-session-mismatch")
            deny, allow = self.one(nodes, "拒绝"), self.one(nodes, "允许这一次")
            if not deny or not allow or not self.one(nodes, "需要你的许可") or not self.one(nodes, "工具：read"):
                return False
            if rejected:
                if not self.one(nodes, "已拒绝，未执行此操作") or deny.enabled or allow.enabled:
                    return False
            elif not deny.enabled or not allow.enabled or not all("Action" in node.interfaces for node in (deny, allow)):
                return False
            return {"sessionBound": True, "messageSessionBound": True, "connected": True,
                    "promptVisible": True, "draftEmpty": True, "approval": "rejected" if rejected else "pending",
                    "activeApprovalControls": not rejected}
        return wait_for("owned-visible-approval-card-timeout", ready, 20)


def assert_fresh(row):
    a, b = row["A"], row["B"]
    require(a["taskId"] is None and a["status"] == "idle" and a["resultMatches"] is None
            and (a["starts"], a["finishes"], a["cancels"]) == (0, 0, 0), "job-not-initially-idle")
    require(b["approvalId"] is None and all(b[key] == 0 for key in B_COUNTS if key != "cursor")
            and not b["ended"] and b["outcome"] is None, "approval-session-not-fresh")


def assert_running(a):
    require(bounded_string(a["taskId"]) and a["status"] == "running" and a["resultMatches"] is None
            and (a["starts"], a["finishes"], a["cancels"]) == (1, 0, 0), "original-job-not-running")


def pending(b):
    return (bounded_string(b["approvalId"]) and b["asks"] == 1 and b["decisions"] == 0 and b["reads"] == 0
            and b["userMessages"] == 1 and b["modelSteps"] == 1 and not b["ended"] and b["outcome"] is None)


def settled_view(wm, desktop, a11y, peer, fullscreen, active, enters, exits):
    def match():
        flags = wm.flags()
        foreground = peer.request("s")
        frame = a11y.owned()
        d, p = flags[desktop.app_id], flags[peer.app_id]
        if (d != {"active": active == "desktop", "fullscreen": False, "minimized": False}
                or p != {"active": active == "peer", "fullscreen": fullscreen, "minimized": False}
                or bool(frame.states & ACTIVE) != (active == "desktop")
                or foreground["active"] != (active == "peer") or foreground["fullscreen"] != fullscreen
                or foreground["enters"] != enters or foreground["exits"] != exits
                or not foreground["visible"] or foreground["frames"] < 1
                or foreground["width"] <= 0 or foreground["height"] <= 0
                or active == "peer" and not foreground["exposed"]):
            return False
        return {"compositor": flags, "peer": foreground, "desktopForeground": active == "desktop"}
    return wait_for("native-wayland-state-did-not-settle", match)


def run(report, children, accessibilities):
    private = PrivateSession()
    report["isolation"] = {"privatePidMountNet": True, "privateWayland": True, "privateBuses": True,
                           "compositorPid": private.wayland_pid, "fixtureReadOnly": True}
    wm = Wayland(private)
    require(wm.listing() == [], "private-scene-not-empty")
    host = Host(private, children)
    initial = host.ask("observe")
    assert_fresh(initial)
    desktop = Desktop(private, host, children)
    a11y = Accessibility(private, desktop)
    accessibilities.append(a11y)
    wait_for("native-qt-accessibility-not-ready", a11y.bind, 30)
    wm.clients = [desktop]
    wait_for("desktop-toplevel-not-ready", lambda: wm.listing() == [(desktop.app_id, desktop.title)], 20)
    wm.owned()
    peer = Foreground(private, children)
    wm.clients.append(peer)
    wait_for("foreground-toplevel-not-ready", lambda:
             sorted(wm.listing()) == sorted([(client.app_id, client.title) for client in wm.clients]))
    wm.focus(desktop)
    settled_view(wm, desktop, a11y, peer, False, "desktop", 0, 0)
    inputs = report["inputs"] = {"sessionSelections": 0, "hostPromptRequests": 0, "denials": 0, "pointerClicks": 0}
    ui = UI(private, desktop, a11y, wm, host.ready, inputs)
    running = host.ask("start")
    assert_running(running["A"])
    require(running["B"] == initial["B"], "starting-job-changed-approval-session")
    ui.select_session()
    host.ask("request")  # Real session/prompt setup, not a Qt composer submission or an approval decision.
    inputs["hostPromptRequests"] += 1
    ui.card()

    def awaiting_approval():
        row = host.ask("observe")
        require(row["A"] == running["A"], "prompt-changed-running-job")
        return row if pending(row["B"]) else None
    baseline = wait_for("native-read-approval-not-pending", awaiting_approval)
    report["desktop"] = {"pid": desktop.process.pid, "startTicks": desktop.identity[1],
                         "appId": desktop.app_id, "officialExecutable": True,
                         "accessibleWindow": hashlib.sha256("\0".join(a11y.frame).encode()).hexdigest()}
    report["foregroundPid"] = peer.process.pid

    def capture(name, expected, fullscreen, active, enters, exits, rejected=False):
        before = host.ask("observe")
        require(before == expected, "business-state-changed-before-observation")
        native = settled_view(wm, desktop, a11y, peer, fullscreen, active, enters, exits)
        card = ui.card(rejected=rejected)
        after = host.ask("observe")
        require(after == expected, "business-state-changed-during-observation")
        # SHOWING is an AT-SPI property, not proof that an occluded desktop is foreground.
        card["foregroundVisible"] = active == "desktop"
        report["stages"].append({"name": name, "A": after["A"], "B": after["B"], "native": native, "ui": card})
        return native

    normal = capture("pending-baseline", baseline, False, "desktop", 0, 0)
    wm.focus(peer)
    require(wm.state(peer, "active"), "foreground-focus-unproven-before-enter")
    peer.request("F")  # Intention only: capture waits for both Qt state and native protocol flags.
    entered = capture("fullscreen-entered", baseline, True, "peer", 1, 0)
    require(entered["peer"]["width"] * entered["peer"]["height"] > normal["peer"]["width"] * normal["peer"]["height"]
            and entered["peer"]["frames"] > normal["peer"]["frames"], "fullscreen-surface-did-not-render")
    wm.focus(desktop)
    capture("desktop-over-still-fullscreen-peer", baseline, True, "desktop", 1, 0)
    wm.focus(peer)
    capture("returned-to-fullscreen-peer", baseline, True, "peer", 1, 0)
    require(wm.state(peer, "active"), "foreground-focus-unproven-before-exit")
    peer.request("N")
    capture("fullscreen-exited", baseline, False, "peer", 1, 1)
    wm.focus(desktop)
    capture("desktop-restored", baseline, False, "desktop", 1, 1)

    completed = host.ask("finish")  # Release only the held harmless work; the host awaits native settlement.
    expected_a = dict(baseline["A"], status="completed", finishes=1, resultMatches=True)
    require(completed["A"] == expected_a and completed["B"] == baseline["B"],
            "natural-job-settlement-changed-authority-or-approval")
    capture("job-naturally-settled", completed, False, "desktop", 1, 1)
    ui.focused_window()
    ui.card()
    require(host.ask("observe") == completed, "business-state-changed-before-explicit-denial")
    denial = ui.find("拒绝", enabled=True)
    interface = "org.a11y.atspi.Action"
    count = int(a11y.call(denial.bus, denial.path, PROPERTIES, "Get", interface, "NActions"))
    require(0 <= count <= 32, "invalid-denial-action-count")
    presses = [a11y.dbus.Int32(i) for i in range(count) if str(a11y.call(denial.bus, denial.path,
               interface, "GetName", a11y.dbus.Int32(i))).casefold() in ("press", "click")]
    require(len(presses) == 1, "no-unique-denial-press")
    ui.focused_window()
    require(a11y.call(denial.bus, denial.path, interface, "DoAction", presses[0]), "qt-denial-action-refused")
    inputs["denials"] += 1

    def rejected():
        row = host.ask("observe")
        a, b, original = row["A"], row["B"], baseline["B"]
        require(a == completed["A"], "denial-changed-other-session-job")
        require(all(b[key] == original[key] for key in ("sessionId", "approvalId", "asks", "reads", "userMessages"))
                and original["modelSteps"] <= b["modelSteps"] <= original["modelSteps"] + 1,
                "denial-changed-another-request-or-resent-input")
        return row if (b["decisions"] == 1 and b["ended"] and b["outcome"] == "rejected"
                       and b["cursor"] > original["cursor"]) else None
    final = wait_for("explicit-native-denial-did-not-settle", rejected, 20)
    capture("explicit-qt-denial", final, False, "desktop", 1, 1, rejected=True)
    require(inputs["sessionSelections"] == inputs["hostPromptRequests"] == inputs["denials"] == 1,
            "business-control-used-more-than-once")
    report["assertions"] = {"sameRunningJobAtEveryTransition": True, "authorityUnchanged": True,
                            "oneStartNoCancel": True, "samePendingApprovalAndCursor": True,
                            "noDecisionReadOrResendDuringTransitions": True, "naturalResultMatches": True,
                            "onlyExplicitQtDenialChangedB": True, "readNeverRan": True}
    # All business assertions precede shutdown. No cleanup path submits a decision or releases work.
    peer.request("q")
    peer_code = peer.exited()
    desktop_code = desktop.stop()
    require(host.ask("observe") == final, "desktop-shutdown-changed-settled-business-state")
    require(host.ask("quit") == final, "host-shutdown-changed-settled-business-state")
    host_code = host.exited()
    report["shutdown"] = {"host": host_code, "foreground": peer_code, "desktop": desktop_code}
    report["ok"] = True


def write_result(report):
    data = (json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n").encode()
    require(len(data) <= 65536, "evidence-size-bound")
    directory = Path("/evidence")
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid(), "evidence-directory-not-owned")
    temporary, destination = directory / ".result.json", directory / "result.json"
    require(not destination.exists(), "single-run-evidence-already-exists")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
    temporary.replace(destination)


def main():
    os.umask(0o077)
    report = {"case": "F052-fullscreen-authority", "ok": False, "stages": []}
    children, accessibilities = [], []

    def interrupted(_signal, _frame):
        raise Failure("scene-deadline-or-interruption")
    for number in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM):
        signal.signal(number, interrupted)
    signal.alarm(180)
    try:
        run(report, children, accessibilities)
    except Failure as error:
        report["error"] = str(error)
    except Exception:
        # Exception text can contain native content, endpoints or typed text. Never serialize it.
        report["error"] = "scene-operation-failed"
    finally:
        signal.alarm(0)
        cleanup_ok = True
        for child in reversed(children):
            try:
                child.stop()
            except Exception:
                cleanup_ok = False
        for accessibility in accessibilities:
            try:
                accessibility.close()
            except Exception:
                cleanup_ok = False
        if not cleanup_ok:
            report["ok"] = False
            report["error"] = "bounded-cleanup-failed"
    try:
        write_result(report)
    except Exception:
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
