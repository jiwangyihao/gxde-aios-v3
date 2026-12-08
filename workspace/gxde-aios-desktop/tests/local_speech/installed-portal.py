#!/usr/bin/env python3
"""Witness local speech in an existing CMake-installed Portal, not a QtTest app.

Example (no build or install is performed):
  /usr/bin/python3 -B installed-portal.py --prefix /private/desktop-install \
    --runtime /private/prepared-host --clipboard /private/build/tests/portal_drag_source \
    --evidence-dir /private/evidence \
    --qml-import /private/sdk/lib/qt6/qml --library-path /private/sdk/lib

Requires system bwrap, Xvfb, Openbox, D-Bus, xdotool, xprop, strace,
the repository Qt clipboard carrier, FFplay with Flite/SDL disk, and Python gi,
dbus and PIL. Missing infrastructure returns 77. A product/acceptance failure
returns 1; invalid inputs return 2.
The ownership mode observes official preparation, two real speech waves, and
native cancellation/host switching alongside unrelated audio; no old suite runs.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
NAMESPACES = ("user", "mnt", "pid", "net", "ipc", "uts")
PROGRAMS = ("bwrap", "Xvfb", "openbox", "dbus-run-session", "dbus-daemon",
            "xdotool", "xprop", "strace", "ffplay")
DESKTOP_ID = "gxde-aios-portal.desktop"
ROUTE = "/api/gxde-portal/v1/staging"
ENGLISH = "F044 owned English acceptance.\n" + (
    "This private synthetic note checks an explicit start and a keyboard cancellation. "
    "No personal information or model request is involved. " * 14)
HAN = "F044 owned Han acceptance.\n这是自有的合成中文文本。这里只检查本地语音边界，不连接模型。"
PCM_LIMIT = 256 * 1024
SECRETS: set[str] = set()
LABELS = {
    "add": ("添加文本", "Add text"),
    "input": ("待暂存文本", "Text to stage"),
    "save": ("保存", "Save"),
    "read": ("朗读", "Read aloud"),
    "preview": ("朗读预览", "Read-aloud preview"),
    "start": ("开始朗读", "Start reading"),
    "stop": ("停止朗读", "Stop reading"),
    "close": ("关闭", "Close"),
    "ready": ("本机暂存服务", "Local staging service"),
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest_file(path, length=None):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while length is None or length > 0:
            chunk = stream.read(1024 * 1024 if length is None else min(length, 1024 * 1024))
            if not chunk:
                break
            result.update(chunk)
            if length is not None:
                length -= len(chunk)
        require(length in (None, 0), "PCM prefix disappeared while hashing")
    return result.hexdigest()


def fingerprint(path):
    path = Path(path)
    info = path.stat()
    return {"path": str(path), "resolved": str(path.resolve(strict=True)),
            "bytes": info.st_size, "sha256": digest_file(path),
            "device": info.st_dev, "inode": info.st_ino}


def safe(value):
    text = str(value)
    for secret in SECRETS:
        text = text.replace(secret, "[private capability]")
    return re.sub(r"https?://[^\s\"'<>]*[?&]token=[^\s\"'<>]*", "[private launch URL]", text)


def save(path, value):
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    require(safe(text) == text, "Refusing to persist a launch capability")
    Path(path).write_text(text, encoding="utf-8")


def until(description, predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while True:
        result = predicate()
        if result:
            return result
        require(time.monotonic() < deadline, "Timed out: " + description)
        time.sleep(0.06)


def line(pipe, timeout=12):
    deadline = time.monotonic() + timeout
    result = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        require(remaining > 0 and select.select([pipe.fileno()], [], [], remaining)[0],
                "Private child protocol timed out")
        byte = os.read(pipe.fileno(), 1)
        require(byte, "Private child exited before its protocol receipt")
        if byte == b"\n":
            return result.decode("utf-8")
        result += byte
        require(len(result) < 64 * 1024, "Unbounded private child protocol")


def identity(pid):
    proc = Path("/proc") / str(pid)
    try:
        status = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        executable = (proc / "exe").stat()
        return {"pid": pid, "parentPid": int(status[1]), "startTicks": int(status[19]),
                "executable": os.readlink(proc / "exe"), "device": executable.st_dev,
                "inode": executable.st_ino,
                "argv": (proc / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0"),
                "namespaces": {name: os.readlink(proc / "ns" / name) for name in NAMESPACES}}
    except (FileNotFoundError, ProcessLookupError):
        return None


def attest(config):
    current = {name: os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES}
    require(all(current[name] != config["outer_namespaces"][name] for name in NAMESPACES),
            "Refusing a non-private namespace")
    require(not Path("/dev/snd").exists(), "Refusing a seat with physical audio devices")
    interfaces = {row.split(":", 1)[0].strip()
                  for row in Path("/proc/net/dev").read_text().splitlines()[2:]}
    require(interfaces == {"lo"}, "Refusing a network with non-loopback interfaces")
    return current


class Drain:
    """Raw process diagnostics may contain capabilities; retain counts/hashes only."""
    def __init__(self, pipe):
        self.pipe, self.count, self.sha = pipe, 0, hashlib.sha256()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        while chunk := self.pipe.read(8192):
            self.count += len(chunk)
            self.sha.update(chunk)

    def finish(self):
        self.thread.join(timeout=2)
        return {"bytes": self.count, "sha256": self.sha.hexdigest(),
                "drained": not self.thread.is_alive(), "rawPersisted": False}


class Recorder:
    def __init__(self, root):
        self.root = Path(root)
        self.children = []
        self.events = (self.root / "commands.jsonl").open("a", encoding="utf-8")

    def event(self, kind, **fields):
        row = {"kind": kind, "atNs": time.time_ns(), "monotonicNs": time.monotonic_ns(), **fields}
        encoded = json.dumps(row, ensure_ascii=False)
        require(safe(encoded) == encoded, "Refusing a capability in command evidence")
        self.events.write(encoded + "\n")
        self.events.flush()

    def run(self, argv, allowed=(0,), *, binary=False, **kwargs):
        argv = list(map(str, argv))
        self.event("command", argv=argv)
        try:
            result = sp.run(argv, stdout=sp.PIPE, stderr=sp.PIPE, timeout=5, **kwargs)
        except sp.TimeoutExpired:
            self.event("command-timeout", argv=argv, timeoutSeconds=5)
            raise RuntimeError("Private command timed out: " + Path(argv[0]).name) from None
        stdout = ({"bytes": len(result.stdout), "sha256": hashlib.sha256(result.stdout).hexdigest()}
                  if binary else safe(result.stdout.decode(errors="replace")))
        self.event("command-exit", argv=argv, exitCode=result.returncode, stdout=stdout,
                   stderr=safe(result.stderr.decode(errors="replace")))
        require(result.returncode in allowed, "Private X11 command failed: " + Path(argv[0]).name)
        return result.stdout if binary else result.stdout.decode().strip()

    def start(self, argv, *, env=None, cwd=None, protocol=False, pass_fds=()):
        argv = list(map(str, argv))
        self.event("process-launch", argv=argv)
        process = sp.Popen(argv, env=env, cwd=cwd, stdin=sp.PIPE if protocol else sp.DEVNULL,
                           stdout=sp.PIPE, stderr=sp.PIPE, pass_fds=pass_fds)
        drains = [Drain(process.stderr)]
        if not protocol:
            drains.append(Drain(process.stdout))
        row = {"process": process, "argv": argv, "drains": drains}
        self.children.append(row)
        self.event("process-started", argv=argv, identity=identity(process.pid))
        return process

    def stop(self, process, *, orderly=False):
        row = next(row for row in self.children if row["process"] is process)
        if row.get("finished"):
            return process.returncode
        if orderly and process.stdin and not process.stdin.closed:
            process.stdin.close()
        if process.poll() is None:
            if not orderly:
                self.event("owned-process-signal", pid=process.pid, signal="SIGTERM")
                process.terminate()
            try:
                process.wait(timeout=5)
            except sp.TimeoutExpired:
                self.event("owned-process-signal", pid=process.pid, signal="SIGKILL")
                process.kill()
                process.wait(timeout=3)
        self.event("process-exit", pid=process.pid, argv=row["argv"], exitCode=process.returncode,
                   diagnostics=[drain.finish() for drain in row["drains"]])
        row["finished"] = True
        return process.returncode

    def close(self):
        for row in reversed(self.children):
            self.stop(row["process"])
        self.events.close()


class NativePortal:
    """The existing native fixture plus read-only HTTP observation, never a store writer."""
    def __init__(self, config, recorder, seat):
        home = seat / "portal-service"
        home.mkdir(mode=0o700)
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), M9_TEST_HOME=str(home),
                   DSH_HOME=str(home / "dsh"), DSH_AGENTS_HOME=str(home / "agents"))
        self.recorder = recorder
        self.observation_path = home / "speech-observations.jsonl"
        command = [config["node"], config["fixture"]]
        if config["speechSession"] == "ownership":
            command.append("--observe-speech")
        self.child = recorder.start(command, env=env, cwd=home, protocol=True)
        ready = line(self.child.stdout)
        require(ready.startswith("PORTAL_TEST_READY "), "Native Portal did not announce readiness")
        self.launch_url = json.loads(ready[len("PORTAL_TEST_READY "):])["url"]
        address = urlsplit(self.launch_url)
        query = parse_qs(address.query, strict_parsing=True)
        require(address.scheme == "http" and address.hostname == "127.0.0.1" and address.port
                and not address.username and not address.fragment and set(query) == {"token"}
                and len(query["token"]) == 1, "Invalid native loopback launch capability")
        SECRETS.add(self.launch_url)
        SECRETS.add(query["token"][0])
        self.port = address.port
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", address.path + "?" + address.query)
            response = connection.getresponse()
            require(response.status in (302, 303), "Native DSH token-to-cookie exchange failed")
            cookies = [value.split(";", 1)[0] for key, value in response.getheaders()
                       if key.lower() == "set-cookie" and value.startswith("dsh-auth-")]
            require(len(cookies) == 1, "Native DSH did not return one authentication cookie")
            self.cookie = cookies[0]
            SECRETS.add(self.cookie)
            response.read(64 * 1024)
        finally:
            connection.close()
        recorder.event("native-portal-ready", pid=self.child.pid, nativeCookieExchange=True,
                       transport="real DSH/Portal HTTP", rawCapabilityPersisted=False)
        row = next(row for row in recorder.children if row["process"] is self.child)
        row["drains"].append(Drain(self.child.stdout))

    def snapshot(self, phase):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", ROUTE, headers={"Cookie": self.cookie})
            response = connection.getresponse()
            raw = response.read(1024 * 1024 + 1)
            require(response.status == 200 and len(raw) <= 1024 * 1024, "Native staging read failed")
            body = json.loads(raw)
            require(body.get("ok") is True and isinstance(body.get("snapshot", {}).get("items"), list),
                    "Native staging did not return its public snapshot")
        finally:
            connection.close()
        save(self.recorder.root / (phase + "-service.json"), body)
        self.recorder.event("public-service-read", phase=phase, method="GET", path=ROUTE,
                            revision=body["snapshot"]["revision"], sha256=hashlib.sha256(raw).hexdigest())
        return body["snapshot"]

    def speech_observations(self):
        rows = ([json.loads(row) for row in self.observation_path.read_text().splitlines()]
                if self.observation_path.exists() else [])
        if len(rows) != getattr(self, "observation_count", -1):
            save(self.recorder.root / "speech-preparation-observations.json", rows)
            self.observation_count = len(rows)
        return rows

    def close(self):
        if self.observation_path.exists():
            self.speech_observations()
        require(self.recorder.stop(self.child, orderly=True) == 0, "Native Portal shutdown failed")


def gio_launch(config_path):
    """Short-lived supervisor: Gio executes the unmodified installed desktop entry."""
    config = json.loads(Path(config_path).read_text())
    attest(config)
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix
        desktop_type = GioUnix.DesktopAppInfo
    except (ValueError, ImportError):
        desktop_type = Gio.DesktopAppInfo
    capability = json.loads(sys.stdin.readline())["launch"]
    context = Gio.AppLaunchContext()
    context.setenv("GXDE_DSH_LAUNCH_URL", capability)
    entry = desktop_type.new(DESKTOP_ID)
    require(entry is not None and Path(entry.get_filename()).resolve() == Path(config["desktop"]),
            "Gio XDG discovery did not select the installed desktop entry")
    require(entry.should_show(), "Installed Portal desktop entry is hidden")
    require(entry.get_commandline() == "gxde-aios-desktop --portal",
            "Installed desktop entry does not launch the official --portal application")
    executable = shutil.which(entry.get_executable())
    require(executable and os.path.samefile(executable, config["binary"]),
            "Gio would execute something other than the installed ELF")
    pids = []
    def launched(_entry, pid, _data):
        pids.append(int(pid))
    # DO_NOT_REAP_CHILD lets this supervisor retain the real application's exit.
    # Keep application stdout in the diagnostic hash stream, not the private
    # supervisor protocol. No raw native diagnostic can reach the evidence log.
    protocol_fd = os.dup(1)
    try:
        os.dup2(2, 1)
        require(entry.launch_uris_as_manager([], context,
                GLib.SpawnFlags.SEARCH_PATH | GLib.SpawnFlags.DO_NOT_REAP_CHILD,
                None, None, launched, None), "Gio failed to launch the installed entry")
    finally:
        os.dup2(protocol_fd, 1)
        os.close(protocol_fd)
    context.unsetenv("GXDE_DSH_LAUNCH_URL")
    del capability
    require(len(pids) == 1, "Gio did not report exactly one installed application PID")
    pid = pids[0]
    binary = Path(config["binary"]).stat()
    def installed_process():
        observed = identity(pid)
        return observed if observed and (observed["device"], observed["inode"]) == (binary.st_dev, binary.st_ino) \
            and observed["argv"][1:] == ["--portal"] else None
    observed = until("installed ELF process identity", installed_process, 4)
    print(json.dumps({"event": "launched", "identity": observed, "desktop": config["desktop"],
                      "desktopSha256": digest_file(config["desktop"]), "via": "Gio.DesktopAppInfo"}), flush=True)
    status = None
    while status is None:
        done, value = os.waitpid(pid, os.WNOHANG)
        if done:
            status = value
            break
        if select.select([sys.stdin], [], [], 0.1)[0]:
            sys.stdin.readline()  # EOF or a line requests cleanup of this exact child only.
            current = identity(pid)
            if current and current["startTicks"] == observed["startTicks"]:
                os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                done, value = os.waitpid(pid, os.WNOHANG)
                if done:
                    status = value
                    break
                time.sleep(0.04)
            if status is None:
                os.kill(pid, signal.SIGKILL)
                _, status = os.waitpid(pid, 0)
    print(json.dumps({"event": "application-exit", "pid": pid,
                      "exitCode": os.waitstatus_to_exitcode(status)}), flush=True)
    return 0


class Application:
    def __init__(self, config, recorder, host, number):
        self.config, self.recorder, self.number = config, recorder, number
        self.pcm = Path(config["seat"]) / f"application-{number}.pcm"
        self.trace = recorder.root / f"application-{number}.trace"
        env = dict(os.environ, SDL_DISKAUDIOFILE=str(self.pcm))
        command = [config["programs"]["strace"], "-ff", "-q" if config["speechSession"] == "ownership" else "-qq", "-ttt", "-s", "256",
                   "-e", "trace=process", "-o", self.trace, "--", "/usr/bin/python3", "-B",
                   config["script"], "--launch", config["config"]]
        self.launcher = recorder.start(command, env=env, protocol=True)
        self.launcher.stdin.write((json.dumps({"launch": host.launch_url}) + "\n").encode())
        self.launcher.stdin.flush()
        receipt = json.loads(line(self.launcher.stdout))
        require(receipt.get("event") == "launched", "Missing Gio installed-process receipt")
        self.original = receipt["identity"]
        self.pid = self.original["pid"]
        require(self.original["namespaces"] == identity(os.getpid())["namespaces"],
                "Installed application escaped the private namespaces")
        save(recorder.root / f"application-{number}-identity.json", receipt)
        recorder.event("installed-application", **receipt)
        self.closed = False

    def stable(self):
        current = identity(self.pid)
        require(current is not None and all(current[key] == self.original[key]
                for key in ("pid", "startTicks", "executable", "device", "inode", "argv", "namespaces")),
                "Original installed application PID/executable changed")
        return current

    def speech_processes(self):
        self.stable()
        result = []
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal():
                continue
            row = identity(int(proc.name))
            if row and row["parentPid"] == self.pid and Path(row["executable"]).name in ("ffplay", "espeak-ng"):
                result.append(row)
        return result

    def speech_execs(self):
        result = []
        for path in sorted(self.recorder.root.glob(self.trace.name + ".*")):
            pending = ""
            for raw in path.read_text(errors="replace").splitlines():
                if "execve" not in raw:
                    continue
                if "<unfinished ...>" in raw:
                    pending = raw.replace("<unfinished ...>", "")
                    continue
                if "resumed>" in raw:
                    raw = pending + raw.split("resumed>", 1)[1]
                    pending = ""
                if re.search(r'execve(?:at)?\(.*"[^"\n]*/(?:ffplay|espeak-ng)"', raw):
                    result.append({"trace": path.name, "line": raw,
                                   "success": bool(re.search(r"= 0\s*$", raw))})
        return result

    def quiet(self, phase, *, size, exec_count, duration=0.8):
        samples = []
        deadline = time.monotonic() + duration
        while True:
            processes = self.speech_processes()
            current = self.pcm.stat().st_size if self.pcm.exists() else 0
            samples.append({"atNs": time.monotonic_ns(), "bytes": current,
                            "speechPids": [row["pid"] for row in processes]})
            require(not processes and current == size, phase + ": unexpected speech process/output")
            if time.monotonic() >= deadline:
                break
            time.sleep(0.04)
        executions = self.speech_execs()
        require(len(executions) == exec_count, phase + ": unexpected speech execution attempt")
        self.recorder.event("quiet-interval", phase=phase, samples=samples, speechExecs=executions)

    def close(self):
        if self.closed:
            return
        self.launcher.stdin.close()
        exit_receipt = json.loads(line(self.launcher.stdout, 8))
        require(exit_receipt.get("event") == "application-exit" and exit_receipt["pid"] == self.pid,
                "Missing original installed-process exit receipt")
        self.recorder.event("installed-application-exit", **exit_receipt)
        self.exit_code = exit_receipt["exitCode"]
        require(self.recorder.stop(self.launcher, orderly=True) == 0, "Gio/strace supervisor failed")
        self.closed = True


class UI:
    def __init__(self, app, recorder, config):
        # Reuse the existing read-only AT-SPI adapter; it exposes no mutating APIs.
        sys.path.insert(0, str(HERE.parent))
        from attachments.desktop import _Accessibility
        self.accessibility = _Accessibility()
        self.app, self.recorder, self.config = app, recorder, config
        self.xdotool = config["programs"]["xdotool"]
        def mapped():
            windows = self.command("search", "--all", "--onlyvisible", "--pid", app.pid,
                                   "--name", "^(传送门|Portal) · GXDE AIOS", allowed=(0, 1)).split()
            require(len(windows) <= 1, "Ambiguous installed Portal window")
            return windows[0] if windows else None
        self.xid = until("installed --portal native window", mapped, 15)
        require(int(self.command("getwindowpid", self.xid)) == app.pid, "Portal window has the wrong PID")
        self.command("windowsize", "--sync", self.xid, 1100, 900,
                     "windowmove", "--sync", self.xid, 20, 40,
                     "windowraise", self.xid, "windowfocus", "--sync", self.xid)
        self.find("ready", action=False)

    def command(self, *args, allowed=(0,)):
        return self.recorder.run([self.xdotool, *args], allowed=allowed)

    def nodes(self):
        self.app.stable()
        return [node for node in self.accessibility.nodes(self.app.pid) if node.visible]

    def matching(self, key, *, action=False):
        names = LABELS.get(key, (key,))
        return [node for node in self.nodes() if node.name in names
                and (not action or "Action" in node.interfaces)]

    def find(self, key, *, action=True):
        def one():
            nodes = self.matching(key, action=action)
            require(len(nodes) <= 1, "Ambiguous public GUI control: " + key)
            return nodes[0] if nodes else None
        return until("public GUI control: " + key, one)

    def click_node(self, node):
        require(node.visible and node.enabled, "GUI target is not visible/enabled: " + node.name)
        self.recorder.event("physical-click", name=node.name, rect=node.rect, pid=self.app.pid)
        x, y, width, height = node.rect
        self.command("mousemove", x + width // 2, y + height // 2, "click", 1)

    def click(self, key, *, action=True):
        self.click_node(self.find(key, action=action))

    def key(self, sequence):
        self.recorder.event("physical-key", key=sequence, pid=self.app.pid)
        self.command("key", "--clearmodifiers", sequence)

    def stage(self, host, text, phase, *, paste_directly=False):
        payload = Path(self.config["seat"]) / ("clipboard-" + phase + ".txt")
        payload.write_text(text, encoding="utf-8")
        clipboard = self.recorder.start([self.config["clipboard"], "--offer-text", payload], protocol=True)
        try:
            require(line(clipboard.stdout).strip() == "ready", "Owned Qt clipboard carrier did not become ready")
            expected = hashlib.sha256(text.encode()).hexdigest()
            def offered():
                raw = self.recorder.run([self.config["clipboard"], "--read-clipboard"], binary=True)
                return hashlib.sha256(raw).hexdigest() == expected
            until("owned UTF-8 X11 clipboard", offered)
            self.recorder.event("owned-clipboard", bytes=len(text.encode()), sha256=expected)
            if paste_directly:
                self.click_node(until("Portal paste control", lambda: next((node for node in self.nodes()
                    if node.name in ("粘贴原始图片、文件或文本", "Paste original images, files, or text")
                    and node.enabled and "Action" in node.interfaces), None)))
                until("direct paste staged the owned source", lambda: any(row.get("text") == text
                      for row in host.snapshot(phase + "-paste")["items"]))
            else:
                self.click("add")
                self.click("input", action=False)
                self.key("ctrl+v")
                until("public editor contains complete owned text",
                      lambda: self.find("input", action=False).text.replace("\u2029", "\n") == text)
                self.click("save")
                until("native save receipt closes editor", lambda: not self.matching("input"))
            snapshot = host.snapshot(phase)
            matches = [row for row in snapshot["items"] if row.get("text") == text]
            require(len(matches) == 1, "GUI save did not persist exactly one owned text through real Portal")
            return matches[0]
        finally:
            self.recorder.stop(clipboard)
            payload.unlink()

    def preview(self, item, text, phase, *, flite=True):
        # A physical click in the row's text area selects only that item. Then
        # activate the primary DeskActionTile, not its context-menu alternative.
        self.click(item["name"], action=False)
        expected_names = ("选择 " + item["name"], "Select " + item["name"])
        until("owned row selection", lambda: any(node.name in expected_names and node.states & (1 << 4)
                                               for node in self.nodes()))
        self.recorder.event("read-aloud-activation", path="primary-action-tile", itemId=item["id"])
        self.click("read")
        preview = self.find("preview", action=False)
        require(preview.text.replace("\u2029", "\n") == text,
                "Read-aloud alone did not open the complete populated preview")
        if flite:
            require(any("Flite" in (node.text or node.name) for node in self.nodes()),
                    "Private selected speech backend is not real FFplay/Flite")
        self.capture(phase)
        return preview

    def messages(self):
        return "\n".join(dict.fromkeys(node.text or node.name for node in self.nodes()))

    def inactive(self):
        if self.find("stop").enabled:
            return False
        messages = self.messages()
        return not any(phrase in messages for phrase in ("正在朗读…", "Reading aloud…"))

    def actionable(self):
        return any(re.search(r"安装|检查|可使用|install|check|use eSpeak", node.text or node.name, re.I)
                   and re.search(r"eSpeak|FFplay|Flite|引擎|engine", node.text or node.name, re.I)
                   for node in self.nodes())

    def dismiss(self):
        self.click("close")
        until("operable Close dismisses preview", lambda: not self.matching("preview"))
        require(self.find("add").enabled, "Portal is not operable after Close")

    def capture(self, phase):
        from PIL import ImageGrab
        geometry = dict(line.split("=", 1) for line in self.command("getwindowgeometry", "--shell", self.xid).splitlines()
                        if "=" in line)
        x, y, width, height = (int(geometry[key]) for key in ("X", "Y", "WIDTH", "HEIGHT"))
        require(width > 100 and height > 100 and x >= 0 and y >= 0, "Invalid private screenshot geometry")
        path = self.recorder.root / (phase + ".png")
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ["DISPLAY"]) as image:
            image.save(path)
        nodes = [{"name": node.name, "text": node.text, "rect": node.rect, "states": node.states,
                  "enabled": node.enabled} for node in self.nodes()]
        save(self.recorder.root / (phase + "-ui.json"), {"pid": self.app.pid, "window": self.xid,
                                                        "rect": [x, y, width, height], "nodes": nodes})
        self.recorder.event("private-screenshot", phase=phase, **fingerprint(path))

    def failure_snapshot(self, exception_type, _error, _traceback):
        if exception_type is not None and not self.app.closed:
            try:
                self.capture(f"failure-application-{self.app.number}")
                if self.app.pcm.exists():
                    sample = pcm_sample(self.app.pcm, self.recorder.root / f"failure-{self.app.number}-sample.pcm")
                    self.recorder.event("failure-pcm", **sample)
            except Exception as error:
                self.recorder.event("failure-capture-error", error=type(error).__name__)
        return False

    def close(self):
        self.accessibility.close()


def nonzero_pcm_tail(path):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - PCM_LIMIT))
        return any(stream.read(PCM_LIMIT))


def pcm_sample(path, destination):
    size = path.stat().st_size
    with path.open("rb") as stream:
        offset = max(0, size - PCM_LIMIT)
        stream.seek(offset)
        sample = stream.read(size - offset)
    destination.write_bytes(sample)
    return {"totalBytes": size, "sampleOffset": offset, "sampleBytes": len(sample),
            "nonzeroSample": any(sample), "fullSha256": digest_file(path, size),
            "sample": fingerprint(destination)}


def tooltip_journey(ui, host, locale):
    expected = ({"en_US": ["Read aloud", "Local action", "Click to process selected staged items, or drag original files, images, or text here"],
                 "zh_CN": ["朗读", "本机操作", "点击处理选中的暂存内容，或拖入原始文件、图片或文本"]})[locale]
    original = "F044-TIP %1 · %2 原文"
    item = ui.stage(host, original, "tooltip-sample")
    tile = ui.find("read")
    require(tile.enabled and tile.name == expected[0], "Wrong localized read-aloud button")

    def hints():
        return [n for n in ui.nodes() if n.name.splitlines()[:1] == [tile.name] and len(n.name.splitlines()) > 1]

    ui.command("mousemove", 1, 1)
    until("tooltip hidden before hover", lambda: not hints())
    x, y, width, height = tile.rect
    ui.command("mousemove", x + width // 2, y + height // 2)
    hint, = until("read-aloud tooltip after hover", hints)
    lines = hint.name.splitlines()
    ui.capture("read-aloud-tooltip")
    require(lines == expected, "Unexpected visible tooltip: " + repr(lines))
    require(not ui.matching("preview") and not ui.app.speech_execs(), "Hover opened the preview or launched speech")
    saved = host.snapshot("after-tooltip")["items"]
    require(len(saved) == 1 and saved[0]["id"] == item["id"] and saved[0]["text"] == original,
            "Hover changed the staged text")
    return {"locale": locale, "lines": lines, "tooltipRect": hint.rect, "tileRect": tile.rect,
            "originalTextUnchanged": True, "speechExecutions": 0}


def apply_speech_theme(theme):
    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "GXDE"
    settings.mkdir(exist_ok=True)
    with (settings / "gxde-aios-desktop.conf").open("x", encoding="utf-8") as file:
        file.write(f"[ChatAppearance]\nscheme={theme}\n")


def title_journey(config, recorder, host, report):
    from title_surface import check_paint

    theme = config["title_scheme"]
    apply_speech_theme(theme)
    email = "speech-title@example.invalid"
    text = ENGLISH + "\n" + email
    with ExitStack() as stack:
        app = Application(config, recorder, host, 1)
        stack.callback(app.close)
        ui = UI(app, recorder, config)
        stack.callback(ui.close)
        stack.push(ui.failure_snapshot)
        english = ui.stage(host, text, "title-english-saved")
        ui.stage(host, HAN, "title-other-saved")  # Same two-row layout as the installed report.
        ui.preview(english, text, "title-preview")
        app.quiet("title-preview-idle", size=0, exec_count=0)
        ui.click("start")
        until("real reading state", lambda: ui.find("stop").enabled and app.speech_processes()
              and app.pcm.is_file() and nonzero_pcm_tail(app.pcm))
        ui.capture("title-reading")
        ui.key("Escape")
        until("Escape restores the read-aloud action", lambda: not ui.matching("preview")
              and ui.find("read").states & (1 << 12))
        until("speech stopped with the preview", lambda: not app.speech_processes())
        ui.capture("title-dismissed")
        report["titlePixels"] = check_paint(recorder.root, theme)
        ui.click("Extract links and email addresses")
        until("underlying extraction action returns the staged email", lambda: any(
              n.text == email and "Text" in n.interfaces for n in ui.nodes()))
        report.update(scheme=theme, focusReturned=True, extractedEmail=True, installedPid=app.pid)


def extraction_result_journey(ui, host, locale):
    action, title, field = {
        "en_US": ("Extract links and email addresses", "Extracted links and email addresses", "Local processing result"),
        "zh_CN": ("提取链接与邮箱", "提取的链接与邮箱", "本地处理结果"),
    }[locale]
    email = "Reader+%1@Example.invalid"
    url = "https://Example.invalid/A%2Fb?q=%E4%B8%AD&tag=Mixed"
    original = f"合成原文 %1 · %2\nContact: {email}\n链接：{url}。"
    item = ui.stage(host, original, "extraction-input")
    before = host.snapshot("before-extraction")
    ui.click(action)
    ui.command("mousemove", 1, 1)
    output = ui.find(field, action=False)
    dialogs = [n for n in ui.accessibility.nodes(ui.app.pid, role="dialog") if n.visible]
    require(len(dialogs) == 1, "Expected one visible extraction result dialog")
    dialog = dialogs[0]
    x, y, width, height = dialog.rect
    ox, oy, ow, oh = output.rect
    require(x <= ox and y <= oy and ox + ow <= x + width and oy + oh <= y + height,
            "Result field is outside the observed dialog")
    value = output.text.replace("\u2029", "\n")
    ui.capture("extracted-result")
    require(dialog.name == title, "Unexpected extraction result title: " + repr(dialog.name))
    require(value == email + "\n" + url, "Extracted email or URL changed")
    after = host.snapshot("after-extraction")
    require(before == after and after["items"] == [item] and item["text"] == original,
            "Extraction changed the staged original")
    return {"locale": locale, "title": dialog.name, "text": value, "itemId": item["id"],
            "revision": after["revision"], "dialogRect": dialog.rect, "fieldRect": output.rect}


def journey(config, recorder, host, seat, report):
    control = None
    with ExitStack() as stack:
        app = Application(config, recorder, host, 1)
        stack.callback(app.close)
        ui = UI(app, recorder, config)
        stack.callback(ui.close)
        stack.push(ui.failure_snapshot)
        report["originalInstalledProcess"] = app.original
        if config["speechSession"]:
            if config["speechSession"] == "ownership":
                from ownership import exercise
                exercise(ui, host, seat, report)
            else:
                from speech_session import exercise
                exercise(ui, host, seat, report, config["speechSession"])
            return
        if config["referenceInfo"]:
            from file_info import exercise
            exercise(ui, host, report)
            return
        if config["resultContent"]:
            from result_content import exercise
            exercise(ui, host, report, config["resultContent"])
            return
        if config["resultLocale"]:
            report["extractedResult"] = extraction_result_journey(ui, host, config["resultLocale"])
            return
        if config["tooltipLocale"]:
            report["tooltip"] = tooltip_journey(ui, host, config["tooltipLocale"])
            return
        english = ui.stage(host, ENGLISH, "english-saved")
        han = ui.stage(host, HAN, "han-saved")
        ui.preview(english, ENGLISH, "01-english-preview")
        require(ui.find("start").enabled and ui.inactive(), "Preview is not idle with explicit Start available")
        app.quiet("preview-does-not-speak", size=0, exec_count=0, duration=1.0)
        report["preview"] = {"populatedByReadAloudAlone": True, "bytesBeforeStart": 0,
                             "speechExecsBeforeStart": [], "explicitStartRequired": True}

        control_path = seat / "independent-control.pcm"
        control = recorder.start([config["programs"]["ffplay"], "-hide_banner", "-loglevel", "error",
                                  "-nostats", "-nodisp", "-f", "lavfi", "-i",
                                  "sine=frequency=440:sample_rate=16000"],
                                 env=dict(os.environ, SDL_DISKAUDIOFILE=str(control_path)))
        until("independent real FFplay control PCM", lambda: control_path.exists() and control_path.stat().st_size > 8192)
        control_identity = identity(control.pid)
        require(control_identity["parentPid"] != app.pid and os.path.samefile(
            f"/proc/{control.pid}/exe", config["programs"]["ffplay"]), "Control is not independent real FFplay")
        recorder.event("explicit-start-boundary", appPid=app.pid, priorSpeechExecs=app.speech_execs())
        ui.click("start")  # The one successful English Start in this launcher.
        processes = until("owned real FFplay child", app.speech_processes)
        require(len(processes) == 1 and os.path.samefile(f"/proc/{processes[0]['pid']}/exe",
                config["programs"]["ffplay"]), "Speech is not the real system FFplay ELF")
        owned = processes[0]
        environment = dict(part.split(b"=", 1) for part in Path(f"/proc/{owned['pid']}/environ").read_bytes().split(b"\0") if b"=" in part)
        require(environment.get(b"SDL_AUDIODRIVER") == b"disk" and
                environment.get(b"SDL_DISKAUDIOFILE") == str(app.pcm).encode(),
                "Owned speech is not directed to its private SDL disk sink")
        require(any("flite=textfile=speech.txt" in argument for argument in owned["argv"]),
                "Owned FFplay is not executing the production Flite path")
        until("audible-valued generated PCM", lambda: app.pcm.exists() and app.pcm.stat().st_size > 8192
              and nonzero_pcm_tail(app.pcm))
        until("active public speech controls", lambda: ui.find("stop").enabled and not ui.find("start").enabled)
        ui.capture("02-english-reading")
        before = app.pcm.stat().st_size
        before_hash = digest_file(app.pcm, before)
        require(len(app.speech_execs()) == 1 and app.speech_execs()[0]["success"],
                "English Start did not execute exactly one real speech child")
        ui.key("Escape")  # Real X11 keyboard input, never dialog.close()/QML mutation.
        until("Escape closes the preview", lambda: not ui.matching("preview"), 4)
        require(ui.find("add").enabled, "Escape hid or disabled the Portal instead of only dismissing preview")
        until("Escape stops the owned speech process", lambda: not app.speech_processes(), 4)
        time.sleep(0.25)
        settled = app.pcm.stat().st_size
        require(settled >= before and digest_file(app.pcm, before) == before_hash,
                "Escape discarded or rewrote previously generated PCM")
        control_before = control_path.stat().st_size
        app.quiet("escape-settled-output", size=settled, exec_count=1, duration=1.2)
        control_after = control_path.stat().st_size
        require(control.poll() is None and control_after > control_before and identity(control.pid) == control_identity,
                "Cancelling owned speech stopped the independent real FFplay control")
        ui.capture("03-keyboard-cancelled")
        report["keyboardCancel"] = {"ownedProcess": owned, "bytesBeforeEscape": before,
            "prefixSha256BeforeEscape": before_hash, "settledBytes": settled,
            "prefixRetained": True, "ownedOutputStopped": True,
            "independentControl": control_identity, "controlBytesBeforeQuiet": control_before,
            "controlBytesAfterQuiet": control_after,
            "speechPcm": pcm_sample(app.pcm, recorder.root / "english-sample.pcm"),
            "controlPcm": pcm_sample(control_path, recorder.root / "control-sample.pcm")}
        require(report["keyboardCancel"]["speechPcm"]["nonzeroSample"], "Retained speech sample is silent")
        require(report["keyboardCancel"]["controlPcm"]["nonzeroSample"], "Independent control sample is silent")
        recorder.stop(control)

        ui.preview(han, HAN, "04-han-preview")
        app.quiet("han-preview-does-not-speak", size=settled, exec_count=1)
        ui.click("start")
        until("actionable Han refusal", lambda: ui.inactive() and ui.actionable() and
              bool(re.search(r"Flite.*(?:仅支持英语|English only)", ui.messages())))
        app.quiet("han-refused-without-engine", size=settled, exec_count=1)
        ui.capture("05-han-refused")
        report["han"] = {"refused": True, "inactive": True, "newSpeechExecs": 0,
                         "generatedBytes": 0, "actionableUi": True}
        ui.dismiss()

        ui.preview(english, ENGLISH, "06-before-backend-disappearance")
        selected = seat / "bin" / "ffplay"
        require(selected.is_symlink() and selected.resolve() == Path(config["programs"]["ffplay"]),
                "Missing-backend boundary would touch a non-owned executable")
        selected.unlink()  # Only this private discovery link; never the installed system engine.
        recorder.event("owned-backend-discovery-link-removed", path=str(selected), systemElfUntouched=True)
        if ui.find("start").enabled:
            ui.click("start")
        until("actionable missing selected backend", lambda: ui.inactive() and ui.actionable())
        missing_execs = app.speech_execs()
        require(not any(row["success"] for row in missing_execs[1:]),
                "Missing selected backend falsely executed a speech engine")
        app.quiet("missing-after-preview", size=settled, exec_count=len(missing_execs))
        ui.capture("07-missing-after-preview")
        report["missingAfterPreview"] = {"inactive": True, "actionableUi": True,
            "startEnabled": ui.find("start").enabled, "generatedBytes": 0,
            "executionAttempts": missing_execs[1:]}
        ui.dismiss()
        after = host.snapshot("after-boundaries")
        require({row["id"]: row.get("text") for row in after["items"]} ==
                {english["id"]: ENGLISH, han["id"]: HAN}, "Speech boundaries changed staged originals")
        app.close()
        # A new process of the same installed candidate, not another build/sample.
        cold = Application(config, recorder, host, 2)
        stack.callback(cold.close)
        cold_ui = UI(cold, recorder, config)
        stack.callback(cold_ui.close)
        stack.push(cold_ui.failure_snapshot)
        cold_ui.preview(english, ENGLISH, "08-missing-at-startup", flite=False)
        require(not cold_ui.find("start").enabled and cold_ui.inactive() and cold_ui.actionable(),
                "Fresh missing backend lacks disabled Start and actionable existing UI guidance")
        cold.quiet("missing-at-fresh-startup", size=0, exec_count=0)
        cold_ui.dismiss()
        cold_ui.capture("09-missing-backend-closed")
        report["missingAtStartup"] = {"installedProcess": cold.original, "startEnabled": False,
            "inactive": True, "actionableUi": True, "generatedBytes": 0, "closeOperable": True}


def session(config_path):
    config = json.loads(Path(config_path).read_text())
    namespaces = attest(config)
    seat = Path(config["seat"])
    require(Path(os.environ["HOME"]).is_relative_to(seat) and os.environ["DBUS_SESSION_BUS_ADDRESS"].startswith("unix:"),
            "Refusing inherited profile or session bus")
    os.environ["AT_SPI_BUS_ADDRESS"] = os.environ["DBUS_SESSION_BUS_ADDRESS"]
    recorder = Recorder(config["root"])
    report = {"status": "failed", "namespaces": namespaces, "physicalAudioDevices": False,
              "cases": ["installed-preview-start-keyboard-cancel", "Han-Flite-refusal",
                        "missing-after-preview", "missing-at-startup"], "oldEightStopCasesRun": False}
    if config["tooltipLocale"]:
        report["cases"] = ["installed-read-aloud-tooltip"]
    elif config["resultLocale"]:
        report["cases"] = ["installed-extraction-result"]
    elif config["resultContent"]:
        report["cases"] = ["installed-extraction-content-" + config["resultContent"]]
    elif config["referenceInfo"]:
        report["cases"] = ["installed-file-info-missing-reference"]
    elif config["speechSession"]:
        report["cases"] = ["installed-speech-" + config["speechSession"]]
    host = None
    try:
        recorder.run([config["programs"]["xprop"], "-root", "-f", "AT_SPI_BUS", "8s", "-set",
                      "AT_SPI_BUS", os.environ["AT_SPI_BUS_ADDRESS"]])
        recorder.start([config["programs"]["openbox"], "--sm-disable"])
        until("private window manager", lambda: "window id #" in recorder.run(
            [config["programs"]["xprop"], "-root", "_NET_SUPPORTING_WM_CHECK"]))
        host = NativePortal(config, recorder, seat)
        require(host.snapshot("initial")["items"] == [], "Native acceptance store was not fresh")
        if config["title_scheme"]:
            report["cases"] = ["installed-title-" + config["title_scheme"]]
            title_journey(config, recorder, host, report)
        elif config["content_scheme"] or config["draft_scroll_scheme"]:
            if config["draft_scroll_scheme"]:
                from staging_draft_scroll import exercise
                theme = config["draft_scroll_scheme"]
                report["cases"] = ["installed-staging-draft-scroll-" + theme]
            else:
                from preview_content import exercise
                theme = config["content_scheme"]
                report["cases"] = ["installed-short-speech-" + theme]
            apply_speech_theme(theme)
            with ExitStack() as stack:
                app = Application(config, recorder, host, 1)
                stack.callback(app.close)
                ui = UI(app, recorder, config)
                stack.callback(ui.close)
                stack.push(ui.failure_snapshot)
                exercise(ui, host, report)
        else:
            journey(config, recorder, host, seat, report)
        host.close()
        host = None
        report["status"] = "passed"
    except Exception as error:
        report["failure"] = {"type": type(error).__name__, "message": safe(error)}
        # Preserve the actual private screen on failure without changing any UI state.
        try:
            from PIL import ImageGrab
            with ImageGrab.grab(xdisplay=os.environ["DISPLAY"]) as image:
                image.save(Path(config["root"]) / "failure-private-screen.png")
        except Exception as screenshot_error:
            report["failureScreenshot"] = type(screenshot_error).__name__
    finally:
        if host is not None:
            try:
                host.close()
            except Exception as error:
                report["cleanupFailure"] = safe(error)
        recorder.close()
        report["traces"] = [fingerprint(path) for path in sorted(Path(config["root"]).glob("application-*.trace.*"))]
        save(Path(config["root"]) / "acceptance.json", report)
    return 0 if report["status"] == "passed" else 1


def inside(config_path):
    config = json.loads(Path(config_path).read_text())
    attest(config)
    seat = Path(config["seat"])
    seat.mkdir(mode=0o700)
    directories = {"HOME": "home", "USERPROFILE": "home", "XDG_CONFIG_HOME": "config",
        "XDG_DATA_HOME": "data", "XDG_STATE_HOME": "state", "XDG_CACHE_HOME": "cache",
        "XDG_RUNTIME_DIR": "run", "TMPDIR": "tmp", "DSH_HOME": "dsh", "DSH_AGENTS_HOME": "agents"}
    for name in set(directories.values()) | {"bin", "empty-config"}:
        (seat / name).mkdir(mode=0o700)
    if config["referenceInfo"]:
        # Only the system type database, not desktop associations or personal data.
        (seat / "data/mime").symlink_to("/usr/share/mime", target_is_directory=True)
    (seat / "bin" / "ffplay").symlink_to(config["programs"]["ffplay"])
    env = {key: str(seat / name) for key, name in directories.items()}
    env["M9_TEST_HOME"] = env["HOME"]
    env.update({"PATH": str(seat / "bin") + os.pathsep + str(Path(config["binary"]).parent),
        "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "true",
        "XDG_CURRENT_DESKTOP": "GXDE-F044-PRIVATE", "XDG_DATA_DIRS": str(Path(config["desktop"]).parent.parent),
        "XDG_CONFIG_DIRS": str(seat / "empty-config"),
        "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1",
        "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1",
        "SDL_AUDIODRIVER": "disk", "SDL_VIDEODRIVER": "dummy", "SDL_DISKAUDIODELAY": "20",
        "SDL_DISKAUDIOFILE": str(seat / "unexpected.pcm"),
        "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/no-f044-system-bus",
        "OTEL_SDK_DISABLED": "true", "DSH_TELEMETRY_DISABLED": "1"})
    if config["speechSession"] == "output-failure":
        # Real ALSA output in a namespace without any sound devices.
        env["SDL_AUDIODRIVER"] = "alsa"
    locale = config["tooltipLocale"] or config["resultLocale"] or (
        "zh_CN" if config["resultContent"] or config["referenceInfo"] or config["speechSession"] else None)
    if config["resultContent"] == "short":
        env["QT_FONT_DPI"] = "144"
        env["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    if locale:
        env.update(LANG=locale + ".UTF-8", LC_ALL=locale + ".UTF-8", LANGUAGE=locale)
    if config["qml_import"]:
        env["QML_IMPORT_PATH"] = os.pathsep.join(config["qml_import"])
    if config["library_path"]:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(config["library_path"])
    recorder = Recorder(config["root"])
    reader, writer = os.pipe()
    try:
        # Both shipping windows stay mapped during the ownership check. Give each a separate input area.
        screen = "2320x1100x24" if config["speechSession"] == "ownership" else "1600x1100x24"
        xvfb = recorder.start([config["programs"]["Xvfb"], "-displayfd", writer, "-screen", "0",
                              screen, "-dpi", "96", "-nolisten", "tcp", "-noreset", "-ac"],
                             env=env, cwd=seat, pass_fds=(writer,))
        os.close(writer)
        writer = None
        require(select.select([reader], [], [], 8)[0], "Private Xvfb did not become ready")
        display = os.read(reader, 64).decode().strip()
        require(display.isdecimal(), "Private Xvfb did not return a display number")
        env["DISPLAY"] = ":" + display
        env["GXDE_ATTACHMENT_XVFB_PID"] = str(xvfb.pid)
        child = recorder.start([config["programs"]["dbus-run-session"],
                               "--dbus-daemon=" + config["programs"]["dbus-daemon"],
                               "--config-file=" + str(Path(config["root"]) / "session.conf"), "--",
                               "/usr/bin/python3", "-B", config["script"], "--session", config_path],
                              env=env, cwd=seat)
        code = child.wait()
        recorder.stop(child)
        require(xvfb.poll() is None, "Private Xvfb exited during the acceptance")
        return code
    finally:
        os.close(reader)
        if writer is not None:
            os.close(writer)
        recorder.close()


def elf(path):
    path = Path(path).resolve(strict=True)
    require(path.is_file() and os.access(path, os.X_OK), "Expected an executable dependency")
    with path.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF", "Expected a real ELF, never a command wrapper")
    return path


def outer(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", required=True, help="Existing actual CMake Desktop install; never a build directory")
    parser.add_argument("--runtime", required=True, help="Real prepared DSH/Portal payload with pinned Node")
    parser.add_argument("--clipboard", required=True, help="Built repository portal_drag_source clipboard carrier")
    parser.add_argument("--evidence-dir", required=True, help="Private evidence parent (0700); creates one new run child")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--title-scheme", choices=("light", "dark"), help="Only verify the installed read-aloud title and focus")
    mode.add_argument("--content-scheme", choices=("light", "dark"), help="Verify long preview and keyboard actions in a short installed Portal")
    mode.add_argument("--draft-scroll-scheme", choices=("light", "dark"),
                      help="Operate the idle overflow handle in the installed Portal staging editor")
    mode.add_argument("--tooltip-locale", choices=("en_US", "zh_CN"),
                      help="Only hover the read-aloud tile and check its three visible lines; do not start speech")
    mode.add_argument("--result-locale", choices=("en_US", "zh_CN"),
                      help="Only open the extraction result and check its localized title and unchanged text")
    mode.add_argument("--result-content", choices=("normal", "short"),
                      help="Verify paging, selection, footer actions and focus in the installed extraction result")
    mode.add_argument("--reference-info", action="store_true",
                      help="Inspect a staged file reference before and after its original path disappears")
    mode.add_argument("--speech-session", choices=("playback", "availability", "output-failure", "ownership"),
                      help="Check installed speech; ownership observes official preparation and real host-switch cancellation")
    parser.add_argument("--qml-import", action="append", default=[], help="Trusted installed QML import root; repeatable")
    parser.add_argument("--library-path", action="append", default=[], help="Trusted SDK library root; repeatable")
    parser.add_argument("--dependency-root", action="append", default=[], help="Additional explicit read-only dependency tree")
    parser.add_argument("--timeout", type=int, default=180, help="Maximum private-seat lifetime in seconds (default: 180)")
    args = parser.parse_args(argv)
    require(args.timeout > 0, "Timeout must be positive")
    prefix = Path(args.prefix).resolve(strict=True)
    runtime = Path(args.runtime).resolve(strict=True)
    desktop = prefix / "share/applications" / DESKTOP_ID
    binary = elf(prefix / "bin/gxde-aios-desktop")
    require(binary.is_relative_to(prefix) and desktop.is_file() and desktop.resolve().is_relative_to(prefix),
            "An installed Portal desktop entry and ELF inside --prefix are required")
    require(not (binary.parent / "espeak-ng").exists() and not (binary.parent / "ffplay").exists(),
            "The application bin directory must not override the private selected system backend")
    node = elf(runtime / "node_modules/node/bin/node")
    clipboard = elf(args.clipboard)
    fixture = HERE.parents[2] / "gxde-aios-plugins/packages/portal/test/qt-staging-client-host.mjs"
    require(fixture.is_file(), "Existing real native Portal fixture is missing")
    accessibility = HERE.parent / "attachments/desktop.py"
    require(accessibility.is_file(), "Existing read-only accessibility adapter is missing")
    evidence = Path(args.evidence_dir).resolve()
    evidence.mkdir(parents=True, mode=0o700, exist_ok=True)
    require(evidence.is_dir() and not evidence.stat().st_mode & 0o077,
            "Evidence parent must already be private; existing permissions are never changed")
    programs = {name: shutil.which(name, path="/usr/bin:/bin") for name in PROGRAMS}
    missing = [name for name, value in programs.items() if value is None]
    if missing:
        print(json.dumps({"status": "skip", "missingDependencies": missing}))
        return 77
    programs = {name: str(Path(value).resolve(strict=True)) for name, value in programs.items()}
    elf(programs["ffplay"])
    # Import checks do not connect to a display, bus, or host service.
    probe = sp.run(["/usr/bin/python3", "-c", "import gi, dbus; from PIL import ImageGrab"],
                   env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, stdout=sp.PIPE, stderr=sp.PIPE)
    if probe.returncode:
        print(json.dumps({"status": "skip", "missingDependencies": ["system Python gi/dbus/PIL"]}))
        return 77
    imports = [Path(value).resolve(strict=True) for value in args.qml_import]
    libraries = [Path(value).resolve(strict=True) for value in args.library_path]
    roots = {prefix, runtime, (runtime / "node_modules").resolve(strict=True), HERE, accessibility.parent,
             clipboard.parent, *imports, *libraries, *(Path(value).resolve(strict=True) for value in args.dependency_root)}
    forbidden = {Path(value) for value in ("/", "/root", "/home", "/dev", "/run", "/etc", "/proc", "/sys", "/tmp")}
    require(all(path.is_dir() and path not in forbidden for path in roots),
            "Only explicit application/dependency directories may be mounted")
    root = Path(tempfile.mkdtemp(prefix="installed-portal-", dir=evidence))
    private_etc = root / "system"
    private_etc.mkdir(mode=0o700)
    accounts = {0: 0, os.getuid(): os.getgid()}
    system_files = {
        "passwd": "".join(f"f044-{uid}:x:{uid}:{gid}:Private acceptance:/run/f044-seat/home:/bin/false\n"
                          for uid, gid in accounts.items()),
        "group": "".join(f"f044-{gid}:x:{gid}:\n" for gid in set(accounts.values())),
        "nsswitch.conf": "passwd: files\ngroup: files\nhosts: files\n",
        "hosts": "127.0.0.1 localhost\n::1 localhost\n", "resolv.conf": "",
        "machine-id": os.urandom(16).hex() + "\n"}
    for name, content in system_files.items():
        (private_etc / name).write_text(content)
    system_mounts = [path for path in (Path("/etc/ld.so.cache"), Path("/etc/fonts")) if path.exists()]
    for path in system_mounts:
        destination = private_etc / path.name
        destination.mkdir(mode=0o700) if path.is_dir() else destination.touch(mode=0o600)
    (root / "session.conf").write_text(
        '<busconfig><type>session</type><listen>unix:tmpdir=/run</listen><auth>EXTERNAL</auth>'
        '<policy context="default"><allow send_destination="*" eavesdrop="true"/>'
        '<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>\n')
    # Only source fixture code is borrowed. Node resolves packages from the exact prepared payload.
    fixture_tree = root / "native-fixture"
    fixture_target = fixture_tree / "packages/portal/test/qt-staging-client-host.mjs"
    fixture_target.parent.mkdir(parents=True, mode=0o700)
    (fixture_tree / "node_modules").symlink_to(runtime / "node_modules", target_is_directory=True)
    config_path = root / "runner.json"
    config = {"root": str(root), "seat": "/run/f044-seat", "prefix": str(prefix), "runtime": str(runtime),
              "desktop": str(desktop), "binary": str(binary), "node": str(node), "fixture": str(fixture_target),
              "clipboard": str(clipboard),
              "title_scheme": args.title_scheme,
              "content_scheme": args.content_scheme,
              "draft_scroll_scheme": args.draft_scroll_scheme,
              "programs": programs, "script": str(Path(__file__).resolve()), "config": str(config_path),
              "tooltipLocale": args.tooltip_locale,
              "resultLocale": args.result_locale,
              "resultContent": args.result_content,
              "referenceInfo": args.reference_info,
              "speechSession": args.speech_session,
              "qml_import": list(map(str, imports)), "library_path": list(map(str, libraries)),
              "outer_namespaces": {name: os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES}}
    save(config_path, config)
    installed = []
    for path in sorted(prefix.rglob("*")):
        if path.is_file():
            require(path.resolve().is_relative_to(prefix), "Installed file symlink escapes --prefix")
            installed.append({**fingerprint(path), "relativePath": str(path.relative_to(prefix))})
    save(root / "inputs.json", {"installedPrefix": str(prefix), "installedFiles": installed,
        "witnessAndDependencies": [fingerprint(path) for path in
            (Path(__file__).resolve(), HERE / "ownership.py", HERE / "speech_session.py", HERE / "preview_content.py",
             accessibility, fixture, node, clipboard, Path(programs["ffplay"]))],
        "qmlImports": list(map(str, imports)), "libraryPaths": list(map(str, libraries))})
    command = [programs["bwrap"], "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--ro-bind", str(private_etc), "/etc", "--proc", "/proc", "--dev", "/dev",
        "--tmpfs", "/dev/shm", "--tmpfs", "/tmp", "--tmpfs", "/run"]
    for path in system_mounts:
        command += ["--ro-bind", str(path), str(path)]
    mounts = []
    for path in sorted(roots, key=lambda value: (len(value.parts), str(value))):
        if path.is_relative_to(Path("/usr")) or any(path.is_relative_to(existing) for existing in mounts):
            continue
        mounts.append(path)
        command += ["--ro-bind", str(path), str(path)]
    command += ["--bind", str(root), str(root), "--ro-bind", str(fixture), str(fixture_target),
                "--chdir", str(root), "--setenv", "LANG", "C.UTF-8", "--", "/usr/bin/python3", "-B",
                config["script"], "--inside", str(config_path)]
    save(root / "invocation.json", {"argv": [sys.executable, str(Path(__file__).resolve()), *argv],
                                    "namespaceCommand": command, "timeoutSeconds": args.timeout})
    recorder = Recorder(root)
    child = recorder.start(command, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    timed_out = False
    try:
        try:
            code = child.wait(timeout=args.timeout)
        except sp.TimeoutExpired:
            timed_out = True
            code = 1
    finally:
        recorder.close()
    result = {"exitCode": code, "timedOut": timed_out, "evidence": str(root),
              "acceptance": "acceptance.json", "commands": "commands.jsonl", "inputs": "inputs.json"}
    save(root / "result.json", result)
    print("F044_INSTALLED " + json.dumps(result))
    return code


def main():
    os.umask(0o077)
    try:
        if len(sys.argv) == 3 and sys.argv[1] in ("--inside", "--session", "--launch"):
            return {"--inside": inside, "--session": session, "--launch": gio_launch}[sys.argv[1]](sys.argv[2])
        return outer(sys.argv[1:])
    except Exception as error:
        # Never print raw subprocess/native-host diagnostics or an authentication URL.
        print("F044_INSTALLED failure: " + safe(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
