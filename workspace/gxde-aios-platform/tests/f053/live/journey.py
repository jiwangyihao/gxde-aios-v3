#!/usr/bin/python3
"""Private native-Wayland Portal journey; run only through private-session.sh.

Input is delivered by the compositor, never by the Qt observer. This file checks
journey/lifetime invariants; audit.py separately judges the committed buffers.
"""

import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import traceback


EVIDENCE = Path("/evidence")
RUNTIME = Path("/run/f053")
HOME = Path("/tmp/f053-home")
LAB = Path("/lab/usr/bin")
APP = "/probe/gxde-aios-desktop"
OBSERVER = "/probe/placement.so"
SERVER_OBSERVER = "/probe/server-trace.so"
from audit import APP_ID, CAPTIONS, TITLE, EvidenceError, Reference, arguments
NAMESPACES = ("mnt", "net", "pid", "ipc")
# Both native windowed outputs advertise 1280x720. The manually resized
# client (including decorations) fits the smaller 640x360 logical output.
SIZE = (520, 268)
OUTPUTS = {"WL-1": (1280, 720, 1, 0), "WL-2": (1280, 720, 2, 1280)}
CALL = re.compile(r"\b([a-zA-Z_][a-zA-Z_0-9]*)[@#](\d+)\.([a-zA-Z_0-9]+)\((.*)\)")
SERVER_NAME = re.compile(r"server-([1-9][0-9]*)-([1-9][0-9]*)\.wire")


class JourneyError(RuntimeError):
    pass


def json_file(path, value):
    temporary = path.with_suffix(path.suffix + ".new")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def namespaces(pid):
    return {name: os.readlink(f"/proc/{pid}/ns/{name}") for name in NAMESPACES}


def process_info(pid):
    pid = os.getpid() if pid == "self" else int(pid)
    status = {}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in {"Name", "Uid", "Gid", "NSpid", "CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb", "NoNewPrivs"}:
            status[key] = value.strip()
    return {"pid": pid, "executable": os.readlink(f"/proc/{pid}/exe"),
            "namespaces": namespaces(pid), "status": status}


class Wire:
    """One real wl_client's objects, lifetimes and configuration receipts."""

    CONFIG_FIELDS = ("scale", "transform", "source", "destination", "geometry", "offset", "decoration")

    def __init__(self, path, expected_peer):
        self.path = path
        self.file = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")
        info = os.fstat(self.file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            self.file.close()
            raise JourneyError(f"server trace is not a private regular file: {path}")
        self.record = {"trace": path.name, "fileDevice": info.st_dev, "fileInode": info.st_ino,
                       "peer": None, "completeWireEnd": 0, "closed": False}
        self.expected_peer = expected_peer
        self.peer = None
        self.closed = False
        self.tail = b""
        self.end = 0
        self.generations = {1: 1}
        self.surfaces = {}
        self.xdg = {}
        self.toplevels = {}
        self.buffers = {}
        self.viewports = {}
        self.fractional_scales = {}
        self.decorations = {}
        self.output_names = {}
        self.xdg_outputs = {}
        self.frames = {}
        self.syncs = {}
        self.lifecycle = []

    def update(self):
        info = self.path.stat()
        if ((info.st_dev, info.st_ino) != (self.record["fileDevice"], self.record["fileInode"])
                or info.st_size < self.file.tell()):
            raise JourneyError("selected server trace was replaced or truncated")
        data = self.tail + self.file.read()
        boundary = data.rfind(b"\n") + 1
        self.tail = data[boundary:]
        for line in data[:boundary].splitlines(keepends=True):
            self.end += len(line)
            self.record["completeWireEnd"] = self.end
            text = line.decode("utf-8")
            if self.peer is None:
                if not text.startswith("# f053-peer "):
                    raise JourneyError("server trace lacks its peer header")
                peer = json.loads(text[len("# f053-peer "):])
                if not isinstance(peer, dict):
                    raise JourneyError("server trace peer header is not an object")
                for key, expected in self.expected_peer.items():
                    if key not in {"pid", "serial", "exeDev", "exeIno"} and key not in peer:
                        continue
                    if type(peer.get(key)) is not int or peer[key] != expected:
                        raise JourneyError(f"server trace peer mismatch: {key}")
                self.peer = peer
                self.record["peer"] = peer
                continue
            if text.startswith("# f053-error"):
                raise JourneyError(text.rstrip())
            if self.closed:
                raise JourneyError("server trace has records after its client destroy marker")
            if text.startswith("# f053-peer-end "):
                peer = json.loads(text[len("# f053-peer-end "):])
                if not isinstance(peer, dict) or any(type(peer.get(key)) is not int or peer[key] != self.peer[key]
                                                     for key in ("pid", "serial")):
                    raise JourneyError("server trace destroy marker has a different peer")
                self.closed = True
                self.record["closed"] = True
                self.record["closedWireEnd"] = self.end
                for surface in self.surfaces.values():
                    if not surface["destroyed"]:
                        self.unmap(surface, "wl_client.destroy")
                continue
            match = CALL.search(text)
            if match is None:
                raise JourneyError("unrecognized record in authoritative server trace")
            interface, object_id, method, args = match.groups()
            self.event(interface, int(object_id), method, arguments(args), "->" in text[:match.start()])

    def object_key(self, object_id):
        return object_id, self.generations[object_id]

    def event(self, interface, object_id, method, values, outgoing):
        refs = [value for value in values if isinstance(value, Reference)]
        for reference in refs:
            if reference.new:
                self.generations[reference.ident] = self.generations.get(reference.ident, 0) + 1
        ids = {reference.interface: reference.ident for reference in refs}
        if interface == "wl_display" and method == "error" and not outgoing:
            raise JourneyError(f"native Wayland protocol error: {values!r}")
        if outgoing and interface == "wl_display" and method == "sync":
            callback = ids["wl_callback"]
            self.syncs[callback] = (self.generations[callback], [
                self.receipt_state(surface) for surface in self.surfaces.values()
                if not surface["destroyed"] and surface["buffer"] is not None and surface["role"] is not None
            ])
        elif outgoing and interface == "wl_compositor" and method == "create_surface":
            ident = ids["wl_surface"]
            self.surfaces[ident] = {
                "id": ident, "generation": self.generations[ident], "outputs": set(),
                "buffer": None, "pendingBuffer": None, "hasAttach": False, "frames": [],
                "state": {"scale": 1, "transform": 0, "source": None, "destination": None,
                          "geometry": None, "offset": (0, 0), "decoration": None},
                "pendingState": {}, "configuration": None, "configurationGeneration": 0, "mapGeneration": 0,
                "lastContentCommit": 0, "lastCommit": 0, "receipt": None,
                "enterEnd": 0, "destroyed": False, "title": None, "appId": None,
                "xdg": None, "role": None, "fractionalScale": None,
            }
        elif outgoing and interface == "xdg_wm_base" and method == "get_xdg_surface":
            surface = self.surfaces[ids["wl_surface"]]
            self.xdg[ids["xdg_surface"]] = surface
            surface["xdg"] = self.object_key(ids["xdg_surface"])
        elif outgoing and interface == "xdg_surface" and method == "get_toplevel":
            surface = self.xdg[object_id]
            self.toplevels[ids["xdg_toplevel"]] = surface
            surface["role"] = self.object_key(ids["xdg_toplevel"])
            surface["title"] = surface["appId"] = None
        elif outgoing and interface == "xdg_toplevel" and method in ("set_title", "set_app_id"):
            surface = self.toplevels.get(object_id)
            if surface is not None:
                surface["title" if method == "set_title" else "appId"] = values[0]
        elif outgoing and interface == "xdg_surface" and method == "set_window_geometry":
            self.xdg[object_id]["pendingState"]["geometry"] = tuple(values)
        elif outgoing and interface == "wl_shm_pool" and method == "create_buffer":
            ident = ids["wl_buffer"]
            self.buffers[ident] = {"id": ident, "generation": self.generations[ident],
                                   "shape": tuple(values[2:6])}
        elif outgoing and interface == "wl_buffer" and method == "destroy":
            self.buffers.pop(object_id, None)
        elif interface == "wl_output" and method == "name" and not outgoing:
            self.output_names[self.object_key(object_id)] = values[0]
        elif outgoing and method == "get_xdg_output" and "zxdg_output_v1" in ids:
            self.xdg_outputs[ids["zxdg_output_v1"]] = self.object_key(ids["wl_output"])
        elif interface == "zxdg_output_v1" and method == "name" and not outgoing:
            self.output_names[self.xdg_outputs[object_id]] = values[0]
        elif outgoing and interface == "wp_viewporter" and method == "get_viewport":
            self.viewports[ids["wp_viewport"]] = self.surfaces[ids["wl_surface"]]
        elif outgoing and interface == "wp_viewport":
            surface = self.viewports[object_id]
            if method in ("set_source", "set_destination"):
                value = tuple(item if type(item) is int else float(item) for item in values)
                surface["pendingState"]["source" if method == "set_source" else "destination"] = (
                    None if all(item == -1 for item in value) else value)
            elif method == "destroy":
                surface["pendingState"].update(source=None, destination=None)
                del self.viewports[object_id]
        elif outgoing and interface == "wp_fractional_scale_manager_v1" and method == "get_fractional_scale":
            self.fractional_scales[ids["wp_fractional_scale_v1"]] = self.surfaces[ids["wl_surface"]]
        elif interface == "wp_fractional_scale_v1" and method == "preferred_scale" and not outgoing:
            self.fractional_scales[object_id]["fractionalScale"] = values[0]
        elif outgoing and interface == "wp_fractional_scale_v1" and method == "destroy":
            self.fractional_scales.pop(object_id, None)
        elif outgoing and interface == "zxdg_decoration_manager_v1" and method == "get_toplevel_decoration":
            self.decorations[ids["zxdg_toplevel_decoration_v1"]] = self.toplevels[ids["xdg_toplevel"]]
        elif outgoing and interface == "org_kde_kwin_server_decoration_manager" and method == "create":
            self.decorations[ids["org_kde_kwin_server_decoration"]] = self.surfaces[ids["wl_surface"]]
        elif interface in {"zxdg_toplevel_decoration_v1", "org_kde_kwin_server_decoration"}:
            if not outgoing and method in {"configure", "mode"}:
                self.decorations[object_id]["pendingState"]["decoration"] = (interface, values[0])
            elif outgoing and method in {"destroy", "release"}:
                surface = self.decorations.pop(object_id)
                surface["pendingState"]["decoration"] = None
        elif interface == "wl_surface" and object_id in self.surfaces:
            surface = self.surfaces[object_id]
            if method == "enter" and not outgoing:
                surface["outputs"].add(self.object_key(ids["wl_output"]))
                surface["enterEnd"] = self.end
            elif method == "leave" and not outgoing:
                surface["outputs"].discard(self.object_key(ids["wl_output"]))
            elif method == "attach" and outgoing:
                surface["hasAttach"] = True
                if values[0] is None:
                    surface["pendingBuffer"] = None
                else:
                    ident = values[0].ident
                    buffer = self.buffers.get(ident)
                    if buffer is None:
                        buffer = {"id": ident, "generation": self.generations[ident], "shape": None}
                    surface["pendingBuffer"] = buffer
                if any(values[1:3]):
                    surface["pendingState"]["offsetDelta"] = tuple(values[1:3])
            elif method == "offset" and outgoing:
                surface["pendingState"]["offsetDelta"] = tuple(values)
            elif method in {"set_buffer_scale", "set_buffer_transform"} and outgoing:
                surface["pendingState"]["scale" if method == "set_buffer_scale" else "transform"] = values[0]
            elif method == "frame" and outgoing:
                surface["frames"].append(self.object_key(ids["wl_callback"]))
            elif method == "commit" and outgoing:
                self.commit_surface(surface)
            elif method == "destroy" and outgoing:
                self.unmap(surface, "wl_surface.destroy")
                surface["destroyed"] = True
        elif interface == "wl_callback" and method == "done" and not outgoing:
            pending = self.frames.pop(object_id, None)
            if pending:
                self.acknowledge("frame-done", object_id, *pending)
            pending = self.syncs.pop(object_id, None)
            if pending:
                generation, states = pending
                for state in states:
                    self.acknowledge("display-sync-done", object_id, generation, state)
        if outgoing and method == "destroy" and interface in {"xdg_surface", "xdg_toplevel"}:
            surface = (self.xdg if interface == "xdg_surface" else self.toplevels).pop(object_id, None)
            if surface is not None:
                self.unmap(surface, interface + ".destroy")
                surface["role"] = None
                surface["title"] = surface["appId"] = None
                surface["state"]["decoration"] = None
                surface["pendingState"].pop("decoration", None)
                if interface == "xdg_surface":
                    surface["xdg"] = None

    def unmap(self, surface, kind):
        self.lifecycle.append({"kind": kind, "wireEnd": self.end, "surface": self.identity(surface)})
        surface["outputs"].clear()
        surface["enterEnd"] = 0
        surface["buffer"] = surface["pendingBuffer"] = surface["receipt"] = None
        surface["hasAttach"] = False
        surface["frames"].clear()
        surface["configuration"] = None
        surface["mapGeneration"] += 1
        surface["state"].update(geometry=None, offset=(0, 0))
        surface["pendingState"].pop("geometry", None)
        surface["lastContentCommit"] = 0

    def commit_surface(self, surface):
        pending = surface["pendingState"]
        delta = pending.pop("offsetDelta", (0, 0))
        surface["state"]["offset"] = tuple(old + change for old, change in zip(surface["state"]["offset"], delta))
        surface["state"].update(pending)
        pending.clear()
        if surface["hasAttach"]:
            buffer = surface["pendingBuffer"]
            surface["hasAttach"] = False
            surface["pendingBuffer"] = None
            if buffer is None:
                self.unmap(surface, "null-buffer-commit")
            else:
                surface["buffer"] = buffer
                surface["lastContentCommit"] = self.end
        surface["lastCommit"] = self.end
        buffer = surface["buffer"]
        configuration = None
        if buffer is not None and buffer["shape"] is not None and surface["role"] is not None:
            configuration = (surface["mapGeneration"], surface["xdg"], surface["role"], buffer["shape"],
                             *(surface["state"][key] for key in self.CONFIG_FIELDS))
        if configuration != surface["configuration"]:
            surface["configurationGeneration"] += 1
            surface["configuration"] = configuration
        state = self.receipt_state(surface)
        for callback, generation in surface["frames"]:
            self.frames[callback] = (generation, state)
        surface["frames"].clear()

    @staticmethod
    def receipt_state(surface):
        return (surface, surface["mapGeneration"], surface["configurationGeneration"], surface["configuration"],
                surface["lastCommit"], surface["lastContentCommit"], surface["buffer"])

    def acknowledge(self, kind, callback, generation, state):
        surface, mapped, configured, configuration, commit, content, buffer = state
        if (self.closed or surface["destroyed"] or configuration is None
                or mapped != surface["mapGeneration"] or configured != surface["configurationGeneration"]):
            return
        previous = surface["receipt"]
        if previous is None or previous["commitEnd"] <= commit:
            surface["receipt"] = {"kind": kind, "callback": callback, "callbackGeneration": generation,
                                  "commitEnd": commit, "contentCommitEnd": content, "wireEnd": self.end,
                                  "mapGeneration": mapped, "configurationGeneration": configured,
                                  "configuration": configuration, "buffer": buffer}

    @staticmethod
    def identity(surface):
        return {"id": surface["id"], "generation": surface["generation"]}

    def portal(self):
        if self.closed:
            return None
        candidates = [surface for surface in self.surfaces.values()
                      if surface["title"] in CAPTIONS and surface["appId"] == APP_ID
                      and not surface["destroyed"] and surface["buffer"] is not None and surface["role"] is not None]
        if len(candidates) > 1:
            raise JourneyError("multiple mapped Portal roles in one native client connection")
        return candidates[0] if candidates else None

    def snapshot(self):
        surface = self.portal()
        if surface is None:
            return {"surface": None, "outputs": [], "receipt": None}
        receipt = surface["receipt"]
        if receipt is not None and (receipt["configurationGeneration"] != surface["configurationGeneration"]
                                    or receipt["mapGeneration"] != surface["mapGeneration"]):
            receipt = None
        return {"surface": self.identity(surface), "role": surface["role"], "mapGeneration": surface["mapGeneration"],
                "outputs": sorted(self.output_names.get(key, f"unknown-wl_output-{key[0]}-{key[1]}")
                                  for key in surface["outputs"]),
                "title": surface["title"], "appId": surface["appId"], "buffer": surface["buffer"],
                "configuration": surface["configuration"], "configurationGeneration": surface["configurationGeneration"],
                "fractionalScale": surface["fractionalScale"], "lastContentCommit": surface["lastContentCommit"],
                "lastCommit": surface["lastCommit"], "enterEnd": surface["enterEnd"], "receipt": receipt,
                "receiptEquivalentToLatestCommit": receipt is not None and receipt["commitEnd"] < surface["lastCommit"]}


class ServerTraces:
    """Discover independent files, then pin the uniquely identified Portal client."""

    def __init__(self, actor, server_pid):
        self.actor = actor
        executable = Path(f"/proc/{actor['pid']}/exe").stat()
        approved = Path(APP).stat()
        if (executable.st_dev, executable.st_ino) != (approved.st_dev, approved.st_ino):
            raise JourneyError("launched process does not match the approved native desktop inode")
        self.expected_peer = {"pid": actor["pid"], "exeDev": executable.st_dev, "exeIno": executable.st_ino,
                              "uid": os.getuid(), "gid": os.getgid(), "serverPid": server_pid}
        self.wires = {}
        self.selected = None
        actor["entry"]["serverTraces"] = []
        actor["entry"]["clientDiagnosticTrace"] = actor["entry"]["stderr"]

    def update(self):
        for path in EVIDENCE.glob(f"server-{self.actor['pid']}-*.wire"):
            if path.name in self.wires:
                continue
            match = SERVER_NAME.fullmatch(path.name)
            if match is None or int(match[1]) != self.actor["pid"]:
                raise JourneyError("invalid server trace filename for the authenticated process")
            wire = Wire(path, dict(self.expected_peer, serial=int(match[2])))
            self.wires[path.name] = wire
            self.actor["entry"]["serverTraces"].append(wire.record)
        for wire in self.wires.values():
            wire.update()
        candidates = [wire for wire in self.wires.values() if wire.portal() is not None]
        if len(candidates) > 1:
            raise JourneyError("Portal identity is ambiguous across native client connections")
        if candidates:
            if self.selected is None:
                self.selected = candidates[0]
                self.actor["entry"]["authoritativeTrace"] = self.selected.record
            elif self.selected is not candidates[0]:
                raise JourneyError("Portal changed native client connection; traces cannot be joined")

    @property
    def name(self):
        return self.selected.path.name if self.selected is not None else None

    @property
    def peer(self):
        return self.selected.peer if self.selected is not None else None

    @property
    def end(self):
        return self.selected.end if self.selected is not None else 0

    @property
    def lifecycle(self):
        return self.selected.lifecycle if self.selected is not None else []

    def snapshot(self):
        return self.selected.snapshot() if self.selected is not None else {"surface": None, "outputs": [], "receipt": None}

    def close(self):
        for wire in self.wires.values():
            wire.record["finalWireBytes"] = os.fstat(wire.file.fileno()).st_size
            wire.file.close()


class Observer:
    def __init__(self, channel, actor, wire):
        self.channel = channel
        self.actor = actor
        self.wire = wire
        self.pending = False
        self.last = None
        self.sample_time = None
        self.credentials = None
        self.sequence = 0
        self.raw = (EVIDENCE / (actor["name"] + ".qt.jsonl")).open("wb", buffering=0)

    def sample(self, timeout=0.3):
        if self.actor["process"].poll() is not None:
            return None
        self.channel.settimeout(timeout)
        if not self.pending:
            self.channel.send(b"s")
            self.pending = True
        try:
            packet, ancillary, flags, _ = self.channel.recvmsg(64 * 1024, socket.CMSG_SPACE(struct.calcsize("3i")))
        except socket.timeout:
            return None
        self.pending = False
        if not packet or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
            raise JourneyError("observer packet ended or was truncated")
        credentials = [struct.unpack("3i", value[:struct.calcsize("3i")])
                       for level, kind, value in ancillary
                       if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS]
        if credentials != [(self.actor["pid"], os.getuid(), os.getgid())]:
            raise JourneyError(f"observer SCM_CREDENTIALS mismatch: {credentials!r}")
        self.raw.write(packet + b"\n")
        sample = json.loads(packet)
        if sample.get("pid") != self.actor["pid"]:
            raise JourneyError("observer JSON PID differs from kernel sender PID")
        self.sequence += 1
        self.credentials = {"pid": credentials[0][0], "uid": credentials[0][1], "gid": credentials[0][2]}
        self.last = sample
        self.sample_time = time.monotonic()
        self.wire.update()
        return sample

    def close(self):
        self.channel.close()
        self.raw.close()
        self.wire.close()


class Journey:
    def __init__(self):
        self.started = time.monotonic()
        self.deadline = self.started + 70
        self.actors = []
        self.observers = []
        self.stages = []
        self.base_env = dict(os.environ)
        self.inner_env = None
        self.sequence = 0
        self.baseline_surface = None
        self.baseline_end = None
        self.baseline_size = None
        self.data = {
            "schema": 1, "title": TITLE, "startedUnix": time.time(),
            "mode": "headless-labwc -> native-Wayland-labwc -> stock --portal",
            "bufferQuality": "not decided here; audit.py consumes one authoritative server trace per native client",
            "limits": ["wayland-no-application-global-position-restore",
                       "reopened-and-cold-output-selection-is-compositor-policy-not-hot-move-evidence"],
            "requested": {"outputs": OUTPUTS, "userResize": SIZE},
            "actions": [], "processes": [], "failures": [], "cleanup": [],
        }

    def save(self):
        json_file(EVIDENCE / "stages.json", self.stages)
        json_file(EVIDENCE / "journey.json", self.data)

    def fail(self, kind, **details):
        failure = {"kind": kind, **details}
        if failure not in self.data["failures"]:
            self.data["failures"].append(failure)
        return kind

    def require(self, condition, message):
        if not condition:
            raise JourneyError(message)

    def remaining(self, limit):
        if time.monotonic() >= self.deadline:
            raise JourneyError("bounded journey deadline reached")
        return min(limit, self.deadline - time.monotonic())

    def action(self, kind, **details):
        entry = {"kind": kind, "atSeconds": time.monotonic() - self.started, **details}
        self.data["actions"].append(entry)
        return entry

    def spawn(self, name, argv, env, pass_fds=()):
        stdout_path = EVIDENCE / (name + ".stdout")
        stderr_path = EVIDENCE / (name + (".wire" if env.get("WAYLAND_DEBUG") == "client" else ".stderr"))
        entry = {"name": name, "argv": argv, "stdout": stdout_path.name, "stderr": stderr_path.name,
                 "startedSeconds": time.monotonic() - self.started, "exit": None,
                 "environment": {key: value for key, value in env.items()
                                 if key.startswith(("QT_", "QSG_", "WLR_", "WAYLAND_", "XDG_", "LABWC_"))
                                 or key in {"LD_PRELOAD", "GXDE_TEST_PLACEMENT_FD", "HOME", "DBUS_SESSION_BUS_ADDRESS"}}}
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
            process = subprocess.Popen(argv, env=env, cwd="/tmp", stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=err, pass_fds=pass_fds, start_new_session=True)
        entry["pid"] = process.pid
        actor = {"name": name, "pid": process.pid, "process": process, "entry": entry}
        self.actors.append(actor)
        self.data["processes"].append(entry)
        return actor

    def record_exit(self, actor):
        code = actor["process"].poll()
        if code is not None and actor["entry"]["exit"] is None:
            actor["entry"]["exit"] = code
            actor["entry"]["exitedSeconds"] = time.monotonic() - self.started
        return code

    def run(self, label, argv, env=None, check=True, timeout=4):
        self.sequence += 1
        actor = self.spawn(f"{self.sequence:02d}-{label}", argv, env or self.inner_env or self.base_env)
        try:
            actor["process"].wait(timeout=self.remaining(timeout))
        except subprocess.TimeoutExpired:
            self.stop(actor, "command-timeout")
            raise JourneyError(f"command timed out: {label}")
        code = self.record_exit(actor)
        if check and code != 0:
            raise JourneyError(f"{label} exited {code}; see {actor['entry']['stderr']}")
        return actor

    def inspect_actor(self, actor):
        observed = process_info(actor["pid"])
        self.require(observed["namespaces"] == namespaces("self"), "actor escaped private namespaces")
        for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
            self.require(int(observed["status"][key], 16) == 0, f"actor retains {key}")
        actor["entry"]["identity"] = observed
        return observed

    def peer(self, path):
        info = path.stat()
        self.require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), f"non-private socket: {path}")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(1)
            connection.connect(str(path))
            pid, uid, gid = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        self.require(uid == os.getuid() and gid == os.getgid(), "socket peer credentials are not private user")
        self.require(namespaces(pid) == namespaces("self"), "socket peer is outside private namespaces")
        return {"path": str(path), "device": info.st_dev, "inode": info.st_ino, "pid": pid, "uid": uid, "gid": gid}

    def isolation(self):
        self.require(Path.cwd() == Path("/tmp") and Path(os.environ["HOME"]) == HOME
                     and Path(os.environ["XDG_RUNTIME_DIR"]) == RUNTIME, "not launched in the contracted sandbox")
        current = process_info("self")
        outer = {name: os.environ.get("F053_OUTER_" + name.upper()) for name in NAMESPACES}
        self.require(all(outer[name] and outer[name] != current["namespaces"][name] for name in NAMESPACES),
                     "missing or shared outer namespace identity")
        self.require(os.getuid() != 0, "journey must run as the disposable unprivileged user")
        for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
            self.require(int(current["status"][key], 16) == 0, f"journey retains {key}")
        forbidden = ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY", "SSH_AUTH_SOCK",
                     "PULSE_SERVER", "PIPEWIRE_REMOTE", "AT_SPI_BUS_ADDRESS", "LD_PRELOAD",
                     "QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_DEVICE_PIXEL_RATIO", "QT_FONT_DPI",
                     "QT_AUTO_SCREEN_SCALE_FACTOR", "QT_ENABLE_HIGHDPI_SCALING", "QT_SCALE_FACTOR_ROUNDING_POLICY")
        self.require(not any(os.environ.get(key) for key in forbidden), "inherited display/service or Qt scale override")
        for path in ("/dev/input", "/dev/dri", "/dev/snd", "/run/user", "/run/dbus", "/tmp/.X11-unix", "/home", "/root"):
            self.require(not Path(path).exists(), f"inherited personal/service/device path: {path}")
        allowed_devices = {"null", "zero", "full", "random", "urandom", "tty", "ptmx"}
        devices = []
        for path in Path("/dev").iterdir():
            info = path.lstat()
            if stat.S_ISCHR(info.st_mode) or stat.S_ISBLK(info.st_mode):
                devices.append({"path": str(path), "major": os.major(info.st_rdev), "minor": os.minor(info.st_rdev)})
                self.require(path.name in allowed_devices and not stat.S_ISBLK(info.st_mode), "unexpected real device")
        inherited_fds = {}
        for fd in Path("/proc/self/fd").iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            inherited_fds[fd.name] = target
            self.require(not target.startswith("socket:"), "inherited service socket descriptor")
        mountinfo = Path("/proc/self/mountinfo").read_text()
        (EVIDENCE / "mountinfo").write_text(mountinfo)
        mounts = {}
        for line in mountinfo.splitlines():
            left, right = line.split(" - ", 1)
            mounts[left.split()[4]] = right.split()[0]
        self.require(all(mounts.get(path) == "tmpfs" for path in ("/tmp", "/run", "/dev", "/dev/shm")),
                     "personal/runtime/device storage is not private tmpfs")
        interfaces = [line.split(":", 1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
        self.require(interfaces == ["lo"], "network namespace contains an external interface")
        clean_directories = []
        for path in HOME.rglob("*"):
            self.require(path.is_dir() and not path.is_symlink(), "disposable app profile was pre-seeded")
            clean_directories.append(str(path))
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "DSH_HOME", "DSH_AGENTS_HOME"):
            self.require(Path(os.environ[key]).is_relative_to(HOME), f"non-disposable {key}")
        self.require(os.environ.get("DBUS_SYSTEM_BUS_ADDRESS") == "unix:path=/run/f053/no-system-bus"
                     and not (RUNTIME / "no-system-bus").exists(), "system bus is not disabled")
        address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
        self.require(address.split(",", 1)[0] == "unix:path=/run/f053/bus", "unexpected session bus address")
        bus = self.peer(RUNTIME / "bus")
        self.data["isolation"] = {"self": current, "outerNamespaces": outer, "devices": devices,
                                  "inheritedFds": inherited_fds, "networkInterfaces": interfaces,
                                  "initialProfileDirectories": clean_directories, "sessionBus": bus}
        self.base_env.update({"QT_QPA_PLATFORM": "wayland", "QT_QUICK_BACKEND": "software",
                              "QSG_RENDER_LOOP": "basic", "LIBGL_ALWAYS_SOFTWARE": "1",
                              "LABWC_UPDATE_ACTIVATION_ENV": "0", "WLR_XWAYLAND": str(LAB / "Xwayland")})

    def config(self, name, inner):
        directory = RUNTIME / (name + "-config")
        directory.mkdir(mode=0o700)
        if inner:
            body = f'''  <keyboard>
    <keybind key="F7"><action name="MoveToOutput" output="WL-1"/></keybind>
    <keybind key="F8"><action name="MoveToOutput" output="WL-2"/></keybind>
    <keybind key="F9"><action name="ResizeTo" width="{SIZE[0]}" height="{SIZE[1]}"/></keybind>
    <keybind key="F10"><action name="Close"/></keybind>
  </keyboard>'''
        else:
            # These rules place the nested backend's real toplevels, not the app.
            # Both backing windows fit without occlusion at the requested modes.
            body = '''  <windowRules>
    <windowRule identifier="labwc" title="labwc - WL-1"><action name="MoveTo" x="16" y="42"/></windowRule>
    <windowRule identifier="labwc" title="labwc - WL-2"><action name="MoveTo" x="1360" y="42"/></windowRule>
  </windowRules>'''
        text = '<?xml version="1.0"?>\n<labwc_config>\n  <placement><policy>automatic</policy></placement>\n' + body + '\n</labwc_config>\n'
        (directory / "rc.xml").write_text(text)
        for filename in ("autostart", "shutdown", "environment"):
            (directory / filename).write_text("")
        self.data.setdefault("configurations", {})[name] = {"path": str(directory), "rc.xml": text,
                                                           "autostart": "", "shutdown": "", "environment": ""}
        return directory

    def compositor(self, name, parent=None):
        runtime = RUNTIME / name
        runtime.mkdir(mode=0o700)
        config = self.config(name, parent is not None)
        env = dict(self.base_env, XDG_RUNTIME_DIR=str(runtime), WLR_RENDERER="pixman")
        if parent is None:
            env.update(WLR_BACKENDS="headless", WLR_HEADLESS_OUTPUTS="1")
        else:
            env.update(WLR_BACKENDS="wayland", WLR_WL_OUTPUTS="2", WAYLAND_DISPLAY=parent["path"],
                       WAYLAND_DEBUG="client", LD_PRELOAD=SERVER_OBSERVER)
        actor = self.spawn(name, [str(LAB / "labwc"), "-d", "-C", str(config)], env)
        end = time.monotonic() + self.remaining(6)
        while time.monotonic() < end:
            self.require(actor["process"].poll() is None, f"{name} compositor exited before socket readiness")
            sockets = [path for path in runtime.glob("wayland-*") if stat.S_ISSOCK(path.stat().st_mode)]
            if len(sockets) == 1:
                identity = self.peer(sockets[0])
                self.require(identity["pid"] == actor["pid"], "compositor socket belongs to a different process")
                actor["entry"]["socket"] = identity
                self.inspect_actor(actor)
                client_env = dict(self.base_env, XDG_RUNTIME_DIR=str(runtime), WAYLAND_DISPLAY=identity["path"])
                return actor, identity, client_env
            time.sleep(0.05)
        raise JourneyError(f"{name} compositor socket did not appear")

    def outputs(self, label, env=None):
        actor = self.run(label + "-outputs", [str(LAB / "wlr-randr"), "--json"], env)
        path = EVIDENCE / actor["entry"]["stdout"]
        observed = json.loads(path.read_text())
        self.require(isinstance(observed, list), "wlr-randr did not return its output array")
        return observed, path.name

    @staticmethod
    def output_modes(observed):
        result = {}
        for output in observed:
            current = [mode for mode in output.get("modes", []) if mode.get("current")]
            result[output.get("name")] = {"enabled": output.get("enabled"), "scale": output.get("scale"),
                                          "position": output.get("position"), "currentModes": current}
        return result

    def check_outputs(self, observed, stage):
        modes = self.output_modes(observed)
        if set(modes) != set(OUTPUTS):
            self.fail("native-independent-output-set", stage=stage, actual=modes)
        for name, (width, height, scale, x) in OUTPUTS.items():
            actual = modes.get(name, {})
            current = actual.get("currentModes", [])
            if not (actual.get("enabled") and actual.get("scale") == scale
                    and actual.get("position") == {"x": x, "y": 0}
                    and len(current) == 1 and current[0].get("width") == width and current[0].get("height") == height):
                self.fail("native-output-mode-mismatch", stage=stage, output=name, actual=actual)
        return modes

    def setup(self):
        self.isolation()
        outer, outer_socket, outer_env = self.compositor("outer")
        self.run("outer-mode", [str(LAB / "wlr-randr"), "--output", "HEADLESS-1", "--custom-mode", "2720x840@60",
                                "--scale", "1", "--pos", "0,0"], outer_env)
        outer_outputs, path = self.outputs("outer", outer_env)
        outer_modes = self.output_modes(outer_outputs)
        expected = outer_modes.get("HEADLESS-1", {}).get("currentModes", [])
        self.require(len(outer_modes) == 1 and len(expected) == 1
                     and (expected[0].get("width"), expected[0].get("height")) == (2720, 840),
                     "outer headless backing mode was not applied")
        inner, inner_socket, self.inner_env = self.compositor("inner", outer_socket)
        self.require(outer["pid"] != inner["pid"] and outer_socket["path"] != inner_socket["path"]
                     and (outer_socket["device"], outer_socket["inode"]) != (inner_socket["device"], inner_socket["inode"]),
                     "outer and nested compositor/socket identities are not independent")
        before, before_path = self.outputs("inner-before")
        self.require({output.get("name") for output in before} == set(OUTPUTS), "nested backend did not create WL-1 and WL-2")
        args = [str(LAB / "wlr-randr")]
        for name, (_, _, scale, x) in OUTPUTS.items():
            args.extend(["--output", name, "--on", "--scale", str(scale), "--pos", f"{x},0", "--transform", "normal"])
        self.run("inner-modes", args)
        after, after_path = self.outputs("inner-ready")
        self.check_outputs(after, "setup")
        self.require(not self.data["failures"], "native two-output setup does not match requested modes")
        for name, env in (("outer", outer_env), ("inner", self.inner_env)):
            self.run(name + "-globals", [str(LAB / "wayland-info")], env)
        self.data["compositors"] = {"outer": outer_socket, "inner": inner_socket,
                                    "outerOutputReadback": path, "initialInnerReadback": before_path,
                                    "configuredInnerReadback": after_path}
        self.save()

    def launch_app(self, name):
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        parent.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        env = dict(self.inner_env, LD_PRELOAD=OBSERVER, GXDE_TEST_PLACEMENT_FD=str(child.fileno()), WAYLAND_DEBUG="client")
        try:
            actor = self.spawn(name, [APP, "--portal"], env, (child.fileno(),))
        finally:
            child.close()
        wire = ServerTraces(actor, self.data["compositors"]["inner"]["pid"])
        observer = Observer(parent, actor, wire)
        self.observers.append(observer)
        self.inspect_actor(actor)
        actor["entry"]["observer"] = {"transport": "inherited AF_UNIX SOCK_SEQPACKET",
                                        "authentication": "SCM_CREDENTIALS on every response; not socketpair SO_PEERCRED"}
        self.action("stock-portal-launch", actor=name, pid=actor["pid"])
        return observer

    def visible(self, observer, timeout=6, output=None):
        end = time.monotonic() + self.remaining(timeout)
        while time.monotonic() < end:
            sample = observer.sample()
            native = observer.wire.snapshot()
            if sample and "window" in sample and native["surface"] is not None:
                window = sample["window"]
                if output is None or (native["outputs"] == [output] and window.get("screen") == output
                                      and window.get("dpr") == OUTPUTS[output][2]):
                    return sample
            self.require(observer.actor["process"].poll() is None, "Portal exited before visible observation")
            time.sleep(0.04)
        raise JourneyError("Portal was not visible/exposed with an identified native toplevel")

    def native_observation(self, label, observer):
        observer.wire.update()
        native = observer.wire.snapshot()
        title = native.get("title")
        if title not in CAPTIONS or native.get("appId") != APP_ID:
            return {"activeExactTitle": False, "reason": "no uniquely identified mapped Portal in server trace"}
        env = dict(self.inner_env, WAYLAND_DEBUG="client")
        actor = self.run(label + "-native", [str(LAB / "wlrctl"), "toplevel", "find", "title:" + title,
                                           "app_id:" + APP_ID, "state:active"], env, check=False)
        return {"pid": actor["pid"], "exit": actor["entry"]["exit"],
                "diagnosticTrace": actor["entry"]["stderr"], "title": title, "appId": APP_ID,
                "activeExactTitle": actor["entry"]["exit"] == 0}

    def key(self, key, observer, reason):
        self.require(key in {"F7", "F8", "F9", "F10", "Escape"}, "unapproved synthetic input")
        focus = self.native_observation("before-" + reason, observer)
        self.require(focus["activeExactTitle"], "native input target is not the active real Portal toplevel")
        observer.wire.update()
        before = observer.wire.end
        entry = self.action("native-key", key=key, reason=reason, targetPid=observer.actor["pid"],
                            trace=observer.wire.name, beforeWireEnd=before, nativeFocus=focus)
        actor = self.run(reason + "-key", [str(LAB / "wtype"), "-k", key])
        entry["inputPid"] = actor["pid"]
        entry["exit"] = actor["entry"]["exit"]
        return before

    def stage(self, name, observer, expected_output=None, after=0, hot=False):
        preceding = self.stages[-1] if hot and self.stages else None
        previous_end = preceding["wireEnd"] if preceding is not None else 0

        def transition_fenced(native):
            enter = native.get("enterEnd", 0)
            boundary = max(after, enter, previous_end) if hot else after
            if hot and (preceding is None or preceding["trace"] != observer.wire.name
                        or native["surface"] != preceding["native"]["surface"]
                        or native.get("mapGeneration") != preceding["native"].get("mapGeneration")):
                return False
            # Later equivalent allocations may share a confirmed configuration,
            # but a hot crossing still needs its own post-enter content receipt.
            receipt = native["receipt"]
            return (receipt is not None and receipt["contentCommitEnd"] > boundary
                    and receipt["commitEnd"] > boundary and (not hot or enter > after))

        def ready(sample, native):
            return (sample is not None and "window" in sample
                    and len(native["outputs"]) == 1
                    and (expected_output is None or native["outputs"] == [expected_output])
                    and transition_fenced(native))

        end = time.monotonic() + self.remaining(5)
        stable_since = time.monotonic()
        previous = None
        settled = False
        absent = 0
        while time.monotonic() < end:
            sample = observer.sample()
            observer.wire.update()
            if sample:
                if hot and "window" not in sample:
                    absent += 1
                state = json.dumps(sample, sort_keys=True)
                if state != previous:
                    previous = state
                    stable_since = time.monotonic()
                native = observer.wire.snapshot()
                if ready(sample, native) and time.monotonic() - stable_since >= 0.4:
                    settled = True
                    break
            if observer.actor["process"].poll() is not None:
                break
            time.sleep(0.05)
        native_observation = self.native_observation(name, observer)
        output_readback, output_file = self.outputs(name)
        self.check_outputs(output_readback, name)
        final_sample = observer.sample()
        if final_sample is not None and previous is not None and json.dumps(final_sample, sort_keys=True) != previous:
            settled = False
        observer.wire.update()
        native = observer.wire.snapshot()
        if not ready(final_sample, native) or observer.actor["process"].poll() is not None:
            settled = False
        qt = observer.last
        captured_at = time.monotonic()
        row = {"name": name, "trace": observer.wire.name, "wireEnd": observer.wire.end,
               "qt": qt, "output": native["outputs"][0] if len(native["outputs"]) == 1 else "",
               "expectedOutput": expected_output, "native": native, "nativeObservation": native_observation,
               "outputReadback": output_file, "qtSequence": observer.sequence, "qtCredentials": observer.credentials,
               "qtSampleAgeSeconds": time.monotonic() - observer.sample_time if observer.sample_time is not None else None,
               "qtSampleMonotonic": observer.sample_time, "wireCaptureMonotonic": captured_at,
               "tracePeer": observer.wire.peer, "clientDiagnosticTrace": observer.actor["entry"]["stderr"],
               "transitionReceiptSatisfied": transition_fenced(native),
               "requiredContentCommitAfter": max(after, native.get("enterEnd", 0), previous_end) if hot else after,
               "previousStageTrace": preceding["trace"] if preceding is not None else None,
               "previousStageWireEnd": previous_end if hot else None,
               "afterWireEnd": after, "stableVisibleSample": settled, "issues": []}

        def issue(kind, **details):
            row["issues"].append(self.fail(kind, stage=name, **details))

        if not settled:
            issue("stage-did-not-settle-visible-with-acknowledged-content")
        if not row["transitionReceiptSatisfied"]:
            issue("no-post-transition-content-receipt")
        if not native_observation["activeExactTitle"]:
            issue("native-portal-toplevel-not-active")
        if expected_output is not None and row["output"] != expected_output:
            issue("native-move-did-not-reach-output", expected=expected_output, actual=row["output"])
        if qt is None or "window" not in qt:
            issue("portal-not-visible-exposed")
        else:
            window = qt["window"]
            if qt.get("qpa") != "wayland" or qt.get("pid") != observer.actor["pid"]:
                issue("not-original-native-wayland-process")
            screens = {screen.get("name"): screen for screen in qt.get("screens", [])}
            if set(screens) != set(OUTPUTS):
                issue("qt-screen-set-mismatch", actual=sorted(screens))
            for output, (width, height, scale, x) in OUTPUTS.items():
                screen = screens.get(output, {})
                logical = screen.get("logical")
                if screen.get("dpr") != scale or logical is None or logical[2:4] != [width // scale, height // scale]:
                    issue("qt-screen-mode-mismatch", output=output, actual=screen)
            scale = OUTPUTS.get(row["output"], (0, 0, None, 0))[2]
            if window.get("screen") != row["output"] or window.get("dpr") != scale:
                issue("qt-window-native-output-scale-mismatch", actual=window, nativeOutput=row["output"])
            size = window["logical"][2:4]
            if self.baseline_size is not None and size != self.baseline_size:
                issue("manual-logical-size-not-retained", baseline=self.baseline_size, actual=size)
        if hot:
            if absent:
                issue("hot-move-lost-visible-exposed-sample", samples=absent)
            if native["surface"] != self.baseline_surface:
                issue("hot-move-recreated-native-surface")
            discontinuities = [event for event in observer.wire.lifecycle
                               if event["wireEnd"] > self.baseline_end and event["surface"] == self.baseline_surface]
            row["lifecycleDiscontinuities"] = discontinuities
            if discontinuities:
                issue("hot-move-unmapped-or-destroyed-surface", events=discontinuities)
        self.stages.append(row)
        self.save()
        return row

    def hide(self, observer):
        observer.wire.update()
        target = observer.wire.snapshot()["surface"]
        target_trace = observer.wire.name
        self.require(target is not None, "cannot dismiss an unidentified native Portal surface")
        before = self.key("Escape", observer, "actual-dismiss")
        end = time.monotonic() + self.remaining(4)
        hidden = None
        while time.monotonic() < end:
            sample = observer.sample()
            observer.wire.update()
            self.require(observer.actor["process"].poll() is None, "dismiss unexpectedly exited the original process")
            native = observer.wire.snapshot()
            unmapped = [event for event in observer.wire.lifecycle
                        if event["wireEnd"] > before and event["surface"] == target
                        and event["kind"] in ("null-buffer-commit", "xdg_toplevel.destroy",
                                              "xdg_surface.destroy", "wl_surface.destroy")]
            if (sample and "window" not in sample and unmapped and native["surface"] is None
                    and observer.wire.name == target_trace):
                hidden = {"qt": sample, "qtCredentials": observer.credentials, "trace": target_trace,
                          "targetSurface": target, "afterWireEnd": before, "native": native,
                          "wireEnd": observer.wire.end, "lifecycle": unmapped}
                break
            time.sleep(0.05)
        self.data["hidden"] = hidden
        self.require(hidden is not None, "Escape did not actually hide/unmap Portal")
        self.action("observed-hidden", pid=observer.actor["pid"], **hidden)
        self.save()

    def close_app(self, observer):
        self.key("F10", observer, observer.actor["name"] + "-close")
        try:
            observer.actor["process"].wait(timeout=self.remaining(3))
        except subprocess.TimeoutExpired:
            self.fail("stock-close-did-not-exit", actor=observer.actor["name"])
            self.stop(observer.actor, "stock-close-timeout")
        code = self.record_exit(observer.actor)
        observer.wire.update()
        self.action("observed-app-exit", actor=observer.actor["name"], pid=observer.actor["pid"], exit=code)
        if code != 0:
            self.fail("nonzero-app-exit", actor=observer.actor["name"], exit=code)
        self.save()

    def journey(self):
        primary = self.launch_app("primary")
        self.data["initialPortalQt"] = self.visible(primary)
        self.key("F7", primary, "baseline-output")
        initial = self.visible(primary, output="WL-1")
        self.data["beforeUserResize"] = initial
        resized_after = self.key("F9", primary, "user-resize")
        baseline = self.stage("baseline", primary, "WL-1", resized_after)
        self.baseline_surface = baseline["native"]["surface"]
        self.baseline_end = baseline["wireEnd"]
        window = (baseline["qt"] or {}).get("window")
        self.require(window is not None and self.baseline_surface is not None, "no mapped baseline for live journey")
        self.baseline_size = window["logical"][2:4]
        if self.baseline_size == initial["window"]["logical"][2:4]:
            self.fail("native-user-resize-not-observed")
        if self.baseline_size != list(SIZE):
            self.fail("native-user-resize-size-mismatch", requested=SIZE, actual=self.baseline_size)
        for name, key, output in (("hot2", "F8", "WL-2"), ("hot1", "F7", "WL-1"), ("pre_hide2", "F8", "WL-2")):
            after = self.key(key, primary, name)
            self.stage(name, primary, output, after, hot=True)
        self.hide(primary)
        forward = self.run("reopen-intent", [APP, "--portal"], dict(self.inner_env, WAYLAND_DEBUG="client"))
        self.action("stock-forwarded-portal-intent", senderPid=forward["pid"], originalPid=primary.actor["pid"],
                    senderExit=forward["entry"]["exit"])
        self.stage("reopened", primary, after=self.data["hidden"]["wireEnd"])
        self.close_app(primary)
        cold = self.launch_app("cold")
        self.require(cold.actor["pid"] != primary.actor["pid"], "cold launch reused original PID")
        self.stage("cold", cold)
        self.close_app(cold)

    def stop(self, actor, reason):
        process = actor["process"]
        if self.record_exit(actor) is not None:
            return
        # Never signal a name, an inherited process, or a PID in another namespace.
        self.require(namespaces(process.pid) == namespaces("self"), "refusing non-private actor cleanup")
        entry = {"actor": actor["name"], "pid": process.pid, "reason": reason, "signals": []}
        self.data["cleanup"].append(entry)
        for sig, duration in ((signal.SIGTERM, 1.0), (signal.SIGKILL, 0.5)):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass
            else:
                entry["signals"].append(signal.Signals(sig).name)
            try:
                process.wait(timeout=duration)
                break
            except subprocess.TimeoutExpired:
                continue
        entry["exit"] = self.record_exit(actor)
        if entry["exit"] is None:
            self.fail("actor-not-reaped", actor=actor["name"])

    def cleanup(self):
        for actor in reversed(self.actors):
            try:
                self.stop(actor, "journey-finally")
            except (OSError, JourneyError) as error:
                self.fail("cleanup-error", actor=actor["name"], detail=str(error))
        for observer in self.observers:
            try:
                observer.wire.update()
            except (OSError, JourneyError, ValueError, EvidenceError) as error:
                self.fail("trace-cleanup-error", actor=observer.actor["name"], detail=str(error))
            observer.actor["entry"]["finalCompleteWireEnd"] = observer.wire.end
            observer.actor["entry"]["finalClientDiagnosticBytes"] = (EVIDENCE / observer.actor["entry"]["stderr"]).stat().st_size
            observer.close()
        self.data["completedStages"] = [stage["name"] for stage in self.stages]
        self.data["durationSeconds"] = time.monotonic() - self.started
        self.data["journeyComplete"] = self.data["completedStages"] == ["baseline", "hot2", "hot1", "pre_hide2", "reopened", "cold"]
        if not self.data["journeyComplete"]:
            self.fail("incomplete-journey")
        self.data["journeyInvariantsSatisfied"] = self.data["journeyComplete"] and not self.data["failures"]
        self.save()


def interrupted(signum, _frame):
    raise JourneyError(f"interrupted by {signal.Signals(signum).name}")


def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    journey = Journey()
    try:
        journey.save()
        journey.setup()
        journey.journey()
    except Exception as error:
        journey.fail("journey-error", detail=str(error), exception=type(error).__name__)
        traceback.print_exc()
    finally:
        # Cleanup must not be interrupted halfway through by the outer timeout.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        journey.cleanup()
    print(json.dumps({"journeyComplete": journey.data["journeyComplete"],
                      "journeyInvariantsSatisfied": journey.data["journeyInvariantsSatisfied"],
                      "failures": journey.data["failures"]}, ensure_ascii=False))
    return 0 if journey.data["journeyInvariantsSatisfied"] else 1


if __name__ == "__main__":
    sys.exit(main())
