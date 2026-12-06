#!/usr/bin/env python3
"""Private native dual-head absence case; no gesture, service or focus override."""
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import time
import traceback

E = Path('/evidence')
R = Path('/run/f132')
LAB = '/lab/usr/bin/'
PORTAL = 'org.gxde.Portal'
NAMES = ('target1', 'target2', 'chooser1', 'chooser2')
IDS = {name: 'org.gxde.F132.Absent.' + name for name in NAMES}
COUNTERS = {'key', 'mouseButton', 'mouseMove', 'wheel', 'touch', 'tablet', 'inputMethod',
            'dragEnter', 'dragMove', 'dragLeave', 'drop', 'activationChange', 'windowStateChange'}
result = dict(case='F132-absent-dual', passed=False, dragExercised=False,
              boundary='No held gesture or delivery claim. Native passive begin(host), invalid title, cancel and '
                       'post-cancel still-live ID selection; NotFound is a local admission gate, not compositor denial.',
              processes={}, phases={}, wire={})
children = []
streams = []


def need(ok, message):
    if not ok:
        raise AssertionError(message)


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def start(label, args, *, client=False, trace=False):
    output = (E / (label + '.stdout')).open('wb', buffering=0)
    error = (E / (label + '.stderr')).open('wb', buffering=0)
    streams.extend((output, error))
    env = dict(os.environ)
    if trace:
        env['WAYLAND_DEBUG'] = 'client'
    process = sp.Popen(args, stdin=sp.PIPE if client else sp.DEVNULL,
                       stdout=sp.PIPE if client else output, stderr=error, env=env)
    entry = dict(pid=process.pid, argv=args, exitCode=None, stop=None)
    result['processes'][label] = entry
    children.append((label, process, entry))
    return dict(name=label, process=process, output=output, buffer=b'') if client else process


def run(label, args):
    process = start(label, args)
    try:
        code = process.wait(4)
    except sp.TimeoutExpired:
        raise AssertionError(label + ' timed out')
    need(code == 0, f'{label} exited {code}; see raw stdout/stderr')
    return (E / (label + '.stdout')).read_text()


def read_event(peer, expected):
    process = peer['process']
    deadline = time.monotonic() + 5
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while b'\n' not in peer['buffer']:
            remaining = deadline - time.monotonic()
            need(remaining > 0 and selector.select(remaining), peer['name'] + ': missing ' + expected)
            chunk = os.read(process.stdout.fileno(), 65536)
            need(chunk, peer['name'] + ': exited before ' + expected)
            peer['output'].write(chunk)
            peer['buffer'] += chunk
    line, peer['buffer'] = peer['buffer'].split(b'\n', 1)
    observed = json.loads(line)
    need(observed['e'] == expected, f"{peer['name']}: expected {expected}, got {observed}")
    return observed


def command(peer, letter, event):
    need(peer['process'].poll() is None, peer['name'] + ': peer died')
    peer['process'].stdin.write(letter.encode('ascii'))
    peer['process'].stdin.flush()
    return read_event(peer, event)


def identity(pid, executable):
    need(Path(f'/proc/{pid}/exe').samefile(executable), 'Child executable identity mismatch')
    namespaces = {kind: os.readlink(f'/proc/{pid}/ns/{kind}') for kind in ('pid', 'net', 'mnt', 'ipc', 'uts', 'user')}
    need(all(value == os.readlink('/proc/self/ns/' + kind) for kind, value in namespaces.items()), 'Child escaped private namespace')
    status = Path(f'/proc/{pid}/status').read_text()
    capabilities = dict(re.findall(r'^(Cap\w+):\s*([0-9a-f]+)$', status, re.M))
    need(len(capabilities) == 5 and all(int(value, 16) == 0 for value in capabilities.values()), 'Child retained capabilities')
    return dict(pid=pid, executable=os.readlink(f'/proc/{pid}/exe'), sha256=digest(executable),
                namespaces=namespaces, capabilities=capabilities)


def socket_ready(process, path, executable):
    deadline = time.monotonic() + 4
    while not path.exists():
        need(process.poll() is None and time.monotonic() < deadline, 'Private socket unavailable: ' + str(path))
        time.sleep(.02)
    info = path.lstat()
    need(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), 'Unowned private socket')
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(2)
        peer.connect(str(path))
        pid, uid, gid = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    need(pid == process.pid and uid == os.getuid(), 'Socket belongs to another process')
    return dict(path=str(path), uid=uid, gid=gid, identity=identity(pid, executable))


def head_geometry(head):
    need(head['enabled'] is True and head['transform'] == 'normal', 'Output disabled or transformed')
    modes = [mode for mode in head['modes'] if mode['current']]
    need(len(modes) == 1 and modes[0]['width'] > 0 and modes[0]['height'] > 0, 'Missing current native mode')
    scale = head['scale']
    need(scale in (1, 2) and modes[0]['width'] % scale == 0 and modes[0]['height'] % scale == 0,
         'Native logical geometry is not integral')
    return [head['position']['x'], head['position']['y'], int(modes[0]['width'] / scale), int(modes[0]['height'] / scale)]


def head_map(heads):
    need(len(heads) == 2 and {head['name'] for head in heads} == {'HEADLESS-1', 'HEADLESS-2'},
         'Expected two distinct enumerated native heads')
    return {head['name']: dict(geometry=head_geometry(head), dpr=head['scale']) for head in heads}


def validate(name, state, heads, bus_pid, compositor_pid):
    need(state['pid'] == result['processes'][name]['pid'] and state['appId'] == IDS[name]
         and state['role'] == name[:-1] and state['qpa'] == 'wayland' and state['dragExercised'] is False,
         name + ': wrong peer identity or backend')
    bus = state['bus']
    need(bus['hasOwner'] is False and bus['owner'] == ''
         and bus['ownerError'] == 'org.freedesktop.DBus.Error.NameHasNoOwner'
         and PORTAL not in bus['activatableNames'] and bus['busId'] and bus['uniqueName']
         and bus['daemonPid'] == bus_pid, name + ': absent/nonactivatable bus exclusion not observed')
    if 'busId' not in result:
        result['busId'] = bus['busId']
    need(bus['busId'] == result['busId'], 'Private bus identity changed')
    observed_screens = {s['name']: dict(geometry=s['geometry'], dpr=s['dpr']) for s in state['screens']}
    need(len(state['screens']) == 2 and observed_screens == heads, name + ': Qt and native output geometry disagree')
    output = 'HEADLESS-' + name[-1]
    need(state['requestedOutput'] == output and state['output'] == output and state['outputId'] > 0
         and state['outputScale'] == heads[output]['dpr'] and state['screenGeometry'] == heads[output]['geometry']
         and state['visible'] is True and state['exposed'] is True and state['windowState'] == 0
         and state['paints'] > 0 and state['compositorPid'] == compositor_pid,
         name + ': not a real normally mapped window on its native head')
    counts = state['eventDispatchCounts']
    need(set(counts) == COUNTERS and all(type(value) is int and value >= 0 for value in counts.values()),
         name + ': missing event instrumentation')
    receiver = state['receiver']
    need(receiver['instrumented'] is True and receiver['acceptDrops'] is True
         and all(type(receiver[key]) is int and receiver[key] == 0 for key in ('enters', 'moves', 'leaves', 'drops'))
         and receiver['offeredFormats'] == [] and receiver['received'] == [],
         name + ': unexpected actual receiver event or data')
    need(state['dragSignals'] == dict(started=0, ended=0, dropped=0), 'Unexpected drag signal; monitor is unsupported')


def canonical(windows):
    return sorted(windows, key=lambda row: row['appId'])


def owned_rows(state):
    windows = state['rows']
    need(len(windows) == 4 and {row['appId'] for row in windows} == set(IDS.values())
         and len({row['id'] for row in windows}) == 4
         and all(row['id'].startswith('wayland:') and row['minimized'] is False for row in windows),
         'Native task rows do not contain all four independent normal windows')
    for row in windows:
        name = next(name for name, app_id in IDS.items() if app_id == row['appId'])
        need(row['title'] == f'F132 absent {name[:-1]} HEADLESS-{name[-1]}', 'Native row title is not the owned peer')


def same_effects(name, before, after):
    for key in ('output', 'outputId', 'screenGeometry', 'outputScale', 'visible', 'exposed', 'active',
                'windowState', 'eventDispatchCounts', 'receiver', 'dragSignals'):
        need(before[key] == after[key], f'{name}: passive path changed {key}: {before[key]} -> {after[key]}')
    need(canonical(before['rows']) == canonical(after['rows']), name + ': native rows changed')


def wire_audit(name, before, after):
    wire = (E / (name + '.stderr')).read_text()
    begin, end = 'F132 ABSENT PASSIVE BEGIN\n', 'F132 ABSENT PASSIVE END\n'
    need(wire.count(begin) == 1 and wire.count(end) == 1, name + ': missing raw passive interval')
    setup, rest = wire.split(begin)
    passive, shutdown = rest.split(end)
    pattern = re.compile(r'(->\s+)?(\w+)[@#](\d+)\.(\w+)\((.*)\)\s*$')

    def events(text):
        return [(bool(m[1]), m[2], int(m[3]), m[4], m[5])
                for line in text.splitlines() if (m := pattern.search(line))]

    all_events, initial, during = events(wire), events(setup), events(passive)
    need(all_events and initial and any(i == 'wl_registry' and m == 'global' for _, i, _, m, _ in initial),
         name + ': no native protocol instrumentation')
    surfaces, tops, outputs, xdg_outputs = {}, {}, {}, {}
    for request, interface, oid, method, args in initial:
        if request and interface == 'xdg_wm_base' and method == 'get_xdg_surface':
            match = re.fullmatch(r'new id xdg_surface[@#](\d+), wl_surface[@#](\d+)', args)
            need(match is not None, 'Unparsed xdg surface binding')
            surfaces[int(match[1])] = int(match[2])
        elif request and interface == 'xdg_surface' and method == 'get_toplevel':
            match = re.fullmatch(r'new id xdg_toplevel[@#](\d+)', args)
            need(match is not None and oid in surfaces, 'Unparsed top-level binding')
            tops[int(match[1])] = dict(surface=surfaces[oid])
        elif request and interface == 'xdg_toplevel' and method in ('set_title', 'set_app_id'):
            need(oid in tops, 'Unbound native top-level identity')
            tops[oid][method] = json.loads(args)
        elif request and interface == 'zxdg_output_manager_v1' and method == 'get_xdg_output':
            match = re.fullmatch(r'new id zxdg_output_v1[@#](\d+), wl_output[@#](\d+)', args)
            need(match is not None, 'Unparsed xdg output binding')
            xdg_outputs[int(match[1])] = int(match[2])
        elif not request and method == 'name' and interface in ('wl_output', 'zxdg_output_v1'):
            output_id = oid if interface == 'wl_output' else xdg_outputs[oid]
            outputs[output_id] = json.loads(args)

    # A registry trace alone does not establish an input or receiving channel.
    globals_, roots = {}, {'wl_seat': {}, 'wl_data_device_manager': {}}
    capabilities = {}
    channel_interfaces = dict(pointer='wl_pointer', keyboard='wl_keyboard', touch='wl_touch', dataDevice='wl_data_device')
    bindings = {interface: {} for interface in channel_interfaces.values()}
    for request, interface, oid, method, args in initial:
        if not request and interface == 'wl_registry' and method == 'global':
            match = re.fullmatch(r'(\d+), "([^"]+)", (\d+)', args)
            need(match is not None, name + ': unparsed registry advertisement')
            globals_[int(match[1])] = (match[2], int(match[3]))
        elif request and interface == 'wl_registry' and method == 'bind':
            match = re.fullmatch(r'(\d+), "([^"]+)", (\d+), new id (\w+|\[unknown\])[@#](\d+)', args)
            need(match is not None, name + ': unparsed registry binding')
            global_id, family, version, child = int(match[1]), match[2], int(match[3]), int(match[5])
            if family in roots:
                need(global_id in globals_ and globals_[global_id][0] == family
                     and 0 < version <= globals_[global_id][1] and match[4] in (family, '[unknown]'),
                     name + ': input/receiver binding lacks its advertised global')
                roots[family][child] = dict(objectId=child, globalId=global_id, version=version)
        elif not request and interface == 'wl_seat' and method == 'capabilities':
            need(oid in roots['wl_seat'] and args.isdecimal(), name + ': unbound seat capability observation')
            capabilities[oid] = int(args)
        elif request and interface == 'wl_seat' and method in ('get_pointer', 'get_keyboard', 'get_touch'):
            family = 'wl_' + method.removeprefix('get_')
            match = re.fullmatch(r'new id ' + family + r'[@#](\d+)', args)
            need(oid in roots['wl_seat'] and match is not None, name + ': unbound native input device')
            child = int(match[1])
            bindings[family][child] = dict(objectId=child, seatId=oid)
        elif request and interface == 'wl_data_device_manager' and method == 'get_data_device':
            match = re.fullmatch(r'new id wl_data_device[@#](\d+), wl_seat[@#](\d+)', args)
            need(oid in roots['wl_data_device_manager'] and match is not None
                 and int(match[2]) in roots['wl_seat'], name + ': receiver lacks a real manager/seat binding')
            child, seat = int(match[1]), int(match[2])
            bindings['wl_data_device'][child] = dict(objectId=child, seatId=seat, managerId=oid)
        elif request and interface in bindings and method in ('release', 'destroy'):
            bindings[interface].pop(oid, None)
        elif request and interface == 'wl_seat' and method == 'release':
            roots['wl_seat'].pop(oid, None)
            capabilities.pop(oid, None)

    channels = {}
    for channel, interface in channel_interfaces.items():
        observed = list(bindings[interface].values())
        required_capability = {'pointer': 1, 'keyboard': 2, 'touch': 4}.get(channel)
        for binding in observed:
            seat = binding['seatId']
            need(seat in roots['wl_seat'] and seat in capabilities,
                 name + ': channel seat has no live native capability observation')
            if required_capability is not None:
                need(capabilities[seat] & required_capability,
                     name + ': input binding is not backed by its native seat capability')
        terminated = any(request and method in ('release', 'destroy') and (
            (family == interface and oid in bindings[interface])
            or (family == 'wl_seat' and any(binding['seatId'] == oid for binding in observed)))
            for request, family, oid, method, _ in during)
        available = bool(observed) and not terminated
        channels[channel] = dict(available=available, bindings=observed,
            reason='bound-through-passive-interval' if available else
                   'binding-released-during-passive-interval' if terminated else 'no-native-binding-before-passive-interval')
    if name.startswith('target'):
        need(channels['dataDevice']['available'], name + ': cannot claim receiver zeros without a live seat-bound data device')
    matching = [top for top in tops.values() if top.get('set_title') == before['title'] and top.get('set_app_id') == IDS[name]]
    need(len(matching) == 1, name + ': no uniquely identified owned xdg top-level')
    surface = matching[0]['surface']

    def membership(trace):
        entered = set()
        attachments = 0
        for request, interface, oid, method, args in trace:
            if interface != 'wl_surface' or oid != surface:
                continue
            if not request and method in ('enter', 'leave'):
                match = re.fullmatch(r'wl_output[@#](\d+)', args)
                need(match is not None, 'Unparsed native surface output event')
                output = int(match[1])
                if method == 'enter':
                    entered.add(output)
                else:
                    need(output in entered, 'Unbalanced native output leave')
                    entered.remove(output)
            if request and method == 'attach' and re.match(r'wl_buffer[@#]\d+,', args):
                attachments += 1
        return entered, attachments

    initial_outputs, attached = membership(initial)
    final_outputs, _ = membership(initial + during)
    need(attached > 0 and initial_outputs == {before['outputId']} and final_outputs == {after['outputId']}
         and outputs[before['outputId']] == before['output'] and outputs[after['outputId']] == after['output'],
         name + ': actual buffer/surface-enter evidence does not prove the reported head before and after')
    requests = [(i, m) for request, i, _, m, _ in during if request]
    forbidden = [(i, m) for i, m in requests if m in ('activate', 'request_activate', 'get_activation_token',
        'set_minimized', 'unset_minimized', 'set_maximized', 'unset_maximized', 'set_fullscreen', 'unset_fullscreen',
        'start_drag', 'set_selection', 'set_primary_selection', 'receive')
        or i.startswith(('zwlr_virtual_pointer', 'zwp_virtual_keyboard', 'org_kde_kwin_fake_input'))
        or (i == 'zwlr_foreign_toplevel_handle_v1' and m != 'destroy')]
    need(not forbidden, name + ': unauthorized native request: ' + str(forbidden))
    need(not any(request and i == 'wl_surface' and oid == surface and m == 'attach'
                 and not re.match(r'wl_buffer[@#]\d+,', args)
                 for request, i, oid, m, args in during), name + ': owned surface was unmapped')
    received = dict(pointer=0, keyboard=0, touch=0, drag=0, dataTransfer=0)
    for request, interface, _, method, _ in during:
        if not request and interface == 'wl_pointer' and method in ('button', 'motion', 'axis', 'enter', 'leave'):
            received['pointer'] += 1
        if not request and interface == 'wl_keyboard' and method in ('key', 'enter', 'leave'):
            received['keyboard'] += 1
        if not request and interface == 'wl_touch' and method in ('down', 'up', 'motion', 'cancel'):
            received['touch'] += 1
        if not request and interface == 'wl_data_device' and method in ('data_offer', 'enter', 'motion', 'drop'):
            received['drag'] += 1
        if (request and interface == 'wl_data_offer' and method == 'receive') or (
                not request and interface == 'wl_data_source' and method == 'send'):
            received['dataTransfer'] += 1
    need(not any(received.values()), name + ': actual input/data events during the passive interval')
    # Keep unavailable protocol channels distinct from measured zero events.
    for channel in ('pointer', 'keyboard', 'touch'):
        if not channels[channel]['available']:
            received[channel] = None
    if not channels['dataDevice']['available']:
        received['drag'] = received['dataTransfer'] = None
    if name.startswith('chooser'):
        app_ids = {json.loads(args) for request, i, _, m, args in all_events
                   if not request and i == 'zwlr_foreign_toplevel_handle_v1' and m == 'app_id'}
        need(set(IDS.values()) <= app_ids, name + ': native wire did not publish all owned task rows')
    need(not any(request and (m == 'start_drag' or i.startswith(('zwlr_virtual_pointer', 'zwp_virtual_keyboard')))
                 for request, i, _, m, _ in all_events), 'Unexpected gesture or input injector')
    return dict(surfaceId=surface, outputNames=outputs, beforeOutputIds=sorted(initial_outputs),
                afterOutputIds=sorted(final_outputs), nativeBufferAttachments=attached,
                totalProtocolEvents=len(all_events), passiveProtocolEvents=len(during),
                passiveRequests=len(requests), forbiddenRequests=forbidden, receivedProtocolCounts=received,
                protocolChannels=channels, seatBindings=list(roots['wl_seat'].values()), seatCapabilities=capabilities,
                dataDeviceManagerBindings=list(roots['wl_data_device_manager'].values()),
                initialActivationRequests=[(i, m) for request, i, _, m, _ in initial
                                           if request and m in ('activate', 'request_activate', 'get_activation_token')],
                shutdownProtocolEvents=len(events(shutdown)))


def main():
    need(len(sys.argv) == 2 and sys.argv[1] in ('equal', 'mixed'), 'Invalid scale case')
    mode = result['mode'] = sys.argv[1]
    need(os.getuid() == 1000 and os.getcwd() == '/tmp' and os.environ['HOME'] == '/tmp/f132-home'
         and os.environ['XDG_RUNTIME_DIR'] == str(R) and os.environ['QT_QPA_PLATFORM'] == 'wayland'
         and os.environ['WLR_BACKENDS'] == 'headless' and os.environ['WLR_RENDERER'] == 'pixman'
         and os.environ['WLR_HEADLESS_OUTPUTS'] == '2'
         and not any(os.getenv(key) for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'WAYLAND_SOCKET',
                                               'DBUS_SESSION_BUS_ADDRESS', 'DBUS_SYSTEM_BUS_ADDRESS')),
         'Inherited workstation environment or non-headless invocation')
    namespaces = {}
    for kind in ('pid', 'net', 'mnt', 'ipc', 'uts', 'user'):
        outer = os.environ['F132_OUTER_' + kind.upper()]
        inner = os.readlink('/proc/self/ns/' + kind)
        need(re.fullmatch(kind + r':\[\d+\]', outer) and outer != inner, 'Host namespace: ' + kind)
        namespaces[kind] = dict(outer=outer, inner=inner)
    mounts = Path('/proc/self/mountinfo').read_text()
    (E / 'mountinfo.txt').write_text(mounts)
    mount_rows = [line.split() for line in mounts.splitlines()]
    for path in ('/usr', '/lab', '/probe/client', '/probe/driver.py'):
        need(any(row[4] == path and 'ro' in row[5].split(',') for row in mount_rows), 'Writable input mount: ' + path)
    need(not Path('/dev/dri').exists() and not Path('/dev/input').exists()
         and not Path('/run/user').exists() and not Path('/tmp/.X11-unix').exists()
         and not Path('/etc/machine-id').exists(), 'Workstation identity, socket or device leaked')
    network = Path('/proc/net/dev').read_text()
    (E / 'network-devices.txt').write_text(network)
    interfaces = re.findall(r'^\s*([^:\s]+):', network, re.M)
    need(interfaces == ['lo'], 'Private network does not contain exactly the isolated loopback')
    expected_hashes = {}
    for line in Path('/probe/inputs.sha256').read_text().splitlines():
        expected, path = line.split('  ', 1)
        need(digest(path) == expected, 'Input hash mismatch: ' + path)
        expected_hashes[path] = expected
    result['isolation'] = dict(namespaces=namespaces, devices=sorted(os.listdir('/dev')),
        inputs=expected_hashes, supervisor=identity(os.getpid(), '/usr/bin/python3'),
        inheritedDisplay=False, inheritedBus=False, runtimeReadOnly=True, networkInterfaces=interfaces)
    os.umask(0o077)
    for path in (Path('/tmp/f132-home'), R, R / 'empty', R / 'services', R / 'labwc'):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    need(stat.S_IMODE(R.stat().st_mode) == 0o700, 'Unsafe runtime permissions')
    bus_config = '''<busconfig><type>session</type><listen>unix:path=/run/f132/bus</listen>
<auth>EXTERNAL</auth><servicedir>/run/f132/services</servicedir>
<policy context="default"><allow user="*"/><allow own="*"/>
<allow send_destination="*"/><allow receive_sender="*"/></policy></busconfig>'''
    (R / 'bus.conf').write_text(bus_config)
    (E / 'bus.conf').write_text(bus_config)
    bus = start('dbus', ['/usr/bin/dbus-daemon', '--nofork', '--nopidfile', '--config-file=' + str(R / 'bus.conf')])
    result['busSocket'] = socket_ready(bus, R / 'bus', '/usr/bin/dbus-daemon')
    os.environ['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=/run/f132/bus'
    os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=/run/f132/no-system-bus'
    monitor = start('bus-monitor', ['/usr/bin/dbus-monitor', '--session',
        "type='signal',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.gxde.Portal'",
        "type='method_call',destination='org.gxde.Portal'"])
    deadline = time.monotonic() + 3
    while 'member=NameAcquired' not in (E / 'bus-monitor.stdout').read_text():
        need(monitor.poll() is None and time.monotonic() < deadline, 'Bus monitor did not become ready')
        time.sleep(.02)
    result['processes']['bus-monitor']['identity'] = identity(monitor.pid, '/usr/bin/dbus-monitor')
    (R / 'labwc' / 'autostart').write_text('')
    (R / 'labwc' / 'rc.xml').write_text('<labwc_config/>')
    compositor = start('labwc', [LAB + 'labwc', '-C', str(R / 'labwc')])
    result['compositorSocket'] = socket_ready(compositor, R / 'wayland-0', LAB + 'labwc')
    os.environ['WAYLAND_DISPLAY'] = 'wayland-0'
    result['compositorVersion'] = run('version', [LAB + 'labwc', '--version']).strip()
    initial = json.loads(run('outputs-initial', [LAB + 'wlr-randr', '--json']))
    observed = head_map(initial)
    width = observed['HEADLESS-1']['geometry'][2] * observed['HEADLESS-1']['dpr']
    run('configure-outputs', [LAB + 'wlr-randr', '--output', 'HEADLESS-1', '--on', '--scale', '1', '--pos', '0,0',
        '--output', 'HEADLESS-2', '--on', '--scale', '2' if mode == 'mixed' else '1', '--pos', f'{int(width)},0'])
    heads_raw = result['outputsBefore'] = json.loads(run('outputs-before', [LAB + 'wlr-randr', '--json']))
    heads = head_map(heads_raw)
    need(heads['HEADLESS-1']['geometry'][:2] == [0, 0] and heads['HEADLESS-1']['dpr'] == 1
         and heads['HEADLESS-2']['geometry'][0] == heads['HEADLESS-1']['geometry'][2]
         and heads['HEADLESS-2']['geometry'][1] == 0
         and heads['HEADLESS-2']['dpr'] == (2 if mode == 'mixed' else 1), 'Native output layout did not apply')
    # Ordinary initial placement only. No focus, permission, taskbar, activation or minimization rule.
    rules = []
    for name in NAMES:
        x, y, _, height = heads['HEADLESS-' + name[-1]]['geometry']
        rules.append(f'<windowRule identifier="{IDS[name]}"><action name="MoveTo" '
                     f'x="{x + 24}" y="{y + (24 if name.startswith("target") else height // 2 + 12)}"/></windowRule>')
    config = '<labwc_config><windowRules>' + ''.join(rules) + '</windowRules></labwc_config>'
    (R / 'labwc' / 'rc.xml').write_text(config)
    (E / 'labwc.xml').write_text(config)
    compositor.send_signal(signal.SIGHUP)
    registry = run('registry', [LAB + 'wayland-info'])
    globals_ = re.findall(r"interface: '([^']+)',\s+version:\s*(\d+)", registry)
    versions = {name: int(version) for name, version in globals_}
    need(sum(name == 'wl_output' for name, _ in globals_) == 2
         and versions.get('zwlr_foreign_toplevel_manager_v1', 0) >= 3
         and versions.get('xdg_wm_base', 0) >= 1 and versions.get('wl_seat', 0) >= 1
         and 'treeland_dde_shell_manager_v1' not in versions, 'Unexpected native fallback/drag-monitor capabilities')
    result['protocols'] = versions
    result['permissionBoundary'] = dict(busConfigSha256=digest(R / 'bus.conf'), labwcConfigSha256=digest(R / 'labwc' / 'rc.xml'),
        nativePolicy='Default labwc focus and foreign-toplevel permissions; only initial MoveTo rules for owned windows',
        activationDirectories=[dict(path=str(R / 'services'), entries=sorted(p.name for p in (R / 'services').iterdir()))],
        syntheticService=False, inputInjector=False)
    peers = {}
    for name in NAMES:
        peer = peers[name] = start(name, ['/probe/client', name[:-1], 'HEADLESS-' + name[-1]], client=True, trace=True)
        state = read_event(peer, 'ready')
        validate(name, state, heads, bus.pid, compositor.pid)
        result['processes'][name]['identity'] = identity(peer['process'].pid, '/probe/client')

    def states(phase):
        need(bus.poll() is None and compositor.poll() is None and monitor.poll() is None, 'Native service/observer exited')
        captured = {name: command(peer, 's', 'state') for name, peer in peers.items()}
        result['phases'][phase] = captured
        for name, state in captured.items():
            validate(name, state, heads, bus.pid, compositor.pid)
            if name.startswith('chooser'):
                owned_rows(state)
        return captured

    baseline = states('settling')
    deadline = time.monotonic() + 3
    keys = ('active', 'eventDispatchCounts', 'rows')
    while True:
        time.sleep(.05)
        current = states('before')
        if all(all(baseline[name][key] == current[name][key] for key in keys) for name in NAMES):
            baseline = current
            break
        need(time.monotonic() < deadline, 'Native window state did not settle before passive observation')
        baseline = current
    need(sum(baseline[name]['active'] for name in NAMES) <= 1, 'Conflicting baseline active native windows')
    for name in ('chooser1', 'chooser2'):
        need({row['appId'] for row in baseline[name]['rows'] if row['active']}
             == {IDS[n] for n in NAMES if baseline[n]['active']}, 'Qt/native baseline activation disagreement')
    for name, peer in peers.items():
        armed = command(peer, 'a', 'armed')
        validate(name, armed, heads, bus.pid, compositor.pid)
        same_effects(name, baseline[name], armed)
        if name.startswith('chooser'):
            need(armed['operation']['name'] == 'dragMonitorStart' and armed['operation']['code'] == 1
                 and 'Treeland' in armed['operation']['message'], 'Missing explicit native Unsupported monitor status')
        result['phases']['armed-' + name] = armed
    for chooser in ('chooser1', 'chooser2'):
        for letter, operation, code, active in (('b', 'beginHost', 0, True), ('i', 'invalidTitleSelection', 4, True),
                                               ('c', 'cancel', 0, False), ('x', 'cancelledLiveSelection', 4, False)):
            reply = command(peers[chooser], letter, operation)
            result['phases'][chooser + '-' + operation] = reply
            need(reply['operation']['name'] == operation and reply['operation']['code'] == code
                 and reply['operation']['expectedCode'] == code and reply['gridActive'] is active,
                 'Unexpected grid status or lifecycle')
            need(canonical(reply['gridRows']) == canonical(baseline[chooser]['rows']), 'Snapshot changed or lost a native head')
            argument = reply['operation']['argument']
            if letter == 'i':
                need(argument in {row['title'] for row in reply['rows']}
                     and argument not in {row['id'] for row in reply['rows']}, 'Invalid selection was not a live title/nonmember')
            if letter == 'x':
                need(argument in {row['id'] for row in reply['rows']}, 'Cancelled selection used a stale rather than live ID')
            current = states(chooser + '-' + operation + '-observed')
            for name in NAMES:
                same_effects(name, baseline[name], current[name])
    after = {}
    for name, peer in peers.items():
        after[name] = command(peer, 'z', 'after')
        validate(name, after[name], heads, bus.pid, compositor.pid)
        same_effects(name, baseline[name], after[name])
    result['phases']['after'] = after
    result['outputsAfter'] = json.loads(run('outputs-after', [LAB + 'wlr-randr', '--json']))
    need(result['outputsAfter'] == result['outputsBefore'], 'Native outputs changed during passive operations')
    need(not list((R / 'services').iterdir()) and digest(R / 'bus.conf') == result['permissionBoundary']['busConfigSha256']
         and digest(R / 'labwc' / 'rc.xml') == result['permissionBoundary']['labwcConfigSha256'], 'Activation/configuration boundary changed')
    for name, peer in peers.items():
        command(peer, 'q', 'quit')
        need(peer['process'].wait(3) == 0, name + ': nonzero real exit')
        result['wire'][name] = wire_audit(name, baseline[name], after[name])
    bus_trace = (E / 'bus-monitor.stdout').read_text()
    need('member=NameAcquired' in bus_trace and 'member=NameOwnerChanged' not in bus_trace
         and not re.search(r'destination=org\.gxde\.Portal(?:\s|;|$)', bus_trace),
         'Portal acquired ownership or received a method call during the private observation')
    need(bus.poll() is None and compositor.poll() is None and monitor.poll() is None, 'Private runtime exited prematurely')
    result['busMonitor'] = dict(readyObserved=True, portalOwnerChanges=0, portalMethodCalls=0,
                                rawSha256=digest(E / 'bus-monitor.stdout'))
    result['passiveNoRetarget'] = True
    result['passed'] = True


def interrupted(signum, _frame):
    raise RuntimeError('Private driver interrupted by signal ' + str(signum))


for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, interrupted)
try:
    main()
except Exception as error:
    result['passed'] = False
    result['error'] = str(error)
    traceback.print_exc()
finally:
    for label, process, entry in reversed(children):
        try:
            if process.poll() is None:
                entry['stop'] = 'supervisor-SIGTERM'
                process.terminate()
                try:
                    process.wait(2)
                except sp.TimeoutExpired:
                    entry['stop'] = 'supervisor-SIGKILL'
                    process.kill()
                    process.wait(2)
                    result['passed'] = False
                    result.setdefault('error', label + ': did not terminate normally')
            else:
                entry['stop'] = 'natural-exit'
            entry['exitCode'] = process.returncode
            (E / (label + '.exit')).write_text(str(process.returncode) + '\n')
            if entry['stop'] == 'supervisor-SIGTERM' and process.returncode not in (0, -signal.SIGTERM):
                result['passed'] = False
                result.setdefault('error', label + ': unexpected shutdown status ' + str(process.returncode))
        except Exception as error:
            result['passed'] = False
            result.setdefault('error', label + ': cleanup: ' + str(error))
    for stream in streams:
        stream.close()
    result['exitCode'] = 0 if result['passed'] else 1
    (E / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    (E / 'driver.exit').write_text(str(result['exitCode']) + '\n')
sys.exit(result['exitCode'])
