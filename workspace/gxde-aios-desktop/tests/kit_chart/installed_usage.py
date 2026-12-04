#!/usr/bin/env python3
"""Installed upstream Usage acceptance, using only a private native X11 desktop.

Run from the desktop checkout (no build or model call is performed):
  /usr/bin/python3 -B tests/kit_chart/installed_usage.py \
    --app /absolute/candidate/gxde-aios-desktop --runtime /absolute/stock/payload \
    --plugin /absolute/upstream/dsh-go-example-usage --artifacts /private/evidence

Optional: --qt-prefix /installed/Qt/prefix, --ledger /private/aggregate-days.json.
Always observes stock-default and installed-empty in separate fresh profiles.
--ledger adds a THIRD fresh profile; it never replaces the observed empty case.
The supplied ledger must use the upstream v2 schema, empty marks/model maps,
nonnegative finite aggregate totals, and at least one positive total in the last
seven UTC days. It is explicitly preconfigured storage, not evidence of model
calls. No seed, fake response, replacement renderer, browser, or HTTP test client
is used. Source/runtime paths are read-only. The tiny upstream package is copied
unchanged inside tmpfs; its own bundle is registered through the stock official
loadOverlayPatches/startHost/Loader path (not a pnpm/CLI installation).

Requires Linux bwrap/user namespaces, ip, Xvfb, openbox, xdotool, xprop, xwininfo,
xdpyinfo, dbus-run-session, dbus-daemon, and /usr/bin/python3 with dbus and Pillow.
A missing capability is a failure with retained partial observations, not a pass.
Runtime credentials, private profiles and Xauthority never leave namespace tmpfs.
"""
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
import argparse
import ipaddress
import json
import math
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require
from distribution_x11 import (digest, inside, launch_desktop, private_directory,
                              records, scrub, stop_desktop, stop_host, write_json)
from plugin_action.window import SocketWitness, owned_window, physical_click, window_area

PACKAGE = 'dsh-go-example-usage'
VIEW = '/dsh-go/v1/views/' + PACKAGE + '/usage'
CONTRIBUTIONS = '/dsh-go/v1/contributions'
ROOT = Path('/work')
NAMESPACES = ('net', 'mnt', 'pid')
PACKAGE_FILES = ('package.json', 'cordis.patch.yml', 'lib/index.js', 'lib/view.js',
                 'lib/ledger.js', 'lib/tally.js')
HELPERS = ('kit_chart/installed_usage.py', 'kit_chart/installed_usage_host.mjs',
           'plugin_action/window.py', 'distribution_x11.py',
           'attachments/desktop.py', 'attachments/verify.py')


def load(path):
    return json.loads(path.read_bytes())


def validate_ledger(path):
    require(path.is_file() and path.stat().st_size <= 256 * 1024, 'Ledger must be a regular file at most 256 KiB')
    value = load(path)
    require(isinstance(value, dict) and set(value) == {'v', 'days', 'marks'}
            and value['v'] == 2 and value['marks'] == {} and isinstance(value['days'], dict),
            'Supply upstream v2 aggregate ledger {v:2, days:{...}, marks:{}} without session identifiers')
    fields = {'input', 'cached', 'cacheWrite', 'output', 'reasoning', 'calls'}
    today = datetime.now(timezone.utc).date()
    positive_recent = False
    for key, entry in value['days'].items():
        day = date.fromisoformat(key)
        require(day.isoformat() == key and isinstance(entry, dict)
                and set(entry) == {'totals', 'models'} and entry['models'] == {}
                and isinstance(entry['totals'], dict) and set(entry['totals']) == fields,
                'Each ledger day needs canonical YYYY-MM-DD, six upstream totals and an empty models map')
        totals = entry['totals']
        require(all(type(number) in (int, float) and math.isfinite(number) and 0 <= number <= 2**53 - 1
                    for number in totals.values()), 'Aggregate ledger totals must be finite nonnegative safe numbers')
        # Upstream totalTokens includes uncached input, cache reads/writes and output.
        total = sum(totals[field] for field in ('input', 'cached', 'cacheWrite', 'output'))
        if today - timedelta(days=6) <= day <= today and total > 0:
            positive_recent = True
    require(positive_recent, 'Supplied ledger has no positive billed-token total in the last seven UTC days')
    return {'sha256': digest(path), 'bytes': path.stat().st_size, 'dayCount': len(value['days']),
            'source': 'Explicit preconfigured aggregate ledger, not observed model calls',
            'clock': 'UTC; unmodified upstream Date.now()', 'recentPositiveTotal': True}


def tree_fingerprints(root):
    rows = []
    for path in sorted(root.rglob('*')):
        require(not path.is_symlink(), 'Upstream package must be self-contained without symlinks')
        require(path.is_file() or path.is_dir(), 'Upstream package contains a non-file entry')
        if path.is_file():
            rows.append({'path': str(path.relative_to(root)), 'sha256': digest(path)})
    require(all(any(row['path'] == name for row in rows) for name in PACKAGE_FILES), 'Required upstream package file missing')
    return rows


def namespace_proof():
    require(Path.cwd() == ROOT, 'Only the isolated worker may operate X11')
    current = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
    require(all(current[name] != os.environ['USAGE_OUTER_' + name.upper()] for name in NAMESPACES),
            'Refusing the caller network, mount or PID namespace')
    links = json.loads(_run('ip', '-j', 'link', 'show'))
    require(len(links) == 1 and links[0]['ifname'] == 'lo' and 'UP' in links[0]['flags'],
            'Only the private enabled loopback network may exist')
    return {'namespaces': current, 'freshHomePerScenario': True, 'inheritedEnvironment': False,
            'personalDisplayAccess': False, 'externalNetwork': False, 'browser': False,
            'runtime': 'isolated read-only code-mount installation; original stock payload unchanged'}


def named_button(ui, name, bounds):
    def find():
        candidates = [node for node in ui.accessibility.nodes(ui.main.pid, role='push button')
                      if node.visible and node.enabled and node.name == name and inside(node.rect, bounds)]
        require(len(candidates) <= 1, 'Ambiguous official named control: ' + name)
        return candidates[0] if candidates else None
    return ui.wait('official named control: ' + name, find)


def open_extensions(ui):
    # Human-facing shipping controls, not objectName, a test endpoint, or QML evaluation.
    ui.open_desktop_route('桌面菜单', '扩展')
    ui.find('社区扩展')
    return ui.wait('native settings dialog', lambda: next(
        (node for node in ui.accessibility.nodes(ui.main.pid, role='dialog')
         if node.visible and node.name == '工作台设置'), None))


def enable_usage(ui, dialog, title, result):
    x, y, width, height = dialog.rect
    viewport = (x + 16, y + 72, x + width - 16, y + height - 64)

    def switch():
        candidates = [node for node in ui.accessibility.nodes(ui.main.pid, role='check box')
                      if node.visible and node.name == title and inside(node.rect, viewport)]
        require(len(candidates) <= 1, 'Ambiguous installed Usage extension switch')
        return candidates[0] if candidates else None

    control = None
    for _ in range(16):
        control = switch()
        if control:
            break
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2,
             'click', '--repeat', 3, '--delay', 80, 5)
        time.sleep(.12)
    require(control is not None and control.enabled,
            'Actual Usage package has no enabled native switch; inspect contribution state in host/events.jsonl')
    initially_enabled = bool(control.states & _CHECKED)
    if not initially_enabled:
        sx, sy, sw, sh = control.rect
        _run('xdotool', 'mousemove', sx + sw // 2, sy + sh // 2, 'click', 1)
        ui.wait('physical Usage enablement', lambda: (node := switch()) and node.states & _CHECKED)
    result['enablement'] = {'name': control.name, 'rect': list(control.rect), 'initiallyEnabled': initially_enabled,
                            'method': 'real settings checkbox; physical X11 click' if not initially_enabled else 'already enabled'}
    ui.key('Escape')
    ui.absent('社区扩展')


def image(ui, area, filename):
    from PIL import ImageGrab
    shot = ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY']).convert('RGB')
    target = ui.artifacts / filename
    shot.save(target)
    return shot, {'path': filename, 'sha256': digest(target), 'width': shot.width, 'height': shot.height}


def chart_capture(ui, area, response, result):
    chart = response['chart']
    # Attribution proves this is the actual production KitView panel before any
    # screenshot is taken. Never capture a connection dialog containing a URL.
    attribution = ui.find('Plugin content · ' + PACKAGE)
    require(inside(attribution.rect, area), 'Real KitView attribution is outside the owned native window')
    _, result['panelScreenshot'] = image(ui, area, 'native-panel.png')
    # Retain real, safe partial observation on unsupported/older renderers. It is
    # not promoted to a pass or replaced with fabricated accessible controls.
    observed = [{'name': node.name, 'text': node.text, 'rect': list(node.rect)} for node in ui.nodes()
                if node.name.startswith('tokens · ') or node.name == chart['caption']]
    write_json(ui.artifacts / 'observed-chart-labels.json', observed)
    matched = []
    for reading in chart['readings']:
        node = ui.find(reading['accessibleName'])
        require(inside(node.rect, area), 'An upstream datum is clipped outside the owned native window')
        require(not node.text or node.text in (reading['text'], reading['accessibleName']),
                'Visible datum text does not match the actual bridge category/value')
        matched.append((reading, node))

    def painted():
        from PIL import ImageGrab
        shot = ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY']).convert('RGB')
        crops = []
        for _reading, node in matched:
            x, y, width, height = node.rect
            crop = shot.crop((x - area[0], y - area[1], x + width - area[0], y + height - area[1]))
            low, high = crop.convert('L').getextrema()
            if high - low < 30:
                return None
            crops.append(crop)
        return shot, crops

    shot, crops = ui.wait('real datum labels painted by the native window', painted)
    target = ui.artifacts / 'native-panel.png'
    shot.save(target)
    result['panelScreenshot']['sha256'] = digest(target)
    visible = []
    for index, ((reading, node), crop) in enumerate(zip(matched, crops)):
        target = ui.artifacts / ('datum-' + str(index + 1) + '.png')
        crop.save(target)
        visible.append({**reading, 'observedName': node.name, 'observedText': node.text,
                        'rect': list(node.rect), 'states': node.states, 'interfaces': sorted(node.interfaces),
                        'crop': target.name, 'cropSha256': digest(target)})
    value = {'requestId': response['requestId'], 'wireSha256': response['wireSha256'],
             'source': 'Read-only AT-SPI from supplied native ELF PID plus physical X11 pixels',
             'windowBounds': list(area), 'attribution': attribution.name, 'readings': visible}
    write_json(ui.artifacts / 'visible-chart.json', value)
    return value


def actor_proof(result, receipts, artifacts):
    rows = records(receipts / 'events.jsonl')
    sockets = load(artifacts / 'native-sockets.json')
    require(sockets['finished'] and not sockets['errors'] and sockets['pid'] == result['desktop']['pid'],
            'Native kernel socket observation did not finish cleanly')

    def ip(value):
        parsed = ipaddress.ip_address(value)
        return getattr(parsed, 'ipv4_mapped', None) or parsed

    target_responses = [result['discovery']]
    if 'panelResponse' in result:
        target_responses.append(result['panelResponse'])
    matches = []
    for response in target_responses:
        require(response['statusCode'] == 200 and response['authentication'] == 'authenticated',
                'A target response was not admitted by the real Connection guard')
        request = next((row for row in rows if row['phase'] == 'request'
                        and row['requestId'] == response['requestId']), None)
        require(request and request['method'] == 'GET' and request['path'] == response['path'],
                'Missing original native GET request')
        socket = next((sample for sample in sockets['sockets']
                       if sample['localPort'] == request['peerPort']
                       and ip(sample['localAddress']) == ip(request['peerAddress'])
                       and sample['remotePort'] == result['hostStartup']['hostPort']), None)
        require(socket is not None, 'Target GET cannot be attributed to a kernel-owned socket of the supplied desktop')
        matches.append({'requestId': request['requestId'], 'path': request['path'], 'nativePid': sockets['pid'],
                        'socketInode': socket['inode'], 'peerPort': request['peerPort'],
                        'authentication': request['authentication'], 'statusCode': response['statusCode']})
    require(not any(row['path'] == '/dsh-go/v1/invoke' for row in rows), 'No panel actions are part of chart acceptance')
    return matches


def scenario_run(args, name):
    artifacts = args.artifacts / name
    artifacts.mkdir(mode=0o700)
    root = ROOT / name
    root.mkdir(mode=0o700)
    receipts = artifacts / 'host'
    result = {'schemaVersion': 1, 'scenario': name, 'status': 'failed', 'stage': 'private-profile',
              'scope': 'stock default distribution' if name == 'stock-default' else 'installed upstream ecosystem example',
              'syntheticChartVectors': False, 'manufacturedResponse': False, 'directPanelInvocation': False,
              'alternative': 'host/events.jsonl retains the original native response if rendering is unavailable; '
                             'partial transport evidence is NOT rendered chart acceptance'}
    ready = {}
    try:
        home = root / 'native-home'
        for key, path in {'HOME': home, 'USERPROFILE': home, 'M9_TEST_HOME': home,
                          'XDG_CONFIG_HOME': home / 'config', 'XDG_DATA_HOME': home / 'data',
                          'XDG_CACHE_HOME': home / 'cache', 'XDG_STATE_HOME': home / 'state',
                          'DSH_HOME': root / 'native-dsh', 'DSH_AGENTS_HOME': root / 'native-agents'}.items():
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.environ[key] = str(path)
        with ExitStack() as stack:
            log = stack.enter_context((artifacts / 'host.log').open('wb'))
            host_env = dict(os.environ)
            for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
                host_env.pop(key, None)
            ledger = str(args.ledger) if name == 'installed-ledger' else '-'
            result['stage'] = 'stock-host-and-official-registration'
            host = sp.Popen([str(args.runtime / 'node_modules/node/bin/node'),
                             str(Path(__file__).with_name('installed_usage_host.mjs')), str(args.runtime),
                             str(args.plugin), str(root / 'host'), str(receipts), name, ledger],
                            env=host_env, cwd=ROOT, stdin=sp.PIPE, stdout=sp.PIPE, stderr=log, bufsize=0)
            stack.callback(stop_host, host, result)
            require(line(host.stdout.fileno(), 45) == 'INSTALLED_USAGE_READY',
                    'Stock host did not become ready; host.log and host/lifecycle.jsonl identify the exact stage')
            private_ready = root / 'host' / 'ready.json'
            info = private_ready.lstat()
            require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and info.st_uid == os.getuid(),
                    'Authenticated launch capability must stay in a private regular 0600 file')
            ready.update(load(private_ready))
            require(set(ready) == {'launchUrl', 'sessionTitle'}, 'Unexpected private readiness fields')
            url = urlsplit(ready['launchUrl'])
            require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and not url.username,
                    'Only the private stock host may authenticate the desktop')
            startup = load(receipts / 'startup.json')
            result['hostStartup'] = startup
            require(startup['hostPid'] == host.pid and startup['hostPort'] == url.port
                    and startup['scenario'] == name and startup['profile'] == 'web'
                    and '@deepseek-ai/dsh-base' in startup['startedBundles'], 'Unexpected stock host identity')
            expected_files = {row['path']: row['sha256'] for row in load(args.artifacts / 'installation.json')['copiedFiles']}
            require(all(expected_files[row['path']] == row['sha256'] for row in startup['packageFiles']),
                    'Host did not load the unchanged installed upstream package')
            result['stage'] = 'native-window'
            work = root / 'ui'
            work.mkdir(mode=0o700)
            _private_environment(work)
            ui = _Desktop(args.app, args.app, work, {}, ready, artifacts)
            reader, log_errors = None, []
            stack.callback(lambda: stop_desktop(ui, reader, log_errors, result))
            reader, log_errors = launch_desktop(ui, ready, result)
            require((Path('/proc') / str(ui.main.pid) / 'exe').resolve() == args.app,
                    'Native actor is not the supplied candidate ELF')
            watcher = SocketWitness(ui.main.pid, url.port, artifacts)
            stack.callback(watcher.close)
            xid = owned_window(ui)
            area = window_area(xid)
            result['desktop'].update(xid=xid, windowBounds=list(area), hostPid=host.pid,
                                      namespaces={key: os.readlink('/proc/' + str(ui.main.pid) + '/ns/' + key)
                                                  for key in NAMESPACES})
            ui.find('DSH 已连接')
            ui.click('打开会话：' + ready['sessionTitle'])
            ui.find('当前会话：' + ready['sessionTitle'])
            result['stage'] = 'native-contribution-discovery'
            dialog = open_extensions(ui)
            wire = receipts / 'events.jsonl'
            discovery = ui.wait('native authenticated contribution discovery', lambda: next(
                (row for row in records(wire) if row['phase'] == 'response'
                 and row['path'] == CONTRIBUTIONS and row.get('statusCode') == 200 and 'plugins' in row), None))
            result['discovery'] = discovery
            require(discovery['authentication'] == 'authenticated', 'Contribution discovery was not authenticated')
            usage = next((plugin for plugin in discovery['plugins'] if plugin['pkg'] == PACKAGE), None)
            if name == 'stock-default':
                require(usage is None and not startup['registration']['selected'],
                        'Usage unexpectedly belongs to this stock distribution; do not call it ecosystem-only')
                result['defaultObservation'] = {'usageInstalled': False, 'ledgerProvided': False,
                                                 'usageChartObserved': False, 'emptySessionOnly': True}
                _, result['screenshot'] = image(ui, area, 'stock-native-extensions.png')
                ui.key('Escape')
            else:
                require(usage is not None and usage['version'] == '0.1.0'
                        and usage['native'] and usage['state'] == 'ok',
                        'Installed upstream contribution is not a compatible native package')
                panel = next((panel for panel in usage['contributes']['panels'] if panel['id'] == 'usage'), None)
                require(panel is not None and isinstance(panel['title'], str), 'Actual Usage panel declaration is unavailable')
                result['stage'] = 'official-extension-switch'
                enable_usage(ui, dialog, usage['title'], result)
                require(not any(row['path'] == VIEW for row in records(wire)),
                        'Usage panel was fetched before the official panel control')
                result['stage'] = 'official-native-panel-control'
                result['panelClick'] = physical_click(ui, named_button(ui, panel['title'], area), area, xid)
                response = ui.wait('real native Usage GET response', lambda: next(
                    (row for row in records(wire) if row['phase'] == 'response' and row['path'] == VIEW), None))
                result['panelResponse'] = response
                require(response['statusCode'] == 200 and response['authentication'] == 'authenticated'
                        and not response.get('captureError') and 'chart' in response,
                        'Original authenticated response has no upstream chart; retain transport evidence without claiming rendering')
                values = [reading['value'] for reading in response['chart']['readings']]
                if name == 'installed-empty':
                    require(not startup['ledgerInput']['existsBeforeStart'] and all(value == 0 for value in values),
                            'Fresh upstream usage ledger should report its real seven zero totals')
                    result['dataDisclosure'] = 'Observed empty installed profile: seven zeros authored by upstream Ledger/usageData, not missing-data coercion'
                else:
                    require(startup['ledgerInput']['existsBeforeStart'] and any(value > 0 for value in values),
                            'Supplied aggregate ledger did not produce a positive total in the real upstream chart')
                    result['dataDisclosure'] = 'Separate explicit aggregate ledger; no claim these totals were generated by model calls during acceptance'
                result['stage'] = 'rendered-upstream-category-values'
                result['visible'] = chart_capture(ui, area, response, result)
            require(host.poll() is None and ui.main.poll() is None, 'Host or native actor exited before observation completed')
            result['stage'] = 'clean-private-shutdown'
        lifecycle = records(receipts / 'lifecycle.jsonl')
        result['hostLifecycle'] = lifecycle
        require(result['cleanup']['host']['returncode'] == 0
                and result['cleanup']['host']['method'] == 'supervisor-stdin-quit / stock shutdown',
                'Stock host failed to shut down through its real lifecycle')
        exited = next((row for row in lifecycle if row['phase'] == 'process-exited'), None)
        require(exited and exited['exitCode'] == 0 and exited['shutdownReturned'], 'Missing stock shutdown/exit receipt')
        require(all(exited['counters'][key] == 0 for key in ('modelRequests', 'userMessages', 'invokes')),
                'Chart observation unexpectedly invoked a model, submitted a message, or invoked a panel action')
        require(result['cleanup']['desktop']['logReaderFinished'] and not result['cleanup']['desktop']['logCaptureErrors'],
                'Native sanitized log capture failed')
        result['stage'] = 'passive-native-actor-correlation'
        result['actorProof'] = actor_proof(result, receipts, artifacts)
        result.update(status='passed', stage='complete')
    except Exception as error:
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__,
                             'check': scrub(str(error), ready or {'launchUrl': 'http://127.0.0.1/'})
                             if isinstance(error, AssertionError) else type(error).__name__}
    write_json(artifacts / 'result.json', result)
    return result


def worker(args):
    result = {'schemaVersion': 1, 'status': 'failed', 'stage': 'private-display',
              'scopeRestrictions': {'syntheticChartVectorsPermitted': False, 'modelCallsPermitted': False,
                                    'externalApiCallsPermitted': False, 'naturalProductExitClaimed': False},
              'ledgerScenario': 'explicit extra profile' if args.ledger else 'not requested; no positive-history claim'}
    try:
        result['isolation'] = namespace_proof()
        with ExitStack() as stack:
            boot_display(stack, ROOT, isolated_socket_dir=True)
            result['isolation']['display'] = {'display': os.environ['DISPLAY'],
                                               'xvfbPid': int(os.environ['GXDE_ATTACHMENT_XVFB_PID'])}
            results = [scenario_run(args, name) for name in (
                'stock-default', 'installed-empty', *(['installed-ledger'] if args.ledger else []))]
            result['scenarios'] = [{'scenario': value['scenario'], 'status': value['status'],
                                    'result': value['scenario'] + '/result.json'} for value in results]
            require(all(value['status'] == 'passed' for value in results), 'At least one scenario failed; partial evidence is not acceptance')
        result.update(status='passed', stage='complete')
    except Exception as error:
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__,
                             'check': str(error) if isinstance(error, AssertionError) else type(error).__name__}
    finally:
        write_json(args.artifacts / 'result.json', result)
    return 0 if result['status'] == 'passed' else 1


def prepare(args):
    private_directory(ROOT)
    require(not any(key in os.environ for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS')),
            'Refusing to borrow a display or session bus')
    namespace_proof()
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
        Path(os.environ[key]).mkdir(mode=0o700, parents=True, exist_ok=True)
    Path('/tmp/.X11-unix').mkdir(mode=0o1777)
    Path('/tmp/.X11-unix').chmod(0o1777)
    source_files = tree_fingerprints(args.plugin)
    require(source_files == load(args.artifacts / 'inputs.json')['upstream']['files'],
            'Upstream package changed between launch and isolated installation')
    installed = ROOT / 'installed-usage'
    shutil.copytree(args.plugin, installed)
    copied_files = tree_fingerprints(installed)
    require(source_files == copied_files, 'Installed package differs from the upstream read-only source')
    write_json(args.artifacts / 'installation.json', {
        'schemaVersion': 1, 'method': 'Unchanged local package copy plus package-owned official Loader bundle',
        'sourceMount': str(args.plugin), 'installedPath': str(installed), 'copiedFiles': copied_files,
        'stockRuntime': 'Read-only isolated installation of the supplied stock code; no stock file changes',
        'packageManagerCliUsed': False, 'registryOrNetworkUsed': False})
    if args.ledger:
        validate_ledger(args.ledger)
    command = ['/usr/bin/dbus-run-session', '--', '/usr/bin/python3', '-B', __file__,
               '--app', str(args.app), '--runtime', str(args.runtime), '--plugin', str(installed),
               '--artifacts', str(args.artifacts), '--worker']
    if args.ledger:
        command += ['--ledger', str(args.ledger)]
    os.execv(command[0], command)


def launch(args):
    require(args.artifacts.resolve() == args.artifacts, 'Evidence path must be canonical')
    require(not args.artifacts.is_relative_to(args.runtime) and not args.artifacts.is_relative_to(args.plugin),
            'Evidence must not modify the stock runtime or upstream package')
    args.artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_directory(args.artifacts)
    args.artifacts = Path(tempfile.mkdtemp(prefix='installed-usage-', dir=args.artifacts))
    result_file = args.artifacts / 'result.json'
    write_json(result_file, {'schemaVersion': 1, 'status': 'failed', 'stage': 'private-launcher'})
    try:
        require(os.access(args.app, os.X_OK), '--app must be the actual candidate executable')
        with args.app.open('rb') as stream:
            require(stream.read(4) == b'\x7fELF', '--app must be an ELF, not a launcher wrapper')
        require(os.access(args.runtime / 'node_modules/node/bin/node', os.X_OK), 'Stock runtime has no managed Node executable')
        for name in ('bwrap', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox', 'xdotool', 'xprop', 'xwininfo', 'xdpyinfo'):
            require(shutil.which(name), 'Missing private native prerequisite: ' + name)
        manifest = load(args.plugin / 'package.json')
        require(manifest['name'] == PACKAGE and manifest['version'] == '0.1.0', '--plugin must be the real upstream dsh-go-example-usage@0.1.0')
        source_files = tree_fingerprints(args.plugin)
        tests = Path(__file__).resolve().parents[1]
        provenance = {'schemaVersion': 1, 'app': {'path': str(args.app), 'sha256': digest(args.app)},
                      'stockRuntime': {'path': str(args.runtime), 'manifest': load(args.runtime / 'gxde-host-runtime.json'),
                                       'manifestSha256': digest(args.runtime / 'gxde-host-runtime.json')},
                      'upstream': {'path': str(args.plugin), 'name': manifest['name'], 'version': manifest['version'],
                                   'files': source_files},
                      'harness': [{'path': name, 'sha256': digest(tests / name)} for name in HELPERS],
                      'ledger': validate_ledger(args.ledger) if args.ledger else None}
        write_json(args.artifacts / 'inputs.json', provenance)
        command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--clearenv']
        for name in ('usr', 'bin', 'sbin', 'lib', 'lib64'):
            path = Path('/') / name
            if path.is_symlink():
                command += ['--symlink', os.readlink(path), str(path)]
            elif path.is_dir():
                command += ['--ro-bind', str(path), str(path)]
        command += ['--dir', '/etc']
        for name in ('ld.so.cache', 'fonts', 'X11', 'dbus-1', 'passwd', 'group', 'localtime'):
            path = Path('/etc') / name
            if path.exists():
                command += ['--ro-bind', str(path.resolve()), str(path)]
        # Never expose real /home, /root, /run, source ancestors, .env or a bus/display.
        command += ['--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp',
                    '--tmpfs', '/run', '--tmpfs', str(ROOT), '--chmod', '0700', str(ROOT),
                    '--dir', '/app', '--ro-bind', str(args.app), '/app/gxde-aios-desktop',
                    '--dir', '/runtime', '--dir', '/tests', '--dir', '/tests/kit_chart',
                    '--dir', '/tests/plugin_action', '--dir', '/tests/attachments',
                    '--ro-bind', str(args.plugin), '/upstream']
        for name in ('node_modules', 'packages', 'scripts', 'package.json', 'gxde-host-runtime.json'):
            path = args.runtime / name
            require(path.exists(), 'Stock installed runtime is missing ' + name)
            command += ['--ro-bind', str(path), '/runtime/' + name]
        for name in HELPERS:
            command += ['--ro-bind', str(tests / name), '/tests/' + name]
        if args.ledger:
            command += ['--dir', '/input', '--ro-bind', str(args.ledger), '/input/ledger.json']
        command += ['--bind', str(args.artifacts), '/artifacts', '--chdir', str(ROOT)]
        env = {'PATH': '/runtime/node_modules/node/bin:/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8',
               'TZ': 'UTC', 'HOME': '/work/home', 'USERPROFILE': '/work/home', 'M9_TEST_HOME': '/work/home',
               'DSH_HOME': '/work/dsh', 'DSH_AGENTS_HOME': '/work/agents', 'XDG_CONFIG_HOME': '/work/home/config',
               'XDG_DATA_HOME': '/work/home/data', 'XDG_CACHE_HOME': '/work/home/cache', 'XDG_STATE_HOME': '/work/home/state',
               'XDG_RUNTIME_DIR': '/work/run', 'TMPDIR': '/tmp', 'PYTHONDONTWRITEBYTECODE': '1', 'CI': 'true',
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'QT_SCALE_FACTOR': '1', 'QT_ACCESSIBILITY': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
               'CHOKIDAR_USEPOLLING': 'true', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus',
               'NO_PROXY': 'localhost,127.0.0.1'}
        env.update({'USAGE_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        if args.qt_prefix:
            for key, leaf in (('LD_LIBRARY_PATH', 'lib'), ('QT_PLUGIN_PATH', 'plugins'), ('QML2_IMPORT_PATH', 'qml')):
                path = args.qt_prefix / leaf
                require(path.is_dir(), 'Qt prefix is missing ' + leaf)
                command += ['--ro-bind', str(path), '/qt/' + leaf]
                env[key] = '/qt/' + leaf
        for key, value in env.items():
            command += ['--setenv', key, value]
        command += ['--', '/usr/bin/python3', '-B', '/tests/kit_chart/installed_usage.py',
                    '--app', '/app/gxde-aios-desktop', '--runtime', '/runtime', '--plugin', '/upstream',
                    '--artifacts', '/artifacts', '--prepare']
        if args.ledger:
            command += ['--ledger', '/input/ledger.json']
        timed_out = False
        print('Installed Usage evidence:', args.artifacts, flush=True)
        with (args.artifacts / 'launcher.log').open('wb') as log:
            child = sp.Popen(command, cwd=args.artifacts, env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'},
                             stdout=log, stderr=sp.STDOUT, start_new_session=True)
            try:
                child.wait(timeout=args.timeout)
            except sp.TimeoutExpired:
                timed_out = True
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except sp.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
        write_json(args.artifacts / 'launcher-exit.json', {'schemaVersion': 1, 'returncode': child.returncode,
                   'timedOut': timed_out, 'deadlineSeconds': args.timeout,
                   'cleanupScope': 'namespace supervisor, not a natural product-exit claim'})
        result = load(result_file)
        require(not timed_out and child.returncode == 0 and result['status'] == 'passed',
                'Private installed Usage acceptance failed; inspect result.json and per-scenario receipts')
    except Exception as error:
        result = load(result_file)
        result.update(status='failed', launcherFailure={'type': type(error).__name__,
                      'check': str(error) if isinstance(error, AssertionError) else type(error).__name__})
        write_json(result_file, result)
        print(json.dumps(result['launcherFailure']), file=sys.stderr)
        return 1
    print('PASS: stock-default absence distinguished from installed upstream chart; native authenticated GET, labels and pixels recorded')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('app', 'runtime', 'plugin', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--ledger', type=Path, help='Optional upstream v2 aggregate-only ledger; separate preconfigured third profile')
    parser.add_argument('--qt-prefix', type=Path, help='Installed Qt prefix if candidate requires non-system Qt')
    parser.add_argument('--timeout', type=int, default=240, help='Total isolated-run deadline, 30..300 seconds (default: 240)')
    parser.add_argument('--prepare', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for name in ('app', 'runtime', 'plugin'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts = args.artifacts.absolute()
    if args.qt_prefix:
        args.qt_prefix = args.qt_prefix.resolve(strict=True)
    if args.ledger:
        args.ledger = args.ledger.resolve(strict=True)
    require(30 <= args.timeout <= 300, '--timeout must be between 30 and 300 seconds')
    if args.prepare:
        prepare(args)
    if args.worker:
        return worker(args)
    return launch(args)


if __name__ == '__main__':
    sys.exit(main())
