"""Release Portal P1: same ELF, two fresh local service profiles, actual X11 pixels and keyboard."""
import argparse
from contextlib import ExitStack
import ctypes as C
import json
import os
from pathlib import Path
import re
import socket
import subprocess as sp
import sys
import time

from PIL import Image, ImageStat

HERE = Path(__file__).resolve().parent
THEMES = ('light', 'dark')
NOTE = 'Portal P1 keyboard note'


def press_shift_f10():
    # xdotool may resolve F10 through an Alt-modified XKB level. Send the two physical keys.
    x11, xtst = C.CDLL('libX11.so.6'), C.CDLL('libXtst.so.6')
    x11.XOpenDisplay.argtypes = [C.c_char_p]
    x11.XOpenDisplay.restype = C.c_void_p
    x11.XKeysymToKeycode.argtypes = [C.c_void_p, C.c_ulong]
    x11.XKeysymToKeycode.restype = C.c_ubyte
    x11.XCloseDisplay.argtypes = [C.c_void_p]
    x11.XSync.argtypes = [C.c_void_p, C.c_int]
    xtst.XTestFakeKeyEvent.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
    display = x11.XOpenDisplay(None)
    if not display:
        raise RuntimeError('Private display unavailable')
    try:
        shift, f10 = (x11.XKeysymToKeycode(display, sym) for sym in (0xffe1, 0xffc7))
        if not shift or not f10:
            raise RuntimeError('Private XKB layout lacks Shift or F10')
        for code, down in ((shift, 1), (f10, 1), (f10, 0), (shift, 0)):
            xtst.XTestFakeKeyEvent(display, code, down, 0)
        x11.XSync(display, 0)
    finally:
        x11.XCloseDisplay(display)


def observe(theme):
    sys.path.insert(0, str(HERE.parent / 'portal_single_writer'))
    import released_geometry as geom
    w, require = geom.w, geom.require
    os.umask(0o077)
    p = Path('/mnt/profile')
    require(os.environ['HOME'] == os.environ['M9_TEST_HOME'] == str(p / 'home')
            and os.environ['DSH_HOME'] == str(p / 'dsh') and {s for _, s in socket.if_nameindex()} == {'lo'},
            'Only the isolated loopback profile is allowed')
    for key in ('pid', 'net', 'mnt', 'user'):
        require(os.readlink('/proc/self/ns/' + key) != os.environ['W3_OUTER_' + key.upper()], 'Inherited namespace')
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME',
                'XDG_RUNTIME_DIR', 'XDG_CACHE_HOME'):
        Path(os.environ[key]).mkdir(mode=0o700, parents=True, exist_ok=True)
    (p / 'host').mkdir(mode=0o700)
    (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
    cfg = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
    cfg.parent.mkdir(mode=0o700)
    cfg.write_text(f'[ChatAppearance]\nscheme={theme}\nuseBackdrop=false\nreduceMotion=true\n')
    display, = re.fullmatch(r':(\d+)', os.environ['DISPLAY']).groups()
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path(f'/tmp/.X{display}-lock').read_text().strip()
    os.environ['AT_SPI_BUS_ADDRESS'] = os.environ['DBUS_SESSION_BUS_ADDRESS']
    report = {'status': 'failed', 'theme': theme, 'children': [], 'captures': []}
    try:
        with ExitStack() as stack:
            children = w.Children(report)
            stack.callback(children.cleanup)
            cmds = w.RecordedCommands(report)
            cmds.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
            require('168x168 dots per inch' in cmds.text('xdpyinfo'), 'Unexpected physical DPI')
            wm_cfg = p / 'openbox.xml'
            wm_cfg.write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><margins><left>37</left>'
                              '<right>19</right><top>24</top><bottom>50</bottom></margins><applications>'
                              '<application class="*"><position force="yes"><x>80</x><y>-0</y><monitor>1</monitor>'
                              '</position></application></applications></openbox_config>')
            wm = children.start(['openbox', '--sm-disable', '--config-file', wm_cfg])
            limit = time.monotonic() + 5
            while 'window id #' not in cmds.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
                require(wm.poll() is None and time.monotonic() < limit, 'Private Openbox not ready')
                time.sleep(.05)
            host = w.Host(children, 'present', 1)
            stack.callback(host.close)
            ui = geom.ReleasedUI(children, report)
            stack.callback(ui.accessibility.close)
            ui.launch(host)
            require(host.initial['snapshot']['items'] == [], 'Expected an empty service bucket')
            empty = ui.capture('natural-empty')
            for label in ('暂存区批量操作', '添加文本', '隐藏传送门', '粘贴原始图片、文件或文本'):
                require(geom.inside(ui.find(label, action=True).rect, empty['client']), 'Clipped toolbar control: ' + label)
            x, y, width, height = empty['client']
            with Image.open(w.OUTPUT / empty['screenshots'][0]['path']) as screen:
                luma = ImageStat.Stat(screen.crop((x, y, x+width, y+height)).convert('L')).mean[0]
            require(luma > 128 if theme == 'light' else luma < 128, 'Rendered client did not use requested palette')
            report['emptyClientLuma'] = luma
            png = ui.work / 'p1-original.png'
            Image.new('RGB', (24, 18), (33, 125, 183)).save(png)
            report['drop'] = ui.drop(png)
            first = ui.capture('first-png')
            require(first['client'][3] > height and first['frame'][1] < empty['frame'][1], 'First image did not grow upwards at the work-area edge')
            image_row, = host.observe('first-png')['snapshot']['items']
            require(image_row['kind'] == 'image' and image_row['blob']['sha256'] == w.digest(png.read_bytes()), 'Wrong staged original')
            children.terminate(ui.drag_source, 'finished-native-drop')
            ui.drag_source = None
            cmds.run('xdotool', 'windowactivate', '--sync', ui.xid)
            ui.tab_to('添加文本')
            ui.key('space')
            ui.wait('add icon opened the focused editor', lambda: ui.focus('待暂存文本'))
            ui.key('Escape')
            ui.absent('待暂存文本')
            ui.key('ctrl+n')
            ui.wait('New shortcut opened the focused editor', lambda: ui.focus('待暂存文本'))
            cmds.run('xdotool', 'type', '--clearmodifiers', NOTE)
            ui.wait('complete text draft', lambda: ui.find('待暂存文本').text == NOTE)
            ui.click('保存')
            ui.expect_rows([NOTE, png.name])
            ui.settle()
            snapshot = host.observe('two-cards')['snapshot']
            require([r['name'] for r in snapshot['items']] == [NOTE, png.name] and snapshot['items'][0]['text'] == NOTE
                    and snapshot['items'][1] == image_row, 'Cards do not correspond to the service snapshot')
            ui.tab_to('选择 ' + png.name)
            ui.capture('two-cards-keyboard')
            ui.key('Up')
            ui.wait('focus on distinct text card', lambda: ui.focus('选择 ' + NOTE))
            ui.key('Down')
            ui.wait('focus back on original image', lambda: ui.focus('选择 ' + png.name))
            cmds.run('xdotool', 'mousemove', 2480, 40)  # Keyboard menus must follow the card, not the pointer.
            anchor = ui.find('内容操作 ' + png.name, action=True).rect
            for key in ('shift+F10', 'Menu'):
                if key == 'shift+F10':
                    press_shift_f10()
                else:
                    ui.key(key)
                try:
                    ui.wait('image card menu after ' + key, lambda: ui.menu_item('复制原件'))
                except AssertionError:
                    ui.capture('missing-card-menu')
                    raise
                require(ui.checked() == {png.name}, 'Menu followed old selection instead of the focused card')
                capture = ui.capture('card-menu-' + ('shift-f10' if key == 'shift+F10' else 'menu-key'))
                visible = [tuple(round(v * geom.SCALE) for v in n.rect) for n in ui.accessibility.nodes(ui.main.pid, role='menu item') if n.visible]
                require(visible and all(geom.inside(box, capture['workarea']) for box in visible), 'Keyboard menu escaped the work area')
                require(min(box[0] for box in visible) <= anchor[0] + anchor[2] + 16
                        and max(box[0]+box[2] for box in visible) >= anchor[0] - 16, 'Menu is not aligned to the focused card')
                ui.key('Escape')
                ui.wait('card menu dismissed', lambda: not ui.menu_item('复制原件'))
                ui.tab_to('选择 ' + png.name)
            ui.tab_to('暂存区批量操作')
            ui.key('space')
            ui.wait('toolbar menu by keyboard', lambda: ui.menu_item('全选'))
            ui.key('Escape')
            ui.wait('toolbar menu dismissed', lambda: not ui.menu_item('全选'))
            require(host.observe('after-keyboard')['snapshot'] == snapshot, 'Navigation or menu cancellation mutated staging')
            report['stagedIds'] = [r['id'] for r in snapshot['items']]
            report['keyActions'] = ['Tab/Space add', 'Ctrl+N', 'Up/Down', 'Shift+F10', 'Menu', 'Escape', 'toolbar menu']
            children.terminate(ui.main, 'end-private-visual-smoke')
        require(not any(c.get('forcedKill') for c in report['children']), 'Forced child cleanup')
        report['status'] = 'passed'
    except Exception as error:
        report['failure'] = str(error) if isinstance(error, AssertionError) else type(error).__name__
        raise
    finally:
        w.save(w.OUTPUT / 'result.json', report)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--inside' and sys.argv[2] in THEMES:
        return observe(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'source', 'probe', 'runtime', 'artifacts'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    out = args.artifacts.resolve()
    if not out.is_relative_to(lane / 'evidence') or out.exists():
        parser.error('Use a new W7 lane evidence directory')
    out.mkdir(mode=0o700, parents=True)
    sources = HERE.parents[2]
    env = {'PATH':'/mnt/runtime/node_modules/node/bin:/usr/bin:/bin', 'M9_LANE':'/mnt', 'M9_TEST_HOME':'/mnt/profile/home',
           'HOME':'/mnt/profile/home', 'USERPROFILE':'/mnt/profile/home', 'DSH_HOME':'/mnt/profile/dsh',
           'DSH_AGENTS_HOME':'/mnt/profile/agents', 'TMPDIR':'/mnt/tmp', 'LANG':'C.UTF-8', 'LC_ALL':'C.UTF-8',
           'W3_APP':'/mnt/bin/desktop', 'W3_CLIPBOARD':'/mnt/bin/source', 'W7_SCREEN_PROBE':'/mnt/bin/probe',
           'GXDE_DSH_NODE':'/mnt/runtime/node_modules/node/bin/node', 'GXDE_DSH_CLI':'/mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js',
           'QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software','QT_QUICK_CONTROLS_STYLE':'Fusion','QT_SCALE_FACTOR':'1.75',
           'QT_FONT_DPI':'96','QT_SCALE_FACTOR_ROUNDING_POLICY':'PassThrough','QT_ACCESSIBILITY':'1','QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1',
           'GTK_USE_PORTAL':'0','DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus','DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true'}
    for key, directory in [('RUNTIME_DIR','run'),('CONFIG_HOME','config'),('DATA_HOME','data'),('STATE_HOME','state'),('CACHE_HOME','cache')]:
        env['XDG_' + key] = '/mnt/profile/' + directory
    env.update({'W3_OUTER_' + k.upper():os.readlink('/proc/self/ns/'+k) for k in ('net','user','pid','mnt')})
    common = ['bwrap','--die-with-parent','--new-session','--unshare-all','--unshare-user','--clearenv','--cap-drop','ALL',
              '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
              '--ro-bind','/etc','/etc','--proc','/proc','--dev','/dev','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt',
              '--dir','/mnt/profile','--perms','0700','--dir','/mnt/profile/run','--dir','/mnt/tmp','--dir','/mnt/bin','--chdir','/mnt/profile',
              '--ro-bind',sources,'/mnt/source','--ro-bind',args.runtime.resolve(strict=True),'/mnt/runtime']
    for key in ('app','source','probe'):
        common += ['--ro-bind',getattr(args,key).resolve(strict=True),env[{'app':'W3_APP','source':'W3_CLIPBOARD','probe':'W7_SCREEN_PROBE'}[key]]]
    for k,v in env.items():
        common += ['--setenv',k,v]
    exits = []
    for theme in THEMES:
        dest = out / theme
        dest.mkdir(mode=0o700)
        argv = common + ['--bind',dest,'/mnt/evidence','--','xvfb-run','-a','-s','-screen 0 2560x1600x24 -dpi 168 -nolisten tcp',
                         'dbus-run-session','--','timeout','--kill-after=5s','90s','/usr/bin/python3','-B',
                         '/mnt/source/gxde-aios-desktop/tests/p1_portal/' + Path(__file__).name,'--inside',theme]
        with (dest/'stdout.log').open('xb') as stdout, (dest/'stderr.log').open('xb') as stderr:
            exits.append(sp.run(argv,stdout=stdout,stderr=stderr).returncode)
        (dest/'run.exit').write_text(str(exits[-1])+'\n')
        print(f'{theme}: exit={exits[-1]} {dest}', flush=True)
    return next((c for c in exits if c), 0)


if __name__ == '__main__':
    sys.exit(main())
