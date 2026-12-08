#!/usr/bin/python3
"""Private installed-Qt relay witness; only closed-schema observations cross stdio."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as base
from balance_account_x11 import press_panel
from balance_observation import (
    PrivacyGuard, collect_sample, _scan, _ancestry_current, _window_current,
    capture_window_baseline, find_opened_window,
    _ACCESSIBLE, _PROPERTIES, _Incomplete,
)
from attachments.desktop import _Desktop, _Node, _run

APP = Path('/app/desktop')
TITLE = 'Balance witness'
UNIT = 'relay-credits'
STATES = ('missing', 'idle', 'success', 'unavailable')
OPERATIONS = ('open', 'refresh', 'observe', 'query')
SELECTED = 1 << 23
MONEY = re.compile(r'\b[0-9]+(?:\.[0-9]+)?\s+(?:USD|CNY|relay-credits|币种未知)')
ISO_TIME = re.compile(r' · 查询时间 \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$')


def require(condition):
    if not condition:
        raise base.SafeAbort()


def interrupted(_signal, _frame):
    raise TimeoutError()


def emit(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=True, separators=(',', ':')) + '\n')
    sys.stdout.flush()


def receive(timeout=30):
    value = json.loads(base.bounded_line(sys.stdin.fileno(), timeout, 16384))
    require(type(value) is dict)
    return value


def controls(access, pid, *, menu_item=None, role=None, area=None):
    """Metadata first; read only native control names, never application Text."""
    if access._root(pid) is None:
        return []
    try:
        snapshot = _scan(access, pid)
        found = []
        for ref, node in snapshot.nodes.items():
            if not node.visible or 'Action' not in node.interfaces:
                continue
            if role is not None and node.role != role:
                continue
            if menu_item is not None and node.role != 'menu item':
                continue
            if area is not None and not base.inside(node.rect, area):
                continue
            if not _ancestry_current(access, snapshot, ref):
                return []
            name = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
            if menu_item is None or name == menu_item:
                found.append(_Node(name, '', node.rect, node.states, node.interfaces))
        return found
    except _Incomplete:
        return []  # A changing native tree is retried by the bounded UI wait.


def panel_matches(nodes, bounds, mode, state, origin):
    def text(node):
        return node.text or node.name or ''

    def exact(value):
        return list({node.rect: node for node in nodes if text(node) == value}.values())

    label = '中转账期已用' if mode == 'dashboard' else '中转余额'
    labels = {name: exact(name) for name in ('DeepSeek 余额', label, '会话用量', '会话统计')}
    if not exact('账户余额') or not exact('查询余额') or any(len(rows) != 1 for rows in labels.values()):
        return False
    if mode == 'dashboard' and exact('中转余额'):
        return False
    labels = {name: rows[0] for name, rows in labels.items()}
    success = state == 'success'
    expected = {'missing': '未配置', 'idle': '未查询，请显式查询',
                'unavailable': '服务暂不可用（HTTP 503）',
                'success': '12.34 币种未知' if mode == 'dashboard' else '0 ' + UNIT}[state]
    positions = []
    for name in ('DeepSeek 余额', label):
        heading = labels[name]
        x, y, width, height = heading.rect
        bottom = min((other.rect[1] for other in labels.values()
                      if other is not heading and other.rect[1] > y
                      and other.rect[0] < x + width and other.rect[0] + other.rect[2] > x),
                     default=bounds[3])
        block = [node for node in nodes if y + height - 2 <= node.rect[1] < bottom
                 and node.rect[0] >= x - 2 and node.rect[0] + node.rect[2] <= x + width + 2]
        value = expected if name == label else '未配置'
        values = {node.rect for node in block if text(node) == value}
        if len(values) != 1:
            return False
        positions.append(next(iter(values)))
        relay = name == label
        path = '/v1/dashboard/billing/usage' if mode == 'dashboard' else '/api/usage/token/'
        source = origin + path if relay else 'https://api.deepseek.com/user/balance'
        category = ('（账号账期用量，不是剩余额度）' if mode == 'dashboard'
                    else '（令牌；单位来自 /api/status）') if relay else '（账户）'
        caption = '来源：' + source + category
        if relay and success and mode == 'token':
            caption += ' · 令牌已用：7 ' + UNIT
        captions = {node.rect: text(node) for node in block if node.has_caption_url()}
        if len(captions) != 1:
            return False
        actual = next(iter(captions.values()))
        if relay and success:
            if not actual.startswith(caption) or not ISO_TIME.fullmatch(actual[len(caption):]):
                return False
        elif actual != caption:
            return False
    allowed = ({'12.34 币种未知'} if mode == 'dashboard' else {'0 ' + UNIT, '7 ' + UNIT}) if success else set()
    amounts = {match for node in nodes for match in MONEY.findall(text(node))}
    return (positions[0] != positions[1] and amounts == allowed
            and not any('USD' in text(node) or text(node) == '查询中…' for node in nodes))


def observe_panel(ui, area, window, guard, mode, state, origin):
    deadline, stable = time.monotonic() + 8, None
    while True:
        require(ui.main.poll() is None)
        sample = collect_sample(ui.accessibility, ui.main.pid, area,
                                mode='dialog', native_window=window)
        decision = sample.decide('render-nonzero', guard,
                                panel_check=lambda nodes, bounds: panel_matches(nodes, bounds, mode, state, origin))
        require(decision['value_gate_rejected'] is not True and decision['shape_gate_rejected'] is not True)
        if decision['allowed']:
            if stable is None:
                stable = time.monotonic()
            elif time.monotonic() - stable >= .15:
                return
        else:
            require(stable is None)
        require(time.monotonic() < deadline)
        time.sleep(.04)


def observe_header(ui, area, mode, state):
    expected = '0 ' + UNIT if mode == 'token' and state == 'success' else '—'
    region = area[0], area[1], area[2], area[1] + 130
    deadline, stable = time.monotonic() + 6, None
    while True:
        require(ui.main.poll() is None)
        candidates = [node.name for node in controls(ui.accessibility, ui.main.pid, role='push button', area=region)
                      if node.name.startswith(('Balance ', '余额 '))]
        matched = len(candidates) == 1 and candidates[0] in ('Balance ' + expected, '余额 ' + expected)
        if matched:
            if stable is None:
                stable = time.monotonic()
            elif time.monotonic() - stable >= .15:
                return
        else:
            require(stable is None)
        require(time.monotonic() < deadline)
        time.sleep(.04)


def shutdown(ui, window, main_xid):
    if ui is None or ui.main is None:
        return None, False
    normal = False
    try:
        if ui.main.poll() is None and main_xid is not None:
            if window is not None and _window_current(ui.accessibility, ui.main.pid, window):
                press_panel(ui, window, ('Close', '关闭'))
                ui.wait('closed owned balance panel',
                        lambda: not _window_current(ui.accessibility, ui.main.pid, window), timeout=5)
            require(_run('xdotool', 'getwindowpid', main_xid) == str(ui.main.pid))
            _run('xdotool', 'windowactivate', '--sync', main_xid)
            ui.key('alt+F4')
            normal = ui.main.wait(timeout=8) == 0
    finally:
        base.stop(ui.main)
    return ui.main.returncode, normal


def main():
    mode = sys.argv[1] if len(sys.argv) == 2 else None
    stage, ui, window, main_xid = 'bootstrap', None, None, None
    result = {'kind': 'finished', 'passed': False, 'phase': stage, 'exceptionKind': None,
              'observerLine': 0, 'qtPid': None, 'qtExit': None, 'normalShutdown': False, 'queryActions': 0}
    try:
        with ExitStack() as stack:
            try:
                require(mode in ('token', 'dashboard'))
                base.isolated()
                private = receive()
                require(set(private) == {'op', 'launchUrl', 'sessionId', 'origin'} and private['op'] == 'start')
                launch = urlsplit(private['launchUrl'])
                source = urlsplit(private['origin'])
                require(launch.scheme == source.scheme == 'http'
                        and launch.hostname == source.hostname == '127.0.0.1'
                        and launch.port and source.port and not launch.username and not launch.password
                        and not source.username and not source.password and private['origin'] == source.geturl().rstrip('/'))
                require(type(private['sessionId']) is str and len(private['sessionId']) >= 8)
                guard = PrivacyGuard([private['sessionId'], private['launchUrl'],
                                      'GXDE_DSH_LAUNCH_URL', 'DEEPSEEK_API_KEY'], private['launchUrl'])
                stage = 'display'
                base.private_directory(base.ROOT)
                if not os.environ.get('DISPLAY'):
                    base.private_display(stack)
                base.attest_display()
                require(os.environ.get('AT_SPI_BUS_ADDRESS'))
                work = base.ROOT / 'relay-ui'
                work.mkdir(mode=0o700)
                ui = _Desktop(APP, APP, work, {}, {}, Path('/dev/null'))
                stack.callback(ui.accessibility.close)
                # Existing bootstrap helpers now see controls only, not general application content.
                ui.accessibility.nodes = lambda pid, **kwargs: controls(ui.accessibility, pid, **kwargs)
                for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                            'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
                    ui.env[key] = os.environ[key]
                stage = 'start-qt'
                ui.main = sp.Popen([str(APP), '--chat'], cwd=work,
                                   env=dict(ui.env, GXDE_DSH_LAUNCH_URL=private.pop('launchUrl')),
                                   stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
                result['qtPid'] = ui.main.pid
                ui.wait('installed Qt executable', lambda: (Path('/proc') / str(ui.main.pid) / 'exe').exists())
                require(os.path.samefile(Path('/proc') / str(ui.main.pid) / 'exe', APP))
                stage = 'main-window'
                area = base.main_window(ui, sp.DEVNULL)
                main_xid = _run('xdotool', 'getactivewindow')
                require(_run('xdotool', 'getwindowpid', main_xid) == str(ui.main.pid))
                stage = 'select-session'
                ui.click('Open conversation: ' + TITLE)
                ui.wait('selected synthetic session', lambda: any(
                    node.name == 'Open conversation: ' + TITLE and node.states & SELECTED for node in ui.nodes()))
                stage = 'enable-panel'
                base.enable_balance(ui)
                emit({'kind': 'ready', 'qtPid': ui.main.pid})
                while True:
                    stage = 'command'
                    command = receive()
                    if command == {'op': 'shutdown'}:
                        break
                    require(set(command) == {'op', 'state'} and command['op'] in OPERATIONS and command['state'] in STATES)
                    op, state = command['op'], command['state']
                    stage = op
                    if op == 'open':
                        require(window is None)
                        before = capture_window_baseline(ui.accessibility, ui.main.pid)
                        require(before is not None)
                        ui.click('Balance —')
                        window = ui.wait('balance panel opened by header', lambda: find_opened_window(
                            ui.accessibility, ui.main.pid, before))
                    else:
                        require(window is not None)
                        if op == 'refresh':
                            require(base.refresh_balance(ui, window) == (0, 0, 0, 1))
                        elif op == 'query':
                            base.query_balance(ui, window)
                            result['queryActions'] += 1
                    stage = 'panel-' + state
                    observe_panel(ui, area, window, guard, mode, state, private['origin'])
                    stage = 'header-' + state
                    observe_header(ui, area, mode, state)
                    emit({'kind': 'observed', 'op': op, 'state': state, 'panelScoped': True,
                          'headerMatches': True, 'queryActions': result['queryActions']})
                result['passed'] = True
                stage = 'shutdown'
            finally:
                try:
                    result['qtExit'], result['normalShutdown'] = shutdown(ui, window, main_xid)
                finally:
                    if ui is not None and ui.main is not None:
                        result['qtExit'] = ui.main.poll()
                require(result['normalShutdown'] and result['qtExit'] == 0)
    except BaseException as error:
        result['passed'] = False
        result['exceptionKind'] = {'SafeAbort': 'assertion', 'AssertionError': 'assertion',
                                   'DBusException': 'dbus', 'OSError': 'os', 'KeyError': 'key',
                                   'TimeoutExpired': 'timeout', 'TimeoutError': 'timeout',
                                   'BrokenPipeError': 'pipe'}.get(type(error).__name__, 'other')
        frame = error.__traceback__
        while frame:
            if frame.tb_frame.f_code.co_filename == __file__:
                result['observerLine'] = frame.tb_lineno
            frame = frame.tb_next
    result['phase'] = 'complete' if result['passed'] else stage
    emit(result)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    sys.exit(main())
