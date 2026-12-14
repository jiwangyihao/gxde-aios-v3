#!/usr/bin/env python3
"""Interrupt an accepted, unfinished request from each installed Linux CLI surface."""
import errno
import fcntl
import hashlib
import http.server
import json
import os
from pathlib import Path
import runpy
import secrets
import signal
import subprocess
import termios
import threading
import time


head = runpy.run_path('/f113-headless.py')
terminal = runpy.run_path('/f113-pty.py')
Terminal = terminal['Terminal']
require = head['require']
CLI = Path('/opt/aios/bin/gxde-aios-cli')
OUT = Path('/private/result')
TASK = 'Hold this paper request.'
NEXT = 'Send a new paper receipt.'
CONTROL = 'Keep this separate receipt.'
REPLY = 'Fresh receipt returned.'
CONTROL_REPLY = 'Separate receipt stored.'
RECAP = 'The previous paper request was interrupted before an answer arrived.'
PROVIDER = 'owned-paper'
FAULT = Path('/fault')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def deny_append(name):
    # A full tmpfs may still accept small appends into the log's last page.
    # Revoke writes only on this case's own materialized log, not its lock.
    mounts = Path('/proc/self/mountinfo').read_text().splitlines()
    require(FAULT.stat().st_dev != OUT.stat().st_dev and
            any(line.split()[4] == str(FAULT) and ' - tmpfs ' in line for line in mounts),
            'missing private session mount')
    root = FAULT / name
    deadline = time.monotonic() + 5
    while not (paths := list(root.glob('*/*/session.v4.jsonl'))):
        require(time.monotonic() < deadline, 'session was not materialized')
        time.sleep(0.01)
    path, = paths
    require(path.resolve() == path and path.is_file() and path.stat().st_uid == os.getuid(), 'wrong log owner')
    path.chmod(0o400)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    except PermissionError as error:
        require(error.errno == errno.EACCES, 'unexpected write denial')
        return path
    os.close(fd)
    raise ValueError('private log still writable')


class Receiver(http.server.BaseHTTPRequestHandler):
    """Send no model content on the interrupted call. Only the caller may close it."""
    def log_message(self, *_args):
        pass

    def parse_request(self):
        self.case = self.server.current
        self.row = {'case': self.case['name'], 'receivedAt': time.monotonic(), 'accepted': False}
        self.server.wire.append(self.row)
        return super().parse_request()

    def do_POST(self):
        self.connection.settimeout(15)
        try:
            name = self.case['name']
            require(self.client_address[0] == '127.0.0.1' and self.path == '/v1/chat/completions', 'wrong peer')
            require(self.headers.get('Authorization') == 'Bearer ' + self.server.key, 'wrong synthetic source')
            length = int(self.headers['Content-Length'])
            require(0 < length <= head['REQUEST_LIMIT'], 'invalid body size')
            body = json.loads(self.rfile.read(length))
            require(body['model'] == head['MODEL'] and body['stream'] is True, 'wrong model or protocol')
            users = [text for msg in body['messages'] if msg['role'] == 'user'
                     for text in head['text_blocks'](msg['content'])]
            markers = [text for text in users if text in (CONTROL, TASK, NEXT)]
            self.row.update(model=body['model'], userMarkers=markers, route=self.path)
            if name == 'resume' and 'recapExcerpt' in self.case and 'submittedAt' not in self.case:
                # The installed TUI opens a side stream before the next explicit prompt.
                name = self.row['case'] = 'recap'
                require(len(users) == 1 and not body.get('tools') and
                        users[0].startswith('Create a compact session recap from the activity excerpt below.') and
                        users[0].count(TASK) == 1 and CONTROL not in users[0] and NEXT not in users[0],
                        'unexpected call during resume')
                excerpt = users[0].partition('\nActivity excerpt:\n')[2]
                self.row['excerptSha256'] = digest(excerpt.encode())
                require(self.row['excerptSha256'] == self.case['recapExcerpt'], 'recap is not from this session')
            else:
                require(markers == ([TASK, NEXT] if name == 'resume' else [self.case['task']]),
                        'unexpected task, duplicated history or control crossover')
            require(sum(r['case'] == name for r in self.server.wire) == 1, 'extra dispatch')
            if self.case.get('writeFault'):
                path = deny_append(name)
                self.row.update(writeDenied='EACCES', deniedSession=path.parent.name,
                                beforeSha256=digest(path.read_bytes()))
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            self.end_headers()
            if name == 'interrupt':
                self.wfile.write(b': waiting for the caller\n\n')
                self.wfile.flush()
                self.row.update(accepted=True, streamOpenedAt=time.monotonic(), finished=False)
                self.server.opened.set()
                try:
                    require(self.rfile.read(1) == b'', 'unexpected data after request')
                    self.row['closedByPeer'] = 'eof'
                except ConnectionResetError:
                    self.row['closedByPeer'] = 'reset'
                self.row['closedAt'] = time.monotonic()
                self.server.closed.set()
                return
            answer = CONTROL_REPLY if name == 'control' else REPLY
            if name == 'recap':
                answer = json.dumps({'title': 'Paper', 'summary': RECAP})
            for delta, stop in [({'role': 'assistant', 'content': answer}, None), ({}, 'stop')]:
                chunk = {'id': 'paper-' + name, 'object': 'chat.completion.chunk', 'created': 1700000000,
                         'model': head['MODEL'], 'choices': [{'index': 0, 'delta': delta, 'finish_reason': stop}]}
                self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
            self.row.update(accepted=True, finished=True)
        except (KeyError, TypeError, ValueError, OSError, AssertionError, RuntimeError) as exc:
            self.row['error'] = type(exc).__name__
        finally:
            self.close_connection = True


def overlay(out, port, history):
    disabled = ('session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
                'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry',
                'product-analytics', 'workspace-changes')
    route = out / 'route.json'
    route.write_text(json.dumps([
        *({'id': name, 'disabled': True} for name in disabled),
        {'id': 'llm-pi-ai', 'config': {'providers': {PROVIDER: {
            'api': 'openai-completions', 'apiKeyEnv': 'F113_OWNED_LOCAL_KEY', 'baseURL': f'http://127.0.0.1:{port}/v1',
            'models': [{'id': head['MODEL'], 'name': 'Paper receipt', 'input': ['text'],
                        'contextWindow': 32768, 'maxTokens': 64}],
            'timeoutMs': 30000, 'retryPolicy': {'mode': 'normal', 'maxRetries': 0}}}}},
        {'id': 'agent-default-model', 'config': {'provider': PROVIDER, 'model': head['MODEL']}},
        {'id': 'session-persistence-jsonl', 'config': {'root': str(history), 'compression': 'none'}},
    ]))
    return ['--patch', str(route)]


def interrupt(peer, case):
    require(peer.opened.is_set() and not peer.closed.is_set(), 'no live accepted request')
    case['interruptAt'] = time.monotonic()


def interactive(out, env, peer, case, args, sid):
    config = {'model': head['MODEL'], 'provider': PROVIDER, 'fullscreen': True}
    if sid:
        config['sessionId'] = sid  # Native Cordis option, not the unsupported managed --resume flag.
    patch = out / (case['name'] + '.json')
    patch.write_text(json.dumps([{'id': 'dsh-tui', 'config': config}]))
    argv = ['tui', *args, '--patch', str(patch)]
    if sid:
        # Compare the side request against the saved events, not a second inference.
        records = [json.loads(line) for line in (out / 'interrupt.jsonl').read_bytes().splitlines()[1:]]
        excerpt = '\n'.join('user: ' + head['text_blocks'](e['data']['content'])[0].strip()
                            for e in records if e['type'] == 'user/message')
        case['recapExcerpt'] = digest(excerpt.encode())
    else:
        argv.extend(['--', case['task']])
    term = Terminal(CLI, argv, env, out / 'workspace', out, case)
    case['pid'] = term.pid
    start_receiver(peer, case)
    try:
        if not sid:
            term.expect('in-flight', lambda text: TASK in text and peer.opened.is_set(), 20)
            require(not (termios.tcgetattr(term.fd)[3] & termios.ISIG), 'PTY is not in raw keyboard mode')
            interrupt(peer, case)
            term.send(b'\x03', 'ctrl-c-once')
            term.expect('user-interrupted', lambda text: 'Interrupted' in text and 'do instead?' in text)
            require(peer.closed.wait(2), 'provider stream survived user cancellation')
        else:
            term.expect('reopened', lambda text: TASK in text and RECAP in text and NEXT not in text, 12)
            term.send(NEXT.encode(), 'type-new-prompt')
            term.expect('new-prompt', lambda text: NEXT in text)
            case['submittedAt'] = time.monotonic()
            term.send(b'\r', 'submit-new-prompt')
            term.expect('resumed-answer', lambda text: NEXT in text and REPLY in text, 20)
        term.send(b'/quit', 'type-quit')
        term.expect('quit-command', lambda text: '/quit' in text)
        case['quitAt'] = time.monotonic()
        term.send(b'\r', 'confirm-quit')
        case['exit'] = term.exit()
    finally:
        term.close()
        stop_receiver(peer)
    require(not case.get('forced_cleanup'), 'PTY needed forced teardown')


def check_interrupt_output(frames, diagnostics):
    require(not any(f['type'] == 'error' for f in frames), 'interrupted CLI emitted a JSON error')
    require(not diagnostics.strip(), 'interrupted CLI emitted a diagnostic')
    require(not any(f['type'] == 'text' for f in frames), 'interrupted stream returned an answer')
    require(sum(f['type'] == 'final' for f in frames) == 1 and frames[-1]['type'] == 'final',
            'expected exactly one terminal final frame')
    require(frames[-1].get('sessionId') == frames[0]['sessionId'] and frames[-1].get('text') == '',
            'interruption final must identify this session and carry empty text')
    for frame in frames:
        if frame['type'] == 'final' or frame.get('phase') == 'turn_end':
            require(frame.get('reason') == {'kind': 'aborted', 'reason': {'kind': 'disposed'}} and
                    not frame.get('text'), 'unexpected interruption outcome')


def headless(out, env, peer, case, args, sid):
    argv = [str(CLI), 'headless', *args, '--json']
    if sid:
        argv.extend(['--session-id', sid])
    argv.append(case['task'])
    stdout, stderr = (out / (case['name'] + '.' + channel) for channel in ('stdout', 'stderr'))
    with stdout.open('xb') as output, stderr.open('xb') as diagnostics:
        child = subprocess.Popen(argv, cwd=out / 'workspace', env=env, start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=output, stderr=diagnostics)
        case['pid'] = child.pid
        start_receiver(peer, case)
        try:
            if case['name'] == 'interrupt':
                require(peer.opened.wait(15) and child.poll() is None, 'no headless request in flight')
                interrupt(peer, case)
                child.send_signal(signal.SIGINT)
            case['exit'] = child.wait(timeout=15)
        finally:
            if child.poll() is None:
                case['forced_cleanup'] = True
                child.terminate()
                case['cleanupExit'] = child.wait(timeout=8)
            stop_receiver(peer)
    require(peer.key.encode() not in stdout.read_bytes() + stderr.read_bytes(), 'unexpected credential in output')
    frames = [json.loads(line) for line in stdout.read_bytes().splitlines() if line]
    case['frames'] = [f.get('phase', f['type']) for f in frames]
    require(frames and frames[0]['type'] == 'session', 'missing native session frame')
    case['sessionId'] = frames[0]['sessionId']
    finals = [f for f in frames if f['type'] == 'final']
    case['finalReasons'] = [f.get('reason') for f in finals]
    case['errors'] = [f['message'] for f in frames if f['type'] == 'error']
    if case.get('writeFault'):
        expected_exit = 130 if case['name'] == 'interrupt' else 1
        row = peer.wire[-1]
        require(row.get('deniedSession') == case['sessionId'], 'denial targeted a different session')
        path, = (FAULT / case['name']).glob('*/*/session.v4.jsonl')
        require(digest(path.read_bytes()) == row['beforeSha256'], 'write reached the denied log')
        require(case['exit'] == expected_exit and not finals and len(case['errors']) == 1 and
                'EACCES' in case['errors'][0] and str(path) in case['errors'][0] and
                b'EACCES' in stderr.read_bytes(), 'real session write failure was not reported')
    elif case['name'] == 'interrupt':
        check_interrupt_output(frames, stderr.read_bytes())
    else:
        answer = CONTROL_REPLY if not sid else REPLY
        require(not case['errors'] and len(finals) == 1 and finals[0]['text'] == answer
                and finals[0]['reason']['kind'] == 'completed'
                and [f['text'] for f in frames if f['type'] == 'text'] == [answer], 'headless reply mismatch')


def start_receiver(peer, case):
    peer.current = case
    peer.thread = threading.Thread(target=peer.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    peer.thread.start()


def stop_receiver(peer):
    peer.shutdown()
    peer.thread.join(timeout=2)
    require(not peer.thread.is_alive(), 'receiver still running')


def logs(out):
    return {p.parent.name: p for p in (out / 'sessions').glob('*/*/session.v4.jsonl')}


def snapshot(path, out, case, before):
    raw = path.read_bytes()
    (out / (case['name'] + '.jsonl')).write_bytes(raw)
    header, *events = [json.loads(line) for line in raw.splitlines()]
    require(header['id'] == path.parent.name == case.setdefault('sessionId', header['id'])
            and header['cwd'] == str(out / 'workspace'), 'wrong session identity')
    require(raw.startswith(before) and all(e['seq'] == i for i, e in enumerate(events)), 'history rewritten')
    added = events[len(before.splitlines()) - 1:] if before else events
    case.update(events=len(events), sha256=digest(raw), previousBytes=len(before),
                appended=[[e['seq'], e['type']] for e in added])
    with path.with_name('session.lock').open('rb') as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        case['releasedLeaseInode'] = os.fstat(lease.fileno()).st_ino
    return raw, added


def audit(case, events, mode):
    def rows(kind):
        return [e['data'] for e in events if e['type'] == kind]

    users = [e for e in rows('user/message') if e['source']['kind'] == 'user']
    require([head['text_blocks'](e['content']) for e in users] == [[case['task']]], 'unexpected prompt')
    turn = 2 if case['name'] == 'resume' else 1
    require([e['turn'] for e in rows('turn/start')] == [turn] and [e['turn'] for e in rows('turn/end')] == [turn],
            'missing, repaired or duplicate turn boundary')
    require(len(rows('step/start')) == len(rows('step/end')) == 1 and not rows('llm/retry') and not rows('tool/call'),
            'unbalanced step or unexpected retry/tool')
    reason = rows('turn/end')[0]['reason']
    if case['name'] == 'interrupt':
        require(reason == {'kind': 'aborted', 'reason': {'kind': 'user' if mode == 'tui' else 'disposed'}},
                'wrong interrupt cause')
        require(not rows('assistant/message') and len(rows('assistant/attempt')) == 1, 'false model reply')
    else:
        answer = REPLY if turn == 2 else CONTROL_REPLY
        require(reason['kind'] == 'completed' and not rows('assistant/attempt') and
                [head['text_blocks'](e['message']['content']) for e in rows('assistant/message')] == [[answer]],
                'missing or replayed answer')


def process_ids():
    return {int(p.name) for p in Path('/proc').iterdir() if p.name.isdecimal()}


def probe(mode, report):
    out = OUT / mode
    out.mkdir()
    env = dict(os.environ, SHELL='/bin/sh', DSH_TUI_LANG='en', COLORTERM='truecolor', COLUMNS='100', LINES='32')
    for name in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'TMPDIR'):
        directory = out / name.lower()
        directory.mkdir()
        env[name] = str(directory)
    (out / 'workspace').mkdir()
    baseline = process_ids()
    with http.server.HTTPServer(('127.0.0.1', 0), Receiver) as peer:
        peer.key = env['F113_OWNED_LOCAL_KEY'] = secrets.token_hex(24)
        peer.wire = report['wire'] = []
        peer.opened, peer.closed = threading.Event(), threading.Event()
        args = overlay(out, peer.server_port, out / 'sessions')
        cases = report['cases'] = []
        additions = []
        target = control = None
        for name, task in [('control', CONTROL), ('interrupt', TASK), ('resume', NEXT)]:
            case = {'name': name, 'task': task}
            cases.append(case)
            if mode == 'tui' and name != 'control':
                interactive(out, env, peer, case, args, target)
            else:
                headless(out, env, peer, case, args, target)
            case['reapedAt'] = time.monotonic()
            case['remainingPids'] = sorted(process_ids() - baseline)
            files = logs(out)
            if control:
                require(files[control].read_bytes() == control_raw, 'unrelated session changed')
                case['controlUnchanged'] = True
            if name == 'control':
                control, = files
                control_raw, events = snapshot(files[control], out, case, b'')
            elif name == 'interrupt':
                target, = files.keys() - {control}
                original, events = snapshot(files[target], out, case, b'')
            else:
                require(files.keys() == {control, target}, 'unexpected replacement session')
                _, events = snapshot(files[target], out, case, original)
            case['reasons'] = [e['data']['reason'] for e in events if e['type'] == 'turn/end']
            additions.append(events)
        expected = ['control', 'interrupt', 'recap', 'resume'] if mode == 'tui' else ['control', 'interrupt', 'resume']
        require([r['case'] for r in peer.wire] == expected and
                all(r['accepted'] and not r.get('error') for r in peer.wire), 'missing or extra model call')
        _, interrupted, resumed = cases
        wire = peer.wire[1]
        require(wire['streamOpenedAt'] <= interrupted['interruptAt'] <= wire['closedAt'] and not wire['finished'],
                'caller did not close the in-flight request')
        if mode == 'tui':
            require(wire['closedAt'] < interrupted['quitAt'], 'quit rather than cancel closed the connection')
            require(peer.wire[2]['receivedAt'] < resumed['submittedAt'] <= peer.wire[3]['receivedAt'],
                    'recap and caller dispatch not distinct')
        require([c['exit'] for c in cases] == [0, 0 if mode == 'tui' else 130, 0], 'unexpected native exit')
        require(len({c['pid'] for c in cases}) == 3 and not any(c['remainingPids'] for c in cases), 'residual process')
        require(interrupted['releasedLeaseInode'] == resumed['releasedLeaseInode'], 'replaced session lock')
        for case, added in zip(cases, additions, strict=True):
            audit(case, added, mode)
        report['interruptionAndResume'] = 'PASS'
        report['status'] = 'PASS'


def write_failure(report):
    # Only the session logs live on the disposable mount. Evidence stays readable.
    out = OUT / 'write-failure'
    out.mkdir()
    (out / 'workspace').mkdir()
    baseline = process_ids()
    cases = report['cases'] = []
    with http.server.HTTPServer(('127.0.0.1', 0), Receiver) as peer:
        peer.key = secrets.token_hex(24)
        env = dict(os.environ, F113_OWNED_LOCAL_KEY=peer.key)
        peer.wire = report['wire'] = []
        for name, task in [('control', CONTROL), ('interrupt', TASK)]:
            case = {'name': name, 'task': task, 'writeFault': True}
            cases.append(case)
            peer.opened, peer.closed = threading.Event(), threading.Event()
            args = overlay(out, peer.server_port, FAULT / name)
            headless(out, env, peer, case, args, None)
            require(process_ids() == baseline, 'residual process after write failure')
        require([r['case'] for r in peer.wire] == ['control', 'interrupt'] and peer.closed.is_set()
                and all(r['accepted'] and r['writeDenied'] == 'EACCES' for r in peer.wire), 'wrong write-failure dispatch')
    report['status'] = 'PASS'


def main():
    os.umask(0o077)
    require(Path.home() == Path('/private') and Path.cwd() == Path('/private/work'), 'wrong private home')
    report = {'boundary': head['boundary'](), 'modes': {}}
    OUT.mkdir()
    for mode in ('tui', 'headless', 'write-failure'):
        current = report['modes'][mode] = {'status': 'FAIL'}
        try:
            if mode == 'write-failure':
                write_failure(current)
            else:
                probe(mode, current)
        except (OSError, ValueError, KeyError, RuntimeError, AssertionError, subprocess.TimeoutExpired,
                terminal['Failure']) as error:
            current['failure'] = {'kind': type(error).__name__, 'message': str(error)[:200]}
        finally:
            (OUT / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    return int(any(r['status'] != 'PASS' for r in report['modes'].values()))


if __name__ == '__main__':
    raise SystemExit(main())
