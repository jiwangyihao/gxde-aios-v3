#!/usr/bin/env python3
"""F022: shipping --chat owns, restarts and stops its real pinned dsh web child.

Run only after integration:
  python3 -B tests/owned_restart_x11.py --app <ELF> --artifacts <empty-directory>

Requires Linux user/mount/network/PID namespaces, procfs, Xvfb/Openbox, xdotool,
xprop, xdpyinfo, dbus-run-session/dbus-daemon, Python dbus and Pillow. Node/CLI
come from GXDE_DSH_NODE/GXDE_DSH_CLI or the sibling managed installation; optional
--node/--cli override those paths. The formal $DSH_HOME/cordis.patch.yml changes
only the private profile. Production still launches the unwrapped command:
  node @deepseek-ai/dsh/lib/bin.js web --no-open --host 127.0.0.1 --port 0

W1's fixed public phrase, real streaming receiver, native session operations and
stop journey are reused, not its old matrix or external-restart acceptance.
Only the UI can restart the owned child. The observer has no lifecycle command.
No connected remote machine is claimed: a non-loopback HTTPS form is exercised
with no route out of the private network, while an actual external CLI stays up.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import http.client
import importlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
W1 = HERE.parent.parent / 'contracts/checks/session-scope'
sys.path.insert(0, str(W1))
import owned_cli
from lifecycle import Chat, _private_environment, boot_display, require

previous = importlib.import_module('background-reopen')
ROOT = Path('/tmp/g')
START, RESTART, STOP = '启动本机引擎', '重启本机引擎', '停止本机引擎'
CONTROLS = (START, RESTART, STOP)
TITLE = 'Stopped garden'
PRODUCTION_ARGS = ['web', '--no-open', '--host', '127.0.0.1', '--port', '0']


def observations(home):
    path = home / 'observations.jsonl'
    return [json.loads(line) for line in path.read_bytes().splitlines() if line] if path.exists() else []


def mounts(home):
    return [row for row in observations(home) if row['kind'] == 'observer-mounted']


def digest_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def process_identity(pid, args, parent, *, production=True):
    proc = Path('/proc') / str(pid)
    fields = (proc / 'stat').read_text().rsplit(') ', 1)[1].split()
    argv = (proc / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
    require(int(fields[1]) == parent, 'CLI parent does not match its actual process owner')
    require((proc / 'exe').resolve() == args.node, 'CLI is not the pinned Node executable')
    require(len(argv) >= 3 and Path(os.fsdecode(argv[1])).resolve() == args.cli,
            'CLI is not the installed @deepseek-ai/dsh/lib/bin.js')
    if production:
        require([os.fsdecode(value) for value in argv[2:]] == PRODUCTION_ARGS,
                'Owned launch must use the unmodified production command, with no test flags/wrapper')
    return {'pid': pid, 'parentPid': parent, 'startTicks': int(fields[19]),
            'executable': str(args.node), 'cli': str(args.cli),
            'productionArguments': PRODUCTION_ARGS if production else None}


def gone(identity):
    try:
        fields = (Path('/proc') / str(identity['pid']) / 'stat').read_text().rsplit(') ', 1)[1].split()
    except FileNotFoundError:
        return True
    return int(fields[19]) != identity['startTicks']


class NativeReader:
    """Stock user authentication and read RPCs; setup create/rename only before stop."""
    observations = owned_cli.CLIHost.observations
    history = owned_cli.CLIHost.history
    new = owned_cli.CLIHost.new

    def __init__(self, home, rx, mounted):
        self.home, self.rx = home, rx
        self.pid, self.generation = mounted['pid'], mounted['generation']
        self.log = home / 'observations.jsonl'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(4)
            channel.connect(str(home / f'observer-{self.pid}.sock'))
            owner, uid, _ = struct.unpack('3i', channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
            require(owner == self.pid and uid == os.getuid(), 'Observer socket belongs to another process')
            channel.sendall(b'login\n')
            raw = bytearray()
            while b'\n' not in raw:
                chunk = channel.recv(4096)
                require(chunk and len(raw) + len(chunk) < 16384, 'Observer login handoff did not complete')
                raw.extend(chunk)
        ready = json.loads(raw)
        require(ready['pid'] == self.pid and ready['generation'] == self.generation,
                'Observer generation differs from the mounted real CLI')
        self.url = ready['launchUrl']  # Memory only; never an artifact, subprocess argument or diagnostic.
        endpoint = urlsplit(self.url)
        require(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1'
                and endpoint.port and not endpoint.username, 'Observer did not identify the private loopback Host')
        self.port = endpoint.port
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=6)
        try:
            connection.request('GET', (endpoint.path or '/') + '?' + endpoint.query)
            response = connection.getresponse()
            self._cookie = next((value.split(';')[0] for key, value in response.getheaders()
                                 if key.lower() == 'set-cookie' and value.startswith('dsh-auth-')), None)
            response.read(65536)
            require(response.status in (302, 303) and self._cookie, 'Stock user authentication failed')
        finally:
            connection.close()
        self.setup = True

    def rpc(self, method, args):
        allowed = {'session/list', 'session/events'}
        if self.setup:
            allowed.update(('session/create', 'session/rename'))
        require(method in allowed, 'Observer attempted a non-read operation after fixture setup')
        rpc_id = str(uuid4())
        body = {'type': 'client-request', 'rpcId': rpc_id, 'method': method, 'payload': {'args': args}}
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=8)
        try:
            connection.request('POST', '/api/' + method, json.dumps(body), {
                'Content-Type': 'application/json', 'Accept': 'application/json',
                'Cookie': self._cookie, 'X-W4-Observer': 'read-only',
            })
            response = connection.getresponse()
            raw = response.read(2 * 1024 * 1024)
            require(response.status == 200, 'Authenticated native read/setup RPC was rejected')
            value = json.loads(raw)
            require(value.get('rpcId') == rpc_id and value.get('result', {}).get('ok') is True,
                    'Native read/setup RPC did not return success')
            return value['result']['value']
        finally:
            connection.close()

    def inventory(self):
        rows = self.rpc('session/list', {'_request': {}})['items']
        require(len({row['sessionId'] for row in rows}) == len(rows), 'Native inventory contains duplicate identities')
        return [{'sessionId': row['sessionId'], 'running': row['running']} for row in rows]

    def unauthenticated_inventory(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=6)
        try:
            body = {'type': 'client-request', 'rpcId': str(uuid4()), 'method': 'session/list',
                    'payload': {'args': {'_request': {}}}}
            connection.request('POST', '/api/session/list', json.dumps(body), {
                'Content-Type': 'application/json', 'X-W4-Observer': 'read-only',
            })
            response = connection.getresponse()
            response.read(65536)
            require(response.status in (401, 403), 'Native inventory was exposed without user authentication')
            return response.status
        finally:
            connection.close()


def counts(host):
    rows = host.observations()
    rpc = Counter(row['method'] for row in rows if row['kind'] == 'rpc')
    events = Counter(row['type'] for row in rows if row['kind'] == 'event')
    return {'prompts': rpc['prompt'], 'cancels': rpc['cancel'],
            'replies': rpc['event-reply'] + rpc['question-reply'],
            'modelReceipts': len(host.rx.arrivals),
            'modelCalls': sum(row['kind'] == 'model-call' for row in rows),
            'toolExecutions': sum(row['kind'] == 'tool-body' for row in rows),
            'userRecords': events['user/message'], 'toolCalls': events['tool/call'],
            'toolResults': events['tool/result'], 'approvalsAsked': events['approval/asked'],
            'approvalsDecided': events['approval/decided']}


def desktop_inventory_reads(home, generation):
    return sum(row['kind'] == 'read-finished' and row['generation'] == generation
               and row['reader'] == 'desktop' and row['path'] == '/api/session/list'
               and row['status'] == 200 for row in observations(home))


def quiet(ui, host, baseline, seconds=.6):
    started = time.monotonic()
    samples = 0
    while time.monotonic() - started < seconds:
        require(ui.main.poll() is None and host.rx.fault is None, 'Private desktop or model fixture failed')
        require(counts(host) == baseline, 'Lifecycle/read action submitted new prompt, model, tool or approval work')
        samples += 1
        time.sleep(.1)
    return {'samples': samples, 'seconds': round(time.monotonic() - started, 3), 'counts': baseline}


def history_evidence(events):
    """No native message payloads, configuration, headers or credentials are exported."""
    summary = []
    for event in events:
        data = event['data']
        row = {'seq': event['seq'], 'type': event['type']}
        if event['type'] == 'user/message' and data['source']['kind'] == 'user':
            row['requestId'] = data['source']['rpcId']
        elif event['type'] == 'tool/call':
            row.update(callId=data['callId'], name=data['name'])
        elif event['type'] == 'tool/result':
            row.update(callId=data['message']['toolCallId'],
                       publicStampPresent=any(part.get('type') == 'text' and part.get('text') == owned_cli.STAMP
                                              for part in data['message']['content']))
        elif event['type'] == 'turn/end':
            row.update(reason=data['reason']['kind'], cause=(data['reason'].get('reason') or {}).get('kind'))
        summary.append(row)
    return {'count': len(events), 'sha256': previous.event_digest(events), 'records': summary}


class RestartDesktop(Chat):
    def __init__(self, args, home, rx):
        work = ROOT / 'gui'
        work.mkdir(mode=0o700)
        super().__init__(args.app, args.app, work, {}, {}, args.artifacts)
        self.env.update(DSH_HOME=str(home / 'dsh'), DSH_AGENTS_HOME=str(home / 'agents'),
                        USERPROFILE=str(self.home), XDG_STATE_HOME=str(self.home / 'state'),
                        GXDE_DSH_NODE=str(args.node), GXDE_DSH_CLI=str(args.cli),
                        W4_OWNED_ROOT=str(home), W1_PRIVATE_CLI_MODEL=rx.secret,
                        W1_LIFECYCLE_CASE='reopen', NO_COLOR='1')
        self.selections = self.attachments = 0
        self.frozen_selection = False
        self.cycle_complete = False
        self.closed = False

    def start(self):
        # No GXDE_DSH_LAUNCH_URL: the first engine must originate in the real Start button.
        self.main = sp.Popen([str(self.app), '--chat'], cwd=self.work, env=self.env,
                             stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.wait('shipping desktop executable', lambda: Path(f'/proc/{self.main.pid}/exe').exists())
        require(Path(f'/proc/{self.main.pid}/exe').resolve() == self.app, 'Not the supplied shipping Qt executable')
        self.window(self.main.pid, 'GXDE AIOS · 桌面工作台', 8, 25, 1500, 950)
        self.find('连接 DSH', action=True)

    def choose(self, ident, title):
        require(not self.frozen_selection, 'Manual session selection is forbidden after the restart begins')
        self.selections += 1
        return super().choose(ident, title)

    def settings(self):
        if not self.has_text('引擎连接'):
            self.click('DSH 已连接' if self.has_text('DSH 已连接') else '连接 DSH')
        self.find('引擎连接')

    def leave_settings(self):
        self.key('Escape')
        self.absent('引擎连接')

    def controls(self, start, restart, stop):
        expected = dict(zip(CONTROLS, (start, restart, stop)))
        def ready():
            nodes = self.nodes()
            rows = {name: [node for node in nodes if node.name == name] for name in CONTROLS}
            if any(len(rows[name]) != 1 for name in CONTROLS):
                return None
            found = {name: rows[name][0] for name in CONTROLS}
            return found if all(found[name].enabled == enabled for name, enabled in expected.items()) else None
        return self.wait('lifecycle control permissions ' + str(tuple(expected.values())), ready)

    def no_authority(self):
        def ready():
            nodes = self.nodes()
            found = {name: [node for node in nodes if node.name == name] for name in (RESTART, STOP)}
            if any(len(rows) != 1 or rows[0].enabled for rows in found.values()):
                return None
            return {name: rows[0] for name, rows in found.items()}
        return self.wait('visible disabled restart and stop for non-owned connection', ready)

    def connect_link(self, url):
        require(self.cycle_complete, 'Manual connection is forbidden during the owned restart proof')
        self.settings()
        self.click_point(previous.launch_field(self))
        self.key('ctrl+a')
        typed = sp.run(['xdotool', 'type', '--clearmodifiers', '--file', '-'], input=url.encode(),
                       stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=6)
        require(typed.returncode == 0, 'Private launch-link input failed')
        self.click('连接')
        self.attachments += 1

    def close(self):
        if not self.closed:
            self.closed = True
            super().close()


def capture(ui, stage, controls=None):
    from PIL import ImageGrab
    if controls is None:
        # Full screenshots only show the fixed public transcript with settings closed.
        require(not ui.has_text('引擎连接'), 'Full transcript evidence must exclude connection input')
        shot = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
        rect = [0, 0, shot.width, shot.height]
    else:
        rects = [node.rect for node in controls.values()]
        rect = [min(x for x, y, w, h in rects), min(y for x, y, w, h in rects),
                max(x + w for x, y, w, h in rects), max(y + h for x, y, w, h in rects)]
        require(rect[0] >= 0 and rect[1] >= 0 and rect[2] <= ui.screen[0]
                and rect[3] <= ui.screen[1] and rect[3] - rect[1] < 220,
                'Lifecycle controls cannot be cropped safely')
        shot = ImageGrab.grab(bbox=tuple(rect), xdisplay=os.environ['DISPLAY']).convert('RGB')
    path = ui.artifacts / (stage + '.png')
    shot.save(path)
    result = {'image': path.name, 'sha256': digest_file(path), 'crop': rect}
    if controls is not None:
        result['controls'] = {name: {'visible': True, 'enabled': node.enabled} for name, node in controls.items()}
    return result


def install_profile(rx):
    home, overlay = owned_cli.profile(ROOT, rx)
    patches = json.loads(overlay.read_bytes())
    patches[0] = {'insert': [{'id': 'w4-owned-restart-observer', 'name': str(HERE / 'owned_restart_observer.mjs')}]}
    dsh_home = home / 'dsh'
    dsh_home.mkdir(mode=0o700)
    formal = dsh_home / 'cordis.patch.yml'
    formal.write_text(json.dumps(patches), encoding='utf-8')
    formal.chmod(0o600)
    # W1's external carrier requires a --patch pathname. Its empty overlay adds
    # nothing; both real CLI lifetimes use the same official home-level patch.
    overlay.write_text('[]\n', encoding='utf-8')
    return home, overlay


def owned_journey(args, ui, home, rx, result):
    ui.start()
    require(not mounts(home), 'An engine started before the real desktop Start action')
    ui.settings()
    result['screenshots'].append(capture(ui, '01-start-ready', ui.controls(True, False, False)))
    ui.click(START)
    first_mount = ui.wait('first desktop-owned CLI observer', lambda: mounts(home)[0] if mounts(home) else None, 30)
    require(first_mount['nodeVersion'] == 'v24.12.0' and first_mount['generation'] == 1,
            'The fixture requires the W1-pinned Node v24.12.0 and a fresh profile')
    first_id = process_identity(first_mount['pid'], args, ui.main.pid)
    ui.wait('first private observer socket', lambda: (home / f"observer-{first_id['pid']}.sock").is_socket())
    first = NativeReader(home, rx, first_mount)
    unauthenticated = first.unauthenticated_inventory()
    ui.wait('Qt authenticated inventory from its owned engine', lambda: desktop_inventory_reads(home, 1))
    ui.controls(False, True, True)
    ui.leave_settings()
    ui.find('DSH 已连接')
    earlier = first.new('A separate earlier conversation')
    source = first.new(TITLE)
    ui.find('打开会话：' + TITLE, action=True)
    history, stopped = previous.prove_stop(ui, first, source)
    later = first.new('Z separate later conversation')
    first.setup = False
    expected_ids = {earlier, source, later}
    baseline = counts(first)
    require(baseline == {'prompts': 1, 'cancels': 1, 'replies': 0, 'modelReceipts': 2,
                         'modelCalls': 2, 'toolExecutions': 1, 'userRecords': 1,
                         'toolCalls': 1, 'toolResults': 1, 'approvalsAsked': 0, 'approvalsDecided': 0},
            'The stopped turn did not contain exactly the one public tool and two model legs')
    before_restart = first.inventory()
    require({row['sessionId'] for row in before_restart} == expected_ids and not any(row['running'] for row in before_restart),
            'Missing stopped source or untouched comparison conversations')
    result['screenshots'].append(capture(ui, '02-stopped-turn'))
    result['stoppedTurn'] = {'sessionId': source, 'stop': stopped, 'history': history_evidence(history), 'counts': baseline}
    ui.settings()
    result['screenshots'].append(capture(ui, '03-restart-ready', ui.controls(False, True, True)))
    selections, attachments = ui.selections, ui.attachments
    ui.frozen_selection = True
    started = time.monotonic()
    ui.click(RESTART)
    second_mount = ui.wait('replacement desktop-owned CLI', lambda: mounts(home)[1] if len(mounts(home)) >= 2 else None, 35)
    require(len(mounts(home)) == 2 and second_mount['pid'] != first_mount['pid'], 'Restart did not create one different child')
    ui.wait('old CLI fully reaped', lambda: gone(first_id))
    rows = observations(home)
    disposed = [index for index, row in enumerate(rows) if row['kind'] == 'observer-disposed' and row['pid'] == first_id['pid']]
    replacement = next(index for index, row in enumerate(rows) if row['kind'] == 'observer-mounted' and row['pid'] == second_mount['pid'])
    exits = [index for index, row in enumerate(rows) if row['kind'] == 'process-exited'
             and row['pid'] == first_id['pid'] and row['code'] == 0]
    require(len(disposed) == len(exits) == 1 and disposed[0] < exits[0] < replacement,
            'Old native disposal and normal whole-process exit did not precede replacement launch')
    second_id = process_identity(second_mount['pid'], args, ui.main.pid)
    require(second_mount['nodeVersion'] == first_mount['nodeVersion'], 'Replacement changed the pinned Node runtime')
    ui.wait('replacement private observer socket', lambda: (home / f"observer-{second_id['pid']}.sock").is_socket())
    second = NativeReader(home, rx, second_mount)
    second.setup = False
    inventory = second.inventory()
    cold = second.history(source)
    require(cold == history and {row['sessionId'] for row in inventory} == expected_ids and not any(row['running'] for row in inventory),
            'Cold native inventory/history is not the same durable stopped turn')
    ui.wait('replacement Qt user-authenticated inventory', lambda: desktop_inventory_reads(home, 2))
    result['screenshots'].append(capture(ui, '04-restarted-controls', ui.controls(False, True, True)))
    require(ui.has_text('本机引擎已重启并恢复原会话；桌面未重发提示或工具请求。停止不会回滚已完成的工具操作。'),
            'The workspace did not report restoring the original selection')
    ui.leave_settings()
    ui.find('DSH 已连接')
    # No choose(), launch-link entry, API attach, synthetic click or prompt here.
    ui.active(source, TITLE)
    ui.wait('original prompt restored without manual selection', lambda: ui.has_text(owned_cli.PROMPTS['reopen']))
    ui.find('工具 · w1_public_stamp')
    ui.click('查看工具输入与结果')
    ui.wait('original committed public tool result', lambda: any(owned_cli.STAMP in node.text for node in ui.nodes()))
    ui.absent('停止')
    ui.find('发送')
    require(not ui.has_text('正在运行…'), 'Restored stopped session is falsely shown running')
    require(ui.selections == selections and ui.attachments == attachments, 'Recovery required a manual attach or session selection')
    final_history = second.history(source)
    require(final_history == history, 'Reading the restored transcript changed the durable history')
    inactive = quiet(ui, second, baseline)
    result['screenshots'].append(capture(ui, '05-restored-original-result'))
    result['restart'] = {'oldChild': first_id, 'newChild': second_id, 'desktopPid': ui.main.pid,
                         'oldDisposerBeforeNewLaunch': True, 'oldChildReaped': True,
                         'secondsThroughRestore': round(time.monotonic() - started, 3),
                         'nativeInventory': inventory, 'nativeHistory': history_evidence(cold),
                         'unauthenticatedInventoryHttpStatus': unauthenticated,
                         'qtAuthenticatedInventoryReads': desktop_inventory_reads(home, 2),
                         'sameOriginalSelectedSession': True, 'originalToolResultVisible': True,
                         'manualAttachCount': ui.attachments - attachments, 'manualSelectionCount': ui.selections - selections,
                         'noReplayObservation': inactive}
    ui.settings()
    ui.controls(False, True, True)
    ui.click(STOP)
    ui.wait('stopped owned CLI fully reaped', lambda: gone(second_id), 15)
    require(any(row['kind'] == 'observer-disposed' and row['pid'] == second_id['pid'] for row in observations(home)),
            'Stop did not dispose the owned CLI profile')
    require(any(row['kind'] == 'process-exited' and row['pid'] == second_id['pid'] and row['code'] == 0
                for row in observations(home)), 'Stop did not complete the stock CLI normal exit path')
    result['screenshots'].append(capture(ui, '06-owned-stopped', ui.controls(True, False, False)))
    require(counts(second) == baseline and len(mounts(home)) == 2, 'Stop spawned an engine or replayed work')
    result['ownedStop'] = {'childPid': second_id['pid'], 'disposerObserved': True, 'normalExitCode': 0,
                           'childReaped': True, 'counts': baseline}
    ui.cycle_complete = True
    return source, history, baseline


def protected_journey(args, ui, home, overlay, rx, stack, source, history, baseline, result):
    # This is an independently test-owned foreground PTY, never the desktop's child.
    # W1's carrier is used only as a live external negative control, not to restart Qt.
    owned_cli.NODE, owned_cli.CLI = args.node, args.cli
    os.environ.update(W4_OWNED_ROOT=str(home))
    external = owned_cli.CLIHost(home, overlay, rx, 3, stack)
    identity = process_identity(external.pid, args, os.getpid(), production=False)
    require(identity['parentPid'] != ui.main.pid and len(mounts(home)) == 3, 'External control was adopted by the desktop')
    reader = NativeReader(home, rx, mounts(home)[2])
    reader.setup = False
    require(reader.history(source) == history, 'Stopped history was not durable for the independent real CLI')
    protections = []

    def protected(stage, expected_login):
        if expected_login:
            ui.wait('external Qt inventory after explicit connection', lambda: desktop_inventory_reads(home, 3) > expected_login[0])
            ui.wait('external connection login succeeded', lambda: ui.has_text('已登录 DSH'))
        controls = ui.no_authority()
        result['screenshots'].append(capture(ui, stage, controls))
        for node in controls.values():
            ui.click_point(node)  # Real pointer attempts on the visibly disabled controls.
        sample = quiet(ui, reader, baseline, .5)
        require(not gone(identity) and len(mounts(home)) == 3,
                'Protected connection stopped or replaced the independently owned CLI')
        require(not any(row['kind'] == 'observer-disposed' and row['pid'] == external.pid for row in observations(home)),
                'Protected action disposed the external CLI')
        require(reader.inventory() == result['restart']['nativeInventory'] and reader.history(source) == history,
                'Protected action changed the external CLI inventory or original stopped history')
        protections.append({'case': stage, 'externalPid': external.pid, 'externalAlive': True,
                            'restartEnabled': False, 'stopEnabled': False,
                            'physicalDisabledControlAttempts': 2, 'noReplayObservation': sample})

    before = desktop_inventory_reads(home, 3)
    ui.connect_link(external.url)
    protected('07-external-cli', (before,))
    before = desktop_inventory_reads(home, 3)
    ui.connect_link(external.url)
    protected('08-manual-same-address', (before,))
    ui.connect_link('not-a-dsh-launch-link')
    ui.wait('invalid manual link rejected', lambda: ui.has_text('请输入 dsh web 的启动链接（含 token；非本机连接需 HTTPS）'))
    protected('09-invalid-manual-address', None)
    # There is no default route, resolver use, remote account, certificate or service.
    # This tests the protected remote-form attempt, NOT an authenticated remote device.
    ui.connect_link('https://10.23.45.67:443/?token=private-f022-noncredential')
    ui.wait('unreachable private HTTPS attempt failed', lambda: any(
        (node.text or node.name).startswith('DSH 登录失败（HTTP ') for node in ui.nodes()), 20)
    protected('10-unreachable-remote-form', None)
    require(counts(reader) == baseline and reader.history(source) == history, 'External protection caused work')
    result['externalProtection'] = {'identity': identity, 'cases': protections,
                                    'connectedRemoteServiceTested': False,
                                    'remoteFormOnly': 'Unreachable RFC1918 HTTPS; private network has loopback only',
                                    'lifecycleHttpRoutes': 'None; only real desktop controls are exercised'}
    ui.close()
    require(not gone(identity), 'Closing the desktop killed an external CLI')
    result['externalProtection']['aliveAfterDesktopExit'] = True
    result['externalProtection']['normalTestOwnerCleanup'] = external.interrupt()
    require(rx.fault is None, 'Private deterministic model receiver reported an error')


def worker(args):
    require(Path.cwd() == ROOT and Path(os.environ['HOME']).parent == ROOT and not ROOT.stat().st_mode & 0o077,
            'Refusing a non-private working directory or HOME')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ,
            'Refusing an inherited operator display')
    for kind, key in (('net', 'W1_OUTER_NET'), ('mnt', 'W1_OUTER_MNT'), ('pid', 'W4_OUTER_PID')):
        require(os.readlink('/proc/self/ns/' + kind) != os.environ[key], 'Missing private namespace: ' + kind)
    require({row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'},
            'Private network is not loopback-only')
    result = {'status': 'failed', 'acceptance': 'F022', 'screenshots': [],
              'environment': {'appSha256': digest_file(args.app), 'nodeSha256': digest_file(args.node),
                              'cliSha256': digest_file(args.cli), 'privateX11': True, 'privateDbus': True,
                              'privateHome': True, 'privateMountNamespace': True, 'privatePidNamespace': True,
                              'loopbackOnly': True, 'formalPatch': '$DSH_HOME/cordis.patch.yml',
                              'launchArguments': PRODUCTION_ARGS, 'w1MatrixRun': False}}
    stage = 'private-infrastructure'
    home = rx = None
    try:
        with ExitStack() as stack:
            rx = owned_cli.Receiver('reopen')
            stack.callback(rx.close)
            home, overlay = install_profile(rx)
            boot_display(stack, ROOT)
            _private_environment(ROOT)
            ui = RestartDesktop(args, home, rx)
            stack.callback(ui.close)
            stage = 'owned-start-stop-turn-restart-stop'
            source, history, baseline = owned_journey(args, ui, home, rx, result)
            stage = 'external-manual-remote-form-protection'
            protected_journey(args, ui, home, overlay, rx, stack, source, history, baseline, result)
        result['status'] = 'passed'
        result['F022'] = True
    except Exception as error:
        result['failureStage'] = stage
        result['failureType'] = type(error).__name__
        # Exceptions from network/process libraries may embed arbitrary material.
        if isinstance(error, AssertionError):
            result['failure'] = str(error)
        result['F022'] = False
    if home is not None:
        result['nativeObservations'] = observations(home)
    if rx is not None:
        result['modelReceipts'] = rx.arrivals
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    require(not any(marker in encoded.lower() for marker in ('token=', 'dsh-auth-', 'authorization:', 'set-cookie', 'bearer ')),
            'Refusing artifact containing authentication material')
    (args.artifacts / 'result.json').write_text(encoded + '\n', encoding='utf-8')
    print('F022 ' + result['status'] + ': result.json', flush=True)
    return 0 if result['status'] == 'passed' else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--node', type=Path, default=os.environ.get('GXDE_DSH_NODE', str(owned_cli.NODE)))
    parser.add_argument('--cli', type=Path, default=os.environ.get('GXDE_DSH_CLI', str(owned_cli.CLI)))
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for name in ('app', 'node', 'cli'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    with args.app.open('rb') as binary:
        require(binary.read(4) == b'\x7fELF', '--app must be the shipping ELF, not a launcher or mock')
    require(os.access(args.app, os.X_OK) and os.access(args.node, os.X_OK), 'App and pinned Node must be executable')
    if args.worker:
        return worker(args)
    for command in ('unshare', 'mount', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox', 'xdotool', 'xprop', 'xdpyinfo'):
        require(shutil.which(command), 'Missing isolated acceptance prerequisite: ' + command)
    args.artifacts = args.artifacts.absolute()
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    directories = {key: str(ROOT / key) for key in (
        'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR')}
    env = {**directories, 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'QT_QUICK_CONTROLS_STYLE': 'Fusion', 'PYTHONDONTWRITEBYTECODE': '1',
           'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/tmp/g/no-system-bus',
           'W1_OUTER_NET': os.readlink('/proc/self/ns/net'), 'W1_OUTER_MNT': os.readlink('/proc/self/ns/mnt'),
           'W4_OUTER_PID': os.readlink('/proc/self/ns/pid')}
    output_fd = os.open(args.artifacts, os.O_RDONLY | os.O_DIRECTORY)
    env['W4_ARTIFACT_FD'] = str(output_fd)
    app_fd = None
    app_path = args.app
    if args.app.is_relative_to('/tmp'):
        # A supplied build under /tmp remains reachable, but never expose the
        # operator's entire /tmp (and its X11/DBus sockets) to the private desktop.
        file_only = args.app.parent == Path('/tmp')
        app_fd = os.open(args.app if file_only else args.app.parent, os.O_RDONLY)
        app_path = ROOT / 'application' / args.app.name
        env.update(W4_APP_FD=str(app_fd), W4_APP_BIND_KIND='file' if file_only else 'directory',
                   W4_APP_BIND_TARGET=str(app_path if file_only else app_path.parent))
    # Bind the already-open output directory after hiding /tmp, including when
    # the caller placed --artifacts under /tmp. No operator X11/DBus socket survives.
    shell = ('mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; '
             'mkdir -m 700 /tmp/g /tmp/g/artifacts "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" '
             '"$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"; '
             'mount --bind /proc/self/fd/$W4_ARTIFACT_FD /tmp/g/artifacts; '
             'if [ -n "${W4_APP_FD-}" ]; then mkdir -m 700 /tmp/g/application; '
             'if [ "$W4_APP_BIND_KIND" = file ]; then : > "$W4_APP_BIND_TARGET"; fi; '
             'mount --bind /proc/self/fd/$W4_APP_FD "$W4_APP_BIND_TARGET"; '
             'mount -o remount,bind,ro "$W4_APP_BIND_TARGET"; '
             'eval "exec ${W4_APP_FD}<&-"; unset W4_APP_FD W4_APP_BIND_KIND W4_APP_BIND_TARGET; fi; '
             'eval "exec ${W4_ARTIFACT_FD}<&-"; unset W4_ARTIFACT_FD; '
             'cd /tmp/g; exec dbus-run-session -- "$@"')
    try:
        completed = sp.run([
            'unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
            '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec', shell, 'owned-restart',
            sys.executable, '-B', str(Path(__file__).resolve()), '--worker', '--app', str(app_path),
            '--node', str(args.node), '--cli', str(args.cli), '--artifacts', '/tmp/g/artifacts',
        ], env=env, pass_fds=(output_fd,) + ((app_fd,) if app_fd is not None else ()), timeout=190)
    finally:
        os.close(output_fd)
        if app_fd is not None:
            os.close(app_fd)
    print('F022 evidence: ' + str(args.artifacts), flush=True)
    return completed.returncode


if __name__ == '__main__':
    raise SystemExit(main())
