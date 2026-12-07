#!/usr/bin/env python3
"""Inside W7's fresh sandbox: factory_clip_scene.py light|dark short|normal.

Requires the W3 private profile/namespace environment, W3_APP, W3_CLIPBOARD,
GXDE_DSH_NODE/CLI, authenticated 2560x1600 Xvfb at 168 DPI and private DBus.
Starts Openbox, one real Host and one --portal; no screen probe is needed.
Writes /mnt/evidence/report.json and raw native-client initial/scrolled PNGs.
Exit 0: capture/input/storage contract met (not a paint verdict); 1: failed
stage recorded. The caller compares PNG paint, not accessibility geometry.
"""
import argparse
from contextlib import ExitStack
from dataclasses import replace
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sys
import time
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'portal_single_writer'))
import released_geometry as geom
from first_png_geometry_x11 import SCENES, control, work_area
from visual_x11 import make_samples, node_record
from PIL import ImageGrab, ImageStat

w, require = geom.w, geom.require
ACTIONS = {'copy': '复制原件', 'copy_name': '复制名称', 'copy_path': '复制文件路径',
           'open': '用默认应用打开', 'save_as': '图片另存为'}
AUTO = '拖动时自动弹出传送门'
PASTE = '粘贴原始图片、文件或文本'
SAVED = '已保存到暂存区'


def saved_notice(nodes):
    return next((n for n in nodes if (n.text or n.name).startswith(SAVED)), None)


class SceneUI(geom.ReleasedUI):
    def __init__(self, children, report):
        # Reuse physical input and native geometry, but neither legacy seeding
        # nor ReleasedUI's geometry-probe-only constructor/capture.
        args = SimpleNamespace(app=Path(os.environ['W3_APP']),
                               source=Path(os.environ['W3_CLIPBOARD']), artifacts=w.OUTPUT)
        w.Portal.__init__(self, args, w.PROFILE)
        self.children, self.report = children, report
        self.commands, self.shot, self.launches = w.RecordedCommands(report), 0, 0
        self.home = Path(os.environ['M9_TEST_HOME'])
        for key in ('HOME', 'USERPROFILE', 'DSH_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'QT_SCALE_FACTOR',
                    'QT_FONT_DPI', 'QT_SCALE_FACTOR_ROUNDING_POLICY'):
            self.env[key] = os.environ[key]
        for executable in (self.app, self.source):
            with executable.open('rb') as stream:
                require(stream.read(4) == b'\x7fELF', 'Real compiled Qt executables are required')
        report['executables'] = [w.file_record(p, p.parent) for p in (self.app, self.source)]

    def capture(self, phase, *, notice_required=False):
        self.commands.run('xdotool', 'mousemove', 5, 5)
        time.sleep(.10)  # Let the pointer leave; never suppress or repaint a tooltip.
        raw_nodes = [replace(n, rect=tuple(round(v * geom.SCALE) for v in n.rect))
                     for n in self.accessibility.nodes(self.main.pid)]
        nodes, geometry = [n for n in raw_nodes if n.visible], self.geometry()
        logical = self.logical_client()
        client = geometry['client']
        ratios = [client[i] / logical[i] for i in (2, 3)]
        self.report['devicePixelRatio'] = round(sum(ratios) / 2, 2)
        rects = {}
        for name in (*ACTIONS.values(), geom.PIN, AUTO, '添加文本', geom.MORE, geom.LESS):
            node = control(nodes, name, toggle=name in (geom.PIN, AUTO, geom.MORE, geom.LESS))
            if node:
                rects[name] = list(node.rect)
        notice = saved_notice(nodes)
        if notice:
            rects['notice'] = rects[notice.text or notice.name] = list(notice.rect)
        for alias, name in ACTIONS.items():
            if name in rects:
                rects[alias] = rects[name]
        if AUTO in rects:
            rects['footer'] = rects[AUTO]
        path = w.OUTPUT / (phase + '.png')
        x, y, width, height = client
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
            captured_at = time.monotonic_ns()
            require(geom.inside(client, (0, 0, *screen.size)), 'Client extends beyond private screen')
            with screen.crop((x, y, x + width, y + height)) as image:
                image.save(path)
                rgb = ImageStat.Stat(image).mean[:3]
        notice_after = saved_notice(self.nodes()) if notice_required else None
        state = dict(image=path.name, pngSha256=w.file_record(path, w.OUTPUT)['sha256'],
                     client=list(client), rects=rects, notice=notice.text or notice.name if notice else '',
                     qtLogicalClient=list(logical), nativePerLogicalPixel=ratios,
                     dprMeasurement='Native X client / real Qt AT-SPI logical frame; no screen probe',
                     workarea=geometry['workarea'], frameExtents=geometry['frameExtents'],
                     averageLuma=sum(a * b for a, b in zip(rgb, (.2126, .7152, .0722))),
                     controls=[node_record(n) for n in raw_nodes],
                     foundTargets=[name for name in (*ACTIONS.values(), geom.PIN, AUTO) if name in rects],
                     missingTargets=[name for name in (*ACTIONS.values(), geom.PIN, AUTO) if name not in rects],
                     focused=[node_record(n) for n in nodes if n.states & geom.FOCUSED],
                     capturedAtNs=captured_at,
                     noticeAfterGrab=node_record(notice_after) if notice_after else None)
        self.report['states'][phase] = state
        w.save(w.OUTPUT / 'report.json', self.report)
        require(all(abs(a - b * geom.SCALE) <= 2 for a, b in zip(client, logical)),
                'Native client and real Qt accessible frame disagree at 1.75x')
        if notice_required:
            require(notice is not None and notice_after is not None
                    and (notice.text or notice.name, notice.rect)
                    == (notice_after.text or notice_after.name, notice_after.rect),
                    'Saved notice expired or moved across pixel capture: ' + phase)
            require(all(name in rects for name in (*ACTIONS.values(), geom.PIN, AUTO)),
                    'Missing real factory/footer control in ' + phase)
        return state

    def exposed(self, nodes, name, client=None):
        node = control(nodes, name)
        header = control(nodes, '添加文本')
        bottom = saved_notice(nodes) or control(nodes, geom.PIN, toggle=True)
        client = client or self.geometry()['client']
        return node and geom.inside(node.rect, client) and header.rect[1] + header.rect[3] <= node.rect[1] \
            and node.rect[1] + node.rect[3] <= bottom.rect[1]

    def scroll_factory(self):
        moves = []
        for _ in range(4):
            nodes, client = self.nodes(), self.geometry()['client']
            if all(self.exposed(nodes, name, client) for name in ACTIONS.values()):
                return moves
            header = control(nodes, '添加文本')
            footer = control(nodes, geom.PIN, toggle=True)
            x, _, width, _ = client
            point = (x + width // 16, (header.rect[1] + header.rect[3] + footer.rect[1]) // 2)
            before = {name: list(control(nodes, name).rect) for name in ACTIONS.values()}
            self.commands.run('xdotool', 'mousemove', *point, 'click', '--repeat', 3, '--delay', 30, 5)
            time.sleep(.12)
            moved = self.nodes()
            after = {name: list(control(moved, name).rect) for name in ACTIONS.values()}
            moves.append(dict(point=list(point), wheel=5, count=3, before=before, after=after))
        raise AssertionError('Physical outer-page wheel did not expose all factory actions')


def exercise(theme, size, report, stack):
    children = w.Children(report)
    stack.callback(children.cleanup)
    commands = w.RecordedCommands(report)
    commands.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
    require('168x168 dots per inch' in commands.text('xdpyinfo'), 'Expected 168-DPI Xvfb')
    require(commands.text('xdotool', 'getdisplaygeometry') == '2560 1600', 'Expected 2560x1600 Xvfb')
    scene = 'limited' if size == 'short' else 'roomy'
    left, top, bottom, y = SCENES[scene]
    cfg = w.PROFILE / 'openbox.xml'
    cfg.write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins>'
                   f'<left>{left}</left><right>19</right><top>{top}</top><bottom>{bottom}</bottom></margins>'
                   '<applications><application class="*"><position force="yes">'
                   f'<x>80</x><y>{y}</y><monitor>1</monitor></position></application></applications></openbox_config>')
    wm = children.start(['openbox', '--sm-disable', '--config-file', cfg])
    deadline = time.monotonic() + 5
    while 'window id #' not in commands.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
        require(wm.poll() is None and time.monotonic() < deadline, 'Private Openbox did not start')
        time.sleep(.05)
    preference = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
    preference.parent.mkdir(parents=True, exist_ok=True)
    preference.write_text('[ChatAppearance]\nscheme=' + theme + '\nuseBackdrop=false\nreduceMotion=true\n')
    report['stage'] = 'launch'
    host = w.Host(children, 'present', 1)
    stack.callback(host.close)
    ui = SceneUI(children, report)
    stack.callback(ui.accessibility.close)
    ui.launch(host)
    before = host.observe('empty')['snapshot']
    require(before['revision'] == 0 and before['items'] == [] and ui.rows() == [], 'Expected empty private staging')
    require(ui.geometry()['workarea'] == work_area(scene), 'Wrong measured native work area')
    report['workarea'] = work_area(scene)
    sample = make_samples(w.PROFILE / 'samples')['image']
    png = Path(sample['path'])
    shutil.copyfile(png, w.OUTPUT / png.name)
    original = w.file_record(png, w.PROFILE)
    report['sample'] = original
    report['stage'] = 'admission'
    owner = children.start([ui.source, '--offer-file', png], env=ui.env, protocol=True)
    require(geom.line(owner.stdout.fileno(), 5) == 'ready', 'Owned Qt clipboard offer did not become ready')
    paste = control(ui.nodes(), PASTE)
    require(paste and geom.inside(paste.rect, ui.geometry()['client']), 'Paste control is not a real visible hit target')
    ui.click_node(paste)
    ui.wait('first saved PNG notice', lambda: saved_notice(ui.nodes()))
    if size == 'short':
        # fitManualContent may still be pending when the service first acknowledges the PNG.
        # Observe the same bounded viewport as the first-PNG witness; never position the window.
        area = report['workarea']
        def bounded():
            client = ui.geometry()['client']
            return geom.inside(client, area) and 0 <= area[3] - client[3] <= 4
        ui.wait('first PNG has its bounded native viewport', bounded)
    ui.settle()
    report['stage'] = 'initial'
    initial = ui.capture('initial', notice_required=True)
    require(initial['averageLuma'] > 128 if theme == 'light' else initial['averageLuma'] < 128,
            'Raw client pixels do not show the requested theme')
    report['stage'] = 'scrolled'
    report['scroll'] = ui.scroll_factory()
    scrolled = ui.capture('scrolled', notice_required=True)
    require(scrolled['notice'] == initial['notice'], 'Saved notice changed between paint captures')
    require(scrolled['client'] == initial['client'] and all(scrolled['rects'][name] == initial['rects'][name]
            for name in ('notice', 'footer', geom.PIN)), 'Notice/footer moved between paint captures')
    if size == 'short':
        require(any(m['before'] != m['after'] for m in report['scroll']), 'Short scene lacks real factory scrolling')
    view = host.observe('first-png')
    retained = view['snapshot']
    require(retained['scope'] == before['scope'] and retained['revision'] == 1 and len(retained['items']) == 1,
            'PNG admission was not exactly one service mutation')
    row, = retained['items']
    blob = {'sha256': sample['sha256'], 'byteLength': png.stat().st_size}
    require(row['kind'] == 'image' and row['mediaType'] == 'image/png' and row['name'] == png.name
            and row['blob'] == blob and view['originals'] == [{'itemId': row['id'], **blob}],
            'Service original differs from submitted PNG')
    storage = w.business_storage()
    require(storage, 'Missing durable service index')
    report['stage'] = 'keyboard-copy-name'
    ui.tab_to(ACTIONS['copy_name'])
    focused = ui.focus(ACTIONS['copy_name'])
    require(focused and ui.exposed(ui.nodes(), focused.name), 'Keyboard copy target is not visibly focused')
    focus_xid = commands.text('xdotool', 'getwindowfocus')
    require(focus_xid == ui.xid, 'Keyboard input is not routed to the owned Portal')
    ui.key('space')
    copied = ui.wait('exact name on private clipboard', lambda: (v := ui.clipboard()) and v['text'] == png.name and v)
    report['copyName'] = dict(method='Tab then Space', focus=node_record(focused), focusXid=focus_xid,
                              clipboard=copied, expected=png.name)
    report['stage'] = 'pointer-pin'
    pin = control(ui.nodes(), geom.PIN, toggle=True)
    checked = bool(pin.states & geom._CHECKED)
    report['pinToggles'] = []
    for expected in (not checked, checked):
        pin = control(ui.nodes(), geom.PIN, toggle=True)
        require(geom.inside(pin.rect, ui.geometry()['client']), 'Pin is not a real visible hit target')
        ui.click_node(pin)
        current = ui.wait('pin accepts pointer toggle', lambda: (n := control(ui.nodes(), geom.PIN, toggle=True))
                          and bool(n.states & geom._CHECKED) == expected and n)
        report['pinToggles'].append(dict(method='pointer', checked=expected, control=node_record(current)))
    children.terminate(owner, 'clipboard-offer-finished')
    final = host.observe('after-controls')
    # The real carrier also POSTs op=bytes for the PNG preview; HTTP verbs do
    # not count mutations. The authoritative revision above proves one commit.
    posts = [r for r in final['requests'] if r['path'].startswith(w.ROUTE) and r['method'] != 'GET']
    admitted_posts = [r for r in view['requests'] if r['path'].startswith(w.ROUTE) and r['method'] != 'GET']
    require(posts == admitted_posts and posts and all(r['source'] == 'qt' and r.get('status') == 200 for r in posts),
            'Controls submitted extra staging requests or admission was not acknowledged')
    require(final['snapshot'] == retained and final['originals'] == view['originals']
            and w.business_storage() == storage and w.file_record(png, w.PROFILE) == original,
            'Copy or footer toggle changed staging/storage/original')
    report.update(revisions=[before['revision'], retained['revision'], final['snapshot']['revision']],
                  itemId=row['id'], stagingPosts=posts, committedMutations=retained['revision'] - before['revision'],
                  originalUnchanged=True, stagingUnchanged=True)
    w.save(w.OUTPUT / 'verified-storage.json', storage)
    report['stage'] = 'cleanup'
    ui.close_qt()
    host.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('theme', choices=('light', 'dark'))
    parser.add_argument('size', choices=('short', 'normal'))
    args = parser.parse_args()
    report = dict(theme=args.theme, size=args.size, status='failed', stage='isolation',
                  states={}, children=[], captures=[], paintVerdict='Not asserted; compare raw client PNGs')
    os.umask(0o077)
    def interrupted(number, _frame):
        raise InterruptedError('Private worker interrupted by signal ' + str(number))
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, interrupted)
    try:
        require(all(os.readlink('/proc/self/ns/' + k) != os.environ['W3_OUTER_' + k.upper()]
                    for k in ('user', 'net', 'mnt', 'pid')) and {n for _, n in socket.if_nameindex()} == {'lo'},
                'Private namespaces and loopback are required')
        require(os.environ['HOME'] == os.environ['M9_TEST_HOME'] == '/mnt/profile/home'
                and os.environ['DSH_HOME'] == '/mnt/profile/dsh', 'Wrong private profile')
        for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                    'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
            path = Path(os.environ[key])
            require(path.is_relative_to(w.PROFILE), 'Profile path escaped private tmpfs: ' + key)
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        display, = re.fullmatch(r':(\d+)', os.environ['DISPLAY']).groups()
        if 'GXDE_ATTACHMENT_XVFB_PID' not in os.environ:
            os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path('/tmp/.X' + display + '-lock').read_text().strip()
        os.environ['AT_SPI_BUS_ADDRESS'] = os.environ['DBUS_SESSION_BUS_ADDRESS']
        os.environ.update(USERPROFILE=os.environ['HOME'], QT_SCALE_FACTOR='1.75', QT_FONT_DPI='96',
                          QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough', QT_QUICK_BACKEND='software',
                          QSG_RHI_BACKEND='software', QT_QPA_PLATFORM='xcb')
        (w.PROFILE / 'host').mkdir(mode=0o700)
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        w.save(w.OUTPUT / 'report.json', report)
        with ExitStack() as stack:
            exercise(args.theme, args.size, report, stack)
        require(not any(c.get('forcedKill') for c in report['children']), 'Forced child cleanup')
        report.update(status='passed', stage='complete', exitCode=0)
    except Exception as error:
        message = str(error)
        for secret in w.SECRETS:
            message = message.replace(secret, '[redacted]')
        report.update(error={'type': type(error).__name__, 'message': message}, exitCode=1)
    finally:
        w.save(w.OUTPUT / 'report.json', report)
    return report['exitCode']


if __name__ == '__main__':
    sys.exit(main())
