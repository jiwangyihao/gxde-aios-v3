#!/usr/bin/env python3
"""Observe F098's existing final tool cards on an isolated shipping Qt desktop."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

# The sibling's helpers and compiled application are strictly read-only inputs.
sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[3]
DESKTOP = REPO.parent / "gxde-aios-desktop"
NODE = REPO / "node_modules/node/bin/node"
DRIVER = Path(__file__).with_name("file-queue-view-host.mjs")
APP = DESKTOP / "build/gxde-aios-desktop"
TOOL_HEADING = re.compile(r"工具\s*·\s*(\S+)")
OPEN_TOOL, CLOSE_TOOL = "查看工具输入与结果", "收起工具输入与结果"
ACCESSIBLE = "org.a11y.atspi.Accessible"
PROPERTIES = "org.freedesktop.DBus.Properties"


def require(value, reason):
    if not value:
        raise AssertionError(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def private_directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Expected a test-owned, owner-only directory: " + str(path))
    require(path.resolve(strict=True) == path, "Refusing a symlinked private directory")
    return info


def inputs(args):
    for path in (args.home, args.receipt, args.artifacts):
        require(path.is_absolute(), "All three public paths must be absolute")
    owner = private_directory(args.home)
    marker = args.home / ".context-host-owner"
    info = marker.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "The private home needs its original owner-only attestation")
    require(marker.read_text(encoding="utf-8") == f"context-host-v1:{owner.st_dev}:{owner.st_ino}",
            "Refusing a home not attested by contextHome('restartable')")
    for name in ("workspace", "dsh", "agents"):
        private_directory(args.home / name)
        require(not args.artifacts.is_relative_to(args.home / name),
                "Evidence must not be written into notebooks or native session storage")
    require(args.receipt.resolve(strict=True) == args.receipt and args.receipt.is_file(),
            "The receipt must be an existing, nonsymlinked absolute file")
    raw = args.receipt.read_bytes()
    receipt = json.loads(raw)
    require(receipt.get("workspace") == str(args.home / "workspace") and
            isinstance(receipt.get("workspaceId"), str) and receipt["workspaceId"],
            "The F098 receipt does not belong to this private workspace")
    cases = receipt.get("uiCases")
    require(isinstance(cases, list) and len(cases) == 3 and all(isinstance(c, dict) for c in cases),
            "Expected the three durable F098 UI cases, not a prepared desktop verdict")
    require({c.get("kind") for c in cases} == {"winner", "conflict", "denied"}, "Wrong F098 cases")
    for case in cases:
        require(all(isinstance(case.get(k), str) and case[k] for k in
                    ("sessionId", "title", "tool", "status", "callId", "text")), "Incomplete raw tool receipt")
        require(case["tool"] in ("edit", "write"), "Only native edit/write cards are in scope")
        require(case["status"] == ("complete" if case["kind"] == "winner" else "error"),
                "Host outcomes do not distinguish the winner and rejected mutations")
        require(case["kind"] != "conflict" or case["tool"] == "edit", "The conflict must be a stale edit")
        require(case["kind"] != "denied" or case["tool"] == "write", "The denied operation must be a write")
    require(len({c["sessionId"] for c in cases}) == len({c["title"] for c in cases}) == 3,
            "Each fixed final tool result needs its own uniquely titled session")
    return receipt, hashlib.sha256(raw).hexdigest()


def workspace_snapshot(root):
    """Hash only this synthetic workspace, without following notebook symlinks."""
    result = {}
    pending = [root]
    while pending:
        parent = pending.pop()
        for path in parent.iterdir():
            info = path.lstat()
            row = [info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns]
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                row.append(digest(path))
            elif stat.S_ISLNK(info.st_mode):
                row.append(os.readlink(path))
            else:
                raise AssertionError("Unexpected special file in the synthetic workspace")
            result[str(path.relative_to(root))] = row
    return result


def inside(rect, area):
    x, y, w, h = rect
    l, t, r, b = area
    return w > 0 and h > 0 and l <= x < x + w <= r and t <= y < y + h <= b


def bounds(rect):
    x, y, w, h = rect
    return x, y, x + w, y + h


@dataclass
class Element:
    key: tuple[str, str]
    parent: tuple[str, str] | None
    node: object
    description: str
    role: str

    @property
    def value(self):
        return self.node.text or self.node.name


class Tree:
    """Read AT-SPI ancestry as well as text: cached older cards are not this card."""
    def __init__(self, ui):
        from attachments.desktop import _Node
        access = ui.accessibility
        root = access._root(ui.main.pid)
        require(root is not None, "The shipping Qt process has no accessibility tree")
        self.items = {}
        pending = [(root, None)]
        while pending:
            key, parent = pending.pop()
            if key in self.items or key[1].endswith("/null"):
                continue
            require(len(self.items) < 2500, "Unexpectedly large synthetic accessibility tree")
            bus, path = key
            def call(interface, method, *args):
                return access._call(bus, path, interface, method, *args)
            try:
                children = call(ACCESSIBLE, "GetChildren")
                name = str(call(PROPERTIES, "Get", ACCESSIBLE, "Name"))
                description = str(call(PROPERTIES, "Get", ACCESSIBLE, "Description"))
                role = str(call(ACCESSIBLE, "GetRoleName"))
                interfaces = frozenset(str(v).rsplit(".", 1)[-1] for v in call(ACCESSIBLE, "GetInterfaces"))
                states = sum(int(v) << (32 * i) for i, v in enumerate(call(ACCESSIBLE, "GetState")))
                rect, text = (0, 0, 0, 0), ""
                if "Component" in interfaces:
                    rect = tuple(int(v) for v in call("org.a11y.atspi.Component", "GetExtents", access.dbus.UInt32(0)))
                if "Text" in interfaces:
                    count = call(PROPERTIES, "Get", "org.a11y.atspi.Text", "CharacterCount")
                    text = str(call("org.a11y.atspi.Text", "GetText", access.dbus.Int32(0), access.dbus.Int32(int(count))))
            except access.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject", "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue
                raise
            self.items[key] = Element(key, parent, _Node(name, text, rect, states, interfaces), description, role)
            pending.extend(((str(child[0]) or bus, str(child[1])), key) for child in reversed(children))

    def ancestors(self, item):
        while item.parent in self.items:
            item = self.items[item.parent]
            yield item

    def within(self, item, ancestor):
        return item.key == ancestor.key or any(p.key == ancestor.key for p in self.ancestors(item))

    def descendants(self, ancestor):
        return [item for item in self.items.values() if self.within(item, ancestor)]

    def visible(self, area):
        return [item for item in self.items.values() if item.node.visible and inside(item.node.rect, area)]

    def card(self, heading):
        for parent in self.ancestors(heading):
            children = self.descendants(parent)
            tools = [item for item in children if TOOL_HEADING.fullmatch(item.value)]
            if len(tools) == 1 and tools[0].key == heading.key and any(
                    item.value in (OPEN_TOOL, CLOSE_TOOL) for item in children):
                return parent
        raise AssertionError("Cannot unambiguously scope the last tool card in the real accessibility tree")


def click_element(item, area):
    from attachments.desktop import _run
    require(item.node.visible and item.node.enabled and "Action" in item.node.interfaces and inside(item.node.rect, area),
            "Refusing a hidden, clipped or nonactionable control")
    x, y, w, h = item.node.rect
    _run("xdotool", "mousemove", x + w // 2, y + h // 2, "click", 1)


def select_session(ui, case, workspace, area):
    name = "打开会话：" + case["title"]
    def visible_row():
        rows = [v for v in Tree(ui).visible(area) if v.node.name == name and "Action" in v.node.interfaces]
        require(len(rows) <= 1, "The synthetic session title is ambiguous")
        return rows[0] if rows else None
    row = ui.wait("owned session row " + case["kind"], visible_row)
    require(row.description == str(workspace) + " · " + case["sessionId"],
            "The actual sidebar session identity differs from the receipt")
    click_element(row, area)
    ui.find("当前会话：" + case["title"])
    return row.description


def last_card(ui, case, area):
    # Qt exposes each rendered ChatMessage as a panel; its ListView need not be an AT-SPI ancestor.
    # These sessions each contain exactly one mutation, and it is their final tool call.
    def selected():
        tree = Tree(ui)
        visible = tree.visible(area)
        headings = [v for v in visible if TOOL_HEADING.fullmatch(v.value)]
        targets = [v for v in headings if TOOL_HEADING.fullmatch(v.value)[1] == case["tool"]]
        if not targets:
            return None
        require(len(targets) == 1, "Ambiguous visible mutation in the selected session")
        heading = targets[0]
        require(heading.node.rect[1] == max(v.node.rect[1] for v in headings), "Another tool follows the displayed mutation")
        card = tree.card(heading)
        children = tree.descendants(card)
        statuses = [v for v in children if v.value in ("complete", "error") and v.node.visible and inside(v.node.rect, area) and
                    max(v.node.rect[1], heading.node.rect[1]) < min(v.node.rect[1]+v.node.rect[3], heading.node.rect[1]+heading.node.rect[3])]
        toggles = [v for v in children if v.value == OPEN_TOOL and v.node.visible and "Action" in v.node.interfaces]
        titles = [v for v in visible if v.node.name == "当前会话：" + case["title"]]
        if len(statuses) == len(toggles) == len(titles) == 1:
            return card, heading, statuses[0], toggles[0], titles[0]
    return ui.wait("identified final tool card and terminal status", selected)


def crop(ui, rect, area, name):
    from PIL import ImageGrab
    require(inside(rect, area), "Refusing a crop outside the private application/viewport")
    image = ImageGrab.grab(bbox=bounds(rect), xdisplay=os.environ["DISPLAY"]).convert("RGB")
    lo, hi = image.convert("L").getextrema()
    require(hi - lo >= 30, "Accessible text has no actual visible ink in its private-window crop")
    path = ui.artifacts / (name + ".png")
    image.save(path)
    return {"image": path.name, "sha256": digest(path), "rect": list(rect), "contrast": hi - lo}


def decoded_result(displayed, expected):
    if displayed == expected:
        return displayed, "raw"
    try:
        # QText exposes paragraph breaks as U+2029. Decode only the JSON layout;
        # a paragraph separator inside a quoted tool message is original data.
        layout = re.sub(r'"(?:\\.|[^"\\])*"|\u2029', lambda m: '\n' if m[0] == '\u2029' else m[0], displayed)
        value = json.loads(layout)
    except (ValueError, TypeError):
        return displayed, "raw"
    if isinstance(value, str):
        return value, "json-string"
    blocks = value if isinstance(value, list) else [value]
    if blocks and all(isinstance(v, dict) and v.get("type") == "text" and isinstance(v.get("text"), str) for v in blocks):
        return "".join(v["text"] for v in blocks), "json-text-blocks"
    return displayed, "raw"


def read_body(ui, case, card, area, row):
    def expanded():
        tree = Tree(ui)
        require(card.key in tree.items, "The selected final card disappeared during expansion")
        children = tree.descendants(tree.items[card.key])
        labels = [v for v in children if v.value == "结果"]
        if len(labels) != 1:
            return None
        top = labels[0].node.rect[1] + labels[0].node.rect[3]
        footer = min((v.node.rect[1] for v in children if v.value in ("复制", "从此处分支") and
                      "Action" in v.node.interfaces and v.node.rect[1] >= top), default=float("inf"))
        candidates = [v for v in children if "Text" in v.node.interfaces and
                      top <= v.node.rect[1] < footer and v.node.rect[1] + v.node.rect[3] <= footer]
        require(len(candidates) <= 1, "Ambiguous result body in the selected tool card")
        return (tree, candidates[0]) if candidates else None
    tree, body = ui.wait("result text below the expanded final card's result label", expanded)
    displayed = body.value
    actual, serialization = decoded_result(displayed, case["text"])
    row.update(text=actual, displayedText=displayed)
    row["checks"].update(exactRawTextMatches=actual == case["text"], resultScopedToCard=True)
    row["card"].update(resultRect=list(body.node.rect), textSerialization=serialization)
    # The receipts are short. Require the entire body to fit between the real header and composer,
    # and crop those exact pixels instead of pretending an inaccessible ListView is a clipping rectangle.
    def on_screen():
        t = Tree(ui)
        v = t.items.get(body.key)
        if not v or v.value != displayed or not v.node.visible or not t.within(v, card):
            return None
        top = [p.node.rect[1] + p.node.rect[3] for p in t.visible(area) if p.node.name in ("会话模型", "费用与余额")]
        bottom = [p.node.rect[1] for p in t.visible(area) if p.node.name == "消息草稿"]
        if not top or not bottom:
            return None
        safe = (area[0], max(top), area[2], min(bottom))
        return (v.node.rect, safe) if inside(v.node.rect, safe) else None
    rect, safe = ui.wait("fully visible tool result between session header and composer", on_screen)
    row["card"]["images"].append(crop(ui, rect, safe, case["kind"] + "-result"))
    row["card"].update(resultRect=list(rect), resultCoveredPixels=rect[3])
    row["checks"].update(entireResultMeasured=True, visibleInk=True)


def observe_case(ui, case, workspace, area, row):
    description = select_session(ui, case, workspace, area)
    row["checks"]["sessionIdentityMatches"] = True
    card, heading, status, toggle, title = last_card(ui, case, area)
    tool = TOOL_HEADING.fullmatch(heading.value)[1]
    row.update(tool=tool, status=status.value,
               card={"heading": heading.value, "accessiblePath": card.key[1], "sessionDescription": description,
                     "headerRect": list(heading.node.rect), "statusRect": list(status.node.rect), "images": []})
    row["checks"].update(selectedTitleVisible=True, lastToolMatches=tool == case["tool"],
                         statusMatches=status.value == case["status"])
    for item, suffix in ((title, "session"), (heading, "tool"), (status, "status")):
        row["card"]["images"].append(crop(ui, item.node.rect, area, case["kind"] + "-" + suffix))
    click_element(toggle, area)
    read_body(ui, case, card, area, row)
    displayed = any(case["callId"] in value for value in (heading.value, status.value, row["displayedText"]))
    row.update(callIdDisplayed=displayed,
               callIdNote=("Receipt call ID occurs in displayed card text." if displayed else
                           "Call ID is not displayed; correlated by sidebar session identity, selected title, last tool, status and exact result text."))


def start_host(stack, args, root, result):
    from attachments.verify import stop
    ready_file = args.home / "queue-view-ready.json"
    require(not ready_file.exists() and not ready_file.is_symlink(), "Refusing an existing queue-view readiness file")
    env = dict(os.environ, HOME=str(args.home), USERPROFILE=str(args.home), DSH_HOME=str(args.home / "dsh"),
               DSH_AGENTS_HOME=str(args.home / "agents"))
    errors = stack.enter_context((root / "host.stderr").open("wb"))
    log = stack.enter_context((root / "host.stdout").open("wb"))
    host = sp.Popen([str(NODE), str(DRIVER)], cwd=args.home, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=errors, bufsize=0)
    state, event, owned_ready = {"ready": False, "readError": False}, threading.Event(), []
    result["host"] = {"ready": False, "quitSent": False, "exitCode": None}
    def drain():
        try:
            while line := host.stdout.readline(65537):
                require(len(line) <= 65536, "Native host log line exceeded the readiness bound")
                log.write(line)
                if line == b"READY\n":
                    state["ready"] = True
                    event.set()
        except (OSError, AssertionError):
            state["readError"] = True
        finally:
            event.set()
    reader = threading.Thread(target=drain, name="f098-host-stdout", daemon=True)
    reader.start()
    def finish():
        try:
            require(host.poll() is None, "The display host exited before its required quit handshake")
            host.stdin.write(b"quit\n")
            host.stdin.flush()
            result["host"]["quitSent"] = True
            host.stdin.close()
            host.wait(timeout=8)
            result["host"]["exitCode"] = host.returncode
            require(host.returncode == 0, "The reopened display host did not exit cleanly")
        finally:
            stop(host)
            result["host"]["exitCode"] = host.returncode
            if not host.stdin.closed:
                host.stdin.close()
            reader.join(timeout=3)
            if not reader.is_alive():
                host.stdout.close()
            if owned_ready and (ready_file.exists() or ready_file.is_symlink()):
                info = ready_file.lstat()
                require((info.st_dev, info.st_ino) == owned_ready[0], "Refusing to remove a replaced readiness file")
                ready_file.unlink()
        require(not reader.is_alive() and not state["readError"], "The native host output pipe did not close cleanly")
        result["checks"]["hostQuitClean"] = True
    stack.callback(finish)
    require(event.wait(30) and state["ready"] and not state["readError"] and host.poll() is None,
            "The pinned reopened host did not emit a plain READY line before the deadline")
    info = ready_file.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "The new launch receipt is not an owner-only regular file")
    owned_ready.append((info.st_dev, info.st_ino))
    ready = json.loads(ready_file.read_bytes())
    require(isinstance(ready, dict) and set(ready) == {"launchUrl"} and isinstance(ready["launchUrl"], str),
            "Display readiness may contain only launchUrl, not prepared UI results")
    endpoint = urlsplit(ready["launchUrl"])
    require(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1" and endpoint.port and
            endpoint.username is None and endpoint.password is None, "Only the disposable loopback host may be displayed")
    result["host"]["ready"] = True
    return ready


def write_result(path, result):
    with path.open("w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def worker(args):
    root = args.worker
    result = {"status": "failed", "receiptSha256": None, "uiCases": [], "checks": {},
              "scope": "Read-only real Qt/AT-SPI and cropped pixels; private Xvfb/Openbox, PID/network namespaces and D-Bus"}
    stage = "private-worker"
    try:
        private_directory(root)
        require(Path.cwd() == root and Path(os.environ["HOME"]).parent == root,
                "A disposable worker HOME and working directory are required")
        require("DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ and
                os.readlink("/proc/self/ns/net") != os.environ["F098_OUTER_NET"] and
                os.readlink("/proc/self/ns/pid") != os.environ["F098_OUTER_PID"] and
                os.readlink("/proc/1/ns/pid") == os.readlink("/proc/self/ns/pid") and
                {v["ifname"] for v in json.loads(sp.check_output(["ip", "-j", "link", "show"]))} == {"lo"},
                "Refusing an inherited display, PID namespace or non-loopback network")
        require(os.environ.get("PYTHONDONTWRITEBYTECODE") == "1" and
                os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").startswith("unix:") and
                "/run/user/" not in os.environ["DBUS_SESSION_BUS_ADDRESS"] and
                os.environ.get("DBUS_SYSTEM_BUS_ADDRESS") == "unix:path=" + str(root / "no-system-bus"),
                "Refusing an operator bus or bytecode writes in the sibling tree")
        receipt, receipt_hash = inputs(args)
        require(receipt_hash == os.environ["F098_RECEIPT_SHA256"], "The host receipt changed before observation")
        result.update(receiptSha256=receipt_hash, workspace=receipt["workspace"], workspaceId=receipt["workspaceId"])
        result["checks"].update(attestedHome=True, receiptBoundToWorkspace=True, isolatedNamespaces=True)
        before = workspace_snapshot(args.home / "workspace")
        sys.path.insert(0, str(DESKTOP / "tests"))
        from attachments.desktop import _Desktop, _private_environment, _run
        from attachments.verify import boot_display
        stage = "reopen-pinned-host"
        with ExitStack() as stack:
            ready = start_host(stack, args, root, result)
            stage = "private-display"
            boot_display(stack, root)
            work = root / "ui"
            work.mkdir(mode=0o700)
            xvfb_pid = _private_environment(work)
            ui = _Desktop(APP, APP, work, {}, ready, args.artifacts)
            stack.callback(ui.close)
            ui.env.pop("DSH_HOME", None)
            ui.env.pop("DSH_AGENTS_HOME", None)
            ui.env["USERPROFILE"] = str(ui.home)
            ui.env["XDG_STATE_HOME"] = str(ui.home / "state")
            (ui.home / "state").mkdir(mode=0o700)
            require(not ui.home.is_relative_to(args.home) and not args.home.is_relative_to(ui.home),
                    "The desktop must use its own fresh home, never the attested DSH profile")
            ui.start()
            xid = ui.window(ui.main.pid, "GXDE AIOS · 桌面工作台", 12, 25, 1450, 920)
            geometry = _run("xwininfo", "-id", xid)
            x, y, w, h = [int(re.search(r"^\s*" + re.escape(key) + r":\s*(-?\d+)", geometry, re.M)[1]) for key in
                           ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height")]
            area = (x, y, x + w, y + h)
            require(inside((x, y, w, h), (0, 0, *ui.screen)), "The private chat window is outside Xvfb")
            result["desktop"] = {"binary": str(APP), "sha256": digest(APP), "pid": ui.main.pid, "xid": xid,
                                 "home": str(ui.home), "display": os.environ["DISPLAY"], "xvfbPid": xvfb_pid,
                                 "netNamespace": os.readlink("/proc/self/ns/net"), "pidNamespace": os.readlink("/proc/self/ns/pid")}
            result["checks"].update(privateDisplay=True, separateDesktopHome=True)
            for kind in ("winner", "conflict", "denied"):
                stage = kind + "-card"
                case = next(c for c in receipt["uiCases"] if c["kind"] == kind)
                row = {"kind": kind, "sessionId": case["sessionId"], "title": case["title"], "tool": None,
                       "status": None, "text": None, "displayedText": None, "callId": case["callId"],
                       "callIdSource": "host-receipt", "callIdDisplayed": None,
                       "checks": {key: False for key in ("sessionIdentityMatches", "selectedTitleVisible", "lastToolMatches",
                                  "statusMatches", "exactRawTextMatches", "resultScopedToCard", "entireResultMeasured", "visibleInk")}}
                result["uiCases"].append(row)
                try:
                    observe_case(ui, case, args.home / "workspace", area, row)
                except AssertionError as error:
                    row["failure"] = str(error)
            stage = "clean-host-shutdown"
        stage = "unchanged-evidence"
        require(digest(args.receipt) == receipt_hash, "The raw host receipt changed during display observation")
        require(workspace_snapshot(args.home / "workspace") == before, "Display observation changed the synthetic notebooks")
        result["checks"].update(receiptUnchanged=True, workspaceUnchanged=True)
        stage = "outcome-checks"
        require(len(result["uiCases"]) == 3 and all(result["checks"].values()) and
                all(all(row["checks"].values()) and "failure" not in row for row in result["uiCases"]),
                "The three actual desktop outcomes did not all match the durable host receipt")
        result["status"] = "passed"
    except Exception as error:
        result["failure"] = {"stage": stage, "type": type(error).__name__,
                             "check": str(error) if isinstance(error, AssertionError) else type(error).__name__}
        print(json.dumps(result["failure"], ensure_ascii=False), file=sys.stderr)
    finally:
        write_result(args.artifacts / "desktop.json", result)
    return 0 if result["status"] == "passed" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("home", "receipt", "artifacts"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    if args.worker:
        return worker(args)
    try:
        require(args.artifacts.is_absolute(), "--artifacts must be absolute")
        args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(args.artifacts.resolve(strict=True) == args.artifacts and args.artifacts.stat().st_uid == os.getuid() and
                not any(args.artifacts.iterdir()), "The artifact directory must be owned, nonsymlinked and empty")
    except Exception as error:
        print("F098 artifact directory refused: " + str(error), file=sys.stderr)
        return 2
    output = args.artifacts / "desktop.json"
    try:
        receipt, receipt_hash = inputs(args)  # Attest the original HOME before entering any namespace.
        require(all(p.is_file() for p in (NODE, DRIVER, APP)), "Missing pinned Node, reopened-host driver or compiled desktop")
        with tempfile.TemporaryDirectory(prefix="gxde-f098-view-") as temporary:
            root = Path(temporary)
            env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                   "PYTHONDONTWRITEBYTECODE": "1", "QT_QUICK_CONTROLS_STYLE": "Fusion",
                   "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
                   "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(root / "no-system-bus"),
                   "F098_OUTER_NET": os.readlink("/proc/self/ns/net"), "F098_OUTER_PID": os.readlink("/proc/self/ns/pid"),
                   "F098_RECEIPT_SHA256": receipt_hash}
            for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "TMPDIR"):
                directory = root / key
                directory.mkdir(mode=0o700)
                env[key] = str(directory)
            completed = sp.run(["unshare", "--user", "--map-root-user", "--mount", "--net", "--pid", "--fork",
                                "--mount-proc", "--kill-child=KILL", "sh", "-ec",
                                'ip link set lo up; exec dbus-run-session -- "$@"', "private-f098-view", sys.executable, "-B",
                                str(Path(__file__).resolve()), "--worker", str(root), "--home", str(args.home),
                                "--receipt", str(args.receipt), "--artifacts", str(args.artifacts)],
                               cwd=root, env=env, timeout=180)
        require(output.is_file(), "The isolated desktop worker produced no observation")
        result = json.loads(output.read_bytes())
        if completed.returncode != 0 or result.get("status") != "passed":
            require(result.get("status") != "passed", "The worker failed after claiming a passed observation")
            return 1
        require(result.get("receiptSha256") == receipt_hash and len(result.get("uiCases", [])) == 3 and
                result.get("host", {}).get("quitSent") is True and result["host"].get("exitCode") == 0,
                "Missing independently observed cards or clean native-host shutdown")
        print("PASS: F098 actual desktop cards: " + str(output), flush=True)
        return 0
    except Exception as error:
        result = json.loads(output.read_bytes()) if output.is_file() else {"uiCases": [], "checks": {}}
        result.update(status="failed", failure={"stage": "outer-launch", "type": type(error).__name__,
                      "check": str(error) if isinstance(error, AssertionError) else type(error).__name__})
        write_result(output, result)
        print(json.dumps(result["failure"], ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
