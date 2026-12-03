#!/usr/bin/env python3
"""Private shipping --portal: first real PNG; --joined-probe adds same-window deletion checks."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time
import traceback

from PIL import ImageGrab
from visual_x11 import (TITLE, Witness, _CHECKED, _private_environment, _run, digest, inside,
                        line, make_samples, pin, private_environment, rectangle, require, save, start_service)

PIN = '固定传送门面板'
MORE = '更多操作'
LESS = '收起操作'
SCENES = ('edge', 'roomy', 'limited')


def cardinals(*args):
    return [int(n) for n in re.findall(r'-?\d+', _run('xprop', *args).split('=', 1)[1])]


def bounds(xid):
    client, _ = rectangle(xid)
    x, y, w, h = client
    left, right, top, bottom = cardinals('-id', xid, '_NET_FRAME_EXTENTS')
    desktop, = cardinals('-root', '_NET_CURRENT_DESKTOP')
    area = cardinals('-root', '_NET_WORKAREA')[desktop * 4:desktop * 4 + 4]
    require(len(area) == 4 and top > 0, 'No measurable WM work area or decorated title bar')
    return client, (x-left, y-top, w+left+right, h+top+bottom), area, (left, right, top, bottom)


class FirstImage(Witness):
    def source_window(self):
        xid = super().source_window()  # Only the drag source is moved, never the Portal.
        self.result['sourceFocusBeforeDrag'] = _run('xdotool', 'getwindowfocus')
        return xid

    def logical_client(self):
        # Read Qt's unscaled window node, not Witness.nodes()'s XTest pixel conversion.
        frames = [n.rect for n in self.accessibility.nodes(self.main.pid, role='frame')
                  if n.visible and n.name == TITLE]
        require(len(frames) == 1, 'Expected one exposed Qt Portal client in this process')
        return frames[0]

    def capture(self, key, *, desktop=False, extra=None):
        client, frame, area, margins = bounds(self.xid)
        nodes = self.nodes()
        row = dict(stage=key, xid=self.xid, client=client, frame=frame, workarea=area, frameExtents=margins,
                   frameFits=inside(frame, area), focusXid=_run('xdotool', 'getwindowfocus'), extra=extra or {},
                   controls=[{'name':n.name, 'rect':n.rect, 'inClientAndWorkarea':inside(n.rect,client) and inside(n.rect,area)}
                             for n in nodes if n.name in (PIN,MORE,LESS,'送入聊天草稿','打开独立待办窗口') or n.name.startswith('选择 ')])
        if self.args.joined_probe and key in ('01-empty', '03-first-png'):
            row['qtLogicalClient'] = self.logical_client()
        # Never fill missing pixels from an off-screen frame; preserve the actual desktop and visible part.
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
            image.save(self.artifacts/(key+'.desktop.png'))
            x,y,w,h = frame
            clip = (max(0,x), max(0,y), min(image.width,x+w), min(image.height,y+h))
            name = key + ('.frame.png' if inside(frame,(0,0,*image.size)) else '.visible.png')
            image.crop(clip).save(self.artifacts/name)
            row.update(image=name, imageSha256=digest(self.artifacts/name), visiblePixelBounds=clip,
                       physicalScreen=list(image.size))
        _, rows = self.store()
        row['ids'] = [e['id'] for e in rows]
        self.result['captures'].append(row); self.flush()
        return row

    def reach_factory(self, frame, limited):
        def toggle(label, nodes):
            # The tooltip label may be focusable too. Only the checkable action is the factory toggle.
            checkable = 1 << 41  # ATSPI_STATE_CHECKABLE
            matches = [n for n in nodes if n.name == label and n.enabled
                       and 'Action' in n.interfaces and n.states & checkable]
            require(len(matches) <= 1, 'Ambiguous focusable factory control: ' + label)
            return matches[0] if matches else None

        def action(label):
            nodes = self.nodes()
            button = toggle(label, nodes)
            footer = next(n for n in nodes if n.name == PIN)
            header = next(n for n in nodes if n.name == '添加文本')
            client, _, work, _ = bounds(self.xid)
            if (button and inside(button.rect, client) and inside(button.rect, work)
                    and header.rect[1] + header.rect[3] <= button.rect[1]
                    and button.rect[1] + button.rect[3] <= footer.rect[1]):
                return button

        def settled_action(label):
            last = [None, 0.0]
            def settled():
                button = action(label)
                rect = button.rect if button else None
                now = time.monotonic()
                if rect != last[0]:
                    last[:] = [rect, now]
                return button if button and now - last[1] >= .3 else None
            return self.wait('stationary factory action ' + label, settled)

        x, y, w, h = frame['client']
        start = settled_action(MORE).rect
        if limited:
            # Scroll the page outside the nested staging list, then let the flick/bounce settle.
            _run('xdotool', 'mousemove', x+w//16, y+h//2, 'click', '--repeat', 8, '--delay', 35, 5)
        button = settled_action(MORE)
        if limited:
            require(button.rect[1] < start[1], 'The physical wheel did not scroll the factory into view')
        self.result['factoryAccess'] = {'start':start, 'reached':button.rect, 'wheel':limited}
        for label, next_label in ((MORE, LESS), (LESS, MORE)):
            button = settled_action(label)
            bx, by, bw, bh = button.rect
            self.capture('factory-' + ('expand' if label == MORE else 'collapse'), extra={'button':button.rect})
            _run('xdotool', 'mousemove', bx+bw//2, by+bh//2, 'click', 1)
            def changed():
                nodes = self.nodes()
                actual = toggle(next_label, nodes)
                expanded = next_label == LESS
                return (actual and bool(actual.states & _CHECKED) == expanded
                        and any(n.name == '请模型总结' and n.enabled for n in nodes) == expanded)
            self.wait('factory actions changed after clicking ' + label, changed)
        self.result['factoryAccess']['toggledBothWays'] = True

    def removal_sequence(self, png, row):
        cancelled = '已取消移除。'
        busy = '暂存清单正在写入或无法加锁；本次操作未保存，请稍后重试。'
        row_focus = '选择 ' + png.name
        manifest, initial = self.store()
        require(manifest.resolve().is_relative_to(Path(self.env['XDG_DATA_HOME']).resolve())
                and manifest.name == 'desk.json' and initial == [row], 'Expected a private, single-item manifest')
        original = digest(manifest)
        blob = manifest.parent / 'originals' / row['blob']
        pid, xid = self.main.pid, self.xid
        self.result['removal'] = {'pid':pid, 'xid':xid, 'id':row['id'], 'initialManifest':original}

        def notice(text):
            _, frame, area, _ = bounds(xid)
            return next((n for n in self.nodes() if (n.name == text or n.text == text)
                        and inside(n.rect, frame) and inside(n.rect, area)), None)

        def snapshot(stage, kept, message=None, **extra):
            self.expected([png.name] if kept else [], [png.name] if kept else [])
            focused = row_focus if kept else '添加文本'
            self.wait('keyboard focus ' + focused, lambda: self.focus(focused))
            require(self.natural_window(pid, TITLE) == xid and _run('xdotool','getwindowfocus') == xid,
                    'Operation changed the active Portal window or process')
            _, rows = self.store()
            latest = digest(manifest)
            require(rows == (initial if kept else []) and ((latest == original) == kept),
                    'Unexpected manifest transition at ' + stage)
            require(digest(png) == digest(blob) == self.inputs['samples']['image']['sha256'],
                    'Removing a staging reference must preserve both originals')
            feedback = {label:bool(notice(label)) for label in (cancelled, busy)}
            require(feedback == {label:label == message for label in (cancelled, busy)},
                    'Wrong visible removal feedback: ' + str(feedback))
            shot = self.capture(stage, extra=dict(pid=pid, manifestSha256=latest, focus=focused,
                                visibleFeedback=feedback, **extra))
            require(shot['frameFits'] and shot['ids'] == ([row['id']] if kept else []),
                    'Wrong decorated bounds or item identity at ' + stage)
            return shot

        def cancel(stage):
            self.remove_dialog(1)
            since = time.monotonic()
            self.key('Escape'); self.absent('确认移除')
            self.wait('cancellation notice', lambda: notice(cancelled))
            snapshot(stage, True, cancelled)
            return since

        def confirm():
            self.remove_dialog(1); self.tab_to('确认移除', limit=5)
            self.key('space'); self.absent('确认移除')

        cancel('05-cancel-before-failure')
        client, _, work, _ = bounds(xid)
        logical = self.logical_client()
        x, y, w, h = logical
        with (self.artifacts/'lock-peer.log').open('xb') as log, sp.Popen(
                [self.args.joined_probe, manifest, str(x+w//2), str(y+h//2)], env=self.env,
                stdin=sp.PIPE, stdout=sp.PIPE, stderr=log) as holder:
            try:
                info = json.loads(line(holder.stdout.fileno(), 5))
                require(info['pid'] == holder.pid != pid and info['lockedManifest'] == str(manifest)
                        and info['dpr'] == self.scale and info['qpa'] == 'xcb', 'Wrong peer, display scale or lock')
                ox, oy, _, _ = info['qtScreenGeometry']
                expected_px = (ox+(x-ox)*self.scale, oy+(y-oy)*self.scale, w*self.scale, h*self.scale)
                require(all(abs(a-b) <= 2 for a,b in zip(client, expected_px)),
                        'Native X11 client does not correspond to the actual logical Qt frame client')
                for shot in self.result['captures']:
                    if 'qtLogicalClient' not in shot:
                        continue
                    lx, ly, lw, lh = shot['qtLogicalClient']
                    px = (ox+(lx-ox)*self.scale, oy+(ly-oy)*self.scale, lw*self.scale, lh*self.scale)
                    require(all(abs(native - projected) <= self.scale / 2 for native, projected in zip(shot['client'], px)),
                            'Native client is not in the measured Qt logical pixel cell at ' + shot['stage'])
                require(work[0] > ox and work[1] > oy, 'Both work-area insets must be nonzero')
                require(all(abs(n*self.scale-p) <= 2 for n,p in zip(info['qtAvailableGeometry'][2:],work[2:])),
                        'Qt available size and native work-area size disagree')
                self.result['removal']['screenAndLock'] = dict(info, qtLogicalClient=logical, nativeClient=client, nativeWorkarea=work)
                confirm(); self.wait('writer error', lambda: notice(busy))
                require(holder.poll() is None, 'Writer had already released the lock')
                snapshot('06-confirm-while-locked', True, busy)
            finally:
                holder.stdin.close()
            require(holder.wait(timeout=5) == 0, 'Lock peer did not release cleanly')

        since = cancel('07-cancel-before-success')
        require(notice(cancelled), 'Cancellation was not visible before the next confirmation')
        confirm(); self.expected([], [])
        # Never wait for the cancellation timer to expire: check the next operation inside its lifetime.
        elapsed = time.monotonic() - since
        require(elapsed < 7 and not notice(cancelled) and not notice(busy),
                'Confirmed deletion did not clear old feedback before expiry')
        snapshot('08-confirm-and-empty', False, secondsSinceCancel=elapsed)
        self.key('space'); self.wait('empty add opens a focused editor', lambda: self.focus('待暂存文本'))
        self.key('Escape'); self.absent('待暂存文本'); self.expected([], [])
        self.result['removal']['successSecondsSinceCancel'] = elapsed

    def exercise(self, png):
        self.launch(); self.expected([],[])
        self.wait('initial WM frame',lambda: bounds(self.xid)[3][2]>0)
        before=self.capture('01-empty'); b=before['frame']; a=before['workarea']; low=a[1]+a[3]
        require(before['frameFits'] and not before['ids'], 'Empty frame must fit with zero staged items')
        gap=low-(b[1]+b[3]); self.result['initialBottomGap']=gap
        if self.args.scene in ('edge','limited'):
            require(0 <= gap < 90, 'Private WM did not place the empty frame near the work-area bottom')
        else:
            require(gap > 300, 'Ordinary start did not leave space below the window')
        row=self.admit(png,'first-image',1)
        require(row['kind']=='image' and row['mime']=='image/png','The only row must be the first real PNG')
        # Read after native configuration and persistence timers, not immediately at the Copy receipt.
        last = [None, 0.0]
        def settled():
            rect=bounds(self.xid)[:2]; now=time.monotonic()
            if rect!=last[0]: last[:]=[rect,now]
            return now-last[1] >= .55
        self.wait('settled native frame following first image',settled)
        after=self.capture('03-first-png'); self.result.update(itemId=row['id'],sample=pin(png),
            postDropFocus=after['focusXid'], sameFocusDuringGrowth=after['focusXid']==self.result['sourceFocusBeforeDrag'])
        require(after['ids']==[row['id']] and self.checked()=={png.name}, 'Image or selection changed during resize')
        if not after['frameFits']:
            self.result['status']='frame-outside-workarea'; self.flush(); return 1
        if self.args.scene=='roomy':
            same_origin = after['frame'][:2] == before['frame'][:2]
            if self.args.joined_probe:
                # Fractional DPR: adjacent native pixels can denote the very same integer Qt position.
                same_origin = (after['qtLogicalClient'][:2] == before['qtLogicalClient'][:2]
                               and before['frameExtents'] == after['frameExtents']
                               and all(abs(a-b) < self.scale for a,b in zip(before['frame'][:2],after['frame'][:2])))
            require(same_origin and after['client'][3]>before['client'][3],
                    'Ordinary first image either did not grow the window or moved its origin unnecessarily')
        require(self.result['sameFocusDuringGrowth'], 'Automatic content sizing stole focus from the drag source')
        # Only now does the user deliberately focus the manual window by operating a real footer control.
        self.click(PIN); self.wait('footer accepted a physical click',lambda: self.find(PIN,action=True).states & _CHECKED)
        self.click(PIN); self.wait('footer restored',lambda: not self.find(PIN,action=True).states & _CHECKED)
        self.reach_factory(after,self.args.scene=='limited')
        self.expected([png.name],[png.name]); self.tab_to('选择 '+png.name)
        require(_run('xdotool','getwindowfocus')==self.xid and self.focus('选择 '+png.name), 'Keyboard did not return to the selected original')
        end=self.capture('04-actions-and-keyboard');require(end['frameFits'] and end['ids']==[row['id']], 'Later UI changed the frame bounds or item identity')
        require(digest(png)==self.inputs['samples']['image']['sha256'], 'Source PNG changed')
        if self.args.joined_probe:
            self.removal_sequence(png, row)
        self.result['footerClicks']=2; self.result['status']='passed'; self.flush(); return 0


def worker(a):
    from visual_x11 import _private_environment
    result={'status':'incomplete','scene':a.scene,'processes':[],'services':[],'captures':[],'drops':[],'keys':[]}
    try:
        for n in ('net','pid','mnt'):
            require(os.readlink('/proc/self/ns/'+n)!=os.environ['P1_OUTER_'+n.upper()], 'Not in a private '+n+' namespace')
        require({x['ifname'] for x in json.loads(_run('ip','-j','link','show'))}=={'lo'},'Unexpected network interface')
        require(os.environ['HOME']==os.environ['M9_TEST_HOME'] and Path(os.environ['DSH_HOME'])==Path(os.environ['M9_LANE'])/'profile/dsh', 'Invalid private profile')
        root=Path.cwd();require(root.is_relative_to(Path(os.environ['M9_LANE'])/'profile'), 'Not an owned profile')
        os.environ['GXDE_ATTACHMENT_XVFB_PID']=Path('/tmp/.X'+os.environ['DISPLAY'].split(':')[1]+'-lock').read_text().strip()
        inputs=json.loads((a.artifacts.parent/'inputs.json').read_bytes()); require(pin(a.app,elf=True)['sha256']==inputs['app']['sha256'], 'ELF pin changed')
        with ExitStack() as stack:
            bus=start_service(stack,result,a.artifacts,'a11y',['dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path=/tmp/a11y','--print-address=1'],pipe=True)
            os.environ['AT_SPI_BUS_ADDRESS']=line(bus.stdout.fileno(),5);_private_environment(root)
            _run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',os.environ['AT_SPI_BUS_ADDRESS'])
            wm=start_service(stack,result,a.artifacts,'openbox',['openbox','--sm-disable'])
            until=time.monotonic()+5
            while 'window id #' not in _run('xprop','-root','_NET_SUPPORTING_WM_CHECK'):
                require(wm.poll() is None and time.monotonic()<until,'Private WM did not map');time.sleep(.04)
            dpi=re.search(r'resolution:\s*(\d+x\d+) dots per inch',_run('xdpyinfo'))[1]
            require(dpi=='168x168' and _run('xdotool','getdisplaygeometry')=='2560 1600','Unexpected measured screen or DPI')
            result.update(serverDpi=dpi,qtScale=os.environ['QT_SCALE_FACTOR'],screen=[2560,1600],app=inputs['app'])
            ui=FirstImage(a,root,result,inputs)
            try:return ui.exercise(Path(inputs['samples']['image']['path']))
            finally:ui.close()
    except Exception:
        result.update(status='incomplete',error=traceback.format_exc());print(result['error'],file=sys.stderr);return 2
    finally:save(a.artifacts/'result.json',result)


def launch(a,lane,home,scene):
    dest=a.artifacts/scene;dest.mkdir(mode=0o700);root=Path(tempfile.mkdtemp(prefix='first-png-'+scene+'-',dir=lane/'profile'))
    for n in ('home','home/config','home/config/openbox','home/config/GXDE','home/data','home/state','home/cache','dsh','tmp','tmp/r','tmp/.X11-unix'):(root/n).mkdir(mode=0o700)
    (root/'tmp/.X11-unix').chmod(0o1777);(root/'tmp/auth').touch(mode=0o600)
    (root/'home/config/GXDE/gxde-aios-desktop.conf').write_text('[ChatAppearance]\nscheme=light\n')
    # Initial placement is WM policy only. No saved Portal geometry, ClientMessage, move or resize after mapping.
    y='-0' if scene!='roomy' else '100'; bottom=950 if scene=='limited' else 50
    extra = "<left>37</left><right>19</right>" if a.joined_probe else ""
    rule=f'<openbox_config xmlns="http://openbox.org/3.4/rc"><margins><top>24</top><bottom>{bottom}</bottom>{extra}</margins><applications><application class="*"><position force="yes"><x>80</x><y>{y}</y><monitor>1</monitor></position></application></applications></openbox_config>'
    (root/'home/config/openbox/rc.xml').write_text(rule)
    env=private_environment(lane,home,a.dpi)
    cmd=['unshare','--user','--map-root-user','--net','--mount','--propagation','private','--pid','--fork','--mount-proc','--kill-child=KILL','sh','-ec',
         'ip link set lo up; mount --bind "$1/home" "$HOME"; mount --bind "$1/dsh" "$DSH_HOME"; mount --bind "$1/tmp" /tmp; shift; exec dbus-run-session -- xvfb-run -a -f /tmp/auth -s "-screen 0 2560x1600x24 -dpi 168 -nolisten tcp -noreset" "$@"',
         'first-image',str(root),sys.executable,'-B',str(Path(__file__).resolve()),'--worker','--scene',scene,'--app',str(a.app),'--source',str(a.source),'--artifacts',str(dest)]
    if a.joined_probe:
        cmd.extend(['--joined-probe', str(a.joined_probe)])
    save(dest/'launch.json',dict(command=cmd,env=env,profile=str(root),wmRule=rule))
    with (dest/'worker.log').open('xb') as log:rc=sp.run(cmd,cwd=root,env=env,stdin=sp.DEVNULL,stdout=log,stderr=log,timeout=90).returncode
    (dest/'worker.exit').write_text(str(rc)+'\n');return rc


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('app','source','artifacts'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--joined-probe', type=Path, help='Qt peer built from joined_lock_probe.cpp; also exercise the three removal outcomes')
    p.add_argument('--scene',choices=SCENES);p.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    a=p.parse_args();os.umask(0o077);a.dpi=168;a.theme='light';a.app=a.app.resolve(strict=True);a.source=a.source.resolve(strict=True);a.artifacts=a.artifacts.resolve()
    if a.joined_probe:
        a.joined_probe = a.joined_probe.resolve(strict=True)
    if a.worker:return worker(a)
    lane=Path(os.environ['M9_LANE']).resolve(strict=True);home=Path(os.environ['M9_TEST_HOME']).resolve(strict=True)
    require(home.is_relative_to(lane/'profile') and home!=lane/'profile' and a.artifacts.is_relative_to(lane/'evidence'), 'Use private lane locations')
    a.artifacts.mkdir(mode=0o700,parents=True,exist_ok=False)
    samples=make_samples(a.artifacts/'samples');save(a.artifacts/'inputs.json',dict(app=pin(a.app,elf=True),source=pin(a.source,elf=True),driver=pin(Path(__file__)),samples={'image':samples['image']},joinedProbe=pin(a.joined_probe,elf=True) if a.joined_probe else None))
    exits={scene:launch(a,lane,home,scene) for scene in ((a.scene,) if a.scene else SCENES)}
    save(a.artifacts/'exits.json',exits);print(json.dumps(exits),flush=True);return max(exits.values())


if __name__=='__main__':sys.exit(main())
