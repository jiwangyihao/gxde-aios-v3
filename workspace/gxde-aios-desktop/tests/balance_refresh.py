"""Balance-only refresh: bound-window metadata, guarded native action, no body reads."""
from dataclasses import dataclass

from balance_observation import (
    ObservationError, _Opaque, _Incomplete, _NativeWindow, _scan,
    _window_current, _ancestry_current, _integer, _string,
    _ACCESSIBLE, _PROPERTIES, _TEXT,
)

_ACTION = 'org.a11y.atspi.Action'
_LABEL = 'Refresh extension'
_ENABLED, _SENSITIVE = 1 << 8, 1 << 24
_REASONS = frozenset(('window', 'ambiguous', 'stale', 'unavailable', 'body-read', 'action'))


class RefreshRefused(ObservationError):
    def __init__(self, reason):
        if reason not in _REASONS:
            reason = 'unavailable'
        super().__init__('setup')
        self.reason = reason


@dataclass(frozen=True, repr=False, slots=True)
class _Target(_Opaque):
    window: object
    snapshot: object
    ref: tuple[str, str]
    action: int


def _operable(node):
    return (node is not None and node.visible and node.role == 'push button'
            and 'Action' in node.interfaces and node.states & _ENABLED and node.states & _SENSITIVE)


def _press_action(access, ref):
    count = _integer(access._call(*ref, _PROPERTIES, 'Get', _ACTION, 'NActions'))
    if not 0 <= count <= 16:
        raise RefreshRefused('action')
    matches = [index for index in range(count)
               if _string(access._call(*ref, _ACTION, 'GetName', access.dbus.Int32(index))).casefold()
               in ('press', 'click')]
    if len(matches) != 1:
        raise RefreshRefused('action')
    return matches[0]


class RefreshWitness(_Opaque):
    """Instance-local guard; never delegates GetText or an out-of-panel name read."""
    def __init__(self, access, pid, window):
        if type(pid) is not int or pid <= 0 or type(window) is not _NativeWindow:
            raise RefreshRefused('window')
        self.access, self.pid, self.window = access, pid, window
        self.original = None
        self.snapshot = None
        self.approved = None
        self.text_gets = self.outside_text_gets = self.body_attempts = self.outside_names = self.actions = 0

    def __enter__(self):
        self.original = self.access._call
        self.access._call = self._call
        return self

    def __exit__(self, *_):
        self.access._call = self.original
        self.approved = None

    def scan(self):
        if not _window_current(self.access, self.pid, self.window):
            raise RefreshRefused('window')
        self.snapshot = _scan(self.access, self.pid, self.window.ref)
        return self.snapshot

    def _inside(self, ref):
        return (self.snapshot is not None and ref in self.snapshot.nodes
                and _window_current(self.access, self.pid, self.window)
                and _ancestry_current(self.access, self.snapshot, ref))

    def _call(self, bus, path, interface, method, *args):
        ref = bus, path
        text = interface == _TEXT and method == 'GetText'
        count = interface == _PROPERTIES and method == 'Get' and args == (_TEXT, 'CharacterCount')
        name = interface == _PROPERTIES and method == 'Get' and args == (_ACCESSIBLE, 'Name')
        if text or count:
            self.body_attempts += 1
            if text:
                self.text_gets += 1
                if not self._inside(ref):
                    self.outside_text_gets += 1
            raise RefreshRefused('body-read')
        if name:
            if not self._inside(ref):
                self.outside_names += 1
                raise RefreshRefused('body-read')
            node = self.snapshot.nodes[ref]
            if node.role != 'push button' or 'Action' not in node.interfaces:
                self.body_attempts += 1
                raise RefreshRefused('body-read')
        if interface == _ACTION and method == 'DoAction':
            target = self.approved
            if target is None or ref != target.ref or len(args) != 1 or _integer(args[0]) != target.action:
                raise RefreshRefused('action')
            _validate_target(self, target)
            self.actions += 1
        return self.original(bus, path, interface, method, *args)

    def require_clean(self, actions):
        if (self.text_gets or self.outside_text_gets or self.body_attempts or self.outside_names
                or self.actions != actions):
            raise RefreshRefused('body-read')


def locate_refresh(witness):
    """Return one operable panel button, or None while it is not ready. Never fall back."""
    try:
        snapshot = witness.scan()
        matches = []
        for ref, node in snapshot.nodes.items():
            if not _operable(node):
                continue
            if not _window_current(witness.access, witness.pid, witness.window) or not _ancestry_current(witness.access, snapshot, ref):
                raise RefreshRefused('stale')
            name = _string(witness.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
            if name == _LABEL:
                matches.append(_Target(witness.window, snapshot, ref, _press_action(witness.access, ref)))
        if len(matches) > 1:
            raise RefreshRefused('ambiguous')
        return matches[0] if matches else None
    except (witness.access.dbus.DBusException, _Incomplete):
        raise RefreshRefused('unavailable') from None


def _validate_target(witness, target):
    if target.window is not witness.window:
        raise RefreshRefused('window')
    if (not _window_current(witness.access, witness.pid, witness.window)
            or not _ancestry_current(witness.access, target.snapshot, target.ref)):
        raise RefreshRefused('stale')
    current = witness.scan()
    node, expected = current.nodes.get(target.ref), target.snapshot.nodes[target.ref]
    if not _operable(node) or node.parent != expected.parent or node.rect != expected.rect:
        raise RefreshRefused('stale')
    if (_string(witness.access._call(*target.ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name')) != _LABEL
            or _press_action(witness.access, target.ref) != target.action):
        raise RefreshRefused('stale')
    if not _ancestry_current(witness.access, current, target.ref):
        raise RefreshRefused('stale')
    final = witness.scan().nodes.get(target.ref)
    if (not _operable(final) or final.parent != expected.parent or final.rect != expected.rect
            or not _ancestry_current(witness.access, target.snapshot, target.ref)):
        raise RefreshRefused('stale')


def activate_refresh(witness, target):
    if type(target) is not _Target:
        raise RefreshRefused('stale')
    witness.approved = target
    try:
        accepted = witness.access._call(*target.ref, _ACTION, 'DoAction', witness.access.dbus.Int32(target.action))
        if not isinstance(accepted, (bool, int)) or accepted != 1:
            raise RefreshRefused('action')
    except (witness.access.dbus.DBusException, _Incomplete):
        raise RefreshRefused('unavailable') from None
    finally:
        witness.approved = None
