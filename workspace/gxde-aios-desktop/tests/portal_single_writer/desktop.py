#!/usr/bin/env python3
"""W3 shipping Portal single-writer acceptance, only through run-isolated.sh.

Uses physical X11 input and read-only AT-SPI exports. The host controller has no
business-write operation. Runtime/build dependencies are supplied, never built.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess as sp
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from PIL import Image, ImageGrab, PngImagePlugin

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS / "attachments"))
from attachments.native_portal import Portal
from attachments.verify import boot_display, require, stop
from window_turn.ui import Commands, process

OUTPUT = Path("/mnt/evidence")
PROFILE = Path("/mnt/profile")
HOST = TESTS.parent.parent / "gxde-aios-plugins/packages/portal/test/portal-window-single-writer-host.mjs"
ROUTE = "/api/gxde-portal/v1/staging"
TITLE = "传送门 · GXDE AIOS"
TEXTS = ["W3 alpha amber note", "W3 beta blue note", "W3 gamma green note"]
LEGACY = "W3 LEGACY ROW MUST STAY INERT"
SECRETS: set[str] = set()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    require(not any(secret in text for secret in SECRETS), "A capability was about to enter evidence")
    return text


def save(path, value):
    path.write_text(encoded(value), encoding="utf-8")


def event(kind, **fields):
    row = {"atNs": time.monotonic_ns(), "kind": kind, **fields}
    with (OUTPUT / "actions.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(json.loads(encoded(row)), ensure_ascii=False) + "\n")


def file_record(path, relative):
    info = path.lstat()
    require(not path.is_symlink(), "A private business-data path became a symlink")
    result = {"path": str(path.relative_to(relative)), "mtimeNs": info.st_mtime_ns,
              "inode": info.st_ino, "mode": info.st_mode}
    if path.is_dir():
        result["kind"] = "directory"
    else:
        require(path.is_file(), "A private business-data path is not a regular file")
        with path.open("rb") as stream:
            sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        result.update(kind="file", byteLength=info.st_size, sha256=sha256)
    return result


def business_storage():
    """Read actual Portal index/CAS, excluding its intentionally live SQLite lock."""
    base = PROFILE / "dsh/gxde/portal"
    paths = sorted((base / "hosts").glob("*/index.json")) if base.exists() else []
    paths += sorted((base / "hosts").glob("*/blobs/*")) if base.exists() else []
    return [file_record(path, base) for path in paths]


class RecordedCommands(Commands):
    def run(self, *args, **kwargs):
        event("command-attempt", argv=list(map(str, args)))
        before = len(self.records)
        try:
            return super().run(*args, **kwargs)
        finally:
            if len(self.records) > before:
                event("command-result", **self.records[-1])


class Drain:
    """Keep process-exit evidence without persisting possible launch URLs in logs."""
    def __init__(self, pipe):
        self.pipe = pipe
        self.bytes = 0
        self.hash = hashlib.sha256()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        while chunk := self.pipe.read(4096):
            self.bytes += len(chunk)
            self.hash.update(chunk)

    def finish(self):
        self.thread.join(timeout=2)
        return {"bytes": self.bytes, "sha256": self.hash.hexdigest(),
                "drainComplete": not self.thread.is_alive(), "rawOutputPersisted": False}


class Children:
    def __init__(self, report):
        self.report = report
        self.live = []

    def start(self, argv, *, env=None, protocol=False, pass_fds=()):
        event("process-start-attempt", argv=list(map(str, argv)))
        child = sp.Popen(list(map(str, argv)), stdin=sp.PIPE if protocol else sp.DEVNULL,
                         stdout=sp.PIPE, stderr=sp.PIPE, env=env, cwd=PROFILE, pass_fds=pass_fds)
        row = {"argv": list(map(str, argv)), "process": process(child.pid)}
        self.report["children"].append(row)
        drains = [Drain(child.stderr)]
        if not protocol:
            drains.append(Drain(child.stdout))
        self.live.append((child, row, drains))
        event("process-started", **row)
        return child

    def finish(self, child, reason, *, timeout=8):
        entry = next(row for row in self.live if row[0] is child)
        _, record, drains = entry
        if "exitCode" in record:
            return record["exitCode"]
        forced = False
        try:
            child.wait(timeout=timeout)
        except sp.TimeoutExpired:
            forced = True
            event("process-signal", pid=child.pid, signal="SIGKILL", reason=reason)
            child.kill()
            child.wait(timeout=3)
        record.update(exitCode=child.returncode, exitReason=reason, forcedKill=forced,
                      streams=[drain.finish() for drain in drains])
        event("process-exited", **record)
        return child.returncode

    def terminate(self, child, reason):
        if child.poll() is None:
            event("process-signal", pid=child.pid, signal="SIGTERM", reason=reason)
            child.terminate()
        return self.finish(child, reason)

    def cleanup(self):
        for child, _, _ in reversed(self.live):
            self.terminate(child, "cleanup")


class Host:
    def __init__(self, children, mode, number, *, env=None):
        self.children, self.mode, self.number = children, mode, number
        self.sequence = 0
        self.child = children.start([os.environ["GXDE_DSH_NODE"], HOST, mode], env=env, protocol=True)
        ready = self.read(40)
        require(ready.get("ready") is True and ready.get("mode") == mode, "Real private DSH did not become ready")
        self.launch_url = ready.pop("launchUrl")
        address = urlsplit(self.launch_url)
        require(address.scheme == "http" and address.hostname == "127.0.0.1" and address.port,
                "Only the real private loopback launch link is allowed")
        SECRETS.add(self.launch_url)
        SECRETS.update(value for values in parse_qs(address.query).values() for value in values if len(value) > 8)
        if len(address.fragment) > 8:
            SECRETS.add(address.fragment)
        self.initial = ready
        self.record("ready", ready)
        self.closed = False

    def read(self, timeout):
        deadline = time.monotonic() + timeout
        raw = bytearray()
        fd = self.child.stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            require(remaining > 0, "Real DSH controller response timed out")
            require(select.select([fd], [], [], remaining)[0], "Real DSH controller response timed out")
            byte = os.read(fd, 1)
            require(byte, "Real DSH controller exited before replying")
            if byte == b"\n":
                break
            raw += byte
            require(len(raw) <= 2 * 1024 * 1024, "Unbounded private controller response")
        value = json.loads(raw)
        if value.get("ok") is not True:
            event("host-controller-failure", response=value)
        require(value.get("ok") is True, "Real DSH observer reported a failure; inspect host/process evidence")
        return value

    def record(self, phase, value):
        self.sequence += 1
        path = OUTPUT / "snapshots" / f"host-{self.number:02d}-{self.sequence:03d}-{phase}.json"
        save(path, value)
        event("host-observation", file=str(path.relative_to(OUTPUT)), phase=phase,
              hostPid=self.child.pid, mode=self.mode,
              revision=(value.get("snapshot") or {}).get("revision"))

    def command(self, op, phase=None):
        request = {"op": op, **({"phase": phase} if phase else {})}
        event("host-read-only-control", hostPid=self.child.pid, **request)
        self.child.stdin.write((json.dumps(request) + "\n").encode())
        self.child.stdin.flush()
        result = self.read(12)
        self.record(phase or op, result)
        return result

    def observe(self, phase):
        return self.command("observe", phase)

    def close(self):
        if self.closed:
            return
        result = self.command("quit")
        require(result.get("bye") is True, "Real DSH did not acknowledge orderly shutdown")
        self.closed = True
        require(self.children.finish(self.child, "orderly-host-shutdown") == 0,
                "Real DSH process had a failing exit code")


class UI(Portal):
    labels = {}

    def label(self, source):
        return self.labels.get(source, source)

    def __init__(self, children, report):
        args = SimpleNamespace(app=Path(os.environ["W3_APP"]), source=Path(os.environ["W3_CLIPBOARD"]), artifacts=OUTPUT)
        super().__init__(args, PROFILE)
        self.children, self.report = children, report
        self.commands = RecordedCommands(report)
        self.shot = 0
        self.launches = 0
        for executable in (self.app, self.source):
            with executable.open("rb") as stream:
                require(stream.read(4) == b"\x7fELF", "The acceptance requires real compiled Qt executables")
        report["executables"] = [file_record(path, path.parent) for path in (self.app, self.source)]
        self.seed_legacy()

    def seed_legacy(self):
        self.legacy = self.home / "data/GXDE/gxde-aios-desktop/desk"
        (self.legacy / "originals").mkdir(parents=True, mode=0o700)
        (self.legacy / "items").mkdir(mode=0o700)
        image = self.work / "legacy-original.png"
        with Image.new("RGB", (3, 2), (13, 91, 117)) as pixels:
            pixels.save(image)
        blob = digest(image.read_bytes()) + ".png"
        (self.legacy / "originals" / blob).write_bytes(image.read_bytes())
        (self.legacy / "items/pre-existing.bin").write_bytes(b"W3 legacy opaque bytes\x00\xff\r\n")
        manifest = {"version": 1, "items": [
            {"id": "w3-legacy-text", "key": "w3-legacy-text", "name": LEGACY,
             "mime": "text/plain", "kind": "text", "text": LEGACY, "url": "", "blob": "", "pinned": False},
            {"id": "w3-legacy-original", "key": "w3-legacy-original", "name": "W3 legacy original.png",
             "mime": "image/png", "kind": "image", "text": "", "url": "", "blob": blob,
             "size": image.stat().st_size, "pinned": False},
        ], "todos": [], "todoOnTop": True, "todoGeometry": {}}
        save(self.legacy / "desk.json", manifest)
        # Non-current mtimes make accidental rewrites visible even at coarse resolution.
        for path in [*self.legacy.rglob("*"), self.legacy]:
            os.utime(path, ns=(1_600_000_000_123_456_789, 1_600_000_000_123_456_789))
        self.legacy_before = self.legacy_state()
        shutil.copytree(self.legacy, OUTPUT / "legacy-before")
        save(OUTPUT / "legacy-before.json", self.legacy_before)

    def legacy_state(self):
        paths = [self.legacy / "desk.json"]
        for name in ("items", "originals"):
            directory = self.legacy / name
            paths += [directory, *sorted(directory.rglob("*"))]
        return [file_record(path, self.legacy) for path in paths]

    def legacy_unchanged(self, phase):
        observed = self.legacy_state()
        save(OUTPUT / f"legacy-{phase}.json", observed)
        require(observed == self.legacy_before, "Portal changed pre-existing legacy bytes, mtime, identity, or inventory")
        manifests = sorted((self.home / "data").rglob("desk.json"))
        require(manifests == [self.legacy / "desk.json"], "Portal created another local DeskStore manifest")

    def launch(self, host):
        require(self.main is None, "A cold launch requires the previous Qt process to exit")
        read_after = len(host.observe(f"qt-{self.launches + 1}-before-launch")["requests"])
        self.launches += 1
        self.main = self.children.start([self.app, "--portal"], env=dict(self.env, GXDE_DSH_LAUNCH_URL=host.launch_url))
        require((Path("/proc") / str(self.main.pid) / "exe").resolve() == self.app, "Wrong shipping Qt executable")
        pattern = '^' + re.escape(self.label(TITLE)) + r'( [—–] ' + re.escape(self.label('GXDE AIOS 桌面工作台')) + r')?$'
        def mapped():
            result = self.commands.run("xdotool", "search", "--all", "--onlyvisible", "--pid", self.main.pid,
                                       "--name", pattern, allowed=(0, 1))
            windows = result.stdout.decode().split()
            require(len(windows) <= 1, "Duplicate shipping Portal windows")
            return windows[0] if windows else None
        self.xid = self.wait("shipping Portal window", mapped)
        require(int(self.commands.text("xdotool", "getwindowpid", self.xid)) == self.main.pid, "Wrong native window owner")
        self.commands.run("xdotool", "windowsize", "--sync", self.xid, 1400, 910,
                          "windowmove", "--sync", self.xid, 12, 32, "windowraise", self.xid,
                          "windowfocus", "--sync", self.xid)
        self.find("添加文本", action=True)
        # This official event fires after native authentication. Only Qt, not the
        # observer, must have requested the real staging route in this host boot.
        def authenticated_read():
            view = host.observe(f"qt-{self.launches}-attachment")
            return view if any(row["source"] == "qt" and row["order"] > read_after
                               and row["path"] == ROUTE and row["method"] == "GET"
                               and "status" in row for row in view["requests"]) else None
        self.wait("authenticated Qt staging-route read", authenticated_read, 20)
        if host.mode == "present":
            # This existing menu action is enabled only by a ready, non-busy
            # service projection. Observe it; never trigger a cleanup operation.
            self.click("暂存区批量操作")
            self.wait('acknowledged service-ready controls', lambda: self.menu_item(self.label('清理未固定的失效引用')))
            self.key("Escape")
        self.no_legacy_rows()

    def click_node(self, node):
        require(node.visible and node.enabled, "Physical click target is not visible and enabled")
        event("pointer-action", name=node.name, text=node.text, rect=list(node.rect), pid=self.main.pid)
        x, y, width, height = node.rect
        self.commands.run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)
        return node

    def click(self, name, *, pid=None, action=True):
        return self.click_node(self.find(name, pid=pid, action=action))

    def key(self, sequence):
        event("key-action", sequence=sequence, pid=self.main.pid)
        self.commands.run("xdotool", "key", "--clearmodifiers", sequence)

    def rows(self):
        prefix = self.label('选择 ')
        rows = [node for node in self.nodes() if node.name.startswith(prefix)]
        rows.sort(key=lambda node: (node.rect[1], node.rect[0]))
        return [node.name[len(prefix):] for node in rows]

    def no_legacy_rows(self):
        require(not any("W3 legacy" in node.name or LEGACY in node.name for node in self.nodes()),
                "Legacy rows were surfaced as service-backed Portal content")

    def expect_rows(self, names):
        self.wait("ordered app-visible Portal rows", lambda: self.rows() == names)
        self.no_legacy_rows()

    def capture(self, phase):
        self.shot += 1
        key = f"{self.shot:03d}-{phase}"
        nodes = [{"name": node.name, "text": node.text, "rect": list(node.rect), "states": node.states,
                  "interfaces": sorted(node.interfaces)} for node in self.nodes()]
        # Validate rendered strings before taking a raw (never painted/annotated) screenshot.
        encoded(nodes)
        crop = super().capture(key)
        full = OUTPUT / (key + "-screen.png")
        with ImageGrab.grab(xdisplay=os.environ["DISPLAY"]) as image:
            image.save(full)
        observation = {"phase": phase, "qtPid": self.main.pid, "xid": self.xid,
                       "orderedRows": self.rows(), "nodes": nodes, "portal": crop,
                       "screen": {"file": full.name, "sha256": digest(full.read_bytes())}}
        save(OUTPUT / (key + ".json"), observation)
        event("raw-ui-observation", file=key + ".json", phase=phase)
        return observation

    def menu(self, item, label):
        self.click("内容操作 " + item)
        node = self.wait("real Portal menu item " + label, lambda: self.menu_item(label))
        self.capture("menu-" + {"上移": "up", "下移": "down", "复制原件": "copy-original"}[label])
        self.click_node(node)

    def clear_selection(self):
        self.click("暂存区批量操作")
        self.click_node(self.wait("real clear-selection menu", lambda: self.menu_item("取消选择")))
        self.wait("selection cleared", lambda: not self.checked())

    @contextmanager
    def offer(self, mode, path):
        child = self.children.start([self.source, mode, path], env=self.env, protocol=True)
        try:
            fd = child.stdout.fileno()
            require(select.select([fd], [], [], 5)[0], "Private clipboard producer did not become ready")
            require(child.stdout.readline(64).strip() == b"ready", "Private clipboard producer did not own selection")
            yield
        finally:
            self.children.terminate(child, "clipboard-offer-complete")

    def editor_text(self, name):
        # Qt exposes paragraph breaks as U+2029 through AT-SPI Text.
        return self.find(name).text.replace("\u2029", "\n")

    def fill_draft(self, text):
        path = self.work / "typed-private-input.txt"
        path.write_text(text, encoding="utf-8")
        self.click("添加文本")
        editor = self.find("待暂存文本")
        require(editor.text == "", "A successful prior add did not clear its acknowledged draft")
        with self.offer("--offer-text", path):
            self.click("待暂存文本", action=False)
            self.key("ctrl+v")
            self.wait("exact text in the actual draft", lambda: self.editor_text("待暂存文本") == text)
        self.capture("draft-before-save")

    def add_text(self, text, expected_names):
        self.fill_draft(text)
        self.click("保存")
        self.absent("待暂存文本")
        self.expect_rows(expected_names)

    def refuse_add(self, text, phase, expected_prefix):
        self.fill_draft(text)
        self.click("保存")
        def refusal():
            # Qt exports an alert label's text as its accessible name. Require the
            # exact dialog refusal and its position, never the notice behind the modal.
            alerts = self.nodes()
            editor = self.find("待暂存文本")
            buttons = [node for node in alerts if node.name == "保存" and node.visible
                       and "Action" in node.interfaces and "Text" not in node.interfaces]
            require(len(buttons) <= 1, "Ambiguous dialog save button")
            if not buttons:
                return None
            button = buttons[0]  # Unknown saves deliberately disable this control.
            x, y, width, height = editor.rect
            messages = [node.text or node.name for node in alerts if node.visible
                        and x <= node.rect[0] + node.rect[2] // 2 < x + width
                        and y + height <= node.rect[1] < node.rect[1] + node.rect[3] <= button.rect[1]
                        and (node.text or node.name).startswith(expected_prefix)]
            return messages[0] if messages else None
        reason = self.wait("visible truthful save outcome in the add dialog", refusal)
        require(self.find("待暂存文本").text == text, "Refused add destroyed or changed the user's draft")
        require(text not in self.rows(), "Refused add appeared as a staged success")
        self.no_legacy_rows()
        observation = self.capture(phase)
        observation["refusal"] = reason
        save(OUTPUT / (phase + "-refusal.json"), observation)
        self.legacy_unchanged(phase)
        self.click("取消")
        self.absent("待暂存文本")

    def copy_original(self, name, original):
        self.commands.run(self.source, "--clear-clipboard")
        self.menu(name, "复制原件")
        def copied():
            result = self.commands.run(self.source, "--read-copy", allowed=(0, 1))
            if result.returncode:
                return None
            value = json.loads(result.stdout)
            if not value.get("png"):
                return None
            raw = base64.b64decode(value["png"], validate=True)
            require(raw == original, "Shipping Qt copy changed the service's original PNG bytes")
            return {"sha256": digest(raw), "byteLength": len(raw), "formats": value["formats"]}
        receipt = self.wait("exact service original delivered by shipping Qt", copied)
        save(OUTPUT / "copied-original.json", receipt)
        self.capture("original-copied-after-cold-restart")

    def close_qt(self):
        if self.main is None:
            return
        old = self.main
        event("cold-qt-close", pid=old.pid)
        self.key("alt+F4")
        deadline = time.monotonic() + 3
        window_closed = False
        while old.poll() is None and time.monotonic() < deadline:
            visible = self.commands.run("xdotool", "search", "--onlyvisible", "--pid", old.pid,
                                        "--name", re.escape(self.label(TITLE)), allowed=(0, 1))
            if not visible.stdout.strip():
                window_closed = True
                break
            time.sleep(.08)
        require(window_closed or old.poll() is not None, "The actual Portal close gesture did not close its window")
        event("native-window-closed", pid=old.pid, coldProcessTermination=old.poll() is None)
        if old.poll() is None:
            # Ordinary close may deliberately keep a tray process. End that owned
            # process too: the following projection must be a genuinely cold one.
            code = self.children.terminate(old, "cold-qt-restart-after-window-close")
        else:
            code = self.children.finish(old, "native-window-close")
        require(code in (0, -15), "Shipping Qt had an unexpected process exit")
        self.main = None


class Infrastructure(ExitStack):
    def __init__(self, report):
        super().__init__()
        self.report = report

    def callback(self, callback, *args, **kwargs):
        if callback is stop and args and isinstance(args[0], sp.Popen):
            child = args[0]
            row = {"process": process(child.pid)}
            self.report["infrastructure"].append(row)
            def close():
                callback(*args, **kwargs)
                row["exitCode"] = child.returncode
                event("infrastructure-exited", **row)
            return super().callback(close)
        return super().callback(callback, *args, **kwargs)


class Proof:
    def __init__(self, report):
        self.report = report
        self.children = Children(report)
        self.ui = None
        self.hosts = []
        self.expected = []
        self.revision = 0
        self.host_id = None
        self.item_ids = {}

    def start_host(self, mode):
        host = Host(self.children, mode, len(self.hosts) + 1)
        self.hosts.append(host)
        return host

    def checkpoint(self, host, phase, *, increment=False):
        view = host.observe(phase)
        snapshot = view["snapshot"]
        require(snapshot is not None, "The expected real Portal service is absent")
        scope = snapshot["scope"]
        require(scope["workspaceId"] is None and scope["sessionId"] is None, "Qt escaped the global desktop bucket")
        if self.host_id is None:
            self.host_id = scope["hostId"]
        require(scope["hostId"] == self.host_id, "Cold host restart changed the service storage identity")
        self.revision += int(increment)
        require(snapshot["revision"] == self.revision, "Service revision does not match one acknowledged UI operation")
        require([item["name"] for item in snapshot["items"]] == self.expected, "Service order differs from the actual UI action")
        require(len({item["id"] for item in snapshot["items"]}) == len(snapshot["items"]), "Service returned duplicate item IDs")
        for item in snapshot["items"]:
            require(self.item_ids.setdefault(item["name"], item["id"]) == item["id"],
                    "An existing staged row changed identity during a UI operation or restart")
            if item["kind"] == "text":
                require(item["text"] in TEXTS and item["name"] == item["text"], "Actual service text differs from staged fixture input")
        self.ui.expect_rows(self.expected)
        self.ui.capture(phase)
        self.ui.legacy_unchanged(phase)
        save(OUTPUT / (phase + "-service-storage.json"), business_storage())
        self.report["checkpoints"].append({"phase": phase, "revision": self.revision,
                                           "itemIds": [item["id"] for item in snapshot["items"]],
                                           "orderedNames": list(self.expected)})
        return snapshot

    def run(self):
        host = self.start_host("present")
        self.ui = ui = UI(self.children, self.report)
        ui.launch(host)
        initial = self.checkpoint(host, "initial-empty")
        require(initial["items"] == [] and initial["revision"] == 0, "Private Portal storage was not virgin")
        for index, text in enumerate(TEXTS, 1):
            self.expected.insert(0, text)
            ui.add_text(text, self.expected)
            self.checkpoint(host, f"text-{index}-acknowledged", increment=True)

        image = ui.work / "private-original.png"
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("W3-original", "Exact private PNG metadata must survive service CAS and Qt copy.")
        with Image.new("RGB", (9, 7)) as pixels:
            pixels.putdata([(x * 17 % 256, x * 29 % 256, x * 43 % 256) for x in range(63)])
            pixels.save(image, pnginfo=metadata)
        original = image.read_bytes()
        shutil.copyfile(image, OUTPUT / "submitted-original.png")
        with ui.offer("--offer-png", image):
            ui.click("粘贴原始图片、文件或文本")
            ui.wait("image acknowledged in the actual Portal", lambda: len(ui.rows()) == 4)
        media_view = host.observe("image-observed")
        image_item = media_view["snapshot"]["items"][0]
        require(image_item["kind"] == "image" and image_item["mediaType"] == "image/png", "UI did not stage a real PNG original")
        require(image_item["blob"] == {"sha256": digest(original), "byteLength": len(original)}, "Service CAS changed original image bytes")
        require(media_view["originals"] == [{"itemId": image_item["id"], **image_item["blob"]}], "Service cannot read its submitted original")
        self.expected.insert(0, image_item["name"])
        self.checkpoint(host, "image-acknowledged", increment=True)

        ui.menu(TEXTS[0], "上移")
        self.expected.remove(TEXTS[0])
        self.expected.insert(2, TEXTS[0])
        ui.expect_rows(self.expected)
        self.checkpoint(host, "menu-up-acknowledged", increment=True)
        ui.menu(image_item["name"], "下移")
        self.expected.remove(image_item["name"])
        self.expected.insert(1, image_item["name"])
        ui.expect_rows(self.expected)
        self.checkpoint(host, "menu-down-acknowledged", increment=True)

        ui.click("固定 " + TEXTS[0])
        ui.find("取消固定 " + TEXTS[0], action=True)
        pinned = self.checkpoint(host, "pin-acknowledged", increment=True)
        require(next(item for item in pinned["items"] if item["name"] == TEXTS[0])["pinned"] is True, "Visible pin was not service-backed")
        ui.clear_selection()
        ui.click("选择 " + TEXTS[1])
        ui.wait("only the intended row selected", lambda: ui.checked() == {TEXTS[1]})
        ui.capture("selected-before-delete")
        ui.click("移除")
        ui.find("确认移除", action=True)
        require(host.observe("before-removal-confirmation")["snapshot"] == pinned,
                "Opening the removal confirmation changed the Portal service")
        ui.click("确认移除")
        self.expected.remove(TEXTS[1])
        ui.expect_rows(self.expected)
        committed = self.checkpoint(host, "selected-delete-acknowledged", increment=True)
        require(self.revision == 8, "The journey did not execute all eight business mutations")

        ui.close_qt()
        require(host.observe("qt-closed")["snapshot"] == committed, "Closing Qt mutated the service")
        ui.launch(host)
        require(self.checkpoint(host, "cold-qt-same-host") == committed, "Cold Qt did not restore the service's exact snapshot")
        ui.close_qt()
        host.close()
        persisted = business_storage()
        save(OUTPUT / "before-host-reopen-storage.json", persisted)
        host = self.start_host("present")
        require(host.initial["snapshot"] == committed, "Cold DSH did not reopen the same actual service storage")
        require(business_storage() == persisted, "Cold DSH rewrote the persisted business snapshot or original")
        ui.launch(host)
        require(self.checkpoint(host, "cold-qt-and-dsh") == committed, "Reopened UI/service snapshot differs")
        ui.copy_original(image_item["name"], original)
        require(self.checkpoint(host, "original-read-only") == committed, "Reading original bytes mutated business records")

        before = business_storage()
        host.close()
        # Closing the host does not revoke Qt's cached cookie/ready snapshot. Its
        # subsequent dispatch has no native receipt: do not claim definite no-save.
        ui.refuse_add("W3 offline draft must survive", "offline", "尚不确定是否已保存。内容仍在此处，请刷新暂存区核对。")
        require(business_storage() == before, "Offline add changed service business storage")
        save(OUTPUT / "offline-service-storage.json", business_storage())
        ui.close_qt()

        host = self.start_host("absent")
        require(host.initial["snapshot"] is None and business_storage() == before, "Missing-service host changed Portal storage")
        ui.launch(host)
        ui.expect_rows([])
        ui.capture("authenticated-host-without-portal")
        ui.refuse_add("W3 absent service draft must survive", "absent-service", "未提交。")
        absent = host.observe("absent-service-after-add")
        body = absent["carrier"]["body"]
        require(absent["snapshot"] is None and not (isinstance(body, dict) and body.get("ok") is True),
                "Missing service classified an add as success")
        require(not any(row["source"] == "qt" and row["path"] == ROUTE and row["method"] == "POST"
                        for row in absent["requests"]), "Locally unavailable service still received a Qt stage POST")
        require(business_storage() == before, "Authenticated missing-service add changed persistent Portal records")
        save(OUTPUT / "absent-service-storage.json", business_storage())
        ui.close_qt()
        host.close()

        host = self.start_host("present")
        require(host.initial["snapshot"] == committed and business_storage() == before,
                "Refused drafts leaked into the subsequently reopened actual Portal service")
        ui.launch(host)
        require(self.checkpoint(host, "after-refusals-cold-recovery") == committed, "Cold recovery surfaced an unacknowledged or legacy row")
        ui.find("取消固定 " + TEXTS[0], action=True)
        ui.close_qt()
        host.close()
        ui.legacy_unchanged("final")
        self.report["finalSnapshot"] = committed
        self.report["finalStorage"] = business_storage()
        self.report["negativeCases"] = ["authenticated-loopback-host-without-portal", "previously-authenticated-host-offline"]

    def failure_evidence(self):
        captures = [("service-storage", lambda: save(OUTPUT / "failure-service-storage.json", business_storage()))]
        if self.ui is not None:
            captures.append(("legacy", lambda: save(OUTPUT / "failure-legacy.json", self.ui.legacy_state())))
            if self.ui.main is not None and self.ui.main.poll() is None:
                captures.append(("ui", lambda: self.ui.capture("failure")))
        for host in reversed(self.hosts):
            if not host.closed and host.child.poll() is None:
                captures.append(("host", lambda host=host: host.observe("failure")))
        for kind, capture in captures:
            try:
                capture()
            except Exception:
                event("failure-observation-unavailable", observation=kind)

    def cleanup(self):
        for host in reversed(self.hosts):
            if not host.closed and host.child.poll() is None:
                try:
                    host.close()
                except Exception:
                    self.report["cleanupErrors"].append("host-orderly-shutdown-failed")
        self.children.cleanup()
        if self.ui is not None:
            self.ui.accessibility.close()


def main():
    os.umask(0o077)
    report = {"test": "W3-portal-window-single-writer", "status": "failed", "children": [],
              "infrastructure": [], "checkpoints": [], "cleanupErrors": []}
    proof = Proof(report)
    try:
        require(os.environ.get("HOME") == "/mnt/profile/home", "Run only via the namespace-isolated launcher")
        for kind in ("net", "mnt", "pid"):
            require(os.readlink("/proc/self/ns/" + kind) != os.environ["W3_OUTER_" + kind.upper()], "Private namespace attestation failed")
        require(PROFILE.is_dir() and OUTPUT.is_dir(), "Private launcher-owned directories are missing")
        (OUTPUT / "snapshots").mkdir(mode=0o700)
        save(OUTPUT / "isolation.json", {"process": process(os.getpid()), "home": str(PROFILE),
                                        "network": "private loopback only", "hostFixture": str(HOST)})
        with Infrastructure(report) as stack:
            boot_display(stack, PROFILE / "x11", isolated_socket_dir=True)
            try:
                proof.run()
            except Exception:
                proof.failure_evidence()
                raise
            finally:
                proof.cleanup()
        require(not report["cleanupErrors"], "Private host cleanup failed")
        require(not any(child.get("forcedKill") for child in report["children"]), "A child required forced SIGKILL")
        report["status"] = "passed"
    except Exception as error:
        # Only our fixed assertion text may enter evidence; native diagnostics can contain capabilities.
        report["error"] = {"type": type(error).__name__,
                           "message": str(error) if isinstance(error, AssertionError) else "Private acceptance failed; see last attempted action and exit codes"}
        proof.children.cleanup()
    finally:
        save(OUTPUT / "result.json", report)
    print("PASS" if report["status"] == "passed" else "FAIL", "W3 Portal single-writer acceptance", flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
