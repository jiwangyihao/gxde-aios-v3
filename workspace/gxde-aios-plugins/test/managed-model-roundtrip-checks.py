#!/usr/bin/env python3
"""Opt-in native Linux Host/CPU decoder roundtrip; run only in the prepared bwrap.

The current sibling console and guards are executed in place, never copied.
Only bounded facts leave the sandbox; native history and identities stay in tmpfs.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid


HOST = Path('/host')
NODE = HOST / 'node_modules/node/bin/node'
DECODER = '/decoder/llama-server'
MODEL = '/model/input.gguf'
DECODER_SHA = '363fdfd196495ba2f4fb7f5dbe8b0b647b74abcb8ed59880e342b9fe67ee7a3d'
MODEL_SHA = '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'
REF = 'GXDE_QA_LOCAL_MODEL_KEY'
PORT = 18765
ROOT = Path('/tmp/private-roundtrip')
RPC_METHODS = {
    'credentials/describe', 'credentials/set', 'credentials/unset',
    'agentPresets/list', 'session/create', 'session/state',
    'session/prompt', 'session/events', 'session/wait',
}
DISCOVERY_STAGES = {
    'model-matched', 'admission-count', 'model-not-advertised',
    'multiple-requests', 'http-refused', 'http-body-unconfirmed',
    'invalid-list-json', 'list-not-returned', 'no-admission-observed',
    'no-http-send-observed', 'no-http-response-observed',
}
DISCOVERY_REASONS = {
    'NO_DISCOVERY', 'INVALID_DISCOVERY', 'DISCOVERY_UNSUPPORTED',
    'DISCOVERY_FAILED', 'ABORTED', 'INVALID_CREDENTIAL',
    'decoder-origin-refused', 'decoder-connect-failed', 'decoder-route-refused',
    'decoder-guard-closed', 'decoder-socket-changed', 'decoder-peer-unproved',
    'decoder-owner-check-unavailable', 'decoder-not-original-process',
    'decoder-socket-table-unavailable', 'decoder-peer-not-original',
    'invalid-decoder-socket-table', 'ambiguous-decoder-socket',
}
DISCOVERY_COUNTS = (
    'admitted', 'refused', 'requests', 'sent', 'responses',
    'completed', 'transportErrors',
)


class Check(Exception):
    """Only locally declared, fixed failure codes cross the output boundary."""


def need(value, code):
    if not value:
        raise Check(code)


def count(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def text(parts):
    if isinstance(parts, str):
        return parts
    return ''.join(part['text'] for part in parts if part.get('type') == 'text')


def events_after(records, cursor):
    return [row['event'] for row in records
            if row['type'] == 'event' and row['event']['seq'] > cursor]


class Roundtrip:
    def __init__(self):
        self.report = {'scope': 'linux-host', 'ok': False, 'stage': 'isolation'}
        self.data = ROOT / 'host'
        self.decoder = self.host = self.decoder_thread = None
        self.identity = self.cookie = self.host_port = None
        self.issued = False
        self.console_tail = b''
        self.decoder_ready = threading.Event()
        self.decoder_reader_ok = True
        self.decoder_tasks = self.completion_200 = self.completion_other = 0

    def stage(self, name):
        self.report['stage'] = name

    def failed(self, code):
        self.report['ok'] = False
        self.report.setdefault('failure', code)

    def watch_decoder(self):
        try:
            while line := self.decoder.stdout.readline(65536):
                if b'listening on http://127.0.0.1:18765' in line:
                    self.decoder_ready.set()
                if b'slot print_timing:' in line and b'total time' in line:
                    self.decoder_tasks += 1
                if b'POST /v1/chat/completions ' in line:
                    status = re.search(rb'\s([1-5][0-9]{2})\s*$', line)
                    if status:
                        if status.group(1) == b'200':
                            self.completion_200 += 1
                        else:
                            self.completion_other += 1
                # Discard every raw line, including any prompt or generated text.
        except Exception:
            self.decoder_reader_ok = False

    def owned_process(self, process, image):
        need(process.poll() is None, 'child-exited-before-ready')
        proc = Path('/proc') / str(process.pid)
        need((proc / 'exe').resolve() == Path(image), 'child-image-mismatch')
        fields = (proc / 'stat').read_text().rsplit(') ', 1)[1].split()
        need(int(fields[1]) == os.getpid(), 'child-parent-mismatch')
        return fields[19]

    def first_console_message(self):
        # Wait for an actual complete console envelope, not a timed readiness guess.
        pending = bytearray()
        deadline = time.monotonic() + 45
        with selectors.DefaultSelector() as selector:
            selector.register(self.host.stdout, selectors.EVENT_READ)
            while b'\n' not in pending:
                remaining = deadline - time.monotonic()
                need(remaining > 0 and selector.select(remaining), 'console-ready-timeout')
                chunk = os.read(self.host.stdout.fileno(), 32769 - len(pending))
                need(chunk, 'console-output-ended')
                pending.extend(chunk)
                need(len(pending) <= 32768, 'console-output-limit')
        need(self.identity.encode() not in pending, 'console-identity-exposure')
        first, self.console_tail = bytes(pending).split(b'\n', 1)
        return json.loads(first)

    def discovery_facts(self, value):
        # Never forward arbitrary console strings, extra fields or error objects.
        fields = set(DISCOVERY_COUNTS) | {
            'stage', 'httpStatus', 'deadlineReached', 'modelCount',
            'expectedModelMatched', 'reason',
        }
        need(type(value) is dict and set(value) == fields, 'discovery-fields')
        need(value['stage'] in DISCOVERY_STAGES, 'discovery-stage')
        need(value['reason'] is None or value['reason'] in DISCOVERY_REASONS,
             'discovery-reason')
        need(all(count(value[key]) for key in DISCOVERY_COUNTS), 'discovery-counts')
        status = value['httpStatus']
        need(status is None or type(status) is int and 200 <= status <= 599,
             'discovery-http-status')
        need(status is None or value['responses'] == value['requests'] == 1,
             'discovery-status-without-headers')
        need(type(value['deadlineReached']) is bool
             and (value['modelCount'] is None or count(value['modelCount']))
             and (value['expectedModelMatched'] is None
                  or type(value['expectedModelMatched']) is bool), 'discovery-values')
        self.report['discovery'] = value

    def native(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.host_port, timeout=10)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            raw = response.read(2 * 1024 * 1024 + 1)
            need(len(raw) <= 2 * 1024 * 1024, 'native-reply-limit')
            return response.status, response.getheaders(), raw
        finally:
            connection.close()

    def rpc(self, method, args):
        need(method in RPC_METHODS, 'native-rpc-scope')
        request_id = str(uuid.uuid4())
        envelope = {'type': 'client-request', 'method': method,
                    'rpcId': request_id, 'payload': {'args': args}}
        status, _, raw = self.native('POST', '/api/' + method, json.dumps(envelope).encode(), {
            'Accept': 'application/json', 'Content-type': 'application/json',
            'Cookie': self.cookie,
        })
        if status != 200:
            self.report['failedNativeHttpStatus'] = status  # Received headers only.
            raise Check('native-http-refused')
        message = json.loads(raw)
        need(message['rpcId'] == request_id, 'native-rpc-mismatch')
        need(message.get('result', {}).get('ok') is True, 'native-operation-refused')
        return message['result'].get('value')

    def configured(self):
        return self.rpc('credentials/describe', {'refs': [REF]})[REF]['configured']

    def clear_identity(self):
        self.rpc('credentials/unset', {'ref': REF})
        self.report['credentialRemoved'] = self.configured() is False
        need(self.report['credentialRemoved'], 'native-unset-failed')
        self.issued = False

    def run(self):
        need(sys.platform == 'linux', 'linux-required')
        need(all(os.readlink('/proc/self/ns/' + name) != os.environ['OUTER_' + name.upper()]
                 for name in ('net', 'pid')), 'private-namespaces-required')
        interfaces = [line.split(':')[0].strip()
                      for line in Path('/proc/net/dev').read_text().splitlines() if ':' in line]
        need(interfaces == ['lo'], 'loopback-only-required')
        self.report.update(privateNamespaces=True, loopbackOnly=True)
        ROOT.mkdir(mode=0o700)
        base = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
                'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true'}
        for key, name in (
            ('HOME', 'home'), ('DSH_HOME', 'dsh'), ('DSH_AGENTS_HOME', 'agents'),
            ('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'),
            ('XDG_STATE_HOME', 'state'), ('XDG_CACHE_HOME', 'cache'),
            ('XDG_RUNTIME_DIR', 'run'), ('TMPDIR', 'tmp'),
        ):
            directory = ROOT / name
            directory.mkdir(mode=0o700)
            base[key] = str(directory)

        self.stage('read-only-inputs')
        manifest = json.loads((HOST / 'gxde-host-runtime.json').read_bytes())
        need(manifest['schemaVersion'] == 1 and manifest['platform'] == 'linux'
             and manifest['arch'] == 'x64' and manifest['node'] == 'node_modules/node/bin/node'
             and manifest['entry'] == 'scripts/start-host.mjs'
             and manifest['versions']['node'] == '24.12.0', 'installed-runtime-identity')
        need(digest(DECODER) == DECODER_SHA and digest(MODEL) == MODEL_SHA,
             'read-only-input-digest')
        self.report['pinnedDecoderAndModel'] = True
        # The established official overlay, with no inline key or custom headers.
        patch = ROOT / 'official.patch.json'
        patch.write_text(json.dumps([
            {'id': 'llm-pi-ai', 'config': {'providers': {'qa-local-cpu': {
                'api': 'openai-completions', 'baseURL': 'http://127.0.0.1:18765/v1',
                'apiKeyEnv': REF, 'models': [{'id': 'qa-qwen05', 'input': ['text'],
                                            'contextWindow': 8192, 'maxTokens': 128}],
                'retryPolicy': {'mode': 'normal', 'maxRetries': 0},
            }}}},
            {'id': 'agent-default-model', 'config': {'provider': 'qa-local-cpu',
                                                     'model': 'qa-qwen05'}},
            {'id': 'session-title-llm', 'disabled': True},
        ]))
        self.report.update(contextWindow=8192, maxOutputTokens=128)

        self.stage('decoder-readiness')
        self.identity = secrets.token_hex(32)
        self.decoder = subprocess.Popen([
            DECODER, '-m', MODEL, '--alias', 'qa-qwen05', '--host', '127.0.0.1',
            '--port', str(PORT), '-ngl', '0', '-t', '2', '-np', '1', '-c', '8192', '--no-warmup',
        ], env=dict(base, LD_LIBRARY_PATH='/decoder', LLAMA_API_KEY=self.identity),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.decoder_thread = threading.Thread(target=self.watch_decoder, daemon=True)
        self.decoder_thread.start()
        need(self.decoder_ready.wait(45), 'decoder-ready-timeout')
        creation = self.owned_process(self.decoder, DECODER)
        self.report.update(decoderReady=True, decoderOwned=True)
        descriptor = json.dumps({'version': 1, 'pid': self.decoder.pid, 'creation': creation,
                                 'image': DECODER, 'sha256': DECODER_SHA,
                                 'model': 'qa-qwen05', 'port': PORT}).encode()
        owner = ROOT / 'owner.json'
        owner.write_bytes(descriptor)

        self.stage('managed-discovery')
        console = Path(__file__).resolve().with_name('managed-host-console.mjs')
        self.host = subprocess.Popen([
            str(NODE), str(console), str(HOST), str(self.data), '--patch', str(patch),
            '--decoder-owner', str(owner), hashlib.sha256(descriptor).hexdigest(), '--discovery-auth',
        ], cwd=ROOT, env=dict(base, GXDE_QA_DISCOVERY_KEY=self.identity),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        first = self.first_console_message()
        self.report['ready'] = first.get('ready') is True
        if 'discovery' in first:
            self.discovery_facts(first['discovery'])
        need(self.report['ready'], 'managed-host-not-ready')
        discovery = self.report['discovery']
        need(first.get('decoderOwnershipChecked') is True
             and discovery['stage'] == 'model-matched' and discovery['httpStatus'] == 200
             and all(discovery[key] == 1 for key in ('requests', 'sent', 'responses', 'completed', 'admitted'))
             and discovery['refused'] == discovery['transportErrors'] == 0
             and discovery['reason'] is None and discovery['deadlineReached'] is False
             and discovery['expectedModelMatched'] is True, 'managed-discovery-failed')
        self.owned_process(self.host, NODE)
        need(first['node']['version'] == '24.12.0' and first['node']['platform'] == 'linux'
             and first['node']['arch'] == 'x64', 'bundled-node-mismatch')
        self.report.update(hostOwned=True, bundledNodeMatched=True, discoveryOwnerProved=True)
        names = ('home', 'dsh', 'agents', 'config', 'data', 'state', 'cache', 'run',
                 'appdata', 'localappdata', 'tmp', 'workspace')
        self.report['privateHostPaths'] = all(
            (self.data / name).is_dir() and not (self.data / name).is_symlink()
            and (self.data / name).stat().st_uid == os.getuid()
            and (self.data / name).stat().st_mode & 0o077 == 0 for name in names)
        need(self.report['privateHostPaths'], 'host-paths-not-private')

        self.stage('native-owner-authentication')
        bootstrap = json.loads((self.data / 'bootstrap.json').read_bytes())
        need(bootstrap['pid'] == self.host.pid == first['pid'], 'bootstrap-owner-mismatch')
        origin, authenticated = (urlsplit(bootstrap[key]) for key in ('origin', 'authenticatedUrl'))
        need(origin.scheme == authenticated.scheme == 'http'
             and origin.hostname == authenticated.hostname == '127.0.0.1'
             and origin.port and origin.port == authenticated.port
             and not origin.username and not origin.password
             and not authenticated.username and not authenticated.password, 'bootstrap-origin')
        self.host_port = origin.port
        status, headers, _ = self.native('GET', authenticated.path
                                        + ('?' + authenticated.query if authenticated.query else ''))
        need(status in (302, 303), 'owner-session-exchange')
        cookies = [value.split(';', 1)[0] for key, value in headers
                   if key.lower() == 'set-cookie' and value.startswith('dsh-auth-')]
        need(len(cookies) == 1, 'owner-session-cookie')
        self.cookie = cookies[0]
        del bootstrap, first, origin, authenticated, headers, cookies
        self.report['nativeOwnerAuthenticated'] = True

        self.stage('native-credential')
        self.report['credentialInitiallyAbsent'] = self.configured() is False
        need(self.report['credentialInitiallyAbsent'], 'unexpected-existing-credential')
        # Even an interrupted set must be followed by a native unset attempt.
        self.issued = True
        self.rpc('credentials/set', {'ref': REF, 'value': self.identity})
        self.report['credentialConfigured'] = self.configured() is True
        need(self.report['credentialConfigured'], 'native-credential-not-configured')

        self.stage('native-minimal-session')
        roster = self.rpc('agentPresets/list', {})['presets']
        minimal = [row for row in roster if row['id'] == 'minimal']
        self.report['minimalListedUsable'] = len(minimal) == 1 and not minimal[0].get('broken')
        need(self.report['minimalListedUsable'], 'minimal-not-usable')
        created = self.rpc('session/create', {'request': {
            'cwd': str(self.data / 'workspace'), 'agentPreset': 'minimal',
        }})
        self.report['minimalSessionConfirmed'] = created.get('agentPreset') == 'minimal'
        need(self.report['minimalSessionConfirmed'], 'minimal-session-mismatch')
        session_id = created['sessionId']
        cursor = self.rpc('session/state', {'request': {'sessionId': session_id}})['cursor']
        request_id = str(uuid.uuid4())
        left, right = secrets.randbelow(4) + 2, secrets.randbelow(4) + 2
        question = (f'What is {left} plus {right}? Reply with the result as one decimal number. '
                    'Do not use tools.')
        accepted = self.rpc('session/prompt', {'request': {
            'sessionId': session_id, 'requestId': request_id, 'mode': 'queue',
            'content': [{'type': 'text', 'text': question}],
        }})
        self.report['promptAccepted'] = accepted.get('accepted') is True
        need(self.report['promptAccepted'], 'prompt-not-accepted')

        self.stage('native-turn-end')
        deadline = time.monotonic() + 150
        while True:
            page = self.rpc('session/events', {'request': {
                'address': {'kind': 'session', 'sessionId': session_id}, 'maxMessages': 64,
            }})
            need(page.get('hasMore') is False, 'incomplete-session-history')
            events = events_after(page['records'], cursor)
            ends = [event for event in events if event['type'] == 'turn/end']
            if ends:
                break
            need(time.monotonic() < deadline, 'turn-end-timeout')
            time.sleep(0.2)  # Poll only; elapsed time is never evidence of completion.
        users = [event for event in events if event['type'] == 'user/message'
                 and (event['data'].get('source') or {}).get('rpcId') == request_id]
        starts = [event for event in events if event['type'] == 'turn/start']
        answers = [event for event in events if event['type'] == 'assistant/message']
        reason = ends[0]['data']['reason']['kind']
        self.report.update(turnStarts=len(starts), turnEnds=len(ends), assistantMessages=len(answers),
                           endReason=reason if reason in ('completed', 'error', 'aborted', 'max-tokens', 'failure') else 'other',
                           requestMatched=len(users) == 1 and text(users[0]['data']['content']) == question)
        need(reason == 'completed' and len(starts) == len(ends) == len(answers) == 1
             and self.report['requestMatched'], 'turn-not-single-natural-completion')
        need(starts[0]['seq'] < users[0]['seq'] < answers[0]['seq'] < ends[0]['seq'], 'turn-event-order')
        message = answers[0]['data']['message']
        reply = text(message['content'])
        need(reply.strip() and reply != question, 'empty-or-echo-answer')
        self.report['toolCalls'] = sum(event['type'] == 'tool/call' for event in events)
        need(self.report['toolCalls'] == 0, 'unexpected-tool-call')

        self.stage('same-session-readback')
        second = self.rpc('session/wait', {'request': {
            'sessionId': session_id, 'afterSeq': cursor, 'timeoutMs': 6000, 'maxMessages': 8,
        }})
        need(second['reason'] == 'idle' and second['state']['running'] is False
             and second['output']['truncated'] is False, 'readback-not-idle-or-complete')
        readback = [event for event in events_after(second['output']['records'], cursor)
                    if event['type'] == 'assistant/message']
        need(len(readback) == 1, 'readback-answer-count')
        full = readback[0]['data']['message']
        self.report.update(waitIdle=True, historyComplete=True, waitNotTruncated=True,
                           sameAssistantId=bool(message['id']) and full['id'] == message['id'],
                           sameAssistantEvent=readback[0]['seq'] == answers[0]['seq'],
                           sameFullContent=full['content'] == message['content'] and text(full['content']) == reply,
                           answerUtf8Bytes=len(reply.encode()))
        need(self.report['sameAssistantId'] and self.report['sameAssistantEvent']
             and self.report['sameFullContent'], 'session-readbacks-disagree')
        self.stage('native-credential-unset')
        self.clear_identity()

    def stop_host(self):
        if self.host is None:
            return
        self.report['hostForcedKill'] = False
        try:
            tail, _ = self.host.communicate(b'stop\n' if self.host.poll() is None else None, timeout=10)
        except subprocess.TimeoutExpired:
            self.report['hostForcedKill'] = True
            self.host.kill()
            tail, _ = self.host.communicate(timeout=5)
        self.report['hostExit'] = self.host.returncode
        output = self.console_tail + tail
        need(len(output) <= 65536, 'console-shutdown-output-limit')
        need(self.identity.encode() not in output, 'console-identity-exposure')
        rows = [json.loads(line) for line in output.splitlines() if line.strip()]
        self.report['normalShutdown'] = any(row.get('stopped') is True and row.get('normalShutdown') is True
                                           for row in rows)
        self.report['bootstrapRemoved'] = not (self.data / 'bootstrap.json').exists()
        self.report['ownerLockRemoved'] = not (self.data / '.console-owner.lock').exists()
        summaries = [row['decoderConnections'] for row in rows if 'decoderConnections' in row]
        need(len(summaries) == 1, 'missing-guard-summary')
        stats = summaries[0]
        for kind in ('metadata', 'chat'):
            need(count(stats[kind]['admitted']) and count(stats[kind]['refused']), 'guard-counter-values')
            self.report[kind + 'Connections'] = {key: stats[kind][key] for key in ('admitted', 'refused')}
        need(count(stats['routeRefused']), 'guard-route-count')
        self.report['routeRefused'] = stats['routeRefused']
        need(self.report['normalShutdown'] and self.report['bootstrapRemoved']
             and self.report['ownerLockRemoved'] and not self.report['hostForcedKill']
             and self.host.returncode == 0, 'host-shutdown-failed')

    def cleanup(self):
        if self.issued:
            try:
                self.clear_identity()
            except Exception:
                self.report['credentialRemoved'] = False
                self.failed('credential-cleanup-failed')
        try:
            self.stop_host()
        except Exception:
            self.failed('host-cleanup-failed')
        if self.decoder is not None:
            try:
                self.report['decoderForcedKill'] = False
                if self.decoder.poll() is None:
                    self.decoder.terminate()
                try:
                    self.report['decoderExit'] = self.decoder.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.report['decoderForcedKill'] = True
                    self.decoder.kill()
                    self.report['decoderExit'] = self.decoder.wait(timeout=5)
            except Exception:
                self.failed('decoder-cleanup-failed')
        if self.decoder_thread is not None:
            self.decoder_thread.join(timeout=2)
            self.report['decoderOutputDrained'] = not self.decoder_thread.is_alive() and self.decoder_reader_ok
        self.report.update(decoderCompletedTasks=self.decoder_tasks,
                           decoderCompletionHttp200Count=self.completion_200,
                           decoderCompletionHttpOtherCount=self.completion_other)
        if self.report['ok']:
            expected = {'admitted': 1, 'refused': 0}
            if not (self.report.get('metadataConnections') == self.report.get('chatConnections') == expected
                    and self.report.get('routeRefused') == 0 and self.report.get('decoderExit') == 0
                    and self.report.get('decoderForcedKill') is False
                    and self.report.get('decoderOutputDrained') is True
                    and self.decoder_tasks == 1 and self.completion_other == 0):
                self.failed('final-counters-or-cleanup')
            else:
                self.stage('complete')


def interrupted(_number, _frame):
    raise Check('supervisor-interrupted')


def main():
    os.umask(0o077)
    probe = Roundtrip()
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        probe.run()
        probe.report['ok'] = True
    except Check as failure:
        probe.failed(failure.args[0])
    except Exception:
        probe.failed('operation-failed')
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        probe.cleanup()
    try:
        Path('/out/result.json').write_text(json.dumps(probe.report, indent=2) + '\n')
    except Exception:
        probe.failed('result-write-failed')
    print(json.dumps(probe.report))
    return 0 if probe.report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
