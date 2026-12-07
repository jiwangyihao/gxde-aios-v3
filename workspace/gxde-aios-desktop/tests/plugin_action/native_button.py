"""Capture and operate one actual Qt accessibility action on the private X11 bus."""
from dataclasses import dataclass

from attachments.desktop import _ACCESSIBLE
from attachments.verify import require


_ACTION = 'org.a11y.atspi.Action'
_RETIRED = {'org.freedesktop.DBus.Error.UnknownObject', 'org.freedesktop.DBus.Error.UnknownInterface',
            'org.a11y.atspi.Error.InvalidObject'}


@dataclass(frozen=True)
class ButtonPress:
    bus: str
    path: str
    index: int

    @classmethod
    def capture(cls, ui, node):
        """Match the visible button in the real window by role, label AND screen rectangle."""
        access = ui.accessibility
        root = access._root(ui.main.pid)
        require(root is not None, 'No accessibility root for the owned Qt process')
        pending, seen, found = [root], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith('/null'):
                continue
            seen.add((bus, path))
            require(len(seen) <= 2500, 'Unexpectedly large Qt accessibility tree')
            require(bus == root[0], 'Action target escaped the owned Qt application')
            children = access._call(bus, path, _ACCESSIBLE, 'GetChildren')
            pending.extend((str(b) or bus, str(p)) for b, p in children)
            name = access._call(bus, path, 'org.freedesktop.DBus.Properties', 'Get', _ACCESSIBLE, 'Name')
            if name != node.name or access._call(bus, path, _ACCESSIBLE, 'GetRoleName') != 'push button':
                continue
            rect = access._call(bus, path, 'org.a11y.atspi.Component', 'GetExtents', access.dbus.UInt32(0))
            if tuple(rect) != tuple(node.rect):
                continue
            actions = access._call(bus, path, _ACTION, 'GetActions')
            for index, (action, *_) in enumerate(actions):
                if str(action).casefold() == 'press':
                    found.append(cls(bus, path, index))
        require(len(found) == 1, 'Expected exactly one advertised Press on the displayed pin button')
        return found[0]

    def invoke(self, access, *, retired=False):
        # Never rediscover by name here: the new session deliberately has an identical button.
        try:
            accepted = access._call(self.bus, self.path, _ACTION, 'DoAction', access.dbus.Int32(self.index))
        except access.dbus.DBusException as exc:
            if not retired or exc.get_dbus_name() not in _RETIRED:
                raise
            return exc.get_dbus_name()
        require(bool(accepted) != retired, 'Unexpected acceptance from the captured native Press action')
        return 'accepted' if accepted else 'declined'
