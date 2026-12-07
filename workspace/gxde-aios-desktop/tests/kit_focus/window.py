#!/usr/bin/env python3
"""Observe physical keys in one owned Qt panel. No UI strings, URLs or credentials in receipts."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from balance_observation import _ACCESSIBLE, _PROPERTIES
from balance_refresh import RefreshWitness, _operable
from attachments.desktop import _Desktop, _run
from todo_contracts.edit_frame_native import Display, NativeFixture, X

APP = Path('/app/desktop')
FOCUSED = 1 << 12
CONTROL = {'查询余额': 'query', 'Close': 'close', '关闭': 'close', 'Refresh extension': 'reload', '刷新扩展': 'reload'}
FIELDS = {'data', 'patch', 'configuredFrames', 'views', 'posts', 'current', 'ok', 'source', 'unexpected', 'inference'}


def controls(ui, window):
    with RefreshWitness(ui.accessibility, ui.main.pid, window) as witness:
        snapshot = witness.scan()
        query = None
        focus = []
        for ref, node in snapshot.nodes.items():
            label = None
            if _operable(node):
                label = CONTROL.get(str(witness.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name')))
                if label == 'query':
                    assert query is None
                    query = (ref, node.rect)
            if node.states & FOCUSED:
                focus.append(label or ('scroll' if node.role in ('scroll pane', 'scroll bar') else 'other'))
        witness.require_clean(0)
        return query, focus


def enable_balance(ui, main):
    ui.open_desktop_route('Desktop menu', 'Extensions')
    ui.find('Community extensions')
    settings = _run('xdotool', 'getactivewindow')
    assert settings != main and _run('xdotool', 'getwindowpid', settings) == str(ui.main.pid)
    def toggle():
        rows = [item for item in ui.accessibility.nodes(ui.main.pid, role='check box')
                if item.name == seat.TITLE and item.enabled]
        assert len(rows) <= 1
        return rows[0] if rows else None
    ui.wait('installed balance switch in catalog', toggle)
    for _ in range(64):
        assert _run('xdotool', 'getactivewindow') == settings
        item = toggle()
        if item and item.states & FOCUSED:
            if not item.states & seat._CHECKED:
                ui.key('space')
            ui.wait('balance switch enabled', lambda: (current := toggle()) and current.states & seat._CHECKED)
            ui.key('Escape')
            ui.absent('Community extensions')
            return
        ui.key('Tab')
    raise AssertionError('balance switch not reachable by keyboard')


def exercise(result, stack):
    seat.isolated()
    seat.ROOT.mkdir(parents=True, mode=0o700)
    seat.private_display(stack)
    seat.attest_display()
    home = Path('/work/host')
    host = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs'))], cwd=home,
                    env=dict(os.environ, HOME=str(home), USERPROFILE=str(home), DSH_HOME=str(home/'dsh'), DSH_AGENTS_HOME=str(home/'agents')),
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
    stack.callback(seat.stop, host)
    result['stage'] = 'host-ready'
    ready = json.loads(seat.bounded_line(host.stdout.fileno(), 30))
    assert ready.get('ready') is True
    def counts(op='observe'):
        host.stdin.write((op+'\n').encode('ascii')); host.stdin.flush()
        fields = json.loads(seat.bounded_line(host.stdout.fileno(), 8))
        assert set(fields) == FIELDS and all(type(n) is int and n >= 0 for n in fields.values())
        assert not fields['unexpected'] and not fields['inference']
        return fields
    work = Path('/work/ui'); work.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, work, {}, {}, Path('/dev/null')); stack.callback(ui.close)
    ui.main = sp.Popen([str(APP), '--chat'], cwd=work, env=dict(ui.env, GXDE_DSH_LAUNCH_URL=ready.pop('launchUrl')),
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    result['stage'] = 'find-main-window'
    seat.main_window(ui, sp.DEVNULL)
    main = _run('xdotool', 'getactivewindow')
    assert _run('xdotool', 'getwindowpid', main) == str(ui.main.pid)
    assert os.path.samefile(Path('/proc')/str(ui.main.pid)/'exe', APP)
    result['stage'] = 'connect-stock-host'
    ui.find('DSH connected')
    result['stage'] = 'select-witness-session'
    ui.click('Open conversation: Balance witness')
    ui.find('Current conversation: Balance witness')
    result['stage'] = 'enable-balance'
    enable_balance(ui, main)
    result['stage'] = 'open-balance'
    def owned_windows():
        found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid)],
                       text=True, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=3)
        assert found.returncode in (0, 1)
        return set(found.stdout.split())
    before = owned_windows()
    window = seat.click_balance_panel(ui)
    def active_xid():
        active = _run('xdotool', 'getactivewindow')
        added = owned_windows() - before
        return active if added == {active} else None
    result['stage'] = 'identify-active-panel'
    xid = ui.wait('owned extension window', active_xid)
    def key(command, name):
        assert active_xid() == xid
        _run('xdotool', command, name)
    result['stage'] = 'narrow-panel'
    # GXAbstractDialog has fixed min/max dimensions. Resize its transient parent
    # on a genuinely narrow WM work area, not the dialog or its accessible tree.
    screen = NativeFixture()
    stack.callback(screen.close)
    area = dict(x=(screen.screen['width'] - 468) // 2, y=(screen.screen['height'] - 638) // 2, width=468, height=638)
    screen.reserve(area)
    def narrow_area():
        result['workArea'] = screen.workarea()
        return result['workArea'] == area
    ui.wait('WM published narrow work area', narrow_area)
    _run('xdotool', 'windowsize', main, 468, 638)
    def narrow():
        with RefreshWitness(ui.accessibility, ui.main.pid, window) as witness:
            rect = witness.scan().nodes[window.ref].rect
            result['observedBounds'] = rect
            return rect if 0 < rect[2] <= 480 and 0 < rect[3] <= 650 else None
    result['bounds'] = ui.wait('narrow balance window', narrow)
    def tab_to_query():
        for _ in range(12):
            query, focus = controls(ui, window)
            if query and 'query' in focus and seat.inside(query[1], (result['bounds'][0], result['bounds'][1],
                    result['bounds'][0]+result['bounds'][2], result['bounds'][1]+result['bounds'][3])):
                return query[0]
            key('key', 'Tab')
        raise AssertionError('query-tab-stop')
    result['stage'] = 'initial-focus'
    ui.wait('confirmed balance declaration', lambda: counts()['views'] > 0)
    old = tab_to_query()
    result['before'] = {'focus': controls(ui, window)[1], 'host': counts()}
    assert result['before']['host']['views'] >= 1 and result['before']['host']['posts'] == result['before']['host']['source'] == 0
    result['stage'] = 'held-update'
    # Avoid X11's timer-generated repeat pairs while a human-equivalent key is held.
    X.XAutoRepeatOff.argtypes = [Display]
    X.XAutoRepeatOff(screen.display)
    X.XSync(screen.display, False)
    key('keydown', 'space')
    try:
        counts('configure')
        ui.wait('configured frame sent', lambda: counts()['configuredFrames'] > 0)
        def updated():
            query, focus = controls(ui, window)
            return (query, focus) if query and query[0] != old else None
        _, focus = ui.wait('replacement query in same window', updated)
        result['afterUpdate'] = {'focus': focus, 'host': counts(), 'queryReplaced': True}
    finally:
        key('keyup', 'space')
    result['stage'] = 'release'
    # Synchronize with the owned panel after release, then deliberately navigate to query.
    result['afterRelease'] = {'focus': controls(ui, window)[1], 'host': counts()}
    tab_to_query()
    result['beforeExplicit'] = {'focus': controls(ui, window)[1], 'host': counts()}
    for phase in ('afterUpdate', 'afterRelease', 'beforeExplicit'):
        assert result[phase]['host']['posts'] == result[phase]['host']['source'] == 0
    result['stage'] = 'explicit-query'
    key('key', 'Return')
    def received():
        c = counts()
        return c if c['posts'] == c['ok'] == c['source'] == c['current'] == 1 else None
    result['afterExplicit'] = ui.wait('one scoped query and one source GET', received)
    result['stage'] = 'close'
    key('key', 'Escape'); ui.wait('balance panel closed', lambda: active_xid() is None)
    ui.key('alt+F4'); result['qtExit'] = ui.main.wait(timeout=8)
    result['final'] = counts(); host.stdin.close(); result['hostExit'] = host.wait(timeout=10)
    assert result['qtExit'] == result['hostExit'] == 0 and result['final']['posts'] == result['final']['source'] == 1
    result['stage'] = 'focus-after-update'
    assert all('close' in result[phase]['focus'] for phase in ('afterUpdate', 'afterRelease'))
    result['stage'] = 'complete'


if __name__ == '__main__':
    record = {'stage': 'setup', 'passed': False}
    try:
        with ExitStack() as stack:
            exercise(record, stack)
        record['passed'] = True
    except Exception as exc:
        record['exception'] = type(exc).__name__
        import traceback
        record['trace'] = [f'{Path(frame.filename).name}:{frame.lineno}' for frame in traceback.extract_tb(exc.__traceback__)]
    print(json.dumps(record, separators=(',', ':')))
    sys.exit(0 if record['passed'] else 1)
