"""Offline F133 wire audit. audit() returns a JSON-serializable evidence report."""

import json
from pathlib import Path
import re


_MARKS = ("beforeA", "beforeCancel", "beforeB", "beforeUp", "afterB")
_PEERS = ("source", "target")
_PREFIX = r"^\[\s*(\d+(?:\.\d+)?)\]\s*(?:\{[^{}]*\}\s*)?"
_LINE = re.compile(
    _PREFIX + r"(?P<discarded>discarded\s+)?(?P<arrow>->\s*)?(?P<interface>[a-zA-Z_]\w*)[@#](?P<object>\d+)"
    r"\.(?P<method>[a-zA-Z_]\w*)\((?P<arguments>.*)\)$"
)
_DISCARDED_UNKNOWN = re.compile(_PREFIX + r"discarded \[unknown\][@#](?P<id>\d+)\.\[event \d+\]\(\d+ fd, \d+ byte\)$")
# A discarded negotiation hint is not a delivery. An ambiguous contact,
# cancellation, or transfer is not sufficient evidence for either outcome.
_DECISIVE = {"wl_touch.down", "wl_touch.up", "wl_touch.cancel", "wl_pointer.button",
             "wl_data_source.cancelled", "wl_data_source.send", "wl_data_source.dnd_finished",
             "wl_data_source.dnd_drop_performed", "wl_data_device.enter", "wl_data_device.leave",
             "wl_data_device.drop", "wl_data_device.data_offer"}
_OBJECT = re.compile(r"(?:(new id)\s+)?(\[unknown\]|[a-zA-Z_]\w*)[@#](\d+)")
_ARGUMENT = re.compile(
    r'(?:-?\d+(?:\.\d+)?|nil|null|fd -?\d+|array\[\d+\]|'
    r'(?:new id\s+)?(?:\[unknown\]|[a-zA-Z_]\w*)[@#]\d+|'
    r'"(?:[^"\\\r\n]|\\[^\r\n])*")'
)
_TRACKED = {
    "wl_compositor", "wl_surface", "wl_seat", "wl_touch", "wl_pointer",
    "wl_data_device_manager", "wl_data_device", "wl_data_source", "wl_data_offer",
}
_CRITICAL = {"wl_touch", "wl_data_device", "wl_data_source", "wl_data_offer", "wl_data_device_manager"}
_HINT = re.compile(r"(?:^\[\s*\d|\b[a-zA-Z_]\w*[@#]\d+\.[a-zA-Z_]\w*)")
# u/i: protocol integers; f: fixed-point spelling; t/q: required/nullable string;
# o/n: existing/new typed object. Keep original tokens as well as decoded fields.
_SCHEMA = {
    "wl_display.get_registry": ("request", "id:n/wl_registry"),
    "wl_display.delete_id": ("event", "id:u"),
    "wl_display.error": ("event", "object:o/* code:u message:t"),
    "wl_registry.bind": ("request", "global:u interface:t version:u id:n/*"),
    "wl_compositor.create_surface": ("request", "id:n/wl_surface"),
    "wl_surface.destroy": ("request", ""),
    "wl_seat.get_touch": ("request", "id:n/wl_touch"),
    "wl_seat.get_pointer": ("request", "id:n/wl_pointer"),
    "wl_seat.release": ("request", ""),
    "wl_pointer.release": ("request", ""),
    "wl_pointer.button": ("event", "serial:u time:u button:u state:u"),
    "wl_touch.release": ("request", ""),
    "wl_touch.down": ("event", "serial:u time:u surface:o/wl_surface contact:i x:f y:f"),
    "wl_touch.up": ("event", "serial:u time:u contact:i"),
    "wl_touch.motion": ("event", "time:u contact:i x:f y:f"),
    "wl_touch.frame": ("event", ""),
    "wl_touch.cancel": ("event", ""),
    "wl_touch.shape": ("event", "contact:i major:f minor:f"),
    "wl_touch.orientation": ("event", "contact:i orientation:f"),
    "wl_data_device_manager.create_data_source": ("request", "id:n/wl_data_source"),
    "wl_data_device_manager.get_data_device": ("request", "id:n/wl_data_device seat:o/wl_seat"),
    "wl_data_device.start_drag": ("request", "source:o/wl_data_source origin:o/wl_surface icon:o/wl_surface serial:u"),
    "wl_data_device.set_selection": ("request", "source:o/wl_data_source serial:u"),
    "wl_data_device.release": ("request", ""),
    "wl_data_device.data_offer": ("event", "id:n/wl_data_offer"),
    "wl_data_device.enter": ("event", "serial:u surface:o/wl_surface x:f y:f offer:o/wl_data_offer"),
    "wl_data_device.leave": ("event", ""),
    "wl_data_device.motion": ("event", "time:u x:f y:f"),
    "wl_data_device.drop": ("event", ""),
    "wl_data_device.selection": ("event", "offer:o/wl_data_offer"),
    "wl_data_source.offer": ("request", "mime:t"),
    "wl_data_source.destroy": ("request", ""),
    "wl_data_source.set_actions": ("request", "actions:u"),
    "wl_data_source.target": ("event", "mime:q"),
    "wl_data_source.send": ("event", "mime:t fd:fd"),
    "wl_data_source.cancelled": ("event", ""),
    "wl_data_source.dnd_drop_performed": ("event", ""),
    "wl_data_source.dnd_finished": ("event", ""),
    "wl_data_source.action": ("event", "action:u"),
    "wl_data_offer.offer": ("event", "mime:t"),
    "wl_data_offer.accept": ("request", "serial:u mime:q"),
    "wl_data_offer.receive": ("request", "mime:t fd:fd"),
    "wl_data_offer.destroy": ("request", ""),
    "wl_data_offer.finish": ("request", ""),
    "wl_data_offer.set_actions": ("request", "actions:u preferred:u"),
    "wl_data_offer.source_actions": ("event", "actions:u"),
    "wl_data_offer.action": ("event", "action:u"),
}
_CREATES = {
    "wl_registry.bind": {},
    "wl_compositor.create_surface": {"compositor": "self"},
    "wl_seat.get_touch": {"seat": "self"},
    "wl_seat.get_pointer": {"seat": "self"},
    "wl_data_device_manager.create_data_source": {"manager": "self"},
    "wl_data_device_manager.get_data_device": {"manager": "self", "seat": "seat"},
    "wl_data_device.data_offer": {"device": "self"},
}


def _parts(text):
    if not text:
        return []
    parts, start, quoted, escaped = [], 0, False, False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    if quoted or escaped or any(not part for part in parts):
        raise ValueError("unterminated or empty argument")
    return parts


def _value(token, kind):
    if kind in ("u", "i"):
        if not re.fullmatch(r"-?\d+", token):
            raise ValueError("invalid integer")
        value = int(token)
        if not ((0 <= value < 2**32) if kind == "u" else (-2**31 <= value < 2**31)):
            raise ValueError("integer outside protocol range")
        return value
    if kind == "f":
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", token):
            raise ValueError("invalid fixed-point value")
        return token
    if kind in ("t", "q"):
        if kind == "q" and token in ("nil", "null"):
            return None
        value = json.loads(token)
        if not isinstance(value, str):
            raise ValueError("expected quoted string")
        return value
    if kind == "fd":
        if not re.fullmatch(r"fd \d+", token):
            raise ValueError("invalid file descriptor spelling")
        return int(token[3:])
    mode, expected = kind.split("/")
    if mode == "o" and token in ("nil", "null"):
        return None
    match = _OBJECT.fullmatch(token)
    if not match or bool(match[1]) != (mode == "n"):
        raise ValueError("invalid object argument")
    interface, number = match[2], int(match[3])
    if not 0 < number < 2**32 or (expected != "*" and interface != expected):
        raise ValueError("wrong object type or ID")
    return {"interface": interface, "object": number}


class _Log:
    def __init__(self, peer, data, marks, errors):
        self.peer, self.records, self.nodes = peer, [], {}
        self.active, self.generations = {}, {}
        self.discarded = []
        offset = 0
        for number, line in enumerate(data.splitlines(keepends=True), 1):
            try:
                raw = line.decode("utf-8")
            except UnicodeDecodeError:
                errors.append(f"{peer}:{number}: invalid UTF-8 in native log")
                offset += len(line)
                continue
            text = raw.removesuffix("\n")
            zombie = _DISCARDED_UNKNOWN.fullmatch(text)
            if zombie:
                obj = int(zombie["id"])
                self.discarded.append({"line": number, "offset": offset, "raw": raw})
                if offset >= marks["beforeA"][peer] and any(
                        num == obj and live and iface in _CRITICAL for (iface, num), live in self.active.items()):
                    errors.append(f"{peer}:{number}: untyped discarded event overlaps a live audited object")
                offset += len(line)
                continue
            match = _LINE.fullmatch(text)
            tokens = None
            if match:
                try:
                    tokens = _parts(match["arguments"])
                except ValueError:
                    pass
            # Validate one complete native record before ignoring any interface.
            # In particular, a callback must not swallow a fused receive request.
            if not match or tokens is None or any(not _ARGUMENT.fullmatch(token) for token in tokens):
                if match or _HINT.search(raw):
                    reason = "malformed/interleaved wire record"
                    self.records.append({
                        "record": f"{peer}:{number}", "peer": peer, "line": number,
                        "offset": offset, "endOffset": offset + len(line), "raw": raw,
                        "error": reason,
                    })
                    errors.append(f"{peer}:{number} at byte {offset}: {reason}")
                offset += len(line)
                continue
            method = match["interface"] + "." + match["method"]
            if match["discarded"]:
                self.discarded.append({"line": number, "offset": offset, "raw": raw})
                if match["arrow"] or (method in _DECISIVE and offset >= marks["beforeA"][peer]):
                    errors.append(f"{peer}:{number}: discarded or ambiguous {method} during the gesture")
                offset += len(line)
                continue
            if method not in _SCHEMA and match["interface"] not in _CRITICAL:
                offset += len(line)
                continue
            row = {
                "record": f"{peer}:{number}", "peer": peer, "line": number,
                "offset": offset, "endOffset": offset + len(line), "raw": raw,
                "timestamp": match[1], "interface": match["interface"],
                "object": int(match["object"]), "method": match["method"],
                "direction": "request" if match["arrow"] else "event",
                "phase": next((name for name in reversed(_MARKS) if offset >= marks[name][peer]), "setup"),
                "refs": {}, "issues": [],
            }
            offset += len(line)
            self.records.append(row)
            try:
                direction, signature = _SCHEMA[method]
                fields = signature.split()
                row["arguments"] = tokens
                if direction != row["direction"] or len(tokens) != len(fields):
                    raise ValueError("wrong direction or argument count")
                values = {field.split(":")[0]: _value(token, field.split(":")[1])
                          for field, token in zip(fields, tokens)}
                row["values"] = values
                if method == "wl_registry.bind":
                    if values["interface"] not in _TRACKED:
                        self.records.pop()
                        continue
                    if values["id"]["interface"] not in ("[unknown]", values["interface"]):
                        raise ValueError("bind new-ID interface disagrees with interface argument")
                    values["id"]["interface"] = values["interface"]
                if row["interface"] in _TRACKED:
                    row["objectGeneration"] = self.resolve(row, row)
                for field in fields:
                    name, kind = field.split(":")
                    if kind.startswith("o/") and method != "wl_display.error":
                        row["refs"][name] = self.resolve(values[name], row) if values[name] else None
                if method in _CREATES:
                    child = values["id"]
                    typed = (child["interface"], child["object"])
                    generation = self.generations.get(typed, 0) + 1
                    self.generations[typed] = generation
                    key = f"{peer}/{typed[0]}@{typed[1]}:{generation}"
                    parents = {name: row.get("objectGeneration") if ref == "self" else row["refs"].get(ref)
                               for name, ref in _CREATES[method].items()}
                    self.nodes[key] = dict(child, generation=generation, key=key,
                                           created=row["record"], destroyed=None, parents=parents)
                    self.active.setdefault(typed, []).append(key)
                    row["newGeneration"] = key
                if row["method"] in ("destroy", "release") and row.get("objectGeneration"):
                    key = row["objectGeneration"]
                    self.nodes[key]["destroyed"] = row["record"]
                    self.active[(row["interface"], row["object"])].remove(key)
                if method == "wl_display.error":
                    errors.append(f"{row['record']}: native protocol error: {values['message']}")
            except (ValueError, KeyError) as exc:
                errors.append(f"{row['record']} at byte {row['offset']}: {method}: {exc}")

    def resolve(self, value, row):
        keys = self.active.get((value["interface"], value["object"]), [])
        if len(keys) == 1:
            return keys[0]
        row["issues"].append(f"{value['interface']}@{value['object']}: {len(keys)} live typed generations")
        return None


def audit(directory, boundaries):
    """Read only the two native logs through afterB; never use cross-client IDs/clocks.

    Boundaries are ordered byte-offset snapshots, not line numbers. The caller owns
    private-compositor/input provenance and payload verification. Wire evidence proves
    requests and events, not bytes received from a pipe or the parent input device.
    """
    facts = {"checks": {}, "records": {}, "objects": {}, "boundaries": boundaries}
    result = {"passed": False, "facts": facts, "errors": []}
    errors, checks = result["errors"], facts["checks"]

    def require(name, condition, reason):
        checks[name] = bool(condition)
        if not condition:
            errors.append(reason)
        return bool(condition)

    if not require("marks", isinstance(boundaries, dict) and list(boundaries) == list(_MARKS)
                   and all(isinstance(boundaries[name], dict) and set(boundaries[name]) == set(_PEERS)
                           and all(type(boundaries[name][peer]) is int and boundaries[name][peer] >= 0
                                   for peer in _PEERS) for name in _MARKS),
                   "marks must be ordered beforeA, beforeCancel, beforeB, beforeUp, afterB with source/target byte offsets"):
        # Keep even malformed inputs JSON-serializable without retaining caller objects.
        facts["boundaries"] = None
        return result
    facts["boundaries"] = {name: dict(boundaries[name]) for name in _MARKS}
    logs, facts["logs"] = {}, {}
    for peer in _PEERS:
        offsets = [boundaries[name][peer] for name in _MARKS]
        path = Path(directory) / f"{peer}-wayland.log"
        try:
            with path.open("rb") as stream:
                size = stream.seek(0, 2)
                stream.seek(0)
                if offsets != sorted(offsets) or offsets[-1] > size:
                    raise ValueError("non-monotonic or out-of-file byte marks")
                data = stream.read(offsets[-1])
            if len(data) != offsets[-1] or any(offset and data[offset - 1] != 10 for offset in offsets):
                raise ValueError("a byte mark splits a native log line or the log was truncated")
        except (OSError, ValueError) as exc:
            errors.append(f"{peer}: cannot audit {path}: {exc}")
            continue
        facts["logs"][peer] = {"path": str(path), "observedBytes": len(data), "fileBytes": size}
        logs[peer] = _Log(peer, data, boundaries, errors)
        facts["logs"][peer]["discarded"] = logs[peer].discarded
        facts["records"][peer] = logs[peer].records
        facts["objects"][peer] = list(logs[peer].nodes.values())
    if errors or len(logs) != 2:
        return result
    source, target = logs["source"], logs["target"]
    rows = {row["record"]: row for log in logs.values() for row in log.records}

    def select(log, interface, method, generation=None):
        return [row for row in log.records if row["interface"] == interface and row["method"] == method
                and (generation is None or row.get("objectGeneration") == generation)]

    def lineage(log, key):
        if not key or key not in log.nodes:
            return False
        node = log.nodes[key]
        return not rows[node["created"]]["issues"] and all(lineage(log, parent) for parent in node["parents"].values())

    relevant_issues = [row["record"] + ": " + "; ".join(row["issues"])
                       for log in logs.values() for row in log.records if row["issues"]
                       and (row["phase"] != "setup" or (log is target and row["interface"] in _CRITICAL))]
    require("unambiguousRecords", not relevant_issues, "unresolved protocol families: " + "; ".join(relevant_issues))
    starts = select(source, "wl_data_device", "start_drag")
    if not require("twoStarts", len(starts) == 2, "expected exactly two source start_drag requests through afterB"):
        return result
    drags = {}
    for ordinal, (label, contact, phase, start) in enumerate(zip(("A", "B"), (7, 22), ("beforeA", "beforeB"), starts), 1):
        device, data_source = start.get("objectGeneration"), start["refs"].get("source")
        seat = source.nodes.get(device, {}).get("parents", {}).get("seat")
        matches = [row for row in select(source, "wl_touch", "down")
                   if row["values"]["serial"] == start["values"]["serial"]
                   and row["refs"].get("surface") == start["refs"].get("origin")
                   and source.nodes.get(row.get("objectGeneration"), {}).get("parents", {}).get("seat") == seat]
        if not require(label + "DownMatch", len(matches) == 1, f"{label}: start_drag must match one down in its own seat/surface family"):
            continue
        down = matches[0]
        touch = down.get("objectGeneration")
        require(label + "Family", all(lineage(source, key) for key in (device, data_source, touch, start["refs"].get("origin")))
                and source.nodes.get(data_source, {}).get("parents", {}).get("manager")
                == source.nodes.get(device, {}).get("parents", {}).get("manager"), f"{label}: ambiguous or unrelated protocol parents")
        require(label + "Start", start["phase"] == down["phase"] == phase and down["offset"] < start["offset"]
                and down["values"]["contact"] == contact and start["values"]["serial"] != 0,
                f"{label}: start must follow contact {contact}'s down in {phase}, not a selection tap")
        drags[label] = {"start": start["record"], "startSequence": ordinal, "down": down["record"],
                        "serial": down["values"]["serial"], "contact": contact, "touch": touch,
                        "device": device, "dataSource": data_source}
    facts["drags"] = drags
    if len(drags) != 2:
        return result
    a, b = drags["A"], drags["B"]
    require("independentB", a["dataSource"] != b["dataSource"] and a["serial"] != b["serial"]
            and a["touch"] == b["touch"] and a["device"] == b["device"],
            "B must use a new source generation and touch-down serial in the same source protocol family")
    touch_cancels = [row for row in select(source, "wl_touch", "cancel") if row["phase"] != "setup"]
    a_cancels = select(source, "wl_data_source", "cancelled", a["dataSource"])
    require("ACancelled", len(touch_cancels) == len(a_cancels) == 1
            and touch_cancels[0].get("objectGeneration") == a["touch"]
            and touch_cancels[0]["phase"] == a_cancels[0]["phase"] == "beforeCancel",
            "A needs exactly one native touch.cancel and same-generation data_source.cancelled between beforeCancel and beforeB")
    a["touchCancels"], a["sourceCancels"] = [r["record"] for r in touch_cancels], [r["record"] for r in a_cancels]
    a_ups = [r for r in select(source, "wl_touch", "up", a["touch"]) if r["values"]["contact"] == 7]
    b_ups = [r for r in select(source, "wl_touch", "up", b["touch"]) if r["values"]["contact"] == 22]
    a["ups"], b["ups"] = [r["record"] for r in a_ups], [r["record"] for r in b_ups]
    require("noAUp", not a_ups, "A has a touch.up instead of cancellation-only termination")
    require("BUp", len(b_ups) == 1 and b_ups[0]["phase"] == "beforeUp"
            and b_ups[0]["values"]["serial"] not in (0, a["serial"], b["serial"])
            and b_ups[0]["offset"] > rows[b["start"]]["offset"], "B needs its own distinct real up serial after beforeUp")
    active, contact_errors = {}, []
    for row in source.records:
        if row["interface"] == "wl_touch" and row.get("objectGeneration") == a["touch"]:
            method, contact = row["method"], row["values"].get("contact")
            if method == "down":
                if contact in active:
                    contact_errors.append(row["record"] + ": duplicate live contact")
                active[contact] = row["record"]
            elif method == "up":
                if contact not in active:
                    contact_errors.append(row["record"] + ": up without a live down")
                active.pop(contact, None)
            elif method == "cancel":
                if row["phase"] != "setup" and active != {7: a["down"]}:
                    contact_errors.append(row["record"] + ": cancel does not terminate exactly A")
                active.clear()
        for drag in (a, b):
            if row["record"] == drag["start"] and active != {drag["contact"]: drag["down"]}:
                contact_errors.append(row["record"] + ": start is not the sole live drag contact")
    require("contactLifetimes", not active and not contact_errors, "invalid touch lifetime: " + "; ".join(contact_errors or [str(active)]))
    facts["selectionTaps"] = [r["record"] for r in source.records if r["interface"] == "wl_touch"
                              and r.get("objectGeneration") == a["touch"] and r["values"].get("contact") in (6, 21)]
    buttons = [r["record"] for log in logs.values() for r in select(log, "wl_pointer", "button") if r["phase"] != "setup"]
    facts["pointerButtons"] = buttons
    require("noMouseSubstitution", not buttons, "pointer.button occurred during the touch-only observation")
    require("noADeliveryAtSource", not any(select(source, "wl_data_source", method, a["dataSource"])
            for method in ("send", "dnd_drop_performed", "dnd_finished")), "A sent data or reported a completed drop")
    sends = select(source, "wl_data_source", "send", b["dataSource"])
    b["sends"] = [r["record"] for r in sends]
    require("BSourceSend", len(sends) == 1 and sends[0]["phase"] == "beforeUp" and sends[0]["values"]["mime"] == "text/plain"
            and not select(source, "wl_data_source", "cancelled", b["dataSource"]), "B must send text/plain only after beforeUp without cancellation")
    current, labels, enters, leaves = {}, {}, {"A": [], "B": []}, {"A": [], "B": []}
    target_errors = []
    for row in target.records:
        device = row.get("objectGeneration")
        if row["interface"] == "wl_data_device":
            if row["method"] == "enter":
                offer = row["refs"].get("offer")
                label = "A" if row["phase"] in ("beforeA", "beforeCancel") else "B" if row["phase"] == "beforeB" else None
                if not offer or not label or device in current or offer in labels:
                    target_errors.append(row["record"] + ": ambiguous drag enter/lifetime")
                elif target.nodes[offer]["parents"].get("device") != device:
                    target_errors.append(row["record"] + ": offer belongs to a different device")
                else:
                    labels[offer] = label
                    enters[label].append(row)
                current[device] = offer
            elif row["method"] in ("drop", "leave"):
                offer = current.get(device)
                row["dragOffer"], row["drag"] = offer, labels.get(offer)
                if row["method"] == "leave":
                    if row["drag"]:
                        leaves[row["drag"]].append(row)
                    current.pop(device, None)
                elif not offer or not row["drag"]:
                    target_errors.append(row["record"] + ": drop without an attributable entered offer")
        elif row["interface"] == "wl_data_offer" and row["method"] == "receive":
            row["dragOffer"], row["drag"] = device, labels.get(device)
    require("targetLifetimes", not target_errors, "invalid target offer lifetime: " + "; ".join(target_errors))
    if not require("twoTargetEnters", len(enters["A"]) == len(enters["B"]) == 1, "expected one A enter and one B enter, each in its marked phase"):
        return result
    for label, drag in drags.items():
        enter = enters[label][0]
        offer = enter["refs"]["offer"]
        node = target.nodes[offer]
        created = rows[node["created"]]
        drag["targetEnter"], drag["targetOffer"] = enter["record"], offer
        require(label + "OfferFamily", lineage(target, offer) and lineage(target, enter["refs"].get("surface"))
                and created["phase"] in (("beforeA", "beforeCancel") if label == "A" else ("beforeB",)),
                f"{label}: target offer must have its own unambiguous creation in its drag phase")
    require("targetReuse", a["targetOffer"] != b["targetOffer"]
            and enters["A"][0].get("objectGeneration") == enters["B"][0].get("objectGeneration"),
            "target offers must be distinct lifetimes on the same target data device")
    destroyed_a = target.nodes[a["targetOffer"]]["destroyed"]
    require("ATargetRetired", len(leaves["A"]) == 1 and leaves["A"][0]["offset"] < boundaries["beforeB"]["target"]
            and destroyed_a is not None and rows[destroyed_a]["offset"] < boundaries["beforeB"]["target"],
            "A target offer must leave and be destroyed before B, including when its numeric ID is reused")
    drops = select(target, "wl_data_device", "drop")
    receives = select(target, "wl_data_offer", "receive")
    facts["targetDrops"] = [r["record"] for r in drops]
    facts["targetReceives"] = [{"record": r["record"], "offer": r.get("dragOffer"), "drag": r.get("drag"),
                                "mime": r["values"]["mime"]} for r in receives]
    require("noATargetDelivery", all(r.get("drag") == "B" for r in drops + receives),
            "a target drop/receive (any MIME) is A's or is not attributable to B")
    require("BDropReceive", len(drops) == len(receives) == 1
            and drops[0].get("dragOffer") == receives[0].get("dragOffer") == b["targetOffer"]
            and drops[0]["phase"] == receives[0]["phase"] == "beforeUp"
            and drops[0]["offset"] < receives[0]["offset"] and receives[0]["values"]["mime"] == "text/plain",
            "B needs exactly one target drop followed by same-generation receive(text/plain), both after beforeUp")
    advertised = select(target, "wl_data_offer", "offer", b["targetOffer"])
    accepted = select(target, "wl_data_offer", "accept", b["targetOffer"])
    require("BNegotiatedPlain", any(r["values"]["mime"] == "text/plain" and r["offset"] < enters["B"][0]["offset"] for r in advertised)
            and any(r["values"]["mime"] == "text/plain" and r["values"]["serial"] == enters["B"][0]["values"]["serial"]
                    and enters["B"][0]["offset"] < r["offset"] < boundaries["beforeUp"]["target"] for r in accepted),
            "B's exact offer generation must advertise and accept text/plain before release")
    facts["orderingBasis"] = "Native line/byte order within each client; controller byte marks between clients. No cross-process object-ID or timestamp comparisons."
    result["passed"] = not errors and all(checks.values())
    return result
