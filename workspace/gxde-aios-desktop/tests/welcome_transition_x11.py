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


def track_button(out, series, initial, final):
    """Track the settled paperclip's ink at both observed card widths, allowing subpixel rendering."""
    key = 'button'
    sx, sy, sw, sh = series['regions'][key]
    size = 22
    lanes = sorted({x-sx+(w-size)//2 for x, _, w, _ in (initial, final)})
    x, y, w, h = final
    left, top = x-sx+(w-size)//2, y-sy+(h-size)//2
    need(0 <= lanes[0] <= lanes[-1] <= sw-size and 0 <= top <= sh-size, 'Attachment icon outside the recorded area')
    settled = image(out, series, key, series['timeline'][-1][key])
    patch = settled.crop((left, top, left+size, top+size))
    bg = Counter(patch.tobytes()).most_common(1)[0][0]
    lut = [255 if abs(c-bg)>52 else 0 for c in range(256)]
    def rows(gray):
        bits = gray.point(lut, '1').tobytes()
        stride = (size+7)//8
        return [int.from_bytes(bits[i:i+stride], 'big') for i in range(0,len(bits),stride)]
    needle = rows(patch)
    area = sum(row.bit_count() for row in needle)
    box = need(patch.point(lut).getbbox(), 'Settled attachment icon has no ink')
    need(box[2]-box[0]>=6 and box[3]-box[1]>=6, 'No legible attachment icon in the real button')
    positions = {}
    for frame in series['files'][key]:
        shot = image(out, series, key, frame['view'])
        best, at = 0, None
        for lane in lanes:
            strip = rows(shot.crop((lane,0,lane+size,sh)))
            counts = [row.bit_count() for row in strip]
            ink = sum(counts[:size])
            for offset in range(sh-size+1):
                if offset: ink += counts[offset+size-1] - counts[offset-1]
                if min(ink,area) < .72*max(ink,area): continue
                overlap = sum((mask & strip[offset+j]).bit_count() for j,mask in enumerate(needle))
                score = overlap / (ink+area-overlap)
                if score > best: best, at = score, sy+offset+box[1]
        if best >= .72: positions[frame['view']] = at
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
    spec=host.ready['examples']; folder=host.ready['folder']; code='代码 · '+Path(folder).name
    result.update(stages={},motion={},ids={},beforeClient=m.disk(host),specimens=spec)
    stages=result['stages']; motion=result['motion']; ids=result['ids']; need(not result['beforeClient']['sessions'],'Host must start empty')
    ui.start(); xid=ui.window(ui.main.pid,'GXDE AIOS · 桌面工作台',8,25,1380,910); result['window']={'pid':ui.main.pid,'xid':xid}
    def surface():
        view=m.surface(ui,spec)
        nodes=ui.nodes(); pane=next((n for n in nodes if n.name=='收起会话' and 'Action' in n.interfaces),None)
        if pane is None: return view
        left=pane.rect[0]; in_pane=lambda n:n.rect[0]>=left-2
        titles=[n for n in nodes if in_pane(n) and (n.name.startswith('当前会话：') or n.name in ('聊天','代码工作区'))]
        if len(titles)==1: view.update(heading=titles[0].name,headingRect=list(titles[0].rect))
        view['selectedTitles']=[n.name.removeprefix('当前会话：') for n in titles if n.name.startswith('当前会话：')]
        for key,example in spec.items():
            view['markerRects'][key]={k:[list(n.rect) for n in nodes if in_pane(n) and n.name!='消息草稿' and example[k] in (n.text,n.name)] for k in ('prompt','reply')}
        return view
    def stage(name, shot=True):
        view=surface(); host_state=m.disk(host); facts={'surface':view,'host':host_state,'counts':m.counts(host_state)}
        if shot: facts['screen']=m.picture(ui,name,xid)
        stages[name]=facts; return facts
    def counters(facts, n, turns):
        c=facts['counts']; need([c[k] for k in ('sessions','createPosts')]==[n]*2 and [c[k] for k in ('promptPosts','durableUserMessages','modelRequests','completedTurns')]==[turns]*4 and c['toolCalls']==0, 'Unexpected create/send/model effects: '+str(c))
    def central(s,text):
        return text in s['centerLabels'] and s['heading']==('聊天' if text==CHAT else '代码工作区') and s['centerNew'] and not s['selectedTitles']
    ui.wait('central Chat welcome',lambda:central(surface(),CHAT)); first=stage('chat-home'); counters(first,0,0)
    need(first['surface']['activePid']==ui.main.pid and ICON in first['surface']['centerLabels'],'Chat brand is not in the front window')
    rect=ui.find(ICON).rect; wx,wy,ww,wh=first['screen']['rootRect']; ix,iy,iw,ih=rect
    with Image.open(out/first['screen']['image']) as full:
        colors=Counter(full.convert('RGB').crop((ix-wx,iy-wy,ix-wx+iw,iy-wy+ih)).getdata()); need(colors[(35,95,99)]>iw*ih*.12 and colors[(226,250,255)]>10,'Brand surface lacks the shipped background and speech mark')
    result['brand']={'rect':list(rect),'brandPixels':colors[(35,95,99)],'speechMarkPixels':colors[(226,250,255)]}
    ui.open_desktop_route('工作区操作','新建工作区…'); m.set_field(ui,ui.find('主机工作区路径'),folder); ui.click('确认'); host.until('one actual workspace registration',lambda s:any(v['method']=='workspace/create' and v['status']==200 for v in s['wire']))
    ui.wait('directory in central Code welcome',lambda:central(surface(),code)); home=stage('code-home'); counters(home,0,0); need(ICON not in home['surface']['centerLabels'] and CHAT not in home['surface']['centerLabels'],'Code hero did not replace Chat hero')
    with ExitStack() as frames:
        px=m.Pixels(first['screen']['rootRect']); frames.callback(px.close)
        for i,k in enumerate(('a','b')):
            if not i:
                add=ui.find('添加文件',action=True); x,y,w,h=add.rect; stripe=[wx,y-4,x+w-wx+4,wy+wh-y+3]; base_y=home['surface']['draftRect'][1]
                matches=[n for n in ui.nodes() if n.name=='新建会话' and n.enabled and 'Action' in n.interfaces and list(n.rect) in home['surface']['centerNew']]; need(len(matches)==1,'No unique central new-session action'); ui.click_point(matches[0])
            else: ui.click('新建会话')
            confirm=ui.find('确认',action=True); counters(stage('confirm-'+k,False),i,i)
            if not i: motion['welcome-to-session']=px.click_series(out,'welcome-to-session',confirm,{'button':stripe})
            else: ui.click_point(confirm)
            native=host.until('exactly one newly created session',lambda s:len(s['sessions'])==i+1 and all(v['status']==200 for v in s['wire'])); ident,=set(r['id'] for r in native['sessions'])-set(ids.values()); ids[k]=ident; ui.active(ident); new=stage('new-'+k); counters(new,i+1,i)
            if not i:
                series=motion['welcome-to-session']; finish=ui.find('添加文件',action=True).rect; ys=track_button(out,series,add.rect,finish); finish_y=ys[-1]['glyphY']; delta=new['surface']['draftRect'][1]-base_y; start_y=finish_y-(finish[1]-y)
                mid=[r for r in ys if r['ms']>=series['injectionCommandStartMs'] and r['glyphY'] is not None and start_y+2<r['glyphY']<finish_y-2]; result['composer']={'welcomeDraftY':base_y,'activeDraftY':new['surface']['draftRect'][1],'delta':delta,'initialButtonRect':list(add.rect),'finalButtonRect':list(finish),'samples':ys,'intermediateYs':sorted({r['glyphY'] for r in mid})}
                need(delta>70 and abs(delta-(finish[1]-y))<5 and len(result['composer']['intermediateYs'])>=4 and mid[-1]['ms']-mid[0]['ms']>45,'No progressive docking of the actual composer')
            title=ui.active(ident); row=ui.find('打开会话：'+title,action=True)
            actions=[node for node in ui.nodes() if node.name=='会话操作' and node.enabled and m.inside(row.rect,m.center(node.rect))]
            need(len(actions)==1,'Expected one menu on the selected session'); ui.click_point(actions[0]); ui.click_menu_item('重命名…')
            m.set_field(ui,ui.find('名称'),spec[k]['title']); ui.click('确认'); ui.active(ident,spec[k]['title'])
            ui.put('消息草稿',spec[k]['prompt']); counters(stage('draft-'+k,False),i+1,i); ui.click('发送')
            host.until('durable completed turn',lambda s:any(r['id']==ident and any(e.get('reason')=='completed' for e in r['events']) for r in s['sessions'])); ui.wait('actual owned reply',lambda:surface()['markerRects'][k]['reply']); ui.active(ident,spec[k]['title']); counters(stage('ready-'+k),i+1,i+1)
        refs={k:stages['ready-'+k]['surface'] for k in spec}; coords={k:{'heading':v['headingRect'],**{t:v['markerRects'][k][t][0] for t in ('prompt','reply')}} for k,v in refs.items()}; regions={key:m.union(*(m.region(coords[k][key],limit=290,pad=3,extra=14) for k in ('a','b'))) for key in coords['a']}
        baseline=m.disk(host)
        for initial,target,reduced in [('b','a',False),('a','b',False),('b','a',True)]:
            if reduced:
                ui.open_desktop_route('桌面菜单','外观'); ui.click('减少会话切换动画'); need(ui.find('减少会话切换动画').states&_CHECKED,'Motion preference did not change'); ui.click('完成'); ui.absent('减少会话切换动画')
            label=('reduced-' if reduced else '')+initial+'-to-'+target; ui.active(ids[initial],spec[initial]['title']); row=ui.find('打开会话：'+spec[target]['title'],action=True); need(m.row_has_id(ui,row.name,ids[target]),'Sidebar identity mismatch'); series=px.click_series(out,label,row,regions); motion[label]=series
            ui.active(ids[target],spec[target]['title']); cur=stage(label); counters(cur,2,2); s=cur['surface']; need(all(s['markerRects'][target][key] and not s['markerRects'][initial][key] for key in ('reply','prompt')) and cur['host']==baseline,'Wrong transcript identity or an unsolicited host mutation'); checked={key:fade(out,series,key,coords[target][key]) for key in regions}; result.setdefault('switches',{})[label]=checked
            for key,v in checked.items():
                mids=v['incomingSamples']; need(not mids if reduced else len({(r['dy'],r['contrast']) for r in mids})>=2, label+': unexpected translated incoming ink in '+key)
        first_pid=ui.main.pid; ui.stop(ui.main); ui.main=None; ui.start(); ui.open_desktop_route('桌面菜单','外观'); restored=bool(ui.find('减少会话切换动画').states&_CHECKED); need(restored and ui.main.pid!=first_pid,'Motion preference did not survive a new process'); result['reducedMotionAfterRestart']={'oldPid':first_pid,'newPid':ui.main.pid,'checked':restored}; ui.click('完成')
        result['finalHost']=m.disk(host); need(result['finalHost']==baseline,'Restart or idle mutated DSH state')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('scope','helper','app','artifacts'): p.add_argument('--'+name,required=True,type=Path)
    p.add_argument('--qml-import',type=Path,help='Qt import root of the installed GXTK7 module')
    p.add_argument('--worker',action='store_true',help=argparse.SUPPRESS); a=p.parse_args(); os.umask(0o077)
    for name in ('scope','helper','app'): setattr(a,name,getattr(a,name).resolve(strict=True))
    out=a.artifacts.resolve()
    if not a.worker:
        out.mkdir(parents=True,exist_ok=True); out=Path(tempfile.mkdtemp(prefix='welcome-',dir=out)); print('F013 evidence:',out,flush=True)
        env={k:str(ROOT/k) for k in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR')}; env.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',QT_QUICK_CONTROLS_STYLE='Fusion',DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/w13/no-system-bus',W1_WELCOME_PARENT_NET=os.readlink('/proc/self/ns/net'),W1_WELCOME_PARENT_MNT=os.readlink('/proc/self/ns/mnt'))
        if a.qml_import:
            imports=a.qml_import.resolve(strict=True)
            (imports/'QtQuick/Controls/Gxde/qmldir').resolve(strict=True)
            env['QML_IMPORT_PATH']=str(imports)
        shell='mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; mkdir -m700 /tmp/w13 "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"; cd /tmp/w13; exec dbus-run-session -- "$@"'
        sp.run(['unshare','--user','--map-root-user','--net','--mount','--propagation','private','--pid','--fork','--mount-proc','--kill-child=SIGKILL','sh','-ec',shell,'welcome',sys.executable,'-B',Path(__file__).resolve(),'--worker','--app',a.app,'--helper',a.helper,'--scope',a.scope,'--artifacts',out],env=env,check=True,timeout=130); return
    need(Path.cwd()==ROOT and Path(os.environ['HOME']).parent==ROOT and not out.stat().st_mode&0o077 and not any(k in os.environ for k in ('DISPLAY','WAYLAND_DISPLAY')),'Not a private worker'); need(all(os.readlink('/proc/self/ns/'+n)!=os.environ['W1_WELCOME_PARENT_'+n.upper()] for n in ('net','mnt')) and {i['ifname'] for i in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'},'Refusing public network or inherited mount')
    from attachments.verify import boot_display
    from attachments.desktop import _private_environment
    sys.path.insert(0,str(a.scope)); m=importlib.import_module('welcome-ui')
    with a.app.open('rb') as stream: identity=hashlib.file_digest(stream,'sha256').hexdigest()
    result={'feature':'F013','status':'incomplete','desktopSha256':identity,'entry':'--chat','privateX11':True,'loopbackOnly':True}
    with ExitStack() as stack:
        host=m.Observer(ROOT/'host',stack,a.scope/'welcome-host.mjs')
        boot_display(stack,ROOT,isolated_socket_dir=True)
        work=ROOT/'gui'; work.mkdir(mode=0o700); _private_environment(work)
        ui=m.Chat(a.app,a.helper,work,{},host.ready,out); stack.callback(ui.close)
        # The observer reads Chinese captions; isolate the application locale from the test host.
        ui.env.update(LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8", LANGUAGE="zh_CN")
        try:
            journey(a,out,ui,host,m,result); result['status']='passed'
        except Exception as e:
            result['error']={'type':type(e).__name__,'message':str(e)[:400]}
            if (work / "desktop.stderr").is_file():
                result["desktopErrors"]=[line for line in (work / "desktop.stderr").read_text(errors="replace").splitlines() if "qrc:/" in line or "QQmlApplicationEngine" in line][-16:]
            if "window" in result and ui.main and ui.main.poll() is None:
                m.picture(ui, "failure", result["window"]["xid"])
            raise
        finally: save(out/'result.json',result)


if __name__=='__main__': main()
