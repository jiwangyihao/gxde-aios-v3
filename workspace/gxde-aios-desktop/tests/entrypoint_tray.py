"""Real XEmbed Todo-tray input on the installed-entrypoint driver's private X11.

The caller owns Xvfb/Openbox, the two private buses, stalonetray and the installed
application. No application API or AT-SPI Action/EditableText method is invoked.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import time

from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _require, _run


_TITLES = {"chat": "小埃同学", "portal": "传送门 · GXDE AIOS",
           "todo": "待办 · GXDE AIOS"}
_MENUS = {"global": ("打开工作区", "传送门", "待办", "退出 GXDE AIOS"),
          "todo": ("显示待办", "新建待办…", "隐藏待办", "退出待办")}
_MENU_TYPES = {"_NET_WM_WINDOW_TYPE_POPUP_MENU", "_NET_WM_WINDOW_TYPE_DROPDOWN_MENU",
               "_NET_WM_WINDOW_TYPE_MENU"}


def _digest(text):
    return {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "characters": len(text)}


def _process(pid):
    proc = Path("/proc") / str(pid)
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    _require(fields[0] not in ("Z", "X"), "An observed private process exited")
    return {"pid": pid, "start_ticks": fields[19], "exe": str((proc / "exe").resolve(strict=True))}


def _search(*args):
    result = subprocess.run(["xdotool", "search", *map(str, args)], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8)
    _require(result.returncode in (0, 1) and not result.stderr,
             "Cannot enumerate windows on the attested private X server")
    return sorted({hex(int(value)) for value in result.stdout.split()}, key=lambda value: int(value, 16))


def _tree(xid=None):
    text = _run("xwininfo", *( ("-id", xid) if xid else ("-root",) ), "-tree")
    return {hex(int(value, 16)) for value in re.findall(r"^\s+(0x[0-9a-fA-F]+)\b", text, re.M)}


def _properties(xid):
    text = _run("xprop", "-id", xid, "_NET_WM_PID", "_NET_WM_WINDOW_TYPE", "_XEMBED_INFO", "WM_CLASS", "WM_TRANSIENT_FOR")
    pid = re.search(r"^_NET_WM_PID\([^\n]*\) = (\d+)$", text, re.M)
    types = re.search(r"^_NET_WM_WINDOW_TYPE\([^\n]*\) = (.+)$", text, re.M)
    embed = re.search(r"^_XEMBED_INFO\([^\n]*\) = (.+)$", text, re.M)
    wm_class = re.search(r"^WM_CLASS\([^\n]*\) = (.+)$", text, re.M)
    parent = re.search(r"WM_TRANSIENT_FOR\(WINDOW\): window id # (0x[0-9a-fA-F]+)", text)
    return {"pid": int(pid[1]) if pid else None,
            "types": types[1].split(", ") if types else [],
            "xembed_info": [int(part.strip(), 0) for part in embed[1].split(",")] if embed else None,
            "wm_class": wm_class[1] if wm_class else "",
            "transient_for": hex(int(parent[1], 16)) if parent else None}


def _window(xid, properties=None):
    text = _run("xwininfo", "-id", xid)
    def number(label):
        match = re.search(r"^\s*" + re.escape(label) + r":\s*(-?\d+)\s*$", text, re.M)
        _require(match is not None, "Incomplete native window geometry")
        return int(match[1])
    state = re.search(r"Map State:\s*(\w+)", text)
    _require(state is not None, "Missing native window map state")
    return {"xid": xid, **(properties if properties is not None else _properties(xid)),
            "map_state": state[1],
            "rect": [number("Absolute upper-left X"), number("Absolute upper-left Y"),
                     number("Width"), number("Height")]}


def embedded_icons(manager_xid):
    icons = []
    for xid in sorted(_tree(manager_xid), key=lambda value: int(value, 16)):
        properties = _properties(xid)
        if properties["xembed_info"] is not None:
            icons.append(_window(xid, properties))
    return icons


def _inside(inner, outer):
    x, y, width, height = inner
    ox, oy, ow, oh = outer
    return ox <= x and oy <= y and x + width <= ox + ow and y + height <= oy + oh


class _TrayExercise:
    def __init__(self, pid, evidence_dir, tray_exe):
        self.pid, self.directory = int(pid), Path(evidence_dir).resolve(strict=True)
        xvfb_pid = _private_environment(self.directory)  # Before any X or bus connection.
        _require(self.pid > 1 and Path(tray_exe).is_absolute(), "Supply the primary PID and absolute real tray path")
        self.primary = _process(self.pid)
        self.tray_exe = Path(tray_exe).resolve(strict=True)
        trays = _search("--all", "--onlyvisible", "--class", "^stalonetray$")
        _require(len(trays) == 1, "Expected one real, mapped stalonetray on the private display")
        self.tray = _window(trays[0])
        tray_pid = os.environ.get("GXDE_ENTRYPOINT_TRAY_PID", "")
        _require(not tray_pid or tray_pid.isdecimal(), "Invalid private tray PID attestation")
        tray_pid = int(tray_pid) if tray_pid else self.tray["pid"]
        _require(tray_pid is not None and tray_pid > 1, "Export GXDE_ENTRYPOINT_TRAY_PID when the tray omits _NET_WM_PID")
        _require(self.tray["pid"] in (None, tray_pid), "The real tray window disagrees with the launcher PID")
        self.tray_process = _process(tray_pid)
        _require(Path(self.tray_process["exe"]) == self.tray_exe, "The dock is not owned by the supplied stalonetray executable")
        for owner in (self.pid, tray_pid, xvfb_pid):
            for namespace in ("net", "pid"):
                _require((Path("/proc") / str(owner) / "ns" / namespace).readlink()
                         == (Path("/proc/self/ns") / namespace).readlink(),
                         "A UI process is outside the driver's private namespaces")
        version = subprocess.run([str(self.tray_exe), "--help"], text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5,
                                 env=dict(os.environ, DISPLAY=""))
        match = re.search(r"\bstalonetray\s+(?:version\s+)?v?([0-9]+\.[0-9]+[^\s]*)", version.stdout)
        _require(match is not None, "The real tray executable did not identify its version")
        self.evidence = {"scope": "private X11 / real stalonetray / XEmbed / physical X input",
                         "not_verified": ["GXDE host menus", "Wayland", "StatusNotifierItem", "online DSH"],
                         "primary": self.primary, "tray_process": self.tray_process,
                         "tray_version": match[1], "tray_version_query": ["--help"],
                         "tray_window": self.tray, "menus": [], "stages": [], "screenshots": []}
        self.accessibility = _Accessibility()
        self.windows = {}
        self.icons = {}

    def wait(self, description, predicate, timeout=12):
        deadline = time.monotonic() + timeout
        while True:
            _require(_process(self.pid) == self.primary, "The primary PID exited or was replaced")
            _require(_process(self.tray_process["pid"]) == self.tray_process, "The real tray exited or was replaced")
            result = predicate()
            if result:
                return result
            _require(time.monotonic() < deadline, "Private tray UI did not reach: " + description)
            time.sleep(0.10)

    def nodes(self):
        return [node for node in self.accessibility.nodes(self.pid) if node.visible]

    def find(self, name, *, action=False):
        def lookup():
            found = [node for node in self.nodes() if node.name == name
                     and (not action or ("Action" in node.interfaces and node.enabled))]
            _require(len(found) <= 1, "Ambiguous visible tray-scenario control: " + name)
            return found[0] if found else None
        return self.wait(name, lookup)

    @staticmethod
    def click_node(node):
        x, y, width, height = node.rect
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)

    def click(self, name, *, action=True):
        self.click_node(self.find(name, action=action))

    def absent(self, name):
        self.wait("dismiss " + name, lambda: not any(node.name == name for node in self.nodes()))

    def named_windows(self, title):
        return _search("--all", "--pid", self.pid, "--name", "^" + re.escape(title) + "$")

    def mapped(self, xid):
        return xid in _tree() and _window(xid)["map_state"] == "IsViewable"

    def embedded(self):
        return embedded_icons(self.tray["xid"])

    def ready_icons(self, count):
        icons = self.embedded()
        return icons if len(icons) == count and all(
            icon["pid"] == self.pid and icon["map_state"] == "IsViewable"
            and len(icon["xembed_info"]) == 2 and icon["xembed_info"][1] & 1 for icon in icons) else None

    def popup_pixels(self, popup):
        from PIL import ImageGrab  # Already used by attachments.desktop; no new project dependency.
        _require(popup["pid"] == self.pid and popup["map_state"] == "IsViewable"
                 and _MENU_TYPES.intersection(popup["types"]), "Screenshot target is not our native menu")
        x, y, width, height = popup["rect"]
        sw, sh = map(int, _run("xdotool", "getdisplaygeometry").split())
        _require(0 <= x < x + width <= sw and 0 <= y < y + height <= sh
                 and width <= 800 and height <= 600, "Refusing a non-popup screenshot extent")
        # Only this attested popup rectangle is returned/saved; never export a root screenshot.
        return ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ["DISPLAY"])

    def save_popup(self, popup, image, name):
        path = self.directory / (name + ".png")
        image.save(path)
        self.evidence["screenshots"].append({"file": path.name, "xid": popup["xid"],
                                             "rect": popup["rect"],
                                             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})

    @staticmethod
    def read_rows(image, popup, scale):
        # Unlike the QML controls, this native QWidget popup is not published
        # under the application's AT-SPI root. Locate the printed words, not row indices.
        from PIL import Image
        if scale != 1:
            image = image.resize((scale * image.width, scale * image.height), Image.Resampling.LANCZOS)
        data = io.BytesIO()
        image.save(data, format="PNG")
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "6", "tsv"],
                                input=data.getvalue(), capture_output=True, check=True, timeout=12,
                                env={**os.environ, 'OMP_THREAD_LIMIT': '1'})
        lines = {}
        reader = csv.DictReader(io.StringIO(result.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE)
        for word in reader:
            if word["level"] == "5" and word["text"].strip():
                key = (word["block_num"], word["par_num"], word["line_num"])
                lines.setdefault(key, []).append(word)
        rows = []
        ox, oy = popup["rect"][:2]
        for words in lines.values():
            left = min(int(w["left"]) for w in words) // scale
            top = min(int(w["top"]) for w in words) // scale
            right = (max(int(w["left"]) + int(w["width"]) for w in words) + scale - 1) // scale
            bottom = (max(int(w["top"]) + int(w["height"]) for w in words) + scale - 1) // scale
            rect = [ox + left, oy + top, right - left, bottom - top]
            _require(_inside(rect, popup["rect"]), "OCR row lies outside the native popup")
            rows.append({"ink": "".join(w["text"] for w in words), "rect": rect})
        return sorted(rows, key=lambda r: r["rect"][1])

    def menu(self, icon_xid, *, screenshot=False):
        icons = {icon["xid"]: icon for icon in self.embedded()}
        _require(icon_xid in icons and icons[icon_xid]["map_state"] == "IsViewable", "Tray icon is not docked and mapped")
        _run("xdotool", "windowraise", self.tray["xid"])
        x, y, width, height = icons[icon_xid]["rect"]
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 3)
        def mapped_popup():
            owned = [_window(xid) for xid in _search("--all", "--onlyvisible", "--pid", self.pid)]
            matches = [w for w in owned if _MENU_TYPES.intersection(w["types"])]
            _require(len(matches) <= 1, "A right-click opened multiple native menus")
            return matches[0] if matches else None
        popup = self.wait("mapped native menu under the real tray", mapped_popup, timeout=4)
        image = self.popup_pixels(popup)
        def wording(text):
            return "".join(text.split()).rstrip(".…")
        # Preserve native glyph hinting first. Magnification can disambiguate the
        # Latin title, but must still yield a complete menu of matching action words.
        for scale in (1, 2, 3):
            rows = self.read_rows(image, popup, scale)
            words = [wording(row["ink"]) for row in rows]
            kind = next((key for key, labels in _MENUS.items() if words == [wording(s) for s in labels]), None)
            if kind is not None:
                break
        else:
            self.save_popup(popup, image, "unresolved-native-menu")
            raise AssertionError(f"Unrecognized actual menu artwork: {rows}")
        actions = dict(zip(_MENUS[kind], rows))
        record = {"identity": kind, "icon_xid": icon_xid, "popup": popup,
                  "actions": [{"label": label, **row} for label, row in actions.items()]}
        self.evidence["menus"].append(record)
        if screenshot:
            self.save_popup(popup, image, "tray-" + kind + "-menu")
        return kind, actions, record

    def dismiss_menu(self, record):
        _run("xdotool", "key", "--clearmodifiers", "Escape")
        self.wait("native menu unmap", lambda: not self.mapped(record["popup"]["xid"]))
        record["dismissed"] = True

    def action(self, label):
        kind, actions, record = self.menu(self.icons["todo"])
        _require(kind == "todo", "Refusing to activate an action on the global tray")
        x, y, width, height = actions[label]["rect"]
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)
        self.wait("native menu unmap after input", lambda: not self.mapped(record["popup"]["xid"]))
        record["selected_by_x_input"] = label

    def ui(self):
        nodes = self.nodes()
        drafts = [node for node in nodes if node.name == "消息草稿" and "Text" in node.interfaces]
        _require(len(drafts) == 1, "The original Chat draft is no longer accessible")
        return {"draft": drafts[0].text,
                "attachments": sorted(node.name for node in nodes if node.name.startswith("预览草稿附件：")),
                "portal": sorted(node.name for node in nodes if node.name.startswith("内容操作 ")),
                "todos": sorted(match[1] for node in nodes
                                if (match := re.fullmatch(r"共享待办：(.*)，(?:已完成|未完成)", node.name, re.DOTALL)))}

    def portal_contents(self):
        _run("xdotool", "windowraise", self.windows["portal"], "windowfocus", "--sync", self.windows["portal"])
        previews = sorted(node.name for node in self.nodes() if node.name.startswith("预览 "))
        _require(previews and len(previews) == len(set(previews)), "Need distinct synthetic Portal text cards")
        contents = {}
        for name in previews:
            self.click(name)
            original = self.find("原始文本")
            _require("Text" in original.interfaces and original.text, "Portal fixture has no readable original text")
            contents[name] = original.text
            self.click("关闭预览")
            self.absent("原始文本")
        return contents

    def checkpoint(self, stage, todo_state, expected_todos=None):
        root = _tree()
        states = {}
        for kind, title in _TITLES.items():
            found = self.named_windows(title)
            if kind == "todo" and todo_state == "destroyed":
                _require(not found and self.windows[kind] not in root, "Exit did not destroy the old Todo native window")
                states[kind] = {"xid": self.windows[kind], "exists": False}
                continue
            _require(found == [self.windows[kind]], "An original native window was lost, duplicated or replaced: " + kind)
            window = _window(found[0])
            wanted = "IsUnMapped" if kind == "todo" and todo_state == "hidden" else "IsViewable"
            _require(window["pid"] == self.pid and window["map_state"] == wanted,
                     "Wrong primary ownership or native map state: " + kind)
            states[kind] = {**window, "title": title, "exists": True}
        expected_icons = {self.icons["global"]} if todo_state == "destroyed" else set(self.icons.values())
        icons = self.wait("stable XEmbed icon topology", lambda: self.ready_icons(len(expected_icons)))
        _require({icon["xid"] for icon in icons} == expected_icons, "A retained tray icon was lost or replaced")
        observed = self.ui()
        for key in ("draft", "attachments", "portal"):
            _require(observed[key] == self.baseline[key], "Todo tray operation changed retained " + key)
        if expected_todos is not None:
            _require(observed["todos"] == sorted(expected_todos), "Todo cards were lost, duplicated or unexpectedly created")
        self.evidence["stages"].append({"stage": stage, "primary": _process(self.pid),
                                        "windows": states, "xembed_count": len(icons), "icons": icons,
                                        "draft": _digest(observed["draft"]),
                                        "draft_attachments": [_digest(value) for value in observed["attachments"]],
                                        "portal_cards": [_digest(value) for value in observed["portal"]],
                                        "todo_cards": [_digest(value) for value in observed["todos"]]})

    def hide(self, stage):
        self.action("隐藏待办")
        self.wait("old Todo window unmap", lambda: self.windows["todo"] in _tree()
                  and _window(self.windows["todo"])["map_state"] == "IsUnMapped")
        self.checkpoint(stage, "hidden")

    def show(self):
        self.action("显示待办")
        self.wait("original Todo window remap", lambda: self.mapped(self.windows["todo"]))

    def add_dialog(self, text):
        _require(not self.mapped(self.windows["todo"]), "New-from-tray must start with Todo hidden")
        self.action("新建待办…")
        editor = self.find("新待办内容")
        _require("Text" in editor.interfaces, "The dedicated add dialog has no text editor")
        nodes = self.nodes()
        dialog_windows = [_window(xid) for xid in self.named_windows("新建待办")]
        title_visible = any(node.name == "新建待办" for node in nodes)
        _require(len(dialog_windows) == 1, "Tray New must create one independent native add window")
        dialog = dialog_windows[0]
        _require(dialog["xid"] not in self.windows.values() and dialog["pid"] == self.pid
                 and dialog["map_state"] == "IsViewable" and dialog["transient_for"] == self.windows["todo"]
                 and _inside(editor.rect, dialog["rect"]),
                 "Tray New did not bind its real editor to an independent Todo transient")
        _require(hex(int(_run("xdotool", "getactivewindow"))) == hex(int(_run("xdotool", "getwindowfocus"))) == dialog["xid"],
                 "The native new-entry XID does not own keyboard input")
        self.click_node(editor)
        _run("xdotool", "key", "--clearmodifiers", "ctrl+a")
        _run("xdotool", "type", "--clearmodifiers", "--delay", 8, "--", text)
        self.wait("exact dialog text after X keyboard input", lambda: self.find("新待办内容").text == text)
        _run("xdotool", "key", "--clearmodifiers", "Return")
        _require(self.find("新待办内容").text == text and not self.find("确定").enabled,
                 "Offline form discarded its draft or allowed a local save")
        record = {"started_with_todo_hidden": True, "title": "新建待办", "title_accessible": title_visible,
                  "native_windows": dialog_windows, "field": "新待办内容", "field_rect": list(editor.rect),
                  "typed": text, "exact_text_observed": True}
        self.evidence.setdefault("add_dialogs", []).append(record)
        return record

    def finish_dialog(self, record, button):
        from PIL import ImageGrab
        node = self.find(button, action=True)
        window = _window(record["native_windows"][0]["xid"])
        x, y, width, height = window["rect"]
        _require(window["pid"] == self.pid and window["map_state"] == "IsViewable"
                 and window["transient_for"] == self.windows["todo"] and _inside(node.rect, window["rect"])
                 and _inside(window["rect"], [0, 0, *map(int, _run("xdotool", "getdisplaygeometry").split())]),
                 "Refusing to capture controls outside the actual new-entry transient")
        def capture(name):
            ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ["DISPLAY"]).save(self.directory / name)
        record["button"] = {"name": button, "rect": node.rect, "new_entry": window["rect"], "xid": window["xid"]}
        capture("dialog-" + button + ".png")
        self.click_node(node)
        record["button"]["pointer"] = _run("xdotool", "getmouselocation", "--shell")
        record["button"]["focus"] = _run("xdotool", "getwindowfocus", "getwindowname")
        try:
            self.wait("dismiss via " + button, lambda: not any(n.name == "新待办内容" for n in self.nodes())
                      and not self.mapped(window["xid"]), timeout=3)
            _require(hex(int(_run("xdotool", "getactivewindow"))) == hex(int(_run("xdotool", "getwindowfocus"))) == self.windows["todo"],
                     "Closing the new-entry transient did not restore native Todo focus")
        except AssertionError:
            capture("dialog-after-input.png")
            raise

    def exercise(self, launch):
        for kind, title in _TITLES.items():
            found = self.wait("initial " + kind + " window", lambda title=title: self.named_windows(title))
            _require(len(found) == 1 and self.mapped(found[0]), "Need exactly one mapped initial " + kind + " window")
            self.windows[kind] = found[0]
        for kind in ("portal", "todo"):
            _require(self.windows[kind] not in _tree(self.windows["chat"]),
                     kind + " is embedded in the Chat client rather than a separate desktop window")
        initial_icons = self.wait("two real docked XEmbed icons", lambda: self.ready_icons(2))
        for icon in initial_icons:
            kind, _, menu = self.menu(icon["xid"], screenshot=True)
            _require(kind not in self.icons, "Two icons expose the same tray menu identity")
            self.icons[kind] = icon["xid"]
            self.dismiss_menu(menu)
        _require(set(self.icons) == {"global", "todo"}, "Cannot distinguish global and Todo tray icons")
        self.baseline = self.ui()
        _require(self.baseline["draft"] and self.baseline["portal"] and not self.baseline["todos"],
                 "A disconnected Todo window must not invent persisted cards")
        self.absent('展开待办筛选')
        self.absent('筛选待办文本')
        self.click('待办窗口操作')
        toggle = self.find('展开待办筛选', action=True)
        _require(not toggle.states & _CHECKED, 'Filters are expanded on default installed entry')
        self.click('展开待办筛选')
        _require(self.find("筛选待办文本").text == "", "Driver left a Todo text filter active")
        _require(self.find("收起待办筛选", action=True).states & _CHECKED, "Expanded filter state not exposed")
        self.click("收起待办筛选")
        self.absent("筛选待办文本")  # Restore the compact default before real tray actions.
        self.absent('展开待办筛选')
        original_portal = self.portal_contents()
        self.evidence["portal_originals"] = {name: _digest(value) for name, value in original_portal.items()}
        self.checkpoint("initial", "visible", self.baseline["todos"])

        self.hide("hidden-retaining-window-and-icons")
        self.show()
        self.checkpoint("shown-same-window-and-cards", "visible", self.baseline["todos"])
        self.hide("hidden-before-cancelled-new")
        cancelled = "W4 tray cancelled: exact  two spaces + 17"
        dialog = self.add_dialog(cancelled)
        self.finish_dialog(dialog, "取消")
        dialog["result"] = "cancelled-by-visible-button"
        if not self.mapped(self.windows["todo"]):
            self.show()
        # Negative evidence is sustained after the dialog has actually disappeared.
        for _ in range(3):
            _require(self.ui()["todos"] == self.baseline["todos"], "Cancelling the add dialog created or changed a Todo")
            time.sleep(0.10)
        self.checkpoint("new-cancelled-without-item", "visible", self.baseline["todos"])

        expected = self.baseline["todos"]

        old_todo, old_icon = self.windows["todo"], self.icons["todo"]
        self.action("退出待办")
        self.wait("only Todo native window and icon destroyed", lambda: not {old_todo, old_icon}.intersection(_tree()))
        self.checkpoint("todo-exited-primary-and-global-retained", "destroyed")
        _require(self.portal_contents() == original_portal, "Exiting Todo changed the local Portal originals")
        kind, _, menu = self.menu(self.icons["global"])
        _require(kind == "global", "The remaining icon is not the original global tray")
        self.dismiss_menu(menu)

        launch("todo")  # Gio resolves the installed XDG ID in the driver; no direct executable/flag launch.
        def reopened():
            found = self.named_windows(_TITLES["todo"])
            return found if len(found) == 1 and self.mapped(found[0]) else None
        found = self.wait("installed Todo entrypoint recreates its window", reopened)
        _require(found[0] != old_todo and old_todo not in _tree(), "Re-entry reused the supposedly destroyed Todo window")
        self.windows["todo"] = found[0]
        icons = self.wait("installed Todo entrypoint recreates its XEmbed icon", lambda: self.ready_icons(2))
        new_icons = {icon["xid"] for icon in icons} - {self.icons["global"]}
        _require(len(new_icons) == 1 and old_icon not in _tree(), "Todo re-entry did not recreate only its dedicated icon")
        self.icons["todo"] = new_icons.pop()
        kind, _, menu = self.menu(self.icons["todo"])
        _require(kind == "todo", "Recreated icon does not expose the Todo menu")
        self.dismiss_menu(menu)
        self.find("连接待办主机", action=True)
        _require(self.portal_contents() == original_portal, "Todo re-entry changed the local Portal originals")
        self.checkpoint("installed-entrypoint-reopened-offline", "visible", expected)
        self.evidence["reentry"] = {"desktop_id": "gxde-aios-todo.desktop", "old_window": old_todo,
                                    "new_window": self.windows["todo"], "old_icon": old_icon,
                                    "new_icon": self.icons["todo"], "offlineSubmitEnabled": False,
                                    "cancelled_text_absent": cancelled not in self.ui()["todos"]}
        self.evidence["complete"] = True
        return self.evidence


def exercise_tray(pid, launch, evidence_dir, tray_exe):
    """Return narrow, JSON-serializable evidence; leave process/session cleanup to the driver.

    ``launch('todo')`` must use Gio and the installed .desktop ID. The driver must
    attest its private Xvfb using the existing attachment helper's environment,
    and export GXDE_ENTRYPOINT_TRAY_PID if stalonetray omits _NET_WM_PID. Existing
    Portal cards must be test-created text, and Chat must have a synthetic draft.
    """
    exercise = _TrayExercise(pid, evidence_dir, tray_exe)
    try:
        return exercise.exercise(launch)
    finally:
        exercise.accessibility.close()
        (exercise.directory / "tray-evidence.json").write_text(
            json.dumps(exercise.evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
