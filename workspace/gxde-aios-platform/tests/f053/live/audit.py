#!/usr/bin/python3
"""Replay the F053 per-connection native Wayland server observations.

Usage: /usr/bin/python3 -B /probe/audit.py /evidence
Inputs are stages.json and its PID-bound server-<pid>-<serial>.wire files.
Aggregated client logs, configuration, screenshots and screen DPR cannot prove backing pixels.
"""

import hashlib
import json
import math
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path


STAGES = ("baseline", "hot2", "hot1", "pre_hide2", "reopened", "cold")
HOT_SCALE = {"baseline": 1, "hot2": 2, "hot1": 1, "pre_hide2": 2}
TITLE = "传送门 · GXDE AIOS"
APP_ID = "gxde-aios-desktop"
CAPTIONS = {TITLE} | {TITLE + separator + app for separator in (" — ", " – ")
                      for app in ("GXDE AIOS 桌面工作台", "GXDE AIOS desktop workspace")}
TRACE_NAME = re.compile(r"server-([1-9][0-9]*)-([1-9][0-9]*)\.wire")
UNSET = object()
WIRE = re.compile(
    r"^\[\s*\d+(?:\.\d+)?\]\s*(?:\{[^{}\r\n]+\}\s*)?"
    r"(?P<sent>->\s*)?(?P<interface>[A-Za-z_][A-Za-z_0-9]*)[@#]"
    r"(?P<id>[1-9][0-9]*)\.(?P<method>[A-Za-z_][A-Za-z_0-9]*)\((?P<args>.*)\)\s*$"
)
WIRE_LIKE = re.compile(r"^\[\s*\d+(?:\.\d+)?\]|[A-Za-z_][A-Za-z_0-9]*[@#]\d+\.")
REFERENCE = re.compile(r"(?:(new id) )?([A-Za-z_][A-Za-z_0-9]*|\[unknown\])[@#]([1-9][0-9]*)")
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
STRICT_INTERFACES = {
    "wl_display", "wl_registry", "wl_compositor", "wl_shm", "wl_shm_pool",
    "wl_buffer", "wl_surface", "wl_output", "wl_callback", "xdg_wm_base",
    "xdg_surface", "xdg_toplevel", "wp_viewporter", "wp_viewport",
    "wp_fractional_scale_manager_v1", "wp_fractional_scale_v1",
    "zxdg_output_manager_v1", "zxdg_output_v1", "wl_subcompositor", "wl_subsurface",
    "zxdg_decoration_manager_v1", "zxdg_toplevel_decoration_v1",
    "org_kde_kwin_server_decoration_manager", "org_kde_kwin_server_decoration",
}
LIMITATIONS = [
    "Peer headers report kernel client credentials and the logger's device/inode match against /probe/gxde-aios-desktop; each file is one real wl_client.",
    "Frame/sync events are native server emissions proving processing, not client delivery, physical presentation, or the visual correctness of pixel contents.",
    "Qt positions are not compositor placement evidence; no Wayland position/origin restoration is claimed.",
    "Reopen output is compositor policy, independent of hot migration. Wire alone does not attest the --portal command or profile isolation.",
    "Stage metrics stop at wireEnd. Remaining trace bytes are checked separately for connection integrity and never update stage state or witnesses.",
]


class EvidenceError(Exception):
    def __init__(self, status, code, detail, line=None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.line = status, code, detail, line


def require(ok, detail, code="malformed_wire", status="fail"):
    if not ok:
        raise EvidenceError(status, code, detail)


def integer(value, minimum=None):
    require(type(value) is int, "Expected an integer protocol argument")
    require(minimum is None or value >= minimum, "Integer protocol argument is out of range")
    return value


def text(value):
    require(type(value) is str, "Expected a string protocol argument")
    return value


def count(values, size):
    require(len(values) == size, "Wrong protocol argument count")


def number(value):
    return int(value) if value.denominator == 1 else float(value)


def numbers(values):
    return None if values is None else [number(Fraction(v)) for v in values]


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key, "malformed_stages")
        result[key] = value
    return result


def reject_constant(value):
    raise EvidenceError("fail", "malformed_stages", "Non-finite JSON number: " + value)


def finite_json_float(value):
    parsed = float(value)
    require(math.isfinite(parsed), "Non-finite JSON number: " + value, "malformed_stages")
    return parsed


def native_record(payload):
    try:
        value = json.loads(payload, object_pairs_hook=unique_json,
                           parse_constant=reject_constant, parse_float=finite_json_float)
    except (ValueError, EvidenceError) as exc:
        raise EvidenceError("fail", "malformed_native_record", str(exc)) from exc
    require(isinstance(value, dict), "Native peer record must be an object", "malformed_native_record")
    return value


@dataclass(frozen=True)
class Reference:
    interface: str
    ident: int
    new: bool = False


@dataclass(frozen=True)
class Opaque:
    kind: str
    value: int
    payload: bytes = None


def arguments(raw):
    """Tokenize, rather than split on commas inside titles or quoted strings."""
    result = []
    decoder = json.JSONDecoder()
    pos = 0
    while pos < len(raw):
        while pos < len(raw) and raw[pos].isspace():
            pos += 1
        require(pos < len(raw), "Trailing argument separator")
        if raw[pos] == '"':
            try:
                value, end = decoder.raw_decode(raw, pos)
            except json.JSONDecodeError as exc:
                raise EvidenceError("fail", "ambiguous_string", "Unparseable wire string: " + str(exc)) from exc
            require(type(value) is str, "Expected a quoted wire string")
        else:
            end = raw.find(",", pos)
            if end < 0:
                end = len(raw)
            token = raw[pos:end].strip()
            ref = REFERENCE.fullmatch(token)
            array = re.fullmatch(r"array\[([0-9]+)\]:([0-9a-f]*)", token)
            if ref:
                value = Reference(ref[2], int(ref[3]), bool(ref[1]))
            elif NUMBER.fullmatch(token):
                value = Fraction(token) if "." in token else int(token)
            elif token == "nil":
                value = None
            elif array:
                size = int(array[1])
                require(len(array[2]) == size * 2, "Array payload length disagrees with its byte count")
                value = Opaque("array", size, bytes.fromhex(array[2]))
            elif re.fullmatch(r"fd [0-9]+", token):
                value = Opaque("fd", int(token[3:]))
            else:
                raise EvidenceError("fail", "malformed_argument", "Unrecognized wire argument: " + token[:160])
        result.append(value)
        pos = end
        while pos < len(raw) and raw[pos].isspace():
            pos += 1
        if pos < len(raw):
            require(raw[pos] == ",", "Missing argument separator")
            pos += 1
            require(pos < len(raw), "Trailing argument separator")
    return result


@dataclass(eq=False)
class Object:
    interface: str
    ident: int
    generation: int
    version: int
    created: int
    destroyed: int = None
    deleted: int = None
    data: dict = field(default_factory=dict)

    def identity(self):
        return {"id": self.ident, "generation": self.generation}

    def key(self):
        return self.ident, self.generation


@dataclass(eq=False)
class Global:
    ident: int
    generation: int
    interface: str
    version: int
    created: int
    removed: int = None

    def key(self):
        return self.ident, self.generation


@dataclass
class Commit:
    line: int
    end: int
    surface: Object
    xdg: Object
    top: Object
    state: dict
    attached: bool
    attach_line: int
    configure: dict
    membership: tuple
    preference: int
    map_epoch: int
    configuration_epoch: int

    def signature(self):
        buffer = self.state["buffer"]
        descriptor = None if buffer is None else (
            buffer.data.get("pixels"), buffer.data.get("stride"), buffer.data.get("format"))
        return (descriptor, self.state["scale"], self.state["transform"],
                self.state["source"], self.state["destination"],
                self.state["geometry"], self.state["offset"], self.state["decoration"])


class Replay:
    def __init__(self, trace):
        self.trace = trace
        self.peer = None
        self.peer_end = None
        self.objects = {1: Object("wl_display", 1, 1, 1, 0)}
        self.globals = {}
        self.outputs = []
        self.surfaces = []
        self.portal_roles = []
        self.line = 0
        self.end = 0
        self.protocol_lines = 0
        self.nonwire_lines = 0
        self.last_time = Fraction(0)
        self.sync_receipt = None
        self.digest = hashlib.sha256()

    def create(self, ref, interface=None, version=1):
        require(isinstance(ref, Reference) and ref.new, "Missing new_id argument")
        interface = interface or ref.interface
        require(ref.interface in (interface, "[unknown]") and interface != "[unknown]",
                "new_id interface disagrees with its creator")
        require(ref.ident <= 0xffffffff, "Object ID exceeds uint32")
        old = self.objects.get(ref.ident)
        if old:
            require(old.destroyed is not None and (old.deleted is not None or ref.ident >= 0xff000000),
                    "Live/undelimited object ID reused: " + str(ref.ident), "ambiguous_generation")
        obj = Object(interface, ref.ident, 1 if old is None else old.generation + 1,
                     version, self.line)
        self.objects[ref.ident] = obj
        if interface == "wl_surface":
            obj.data = {
                "mapped": False, "family": None, "xdg": None, "top": None,
                "current": {"buffer": None, "scale": 1, "transform": 0,
                            "source": None, "destination": None, "geometry": None,
                            "offset": (0, 0), "decoration": None},
                "pending": {}, "attach": UNSET, "attachLine": None, "frames": [],
                "members": {}, "membershipEvents": [], "breaks": [], "titleEvents": [],
                "everPortal": False, "commits": [], "children": [], "viewport": None,
                "fractional": None, "preference": None, "preferenceLine": None,
                "preferredBufferScale": None, "frameReceipts": {},
                "mapEpoch": 0, "configurationEpoch": 0, "departing": {},
            }
            self.surfaces.append(obj)
        elif interface == "wl_registry":
            obj.data["globals"] = {}
        return obj

    def reference(self, ref, interface, nullable=False):
        if nullable and ref is None:
            return None
        require(isinstance(ref, Reference) and not ref.new and ref.interface == interface,
                "Expected a " + interface + " object reference")
        return self.lookup(interface, ref.ident)

    def lookup(self, interface, ident):
        obj = self.objects.get(ident)
        require(obj is not None, "No creation/bind for " + interface + "@" + str(ident),
                "missing_object_origin", "unsupported")
        require(obj.interface == interface, "Object interface changed without a new generation",
                "ambiguous_generation")
        require(obj.destroyed is None, "Message references a destroyed object", "dead_object")
        return obj

    def unmap(self, surface, reason):
        data = surface.data
        data["breaks"].append({"line": self.line, "reason": reason, "wasMapped": data["mapped"],
                               "mapEpoch": data["mapEpoch"]})
        data["mapped"] = False
        data["departing"].update(data["members"])
        data["members"].clear()
        data["frameReceipts"].clear()
        xdg = data["xdg"]
        if xdg:
            xdg.data.update(initialCommit=None, sawConfigure=False, configs=[], ack=None, hint=None, statesHex=None)
        top = data["top"]
        if top:
            top.data.update(title=None, appId=None)

    def destroy(self, obj):
        if obj.interface == "wl_surface":
            xdg = obj.data["xdg"]
            require(not xdg or xdg.destroyed is not None,
                    "wl_surface destroyed before its xdg_surface", "invalid_lifetime")
            self.unmap(obj, "wl_surface.destroy")
        elif obj.interface == "xdg_surface":
            role = obj.data.get("role")
            require(not role or role.destroyed is not None,
                    "xdg_surface destroyed before its role", "invalid_lifetime")
            self.unmap(obj.data["surface"], "xdg_surface.destroy")
        elif obj.interface in ("xdg_toplevel", "xdg_popup"):
            self.unmap(obj.data["surface"], obj.interface + ".destroy")
        elif obj.interface == "wp_viewport":
            surface = obj.data["surface"]
            surface.data["pending"].update(source=None, destination=None)
            surface.data["viewport"] = None
        elif obj.interface == "wp_fractional_scale_v1":
            obj.data["surface"].data.update(fractional=None, preference=None, preferenceLine=None)
        obj.destroyed = self.line

    def publish_output(self, obj, xdg=False):
        pending = obj.data["xdgPending" if xdg else "pending"]
        obj.data.update(pending)
        pending.clear()
        obj.data["xdgDoneLine" if xdg else "doneLine"] = self.line

    def output_name(self, output, name, source):
        name = text(name)
        require(bool(name), "Empty native output name")
        known = [output.data.get("name"), output.data["pending"].get("name"),
                 output.data["xdgPending"].get("name")]
        require(all(value is None or value == name for value in known),
                "Native output name changed or naming protocols disagree", "ambiguous_output")
        pending = output.data["pending" if source == "wl_output.name" else "xdgPending"]
        pending.update(name=name, nameSource=source, nameLine=self.line)

    def commit(self, surface):
        data = surface.data
        attached = data["attach"] is not UNSET
        if attached:
            buffer = data["attach"]
            require(buffer is None or buffer.destroyed is None,
                    "A pending buffer was destroyed before commit", "invalid_buffer")
            data["current"]["buffer"] = buffer
        data["current"].update(data["pending"])
        data["pending"].clear()
        buffer = data["current"]["buffer"]
        xdg, top = data["xdg"], data["top"]
        configure = None
        if xdg and xdg.destroyed is None:
            role = xdg.data.get("role")
            require(role is not None and role.destroyed is None,
                    "Commit on an xdg_surface without a live role", "invalid_lifetime")
            if buffer is not None:
                configure = xdg.data["ack"]
                require(configure is not None and xdg.data["initialCommit"] is not None,
                        "Backing commit without the initial configure/ack handshake", "missing_configure")
                if not data["mapped"]:
                    data["mapEpoch"] += 1
                data["mapped"] = True
            elif attached and data["mapped"]:
                self.unmap(surface, "null-buffer commit")
            elif xdg.data["initialCommit"] is None:
                xdg.data["initialCommit"] = self.line
        else:
            data["mapped"] = buffer is not None
        commit = Commit(self.line, self.end, surface, xdg, top, dict(data["current"]),
                        attached, data["attachLine"] if attached else None, configure,
                        tuple(data["members"]), data["preference"],
                        data["mapEpoch"], data["configurationEpoch"])
        previous = data["commits"][-1] if data["commits"] else None
        if (previous is None or previous.signature() != commit.signature()
                or previous.map_epoch != commit.map_epoch or previous.xdg is not xdg or previous.top is not top):
            data["configurationEpoch"] += 1
        commit.configuration_epoch = data["configurationEpoch"]
        data["commits"].append(commit)
        for callback in data["frames"]:
            callback.data["commit"] = commit
        data["frames"].clear()
        data["attach"], data["attachLine"] = UNSET, None

    def consume(self, raw):
        self.line += 1
        self.end += len(raw)
        self.digest.update(raw)
        require(raw.endswith(b"\n"), "wireEnd cuts an incomplete line", "partial_line")
        try:
            line = raw.decode("utf-8").rstrip("\n")
        except UnicodeDecodeError as exc:
            raise EvidenceError("fail", "invalid_encoding", "Trace is not UTF-8", self.line) from exc
        if line.startswith("# f053-peer "):
            require(self.line == 1 and self.peer is None, "Peer header is not the unique first line", "ambiguous_connection")
            peer = native_record(line[len("# f053-peer "):])
            for field, minimum in (("pid", 1), ("serial", 1), ("exeDev", 0), ("exeIno", 1)):
                require(type(peer.get(field)) is int and peer[field] >= minimum,
                        "Invalid native peer field: " + field, "invalid_peer_header")
            match = TRACE_NAME.fullmatch(self.trace)
            require(match is not None and (peer["pid"], peer["serial"]) == (int(match[1]), int(match[2])),
                    "Peer credentials/serial disagree with the exact trace filename", "peer_path_mismatch")
            for field, minimum in (("uid", 0), ("gid", 0), ("serverPid", 1)):
                require(field not in peer or (type(peer[field]) is int and peer[field] >= minimum),
                        "Invalid native peer field: " + field, "invalid_peer_header")
            require("byteOrder" not in peer or peer["byteOrder"] in ("little", "big"),
                    "Invalid native byte order", "invalid_peer_header")
            self.peer = peer
            self.nonwire_lines += 1
            return
        require(self.peer is not None, "Native per-client peer header is missing", "missing_peer_header", "unsupported")
        require(self.peer_end is None, "Content follows the native connection's destruction marker", "closed_connection")
        if line.startswith("# f053-peer-end "):
            end = native_record(line[len("# f053-peer-end "):])
            require(all(type(end.get(field)) is int and end[field] == self.peer[field] for field in ("pid", "serial")),
                    "Native connection end marker does not match its peer header", "peer_end_mismatch")
            self.peer_end = dict(end, line=self.line, wireEnd=self.end)
            for surface in self.surfaces:
                if surface.data["mapped"]:
                    self.unmap(surface, "wl_client destroyed")
            self.nonwire_lines += 1
            return
        if line.startswith("# f053-error"):
            raise EvidenceError("fail", "native_logger_error", line, self.line)
        match = WIRE.fullmatch(line)
        require(match is not None, "Malformed or non-protocol content in the native server trace",
                "malformed_wire" if WIRE_LIKE.search(line) else "unexpected_native_content")
        timestamp = Fraction(line[1:line.index("]")].strip())
        require(timestamp >= self.last_time, "Native server timestamps moved backwards", "ambiguous_server_order")
        self.last_time = timestamp
        self.protocol_lines += 1
        obj = self.lookup(match["interface"], int(match["id"]))
        args = arguments(match["args"])
        self.apply(obj, bool(match["sent"]), match["method"], args)

    def apply(self, obj, sent, method, args):
        interface = obj.interface
        key = (interface, sent, method)
        if key in (("wl_display", True, "get_registry"), ("wl_display", True, "sync")):
            count(args, 1)
            child = self.create(args[0], "wl_registry" if method == "get_registry" else "wl_callback")
            if method == "sync":
                child.data.update(kind="sync", requestLine=self.line)
            return
        if key == ("wl_display", False, "delete_id"):
            count(args, 1)
            ident = integer(args[0], 1)
            old = self.objects.get(ident)
            require(old is not None and old.deleted is None, "Unknown or duplicate delete_id",
                    "ambiguous_generation")
            # Native server emission order keeps this connection's ID retirement unambiguous.
            old.deleted = self.line
            return
        if key == ("wl_display", False, "error"):
            count(args, 3)
            raise EvidenceError("fail", "server_protocol_error", "wl_display.error: " + str(args[2]))
        if key == ("wl_registry", False, "global"):
            count(args, 3)
            ident, name, version = integer(args[0], 1), text(args[1]), integer(args[2], 1)
            require(ident not in obj.data["globals"], "Duplicate registry global announcement")
            glob = self.globals.get(ident)
            if glob is None or glob.removed is not None:
                glob = Global(ident, 1 if glob is None else glob.generation + 1, name, version, self.line)
                self.globals[ident] = glob
            require((glob.interface, glob.version) == (name, version), "Conflicting registry globals")
            obj.data["globals"][ident] = glob
            return
        if key == ("wl_registry", False, "global_remove"):
            count(args, 1)
            glob = obj.data["globals"].pop(integer(args[0], 1), None)
            require(glob is not None, "Removing an unannounced registry global")
            if glob.removed is None:
                glob.removed = self.line
            return
        if key == ("wl_registry", True, "bind"):
            count(args, 4)
            glob = obj.data["globals"].get(integer(args[0], 1))
            name, version = text(args[1]), integer(args[2], 1)
            require(glob is not None, "Bind lacks its registry global announcement",
                    "missing_global", "unsupported")
            require(glob.removed is None and glob.interface == name and version <= glob.version,
                    "Bind disagrees with its advertised interface/version", "invalid_bind")
            bound = self.create(args[3], name, version)
            if name == "wl_output":
                bound.data.update(globalObject=glob, name=None, scale=1, scaleLine=None,
                                  doneLine=None, pending={}, xdgPending={}, xdgVersion=None,
                                  scaleEvents=[])
                self.outputs.append(bound)
            return
        if key == ("wl_compositor", True, "create_surface"):
            count(args, 1)
            self.create(args[0], "wl_surface", obj.version)
            return
        if key in (("wl_compositor", True, "create_region"), ("xdg_wm_base", True, "create_positioner")):
            count(args, 1)
            self.create(args[0], "wl_region" if interface == "wl_compositor" else "xdg_positioner",
                        1 if interface == "wl_compositor" else obj.version)
            return
        if key == ("wl_shm", True, "create_pool"):
            count(args, 3)
            require(isinstance(args[1], Opaque) and args[1].kind == "fd", "Missing shm pool fd")
            pool = self.create(args[0], "wl_shm_pool")
            pool.data.update(size=integer(args[2], 1), fd=args[1].value)
            return
        if key == ("wl_shm_pool", True, "resize"):
            count(args, 1)
            size = integer(args[0], 1)
            require(size >= obj.data["size"], "Shared-memory pool shrank", "invalid_buffer")
            obj.data["size"] = size
            return
        if key == ("wl_shm_pool", True, "create_buffer"):
            count(args, 6)
            offset, width, height, stride, fmt = [integer(v) for v in args[1:]]
            require(offset >= 0 and width > 0 and height > 0 and stride > 0 and fmt >= 0,
                    "Invalid shared-memory buffer dimensions", "invalid_buffer")
            require(offset + stride * height <= obj.data["size"],
                    "Shared-memory buffer exceeds its pool", "invalid_buffer")
            if fmt in (0, 1):
                require(stride >= width * 4, "ARGB/XRGB stride is smaller than its pixels", "invalid_buffer")
            buffer = self.create(args[0], "wl_buffer")
            buffer.data.update(pixels=(width, height), pool=obj.identity(), poolSize=obj.data["size"],
                               offset=offset, stride=stride, format=fmt, createLine=self.line)
            return
        if key == ("wl_buffer", False, "release"):
            count(args, 0)
            obj.data["releaseLine"] = self.line
            return
        if interface == "wl_output" and not sent:
            data = obj.data
            if method == "scale":
                count(args, 1)
                require(obj.version >= 2, "scale event on wl_output version 1")
                value = integer(args[0], 1)
                data["pending"].update(scale=value, scaleLine=self.line)
                data["scaleEvents"].append((self.line, value))
            elif method == "name":
                count(args, 1)
                require(obj.version >= 4, "name event before wl_output version 4")
                self.output_name(obj, args[0], "wl_output.name")
            elif method == "done":
                count(args, 0)
                require(obj.version >= 2, "done event on wl_output version 1")
                self.publish_output(obj)
                if (data["xdgVersion"] or 0) >= 3:
                    self.publish_output(obj, xdg=True)
            elif method == "geometry":
                count(args, 8)
                for value in args[:5] + args[7:]:
                    integer(value)
                text(args[5]); text(args[6])
                data["pending"].update(position=tuple(args[:2]), transform=args[7])
            elif method == "mode":
                count(args, 4)
                flags, width, height, refresh = [integer(v) for v in args]
                require(width > 0 and height > 0 and refresh >= 0, "Invalid output mode")
                if flags & 1:
                    data["pending"]["modePixels"] = (width, height)
            elif method == "description":
                count(args, 1); text(args[0])
            else:
                raise EvidenceError("unsupported", "unknown_output_message", "Unmodeled wl_output." + method)
            if obj.version == 1:
                self.publish_output(obj)
            return
        if key == ("zxdg_output_manager_v1", True, "get_xdg_output"):
            count(args, 2)
            output = self.reference(args[1], "wl_output")
            child = self.create(args[0], "zxdg_output_v1", obj.version)
            child.data["output"] = output
            output.data["xdgVersion"] = obj.version
            return
        if interface == "zxdg_output_v1" and not sent:
            output = obj.data["output"]
            if method == "name":
                count(args, 1)
                require(obj.version >= 2, "xdg output name before version 2")
                self.output_name(output, args[0], "zxdg_output_v1.name")
            elif method in ("logical_position", "logical_size"):
                count(args, 2)
                values = tuple(integer(v) for v in args)
                if method == "logical_size":
                    require(min(values) > 0, "Invalid xdg output logical size")
                output.data["xdgPending"]["logicalPosition" if method == "logical_position" else "logicalSize"] = values
            elif method == "done":
                count(args, 0)
                if obj.version < 3:
                    self.publish_output(output, xdg=True)
            elif method == "description":
                count(args, 1); text(args[0])
            else:
                raise EvidenceError("unsupported", "unknown_output_message", "Unmodeled zxdg_output_v1." + method)
            return
        if key == ("xdg_wm_base", True, "get_xdg_surface"):
            count(args, 2)
            surface = self.reference(args[1], "wl_surface")
            previous = surface.data["xdg"]
            require(not previous or previous.destroyed is not None, "Second live xdg_surface on one wl_surface")
            require(surface.data["current"]["buffer"] is None and surface.data["attach"] in (UNSET, None),
                    "Creating xdg_surface on a surface with contents", "invalid_lifetime")
            xdg = self.create(args[0], "xdg_surface", obj.version)
            xdg.data.update(surface=surface, role=None, initialCommit=None, sawConfigure=False,
                            configs=[], ack=None, hint=None, statesHex=None)
            surface.data.update(xdg=xdg, top=None)
            surface.data["current"].update(geometry=None, decoration=None)
            return
        if interface == "xdg_surface":
            surface = obj.data["surface"]
            if sent and method in ("get_toplevel", "get_popup"):
                count(args, 1 if method == "get_toplevel" else 3)
                family = "xdg_toplevel" if method == "get_toplevel" else "xdg_popup"
                prior = obj.data["role"]
                require(prior is None or prior.destroyed is not None, "Second live xdg role")
                require(surface.data["family"] in (None, family), "Changing a permanent wl_surface role")
                role = self.create(args[0], family, obj.version)
                role.data.update(surface=surface, xdg=obj, title=None, decoration=None)
                obj.data["role"] = role
                surface.data["family"] = family
                if family == "xdg_toplevel":
                    surface.data["top"] = role
                else:
                    self.reference(args[1], "xdg_surface", nullable=True)
                    self.reference(args[2], "xdg_positioner")
                return
            if key == ("xdg_surface", True, "set_window_geometry"):
                count(args, 4)
                geometry = tuple(integer(v) for v in args)
                require(geometry[2] > 0 and geometry[3] > 0, "Non-positive xdg window geometry")
                surface.data["pending"]["geometry"] = geometry
                return
            if key == ("xdg_surface", False, "configure"):
                count(args, 1)
                serial = integer(args[0], 0)
                require(obj.data["initialCommit"] is not None, "Configure before the initial empty commit")
                require(all(c["serial"] != serial for c in obj.data["configs"]), "Duplicate configure serial")
                role = obj.data["role"]
                obj.data["configs"].append({"serial": serial, "line": self.line,
                    "size": obj.data["hint"], "statesHex": obj.data["statesHex"],
                    "decoration": role.data.get("decoration") if role else None})
                obj.data["sawConfigure"] = True
                return
            if key == ("xdg_surface", True, "ack_configure"):
                count(args, 1)
                serial = integer(args[0], 0)
                configs = obj.data["configs"]
                matches = [i for i, config in enumerate(configs) if config["serial"] == serial]
                require(len(matches) == 1, "ack_configure did not match an unconsumed configure", "invalid_configure")
                index = matches[0]
                ack = dict(configs[index], ackLine=self.line)
                obj.data["ack"] = ack
                del configs[:index + 1]
                surface.data["pending"]["decoration"] = ack["decoration"]
                return
        if interface == "xdg_toplevel":
            surface = obj.data["surface"]
            if sent and method in ("set_title", "set_app_id"):
                count(args, 1)
                value = text(args[0])
                if method == "set_title":
                    obj.data["title"] = value
                    surface.data["titleEvents"].append((self.line, value))
                    if value in CAPTIONS:
                        surface.data["everPortal"] = True
                        if obj not in self.portal_roles:
                            self.portal_roles.append(obj)
                else:
                    obj.data["appId"] = value
                return
            if not sent and method == "configure":
                count(args, 3)
                width, height = integer(args[0], 0), integer(args[1], 0)
                require(isinstance(args[2], Opaque) and args[2].kind == "array" and args[2].value % 4 == 0,
                        "Malformed xdg_toplevel state array")
                obj.data["xdg"].data["hint"] = (width, height)
                require(args[2].payload is not None, "Native configure state bytes are missing", "missing_state_array", "unsupported")
                obj.data["xdg"].data["statesHex"] = args[2].payload.hex()
                return
            if sent and method == "set_minimized":
                count(args, 0)
                surface.data["breaks"].append({"line": self.line, "reason": "set_minimized", "wasMapped": False})
                return
        if interface == "wl_surface":
            data = obj.data
            if sent and method == "attach":
                count(args, 3)
                buffer = self.reference(args[0], "wl_buffer", nullable=True)
                offset = tuple(integer(v) for v in args[1:])
                require(obj.version < 5 or offset == (0, 0), "Nonzero attach offset on wl_surface version 5+")
                xdg = data["xdg"]
                require(buffer is None or not xdg or xdg.data["sawConfigure"],
                        "Buffer attached before the initial xdg configure", "missing_configure")
                data.update(attach=buffer, attachLine=self.line)
                if obj.version < 5:
                    data["pending"]["offset"] = offset
                return
            if sent and method == "commit":
                count(args, 0)
                self.commit(obj)
                return
            if sent and method == "frame":
                count(args, 1)
                callback = self.create(args[0], "wl_callback")
                callback.data.update(kind="frame", surface=obj, commit=None)
                data["frames"].append(callback)
                return
            if sent and method in ("set_buffer_scale", "set_buffer_transform", "offset"):
                count(args, 2 if method == "offset" else 1)
                value = tuple(integer(v) for v in args) if method == "offset" else integer(args[0])
                if method == "set_buffer_scale":
                    require(obj.version >= 3 and value > 0, "Invalid/unsupported buffer scale request")
                    data["pending"]["scale"] = value
                elif method == "set_buffer_transform":
                    require(obj.version >= 2 and value in range(8), "Invalid buffer transform")
                    data["pending"]["transform"] = value
                else:
                    require(obj.version >= 5, "offset request before wl_surface version 5")
                    data["pending"]["offset"] = value
                return
            if not sent and method in ("enter", "leave"):
                count(args, 1)
                output = self.reference(args[0], "wl_output")
                members = data["members"]
                event = {"line": self.line, "event": method, "output": output, "mapEpoch": data["mapEpoch"]}
                if method == "enter":
                    require(output.key() not in members, "Duplicate surface.enter", "ambiguous_membership")
                    members[output.key()] = event
                    data["departing"].pop(output.key(), None)
                else:
                    require(output.key() in members or output.key() in data["departing"],
                            "surface.leave without a preceding enter", "missing_enter", "unsupported")
                    members.pop(output.key(), None)
                    data["departing"].pop(output.key(), None)
                data["membershipEvents"].append(event)
                return
            if not sent and method in ("preferred_buffer_scale", "preferred_buffer_transform"):
                count(args, 1)
                require(obj.version >= 6, "Preferred buffer event before wl_surface version 6")
                value = integer(args[0])
                if method == "preferred_buffer_scale":
                    require(value > 0, "Invalid preferred buffer scale")
                    data["preferredBufferScale"] = value
                else:
                    require(value in range(8), "Invalid preferred buffer transform")
                return
        if key == ("wl_callback", False, "done"):
            count(args, 1); integer(args[0], 0)
            receipt = {"kind": obj.data.get("kind", "unknown"), "callback": obj.identity(), "line": self.line}
            if receipt["kind"] == "sync":
                receipt["throughLine"] = obj.data["requestLine"] - 1
                if self.sync_receipt is None or receipt["throughLine"] > self.sync_receipt["throughLine"]:
                    self.sync_receipt = receipt
            elif receipt["kind"] == "frame":
                commit = obj.data["commit"]
                require(commit is not None, "Frame callback completed before its surface commit")
                receipt.update(throughLine=commit.line, mapEpoch=commit.map_epoch,
                               configurationEpoch=commit.configuration_epoch)
                receipts = commit.surface.data["frameReceipts"]
                old = receipts.get(commit.configuration_epoch)
                if old is None or receipt["throughLine"] > old["throughLine"]:
                    receipts[commit.configuration_epoch] = receipt
            obj.destroyed = self.line
            return
        if key in (("wp_viewporter", True, "get_viewport"),
                   ("wp_fractional_scale_manager_v1", True, "get_fractional_scale")):
            count(args, 2)
            surface = self.reference(args[1], "wl_surface")
            is_viewport = interface == "wp_viewporter"
            slot = "viewport" if is_viewport else "fractional"
            require(surface.data[slot] is None, "Duplicate per-surface scale extension")
            child = self.create(args[0], "wp_viewport" if is_viewport else "wp_fractional_scale_v1")
            child.data["surface"] = surface
            surface.data[slot] = child
            return
        if interface == "wp_viewport" and sent and method in ("set_source", "set_destination"):
            count(args, 4 if method == "set_source" else 2)
            require(all(type(v) in (int, Fraction) for v in args), "Invalid viewport numeric argument")
            values = tuple(Fraction(v) for v in args)
            if method == "set_source":
                # wl_fixed_t is 24.8; libwayland's decimal debug rendering may be rounded.
                fixed = tuple(Fraction(math.floor(v * 256 + Fraction(1, 2)), 256) for v in values)
                require(all(abs(a - b) <= Fraction(1, 1000000) for a, b in zip(values, fixed)),
                        "Viewport source is not a representable Wayland fixed value")
                values = fixed
                unset = values == (-1, -1, -1, -1)
                require(unset or (min(values[:2]) >= 0 and min(values[2:]) > 0), "Invalid viewport source")
                slot = "source"
            else:
                require(all(type(v) is int for v in args), "Viewport destination must be integral")
                unset = values == (-1, -1)
                require(unset or min(values) > 0, "Invalid viewport destination")
                slot = "destination"
            obj.data["surface"].data["pending"][slot] = None if unset else values
            return
        if key == ("wp_fractional_scale_v1", False, "preferred_scale"):
            count(args, 1)
            obj.data["surface"].data.update(preference=integer(args[0], 1), preferenceLine=self.line)
            return
        if key == ("wl_subcompositor", True, "get_subsurface"):
            count(args, 3)
            child, parent = self.reference(args[1], "wl_surface"), self.reference(args[2], "wl_surface")
            require(child is not parent and child.data["family"] in (None, "wl_subsurface"), "Invalid subsurface role")
            role = self.create(args[0], "wl_subsurface")
            role.data.update(surface=child, parent=parent)
            child.data["family"] = "wl_subsurface"
            parent.data["children"].append(role)
            return
        if key in (("zxdg_decoration_manager_v1", True, "get_toplevel_decoration"),
                   ("org_kde_kwin_server_decoration_manager", True, "create")):
            count(args, 2)
            if interface == "zxdg_decoration_manager_v1":
                top = self.reference(args[1], "xdg_toplevel")
                child = self.create(args[0], "zxdg_toplevel_decoration_v1")
                child.data.update(top=top, surface=top.data["surface"])
            else:
                surface = self.reference(args[1], "wl_surface")
                child = self.create(args[0], "org_kde_kwin_server_decoration")
                child.data["surface"] = surface
            return
        if key in (("zxdg_toplevel_decoration_v1", False, "configure"),
                   ("org_kde_kwin_server_decoration", False, "mode")):
            count(args, 1)
            mode = integer(args[0], 0)
            require(mode in (0, 1, 2), "Invalid decoration mode")
            if interface == "zxdg_toplevel_decoration_v1":
                require(mode != 0, "Invalid xdg decoration mode")
                obj.data["top"].data["decoration"] = mode
            else:
                obj.data["surface"].data["pending"]["decoration"] = mode
            return
        if sent and method in ("destroy", "release"):
            count(args, 0)
            if interface in STRICT_INTERFACES:
                minimum = DESTRUCTORS.get((interface, method))
                require(minimum is not None and obj.version >= minimum,
                        "Invalid destructor or destructor version: " + interface + "." + method)
            self.destroy(obj)
            return
        signature = HARMLESS.get(key)
        if signature is not None:
            count(args, len(signature))
            for value, kind in zip(args, signature):
                if kind == "i":
                    integer(value)
                elif kind == "s":
                    text(value)
                elif kind == "a":
                    require(isinstance(value, Opaque) and value.kind == "array", "Expected a protocol array")
                elif kind == "o":
                    require(value is None or (isinstance(value, Reference) and not value.new), "Expected an object")
                    if value is not None:
                        self.lookup(value.interface, value.ident)
            return
        require(interface not in STRICT_INTERFACES,
                "Unmodeled message/direction: " + interface + "." + method,
                "unknown_relevant_protocol", "unsupported")
        # Unrelated input/clipboard/cursor objects still participate in the ID namespace.
        # Unknown buffer factories are retained, but cannot supply shm pixel evidence.
        for value in args:
            if isinstance(value, Reference) and value.new:
                require(value.interface not in STRICT_INTERFACES - {"wl_buffer"},
                        "Unmodeled creator of " + value.interface, "unknown_relevant_protocol", "unsupported")
                self.create(value, version=obj.version)

    def receipt(self, commit):
        # Equivalent allocations can share a receipt only while the effective
        # render configuration is continuous. A -> B -> A is a new epoch.
        frame = commit.surface.data["frameReceipts"].get(commit.configuration_epoch)
        for receipt in (frame, self.sync_receipt):
            if receipt is not None and receipt["throughLine"] >= commit.line:
                return receipt
        return None

    def output_record(self, obj):
        data, glob = obj.data, obj.data["globalObject"]
        return dict(obj.identity(), globalId=glob.ident, globalGeneration=glob.generation,
                    name=data["name"], nameSource=data.get("nameSource"),
                    scale=data["scale"], scaleLine=data["scaleLine"],
                    scaleSource="wl_output.scale" if data["scaleLine"] else "protocol default 1",
                    doneLine=data["doneLine"], logicalSize=data.get("logicalSize"),
                    modePixels=data.get("modePixels"),
                    ready=(not data["pending"] and not data["xdgPending"] and
                           (obj.version == 1 or data["doneLine"] is not None)),
                    live=(obj.destroyed is None and glob.removed is None))


DESTRUCTORS = {(interface, "destroy"): 1 for interface in (
    "wl_shm_pool", "wl_buffer", "wl_surface", "xdg_wm_base", "xdg_surface", "xdg_toplevel",
    "wp_viewporter", "wp_viewport", "wp_fractional_scale_manager_v1", "wp_fractional_scale_v1",
    "zxdg_output_manager_v1", "zxdg_output_v1", "wl_subcompositor", "wl_subsurface",
    "zxdg_decoration_manager_v1", "zxdg_toplevel_decoration_v1",
)}
DESTRUCTORS.update({("wl_shm", "release"): 2, ("wl_output", "release"): 3,
                    ("org_kde_kwin_server_decoration", "release"): 1})


HARMLESS = {}
for _interface, _sent, _methods in (
    ("wl_shm", False, {"format": "i"}),
    ("wl_surface", True, {"damage": "iiii", "damage_buffer": "iiii", "set_input_region": "o", "set_opaque_region": "o"}),
    ("xdg_wm_base", True, {"pong": "i"}),
    ("xdg_wm_base", False, {"ping": "i"}),
    ("xdg_toplevel", True, {"set_parent": "o", "show_window_menu": "oiii", "move": "oi", "resize": "oii",
                            "set_max_size": "ii", "set_min_size": "ii", "set_maximized": "", "unset_maximized": "",
                            "set_fullscreen": "o", "unset_fullscreen": ""}),
    ("xdg_toplevel", False, {"close": "", "configure_bounds": "ii", "wm_capabilities": "a"}),
    ("wl_subsurface", True, {"set_position": "ii", "place_above": "o", "place_below": "o", "set_sync": "", "set_desync": ""}),
    ("zxdg_toplevel_decoration_v1", True, {"set_mode": "i", "unset_mode": ""}),
    ("org_kde_kwin_server_decoration", True, {"request_mode": "i"}),
    ("org_kde_kwin_server_decoration_manager", False, {"default_mode": "i"}),
):
    for _method, _signature in _methods.items():
        HARMLESS[(_interface, _sent, _method)] = _signature


def note(report, status, code, detail, line=None):
    diagnostic = {"status": status, "code": code, "detail": detail}
    if line is not None:
        diagnostic["line"] = line
    report["diagnostics"].append(diagnostic)


def problem(report, error, line=None):
    note(report, error.status, error.code, error.detail, error.line or line)


def status_of(diagnostics):
    statuses = {entry["status"] for entry in diagnostics}
    return "fail" if "fail" in statuses else "unsupported" if "unsupported" in statuses else "pass"


def rectangle(value, label):
    require(isinstance(value, list) and len(value) == 4 and all(type(v) is int for v in value),
            "Invalid Qt " + label, "malformed_qt")
    require(value[2] > 0 and value[3] > 0, "Empty Qt " + label, "malformed_qt")
    return value


def positive_number(value):
    return (type(value) is int and value > 0 or
            type(value) is float and math.isfinite(value) and value > 0)


def qt_snapshot(row, report):
    qt = row.get("qt")
    require(qt is not None, "Observer sample is unavailable", "missing_qt", "unsupported")
    require(isinstance(qt, dict), "Qt sample must be the raw observer object", "malformed_qt")
    require(type(qt.get("pid")) is int and qt["pid"] > 0, "Missing/invalid observer PID", "malformed_qt")
    report["pid"] = qt["pid"]
    require(qt.get("qpa") in ("wayland", "wayland-egl"), "Observer did not report native Wayland QPA", "wrong_qpa")
    screens = qt.get("screens")
    require(isinstance(screens, list) and screens, "Missing Qt screen observations", "missing_qt", "unsupported")
    names = set()
    for screen in screens:
        require(isinstance(screen, dict) and isinstance(screen.get("name"), str) and screen["name"],
                "Invalid Qt screen identity", "malformed_qt")
        require(screen["name"] not in names and positive_number(screen.get("dpr")),
                "Ambiguous Qt screens or invalid screen DPR", "malformed_qt")
        names.add(screen["name"])
        rectangle(screen.get("logical"), "screen rectangle")
    window = qt.get("window")
    require(isinstance(window, dict), "Observer found no exposed, visible portalWindow", "qt_not_mapped")
    rectangle(window.get("logical"), "client rectangle")
    rectangle(window.get("logicalFrame"), "frame rectangle")
    require(isinstance(window.get("screen"), str) and window["screen"] in names
            and positive_number(window.get("dpr")), "Invalid Qt window screen/DPR", "malformed_qt")
    report.update(qtLogical=window["logical"], qtLogicalFrame=window["logicalFrame"],
                  qtDpr=window["dpr"], qtScreen=window["screen"])
    return window


def native_measure(commit, report):
    state = commit.state
    buffer = state["buffer"]
    report.update(bufferScale=state["scale"], bufferTransform=state["transform"],
                  viewportSource=numbers(state["source"]), viewportDestination=numbers(state["destination"]),
                  committedFractionalPreference=commit.preference,
                  windowGeometry=numbers(state["geometry"]), latestCommitLine=commit.line)
    require(buffer is not None, "Surface has no committed backing buffer", "not_mapped")
    report["buffer"] = dict(buffer.identity(), **buffer.data)
    require("pixels" in buffer.data, "Committed buffer was not created by wl_shm_pool.create_buffer",
            "unmeasured_buffer_factory", "unsupported")
    require(buffer.data["format"] in (0, 1), "Only the software Qt ARGB8888/XRGB8888 layouts are measured",
            "unmeasured_shm_format", "unsupported")
    width, height = buffer.data["pixels"]
    report["buffer"].update(width=width, height=height)
    transformed = (height, width) if state["transform"] in (1, 3, 5, 7) else (width, height)
    base = tuple(Fraction(v, state["scale"]) for v in transformed)
    source = state["source"] or (Fraction(0), Fraction(0), *base)
    require(source[0] + source[2] <= base[0] and source[1] + source[3] <= base[1],
            "Viewport source exceeds the measured buffer", "invalid_viewport")
    logical = state["destination"] or source[2:]
    require(all(v.denominator == 1 and v > 0 for v in logical),
            "Non-integral surface size without a viewport destination", "invalid_surface_size")
    pixels = tuple(v * state["scale"] for v in source[2:])
    ratio = tuple(p / size for p, size in zip(pixels, logical))
    geometry = state["geometry"] or (0, 0, *logical)
    report.update(logicalSurfaceSize=numbers(logical), sampledBufferPixels=numbers(pixels),
                  effectiveRatio=numbers(ratio), windowGeometry=numbers(geometry),
                  geometrySource="xdg_surface.set_window_geometry" if state["geometry"] else "default surface bounds",
                  surfaceMargins=[number(Fraction(geometry[0])), number(Fraction(geometry[1])),
                                  number(logical[0] - geometry[0] - geometry[2]),
                                  number(logical[1] - geometry[1] - geometry[3])])
    require(state["offset"] == (0, 0), "Nonzero surface buffer offsets require an additional coordinate model",
            "unmodeled_buffer_offset", "unsupported")
    require(min(geometry[:2]) >= 0 and geometry[0] + geometry[2] <= logical[0]
            and geometry[1] + geometry[3] <= logical[1],
            "Window geometry exceeds the single measured surface", "geometry_outside_surface")
    require(not any(role.destroyed is None and role.data["surface"].data["mapped"]
                    for role in commit.surface.data["children"]),
            "Mapped subsurfaces require independent pixel/geometry accounting", "unmeasured_subsurfaces", "unsupported")
    return logical, pixels, ratio, geometry


def compare_geometry(commit, window, measurement, report):
    logical, pixels, ratio, geometry = measurement
    client, frame = window["logical"], window["logicalFrame"]
    margins = (client[0] - frame[0], client[1] - frame[1],
               frame[0] + frame[2] - client[0] - client[2],
               frame[1] + frame[3] - client[1] - client[3])
    report["qtFrameMargins"] = list(margins)
    require(min(margins) >= 0, "Qt client is outside its logical frame", "qt_geometry_mismatch")
    mode = commit.state["decoration"]
    report["decorationMode"] = {None: "unnegotiated", 0: "none", 1: "client-side", 2: "server-side"}[mode]
    if any(margins):
        require(mode in (1, 2), "Nonzero Qt frame margins without a measured decoration mode",
                "unmeasured_decorations", "unsupported")
    expected = frame[2:] if mode == 1 else client[2:]
    require(tuple(geometry[2:]) == tuple(expected),
            "Committed window geometry does not match the Qt client/frame after decoration accounting",
            "qt_geometry_mismatch")
    report["derivedClientPixels"] = numbers(tuple(size * scale for size, scale in zip(client[2:], ratio)))
    if commit.configure:
        report["configure"] = commit.configure
        hint = commit.configure["size"]
        require(hint is None or all(value == 0 or value == actual for value, actual in zip(hint, geometry[2:])),
                "Acknowledged nonzero configure dimensions disagree with committed window geometry",
                "configure_geometry_mismatch")


def capture(replay, row, report, previous_end):
    report.update(wireLine=replay.line, wireSha256=replay.digest.hexdigest(), peer=replay.peer,
                  peerEnd=replay.peer_end, sourceKind="native per-wl_client protocol logger")
    outputs = [replay.output_record(obj) for obj in replay.outputs]
    report["outputs"] = outputs
    window = None
    try:
        window = qt_snapshot(row, report)
    except EvidenceError as exc:
        problem(report, exc)
    if report.get("pid") is not None and report["pid"] != replay.peer["pid"]:
        note(report, "fail", "observer_peer_mismatch", "Authenticated Qt PID disagrees with native peer credentials")
    if replay.peer_end is not None:
        note(report, "fail", "closed_connection", "The selected native connection was destroyed before this stage boundary")
    candidates = [surface for surface in replay.surfaces
                  if surface.destroyed is None and surface.data["mapped"] and surface.data["top"]
                  and surface.data["top"].destroyed is None and surface.data["top"].data.get("appId") == APP_ID
                  and surface.data["top"].data["title"] in CAPTIONS]
    if len(candidates) != 1:
        note(report, "fail" if candidates or any(s.data["everPortal"] for s in replay.surfaces) else "unsupported",
             "ambiguous_portal" if len(candidates) > 1 else "no_mapped_portal",
             "Expected exactly one mapped native Portal title; found " + str(len(candidates)))
        report["portalCandidates"] = [surface.identity() for surface in candidates]
        return None
    surface = candidates[0]
    data, top, xdg = surface.data, surface.data["top"], surface.data["xdg"]
    report.update(surface=surface.identity(), xdgSurface=xdg.identity(), toplevel=top.identity(), title=top.data["title"],
                  appId=top.data.get("appId"), mapEpoch=data["mapEpoch"], configurationEpoch=data["configurationEpoch"],
                  fractionalPreferredScale=data["preference"], fractionalPreferenceLine=data["preferenceLine"],
                  preferredBufferScale=data["preferredBufferScale"])
    members = []
    member_objects = []
    for event in data["members"].values():
        member_objects.append(event["output"])
        members.append(dict(replay.output_record(event["output"]), enterLine=event["line"]))
    report["nativeMembership"] = members
    names = {member["name"] for member in members}
    globals_seen = {obj.data["globalObject"].key() for obj in member_objects}
    expected_output = row.get("output")
    if not members:
        note(report, "unsupported", "missing_native_membership", "No live wl_surface.enter membership at the stage boundary")
    elif None in names:
        note(report, "unsupported", "missing_output_name", "Native membership lacks a wl_output/xdg-output name")
    elif len(globals_seen) != 1 or names != {expected_output}:
        note(report, "fail", "native_output_mismatch", "Measured membership is not exclusively the declared stage output")
    if any(not member["live"] for member in members):
        note(report, "fail", "dead_output_membership", "Surface membership references a removed/released output")
    if any(not member["ready"] for member in members):
        note(report, "unsupported", "incomplete_output_batch", "Output property batch has no terminating done event")
    if data["attach"] is not UNSET or data["pending"]:
        note(report, "unsupported", "pending_surface_state", "wireEnd precedes commit of pending buffer/scale/geometry state")
    expected = HOT_SCALE.get(row["name"])
    matching = [member for member in members if member["name"] == expected_output]
    if matching:
        scales = {member["scale"] for member in matching}
        if len(scales) != 1:
            note(report, "fail", "ambiguous_output_scale", "Bindings for one output disagree on native scale")
        else:
            native_scale = next(iter(scales))
            if expected is None:
                expected = native_scale
            if native_scale != expected:
                note(report, "fail", "native_scale_mismatch", "Measured native output scale does not match the stage's required scale")
    report["expectedScale"] = expected
    if window and window["screen"] != expected_output:
        note(report, "fail", "qt_screen_mismatch", "Qt window screen disagrees with native stage membership")
    if expected is not None and window:
        if window["dpr"] != expected:
            note(report, "fail", "qt_dpr_mismatch", "Qt window DPR does not match the required native scale")
        qt_screens = [screen for screen in row["qt"]["screens"] if screen["name"] == expected_output]
        if len(qt_screens) != 1 or qt_screens[0]["dpr"] != expected:
            note(report, "fail", "qt_screen_dpr_mismatch", "Qt screen DPR disagrees with the measured native output")
    if data["fractional"] is not None and data["preference"] is None:
        note(report, "unsupported", "missing_fractional_preference", "Negotiated fractional-scale object has no preferred_scale event")
    if expected is not None and data["preference"] is not None and data["preference"] != expected * 120:
        note(report, "fail", "fractional_preference_mismatch", "Native fractional preference disagrees with the required scale")
    latest = data["commits"][-1]
    try:
        measurement = native_measure(latest, report)
        if expected is not None:
            logical, pixels, ratio, geometry = measurement
            required_pixels = tuple(math.floor(size * expected + Fraction(1, 2)) for size in logical)
            if pixels != required_pixels:
                note(report, "fail", "backing_scale_mismatch", "Measured source pixels per logical surface do not match the required scale")
        if window:
            compare_geometry(latest, window, measurement, report)
    except EvidenceError as exc:
        problem(report, exc, latest.line)
    entered = max((member["enterLine"] for member in matching), default=0)
    earliest_line = entered if row["name"] in ("hot2", "hot1", "pre_hide2") else 0
    new_backings = [commit for commit in data["commits"]
                    if commit.end > previous_end and commit.attached and commit.state["buffer"] is not None
                    and commit.xdg is xdg and commit.top is top and commit.map_epoch == latest.map_epoch]
    equivalent = [commit for commit in new_backings if commit.configuration_epoch == latest.configuration_epoch
                  and commit.signature() == latest.signature() and commit.line > earliest_line]
    witness = next((commit for commit in reversed(equivalent) if replay.receipt(commit)), None)
    if not new_backings:
        note(report, "fail", "no_new_backing_commit", "No new backing attach/commit since the preceding stage")
    elif not equivalent:
        note(report, "fail", "no_matching_backing_commit", "No backing commit with the final measured mapping after the native move")
    elif witness is None:
        note(report, "unsupported", "missing_commit_receipt", "No correlated frame completion or post-commit sync for a matching backing commit")
    if new_backings:
        report["latestBackingCommitLine"] = new_backings[-1].line
    if witness:
        report.update(commitLine=witness.line, attachLine=witness.attach_line,
                      committedBuffer=dict(witness.state["buffer"].identity(),
                                           width=witness.state["buffer"].data.get("pixels", (None, None))[0],
                                           height=witness.state["buffer"].data.get("pixels", (None, None))[1]),
                      receipt=replay.receipt(witness))
    report["limitations"].append("Backing dimensions include the full buffer; viewport cropping and CSD/shadow margins are reported separately.")
    return {"surface": surface, "xdg": xdg, "top": top, "line": replay.line, "end": replay.end,
            "replay": replay, "members": member_objects, "outputs": outputs, "witness": witness, "latest": latest}


def global_key(record):
    return record["globalId"], record["globalGeneration"]


def relationships(rows, reports, contexts):
    primary_pids = {reports[name].get("pid") for name in STAGES[:-1]} - {None}
    if len(primary_pids) > 1:
        for name in STAGES[:-1]:
            note(reports[name], "fail", "primary_pid_changed", "Primary stages do not share one observer PID")
    cold_pid = reports["cold"].get("pid")
    if cold_pid is not None and cold_pid in primary_pids:
        note(reports["cold"], "fail", "cold_pid_reused", "Cold launch did not have a new observer PID")
    peer_reports = [report for report in reports.values() if report.get("peer")]
    images = {(report["peer"]["exeDev"], report["peer"]["exeIno"]) for report in peer_reports}
    servers = {report["peer"].get("serverPid") for report in peer_reports} - {None}
    if len(images) > 1 or len(servers) > 1:
        for report in peer_reports:
            note(report, "fail", "native_source_changed", "Stages do not share the same captured executable and inner server")
    hot = STAGES[:4]
    baseline = contexts.get("baseline")
    if baseline:
        for name in hot[1:]:
            current = contexts.get(name)
            if not current:
                continue
            if current["replay"] is not baseline["replay"]:
                note(reports[name], "fail", "hot_connection_changed", "Hot stages selected different native wl_client connections; traces cannot be joined")
                continue
            if any(current[key] is not baseline[key] for key in ("surface", "xdg", "top")):
                note(reports[name], "fail", "hot_identity_changed", "Hot migration recreated the Portal wl_surface or xdg role")
            for event in baseline["surface"].data["breaks"]:
                if baseline["line"] < event["line"] <= current["line"]:
                    note(reports[name], "fail", "hot_mapping_broken", event["reason"], event["line"])
            for line, title in baseline["surface"].data["titleEvents"]:
                if baseline["line"] < line <= current["line"] and title not in CAPTIONS:
                    note(reports[name], "fail", "hot_title_changed", "Identified Portal lost its native title", line)
            for role in baseline["replay"].portal_roles:
                if baseline["line"] < role.created <= current["line"]:
                    note(reports[name], "fail", "hot_new_role", "A new Portal xdg_toplevel was created during the hot interval", role.created)
    for previous_name, name in zip(hot, hot[1:]):
        previous, current = contexts.get(previous_name), contexts.get(name)
        if not previous or not current or previous["surface"] is not current["surface"]:
            continue
        old_globals = {obj.data["globalObject"].key() for obj in previous["members"]}
        new_globals = {obj.data["globalObject"].key() for obj in current["members"]}
        if len(old_globals) != 1 or len(new_globals) != 1 or old_globals == new_globals:
            note(reports[name], "fail", "no_cross_output_move", "Hot stages did not change between two distinct native outputs")
            continue
        events = [event for event in current["surface"].data["membershipEvents"]
                  if previous["line"] < event["line"] <= current["line"]]
        enters = [event for event in events if event["event"] == "enter" and event["output"].data["globalObject"].key() in new_globals]
        leaves = [event for event in events if event["event"] == "leave" and event["output"].data["globalObject"].key() in old_globals]
        reports[name]["moveEvidence"] = {
            "from": rows[previous_name].get("output"), "to": rows[name].get("output"),
            "enterLines": [event["line"] for event in enters], "leaveLines": [event["line"] for event in leaves],
        }
        if not enters or not leaves:
            note(reports[name], "unsupported", "missing_move_events", "Forward/reverse move lacks native enter and leave events")
        elif current["witness"] and current["witness"].line <= enters[-1]["line"]:
            note(reports[name], "fail", "commit_precedes_move", "Confirmed backing commit predates the native destination enter")
    if all(name in contexts for name in hot) and all(contexts[name]["replay"] is baseline["replay"] for name in hot):
        first_name, second_name = rows["baseline"].get("output"), rows["hot2"].get("output")
        if first_name == second_name or rows["hot1"].get("output") != first_name or rows["pre_hide2"].get("output") != second_name:
            note(reports["pre_hide2"], "fail", "wrong_output_journey", "Native journey must be A(1x), B(2x), A(1x), B(2x)")
        identities = {}
        for name in hot:
            for output_name, expected in ((first_name, 1), (second_name, 2)):
                found = [record for record in contexts[name]["outputs"] if record["live"] and record["name"] == output_name]
                keys = {global_key(record) for record in found}
                if not found:
                    note(reports[name], "unsupported", "missing_independent_output", "Both native named outputs must already exist at every hot stage")
                elif len(keys) != 1:
                    note(reports[name], "fail", "ambiguous_output_identity", "One output name identifies multiple globals")
                else:
                    key = next(iter(keys))
                    if output_name in identities and identities[output_name] != key:
                        note(reports[name], "fail", "output_recreated", "A named output was replaced during the hot interval")
                    identities[output_name] = key
                    if any(not record["ready"] for record in found):
                        note(reports[name], "unsupported", "incomplete_independent_output", "Independent output metadata is incomplete")
                    if any(record["scale"] != expected for record in found):
                        note(reports[name], "fail", "output_scale_changed_in_place", "The two native outputs did not retain independent 1x and 2x scales")
        end = contexts["pre_hide2"]["line"]
        for output in baseline["replay"].outputs:
            glob = output.data["globalObject"]
            for output_name, expected in ((first_name, 1), (second_name, 2)):
                if identities.get(output_name) != glob.key():
                    continue
                changed = [line for line, scale in output.data["scaleEvents"] if baseline["line"] < line <= end and scale != expected]
                if changed or (glob.removed is not None and baseline["line"] < glob.removed <= end):
                    note(reports["pre_hide2"], "fail", "output_mutated_during_hot", "Participating native output was rescaled or removed during hot migration")
    before, reopened = contexts.get("pre_hide2"), contexts.get("reopened")
    if before and reopened:
        if before["replay"] is not reopened["replay"]:
            reports["reopened"]["reopenKind"] = "different native connection"
            note(reports["reopened"], "unsupported", "unbounded_cross_connection_hide",
                 "Separate stage boundaries do not establish native hide order across different connections; no traces were joined")
            return
        through = reopened["witness"].line if reopened["witness"] else reopened["latest"].line
        hides = [event for event in before["surface"].data["breaks"]
                 if event["wasMapped"] and before["line"] < event["line"] < through]
        reports["reopened"]["hideEvidence"] = hides
        reports["reopened"]["reopenKind"] = (
            "same surface and role remapped" if all(before[key] is reopened[key] for key in ("surface", "xdg", "top"))
            else "new role on the same surface" if before["surface"] is reopened["surface"] else "new surface")
        if not hides:
            note(reports["reopened"], "fail", "missing_native_hide", "No native unmap/destruction between pre_hide2 and the reopened backing commit")


def validate_tail(stream, replay):
    """Check log/lifetime integrity after the last sample without applying state."""
    report = {"fromByte": replay.end, "fromLine": replay.line + 1,
              "checkedThroughByte": replay.end, "checkedThroughLine": replay.line,
              "reachedEof": False, "peerEnd": replay.peer_end, "diagnostics": []}
    line_number, end, timestamp = replay.line, replay.end, replay.last_time
    closed = replay.peer_end is not None
    try:
        require(replay.peer is not None, "Cannot bind the trace tail without a valid peer header",
                "missing_peer_header", "unsupported")
        while True:
            raw = stream.readline()
            if not raw:
                report["reachedEof"] = True
                break
            line_number += 1
            end += len(raw)
            require(not closed, "Content follows the native connection's destruction marker", "closed_connection")
            require(raw.endswith(b"\n"), "Native trace tail ends with an incomplete line", "partial_tail")
            line = raw.decode("utf-8").rstrip("\n")
            if line.startswith("# f053-peer-end "):
                peer_end = native_record(line[len("# f053-peer-end "):])
                require(all(type(peer_end.get(field)) is int and peer_end[field] == replay.peer[field]
                            for field in ("pid", "serial")),
                        "Native connection end marker does not match its peer header", "peer_end_mismatch")
                report["peerEnd"] = dict(peer_end, line=line_number, wireEnd=end)
                closed = True
            else:
                require(not line.startswith("# f053-peer "), "Another peer header occurs in the same file", "ambiguous_connection")
                require(not line.startswith("# f053-error"), line, "native_logger_error")
                match = WIRE.fullmatch(line)
                require(match is not None, "Malformed or non-protocol content in the native trace tail", "malformed_tail")
                current_time = Fraction(line[1:line.index("]")].strip())
                require(current_time >= timestamp, "Native server timestamps moved backwards", "ambiguous_server_order")
                timestamp = current_time
                values = arguments(match["args"])
                if match["interface"] == "wl_display" and not match["sent"] and match["method"] == "error":
                    raise EvidenceError("fail", "server_protocol_error",
                                        "Native server emitted wl_display.error in the trace tail: " + repr(values))
            report.update(checkedThroughByte=end, checkedThroughLine=line_number)
    except EvidenceError as exc:
        problem(report, exc, line_number)
    except UnicodeError as exc:
        note(report, "fail", "invalid_encoding", str(exc), line_number)
    except ValueError as exc:
        note(report, "fail", "malformed_tail", str(exc), line_number)
    except OSError as exc:
        note(report, "unsupported", "unreadable_trace_tail", str(exc), line_number)
    report["status"] = status_of(report["diagnostics"])
    return report


def audit(directory):
    reports = {name: {"name": name, "status": "unsupported", "diagnostics": [], "limitations": []} for name in STAGES}
    result = {"schema": "f053-wayland-live-buffer-audit-v2", "status": "unsupported", "hotStatus": "unsupported",
              "diagnostics": [], "limitations": LIMITATIONS, "stages": [reports[name] for name in STAGES], "traces": {}}
    try:
        raw_rows = json.loads((directory / "stages.json").read_text(encoding="utf-8"),
                              object_pairs_hook=unique_json, parse_constant=reject_constant,
                              parse_float=finite_json_float)
        require(isinstance(raw_rows, list), "stages.json must be an ordered array", "malformed_stages")
        rows = {}
        positions = []
        for row in raw_rows:
            require(isinstance(row, dict) and row.get("name") in STAGES, "Unknown/malformed stage row", "malformed_stages")
            name = row["name"]
            require(name not in rows, "Duplicate stage: " + name, "malformed_stages")
            rows[name] = row
            positions.append(STAGES.index(name))
        require(positions == sorted(positions), "Stage list is out of order", "malformed_stages")
    except (OSError, UnicodeError, ValueError, EvidenceError) as exc:
        error = exc if isinstance(exc, EvidenceError) else EvidenceError("unsupported" if isinstance(exc, OSError) else "fail", "unreadable_stages", str(exc))
        problem(result, error)
        rows = {}
    valid = {}
    for name in STAGES:
        report = reports[name]
        row = rows.get(name)
        if row is None:
            note(report, "unsupported", "missing_stage", "Required stage was not recorded")
            continue
        report.update(trace=row.get("trace"), wireEnd=row.get("wireEnd"), output=row.get("output"), qt=row.get("qt"))
        trace = row.get("trace")
        if not isinstance(trace, str) or TRACE_NAME.fullmatch(trace) is None:
            note(report, "fail", "wrong_trace", "Stage must name one exact server-<pid>-<serial>.wire native trace; client logs are diagnostics only")
            continue
        if type(row.get("wireEnd")) is not int or row["wireEnd"] <= 0:
            note(report, "unsupported", "missing_wire_boundary", "Stage has no positive complete-line byte boundary")
            continue
        if row["wireEnd"] > sys.maxsize:
            note(report, "fail", "invalid_wire_boundary", "wireEnd exceeds the supported file offset range")
            continue
        if not isinstance(row.get("output"), str) or not row["output"]:
            note(report, "unsupported" if row.get("output") in (None, "") else "fail",
                 "missing_stage_output", "Stage has no valid observed native output name")
            continue
        if row.get("expectedOutput") is not None and row.get("expectedOutput") != row.get("output"):
            note(report, "fail", "controller_destination_mismatch", "Observed native output differs from the controller's intended destination")
        if row.get("issues"):
            report["journeyIssues"] = row["issues"]
            note(report, "fail", "journey_reported_failure", "The capture reported an unsuccessful stage action/observation")
        valid[name] = row
    contexts = {}
    for trace in dict.fromkeys(row["trace"] for row in valid.values()):
        replay = Replay(trace)
        selected = [name for name in STAGES if name in valid and valid[name]["trace"] == trace]
        previous_end = 0
        error = None
        stream = None
        trace_report = {"diagnostics": [], "tail": None}
        try:
            stream = open(directory / trace, "rb", opener=lambda path, flags:
                          os.open(path, flags | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK))
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Native trace is not a regular file", "invalid_trace_file")
        except (OSError, EvidenceError) as exc:
            if stream is not None:
                stream.close()
            stream = None
            error = exc if isinstance(exc, EvidenceError) else EvidenceError("unsupported", "missing_trace", str(exc))
        try:
            for name in selected:
                row, report = valid[name], reports[name]
                boundary = row["wireEnd"]
                if error is None and boundary <= previous_end:
                    error = EvidenceError("fail", "nonmonotonic_boundary", "Per-launch wireEnd boundaries must strictly increase")
                if error is None:
                    try:
                        while replay.end < boundary:
                            raw = stream.readline(boundary - replay.end)
                            require(bool(raw), "Trace ends before its declared wireEnd", "short_trace", "unsupported")
                            replay.consume(raw)
                        context = capture(replay, row, report, previous_end)
                        if context:
                            contexts[name] = context
                    except EvidenceError as exc:
                        error = exc
                        if error.line is None:
                            error.line = replay.line
                    except OSError as exc:
                        error = EvidenceError("unsupported", "unreadable_trace", str(exc), replay.line)
                if error:
                    problem(report, error)
                    report.update(parsedThroughLine=replay.line, parsedThroughByte=replay.end)
                    if "pid" not in report:
                        try:
                            qt_snapshot(row, report)
                        except EvidenceError as exc:
                            problem(report, exc)
                previous_end = boundary
            if error is not None:
                problem(trace_report, error)
            if stream is not None:
                trace_report["tail"] = validate_tail(stream, replay)
                trace_report["diagnostics"].extend(trace_report["tail"]["diagnostics"])
        finally:
            if stream is not None:
                stream.close()
        trace_report.update(peer=replay.peer, peerEnd=replay.peer_end,
                            protocolLines=replay.protocol_lines, metadataLines=replay.nonwire_lines,
                            parsedThroughByte=replay.end, parsedThroughLine=replay.line)
        trace_report["status"] = status_of(trace_report["diagnostics"])
        result["traces"][trace] = trace_report
    relationships(rows, reports, contexts)
    for report in reports.values():
        report["status"] = status_of(report["diagnostics"])
    hot_traces = {valid[name]["trace"] for name in STAGES[:4] if name in valid}
    trace_diagnostics = [item for trace in result["traces"].values() for item in trace["diagnostics"]]
    result["hotStatus"] = status_of(
        [item for name in STAGES[:4] for item in reports[name]["diagnostics"]] +
        [item for name in hot_traces for item in result["traces"][name]["diagnostics"]])
    result["status"] = status_of(result["diagnostics"] + trace_diagnostics +
                                 [item for report in reports.values() for item in report["diagnostics"]])
    return result


def main():
    if len(sys.argv) != 2:
        print("usage: audit.py EVIDENCE_DIRECTORY", file=sys.stderr)
        return 2
    directory = Path(sys.argv[1])
    result = audit(directory)
    try:
        (directory / "audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except OSError as exc:
        print("cannot write audit.json: " + str(exc), file=sys.stderr)
        return 2
    for stage in result["stages"]:
        print(stage["name"] + ": " + stage["status"] +
              (" — " + "; ".join(item["code"] for item in stage["diagnostics"]) if stage["diagnostics"] else ""))
    for name, trace in result["traces"].items():
        if trace["diagnostics"]:
            print("trace " + name + ": " + trace["status"] + " — " +
                  "; ".join(item["code"] for item in trace["diagnostics"]))
    return {"pass": 0, "fail": 1, "unsupported": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
