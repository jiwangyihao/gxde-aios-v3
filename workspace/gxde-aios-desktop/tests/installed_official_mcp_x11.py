#!/usr/bin/env python3
"""Installed official DSH -> Microsoft Playwright MCP, without a model or MCP substitute."""
import argparse
import base64
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

sys.dont_write_bytecode = True
from attachments.desktop import _CHECKED, _run
from attachments.verify import boot_display, require
from distribution_x11 import digest, private_directory, records, write_json
from installed_distribution_x11 import (BROWSER, NAMESPACES, NativeApi, browser_choice, browser_processes,
                                       capture, control, identity, install, launch_ui, mounted, observer,
                                       prepare, settings, start_owned, stop_owned)

PREFIX = 'mcp__playwright-mcp__'
BUTTON = 'Reveal owned result'


class OwnedPage:
    """Only a local HTML page; never a model, MCP server, browser or tool implementation."""
    def __init__(self, output):
        self.output = output
        self.path = '/owned/' + uuid4().hex
        self.clicked_path = self.path + '/clicked'
        self.ready = 'GXDE_MCP_READY_' + uuid4().hex
        self.clicked = 'GXDE_MCP_CLICKED_' + uuid4().hex
        self.requests = []
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                target = urlsplit(self.path)
                no_credentials = not self.headers.get('Authorization') and not self.headers.get('Cookie')
                if target.path == owner.path and not target.query and no_credentials:
                    status, stage, marker = 200, 'ready', owner.ready
                    content = '<h1>Owned page ready</h1><p>' + marker + '</p>' + (
                        '<form method="get" action="' + owner.clicked_path + '"><button name="action" value="reveal">'
                        + BUTTON + '</button></form>')
                elif target.path == owner.clicked_path and parse_qs(target.query) == {'action': ['reveal']} and no_credentials:
                    status, stage, marker = 200, 'clicked', owner.clicked
                    content = '<h1>Actual MCP click reached this page</h1><p>' + marker + '</p>'
                else:
                    status, stage, marker, content = 400, 'unexpected', None, '<h1>Unplanned page request</h1>'
                with owner.lock:
                    row = {'id': len(owner.requests) + 1, 'at': int(time.time() * 1000), 'method': 'GET',
                           'path': target.path, 'query': parse_qs(target.query), 'status': status, 'stage': stage,
                           'noCredentials': no_credentials, 'marker': marker}
                    owner.requests.append(row)
                    with (owner.output / 'page-requests.jsonl').open('a', encoding='utf-8') as log:
                        log.write(json.dumps(row) + '\n')
                body = ('<!doctype html><html><head><meta charset="utf-8"><title>Owned official MCP page</title>'
                        '<link rel="icon" href="data:,"></head><body>' + content + '</body></html>').encode()
                self.send_response(status)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Security-Policy', "default-src 'none'; img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.origin = 'http://127.0.0.1:' + str(self.server.server_port)
        self.url = self.origin + self.path
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return list(self.requests)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def probe(root, mount, request):
    ready = next(row for row in records(root / 'host-events.jsonl')
                 if row['kind'] == 'observer-ready' and row['pid'] == mount['pid'])
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        stream.settimeout(35)
        stream.connect(ready['socketPath'])
        pid, uid, _ = struct.unpack('3i', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
        require(pid == mount['pid'] and uid == os.getuid(), 'Probe socket is not owned by this installed host')
        stream.sendall(json.dumps(request).encode() + b'\n')
        chunks = bytearray()
        while b'\n' not in chunks:
            chunk = stream.recv(65536)
            require(chunk and len(chunks) + len(chunk) <= 20 * 1024 * 1024, 'Incomplete or oversized native probe response')
            chunks.extend(chunk)
    return json.loads(chunks)


def native_api(root, mount):
    login = observer(root, mount, 'login')
    api = NativeApi(login['launchUrl'])
    del login
    return api


def native_session(root, mount, project):
    api = native_api(root, mount)
    workspace = api.rpc('workspace/create', {'request': {'path': str(project)}})['workspace']['workspaceId']
    session = api.rpc('session/create', {'request': {'workspaceId': workspace, 'agentPreset': 'standard'}})['sessionId']
    return api, session


def actual_text(result):
    require(not result.get('isError', False) and isinstance(result.get('value'), dict), 'No successful canonical native tool value')
    return '\n'.join(block['text'] for block in result['value']['content'] if block.get('type') == 'text')


def invoke(root, mount, session, name, arguments, calls, expected_error=False):
    request = {'op': 'call', 'sessionId': session, 'name': PREFIX + name, 'arguments': arguments}
    started = int(time.time() * 1000)
    reply = probe(root, mount, request)
    value = reply.get('value')
    require(isinstance(value, dict), 'Native probe returned no execution record: ' + json.dumps(reply.get('error')))
    require(not value['observerErrors'] and value['wire']['captureErrorCount'] == 0, 'Native observation lost evidence')
    result = value.get('result')
    require(isinstance(result, dict), 'Native execution did not expose its actual tools/result')
    require(bool(result.get('isError', False)) == expected_error, 'Native tool success/failure differs from the requested case')
    require(expected_error or reply.get('ok'), 'Native successful call returned a probe error')
    calls.append({'request': request, 'startedAt': started, 'finishedAt': int(time.time() * 1000), 'reply': reply})
    return result


def prepare_session(root, mount, session, enabled):
    reply = probe(root, mount, {'op': 'prepare', 'sessionId': session})
    require(reply.get('ok'), 'Native session preparation failed: ' + json.dumps(reply.get('error')))
    value = reply['value']
    require(not value['observerErrors'] and value['wire']['captureErrorCount'] == 0, 'Native registration observation failed')
    require(value['sessionId'] == session, 'Probe changed the actual native Session')
    require(value['provider'] == ('playwright-mcp' if enabled else None), 'Wrong actual browser provider')
    require(not value['globalBrowserTools'], 'Browser tools leaked into global scope')
    tools = {tool['name'] for tool in value['tools']}
    required = {PREFIX + name for name in ('browser_navigate', 'browser_snapshot', 'browser_click', 'browser_take_screenshot')}
    require(required <= tools if enabled else not tools, 'Native registered browser tools do not match explicit enablement')
    return value


def installed_provenance(runtime, manifest):
    result = {}
    for name in ('@deepseek-ai/dsh-browser-use', '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp',
                 '@deepseek-ai/dsh-experimental-browser-use-runtime', '@deepseek-ai/dsh-mcp-client',
                 '@playwright/mcp', 'playwright', 'playwright-core'):
        package = (runtime / 'node_modules' / name / 'package.json').resolve(strict=True)
        require(package.is_relative_to(runtime), 'Package resolves outside the installed payload')
        value = json.loads(package.read_bytes())
        require(value['name'] == name, 'Installed package identity differs')
        if name in manifest['versions']:
            require(value['version'] == manifest['versions'][name], 'Installed package version differs from runtime manifest')
        entry = value.get('main') if name != '@playwright/mcp' else value['bin']['playwright-mcp']
        entry_path = (package.parent / entry).resolve(strict=True) if entry else None
        require(entry_path is None or entry_path.is_relative_to(runtime), 'Package entry escapes the installation')
        result[name] = {'name': name, 'version': value['version'], 'repository': value.get('repository'),
                        'license': value.get('license'), 'package': str(package), 'packageSha256': digest(package),
                        'entry': str(entry_path) if entry_path else None, 'entrySha256': digest(entry_path) if entry_path else None}
    return result


def wire_proof(root, generation, expected_calls, versions, live_pid, processes):
    path = root / ('mcp-wire-' + str(generation) + '.jsonl')
    rows = records(path)
    all_frames = [row for row in rows if row.get('kind') == 'frame']
    require(len([process for process in processes if process['pid'] == live_pid]) == 1,
            'Live installed MCP process was not captured')
    frames = [row for row in all_frames if row['pid'] == live_pid]
    messages = [row['message'] for row in frames]
    discovery_probes = []
    for process in processes:
        if process['pid'] == live_pid:
            continue
        observed = [row['message'] for row in all_frames if row['pid'] == process['pid']]
        requests = [message for message in observed if 'method' in message]
        require(requests and all(message['method'] == 'server/discover' for message in requests),
                'A retired MCP process performed more than native protocol discovery')
        require(process['exit'] == {'code': 0, 'signal': None}
                and process['close'] == {'code': 0, 'signal': None}, 'Discovery process did not finish cleanly')
        replies = []
        for request in requests:
            matching = [message for message in observed if message.get('id') == request['id']
                        and ('result' in message or 'error' in message)]
            require(len(matching) == 1, 'Native discovery has no matching original response')
            replies.append(matching[0])
        discovery_probes.append({'pid': process['pid'], 'requests': requests, 'responses': replies,
                                 'exit': process['exit'], 'close': process['close']})
    initial = [message for message in messages if message.get('method') == 'initialize']
    require(len(initial) == 1, 'Expected one real MCP initialize request')
    initialize = initial[0]
    require(initialize['params']['clientInfo']['name'] == 'dsh-mcp-client', 'MCP client is not the native DSH client')
    response = [message for message in messages if message.get('id') == initialize['id'] and 'result' in message
                and 'serverInfo' in message['result']]
    require(len(response) == 1, 'No actual matching MCP initialize result')
    info = response[0]['result']
    require(info['serverInfo']['version'] == versions['playwright-core']
            and 'playwright' in info['serverInfo']['name'].lower(),
            'Initialized server does not report the installed Playwright implementation')
    require(info.get('protocolVersion') and 'tools' in info['capabilities'], 'MCP did not negotiate tools capability')
    require(any(message.get('method') == 'notifications/initialized' for message in messages), 'MCP initialization did not finish')
    lists = [message for message in messages if message.get('method') == 'tools/list']
    require(lists, 'Native MCP client did not actually request tools/list')
    advertised = set()
    for request in lists:
        replies = [message for message in messages if message.get('id') == request['id'] and 'result' in message
                   and 'tools' in message['result']]
        require(len(replies) == 1, 'MCP tool discovery lacks a matching real response')
        advertised.update(tool['name'] for tool in replies[0]['result']['tools'])
    require({'browser_navigate', 'browser_snapshot', 'browser_click', 'browser_take_screenshot'} <= advertised,
            'Real MCP discovery did not advertise required operations')
    requests = [message for message in messages if message.get('method') == 'tools/call']
    require(len(requests) == len(expected_calls), 'Unexpected or missing real MCP tool invocation')
    results = []
    for request, native in zip(requests, expected_calls):
        expected = native['request']
        require(request['params']['name'] == expected['name'][len(PREFIX):]
                and request['params']['arguments'] == expected['arguments'], 'Native call differs from actual MCP wire request')
        replies = [message for message in messages if message.get('id') == request['id'] and 'result' in message]
        require(len(replies) == 1 and not replies[0]['result'].get('isError', False), 'Actual MCP invocation failed')
        canonical = native['reply']['value']['result']['value']
        require(replies[0]['result']['content'] == canonical['content'], 'Native result does not preserve the actual MCP content')
        results.append({'id': request['id'], 'name': request['params']['name'], 'resultIsError': False})
    return {'journal': path.name, 'livePid': live_pid, 'discoveryProbes': discovery_probes,
            'wrapperPackageVersion': versions['@playwright/mcp'], 'implementationVersion': versions['playwright-core'],
            'initializeRequest': initialize, 'initializeResult': response[0],
            'advertisedTools': sorted(advertised), 'calls': results, 'frameCount': len(frames),
            'allFrameCount': len(all_frames)}


def journey(args, root, stack, result):
    app, runtime, manifest, node, browser = install(args, root, result)
    probe_root = root / 'probe'; probe_root.mkdir(mode=0o700)
    project = root / 'project'; project.mkdir(mode=0o700)
    page = OwnedPage(args.artifacts); stack.callback(page.close)
    write_json(probe_root / 'probe-config.json', {'project': str(project), 'pageOrigin': page.origin})
    disabled = ['session-title-llm', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
                'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
                'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis']
    patches = [{'id': value, 'disabled': True} for value in disabled] + [
        {'id': 'web-runtime', 'config': {'openBrowser': False, 'printUrl': True, 'surfaceContext': False}},
        {'id': 'session-controller', 'config': {'nativeOpen': False}},
        {'insert': [{'id': 'gxde-installed-official-mcp-probe', 'name': str(root / 'probes/installed-official-mcp-probe.mjs')}]}]
    write_json(Path(os.environ['DSH_HOME']) / 'cordis.patch.yml', patches)
    result['installedPackages'] = installed_provenance(runtime, manifest)
    boot_display(stack, root, isolated_socket_dir=True)
    ui, reader = launch_ui(app, runtime, probe_root, project, root, args.artifacts, result)

    def close_ui():
        before = ui.main.poll(); ui.close(); reader.join(timeout=3)
        result['desktopCleanup'] = {'exitBeforeCleanup': before, 'exit': ui.main.returncode, 'fixtureCleanup': True}
        ui.main.stdout.close()

    stack.callback(close_ui)
    try:
        settings(ui)
        require(not control(ui, BROWSER, 'check box', True).states & _CHECKED, 'Browser was not default-off')
        result['stage'] = 'default-disabled'
        mount, host, state = start_owned(ui, probe_root, runtime, manifest, False)
        require(not browser_processes(runtime, browser), 'Disabled start created a browser or MCP process')
        api, session = native_session(probe_root, mount, project)
        prepared = prepare_session(probe_root, mount, session, False)
        calls = []
        failed = invoke(probe_root, mount, session, 'browser_navigate', {'url': page.url}, calls, expected_error=True)
        failure_text = '\n'.join(block.get('text', '') for block in failed.get('content', []) if block.get('type') == 'text')
        require('unknown tool' in failure_text.lower() and PREFIX + 'browser_navigate' in failure_text, 'Disabled call was not a native unknown-tool refusal')
        after = observer(probe_root, mount)
        require(not page.snapshot() and not browser_processes(runtime, browser), 'Disabled browser operation started a service or accessed the page')
        require(not after['wire']['spawns'] and after['wire']['captureErrorCount'] == 0, 'Disabled host spawned MCP or capture failed')
        require(after['counters']['modelCalls'] == after['counters']['approvalRequests'] == 0, 'Disabled case triggered inference or approval')
        result['disabled'] = {'beforeSession': state, 'sessionId': session, 'prepared': prepared, 'calls': calls,
                              'after': after, 'pageRequests': [], 'browserProcesses': []}
        result['screenshots'].append(capture(ui, args.artifacts, '01-disabled-installed-host'))
        result['disabled']['stop'] = stop_owned(ui, probe_root, host, [], state['port'])
        del api

        result['stage'] = 'explicit-enable-and-real-initialize'
        browser_choice(ui, True)
        mount, host, state = start_owned(ui, probe_root, runtime, manifest, True)
        api, session = native_session(probe_root, mount, project)
        prepared = prepare_session(probe_root, mount, session, True)
        calls = []
        result['enabled'] = {'beforePrepare': state, 'sessionId': session, 'prepared': prepared, 'calls': calls}
        result['stage'] = 'real-mcp-page-operation'
        invoke(probe_root, mount, session, 'browser_navigate', {'url': page.url}, calls)
        before = actual_text(invoke(probe_root, mount, session, 'browser_snapshot', {}, calls))
        require(page.ready in before and page.clicked not in before, 'First snapshot is not the actual initial page')
        refs = set(re.findall(r'button "' + re.escape(BUTTON) + r'"\s+\[ref=([^\]\s]+)\]', before))
        require(len(refs) == 1, 'The actual snapshot did not identify exactly one owned button')
        ref = next(iter(refs))
        invoke(probe_root, mount, session, 'browser_click', {'target': ref}, calls)
        after_text = actual_text(invoke(probe_root, mount, session, 'browser_snapshot', {}, calls))
        require(page.clicked in after_text and page.ready not in after_text, 'Real click did not change the visible page state')
        screen = invoke(probe_root, mount, session, 'browser_take_screenshot', {'type': 'png', 'fullPage': True}, calls)
        images = [block for block in screen['value']['content'] if block.get('type') == 'image' and block.get('mimeType') == 'image/png']
        require(len(images) == 1, 'Official screenshot tool did not return one actual PNG')
        image = base64.b64decode(images[0]['data'], validate=True)
        require(image.startswith(b'\x89PNG\r\n\x1a\n'), 'Official screenshot bytes are not PNG')
        image_path = args.artifacts / 'page-after-real-click.png'; image_path.write_bytes(image)
        from PIL import Image
        with Image.open(image_path) as visible:
            visible.load()
            dimensions = list(visible.size)
        pages = page.snapshot()
        require([row['stage'] for row in pages] == ['ready', 'clicked'] and all(row['noCredentials'] for row in pages),
                'Unplanned page traffic or credential leakage')
        actual = observer(probe_root, mount)
        require(actual['counters']['modelCalls'] == actual['counters']['approvalRequests'] == 0,
                'Manual native browser proof invoked a model or acquired a tool approval')
        require(not actual['observerErrors'] and actual['wire']['captureErrorCount'] == 0,
                'Actual MCP observation lost evidence')
        resources = browser_processes(runtime, browser)
        mcps = [process for process in resources if process['role'] == 'mcp']
        require(len(mcps) == 1 and mcps[0]['parentPid'] == host['pid']
                and any(row['role'] == 'chromium' and row['parentPid'] == mcps[0]['pid'] for row in resources),
                'Real installed MCP and its Chromium process identities were not observed')
        args_seen = mcps[0]['argv']
        require('--isolated' in args_seen and '--headless' in args_seen and '--cdp-endpoint' not in args_seen,
                'MCP did not launch a disposable isolated browser')
        require(args_seen[args_seen.index('--executable-path') + 1] == str(browser), 'MCP used another browser executable')
        profiles = sorted({Path(value) for process in resources
                           for value in re.findall(r'--user-data-dir=([^\s]+)', ' '.join(process['argv']))})
        require(profiles and all(path.is_relative_to('/tmp') for path in profiles), 'Browser used a non-private profile')
        wire = wire_proof(probe_root, mount['generation'], calls, manifest['versions'],
                          mcps[0]['pid'], actual['wire']['processes'])
        result['enabled'].update(after=actual, resources=resources, profiles=[str(path) for path in profiles], wire=wire,
                                 pageRequests=pages, beforeSnapshot=before, afterSnapshot=after_text,
                                 pageImage={'file': image_path.name, 'sha256': digest(image_path), 'size': dimensions},
                                 perToolApproval='not-requested', approvalGrantClaimed=False)
        result['screenshots'].append(capture(ui, args.artifacts, '02-explicitly-enabled-installed-host'))
        result['stage'] = 'owned-cleanup'
        result['enabled']['stop'] = stop_owned(ui, probe_root, host, resources, state['port'], profiles)
        result['status'] = 'passed'; result['stage'] = 'complete'
    except Exception:
        if ui.main.poll() is None:
            result['screenshots'].append(capture(ui, args.artifacts, 'failure-surface'))
        raise
    finally:
        result['pageRequests'] = page.snapshot()
        for pattern in ('host-events.jsonl', 'mcp-wire-*.jsonl', 'mcp-image-*', 'native-*.jsonl'):
            for path in probe_root.glob(pattern):
                if path.is_file():
                    shutil.copy2(path, args.artifacts / path.name)


def worker(args, root):
    private_directory(root)
    require(os.environ['HOME'] == os.environ['M9_TEST_HOME'], 'Private HOME is not active')
    for name in NAMESPACES:
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_INSTALLED_OUTER_' + name.upper()], 'Worker namespace is not isolated')
    require({row['ifname'] for row in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'External network interface exists')
    result = {'status': 'failed', 'stage': 'install', 'screenshots': [],
              'scope': 'Installed official DSH native ToolsService and Microsoft Playwright MCP; no LLM or MCP substitute',
              'isolation': {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}}
    try:
        with ExitStack() as stack:
            journey(args, root, stack, result)
    except Exception as error:
        result['status'] = 'failed'
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__, 'message': str(error)}
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
    write_json(args.artifacts / 'result.json', result)
    return 0 if result['status'] == 'passed' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('build', 'payload', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--source-root', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--bindir', type=Path, default=Path('bin'))
    parser.add_argument('--libexecdir', type=Path, default=Path('libexec'))
    parser.add_argument('--namespace', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(); os.umask(0o077)
    for name in ('build', 'payload', 'source_root'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    for value in (args.bindir, args.libexecdir):
        require(not value.is_absolute() and '..' not in value.parts, 'Install paths must be prefix-relative')
    if args.namespace:
        prepare(args, args.namespace, __file__)
    if args.worker:
        return worker(args, args.worker)
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    require(home.is_relative_to(lane / 'profile') and args.artifacts.is_relative_to(lane), 'Witness escapes the private lane')
    for folder in (lane / 'profile', lane / 'run', args.artifacts):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Official MCP evidence:', args.artifacts, flush=True)
    with tempfile.TemporaryDirectory(prefix='official-mcp-', dir=lane / 'run') as directory:
        root = Path(directory)
        tests = root / 'tests'; (tests / 'attachments').mkdir(parents=True, mode=0o700)
        probes = root / 'probes'; probes.mkdir(mode=0o700)
        source_tests = args.source_root / 'workspace/gxde-aios-desktop/tests'
        for relative in ('installed_official_mcp_x11.py', 'installed_distribution_x11.py', 'distribution_x11.py',
                         'attachments/desktop.py', 'attachments/verify.py'):
            shutil.copy2(source_tests / relative, tests / relative)
        for name in ('installed-official-mcp-probe.mjs', 'official-mcp-wire.mjs'):
            shutil.copy2(args.source_root / 'workspace/gxde-aios-plugins/test' / name, probes / name)
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'M9_TEST_HOME': str(home), 'M9_LANE': str(lane),
               'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'QT_SCALE_FACTOR': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0', 'CHOKIDAR_USEPOLLING': 'true'}
        env.update({'GXDE_INSTALLED_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        command = ['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc',
                   '--kill-child=KILL', sys.executable, '-B', str(tests / 'installed_official_mcp_x11.py')]
        for name in ('build', 'payload', 'source_root', 'artifacts', 'bindir', 'libexecdir'):
            command += ['--' + name.replace('_', '-'), str(getattr(args, name))]
        command += ['--namespace', str(root)]
        with (args.artifacts / 'launcher.log').open('wb') as log:
            child = sp.Popen(command, cwd=root, env=env, stdout=log, stderr=sp.STDOUT, start_new_session=True)
            try:
                child.wait(timeout=210)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL); child.wait(timeout=5)
        write_json(args.artifacts / 'launcher-exit.json', {'exit': child.returncode, 'command': command})
    require(child.returncode == 0 and (args.artifacts / 'result.json').exists(), 'Installed official MCP witness failed; originals retained')
    require(json.loads((args.artifacts / 'result.json').read_bytes())['status'] == 'passed', 'Official MCP result is not passed')
    print('PASS: installed native DSH, real Microsoft MCP initialization/calls, visible page action, default-off absence')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
