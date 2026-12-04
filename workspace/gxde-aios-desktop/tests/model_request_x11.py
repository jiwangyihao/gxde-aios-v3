#!/usr/bin/env python3
"""F140: edit shipping Qt model request settings, then inspect the real native model request."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require, stop


SELECTOR = '请求设置模型'
CAP = '最大输出 token 数'
SAVE = '保存输出上限'
CHOICES = ('输出上限', '默认温度', '默认 Top-p')
CURRENT = '当前请求设置模型：'
STORED = '宿主输出上限：'
REASONS = {'默认温度': '不支持保存模型默认温度', '默认 Top-p': '不支持保存模型默认 Top-p'}
CHECKED, EDITABLE = 1 << 4, 1 << 7


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def append(path, value):
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')


def rendered(node):
    return node.text or node.name


def settings_nodes(nodes):
    names = {SELECTOR, CAP, SAVE, '重新读取模型设置', *CHOICES}
    prefixes = (CURRENT, STORED, *REASONS.values())
    return [node for node in nodes if node.name in names or
            any(rendered(node).startswith(prefix) or prefix in rendered(node) for prefix in prefixes)]


def capture(ui, case, nodes, artifacts, area):
    """Only known request-settings/composer/message nodes, never the connection page or whole desktop."""
    from PIL import ImageGrab
    require(nodes, 'No scoped visible nodes for ' + case)
    rects = [node.rect for node in nodes]
    left, top = min(x for x, y, w, h in rects), min(y for x, y, w, h in rects)
    right, bottom = max(x + w for x, y, w, h in rects), max(y + h for x, y, w, h in rects)
    x0, y0, x1, y1 = area
    require(x0 <= left < right <= x1 and y0 <= top < bottom <= y1,
            'Refusing screenshot outside the owned Qt window')
    image = ImageGrab.grab(bbox=(left, top, right, bottom), xdisplay=os.environ['DISPLAY']).convert('RGB')
    lo, hi = image.convert('L').getextrema()
    require(hi - lo >= 24, 'Accessible controls had no visible screen contrast')
    path = artifacts / (case + '.png'); image.save(path)
    readback = {'case': case, 'guiPid': ui.main.pid, 'image': path.name,
                'crop': [left, top, right, bottom], 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'nodes': [{'name': n.name, 'text': n.text, 'rect': list(n.rect), 'enabled': n.enabled,
                           'checked': bool(n.states & CHECKED), 'editable': bool(n.states & EDITABLE),
                           'states': n.states} for n in nodes]}
    append(artifacts / 'ui-readbacks.jsonl', readback)
    return readback


def settings_readback(ui, case, provider, model, stored, artifacts, area, choice='输出上限', draft=None):
    route = CURRENT + provider + ' / ' + model
    loaded = STORED + str(stored) + ' token'
    expected_input = str(stored if draft is None else draft)

    def ready():
        nodes = ui.nodes()
        by_name = {node.name: node for node in nodes}
        labels = {rendered(node) for node in nodes}
        if route not in labels or loaded not in labels or SAVE not in by_name or choice not in by_name:
            return None
        if not by_name[choice].states & CHECKED:
            return None
        field = by_name.get(CAP)
        if choice in REASONS:
            if not any(REASONS[choice] in value for value in labels) or by_name[SAVE].enabled:
                return None
            if field and field.enabled and field.states & EDITABLE:
                return None
        elif not (field and field.enabled and field.states & EDITABLE and field.text == expected_input and
                  (draft is None or by_name[SAVE].enabled)):
            return None
        return settings_nodes(nodes)

    nodes = ui.wait(case + ' visible request settings/readback', ready, timeout=9)
    evidence = capture(ui, case, nodes, artifacts, area)
    evidence['selectedRoute'] = next(rendered(node) for node in nodes if rendered(node) == route)
    evidence['storedLabel'] = next(rendered(node) for node in nodes if rendered(node) == loaded)
    return evidence


def no_dispatch(state):
    require(state['blockedNetworkOperations'] == 0 and state['receiver']['failure'] is None and
            state['receiver']['unknownRequests'] == 0 and not state['receiver']['receipts'],
            'Settings interaction attempted an unexpected network/model operation')
    require(all(row['modelRequests'] == row['collectionRequests'] == 0
                for row in state['receiver']['routes'].values()),
            'Settings interaction queried a model collection or sent a prompt')
    require(all(not row['users'] and row['header'] is None and row['answer'] is None and row['end'] is None
                for row in state['sessions'].values()), 'Settings interaction started a native session turn')


def same_state(actual, expected, label):
    no_dispatch(actual)
    require(actual['settings'] == expected['settings'], label + ' wrote the authoritative file or revision')
    require(actual['sessions'] == expected['sessions'], label + ' changed a native session')
    require(actual['receiver'] == expected['receiver'], label + ' contacted a model receiver')


def cap_at(settings, provider, model):
    return next(row['maxTokens'] for row in settings['providers'][provider]['rows'] if row['id'] == model)


def observe(args, root):
    require(Path.cwd() == root and Path(os.environ['HOME']).parent == root and root.stat().st_mode & 0o077 == 0,
            'A disposable private HOME is required')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ and
            os.readlink('/proc/self/ns/net') != os.environ['GXDE_REQUEST_OUTER_NET'] and
            os.readlink('/proc/self/ns/pid') != os.environ['GXDE_REQUEST_OUTER_PID'] and
            {row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'},
            'Refusing an inherited display, network or PID namespace')
    started = time.monotonic()
    result = {'status': 'failed', 'stages': [], 'checkpoints': {},
              'scope': 'Production Qt --chat/XCB on private Xvfb/Openbox; official native DSH settings and sessions, owned loopback only',
              'limits': 'One saved output cap and two UI-disabled sampling choices; no host sampling-refusal, context-size, or Reasoning Effort claim'}
    stack = ExitStack(); ui = area = None; stage = 'host-startup'
    try:
        host_root = root / 'host'; host_root.mkdir(mode=0o700)
        environ = dict(os.environ, HOME=str(host_root), USERPROFILE=str(host_root), DSH_HOME=str(host_root / 'dsh'),
                       DSH_AGENTS_HOME=str(host_root / 'agents'))
        host_err = stack.enter_context((root / 'host.stderr').open('w'))
        host = sp.Popen([args.node, Path(__file__).with_name('model_request_host.mjs'), host_root, args.artifacts],
                        stdin=sp.PIPE, stdout=sp.PIPE, stderr=host_err, cwd=host_root, env=environ)

        def finish_host():
            try:
                if host.poll() is None:
                    host.stdin.write(b'quit\n'); host.stdin.flush(); host.wait(timeout=5)
            except (BrokenPipeError, sp.TimeoutExpired):
                stop(host)
            result['hostExitCode'] = host.returncode
            if host.returncode != 0:
                result['status'] = 'failed'
                result.setdefault('failure', {'stage': 'host-shutdown', 'type': 'HostExit', 'code': host.returncode})

        stack.callback(finish_host)
        require(line(host.stdout.fileno(), 30) == 'READY', 'Native request-settings Host did not start')
        ready = json.loads((host_root / 'ready.json').read_bytes())
        endpoint = urlsplit(ready['launchUrl'])
        require(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port and not endpoint.username,
                'Only the owned authenticated loopback Host may be opened')
        target, peer, model, other = (ready[key] for key in ('target', 'peer', 'model', 'otherModel'))
        target_session, peer_session = ready['sessions'][target], ready['sessions'][peer]
        require(target != peer and target_session['sessionId'] != peer_session['sessionId'] and
                ready['credentialRefs'][target] != ready['credentialRefs'][peer], 'Fixture credentials/session identities are not distinct')
        require(ready['requestSettings']['declaredRequestFields'] == ['maxTokens'] and
                all(ready['catalog'][provider] == sorted([model, other]) for provider in (target, peer)),
                'Official editable fields or model catalog disagree with the fixture')

        def request(label):
            host.stdin.write(b'observe\n'); host.stdin.flush()
            state = json.loads(line(host.stdout.fileno(), 18))
            result['checkpoints'][label] = state
            return state

        stage = 'production-chat'; boot_display(stack, root)
        work = root / 'ui'; work.mkdir(mode=0o700); _private_environment(work)
        ui = _Desktop(args.app, args.app, work, {'text': ready['marker']}, ready, args.artifacts)
        stack.callback(ui.close); ui.start()
        result['guiPids'] = [ui.main.pid]
        result['desktopSha256'] = hashlib.sha256(args.app.read_bytes()).hexdigest()

        def window_area():
            xid = ui.window(ui.main.pid, 'GXDE AIOS · 桌面工作台', 12, 28, 1450, 915)
            geometry = _run('xwininfo', '-id', xid)
            x, y, w, h = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.MULTILINE)[1])
                          for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
            return x, y, x + w, y + h

        area = window_area()

        def click(name, *, action=True):
            append(args.artifacts / 'ui-input.jsonl', {'stage': stage, 'guiPid': ui.main.pid, 'action': 'click', 'control': name})
            return ui.click(name, action=action)

        def select_session(session):
            click('打开会话：' + session['title']); ui.find('当前会话：' + session['title'])

        def open_settings():
            click('DSH 已连接'); click('模型请求'); ui.find(SELECTOR)

        def choose(provider, selected_model):
            click(SELECTOR); click('选择请求设置模型：' + provider + ' / ' + selected_model)

        def close_settings():
            append(args.artifacts / 'ui-input.jsonl', {'stage': stage, 'guiPid': ui.main.pid, 'action': 'key', 'key': 'Escape'})
            ui.key('Escape'); ui.absent(SELECTOR)

        def record(case, provider=target, selected_model=model, stored=41, **options):
            result['stages'].append(settings_readback(ui, case, provider, selected_model, stored, args.artifacts, area, **options))

        # Deliberately edit the TARGET provider while the PEER session is current.
        select_session(peer_session)
        initial = request('before-settings'); no_dispatch(initial)
        require(initial['settings']['writable'] and initial['settings']['namespace'] == ready['requestSettings']['namespace'] and
                all(initial['sessions'][provider]['modelSelection']['next'] == {'provider': provider, 'model': model}
                    for provider in (target, peer)), 'Official settings or native session selections are not ready')
        require(cap_at(initial['settings'], target, model) == cap_at(initial['settings'], peer, model) == 41 and
                cap_at(initial['settings'], target, other) == cap_at(initial['settings'], peer, other) == 29,
                'Fixture did not seed the same model ID and distinguishable other row')
        stage = 'open-target'; open_settings(); choose(target, model); record('loaded-41')
        same_state(request('opened'), initial, 'Opening/selecting settings')

        for choice, case in (('默认温度', 'unsupported-temperature'), ('默认 Top-p', 'unsupported-top-p')):
            stage = case; click(choice)
            record(case, choice=choice)
            # A physical click on the disabled Qt button must leave native settings untouched.
            click(SAVE, action=False)
            record(case + '-after-click', choice=choice)
            same_state(request(case), initial, choice)

        stage = 'edit-cap'; click('输出上限'); record('supported-again')
        click(CAP, action=False); ui.key('ctrl+a')
        append(args.artifacts / 'ui-input.jsonl', {'stage': stage, 'guiPid': ui.main.pid, 'action': 'type', 'control': CAP, 'text': '73'})
        _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', '73')
        record('edited-73-not-saved', draft=73)
        same_state(request('edited-not-saved'), initial, 'Editing the cap before Save')
        stage = 'save-cap'; click(SAVE); record('saved-73', stored=73)
        saved = request('saved-73'); no_dispatch(saved)
        previous, current = initial['settings'], saved['settings']
        require(current['revision'] == previous['revision'] + 1 and current['file']['sha256'] != previous['file']['sha256'] and
                current['file']['identity'] != previous['file']['identity'] and cap_at(current, target, model) == 73,
                'One UI Save did not persist exactly one native cap mutation')
        require(current['outsideTargetCapSha256'] == previous['outsideTargetCapSha256'] and
                current['providers'][peer] == previous['providers'][peer] and cap_at(current, target, other) == 29 and
                saved['sessions'] == initial['sessions'], 'Saving the selected cap altered another row, provider, or session')

        stage = 'unchanged-other-row'; choose(target, other); record('other-row-29', selected_model=other, stored=29)
        stage = 'unchanged-peer'; choose(peer, model); record('peer-model-41', provider=peer)
        same_state(request('other-row-and-peer'), saved, 'Reading another row/provider')
        stage = 'reopen-settings'; close_settings(); open_settings(); choose(target, model)
        record('reopened-73', stored=73); same_state(request('reopened'), saved, 'Reopening settings')
        close_settings()

        stage = 'fresh-gui-pid'; ui.restart(); result['guiPids'].append(ui.main.pid); area = window_area()
        require(result['guiPids'][0] != result['guiPids'][1], 'The second readback reused the first GUI PID')
        open_settings(); choose(target, model); record('fresh-pid-73', stored=73)
        same_state(request('fresh-gui'), saved, 'Fresh GUI settings readback')
        close_settings()

        stage = 'production-composer'; select_session(target_session)
        heading = ui.find('当前会话：' + target_session['title'])
        result['stages'].append(capture(ui, 'target-session', [heading], args.artifacts, area))
        click('消息草稿', action=False)
        append(args.artifacts / 'ui-input.jsonl', {'stage': stage, 'guiPid': ui.main.pid, 'action': 'type',
                                                  'control': '消息草稿', 'text': ready['marker']})
        _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', ready['marker'])
        draft = ui.wait('exact marker in the real composer', lambda: next((node for node in ui.nodes()
                       if node.name == '消息草稿' and node.text == ready['marker']), None))
        result['stages'].append(capture(ui, 'composer-before-send', [draft, ui.find('发送')], args.artifacts, area))
        same_state(request('before-send'), saved, 'Composing without Send')
        stage = 'delivered'; click('发送')

        def completed():
            state = request('delivery-progress')
            require(state['receiver']['failure'] is None, 'Independent receiver rejected the actual model request')
            end = state['sessions'][target]['end']
            if end:
                require(end['kind'] == 'completed', 'Native turn did not complete')
                return state if state['receiver']['receipts'] and state['receiver']['receipts'][0]['sent'] else None
            return None

        final = ui.wait('native completion and independent receiver output', completed, timeout=12)
        result['checkpoints']['final'] = final
        answer_node = ui.wait('actual receiver reply in the shipping chat', lambda: next((node for node in ui.nodes()
                             if rendered(node).strip() == ready['reply']), None), timeout=9)
        result['stages'].append(capture(ui, 'reply-in-fresh-gui', [answer_node], args.artifacts, area))
        require(final['settings'] == saved['settings'] and final['sessions'][peer] == initial['sessions'][peer],
                'Sending changed settings or the peer session')
        receiver, turn = final['receiver'], final['sessions'][target]
        require(final['blockedNetworkOperations'] == 0 and receiver['unknownRequests'] == 0 and
                receiver['routes'][target]['modelRequests'] == 1 and receiver['routes'][peer]['modelRequests'] == 0 and
                all(row['collectionRequests'] == 0 for row in receiver['routes'].values()) and len(receiver['receipts']) == 1,
                'Duplicate delivery, peer collection/request, or an unowned network operation')
        receipt = receiver['receipts'][0]
        require(receipt['provider'] == target and receipt['credentialRef'] == ready['credentialRefs'][target] and
                receipt['model'] == model and receipt['stream'] and receipt['authenticated'] and receipt['cookieAbsent'] and
                receipt['marker'] == ready['marker'] and receipt['markerMatches'] == 1 and
                receipt['wireParams'] == {'max_completion_tokens': 73},
                'The independent receiver did not get the selected cap/credential/marker without sampling parameters')
        require(len(turn['users']) == 1 and turn['users'][0]['marker'] == ready['marker'] and turn['users'][0]['requestId'] and
                turn['header']['config'] == {'provider': target, 'model': model, 'maxTokens': 73} and
                turn['answer']['text'] == ready['reply'] and turn['answer']['provider'] == target and turn['answer']['model'] == model and
                turn['users'][0]['seq'] < turn['header']['seq'] < turn['answer']['seq'] < turn['end']['seq'],
                'The receiver marker/reply did not correlate with the intended native session/request')
        usage = turn['answer']['usage']
        require(turn['sessionId'] == target_session['sessionId'] and
                turn['modelSelection']['next'] == turn['modelSelection']['lastUsed'] == {'provider': target, 'model': model} and
                usage is not None and
                (usage.get('inputTokens'), usage.get('outputTokens'), usage.get('totalTokens')) ==
                (receipt['usage']['prompt_tokens'], receipt['usage']['completion_tokens'], receipt['usage']['total_tokens']) == (11, 5, 16) and
                turn['answer']['textSha256'] == receipt['replySha256'],
                'Official completion usage or model selection disagrees with the receiver/session attribution')
        gui_receipt = {'guiPid': ui.main.pid, 'previousGuiPid': result['guiPids'][0], 'sessionId': target_session['sessionId'],
                       'requestId': turn['users'][0]['requestId'], 'marker': ready['marker'], 'reply': ready['reply'],
                       'nativeUserSeq': turn['users'][0]['seq'], 'nativeHeaderSeq': turn['header']['seq'],
                       'nativeAnswerSeq': turn['answer']['seq'], 'nativeUsage': usage, 'receiverReceiptIndex': receipt['index'],
                       'receiverInputSha256': receipt['inputSha256'], 'receiverOutputSha256': receipt['outputSha256'],
                       'source': 'Physical production composer Send; receiver retains only attribution, parameters, usage and digests'}
        save(args.artifacts / 'ui-receipt.json', gui_receipt)
        result['delivery'] = gui_receipt; result['status'] = 'passed'
    except Exception as error:
        result['failure'] = {'stage': stage, 'type': type(error).__name__,
                             'check': str(error)[:400] if isinstance(error, AssertionError) else type(error).__name__}
        if ui is not None and area is not None and ui.main is not None and ui.main.poll() is None:
            try:
                nodes = settings_nodes(ui.nodes())
                if nodes:
                    result['failedScreen'] = capture(ui, 'failed-' + stage, nodes, args.artifacts, area)
            except Exception as screen_error:
                result['failedScreenError'] = type(screen_error).__name__
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
    finally:
        try:
            stack.close()
        finally:
            result['durationSeconds'] = round(time.monotonic() - started, 3)
            save(args.artifacts / 'result.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('app', 'node', 'artifacts'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--worker', type=Path)
    args = parser.parse_args(); os.umask(0o077)
    args.app = args.app.resolve(strict=True); args.node = args.node.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.worker:
        require(observe(args, args.worker.resolve(strict=True))['status'] == 'passed', 'Private model request settings evidence failed')
        return
    args.artifacts.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    print('Model request settings evidence:', run, flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix='gxde-request-') as temporary:
            root = Path(temporary)
            env = {'PATH': '/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
                   'PYTHONDONTWRITEBYTECODE': '1', 'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
                   'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=' + temporary + '/no-system-bus',
                   'GXDE_REQUEST_OUTER_NET': os.readlink('/proc/self/ns/net'),
                   'GXDE_REQUEST_OUTER_PID': os.readlink('/proc/self/ns/pid')}
            for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
                directory = root / name; directory.mkdir(mode=0o700); env[name] = str(directory)
            sp.run(['unshare', '--user', '--map-root-user', '--mount', '--net', '--pid', '--fork', '--mount-proc', '--kill-child=KILL',
                    'sh', '-ec', 'ip link set lo up; exec dbus-run-session -- "$@"', 'private-model-request', sys.executable, '-B',
                    str(Path(__file__).resolve()), '--worker', temporary, '--app', str(args.app), '--node', str(args.node),
                    '--artifacts', str(run)], cwd=root, env=env, check=True, timeout=100)
    except (sp.SubprocessError, OSError) as error:
        output = run / 'result.json'
        failure = json.loads(output.read_bytes()) if output.is_file() else {'status': 'failed', 'stages': []}
        failure['status'] = 'failed'
        failure['launcherFailure'] = {'type': type(error).__name__, 'code': getattr(error, 'returncode', None)}
        save(output, failure)
        raise
    print('PASS: Qt unsupported choices are inert; saved cap survives a fresh GUI PID and reaches only its intended native request', flush=True)


if __name__ == '__main__':
    main()
