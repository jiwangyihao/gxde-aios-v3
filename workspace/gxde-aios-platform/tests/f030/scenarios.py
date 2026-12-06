#!/usr/bin/python3
"""Drive one owned F030 gesture; the outer runner independently audits D-Bus."""
import base64
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import traceback
from urllib.parse import unquote


EVIDENCE = Path('/evidence')
SERVICE = 'org.gxde.Portal'
OBJECT = '/org/gxde/Portal'
MODES = ('idle-refused', 'begin-denied', 'cancel-denied', 'cancel-ok', 'deliver')
STATUS_CODES = {'Ok', 'Unsupported', 'Denied', 'Cancelled', 'NotFound', 'Invalid',
                'Busy', 'Stopped', 'Failed'}
PEERS = {'source': ('F030 Source', 'org.gxde.F030.Source'),
         'target': ('F030 Native Receiver', 'org.gxde.F030.NativeReceiver')}
COUNTERS = {'consumer': ('shows', 'hides', 'starts', 'ends', 'drops', 'closed'),
            'source': ('presses', 'starts', 'finishes'),
            'target': ('enters', 'drops', 'reads', 'accepts')}
MAX_LOG = 16 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def facts(data):
    return {'length': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
            'bytes64': base64.b64encode(data).decode('ascii')}


def write_result(result):
    temporary = EVIDENCE / 'result.json.tmp'
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(EVIDENCE / 'result.json')


def identity(pid, executable):
    root = Path('/proc') / str(pid)
    uids = [int(value) for value in re.search(r'^Uid:\s+(.+)$',
                                            (root / 'status').read_text(), re.M)[1].split()]
    row = {'pid': pid, 'exe': os.readlink(root / 'exe'), 'uids': uids,
           'namespaces': {name: os.readlink(root / 'ns' / name) for name in ('pid', 'net')}}
    require(uids == [os.getuid()] * 4 and (root / 'exe').samefile(executable),
            f'foreign executable or uid: {row}')
    require(all(value == os.readlink('/proc/self/ns/' + name)
                for name, value in row['namespaces'].items()), f'foreign namespaces: {row}')
    return row


def socket_owner(address, pid):
    if not address.startswith('\0'):
        info = Path(address).lstat()
        require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(),
                f'not an owned socket: {address}')
    with socket.socket(socket.AF_UNIX) as endpoint:
        endpoint.settimeout(2)
        endpoint.connect(address)
        actual, uid, gid = struct.unpack('3i', endpoint.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    require(actual == pid and uid == os.getuid(), f'wrong socket peer: {address!r}')
    return {'pid': actual, 'uid': uid, 'gid': gid}


def until(predicate, description, seconds=4):
    deadline = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, description)
        time.sleep(.04)


class Participant:
    def __init__(self, scenario, name, argv, env):
        self.scenario, self.name = scenario, name
        self.buffer = bytearray()
        self.last = None
        self.stderr_path = EVIDENCE / (name + '.stderr')
        self.stdout_path = EVIDENCE / (name + '.stdout')
        self.stderr = self.stderr_path.open('wb')
        self.stdout = self.stdout_path.open('wb')
        try:
            self.process = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=self.stderr, bufsize=0)
        except BaseException:
            self.stdout.close()
            self.stderr.close()
            raise
        scenario.clients[name] = self
        os.set_blocking(self.process.stdout.fileno(), False)
        scenario.result['participants'][name] = {'pid': self.process.pid, 'argv': argv,
                                                'stdout': self.stdout_path.name,
                                                'stderr': self.stderr_path.name}
        scenario.save()
        scenario.result['participants'][name]['identity'] = identity(self.process.pid, argv[0])
        environment = Path(f'/proc/{self.process.pid}/environ').read_bytes().split(b'\0')
        injected = [value for value in environment if value.startswith(b'F030_TEXT=')]
        require(injected == ([b'F030_TEXT=' + scenario.payload] if name == 'source' else []),
                f'{name}: F030_TEXT is not confined to the actual source')

    def drain(self):
        while True:
            try:
                block = os.read(self.process.stdout.fileno(), 16384)
            except BlockingIOError:
                return
            if not block:
                return
            self.stdout.write(block)
            self.stdout.flush()
            self.buffer.extend(block)
            require(len(self.buffer) <= 65536, f'{self.name}: oversized IPC response')

    def send(self, command):
        self.drain()
        require(not self.buffer, f'{self.name}: unexpected extra stdout')
        require(self.process.poll() is None, f'{self.name} already exited: {self.process.returncode}')
        self.scenario.event('command', participant=self.name, command=command.decode().strip())
        self.process.stdin.write(command)
        self.process.stdin.flush()

    def reply(self):
        deadline = time.monotonic() + 4
        while b'\n' not in self.buffer:
            self.drain()
            if b'\n' in self.buffer:
                break
            require(self.process.poll() is None,
                    f'{self.name} exited before its reply: {self.process.returncode}')
            require(time.monotonic() < deadline, f'{self.name}: missing IPC reply')
            select.select([self.process.stdout], [], [], .04)
        line, _, rest = self.buffer.partition(b'\n')
        self.buffer = bytearray(rest)
        row = json.loads(line)
        require(isinstance(row, dict) and not self.buffer, f'{self.name}: malformed or extra IPC reply')
        self.last = row
        self.scenario.event('reply', participant=self.name, state=row)
        return row

    def request(self, command):
        self.send(command)
        return self.reply()

    def state(self):
        if self.name == 'pointer':
            return self.scenario.pointer('S')
        if self.name == 'consumer':
            return self.scenario.consumer('s')
        row = self.request(b's')
        role = 'native-target' if self.name == 'target' else 'source'
        require(row.get('e') == 'state' and row.get('pid') == self.process.pid
                and row.get('role') == role
                and row.get('qpa') == ('libwayland' if self.name == 'target' else 'wayland'),
                f'{self.name}: unauthenticated participant state')
        require((row.get('title'), row.get('appId')) == PEERS[self.name],
                f'{self.name}: changed window identity')
        for key in COUNTERS[self.name]:
            require(integer(row.get(key)) and row[key] >= 0, f'{self.name}: invalid {key}')
        self.scenario.result[self.name] = row
        return row

    def stop(self, cleanup=False):
        entry = self.scenario.result['exits'].setdefault(self.name, {
            'pid': self.process.pid, 'beforeQuit': self.process.poll(), 'quitRequested': False,
            'returncode': None, 'escalations': [], 'cleanup': cleanup})
        if self.process.poll() is None:
            try:
                self.send(b'Q\n' if self.name == 'pointer' else b'q')
                entry['quitRequested'] = True
                self.process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired, AssertionError) as error:
                entry['quitError'] = str(error)
                if self.process.poll() is None:
                    entry['escalations'].append('SIGTERM')
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        entry['escalations'].append('SIGKILL')
                        self.process.kill()
                        self.process.wait(timeout=1)
        entry['returncode'] = self.process.poll()
        self.drain()
        entry['trailingStdout'] = self.buffer.decode('utf-8', errors='replace')
        self.scenario.save()
        if not cleanup:
            require(entry['beforeQuit'] is None and entry['quitRequested']
                    and entry['returncode'] == 0 and not entry['escalations'],
                    f'{self.name}: did not exit normally: {entry}')

    def close(self):
        for stream in (self.process.stdin, self.process.stdout, self.stdout, self.stderr):
            stream.close()


class Scenario:
    def __init__(self, result):
        self.result = result
        self.mode = result['mode']
        self.clients = {}
        self.frozen = {}
        self.bus = self.api = self.portal = None
        self.owner = None
        self.point = None
        self.held = False
        self.presentation_guard = None
        self.text = 'F030 ' + secrets.token_hex(24) + ' — 原始 UTF-8 payload\nsecond line\n'
        self.payload = self.text.encode('utf-8')
        result['input'] = {**facts(self.payload), 'text': self.text, 'providedOnlyTo': 'source',
                           'environmentKey': 'F030_TEXT', 'gestureCount': 0, 'pointerCommands': [],
                           'press': {'requested': False, 'acknowledged': False},
                           'release': {'requested': False, 'acknowledged': False}}
        self.env = dict(os.environ)
        for name in ('F030_TEXT', 'DISPLAY', 'WAYLAND_SOCKET', 'WLR_BACKENDS', 'WLR_HEADLESS_OUTPUTS',
                     'WLR_WL_OUTPUTS', 'WLR_RENDERER', 'KYWC_RENDERER', 'WLR_XWAYLAND',
                     'LABWC_UPDATE_ACTIVATION_ENV'):
            self.env.pop(name, None)
        self.env['WAYLAND_DEBUG'] = 'client'
        self.events = (EVIDENCE / 'scenario-events.jsonl').open('w', encoding='utf-8')
        self.save()

    def save(self):
        write_result(self.result)

    def event(self, kind, **values):
        require(self.events.tell() < MAX_LOG, 'scenario event log exceeded its bound')
        self.events.write(json.dumps({'event': kind, 'atNs': time.time_ns(), **values},
                                     ensure_ascii=False) + '\n')
        self.events.flush()

    def same_owner(self):
        owner = str(self.api.GetNameOwner(SERVICE, timeout=2))
        pid = int(self.api.GetConnectionUnixProcessID(owner, timeout=2))
        require(owner == self.owner and pid == self.result['service']['pid'], 'native service owner changed')
        return owner

    def attest(self):
        self.result['currentStage'] = 'service-attestation'
        prepared = json.loads((EVIDENCE / 'identity.json').read_text())
        self.result['preparedIdentity'] = prepared
        require(prepared['mode'] == self.mode, 'prepared session mode differs from requested mode')
        expected = {'HOME': '/tmp/f030-home', 'XDG_RUNTIME_DIR': '/run/f030',
                    'WAYLAND_DISPLAY': 'wayland-0', 'QT_QPA_PLATFORM': 'wayland',
                    'XDG_CURRENT_DESKTOP': 'W5-F030', 'F030_CASE': 'batch'}
        require(all(os.environ.get(key) == value for key, value in expected.items())
                and not any(key in os.environ for key in ('F030_TEXT', 'DISPLAY', 'WAYLAND_SOCKET')),
                'not the prepared private fixture environment')
        for kind in ('pid', 'net'):
            outer = os.environ.get('F030_OUTER_' + kind.upper())
            require(outer and outer != os.readlink('/proc/self/ns/' + kind),
                    f'no private {kind} namespace')
        runtime = Path('/run/f030').lstat()
        require(stat.S_ISDIR(runtime.st_mode) and runtime.st_uid == os.getuid()
                and stat.S_IMODE(runtime.st_mode) == 0o700, 'runtime directory is not private')
        dbus = importlib.import_module('dbus')
        self.bus = dbus.SessionBus(private=True)
        self.api = dbus.Interface(self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                                    introspect=False), 'org.freedesktop.DBus')
        address = os.environ['DBUS_SESSION_BUS_ADDRESS']
        require(address == prepared['bus']['address'] and address.startswith('unix:') and ';' not in address,
                'private bus address differs from supervisor identity')
        options = dict(part.split('=', 1) for part in address[5:].split(','))
        endpoint = unquote(options['path']) if 'path' in options else '\0' + unquote(options['abstract'])
        bus_pid = int(self.api.GetConnectionUnixProcessID('org.freedesktop.DBus', timeout=2))
        require(bus_pid == prepared['bus']['pid'], 'different session bus process')
        self.result['bus'] = {**identity(bus_pid, '/usr/bin/dbus-daemon'), 'address': address,
                              'observer': str(self.bus.get_unique_name()), 'socket': socket_owner(endpoint, bus_pid)}
        self.owner = str(self.api.GetNameOwner(SERVICE, timeout=2))
        pid = int(self.api.GetConnectionUnixProcessID(self.owner, timeout=2))
        uid = int(self.api.GetConnectionUnixUser(self.owner, timeout=2))
        self.result['owner'] = self.owner
        self.result['service'] = {**identity(pid, '/gx/usr/bin/gxde-wlcom'), 'busName': self.owner, 'uid': uid}
        require(self.owner == prepared['portal']['busName'] and pid == prepared['portal']['pid']
                == prepared['compositor']['pid'] and uid == os.getuid(), 'Portal is not the prepared real compositor')
        require(prepared['compositor']['socket'] == '/run/f030/wayland-0', 'unexpected private compositor socket')
        self.result['compositorSocket'] = socket_owner(prepared['compositor']['socket'], pid)
        parent = prepared['parent']
        self.result['parent'] = {**identity(parent['pid'], '/lab/usr/bin/labwc'),
                                 'socket': socket_owner(parent['socket'], parent['pid'])}
        self.portal = dbus.Interface(self.bus.get_object(self.owner, OBJECT, introspect=False), SERVICE)
        require(not self.native('ListWindows') and not self.native('GetLayout'),
                'fresh compositor already has windows or an overview')
        self.output_geometry()
        self.complete('service-ready', self.observe())

    def output_geometry(self):
        command = {'argv': ['/lab/usr/bin/wayland-info'], 'returncode': None,
                   'stdout': 'wayland-info.stdout', 'stderr': 'wayland-info.stderr'}
        self.result['commands'].append(command)
        with (EVIDENCE / command['stdout']).open('wb') as out, (EVIDENCE / command['stderr']).open('wb') as err:
            process = subprocess.Popen(command['argv'], env=self.env, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
            try:
                process.wait(timeout=4)
            finally:
                if process.poll() is None:
                    command['timedOut'] = True
                    process.kill()
                    process.wait(timeout=1)
                command['returncode'] = process.returncode
                self.save()
        require(command['returncode'] == 0 and not command.get('timedOut'), 'native output query failed')
        path = EVIDENCE / command['stdout']
        require(path.stat().st_size <= MAX_LOG, 'native output query log exceeded its bound')
        text = path.read_text()
        outputs = len(re.findall(r"(?m)^interface: 'wl_output',", text))
        positions = re.findall(r'logical_x:\s*(-?\d+)\s*,\s*logical_y:\s*(-?\d+)', text)
        sizes = re.findall(r'logical_width:\s*(\d+)\s*,\s*logical_height:\s*(\d+)', text)
        self.result['output'] = {'count': outputs, 'positions': positions, 'sizes': sizes}
        require(outputs == 1 and positions == [('0', '0')] and sizes == [('1280', '720')],
                'the owned output is not one 1280x720 logical output at 0,0')

    def native(self, method):
        require(method in ('ListWindows', 'GetLayout'), 'controller may only query native geometry')
        self.same_owner()
        rows = []
        for values in getattr(self.portal, method)(timeout=2):
            require(len(values) == 7 and all(isinstance(value, str) for value in values[:3])
                    and all(integer(value) for value in values[3:]), f'{method}: malformed window row')
            uuid, title, app_id = map(str, values[:3])
            x, y, width, height = map(int, values[3:])
            require(uuid and width > 0 and height > 0, f'{method}: invalid UUID or geometry')
            rows.append({'uuid': uuid, 'title': title, 'appId': app_id,
                         'x': x, 'y': y, 'width': width, 'height': height})
        require(len({row['uuid'] for row in rows}) == len(rows), f'{method}: duplicate UUIDs')
        self.event('native-query', method=method, owner=self.owner, rows=rows)
        self.result['lastNative'][method] = rows
        if method == 'GetLayout' and self.presentation_guard and self.presentation_guard['emptyLayout']:
            require(not rows, 'native layout appeared after refusal or confirmed cancellation')
        return rows

    def consumer(self, command):
        client = self.clients['consumer']
        operation = {None: 'ready', 's': 'state', 'b': 'show', 'h': 'hide', 'r': 'replace'}[command]
        if command != 's':
            self.result['currentStage'] = 'consumer-' + operation
            self.save()
        row = client.reply() if command is None else client.request(command.encode())
        self.result['consumer'] = row
        if command != 's':
            self.result['probe'].append({'command': command, 'atNs': time.time_ns(), 'reply': row})
            self.save()
        require(row.get('e') == 'state' and row.get('op') == operation and row.get('pid') == client.process.pid,
                'consumer did not return one attributable state for its operation')
        for field in ('visible', 'exposed'):
            require(type(row.get(field)) is bool, f'consumer omitted {field}')
        for field in COUNTERS['consumer']:
            require(integer(row.get(field)) and row[field] >= 0, f'consumer omitted {field}')
        require('lastCode' in row and row['lastCode'] in STATUS_CODES | {None}
                and (command != 'b' or row['lastCode'] is not None)
                and 'lastReason' in row and isinstance(row['lastReason'], str), 'malformed consumer show Status')
        name = row.get('busName')
        require(isinstance(name, str) and name.startswith(':')
                and int(self.api.GetConnectionUnixProcessID(name, timeout=2)) == client.process.pid
                and int(self.api.GetConnectionUnixUser(name, timeout=2)) == os.getuid(),
                'consumer unique bus name does not belong to the probe PID')
        if self.result['consumerBus'] is not None:
            require(name == self.result['consumerBus'], 'consumer bus identity changed')
        self.result.update(consumerBus=name, consumerPid=client.process.pid)
        self.same_owner()
        self.check_hidden(row)
        return row

    def forbid_remap(self, shows, hides, empty_layout):
        self.presentation_guard = {'shows': shows, 'hides': hides, 'emptyLayout': empty_layout,
                                   'armedAtNs': time.time_ns()}
        self.result['presentationInvariant'] = self.presentation_guard
        self.check_hidden(self.result['consumer'])
        self.save()

    def check_hidden(self, state):
        # Apply to every subsequent live reply, including release and shutdown
        # observations, not just the immediate show/hide checkpoint.
        if self.presentation_guard is not None:
            require(self.hidden(state)
                    and state['shows'] == self.presentation_guard['shows']
                    and state['hides'] == self.presentation_guard['hides'],
                    'consumer mapped or remapped after refusal/local hide')

    def pointer(self, operation, *coordinates):
        require(operation in ('S', 'M', 'D', 'U'), 'unsupported pointer operation')
        if operation == 'M':
            require(len(coordinates) == 2 and all(integer(value) for value in coordinates)
                    and 0 <= coordinates[0] < 1280 and 0 <= coordinates[1] < 720,
                    'pointer would leave the attested private output')
        if operation == 'D':
            require(not self.held and not self.result['input']['press']['requested'], 'refusing a second gesture')
            self.result['input']['press'].update(requested=True, requestedAtNs=time.time_ns(), point=self.point)
            self.save()
        if operation == 'U':
            require(self.held and not self.result['input']['release']['requested'], 'refusing a replayed release')
            self.result['input']['release'].update(requested=True, requestedAtNs=time.time_ns(), point=self.point)
            self.save()
        command = (' '.join(map(str, (operation, *coordinates))) + '\n').encode()
        row = self.clients['pointer'].request(command)
        self.result['input']['pointerCommands'].append({'command': command.decode().strip(), 'reply': row,
                                                       'atNs': time.time_ns()})
        require(row.get('ok') is True and row.get('op') == operation and type(row.get('held')) is bool,
                'pointer did not acknowledge the original gesture operation')
        if operation in ('D', 'U'):
            require(row['held'] is (operation == 'D'), 'pointer button state disagrees with operation')
        elif operation == 'M':
            require(row['held'] is self.held, 'pointer move changed the held button')
            self.point = list(coordinates)
        self.held = row['held']
        if operation == 'D':
            self.result['input']['gestureCount'] += 1
            self.result['input']['press'].update(acknowledged=True, acknowledgedAtNs=time.time_ns())
        if operation == 'U':
            self.result['input']['release'].update(acknowledged=True, acknowledgedAtNs=time.time_ns())
        if operation != 'S':
            self.save()
        return row

    def observe(self):
        row = {'atNs': time.time_ns(), 'consumer': None, 'source': None, 'target': None, 'pointer': None,
               'fresh': {}, 'native': {}, 'counts': {}, 'processes': {}}
        self.result['lastObservation'] = row
        for name, client in self.clients.items():
            code = client.process.poll()
            row['processes'][name] = {'pid': client.process.pid, 'returncode': code}
            row['fresh'][name] = code is None
            row[name] = client.state() if code is None else client.last
            if name in COUNTERS and row[name] is not None:
                row['counts'][name] = {key: row[name].get(key) for key in COUNTERS[name]}
        if self.portal is not None:
            row['native'] = {method: self.native(method) for method in ('ListWindows', 'GetLayout')}
            row['counts']['native'] = {method: len(values) for method, values in row['native'].items()}
        row['logBytes'] = {name: client.stderr_path.stat().st_size for name, client in self.clients.items()}
        self.event('observation', state=row)
        return row

    def complete(self, name, row):
        row['stage'] = name
        self.result['steps'].append(row)
        self.result['lastCompletedStage'] = name
        self.result['currentStage'] = None
        self.save()
        return row

    def stage(self, name, validate):
        self.result['currentStage'] = name
        self.save()

        def sample():
            row = self.observe()
            require(all(item['returncode'] is None for item in row['processes'].values()),
                    f'{name}: a participant exited during the scenario')
            return row if validate(row) else None

        return self.complete(name, until(sample, name + ': required state did not settle'))

    def owned(self, row):
        windows = row['native']['ListWindows']
        require({value['uuid'] for value in windows} == {value['uuid'] for value in self.frozen.values()},
                'native window set changed outside owned peers')
        known = {value['uuid']: value for value in self.frozen.values()}
        for method, values in row['native'].items():
            for value in values:
                original = known.get(value['uuid'])
                require(original is not None and value['title'] == original['title']
                        and value['appId'] in ((original['appId'], '') if method == 'GetLayout' else (original['appId'],)),
                        'native row is not the frozen owned window')

    @staticmethod
    def unread(row, unvisited=False):
        require(row['drops'] == row['reads'] == row['accepts'] == 0
                and row.get('bytes64') is None and row.get('receivedMime') is None
                and row.get('backend') is None and row.get('error') is None,
                'receiver dropped, read, or accepted bytes before authorized release')
        if unvisited:
            require(row['enters'] == 0 and row['willing'] is False, 'negative case visited the target')

    @staticmethod
    def hidden(row):
        return row['visible'] is False and row['exposed'] is False

    def still_held(self, row):
        source = row['source']
        require(row['pointer']['held'] is True and source['presses'] == source['starts'] == 1
                and source['finishes'] == 0 and source['dragging'] is True, 'original source gesture was lost or replaced')

    @staticmethod
    def layout_signature(rows):
        return sorted((row['uuid'], row['x'], row['y'], row['width'], row['height']) for row in rows)

    def start(self):
        self.attest()
        Participant(self, 'consumer', ['/probe/consumer'], self.env)
        ready = self.consumer(None)
        require(self.hidden(ready) and ready['lastCode'] is None
                and all(ready[key] == 0 for key in COUNTERS['consumer']), 'consumer did not begin hidden and idle')
        self.complete('consumer-ready', self.observe())
        for name, argument in (('target', 'native-target'), ('source', 'source')):
            env = {**self.env, 'F030_TEXT': self.text} if name == 'source' else self.env
            client = Participant(self, name, ['/probe/peer', argument], env)
            until(lambda: (row if (row := client.state())['visible'] and row['exposed'] else None),
                  name + ': native buffer did not become exposed')

            def locate():
                rows = self.native('ListWindows')
                matches = [row for row in rows if (row['title'], row['appId']) == PEERS[name]]
                require(len(matches) <= 1, name + ': ambiguous native UUID')
                return matches[0] if matches else None

            self.frozen[name] = {**until(locate, name + ': no native UUID'), 'pid': client.process.pid}
            self.result['frozenIdentity'] = dict(self.frozen)
        source = self.clients['source'].last
        raw = base64.b64decode(source['originalBytes64'], validate=True)
        self.result['sourceOriginal'] = {key: source.get(key) for key in
                                         ('originalMime', 'originalBytes64', 'originalSha256', 'originalLength')}
        require(raw == self.payload and source['originalSha256'] == facts(raw)['sha256']
                and source['originalLength'] == len(raw) and source['originalMime'] == 'text/plain',
                'actual source MIME/bytes do not match the source-only random input')
        self.result['input']['sourcePid'] = self.clients['source'].process.pid
        Participant(self, 'pointer', ['/probe/pointer'], self.env)
        require(self.pointer('S')['held'] is False, 'private pointer began with a held button')
        self.pointer('M', 0, 0)

        def idle(row):
            self.owned(row)
            self.unread(row['target'], unvisited=True)
            require(all(row['source'][key] == 0 for key in COUNTERS['source'])
                    and all(row['consumer'][key] == 0 for key in COUNTERS['consumer'])
                    and not row['native']['GetLayout'], 'participants did not start idle')
            return self.hidden(row['consumer'])

        self.stage('participants-ready', idle)

    def begin_gesture(self):
        self.result['currentStage'] = 'source-press'
        rows = self.native('ListWindows')
        geometry = next(row for row in rows if row['uuid'] == self.frozen['source']['uuid'])
        x, y = geometry['x'] + geometry['width'] // 2, geometry['y'] + geometry['height'] // 2
        distance = min(64, geometry['width'] // 4)
        require(distance >= 24 and x + distance < geometry['x'] + geometry['width'], 'source has no bounded drag path')
        self.result['input']['sourceGeometry'] = geometry
        self.pointer('M', x, y)
        self.pointer('D')

        def pressed(row):
            self.owned(row)
            self.unread(row['target'], unvisited=True)
            require(row['source']['presses'] <= 1 and row['source']['starts'] == row['source']['finishes'] == 0,
                    'source press started an unexpected drag')
            return row['source']['presses'] == 1

        self.stage('source-pressed', pressed)
        self.pointer('M', x + distance, y)
        self.result['input']['heldSourcePoint'] = list(self.point)

        def started(row):
            self.owned(row)
            self.unread(row['target'], unvisited=True)
            require(row['source']['starts'] <= 1 and row['source']['finishes'] == 0
                    and row['consumer']['starts'] <= 1 and row['consumer']['ends'] == 0
                    and self.hidden(row['consumer']) and not row['native']['GetLayout'],
                    'drag started a presentation without the explicit production show')
            if row['source']['starts'] != 1 or row['consumer']['starts'] != 1:
                return False
            self.still_held(row)
            return True

        self.stage('source-drag-held', started)

    def refusal(self):
        show = self.consumer('b')
        require(show['lastCode'] == 'Denied' and show['lastReason'], 'production show did not preserve its Denied result')
        self.forbid_remap(shows=0, hides=0, empty_layout=True)

        def refused(row):
            self.owned(row)
            self.unread(row['target'], unvisited=True)
            consumer = row['consumer']
            require(consumer['drops'] == 0 and consumer['lastCode'] == show['lastCode']
                    and consumer['lastReason'] == show['lastReason'],
                    'refusal changed its show result or emitted a drop')
            if self.mode == 'idle-refused':
                require(all(row['source'][key] == 0 for key in COUNTERS['source'])
                        and all(consumer[key] == 0 for key in COUNTERS['consumer'])
                        and row['pointer']['held'] is False, 'idle refusal manufactured a drag')
            else:
                self.still_held(row)
            return self.hidden(consumer)

        self.stage('show-refused', refused)
        # Observe more than the immediate IPC reply without retrying show.
        time.sleep(.12)
        self.stage('refusal-remained-hidden', refused)
        if self.mode != 'idle-refused':
            self.release_negative()

    def grant(self):
        show = self.consumer('b')
        require(show['lastCode'] == 'Ok', 'real active gesture did not receive a successful production show')
        previous = None

        def granted(row):
            nonlocal previous
            self.owned(row)
            self.still_held(row)
            self.unread(row['target'], unvisited=True)
            consumer = row['consumer']
            require(consumer['shows'] <= 1 and consumer['starts'] == 1 and consumer['ends'] == 0
                    and consumer['drops'] == 0, 'unexpected production grant lifecycle')
            layout = row['native']['GetLayout']
            signature = self.layout_signature(layout)
            target = next((value for value in layout if value['uuid'] == self.frozen['target']['uuid']), None)
            stable = bool(target) and signature == previous
            previous = signature
            return (stable and consumer['visible'] and consumer['exposed'] and consumer['shows'] == 1)

        row = self.stage('grant-overview-visible', granted)
        self.result['grantedLayout'] = row['native']['GetLayout']
        self.save()
        return row

    def cancel(self, granted):
        if self.mode == 'cancel-denied':
            # Set up a genuinely neutral release *while the original grant is live*.
            # No move, retry, or redirected input is permitted after the refusal.
            geom = self.result['input']['sourceGeometry']
            avoid = granted['native']['GetLayout'] + [self.frozen['target']]
            def midpoints(axis, extent):
                lo, hi = geom[axis], geom[axis] + geom[extent]
                cuts = sorted({lo, hi} | {v for r in avoid for v in (r[axis], r[axis]+r[extent]) if lo < v < hi})
                return [(a+b)//2 for a,b in zip(cuts,cuts[1:]) if b-a >= 4]
            def neutral(point):
                x,y = point
                return not any(r['x'] <= x < r['x']+r['width'] and r['y'] <= y < r['y']+r['height'] for r in avoid)
            point = self.point
            if not neutral(point):
                point = next(([x,y] for y in midpoints('y','height') for x in midpoints('x','width') if neutral((x,y))), None)
                require(point is not None, 'no neutral position inside the source for this grant')
                self.pointer('M', *point)
            live = self.observe()
            self.owned(live)
            self.still_held(live)
            self.unread(live['target'], unvisited=True)
            require(self.layout_signature(live['native']['GetLayout']) == self.layout_signature(granted['native']['GetLayout']),
                    'layout changed before the cancellation request')
            self.result['input']['stationaryReleasePoint'] = list(point)
            self.complete('neutral-point-before-cancel', live)
        before = granted['consumer']
        hidden = self.consumer('h')
        require((hidden['lastCode'], hidden['lastReason']) == (before['lastCode'], before['lastReason']),
                'void hide rewrote the last show Status')
        signature = self.layout_signature(granted['native']['GetLayout'])

        def cancelled(row):
            self.owned(row)
            self.still_held(row)
            self.unread(row['target'], unvisited=True)
            consumer = row['consumer']
            require(consumer['shows'] == 1 and consumer['hides'] <= 1,
                    'hide remapped the overlay or repeated a local transition')
            if self.mode == 'cancel-denied':
                require(self.layout_signature(row['native']['GetLayout']) == signature,
                        'denied cancellation did not leave the same real remote layout')
            elif row['native']['GetLayout']:
                return False
            return self.hidden(consumer) and consumer['hides'] == 1

        self.stage('cancel-denied-layout-retained' if self.mode == 'cancel-denied' else 'cancel-ok-layout-retired', cancelled)
        self.forbid_remap(shows=1, hides=1, empty_layout=self.mode == 'cancel-ok')
        if self.mode == 'cancel-denied':
            for suffix in ('same-adapter', 'replacement-adapter'):
                if suffix == 'replacement-adapter':
                    previous = self.result['consumer']
                    replacement = self.consumer('r')
                    require(self.hidden(replacement)
                            and (replacement['lastCode'], replacement['lastReason'])
                            == (previous['lastCode'], previous['lastReason']),
                            'replacing a hidden adapter changed the last show result or mapped the host')
                    self.stage('hidden-adapter-replaced', cancelled)
                blocked = self.consumer('b')
                require(blocked['lastCode'] != 'Ok' and 'CancelPortal' in blocked['lastReason'],
                        'same-owner show did not report the unresolved CancelPortal failure')
                self.stage('show-blocked-' + suffix, cancelled)
        self.release_negative()

    def release_negative(self):
        # Never move toward a target, close/recreate a source, or replay the gesture.
        row = self.observe()
        self.still_held(row)
        self.unread(row['target'], unvisited=True)
        geometry = self.result['input']['sourceGeometry']
        require(self.point == self.result['input'].get('stationaryReleasePoint', self.result['input']['heldSourcePoint'])
                and geometry['x'] <= self.point[0] < geometry['x'] + geometry['width']
                and geometry['y'] <= self.point[1] < geometry['y'] + geometry['height'],
                'negative release moved away from the original held source point')
        for tile in row['native']['GetLayout']:
            if tile['uuid'] == self.frozen['target']['uuid']:
                require(not (tile['x'] <= self.point[0] < tile['x'] + tile['width']
                             and tile['y'] <= self.point[1] < tile['y'] + tile['height']),
                        'stationary release point lies on the receiver thumbnail; no alternate route is permitted')
        self.complete('negative-before-original-release', row)
        self.pointer('U')
        self.finish_gesture(delivered=False)

    def deliver(self):
        layout = self.native('GetLayout')
        tile = next((row for row in layout if row['uuid'] == self.frozen['target']['uuid']), None)
        require(tile is not None and 0 <= tile['x'] < tile['x'] + tile['width'] <= 1280
                and 0 <= tile['y'] < tile['y'] + tile['height'] <= 720,
                'owned receiver thumbnail is absent or outside the actual output')
        point = (tile['x'] + tile['width'] // 2, tile['y'] + tile['height'] // 2)
        self.result['destination'] = {'tile': tile, 'point': point, 'layout': layout}
        self.pointer('M', *point)

        def willing(row):
            self.owned(row)
            self.still_held(row)
            self.unread(row['target'])
            require(row['consumer']['starts'] == 1 and row['consumer']['ends'] == row['consumer']['drops'] == 0,
                    'consumer reported completion before the original release')
            target = row['target']
            if not target['willing'] or target['enters'] == 0:
                return False
            formats = target.get('offeredFormats')
            require(target.get('formatSource') == 'wl_data_offer.offer' and isinstance(formats, list)
                    and target.get('offeredMime') in formats
                    and target['offeredMime'].split(';', 1)[0].strip().lower() == 'text/plain',
                    'receiver did not negotiate an actual text MIME offer')
            return True

        before = self.stage('receiver-willing-zero-reads', willing)
        self.result['beforeRelease'] = before
        self.pointer('U')

        def received(row):
            target = row['target']
            require(all(target[key] <= 1 for key in ('drops', 'reads', 'accepts'))
                    and target.get('error') is None, 'duplicate or failed native receiver operation')
            backend = target.get('backend') or {}
            require(not backend.get('error'), 'native pipe receive failed')
            return target['drops'] == target['reads'] == target['accepts'] == 1 and backend.get('eof') is True

        row = self.stage('receiver-read-original-through-eof', received)
        target, receipt = row['target'], row['target']['backend']
        raw = base64.b64decode(receipt['bytes64'], validate=True)
        proof = {'state': target, 'actual': facts(raw), 'exactBytes': raw == self.payload,
                 'eof': receipt.get('eof'), 'wireBindingVerified': False}
        self.result['delivery'] = proof
        (EVIDENCE / 'receiver.bin').write_bytes(raw)
        self.save()
        require(raw == self.payload and receipt.get('method') == 'wl_data_offer.receive'
                and receipt.get('drop') == receipt.get('reads') == 1 and receipt.get('error') is None
                and receipt.get('length') == len(raw) and receipt.get('sha256') == facts(raw)['sha256']
                and target['bytes64'] == receipt['bytes64'] and target['sha256'] == receipt['sha256']
                and target['length'] == len(raw) and target['receivedMime'] == receipt.get('mime')
                and receipt['mime'].split(';', 1)[0].strip().lower() == 'text/plain',
                'native receiver bytes, digest, MIME, or EOF do not prove the original transfer')
        self.finish_gesture(delivered=True)

    def finish_gesture(self, delivered):
        def finished(row):
            self.owned(row)
            source, consumer = row['source'], row['consumer']
            require(source['presses'] == source['starts'] == 1 and source['finishes'] <= 1
                    and consumer['starts'] == 1 and consumer['ends'] <= 1 and consumer['drops'] <= 1
                    and row['pointer']['held'] is False, 'gesture lifecycle was repeated or lost')
            if not delivered:
                self.unread(row['target'], unvisited=True)
            if delivered and row['native']['GetLayout']:
                return False
            return source['finishes'] == consumer['ends'] == 1 and source['dragging'] is False

        self.stage('original-gesture-finished', finished)

    def normal_exit(self):
        row = self.observe()
        if self.mode != 'deliver':
            self.unread(row['target'], unvisited=True)
        self.complete('before-normal-exit', row)
        # Keep the receiver alive through source and consumer shutdown, and sample
        # it again immediately before its own normal quit. No release is synthesized.
        for name in ('source', 'consumer', 'target', 'pointer'):
            if name == 'target':
                target = self.clients[name].state()
                if self.mode != 'deliver':
                    self.unread(target, unvisited=True)
                else:
                    require(target['drops'] == target['reads'] == target['accepts'] == 1,
                            'receiver counts changed during sender/consumer shutdown')
                self.result['targetBeforeExit'] = target
            self.clients[name].stop()
            self.complete(name + '-normal-exit', self.observe())

    def run(self):
        self.start()
        if self.mode != 'idle-refused':
            self.begin_gesture()
        if self.mode in ('idle-refused', 'begin-denied'):
            self.refusal()
        else:
            granted = self.grant()
            if self.mode == 'deliver':
                self.deliver()
            else:
                self.cancel(granted)
        self.normal_exit()
        self.verify_traces()
        self.result['behaviorPassed'] = True
        self.result['passed'] = True
        self.complete('behavior-complete', dict(self.result['lastObservation']))

    def verify_traces(self):
        traces = {name: wayland_trace(client.stderr_path) for name, client in self.clients.items()}
        self.result['wayland'] = traces
        ready = next(row for row in self.result['steps'] if row['stage'] == 'participants-ready')
        setup, forbidden = [], []
        for role, trace in traces.items():
            for request in trace['sideEffects']:
                # The Qt source requests activation when mapping its own initial toplevel.
                # Never exempt the consumer, clipboard requests, or anything during the case.
                initial = (role == 'source' and request['interface'] == 'xdg_activation_v1'
                           and request['method'] == 'activate' and request['offset'] < ready['logBytes'][role])
                (setup if initial else forbidden).append({'role': role, **request})
        self.result['coverage']['participantWaylandClipboardActivation'] = {
            'scope': 'all owned participant requests; source initial map reported separately',
            'complete': all(trace['complete'] for trace in traces.values()),
            'readyOffsets': ready['logBytes'], 'initialSourceActivation': setup, 'forbidden': forbidden}
        self.save()
        require(all(trace['complete'] for trace in traces.values()) and not forbidden,
                'incomplete trace or unauthorized clipboard/activation request')
        target = traces['target']
        if self.mode != 'deliver':
            require(not target['drops'] and not target['receives'] and not traces['source']['sends'],
                    'negative case performed a native drop or payload transfer before normal exit')
            return
        receipt = self.result['delivery']['state']['backend']
        require(len(target['drops']) == len(target['receives']) == 1,
                'receiver wire trace is not exactly one drop followed by one receive')
        drop, receive = target['drops'][0], target['receives'][0]
        require(drop['offerId'] == receipt.get('offerId') == receive['id']
                and drop['id'] == receipt.get('deviceId') and drop['line'] < receive['line']
                and drop['offset'] >= self.result['beforeRelease']['logBytes']['target']
                and receive['strings'] == [receipt.get('mime')]
                and receipt['mime'] in drop['formats'] and receive['request']
                and drop['enter'] is not None, 'receive is not bound to the released native offer/drop')
        wire_fd = re.search(r'\bfd\s+(\d+)', receive['arguments'])
        require(wire_fd and all(integer(receipt.get(key)) and receipt[key] >= 0
                                for key in ('readFd', 'receiveFd', 'pipeDevice', 'pipeInode'))
                and receipt['readFd'] != receipt['receiveFd'] and receipt['pipeInode'] > 0,
                'native pipe receipt lacks actual FIFO/descriptor identity')
        sends = traces['source']['sends']
        require(len(sends) == 1 and sends[0]['strings'] == [receipt['mime']],
                'source wire trace does not contain the single actual MIME send')
        self.result['delivery'].update(wireBindingVerified=True, drop=drop, receive=receive,
                                       sourceSend=sends[0], wireFd=int(wire_fd[1]))
        self.result['coverage']['receiverBytes'] = 'exact-original-single-drop-read-to-eof'

    def cleanup(self):
        # On a failed held case stop the source first. Do not choose a new route
        # or manufacture a release that could turn a failed refusal into delivery.
        self.result['preCleanupExits'] = {name: client.process.poll() for name, client in self.clients.items()}
        for name in ('source', 'consumer', 'target', 'pointer'):
            client = self.clients.get(name)
            if client is None:
                continue
            try:
                if client.process.poll() is None or name not in self.result['exits']:
                    client.stop(cleanup=True)
                client.close()
            except Exception as error:
                self.result['cleanupErrors'].append(f'{name}: {type(error).__name__}: {error}')
        if self.bus is not None:
            self.bus.close()
        self.events.close()


def wayland_trace(path):
    result = {'path': path.name, 'bytes': path.stat().st_size, 'complete': False,
              'protocolEvents': 0, 'registryRequests': 0,
              'drops': [], 'receives': [], 'sends': [], 'sideEffects': []}
    if result['bytes'] > MAX_LOG:
        result['error'] = 'trace exceeds evidence parsing bound; original log retained'
        return result
    pattern = re.compile(r'\b([a-z][a-z0-9_]+)[@#](\d+)\.(\w+)\((.*)\)')
    offers, entered = {}, {}
    with path.open('rb') as stream:
        line_number = 0
        while True:
            offset = stream.tell()
            raw = stream.readline()
            if not raw:
                break
            line_number += 1
            text = raw.decode('utf-8', errors='replace')
            match = pattern.search(text)
            if not match:
                continue
            interface, object_id, method, arguments = match.groups()
            row = {'line': line_number, 'offset': offset, 'interface': interface, 'id': int(object_id),
                   'method': method, 'arguments': arguments, 'request': '->' in text[:match.start()],
                   'strings': [json.loads(value) for value in re.findall(r'"(?:[^"\\]|\\.)*"', arguments)]}
            result['protocolEvents'] += 1
            if row['request'] and interface == 'wl_display' and method == 'get_registry':
                result['registryRequests'] += 1
            if row['request'] and method in ('set_selection', 'set_primary_selection', 'activate', 'request_activate'):
                result['sideEffects'].append(row)
            if interface == 'wl_data_offer':
                if method == 'offer':
                    offers.setdefault(row['id'], []).extend(row['strings'])
                elif method == 'receive' and row['request']:
                    result['receives'].append(row)
                elif method == 'destroy':
                    offers.pop(row['id'], None)
            elif interface == 'wl_data_device':
                if method == 'data_offer':
                    offered = re.search(r'wl_data_offer[@#](\d+)', arguments)
                    if offered:
                        offers[int(offered[1])] = []
                elif method == 'enter':
                    offered = re.search(r'wl_data_offer[@#](\d+)', arguments)
                    entered[row['id']] = (int(offered[1]) if offered else None, row)
                elif method == 'leave':
                    entered.pop(row['id'], None)
                elif method == 'drop' and not row['request']:
                    offer_id, enter = entered.get(row['id'], (None, None))
                    result['drops'].append({**row, 'offerId': offer_id, 'enter': enter,
                                             'formats': list(offers.get(offer_id, []))})
            elif interface == 'wl_data_source' and method == 'send' and not row['request']:
                result['sends'].append(row)
    result['complete'] = result['registryRequests'] > 0
    return result


def main():
    mode = sys.argv[1] if len(sys.argv) == 2 else None
    EVIDENCE.mkdir(exist_ok=True)
    result = {'case': 'F030', 'mode': mode, 'passed': False, 'behaviorPassed': False,
              'exitCode': 1, 'consumerBus': None, 'consumerPid': None, 'owner': None,
              'startedAtNs': time.time_ns(), 'finishedAtNs': None, 'error': None,
              'lastCompletedStage': None, 'currentStage': 'initialization', 'input': None,
              'consumer': None, 'source': None, 'target': None, 'probe': [], 'steps': [],
              'participants': {}, 'lastNative': {}, 'commands': [], 'exits': {}, 'cleanupErrors': [],
              'coverage': {'scope': 'participant behavior only; independent wire audit is required',
                           'busAudit': 'external-after-final-monitor-barrier', 'receiverBytes': 'not-observed'}}
    write_result(result)
    scenario = None

    def interrupted(number, _frame):
        raise InterruptedError(f'scenario interrupted by signal {number}')

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        require(mode in MODES, 'usage: scenarios.py ' + '|'.join(MODES))
        scenario = Scenario(result)
        scenario.run()
        result['exitCode'] = 0
    except Exception as error:
        result.update(passed=False, behaviorPassed=False, exitCode=1,
                      error=f'{type(error).__name__}: {error}')
        (EVIDENCE / 'scenario-error.txt').write_text(traceback.format_exc(), encoding='utf-8')
    finally:
        write_result(result)
        if scenario is not None:
            try:
                scenario.cleanup()
            except Exception as error:
                result['cleanupErrors'].append(f'{type(error).__name__}: {error}')
        if result['cleanupErrors']:
            result.update(passed=False, behaviorPassed=False, exitCode=1)
        result['finishedAtNs'] = time.time_ns()
        write_result(result)
    print(json.dumps({key: result[key] for key in
                      ('mode', 'passed', 'exitCode', 'consumerBus', 'consumerPid', 'owner', 'lastCompletedStage', 'error')}),
          flush=True)
    return result['exitCode']


if __name__ == '__main__':
    sys.exit(main())
