#!/usr/bin/python3
"""Bounded offline audit of one native F132 capture; never contact a peer or bus.

Only main() writes, and only to audit.json. Byte offsets delimit each client's
own pre-release prefix. Timestamps and object IDs never join different clients.
Application EOF/bytes, native Portal signals and source termination are separate
receipts; a source reporting Ignore does not erase an actual target delivery.
"""

import base64
import binascii
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


SERVICE = 'org.gxde.Portal'
OBJECT = '/org/gxde/Portal'
BUS = 'org.freedesktop.DBus'
BUS_OBJECT = '/org/freedesktop/DBus'
MIME = 'text/plain'
ROLES = ('source', 'target', 'pointer', 'consumer')
CROSS_STAGES = ('beforePress', 'sourceHeld', 'atDestination', 'granted', 'gridSelected')
CROSS_BOUNDARY = 'org.gxde.F132.CrossOutput'


def cancellation_case(scenario):
    return scenario.get('mode') == 'cancel-mixed'


def cross_stages(scenario):
    return CROSS_STAGES + (('beforeCancel', 'cancelled', 'beforeRelease') if cancellation_case(scenario) else ()) + ('released',)


PEERS = {'source': ('F132 cross source', 'org.gxde.F132.CrossSource', 'WL-1', 'wayland'),
         'target': ('F132 cross receiver', 'org.gxde.F132.CrossReceiver', 'WL-2', 'libwayland')}
MAX_JSON = 2 * 1024 * 1024
MAX_LOG = 32 * 1024 * 1024
MAX_LINE = 128 * 1024
MAX_LINES = 200000
MAX_EVENTS = 8192
UNIQUE = re.compile(r':[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+\Z')
BUS_HEADER = re.compile(
    r'^(method call|method return|error|signal)\s+time=(\S+)\s+sender=(\S+)'
    r'\s+->\s+destination=(\(null destination\)|\S+)(?:\s+(.*))?$')
BUS_FIELD = re.compile(r'(?:^|[ ;])(serial|reply_serial|path|interface|member|error_name)=([^;\s]+)')
WIRE = re.compile(
    r'^\s*\[\s*(?P<time>\d+(?:\.\d+)?)\]\s*(?:\{[^}\r\n]*\}\s*)*'
    r'(?P<discarded>discarded\s+)?(?P<arrow>->|<-)?\s*(?P<interface>[A-Za-z_]\w*)[#@](?P<id>\d+)\.'
    r'(?P<method>[A-Za-z_]\w*)\((?P<args>.*)\)\s*$')
WIRE_HINT = re.compile(r'(?:\bwl_|\bxdg_|\bzwlr_|\bzxdg_)[A-Za-z_0-9]*[#@]\d+\.')
WIRE_OBJECT = re.compile(r'([A-Za-z_]\w*)[#@](\d+)\Z')
WIRE_NEW = re.compile(r'new id ([A-Za-z_]\w*|\[unknown\])[#@](\d+)\Z')
NULLS = ('nil', 'null', '(nil)')

# Direction and arity come from the native protocols, not application counters.
SIGNATURES = {
    'wl_data_device_manager': {'create_data_source': ('request', 1), 'get_data_device': ('request', 2)},
    'wl_data_device': {'start_drag': ('request', 4), 'set_selection': ('request', 2),
                       'release': ('request', 0), 'data_offer': ('event', 1),
                       'enter': ('event', 5), 'leave': ('event', 0), 'drop': ('event', 0),
                       'motion': ('event', 3), 'selection': ('event', 1)},
    'wl_data_source': {'offer': ('request', 1), 'destroy': ('request', 0), 'set_actions': ('request', 1),
                       'target': ('event', 1), 'send': ('event', 2), 'cancelled': ('event', 0),
                       'dnd_drop_performed': ('event', 0), 'dnd_finished': ('event', 0), 'action': ('event', 1)},
    'wl_data_offer': {'accept': ('request', 2), 'receive': ('request', 2), 'finish': ('request', 0),
                      'destroy': ('request', 0), 'set_actions': ('request', 2), 'offer': ('event', 1),
                      'source_actions': ('event', 1), 'action': ('event', 1)},
    'wl_pointer': {'enter': ('event', 4), 'leave': ('event', 2), 'motion': ('event', 3),
                   'button': ('event', 4), 'axis': ('event', 3), 'frame': ('event', 0),
                   'axis_source': ('event', 1), 'axis_stop': ('event', 2), 'axis_discrete': ('event', 2),
                   'axis_value120': ('event', 2), 'axis_relative_direction': ('event', 2),
                   'set_cursor': ('request', 4), 'release': ('request', 0)},
    'zwlr_virtual_pointer_manager_v1': {'create_virtual_pointer': ('request', 2),
                                       'create_virtual_pointer_with_output': ('request', 3),
                                       'destroy': ('request', 0)},
    'zwlr_virtual_pointer_v1': {'motion': ('request', 3), 'motion_absolute': ('request', 5),
                               'button': ('request', 3), 'axis': ('request', 4), 'frame': ('request', 0),
                               'axis_source': ('request', 1), 'axis_stop': ('request', 2),
                               'axis_discrete': ('request', 5), 'destroy': ('request', 0)},
    'wl_compositor': {'create_surface': ('request', 1), 'create_region': ('request', 1)},
    'wl_surface': {'destroy': ('request', 0), 'attach': ('request', 3), 'damage': ('request', 4),
                   'frame': ('request', 1), 'set_opaque_region': ('request', 1), 'set_input_region': ('request', 1),
                   'commit': ('request', 0), 'set_buffer_transform': ('request', 1), 'set_buffer_scale': ('request', 1),
                   'damage_buffer': ('request', 4), 'offset': ('request', 2), 'enter': ('event', 1),
                   'leave': ('event', 1), 'preferred_buffer_scale': ('event', 1), 'preferred_buffer_transform': ('event', 1)},
    'wl_output': {'geometry': ('event', 8), 'mode': ('event', 4), 'done': ('event', 0),
                  'scale': ('event', 1), 'name': ('event', 1), 'description': ('event', 1), 'release': ('request', 0)},
    'xdg_wm_base': {'destroy': ('request', 0), 'create_positioner': ('request', 1),
                    'get_xdg_surface': ('request', 2), 'pong': ('request', 1), 'ping': ('event', 1)},
    'xdg_surface': {'destroy': ('request', 0), 'get_toplevel': ('request', 1), 'get_popup': ('request', 3),
                    'set_window_geometry': ('request', 4), 'ack_configure': ('request', 1), 'configure': ('event', 1)},
    'xdg_toplevel': {'destroy': ('request', 0), 'set_parent': ('request', 1), 'set_title': ('request', 1),
                     'set_app_id': ('request', 1), 'show_window_menu': ('request', 4), 'move': ('request', 2),
                     'resize': ('request', 3), 'set_max_size': ('request', 2), 'set_min_size': ('request', 2),
                     'set_maximized': ('request', 0), 'unset_maximized': ('request', 0), 'set_fullscreen': ('request', 1),
                     'unset_fullscreen': ('request', 0), 'set_minimized': ('request', 0), 'configure': ('event', 3),
                     'close': ('event', 0), 'configure_bounds': ('event', 2), 'wm_capabilities': ('event', 1)},
    'zxdg_output_manager_v1': {'destroy': ('request', 0), 'get_xdg_output': ('request', 2)},
    'zxdg_output_v1': {'destroy': ('request', 0), 'logical_position': ('event', 2), 'logical_size': ('event', 2),
                       'done': ('event', 0), 'name': ('event', 1), 'description': ('event', 1)},
}
FOCUS_REQUESTS = {
    ('zwlr_foreign_toplevel_handle_v1', 'activate'), ('xdg_activation_v1', 'activate'),
    ('org_kde_plasma_window', 'set_state'),
}
WINDOW_REQUESTS = {'move', 'resize', 'set_fullscreen', 'unset_fullscreen', 'set_maximized',
                   'unset_maximized', 'set_minimized', 'set_parent'}


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def mapping(value):
    return value if isinstance(value, dict) else {}


def unique(value):
    return isinstance(value, str) and UNIQUE.fullmatch(value) is not None


class EvidenceError(ValueError):
    pass


class Report:
    def __init__(self):
        self.result = {'passed': False, 'errors': [], 'facts': {}, 'captures': {},
                       'limits': [
                           'Recorded process/socket attestations are evidence, not fresh authentication or a signature.',
                           'No offline parser can distinguish a completely forged capture from authentic identical bytes.',
                           'Wayland IDs are connection-local; source and target IDs are not equated.',
                           'Pre-release byte barriers establish local prefixes, not a shared client clock.',
                           'receive alone is not delivery; target bytes/EOF, native signals and source termination are checked separately.',
                       ]}
        self.failures = 0

    def require(self, condition, reason, evidence=None):
        ok = bool(condition)
        if not ok:
            self.failures += 1
            if len(self.result['errors']) < 256:
                row = {'reason': reason}
                if evidence is not None:
                    row['evidence'] = evidence
                self.result['errors'].append(row)
        return ok

    def fact(self, name, condition, reason, evidence=None):
        self.result['facts'][name] = self.require(condition, reason, evidence)
        return self.result['facts'][name]


class Evidence:
    def __init__(self, root, report):
        self.root, self.report, self.identities = Path(root), report, {}

    @contextmanager
    def opened(self, name, limit):
        fd = os.open(self.root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
                raise EvidenceError(f'{name}: not a bounded regular file (limit {limit})')
            identity = (before.st_dev, before.st_ino)
            previous = self.identities.get(identity)
            if previous is not None:
                raise EvidenceError(f'{name}: aliases the input file {previous}')
            self.identities[identity] = name
            capture = self.report.result['captures'][name] = {
                'sizeBytes': before.st_size, 'device': before.st_dev, 'inode': before.st_ino,
                'inspectedBytes': 0, 'complete': False,
            }
            yield stream, capture
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise EvidenceError(f'{name}: changed during the offline read')
            if capture['inspectedBytes'] != before.st_size:
                raise EvidenceError(f'{name}: truncated or incompletely inspected')
            capture['complete'] = True

    def json(self, name):
        try:
            with self.opened(name, MAX_JSON) as (stream, capture):
                raw = stream.read(MAX_JSON + 1)
                capture.update(inspectedBytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                value = json.loads(raw.decode('utf-8'), object_pairs_hook=json_object,
                                   parse_constant=bad_constant)
                if not isinstance(value, dict):
                    raise EvidenceError(f'{name}: JSON root is not an object')
                return value
        except (OSError, ValueError, UnicodeError, RecursionError) as error:
            self.report.require(False, f'Cannot inspect {name}: {error}')
            return {}

    def lines(self, name):
        with self.opened(name, MAX_LOG) as (stream, capture):
            digest = hashlib.sha256()
            offset, count = 0, 0
            while True:
                raw = stream.readline(MAX_LINE + 1)
                if not raw:
                    break
                count += 1
                if len(raw) > MAX_LINE or count > MAX_LINES or offset + len(raw) > MAX_LOG:
                    raise EvidenceError(f'{name}: line or capture bound exceeded')
                digest.update(raw)
                capture.update(inspectedBytes=offset + len(raw), lines=count,
                               completeFinalLine=raw.endswith(b'\n'))
                if not raw.endswith(b'\n'):
                    raise EvidenceError(f'{name}: incomplete final line at byte {offset}')
                yield count, offset, raw
                offset += len(raw)
            capture['sha256'] = digest.hexdigest()
            if not count:
                raise EvidenceError(f'{name}: empty observer capture')


def json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError('duplicate JSON key: ' + key)
        result[key] = value
    return result


def bad_constant(value):
    raise EvidenceError('non-finite JSON number: ' + value)


def arguments(text):
    """The debug format is not CSV: quoted strings and arrays may contain commas."""
    if not text.strip():
        return []
    result, start, quoted, escaped, depth = [], 0, False, False, 0
    for index, char in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth -= 1
            if depth < 0:
                raise EvidenceError('unbalanced Wayland arguments')
        elif char == ',' and depth == 0:
            result.append(text[start:index].strip())
            start = index + 1
    if quoted or depth:
        raise EvidenceError('unterminated Wayland arguments')
    result.append(text[start:].strip())
    if any(not item for item in result):
        raise EvidenceError('empty Wayland argument')
    return result


def uint(text):
    if not re.fullmatch(r'\d{1,10}', text) or int(text) > 0xffffffff:
        raise EvidenceError('invalid wire uint32: ' + repr(text))
    return int(text)


def wire_string(text, nullable=False):
    if nullable and text in NULLS:
        return None
    value = json.loads(text)
    if not isinstance(value, str):
        raise EvidenceError('expected quoted Wayland string')
    return value


def reference(text, interface, nullable=False):
    if nullable and text in NULLS:
        return None
    match = WIRE_OBJECT.fullmatch(text)
    if not match or match[1] != interface or not 0 < int(match[2]) <= 0xffffffff:
        raise EvidenceError(f'expected {interface} reference, got {text!r}')
    return int(match[2])


def new_id(text, interface, binding=False):
    match = WIRE_NEW.fullmatch(text)
    if not match or match[1] not in ((interface, '[unknown]') if binding else (interface,)):
        raise EvidenceError('unattributed constructor for ' + interface)
    return uint(match[2])


def fd_number(text):
    match = re.fullmatch(r'fd (\d+)', text)
    if not match:
        raise EvidenceError('missing logged file descriptor')
    return uint(match[1])


def anchor(event):
    return {key: event[key] for key in ('role', 'line', 'byteOffset', 'byteEnd', 'raw',
                                       'section', 'interface', 'method', 'object', 'parseError') if key in event}


class WireTrace:
    def __init__(self, role, mark, press_mark, report, selection_mark=None):
        self.role, self.mark, self.press_mark, self.report = role, mark, press_mark, report
        self.selection_mark = mark if selection_mark is None else selection_mark
        self.selection_seen = self.selection_mark == 0
        self.line_ends = {0}
        self.objects, self.roots, self.active = {}, {}, {}
        self.events, self.forbidden = [], []
        self.held = None
        self.press_surfaces = None
        self.mark_seen = mark == 0
        self.press_seen = press_mark == 0
        self.messages, self.nonwire = 0, 0
        self.diagnostics = []
        self.undispatched = []
        self.problems = 0

    def error(self, reason, event):
        self.problems += 1
        event['parseError'] = reason
        self.report.require(False, self.role + ': ' + reason, anchor(event))

    def create(self, interface, object_id, event, **metadata):
        if object_id == 0:
            raise EvidenceError('zero new Wayland object ID')
        old = self.objects.get((interface, object_id))
        if old and not old['dead']:
            raise EvidenceError('typed object ID reused without an observed lifetime end')
        obj = {'identity': {'role': self.role, 'interface': interface, 'id': object_id,
                            'generation': old['identity']['generation'] + 1 if old else 1},
               'origin': anchor(event), 'dead': False, **metadata}
        self.objects[(interface, object_id)] = obj
        return obj

    def get(self, interface, object_id):
        obj = self.objects.get((interface, object_id))
        if obj is None or obj['dead']:
            raise EvidenceError(f'{interface}#{object_id}: absent constructor or ended lifetime')
        return obj

    def ref(self, text, interface, nullable=False):
        object_id = reference(text, interface, nullable)
        return None if object_id is None else self.get(interface, object_id)

    def snapshot_press(self):
        if self.press_surfaces is not None:
            return
        self.press_surfaces = []
        for obj in self.objects.values():
            if obj['identity']['interface'] != 'wl_surface' or obj['dead']:
                continue
            toplevels = [{'object': other['identity'], 'xdgSurface': other['xdgSurface'],
                          'title': other.get('title'), 'appId': other.get('appId'), 'origin': other['origin']}
                         for other in self.objects.values() if other['identity']['interface'] == 'xdg_toplevel'
                         and not other['dead'] and other.get('surface') is obj]
            outputs = [{'object': output['identity'], 'name': output.get('name'),
                        'nameEvidence': output.get('nameEvidence'), 'enter': entered}
                       for output, entered in obj['outputs'].values()]
            self.press_surfaces.append({'surface': obj['identity'], 'outputs': outputs, 'toplevels': toplevels})

    def snapshot(self):
        if self.held is not None:
            return
        self.held = []
        for hover in self.active.values():
            offer = hover['offer']
            if not hover['dropped']:
                self.held.append({'enter': hover['enter'],
                                  'offer': offer['identity'] if offer else None,
                                  'alive': bool(offer and not offer['dead']),
                                  'advertised': dict(offer.get('mimes', {})) if offer else {},
                                  'accept': offer.get('accept') if offer else None})

    def consume(self, line, offset, raw):
        end = offset + len(raw)
        self.line_ends.add(end)
        if offset == self.selection_mark or end == self.selection_mark:
            self.selection_seen = True
        if offset == self.mark or end == self.mark:
            self.mark_seen = True
        if offset == self.press_mark or end == self.press_mark:
            self.press_seen = True
        if integer(self.press_mark) and offset >= self.press_mark:
            self.snapshot_press()
        if integer(self.selection_mark) and offset >= self.selection_mark:
            self.snapshot()
        text = raw.decode('utf-8', 'strict').rstrip('\r\n')
        section = ('setup' if integer(self.press_mark) and end <= self.press_mark else
                   'held' if integer(self.mark) and end <= self.mark else 'release')
        event = {'role': self.role, 'line': line, 'byteOffset': offset, 'byteEnd': end, 'raw': text,
                 'section': section}
        match = WIRE.fullmatch(text)
        if not match:
            if WIRE_HINT.search(text):
                self.error('malformed, unlabeled or interleaved Wayland debug message', event)
            else:
                self.nonwire += 1
                if len(self.diagnostics) < 16:
                    self.diagnostics.append(anchor(event))
            return
        self.messages += 1
        interface, method = match['interface'], match['method']
        direction = 'request' if match['arrow'] == '->' else 'event'
        event.update(interface=interface, method=method, direction=direction)
        if match['discarded']:
            # libwayland logs events it did not dispatch. Never count one as
            # a listener callback, a drop receipt, or a source cancellation.
            try:
                args = arguments(match['args'])
                identity = self.objects.get((interface, uint(match['id'])))
                if direction != 'event' or len(self.undispatched) >= MAX_EVENTS:
                    raise EvidenceError('invalid undispatched event')
                if (interface, method) in (('wl_shm', 'format'), ('wl_seat', 'capabilities')) and len(args) == 1:
                    uint(args[0])  # Optional advertisements for which these clients install no listener.
                elif (interface, method) == ('wl_buffer', 'release') and not args and identity and identity.get('destroyLine'):
                    event.update(object=identity['identity'], afterDestroyLine=identity['destroyLine'])
                elif (interface, method) == ('wl_data_source', 'cancelled') and not args and identity and identity['dead'] and identity.get('finishedLine') and section == 'release':
                    event.update(object=identity['identity'], afterFinishedLine=identity['finishedLine'])
                else:
                    raise EvidenceError('unattributed or potentially material undispatched event')
                self.undispatched.append(event)
            except (ValueError, TypeError) as error:
                self.error(str(error), event)
            return
        if interface == 'wl_display' and method == 'error':
            self.error('compositor reported a Wayland protocol error', event)
            return
        if direction == 'request' and ((interface, method) in FOCUS_REQUESTS or
                                      (interface == 'xdg_toplevel' and method in WINDOW_REQUESTS)):
            self.forbidden.append(event)
        roots = (('zwlr_virtual_pointer_manager_v1',) if self.role == 'pointer' else
                 ('wl_data_device_manager', 'wl_compositor', 'wl_output', 'xdg_wm_base', 'zxdg_output_manager_v1'))
        binding = interface == 'wl_registry' and method == 'bind'
        pointer_birth = self.role == 'source' and interface == 'wl_seat' and method == 'get_pointer'
        buffer_op = (interface, method) in (('wl_shm_pool','create_buffer'), ('wl_buffer','destroy'))
        tracked = interface in (('zwlr_virtual_pointer_manager_v1', 'zwlr_virtual_pointer_v1')
                               if self.role == 'pointer' else
                               ('wl_data_device_manager', 'wl_data_device', 'wl_data_source', 'wl_data_offer',
                                'wl_compositor', 'wl_surface', 'wl_output', 'xdg_wm_base', 'xdg_surface',
                                'xdg_toplevel', 'zxdg_output_manager_v1', 'zxdg_output_v1') +
                               (('wl_pointer',) if self.role == 'source' else ()))
        if not (binding or pointer_birth or buffer_op or tracked):
            return
        try:
            args = arguments(match['args'])
            if buffer_op:
                # A release notification can arrive after destruction of this render buffer.
                # Track its generation independently of data-source/offer lifetimes.
                if direction != 'request' or len(args) != (6 if method == 'create_buffer' else 0):
                    raise EvidenceError('invalid shared-memory buffer lifetime message')
                if method == 'create_buffer':
                    obj = self.create('wl_buffer', new_id(args[0], 'wl_buffer'), event)
                    event['created'] = obj['identity']
                else:
                    obj = self.get('wl_buffer', uint(match['id']))
                    obj.update(dead=True, destroyLine=line)
                    event['object'] = obj['identity']
            elif binding:
                if len(args) != 4:
                    raise EvidenceError('invalid registry binding')
                family = wire_string(args[1])
                if family not in roots:
                    return
                if direction != 'request' or (family != 'wl_output' and family in self.roots):
                    raise EvidenceError('multiple indistinguishable protocol-family bindings')
                obj = self.create(family, new_id(args[3], family, binding=True), event, version=uint(args[2]))
                if family == 'wl_output':
                    self.roots.setdefault(family, []).append(obj['identity'])
                else:
                    self.roots[family] = obj['identity']
                event.update(object=obj['identity'], version=obj['version'])
            elif pointer_birth:
                if direction != 'request' or len(args) != 1 or 'wl_pointer' in self.roots:
                    raise EvidenceError('ambiguous source pointer constructor')
                obj = self.create('wl_pointer', new_id(args[0], 'wl_pointer'), event,
                                  seat=uint(match['id']), focus=None)
                self.roots['wl_pointer'] = obj['identity']
                event.update(object=obj['identity'], seatId=obj['seat'])
            else:
                obj = self.get(interface, uint(match['id']))
                event['object'] = obj['identity']
                signature = SIGNATURES[interface].get(method)
                if signature != (direction, len(args)):
                    raise EvidenceError('unexpected direction, method or arity for ' + interface + '.' + method)
                self.details(obj, args, event)
                if direction == 'request' and method in ('destroy', 'release'):
                    obj['dead'] = True
            if len(self.events) >= MAX_EVENTS:
                raise EvidenceError('tracked Wayland event bound exceeded')
            self.events.append(event)
        except (ValueError, TypeError) as error:
            self.error(str(error), event)

    def details(self, obj, args, event):
        interface, method = event['interface'], event['method']
        identity = obj['identity']
        if interface == 'wl_compositor' and method == 'create_surface':
            child = self.create('wl_surface', new_id(args[0], 'wl_surface'), event, outputs={})
            event['created'] = child['identity']
        elif interface == 'xdg_wm_base' and method == 'get_xdg_surface':
            child = self.create('xdg_surface', new_id(args[0], 'xdg_surface'), event,
                                surface=self.ref(args[1], 'wl_surface'))
            event.update(created=child['identity'], surface=child['surface']['identity'])
        elif interface == 'xdg_surface' and method == 'get_toplevel':
            child = self.create('xdg_toplevel', new_id(args[0], 'xdg_toplevel'), event,
                                surface=obj['surface'], xdgSurface=identity)
            event.update(created=child['identity'], surface=child['surface']['identity'])
        elif interface == 'xdg_toplevel' and method in ('set_title', 'set_app_id'):
            key = 'title' if method == 'set_title' else 'appId'
            obj[key] = event[key] = wire_string(args[0])
        elif interface == 'zxdg_output_manager_v1' and method == 'get_xdg_output':
            child = self.create('zxdg_output_v1', new_id(args[0], 'zxdg_output_v1'), event,
                                output=self.ref(args[1], 'wl_output'))
            event.update(created=child['identity'], output=child['output']['identity'])
        elif interface in ('wl_output', 'zxdg_output_v1') and method == 'name':
            output = obj if interface == 'wl_output' else obj['output']
            name = wire_string(args[0])
            if output.get('name') is not None and output['name'] != name:
                raise EvidenceError('ambiguous or changed native output name')
            event.update(output=output['identity'], name=name)
            output.update(name=name, nameEvidence=anchor(event))
        elif interface == 'wl_surface' and method in ('enter', 'leave'):
            output = self.ref(args[0], 'wl_output')
            key = (output['identity']['id'], output['identity']['generation'])
            event['output'] = output['identity']
            if method == 'enter':
                obj['outputs'][key] = (output, anchor(event))
            else:
                obj['outputs'].pop(key, None)
        elif interface == 'wl_data_device_manager':
            if method == 'get_data_device':
                child = self.create('wl_data_device', new_id(args[0], 'wl_data_device'), event,
                                    seat=reference(args[1], 'wl_seat'))
                event.update(created=child['identity'], seatId=child['seat'])
            else:
                child = self.create('wl_data_source', new_id(args[0], 'wl_data_source'), event, mimes={})
                event['created'] = child['identity']
        elif interface == 'zwlr_virtual_pointer_manager_v1' and method.startswith('create_virtual_pointer'):
            if 'zwlr_virtual_pointer_v1' in self.roots:
                raise EvidenceError('more than one injecting pointer')
            child = self.create('zwlr_virtual_pointer_v1', new_id(args[-1], 'zwlr_virtual_pointer_v1'), event)
            self.roots['zwlr_virtual_pointer_v1'] = child['identity']
            event['created'] = child['identity']
        elif interface == 'wl_data_device':
            key = (identity['id'], identity['generation'])
            if method == 'data_offer':
                child = self.create('wl_data_offer', new_id(args[0], 'wl_data_offer'), event,
                                    device=identity, mimes={}, announcement=event, accept=None)
                event['offer'] = child['identity']
            elif method == 'start_drag':
                source = self.ref(args[0], 'wl_data_source', nullable=True)
                event.update(dataSource=source['identity'] if source else None,
                             origin=reference(args[1], 'wl_surface'),
                             icon=reference(args[2], 'wl_surface', nullable=True),
                             serial=uint(args[3]), seatId=obj['seat'])
            elif method == 'enter':
                offer = self.ref(args[4], 'wl_data_offer', nullable=True)
                previous = self.active.get(key)
                if previous and not previous['dropped']:
                    raise EvidenceError('enter replaces an active offer without leave/drop')
                if offer and offer['device'] != identity:
                    raise EvidenceError('entered offer was announced on a different data device')
                event.update(serial=uint(args[0]), surface=reference(args[1], 'wl_surface'),
                             offer=offer['identity'] if offer else None)
                self.active[key] = {'enter': event, 'offer': offer, 'dropped': False}
            elif method in ('drop', 'leave'):
                hover = self.active.get(key)
                event.update(offer=hover['offer']['identity'] if hover and hover['offer'] else None,
                             enterLine=hover['enter']['line'] if hover else None)
                if method == 'drop':
                    if not hover or hover['dropped']:
                        raise EvidenceError('drop has no unique live entered offer')
                    hover['dropped'] = True
                else:
                    self.active.pop(key, None)
        elif interface in ('wl_data_source', 'wl_data_offer'):
            if interface == 'wl_data_source' and method == 'dnd_finished':
                obj['finishedLine'] = event['line']
            if method in ('offer', 'send', 'receive', 'target'):
                event['mime'] = wire_string(args[0], nullable=method == 'target')
                if method == 'offer':
                    obj['mimes'][event['mime']] = anchor(event)
                if method in ('send', 'receive'):
                    event['fd'] = fd_number(args[1])
            elif method == 'accept':
                event.update(serial=uint(args[0]), mime=wire_string(args[1], nullable=True))
                obj['accept'] = event
            elif method in ('set_actions', 'source_actions', 'action'):
                event['actions'] = [uint(value) for value in args]
        elif interface == 'wl_pointer':
            if method == 'enter':
                obj['focus'] = reference(args[1], 'wl_surface')
                event.update(serial=uint(args[0]), surface=obj['focus'])
            elif method == 'leave':
                obj['focus'] = None
            elif method == 'button':
                event.update(serial=uint(args[0]), time=uint(args[1]), button=uint(args[2]),
                             state=uint(args[3]), focus=obj['focus'], seatId=obj['seat'])
        elif interface == 'zwlr_virtual_pointer_v1':
            if method == 'button':
                event.update(time=uint(args[0]), button=uint(args[1]), state=uint(args[2]))
            elif method == 'motion_absolute':
                values = [uint(value) for value in args]
                event.update(time=values[0], x=values[1], y=values[2],
                             xExtent=values[3], yExtent=values[4])
                if not values[3] or not values[4] or values[1] > values[3] or values[2] > values[4]:
                    raise EvidenceError('invalid absolute pointer extent')

    def selected(self, interface, method):
        return [row for row in self.events if row['interface'] == interface and row['method'] == method]

    def read(self, evidence):
        try:
            for line, offset, raw in evidence.lines(self.role + '.wire'):
                self.consume(line, offset, raw)
        except (OSError, ValueError, UnicodeError) as error:
            self.error(str(error), {'role': self.role})
        self.snapshot()
        self.snapshot_press()
        self.report.require(integer(self.press_mark, 1) and integer(self.mark, 1) and
                            self.press_mark < self.mark and self.press_seen and self.mark_seen,
                            self.role + ': press/release marks are not ordered complete-line byte boundaries')
        self.report.require(integer(self.selection_mark, 1) and self.selection_seen and
                            integer(self.press_mark) and integer(self.mark) and self.press_mark < self.selection_mark <= self.mark,
                            self.role + ': selection is not an ordered complete-line prefix before release')
        required = (('zwlr_virtual_pointer_manager_v1', 'zwlr_virtual_pointer_v1') if self.role == 'pointer' else
                    ('wl_data_device_manager', 'wl_compositor', 'wl_output', 'xdg_wm_base') +
                    (('wl_pointer',) if self.role == 'source' else ()))
        self.report.require(all(name in self.roots for name in required),
                            self.role + ': missing original protocol constructors; trace may be partial')
        self.report.result[self.role + 'Wire'] = {
            'pressMark': self.press_mark, 'releaseMark': self.mark, 'messages': self.messages, 'roots': self.roots,
            'selectionMark': self.selection_mark,
            'events': self.events, 'heldOffers': self.held, 'pressSurfaces': self.press_surfaces,
            'explicitWindowRequests': self.forbidden,
            'undispatchedEvents': self.undispatched,
            'diagnosticCount': self.nonwire, 'diagnostics': self.diagnostics,
        }


def only(rows):
    return rows[0] if len(rows) == 1 else {}


def wire_facts(traces, scenario, report):
    source, target, pointer = (traces[name] for name in ('source', 'target', 'pointer'))
    sq, tq, pq = source.selected, target.selected, pointer.selected
    cancelling = cancellation_case(scenario)
    starts = sq('wl_data_device', 'start_drag')
    start = only(starts)
    buttons = sq('wl_pointer', 'button')
    presses = [row for row in buttons if row.get('state') == 1]
    press = only(presses)
    source_id = start.get('dataSource')
    report.fact('oneOriginalStart', len(starts) == 1 and bool(source_id) and start.get('section') == 'held',
                'Source did not issue exactly one pre-release start_drag with an observed data source')
    report.fact('startMatchesPressedSeatSerial', bool(press and start) and len(presses) == 1 and
                press.get('button') == 272 and press.get('serial', 0) > 0 and
                press.get('serial') == start.get('serial') and press.get('seatId') == start.get('seatId') and
                press.get('focus') == start.get('origin') and press['line'] < start['line'] and
                press.get('section') == 'held',
                'start_drag is not bound to the original native source press, seat and origin')
    held_source = mapping(mapping(mapping(scenario.get('stages')).get('gridSelected')).get('source'))
    report.fact('sourceSerialStateMatchesWire', bool(press and start) and
                held_source.get('pressSerial') == press.get('serial') and
                held_source.get('startSerial') == start.get('serial'),
                'Source application press/start serials disagree with its original native wire events')
    releases = [row for row in buttons if row.get('state') == 0]
    report.require(len(buttons) == len(presses) + len(releases) and len(releases) <= 1 and
                   all(row.get('button') == 272 and row.get('section') == 'release' for row in releases),
                   'Source observed an additional button or an early release')
    offers = [row for row in sq('wl_data_source', 'offer') if row.get('object') == source_id]
    sends = sq('wl_data_source', 'send')
    report.fact('originalMimeAdvertised', bool(start) and any(row.get('mime') == MIME for row in offers) and
                all(row['line'] < start['line'] for row in offers),
                'Original text/plain MIME was absent or advertised/replaced after start_drag')
    if cancelling:
        report.fact('noOriginalSourceSend', not sends, 'Cancelled original source nevertheless sent payload bytes')
    else:
        report.fact('originalSourceSend', len(sends) == 1 and sends[0].get('object') == source_id and
                    sends[0].get('mime') == MIME and sends[0].get('section') == 'release',
                    'Original source did not supply exactly one post-barrier text/plain send')
    terminal = {method: sq('wl_data_source', method)
                for method in ('cancelled', 'dnd_finished', 'dnd_drop_performed', 'action')}
    if cancelling:
        earliest = mapping(mapping(mapping(scenario.get('stages')).get('beforeCancel')).get('wireMarks')).get('source', 0)
        cancelled = only(terminal['cancelled'])
        report.require(len(terminal['cancelled']) == 1 and cancelled.get('object') == source_id and
                       cancelled.get('byteOffset', -1) >= earliest and not terminal['dnd_finished'],
                       'No original source cancellation after the supported candidate was observed')
        report.require(all(row.get('object') == source_id and row.get('section') == 'release' and
                           row['line'] < cancelled.get('line', 0) for row in terminal['dnd_drop_performed']),
                       'Physical release notice is not the subsequently cancelled original drag')
    else:
        report.require(all(row.get('section') == 'release' and row.get('object') == source_id
                           for method in ('cancelled', 'dnd_finished', 'dnd_drop_performed') for row in terminal[method]),
                       'Source drag terminated or performed a drop before the original release barrier')
    report.require(all(len(terminal[method]) <= 1 for method in ('cancelled', 'dnd_finished', 'dnd_drop_performed')),
                   'Source has repeated terminal protocol events')
    report.require(not any(row['section'] != 'setup' for row in source.forbidden),
                   'Source explicitly changed focus/window placement after the pre-press barrier')
    report.require(not sq('wl_data_device', 'set_selection'), 'Source substituted clipboard ownership for drag data')
    report.result['sourceWire'].update(dragDataSource=source_id, matchedPress=press or None,
                                       sourceTerminalEvents=terminal)

    injected = pq('zwlr_virtual_pointer_v1', 'button')
    report.fact('oneNativeButtonPair', len(injected) == 2 and
                [(row.get('button'), row.get('state'), row.get('section')) for row in injected] ==
                [(272, 1, 'held'), (272, 0, 'release')],
                'Injecting pointer did not submit exactly one native left-down/left-up across the byte barrier')
    frames = pq('zwlr_virtual_pointer_v1', 'frame')
    if len(injected) == 2:
        report.require(any(injected[0]['line'] < row['line'] < injected[1]['line'] for row in frames) and
                       any(row['line'] > injected[1]['line'] for row in frames),
                       'Native pointer button requests were not both committed by frames')
    report.require(not pq('zwlr_virtual_pointer_v1', 'motion') and
                   not any(row['interface'] == 'zwlr_virtual_pointer_v1' and row['method'].startswith('axis')
                           for row in pointer.events) and not pointer.forbidden,
                   'Pointer used an unaccounted input/focus operation')

    hover = only(target.held)
    offer_id = hover.get('offer')
    enter, accept = mapping(hover.get('enter')), mapping(hover.get('accept'))
    advertised = mapping(hover.get('advertised'))
    report.fact('targetAcceptedWhileHeld', bool(offer_id) and hover.get('alive') is True and
                MIME in advertised and accept.get('object') == offer_id and accept.get('mime') == MIME and
                accept.get('serial') == enter.get('serial') and enter.get('serial', 0) > 0 and
                enter.get('section') == accept.get('section') == 'held' and
                enter.get('line', 0) < accept.get('line', 0),
                'No unique live target text/plain offer was entered and accepted before release')
    drops, receives = tq('wl_data_device', 'drop'), tq('wl_data_offer', 'receive')
    drop, receive = only(drops), only(receives)
    finishes = tq('wl_data_offer', 'finish')
    if cancelling:
        report.fact('noCancelledTargetTransfer', not drops and not receives and not finishes,
                    'Supported-candidate cancellation produced a receiver drop/receive/finish')
    else:
        report.fact('oneSameOfferDropAfterRelease', bool(offer_id) and len(drops) == 1 and
                    drop.get('offer') == offer_id and drop.get('enterLine') == enter.get('line') and
                    drop.get('section') == 'release',
                    'Target drop is missing, early, repeated or not the held offer')
        report.fact('oneSameOfferReceiveAfterRelease', bool(offer_id) and len(receives) == 1 and
                    receive.get('object') == offer_id and receive.get('mime') == MIME and
                    receive.get('section') == 'release' and bool(drop) and drop['line'] < receive['line'],
                    'Target receive is missing, early, repeated or not the actual dropped text/plain offer')
        report.fact('targetFinishedSameOffer', len(finishes) == 1 and bool(receive) and
                    finishes[0].get('object') == offer_id and finishes[0].get('section') == 'release' and
                    finishes[0]['line'] > receive['line'],
                    'Target did not finish its one received offer after the receive request')
    report.require(not any(row['section'] != 'setup' for row in target.forbidden),
                   'Target explicitly changed focus/window placement after the pre-press barrier')
    selected_state = mapping(mapping(mapping(scenario.get('stages')).get('gridSelected')).get('target'))
    released_state = mapping(mapping(mapping(scenario.get('stages')).get('released')).get('target'))
    report.fact('applicationOfferIdentityMatchesWire', bool(offer_id) and
                selected_state.get('offerId') == offer_id.get('id') and
                selected_state.get('surfaceId') == enter.get('surface') and
                selected_state.get('dataDeviceId') == mapping(enter.get('object')).get('id') and
                released_state.get('receiveOfferId') == (0 if cancelling else offer_id.get('id')),
                'Target offer/surface/device state disagrees with its held offer lifetime')
    enters = tq('wl_data_device', 'enter')
    report.require(selected_state.get('enters') == sum(row['byteEnd'] <= target.selection_mark for row in enters) and
                   released_state.get('enters') == len(enters) and
                   (not cancelling or all(row['byteEnd'] <= target.selection_mark for row in enters)),
                   'Target application enter counts disagree with its original wire events')
    negotiated = [row for row in tq('wl_data_offer', 'action') if row.get('object') == offer_id and
                  (row['byteEnd'] <= target.selection_mark if cancelling else row['line'] < drop.get('line', 0))]
    policies = [row for row in tq('wl_data_offer', 'set_actions') if row.get('object') == offer_id and
                row['byteEnd'] <= target.selection_mark and row['section'] == 'held']
    report.fact('actualTargetCopyNegotiation', bool(negotiated and policies) and
                negotiated[-1].get('actions') == [1] and policies[-1].get('actions') == [1, 1] and
                (selected_state.get('negotiatedAction') == 1 and released_state.get('finishSent') is False if cancelling else
                 released_state.get('negotiatedAction') == 1 and released_state.get('finishSent') is True),
                'Actual target offer was not negotiated as COPY with the expected terminal finish state')
    for role, trace, surface_id in (('source', source, start.get('origin')), ('target', target, enter.get('surface'))):
        surface = only([row for row in trace.press_surfaces if row['surface']['id'] == surface_id])
        output = only(surface.get('outputs', []))
        top = only(surface.get('toplevels', []))
        title, app_id, output_name, _ = PEERS[role]
        report.fact(role + 'NativeSurfaceOutput', bool(surface and output and top) and
                    (top.get('title'), top.get('appId')) == (title, app_id) and output.get('name') == output_name,
                    role + ': original main xdg surface is not independently joined to its named output before press',
                    surface or None)
    report.result['targetWire'].update(matchedOffer=offer_id, heldEnter=enter or None,
                                       heldAccept=accept or None, actualDrop=drop or None,
                                       actualReceive=receive or None)
    # Libwayland marshals a duplicate of the application's pipe descriptor;
    # WAYLAND_DEBUG can therefore print a different FD for the same receive.
    report.result['targetWire']['receiveDescriptors'] = {
        'applicationReadFd': released_state.get('readFd'),
        'applicationWriteFd': released_state.get('receiveFd'),
        'waylandDebugFd': receive.get('fd'),
        'pipeDevice': released_state.get('pipeDevice'),
        'pipeInode': released_state.get('pipeInode'),
    }
    report.fact('parseableCompleteClientTraces', all(trace.messages and not trace.problems and
                                                    trace.mark_seen and trace.press_seen for trace in traces.values()),
                'One or more client traces are partial, ambiguous or malformed')


def rectangle(row):
    row = mapping(row)
    values = [row.get(key) for key in ('x', 'y', 'width', 'height')]
    return values if all(number(value) for value in values) and values[2] > 0 and values[3] > 0 else None


def contains(rect, point):
    return (rect is not None and isinstance(point, list) and len(point) == 2 and
            all(number(value) for value in point) and
            rect[0] <= point[0] < rect[0] + rect[2] and rect[1] <= point[1] < rect[1] + rect[3])


def contained(inner, outer):
    return bool(inner and outer and inner[0] >= outer[0] and inner[1] >= outer[1] and
                inner[0] + inner[2] <= outer[0] + outer[2] and inner[1] + inner[3] <= outer[1] + outer[3])


def layout_rows(value, report, label):
    if not report.require(isinstance(value, list) and len(value) <= 64, label + ': missing/bounded native row array'):
        return []
    rows, seen = [], set()
    for value_row in value:
        row = mapping(value_row)
        ident = row.get('uuid')
        valid = (isinstance(ident, str) and bool(ident) and ident not in seen and
                 isinstance(row.get('title'), str) and isinstance(row.get('appId'), str) and rectangle(row))
        if report.require(valid, label + ': duplicate UUID or malformed native geometry', row):
            seen.add(ident)
            rows.append({key: row[key] for key in ('uuid', 'title', 'appId', 'x', 'y', 'width', 'height')})
    return rows


def process_identity(row, pid, executable, report, label):
    row = mapping(row)
    ok = (row.get('pid') == pid and integer(pid, 2) and row.get('expectedExecutable') == executable and
          isinstance(row.get('exe'), str) and row.get('device') == row.get('expectedDevice') and
          row.get('inode') == row.get('expectedInode') and integer(row.get('device')) and
          integer(row.get('inode'), 1) and integer(row.get('startTimeTicks'), 1))
    report.require(ok, label + ': executable/PID identity is absent or mismatched', row)
    return row


def provenance(scenario, ready, session, report):
    owner, pid = ready.get('owner'), ready.get('compositorPid')
    report.fact('nativeOwnerMatchesScenario', unique(owner) and scenario.get('owner') == owner and
                unique(scenario.get('caller')) and scenario.get('caller') != owner,
                'Scenario/native readiness owner or consumer unique bus identity is invalid or mismatched')
    comp = process_identity(ready.get('compositor'), pid, '/gx/usr/bin/gxde-wlcom', report, 'compositor')
    portal = process_identity(ready.get('portal'), pid, '/gx/usr/bin/gxde-wlcom', report, 'Portal owner')
    peer = mapping(comp.get('peer'))
    report.fact('nativeSocketOwnerProvenance', portal.get('busName') == owner and
                comp.get('socket') == '/run/f132/wayland-0' and peer.get('pid') == pid and
                integer(peer.get('uid')) and integer(peer.get('gid')) and
                peer.get('uid') == portal.get('uid') and comp.get('device') == portal.get('device') and
                comp.get('inode') == portal.get('inode') and
                comp.get('startTimeTicks') == portal.get('startTimeTicks'),
                'Recorded Wayland SO_PEERCRED and Portal PID do not identify the same native compositor')
    parent = process_identity(ready.get('parent'), ready.get('parentPid'), '/lab/usr/bin/labwc', report, 'parent')
    report.require(parent.get('pid') != pid and mapping(parent.get('peer')).get('pid') == parent.get('pid'),
                   'Nested compositor and private labwc parent are not independently attested')
    isolation = mapping(session.get('isolation'))
    environment = mapping(isolation.get('environment'))
    expected_env = {'HOME': '/tmp/f132-home', 'XDG_RUNTIME_DIR': '/run/f132',
                    'WAYLAND_DISPLAY': 'wayland-0', 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/f132/bus'}
    namespaces = mapping(isolation.get('namespaces'))
    report.fact('privateNativeEnvironment', isolation.get('cwd') == '/tmp' and
                all(environment.get(key) == value for key, value in expected_env.items()) and
                not any(key in environment for key in ('DISPLAY', 'WAYLAND_SOCKET')) and
                isolation.get('noNewPrivileges') is True and
                all(isinstance(mapping(isolation.get('capabilities')).get(key), str) and
                    re.fullmatch(r'0{1,16}', isolation['capabilities'][key]) is not None
                    for key in ('CapInh', 'CapPrm', 'CapEff', 'CapAmb')),
                'Supervisor did not record the required private environment and dropped capabilities')
    for kind in ('pid', 'net', 'mnt'):
        ns = mapping(namespaces.get(kind))
        report.require(isinstance(ns.get('inner'), str) and isinstance(ns.get('outer'), str) and
                       re.fullmatch(kind + r':\[\d+\]', ns['inner']) is not None and
                       re.fullmatch(kind + r':\[\d+\]', ns['outer']) is not None and
                       ns['inner'] != ns['outer'] and environment.get('F132_OUTER_' + kind.upper()) == ns['outer'] and
                       all(mapping(identity.get('namespaces')).get(kind) == ns['inner']
                           for identity in (comp, portal, parent)),
                       'Native process provenance lacks the private ' + kind + ' namespace')
    report.require(all(identity.get('uids') == [isolation.get('uid')] * 4 and
                       identity.get('gids') == [isolation.get('gid')] * 4 for identity in (comp, portal, parent)) and
                   peer.get('uid') == isolation.get('uid') and peer.get('gid') == isolation.get('gid'),
                   'Native socket/process credentials disagree with the isolated fixture user')
    report.require(session.get('supervisionPassed') is True and session.get('participantsStopped') is True,
                   'Audit inputs were not finalized after supervised process shutdown')
    report.require(session.get('scenarioExitCode') == 0 and type(session.get('scenarioExitCode')) is int,
                   'Scenario did not exit normally under the supervisor', session.get('scenarioExitCode'))
    report.require(session.get('errors') == [], 'Supervisor recorded a failure or lacks its error record', session.get('errors'))
    for label in ('nativeBefore', 'nativeAfter'):
        observed = mapping(session.get(label))
        report.require(observed.get('owner') == owner and observed.get('compositorPid') == pid,
                       label + ': service owner/PID changed or was not observed')
        for role, original in (('compositor', comp), ('portal', portal), ('parent', parent)):
            identity = mapping(observed.get(role))
            keys = ('pid', 'device', 'inode', 'startTimeTicks', 'namespaces')
            if role != 'portal':
                keys += ('socketDevice', 'socketInode', 'peer')
            report.require(all(key in identity and identity[key] == original.get(key) for key in keys),
                           label + ': native process/socket identity changed for ' + role)
        report.require(observed.get('outputs') == ready.get('outputs'), label + ': native output readback changed')
    report.result['provenance'] = {'owner': owner, 'compositorPid': pid, 'nativeReady': ready,
                                   'nativeBefore': session.get('nativeBefore'), 'nativeAfter': session.get('nativeAfter'),
                                   'supervisorErrors': session.get('errors')}
    report.result['provenance']['isolation'] = isolation


def geometry(scenario, ready, traces, report):
    mode = scenario.get('mode')
    report.require(mode in ('equal', 'mixed', 'cancel-mixed') and ready.get('mode') == mode, 'Invalid or mismatched case mode')
    raw = ready.get('outputs')
    outputs = {}
    if report.require(isinstance(raw, list) and len(raw) == 2, 'Readiness did not observe two actual native outputs'):
        for value in raw:
            row = mapping(value)
            name = row.get('name')
            if not report.require(name in ('WL-1', 'WL-2') and name not in outputs,
                                  'Unexpected or duplicated native output', row):
                continue
            outputs[name] = row
            rect, scale = rectangle(row), row.get('scale')
            report.require(rect and row.get('enabled') is True and number(scale) and scale > 0 and
                           number(row.get('pixelWidth')) and number(row.get('pixelHeight')) and
                           abs(rect[2] * scale - row['pixelWidth']) < 0.01 and
                           abs(rect[3] * scale - row['pixelHeight']) < 0.01,
                           'Native logical/pixel output geometry is inconsistent', row)
    source_output, target_output = mapping(outputs.get('WL-1')), mapping(outputs.get('WL-2'))
    src_rect, dst_rect = rectangle(source_output), rectangle(target_output)
    report.fact('requestedTwoOutputScale', set(outputs) == {'WL-1', 'WL-2'} and
                source_output.get('scale') == 1 and target_output.get('scale') == (2 if mode in ('mixed', 'cancel-mixed') else 1),
                'Observed native scales do not implement the requested equal/mixed case')
    report.require(bool(src_rect and dst_rect) and (src_rect[0] + src_rect[2] <= dst_rect[0] or
                   dst_rect[0] + dst_rect[2] <= src_rect[0] or src_rect[1] + src_rect[3] <= dst_rect[1] or
                   dst_rect[1] + dst_rect[3] <= src_rect[1]), 'Native outputs overlap or have invalid logical rectangles')
    initial = mapping(scenario.get('initialNative'))
    report.require(initial.get('windows') == [] and initial.get('layout') == [],
                   'Initial native ListWindows/GetLayout were not observed empty')
    stages = mapping(scenario.get('stages'))
    windows = layout_rows(mapping(stages.get('beforePress')).get('windows'), report, 'beforePress.windows')
    layout = layout_rows(scenario.get('layout'), report, 'layout')
    source_uuid, target_uuid = scenario.get('sourceUuid'), scenario.get('targetUuid')
    report.require(isinstance(source_uuid, str) and bool(source_uuid) and isinstance(target_uuid, str) and
                   bool(target_uuid) and source_uuid != target_uuid, 'Source/target native UUIDs are missing or equal')
    source_window = only([row for row in windows if row['uuid'] == source_uuid])
    target_window = only([row for row in windows if row['uuid'] == target_uuid])
    target_tile = only([row for row in layout if row['uuid'] == target_uuid])
    alternate_uuid=scenario.get('alternateUuid')
    alternate=only([row for row in windows if row['uuid']==alternate_uuid])
    report.require(len(windows)==3 and len({source_uuid,target_uuid,alternate_uuid})==3 and
                   (source_window.get('title'),source_window.get('appId'))==PEERS['source'][:2] and
                   (target_window.get('title'),target_window.get('appId'))==PEERS['target'][:2] and
                   (alternate.get('title'),alternate.get('appId'))==('F132 other choice','org.gxde.F132.CrossChooser') and
                   contained(rectangle(alternate),dst_rect), 'Unattributable source, receiver, or alternative native grid member')
    report.fact('sourceAndTargetOnOwnedOutputs', contained(rectangle(source_window), src_rect) and
                contained(rectangle(target_window), dst_rect),
                'Original owned source and requested target are not wholly on WL-1 and WL-2')
    # The native GetLayout ABI deliberately emits an empty appId. UUID/title
    # bind its tile to ListWindows; a source view need not be eligible for a tile.
    originals = {row['uuid']: row for row in windows}
    report.require(bool(target_tile) and sum(tile['uuid']==alternate_uuid for tile in layout)==1 and all(tile['uuid'] in originals and
                   tile['title'] == originals[tile['uuid']]['title'] and
                   tile['appId'] in ('', originals[tile['uuid']]['appId']) for tile in layout),
                   'Native overview lost the target or substituted an original UUID/title/appId')
    for stage in cross_stages(scenario):
        stage_layout = mapping(stages.get(stage)).get('layout')
        report.require(stage_layout == (scenario.get('layout') if stage in ('granted', 'gridSelected', 'beforeCancel') else []),
                       stage + ': native overview was not absent/stable at the recorded gesture boundary')
    positions = mapping(scenario.get('positions'))
    report.fact('nativeSelectionGeometry', contains(rectangle(source_window), positions.get('press')) and
                contains(src_rect, positions.get('press')) and contains(rectangle(target_tile), positions.get('selection')) and
                contains(dst_rect,positions.get('selection')) and not contains(rectangle(target_window),positions.get('selection')) and
                not any(contains(rectangle(tile),positions.get('selection')) for tile in layout if tile['uuid']!=target_uuid),
                'Pointer press/selection is not in the original source and native target tile on the requested outputs')
    transit = positions.get('transit')
    neutral = mapping(stages.get('atDestination')); granted = mapping(stages.get('granted'))
    report.fact('noDirectEntryBeforeGridSelection', contains(dst_rect,transit) and not contains(rectangle(target_window),transit) and
                neutral.get('layout') == [] and mapping(neutral.get('pointer')).get('held') is True and
                mapping(neutral.get('target')).get('enters') == 0 and mapping(granted.get('pointer')).get('held') is True and
                mapping(granted.get('target')).get('enters') == 0 and mapping(granted.get('consumer')).get('granted') is True,
                'Destination output was not entered with the button held and the ordinary target unvisited before grid selection')
    expected_rect = [dst_rect[0] + 8, dst_rect[1] + 8, 120, 56] if dst_rect else None
    report.require(expected_rect is not None and scenario.get('beginRect') == expected_rect,
                   'Original BeginPortal rectangle differs from native WL-2 geometry')
    pointer = traces['pointer']
    buttons = pointer.selected('zwlr_virtual_pointer_v1', 'button')
    moves = pointer.selected('zwlr_virtual_pointer_v1', 'motion_absolute')
    if src_rect and dst_rect and len(buttons) == 2:
        left, top = min(src_rect[0], dst_rect[0]), min(src_rect[1], dst_rect[1])
        width = max(src_rect[0] + src_rect[2], dst_rect[0] + dst_rect[2]) - left
        height = max(src_rect[1] + src_rect[3], dst_rect[1] + dst_rect[3]) - top
        actual = {}
        held_moves = [row for row in moves if buttons[0]['line'] < row['line'] < buttons[1]['line']]
        report.require(isinstance(transit,list) and any(row['xExtent']==width and row['yExtent']==height and
                       [left+row['x'],top+row['y']]==transit for row in held_moves[:-1]),
                       'No native neutral transit on WL-2 between the original down and selection motion')
        labels = ('drag', 'transit', 'selection') + (('neutralRelease',) if cancellation_case(scenario) else ())
        report.require(len(held_moves) == len(labels) and all(row['xExtent'] == width and row['yExtent'] == height and
                       [left + row['x'], top + row['y']] == positions.get(label) for row, label in zip(held_moves, labels)),
                       'Original held pointer path contains an extra or substituted motion')
        if cancellation_case(scenario):
            neutral = positions.get('neutralRelease')
            report.require(contains(dst_rect, neutral) and not any(contains(rectangle(row), neutral) for row in windows),
                           'Cancelled drag released over an ordinary window instead of neutral desktop')
        for label, button in zip(('press', 'neutralRelease' if cancellation_case(scenario) else 'selection'), buttons):
            preceding = [row for row in moves if row['line'] < button['line']]
            if preceding:
                move = preceding[-1]
                point = [left + move['x'] * width / move['xExtent'], top + move['y'] * height / move['yExtent']]
                actual[label] = {'point': point, 'motion': anchor(move)}
                expected = positions.get(label)
                report.require(isinstance(expected, list) and len(expected) == 2 and
                               all(number(value) for value in expected) and
                               all(abs(a - b) <= 1 for a, b in zip(point, expected)),
                               'Native pointer absolute position differs from recorded ' + label, actual[label])
            else:
                report.require(False, 'No original absolute motion before ' + label)
        report.result['pointerWire']['actualPositions'] = actual
    report.result['geometry'] = {'outputs': outputs, 'windows': windows, 'layout': layout,
                                 'sourceWindow': source_window, 'targetWindow': target_window,
                                 'selectedTile': target_tile, 'positions': positions}
    return windows, layout


def decode_bytes(value):
    if not isinstance(value, str):
        raise EvidenceError('missing base64 bytes')
    data = base64.b64decode(value, validate=True)
    if base64.b64encode(data).decode('ascii') != value:
        raise EvidenceError('noncanonical base64 bytes')
    return data


def states(scenario, ready, report):
    stages = mapping(scenario.get('stages'))
    cancelling = cancellation_case(scenario)
    report.require(set(stages) == set(cross_stages(scenario)), 'Missing or unexpected cross-first observation stages')
    report.require(scenario.get('outcome') == ('cancelled-supported-target' if cancelling else 'delivered') and
                   scenario.get('delivery') is (not cancelling), 'Cancellation and positive delivery regimes were conflated')
    inputs = mapping(scenario.get('inputs'))
    try:
        original = decode_bytes(inputs.get('bytes64'))
        valid_input = inputs.get('mime') == MIME and hashlib.sha256(original).hexdigest() == inputs.get('sha256')
    except (ValueError, UnicodeError, binascii.Error) as error:
        original, valid_input = None, False
        report.require(False, 'Invalid original source input: ' + str(error))
    report.fact('originalInputIntact', valid_input, 'Original text/plain input and SHA-256 disagree')
    before = mapping(stages.get('beforePress'))
    pids = {role: mapping(before.get(role)).get('pid') for role in ROLES}
    report.require(all(integer(pid, 2) for pid in pids.values()) and len(set(
        pid for pid in pids.values() if integer(pid, 2))) == len(ROLES) and
        ready.get('compositorPid') not in pids.values() and
        pids['source'] == scenario.get('sourcePid') and pids['target'] == scenario.get('targetPid'),
        'Owned clients do not have four distinct, stable process identities', pids)
    for role in ROLES:
        participant = mapping(mapping(scenario.get('participants')).get(role))
        initial = mapping(participant.get('ready'))
        report.require(participant.get('pid') == pids[role] and participant.get('exe') == '/probe/' + role and
                       initial.get('pid') == pids[role] and initial.get('e') == 'ready',
                       role + ': initial native ready observation is missing or has different process provenance')
    receipts = {}
    for stage in cross_stages(scenario):
        row = mapping(stages.get(stage))
        for role in ROLES:
            state = mapping(row.get(role))
            report.require(bool(state) and state.get('pid') == pids[role], stage + ': missing or changed ' + role + ' PID')
            report.require(state.get('op') == 'S' if role == 'pointer' else state.get('e') == 'state',
                           stage + ': ' + role + ' is not a synchronous state reply')
        src, dst, ptr, consumer = (mapping(row.get(role)) for role in ROLES)
        finished, begun = stage == 'released', stage != 'beforePress'
        held = begun and not finished
        after_cancel = cancelling and stage in ('cancelled', 'beforeRelease')
        counts = {'presses': int(begun), 'starts': int(begun)}
        report.require(all(type(src.get(key)) is int and src[key] == value for key, value in counts.items()) and
                       type(src.get('finishes')) is int and src['finishes'] in ((0, 1) if after_cancel else (int(finished),)) and
                       src.get('dragging') is (held and not src['finishes']),
                       stage + ': source does not preserve the one original drag through terminal observation')
        report.require(src.get('originalMime') == MIME and src.get('originalBytes64') == inputs.get('bytes64') and
                       src.get('originalSha256') == inputs.get('sha256') and
                       original is not None and src.get('originalLength') == len(original),
                       stage + ': source substituted or lost original input bytes/MIME')
        report.require(src.get('error') is None, stage + ': source reported an actual error', src.get('error'))
        for role, state in (('source', src), ('target', dst)):
            title, app_id, output, qpa = PEERS[role]
            report.require((state.get('title'), state.get('appId'), state.get('requestedOutput'), state.get('qpa')) ==
                           (title, app_id, output, qpa) and state.get('compositorPid') == ready.get('compositorPid'),
                           stage + ': ' + role + ' native surface/compositor attribution changed')
            if stage == 'beforePress':
                report.require((role == 'source' or state.get('output') == output) and state.get('mapped') is True and
                               state.get('visible') is True and state.get('fullscreen') is (role == 'source'),
                               role + ': initial owned source/normal target was not mapped as observed')
        report.require(ptr.get('held') is held, stage + ': injecting pointer held state is inconsistent')
        report.require(all(integer(dst.get(key)) for key in ('enters', 'drops', 'reads', 'accepts')),
                       stage + ': target counters are absent or malformed')
        report.require(dst.get('error') is None, stage + ': target reported an actual error', dst.get('error'))
        if not finished or cancelling:
            report.require(all(dst.get(key) == 0 for key in ('drops', 'reads', 'accepts')) and
                           dst.get('receivedMime') is None and dst.get('bytes64') is None and dst.get('eof') is False,
                           stage + ': target consumed/dropped data before the original release')
        if stage == 'beforePress':
            report.require(dst.get('enters') == 0, 'Target was not clean before button-down')
        if stage == 'gridSelected':
            report.require(integer(dst.get('enters'), 1) and dst.get('willing') is True and
                           isinstance(dst.get('offered'), list) and MIME in dst['offered'],
                           'Target did not observe and willingly accept text/plain while the original pointer was held')
        report.require(consumer.get('owner') == scenario.get('owner') and consumer.get('caller') == scenario.get('caller'),
                       stage + ': consumer owner/caller identity changed')
        cancelled = cancelling and stage in ('cancelled', 'beforeRelease', 'released')
        report.require(type(consumer.get('starts')) is int and consumer['starts'] == int(begun) and
                       type(consumer.get('ends')) is int and consumer['ends'] in ((0, 1) if after_cancel else (int(finished),)) and
                       type(consumer.get('drops')) is int and consumer['drops'] == int(finished or cancelled),
                       stage + ': consumer did not observe exactly one original native drag lifetime')
        admitted = stage not in ('beforePress', 'sourceHeld', 'atDestination')
        report.require(consumer.get('called') is admitted and consumer.get('granted') is admitted and
                       consumer.get('beginCount') == int(admitted) and consumer.get('hideCount') == int(cancelled),
                       stage + ': original platform BeginPortal/hide admission state is inconsistent')
        if admitted:
            report.require(consumer.get('beginRect') == scenario.get('beginRect'), stage + ': native show rectangle changed')
        if cancelled:
            report.require(consumer.get('mapped') is False and consumer.get('accepted') is False and
                           consumer.get('droppedUuid') == '' and dst.get('length') == 0 and dst.get('receiveOfferId') == 0 and
                           dst.get('finishSent') is False, stage + ': cancellation selected a destination or acquired payload')
        if admitted:
            report.require(type(consumer.get('code')) is int and consumer['code'] == 0,
                           stage + ': platform method did not report Status::Ok', consumer.get('reason'))
        if begun:
            report.require(isinstance(consumer.get('types'), list) and MIME in consumer['types'],
                           stage + ': consumer did not observe the original text/plain drag MIME')
        if stage == 'gridSelected':
            report.require(consumer.get('mapped') is True and consumer.get('exposed') is True,
                           'Admitted platform overlay was not actually mapped and exposed while held')
        if finished and cancelling:
            report.fact('cancelledWithoutReceiverEOF', consumer.get('droppedUuid') == '' and consumer.get('accepted') is False and
                        src.get('action') in ('copy', 'ignore') and mapping(scenario.get('terminal')).get('sourceAction') == src.get('action') and
                        all(dst.get(k) == 0 for k in ('drops', 'accepts', 'reads')) and dst.get('eof') is False and dst.get('bytes64') is None,
                        'Supported-candidate cancellation was reported as success or delivery')
            receipts.update(source=src, target=dst, consumer=consumer, pointer=ptr, actualEOF=False)
        if finished and not cancelling:
            report.require(consumer.get('droppedUuid') == scenario.get('targetUuid') and consumer.get('accepted') is True,
                           'Consumer terminal signal did not accept the requested native target UUID')
            report.require(src.get('action') in ('copy', 'ignore'), 'Source has no recognized terminal drag result')
            receipts.update(source=src, target=dst, consumer=consumer, pointer=ptr)
            try:
                received = decode_bytes(dst.get('bytes64'))
                exact = original is not None and received == original
            except (ValueError, UnicodeError, binascii.Error) as error:
                received, exact = None, False
                report.require(False, 'Invalid actual target bytes: ' + str(error))
            report.fact('actualTargetEOFBytesOnce', all(dst.get(key) == 1 for key in ('drops', 'reads', 'accepts')) and
                        dst.get('receivedMime') == MIME and dst.get('eof') is True and dst.get('error') is None and exact,
                        'Target did not independently read the original text/plain bytes to EOF exactly once')
            report.require(received is not None and dst.get('length') == len(received) and
                           dst.get('sha256') == hashlib.sha256(received).hexdigest() and
                           integer(dst.get('pipeDevice')) and integer(dst.get('pipeInode'), 1) and
                           integer(dst.get('readFd')) and integer(dst.get('receiveFd')) and
                           dst['readFd'] != dst['receiveFd'],
                           'Target terminal byte count/digest or native receive-pipe receipt is inconsistent')
            receipts.update(actualMime=dst.get('receivedMime'), actualBytes64=dst.get('bytes64'),
                            actualLength=len(received) if received is not None else None,
                            actualSha256=hashlib.sha256(received).hexdigest() if received is not None else None,
                            actualEOF=dst.get('eof'), sourceReportedCopy=src.get('action') == 'copy')
    exits = mapping(scenario.get('exits'))
    report.fact('allOwnedClientsExitedNormally', all(type(exits.get(role)) is int and exits[role] == 0 for role in ROLES),
                'One or more native peers did not terminate normally after the recorded terminal observation', exits)
    report.result['receipt'] = receipts
    report.result['stages'] = stages


def native_grid_observer(scenario, report):
    initial = mapping(mapping(mapping(scenario.get('participants')).get('consumer')).get('ready'))
    report.fact('nativeGridInitiallyFalse', initial.get('nativeGrid') is False and initial.get('nativeGridTransitions') == [False],
                'Production overlay observer did not immediately report false before admission')
    valid = True
    for name, row in mapping(scenario.get('stages')).items():
        cons = mapping(row.get('consumer'))
        live = cons.get('granted') is True and not any(cons.get(k) for k in ('hideCount', 'ends', 'drops', 'closes'))
        expected = [False, True] if live else [False, True, False] if cons.get('granted') is True else [False]
        transitions = cons.get('nativeGridTransitions')
        valid &= report.require(cons.get('nativeGrid') is live and isinstance(transitions, list) and
                                all(type(value) is bool for value in transitions) and transitions == expected,
                                name + ': observer is not the initial state plus real native grant transitions')
    report.fact('nativeGridTracksOwnedGrant', valid, 'Overlay observer diverged from the actual owned admission/cancel/end lifetime')


def raw_receipts(files, scenario, report):
    stages = mapping(scenario.get('stages')); participants = mapping(scenario.get('participants'))
    for role in ROLES:
        actual = []
        try:
            for _, _, raw in files.lines(role + '.stdout'):
                row = json.loads(raw, object_pairs_hook=json_object, parse_constant=bad_constant)
                if not isinstance(row, dict): raise EvidenceError('non-object client receipt')
                actual.append(row)
            report.require(mapping(participants.get(role)).get('ready') in actual, role + ': missing original ready stdout')
            for name, stage in stages.items():
                report.require(mapping(stage).get(role) in actual, name + ': no matching original ' + role + ' stdout receipt')
            with files.opened(role + '.rc', 32) as (stream, capture):
                raw = stream.read(33); capture['inspectedBytes'] = len(raw)
                report.require(raw == b'0\n' and mapping(scenario.get('exits')).get(role) == 0, role + ': original nonzero exit')
        except (OSError, ValueError, UnicodeError) as error:
            report.require(False, role + ': incomplete raw receipts: ' + str(error))
    with files.opened('scenario.rc', 32) as (stream, capture):
        raw = stream.read(33); capture['inspectedBytes'] = len(raw)
        report.require(raw == b'0\n', 'Original scenario exit was not zero', raw.decode('ascii', 'replace'))


def consumer_wire(files, scenario, report):
    mark = mapping(mapping(mapping(scenario.get('stages')).get('beforePress')).get('wireMarks')).get('consumer', 0)
    surfaces = {}; xdg = {}; titles = {}; setup = []; found = False
    for line, offset, raw in files.lines('consumer.wire'):
        found |= offset + len(raw) == mark
        text = raw.decode().rstrip('\r\n'); match = WIRE.fullmatch(text)
        if not match:
            report.require(not WIRE_HINT.search(text), 'Malformed consumer native wire'); continue
        pair = (match['interface'], match['method'])
        report.require(pair != ('wl_display', 'error'), 'Consumer native protocol error')
        if match['arrow'] != '->': continue
        args = arguments(match['args']); ident = int(match['id'])
        if pair == ('xdg_wm_base', 'get_xdg_surface'): surfaces[new_id(args[0], 'xdg_surface')] = reference(args[1], 'wl_surface')
        elif pair == ('xdg_surface', 'get_toplevel'): xdg[new_id(args[0], 'xdg_toplevel')] = surfaces.get(ident)
        elif pair == ('xdg_toplevel', 'set_title'): titles[xdg.get(ident)] = wire_string(args[0])
        if pair == ('xdg_activation_v1', 'activate') and offset + len(raw) <= mark:
            title = titles.get(reference(args[1], 'wl_surface'))
            report.require(title in ('F132 other choice', 'F132 source choice 2'), 'Setup activation was not for an owned chooser')
            setup.append({'line': line, 'title': title}); continue
        if pair == ('xdg_activation_v1', 'get_activation_token'):
            report.require(offset + len(raw) <= mark, 'Consumer requested activation during the gesture')
        report.require(pair not in FOCUS_REQUESTS and pair not in {('wl_data_offer', 'receive'), ('wl_data_offer', 'finish'),
                       ('wl_data_device', 'start_drag'), ('wl_data_device', 'set_selection')},
                       'Consumer activated a window or accessed/substituted drag data')
    report.require(found and mark > 0, 'Unknown native consumer pre-press boundary')
    report.result['preGestureChooserActivation'] = setup


def bus_values(raw):
    values, stack = [], []
    current = values
    for row in raw:
        text = row['text'].strip()
        if not text:
            continue
        if text in ('array [', 'struct {', 'dict entry('):
            kind, closer = {'array [': ('array', ']'), 'struct {': ('struct', '}'),
                            'dict entry(': ('dict', ')')}[text]
            nested = []
            current.append({'type': kind, 'value': nested})
            stack.append((current, closer))
            if len(stack) > 32:
                raise EvidenceError('D-Bus argument nesting bound exceeded')
            current = nested
        elif text in (']', '}', ')'):
            if not stack or text != stack[-1][1]:
                raise EvidenceError('unbalanced D-Bus container')
            current, _ = stack.pop()
        elif text in ('boolean true', 'boolean false'):
            current.append({'type': 'boolean', 'value': text == 'boolean true'})
        elif re.fullmatch(r'(?:u?int(?:16|32|64)|byte) -?\d{1,20}', text):
            kind, value = text.split()
            current.append({'type': kind, 'value': int(value)})
        elif text.startswith('string "') and text.endswith('"'):
            # dbus-monitor strings are quoted display text, not JSON escapes.
            current.append({'type': 'string', 'value': text[8:-1]})
        else:
            current.append({'type': 'unparsed', 'value': text})
    if stack:
        raise EvidenceError('unterminated D-Bus container')
    return values


def bus_flat(row, types):
    body = row.get('body', [])
    return [item['value'] for item in body] if [item['type'] for item in body] == types else None


def bus_layout(row):
    body = row.get('body', [])
    if len(body) != 1 or body[0]['type'] != 'array':
        return None
    result = []
    for item in body[0]['value']:
        if item['type'] != 'struct' or [value['type'] for value in item['value']] != ['string'] * 3 + ['int32'] * 4:
            return None
        result.append(dict(zip(('uuid', 'title', 'appId', 'x', 'y', 'width', 'height'),
                               (value['value'] for value in item['value']))))
    return result


def bus_messages(evidence, report):
    messages, row = [], None
    try:
        for line, offset, raw in evidence.lines('bus.log'):
            text = raw.decode('utf-8').rstrip('\r\n')
            match = BUS_HEADER.fullmatch(text)
            if match:
                if len(messages) >= MAX_EVENTS:
                    raise EvidenceError('D-Bus message bound exceeded')
                kind, stamp, sender, destination, tail = match.groups()
                row = {'kind': kind, 'time': stamp, 'sender': sender, 'destination': destination,
                       'line': line, 'byteOffset': offset, 'raw': [{'line': line, 'text': text}]}
                for key, value in BUS_FIELD.findall(tail or ''):
                    if key in row:
                        raise EvidenceError(f'line {line}: duplicate D-Bus header field {key}')
                    if key in ('serial', 'reply_serial'):
                        value = uint(value)
                        if not value:
                            raise EvidenceError('zero D-Bus serial')
                    row[key] = value
                required = ('reply_serial', 'error_name') if kind == 'error' else ('serial',)
                if kind == 'method return':
                    required += ('reply_serial',)
                elif kind in ('method call', 'signal'):
                    required += ('path', 'interface', 'member')
                if any(key not in row for key in required):
                    raise EvidenceError(f'line {line}: incomplete D-Bus {kind} header')
                if sender != BUS and not unique(sender):
                    raise EvidenceError(f'line {line}: unauthenticated D-Bus sender form')
                messages.append(row)
            elif text.strip():
                if row is None or not text[0].isspace():
                    raise EvidenceError(f'line {line}: unrecognized monitor output: {text}')
                row['raw'].append({'line': line, 'text': text})
        for row in messages:
            try:
                row['body'] = bus_values(row['raw'][1:])
            except ValueError as error:
                row['bodyError'] = str(error)
                report.require(False, 'Malformed D-Bus argument body', row)
    except (OSError, ValueError, UnicodeError) as error:
        report.require(False, 'Cannot inspect original bus capture: ' + str(error))
    return messages


def audit_bus(evidence, scenario, ready, session, windows, layout, report):
    messages = bus_messages(evidence, report)
    owner, caller = ready.get('owner'), scenario.get('caller')
    cancelling = cancellation_case(scenario)
    controller = scenario.get('controllerCaller')
    replies, seen = {}, set()
    for row in messages:
        # The daemon's serial counter is connection-local, unlike unique-name senders.
        if 'serial' in row and row['sender'] != BUS:
            key = (row['sender'], row['serial'])
            report.require(key not in seen, 'D-Bus sender reused a serial; capture is ambiguous', row)
            seen.add(key)
        if row['kind'] in ('method return', 'error'):
            replies.setdefault((row['destination'], row.get('reply_serial')), []).append(row)

    def answer(call, sender, *, required=True):
        responses = replies.get((call['sender'], call.get('serial')), [])
        if not responses and not required:
            return None  # Post-terminal positive cleanup is not part of the delivery receipt.
        reply = only(responses)
        report.require(len(responses) == 1 and reply.get('sender') == sender and
                       reply.get('kind') == 'method return' and reply.get('line', 0) > call['line'],
                       'Missing, refused, foreign or ambiguous ' + str(call.get('member')) + ' reply',
                       {'call': call, 'replies': responses})
        return reply

    portal_calls = [row for row in messages if row['kind'] == 'method call' and
                    (row.get('interface') == SERVICE or row.get('path') == OBJECT)]
    methods, reply_rows = {}, []
    for call in portal_calls:
        member = call.get('member')
        if call.get('interface') == 'org.freedesktop.DBus.Introspectable' and member == 'Introspect':
            report.require(call['destination'] == owner, 'Portal introspection used a replacement owner', call)
            continue
        report.require(call['destination'] == owner and call.get('interface') == SERVICE and call.get('path') == OBJECT,
                       'Native method used a replacement owner/path/interface', call)
        report.require(member in ('BeginPortal', 'CancelPortal', 'ListWindows', 'GetLayout'),
                       'Unexpected native mutating/fallback method', call)
        reply = answer(call, owner, required=(member != 'CancelPortal' or cancelling))
        methods.setdefault(member, []).append((call, reply))
        reply_rows.append({'call': call, 'reply': reply})
        if member in ('BeginPortal', 'CancelPortal'):
            report.require(call['sender'] == caller, 'Portal control originated from a different caller', call)
        if member == 'BeginPortal':
            report.require(bus_flat(call, ['int32'] * 4) == scenario.get('beginRect') and
                           isinstance(scenario.get('beginRect'), list), 'BeginPortal changed the original native rectangle', call)
            report.require(bus_flat(reply, ['boolean']) == [True], 'Original BeginPortal was not granted', reply)
        elif member == 'CancelPortal':
            report.require(bus_flat(call, []) == [] and
                           ((reply is None and not cancelling) or (bool(reply) and bus_flat(reply, []) == [])),
                           'CancelPortal arguments or required confirmation were not empty', call)
        elif member in ('ListWindows', 'GetLayout'):
            report.require(bus_flat(call, []) == [] and bus_layout(reply) is not None,
                           'Native read-only geometry request/reply is incomplete', {'call': call, 'reply': reply})
    begins = methods.get('BeginPortal', [])
    report.fact('oneOriginalGrantedBegin', len(begins) == 1 and bus_flat(begins[0][1], ['boolean']) == [True],
                'Exactly one original successful BeginPortal request/reply is not present')

    signals = [row for row in messages if row['kind'] == 'signal' and
               (row.get('interface') == SERVICE or row.get('path') == OBJECT)]
    for row in signals:
        report.require(row['sender'] == owner and row.get('path') == OBJECT and row.get('interface') == SERVICE,
                       'Portal signal is synthetic/foreign or uses a replacement endpoint', row)
    starts = [row for row in signals if row.get('member') == 'DragStarted']
    drops = [row for row in signals if row.get('member') == 'PortalDropped']
    ends = [row for row in signals if row.get('member') == 'DragEnded']
    start, drop, end = only(starts), only(drops), only(ends)
    start_args = bus_flat(start, ['string'])
    expected_drop = ['', False] if cancelling else [scenario.get('targetUuid'), True]
    report.fact('ownerNativeDragLifetime', len(starts) == len(drops) == len(ends) == 1 and
                bool(start_args and MIME in start_args[0]) and
                bus_flat(drop, ['string', 'boolean']) == expected_drop and
                bus_flat(end, []) == [] and start.get('line', 0) < drop.get('line', 0) < end.get('line', 0),
                'Owner did not emit the one original DragStarted / expected PortalDropped / DragEnded lifetime')
    if len(begins) == 1 and start and drop and end:
        call, reply = begins[0]
        report.require(start['line'] < call['line'] < reply.get('line', 0) < drop['line'] < end['line'],
                       'Original admission, expected drop notification and terminal do not form one native bus lifetime')
    cancels = methods.get('CancelPortal', [])
    if cancelling:
        report.fact('oneOwnedCancelBeforeTerminal', len(cancels) == 1 and bool(drop and end) and
                    cancels[0][0]['line'] < drop['line'] < end['line'],
                    'Supported candidate was not cancelled once by its owned overlay before native termination')
    else:
        report.fact('noCancelBeforeNativeTerminal', bool(end) and len(cancels) <= 1 and all(call['line'] > end['line'] for call, _ in cancels),
                    'CancelPortal was repeated or interrupted the original gesture before native terminal success')

    bindings, pids, caller_pids, controller_pids = [], [], [], []
    owner_changes = []
    for row in messages:
        if (row['kind'] == 'signal' and row['sender'] == BUS and row.get('path') == BUS_OBJECT and
                row.get('interface') == BUS and row.get('member') == 'NameOwnerChanged'):
            args = bus_flat(row, ['string'] * 3)
            if args and args[0] == SERVICE:
                owner_changes.append(row)
        if (row['kind'] != 'method call' or row['destination'] != BUS or row.get('path') != BUS_OBJECT or
                row.get('interface') != BUS):
            continue
        member, args = row.get('member'), bus_flat(row, ['string'])
        if (member == 'GetNameOwner' and args == [SERVICE]) or (member == 'GetConnectionUnixProcessID' and args == [owner]):
            reply = answer(row, BUS)
            expected = [owner] if member == 'GetNameOwner' else [ready.get('compositorPid')]
            kind = ['string'] if member == 'GetNameOwner' else ['uint32']
            report.require(bus_flat(reply, kind) == expected, 'Bus-authenticated native ownership disagrees with readiness', reply)
            (bindings if member == 'GetNameOwner' else pids).append({'call': row, 'reply': reply})
        elif member == 'GetConnectionUnixProcessID' and args == [caller]:
            reply = answer(row, BUS)
            consumer_pid = mapping(mapping(mapping(scenario.get('stages')).get('beforePress')).get('consumer')).get('pid')
            report.require(bus_flat(reply, ['uint32']) == [consumer_pid],
                           'Bus-authenticated caller PID differs from the owned consumer', reply)
            caller_pids.append({'call': row, 'reply': reply})
        elif member == 'GetConnectionUnixProcessID' and args == [controller]:
            reply = answer(row, BUS)
            report.require(bus_flat(reply, ['uint32']) == [scenario.get('controllerPid')], 'Unbound scenario observer PID')
            controller_pids.append({'call': row, 'reply': reply})
    report.fact('consumerCallerPidBinding', bool(caller_pids) and bool(start) and
                any(row['reply'].get('line', 0) < start['line'] for row in caller_pids),
                'No original bus-authenticated caller-to-consumer PID binding before the gesture')
    report.require(unique(controller) and bool(start) and any(row['reply'].get('line', 0) < start['line'] for row in controller_pids),
                   'Missing original controller-to-process binding before the source gesture')
    for call in messages:
        if call['kind'] == 'method call' and call['sender'] == controller:
            report.require(call['destination'] in (BUS, owner) and call.get('member') != 'StartServiceByName',
                           'Scenario controller contacted a fallback or activated a service')

    barriers = []
    for value in session.get('barriers', []) if isinstance(session.get('barriers'), list) else []:
        barrier = mapping(value)
        matches = [row for row in messages if row['kind'] == 'signal' and
                   row.get('path') == '/org/gxde/F132/Barrier' and row.get('interface') == 'org.gxde.F132.Barrier' and
                   row.get('member') == barrier.get('member') and row['sender'] == barrier.get('sender') and
                   row.get('serial') == barrier.get('serial') and bus_flat(row, ['string']) == [barrier.get('token')]]
        report.require(barrier.get('observed') is True and unique(barrier.get('sender')) and len(matches) == 1 and
                       barrier.get('sender') == mapping(session.get('bus')).get('observer') and
                       barrier.get('path') == '/org/gxde/F132/Barrier' and
                       barrier.get('interface') == 'org.gxde.F132.Barrier' and
                       isinstance(barrier.get('token'), str) and bool(barrier['token']),
                       'Recorded monitor barrier is missing, duplicated or unauthenticated', barrier)
        if len(matches) == 1:
            barriers.append(matches[0])
    barrier_names = [row.get('member') for row in barriers]
    report.fact('completeOriginalBusCapture', barrier_names == ['Ready', 'Final', 'Drained'] and
                all(left['line'] < right['line'] for left, right in zip(barriers, barriers[1:])) and
                bool(start and end) and barriers[0]['line'] < start['line'] < end['line'] < barriers[1]['line'],
                'Missing original monitor readiness/final/drained boundaries around the gesture')
    begin_line = begins[0][0]['line'] if len(begins) == 1 else 0
    ready_line = next((row['line'] for row in barriers if row.get('member') == 'Ready'), 0)
    final_line = next((row['line'] for row in barriers if row.get('member') == 'Final'), 0)
    for name, observations in (('owner', bindings), ('PID', pids)):
        report.require(begin_line > 0 and any(ready_line < item['call']['line'] < item['reply'].get('line', 0) < begin_line
                                              for item in observations) and
                       bool(end) and any(end['line'] < item['call']['line'] < item['reply'].get('line', 0) < final_line
                                         for item in observations),
                       'No bus-authenticated native ' + name + ' observations before and after the original gesture')
    for change in owner_changes:
        args = bus_flat(change, ['string'] * 3)
        if change['line'] < final_line:
            report.require(args is not None and args[2] == owner, 'Native service owner changed before the Final barrier', change)
    caller_calls = [row for row in messages if row['kind'] == 'method call' and row['sender'] == caller]
    diagnostic_calls = {}; diagnostics = []
    for call in caller_calls:
        before = bool(start and call['line'] < start['line'])
        after = bool(end and call['line'] > end['line'])
        desktop_startup = (before and call['destination'] == 'org.freedesktop.portal.Desktop' and
                           call['path'] == '/org/freedesktop/portal/desktop')
        version_probe = (desktop_startup and call['interface'] == 'org.freedesktop.DBus.Properties' and
                         call['member'] == 'Get' and bus_flat(call, ['string','string']) == ['org.freedesktop.portal.Screenshot','version'])
        registration = (desktop_startup and call['interface'] == 'org.freedesktop.host.portal.Registry' and
                        call['member'] == 'Register' and bus_flat(call, ['string','array']) == ['org.gxde.F132.CrossChooser',[]])
        daemon = call['destination'] == BUS and call['path'] == BUS_OBJECT and call['interface'] == BUS
        if version_probe:
            diagnostic_calls[call['serial']] = (call, 'ServiceUnknown', 'Qt startup version query')
        elif registration:
            diagnostic_calls[call['serial']] = (call, 'ServiceUnknown', 'Qt startup app registration')
        elif before and daemon and call['member'] == 'GetNameOwner' and bus_flat(call, ['string']) == ['org.a11y.Bus']:
            diagnostic_calls[call['serial']] = (call, 'NameHasNoOwner', 'Qt startup accessibility query')
        elif after and daemon and call['member'] == 'RemoveMatch' and bus_flat(call, ['string']):
            diagnostic_calls[call['serial']] = (call, 'MatchRuleNotFound', 'subscription cleanup')
        report.require(call.get('member') != 'StartServiceByName', 'Consumer requested service activation', call)
        report.require(call['destination'] in (BUS, owner) or version_probe or registration,
                       'Consumer contacted a replacement/fallback endpoint', call)
    consumer_errors = [row for row in messages if row['kind'] == 'error' and row['destination'] == caller]
    for error in consumer_errors:
        origin = diagnostic_calls.get(error.get('reply_serial'))
        if (origin and error['sender'] == BUS and error['error_name'] == BUS+'.Error.'+origin[1]
                and origin[0]['line'] < error['line'] and
                (origin[2] == 'subscription cleanup' or error['line'] < start['line'])):
            diagnostics.append({'classification': origin[2], 'call': origin[0], 'error': error})
        else:
            report.require(False, 'Consumer received an unattributed refusal/error', error)

    native_reads = {name: [{'call': call, 'reply': reply, 'rows': bus_layout(reply)}
                           for call, reply in methods.get(name, [])] for name in ('ListWindows', 'GetLayout')}
    boundaries = {}
    previous = 0
    for label in cross_stages(scenario):
        stage = mapping(mapping(scenario.get('stages')).get(label)); marker = mapping(stage.get('boundary'))
        rows = [row for row in messages if row['kind'] == 'signal' and row['sender'] == controller and
                row.get('serial') == marker.get('serial') and row.get('path') == '/org/gxde/F132/CrossOutput' and
                row.get('interface') == CROSS_BOUNDARY and row.get('member') == 'Observed' and
                bus_flat(row, ['string', 'string']) == [label, marker.get('token')]]
        report.require(marker.get('sender') == controller and marker.get('stage') == label and len(rows) == 1,
                       label + ': missing original scenario observation boundary')
        boundary = only(rows); line = boundary.get('line', 0)
        report.require(previous < line, label + ': native observation is out of order')
        for field, member in (('windows', 'ListWindows'), ('layout', 'GetLayout')):
            reads = [r for r in native_reads[member] if r['call']['sender'] == controller and r['reply'].get('line', 0) < line]
            report.require(bool(reads) and reads[-1]['rows'] == stage.get(field) and reads[-1]['call']['line'] > previous,
                           label + ': no fresh actual owner ' + member + ' reply at the observation')
        boundaries[label] = boundary; previous = line
    boundary_line = lambda label: mapping(boundaries.get(label)).get('line', 0)
    report.require(boundary_line('beforePress') < start.get('line', 0) < boundary_line('sourceHeld') and
                   len(begins) == 1 and boundary_line('atDestination') < begins[0][0]['line'] <
                   begins[0][1].get('line', 0) < boundary_line('granted') and end.get('line', 0) < boundary_line('released'),
                   'Native admission was not inside the original cross-first held gesture')
    if cancelling:
        report.require(len(cancels) == 1 and boundary_line('beforeCancel') < cancels[0][0]['line'] <
                       drop.get('line', 0) < boundary_line('cancelled') < boundary_line('beforeRelease'),
                       'No ordered owned hide / CancelPortal / empty-false notification before neutral release')
        report.fact('ownedCancelConfirmedBeforeBoundary', len(cancels) == 1 and
                    cancels[0][0]['line'] < mapping(cancels[0][1]).get('line', 0) < boundary_line('cancelled'),
                    'Owned CancelPortal did not return successfully before the cancelled observation')
    else:
        report.require(boundary_line('gridSelected') < drop.get('line', 0), 'Positive notification preceded original held selection')
    report.require(all(row.get('line', 0) > boundary_line('gridSelected') for row in signals if row.get('member') == 'PortalClosed'),
                   'Native grant closed before the supported target hover')
    report.fact('nativeWindowsAndLayoutReadback', bool(windows and layout) and
                any(item['rows'] == windows for item in native_reads['ListWindows']) and
                any(item['rows'] == layout for item in native_reads['GetLayout']),
                'Recorded original windows/selection layout has no matching native owner GetLayout/ListWindows reply')
    for name in ('ListWindows', 'GetLayout'):
        report.require(bool(start) and any(item['rows'] == [] and item['reply'].get('line', 0) < start['line']
                                           for item in native_reads[name]),
                       'No original empty native ' + name + ' reply before clients/drag')
    if len(begins) == 1 and end:
        report.require(any(item['rows'] == layout and begins[0][1].get('line', 0) < item['call']['line'] < end['line']
                           for item in native_reads['GetLayout']),
                       'Native selected layout was not read during the admitted original drag')
    for stage in cross_stages(scenario):
        observed = mapping(mapping(scenario.get('stages')).get(stage))
        for field, method in (('windows', 'ListWindows'), ('layout', 'GetLayout')):
            rows = layout_rows(observed.get(field), report, stage + '.' + field)
            report.require(any(item['rows'] == rows for item in native_reads[method]),
                           stage + ': state has no matching owner ' + method + ' wire reply')
    report.result['bus'] = {'messageCount': len(messages), 'portalMethods': reply_rows, 'signals': signals,
                           'boundaries': boundaries, 'controllerPids': controller_pids,
                           'ownerBindings': bindings, 'ownerPids': pids, 'callerPids': caller_pids, 'ownerChanges': owner_changes,
                           'barriers': barriers, 'cleanupCancelCalls': [call for call, _ in cancels],
                           'cleanupRepliesObserved': [reply is not None for _, reply in cancels],
                           'consumerErrors': consumer_errors, 'auxiliaryDiagnostics': diagnostics, 'nativeReads': native_reads}


def cross_wire_boundaries(traces, scenario, report):
    stages = mapping(scenario.get('stages'))
    def mark(label, role):
        value = mapping(mapping(stages.get(label)).get('wireMarks')).get(role)
        return value if integer(value, 1) else -1
    labels = cross_stages(scenario)
    for role, trace in traces.items():
        marks = [mark(label, role) for label in labels]
        report.require(all(value in trace.line_ends for value in marks) and marks == sorted(marks),
                       role + ': missing, partial or unordered native observation prefixes')
        last_held = 'beforeRelease' if cancellation_case(scenario) else 'gridSelected'
        report.require(integer(trace.press_mark, 1) and integer(trace.mark, 1) and
                       mark('beforePress', role) <= trace.press_mark <= mark('sourceHeld', role) and
                       mark(last_held, role) <= trace.mark <= mark('released', role),
                       role + ': press/release barrier lies outside the observed held gesture')
    source, target, pointer = (traces[role] for role in ('source', 'target', 'pointer'))
    start = only(source.selected('wl_data_device', 'start_drag'))
    report.require(0 < start.get('byteEnd', 0) <= mark('sourceHeld', 'source'),
                   'Original native start was not observed before the held output crossing')
    enters = target.selected('wl_data_device', 'enter')
    report.fact('nativeHoverAfterOwnedGrant', bool(enters) and all(
                mark('granted', 'target') <= row['byteOffset'] and row['byteEnd'] <= mark('gridSelected', 'target') for row in enters),
                'Receiver entered outside the original granted thumbnail-selection interval')
    for label in labels:
        row = mapping(stages.get(label))
        report.require(mapping(row.get('target')).get('enters') == sum(event['byteEnd'] <= mark(label, 'target') for event in enters),
                       label + ': receiver enter count differs from its native prefix')
        if label != 'beforePress':
            src = mapping(row.get('source'))
            report.require(src.get('pressSerial') == src.get('startSerial') == start.get('serial'),
                           label + ': original source serial changed')
    buttons = pointer.selected('zwlr_virtual_pointer_v1', 'button')
    if len(buttons) == 2:
        moves = [row for row in pointer.selected('zwlr_virtual_pointer_v1', 'motion_absolute')
                 if buttons[0]['line'] < row['line'] < buttons[1]['line']]
        bounds = [('beforePress', 'sourceHeld'), ('sourceHeld', 'atDestination'), ('granted', 'gridSelected')]
        if cancellation_case(scenario): bounds.append(('cancelled', 'beforeRelease'))
        report.require(len(moves) == len(bounds) and all(mark(before, 'pointer') <= row['byteOffset'] and
                       row['byteEnd'] <= mark(after, 'pointer') for row, (before, after) in zip(moves, bounds)),
                       'Native crossing, thumbnail hover or neutral cancellation motion is outside its observed interval')
    if cancellation_case(scenario):
        report.require(mapping(mapping(stages.get('beforeRelease')).get('target')).get('willing') is False,
                       'Receiver retained a willing offer at the neutral release')


def audit(evidence='/evidence'):
    """Return a report without writes, subprocesses, imports from peers or live IO."""
    report = Report()
    files = Evidence(evidence, report)
    scenario = files.json('scenario.json')
    report.result['originalEvidenceError'] = scenario.get('error')
    report.result['scenarioPassed'] = scenario.get('passed')
    report.require(scenario.get('passed') is True, 'Scenario recorded failure; observer checks do not replace its original error',
                   scenario.get('error'))
    ready, session = files.json('native-ready.json'), files.json('session.json')
    report.result['originalScenarioErrors'] = {key: scenario[key] for key in ('error', 'errorType', 'cleanupErrors') if key in scenario}
    report.result['originalSupervisorErrors'] = session.get('errors')
    report.result['mode'] = scenario.get('mode')
    provenance(scenario, ready, session, report)
    traces = {}
    for role in ('source', 'target', 'pointer'):
        trace = WireTrace(role, mapping(scenario.get('releaseMarks')).get(role),
                          mapping(scenario.get('pressMarks')).get(role), report,
                          mapping(mapping(mapping(scenario.get('stages')).get('gridSelected')).get('wireMarks')).get(role)
                          if cancellation_case(scenario) else None)
        trace.read(files)
        traces[role] = trace
    cross_wire_boundaries(traces, scenario, report)
    native_grid_observer(scenario, report)
    raw_receipts(files, scenario, report)
    consumer_wire(files, scenario, report)
    states(scenario, ready, report)
    windows, layout = geometry(scenario, ready, traces, report)
    wire_facts(traces, scenario, report)
    audit_bus(files, scenario, ready, session, windows, layout, report)
    report.result['errorCount'] = report.failures
    if report.failures > len(report.result['errors']):
        report.result['omittedErrorCount'] = report.failures - len(report.result['errors'])
    report.result['passed'] = report.failures == 0
    report.result['delivery'] = report.result['passed'] and not cancellation_case(scenario)
    report.result['supportedCandidateCancellation'] = report.result['passed'] and cancellation_case(scenario)
    report.result['outcome'] = scenario.get('outcome')
    return report.result


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 1:
        print('usage: /usr/bin/python3 -B /probe/audit.py [/evidence]', file=sys.stderr)
        return 64
    root = Path(args[0]) if args else Path('/evidence')
    result = audit(root)
    fd, temporary = tempfile.mkstemp(prefix='.audit-', suffix='.json', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(result, stream, ensure_ascii=True, indent=2, allow_nan=False)
            stream.write('\n')
        os.replace(temporary, root / 'audit.json')
    finally:
        Path(temporary).unlink(missing_ok=True)
    print(json.dumps({'passed': result['passed'], 'errorCount': result['errorCount'], 'outcome': result['outcome'],
                      'delivery': result['delivery'], 'supportedCandidateCancellation': result['supportedCandidateCancellation'],
                      'originalEvidenceError': result['originalEvidenceError'], 'audit': str(root / 'audit.json')}))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
