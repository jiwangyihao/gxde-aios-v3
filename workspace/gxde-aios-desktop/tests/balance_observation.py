"""Fail-closed, in-memory balance observation over the existing AT-SPI transport.

Only validated decision dictionaries may cross the observation boundary. Content
and remote references have opaque representations. Trusted parent assertions may
access content in memory; remote references and match objects are never exposed.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import json
import re
from urllib.parse import parse_qsl, urlsplit


DECISION_KEYS = (
    'phase', 'value_gate_rejected', 'shape_gate_rejected',
    'all_nodes_in_dialog', 'rejecting_nodes_in_dialog', 'allowed',
)
SAFE_PHASES = (
    'setup', 'output-boundary', 'diagnose-render-nonzero', 'diagnose-dialog-only',
    'start-stock-host', 'start-shipping-qt', 'enable-real-balance-extension',
    'render-nonzero', 'render-zero', 'render-refused', 'render-unsupported', 'render-missing',
    'negative-value', 'negative-shape', 'negative-unknown', 'cleanup',
)
_RENDER_PHASES = frozenset((
    'render-nonzero', 'render-zero', 'render-refused', 'render-unsupported', 'render-missing',
))
_AUTH_KEY = re.compile(r'(?i)"(?:authorization|cookie|credentialRef|apiKey|launchUrl|token)"\s*:')
_BEARER = re.compile(r'(?i)\bBearer\s+\S+')
_CAPTION_URL = re.compile(r'''https?://[^\s<>"'（）]+''')
_ACCESSIBLE = 'org.a11y.atspi.Accessible'
_PROPERTIES = 'org.freedesktop.DBus.Properties'
_TEXT = 'org.a11y.atspi.Text'
_COMPONENT = 'org.a11y.atspi.Component'
_SHOWING, _VISIBLE = 1 << 25, 1 << 30
_MAX_NODES = 2499  # The original observer required len(seen) < 2500.


class ObservationError(RuntimeError):
    """An error whose only printable payload is an allowlisted fixed phase."""

    def __init__(self, phase='output-boundary'):
        super().__init__(phase if type(phase) is str and phase in SAFE_PHASES
                         else 'output-boundary')


def validate_decision(record):
    """Return a fresh, strictly typed whitelist dictionary, or a fixed error."""
    if (type(record) is not dict or len(record) != len(DECISION_KEYS)
            or any(type(key) is not str or key not in DECISION_KEYS for key in record)):
        raise ObservationError() from None
    safe = {key: record[key] for key in DECISION_KEYS}
    if type(safe['phase']) is not str or safe['phase'] not in SAFE_PHASES:
        raise ObservationError() from None
    if any(value is not None and type(value) is not bool
           for key, value in safe.items() if key in DECISION_KEYS[1:5]):
        raise ObservationError() from None
    if type(safe['allowed']) is not bool:
        raise ObservationError() from None
    value, shape = safe['value_gate_rejected'], safe['shape_gate_rejected']
    membership, rejecting = safe['all_nodes_in_dialog'], safe['rejecting_nodes_in_dialog']
    # A rejected or unknown first gate cannot become an evaluated second gate.
    if value is not False and shape is not None:
        raise ObservationError() from None
    if rejecting is not None and value is not True and shape is not True:
        raise ObservationError() from None
    if membership is True and rejecting is False:
        raise ObservationError() from None
    if safe['allowed'] and not (
            safe['phase'] in _RENDER_PHASES and value is False and shape is False
            and membership is True and rejecting is None):
        raise ObservationError() from None
    return safe


def make_decision(phase, *, value_gate_rejected=None, shape_gate_rejected=None,
                  all_nodes_in_dialog=None, rejecting_nodes_in_dialog=None,
                  panel_ok=False):
    """Combine gates, complete structural scope, and a strict parent assertion.

    Diagnostic/status/negative phases never authorize a render sample. A parent
    must supply actual panel/host success; truthy strings or integers do not count.
    """
    if panel_ok is not None and type(panel_ok) is not bool:
        raise ObservationError() from None
    return validate_decision({
        'phase': phase,
        'value_gate_rejected': value_gate_rejected,
        'shape_gate_rejected': shape_gate_rejected,
        'all_nodes_in_dialog': all_nodes_in_dialog,
        'rejecting_nodes_in_dialog': rejecting_nodes_in_dialog,
        'allowed': (type(phase) is str and phase in _RENDER_PHASES
                    and value_gate_rejected is False and shape_gate_rejected is False
                    and all_nodes_in_dialog is True and rejecting_nodes_in_dialog is None
                    and panel_ok is True),
    })


def write_decision(stream, record):
    """Validate everything before writing one JSON line to a text stream."""
    safe = validate_decision(record)
    line = json.dumps(safe, ensure_ascii=True, separators=(',', ':')) + '\n'
    try:
        if stream.write(line) != len(line):
            raise ObservationError()
        stream.flush()
    except Exception:
        # The sink's own exception may contain private state. Never expose it.
        raise ObservationError() from None


class _Opaque:
    __slots__ = ()

    def __repr__(self):
        return '<private balance observation>'

    __str__ = __repr__


class PrivacyGuard(_Opaque):
    """The original denylist/launch-value gate, then auth-key/Bearer gate."""
    __slots__ = ('_needles',)

    def __init__(self, denylist, launch_url):
        if (type(denylist) is not list or len(denylist) < 4
                or not all(type(value) is str and len(value) >= 8 for value in denylist)
                or type(launch_url) is not str or not launch_url):
            raise ObservationError('setup') from None
        try:
            url = urlsplit(launch_url)
            values = [*denylist, launch_url, url.fragment,
                      *[value for _, value in parse_qsl(url.query)],
                      *[value for _, value in parse_qsl(url.fragment)]]
        except ValueError:
            raise ObservationError('setup') from None
        self._needles = tuple(set(value for value in values if value))

    def check(self, value):
        """Pure original predicates; return (value_rejected, shape_rejected).

        Strings are checked directly; other JSON values use the original
        ensure_ascii=False serialization. A value hit short-circuits shape.
        """
        try:
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise ObservationError('setup') from None
        if any(needle in text for needle in self._needles):
            return True, None
        return False, bool(_AUTH_KEY.search(text) or _BEARER.search(text))

    def _inspect(self, encoded, *, complete):
        # Enumerate actual occurrences only internally. Cross-node-only matches
        # remain hits, but cannot be attributed to one matching node.
        hits = _HitMembership(encoded)
        rejected = False
        for needle in self._needles:
            offset = encoded._text.find(needle)
            while offset != -1:
                end = offset + len(needle)
                if encoded.known(offset, end):
                    rejected = True
                    hits.add(offset, end)
                offset = encoded._text.find(needle, offset + 1)
        if rejected:
            return True, None, hits.result()
        if not complete:
            return None, None, None
        for pattern in (_AUTH_KEY, _BEARER):
            for match in pattern.finditer(encoded._text):
                rejected = True
                hits.add(*match.span(), pattern=pattern)
        return False, rejected, hits.result()


@dataclass(frozen=True, repr=False, slots=True)
class _PanelNode(_Opaque):
    _name: str | None
    _text: str | None
    rect: tuple[int, int, int, int]
    states: int
    _in_dialog: bool | None

    @property
    def name(self):
        return self._name

    @property
    def text(self):
        return self._text

    @property
    def in_dialog(self):
        return self._in_dialog

    def is_text(self, value):
        return (self._text or self._name) == value

    def contains_text(self, value):
        return value in (self._text or self._name)

    def matches_pattern(self, pattern):
        return re.search(pattern, self._text or self._name) is not None

    def has_caption_url(self):
        return _CAPTION_URL.search(self._text or self._name) is not None

    def caption_urls_equal(self, expected):
        return _CAPTION_URL.findall(self._text or self._name) == expected


class _Encoded(_Opaque):
    __slots__ = ('_text', '_spans', '_starts', '_unknown')

    def __init__(self, nodes):
        parts, spans, unknown = ['['], [], []
        offset = 1
        for index, node in enumerate(nodes):
            if index:
                parts.append(', ')
                offset += 2
            start = offset
            parts.append('{"name": ')
            offset += len(parts[-1])
            for field, suffix in ((node._name, ', "text": '), (node._text, '}')):
                part = json.dumps(field, ensure_ascii=False)
                parts.append(part)
                if field is None:
                    unknown.append((offset, offset + len(part)))
                offset += len(part)
                parts.append(suffix)
                offset += len(suffix)
            spans.append((start, offset, node._in_dialog))
        parts.append(']')
        self._text = ''.join(parts)
        self._spans = spans
        self._starts = [start for start, _, _ in spans]
        self._unknown = unknown

    def known(self, start, end):
        # Placeholder nulls are not observations and cannot create a real hit.
        return not any(start < missing_end and end > missing_start
                       for missing_start, missing_end in self._unknown)


class _HitMembership(_Opaque):
    __slots__ = ('_encoded', '_inside', '_outside', '_unknown')

    def __init__(self, encoded):
        self._encoded = encoded
        self._inside = self._outside = self._unknown = False

    def add(self, start, end, *, pattern=None):
        index = bisect_right(self._encoded._starts, start) - 1
        if index >= 0 and pattern is not None:
            node_end = self._encoded._spans[index][1]
            if end > node_end:
                # Bearer's greedy token can consume the JSON list comma or
                # closing bracket. Attribute only if the very same regex also
                # matches at this start within the node's own serialization.
                local = pattern.match(self._encoded._text, start, node_end)
                if local is not None:
                    end = local.end()
        if index < 0 or end > self._encoded._spans[index][1]:
            self._unknown = True
        elif self._encoded._spans[index][2] is None:
            self._unknown = True
        elif self._encoded._spans[index][2]:
            self._inside = True
        else:
            self._outside = True

    def result(self):
        if self._unknown or self._inside == self._outside:
            return None
        return self._inside


class Sample(_Opaque):
    """Opaque private snapshot, with separate whitelist-only decisions."""
    __slots__ = ('_nodes', '_bounds', '_scope_complete', '_content_complete', '_mode')

    def __init__(self, nodes, bounds, scope_complete, content_complete, mode):
        if not scope_complete or not content_complete:
            nodes = tuple(_PanelNode(node._name, node._text, node.rect, node.states, None)
                          for node in nodes)
        self._nodes, self._bounds = nodes, bounds
        self._scope_complete, self._content_complete = scope_complete, content_complete
        self._mode = mode

    @property
    def nodes(self):
        """In-memory only: opaque nodes with name/text/rect/states/in_dialog."""
        return self._nodes

    @property
    def bounds(self):
        """In-memory-only dialog rectangle, or None when discovery is unknown."""
        return self._bounds

    @property
    def all_nodes_in_dialog(self):
        if (not self._scope_complete or not self._content_complete or not self._nodes
                or any(type(node.in_dialog) is not bool for node in self._nodes)):
            return None
        return all(node.in_dialog for node in self._nodes)

    def decide(self, phase, guard, *, panel_check=None, panel_ok=False):
        """Return safeDecision, never nodes or content.

        panel_check(nodes, bounds) -> bool runs only on a complete, privacy-clean
        dialog sample. Without a callback, panel_ok must be the parent's actual
        in-memory panel/host assertion. Neither form can override a gate or scope.
        Callback exceptions/unknown/non-bool answers fail closed without detail.
        """
        if (type(phase) is not str or phase not in SAFE_PHASES
                or type(guard) is not PrivacyGuard
                or (self._mode == 'legacy' and phase != 'diagnose-render-nonzero')):
            raise ObservationError('setup') from None
        if panel_ok is not None and type(panel_ok) is not bool:
            raise ObservationError() from None
        value, shape, rejecting = guard._inspect(
            _Encoded(self._nodes), complete=self._content_complete and self._scope_complete)
        membership = self.all_nodes_in_dialog
        if membership is None:
            rejecting = None
        checked = False
        if (self._mode == 'dialog' and value is False and shape is False
                and membership is True):
            if panel_check is None:
                checked = panel_ok is True
            else:
                try:
                    checked = panel_check(self._nodes, self._bounds) is True
                except Exception:
                    # Private assertions cannot export exception details.
                    checked = False
        return make_decision(
            phase, value_gate_rejected=value, shape_gate_rejected=shape,
            all_nodes_in_dialog=membership, rejecting_nodes_in_dialog=rejecting,
            panel_ok=checked)

    def dialog_projection(self, guard):
        """Diagnostic gate booleans from this SAME legacy sample; always deny.

        Never read again or discard unknown membership to manufacture a clean
        projection. This is not the independently scoped production collector.
        """
        if self._mode != 'legacy' or type(guard) is not PrivacyGuard:
            raise ObservationError('setup') from None
        if self.all_nodes_in_dialog is None:
            return make_decision('diagnose-dialog-only')
        selected = tuple(node for node in self._nodes if node.in_dialog is True)
        if not selected:
            return make_decision('diagnose-dialog-only')
        value, shape, rejecting = guard._inspect(_Encoded(selected), complete=True)
        return make_decision(
            'diagnose-dialog-only', value_gate_rejected=value,
            shape_gate_rejected=shape, all_nodes_in_dialog=True,
            rejecting_nodes_in_dialog=rejecting)


class _Incomplete(Exception):
    pass


def _integer(value):
    if not isinstance(value, int) or isinstance(value, bool):
        raise _Incomplete()
    return int(value)


def _string(value):
    if not isinstance(value, str):
        raise _Incomplete()
    return str(value)


def _sequence(value):
    if not isinstance(value, (tuple, list)):
        raise _Incomplete()
    return value


def _reference(value, bus):
    value = _sequence(value)
    if len(value) != 2:
        raise _Incomplete()
    owner, path = _string(value[0]) or bus, _string(value[1])
    if not owner or not path.startswith('/') or path.endswith('/null'):
        raise _Incomplete()
    return owner, path


def _inside(rect, bounds):
    x, y, width, height = rect
    left, top, right, bottom = bounds
    return (width > 0 and height > 0 and left <= x < x + width <= right
            and top <= y < y + height <= bottom)


@dataclass(frozen=True, repr=False, slots=True)
class _Metadata(_Opaque):
    parent: tuple[str, str] | None
    children: tuple[tuple[str, str], ...]
    role: str
    interfaces: frozenset[str]
    states: int
    rect: tuple[int, int, int, int]

    @property
    def visible(self):
        x, y, width, height = self.rect
        return bool(self.states & _VISIBLE and self.states & _SHOWING
                    and width > 0 and height > 0 and x >= 0 and y >= 0)


@dataclass(frozen=True, repr=False, slots=True)
class _Snapshot(_Opaque):
    root: tuple[str, str]
    nodes: dict

    def in_dialog(self, ref, dialog):
        while ref is not None:
            if ref == dialog:
                return True
            ref = self.nodes[ref].parent
        return False


def _scan(accessibility, pid, root=None):
    """Metadata only, including reciprocal parent/child ancestry validation."""
    if root is None:
        root = _reference(accessibility._root(pid), '')
    pending, discovered, nodes = [(root, None)], {root}, {}
    call = accessibility._call
    while pending:
        ref, parent = pending.pop()
        bus, path = ref
        children = tuple(_reference(child, bus) for child in _sequence(
            call(bus, path, _ACCESSIBLE, 'GetChildren')))
        for child in children:
            if child[0] != root[0] or child in discovered or len(discovered) >= _MAX_NODES:
                raise _Incomplete()
            discovered.add(child)
        if parent is not None and _reference(call(
                bus, path, _PROPERTIES, 'Get', _ACCESSIBLE, 'Parent'), bus) != parent:
            raise _Incomplete()
        role = _string(call(bus, path, _ACCESSIBLE, 'GetRoleName'))
        interfaces = frozenset(_string(value).rsplit('.', 1)[-1]
                               for value in _sequence(call(bus, path, _ACCESSIBLE, 'GetInterfaces')))
        parts = _sequence(call(bus, path, _ACCESSIBLE, 'GetState'))
        if not 1 <= len(parts) <= 2:
            raise _Incomplete()
        states = 0
        for index, part in enumerate(parts):
            part = _integer(part)
            if not 0 <= part < 1 << 32:
                raise _Incomplete()
            states |= part << (32 * index)
        rect = (0, 0, 0, 0)
        if 'Component' in interfaces:
            rect = tuple(_integer(value) for value in _sequence(call(
                bus, path, _COMPONENT, 'GetExtents', accessibility.dbus.UInt32(0))))
            if len(rect) != 4:
                raise _Incomplete()
        nodes[ref] = _Metadata(parent, children, role, interfaces, states, rect)
        pending.extend((child, ref) for child in reversed(children))
    return _Snapshot(root, nodes)


@dataclass(frozen=True, repr=False, slots=True)
class _WindowBaseline(_Opaque):
    owner: tuple[str, str]
    visible: frozenset


@dataclass(frozen=True, repr=False, slots=True)
class _NativeWindow(_Opaque):
    owner: tuple[str, str]
    ref: tuple[str, str]


def _window_refs(accessibility, pid):
    """Only top-level metadata; no window names or descendant content."""
    root = _reference(accessibility._root(pid), '')
    call = accessibility._call
    if _string(call(*root, _ACCESSIBLE, 'GetRoleName')) != 'application':
        raise _Incomplete()
    children = tuple(_reference(child, root[0]) for child in _sequence(call(*root, _ACCESSIBLE, 'GetChildren')))
    if len(children) >= _MAX_NODES or len(set(children)) != len(children):
        raise _Incomplete()
    visible = set()
    for ref in children:
        if ref[0] != root[0] or _reference(call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Parent'), root[0]) != root:
            raise _Incomplete()
        if _string(call(*ref, _ACCESSIBLE, 'GetRoleName')) not in ('frame', 'window', 'dialog'):
            continue
        words = _sequence(call(*ref, _ACCESSIBLE, 'GetState'))
        if not 1 <= len(words) <= 2:
            raise _Incomplete()
        states = 0
        for index, word in enumerate(words):
            value = _integer(word)
            if not 0 <= value < 1 << 32:
                raise _Incomplete()
            states |= value << (32 * index)
        rect = tuple(_integer(value) for value in _sequence(call(*ref, _COMPONENT, 'GetExtents', accessibility.dbus.UInt32(0))))
        if len(rect) != 4:
            raise _Incomplete()
        if states & _VISIBLE and states & _SHOWING and rect[0] >= 0 and rect[1] >= 0 and rect[2] > 0 and rect[3] > 0:
            visible.add(ref)
    return root, frozenset(visible)


def capture_window_baseline(accessibility, pid):
    """Observe visible owned windows immediately before the real panel click."""
    if type(pid) is not int or pid <= 0:
        raise ObservationError('setup') from None
    try:
        owner, visible = _window_refs(accessibility, pid)
        return _WindowBaseline(owner, visible) if visible else None
    except (accessibility.dbus.DBusException, _Incomplete):
        return None


def find_opened_window(accessibility, pid, before):
    if type(before) is not _WindowBaseline:
        raise ObservationError('setup') from None
    try:
        owner, visible = _window_refs(accessibility, pid)
    except (accessibility.dbus.DBusException, _Incomplete):
        return None
    added = visible - before.visible
    if owner != before.owner or len(added) > 1:
        raise ObservationError('setup') from None
    return _NativeWindow(owner, next(iter(added))) if added else None


def _window_current(accessibility, pid, window):
    owner, visible = _window_refs(accessibility, pid)
    return owner == window.owner and window.ref in visible


def _ancestry_current(accessibility, snapshot, ref):
    # Recheck the entire chain immediately before a content read, not merely the
    # node's immediate parent (a whole subtree may have been reparented).
    while ref != snapshot.root:
        parent = snapshot.nodes[ref].parent
        bus, path = ref
        current = _reference(accessibility._call(
            bus, path, _PROPERTIES, 'Get', _ACCESSIBLE, 'Parent'), bus)
        if current != parent:
            return False
        ref = parent
    return True


def _read_content(accessibility, ref, metadata, in_dialog):
    name = text = None
    complete = False
    bus, path = ref
    call = accessibility._call
    try:
        name = _string(call(bus, path, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
        if 'Text' in metadata.interfaces:
            count = _integer(call(bus, path, _PROPERTIES, 'Get', _TEXT, 'CharacterCount'))
            if count < 0:
                raise _Incomplete()
            text = _string(call(bus, path, _TEXT, 'GetText',
                                accessibility.dbus.Int32(0), accessibility.dbus.Int32(count)))
            after = _integer(call(bus, path, _PROPERTIES, 'Get', _TEXT, 'CharacterCount'))
            complete = after == count and len(text) == count
        else:
            text, complete = '', True
    except (accessibility.dbus.DBusException, _Incomplete):
        # Retain any already observed fields so a real hit cannot disappear.
        pass
    return _PanelNode(name, text, metadata.rect, metadata.states, in_dialog), complete


def collect_sample(accessibility, pid, area, *, mode='dialog', native_window=None):
    """Discover/select before content reads, using _Accessibility._root/_call.

    area is (left, top, right, bottom) in screen coordinates. Without an explicit
    native-window anchor, a unique visible dialog inside area is required.
    Native anchors come from metadata around the real panel click; their owner
    is rechecked before every content read. The normal mode scans only that
    owned subtree. Legacy retains its refusing geometry-only diagnostic.

    Missing/ambiguous/incomplete trees, changed ancestry/metadata, or failed reads
    stay unknown. The caller owns private transport setup and all output closure.
    """
    if (type(pid) is not int or pid <= 0 or type(mode) is not str
            or mode not in ('dialog', 'legacy') or type(area) is not tuple
            or len(area) != 4 or any(type(value) is not int for value in area)
            or area[0] >= area[2] or area[1] >= area[3]
            or (native_window is not None and type(native_window) is not _NativeWindow)):
        raise ObservationError('setup') from None
    unknown = Sample((), None, False, False, mode)
    try:
        if native_window is not None and not _window_current(accessibility, pid, native_window):
            return unknown
        scan_root = native_window.ref if native_window is not None and mode == 'dialog' else None
        snapshot = _scan(accessibility, pid, scan_root)
        if native_window is not None:
            dialog = native_window.ref
            if dialog not in snapshot.nodes:
                return unknown
        else:
            dialogs = [ref for ref, node in snapshot.nodes.items()
                       if node.role == 'dialog' and node.visible and _inside(node.rect, area)]
            if len(dialogs) != 1:
                return unknown
            dialog = dialogs[0]
        x, y, width, height = snapshot.nodes[dialog].rect
        bounds = x, y, x + width, y + height
        selected = []
        for ref, node in snapshot.nodes.items():
            in_dialog = snapshot.in_dialog(ref, dialog)
            if node.visible and (in_dialog if mode == 'dialog' else _inside(node.rect, bounds)):
                selected.append((ref, in_dialog))
        contents = [_PanelNode(None, None, snapshot.nodes[ref].rect,
                               snapshot.nodes[ref].states, in_dialog)
                    for ref, in_dialog in selected]
        scope_complete = content_complete = True
        for index, (ref, in_dialog) in enumerate(selected):
            try:
                current = ((native_window is None or _window_current(accessibility, pid, native_window))
                           and _ancestry_current(accessibility, snapshot, ref))
            except (accessibility.dbus.DBusException, _Incomplete):
                current = False
            if not current:
                scope_complete = content_complete = False
                break
            contents[index], complete = _read_content(
                accessibility, ref, snapshot.nodes[ref], in_dialog)
            content_complete = content_complete and complete
        try:
            scope_complete = (scope_complete
                              and (native_window is None or _window_current(accessibility, pid, native_window))
                              and _scan(accessibility, pid, scan_root) == snapshot)
        except (accessibility.dbus.DBusException, _Incomplete):
            scope_complete = False
        return Sample(tuple(contents), bounds, scope_complete, content_complete, mode)
    except (accessibility.dbus.DBusException, _Incomplete):
        return unknown
