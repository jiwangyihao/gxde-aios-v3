#!/usr/bin/env python3
"""Test-owned, clickable retained history on an attested private notification bus.

No action/close/owner-control RPCs are exported. Only ordinary pointer releases
in the visible Qt Widgets window can deliver delayed callbacks or replace the owner.
Old connections stay alive after ReleaseName so their unique senders are real.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess as sp

import dbus
import dbus.lowlevel
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

SERVICE = 'org.freedesktop.Notifications'
PATH = '/org/freedesktop/Notifications'


class Owner(dbus.service.Object):
    def __init__(self, frontend):
        self.frontend = frontend
        self.bus = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        self.unique = str(self.bus.get_unique_name())
        self.retired = False
        self.next_id = 1
        super().__init__(self.bus, PATH)
        assert self.bus.request_name(SERVICE, dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER

    @dbus.service.method(SERVICE, in_signature='', out_signature='as')
    def GetCapabilities(self):
        return ['actions', 'body']

    @dbus.service.method(SERVICE, in_signature='', out_signature='ssss')
    def GetServerInformation(self):
        return ('W1 TEST-OWNED retained history', 'GXDE isolated test', '1', '1.2')

    @dbus.service.method(SERVICE, in_signature='susssasa{sv}i', out_signature='u', sender_keyword='sender')
    def Notify(self, app, replaces, icon, title, body, actions, hints, timeout, sender=None):
        assert not self.retired and int(replaces) == 0 and len(actions) == 2
        ident = self.next_id
        self.next_id += 1
        entry = dict(key=str(len(self.frontend.entries)), owner=self.unique, id=ident,
                     sender=str(sender), title=str(title), body=str(body), actions=list(map(str, actions)), closed=False)
        self.frontend.entries.append(entry)
        encoded = base64.b64encode(str(title).encode()).decode()
        self.frontend.show(f'add {entry["key"]} {self.unique} {ident} {encoded}')
        self.frontend.save()
        return dbus.UInt32(ident)

    @dbus.service.method(SERVICE, in_signature='u', out_signature='')
    def CloseNotification(self, ident):
        entry = next((row for row in self.frontend.entries if row['owner'] == self.unique and row['id'] == int(ident)), None)
        if entry is not None:
            self.close_entry(entry, 3, 'native-CloseNotification')

    def emit_from_entry(self, entry, member, value, source):
        message = dbus.lowlevel.SignalMessage(PATH, SERVICE, member)
        message.set_destination(entry['sender'])
        message.append(dbus.UInt32(entry['id']), value,
                       signature='us' if member == 'ActionInvoked' else 'uu')
        serial = self.bus.send_message(message)
        self.bus.flush()
        self.frontend.events.append(dict(member=member, owner=self.unique, id=entry['id'],
                                         destination=entry['sender'], serial=int(serial), source=source,
                                         value=str(value) if member == 'ActionInvoked' else int(value)))
        self.frontend.save()

    def close_entry(self, entry, reason, source):
        if not entry['closed']:
            entry['closed'] = True
            self.emit_from_entry(entry, 'NotificationClosed', dbus.UInt32(reason), source)
            self.frontend.show('retained ' + entry['key'])

    def clicked(self, entry, kind):
        if kind == 'close':
            self.close_entry(entry, 2, 'visible-history-close-button')
        else:
            self.emit_from_entry(entry, 'ActionInvoked', entry['actions'][0], 'visible-history-open-button')
            if not self.retired:
                self.close_entry(entry, 2, 'visible-history-open-button')


class History:
    def __init__(self, state, window_executable):
        self.state = state
        self.entries, self.events, self.controls, self.owners = [], [], {}, []
        self.fault = None
        self.window_id = None
        self.qt_version = None
        self.buffer = b''
        self.loop = GLib.MainLoop()
        self.window = sp.Popen([window_executable], stdin=sp.PIPE, stdout=sp.PIPE,
                               env=dict(os.environ, QT_QPA_PLATFORM='xcb', QT_SCALE_FACTOR='1'))
        GLib.io_add_watch(self.window.stdout.fileno(), GLib.IO_IN | GLib.IO_HUP, self.read_window)
        self.owners.append(Owner(self))
        self.save()

    def show(self, command):
        self.window.stdin.write((command + '\n').encode())
        self.window.stdin.flush()

    def save(self):
        value = dict(kind='test-owned-clickable-history', stockDunst=False, pid=os.getpid(),
                     windowPid=self.window.pid, qtVersion=self.qt_version, xid=self.window_id, controls=self.controls,
                     owners=[dict(unique=owner.unique, retired=owner.retired) for owner in self.owners],
                     entries=self.entries, events=self.events, fault=self.fault)
        temporary = self.state.with_suffix('.tmp')
        temporary.write_text(json.dumps(value))
        temporary.replace(self.state)

    def read_window(self, fd, condition):
        try:
            data = os.read(fd, 4096)
            if not data:
                raise RuntimeError('owned history window exited')
            self.buffer += data
            while b'\n' in self.buffer:
                line, self.buffer = self.buffer.split(b'\n', 1)
                parts = line.decode().split()
                if parts[0] == 'ready':
                    _, xid, self.qt_version = parts
                    self.window_id = int(xid, 0)
                elif parts[0] == 'control':
                    _, kind, key, xid, x, y, w, h = parts
                    self.controls[kind + ':' + key] = dict(xid=int(xid, 0), rect=list(map(int, (x, y, w, h))))
                elif parts[:2] == ['click', 'retire']:
                    owner = self.owners[-1]
                    assert not owner.retired
                    assert owner.bus.release_name(SERVICE) == dbus.bus.RELEASE_NAME_REPLY_RELEASED
                    owner.retired = True
                    self.show('retired')
                    for entry in self.entries:
                        if entry['owner'] == owner.unique:
                            self.show('retained ' + entry['key'])
                elif parts[:2] == ['click', 'replace']:
                    assert self.owners[-1].retired and len(self.owners) == 1
                    self.owners.append(Owner(self))
                elif parts[0] == 'click' and parts[1] in ('action', 'close'):
                    entry = next(row for row in self.entries if row['key'] == parts[2])
                    owner = next(owner for owner in self.owners if owner.unique == entry['owner'])
                    owner.clicked(entry, parts[1])
                else:
                    raise RuntimeError('unexpected owned window event')
                self.save()
            return True
        except Exception as error:
            self.fault = type(error).__name__
            self.save()
            self.loop.quit()
            return False

    def run(self):
        try:
            self.loop.run()
            assert self.fault is None, self.fault
        finally:
            for owner in self.owners:
                owner.bus.close()
            self.window.terminate()
            self.window.wait(timeout=3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--window', type=Path, required=True)
    args = parser.parse_args()
    root = Path('/tmp/g')
    assert Path.cwd() == root and not root.stat().st_mode & 0o077
    assert all(os.readlink('/proc/self/ns/' + key) != os.environ['W1_OUTER_' + key.upper()] for key in ('net', 'mnt'))
    assert os.environ['DBUS_SESSION_BUS_ADDRESS'] and os.environ['DISPLAY']
    assert args.state.parent == root
    DBusGMainLoop(set_as_default=True)
    History(args.state, args.window.resolve(strict=True)).run()


if __name__ == '__main__':
    main()
