"""Exercise the installed manual Portal against the stock service through a private read gate."""
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import hashlib
import json
import os
import re
import socket
import subprocess as sp
import sys
import time

from PIL import ImageGrab, ImageStat

TESTS = Path('/mnt/source/gxde-aios-desktop/tests')
sys.path.insert(0, str(TESTS))
from attachments.desktop import _Accessibility, _private_environment, _run
from portal_single_writer import desktop as w

OUT, PROFILE = w.OUTPUT, w.PROFILE
NOTE = 'PT snapshot note'
RETRY = '重新读取暂存区'
CHECKED, FOCUSABLE, FOCUSED = 1 << 4, 1 << 11, 1 << 12
APP = Path('/mnt/install/usr/bin/gxde-aios-desktop')


def wait(name, predicate, seconds=12):
    deadline = time.monotonic() + seconds
    while True:
        result = predicate()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise AssertionError('Timed out: ' + name)
        time.sleep(.05)


class Gate:
    def __init__(self, children, origin):
        self.children = children
        self.child = children.start([os.environ['GXDE_DSH_NODE'], TESTS/'portal_single_writer/snapshot_gate.mjs', origin], protocol=True)
        self.origin = w.Host.read(self, 5)['origin']
        remote = urlsplit(self.origin)
        assert remote.scheme == 'http' and remote.hostname == '127.0.0.1' and remote.port

    def control(self, op):
        self.child.stdin.write((json.dumps({'op':op})+'\n').encode())
        self.child.stdin.flush()
        return w.Host.read(self, 5)

    def close(self):
        if self.child.poll() is None:
            self.control('quit')
            self.child.stdin.close()
            assert self.children.finish(self.child,'orderly-read-gate-exit') == 0


def setup(theme):
    assert os.environ['HOME'] == os.environ['M9_TEST_HOME'] == '/mnt/profile/home'
    assert os.environ['DSH_HOME'] == '/mnt/profile/dsh' and Path.cwd() == PROFILE
    assert all(os.readlink('/proc/self/ns/'+ns) != os.environ['W3_OUTER_'+ns.upper()] for ns in ('pid','mnt','net','user'))
    assert {name for _,name in socket.if_nameindex()} == {'lo'}
    for key in ('HOME','DSH_HOME','DSH_AGENTS_HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_CACHE_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR'):
        Path(os.environ[key]).mkdir(mode=0o700,parents=True,exist_ok=True)
    (PROFILE/'host').mkdir(mode=0o700)
    (OUT/'snapshots').mkdir(mode=0o700)
    # Only disposable appearance preferences; never a staging item or cached state.
    pref = Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop.conf'
    pref.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    pref.write_text('[ChatAppearance]\nscheme='+theme+'\nuseBackdrop=false\nreduceMotion=true\n')
    display=re.fullmatch(r':(\d+)',os.environ['DISPLAY']); assert display
    os.environ['GXDE_ATTACHMENT_XVFB_PID']=Path('/tmp/.X'+display[1]+'-lock').read_text().strip()
    os.environ['AT_SPI_BUS_ADDRESS']=os.environ['DBUS_SESSION_BUS_ADDRESS']
    _private_environment(OUT)
    _run('xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',os.environ['AT_SPI_BUS_ADDRESS'])
    _run('xprop','-root','-f','RESOURCE_MANAGER','8s','-set','RESOURCE_MANAGER','Xft.dpi: 96\n')
    assert '96x96' in _run('xdpyinfo') and 'QT_SCALE_FACTOR' not in os.environ


def run(mode, theme, report):
    setup(theme)
    with ExitStack() as stack:
        kids=w.Children(report);stack.callback(kids.cleanup)
        wm=kids.start(['openbox','--sm-disable']);wait('private window manager',lambda: wm.poll() is None and 'window id #' in _run('xprop','-root','_NET_SUPPORTING_WM_CHECK'))
        host=w.Host(kids,'present',1);stack.callback(host.close)
        gate=Gate(kids,host.initial['origin']);stack.callback(gate.close)
        link=urlsplit(host.launch_url);via=urlunsplit(link._replace(netloc=urlsplit(gate.origin).netloc));w.SECRETS.add(via)
        qt=kids.start([APP,'--portal'],env=dict(os.environ,GXDE_DSH_LAUNCH_URL=via))
        assert Path(f'/proc/{qt.pid}/exe').samefile(APP)
        report.update(elfSha256=w.digest(APP.read_bytes()),qtPid=qt.pid)
        def mapped():
            res=sp.run(['xdotool','search','--all','--onlyvisible','--pid',str(qt.pid),'--name','^(传送门|Portal)'],capture_output=True,text=True)
            assert res.returncode in (0,1) and qt.poll() is None
            hits=res.stdout.split();assert len(hits)<=1
            return hits[0] if hits else None
        xid=wait('manual Portal',mapped);report['xid']=xid
        assert int(_run('xdotool','getwindowpid',xid)) == qt.pid
        acc=_Accessibility();stack.callback(acc.close)
        def rect():
            info=_run('xwininfo','-id',xid);assert 'IsViewable' in info and 'Override Redirect State: no' in info
            return tuple(int(re.search(r'^\s*'+name+r':\s*(-?\d+)',info,re.M)[1]) for name in ('Absolute upper-left X','Absolute upper-left Y','Width','Height'))
        def nodes():return [n for n in acc.nodes(qt.pid) if n.visible]
        def labeled(name):return [n for n in nodes() if n.name==name or n.text==name]
        def action(name):return next((n for n in labeled(name) if n.states & FOCUSABLE and 'Action' in n.interfaces),None)
        def click(n):
            assert n and n.enabled and n.rect[2]>0 and n.rect[3]>0
            x,y,wid,ht=n.rect;_run('xdotool','mousemove',x+wid//2,y+ht//2,'click','1')
        def key(k):_run('xdotool','key','--clearmodifiers',k)
        def tabpress(name):
            button=action(name)
            if not button or not button.enabled:return None
            for i in range(60):
                n=action(name)
                if n and n.states & FOCUSED:
                    X,Y,W,H=rect();nx,ny,nw,nh=n.rect
                    assert X<=nx and Y<=ny and nx+nw<=X+W and ny+nh<=Y+H
                    key('space');return i
                key('Tab')
            raise AssertionError('Tab cannot reach '+name)
        def pinpointer():
            x,y,ww,hh=rect();_run('xdotool','mousemove',x+4,y+4)
        def name_text(n):return n.text or n.name
        def has(part):return any(part in name_text(n) for n in nodes())
        def take(label):
            report['phase']=label;pinpointer();time.sleep(.3);geom=rect();x,y,ww,hh=geom
            with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
                assert 0<=x and 0<=y and x+ww<=screen.width and y+hh<=screen.height
                image=screen.crop((x,y,x+ww,y+hh));image.save(OUT/(label+'.png'));luma=ImageStat.Stat(image.convert('L')).mean[0]
            assert (luma<128) == (theme=='dark'), ('actual theme',theme,luma)
            view=host.observe(label);assert view['carrier']['status']==200 and view['carrier']['body']['snapshot']==view['snapshot']
            snap=view['snapshot'];posts=[r for r in view['requests'] if r['source']=='qt' and r['method']=='POST' and r['path']==w.ROUTE]
            allnodes=nodes();labels=[name_text(n) for n in allnodes if name_text(n)]; row=action('选择 '+NOTE);retry=action(RETRY);rm=action('移除')
            state={'rect':geom,'image':label+'.png','imageSha256':w.digest((OUT/(label+'.png')).read_bytes()),'luma':round(luma,2),
                   'labels':labels,'retryEnabled':bool(retry and retry.enabled),'removeEnabled':bool(rm and rm.enabled),
                   'selected':bool(row and row.states & CHECKED),'ids':[r['id'] for r in snap['items']],
                   'revision':snap['revision'],'qtPosts':len(posts),'gate':gate.control('status')}
            report['phases'][label]=state
            return state
        _run('xdotool','windowactivate','--sync',xid);pinpointer();wait('first staging GET held',lambda:gate.control('status')['held']);wait('initial UI',lambda:has('暂存区'))
        before=take('unread');assert not before['ids'] and not before['qtPosts'] and before['gate']['forwardedGet']==0
        gate.control('release'); wait('stock empty snapshot read',lambda: gate.control('status')['forwardedGet'] and has('0 / 200') and has('拖入或粘贴'))
        wait('empty list settled',lambda:not has('暂存服务处理中') and not action(RETRY));empty=take('empty');assert empty['ids']==[] and empty['qtPosts']==0
        click(wait('add text',lambda:action('添加文本')));wait('genuine editor',lambda:labeled('待暂存文本'));_run('xdotool','type','--clearmodifiers','--delay','6',NOTE)
        wait('editor accepted note',lambda:any(n.text==NOTE for n in labeled('待暂存文本')));click(wait('enabled save',lambda:next((n for n in labeled('保存') if n.enabled and 'Action' in n.interfaces),None)))
        row=wait('confirmed saved row',lambda:action('选择 '+NOTE));pinpointer()
        if not row.states & CHECKED:click(row)
        wait('real selected checkbox',lambda:action('选择 '+NOTE).states & CHECKED);one=take('one')
        assert one['selected'] and len(one['ids'])==1 and one['qtPosts']==1 and one['gate']['posts']==1
        wait('event mux connected',lambda:gate.control('status')['liveStreams']>0);gate.control('loss');wait('stream loss feedback',lambda:has('未连接') or has('只读') or has('失联') or has('断开'))
        offline=take('offline'); g=gate.control('status'); retries=report['retryTabSteps'];retries['failed']=tabpress(RETRY)
        if retries['failed'] is None and mode=='baseline':
            report['baselineRetryFallback']='No enabled retry on Portal; explicitly re-opened the same --portal window to request a read.'
            forwarded=kids.start([APP,'--portal']);assert kids.finish(forwarded,'explicit-open-for-read')==0
        else:assert retries['failed'] is not None, 'No reachable retry in disconnected state'
        wait('failed explicit read',lambda:gate.control('status')['failedGet']>g['failedGet']);wait('read failure visible',lambda:has('未能载入') or has('读取失败') or has('未能读取'));failed=take('read-failed')
        gate.control('restore-stream');wait('same mux reconnected',lambda:gate.control('status')['liveStreams']>0);gate.control('recover');g=gate.control('status');retries['recovered']=tabpress(RETRY)
        assert retries['recovered'] is not None,'No reachable retry after failed read'
        wait('new successful service read',lambda:gate.control('status')['forwardedGet']>g['forwardedGet']);wait('recovered controls',lambda:not action(RETRY) and action('移除') and action('移除').enabled);restored=take('recovered')
        for state in (offline,failed,restored):assert state['ids']==one['ids'] and state['revision']==one['revision'] and state['selected'] and state['qtPosts']==state['gate']['posts']==1
        if mode=='verified':
            assert not any('0 / 200' in value or '拖入或粘贴' in value for value in before['labels']), 'Unread list shown as empty'
            assert any('读取' in value for value in before['labels']) and any('只读' in value for value in before['labels'])
            assert empty['rect'][2:]==(420,184),('confirmed empty natural size',empty['rect'])
            assert offline['retryEnabled'] and not offline['removeEnabled'] and not failed['removeEnabled'] and failed['retryEnabled']
            assert all(any('上次' in v for v in s['labels']) for s in (offline,failed))
        report['originalId']=one['ids'][0];report['noLocalWriter']=not list(Path(os.environ['XDG_DATA_HOME']).rglob('desk.json'));assert report['noLocalWriter']
        key('Escape');wait('real panel dismissed',lambda:qt.poll() is not None or not sp.run(['xdotool','search','--onlyvisible','--pid',str(qt.pid),'--name','^(传送门|Portal)'],capture_output=True).stdout.strip());report['status']='passed';report['phase']='complete'


if __name__=='__main__':
    mode,theme=sys.argv[1:];assert mode in ('baseline','verified') and theme in ('light','dark')
    report={'mode':mode,'theme':theme,'children':[],'phases':{},'retryTabSteps':{},'status':'failed','phase':'start'}
    try:
        run(mode,theme,report)
    except Exception as exc:
        report.update(status='failed',failure=str(exc));raise
    finally:w.save(OUT/'result.json',report)
