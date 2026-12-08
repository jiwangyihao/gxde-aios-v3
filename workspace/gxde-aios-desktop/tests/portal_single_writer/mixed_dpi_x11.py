"""Installed --portal: live scaling on one output, mixed-DPI moves, and cold restoration.

Run with run-isolated.sh --live-displays PREFIX --screen-probe ... --scene mixed-dpi.
Only physical UI input changes the Portal. RandR and Openbox configure the private seat.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import sysconfig
import time
from types import SimpleNamespace

from live_display_x11 import A, B, XR, PREFIX, Host, LiveWindow, Outputs, active_outputs, change_margin, host_api, inside, line, require, run, until
from attachments.desktop import _CHECKED
from geometry_outputs_x11 import near
from portal_geometry_x11 import Geometry
from portal_popup_x11 import WindowAccessibility


def saved():
    path = Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop.conf'
    reply = sp.run(['/mnt/placement-read', path], capture_output=True, timeout=3)
    return json.loads(reply.stdout) if reply.returncode == 0 else None


def intersect(rect, other):
    x,y,w,h = rect; ox,oy,ow,oh = other
    left,top = max(x, ox),max(y, oy)
    return [left, top, min(x+w,ox+ow)-left, min(y+h,oy+oh)-top]


def output(name, mode, pos, mm, primary=False):
    run(XR, '--output', name, '--mode', mode, '--pos', pos, *(['--primary'] if primary else []))
    run(XR, '--output', name, '--set', 'WIDTH_MM', mm[0], '--set', 'HEIGHT_MM', mm[1])


class GeometryRun:
    def __init__(self, stack, children, host, report):
        self.stack, self.children, self.host, self.report = stack, children, host, report
        self.at = WindowAccessibility(); stack.callback(self.at.close)
        self.ui = None

    def launch(self):
        self.ui = LiveWindow(self.stack, self.children, self.host)
        process = self.ui.app
        self.report['launches'].append({'pid':process.pid, 'xid':self.ui.xid,
            'appSha256':host_api.file_record(Path('/proc',str(process.pid),'exe').resolve(),Path(os.environ['W3_APP']).parent)['sha256']})

    def close(self):
        ui=self.ui
        require(ui.read_native()['active'], 'Portal was not active before normal close')
        run('xdotool','key','--clearmodifiers','alt+F4')
        rc=self.children.finish(ui.app,'natural-close-of-manual-portal')
        self.report['launches'][-1]['exit']=rc
        require(rc==0, 'Portal did not exit on its regular close')

    def observe(self, label, which, dpr, *, size=None, offset=None, cold=None, persist=False):
        self.report['phase']=label
        ui=self.ui
        def measure():
            native=ui.read_native(); qt=ui.qt(); raw=active_outputs(); pref=saved(); win=qt.get('window') or {}
            row={'phase':label,'pid':ui.app.pid,'xid':ui.xid,'native':native,'qt':qt,'outputs':raw,'stored':pref}
            self.report['lastGeometry']=row
            screens={s['name']:s for s in qt['screens']}
            if set(raw)!=set(screens) or which not in raw or win.get('screen')!=which: return None
            if win['dpr']!=dpr or screens[which]['dpr']!=dpr:return None
            bounds=intersect(raw[which],native['work']); frame=native['frame']; client=native['client']; logical=win['logical']
            if not (inside(frame,bounds) and logical[2]>0 and logical[3]>0):return None
            ratios=[client[i]/logical[i] for i in (2,3)]; row.update(availablePx=bounds,measuredDpr=ratios)
            if not near(ratios,[dpr,dpr],0.01):return None
            observed_offset=[round((frame[i]-bounds[i])/dpr) for i in (0,1)]
            if size is not None and not near(logical[2:],size,1):return None
            if offset is not None and not near(observed_offset,offset,2):return None
            if cold is not None:
                margins=[frame[i]-client[i] for i in (2,3)]
                dims=[min(round(cold['size'][i]*dpr)+margins[i],bounds[2+i]) for i in (0,1)]
                expected=[bounds[i]+max(0,min(round(cold['offset'][i]*dpr),bounds[2+i]-dims[i])) for i in (0,1)]+dims
                row['predictionFromSavedPreference']=expected
                if not near(frame,expected,2):return None
            if persist and (not pref or pref['output'].get('name')!=which or not near(pref.get('size',[]),logical[2:],1)
                            or not near(pref['offset'],observed_offset,2)):return None
            return row
        row=until(measure,'Wrong output, scale, frame, or local preference at '+label,7)
        self.report['stages'].append(row)
        return row

    def move(self, target):
        ui=self.ui
        x,y,w,h=ui.read_native()['frame']; dpr=ui.qt()['window']['dpr']
        start=(x+w//2,y+round(22*dpr)); dx,dy=target[0]-x,target[1]-y
        run('xdotool','mousemove',*start,'mousedown',1)
        try:
            for i in range(1,9):
                run('xdotool','mousemove',start[0]+dx*i//8,start[1]+dy*i//8);time.sleep(.025)
            # The native move starts after the drag threshold. Correct lost pointer motion
            # while held, never reposition the window after release or cold launch.
            last=None; stable=0
            for _ in range(24):
                here=ui.read_native()['frame'][:2]
                if near(here,target,2):break
                if here!=[x,y] and here==last:
                    stable+=1
                    if stable==2:
                        run('xdotool','mousemove_relative','--',target[0]-here[0],target[1]-here[1]); stable=0
                else:stable=0
                last=here;time.sleep(.05)
            until(lambda:near(ui.read_native()['frame'][:2],target,2),'Physical title drag did not reach '+str(target))
        finally:run('xdotool','mouseup',1)

    def size(self, width, height):
        x,y,w,h=self.ui.read_native()['client']; dpr=self.ui.qt()['window']['dpr']; inset=round(3*dpr)
        Geometry.drag((x+w-inset,y+h-inset),(round(width*dpr)-w,round(height*dpr)-h))

    def buttons(self, stage):
        ui=self.ui; native=stage['native']['client']; bounds=stage['availablePx']
        def edges():
            nodes=self.at.in_window(ui.app.pid,host_api.TITLE)
            if not nodes or not nodes[0].visible:return None
            ax,ay,aw,ah=nodes[0].rect; x,y,w,h=native
            if aw<=0 or ah<=0:return None
            controls={}
            for name in ('隐藏传送门','添加文本','固定传送门面板'):
                hits=[n for n in nodes if n.name==name and n.visible and n.enabled and 'Action' in n.interfaces]
                if len(hits)!=1:return None
                u,v,r,s=hits[0].rect; rect=[x+round((u-ax)*w/aw),y+round((v-ay)*h/ah),round(r*w/aw),round(s*h/ah)]
                if not (inside(rect,native) and inside(rect,bounds)):return None
                controls[name]={'physicalRect':rect,'checked':bool(hits[0].states&_CHECKED)}
            return controls
        controls=until(edges,'Mapped edge controls not contained at '+stage['phase']);stage['edgeControls']=controls
        pin='固定传送门面板';x,y,w,h=controls[pin]['physicalRect']; initial=controls[pin]['checked']
        for expected in (not initial,initial):
            run('xdotool','mousemove',x+w//2,y+h//2,'click',1)
            until(lambda:(c:=edges()) and c[pin]['checked']==expected,'Footer control not operable at '+stage['phase'])
        stage['footerToggleAndRestore']=True

    def no_business_write(self, phase):
        v=self.host.observe(phase); require(v['snapshot']==self.saved_item and v['carrier']['body']=={'ok':True,'snapshot':self.saved_item}, 'Staging snapshot changed with geometry')
        writes=[r for r in v['requests'] if r['method']!='GET' and r['path']==host_api.ROUTE]
        require(len(writes)==1 and writes[0]['source']=='qt' and writes[0]['status']==200 and host_api.business_storage()==self.store,'Geometry produced a staging write')
        self.report['hostChecks'].append({'phase':phase,'stagingRevision':v['snapshot']['revision'],'id':v['snapshot']['items'][0]['id'],
            'stagingWrites':len(writes),'qtApiRequests':[[r['method'],r['path']] for r in v['requests'] if r['source']=='qt']})

    def exercise(self):
        # Establish both densities before Qt starts. A change to RandR millimetres alone
        # need not cause a running xcb application to resample its scale factor.
        output(A,'800x600','0x0',(212,159),True)
        output(B,'2048x1536','800x0',(271,203))
        require(active_outputs()=={A:[0,0,800,600],B:[800,0,2048,1536]},'Wrong mixed RandR topology')
        run('xdotool','mousemove',100,80)
        self.launch(); ui=self.ui; start=self.observe('initial-mixed-output',A,1)
        require({s['name']:s['dpr'] for s in start['qt']['screens']}=={A:1,B:2},'Not actually mixed-DPI')
        ui.stage(); self.saved_item=ui.saved; self.store=ui.storage
        self.move((40,70)); self.size(520,368)
        chosen=self.observe('physical-resize-on-1x',A,1,size=[520,368],persist=True)
        self.buttons(chosen); self.no_business_write('saved-at-1x')
        self.move((800+564,328)); across=self.observe('physical-cross-to-2x',B,2,size=[520,368],persist=True)
        self.buttons(across); self.no_business_write('entered-dense-screen')
        self.move((48,80)); returned=self.observe('physical-cross-to-1x',A,1,size=[520,368],persist=True)
        self.buttons(returned)
        self.move((800+844,656)); back=self.observe('user-choice-on-dense-screen',B,2,size=[520,368],persist=True);self.buttons(back)
        remembered=back['stored']; self.report['lastUserChoice']=remembered;self.no_business_write('after-crossing')
        self.close();require(saved()==remembered,'Closing changed an accepted user location')
        run('xdotool','mousemove',90,95);self.launch();kept=self.observe('cold-original-present',B,2,cold=remembered)
        require(len(set(o['pid'] for o in self.report['launches']))==2,'Expected a fresh desktop generation');self.buttons(kept);self.no_business_write('cold-original-present')
        self.close();require(saved()==remembered,'Original saved position changed before output removal')
        run(XR,'--output',B,'--off','--output',A,'--primary','--mode','800x600','--pos','0x0')
        change_margin(40,left=12,top=16);run('openbox','--reconfigure');run('xdotool','mousemove',61,72)
        self.launch()
        untouched=self.observe('cold-remaining-before-pointer',A,1)
        require(untouched['stored']==remembered,'Cold open overwrote the user geometry')
        x,y,w,h=untouched['native']['frame']
        # Enter the mapped client without buttons. The staging list may have folded while
        # the pointer stayed outside; never move the window to satisfy the restore check.
        run('xdotool','mousemove',x+w//2,y+h//2)
        absent=self.observe('cold-original-absent',A,1,cold=remembered)
        require(set(absent['outputs'])=={A} and absent['native']['work']==[12,16,788,544], 'Expected remaining output and its WM reservations')
        require(all(absent['native']['frame'][i]<absent['availablePx'][i]+remembered['offset'][i] for i in (0,1)), 'The removed output did not force a real clamp on both axes')
        self.buttons(absent); self.no_business_write('cold-original-absent'); self.close()
        require(saved()==remembered,'Fallback projection replaced the original output preference')

    def explicit_placement(self):
        output(A, 'A1600', '0x0', (423, 265), True)
        output(B, '2048x1536', '1600x0', (271, 203))
        run('xdotool', 'mousemove', 90, 100)
        self.launch()
        self.ui.stage()
        self.saved_item, self.store = self.ui.saved, self.ui.storage
        self.size(520, 368)
        self.observe('user-resize', A, 1, size=[520, 368], persist=True)
        self.move((900, 500))
        chosen = self.observe('user-move', A, 1, size=[520, 368], offset=[900, 500], persist=True)
        wanted = chosen['stored']
        self.report['lastUserChoice'] = wanted
        self.close()
        require(saved() == wanted, 'Normal close lost the explicit choice')

        preferences = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
        def settings_signature():
            stat = preferences.stat()
            return stat.st_ino, stat.st_mtime_ns, preferences.read_bytes()

        def reopen_and_hover(label, screen, dpr):
            self.launch()
            compact = self.observe(label + '-idle', screen, dpr, size=[320, 116])
            require(compact['stored'] == wanted, 'Cold fallback replaced user geometry before input')
            before = settings_signature()
            x, y, width, height = compact['native']['client']
            run('xdotool', 'mousemove', x + width - 40, y + height - 40)
            expanded = self.observe(label + '-expanded', screen, dpr, cold=wanted)
            # Check after both the presentation timer and the geometry debounce, not just on expose.
            time.sleep(.65)
            require(saved() == wanted and settings_signature() == before, 'Hover rewrote the saved preferences')
            self.no_business_write(label + '-expanded')
            self.close()
            require(saved() == wanted, 'Closing the temporary viewport replaced user geometry')
            return expanded

        run(XR, '--output', A, '--off', '--output', B, '--primary', '--mode', '2048x1536', '--pos', '0x0', '--fb', '2048x1536')
        run('xdotool', 'mousemove', 90, 100)
        fallback = reopen_and_hover('fallback', B, 2)
        require(set(fallback['outputs']) == {B} and fallback['native']['frame'][:2] != [1800, 1000],
                'The remaining output did not exercise bounded fallback')
        run(XR, '--fb', '3648x1536', '--output', A, '--primary', '--mode', 'A1600', '--pos', '0x0',
            '--output', B, '--mode', '2048x1536', '--pos', '1600x0')
        run('xdotool', 'mousemove', 1700, 100)
        restored = reopen_and_hover('original-returned', A, 1)
        require(restored['native']['frame'] == chosen['native']['frame'], 'Original screen did not restore the chosen frame')
        require(len({entry['pid'] for entry in self.report['launches']}) == 3, 'Cold launches must be distinct processes')
        self.no_business_write('after-final-close')


def main():
    report={'test':'installed-manual-portal-mixed-dpi','status':'failed','children':[],'stages':[],'launches':[],'hostChecks':[]}
    try:
        scene = os.environ['W7_PORTAL_SCENE']
        require(scene in ('mixed-dpi', 'explicit-placement') and not os.environ.get('DISPLAY') and
                all(os.readlink('/proc/self/ns/'+n)!=os.environ['W3_OUTER_'+n.upper()] for n in ('user','net','mnt','pid')), 'Private geometry namespace required')
        for name in ('QT_SCALE_FACTOR','QT_FONT_DPI','QT_QUICK_CONTROLS_STYLE'):os.environ.pop(name,None)
        require('QT_SCREEN_SCALE_FACTORS' not in os.environ,'Refusing forced per-screen scale')
        os.environ.update(QT_USE_PHYSICAL_DPI='1',QT_SCALE_FACTOR_ROUNDING_POLICY='Round', GXDE_TEST_XORG_LIBDIR=str(PREFIX/'lib'/sysconfig.get_config_var('MULTIARCH')))
        change_margin(0)
        with ExitStack() as stack:
            args=SimpleNamespace(xrandr=XR,xorg=PREFIX/'lib/xorg/Xorg',modules=PREFIX/'lib/xorg/modules',artifacts=host_api.OUTPUT)
            Outputs(args,host_api.PROFILE/'x11',stack)
            children=host_api.Children(report);stack.callback(children.cleanup)
            address='unix:path='+str(host_api.PROFILE/'x11/access-bus');bus=children.start(['dbus-daemon','--session','--nofork','--nopidfile','--address='+address,'--print-address=1'],protocol=True)
            require(line(bus.stdout.fileno(),4).startswith(address),'Wrong private accessibility bus');os.environ['AT_SPI_BUS_ADDRESS']=address
            run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',address)
            h=Host(children,'present',1);stack.callback(h.close);report['hostRuntime']=h.initial['runtime']
            journey = GeometryRun(stack,children,h,report)
            if scene == 'explicit-placement':
                report['test'] = 'installed-manual-portal-explicit-placement'
                journey.explicit_placement()
            else:
                journey.exercise()
            h.close()
        require(not any(r.get('forcedKill') for r in report['children']),'Forced child cleanup')
        report['status']='passed'
    except Exception as e:
        import traceback
        report['error']={'type':type(e).__name__,'message':str(e) if isinstance(e,AssertionError) else type(e).__name__,
                         'frames':[(Path(f.filename).name,f.name,f.lineno) for f in traceback.extract_tb(e.__traceback__)]}
    host_api.save(host_api.OUTPUT/'result.json',report);print(report['status'],report.get('phase'),report.get('error',{}),flush=True)
    return 0 if report['status']=='passed' else 1

if __name__=='__main__':sys.exit(main())
