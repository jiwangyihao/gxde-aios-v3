#!/usr/bin/env python3
"""Probe an installed CLI inside the caller's private, loopback-only namespace.

Usage: python3 f113-headless.py --cli /absolute/gxde-aios-cli --output /new/private/dir
No product imports, external provider, account, package installation, or PTY.
"""
import argparse
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time


MODEL = 'paper-receipt'
PROCESS_SECONDS = 15
OUTPUT_LIMIT = 524288
REQUEST_LIMIT = 1048576
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
DIAGNOSES = {
    'headless-missing-task': r'(?:dsh: |error: )a task is required, for example: dsh --profile headless',
    'native-unknown-session': r'session "session-owned-nonexistent" does not exist; omit --session-id',
    'native-invalid-policy': r'(?:error: |Error: )[^\n]*--approval-policy[^\n]*owned-invalid-policy[^\n]*invalid',
    'tui-non-pty': r'(?im)^(?=[^\n]*\btui\b)(?=[^\n]*(?:\b(?:tty|pty)\b|terminal))'
                   r'(?=[^\n]*(?:requir|needs?|must|cannot|refus|not supported))[^\n]+',
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def boundary():
    require(sys.platform == 'linux', 'Linux isolation is required')
    interfaces = sorted(name for _, name in socket.if_nameindex())
    require(interfaces == ['lo'], 'Refusing: a private loopback-only network namespace is required')
    routes = Path('/proc/net/route').read_text().splitlines()[1:]
    require(all(not row.strip() or row.split()[0] == 'lo' for row in routes),
            'Refusing: a non-loopback route is present')
    return {'interfaces': interfaces, 'networkNamespace': os.readlink('/proc/self/ns/net'),
            'verification': 'Only lo exists; no non-loopback IPv4 routes'}


def text_blocks(content):
    if isinstance(content, str):
        return [content]
    return [part['text'] for part in content if isinstance(part, dict) and part.get('type') == 'text']


class Peer(http.server.HTTPServer):
    def __init__(self, key):
        self.key, self.current, self.requests = key, None, []
        super().__init__(('127.0.0.1', 0), Handler)


class Handler(http.server.BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def log_message(self, *_args):
        pass  # Never print HTTP headers, bodies, or synthetic authorization.

    def parse_request(self):
        self.context = self.server.current
        self.entry = {'case': self.context['id'] if self.context else None,
                      'valid': False, 'sseSent': False, 'errors': []}
        self.server.requests.append(self.entry)
        parsed = super().parse_request()
        self.entry.update(method=self.command, routeMatched=getattr(self, 'path', None) == '/v1/chat/completions')
        if not parsed:
            self.entry['errors'].append('Malformed HTTP request')
        elif self.command != 'POST':
            self.entry['errors'].append('Expected POST')
        return parsed

    def do_POST(self):
        response_started = False
        try:
            entry, context = self.entry, self.context
            require(self.client_address[0] == '127.0.0.1', 'Non-loopback peer')
            require(self.command == 'POST' and entry['routeMatched'], 'Unexpected method or route')
            require(context is not None and context['reply'], 'Request outside a positive case')
            require(sum(r['case'] == context['id'] for r in self.server.requests) == 1,
                    'Extra model request')
            entry['authorizationMatched'] = self.headers.get('Authorization') == 'Bearer ' + self.server.key
            require(entry['authorizationMatched'], 'Synthetic authorization mismatch')
            require(self.headers.get('Transfer-Encoding') is None, 'Unexpected transfer encoding')
            length = int(self.headers.get('Content-Length', '0'))
            require(0 < length <= REQUEST_LIMIT, 'Missing or oversized request body')
            raw = self.rfile.read(length)
            require(len(raw) == length, 'Incomplete request body')
            body = json.loads(raw)
            require(isinstance(body, dict), 'Expected JSON object')
            require(isinstance(body.get('messages'), list), 'Missing messages')
            dialogue = []
            for message in body['messages']:
                require(isinstance(message, dict), 'Invalid message')
                role = message.get('role')
                if role == 'user' or (role == 'assistant' and context.get('prior')):
                    dialogue.extend((role, text) for text in text_blocks(message['content']))
            texts = [text for role, text in dialogue if role == 'user']
            if context.get('prior'):
                task, answer = context['prior']
                # Runtime context is also a user message. Match only our three unique markers.
                expected = [('user', task), ('assistant', answer), ('user', context['task'])]
                markers = {text for _, text in expected}
                exchange = [row for row in dialogue if row[1] in markers]
                entry['historyRoles'] = [role for role, _ in exchange]
                entry['historyMatched'] = exchange == expected
                require(entry['historyMatched'], 'Expected the original exchange once, then the follow-up')
            entry.update(modelMatched=body.get('model') == MODEL, streamMatched=body.get('stream') is True,
                         taskMatched=context['task'] in texts)
            require(entry['modelMatched'] and entry['streamMatched'] and entry['taskMatched'],
                    'Model, stream, or exact task mismatch')
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            self.end_headers()
            response_started = True
            for delta, finish in [({'role': 'assistant', 'content': context['answer']}, None), ({}, 'stop')]:
                chunk = {'id': 'owned-' + context['id'], 'object': 'chat.completion.chunk',
                         'created': 1700000000, 'model': MODEL,
                         'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
                self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
                self.wfile.flush()
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
            entry.update(valid=True, sseSent=True)
        except Exception as error:
            self.entry['errors'].append(str(error).replace(self.server.key, '[synthetic-key]'))
            if not response_started:
                try:
                    self.send_response(400)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                except OSError:
                    pass
        finally:
            self.close_connection = True

    do_GET = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_CONNECT = do_TRACE = do_POST


def child(argv, stdin, env, cwd):
    result = {'nativeExit': None, 'signal': None, 'timedOut': False,
              'outputLimitExceeded': False, 'processError': None}
    streams = {'stdout': bytearray(), 'stderr': bytearray()}
    proc = None
    started = time.monotonic()
    deadline = started + PROCESS_SECONDS
    with selectors.DefaultSelector() as ready:
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, cwd=cwd, env=env, start_new_session=True)
            result['pid'] = proc.pid
            try:
                proc.stdin.write(stdin.encode())
                proc.stdin.close()
            except BrokenPipeError:
                pass
            ready.register(proc.stdout, selectors.EVENT_READ, 'stdout')
            ready.register(proc.stderr, selectors.EVENT_READ, 'stderr')
            count = 0
            while ready.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    result['timedOut'] = True
                    break
                for key, _ in ready.select(remaining):
                    data = os.read(key.fd, 16384)
                    if not data:
                        ready.unregister(key.fileobj)
                        continue
                    streams[key.data].extend(data[:max(0, OUTPUT_LIMIT - count)])
                    count += len(data)
                    if count > OUTPUT_LIMIT:
                        result['outputLimitExceeded'] = True
                        break
                if result['outputLimitExceeded']:
                    break
            if not result['timedOut'] and not result['outputLimitExceeded']:
                proc.wait(timeout=max(0.001, deadline - time.monotonic()))
                result['exitedBeforeCleanup'] = True
        except subprocess.TimeoutExpired:
            result['timedOut'] = True
        except OSError as error:
            result['processError'] = str(error)
        finally:
            if proc is not None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    code = proc.wait(timeout=2)
                    result.update(nativeExit=code if code >= 0 else None, signal=-code if code < 0 else None)
                except subprocess.TimeoutExpired:
                    result['processError'] = 'Child did not terminate after process-group SIGKILL'
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    try:
                        stream.close()
                    except BrokenPipeError:
                        pass
    result['elapsedSeconds'] = round(time.monotonic() - started, 3)
    return result, {name: bytes(value) for name, value in streams.items()}


def invoke(cli, output, env, peer, label, args, task, answer, expected='rejection', stdin='', legacy=None, prior=None):
    context = {'id': label, 'task': task, 'answer': answer, 'reply': expected in ('text', 'json'), 'prior': prior}
    peer.current = context
    result, captured = child([str(cli), *args], stdin, env, output / 'workspace')
    peer.current = None
    observed = {'id': label, 'argv': args, 'stdinTask': bool(stdin), 'pty': False, **result}
    text = {}
    for stream, raw in captured.items():
        value = raw.decode('utf-8', errors='replace').replace(peer.key, '[synthetic-key]')
        path = output / (label + '.' + stream + '.txt')
        path.write_text(value)
        observed[stream] = {'path': path.name, 'bytes': len(raw),
                            'retainedSha256': hashlib.sha256(value.encode()).hexdigest()}
        text[stream] = ANSI.sub('', value)
    requests = [r for r in peer.requests if r['case'] == label]
    complete = (result['nativeExit'] is not None and result['signal'] is None
                and not any(result[k] for k in ('timedOut', 'outputLimitExceeded', 'processError')))
    checks = {'completed': complete, 'requestCount': len(requests) == (1 if context['reply'] else 0)}
    observed['modelRequests'] = len(requests)
    if context['reply']:
        checks.update(exit=result['nativeExit'] == 0,
                      requestVerified=len(requests) == 1 and requests[0]['valid'] and requests[0]['sseSent'])
        if expected == 'text':
            checks['finalText'] = captured['stdout'].decode('utf-8', errors='replace').strip() == answer
        else:
            checks['nativeJsonFinal'] = False
            try:
                frames = [json.loads(line) for line in captured['stdout'].decode('utf-8').splitlines() if line.strip()]
                require(all(isinstance(f, dict) and isinstance(f.get('type'), str) for f in frames),
                        'Expected native JSON event objects')
                final = [f for f in frames if f['type'] == 'final']
                observed['eventTypes'] = [f['type'] for f in frames]
                observed['finalReasons'] = [f.get('reason', {}).get('kind')
                                            if isinstance(f.get('reason'), dict) else None for f in final]
                checks['nativeJsonFinal'] = (len(final) == 1 and final[0].get('text') == answer
                                             and observed['finalReasons'] == ['completed'])
            except (ValueError, UnicodeError) as error:
                observed['decodeError'] = str(error)
    else:
        checks['nonzeroExit'] = result['nativeExit'] is not None and result['nativeExit'] > 0
        if legacy:
            matches = {s: any(legacy in line and re.search(r'unknown option|unrecognized|unsupported|unexpected argument', line, re.I)
                              for line in value.splitlines()) for s, value in text.items()}
            observed['origin'] = 'Retired Gemini CLI flag; not a native DSH equivalence claim'
        else:
            matches = {s: bool(re.search(DIAGNOSES[label], value)) for s, value in text.items()}
        observed['diagnosticStreams'] = [s for s, matched in matches.items() if matched]
        checks['namedDiagnostic'] = any(matches.values())
    observed['nativeDiagnostics'] = [
        {'stream': stream, 'line': line[:450]}
        for stream, value in text.items() for line in value.splitlines()
        if re.search(r'error:|dsh:|gxde-aios-cli:|unknown option|task is required|does not exist|tty|terminal', line, re.I)
    ][:10]
    observed.update(checks=checks, passed=all(checks.values()))
    return observed


def check_resume(output, home, run, report):
    """Use the installed one-shot CLI, not a live Agent, for every invocation."""
    snapshots = report['snapshots'] = []

    def request(label, options, expected):
        case = run(label, ['--json', *options], expected, prior=previous)
        require(case['passed'] and case.get('exitedBeforeCleanup'), label + ': native process did not finish cleanly')
        return [json.loads(line) for line in (output / case['stdout']['path']).read_text().splitlines() if line]

    def history():
        logs = list((home / 'sessions').glob('*/*/session.v4.jsonl'))
        require(len(logs) == 1 and logs[0].parent.name == session_id, 'Unexpected session or replacement history')
        return logs[0].read_bytes()

    session_id, previous, prefix = None, None, b''
    for turn, label in enumerate(('native-create', 'native-resume'), 1):
        frames = request(label, ['--session-id', session_id] if session_id else [], 'json')
        case = report['cases'][-1]
        task, answer = case['argv'][-1], frames[-1]['text']
        require(frames[0]['type'] == 'session' and frames[-1]['type'] == 'final', 'Missing JSON run boundaries')
        if session_id is None:
            session_id = frames[0]['sessionId']
            require(re.fullmatch(r'session-[a-zA-Z0-9-]+', session_id), 'Invalid session identity')
            report['sessionId'] = session_id
        require(frames[0]['sessionId'] == frames[-1]['sessionId'] == session_id, 'CLI changed session')
        require([f['type'] for f in frames] == ['session', 'status', 'status', 'text', 'status', 'status', 'final']
                and frames[3]['text'] == answer, 'Unexpected or replayed JSON output')
        phases = [f for f in frames if f['type'] == 'status']
        require([f['phase'] for f in phases] == ['turn_start', 'step_start', 'step_end', 'turn_end']
                and all(f['turn'] == turn for f in phases) and phases[-1]['reason']['kind'] == 'completed',
                'Expected only this completed turn on stdout')

        raw = history()
        require(raw.startswith(prefix), 'Cold open rewrote the first run')
        header, *events = [json.loads(line) for line in raw.splitlines()]
        require(header['id'] == session_id and header['cwd'] == str(output / 'workspace'), 'Wrong history owner')
        require(all(e['seq'] == i for i, e in enumerate(events)), 'Broken event sequence')
        added = events[snapshots[-1]['events']:] if snapshots else events
        users = [e for e in added if e['type'] == 'user/message' and e['data']['source']['kind'] == 'user']
        replies = [e for e in added if e['type'] == 'assistant/message']
        starts = [e for e in added if e['type'] == 'turn/start']
        ends = [e for e in added if e['type'] == 'turn/end']
        require(len(starts) == len(users) == len(replies) == len(ends) == 1, 'Unexpected durable replay')
        require(starts[0]['data']['turn'] == replies[0]['data']['turn'] == ends[0]['data']['turn'] == turn
                and ends[0]['data']['reason']['kind'] == 'completed'
                and starts[0]['seq'] < users[0]['seq'] < replies[0]['seq'] < ends[0]['seq'], 'Wrong turn order')
        require(text_blocks(users[0]['data']['content']) == [task]
                and text_blocks(replies[0]['data']['message']['content']) == [answer], 'History differs from the CLI')
        snapshots.append({'turn': turn, 'bytes': len(raw), 'events': len(events), 'sha256': hashlib.sha256(raw).hexdigest(),
                          'previousBytesRetained': len(prefix), 'userSeq': users[0]['seq'], 'replySeq': replies[0]['seq']})
        previous, prefix = (task, answer), raw

    # A stale ID must not start another session or fall back to the last successful one.
    frames = request('native-unknown-session', ['--session-id', 'session-owned-nonexistent'], 'rejection')
    require(report['cases'][-1]['nativeExit'] == 1 and len(frames) == 1 and frames[0]['type'] == 'error'
            and re.search(DIAGNOSES['native-unknown-session'], frames[0]['message']), 'Missing JSON rejection')
    after = history()
    require(after == prefix, 'Unknown session changed existing history')
    require(len({case['pid'] for case in report['cases']}) == 3, 'Expected distinct CLI processes')
    report['afterRejectionSha256'] = hashlib.sha256(after).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cli', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--resume-only', action='store_true', help='Run only cold continuation and JSON rejection')
    args = parser.parse_args()
    if not args.cli.is_absolute() or not args.output.is_absolute():
        parser.error('--cli and --output must be absolute paths')
    os.umask(0o077)
    key = secrets.token_hex(24)
    report = {'row': 'F113', 'status': 'FAIL', 'cli': str(args.cli), 'cases': [],
              'scope': 'Installed native headless replies and explicit pipe-mode rejections; controlled loopback SSE only'}
    if args.resume_only:
        report['scope'] = 'Installed headless JSON cold continuation and unknown session; controlled loopback SSE only'
    peer, thread, created = None, None, False
    try:
        report['boundary'] = boundary()
        require(args.cli.is_file() and os.access(args.cli, os.X_OK), '--cli must be an installed executable')
        args.output.mkdir(mode=0o700)
        created = True
        home = args.output / 'home'
        home.mkdir(mode=0o700)
        (args.output / 'workspace').mkdir(mode=0o700)
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(home),
               'GXDE_AI_CORE_HOME': str(home), 'TERM': os.environ.get('TERM', 'xterm-256color'),
               'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'COLUMNS': '80', 'LINES': '24',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
               'CHOKIDAR_USEPOLLING': 'true', 'F113_OWNED_LOCAL_KEY': key}
        for name, folder in [('DSH_HOME', 'dsh'), ('DSH_AGENTS_HOME', 'agents'),
                             ('XDG_CONFIG_HOME', 'config'), ('XDG_CACHE_HOME', 'cache'),
                             ('XDG_DATA_HOME', 'data'), ('XDG_STATE_HOME', 'state'),
                             ('XDG_RUNTIME_DIR', 'runtime'), ('TMPDIR', 'tmp')]:
            path = home / folder
            path.mkdir(mode=0o700)
            env[name] = str(path)
        peer = Peer(key)
        thread = threading.Thread(target=peer.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        thread.start()
        disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
                    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry',
                    'product-analytics', 'workspace-changes', 'tool-working-directory', 'directory-picker',
                    'open-in-app', 'preset-minimal', 'preset-ptc', 'preset-cordis']
        patch = args.output / 'route.json'
        patch.write_text(json.dumps([
            *({'id': name, 'disabled': True} for name in disabled),
            {'id': 'llm-pi-ai', 'config': {'providers': {'owned-paper': {
                'api': 'openai-completions', 'apiKeyEnv': 'F113_OWNED_LOCAL_KEY',
                'baseURL': f'http://127.0.0.1:{peer.server_port}/v1',
                'models': [{'id': MODEL, 'name': 'Owned paper receipt', 'input': ['text'],
                            'contextWindow': 32768, 'maxTokens': 64}],
                'timeoutMs': 4000, 'retryPolicy': {'mode': 'normal', 'maxRetries': 0},
            }}}},
            {'id': 'agent-default-model', 'config': {'provider': 'owned-paper', 'model': MODEL}},
            {'id': 'session-persistence-jsonl', 'config': {'root': str(home / 'sessions'), 'compression': 'none'}},
        ], indent=2) + '\n')
        base = ['headless', '--patch', str(patch)]
        nonce = secrets.token_hex(8)

        def run(label, extra=(), expected='rejection', stdin=False, legacy=None, tui=False, prior=None):
            task = f'Read no files, use no tools, and return the owned paper receipt for {label}-{nonce}.'
            answer = f'Owned paper receipt {label}-{nonce}: three blue squares.'
            argv = ['tui', '--patch', str(patch)] if tui else base.copy()
            argv += list(extra)
            if legacy:
                argv += [legacy]
                if legacy in ('--prompt', '--prompt-interactive'):
                    argv += [task]
                elif legacy in ('--output-format', '--resume'):
                    argv += ['json' if legacy == '--output-format' else 'session-owned-nonexistent', task]
                else:
                    argv += [task]
            elif label != 'headless-missing-task' and not stdin:
                argv += [task]
            observed = invoke(args.cli, args.output, env, peer, label, argv, task, answer,
                              expected, task if stdin else '', legacy, prior)
            report['cases'].append(observed)
            return observed

        if args.resume_only:
            check_resume(args.output, home, run, report)
        else:
            run('native-positional', expected='text')
            run('native-stdin', expected='text', stdin=True)
            run('native-json', extra=['--json'], expected='json')
            run('headless-missing-task')
            run('native-unknown-session', extra=['--session-id', 'session-owned-nonexistent'])
            run('native-invalid-policy', extra=['--approval-policy', 'owned-invalid-policy'])
            for flag in ('--prompt', '--prompt-interactive', '--output-format', '--resume', '--experimental-acp'):
                run('legacy-' + flag[2:], legacy=flag)
            run('tui-non-pty', tui=True)
    except Exception as error:
        report['infrastructureError'] = f'{type(error).__name__}: {error}'
    finally:
        if peer is not None:
            if thread is not None and thread.is_alive():
                peer.shutdown()
                thread.join(timeout=5)
            peer.server_close()
            report['requests'] = peer.requests
    requests = report.get('requests', [])
    expected_requests = (['native-create', 'native-resume'] if args.resume_only else
                         ['native-positional', 'native-stdin', 'native-json'])
    report['checks'] = {
        'allCases': len(report['cases']) == (3 if args.resume_only else 12) and all(case['passed'] for case in report['cases']),
        ('onlyNewRequests' if args.resume_only else 'onlyThreeExpectedRequests'):
            [r['case'] for r in requests] == expected_requests,
        'allRequestsVerified': all(r['valid'] and r['sseSent'] and not r['errors'] for r in requests),
        'noInfrastructureError': 'infrastructureError' not in report,
    }
    if all(report['checks'].values()):
        report['status'] = 'PASS'
    encoded = json.dumps(report, ensure_ascii=False, indent=2).replace(key, '[synthetic-key]') + '\n'
    if created:
        (args.output / 'observation.json').write_text(encoded)
    sys.stdout.write(encoded)
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
