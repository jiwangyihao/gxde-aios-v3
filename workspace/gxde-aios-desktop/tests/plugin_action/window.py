#!/usr/bin/env python3
"""Prove one real Workspace pin action in an isolated native desktop.

Usage: /usr/bin/python3 -B tests/plugin_action/window.py --app ELF --runtime RUNTIME --artifacts DIRECTORY
Optional --qt-prefix PREFIX supplies an installed Qt's lib/, plugins/ and qml/.
--stale exercises real disable/drop/recovery and committed pin with lost acknowledgement.
--session-switch exercises two real session panels; only the current native button may change the registry.
No builds, replacement services, HTTP clients, direct panel calls or inherited desktop are used.
"""
from contextlib import ExitStack
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require
from distribution_x11 import (digest, enable_workspace, inside, private_directory,
                              records, scrub, stop_desktop, stop_host, visible_window, window_area, write_json)

PACKAGE = 'gxde-plugin-workspace'
PANEL = 'session-pin'
TITLE = '会话置顶'
VIEW_PATH = '/dsh-go/v1/views/' + PACKAGE + '/' + PANEL
INVOKE_PATH = '/dsh-go/v1/invoke'
NAMESPACES = ('net', 'mnt', 'pid')
UNKNOWN = '扩展操作结果待确认。请在扩展面板中刷新并核对，再决定是否重试。'
CONTRIBUTIONS_PATH = '/dsh-go/v1/contributions'
FOCUSED = 1 << 12  # AT-SPI STATE_FOCUSED; read-only focus witness, never an accessibility action.
ACTION_COUNTERS = ('originalActionCount', 'successfulActionResponses', 'pinTransitions')
READY_KEYS = {'launchUrl', 'sessionId', 'sessionTitle', 'controlSessionId', 'controlTitle'}
ROOT = Path('/work')


def clock():
    return {'at': time.time_ns() // 1_000_000, 'monotonicNs': time.monotonic_ns()}


def load(path):
    return json.loads(path.read_bytes())


def normalized_ip(value):
    address = ipaddress.ip_address(value)
    return getattr(address, 'ipv4_mapped', None) or address


def sanitized(text, ready):
    text = scrub(text, ready if ready else {'launchUrl': 'http://127.0.0.1/'})
    for key in ('sessionId', 'controlSessionId'):
        if ready.get(key):
            text = text.replace(ready[key], '[session omitted]')
    return text


def save_host_log(source, destination, ready):
    if source.exists():
        with source.open(encoding='utf-8', errors='replace') as incoming, destination.open('w', encoding='utf-8') as outgoing:
            for row in incoming:
                outgoing.write(sanitized(row, ready))


def launch_native(ui, ready, result):
    # Keep the existing physical-input helper, but also redact generated session IDs.
    ui.env.update({key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME',
                  'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
    ui.home = Path(ui.env['HOME'])
    ui.main = sp.Popen([str(ui.app), '--chat'], env=dict(ui.env, GXDE_DSH_LAUNCH_URL=ready['launchUrl']),
                       cwd=ui.work, stdout=sp.PIPE, stderr=sp.STDOUT)
    errors = []

    def save_output():
        try:
            with (ui.artifacts / 'desktop.log').open('w', encoding='utf-8') as output:
                for raw in ui.main.stdout:
                    output.write(sanitized(raw.decode('utf-8', errors='replace'), ready))
        except Exception as error:
            errors.append(type(error).__name__)

    reader = threading.Thread(target=save_output, name='private-native-output', daemon=True)
    reader.start()
    result['desktop'] = {'pid': ui.main.pid, 'mode': '--chat', 'executableSha256': digest(ui.app)}
    return reader, errors


def namespace_proof():
    require(Path.cwd() == ROOT and os.environ['HOME'] == os.environ['M9_TEST_HOME'],
            'Private working directory and profile are required')
    require(not any(key in os.environ for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'AT_SPI_BUS_ADDRESS')),
            'Refusing inherited display or accessibility credentials')
    namespaces = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
    require(all(namespaces[name] != os.environ['PLUGIN_ACTION_OUTER_' + name.upper()] for name in NAMESPACES),
            'Private network, mount and PID namespaces are required')
    require(os.readlink('/proc/1/ns/pid') == namespaces['pid'], 'Private procfs is required')
    links = json.loads(_run('ip', '-j', 'link', 'show'))
    require(len(links) == 1 and links[0]['ifname'] == 'lo' and 'UP' in links[0]['flags'],
            'Only the private enabled loopback network may exist')
    require(not Path('/run/user').exists() and not Path('/root/.ssh').exists(),
            'Personal sessions and credentials must not be mounted')
    return {'namespaces': namespaces, 'network': 'loopback-only', 'root': 'minimal-bubblewrap-mounts',
            'home': 'fresh-private-tmpfs', 'inheritedEnvironment': False, 'personalDisplayAccess': False}


class SocketWitness:
    """Observe kernel-owned TCP sockets only; never open a product connection."""

    def __init__(self, pid, port, artifacts):
        self.pid, self.port, self.artifacts = pid, port, artifacts
        self.samples, self.errors = {}, []
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.collect, name='native-socket-witness', daemon=True)
        self.thread.start()

    @staticmethod
    def endpoint(value, family):
        address, port = value.split(':')
        raw = bytes.fromhex(address)
        # /proc/net/tcp{,6} prints native-endian 32-bit words.
        if sys.byteorder == 'little':
            raw = b''.join(raw[index:index + 4][::-1] for index in range(0, len(raw), 4))
        return socket.inet_ntop(family, raw), int(port, 16)

    def sample(self):
        owned = set()
        for fd in (Path('/proc') / str(self.pid) / 'fd').iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue  # A socket may close between the directory and link reads.
            match = re.fullmatch(r'socket:\[(\d+)\]', target)
            if match:
                owned.add(match[1])
        observed = clock()
        for name, family in (('tcp', socket.AF_INET), ('tcp6', socket.AF_INET6)):
            path = Path('/proc') / str(self.pid) / 'net' / name
            for row in path.read_text(encoding='ascii').splitlines()[1:]:
                fields = row.split()
                if fields[9] not in owned or fields[3] != '01':
                    continue
                local, local_port = self.endpoint(fields[1], family)
                remote, remote_port = self.endpoint(fields[2], family)
                if remote_port != self.port:
                    continue
                address = ipaddress.ip_address(remote)
                require(address.is_loopback or (getattr(address, 'ipv4_mapped', None) and address.ipv4_mapped.is_loopback),
                        'Native host socket escaped loopback')
                key = (fields[9], local, local_port, remote, remote_port)
                with self.lock:
                    sample = self.samples.setdefault(key, {
                        'pid': self.pid, 'inode': fields[9], 'localAddress': local, 'localPort': local_port,
                        'remoteAddress': remote, 'remotePort': remote_port,
                        'first': observed, 'last': observed, 'observations': 0,
                    })
                    sample['last'] = observed
                    sample['observations'] += 1

    def collect(self):
        try:
            while not self.done.is_set():
                self.sample()
                self.done.wait(.02)
        except Exception as error:
            self.errors.append(type(error).__name__)

    def snapshot(self):
        with self.lock:
            return [dict(sample) for sample in self.samples.values()]

    def close(self):
        self.done.set()
        self.thread.join(timeout=3)
        write_json(self.artifacts / 'native-sockets.json', {
            'schemaVersion': 1, 'source': 'read-only /proc/<native-pid>/fd + net/tcp{,6}',
            'pid': self.pid, 'hostPort': self.port, 'sampleIntervalMs': 20,
            'finished': not self.thread.is_alive(), 'errors': self.errors, 'sockets': self.snapshot(),
        })


def owned_window(ui):
    def lookup():
        found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid), '--name', '.'],
                       stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, timeout=3)
        windows = [window for window in found.stdout.split()
                   if '_NET_WM_WINDOW_TYPE_NORMAL' in _run('xprop', '-id', window, '_NET_WM_WINDOW_TYPE')]
        require(len(windows) <= 1, 'Ambiguous native main window')
        return windows[0] if windows else None
    xid = ui.wait('owned native main window', lookup)
    require(int(_run('xdotool', 'getwindowpid', xid)) == ui.main.pid, 'Main window is not owned by the native actor')
    _run('xdotool', 'windowsize', '--sync', xid, 1450, 920,
         'windowmove', '--sync', xid, 12, 25, 'windowraise', xid, 'windowfocus', '--sync', xid)
    return xid



def button(ui, name, area):
    def lookup():
        found = [node for node in ui.accessibility.nodes(ui.main.pid, role='push button')
                 if node.visible and node.enabled and node.name == name and inside(node.rect, area)]
        require(len(found) <= 1, 'Ambiguous native button: ' + name)
        return found[0] if found else None
    return ui.wait('native button: ' + name, lookup)


def physical_click(ui, node, area, xid):
    require(node.visible and node.enabled and inside(node.rect, area), 'Click target must be visible inside the owned app')
    require(int(_run('xdotool', 'getwindowpid', xid)) == ui.main.pid, 'Click window changed ownership')
    x, y, width, height = node.rect
    point = (x + width // 2, y + height // 2)
    _run('xdotool', 'mousemove', '--sync', *point)
    pointer = dict(row.split('=', 1) for row in _run('xdotool', 'getmouselocation', '--shell').splitlines())
    require((int(pointer['X']), int(pointer['Y'])) == point, 'Physical pointer did not reach the native button')
    receipt = {'method': 'X11 XTEST via xdotool click 1', 'nativePid': ui.main.pid, 'xid': xid,
               'name': node.name, 'rect': list(node.rect), 'point': list(point), 'count': 1, 'started': clock()}
    _run('xdotool', 'click', 1)
    receipt['finished'] = clock()
    record_input(ui, receipt)
    return receipt


def record_input(ui, receipt):
    with (ui.artifacts / 'physical-inputs.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'schemaVersion': 1, **receipt}, ensure_ascii=False) + '\n')


def physical_key(ui, xid, key, purpose):
    require(key in ('Tab', 'Return', 'Escape', 'space'), 'Only non-text physical test keys are permitted')
    focused = _run('xdotool', 'getwindowfocus')
    require(int(_run('xdotool', 'getwindowpid', focused)) == ui.main.pid,
            'Keyboard focus must remain in the owned native process')
    receipt = {'method': 'X11 XTEST via xdotool key', 'nativePid': ui.main.pid, 'xid': xid,
               'focusedXid': focused, 'key': key, 'purpose': purpose, 'count': 1, 'started': clock()}
    _run('xdotool', 'key', '--clearmodifiers', key)
    receipt['finished'] = clock()
    record_input(ui, receipt)
    return receipt


def keyboard_button(ui, xid, name):
    area = window_area(xid)
    for _ in range(32):
        node = button(ui, name, area)
        if node.states & FOCUSED:
            record_input(ui, {'method': 'read-only AT-SPI focus after physical keyboard input',
                              'nativePid': ui.main.pid, 'xid': xid, 'name': name, 'states': node.states,
                              'rect': list(node.rect), 'observed': clock()})
            return node
        physical_key(ui, xid, 'Tab', 'focus ' + name)
    raise AssertionError('Native control is not reachable by Tab: ' + name)


def inert_panel(ui, xid, phase, message=None):
    from PIL import ImageGrab
    area = window_area(xid)
    if message:
        ui.find(message)
    def inert():
        return not any(node.name in ('置顶此会话', '取消置顶') and node.enabled
                       for node in ui.nodes() if inside(node.rect, area))
    ui.wait('old panel actions become inert: ' + phase, inert)
    names = {TITLE, '当前会话未置顶', '当前会话已置顶', '置顶此会话', '取消置顶', 'Reload panel', UNKNOWN}
    nodes = [node for node in ui.nodes() if node.name in names and inside(node.rect, area)]
    if message:
        require(any(node.name == message for node in nodes), 'Unknown-result diagnostic is not visible')
        button(ui, 'Reload panel', area)
    _run('xdotool', 'mousemove', area[0] + 8, area[1] + 8)
    started = clock()
    image = ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY'])
    if message:
        for node in (item for item in nodes if item.name == message):
            x, y, width, height = node.rect
            ink = image.crop((x - area[0], y - area[1], x + width - area[0], y + height - area[1]))
            low, high = ink.convert('L').getextrema()
            require(high - low >= 30, 'Unknown-result diagnostic did not paint visible ink')
    path = ui.artifacts / (phase + '.png')
    image.save(path)
    receipt = {'schemaVersion': 1, 'phase': phase, 'started': started, 'finished': clock(),
               'source': 'read-only native AT-SPI + original private X11 app pixels',
               'nativePid': ui.main.pid, 'xid': xid, 'actionsInert': True,
               'screenshot': path.name, 'screenshotSha256': digest(path),
               'nodes': [{'name': node.name, 'rect': list(node.rect), 'enabled': node.enabled,
                          'states': node.states} for node in nodes]}
    write_json(ui.artifacts / (phase + '-visible.json'), receipt)
    return receipt


def quiet_panel(ui, wire, sequence, *, no_views=False):
    started = clock()
    deadline = time.monotonic() + 1.2
    while time.monotonic() < deadline:
        require(ui.main.poll() is None, 'Native actor exited during the no-replay observation')
        requests = [row for row in records(wire) if row['phase'] == 'request' and row['sequence'] > sequence]
        require(not any(row['path'] == INVOKE_PATH or (no_views and row['path'] == VIEW_PATH) for row in requests),
                'An old action or unknown-result readback was sent without a new explicit input')
        time.sleep(.05)
    return {'started': started, 'finished': clock(), 'noInvoke': True, 'noPanelGet': no_views}


def fresh_discovery(ui, xid, wire, sequence, result, phase):
    # Use the existing native settings route and diagnostic label, not a product
    # method call or another client. Scroll only within the owned settings dialog.
    started = clock()
    ui.open_desktop_route('桌面菜单', '扩展')
    def settings_dialog():
        dialogs = [node for node in ui.accessibility.nodes(ui.main.pid, role='dialog')
                   if node.visible and node.name == '工作台设置']
        require(len(dialogs) <= 1, 'Ambiguous native settings dialog')
        return dialogs[0] if dialogs else None
    x, y, width, height = ui.wait('actual native recovery settings', settings_dialog).rect
    point = (x + width // 2, y + height // 2)
    scroll = {'method': 'X11 XTEST via xdotool wheel', 'nativePid': ui.main.pid, 'xid': xid,
              'purpose': 'reach native extension discovery', 'point': list(point), 'direction': 'up',
              'count': 24, 'started': clock()}
    _run('xdotool', 'mousemove', *point, 'click', '--repeat', 24, '--delay', 25, 4)
    scroll['finished'] = clock()
    record_input(ui, scroll)
    refresh = physical_click(ui, button(ui, 'Refresh native extensions', window_area(xid)), window_area(xid), xid)
    discovery = ui.wait('fresh actual native discovery: ' + phase, lambda: next(
        (row for row in records(wire) if row['sequence'] > sequence and row['phase'] == 'response'
         and row['path'] == CONTRIBUTIONS_PATH and row['at'] >= refresh['started']['at']
         and row.get('workspaceContribution')), None))
    contribution = discovery['workspaceContribution']
    require(discovery['statusCode'] == 200 and discovery['authentication'] == 'authenticated'
            and contribution['native'] and contribution['state'] == 'ok'
            and any(panel['id'] == PANEL and panel.get('ready') for panel in contribution['contributes']['panels']),
            'Recovery did not rediscover the real ready pin panel')
    physical_key(ui, xid, 'Escape', 'close discovery settings')
    ui.absent('社区扩展')
    enablement = {}
    enable_workspace(ui, enablement)
    result['recoveries'][phase] = {'started': started, 'finished': clock(), 'refreshInput': refresh,
                                  'discovery': discovery, 'localEnablement': enablement['enablement']}


def exercise_stale(ui, xid, host, receipts, result):
    wire, area = receipts / 'events.jsonl', window_area(xid)
    result['visible']['opened'] = result['visible'].pop('before')
    result['authority'], result['recoveries'], result['quiet'] = {}, {}, {}

    def snapshot(phase, pinned=False):
        value = checkpoint(host, receipts, phase)
        pin_state(value, pinned)
        result['authority'][phase] = value
        return value

    def open_fresh(phase, sequence):
        clicked = physical_click(ui, button(ui, TITLE, area), area, xid)
        response = ui.wait('new real unpinned panel: ' + phase, lambda: next(
            (row for row in records(wire) if row['phase'] == 'response' and row['path'] == VIEW_PATH
             and row['sequence'] > sequence and row['at'] >= clicked['started']['at']), None))
        result['visible'][phase] = capture(ui, xid, response, phase, False)
        return response

    result['stage'] = 'keyboard-cancel-without-action'
    opened = snapshot('opened')
    keyboard_button(ui, xid, '置顶此会话')
    result['cancelKey'] = physical_key(ui, xid, 'Escape', 'cancel focused pin without invoking')
    ui.absent('Reload panel')
    result['visible']['cancelled'] = inert_panel(ui, xid, 'cancelled')
    result['quiet']['cancelled'] = quiet_panel(ui, wire, opened['sequence'], no_views=True)
    cancelled = snapshot('cancelled')
    open_fresh('cancel-reopened', cancelled['sequence'])

    result['stage'] = 'official-owner-disable-while-open'
    keyboard_button(ui, xid, '置顶此会话')
    cursor = records(wire)[-1]['sequence']
    disabled = snapshot('disable')
    result['disabledDiscovery'] = ui.wait('real disabled Workspace discovery', lambda: next(
        (row for row in records(wire) if row['sequence'] > cursor and row['phase'] == 'response'
         and row['path'] == CONTRIBUTIONS_PATH and row['statusCode'] == 200
         and (not row.get('workspaceContribution')
              or not any(panel['id'] == PANEL and panel.get('ready')
                         for panel in row['workspaceContribution']['contributes']['panels']))), None))
    result['visible']['disabled'] = inert_panel(ui, xid, 'disabled')
    result['quiet']['disabled'] = quiet_panel(ui, wire, disabled['sequence'])
    snapshot('disabled-idle')
    physical_key(ui, xid, 'Escape', 'close invalidated disabled panel')
    ui.absent('Reload panel')
    enabled = snapshot('enable')
    fresh_discovery(ui, xid, wire, enabled['sequence'], result, 'after-disable')
    reenabled = snapshot('reenabled-idle')
    open_fresh('after-disable', reenabled['sequence'])

    result['stage'] = 'real-connection-drop-while-open'
    keyboard_button(ui, xid, '置顶此会话')
    disconnected = snapshot('disconnect')
    result['visible']['disconnected'] = inert_panel(ui, xid, 'disconnected')
    result['quiet']['disconnected'] = quiet_panel(ui, wire, disconnected['sequence'])
    snapshot('disconnected-idle')
    physical_key(ui, xid, 'Escape', 'close invalidated disconnected panel')
    ui.absent('Reload panel')
    reconnected = snapshot('reconnect')
    fresh_discovery(ui, xid, wire, reconnected['sequence'], result, 'same-host-reconnect')
    recovered = snapshot('reconnected-idle')
    open_fresh('before', recovered['sequence'])

    result['stage'] = 'single-pin-real-commit-withheld-reply'
    snapshot('arm-lost-reply')
    before = snapshot('before')
    result['actionClick'] = physical_click(ui, button(ui, '置顶此会话', area), area, xid)
    write_json(ui.artifacts / 'click.json', result['actionClick'])
    withheld = ui.wait('original response withheld after authoritative real pin', lambda: next(
        (row for row in records(wire) if row['sequence'] > before['sequence'] and row['phase'] == 'withheld'
         and row['path'] == INVOKE_PATH), None))
    result['withheldResponse'] = withheld
    snapshot('committed', True)
    snapshot('drop-reply', True)
    result['stage'] = 'unknown-result-requires-explicit-readback'
    result['visible']['unknown'] = inert_panel(ui, xid, 'unknown', UNKNOWN)
    result['quiet']['unknown'] = quiet_panel(ui, wire, withheld['sequence'], no_views=True)
    snapshot('unknown-idle', True)
    keyboard_button(ui, xid, 'Reload panel')
    result['reloadKey'] = physical_key(ui, xid, 'space', 'explicit Reload panel after unknown result')
    after = ui.wait('explicit fresh pinned readback, without replay', lambda: next(
        (row for row in records(wire) if row['sequence'] > withheld['sequence']
         and row['phase'] == 'response' and row['path'] == VIEW_PATH), None))
    result['visible']['after'] = capture(ui, xid, after, 'after', True)
    ui.absent(UNKNOWN)
    snapshot('after', True)
    keyboard_button(ui, xid, '取消置顶')
    result['readbackCancelKey'] = physical_key(ui, xid, 'Escape', 'cancel focused unpin after readback')
    ui.absent('Reload panel')
    result['quiet']['readback-closed'] = quiet_panel(ui, wire, after['sequence'], no_views=True)
    snapshot('readback-closed', True)


def document_state(row, pinned, session_role='selected'):
    require(row['phase'] == 'response' and row['method'] == 'GET' and row['path'] == VIEW_PATH
            and row['statusCode'] == 200 and row['authentication'] == 'authenticated'
            and row['kind'] == 'panel-view' and row['sessionId'] == session_role,
            'Missing successful authenticated view for ' + session_role)
    document = row['document']
    label, action_label, action = (('当前会话已置顶', '取消置顶', 'unpin-session') if pinned
                                   else ('当前会话未置顶', '置顶此会话', 'pin-session'))
    require(document['v'] == 1 and document['pkg'] == PACKAGE and document['id'] == PANEL,
            'Wrong real plugin document identity')
    view = document['view']
    require(view['type'] == 'stack' and len(view['children']) == 2, 'Expected the real stack/text/actions document')
    text, actions = view['children']
    require(text == {'type': 'text', 'text': label} and actions['type'] == 'actions'
            and len(actions['items']) == 1 and actions['items'][0]['label'] == action_label
            and actions['items'][0]['action'] == {'id': action}, 'Host document has the wrong pin state or action')
    return label, action_label


def capture(ui, xid, response, phase, pinned, session_role='selected'):
    from PIL import ImageGrab
    label, action_label = document_state(response, pinned, session_role)
    area = window_area(xid)
    panel_xid = ui.wait('actual native extension window', lambda: visible_window(ui, '扩展'))
    panel = window_area(panel_xid)
    owner = re.search(r'0x[0-9a-fA-F]+', _run('xprop', '-id', panel_xid, 'WM_TRANSIENT_FOR'))
    require(owner and int(owner[0], 16) == int(xid), 'Extension window does not belong to the selected workbench')

    def label_in_panel(name):
        def lookup():
            nodes = [node for node in ui.nodes() if node.name == name and inside(node.rect, panel)]
            require(len(nodes) <= 1, 'Ambiguous native panel label: ' + name)
            return nodes[0] if nodes else None
        return ui.wait('visible native panel label: ' + name, lookup)

    text = label_in_panel(label)
    attribution = label_in_panel('扩展 · ' + PACKAGE)
    action = button(ui, action_label, panel)
    title = label_in_panel(TITLE)
    opposite = '当前会话未置顶' if pinned else '当前会话已置顶'
    require(not any(node.name == opposite for node in ui.nodes()), 'Stale and refreshed pin labels coexist')
    nodes = (title, attribution, text, action)
    require(all(inside(node.rect, panel) for node in nodes), 'Panel evidence lies outside the actual native dialog')
    require((text.text or text.name) == label, 'Painted label disagrees with the actual host response')
    # Move the pointer away; capture original pixels, without annotations or a synthetic overlay.
    _run('xdotool', 'mousemove', area[0] + 8, area[1] + 8)
    started = clock()
    image = ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY'])
    for node in (text, action):
        x, y, width, height = node.rect
        crop = image.crop((x - area[0], y - area[1], x + width - area[0], y + height - area[1]))
        low, high = crop.convert('L').getextrema()
        require(high - low >= 30, 'Accessible native label or button did not paint visible ink')
    screenshot = ui.artifacts / (phase + '.png')
    image.save(screenshot)
    visible = {'schemaVersion': 1, 'phase': phase, 'started': started, 'finished': clock(),
               'source': 'read-only native AT-SPI + original private X11 app pixels; no DOM or overlays',
               'nativePid': ui.main.pid, 'xid': xid, 'requestId': response['requestId'],
               'responseSequence': response['sequence'], 'windowBounds': list(area), 'panelBounds': list(panel),
               'screenshot': screenshot.name, 'screenshotSha256': digest(screenshot),
               'nodes': [{'name': node.name, 'text': node.text, 'rect': list(node.rect),
                          'states': node.states, 'interfaces': sorted(node.interfaces)} for node in nodes]}
    write_json(ui.artifacts / (phase + '-visible.json'), visible)
    return visible


def checkpoint(host, receipts, phase):
    require(host.poll() is None, 'Real host exited before the authority checkpoint')
    host.stdin.write((phase + '\n').encode('ascii'))
    host.stdin.flush()
    require(line(host.stdout.fileno(), 8) == 'PLUGIN_ACTION_' + phase.upper(), 'Host checkpoint acknowledgement is missing')
    value = load(receipts / (phase + '.json'))
    require(value['schemaVersion'] == 1 and value['phase'] == phase, 'Wrong host checkpoint')
    return value


def pin_state(snapshot, wanted):
    require(snapshot['selectedPinned'] is wanted and snapshot['controlPinned'] is False
            and snapshot['pinnedSessionIds'] == (['selected'] if wanted else [])
            and snapshot['selectedArchived'] is False and snapshot['controlArchived'] is False,
            'Authority pin/archive state is not isolated to the selected session')


def exercise_session_switch(ui, xid, ready, host, receipts, result):
    from native_button import ButtonPress

    wire = receipts / 'events.jsonl'
    area = window_area(xid)
    seen = result['visible']
    before = checkpoint(host, receipts, 'before')
    pin_state(before, False)
    require(before['counters']['originalActionCount'] == 0, 'Unexpected initial panel action')

    def read_view(after, role, pinned, name):
        response = ui.wait('new ' + role + ' view', lambda: next((row for row in records(wire)
            if row['sequence'] > after and row['phase'] == 'response' and row['path'] == VIEW_PATH), None))
        seen[name] = capture(ui, xid, response, name, pinned, role)
        return seen[name]

    def switch_to(title, role, pinned, name):
        # KitPanel is window-modal. Dismiss normally before selecting the other session.
        physical_key(ui, xid, 'Escape', 'dismiss current session panel')
        ui.wait('panel withdrawn', lambda: visible_window(ui, '扩展') is None)
        ui.click('打开会话：' + title)
        ui.find('当前会话：' + title)
        sequence = records(wire)[-1]['sequence']
        physical_click(ui, button(ui, TITLE, area), area, xid)
        return read_view(sequence, role, pinned, name)

    result['stage'] = 'retired-action-in-second-session'
    first = ButtonPress.capture(ui, button(ui, '置顶此会话', seen['before']['panelBounds']))
    second_view = switch_to(ready['controlTitle'], 'control', False, 'second-before')
    second = ButtonPress.capture(ui, button(ui, '置顶此会话', second_view['panelBounds']))
    require(first.bus == second.bus and first.path != second.path, 'Qt reused the old accessible pin button')
    result['retiredPress'] = first.invoke(ui.accessibility, retired=True)
    rejected = checkpoint(host, receipts, 'cancelled')
    pin_state(rejected, False)
    require(rejected['counters']['originalActionCount'] == 0, 'Retired button dispatched a panel action')

    result['stage'] = 'live-action-in-second-session'
    result['currentPress'] = second.invoke(ui.accessibility)
    read_view(rejected['sequence'], 'control', True, 'second-after')
    switch_to(ready['sessionTitle'], 'selected', False, 'first-reopened')
    switch_to(ready['controlTitle'], 'control', True, 'second-reopened')
    after = checkpoint(host, receipts, 'after')
    require(after['pinnedSessionIds'] == ['control'] and not after['selectedPinned'] and after['controlPinned'],
            'Reopened panel states do not match the Workspace registry')
    counts = after['counters']
    require(counts['originalActionCount'] == counts['successfulActionResponses'] == counts['controlPinTransitions'] == 1
            and counts['pinTransitions'] == counts['userMessages'] == counts['modelRequests'] == 0,
            'Expected one B pin transition and no A write or inference')
    result['authority'] = {'before': before, 'afterRetiredPress': rejected, 'after': after}


def verify_session_switch(artifacts, result):
    rows = [r for r in records(artifacts / 'host' / 'events.jsonl') if r['path'] in (VIEW_PATH, INVOKE_PATH)]
    requests = [r for r in rows if r['phase'] == 'request']
    responses = {r['requestId']: r for r in rows if r['phase'] == 'response'}
    require(len(requests) == len(responses) and all(r['requestId'] in responses for r in requests),
            'Unpaired session panel request')
    views = [r['sessionId'] for r in requests if r['path'] == VIEW_PATH]
    require(views == ['selected', 'control', 'control', 'selected', 'control'],
            'Expected A open, B open, B refresh, A reopen, B reopen without extra reads')
    writes = [r for r in requests if r['path'] == INVOKE_PATH]
    require(len(writes) == 1, 'Unexpected invoke at or after scope change')
    response = responses[writes[0]['requestId']]
    require(result['authority']['afterRetiredPress']['sequence'] < writes[0]['sequence']
            and response['statusCode'] == 200 and response['invokeScopeFieldCount'] == 1
            and response['invoke'] == {'v': 1, 'pkg': PACKAGE, 'surface': 'panel', 'id': PANEL, 'action': 'pin-session',
                                       'value': {}, 'scope': {'sessionId': 'control'}}
            and response['authorityBefore']['pinnedSessionIds'] == [] and response['authorityAfter']['pinnedSessionIds'] == ['control'],
            'Pin was not committed by the sole current-session invoke')
    return {'actor': native_actor(artifacts, result, requests, responses), 'invoke': response,
            'views': views}


def verify_journal(artifacts, result):
    """Passive assertions only: this routine cannot click, invoke, or write host state."""
    rows = records(artifacts / 'host' / 'events.jsonl')
    require(rows and all(row['schemaVersion'] == 1 for row in rows), 'Missing real host journal')
    sequences = [row['sequence'] for row in rows]
    require(all(a < b for a, b in zip(sequences, sequences[1:])), 'Host journal sequence is not strictly ordered')
    relevant = [row for row in rows if row['path'] in (VIEW_PATH, INVOKE_PATH)]
    require(not any(row['phase'] == 'aborted' for row in relevant), 'Native view or action request aborted')
    requests = [row for row in relevant if row['phase'] == 'request']
    views = [row for row in requests if row['path'] == VIEW_PATH]
    invokes = [row for row in requests if row['path'] == INVOKE_PATH]
    require(len(views) == 2 and len(invokes) == 1, 'Expected exactly two real views and one invoke, without retries or reloads')
    responses = {row['requestId']: row for row in relevant if row['phase'] == 'response'}
    require(len(responses) == 3 and all(row['requestId'] in responses for row in requests),
            'Missing native request/response correlation')
    before_view, after_view = (responses[row['requestId']] for row in views)
    invocation = responses[invokes[0]['requestId']]
    document_state(before_view, False)
    document_state(after_view, True)
    require(all(row['sessionId'] == 'selected' for row in views) and invocation['sessionId'] == 'selected',
            'Native view request or completed action used another session')
    require(invocation['method'] == 'POST' and invocation['statusCode'] == 200
            and invocation['authentication'] == 'authenticated' and invocation['kind'] == 'invoke',
            'The real native invoke was not authenticated and successful')
    require(invocation['invoke'] == {'v': 1, 'pkg': PACKAGE, 'surface': 'panel', 'id': PANEL,
                                    'action': 'pin-session', 'value': {}, 'scope': {'sessionId': 'selected'}}
            and invocation['invokeScopeFieldCount'] == 1,
            'The real native action payload differs from the authored scoped pin action')
    require(invocation['response']['v'] == 1
            and invocation['response']['effects'] == [{'type': 'refresh', 'id': PANEL}]
            and invocation['effectCount'] == 1 and invocation['omittedEffects'] == 0,
            'The real callback did not return exactly the authored refresh effect')
    before, after = result['authority']['before'], result['authority']['after']
    pin_state(before, False)
    pin_state(after, True)
    pin_state(invocation['authorityBefore'], False)
    pin_state(invocation['authorityAfter'], True)
    for key in ACTION_COUNTERS:
        require(before['counters'][key] == 0 and after['counters'][key] == 1
                and invocation['counters'][key] == 1, 'Exactly one real pin invocation/response/transition is required: ' + key)
    click = result['actionClick']
    require(click['count'] == 1 and click['name'] == '置顶此会话'
            and before_view['sequence'] <= before['sequence'] < invokes[0]['sequence']
            < invocation['sequence'] < views[1]['sequence'] < after_view['sequence'] <= after['sequence'],
            'Wire and authority order does not prove click → invoke → callback → refreshed document')
    require(before_view['at'] <= result['visible']['before']['started']['at']
            <= before['at'] <= click['started']['at'] <= invokes[0]['at'] <= invocation['at']
            <= views[1]['at'] <= after_view['at'] <= result['visible']['after']['started']['at'] <= after['at'],
            'Click, host and original screen timestamps are not causally ordered')
    require(result['visible']['before']['requestId'] == before_view['requestId']
            and result['visible']['after']['requestId'] == after_view['requestId'],
            'Visible evidence is not tied to the two actual native responses')
    actor = native_actor(artifacts, result, requests, responses)
    proof = {'schemaVersion': 1, 'authorityMethod': result['hostStartup']['authorityMethod'],
             'originalActionCount': 1, 'successfulActionResponses': 1, 'pinTransitions': 1,
             'panelGetCount': 2, 'physicalActionClicks': 1, 'manualReloads': 0,
             'selectedPinned': True, 'controlPinned': False, 'nativeActor': actor,
             'beforeView': before_view, 'invoke': invocation, 'refreshedView': after_view,
             'callbackClaim': 'authenticated original scoped invocation + authoritative registry delta, not a direct callback probe'}
    write_json(artifacts / 'proof.json', proof)
    return proof


def native_actor(artifacts, result, requests, responses):
    sockets = load(artifacts / 'native-sockets.json')
    require(sockets['finished'] and not sockets['errors'], 'Passive native socket capture failed')
    actor = []
    for request in requests:
        response = responses[request['requestId']]
        peer = normalized_ip(request['peerAddress'])
        require(request['authentication'] == response['authentication'] == 'authenticated',
                'Every observed plugin request must pass the actual Connection admission check')
        require(peer == normalized_ip(response['peerAddress']) and request['peerPort'] == response['peerPort'],
                'Request and response changed peer identity')
        require(peer.is_loopback, 'Host received a non-private actor')
        matched = [sample for sample in sockets['sockets'] if sample['pid'] == result['desktop']['pid']
                   and normalized_ip(sample['localAddress']) == peer
                   and sample['localPort'] == request['peerPort']
                   and sample['first']['at'] - 100 <= request['at'] <= sample['last']['at'] + 100
                   and sample['first']['at'] - 100 <= response['at'] <= sample['last']['at'] + 100]
        require(matched, 'No contemporaneous kernel-owned Qt socket for the real host request')
        actor.append({'requestId': request['requestId'], 'requestSequence': request['sequence'],
                      'responseSequence': response['sequence'], 'nativePid': sockets['pid'],
                      'peerAddress': str(peer), 'peerPort': request['peerPort'],
                      'socketInodes': sorted({sample['inode'] for sample in matched})})
    return actor


def verify_stale_journal(artifacts, result):
    rows = records(artifacts / 'host' / 'events.jsonl')
    require(rows and all(row['schemaVersion'] == 1 for row in rows), 'Missing real host journal')
    require(all(a['sequence'] < b['sequence'] for a, b in zip(rows, rows[1:])), 'Host journal is not ordered')
    relevant = [row for row in rows if row['path'] in (VIEW_PATH, INVOKE_PATH, CONTRIBUTIONS_PATH)]
    require(not any(row.get('captureError') or row.get('requestCaptureError') for row in relevant),
            'Original authenticated request/response capture failed')
    requests = [row for row in relevant if row['phase'] == 'request']
    invokes = [row for row in requests if row['path'] == INVOKE_PATH]
    withheld = [row for row in relevant if row['phase'] == 'withheld']
    dropped = [row for row in relevant if row['phase'] == 'reply-dropped']
    require(len(invokes) == len(withheld) == len(dropped) == 1,
            'Expected one original pin, one withheld reply and one physical connection drop; no replay')
    invocation = withheld[0]
    require(invokes[0]['requestId'] == invocation['requestId'] == dropped[0]['requestId']
            and invocation['method'] == 'POST' and invocation['statusCode'] == 200
            and invocation['authentication'] == 'authenticated' and dropped[0]['transmittedBytes'] == 0,
            'Lost acknowledgement is not tied to the one admitted real request with zero delivered bytes')
    require(invocation['invoke'] == {'v': 1, 'pkg': PACKAGE, 'surface': 'panel', 'id': PANEL,
                                    'action': 'pin-session', 'value': {}, 'scope': {'sessionId': 'selected'}}
            and invocation['invokeScopeFieldCount'] == 1, 'Unexpected real scoped pin payload')
    require(invocation['response']['v'] == 1
            and invocation['response']['effects'] == [{'type': 'refresh', 'id': PANEL}]
            and invocation['effectCount'] == 1 and invocation['omittedEffects'] == 0,
            'The stock plugin did not author its real refresh response')
    pin_state(invocation['authorityBefore'], False)
    pin_state(invocation['authorityAfter'], True)
    responses = {row['requestId']: row for row in relevant if row['phase'] in ('response', 'withheld', 'aborted')}
    require(len(responses) == len(requests) and all(row['requestId'] in responses for row in requests),
            'A plugin request lacks its original host completion')
    interrupted = [row for row in relevant if row['phase'] == 'aborted']
    disconnect, reconnect = result['authority']['disconnect'], result['authority']['reconnect']
    require(all(row['method'] == 'GET' and disconnect['sequence'] < row['sequence'] <= reconnect['sequence']
                for row in interrupted), 'A request aborted outside the explicit connection-drop boundary')
    actor = native_actor(artifacts, result, requests, responses)
    # Also correlate the later actual close, not merely the buffered response.
    native_actor(artifacts, result, invokes, {dropped[0]['requestId']: dropped[0]})
    sockets = load(artifacts / 'native-sockets.json')
    peers = disconnect['fault']['sockets']
    require(peers and disconnect['fault']['closedSockets'] == len(peers), 'Missing actual dropped socket identities')
    for peer in peers:
        address = normalized_ip(peer['peerAddress'])
        require(address.is_loopback and peer['localPort'] == sockets['hostPort']
                and any(sample['pid'] == result['desktop']['pid']
                        and normalized_ip(sample['localAddress']) == address
                        and sample['localPort'] == peer['peerPort']
                        and sample['first']['at'] - 100 <= disconnect['at'] <= sample['last']['at'] + 100
                        for sample in sockets['sockets']),
                'Dropped connection is not a contemporaneous kernel-owned native socket')
    after_commit = {'committed', 'drop-reply', 'unknown-idle', 'after', 'readback-closed'}
    for phase, snapshot in result['authority'].items():
        pinned = phase in after_commit
        pin_state(snapshot, pinned)
        require(snapshot['hostPid'] == result['hostStartup']['observerPid']
                and snapshot['hostPort'] == result['hostStartup']['hostPort'], 'Recovery replaced the actual host')
        for key in ('originalActionCount', 'pinTransitions', 'withheldActionResponses'):
            require(snapshot['counters'][key] == int(pinned), 'Unexpected authoritative action count: ' + phase + '/' + key)
        require(all(snapshot['counters'][key] == 0 for key in ('successfulActionResponses', 'controlPinTransitions',
                    'modelRequests', 'userMessages')), 'Unexpected side effect or delivered acknowledgement')
    require(result['authority']['readback-closed']['counters']['pendingPluginRequests'] == 0,
            'A native plugin request remained unfinished after readback')
    for phase, wanted in (('disable', False), ('enable', True)):
        operation = result['authority'][phase]['ownerOperation']
        require(operation['service'] == 'loader.update' and operation['settledBy'] == 'loader.await'
                and operation['enabled'] is wanted and operation['before']['enabled'] is not wanted
                and operation['after']['enabled'] is wanted, 'Disable/enable did not use the real official owner operation')
    views = [row for row in requests if row['path'] == VIEW_PATH]
    for request in views:
        response = responses[request['requestId']]
        if response['phase'] != 'aborted':
            document_state(response, request['sequence'] > invokes[0]['sequence'])
    before_visible, after_visible = result['visible']['before'], result['visible']['after']
    before_view, after_view = responses[before_visible['requestId']], responses[after_visible['requestId']]
    reload_input, click = result['reloadKey'], result['actionClick']
    unknown_idle, committed = result['authority']['unknown-idle'], result['authority']['committed']
    require(before_view['sequence'] <= result['authority']['before']['sequence'] < invokes[0]['sequence']
            < invocation['sequence'] <= committed['sequence'] < dropped[0]['sequence'] <= unknown_idle['sequence']
            < after_view['sequence'], 'Commit, lost reply, unknown UI and explicit readback are not ordered')
    require(click['count'] == 1 and click['name'] == '置顶此会话'
            and click['started']['at'] <= invokes[0]['at'] <= invocation['at'] <= committed['at']
            <= dropped[0]['at'] <= result['visible']['unknown']['started']['at'] <= unknown_idle['at']
            <= reload_input['started']['at'] <= after_view['at'] <= after_visible['started']['at'],
            'Physical action and original host/screen receipts are not causally ordered')
    post_action_views = [row for row in views if row['sequence'] > invokes[0]['sequence']]
    require(len(post_action_views) == 1 and post_action_views[0]['at'] >= reload_input['started']['at'],
            'Unknown result triggered an automatic GET or more than one readback')
    require(all(result['visible'][phase]['actionsInert'] for phase in ('cancelled', 'disabled', 'disconnected', 'unknown')),
            'An invalidated native action remained usable')
    for phase, recovery in result['recoveries'].items():
        view = result['visible']['after-disable' if phase == 'after-disable' else 'before']
        require(recovery['discovery']['sequence'] < view['responseSequence'], 'Recovery used a view before fresh discovery')
    inputs = records(artifacts / 'physical-inputs.jsonl')
    require(any(row.get('key') == 'Tab' for row in inputs)
            and any(row.get('purpose') == 'cancel focused pin without invoking' for row in inputs)
            and any(row.get('purpose') == 'explicit Reload panel after unknown result' for row in inputs),
            'Missing actual keyboard cancellation and reload inputs')
    proof = {'schemaVersion': 1, 'scenario': 'stale', 'authorityMethod': result['hostStartup']['authorityMethod'],
             'originalActionCount': 1, 'successfulActionResponses': 0, 'withheldActionResponses': 1,
             'pinTransitions': 1, 'controlPinTransitions': 0, 'selectedPinned': True, 'controlPinned': False,
             'physicalActionClicks': 1, 'manualReloads': 1, 'automaticReplays': 0, 'panelGetCount': len(views),
             'sameHostPid': result['hostStartup']['observerPid'], 'nativeActor': actor,
             'beforeView': before_view, 'withheldInvoke': invocation, 'droppedReply': dropped[0], 'readback': after_view,
             'interruptedReads': interrupted, 'droppedConnections': peers,
             'realUiEdges': ['Escape cancellation', 'Tab focus', 'while-open official disable',
                             'while-open connection drop', 'same-host fresh discovery and reopen',
                             'committed pin with lost reply', 'unknown diagnostic and inert action',
                             'keyboard explicit reload without replay'],
             'unitOnlyEdges': ['opaque viewToken mismatch', 'outcomeUnknown property',
                               'stale delegate callback after close/disable/logout', 'actual host reload generation']}
    write_json(artifacts / 'proof.json', proof)
    return proof


def exercise(args):
    result = {'schemaVersion': 1, 'status': 'failed', 'stage': 'isolation',
              'scope': 'Real installed Workspace session-pin through the native desktop renderer',
              'scenario': 'session-switch' if args.session_switch else 'stale' if args.stale else 'acknowledged',
              'claims': {'balanceDependency': False, 'manualReload': args.stale, 'directPanelInvocation': False,
                         'officialOwnerLifecycleOperations': args.stale, 'privateTransportFaults': args.stale,
                         'naturalProductExit': False, 'personalDisplayAccess': False}}
    ready = {}
    receipts = args.artifacts / 'host'
    try:
        result['isolation'] = namespace_proof()
        private_directory(ROOT)
        receipts.mkdir(mode=0o700)
        state = ROOT / 'host'; state.mkdir(mode=0o700)
        with ExitStack() as stack:
            stderr_path = ROOT / 'host.stderr'
            stack.callback(save_host_log, stderr_path, args.artifacts / 'host.log', ready)
            error_stream = stack.enter_context(stderr_path.open('wb'))
            host_env = dict(os.environ)
            for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
                host_env.pop(key, None)
            result['stage'] = 'stock-host-startup'
            host = sp.Popen([str(args.runtime / 'node_modules/node/bin/node'), str(Path(__file__).with_name('host.mjs')),
                             str(args.runtime), str(state), str(receipts)], cwd=ROOT, env=host_env,
                            stdin=sp.PIPE, stdout=sp.PIPE, stderr=error_stream, bufsize=0)
            stack.callback(stop_host, host, result)
            require(line(host.stdout.fileno(), 40) == 'PLUGIN_ACTION_READY', 'Real stock host did not announce readiness')
            ready_file = state / 'ready.json'
            info = ready_file.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
                    'Private readiness must be an owned regular 0600 file')
            ready.update(load(ready_file))
            require(set(ready) == READY_KEYS and ready['sessionId'] != ready['controlSessionId']
                    and ready['sessionTitle'] == 'W4 action subject' and ready['controlTitle'] == 'W4 untouched session',
                    'Expected two distinct actual Workspace sessions')
            url = urlsplit(ready['launchUrl'])
            require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and not url.username,
                    'Authenticated launch URL must remain private loopback')
            startup = load(receipts / 'startup.json')
            require(startup['schemaVersion'] == 1 and startup['profile'] == 'web'
                    and '@deepseek-ai/dsh-base' in startup['startedBundles']
                    and startup['sessionIdEncoding'] == 'role-alias'
                    and startup['authorityMethod'] == 'scoped-native-invocation-plus-registry-delta'
                    and startup['hostPort'] == url.port and startup['observerPid'] == host.pid,
                    'Host startup is not the actual stock distribution authority')
            manifest = startup['manifest']
            require(manifest['name'] == PACKAGE and manifest['version'] == '0.1.0'
                    and manifest['dshGo']['v'] == 1 and manifest['dshGo']['title'] == 'Workspace'
                    and any(panel['id'] == PANEL and panel['title'] == TITLE and panel['placement'] == ['session.tab']
                            for panel in manifest['dshGo']['contributes']['panels'])
                    and startup['pluginChain'] and startup['versions'],
                    'The actual runtime manifest/active plugin chain does not advertise the native session pin panel')
            result['hostStartup'] = startup
            result['stage'] = 'owned-native-desktop'
            boot_display(stack, ROOT, isolated_socket_dir=True)
            work = ROOT / 'ui'; work.mkdir(mode=0o700)
            _private_environment(work)
            ui = _Desktop(args.app, args.app, work, {}, ready, args.artifacts)
            reader, log_errors = None, []
            stack.callback(lambda: stop_desktop(ui, reader, log_errors, result))
            reader, log_errors = launch_native(ui, ready, result)
            ui.wait('native executable', lambda: (Path('/proc') / str(ui.main.pid) / 'exe').exists())
            require((Path('/proc') / str(ui.main.pid) / 'exe').resolve() == args.app,
                    'Native actor is not the supplied ELF')
            require(ui.main.pid != host.pid, 'Host and native actor must be separate processes')
            watcher = SocketWitness(ui.main.pid, url.port, args.artifacts)
            stack.callback(watcher.close)
            xid = owned_window(ui)
            area = window_area(xid)
            result['desktop'].update(xid=xid, hostPid=host.pid, nativeNamespaces={
                name: os.readlink('/proc/' + str(ui.main.pid) + '/ns/' + name) for name in NAMESPACES})
            result['isolation']['display'] = {'xvfbPid': int(os.environ['GXDE_ATTACHMENT_XVFB_PID']),
                                               'display': os.environ['DISPLAY'], 'ownedSocketVerified': True}
            ui.find('DSH 已连接')
            selected = ui.click('打开会话：' + ready['sessionTitle'])
            ui.find('当前会话：' + ready['sessionTitle'])
            result['sessionChoice'] = {'sessionId': 'selected', 'title': ready['sessionTitle'],
                                       'method': 'physical X11 click', 'control': selected.name, 'rect': list(selected.rect)}
            result['stage'] = 'actual-extension-settings'
            enable_workspace(ui, result)
            wire = receipts / 'events.jsonl'
            require(not any(row['path'] in (VIEW_PATH, INVOKE_PATH) for row in records(wire)),
                    'Action panel was requested or invoked before its sidebar control')
            discovery = ui.wait('actual native Workspace contribution discovery', lambda: next(
                (row for row in records(wire) if row['phase'] == 'response' and row.get('workspaceContribution')), None))
            contribution = discovery['workspaceContribution']
            require(discovery['statusCode'] == 200 and discovery['authentication'] == 'authenticated'
                    and contribution['pkg'] == PACKAGE
                    and any(panel['id'] == PANEL and panel['title'] == TITLE and panel['placement'] == ['session.tab']
                            for panel in contribution['contributes']['panels']),
                    'The real native contribution response did not advertise the manifest session-tab control')
            result['contribution'] = discovery
            result['stage'] = 'actual-session-sidebar'
            result['panelClick'] = physical_click(ui, button(ui, TITLE, area), area, xid)

            def response_after(sequence):
                return next((row for row in records(wire) if row['sequence'] > sequence
                             and row['phase'] == 'response' and row['path'] == VIEW_PATH), None)

            before_view = ui.wait('actual unpinned host document', lambda: response_after(0))
            result['visible'] = {'before': capture(ui, xid, before_view, 'opened' if args.stale else 'before', False)}
            if args.session_switch:
                exercise_session_switch(ui, xid, ready, host, receipts, result)
            elif args.stale:
                exercise_stale(ui, xid, host, receipts, result)
            else:
                before = checkpoint(host, receipts, 'before')
                result['authority'] = {'before': before}
                pin_state(before, False)
                require(all(before['counters'][key] == 0 for key in ACTION_COUNTERS), 'Action occurred before the physical click')
                result['stage'] = 'single-physical-pin-click'
                result['actionClick'] = physical_click(ui, button(ui, '置顶此会话', area), area, xid)
                write_json(args.artifacts / 'click.json', result['actionClick'])
                result['stage'] = 'host-confirmed-automatic-refresh'
                after_view = ui.wait('fresh real document after the action', lambda: response_after(before['sequence']))
                result['visible']['after'] = capture(ui, xid, after_view, 'after', True)
                result['authority']['after'] = checkpoint(host, receipts, 'after')
            require(host.poll() is None and ui.main.poll() is None, 'Host or native actor exited before collection completed')
            result['stage'] = 'clean-stock-host-shutdown'
        require(result['cleanup']['host']['returncode'] == 0
                and result['cleanup']['host']['method'] == 'supervisor-stdin-quit / stock shutdown',
                'Stock host did not terminate cleanly on quit')
        lifecycle = records(receipts / 'lifecycle.jsonl')
        phases = [row['phase'] for row in lifecycle]
        expected = ('start-requested', 'ready', 'cleanup-requested', 'stock-shutdown-returned', 'process-exited')
        require(all(phases.count(phase) == 1 for phase in expected)
                and [phases.index(phase) for phase in expected] == sorted(phases.index(phase) for phase in expected)
                and next(row for row in lifecycle if row['phase'] == 'cleanup-requested')['reason'] == 'supervisor-quit'
                and next(row for row in lifecycle if row['phase'] == 'process-exited')['exitCode'] == 0,
                'Real stock shutdown and process exit receipts are incomplete')
        result['hostLifecycle'] = lifecycle
        require(result['cleanup']['desktop']['logReaderFinished'] and not result['cleanup']['desktop']['logCaptureErrors'],
                'Native diagnostic capture failed')
        result['stage'] = 'passive-cross-process-proof'
        verify = verify_session_switch if args.session_switch else verify_stale_journal if args.stale else verify_journal
        result['proof'] = verify(args.artifacts, result)
        result.update(status='passed', stage='complete')
    except Exception as error:
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__,
                             'check': sanitized(str(error), ready) if isinstance(error, AssertionError) else type(error).__name__}
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
    finally:
        write_json(args.artifacts / 'result.json', result)
    return 0 if result['status'] == 'passed' else 1


def scenario_flags(args):
    return ['--session-switch'] if args.session_switch else ['--stale'] if args.stale else []


def prepare(args):
    private_directory(ROOT)
    require(Path.cwd() == ROOT and not any(key in os.environ for key in ('DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY')),
            'Only a new private sandbox may start a desktop')
    for name in NAMESPACES:
        require(os.readlink('/proc/self/ns/' + name) != os.environ['PLUGIN_ACTION_OUTER_' + name.upper()],
                'Refusing an outer namespace')
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
        Path(os.environ[key]).mkdir(mode=0o700, parents=True, exist_ok=True)
    Path('/tmp/.X11-unix').mkdir(mode=0o1777)
    Path('/tmp/.X11-unix').chmod(0o1777)
    os.execv('/usr/bin/dbus-run-session', ['dbus-run-session', '--', '/usr/bin/python3', '-B', __file__,
             '--app', str(args.app), '--runtime', str(args.runtime), '--artifacts', str(args.artifacts), '--worker',
             *scenario_flags(args)])


def launch(args):
    args.artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_directory(args.artifacts)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    result_file = args.artifacts / 'result.json'
    write_json(result_file, {'schemaVersion': 1, 'status': 'failed', 'stage': 'private-launcher'})
    try:
        require(os.access(args.app, os.X_OK), '--app must be an executable ELF')
        with args.app.open('rb') as stream:
            require(stream.read(4) == b'\x7fELF', '--app must be the real built ELF, not a wrapper')
        require(os.access(args.runtime / 'node_modules/node/bin/node', os.X_OK), 'Runtime must contain its actual Node executable')
        for name in ('bwrap', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox', 'xdotool', 'xprop', 'xwininfo', 'xdpyinfo'):
            require(shutil.which(name), 'Missing private witness prerequisite: ' + name)
        tests = Path(__file__).resolve().parents[1]
        command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--clearenv']
        for name in ('usr', 'bin', 'sbin', 'lib', 'lib64'):
            path = Path('/') / name
            if path.is_symlink():
                command += ['--symlink', os.readlink(path), str(path)]
            elif path.is_dir():
                command += ['--ro-bind', str(path), str(path)]
        command += ['--dir', '/etc']
        # Do not bind /etc wholesale (shadow, system secrets), /home, /root, /run or a source-tree ancestor.
        for name in ('ld.so.cache', 'fonts', 'X11', 'dbus-1', 'passwd', 'group', 'localtime'):
            path = Path('/etc') / name
            if path.exists():
                command += ['--ro-bind', str(path.resolve()), str(path)]
        command += ['--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp',
                    '--tmpfs', '/run', '--tmpfs', str(ROOT), '--chmod', '0700', str(ROOT),
                    '--dir', '/app', '--ro-bind', str(args.app), '/app/gxde-aios-desktop',
                    '--dir', '/runtime', '--dir', '/tests', '--dir', '/tests/plugin_action', '--dir', '/tests/attachments']
        # Only runtime code is mounted, not its root .env, git metadata or any surrounding checkout/profile.
        for name in ('node_modules', 'packages', 'scripts', 'package.json'):
            path = args.runtime / name
            require(path.exists(), 'Real runtime is missing ' + name)
            command += ['--ro-bind', str(path), '/runtime/' + name]
        manifest = args.runtime / 'gxde-host-runtime.json'
        if manifest.exists():
            command += ['--ro-bind', str(manifest), '/runtime/' + manifest.name]
            if "computerUse" in load(manifest):
                # The Host validates this packaged file even when the feature is off.
                helper = args.runtime / "bin/gxde-computer-use"
                require(helper.is_file() and helper.resolve() == helper, "Expected a payload-local computer-use helper")
                command += ["--ro-bind", str(helper), "/runtime/bin/gxde-computer-use"]
        for name in ('plugin_action/window.py', 'plugin_action/host.mjs', 'distribution_x11.py',
                     'plugin_action/native_button.py', 'attachments/desktop.py', 'attachments/verify.py'):
            path = tests / name
            require(path.is_file(), 'Missing real witness helper: ' + name)
            command += ['--ro-bind', str(path), '/tests/' + name]
        command += ['--bind', str(args.artifacts), '/artifacts', '--chdir', str(ROOT)]
        env = {'PATH': '/runtime/node_modules/node/bin:/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8',
               'HOME': '/work/home', 'USERPROFILE': '/work/home', 'M9_TEST_HOME': '/work/home',
               'DSH_HOME': '/work/dsh', 'DSH_AGENTS_HOME': '/work/agents', 'XDG_CONFIG_HOME': '/work/home/config',
               'XDG_CACHE_HOME': '/work/home/cache', 'XDG_DATA_HOME': '/work/home/data', 'XDG_STATE_HOME': '/work/home/state',
               'XDG_RUNTIME_DIR': '/work/run', 'TMPDIR': '/tmp', 'CI': 'true', 'PYTHONDONTWRITEBYTECODE': '1',
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'QT_SCALE_FACTOR': '1', 'QT_ACCESSIBILITY': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
               'CHOKIDAR_USEPOLLING': 'true', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus',
               'NO_PROXY': 'localhost,127.0.0.1'}
        env.update({'PLUGIN_ACTION_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        if args.qt_prefix:
            for key, name in (('LD_LIBRARY_PATH', 'lib'), ('QT_PLUGIN_PATH', 'plugins'), ('QML2_IMPORT_PATH', 'qml')):
                path = args.qt_prefix / name
                require(path.is_dir(), 'Qt prefix is missing ' + name)
                command += ['--ro-bind', str(path), '/qt/' + name]
                env[key] = '/qt/' + name
        elif args.gxtk7_import:
            imports, bernese = args.gxtk7_import
            module = (imports / 'QtQuick/Controls/Gxde').resolve(strict=True)
            require((module / 'qmldir').is_file() and bernese.is_file(), 'Installed GXTK7/Bernese inputs required')
            command += ['--ro-bind', str(module), '/gx/qml/QtQuick/Controls/Gxde',
                        '--ro-bind', str(bernese.resolve(strict=True)), '/gx/lib/' + bernese.name]
            env.update(QML_IMPORT_PATH='/gx/qml', LD_LIBRARY_PATH='/gx/lib:/gx/qml/QtQuick/Controls/Gxde')
        for key, value in env.items():
            command += ['--setenv', key, value]
        command += ['--', '/usr/bin/python3', '-B', '/tests/plugin_action/window.py',
                    '--app', '/app/gxde-aios-desktop', '--runtime', '/runtime', '--artifacts', '/artifacts', '--prepare',
                    *scenario_flags(args)]
        timed_out = False
        print('Plugin action evidence:', args.artifacts, flush=True)
        with (args.artifacts / 'launcher.log').open('wb') as log:
            # bwrap itself also gets a clean environment: no inherited preload hooks, proxy, bus or credentials.
            child = sp.Popen(command, cwd=args.artifacts, env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'},
                             stdout=log, stderr=sp.STDOUT, start_new_session=True)
            try:
                child.wait(timeout=180)
            except sp.TimeoutExpired:
                timed_out = True
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except sp.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
        exit_receipt = {'schemaVersion': 1, 'returncode': child.returncode, 'timedOut': timed_out,
                        'scope': 'private namespace supervisor; not natural Qt/DSH product exit',
                        'appSha256': digest(args.app), 'hostHarnessSha256': digest(tests / 'plugin_action/host.mjs'),
                        'windowHarnessSha256': digest(Path(__file__).resolve())}
        write_json(args.artifacts / 'launcher-exit.json', exit_receipt)
        result = load(result_file)
        require(not timed_out and child.returncode == 0 and result['status'] == 'passed',
                'Private native action proof failed; see result.json and launcher.log')
    except Exception as error:
        result = load(result_file)
        result['status'] = 'failed'
        result['launcherFailure'] = {'type': type(error).__name__,
                                      'check': str(error) if isinstance(error, AssertionError) else type(error).__name__}
        write_json(result_file, result)
        print(json.dumps(result['launcherFailure']), file=sys.stderr)
        return 1
    print('PASS: retired A action refused; only B pinned, both sessions read back' if args.session_switch
          else 'PASS: stale native actions inert; one committed pin, lost reply, explicit readback without replay' if args.stale
          else 'PASS: one physical native pin click, real authority transition, automatic refreshed document, clean host shutdown')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('app', 'runtime', 'artifacts'):
        parser.add_argument('--' + key, type=Path, required=True)
    sdk = parser.add_mutually_exclusive_group()
    sdk.add_argument('--qt-prefix', type=Path, help='Installed Qt prefix, if the ELF needs a non-system Qt')
    sdk.add_argument('--gxtk7-import', type=Path, nargs=2, metavar=('QML_ROOT', 'BERNESE_SONAME'),
                     help='Installed GXTK7 import root and matching Bernese SONAME file for system Qt')
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument('--stale', action='store_true', help='Real disable/drop/recovery and committed pin with lost acknowledgement')
    scenario.add_argument('--session-switch', action='store_true', help='Reject a retired native press in another session and compare both reopened panels')
    parser.add_argument('--prepare', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    args.app = args.app.resolve()
    args.runtime = args.runtime.resolve()
    args.artifacts = args.artifacts.absolute()
    if args.qt_prefix:
        args.qt_prefix = args.qt_prefix.resolve(strict=True)
    if args.prepare:
        prepare(args)
    if args.worker:
        return exercise(args)
    return launch(args)


if __name__ == '__main__':
    sys.exit(main())
