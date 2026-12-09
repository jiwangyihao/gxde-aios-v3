#!/usr/bin/env python3
"""Preference migration through the shipping GUI on an isolated X11 desktop.

Only physical X input changes the application. AT-SPI, X properties, owned target
files and process-local strace are observers, not test setters. Raw inputs, logs,
traces and homes stay in the disposable private directory; artifacts are JSON.
"""
from __future__ import annotations

import argparse
import configparser
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time

from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop
from preference_capacity_host import staging_peer


FIXTURE_SHA256 = "ad57118ed1f452158231deb528852910278e290b5cc95d34ac9ee30fbc33fe04"
CHOOSE = "选择旧 config.ini"
PICKER = "选择旧版偏好文件"
PREVIEW = "旧版偏好迁移预览"
APPLY = "应用所选偏好"
CANCEL = "取消迁移"
CLOSE = "关闭迁移结果"
PANEL = "全屏时隐藏传送门"
TODO = "待办窗口始终置顶"
ROWS = {"panel": "迁移全屏隐藏传送门", "todo": "迁移待办窗口置顶"}
PREFIXES = {"panel": "全屏偏好：", "todo": "待办偏好："}
ELIGIBLE = "可迁移"
KEPT = "目标已有相同设置，已保留"
CONFLICT = "目标已有不同设置，已保留"
CAPACITY = "迁移不会更改暂存容量或移除条目。容量已满时，新条目可能无法加入。"
PORTAL_TITLE = "传送门 · GXDE AIOS"
TODO_TITLE = "待办 · GXDE AIOS"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fixture(path):
    raw = path.read_bytes()
    require(digest(raw) == FIXTURE_SHA256, "Supply the published CC0 preferences-only.ini")
    return raw


class ProcessObservation:
    """Observe only the shipping process tree, never the host or another session."""

    def __init__(self, prefix, app):
        self.prefix, self.app = prefix, app

    def summary(self):
        shipping, unix, internet, other_exec = 0, 0, 0, 0
        for trace in self.prefix.parent.glob(self.prefix.name + ".*"):
            for row in trace.read_text(encoding="utf-8").splitlines():
                if "connect(" in row:
                    internet += bool(re.search(r"sa_family=AF_INET6?\b", row))
                    unix += "sa_family=AF_UNIX" in row
                if row.startswith(("execve(", "execveat(")):
                    # -xx makes even untrusted argv unambiguous. No argv or path
                    # from the trace is ever copied into evidence or errors.
                    match = re.search(r'"((?:\\x[0-9a-f]{2})+)"', row)
                    require(match is not None, "Unrecognized private execution observation")
                    executable = bytes.fromhex(match[1].replace("\\x", "")).decode("utf-8")
                    if executable == str(self.app) and re.search(r"= 0$", row):
                        shipping += 1
                    else:
                        other_exec += 1
        require(shipping == 1 and unix > 0, "Missing positive shipping-process syscall evidence")
        require(internet == 0, "Disconnected migration attempted an IP connection")
        require(other_exec == 0, "Disconnected migration attempted another executable")
        return {"shippingExecs": shipping, "unixConnects": unix,
                "ipConnectAttempts": internet, "otherExecAttempts": other_exec}


class PreferenceDesktop(_Desktop):
    def __init__(self, app, work, name):
        _private_environment(work)
        # The attachment driver supplies input/navigation primitives; no attachment
        # source or receiver is started, and none of its acceptance suites is used.
        super().__init__(app, app, work, {}, {}, work)
        self.env.update(USERPROFILE=str(self.home), DSH_HOME=str(self.home / "dsh"),
                        DSH_AGENTS_HOME=str(self.home / "agents"),
                        XDG_STATE_HOME=str(self.home / "state"),
                        QT_QUICK_CONTROLS_STYLE="Fusion")
        for key in ("DSH_HOME", "DSH_AGENTS_HOME", "XDG_STATE_HOME"):
            Path(self.env[key]).mkdir(mode=0o700)
        self.secret = "private_value_" + secrets.token_hex(16)
        self.unknown = "unknown_key_" + secrets.token_hex(16)
        self.markers = (self.secret.encode(), self.unknown.encode(), b"extraDisplayFlag")
        self.sources, self.traces = {}, []
        self.probe = None
        self.result = {"case": name, "desktopPids": [], "stages": []}

    def write_source(self, raw, label, *, marked=True):
        directory = self.home / "manually-chosen" / "not-a-default-config-root"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / (label + ".ini")
        if marked:
            # The URL/command/credential-shaped values are entirely synthetic.
            # If followed, strace observes the attempted network/exec side effect.
            raw += ("\n[private-fixture]\n" + self.unknown + "=" + self.secret
                    + "\n[credentials]\ntoken=" + self.secret
                    + "\n[model]\napiKey=" + self.secret
                    + "\nendpoint=http://127.0.0.1:9/" + self.secret
                    + "\n[mcp]\ncommand=/bin/sh -c 'touch " + str(self.work / "forbidden-effect") + "'"
                    + "\n[remote]\nauthorization=" + self.secret + "\n").encode()
        path.write_bytes(raw)
        self.sources[path] = digest(raw)
        return path

    def start(self):
        prefix = self.work / ("syscalls-" + str(len(self.traces) + 1))
        with (self.work / "desktop.output").open("ab") as log:
            self.main = sp.Popen(
                ["strace", "-D", "-ff", "-qq", "-xx", "-s", "4096", "-e",
                 "trace=connect,execve,execveat", "-o", str(prefix), "--", str(self.app), "--chat"],
                cwd=self.work, env=self.env, stdout=log, stderr=log)
        self.traces.append(ProcessObservation(prefix, self.app))

        def shipping():
            try:
                return (Path("/proc") / str(self.main.pid) / "exe").resolve(strict=True) == self.app
            except FileNotFoundError:
                return False

        self.wait("shipping executable", shipping)
        require((Path("/proc") / str(self.main.pid) / "ns/net").readlink()
                == Path("/proc/self/ns/net").readlink(), "Desktop escaped the private namespace")
        self.main_window()
        self.find("连接 DSH", action=True)
        self.result["desktopPids"].append(self.main.pid)
        return self.main.pid

    def restart(self):
        previous = self.main.pid
        self.main_window()
        self.key("alt+F4")
        require(self.main.wait(timeout=6) == 0 and not Path("/proc", str(previous)).exists(),
                "The first production desktop did not exit normally")
        self.main = None
        current = self.start()
        require(current != previous, "Cold start reused the original desktop process")
        self.result.setdefault("coldStarts", []).append({"exited": previous, "exitCode": 0, "started": current})

    def nodes(self, pid=None):
        nodes = self.accessibility.nodes(pid or self.main.pid)
        for node in nodes:
            text = (node.name + "\n" + node.text).encode()
            require(not any(marker in text for marker in self.markers), "Ignored input leaked into accessibility/UI")
        return [node for node in nodes if node.visible]

    def control(self, name):
        def lookup():
            matches = [node for node in self.nodes() if node.name == name and "Action" in node.interfaces]
            require(len(matches) <= 1, "Ambiguous expected preference control")
            return matches[0] if matches else None
        return self.wait("expected preference control", lookup)

    def checked(self, name):
        return bool(self.control(name).states & _CHECKED)

    def set_checked(self, name, value):
        if self.checked(name) != value:
            if name == PANEL:
                self.click_setting(name)
            else:
                self.click(name)
        self.wait("physical checkbox state", lambda: self.checked(name) == value)

    def settings(self):
        self.main_window()
        if not any(node.name == PANEL for node in self.nodes()):
            self.click("连接 DSH")
        tab = self.wait("desktop integration entry", lambda: next((n for n in self.accessibility.nodes(self.main.pid, role="list item")
                        if n.name == "桌面集成" and n.visible), None))
        if not tab.states & (1 << 23):
            x, y, w, h = tab.rect
            _run("xdotool", "mousemove", x+w//2, y+h//2, "click", 1)
        self.find(PANEL, action=True)

    def close_settings(self):
        self.key("Escape")
        self.absent(PANEL)

    def panel_control(self, value=None):
        self.settings()
        if value is not None:
            self.set_checked(PANEL, value)
        actual = self.checked(PANEL)
        self.close_settings()
        return actual

    def mapped(self, title, *, pid=None):
        command = ["xdotool", "search", "--all", "--onlyvisible"]
        if pid is not None:
            command += ["--pid", str(pid)]
        command += ["--name", "^" + re.escape(title) + "$"]
        process = sp.run(command, capture_output=True, text=True, timeout=3)
        require(process.returncode in (0, 1), "Private window lookup failed")
        windows = process.stdout.split()
        require(len(windows) <= 1, "Ambiguous private scenario window")
        return windows[0] if windows else None

    def click_setting(self, name):
        dialogs = [node for node in self.accessibility.nodes(self.main.pid, role="dialog")
                   if node.visible and node.name == "工作台设置"]
        require(len(dialogs) == 1, "Expected one visible settings dialog")
        x, y, width, height = dialogs[0].rect
        # The vertical scrollbar spans the clipped page, unlike its dialog or its content.
        spans = {(top, top + h) for n in self.accessibility.nodes(self.main.pid, role="scroll bar")
                 for left, top, w, h in (n.rect,)
                 if h > w > 0 and x <= left < x + width and y <= top < top + h <= y + height}
        require(len(spans) == 1, "Cannot identify the settings page viewport")
        top, bottom = spans.pop()
        last_point = None
        stable_since = 0.0

        def reveal_control():
            nonlocal last_point, stable_since
            buttons = [n for n in self.nodes() if n.name == name and n.enabled and "Action" in n.interfaces]
            require(len(buttons) <= 1, "Ambiguous settings control")
            if buttons:
                bx, by, bw, bh = buttons[0].rect
                point = (bx + bw // 2, by + bh // 2)
                if x <= point[0] < x + width and top <= point[1] < bottom:
                    # A wheel event animates the page after the point first enters the viewport.
                    # Do not press coordinates sampled while the button is still moving.
                    now = time.monotonic()
                    if point != last_point:
                        last_point, stable_since = point, now
                    return point if now - stable_since >= 0.2 else None
            # Scroll the page body, not the fullscreen checkbox at the edge of the viewport.
            last_point = None
            _run("xdotool", "mousemove", x + width // 2, (top + bottom) // 2,
                 "click", "--repeat", 3, "--delay", 65, 5)
            return False

        point = self.wait(name, reveal_control)
        _run("xdotool", "mousemove", *point, "click", 1)

    def native_picker(self, path, *, cancel=False):
        self.click_setting(CHOOSE)
        title = "^" + re.escape(PICKER) + "($| — )"

        def mapped():
            result = sp.run(["xdotool", "search", "--all", "--onlyvisible", "--pid", str(self.main.pid),
                             "--name", title], capture_output=True, text=True, timeout=3)
            require(result.returncode in (0, 1), "Native picker lookup failed")
            windows = result.stdout.split()
            require(len(windows) <= 1, "Ambiguous native file chooser")
            return windows[0] if windows else None

        self.wait("real native file chooser mapped", mapped)
        def select_row(name, directory=False):
            def row_point():
                rows = [node for node in self.nodes() if node.name == name and node.enabled
                        and "TableCell" in node.interfaces]
                if not rows:
                    return None
                # Qt exposes both icon and detail cells. Hit the shared name area, not
                # the centre of an inactive view or the size/date columns in Detail View.
                rects = {r.rect for r in rows}
                x, y = max(r[0] for r in rects), max(r[1] for r in rects)
                right, bottom = min(r[0]+r[2] for r in rects), min(r[1]+r[3] for r in rects)
                if right <= x+1 or bottom <= y+1:
                    x, y, width, height = max(rects, key=lambda r: r[2])
                    right, bottom = x+width, y+height
                return x + min(32, (right-x)//2), (y+bottom)//2
            x, y = self.wait("real chooser row", row_point)
            args = ["xdotool", "mousemove", x, y, "click"]
            if directory:
                args += ["--repeat", "2", "--delay", "85"]
            _run(*args, "1")

        # This dialog starts in its test-owned HOME. Ordinary row navigation avoids
        # the filename completer that can grab a click after a typed directory name.
        for component in path.parent.relative_to(self.home).parts:
            select_row(component, directory=True)
        select_row(path.name)
        self.wait("real chooser file selection", lambda: any(
            "EditableText" in node.interfaces and Path(node.text).name == path.name for node in self.nodes()))
        # Operate the selected file in the native dialog without depending on Qt's translated button captions.
        self.key("Escape" if cancel else "Return")
        self.wait("native chooser closed", lambda: not mapped())
        if cancel:
            require(not any(node.name == PREVIEW for node in self.nodes()), "Cancelled chooser opened a preview")
        else:
            self.find(PREVIEW)

    def statuses(self, expected):
        for row, reason in expected.items():
            self.find(PREFIXES[row] + reason)

    def preview(self, path, expected, *, capacity=True):
        self.settings()
        self.native_picker(path)
        self.statuses(expected)
        selection = {}
        for row, label in ROWS.items():
            node = self.control(label)
            require(not node.states & _CHECKED, "Preview preselected a preference")
            require(node.enabled == (expected[row] == ELIGIBLE), "Preview eligibility disagrees with row status")
            selection[row] = {"checked": False, "enabled": node.enabled}
        require(not self.control(APPLY).enabled, "Apply is enabled without an explicit selection")
        if capacity:
            self.find(CAPACITY)
        return {"status": dict(expected), "selection": selection,
                "applyEnabled": False, "capacityExplanation": capacity, "nativeChooser": True}

    def apply(self, selected, expected):
        require(bool(selected), "The test must choose at least one eligible preference")
        for row in selected:
            require(expected[row] == ELIGIBLE, "The test selected an ineligible row")
            self.set_checked(ROWS[row], True)
        require(self.control(APPLY).enabled, "Explicit eligible selection did not enable Apply")
        self.click(APPLY)
        after = {row: "已迁移" if row in selected else "未选择" if reason == ELIGIBLE else reason
                 for row, reason in expected.items()}
        self.statuses(after)
        self.find(CLOSE, action=True)
        self.click(CLOSE)
        self.absent(PREVIEW)
        self.close_settings()
        return {"selected": sorted(selected), "status": after}

    def cancel_preview(self):
        self.click(CANCEL)
        self.absent(PREVIEW)
        self.close_settings()

    def desk(self):
        files = list((self.home / "data").rglob("desk.json"))
        require(len(files) <= 1, "Ambiguous test-owned desk store")
        return json.loads(files[0].read_bytes()) if files else {}

    def preferences(self):
        path = self.home / "config" / "GXDE" / "gxde-aios-desktop.conf"
        panel = None
        if path.exists():
            parser = configparser.RawConfigParser()
            parser.optionxform = str
            parser.read(path, encoding="utf-8")
            if parser.has_option("panel", "hideOnFullscreen"):
                raw = parser.get("panel", "hideOnFullscreen")
                require(raw in ("true", "false"), "Unexpected test-owned persisted panel value")
                panel = raw == "true"
        state = self.desk()
        todo = state.get("todoOnTop")
        require("todoOnTop" not in state or type(todo) is bool, "Unexpected test-owned persisted Todo value")
        return {"panel": panel, "todo": todo}

    def no_todo_write(self):
        require(self.preferences()["todo"] is None, "Unselected/invalid Todo preference was persisted")
        require(not self.mapped(TODO_TITLE, pid=self.main.pid), "Fresh Todo was opened before import")

    def todo_control(self, expected, *, set_value=False):
        self.main_window()
        self.click("待办")
        window = self.wait('mapped Todo', lambda: self.mapped(TODO_TITLE, pid=self.main.pid))
        _run('xdotool', 'windowmove', '--sync', window, 1200, 55, 'windowactivate', '--sync', window)
        self.click("待办窗口操作")
        if set_value and self.checked(TODO) != expected:
            self.click(TODO)
            self.absent(TODO)
            self.click("待办窗口操作")
        require(self.checked(TODO) == expected, "Actual Todo menu preference disagrees with expected value")
        self.key("Escape")
        self.absent(TODO)

        def effect():
            window = self.mapped(TODO_TITLE, pid=self.main.pid)
            return window and ("_NET_WM_STATE_ABOVE" in _run("xprop", "-id", window, "_NET_WM_STATE")) == expected

        self.wait("actual Todo ABOVE effect", effect)
        observation = {"checked": expected, "mapped": True, "above": expected}
        # Refocus the potentially recreated QWindow before the real close key.
        window = self.mapped(TODO_TITLE, pid=self.main.pid)
        _run("xdotool", "windowactivate", "--sync", window)
        self.key("Escape")
        self.wait("Todo hidden", lambda: not self.mapped(TODO_TITLE, pid=self.main.pid))
        return observation

    def controls(self, panel, todo):
        require(self.panel_control() == panel, "Actual fullscreen checkbox disagrees with expected preference")
        return {"panel": {"checked": panel}, "todo": self.todo_control(todo)}

    def portal_effect(self, hidden):
        self.portal()
        self.set_checked("固定传送门面板", True)
        require(self.mapped(PORTAL_TITLE, pid=self.main.pid), "Real Portal was not mapped before fullscreen")
        title = "Private preference probe " + secrets.token_hex(8)
        self.probe = sp.Popen(["xmessage", "-title", title, "-geometry", "400x180+1100+770",
                               "-buttons", "Close:0", "Private fullscreen observation"],
                              env=self.env, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        try:
            window = self.wait("private fullscreen probe", lambda: self.mapped(title))
            _run("xdotool", "windowactivate", "--sync", window)

            def fullscreen():
                require(self.probe.poll() is None, "Private fullscreen probe exited")
                return "_NET_WM_STATE_FULLSCREEN" in _run("xprop", "-id", window, "_NET_WM_STATE")

            require(not fullscreen(), "Probe unexpectedly started fullscreen")
            # The private WM has this single explicit keybinding. This is a real
            # WM transition, not a direct property assignment to a Qt test double.
            self.key("alt+F11")
            self.wait("probe EWMH fullscreen entered", fullscreen)
            self.wait("Portal fullscreen mapping", lambda: bool(self.mapped(PORTAL_TITLE, pid=self.main.pid)) != hidden)
            deadline = time.monotonic() + 0.4
            while time.monotonic() < deadline:
                require(fullscreen() and bool(self.mapped(PORTAL_TITLE, pid=self.main.pid)) != hidden,
                        "Portal did not maintain the expected fullscreen effect")
                time.sleep(0.05)
            _run("xdotool", "windowactivate", "--sync", window)
            self.key("alt+F11")
            self.wait("probe EWMH fullscreen exited", lambda: not fullscreen())
            self.wait("pinned Portal restored", lambda: self.mapped(PORTAL_TITLE, pid=self.main.pid))
            observation = {"hidePreference": hidden, "pinned": True, "beforeMapped": True,
                           "fullscreen": {"probeFullscreen": True, "portalMapped": not hidden},
                           "after": {"probeFullscreen": False, "portalMapped": True}}
        finally:
            stop(self.probe)
            self.probe = None
        self.click("隐藏传送门")
        self.wait("Portal hidden by its control", lambda: not self.mapped(PORTAL_TITLE, pid=self.main.pid))
        return observation

    def audit(self, *, include_ui=True):
        require(all(path.is_file() and digest(path.read_bytes()) == original
                    for path, original in self.sources.items()), "Selected source changed")
        require(not (self.work / "forbidden-effect").exists(), "Ignored command produced a side effect")
        # Scan only owned temporary files. Include hexadecimal strace spelling,
        # so even a failed execution containing a private marker cannot hide it.
        needles = self.markers + tuple(b"".join(b"\\x%02x" % byte for byte in marker) for marker in self.markers)
        overlap = max(map(len, needles)) - 1
        def outputs():
            yield from self.work.rglob("*")
            for key in ("TMPDIR", "XDG_RUNTIME_DIR"):
                yield from Path(self.env[key]).rglob("*")
            yield Path(os.environ["GXDE_PREFERENCES_ROOT"]) / "launcher.output"

        for path in outputs():
            if path in self.sources or not path.is_file() or path.is_symlink():
                continue
            with path.open("rb") as stream:
                tail = b""
                while block := stream.read(65536):
                    data = tail + block
                    require(not any(marker in data for marker in needles), "Ignored source material leaked to a log/cache/target")
                    tail = data[-overlap:]
        if include_ui:
            self.nodes()  # Include non-visible AT-SPI nodes in the leak assertion.
        return {"sourcesUnchanged": True, "privateEchoes": 0,
                "processes": [trace.summary() for trace in self.traces]}

    def checkpoint(self, stage, **evidence):
        self.result["stages"].append({"stage": stage, "persisted": self.preferences(),
                                      **evidence, "observation": self.audit()})

    def close(self):
        if self.probe is not None:
            stop(self.probe)
        super().close()


def selective(ui, raw):
    path = ui.write_source(raw, "selective")
    ui.start()
    require(ui.panel_control() is False, "Fresh fullscreen preference is not false")
    ui.no_todo_write()
    before = ui.preferences()
    require(before == {"panel": None, "todo": None}, "Fresh target is not unconfigured")
    ui.checkpoint("fresh-no-autodiscovery", controls={"panel": {"checked": False}, "todo": {"notOpened": True}})
    ui.settings()
    ui.native_picker(path, cancel=True)
    ui.close_settings()
    require(ui.preferences() == before and ui.panel_control() is False, "Cancelling first chooser changed a target")
    ui.no_todo_write()
    ui.checkpoint("first-chooser-cancelled", controls={"panel": {"checked": False}, "todo": {"notOpened": True}})
    eligible = {"panel": ELIGIBLE, "todo": ELIGIBLE}
    preview = ui.preview(path, eligible)
    ui.cancel_preview()
    require(ui.preferences() == before and ui.panel_control() is False, "Preview cancellation changed a target")
    ui.no_todo_write()
    ui.checkpoint("preview-only-cancelled", preview=preview,
                  controls={"panel": {"checked": False}, "todo": {"notOpened": True}})
    preview = ui.preview(path, eligible)
    applied = ui.apply({"panel"}, eligible)
    require(ui.panel_control() is True, "Panel-only import did not change the real checkbox")
    ui.no_todo_write()
    ui.checkpoint("panel-only-no-todo-persistence", preview=preview, applied=applied,
                  controls={"panel": {"checked": True}, "todo": {"notOpened": True}})
    remaining = {"panel": KEPT, "todo": ELIGIBLE}
    preview = ui.preview(path, remaining)
    applied = ui.apply({"todo"}, remaining)
    ui.checkpoint("remaining-row-independently-selected", preview=preview, applied=applied,
                  controls=ui.controls(True, False))


def clean_cold(ui, raw):
    path = ui.write_source(raw, "published-copy", marked=False)
    # A separate, unselected source supplies per-case unknown/secret canaries;
    # the clean two-selection import itself is byte-for-byte the CC0 sample.
    marked = ui.write_source(raw, "marked-repeat")
    ui.start()
    require(ui.panel_control() is False, "Fresh panel checkbox is not at its default")
    ui.no_todo_write()
    eligible = {"panel": ELIGIBLE, "todo": ELIGIBLE}
    preview = ui.preview(path, eligible)
    applied = ui.apply({"panel", "todo"}, eligible)
    ui.checkpoint("clean-both-selected", preview=preview, applied=applied, controls=ui.controls(True, False),
                  publishedCopySha256=FIXTURE_SHA256, nondefaultSourcePath=True)
    first = ui.main.pid
    ui.restart()
    require(ui.main.pid != first, "Cold observation reused the first shipping process")
    ui.checkpoint("distinct-shipping-cold-state", controls=ui.controls(True, False),
                  portalEffect=ui.portal_effect(True))
    kept = {"panel": KEPT, "todo": KEPT}
    preview = ui.preview(marked, kept)
    ui.cancel_preview()
    ui.checkpoint("same-targets-kept", preview=preview, controls=ui.controls(True, False))
    require(ui.panel_control(False) is False, "Official fullscreen control did not save false")
    todo = ui.todo_control(True, set_value=True)
    ui.checkpoint("user-modified-with-real-effects", controls={"panel": {"checked": False}, "todo": todo},
                  portalEffect=ui.portal_effect(False))
    ui.restart()
    ui.checkpoint("user-modification-cold-state", controls=ui.controls(False, True))
    conflicts = {"panel": CONFLICT, "todo": CONFLICT}
    before = ui.preferences()
    preview = ui.preview(marked, conflicts)
    ui.cancel_preview()
    require(ui.preferences() == before, "Repeated import overwrote a later user choice")
    ui.checkpoint("repeat-does-not-overwrite", preview=preview, controls=ui.controls(False, True))


def conflict(ui, raw, row):
    path = ui.write_source(raw, "conflict")
    ui.start()
    if row == "panel":
        # Equal to the default is still an explicitly persisted false. Going
        # through true proves this is a real user write, not a no-op click.
        require(ui.panel_control(True), "Official control did not save true")
        require(ui.panel_control(False) is False, "Official control did not save default-valued false")
        ui.no_todo_write()
        require(ui.preferences()["panel"] is False, "Explicit default-valued false was not persisted")
    else:
        ui.todo_control(False, set_value=True)
        ui.todo_control(True, set_value=True)
        require(ui.preferences() == {"panel": None, "todo": True}, "Official Todo setup did not preserve panel eligibility")
    other = "todo" if row == "panel" else "panel"
    expected = {row: CONFLICT, other: ELIGIBLE}
    preview = ui.preview(path, expected)
    applied = ui.apply({other}, expected)
    ui.checkpoint("persisted-conflict-independent-other-row", preview=preview, applied=applied,
                  explicitDefaultValuedWrite=True, controls=ui.controls(row != "panel", row == "todo"))


def variant(ui, raw, row, kind):
    text = raw.decode()
    original = "hideOnFullscreen=true" if row == "panel" else "keepAbove=false"
    replacement = {"missing": "", "invalid": original.split("=")[0] + "=" + ui.secret,
                   "duplicate": original + "\n" + original.split("=")[0] + "=" + ("false" if row == "panel" else "true")}[kind]
    require(text.count(original) == 1, "Fixture key is not unique")
    path = ui.write_source(text.replace(original, replacement).encode(), kind)
    ui.start()
    ui.no_todo_write()
    other = "todo" if row == "panel" else "panel"
    expected = {row: {"missing": "旧档缺少此项", "invalid": "旧值无效", "duplicate": "旧键重复"}[kind], other: ELIGIBLE}
    preview = ui.preview(path, expected)
    applied = ui.apply({other}, expected)
    require(ui.preferences()[row] is None, "Rejected source row wrote its target")
    if row == "todo":
        ui.no_todo_write()
    ui.checkpoint("rejected-row-independent-other-row", preview=preview, applied=applied,
                  rejectedTargetAbsentBeforeOpeningTodo=True,
                  controls=ui.controls(row != "panel", row == "todo"))


def malformed(ui, raw):
    path = ui.write_source(raw + b"\n[broken-section\n", "invalid-structure")
    ui.start()
    before = ui.preferences()
    ui.settings()
    ui.native_picker(path)
    ui.find("文件结构无法可靠识别，未应用。")
    require(not ui.control(APPLY).enabled, "Structurally invalid source can be applied")
    for name in ROWS.values():
        node = ui.control(name)
        require(not node.enabled and not node.states & _CHECKED, "Invalid structure retained an eligible partial result")
    ui.cancel_preview()
    require(ui.preferences() == before, "Invalid structure partially changed a target")
    ui.no_todo_write()
    require(ui.panel_control() is False, "Invalid structure changed the real panel control")
    ui.checkpoint("invalid-structure-no-partial-application", controls={"panel": {"checked": False}, "todo": {"notOpened": True}})


def capacity(ui, raw, runtime):
    path = ui.write_source(raw, "capacity-only-explanation")
    with staging_peer(ui, runtime) as (peer, snapshot):
        def add(number):
            text = "Owned capacity item " + str(number)
            peer.click("添加文本")
            peer.click("待暂存文本", action=False)
            _run("xdotool", "type", "--clearmodifiers", "--", text)
            peer.click("保存")
            peer.absent("待暂存文本")
            peer.find(str(number) + " / 200")

        peer.portal()
        for number in range(1, 5):
            add(number)
        before = snapshot("before-migration")
        require([item["text"] for item in before["items"]] == ["Owned capacity item " + str(i) for i in (4, 3, 2, 1)],
                "Four ordered entries must exist above the old limit before migration")
        peer.click("隐藏传送门")
        ui.start()  # Disconnected and traced, unlike the distinct staging peer.
        ui.todo_control(False, set_value=True)
        ui.todo_control(True, set_value=True)  # Establish a real explicit conflict; staging no longer writes Todo prefs.
        expected = {"panel": ELIGIBLE, "todo": CONFLICT}
        preview = ui.preview(path, expected)
        applied = ui.apply({"panel"}, expected)
        require(snapshot("after-migration") == before, "Migration changed the authoritative staging revision, content or order")
        peer.portal()
        peer.find("4 / 200")
        add(5)
        after = snapshot("after-insertion")
        require(len(after["items"]) == 5 and after["items"][0]["text"] == "Owned capacity item 5"
                and after["items"][1:] == before["items"], "Adding a fifth item changed an earlier entry")
        peer.click("隐藏传送门")
        ui.checkpoint("capacity-explanatory-no-eviction", preview=preview, applied=applied,
                      controls=ui.controls(True, True), capacity={"visibleLimitBefore": 200, "visibleLimitAfter": 200,
                      "itemsBefore": len(before["items"]), "itemsAfterImport": 4, "itemsAfterInsertion": len(after["items"]),
                      "existingItemsUnchanged": True, "authority": "stock Portal service and authenticated carrier",
                      "policy": "no legacy tail eviction"})


def migration_cases(runtime):
    cases = [("fresh-selective-cancellation", selective), ("clean-both-cold-repeat", clean_cold),
             ("panel-explicit-false-conflict", lambda ui, raw: conflict(ui, raw, "panel")),
             ("todo-explicit-default-conflict", lambda ui, raw: conflict(ui, raw, "todo"))]
    for row in ROWS:
        for kind in ("missing", "invalid", "duplicate"):
            cases.append((row + "-" + kind, lambda ui, raw, r=row, k=kind: variant(ui, raw, r, k)))
    return cases + [("invalid-structure", malformed), ("capacity-no-eviction", lambda ui, raw: capacity(ui, raw, runtime))]


BATCHES = 4  # Separate network/display/profile per worker. No input, state or UI focus is shared.


def worker(args, root):
    require(os.readlink("/proc/self/ns/net") != os.environ["GXDE_OUTER_NETNS"], "Refusing the personal network namespace")
    require({row["ifname"] for row in json.loads(sp.check_output(["ip", "-j", "link", "show"]))} == {"lo"},
            "Private network must contain only loopback")
    require("DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ, "Refusing an inherited display")
    require(Path(os.environ["HOME"]).parent == root and os.environ["DBUS_SESSION_BUS_ADDRESS"].startswith("unix:"),
            "Expected private HOME and session bus")
    result = {"scenario": "preference-migration-x11", "status": "failed", "inputLicense": "CC0-1.0",
              "isolation": "private HOME/XDG, Xvfb/Openbox, session/accessibility D-Bus, user/network namespace",
              "interaction": "physical X input; real shipping controls and native QFileDialog",
              "sideEffectObservation": "migration Qt process tree: no IP or secondary executable attempts",
              "limitations": ["All imports are disconnected. Only a separate Qt staging peer connects to the private Portal for the capacity case.",
                              "Syscall evidence establishes no IP connection/secondary execution, not connected-host behavior.",
                              "Fresh Todo is deliberately not opened until its target-absence assertion or import completes.",
                              "Capacity uses five owned entries, not a full 200-item saturation test."], "cases": []}
    active = None
    try:
        raw = fixture(args.fixture)
        with ExitStack() as stack:
            # Bind the physical fullscreen key explicitly in this test-owned WM
            # config; never read, replace or reload the user's window manager.
            config = root / "config" / "openbox"
            config.mkdir(mode=0o700)
            (config / "rc.xml").write_text(
                '<?xml version="1.0"?><openbox_config xmlns="http://openbox.org/3.4/rc">'
                '<keyboard><keybind key="A-F11"><action name="ToggleFullscreen"/></keybind>'
                '<keybind key="A-F4"><action name="Close"/></keybind></keyboard>'
                '</openbox_config>\n', encoding="utf-8")
            locale = root / 'locale'
            locale.mkdir(mode=0o700)
            sp.run(['localedef', '--no-archive', '-i', 'zh_CN', '-f', 'UTF-8', str(locale / 'zh_CN.UTF-8')], check=True)
            boot_display(stack, root)
            for name, exercise in migration_cases(args.runtime)[int(os.environ["GXDE_PREFERENCE_BATCH"])::BATCHES]:
                work = root / name
                work.mkdir(mode=0o700)
                active = PreferenceDesktop(args.app, work, name)
                active.env.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', LOCPATH=str(locale))
                result["cases"].append(active.result)
                try:
                    exercise(active, raw)
                    active.checkpoint("complete")
                    active.stop(active.main)
                    active.result["shutdownObservation"] = active.audit(include_ui=False)
                finally:
                    active.close()
                active = None
        result["status"] = "passed"
    except Exception as error:
        # Never forward a DBus error, private command line, input or raw log.
        result["failure"] = {"type": type(error).__name__, "case": active.result["case"] if active else "startup",
                             "lastCompletedStage": active.result["stages"][-1]["stage"]
                             if active and active.result["stages"] else "none"}
        if isinstance(error, AssertionError):
            message = str(error)
            if active is None or not any(marker in message.encode() for marker in active.markers):
                result["failure"]["check"] = message.replace(str(root), "<private>")
        raise RuntimeError("Private preference migration failed; see sanitized result.json") from None
    finally:
        (args.artifacts / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("app", "fixture", "artifacts"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--runtime", type=Path, default=os.environ.get("GXDE_TEST_PREFERENCE_RUNTIME",
                        Path(__file__).resolve().parents[2] / "gxde-aios-plugins"), help="Built local DSH/Portal runtime for capacity setup")
    args = parser.parse_args()
    os.umask(0o077)
    args.app = args.app.resolve(strict=True)
    args.fixture = args.fixture.resolve(strict=True)
    args.runtime = args.runtime.resolve()
    mode = os.environ.get("GXDE_PREFERENCES_WORKER", "")
    if mode:
        root = Path(os.environ["GXDE_PREFERENCES_ROOT"]).resolve(strict=True)
        require(Path(os.environ["HOME"]).resolve().parent == root and root.stat().st_mode & 0o077 == 0,
                "Not a private preference worker")
        require(os.readlink("/proc/self/ns/net") != os.environ["GXDE_OUTER_NETNS"], "Refusing parent network namespace")
        if mode == "net":
            sp.run(["ip", "link", "set", "lo", "up"], check=True)
            os.environ["GXDE_PREFERENCES_WORKER"] = "ui"
            os.execvp("dbus-run-session", ["dbus-run-session", "--", sys.executable, *sys.argv])
        require(mode == "ui", "Unknown private worker mode")
        worker(args, root)
        return
    fixture(args.fixture)
    for name in ("unshare", "ip", "dbus-run-session", "dbus-daemon", "strace", "Xvfb", "openbox", "xdotool", "xprop", "xdpyinfo", "xmessage"):
        require(shutil.which(name), "Missing private GUI prerequisite: " + name)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=args.artifacts.resolve()))
    with ThreadPoolExecutor(max_workers=BATCHES) as pool:
        groups = list(pool.map(lambda index: run_batch(args, index), range(BATCHES)))
    result = {k: v for k, v in groups[0].items() if k not in ("cases", "failure", "status")}
    cases = [case for group in groups for case in group.get("cases", [])]
    expected = [name for name, _ in migration_cases(args.runtime)]
    by_name = {case["case"]: case for case in cases}
    failures = [group.get("failure", {"case": "isolated-launcher"}) for group in groups if group.get("status") != "passed"]
    complete = not failures and len(cases) == len(expected) and set(by_name) == set(expected)
    result.update(status="passed" if complete else "failed", cases=[by_name[n] for n in expected if n in by_name])
    if not complete:
        result["failure"] = failures[0] if failures else {"check": "Incomplete migration case inventory"}
    summary = args.artifacts / "result.json"
    summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    latest = args.artifacts.parent / (args.artifacts.name + ".tmp")
    shutil.copyfile(summary, latest)
    latest.replace(args.artifacts.parent / "latest.json")
    require(complete, "Private preference acceptance failed; inspect sanitized result.json")
    print("PASS: preference migration real controls/window effects; evidence:", args.artifacts)


def run_batch(args, index):
    # Keep the namespace's Unix socket paths short even under a deeply nested build TMPDIR.
    with tempfile.TemporaryDirectory(prefix="gxdep-", dir="/tmp") as temporary:
        root = Path(temporary)
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "CI": "1",
               "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_QUICK_CONTROLS_STYLE": "Fusion",
               "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true", "PYTHONDONTWRITEBYTECODE": "1",
               "HOME": str(root / "home"), "USERPROFILE": str(root / "home"),
               "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(root / "no-system-bus"),
               "GXDE_PREFERENCES_ROOT": temporary, "GXDE_PREFERENCES_WORKER": "net",
               "GXDE_PREFERENCE_BATCH": str(index),
               "GXDE_OUTER_NETNS": os.readlink("/proc/self/ns/net")}
        for key, name in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                          ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "runtime"), ("TMPDIR", "tmp")):
            (root / name).mkdir(mode=0o700)
            env[key] = str(root / name)
        (root / "home").mkdir(mode=0o700)
        command = ["unshare", "--user", "--map-root-user", "--net", "--pid", "--fork", "--kill-child", "--mount-proc",
                   sys.executable, str(Path(__file__).resolve()), "--app", str(args.app), "--fixture", str(args.fixture),
                   "--runtime", str(args.runtime), "--artifacts", str(root)]
        # Infrastructure output is also private; publish no tracebacks/argv.
        with (root / "launcher.output").open("wb") as log:
            process = sp.Popen(command, env=env, cwd=root, stdout=log, stderr=log, start_new_session=True)
            timed_out = False
            try:
                succeeded = process.wait(timeout=300) == 0
            except sp.TimeoutExpired:
                succeeded = False
                timed_out = True
            finally:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                else:
                    time.sleep(0.2)
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait()
        summary = root / "result.json"
        if not summary.exists():
            return {"status": "failed", "failure": {"case": "isolated-launcher",
                    "type": "Timeout" if timed_out else "WorkerExit"}}
        result = json.loads(summary.read_bytes())
        if not succeeded:
            result["status"] = "failed"
        return result


if __name__ == "__main__":
    main()
