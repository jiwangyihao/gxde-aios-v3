#!/usr/bin/env python3
"""F014: close and reopen a shipping Qt workspace during one uncancelled DSH turn.

The parent supplies a fresh bwrap network/mount/PID namespace, Xvfb and session
bus. This driver never creates prompts through an API, changes QML state, or
repairs a draft from disk. Only the held text provider is advanced by protocol.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from ui import (Commands, Failure, Native, UI, attest_environment, digest, process,
                process_arguments, require, same_process, wait_for)

HERE = Path(__file__).resolve().parent
CLI_ARGUMENTS = ["web", "--no-open", "--host", "127.0.0.1", "--port", "0"]
OPENBOX_RC = """<?xml version="1.0"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <focus><focusNew>yes</focusNew><followMouse>no</followMouse></focus>
  <desktops><number>1</number></desktops>
  <keyboard><keybind key="A-F4"><action name="Close"/></keybind></keyboard>
</openbox_config>
"""


def safe(value):
    """Protocol launch links may be held in memory, never serialized as evidence."""
    if isinstance(value, dict):
        return {key: safe(item) for key, item in value.items()
                if key.lower() not in {"launchurl", "token", "cookie", "authorization", "password", "secret", "apikey"}}
    if isinstance(value, (list, tuple)):
        return [safe(item) for item in value]
    if isinstance(value, str):
        return re.sub(r"https?://[^\s\"<>]+", lambda match: match[0].split("?", 1)[0].split("#", 1)[0], value)
    return value


def error_record(error):
    result = {"atNs": time.monotonic_ns(), "type": type(error).__name__,
              "frames": [{"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
                         for frame in traceback.extract_tb(error.__traceback__)]}
    if isinstance(error, Failure):
        result["description"] = str(error)
    if hasattr(error, "get_dbus_name"):
        name = error.get_dbus_name() or ""
        if re.fullmatch(r"org\.freedesktop\.DBus\.Error\.[A-Za-z0-9_]+", name):
            result["dbusError"] = name
    if isinstance(error, OSError):
        result["errno"] = error.errno
    # Third-party exception strings and traceback source lines can contain credentials.
    return result


class Stream:
    """Drain original process output without ever persisting its potentially secret bytes."""
    def __init__(self, pipe, *, protocol=False):
        self.pipe, self.protocol = pipe, protocol
        self.lines = queue.Queue() if protocol else None
        self.sha = hashlib.sha256()
        self.bytes = 0
        self.signals = {}
        self.error = None
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._drain, daemon=True)
        self.thread.start()

    def _drain(self):
        try:
            while True:
                chunk = self.pipe.readline(8 * 1024 * 1024) if self.protocol else self.pipe.read(65536)
                if not chunk:
                    break
                with self.lock:
                    self.sha.update(chunk)
                    self.bytes += len(chunk)
                    for tag, pattern in (("qml-warning", rb"(?i)qml.*(?:error|warning)"),
                                         ("fatal", rb"(?i)fatal|segmentation fault|assertion.*failed"),
                                         ("warning", rb"(?i)warning"), ("error", rb"(?i)error")):
                        if re.search(pattern, chunk):
                            self.signals[tag] = self.signals.get(tag, 0) + 1
                if self.protocol:
                    if not chunk.endswith(b"\n"):
                        self.error = "oversized-or-incomplete-protocol-line"
                        break
                    self.lines.put(chunk)
        except OSError as error:
            self.error = {"type": type(error).__name__, "errno": error.errno}
        finally:
            if self.protocol:
                self.lines.put(None)
            self.pipe.close()

    def line(self, timeout):
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            raise Failure("Private fixture protocol timed out") from None
        require(line is not None, "Private fixture protocol closed unexpectedly")
        return line

    def snapshot(self):
        with self.lock:
            return {"bytes": self.bytes, "sha256": self.sha.hexdigest(),
                    "errorSignals": dict(self.signals), "readerError": self.error,
                    "drainComplete": not self.thread.is_alive(), "rawOutputPersisted": False}


class Child:
    instances = []

    def __init__(self, role, argv, report, *, cwd, env=None, protocol=False, supplied_link=False):
        self.record = {"role": role, "argv": list(map(str, argv)), "spawnNs": time.monotonic_ns(),
                       "suppliedEphemeralLaunchLink": supplied_link, "originalExitCode": None}
        report.setdefault("processes", []).append(self.record)
        self.child = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env,
                                      stdin=subprocess.PIPE if protocol else subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.record["pid"] = self.child.pid
        self.record["identity"] = process(self.child.pid)
        self.stdout = Stream(self.child.stdout, protocol=protocol)
        self.stderr = Stream(self.child.stderr)
        self.instances.append(self)

    @property
    def pid(self):
        return self.child.pid

    def poll(self):
        return self.child.poll()

    def wait(self, timeout=8):
        try:
            code = self.child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Failure("Original child did not exit within the observation deadline") from None
        self.record.update(exitObservedNs=time.monotonic_ns(), originalExitCode=code)
        self.stdout.thread.join(timeout=1)
        self.stderr.thread.join(timeout=1)
        self.refresh()
        return code

    def refresh(self):
        self.record.update(originalExitCode=self.poll(), stdout=self.stdout.snapshot(), stderr=self.stderr.snapshot())
        return self.record

    def terminate(self, reason):
        if self.poll() is None:
            self.record.setdefault("teardownActions", []).append({"atNs": time.monotonic_ns(),
                                                                  "signal": "SIGTERM", "reason": reason})
            self.child.terminate()
        try:
            return self.wait()
        except Failure:
            self.record.setdefault("teardownActions", []).append({"atNs": time.monotonic_ns(),
                                                                  "signal": "SIGKILL", "reason": "failed teardown timeout"})
            self.child.kill()
            self.wait(4)
            raise


class Host:
    def __init__(self, case, state, report):
        self.report = report
        self.entries = report.setdefault("protocol", [])
        self.process = Child("fixture-provider-observer", [os.environ["GXDE_DSH_NODE"], HERE / "host.mjs", case],
                             report, cwd=state, protocol=True)
        self.ready = self.receive("startup", timeout=45)
        require(self.ready.get("ready") is True and self.ready.get("case") == case,
                "Fixture did not announce the requested case")
        require(self.ready.get("providerPid") == self.process.pid, "Provider PID does not match the actual fixture")
        self.launch_url = self.ready.get("launchUrl")

    def receive(self, operation, timeout):
        entry = {"operation": operation, "receiveStartNs": time.monotonic_ns()}
        self.entries.append(entry)
        try:
            value = json.loads(self.process.stdout.line(timeout))
        except (ValueError, UnicodeError):
            raise Failure("Fixture stdout was not its JSON-lines protocol") from None
        require(isinstance(value, dict), "Fixture returned a non-object protocol reply")
        entry.update(receivedNs=time.monotonic_ns(), reply=safe(value))
        require(not value.get("error"), "Fixture reported an original protocol error")
        return value

    def ask(self, operation, *, phase=None, timeout=15):
        require(self.process.poll() is None, "The original fixture process exited")
        command = {"op": operation}
        if phase is not None:
            command["phase"] = phase
        sent = time.monotonic_ns()
        self.process.child.stdin.write(json.dumps(command).encode() + b"\n")
        self.process.child.stdin.flush()
        reply = self.receive(operation, timeout)
        self.entries[-1]["sentNs"] = sent
        return reply

    def observe(self, phase):
        result = self.ask("observe", phase=phase)
        require(not result.get("errors") and not result.get("model", {}).get("problem"),
                "Native host/model/observer reported an original error")
        return result

    def until(self, phase, predicate, timeout=15):
        return wait_for(phase, lambda: (value if predicate(value := self.observe(phase)) else None), timeout)


class Journey:
    def __init__(self):
        self.case = os.environ["F014_CASE"]
        require(self.case in ("resident", "exit", "owned"), "Unknown F014 case")
        self.output = Path(os.environ["F014_RUN"])
        self.state = Path(os.environ["F014_STATE"])
        self.output.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not (self.output / "window-turn.json").exists(), "Evidence directory was already used")
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.work = Path("/mnt/tmp") / ("f014-ui-" + self.case)
        self.app = Path(os.environ["F014_DESKTOP"]).resolve(strict=True)
        self.source = Path(os.environ["F014_SOURCE_ROOT"]) / "gxde-aios-desktop"
        require(self.source.resolve() == HERE.parents[1], "Fixture source root is not the assigned desktop worktree")
        self.report = {"feature": "F014", "case": self.case, "startNs": time.monotonic_ns(),
                       "ok": False, "scope": "private X11 / shipping Qt / actual local DSH",
                       "notClaimed": ["Wayland", "hardware desktop", "persistent drafts across process replacement"],
                       "boundaries": {}, "errors": [], "cleanup": {"actions": [], "errors": []}}
        self.commands = Commands(self.report)
        self.host = self.ui = self.native = None
        self.primary = self.wm = self.bus = None
        self.primaries = []
        self.owned_identity = self.host_identity = None
        self.original = self.xid = None
        self.spec = self.ready = None
        self.baseline = self.original_turn = self.original_call = None
        self.original_user = self.original_start = self.original_preparation = self.original_attempt = None
        self.phase = "setup"

    def save(self):
        for child in [self.primary, self.wm, self.bus, self.host.process if self.host else None]:
            if child:
                child.refresh()
        file = self.output / "window-turn.json"
        temporary = self.output / ".window-turn.json.tmp"
        with temporary.open("w") as stream:
            json.dump(safe(self.report), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(file)
        descriptor = os.open(self.output, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def bootstrap(self):
        self.report["privateRuntime"] = attest_environment(self.commands, self.state, self.output)
        self.work.mkdir(mode=0o700, exist_ok=False)
        for name in ("GXDE_DSH_LAUNCH_URL", "WAYLAND_DISPLAY", "QT_SCREEN_SCALE_FACTORS", "NO_AT_BRIDGE"):
            os.environ.pop(name, None)
        os.environ.update(LANG="C.UTF-8", LC_ALL="C.UTF-8", LANGUAGE="en_US:en", QT_QPA_PLATFORM="xcb",
                          QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1", QT_AUTO_SCREEN_SCALE_FACTOR="0",
                          QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1", QT_ACCESSIBILITY="1", GTK_USE_PORTAL="0")
        with self.app.open("rb") as binary:
            require(binary.read(4) == b"\x7fELF", "F014_DESKTOP must be the shipping ELF, not a test launcher")
            binary.seek(0)
            self.report["desktopSha256"] = hashlib.file_digest(binary, "sha256").hexdigest()
        self.native = Native(self.commands)
        self.report["trayBeforeLaunch"] = self.native.tray()
        root = self.commands.text("xprop", "-root", "_NET_SUPPORTING_WM_CHECK")
        require(not re.search(r"0x[1-9a-fA-F][0-9a-fA-F]*", root), "A window manager already owns the private display")
        config = self.work / "openbox.xml"
        config.write_text(OPENBOX_RC)
        self.wm = Child("private-openbox", ["openbox", "--sm-disable", "--config-file", config],
                        self.report, cwd=self.work)
        def window_manager():
            require(self.wm.poll() is None, "Openbox exited during private setup")
            text = self.commands.text("xprop", "-root", "_NET_SUPPORTING_WM_CHECK")
            match = re.search(r"0x[0-9a-fA-F]+", text)
            return int(match[0], 16) if match and int(match[0], 16) else None
        owner = wait_for("private Openbox ownership", window_manager)
        properties = self.commands.text("xprop", "-id", owner, "_NET_WM_NAME", "_NET_SUPPORTING_WM_CHECK")
        owner_pid = self.native.resource_pid(owner)
        require(owner_pid == self.wm.pid and "Openbox" in properties,
                "Private Openbox PID does not own the supporting window")
        self.report["openbox"] = {"identity": process(self.wm.pid), "ownerXid": owner, "xResourcePid": owner_pid,
                                   "config": OPENBOX_RC, "configSha256": digest(config.read_bytes()),
                                   "altF4Action": "Close (WM_DELETE_WINDOW), not Iconify"}
        address = "unix:path=" + str(self.work / "accessibility.sock")
        self.bus = Child("private-accessibility-bus", ["dbus-daemon", "--session", "--nofork", "--nopidfile",
                                                       "--address=" + address, "--print-address=1"],
                         self.report, cwd=self.work, protocol=True)
        announced = self.bus.stdout.line(6).decode().strip()
        require(announced.split(",", 1)[0] == address, "Accessibility bus address changed")
        os.environ["AT_SPI_BUS_ADDRESS"] = announced
        self.commands.run("xprop", "-root", "-f", "AT_SPI_BUS", "8s", "-set", "AT_SPI_BUS", announced)
        self.ui = UI(self.commands, self.native, self.output, self.source, self.report)
        self.host = Host(self.case, self.state, self.report)
        self.spec = self.host.ready["spec"]
        self.report["spec"] = self.spec
        require(all(isinstance(self.spec.get(key), str) and self.spec[key]
                    for key in ("title", "guardTitle", "prompt", "draft", "prefix", "middle", "suffix")),
                "Provider specification is incomplete")
        require(self.spec["title"] != self.spec["guardTitle"] and self.spec["draft"] != self.spec["prompt"],
                "Target/control and unsent draft must be distinct")

    def start_primary(self, role, intent, launch_url=None):
        env = dict(os.environ)
        env.pop("GXDE_DSH_LAUNCH_URL", None)
        if launch_url is not None:
            endpoint = urlsplit(launch_url)
            require(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1" and endpoint.port
                    and not endpoint.username, "Launch link is not the private local Host")
            env["GXDE_DSH_LAUNCH_URL"] = launch_url
        primary = Child(role, [self.app, "--" + intent], self.report, cwd=self.state / "work",
                        env=env, supplied_link=launch_url is not None)
        self.primaries.append(primary)
        self.primary = primary
        self.ui.pid = primary.pid
        identity = primary.record["identity"]
        require(identity and Path(identity["exe"]) == self.app, "Primary identity is not the shipping executable")
        require(identity["namespaces"] == self.report["privateRuntime"]["driver"]["namespaces"],
                "Qt primary escaped the private namespaces")
        def lock_owner():
            require(primary.poll() is None, "New Qt primary exited before owning its lock")
            matches = []
            for file in Path(os.environ["XDG_DATA_HOME"]).rglob("desktop.lock"):
                if file.read_text(errors="replace").splitlines()[:1] == [str(primary.pid)]:
                    matches.append(file)
            require(len(matches) <= 1, "Multiple primary locks match the new desktop")
            return matches[0] if matches else None
        lock = wait_for("exclusive desktop primary lock", lock_owner)
        primary.record["primaryLock"] = {"path": str(lock), "ownerPid": primary.pid, "inode": lock.stat().st_ino}
        return identity

    def forward_chat(self, role):
        env = dict(os.environ)
        env.pop("GXDE_DSH_LAUNCH_URL", None)
        secondary = Child(role, [self.app, "--chat"], self.report, cwd=self.state / "work", env=env)
        identity = secondary.record["identity"]
        require(identity and Path(identity["exe"]) == self.app, "Forwarded entry lacked an exact shipping process identity")
        require(secondary.wait(8) == 0, "Official --chat entry did not exit successfully as a secondary")
        require(self.primary.poll() is None and same_process(self.original, process(self.primary.pid)),
                "Official --chat replaced or lost the original primary")
        secondary.record["forwardingObserved"] = {"primary": process(self.primary.pid),
                                                   "launchLinkSupplied": False, "acknowledgedExitCode": 0}
        return secondary.record

    def close_settings(self):
        self.ui.key("Escape")
        controls = {self.ui.label("Main", text) for text in ("启动本机引擎", "重启本机引擎", "停止本机引擎")}
        wait_for("settings dialog dismissed", lambda: not any(node.name in controls for node in self.ui.nodes()))

    def attach_host(self):
        if self.case == "owned":
            require(self.host.ready.get("hostReady") is False and not self.host.launch_url,
                    "Owned case must start without an external launch link or Host")
            self.original = self.start_primary("owned-original-primary", "chat")
            self.xid = self.ui.mapped()
            self.ui.click(self.ui.label("Main", "连接 DSH"))
            self.ui.click(self.ui.label("Main", "启动本机引擎"))
            self.ready = self.host.ask("ready", timeout=45)
            require(self.ready.get("hostReady") is True, "Settings Start did not create a ready native Host")
            self.owned_identity = process(self.ready["hostPid"])
            require(self.owned_identity and self.owned_identity["parentPid"] == self.primary.pid,
                    "Local DSH CLI is not an actual child of the original Qt primary")
            argv = process_arguments(self.ready["hostPid"])
            require(Path(self.owned_identity["exe"]) == Path(os.environ["GXDE_DSH_NODE"]).resolve(strict=True)
                    and len(argv) == len(CLI_ARGUMENTS) + 2
                    and Path(argv[1]).resolve(strict=True) == Path(os.environ["GXDE_DSH_CLI"]).resolve(strict=True)
                    and argv[2:] == CLI_ARGUMENTS,
                    "Settings Start did not launch the installed Node/DSH CLI with production arguments")
            self.report["ownedCli"] = {"identity": self.owned_identity, "argv": argv,
                                        "startedBy": "physical Settings / Start local engine"}
            self.ui.find(self.ui.label("Main", "停止本机引擎"), action=True)
            self.close_settings()
        else:
            self.ready = self.host.ready
            require(self.ready.get("hostReady") is True and self.host.launch_url,
                    "External case needs its independently owned native Host")
            self.original = self.start_primary("external-original-primary", "daemon" if self.case == "resident" else "chat",
                                               self.host.launch_url)
            if self.case == "resident":
                self.report["initialChatEntry"] = self.forward_chat("resident-initial-forwarded-chat")
            self.xid = self.ui.mapped()
        require(self.ready["sessionId"] != self.ready["guardId"], "Target and control native IDs collided")
        require(self.ready["spec"] == self.spec, "Host readiness changed the provider specification")
        self.host_identity = process(self.ready["hostPid"])
        require(self.host_identity and self.host_identity["namespaces"] == self.original["namespaces"],
                "Native Host is not in the private namespaces")
        identity = self.ready.get("identity", {})
        require(identity.get("pid") == self.host_identity["pid"]
                and int(identity.get("startTicks", -1)) == self.host_identity["startTicks"]
                and identity.get("executable") == self.host_identity["exe"],
                "Host protocol identity differs from /proc identity")
        if self.case != "owned":
            require(self.host_identity["pid"] != self.primary.pid
                    and self.host_identity["parentPid"] != self.primary.pid,
                    "External Host accidentally became desktop-owned")
        self.report["nativeHost"] = {"identity": self.host_identity, "origin": self.ready["origin"],
                                      "sessionId": self.ready["sessionId"], "guardId": self.ready["guardId"],
                                      "defaultSessionId": self.ready.get("defaultSessionId")}
        self.ui.find(self.ui.label("Main", "DSH 已连接"))
        self.report["trayAtStart"] = self.native.tray()
        self.ui.choose(self.spec["guardTitle"])
        control = self.ui.state(self.spec)
        require(control["draft"] == "" and not control["stoppable"], "Fresh control has a draft or active turn")
        self.require_binding(control, self.spec["guardTitle"], self.ready["guardId"])
        self.report["freshGuardView"] = control
        self.ui.choose(self.spec["title"])
        target = self.ui.state(self.spec)
        require(target["draft"] == "" and not target["stoppable"], "Fresh target has a draft or active turn")
        self.require_binding(target, self.spec["title"], self.ready["sessionId"])
        self.baseline = self.host.observe("fresh-target-before-prompt")
        require(not self.baseline["running"] and not self.baseline["model"]["calls"]
                and not any(event["type"] == "user/message" for event in self.baseline["events"]),
                "Target was not fresh before its one physical prompt")
        self.report["baseline"] = self.baseline

    def require_binding(self, state, title, session_id):
        name = self.ui.label("ChatNavigation", "打开会话：%1").replace("%1", title)
        rows = [row for row in state["rowBindings"] if row["name"] == name]
        require(len(rows) == 1 and rows[0]["description"].endswith(" · " + session_id),
                "Visible conversation row is not bound to the original native ID")

    def invariants(self, observation, *, completed=False, middle=False):
        require(observation["sessionId"] == self.ready["sessionId"]
                and observation["guardId"] == self.ready["guardId"]
                and observation["hostPid"] == self.ready["hostPid"]
                and observation["origin"] == self.ready["origin"], "Native turn changed its Host or session identity")
        host_process = process(self.ready["hostPid"])
        require(same_process(self.host_identity, host_process), "Original Host process was replaced or exited")
        if self.case == "owned":
            require(host_process["parentPid"] == self.original["pid"],
                    "The real owned CLI was reparented away from its original Qt owner")
        guard = observation["guard"]
        require(guard["unchanged"] is True and guard["running"] is False
                and guard["sha256"] == self.baseline["guard"]["sha256"]
                and guard["eventCount"] == self.baseline["guard"]["eventCount"],
                "Control session changed during the target's window journey")
        calls = observation["model"]["calls"]
        require(len(calls) == 1 and calls[0]["originalPrompt"] is True and calls[0]["originalPromptCount"] == 1
                and calls[0]["unsentDraftReceived"] is False and not calls[0].get("aborted")
                and calls[0]["toolDefinitions"] == 0 and calls[0]["modelMatches"] and calls[0]["stream"],
                "The original prompt/model request was duplicated, aborted or contaminated by the draft")
        call = calls[0]
        require(call["sessionId"] == self.ready["sessionId"] and call["sentPrefix"] is not None,
                "Model prefix did not belong to the native target")
        if self.original_call is None:
            self.original_call = call["id"]
        require(call["id"] == self.original_call, "A different model request replaced the original held request")
        turn = observation["turn"]
        require(type(turn) is int, "Original native turn is not a numeric turn identity")
        if self.original_turn is None:
            self.original_turn = turn
        require(turn == self.original_turn, "Native turn was restarted or replaced")
        baseline_ids = {row["id"] for row in self.baseline["wire"]}
        side_effects = {"session/cancel", "session/steer", "session/enqueue", "session/fork", "session/create",
                        "session/rename", "session/delete", "session/archive", "commands/execute",
                        "$events/result", "userQuestions/answer"}
        delta = [row for row in observation["wire"] if row["id"] not in baseline_ids]
        prompts = [row for row in delta if row["method"] == "session/prompt"]
        require(len(prompts) == 1 and prompts[0]["status"] == 200 and prompts[0]["reader"] == "desktop",
                "Exactly one accepted physical desktop prompt must reach the Host")
        require(not any(row["method"] in side_effects or
                        (re.search(r"policy|permission|approval", row["method"], re.I) and
                         re.match(r"set|update|apply|decide|answer|grant|revoke|reset", row["method"].rsplit("/", 1)[-1], re.I))
                        for row in delta), "Cancel, queue, policy, approval, tool or other mutation was observed")
        counts = observation["counts"]
        require(all(counts[key] == 1 for key in ("prompts", "userRecords", "modelCalls", "modelReceipts",
                                                "llmStreamHooks", "turnsStarted"))
                and all(counts[key] == 0 for key in ("cancels", "toolCalls", "toolResults", "approvalsAsked",
                                                    "approvalsDecided", "eventReplies", "questionReplies",
                                                    "commandExecutions", "policyWrites", "desktopSessionCreates",
                                                    "assistantAttempts")),
                "Native counters show replay, cancellation, retry or a side effect")
        users = [event for event in observation["events"]
                 if event["type"] == "user/message" and event.get("source") == "user"]
        starts = [event for event in observation["events"] if event["type"] == "turn/start"]
        require(len(users) == len(starts) == 1 and users[0].get("text") == self.spec["prompt"]
                and users[0].get("requestId") and users[0].get("messageId")
                and starts[0].get("turn") == self.original_turn,
                "Original user message, request or turn-start identity changed")
        require(prompts[0].get("requestId") == users[0]["requestId"],
                "Physical prompt request does not match the native user message")
        user_identity = {key: users[0][key] for key in ("seq", "requestId", "messageId")}
        start_identity = {key: starts[0][key] for key in ("seq", "turn")}
        if self.original_user is None:
            self.original_user, self.original_start = user_identity, start_identity
        require(user_identity == self.original_user and start_identity == self.original_start,
                "Original user message/sequence/request or turn-start sequence was rewritten")
        baseline_seq = max((event["seq"] for event in self.baseline["events"]), default=-1)
        require(not any(re.match(r"(?:tool|approval|policy|permission)/", event["type"])
                        for event in observation["events"] if event["seq"] > baseline_seq),
                "A policy, approval or tool side effect occurred")
        prepared = observation["prepared"]
        require(len(prepared) == 1 and prepared[0]["sessionId"] == self.ready["sessionId"]
                and prepared[0]["routeMatches"] and prepared[0]["id"] == call["preparationId"],
                "Native model preparation was duplicated, rerouted or crossed sessions")
        attempts = {frame["attempt"] for frame in observation["frames"]}
        require(len(attempts) == 1 and None not in attempts
                and all(frame["sessionId"] == self.ready["sessionId"] for frame in observation["frames"]),
                "The assistant stream changed attempt identity or crossed sessions")
        if self.original_attempt is None:
            self.original_attempt, self.original_preparation = next(iter(attempts)), prepared[0]["id"]
        require(attempts == {self.original_attempt} and prepared[0]["id"] == self.original_preparation,
                "The original assistant attempt or preparation was replaced")
        if middle:
            require(call["sentMiddle"] is not None and any(frame.get("sha256") == digest(self.spec["middle"].encode())
                                                           for frame in observation["frames"]),
                    "Distinctive middle was not observed in the original native assistant stream")
        if completed:
            terminal = observation["terminal"]
            require(not observation["running"] and terminal and terminal["turn"] == self.original_turn
                    and terminal["reason"] == "completed" and terminal.get("cause") is None,
                    "Original turn did not finish with its native completed outcome")
            require(call["sentMiddle"] is not None and call["sentSuffix"] is not None
                    and call["sentPrefix"] < call["sentMiddle"] < call["sentSuffix"],
                    "Model segments were not emitted in the required held-request order")
            require(observation["assistantText"] == self.spec["prefix"] + self.spec["middle"] + self.spec["suffix"],
                    "Final native assistant text is not the exact original reply")
            endings = [event for event in observation["events"] if event["type"] == "turn/end"]
            require(len(endings) == 1 and endings[0]["reason"] == "completed"
                    and endings[0].get("cause") is None, "Original terminal event was duplicated or rewritten")
        else:
            require(observation["running"] is True and observation["terminal"] is None
                    and not call["closed"] and call["sentSuffix"] is None and observation["model"]["pending"],
                    "Original request was not still running and held before terminal release")

    def boundary(self, name, *, present=True, middle=False, completed=False, xid=None):
        self.phase = name
        start = time.monotonic_ns()
        before = self.host.observe(name + "-before-screen")
        self.invariants(before, completed=completed, middle=middle)
        native = self.native.state(self.primary.pid, self.xid if xid is None else xid, self.ui.title)
        if not present:
            require(not native["mappedChatXids"] and native["mapState"] != "IsViewable"
                    and not native["iconic"] and not native["netHidden"],
                    "The main window was not genuinely absent during the provider advance")
            if self.case == "exit":
                require(not native["exists"] and native["process"] is None and self.primary.poll() == 0,
                        "The originally exited surface/process reappeared before relaunch")
            else:
                require(native["exists"] and native["mapState"] == "IsUnMapped"
                        and same_process(self.original, native["process"]),
                        "The hidden original native surface/process was destroyed while absent")
        image = self.ui.snapshot(name, self.spec, native, present=present)
        after = self.host.observe(name + "-after-screen")
        self.invariants(after, completed=completed, middle=middle)
        native_after = self.native.state(self.primary.pid, self.xid if xid is None else xid, self.ui.title)
        if not present:
            require(not native_after["mappedChatXids"] and native_after["mapState"] == native["mapState"]
                    and native_after["exists"] == native["exists"] and not native_after["iconic"],
                    "The main window reappeared or changed native lifetime during its absent screenshot")
        record = {"startNs": start, "capturedNs": time.monotonic_ns(),
                  "native": native, "nativeAfter": native_after, "screenAndView": image,
                  "hostBefore": before, "hostAfter": after,
                  "primaryExitCode": self.primary.poll(), "hostProcess": process(self.ready["hostPid"]),
                  "tray": self.native.tray()}
        self.report["boundaries"][name] = record
        self.save()
        return record

    def await_absent(self):
        def absent():
            value = self.native.state(self.primary.pid, self.xid, self.ui.title)
            return value if not value["mappedChatXids"] and value["mapState"] != "IsViewable" else None
        value = wait_for("ordinary close removing the mapped workspace", absent)
        require(not value["iconic"] and not value["netHidden"], "Ordinary close only minimized the window")
        if self.case == "exit":
            require(self.primary.wait(8) == 0, "No-tray bare --chat did not naturally exit zero")
            value = self.native.state(self.primary.pid, self.xid, self.ui.title)
            require(not value["exists"] and value["process"] is None, "Exited primary retained its native surface or process")
        else:
            require(self.primary.poll() is None and same_process(self.original, value["process"])
                    and value["exists"] and value["mapState"] == "IsUnMapped" and not value["managed"],
                    "Resident close destroyed its XID or exited instead of withdrawing the same native surface")
        if self.case == "owned":
            require(same_process(self.owned_identity, process(self.ready["hostPid"])),
                    "Normal close killed or replaced the actual owned CLI")
        self.report["absentNative"] = value

    @staticmethod
    def anchor_comparison(before, after):
        left = {str(anchor["folio"]): (anchor["x"], anchor["y"]) for anchor in before["anchors"]}
        right = {str(anchor["folio"]): (anchor["x"], anchor["y"]) for anchor in after["anchors"]}
        same = len(left) >= 3 and left.keys() == right.keys() and all(
            abs(left[key][0] - right[key][0]) <= 2 and abs(left[key][1] - right[key][1]) <= 2 for key in left)
        return {"before": left, "after": right, "sameVisibleFolioCoordinates": same,
                "sameTranscriptRegion": before["transcript"]["rect"] == after["transcript"]["rect"],
                "sameTranscriptPixels": before["transcript"]["pixelsSha256"] == after["transcript"]["pixelsSha256"]}

    def run(self):
        self.bootstrap()
        self.attach_host()
        self.phase = "one-physical-prompt"
        self.ui.put_draft(self.spec["prompt"], "only-model-prompt")
        self.ui.input("submit-original-prompt", sessionId=self.ready["sessionId"])
        self.ui.click(self.ui.label("ChatComposer", "发送"))
        held = self.host.until("original-prefix-held", lambda value: value["running"] and value["model"]["calls"]
                               and value["model"]["calls"][0]["sentPrefix"] is not None)
        self.invariants(held)
        self.ui.find(self.ui.stop_name, action=True)
        self.ui.put_draft(self.spec["draft"], "unsent-volatile-draft")
        self.ui.establish_anchor(self.spec, self.xid, self.report.setdefault("viewSetup", {}))
        before = self.boundary("before-close")
        before_view = before["screenAndView"]
        require(before_view["ui"]["draft"] == self.spec["draft"] and before_view["ui"]["stoppable"],
                "Before-close UI did not show the original running turn and exact unsent draft")
        self.report["closeAction"] = {"atNs": time.monotonic_ns(), "method": "physical Openbox Alt+F4",
                                       "originalPid": self.primary.pid, "originalXid": self.xid}
        self.ui.close_window(self.xid)
        self.await_absent()
        self.boundary("absent-prefix-held", present=False)
        self.report["advance"] = {"startNs": time.monotonic_ns(), "reply": self.host.ask("advance")}
        require(self.report["advance"]["reply"].get("ok") is True, "Provider did not accept the middle barrier advance")
        self.host.until("middle-observed-while-absent", lambda value: value["model"]["calls"][0]["sentMiddle"] is not None
                        and any(frame.get("sha256") == digest(self.spec["middle"].encode()) for frame in value["frames"]))
        self.boundary("absent-middle-held", present=False, middle=True)
        old_xid, old_primary = self.xid, self.original
        no_input_since = len(self.ui.inputs)
        self.report["reopenRequestedNs"] = time.monotonic_ns()
        if self.case == "exit":
            new = self.start_primary("external-relaunched-primary", "chat", self.host.launch_url)
            require(not same_process(old_primary, new) and new["pid"] != old_primary["pid"],
                    "Relaunch did not create a new process identity")
        else:
            self.report["reopenChatEntry"] = self.forward_chat("reopen-forwarded-chat")
        self.xid = self.ui.mapped()
        self.ui.find(self.ui.draft_name)
        first = self.boundary("reopened-first-no-input", middle=True)
        self.ui.find(self.ui.label("Main", "DSH 已连接"))
        self.ui.find(self.ui.label("ChatNavigation", "打开会话：%1").replace("%1", self.spec["title"]))
        connected = self.boundary("reopened-connected-no-input", middle=True)
        require(len(self.ui.inputs) == no_input_since, "Input occurred before the original reopened UI was recorded")
        native = connected["native"]
        require(native["exists"] and native["mapState"] == "IsViewable" and native["ownerPid"] == self.primary.pid
                and native["managed"] and not native["iconic"], "Official reopen did not map the primary workspace")
        if self.case != "exit":
            require(self.xid == old_xid and same_process(old_primary, native["process"]),
                    "Formal reopen did not retain the original native surface and process")
        self.report["surfaceIdentity"] = {"originalXid": old_xid, "reopenedXid": self.xid,
                                           "numericXidReused": self.xid == old_xid,
                                           "sameProcess": same_process(old_primary, native["process"]),
                                           "sameNativeLifetime": self.case != "exit",
                                           "originalDestroyedBeforeRelaunch": self.case == "exit"}
        automatically_selected = self.spec["title"] in connected["screenAndView"]["ui"]["currentTitles"]
        self.report["targetRecovery"] = {"automatic": automatically_selected,
                                          "firstReadInputSerial": first["screenAndView"]["inputSerial"],
                                          "navigationRequired": not automatically_selected}
        if not automatically_selected:
            require(self.case == "exit", "The retained in-memory view lost its selected original conversation")
            self.report["targetRecovery"]["navigation"] = {"atNs": time.monotonic_ns(),
                                                            "method": "physical original session row click after both untouched captures"}
            self.ui.choose(self.spec["title"])
        self.ui.find(self.ui.stop_name, action=True)
        reopened = self.boundary("reopened-original-still-running", middle=True)
        reopened_view = reopened["screenAndView"]
        self.require_binding(reopened_view["ui"], self.spec["title"], self.ready["sessionId"])
        require(reopened_view["ui"]["stoppable"], "Reopened original conversation did not visibly show generation in progress")
        self.report["draftBehavior"] = {"before": before_view["ui"]["draft"],
                                        "firstUntouched": first["screenAndView"]["ui"]["draft"],
                                        "originalTargetAfterRecovery": reopened_view["ui"]["draft"],
                                        "retainedInProcessViewStateExpected": self.case != "exit", "draftReinjected": False}
        comparison = self.anchor_comparison(before_view, reopened_view)
        self.report["viewComparison"] = comparison
        if self.case == "exit":
            require(reopened_view["ui"]["draft"] == "", "New process unexpectedly recovered a supposedly volatile draft")
            self.report["draftBehavior"]["observedOutcome"] = "volatile draft lost across process exit; never recreated"
        else:
            require(reopened_view["ui"]["draft"] == self.spec["draft"]
                    and comparison["sameVisibleFolioCoordinates"] and comparison["sameTranscriptRegion"]
                    and reopened_view["ui"]["jump"], "Retained in-memory draft or non-tail transcript view changed")
            self.report["draftBehavior"]["observedOutcome"] = "same in-memory draft and transcript anchor retained"
        self.save()
        self.report["release"] = {"startNs": time.monotonic_ns(), "afterObservedRunningBoundary": "reopened-original-still-running",
                                   "reply": self.host.ask("release")}
        require(self.report["release"]["reply"].get("ok") is True, "Provider did not release the same held request")
        final = self.host.until("original-native-completion", lambda value: value["terminal"] is not None and not value["running"])
        self.invariants(final, completed=True, middle=True)
        wait_for("visible stop control removed after original completion",
                 lambda: not any(node.name == self.ui.stop_name for node in self.ui.nodes()))
        completed = self.boundary("completed-original-no-input", completed=True, middle=True)
        require(completed["screenAndView"]["ui"]["draft"] == reopened_view["ui"]["draft"],
                "Completing the original turn consumed or rewrote the unsent draft")
        if completed["screenAndView"]["ui"]["jump"]:
            self.ui.click(self.ui.jump_name)
        tail = self.boundary("completed-tail-inspection", completed=True, middle=True)
        visible_text = " ".join(" ".join(tail["screenAndView"]["ocrLines"]).split())
        require(self.spec["suffix"].strip() in visible_text,
                "The transcript screenshot does not show the full original final receipt")
        self.report["finalNativeOutcome"] = final
        require(sum(record["kind"] == "submit-original-prompt" for record in self.ui.inputs) == 1,
                "Driver did not use exactly one physical composer submission")
        self.report["turnWindowVerdict"] = {"passed": True, "recordedNs": time.monotonic_ns(),
                                            "originalTurn": self.original_turn, "originalModelCall": self.original_call,
                                            "originalReason": final["terminal"]["reason"],
                                            "originalCause": final["terminal"].get("cause"),
                                            "cleanupNotPartOfSuccessfulEdge": True}
        self.save()  # Durable edge evidence precedes even the authorized resident daemon teardown.

    def cleanup_action(self, name, action):
        entry = {"name": name, "startNs": time.monotonic_ns()}
        self.report["cleanup"]["actions"].append(entry)
        try:
            entry["result"] = action()
        except Exception as error:
            entry["error"] = error_record(error)
            self.report["cleanup"]["errors"].append({"action": name, **entry["error"]})
        entry["endNs"] = time.monotonic_ns()
        self.save()

    def stop_owned(self):
        require(self.ui and self.primary and self.primary.poll() is None, "Original Qt owner is unavailable for explicit Stop")
        windows = self.native.windows(self.primary.pid, self.ui.title)
        if not windows:
            self.forward_chat("cleanup-forwarded-chat")
            self.xid = self.ui.mapped()
        names = {node.name for node in self.ui.nodes()}
        stop = self.ui.label("Main", "停止本机引擎")
        if stop not in names:
            connected = self.ui.label("Main", "DSH 已连接")
            self.ui.click(connected if connected in names else self.ui.label("Main", "连接 DSH"))
        self.ui.click(stop)
        wait_for("actual owned CLI exit after explicit Settings Stop",
                 lambda: not same_process(self.owned_identity, process(self.owned_identity["pid"])))
        require(self.primary.poll() is None, "Explicit Stop also exited the Qt primary")
        stopped = self.host.observe("owned-after-explicit-stop")
        require(stopped["hostAlive"] is False and stopped["cached"] is True,
                "Observer still reports a live owned Host after explicit Stop")
        result = {"method": "physical Settings / Stop local engine", "originalCli": self.owned_identity,
                  "cliNoLongerAlive": True, "qtStillAlive": process(self.primary.pid),
                  "nativeStopObservation": stopped,
                  "note": "CLI is Qt-owned; its original exit outcome comes from the native observer, not waitpid here"}
        self.close_settings()
        return result

    def normal_close_primary(self):
        self.ui.close_window(self.xid)
        code = self.primary.wait(8)
        require(code == 0, "Post-completion normal last-window close did not exit zero")
        return {"method": "physical Alt+F4 after completed-turn evidence", "originalExitCode": code,
                "originalXid": self.xid,
                "after": self.native.state(self.primary.pid, self.xid, self.ui.title)}

    def quit_host(self):
        reply = self.host.ask("quit", timeout=20)
        code = self.host.process.wait(10)
        self.report["cleanup"]["hostQuit"] = {"reply": reply, "originalFixtureExitCode": code}
        require(reply.get("bye") is True and reply.get("ok") is True and code == 0,
                "Native Host/model/observer quit did not complete normally")
        return self.report["cleanup"]["hostQuit"]

    def cleanup(self, succeeded):
        self.report["cleanup"].update(startNs=time.monotonic_ns(), afterProvenCompletion=succeeded)
        if not succeeded and self.host and self.ready and self.host.process.poll() is None:
            self.cleanup_action("preserve-original-failure-observation",
                                lambda: self.host.observe("failure-before-cleanup"))
        if self.case == "owned" and self.owned_identity and same_process(self.owned_identity, process(self.owned_identity["pid"])):
            self.cleanup_action("explicit-owned-stop" if succeeded else "failure-cleanup-explicit-owned-stop", self.stop_owned)
        if self.primary and self.primary.poll() is None:
            if succeeded and self.case == "resident":
                self.cleanup_action("post-verdict-resident-daemon-teardown",
                                    lambda: {"originalExitCode": self.primary.terminate("authorized post-verdict no-tray daemon teardown"),
                                             "normalExitClaimed": False, "notTheCloseReopenEdge": True})
            elif succeeded:
                self.cleanup_action("post-completion-normal-last-window-close", self.normal_close_primary)
            else:
                self.cleanup_action("failed-journey-qt-teardown",
                                    lambda: {"originalExitCode": self.primary.terminate("failed journey cleanup, never a passed lifecycle edge"),
                                             "normalExitClaimed": False})
        if self.host and self.host.process.poll() is None:
            self.cleanup_action("native-host-model-observer-quit", self.quit_host)
        if self.host and self.host.process.poll() is None:
            self.cleanup_action("failed-fixture-teardown",
                                lambda: self.host.process.terminate("failed native fixture quit; not success"))
        # Secondary failures and original primaries are never relabelled as acknowledged forwarding.
        for primary in self.primaries:
            if primary.poll() is None:
                self.cleanup_action("remaining-failed-primary-teardown",
                                    lambda child=primary: child.terminate("earlier cleanup failed; not success"))
            primary.refresh()
        if self.ui:
            self.cleanup_action("close-read-only-accessibility-client", self.ui.close)
        if self.wm and self.wm.poll() is None:
            self.cleanup_action("private-openbox-exit",
                                lambda: {"entryExitCode": self.commands.run("openbox", "--exit").returncode,
                                         "originalExitCode": self.wm.wait(6)})
        if self.wm and self.wm.poll() is None:
            self.cleanup_action("failed-window-manager-teardown",
                                lambda: self.wm.terminate("private infrastructure teardown after failed exit"))
        if self.bus and self.bus.poll() is None:
            self.cleanup_action("private-accessibility-bus-teardown",
                                lambda: {"originalExitCode": self.bus.terminate("private infrastructure teardown"),
                                         "notProductLifecycle": True})
        for child in Child.instances:
            if child.poll() is None:
                self.cleanup_action("unsettled-child-failure-teardown",
                                    lambda current=child: current.terminate("incomplete startup or earlier cleanup; not success"))
            child.refresh()
        self.report["cleanup"]["endNs"] = time.monotonic_ns()


def main(journey_type=Journey):
    os.umask(0o077)
    journey = None
    try:
        journey = journey_type()
        succeeded = False
        try:
            journey.run()
            succeeded = True
        except Exception as error:
            journey.report["errors"].append({"phase": journey.phase, **error_record(error)})
            journey.save()
        finally:
            journey.cleanup(succeeded)
        journey.report["ok"] = succeeded and not journey.report["cleanup"]["errors"]
        journey.report["endNs"] = time.monotonic_ns()
        journey.report["driverRequestedExitCode"] = 0 if journey.report["ok"] else 1
        journey.save()
        print(json.dumps({"case": journey.case, "ok": journey.report["ok"], "evidence": "window-turn.json"}), flush=True)
        return journey.report["driverRequestedExitCode"]
    except Exception as error:
        record = error_record(error)
        if journey is not None:
            journey.report["errors"].append({"phase": "driver-or-cleanup", **record})
            journey.report["ok"] = False
            journey.save()
        print(json.dumps({"ok": False, "error": record}), flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
