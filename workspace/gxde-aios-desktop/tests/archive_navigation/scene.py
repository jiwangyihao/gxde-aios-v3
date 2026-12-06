"""Installed archive navigation on the runner's private X11 seat.

Call exercise(pid, archive_id, original_v1_fixture, artifacts) once per process.
The runner owns installation, preseed, private profiles and narrow/large launches.
Only physical input changes the application; accessibility and X geometry are read-only.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility, _Desktop, _private_environment, _require, _run
from d1_native_controls import _Witness, _inside
from entrypoint_tray import _process, _search, _window
from portal_popup_x11 import MAIN, same_caption

ARCHIVE = "旧版聊天归档"
MENU = "桌面菜单"
ARCHIVES = "本机归档列表"
CONVERSATIONS = "Chat 与 Code 工作区历史会话"
TRANSCRIPT = "历史消息列表（按原始顺序）"
FOCUSED, SELECTED, EDITABLE = 1 << 12, 1 << 23, 1 << 7
TEXT = "org.a11y.atspi.Text"
PROPERTIES = "org.freedesktop.DBus.Properties"
ACCESSIBLE = "org.a11y.atspi.Accessible"


def digest(value):
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def intersection(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x, y, right - x, bottom - y) if right > x and bottom > y else None


def conversations(fixture):
    rows = [("聊天：" + row.get("title", ""), row) for row in fixture["conversations"]]
    rows.extend(("代码：" + workspace["path"] + "：" + row.get("title", ""), row)
                for workspace in fixture["workspaces"] for row in workspace["sessions"])
    _require(rows and rows[-1][0].startswith("代码：") and len(rows) >= 2,
             "Fixture needs a non-first final Code conversation")
    _require(rows[-1][1]["messages"], "Target conversation needs original messages")
    return rows


class Scene(_Desktop):
    # Reuse the existing complete, read-only role/identity walker and bounded crop.
    tree, text, crop = _Witness.tree, _Witness.text, _Witness.crop

    def __init__(self, pid, artifacts, result):
        self.artifacts, self.result = artifacts, result
        self.main = SimpleNamespace(pid=int(pid))
        self.primary = _process(int(pid))
        _private_environment(artifacts)
        self.access = self.accessibility = _Accessibility()
        self.proof = SimpleNamespace(app=self.main, until=lambda predicate, label: self.wait(label, predicate),
                                     window=self.native_window)
        self.scope = MAIN
        self.screen = tuple(map(int, _run("xdotool", "getdisplaygeometry").split()))
        self.source = Path(os.environ["ARCHIVE_CLIPBOARD_READER"]).resolve(strict=True)
        _require(Path(os.environ["ARCHIVE_CLIPBOARD_READER"]).is_absolute(),
                 "Clipboard reader must be an absolute installed helper path")

    def wait(self, label, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            _require(_process(self.main.pid) == self.primary, "Installed QApplication exited or was replaced")
            value = predicate()
            if value:
                return value
            _require(time.monotonic() < deadline, "Bounded UI wait failed: " + label)
            time.sleep(.06)

    def native_window(self, title):
        windows = []
        for xid in _search("--all", "--onlyvisible", "--pid", self.main.pid, "--name", re.escape(title)):
            if same_caption(_run("xdotool", "getwindowname", xid), title):
                window = _window(xid)
                if window["pid"] == self.main.pid and window["map_state"] == "IsViewable":
                    windows.append(window)
        _require(len(windows) <= 1, "Ambiguous owned native window: " + title)
        return windows[0] if windows else None

    def nodes(self, pid=None):
        return [node for node in self.tree(self.scope) if node.visible]

    def find(self, name, *, role=None, action=False, pid=None):
        def match():
            found = [node for node in self.nodes() if node.name == name
                     and (role is None or node.role == role)
                     and (not action or node.enabled and "Action" in node.interfaces)]
            _require(len(found) <= 1, "Ambiguous visible control: " + name)
            return found[0] if found else None
        return self.wait(name, match)

    def key(self, sequence):
        self.result["input"].append({"key": sequence})
        _Desktop.key(self, sequence)
        time.sleep(.05)

    def click_node(self, node, viewport=None, *, recovery=False):
        rect = intersection(node.rect, viewport) if viewport else node.rect
        _require(rect is not None and node.enabled, "No enabled, visible physical click target: " + node.name)
        window = self.native_window(self.scope)
        _require(window and _inside(rect, window["rect"]) and _inside(rect, (0, 0, *self.screen)),
                 "Physical click would leave the owned window")
        x, y, w, h = rect
        # Near the left edge of a list is its delegate/background, not its scrollbar.
        point = (x + min(5, w // 2), y + h // 2)
        self.result["input"].append({"click": node.name, "point": point, "recovery": recovery})
        _run("xdotool", "mousemove", *point, "click", 1)
        time.sleep(.08)

    def drag(self, point, delta, *, button=1, modifier=None):
        end = tuple(a + b for a, b in zip(point, delta))
        _require(all(0 <= value < bound for p in (point, end) for value, bound in zip(p, self.screen)),
                 "Physical drag would leave the private display")
        self.result["input"].append({"drag": {"from": point, "to": end, "button": button,
                                               "modifier": modifier}})
        if modifier:
            _run("xdotool", "keydown", modifier)
        try:
            _run("xdotool", "mousemove", *point, "mousedown", button)
            try:
                for step in range(1, 9):
                    _run("xdotool", "mousemove", *(round(a + b * step / 8) for a, b in zip(point, delta)))
                    time.sleep(.025)
            finally:
                _run("xdotool", "mouseup", button)
        finally:
            if modifier:
                _run("xdotool", "keyup", modifier)
        time.sleep(.12)

    def focus(self, nodes=None):
        return [node.record() for node in (nodes if nodes is not None else self.tree(self.scope))
                if node.states & FOCUSED]

    def tab_to(self, predicate, label, *, reverse=False, limit=8):
        trace = {"target": label, "key": "shift+Tab" if reverse else "Tab", "limit": limit, "steps": []}
        self.result["metrics"].setdefault("keyboardTransitions", []).append(trace)
        for step in range(limit + 1):
            nodes = self.tree(self.scope)
            trace["steps"].append({"presses": step, "focus": self.focus(nodes)})
            matches = [node for node in nodes if node.states & FOCUSED and predicate(node)]
            if matches:
                trace["reached"] = matches[0].record()
                return matches[0]
            if step < limit:
                self.key(trace["key"])
        raise AssertionError("Bounded keyboard transition failed: " + label)

    def focus_list(self, name):
        nodes = self.tree(self.scope)
        if not any(node.name == name and node.states & FOCUSED for node in nodes):
            viewport = next(node.rect for node in nodes if node.name == name and node.role == "list")
            selected = [node for node in nodes if node.states & SELECTED
                        and node.name.startswith(("聊天：", "代码：")) and intersection(node.rect, viewport)]
            if name == CONVERSATIONS and len(selected) == 1:
                # Clicking the selected conversation is idempotent; a list midpoint is not.
                before = self.selection(nodes)
                self.click_node(selected[0], viewport, recovery=True)
                after = self.selection()
                identity = lambda value: (value["archives"], [(row["name"], row["description"])
                                                              for row in value["conversations"]])
                _require(identity(after) == identity(before), "Focus recovery changed the selected original row")
            else:
                # Reopening even the selected archive resets its conversation. Use only keys.
                self.tab_to(lambda node: node.name == name and node.role == "list", name, reverse=True)
        return self.wait("physical list focus: " + name, lambda: next(
            (node for node in self.tree(self.scope) if node.name == name and node.states & FOCUSED), None))

    def panes(self, nodes=None):
        nodes = nodes if nodes is not None else self.tree(ARCHIVE)
        result = {}
        for key, name in (("archives", ARCHIVES), ("conversations", CONVERSATIONS), ("transcript", TRANSCRIPT)):
            found = [node for node in nodes if node.name == name and node.role == "list"]
            _require(len(found) == 1, "Missing unique native pane: " + key)
            result[key] = list(found[0].rect)
        return result

    def selection(self, nodes=None):
        nodes = nodes if nodes is not None else self.tree(ARCHIVE)
        archives = [node for node in nodes if node.states & SELECTED and node.name.startswith("打开归档：")]
        rows = [node for node in nodes if node.states & SELECTED and node.name.startswith(("聊天：", "代码："))]
        return {"archives": [node.name.removeprefix("打开归档：") for node in archives],
                "conversations": [{**node.record(), "description": str(self.access._call(
                    node.bus, node.path, PROPERTIES, "Get", ACCESSIBLE, "Description"))} for node in rows],
                "headings": [node.name for node in nodes if node.name.startswith("正在查看：")]}

    def selected(self, archive_id, index, expected):
        value = self.selection()
        label, row = expected
        _require(value["archives"] == [archive_id], "Active archive digest differs: " + repr(value["archives"]))
        _require(len(value["conversations"]) == 1, "No unique actually selected conversation")
        actual = value["conversations"][0]
        _require(actual["name"] == label and actual["description"] ==
                 f"原始会话序号：{index + 1}；旧 ID：{row.get('id', '')}",
                 "Selected original row identity/ordinal/workspace differs: " + repr(actual))
        _require(value["headings"] == ["正在查看：" + label], "Transcript heading differs from selected row")
        return value

    def glyph(self, node, offset=0):
        if "Text" not in node.interfaces:
            return {"unavailable": "no native Text interface"}
        try:
            rect = tuple(map(int, self.access._call(node.bus, node.path, TEXT, "GetCharacterExtents",
                             self.access.dbus.Int32(offset), self.access.dbus.UInt32(0))))
            return {"rect": rect} if rect[2] > 0 and rect[3] > 0 else {"unavailable": "native glyph has empty extents"}
        except self.access.dbus.DBusException as error:
            if error.get_dbus_name() not in ("org.freedesktop.DBus.Error.UnknownMethod",
                    "org.freedesktop.DBus.Error.NotSupported", "org.freedesktop.DBus.Error.UnknownInterface"):
                raise
            return {"unavailable": error.get_dbus_name()}

    def receipt(self, stage):
        nodes = self.tree(self.scope)
        row = {"stage": stage, "focus": self.focus(nodes), "inputCount": len(self.result["input"]),
               "activeXid": _run("xdotool", "getactivewindow")}
        window = self.native_window(ARCHIVE)
        if window:
            row.update(window=window, panes=self.panes(nodes), selection=self.selection(nodes))
            rect = intersection(window["rect"], (0, 0, *self.screen))
            _require(rect is not None, "Archive has no visible native viewport")
            row["screenshot"] = self.crop(ARCHIVE, rect, stage + ".png")
            self.result["screenshots"].append(row["screenshot"])
        path = self.artifacts / (stage + ".json")
        path.write_text(json.dumps(row, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.result["receipts"].append(path.name)
        return row

    @contextmanager
    def check(self, name):
        row = {"check": name, "status": "failed"}
        self.result["checks"].append(row)
        try:
            yield row
            row["status"] = "passed"
        except Exception as error:
            row["failure"] = {"type": type(error).__name__, "message": str(error)}
        finally:
            try:
                row["receipt"] = self.receipt(name)
            except Exception as error:
                row["observationFailure"] = {"type": type(error).__name__, "message": str(error)}
                row["status"] = "failed"
            self.flush()

    def flush(self):
        self.result["ok"] = self.result["complete"] and bool(self.result["checks"]) and all(
            row["status"] == "passed" for row in self.result["checks"])
        (self.artifacts / "scene.json").write_text(json.dumps(self.result, ensure_ascii=False, indent=2) + "\n",
                                                  encoding="utf-8")

    def text_snapshot(self, messages, *, validate=True):
        observed = {}
        for node in self.tree(ARCHIVE):
            match = re.fullmatch(r"历史正文：(\d+)：(.+)", node.name)
            details = re.fullmatch(r"历史详情：(\d+)", node.name)
            if not (match or details) or "Text" not in node.interfaces:
                continue
            actual = self.text(node)
            observed[node.name] = digest(actual)
            if not validate:
                continue
            index = int((match or details)[1]) - 1
            _require(0 <= index < len(messages), "Viewer added a nonhistorical message")
            expected = messages[index]
            if match:
                _require(match[2] == expected["role"], "Historical message role differs")
                _require(actual in (expected["content"], expected["content"].replace("\n", "\u2029")),
                         "Native original body differs at ordinal " + str(index + 1))
            else:
                extra = {key: value for key, value in expected.items() if key not in ("role", "content")}
                _require(json.loads(actual.replace("\u2029", "\n")) == extra if extra else actual == "",
                         "Historical metadata differs from the original fields")
        _require(not validate or observed, "No native original text was available")
        return observed

    def copy(self, node, expected, stage):
        viewport = self.panes()["transcript"]
        self.click_node(node, viewport)
        self.wait("body owns actual keyboard focus", lambda: any(
            current.name == node.name and current.states & FOCUSED for current in self.tree(ARCHIVE)))
        sp.run([str(self.source), "--clear-clipboard"], check=True, capture_output=True, timeout=4)
        _require(sp.check_output([str(self.source), "--read-clipboard"], timeout=4) == b"",
                 "Independent clipboard was not empty before Ctrl+C")
        self.key("ctrl+a")
        self.key("ctrl+c")
        raw = sp.check_output([str(self.source), "--read-clipboard"], timeout=4)
        path = self.artifacts / (stage + "-clipboard.txt")
        path.write_bytes(raw)
        row = {"control": node.record(), "file": path.name, "bytes": len(raw), "sha256": digest(raw),
               "expectedSha256": digest(expected), "exact": raw == expected.encode("utf-8")}
        self.result["metrics"].setdefault("clipboard", []).append(row)
        _require(row["exact"], "Physical Ctrl+C changed original UTF-8 bytes: " + node.name)
        return row

    def position(self):
        nodes = self.tree(ARCHIVE)
        viewport = self.panes(nodes)["transcript"]
        return [(node.name, list(node.rect)) for node in nodes
                if node.name.startswith(("历史消息：", "历史正文：", "历史详情："))
                and intersection(node.rect, viewport)]


def exercise(pid, archive_id, fixture, artifacts):
    artifacts = Path(artifacts)
    artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = {"ok": False, "complete": False, "case": os.environ.get("ARCHIVE_CASE", "unspecified"), "pid": int(pid),
              "archiveId": archive_id, "checks": [], "metrics": {}, "input": [], "receipts": [], "screenshots": []}
    ui = None
    try:
        _require(re.fullmatch(r"[0-9a-f]{64}", archive_id) is not None, "Expected a formal archive digest")
        rows = conversations(fixture)
        target_index, target = len(rows) - 1, rows[-1]
        messages = target[1]["messages"]
        for message in messages:
            _require(isinstance(message["role"], str) and isinstance(message["content"], str),
                     "Fixture messages must retain original role/content strings")
        last_marker = messages[-1]["content"].rstrip().splitlines()[-1]
        ui = Scene(pid, artifacts, result)
        result["metrics"].update(display=list(ui.screen), requestedFontDpi=os.environ.get("QT_FONT_DPI"),
                                  requestedOwner=[int(os.environ["ARCHIVE_WINDOW_WIDTH"]),
                                                  int(os.environ["ARCHIVE_WINDOW_HEIGHT"])],
                                  targetOrdinal=target_index + 1, targetId=target[1].get("id", ""),
                                  messageCount=len(messages), finalMarker=last_marker)

        with ui.check("owner-size-and-keyboard-opener") as check:
            owner = ui.wait("installed desktop window", lambda: ui.native_window(MAIN))
            wanted = result["metrics"]["requestedOwner"]
            delta = tuple(size - actual for size, actual in zip(wanted, owner["rect"][2:]))
            if any(delta):
                x, y, w, h = owner["rect"]
                # Openbox Alt+button-3 is a physical resize, not an X/QML setter.
                point = tuple(min(origin + extent - 8, bound - max(8, change + 8))
                              for origin, extent, bound, change in zip((x, y), (w, h), ui.screen, delta))
                _require(point[0] > x + w // 2 and point[1] > y + h // 2,
                         "No visible lower-right quadrant for the owned-window resize")
                ui.drag(point, delta, button=3, modifier="Alt_L")
            owner = ui.native_window(MAIN)
            result["metrics"]["owner"] = owner
            _require(all(abs(a - b) <= 2 for a, b in zip(owner["rect"][2:], wanted)),
                     "Native owner size does not match the compact/large case")
            _require(_inside(owner["rect"], (0, 0, *ui.screen)), "Owned desktop is outside the private display")
            opener = ui.tab_to(lambda node: node.name == MENU and node.role == "push button", MENU, limit=24)
            check["opener"] = opener.record()
            result["metrics"]["opener"] = opener.record()

        with ui.check("open-archive-from-desktop-menu") as check:
            if "opener" not in result["metrics"]:
                # Preserve the opener failure but still exercise the actual dialog.
                ui.click_node(ui.find(MENU, role="push button"), recovery=True)
                ui.key("Escape")
                result["metrics"]["opener"] = ui.find(MENU, role="push button").record()
            ui.key("Down")
            entries = ui.wait("native desktop menu", lambda: [node for node in ui.tree()
                              if node.visible and node.enabled and node.role == "menu item"])
            check["menuEntries"] = [node.record() for node in entries]
            for _ in range(len(entries) + 1):
                if any(node.visible and node.name == ARCHIVE and node.role == "menu item"
                       and node.states & (FOCUSED | SELECTED) for node in ui.tree()):
                    ui.key("Return")
                    break
                ui.key("Down")
            ui.wait("native archive window", lambda: ui.native_window(ARCHIVE))
            ui.scope = ARCHIVE
            ui.find(ARCHIVES, role="list")

        if ui.native_window(ARCHIVE) is None:
            with ui.check("physical-menu-route-recovery"):
                ui.scope = MAIN
                ui.key("Escape")
                result["input"].append({"recovery": True, "physicalDesktopRoute": [MENU, ARCHIVE]})
                ui.open_desktop_route(MENU, ARCHIVE)
                ui.wait("native archive after physical route recovery", lambda: ui.native_window(ARCHIVE))
                ui.scope = ARCHIVE
        if ui.native_window(ARCHIVE) is None:
            return result
        ui.scope = ARCHIVE
        with ui.check("archive-list-keyboard-focus"):
            ui.tab_to(lambda node: node.name == ARCHIVES and node.role == "list", ARCHIVES)

        with ui.check("different-archive-then-target") as check:
            ui.focus_list(ARCHIVES)
            header = next(node for node in ui.tree(ARCHIVE) if re.fullmatch(r"本机归档（\d+）", node.name))
            count = int(re.search(r"\d+", header.name)[0])
            _require(count >= 2, "Fixture must seed distinct real archives")
            def activate_archive():
                ui.key("Return")
                return ui.wait("actual selected archive", lambda: ui.selection()["archives"])[0]
            ui.key("Home")
            first_id = activate_archive()
            if first_id == archive_id:
                ui.key("Down")
                first_id = activate_archive()
            _require(first_id != archive_id, "Did not demonstrate a different actual archive selection")
            check["differentArchive"] = ui.selection()
            check["differentReceipt"] = ui.receipt("different-archive-selected")
            ui.key("Home")
            for index in range(count):
                selected_id = activate_archive()
                if selected_id == archive_id:
                    check["targetListIndex"] = index
                    break
                ui.key("Down")
            _require(ui.selection()["archives"] == [archive_id], "Target digest not reached by physical list navigation")

        with ui.check("archives-to-conversations-tab"):
            ui.focus_list(ARCHIVES)
            ui.tab_to(lambda node: node.name == CONVERSATIONS and node.role == "list", CONVERSATIONS)

        with ui.check("nonfirst-original-code-selection") as check:
            ui.focus_list(CONVERSATIONS)
            ui.key("Home")
            ui.key("Return")
            check["before"] = ui.selected(archive_id, 0, rows[0])
            check["beforeReceipt"] = ui.receipt("first-conversation-selected")
            ui.key("End")
            ui.key("Return")
            check["after"] = ui.selected(archive_id, target_index, target)
            check["originalText"] = ui.text_snapshot(messages)

        with ui.check("actual-compact-geometry") as check:
            nodes = ui.tree(ARCHIVE)
            window = ui.native_window(ARCHIVE)
            panes = ui.panes(nodes)
            result["metrics"].update(dialog=window, panes=panes)
            samples = [node for node in nodes if node.name == "关闭归档"
                       or re.fullmatch(r"本机归档（\d+）", node.name)
                       or node.name == "1 · " + messages[0]["role"]]
            result["metrics"]["textGeometry"] = [{**node.record(), "glyph": ui.glyph(node)} for node in samples]
            check["textGeometry"] = result["metrics"]["textGeometry"]
            _require(_inside(window["rect"], (0, 0, *ui.screen)), "Archive window is clipped by the private display")
            _require(all(_inside(rect, window["rect"]) and rect[2] > 0 and rect[3] > 0 for rect in panes.values()),
                     "An archive pane is empty or outside the actual native viewport")
            _require(samples, "No actual native text size sample was exposed")

        # Each gesture is an independent check, including the inverse direction.
        for axis, direction in (("horizontal", 1), ("horizontal", -1), ("vertical", 1), ("vertical", -1)):
            with ui.check("split-" + axis + ("-positive" if direction > 0 else "-negative")) as check:
                nodes = ui.tree(ARCHIVE)
                before = ui.panes(nodes)
                check["before"] = before
                check["selectionBefore"] = ui.selection(nodes)
                check["textBefore"] = ui.text_snapshot(messages, validate=False)
                by_path = {node.path: node for node in nodes}
                def frame(name):
                    node = next(node for node in nodes if node.name == name and node.role == "list")
                    parent = by_path.get(node.parent)
                    # Prefer the native surrounding frame; fall back to the observed viewport edge.
                    return parent.rect if parent and _inside(node.rect, parent.rect) and not any(
                        _inside(rect, parent.rect) for key, rect in before.items()
                        if key != {ARCHIVES: "archives", CONVERSATIONS: "conversations", TRANSCRIPT: "transcript"}[name]) else node.rect
                a, c, t = frame(ARCHIVES), frame(CONVERSATIONS), frame(TRANSCRIPT)
                if axis == "horizontal":
                    left, right = max(a[0] + a[2], c[0] + c[2]), t[0]
                    _require(right > left, "No positive measured gap between navigation and transcript panels")
                    point = ((left + right) // 2, max(c[1], t[1]) + min(c[3], t[3]) // 2)
                    delta = (direction * max(28, min(56, min(a[2], t[2]) // 5)), 0)
                else:
                    heading = next(node for node in nodes if re.fullmatch(r"历史会话（\d+）", node.name))
                    top, bottom = a[1] + a[3], min(c[1], heading.rect[1])
                    _require(bottom > top, "No positive measured gap between archive and conversation panels")
                    point = (a[0] + a[2] // 2, (top + bottom) // 2)
                    delta = (0, direction * max(24, min(44, min(a[3], c[3]) // 4)))
                check.update(pointerStart=point, requestedDelta=delta)
                ui.drag(point, delta)
                after = ui.panes()
                check["after"] = after
                check["rectDeltas"] = {key: [b - a for a, b in zip(before[key], after[key])] for key in before}
                check["selectionAfter"] = ui.selection()
                check["textAfter"] = ui.text_snapshot(messages, validate=False)
                result["metrics"].setdefault("handleDrags", []).append({"check": check["check"],
                    "axis": axis, "direction": direction, "pointerStart": point, "requestedDelta": delta,
                    "before": before, "after": after, "rectDeltas": check["rectDeltas"]})
                ui.selected(archive_id, target_index, target)
                _require(all(_inside(rect, ui.native_window(ARCHIVE)["rect"]) for rect in after.values()),
                         "Splitter moved a pane outside the viewport")
                change = check["rectDeltas"]
                if axis == "horizontal":
                    moved = change["archives"][2]
                    _require(direction * moved >= 8 and abs(change["conversations"][2] - moved) <= 3
                             and abs(change["transcript"][0] - moved) <= 3 and abs(change["transcript"][2] + moved) <= 3,
                             "Horizontal drag did not measurably redistribute both native pane widths: " + repr(change))
                else:
                    moved = change["archives"][3]
                    _require(direction * moved >= 8 and abs(change["conversations"][1] - moved) <= 3
                             and abs(change["conversations"][3] + moved) <= 3 and max(map(abs, change["transcript"])) <= 3,
                             "Vertical drag did not measurably redistribute both native list heights: " + repr(change))
                common = check["textBefore"].keys() & check["textAfter"].keys()
                _require(common and all(check["textBefore"][name] == check["textAfter"][name] for name in common),
                         "Splitter changed original visible text")
                ui.text_snapshot(messages)

        with ui.check("conversation-to-transcript-tab"):
            ui.focus_list(CONVERSATIONS)
            ui.selected(archive_id, target_index, target)
            ui.tab_to(lambda node: node.name == TRANSCRIPT and node.role == "list", TRANSCRIPT)

        with ui.check("paged-details-tab-and-return") as check:
            ui.focus_list(CONVERSATIONS)
            check["origin"] = ui.selected(archive_id, target_index, target)
            ui.tab_to(lambda node: node.name == TRANSCRIPT and node.role == "list", TRANSCRIPT)
            first_input = len(result["input"])
            ui.key("Home")
            ui.key("Next")
            nodes = ui.tree(ARCHIVE)
            viewport = ui.panes(nodes)["transcript"]
            body_name = "历史正文：1：" + messages[0]["role"]
            text_nodes = [n for n in nodes if n.name.startswith(("历史正文：", "历史详情："))]
            _require(not any(n.states & FOCUSED for n in text_nodes)
                     and any(n.name == TRANSCRIPT and n.states & FOCUSED for n in nodes),
                     "PageDown must leave focus on the transcript, not a text field")
            _require(not any(n.name == body_name and intersection(n.rect, viewport) for n in text_nodes),
                     "Fixture did not scroll the first body out of the viewport")
            detail, = (n for n in text_nodes if n.name == "历史详情：1" and n.enabled
                       and intersection(n.rect, viewport))
            check.update(viewport=viewport, visibleDetails=detail.record(),
                         clippedDetails=intersection(detail.rect, viewport))
            ui.key("Tab")  # One press on this page: no Home, clicking, or focus recovery.
            nodes = ui.tree(ARCHIVE)
            focused = [n for n in nodes if n.states & FOCUSED
                       and n.name.startswith(("历史正文：", "历史详情："))]
            check["focusAfterTab"] = [n.record() for n in focused]
            _require(len(focused) == 1 and (focused[0].bus, focused[0].path) == (detail.bus, detail.path)
                     and focused[0].enabled and not focused[0].states & EDITABLE
                     and focused[0].rect == detail.rect and ui.panes(nodes)["transcript"] == viewport,
                     "Tab did not enter the visible read-only details on the unchanged page")
            check["focusedReceipt"] = ui.receipt("paged-details-focused")
            ui.key("shift+Tab")
            ui.wait("one backtab returns to the conversation list", lambda: any(
                n.name == CONVERSATIONS and n.states & FOCUSED for n in ui.tree(ARCHIVE)))
            ui.key("Return")  # A wrong current row would change the conversation and heading.
            check["returned"] = ui.selected(archive_id, target_index, target)
            check["physicalKeys"] = result["input"][first_input:]

        with ui.check("transcript-pagedown-end-home") as check:
            ui.focus_list(CONVERSATIONS)
            ui.tab_to(lambda node: node.name == TRANSCRIPT and node.role == "list", TRANSCRIPT)
            check["selectionBeforePaging"] = ui.selected(archive_id, target_index, target)
            ui.key("Home")
            start = ui.position()
            ui.key("Next")
            page = ui.position()
            ui.key("End")
            end = ui.position()
            check["endReceipt"] = ui.receipt("transcript-end")
            ui.key("Home")
            home = ui.position()
            check.update(start=start, pageDown=page, end=end, home=home,
                         selection=ui.selected(archive_id, target_index, target))
            _require(page != start, "PageDown on the transcript did not move visible message rectangles")
            _require(any(name == f"历史消息：{len(messages)}：{messages[-1]['role']}" for name, _ in end),
                     "End on the transcript did not expose the last original message")
            _require(home == start, "Home on the transcript did not restore its initial message rectangles")

        with ui.check("transcript-to-body-tab") as check:
            ui.tab_to(lambda node: node.name == TRANSCRIPT and node.role == "list", TRANSCRIPT)
            check["selectionBeforeBody"] = ui.selected(archive_id, target_index, target)
            ui.key("Home")
            body = ui.tab_to(lambda node: node.name.startswith("历史正文：")
                             and intersection(node.rect, ui.panes()["transcript"]), "visible historical body")
            check["body"] = body.record()
            _require(not body.states & EDITABLE, "Historical body advertises editable state")

        def body_at_start():
            # Recovery is physical and is not counted as a successful Tab transition.
            ui.focus_list(CONVERSATIONS)
            ui.key("Home")
            ui.key("Return")
            ui.key("End")
            ui.key("Return")
            ui.selected(archive_id, target_index, target)
            node = ui.find("历史正文：1：" + messages[0]["role"])
            ui.click_node(node, ui.panes()["transcript"], recovery=True)
            ui.key("Home")
            return node

        with ui.check("body-pagedown-scroll") as check:
            body_at_start()
            before = ui.position()
            ui.key("Next")
            after = ui.position()
            check.update(before=before, after=after, selection=ui.selected(archive_id, target_index, target))
            _require(after != before, "PageDown on a read-only body did not move the actual transcript")

        seen, metadata_seen = set(), set()
        with ui.check("original-bodies-and-metadata-copy") as check:
            body_at_start()
            previous, stationary = None, 0
            for page in range(64):
                nodes = ui.tree(ARCHIVE)
                viewport = ui.panes(nodes)["transcript"]
                ui.text_snapshot(messages)
                visible = [node for node in nodes if intersection(node.rect, viewport)]
                for node in sorted(visible, key=lambda value: value.rect[1]):
                    match = re.fullmatch(r"历史正文：(\d+)：(.+)", node.name)
                    extra = re.fullmatch(r"历史详情：(\d+)", node.name)
                    if match and int(match[1]) not in seen:
                        ordinal = int(match[1])
                        ui.copy(node, messages[ordinal - 1]["content"], "body-" + str(ordinal))
                        seen.add(ordinal)
                    elif extra and int(extra[1]) not in metadata_seen:
                        ordinal = int(extra[1])
                        original = {key: value for key, value in messages[ordinal - 1].items() if key not in ("role", "content")}
                        actual = ui.text(node).replace("\u2029", "\n")
                        if not original:
                            _require(not actual, "Message without metadata exposed nonempty details")
                            continue
                        _require(json.loads(actual) == original, "Metadata text changed original fields")
                        check.setdefault("metadata", []).append({"ordinal": ordinal, "value": json.loads(actual),
                                                                 "control": node.record()})
                        _require(not node.states & EDITABLE, "Historical metadata advertises editable state")
                        metadata_seen.add(ordinal)
                signature = ui.position()
                stationary = stationary + 1 if signature == previous else 0
                check.update(pages=page + 1, copiedOrdinals=sorted(seen), metadataOrdinals=sorted(metadata_seen))
                if stationary >= 2:
                    break
                previous = signature
                ui.key("Next")
            expected_metadata = {index for index, message in enumerate(messages, 1) if set(message) - {"role", "content"}}
            _require(expected_metadata, "Fixture must exercise original historical metadata")
            _require(seen == set(range(1, len(messages) + 1)), "Did not copy every original message within 64 physical pages")
            _require(metadata_seen == expected_metadata, "Did not expose every original metadata object")
            ui.selected(archive_id, target_index, target)

        with ui.check("body-end-last-message-marker") as check:
            body_at_start()
            ui.key("End")
            nodes = ui.tree(ARCHIVE)
            viewport = ui.panes(nodes)["transcript"]
            name = f"历史正文：{len(messages)}：{messages[-1]['role']}"
            last = next(node for node in nodes if node.name == name)
            check.update(lastBody=last.record(), viewport=viewport, position=ui.position())
            _require(intersection(last.rect, viewport) is not None, "End did not expose the last original body")
            offset = len(messages[-1]["content"].rstrip().encode("utf-16-le")) // 2 - 1
            check["lastGlyph"] = ui.glyph(last, offset)
            check["copy"] = ui.copy(last, messages[-1]["content"], "last-marker")
            if "rect" in check["lastGlyph"]:
                _require(_inside(check["lastGlyph"]["rect"], viewport), "Last marker glyph is clipped after End")
            else:
                _require(viewport[1] < last.rect[1] + last.rect[3] <= viewport[1] + viewport[3] + 2,
                         "Native final body edge is not visible after End")
                check["visibilityBasis"] = "native body tail, exact clipboard and owned-window screenshot; glyph extents unavailable"
            ui.selected(archive_id, target_index, target)

        with ui.check("body-home-first-message") as check:
            ui.key("Home")
            nodes = ui.tree(ARCHIVE)
            viewport = ui.panes(nodes)["transcript"]
            first = next(node for node in nodes if node.name == "历史消息：1：" + messages[0]["role"])
            check.update(firstMessage=first.record(), viewport=viewport, position=ui.position())
            _require(abs(first.rect[1] - viewport[1]) <= 3, "Home did not restore the first original message at the viewport start")
            ui.selected(archive_id, target_index, target)

        with ui.check("readonly-body-and-inert-history") as check:
            body = body_at_start()
            ui.key("ctrl+a")
            ui.key("BackSpace")
            _run("xdotool", "type", "--clearmodifiers", "--delay", 1, "--", "ARCHIVE_READ_ONLY_PROBE_%_literal")
            result["input"].append({"type": "ARCHIVE_READ_ONLY_PROBE_%_literal", "purpose": "read-only body rejection"})
            nodes = ui.tree(ARCHIVE)
            current = next(node for node in nodes if node.name == body.name)
            check["bodyAfterTyping"] = current.record()
            check["copyAfterTyping"] = ui.copy(current, messages[0]["content"], "readonly")
            check["originalText"] = ui.text_snapshot(messages)
            viewport = ui.panes(nodes)["transcript"]
            check["actionControls"] = [node.record() for node in nodes if node.enabled and intersection(node.rect, viewport)
                                       and node.role in ("push button", "toggle button", "check box", "radio button", "link", "menu item")]
            _require(not current.states & EDITABLE and not check["actionControls"],
                     "Read-only historical body/metadata exposes mutable or executable controls")
            ui.selected(archive_id, target_index, target)

        with ui.check("body-backtab-to-originating-row") as check:
            ui.tab_to(lambda node: node.name == TRANSCRIPT and node.role == "list", TRANSCRIPT, reverse=True)
            ui.tab_to(lambda node: node.name == CONVERSATIONS and node.role == "list", CONVERSATIONS, reverse=True)
            # Return proves the restored current row, not merely the old selected highlight.
            ui.key("Return")
            check["reactivatedOriginalRow"] = ui.selected(archive_id, target_index, target)
            check["originalText"] = ui.text_snapshot(messages)

        with ui.check("close-restores-same-desktop-opener") as check:
            ui.key("Escape")
            ui.wait("real archive window closes", lambda: ui.native_window(ARCHIVE) is None)
            ui.scope = MAIN
            opener = result["metrics"]["opener"]
            restored = ui.wait("same desktop opener focus", lambda: next((node for node in ui.tree(MAIN)
                if node.path == opener["path"] and node.bus == opener["bus"] and node.name == MENU
                and node.role == "push button" and node.states & FOCUSED), None))
            check["restored"] = restored.record()
            active = _run("xdotool", "getactivewindow")
            _require(int(active) == int(ui.native_window(MAIN)["xid"], 16), "Owner is not the actual active X11 window")
    except Exception as error:
        result["checks"].append({"check": "scene-prerequisite", "status": "failed",
                                  "failure": {"type": type(error).__name__, "message": str(error)}})
    finally:
        result["complete"] = True
        if ui is not None:
            ui.flush()
            ui.accessibility.close()
        else:
            (artifacts / "scene.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
