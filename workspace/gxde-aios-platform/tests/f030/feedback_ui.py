"""Use only the installed Portal's public accessibility tree in the private F030 session."""
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

from contrast_scene import Windows, CHECKED
from scene import COMPONENT, FOCUSED
from sandbox import socket_identity, process_identity
from scenarios import require, until

APP = '/install/bin/gxde-aios-desktop'
MESSAGES = {
    'reject': 'The target app did not accept this drop.',
    'cancel': 'Window selection was cancelled.',
    'unconfirmed': 'Delivery was not confirmed. Check the target app.',
}


def access_bus(sb):
    # Same authentication/permissions as this test's admitted session bus;
    # separate socket, no registry from the host, no changes to the compositor bus.
    socket = Path('/run/f030/access.bus')
    require(not socket.exists(), 'pre-existing accessibility socket')
    address = 'unix:path=' + str(socket)
    daemon = '/usr/bin/dbus-daemon'
    proc = sb.spawn('access', [daemon, '--nofork', '--nopidfile', '--nosyslog',
                              '--config-file=/evidence/bus.conf', '--address=' + address], sb.env)
    sb.until(socket.exists, 'private access bus not ready')
    sb.identity['access'] = socket_identity(str(socket), proc, daemon)
    os.environ['AT_SPI_BUS_ADDRESS'] = address
    def keyboard_present():
        info = subprocess.check_output(['/lab/usr/bin/wayland-info'], env=sb.env,
                                       stderr=subprocess.DEVNULL, timeout=4).decode()
        seats = [s for s in re.split(r"(?m)^(?=interface: ')", info) if s.startswith("interface: 'wl_seat'")]
        require(len(seats) == 1, 'ambiguous private seat')
        caps = re.search(r'(?m)^\s*capabilities:\s*([^\n]*)', seats[0])
        return bool(caps and 'keyboard' in caps[1].split())
    if not keyboard_present():
        # Keep the isolated seat's keyboard alive; this child emits no key presses.
        sb.spawn('idle-keyboard', ['/lab/usr/bin/wtype', '-s', '90000'], sb.env)
        sb.until(keyboard_present, 'no keyboard on the private seat')
    return dict(AT_SPI_BUS_ADDRESS=address, QT_ACCESSIBILITY='1', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',
                LANG='en_US.UTF-8', LC_ALL='en_US.UTF-8', LANGUAGE='en_US')


class Panel:
    def __init__(self, process):
        identity = process_identity(process.pid, APP)
        def owned():
            require(process.poll() is None and process_identity(process.pid, APP) == identity,
                    'installed primary changed while observing controls')
        self.windows = Windows(None, SimpleNamespace(process=process, owned=owned))

    def frame(self):
        return until(lambda: self.windows.locate('Portal'), 'owned visible Portal missing', seconds=6)

    def cancel(self):
        item = self.windows.action(self.frame(), 'Cancel window selection', 'press')
        return {'name': item.name, 'enabled': item.enabled, 'visible': item.visible, 'action': 'press'}

    def read_and_operate(self, kind, native_window):
        frame = self.frame()
        message = MESSAGES[kind]
        ui = self.windows
        label = until(lambda: ui.control(frame, message), 'missing installed outcome: '+kind, seconds=6)
        require(all(not ui.control(frame, other) for other in MESSAGES.values() if other != message),
                'conflicting outcomes in the same window')
        name = 'Pin the Portal panel'
        pin = until(lambda: ui.control(frame, name), 'manual pin control missing')
        require(not (pin.states & CHECKED), 'new manual panel already pinned')
        ctl = '/lab/usr/bin/wlrctl'
        selector = [ctl, 'toplevel', 'find', 'app_id:' + native_window['appId'],
                    'title:' + native_window['title'], 'state:active']
        def manual_active():
            ui.desktop.owned()
            return subprocess.run(selector, stdout=subprocess.DEVNULL, timeout=3).returncode == 0
        until(manual_active, 'manual Portal is not the active native window')
        require(ui.call(pin.bus, pin.path, COMPONENT, 'GrabFocus'), 'manual pin refused keyboard focus')
        until(lambda: ui.node(pin.bus, pin.path).states & FOCUSED, 'manual pin did not gain focus')
        require(manual_active(), 'manual Portal lost focus before Space')
        subprocess.run([ctl, 'keyboard', 'type', ' '], stdin=subprocess.DEVNULL, check=True, timeout=3)
        until(lambda: (q := ui.control(frame, name)) and q.states & CHECKED, 'manual control did not take effect')
        return {'label':label.name, 'showing':label.visible, 'rect':label.rect, 'control':name,
                'input':'Space', 'focusedBeforeInput':True, 'checkedBefore':False, 'checkedAfter':True}

    def close(self):
        self.windows.close()
