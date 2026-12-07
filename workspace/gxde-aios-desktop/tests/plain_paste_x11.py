#!/usr/bin/env python3
"""F017: actual paste input, caret/selection readback, and independent DSH receipts."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = Path('/tmp/f017')


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def file_sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def worker(args, out):
    from PIL import ImageGrab
    sys.path.insert(0, str(args.scope))
    from lifecycle import Chat, Observer, GUARD, boot_display, _private_environment, _run, require, stop
    from attachments.verify import line
    require(Path.cwd()==ROOT and Path(os.environ['HOME']).parent==ROOT and not (ROOT.stat().st_mode & 0o077), 'Expected private HOME')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ and os.readlink('/proc/self/ns/net')!=os.environ['GXDE_LIFECYCLE_OUTER_NET'], 'Refusing inherited display or network')
    require({r['ifname'] for r in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'}, 'Expected loopback only')
    result = {'status':'incomplete','feature':'F017','appSha256':file_sha(args.app),'helperSha256':file_sha(args.helper),'cases':{},'privateX11':True,'loopbackOnly':True}
    with ExitStack() as stack:
        boot_display(stack,ROOT)
        work=ROOT/'gui'; work.mkdir(mode=0o700); _private_environment(work)
        host=Observer(ROOT/'host',stack); ui=Chat(args.app,args.helper,work,{},host.ready,out); stack.callback(ui.close)
        try:
            ui.start(); ident=host.ready['guard']; ui.choose(ident,GUARD); result['sessionId']=ident
            # Only real physical input changes the editor. AT-SPI operations below are read-only.
            def editor_handle():
                ax=ui.accessibility; pending=[ax._root(ui.main.pid)]; seen=set()
                while pending:
                    bus,path=pending.pop()
                    if (bus,path) in seen: continue
                    seen.add((bus,path)); require(len(seen)<1800,'Unexpected private widget tree')
                    if ax._call(bus,path,'org.freedesktop.DBus.Properties','Get','org.a11y.atspi.Accessible','Name')=='消息草稿': return bus,path
                    pending.extend((str(b) or bus,str(p)) for b,p in ax._call(bus,path,'org.a11y.atspi.Accessible','GetChildren') if not str(p).endswith('/null'))
                raise AssertionError('Missing native editor')
            bus,path=editor_handle(); ax=ui.accessibility; iface='org.a11y.atspi.Text'
            def read_editor():
                prop=lambda name:int(ax._call(bus,path,'org.freedesktop.DBus.Properties','Get',iface,name))
                text=str(ax._call(bus,path,iface,'GetText',ax.dbus.Int32(0),ax.dbus.Int32(prop('CharacterCount'))))
                selections=int(ax._call(bus,path,iface,'GetNSelections'))
                ranges=[list(map(int,ax._call(bus,path,iface,'GetSelection',ax.dbus.Int32(i)))) for i in range(selections)]
                return {'text':text.replace('\u2029','\n'),'caret':prop('CaretOffset'),'selection':ranges}
            def counters(key):
                v=host.observe(); save(out/(key+'-host.json'),v)
                return {'prompts':sum(r['path']=='/api/session/prompt' for r in v['wire']),
                        'userMessages':sum(e['type']=='user/message' for es in v['events'].values() for e in es),
                        'modelPreparations':len(v['prepared']),'modelReceipts':len(v['calls']),
                        'sessions':len(v['inventory']),'running':any(r['running'] for r in v['inventory'])}
            zero={'prompts':0,'userMessages':0,'modelPreparations':0,'modelReceipts':0,'sessions':1,'running':False}
            result['baseline']=counters('before'); require(result['baseline']==zero,'Not an idle one-session host')
            for key,base,at,replace,text in (
                ('shortcut','left:right',5,0,'  青山\t键盘  粘贴\n第二行  \n'),
                ('toolbar','headMARKtail',4,4,'按钮  星灯\n\t保留尾空格  ')):
                raw=text.encode(); sample=out/(key+'-offered.txt'); sample.write_bytes(raw)
                with ExitStack() as offer:
                    peer=sp.Popen([args.helper,'--offer-text',sample],env=ui.env,stdout=sp.PIPE,stderr=sp.DEVNULL);offer.callback(stop,peer)
                    require(line(peer.stdout.fileno(),5)=='ready','Test Qt process does not own the private clipboard')
                    independent=lambda:sp.check_output([args.helper,'--read-clipboard'],env=ui.env,timeout=4)
                    require(independent()==raw,'Independent input clipboard bytes differ')
                    ui.put('消息草稿',base); ui.key('ctrl+Home');
                    for _ in range(at): ui.key('Right')
                    for _ in range(replace): ui.key('shift+Right')
                    initial=read_editor(); require(initial['text']==base and initial['caret']==at+replace,'Physical caret setup failed')
                    if replace: require(initial['selection']==[[at,at+replace]],'Physical selection setup failed')
                    else: require(not initial['selection'],'Unexpected selection before insert')
                    if key=='shortcut': ui.key('ctrl+v')
                    else: ui.open_desktop_route('添加', '粘贴')
                    expected=base[:at]+text+base[at+replace:]; expected_caret=at+len(text)
                    def matches():
                        v=read_editor(); return v if v['text']==expected and v['caret']==expected_caret and not v['selection'] else None
                    actual=ui.wait('exact draft and caret after '+key,matches,5); edit=ui.find('消息草稿'); ui.find('发送',action=True)
                    x,y,w,h=edit.rect; png=out/(key+'-draft.png');
                    with ImageGrab.grab(bbox=(x,y,x+w,y+h),xdisplay=os.environ['DISPLAY']) as screen: screen.save(png)
                    require(any(n.name=='消息草稿' for n in ui.nodes()) and not any(n.name.startswith('预览草稿附件：') for n in ui.nodes()),'Plain paste created an attachment')
                    ui.click_point(edit); ui.key('ctrl+a'); ui.key('ctrl+c')
                    readback=ui.wait('clipboard contains complete edited draft, not offered fragment',lambda:(v if (v:=independent())==expected.encode() else None),4)
                    copied=out/(key+'-copied-draft.txt');copied.write_bytes(readback)
                    state=counters(key); require(state==zero,'Pasting submitted a prompt or changed the host')
                    result['cases'][key]={'source':sample.name,'sourceSha256':file_sha(sample),'clipboardOwnerPid':peer.pid,'before':initial,'after':actual,'expectedCaret':expected_caret,'readback':copied.name,'readbackSha256':file_sha(copied),'screenshot':png.name,'screenshotSha256':file_sha(png),'host':state}
            time.sleep(.8); ui.active(ident,GUARD); result['settled']=counters('settled');require(result['settled']==zero,'Deferred paste submission')
            result['status']='passed'
        finally:
            save(out/'result.json',result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('app','helper','scope','artifacts'): parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS); args=parser.parse_args(); os.umask(0o077)
    for k in ('app','helper','scope'): setattr(args,k,getattr(args,k).resolve(strict=True))
    args.artifacts=args.artifacts.resolve()
    if args.worker:
        worker(args,args.artifacts);return
    args.artifacts.mkdir(parents=True,exist_ok=True);out=Path(tempfile.mkdtemp(prefix='paste-',dir=args.artifacts));print('F017 evidence:',out,flush=True)
    env={k:str(ROOT/k) for k in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR')}
    env.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',LC_ALL='C.UTF-8',GXDE_LIFECYCLE_OUTER_NET=os.readlink('/proc/self/ns/net'),DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/f017/no-system-bus',QT_QUICK_CONTROLS_STYLE='Fusion',DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true')
    shell='mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; mkdir -m700 /tmp/f017 "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"; cd /tmp/f017; exec dbus-run-session -- "$@"'
    sp.run(['unshare','--user','--map-root-user','--net','--mount','--propagation','private','--pid','--fork','--mount-proc','--kill-child=SIGKILL','sh','-ec',shell,'paste',sys.executable,'-B',Path(__file__).resolve(),'--worker','--app',args.app,'--helper',args.helper,'--scope',args.scope,'--artifacts',out],env=env,check=True,timeout=82)


if __name__=='__main__': main()
