#!/usr/bin/env python3
"""Witness the real balance panel in shipping Qt, using a private bwrap/X11 lane.

Requires built plugins and Qt, Node 24, bwrap, openssl, iproute2, Xvfb, Openbox,
dbus, X11 tools, python3-dbus and Pillow. No user display or external network.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlsplit

sys.dont_write_bytecode = True

from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require
from distribution_x11 import contained, digest, inside, private_directory, records, write_json

PACKAGE = 'gxde-plugin-balance'
PANEL_PATH = '/dsh-go/v1/views/' + PACKAGE + '/balance'
TITLE = '账户余额'
NAMESPACES = ('net', 'mnt', 'pid')
PHASES = ('nonzero', 'zero', 'refused', 'missing')
VALUES = {
    'nonzero': {'deepseek': '12.34 CNY', 'gateway': '7.5 USD'},
    'zero': {'deepseek': '0 CNY', 'gateway': '0 USD'},
    'refused': {'deepseek': '查询失败（HTTP 403）', 'gateway': '查询失败（HTTP 403）'},
    'missing': {'deepseek': '未配置', 'gateway': '未配置'},
}
LABELS = {'deepseek': 'DeepSeek 余额', 'gateway': '中转余额'}
ROOT = Path('/mnt/run/balance')
COUNTERS = ('deepseekBalance', 'gatewayBalance', 'gatewayStatus', 'model', 'prompt',
            'unexpected', 'nativeBalance', 'nativeBalance401')


def private_file(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600, 'Private fixture file must be owner-only 0600')
    require(path.resolve() == path, 'Private fixture file must not be a symlink')


class Evidence:
    """Reject secret-bearing evidence before saving text or taking a screenshot."""
    def __init__(self, ready, denylist):
        private_file(denylist)
        needles = json.loads(denylist.read_bytes())
        require(isinstance(needles, list) and len(needles) >= 4
                and all(isinstance(value, str) and len(value) >= 8 for value in needles),
                'The witness must supply its private generated-credential/ref denylist')
        url = urlsplit(ready['launchUrl'])
        needles += [ready['launchUrl'], url.fragment, *[value for _, value in parse_qsl(url.query)],
                    *[value for _, value in parse_qsl(url.fragment)]]
        self.needles = tuple(set(value for value in needles if value))

    def check(self, value, where='receipt'):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        require(not any(secret in text for secret in self.needles),
                'Private credential, reference or launch value in ' + where + '; evidence refused')
        require(not re.search(r'(?i)"(?:authorization|cookie|credentialRef|apiKey|launchUrl|token)"\s*:', text)
                and not re.search(r'(?i)\bBearer\s+\S+', text),
                'Authentication material found; refusing to persist evidence')

    def save(self, path, value):
        self.check(value, path.name)
        write_json(path, value)

    def audit(self, directory):
        for path in directory.rglob('*'):
            require(not path.is_symlink(), 'Evidence must not link to private profiles')
            if path.is_file() and path.suffix in ('.json', '.jsonl', '.log'):
                try:
                    self.check(path.read_text(encoding='utf-8'), path.name)
                except AssertionError:
                    path.unlink()  # Never retain a secret-bearing failed receipt.
                    raise


def identity(pid):
    proc = Path('/proc') / str(pid)
    fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
    return {'pid': pid, 'executable': str((proc / 'exe').resolve(strict=True)),
            'startTimeTicks': int(fields[19]),
            'namespaces': {name: os.readlink(proc / 'ns' / name) for name in NAMESPACES}}


def native_peer(pid, host_port, request):
    require(request['peerAddress'] == '127.0.0.1', 'Native request did not originate in private loopback')
    proc = Path('/proc') / str(pid)
    sockets = {}
    for fd in (proc / 'fd').iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue  # Qt can close unrelated descriptors during a read-only snapshot.
        match = re.fullmatch(r'socket:\[(\d+)\]', target)
        if match:
            sockets[match[1]] = fd.name
    local = '0100007F:' + format(request['peerPort'], '04X')
    remote = '0100007F:' + format(host_port, '04X')
    matches = [fields for row in (proc / 'net/tcp').read_text().splitlines()[1:]
               if (fields := row.split())[1:4] == [local, remote, '01'] and fields[9] in sockets]
    require(len(matches) == 1, 'The native receipt socket is not owned by the shipping Qt PID')
    inode = matches[0][9]
    return {'qtPid': pid, 'peerAddress': request['peerAddress'], 'peerPort': request['peerPort'],
            'hostPort': host_port, 'socketInode': int(inode), 'qtFd': int(sockets[inode]),
            'observation': 'Kernel TCP tuple joined to a Qt-owned socket fd; no payloads or process environments read'}


def isolated():
    require(os.environ.get('M9_LANE') == '/mnt' and os.environ['HOME'] == os.environ['M9_TEST_HOME'],
            'A fresh internal lane and private profile are required')
    result = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
    require(all(result[name] != os.environ['GXDE_DISTRIBUTION_OUTER_' + name.upper()] for name in NAMESPACES),
            'Private network, mount and PID namespaces are required')
    require(os.readlink('/proc/1/ns/pid') == result['pid'], 'A private /proc is required')
    links = json.loads(_run('ip', '-j', 'link', 'show'))
    require(len(links) == 1 and links[0]['ifname'] == 'lo' and 'UP' in links[0]['flags'],
            'The witness requires exactly one active private loopback interface')
    return result


def make_tls(directory):
    directory.mkdir(mode=0o700)
    extensions = directory / 'server.ext'
    extensions.write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n'
                          'extendedKeyUsage=serverAuth\nsubjectAltName=DNS:api.deepseek.com\n', encoding='ascii')
    ca, key, cert = directory / 'ca.pem', directory / 'server-key.pem', directory / 'server.pem'
    _run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-sha256', '-days', 1,
         '-subj', '/CN=GXDE private balance fixture CA', '-addext', 'basicConstraints=critical,CA:TRUE',
         '-addext', 'keyUsage=critical,keyCertSign,cRLSign', '-keyout', directory / 'ca-key.pem', '-out', ca)
    _run('openssl', 'req', '-new', '-newkey', 'rsa:2048', '-nodes', '-sha256',
         '-subj', '/CN=api.deepseek.com', '-keyout', key, '-out', directory / 'server.csr')
    _run('openssl', 'x509', '-req', '-in', directory / 'server.csr', '-CA', ca,
         '-CAkey', directory / 'ca-key.pem', '-CAcreateserial', '-days', 1, '-sha256',
         '-extfile', extensions, '-out', cert)
    for path in directory.iterdir():
        private_file(path)
    return {'NODE_EXTRA_CA_CERTS': str(ca), 'GXDE_BALANCE_TLS_CERT': str(cert), 'GXDE_BALANCE_TLS_KEY': str(key)}


def stop_child(child, result, key, *, host=False):
    before = child.poll()
    cleanup = {'exitBeforeCleanup': before, 'naturalExitClaimed': False, 'method': 'already-exited'}
    if before is None:
        cleanup['method'] = 'supervisor-stdin-EOF / stock shutdown' if host else 'supervisor-SIGTERM'
        if host:
            child.stdin.close()
        else:
            child.terminate()
        try:
            child.wait(timeout=10 if host else 5)
        except sp.TimeoutExpired:
            cleanup['method'] = 'supervisor-SIGTERM-after-timeout'
            child.terminate()
            try:
                child.wait(timeout=3)
            except sp.TimeoutExpired:
                cleanup['method'] = 'supervisor-SIGKILL-after-timeout'
                child.kill()
                child.wait(timeout=3)
    if host:
        if not child.stdin.closed:
            child.stdin.close()
        child.stdout.close()
    cleanup['returncode'] = child.returncode
    result.setdefault('cleanup', {})[key] = cleanup


def enable_balance(ui):
    # The isolated C.UTF-8 shell uses its shipped English fallback catalog.
    ui.click('Extensions')
    ui.find('Community extensions')

    def settings():
        return next((node for node in ui.accessibility.nodes(ui.main.pid, role='dialog')
                     if node.visible and node.name == 'Workspace settings'), None)

    x, y, width, height = ui.wait('real extension settings dialog', settings).rect
    viewport = (x + 16, y + 72, x + width - 16, y + height - 64)

    def switch():
        nodes = [node for node in ui.accessibility.nodes(ui.main.pid, role='check box')
                 if node.name == TITLE and node.visible and node.enabled and inside(node.rect, viewport)]
        require(len(nodes) <= 1, 'Ambiguous balance extension switch')
        return nodes[0] if nodes else None

    control = None
    for _ in range(20):
        control = switch()
        if control:
            break
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', '--repeat', 3, '--delay', 60, 5)
        time.sleep(.1)
    require(control is not None, 'The actual balance extension switch is unreachable')
    initially_enabled = bool(control.states & _CHECKED)
    sx, sy, sw, sh = control.rect
    if initially_enabled:
        _run('xdotool', 'mousemove', sx + sw // 2, sy + sh // 2, 'click', 1)
        ui.wait('balance extension physically disabled before enablement',
                lambda: (current := switch()) and not current.states & _CHECKED)
    _run('xdotool', 'mousemove', sx + sw // 2, sy + sh // 2, 'click', 1)
    ui.wait('balance extension physically enabled', lambda: (current := switch()) and current.states & _CHECKED)
    result = {'control': control.name, 'rect': list(control.rect), 'initiallyEnabled': initially_enabled,
              'enabledByPhysicalClick': True, 'disabledFirstByPhysicalClick': initially_enabled}
    ui.key('Escape')
    ui.absent('Community extensions')
    return result


def main_window(ui):
    def owned():
        found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid), '--name', '.'],
                       stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, timeout=3)
        windows = [xid for xid in found.stdout.split()
                   if '_NET_WM_WINDOW_TYPE_NORMAL' in _run('xprop', '-id', xid, '_NET_WM_WINDOW_TYPE')]
        require(len(windows) <= 1, 'Ambiguous main window owned by shipping Qt')
        return windows[0] if windows else None

    xid = ui.wait('owned mapped Qt main window', owned)
    require(int(_run('xdotool', 'getwindowpid', xid)) == ui.main.pid, 'Wrong X11 window owner')
    _run('xdotool', 'windowsize', '--sync', xid, 1450, 920,
         'windowmove', '--sync', xid, 12, 25, 'windowraise', xid, 'windowfocus', '--sync', xid)
    geometry = _run('xwininfo', '-id', xid)
    x, y, width, height = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.M)[1])
                         for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    return xid, (x, y, x + width, y + height)


def text(node):
    return node.text or node.name


def caption_urls(value):
    # The production PlainText captions delimit their endpoint with full-width parentheses.
    # Keep path suffixes, queries and fragments intact so a lookalike endpoint cannot match.
    return re.findall(r'''https?://[^\s<>"'（）]+''', value)


def panel_nodes(ui, guard, area, phase, sources):
    all_nodes = ui.accessibility.nodes(ui.main.pid)
    dialogs = [node for node in ui.accessibility.nodes(ui.main.pid, role='dialog')
               if node.visible and inside(node.rect, area)]
    if len(dialogs) != 1:
        return None
    x, y, w, h = dialogs[0].rect
    bounds = (x, y, x + w, y + h)
    visible = [node for node in all_nodes if node.visible and inside(node.rect, bounds)]
    # Only these visible nodes and this dialog's pixels leave the private desktop.
    guard.check([{'name': node.name, 'text': node.text} for node in visible], 'visible balance dialog')
    require(not any('Plugin content · gxde-plugin-workspace' in text(node) or text(node) == 'Code workspace'
                    for node in visible), 'Workspace is not balance-panel proof')

    def exact(value):
        candidates = [node for node in visible if text(node) == value]
        # QML controls can export an identical child label; identical bounds are one painted item.
        return list({node.rect: node for node in candidates}.values())

    title, attribution = exact(TITLE), exact('Plugin content · ' + PACKAGE)
    if not title or len(attribution) != 1:
        return None
    labels = {source: exact(label) for source, label in LABELS.items()}
    if any(len(nodes) != 1 for nodes in labels.values()):
        return None
    labels = {source: nodes[0] for source, nodes in labels.items()}
    selected = {'title': title[0], 'attribution': attribution[0]}
    for source, label in labels.items():
        lx, ly, lw, lh = label.rect
        bottom = min((other.rect[1] for other in labels.values()
                      if other is not label and other.rect[1] > ly and other.rect[0] < lx + lw
                      and other.rect[0] + other.rect[2] > lx), default=bounds[3])
        block = [node for node in visible if node.rect[1] >= ly + lh - 2 and node.rect[1] < bottom
                 and node.rect[0] >= lx - 2 and node.rect[0] + node.rect[2] <= lx + lw + 2]
        values = {node.rect: node for node in block if text(node) == VALUES[phase][source]}
        if len(values) != 1:
            return None
        selected[source + 'Label'], selected[source + 'Value'] = label, next(iter(values.values()))
        captions = {node.rect: node for node in block if caption_urls(text(node))}
        if len(captions) != 1:
            return None
        caption = next(iter(captions.values()))
        if caption_urls(text(caption)) != [sources[source]['origin'] + sources[source]['path']]:
            return None
        selected[source + 'Caption'] = caption
    require(selected['deepseekValue'].rect != selected['gatewayValue'].rect,
            'The two providers must expose distinct painted values/reasons')
    stale = set().union(*(set(VALUES[old].values()) for old in PHASES[:PHASES.index(phase)])) - set(VALUES[phase].values())
    if any(value in text(node) for value in stale for node in visible):
        return None
    if phase in ('refused', 'missing'):
        if any(re.search(r'\b[0-9]+(?:\.[0-9]+)?\s+(?:CNY|USD)\b', text(node)) for node in visible):
            return None
    return visible, bounds, selected


def view_strings(value, document):
    if isinstance(value, dict):
        if set(value) == {'$'}:
            resolved = document
            for part in value['$'].split('.'):
                resolved = resolved[int(part)] if isinstance(resolved, list) else resolved[part]
            return view_strings(resolved, document)
        return [item for child in value.values() for item in view_strings(child, document)]
    if isinstance(value, list):
        return [item for child in value for item in view_strings(child, document)]
    return [value] if isinstance(value, str) else []


def capture(ui, guard, area, phase, sources, response, attribution):
    from PIL import ImageGrab
    observed = ui.wait('balance labels, source paths, amounts/units or reasons for ' + phase,
                       lambda: panel_nodes(ui, guard, area, phase, sources))
    visible, bounds, selected = observed
    strings = view_strings(response['document']['view'], response['document'])
    for label in LABELS.values():
        require(label in strings, 'Painted balance label is absent from the actual bridge document')
    for value, count in Counter(VALUES[phase].values()).items():
        require(strings.count(value) >= count, 'Painted values/reasons differ from the actual bridge document')
    for source, endpoint in sources.items():
        caption = text(selected[source + 'Caption'])
        require(any(value == caption and caption_urls(value) == [endpoint['origin'] + endpoint['path']]
                    for value in strings),
                'Actual bridge caption does not match the painted provider caption and exact receiver endpoint')
    _run('xdotool', 'mousemove', area[0] + 8, area[1] + 8)
    guard.audit(ui.artifacts)
    image = ImageGrab.grab(bbox=bounds, xdisplay=os.environ['DISPLAY']).convert('RGB')
    painted = {}
    for key, node in selected.items():
        x, y, w, h = node.rect
        crop = image.crop((x - bounds[0], y - bounds[1], x + w - bounds[0], y + h - bounds[1]))
        low, high = crop.convert('L').getextrema()
        require(high - low >= 30, 'Accessible balance item did not paint visible ink: ' + key)
        painted[key] = {'name': node.name, 'text': node.text, 'rect': list(node.rect), 'inkRange': high - low}
    screenshot = ui.artifacts / (phase + '.png')
    image.save(screenshot)
    snapshot = {'balancePhase': phase, 'nativeRequestId': response['requestId'], **attribution,
                'source': 'Read-only AT-SPI from shipping Qt PID and physical private-X11 pixels',
                'windowBounds': list(area), 'panelBounds': list(bounds), 'requiredPaintedItems': painted,
                'nodes': [{'name': node.name, 'text': node.text, 'rect': list(node.rect), 'states': node.states,
                           'visible': node.visible, 'enabled': node.enabled, 'interfaces': sorted(node.interfaces)}
                          for node in visible],
                'screenshot': screenshot.name, 'screenshotSha256': digest(screenshot)}
    guard.save(ui.artifacts / (phase + '-atspi.json'), snapshot)
    return {'atspi': phase + '-atspi.json', 'screenshot': screenshot.name,
            'screenshotSha256': snapshot['screenshotSha256'], 'panelBounds': list(bounds)}


class Journal:
    def __init__(self, receipts, host_id, session_id, sources, guard):
        self.receipts, self.host_id, self.session_id = receipts, host_id, session_id
        self.sources, self.guard = sources, guard

    def rows(self, name):
        rows = records(self.receipts / name)
        self.guard.check(rows)
        require(all(row.get('hostId') == self.host_id for row in rows), 'Journal changed private host identity')
        return rows

    def mark(self):
        counters = self.rows('counters.jsonl')
        require(counters, 'The real host must supply counter snapshots')
        counts = counters[-1]['counts']
        require(set(COUNTERS).issubset(counts), 'The host counter journal is incomplete')
        require(all(isinstance(counts[key], int) and counts[key] >= 0 for key in COUNTERS), 'Invalid request counters')
        require(not any(counts[key] for key in ('model', 'prompt', 'unexpected'))
                and counts['nativeBalance401'] <= 1, 'Unexpected model, prompt, endpoint or unauthorized request')
        native = self.rows('requests.jsonl')
        require(not any(row['path'].startswith('/dsh-go/v1/views/') and row['path'] != PANEL_PATH for row in native),
                'Another plugin view cannot stand in for the balance panel')
        return {'nativeRows': len(native), 'upstreamRows': len(self.rows('upstream.jsonl')),
                'counterRows': len(counters), 'counts': counts}

    def generation(self, phase, before):
        native = self.rows('requests.jsonl')[before['nativeRows']:]
        responses = [row for row in native if row['phase'] == 'response' and row['path'] == PANEL_PATH]
        require(len(responses) <= 1, 'A panel activation must issue one fresh balance read')
        if not responses:
            return None
        response = responses[0]
        requests = [row for row in native if row['phase'] == 'request' and row['path'] == PANEL_PATH]
        require(len(requests) == 1 and requests[0]['requestId'] == response['requestId'], 'Unpaired native balance GET')
        request = requests[0]
        require(request['method'] == 'GET' and request['query'].get('sessionId') == self.session_id
                and request['balancePhase'] == response['balancePhase'] == phase,
                'Balance request did not belong to the selected session and generation')
        document = response.get('document', {})
        require(response['statusCode'] == 200 and not response.get('captureError') and document.get('v') == 1
                and document.get('pkg') == PACKAGE and document.get('id') == 'balance', 'Wrong real native balance response')
        upstream = self.rows('upstream.jsonl')[before['upstreamRows']:]
        actual = Counter((row['source'], row['path']) for row in upstream)
        status_reads = actual[('gateway', '/api/status')]
        require(status_reads in ((0, 1) if phase == 'refused' else (int(phase != 'missing'),)),
                'Unexpected anonymous gateway status lookup count')
        expected = Counter() if phase == 'missing' else Counter({('deepseek', '/user/balance'): 1,
                              ('gateway', '/api/usage/token/'): 1})
        if status_reads:
            expected[('gateway', '/api/status')] = status_reads
        require(actual == expected, 'Balance generation did not make exactly its permitted upstream requests')
        for row in upstream:
            require(row['balancePhase'] == phase and row['method'] == 'GET'
                    and row['origin'] == self.sources[row['source']]['origin'] and row['ownerMatch']
                    and row.get('nativeRequestIds') == [request['requestId']],
                    'Upstream request was not owned by this native balance generation')
            status = row['path'] == '/api/status'
            require(row['statusCode'] == (403 if phase == 'refused' and not status else 200),
                    'Unexpected synthetic provider status')
            if not status and phase in ('nonzero', 'zero'):
                expected_value = VALUES[phase][row['source']].split()
                require(float(row['amount']) == float(expected_value[0]) and row['currency'] == expected_value[1],
                        'Provider receipt differs from the balance displayed in Qt')
            else:
                require('amount' not in row and 'currency' not in row, 'Failed/status receipt exposed a numeric balance')
        after = self.mark()
        if after['counts']['nativeBalance'] < before['counts']['nativeBalance'] + 1:
            return None  # The observer appends its response row immediately before its completed-response counter.
        expected_delta = {'deepseekBalance': int(phase != 'missing'), 'gatewayBalance': int(phase != 'missing'),
                          'gatewayStatus': status_reads, 'nativeBalance': 1}
        require(all(after['counts'][key] - before['counts'][key] == expected_delta.get(key, 0) for key in COUNTERS),
                'Native/upstream counter deltas disagree with the per-generation journal')
        return {'balancePhase': phase, 'request': request, 'response': response,
                'upstream': upstream, 'before': before, 'after': after,
                'journals': {'native': 'host/requests.jsonl', 'upstream': 'host/upstream.jsonl',
                             'counters': 'host/counters.jsonl'}}

    def reconcile(self, probe, phases):
        # Called only after stdin EOF and stock shutdown: no rows may remain outside a click window.
        for name in ('requests.jsonl', 'upstream.jsonl', 'counters.jsonl'):
            with (self.receipts / name).open('rb') as stream:
                require(stream.seek(0, os.SEEK_END) > 0, 'Final witness journal is empty')
                stream.seek(-1, os.SEEK_END)
                require(stream.read(1) == b'\n', 'Final witness journal contains an incomplete row')
        require([phase['balancePhase'] for phase in phases] == list(PHASES),
                'Whole-run reconciliation requires exactly the four recorded Qt generations')
        native_ids = [probe['nativeRequestId'], *[phase['nativeRequestId'] for phase in phases]]
        require(len(set(native_ids)) == 5, 'The probe and all four Qt GETs must have distinct native request IDs')
        rows = self.rows('requests.jsonl')
        require(not any(row['path'].startswith('/dsh-go/v1/views/') and row['path'] != PANEL_PATH for row in rows),
                'Another plugin view appeared outside the recorded balance generations')
        balance = [row for row in rows if row['path'] == PANEL_PATH]
        requests = [row for row in balance if row['phase'] == 'request']
        responses = [row for row in balance if row['phase'] == 'response']
        require(len(balance) == 10 and [row['requestId'] for row in requests] == native_ids
                and [row['requestId'] for row in responses] == native_ids,
                'Unrecorded, repeated, aborted or missing balance GET outside the four physical activations')
        require(all(row['method'] == 'GET' for row in requests)
                and [row['statusCode'] for row in responses] == [401, 200, 200, 200, 200]
                and [row['balancePhase'] for row in responses] == ['nonzero', *PHASES],
                'Complete native journal differs from the probe and ordered Qt generations')
        upstream_ids = [request_id for phase in phases for request_id in phase['upstreamRequestIds']]
        upstream = self.rows('upstream.jsonl')
        require(len(set(upstream_ids)) == len(upstream_ids)
                and [row['requestId'] for row in upstream] == upstream_ids,
                'Unrecorded, repeated or missing upstream request outside the four Qt generations')
        owners = {phase['balancePhase']: phase['nativeRequestId'] for phase in phases}
        require(all(row['balancePhase'] in owners and row.get('nativeRequestIds') == [owners[row['balancePhase']]]
                    for row in upstream), 'An upstream row is not owned by a recorded Qt GET')
        counts = dict.fromkeys(COUNTERS, 0)
        counts.update(nativeBalance=5, nativeBalance401=1)
        counter_for = {('deepseek', '/user/balance'): 'deepseekBalance',
                       ('gateway', '/api/usage/token/'): 'gatewayBalance', ('gateway', '/api/status'): 'gatewayStatus'}
        for row in upstream:
            key = (row['source'], row['path'])
            require(key in counter_for, 'Whole-run journal contains an unapproved billing endpoint')
            counts[counter_for[key]] += 1
        snapshots = self.rows('counters.jsonl')
        require(sum(row['reason'] == 'final' for row in snapshots) == 1
                and snapshots[-1]['reason'] == 'final' and snapshots[-1]['balancePhase'] == 'missing',
                'Missing final host snapshot or traffic after its final accounting boundary')
        require(all(snapshots[-1]['counts'][key] == counts[key] for key in COUNTERS),
                'Final host counters do not equal all recorded probe, Qt and upstream requests')
        return {'hostId': self.host_id, 'nativeRequestIds': native_ids, 'upstreamRequestIds': upstream_ids,
                'counts': counts, 'finalCounterRow': len(snapshots),
                'journals': {'native': 'host/requests.jsonl', 'upstream': 'host/upstream.jsonl',
                             'counters': 'host/counters.jsonl'}}


def unauthenticated_probe(journal, launch, guard, artifacts):
    before = journal.mark()
    require(not any(before['counts'][key] for key in COUNTERS) and before['upstreamRows'] == 0,
            'The host fetched balance data before any consumer request')
    connection = HTTPConnection(launch.hostname, launch.port, timeout=8)
    try:
        # Deliberately no query, cookies, launch URL or Authorization header. Never fetch an authenticated view here.
        connection.request('GET', PANEL_PATH)
        response = connection.getresponse()
        require(response.status == 401, 'The real native bridge accepted an unauthenticated balance read')
        response.read()
    finally:
        connection.close()
    deadline = time.monotonic() + 4
    while True:
        after = journal.mark()
        if after['counts']['nativeBalance401'] == 1:
            break
        require(time.monotonic() < deadline, 'The actual unauthenticated GET was not journaled')
        time.sleep(.02)
    rows = journal.rows('requests.jsonl')[before['nativeRows']:]
    requests = [row for row in rows if row['phase'] == 'request' and row['path'] == PANEL_PATH]
    responses = [row for row in rows if row['phase'] == 'response' and row['path'] == PANEL_PATH]
    require(len(requests) == len(responses) == 1 and requests[0]['requestId'] == responses[0]['requestId']
            and not requests[0]['query'] and responses[0]['statusCode'] == 401,
            'The unauthenticated protocol negative control lacks a matching real receipt')
    require(after['upstreamRows'] == 0 and all(after['counts'][key] == int(key in ('nativeBalance', 'nativeBalance401'))
            for key in COUNTERS), 'The unauthorized read reached an upstream or changed other counters')
    filename = 'unauthenticated-probe.json'
    guard.save(artifacts / filename, {'consumer': 'Unauthenticated Python protocol negative control, NOT Qt panel proof',
               'probePid': os.getpid(), 'hostId': journal.host_id, 'request': requests[0], 'response': responses[0],
               'before': before, 'after': after})
    return {'receipt': filename, 'nativeRequestId': requests[0]['requestId']}


def exercise(args):
    root = ROOT
    private_directory(root)
    require(Path.cwd() == root, 'Private worker directory mismatch')
    require(not any(key in os.environ for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'AT_SPI_BUS_ADDRESS')),
            'Refusing an inherited desktop')
    namespaces = isolated()
    require({entry[4][0] for entry in socket.getaddrinfo('api.deepseek.com', 443, socket.AF_INET)} == {'127.0.0.1'},
            'The official hostname must resolve only to this private loopback')
    result = {'status': 'failed', 'stage': 'start-stock-host', 'isolation': namespaces, 'phases': [],
              'scope': 'Shipping Qt balance panel; real stock DSH web/base and native bridge; private synthetic providers',
              'claims': {'workspaceViewIsBalanceProof': False, 'naturalProductExit': False},
              'diagnostics': 'Raw Qt and witness stderr discarded; stock-host journal is sanitized by the witness'}
    guard = None
    try:
        tls = make_tls(root / 'tls')
        host_root, receipts = root / 'host', args.artifacts / 'host'
        host_root.mkdir(mode=0o700)
        receipts.mkdir(mode=0o700)
        with ExitStack() as stack:
            host_env = dict(os.environ, **tls)
            host_env.update(HTTPS_PROXY='http://127.0.0.1:18443', NO_PROXY='localhost,127.0.0.1', NODE_USE_ENV_PROXY='1')
            for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
                host_env.pop(key, None)
            host = sp.Popen([str(args.node), str(args.host), str(host_root), str(receipts)], env=host_env, cwd=root,
                            stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
            stack.callback(stop_child, host, result, 'host', host=True)
            require(line(host.stdout.fileno(), 40) == 'DISTRIBUTION_HOST_READY', 'Stock balance witness did not become ready')
            private_file(host_root / 'ready.json')
            ready = json.loads((host_root / 'ready.json').read_bytes())
            require(set(ready) == {'launchUrl', 'sessionId', 'sessionTitle'}, 'Unexpected private readiness schema')
            launch = urlsplit(ready['launchUrl'])
            require(launch.scheme == 'http' and launch.hostname == '127.0.0.1' and launch.port
                    and not launch.username and not launch.password, 'Refusing a non-private authenticated host URL')
            guard = Evidence(ready, host_root / 'evidence-denylist.json')
            guard.check({'sessionId': ready['sessionId'], 'sessionTitle': ready['sessionTitle']})
            guard.audit(args.artifacts)
            startup = json.loads((receipts / 'startup.json').read_bytes())
            require(startup['profile'] == 'web' and '@deepseek-ai/dsh-base' in startup['startedBundles']
                    and startup['entrypoint'] == 'scripts/start-host.mjs' and not startup['browserUse'],
                    'The official stock distribution profile was not started')
            sources = startup['sources']
            require(set(sources) == set(LABELS) and sources['deepseek'] ==
                    {'origin': 'https://api.deepseek.com', 'path': '/user/balance'}, 'Wrong official DeepSeek endpoint')
            gateway = urlsplit(sources['gateway']['origin'])
            require(gateway.scheme == 'http' and gateway.hostname == '127.0.0.1' and gateway.port
                    and not gateway.username and not gateway.password and not gateway.query and not gateway.fragment
                    and gateway.path in ('', '/') and sources['gateway']['path'] == '/api/usage/token/'
                    and sources['gateway']['statusPath'] == '/api/status', 'Wrong private New API endpoints')
            journal = Journal(receipts, startup['hostId'], ready['sessionId'], sources, guard)
            host_identity = identity(host.pid)
            require(host_identity['namespaces'] == namespaces, 'Host escaped the private lane')
            result.update(hostId=startup['hostId'], host=host_identity, sources=sources,
                          nodeSha256=digest(args.node), hostScriptSha256=digest(args.host))
            result['unauthenticatedProbe'] = unauthenticated_probe(journal, launch, guard, args.artifacts)
            result['stage'] = 'start-shipping-qt'
            boot_display(stack, root, isolated_socket_dir=True)
            work = root / 'ui'
            work.mkdir(mode=0o700)
            _private_environment(work)
            ui = _Desktop(args.app, args.app, work, {}, ready, args.artifacts)
            stack.callback(ui.close)
            ui.env.update({key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME', 'XDG_CONFIG_HOME',
                           'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
            ui.main = sp.Popen([str(args.app), '--chat'], env=dict(ui.env, GXDE_DSH_LAUNCH_URL=ready['launchUrl']),
                               cwd=work, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            stack.callback(stop_child, ui.main, result, 'desktop')
            ui.wait('shipping desktop process', lambda: (Path('/proc') / str(ui.main.pid) / 'exe').exists())
            qt_identity = identity(ui.main.pid)
            require(qt_identity['executable'] == str(args.app) and qt_identity['namespaces'] == namespaces,
                    'Not the supplied shipping Qt executable in the same isolated lane')
            xid, area = main_window(ui)
            result['desktop'] = {**qt_identity, 'xid': xid, 'executableSha256': digest(args.app), 'mode': '--chat'}
            result['xvfb'] = identity(int(os.environ['GXDE_ATTACHMENT_XVFB_PID']))
            ui.find('DSH connected')
            ui.click('Open conversation: ' + ready['sessionTitle'])
            ui.find('Current conversation: ' + ready['sessionTitle'])
            result['stage'] = 'enable-real-balance-extension'
            contribution = ui.wait('actual Qt balance contribution discovery', lambda: next(
                (row['balanceContribution'] for row in journal.rows('requests.jsonl')
                 if row['phase'] == 'response' and row.get('balanceContribution')), None))
            require(contribution['state'] == 'ok' and contribution['native'] and any(
                panel['id'] == 'balance' and panel['title'] == TITLE and panel['ready']
                for panel in contribution['contributes']['panels']), 'Qt did not discover the actual ready balance panel')
            require(journal.mark()['counts']['nativeBalance'] == 1, 'Balance was read before the real panel control')
            result['enablement'] = enable_balance(ui)
            require(journal.mark()['counts']['nativeBalance'] == 1,
                    'Enabling the extension must not fetch the unopened balance panel')
            prior = None
            for phase in PHASES:
                result['stage'] = 'render-' + phase
                if prior is not None:
                    before_switch = journal.mark()
                    host.stdin.write(('phase ' + phase + '\n').encode('ascii'))
                    host.stdin.flush()
                    require(line(host.stdout.fileno(), 12) == 'BALANCE_PHASE ' + phase, 'Host phase transition did not complete')
                    # The panel is a static response: provider/admin changes alone must neither reread nor repaint it.
                    ui.wait('previous static balance remains until native reload', lambda: panel_nodes(
                        ui, guard, area, prior, sources))
                    after_switch = journal.mark()
                    require(after_switch['counts'] == before_switch['counts']
                            and after_switch['upstreamRows'] == before_switch['upstreamRows'],
                            'Changing a fixture phase unexpectedly fetched/live-updated balance data')
                before = journal.mark()
                clicked_at = int(time.time() * 1000)
                if prior is None:
                    def panel_control():
                        controls = [node for node in ui.accessibility.nodes(ui.main.pid, role='push button')
                                    if node.visible and node.enabled and node.name == TITLE]
                        require(len(controls) <= 1, 'Ambiguous native balance panel button')
                        return controls[0] if controls else None
                    control = ui.wait('real balance panel button', panel_control)
                    x, y, w, h = control.rect
                    _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', 1)
                else:
                    control = ui.click('Reload panel')
                generation = ui.wait('fresh native balance response for ' + phase,
                                     lambda: journal.generation(phase, before))
                require(identity(host.pid) == host_identity and identity(ui.main.pid) == qt_identity,
                        'The test restarted its host or Qt process between generations')
                attribution = {'hostId': startup['hostId'], 'hostIdentity': host_identity, 'qtIdentity': qt_identity,
                               'nativePeer': native_peer(ui.main.pid, launch.port, generation['request'])}
                visible = capture(ui, guard, area, phase, sources, generation['response'], attribution)
                ui.find('Reload panel', action=True)
                settled = journal.mark()
                require(settled['counts'] == generation['after']['counts']
                        and settled['upstreamRows'] == generation['after']['upstreamRows'],
                        'Unexpected balance traffic after the captured generation')
                generation.update(attribution, clickedAt=clicked_at,
                                  physicalControl={'name': control.name, 'rect': list(control.rect)}, visible=visible)
                guard.save(args.artifacts / (phase + '-receipt.json'), generation)
                result['phases'].append({'balancePhase': phase, 'receipt': phase + '-receipt.json',
                                         'nativeRequestId': generation['request']['requestId'],
                                         'upstreamRequestIds': [row['requestId'] for row in generation['upstream']], **visible})
                prior = phase
            require(host.poll() is None and ui.main.poll() is None, 'A product exited during acceptance')
            result['stage'] = 'stock-cleanup'
        lifecycle = records(receipts / 'lifecycle.jsonl')
        require(result['cleanup']['host']['returncode'] == 0
                and any(row['phase'] == 'stock-shutdown-returned' for row in lifecycle), 'Stock DSH shutdown did not complete')
        result['stage'] = 'reconcile-complete-host-journal'
        reconciliation = journal.reconcile(result['unauthenticatedProbe'], result['phases'])
        guard.save(args.artifacts / 'reconciliation.json', reconciliation)
        result.update(finalCounts=reconciliation['counts'], reconciliation='reconciliation.json')
        guard.audit(args.artifacts)
        result.update(status='passed', stage='complete')
    except Exception as error:
        result['failure'] = {'stage': result['stage'], 'type': type(error).__name__,
                             'check': str(error) if isinstance(error, AssertionError) else type(error).__name__}
        if guard:
            guard.check(result['failure'])
        print(json.dumps(result['failure'], ensure_ascii=False), file=sys.stderr)
    finally:
        if guard:
            guard.save(args.artifacts / 'result.json', result)
        else:
            write_json(args.artifacts / 'result.json', result)
    return 0 if result['status'] == 'passed' else 1


def argv_for(args, *, artifacts=None):
    command = [sys.executable, '-B', str(Path(__file__).resolve())]
    for key in ('app', 'node', 'host'):
        command += ['--' + key, str(getattr(args, key))]
    command += ['--artifacts', str(artifacts or args.artifacts)]
    if args.qt_prefix:
        command += ['--qt-prefix', str(args.qt_prefix)]
    for path in args.runtime:
        command += ['--runtime', str(path)]
    return command


def prepare(args):
    isolated()
    require(not any(key in os.environ for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS')),
            'Refusing inherited desktop/session-bus state')
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
        path = Path(os.environ[key])
        require(contained(path, Path('/mnt')) and not contained(path, args.artifacts), 'Private profile escaped the internal lane')
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        private_directory(path)
    ROOT.mkdir(parents=True, mode=0o700)
    os.chdir(ROOT)
    Path('/tmp/.X11-unix').mkdir(mode=0o1777)
    Path('/tmp/.X11-unix').chmod(0o1777)
    os.execvp('dbus-run-session', ['dbus-run-session', '--', *argv_for(args), '--worker'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('app', 'node', 'host', 'artifacts'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--qt-prefix', type=Path, help='Installed Qt prefix containing lib/, plugins/ and qml/')
    parser.add_argument('--runtime', type=Path, action='append', default=[],
                        help='Read-only dependency root outside the worktree; repeat if necessary')
    parser.add_argument('--namespace', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    for key in ('app', 'node', 'host'):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    args.artifacts = args.artifacts.resolve()
    if args.qt_prefix:
        args.qt_prefix = args.qt_prefix.resolve(strict=True)
    args.runtime = [path.resolve(strict=True) for path in args.runtime]
    if args.namespace:
        prepare(args)
    if args.worker:
        return exercise(args)
    source = Path(__file__).resolve().parents[3]
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    private_directory(lane)
    require(contained(home, lane / 'profile') and home.resolve() == home, 'M9_TEST_HOME must be private to this lane profile')
    require(contained(args.artifacts, lane) and not any(args.artifacts == lane / part
            or contained(args.artifacts, lane / part) for part in ('profile', 'run', 'tmp')),
            'Evidence must be in a lane evidence directory, never in private profiles/run/tmp')
    require(contained(args.host, source), 'Host source must come from this independent worktree')
    require(os.access(args.app, os.X_OK) and os.access(args.node, os.X_OK), 'Built shipping app and Node 24 are required')
    for command in ('bwrap', 'openssl', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox',
                    'xdotool', 'xprop', 'xwininfo', 'xdpyinfo'):
        require(shutil.which(command), 'Missing focused balance prerequisite: ' + command)
    args.artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_directory(args.artifacts)
    output = Path(tempfile.mkdtemp(prefix='balance-', dir=args.artifacts))
    print('Balance UI evidence:', output, flush=True)
    env = {'PATH': str(args.node.parent) + ':/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'M9_LANE': '/mnt', 'M9_TEST_HOME': '/mnt/profile/home', 'HOME': '/mnt/profile/home',
           'USERPROFILE': '/mnt/profile/home', 'DSH_HOME': '/mnt/profile/dsh', 'DSH_AGENTS_HOME': '/mnt/profile/agents',
           'XDG_CONFIG_HOME': '/mnt/profile/home/config', 'XDG_CACHE_HOME': '/mnt/profile/home/cache',
           'XDG_DATA_HOME': '/mnt/profile/home/data', 'XDG_STATE_HOME': '/mnt/profile/home/state',
           'XDG_RUNTIME_DIR': '/mnt/tmp/t/r', 'TMPDIR': '/mnt/tmp/t', 'PYTHONDONTWRITEBYTECODE': '1', 'CI': 'true',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
           'QT_SCALE_FACTOR': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
           'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
           'CHOKIDAR_USEPOLLING': 'true', 'NO_PROXY': 'localhost,127.0.0.1,api.deepseek.com',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/mnt/no-system-bus'}
    env.update({'GXDE_DISTRIBUTION_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
    if args.qt_prefix:
        for key, subdir in (('LD_LIBRARY_PATH', 'lib'), ('QT_PLUGIN_PATH', 'plugins'), ('QML2_IMPORT_PATH', 'qml')):
            require((args.qt_prefix / subdir).is_dir(), 'Installed Qt prefix is missing ' + subdir)
            env[key] = str(args.qt_prefix / subdir)
    mounts = [source, args.app.parent, args.node.parent, *args.runtime]
    if args.qt_prefix:
        mounts.append(args.qt_prefix)
    require(all(path not in (Path('/'), Path('/root'), Path('/home'), Path.home().resolve(), home)
                and path.is_dir() and not lane.is_relative_to(path) and not path.is_relative_to(lane / 'profile')
                for path in mounts),
            'Only specific source/build/runtime directories may be exposed, never private profiles or a lane ancestor')
    (lane / 'run').mkdir(mode=0o700, exist_ok=True)
    private_directory(lane / 'run')
    with tempfile.TemporaryDirectory(prefix='balance-bootstrap-', dir=lane / 'run') as temporary:
        bootstrap = Path(temporary)
        (bootstrap / 'hosts').write_text('127.0.0.1 localhost api.deepseek.com\n::1 localhost\n', encoding='ascii')
        (bootstrap / 'resolv.conf').write_text('nameserver 127.0.0.1\n', encoding='ascii')
        command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--uid', '0', '--gid', '0',
                   '--cap-drop', 'ALL', '--clearenv',
                   '--ro-bind', '/usr', '/usr']
        for path in ('/bin', '/sbin', '/lib', '/lib64'):
            if Path(path).is_symlink():
                command += ['--symlink', os.readlink(path), path]
            elif Path(path).is_dir():
                command += ['--ro-bind', path, path]
        # Populate only public system configuration; hosts/resolv.conf are new regular files, not host symlinks.
        command += ['--tmpfs', '/etc']
        for name in ('alternatives', 'fonts', 'dbus-1', 'ssl/certs', 'ssl/openssl.cnf', 'xdg', 'ld.so.cache',
                     'machine-id', 'nsswitch.conf', 'passwd', 'group', 'localtime'):
            path = Path('/etc') / name
            if path.exists():
                command += ['--ro-bind', str(path), str(path)]
        command += ['--ro-bind', str(bootstrap / 'hosts'), '/etc/hosts',
                    '--ro-bind', str(bootstrap / 'resolv.conf'), '/etc/resolv.conf',
                    '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
                    '--tmpfs', '/mnt', '--dir', '/mnt/profile', '--dir', '/mnt/run', '--dir', '/mnt/tmp',
                    '--dir', '/mnt/evidence', '--bind', str(output), '/mnt/evidence/run', '--chdir', '/mnt']
        exposed = [Path('/usr'), Path('/etc')]
        for path in sorted(set(mounts), key=lambda item: len(item.parts)):
            if any(path == parent or contained(path, parent) for parent in exposed):
                continue
            require(not path.is_relative_to('/mnt'), 'Runtime mounts may not shadow the fresh internal lane')
            command += ['--ro-bind', str(path), str(path)]
            exposed.append(path)
        for key, value in env.items():
            command += ['--setenv', key, value]
        command += ['--', *argv_for(args, artifacts=Path('/mnt/evidence/run')), '--namespace']
        timed_out = False
        with (output / 'launcher.log').open('wb') as log:
            child = sp.Popen(command, cwd=bootstrap, env={'PATH': '/usr/bin:/bin'}, stdout=log, stderr=sp.STDOUT,
                             start_new_session=True)
            try:
                child.wait(timeout=180)
            except sp.TimeoutExpired:
                timed_out = True
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except sp.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
        write_json(output / 'launcher-exit.json', {'returncode': child.returncode, 'timedOut': timed_out,
                   'scope': 'Private bwrap supervisor, not a natural Qt/DSH product-exit result'})
    summary = output / 'result.json'
    if child.returncode != 0 or timed_out or not summary.exists() or json.loads(summary.read_bytes())['status'] != 'passed':
        print('FAIL: private balance witness; see launcher.log and result.json', file=sys.stderr)
        return 1
    print('PASS: actual balance panel, native reloads and per-generation upstream/Qt evidence; cleanup exits recorded separately')
    return 0


if __name__ == '__main__':
    sys.exit(main())
