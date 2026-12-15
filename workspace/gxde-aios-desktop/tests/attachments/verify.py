#!/usr/bin/env python3
"""Real Qt cross-window acceptance. The outer process never opens a display or a bus."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def load(path):
    return json.loads(path.read_bytes())


def records(path):
    # W3 appends complete rows synchronously; ignore an in-flight partial last line.
    with path.open('rb') as stream:
        return [json.loads(row) for row in stream if row.endswith(b'\n')]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_fixture(directory):
    spec = load(directory / 'input.json')
    image = directory / spec['image']['file']
    raw, utf8 = image.read_bytes(), (directory / spec['text']['file']).read_bytes()
    for data, item in ((raw,spec['image']), (utf8,spec['text'])):
        require(len(data) == item['bytes'] and digest(data) == item['sha256'], 'Shared fixture length/digest differs from input.json')
    return {'png': image, 'text': utf8.decode('utf-8'), 'mime': spec['image']['mediaType'], 'sha256': digest(raw)}


class ReceiverEvidence:
    """Compare actual wire entry, committed user event, and model reception separately."""
    required = {'staged','restored','preview-closed','picker-cancelled','draft','unsupported','delivered','missing','provider-error'}
    def __init__(self, directory, fixture, host, artifacts):
        self.directory, self.fixture, self.host, self.artifacts = directory, fixture, host, artifacts
        self.stages = []
        self.check('baseline')

    def counts(self):
        wire = [r for r in records(self.directory/'wire.jsonl') if r['phase']=='request']
        events = records(self.directory/'native-events.jsonl')
        received = records(self.directory/'receive.jsonl')
        users = [r for r in events if r['kind']=='session-event' and r['type']=='user/message']
        require(all(isinstance(r.get('source'),dict) and r['source'].get('kind') for r in users), 'W3 host must distinguish native user prompts from injected context')
        submitted = [r for r in users if r['source']['kind']=='user']
        ids = {r['source'].get('rpcId') for r in submitted}
        require(None not in ids and '' not in ids and len(ids)==len(submitted), 'Missing or repeated native user request ID')
        return {'promptHttp':sum(r['path']=='/api/session/prompt' for r in wire),
                'uploadHttp':sum(r['path'] in ('/api/session/uploadFileBinary','/api/fileUploads/upload') for r in wire),
                'userRecords':len(users),'committedPrompts':len(submitted),
                'modelRequests':len(received)}, events, received

    def check(self, stage):
        seen = {row['stage'] for row in self.stages}
        require(stage in self.required | {'baseline','before-send','final'}, f'Unknown UI checkpoint {stage}')
        prev = self.stages[-1] if self.stages else dict.fromkeys(('promptHttp','uploadHttp','userRecords','committedPrompts','modelRequests'),0)
        now, events, received = self.counts()
        delta = {k:n-prev[k] for k,n in now.items()}
        require(delta['uploadHttp']==0, f'{stage}: inline image was uploaded as a file')
        if stage in ('delivered','provider-error'):
            success = stage=='delivered'
            require('draft' in seen and stage not in seen and (success or 'delivered' in seen), 'Missing explicit independent draft or success stage')
            require(delta['promptHttp']==1 and delta['committedPrompts']==1 and delta['modelRequests']==1,
                    f'{stage}: expected one prompt HTTP, one user-sourced RPC and one actual model request: {delta}')
            expected_count = 1 if success else 2
            require(len(received)==expected_count, 'Duplicate or cross-session model request')
            row = received[-1]; target = self.host['sessions']['vision']['id']
            require(row['status']==('accepted' if success else 'provider-rejected') and row['route']=='target' and row['sessionId']==target,'Receiver outcome or destination mismatch')
            user_events = [r for r in events if r['kind']=='session-event' and r['type']=='user/message' and r['source']['kind']=='user']
            require([r['sessionId'] for r in user_events]==[target]*expected_count, 'User submitted another session or duplicate request')
            prepared = [r for r in events if r['kind']=='model-prepared']
            require(len(prepared)==expected_count and all(p['sessionId']==target and p['model']==row['model'] for p in prepared), 'DSH model preparation and actual receiver identity disagree')
            # DSH may place a separate runtime-context user message AFTER this prompt.
            # On the second turn the first user message is also present in provider history:
            # an intact historical attachment cannot satisfy the new submission.
            matches=[p for p in row['content'] if p['type']=='text' and row['texts'][p['textIndex']].encode()==self.fixture['text'].encode()]
            indices=sorted({p['messageIndex'] for p in matches})
            require(len(indices)==len(matches)==expected_count, f'{stage}: missing or duplicate complete user text across submitted turns: {indices}')
            last_message=indices[-1]
            parts=[p for p in row['content'] if p['messageIndex']==last_message]
            images=[p for p in parts if p['type']=='image']
            require(len(images)==1, 'Missing or duplicated original in the submitted user message')
            img = row['images'][images[0]['imageIndex']]; actual = (self.directory / img['file']).resolve(strict=True)
            require(actual.is_relative_to(self.directory/'received'), 'Receiver output outside its private directory')
            payload = actual.read_bytes(); expected = self.fixture['png'].read_bytes()
            require(img['mediaType']==self.fixture['mime'] and payload==expected and len(payload)==img['byteLength'] and digest(payload)==img['sha256']==self.fixture['sha256'],
                    f'Original mismatch: receiver {img["mediaType"]}, {len(payload)} bytes, {digest(payload)}')
            texts = [p for p in parts if p['type']=='text' and row['texts'][p['textIndex']].encode()==self.fixture['text'].encode()]
            require(len(texts)==1 and texts[0]['partIndex']<images[0]['partIndex'], 'Exact text must precede the original image in the same user message')
            utf8 = row['texts'][texts[0]['textIndex']].encode()
            name = 'model-received' if success else 'provider-rejected'
            (self.artifacts/(name+'.png')).write_bytes(payload)
            (self.artifacts/(name+'.txt')).write_bytes(utf8)
            result = {'sessionId':target,'nativeRequestId':user_events[-1]['source']['rpcId'],'model':row['model'],'attribution':row['attribution'],'receiverOutcome':row['status'],
                      'userMessageIndex':last_message,'imageBytes':len(payload),'mediaType':img['mediaType'],'imageSha256':digest(payload),
                      'textBytes':len(utf8),'textSha256':digest(utf8)}
            if success: self.delivery=result
            else: self.rejection=result
        elif stage=='unsupported':
            # A known non-vision route fails locally. When the catalog withholds modalities,
            # stock DSH may return the authoritative rejection to ONE explicit prompt request.
            require(delta['promptHttp'] in (0,1) and delta['modelRequests']==0 and delta['userRecords']==0,
                    f'Unsupported route queued or executed the image prompt: {delta}')
        else:
            require(not any(delta.values()), f'{stage}: local preview, draft or failure caused outbound delivery: {delta}')
        self.stages.append({'stage':stage, **now})
        print(stage, json.dumps(now,separators=(',',':')), flush=True)

    def finish(self, ui):
        self.check('final')
        require(self.required.issubset({r['stage'] for r in self.stages}), 'Missing a required GUI checkpoint')
        require(self.stages[-1]['modelRequests']==2, 'Expected precisely one successful call and one deliberately refused call')
        require(isinstance(ui,dict) and ui, 'No observed visible user-path evidence')
        # Independent, metadata-only observations. Never export ready.json, a cookie or a launch URL.
        for name in ('native-events.jsonl','wire.jsonl'):
            shutil.copyfile(self.directory/name,self.artifacts/name)
        receives = [{k:r[k] for k in ('sessionId','route','model','status','attribution','userMessageCount','content','images')}
                    for r in records(self.directory/'receive.jsonl')]
        (self.artifacts/'model-requests.json').write_text(json.dumps(receives,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        summary = {'display':'private Xvfb / xcb', 'network':'isolated namespace; loopback only', 'run':self.artifacts.name,
                   'sessions':self.host['sessions'], 'stages':self.stages, 'delivery':self.delivery,'providerRefusal':self.rejection,'ui':ui}
        encoded = json.dumps(summary,ensure_ascii=False,indent=2)
        require('token=' not in encoded and 'dsh-auth-' not in encoded, 'Private login data must not be written to evidence')
        (self.artifacts/'result.json').write_text(encoded+'\n',encoding='utf-8')


def stop(process, *, report_timeout=False):
    if process.poll() is None:
        process.terminate()
        try: process.wait(timeout=2)
        except sp.TimeoutExpired:
            process.kill()
            process.wait()
            if report_timeout:
                raise


def line(fd, timeout):
    deadline=time.monotonic()+timeout
    data=bytearray()
    while b'\n' not in data:
        require(bool(select.select([fd],[],[],max(0,deadline-time.monotonic()))[0]),'Private service startup timed out')
        chunk=os.read(fd,4096)
        require(chunk and len(data)+len(chunk)<=8192,'Private service closed or sent an invalid readiness line')
        data.extend(chunk)
    return bytes(data).split(b'\n',1)[0].decode().strip()


def boot_display(stack, root, *, isolated_socket_dir=False, screen_size=(1600, 1000)):
    # Wildcard-family Xauthority file created BEFORE the server listens. -displayfd chooses a free number.
    auth = root/'Xauthority'; cookie = secrets.token_bytes(16)
    def field(b): return struct.pack('!H',len(b))+b
    auth.write_bytes(struct.pack('!H',65535)+field(b'')+field(b'')+field(b'MIT-MAGIC-COOKIE-1')+field(cookie))
    # Keep the readiness pipe on stdout: an X server may close inherited auxiliary fds.
    argv = ['Xvfb', '-displayfd', '1', '-auth', str(auth), '-nolisten', 'tcp',
            '-screen', '0', f'{screen_size[0]}x{screen_size[1]}x24', '-dpi', '96', '-noreset']
    if isolated_socket_dir:
        argv.append('-nolock')  # Both abstract and filesystem sockets are private to this test.
    x = sp.Popen(argv, stdout=sp.PIPE)
    stack.callback(stop, x)
    number = line(x.stdout.fileno(), 16)
    require(number.isdecimal(), 'Xvfb did not allocate a private display')
    os.environ.update(DISPLAY=':'+number,XAUTHORITY=str(auth),GXDE_ATTACHMENT_XVFB_PID=str(x.pid))
    sp.run(['xdpyinfo'],check=True,stdout=sp.DEVNULL,timeout=4)
    wm = sp.Popen(['openbox','--sm-disable'],stdout=sp.DEVNULL,stderr=sp.DEVNULL); stack.callback(stop,wm)
    deadline=time.monotonic()+4
    while 'window id #' not in sp.check_output(['xprop','-root','_NET_SUPPORTING_WM_CHECK'],text=True):
        require(wm.poll() is None and time.monotonic()<deadline, 'Private window manager did not initialize');time.sleep(.04)
    bus = sp.Popen(['dbus-daemon','--session','--nofork','--nopidfile','--address=unix:path='+str(root/'access-bus'),'--print-address=1'],stdout=sp.PIPE)
    stack.callback(stop,bus); address=line(bus.stdout.fileno(),4)
    require(address.startswith('unix:path='+str(root/'access-bus')),'Invalid private accessibility bus')
    os.environ.update(AT_SPI_BUS_ADDRESS=address,QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1')
    sp.run(['xprop','-root','-f','AT_SPI_BUS','8s','-set','AT_SPI_BUS',address],check=True)


def worker(args, root):
    require(os.readlink('/proc/self/ns/net')!=os.environ['GXDE_OUTER_NETNS'],'Refusing to use the host network')
    require({r['ifname'] for r in json.loads(sp.check_output(['ip','-j','link','show']))}=={'lo'},'Private network is not loopback-only')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ,'Refusing an inherited display')
    require(Path(os.environ['HOME']).parent==root and os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:'),'Expected isolated HOME and D-Bus')
    from desktop import exercise
    with ExitStack() as stack:
        if args.scenario == 'image-save':
            from portal_image_save import exercise_image_save, private_mounts
            private_mounts(root)
            boot_display(stack, root, isolated_socket_dir=True)
            exercise_image_save(args, root)
            return
        boot_display(stack,root)
        if args.scenario == 'factory':
            from portal_factory import exercise_factory
            exercise_factory(args, root)
            return
        if args.scenario == 'links':
            from portal_links import exercise_extraction
            exercise_extraction(args, root)
            return
        if args.scenario == 'copy':
            from portal_copy import exercise_copy
            exercise_copy(args, root)
            return
        if args.scenario == 'words':
            from portal_words import exercise_words
            exercise_words(args, root)
            return
        receiver=root/'receiver';receiver.mkdir(mode=0o700)
        server=sp.Popen([args.node,args.receiver,receiver],cwd=root,stdin=sp.PIPE,stdout=sp.PIPE)
        def finish_server():
            server.stdin.close()
            try: server.wait(timeout=4)
            except sp.TimeoutExpired: stop(server)
        stack.callback(finish_server)
        require(line(server.stdout.fileno(),18)=='PORTAL_HOST_READY','Real W3 DSH host did not become ready')
        keyfile=receiver/'ready.json';require(keyfile.stat().st_mode & 0o077==0,'W3 login file is not owner-only')
        ready=load(keyfile); u=urlsplit(ready['launchUrl']);require(u.scheme=='http' and u.hostname=='127.0.0.1' and not u.username,'DSH must be loopback-only')
        sessions={key:{'id':ready[idkey],'title':ready['titles'][titlekey]} for key,idkey,titlekey in
                  [('vision','targetSessionId','target'),('other','otherSessionId','other'),('textOnly','textOnlySessionId','textOnly')]}
        require(len({s['id'] for s in sessions.values()})==3,'W3 fixture must provide distinct sessions')
        host={'sessions':sessions,'launchUrl':ready['launchUrl'],'replyText':ready['reply'],
              'providerErrorText':'Portal fixture rejected this request.',
              'rejectNext':lambda:(receiver/'reject-next-target').touch(exist_ok=False)}
        f=read_fixture(args.fixture); evidence=ReceiverEvidence(receiver,f,host,args.artifacts)
        work=root/'ui'; work.mkdir()
        if args.scenario == 'clipboard':
            from image_clipboard import exercise_image_paste
            exercise_image_paste(args, work, f, host, evidence.counts, receiver)
            return
        ui=exercise(args.app,args.source,work,f,host,evidence.check,args.artifacts)
        evidence.finish(ui)
        print('PASS: model receipt matches original image and UTF-8 text; evidence:',args.artifacts,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('app','source','artifacts'): p.add_argument('--'+k,type=Path,required=True)
    for k in ('node','receiver','fixture'): p.add_argument('--'+k,type=Path)
    p.add_argument('--qml-root', type=Path)
    p.add_argument('--bernese-dir', type=Path)
    p.add_argument('--scenario', choices=('portal', 'clipboard', 'links', 'copy', 'words', 'factory', 'download', 'image-save'), default='portal')
    args=p.parse_args(); os.umask(0o077)
    for k in ('app','source','node','receiver','fixture'):
        path=getattr(args,k)
        if path is not None: setattr(args,k,path.resolve(strict=True))
        elif args.scenario in ('portal','clipboard'): p.error('--'+k+' is required for '+args.scenario)
    if args.qml_root or args.bernese_dir:
        if args.scenario != 'words' or not (args.qml_root and args.bernese_dir):
            p.error('--qml-root and --bernese-dir must be supplied together for --scenario words')
        args.qml_root = args.qml_root.resolve(strict=True)
        args.bernese_dir = args.bernese_dir.resolve(strict=True)
    if args.scenario == 'download':
        # Its bounded-filesystem case also requires a private mount namespace.
        from portal_download import main as download_main
        raise SystemExit(download_main(['--app', str(args.app), '--source', str(args.source),
                                       '--artifacts', str(args.artifacts)]))
    mode=os.environ.get('GXDE_ATTACHMENT_WORKER','')
    if mode:
        root=Path(os.environ['GXDE_W4_PRIVATE_X']).resolve(strict=True)
        require(Path(os.environ['HOME']).resolve().parent==root and root.stat().st_mode&0o077==0,'Not a private worker')
        require(os.readlink('/proc/self/ns/net')!=os.environ['GXDE_OUTER_NETNS'],'Refusing the parent network namespace')
        if mode=='net':
            sp.run(['ip','link','set','lo','up'],check=True)
            os.environ['GXDE_ATTACHMENT_WORKER']='ui'
            os.execvp('dbus-run-session',['dbus-run-session','--',sys.executable,*sys.argv])
        require(mode=='ui','Unrecognized private worker'); worker(args,root); return
    args.artifacts.mkdir(parents=True,exist_ok=True)
    args.artifacts=Path(tempfile.mkdtemp(prefix='run-',dir=args.artifacts.resolve()))
    with tempfile.TemporaryDirectory(prefix='gxde-attachments-') as temp:
        root=Path(temp); env={'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8',
            'QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software','QT_QUICK_CONTROLS_STYLE':'Fusion','CI':'1',
            'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','PYTHONDONTWRITEBYTECODE':'1','GXDE_W4_PRIVATE_X':temp,
            'GXDE_ATTACHMENT_WORKER':'net','GXDE_OUTER_NETNS':os.readlink('/proc/self/ns/net'),
            'HOME':str(root/'home'),'USERPROFILE':str(root/'home')}
        if args.fixture: env['GXDE_CONTRACTS_DIR']=str(args.fixture.parent)
        if args.qml_root:
            env.update(QML_IMPORT_PATH=str(args.qml_root), LD_LIBRARY_PATH=str(args.bernese_dir))
        for key,sub in [('XDG_CONFIG_HOME','config'),('XDG_DATA_HOME','data'),('XDG_CACHE_HOME','cache'),('XDG_STATE_HOME','state'),('XDG_RUNTIME_DIR','runtime')]:
            (root/sub).mkdir(mode=0o700);env[key]=str(root/sub)
        (root/'home').mkdir(mode=0o700); argv=[]
        for key,path in vars(args).items():
            if path is not None: argv+=['--'+key.replace('_','-'),str(path)]
        mount_args = []
        if args.scenario == 'image-save':
            env['GXDE_OUTER_MNTNS'] = os.readlink('/proc/self/ns/mnt')
            mount_args = ['--mount', '--propagation', 'private']
        # Never fall back to personal GUI/network, even when a build machine disallows namespaces.
        try:
            sp.run(['unshare','--user','--map-root-user','--net',*mount_args,sys.executable,str(Path(__file__).resolve()),*argv],env=env,cwd=root,check=True)
        except (sp.CalledProcessError, OSError) as error:
            summary = args.artifacts/'result.json'
            if args.scenario == 'factory' and not summary.exists():
                summary.write_text(json.dumps({'feature':'F037', 'status':'failed', 'phase':'private-launcher',
                    'error':{'type':type(error).__name__, 'message':str(error)[:800]}}, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            raise
        summary=args.artifacts/'result.json'
        require(summary.is_file(),'Receiver/UI assertions produced no evidence')
        tmp=args.artifacts.parent/(args.artifacts.name+'.tmp');shutil.copyfile(summary,tmp);tmp.replace(args.artifacts.parent/'latest.json')

if __name__=='__main__': main()
