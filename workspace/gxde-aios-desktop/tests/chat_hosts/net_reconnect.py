#!/usr/bin/env python3
"""Two installed DSH Hosts across real private veth links; no synthetic WS close.

Run on Linux with the packaged desktop, Host runtime and GXTK7 SDK. All input,
profiles, X11, D-Bus and network devices are disposable and namespace-local.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess as sp
import sys
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from desktop import (Controller, Failure, Window, assert_native, command, digest,
                     public_row, require, stop, wait_for, write_result)


class Links:
    """Only the new user/network namespace owns these interfaces and routes."""

    def __init__(self):
        require(os.readlink('/proc/self/ns/net') != os.environ['NET_OUTER_NS'],
                'refusing-host-network')
        require({name for _, name in socket.if_nameindex()} == {'lo'},
                'private-network-not-empty')
        command('ip', 'link', 'set', 'lo', 'up')
        self.child = sp.Popen(['unshare', '--net', 'sh', '-c',
                              'ip link set lo up; printf "ready\\n"; exec cat'],
                             stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE)
        require(select.select([self.child.stdout], [], [], 5)[0]
                and self.child.stdout.readline() == b'ready\n', 'ui-netns-not-ready')
        self.prefix = ['nsenter', '--net=/proc/' + str(self.child.pid) + '/ns/net']
        require(os.readlink('/proc/' + str(self.child.pid) + '/ns/net') !=
                os.readlink('/proc/self/ns/net'), 'ui-network-not-independent')
        self.names = []
        for lane, subnet in (('a', '192.0.2'), ('b', '198.51.100')):
            host, peer = 'n02h' + lane, 'n02u' + lane
            command('ip', 'link', 'add', host, 'type', 'veth', 'peer', 'name', peer)
            self.names.append(host)
            command('ip', 'addr', 'add', subnet + '.1/30', 'dev', host)
            command('ip', 'link', 'set', peer, 'netns', self.child.pid)
            command(*self.prefix, 'ip', 'addr', 'add', subnet + '.2/30', 'dev', peer)
            command(*self.prefix, 'ip', 'link', 'set', peer, 'up')
            command('ip', 'link', 'set', host, 'up')
        require(not json.loads(command('ip', '-j', 'route', 'show', 'default').stdout)
                and not json.loads(command(*self.prefix, 'ip', '-j', 'route', 'show', 'default').stdout),
                'private-network-has-default-route')

    def snapshot(self):
        rows = json.loads(command('ip', '-j', '-s', 'link', 'show').stdout)
        peers = json.loads(command(*self.prefix, 'ip', '-j', '-s', 'link', 'show').stdout)
        return {'timeMonotonic': time.monotonic(), 'host': rows, 'ui': peers}

    def online(self, lane, online):
        name = 'n02h' + lane
        require(name in self.names, 'not-owned-test-interface')
        command('ip', 'link', 'set', 'dev', name, 'up' if online else 'down')
        snapshot = self.snapshot()
        row = next(row for row in snapshot['host'] if row['ifname'] == name)
        require(('UP' in row['flags']) == online, 'link-state-not-applied')
        return snapshot

    def close(self):
        for name in self.names:
            command('ip', 'link', 'del', name)
        self.child.stdin.close()
        require(self.child.wait(timeout=5) == 0, 'ui-netns-exit-failed')
        require({name for _, name in socket.if_nameindex()} == {'lo'},
                'test-interface-leaked')


class Relay:
    """Byte-transparent forwarding, never a fault injector or protocol endpoint.

    The native Host binds loopback. This relay exposes it only on an isolated
    veth address; link-down does not close, replace, or write to any socket.
    """

    def __init__(self, launch_url, address, target=None):
        endpoint = urlsplit(launch_url)
        require(endpoint.hostname == '127.0.0.1', 'host-not-loopback')
        self.target = target or ('127.0.0.1', endpoint.port)
        self.listener = socket.socket()
        self.listener.bind((address, 0))
        self.listener.listen(32)
        self.listener.settimeout(.2)
        self.url = urlunsplit(endpoint._replace(netloc=address + ':' + str(self.listener.getsockname()[1])))
        self.lock = threading.Lock()
        self.stopping = False
        self.sockets, self.workers = set(), []
        self.accepted = self.bytes_up = self.bytes_down = 0
        self.thread = threading.Thread(target=self.accept, daemon=True)
        self.thread.start()

    def accept(self):
        while not self.stopping:
            try:
                client, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                self.accepted += 1
                self.sockets.add(client)
            worker = threading.Thread(target=self.forward, args=(client,), daemon=True)
            self.workers.append(worker)
            worker.start()

    def forward(self, client):
        upstream = socket.socket()
        with self.lock:
            self.sockets.add(upstream)
        try:
            upstream.connect(self.target)
            while not self.stopping:
                readable, _, _ = select.select([client, upstream], [], [], .2)
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    (upstream if source is client else client).sendall(data)
                    with self.lock:
                        if source is client:
                            self.bytes_up += len(data)
                        else:
                            self.bytes_down += len(data)
        except OSError:
            # A peer's normal timeout/disconnect is not induced by the relay.
            return
        finally:
            with self.lock:
                self.sockets.discard(client)
                self.sockets.discard(upstream)
            client.close()
            upstream.close()

    def snapshot(self):
        with self.lock:
            return {'accepted': self.accepted, 'bytesToHost': self.bytes_up,
                    'bytesToUi': self.bytes_down, 'liveSockets': len(self.sockets)}

    def close(self):
        self.stopping = True
        self.listener.close()
        self.thread.join(timeout=3)
        with self.lock:
            sockets = list(self.sockets)
        for connection in sockets:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for worker in self.workers:
            worker.join(timeout=3)
        require(not self.thread.is_alive() and not any(t.is_alive() for t in self.workers),
                'relay-cleanup-failed')
        self.url = ''


def relay_worker(address, port):
    require(address in ('192.0.2.1', '198.51.100.1'), 'relay-target-not-owned-test-link')
    relay = Relay('http://127.0.0.1:1/', '127.0.0.1', (address, int(port)))
    try:
        print(json.dumps({'port': relay.listener.getsockname()[1]}), flush=True)
        # EOF is cleanup only. Fault injection never touches this control pipe.
        for _ in sys.stdin:
            raise Failure('unexpected-relay-command')
    finally:
        relay.close()
    return 0


def ui_forward(prefix, relay):
    target = urlsplit(relay.url)
    child = sp.Popen([*prefix, sys.executable, __file__, '--relay', target.hostname, str(target.port)],
                     stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
    try:
        require(select.select([child.stdout], [], [], 6)[0], 'ui-relay-readiness-timeout')
        ready = json.loads(child.stdout.readline())
        require(set(ready) == {'port'} and 0 < ready['port'] < 65536, 'ui-relay-invalid-port')
        endpoint = target._replace(netloc='127.0.0.1:' + str(ready['port']))
        return child, urlunsplit(endpoint)
    except BaseException:
        stop(child)
        raise


class NetworkWindow(Window):
    def __init__(self, home, report, prefix):
        super().__init__(home, report)
        self.prefix = prefix

    def start(self):
        self.log_path = self.home / 'desktop.stderr'
        with self.log_path.open('xb') as log:
            self.process = sp.Popen([*self.prefix, '/tmp/app/gxde-aios-desktop', '--chat'],
                                    cwd=self.home, env=self.env, stdout=sp.DEVNULL, stderr=log)
        self.identity = wait_for('desktop-exec-not-ready', self.executed, 8)

        def mapped():
            self.alive()
            windows = command('xdotool', 'search', '--all', '--onlyvisible', '--pid',
                              self.process.pid, '--name', '^小埃同学$', allowed=(0, 1)).stdout.split()
            require(len(windows) <= 1, 'duplicate-workbench-window')
            return int(windows[0]) if windows else None
        self.xid = wait_for('cold-workbench-not-visible', mapped, 24)
        command('xdotool', 'windowactivate', '--sync', self.xid)
        self.key('alt+F10')
        self.find('连接 DSH')
        self.report['desktop'] = {'pid': self.process.pid, 'xid': self.xid, 'coldProfile': True,
                                  'argv': ['--chat'], 'separateUiNetworkNamespace': True}

    def executed(self):
        try:
            if Path('/proc/' + str(self.process.pid) + '/exe').samefile('/tmp/app/gxde-aios-desktop'):
                return self.process_identity()
        except FileNotFoundError:
            return None
        return None

    def login(self, link, *, add=False):
        self.settings(connection=not add)
        if add:
            self.click('添加聊天宿主')
            self.selected = 1
            require(self.find('DSH 启动链接').text == '' and not self.find('连接').enabled,
                    'new-owner-login-not-empty')
        self.type('DSH 启动链接', link, secret=True)
        self.click('连接')
        wait_for('native-login-not-complete', lambda:
                 self.find('DSH 启动链接').text == '' and not self.find('连接').enabled
                 and any(node.name == '已登录 DSH' for node in self.nodes()), 24)
        self.dismiss_settings()

    def switch(self, index):
        self.settings()
        super().switch(index)
        self.dismiss_settings()

    def capture(self, output, name):
        self.same_window()
        from PIL import ImageGrab
        geometry = command('xdotool', 'getwindowgeometry', '--shell', self.xid).stdout.decode()
        bounds = dict(line.split('=', 1) for line in geometry.splitlines())
        x, y, width, height = (int(bounds[key]) for key in ('X', 'Y', 'WIDTH', 'HEIGHT'))
        ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']).save(
            output / (name + '.png'))
        return name + '.png'


def durable_sequences(home, spec, output, lane, expected, stage, previous=None):
    """Decode the native artifact, not a controller-created event journal."""
    import hashlib
    files = [p for p in (home / 'dsh/sessions').glob('*/*/session.v*.jsonl*')
             if p.parent.name == spec['sessionId']]
    require(len(files) == 1, 'durable-session-log-not-unique')
    artifact = files[0].read_bytes()
    raw = command('zstd', '-q', '-d', '-c', data=artifact).stdout if files[0].suffix == '.zstd' else artifact
    header, *events = [json.loads(line) for line in raw.splitlines()]
    require(header['id'] == spec['sessionId'] and header['cwd'] == str(home / 'workspace'),
            'durable-session-workspace-mismatch')
    require(all(event['seq'] == index for index, event in enumerate(events))
            and len(events) == expected['cursor'] + 1, 'durable-sequence-gap-or-replay')
    if previous is not None:
        require(raw.startswith(previous), 'durable-history-rewritten')
    def rows(kind):
        return [event['data'] for event in events if event['type'] == kind]
    users = [row for row in rows('user/message') if row.get('source', {}).get('kind') == 'user']
    require(len(users) == expected['userMessages'] and all(
        '\n'.join(part['text'] for part in row['content'] if part['type'] == 'text') == spec['prompt']
        and row['source'].get('rpcId') for row in users), 'durable-prompt-owner-mismatch')
    asked, decided = rows('approval/asked'), rows('approval/decided')
    require(len(asked) == expected['asks'] and len(decided) == expected['decisions']
            and all(row['toolName'] == 'read' and str(home / 'workspace') in row['reason'] for row in asked)
            and all(row['id'] == asked[0]['id'] and row['outcome'] == 'rejected' for row in decided),
            'durable-approval-owner-or-outcome-mismatch')
    require(len(rows('step/start')) == expected['modelSteps']
            and len(rows('turn/end')) == int(expected['ended']), 'durable-turn-replayed-or-mis-settled')
    name = stage + '-host-' + lane + '-session.jsonl' + ('.zstd' if files[0].suffix == '.zstd' else '')
    (output / name).write_bytes(artifact)
    receipt = {'file': name, 'sha256': hashlib.sha256(artifact).hexdigest(),
               'decodedSha256': hashlib.sha256(raw).hexdigest(), 'events': len(events),
               'cursor': expected['cursor'], 'sessionId': header['id'], 'cwd': header['cwd'],
               'userMessages': len(users), 'asks': len(asked), 'decisions': len(decided),
               'contiguousFromZero': True, 'previousPrefixPreserved': previous is not None}
    return receipt, raw


def inside():
    sys.path.insert(0, '/tmp/product/gxde-aios-desktop/tests')
    from attachments.desktop import _private_environment
    from attachments.verify import boot_display
    output, work = Path('/tmp/artifacts'), Path('/tmp/work')
    report = {'case': 'N02-real-veth-reconnect', 'status': 'failed', 'stage': 'isolation',
              'physicalInputs': 0, 'stages': [], 'images': {}, 'cleanup': {}}
    links, window, controllers, relays, ui_relays = None, None, [], [], []
    code = 1
    try:
        require(not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'),
                'inherited-user-display')
        links = Links()
        with ExitStack() as stack:
            Path('/tmp/.X11-unix').mkdir(mode=0o1777)
            boot_display(stack, work)
            _private_environment(work)
            try:
                specs, homes = [], []
                for lane in ('A', 'B'):
                    home = work / ('host-' + lane)
                    home.mkdir(mode=0o700)
                    homes.append(home)
                    controller = Controller(home, lane)
                    controllers.append(controller)
                    specs.append(controller.start())
                require(controllers[0].process.pid != controllers[1].process.pid
                        and all(specs[0][key] != specs[1][key] for key in ('sessionId', 'prompt', 'title')),
                        'hosts-not-independent')
                relays = [Relay(specs[i]['launchUrl'], address)
                          for i, address in enumerate(('192.0.2.1', '198.51.100.1'))]
                urls = []
                for relay in relays:
                    child, url = ui_forward(links.prefix, relay)
                    ui_relays.append(child)
                    urls.append(url)
                drafts = ['Unsent cedar note for link A.', 'Unsent amber note for link B.']

                def observe():
                    return [controller.ask('observe') for controller in controllers]

                durable_before = [None, None]

                def record(stage, rows, visible=None, image=False):
                    report['stage'] = stage
                    entry = {'stage': stage, 'native': [public_row(row) for row in rows],
                             'links': links.snapshot(), 'relays': [relay.snapshot() for relay in relays]}
                    entry['durable'] = []
                    for i, lane in enumerate(('A', 'B')):
                        receipt, raw = durable_sequences(homes[i], specs[i], output, lane,
                                                         rows[i], stage, durable_before[i])
                        durable_before[i] = raw
                        entry['durable'].append(receipt)
                    if visible is not None:
                        entry['visible'] = visible
                    report['stages'].append(entry)
                    if image:
                        report['images'][stage] = window.capture(output, stage)
                    write_result(output, report)

                def quiet(expected, stage):
                    deadline = time.monotonic() + 1.2
                    while True:
                        rows = observe()
                        require(rows == expected, 'navigation-or-reconnect-replayed-work')
                        if time.monotonic() >= deadline:
                            record(stage, rows)
                            return rows
                        time.sleep(.15)

                initial = observe()
                for row in initial:
                    assert_native(row, 'fresh')
                home = work / 'desktop-home'
                home.mkdir(mode=0o700)
                window = NetworkWindow(home, report, links.prefix)
                report['stage'] = 'cold-ui'
                window.start()
                report['runtime'] = {'appSha256': digest('/tmp/app/gxde-aios-desktop'),
                                     'runtimeSha256': digest('/tmp/host/gxde-host-runtime.json'),
                                     'sdkSha256': digest('/tmp/sdk/share/gxtk7/sdk-manifest.json')}
                for index in (0, 1):
                    report['stage'] = 'connect-' + str(index)
                    window.login(urls[index], add=bool(index))
                    window.choose(specs[index])
                    window.type('消息草稿', specs[index]['prompt'])
                    window.click('发送')
                    rows = wait_for('approval-not-pending', lambda:
                                    (rows if (rows := observe())[index]['asks'] == 1 else None), 24)
                    assert_native(rows[index], 'pending')
                    window.type('消息草稿', drafts[index])
                    window.visible_state(specs[index], specs[1-index], drafts[index], 'pending')
                pending = observe()
                for row in pending:
                    assert_native(row, 'pending')
                record('two-distinct-pending', pending, image=True)
                window.switch(0)
                window.visible_state(specs[0], specs[1], drafts[0], 'pending')
                before = [relay.snapshot() for relay in relays]
                require(all(row['bytesToHost'] > 0 and row['bytesToUi'] > 0 and row['liveSockets'] > 0
                            for row in before), 'veth-was-not-carrying-live-traffic')
                report['stage'] = 'link-a-down'
                report['linkDown'] = links.online('a', False)
                started = time.monotonic()
                # Two heartbeat periods are needed for an actual silent link loss.
                window.visible_state(specs[0], specs[1], drafts[0], 'offline')
                report['offlineDetectionSeconds'] = time.monotonic() - started
                quiet(pending, 'a-offline-native-unchanged')
                record('a-offline-disabled-approval', observe(), image=True)
                window.switch(1)
                window.visible_state(specs[1], specs[0], drafts[1], 'pending')
                window.click('拒绝')
                def b_done():
                    rows = observe()
                    require(rows[0] == pending[0], 'offline-a-settled-or-replayed')
                    return rows if rows[1]['ended'] else None
                rows = wait_for('b-not-terminal-while-a-down', b_done, 24)
                assert_native(rows[1], 'rejected')
                window.visible_state(specs[1], specs[0], drafts[1], 'rejected')
                record('b-refused-a-still-down', rows, image=True)
                window.switch(0)
                window.visible_state(specs[0], specs[1], drafts[0], 'offline')
                report['linkUp'] = links.online('a', True)
                window.visible_state(specs[0], specs[1], drafts[0], 'pending')
                quiet(rows, 'reconnect-a-no-resend-or-decision')
                record('a-original-approval-recovered', observe(), image=True)
                window.click('拒绝')
                final = wait_for('a-not-terminal', lambda:
                                 (rows if (rows := observe())[0]['ended'] else None), 24)
                for row in final:
                    assert_native(row, 'rejected')
                window.visible_state(specs[0], specs[1], drafts[0], 'rejected')
                record('both-owned-terminal', final, image=True)
                links.online('a', False)
                wait_for('terminal-disconnect-not-detected', lambda:
                         any(n.name == '连接 DSH' for n in window.nodes()), 24)
                quiet(final, 'terminal-link-down-no-effects')
                links.online('a', True)
                wait_for('terminal-link-not-reconnected', lambda:
                         not any(n.name == '连接 DSH' for n in window.nodes()), 24)
                for index in (1, 0):
                    window.switch(index)
                    window.visible_state(specs[index], specs[1-index], drafts[index], 'rejected')
                quiet(final, 'terminal-reconnect-no-resettlement')
                record('terminal-history-and-drafts-recovered', final, image=True)
                report['cleanup']['desktopExit'] = window.quit()
                require(observe() == final, 'ui-exit-mutated-host')
                for controller in controllers:
                    _, rc = controller.quit()
                    report['cleanup'].setdefault('hostExits', []).append(rc)
                report['durable'] = []
                for i, lane in enumerate(('A', 'B')):
                    receipt, raw = durable_sequences(homes[i], specs[i], output, lane, final[i],
                                                     'after-host-exit', durable_before[i])
                    require(raw == durable_before[i], 'host-shutdown-changed-terminal-history')
                    report['durable'].append(receipt)
                report.update(status='passed', stage='complete')
                code = 0
            finally:
                report['lastLinkState'] = links.snapshot()
                report['lastRelayState'] = [relay.snapshot() for relay in relays]
                if window is not None:
                    if window.process is not None and window.process.poll() is None:
                        try:
                            report['images']['failure'] = window.capture(output, 'failure')
                        except Exception:
                            pass
                    report['cleanup']['desktopRawExit'] = stop(window.process)
                    if hasattr(window, 'log_path'):
                        import re
                        diagnostic = re.sub(r'(?:https?|wss?)://\S+', '[redacted-endpoint]',
                                            window.log_path.read_text(errors='replace'))
                        (output / 'desktop.log').write_text(diagnostic)
                    window.a11y.close()
                    window.settings_a11y.close()
                for controller in controllers:
                    if controller.process.poll() is None and controller.ready:
                        try:
                            controller.quit()
                        except Exception:
                            pass
                    report['cleanup'].setdefault('hostRawExits', []).append(stop(controller.process))
                for child in ui_relays:
                    child.stdin.close()
                    require(child.wait(timeout=8) == 0, 'ui-relay-nonzero-exit')
                    report['cleanup'].setdefault('uiRelayExits', []).append(child.returncode)
                for relay in relays:
                    relay.close()
    except BaseException as error:
        report['error'] = {'type': type(error).__name__,
                           'code': str(error) if isinstance(error, Failure) else 'private-stage-failed'}
        code = 1
    finally:
        if links is not None:
            try:
                links.close()
                report['cleanup']['vethAndNamespaceRemoved'] = True
            except Exception:
                report['cleanup']['vethAndNamespaceRemoved'] = False
                code = 1
    if code:
        report['status'] = 'failed'
    report['exit'] = code
    write_result(output, report)
    return code


def launch(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'runtime', 'sdk', 'tools', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.artifacts.resolve()
    require(output.is_dir() and not any(output.iterdir()) and output.stat().st_uid == os.getuid(),
            'artifacts-not-owned-empty-directory')
    app, runtime, sdk, tools = [p.resolve(strict=True) for p in
                                (args.app, args.runtime, args.sdk, args.tools)]
    source = Path(__file__).resolve().parents[3]
    node = '/tmp/host/node_modules/node/bin/node'
    require((runtime / 'node_modules/node/bin/node').is_file()
            and (runtime / 'gxde-host-runtime.json').is_file(), 'packaged-host-required')
    require((sdk / 'share/gxtk7/sdk-manifest.json').is_file(), 'gxtk7-sdk-required')
    command_line = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all',
                    '--cap-drop', 'ALL', '--cap-add', 'CAP_NET_ADMIN', '--cap-add', 'CAP_SYS_ADMIN',
                    '--clearenv', '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin',
                    '--symlink', 'usr/sbin', '/sbin', '--symlink', 'usr/lib', '/lib',
                    '--symlink', 'usr/lib64', '/lib64', '--dir', '/etc',
                    '--ro-bind', '/etc/fonts', '/etc/fonts', '--ro-bind', '/etc/os-release', '/etc/os-release',
                    '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache',
                    '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
                    '--tmpfs', '/dev/shm', '--ro-bind', str(source), '/tmp/product',
                    '--ro-bind', str(app), '/tmp/app/gxde-aios-desktop',
                    '--ro-bind', str(runtime), '/tmp/host', '--ro-bind', str(sdk), '/tmp/sdk',
                    '--ro-bind', str(tools), '/tmp/tools', '--bind', str(output), '/tmp/artifacts',
                    '--tmpfs', '/tmp/fixtures/gxde-aios-plugins']
    for part in ('node_modules', 'packages', 'package.json', 'gxde-host-runtime.json'):
        command_line += ['--ro-bind', str(runtime / part), '/tmp/fixtures/gxde-aios-plugins/' + part]
    for part in ('scripts', 'test'):
        command_line += ['--ro-bind', str(source / 'gxde-aios-plugins' / part),
                         '/tmp/fixtures/gxde-aios-plugins/' + part]
    command_line += ['--remount-ro', '/tmp/fixtures/gxde-aios-plugins']
    for directory in ('/tmp/work', '/tmp/work/home', '/tmp/work/run', '/tmp/work/tmp'):
        command_line += ['--dir', directory]
    env = {'PATH': '/tmp/tools/bin:/usr/bin:/bin:/usr/sbin:/sbin', 'HOME': '/tmp/work/home',
           'USERPROFILE': '/tmp/work/home', 'M9_TEST_HOME': '/tmp/work/home',
           'TMPDIR': '/tmp/work/tmp', 'XDG_RUNTIME_DIR': '/tmp/work/run',
           'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8', 'QT_SCALE_FACTOR': '1',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software',
           'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1', 'GTK_USE_PORTAL': '0',
           'QML_IMPORT_PATH': '/tmp/sdk/lib/qt6/qml:/tmp/tools/qml',
           'LD_LIBRARY_PATH': '/tmp/sdk/lib:/tmp/tools/lib',
           'XDG_CONFIG_DIRS': '/tmp/tools/etc/xdg', 'XDG_DATA_DIRS': '/tmp/tools/share:/usr/share',
           'GXDE_DSH_NODE': node, 'GXDE_DSH_CLI': '/tmp/host/node_modules/@deepseek-ai/dsh/lib/bin.js',
           'LIBGL_ALWAYS_SOFTWARE': '1',
           '__EGL_VENDOR_LIBRARY_FILENAMES': '/usr/share/glvnd/egl_vendor.d/50_mesa.json',
           'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
           'PYTHONDONTWRITEBYTECODE': '1', 'NO_PROXY': '*',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/tmp/no-system-bus',
           'CHAT_HOST_NODE': node, 'NET_OUTER_NS': os.readlink('/proc/self/ns/net')}
    for key, value in env.items():
        command_line += ['--setenv', key, value]
    # bwrap's initial netns precedes its final userns; create the writable test
    # netns in that final userns instead of attempting to alter its parent.
    command_line += ['--chdir', '/tmp/work', '--', '/usr/bin/unshare', '--net',
                     '/usr/bin/dbus-run-session', '--',
                     '/usr/bin/python3', '-B',
                     '/tmp/product/gxde-aios-desktop/tests/chat_hosts/net_reconnect.py', '--inside']
    identities = {'passwd': f'test:x:{os.getuid()}:{os.getgid()}:N02 synthetic:/tmp/work/home:/bin/sh\n',
                  'group': f'test:x:{os.getgid()}:\n',
                  'machine-id': '0123456789abcdef0123456789abcdef\n'}
    descriptors = []
    # Supply only a synthetic identity, never the device's user/password databases.
    for name, content in identities.items():
        fd = os.memfd_create('n02-' + name)
        os.write(fd, content.encode())
        os.lseek(fd, 0, os.SEEK_SET)
        descriptors.append(fd)
        command_line[1:1] = ['--ro-bind-data', str(fd), '/etc/' + name]
    with (output / 'first-hand.log').open('xb') as log:
        try:
            child = sp.Popen(command_line, stdout=log, stderr=log, start_new_session=True,
                             pass_fds=descriptors)
        finally:
            for fd in descriptors:
                os.close(fd)
        try:
            code = child.wait(timeout=180)
        except sp.TimeoutExpired:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=5)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
            code = 124
    (output / 'actual.exit').write_text(str(code) + '\n')
    print('N02-real-veth-reconnect: exit=' + str(code))
    return code


if __name__ == '__main__':
    os.umask(0o077)
    if len(sys.argv) == 4 and sys.argv[1] == '--relay':
        raise SystemExit(relay_worker(sys.argv[2], sys.argv[3]))
    raise SystemExit(inside() if sys.argv[1:] == ['--inside'] else launch(sys.argv[1:]))
