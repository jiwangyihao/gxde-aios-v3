"""Physical F049 consumer; the caller owns the private display, host and receipts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
from urllib.parse import parse_qsl, urlsplit

from PIL import Image, ImageGrab, PngImagePlugin

# The existing private helpers use sibling imports; do not import a test runner.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "attachments"))
from desktop import _CHECKED, _private_environment, _run
from native_portal import Portal, digest
from verify import require
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from window_turn.ui import ReadOnlyAccessibility


_TEXT_NAME = "F049 海棠文本 copper-17"
_ORIGINAL = (
    "  " + _TEXT_NAME + "  \n"
    "第二行：原文只属于会话 A；图片另入会话 B。\n"
    "  keep  two spaces; café / β / 尾部  \n"
    "尾行：尚未发送"
)
_TEXT_EDIT = "A offline edit amber-29: this text stays in its own draft."
_TEXT_EDITED = _ORIGINAL + "\n" + _TEXT_EDIT
_CAPTION_INITIAL = "B image caption cobalt-23: anonymous geometric colors."
_CAPTION_EDIT = "B offline edit violet-47: keep the original PNG, still unsent."
_IMAGE_CAPTION = _CAPTION_INITIAL + "\n" + _CAPTION_EDIT
_CHIP = "预览草稿附件："
_OFFLINE = "当前未连接。你可以继续编辑草稿，恢复连接后手动发送。"
_RESULT = "window.json"


def _private_directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077, "An owned, non-symlink private directory is required")


def _write_private(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _receipt(path, artifacts):
    return {"file": path.relative_to(artifacts).as_posix(),
            "bytes": path.stat().st_size, "sha256": digest(path)}


def _safe_error(error, launch_url):
    value = str(error).replace(launch_url, "[private connection]") if launch_url else str(error)
    for _, secret in parse_qsl(urlsplit(launch_url).query):
        if secret:
            value = value.replace(secret, "[private credential]")
    value = re.sub(r"(?:https?|wss?)://\S+", "[private connection]", value, flags=re.I)
    return re.sub(r"\b(token|cookie|authorization)\s*[=:]\s*\S+",
                  r"\1=[redacted]", value, flags=re.I)[:700]


class _Window(Portal):
    def __init__(self, args, root):
        super().__init__(args, root)
        self.settings_open = False
        self.env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8", LANGUAGE="C")

    def launch(self, launch_url):
        app_env = dict(self.env, LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8",
                       LANGUAGE="zh_CN:zh", GXDE_DSH_LAUNCH_URL=launch_url)
        self.main = sp.Popen([self.app, "--chat"], cwd=self.work, env=app_env,
                             stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.wait("supplied stock desktop executable", lambda:
                  (Path("/proc") / str(self.main.pid) / "exe").resolve() == self.app)
        self.main_window()
        self.find("DSH 已连接", action=True)
        self.find("消息草稿")

    def main_window(self):
        self.xid = super().main_window()
        return self.xid

    def portal(self):
        self.main_window()
        self.click("桌面菜单")
        portal = self.wait("visible Portal menu item", lambda: self.menu_item("传送门"))
        x, y, width, height = portal.rect
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)
        self.xid = self.window(self.main.pid, "传送门 · GXDE AIOS", 12, 32,
                               min(1400, self.screen[0] - 24), min(910, self.screen[1] - 64))
        self.find("添加文本", action=True)
        self.find("本机暂存服务")

    def safe_capture(self):
        require(not self.settings_open, "Connection settings must never be captured")
        for node in self.nodes():
            require(node.name != "引擎连接" and not node.name.startswith("工作台设置"),
                    "Settings are still visible")
            require(not re.search(r"(?:https?|wss?)://|\b(?:token|cookie|authorization)\s*[=:]",
                                  node.name + " " + node.text, re.I),
                    "Refusing a screenshot with connection information")

    def capture(self, key):
        self.safe_capture()
        return super().capture(key)

    def identity(self, session, *, chooser=False):
        name = ("选择草稿目标：" if chooser else "打开会话：") + session["title"]
        node = self.find(name, action=True)
        rows = ReadOnlyAccessibility.descriptions(self.accessibility, self.main.pid, {name})
        descriptions = {row["description"] for row in rows if row["description"]}
        require(len(descriptions) <= 1, "Ambiguous session identity in the private UI")
        observed_id = next(iter(descriptions)).rpartition(" · ")[2] if descriptions else None
        if observed_id is not None:
            require(observed_id == session["id"], "Visible session ID differs from the registered host ID")
        # Some Qt bridges omit Description. Distinct titles are independently
        # registered by the real host, not inferred from whichever draft appears.
        return {"sessionId": session["id"], "observedSessionId": observed_id,
                "observedTitle": node.name.split("：", 1)[1], "control": node.name, "rect": node.rect,
                "identitySource": "AT-SPI Accessible.Description" if observed_id is not None
                else "visible title + independently registered unique host title/ID"}

    def selected_identity(self, session):
        heading = "当前会话：" + session["title"]
        self.wait("one selected session heading", lambda:
                  [node.name for node in self.nodes() if node.name.startswith("当前会话：")] == [heading])
        identity = self.identity(session)
        identity["selectedHeading"] = heading
        return identity

    def select_one(self, name):
        selectors = [node for node in self.nodes() if node.name.startswith("选择 ")
                     and "Action" in node.interfaces]
        require(len(selectors) == 2 and {node.name[3:] for node in selectors} == {_TEXT_NAME, "original.png"},
                "Expected exactly two independent service-backed Portal items")
        for node in selectors:
            if bool(node.states & _CHECKED) != (node.name == "选择 " + name):
                self.click(node.name)
        self.wait("exactly one selected Portal item", lambda: self.checked() == {name})
        return {"rows": [node.name[3:] for node in selectors], "selected": sorted(self.checked())}

    def open_settings(self, connected):
        self.main_window()
        self.settings_open = True
        self.click("DSH 已连接" if connected else "连接 DSH")
        self.click("引擎连接")
        self.find("连接")

    def close_settings(self):
        self.key("Escape")
        self.absent("引擎连接")
        self.settings_open = False

    def reconnect(self, launch_url):
        self.open_settings(False)
        # Password TextFields need not expose a Text node. Locate the real field
        # between its public instruction and buttons, as in the private W1 actor.
        hint = self.find("启动 dsh web 后，在这里粘贴它输出的完整启动链接。凭据只保存在内存中。")
        button = self.find("连接")
        x, y, width, height = hint.rect
        require(button.rect[1] > y + height, "No visible launch field between its labels")
        field_point = (x + width // 2, (y + height + button.rect[1]) // 2)
        _run("xdotool", "mousemove", *field_point, "click", 1)
        self.key("ctrl+a")
        # XTest keyboard input from stdin: no URL in argv, a file, the clipboard,
        # a command transcript, accessibility output, or the returned evidence.
        typed = sp.run(["xdotool", "type", "--clearmodifiers", "--delay", "1", "--file", "-"],
                       input=launch_url.encode("utf-8"), env=self.env,
                       stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=15)
        require(typed.returncode == 0, "Private connection keyboard input failed")
        clicked = self.click("连接")
        self.find("断开", action=True)
        self.close_settings()
        self.find("DSH 已连接", action=True)
        return {"control": clicked.name, "rect": clicked.rect, "sameHostCredential": True,
                "input": "private XTest keyboard via stdin", "credentialClipboardUsed": False,
                "settingsCaptured": False, "desktopPid": self.main.pid}

    def append_line(self, line):
        self.click("消息草稿", action=False)
        self.key("ctrl+End")
        self.key("Return")
        _run("xdotool", "type", "--clearmodifiers", "--delay", 1, "--", line)

    def clear_clipboard(self):
        sp.run([self.source, "--clear-clipboard"], env=self.env, check=True,
               stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=3)
        require(not sp.check_output([self.source, "--read-clipboard"], env=self.env,
                                    stderr=sp.DEVNULL, timeout=3), "Private clipboard was not cleared")

    def image_preview(self, key, *, draft):
        self.click((_CHIP if draft else "预览 ") + "original.png")
        self.find("草稿附件预览" if draft else "暂存内容预览")
        self.local_notice()
        node = self.find("原图预览：original.png")
        self.safe_capture()
        with Image.open(self.fixture["png"]) as image:
            original = image.convert("RGBA")
        width, height = original.size
        pixels = list(original.getdata())
        x, y, box_width, box_height = node.rect
        scale = min(box_width / width, box_height / height)
        require(width * scale >= 40 and height * scale >= 30, "Original preview is not visibly rendered")
        left, top = (box_width - width * scale) / 2, (box_height - height * scale) / 2
        points = [(round(left + (column + 0.5) * scale), round(top + (row + 0.5) * scale))
                  for row in range(height) for column in range(width)]
        transparent = [index for index, pixel in enumerate(pixels) if pixel[3] == 0]
        _run("xdotool", "mousemove", self.screen[0] - 5, self.screen[1] - 5)

        def rendered():
            with ImageGrab.grab(bbox=(x, y, x + box_width, y + box_height),
                                xdisplay=os.environ["DISPLAY"]) as captured:
                shot = captured.convert("RGB")
            actual = [shot.getpixel(point) for point in points]
            backgrounds = set()
            for index in transparent:
                cx, cy = points[index]
                for dx in (-0.2, 0, 0.2):
                    for dy in (-0.2, 0, 0.2):
                        color = shot.getpixel((round(cx + dx * scale), round(cy + dy * scale)))
                        if max(color) - min(color) <= 3:
                            backgrounds.add(color)
            if not backgrounds:
                return None
            errors = [min(max(abs(found[channel] - round(pixel[channel] * pixel[3] / 255
                         + backing[channel] * (255 - pixel[3]) / 255)) for channel in range(3))
                         for backing in backgrounds) for pixel, found in zip(pixels, actual)]
            return (shot, actual, errors) if max(errors) <= 24 and sum(errors) / len(errors) <= 12 else None

        shot, actual, errors = self.wait("original PNG colors and alpha holes rendered", rendered)
        path = self.artifacts / "observations" / (key + ".png")
        shot.save(path)
        shot.close()
        original.close()
        proof = {"control": node.name, "rect": node.rect, "screen": _receipt(path, self.artifacts),
                 "sourceRgba": pixels, "screenRgb": actual, "sampleCount": len(pixels),
                 "maximumChannelError": max(errors), "notice": "仅在本机预览，不上传、不发送，也不执行模型处理。"}
        self.click("关闭预览")
        self.absent("关闭预览")
        return proof


def exercise(args, root, ready, checkpoint):
    """Run against ready['launchUrl']; checkpoint(label, expected=...) owns traffic proof.

    No host is started here. All interaction is private XTest; AT-SPI only reads.
    Settings logout removes the visible selected session, so offline observations
    explicitly record that absence and correlate the edit through reconnection.
    """
    root, artifacts = Path(root), Path(args.artifacts)
    _private_directory(root)
    artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private_directory(artifacts)
    require(not (artifacts / _RESULT).exists(), "Fresh UI evidence paths are required")
    old_umask = os.umask(0o077)
    ui = None
    launch_url = ""
    result = {"feature": "F049", "status": "incomplete", "entry": "--chat → 传送门 → 问问小埃同学",
              "input": "private XTest mouse/keyboard; synthetic clipboard only",
              "observation": "read-only AT-SPI and private window pixels",
              "stages": {}, "bindings": {}, "readbacks": {"target": {}, "other": {}},
              "checkpoints": {}, "explicitSendClicks": 0, "sends": []}

    def active(label):
        result["activeStage"] = label

    def checking(label, expected="zero"):
        active(label)
        checkpoint(label, expected=expected)
        result["checkpoints"][label] = {"expected": expected}

    def observe(key, owner, text, image=False, *, connected=True, prior=None, screen=False):
        active(key)
        session = sessions[owner]
        if connected:
            ui.find("DSH 已连接", action=True)
            identity = ui.selected_identity(session)
        else:
            ui.find("连接 DSH", action=True)
            ui.find(_OFFLINE)
            require(prior is not None, "Offline readback requires the preceding online binding")
            require(not any(n.name.startswith("当前会话：") for n in ui.nodes()),
                    "Logout unexpectedly retained an active session heading")
            identity = {"observedSessionId": None, "observedTitle": None,
                        "identitySource": "no session identity visible while logged out",
                        "previousOnlineBinding": prior, "reconnectOwner": owner}
        wanted = [_CHIP + "original.png"] if image else []

        def exact():
            nodes = ui.nodes()
            editors = [n for n in nodes if n.name == "消息草稿"]
            chips = [n for n in nodes if n.name.startswith(_CHIP)]
            require(len(editors) <= 1, "Multiple visible draft editors")
            if len(editors) == 1 and editors[0].text.replace("\u2029", "\n") == text and [n.name for n in chips] == wanted:
                return editors[0], chips
            return None

        editor, chips = ui.wait("exact session-local text and attachment readback: " + key, exact)
        require(editor.enabled, "The draft editor is not physically editable")
        copied = ui.copy_text("消息草稿") if text else ""
        require(copied == text, "Physical copy differs from the complete expected draft")
        ui.clear_clipboard()
        if not connected:
            require(not any(n.enabled and "Action" in n.interfaces and n.name in
                            ("发送", "创建会话", "加入队列", "发送中…") for n in ui.nodes()),
                    "Disconnected draft exposes an enabled submission control")
        path = artifacts / "observations" / (key + ".txt")
        _write_private(path, copied.encode("utf-8"))
        record = {"connected": connected, "identity": identity,
                  "editor": {"control": editor.name, "rect": editor.rect, "enabled": editor.enabled},
                  "text": _receipt(path, artifacts), "attachments": [
                      {"control": n.name, "name": n.name[len(_CHIP):], "rect": n.rect} for n in chips]}
        if screen:
            record["screen"] = ui.capture(key)
        result["readbacks"][owner][key] = record
        return record

    def transfer(owner, name):
        active(owner + "-factory-selection")
        selection = ui.select_one(name)
        checking(owner + "-before-factory")
        _run("xdotool", "windowsize", "--sync", ui.xid, 368, min(850, ui.screen[1] - 64))
        geometry = dict(line.split("=", 1) for line in _run("xdotool", "getwindowgeometry", "--shell", ui.xid).splitlines())
        require(int(geometry["WIDTH"]) == 368, "Portal did not reach minimum logical width at scale 1")
        title = "问问小埃同学"
        def ask_button():
            buttons = [n for n in ui.accessibility.nodes(ui.main.pid, role="push button")
                       if n.visible and n.enabled and n.name == title and "Action" in n.interfaces]
            require(len(buttons) <= 1, "Ambiguous narrow Portal ask button")
            return buttons[0] if buttons else None
        action = ui.wait("real narrow Portal ask button", ask_button)
        screen = ui.capture(owner + "-narrow-ask")
        x, y, width, height = action.rect
        left, top = screen["rect"][:2]
        require(left <= x and x + width <= left + 369 and top <= y and y + height <= top + int(geometry["HEIGHT"]),
                "Ask button is clipped outside the narrow Portal")
        _run("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)
        ui.main_window()
        ui.find("选择草稿会话")
        candidates = {key: ui.identity(session, chooser=True) for key, session in sessions.items()}
        checking(owner + "-chooser-open")
        chosen = ui.click("选择草稿目标：" + sessions[owner]["title"])
        confirmation = ui.click("加入此会话草稿")
        ui.absent("选择草稿会话")
        binding = ui.selected_identity(sessions[owner])
        result["bindings"][owner] = {"item": name, "selection": selection,
            "factory": {"control": action.name, "role": "push button", "rect": action.rect,
                        "clientWidth": int(geometry["WIDTH"]), "screen": screen}, "candidates": candidates,
            "choice": {"control": chosen.name, "rect": chosen.rect},
            "confirmation": {"control": confirmation.name, "rect": confirmation.rect}, "selected": binding}
        return binding

    def offline_cycle(owner, before, edit, after, image=False):
        ui.select(sessions[owner])
        bound = observe(owner + "-before-disconnect", owner, before, image)["identity"]
        checking(owner + "-before-disconnect")
        active(owner + "-settings-disconnect")
        ui.open_settings(True)
        clicked = ui.click("断开")
        ui.wait("logout disconnect button disabled", lambda: not ui.find("断开").enabled)
        ui.close_settings()
        result["stages"][owner + "-disconnect"] = {"control": clicked.name, "rect": clicked.rect,
            "settingsCaptured": False, "desktopPid": ui.main.pid, "precedingBinding": bound}
        observe(owner + "-offline-original", owner, before, image, connected=False, prior=bound)
        checking(owner + "-disconnected-zero")
        active(owner + "-physical-offline-edit")
        ui.append_line(edit)
        observe(owner + "-offline-edited", owner, after, image, connected=False, prior=bound, screen=True)
        checking(owner + "-offline-edited-zero")
        if image:
            result["stages"][owner + "-offline-preview"] = ui.image_preview(owner + "-offline-preview", draft=True)
            checking(owner + "-offline-preview-zero")
        active(owner + "-settings-reconnect")
        result["stages"][owner + "-reconnect"] = ui.reconnect(launch_url)
        checking(owner + "-reconnected-zero")
        ui.select(sessions[owner])
        observe(owner + "-online-restored", owner, after, image, screen=True)
        ui.empty_transcript()
        checking(owner + "-restored-zero")

    def send(owner, text, image, expected):
        ui.select(sessions[owner])
        before = observe(owner + "-final-presend", owner, text, image, screen=True)
        checking(owner + "-before-explicit-send", "zero" if owner == "target" else "text-sent")
        active(owner + "-explicit-send")
        clicked = ui.click("发送")  # No automatic retry or keyboard submission.
        result["explicitSendClicks"] += 1
        result["sends"].append({"ordinal": result["explicitSendClicks"], "control": clicked.name,
            "rect": clicked.rect, "selected": before["identity"], "text": before["text"],
            "attachments": [item["name"] for item in before["attachments"]]})
        checking(owner + "-after-explicit-send", expected)
        active(owner + "-real-model-reply")
        reply = ui.reply()
        require(ready["reply"] in reply, "The real model reply is not visible")
        result["stages"][owner + "-reply"] = {"observedReplySha256": hashlib.sha256(reply.encode()).hexdigest(),
                                               "containsRegisteredReply": True}
        observe(owner + "-after-send-cleared", owner, "")
        checking(owner + "-after-model-reply", expected)

    try:
        xvfb_pid = _private_environment(root)
        launch_url = ready["launchUrl"]
        address = urlsplit(launch_url)
        require(address.scheme == "http" and address.hostname in ("127.0.0.1", "::1"),
                "Only the supplied private native host is permitted")
        sessions = {key: {"id": ready[key + "SessionId"], "title": ready["titles"][key]}
                    for key in ("target", "other")}
        require(all(s["id"] and s["title"] for s in sessions.values())
                and len({s["id"] for s in sessions.values()}) == 2
                and len(set(ready["titles"].values())) == len(ready["titles"]),
                "Two distinct sessions and independently unique registered titles are required")
        result["sessions"] = sessions
        samples, observations = artifacts / "samples", artifacts / "observations"
        samples.mkdir(mode=0o700)
        observations.mkdir(mode=0o700)
        for name, text in (("original.txt", _ORIGINAL), ("text-edited.txt", _TEXT_EDITED),
                           ("image-caption.txt", _IMAGE_CAPTION)):
            _write_private(samples / name, text.encode("utf-8"))
        image_path = samples / "original.png"
        with Image.new("RGBA", (8, 6)) as image:
            palette = [(0, 0, 0, 0), (231, 36, 57, 255), (18, 170, 74, 255), (35, 79, 228, 255),
                       (246, 146, 32, 255), (137, 38, 189, 128), (21, 190, 211, 255), (0, 0, 0, 0),
                       (247, 218, 49, 255), (122, 24, 73, 255), (77, 88, 99, 128), (0, 0, 0, 0)]
            image.putdata([palette[(column + 3 * row + row // 2) % len(palette)]
                           for row in range(6) for column in range(8)])
            metadata = PngImagePlugin.PngInfo()
            metadata.add_text("Fixture", "F049 anonymous original PNG / cobalt-23 / no personal metadata")
            with image_path.open("xb") as stream:
                image.save(stream, format="PNG", pnginfo=metadata, compress_level=1)
                stream.flush()
                os.fsync(stream.fileno())
        result["samples"] = {path.name: _receipt(path, artifacts)
                             for path in (samples / "original.txt", samples / "text-edited.txt",
                                          samples / "image-caption.txt", image_path)}
        checking("before-ui-launch")
        ui = _Window(args, root)
        ui.fixture = {"png": image_path, "text": _ORIGINAL, "mime": "image/png"}
        ui.host = {"replyText": ready["reply"]}
        active("stock-chat-launch")
        ui.launch(launch_url)
        result["physicalUI"] = {"desktopPid": ui.main.pid, "chatXid": ui.xid,
                                "desktopSha256": digest(ui.app), "sourceSha256": digest(ui.source),
                                "privateXvfbPid": xvfb_pid, "locale": "zh_CN.UTF-8"}
        for owner in ("target", "other"):
            ui.select(sessions[owner])
            observe(owner + "-initial-empty", owner, "")
            ui.empty_transcript()
        checking("both-initially-empty")
        active("stage-separate-service-items")
        ui.portal()
        result["physicalUI"]["portalXid"] = ui.xid
        ui.stage_text(_ORIGINAL, _TEXT_NAME)
        checking("portal-text-staged")
        ui.stage_file(image_path)
        ui.find("本机暂存服务")
        result["stages"]["service-items"] = {"serviceStatus": "本机暂存服务",
            "rows": [_TEXT_NAME, image_path.name], "screen": ui.capture("service-items")}
        checking("portal-image-staged")
        active("staged-original-text-preview")
        ui.click("预览 " + _TEXT_NAME)
        ui.find("暂存内容预览")
        ui.local_notice()
        copied = ui.copy_text("原始文本")
        require(copied == _ORIGINAL, "Service-backed original text changed whitespace or Unicode")
        original_readback = observations / "portal-original-text.txt"
        _write_private(original_readback, copied.encode("utf-8"))
        ui.clear_clipboard()
        ui.click("关闭预览")
        ui.absent("关闭预览")
        result["stages"]["portal-original-text"] = _receipt(original_readback, artifacts)
        result["stages"]["portal-original-image"] = ui.image_preview("portal-original-image", draft=False)
        checking("portal-originals-previewed")
        transfer("target", _TEXT_NAME)
        observe("target-text-only", "target", _ORIGINAL, screen=True)
        ui.empty_transcript()
        checking("text-draft-zero")
        ui.select(sessions["other"])
        observe("other-after-text-empty", "other", "")
        ui.select(sessions["target"])
        observe("target-before-image-chooser", "target", _ORIGINAL)
        checking("image-chooser-starts-on-text-session")
        ui.portal()
        transfer("other", image_path.name)
        observe("other-image-only", "other", "", True, screen=True)
        ui.empty_transcript()
        result["stages"]["other-draft-preview"] = ui.image_preview("other-draft-preview", draft=True)
        checking("image-draft-zero")
        ui.click("消息草稿", action=False)
        _run("xdotool", "type", "--clearmodifiers", "--delay", 1, "--", _CAPTION_INITIAL)
        observe("other-local-caption", "other", _CAPTION_INITIAL, True)
        checking("image-caption-local-zero")
        offline_cycle("target", _ORIGINAL, _TEXT_EDIT, _TEXT_EDITED)
        ui.select(sessions["other"])
        observe("other-after-target-reconnect", "other", _CAPTION_INITIAL, True)
        checking("other-uncontaminated-after-target-reconnect")
        offline_cycle("other", _CAPTION_INITIAL, _CAPTION_EDIT, _IMAGE_CAPTION, image=True)
        for owner, text, image in (("target", _TEXT_EDITED, False), ("other", _IMAGE_CAPTION, True),
                                   ("target", _TEXT_EDITED, False), ("other", _IMAGE_CAPTION, True)):
            ui.select(sessions[owner])
            key = owner + "-independent-return-" + str(len(result["readbacks"][owner]))
            observe(key, owner, text, image)
            ui.empty_transcript()
            checking(key)
        result["stages"]["other-restored-preview"] = ui.image_preview("other-restored-preview", draft=True)
        checking("both-restored-before-positive-controls")
        require(all(digest(artifacts / item["file"]) == item["sha256"]
                    for item in result["samples"].values()), "Expected original/send samples changed")
        send("target", _TEXT_EDITED, False, "text-sent")
        send("other", _IMAGE_CAPTION, True, "both-sent")
        require(result["explicitSendClicks"] == 2, "Exactly two separate physical Send clicks are required")
        ui.select(sessions["target"])
        observe("target-final-uncontaminated", "target", "")
        checking("final-no-duplicate-deliveries", "both-sent")
        result["status"] = "passed"
        active("complete")
        return result
    except Exception as error:
        result["status"] = "failed"
        result["error"] = {"type": type(error).__name__, "message": _safe_error(error, launch_url)}
        # Do not take failure screenshots: a login/error surface may contain a URL.
        raise AssertionError("F049 private UI failed at " + result.get("activeStage", "setup")
                             + "; see " + _RESULT) from None
    finally:
        try:
            if ui is not None:
                result["windows"] = ui.evidence["windows"]
                ui.close()
        finally:
            try:
                _write_private(artifacts / _RESULT,
                               (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            finally:
                os.umask(old_umask)
