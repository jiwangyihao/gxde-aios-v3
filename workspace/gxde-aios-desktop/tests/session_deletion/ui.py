#!/usr/bin/env python3
"""Installed Linux/X11 session deletion, using an unmodified native Host.

Run through run-isolated.sh (or invoke this file with the same arguments). No
build/install step is performed. --expect is deliberately mandatory: witnessing
unsupported controls is never a substitute for the supported deletion journey.
Host startup JSON and launch authentication remain in private process memory;
child output, profiles, cookies and storage snapshots are never exported.
"""
from __future__ import annotations

import argparse
import configparser
import ctypes
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlsplit


HERE = Path(__file__).resolve().parent
PROFILE = Path("/mnt/profile")
GUEST_MODULES = Path("/mnt/node_modules")
ACCESSIBLE = "org.a11y.atspi.Accessible"
ROOT = "/org/a11y/atspi/accessible/root"
CHECKED, FOCUSED, SELECTED = (1 << bit for bit in (4, 12, 23))
ENABLED, VISIBLE = (1 << 8) | (1 << 24), (1 << 25) | (1 << 30)
TITLE = "小埃同学"
ROW = "打开会话："
CURRENT = "当前会话："
SEARCH = "搜索会话或工作目录"
HINTS = ("当前主机不支持永久删除会话。", "无法确认主机的删除能力，暂不能删除会话。")
NAMESPACES = ("user", "net", "mnt", "pid", "ipc", "uts")
PROFILE_DIRS = {"HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
                "XDG_CACHE_HOME": "cache", "XDG_STATE_HOME": "state", "XDG_RUNTIME_DIR": "run"}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def delete_receipts_complete(receipts, confirmed_ids):
    seen = set()
    for receipt in receipts:
        sid = receipt["id"]
        require(sid in confirmed_ids and sid not in seen, "Unexpected or duplicate delete POST")
        require(receipt["status"] == 200, "Host did not confirm the deletion")
        seen.add(sid)
    return len(seen) == len(confirmed_ids)


def stamp():
    return time.monotonic_ns()


def command(*args, timeout=5, allowed=(0,)):
    result = sp.run([str(arg) for arg in args], stdout=sp.PIPE, stderr=sp.DEVNULL,
                    text=True, timeout=timeout)
    require(result.returncode in allowed, "Private command failed: " + Path(str(args[0])).name)
    return result.stdout.strip()


def namespaces(pid="self"):
    return {name: os.readlink(f"/proc/{pid}/ns/{name}") for name in NAMESPACES}


def identity(pid):
    path = Path("/proc") / str(pid) / "exe"
    with path.open("rb") as source:
        require(source.read(4) == b"\x7fELF", "A launched process is not an actual ELF")
    info = path.stat()
    return {"pid": pid, "exe": str(path.resolve(strict=True)), "device": info.st_dev,
            "inode": info.st_ino, "namespaces": namespaces(pid)}


def contained(child, parent):
    x, y, width, height = child
    left, top, outer_width, outer_height = parent
    return (width > 0 and height > 0 and left <= x and top <= y
            and x + width <= left + outer_width + 1 and y + height <= top + outer_height + 1)


@dataclass(frozen=True)
class Node:
    ref: tuple
    name: str
    description: str
    text: str
    role: str
    rect: tuple
    states: int
    attributes: dict

    @property
    def visible(self):
        x, y, width, height = self.rect
        return self.states & VISIBLE == VISIBLE and x >= 0 and y >= 0 and width > 0 and height > 0

    @property
    def enabled(self):
        return self.states & ENABLED == ENABLED

    def evidence(self):
        # No entire accessibility tree, cwd, authentication field or user text.
        return {"name": self.name, "role": self.role, "rect": list(self.rect),
                "enabled": self.enabled, "selected": bool(self.states & SELECTED),
                "checked": bool(self.states & CHECKED), "focused": bool(self.states & FOCUSED),
                "identifiers": {key: value for key, value in self.attributes.items()
                                if key in ("id", "accessible-id", "objectName")}}


class Accessibility:
    """Read-only AT-SPI; deliberately no Action, Selection, or focus interface."""

    def __init__(self, address):
        import dbus
        self.dbus = dbus
        self.bus = dbus.bus.BusConnection(address)
        self.roots = {}

    def call(self, bus, path, interface, method, *args):
        obj = self.bus.get_object(bus, path, introspect=False)
        return obj.get_dbus_method(method, interface)(*args, timeout=1.5)

    def nodes(self, pid):
        if pid not in self.roots:
            for bus in self.bus.list_names():
                if not bus.startswith(":"):
                    continue
                try:
                    owner = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                      "org.freedesktop.DBus", "GetConnectionUnixProcessID", bus)
                    if int(owner) != pid:
                        continue
                    self.call(bus, ROOT, ACCESSIBLE, "GetChildren")
                    self.roots[pid] = (str(bus), ROOT)
                    break
                except self.dbus.DBusException:
                    continue  # Qt also owns connections that do not export AT-SPI.
        if pid not in self.roots:
            return []
        pending, seen, result = [self.roots[pid]], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith("/null"):
                continue
            seen.add((bus, path))
            require(len(seen) < 2500, "Unexpectedly large private accessibility tree")
            try:
                children = self.call(bus, path, ACCESSIBLE, "GetChildren")
                pending.extend((str(child[0]) or bus, str(child[1])) for child in reversed(children))
                name = self.call(bus, path, "org.freedesktop.DBus.Properties", "Get", ACCESSIBLE, "Name")
                description = self.call(bus, path, "org.freedesktop.DBus.Properties", "Get", ACCESSIBLE, "Description")
                role = self.call(bus, path, ACCESSIBLE, "GetRoleName")
                attributes = dict(self.call(bus, path, ACCESSIBLE, "GetAttributes"))
                parts = self.call(bus, path, ACCESSIBLE, "GetState")
                states = sum(int(part) << (32 * index) for index, part in enumerate(parts))
                interfaces = {str(value).rsplit(".", 1)[-1]
                              for value in self.call(bus, path, ACCESSIBLE, "GetInterfaces")}
                rect, text = (0, 0, 0, 0), ""
                if "Component" in interfaces:
                    rect = tuple(int(value) for value in self.call(
                        bus, path, "org.a11y.atspi.Component", "GetExtents", self.dbus.UInt32(0)))
                if "Text" in interfaces:
                    count = int(self.call(bus, path, "org.freedesktop.DBus.Properties", "Get",
                                          "org.a11y.atspi.Text", "CharacterCount"))
                    require(count < 65536, "Unexpected text in the synthetic desktop")
                    text = str(self.call(bus, path, "org.a11y.atspi.Text", "GetText",
                                         self.dbus.Int32(0), self.dbus.Int32(count)))
            except self.dbus.DBusException as error:
                if error.get_dbus_name() in ("org.freedesktop.DBus.Error.UnknownObject",
                                             "org.freedesktop.DBus.Error.UnknownInterface",
                                             "org.freedesktop.DBus.Error.ServiceUnknown"):
                    continue  # Feed updates and closing popups can remove a node mid-read.
                raise
            node = Node((bus, path), str(name), str(description), text, str(role), rect, states,
                        {str(key): str(value) for key, value in attributes.items()})
            if node.visible:
                result.append(node)
        return result


class Host:
    def __init__(self, driver, mode):
        self.driver, self.mode, self.buffer = driver, mode, bytearray()
        env = dict(os.environ, F005_MODULES=str(driver.args.modules))
        self.child = sp.Popen([str(driver.args.node), str(HERE / "host.mjs"), mode, str(driver.host_state)],
                              env=env, cwd=driver.host_state, stdin=sp.PIPE, stdout=sp.PIPE,
                              stderr=sp.DEVNULL, bufsize=0)
        driver.hosts.append(self)
        startup = self.read(45)
        require(set(startup) == {"url", "ids", "supported"}, "Host startup does not match the private protocol")
        ids = startup["ids"]
        require(isinstance(ids, dict) and set(ids) == set("ABCD")
                and all(isinstance(sid, str) and sid and len(sid) < 512 for sid in ids.values())
                and len(set(ids.values())) == 4, "Host did not supply four distinct stable synthetic IDs")
        require(type(startup["supported"]) is bool, "Host capability must be a real boolean")
        require(isinstance(startup["url"], str), "Host omitted its private launch URL")
        parts = urlsplit(startup["url"])
        require(parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.port
                and not parts.username and not parts.password and parts.query,
                "Host launch must be authenticated private loopback HTTP")
        driver.secrets.update({startup["url"], *(value for _, value in parse_qsl(parts.query) if value)})
        self.url, self.ids, self.supported = startup["url"], ids, startup["supported"]
        observed_identity = identity(self.child.pid)
        require(observed_identity["namespaces"] == namespaces(), "Host escaped its private namespace")
        driver.result["hosts"].append({"generation": mode, "process": observed_identity,
                                       "ids": ids, "supported": self.supported})
        driver.save()
        require(self.supported == (driver.args.expect == "supported"),
                "Native capability differs from --expect; unsupported is not positive deletion coverage")
        if mode == "reopen":
            require(self.ids == driver.ids, "Cold Host changed the stable fixture IDs")

    def read(self, timeout):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([self.child.stdout], [], [], max(0, remaining))[0],
                    "Native Host JSON channel timed out")
            chunk = os.read(self.child.stdout.fileno(), 65536)
            require(chunk, "Native Host closed its private JSON channel")
            self.buffer.extend(chunk)
            require(len(self.buffer) <= 1024 * 1024, "Native Host exceeded the private JSON-line bound")
        line, _, self.buffer = self.buffer.partition(b"\n")
        value = json.loads(line)
        require(isinstance(value, dict), "Native Host reply is not a JSON object")
        return value

    def send(self, op):
        require(self.child.poll() is None, "Native Host exited before its command")
        self.child.stdin.write((json.dumps({"op": op}) + "\n").encode())
        self.child.stdin.flush()

    def observe(self, phase):
        self.send("observe")
        value = self.read(15)
        require(set(value) == {"ids", "deletePosts"} and isinstance(value["ids"], list)
                and len(set(value["ids"])) == len(value["ids"])
                and all(sid in self.ids.values() for sid in value["ids"])
                and isinstance(value["deletePosts"], list), "Host returned an invalid authority observation")
        for post in value["deletePosts"]:
            require(isinstance(post, dict) and set(post) == {"id", "status"}
                    and post["id"] in self.ids.values() and type(post["status"]) is int,
                    "Host delete trace does not contain completed native HTTP receipts")
        self.driver.result["observations"].append({"phase": phase, "generation": self.mode,
                                                   "at": stamp(), **value})
        return value

    def stop(self):
        self.send("stop")
        self.child.stdin.close()
        code = self.child.wait(timeout=20)
        require(not self.buffer and not self.child.stdout.read(), "Host emitted extra shutdown stdout")
        self.child.stdout.close()
        self.driver.result["exits"].append({"name": "host", "generation": self.mode,
                                           "pid": self.child.pid, "method": "stdin stop", "returncode": code})
        require(code == 0, "Native Host did not shut down normally")
        self.url = ""


class Desktop:
    def __init__(self, driver, host, generation):
        self.driver, self.generation = driver, generation
        self.window = None
        self.ids = driver.ids
        self.titles = {label: "F005 " + label for label in self.ids}
        env = dict(os.environ, GXDE_DSH_LAUNCH_URL=host.url, AT_SPI_BUS_ADDRESS=driver.access_address)
        self.child = sp.Popen([str(driver.args.app), "--chat"], cwd=os.environ["HOME"], env=env,
                              stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        driver.desktops.append(self)
        process = self.wait("installed desktop ELF", self.process_identity)
        driver.result["desktops"].append({"generation": generation, "process": process,
                                          "launch": "installed ELF --chat; private launch environment"})
        self.window = self.wait("visible Chat window", lambda: self.named_window(TITLE))
        if generation == "seed":
            self.input("windowactivate", "--sync", self.window)
            self.input("windowmove", self.window, 50, 40)
            self.input("windowsize", "--sync", self.window, 1280, 900)

    def wait(self, description, predicate, timeout=15):
        deadline = time.monotonic() + timeout
        while True:
            require(self.child.poll() is None, "Installed desktop exited while " + description)
            for child in (self.driver.wm, self.driver.access_process):
                require(child.poll() is None, "Private desktop infrastructure exited")
            result = predicate()
            if result:
                return result
            require(time.monotonic() < deadline, "Timed out waiting for " + description)
            time.sleep(0.08)

    def process_identity(self):
        path = Path("/proc") / str(self.child.pid) / "exe"
        if not path.exists() or path.resolve() != self.driver.args.app:
            return None
        value = identity(self.child.pid)
        require(value["namespaces"] == namespaces(), "Desktop escaped its private namespace")
        require((value["device"], value["inode"]) == self.driver.app_identity,
                "Desktop is not the supplied installed ELF")
        return value

    def windows(self):
        return command("xdotool", "search", "--onlyvisible", "--pid", self.child.pid,
                       allowed=(0, 1)).split()

    def named_window(self, title):
        matches = [wid for wid in self.windows()
                   if command("xdotool", "getwindowname", wid).partition(" — ")[0] == title]
        require(len(matches) <= 1, "Ambiguous native window title")
        return matches[0] if matches else None

    def geometry(self, window):
        value = command("xdotool", "getwindowgeometry", "--shell", window)
        fields = dict(line.split("=", 1) for line in value.splitlines())
        return tuple(int(fields[key]) for key in ("X", "Y", "WIDTH", "HEIGHT"))

    def nodes(self):
        return self.driver.access.nodes(self.child.pid)

    @staticmethod
    def one(nodes, name, *, roles=None, description=None, rect=None):
        found = [node for node in nodes if node.name == name
                 and (roles is None or node.role in roles)
                 and (description is None or node.description == description)
                 and (rect is None or contained(node.rect, rect))]
        require(len(found) <= 1, "Ambiguous visible control: " + name)
        return found[0] if found else None

    def control(self, name, *, description=None, roles=("push button", "toggle button", "menu item", "check box")):
        return self.wait("visible control " + name,
                         lambda: self.one(self.nodes(), name, roles=roles, description=description))

    def focus(self, node, *, window=None, descendants=False):
        window = window or self.window
        def ready():
            if int(command("xdotool", "getactivewindow")) != int(window):
                return None
            return next((item for item in self.nodes() if item.states & FOCUSED
                         and (item.ref == node.ref or (descendants and contained(item.rect, node.rect)))), None)
        observed = self.wait("matching keyboard focus", ready)
        self.driver.result["focus"].append({"generation": self.generation, "at": stamp(),
                                            "window": window, "target": node.evidence(),
                                            "observed": observed.evidence()})
        return observed

    def input(self, *args):
        self.driver.result["inputs"].append({"generation": self.generation, "at": stamp(),
                                             "argv": [str(arg) for arg in args]})
        command("xdotool", *args)

    def click(self, node, modifier=None, *, window=None, allow_disabled=False):
        require(node.visible and (node.enabled or allow_disabled), "Click target is not an available visible control")
        require(modifier in (None, "Control_L", "Shift_L"), "Only measured Linux modifiers are permitted")
        target_window = window or self.window
        require(int(command("xdotool", "getactivewindow")) == int(target_window),
                "Physical pointer action is directed at a non-active owning window")
        x, y, width, height = node.rect
        point = (x + width // 2, y + height // 2)
        require(self.driver.pointer()["mask"] & (1 | 4 | 8 | 64 | 256) == 0,
                "A modifier or button is unexpectedly held before the gesture")
        if self.driver.pointer()["point"] != list(point):
            self.input("mousemove", "--sync", *point)
        try:
            if modifier:
                self.input("keydown", modifier)
            self.input("mousedown", 1)
            pointer = self.driver.pointer()
            wanted = {None: 0, "Control_L": 4, "Shift_L": 1}[modifier]
            require(pointer["point"] == list(point) and pointer["mask"] & 256
                    and pointer["mask"] & (1 | 4 | 8 | 64) == wanted,
                    "X11 did not receive the requested real pointer/modifier state")
            self.driver.result["gestures"].append({"generation": self.generation,
                                                  "target": node.evidence(), "modifier": modifier,
                                                  "pointerWhilePressed": pointer})
        finally:
            self.input("mouseup", 1)
            if modifier:
                self.input("keyup", modifier)
        require(self.driver.pointer()["mask"] & (1 | 4 | 256) == 0,
                "Physical input was not fully released")

    def key(self, key, *, window=None):
        require(int(command("xdotool", "getactivewindow")) == int(window or self.window),
                "Keyboard input does not match the owning window")
        self.input("key", "--clearmodifiers", key)

    def view(self, order, multi, selected, current):
        nodes = self.nodes()
        if not self.one(nodes, "DSH 已连接", roles=("push button",)):
            return None
        rows, labels, boxes = {}, {}, {}
        for node in nodes:
            if not node.name.startswith("选择会话：" if multi else ROW):
                continue
            matches = [label for label, sid in self.ids.items()
                       if node.name == ("选择会话：" if multi else ROW) + self.titles[label] and node.description.endswith(" · " + sid)]
            require(len(matches) == 1, "A visible row is outside the four stable synthetic fixture IDs")
            label = matches[0]
            require(label not in rows, "Duplicate visible stable session ID")
            rows[label] = node
        if sorted(rows, key=lambda label: rows[label].rect[1]) != list(order):
            return None
        require(len({node.rect[1] for node in rows.values()}) == len(rows), "Session row geometry overlaps")
        headings = [node for node in nodes if node.name.startswith(CURRENT)]
        require(len(headings) <= 1, "Ambiguous current session heading")
        active = None
        if headings:
            active = next((label for label in rows if headings[0].name == CURRENT + self.titles[label]), None)
            require(active is not None, "Current heading refers to a removed or unknown session")
        elif not any(node.name == "聊天" for node in nodes):
            return None
        if current is not None and active != current:
            return None
        toggle = self.one(nodes, "完成" if multi else "多选", roles=("push button", "toggle button"))
        if not toggle:
            return None
        for label, row in rows.items():
            title_nodes = [node for node in nodes if (node.name == self.titles[label] or node.text == self.titles[label])
                           and contained(node.rect, row.rect) and node.ref != row.ref]
            if not title_nodes:
                return None
            # The visible title, not a coordinate or delegate index, is the physical row target.
            labels[label] = min(title_nodes, key=lambda node: node.rect[2] * node.rect[3])
            box = self.one(nodes, "选择会话 " + self.titles[label], roles=("check box",), rect=row.rect)
            if multi and box is None:
                return None
            if not multi and box is not None:
                return None
            if box:
                if bool(box.states & CHECKED) != (label in selected):
                    return None
                boxes[label] = box
            wanted_selected = label in selected if multi else label == active
            if bool(row.states & SELECTED) != wanted_selected:
                return None
        count, delete, hint = None, None, None
        if multi:
            count = next((node for node in nodes if node.name == f"已选择 {len(selected)} 项"
                          or node.text == f"已选择 {len(selected)} 项"), None)
            delete = self.one(nodes, "删除", roles=("push button",))
            if not count or not delete:
                return None
            if delete.enabled != (self.driver.args.expect == "supported" and bool(selected)):
                return None
            reasons = [node for node in nodes if node.name in HINTS]
            if self.driver.args.expect == "unsupported":
                if not reasons:
                    return None  # Pending capability is not an unsupported result.
                require(len(reasons) == 1, "Ambiguous deletion capability reason")
                # This Host fixture validates a supported:false receipt; an
                # unverified desktop capability request is a failure, not coverage.
                require(reasons[0].name == "当前主机不支持永久删除会话。",
                        "Desktop did not recognize the Host's verified unsupported deletion capability")
                hint = reasons[0]
            else:
                require(not reasons, "Supported deletion still displays an unsupported reason")
        return {"nodes": nodes, "rows": rows, "labels": labels, "boxes": boxes, "active": active,
                "toggle": toggle, "count": count, "delete": delete, "hint": hint}

    def snapshot(self, phase, order, *, multi=False, selected=(), current=None, capture=False):
        try:
            view = self.wait("visible IDs, labels and selection at " + phase,
                             lambda: self.view(order, multi, selected, current))
        except AssertionError:
            nodes = self.nodes()
            names = {node.name for node in nodes}
            self.driver.result["unmatchedView"] = {
                "phase": phase, "visibleNodeCount": len(nodes), "connected": "DSH 已连接" in names,
                "emptyHeading": "聊天" in names, "toggle": ("完成" if multi else "多选") in names,
                "rows": {label: {"visibleId": any(node.name == ("选择会话：" if multi else ROW) + title and
                    node.description.endswith(" · " + self.ids[label]) for node in nodes),
                    "title": title in names, "current": CURRENT + title in names,
                    "checkbox": "选择会话 " + title in names} for label, title in self.titles.items()}}
            raise
        evidence = {"phase": phase, "generation": self.generation, "at": stamp(),
                    "order": [self.ids[label] for label in order],
                    "selectedIds": [self.ids[label] for label in order if label in selected] if multi else [],
                    "currentId": self.ids.get(view["active"]), "multiSelectVisible": multi,
                    "rows": {self.ids[label]: row.evidence() for label, row in view["rows"].items()},
                    "checkboxes": {self.ids[label]: box.evidence() for label, box in view["boxes"].items()}}
        for name in ("toggle", "count", "delete", "hint"):
            if view[name]:
                evidence[name] = view[name].evidence()
        self.driver.result["snapshots"].append(evidence)
        if capture:
            self.capture(phase, view["nodes"])
        self.driver.save()
        return view

    def capture(self, phase, nodes):
        for node in nodes:
            value = "\n".join((node.name, node.description, node.text))
            require(not re.search(r"https?://|dsh-auth-|(?i:authorization|set-cookie)", value)
                    and not any(secret in value for secret in self.driver.secrets),
                    "Refusing a capture containing a launch capability or authentication text")
        from PIL import ImageGrab
        path = self.driver.args.artifacts / f"{self.generation}-{phase}.png"
        with ImageGrab.grab(xdisplay=os.environ["DISPLAY"]) as image:
            image.save(path)
            size = list(image.size)
        self.driver.result["captures"].append({"file": path.name, "size": size,
                                               "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})

    def modal(self, count, phase):
        window = self.wait("native delete-session modal", lambda: self.named_window("删除会话"))
        require(window != self.window and int(command("xdotool", "getwindowpid", window)) == self.child.pid,
                "Delete confirmation is not a separate window of the installed desktop")
        transient = re.search(r"0x[0-9a-fA-F]+", command("xprop", "-id", window, "WM_TRANSIENT_FOR"))
        require(transient and int(transient[0], 16) == int(self.window),
                "Delete confirmation is not transient to the correct Chat window")
        require("_NET_WM_STATE_MODAL" in command("xprop", "-id", window, "_NET_WM_STATE"),
                "Delete confirmation is not a real modal window")
        warning = f"将删除 {count} 个会话及其消息和草稿。请先保存需要的内容；删除后无法撤销。"
        def ready():
            nodes, rect = self.nodes(), self.geometry(window)
            cancel = self.one(nodes, "取消", roles=("push button",), rect=rect)
            confirm = self.one(nodes, "确认删除", roles=("push button",), rect=rect)
            label = next((node for node in nodes if (node.name == warning or node.text == warning)
                          and contained(node.rect, rect)), None)
            title = next((node for node in nodes if node.name == "删除会话"
                          and node.role == "heading" and contained(node.rect, rect)), None)
            return (nodes, cancel, confirm, label, title) if cancel and confirm and label and title else None
        nodes, cancel, confirm, label, title = self.wait("matching visible destructive modal labels", ready)
        require(cancel.enabled and confirm.enabled, "Delete modal actions are not enabled")
        self.focus(cancel, window=window)
        self.driver.result["modals"].append({"phase": phase, "window": window, "owner": self.window,
                                            "count": count, "title": title.evidence(), "warning": label.evidence(),
                                            "cancel": cancel.evidence(), "confirm": confirm.evidence()})
        self.capture(phase, nodes)
        self.driver.save()
        return window, cancel, confirm

    def dismissed(self, opener=None):
        self.wait("delete confirmation dismissed", lambda: not self.named_window("删除会话"))
        if opener:
            self.focus(opener)

    def deletion_results(self, labels, phase):
        window = self.wait("native per-session deletion results", lambda: self.named_window("会话删除结果"))
        require(window != self.window and int(command("xdotool", "getwindowpid", window)) == self.child.pid,
                "Deletion results are not a native window of the installed desktop")
        def ready():
            nodes, rect = self.nodes(), self.geometry(window)
            rows = {}
            for label in labels:
                name = self.titles[label] + " · " + self.ids[label]
                row = self.one(nodes, name, roles=("list item",), rect=rect)
                if not row or not row.description.startswith("已删除 · "):
                    return None
                rows[self.ids[label]] = row
            close = self.one(nodes, "关闭", roles=("push button",), rect=rect)
            return (nodes, rows, close) if close and close.enabled else None
        nodes, rows, close = self.wait("exact selected IDs with visible successful receipts", ready)
        self.driver.result.setdefault("uiReceipts", []).append({"phase": phase,
            "rows": {sid: row.evidence() for sid, row in rows.items()}})
        self.capture(phase, nodes)
        self.click(close, window=window)
        self.wait("deletion results closed", lambda: not self.named_window("会话删除结果"))

    def close(self):
        require(not self.named_window("删除会话"), "Cannot close a client with an unresolved deletion modal")
        self.input("windowactivate", "--sync", self.window)
        self.key("alt+F4")
        code = self.child.wait(timeout=15)
        self.driver.result["exits"].append({"name": "desktop", "generation": self.generation,
                                           "pid": self.child.pid, "method": "Openbox WM_DELETE_WINDOW",
                                           "returncode": code})
        require(code == 0, "Installed desktop failed normal window-manager close")


class Driver:
    def __init__(self, args):
        self.args = args
        self.secrets, self.hosts, self.desktops = set(), [], []
        self.wm = self.access_process = self.access = None
        self.xlib = self.display = None
        self.host_state = PROFILE / "native-host"
        info = args.app.stat()
        self.app_identity = info.st_dev, info.st_ino
        self.result = {"status": "running", "expect": args.expect, "positiveDeletionCoverage": False,
                       "scope": "private installed Linux/X11 only; macOS modifiers untested",
                       "capabilitySource": "host.mjs native GET /dsh-go/v1/sessions/deletion v1",
                       "uiContract": {"capability": "engine.deletionSupported (observed through controls)",
                                      "bulk": "deleteSelectedSessions", "single": "deleteSessionAction",
                                      "reason": "sessionDeletionHint"},
                       "modifiers": {"Control_L": {"x11Mask": 4, "qt": "Qt.ControlModifier on Linux"},
                                     "Shift_L": {"x11Mask": 1, "qt": "Qt.ShiftModifier on Linux"},
                                     "macOS": "not tested"},
                       "hosts": [], "desktops": [], "observations": [], "snapshots": [], "focus": [],
                       "inputs": [], "gestures": [], "modals": [], "captures": [], "exits": []}

    def save(self):
        def scrub(value):
            if isinstance(value, str):
                for secret in sorted(self.secrets, key=len, reverse=True):
                    value = value.replace(secret, "<private-capability>")
                value = re.sub(r"https?://[^\s\"'<>]+", "<private-url>", value)
                return re.sub(r"dsh-auth-[^\s\"'<>]+", "<private-cookie>", value)
            if isinstance(value, dict):
                return {key: scrub(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [scrub(item) for item in value]
            return value
        (self.args.artifacts / "result.json").write_text(
            json.dumps(scrub(self.result), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def setup(self):
        self.result["namespace"] = attest()
        self.host_state.mkdir(mode=0o700)
        require(not any(self.host_state.iterdir()) and stat.S_IMODE(self.host_state.stat().st_mode) == 0o700,
                "Native Host seed directory must be fresh empty 0700")
        match = re.fullmatch(r":([0-9]+)(?:\.0)?", os.environ.get("DISPLAY", ""))
        require(match, "Display is not a private local Xvfb display")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.connect(b"\0/tmp/.X11-unix/X" + match[1].encode())
            pid, uid, _ = struct.unpack("3i", probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        display_identity = identity(pid)
        require(Path(display_identity["exe"]).name == "Xvfb" and uid == os.getuid()
                and display_identity["namespaces"] == namespaces(), "X server is not the owned namespace Xvfb")
        argv = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
        require(b"-auth" in argv and b"-nolisten" in argv and b"tcp" in argv,
                "Private Xvfb must use authorization and disable TCP")
        authority = Path(os.environ["XAUTHORITY"]).resolve(strict=True)
        require(authority == Path(os.fsdecode(argv[argv.index(b"-auth") + 1])).resolve(strict=True)
                and authority.is_relative_to(PROFILE)
                and authority.stat().st_uid == os.getuid()
                and stat.S_IMODE(authority.stat().st_mode) & 0o077 == 0,
                "Xauthority is not private to this profile")
        import dbus
        bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
        try:
            pid = int(bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus").GetConnectionUnixProcessID(
                "org.freedesktop.DBus", dbus_interface="org.freedesktop.DBus", timeout=3))
            bus_identity = identity(pid)
        finally:
            bus.close()
        require(bus_identity["namespaces"] == namespaces(), "Session bus escaped the private namespace")
        self.result["display"] = display_identity
        self.result["sessionBus"] = bus_identity
        with self.args.app.open("rb") as binary:
            digest = hashlib.file_digest(binary, "sha256").hexdigest()
        self.result["app"] = {"path": str(self.args.app), "sha256": digest}
        self.wm = sp.Popen(["openbox", "--sm-disable"], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        deadline = time.monotonic() + 8
        while not re.search(r"window id # 0x[1-9a-fA-F][0-9a-fA-F]*",
                            command("xprop", "-root", "_NET_SUPPORTING_WM_CHECK")):
            require(self.wm.poll() is None and time.monotonic() < deadline, "Private Openbox did not start")
            time.sleep(0.08)
        self.access_address = "unix:path=" + str(PROFILE / "access-bus")
        self.access_process = sp.Popen(["dbus-daemon", "--session", "--nofork", "--nopidfile",
                                        "--address=" + self.access_address, "--print-address=1"],
                                       stdout=sp.PIPE, stderr=sp.DEVNULL)
        require(select.select([self.access_process.stdout], [], [], 5)[0], "Private accessibility bus did not start")
        address = self.access_process.stdout.readline().decode().strip()
        require(address.split(",", 1)[0] == self.access_address, "Accessibility bus is not at its private path")
        self.access_process.stdout.close()
        require(namespaces(self.access_process.pid) == namespaces(), "Accessibility bus escaped the private namespace")
        command("xprop", "-root", "-f", "AT_SPI_BUS", "8s", "-set", "AT_SPI_BUS", address)
        self.access = Accessibility(address)
        self.save()

    def pointer(self):
        if self.xlib is None:
            self.xlib = ctypes.CDLL("libX11.so.6")
            self.xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.xlib.XOpenDisplay.restype = ctypes.c_void_p
            self.xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            self.xlib.XDefaultRootWindow.restype = ctypes.c_ulong
            self.xlib.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_uint)]
            self.xlib.XQueryPointer.restype = ctypes.c_int
            self.xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
            self.display = self.xlib.XOpenDisplay(os.environ["DISPLAY"].encode())
            require(self.display, "Cannot open the private X display for read-only pointer observation")
        root, child, x, y = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_int(), ctypes.c_int()
        wx, wy, mask = ctypes.c_int(), ctypes.c_int(), ctypes.c_uint()
        require(self.xlib.XQueryPointer(self.display, self.xlib.XDefaultRootWindow(self.display),
                ctypes.byref(root), ctypes.byref(child), ctypes.byref(x), ctypes.byref(y),
                ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(mask)), "Cannot observe the real X pointer")
        return {"point": [x.value, y.value], "mask": mask.value, "at": stamp()}

    def observe(self, host, phase, labels, confirmed_ids):
        observed = host.observe(phase)
        require(observed["ids"] == [self.ids[label] for label in labels],
                "Native authoritative session order or membership differs at " + phase)
        require(delete_receipts_complete(observed["deletePosts"], confirmed_ids),
                "Missing confirmed delete receipt at " + phase)
        self.save()
        return observed

    def quiet(self, host, phase, labels, confirmed_ids):
        # Two passive observations bound delayed accidental writes, with no retries
        # of user actions and no direct storage manipulation.
        self.observe(host, phase + "-before-settle", labels, confirmed_ids)
        time.sleep(0.6)
        self.observe(host, phase, labels, confirmed_ids)

    def selection_journey(self, ui, host):
        view = ui.snapshot("initial", "ABCD", capture=True)
        ui.click(view["labels"]["B"])
        view = ui.snapshot("plain-B", "ABCD", current="B")
        ui.click(view["labels"]["A"])
        view = ui.snapshot("plain-A", "ABCD", current="A")
        for phase, label, modifier, selected in (
            ("ctrl-add-C", "C", "Control_L", "AC"),
            ("shift-forward-D", "D", "Shift_L", "CD"),
            ("shift-reverse-B", "B", "Shift_L", "BC"),
            ("ctrl-remove-C", "C", "Control_L", "B"),
            ("ctrl-restore-C", "C", "Control_L", "BC"),
        ):
            ui.click(view["labels"][label], modifier)
            view = ui.snapshot(phase, "ABCD", multi=True, selected=selected, current="A", capture=True)
        ui.click(view["toggle"])
        ui.snapshot("done-clears-gesture-selection", "ABCD", current="A")
        self.quiet(host, "selection-only-zero-delete", "ABCD", [])

    def single_journey(self, ui, host):
        opener = ui.control("会话操作", description="F005 A")
        ui.click(opener)
        action = ui.control("删除…", roles=("menu item",))
        require(action.enabled == (self.args.expect == "supported"), "Single-delete capability gate is incorrect")
        self.result["singleDelete"] = action.evidence()
        self.result["singleDelete"]["contractObjectName"] = "deleteSessionAction"
        ui.capture("single-delete-menu", ui.nodes())
        if self.args.expect == "supported":
            ui.click(action)
            window, _, _ = ui.modal(1, "single-delete-cancel")
            self.observe(host, "single-modal-not-confirmed", "ABCD", [])
            ui.key("Escape", window=window)
            ui.dismissed(opener)
        else:
            require(action.states & ENABLED == 0, "Unsupported single delete is not fully disabled")
            ui.click(action, allow_disabled=True)
            time.sleep(0.2)
            require(not ui.named_window("删除会话"), "Disabled single delete opened a confirmation")
            ui.key("Escape")
            ui.focus(opener)
        ui.snapshot("single-action-preserves-IDs", "ABCD", current="A")
        self.quiet(host, "single-cancel-or-disabled-zero-delete", "ABCD", [])

    def explicit_selection(self, ui):
        ui.click(ui.control("多选"))
        view = ui.snapshot("explicit-multiselect-empty", "ABCD", multi=True, current="A")
        ui.click(view["boxes"]["B"])
        view = ui.snapshot("checkbox-select-B", "ABCD", multi=True, selected="B", current="A")
        ui.focus(view["boxes"]["B"])
        ui.click(view["labels"]["C"])
        view = ui.snapshot("multiselect-row-add-C", "ABCD", multi=True, selected="BC", current="A")
        ui.click(view["boxes"]["C"])
        ui.snapshot("checkbox-toggle-C-off", "ABCD", multi=True, selected="B", current="A")
        ui.click(ui.control("清除"))
        view = ui.snapshot("clear-selection", "ABCD", multi=True, current="A")
        for label, selected in (("B", "B"), ("C", "BC")):
            ui.click(view["boxes"][label])
            view = ui.snapshot("delete-pick-" + label, "ABCD", multi=True, selected=selected, current="A")
        ui.capture("bulk-selection-B-C", view["nodes"])
        return view

    def bulk_journey(self, ui, host):
        view = self.explicit_selection(ui)
        self.quiet(host, "bulk-selection-zero-delete", "ABCD", [])
        if self.args.expect == "unsupported":
            require(not view["delete"].enabled and view["delete"].states & ENABLED == 0 and view["hint"],
                    "Unsupported bulk delete or its visible reason is incorrect")
            ui.click(view["delete"], allow_disabled=True)
            time.sleep(0.2)
            require(not ui.named_window("删除会话"), "Disabled bulk delete opened a confirmation")
            ui.snapshot("unsupported-bulk-disabled", "ABCD", multi=True, selected="BC", current="A", capture=True)
            self.quiet(host, "unsupported-disabled-zero-delete", "ABCD", [])
            ui.click(view["toggle"])
            ui.snapshot("unsupported-finished", "ABCD", current="A")
            return "ABCD", []
        opener = view["delete"]
        ui.click(opener)
        window, cancel, _ = ui.modal(2, "bulk-cancel")
        self.observe(host, "bulk-modal-not-confirmed", "ABCD", [])
        ui.click(cancel, window=window)
        ui.dismissed(opener)
        view = ui.snapshot("bulk-cancel-preserves-selection", "ABCD", multi=True, selected="BC", current="A", capture=True)
        self.quiet(host, "bulk-cancel-zero-delete", "ABCD", [])
        ui.click(view["delete"])
        window, _, confirm = ui.modal(2, "bulk-confirm")
        self.observe(host, "immediately-before-confirm", "ABCD", [])
        ui.click(confirm, window=window)
        ui.dismissed()
        confirmed_ids = {self.ids[label] for label in "BC"}
        survivors = [self.ids[label] for label in "AD"]
        def deleted():
            value = host.observe("await-native-delete-receipts")
            complete = delete_receipts_complete(value["deletePosts"], confirmed_ids)
            require([sid for sid in value["ids"] if sid not in confirmed_ids] == survivors,
                    "An unselected session disappeared or changed order")
            return complete and value["ids"] == survivors
        ui.wait("native strict deletion receipts and survivors", deleted)
        ui.deletion_results("BC", "bulk-visible-receipts")
        view = ui.snapshot("only-B-C-deleted", "AD", multi=True, selected=(), current="A", capture=True)
        search = ui.wait("sidebar search focus target", lambda: ui.one(ui.nodes(), SEARCH))
        ui.focus(search)
        ui.click(view["toggle"])
        ui.snapshot("done-after-bulk-delete", "AD", current="A")
        self.quiet(host, "confirmed-only-selected-IDs", "AD", confirmed_ids)
        return "AD", confirmed_ids

    def run(self):
        self.setup()
        host = Host(self, "seed")
        self.ids = host.ids
        self.observe(host, "seed-before-desktop", "ABCD", [])
        ui = Desktop(self, host, "seed")
        self.selection_journey(ui, host)
        self.single_journey(ui, host)
        survivors, confirmed_ids = self.bulk_journey(ui, host)
        ui.close()
        self.quiet(host, "desktop-closed-no-extra-delete", survivors, confirmed_ids)
        host.stop()
        cold = Host(self, "reopen")
        self.observe(cold, "cold-host-before-desktop", survivors, [])
        reopened = Desktop(self, cold, "reopen")
        reopened.snapshot("cold-retained-survivors", survivors, capture=True)
        self.quiet(cold, "cold-desktop-no-extra-delete", survivors, [])
        reopened.close()
        self.observe(cold, "cold-desktop-closed", survivors, [])
        cold.stop()
        self.result.update(status="pass", positiveDeletionCoverage=self.args.expect == "supported",
                           outcome="supported-deletion" if self.args.expect == "supported" else "unsupported-controls-only",
                           survivingIds=[self.ids[label] for label in survivors])

    def finish(self):
        # Normal exit is required above. Signals are failure-only cleanup, never a
        # passing substitute for a desktop WM close or Host's stop command.
        for name, child in [("desktop", ui.child) for ui in self.desktops] + [("host", host.child) for host in self.hosts]:
            if child.poll() is None:
                if name == "host":
                    try:
                        child.stdin.write(b'{"op":"stop"}\n')
                        child.stdin.flush()
                        child.wait(timeout=5)
                    except (BrokenPipeError, ValueError, sp.TimeoutExpired):
                        pass
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=4)
                    except sp.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=4)
                self.result["exits"].append({"name": name, "pid": child.pid,
                                             "method": "failure-cleanup", "returncode": child.returncode})
            for stream in (child.stdin, child.stdout):
                if stream is not None and not stream.closed:
                    stream.close()
        if self.access:
            self.access.bus.close()
        if self.display:
            self.xlib.XCloseDisplay(self.display)
        for child in (self.wm, self.access_process):
            if child and child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except sp.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=4)
        self.save()


def attest():
    require(os.environ.get("F005_STAGE") in ("bootstrap", "exercise"), "Use the isolated launcher")
    current = namespaces()
    outer = {name: os.environ.get("F005_OUTER_" + name.upper(), "") for name in NAMESPACES}
    require(all(re.fullmatch(name + r":\[[0-9]+\]", outer[name]) and current[name] != outer[name]
                for name in NAMESPACES),
            "Launcher did not isolate mount, network, PID, user, IPC and UTS namespaces")
    links = json.loads(command("ip", "-j", "link", "show"))
    require(len(links) == 1 and links[0]["ifname"] == "lo" and "UP" in links[0]["flags"],
            "Host and desktop require a loopback-only private network")
    routes = json.loads(command("ip", "-j", "route", "show", "table", "all"))
    require(all(route.get("dev") == "lo" and "gateway" not in route for route in routes),
            "Private network exposes an external route")
    for key, directory in PROFILE_DIRS.items():
        require(os.environ.get(key) == str(PROFILE / "desktop" / directory), "Inherited personal profile: " + key)
    require(not os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("GXDE_DSH_LAUNCH_URL"),
            "Launcher inherited a desktop or login capability")
    require(os.environ.get("F005_MODULES") == str(GUEST_MODULES), "Host modules escaped their read-only mount")
    return current


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", required=True, choices=("supported", "unsupported"))
    parser.add_argument("--app", required=True, type=Path, help="Already installed bin/gxde-aios-desktop ELF")
    parser.add_argument("--modules", required=True, type=Path, help="Unmodified native Host node_modules")
    parser.add_argument("--gxtk-prefix", required=True, type=Path, help="Supplied installed GXTK7/Qt prefix (read-only)")
    parser.add_argument("--node", type=Path, help="Node ELF from the selected installation (default: modules/node/bin/node)")
    parser.add_argument("--artifacts", required=True, type=Path, help="Private evidence parent; a fresh run subdirectory is created")
    return parser.parse_args()


def launch(args):
    require(sys.platform == "linux", "This journey measures Linux/X11 only")
    for name in ("bwrap", "ip", "xvfb-run", "Xvfb", "xauth", "dbus-run-session", "dbus-daemon",
                 "openbox", "xdotool", "xprop"):
        require(shutil.which(name, path="/usr/bin:/bin"), "Missing isolated test prerequisite: " + name)
    for name in ("dbus", "PIL.ImageGrab"):
        require(importlib.util.find_spec(name), "Missing system Python prerequisite: " + name)
    for key in ("app", "modules", "gxtk_prefix"):
        path = getattr(args, key)
        require(path.is_absolute(), "--" + key.replace("_", "-") + " must be absolute")
        setattr(args, key, path.resolve(strict=True))
    require(args.app.name == "gxde-aios-desktop" and args.app.parent.name == "bin"
            and os.access(args.app, os.X_OK), "--app must be the installed bin/gxde-aios-desktop, not a build or script")
    prefix = args.app.parent.parent
    entry = prefix / "share/applications/gxde-aios-desktop.desktop"
    config = configparser.ConfigParser(interpolation=None)
    require(config.read(entry) and config["Desktop Entry"].get("Exec") == "gxde-aios-desktop --chat",
            "Installed Chat desktop entry is missing or does not match the shipping --chat contract")
    require((HERE / "host.mjs").is_file(), "Missing shared session_deletion/host.mjs")
    require((args.modules / "@deepseek-ai/dsh/package.json").is_file(), "Missing unmodified first-party Host package")
    qml = args.gxtk_prefix / "lib/qt6/qml"
    require((qml / "QtQuick/Controls/Gxde/qmldir").is_file(), "Supplied native GXTK7 QML installation is missing")
    args.node = (args.node or args.modules / "node/bin/node").resolve(strict=True)
    require(args.node.is_relative_to(args.modules), "Node and Host packages must come from the same installation")
    for binary in (args.app, args.node):
        with binary.open("rb") as source:
            require(source.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "App and Node must be real executable ELFs")
    args.artifacts = args.artifacts.resolve()
    require(not any(args.artifacts.is_relative_to(path) for path in (HERE.parents[1], prefix, args.modules, args.gxtk_prefix)),
            "Evidence must not be written into source, installation or shared dependencies")
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="f005-" + args.expect + "-", dir=args.artifacts))
    guest_node = str(GUEST_MODULES / args.node.relative_to(args.modules))
    env = {"PATH": "/usr/bin:/bin", "LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8", "LANGUAGE": "zh_CN",
           "F005_STAGE": "bootstrap", "F005_MODULES": str(GUEST_MODULES), "PYTHONDONTWRITEBYTECODE": "1",
           "USER": "f005-private", "LOGNAME": "f005-private", "USERPROFILE": str(PROFILE / "desktop/home"),
           "DSH_HOME": str(PROFILE / "desktop/dsh"), "DSH_AGENTS_HOME": str(PROFILE / "desktop/agents"),
           "TMPDIR": str(PROFILE / "tmp"), "XDG_CONFIG_DIRS": str(PROFILE / "config-dirs"),
           "XDG_DATA_DIRS": str(prefix / "share") + ":/usr/share",
           "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1",
           "QT_AUTO_SCREEN_SCALE_FACTOR": "0", "QT_ACCESSIBILITY": "1", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
           "QML_IMPORT_PATH": str(qml), "QML2_IMPORT_PATH": str(qml),
           "LD_LIBRARY_PATH": str(args.gxtk_prefix / "lib"),
           "GTK_USE_PORTAL": "0", "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true",
           "NO_PROXY": "127.0.0.1,localhost", "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/run/no-system-bus"}
    env.update({key: str(PROFILE / "desktop" / directory) for key, directory in PROFILE_DIRS.items()})
    env.update({"F005_OUTER_" + name.upper(): value for name, value in namespaces().items()})
    argv = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--clearenv", "--cap-drop", "ALL",
            "--ro-bind", "/usr", "/usr"]
    for path in ("/bin", "/sbin", "/lib", "/lib64"):
        if Path(path).is_symlink():
            argv += ["--symlink", os.readlink(path), path]
        elif Path(path).exists():
            argv += ["--ro-bind", path, path]
    argv += ["--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/dev/shm",
             "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/mnt", "--dir", str(PROFILE),
             "--ro-bind", str(HERE), "/mnt/test", "--ro-bind", str(args.modules), str(GUEST_MODULES),
             "--ro-bind", str(prefix), str(prefix), "--ro-bind", str(args.gxtk_prefix), str(args.gxtk_prefix),
             "--bind", str(output), "/mnt/evidence", "--chdir", str(PROFILE)]
    for key, value in env.items():
        argv += ["--setenv", key, value]
    argv += ["--", "/usr/bin/python3", "-B", "/mnt/test/ui.py", "--expect", args.expect,
             "--app", str(args.app), "--modules", str(GUEST_MODULES), "--gxtk-prefix", str(args.gxtk_prefix),
             "--node", guest_node, "--artifacts", "/mnt/evidence"]
    child = sp.Popen(argv, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                     env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}, start_new_session=True)
    timed_out = False
    try:
        code = child.wait(timeout=240)
    except sp.TimeoutExpired:
        timed_out = True
        os.killpg(child.pid, signal.SIGKILL)
        code = child.wait(timeout=5)
    if not (output / "result.json").exists():
        (output / "result.json").write_text(json.dumps({"status": "failed", "expect": args.expect,
            "positiveDeletionCoverage": False, "failure": "isolated-launcher-exit", "exitCode": code,
            "timedOut": timed_out}) + "\n", encoding="utf-8")
    (output / "launcher.json").write_text(json.dumps({"exitCode": code, "timedOut": timed_out}) + "\n", encoding="utf-8")
    print(f"F005 {args.expect}: {'PASS' if code == 0 else 'FAIL'}; evidence: {output}")
    return 0 if code == 0 else 1


def main():
    os.umask(0o077)
    args = arguments()
    stage = os.environ.get("F005_STAGE")
    if not stage:
        return launch(args)
    attest()
    if stage == "bootstrap":
        for path in (*[PROFILE / "desktop" / value for value in PROFILE_DIRS.values()],
                     PROFILE / "desktop/dsh", PROFILE / "desktop/agents", PROFILE / "tmp", PROFILE / "config-dirs"):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ["F005_STAGE"] = "exercise"
        os.execvp("dbus-run-session", ["dbus-run-session", "--", "xvfb-run", "-a", "-s",
                   "-screen 0 1440x1000x24 -dpi 96 -nolisten tcp -noreset",
                   sys.executable, "-B", str(HERE / "ui.py"), *sys.argv[1:]])
    require(stage == "exercise" and args.artifacts == Path("/mnt/evidence")
            and args.modules == GUEST_MODULES, "Private actor arguments escaped the launcher")
    driver = Driver(args)
    try:
        driver.run()
    except Exception as error:
        driver.result.update(status="failed", positiveDeletionCoverage=False,
                             failure={"type": type(error).__name__,
                                      "reason": str(error) if isinstance(error, AssertionError) else "private operation failed; child output withheld"})
    finally:
        driver.finish()
    return 0 if driver.result["status"] == "pass" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        # Never emit a traceback, subprocess environment, Host line, or DBus payload.
        print("F005 failed: " + (str(error) if isinstance(error, AssertionError) else type(error).__name__), file=sys.stderr)
        sys.exit(1)
