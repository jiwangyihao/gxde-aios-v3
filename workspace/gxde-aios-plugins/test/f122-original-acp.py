#!/usr/bin/env python3
"""Replay the unmodified historical Java ACP client against a pinned released DSH.

Requires separately obtained source/JDK/Jackson artifacts and an installed Host.
All Java compilation and runtime writes go into a new private output directory.
Run only inside the authorized headless executor's existing isolated slot.
This driver neither creates a namespace nor falls back to running unconfined.
No Gradle plugins, scripted agent, model server, mobile UI, or provider account
are installed or synthesized. This is one ACP implementation, not two hosts.
"""
import argparse
import fcntl
import re
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import socket
import stat
import struct
import subprocess
import threading
import time


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def existing_slot(output):
    # W9 captures these three links OUTSIDE bwrap, before --unshare-all. A
    # marker alone is not network isolation: inspect the current kernel view too.
    namespaces = {}
    for kind in ('net', 'pid', 'mnt'):
        outer = os.environ.get('W9_OUTER_' + kind.upper(), '')
        current = os.readlink('/proc/self/ns/' + kind)
        require(re.fullmatch(fr'{kind}:\[[1-9][0-9]*\]', outer) and current != outer,
                f'missing or unchanged outer {kind} namespace')
        require(current == os.readlink('/proc/1/ns/' + kind), f'{kind} does not match slot init')
        namespaces[kind] = {'outer': outer, 'current': current}

    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    require(os.geteuid() != 0 and status['NoNewPrivs'].strip() == '1' and
            all(int(status[k], 16) == 0 for k in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb')),
            'non-root, no-new-privileges and dropped capabilities required')
    require([name for _, name in socket.if_nameindex()] == ['lo'], 'non-loopback network interface')
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        # SIOCGIFFLAGS / IFF_LOOPBACK: the name alone is not proof of the link type.
        info = fcntl.ioctl(probe, 0x8913, struct.pack('16s24x', b'lo'))
        require(struct.unpack_from('H', info, 16)[0] & 0x8, 'lo is not a kernel loopback link')
    v4 = Path('/proc/self/net/route').read_text().splitlines()
    require(v4 and v4[0].split()[:3] == ['Iface', 'Destination', 'Gateway'], 'unknown IPv4 route table')
    for line in v4[1:]:
        row = line.split()
        require(len(row) >= 8 and row[0] == 'lo' and int(row[2], 16) == 0 and
                struct.pack('=I', int(row[1], 16))[0] == 127 and struct.pack('=I', int(row[7], 16))[0] == 255,
                'IPv4 route is not confined to loopback')
    v6 = Path('/proc/self/net/ipv6_route').read_text().splitlines()
    for line in v6:
        row = line.split()
        # Linux can retain an unreachable ::/0 (RTF_REJECT) even in an empty netns.
        require(len(row) == 10 and row[-1] == 'lo' and int(row[4], 16) == 0 and
                (int(row[8], 16) & 0x200 or (int(row[0], 16), int(row[1], 16)) == (1, 128)),
                'IPv6 route is not confined to loopback')

    require(not any(os.isatty(fd) for fd in (0, 1, 2)), 'headless stdio required')
    inherited = ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY',
                 'SSH_AUTH_SOCK', 'OPENAI_API_KEY', 'DEEPSEEK_API_KEY')
    require(not any(os.environ.get(k) for k in inherited) and
            not any(v for k, v in os.environ.items() if k.lower().endswith('_proxy')),
            'inherited desktop, credential or proxy environment')
    home = Path(os.environ['HOME'])
    require(home.is_absolute() and home == home.resolve(strict=True) == Path.cwd(), 'HOME must be the private cwd')
    require(output.is_absolute() and output == output.resolve() and not os.path.lexists(output) and
            output.parent in (home, home.parent), 'output must be a new child of HOME or its private run directory')
    for directory in {home, output.parent}:
        st = directory.stat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700,
                'HOME and output parent must be owned private directories (0700)')
    require(not any(home.iterdir()), 'outer HOME must start empty')
    return {'executor': 'existing W9 headless slot', 'namespaces': namespaces,
            'interfaces': ['lo'], 'ipv4Routes': len(v4) - 1, 'ipv6Routes': len(v6),
            'noExternalRoutes': True, 'noNewPrivileges': True, 'capabilities': 0,
            'uid': os.geteuid(), 'outerHome': str(home), 'tty': False}


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def verify(root, files):
    for name, expected in files.items():
        actual = sha(root / name)
        if actual != expected:
            raise ValueError(f'Pinned input mismatch: {name}: {actual}')


def frames(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run_case(label, root, java, classpath, host):
    prompt = label == 'native-prompt-error'
    case = root / label
    case.mkdir(mode=0o700)
    home = case / 'home'
    home.mkdir(mode=0o700)
    for name in ('dsh', 'agents', 'config', 'cache', 'data', 'runtime', 'tmp', 'workspace'):
        (home / name).mkdir(mode=0o700)
    workspace = home / 'workspace'
    disabled = [
        'llm-deepseek', 'llm-deepseek-account', 'session-title-llm',
        'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http',
        'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
        'workspace-changes',
    ]
    patch = case / 'acp.patch.json'
    save(patch, [
        *({'id': name, 'disabled': True} for name in disabled),
        {'id': 'llm-pi-ai', 'config': {'providers': {'owned-offline': {
            'api': 'openai-completions', 'apiKeyEnv': 'F122_OWNED_LOCAL_KEY',
            'baseURL': 'http://127.0.0.1:43123/v1',
            'models': [{'id': 'offline-observation', 'name': 'Owned offline observation',
                        'input': ['text'], 'contextWindow': 32768, 'maxTokens': 64}],
            'timeoutMs': 2000, 'retryPolicy': {'mode': 'normal', 'maxRetries': 0},
        }}}},
        {'id': 'acp', 'config': {'provider': 'owned-offline', 'model': 'offline-observation'}},
        {'id': 'agent-default-model',
         'config': {'provider': 'owned-offline', 'model': 'offline-observation'}},
        {'id': 'session-persistence-jsonl',
         'config': {'root': str(home / 'sessions'), 'compression': 'none'}},
    ])
    # The old client appends --acp. Only translate that CLI spelling, and record
    # bytes with tee. Neither Java nor ACP messages/responses are modified.
    launcher = case / 'agent-command.sh'
    launcher.write_text('''#!/bin/bash
set -euo pipefail
[[ "$#" == 1 && "$1" == --acp ]] || exit 64
tee "$ACP_REQUESTS" | "$DSH_NODE" "$DSH_CLI" acp --patch "$DSH_PATCH" | tee "$ACP_RESPONSES"
''')
    launcher.chmod(0o700)
    env = {
        'HOME': str(home), 'DSH_HOME': str(home / 'dsh'),
        'DSH_AGENTS_HOME': str(home / 'agents'), 'GXDE_AI_CORE_HOME': str(home),
        'PATH': f'{java.parent}:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
        'XDG_CONFIG_HOME': str(home / 'config'), 'XDG_CACHE_HOME': str(home / 'cache'),
        'XDG_DATA_HOME': str(home / 'data'), 'XDG_RUNTIME_DIR': str(home / 'runtime'),
        'TMPDIR': str(home / 'tmp'), 'DSH_TELEMETRY_DISABLED': '1',
        'OTEL_SDK_DISABLED': 'true', 'CHOKIDAR_USEPOLLING': 'true',
        'F122_OWNED_LOCAL_KEY': 'owned-synthetic-not-an-account',
        'DSH_NODE': str(host / 'node_modules/node/bin/node'),
        'DSH_CLI': str(host / 'node_modules/@deepseek-ai/dsh/lib/bin.js'),
        'DSH_PATCH': str(patch), 'ACP_REQUESTS': str(case / 'client-to-host.jsonl'),
        'ACP_RESPONSES': str(case / 'host-to-client.jsonl'),
    }
    argv = [str(java), f'-Duser.home={home}',
            f'-Djava.io.tmpdir={home / "tmp"}', '-cp', classpath, 'top.gxde.ai.core.Main',
            '--agent', str(launcher), '--cwd', str(workspace),
            '--session-file', str(case / 'session-id.txt'),
            '--isolated-home', '--no-fs', '--deny-permissions']
    if prompt:
        argv += ['--prompt', 'F122 original caller offline error observation. Do not execute tools.']
    save(case / 'invocation.json', {'argv': argv, 'env': env, 'cwd': str(workspace),
                                   'timeoutSeconds': 25, 'isolationEvidence': '../isolation.json', 'transport': 'stdio'})
    started = time.monotonic()
    result = {'case': label, 'nativeProcessExit': None, 'timedOut': False,
              'sessionId': None, 'commands': [], 'error': None}
    output = queue.Queue()
    with (case / 'stderr.txt').open('w') as stderr, (case / 'stdout.txt').open('w') as stdout:
        proc = subprocess.Popen(argv, cwd=workspace, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=stderr, text=True,
                                start_new_session=True)

        def collect():
            for line in proc.stdout:
                stdout.write(line)
                stdout.flush()
                output.put(line)
            output.put(None)

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        try:
            if not prompt:
                while True:
                    line = output.get(timeout=max(0.01, 20 - (time.monotonic() - started)))
                    if line is None:
                        raise RuntimeError('Original Java caller exited before its REPL')
                    if line.startswith('New session: '):
                        result['sessionId'] = line.removeprefix('New session: ').strip()
                    if line.startswith('Type a message to prompt,'):
                        if not result['sessionId']:
                            raise RuntimeError('Original Java caller did not create a session')
                        break
                commands = []
                if label == 'legacy-methods':
                    commands += ['/session', '/mode owned-legacy-mode', '/model owned-legacy-model',
                                 '/providers', '/provider-current', f'/load {result["sessionId"]}']
                commands.append('/quit')
                result['commands'] = commands
                proc.stdin.write('\n'.join(commands) + '\n')
                proc.stdin.flush()
            proc.stdin.close()
            result['nativeProcessExit'] = proc.wait(timeout=max(0.01, 25 - (time.monotonic() - started)))
        except (queue.Empty, subprocess.TimeoutExpired):
            result['timedOut'] = True
            result['error'] = 'Owned caller exceeded its finite deadline'
        except (RuntimeError, BrokenPipeError) as error:
            result['error'] = str(error)
        finally:
            # The original caller terminates its child. Reap any tee/Host still
            # holding a pipe in this runner-owned process group, never another job.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2)
            reader.join(timeout=2)
            if reader.is_alive():
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                reader.join(timeout=2)
            result['nativeProcessExit'] = proc.returncode
    result['elapsedSeconds'] = round(time.monotonic() - started, 3)
    requests_path = case / 'client-to-host.jsonl'
    responses_path = case / 'host-to-client.jsonl'
    requests = frames(requests_path) if requests_path.exists() else []
    responses = frames(responses_path) if responses_path.exists() else []
    by_id = {frame['id']: frame for frame in responses if 'id' in frame and 'method' not in frame}
    result['exchanges'] = [{'request': request, 'response': by_id.get(request.get('id'))}
                           for request in requests if 'id' in request]
    result['notifications'] = [frame for frame in responses if 'method' in frame]
    result['evidenceSha256'] = {str(path.relative_to(case)): sha(path)
                               for path in sorted(case.iterdir()) if path.is_file()}
    save(case / 'observations.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source-root', 'jdk', 'dependencies', 'host', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--case', choices=('handshake', 'legacy-methods', 'native-prompt-error'),
                        help='Run only this case; handshake does not send a prompt. Default: both legacy and prompt cases.')
    args = parser.parse_args()
    try:
        isolation = existing_slot(args.output)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(2, f'F122 isolation refused: {error}\n')
    os.umask(0o077)
    pins_path = Path(__file__).with_suffix('.pins.json')
    pins = json.loads(pins_path.read_text())
    source, jdk, dependencies, host, root = [p.resolve() for p in (
        args.source_root, args.jdk, args.dependencies, args.host, args.output)]
    verify(source, pins['source']['files'])
    verify(jdk, pins['jdk']['files'])
    verify(dependencies, {item['file']: item['sha256'] for item in pins['dependencies']})
    verify(host, pins['host']['files'])
    root.mkdir(mode=0o700)
    save(root / 'isolation.json', isolation)
    copied = root / 'source'
    for name in pins['source']['files']:
        target = copied / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
    classes = root / 'classes'
    classes.mkdir()
    compile_home = root / 'compile-home'
    compile_home.mkdir(mode=0o700)
    classpath = os.pathsep.join(str(dependencies / item['file']) for item in pins['dependencies'])
    argv = [str(jdk / 'bin/javac'), '-proc:none', '-encoding', 'UTF-8',
            '-cp', classpath, '-d', str(classes),
            *(str(path) for path in sorted(copied.rglob('*.java')))]
    compiled = subprocess.run(argv, cwd=copied, env={
        'HOME': str(compile_home), 'TMPDIR': str(compile_home),
        'PATH': f'{jdk / "bin"}:/usr/bin:/bin', 'LANG': 'C.UTF-8',
    }, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    (root / 'javac.stdout').write_bytes(compiled.stdout)
    (root / 'javac.stderr').write_bytes(compiled.stderr)
    save(root / 'build.json', {'argv': argv, 'exit': compiled.returncode,
                             'scope': 'Only original five main Java sources; no Gradle/full build or test agents',
                             'classes': {str(p.relative_to(classes)): sha(p) for p in sorted(classes.rglob('*.class'))}})
    if compiled.returncode:
        raise RuntimeError(f'Original Java compilation failed; see {root / "javac.stderr"}')
    classpath = os.pathsep.join([str(classes), classpath])
    cases = []
    for label in ([args.case] if args.case else ['legacy-methods', 'native-prompt-error']):
        if label == 'native-prompt-error':
            # Reserve, but never listen on, the owned offline route. If already
            # occupied, fail before the caller can send anything to a responder.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
                reserved.bind(('127.0.0.1', 43123))
                cases.append(run_case(label, root, jdk / 'bin/java', classpath, host))
        else:
            cases.append(run_case(label, root, jdk / 'bin/java', classpath, host))
    checks = []
    for case in cases:
        calls = {item['request']['method']: item for item in case['exchanges']}
        init = (calls.get('initialize', {}).get('response') or {}).get('result', {})
        new = (calls.get('session/new', {}).get('response') or {}).get('result', {})
        checks += [
            {'name': case['case'] + ':original-client-initialize', 'ok':
             calls.get('initialize', {}).get('request', {}).get('params', {}).get('clientInfo', {}).get('name')
             == 'acp-json-rpc-client' and
             init.get('protocolVersion') == 1 and init.get('agentInfo', {}).get('name') == 'deepseek-harness-acp'},
            {'name': case['case'] + ':native-session-new', 'ok': bool(new.get('sessionId'))},
            {'name': case['case'] + ':bounded-exit', 'ok': not case['timedOut'] and case['error'] is None},
            {'name': case['case'] + ':java-exit', 'ok':
             case['nativeProcessExit'] == (1 if case['case'] == 'native-prompt-error' else 0)},
        ]
        if case['case'] == 'handshake':
            checks.append({'name': 'handshake:correlated-stdio-only', 'ok':
                           [x['request']['method'] for x in case['exchanges']] == ['initialize', 'session/new']
                           and all(x['response'] and x['response'].get('jsonrpc') == '2.0'
                                   and x['response'].get('id') == x['request']['id'] for x in case['exchanges'])
                           and case['sessionId'] == new.get('sessionId')})
        elif case['case'] == 'legacy-methods':
            session_methods = ('session/load', 'session/set_mode', 'gxde-ai-core/session/setModel')
            for method in (*session_methods, 'gxde-ai-core/auth/providers/list',
                           'gxde-ai-core/auth/providers/current'):
                exchange = calls.get(method, {})
                response = exchange.get('response') or {}
                same_session = (method not in session_methods or
                                exchange.get('request', {}).get('params', {}).get('sessionId') == new.get('sessionId'))
                checks.append({'name': method + ':explicit-native-unsupported', 'ok':
                               same_session and response.get('error', {}).get('code') == -32601})
        elif case['case'] == 'native-prompt-error':
            exchange = calls.get('session/prompt', {})
            error = (exchange.get('response') or {}).get('error', {})
            checks.append({'name': 'original-prompt:correlated-native-transport-error', 'ok':
                           exchange.get('request', {}).get('params', {}).get('sessionId') == new.get('sessionId')
                           and error.get('code') == -32603
                           and 'Connection error.' in error.get('message', '')
                           and re.search(r'\bconnect (?:ENETUNREACH|ECONNREFUSED) 127\.0\.0\.1:43123\b',
                                         error.get('message', '')) is not None})
    receipt = {'schema': 'gxde.f122.original-acp-replay.v2', 'row': 'F122', 'isolation': isolation,
               'wholeRow': False, 'independentNativeHostsExecuted': 0,
               'scope': 'Original historical Java caller against one released official DSH ACP implementation',
               'pinsSha256': sha(pins_path), 'runnerSha256': sha(Path(__file__)),
               'inputs': pins, 'cases': cases, 'checks': checks,
               'narrowScopeObserved': all(item['ok'] for item in checks),
               'limits': pins['limits'] + [
                   'No permission, tool execution, model answer, restore, transcript replay or two-host compatibility is claimed.',
                   'The intentionally offline model route has no listener; errors are produced by the real released Host.',
                   'CLI --quit/exit zero is not proof unsupported methods succeeded. Inspect correlated ACP errors.',
               ]}
    save(root / 'receipt.json', receipt)
    print(json.dumps({'receipt': str(root / 'receipt.json'), 'checks': checks}, indent=2))
    return 0 if receipt['narrowScopeObserved'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
