#!/usr/bin/env python3
"""Observe the shipping --todo view at 168 DPI. No host, Qt introspection or store writes by the driver."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _require, _run
from attachments.verify import line, stop

TITLE, QUICK, SEARCH = '待办 · GXDE AIOS', '新的待办内容', '筛选待办文本'
FILTER, CLEAR, EMPTY, MISS, NO_STATE = '按完成状态筛选', '清除筛选', '没有待办', '本次搜索无结果', '没有符合条件的待办'
SHORT, LONG = 'Cedar meeting', 'Ledger-' + 'LongUnbrokenSegment' * 12 + '-NeedleTail'
W9_SHORT = 'W9 QA Todo A'
W9_LONG = 'W9 Long task: check wrapping and alignment at 175 percent DPI; no clipped labels or hidden action buttons.'
MANAGE, FOCUSED = '管理待办：', 1 << 12


def save(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(path)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def until(reason, check, timeout=8):
    ends = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        _require(time.monotonic() < ends, 'Timeout: ' + reason)
        time.sleep(.06)


def window(pid):
    p = sp.run(['xdotool', 'search', '--onlyvisible', '--pid', str(pid), '--name', '^' + re.escape(TITLE) + '$'],
               capture_output=True, text=True, timeout=3)
    ids = p.stdout.split()
    _require(p.returncode in (0, 1) and len(ids) <= 1, 'Ambiguous native Todo window')
    return ids[0] if ids else None


def native_rect(xid):
    raw = _run('xwininfo', '-id', xid)
    return tuple(int(re.search(r'^\s*' + label + r':\s*(-?\d+)', raw, re.M)[1])
                 for label in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))


class Todo:
    def __init__(self, process, access, directory, report):
        self.process, self.access, self.out, self.report = process, access, directory, report
        self.xid = until('native --todo window', lambda: window(process.pid))
        _require(int(_run('xdotool', 'getwindowpid', self.xid)) == process.pid, 'Wrong native window PID')
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        self.view = native_rect(self.xid)
        self.ui_window = until('accessible Todo window bounds', lambda: next((n.rect for n in self.nodes()
                                if n.name == TITLE and n.rect[2] >= 300 and n.rect[3] >= 280), None))
        # AT-SPI may use device-independent or native pixels; bind its measured window to the native XID.
        self.sx, self.sy = self.view[2] / self.ui_window[2], self.view[3] / self.ui_window[3]
        _require(abs(self.sx - self.sy) < .12 and .9 <= self.sx <= 1.85, 'Unmatched accessible/native geometry')
        self.report['nativeWindow'] = dict(pid=process.pid, xid=self.xid, native=self.view, accessible=self.ui_window)

    def nodes(self):
        _require(self.process.poll() is None, 'The Todo process exited during observation')
        return [n for n in self.access.nodes(self.process.pid) if n.visible]

    def find(self, name, *, focused=False):
        def match():
            matches = [n for n in self.nodes() if n.name == name and (not focused or n.states & FOCUSED)]
            _require(len(matches) <= 1, 'Ambiguous control: ' + name)
            return matches[0] if matches else None
        return until(('focused ' if focused else 'visible ') + name, match)

    def key(self, keys):
        _require(_run('xdotool', 'getactivewindow') == self.xid, 'Input would leave the owned Todo window')
        _run('xdotool', 'key', '--clearmodifiers', keys)

    def type(self, text):
        _require(_run('xdotool', 'getactivewindow') == self.xid, 'Text input would leave Todo')
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', text)

    def box(self, n):
        x, y, w, h = n.rect
        return (self.view[0] + round((x - self.ui_window[0]) * self.sx),
                self.view[1] + round((y - self.ui_window[1]) * self.sy), round(w*self.sx), round(h*self.sy))

    def click(self, name):
        n = self.find(name)
        _require(n.enabled, 'Disabled action: ' + name)
        x, y, w, h = self.box(n)
        vx, vy, vw, vh = self.view
        _require(w > 0 and h > 0 and vx <= x < x+w <= vx+vw+1 and vy <= y < y+h <= vy+vh+1,
                 'Action outside of the client: ' + name)
        _run('xdotool', 'mousemove', x+w//2, y+h//2, 'click', 1)
        return (x, y, w, h)

    def visible_rows(self):
        # The management button is a real action and carries the unelided title for each visible row.
        return [n.name[len(MANAGE):] for n in sorted(self.nodes(), key=lambda n: n.rect[1]) if n.name.startswith(MANAGE)]

    def rows(self, expected):
        until('visible rows ' + repr(expected), lambda: self.visible_rows() == expected)

    def disk(self):
        paths = list(Path(os.environ['XDG_DATA_HOME']).rglob('desk.json'))
        _require(len(paths) <= 1, 'Multiple native stores')
        return json.loads(paths[0].read_bytes()) if paths else {}

    def snap(self, name):
        from PIL import ImageGrab
        rect = native_rect(self.xid)
        _require(rect == self.view, 'Unexpected window move during the measurement')
        x, y, w, h = rect
        path = self.out / (name + '.png')
        screen = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).convert('RGB')
        client = screen.crop((x,y,x+w,y+h))
        client.save(path)
        nodes = self.nodes()
        self.report['stages'][name] = dict(screenshot=path.name, sha256=sha(path),
            visibleRows=self.visible_rows(), focus=[n.name for n in nodes if n.states & FOCUSED],
            messages=[n.name for n in nodes if n.name in (EMPTY, MISS, NO_STATE)],
            clearVisible=any(n.name == CLEAR for n in nodes), stored=self.disk().get('todos', []))
        stage = self.report['stages'][name]
        if self.report['scheme'] and name in ('01-empty', '02-populated', 'completed', 'more-menu', 'edit-dialog'):
            # Include the WM frame as well as the client. Its appearance is the private WM's, not a GXDE claim.
            edges = _run('xprop', '-id', self.xid, '_NET_FRAME_EXTENTS')
            parts = re.search(r'=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)$', edges)
            _require(parts, 'Missing actual WM frame extents')
            left, right, top, bottom = map(int, parts.groups())
            outer = (x-left, y-top, x+w+right, y+h+bottom)
            _require(0 <= outer[0] < outer[2] <= screen.width and 0 <= outer[1] < outer[3] <= screen.height,
                     'Decorated Todo window extends outside the private screen')
            frame = self.out / (name + '-window.png')
            screen.crop(outer).save(frame)
            stage.update(windowScreenshot=frame.name, windowSha256=sha(frame), outerRect=outer)
        if self.report['scheme'] and name == '01-empty':
            # A requested setting alone is not evidence that this independent window consumed it.
            gray = client.convert('L').getextrema()
            colors = client.getcolors(client.width * client.height)
            rgb = max(colors, key=lambda item: item[0])[1]
            stage.update(dominantRgb=rgb, grayscaleRange=gray)
            _require(max(rgb) < 110 if self.report['scheme'] == 'dark' else min(rgb) > 150,
                     'Rendered window does not match the requested application scheme: ' + str(rgb))
        save(self.out/'result.json', self.report)

    def clear_by_keyboard(self):
        self.find(CLEAR)
        for count in range(25):
            if any(n.name == CLEAR and n.states & FOCUSED for n in self.nodes()):
                break
            self.key('Tab')
        else:
            raise AssertionError('Tab could not reach the clear action')
        self.key('Return')
        self.find(SEARCH, focused=True)
        self.report.setdefault('clearTabCounts', []).append(count)

    def select_completed(self, capture=False):
        self.click(FILTER)
        if capture:
            self.find('已完成')
            self.snap('state-menu')
        _run('xdotool', 'key', '--clearmodifiers', 'End', 'Return')

    def run(self):
        visual = self.report['scheme'] is not None
        short, long_text = (W9_SHORT, W9_LONG) if visual else (SHORT, LONG)
        self.find(EMPTY)
        self.rows([])
        _require(not self.disk().get('todos') and not any(n.name in (MISS,NO_STATE,CLEAR) or '所有待办已完成' in n.name for n in self.nodes()),
                 'Fresh inventory was reported as filtered or completed')
        logical = until('recorded logical client geometry', lambda: self.disk().get('todoGeometry', {}).get('width'))
        ratio = self.view[2]/logical
        _require(abs(ratio-1.75) < .02, f'Qt client has physical/logical ratio {ratio}, not 1.75')
        self.report.update(logicalClientWidth=logical, deviceRatio=ratio)
        self.snap('01-empty')
        for title in (short,long_text):
            self.key('ctrl+n'); self.find(QUICK, focused=True); self.type(title); self.key('Return')
            until('native addition', lambda: any(i['text']==title for i in self.disk().get('todos', [])))
        order = [long_text,short]
        self.rows(order); self.snap('02-populated')
        prior = self.disk()['todos']
        self.select_completed(capture=visual); self.find(NO_STATE); self.rows([])
        self.snap('03-state-only-zero')
        self.clear_by_keyboard(); self.rows(order)
        _require(self.disk()['todos']==prior, 'State-only filtering changed data')
        checkbox = self.click('完成：' + long_text)
        until('only the correct long row changed', lambda: [(i['text'],i['done']) for i in self.disk()['todos']] == [(long_text, True),(short,False)])
        if visual:
            self.find('标为未完成：' + long_text)
            self.snap('completed')
        more = self.click(MANAGE + long_text)
        _require(checkbox[0]+checkbox[2] <= more[0], 'Row actions overlap')
        # Locate the actual menu item after the popup maps, not an assumed key index.
        if visual:
            self.find('编辑')
            self.snap('more-menu')
        self.click('编辑')
        _require(self.find('编辑待办内容').text == long_text, 'Long row action opened a different or truncated item')
        self.report['longRowActions'] = dict(checkbox=checkbox, more=more, editorText=long_text)
        if visual:
            self.snap('edit-dialog')
        _run('xdotool', 'key', '--clearmodifiers', 'Escape')
        until('editor dismissed', lambda: not any(n.name=='编辑待办内容' for n in self.nodes()))
        baseline = self.disk()['todos']
        self.key('ctrl+f'); self.find(SEARCH, focused=True); self.type('action buttons.' if visual else 'needletail')
        self.rows([long_text]); self.snap('04-tail-match')
        self.key('ctrl+a'); self.type('absent-token-xyz'); self.find(MISS); self.rows([])
        self.select_completed(); self.find(MISS); self.rows([])
        _require(not any(n.name == EMPTY for n in self.nodes()), 'Filtered list claimed there are no todos')
        self.snap('05-compound-zero')
        self.clear_by_keyboard(); self.rows(order)
        _require(self.find(SEARCH).text == '' and not any(n.name in (EMPTY,MISS,NO_STATE,CLEAR) for n in self.nodes()),
                 'Clear did not remove both filters and the no-match state')
        self.snap('06-restored')
        # No mouse, Tab or focus call between clearing and this input.
        self.type('QA TODO A' if visual else 'CEDAR'); self.rows([short]); self.find(SEARCH, focused=True)
        self.snap('07-keyboard-continues')
        _require(self.disk()['todos']==baseline, 'Search or clear rewrote an ID, text, order or completion state')
        self.report['unchangedRows'] = baseline
        if visual:
            self.clear_by_keyboard()
            self.find(SEARCH, focused=True)
            self.click('清理已完成'); self.rows([short])
            _require(self.disk()['todos'] == [r for r in baseline if not r['done']], 'Clear completed changed a pending row')
            self.snap('cleared-completed')


def worker(app, out, scheme):
    report = dict(passed=False, stages={}, appSha256=sha(app), scheme=scheme,
                  cleanupScope='after observations, not a last-window policy test')
    try:
        _require(all(os.readlink('/proc/self/ns/'+k) != os.environ['SEARCH_OUTER_'+k] for k in ('net','mnt','pid')),
                 'Missing private namespaces')
        _require({x['ifname'] for x in json.loads(_run('ip','-j','link','show'))}=={'lo'}, 'Network is not loopback-only')
        _require(Path(os.environ['HOME'])==Path('/mnt/profile/home') and os.environ['HOME']==os.environ['M9_TEST_HOME']
                 and os.environ['DSH_HOME']=='/mnt/profile/dsh', 'Unexpected private profile')
        os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path('/tmp/.X'+os.environ['DISPLAY'].split(':')[1]+'-lock').read_text().strip()
        with ExitStack() as stack:
            wm = sp.Popen(['openbox','--sm-disable'],stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            stack.callback(stop, wm)
            until('private WM',lambda: 'window id #' in _run('xprop','-root','_NET_SUPPORTING_WM_CHECK'))
            _run('xprop','-root','-f','RESOURCE_MANAGER','8s','-set','RESOURCE_MANAGER','Xft.dpi:\t168\n')
            bus = sp.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path=/mnt/profile/a11y','--print-address=1'],stdout=sp.PIPE)
            stack.callback(stop,bus); os.environ['AT_SPI_BUS_ADDRESS']=line(bus.stdout.fileno(),5)
            _run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',os.environ['AT_SPI_BUS_ADDRESS'])
            _private_environment(out)
            info = _run('xdpyinfo'); dpi=re.search(r'resolution:\s*(\d+)x(\d+) dots per inch',info)
            _require(dpi and all(abs(int(n)-168)<=1 for n in dpi.groups()), 'Wrong X server DPI')
            report['screen'] = {'xdpyinfoDpi':list(map(int,dpi.groups())), 'xft':_run('xprop','-root','RESOURCE_MANAGER'),
                                'size':_run('xdotool','getdisplaygeometry')}
            access = _Accessibility(); stack.callback(access.close)
            if scheme:
                settings = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE' / 'gxde-aios-desktop.conf'
                settings.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with settings.open('x', encoding='utf-8') as f:
                    f.write('[ChatAppearance]\nscheme=' + scheme + '\n')
                report['initialPrivatePreference'] = dict(group='ChatAppearance', scheme=scheme, sha256=sha(settings))
            with (out/'desktop.log').open('wb') as log:
                proc=sp.Popen([str(app),'--todo'],env=dict(os.environ, LANG='zh_CN.UTF-8',LC_ALL='zh_CN.UTF-8',LOCPATH='/mnt/profile/locale'),stdout=log,stderr=log)
                try:
                    _require(Path('/proc',str(proc.pid),'exe').resolve()==app, 'Wrong desktop executable')
                    Todo(proc,access,out,report).run()
                    report['passed']=True
                finally:
                    stop(proc); report['desktopCleanupExit']=proc.returncode
    except Exception as exc:
        report['failure']=f'{type(exc).__name__}: {exc}'
        raise
    finally:
        save(out/'result.json', report)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',type=Path,required=True); parser.add_argument('--artifacts',type=Path,required=True)
    parser.add_argument('--scheme', choices=('light','dark'), help='Use W9 comparison content and render the requested application scheme in an empty private profile')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    a=parser.parse_args(); os.umask(0o077)
    if a.worker:
        worker(a.app,a.artifacts,a.scheme); return 0
    a.artifacts.mkdir(parents=True,exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='run-',dir=a.artifacts.resolve())); print(out,flush=True)
    argv=['bwrap','--die-with-parent','--new-session','--unshare-all','--clearenv','--ro-bind','/usr','/usr',
          '--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--symlink','usr/sbin','/sbin',
          '--ro-bind','/etc','/etc','--proc','/proc','--dev','/dev','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt',
          '--dir','/mnt/profile','--ro-bind',str(Path(__file__).resolve().parent),'/mnt/tests',
          '--ro-bind',str(a.app.resolve(strict=True)),'/mnt/gxde-aios-desktop','--bind',str(out),'/mnt/evidence','--chdir','/mnt/profile']
    env=dict(PATH='/usr/bin:/bin', LANG='C.UTF-8',LC_ALL='C.UTF-8',M9_LANE='/mnt',M9_TEST_HOME='/mnt/profile/home',HOME='/mnt/profile/home',
             DSH_HOME='/mnt/profile/dsh',DSH_AGENTS_HOME='/mnt/profile/agents',XDG_RUNTIME_DIR='/mnt/profile/run',XDG_DATA_HOME='/mnt/profile/data',
             XDG_CONFIG_HOME='/mnt/profile/config',XDG_CACHE_HOME='/mnt/profile/cache',XDG_STATE_HOME='/mnt/profile/state',TMPDIR='/tmp',
             QT_QPA_PLATFORM='xcb',QT_QUICK_BACKEND='software',QT_QUICK_CONTROLS_STYLE='Fusion',QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough',
             QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1',QT_ACCESSIBILITY='1',GTK_USE_PORTAL='0',DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus',
             DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',PYTHONDONTWRITEBYTECODE='1')
    env.update({'SEARCH_OUTER_'+k:os.readlink('/proc/self/ns/'+k) for k in ('net','mnt','pid')})
    for k,v in env.items():argv.extend(('--setenv',k,v))
    argv+=['--','/bin/sh','-ec','umask 077; mkdir -p home dsh agents run data config cache state locale; '
           'localedef --no-archive -i zh_CN -f UTF-8 /mnt/profile/locale/zh_CN.UTF-8; exec "$@"','todo-search',
           'xvfb-run','-a','-e','/mnt/evidence/xvfb.log','-s','-screen 0 2560x1600x24 -dpi 168 -nolisten tcp -noreset',
           'dbus-run-session','--','/usr/bin/python3','-B','/mnt/tests/'+Path(__file__).name,'--worker','--app','/mnt/gxde-aios-desktop','--artifacts','/mnt/evidence']
    if a.scheme:
        argv.extend(('--scheme', a.scheme))
    with (out/'runner.log').open('wb') as log:
        code=sp.run(argv,stdout=log,stderr=sp.STDOUT).returncode
    (out/'runner.exit').write_text(str(code)+'\n');print('search witness exit:',code,flush=True)
    return code


if __name__=='__main__':
    sys.exit(main())
