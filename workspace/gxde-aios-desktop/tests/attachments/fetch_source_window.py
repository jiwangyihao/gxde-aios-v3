#!/usr/bin/env python3
"""Physically inspect native web_fetch results on an isolated Chinese Qt desktop.

The outer process never connects to a display or a bus. Supply an empty artifacts
folder; run.exit is the original namespace-child return code, including on failure.
Host receipts are independent evidence, never a substitute for copied Result text.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import parse_qsl, quote, unquote, urlsplit

sys.dont_write_bytecode = True
from desktop import _ACCESSIBLE, _Desktop, _Node, _VISIBLE, _private_environment
from verify import boot_display, line, require, stop


NAMESPACES = ("user", "net", "mnt")
EXPAND = "查看工具输入与结果"
COLLAPSE = "收起工具输入与结果"
TEXT = "org.a11y.atspi.Text"


def command(*args, timeout=4, env=None):
    return sp.check_output([str(arg) for arg in args], env=env, stderr=sp.DEVNULL,
                           timeout=timeout)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def normalized(text):
    # Qt's accessibility text uses paragraph separators for TextEdit newlines.
    return text.replace("\u2029", "\n").replace("\r\n", "\n")


class PrivateText:
    def __init__(self):
        self.secrets = set()

    def connection(self, value):
        parsed = urlsplit(value)
        self.secrets.update((value, parsed.scheme + "://" + parsed.netloc))
        for part in (parsed.query, parsed.fragment):
            if part:
                self.secrets.add(part)
                for _, secret in parse_qsl(part, keep_blank_values=True):
                    if secret:
                        self.secrets.add(secret)
        for secret in tuple(self.secrets):
            self.secrets.update((unquote(secret), quote(secret, safe=""),
                                 json.dumps(secret, ensure_ascii=False)[1:-1]))
        self.secrets.discard("")

    def scrub(self, value):
        for secret in sorted(self.secrets, key=len, reverse=True):
            value = value.replace(secret, "[private connection]")
        value = re.sub(r"(?i)\b(?:token|authorization|cookie|password|credential)\s*[=:]\s*[^\s,;]+",
                       "[private credential]", value)
        return re.sub(r"(?i)(?:https?|wss?)://[^\s<>\"']*[?#][^\s<>\"']*",
                      "[private connection URL]", value)

    def public(self, value):
        require(self.scrub(value) == value, "Credential-bearing evidence was withheld")
        return value


class Journal:
    def __init__(self, directory):
        self.directory = directory
        self.private = PrivateText()
        self.data = {"feature": "F100", "scenario": "native-fetch-source-window",
                     "status": "running", "phase": "private-launcher", "cases": {}}
        path = directory / "result.json"
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))

    def save(self):
        text = json.dumps(self.data, ensure_ascii=False, indent=2) + "\n"
        temporary = self.directory / ".result.json.tmp"
        temporary.write_text(self.private.scrub(text), encoding="utf-8")
        temporary.replace(self.directory / "result.json")

    def event(self, event, **fields):
        row = self.private.scrub(json.dumps({"event": event, **fields}, ensure_ascii=False))
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(row + "\n")
        self.save()

    def raw(self, name, text):
        self.private.public(text)
        path = self.directory / name
        path.write_bytes(text.encode("utf-8"))
        return {"file": name, "sha256": digest(path), "bytes": path.stat().st_size}


def identity(process, expected):
    actual = (Path("/proc") / str(process.pid) / "exe").resolve(strict=True)
    require(actual == expected, "Child PID does not identify the supplied executable")
    return {"pid": process.pid, "exe": str(actual), "sha256": digest(actual)}


def owned_url(value):
    parsed = urlsplit(value)
    require(parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port
            and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment,
            "Fetch cases must use credential-free loopback origin/path URLs")
    require(parsed.path.startswith("/"), "Fetch URL needs an explicit path")
    return parsed


def read_plan(private_root, journal):
    path = private_root / "ready.json"
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Host readiness must be an owner-only regular file")
    ready = json.loads(path.read_text(encoding="utf-8"))
    journal.private.connection(ready["launchUrl"])
    launch = urlsplit(ready["launchUrl"])
    require(launch.scheme == "http" and launch.hostname == "127.0.0.1" and launch.port
            and not launch.username and not launch.password, "Native host must be loopback-only")
    cases = ready["cases"]
    require(set(cases) == {"success", "failure"}, "Exactly two native cases are required")
    require(len({case["sessionId"] for case in cases.values()}) == 2
            and len({case["title"] for case in cases.values()}) == 2,
            "Cases require distinct fresh sessions and titles")
    origins = set()
    for name, case in cases.items():
        for key in ("sessionId", "title", "prompt", "requestedUrl", "finalUrl"):
            require(isinstance(case[key], str) and bool(case[key]), "Incomplete native case plan")
            journal.private.public(case[key])
        requested, final = owned_url(case["requestedUrl"]), owned_url(case["finalUrl"])
        require(requested.netloc == final.netloc, "A fetch case must not cross origins")
        require(final.path != requested.path, "Redirect evidence requires a different final path")
        require(case["requestedUrl"] in case["prompt"] and case["finalUrl"] not in case["prompt"],
                "Prompt must explicitly request only the original fetch URL")
        origins.add(requested.netloc)
        if name == "success":
            require(isinstance(case["expectedContent"], str) and 0 < len(case["expectedContent"]) <= 200
                    and case["expectedContent"] not in case["prompt"], "Expected content must be a short independent sentence")
            journal.private.public(case["expectedContent"])
        else:
            require(case["errorCode"] == "WEB_UNSUPPORTED_CONTENT_TYPE", "Wrong native failure case")
        journal.data["cases"][name] = {key: case[key] for key in (
            "sessionId", "title", "prompt", "requestedUrl", "finalUrl")}
        journal.data["cases"][name].update(completed=False, explicitSendClicks=0)
    require(len(origins) == 2 and launch.netloc not in origins,
            "Two content origins must be distinct from each other and the native transport")
    journal.data["contentOrigins"] = sorted("http://" + origin for origin in origins)
    journal.event("private-ready-plan-read", sessions=[case["sessionId"] for case in cases.values()])
    return ready


@dataclass(frozen=True)
class Node(_Node):
    bus: str
    path: str
    parent: tuple[str, str] | None
    role: str
    description: str

    @property
    def key(self):
        return self.bus, self.path

    def receipt(self):
        return {"bus": self.bus, "path": self.path, "parent": self.parent, "role": self.role,
                "name": self.name, "description": self.description, "rect": self.rect,
                "states": self.states, "interfaces": sorted(self.interfaces)}


def union(nodes):
    left = min(n.rect[0] for n in nodes)
    top = min(n.rect[1] for n in nodes)
    right = max(n.rect[0] + n.rect[2] for n in nodes)
    bottom = max(n.rect[1] + n.rect[3] for n in nodes)
    return left, top, right - left, bottom - top


def contains(outer, inner):
    x, y, w, h = outer
    a, b, c, d = inner
    return min(w, h, c, d) > 0 and x <= a and y <= b and a + c <= x + w and b + d <= y + h


class FetchWindow(_Desktop):
    def __init__(self, args, root, ready, journal):
        work = root / "ui"
        work.mkdir(mode=0o700)
        _private_environment(work)
        super().__init__(args.app, args.source, work, {}, ready, args.artifacts)
        self.env.update(LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8")
        self.journal = journal
        self.host_process = None

    def tree(self):
        # Read-only AT-SPI. Keep identities/parents/roles that the generic helper's
        # value-only nodes deliberately omit; never invoke accessibility actions.
        ax = self.accessibility
        root = ax._root(self.main.pid)
        if root is None:
            return []
        pending, seen, result = [(root, None)], set(), []
        while pending:
            (bus, path), parent = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            seen.add((bus, path))
            require(len(seen) < 1000, "Unexpectedly large isolated chat accessibility tree")
            try:
                call = lambda interface, method, *args: ax._call(bus, path, interface, method, *args)
                name = str(call("org.freedesktop.DBus.Properties", "Get", _ACCESSIBLE, "Name"))
                description = str(call("org.freedesktop.DBus.Properties", "Get", _ACCESSIBLE, "Description"))
                role = str(call(_ACCESSIBLE, "GetRoleName"))
                children = call(_ACCESSIBLE, "GetChildren")
                pending.extend(((str(child[0]) or bus, str(child[1])), (bus, path)) for child in reversed(children))
                interfaces = frozenset(str(i).rsplit(".", 1)[-1] for i in call(_ACCESSIBLE, "GetInterfaces"))
                states = sum(int(part) << (32 * i) for i, part in enumerate(call(_ACCESSIBLE, "GetState")))
                rect = tuple(int(v) for v in call("org.a11y.atspi.Component", "GetExtents", ax.dbus.UInt32(0))) if "Component" in interfaces else (0, 0, 0, 0)
                text = ""
                if "Text" in interfaces:
                    count = int(call("org.freedesktop.DBus.Properties", "Get", TEXT, "CharacterCount"))
                    require(count <= 32000, "Unexpectedly large native window text")
                    text = str(call(TEXT, "GetText", ax.dbus.Int32(0), ax.dbus.Int32(count)))
            except ax.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject", "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue
                raise
            result.append(Node(name, text, rect, states, interfaces, bus, path, parent, role, description))
        return result

    def nodes(self, pid=None):
        require(pid is None or pid == self.main.pid, "Only the shipping chat accessibility tree is inspected")
        return [node for node in self.tree() if node.visible]

    def key(self, sequence):
        command("xdotool", "key", "--clearmodifiers", sequence)

    def press_node(self, node):
        require(node.visible, "Physical click needs a visible Qt control")
        x, y, w, h = node.rect
        command("xdotool", "mousemove", x + w // 2, y + h // 2, "click", 1)

    def click(self, name, *, pid=None, action=True):
        node = self.find(name, pid=pid, action=action)
        self.press_node(node)
        return node

    def main_window(self):
        self.xid = self.window(self.main.pid, "GXDE AIOS · 桌面工作台", 12, 24, 1536, 940)
        return self.xid

    def start(self):
        self.main = sp.Popen([self.app, "--chat"], cwd=self.work,
                             env=dict(self.env, GXDE_DSH_LAUNCH_URL=self.host["launchUrl"]),
                             stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.journal.data["desktop"] = identity(self.main, self.app)
        self.main_window()
        self.find("DSH 已连接")
        self.find("消息草稿")
        self.journal.event("shipping-chat-connected", pid=self.main.pid, xid=self.xid, locale="zh_CN.UTF-8")

    def wait(self, description, predicate, timeout=16):
        def live():
            require(self.host_process is None or self.host_process.poll() is None,
                    "Native fetch host exited before UI evidence completed")
            return predicate()
        return super().wait(description, live, timeout)

    @staticmethod
    def ancestors(node, by_key):
        ancestors = []
        while node is not None:
            ancestors.append(node)
            node = by_key.get(node.parent)
        return ancestors

    def tool(self, expanded=False):
        tree = self.tree()
        by_key = {node.key: node for node in tree}
        present = [node for node in tree if node.states & _VISIBLE and min(node.rect[2:]) > 0]
        headers = [node for node in present if node.name == "工具 · web_fetch"]
        toggles = [node for node in present if node.name == (COLLAPSE if expanded else EXPAND)
                   and "Action" in node.interfaces]
        require(len(headers) <= 1 and len(toggles) <= 1, "Expected exactly one native web_fetch card")
        if not headers or not toggles:
            return None
        header, toggle = headers[0], toggles[0]
        status = [node for node in present if (node.text or node.name) in ("running", "complete", "error")
                  and abs(node.rect[1] - header.rect[1]) < max(header.rect[3], node.rect[3])
                  and node.rect[0] >= header.rect[0]]
        if len(status) != 1:
            return None
        ancestors = self.ancestors(header, by_key)
        toggle_ancestors = {node.key for node in self.ancestors(toggle, by_key)}
        container = next(node for node in ancestors if node.key in toggle_ancestors)
        panes = [node for node in ancestors if node.role in ("list", "scroll pane")]
        if panes:
            viewport = panes[0].rect
        else:
            # Qt Quick can flatten the ListView out of AT-SPI. Its vertical scrollbar
            # remains beside the message delegates, with exactly the viewport's top and height.
            x, _, width, _ = container.rect
            bars = [node for node in present if node.role == "scroll bar" and node.parent == container.parent
                    and node.rect[3] > node.rect[2] and node.rect[0] >= x + width]
            require(len(bars) == 1, "Cannot identify the transcript scrollbar beside the tool card")
            viewport = (x, bars[0].rect[1], width, bars[0].rect[3])
        result = {"header": header, "toggle": toggle, "status": status[0], "viewport": viewport}
        if not expanded:
            return result
        members = [node for node in present if container.key in {a.key for a in self.ancestors(node, by_key)}]
        labels = {}
        for key, name in (("inputLabel", "输入"), ("resultLabel", "结果")):
            matches = [node for node in members if node.name == name and node.role not in ("text", "entry")]
            if len(matches) != 1:
                return None
            labels[key] = matches[0]
        first, second = labels["inputLabel"], labels["resultLabel"]
        require(toggle.rect[1] < first.rect[1] < second.rect[1], "Tool labels do not form Input then Result")
        copies = [node for node in members if node.name == "复制" and "Action" in node.interfaces
                  and node.rect[1] > second.rect[1]]
        require(bool(copies), "Cannot locate the end of the expanded tool card")
        bottom = min(node.rect[1] for node in copies)
        editors = [node for node in members if node.role in ("text", "entry") and "Text" in node.interfaces
                   and node.name != "消息草稿" and abs(node.rect[0] - first.rect[0]) <= 12]
        inputs = [node for node in editors if first.rect[1] + first.rect[3] <= node.rect[1] < second.rect[1]]
        results = [node for node in editors if second.rect[1] + second.rect[3] <= node.rect[1] < bottom]
        if len(inputs) != 1 or len(results) != 1:
            return None
        require(inputs[0].key != results[0].key, "Input and Result must be different TextAreas")
        result.update(labels, input=inputs[0], result=results[0], container=container)
        return result

    def expose(self, keys):
        for _ in range(24):
            tool = self.wait("expanded native tool fields", lambda: self.tool(True), 5)
            rect = union([tool[key] for key in keys])
            viewport = tool["viewport"]
            require(rect[3] <= viewport[3], "Result region is taller than the visible transcript")
            if contains(viewport, rect) and all(tool[key].visible for key in keys):
                return tool
            x, y, w, h = viewport
            require(w > 50 and h > 50, "Transcript has no usable physical scroll area")
            direction = 4 if rect[1] < y else 5
            command("xdotool", "mousemove", x + w - 30, y + h // 2, "click", direction)
            time.sleep(0.12)
        raise AssertionError("Physical scrolling did not expose the complete tool region")

    def copy_area(self, node):
        command(self.source, "--clear-clipboard", env=self.env)
        require(not command(self.source, "--read-clipboard", env=self.env), "Private clipboard was not cleared")
        self.press_node(node)
        self.key("ctrl+a")
        ax = self.accessibility
        selected = int(ax._call(node.bus, node.path, TEXT, "GetNSelections"))
        require(selected == 1, "Target TextArea did not receive physical Select All")
        bounds = tuple(int(v) for v in ax._call(node.bus, node.path, TEXT, "GetSelection", ax.dbus.Int32(0)))
        count = int(ax._call(node.bus, node.path, "org.freedesktop.DBus.Properties", "Get", TEXT, "CharacterCount"))
        require(bounds == (0, count) and count > 0, "Physical selection does not cover only the target TextArea")
        self.key("ctrl+c")
        value = command(self.source, "--read-clipboard", env=self.env).decode("utf-8")
        self.key("ctrl+Home")
        require(normalized(value) == normalized(node.text), "Copied selection differs from the identified TextArea")
        return value, {"selection": bounds, "characterCount": count, "method": "physical click, Ctrl+A, Ctrl+C; native clipboard reader"}

    def capture(self, name, tool, keys):
        from PIL import ImageGrab
        nodes = [tool[key] for key in keys]
        require(all(node.visible for node in nodes), "Screenshot controls must be showing")
        for node in nodes:
            self.journal.private.public(node.name + "\n" + node.text + "\n" + node.description)
        rect = union(nodes)
        require(contains(tool["viewport"], rect), "Screenshot would include clipped tool text")
        require(int(command("xdotool", "getwindowpid", self.xid)) == self.main.pid
                and int(command("xdotool", "getactivewindow")) == int(self.xid),
                "Screenshot must belong to the active shipping chat window")
        x, y, w, h = rect
        require(contains((0, 0, *self.screen), rect), "Tool screenshot lies outside private display")
        path = self.artifacts / name
        with ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ["DISPLAY"]) as image:
            image.save(path)
        return {"file": name, "sha256": digest(path), "rect": rect, "pid": self.main.pid,
                "xid": self.xid, "nodes": [node.receipt() for node in nodes], "unalteredCrop": True}

    def case(self, name, spec):
        record = self.journal.data["cases"][name]
        self.journal.data["phase"] = name
        self.select(spec)
        self.empty_transcript()
        require(self.find("消息草稿").text == "", "Fresh native session has a nonempty draft")
        self.journal.event("fresh-session-physically-selected", case=name, sessionId=spec["sessionId"])
        prompt_file = self.work / (name + "-prompt.txt")
        prompt_file.write_text(spec["prompt"], encoding="utf-8")
        owner = sp.Popen([self.source, "--offer-text", prompt_file], env=self.env,
                         stdout=sp.PIPE, stderr=sp.DEVNULL)
        try:
            require(line(owner.stdout.fileno(), 5) == "ready", "Clipboard helper did not own the selection")
            record["clipboardProducer"] = identity(owner, self.source)
            self.click("消息草稿", action=False)
            self.key("ctrl+v")
            self.wait("exact physical prompt paste", lambda: normalized(self.find("消息草稿").text) == spec["prompt"])
        finally:
            stop(owner)
            owner.stdout.close()
        self.click("发送")
        record["explicitSendClicks"] = 1
        self.journal.event("real-send-click", case=name)

        def completed():
            tool = self.tool()
            if tool and (tool["status"].text or tool["status"].name) in ("complete", "error"):
                nodes = self.nodes()
                if not any(node.name == "停止" for node in nodes):
                    return tool
            return None

        tool = self.wait("native tool completed in the selected session", completed, 35)
        record["toolStatus"] = tool["status"].text or tool["status"].name
        self.selected(spec)
        versions = [node for node in self.nodes() if node.name == "版本历史"
                    and node.description.startswith(spec["sessionId"] + " · ")]
        require(len(versions) == 1, "Visible user message does not identify the selected native session")
        record["sessionMessage"] = versions[0].receipt()
        require(self.find("消息草稿").text == "", "Sent prompt is still in the composer")
        record["completion"] = {"toolStatus": record["toolStatus"], "stopControlAbsent": True, "draftEmpty": True}
        self.click(EXPAND)
        self.wait("real expanded Input and Result TextAreas", lambda: self.tool(True))
        self.journal.event("tool-details-physically-expanded", case=name)
        copied = {}
        for field, label in (("input", "inputLabel"), ("result", "resultLabel")):
            tool = self.expose((label, field))
            value, selection = self.copy_area(tool[field])
            copied[field] = value
            record[field] = {"node": tool[field].receipt(), "label": tool[label].receipt(),
                             "clipboard": selection, "raw": self.journal.raw(name + "-" + field + ".txt", value),
                             "shown": value}
            self.journal.event("textarea-physically-copied", case=name, field=field)
            tool = self.expose((label, field))
            require(normalized(tool[field].text) == normalized(value), "Tool field changed before screenshot")
            record[field]["screen"] = self.capture(name + "-" + field + ".png", tool, (label, field))
            self.journal.event("visible-tool-region-captured", case=name, field=field)
        tool = self.expose(("header", "status", "toggle"))
        record["statusScreen"] = self.capture(name + "-status.png", tool, ("header", "status", "toggle"))
        self.journal.event("tool-status-captured", case=name)

        arguments = json.loads(copied["input"])
        require(isinstance(arguments, dict) and arguments.get("url") == spec["requestedUrl"],
                "Input TextArea did not show the requested URL")
        require(record["input"]["node"]["path"] != record["result"]["node"]["path"],
                "Result evidence was accidentally copied from Input")
        # ChatMessage.qml displays the native content array with JSON.stringify.
        # Decode only those actual copied text blocks, retaining the exact rendered
        # JSON above. In particular, a displayed \\nSource: must decode to a newline.
        content = json.loads(copied["result"])
        require(isinstance(content, list) and bool(content)
                and all(isinstance(block, dict) and block.get("type") == "text"
                        and isinstance(block.get("text"), str) for block in content),
                "Result TextArea is not the native text-content array")
        payload = "\n".join(block["text"] for block in content)
        record["decodedResult"] = self.journal.raw(name + "-result-content.txt", payload)
        if name == "success":
            require(payload.partition("\n")[0] == "Fetched " + spec["finalUrl"] + " (HTTP 200)",
                    "Success Result must identify the exact final response URL and status")
            require(record["toolStatus"] == "complete" and payload.endswith("\n\n" + spec["expectedContent"]),
                    "Success Result lacks native success status or the fetched sentence")
        else:
            require(record["toolStatus"] == "error", "Failure card does not indicate an actual native tool error")
            require("unsupported content type" in payload.lower(), "Failure Result lacks the native content-type reason")
            require(re.search(r"\nSource: " + re.escape(spec["finalUrl"]) + r"(?:\n|$)", payload) is not None,
                    "Failure Result lacks a new Source line naming the final response path")
            require(not re.search(r"(?i)<(?:!doctype|html|body)\b", payload), "Failure Result contains an HTML payload")
        record["completed"] = True
        record["assertions"] = {"inputRequestedUrl": True, "independentResultFinalUrl": True,
                                "nativeStatus": True, "successContent" if name == "success" else "failureReasonAndSourceLine": True}
        self.journal.event("visible-case-passed", case=name, sessionId=spec["sessionId"])


def host_ready(process):
    deadline = time.monotonic() + 30
    data = bytearray()
    while not data.endswith(b"\n"):
        require(select.select([process.stdout], [], [], max(0, deadline - time.monotonic()))[0],
                "Native fetch host readiness timed out")
        byte = os.read(process.stdout.fileno(), 1)
        require(byte and len(data) < 1024, "Native fetch host closed or emitted invalid readiness")
        data.extend(byte)
    require(bytes(data) == b"F100_HOST_READY\n", "Native fetch host did not emit its token-free readiness marker")
    return bytes(data)


def finish_host(process, prefix, journal):
    process.stdin.close()
    process.stdin = None
    try:
        rest, _ = process.communicate(timeout=8)
    except sp.TimeoutExpired:
        stop(process)
        rest, _ = process.communicate(timeout=2)
        journal.data["host"]["shutdownTimedOut"] = True
    journal.data["host"]["exitCode"] = process.returncode
    (journal.directory / "host" / "run.exit").write_text(str(process.returncode) + "\n", encoding="ascii")
    # Unrelated output is suppressed, not archived. Even a broken host must never
    # get to persist a token by printing it before ready.json can be inspected.
    raw = prefix + rest
    if raw == b"F100_HOST_READY\n":
        (journal.directory / "host" / "stdout.txt").write_bytes(raw)
        journal.data["host"]["stdoutContract"] = True
    else:
        journal.data["host"]["stdoutContract"] = False
    journal.event("native-host-stdin-closed", exitCode=process.returncode)


def namespace_identity(root):
    require(root.is_dir() and root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0,
            "Worker private root is not owner-only")
    result = {}
    for name in NAMESPACES:
        current = os.readlink("/proc/self/ns/" + name)
        outer = os.environ["F100_OUTER_" + name.upper()]
        require(current != outer, "Refusing inherited " + name + " namespace")
        result[name] = {"outer": outer, "private": current}
    require(not any(key in os.environ for key in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "AT_SPI_BUS_ADDRESS", "GXDE_DSH_LAUNCH_URL")),
            "Worker inherited a display or native connection")
    for key in ("HOME", "USERPROFILE", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        require(Path(os.environ[key]).resolve().parent == root, "Worker inherited a user data directory")
    return result


def worker(args, root, journal):
    journal.data["isolation"] = namespace_identity(root)
    links = json.loads(command("ip", "-j", "link", "show"))
    require({entry["ifname"] for entry in links} == {"lo"}, "Network namespace is not loopback-only")
    require(os.environ["DBUS_SESSION_BUS_ADDRESS"].startswith("unix:")
            and "/run/user/" not in os.environ["DBUS_SESSION_BUS_ADDRESS"], "Session bus is not private")
    journal.data["isolation"].update(interfaces=["lo"], x11SocketMount="private tmpfs", inheritedUserEnvironment=False)
    journal.data["phase"] = "private-display"
    journal.event("isolation-attested")
    with ExitStack() as stack:
        boot_display(stack, root, isolated_socket_dir=True)
        journal.data["display"] = {"pid": int(os.environ["GXDE_ATTACHMENT_XVFB_PID"]),
                                   "exe": str((Path("/proc") / os.environ["GXDE_ATTACHMENT_XVFB_PID"] / "exe").resolve()),
                                   "display": os.environ["DISPLAY"], "isolatedSocketDirectory": True}
        version = command(args.node, "--version").decode("ascii").strip()
        require(re.fullmatch(r"v24\.\d+\.\d+", version), "The host requires the supplied pinned Node 24 executable")
        private_host = root / "native-host"
        private_host.mkdir(mode=0o700)
        output = args.artifacts / "host" / "receipt.json"
        process = sp.Popen([args.node, args.host, private_host, output], cwd=root,
                           stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
        journal.data["host"] = {**identity(process, args.node), "nodeVersion": version,
                                "module": str(args.host), "moduleSha256": digest(args.host),
                                "rawReceipt": "host/receipt.json"}
        prefix = b""
        try:
            journal.data["phase"] = "native-host"
            journal.event("native-host-started")
            prefix = host_ready(process)
            ready = read_plan(private_host, journal)
            ui = FetchWindow(args, root, ready, journal)
            try:
                ui.host_process = process
                ui.start()
                for name in ("success", "failure"):
                    ui.case(name, ready["cases"][name])
            finally:
                ui.close()
        finally:
            finish_host(process, prefix, journal)
        require(process.returncode == 0 and not journal.data["host"].get("shutdownTimedOut")
                and journal.data["host"]["stdoutContract"], "Native host completion or shutdown contract failed")
        require(output.is_file(), "Native host did not retain its independent receipt")
    journal.data.update(status="passed", phase="complete")
    journal.event("visible-window-acceptance-passed")


def prepare_namespaces(root, journal):
    journal.data["isolation"] = namespace_identity(root)
    require("DBUS_SESSION_BUS_ADDRESS" not in os.environ, "Refusing an inherited session bus")
    socket_dir = Path("/tmp/.X11-unix")
    require(socket_dir.is_dir() and not socket_dir.is_symlink(), "Private X11 socket mount point is unavailable")
    command("mount", "-t", "tmpfs", "-o", "mode=1777,nosuid,nodev,noexec,size=1m", "tmpfs", socket_dir)
    require(any(row.split()[4] == str(socket_dir) and " - tmpfs " in row
                for row in Path("/proc/self/mountinfo").read_text().splitlines()), "X11 sockets were not privately mounted")
    require({entry["ifname"] for entry in json.loads(command("ip", "-j", "link", "show"))} == {"lo"},
            "Fresh network namespace has non-loopback interfaces")
    command("ip", "link", "set", "lo", "up")
    journal.event("private-namespaces-prepared")
    os.environ["F100_STAGE"] = "ui"
    os.execvp("dbus-run-session", ["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                                   *arguments(journal.args)])


def arguments(args):
    return [value for key in ("app", "source", "node", "host", "artifacts")
            for value in ("--" + key, str(getattr(args, key)))]


def outer(args, journal):
    # Qt puts its single-instance Unix socket under this root; nested caller TMPDIRs can exceed sun_path.
    with tempfile.TemporaryDirectory(prefix="f100-", dir="/tmp") as temporary:
        root = Path(temporary)
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
               "F100_STAGE": "net", "F100_PRIVATE_ROOT": str(root), "PYTHONDONTWRITEBYTECODE": "1",
               "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_QUICK_CONTROLS_STYLE": "Fusion",
               "CI": "1", "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true"}
        for key, sub in (("HOME", "home"), ("USERPROFILE", "home"), ("TMPDIR", "tmp"),
                         ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                         ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "runtime")):
            (root / sub).mkdir(mode=0o700, exist_ok=True)
            env[key] = str(root / sub)
        for name in NAMESPACES:
            env["F100_OUTER_" + name.upper()] = os.readlink("/proc/self/ns/" + name)
        argv = ["unshare", "--user", "--map-root-user", "--net", "--mount", "--propagation", "private",
                sys.executable, str(Path(__file__).resolve()), *arguments(args)]
        process = sp.Popen(argv, cwd=root, env=env, stdout=sp.DEVNULL, stderr=sp.PIPE, start_new_session=True)
        timed_out = False
        try:
            _, stderr = process.communicate(timeout=180)
        except sp.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGTERM)
            try:
                _, stderr = process.communicate(timeout=3)
            except sp.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                _, stderr = process.communicate(timeout=3)
        # Do not replace the real exit code with an assertion/postprocessing code.
        (args.artifacts / "run.exit").write_text(str(process.returncode) + "\n", encoding="ascii")
        current = Journal(args.artifacts)
        current.data["namespaceChildExitCode"] = process.returncode
        current.data["outerTimedOut"] = timed_out
        if timed_out or process.returncode != 0 or current.data["status"] != "passed":
            if current.data["status"] == "running":
                current.data.update(status="gap", error={"type": "PrivateLauncherFailure",
                                   "message": "Private worker did not finish; no outside-network or display fallback was attempted"})
            if stderr and current.data["phase"] == "private-launcher":
                current.data["launcherError"] = current.private.scrub(stderr.decode("utf-8", "replace"))[:1200]
            current.save()
            return 1
        current.save()
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("app", "source", "node", "host", "artifacts"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    for key in ("app", "source", "node", "host"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    stage = os.environ.get("F100_STAGE")
    if not stage:
        args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
        args.artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=args.artifacts))
        print("F100 window artifacts:", args.artifacts, flush=True)
        (args.artifacts / "host").mkdir(mode=0o700)
    journal = Journal(args.artifacts)
    journal.args = args
    journal.save()
    try:
        if stage:
            # Suppress Xvfb, D-Bus and framework logs. Controlled host stdout has
            # its own pipe; exceptions below are persisted only after scrubbing.
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), 1)
                os.dup2(sink.fileno(), 2)
            root = Path(os.environ["F100_PRIVATE_ROOT"]).resolve(strict=True)
            if stage == "net":
                prepare_namespaces(root, journal)
            require(stage == "ui", "Unknown private worker stage")
            def expired(_signal, _frame):
                raise TimeoutError("Isolated window acceptance exceeded its 150-second deadline")
            signal.signal(signal.SIGALRM, expired)
            signal.alarm(150)
            try:
                worker(args, root, journal)
            finally:
                signal.alarm(0)
            return 0
        code = outer(args, journal)
        print(("PASS" if code == 0 else "FAIL/GAP") + ": F100 visible native fetch evidence: " + str(args.artifacts))
        return code
    except Exception as error:
        journal.data["status"] = "gap" if journal.data["phase"] in ("private-launcher", "private-display") else "failed"
        journal.data["error"] = {"type": type(error).__name__, "message": journal.private.scrub(str(error))[:1200]}
        journal.event("acceptance-stopped")
        if not stage:
            print("FAIL/GAP: F100 private window launcher; sanitized details: " + str(args.artifacts / "result.json"))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
