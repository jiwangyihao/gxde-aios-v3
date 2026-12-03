"""Real host-side F049 proof: UI actions and accepted model inputs are observed independently."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'attachments'))
from verify import boot_display, line, load, records, require, stop
from window import exercise

OUTPUT = Path('/mnt/evidence')
PROFILE = Path('/mnt/profile')
UPLOADS = {'/api/fileUploads/upload', '/api/session/uploadFileBinary'}
ROUTES = ('target', 'other')


def save(name, obj):
    (OUTPUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def hash_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class HostEvidence:
    def __init__(self, directory, ready):
        self.directory = directory
        self.ids = {role: ready[role + 'SessionId'] for role in ROUTES}
        self.models = ready['models']
        require(len(set(self.ids.values())) == 2 and all(self.ids.values()), 'Need two distinct real sessions')
        self.stages = []
        self.deliveries = []

    def observe(self):
        wire = [r for r in records(self.directory / 'wire.jsonl') if r['phase'] == 'request']
        events = records(self.directory / 'native-events.jsonl')
        users = [r for r in events if r['kind'] == 'session-event' and r['type'] == 'user/message'
                 and (r.get('source') or {}).get('kind') == 'user']
        prompted = [r for r in events if r['kind'] == 'model-prepared']
        model = records(self.directory / 'receive.jsonl')
        counts = {'promptHttp': sum(r['method'] == 'POST' and r['path'] == '/api/session/prompt' for r in wire),
                  'uploadHttp': sum(r['path'] in UPLOADS for r in wire),
                  'commits': len(users), 'prepared': len(prompted), 'modelCalls': len(model)}
        return counts, users, prompted, model

    def received(self, role, record):
        samples = OUTPUT / 'samples'
        text = (samples / ('text-edited.txt' if role == 'target' else 'image-caption.txt')).read_bytes()
        matches = [p for p in record['content'] if p['type'] == 'text'
                   and record['texts'][p['textIndex']].encode('utf-8') == text]
        require(len(matches) == 1, 'Receiver did not get the exact edited UTF-8 text once')
        match, = matches
        require(text and record['sessionId'] == self.ids[role] and record['route'] == role
                and record['model'] == self.models[role]['model'] and record['status'] == 'accepted',
                'Unexpected model admission or destination')
        wrong = (samples / ('image-caption.txt' if role == 'target' else 'text-edited.txt')).read_bytes()
        require(text != wrong and all(s.encode('utf-8') != wrong for s in record['texts']),
                'Receiver included the other session draft')
        images = [p for p in record['content'] if p['type'] == 'image']
        require(len(images) == len(record['images']) == int(role == 'other'), 'Unexpected number of delivered originals')
        proof = {'role': role, 'sessionId': record['sessionId'], 'model': record['model'],
                 'requestId': record['requestId'], 'textBytes': len(text), 'textSha256': hashlib.sha256(text).hexdigest(),
                 'imageCount': len(images)}
        if images:
            image_part, = images
            require(match['messageIndex'] == image_part['messageIndex'] and match['partIndex'] < image_part['partIndex'],
                    'Original PNG and caption are not in the same confirmed user message')
            image = record['images'][image_part['imageIndex']]
            received_path = (self.directory / image['file']).resolve(strict=True)
            require(received_path.is_relative_to(self.directory / 'received'), 'Receiver path escaped its private directory')
            original = samples / 'original.png'
            require(image['mediaType'] == 'image/png' and original.stat().st_size == received_path.stat().st_size
                    == image['byteLength'] and received_path.read_bytes() == original.read_bytes()
                    and hash_file(original) == image['sha256'], 'The confirmed image is not the original PNG bytes')
            proof.update(imageBytes=image['byteLength'], imageSha256=image['sha256'])
        return proof

    def checkpoint(self, label, expected='zero'):
        n = ('zero', 'text-sent', 'both-sent').index(expected)
        require(n >= len(self.deliveries), 'A positive-control count cannot run backwards')
        until = time.monotonic() + 12
        while True:
            counts, users, prepares, calls = self.observe()
            require(counts['uploadHttp'] == 0 and all(0 <= v <= n for v in counts.values()),
                    'Premature, standalone, or duplicate delivery')
            if all(counts[k] == n for k in ('promptHttp', 'commits', 'prepared', 'modelCalls')):
                break
            require(time.monotonic() < until, 'Missing native commit, model preparation or actual receiver call')
            time.sleep(.04)
        roles = ROUTES[:n]
        for stream in (users, prepares, calls):
            require([row['sessionId'] for row in stream] == [self.ids[r] for r in roles], 'Cross-session delivery')
        rpc_ids = [u['source'].get('rpcId') for u in users]
        require(len(set(rpc_ids)) == n and all(rpc_ids), 'Unattributable or reused native user RPC')
        for i in range(len(self.deliveries), n):
            role = roles[i]
            require(prepares[i]['model'] == self.models[role]['model']
                    and prepares[i]['provider'] == self.models[role]['provider'], 'Prepared model differs from target')
            self.deliveries.append(dict(self.received(role, calls[i]), nativeUserRpcId=rpc_ids[i]))
        row = {'stage': label, 'expected': expected, **counts,
               'bySession': {r: {'sessionId': self.ids[r], 'commits': sum(u['sessionId'] == self.ids[r] for u in users),
                                 'modelCalls': sum(c['sessionId'] == self.ids[r] for c in calls)} for r in ROUTES}}
        self.stages.append(row)
        return row


def main():
    require(os.environ['W7_PORTAL_SCENE'] == 'draft-consumer' and os.environ['HOME'] == os.environ['M9_TEST_HOME']
            == str(PROFILE / 'home') and Path(os.environ['DSH_HOME']) == PROFILE / 'dsh', 'Private profile required')
    ns = {k: os.readlink('/proc/self/ns/' + k) for k in ('user', 'pid', 'net', 'mnt')}
    require(all(ns[k] != os.environ['W3_OUTER_' + k.upper()] for k in ns)
            and {r['ifname'] for r in json.loads(subprocess.check_output(['ip', '-j', 'link', 'show']))} == {'lo'}
            and 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'Isolated private desktop required')
    os.environ.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
    args = SimpleNamespace(app=Path(os.environ['W3_APP']), source=Path(os.environ['W3_CLIPBOARD']), artifacts=OUTPUT)
    node = Path(os.environ['GXDE_DSH_NODE']); cli = Path('/mnt/consumer-host/test/portal-host-cli.mjs')
    receiver = PROFILE / 'receiver'
    work = PROFILE / 'ui'
    work.mkdir(mode=0o700)
    report = {'feature': 'F049', 'ok': False, 'namespaces': ns, 'desktopSha256': hash_file(args.app),
              'hostSupervisorSha256': hash_file(cli), 'evidenceBoundary': 'Private X11 with authenticated test DSH and loopback-only model receiver.'}
    host_evidence = None
    try:
        with ExitStack() as stack:
            boot_display(stack, PROFILE / 'x11', isolated_socket_dir=True)
            server = subprocess.Popen([node, cli, receiver], cwd=PROFILE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL)
            stack.callback(stop, server)
            require(line(server.stdout.fileno(), 24) == 'PORTAL_HOST_READY', 'Native DSH receiver did not become ready')
            login = receiver / 'ready.json'
            require(login.stat().st_uid == os.getuid() and login.stat().st_mode & 0o077 == 0, 'Unsafe host admission file')
            ready = load(login)
            parsed = urlsplit(ready['launchUrl'])
            require(parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.username is None
                    and parsed.port and Path(f'/proc/{server.pid}/exe').samefile(node), 'Unexpected host process or origin')
            for f in ('native-events.jsonl', 'wire.jsonl', 'receive.jsonl'):
                require((receiver / f).is_file(), 'Native observation stream is missing')
            host_evidence = HostEvidence(receiver, ready)
            host_evidence.checkpoint('host-ready')
            report.update(hostPid=server.pid, sessions=host_evidence.ids)
            report['window'] = exercise(args, work, ready, host_evidence.checkpoint)
            require(len(host_evidence.deliveries) == 2, 'Missing deliberate send from either recipient editor')
            server.stdin.close()
            host_exit = server.wait(timeout=12)
            require(host_exit == 0, 'Native host did not shut down cleanly')
            report['final'] = host_evidence.checkpoint('host-exited', 'both-sent')
            report['hostExit'] = host_exit
            secrets = [ready['launchUrl'].encode(), *(x.encode() for x in parse_qs(parsed.query).get('token', []) if x)]
            for f in ('wire.jsonl', 'native-events.jsonl', 'receive.jsonl'):
                data = (receiver / f).read_bytes()
                require(not any(s in data for s in secrets), 'Private login data must not be exported')
                (OUTPUT / f).write_bytes(data)
            report['ok'] = True
    finally:
        if host_evidence is not None:
            report.update(checkpoints=host_evidence.stages, deliveries=host_evidence.deliveries)
        save('result.json', report)


if __name__ == '__main__':
    main()
