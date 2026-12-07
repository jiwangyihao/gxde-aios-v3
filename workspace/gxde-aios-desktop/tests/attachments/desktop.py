"""Physical-input attachment acceptance on the launcher's private X11 desktop.

The only product observations outside the visible UI are read-only AT-SPI and
byte checks of this exercise's local originals. No product API is invoked.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import socket
import struct
import subprocess
import time
from urllib.parse import urlsplit


_ACCESSIBLE = "org.a11y.atspi.Accessible"
_ROOT = "/org/a11y/atspi/accessible/root"
_CHECKED, _ENABLED, _SENSITIVE, _SHOWING, _VISIBLE = (1 << n for n in (4, 8, 24, 25, 30))
_EMPTY_SESSION = "这个会话还没有消息"


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _private_environment(work):
    """Fail before connecting to X or accessibility on an unattested display."""
    display = re.fullmatch(r":([0-9]+)(?:\.0)?", os.environ.get("DISPLAY", ""))
    pid = os.environ.get("GXDE_ATTACHMENT_XVFB_PID", "")
    _require(display is not None and pid.isdecimal() and int(pid) > 1,
             "The launcher must attest its private Xvfb PID and local DISPLAY")
    proc = Path("/proc") / pid
    _require((proc / "exe").resolve().name == "Xvfb", "The attested server is not Xvfb")
    # -displayfd servers need not create .X<n>-lock. Abstract sockets cannot cross
    # the private network namespace; the kernel, not a conventionally named file, identifies the peer.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.connect(b"\0/tmp/.X11-unix/X" + display.group(1).encode())
        owner, uid, _ = struct.unpack("3i", probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    _require(owner == int(pid) and uid == os.getuid(), "DISPLAY socket does not belong to the private Xvfb")
    args = (proc / "cmdline").read_bytes().split(b"\0")
    _require(b"-auth" in args, "Private Xvfb must use an explicit authentication file")
    auth = Path(os.environ.get("XAUTHORITY", "")).resolve(strict=True)
    _require(auth == Path(os.fsdecode(args[args.index(b"-auth") + 1])).resolve(),
             "XAUTHORITY differs from the private X server's authentication file")
    info = auth.stat()
    _require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
             "Xauthority must be owned by this user and private")
    _require(work.is_dir() and work.stat().st_uid == os.getuid(), "A test-owned work directory is required")
    for key in ("DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS"):
        address = os.environ.get(key, "")
        _require(address.startswith("unix:") and "/run/user/" not in address,
                 f"{key} must name the launcher's private Unix bus, not a personal session")
    return int(pid)


def _run(*args):
    result = subprocess.run([str(arg) for arg in args], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8)
    _require(result.returncode == 0, f"Private UI command failed: {args[0]} ({result.returncode})")
    return result.stdout.strip()


@dataclass(frozen=True)
class _Node:
    name: str
    text: str
    rect: tuple[int, int, int, int]
    states: int
    interfaces: frozenset[str]

    @property
    def visible(self):
        x, y, width, height = self.rect
        return bool(self.states & _VISIBLE and self.states & _SHOWING
                    and width > 0 and height > 0 and x >= 0 and y >= 0)

    @property
    def enabled(self):
        return bool(self.states & _ENABLED and self.states & _SENSITIVE)


class _Accessibility:
    """Read Qt's real AT-SPI exports directly; no installed registry is needed.

    The launcher supplies the private accessibility bus/activation plumbing.
    Deliberately expose no Action, EditableText, Selection, or focus operations.
    """

    def __init__(self):
        import dbus
        self.dbus = dbus
        self.bus = dbus.bus.BusConnection(os.environ["AT_SPI_BUS_ADDRESS"])
        self.roots = {}

    def _call(self, bus, path, interface, method, *args):
        proxy = self.bus.get_object(bus, path, introspect=False)
        return proxy.get_dbus_method(method, interface)(*args, timeout=1.5)

    def _root(self, pid):
        if pid in self.roots:
            return self.roots[pid]
        for name in self.bus.list_names():
            if not name.startswith(":"):
                continue
            try:
                owner = int(self._call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                       "org.freedesktop.DBus", "GetConnectionUnixProcessID", name))
                if owner != pid:
                    continue
                self._call(name, _ROOT, _ACCESSIBLE, "GetChildren")
            except self.dbus.DBusException:
                # A process can have another connection with no AT-SPI export.
                continue
            self.roots[pid] = (str(name), _ROOT)
            return self.roots[pid]
        return None

    def nodes(self, pid, *, menu_item=None, role=None):
        root = self._root(pid)
        if root is None:
            return []
        pending, seen, nodes = [root], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            seen.add((bus, path))
            _require(len(seen) < 2500, "Unexpectedly large private accessibility tree")
            try:
                name = self._call(bus, path, "org.freedesktop.DBus.Properties", "Get", _ACCESSIBLE, "Name")
                children = self._call(bus, path, _ACCESSIBLE, "GetChildren")
                pending.extend((str(child[0]) or bus, str(child[1])) for child in reversed(children))
                if menu_item is not None and (name != menu_item or
                        self._call(bus, path, _ACCESSIBLE, 'GetRoleName') != 'menu item'):
                    continue
                if role is not None and self._call(bus, path, _ACCESSIBLE, 'GetRoleName') != role:
                    continue
                interfaces = frozenset(str(value).rsplit(".", 1)[-1]
                                       for value in self._call(bus, path, _ACCESSIBLE, "GetInterfaces"))
                state = self._call(bus, path, _ACCESSIBLE, "GetState")
                states = sum(int(part) << (32 * index) for index, part in enumerate(state))
                rect = (0, 0, 0, 0)
                if "Component" in interfaces:
                    rect = tuple(int(value) for value in self._call(
                        bus, path, "org.a11y.atspi.Component", "GetExtents", self.dbus.UInt32(0)))
                text = ""
                if "Text" in interfaces:
                    count = self._call(bus, path, "org.freedesktop.DBus.Properties", "Get", "org.a11y.atspi.Text", "CharacterCount")
                    text = str(self._call(bus, path, "org.a11y.atspi.Text", "GetText", self.dbus.Int32(0), self.dbus.Int32(int(count))))
            except self.dbus.DBusException as error:
                if error.get_dbus_name() in (
                        "org.freedesktop.DBus.Error.UnknownObject",
                        "org.freedesktop.DBus.Error.UnknownInterface",
                        "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue  # A popup or old application disappeared during traversal.
                raise
            nodes.append(_Node(str(name), text, rect, states, interfaces))
        return nodes

    def close(self):
        self.bus.close()


def choose_composer_menu(pid, name, click, key, wait, observe=None):
    """Activate a row on the private X11 seat. Qt 6.8's Popup.Window is not in the main AT-SPI tree."""
    entries = ("添加文件", "粘贴", "Enter 发送")
    keys = ["Down"] * (entries.index(name) + 1) + ["Return"]

    def windows():
        result = subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
                                capture_output=True, timeout=6)
        _require(result.returncode in (0, 1), "Cannot enumerate the composer's own windows")
        return {int(x) for x in result.stdout.split()}

    before = windows()
    click("添加")
    def opened():
        added = windows() - before
        _require(len(added) <= 1, "Ambiguous native composer popup")
        return next(iter(added), None)
    popup = wait("owned native composer popup", opened)
    info = _run("xwininfo", "-id", popup)
    _require(int(_run("xdotool", "getwindowpid", popup)) == pid and
             re.search(r"Override Redirect State:\s*yes", info), "Wrong composer popup owner or type")
    if observe:
        observe("opened", popup, keys, info)
    # A pointer-opened QQuickMenu starts without a selected item; Down selects its first row.
    for stroke in keys[:-1]:
        key(stroke)
    if observe:
        observe("highlighted", popup, keys, info)
    key(keys[-1])
    wait("native composer popup closed", lambda: popup not in windows())


class _Desktop:
    def __init__(self, app, source, work, fixture, host, artifacts):
        self.app, self.source = app.resolve(strict=True), source.resolve(strict=True)
        self.work, self.fixture, self.host, self.artifacts = work, fixture, host, artifacts
        self.main = self.drag_source = None
        self.accessibility = _Accessibility()
        self.home = work / "desktop-home"
        self.home.mkdir(mode=0o700)
        self.env = dict(os.environ)
        for key in ("GXDE_DSH_LAUNCH_URL", "WAYLAND_DISPLAY", "QT_SCREEN_SCALE_FACTORS", "NO_AT_BRIDGE"):
            self.env.pop(key, None)
        self.env.update(HOME=str(self.home), XDG_DATA_HOME=str(self.home / "data"),
                        XDG_CONFIG_HOME=str(self.home / "config"), XDG_CACHE_HOME=str(self.home / "cache"),
                        QT_QPA_PLATFORM="xcb", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1",
                        QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1", QT_ACCESSIBILITY="1",
                        GTK_USE_PORTAL="0")
        for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            Path(self.env[key]).mkdir(mode=0o700)
        self.screen = tuple(int(value) for value in _run("xdotool", "getdisplaygeometry").split())
        _require(self.screen[0] >= 1360 and self.screen[1] >= 900,
                 "Private Xvfb must be at least 1360x900 for two non-overlapping windows")
        self.evidence = {"stages": [], "windows": [], "previews": []}

    def wait(self, description, predicate, timeout=16):
        deadline = time.monotonic() + timeout
        while True:
            for child in (self.main, self.drag_source):
                if child is not None:
                    _require(child.poll() is None, f"Private Qt process exited ({child.returncode}) while {description}")
            result = predicate()
            if result:
                return result
            if time.monotonic() >= deadline:
                raise AssertionError(f"Visible UI did not reach: {description}")
            time.sleep(0.10)

    def nodes(self, pid=None):
        return [node for node in self.accessibility.nodes(pid or self.main.pid) if node.visible]

    def find(self, name, *, pid=None, action=False):
        def match():
            nodes = [node for node in self.nodes(pid) if node.name == name
                     and (not action or ("Action" in node.interfaces and node.enabled))]
            _require(not action or len(nodes) <= 1, f"Ambiguous visible control: {name}")
            return nodes[0] if nodes else None
        return self.wait(name, match)

    def absent(self, name):
        self.wait(f"close {name}", lambda: not any(node.name == name for node in self.nodes()))

    def click(self, name, *, pid=None, action=True):
        node = self.find(name, pid=pid, action=action)
        x, y, width, height = node.rect
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)
        return node

    def open_composer_menu(self, name):
        choose_composer_menu(self.main.pid, name, self.click, self.key, self.wait)

    def open_desktop_route(self, menu, item):
        self.click(menu)
        self.click_menu_item(item)

    def click_menu_item(self, item):
        def entry():
            matches = [node for node in self.accessibility.nodes(self.main.pid, menu_item=item)
                       if node.visible and node.enabled]
            _require(len(matches) <= 1, f"Ambiguous desktop menu item: {item}")
            return matches[0] if matches else None
        x, y, width, height = self.wait(item, entry).rect
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)

    def key(self, sequence):
        _run("xdotool", "key", "--clearmodifiers", sequence)

    def window(self, pid, title, x, y, width, height):
        def lookup():
            result = subprocess.run(["xdotool", "search", "--all", "--onlyvisible", "--pid", str(pid),
                                     "--name", "^" + re.escape(title) + "$"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=3)
            windows = result.stdout.split()
            _require(len(windows) <= 1, "A process exposed duplicate scenario windows")
            return windows[0] if windows else None
        window = self.wait(title, lookup)
        _require(int(_run("xdotool", "getwindowpid", window)) == pid, "Window belongs to a different process")
        _run("xdotool", "windowsize", "--sync", window, width, height,
             "windowmove", "--sync", window, x, y, "windowraise", window, "windowfocus", "--sync", window)
        self.evidence["windows"].append({"pid": pid, "xid": window, "title": title})
        return window

    def start(self):
        env = dict(self.env, GXDE_DSH_LAUNCH_URL=self.host["launchUrl"])
        with (self.work / "desktop.stderr").open("ab") as log:
            self.main = subprocess.Popen([str(self.app), "--chat"], env=env, cwd=self.work,
                                         stdout=subprocess.DEVNULL, stderr=log)
        self.wait("shipping desktop process", lambda: (Path("/proc") / str(self.main.pid) / "exe").exists())
        _require((Path("/proc") / str(self.main.pid) / "exe").resolve() == self.app,
                 "The launched desktop is not the supplied shipping executable")
        self.main_window()
        self.find("DSH 已连接")
        self.find("消息草稿")
        return self.main.pid

    def main_window(self):
        return self.window(self.main.pid, "GXDE AIOS · 桌面工作台", 8, 35, 1180, 780)

    @staticmethod
    def stop(child):
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)

    def restart(self):
        old = self.main.pid
        self.stop(self.main)
        _require(self.main.poll() is not None, "The first desktop did not exit")
        self.main = None
        new = self.start()
        _require(new != old, "Restoration must use a fresh shipping desktop PID")
        self.evidence["desktop_pids"] = [old, new]

    def start_source(self, source_file, text_file):
        self.drag_source = subprocess.Popen(
            [str(self.source), "--png", str(self.fixture["png"]), "--text", str(text_file),
             "--file", str(source_file)],
            env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.source_window()
        _require(self.drag_source.pid != self.main.pid, "Drag source must be an independent Qt process")
        _require((Path("/proc") / str(self.drag_source.pid) / "exe").resolve() == self.source,
                 "The drag source is not the supplied helper executable")
        self.find("拖入原图和文字", pid=self.drag_source.pid, action=True)
        self.evidence["source_pid"] = self.drag_source.pid

    def source_window(self):
        return self.window(self.drag_source.pid, "W4 attachment drag source",
                           self.screen[0] - 365, 45, 350, 470)

    def portal(self):
        self.main_window()
        self.click("传送门")
        self.window(self.main.pid, "传送门 · GXDE AIOS", 8, 35, 940, 720)
        self.find("暂存区放置区")

    def drag(self, source_name, destination):
        self.source_window()
        origin = self.find(source_name, pid=self.drag_source.pid, action=True).rect
        target = self.find(destination).rect
        sx, sy = origin[0] + origin[2] // 2, origin[1] + origin[3] // 2
        tx, ty = target[0] + target[2] // 2, target[1] + target[3] // 2
        _require(not (origin[0] <= tx < origin[0] + origin[2]
                      and origin[1] <= ty < origin[1] + origin[3]), "Drag windows overlap at the target")
        _run("xdotool", "mousemove", sx, sy, "mousedown", 1)
        try:
            # Cross the real QWidget drag threshold before entering the receiver.
            _run("xdotool", "mousemove", sx - 25, sy)
            time.sleep(0.15)
            for step in range(1, 13):
                _run("xdotool", "mousemove", round(sx + (tx - sx) * step / 12),
                     round(sy + (ty - sy) * step / 12))
                time.sleep(0.035)
            time.sleep(0.15)
        finally:
            _run("xdotool", "mouseup", 1)

    def add_file(self, path):
        self.open_composer_menu("添加文件")
        self.find("添加文件（保留原始内容）")

        # The dialog starts in the current workspace (or HOME), not the harness CWD.
        # Type only the explicitly test-owned file path in the real picker location field.
        self.key("ctrl+l")
        self.key("ctrl+a")
        _run("xdotool", "type", "--clearmodifiers", "--", str(path))
        self.key("Return")
        self.absent("添加文件（保留原始内容）")
        self.find("预览草稿附件：" + path.name, action=True)

    def saved(self):
        files = list((self.home / "data").rglob("desk.json"))
        if not files:
            return None
        _require(len(files) == 1, "Expected one exclusively test-owned desk store")
        return files[0], json.loads(files[0].read_text(encoding="utf-8"))["items"]

    def originals(self, source_name):
        def loaded():
            saved = self.saved()
            if saved is None:
                return None
            path, entries = saved
            _require(len(entries) <= 2, "Mixed MIME representations became duplicate staged attachments")
            images = [entry for entry in entries if entry["name"] == source_name and entry["kind"] == "image"]
            texts = [entry for entry in entries if entry["kind"] == "text" and entry["text"] == self.fixture["text"]]
            return (path, images[0], texts[0]) if len(images) == len(texts) == 1 else None
        path, image, text = self.wait("deduplicated original image and exact text saved", loaded)
        _require(image["mime"] == self.fixture["mime"] and image["blob"],
                 "The image needs an owned original, not just its external source URL")
        _require(image.get("url") == (self.work / source_name).as_uri(),
                 "The mixed drag did not preserve its original source file URI")
        blob = image["blob"]
        _require(Path(blob).name == blob, "Unexpected original filename")
        original = path.parent / "originals" / blob
        _require(original.read_bytes() == self.fixture["png"].read_bytes(),
                 "Local original changed the canonical PNG bytes or metadata")
        _require(text["text"].encode("utf-8") == self.fixture["text"].encode("utf-8"),
                 "Local text lost whitespace or Unicode")
        return image, text


    def screenshot(self, name):
        from PIL import ImageGrab
        shot = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("RGB")
        shot.save(self.artifacts / (name + ".png"))
        self.evidence.setdefault("screenshots", []).append(name + ".png")
        return shot

    def image_proof(self, name, stage):
        from PIL import Image
        node = self.find("原图预览：" + name)
        original = Image.open(self.fixture["png"]).convert("RGBA")
        width, height = original.size
        x, y, box_width, box_height = node.rect
        scale = min(box_width / width, box_height / height)
        painted_width, painted_height = width * scale, height * scale
        _require(painted_width >= 40 and painted_height >= 30, "Preview is not a visibly rendered original")
        left, top = x + (box_width - painted_width) / 2, y + (box_height - painted_height) / 2
        locations = [(round(left + (column + 0.5) * scale), round(top + (row + 0.5) * scale))
                     for row in range(height) for column in range(width)]
        pixels = list(original.getdata())
        transparent = [index for index, pixel in enumerate(pixels) if pixel[3] == 0]
        _require(transparent and sum(pixel[3] == 255 for pixel in pixels) >= 3,
                 "The shared fixture needs transparent and opaque shape anchors")
        _run("xdotool", "mousemove", self.screen[0] - 5, self.screen[1] - 5)

        def rendered():
            from PIL import ImageGrab
            shot = ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).convert("RGB")
            actual = [shot.getpixel(point) for point in locations]
            # Discover the neutral backing from fully transparent texels. A
            # solid background and a transparency checkerboard are both valid;
            # do not pin the product's checker size or palette as a contract.
            backgrounds = set()
            for index in transparent:
                cx, cy = locations[index]
                for dx in (-0.2, 0, 0.2):
                    for dy in (-0.2, 0, 0.2):
                        color = shot.getpixel((round(cx + dx * scale), round(cy + dy * scale)))
                        if max(color) - min(color) <= 3:
                            backgrounds.add(color)
            if not backgrounds:
                return None
            errors = []
            for pixel, found in zip(pixels, actual):
                candidates = [tuple(round(pixel[channel] * pixel[3] / 255
                                          + background[channel] * (255 - pixel[3]) / 255)
                                    for channel in range(3)) for background in backgrounds]
                errors.append(min(max(abs(a - b) for a, b in zip(found, wanted))
                                  for wanted in candidates))
            # Sample corresponding texel centres, not image labels or a generic
            # coloured rectangle. All twelve colours/alpha holes must line up.
            if max(errors) > 24 or sum(errors) / len(errors) > 12:
                return None
            return shot, errors, actual, sorted(backgrounds)

        shot, errors, actual, backgrounds = self.wait("canonical PNG shape rendered in the preview", rendered)
        shot.save(self.artifacts / (stage + ".png"))
        shot.crop((x, y, x + box_width, y + box_height)).save(self.artifacts / (stage + "-pixels.png"))
        self.evidence.setdefault("screenshots", []).extend((stage + ".png", stage + "-pixels.png"))
        self.evidence["previews"].append({"stage": stage, "original_name": name,
                                           "image_rect": node.rect, "sample_count": len(pixels),
                                           "maximum_channel_error": max(errors),
                                           "source_rgba": pixels, "screen_rgb": actual,
                                           "transparent_backing_rgb": backgrounds})

    def notice(self, expected, key):
        node = self.wait("visible local-versus-model notice", lambda: next(
            (node for node in self.nodes() if node.text == expected or node.name == expected), None))
        observed = node.text if node.text == expected else node.name
        self.evidence.setdefault("notices", {})[key] = observed

    def local_notice(self):
        self.notice("在本机查看原始内容。", "preview")

    def send(self):
        self.notice("图文暂留本机。发送时，文字和原图会提交到当前会话供模型使用。原图可能含元数据。", "composer")
        self.click("发送")
        self.evidence["explicit_send_clicks"] = self.evidence.get("explicit_send_clicks", 0) + 1

    def preview_image(self, name, stage, draft=False):
        self.click(("预览草稿附件：" if draft else "预览 ") + name)
        self.find("草稿附件预览" if draft else "暂存内容预览")
        self.local_notice()
        self.image_proof(name, stage)
        self.click("关闭预览")
        self.absent("关闭预览")

    def copy_text(self, control):
        # Compare what a user can actually copy, including all newlines and spaces.
        # Never use subprocess text mode (universal-newlines) or strip the payload.
        subprocess.run([self.source, "--clear-clipboard"], env=self.env, check=True, timeout=3)
        _require(not subprocess.check_output([self.source, "--read-clipboard"],env=self.env,timeout=3), "Private clipboard was not reset")
        self.click(control, action=False)
        self.key("ctrl+a"); self.key("ctrl+c")
        value = subprocess.check_output([self.source, "--read-clipboard"],env=self.env,timeout=3)
        self.key("Right")
        return value.decode("utf-8")

    def preview_text(self, name, stage):
        self.click("预览 " + name)
        self.find("暂存内容预览")
        self.local_notice()
        actual = self.copy_text("原始文本")
        _require(actual == self.fixture["text"], f"Copied preview text differs from fixture: {actual!r}")
        self.screenshot(stage)
        self.click("关闭预览")
        self.absent("关闭预览")

    def selected(self, session):
        self.find("当前会话：" + session["title"])

    def select(self, session):
        self.main_window()
        self.click("打开会话：" + session["title"])
        self.selected(session)

    def draft(self, text, attachment=None):
        editor = self.find("消息草稿")
        if text or editor.text:
            actual = self.copy_text("消息草稿")
            _require(actual == text, f"Copied draft text differs: {actual!r} (expected {text!r})")
        names = [node.name for node in self.nodes() if node.name.startswith("预览草稿附件：")]
        expected = [] if attachment is None else ["预览草稿附件：" + attachment]
        _require(sorted(names) == expected, "Draft attachments were lost, duplicated, or routed to another session")

    def recover_draft(self, text, attachment):
        restore = "将图文恢复到此草稿"

        def recovery_state():
            nodes = self.nodes()
            editors = [node for node in nodes if node.name == "消息草稿"]
            attachments = [node.name for node in nodes if node.name.startswith("预览草稿附件：")]
            if len(editors) == 1 and attachments == ["预览草稿附件：" + attachment]:
                return "automatically-retained"
            if any(node.name == restore and "Action" in node.interfaces and node.enabled for node in nodes):
                return "restored-with-button"
            return None

        recovery = self.wait("failed provider request retained or visibly restorable", recovery_state)
        if recovery == "restored-with-button":
            self.click(restore)
        self.draft(text, attachment)
        self.absent(restore)
        return recovery

    def empty_transcript(self):
        self.wait("unchanged empty session transcript", lambda: any(
            (node.text or node.name).startswith(_EMPTY_SESSION) for node in self.nodes()))

    def transfer(self, session, names):
        self.portal()
        for node in self.nodes():
            if node.name.startswith("选择 ") and "Action" in node.interfaces:
                wanted = node.name[3:] in names
                if bool(node.states & _CHECKED) != wanted:
                    self.click(node.name)
        self.wait("exact Portal selection", lambda: {
            node.name[3:] for node in self.nodes()
            if node.name.startswith("选择 ") and node.states & _CHECKED
        } == names)
        self.click("送入聊天")
        self.find("选择草稿会话")
        self.click("选择草稿目标：" + session["title"])
        self.click("加入此会话草稿")
        self.absent("选择草稿会话")
        self.selected(session)

    def visible_error(self, pattern, *, contains=None):
        expression = re.compile(pattern, re.IGNORECASE)
        message = self.wait("visible actionable attachment error", lambda: next(
            (node.text or node.name for node in self.nodes()
             if expression.search(node.text or node.name)
             and (contains is None or contains in (node.text or node.name))), None))
        _require(not re.search(r"(?:https?|wss?)://|(?:token|cookie|authorization)\s*[=:]", message, re.IGNORECASE),
                 "Refusing to archive an error containing connection credentials")
        return message


    def provider_failure(self, expected, before):
        failure = re.compile(r"error|failed|failure|reject|错误|失败|拒绝|\b422\b", re.IGNORECASE)

        def sanitize(value):
            value = value.replace(self.host["launchUrl"], "[connection URL]")
            value = re.sub(r"(?:https?|wss?)://\S+", "[connection URL]", value, flags=re.IGNORECASE)
            return re.sub(r"\b(token|cookie|authorization)\s*[=:]\s*\S+", r"\1=[redacted]", value,
                          flags=re.IGNORECASE)

        def observe():
            fresh = {node.text or node.name for node in self.nodes()} - before
            errors = sorted((value for value in fresh if expected in value or failure.search(value)), key=len,
                            reverse=True)
            self.evidence["provider_error_observations"] = [sanitize(value) for value in errors]
            precise = next((value for value in errors if expected in value), None)
            if precise:
                return precise
            # DSH may expose its own code and explanation rather than the
            # provider's body. Require a new reason, not an old rejection or a
            # generic error heading/recovery control.
            return next((value for value in errors
                         if value not in ("发生错误", "将图文恢复到此草稿")
                         and len(value.strip()) > 6
                         and re.search(r"[\s:：]|[\u4e00-\u9fff]", value)), None)

        reason = self.wait("a new visible provider-rejection reason", observe)
        _require(sanitize(reason) == reason, "Provider error contains connection credentials; sanitized evidence retained")
        return reason

    def reply(self):
        expected = self.host.get("replyText")
        def read_reply():
            nodes = self.nodes()
            headers = [node for node in nodes if node.name == "助手"]
            editors = [node for node in nodes if node.name == "消息草稿"]
            if not headers or not editors:
                return None
            bottom = editors[0].rect[1]
            top = max(node.rect[1] + node.rect[3] for node in headers)
            bodies = [node.text or node.name for node in nodes
                      if top <= node.rect[1] < bottom and (node.text or node.name) != self.fixture["text"]
                      and ("Text" in node.interfaces or (expected and expected in (node.text or node.name)))]
            if expected:
                return next((text for text in bodies if expected in text), None)
            return max(bodies, key=len) if bodies else None
        return self.wait("visible assistant reply from the real receiver", read_reply)

    def close(self):
        self.stop(self.main)
        self.stop(self.drag_source)
        self.accessibility.close()


def exercise(app, source, work, fixture, host, checkpoint, artifacts):
    """Exercise the shipping desktop; checkpoint observes the independent W3 host.

    app/source/work/artifacts are Paths. Fixture and host follow the shared W4
    launcher contract. This function never contacts a model, HTTP or WS endpoint.
    """
    app, source, work, artifacts = (Path(value).resolve() for value in (app, source, work, artifacts))
    xvfb_pid = _private_environment(work)
    url = urlsplit(host["launchUrl"])
    _require(url.scheme == "http" and url.hostname in ("127.0.0.1", "::1", "localhost"),
             "Only the launcher's real loopback receiver may be used")
    fixture = dict(fixture, png=Path(fixture["png"]).resolve(strict=True))
    contract = json.loads(fixture["png"].with_name("input.json").read_text(encoding="utf-8"))
    text_file = fixture["png"].with_name(contract["text"]["file"])
    png = fixture["png"].read_bytes()
    text = text_file.read_bytes()
    _require(hashlib.sha256(png).hexdigest() == fixture["sha256"] == contract["image"]["sha256"]
             and len(png) == contract["image"]["bytes"] and fixture["mime"] == contract["image"]["mediaType"],
             "Use the exact canonical W1 PNG, including its metadata")
    _require(text == fixture["text"].encode("utf-8") and len(text) == contract["text"]["bytes"]
             and hashlib.sha256(text).hexdigest() == contract["text"]["sha256"],
             "Use the exact canonical W1 UTF-8 text without trimming")
    sessions = host["sessions"]
    vision, text_only = sessions["vision"], sessions["textOnly"]
    other = sessions.get("other", text_only)
    _require(vision["id"] != text_only["id"] and vision["id"] != other["id"],
             "The receiver needs distinct vision and non-target sessions")
    _require(callable(host.get("rejectNext")) and isinstance(host.get("providerErrorText"), str)
             and host["providerErrorText"],
             "The real receiver must expose its one-shot rejection callback and visible error text")
    artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require(not artifacts.stat().st_mode & 0o077, "Evidence directory must be private")
    source_file, missing_file = work / "source.png", work / "missing-original.png"
    for path in (source_file, missing_file):
        _require(not path.exists(), "Exercise requires fresh, exclusively test-owned source paths")
        shutil.copyfile(fixture["png"], path)
        path.chmod(0o600)
    desktop = _Desktop(app, source, work, fixture, host, artifacts)
    stage = "starting"

    def checked(name):
        nonlocal stage
        stage = name
        checkpoint(name)
        desktop.evidence["stages"].append(name)

    def remove_owned(path):
        info = path.lstat()
        _require(path.parent == work and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                 and info.st_uid == os.getuid(), "Refusing to remove anything but the test-owned copied original")
        path.unlink()

    try:
        desktop.start()
        for session in {entry["id"]: entry for entry in (vision, text_only, other)}.values():
            desktop.select(session)
            desktop.draft("")
            desktop.empty_transcript()
        desktop.start_source(source_file, text_file)
        desktop.portal()
        desktop.drag("拖入原图和文字", "暂存区放置区")
        desktop.screenshot("after-external-drop")
        desktop.find("预览 " + source_file.name, action=True)
        image, original_text = desktop.originals(source_file.name)
        desktop.preview_image(image["name"], "staged-mixed-image")
        desktop.preview_text(original_text["name"], "staged-text")
        checked("staged")

        remove_owned(source_file)
        desktop.restart()
        desktop.portal()
        restored_image, restored_text = desktop.originals(source_file.name)
        _require([entry["id"] for entry in (image, original_text)]
                 == [entry["id"] for entry in (restored_image, restored_text)],
                 "Restart did not restore the same local items")
        _require(not source_file.exists(), "Recovery must not rely on the removed source file")
        desktop.preview_image(image["name"], "restored-file-image")
        desktop.preview_text(original_text["name"], "restored-text")
        checked("restored")
        desktop.click("隐藏传送门")

        desktop.transfer(text_only, {image["name"], original_text["name"]})
        desktop.draft(fixture["text"], image["name"])
        desktop.empty_transcript()
        checked("draft")
        desktop.open_composer_menu("添加文件")
        desktop.find("添加文件（保留原始内容）")
        desktop.key("Escape")
        desktop.absent("添加文件（保留原始内容）")
        desktop.draft(fixture["text"], image["name"])
        checked("picker-cancelled")
        desktop.preview_image(image["name"], "draft-preview", draft=True)
        desktop.draft(fixture["text"], image["name"])
        checked("preview-closed")
        desktop.send()
        unsupported_error = desktop.visible_error(
            r"(?:不支持|不能|无法|does not support|unsupported).*(?:图片|图像|image)|(?:图片|图像|image).*(?:不支持|not supported)")
        desktop.draft(fixture["text"], image["name"])
        desktop.empty_transcript()
        desktop.screenshot("unsupported-retains-draft")
        checked("unsupported")

        desktop.select(other)
        desktop.empty_transcript()
        if other["id"] == text_only["id"]:
            desktop.draft(fixture["text"], image["name"])
        else:
            desktop.draft("")
        desktop.transfer(vision, {image["name"], original_text["name"]})
        desktop.draft(fixture["text"], image["name"])
        desktop.empty_transcript()
        _require(all(unsupported_error not in n.name+n.text for n in desktop.nodes()),
                 "The previous session's image rejection leaked into the selected vision session")
        desktop.screenshot("selected-vision-draft")
        checked("draft")
        desktop.send()  # The only successful send, through the visible control.
        reply = desktop.reply()
        desktop.draft("")
        desktop.screenshot("vision-reply")
        desktop.evidence["reply_sha256"] = hashlib.sha256(reply.encode("utf-8")).hexdigest()
        desktop.evidence["reply_characters"] = len(reply)
        checked("delivered")

        desktop.transfer(vision, {image["name"], original_text["name"]})
        desktop.draft(fixture["text"], image["name"])
        desktop.screenshot("provider-error-prepared-draft")
        before_provider_error = {node.text or node.name for node in desktop.nodes()}
        # Only the parent-owned loopback fixture is armed here. Product actions
        # remain physical input; no prompt or retry is submitted by this hook.
        host["rejectNext"]()
        desktop.send()
        provider_error = desktop.provider_failure(host["providerErrorText"], before_provider_error)
        provider_recovery = desktop.recover_draft(fixture["text"], image["name"])
        desktop.preview_image(image["name"], "provider-error-image", draft=True)
        desktop.draft(fixture["text"], image["name"])
        desktop.originals(source_file.name)
        desktop.screenshot("provider-error-retains-draft")
        checked("provider-error")

        desktop.select(other)
        desktop.empty_transcript()
        if other["id"] == text_only["id"]:
            desktop.draft(fixture["text"], image["name"])
        else:
            desktop.draft("")
        desktop.screenshot("other-session-unchanged")
        _require(all(provider_error not in n.name+n.text for n in desktop.nodes()),
                 "The target provider failure leaked into another session")
        desktop.select(text_only)
        desktop.draft(fixture["text"], image["name"])
        _require(any(unsupported_error in n.name+n.text for n in desktop.nodes()),
                 "The text-only session lost its own failure reason")
        desktop.select(vision)
        desktop.draft(fixture["text"], image["name"])
        # Replace only the image through the real controls. The text stays in the
        # recovered draft; synthesizing Unicode keypresses is not a file operation.
        desktop.click("移除附件 " + image["name"])
        desktop.draft(fixture["text"])
        desktop.add_file(missing_file)
        desktop.draft(fixture["text"], missing_file.name)
        remove_owned(missing_file)
        desktop.click("预览草稿附件：" + missing_file.name)
        missing_preview_error = desktop.visible_error(
            r"无法|不可用|不存在|缺失|找不到|读取.*失败|(?:file|original|resource)\b.*(?:missing|unavailable|not found)")
        desktop.click("关闭预览")
        desktop.draft(fixture["text"], missing_file.name)
        desktop.send()
        missing_error = desktop.visible_error(
            r"无法|不可用|不存在|缺失|找不到|读取.*失败|(?:file|original|resource)\b.*(?:missing|unavailable|not found)",
            contains=missing_file.name)
        desktop.draft(fixture["text"], missing_file.name)
        desktop.screenshot("missing-original-retains-draft")
        checked("missing")
        desktop.evidence.update(xvfb_pid=xvfb_pid, image_sha256=fixture["sha256"],
                                text_sha256=contract["text"]["sha256"],
                                original_name=image["name"], source_removed=True,
                                selected_session=vision["title"], selected_session_id=vision["id"],
                                other_session=other["title"], other_session_id=other["id"],
                                shipping_executable=app.name,
                                unsupported_error=unsupported_error, missing_error=missing_error,
                                missing_preview_error=missing_preview_error,
                                provider_error=provider_error,
                                provider_error_recovery=provider_recovery)
        return desktop.evidence
    except Exception:
        # Only summarize this test-owned process; never retain a private profile, login URL or core.
        if desktop.main:
            try: desktop.main.wait(timeout=0.5)
            except subprocess.TimeoutExpired: pass
            desktop.evidence["exit_at_failure"] = desktop.main.poll()
            log = (desktop.work/"desktop.stderr").read_text(encoding="utf-8",errors="replace")
            log = re.sub(r"(?:https?|wss?)://[^\s]+", "[URL]", log)
            print("Qt stderr:",log[-3200:],flush=True)
        if desktop.main and desktop.main.poll() is None:
            desktop.screenshot("failure-surface")
            desktop.evidence["visible_at_failure"] = [
                {"name":n.name[:180], "text":n.text[:180], "rect":n.rect, "action":"Action" in n.interfaces,"enabled":n.enabled}
                for n in desktop.nodes() if n.name and "token=" not in n.name+n.text and "dsh-auth-" not in n.name+n.text]
        raise
    finally:
        desktop.evidence["last_stage"] = stage
        desktop.close()
        (artifacts / "ui-evidence.json").write_text(
            json.dumps(desktop.evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
