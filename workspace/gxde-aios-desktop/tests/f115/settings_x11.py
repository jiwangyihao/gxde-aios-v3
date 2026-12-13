#!/usr/bin/env python3
"""F115: physical settings acceptance on a new, isolated X11 desktop.

The outer launcher never opens a display or a bus. Only the shipping Qt UI
writes the MCP profile. The chat case sends one Qt prompt through a private
loopback model; the repair/remove cases exercise the native tool dispatcher.
Other cases do neither. Linux user/mount/PID/network namespaces, Xvfb, Openbox, xdotool,
xdpyinfo, xprop, ip, dbus-daemon and Python dbus are runtime prerequisites.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "attachments"))
from desktop import _Accessibility, _Desktop, _private_environment, _run
from verify import boot_display, line, stop
from ui_output import ARG_MARK, COMMAND_MARK, ENV_KEY, ENV_VALUE, DesktopOutput, OutputError

SERVER = "f115_note"
TOOL = "mcp__f115_note__public_note"
READ = "读取本机 MCP 配置"
FIELD = "MCP stdio JSON 数组"
SAVE = "保存并禁用"
START, RESTART, STOP = "启动本机引擎", "重启本机引擎", "停止本机引擎"
ROW_DISABLED, ROW_ENABLED = SERVER + " · 已禁用", SERVER + " · 已启用"
ENV_PATHS = ("HOME", "USERPROFILE", "DSH_HOME", "DSH_AGENTS_HOME", "XDG_CONFIG_HOME",
             "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
             "XDG_CONFIG_DIRS", "TMPDIR")


class Failure(AssertionError):
    """Only these fixed, public diagnostics may be exported to evidence."""


def require(condition, reason):
    if not condition:
        raise Failure(reason)


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def private_directory(path, root):
    require(path.is_absolute() and path.resolve(strict=True) == path
            and path.is_relative_to(root), "non-private-directory")
    info = path.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077, "unsafe-private-directory")


def until(reason, predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, reason)
        time.sleep(0.05)


def proc_fields(pid):
    text = (Path("/proc") / str(pid) / "stat").read_text()
    return text[text.rindex(")") + 2:].split()


def process_gone(identity):
    try:
        fields = proc_fields(identity["pid"])
    except (FileNotFoundError, ProcessLookupError):
        return True
    return int(fields[19]) != identity["startTicks"] or fields[0] == "Z"


def process_environment(pid):
    return dict(item.split("=", 1) for item in
                (Path("/proc") / str(pid) / "environ").read_bytes().decode().split("\0")
                if "=" in item)


class Processes:
    def __init__(self, args, environment):
        self.args, self.environment = args, environment
        self.hashes = {}

    def identity(self, pid, executable, parent, argv):
        require(type(pid) is int and pid > 1, "invalid-observed-pid")
        proc = Path("/proc") / str(pid)
        before = proc_fields(pid)
        actual = (proc / "exe").resolve(strict=True)
        require(actual == executable and int(before[1]) == parent,
                "wrong-executable-or-direct-parent")
        require((proc / "cmdline").read_bytes().split(b"\0")[:-1]
                == [os.fsencode(part) for part in argv], "wrong-process-argv")
        for namespace in ("pid", "net", "mnt"):
            require(os.readlink(proc / "ns" / namespace)
                    == os.readlink(Path("/proc/self/ns") / namespace), "process-left-private-namespace")
        info = (proc / "exe").stat()
        fingerprint = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if fingerprint not in self.hashes:
            # Hash the kernel's actual executable, not merely the supplied path.
            self.hashes[fingerprint] = digest_file(proc / "exe")
        require(proc_fields(pid)[19] == before[19], "process-changed-during-observation")
        return {"pid": pid, "ppid": parent, "startTicks": int(before[19]),
                "executable": actual.name, "exeSha256": self.hashes[fingerprint],
                "argvMatches": True}

    def environment_matches(self, pid, *, sample=False):
        observed = process_environment(pid)
        for key in (*ENV_PATHS, "DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
                    "DBUS_SYSTEM_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS", "LANG", "LC_ALL",
                    "GXDE_DSH_NODE", "GXDE_DSH_CLI", "NODE_OPTIONS"):
            # The official stdio adapter drops DSH_*; the passive preload also
            # removes its own NODE_OPTIONS before an ordinary sample is spawned.
            expected = None if sample and (key.startswith("DSH_") or key == "NODE_OPTIONS") else self.environment.get(key)
            require(observed.get(key) == expected, "process-environment-changed")
        require(observed.get("F115_SAMPLE") == ("public" if sample else self.environment.get("F115_SAMPLE")),
                "sample-public-environment-not-delivered")
        require(sample or observed.get("F115_SAMPLE") != "public", "sample-environment-was-inherited")
        require(observed.get(ENV_KEY) == (ENV_VALUE if sample else None), 'marked-environment-delivery-mismatch')
        if sample:
            require("NODE_OPTIONS" not in observed
                    and not any(key.upper().startswith("DSH_") for key in observed),
                    "stdio-sample-inherited-host-only-environment")
        require((Path("/proc") / str(pid) / "cwd").resolve(strict=True)
                == Path(self.environment["HOME"]), "process-used-non-private-working-directory")

    def nodes(self):
        found = []
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal():
                continue
            try:
                if (proc / "exe").resolve(strict=True) == self.args.node:
                    found.append(int(proc.name))
            except (FileNotFoundError, ProcessLookupError):
                continue  # A reaped SDK negotiation probe is not a live process.
        return found

    def no_nodes(self):
        require(not self.nodes(), "node-started-before-explicit-engine-action")

    def sample(self, parent):
        children = []
        for pid in self.nodes():
            try:
                if int(proc_fields(pid)[1]) == parent:
                    children.append(pid)
            except (FileNotFoundError, ProcessLookupError):
                continue  # The SDK may just have reaped its disposable probe.
        require(len(children) == 1, "expected-one-live-stdio-sample")
        identity = self.identity(children[0], self.args.node, parent,
                                 [str(self.args.sample_command), str(self.args.sample), "--stdio", ARG_MARK])
        self.environment_matches(children[0], sample=True)
        return {**identity, "publicEnvironmentMatches": True}


class SavedPatch:
    """Read only the product's formal file. Never seed, repair or rewrite it."""
    def __init__(self, args, dsh_home):
        self.path = dsh_home / "gxde-desktop-mcp-stdio.json"
        self.home = dsh_home
        self.entry = None
        self.expected_config = {"transport": "stdio", "serverName": SERVER,
                                "command": str(args.sample_command),
                                "args": [str(args.sample), "--stdio", ARG_MARK],
                                "env": {"F115_SAMPLE": "public", ENV_KEY: ENV_VALUE},
                                "reconnect": {"enabled": False}, "failOnStartupError": True}

    def check(self, enabled=None, *, virgin=False):
        if virgin:
            require(not os.path.lexists(self.path), "profile-written-before-save")
            return {"exists": False, "serverNames": []}
        require(self.path.is_file() and self.path.resolve(strict=True) == self.path,
                "formal-patch-missing-or-linked")
        info = self.path.stat()
        require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "formal-patch-not-private")
        private_directory(self.path.parent, self.home)
        raw = self.path.read_bytes()
        require(len(raw) < 1024 * 1024, "unexpectedly-large-private-patch")
        patches = json.loads(raw)
        require(type(patches) is list, "formal-patch-not-an-array")
        result = {"exists": True, "sha256": hashlib.sha256(raw).hexdigest(), "serverNames": []}
        if enabled is None:
            require(patches == [], "deleted-server-remains-in-formal-patch")
            return result
        require(len(patches) == 1 and type(patches[0]) is dict
                and set(patches[0]) == {"insert"} and type(patches[0]["insert"]) is list
                and len(patches[0]["insert"]) == 1, "unexpected-managed-patch-shape")
        entry = patches[0]["insert"][0]
        require(type(entry) is dict and set(entry) == {"id", "name", "disabled", "config"},
                "unexpected-managed-entry-shape")
        require(isinstance(entry["id"], str) and re.fullmatch(
            r"gxde-stdio-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", entry["id"]),
            "invalid-managed-entry-id")
        require(entry["name"] == "@deepseek-ai/dsh-mcp-client"
                and entry["config"] == self.expected_config, "saved-command-argv-env-or-name-lost")
        require(entry["disabled"] is (not enabled), "wrong-persisted-enabled-state")
        stable = {key: value for key, value in entry.items() if key != "disabled"}
        if self.entry is None:
            self.entry = stable
        require(stable == self.entry, "toggle-or-cold-read-changed-entry-beyond-disabled")
        result.update(serverNames=[SERVER], entryId=entry["id"], disabled=not enabled,
                      commandMatches=True, argvMatches=True, publicEnvironmentMatches=True)
        return result


class Window(_Desktop):
    def __init__(self, args, root, result):
        # Reuse the read-only AT-SPI reader and physical XTest input primitives;
        # do not use the attachment fixture's login, storage or helper processes.
        self.app, self.work = args.app, root
        self.env = dict(os.environ)
        self.main = self.drag_source = None
        self.accessibility = _Accessibility()
        self.evidence = {"windows": []}
        self.result = result
        self.processes = Processes(args, self.env)
        self.artifacts = None if args.startup_failure or args.pair else args.artifacts
        self.capture = None
        self.sample_pids = set()
        self.xid = None
        self.identity = None

    def start(self):
        # Qt uses its Chinese source catalog; Xlib/xdotool keep the available UTF-8 locale.
        self.env.update(LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8",
                        QT_MESSAGE_PATTERN="%{pid}|%{category}|%{type}|%{message}")
        self.capture = DesktopOutput(self.work, self.artifacts, self.result.setdefault('uiOutput', []))
        self.main = sp.Popen([str(self.app), "--chat"], cwd=self.work, env=self.env, stdin=sp.DEVNULL,
                             stdout=self.capture.files['stdout'], stderr=self.capture.files['stderr'])
        self.capture.attach(self.main.pid)
        self.wait("shipping Qt executable", lambda: Path(f"/proc/{self.main.pid}/exe").exists())
        self.identity = self.processes.identity(self.main.pid, self.app, os.getpid(),
                                                [str(self.app), "--chat"])
        self.processes.environment_matches(self.main.pid)
        require(process_environment(self.main.pid).get("LC_ALL") == "zh_CN.UTF-8", "desktop-locale-not-pinned")
        require(all(row["pid"] != self.main.pid for row in self.result["desktops"]),
                "cold-restart-reused-desktop-pid")
        self.result["desktops"].append(self.identity)
        self.xid = self.window(self.main.pid, "小埃同学", 8, 25, 1500, 950)
        self.find("连接 DSH", action=True)
        self.processes.no_nodes()

    def rows(self):
        return sorted({value for node in self.nodes() for value in (node.name, node.text)
                       if value in (ROW_DISABLED, ROW_ENABLED)})

    def logged_click(self, label, step, event):
        before = self.capture.offsets()
        self.click(label)
        self.capture.after(step, event, before)

    def tab(self, name):
        def item():
            entries = [node for node in self.accessibility.nodes(self.main.pid, role='list item')
                       if node.visible and node.name == name]
            require(len(entries) <= 1, 'ambiguous-settings-navigation-item')
            return entries[0] if entries else None
        node = self.wait('settings navigation item ' + name, item)
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', '1')

    def mcp(self, *, opening=False):
        if opening:
            self.click("连接 DSH")
        self.tab("MCP stdio")
        self.find(READ, action=True)
        require(self.rows() == [], "rows-exposed-before-explicit-read")
        self.logged_click(READ, 'read', 'read')
        # Authorizing focuses the protected editor. Observe the actual published controls;
        # do not depend on a password field exposing its text over AT-SPI.
        self.find(SAVE)
        self.find("已读取本机配置；只显示名称和设置状态，不代表工具已加载。")

    def row(self, enabled):
        expected = [ROW_ENABLED if enabled else ROW_DISABLED] if enabled is not None else []
        self.wait("MCP row state", lambda: self.rows() == expected)
        return expected

    def draft(self, value):
        require(not self.find(SAVE).enabled, "draft-not-empty-on-first-read")
        self.key("ctrl+a")
        typed = sp.run(["xdotool", "type", "--clearmodifiers", "--delay", "1", "--file", "-"],
                       input=value.encode("ascii"), stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=12)
        require(typed.returncode == 0, "physical-json-input-failed")
        self.find(SAVE, action=True)

    def click_settled(self, label):
        previous = None
        settled = 0

        def stable_control():
            nonlocal previous, settled
            matching = [node for node in self.nodes() if node.name == label and node.enabled]
            if len(matching) != 1:
                settled = 0
                return None
            node = matching[0]
            settled = settled + 1 if node.rect == previous else 0
            previous = node.rect
            return node if settled >= 3 else None

        node = self.wait(label, stable_control)
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', '1')

    def start_engine(self):
        self.tab("引擎连接")
        self.click_settled(START)
        self.wait('direct Node child after explicit start', self.processes.nodes)
        self.find(STOP, action=True)

    def stop_engine(self, host_identity, root, *, restart=False, note_results=0):
        self.tab("引擎连接")
        self.click_settled(RESTART if restart else STOP)
        if not restart:
            self.find(START, action=True)
        until("stock-host-did-not-exit", lambda: process_gone(host_identity))
        exit_path = root / "f115-host-exit.json"

        def exited():
            if not exit_path.is_file():
                return None
            value = json.loads(exit_path.read_bytes())
            return value if value.get("pid") == host_identity["pid"] else None

        raw = until("missing-stock-host-exit-observation", exited)
        require(raw.get("ppid") == self.main.pid and type(raw.get("exitCode")) is int
                and raw["exitCode"] == 0 and raw.get("startTime") == str(host_identity["startTicks"]),
                "stock-host-did-not-exit-normally")
        require(all(type(raw.get(key)) is int and raw[key] == 0
                    for key in ("toolCalls", "denied", "sampleRunning"))
                and type(raw.get('hostToolResults')) is int and raw['hostToolResults'] == note_results
                and (not note_results or self.processes.args.pair)
                and "fault" in raw and raw["fault"] is None,
                "unexpected-tool-result-or-observer-fault")
        if self.processes.args.entry == self.processes.args.cli:
            require(type(raw.get('toolLists')) is int and raw['toolLists'] >= bool(self.sample_pids),
                    'sample-discovery-was-not-observed')
        sample_exits = raw.get("sampleExits")
        require(type(sample_exits) is list, "missing-stdio-process-exit-observations")
        samples = []
        for child in sample_exits:
            require(type(child) is dict and type(child.get("pid")) is int
                    and type(child.get("exitCode")) is int and child["exitCode"] == 0
                    and "signal" in child and child["signal"] is None, "stdio-sample-did-not-exit-normally")
            samples.append({key: child.get(key) for key in ("pid", "exitCode", "signal")})
        if self.processes.args.entry == self.processes.args.cli:
            require(self.sample_pids <= {child['pid'] for child in samples}, 'missing-observed-sample-exit')
        self.sample_pids.clear()
        if not restart:
            until("stdio-process-survived-engine-stop", lambda: not self.processes.nodes())
        self.result["exits"].append({"kind": "stock-cli", "pid": raw["pid"],
                                     "ppid": raw["ppid"], "exitCode": raw["exitCode"],
                                     "normal": True, "source": "process-exit-observer",
                                     "toolCalls": raw["toolCalls"], "toolLists": raw["toolLists"],
                                     "hostToolResults": raw["hostToolResults"], "denied": raw["denied"],
                                     "fault": raw["fault"], "sampleRunning": raw["sampleRunning"],
                                     "sampleExits": samples})

    def finish(self):
        self.key("Escape")
        self.absent("引擎连接")
        _run("xdotool", "windowactivate", "--sync", self.xid)
        self.key("alt+F4")
        code = self.main.wait(timeout=12)
        self.result["exits"].append({"kind": "desktop", "pid": self.main.pid,
                                     "exitCode": code, "normal": code == 0,
                                     "source": "waitpid-after-physical-window-close"})
        require(code == 0, "desktop-did-not-exit-normally")
        capture, self.capture = self.capture, None
        capture.finish(require_control=True)
        self.main = None

    def cleanup(self):
        # Failure cleanup is never reported as a successful/normal window exit.
        if self.main is not None:
            stop(self.main)
        if self.capture is not None:
            capture, self.capture = self.capture, None
            capture.finish(require_control=False)
        self.accessibility.close()


def manifest_checks(args):
    package = args.cli.parent.parent
    require(args.cli.name == "bin.js" and args.cli.parent.name == "lib", "not-stock-cli-entrypoint")
    require(not args.cli.is_relative_to(CHECKOUT) and not args.node.is_relative_to(CHECKOUT),
            "runtime-dependency-inside-worktree")
    manifests = []
    paths = [(package / "package.json", "@deepseek-ai/dsh", "0.2.2-rc.1"),
             (package.parent / "dsh-mcp-client" / "package.json", "@deepseek-ai/dsh-mcp-client", "0.2.2-rc.1"),
             (package.parent.parent / "@modelcontextprotocol" / "client" / "package.json",
              "@modelcontextprotocol/client", "2.2.0")]
    for path, name, version in paths:
        raw = path.read_bytes()
        data = json.loads(raw)
        require(data.get("name") == name and data.get("version") == version, "wrong-installed-runtime-manifest")
        if name == "@deepseek-ai/dsh":
            require(data.get("bin", {}).get("dsh") == "lib/bin.js", "manifest-does-not-select-stock-cli")
        manifests.append({"name": name, "version": version, "sha256": hashlib.sha256(raw).hexdigest()})
    require(args.sample.is_file() and not args.sample.is_symlink(), "missing-owned-readonly-sample")
    return {"manifests": manifests, "cliSha256": digest_file(args.cli), "entrySha256": digest_file(args.entry),
            "sample": {"file": args.sample.name, "sha256": digest_file(args.sample),
                       "expectedTool": TOOL, "publicEnvironment": {"F115_SAMPLE": "public"}}}


def private_bus(stack, root, name):
    path = root / name
    child = sp.Popen(["dbus-daemon", "--session", "--nofork", "--nopidfile",
                      "--address=unix:path=" + str(path), "--print-address=1"],
                     stdout=sp.PIPE, stderr=sp.DEVNULL)
    stack.callback(stop, child)
    address = line(child.stdout.fileno(), 5)
    require(address.split(",", 1)[0] == "unix:path=" + str(path), "unexpected-private-bus-address")
    return address, child.pid


def attest_bus(address, root, expected_pid=None):
    match = re.fullmatch(r"unix:path=([^,;]+)(?:,guid=[0-9a-f]+)?", address)
    require(match is not None, "non-private-bus-transport")
    path = Path(match.group(1))
    require(path.parent == root and path.resolve(strict=True) == path, "bus-outside-private-root")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.connect(str(path))
        pid, uid, _ = struct.unpack("3i", probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                         struct.calcsize("3i")))
    require(uid == os.getuid() and (expected_pid is None or pid == expected_pid), "wrong-private-bus-owner")
    proc = Path("/proc") / str(pid)
    require((proc / "exe").resolve(strict=True).name == "dbus-daemon"
            and int(proc_fields(pid)[1]) == os.getpid(), "bus-not-launched-by-private-worker")
    for namespace in ("pid", "net"):
        require(os.readlink(proc / "ns" / namespace) == os.readlink(Path("/proc/self/ns") / namespace),
                "bus-outside-private-namespace")
    return pid


def checkpoint(host, ui, patch, root, result, stage, enabled):
    result["phase"] = stage
    ui.row(enabled)
    saved = patch.check(enabled)
    observation = host.snapshot(root, expected=enabled, timeout=20)
    require(observation.get("tools") == ([TOOL] if enabled else []), "actual-tools-registry-did-not-change")
    pid = observation.get("pid")
    require(observation.get("ppid") == ui.main.pid and observation.get("node") == str(ui.processes.args.node),
            "observer-is-not-the-stock-direct-qt-child")
    args = ui.processes.args
    identity = ui.processes.identity(pid, args.node, ui.main.pid,
                                    [str(args.node), str(args.entry), *host.arguments(patch.home)])
    ui.processes.environment_matches(pid)
    evidence = {"stage": stage, "desktopPid": ui.main.pid, "saved": saved,
                "rows": ui.rows(), "host": identity, "tools": observation["tools"]}
    if "toolCalls" in observation:
        require(type(observation["toolCalls"]) is int and observation["toolCalls"] == 0,
                "mcp-tool-was-called")
        evidence["toolCalls"] = observation["toolCalls"]
    if enabled:
        evidence["sample"] = ui.processes.sample(pid)
        ui.sample_pids.add(evidence["sample"]["pid"])
    else:
        until("sample-running-while-disabled", lambda: ui.processes.nodes() == [pid])
    result["stages"].append(evidence)
    return identity


def journey(args, root, host, ui, result):
    patch = SavedPatch(args, Path(os.environ["DSH_HOME"]))
    entry = {"name": SERVER, "command": str(args.sample_command),
             "args": [str(args.sample), "--stdio", ARG_MARK], "env": {"F115_SAMPLE": "public", ENV_KEY: ENV_VALUE}}
    draft = json.dumps([entry], separators=(",", ":"), ensure_ascii=True)

    def cold_stage(name, enabled=None, virgin=False):
        result["phase"] = name
        ui.row(enabled)
        ui.processes.no_nodes()
        saved = patch.check(enabled, virgin=virgin)
        result["stages"].append({"stage": name, "desktopPid": ui.main.pid, "saved": saved,
                                  "rows": ui.rows(), "liveNodePids": []})
        return saved

    result["phase"] = "first-window"
    ui.start()
    ui.mcp(opening=True)
    cold_stage("before-draft", virgin=True)
    ui.draft(draft)
    cold_stage("draft-before-save", virgin=True)
    ui.logged_click(SAVE, 'save', 'saved-disabled')
    saved = cold_stage("saved-disabled", False)
    result['phase'] = 'rejected-marked-draft'
    ui.logged_click(READ, 'read-before-error', 'read')
    ui.draft(json.dumps([entry, entry], separators=(',', ':'), ensure_ascii=True))
    ui.logged_click(SAVE, 'error', 'rejected')
    ui.find('名称、可执行程序、参数或环境无效；只接受 stdio，不接受 URL、shell 命令行或重复名称。整批未保存。')
    require(cold_stage('rejected-unchanged', False) == saved, 'rejected-draft-altered-persisted-sample')
    ui.finish()

    result["phase"] = "cold-disabled-window"
    ui.start()
    ui.mcp(opening=True)
    cold = cold_stage("cold-read-disabled", False)
    require(cold == saved, "cold-read-did-not-preserve-disabled-entry-losslessly")
    result['phase'] = 'enable-cancel'
    ui.click('启用 ' + SERVER)
    ui.find('确认启用', action=True)
    ui.click('取消')
    ui.absent('确认启用')
    require(cold_stage('cancel-unchanged', False) == saved, 'cancel-modified-overlay')
    ui.start_engine()
    ui.mcp()
    disabled = checkpoint(host, ui, patch, root, result, 'started-disabled', False)
    ui.stop_engine(disabled, root)
    host.release(root)

    ui.mcp()
    ui.click('启用 ' + SERVER)
    ui.logged_click('确认启用', 'enable', 'enabled')
    enabled = cold_stage('enabled-awaiting-start', True)
    ui.start_engine()
    ui.mcp()
    live = checkpoint(host, ui, patch, root, result, 'started-enabled', True)
    require(live['pid'] != disabled['pid'], 'new-launch-reused-disabled-host')
    ui.stop_engine(live, root)
    host.release(root)
    ui.finish()

    result['phase'] = 'cold-enabled-window'
    ui.start()
    ui.mcp(opening=True)
    require(cold_stage('cold-read-enabled', True) == enabled, 'enabled-overlay-was-not-durable')
    ui.start_engine()
    ui.mcp()
    cold_live = checkpoint(host, ui, patch, root, result, 'cold-start-enabled', True)
    require(cold_live['pid'] != live['pid'], 'cold-start-reused-host')
    ui.stop_engine(cold_live, root)
    host.release(root)
    ui.mcp()
    ui.click('删除 ' + SERVER)
    ui.find('确认删除', action=True)
    ui.click('取消')
    ui.absent('确认删除')
    require(cold_stage('cancel-delete-unchanged', True) == enabled, 'cancel-delete-modified-overlay')
    ui.click('删除 ' + SERVER)
    ui.logged_click('确认删除', 'remove', 'removed')
    removed = cold_stage('removed', None)
    ui.finish()
    result["phase"] = "final-cold-window"
    ui.start()
    ui.mcp(opening=True)
    require(cold_stage("final-cold-read-empty") == removed, "deletion-not-durable-after-restart")
    ui.finish()


def startup_failure(args, root, host, ui, result):
    require(args.entry != args.cli, 'installed-managed-host-required')
    failure = HERE / 'startup-error.mjs'
    code = 41 if args.startup_failure == 'exit' else 42
    exits = root / 'f115-startup-exits.jsonl'
    result.update(case=args.startup_failure, failureSampleSha256=digest_file(failure), uiChecks=[])
    expected = [hashlib.sha256(os.fsencode(v)).hexdigest() for v in
                (args.sample_command, ARG_MARK, ENV_KEY, ENV_VALUE)]

    def inspect_ui(stage):
        nodes = ui.nodes()
        texts = {v for n in nodes for v in (n.text, n.name) if v}
        hits = DesktopOutput.hits('\n'.join(texts).encode())
        feedback = [v for v in texts if 'MCP' in v and ('失败' in v or '未能' in v)]
        info = {'stage': stage, 'nodes': len(nodes), 'markerHits': hits,
                'failed': bool(feedback), 'actionable': any('失败' in v and '重启' in v and '检查' in v for v in feedback),
                'registeredClaim': any('已注册' in v or '已加载工具' in v for v in texts),
                'messageHashes': [hashlib.sha256(v.encode()).hexdigest() for v in feedback]}
        result['uiChecks'].append(info)
        require(not any(hits.values()), 'marker-on-visible-surface')
        return info

    def configure(sample, flag, stage):
        patch = SavedPatch(args, root / 'dsh')
        patch.expected_config['args'] = [str(sample), flag, ARG_MARK]
        cfg = patch.expected_config
        ui.draft(json.dumps([{'name': SERVER, 'command': cfg['command'], 'args': cfg['args'], 'env': cfg['env']}],
                            separators=(',', ':'), ensure_ascii=True))
        inspect_ui(stage + '-draft')
        ui.logged_click(SAVE, stage + '-save', 'saved-disabled')
        ui.row(False)
        patch.check(False)
        ui.click('启用 ' + SERVER)
        ui.find('确认启用', action=True)
        inspect_ui(stage + '-confirmation')
        ui.logged_click('确认启用', stage + '-confirm', 'enabled')
        ui.row(True)
        return patch, patch.check(True)

    def failed_children(pid):
        children = [json.loads(line) for line in exits.read_bytes().splitlines()]
        require(children and all(row['ppid'] == pid and row['code'] == code and row['input'] == expected
                and row['stderrBytes'] == (0 if code == 41 else len(b'Local test server: startup failed.\n'))
                for row in children), 'failed-sample-input-or-status')
        return [{key: row[key] for key in ('pid', 'ppid', 'code', 'stderrBytes')} for row in children]

    result['phase'] = 'new-failing-configuration'
    ui.start()
    ui.mcp(opening=True)
    broken, saved = configure(failure, '--' + args.startup_failure, 'broken')
    ui.processes.no_nodes()
    require(not exits.exists(), 'sample-before-start')
    result['phase'] = 'failed-start'
    ui.start_engine()
    until('no-failed-child-exit', exits.is_file)
    snapshot = host.snapshot(root, expected=False)
    pid = snapshot['pid']
    identity = ui.processes.identity(pid, args.node, ui.main.pid,
                                     [str(args.node), str(args.entry), *host.arguments(broken.home)])
    ui.processes.environment_matches(pid)
    until('failed-child-still-running', lambda: ui.processes.nodes() == [pid])
    ui.find(RESTART, action=True)
    ui.wait('MCP startup failure on the engine page', lambda: any(
        'MCP stdio 服务加载失败' in v for n in ui.nodes() for v in (n.name, n.text)))
    engine = inspect_ui('failed-engine')
    children = failed_children(pid)
    # SDK 2.2.0 uses one disposable discovery process and one legacy session transport.
    require(len(children) == 2 and children[0]['pid'] != children[1]['pid'], 'unexpected-negotiation-or-retry')
    result['failureExits'] = children
    result['stages'].append({'stage': 'failed', 'host': identity, 'tools': snapshot['tools'],
                             'saved': saved, 'markersMatchedAtChild': True})
    ui.mcp()
    ui.row(True)
    require(broken.check(True) == saved, 'failure-altered-saved-entry')
    page = inspect_ui('failed-mcp')
    result['actionableFailure'] = engine['actionable'] and page['actionable']
    require(not engine['registeredClaim'] and not page['registeredClaim'], 'false-registration-claim')
    result['phase'] = 'correct-without-restart'
    corrected, replacement = configure(args.sample, '--stdio', 'repair')
    require(replacement['entryId'] == saved['entryId'] and replacement['sha256'] != saved['sha256'],
            'repair-not-same-entry')
    pending = host.snapshot(root, expected=False)
    require(pending['pid'] == pid and ui.processes.nodes() == [pid]
            and failed_children(pid) == children, 'unexpected-restart-or-retry')
    result['stages'].append({'stage': 'corrected-awaiting-restart', 'host': identity,
                             'tools': pending['tools'], 'saved': replacement})
    require(not inspect_ui('awaiting-restart')['failed'], 'old-failure-on-corrected-row')
    result['phase'] = 'explicit-restart'
    ui.stop_engine(identity, root, restart=True)
    host.release(root)
    ui.find(RESTART, action=True)
    require(not inspect_ui('restarted-engine')['failed'], 'stale-engine-error')
    ui.mcp()
    live = checkpoint(host, ui, corrected, root, result, 'recovered', True)
    require(live['pid'] != pid and failed_children(pid) == children, 'retry-or-old-incarnation')
    require(not inspect_ui('recovered-mcp')['failed'], 'stale-mcp-error')
    ui.stop_engine(live, root)
    host.release(root)
    ui.finish()


def worker(args):
    with ExitStack() as receivers:
        return _worker(args, receivers)


def _worker(args, receivers):
    result = {"feature": "F115", "status": "failed", "phase": "isolation",
              "desktops": [], "stages": [], "exits": []}
    try:
        root = Path(os.environ["F115_ROOT"])
        private_directory(root, root)
        require(Path.cwd() == root, "non-private-worker-working-directory")
        require("DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ
                and "DBUS_SESSION_BUS_ADDRESS" not in os.environ
                and "AT_SPI_BUS_ADDRESS" not in os.environ, "inherited-user-display-or-bus")
        for namespace, key in (("net", "F115_OUTER_NET"), ("pid", "F115_OUTER_PID"), ("mnt", "F115_OUTER_MNT")):
            require(os.readlink(Path("/proc/self/ns") / namespace) != os.environ[key],
                    "namespace-is-not-private")
        require(os.getpid() == 1 and os.readlink("/proc/1/ns/pid") == os.readlink("/proc/self/ns/pid"),
                "proc-is-not-mounted-for-private-pid-namespace")
        links = json.loads(sp.check_output(["ip", "-j", "link", "show"], stderr=sp.DEVNULL))
        require({row["ifname"] for row in links} == {"lo"}, "network-is-not-loopback-only")
        if 'UP' not in links[0]['flags']:
            sp.run(['ip', 'link', 'set', 'lo', 'up'], check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        result["phase"] = "runtime-manifests"
        result["runtime"] = manifest_checks(args)
        sys.path.insert(0, str(HERE))
        import host
        root_home = Path(os.environ["DSH_HOME"])
        private_directory(root_home, root)
        args.sample_command = root / COMMAND_MARK
        args.sample_command.symlink_to(args.node)
        require(ENV_KEY not in os.environ and args.sample_command.resolve(strict=True) == args.node,
                'marked-sample-not-owned')
        model = None
        if args.pair == 'chat':
            from chat import loopback
            model = receivers.enter_context(loopback(result))
        extra = host.prepare(root, root_home, node=args.node, cli=args.cli, entry=args.entry,
                             paired=args.pair in ('repair', 'remove'), model=model)
        official_home_patch = root_home / 'cordis.patch.yml'
        official_home_sha = digest_file(official_home_patch)
        require(type(extra) is dict and all(type(k) is str and type(v) is str for k, v in extra.items()),
                "invalid-passive-observer-environment")
        os.environ.update(extra)
        require(os.environ['HOME'] == str(root) and os.environ['DSH_HOME'] == str(root_home),
                'observer-changed-runtime-selection')
        for key in ENV_PATHS:
            path = Path(os.environ[key])
            require(path.is_absolute() and path.is_relative_to(root), "inherited-user-profile-directory")
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            private_directory(path, root)
        require(os.environ["LANG"] == os.environ["LC_ALL"] == "C.UTF-8", "x11-helper-locale-not-pinned")
        SavedPatch(args, root_home).check(virgin=True)
        with ExitStack() as stack:
            session, session_pid = private_bus(stack, root, "session-bus")
            system, system_pid = private_bus(stack, root, "system-bus")
            os.environ.update(DBUS_SESSION_BUS_ADDRESS=session, DBUS_SYSTEM_BUS_ADDRESS=system)
            boot_display(stack, root)
            display_pid = _private_environment(root)
            require(int(proc_fields(display_pid)[1]) == os.getpid(), "display-not-launched-by-private-worker")
            buses = [attest_bus(session, root, session_pid), attest_bus(system, root, system_pid),
                     attest_bus(os.environ["AT_SPI_BUS_ADDRESS"], root)]
            require(len(set(buses)) == 3, "private-buses-not-independent")
            result["isolation"] = {"freshPidNamespace": True, "freshNetworkNamespace": True,
                                   "freshMountNamespace": True, "loopbackOnly": True,
                                   "privateDisplayPid": display_pid, "privateBusPids": buses,
                                   "freshHomeAndDshHome": True, "helperLocale": os.environ["LC_ALL"], "desktopLocale": "zh_CN.UTF-8"}
            result["phase"] = "physical-window"
            ui = Window(args, root, result)
            stack.callback(ui.cleanup)
            if args.pair:
                from paired import journey as paired_journey
                paired_journey(args, root, host, ui, result, sys.modules[__name__], model=model)
            elif args.startup_failure:
                startup_failure(args, root, host, ui, result)
            else:
                journey(args, root, host, ui, result)
            require(digest_file(official_home_patch) == official_home_sha, 'managed-home-patch-was-modified')
            result['officialHomePatchUnchanged'] = True
            streams = [p for p in root.rglob('*') if p.is_file() and not p.is_symlink()
                       and (p.suffix == '.log' or 'logs' in p.relative_to(root).parts)]
            hits = [DesktopOutput.hits(p.read_bytes()) for p in streams]
            result['persistedLogs'] = {'files': len(streams), 'markerHits': {
                name: sum(row[name] for row in hits) for name in DesktopOutput.hits(b'')}}
            require(not any(result['persistedLogs']['markerHits'].values()), 'marker-in-persisted-log')
            require(manifest_checks(args) == result["runtime"], "runtime-or-readonly-sample-was-modified")
            if args.startup_failure or args.pair:
                require(streams, 'no-persisted-log-coverage')
                require(result['actionableFailure'], 'missing-actionable-startup-failure')
        if model is not None:
            model.verify()
            model.window.save(args.artifacts / 'chat.png')
        result.update(status="passed", phase="complete")
    except Exception as error:
        result["error"] = {"type": type(error).__name__}
        if isinstance(error, (Failure, OutputError)):
            result["error"]["reason"] = str(error)
        elif isinstance(error, AssertionError):
            # Only static test/control names, never a raw transport error or an input value.
            text = str(error)
            for prefix in ("Visible UI did not reach: ", "Ambiguous visible control: "):
                if text.startswith(prefix):
                    result["error"]["control"] = text[len(prefix):][:85]
                    break
    finally:
        (args.artifacts / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                                    encoding="utf-8")
    return 0 if result["status"] == "passed" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("app", "node", "cli", "artifacts"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument('--entry', type=Path, help='Installed managed start-host.mjs, if used')
    parser.add_argument('--qml-import', type=Path, help='Genuine GXTK7 QML import root')
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument('--startup-failure', choices=('exit', 'diagnostic'))
    scenario.add_argument('--pair', choices=('repair', 'remove', 'chat'))
    parser.add_argument("--private-worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for option in ("app", "node", "cli"):
        value = getattr(args, option)
        require(value.is_absolute(), "runtime-path-must-be-absolute")
        value = value.resolve(strict=True)
        require(value.is_file() and (option == "cli" or os.access(value, os.X_OK)), "invalid-runtime-file")
        setattr(args, option, value)
    args.entry = args.entry.resolve(strict=True) if args.entry is not None else args.cli
    args.sample = HERE / "readonly.mjs"
    if args.private_worker:
        return worker(args)
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=args.artifacts.resolve()))
    summary = args.artifacts / "result.json"
    code = None
    try:
        with tempfile.TemporaryDirectory(prefix="f115-", dir="/tmp") as temporary:
            root = Path(temporary)
            (root / "dsh").mkdir(mode=0o700)
            environment = {"PATH": str(args.node.parent) + ":/usr/bin:/bin", "HOME": temporary,
                           "USERPROFILE": temporary, "DSH_HOME": str(root / "dsh"),
                           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TMPDIR": temporary,
                           "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software",
                           "QT_QUICK_CONTROLS_STYLE": "Fusion", "QT_SCALE_FACTOR": "1",
                           "QT_ACCESSIBILITY": "1", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
                           "GTK_USE_PORTAL": "0", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                           "NO_COLOR": "1", "CI": "1", "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
                           "GXDE_DSH_NODE": str(args.node), "GXDE_DSH_CLI": str(args.cli), "F115_ROOT": temporary,
                           "F115_OUTER_NET": os.readlink("/proc/self/ns/net"),
                           "F115_OUTER_PID": os.readlink("/proc/self/ns/pid"),
                           "F115_OUTER_MNT": os.readlink("/proc/self/ns/mnt")}
            if args.qml_import:
                environment['QML_IMPORT_PATH'] = str(args.qml_import.resolve(strict=True))
            for key, name in (("DSH_AGENTS_HOME", "agents"), ("XDG_CONFIG_HOME", "config"),
                              ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                              ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "runtime"),
                              ("XDG_CONFIG_DIRS", "system-config")):
                environment[key] = str(root / name)
            command = ["unshare", "--user", "--map-root-user", "--mount", "--net", "--pid", "--fork",
                       "--mount-proc", "--kill-child", sys.executable, "-B", str(Path(__file__).resolve()),
                       "--private-worker"]
            for option in ("app", "node", "cli", "artifacts"):
                command.extend(["--" + option, str(getattr(args, option))])
            if args.startup_failure:
                command.extend(['--startup-failure', args.startup_failure])
            if args.pair:
                command.extend(['--pair', args.pair])
            if args.entry != args.cli:
                environment.pop('GXDE_DSH_NODE')
                environment.pop('GXDE_DSH_CLI')
                command.extend(['--entry', str(args.entry)])
            completed = sp.run(command, cwd=root, env=environment, stdin=sp.DEVNULL,
                               stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=240)
            code = completed.returncode
    except (OSError, sp.TimeoutExpired) as error:
        if not summary.exists():
            summary.write_text(json.dumps({"feature": "F115", "status": "failed", "phase": "private-launcher",
                                           "error": {"type": type(error).__name__}}) + "\n", encoding="utf-8")
    if summary.exists():
        result = json.loads(summary.read_bytes())
    else:
        result = {"feature": "F115", "status": "failed", "phase": "private-launcher",
                  "error": {"reason": "private-worker-produced-no-evidence"}}
    result["launcherExitCode"] = code
    if code != 0:
        result["status"] = "failed"
    summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("F115 evidence: " + str(args.artifacts), flush=True)
    return 0 if code == 0 and result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
