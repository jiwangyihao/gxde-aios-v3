#!/usr/bin/env python3
"""One cold shipping Qt window, two real authenticated hosts, and one private link cut."""
from __future__ import annotations

from contextlib import ExitStack
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess as sp
import sys
import threading
import time
from urllib.parse import urlsplit, urlunsplit


class Failure(AssertionError):
    """Messages are fixed diagnostic codes, never native output or endpoint data."""


def require(value, code):
    if not value:
        raise Failure(code)


def command(*args, data=None, timeout=6, allowed=(0,)):
    try:
        result = sp.run([str(arg) for arg in args], input=data, stdout=sp.PIPE,
                        stderr=sp.PIPE, timeout=timeout)
    except sp.TimeoutExpired:
        raise Failure("private-command-timeout") from None
    require(result.returncode in allowed, "private-command-failed")
    return result


def wait_for(code, predicate, timeout=16):
    deadline = time.monotonic() + timeout
    while True:
        result = predicate()
        if result:
            return result
        require(time.monotonic() < deadline, code)
        time.sleep(0.10)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_result(output, result):
    temporary = output / ".result.json"
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(output / "result.json")


def stop(child):
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=4)
        except sp.TimeoutExpired:
            child.kill()
            child.wait(timeout=4)
    return child.returncode if child is not None else None


class Gate:
    """Byte-transparent TCP forwarding; no HTTP parsing, response synthesis or replay.

    Every accepted and upstream socket is retained before use. Closing the gate
    atomically shuts all of them, while its listener rejects every new connection.
    A generation prevents a pre-cut worker from connecting after restoration.
    """

    def __init__(self, launch_url):
        endpoint = urlsplit(launch_url)
        require(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
                and endpoint.port and not endpoint.username and not endpoint.password,
                "controller-endpoint-not-private")
        self.target = ("127.0.0.1", endpoint.port)
        self.lock = threading.Lock()
        self.enabled, self.stopping, self.generation = True, False, 0
        self.sockets, self.workers = set(), set()
        self.accepted = self.blocked = self.upstreams = self.destroyed = 0
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(32)
        self.listener.settimeout(0.2)
        self.url = urlunsplit(endpoint._replace(netloc="127.0.0.1:" + str(self.listener.getsockname()[1])))
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    @staticmethod
    def _close(connection):
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        connection.close()

    def _accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                self.accepted += 1
                if not self.enabled or self.stopping:
                    self.blocked += 1
                    self._close(client)
                    continue
                self.sockets.add(client)
                worker = threading.Thread(target=self._forward,
                                          args=(client, self.generation), daemon=True)
                self.workers.add(worker)
                worker.start()

    def _forward(self, client, generation):
        upstream = None
        try:
            with self.lock:
                if not self.enabled or self.stopping or generation != self.generation:
                    return
                upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                upstream.settimeout(2)
                self.sockets.add(upstream)
            upstream.connect(self.target)
            with self.lock:
                if not self.enabled or self.stopping or generation != self.generation:
                    return
                self.upstreams += 1
            client.settimeout(2)
            while True:
                readable, _, _ = select.select([client, upstream], [], [], 0.2)
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    (upstream if source is client else client).sendall(data)
        except (OSError, ValueError):
            # Socket destruction is the intentional interruption, not a protocol response.
            pass
        finally:
            with self.lock:
                for connection in (client, upstream):
                    if connection is not None:
                        self.sockets.discard(connection)
                        self._close(connection)
                self.workers.discard(threading.current_thread())

    def online(self, enabled):
        with self.lock:
            require(not self.stopping, "gate-already-stopped")
            self.enabled = enabled
            self.generation += 1
            if not enabled:
                self.destroyed += len(self.sockets)
                for connection in self.sockets:
                    self._close(connection)
                self.sockets.clear()
        return self.snapshot()

    def snapshot(self):
        with self.lock:
            return {"online": self.enabled, "accepted": self.accepted,
                    "blocked": self.blocked, "upstreams": self.upstreams,
                    "destroyedSockets": self.destroyed, "liveSockets": len(self.sockets)}

    def close(self):
        self.online(False)
        with self.lock:
            self.stopping = True
            self._close(self.listener)
            workers = list(self.workers)
        self.thread.join(timeout=3)
        for worker in workers:
            worker.join(timeout=3)
        require(not self.thread.is_alive() and not any(w.is_alive() for w in workers),
                "gate-worker-shutdown-failed")
        self.url = ""


COUNTERS = ("userMessages", "asks", "decisions", "reads", "modelSteps", "cursor")
OBSERVATION = {"ok", "sessionId", "ended", "outcome", *COUNTERS}
READY = {"ready", "launchUrl", "sessionId", "title", "prompt"}


class Controller:
    def __init__(self, home, *args, script="host.mjs"):
        require(home.is_dir() and not any(home.iterdir()), "controller-home-not-fresh")
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), M9_TEST_HOME=str(home),
                   DSH_HOME=str(home / "dsh"), DSH_AGENTS_HOME=str(home / "agents"),
                   GXDE_CHAT_HOST_FIXTURE="/tmp/fixtures/gxde-aios-plugins")
        for key, suffix in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                            ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                            ("XDG_RUNTIME_DIR", "run")):
            env[key] = str(home / suffix)
        self.process = sp.Popen([os.environ["CHAT_HOST_NODE"],
                                 Path(__file__).with_name(script), str(home), *args],
                                cwd=home, env=env, stdin=sp.PIPE,
                                stdout=sp.PIPE, stderr=sp.DEVNULL)
        self.buffer = bytearray()
        self.ready = None
        self.cursor = 0

    def receive(self, timeout):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            require(select.select([self.process.stdout], [], [],
                                  max(0, deadline - time.monotonic()))[0], "controller-reply-timeout")
            chunk = os.read(self.process.stdout.fileno(), 8192)
            require(chunk and len(self.buffer) + len(chunk) <= 65536, "invalid-controller-reply")
            self.buffer.extend(chunk)
        line, _, remainder = self.buffer.partition(b"\n")
        self.buffer = bytearray(remainder)
        try:
            return json.loads(line)
        except (ValueError, UnicodeError):
            raise Failure("invalid-controller-json") from None

    def start(self):
        ready = self.receive(40)
        require(isinstance(ready, dict) and set(ready) == READY and ready["ready"] is True
                and all(isinstance(ready[key], str) and ready[key]
                        for key in READY - {"ready"}), "invalid-controller-readiness")
        endpoint = urlsplit(ready["launchUrl"])
        require(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
                and endpoint.port and not endpoint.username and not endpoint.password,
                "controller-endpoint-not-private")
        self.ready = ready
        return ready

    def ask(self, op):
        require(op in ("observe", "quit") and self.process.poll() is None,
                "controller-not-running")
        self.process.stdin.write((json.dumps({"op": op}) + "\n").encode())
        self.process.stdin.flush()
        row = self.receive(15 if op == "quit" else 8)
        require(isinstance(row, dict) and set(row) == OBSERVATION and row["ok"] is True
                and row["sessionId"] == self.ready["sessionId"]
                and all(type(row[key]) is int and row[key] >= 0 for key in COUNTERS)
                and type(row["ended"]) is bool and row["outcome"] in (None, "rejected"),
                "invalid-native-observation")
        require(row["cursor"] >= self.cursor, "native-cursor-regressed")
        self.cursor = row["cursor"]
        require(row["reads"] == 0, "synthetic-read-executed")
        require(row["userMessages"] <= 1 and row["asks"] <= 1 and row["decisions"] <= 1,
                "duplicate-prompt-or-approval")
        return row

    def quit(self):
        row = self.ask("quit")
        try:
            code = self.process.wait(timeout=12)
        except sp.TimeoutExpired:
            raise Failure("controller-quit-timeout") from None
        require(code == 0, "controller-nonzero-exit")
        self.ready["launchUrl"] = ""
        return row, code


def public_row(row):
    return {key: row[key] for key in (*COUNTERS, "ended", "outcome")}


def assert_native(row, state):
    expected = {"fresh": (0, 0, 0, 0, False, None),
                "pending": (1, 1, 0, 1, False, None),
                "rejected": (1, 1, 1, 2, True, "rejected")}[state]
    actual = tuple(row[key] for key in ("userMessages", "asks", "decisions", "modelSteps", "ended", "outcome"))
    require(actual == expected and row["reads"] == 0, "native-state-mismatch")


class Window:
    def __init__(self, home, report):
        from window_turn.ui import ReadOnlyAccessibility
        from settings_keyboard_x11 import SettingsAccessibility
        self.a11y = ReadOnlyAccessibility()
        self.settings_a11y = SettingsAccessibility()
        self.settings_a11y.title = "工作台设置"
        self.settings_xid = None
        self.launch_role = None
        self.report = report
        self.process = None
        self.xid = None
        self.identity = None
        self.selected = 0
        self.home = home
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), M9_TEST_HOME=str(home))
        for key, suffix in (("DSH_HOME", "dsh"), ("DSH_AGENTS_HOME", "agents"),
                            ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                            ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                            ("XDG_RUNTIME_DIR", "run")):
            env[key] = str(home / suffix)
            Path(env[key]).mkdir(mode=0o700)
        self.env = env

    def start(self):
        self.process = sp.Popen(["/tmp/app/gxde-aios-desktop", "--chat"], cwd=self.home,
                                env=self.env, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.identity = self.process_identity()
        def mapped():
            self.alive()
            result = command("xdotool", "search", "--all", "--onlyvisible", "--pid", self.process.pid,
                             "--name", "^小埃同学$", allowed=(0, 1))
            windows = result.stdout.split()
            require(len(windows) <= 1, "duplicate-workbench-window")
            return int(windows[0]) if windows else None
        self.xid = wait_for("cold-workbench-not-visible", mapped, 24)
        command("xdotool", "windowactivate", "--sync", self.xid)
        self.key("alt+F10")
        self.find("连接 DSH")
        self.same_window()
        self.report["desktop"] = {"pid": self.process.pid, "xid": self.xid,
                                  "coldProfile": True, "argv": ["--chat"]}

    def process_identity(self):
        try:
            root = Path("/proc") / str(self.process.pid)
            require((root / "exe").samefile("/tmp/app/gxde-aios-desktop"), "wrong-desktop-executable")
            return (self.process.pid, (root / "stat").read_text().rsplit(") ", 1)[1].split()[19])
        except (FileNotFoundError, ProcessLookupError):
            raise Failure("desktop-process-missing") from None

    def alive(self):
        require(self.process.poll() is None, "desktop-exited-during-case")

    def same_window(self):
        self.alive()
        require(self.process_identity() == self.identity and
                int(command("xdotool", "getwindowpid", self.xid).stdout) == self.process.pid,
                "desktop-owner-changed")
        windows = command("xdotool", "search", "--all", "--onlyvisible", "--pid", self.process.pid,
                          "--name", "^小埃同学$", allowed=(0, 1)).stdout.split()
        require({int(value) for value in windows} == {self.xid}, "workbench-window-replaced")
        active = int(command("xdotool", "getactivewindow").stdout)
        require(int(command("xdotool", "getwindowpid", active).stdout) == self.process.pid,
                "input-focus-outside-owned-desktop")
        if self.settings_xid is not None:
            require(active == self.settings_xid, "input-focus-outside-owned-settings")

    def native_settings(self):
        result = command("xdotool", "search", "--all", "--onlyvisible", "--pid", self.process.pid,
                         "--name", "^工作台设置$", allowed=(0, 1))
        windows = result.stdout.split()
        require(len(windows) <= 1, "duplicate-settings-window")
        return int(windows[0]) if windows else None

    def settings_bounds(self):
        require(self.settings_xid is not None and self.native_settings() == self.settings_xid,
                "owned-settings-window-missing")
        require(int(command("xdotool", "getwindowpid", self.settings_xid).stdout) == self.process.pid,
                "settings-owner-changed")
        transient = re.search(rb"0x[0-9a-fA-F]+",
                              command("xprop", "-id", self.settings_xid, "WM_TRANSIENT_FOR").stdout)
        require(transient and int(transient[0], 16) == self.xid, "settings-not-transient-to-workbench")
        info = command("xwininfo", "-id", self.settings_xid).stdout.decode()
        values = [re.search(r"^\s*" + key + r":\s*(-?\d+)", info, re.M) for key in
                  ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height")]
        require(all(values), "settings-native-bounds-missing")
        return tuple(int(value[1]) for value in values)

    @staticmethod
    def contained(node, bounds):
        x, y, width, height = node.rect
        left, top, outer_width, outer_height = bounds
        return (width > 0 and height > 0 and left <= x and top <= y
                and x + width <= left + outer_width and y + height <= top + outer_height)

    def launch_field(self):
        # Qt protects this password editor by redacting its AT-SPI name. Use
        # the existing settings test's editable roles, scoped to the actual
        # engine section and native transient window, not an unnamed fallback.
        heading = wait_for("engine heading", lambda: next((n for n in self.nodes(role="heading") if n.name == "引擎连接"), None))
        connect = self.find("连接")
        def match():
            bounds = self.settings_bounds()
            groups = [node for node in self.settings_a11y.nodes(self.process.pid, role="list item")
                      if node.visible and self.contained(node, bounds) and node.states & (1 << 23)]
            require(len(groups) == 1 and groups[0].name == "引擎连接", "wrong-settings-section")
            fields = [(role, node) for role in ("password text", "entry", "text")
                      for node in self.settings_a11y.nodes(self.process.pid, role=role)
                      if node.visible and node.enabled and node.states & (1 << 7)
                      and self.contained(node, bounds)
                      and heading.rect[1] + heading.rect[3] <= node.rect[1]
                      and node.rect[1] + node.rect[3] <= connect.rect[1]]
            require(len(fields) <= 1, "ambiguous-engine-launch-editor")
            if not fields:
                return None
            self.launch_role, field = fields[0]
            require(field.name in ("", "DSH 启动链接"), "unexpected-launch-editor-name")
            return field
        return wait_for("protected-launch-editor-not-visible", match)

    def nodes(self, **kwargs):
        self.alive()
        if self.settings_xid is not None:
            bounds = self.settings_bounds()
            return [node for node in self.settings_a11y.nodes(self.process.pid, **kwargs)
                    if node.visible and self.contained(node, bounds)]
        return [node for node in self.a11y.nodes(self.process.pid, **kwargs) if node.visible]

    def find(self, name, *, enabled=False):
        if name == "DSH 启动链接":
            return self.launch_field()
        def match():
            nodes = [node for node in self.nodes() if node.name == name
                     and (not enabled or node.enabled)]
            require(len(nodes) <= 1, "ambiguous-visible-control")
            return nodes[0] if nodes else None
        return wait_for("visible-control-not-found", match)

    def click(self, name, *, enabled=True):
        node = self.find(name, enabled=enabled)
        self.same_window()
        x, y, width, height = node.rect
        self.report["physicalInputs"] += 1
        command("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)

    def key(self, keys):
        self.same_window()
        self.report["physicalInputs"] += 1
        command("xdotool", "key", "--clearmodifiers", keys)

    def type(self, name, text, *, secret=False):
        self.click(name)
        self.key("ctrl+a")
        if secret:
            require(self.settings_xid is not None and self.launch_field().states & (1 << 12),
                    "launch-editor-not-focused-before-typing")
        self.report["physicalInputs"] += 1
        # Credentials are stdin only, never argv, logs, receipts, clipboard or disk.
        command("xdotool", "type", "--clearmodifiers", "--delay", 1, "--file", "-",
                data=text.encode(), timeout=12)
        if not secret:
            wait_for("typed-draft-not-visible", lambda: self.find(name).text == text)

    def settings(self, *, connection=False):
        require(self.settings_xid is None and self.native_settings() is None, "settings-already-open")
        if connection:
            openers = [node for node in self.nodes() if node.name in ("连接 DSH", "DSH 已连接")
                       and node.enabled and "Action" in node.interfaces]
            require(len(openers) == 1, "connection-settings-opener-not-unique")
            self.click(openers[0].name)
        else:
            self.key("ctrl+comma")
        self.settings_xid = wait_for("settings-native-window-not-visible", self.native_settings)
        wait_for("settings-native-window-not-focused", lambda:
                 int(command("xdotool", "getactivewindow").stdout) == self.settings_xid)
        self.same_window()
        field = self.find("DSH 启动链接")
        self.report.setdefault("connectionControls", []).append({
            "opener": "connection-button" if connection else "preferences-shortcut",
            "nativeTransientOwned": True, "nativeWindowFocused": True,
            "engineSectionSelected": True, "editorRole": self.launch_role,
            "editorInsideSettings": True, "editorNameRedacted": not field.name})

    def dismiss_settings(self):
        self.key("Escape")
        wait_for("settings-did-not-close", lambda: self.native_settings() is None)
        self.settings_xid = None
        wait_for("workbench-focus-not-restored", lambda:
                 int(command("xdotool", "getactivewindow").stdout) == self.xid)
        self.same_window()

    def login(self, link, *, add=False):
        self.settings(connection=True)
        if add:
            self.click("添加聊天宿主")
            self.selected = 1
            require(self.find("DSH 启动链接").text == "" and not self.find("连接").enabled,
                    "new-owner-login-not-empty")
        self.type("DSH 启动链接", link, secret=True)
        self.click("连接")
        wait_for("launch-link-not-cleared", lambda:
                 self.find("DSH 启动链接").text == "" and not self.find("连接").enabled
                 and not any(node.name == "正在连接 DSH" for node in self.nodes()))
        self.dismiss_settings()
        self.find("DSH 已连接")

    def choose(self, spec):
        self.click("打开会话：" + spec["title"])
        self.find("当前会话：" + spec["title"])
        require(self.find("消息草稿").text == "", "fresh-session-draft-not-empty")

    def switch(self, index):
        require(index in (0, 1), "invalid-host-index")
        self.find("聊天宿主")
        boxes = [node for node in self.nodes(role="combo box") if node.name == "聊天宿主"]
        require(len(boxes) == 1, "host-selector-not-native-combobox")
        self.click("聊天宿主")
        labels = ["桌面宿主", "聊天宿主 2"]
        def choices():
            rows = sorted((node for node in self.nodes(role="list item") if node.name in labels),
                          key=lambda node: node.rect[1])
            return rows if len(rows) == 2 else None
        rows = wait_for("host-combobox-choices-not-visible", choices)
        require([node.name for node in rows] == labels
                and [bool(node.states & (1 << 23)) for node in rows] == [self.selected == 0, self.selected == 1],
                "host-combobox-order-or-selection-mismatch")
        self.key("Home")
        if index:
            self.key("Down")
        self.key("Return")
        wait_for("host-combobox-did-not-close", lambda: not any(
            node.name in labels for node in self.nodes(role="list item")))
        self.selected = index
        self.same_window()

    def visible_state(self, spec, other, draft, state):
        self.find("当前会话：" + spec["title"])
        self.find("消息草稿")
        def ready():
            nodes = self.nodes()
            editors = [node for node in nodes if node.name == "消息草稿"]
            if len(editors) != 1 or editors[0].text != draft:
                return False
            texts = [" ".join(text.split()) for node in nodes if node.name != "消息草稿"
                     for text in (node.name, node.text) if text]
            if not any(" ".join(spec["prompt"].split()) in text for text in texts):
                return False
            require(not any(" ".join(other["prompt"].split()) in text for text in texts)
                    and not any(node.name in ("当前会话：" + other["title"], "打开会话：" + other["title"])
                                for node in nodes), "foreign-host-history-visible")
            deny = [node for node in nodes if node.name == "拒绝"]
            allow = [node for node in nodes if node.name == "允许这一次"]
            if state in ("pending", "offline"):
                if not all(any(node.name == label for node in nodes) for label in ("需要你的许可", "工具：read")):
                    return False
                if len(deny) != 1 or len(allow) != 1 or any(
                        node.enabled != (state == "pending") for node in deny + allow):
                    return False
            elif not any(node.name == "已拒绝，未执行此操作" for node in nodes) or any(node.enabled for node in deny):
                return False
            row_name = "打开会话：" + spec["title"]
            if not any(node.name == row_name for node in nodes):
                return False
            bindings = self.a11y.descriptions(self.process.pid, {row_name})
            return bool(bindings and all(spec["sessionId"] in row["description"] for row in bindings))
        wait_for("owned-draft-approval-history-not-visible", ready, 24)
        self.same_window()
        return {"ownedSessionRow": True, "ownedPromptVisible": True, "foreignHistoryAbsent": True,
                "originalDraft": True, "approval": state, "samePidWindow": True}

    def quit(self):
        self.same_window()
        require(int(command("xdotool", "getactivewindow").stdout) == self.xid,
                "workbench-not-active-for-cold-exit")
        self.key("alt+F4")
        try:
            code = self.process.wait(timeout=12)
        except sp.TimeoutExpired:
            raise Failure("cold-ui-did-not-exit") from None
        require(code == 0, "cold-ui-nonzero-exit")
        return code


def runtime_witness(window):
    mappings = []
    for line in Path(f"/proc/{window.process.pid}/maps").read_text().splitlines():
        fields = line.split(None, 5)
        if len(fields) == 6 and "x" in fields[1] and fields[5].startswith("/"):
            mappings.append(Path(fields[5]))
    require(any(path.name == "libQt6Core.so.6.8.2" for path in mappings), "wrong-qt-runtime-version")
    sdk = [path for path in mappings if path.is_relative_to("/tmp/sdk")]
    require(any(path.name == "libgxde_style_plugin.so" for path in sdk)
            and any(path.name.startswith("libgxde-bernese-qt6.so") for path in sdk), "shipping-sdk-not-mapped")
    return {"qtVersion": "6.8.2", "genuineStyleMapped": True, "berneseMapped": True,
            "appSha256": digest("/tmp/app/gxde-aios-desktop"),
            "runtimeSha256": digest("/tmp/host/gxde-host-runtime.json"),
            "sdkSha256": digest("/tmp/sdk/share/gxtk7/sdk-manifest.json")}


def isolated_case():
    output = Path("/tmp/artifacts")
    report = {"case": "chat-host-session-scope", "status": "failed", "stage": "isolation",
              "physicalInputs": 0, "stages": [], "cleanup": {}}
    controllers, window, gate = [], None, None
    code = 1
    try:
        own = {name: os.readlink("/proc/self/ns/" + name) for name in ("net", "mnt", "pid")}
        require(all(own[name] != os.environ["CHAT_OUTER_" + name.upper()] for name in own)
                and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
                "private-namespaces-required")
        require({name for _, name in socket.if_nameindex()} == {"lo"}, "network-not-loopback-only")
        require("VERSION_CODENAME=trixie" in Path("/etc/os-release").read_text(), "trixie-sysroot-required")
        require(command(os.environ["CHAT_HOST_NODE"], "--version").stdout.strip() == b"v24.12.0",
                "node-24-12-required")
        report["isolation"] = {"privatePidMountNetwork": True, "loopbackOnly": True,
                               "freshHomes": True, "privateDisplayAndBus": False}
        sys.path.insert(0, "/tmp/product/gxde-aios-desktop/tests")
        from attachments.desktop import _private_environment
        from attachments.verify import boot_display
        work = Path("/tmp/work")
        with ExitStack() as display:
            boot_display(display, work, isolated_socket_dir=True)
            _private_environment(work)
            report["isolation"]["privateDisplayAndBus"] = True
            try:
                report["stage"] = "controllers"
                specs = []
                for lane in ("A", "B"):
                    home = work / ("controller-" + lane)
                    home.mkdir(mode=0o700)
                    controller = Controller(home, lane)
                    controllers.append(controller)
                    specs.append(controller.start())
                require(controllers[0].process.pid != controllers[1].process.pid
                        and all(specs[0][key] != specs[1][key]
                                for key in ("sessionId", "title", "prompt")), "controllers-not-independent")
                gate = Gate(specs[0]["launchUrl"])
                links = [gate.url, specs[1]["launchUrl"]]
                drafts = ["Unsent cedar note for the first conversation.",
                          "Unsent amber note for the second conversation."]

                def observe():
                    return [controller.ask("observe") for controller in controllers]

                def record(stage, rows, visible=None):
                    report["stage"] = stage
                    entry = {"stage": stage, "native": [public_row(row) for row in rows]}
                    if visible is not None:
                        entry["visible"] = visible
                    entry["gate"] = gate.snapshot()
                    report["stages"].append(entry)

                def unchanged(before, stage):
                    # A bounded quiet window catches delayed submissions, not just a single snapshot.
                    deadline = time.monotonic() + 1.2
                    while True:
                        rows = observe()
                        require(rows == before, "navigation-produced-native-effects")
                        if time.monotonic() >= deadline:
                            record(stage, rows)
                            return rows
                        time.sleep(0.15)

                initial = observe()
                for row in initial:
                    assert_native(row, "fresh")
                home = work / "desktop-home"
                home.mkdir(mode=0o700)
                window = Window(home, report)
                report["stage"] = "cold-ui"
                window.start()
                report["runtime"] = runtime_witness(window)
                record("cold-start", initial)
                for index in (0, 1):
                    report["stage"] = "connect-owner-" + str(index)
                    window.login(links[index], add=bool(index))
                    window.choose(specs[index])
                    unchanged(observe(), "owner-connected-" + str(index))
                    before = observe()
                    assert_native(before[index], "fresh")
                    window.type("消息草稿", specs[index]["prompt"])
                    window.click("发送")
                    def pending():
                        rows = observe()
                        return rows if rows[index]["asks"] == 1 else None
                    rows = wait_for("native-read-approval-not-pending", pending, 24)
                    assert_native(rows[index], "pending")
                    window.type("消息草稿", drafts[index])
                    visible = window.visible_state(specs[index], specs[1-index], drafts[index], "pending")
                    record("owner-pending-" + str(index), rows, visible)
                pending_rows = observe()
                for row in pending_rows:
                    assert_native(row, "pending")

                report["stage"] = "switching-with-two-pending"
                for index in (0, 1, 0):
                    window.switch(index)
                    visible = window.visible_state(specs[index], specs[1-index], drafts[index], "pending")
                    unchanged(pending_rows, "switch-only-" + str(index))
                    window.settings()
                    window.dismiss_settings()
                    unchanged(pending_rows, "settings-only-" + str(index))
                    record("owned-pending-" + str(index), observe(), visible)

                report["stage"] = "interrupt-first-transport"
                prior = gate.snapshot()
                require(prior["upstreams"] > 0 and prior["liveSockets"] > 0, "first-link-was-not-live")
                closed = gate.online(False)
                require(not closed["online"] and closed["liveSockets"] == 0
                        and closed["destroyedSockets"] > prior["destroyedSockets"], "first-link-not-cut")
                visible = window.visible_state(specs[0], specs[1], drafts[0], "offline")
                wait_for("reconnect-not-blocked", lambda: gate.snapshot()["blocked"] > prior["blocked"], 24)
                unchanged(pending_rows, "first-link-offline")
                record("first-link-offline-visible", observe(), visible)

                report["stage"] = "refuse-second-while-first-offline"
                window.switch(1)
                window.visible_state(specs[1], specs[0], drafts[1], "pending")
                unchanged(pending_rows, "offline-switch-only")
                window.click("拒绝")
                def second_ended():
                    rows = observe()
                    require(rows[0] == pending_rows[0], "offline-first-host-mutated")
                    return rows if rows[1]["ended"] else None
                rows = wait_for("second-refusal-not-terminal", second_ended, 24)
                assert_native(rows[1], "rejected")
                require(not gate.snapshot()["online"] and gate.snapshot()["liveSockets"] == 0
                        and gate.snapshot()["upstreams"] == closed["upstreams"], "first-link-reopened-early")
                visible = window.visible_state(specs[1], specs[0], drafts[1], "rejected")
                record("second-refused-while-first-offline", rows, visible)
                window.switch(0)
                window.visible_state(specs[0], specs[1], drafts[0], "offline")
                unchanged(rows, "return-to-offline-owner")

                report["stage"] = "restore-first-transport"
                gate.online(True)
                visible = window.visible_state(specs[0], specs[1], drafts[0], "pending")
                recovered = observe()
                for index, state in enumerate(("pending", "rejected")):
                    assert_native(recovered[index], state)
                    require(recovered[index] == rows[index], "reconnect-replayed-native-work")
                record("first-pending-recovered", recovered, visible)
                window.switch(1)
                visible = window.visible_state(specs[1], specs[0], drafts[1], "rejected")
                unchanged(recovered, "second-draft-and-refusal-retained")
                record("second-retained", observe(), visible)
                window.switch(0)
                window.visible_state(specs[0], specs[1], drafts[0], "pending")
                unchanged(recovered, "restored-switch-only")
                window.click("拒绝")
                def first_ended():
                    rows = observe()
                    return rows if rows[0]["ended"] else None
                final = wait_for("first-refusal-not-terminal", first_ended, 24)
                for row in final:
                    assert_native(row, "rejected")
                visible = window.visible_state(specs[0], specs[1], drafts[0], "rejected")
                record("both-refused", final, visible)
                for index in (1, 0):
                    window.switch(index)
                    window.visible_state(specs[index], specs[1-index], drafts[index], "rejected")
                unchanged(final, "terminal-switches-have-no-effects")
                report["stage"] = "cold-ui-exit"
                report["cleanup"]["desktopExit"] = window.quit()
                after_exit = observe()
                require(after_exit == final, "ui-exit-produced-native-effects")
                record("cold-ui-exited", after_exit)
                report["stage"] = "controller-exits"
                for controller in controllers:
                    row, exit_code = controller.quit()
                    assert_native(row, "rejected")
                    report["cleanup"].setdefault("controllerExits", []).append(exit_code)
                report.update(status="passed", stage="complete")
                code = 0
            finally:
                if window is not None:
                    report["cleanup"]["desktopRawExit"] = stop(window.process)
                    window.a11y.close()
                    window.settings_a11y.close()
                for controller in controllers:
                    if controller.process.poll() is None:
                        try:
                            if controller.ready:
                                controller.quit()
                        except Exception:
                            pass
                    report["cleanup"].setdefault("controllerRawExits", []).append(stop(controller.process))
                if gate is not None:
                    gate.close()
    except BaseException as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__,
                           "code": str(error) if isinstance(error, Failure) else "private-stage-failed"}
        code = 1
    report["exit"] = code
    write_result(output, report)
    return code


def launch(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cold-reconnect", action="store_true",
                        help="Run three installed clients against two sessions on one retained DSH Host")
    for field in ("app", "runtime", "sdk", "sysroot", "artifacts"):
        parser.add_argument("--" + field, required=True, type=Path)
    parser.add_argument("--node", default="/tmp/host/node_modules/node/bin/node", type=Path,
                        help="Absolute Node 24.12.0 path in isolation (default: packaged runtime Node)")
    args = parser.parse_args(argv)
    output = args.artifacts.resolve()
    require(output.is_dir() and not any(output.iterdir()), "artifacts-must-be-an-empty-existing-directory")
    require(output.stat().st_uid == os.getuid(), "artifacts-not-owned")
    scenario = "cold-session-reconnect" if args.cold_reconnect else "chat-host-session-scope"
    report = {"case": scenario, "status": "failed", "stage": "launcher-preflight"}
    raw_exit, exit_code, child = None, 1, None
    try:
        app, runtime, sdk, root = [path.resolve(strict=True) for path in
                                   (args.app, args.runtime, args.sdk, args.sysroot)]
        source = Path(__file__).resolve().parents[3]
        require(app.is_file() and os.access(app, os.X_OK), "shipping-app-not-executable")
        require(root != Path("/") and root.is_dir() and args.node.is_absolute()
                and ".." not in args.node.parts, "invalid-isolated-sysroot-or-node")
        node_file = (runtime / args.node.relative_to("/tmp/host") if args.node.is_relative_to("/tmp/host")
                     else root / str(args.node).lstrip("/"))
        require(node_file.is_file(), "node-missing-from-isolated-filesystem")
        require((runtime / "gxde-host-runtime.json").is_file()
                and (runtime / "package.json").is_file() and (runtime / "node_modules").is_dir()
                and (runtime / "packages").is_dir()
                and (sdk / "share/gxtk7/sdk-manifest.json").is_file(), "runtime-or-sdk-incomplete")
        require((source / "gxde-aios-desktop/tests/chat_hosts/host.mjs").is_file()
                and all((source / "gxde-aios-plugins" / part).is_dir() for part in ("scripts", "test")),
                "current-checkout-fixture-missing")
        args_list = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--cap-drop", "ALL",
                     "--clearenv", "--ro-bind", str(root), "/", "--proc", "/proc", "--dev", "/dev",
                     "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/dev/shm",
                     "--ro-bind", str(source), "/tmp/product", "--ro-bind", str(app), "/tmp/app/gxde-aios-desktop",
                     "--ro-bind", str(runtime), "/tmp/host", "--ro-bind", str(sdk), "/tmp/sdk",
                     "--tmpfs", "/tmp/fixtures/gxde-aios-plugins", "--bind", str(output), "/tmp/artifacts"]
        for part in ("node_modules", "packages", "package.json", "gxde-host-runtime.json"):
            args_list += ["--ro-bind", str(runtime / part), "/tmp/fixtures/gxde-aios-plugins/" + part]
        for part in ("scripts", "test"):
            args_list += ["--ro-bind", str(source / "gxde-aios-plugins" / part),
                          "/tmp/fixtures/gxde-aios-plugins/" + part]
        args_list += ["--remount-ro", "/tmp/fixtures/gxde-aios-plugins"]
        for directory in ("/tmp/work", "/tmp/work/driver-home", "/tmp/work/runtime", "/tmp/work/tmp"):
            args_list += ["--dir", directory]
        env = {"PATH": str(args.node.parent) + ":/usr/bin:/bin:/usr/sbin:/sbin",
               "HOME": "/tmp/work/driver-home", "USERPROFILE": "/tmp/work/driver-home",
               "M9_TEST_HOME": "/tmp/work/driver-home", "TMPDIR": "/tmp/work/tmp",
               "XDG_RUNTIME_DIR": "/tmp/work/runtime", "LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8",
               "QT_SCALE_FACTOR": "1", "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software",
               "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1", "GTK_USE_PORTAL": "0",
               "QML_IMPORT_PATH": "/tmp/sdk/lib/qt6/qml", "LD_LIBRARY_PATH": "/tmp/sdk/lib",
               "GXDE_DSH_NODE": str(args.node), "GXDE_DSH_CLI": "/tmp/host/node_modules/@deepseek-ai/dsh/lib/bin.js",
               "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true", "PYTHONDONTWRITEBYTECODE": "1",
               "NO_PROXY": "localhost,127.0.0.1", "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/tmp/no-system-bus",
               "CHAT_HOST_NODE": str(args.node)}
        for name in ("net", "mnt", "pid"):
            env["CHAT_OUTER_" + name.upper()] = os.readlink("/proc/self/ns/" + name)
        for key, value in env.items():
            args_list += ["--setenv", key, value]
        args_list += ["--chdir", "/tmp/work", "--", "/usr/bin/dbus-run-session", "--", "/usr/bin/python3", "-B",
                      "/tmp/product/gxde-aios-desktop/tests/chat_hosts/" +
                      ("cold_reconnect.py" if args.cold_reconnect else "desktop.py"), "--inside"]
        report["stage"] = "isolated-run"
        child = sp.Popen(args_list, stdout=sp.DEVNULL, stderr=sp.DEVNULL, start_new_session=True)
        try:
            raw_exit = child.wait(timeout=300)
            exit_code = raw_exit if raw_exit >= 0 else 128 - raw_exit
        except sp.TimeoutExpired:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                raw_exit = child.wait(timeout=6)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                raw_exit = child.wait(timeout=6)
            exit_code = 124
            report["error"] = {"code": "isolated-case-deadline"}
        result_path = output / "result.json"
        if result_path.is_file():
            report = json.loads(result_path.read_bytes())
        else:
            report.setdefault("error", {"code": "isolated-case-no-receipt"})
        if exit_code == 124:
            report.update(status="failed", error={"code": "isolated-case-deadline"})
        cleanup = report.get("cleanup", {})
        require(exit_code != 0 or (report.get("status") == "passed" and cleanup.get("desktopExit") == 0
                and cleanup.get("controllerExits") == ([0] if args.cold_reconnect else [0, 0])
                and (not args.cold_reconnect or cleanup.get("desktopExits") == [0, 0, 0])),
                "incomplete-success-receipt")
    except (Exception, KeyboardInterrupt) as error:
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                raw_exit = child.wait(timeout=6)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                raw_exit = child.wait(timeout=6)
        report.update(status="failed", error={"type": type(error).__name__,
                      "code": str(error) if isinstance(error, Failure) else "launcher-failed"})
        exit_code = 130 if isinstance(error, KeyboardInterrupt) else 1
    report["launcher"] = {"rawExit": raw_exit, "exit": exit_code}
    if exit_code:
        report["status"] = "failed"
    write_result(output, report)
    (output / "actual.exit").write_text((str(raw_exit) if raw_exit is not None else "not-started") + "\n")
    (output / "launcher.exit").write_text(str(exit_code) + "\n")
    print(scenario + ": " + report["status"] + "; exit=" + str(exit_code))
    return exit_code


if __name__ == "__main__":
    os.umask(0o077)
    try:
        raise SystemExit(isolated_case() if sys.argv[1:] == ["--inside"] else launch(sys.argv[1:]))
    except Failure:
        # An invalid artifact destination must not be overwritten to report its own failure.
        print("chat-host-session-scope: invalid private invocation", file=sys.stderr)
        raise SystemExit(2)
