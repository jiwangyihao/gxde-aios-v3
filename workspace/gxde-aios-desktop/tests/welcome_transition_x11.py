#!/usr/bin/env python3
"""F013: mapped native welcome, composer motion, real session switches and durable Host effects."""
import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = Path('/tmp/w13')  # The independent stock-Host observer requires this private root.
CHAT = '有什么可以帮你？'
ICON = 'GXDE AIOS 标识'


def need(value, why):
    if not value:
        raise AssertionError(why)
    return value


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def image(out, series, key, index):
    from PIL import Image
    with Image.open(out / series['files'][key][index]['file']) as src:
        return src.convert('L')


def track_button(out, series, rect):
    """Locate the settled button's actual ink in a vertical strip of each scanout (no QML geometry sampling)."""
    key = 'button'; sx, sy, width, _ = series['regions'][key]; x, y, w, h = rect
    need(x <= sx < sx + width <= x+w, 'Button changed horizontal lane')
    last = image(out, series, key, series['timeline'][-1][key]); top = y-sy+(h-20)//2
    patch = last.crop((0,top,width,top+20)); bg = Counter(patch.getdata()).most_common(1)[0][0]
    lut = [255 if abs(c-bg)>52 else 0 for c in range(256)]; patch = patch.point(lut)
    box = need(patch.getbbox(), 'Settled composer button has no glyphs'); glyph = patch.crop((0,box[1],width,box[3])); needle = glyph.tobytes()
    need(box[2]-box[0]>12 and glyph.height>=6, 'Composer template is not a legible label')
    positions = {}
    for f in series['files'][key]:
        data = image(out,series,key,f['view']).point(lut).tobytes(); p = data.find(needle)
        while p>=0 and p%width: p=data.find(needle,p+1)
        if p>=0: positions[f['view']] = sy+p//width
    return [{'ms':t['ms'],'glyphY':positions.get(t[key])} for t in series['timeline']]


def fade(out, series, key, final_rect):
    """Register the incoming text's horizontal ink edges at candidate vertical shifts, estimating its contrast."""
    sx,sy,w,h = series['regions'][key]; x,y,rw,rh=final_rect
    left=max(1,x-sx+1); top=max(0,y-sy); right=min(w-1,x-sx+rw-1); bottom=min(h-9,y-sy+rh)
    last=image(out,series,key,series['timeline'][-1][key]).tobytes(); points=[]
    for yy in range(top,bottom):
        for xx in range(left,right):
            i=yy*w+xx; edge=last[i]-last[i+1]
            if abs(edge)>=45: points.append((i,edge))
    need(len(points)>=18,'No measurable text edges in '+key); energy=sum(g*g for _,g in points); fits={}
    for f in series['files'][key]:
        raw=image(out,series,key,f['view']).tobytes(); best=(-1,0,0)
        for dy in range(9):
            dot=measured=0; off=dy*w
            for i,edge in points:
                v=raw[i+off]-raw[i+off+1]; dot+=edge*v; measured+=v*v
            correlation=dot/math.sqrt(energy*measured) if measured else 0
            if correlation>best[0]: best=(correlation,dy,dot/energy)
        fits[f['view']]={'dy':best[1],'contrast':round(best[2],3),'correlation':round(best[0],3)}
    at=series['injectionCommandStartMs']; scored=[{'ms':round(t['ms']-at,2),**fits[t[key]]} for t in series['timeline'] if t['ms']>=at]
    return {'fits':fits,'incomingSamples':[r for r in scored if r['dy']>0 and .09<r['contrast']<.96 and r['correlation']>.78], 'edges':len(points)}


def journey(args, out, ui, host, m, result):
    from PIL import Image
    from attachments.desktop import _CHECKED
    spec=host.ready['examples']; folder=host.ready['folder']; code='Code · '+Path(folder).name
    result.update(stages={},motion={},ids={},beforeClient=m.disk(host),specimens=spec)
    stages=result['stages']; motion=result['motion']; ids=result['ids']; need(not result['beforeClient']['sessions'],'Host must start empty')
    ui.start(); xid=ui.window(ui.main.pid,'GXDE AIOS · 桌面工作台',8,25,1380,910); result['window']={'pid':ui.main.pid,'xid':xid}
    def stage(name, shot=True):
        view=m.surface(ui,spec); host_state=m.disk(host); facts={'surface':view,'host':host_state,'counts':m.counts(host_state)}
        if shot: facts['screen']=m.picture(ui,name,xid)
        stages[name]=facts; return facts
    def counters(facts, n, turns):
        c=facts['counts']; need([c[k] for k in ('sessions','createPosts')]==[n]*2 and [c[k] for k in ('promptPosts','durableUserMessages','modelRequests','completedTurns')]==[turns]*4 and c['toolCalls']==0, 'Unexpected create/send/model effects: '+str(c))
    def central(s,text):
        return text in s['centerLabels'] and s['heading']==m.EMPTY and s['centerNew'] and not s['selectedTitles']
    ui.wait('central Chat welcome',lambda:central(m.surface(ui,spec),CHAT)); first=stage('chat-home'); counters(first,0,0)
    need(first['surface']['activePid']==ui.main.pid and ICON in first['surface']['centerLabels'],'Chat brand is not in the front window')
    rect=ui.find(ICON).rect; wx,wy,ww,wh=first['screen']['rootRect']; ix,iy,iw,ih=rect
    with Image.open(out/first['screen']['image']) as full:
        colors=Counter(full.convert('RGB').crop((ix-wx,iy-wy,ix-wx+iw,iy-wy+ih)).getdata()); need(colors[(35,95,99)]>iw*ih*.12 and colors[(226,250,255)]>10,'Brand surface lacks the shipped background and speech mark')
    result['brand']={'rect':list(rect),'brandPixels':colors[(35,95,99)],'speechMarkPixels':colors[(226,250,255)]}
    ui.click('工作区操作'); ui.click('新建工作区…'); m.set_field(ui,m.editor_in(ui,'新建工作区'),folder); ui.click('确认'); host.until('one actual workspace registration',lambda s:any(v['method']=='workspace/create' and v['status']==200 for v in s['wire']))
    ui.wait('directory in central Code welcome',lambda:central(m.surface(ui,spec),code)); home=stage('code-home'); counters(home,0,0); need(ICON not in home['surface']['centerLabels'] and CHAT not in home['surface']['centerLabels'],'Code hero did not replace Chat hero')
    with ExitStack() as frames:
        px=m.Pixels(first['screen']['rootRect']); frames.callback(px.close)
        for i,k in enumerate(('a','b')):
            if not i:
                add=ui.find('添加文件',action=True); x,y,w,h=add.rect; stripe=[x+4,y-3,w-8,wy+wh-(y-3)-1]; base_y=home['surface']['draftRect'][1]
                matches=[n for n in ui.nodes() if n.name=='新建会话' and n.enabled and 'Action' in n.interfaces and list(n.rect) in home['surface']['centerNew']]; need(len(matches)==1,'No unique central new-session action'); ui.click_point(matches[0])
            else: ui.click('新建')
            confirm=ui.find('确认',action=True); counters(stage('confirm-'+k,False),i,i)
            if not i: motion['welcome-to-session']=px.click_series(out,'welcome-to-session',confirm,{'button':stripe})
            else: ui.click_point(confirm)
            native=host.until('exactly one newly created session',lambda s:len(s['sessions'])==i+1 and all(v['status']==200 for v in s['wire'])); ident,=set(r['id'] for r in native['sessions'])-set(ids.values()); ids[k]=ident; ui.active(ident); new=stage('new-'+k); counters(new,i+1,i)
            if not i:
                series=motion['welcome-to-session']; finish=ui.find('添加文件',action=True).rect; ys=track_button(out,series,finish); finish_y=ys[-1]['glyphY']; delta=new['surface']['draftRect'][1]-base_y; start_y=finish_y-(finish[1]-y)
                mid=[r for r in ys if r['ms']>=series['injectionCommandStartMs'] and r['glyphY'] is not None and start_y+2<r['glyphY']<finish_y-2]; result['composer']={'welcomeDraftY':base_y,'activeDraftY':new['surface']['draftRect'][1],'delta':delta,'initialButtonRect':list(add.rect),'finalButtonRect':list(finish),'samples':ys,'intermediateYs':sorted({r['glyphY'] for r in mid})}
                need(delta>70 and abs(delta-(finish[1]-y))<5 and len(result['composer']['intermediateYs'])>=4 and mid[-1]['ms']-mid[0]['ms']>45,'No progressive docking of the actual composer')
            m.rename(ui,ident,spec[k]['title']); ui.put('消息草稿',spec[k]['prompt']); counters(stage('draft-'+k,False),i+1,i); ui.click('发送')
            host.until('durable completed turn',lambda s:any(r['id']==ident and any(e.get('reason')=='completed' for e in r['events']) for r in s['sessions'])); ui.wait('actual owned reply',lambda:m.surface(ui,spec)['markerRects'][k]['reply']); ui.active(ident,spec[k]['title']); counters(stage('ready-'+k),i+1,i+1)
        refs={k:stages['ready-'+k]['surface'] for k in spec}; coords={k:{'heading':v['headingRect'],**{t:v['markerRects'][k][t][0] for t in ('prompt','reply')}} for k,v in refs.items()}; regions={key:m.union(*(m.region(coords[k][key],limit=290,pad=3,extra=14) for k in ('a','b'))) for key in coords['a']}
        baseline=m.disk(host)
        for initial,target,reduced in [('b','a',False),('a','b',False),('b','a',True)]:
            if reduced:
                ui.click('桌面菜单'); ui.click('外观'); ui.click('减少会话切换动画'); need(ui.find('减少会话切换动画').states&_CHECKED,'Motion preference did not change'); ui.click('完成'); ui.absent('减少会话切换动画')
            label=('reduced-' if reduced else '')+initial+'-to-'+target; ui.active(ids[initial],spec[initial]['title']); row=ui.find('打开会话：'+spec[target]['title'],action=True); need(m.row_has_id(ui,row.name,ids[target]),'Sidebar identity mismatch'); series=px.click_series(out,label,row,regions); motion[label]=series
            ui.active(ids[target],spec[target]['title']); cur=stage(label); counters(cur,2,2); s=cur['surface']; need(all(s['markerRects'][target][key] and not s['markerRects'][initial][key] for key in ('reply','prompt')) and cur['host']==baseline,'Wrong transcript identity or an unsolicited host mutation'); checked={key:fade(out,series,key,coords[target][key]) for key in regions}; result.setdefault('switches',{})[label]=checked
            for key,v in checked.items():
                mids=v['incomingSamples']; need(not mids if reduced else len({(r['dy'],r['contrast']) for r in mids})>=2, label+': unexpected translated incoming ink in '+key)
        first_pid=ui.main.pid; ui.stop(ui.main); ui.main=None; ui.start(); ui.click('桌面菜单'); ui.click('外观'); restored=bool(ui.find('减少会话切换动画').states&_CHECKED); need(restored and ui.main.pid!=first_pid,'Motion preference did not survive a new process'); result['reducedMotionAfterRestart']={'oldPid':first_pid,'newPid':ui.main.pid,'checked':restored}; ui.click('完成')
        result['finalHost']=m.disk(host); need(result['finalHost']==baseline,'Restart or idle mutated DSH state')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('scope','helper','app','artifacts'): p.add_argument('--'+name,required=True,type=Path)
    p.add_argument('--worker',action='store_true',help=argparse.SUPPRESS); a=p.parse_args(); os.umask(0o077)
    for name in ('scope','helper','app'): setattr(a,name,getattr(a,name).resolve(strict=True))
    out=a.artifacts.resolve()
    if not a.worker:
        out.mkdir(parents=True,exist_ok=True); out=Path(tempfile.mkdtemp(prefix='welcome-',dir=out)); print('F013 evidence:',out,flush=True)
        env={k:str(ROOT/k) for k in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR')}; env.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',QT_QUICK_CONTROLS_STYLE='Fusion',DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/w13/no-system-bus',W1_WELCOME_PARENT_NET=os.readlink('/proc/self/ns/net'),W1_WELCOME_PARENT_MNT=os.readlink('/proc/self/ns/mnt'))
        shell='mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; mkdir -m700 /tmp/w13 "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"; cd /tmp/w13; exec dbus-run-session -- "$@"'
        sp.run(['unshare','--user','--map-root-user','--net','--mount','--propagation','private','--pid','--fork','--mount-proc','--kill-child=SIGKILL','sh','-ec',shell,'welcome',sys.executable,'-B',Path(__file__).resolve(),'--worker','--app',a.app,'--helper',a.helper,'--scope',a.scope,'--artifacts',out],env=env,check=True,timeout=130); return
    need(Path.cwd()==ROOT and Path(os.environ['HOME']).parent==ROOT and not out.stat().st_mode&0o077 and not any(k in os.environ for k in ('DISPLAY','WAYLAND_DISPLAY')),'Not a private worker'); need(all(os.readlink('/proc/self/ns/'+n)!=os.environ['W1_WELCOME_PARENT_'+n.upper()] for n in ('net','mnt')) and {i['ifname'] for i in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'},'Refusing public network or inherited mount')
    sys.path.insert(0,str(a.scope)); m=importlib.import_module('welcome-ui')
    with a.app.open('rb') as stream: identity=hashlib.file_digest(stream,'sha256').hexdigest()
    result={'feature':'F013','status':'incomplete','desktopSha256':identity,'entry':'--chat','privateX11':True,'loopbackOnly':True}
    with ExitStack() as stack:
        host=m.Observer(ROOT/'host',stack,a.scope/'welcome-host.mjs'); m.boot_display(stack,ROOT); work=ROOT/'gui'; work.mkdir(mode=0o700); m._private_environment(work); ui=m.Chat(a.app,a.helper,work,{},host.ready,out); stack.callback(ui.close)
        try:
            journey(a,out,ui,host,m,result); result['status']='passed'
        except Exception as e:
            result['error']={'type':type(e).__name__,'message':str(e)[:400]}
            if ui.main and ui.main.poll() is None:
                result['atFailure']=m.surface(ui,host.ready['examples']); m.picture(ui,'failure',ui.main_window())
            raise
        finally: save(out/'result.json',result)


if __name__=='__main__': main()
