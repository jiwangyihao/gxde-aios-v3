#!/usr/bin/env python3
"""Physical shipping-Qt connection settings acceptance on a private X11 desktop."""

from __future__ import annotations

import argparse
import base64
import configparser
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import parse_qsl, quote, urlsplit

# Import the existing read-only AT-SPI and physical-input primitives, not an app API.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from attachments.desktop import _CHECKED, _Desktop, _Node, _private_environment
from attachments.verify import boot_display, line, require, stop
from peers import Peers, prepare_network


_FOCUSED = 1 << 12
_ACCESSIBLE = "org.a11y.atspi.Accessible"
_PROPERTIES = "org.freedesktop.DBus.Properties"
_ROUTE_FIELDS = frozenset(("代理绑定的 DSH 地址", "HTTP 代理地址"))
_SECRET_FIELDS = frozenset(("代理用户名", "代理密码", "DSH 启动链接"))
_MISMATCH = "启动链接不属于当前代理绑定的 DSH；未发送请求。"
_SAVED = "桌面连接代理已保存。"
_SCOPE = "connectionProxy/desktop/"
_ORIGIN_ROUTES = ("direct", "viaA", "viaB")
_ORIGIN_OBSERVATIONS = (("login", "Login"), ("ownLogin", "OwnLogin"), ("rpc", "Rpc"),
                        ("ownCookie", "OwnCookie"), ("mux", "Mux"))
_ORIGIN_KEYS = ("login", "ownLogin", "rpc", "ownCookie", "mux", "foreignMarker", "proxyMarker") + tuple(
    route + suffix for route in _ORIGIN_ROUTES for _, suffix in _ORIGIN_OBSERVATIONS)
_COUNTERS = {
    "proxyA": ("connect", "accepted", "ownAuth", "foreignMarker", "originMarker"),
    "proxyB": ("connect", "accepted", "ownAuth", "foreignMarker", "originMarker"),
    "originA": _ORIGIN_KEYS,
    "originB": _ORIGIN_KEYS,
}
_APP_DIRECTORIES = (
    "HOME", "USERPROFILE", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "DSH_HOME", "DSH_AGENTS_HOME",
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical(value, scheme):
    parsed = urlsplit(value)
    require(parsed.scheme == scheme and parsed.hostname is not None
            and parsed.username is None and parsed.password is None
            and parsed.path in ("", "/") and not parsed.query and not parsed.fragment,
            "Invalid private routing fixture")
    host = parsed.hostname.lower()
    if ":" in host:
        host = "[" + host + "]"
    port = parsed.port or (443 if scheme == "https" else 80)
    return f"{scheme}://{host}:{port}"


@dataclass(frozen=True)
class Node(_Node):
    role: str
    characters: int


class Desktop(_Desktop):
    def __init__(self, app, root, artifacts, evidence):
        super().__init__(app, app, root, {}, {}, artifacts)
        self.receipt = evidence
        self.current = None
        self.previous_identity = None
        self.env.update(LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8", USERPROFILE=str(self.home))
        self.expected_hash = digest(self.app)
        evidence["requestedExeSha256"] = self.expected_hash

    def nodes(self, pid=None):
        # The general helper reads every Text value. This traversal deliberately
        # reads text only from the two noncredential route fields. Protected
        # editors are observed solely through role, focus and character count.
        access = self.accessibility
        root = access._root(pid or self.main.pid)
        if root is None:
            return []
        pending, seen, result = [root], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            seen.add((bus, path))
            require(len(seen) < 2500, "Unexpected private accessibility tree")
            try:
                name = str(access._call(bus, path, _PROPERTIES, "Get", _ACCESSIBLE, "Name"))
                children = access._call(bus, path, _ACCESSIBLE, "GetChildren")
                pending.extend((str(child[0]) or bus, str(child[1])) for child in reversed(children))
                role = str(access._call(bus, path, _ACCESSIBLE, "GetRoleName"))
                interfaces = frozenset(str(value).rsplit(".", 1)[-1]
                                       for value in access._call(bus, path, _ACCESSIBLE, "GetInterfaces"))
                state = access._call(bus, path, _ACCESSIBLE, "GetState")
                states = sum(int(part) << (32 * index) for index, part in enumerate(state))
                rect = (0, 0, 0, 0)
                if "Component" in interfaces:
                    rect = tuple(int(value) for value in access._call(
                        bus, path, "org.a11y.atspi.Component", "GetExtents", access.dbus.UInt32(0)))
                text, characters = "", 0
                if "Text" in interfaces and name in _ROUTE_FIELDS and role != "password text":
                    characters = int(access._call(bus, path, _PROPERTIES, "Get", "org.a11y.atspi.Text", "CharacterCount"))
                    text = str(access._call(bus, path, "org.a11y.atspi.Text", "GetText",
                                            access.dbus.Int32(0), access.dbus.Int32(characters)))
            except access.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject",
                                             "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue
                raise
            node = Node(name, text, rect, states, interfaces, role, characters)
            if node.visible:
                result.append(node)
        return result

    def field(self, name):
        def lookup():
            matches = [node for node in self.nodes() if node.name == name
                       and "Text" in node.interfaces and node.role in ("text", "entry", "password text")]
            require(len(matches) <= 1, "Ambiguous private editor")
            return matches[0] if matches else None
        node = self.wait("private editor", lookup)
        return node

    def click_node(self, node):
        require(node.enabled, "Private control is disabled")
        x, y, width, height = node.rect
        self.command("mousemove", x + width // 2, y + height // 2, "click", 1)

    @staticmethod
    def command(*arguments, value=None):
        result = sp.run(["xdotool", *(str(value) for value in arguments)], input=value,
                        text=True, encoding="utf-8", stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=8)
        require(result.returncode == 0, "Physical input failed")

    def focused(self, name):
        return self.wait("editor focus", lambda: bool(self.field(name).states & _FOCUSED))

    def type_focused(self, name, value):
        self.focused(name)
        self.key("ctrl+a")
        self.key("BackSpace")
        self.wait("empty editor", lambda: self.field(name).characters == 0)
        # No form value enters argv, a subprocess log, or the evidence file.
        self.command("type", "--clearmodifiers", "--delay", 1, "--file", "-", value=value)
        expected = len(value.encode("utf-16-le")) // 2
        self.wait("physical input length", lambda: self.field(name).characters == expected)
        if name in _ROUTE_FIELDS:
            self.wait("physical route input", lambda: self.field(name).text == value)

    def type_private(self, value):
        # Qt may hide password editors from AT-SPI. Use the actual focused editor;
        # only submission state and later receiver counts establish delivery.
        self.key("ctrl+a")
        self.command("type", "--clearmodifiers", "--delay", 1, "--file", "-", value=value)

    def fill(self, name, value):
        self.click_node(self.field(name))
        self.type_focused(name, value)

    def tab(self, name):
        if not any(node.name == "连接代理" for node in self.nodes()):
            self.main_window()
            def opener():
                nodes = self.nodes()
                for label in ("连接 DSH", "DSH 已连接", "远控"):
                    found = [node for node in nodes if node.name == label and node.enabled
                             and "Action" in node.interfaces]
                    require(len(found) <= 1, "Ambiguous settings opener")
                    if found:
                        return found[0]
                return None
            self.click_node(self.wait("settings opener", opener))
        def navigation_item():
            entries = [node for node in self.nodes() if node.role == "list item" and node.name == name]
            require(len(entries) <= 1, "Ambiguous settings navigation item")
            return entries[0] if entries else None
        self.click_node(self.wait("settings navigation item: " + name, navigation_item))
        self.find("直接连接" if name == "连接代理" else "连接")

    def close_settings(self):
        if any(node.name == "连接代理" for node in self.nodes()):
            self.key("Escape")
            self.absent("连接代理")

    def route_ui(self, authority, endpoint, *, direct=False, empty_credentials=True):
        self.tab("连接代理")
        require(bool(self.find("直接连接").states & _CHECKED) == direct
                and bool(self.find("HTTP 代理").states & _CHECKED) != direct,
                "Visible routing mode differs")
        if direct:
            require(not any(n.name in _ROUTE_FIELDS for n in self.nodes()), "Proxy route editors visible in direct mode")
            return
        require(self.field("代理绑定的 DSH 地址").text == authority
                and self.field("HTTP 代理地址").text == endpoint, "Visible routing fields differ")
        if empty_credentials:
            self.find("用户名和密码为空。若此时保存，将不使用代理认证。")

    def save_proxy(self, peers, side):
        self.tab("连接代理")
        # The acknowledgement may persist; the file projection and receiver deltas below must still change.
        self.click("HTTP 代理")
        self.wait("explicit proxy mode", lambda: bool(self.find("HTTP 代理").states & _CHECKED)
                  and not bool(self.find("直接连接").states & _CHECKED))
        self.fill("代理绑定的 DSH 地址", peers.authority(side))
        self.fill("HTTP 代理地址", peers.endpoint(side))
        # Exercise the actual tab order without reading either credential editor.
        self.key("Tab")
        self.type_private(peers.username(side))
        self.key("Tab")
        self.type_private(peers.password(side))
        self.find("代理凭据已填写，尚未保存。保存后仅本次运行有效，不会写入磁盘。")
        self.key("Tab")
        self.wait("focus on Save connection proxy",
                  lambda: bool(self.find("保存桌面连接代理", action=True).states & _FOCUSED))
        self.key("space")
        self.find(_SAVED)
        self.route_ui(canonical(peers.authority(side), "https"), canonical(peers.endpoint(side), "http"),
                      empty_credentials=False)
        require(not any(node.name == "DSH 已连接" or "已登录 DSH" in node.name for node in self.nodes()),
                "Route save retained an authenticated UI")

    def login(self, launch_url):
        self.tab("引擎连接")
        # The only editor between the launch instruction and the login button is the masked launch URL.
        hint = self.find("启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。")
        button = self.find("连接")
        left, top, width, height = hint.rect
        require(button.rect[1] > top + height, "Launch editor not laid out between its controls")
        self.command("mousemove", left + width // 2, (top + height + button.rect[1]) // 2, "click", 1)
        self.type_private(launch_url)
        self.find("连接", action=True)
        self.click("连接")

    def launch(self, record):
        self.current = record
        self.main = sp.Popen([str(self.app), "--chat"], cwd=self.work, env=self.env,
                             stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        record["started"] = True
        proc = Path("/proc") / str(self.main.pid)
        self.wait("shipping executable", lambda: (proc / "exe").exists())
        record["procExeMatchesRequested"] = (proc / "exe").samefile(self.app)
        record["loadedExeSha256"] = digest(proc / "exe")
        require(record["procExeMatchesRequested"] and record["loadedExeSha256"] == self.expected_hash,
                "Different executable loaded")
        start = int((proc / "stat").read_text().rsplit(")", 1)[1].split()[19])
        identity = (self.main.pid, start)
        record["newProcess"] = self.previous_identity is None or (
            identity[0] != self.previous_identity[0] and identity[1] >= self.previous_identity[1])
        require(record["newProcess"], "Cold launch did not start a new process")
        self.previous_identity = identity
        actual = dict(item.split(b"=", 1) for item in (proc / "environ").read_bytes().split(b"\0") if item)
        record["privateEnvironment"] = all(
            actual.get(key.encode()) == self.env[key].encode()
            for key in (*_APP_DIRECTORIES, "DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                        "AT_SPI_BUS_ADDRESS", "SSL_CERT_FILE", "SSL_CERT_DIR", "OPENSSL_CONF", "LANG", "LC_ALL"))
        record["noProxyEnvironment"] = not any(key.lower().endswith(b"_proxy") for key in actual)
        require(record["privateEnvironment"] and record["noProxyEnvironment"]
                and b"GXDE_DSH_LAUNCH_URL" not in actual, "Unisolated application environment")
        record["privateNamespaces"] = all(os.readlink(proc / "ns" / name) == os.readlink("/proc/self/ns/" + name)
                                          for name in ("net", "mnt", "pid", "user"))
        require(record["privateNamespaces"], "Application left private namespaces")
        self.main_window()
        record["windowOwnedByNewProcess"] = True  # window() checks the X11 PID, not a title alone.
        self.find("连接 DSH", action=True)

    def quit_normally(self):
        self.close_settings()
        self.main_window()
        self.key("alt+F4")
        code = self.main.wait(timeout=6)
        self.current["exit"] = code
        self.current["normalExit"] = code == 0
        require(code == 0, "Desktop did not exit normally")
        self.main = None

    def close(self):
        try:
            if self.main is not None:
                try:
                    require(self.main.poll() is None, "Desktop exited before cleanup")
                    self.quit_normally()
                except Exception:
                    self.receipt["cleanupFailed"] = True
                    stop(self.main)
                    self.current["exit"] = self.main.returncode
                    self.current["normalExit"] = False
                    self.main = None
        finally:
            self.accessibility.close()


def credential_signatures(peers):
    values = set()
    for side in ("a", "b"):
        user, password = peers.username(side), peers.password(side)
        values.update((user, password, user + ":" + password, peers.launch_url(side)))
        launch = urlsplit(peers.launch_url(side))
        for component in (launch.query, launch.fragment):
            for key, value in parse_qsl(component, keep_blank_values=False):
                if any(part in key.lower() for part in ("token", "key", "secret", "password", "bootstrap")):
                    values.add(value)
        values.update(value for value in (launch.username, launch.password) if value)
    require(all(values), "Empty private credential fixture")
    signatures = set()
    for value in values:
        raw = value.encode("utf-8")
        signatures.update((raw, value.encode("utf-16-le"), value.encode("utf-16-be"),
                           quote(value, safe="").encode(), base64.b64encode(raw),
                           json.dumps(value, ensure_ascii=True)[1:-1].encode()))
    return signatures


def scoped_state(ui, signatures, record):
    scopes = []
    for key in _APP_DIRECTORIES:
        path = Path(ui.env[key])
        require(not path.is_symlink() and path.resolve(strict=True).is_relative_to(ui.work),
                "State escaped the private root")
        if path not in scopes:
            scopes.append(path)
    scopes.sort(key=lambda path: len(path.parts))
    roots = [path for index, path in enumerate(scopes)
             if not any(path.is_relative_to(parent) for parent in scopes[:index])]
    overlap = max(map(len, signatures)) - 1
    files = 0
    clean = True
    def reject_scan_error(error):
        raise error
    for root in roots:
        for directory, directories, filenames in os.walk(root, followlinks=False, onerror=reject_scan_error):
            require(not any((Path(directory) / name).is_symlink() for name in directories),
                    "State directory contains an external link")
            for name in filenames:
                path = Path(directory) / name
                mode = path.lstat().st_mode
                require(not stat.S_ISLNK(mode), "State file contains an external link")
                if not stat.S_ISREG(mode):
                    continue  # Private runtime sockets are not persistent state files.
                files += 1
                with path.open("rb") as stream:
                    tail = b""
                    while chunk := stream.read(65536):
                        chunk = tail + chunk
                        if any(value in chunk for value in signatures):
                            clean = False
                        tail = chunk[-overlap:] if overlap else b""
    record["scopedFileCount"] = files
    record["credentialsAbsent"] = clean
    require(clean, "Credential material persisted in private application state")


def route_disk(ui, peers, side, record):
    scope = Path(ui.env["XDG_CONFIG_HOME"])
    resolved_scope = scope.resolve(strict=True)
    require(not scope.is_symlink() and resolved_scope.is_relative_to(ui.work), "Preference scope escaped the private root")
    path = scope / "GXDE" / "gxde-aios-desktop.conf"
    require(path.resolve(strict=True).is_relative_to(resolved_scope) and path.is_file() and not path.is_symlink(),
            "Scoped route preference is missing or unscoped")
    parser = configparser.RawConfigParser(interpolation=None, delimiters=("=",), strict=True)
    parser.optionxform = str
    parser.read_string(path.read_text(encoding="utf-8-sig"))
    settings = {}
    for section in parser.sections():
        prefix = "" if section == "General" else section.replace("\\", "/") + "/"
        for key, value in parser.items(section):
            settings[prefix + key.replace("\\", "/")] = value
    route = {key[len(_SCOPE):]: value for key, value in settings.items() if key.startswith(_SCOPE)}
    record["routeKeyCount"] = len(route)
    record["onlyScopedRouteKeys"] = set(route) == {"mode", "authority", "proxy"} and all(
        "proxy" not in key.lower() or key.startswith(_SCOPE) for key in settings)
    record["retainedMode"] = route.get("mode") == "http"
    record["retainedAuthority"] = route.get("authority") == canonical(peers.authority(side), "https")
    record["retainedProxy"] = route.get("proxy") == canonical(peers.endpoint(side), "http")
    require(all(record[key] for key in ("onlyScopedRouteKeys", "retainedMode", "retainedAuthority", "retainedProxy")),
            "Scoped route preference differs")


class Receipts:
    def __init__(self, peers, ui, evidence):
        self.peers, self.ui, self.evidence = peers, ui, evidence

    def sample(self):
        raw = self.peers.counts()
        require(set(raw) == set(_COUNTERS), "Unexpected receipt schema")
        counts = {}
        for peer, keys in _COUNTERS.items():
            require(set(raw[peer]) == set(keys) and all(type(raw[peer][key]) is int and raw[peer][key] >= 0 for key in keys),
                    "Unexpected receipt counter")
            counts[peer] = {key: raw[peer][key] for key in keys}
        self.evidence["received"] = counts
        self.evidence["completeRoutePartitions"] = all(
            counts[origin][aggregate] == sum(counts[origin][route + suffix] for route in _ORIGIN_ROUTES)
            for origin in ("originA", "originB") for aggregate, suffix in _ORIGIN_OBSERVATIONS)
        self.evidence["markerIsolation"] = all(
            counts[peer][key] == 0 for peer, keys in _COUNTERS.items()
            for key in keys if key in ("foreignMarker", "originMarker", "proxyMarker"))
        require(self.evidence["markerIsolation"], "Wrong marker reached a private peer")
        require(self.evidence["completeRoutePartitions"], "Origin socket route partition differs")
        return counts

    def delta(self, before, record):
        current = self.sample()
        delta = {peer: {key: current[peer][key] - before[peer][key] for key in keys}
                 for peer, keys in _COUNTERS.items()}
        record["delta"] = delta
        require(all(count >= 0 for row in delta.values() for count in row.values()), "Receipt counter regressed")
        return delta

    def quiet(self, before, record, duration=0.8):
        deadline = time.monotonic() + duration
        while True:
            require(self.ui.main is None or self.ui.main.poll() is None, "Desktop exited during observation")
            delta = self.delta(before, record)
            require(not any(count for row in delta.values() for count in row.values()), "Unexpected outgoing request")
            if time.monotonic() >= deadline:
                return before
            time.sleep(0.08)

    def successful(self, before, record, side, *, proxy):
        origin, expected_proxy = "origin" + side.upper(), "proxy" + side.upper()
        expected_route = "via" + side.upper() if proxy else "direct"
        allowed = {origin, expected_proxy} if proxy else {origin}
        other_route_keys = tuple(route + suffix for route in _ORIGIN_ROUTES if route != expected_route
                                 for _, suffix in _ORIGIN_OBSERVATIONS)
        required_route_keys = tuple(expected_route + suffix for suffix in ("Login", "OwnLogin", "Rpc", "OwnCookie"))

        def routed_delta():
            delta = self.delta(before, record)
            require(not any(count for peer, row in delta.items() if peer not in allowed for count in row.values()),
                    "Request used a competing destination")
            # Aggregate CONNECT plus independent origin traffic is insufficient:
            # a proxied mux must never disguise direct login or direct RPC. These
            # counters are attributed by the fixture's accepted TCP connection,
            # not a client-supplied header or the mere existence of a tunnel.
            require(not any(delta[origin][key] for key in other_route_keys),
                    "Origin request used a competing connection route")
            return delta

        def received():
            delta = routed_delta()
            return all(delta[origin][key] > 0 for key in required_route_keys) and (
                not proxy or all(delta[expected_proxy][key] > 0 for key in ("connect", "accepted", "ownAuth")))

        self.ui.wait("socket-provenanced login and authenticated RPC", received)
        # Check every counted login, cookie, RPC and mux event while inventory
        # settles. The partition equality also proves that none is unattributed.
        deadline = time.monotonic() + 0.8
        while True:
            routed_delta()
            if time.monotonic() >= deadline:
                break
            time.sleep(0.08)
        record["authenticatedRpc"] = True
        record["socketProvenancedLoginAndRpc"] = True
        return routed_delta()


def start_session_bus(stack, root):
    address = "unix:path=" + str(root / "session-bus")
    process = sp.Popen(["dbus-daemon", "--session", "--nofork", "--nopidfile", "--address=" + address,
                        "--print-address=1"], stdout=sp.PIPE, stderr=sp.DEVNULL)
    stack.callback(stop, process)
    actual = line(process.stdout.fileno(), 4)
    require(actual.startswith(address), "Invalid private session bus")
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = actual


def exercise(args, root, evidence):
    isolation = evidence["isolation"] = {}
    for namespace, key in (("net", "NET"), ("mnt", "MNT"), ("pid", "PID"), ("user", "USER")):
        isolation[namespace] = os.readlink("/proc/self/ns/" + namespace) != os.environ["F142_OUTER_" + key]
    isolation["privateProc"] = os.readlink("/proc/1/ns/pid") == os.readlink("/proc/self/ns/pid")
    isolation["privateRoot"] = root == Path(os.environ["F142_ROOT"]) and root.stat().st_uid == os.getuid() \
        and not root.stat().st_mode & 0o077
    require(all(isolation.values()), "Private namespaces and root are required")
    for key in (*_APP_DIRECTORIES, "XDG_CONFIG_DIRS", "TMPDIR"):
        directory = Path(os.environ[key])
        require(directory.parent == root, "Unscoped private directory")
        directory.mkdir(mode=0o700, exist_ok=True)
        require(not directory.is_symlink() and directory.stat().st_uid == os.getuid()
                and not directory.stat().st_mode & 0o077, "Private directory is not private")
    isolation["loopbackOnly"] = [name for _, name in socket.if_nameindex()] == ["lo"]
    require(isolation["loopbackOnly"], "Private network contains a nonloopback interface")
    sp.run(["ip", "link", "set", "lo", "up"], check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)
    prepare_network(root)
    with ExitStack() as stack:
        start_session_bus(stack, root)
        boot_display(stack, root)
        _private_environment(root)
        peers = stack.enter_context(Peers(root))
        ui = Desktop(args.app, root, args.artifacts, evidence)
        stack.callback(ui.close)
        signatures = credential_signatures(peers)
        evidence["distinctAuthorities"] = canonical(peers.authority("a"), "https") != canonical(peers.authority("b"), "https")
        evidence["distinctProxyEndpoints"] = canonical(peers.endpoint("a"), "http") != canonical(peers.endpoint("b"), "http")
        evidence["distinctCredentials"] = peers.username("a") != peers.username("b") and peers.password("a") != peers.password("b")
        require(all(evidence[key] for key in ("distinctAuthorities", "distinctProxyEndpoints", "distinctCredentials")),
                "Private destinations are not distinct")
        receipts = Receipts(peers, ui, evidence)
        stages = evidence["stages"]
        processes = evidence["processes"]

        direct = stages["direct"] = {"passed": False}
        baseline = receipts.sample()
        require(not any(count for row in baseline.values() for count in row.values()), "Peers were not initially empty")
        processes.append({})
        ui.launch(processes[-1])
        ui.route_ui("", "", direct=True)
        direct["directDefault"] = True
        receipts.quiet(baseline, direct)
        ui.login(peers.launch_url("a"))
        receipts.successful(baseline, direct, "a", proxy=False)
        scoped_state(ui, signatures, direct)
        direct["passed"] = True

        save_a = stages["saveA"] = {"passed": False}
        baseline = receipts.sample()
        ui.save_proxy(peers, "a")
        receipts.quiet(baseline, save_a)
        route_disk(ui, peers, "a", save_a)
        scoped_state(ui, signatures, save_a)
        save_a["passed"] = True

        proxy_a = stages["proxyA"] = {"passed": False}
        baseline = receipts.sample()
        ui.login(peers.launch_url("a"))
        receipts.successful(baseline, proxy_a, "a", proxy=True)
        scoped_state(ui, signatures, proxy_a)
        ui.quit_normally()
        proxy_a["passed"] = True

        disk = stages["coldDisk"] = {"passed": False}
        route_disk(ui, peers, "a", disk)
        scoped_state(ui, signatures, disk)
        disk["passed"] = True

        cold_ui = stages["coldUi"] = {"passed": False}
        baseline = receipts.sample()
        processes.append({})
        ui.launch(processes[-1])
        ui.route_ui(canonical(peers.authority("a"), "https"), canonical(peers.endpoint("a"), "http"))
        cold_ui["retainedRoute"] = True
        cold_ui["emptyMaskedCredentials"] = True
        ui.tab("引擎连接")
        require(not ui.find("连接").enabled, "Cold desktop has a populated launch field")
        cold_ui["emptyLaunchCredential"] = True
        receipts.quiet(baseline, cold_ui)
        route_disk(ui, peers, "a", cold_ui)
        scoped_state(ui, signatures, cold_ui)
        cold_ui["passed"] = True

        cold = stages["coldAUnauthenticated"] = {"passed": False}
        baseline = receipts.sample()
        ui.login(peers.launch_url("a"))
        ui.wait("cold proxy challenge", lambda: receipts.delta(baseline, cold)["proxyA"]["connect"] > 0)
        deadline = time.monotonic() + 1.2
        while True:
            delta = receipts.delta(baseline, cold)
            require(delta["proxyA"]["accepted"] == 0 and delta["proxyA"]["ownAuth"] == 0
                    and not any(count for peer, row in delta.items() if peer != "proxyA" for count in row.values()),
                    "Cold unauthenticated request reached an origin")
            require(not any(node.name == "DSH 已连接" or "已登录 DSH" in node.name for node in ui.nodes()),
                    "Cold unauthenticated UI claims a session")
            if time.monotonic() >= deadline:
                break
            time.sleep(0.08)
        scoped_state(ui, signatures, cold)
        cold["passed"] = True

        save_b = stages["saveB"] = {"passed": False}
        baseline = receipts.sample()
        ui.save_proxy(peers, "b")
        receipts.quiet(baseline, save_b)
        route_disk(ui, peers, "b", save_b)
        scoped_state(ui, signatures, save_b)
        save_b["passed"] = True

        mismatch = stages["boundBMismatchedA"] = {"passed": False}
        baseline = receipts.sample()
        require(not any(node.name == _MISMATCH for node in ui.nodes()), "Stale mismatch acknowledgement")
        ui.login(peers.launch_url("a"))
        ui.find(_MISMATCH)
        mismatch["visibleRefusal"] = True
        receipts.quiet(baseline, mismatch, duration=1.2)
        scoped_state(ui, signatures, mismatch)
        mismatch["passed"] = True

        proxy_b = stages["proxyB"] = {"passed": False}
        baseline = receipts.sample()
        ui.login(peers.launch_url("b"))
        receipts.successful(baseline, proxy_b, "b", proxy=True)
        ui.absent(_MISMATCH)
        scoped_state(ui, signatures, proxy_b)
        ui.quit_normally()
        proxy_b["passed"] = True
        final = stages["finalDisk"] = {"passed": False}
        route_disk(ui, peers, "b", final)
        scoped_state(ui, signatures, final)
        receipts.sample()
        final["passed"] = True
    require(not evidence.get("cleanupFailed", False), "Private application cleanup failed")


def sanitized(value, key=""):
    if type(value) in (bool, int):
        return True
    if isinstance(value, str):
        return key.endswith("ExeSha256") and re.fullmatch("[0-9a-f]{64}", value) is not None
    if isinstance(value, list):
        return all(sanitized(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(name, str) and sanitized(item, name) for name, item in value.items())
    return False


def save_result(artifacts, evidence):
    require(sanitized(evidence), "Unsanitized evidence rejected")
    (artifacts / "result.json").write_text(json.dumps(evidence, separators=(",", ":")) + "\n", encoding="utf-8")


def worker(args):
    evidence = {"passed": False, "stages": {}, "processes": []}
    try:
        root = Path(os.environ["F142_ROOT"]).resolve(strict=True)
        exercise(args, root, evidence)
        evidence["passed"] = True
    except Exception as error:
        # Only source line numbers: never persist errors, UI field contents or network configuration.
        evidence["failed"] = True
        frame = error.__traceback__
        while frame is not None:
            if frame.tb_frame.f_code.co_filename == __file__:
                evidence.setdefault("failedCheckLines", []).append(frame.tb_lineno)
            frame = frame.tb_next
    finally:
        save_result(args.artifacts, evidence)
    return 0 if evidence["passed"] else 1


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Invalid acceptance arguments")


def main():
    os.umask(0o077)
    parser = Parser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    args.app = args.app.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if os.environ.get("F142_WORKER") == "private":
        # Also suppress helper-library diagnostics if a private worker is invoked
        # directly. No raw Qt, X11, DBus, OpenSSL or peer log is ever an artifact.
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        return worker(args)

    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=args.artifacts))
    print("F142 evidence:", args.artifacts, flush=True)
    evidence = {"passed": False, "launcherFailed": True}
    try:
        with tempfile.TemporaryDirectory(prefix="gxde-f142-") as temporary:
            root = Path(temporary).resolve()
            env = {
                "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "CI": "1",
                "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_QUICK_CONTROLS_STYLE": "Fusion",
                "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(root / "unused-system-bus"),
                "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
                "F142_ROOT": str(root), "F142_WORKER": "private",
            }
            for namespace, key in (("net", "NET"), ("mnt", "MNT"), ("pid", "PID"), ("user", "USER")):
                env["F142_OUTER_" + key] = os.readlink("/proc/self/ns/" + namespace)
            for key, name in (("HOME", "home"), ("USERPROFILE", "home"), ("XDG_CONFIG_HOME", "config"),
                              ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state"),
                              ("XDG_RUNTIME_DIR", "runtime"), ("XDG_CONFIG_DIRS", "empty-config"), ("TMPDIR", "tmp"),
                              ("DSH_HOME", "dsh"), ("DSH_AGENTS_HOME", "agents")):
                env[key] = str(root / name)
            command = ["unshare", "--user", "--map-root-user", "--net", "--mount", "--propagation", "private",
                       "--pid", "--fork", "--mount-proc", "--kill-child=KILL", sys.executable, "-I", "-B",
                       str(Path(__file__).resolve()), "--app", str(args.app), "--artifacts", str(args.artifacts)]
            process = sp.Popen(command, cwd=root, env=env, stdout=sp.DEVNULL, stderr=sp.DEVNULL, start_new_session=True)
            timed_out = False
            try:
                code = process.wait(timeout=180)
            except sp.TimeoutExpired:
                timed_out = True
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    code = process.wait(timeout=2)
                except sp.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    code = process.wait(timeout=3)
            result = args.artifacts / "result.json"
            if result.is_file():
                candidate = json.loads(result.read_text(encoding="utf-8"))
                require(sanitized(candidate) and isinstance(candidate, dict), "Invalid private evidence")
                evidence = candidate
            evidence["workerExit"] = code
            evidence["workerTimedOut"] = timed_out
            evidence["passed"] = bool(evidence.get("passed", False) and code == 0 and not timed_out)
    except BaseException:
        evidence["passed"] = False
        evidence["launcherFailed"] = True
    finally:
        save_result(args.artifacts, evidence)
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    try:
        result = main()
    except BaseException:
        # Never let an early argument/import/path error disclose a value.
        result = 1
    raise SystemExit(result)
