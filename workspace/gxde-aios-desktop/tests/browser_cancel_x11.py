#!/usr/bin/env python3
"""Installed Qt chat: cancel an unfinished official browser read, then recover in the same Session."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
from uuid import uuid4

sys.dont_write_bytecode = True
from attachments.desktop import _CHECKED, _run
from attachments.verify import boot_display, line, require
from distribution_x11 import records, write_json, private_directory
from installed_distribution_x11 import (BROWSER, NAMESPACES, NativeApi, browser_choice, browser_processes,
                                       capture, control, click, identity, install, launch_ui, leave_settings,
                                       mounted, observer, prepare, settings, start_owned, stop_owned)

TITLE = 'Installed browser cancellation'
NAVIGATE = 'mcp__playwright-mcp__browser_navigate'
SNAPSHOT = 'mcp__playwright-mcp__browser_snapshot'


def text_of(message):
    return '\n'.join(block.get('text', '') for block in message.get('content', []) if block.get('type') == 'text')


def send_prompt(ui, text):
    editor = ui.find('消息草稿')
    x, y, width, height = editor.rect
    _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
    ui.key('ctrl+a')
    value = sp.run(['xdotool', 'type', '--clearmodifiers', '--file', '-'], input=text.encode(), timeout=5)
    require(value.returncode == 0, 'Physical task input failed')
    ui.wait('local draft retains the explicit input', lambda: ui.find('消息草稿').text == text)

    def action():
        found = [node for node in ui.accessibility.nodes(ui.main.pid, role='push button')
                 if node.visible and node.enabled and node.name in ('发送', '加入队列')]
        require(len(found) <= 1, 'Ambiguous real task-send action')
        return found[0] if found else None

    button = ui.wait('send after native cancellation acknowledgement', action)
    x, y, width, height = button.rect
    _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
    return {'action': button.name, 'at': int(time.time() * 1000)}


def event_rows(api, session):
    value = api.rpc('session/events', {'request': {'address': {'kind': 'session', 'sessionId': session}, 'maxMessages': 256}})
    require(not value['hasMore'], 'Cancellation proof needs the entire small native event range')
    return [row['event'] for row in value['records'] if row['type'] == 'event']


def summarize_event(event, markers):
    data = event.get('data', {})
    message = data.get('message', {})
    text = text_of(message)
    result = {'seq': event['seq'], 'type': event['type'], 'turn': data.get('turn'), 'step': data.get('step'),
              'callId': data.get('callId') or message.get('toolCallId'), 'name': data.get('name'),
              'sourceEventSeqs': event.get('sourceEventSeqs'), 'interrupted': data.get('interrupted', False),
              'isError': message.get('isError', False), 'textSha256': hashlib.sha256(text.encode()).hexdigest(),
              'markerMatches': [key for key, value in markers.items() if value in text]}
    if event['type'] == 'turn/end':
        result['reason'] = data.get('reason')
    if event['type'] == 'tool/result':
        result['error'] = data.get('error')
    if event['type'] == 'user/message':
        result['requestId'] = data.get('source', {}).get('rpcId')
    return result


def assert_history(events, initial_cursor, markers):
    relevant = [event for event in events if event['seq'] > initial_cursor]
    starts = [event for event in relevant if event['type'] == 'turn/start']
    require(len(starts) == 2, 'Expected exactly the cancelled task and its explicit next turn')
    first, following = [event['data']['turn'] for event in starts]
    require(first != following, 'Next input reused the cancelled native turn')
    ends = [event for event in relevant if event['type'] == 'turn/end']
    first_end = next(event for event in ends if event['data']['turn'] == first)
    next_end = next(event for event in ends if event['data']['turn'] == following)
    require(first_end['data']['reason']['kind'] == 'aborted'
            and first_end['data']['reason'].get('reason', {}).get('kind') == 'user', 'First task did not end by native user cancellation')
    require(next_end['data']['reason']['kind'] == 'completed', 'Explicit next task did not complete')
    require(first_end['seq'] < starts[1]['seq'], 'Next turn began before the cancelled turn closed')
    calls = [event for event in relevant if event['type'] == 'tool/call']
    first_calls = [event for event in calls if event['data']['turn'] == first]
    next_calls = [event for event in calls if event['data']['turn'] == following]
    require(len(first_calls) == 1 and first_calls[0]['data']['name'] == NAVIGATE, 'First task was not the held official navigation')
    require([event['data']['name'] for event in next_calls] == [NAVIGATE, SNAPSHOT], 'Next task did not use its own official navigation/snapshot')
    require(len({event['data']['callId'] for event in calls}) == 3, 'Tool identity crossed the turn boundary')
    results = [event for event in relevant if event['type'] == 'tool/result']
    require(len(results) == 3, 'Expected a settled old result and two current results')
    for call in calls:
        matches = [event for event in results if event['data']['message']['toolCallId'] == call['data']['callId']]
        require(len(matches) == 1, 'Native tool result identity was duplicated or lost')
        result = matches[0]
        require(result['data']['turn'] == call['data']['turn'] and result.get('sourceEventSeqs') == [call['seq']],
                'Native result does not refer to its own turn/call')
        error = result['data']['message'].get('isError', False) or bool(result['data'].get('error'))
        require(error if call['data']['turn'] == first else not error, 'Cancelled old result was successful or new result failed')
        if call['data']['turn'] == following:
            require(markers['oldPage'] not in text_of(result['data']['message']), 'Old page data contaminated a next-turn tool result')
    snapshot = next(event for event in results if event['data']['message']['toolCallId'] == next_calls[1]['data']['callId'])
    require(markers['nextPage'] in text_of(snapshot['data']['message']), 'Next snapshot did not return its actual page marker')
    assistants = [event for event in relevant if event['type'] == 'assistant/message']
    require(all(markers['oldSuccess'] not in text_of(event['data']['message']) for event in assistants), 'Old unfinished task wrote a late successful answer')
    next_answers = [event for event in assistants if event['data']['turn'] == following
                    and markers['nextSuccess'] in text_of(event['data']['message'])]
    require(len(next_answers) == 1 and markers['nextPage'] in text_of(next_answers[0]['data']['message']), 'Next answer is not derived from its own snapshot')
    require(not any(event['type'] == 'approval/asked' for event in relevant), 'Unexpected per-tool approval in the fixed official configuration')
    return {'firstTurn': first, 'nextTurn': following, 'firstEndSeq': first_end['seq'], 'nextStartSeq': starts[1]['seq'],
            'nextEndSeq': next_end['seq'], 'oldSuccessfulAnswers': 0, 'nextOwnAnswer': True,
            'events': [summarize_event(event, markers) for event in relevant]}


def journey(args, root, stack, result):
    app, runtime, manifest, node, browser = install(args, root, result)
    fixture_root = root / 'observer'; fixture_root.mkdir(mode=0o700)
    project = root / 'project'; project.mkdir(mode=0o700)
    receiver_log = stack.enter_context((args.artifacts / 'receiver.log').open('wb'))
    receiver = sp.Popen([str(node), str(root / 'fixtures/browser-cancel-receiver.mjs'), str(fixture_root), str(args.artifacts)],
                        cwd=project, env=os.environ, stdin=sp.PIPE, stdout=sp.PIPE, stderr=receiver_log)

    def stop_receiver():
        if receiver.poll() is None:
            try:
                receiver.stdin.write(b'quit\n'); receiver.stdin.flush(); receiver.wait(timeout=5)
            except (BrokenPipeError, sp.TimeoutExpired):
                receiver.kill(); receiver.wait(timeout=3)
        result['receiverCleanup'] = {'exit': receiver.returncode, 'fixtureCleanup': True}
        receiver.stdin.close(); receiver.stdout.close()

    stack.callback(stop_receiver)
    require(line(receiver.stdout.fileno(), 10) == 'BROWSER_CANCEL_RECEIVER_READY', 'Controlled cancellation receiver did not start')
    setup = json.loads((fixture_root / 'receiver.json').read_bytes())
    disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
                'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
                'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis']
    patches = [{'id': value, 'disabled': True} for value in disabled] + setup['patches'] + [
        {'id': 'web-runtime', 'config': {'openBrowser': False, 'printUrl': True, 'surfaceContext': False}},
        {'id': 'session-controller', 'config': {'nativeOpen': False}},
        {'insert': [{'id': 'gxde-installed-lifecycle-observer', 'name': str(root / 'fixtures/installed-host-observer.mjs')},
                    {'id': 'gxde-browser-cancel-observer', 'name': str(root / 'fixtures/browser-cancel-observer.mjs')}]}]
    patch = Path(os.environ['DSH_HOME']) / 'cordis.patch.yml'
    patch.write_text(json.dumps(patches), encoding='utf-8'); patch.chmod(0o600)
    boot_display(stack, root, isolated_socket_dir=True)
    ui, reader = launch_ui(app, runtime, fixture_root, project, root, args.artifacts, result)

    def close_ui():
        before = ui.main.poll(); ui.close(); reader.join(timeout=3)
        result['desktopCleanup'] = {'exitBeforeCleanup': before, 'exit': ui.main.returncode, 'fixtureCleanup': True}
        ui.main.stdout.close()

    stack.callback(close_ui)
    try:
        result['stage'] = 'enable-installed-browser'
        settings(ui)
        result['browserInitiallyEnabled'] = bool(control(ui, BROWSER, 'check box', True).states & _CHECKED)
        require(not result['browserInitiallyEnabled'], 'Browser selection was not default-off')
        browser_choice(ui, True)
        mount, host, state = start_owned(ui, fixture_root, runtime, manifest, True)
        host_identity = (host['pid'], host['startTicks'])
        desktop_identity = (ui.main.pid, identity(ui.main.pid)['startTicks'], ui.installed_xid)
        login = observer(fixture_root, mount, 'login'); api = NativeApi(login['launchUrl']); del login
        workspace = api.rpc('workspace/create', {'request': {'path': str(project)}})['workspace']['workspaceId']
        session = api.rpc('session/create', {'request': {'workspaceId': workspace, 'agentPreset': 'standard'}})['sessionId']
        api.rpc('session/rename', {'request': {'sessionId': session, 'title': TITLE}})
        api.rpc('session/selectModel', {'request': {'sessionId': session, 'provider': setup['provider'], 'model': setup['model']}})
        initial_cursor = api.rpc('session/state', {'request': {'sessionId': session}})['cursor']
        result['identity'] = {'host': host, 'desktop': result['desktop'], 'sessionId': session, 'initialCursor': initial_cursor}
        leave_settings(ui)
        ui.click('打开会话：' + TITLE); ui.find('当前会话：' + TITLE)
        result['stage'] = 'first-browser-read-held'
        result['firstSend'] = send_prompt(ui, setup['prompts']['first'])
        receiver_events = args.artifacts / 'receiver-events.jsonl'
        held = ui.wait('real old page response held before cancellation',
                       lambda: next((row for row in records(receiver_events) if row['kind'] == 'old-page-held'), None), 25)
        control(ui, '停止', enabled=True)
        first_state = api.rpc('session/state', {'request': {'sessionId': session}})
        require(first_state['running'], 'Old browser task already ended before user cancellation')
        result['oldHeld'] = held
        result['screenshots'].append(capture(ui, args.artifacts, '01-old-read-pending'))
        before_counters = observer(fixture_root, mount)['counters']
        status, _, _ = api.request('session/cancel', {'request': {'sessionId': session}}, False)
        unchanged = api.rpc('session/state', {'request': {'sessionId': session}})
        require(status == 401 and unchanged['cursor'] == first_state['cursor'] and unchanged['running']
                and observer(fixture_root, mount)['counters'] == before_counters, 'Unauthenticated cancellation changed the active task')
        result['nativeRefusal'] = {'httpStatus': status, 'sessionUnchanged': True, 'taskStillRunning': True}
        result['stage'] = 'physical-task-cancel'
        clicked_at = int(time.time() * 1000)
        click(ui, '停止')
        result['cancelAction'] = {'control': '停止', 'object': 'stopGeneration', 'at': clicked_at, 'hostStopUsed': False}
        result['stage'] = 'explicit-next-input'
        result['nextSend'] = send_prompt(ui, setup['prompts']['next'])
        native_events = fixture_root / 'cancel-events.jsonl'
        admission = ui.wait('native next input admission before old response release', lambda: next((row for row in records(native_events)
                            if row.get('kind') == 'event' and row.get('sessionId') == session
                            and row.get('type') in ('user/message', 'agent/inbox/spliced')
                            and 'next' in row.get('promptTags', [])), None), 20)
        result['nextAdmission'] = admission
        result['stage'] = 'release-old-after-next-admission'
        receiver.stdin.write(b'release-old\n'); receiver.stdin.flush()
        result['releaseOldRequestedAt'] = int(time.time() * 1000)
        result['stage'] = 'next-turn-recovery'
        ui.wait('only next-task successful answer appears', lambda: any(setup['markers']['nextSuccess'] in (entry.text or entry.name)
                and setup['markers']['nextPage'] in (entry.text or entry.name) for entry in ui.nodes()), 30)
        require(api.rpc('session/wait', {'request': {'sessionId': session, 'timeoutMs': 5000}})['reason'] == 'idle', 'Next turn did not settle')
        require(not any(setup['markers']['oldSuccess'] in (entry.text or entry.name) for entry in ui.nodes()), 'Late old success is visible')
        events = event_rows(api, session)
        result['nativeHistory'] = assert_history(events, initial_cursor, setup['markers'])
        current_host = identity(host['pid'])
        require((current_host['pid'], current_host['startTicks']) == host_identity and len(mounted(fixture_root)) == 1,
                'Recovery restarted/replaced the host')
        require((ui.main.pid, identity(ui.main.pid)['startTicks'], ui.installed_xid) == desktop_identity,
                'Recovery replaced the installed Qt window')
        require(_run('xdotool', 'getwindowpid', ui.installed_xid) == str(ui.main.pid), 'Original Qt window no longer belongs to this process')
        require(observer(fixture_root, mount)['counters']['approvalRequests'] == 0, 'Unexpected per-call approval')
        result['screenshots'].append(capture(ui, args.artifacts, '02-next-result-isolated'))
        receiver_path = args.artifacts / 'receiver-result.json'

        def settled_producer():
            current = json.loads(receiver_path.read_bytes())
            return current if current['releases'] and all(row.get('closedAt') or row.get('finishedAt')
                for row in current['heldRequests']) else None

        result['receiver'] = ui.wait('released old producer transport settled', settled_producer, 5)
        producer = result['receiver']
        require(not producer['failures'] and not producer['stopped'], 'Receiver failed or stopped before task proof')
        require(producer['uncorrelatedModelRequests'] == producer['unexpectedOldContinuations']
                == producer['oldSuccessResponseAttempts'] == 0, 'Old task continued after cancellation')
        require((producer['firstModelRequests'], producer['nextModelRequests']) == (1, 3)
                and producer['pageRequests']['first'] == producer['pageRequests']['next'] == 1,
                'Unexpected old/new native request sequence')
        require(len(producer['heldRequests']) == len(producer['releases']) == 1, 'Old producer was not held and released once')
        old = producer['heldRequests'][0]
        require(old['heldBeforeRelease'] and old['openedAt'] <= clicked_at
                and old['releaseAttemptedAt'] >= admission['at'] >= clicked_at, 'Old producer release crossed the native admission barrier')
        require(len(producer['nextAnswers']) == 1 and producer['nextAnswers'][0].get('finishedAt')
                and producer['nextAnswers'][0]['derivedFrom']['callId'] == setup['plans']['next']['calls'][1]['id'],
                'Next answer did not come from its own completed snapshot')
        result['receiverJournal'] = records(receiver_events)
        result['nativeEvents'] = records(native_events)
        acknowledgements = [row for row in result['nativeEvents'] if row.get('kind') == 'http-response'
                            and row.get('endpoint') == '/api/session/cancel' and row.get('statusCode') == 200]
        require(len(acknowledgements) == 1, 'Expected one actual native cancellation acknowledgement')
        acknowledgement = acknowledgements[0]
        require(acknowledgement['request']['payload']['args']['request']['sessionId'] == session
                and acknowledgement['response']['result'] == {'ok': True, 'value': {'accepted': True}},
                'Cancellation HTTP response did not acknowledge the actual task')
        next_requests = [row for row in result['nativeEvents'] if row.get('kind') == 'http-request'
                         and row.get('request', {}).get('payload', {}).get('args', {}).get('request', {}).get('prompt') == 'next']
        require(len(next_requests) == 1 and next_requests[0]['at'] >= acknowledgement['at'],
                'Next submission raced the native cancellation acknowledgement')
        result['cancelAcknowledgement'] = acknowledgement
        result['sameHostAndSession'] = True
        result['perToolApproval'] = 'not-requested'
        result['approvalGrantClaimed'] = False
        result['stage'] = 'fixture-cleanup-after-task-proof'
        resources = browser_processes(runtime, browser)
        profiles = sorted({Path(value) for process in resources
                           for value in re.findall(r'--user-data-dir=([^\s]+)', ' '.join(process['argv']))})
        cleanup = stop_owned(ui, fixture_root, host, resources, state['port'], profiles)
        cleanup['fixtureCleanup'] = True
        cleanup['scope'] = 'After cancellation/recovery proof; not the task cancellation action'
        result['hostCleanup'] = cleanup
        result['status'] = 'passed'; result['stage'] = 'complete'
    except Exception:
        if ui.main.poll() is None:
            result['screenshots'].append(capture(ui, args.artifacts, 'failure-surface'))
        raise
    finally:
        for name in ('host-events.jsonl', 'cancel-events.jsonl'):
            source = fixture_root / name
            if source.exists():
                shutil.copy2(source, args.artifacts / name)


def worker(args, root):
    private_directory(root)
    require(os.environ['HOME'] == os.environ['M9_TEST_HOME'], 'Private HOME not active')
    for name in NAMESPACES:
        require(os.readlink('/proc/self/ns/' + name) != os.environ['GXDE_INSTALLED_OUTER_' + name.upper()], 'Unisolated cancellation worker')
    require({row['ifname'] for row in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'External network interface present')
    result = {'status': 'failed', 'stage': 'install-and-relocate', 'screenshots': [],
              'scope': 'Same installed Qt/official host/Session; user task cancellation, delayed old producer release and next-result isolation'}
    try:
        with ExitStack() as stack:
            journey(args, root, stack, result)
    except Exception as error:
        result['status'] = 'failed'; result['failure'] = {'stage': result['stage'], 'type': type(error).__name__, 'message': str(error)}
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
        require(not value.is_absolute() and '..' not in value.parts, 'Install directories must be prefix-relative')
    if args.namespace:
        prepare(args, args.namespace, __file__)
    if args.worker:
        return worker(args, args.worker)
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    require(home.is_relative_to(lane / 'profile') and args.artifacts.is_relative_to(lane), 'Cancellation witness escapes the private lane')
    for folder in (lane / 'profile', lane / 'run', args.artifacts):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Browser cancellation evidence:', args.artifacts, flush=True)
    with tempfile.TemporaryDirectory(prefix='browser-cancel-', dir=lane / 'run') as directory:
        root = Path(directory)
        tests = root / 'tests'; (tests / 'attachments').mkdir(parents=True, mode=0o700)
        fixtures = root / 'fixtures'; fixtures.mkdir(mode=0o700)
        source_tests = args.source_root / 'workspace/gxde-aios-desktop/tests'
        for relative in ('browser_cancel_x11.py', 'installed_distribution_x11.py', 'distribution_x11.py',
                         'attachments/desktop.py', 'attachments/verify.py'):
            shutil.copy2(source_tests / relative, tests / relative)
        for name in ('installed-host-observer.mjs', 'browser-cancel-receiver.mjs', 'browser-cancel-observer.mjs',
                     'distribution-browser-fixture.mjs'):
            shutil.copy2(args.source_root / 'workspace/gxde-aios-plugins/test' / name, fixtures / name)
        env = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'M9_TEST_HOME': str(home), 'M9_LANE': str(lane),
               'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'QT_SCALE_FACTOR': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0', 'CHOKIDAR_USEPOLLING': 'true'}
        env.update({'GXDE_INSTALLED_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        command = ['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc',
                   '--kill-child=KILL', sys.executable, '-B', str(tests / 'browser_cancel_x11.py')]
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
    require(child.returncode == 0 and (args.artifacts / 'result.json').exists(), 'Installed browser cancellation witness failed; originals retained')
    require(json.loads((args.artifacts / 'result.json').read_bytes())['status'] == 'passed', 'Cancellation result is not passed')
    print('PASS: real installed chat cancellation, no late old successful answer, same-session next-turn isolation')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
