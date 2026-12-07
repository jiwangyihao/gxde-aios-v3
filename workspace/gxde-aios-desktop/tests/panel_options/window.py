#!/usr/bin/env python3
"""Only physical inputs on the privately installed Qt window. Observe the native tree and stock Host."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import traceback
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from attachments.desktop import _CHECKED, _Desktop, _run
from balance_observation import _ACCESSIBLE, _PROPERTIES, _scan, _window_current
from panel_reading.window import (APP, ENABLED, FOCUSED, SENSITIVE, Panel, _panel_pixels,
                                  active_owned, find_any, finish_host, physical_click)

NAMES = {'Open task': 'open', 'Done task': 'done', 'Task Alpha': 'alpha', 'Task Beta': 'beta'}
ROLES = {'open': 'radio button', 'done': 'radio button', 'alpha': 'check box', 'beta': 'check box'}
PKG = 'gxde-test-panel-options'


def enable(ui, main):
    physical_click(ui, find_any(ui, {'Desktop menu', '桌面菜单'}, 'push button'), main)
    physical_click(ui, find_any(ui, {'Extensions', '扩展'}, 'menu item'), main)
    find_any(ui, {'Community extensions', '社区扩展'})
    xid = _run('xdotool', 'getactivewindow')
    assert xid != main and active_owned(ui, xid)

    def switch():
        matches = [n for n in ui.accessibility.nodes(ui.main.pid, role='check box') if n.name == 'Option witness' and n.enabled]
        assert len(matches) <= 1
        return matches[0] if matches else None

    ui.wait('option plugin in the installed catalog', switch)
    for _ in range(80):
        assert active_owned(ui, xid)
        node = switch()
        if node and node.states & FOCUSED:
            if not node.states & _CHECKED:
                ui.key('space')
            ui.wait('option plugin enabled', lambda: (node := switch()) and node.states & _CHECKED)
            ui.key('Escape')
            ui.wait('back at the chat window', lambda: active_owned(ui, main))
            return
        ui.key('Tab')
    raise AssertionError('extension switch not keyboard reachable')


def controls(panel):
    ui, window = panel.ui, panel.window
    assert active_owned(ui, panel.xid) and _window_current(ui.accessibility, ui.main.pid, window)
    tree = _scan(ui.accessibility, ui.main.pid, window.ref)
    result = {}
    for ref, node in tree.nodes.items():
        if node.role not in ('check box', 'radio button'):
            continue
        name = str(ui.accessibility._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
        if name not in NAMES:
            continue
        key = NAMES[name]
        assert key not in result
        result[key] = {'role': node.role, 'checked': bool(node.states & _CHECKED),
                       'focused': bool(node.states & FOCUSED), 'enabled': bool(node.states & ENABLED and node.states & SENSITIVE),
                       'rect': list(node.rect)}
    return result


def tab_to(panel, key):
    for _ in range(18):
        node = controls(panel).get(key, {})
        if node.get('focused') and node['enabled']:
            return
        panel.key('Tab')
    raise AssertionError('option not reachable by Tab')


def state(panel, selected, focus=None):
    def current():
        nodes = controls(panel)
        panel.scope['lastControls'] = nodes
        if (set(nodes) == set(ROLES) and {k for k, v in nodes.items() if v['checked']} == set(selected)
                and (focus is None or nodes[focus]['focused']) and all(v['enabled'] for v in nodes.values())):
            return nodes
    return panel.ui.wait('confirmed native option state', current)


def capture(panel, nodes, filename):
    rects = [node['rect'] for node in nodes.values()]
    x, y = min(v[0] for v in rects), min(v[1] for v in rects)
    width, height = max(v[0] + v[2] for v in rects) - x, max(v[1] + v[3] for v in rects) - y
    tree = _scan(panel.ui.accessibility, panel.ui.main.pid, panel.window.ref)
    assert active_owned(panel.ui, panel.xid)
    image, _ = _panel_pixels(panel.xid, [x, y, width, height], tree.nodes[tree.root].rect)
    with image:
        image.save(Path('/receipts') / filename)


def exercise(record, stack):
    seat.isolated(); seat.ROOT.mkdir(parents=True, mode=0o700); seat.private_display(stack); seat.attest_display()
    home = Path('/work/host')
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'), DSH_AGENTS_HOME=str(home/'agents'))
    for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
        env.pop(key, None)
    host = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs'))], cwd=home,
                    env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
    stack.callback(seat.stop, host)
    record['stage'] = 'installed-host'
    ready = json.loads(seat.bounded_line(host.stdout.fileno(), 35))
    assert ready.get('ready') and re.fullmatch(r'[0-9a-f]{32}', ready['runId'])
    assert urlsplit(ready['launchUrl']).hostname == '127.0.0.1'

    def observe(command='observe'):
        assert command in ('observe', 'invalidate')
        host.stdin.write((command + '\n').encode('ascii')); host.stdin.flush()
        answer = json.loads(seat.bounded_line(host.stdout.fileno(), 8))
        assert set(answer) == {'posts', 'views', 'handled', 'rows', 'unexpected'} and answer['unexpected'] == 0
        return answer

    record['stage'] = 'installed-chat'
    work = Path('/work/ui'); work.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, work, {}, {}, Path('/receipts')); stack.callback(ui.close)
    ui.main = sp.Popen([str(APP), '--chat'], cwd=work, env=dict(ui.env, GXDE_DSH_LAUNCH_URL=ready.pop('launchUrl')),
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    seat.main_window(ui, sp.DEVNULL)
    main = _run('xdotool', 'getactivewindow')
    assert active_owned(ui, main) and os.path.samefile(Path('/proc') / str(ui.main.pid) / 'exe', APP)
    find_any(ui, {'DSH connected', 'DSH 已连接'})
    title = ready['sessionTitle']; assert title == 'Option witness session'
    physical_click(ui, find_any(ui, {'Open conversation: ' + title, '打开会话：' + title}, action=True), main)
    find_any(ui, {'Current conversation: ' + title, '当前会话：' + title})
    record['stage'] = 'local-extension-enablement'
    enable(ui, main)

    def open_panel():
        return Panel(ui, None, main, {'Option witness'}, PKG, record)

    def invocation(index, action, value, outcome):
        def settled():
            data = observe()
            return data if (len(data['posts']) >= index and len(data['handled']) >= index
                            and 'http' in data['posts'][index-1] and 'result' in data['handled'][index-1]) else None
        data = ui.wait('actual Host response and installed Todo result', settled)
        assert len(data['posts']) == len(data['handled']) == index
        wire, handler = data['posts'][-1], data['handled'][-1]
        assert wire['ownerRequest'] and wire['selectedSession']
        assert wire['action'] == handler['action'] == action and wire['value'] == handler['value'] == value
        assert handler['result'] == outcome
        if outcome == 'saved': assert wire['http'] == 200
        return data

    rows = {'status': [False, 1], 'alpha': [True, 2], 'beta': [False, 1]}
    record['stage'] = 'initial-native-roles'
    panel = open_panel()
    record['initialHost'] = ui.wait('initial Host view response', lambda: h if (h := observe())['views'] else None)
    nodes = state(panel, {'open', 'alpha'})
    record['initial'] = {'ui': nodes, 'host': observe()}
    assert record['initial']['host']['rows'] == rows and record['initial']['host']['views'] == [200]
    assert {k: v['role'] for k,v in nodes.items()} == ROLES
    record['stage'] = 'focus-and-cancel'
    tab_to(panel, 'open'); panel.key('Down'); nodes = state(panel, {'open', 'alpha'}, 'done')
    record['highlight'] = {'ui': nodes, 'host': observe()}; capture(panel, nodes, 'highlight.png')
    assert record['highlight']['host']['posts'] == [] and record['highlight']['host']['handled'] == []
    panel.close(); ui.wait('return to chat', lambda: active_owned(ui, main))
    panel = open_panel(); nodes = state(panel, {'open', 'alpha'})
    record['reopenedAfterCancel'] = {'ui': nodes, 'host': observe()}
    cancel = record['reopenedAfterCancel']['host']; assert cancel['rows'] == rows and cancel['posts'] == cancel['handled'] == []
    record['stage'] = 'explicit-radio'
    tab_to(panel, 'open'); panel.key('Down'); state(panel, {'open', 'alpha'}, 'done'); panel.key('space')
    data = invocation(1, 'status', {'value': 'done'}, 'saved'); rows['status'] = [True, 2]
    nodes = state(panel, {'done', 'alpha'}); assert data['rows'] == rows
    record['radioSaved'] = {'ui': nodes, 'host': data}
    record['stage'] = 'independent-checks'
    tab_to(panel, 'beta'); panel.key('space')
    data = invocation(2, 'tasks', {'values': ['alpha','beta']}, 'saved'); rows['beta'] = [True, 2]
    nodes = state(panel, {'done','alpha','beta'}); assert data['rows'] == rows
    record['bothChecked'] = {'ui': nodes, 'host': data}; capture(panel, nodes, 'both-checked.png')
    tab_to(panel, 'alpha'); panel.key('Return')
    data = invocation(3, 'tasks', {'values': ['beta']}, 'saved'); rows['alpha'] = [False, 3]
    nodes = state(panel, {'done','beta'}); assert data['rows'] == rows
    record['alphaCleared'] = {'ui': nodes, 'host': data}
    record['stage'] = 'stale-revision-refusal'
    tab_to(panel, 'done'); panel.key('Up'); state(panel, {'done','beta'}, 'open')
    before = observe('invalidate'); rows['status'] = [True, 3]
    assert before['rows'] == rows and len(before['posts']) == 3
    panel.key('space'); data = invocation(4, 'status', {'value': 'open'}, 'todo/stale-row')
    assert data['rows'] == rows and data['handled'][-1]['expectedRevision'] == 2
    at_refusal = controls(panel)
    assert not at_refusal.get('open', {}).get('checked')
    record['refusal'] = {'ui': at_refusal, 'host': data}
    refresh = find_any(ui, {'Refresh extension', '刷新扩展'}, 'push button', action=True)
    physical_click(ui, refresh, panel.xid)
    nodes = state(panel, {'done','beta'}); record['afterRefresh'] = {'ui': nodes, 'host': observe()}
    final = record['afterRefresh']['host']; assert final['rows'] == rows and final['posts'] == data['posts'] and final['handled'] == data['handled']
    record['stage'] = 'shutdown'; panel.close(); ui.wait('main active', lambda: active_owned(ui, main))
    ui.key('alt+F4'); record['qtExit'] = ui.main.wait(timeout=8)
    record['hostShutdown'] = finish_host(host, ready['runId'])
    assert record['qtExit'] == 0 and record['hostShutdown']['orderly']
    record['stage'] = 'complete'


if __name__ == '__main__':
    result = {'stage':'setup', 'passed':False}
    try:
        with ExitStack() as scope:
            exercise(result, scope)
        result['passed'] = True
    except Exception as error:
        result['failure'] = {'type': type(error).__name__, 'frames': [f'{Path(x.filename).name}:{x.lineno}' for x in traceback.extract_tb(error.__traceback__)]}
    print(json.dumps(result, separators=(',', ':')))
    sys.exit(0 if result['passed'] else 1)
