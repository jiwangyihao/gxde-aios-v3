"""Private-session GXDE Appearance and XDG Settings providers for the installed desktop test."""
import os
import socket
import sys

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

GXDE = 'com.deepin.daemon.Appearance'
PORTAL = 'org.freedesktop.portal.Desktop'
SETTINGS = 'org.freedesktop.portal.Settings'
GROUP = 'org.freedesktop.appearance'


class Appearance(dbus.service.Object):
    theme = 'gxde-light'

    @dbus.service.method('org.freedesktop.DBus.Properties', in_signature='s', out_signature='a{sv}')
    def GetAll(self, interface):
        return {'GtkTheme': dbus.String(self.theme)} if interface == GXDE else {}

    @dbus.service.signal(GXDE, signature='ss')
    def Changed(self, name, value):
        pass


class Settings(dbus.service.Object):
    scheme = 0  # The portal has no preference; the native desktop may still have one.

    @dbus.service.method(SETTINGS, in_signature='ss', out_signature='v')
    def ReadOne(self, namespace, key):
        if (namespace, key) == (GROUP, 'color-scheme'):
            return dbus.UInt32(self.scheme)
        raise dbus.exceptions.DBusException('No such test setting', name='org.freedesktop.portal.Error.NotFound')

    @dbus.service.signal(SETTINGS, signature='ssv')
    def SettingChanged(self, namespace, key, value):
        pass


def main():
    if (os.readlink('/proc/self/ns/net') == os.environ['MASCOT_PARENT_NET']
            or {name for _, name in socket.if_nameindex()} != {'lo'}
            or not os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith(os.environ['MASCOT_PRIVATE_BUS'])):
        raise RuntimeError('Refusing a non-private theme bus')
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    if bus.name_has_owner(GXDE) or bus.name_has_owner(PORTAL):
        raise RuntimeError('Refusing to replace an existing theme service')
    appearance = Appearance(dbus.service.BusName(GXDE, bus=bus, do_not_queue=True), '/com/deepin/daemon/Appearance')
    settings = Settings(dbus.service.BusName(PORTAL, bus=bus, do_not_queue=True), '/org/freedesktop/portal/desktop')
    loop = GLib.MainLoop()

    def apply(channel, condition):
        line = sys.stdin.readline()
        if not line:
            loop.quit()
            return False
        source, value = line.strip().split()
        if source == 'gxde' and value in ('light', 'dark'):
            appearance.theme = 'gxde-' + value
            appearance.Changed('gtk', appearance.theme)
        elif source == 'portal' and value in ('light', 'dark', 'unset'):
            settings.scheme = {'dark': 1, 'light': 2, 'unset': 0}[value]
            settings.SettingChanged(GROUP, 'color-scheme', dbus.UInt32(settings.scheme))
        else:
            raise ValueError(line)
        bus.flush()
        print(line.strip(), flush=True)
        return True

    GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP, apply)
    print('ready', flush=True)
    loop.run()


if __name__ == '__main__':
    main()
