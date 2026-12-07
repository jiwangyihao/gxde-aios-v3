"""Operate only the installed helper's named permission controls on our private AT-SPI bus."""
import os
import time
from pathlib import Path

import gi
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi, Gio, GLib

IFACE = 'org.a11y.atspi.'
ACCESS = IFACE + 'Accessible'
PROPS = 'org.freedesktop.DBus.Properties'
ROOT = '/org/a11y/atspi/accessible/root'
ALLOWING = 'Desktop access may be requested. This is not permission to access any window.'
STOPPED = 'Desktop access is stopped. Existing permissions cannot be restored.'
QUESTION = 'Allow new requests for desktop access? Old sessions stay stopped. Each new window needs a fresh local grant.'
CENTER = 'GXDE desktop access safety'
GRANT = 'GXDE · Local desktop permission'


def invoke(bus, dest, path, iface, method, signature=None, args=()):
    params = GLib.Variant(signature, args) if signature else None
    return bus.call_sync(dest, path, iface, method, params, None, Gio.DBusCallFlags.NONE, 1600, None).unpack()


def wait_for(check, label, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(.04)
    raise RuntimeError(label)


class Controls:
    def __init__(self, helper):
        self.helper = Path(helper)
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        address, = invoke(session, 'org.a11y.Bus', '/org/a11y/bus', 'org.a11y.Bus', 'GetAddress')
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.bus = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)

    def rows(self, pid):
        assert Path('/proc', str(pid), 'exe').samefile(self.helper), 'unowned permission window'
        roots, = invoke(self.bus, 'org.a11y.atspi.Registry', ROOT, ACCESS, 'GetChildren')
        rows = []
        for owner, path in roots:
            try:
                owner_pid, = invoke(self.bus, 'org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'GetConnectionUnixProcessID', '(s)', (owner,))
            except GLib.Error as exc:
                if 'NameHasNoOwner' in exc.message: continue
                raise
            if owner_pid != pid: continue
            pending = [path]; seen = set()
            while pending:
                obj = pending.pop()
                if obj in seen: continue
                seen.add(obj); assert len(seen) < 120, 'unexpectedly large helper UI'
                try:
                    name, = invoke(self.bus, owner, obj, PROPS, 'Get', '(ss)', (ACCESS, 'Name'))
                    states, = invoke(self.bus, owner, obj, ACCESS, 'GetState')
                    children, = invoke(self.bus, owner, obj, ACCESS, 'GetChildren')
                except GLib.Error as exc:
                    if any(key in exc.message for key in ('UnknownObject', 'UnknownMethod', 'UnknownInterface')): continue
                    raise
                pending.extend(p for dest,p in children if dest == owner)
                def flag(value): return bool(states[int(value)//32] & (1 << (int(value)%32)))
                if flag(Atspi.StateType.SHOWING): rows.append((name.replace('&',''), flag(Atspi.StateType.ENABLED), owner, obj))
        return rows

    def select(self, pid, expected, button=None, enabled=True):
        def current():
            rows = self.rows(pid)
            if not all(any(match(row[0]) for row in rows) for match in expected): return None
            if button is None: return True
            choices = [r for r in rows if r[0] == button and r[1] == enabled]
            if len(choices) > 1: raise RuntimeError('ambiguous owned permission control')
            return choices[0] if choices else None
        return wait_for(current, 'owned UI not observable: ' + (button or 'status'))

    def button(self, pid, expected, name):
        _, _, owner, obj = self.select(pid, expected, name)
        actions, = invoke(self.bus, owner, obj, IFACE+'Action', 'GetActions')
        indexes = [i for i,a in enumerate(actions) if a[0].lower() in ('press','click')]
        assert len(indexes) == 1, 'no unique press action on identified button'
        done, = invoke(self.bus, owner, obj, IFACE+'Action', 'DoAction', '(i)', (indexes[0],))
        assert done, 'owned button refused its action'

    def status(self, pid, text, reset_enabled):
        self.select(pid, [lambda s:s == CENTER, lambda s:s == text], 'Reset stopped access…', reset_enabled)

    def answer(self, pid, yes):
        def details(text):
            lines = text.splitlines()
            return ('Allow read-only access for up to 90.0 seconds?' in lines and 'Window: W5 observation window' in lines and
                    'Route: atspi' in lines and 'Control requires separate confirmation for each input.' in lines)
        self.button(pid, [lambda s:s == GRANT, details], 'Yes' if yes else 'No')

    def stop(self, pid):
        self.button(pid, [lambda s:s == CENTER, lambda s:s == ALLOWING], 'Stop desktop access')
        self.status(pid, STOPPED, True)

    def reset(self, pid, yes):
        self.button(pid, [lambda s:s == CENTER, lambda s:s == STOPPED], 'Reset stopped access…')
        self.button(pid, [lambda s:s == QUESTION], 'Yes' if yes else 'No')
        # A button's accessible action may return before Qt dispatches its click.
        # In particular, the stopped label behind the No dialog is already true.
        wait_for(lambda: all(r[0] != QUESTION for r in self.rows(pid)), 'reset confirmation did not close')
        self.status(pid, ALLOWING if yes else STOPPED, not yes)
