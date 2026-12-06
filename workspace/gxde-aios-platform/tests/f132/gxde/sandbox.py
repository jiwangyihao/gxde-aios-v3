#!/usr/bin/python3
"""Supervise one F132 native two-output case in the launcher's private namespaces."""
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import traceback
import uuid


EVIDENCE = Path('/evidence')
SERVICE = 'org.gxde.Portal'
BUS_SOCKET = '/run/f132/bus'
BUS_ADDRESS = 'unix:path=' + BUS_SOCKET
BARRIER_PATH = '/org/gxde/F132/Barrier'
BARRIER_INTERFACE = 'org.gxde.F132.Barrier'
NAMESPACES = ('pid', 'net', 'mnt', 'ipc', 'uts', 'user')
SERVICES = ('dbus-daemon', 'dbus-monitor', 'parent', 'compositor')
BINARIES = {'source': '/probe/source', 'target': '/probe/target',
            'pointer': '/probe/pointer', 'consumer': '/probe/consumer',
            'parent': '/lab/usr/bin/labwc', 'compositor': '/gx/usr/bin/gxde-wlcom',
            'outputManager': '/lab/usr/bin/wlr-randr', 'python': '/usr/bin/python3',
            'daemon': '/usr/bin/dbus-daemon', 'monitor': '/usr/bin/dbus-monitor',
            'launcher': '/usr/bin/bwrap'}
INPUTS = set(BINARIES.values()) | {'/probe/private-session.sh', '/probe/sandbox.py',
                                 '/probe/scenario.py', '/probe/audit.py',
                                 '/etc/passwd', '/etc/group'}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def write_json(name, value):
    path = EVIDENCE / name
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def status(pid):
    return dict(line.split(':', 1) for line in Path(f'/proc/{pid}/status').read_text().splitlines())


def process_identity(pid, expected):
    root = Path(f'/proc/{pid}')
    values = status(pid)
    actual, wanted = (root / 'exe').stat(), Path(expected).stat()
    result = {'pid': pid, 'parentPid': int(values['PPid']),
              'uids': list(map(int, values['Uid'].split())),
              'gids': list(map(int, values['Gid'].split())),
              'exe': os.readlink(root / 'exe'), 'expectedExecutable': expected,
              'device': actual.st_dev, 'inode': actual.st_ino,
              'expectedDevice': wanted.st_dev, 'expectedInode': wanted.st_ino,
              'startTimeTicks': int((root / 'stat').read_text().rsplit(')', 1)[1].split()[19]),
              'namespaces': {kind: os.readlink(root / 'ns' / kind) for kind in NAMESPACES}}
    require(stat.S_ISREG(wanted.st_mode) and wanted.st_mode & 0o111
            and (actual.st_dev, actual.st_ino) == (wanted.st_dev, wanted.st_ino),
            f'wrong executable inode: {result}')
    require(result['uids'] == [os.getuid()] * 4 and result['gids'] == [os.getgid()] * 4,
            f'foreign process credentials: {result}')
    require(all(value == os.readlink('/proc/self/ns/' + kind)
                for kind, value in result['namespaces'].items()), f'foreign namespace: {result}')
    require(values['NoNewPrivs'].strip() == '1'
            and all(int(values[key], 16) == 0 for key in ('CapInh', 'CapPrm', 'CapEff', 'CapAmb')),
            f'process retained privileges: {pid}')
    return result


def socket_identity(address, process, executable):
    info = Path(address).lstat()
    require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), f'foreign socket: {address}')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
        endpoint.settimeout(2)
        endpoint.connect(address)
        pid, uid, gid = struct.unpack('3i', endpoint.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    require((pid, uid, gid) == (process.pid, os.getuid(), os.getgid()),
            f'wrong SO_PEERCRED for {address}: {(pid, uid, gid)}')
    return {**process_identity(pid, executable), 'socket': address,
            'socketDevice': info.st_dev, 'socketInode': info.st_ino,
            'uid': uid, 'gid': gid, 'peer': {'pid': pid, 'uid': uid, 'gid': gid}}


class Sandbox:
    def __init__(self, mode):
        self.mode = mode
        self.grid_first = mode in ('grid-first', 'grid-first-mixed')
        self.mixed = mode in ('mixed', 'cancel-mixed', 'grid-first-mixed')
        self.env = dict(os.environ)
        self.children = {}
        self.streams = []
        self.bus = self.api = self.dbus = self.monitor_reader = None
        self.monitor_tail = b''
        self.stopping_signal = None
        self.isolated = False
        self.session = {'mode': mode, 'stage': 'created', 'lastCompletedStage': None,
                        'passed': False, 'nativeAvailable': False, 'participantsStopped': False,
                        'scenarioExitCode': None, 'auditExitCode': None, 'exitCode': None,
                        'barriers': [], 'errors': [], 'orphanProcesses': [], 'startedNs': time.time_ns()}
        self.save()
        self.record_processes()
        for name in ('scenario', 'audit'):
            (EVIDENCE / (name + '.rc')).write_text('not-started\n', encoding='ascii')

    def save(self):
        write_json('session.json', self.session)

    def stage(self, name):
        self.session['stage'] = name
        self.save()
        print(name, flush=True)

    def error(self, description, error):
        self.session.setdefault('failedStage', self.session['stage'])
        self.session['errors'].append(f'{description}: {type(error).__name__}: {error}')
        self.save()
        traceback.print_exc()

    def interrupted(self, number, _frame):
        self.stopping_signal = number
        self.session['cancellationSource'] = 'signal'

    def cancellation(self):
        marker = EVIDENCE / 'cancel.signal'
        if self.stopping_signal is None and marker.exists():
            number = int(marker.read_text(encoding='ascii'))
            require(number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM), 'invalid cancellation marker')
            self.stopping_signal = number
            self.session['cancellationSource'] = 'wrapper-marker'

    def record_processes(self):
        write_json('processes.json', [entry['record'] for entry in self.children.values()])

    def spawn(self, name, argv, env=None, stdout=None, trace=False):
        require(name not in self.children, f'duplicate process name: {name}')
        output_name = stdout or name + '.stdout'
        error_name = name + ('.WAYLAND_DEBUG.stderr' if trace else '.stderr')
        output = (EVIDENCE / output_name).open('wb', buffering=0)
        error = (EVIDENCE / error_name).open('wb', buffering=0)
        self.streams.extend((output, error))
        environment = self.env if env is None else env
        record = {'name': name, 'argv': argv, 'cwd': '/tmp', 'environment': environment,
                  'pid': None, 'stdout': output_name, 'stderr': error_name,
                  'stderrKind': 'WAYLAND_DEBUG' if trace else 'process-stderr',
                  'startedNs': time.time_ns(), 'returnCode': None, 'stopSignals': []}
        entry = self.children[name] = {'process': None, 'record': record}
        try:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=output, stderr=error,
                                       env=environment, cwd='/tmp', start_new_session=True)
            entry['process'] = process
            record['pid'] = process.pid
        except Exception as failure:
            record['launchError'] = f'{type(failure).__name__}: {failure}'
            self.record_processes()
            raise
        self.record_processes()
        return process

    def record_exit(self, name):
        entry = self.children[name]
        process, record = entry['process'], entry['record']
        if process is None or process.poll() is None:
            return
        if record['returnCode'] is None:
            record['returnCode'] = process.returncode
            record['endedNs'] = time.time_ns()
            (EVIDENCE / (name + '.rc')).write_text(str(process.returncode) + '\n', encoding='ascii')
        if name in ('scenario', 'audit'):
            self.session[name + 'ExitCode'] = process.returncode
        self.record_processes()
        self.save()

    def check_running(self, names=SERVICES, allow_interrupt=False):
        self.cancellation()
        if not allow_interrupt and self.stopping_signal is not None:
            raise InterruptedError(f'received signal {self.stopping_signal}')
        for name in names:
            entry = self.children.get(name)
            if entry is None:
                continue
            process = entry['process']
            require(process is not None, f'{name} failed to launch')
            if process.poll() is not None:
                self.record_exit(name)
                raise RuntimeError(f'{name} exited unexpectedly: {process.returncode}')

    def until(self, predicate, reason, seconds=10, names=SERVICES, allow_interrupt=False):
        deadline = time.monotonic() + seconds
        while True:
            self.check_running(names, allow_interrupt)
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, reason)
            time.sleep(0.03)

    def wait_child(self, name, seconds, allow_interrupt=False, names=SERVICES):
        process = self.children[name]['process']
        deadline = time.monotonic() + seconds
        while process.poll() is None:
            self.check_running(names, allow_interrupt)
            if time.monotonic() >= deadline:
                self.children[name]['record']['timedOut'] = True
                raise TimeoutError(f'{name} exceeded {seconds} seconds')
            time.sleep(0.03)
        self.record_exit(name)
        return process.returncode

    def command(self, name, argv):
        self.stage(name)
        self.spawn(name, argv, trace=True)
        code = self.wait_child(name, 6)
        require(code == 0, f'{name} exited {code}; see {name}.stdout and {name}.WAYLAND_DEBUG.stderr')

    def attest(self):
        expected = {'HOME': '/tmp/f132-home', 'XDG_RUNTIME_DIR': '/run/f132',
                    'WAYLAND_DISPLAY': 'wayland-0', 'DBUS_SESSION_BUS_ADDRESS': BUS_ADDRESS,
                    'XDG_CURRENT_DESKTOP': 'W5-F132', 'QT_QPA_PLATFORM': 'wayland'}
        require({key: self.env.get(key) for key in expected} == expected
                and not any(key in self.env for key in ('DISPLAY', 'WAYLAND_SOCKET', 'WLR_BACKENDS',
                            'WLR_WL_OUTPUTS', 'WLR_HEADLESS_OUTPUTS', 'QT_SCALE_FACTOR')),
                'not the contracted private native-client environment')
        require(os.getcwd() == '/tmp' and os.getuid() == 1000 and os.getgid() == 1000,
                'not the private fixture user and working directory')
        namespaces = {kind: {'outer': self.env.get('F132_OUTER_' + kind.upper()),
                             'inner': os.readlink('/proc/self/ns/' + kind)} for kind in NAMESPACES}
        require(all(re.fullmatch(kind + r':\[\d+\]', row['outer'] or '')
                    and row['outer'] != row['inner'] for kind, row in namespaces.items()),
                'required private namespaces were not established')
        values = status('self')
        capabilities = {key: values[key].strip() for key in
                        ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb')}
        require(values['NoNewPrivs'].strip() == '1', 'new privileges are not disabled')
        require(all(int(capabilities[key], 16) == 0 for key in ('CapInh', 'CapPrm', 'CapEff', 'CapAmb')),
                f'private user retains capabilities: {capabilities}')
        for path in ('/dev/dri', '/dev/input', '/dev/snd', '/run/user', '/run/dbus', '/tmp/.X11-unix',
                     '/usr/share/dbus-1/services', '/etc/dbus-1', '/etc/shadow'):
            require(not Path(path).exists(), f'host device, credential or activation path exposed: {path}')
        interfaces = [line.split(':', 1)[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]]
        require(set(interfaces) <= {'lo'}, f'non-private network interfaces: {interfaces}')
        verified = {}
        inputs = INPUTS | ({'/probe/grid_first.py', '/probe/grid_first_audit.py'} if self.grid_first else set())
        if self.mode != 'cancel-mixed': inputs = inputs | {'/lab/usr/bin/grim'}
        for line in Path('/probe/inputs.sha256').read_text(encoding='utf-8').splitlines():
            digest, path = line.split('  ', 1)
            require(path in inputs and path not in verified and re.fullmatch('[0-9a-f]{64}', digest),
                    f'invalid input manifest entry: {line}')
            require(os.statvfs(path).f_flag & os.ST_RDONLY, f'input is not read-only: {path}')
            with Path(path).open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            require(actual == digest, f'input changed across sandbox binding: {path}')
            verified[path] = actual
        require(set(verified) == inputs, 'incomplete mounted input manifest')
        self.session['inputs'] = verified
        self.session['binaries'] = {name: {'path': path, 'sha256': verified[path]}
                                    for name, path in BINARIES.items()}
        self.session['isolation'] = {'environment': self.env, 'namespaces': namespaces,
                                     'capabilities': capabilities, 'noNewPrivileges': True,
                                     'uid': os.getuid(), 'gid': os.getgid(), 'cwd': os.getcwd(),
                                     'uidMap': Path('/proc/self/uid_map').read_text(),
                                     'gidMap': Path('/proc/self/gid_map').read_text(),
                                     'networkInterfaces': interfaces}
        (EVIDENCE / 'mountinfo').write_bytes(Path('/proc/self/mountinfo').read_bytes())
        require(not Path('/tmp/f132-home').exists(), 'HOME is not fresh')
        for path in ('/run/f132', '/run/f132-parent', '/tmp/f132-home', '/tmp/f132-lab',
                     self.env['DSH_HOME'], self.env['XDG_CONFIG_HOME'], self.env['XDG_CONFIG_DIRS'],
                     self.env['XDG_DATA_HOME'], self.env['XDG_CACHE_HOME'], self.env['XDG_STATE_HOME']):
            directory = Path(path)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o700, f'not a private directory: {path}')
        for path in (BUS_SOCKET, '/run/f132/wayland-0', '/run/f132-parent/wayland-0'):
            require(not Path(path).exists(), f'preexisting endpoint: {path}')
        Path('/etc/machine-id').write_text(uuid.uuid4().hex + '\n', encoding='ascii')
        # Each nested output is itself a wlroots toplevel in labwc. Stacking
        # them on the same parent output can starve the hidden one's frame callbacks.
        rules = ''.join(f'<windowRule identifier="wlroots" title="wlroots - WL-{i}">'
                        f'<action name="MoveToOutput" output="HEADLESS-{i}"/></windowRule>' for i in (1, 2))
        Path('/tmp/f132-lab/rc.xml').write_text('<labwc_config><windowRules>'+rules+'</windowRules></labwc_config>\n', encoding='ascii')
        libc = ctypes.CDLL(None, use_errno=True)
        require(libc.prctl(36, 1, 0, 0, 0) == 0, f'cannot become child subreaper: errno={ctypes.get_errno()}')
        self.isolated = True
        self.save()

    def start_bus(self):
        import dbus
        import dbus.lowlevel
        self.dbus = dbus
        # This permits the native service without changing its own permission policy.
        # There are deliberately no includes, service directories or activation helpers.
        configuration = (f'<busconfig>\n  <type>session</type>\n  <keep_umask/>\n'
                         f'  <listen>{BUS_ADDRESS}</listen>\n  <auth>EXTERNAL</auth>\n'
                         f'  <policy context="default">\n    <allow user="{os.getuid()}"/>\n'
                         '    <allow own="*"/>\n    <allow send_destination="*" eavesdrop="true"/>\n'
                         '    <allow eavesdrop="true"/>\n'
                         '    <allow send_destination="org.freedesktop.DBus" '
                         'send_interface="org.freedesktop.DBus.Monitoring" send_member="BecomeMonitor"/>\n'
                         '  </policy>\n</busconfig>\n')
        (EVIDENCE / 'bus.conf').write_text(configuration, encoding='utf-8')
        self.session['policy'] = {'file': 'bus.conf', 'authentication': ['EXTERNAL'],
                                  'activationDirectories': [], 'reloaded': False,
                                  'nativePermissionPolicyModified': False}
        daemon = self.spawn('dbus-daemon', ['/usr/bin/dbus-daemon', '--nofork', '--nopidfile', '--nosyslog',
                                           '--config-file=/evidence/bus.conf', '--print-address=1'])

        def address_ready():
            lines = (EVIDENCE / 'dbus-daemon.stdout').read_text(encoding='ascii').splitlines()
            if not lines:
                return None
            require(len(lines) == 1 and re.fullmatch(r'unix:path=/run/f132/bus,guid=[0-9a-f]{32}', lines[0]),
                    'unexpected private daemon address')
            return lines[0]

        published = self.until(address_ready, 'private D-Bus daemon did not publish its address')
        identity = socket_identity(BUS_SOCKET, daemon, '/usr/bin/dbus-daemon')
        self.bus = dbus.bus.BusConnection(BUS_ADDRESS)
        self.api = dbus.Interface(self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                                      introspect=False), 'org.freedesktop.DBus')
        require(int(self.api.GetConnectionUnixProcessID('org.freedesktop.DBus', timeout=2)) == daemon.pid,
                'D-Bus API PID differs from the authenticated daemon socket')
        names = list(map(str, self.api.ListNames(timeout=2)))
        activatable = list(map(str, self.api.ListActivatableNames(timeout=2)))
        observer = str(self.bus.get_unique_name())
        require(set(names) == {'org.freedesktop.DBus', observer}, 'unexpected initial bus participant')
        require(set(activatable) <= {'org.freedesktop.DBus'}, 'D-Bus has ambient service activation')
        self.session['bus'] = {**identity, 'address': BUS_ADDRESS, 'publishedAddress': published,
                               'observer': observer, 'initialNames': names, 'activatableNames': activatable}
        self.save()

    def monitor_match(self, pattern):
        while True:
            block = self.monitor_reader.read(65536)
            if not block:
                return None
            self.monitor_tail += block
            match = pattern.search(self.monitor_tail)
            self.monitor_tail = self.monitor_tail[-65536:]
            if match:
                return match

    def start_monitor(self):
        monitor = self.spawn('dbus-monitor', ['/usr/bin/dbus-monitor', '--session', '--monitor'], stdout='bus.log')
        self.monitor_reader = (EVIDENCE / 'bus.log').open('rb', buffering=0)
        active = re.compile(rb'signal [^\n]*sender=org\.freedesktop\.DBus -> destination=(:\d+\.\d+) '
                            rb'[^\n]*interface=org\.freedesktop\.DBus; member=NameLost\n'
                            rb'[ \t]+string "\1"\n')
        observed = self.until(lambda: self.monitor_match(active), 'dbus-monitor did not become a monitor')
        self.session['monitor'] = {**process_identity(monitor.pid, '/usr/bin/dbus-monitor'),
                                   'busNameBeforeMonitoring': observed.group(1).decode('ascii'),
                                   'active': True, 'stdout': 'bus.log', 'stderr': 'dbus-monitor.stderr'}
        self.barrier('Ready')

    def barrier(self, member):
        token = uuid.uuid4().hex
        message = self.dbus.lowlevel.SignalMessage(BARRIER_PATH, BARRIER_INTERFACE, member)
        message.append(token, signature='s')
        serial = self.bus.send_message(message)
        self.bus.flush()
        self.api.GetId(timeout=2)
        observer = self.session['bus']['observer']
        pattern = re.compile(rb'signal [^\n]*sender=' + re.escape(observer.encode('ascii'))
                             + rb' -> [^\n]*\bserial=' + str(serial).encode('ascii')
                             + rb'\b[^\n]*path=' + re.escape(BARRIER_PATH.encode('ascii'))
                             + rb'; interface=' + re.escape(BARRIER_INTERFACE.encode('ascii'))
                             + rb'; member=' + member.encode('ascii') + rb'\n[ \t]+string "'
                             + token.encode('ascii') + rb'"\n')
        self.until(lambda: self.monitor_match(pattern), f'monitor did not capture {member} barrier',
                   seconds=5, names=('dbus-daemon', 'dbus-monitor'), allow_interrupt=True)
        self.session['barriers'].append({'member': member, 'path': BARRIER_PATH,
                                         'interface': BARRIER_INTERFACE, 'token': token,
                                         'sender': observer, 'serial': int(serial), 'observed': True,
                                         'observedNs': time.time_ns(),
                                         'logBytesAtObservation': (EVIDENCE / 'bus.log').stat().st_size})
        self.save()

    def start_compositors(self):
        self.stage('parent-starting')
        parent_env = {**self.env, 'XDG_RUNTIME_DIR': '/run/f132-parent', 'WLR_BACKENDS': 'headless',
                      'WLR_HEADLESS_OUTPUTS': '2', 'WLR_RENDERER': 'pixman',
                      'LABWC_UPDATE_ACTIVATION_ENV': '0', 'WLR_XWAYLAND': '/lab/usr/bin/Xwayland'}
        parent_env.pop('WAYLAND_DISPLAY')
        parent = self.spawn('parent', ['/lab/usr/bin/labwc', '-C', '/tmp/f132-lab'], parent_env, trace=True)
        self.until(lambda: Path('/run/f132-parent/wayland-0').exists(),
                   'labwc did not create its private Wayland socket', seconds=15)
        self.session['parent'] = socket_identity('/run/f132-parent/wayland-0', parent, '/lab/usr/bin/labwc')
        self.stage('compositor-starting')
        compositor_env = {**self.env, 'WAYLAND_DISPLAY': '/run/f132-parent/wayland-0',
                          'WLR_BACKENDS': 'wayland', 'WLR_WL_OUTPUTS': '2', 'WLR_RENDERER': 'pixman',
                          'KYWC_RENDERER': 'pixman', 'XDG_CURRENT_DESKTOP': 'GXDE'}
        compositor = self.spawn('compositor', ['/gx/usr/bin/gxde-wlcom', '-d', '-D', 'noxwayland',
                                               '-D', 'logtostdout'], compositor_env, trace=True)
        self.until(lambda: Path('/run/f132/wayland-0').exists(),
                   'gxde-wlcom did not create its private Wayland socket', seconds=15)
        self.session['compositor'] = socket_identity('/run/f132/wayland-0', compositor, '/gx/usr/bin/gxde-wlcom')
        self.stage('portal-owner-ready')
        self.until(lambda: bool(self.api.NameHasOwner(SERVICE, timeout=2)),
                   'real gxde-wlcom did not acquire org.gxde.Portal', seconds=10)
        self.save()

    def query_outputs(self, name):
        self.command(name, ['/lab/usr/bin/wlr-randr', '--json'])
        path = EVIDENCE / (name + '.stdout')
        require(path.stat().st_size <= 1024 * 1024, f'oversized native output readback: {name}')
        outputs = json.loads(path.read_text(encoding='utf-8'))
        require(isinstance(outputs, list) and len(outputs) == 2
                and {row.get('name') for row in outputs} == {'WL-1', 'WL-2'},
                f'native registry does not expose exactly WL-1 and WL-2: {outputs}')
        return outputs

    def logical_outputs(self, raw):
        result = []
        for row in sorted(raw, key=lambda item: item['name']):
            name = row['name']
            scale = row.get('scale')
            desired_scale = 2 if name == 'WL-2' and self.mixed else 1
            require(row.get('enabled') is True and row.get('transform') == 'normal'
                    and type(scale) in (float, int) and math.isfinite(scale) and scale == desired_scale,
                    f'native output enable/scale/transform differs from the request: {row}')
            current = [mode for mode in row.get('modes', []) if mode.get('current') is True]
            require(len(current) == 1, f'no unambiguous current native mode: {row}')
            mode = current[0]
            pixel_width, pixel_height = mode.get('width'), mode.get('height')
            require(type(pixel_width) is int and type(pixel_height) is int
                    and pixel_width > 0 and pixel_height > 0, f'invalid native pixel mode: {mode}')
            width, height = pixel_width / scale, pixel_height / scale
            require(width.is_integer() and height.is_integer(),
                    f'native mode does not yield integral logical geometry at scale {scale}: {mode}')
            position = row.get('position', {})
            x, y = position.get('x'), position.get('y')
            require(type(x) is int and type(y) is int, f'missing native logical position: {row}')
            result.append({'name': name, 'x': x, 'y': y, 'width': int(width), 'height': int(height),
                           'scale': scale, 'pixelWidth': pixel_width, 'pixelHeight': pixel_height,
                           'enabled': True, 'transform': row['transform'], 'mode': mode})
        return result

    def configure_outputs(self):
        self.query_outputs('outputs-initial')
        scale = '2' if self.mixed else '1'
        self.command('outputs-scale', ['/lab/usr/bin/wlr-randr', '--output', 'WL-1', '--on',
                                       '--scale', '1', '--transform', 'normal', '--pos', '0,0',
                                       '--output', 'WL-2', '--on', '--scale', scale, '--transform', 'normal'])
        scaled = self.logical_outputs(self.query_outputs('outputs-scaled'))
        left = scaled[0]
        self.command('outputs-position', ['/lab/usr/bin/wlr-randr', '--output', 'WL-1', '--pos', '0,0',
                                          '--output', 'WL-2', '--pos', f'{left["width"]},0'])
        outputs = self.logical_outputs(self.query_outputs('outputs-ready'))
        left, right = outputs
        require(left['x'] == left['y'] == right['y'] == 0 and right['x'] == left['width'],
                f'native outputs are not in the requested non-overlapping horizontal layout: {outputs}')
        self.session['outputs'] = outputs
        self.save()

    def native_snapshot(self, outputs):
        compositor = self.children['compositor']['process']
        parent = self.children['parent']['process']
        owner = str(self.api.GetNameOwner(SERVICE, timeout=2))
        pid = int(self.api.GetConnectionUnixProcessID(owner, timeout=2))
        uid = int(self.api.GetConnectionUnixUser(owner, timeout=2))
        require(re.fullmatch(r':\d+\.\d+', owner) and pid == compositor.pid and uid == os.getuid(),
                f'Portal owner is not the authenticated compositor: owner={owner} pid={pid} uid={uid}')
        native = socket_identity('/run/f132/wayland-0', compositor, '/gx/usr/bin/gxde-wlcom')
        outer = socket_identity('/run/f132-parent/wayland-0', parent, '/lab/usr/bin/labwc')
        portal = {**process_identity(pid, '/gx/usr/bin/gxde-wlcom'), 'busName': owner, 'uid': uid, 'service': SERVICE}
        return {'mode': self.mode, 'owner': owner, 'compositorPid': pid, 'parentPid': parent.pid,
                'outputs': outputs, 'compositor': native, 'portal': portal, 'parent': outer,
                'observedNs': time.time_ns()}

    def native_ready(self):
        snapshot = self.native_snapshot(self.session['outputs'])
        self.session.update({key: snapshot[key] for key in ('owner', 'compositorPid', 'parentPid')})
        self.session['nativeBefore'] = snapshot
        self.session['nativeAvailable'] = True
        write_json('native-ready.json', snapshot)
        self.save()

    def native_after(self):
        self.stage('native-after')
        snapshot = self.native_snapshot(self.logical_outputs(self.query_outputs('outputs-after')))
        before = self.session['nativeBefore']
        self.session['nativeAfter'] = snapshot
        self.save()
        require(all(snapshot[key] == before[key] for key in ('owner', 'compositorPid', 'parentPid', 'outputs')),
                'native owner, process or actual output geometry changed during the scenario')
        for name in ('compositor', 'parent'):
            require(all(snapshot[name][key] == before[name][key] for key in
                        ('pid', 'device', 'inode', 'startTimeTicks', 'socketDevice', 'socketInode', 'peer')),
                    f'{name} socket or process identity changed during the scenario')
        daemon = self.children['dbus-daemon']['process']
        after_bus = socket_identity(BUS_SOCKET, daemon, '/usr/bin/dbus-daemon')
        require(all(after_bus[key] == self.session['bus'][key] for key in
                    ('pid', 'device', 'inode', 'startTimeTicks', 'socketDevice', 'socketInode', 'peer')),
                'private D-Bus socket or daemon changed during the scenario')
        self.session['busAfter'] = after_bus
        self.save()

    def run_scenario(self):
        script = 'grid_first.py' if self.grid_first else 'scenario.py'
        process = self.spawn('scenario', ['/usr/bin/python3', '-B', '/probe/' + script, self.mode])
        self.session['scenario'] = process_identity(process.pid, '/usr/bin/python3')
        self.save()
        self.wait_child('scenario', 75)
        self.check_running()
        self.native_after()

    def stop(self, name):
        entry = self.children.get(name)
        if entry is None or entry['process'] is None:
            return
        process, record = entry['process'], entry['record']
        if process.poll() is None:
            record['stopSignals'].append('SIGTERM')
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                record['stopSignals'].append('SIGKILL')
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=2)
                self.session['errors'].append(f'{name} required SIGKILL during cleanup')
        elif name in SERVICES and record['returnCode'] is None:
            self.session['errors'].append(f'{name} exited before supervised shutdown: {process.returncode}')
        self.record_exit(name)

    def direct_orphans(self):
        known = {entry['process'].pid for entry in self.children.values() if entry['process'] is not None}
        children = Path(f'/proc/self/task/{os.getpid()}/children').read_text().split()
        return [int(pid) for pid in children if int(pid) not in known]

    def reap_orphans(self):
        # PR_SET_CHILD_SUBREAPER makes peers abandoned by a failed scenario ours.
        # Never signal a process outside this supervisor's own child tree.
        records = {}
        deadline = time.monotonic() + 4
        while True:
            pids = self.direct_orphans()
            if not pids:
                return
            for pid in pids:
                if pid not in records:
                    record = {'pid': pid, 'stopSignals': [], 'returnCode': None}
                    root = Path(f'/proc/{pid}')
                    record['commandLine'] = (root / 'cmdline').read_bytes().decode('utf-8', 'replace').split('\0')
                    record['status'] = (root / 'status').read_text()
                    records[pid] = record
                    self.session['orphanProcesses'].append(record)
                    self.session['errors'].append(f'participant was not reaped by its owner: pid={pid}')
                record = records[pid]
                waited, code = os.waitpid(pid, os.WNOHANG)
                if waited:
                    record['returnCode'] = os.waitstatus_to_exitcode(code)
                    record['endedNs'] = time.time_ns()
                    continue
                number = signal.SIGKILL if time.monotonic() >= deadline - 2 else signal.SIGTERM
                if int(number) not in record['stopSignals']:
                    descriptor = os.pidfd_open(pid)
                    try:
                        try:
                            signal.pidfd_send_signal(descriptor, number)
                        except ProcessLookupError:
                            pass
                    finally:
                        os.close(descriptor)
                    record['stopSignals'].append(int(number))
            self.save()
            require(time.monotonic() < deadline, 'private orphan participants did not exit within four seconds')
            time.sleep(0.03)

    def cleanup(self):
        self.stage('cleanup')

        def attempt(description, action):
            try:
                action()
            except Exception as failure:
                self.error(description, failure)

        for name in list(self.children):
            if name not in SERVICES:
                attempt('stop ' + name, lambda name=name: self.stop(name))
        if 'nativeBefore' in self.session and 'nativeAfter' not in self.session:
            attempt('attest native owner after failure', self.native_after)
        attempt('reap abandoned scenario peers', self.reap_orphans)
        if self.session.get('monitor', {}).get('active'):
            attempt('final monitor barrier', lambda: self.barrier('Final'))
        for name in ('compositor', 'parent'):
            attempt('stop ' + name, lambda name=name: self.stop(name))
        attempt('reap compositor descendants', self.reap_orphans)
        if self.session.get('monitor', {}).get('active'):
            attempt('drain monitor barrier', lambda: self.barrier('Drained'))
        attempt('stop dbus-monitor', lambda: self.stop('dbus-monitor'))
        if self.monitor_reader is not None:
            self.monitor_reader.close()
        if self.bus is not None:
            attempt('close observer connection', self.bus.close)
        attempt('stop dbus-daemon', lambda: self.stop('dbus-daemon'))
        attempt('reap remaining participants', self.reap_orphans)
        for stream in self.streams:
            stream.close()
        self.streams.clear()
        self.session['participantsStopped'] = (all(entry['process'] is None or entry['process'].poll() is not None
                                                   for entry in self.children.values()) and not self.direct_orphans())
        require(self.session['participantsStopped'], 'participants remain alive before the offline audit')
        self.record_processes()
        self.stage('participants-stopped')

    def audit(self):
        self.stage('audit-running')
        script = 'grid_first_audit.py' if self.grid_first else 'audit.py'
        self.spawn('audit', ['/usr/bin/python3', '-B', '/probe/' + script])
        try:
            self.wait_child('audit', 20, allow_interrupt=True, names=())
        finally:
            self.stop('audit')
            for stream in self.streams:
                stream.close()
            self.streams.clear()

    def execute(self):
        try:
            for stage, action in (('isolation', self.attest), ('private-bus', self.start_bus),
                                  ('monitor-ready', self.start_monitor), ('native-startup', self.start_compositors),
                                  ('native-output-configuration', self.configure_outputs),
                                  ('native-ready', self.native_ready), ('scenario-running', self.run_scenario)):
                self.stage(stage)
                self.check_running()
                action()
                self.session['lastCompletedStage'] = stage
                self.save()
        except Exception as failure:
            self.error('session failed', failure)
        finally:
            try:
                self.cleanup()
            except Exception as failure:
                self.error('cleanup failed', failure)
        self.session['supervisionPassed'] = not self.session['errors'] and self.session['participantsStopped']
        self.save()
        # No child, including the offline auditor, is launched if isolation failed.
        if self.isolated and self.session['participantsStopped']:
            try:
                self.audit()
            except Exception as failure:
                self.error('audit execution failed', failure)
        self.cancellation()
        self.session['passed'] = (self.session['scenarioExitCode'] == 0 and self.session['auditExitCode'] == 0
                                  and not self.session['errors'] and self.stopping_signal is None)
        code = 0 if self.session['passed'] else (128 + self.stopping_signal if self.stopping_signal else 1)
        self.session.update({'stage': 'finished', 'exitCode': code, 'signal': self.stopping_signal,
                             'supervisionPassed': not self.session['errors'] and self.session['participantsStopped'],
                             'finishedNs': time.time_ns()})
        self.save()
        (EVIDENCE / 'sandbox.rc').write_text(str(code) + '\n', encoding='ascii')
        return code


def main():
    require(len(sys.argv) == 2 and sys.argv[1] in ('equal', 'mixed', 'cancel-mixed', 'grid-first', 'grid-first-mixed'),
            'usage: sandbox.py equal|mixed|cancel-mixed|grid-first|grid-first-mixed')
    os.umask(0o077)
    sandbox = Sandbox(sys.argv[1])
    for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(number, sandbox.interrupted)
    return sandbox.execute()


if __name__ == '__main__':
    sys.exit(main())
