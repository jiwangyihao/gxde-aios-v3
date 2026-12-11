#!/usr/bin/env python3
"""F083: real Settings/composer/fees UI, saved native costs, then a new Qt + installed Host."""
import argparse
import base64
from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess as sp
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4


MARKERS = ('F083 no-rate', 'F083 upstream-zero', 'F083 missing-usage', 'W8 pricing A', 'W8 pricing B')
TOKENS = {'prompt_tokens': 8, 'completion_tokens': 2, 'total_tokens': 10}
UNKNOWN = '费用估价：不可用（未记录完整用量或适用费率）'
DISCLAIMER = '仅显示最近一次请求在请求时保存的估价快照，不按当前设置重算，也不代表供应商账单；不同币种不折算、不合并。'
READ_METHODS = {'settings/describe', 'session/list', 'session/events', 'session/projections'}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def file_digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def text_of(content):
    return content if isinstance(content, str) else '\n'.join(part['text'] for part in content if part.get('type') == 'text')


def number(value):
    return format(Decimal(str(value)).normalize(), 'f')


def evidence_time(value):
    return (datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
            if isinstance(value, int) else '未提供')


def inside():
    sys.path.insert(0, '/mnt/tests')
    from attachments.desktop import _CHECKED, _SHOWING, _Desktop, _private_environment, _run
    from attachments.verify import boot_display, stop
    from balance_x11 import bounded_line
    from context_window.window import Window, area, inside as contained
    from panel_reading.window import _panel_pixels, active_owned

    class PricingWindow(Window):
        def node(self, name, role=None):
            bounds = area(self.xid)
            matches = [n for n in self.ui.accessibility.nodes(self.ui.main.pid, role=role)
                       if n.name == name and contained(n, bounds)]
            assert len(matches) <= 1, 'ambiguous-control-in-owned-window'
            return matches[0] if matches else None

        def wait_for_dialog(self, description):
            def opened():
                active = sp.run(['xdotool', 'getactivewindow'], capture_output=True, text=True, timeout=3)
                if active.returncode == 1:  # Openbox may briefly have no active window during a handoff.
                    return None
                active.check_returncode()
                xid = active.stdout.strip()
                return xid if xid != self.main and _run('xdotool', 'getwindowpid', xid) == str(self.ui.main.pid) else None
            self.xid = self.ui.wait(description, opened)

    root = Path('/tmp/pricing'); root.mkdir(mode=0o700)
    hp = root / 'host'; hp.mkdir(mode=0o700)
    out, app = Path('/mnt/out'), Path('/mnt/app')
    node = '/mnt/runtime/node_modules/node/bin/node'
    assert 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
    assert os.readlink('/proc/self/ns/net') != os.environ['OUTER_NET']
    assert os.readlink('/proc/self/ns/pid') != os.environ['OUTER_PID']
    assert {name for _, name in socket.if_nameindex()} == {'lo'}
    key = uuid4().hex
    receiver_counts = {'modelRequests': 0, 'walletEndpointRequests': 0, 'unexpectedRequests': 0, 'rejectedRequests': 0}
    requests = []
    report = {'schemaVersion': 2, 'passed': False, 'stage': 'isolated-startup',
              'surface': 'Shipping Qt, genuine GXTK7/Bernese, installed DSH, private Xvfb and synthetic loopback only',
              'limitations': 'Not a physical device, real provider bill, payment, or external service test.',
              'elf': file_digest(app), 'runtimeManifest': file_digest('/mnt/runtime/gxde-host-runtime.json'),
              'receipts': {}, 'readbacks': [], 'turns': [], 'quietReads': [], 'exits': [], 'sendClicks': [],
              'privateEvidence': 'native-{A,B}.private.jsonl are exact decompressed lines from this fixture session. Do not publish.'}

    def persist():
        (out / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')

    def stage(value):
        report['stage'] = value
        persist()

    def finish_process(child, phase, role):
        cleanup = child.poll() is None
        stop(child)
        report.setdefault('processReturns', []).append({'phase': phase, 'role': role, 'pid': child.pid,
                                                       'exit': child.returncode, 'cleanupRequested': cleanup})
        persist()

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == '/api/v0/users/get_user_summary':
                receiver_counts['walletEndpointRequests'] += 1
            else:
                receiver_counts['unexpectedRequests'] += 1
            self.send_response(403); self.end_headers()

        def do_POST(self):
            if self.path != '/v1/chat/completions':
                receiver_counts['unexpectedRequests'] += 1
                self.send_response(403); self.end_headers(); return
            receiver_counts['modelRequests'] += 1
            check = 'client-address'
            try:
                assert self.client_address[0] == '127.0.0.1'
                check = 'authorization'
                assert self.headers.get('authorization') == 'Bearer ' + key and 'cookie' not in self.headers
                check = 'body-size'
                size = int(self.headers['content-length']); assert 0 < size <= 262144
                check = 'json-body'
                req = json.loads(self.rfile.read(size))
                check = 'model-stream'
                assert req['model'] == 'sample' and req['stream'] is True
                check = 'user-messages'
                users = [text_of(message['content']) for message in req['messages'] if message['role'] == 'user']
                assert users and len(requests) < len(MARKERS)
                check = 'current-marker'
                marker = MARKERS[len(requests)]
                assert sum(marker in text for text in users) == 1
                check = 'request-order'
                assert all(row['marker'] != marker for row in requests)
                usage = None if marker == 'F083 missing-usage' else dict(TOKENS)
                if marker == 'F083 upstream-zero':
                    usage.update(cost=0, currency='USD')
                receipt = {'marker': marker, 'requestBodySha256': digest(json.dumps(req, sort_keys=True).encode()),
                           'wireUsage': usage, 'finished': False}
                requests.append(receipt)

                def event(choices, usage=None):
                    payload = {'id': 'pricing-' + str(len(requests)), 'model': 'sample',
                               'object': 'chat.completion.chunk', 'created': 1, 'choices': choices}
                    if usage is not None:
                        payload['usage'] = usage
                    return 'data: ' + json.dumps(payload) + '\n\n'

                # Same OpenAI usage/cost protocol as plugins/test/native-usage, through
                # the real installed adapter. No native event or estimate injection.
                data = (event([{'index': 0, 'delta': {'role': 'assistant', 'content': 'Received ' + marker}, 'finish_reason': None}])
                        + event([{'index': 0, 'delta': {}, 'finish_reason': 'stop'}])
                        + (event([], usage) if usage is not None else '') + 'data: [DONE]\n\n').encode()
                self.send_response(200); self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Content-Length', str(len(data))); self.end_headers()
                self.wfile.write(data); self.wfile.flush(); receipt['finished'] = True
            except Exception as error:
                receiver_counts['rejectedRequests'] += 1
                receiver_counts['lastRejectedType'] = type(error).__name__
                receiver_counts['lastRejectedStage'] = check
                self.close_connection = True

    try:
        with ExitStack() as stack:
            ep = ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
            stack.callback(ep.server_close)
            threading.Thread(target=ep.serve_forever, daemon=True).start(); stack.callback(ep.shutdown)
            receiver = 'http://127.0.0.1:' + str(ep.server_port)
            boot_display(stack, root, isolated_socket_dir=True, screen_size=(1800, 1200))

            def read_protocol(p, prefix, timeout=15):
                line = bounded_line(p.stdout.fileno(), timeout, 1024 * 1024)
                assert line.startswith(prefix.encode() + b' '), 'unexpected-host-observer-receipt'
                return json.loads(line[len(prefix) + 1:])

            def command(p, op, **values):
                assert op in ('observe', 'durable')
                p.stdin.write((json.dumps({'op': op, **values}) + '\n').encode()); p.stdin.flush()
                return read_protocol(p, 'W8_PRICING_' + op.upper())

            def start(mode):
                env = dict(os.environ, HOME=str(hp), USERPROFILE=str(hp), DSH_HOME=str(hp / 'dsh'),
                           DSH_AGENTS_HOME=str(hp / 'agents'), GXDE_TEST_PRICING_KEY=key)
                env.pop('DISPLAY', None); env.pop('AT_SPI_BUS_ADDRESS', None)
                p = sp.Popen([node, '/mnt/tests/model_pricing/host.mjs', mode, receiver], stdin=sp.PIPE, stdout=sp.PIPE,
                             stderr=stack.enter_context((root / ('host-' + mode + '.private.log')).open('wb')),
                             cwd=hp, env=env, bufsize=0)
                stack.callback(finish_process, p, mode, 'Host')
                ready = read_protocol(p, 'W8_PRICING_READY', 35)
                if mode == 'seed':
                    report['installedHost'] = ready['identity']
                else:
                    assert ready['identity'] == report['installedHost']
                link = ready['link']; u = urlsplit(link)
                assert u.hostname == '127.0.0.1' and u.query
                conn = http.client.HTTPConnection(u.hostname, u.port, timeout=8)
                conn.request('GET', u.path + '?' + u.query); response = conn.getresponse()
                assert response.status in (302, 303)
                cookie = next(v.split(';', 1)[0] for k, v in response.getheaders()
                              if k.lower() == 'set-cookie' and v.startswith('dsh-auth-'))
                response.read(); conn.close()

                def rpc(method, args=None):
                    assert method in READ_METHODS, 'observer-is-read-only'
                    c = http.client.HTTPConnection(u.hostname, u.port, timeout=12); rid = str(uuid4())
                    c.request('POST', '/api/' + method,
                              json.dumps({'type': 'client-request', 'method': method, 'rpcId': rid, 'payload': {'args': args or {}}}),
                              {'Cookie': cookie, 'Content-Type': 'application/json', 'x-gxde-pricing-observer': '1'})
                    r = c.getresponse(); body = json.loads(r.read()); c.close()
                    assert r.status == 200 and body['rpcId'] == rid and body['result']['ok'], method
                    return body['result']['value']

                before_ui = command(p, 'observe')
                assert before_ui['sessionPrompts'] == before_ui['walletCommands'] == before_ui['observerPrompts'] == 0
                ui_root = root / ('qt-' + mode); ui_root.mkdir(mode=0o700); _private_environment(ui_root)
                ui = _Desktop(app, app, ui_root, {}, {}, out); stack.callback(ui.accessibility.close)
                ui.main = sp.Popen([app, '--chat'], env=dict(ui.env, GXDE_DSH_LAUNCH_URL=link), cwd=ui_root,
                                   stdout=sp.DEVNULL, stderr=stack.enter_context((root / ('qt-' + mode + '.private.log')).open('wb')))
                stack.callback(finish_process, ui.main, mode, 'Qt')
                xid = ui.window(ui.main.pid, '小埃同学', 15, 35, 1180, 900)
                _run('xdotool', 'windowactivate', '--sync', xid)
                assert Path('/proc', str(ui.main.pid), 'exe').samefile(app)
                ui.find('消息草稿')
                maps = Path('/proc', str(ui.main.pid), 'maps').read_text()
                modules = ('/mnt/sdk/lib/qt6/qml/QtQuick/Controls/Gxde/libgxde_style_plugin.so',
                           '/mnt/sdk/lib/libgxde-bernese-qt6.so.0.1.1')
                assert '/libQt6Core.so.6.8.2\n' in maps and all(path + '\n' in maps for path in modules)
                report.setdefault('processes', []).append({'phase': mode, 'hostPid': p.pid, 'qtPid': ui.main.pid,
                    'qtVersion': '6.8.2', 'loadedSdk': {Path(path).name: file_digest(path) for path in modules},
                    'freshQtHome': True})
                return p, rpc, ui, PricingWindow(ui, xid)

            def events(rpc, sid):
                page = rpc('session/events', {'request': {'address': {'kind': 'session', 'sessionId': sid}, 'maxMessages': 200}})
                assert not page['hasMore']
                return [row['event'] for row in page['records'] if row['type'] == 'event']

            def assistants(rows):
                return [row for row in rows if row['type'] == 'assistant/message']

            def history(rpc, sid):
                # Preserve the original A/B assertions even with earlier unknown/zero turns.
                return [{'seq': row['seq'], 'usage': row['data']['usage']} for row in assistants(events(rpc, sid))
                        if text_of(row['data']['message']['content']) in ('Received W8 pricing A', 'Received W8 pricing B')]

            def quote(rpc):
                section = next(row for row in rpc('settings/describe')['namespaces'] if row['ns'] == 'llm-pi-ai')
                return section['value']['providers']['pricing-test']['models'][0].get('pricing'), section['revision']

            def business(p):
                wire = command(p, 'observe')
                assert wire['observerPrompts'] == 0
                assert wire['walletCommands'] == wire['balanceViews'] == wire['balanceActions'] == 0
                assert receiver_counts['walletEndpointRequests'] == receiver_counts['unexpectedRequests'] == receiver_counts['rejectedRequests'] == 0
                return {'wire': wire, 'receiver': dict(receiver_counts)}

            def quiet_read(label, p, before, settings_writes=0):
                # Drain native paint/queued dispatch without synthesizing a page event.
                time.sleep(.25)
                after = business(p)
                expected_wire = {**before['wire'], 'settingsMutations': before['wire']['settingsMutations'] + settings_writes}
                assert after['wire'] == expected_wire and after['receiver'] == before['receiver'], 'unexpected-business-work'
                report['quietReads'].append({'stage': label, 'before': before, 'after': after, 'explicitSettingsWrites': settings_writes})

            def capture(win, name, nodes, visible_nodes=None):
                assert nodes and active_owned(win.ui, win.xid)
                bounds = area(win.xid)
                assert all(contained(n, bounds) for n in nodes), 'capture-outside-owned-visible-window'
                left = min(n.rect[0] for n in nodes); top = min(n.rect[1] for n in nodes)
                right = max(n.rect[0] + n.rect[2] for n in nodes); bottom = max(n.rect[1] + n.rect[3] for n in nodes)
                labels = [{'name': n.name, 'text': n.text, 'rect': list(n.rect)} for n in nodes]
                # Public candidates contain control strips only, not connection fields,
                # the profile path, endpoint/provenance URL lines, or the desktop root.
                for n in win.ui.nodes() if visible_nodes is None else visible_nodes:
                    x, y, width, height = n.rect
                    if x < right and x + width > left and y < bottom and y + height > top:
                        assert key not in n.name + n.text
                        assert not re.search(r'https?://|Bearer\s|/tmp/|/mnt/|/root/', n.name + '\n' + n.text), 'unsafe-public-capture'
                shot, local_crop = _panel_pixels(win.xid, (left, top, right - left, bottom - top),
                                                (bounds[0], bounds[1], bounds[2] - bounds[0], bounds[3] - bounds[1]))
                lo, hi = shot.convert('L').getextrema(); assert hi - lo >= 24, 'labels-not-visibly-rendered'
                path = out / (name + '.png'); shot.save(path)
                sample = {'case': name, 'guiPid': win.ui.main.pid, 'xid': win.xid, 'image': path.name,
                          'sha256': file_digest(path), 'windowLocalCrop': list(local_crop), 'nodes': labels}
                report['readbacks'].append(sample); persist()
                return sample

            def reach_control(win, name, role=None):
                for _ in range(64):
                    if node := win.node(name, role):
                        if node.states & _SHOWING:
                            return node
                    win.key('Tab')
                raise AssertionError('native-control-not-visibly-reachable')

            def set_field(win, name, value):
                labels = {'报价币种', '输入单价', '输出单价', '计价分母（token）', '计价单位', '保存模型报价',
                          '缓存读取单价（可选）', '缓存写入单价（可选）'}
                report.setdefault('fieldAttempts', []).append({'field': name,
                    'visiblePricingControls': [{'name': n.name, 'rect': list(n.rect)} for n in win.ui.nodes() if n.name in labels]})
                persist()
                reach_control(win, name)
                win.click(name); win.key('ctrl+a'); win.key('BackSpace')
                _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', value)
                win.ui.wait('rendered ' + name, lambda: (n := win.node(name)) and n.text == value)

            def open_settings_for_pricing(win):
                assert win.xid == win.main
                win.key('ctrl+comma')
                win.wait_for_dialog('owned stock settings window')
                title = _run('xdotool', 'getwindowname', win.xid)
                assert title.split(' — ')[0] == '工作台设置', 'not-the-workbench-settings-dialog'
                transient = re.search(r'0x[0-9a-fA-F]+', _run('xprop', '-id', win.xid, 'WM_TRANSIENT_FOR'))
                assert transient and int(transient[0], 16) == int(win.main), 'settings-not-transient-to-chat'
                win.click('模型请求', 'list item')

            def open_editor(win):
                open_settings_for_pricing(win); win.click('请求设置模型')
                win.click('选择请求设置模型：pricing-test / sample', 'list item')
                win.click('计价单位', 'radio button')
                win.ui.wait('Pricing radio selected', lambda: (n := win.node('计价单位', 'radio button')) and n.states & _CHECKED)
                form = {'qtPid': win.ui.main.pid, 'settingsXid': win.xid, 'chatXid': win.main,
                        'checkedRadio': '计价单位', 'writableFields': []}
                report.setdefault('settingsForms', []).append(form)
                for name in ('计价分母（token）', '报价币种', '输入单价', '输出单价',
                             '缓存读取单价（可选）', '缓存写入单价（可选）'):
                    node = reach_control(win, name)
                    assert node.enabled and node.states & _SHOWING, 'pricing-field-not-writable'
                    form['writableFields'].append(name)
                report['pricingRadioSelected'] = True
                persist()

            def save_rate(win, rpc, units, label):
                for name, value in [('报价币种', 'USD'), ('输入单价', '2'), ('输出单价', '4'), ('计价分母（token）', str(units))]:
                    set_field(win, name, value)
                reach_control(win, '保存模型报价'); win.click('保存模型报价')
                q = win.ui.wait('authorized quote persisted', lambda: q if (q := quote(rpc)[0]) and q['perTokens'] == units else None)
                assert q['source'] == 'custom' and q['origin'] == receiver and q['currency'] == 'USD'
                assert q['input'] == 2 and q['output'] == 4 and 'cachedRead' not in q and 'cachedWrite' not in q
                for name in ('报价币种', '输入单价', '输出单价', '计价分母（token）'):
                    capture(win, label + '-setting-' + str(len(report['readbacks'])), [reach_control(win, name)])
                return q

            def reveal(win, text, pane_name):
                pane = win.node(pane_name, 'panel'); assert pane, 'accounting-scroll-pane-not-exposed'
                bounds = (pane.rect[0], pane.rect[1], pane.rect[0] + pane.rect[2], pane.rect[1] + pane.rect[3])
                window_bounds = area(win.xid)
                for _ in range(18):
                    matches = [n for n in win.ui.nodes() if n.name == text and contained(n, bounds) and contained(n, window_bounds)]
                    assert len(matches) <= 1
                    if matches:
                        return matches[0]
                    assert active_owned(win.ui, win.xid)
                    x, y, width, height = pane.rect
                    _run('xdotool', 'mousemove', x + width - 20, y + height // 2, 'click', 5)
                    time.sleep(.12)
                raise AssertionError('accounting-label-not-physically-readable')

            def read_fee_labels(win, label, expected):
                pane = win.node('会话费用', 'panel'); assert pane, 'accounting-scroll-pane-not-exposed'
                bounds = (pane.rect[0], pane.rect[1], pane.rect[0] + pane.rect[2], pane.rect[1] + pane.rect[3])
                window_bounds = area(win.xid)
                remaining = set(expected)
                for page in range(18):
                    visible = win.ui.nodes()
                    selected = [n for n in visible if n.name in remaining and contained(n, bounds) and contained(n, window_bounds)]
                    names = {n.name for n in selected}
                    assert len(names) == len(selected), 'ambiguous-visible-fee-label'
                    if selected:
                        capture(win, label + '-fees-' + str(page), selected, visible)
                        remaining -= names
                    if not remaining:
                        return
                    assert active_owned(win.ui, win.xid)
                    x, y, width, height = pane.rect
                    _run('xdotool', 'mousemove', x + width - 20, y + height // 2, 'click', 5)
                    time.sleep(.12)
                raise AssertionError('frozen-fee-labels-not-physically-readable')

            def fees(p, rpc, ui, win, sid, row, label):
                stage(label)
                before = business(p); saved = assistants(events(rpc, sid))
                assert saved[-1] == row and win.xid == win.main
                buttons = [n for n in ui.nodes() if n.name.startswith('上下文用量：') and n.enabled]
                assert len(buttons) == 1
                win.click(buttons[0].name); win.wait_for_dialog('real accounting dialog')
                if win.node('用量与上下文'):
                    win.click('用量与上下文')
                serial = '最近一次用量 · 记录 #' + str(row['seq']) + ' · pricing-test / sample'
                capture(win, label + '-serial', [reveal(win, serial, '上下文')])
                win.click('会话费用', 'page tab')
                usage = row['data'].get('usage', {})
                reported = usage.get('reportedCost')
                reported_text = '未报告' if reported is None else number(reported['amount']) + ' ' + reported['currency']
                expected = ['费用记录（估价不等于账单）', '最近一次上游实报费用：' + reported_text]
                estimate = usage.get('estimatedCost')
                if estimate is None:
                    expected.append(UNKNOWN)
                    assert not any(n.name.startswith(('已保存的计价分母：', '已保存费率修订：', '输入单价：')) for n in ui.nodes())
                else:
                    rate = estimate['rate']
                    assert all(estimate[key] == rate[key] for key in ('currency', 'perTokens', 'revision', 'source'))
                    expected.extend(['最近一次用户自定费率估价：' + number(estimate['amount']) + ' ' + estimate['currency'],
                                     '已保存的计价分母：' + str(estimate['perTokens']) + ' tokens',
                                     '已保存费率修订：' + estimate['revision'],
                                     '输入单价：' + number(rate['input']) + ' ' + rate['currency'] + ' / ' + str(rate['perTokens'])
                                     + ' tokens · 输出单价：' + number(rate['output']) + ' ' + rate['currency'] + ' / ' + str(rate['perTokens']) + ' tokens',
                                     '地区：' + rate.get('region', '未提供') + ' · 部署范围：' + rate.get('deploymentScope', '未提供'),
                                     '费率来源：' + rate['source'],
                                     '费率证据复核时间：' + evidence_time(rate.get('reviewedAt')),
                                     '请求时间：' + evidence_time(estimate['at'])])
                    assert 'cachedRead' not in rate and 'cachedWrite' not in rate
                    assert not any(n.name.startswith('缓存读单价：') for n in ui.nodes())
                    if 'effectiveFrom' in rate or 'effectiveTo' in rate:
                        expected.append('估价证据覆盖：' + evidence_time(rate.get('effectiveFrom'))
                                        + ' ≤ 请求时间 < ' + evidence_time(rate.get('effectiveTo')))
                expected.append(DISCLAIMER)
                totals = rpc('session/projections', {'request': {'sessionId': sid}})['values']['sessionStats'].get('reportedTotals', {})
                expected.append('会话上游实报合计（USD）：0 USD' if totals else '会话上游实报合计：未报告')
                if totals:
                    assert totals == {'USD': 0}
                read_fee_labels(win, label, expected)
                report.setdefault('feeBindings', []).append({'stage': label, 'sessionId': sid, 'nativeSeq': row['seq'],
                    'reported': reported, 'estimate': None if estimate is None else {
                        key: estimate[key] for key in ('amount', 'currency', 'perTokens', 'revision', 'source')},
                    'labels': expected})
                win.close_dialog()
                assert assistants(events(rpc, sid)) == saved
                quiet_read(label, p, before)

            def native_snapshot(p, rpc, sid, label):
                stage('persisted-' + label)
                value = command(p, 'durable', sessionId=sid)
                assert not value.get('failed'), 'native-generation-not-readable: ' + str(value.get('code'))
                assert value['assistants'] == assistants(events(rpc, sid)), 'full-native-and-public-assistant-rows-differ'
                assert [r['seq'] for r in value['rows']] == [r['seq'] for r in value['assistants']]
                for row in value['rows']:
                    raw = base64.b64decode(row['rawBase64'], validate=True)
                    assert digest(raw) == row['sha256'] and key.encode() not in raw
                report.setdefault('nativeSnapshots', {})[label] = {
                    'physicalSha256': value['physicalSha256'], 'decodedSha256': value['decodedSha256'], 'frames': value['frames'],
                    'rows': [{'seq': row['seq'], 'sha256': row['sha256']} for row in value['rows']]}
                return value

            def send(p, rpc, ui, win, sid, marker):
                stage('compose-' + marker)
                prior = events(rpc, sid); before = business(p)
                assert win.xid == win.main and not ui.find('消息草稿').text
                win.click('消息草稿')
                ui.wait('native composer focus', lambda: win.node('消息草稿').states & (1 << 12))
                _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', marker)
                ui.wait('exact visible outgoing marker', lambda: ui.find('消息草稿').text == marker)
                name = marker.replace(' ', '-')
                capture(win, name + '-composer', [ui.find('消息草稿')])
                quiet_read('draft-' + marker, p, before)
                win.click('发送')  # The only submission, exactly once; observer cannot invoke session/prompt.
                report['sendClicks'].append({'marker': marker, 'sessionId': sid, 'qtPid': ui.main.pid})

                def completed():
                    rows = events(rpc, sid)
                    ends = [r for r in rows if r['type'] == 'turn/end']
                    count = len([r for r in prior if r['type'] == 'turn/end'])
                    assert len(ends) <= count + 1, 'duplicate-native-turn'
                    if len(ends) == count + 1:
                        reason = ends[-1]['data']['reason']
                        if reason['kind'] != 'completed':
                            new = [row for row in rows if row['seq'] > (prior[-1]['seq'] if prior else -1)]
                            report['turnFailure'] = {'marker': marker, 'reasonKind': reason['kind'],
                                'eventTypes': [row['type'] for row in new],
                                'receiver': {'modelRequests': receiver_counts['modelRequests'],
                                    'unexpectedRequests': receiver_counts['unexpectedRequests'],
                                    'rejectedRequests': receiver_counts['rejectedRequests'],
                                    'lastRejectedType': receiver_counts.get('lastRejectedType'),
                                    'lastRejectedStage': receiver_counts.get('lastRejectedStage')},
                                'providerResponses': [{'marker': row['marker'], 'finished': row['finished'],
                                    'wireUsage': row['wireUsage']} for row in requests]}
                            persist()
                            raise AssertionError('native-turn-not-completed-' + reason['kind'])
                        return rows

                rows = ui.wait('real native turn completed', completed, 25)
                new = [row for row in rows if row['seq'] > (prior[-1]['seq'] if prior else -1)]
                assert not any(row['type'] in ('assistant/attempt', 'llm/retry', 'tool/call', 'tool/result') for row in new)
                user_rows = [row for row in new if row['type'] == 'user/message']
                users = [row for row in user_rows if text_of(row['data']['content']).strip() == marker]
                settled = assistants(new)
                report.setdefault('nativeTurnShapes', []).append({'marker': marker, 'eventTypes': [row['type'] for row in new],
                    'userSequences': [row['seq'] for row in user_rows], 'matchedPromptSequences': [row['seq'] for row in users],
                    'markerOccurrences': sum(marker in text_of(row['data']['content']) for row in user_rows),
                    'assistantSequences': [row['seq'] for row in settled]})
                persist()
                assert len(users) == sum(marker in text_of(row['data']['content']) for row in user_rows) == len(settled) == 1
                assert text_of(users[0]['data']['content']).strip() == marker
                row = settled[0]
                assert text_of(row['data']['message']['content']) == 'Received ' + marker
                assert row['data']['message']['source']['provider'] == 'pricing-test' and row['data']['message']['source']['model'] == 'sample'
                after = business(p)
                assert after['wire']['sessionPrompts'] == before['wire']['sessionPrompts'] + 1
                assert after['receiver']['modelRequests'] == before['receiver']['modelRequests'] + 1
                dispatches = after['wire']['prompts'][len(before['wire']['prompts']):]
                assert len(dispatches) == 1 and dispatches[0]['ordinal'] == after['wire']['sessionPrompts']
                assert dispatches[0]['status'] == 200 and not dispatches[0]['observer']
                source = users[0]['data']['source']
                request_id = source['rpcId']
                assert source['kind'] == 'user' and isinstance(request_id, str) and request_id
                assert all(event['data']['source'].get('rpcId') != request_id for event in prior if event['type'] == 'user/message')
                assert requests[-1]['marker'] == marker and requests[-1]['finished']
                ui.wait('composer cleared after actual send', lambda: not ui.find('消息草稿').text)
                reply = ui.wait('visible received marker', lambda: next((n for n in ui.nodes() if (n.text or n.name).strip() == 'Received ' + marker), None))
                capture(win, name + '-answer', [reply])
                report['turns'].append({'marker': marker, 'sessionId': sid, 'userSeq': users[0]['seq'],
                                        'assistantSeq': row['seq'], 'nativeRequestId': request_id,
                                        'dispatch': dispatches[0], 'wire': requests[-1]})
                return row

            def estimate(row, q, amount):
                usage = row['usage']; money = usage['estimatedCost']
                assert usage['inputTokens'] == 8 and usage['outputTokens'] == 2
                assert 'reportedCost' not in usage and Decimal(str(money['amount'])) == Decimal(amount)
                assert money['currency'] == 'USD' and money['perTokens'] == q['perTokens']
                assert money['revision'] == q['revision'] and money['source'] == 'custom' and money['rate'] == q
                assert usage['route']['provider'] == 'pricing-test' and usage['route']['model'] == 'sample'
                assert usage['route']['origin'] == receiver and money['at'] == usage['route']['at']
                return {'seq': row['seq'], 'inputTokens': 8, 'outputTokens': 2, 'amount': money['amount'],
                        'currency': money['currency'], 'perTokens': money['perTokens'], 'source': 'custom', 'revision': q['revision']}

            def quit(p, ui, win, mode, baseline):
                if win.xid != win.main:
                    win.close_dialog()
                win.key('alt+F4'); assert ui.main.wait(12) == 0
                after_qt_exit = business(p)
                assert after_qt_exit == baseline, 'late-business-work-before-Qt-exit'
                response, _ = p.communicate(input=b'{"op":"quit"}\n', timeout=15)
                rows = [line for line in response.splitlines() if line.startswith(b'W8_PRICING_STOP ')]
                assert len(rows) == 1 and p.returncode == 0
                counts = json.loads(rows[0].split(b' ', 1)[1])
                final_receiver = dict(receiver_counts)
                report['exits'].append({'phase': mode, 'hostPid': p.pid, 'qtPid': ui.main.pid,
                                        'hostExit': p.returncode, 'qtExit': ui.main.returncode,
                                        'orderlyHostStopAcknowledged': True, 'finalInputCounters': counts,
                                        'afterQtExitCounters': after_qt_exit, 'finalReceiverCounters': final_receiver})
                assert counts == after_qt_exit['wire'], 'late-installed-command-before-Host-stop'
                assert final_receiver == after_qt_exit['receiver'], 'late-provider-request-during-Host-stop'

            p, rpc, ui, win = start('seed')
            assert rpc('session/list', {'_request': {}})['items'] == []
            win.click('新会话'); win.wait_for_dialog('owned new conversation dialog')
            set_field(win, '主机工作目录（可留空）', str(hp / 'project'))
            win.click('确认'); ui.wait('native session dialog closed', lambda: active_owned(ui, win.main)); win.xid = win.main
            inventory = ui.wait('one UI-created native session', lambda: rpc('session/list', {'_request': {}})['items'])
            assert len(inventory) == 1
            sid = inventory[0]['sessionId']; report['sessionId'] = sid
            assert command(p, 'observe')['sessionCreates'] == 1

            stage('invalid-rate-preserved')
            open_editor(win); assert quote(rpc)[0] is None
            initial_fields = [('报价币种', 'USD'), ('输入单价', '2'), ('输出单价', '4'),
                              ('计价分母（token）', '100'), ('缓存读取单价（可选）', '0'),
                              ('缓存写入单价（可选）', '0')]
            for name, value in initial_fields:
                set_field(win, name, value)
            for index, (name, _) in enumerate(initial_fields):
                capture(win, 'invalid-form-field-' + str(index), [reach_control(win, name)])
            set_field(win, '计价分母（token）', '0')
            before_quote, before = quote(rpc), business(p)
            reach_control(win, '保存模型报价'); win.click('保存模型报价')
            feedback = ui.wait('invalid denominator feedback', lambda: next((n for n in ui.nodes() if '计价分母必须是' in n.name), None))
            capture(win, 'invalid-denominator', [feedback])
            assert quote(rpc) == before_quote and requests == []
            win.close_dialog(); quiet_read('invalid-denominator', p, before)

            no_rate = send(p, rpc, ui, win, sid, MARKERS[0])
            usage = no_rate['data']['usage']
            assert usage['inputTokens'] == 8 and usage['outputTokens'] == 2
            assert 'estimatedCost' not in usage and 'reportedCost' not in usage
            fees(p, rpc, ui, win, sid, no_rate, 'unknown-no-rate')
            open_editor(win); qa = save_rate(win, rpc, 100, 'A'); win.close_dialog()
            zero = send(p, rpc, ui, win, sid, MARKERS[1])
            assert zero['data']['usage']['reportedCost'] == {'amount': 0, 'currency': 'USD', 'source': 'upstream'}
            assert Decimal(str(zero['data']['usage']['estimatedCost']['amount'])) == Decimal('0.24')
            fees(p, rpc, ui, win, sid, zero, 'explicit-upstream-zero')
            missing = send(p, rpc, ui, win, sid, MARKERS[2])
            assert not missing['data'].get('usage'), 'missing-usage-became-measured-zero'
            fees(p, rpc, ui, win, sid, missing, 'unknown-missing-usage-after-zero')

            a_row = send(p, rpc, ui, win, sid, MARKERS[3])
            a = history(rpc, sid); assert len(a) == 1
            report['receipts']['A'] = estimate(a[0], qa, '0.24')
            fees(p, rpc, ui, win, sid, a_row, 'A-latest')
            a_native = native_snapshot(p, rpc, sid, 'A-original')
            before = business(p); open_editor(win); qb = save_rate(win, rpc, 1000, 'B'); win.close_dialog()
            assert qb['revision'] != qa['revision'] and history(rpc, sid) == a
            assert [r['marker'] for r in requests] == list(MARKERS[:4])
            quiet_read('rate-B-saved-without-send', p, before, settings_writes=1)
            assert native_snapshot(p, rpc, sid, 'A-after-rate-edit') == a_native
            fees(p, rpc, ui, win, sid, a_row, 'A-still-latest-after-rate-B')

            b_row = send(p, rpc, ui, win, sid, MARKERS[4])
            ab = history(rpc, sid); assert len(ab) == 2 and ab[0] == a[0]
            report['receipts']['B'] = estimate(ab[1], qb, '0.024')
            fees(p, rpc, ui, win, sid, b_row, 'B-latest')
            ab_native = native_snapshot(p, rpc, sid, 'AB-before-cold')
            assert ab_native['assistants'][:-1] == a_native['assistants'] and ab_native['rows'][:-1] == a_native['rows']
            for label, row in [('A', a_row), ('B', b_row)]:
                raw = next(value for value in ab_native['rows'] if value['seq'] == row['seq'])
                (out / ('native-' + label + '.private.jsonl')).write_bytes(base64.b64decode(raw['rawBase64'], validate=True))
            live_counts = business(p)
            assert live_counts['wire']['sessionPrompts'] == len(MARKERS) == len(report['sendClicks'])
            pid, qtpid = p.pid, ui.main.pid
            quit(p, ui, win, 'seed', live_counts)

            stage('new-Qt-and-Host-cold-read')
            p, rpc, ui, win = start('reopen')
            assert p.pid != pid and ui.main.pid != qtpid
            before = business(p)
            assert before['wire']['sessionPrompts'] == before['wire']['settingsMutations'] == 0
            entries = ui.wait('one cold native sidebar row', lambda: [n for n in ui.nodes() if n.name.startswith('打开会话：')])
            assert len(entries) == 1
            win.sidebar(entries[0].name.removeprefix('打开会话：'))
            reply = ui.wait('cold original B answer', lambda: next((n for n in ui.nodes() if (n.text or n.name).strip() == 'Received W8 pricing B'), None))
            capture(win, 'cold-B-answer', [reply])
            assert history(rpc, sid) == ab
            fees(p, rpc, ui, win, sid, b_row, 'B-cold-latest')
            open_editor(win)
            cold_denominator = reach_control(win, '计价分母（token）')
            assert cold_denominator.text == '1000'
            capture(win, 'cold-setting-denominator', [cold_denominator])
            assert quote(rpc)[0] == qb
            win.close_dialog()
            assert native_snapshot(p, rpc, sid, 'AB-after-cold') == ab_native
            assert history(rpc, sid) == ab and [r['marker'] for r in requests] == list(MARKERS)
            quiet_read('entire-cold-open-and-pages', p, before)
            quit(p, ui, win, 'reopen', before)
            report.update(passed=True, stage='complete', coldFullUsageUnchanged=True,
                          coldFullNativeRowsByteAndFieldUnchanged=True,
                          realRequests=len(requests), walletEndpointRequests=receiver_counts['walletEndpointRequests'],
                          noRateUnknown=True, missingUsageUnknown=True, explicitReportedZeroDistinctFromAbsent=True)
            persist()
            print('PASS F083: native UI A 0.24 USD /100; B 0.024 USD /1000; frozen latest fees and original native rows survive cold reopen')
    except BaseException as error:
        report['failure'] = {'type': type(error).__name__, 'stage': report['stage']}
        persist()
        raise


def main():
    if sys.argv[1:] == ['--inside']:
        return inside()
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('rootfs', 'sdk', 'runtime', 'app', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args(); os.umask(0o077); args.output.mkdir(parents=True, exist_ok=False)
    command = ['bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--cap-drop', 'ALL', '--clearenv',
               '--ro-bind', args.rootfs.resolve(strict=True), '/', '--proc', '/proc', '--dev', '/dev',
               '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/dev/shm', '--tmpfs', '/mnt',
               '--ro-bind', args.sdk.resolve(strict=True), '/mnt/sdk', '--ro-bind', args.runtime.resolve(strict=True), '/mnt/runtime',
               '--ro-bind', args.app.resolve(strict=True), '/mnt/app',
               '--ro-bind', Path(__file__).resolve().parents[1], '/mnt/tests', '--bind', args.output.resolve(), '/mnt/out', '--chdir', '/tmp']
    env = {'PATH': '/usr/bin:/bin', 'HOME': '/tmp/home', 'XDG_RUNTIME_DIR': '/tmp/run', 'LD_LIBRARY_PATH': '/mnt/sdk/lib',
           'QML_IMPORT_PATH': '/mnt/sdk/lib/qt6/qml', 'QT_QUICK_BACKEND': 'software', 'QT_QPA_PLATFORM': 'xcb',
           'QT_ACCESSIBILITY': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'OUTER_NET': os.readlink('/proc/self/ns/net'),
           'OUTER_PID': os.readlink('/proc/self/ns/pid'), 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus',
           'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'PYTHONDONTWRITEBYTECODE': '1'}
    for key, value in env.items():
        command += ['--setenv', key, value]
    command += ['--', '/bin/sh', '-ec',
                'umask 077; mkdir -p /tmp/home /tmp/run /tmp/locales /tmp/.X11-unix; chmod 1777 /tmp/.X11-unix; '
                'localedef --no-archive -i zh_CN -f UTF-8 /tmp/locales/zh_CN.UTF-8; '
                'export LOCPATH=/tmp/locales LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8; '
                'exec dbus-run-session -- python3 -B /mnt/tests/model_pricing/window.py --inside']
    sp.run(command, check=True, timeout=300)


if __name__ == '__main__':
    main()
