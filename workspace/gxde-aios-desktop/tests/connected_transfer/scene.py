#!/usr/bin/env python3
"""F032 private two-endpoint original-file consent scene; parent owns the launcher.

Run in a fresh loopback-only net/mnt/pid namespace and private dbus-run-session:
  scene.py --app APP --source PORTAL_DRAG_SOURCE --runtime RUNTIME \
           --work PRIVATE_WORK --artifacts PRIVATE_EVIDENCE
W8_OUTER_NET/MNT/PID carry the launcher's outer namespace identities. No clipboard,
product introspection hooks, credentials in argv, or raw input/request logs.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess as sp
import sys
import threading
import time
from urllib.parse import urlsplit

TESTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TESTS / 'attachments'))
from desktop import _CHECKED, _Desktop, _private_environment, _run
from verify import boot_display, stop


class Failure(AssertionError):
    pass


def need(value, code):
    if not value:
        raise Failure(code)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def original(path):
    info = path.stat()
    return {'byteLength': info.st_size, 'sha256': digest(path), 'inode': info.st_ino,
            'device': info.st_dev, 'mtimeNs': info.st_mtime_ns, 'mode': info.st_mode}


def private_directory(path):
    need(path.resolve(strict=True) == path and not path.is_symlink(), 'noncanonical-private-directory')
    info = path.stat()
    need(path.is_dir() and info.st_uid == os.getuid() and not info.st_mode & 0o077,
         'foreign-or-public-private-directory')


class Drain:
    """Native diagnostics are counts and a hash only, never persisted plaintext."""
    def __init__(self, pipe, events=False):
        self.pipe, self.events = pipe, events
        self.length, self.digest, self.rows = 0, hashlib.sha256(), []
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self.consume, daemon=True)
        self.thread.start()

    def consume(self):
        for chunk in iter(self.pipe.readline if self.events else lambda: self.pipe.read(4096), b''):
            self.length += len(chunk)
            self.digest.update(chunk)
            if not self.events:
                continue
            try:
                row = json.loads(chunk)
                if row.get('event') not in ('source-ready', 'drag-started', 'drag-finished'):
                    continue
                safe = {key: row[key] for key in ('event', 'sourcePid', 'dropAction', 'dropActionValue') if key in row}
                with self.lock:
                    self.rows.append(safe)
            except (ValueError, AttributeError):
                continue  # Diagnostics are counted, not promoted to native receipts.

    def snapshot(self):
        with self.lock:
            return [dict(row) for row in self.rows]

    def finish(self):
        self.thread.join(timeout=2)
        return {'bytes': self.length, 'sha256': self.digest.hexdigest(),
                'drainComplete': not self.thread.is_alive(), 'rawPersisted': False}


class Host:
    def __init__(self, runtime, home, role):
        self.runtime, self.home, self.role = runtime, home, role
        self.node = runtime / 'node_modules/node/bin/node'
        self.buffer = b''
        self.ready = None
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                   DSH_HOME=str(home / 'dsh'), DSH_AGENTS_HOME=str(home / 'agents'))
        self.process = sp.Popen([self.node, Path(__file__).with_name('host.mjs'), runtime, home, role],
                                cwd=home, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE)
        self.stderr = Drain(self.process.stderr)
        self.ready = self.receive(35)
        need(self.ready.get('ready') and self.ready['role'] == role, 'native-host-not-ready')
        endpoint = urlsplit(self.ready['launchUrl'])
        need(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port
             and not endpoint.username and not endpoint.password, 'native-host-not-private')
        need(self.ready['pid'] == self.process.pid and
             Path(f'/proc/{self.process.pid}/exe').resolve() == self.node.resolve(), 'native-host-process-mismatch')

    def receive(self, timeout=10):
        deadline = time.monotonic() + timeout
        fd = self.process.stdout.fileno()
        while b'\n' not in self.buffer:
            need(select.select([fd], [], [], max(0, deadline - time.monotonic()))[0], 'host-control-timeout')
            chunk = os.read(fd, 65536)
            need(chunk and len(self.buffer) + len(chunk) < 2 * 1024 * 1024, 'host-control-closed-or-unbounded')
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        row = json.loads(line)
        need(row.get('ok'), 'native-host-observation-failed')
        return row

    def ask(self, op='observe'):
        need(self.process.poll() is None, 'native-host-exited')
        self.process.stdin.write((json.dumps({'op': op}) + '\n').encode())
        self.process.stdin.flush()
        row = self.receive(15 if op == 'quit' else 10)
        for key in ('pid', 'role', 'origin', 'sessionId', 'workspaceId', 'hostId'):
            need(row[key] == self.ready[key], 'receiver-identity-changed')
        return row

    def close(self):
        if self.process.poll() is None:
            self.ask('quit')
            need(self.process.wait(timeout=12) == 0, 'native-host-shutdown-failed')
        else:
            need(self.process.returncode == 0, 'native-host-exited-nonzero')
        return {'exit': self.process.returncode, 'diagnostics': self.stderr.finish()}


def socket_pairs(client_pid, server_pid, port):
    """Owned FD inodes + private TCP table, never socket payload or packet capture."""
    def owned(pid):
        result = set()
        for fd in Path(f'/proc/{pid}/fd').iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            match = re.fullmatch(r'socket:\[(\d+)\]', target)
            if match:
                result.add(match[1])
        return result
    client, server = owned(client_pid), owned(server_pid)
    rows = [line.split() for line in Path('/proc/net/tcp').read_text().splitlines()[1:]]
    pairs = []
    for row in rows:
        if row[9] not in client or row[3] != '01' or row[2] != f'0100007F:{port:04X}':
            continue
        peers = [other for other in rows if other[9] in server and other[3] == '01'
                 and other[1] == row[2] and other[2] == row[1]]
        for peer in peers:
            pairs.append({'clientInode': int(row[9]), 'receiverInode': int(peer[9]),
                          'clientPort': int(row[1].split(':')[1], 16), 'receiverPort': port,
                          'state': 'ESTABLISHED'})
    return pairs


class Scene(_Desktop):
    def __init__(self, args, hosts, report):
        work = args.work / 'ui'
        work.mkdir(mode=0o700)
        _private_environment(work)
        super().__init__(args.app, args.source, work, {}, hosts['A'].ready, args.artifacts)
        self.hosts, self.report = hosts, report
        self.env.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', M9_TEST_HOME=str(self.home))
        self.drains = []
        self.source_output = None
        self.source_xid = self.xid = None
        self.initial_sockets = None

    def begin(self):
        self.main = sp.Popen([self.app, '--daemon'], cwd=self.work,
                             env=dict(self.env, GXDE_DSH_LAUNCH_URL=self.host['launchUrl']),
                             stdout=sp.PIPE, stderr=sp.PIPE)
        self.drains += [Drain(self.main.stdout), Drain(self.main.stderr)]
        self.wait('daemon authenticated Portal authority', lambda: any(
            r['kind'] == 'staging' and r['method'] == 'GET' and r['status'] == 200
            for r in self.hosts['A'].ask()['ingress']))
        need(Path(f'/proc/{self.main.pid}/exe').resolve() == self.app, 'wrong-installed-desktop')
        need(self.window_id('小埃同学') is None and self.window_id('传送门 · GXDE AIOS') is None,
             'daemon-created-visible-main-window')
        forwarded = sp.run([self.app, '--chat'], cwd=self.work, env=self.env,
                           stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=8)
        need(forwarded.returncode == 0, 'chat-entry-not-forwarded')
        self.xid = self.main_window()
        self.click('打开会话：' + self.hosts['A'].ready['title'])
        self.find('当前会话：' + self.hosts['A'].ready['title'])
        self.login_secondary()
        self.click('打开会话：' + self.hosts['B'].ready['title'])
        self.find('当前会话：' + self.hosts['B'].ready['title'])
        self.find('消息草稿')
        self.report['desktop'] = {'pid': self.main.pid, 'xid': int(self.xid),
                                  'entry': '--daemon', 'forwardedIntent': '--chat', 'forwardExit': forwarded.returncode}

    def window_id(self, title):
        result = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.main.pid),
                         '--name', '^' + re.escape(title) + '$'], stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=3)
        need(result.returncode in (0, 1), 'owned-window-search-failed')
        ids = result.stdout.split()
        need(len(ids) <= 1, 'duplicate-owned-window')
        return int(ids[0]) if ids else None

    def login_secondary(self):
        self.click('设置')
        settings = self.wait('native connection settings', lambda: self.window_id('工作台设置'))
        self.click('添加聊天宿主')
        def focused_field():
            fields = [node for role in ('password text', 'entry', 'text')
                      for node in self.accessibility.nodes(self.main.pid, role=role)
                      if node.visible and node.enabled and node.states & (1 << 7) and node.states & (1 << 12)]
            need(len(fields) <= 1, 'ambiguous-protected-launch-field')
            if not fields:
                return None
            need(fields[0].name in ('', 'DSH 启动链接'), 'wrong-focused-launch-control')
            return fields[0]
        self.wait('focused protected secondary launch editor', focused_field)
        need(int(_run('xdotool', 'getactivewindow')) == settings, 'secondary-settings-not-focused')
        self.key('ctrl+a')
        # The native launch capability is supplied only to the focused password field,
        # through stdin. It is never placed in argv, clipboard, screenshots or evidence.
        typed = sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--file', '-'],
                       input=self.hosts['B'].ready['launchUrl'].encode(), stdout=sp.DEVNULL,
                       stderr=sp.DEVNULL, timeout=12)
        need(typed.returncode == 0, 'secondary-launch-input-failed')
        self.click('连接')
        self.wait('secondary native authenticated session discovery', lambda: any(
            r['kind'] == 'discovery' and r['status'] == 200 for r in self.hosts['B'].ask()['ingress']))
        self.key('Escape')
        self.wait('settings closed', lambda: self.window_id('工作台设置') is None)

    def start_source(self, path):
        self.drag_source = sp.Popen([self.source, '--drag-file', path], env=self.env,
                                   stdout=sp.PIPE, stderr=sp.PIPE)
        self.source_output = Drain(self.drag_source.stdout, events=True)
        self.drains += [self.source_output, Drain(self.drag_source.stderr)]
        self.source_xid = self.source_window()
        need(Path(f'/proc/{self.drag_source.pid}/exe').resolve() == self.source, 'wrong-owned-drag-source')
        self.wait('native source readiness', lambda: self.source_output.snapshot())
        self.report['sourceWindow'] = {'pid': self.drag_source.pid, 'xid': int(self.source_xid)}

    def focus_source(self):
        _run('xdotool', 'windowactivate', '--sync', self.source_xid)
        need(int(_run('xdotool', 'getactivewindow')) == int(self.source_xid), 'source-not-active')

    def start_drag(self):
        self.focus_source()
        before = sum(row['event'] == 'drag-started' for row in self.source_output.snapshot())
        x, y, width, height = self.find('拖入原始文件', pid=self.drag_source.pid, action=True).rect
        sx, sy = x + width // 2, y + height // 2
        _run('xdotool', 'mousemove', sx, sy, 'mousedown', 1)
        _run('xdotool', 'mousemove', sx - 32, sy + 4)
        self.wait('real external QDrag threshold', lambda: sum(
            row['event'] == 'drag-started' for row in self.source_output.snapshot()) == before + 1)
        return sx - 32, sy + 4

    @staticmethod
    def move_to(origin, rect):
        sx, sy = origin
        x, y, width, height = rect
        tx, ty = x + width // 2, y + height // 2
        for step in range(1, 9):
            _run('xdotool', 'mousemove', round(sx + (tx - sx) * step / 8), round(sy + (ty - sy) * step / 8))
            time.sleep(.025)

    def finish_drag(self, *, cancel_checkpoint=None, sent=False):
        count = sum(row['event'] == 'drag-finished' for row in self.source_output.snapshot())
        if cancel_checkpoint is not None:
            # --clearmodifiers would release button 1 over the drop target before Escape.
            _run('xdotool', 'key', 'Escape')
        else:
            _run('xdotool', 'mouseup', 1)
        rows = self.wait('native drag completion receipt', lambda: self.source_output.snapshot()
                         if sum(row['event'] == 'drag-finished' for row in self.source_output.snapshot()) == count + 1 else None)
        receipt = [row for row in rows if row['event'] == 'drag-finished'][-1]
        need(receipt['sourcePid'] == self.drag_source.pid, 'wrong-drag-return-owner')
        if cancel_checkpoint is None:
            need(receipt['dropAction'] == 'copy', 'composer-did-not-accept-native-drop')
        else:
            self.checkpoint(cancel_checkpoint, sent, {'nativeReturn': receipt, 'releaseIssued': False})
            need(receipt['dropAction'] == 'ignore', 'escape-did-not-cancel-while-held')
            _run('xdotool', 'mouseup', 1)
        self.wait('transient Portal dismissed', lambda: self.window_id('传送门 · GXDE AIOS') is None)

    def hover_cancel(self, label, sent=False):
        start = self.start_drag()
        try:
            popup = self.wait('global drag Portal popup', lambda: self.window_id('传送门 · GXDE AIOS'))
            target = self.find('暂存区放置区').rect
            self.move_to(start, target)
            time.sleep(.35)
            need(int(_run('xdotool', 'getactivewindow')) == int(self.source_xid), 'global-popup-stole-source-focus')
            self.checkpoint(label + '-hover', sent, {'portalXid': popup, 'hoverTarget': list(target),
                                                    'activeXid': int(self.source_xid), 'buttonHeld': True})
        finally:
            self.finish_drag(cancel_checkpoint=label + '-escape-return', sent=sent)
        self.checkpoint(label + '-cancel', sent, {'portalVisible': False})

    def drop_to_secondary(self):
        # Choose the real composer's visible text area, not a fixture/drop proxy.
        target = self.find('消息草稿').rect
        start = self.start_drag()
        try:
            self.wait('global overlay before direct composer drop', lambda: self.window_id('传送门 · GXDE AIOS'))
            self.move_to(start, target)
            time.sleep(.15)
        finally:
            self.finish_drag()
        self.find('预览草稿附件：w8-selected-original.bin', action=True)
        permission = self.find('允许上传原件：w8-selected-original.bin', action=True)
        need(not permission.states & _CHECKED, 'drop-granted-original-permission')
        self.find('仅发送文件名、类型、大小和摘要，不发送正文或原件。')
        self.checkpoint('secondary-draft-ungranted', extra={'originalGrant': False, 'referenceOnly': True})

    def checkpoint(self, label, sent=False, extra=None):
        observations = {role: host.ask() for role, host in self.hosts.items()}
        sample = {'label': label, 'atNs': time.monotonic_ns(), 'hosts': observations, **(extra or {})}
        self.report['checkpoints'].append(sample)
        for role, row in observations.items():
            need(row['staging']['items'] == 0 and row['staging']['revision'] == 0, 'native-input-became-Portal-content')
            need(not any(r['kind'] == 'staging' and r['method'] == 'POST' for r in row['ingress']),
                 'unrequested-Portal-staging-request')
            need(not any(r['kind'] == 'legacy' for r in row['ingress']), 'unexpected-legacy-upload')
            if role == 'A' or not sent:
                need(not any(r['kind'] in ('binary', 'legacy', 'prompt') for r in row['ingress']),
                     'content-ingress-before-authorization-or-at-wrong-host')
                need(not row['messages'] and not row['modelReceipts'], 'content-admitted-before-authorization')
        b = observations['B']
        if sent:
            uploads = [r for r in b['ingress'] if r['kind'] == 'binary']
            prompts = [r for r in b['ingress'] if r['kind'] == 'prompt']
            need(len(uploads) == len(prompts) == len(b['messages']) == len(b['modelReceipts']) == 1,
                 'missing-or-duplicate-real-delivery')
            need(uploads[0]['status'] == prompts[0]['status'] == 200 and uploads[0]['complete'], 'native-delivery-not-accepted')
            source = self.report['sourceBefore']
            need(uploads[0]['bodyBytes'] == source['byteLength'] and uploads[0]['bodySha256'] == source['sha256'],
                 'wire-original-digest-or-length-mismatch')
            files = b['messages'][0]['files']
            need(len(files) == 1 and files[0]['byteLength'] == source['byteLength']
                 and files[0]['sha256'] == source['sha256'] and files[0]['readOnly'], 'native-store-original-mismatch')
            need(b['modelReceipts'][0]['accepted'] and b['session']['completedTurns'] == 1
                 and not b['session']['running'], 'real-file-reference-turn-not-complete')
        pairs = socket_pairs(self.main.pid, self.hosts['B'].process.pid, urlsplit(b['origin']).port)
        need(pairs, 'no-owned-live-connection-to-receiver-B')
        keys = {(row['clientInode'], row['receiverInode']) for row in pairs}
        self.initial_sockets = keys if self.initial_sockets is None else self.initial_sockets & keys
        need(self.initial_sockets, 'receiver-B-was-not-continuously-connected')
        need(original(self.sample) == self.report['sourceBefore'], 'source-original-changed')
        sample['receiverBConnections'] = pairs
        # Only owned synthetic windows are on this private display; login is already closed.
        self.screenshot(label)

    def authorized_send(self):
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        name = '允许上传原件：w8-selected-original.bin'
        self.click(name)
        self.wait('per-file native upload grant', lambda: self.find(name, action=True).states & _CHECKED)
        self.find('发送时上传原件，并在消息中附上文件引用。原件可能含元数据。')
        self.checkpoint('original-granted-but-unsent', extra={'originalGrant': True, 'sendActivated': False})
        x, y, width, height = self.find('发送', action=True).rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2)
        time.sleep(.4)
        self.checkpoint('send-button-hover-no-send', extra={'sendActivated': False})
        self.click('发送')
        def complete():
            row = self.hosts['B'].ask()
            need(len([r for r in row['ingress'] if r['kind'] == 'binary']) <= 1
                 and len(row['messages']) <= 1, 'duplicate-transfer-while-settling')
            return row['session']['completedTurns'] == 1 and not row['session']['running']
        self.wait('real B native receipt and completed no-tool turn', complete, timeout=18)
        self.checkpoint('explicit-per-file-grant-and-send', True, {'originalGrant': True, 'sendActivated': True})

    def cleanup(self):
        _run('xdotool', 'mouseup', 1)
        for child in (self.drag_source, self.main):
            if child is not None:
                stop(child)
        self.report['nativeDragReceipts'] = self.source_output.snapshot() if self.source_output else []
        self.report['diagnostics'] = [drain.finish() for drain in self.drains]
        self.accessibility.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('app', 'source', 'runtime', 'work', 'artifacts'):
        parser.add_argument('--' + key, required=True, type=Path)
    args = parser.parse_args()
    args.app, args.source, args.runtime = [value.resolve(strict=True) for value in (args.app, args.source, args.runtime)]
    args.work, args.artifacts = args.work.absolute(), args.artifacts.absolute()
    private_directory(args.work); private_directory(args.artifacts)
    need(not (args.artifacts / 'result.json').exists(), 'refusing-existing-scene-result')
    namespaces = {kind: os.readlink('/proc/self/ns/' + kind) for kind in ('net', 'mnt', 'pid')}
    need(all(namespaces[kind] != os.environ['W8_OUTER_' + kind.upper()] for kind in namespaces), 'not-private-namespaces')
    need({row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'}, 'not-loopback-only')
    need('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'inherited-user-display')
    need(Path(os.environ['HOME']).resolve().is_relative_to(args.work), 'home-outside-private-work')
    need(os.environ.get('DBUS_SESSION_BUS_ADDRESS', '').startswith('unix:')
         and '/run/user/' not in os.environ['DBUS_SESSION_BUS_ADDRESS'], 'not-private-session-bus')
    os.umask(0o077)
    os.environ.update(LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
    report = {'feature': 'F032', 'ok': False, 'namespaces': namespaces, 'checkpoints': [],
              'desktopSha256': digest(args.app), 'sourceHelperSha256': digest(args.source),
              'sceneSha256': digest(Path(__file__)), 'hostObserverSha256': digest(Path(__file__).with_name('host.mjs')),
              'semantics': 'Connected secondary DSH B; original .bin transfer requires per-file/session grant AND explicit Send.',
              'limits': ['Portal staging authority is A, not B. Portal Ask is hard-bound to desktop A.',
                         'An ungranted .bin draft is reference-only; this scene does not press Send for that reference.',
                         'No general network-denial, LAN pairing, model-original-byte, or Portal-to-B forwarding claim.']}
    hosts, scene = {}, None
    try:
        for role in ('A', 'B'):
            home = args.work / ('receiver-' + role)
            home.mkdir(mode=0o700)
            hosts[role] = Host(args.runtime, home, role)
        need(len({h.ready['origin'] for h in hosts.values()}) == 2
             and len({h.ready['sessionId'] for h in hosts.values()}) == 2
             and len({h.ready['hostId'] for h in hosts.values()}) == 2, 'receivers-not-independent')
        report['receivers'] = {role: {k: v for k, v in host.ready.items() if k != 'launchUrl'} for role, host in hosts.items()}
        x11 = args.work / 'x11'; x11.mkdir(mode=0o700)
        with ExitStack() as stack:
            boot_display(stack, x11, isolated_socket_dir=True)
            scene = Scene(args, hosts, report)
            sample = args.work / 'w8-selected-original.bin'
            # Deliberately non-UTF-8, non-image data. A .bin file follows reference-only
            # admission until the real checkbox authorizes native original upload.
            sample.write_bytes(b'W8 F032 harmless selected original\x00\x80\xff\n' + bytes(range(256)) * 17)
            scene.sample = sample
            report['sourceBefore'] = original(sample)
            try:
                scene.begin()
                scene.start_source(sample)
                scene.checkpoint('secondary-connected-before-native-input')
                scene.hover_cancel('connected-global-drag')
                scene.drop_to_secondary()
                scene.authorized_send()
                scene.hover_cancel('post-transfer-global-drag', True)
                report['sourceAfter'] = original(sample)
                report['ok'] = True
            finally:
                scene.cleanup()
        report['hostShutdown'] = {role: host.close() for role, host in hosts.items()}
    except Exception as error:
        report['ok'] = False
        report['failure'] = str(error) if isinstance(error, Failure) else type(error).__name__
        raise
    finally:
        for host in hosts.values():
            if host.process.poll() is None:
                stop(host.process)
        encoded = json.dumps(report, ensure_ascii=False, indent=2)
        for host in hosts.values():
            if host.ready:
                need(host.ready['launchUrl'] not in encoded and 'token=' not in encoded, 'capability-in-evidence')
        (args.artifacts / 'result.json').write_text(encoded + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
