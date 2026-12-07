#!/usr/bin/env python3
"""Physical cancellation of real HTTP downloads in the service-backed shipping Portal."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import desktop as w
from attachments.portal_download import DownloadCases, DestinationWatch, facts, retain, snapshot
from attachments.verify import line, require

SCENE = 'cancel-download'
KEYBOARD_SCENE = 'confirm-keys'
KEYBOARD_ONLY = os.environ.get('W7_PORTAL_SCENE') == KEYBOARD_SCENE
TERMINALS = ('已取消下载：', '下载完成：', '下载失败：')
PREFIX = 96 * 1024 + 17


def fixture(tag, size):
    block = tag.encode('ascii') + b'\x00\xff\r\n' + bytes(range(256))
    copies, remainder = divmod(size, len(block))
    return block * copies + block[:remainder]


class Source(ThreadingHTTPServer):
    """One namespace-local socket; each accepted action owns two independent gates."""
    daemon_threads = False
    allow_reuse_address = False

    def __init__(self):
        self.lock = threading.RLock()
        self.receipts = []
        self.connections = 0
        self.stage = 'staging'
        self.stopping = threading.Event()
        self.plans = {}
        plans = ([('replace-complete', 'replacement.bin')] if KEYBOARD_ONLY else [
            ('fresh-cancel', 'sample.bin'), ('replace-cancel', 'replacement.bin'),
            ('after-cancel', 'sample.bin'), ('truncated', 'truncated.bin'), ('normal', 'normal.bin'),
            ('replace-complete', 'replacement.bin')])
        for index, (key, name) in enumerate(plans):
            self.plans[key] = {'name': name, 'body': fixture(key, 320 * 1024 + index * 257),
                               'prefix': threading.Event(), 'tail': threading.Event()}
        super().__init__(('127.0.0.1', 0), Request)
        self.thread = threading.Thread(target=self.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        self.thread.start()

    def url(self, name):
        return 'http://127.0.0.1:' + str(self.server_port) + '/' + name + '?w7=1#original-link'

    def get_request(self):
        connection, address = super().get_request()
        require(address[0] == '127.0.0.1', 'Source accepted a non-loopback peer')
        connection.settimeout(3)
        with self.lock:
            self.connections += 1
        return connection, address

    def mark(self):
        with self.lock:
            return {'connections': self.connections, 'requests': len(self.receipts)}

    def rows(self):
        with self.lock:
            return [dict(row) for row in self.receipts]

    def row(self, key):
        return next((row for row in self.rows() if row['case'] == key and row['accepted']), None)

    def record(self, row, event, **fields):
        with self.lock:
            row.update(fields)
            record = {'atNs': time.monotonic_ns(), 'event': event, **row}
            with (w.OUTPUT / 'source-events.jsonl').open('a', encoding='utf-8') as output:
                output.write(json.dumps(record, ensure_ascii=False) + '\n')

    def release(self, key, part):
        plan = self.plans[key]
        with self.lock:
            require(not plan[part].is_set(), 'A source gate was released twice')
            row = next(row for row in self.receipts if row['case'] == key and row['accepted'])
            self.record(row, part + '-released', **{part + 'ReleasedNs': time.monotonic_ns()})
            plan[part].set()

    def close(self):
        self.stopping.set()
        for plan in self.plans.values():
            plan['prefix'].set()
            plan['tail'].set()
        self.shutdown()
        self.server_close()
        self.thread.join(timeout=3)
        require(not self.thread.is_alive(), 'Owned HTTP listener did not stop')


class Request(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def gate(self, plan, part, row):
        while not plan[part].wait(.025):
            if self.server.stopping.is_set():
                return False
            if 'peerClosedNs' not in row and select.select([self.connection], [], [], 0)[0]:
                try:
                    peer = self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
                    if not peer:
                        self.server.record(row, 'peer-eof', peerClosedNs=time.monotonic_ns(), abortObservation='peer-eof')
                except (ConnectionResetError, BrokenPipeError):
                    self.server.record(row, 'peer-reset', peerClosedNs=time.monotonic_ns(), abortObservation='peer-reset')
                except BlockingIOError:
                    pass
        return not self.server.stopping.is_set()

    def send_bytes(self, raw, row):
        view = memoryview(raw)
        for offset in range(0, len(view), 16384):
            count = self.wfile.write(view[offset:offset + 16384])
            self.server.record(row, 'body-write', sentBytes=row['sentBytes'] + count)
        self.wfile.flush()

    def do_GET(self):
        self.respond()

    def do_HEAD(self):
        self.respond()

    def respond(self):
        source = self.server
        with source.lock:
            key = source.stage
            plan = source.plans.get(key)
            accepted = (self.command == 'GET' and plan is not None
                        and self.path == '/' + plan['name'] + '?w7=1'
                        and not any(row['case'] == key and row['accepted'] for row in source.receipts))
            row = {'sequence': len(source.receipts) + 1, 'case': key, 'accepted': accepted,
                   'method': self.command, 'path': self.path, 'peer': self.client_address[0],
                   'startedNs': time.monotonic_ns(), 'status': None, 'sentBytes': 0,
                   'outcome': 'serving', 'abortObservation': 'not-observed'}
            source.receipts.append(row)
            source.record(row, 'request-start')
        try:
            status = 200 if accepted else 409
            self.send_response(status)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(len(plan['body']) if accepted else 0))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            source.record(row, 'headers-sent', status=status,
                          advertisedLength=len(plan['body']) if accepted else 0)
            if not accepted:
                source.record(row, 'unexpected-request', outcome='unexpected-request')
                return
            if not self.gate(plan, 'prefix', row):
                source.record(row, 'cleanup-held-response', outcome='cleanup-held-response')
                return
            self.send_bytes(memoryview(plan['body'])[:PREFIX], row)
            source.record(row, 'prefix-sent', prefixSentNs=time.monotonic_ns())
            if not self.gate(plan, 'tail', row):
                source.record(row, 'cleanup-held-response', outcome='cleanup-held-response')
                return
            source.record(row, 'tail-attempt', tailAttemptNs=time.monotonic_ns())
            if key == 'truncated':
                # Deliberate EOF with a larger advertised Content-Length, not an HTTP error response.
                self.connection.shutdown(socket.SHUT_WR)
                source.record(row, 'truncated-eof', outcome='truncated-eof')
            else:
                self.send_bytes(memoryview(plan['body'])[PREFIX:], row)
                source.record(row, 'body-complete', outcome='body-complete')
        except OSError as error:
            source.record(row, 'socket-error', outcome='socket-error', socketError=type(error).__name__,
                          abortObservation=type(error).__name__)
        finally:
            source.record(row, 'response-ended', endedNs=time.monotonic_ns())
            self.close_connection = True


class UI(w.UI):
    def seed_legacy(self):
        # Keep Qt and the real DSH in the launcher's private HOME, as in remove_ack_x11.
        self.home = Path(os.environ['M9_TEST_HOME'])
        for key in ('HOME', 'USERPROFILE', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
            self.env[key] = os.environ[key]
        self.env['XDG_DATA_HOME'] = str(self.home / 'data')
        super().seed_legacy()

    def find(self, name, *, pid=None, action=False):
        if not action:
            return super().find(name, pid=pid)

        def control():
            # Qt tooltips can also implement Action. They are not the focusable control.
            nodes = [node for node in self.nodes(pid) if node.name == name and node.enabled
                     and node.states & (1 << 11) and 'Action' in node.interfaces and 'Text' not in node.interfaces]
            require(len(nodes) <= 1, 'Ambiguous usable Portal control: ' + name)
            return nodes[0] if nodes else None
        return self.wait(name, control)

    def buttons(self):
        return [node for node in self.accessibility.nodes(self.main.pid, role='push button')
                if node.visible and node.enabled and node.states & (1 << 11) and 'Action' in node.interfaces]

    def dialog_button(self, label):
        names = {'Save': '保存', 'Cancel': '取消'}

        def control():
            nodes = [node for node in self.buttons() if self.dialog_label(node) in (label, names[label])]
            require(len(nodes) <= 1, 'Ambiguous native dialog button: ' + label)
            return nodes[0] if nodes else None
        return self.wait('native dialog button ' + label, control, 5)

    def terminal_values(self):
        return sorted({value for node in self.nodes() for value in (node.name, node.text)
                       if value.startswith(TERMINALS)})

    def active(self, paths):
        wanted = {'正在下载：' + str(path) for path in paths}
        controls = {'取消下载：' + str(path) for path in paths}
        nodes = self.nodes()
        statuses = {value for node in nodes for value in (node.name, node.text) if value.startswith('正在下载：')}
        buttons = [node for node in self.buttons() if node.name.startswith('取消下载：')]
        require(statuses == wanted and {node.name for node in buttons} == controls and len(buttons) == len(paths),
                'Visible active transfers/cancel buttons differ from the expected live transfers')
        if paths:
            heading = self.find('内容工厂')
            for node in [*buttons, *(node for node in nodes if node.name in wanted or node.text in wanted)]:
                require(node.rect[0] >= heading.rect[0] and node.rect[1] > heading.rect[1],
                        'Live transfer controls are not in the visible content factory')
        return buttons

    def terminal(self, expected=None, *, failure=False):
        def observed():
            values = self.terminal_values()
            if failure:
                return values[0] if len(values) == 1 and values[0].startswith('下载失败：') and len(values[0]) > 5 else None
            return expected if values == [expected] else None
        return self.wait('dedicated download terminal notice', observed, 8)


class Cases(DownloadCases):
    def __init__(self, ui, source, watch, directories, result, initial_files):
        super().__init__(ui, source, watch, directories, result)
        self.verified_files = initial_files

    def menu(self, name, label, evidence):
        super().menu(self.source.url(name), label, evidence)

    def preserved(self, name):
        url = self.source.url(name)
        self.ui.action(url, '复制原文')
        self.ui.wait('unchanged staged URL on the clipboard', lambda: self.ui.clipboard().get('text') == url, 5)
        self.ui.wait('copy action superseded the previous terminal notice', lambda: not self.observed_notices(), 5)
        return {'original': url, 'physicalCopyReadbackEqual': True}

    def transition(self, phase):
        observed = {label: snapshot(path) for label, path in self.directories.items()}
        events = self.watch.drain()
        self.result.setdefault('destinationTransitions', []).append(
            {'phase': phase, 'files': observed, 'events': events})
        require(observed == self.verified_files, 'Destination inventory changed after the last verified outcome: ' + phase)
        require(not events, 'Intervening destination mutation after the last verified outcome: ' + phase)

    def begin(self, key, name):
        evidence = self.result['cases'][key] = {'status': 'running'}
        self.transition(key + '-before-original-copy')
        evidence['original'] = self.preserved(name)
        self.transition(key + '-after-original-copy')
        with self.source.lock:
            self.source.stage = key
        # Never adopt an observed inter-case file as an accepted baseline or silently drain its events.
        return {'network': self.source.mark(), 'files': self.verified_files}, evidence

    def exact_files(self, expected, phase):
        self.transition(phase)
        require(set(expected) == set(self.directories), 'Incomplete expected destination inventory')
        for label, files in expected.items():
            require(set(self.verified_files[label]) == set(files), 'Final destination contains a missing, temporary, or suffix file')
            for name, raw in files.items():
                require((self.directories[label] / name).read_bytes() == raw,
                        'Final destination bytes differ from the exact completed/original fixture: ' + name)
        self.result.setdefault('exactFinalChecks', []).append(
            {'phase': phase, 'files': self.verified_files,
             'expectedBytes': {label: {name: facts(raw) for name, raw in files.items()}
                               for label, files in expected.items()}})
        return self.verified_files

    def observed_notices(self):
        return sorted(set(self.ui.terminal_values()) | set(super().observed_notices()))

    def events(self, evidence, phase, published=None):
        events = self.watch.drain()
        evidence.setdefault('destinationEvents', []).extend(dict(event, phase=phase) for event in events)
        for event in events:
            if event['name'] in self.verified_files[event['directory']]:
                require(published == (event['directory'], event['name']) and event['events'] == ['moved-to'],
                        'A later action touched a previously verified file without completed replacement')
        return events

    def files(self, evidence, phase):
        observed = {key: snapshot(path) for key, path in self.directories.items()}
        evidence.setdefault('fileSnapshots', {})[phase] = observed
        return observed

    def receipt(self, state, key, *, ended=False):
        def observed():
            row = self.source.row(key)
            return row if row and row['status'] == 200 and (not ended or 'endedNs' in row) else None
        row = self.ui.wait('owned HTTP receipt for ' + key, observed, 6)
        require(self.source.mark() == {'connections': state['network']['connections'] + 1,
                                       'requests': state['network']['requests'] + 1},
                'One accepted action did not make exactly one GET/connection (retry or duplicate)')
        require(row['method'] == 'GET' and row['path'] == '/' + self.source.plans[key]['name'] + '?w7=1',
                'The accepted download changed its original HTTP source')
        return row

    def writable_outputs(self):
        result = []
        for fd in (Path('/proc') / str(self.ui.main.pid) / 'fd').iterdir():
            try:
                target = os.readlink(fd)
                if not any(target.startswith(str(path) + '/') for path in self.directories.values()):
                    continue
                flags = next(line.split()[1] for line in (fd.parent.parent / 'fdinfo' / fd.name).read_text().splitlines()
                             if line.startswith('flags:'))
                if int(flags, 8) & os.O_ACCMODE and stat.S_ISREG(fd.stat().st_mode):
                    result.append((fd, target))
            except FileNotFoundError:
                continue  # A real descriptor can close between these read-only observations.
        return result

    def partial(self, state, evidence, key, destination):
        row = self.receipt(state, key)
        self.ui.wait('active status after accepted GET', lambda: any(
            node.name == '正在下载：' + str(destination) or node.text == '正在下载：' + str(destination)
            for node in self.ui.nodes()))
        self.ui.active([destination])
        require(not self.source.plans[key]['tail'].is_set(), 'Tail escaped its independent gate')
        self.source.release(key, 'prefix')
        self.ui.wait('server prefix write', lambda: self.source.row(key).get('prefixSentNs'))
        body = self.source.plans[key]['body']

        def received():
            for fd, target in self.writable_outputs():
                raw = fd.read_bytes()
                if raw and raw == body[:len(raw)]:
                    require(len(raw) <= PREFIX < len(body), 'Unreleased tail appeared in the client temporary file')
                    return {'fd': fd.name, 'target': target, 'receivedPrefixBytes': len(raw),
                            **retain(w.OUTPUT, 'readback/' + key + '-partial.bin', raw)}
            return None
        evidence['clientPartialReadback'] = self.ui.wait('independent readback of received partial bytes', received, 6)
        # Clearing selection is a real UI action, not a model or accessibility mutation.
        self.ui.clear_selection()
        require(not self.ui.checked(), 'Selection did not clear')
        self.ui.active([destination])
        current = self.files(evidence, 'partial')
        directory = next(name for name, path in self.directories.items() if path == destination.parent)
        previous = state['files'][directory].get(destination.name)
        require(current[directory].get(destination.name) == previous, 'An incomplete body was published to the requested path')
        if previous is not None:
            evidence['oldFileDuringPartial'] = retain(w.OUTPUT, 'readback/' + key + '-old-during.bin', destination.read_bytes())
        require(not self.ui.terminal_values(), 'Incomplete transfer showed a terminal notice')
        evidence['partialReceipt'] = self.source.row(key)
        evidence['selectionIndependent'] = True
        evidence['partialScreen'] = self.ui.capture(key + '-partial-unselected')
        self.events(evidence, 'partial')

    def untouched(self, state, evidence, phase, destination):
        require(self.files(evidence, phase) == state['files'], 'Cancelled/failed download changed a final file or left a temporary/suffix')
        require(not self.writable_outputs(), 'Cancelled/failed download retained an open writable destination')
        self.events(evidence, phase)
        directory = next(name for name, path in self.directories.items() if path == destination.parent)
        require(not any(event['directory'] == directory and event['name'] == destination.name
                        for event in evidence['destinationEvents']), 'Cancelled/failed action touched the published destination')

    def cancel(self, state, evidence, key, destination):
        require(self.source.row(key)['sentBytes'] == PREFIX and not self.source.plans[key]['tail'].is_set(),
                'Cancellation was not during the held incomplete HTTP stream')
        button, = self.ui.active([destination])
        evidence['cancelAction'] = {'atNs': time.monotonic_ns(), 'name': button.name,
                                    'role': 'push button', 'rect': list(button.rect)}
        self.ui.click_node(button)
        evidence['notice'] = self.ui.terminal('已取消下载：' + str(destination))
        evidence['cancelObservedNs'] = time.monotonic_ns()
        self.ui.active([])
        self.untouched(state, evidence, 'after-cancel', destination)
        self.hold_notice(evidence['notice'], [], state['files'], .35)
        evidence['cancelledReceipt'] = self.source.row(key)
        evidence['cancelScreen'] = self.ui.capture(key + '-cancelled-tail-held')
        if destination.exists():
            evidence['oldFileAfterCancel'] = retain(w.OUTPUT, 'readback/' + key + '-old-after.bin', destination.read_bytes())
        evidence['status'] = 'passed'

    def hold_notice(self, notice, active, files, duration):
        deadline = time.monotonic() + duration
        samples = 0
        while True:
            self.ui.active(active)
            require(self.ui.terminal_values() == ([notice] if notice else []), 'A late callback replaced the current terminal state')
            require({key: snapshot(path) for key, path in self.directories.items()} == files,
                    'A held/cancelled transfer published or changed a destination')
            samples += 1
            if time.monotonic() >= deadline:
                return samples
            time.sleep(.05)

    def complete(self, state, evidence, key, destination):
        self.source.release(key, 'tail')
        evidence['notice'] = self.ui.terminal('下载完成：' + str(destination))
        self.ui.active([])
        row = self.receipt(state, key, ended=True)
        require(row['outcome'] == 'body-complete' and row['sentBytes'] == row['advertisedLength'], 'Source did not finish the complete accepted body')
        raw = destination.read_bytes()
        require(raw == self.source.plans[key]['body'], 'Independent target readback differs from this transfer’s bytes')
        evidence['readback'] = retain(w.OUTPUT, 'readback/' + key + '-complete.bin', raw)
        actual = self.files(evidence, 'complete')
        expected = {label: dict(files) for label, files in state['files'].items()}
        directory = next(name for name, path in self.directories.items() if path == destination.parent)
        expected[directory][destination.name] = actual[directory][destination.name]
        require(actual == expected, 'Completion changed another file or left a temporary/suffix output')
        evidence['stableSamples'] = self.hold_notice(evidence['notice'], [], actual, .4)
        previous = state['files'][directory].get(destination.name)
        self.events(evidence, 'complete', (directory, destination.name) if previous is not None else None)
        published = [event for event in evidence['destinationEvents']
                     if event['directory'] == directory and event['name'] == destination.name]
        require(sum(label in ('create', 'moved-to') for event in published for label in event['events']) == 1,
                'Expected exactly one atomic publication of the accepted final path')
        require(not any(set(event['events']) & {'modify', 'delete', 'moved-from'} for event in published),
                'Published final file was modified, removed, or republished')
        if previous is not None:
            require(len(published) == 1 and published[0]['events'] == ['moved-to']
                    and actual[directory][destination.name]['inode'] != previous['inode'],
                    'Replacement did not commit with one final atomic rename after the complete response')
            evidence['atomicReplacement'] = {'targetEvents': published, 'newInode': True, 'completeResponseVerified': True}
        evidence['publicationCount'] = 1
        self.verified_files = expected
        evidence['sourceReceipt'] = row
        evidence['screen'] = self.ui.capture(key + '-complete')
        evidence['status'] = 'passed'


class Proof(w.Proof):
    def __init__(self, report):
        super().__init__(report)
        self.source = self.watch = None
        self.directories = {}

    def prepare_display(self):
        require(os.environ.get('W7_PORTAL_SCENE') in (SCENE, KEYBOARD_SCENE) and os.environ.get('W7_GEOMETRY') == '0',
                'Only a dedicated isolated download confirmation scene may run')
        require(os.environ.get('M9_LANE') == '/mnt' and os.environ.get('HOME') == os.environ.get('M9_TEST_HOME') == '/mnt/profile/home'
                and os.environ.get('DSH_HOME') == '/mnt/profile/dsh', 'Private HOME/DSH_HOME contract differs')
        require('WAYLAND_DISPLAY' not in os.environ and 'GXDE_DSH_LAUNCH_URL' not in os.environ,
                'Inherited desktop or launch capability is forbidden')
        current = w.process(os.getpid())
        for kind in ('user', 'net', 'mnt', 'pid'):
            require(os.readlink('/proc/self/ns/' + kind) != os.environ['W3_OUTER_' + kind.upper()], 'Private namespace attestation failed')
        require({name for _, name in socket.if_nameindex()} == {'lo'}, 'Network is not private loopback-only')
        for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
            path = Path(os.environ[key]).resolve(strict=True)
            require(path.is_relative_to(w.PROFILE) and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077,
                    'Private profile directory escaped its lane')
        mounts = [row.split() for row in Path('/proc/self/mountinfo').read_text().splitlines()]
        for path in ('/mnt/source', '/mnt/runtime', '/mnt/qt', '/mnt/helpers'):
            mount, = [row for row in mounts if row[4] == path]
            require('ro' in mount[5].split(','), 'Source/runtime/build input is not mounted read-only')
        display = re.fullmatch(r':([0-9]+)(?:\.0)?', os.environ.get('DISPLAY', ''))
        require(display is not None, 'xvfb-run did not supply a local private display')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.connect(b'\0/tmp/.X11-unix/X' + display[1].encode())
            pid, uid, _ = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        xvfb = w.process(pid)
        require(xvfb and uid == os.getuid() and Path(xvfb['exe']).name == 'Xvfb' and xvfb['namespaces'] == current['namespaces'],
                'Display is not this sandbox’s private Xvfb')
        os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(pid)
        commands = w.RecordedCommands(self.report)
        commands.run('xdpyinfo')
        wm = self.children.start(['openbox', '--sm-disable'])
        deadline = time.monotonic() + 5
        while 'window id #' not in commands.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
            require(wm.poll() is None and time.monotonic() < deadline, 'Private window manager did not initialize')
            time.sleep(.04)
        address = 'unix:path=' + str(w.PROFILE / 'x11/access-bus')
        bus = self.children.start(['dbus-daemon', '--session', '--nofork', '--nopidfile', '--address=' + address, '--print-address=1'], protocol=True)
        observed = line(bus.stdout.fileno(), 4)
        require(observed.startswith(address), 'Accessibility bus is not private')
        os.environ['AT_SPI_BUS_ADDRESS'] = observed
        commands.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', observed)
        self.report['isolation'] = {'process': current, 'xvfb': xvfb, 'display': os.environ['DISPLAY'],
                                    'network': 'private loopback only; one HTTP source bound to port 0',
                                    'launcher': 'bwrap, dbus-run-session, xvfb-run -a', 'suppliedTarget': os.environ['W3_APP']}
        w.save(w.OUTPUT / 'isolation.json', self.report['isolation'])

    def unchanged(self, host, phase):
        view = host.observe(phase)
        require(view['snapshot'] == self.baseline, 'A download changed authoritative business items or their revision')
        require(w.business_storage() == self.storage, 'A download rewrote authoritative business storage')
        require(not any(row['source'] == 'qt' and row['path'] == w.ROUTE and row['method'] == 'POST'
                        and row.get('op') != 'bytes' and row['order'] > self.request_order for row in view['requests']),
                'Download actions issued a staging business mutation')
        self.ui.legacy_unchanged(phase)

    def key_receipts(self, cases, state, evidence, target):
        observation = {'atNs': time.monotonic_ns(), 'sourceCounts': self.source.mark(),
                       'files': {label: snapshot(path) for label, path in self.directories.items()},
                       'writeEvents': self.watch.drain()}
        evidence['postKey'] = observation
        require(observation['sourceCounts'] == state['network'] and observation['files'] == state['files']
                and not observation['writeEvents'], 'The key changed a destination or started HTTP')
        observation['targetReadback'] = retain(w.OUTPUT, 'readback/' + self.source.stage + '-post-key.bin', target.read_bytes())
        observation['stableNoEffects'] = cases.quiet(state)
        observation['screen'] = self.ui.capture(self.source.stage + '-after-key')

    def complete_replacement(self, cases, host, replacement, old):
        ui = self.ui
        key = 'replace-complete'
        state, evidence = cases.begin(key, 'replacement.bin')
        evidence['before'] = state
        cases.picker('replacement.bin', str(replacement), state, evidence)
        cases.accept_picker(state, evidence, replace=True)
        evidence['overwrite']['acceptedButton'] = cases.button('替换')
        cases.dialog_closed('确认替换下载文件')
        evidence['focusReturned'] = cases.focus_returned(evidence)
        cases.partial(state, evidence, key, replacement)
        require(replacement.read_bytes() == old, 'Partial replacement modified the completed original')
        cases.complete(state, evidence, key, replacement)
        self.unchanged(host, 'replacement-completed')

    def run(self):
        host = self.start_host('present')
        ui = self.ui = UI(self.children, self.report)
        ui.launch(host)
        downloads = ui.home / 'Downloads'
        targets = (ui.work / ('long-target-' + 'folder-' * 25) / ('nested-' + 'folder-' * 25)
                   / ('final-' + 'folder-' * 25)) if KEYBOARD_ONLY else ui.work / 'targets'
        downloads.mkdir(mode=0o700)
        targets.mkdir(mode=0o700, parents=True)
        self.directories = {'downloads': downloads, 'targets': targets}
        old = fixture('original-completed-file', 8193)
        replacement = targets / ('existing-' + 'name-' * 30 + '.bin' if KEYBOARD_ONLY else 'existing.bin')
        replacement.write_bytes(old)
        self.report['originalFile'] = retain(w.OUTPUT, 'inputs/original-completed.bin', old)
        initial_files = {label: snapshot(path) for label, path in self.directories.items()}
        self.watch = DestinationWatch()
        for label, directory in self.directories.items():
            self.watch.add(directory, label)
        source = self.source = Source()
        self.report['source'] = {'address': '127.0.0.1', 'port': source.server_port,
                                 'fixtures': {key: retain(w.OUTPUT, 'inputs/' + key + '.bin', plan['body'])
                                              for key, plan in source.plans.items()}}
        for name in dict.fromkeys(plan['name'] for plan in source.plans.values()):
            url = source.url(name)
            ui.stage_text(url, url)
        require(source.mark() == {'connections': 0, 'requests': 0}, 'Staging synthetic links fetched a download source')
        before = host.observe('before-downloads')
        self.baseline, self.storage = before['snapshot'], w.business_storage()
        self.request_order = before['requests'][-1]['order']
        self.report['businessBefore'] = {'snapshot': self.baseline, 'storage': self.storage}
        cases = Cases(ui, source, self.watch, self.directories, self.report, initial_files)
        for key, choice in (('confirm-default-enter', 'Return'), ('confirm-keypad-enter', 'KP_Enter'),
                            ('confirm-cancel', '取消'), ('confirm-escape', 'Escape'), ('confirm-window-close', 'alt+F4')):
            state, evidence = cases.begin(key, 'replacement.bin')
            evidence['before'] = state
            cases.picker('replacement.bin', str(replacement), state, evidence)
            cases.accept_picker(state, evidence, replace=True)
            evidence['overwrite']['choice'] = choice
            require(ui.find('已有下载文件').text == str(replacement), 'The complete target path is not exposed as plain text')
            if choice in ('Return', 'KP_Enter'):
                window = cases.dialog('确认替换下载文件')
                cancel = cases.focused('取消')
                require(cancel is not None and cancel.visible and cancel.states & (1 << 11),
                        'The single keyboard action must begin on visible cancellation')
                evidence['keyTarget'] = {'sequence': choice, 'pid': ui.main.pid, 'window': window,
                                         'cancelControl': {'name': cancel.name, 'rect': list(cancel.rect), 'focused': True}}
            if choice == '取消':
                cases.button(choice)
            else:
                if choice == 'alt+F4':
                    xid = evidence['overwrite']['window']['xid']
                    require(ui.commands.text('xdotool', 'getactivewindow').strip() == xid
                            and 'WM_DELETE_WINDOW' in ui.commands.text('xprop', '-id', xid, 'WM_PROTOCOLS'),
                            'Close gesture must reach this active managed confirmation')
                    evidence['overwrite']['closeProtocol'] = 'WM_DELETE_WINDOW via Openbox Alt+F4'
                ui.key(choice)
            if choice in ('Return', 'KP_Enter'):
                self.key_receipts(cases, state, evidence, replacement)
            cases.dialog_closed('确认替换下载文件')
            if choice in ('Return', 'KP_Enter'):
                evidence['overwrite']['enterDisposition'] = 'cancelled'
            cases.cancelled(state, evidence)
            require(replacement.read_bytes() == old, 'Declining confirmation changed the completed target')
            evidence['readback'] = retain(w.OUTPUT, 'readback/' + key + '-old.bin', replacement.read_bytes())
            self.unchanged(host, key)

        if KEYBOARD_ONLY:
            state, evidence = cases.begin('path-return-inert', 'replacement.bin')
            evidence['before'] = state
            cases.picker('replacement.bin', str(replacement), state, evidence)
            cases.accept_picker(state, evidence, replace=True)
            field = ui.find('已有下载文件')
            require(field.text == str(replacement) and len(field.text) > 500, 'Long path was shortened or changed')
            ui.click_node(field)
            ui.wait('long path text has focus', lambda: cases.focused('已有下载文件'), 5)
            evidence['pathFocused'] = {'name': field.name, 'completeTextEqual': True, 'characters': len(field.text)}
            ui.key('Return')
            self.key_receipts(cases, state, evidence, replacement)
            require(cases.dialog('确认替换下载文件')['xid'] == evidence['overwrite']['window']['xid'],
                    'Return outside cancellation dismissed or replaced the prompt')
            require(ui.find('已有下载文件').text == str(replacement), 'Return modified the read-only long target')
            evidence['cleanupChoice'] = cases.button('取消')
            cases.dialog_closed('确认替换下载文件')
            cases.cancelled(state, evidence)
            self.unchanged(host, 'path-return-inert')
            self.complete_replacement(cases, host, replacement, old)
            require([row['case'] for row in source.rows()] == ['replace-complete']
                    and source.mark() == {'connections': 1, 'requests': 1}, 'Keyboard scene made an unconfirmed or repeated GET')
            expected_files = {'downloads': {}, 'targets': {replacement.name: source.plans['replace-complete']['body']}}
            self.report['finalFiles'] = cases.exact_files(expected_files, 'keyboard-before-shutdown')
            self.report['sourceReceipts'] = source.rows()
            w.save(w.OUTPUT / 'source-receipts.json', source.rows())
            ui.close_qt()
            host.close()
            cases.exact_files(expected_files, 'keyboard-after-shutdown')
            require(source.mark() == {'connections': 1, 'requests': 1}, 'Keyboard-scene shutdown replayed a request')
            return

        cancelled = []
        for key, name, destination in (('fresh-cancel', 'sample.bin', downloads / 'sample.bin'),
                                       ('replace-cancel', 'replacement.bin', replacement)):
            state, evidence = cases.begin(key, name)
            evidence['before'] = state
            if key == 'replace-cancel':
                cases.picker(name, str(destination), state, evidence)
                cases.accept_picker(state, evidence, replace=True)
                evidence['overwrite']['acceptedButton'] = cases.button('替换')
                cases.dialog_closed('确认替换下载文件')
            else:
                cases.menu(name, '下载', evidence)
            cases.partial(state, evidence, key, destination)
            cases.cancel(state, evidence, key, destination)
            cancelled.append((key, state, evidence, destination))
            self.unchanged(host, key)
        require(replacement.read_bytes() == old, 'Explicit overwrite cancellation did not preserve the original bytes')

        key = 'after-cancel'
        state, evidence = cases.begin(key, 'sample.bin')
        evidence['before'] = state
        require(all(not source.plans[old_key]['tail'].is_set() for old_key, *_ in cancelled), 'Cancelled source tails were released too early')
        cases.menu('sample.bin', '下载', evidence)
        destination = downloads / 'sample.bin'
        cases.partial(state, evidence, key, destination)
        current_files = cases.files(evidence, 'before-late-tails')
        for old_key, _, old_evidence, _ in cancelled:
            source.release(old_key, 'tail')
            old_evidence['lateReceipt'] = ui.wait('late cancelled response ended', lambda old_key=old_key:
                                                (row if (row := source.row(old_key)) and 'endedNs' in row else None), 6)
            ui.active([destination])
            require(not ui.terminal_values(), 'Old completion/cancellation/failure replaced the new in-flight state')
        evidence['lateTailStableSamples'] = cases.hold_notice(None, [destination], current_files, .4)
        evidence['lateTailScreen'] = ui.capture('old-tails-released-new-tail-held')
        cases.events(evidence, 'late-tails')
        cases.complete(state, evidence, key, destination)
        current = source.row(key)
        for old_key, _, old_evidence, old_destination in cancelled:
            previous = source.row(old_key)
            require(previous['prefixSentNs'] < old_evidence['cancelAction']['atNs'] < old_evidence['cancelObservedNs']
                    < current['startedNs'] <= current['prefixSentNs'] < previous['tailReleasedNs']
                    <= previous['tailAttemptNs'] < previous['endedNs'] < current['tailReleasedNs'],
                    'Cancellation/new-start/late-tail directionality was not demonstrated')
            old_evidence['lateReceipt'] = previous
            old_evidence['afterLateReleaseReadback'] = (retain(w.OUTPUT, 'readback/' + old_key + '-after-late.bin', old_destination.read_bytes())
                                                       if old_destination.exists() else {'absent': True})
        require(replacement.read_bytes() == old, 'A late cancelled replacement overwrote the original file')
        self.unchanged(host, 'late-tails-and-new-completion')

        key = 'truncated'
        state, evidence = cases.begin(key, 'truncated.bin')
        evidence['before'] = state
        destination = downloads / 'truncated.bin'
        cases.menu('truncated.bin', '下载', evidence)
        cases.partial(state, evidence, key, destination)
        source.release(key, 'tail')
        evidence['notice'] = ui.terminal(failure=True)
        ui.active([])
        row = cases.receipt(state, key, ended=True)
        require(row['outcome'] == 'truncated-eof' and row['status'] == 200 and row['sentBytes'] == PREFIX < row['advertisedLength'],
                'Failure control was not a genuinely truncated Content-Length response')
        cases.untouched(state, evidence, 'failed', destination)
        evidence['stableSamples'] = cases.hold_notice(evidence['notice'], [], state['files'], .35)
        evidence['sourceReceipt'] = row
        evidence['screen'] = ui.capture('truncated-failure-not-cancel')
        evidence['status'] = 'passed'
        self.unchanged(host, 'truncated-failure')

        key = 'normal'
        state, evidence = cases.begin(key, 'normal.bin')
        evidence['before'] = state
        destination = downloads / 'normal.bin'
        cases.menu('normal.bin', '下载', evidence)
        cases.partial(state, evidence, key, destination)
        cases.complete(state, evidence, key, destination)
        self.unchanged(host, 'normal-completion')

        self.complete_replacement(cases, host, replacement, old)

        require([row['case'] for row in source.rows()] == list(source.plans) and all(row['accepted'] for row in source.rows()),
                'Observed requests differ from the intentional accepted actions')
        expected_files = {'downloads': {'sample.bin': source.plans['after-cancel']['body'],
                                        'normal.bin': source.plans['normal']['body']},
                          'targets': {replacement.name: source.plans['replace-complete']['body']}}
        stable = cases.exact_files(expected_files, 'before-cold-shutdown')
        network = {'connections': len(source.plans), 'requests': len(source.plans)}
        require(source.mark() == network, 'Final source activity differs from the intentional downloads')
        self.report['finalFiles'] = stable
        self.report['sourceReceipts'] = source.rows()
        w.save(w.OUTPUT / 'source-receipts.json', source.rows())
        ui.close_qt()
        cases.exact_files(expected_files, 'after-cold-shutdown')
        ui.launch(host)
        self.report['coldReopenSamples'] = cases.hold_notice(None, [], stable, .4)
        cases.exact_files(expected_files, 'after-cold-reopen')
        require(source.mark() == network, 'Cold reopen replayed a download')
        self.unchanged(host, 'cold-reopen-no-replay')
        self.report['coldReopenScreen'] = ui.capture('cold-reopen-no-active-or-terminal-download')
        state, evidence = cases.begin('confirm-owner-modal', 'replacement.bin')
        evidence['before'] = state
        cases.picker('replacement.bin', str(replacement), state, evidence)
        cases.accept_picker(state, evidence, replace=True)
        cases.modal_owner_close(state, evidence)
        self.unchanged(host, 'confirmation-owner-modal')
        cases.exact_files(expected_files, 'after-blocked-owner-close')
        ui.close_qt()
        host.close()
        cases.exact_files(expected_files, 'after-final-shutdown')
        require(source.mark() == network, 'Final shutdown replayed a download')

    def failure_evidence(self):
        super().failure_evidence()
        if self.source is not None:
            self.report['sourceReceipts'] = self.source.rows()
            w.save(w.OUTPUT / 'source-receipts.json', self.source.rows())
        for label, directory in self.directories.items():
            try:
                w.save(w.OUTPUT / ('failure-files-' + label + '.json'), snapshot(directory))
            except Exception as error:
                self.report.setdefault('observationErrors', []).append({'kind': label, 'type': type(error).__name__})

    def cleanup(self):
        operations = [('processes', super().cleanup)]
        if self.source is not None:
            operations.append(('http-source', self.source.close))
        if self.watch is not None:
            operations.append(('destination-watch', self.watch.close))
        for kind, cleanup in operations:
            try:
                cleanup()
            except Exception as error:
                self.report['cleanupErrors'].append({'kind': kind, 'type': type(error).__name__})
        if self.source is not None:
            self.report['sourceReceiptsAfterCleanup'] = self.source.rows()
            w.save(w.OUTPUT / 'source-receipts-after-cleanup.json', self.source.rows())


def main():
    os.umask(0o077)
    report = {'test': 'portal_download_cancel_x11', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'children': [], 'cases': {}, 'cleanupErrors': [],
              'limitations': [
                  'Only synthetic loopback HTTP and private destinations are covered; no external network or TLS.',
                  'Socket writes count local-kernel acceptance, not consumption; client partial bytes are independently read through /proc/PID/fd.',
                  'Peer EOF/reset is recorded when observable, not assumed; late callback isolation is judged by real UI and filesystem outcomes.',
                  'Button identity/role/state is asserted via read-only AT-SPI; rendered button glyphs are retained in raw screenshots, not OCR-validated.',
                  'This window witness cannot time the internal synchronous cancel return; the native LinkDownload test covers that contract.'
              ]}
    proof = Proof(report)
    try:
        for name in ('snapshots', 'inputs', 'readback'):
            (w.OUTPUT / name).mkdir(mode=0o700)
        w.save(w.OUTPUT / 'result.json', report)
        try:
            proof.prepare_display()
            proof.run()
        except Exception:
            proof.failure_evidence()
            raise
        finally:
            proof.cleanup()
        require(not report['cleanupErrors'] and not any(child.get('forcedKill') for child in report['children']),
                'An owned process failed orderly cleanup')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__, 'message': str(error) if isinstance(error, AssertionError)
                           else 'Private download cancellation acceptance failed; see actions, source receipts and child exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'status': report['status'], 'evidence': 'result.json'})
    print(marker, report['test'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
