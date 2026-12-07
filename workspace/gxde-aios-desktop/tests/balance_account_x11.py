#!/usr/bin/env python3
"""Real installed Qt/DSH account-boundary witness; only closed-schema evidence leaves isolation."""
from contextlib import ExitStack
import argparse
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
import balance_x11 as base
from attachments.desktop import _Desktop
from balance_observation import (PrivacyGuard, collect_sample, validate_decision, _scan,
                                 _window_current, _ancestry_current, _ACCESSIBLE, _PROPERTIES)
from balance_refresh import _operable, _press_action

PROVIDERS = ('deepseek', 'gateway')
SCENARIOS = ('passive-open', 'passive-reload', 'late-a-success', 'b-forbidden', 'unset',
             'return-a-unqueried', 'return-a-query', 'completed-a-to-b', 'return-a-after-completed',
             'late-a-failure', 'b-to-a-unqueried', 'a-fresh-query', 'cancel-held', 'final-unset')
COUNTERS = ('deepseek', 'gateway_status', 'gateway_token', 'actions', 'deferred', 'views',
            'subscriptions', 'cancels', 'sets', 'unsets', 'releases', 'aborted', 'finished',
            'receivedResponses', 'liveData', 'syncs', 'unexpected', 'inference')
LABELS = {'deepseek': 'DeepSeek 余额', 'gateway': '中转余额', 'usage': '会话用量', 'stats': '会话统计'}
IDLE, MISSING, REFUSED = '未查询，请显式查询', '未配置', '查询失败（HTTP 403）'
AMOUNTS = {'deepseek': ('12.34 CNY', '23.45 CNY'), 'gateway': ('7.5 USD', '11.25 USD')}
STAGES = ('setup', 'start-stock-host', 'start-shipping-qt', 'cleanup')
FAILURE_REASONS = ('assertion', 'output-boundary', 'panel-control', 'credential-selection', 'panel-open',
                   'panel-observation', 'panel-receipt', 'panel-membership', 'panel-title', 'metric-labels',
                   'metric-caption', 'metric-money', 'pending-query', 'metric-value',
                   'http-observer', 'stream-observer', 'provider-observer',
                   *(provider + '-' + state for provider in PROVIDERS
                     for state in ('missing', 'idle', 'loading', 'forbidden', 'unrecognized')))


class ObservationFailure(base.SafeAbort):
    def __init__(self, reason):
        self.reason = reason

need = base.need


def validate_row(row):
    need(type(row) is dict)
    if row.get('kind') == 'failure':
        need(set(row) == {'kind', 'source', 'scenario', 'reason'}
             and row['source'] in (*PROVIDERS, 'none') and row['scenario'] in (*SCENARIOS, *STAGES)
             and row['reason'] in FAILURE_REASONS)
        return row
    need(set(row) == {'kind', 'source', 'scenario', 'observations', 'counts', 'delta', 'managedStore',
                     'noHiddenRequests', 'heldReleased', 'heldAborted', 'heldDeliveredBeforeDeadline', 'cancelObserved'}
         and row['kind'] == 'scenario' and row['source'] in PROVIDERS and row['scenario'] in SCENARIOS)
    validate_decision(row['observations'])
    for field in ('counts', 'delta'):
        need(type(row[field]) is dict and set(row[field]) == set(COUNTERS)
             and all(type(value) is int and 0 <= value <= 10000 for value in row[field].values()))
    for field in ('managedStore', 'noHiddenRequests', 'heldReleased', 'heldAborted', 'heldDeliveredBeforeDeadline', 'cancelObserved'):
        need(type(row[field]) is bool)
    return row


def failure(stage='setup', reason='assertion'):
    return {'kind': 'failure', 'source': 'none', 'scenario': stage, 'reason': reason}


def emit_failure(stage='setup'):
    sys.stdout.write(json.dumps(failure(stage), separators=(',', ':')) + '\n')
    sys.stdout.flush()


def control(op, **values):
    data = (json.dumps({'op': op, **values}, ensure_ascii=True, separators=(',', ':')) + '\n').encode('ascii')
    need(len(data) < 2048)
    descriptor = int(os.environ['GXDE_BALANCE_COMMAND_FD'])
    need(os.write(descriptor, data) == len(data))
    result = json.loads(base.bounded_line(int(os.environ['GXDE_BALANCE_REPLY_FD']), 15, 64))
    need(type(result) is dict and set(result) == {'ok'} and result['ok'] is True)


def press_panel(ui, window, labels, timeout=6):
    """Native AT-SPI action, bound to the captured window; no coordinates or application-body reads."""
    access = ui.accessibility
    deadline = time.monotonic() + timeout
    while True:
        need(ui.main.poll() is None and _window_current(access, ui.main.pid, window))
        snapshot = _scan(access, ui.main.pid, window.ref)
        matches = []
        for ref, node in snapshot.nodes.items():
            if not _operable(node):
                continue
            need(_window_current(access, ui.main.pid, window) and _ancestry_current(access, snapshot, ref))
            name = access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name')
            if name in labels:
                matches.append((ref, node, str(name), _press_action(access, ref)))
        need(len(matches) <= 1)
        if matches:
            ref, node, label, action = matches[0]
            need(_window_current(access, ui.main.pid, window) and _ancestry_current(access, snapshot, ref))
            current = _scan(access, ui.main.pid, window.ref)
            checked = current.nodes.get(ref)
            need(_operable(checked) and checked.parent == node.parent and checked.rect == node.rect
                 and _ancestry_current(access, current, ref)
                 and access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name') == label
                 and _press_action(access, ref) == action
                 and _window_current(access, ui.main.pid, window) and _ancestry_current(access, current, ref))
            accepted = access._call(*ref, 'org.a11y.atspi.Action', 'DoAction', access.dbus.Int32(action))
            need(isinstance(accepted, (bool, int)) and accepted == 1)
            return
        need(time.monotonic() < deadline)
        time.sleep(.04)


def panel_matches(nodes, bounds, source, expected, sources, diagnostic):
    def reject(reason):
        diagnostic[0] = reason
        return False
    def text(node):
        return node.text or node.name or ''
    def exact(value):
        return list({node.rect: node for node in nodes if text(node) == value}.values())
    if not exact('账户余额'):
        return reject('panel-title')
    labels = {key: exact(label) for key, label in LABELS.items()}
    if any(len(found) != 1 for found in labels.values()):
        return reject('metric-labels')
    labels = {key: found[0] for key, found in labels.items()}
    positions = []
    for provider in PROVIDERS:
        label = labels[provider]
        lx, ly, lw, lh = label.rect
        bottom = min((other.rect[1] for other in labels.values() if other is not label
                      and other.rect[1] > ly and other.rect[0] < lx + lw
                      and other.rect[0] + other.rect[2] > lx), default=bounds[3])
        block = [node for node in nodes if ly + lh - 2 <= node.rect[1] < bottom
                 and node.rect[0] >= lx - 2 and node.rect[0] + node.rect[2] <= lx + lw + 2]
        value = expected if provider == source else MISSING
        matches = {node.rect for node in block if text(node) == value}
        if len(matches) != 1:
            state = next((name for name, candidate in (('missing', MISSING), ('idle', IDLE),
                         ('loading', '查询中…'), ('forbidden', REFUSED))
                         if any(text(node) == candidate for node in block)), 'unrecognized')
            return reject(provider + '-' + state)
        positions.append(next(iter(matches)))
        captions = {node.rect: urls for node in block
                    if (urls := re.findall(r'''https?://[^\s<>"'（）]+''', text(node)))}
        if len(captions) != 1 or next(iter(captions.values())) != [sources[provider]['origin'] + sources[provider]['path']]:
            return reject('metric-caption')
        success = value in AMOUNTS[provider]
        if any(' · 查询时间 ' in text(node) for node in block) != success:
            return reject('metric-caption')
        money = {match for node in block for match in re.findall(r'\b[0-9]+(?:\.[0-9]+)?\s+(?:CNY|USD)\b', text(node))}
        if money != ({value} if success else set()):
            return reject('metric-money')
    if positions[0] == positions[1]:
        return reject('metric-value')
    # Session metrics are not balances; exact fixtures never become a combined total.
    allowed = {expected} if expected in AMOUNTS[source] else set()
    amounts = {match for node in nodes for match in re.findall(r'\b[0-9]+(?:\.[0-9]+)?\s+(?:CNY|USD)\b', text(node))}
    return (amounts == allowed and not any(text(node) == '查询中…' for node in nodes)) or reject('pending-query')


def observe_panel(ui, area, window, guard, sources, source, expected):
    deadline, stable = time.monotonic() + 8, None
    while True:
        diagnostic = ['panel-membership']
        need(ui.main.poll() is None)
        sample = collect_sample(ui.accessibility, ui.main.pid, area, mode='dialog', native_window=window)
        decision = sample.decide('render-nonzero', guard,
                                panel_check=lambda nodes, bounds: panel_matches(nodes, bounds, source, expected, sources, diagnostic))
        need(decision['value_gate_rejected'] is not True and decision['shape_gate_rejected'] is not True)
        if decision['allowed']:
            if stable is None:
                stable = time.monotonic()
            elif time.monotonic() - stable >= .15:
                return decision
        else:
            # Once the new account's clean state was visible, a late old result may not replace it.
            if stable is not None:
                raise ObservationFailure(diagnostic[0])
        if time.monotonic() >= deadline:
            raise ObservationFailure(diagnostic[0])
        time.sleep(.04)


def observe(args):
    ui, null = None, None
    step = 'panel-control'
    try:
        base.isolated()
        private = json.loads(os.environ.pop('GXDE_BALANCE_BOOTSTRAP'))
        need(type(private) is dict and set(private) == {'launchUrl', 'sessionId', 'sessionTitle', 'sources', 'denylist'})
        url = urlsplit(private['launchUrl'])
        need(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and not url.username and not url.password
             and private['sessionTitle'] == 'Balance witness')
        guard = PrivacyGuard(private['denylist'], private['launchUrl'])
        for name in private['denylist']:
            os.environ.pop(name, None)
        base.attest_display()
        work = base.ROOT / 'account-ui'
        work.mkdir(mode=0o700)
        null = os.open('/dev/null', os.O_RDWR)
        ui = _Desktop(args.app, args.app, work, {}, {}, Path('/dev/null'))
        ui.env.update({key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME', 'XDG_CONFIG_HOME',
                       'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
        for key in ('GXDE_BALANCE_BOOTSTRAP', 'GXDE_BALANCE_COMMAND_FD', 'GXDE_BALANCE_REPLY_FD'):
            ui.env.pop(key, None)
        base.seal_observer_files()
        ui.main = sp.Popen([str(args.app), '--chat'], cwd=work,
                           env=dict(ui.env, GXDE_DSH_LAUNCH_URL=private['launchUrl']),
                           stdin=null, stdout=null, stderr=null)
        ui.wait('shipping process', lambda: (Path('/proc') / str(ui.main.pid) / 'exe').exists())
        need((Path('/proc') / str(ui.main.pid) / 'exe').resolve(strict=True) == args.app)
        area = base.main_window(ui, null)
        ui.find('DSH connected')
        ui.click('Open conversation: ' + private['sessionTitle'])
        ui.find('Current conversation: ' + private['sessionTitle'])
        base.enable_balance(ui)
        window = None
        for source in PROVIDERS:
            for scenario in SCENARIOS:
                step = 'credential-selection'
                control('begin', source=source, scenario=scenario)
                expected = IDLE
                step = 'panel-control'
                if scenario == 'passive-open':
                    if window is not None:
                        press_panel(ui, window, ('Close', '关闭'))
                        ui.wait('closed owned balance panel', lambda: not _window_current(ui.accessibility, ui.main.pid, window))
                    step = 'panel-open'
                    window = base.click_balance_panel(ui)
                elif scenario == 'passive-reload':
                    press_panel(ui, window, ('Refresh extension', '刷新扩展'))
                elif scenario in ('late-a-success', 'late-a-failure'):
                    press_panel(ui, window, ('查询余额',))
                    control('held')
                    # No UI traversal while held: commit B, then deliver A's success/failure inside 2400 ms.
                    control('switch-release')
                elif scenario in ('b-forbidden', 'return-a-query', 'a-fresh-query'):
                    press_panel(ui, window, ('查询余额',))
                    expected = REFUSED if scenario == 'b-forbidden' else AMOUNTS[source][scenario == 'a-fresh-query']
                elif scenario in ('unset', 'final-unset'):
                    expected = MISSING
                elif scenario == 'cancel-held':
                    press_panel(ui, window, ('查询余额',))
                    control('held')
                    # Closing the actual KitPanel retires its generation and sends the stock WS pending cancel.
                    press_panel(ui, window, ('Close', '关闭'), timeout=1.2)
                    control('cancel-switch')
                    ui.wait('closed owned balance panel', lambda: not _window_current(ui.accessibility, ui.main.pid, window))
                    window = base.click_balance_panel(ui)
                step = 'panel-observation'
                decision = observe_panel(ui, area, window, guard, private['sources'], source, expected)
                step = 'panel-receipt'
                control('record', decision=decision)
        control('done')
        return 0
    except BaseException as error:
        # Fixed control refusal only; no UI, exception, input, subprocess output or secret can leave.
        try:
            reason = error.reason if isinstance(error, ObservationFailure) else step
            need(reason in FAILURE_REASONS)
            os.write(int(os.environ['GXDE_BALANCE_COMMAND_FD']), (json.dumps({'op': 'failed', 'reason': reason}) + '\n').encode('ascii'))
        except BaseException:
            pass
        return 1
    finally:
        if ui is not None:
            try:
                ui.close()
            except BaseException:
                pass
        if null is not None:
            os.close(null)


def argv_for(args):
    result = [sys.executable, '-B', str(Path(__file__).resolve())]
    for name in ('app', 'runtime', 'source_tree', 'host', 'node', 'evidence'):
        result += ['--' + name.replace('_', '-'), str(getattr(args, name))]
    for name in ('qt_prefix', 'sdk', 'qml_root'):
        if getattr(args, name):
            result += ['--' + name.replace('_', '-'), str(getattr(args, name))]
    return result


def prepare(args):
    base.isolated()
    need(not any(key in os.environ for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY')))
    os.chmod('/mnt', 0o700)
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
        path = Path(os.environ[key])
        need(base.contained(path, Path('/mnt')))
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        base.private_directory(path)
    base.ROOT.mkdir(parents=True, mode=0o700)
    os.chdir(base.ROOT)
    Path('/tmp/.X11-unix').mkdir(mode=0o1777)
    Path('/tmp/.X11-unix').chmod(0o1777)
    os.execvp('dbus-run-session', ['dbus-run-session', '--', *argv_for(args), '--worker'])


def worker(args):
    try:
        base.isolated()
        with ExitStack() as stack:
            base.private_display(stack)
            output = os.dup(sys.stdout.fileno())
            stack.callback(os.close, output)
            child = sp.Popen([str(args.node), '--disable-warning=ExperimentalWarning', str(args.host),
                              str(args.runtime), str(args.app), str(Path(__file__).resolve())],
                             cwd=base.ROOT, env=dict(os.environ, GXDE_BALANCE_SAFE_FD=str(output)),
                             stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, pass_fds=(output,))
            stack.callback(base.stop, child)
            code = child.wait(timeout=195)
        return code if 0 <= code <= 125 else 1
    except BaseException:
        emit_failure()
        return 1


def receive_safe(child):
    rows, pending = [], bytearray()
    deadline = time.monotonic() + 215
    rejected = timed_out = False
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            timed_out = True
            break
        if not select.select([child.stdout.fileno()], [], [], min(left, .2))[0]:
            continue
        chunk = os.read(child.stdout.fileno(), 8192)
        if not chunk:
            rejected = bool(pending)
            break
        pending.extend(chunk)
        while b'\n' in pending:
            end = pending.index(10)
            if end > 8192 or len(rows) >= len(PROVIDERS) * len(SCENARIOS) + 4:
                rejected = True
                break
            line = bytes(pending[:end])
            del pending[:end + 1]
            try:
                rows.append(validate_row(json.loads(line)))
            except BaseException:
                rejected = True
                break
        if rejected or len(pending) > 8192:
            rejected = True
            break
    if rejected or timed_out:
        os.killpg(child.pid, signal.SIGKILL)
        rows.append(failure(reason='output-boundary' if rejected else 'assertion'))
    code = child.wait(timeout=8)
    child.stdout.close()
    if not rows:
        rows.append(failure('start-stock-host'))
    return rows, code, rejected, timed_out


def accepted(rows):
    expected = [(source, scenario) for source in PROVIDERS for scenario in SCENARIOS]
    if [(row.get('source'), row.get('scenario')) for row in rows] != expected:
        return False
    previous = dict.fromkeys(COUNTERS, 0)
    for row in rows:
        if row['kind'] != 'scenario' or not row['observations']['allowed'] or not row['managedStore'] or not row['noHiddenRequests']:
            return False
        if any(row['counts'][key] - previous[key] != row['delta'][key] for key in COUNTERS):
            return False
        previous = row['counts']
        scenario, source, delta = row['scenario'], row['source'], row['delta']
        queried = scenario in ('late-a-success', 'b-forbidden', 'return-a-query', 'late-a-failure', 'a-fresh-query', 'cancel-held')
        for key in ('deepseek', 'gateway_status', 'gateway_token'):
            wanted = int(queried and (key == 'deepseek' if source == 'deepseek' else key.startswith('gateway_')))
            if delta[key] != wanted:
                return False
        if delta['actions'] != int(queried) or delta['deferred'] != int(queried):
            return False
        if row['counts']['unexpected'] or row['counts']['inference']:
            return False
        delayed = scenario in ('late-a-success', 'late-a-failure')
        if (delayed or scenario == 'cancel-held') and not row['heldReleased']:
            return False
        if row['heldDeliveredBeforeDeadline'] != delayed or (delayed and row['heldAborted']):
            return False
        if row['cancelObserved'] != (scenario == 'cancel-held') or row['heldAborted'] != (scenario == 'cancel-held'):
            return False
    return True


def run(args, original):
    source, runtime = args.source_tree, args.runtime
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    base.private_directory(lane)
    need(base.contained(home, lane / 'profile') and home.resolve() == home)
    need(base.contained(args.evidence, lane) and not any(args.evidence == lane / part
         or base.contained(args.evidence, lane / part) for part in ('profile', 'run', 'tmp')))
    need(base.contained(Path(__file__).resolve(), source) and base.contained(args.host, source)
         and os.access(args.app, os.X_OK) and os.access(args.node, os.X_OK))
    for command in ('bwrap', 'openssl', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox',
                    'xdotool', 'xprop', 'xwininfo', 'xdpyinfo'):
        need(shutil.which(command) is not None)
    args.evidence.mkdir(parents=True, exist_ok=True, mode=0o700)
    base.private_directory(args.evidence)
    output = Path(tempfile.mkdtemp(prefix='safe-balance-account-', dir=args.evidence))
    env = {'PATH': str(args.node.parent) + ':/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'M9_LANE': '/mnt', 'M9_TEST_HOME': '/mnt/profile/home', 'HOME': '/mnt/profile/home',
           'USERPROFILE': '/mnt/profile/home', 'DSH_HOME': '/mnt/profile/dsh', 'DSH_AGENTS_HOME': '/mnt/profile/agents',
           'XDG_CONFIG_HOME': '/mnt/profile/home/config', 'XDG_CACHE_HOME': '/mnt/profile/home/cache',
           'XDG_DATA_HOME': '/mnt/profile/home/data', 'XDG_STATE_HOME': '/mnt/profile/home/state',
           'XDG_RUNTIME_DIR': '/mnt/tmp/t/r', 'TMPDIR': '/mnt/tmp/t', 'PYTHONDONTWRITEBYTECODE': '1', 'CI': 'true',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_SCALE_FACTOR': '1',
           'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
           'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
           'CHOKIDAR_USEPOLLING': 'true', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/mnt/no-system-bus'}
    env.update({'GXDE_DISTRIBUTION_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in base.NAMESPACES})
    if args.qt_prefix:
        for key, leaf in (('LD_LIBRARY_PATH', 'lib'), ('QT_PLUGIN_PATH', 'plugins'), ('QML2_IMPORT_PATH', 'qml')):
            need((args.qt_prefix / leaf).is_dir())
            env[key] = str(args.qt_prefix / leaf)
    if args.sdk:
        libs = [args.sdk / 'lib', args.sdk / 'lib64']
        libs += sorted(path for path in (args.sdk / 'lib').iterdir() if path.name.endswith('-linux-gnu'))
        plugins = [args.sdk / 'plugins', *(path / 'qt6/plugins' for path in libs)]
        qml = [args.qml_root, args.sdk / 'qml', *(path / 'qt6/qml' for path in libs)]
        for key, paths in (('LD_LIBRARY_PATH', libs), ('QT_PLUGIN_PATH', plugins), ('QML_IMPORT_PATH', qml)):
            chosen = [str(path) for path in paths if path.is_dir()]
            chosen += env.get(key, '').split(os.pathsep) if env.get(key) else []
            env[key] = os.pathsep.join(dict.fromkeys(chosen))
    mounts = [source, runtime, args.app.parent, args.node.parent]
    if args.qt_prefix:
        mounts.append(args.qt_prefix)
    if args.sdk:
        mounts.append(args.sdk)
    need(all(path not in (Path('/'), Path('/root'), Path('/home'), Path.home().resolve(), home)
             and path.is_dir() and not lane.is_relative_to(path) and not path.is_relative_to(lane / 'profile') for path in mounts))
    (lane / 'run').mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='safe-balance-account-bootstrap-', dir=lane / 'run') as temporary:
        bootstrap = Path(temporary)
        (bootstrap / 'hosts').write_text('127.0.0.1 localhost api.deepseek.com\n::1 localhost\n', encoding='ascii')
        (bootstrap / 'resolv.conf').write_text('nameserver 127.0.0.1\n', encoding='ascii')
        command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--uid', '0', '--gid', '0',
                   '--cap-drop', 'ALL', '--clearenv', '--ro-bind', '/usr', '/usr']
        for path in ('/bin', '/sbin', '/lib', '/lib64'):
            if Path(path).is_symlink():
                command += ['--symlink', os.readlink(path), path]
            elif Path(path).is_dir():
                command += ['--ro-bind', path, path]
        command += ['--tmpfs', '/etc']
        for name in ('alternatives', 'fonts', 'dbus-1', 'ssl/certs', 'ssl/openssl.cnf', 'xdg', 'ld.so.cache',
                     'machine-id', 'nsswitch.conf', 'passwd', 'group', 'localtime'):
            path = Path('/etc') / name
            if path.exists():
                command += ['--ro-bind', str(path), str(path)]
        command += ['--ro-bind', str(bootstrap / 'hosts'), '/etc/hosts',
                    '--ro-bind', str(bootstrap / 'resolv.conf'), '/etc/resolv.conf',
                    '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
                    '--tmpfs', '/mnt', '--dir', '/mnt/profile', '--dir', '/mnt/run', '--dir', '/mnt/tmp', '--chdir', '/mnt']
        exposed = [Path('/usr'), Path('/etc')]
        for path in sorted(set(mounts), key=lambda value: len(value.parts)):
            if any(path == parent or base.contained(path, parent) for parent in exposed):
                continue
            need(not path.is_relative_to('/mnt'))
            command += ['--ro-bind', str(path), str(path)]
            exposed.append(path)
        for key, value in env.items():
            command += ['--setenv', key, value]
        command += ['--', *argv_for(args), '--namespace']
        child = sp.Popen(command, cwd=bootstrap, env={'PATH': '/usr/bin:/bin'},
                         stdout=sp.PIPE, stderr=sp.DEVNULL, start_new_session=True)
        rows, code, rejected, timed_out = receive_safe(child)
    passed = code == 0 and not rejected and not timed_out and accepted(rows)
    summary = {'originalCommand': original, 'exitCode': 0 if passed else 1, 'childExitCode': code,
               'outputSchemaRejected': rejected, 'timedOut': timed_out, 'records': rows}
    with (output / 'result.json').open('x', encoding='utf-8') as stream:
        json.dump(summary, stream, ensure_ascii=True, separators=(',', ':'))
        stream.write('\n')
    print('SAFE_RESULT ' + str(output / 'result.json'), flush=True)
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', required=True, type=Path)
    parser.add_argument('--runtime', type=Path, help='Copied installed Host root containing the compiled production plugin')
    parser.add_argument('--source-tree', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--host', type=Path, help='Source test/balance-account-host.mjs')
    parser.add_argument('--node', type=Path, help='Defaults to the copied runtime manifest Node executable')
    parser.add_argument('--evidence', type=Path, help='New evidence directory below the owned M9_LANE')
    for name in ('qt-prefix', 'sdk', 'qml-root'):
        parser.add_argument('--' + name, type=Path)
    for name in ('namespace', 'worker', 'observe'):
        parser.add_argument('--' + name, action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    original = list(sys.orig_argv)
    os.umask(0o077)
    args.app = args.app.resolve(strict=True)
    if args.observe:
        return observe(args)
    need(args.runtime is not None and args.evidence is not None)
    args.runtime = args.runtime.resolve(strict=True)
    args.source_tree = args.source_tree.resolve(strict=True)
    args.host = (args.host or args.source_tree / 'gxde-aios-plugins/test/balance-account-host.mjs').resolve(strict=True)
    if args.node is None:
        manifest = json.loads((args.runtime / 'gxde-host-runtime.json').read_text())
        args.node = args.runtime / manifest['node']
    args.node = args.node.resolve(strict=True)
    need(base.contained(args.node, args.runtime))
    args.evidence = args.evidence.resolve()
    for name in ('qt_prefix', 'sdk', 'qml_root'):
        if getattr(args, name):
            setattr(args, name, getattr(args, name).resolve(strict=True))
    need((args.sdk is None) == (args.qml_root is None))
    if args.sdk:
        need(base.contained(args.qml_root, args.sdk) and args.qml_root.is_dir() and (args.sdk / 'lib').is_dir())
    if args.namespace:
        prepare(args)
    if args.worker:
        return worker(args)
    return run(args, original)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except BaseException as error:
        if isinstance(error, SystemExit):
            raise
        raise SystemExit(1) from None
