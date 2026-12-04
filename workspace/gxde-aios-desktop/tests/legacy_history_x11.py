#!/usr/bin/env python3
"""F009: real shipping Qt archive recovery on a private X11/DBus/loopback host.

No archive command is run by this test: import/list/show/restore are reached only
through physical Qt input. The installed W3 receiver is the actual DSH server.
The W3 Host supplies live inventory and events. A private exec-only trace counts
archive commands; it captures no HTTP, account credentials, or chat payloads.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, load, records, require, stop


FIXTURE_SHA256 = "d31a0787600af1a1d6211960931c9d799c06816bd9593df57fe1d5e491100ee7"
FIXTURE_BYTES = 2061
ENTRY = "旧版聊天归档"
IMPORT = "导入旧 chat.json"
OPEN_DIALOG = "导入旧版聊天文件"
RESTORE = "恢复到新文件"
SAVE_DIALOG = "恢复旧版聊天到新文件"


def sha256(data):
    return hashlib.sha256(data).hexdigest()



def fixture(path):
    raw = path.read_bytes()
    require(len(raw) == FIXTURE_BYTES and sha256(raw) == FIXTURE_SHA256,
            "Use the published, byte-exact CC0 chat-recovery-v1.json")
    document = json.loads(raw)
    require(document["x-fixture"]["license"] == "CC0-1.0", "Fixture license differs")
    conversations = [("Chat", "", row) for row in document["conversations"]]
    conversations += [("Code", workspace["path"], row)
                      for workspace in document["workspaces"] for row in workspace["sessions"]]
    require(len(conversations) == 3 and {row[2]["id"] for row in conversations} == {"old-42"}
            and len({row[2]["title"] for row in conversations}) == 1
            and len({row[1] for row in conversations}) == 3,
            "Fixture must challenge same-title/same-ID Chat and two Code ownerships")
    return raw, conversations


class ExecObservation:
    """Only execve records from this test-owned desktop and its children."""
    def __init__(self, prefix, app, cli):
        self.prefix, self.app, self.cli = prefix, app, cli

    def summary(self):
        commands, programs = Counter(), Counter()
        for trace in self.prefix.parent.glob(self.prefix.name + ".*"):
            for record in trace.read_text().splitlines():
                if not record.startswith("execve(") or not re.search(r"= 0$", record):
                    continue
                # With strace -xx, the executable and first two argv strings are hex only.
                args = [bytes.fromhex(value.replace(chr(92) + 'x', '')).decode()
                        for value in record.split('"')[1:6:2]]
                name = Path(args[0]).name
                require(name in {self.app, self.cli, "node", "env"}, "Unexpected desktop executable: " + name)
                programs[name] += 1
                if name == self.cli:
                    require(args[2] in ("list", "import", "show", "restore"), "Unexpected archive subcommand")
                    commands[args[2]] += 1
        require(programs[self.app] == 1, "Need positive evidence from the real desktop process")
        return {"executables": dict(programs), "archiveCommands": dict(commands)}

    def calls(self, verb):
        return self.summary()["archiveCommands"].get(verb, 0)


class SideEffects:
    def __init__(self, directory, ready, server):
        self.directory, self.server = directory, server
        self.host_id = ready["hostId"]
        self.host_file = directory / "dsh" / "gxde" / "host-id"
        self.expected_ids = sorted(ready[key] for key in (
            "targetSessionId", "otherSessionId", "textOnlySessionId"))
        self.titles = tuple(ready["titles"].values())
        require(len(set(self.expected_ids)) == 3, "Receiver did not provision three real sessions")
        self.identity = self.host_file.read_bytes()
        require(self.identity.decode().strip() == self.host_id, "W3 host scope differs from native host identity")
        self.baseline = self.counts()
        require(not any(self.baseline.values()), "Fresh real receiver already contains live activity")
        self.stages = [{"stage": "real-host-baseline", **self.baseline,
                        "sessionIds": self.expected_ids, "hostId": self.host_id}]
        self.traces = []

    def counts(self):
        self.server.stdin.write(b"observe\n"); self.server.stdin.flush()
        observed = json.loads(line(self.server.stdout.fileno(), 5))
        require(observed.pop("sessionIds") == self.expected_ids, "Native DSH inventory changed")
        wire = [row for row in records(self.directory / "wire.jsonl") if row["phase"] == "request"]
        events = records(self.directory / "native-events.jsonl")
        return {**observed, "promptHttp": sum(row["path"] == "/api/session/prompt" for row in wire),
                "uploadHttp": sum(row["path"] in ("/api/session/uploadFileBinary", "/api/fileUploads/upload")
                                  for row in wire),
                "userRecords": sum(row.get("type") == "user/message" for row in events),
                "approvalEvents": sum(row.get("type", "").startswith("approval/") for row in events),
                "toolEvents": sum("tool" in row.get("type", "") for row in events),
                "nativeEvents": len(events),
                "modelPrepared": sum(row["kind"] == "model-prepared" for row in events),
                "modelRequests": len(records(self.directory / "receive.jsonl"))}

    def check(self, stage, desktop=None):
        # Give queued Qt/Node work an event-loop turn; require unchanged counters
        # throughout a bounded window, not just a disconnected instantaneous zero.
        wire = []
        for _ in range(3):
            time.sleep(0.08)
            now = self.counts()
            require(now == self.baseline, stage + ": archive interaction caused native live activity")
            require(self.host_file.read_bytes() == self.identity, "Archive operations changed the W3 host-id")
            wire = [trace.summary() for trace in self.traces]
        self.stages.append({"stage": stage, **now, "hostId": self.host_id,
                            "sessionIds": self.expected_ids, "hostIdPath": "receiver/dsh/gxde/host-id", "processes": wire,
                            "desktopPid": desktop.main.pid if desktop is not None else None})
        print("F009:", stage, flush=True)


class ArchiveDesktop(_Desktop):
    def __init__(self, app, clipboard_reader, work, host, artifacts, history_cli, node, dsh_home, evidence):
        super().__init__(app, clipboard_reader, work, {}, host, work / "private-shots")
        self.artifacts.mkdir(mode=0o700)
        self.public_artifacts, self.history_cli = artifacts, history_cli
        self.receiver_evidence = evidence
        self.dsh_home = dsh_home
        self.env.update(DSH_HOME=str(dsh_home), USERPROFILE=str(self.home),
                        DSH_AGENTS_HOME=str(work / "agents"),
                        PATH=os.pathsep.join((str(history_cli.parent), str(node.parent), "/usr/bin", "/bin")),
                        QT_QUICK_CONTROLS_STYLE="Fusion")
        self.trace = None
        self.launch_number = 0

    def start(self, *, missing_cli=False):
        self.launch_number += 1
        env = dict(self.env, GXDE_DSH_LAUNCH_URL=self.host["launchUrl"])
        if missing_cli:
            empty = self.work / "empty-path"
            empty.mkdir(mode=0o700)
            env["PATH"] = str(empty)
        trace_file = self.work / ("syscalls-" + str(self.launch_number) + ".log")
        command = [shutil.which("strace"), "-D", "-ff", "-qq", "-xx", "-s", "4096",
                   "-e", "trace=execve", "-o", str(trace_file), "--", str(self.app), "--chat"]
        with (self.work / "desktop.stderr").open("ab") as log:
            self.main = sp.Popen(command, env=env, cwd=self.work, stdout=sp.DEVNULL, stderr=log)
        self.trace = ExecObservation(trace_file, self.app.name, self.history_cli.name)
        def shipping_executable():
            try:
                return (Path("/proc") / str(self.main.pid) / "exe").resolve(strict=True) == self.app
            except FileNotFoundError:
                return False
        self.wait("unmodified shipping desktop executable", shipping_executable)
        require((Path("/proc") / str(self.main.pid) / "ns/net").readlink() == Path("/proc/self/ns/net").readlink(),
                "Shipping process escaped the private network namespace")
        self.main_window()
        self.find("DSH 已连接")
        self.find("消息草稿")
        for title in self.receiver_evidence.titles:
            self.find("打开会话：" + title, action=True)
        self.receiver_evidence.traces.append(self.trace)
        self.evidence.setdefault("desktop_pids", []).append(self.main.pid)
        return self.main.pid


    def text_contains(self, text):
        return self.wait("visible " + text, lambda: next(
            (node for node in self.nodes() if text in node.text or text in node.name), None))

    def open_archive(self):
        self.click("桌面菜单")
        self.click(ENTRY)
        self.find(IMPORT, action=True)

    def picker(self, destination, *, restore=False, cancel=False):
        self.click(RESTORE if restore else IMPORT)
        title = SAVE_DIALOG if restore else OPEN_DIALOG
        def mapped():
            windows = sp.run(["xdotool", "search", "--all", "--onlyvisible", "--pid", str(self.main.pid),
                              "--name", "^" + re.escape(title)], capture_output=True, text=True, timeout=3)
            return any(_run("xdotool", "getwindowname", xid) in (title, title + " — GXDE AIOS · 桌面工作台")
                       and int(_run("xdotool", "getwindowpid", xid)) == self.main.pid for xid in windows.stdout.split())
        self.wait("native file dialog mapped: " + title, mapped)
        if destination.exists():
            # Select the real file row. Typing the absolute name of an existing file instead
            # pops up the Qt completer, whose grab consumes the next mouse press.
            self.click(destination.name, action=False)
        else:
            field = self.wait("native filename editor", lambda: next((n for n in self.nodes()
                if n.name == "File name:" and "EditableText" in n.interfaces and n.enabled), None))
            x, y, w, h = field.rect
            _run("xdotool", "mousemove", x+w//2, y+h//2, "click", 1)
            self.key("ctrl+a")
            _run("xdotool", "type", "--clearmodifiers", "--", destination.name)
        self.wait("actual filename selection", lambda: any("EditableText" in n.interfaces
            and Path(n.text).name == destination.name for n in self.nodes()))
        self.click("Cancel" if cancel else "Save" if restore else "Open")
        self.wait("native file dialog closed: " + title, lambda: not mapped())

    def digest_rows(self):
        return [node.name.removeprefix("打开归档：") for node in self.nodes()
                if node.name.startswith("打开归档：") and "Action" in node.interfaces]

    def archive_inventory(self, expected):
        self.wait("visible archive digest inventory", lambda: sorted(self.digest_rows()) == expected)
        scope = self.dsh_home / "gxde" / "legacy-chat" / sha256(self.receiver_evidence.host_id.encode())
        actual = sorted(path.stem for path in scope.glob("*.json"))
        require(actual == expected, "Real W3 archive inventory differs from the visible digest list")
        return scope

    @staticmethod
    def intersection(rect, viewport):
        x, y, width, height = rect
        vx, vy, vw, vh = viewport
        left, top, right, bottom = max(x, vx), max(y, vy), min(x + width, vx + vw), min(y + height, vy + vh)
        return (left, top, right, bottom) if right > left and bottom > top else None

    def crop(self, name, node, viewport):
        box = self.intersection(node.rect, viewport)
        require(box is not None, "Screenshot text is outside the rendered transcript")
        shot = self.screenshot(name)  # Full screen stays private; export only fixture text.
        shot.crop(box).save(self.public_artifacts / (name + ".png"))
        (self.artifacts / (name + ".png")).unlink()

    def copy_visible(self, node, viewport):
        left, top, right, bottom = self.intersection(node.rect, viewport)
        sp.run([self.source, "--clear-clipboard"], env=self.env, check=True, timeout=3)
        _run("xdotool", "mousemove", left + min(12, (right-left)//2), (top+bottom)//2, "click", 1)
        self.key("ctrl+a"); self.key("ctrl+c")
        return sp.check_output([self.source, "--read-clipboard"], env=self.env, timeout=3).decode("utf-8")

    def conversation(self, kind, workspace, row):
        label = kind + "：" + (workspace + "：" if workspace else "") + row["title"]
        # Keyboard navigation also exposes virtualized rows below the left pane.
        self.click("Chat 与 Code 工作区历史会话", action=False)
        self.key("Home")
        position = 0 if kind == "Chat" else 1 if "/a/" in workspace else 2
        for _ in range(position):
            self.key("Down")
        self.click(label)
        self.text_contains("旧 ID：" + row["id"])
        self.click("历史消息列表（按原始顺序）", action=False)
        self.key("Home")
        messages, details, role_labels = {}, {}, set()
        expected_details = {ordinal: {key: value for key, value in message.items() if key not in ("role", "content")}
                            for ordinal, message in enumerate(row["messages"], 1)}
        seen_order, previous, stationary = [], None, 0
        for _ in range(90):
            time.sleep(0.08)
            viewport = self.find("历史消息列表（按原始顺序）").rect
            visible = [node for node in self.nodes() if self.intersection(node.rect, viewport)]
            names = {node.name: node for node in visible}
            positioned = []
            for node in visible:
                match = re.fullmatch(r"历史正文：(\d+)：(system|user|assistant)", node.name)
                if not match:
                    continue
                ordinal = int(match[1])
                require(1 <= ordinal <= len(row["messages"]), "Viewer added a nonhistorical message")
                expected = row["messages"][ordinal - 1]
                require(match[2] == expected["role"], "Historical role differs in " + label)
                positioned.append((node.rect[1], ordinal))
                if ordinal not in messages:
                    content = self.copy_visible(node, viewport)
                    require(content == expected["content"], "Copied historical text or whitespace differs in " + label)
                    seen_order.append(ordinal)
                    messages[ordinal] = {"ordinal": ordinal, "role": match[2], "content": content}
            order = [ordinal for _, ordinal in sorted(positioned)]
            require(order == sorted(order), "Rendered history message order is not the original order")
            for ordinal, expected in enumerate(row["messages"], 1):
                if any(node.text == f"{ordinal} · {expected['role']}" or node.name == f"{ordinal} · {expected['role']}"
                       for node in visible):
                    role_labels.add(ordinal)
                node = names.get("历史详情：" + str(ordinal))
                if node is not None and ordinal not in details:
                    shown = json.loads(self.copy_visible(node, viewport))
                    require(shown == expected_details[ordinal], "Historical tool/approval/diff details differ")
                    details[ordinal] = {"ordinal": ordinal, "value": shown}
                    self.crop("history-" + kind.lower() + ("-a" if "/a/" in workspace else "-b" if workspace else "")
                              + "-" + str(ordinal), node, viewport)
            signature = tuple((node.name, node.rect) for node in visible if node.name.startswith(("历史正文：", "历史详情：")))
            stationary = stationary + 1 if signature == previous else 0
            if stationary == 2:
                break
            previous = signature
            self.key("Down")
        else:
            raise AssertionError("Physical transcript scrolling did not reach its end")
        require(seen_order == list(range(1, len(row["messages"]) + 1)) and role_labels == set(messages),
                "Missing, merged or reordered historical messages/role labels")
        require(set(details) == {ordinal for ordinal, value in expected_details.items() if value},
                "Historical tool/approval details were not visibly reached")
        # Clicking and typing into the final real read-only field must neither
        # edit it nor turn a historical approval/tool proposal into an action.
        target = next(node for node in visible if node.name.startswith("历史详情："))
        box = self.intersection(target.rect, viewport)
        _run("xdotool", "mousemove", (box[0] + box[2]) // 2, (box[1] + box[3]) // 2, "click", 1)
        _run("xdotool", "type", "--clearmodifiers", "--", "F009-read-only")
        require(self.find(target.name).text == target.text, "Historical detail field is editable")
        self.evidence.setdefault("conversations", []).append({
            "kind": kind, "workspace": workspace, "id": row["id"], "title": row["title"],
            "messages": list(messages.values()), "details": list(details.values()), "readOnlyInputIgnored": True})

    def exit_ui(self):
        self.click("关闭归档")
        self.absent(IMPORT)
        self.main_window()
        self.key("alt+F4")
        try:
            code = self.main.wait(timeout=6)
        except sp.TimeoutExpired as error:
            raise AssertionError("Shipping desktop did not fully exit through its window close action") from error
        require(code == 0, "Shipping desktop exited unsuccessfully")
        require(not (Path("/proc") / str(self.main.pid)).exists(), "Old shipping process still exists")
        self.trace.summary()

    def close(self):
        self.stop(self.main)
        self.accessibility.close()


def exercise(args, root, ready, observer):
    raw, conversations = fixture(args.fixture)
    work = root / "ui"
    work.mkdir(mode=0o700)
    _private_environment(work)
    # The chooser opens in the isolated desktop HOME. Use the real rows there, not CWD.
    host = {"launchUrl": ready["launchUrl"]}
    desktop = ArchiveDesktop(args.app, args.clipboard_reader, work, host, args.artifacts, args.history_cli, args.node,
                             root / "receiver/dsh", observer)
    try:
        owned = desktop.home / "owned-chat.json"
        owned.write_bytes(raw)
        before = owned.stat()
        source_identity = (before.st_ino, before.st_size, before.st_mtime_ns, before.st_mode)
        first = desktop.start()
        observer.check("first-connected", desktop)
        desktop.open_archive()
        desktop.archive_inventory([])
        desktop.picker(owned, cancel=True)
        desktop.archive_inventory([])
        require(desktop.trace.calls("import") == 0, "Picker cancellation invoked import")
        observer.check("import-picker-cancelled", desktop)
        desktop.picker(owned)
        desktop.text_contains("导入完成")
        scope = desktop.archive_inventory([FIXTURE_SHA256])
        require((scope / (FIXTURE_SHA256 + ".json")).read_bytes() == raw, "Imported W3 snapshot is not the source bytes")
        require(owned.read_bytes() == raw, "Import modified its owned source")
        observer.check("imported", desktop)
        desktop.picker(owned)
        desktop.text_contains("已在归档中")
        desktop.archive_inventory([FIXTURE_SHA256])
        require(desktop.trace.calls("import") == 2, "Expected precisely the two explicit picker imports")
        after = owned.stat()
        require((after.st_ino, after.st_size, after.st_mtime_ns, after.st_mode) == source_identity
                and owned.read_bytes() == raw, "Import/duplicate changed source bytes or metadata")
        observer.check("duplicate-picker-import", desktop)
        desktop.exit_ui()
        observer.check("first-process-exited")
        moved = work / "moved-away-chat.json"
        owned.rename(moved)
        require(not owned.exists(), "Original import path is still available")
        second = desktop.start()
        require(second != first, "Cold recovery reused the first shipping process")
        observer.check("second-connected", desktop)
        desktop.open_archive()
        desktop.archive_inventory([FIXTURE_SHA256])
        desktop.click("打开归档：" + FIXTURE_SHA256)
        for kind, workspace, row in conversations:
            desktop.conversation(kind, workspace, row)
            observer.check("cold-read-" + kind + ("-a" if "/a/" in workspace else "-b" if workspace else ""), desktop)
        require(not owned.exists(), "Cold viewer recreated or reopened the original import path")
        require(desktop.trace.calls("import") == 0, "Cold read invoked an implicit reimport")
        cancelled = desktop.home / "cancelled-recovery.json"
        desktop.picker(cancelled, restore=True, cancel=True)
        desktop.text_contains("已取消恢复")
        require(desktop.trace.calls("restore") == 0, "Save cancellation invoked restore")
        require(not cancelled.exists(), "Cancel wrote the entered recovery destination")
        observer.check("restore-picker-cancelled", desktop)
        sentinel = desktop.home / "existing-sentinel.json"
        sentinel_bytes = b"F009 existing destination must survive\x00\xff\r\n"
        sentinel.write_bytes(sentinel_bytes)
        desktop.picker(sentinel, restore=True)
        desktop.text_contains("目标已存在")
        require(sentinel.read_bytes() == sentinel_bytes, "Restore overwrote the existing sentinel")
        observer.check("restore-existing-refused", desktop)
        restored = desktop.home / "restored-original.json"
        desktop.picker(restored, restore=True)
        desktop.text_contains("恢复完成")
        restored_bytes = restored.read_bytes()
        require(restored_bytes == raw and sha256(restored_bytes) == FIXTURE_SHA256,
                "Restored file is not byte-identical to the CC0 original")
        require(desktop.trace.calls("restore") == 2, "Expected one refused and one successful explicit restore")
        shutil.copyfile(restored, args.artifacts / "restored-chat.json")
        shutil.copyfile(sentinel, args.artifacts / "existing-sentinel.bin")
        require(moved.read_bytes() == raw and sentinel.read_bytes() == sentinel_bytes and not cancelled.exists(),
                "Restore changed the source, sentinel, or previously cancelled destination")
        desktop.archive_inventory([FIXTURE_SHA256])
        observer.check("restored-exact-bytes", desktop)
        desktop.exit_ui()
        observer.check("second-process-exited")
        ui = desktop.evidence
        ui.update({"sourceBytes": len(raw), "sourceSha256": sha256(raw), "sourceUnchanged": True,
                   "sourceUnavailableBeforeSecondPid": True, "restoredSha256": sha256(restored_bytes),
                   "restoredBytes": restored.stat().st_size, "duplicateArchiveCount": 1,
                   "cancelledDestinationAbsent": True, "sentinelSha256": sha256(sentinel.read_bytes()),
                   "hostId": observer.host_id, "hostIdPath": "receiver/dsh/gxde/host-id",
                   "archiveScope": str(scope.relative_to(root))})
    finally:
        desktop.close()

    # A separate third HOME/DSH_HOME proves the actual absent-installed-command
    # boundary. The first two processes' archive is never moved or substituted.
    missing_work = root / "missing-cli"
    missing_work.mkdir(mode=0o700)
    missing_dsh = missing_work / "dsh"
    missing_dsh.mkdir(mode=0o700)
    absent = ArchiveDesktop(args.app, args.clipboard_reader, missing_work, host, args.artifacts, args.history_cli, args.node,
                            missing_dsh, observer)
    try:
        third = absent.start(missing_cli=True)
        require(third not in (first, second), "Missing-backend boundary needs its own fresh process")
        absent.open_archive()
        absent.text_contains("未找到")
        absent.text_contains("gxde-chat-history")
        require(not any("导入完成" in node.text or "恢复完成" in node.text for node in absent.nodes()),
                "Missing installed backend displayed false success")
        require(not list(missing_dsh.rglob("*.json")), "Missing backend wrote a false archive")
        observer.check("missing-cli-reported", absent)
        absent.exit_ui()
        observer.check("missing-cli-process-exited")
        ui["missingCliPid"] = third
        ui["missingCliReported"] = True
    finally:
        absent.close()
    return ui


def worker(args, root):
    require(os.readlink("/proc/self/ns/net") != os.environ["GXDE_OUTER_NETNS"], "Refusing the personal network namespace")
    require({row["ifname"] for row in json.loads(sp.check_output(["ip", "-j", "link", "show"]))} == {"lo"},
            "Private network must contain only loopback")
    require("DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ, "Refusing an inherited desktop")
    require(Path(os.environ["HOME"]).parent == root and os.environ["DBUS_SESSION_BUS_ADDRESS"].startswith("unix:"),
            "Expected isolated HOME and private session bus")
    with ExitStack() as stack:
        boot_display(stack, root)
        receiver = root / "receiver"
        receiver.mkdir(mode=0o700)
        receiver_log = stack.enter_context((root / "receiver.stderr").open("wb"))
        server = sp.Popen([args.node, Path(__file__).with_name("legacy_host_observer.mjs"), args.receiver, receiver],
                          cwd=root, stdin=sp.PIPE, stdout=sp.PIPE, stderr=receiver_log)
        def finish_server():
            server.stdin.close()
            try:
                server.wait(timeout=4)
            except sp.TimeoutExpired:
                stop(server)
        stack.callback(finish_server)
        require(line(server.stdout.fileno(), 20) == "F009_HOST_READY", "Real W3 DSH receiver did not become ready")
        ready_file = receiver / "ready.json"
        require(ready_file.stat().st_mode & 0o077 == 0, "Receiver credentials must remain private")
        ready = load(ready_file)
        url = urlsplit(ready["launchUrl"])
        require(url.scheme == "http" and url.hostname == "127.0.0.1" and url.port and not url.username,
                "Actual DSH server must be loopback-only")
        observation = SideEffects(receiver, ready, server)
        ui = exercise(args, root, ready, observation)
        observation.check("final")
        require(server.poll() is None, "Real DSH receiver died during the GUI scenario")
        result = {"scenario": "F009 shipping Qt legacy history", "display": "private Xvfb/Openbox/xcb",
                  "network": "private user/network namespace; loopback only", "inputLicense": "CC0-1.0",
                  "stages": observation.stages, "ui": ui,
                  "receiver": "actual W3 portal-host / native DSH, unchanged",
                  "observation": "native session inventory, host lifecycle/events, actual prompt/model receiver and desktop execve"}
        encoded = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        require(all(secret not in encoded for secret in ("token=", "dsh-auth-", "synthetic-portal-", ready["launchUrl"])),
                "Private login material must not escape to test artifacts")
        (args.artifacts / "result.json").write_text(encoded, encoding="utf-8")
        print("PASS: F009 two-process GUI recovery, exact bytes, unchanged live host; evidence:", args.artifacts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("app", "node", "receiver", "fixture", "history-cli", "clipboard-reader", "artifacts"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    for name in ("app", "node", "receiver", "fixture", "clipboard_reader"):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    # Preserve the installed .bin/gxde-chat-history spelling and its sibling
    # pinned node. Resolving that symlink would put the wrong directory in PATH.
    args.history_cli = Path(os.path.abspath(args.history_cli))
    require(args.history_cli.name == "gxde-chat-history" and args.history_cli.is_file()
            and os.access(args.history_cli, os.X_OK), "Supply the actual installed gxde-chat-history executable")
    fixture(args.fixture)
    mode = os.environ.get("GXDE_LEGACY_WORKER", "")
    if mode:
        root = Path(os.environ["GXDE_LEGACY_PRIVATE_ROOT"]).resolve(strict=True)
        require(Path(os.environ["HOME"]).resolve().parent == root and root.stat().st_mode & 0o077 == 0,
                "Not a private legacy-history worker")
        require(os.readlink("/proc/self/ns/net") != os.environ["GXDE_OUTER_NETNS"], "Refusing the parent network namespace")
        if mode == "net":
            sp.run(["ip", "link", "set", "lo", "up"], check=True)
            os.environ["GXDE_LEGACY_WORKER"] = "ui"
            os.execvp("dbus-run-session", ["dbus-run-session", "--", sys.executable, *sys.argv])
        require(mode == "ui", "Unrecognized private worker")
        worker(args, root)
        return
    for name in ("unshare", "ip", "dbus-run-session", "strace", "Xvfb", "openbox", "xdotool", "xprop", "xdpyinfo"):
        require(shutil.which(name), "Missing private GUI prerequisite: " + name)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=args.artifacts.resolve()))
    with tempfile.TemporaryDirectory(prefix="gxde-legacy-history-") as temporary:
        root = Path(temporary)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "1",
               "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_QUICK_CONTROLS_STYLE": "Fusion",
               "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true", "PYTHONDONTWRITEBYTECODE": "1",
               "HOME": str(root / "home"), "USERPROFILE": str(root / "home"), "DSH_HOME": str(root / "dsh"),
               "GXDE_LEGACY_PRIVATE_ROOT": temporary, "GXDE_LEGACY_WORKER": "net",
               "GXDE_OUTER_NETNS": os.readlink("/proc/self/ns/net")}
        for key, child in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                           ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "runtime"), ("TMPDIR", "tmp")):
            (root / child).mkdir(mode=0o700)
            env[key] = str(root / child)
        (root / "home").mkdir(mode=0o700)
        (root / "dsh").mkdir(mode=0o700)
        argv = []
        for name, value in vars(args).items():
            argv.extend(("--" + name.replace("_", "-"), str(value)))
        # No personal X11, D-Bus, credentials or network fallback on unsupported hosts.
        private = sp.Popen(["unshare", "--user", "--map-root-user", "--net", sys.executable,
                            str(Path(__file__).resolve()), *argv], env=env, cwd=root, start_new_session=True)
        try:
            require(private.wait(timeout=170) == 0, "Private GUI worker failed; no acceptance result was produced")
        finally:
            # Also retire strace, Xvfb, D-Bus and receiver descendants if startup
            # or an assertion failed before their local ExitStack could finish.
            try:
                os.killpg(private.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            else:
                time.sleep(0.2)
                try:
                    os.killpg(private.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            private.wait()
        summary = args.artifacts / "result.json"
        require(summary.is_file(), "GUI assertions produced no machine-readable evidence")
        latest = args.artifacts.parent / (args.artifacts.name + ".tmp")
        shutil.copyfile(summary, latest)
        latest.replace(args.artifacts.parent / "latest.json")


if __name__ == "__main__":
    main()
