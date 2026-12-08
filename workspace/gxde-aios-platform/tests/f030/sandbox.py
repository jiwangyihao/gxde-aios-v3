#!/usr/bin/python3
"""Supervise one native F030 case in the wrapper's private namespaces."""
import hashlib
import json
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

import dbus
import dbus.lowlevel


EVIDENCE = Path('/evidence')
SERVICE = 'org.gxde.Portal'
BUS_SOCKET = '/run/f030/bus'
BARRIER_PATH = '/org/gxde/F030/Barrier'
BARRIER_INTERFACE = 'org.gxde.F030.Barrier'
MODES = ('idle-refused', 'begin-denied', 'cancel-denied', 'cancel-ok', 'deliver')
BINARIES = {'consumer': '/probe/consumer', 'peer': '/probe/peer', 'pointer': '/probe/pointer',
            'parent': '/lab/usr/bin/labwc', 'compositor': '/gx/usr/bin/gxde-wlcom',
            'python': '/usr/bin/python3', 'daemon': '/usr/bin/dbus-daemon',
            'monitor': '/usr/bin/dbus-monitor'}
INPUTS = set(BINARIES.values()) | {'/probe/private-session.sh', '/probe/sandbox.py',
                                      '/probe/scenarios.py', '/probe/audit.py'}
NAMESPACES = ('pid', 'net', 'mnt', 'ipc', 'uts')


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
    actual = (root / 'exe').stat()
    wanted = Path(expected).stat()
    result = {'pid': pid, 'uids': list(map(int, values['Uid'].split())),
              'gids': list(map(int, values['Gid'].split())), 'exe': os.readlink(root / 'exe'),
              'device': actual.st_dev, 'inode': actual.st_ino,
              'expectedExecutable': expected, 'expectedDevice': wanted.st_dev, 'expectedInode': wanted.st_ino,
              'startTimeTicks': int((root / 'stat').read_text().rsplit(')', 1)[1].split()[19]),
              'namespaces': {kind: os.readlink(root / 'ns' / kind) for kind in NAMESPACES}}
    require(stat.S_ISREG(wanted.st_mode) and wanted.st_mode & 0o111
            and (actual.st_dev, actual.st_ino) == (wanted.st_dev, wanted.st_ino),
            f'wrong executable inode: {result}')
    require(result['uids'] == [os.getuid()] * 4 and result['gids'] == [os.getgid()] * 4,
            f'foreign process credentials: {result}')
    require(all(value == os.readlink('/proc/self/ns/' + kind)
                for kind, value in result['namespaces'].items()), f'foreign process namespace: {result}')
    return result


def socket_identity(address, process, executable):
    info = Path(address).lstat()
    require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), f'foreign socket: {address}')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
        endpoint.settimeout(2)
        endpoint.connect(address)
        pid, uid, gid = struct.unpack('3i', endpoint.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    require((pid, uid, gid) == (process.pid, os.getuid(), os.getgid()),
            f'wrong peer for {address}: {(pid, uid, gid)}')
    return {**process_identity(pid, executable), 'socket': address,
            'socketDevice': info.st_dev, 'socketInode': info.st_ino, 'uid': uid, 'gid': gid}


class Sandbox:
    binaries = BINARIES
    inputs = INPUTS

    def __init__(self, mode):
        self.mode = mode
        self.env = dict(os.environ)
        self.children = {}
        self.streams = []
        self.bus = self.api = self.monitor_reader = None
        self.monitor_tail = b''
        self.stopping_signal = None
        self.cancellation_path = EVIDENCE / 'cancel.signal'
        self.identity = {'mode': mode, 'barriers': []}
        self.run = {'mode': mode, 'passed': False, 'exitCode': 1, 'scenarioExitCode': None,
                    'auditExitCode': None, 'lastCompletedStage': 'created', 'errors': [],
                    'startedNs': time.time_ns(), 'caseResult': 'result.json', 'wireAudit': 'wire-audit.json'}
        write_json('run.json', self.run)
        write_json('processes.json', [])

    def interrupted(self, number, _frame):
        self.stopping_signal = number
        self.run['cancellationSource'] = 'signal'

    def observe_cancellation(self):
        if self.stopping_signal is None and self.cancellation_path.exists():
            self.stopping_signal = int(self.cancellation_path.read_text(encoding='ascii'))
            self.run['cancellationSource'] = 'wrapper-marker'

    def stage(self, name):
        self.run['lastCompletedStage'] = name
        write_json('run.json', self.run)
        print(name, flush=True)

    def record_processes(self):
        write_json('processes.json', [entry['record'] for entry in self.children.values()])

    def spawn(self, name, argv, env, stdout=None):
        output_name = stdout or name + '.stdout'
        error_name = name + '.stderr'
        output = (EVIDENCE / output_name).open('wb', buffering=0)
        error = (EVIDENCE / error_name).open('wb', buffering=0)
        self.streams.extend((output, error))
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=output, stderr=error,
                                   env=env, cwd=EVIDENCE, start_new_session=True)
        record = {'name': name, 'argv': argv, 'pid': process.pid, 'stdout': output_name,
                  'stderr': error_name, 'startedNs': time.time_ns(), 'returnCode': None, 'stopSignals': []}
        self.children[name] = {'process': process, 'record': record}
        self.record_processes()
        return process

    def check_running(self, names=None, allow_interrupt=False):
        self.observe_cancellation()
        if not allow_interrupt and self.stopping_signal is not None:
            raise InterruptedError(f'received signal {self.stopping_signal}')
        for name in names if names is not None else self.children:
            if name == 'scenarios':
                continue
            process = self.children[name]['process']
            require(process.poll() is None, f'{name} exited unexpectedly: {process.returncode}')

    def until(self, predicate, reason, seconds=6, names=None, allow_interrupt=False):
        deadline = time.monotonic() + seconds
        while True:
            self.check_running(names, allow_interrupt)
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, reason)
            time.sleep(0.03)

    def attest(self):
        expected = {'HOME': '/tmp/f030-home', 'DSH_HOME': '/tmp/f030-home/dsh',
                    'XDG_RUNTIME_DIR': '/run/f030', 'WAYLAND_DISPLAY': 'wayland-0',
                    'XDG_CURRENT_DESKTOP': 'W5-F030', 'QT_QPA_PLATFORM': 'wayland', 'F030_CASE': 'batch'}
        actual = {key: self.env.get(key) for key in expected}
        require(actual == expected and not any(key in self.env for key in
                ('DISPLAY', 'WAYLAND_SOCKET', 'DBUS_SESSION_BUS_ADDRESS', 'F030_TEXT')),
                'not the contracted private native client environment')
        namespaces = {kind: {'outer': self.env.get('F030_OUTER_' + kind.upper()),
                             'inner': os.readlink('/proc/self/ns/' + kind)} for kind in NAMESPACES}
        require(all(re.fullmatch(kind + r':\[\d+\]', entry['outer'] or '')
                    and entry['outer'] != entry['inner'] for kind, entry in namespaces.items()),
                'required private namespaces were not established')
        own_status = status('self')
        capabilities = {key: own_status[key].strip() for key in
                        ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb')}
        # CapBnd is a ceiling, not a held capability. NoNewPrivs prevents
        # executables from granting privileges beyond the empty permitted set.
        require(own_status["NoNewPrivs"].strip() == "1", "new privileges are not disabled")
        require(all(int(capabilities[k], 16) == 0 for k in ("CapInh", "CapPrm", "CapEff", "CapAmb")),
                f"sandbox retains capabilities: {capabilities}")
        for path in ('/dev/dri', '/dev/input', '/dev/snd', '/run/dbus/system_bus_socket', '/tmp/.X11-unix'):
            require(not Path(path).exists(), f'host device or IPC path is exposed: {path}')
        for path in ('/run/f030', '/run/f030-parent', '/tmp/f030-home', '/tmp/f030-lab',
                     self.env['DSH_HOME'], self.env['XDG_CONFIG_HOME'], self.env['XDG_DATA_HOME'],
                     self.env['XDG_CACHE_HOME'], self.env['XDG_STATE_HOME']):
            directory = Path(path)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o700, f'not an owned private directory: {path}')
        for path in (BUS_SOCKET, '/run/f030/wayland-0', '/run/f030-parent/wayland-0'):
            require(not Path(path).exists(), f'preexisting private endpoint: {path}')
        Path('/etc/machine-id').write_text(uuid.uuid4().hex + '\n', encoding='ascii')
        Path('/tmp/f030-lab/rc.xml').write_text('<labwc_config/>\n', encoding='ascii')
        (EVIDENCE / 'mountinfo').write_bytes(Path('/proc/self/mountinfo').read_bytes())
        verified = {}
        for line in Path('/probe/inputs.sha256').read_text(encoding='utf-8').splitlines():
            digest, path = line.split('  ', 1)
            require(path in self.inputs and path not in verified and re.fullmatch('[0-9a-f]{64}', digest),
                    f'invalid input manifest entry: {line}')
            with Path(path).open('rb') as stream:
                actual_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            require(actual_digest == digest, f'input changed across sandbox binding: {path}')
            verified[path] = digest
        require(set(verified) == self.inputs, 'input hash manifest is incomplete')
        self.identity['inputs'] = verified
        self.identity['binaries'] = {name: {'path': path, 'sha256': verified[path]}
                                     for name, path in self.binaries.items()}
        self.identity['isolation'] = {'environment': actual, 'namespaces': namespaces,
                                      'capabilities': capabilities, 'noNewPrivileges': True}
        self.stage('isolation-and-inputs-attested')

    def start_bus(self):
        member = {'begin-denied': 'BeginPortal', 'cancel-denied': 'CancelPortal'}.get(self.mode)
        refusal = (f'    <deny send_interface="{SERVICE}" send_member="{member}" send_type="method_call"/>\n'
                   if member else '')
        configuration = (f'<busconfig>\n  <type>session</type>\n  <keep_umask/>\n'
                         f'  <listen>unix:path={BUS_SOCKET}</listen>\n  <auth>EXTERNAL</auth>\n'
                         f'  <policy context="default">\n    <allow user="{os.getuid()}"/>\n'
                         '    <allow own="*"/>\n    <allow send_destination="*" eavesdrop="true"/>\n'
                         '    <allow eavesdrop="true"/>\n'
                         '    <allow send_destination="org.freedesktop.DBus" '
                         'send_interface="org.freedesktop.DBus.Monitoring" send_member="BecomeMonitor"/>\n'
                         + refusal + '  </policy>\n</busconfig>\n')
        (EVIDENCE / 'bus.conf').write_text(configuration, encoding='utf-8')
        self.identity['policy'] = {'authentication': ['EXTERNAL'], 'activationDirectories': [],
                                    'deniedInterface': SERVICE if member else None, 'deniedMember': member,
                                    'file': 'bus.conf', 'reloaded': False}
        daemon = self.spawn('dbus-daemon', ['/usr/bin/dbus-daemon', '--nofork', '--nopidfile', '--nosyslog',
                                           '--config-file=/evidence/bus.conf', '--print-address=1'], self.env)

        def address_ready():
            lines = (EVIDENCE / 'dbus-daemon.stdout').read_text(encoding='ascii').splitlines()
            if not lines:
                return None
            require(len(lines) == 1 and re.fullmatch(r'unix:path=/run/f030/bus,guid=[0-9a-f]{32}', lines[0]),
                    'unexpected private daemon address')
            return lines[0]

        address = self.until(address_ready, 'private D-Bus daemon did not publish its address')
        bus_identity = socket_identity(BUS_SOCKET, daemon, '/usr/bin/dbus-daemon')
        self.env['DBUS_SESSION_BUS_ADDRESS'] = address
        self.bus = dbus.bus.BusConnection(address)
        self.api = dbus.Interface(self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                                      introspect=False), 'org.freedesktop.DBus')
        require(int(self.api.GetConnectionUnixProcessID('org.freedesktop.DBus', timeout=2)) == daemon.pid,
                'bus API PID does not match authenticated daemon socket')
        initial = list(map(str, self.api.ListNames(timeout=2)))
        activatable = list(map(str, self.api.ListActivatableNames(timeout=2)))
        observer = str(self.bus.get_unique_name())
        require(set(initial) == {'org.freedesktop.DBus', observer}, 'unexpected initial bus participant')
        require(set(activatable) <= {'org.freedesktop.DBus'}, 'bus has an activation directory')
        self.identity['bus'] = {**bus_identity, 'address': address, 'observer': observer,
                                'initialNames': initial, 'activatableNames': activatable,
                                'authentication': ['EXTERNAL']}
        self.stage('private-bus-attested')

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
        monitor = self.spawn('dbus-monitor', ['/usr/bin/dbus-monitor', '--session', '--monitor'],
                             self.env, stdout='bus.log')
        self.monitor_reader = (EVIDENCE / 'bus.log').open('rb', buffering=0)
        # BecomeMonitor relinquishes its unique name; an eavesdropping fallback does not.
        active = re.compile(rb'signal [^\n]*sender=org\.freedesktop\.DBus -> destination=(:\d+\.\d+) '
                            rb'[^\n]*interface=org\.freedesktop\.DBus; member=NameLost\n'
                            rb'[ \t]+string "\1"\n')
        observed = self.until(lambda: self.monitor_match(active), 'dbus-monitor did not become a monitor')
        self.identity['monitor'] = {**process_identity(monitor.pid, '/usr/bin/dbus-monitor'),
                                    'busNameBeforeMonitoring': observed.group(1).decode('ascii'),
                                    'active': True, 'stdout': 'bus.log', 'stderr': 'dbus-monitor.stderr'}
        self.barrier('Ready')
        self.stage('monitor-active')

    def barrier(self, member):
        token = uuid.uuid4().hex
        message = dbus.lowlevel.SignalMessage(BARRIER_PATH, BARRIER_INTERFACE, member)
        message.append(token, signature='s')
        serial = self.bus.send_message(message)
        self.bus.flush()
        self.api.GetId(timeout=2)
        observer = self.identity['bus']['observer']
        pattern = re.compile(rb'signal [^\n]*sender=' + re.escape(observer.encode('ascii'))
                             + rb' -> [^\n]*\bserial=' + str(serial).encode('ascii')
                             + rb'\b[^\n]*path=' + re.escape(BARRIER_PATH.encode('ascii'))
                             + rb'; interface=' + re.escape(BARRIER_INTERFACE.encode('ascii'))
                             + rb'; member=' + member.encode('ascii') + rb'\n[ \t]+string "'
                             + token.encode('ascii') + rb'"\n')
        self.until(lambda: self.monitor_match(pattern), f'monitor did not capture {member} barrier',
                   names=('dbus-daemon', 'dbus-monitor'), allow_interrupt=True)
        row = {'member': member, 'path': BARRIER_PATH, 'interface': BARRIER_INTERFACE,
               'token': token, 'sender': observer, 'serial': int(serial), 'observed': True,
               'logBytesAtObservation': (EVIDENCE / 'bus.log').stat().st_size}
        self.identity['barriers'].append(row)
        write_json('identity.json', self.identity)
        return row

    def display(self, name, process, executable, path):
        self.until(lambda: Path(path).exists(), f'{name} did not create its private Wayland socket')
        self.identity[name] = socket_identity(path, process, executable)

    def start_compositors(self):
        parent_env = {**self.env, 'XDG_RUNTIME_DIR': '/run/f030-parent', 'WLR_BACKENDS': 'headless',
                      'WLR_HEADLESS_OUTPUTS': '1', 'WLR_RENDERER': 'pixman',
                      'LABWC_UPDATE_ACTIVATION_ENV': '0', 'WLR_XWAYLAND': '/lab/usr/bin/Xwayland'}
        parent_env.pop('WAYLAND_DISPLAY')
        parent = self.spawn('parent', ['/lab/usr/bin/labwc', '-C', '/tmp/f030-lab'], parent_env)
        self.display('parent', parent, '/lab/usr/bin/labwc', '/run/f030-parent/wayland-0')
        compositor_env = {**self.env, 'WAYLAND_DISPLAY': '/run/f030-parent/wayland-0',
                          'WLR_BACKENDS': 'wayland', 'WLR_WL_OUTPUTS': '1', 'WLR_RENDERER': 'pixman',
                          'KYWC_RENDERER': 'pixman', 'XDG_CURRENT_DESKTOP': 'GXDE'}
        compositor = self.spawn('compositor', ['/gx/usr/bin/gxde-wlcom', '-d', '-D', 'noxwayland',
                                              '-D', 'logtostdout'], compositor_env)
        self.display('compositor', compositor, '/gx/usr/bin/gxde-wlcom', '/run/f030/wayland-0')

        def owner_ready():
            if self.api.NameHasOwner(SERVICE, timeout=2):
                return str(self.api.GetNameOwner(SERVICE, timeout=2))
            return None

        owner = self.until(owner_ready, 'real gxde-wlcom did not acquire org.gxde.Portal')
        pid = int(self.api.GetConnectionUnixProcessID(owner, timeout=2))
        uid = int(self.api.GetConnectionUnixUser(owner, timeout=2))
        require(owner.startswith(':') and pid == compositor.pid and uid == os.getuid(),
                'Portal unique owner is not the authenticated compositor process')
        self.identity['portal'] = {**process_identity(pid, '/gx/usr/bin/gxde-wlcom'),
                                   'busName': owner, 'uid': uid, 'service': SERVICE}
        write_json('identity.json', self.identity)
        self.stage('native-service-attested')

    def check_owner(self):
        portal = self.identity['portal']
        require(str(self.api.GetNameOwner(SERVICE, timeout=2)) == portal['busName']
                and int(self.api.GetConnectionUnixProcessID(portal['busName'], timeout=2)) == portal['pid'],
                'Portal unique owner or process changed during the case')
        process_identity(portal['pid'], '/gx/usr/bin/gxde-wlcom')

    def run_scenario(self):
        process = self.spawn('scenarios', ['/usr/bin/python3', '-B', '/probe/scenarios.py', self.mode], self.env)
        self.identity['scenarios'] = process_identity(process.pid, '/usr/bin/python3')
        write_json('identity.json', self.identity)
        self.stage('scenario-started')
        deadline = time.monotonic() + 60
        while process.poll() is None:
            self.check_running()
            require(time.monotonic() < deadline, 'scenario exceeded its 60-second private-session deadline')
            time.sleep(0.03)
        self.run['scenarioExitCode'] = process.returncode
        self.check_running()
        self.check_owner()
        self.stage('scenario-exited')

    def stop(self, name):
        entry = self.children.get(name)
        if entry is None:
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
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
                self.run['errors'].append(f'{name} required SIGKILL during cleanup')
        record['returnCode'] = process.returncode
        record['endedNs'] = time.time_ns()
        (EVIDENCE / (name + '.exit-code')).write_text(str(process.returncode) + '\n', encoding='ascii')
        if name == 'scenarios':
            self.run['scenarioExitCode'] = process.returncode
        self.record_processes()

    def cleanup(self):
        def attempt(description, function):
            try:
                function()
            except Exception as error:
                self.run['errors'].append(f'{description}: {type(error).__name__}: {error}')
                traceback.print_exc()

        attempt('stop scenarios', lambda: self.stop('scenarios'))
        if self.bus is not None and self.identity.get('monitor', {}).get('active'):
            attempt('final monitor barrier', lambda: self.barrier('Final'))
        for name in ('compositor', 'parent'):
            attempt('stop ' + name, lambda name=name: self.stop(name))
        if self.bus is not None and self.identity.get('monitor', {}).get('active'):
            attempt('drain monitor barrier', lambda: self.barrier('Drained'))
        attempt('stop monitor', lambda: self.stop('dbus-monitor'))
        if self.monitor_reader is not None:
            self.monitor_reader.close()
        if self.bus is not None:
            attempt('close observer connection', self.bus.close)
        attempt('stop daemon', lambda: self.stop('dbus-daemon'))
        for stream in self.streams:
            stream.close()
        write_json('identity.json', self.identity)
        self.stage('processes-stopped')

    def audit(self):
        try:
            result = json.loads((EVIDENCE / 'result.json').read_text(encoding='utf-8'))
            require(result['mode'] == self.mode, 'scenario result mode does not match sandbox mode')
            caller, owner = result['consumerBus'], result['owner']
            require(isinstance(caller, str) and re.fullmatch(r':\d+\.\d+', caller),
                    'scenario did not record an actual unique consumer bus name')
            require(owner == self.identity.get('portal', {}).get('busName'),
                    'scenario owner does not match the attested real compositor')
            self.run['scenarioReportedPassed'] = result['passed']
            if result['passed'] is not True and self.run['scenarioExitCode'] == 0:
                self.run['errors'].append('scenario exited zero without a passing result')
            require(self.children['dbus-monitor']['process'].returncode is not None,
                    'wire audit attempted before monitor exit')
            from audit import audit
            verdict = audit(EVIDENCE / 'bus.log', caller, owner, self.mode)
            require(isinstance(verdict, dict) and isinstance(verdict.get('passed'), bool),
                    'wire audit returned no explicit verdict')
            self.run['auditExitCode'] = 0 if verdict['passed'] else 1
        except Exception as error:
            traceback.print_exc()
            verdict = {'passed': False, 'errors': [f'{type(error).__name__}: {error}'],
                       'mode': self.mode, 'auditUnavailable': True}
            self.run['auditExitCode'] = 1
        write_json('wire-audit.json', verdict)
        (EVIDENCE / 'audit.exit-code').write_text(str(self.run['auditExitCode']) + '\n', encoding='ascii')
        self.stage('wire-audit-complete')

    def execute(self):
        try:
            self.check_running()
            self.attest()
            self.start_bus()
            self.start_monitor()
            self.start_compositors()
            self.run_scenario()
        except Exception as error:
            self.run['errors'].append(f'{type(error).__name__}: {error}')
            traceback.print_exc()
        finally:
            self.cleanup()
        self.audit()
        self.observe_cancellation()
        self.run['passed'] = (self.run['scenarioExitCode'] == 0 and self.run['auditExitCode'] == 0
                              and not self.run['errors'] and self.stopping_signal is None)
        self.run['exitCode'] = 0 if self.run['passed'] else (128 + self.stopping_signal if self.stopping_signal else 1)
        self.run['finishedNs'] = time.time_ns()
        self.run['signal'] = self.stopping_signal
        write_json('run.json', self.run)
        return self.run['exitCode']


def main():
    require(len(sys.argv) == 2 and sys.argv[1] in MODES, 'usage: sandbox.py MODE')
    os.umask(0o077)
    sandbox = Sandbox(sys.argv[1])
    for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(number, sandbox.interrupted)
    return sandbox.execute()


if __name__ == '__main__':
    sys.exit(main())
