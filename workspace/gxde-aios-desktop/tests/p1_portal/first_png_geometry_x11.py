#!/usr/bin/env python3
"""First PNG in the shipping --portal: frame, fixed footer, scrollable factory and row menu on a real local service."""
import argparse
from contextlib import ExitStack
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess as sp
import sys
import time

HERE = Path(__file__).resolve().parent
# Insets in native pixels on a 2560 x 1600 screen. No action places or resizes the mapped Portal.
# The last work area is shorter than the ordinary minimum client height (216 * 1.75).
SCENES = {'roomy': (37, 24, 50, '100'), 'edge': (37, 24, 50, '-0'),
          'limited': (37, 300, 674, '-0'), 'short': (71, 575, 650, '-0')}


def work_area(scene):
    left, top, bottom, _ = SCENES[scene]
    return [left, top, 2560-left-19, 1600-top-bottom]


def control(nodes, name, *, toggle=False):
    # A tooltip (and its text node) may share the button's accessible name and Action interface.
    flag = 1 << (41 if toggle else 11)  # AT-SPI CHECKABLE or FOCUSABLE
    matches = [n for n in nodes if n.name == name and n.enabled and n.states & flag
               and 'Action' in n.interfaces and 'Text' not in n.interfaces]
    if len(matches) > 1:
        raise AssertionError('Ambiguous physical control: ' + name)
    return matches[0] if matches else None


def body_control(ui, name, direction, *, toggle=False, scroll_first=False):
    """Use the outer page, not the nested staging list. An offscreen accessible item is not a hit target."""
    def locate():
        nodes = ui.nodes()
        header = control(nodes, '添加文本')
        footer = control(nodes, '固定传送门面板', toggle=True)
        rect = ui.geometry()['client']
        x, y, width, height = rect
        lo, hi = header.rect[1] + header.rect[3], footer.rect[1]
        n = control(nodes, name, toggle=toggle)
        usable = n and x <= n.rect[0] and n.rect[0] + n.rect[2] <= x + width and lo <= n.rect[1] and n.rect[1] + n.rect[3] <= hi
        return n, usable, lo, hi, (x + width//16, (lo + hi)//2)

    # The private names are unique. Measure positions relative to the header so a native move is not a scroll.
    moves = []
    for _ in range(18):
        node, usable, top, bottom, point = locate()
        if usable and (not scroll_first or moves):
            return node, moves
        code = direction
        if node and not usable:
            code = 4 if node.rect[1] < top else 5
        ui.commands.run('xdotool', 'mousemove', *point, 'click', code)
        time.sleep(.22)
        new_node, _, new_top, _, _ = locate()
        moves.append({'wheel': code, 'before': node.rect[1]-top if node else None,
                      'after': new_node.rect[1]-new_top if new_node else None})
    raise AssertionError('Physical scrolling did not expose ' + name)


def exercise(scene, geom, report, stack):
    from visual_x11 import make_samples
    w, require = geom.w, geom.require
    children = w.Children(report)
    stack.callback(children.cleanup)
    commands = w.RecordedCommands(report)
    commands.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
    require('168x168 dots per inch' in commands.text('xdpyinfo'), 'Expected a real 168-DPI X server')
    left, top, bottom, y = SCENES[scene]
    cfg = w.PROFILE / 'openbox.xml'
    cfg.write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins>'
                   f'<left>{left}</left><right>19</right><top>{top}</top><bottom>{bottom}</bottom></margins>'
                   '<applications><application class="*"><position force="yes">'
                   f'<x>80</x><y>{y}</y><monitor>1</monitor></position></application></applications></openbox_config>')
    wm = children.start(['openbox', '--sm-disable', '--config-file', cfg])
    deadline = time.monotonic()+5
    while 'window id #' not in commands.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
        require(wm.poll() is None and time.monotonic() < deadline, 'Private window manager did not start')
        time.sleep(.05)
    host = w.Host(children, 'present', 1)
    stack.callback(host.close)
    ui = geom.ReleasedUI(children, report)
    stack.callback(ui.accessibility.close)
    ui.launch(host)
    before = ui.capture('natural-empty')
    initial = host.observe('empty')['snapshot']
    require(initial['revision'] == 0 and initial['items'] == [] and ui.rows() == [], 'Not an empty Portal')
    area = work_area(scene)
    require(before['workarea'] == area and before['frameExtents'] == [0, 0, 0, 0],
            'Wrong native work area or manual Portal is not frameless')
    gap = area[1]+area[3]-before['frame'][1]-before['frame'][3]
    require(gap > 300 if scene == 'roomy' else 0 <= gap < 90, 'WM did not supply the requested natural placement')
    sample = make_samples(w.PROFILE / 'samples')['image']
    png = Path(sample['path'])
    shutil.copyfile(png, w.OUTPUT / png.name)
    report['drag'] = ui.drop(png)  # Real independent QDrag, verifies CopyAction, row and source focus after growth.
    after = ui.capture('first-png')
    view = host.observe('first-png')
    retained = view['snapshot']
    require(retained['scope'] == initial['scope'] and retained['revision'] == 1 and len(retained['items']) == 1,
            'First admission was not exactly one service mutation')
    row, = retained['items']
    blob = {'sha256':sample['sha256'], 'byteLength':png.stat().st_size}
    require(row['kind'] == 'image' and row['mediaType'] == 'image/png' and row['name'] == png.name and row['blob'] == blob
            and view['originals'] == [{'itemId':row['id'], **blob}], 'Service original differs from the submitted PNG')
    storage = w.business_storage()
    require(storage, 'Missing durable service index')
    viewport_bound = area[3] - sum(after['frameExtents'][2:])
    if scene == 'roomy':
        require(after['qtLogicalClient'][:2] == before['qtLogicalClient'][:2]
                and after['client'][3] > before['client'][3], 'Roomy natural growth unnecessarily moved the window')
    elif scene == 'edge':
        require(after['client'][3] > before['client'][3] and after['frame'][1] < before['frame'][1],
                'Edge growth did not move the frameless client upwards')
    else:
        require(0 <= viewport_bound-after['client'][3] <= 4, 'Content did not use the bounded viewport')
        if scene == 'short':
            require(viewport_bound < 216 * geom.SCALE, 'The former fixed minimum height was not exercised')
    # Only after the drop and focus check do we activate controls in this window.
    for checked in (True, False):
        pin = ui.wait('visible footer pin', lambda: control(ui.nodes(), geom.PIN, toggle=True))
        require(geom.inside(pin.rect, after['client']) and geom.inside(pin.rect, area), 'Footer pin is clipped')
        ui.click_node(pin)
        ui.wait('footer accepted real input', lambda: (n := control(ui.nodes(), geom.PIN, toggle=True))
                and bool(n.states & geom._CHECKED) == checked)
    for label in ('拖动时自动弹出传送门', '打开独立待办窗口'):
        require(geom.inside(ui.find(label, action=True).rect, ui.geometry()['client']), 'Clipped footer: ' + label)
    children.terminate(ui.drag_source, 'source-finished')
    ui.drag_source = None
    limited = scene in ('limited', 'short')
    motion = []
    for current, following in ((geom.MORE, geom.LESS), (geom.LESS, geom.MORE)):
        button, steps = body_control(ui, current, 5, toggle=True, scroll_first=limited and current == geom.MORE)
        motion += steps
        ui.click_node(button)
        ui.wait('factory changed after physical click', lambda: (n := control(ui.nodes(), following, toggle=True))
                and bool(n.states & geom._CHECKED) == (following == geom.LESS))
        ui.settle()
        ui.capture('factory-expanded' if following == geom.LESS else 'factory-collapsed')
    if limited:
        require(any(s['before'] != s['after'] for s in motion), 'No measured factory movement after scrolling')
    menu_button, back = body_control(ui, '内容操作 ' + png.name, 4)
    ui.click_node(menu_button)
    action = ui.wait('real row menu', lambda: ui.menu_item('复制名称'))
    menu = ui.capture('row-menu')
    # menu_item returns raw Qt logical coordinates; click in native pixels.
    box = tuple(round(v*geom.SCALE) for v in action.rect)
    require(geom.inside(box, area) and geom.inside(box, menu['client']), 'Follow-up menu action is clipped')
    ui.click_node(replace(action, rect=box))
    ui.wait('copy-name result on private clipboard', lambda: ui.clipboard()['text'] == png.name)
    final = host.observe('after-controls')
    require(final['snapshot'] == retained and w.business_storage() == storage and w.digest(png.read_bytes()) == blob['sha256'],
            'UI navigation or copy changed staging or the original')
    report.update(workarea=area, initialBottomGap=gap, viewportBound=viewport_bound, sample=blob, itemId=row['id'],
                  revisions=[initial['revision'],retained['revision'],final['snapshot']['revision']],
                  buttonScroll=motion, returnScroll=back, copiedName=png.name, footerToggles=2)
    w.save(w.OUTPUT / 'verified-storage.json', storage)
    ui.close_qt()
    host.close()


def worker(scene):
    sys.path.insert(0, str(HERE.parent / 'portal_single_writer'))
    import released_geometry as geom
    w, require = geom.w, geom.require
    require(all(os.readlink('/proc/self/ns/'+k) != os.environ['W3_OUTER_'+k.upper()] for k in ('user','net','mnt','pid'))
            and {n for _,n in socket.if_nameindex()} == {'lo'}, 'Private namespaces and loopback are required')
    require(os.environ['HOME'] == os.environ['M9_TEST_HOME'] == '/mnt/profile/home'
            and os.environ['DSH_HOME'] == '/mnt/profile/dsh', 'Wrong private profile')
    display, = re.fullmatch(r':(\d+)', os.environ['DISPLAY']).groups()
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path('/tmp/.X'+display+'-lock').read_text().strip()
    os.environ['AT_SPI_BUS_ADDRESS'] = os.environ['DBUS_SESSION_BUS_ADDRESS']
    for key in ('HOME','DSH_HOME','DSH_AGENTS_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_CACHE_HOME','XDG_RUNTIME_DIR'):
        Path(os.environ[key]).mkdir(mode=0o700, parents=True, exist_ok=True)
    (w.PROFILE/'host').mkdir(mode=0o700)
    (w.OUTPUT/'snapshots').mkdir(mode=0o700)
    report = dict(scene=scene, status='failed', children=[], captures=[])
    try:
        with ExitStack() as stack:
            exercise(scene, geom, report, stack)
        require(not any(c.get('forcedKill') for c in report['children']), 'Forced child cleanup')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = str(error) if isinstance(error, AssertionError) else type(error).__name__
        raise
    finally:
        w.save(w.OUTPUT/'result.json', report)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--inside' and sys.argv[2] in SCENES:
        return worker(sys.argv[2])
    from visual_x11 import private_environment
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('app','source','probe','runtime','artifacts'):
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--scene', choices=SCENES)
    args = parser.parse_args()
    os.umask(0o077)
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).resolve(strict=True)
    out = args.artifacts.resolve()
    if not home.is_relative_to(lane/'profile') or not out.is_relative_to(lane/'evidence') or out.exists():
        parser.error('Use a fresh lane evidence path and a lane-local test home')
    out.mkdir(parents=True, mode=0o700)
    env = private_environment(Path('/mnt'), Path('/mnt/profile/home'), 168)
    env.update(DSH_AGENTS_HOME='/mnt/profile/agents', XDG_RUNTIME_DIR='/mnt/profile/run', TMPDIR='/mnt/tmp',
               W3_APP='/mnt/bin/desktop', W3_CLIPBOARD='/mnt/bin/source', W7_SCREEN_PROBE='/mnt/bin/probe',
               GXDE_DSH_NODE='/mnt/runtime/node_modules/node/bin/node', GXDE_DSH_CLI='/mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js')
    env.update({'W3_OUTER_'+k.upper():os.readlink('/proc/self/ns/'+k) for k in ('user','net','mnt','pid')})
    cmd = ['bwrap','--die-with-parent','--new-session','--unshare-all','--unshare-user','--clearenv','--cap-drop','ALL',
           '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
           '--ro-bind','/etc','/etc','--proc','/proc','--dev','/dev','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt',
           '--dir','/mnt/profile','--perms','0700','--dir','/mnt/profile/run','--dir','/mnt/tmp','--dir','/mnt/bin','--chdir','/mnt/profile',
           '--ro-bind',HERE.parents[2],'/mnt/source','--ro-bind',args.runtime.resolve(strict=True),'/mnt/runtime']
    for file, target in ((args.app,env['W3_APP']), (args.source,env['W3_CLIPBOARD']), (args.probe,env['W7_SCREEN_PROBE'])):
        cmd += ['--ro-bind',file.resolve(strict=True),target]
    for key, value in env.items():
        cmd += ['--setenv',key,value]
    exits = {}
    for scene in ([args.scene] if args.scene else SCENES):
        dest = out/scene
        dest.mkdir(mode=0o700)
        argv = cmd + ['--bind',dest,'/mnt/evidence','--','xvfb-run','-a','-s','-screen 0 2560x1600x24 -dpi 168 -nolisten tcp -noreset',
                      'dbus-run-session','--','timeout','--kill-after=5s','100s','/usr/bin/python3','-B',
                      '/mnt/source/gxde-aios-desktop/tests/p1_portal/'+Path(__file__).name,'--inside',scene]
        with (dest/'stdout.log').open('xb') as stdout, (dest/'stderr.log').open('xb') as stderr:
            exits[scene] = sp.run(argv, stdout=stdout, stderr=stderr).returncode
        (dest/'run.exit').write_text(str(exits[scene])+'\n')
        print(f'{scene}: {exits[scene]} ({dest})', flush=True)
    (out/'exits.json').write_text(json.dumps(exits)+'\n')
    return next((code for code in exits.values() if code), 0)


if __name__ == '__main__':
    sys.exit(main())
