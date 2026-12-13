#!/usr/bin/env python3
"""F113: same invalid argv on a private PTY and the installed pipe consumer."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import threading


# Run only inside f113-installed.sh's clean mount, process and loopback namespaces.
head = runpy.run_path('/f113-headless.py')
terminal = runpy.run_path('/f113-pty.py')
require = head['require']
CLI = Path('/opt/aios/bin/gxde-aios-cli')
OUT = Path('/private/result')
WORK = OUT / 'workspace'
HISTORY = OUT / 'sessions'
ACTIVITY = OUT / 'activity.jsonl'
TASK = 'Return the local paper receipt without tools.'
ANSWER = 'Only the explicit stdin control should arrive.'

# (name, shared arguments, headless diagnostic, JSON error expected). TUI
# accepts only leading --patch pairs and text; it must name the first bad flag.
CASES = [
    ('missing-patch', ['--patch'], r'--patch.*argument missing', False),
    ('duplicate-profile', ['--profile', 'headless', TASK], r'--profile.*select a profile only once', False),
    ('conflicting-dumps', ['--dump-config', '--dump-config-schema'], r'--dump-config.*mutually exclusive', False),
    ('default-with-patch', ['--dump-default-config'], r'--dump-default-config.*no --patch', False),
    ('mixed-stdin', ['-', TASK], r'\x60-\x60 must be the only task argument', False),
    ('relative-directory', ['--add-dir', './notes', TASK], r'--add-dir requires an absolute directory', False),
    ('blank-session', ['--session-id', ' ', TASK], r'--session-id requires a non-empty session id', False),
    ('unknown-preset', ['--permission-mode', 'workspace-writes', TASK], r'unknown preset "workspace-writes"', False),
    ('json-missing-id', ['--json', '--session-id'], r'--session-id.*argument missing', True),
    ('json-empty-preset', ['--json', '--permission-mode', '', TASK], r'--permission-mode requires a non-empty preset', True),
]


def activity():
    return [json.loads(line) for line in ACTIVITY.read_text().splitlines()] if ACTIVITY.exists() else []


def logs():
    return sorted(Path('/private').rglob('session.v*.jsonl*'))


def interactive(case, env):
    term = terminal['Terminal'](CLI, case['argv'], env, WORK, OUT, case)
    case['pid'] = term.pid
    try:
        code = term.exit(timeout=10, answer_queries=False)
    finally:
        term.close()
    raw = (term.dir / 'stdout.raw').read_bytes()
    require(term.input_count == 0 and b'\x1b[?1049h' not in raw and not case.get('forced_cleanup'),
            'Rejected option entered the renderer or required teardown')
    return code, head['ANSI'].sub('', raw.decode()).strip()


def pipe(case, env, as_json):
    result, streams = head['child']([str(CLI), *case['argv']], TASK, env, WORK)
    case['process'] = result
    case['pid'] = result['pid']
    require(result.get('exitedBeforeCleanup') and not result['signal'] and not result['processError'],
            'No normal native exit')
    text = {}
    for channel, data in streams.items():
        value = data.decode().replace(env['F113_OWNED_LOCAL_KEY'], '[synthetic-key]')
        (OUT / (case['name'] + '.' + channel)).write_text(value)
        text[channel] = head['ANSI'].sub('', value).strip()
    if as_json:
        lines = [json.loads(line) for line in text['stdout'].splitlines()]
        require(len(lines) == 1 and lines[0]['type'] == 'error', 'Expected exactly one JSON error and no session')
        return result['nativeExit'], lines[0]['message']
    require(not text['stdout'], 'Unexpected stdout on a rejected text invocation')
    return result['nativeExit'], text['stderr']


def probe(mode, env, peer, base, report):
    for label, argv, expected, as_json in CASES:
        name = mode + '-' + label
        case = {'name': name, 'argv': [mode, *base, *argv], 'pty': mode == 'tui'}
        report['cases'].append(case)
        peer.current = {'id': name, 'reply': False}
        offset = len(activity())
        if mode == 'tui':
            code, message = interactive(case, env)
            expected = (r'--patch needs a file path' if label == 'missing-patch' else
                        'unsupported tui option: ' + re.escape(argv[0]) + ';')
        else:
            code, message = pipe(case, env, as_json)
        events = activity()[offset:]
        case.update(exit=code, diagnostic=message[:500], events=events,
                    modelRequests=len(peer.requests), sessionLogs=len(logs()))
        require(code == 1 and re.search(expected, message), 'Missing specific nonzero refusal: ' + name)
        require(not peer.requests and not case['sessionLogs'] and all(
            row == {'event': 'mounted', 'pid': case['pid']} for row in events),
            'Rejection created a session, started inference or sent a request: ' + name)
        case['passed'] = True
    (OUT / (mode + '.json')).write_text(json.dumps(report['cases'][-len(CASES):], indent=2) + '\n')


def main():
    os.umask(0o077)
    report = {'scope': 'F113 isolated installed argument checks', 'boundary': head['boundary'](),
              'cases': [], 'status': 'FAIL'}
    require(Path.home() == Path('/private') and Path.cwd() == Path('/private/work'), 'Wrong private home')
    OUT.mkdir(); WORK.mkdir()
    require(not logs(), 'Expected a fresh private installation profile')
    key = secrets.token_hex(24)
    env = dict(os.environ, F113_OWNED_LOCAL_KEY=key, DSH_TUI_LANG='en', SHELL='/bin/sh',
               COLORTERM='truecolor', COLUMNS='100', LINES='32')
    peer = head['Peer'](key)
    thread = threading.Thread(target=peer.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    thread.start()
    try:
        route = OUT / 'route.json'
        disabled = ('session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
                    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry',
                    'product-analytics', 'workspace-changes')
        route.write_text(json.dumps([
            {'insert': [{'id': 'f113-argument-activity', 'name': '/f113-activity.mjs'}]},
            *({'id': name, 'disabled': True} for name in disabled),
            {'id': 'llm-pi-ai', 'config': {'providers': {'owned-paper': {
                'api': 'openai-completions', 'apiKeyEnv': 'F113_OWNED_LOCAL_KEY',
                'baseURL': f'http://127.0.0.1:{peer.server_port}/v1', 'models': [
                    {'id': head['MODEL'], 'input': ['text'], 'contextWindow': 32768, 'maxTokens': 64}],
                'timeoutMs': 4000, 'retryPolicy': {'mode': 'normal', 'maxRetries': 0}}}}},
            {'id': 'agent-default-model', 'config': {'provider': 'owned-paper', 'model': head['MODEL']}},
            {'id': 'session-persistence-jsonl', 'config': {'root': str(HISTORY), 'compression': 'none'}},
        ]))
        base = ['--patch', str(route)]
        for mode in ('tui', 'headless'):
            probe(mode, env, peer, base, report)
        # A real stdin task verifies the observer, persistence and the receiver on this same route.
        offset = len(activity())
        control = head['invoke'](CLI, OUT, env, peer, 'stdin-control', ['headless', *base, '--json', '-'],
                                 TASK, ANSWER, 'json', TASK)
        report['control'] = control
        events = activity()[offset:]
        control['activity'] = events
        require(control['passed'] and control['exitedBeforeCleanup'] and len(peer.requests) == 1
                and peer.requests[0]['case'] == 'stdin-control' and peer.requests[0]['taskMatched'],
                'The control did not reach the expected loopback exactly once')
        require(events == [{'event': event, 'pid': control['pid']} for event in ('mounted', 'session', 'stream')],
                'Passive observer did not see the control session and model call')
        log, = logs()
        require(log.is_relative_to(HISTORY), 'Unexpected session store')
        raw = log.read_bytes()
        header, *records = [json.loads(line) for line in raw.splitlines()]
        users = [r for r in records if r['type'] == 'user/message' and r['data']['source']['kind'] == 'user']
        require(len(users) == 1 and head['text_blocks'](users[0]['data']['content']) == [TASK]
                and header['id'] == log.parent.name, 'Unexpected user history')
        control['sessionSha256'] = hashlib.sha256(raw).hexdigest()
        report['status'] = 'PASS'
    finally:
        peer.current = None
        peer.shutdown(); thread.join(timeout=5); peer.server_close()
        report['requests'] = peer.requests
        (OUT / 'observation.json').write_text(json.dumps(report, indent=2).replace(key, '[synthetic-key]') + '\n')
    print('F113 installed argument checks:', report['status'])


if __name__ == '__main__':
    main()
