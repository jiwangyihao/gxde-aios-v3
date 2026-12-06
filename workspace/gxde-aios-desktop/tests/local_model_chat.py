#!/usr/bin/env python3
"""Real post-ready Chat consumer on an isolated Linux desktop; no Windows pass implied.

Supply an installed desktop prefix, managed Host, approved CPU llama-server directory,
GGUF, the QA 8192/128 overlay, GXTK SDK prefix and a private output directory.
Each case gets new namespaces, identities, profile, session and (when needed) X server.
"""
from contextlib import ExitStack
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

from attachments.desktop import _Accessibility, _private_environment, _run
from attachments.verify import boot_display, line
from chat_discovery_receipt import discovery_receipt

CASES = ('match', 'wrong-list', 'wrong-generation')
KIT = ('managed-host-console', 'managed-host-lifecycle', 'local-decoder-owner',
       'local-decoder-transport', 'local-model-discovery-trace')
PINS = {'model': '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db',
        'decoder': '363fdfd196495ba2f4fb7f5dbe8b0b647b74abcb8ed59880e342b9fe67ee7a3d',
        'overlay': '7474c72b792a9bd089bfad5335fb295d6a226a40685808bfd3d30a6fadbf3b03'}
ROOT = Path('/work')
OUT = Path('/receipts')


def need(ok, code):
    if not ok:
        raise AssertionError(code)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open('x', encoding='utf-8') as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.write('\n')


def until(code, fn, seconds=25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.1)
    raise AssertionError(code)


def close_child(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
    return child.returncode


def desktop_turn(stack, session, launch_url, case, operator, report):
    from PIL import ImageGrab
    boot_display(stack, ROOT, isolated_socket_dir=True)
    _private_environment(ROOT)
    # Only the private Host's GUI bootstrap goes to this Qt process. The model key does not.
    qt = subprocess.Popen(['/app/bin/gxde-aios-desktop', '--data-dir', str(ROOT/'desktop'), '--chat'],
                          env=dict(os.environ, GXDE_DSH_LAUNCH_URL=launch_url), cwd=ROOT,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def close_qt():
        report['qtCleanupRequested'] = qt.poll() is None
        report['qtExit'] = close_child(qt)
    stack.callback(close_qt)
    at = _Accessibility()
    stack.callback(at.close)
    def nodes():
        need(qt.poll() is None, 'owned-qt-exited')
        return [n for n in at.nodes(qt.pid) if n.visible]
    def named(names, enabled=False):
        return next((n for n in nodes() if n.name in names and (not enabled or n.enabled)), None)
    def click(node):
        active = _run('xdotool', 'getactivewindow')
        need(int(_run('xdotool', 'getwindowpid', active)) == qt.pid, 'input-not-on-owned-window')
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width//2, y + height//2, 'click', 1)
    title, question = session['title'], session['question']
    row = until('session-not-in-sidebar', lambda: named(['打开会话：'+title, 'Open conversation: '+title, 'Open session: '+title], True))
    click(row)
    until('session-not-selected', lambda: named(['当前会话：'+title, 'Current conversation: '+title, 'Current session: '+title]))
    draft_names = ['消息草稿', 'Message draft']
    draft = until('no-editable-draft', lambda: named(draft_names, True))
    click(draft)
    _run('xdotool', 'key', '--clearmodifiers', 'ctrl+a')
    _run('xdotool', 'type', '--clearmodifiers', '--delay', 2, '--', question)
    until('draft-not-equal', lambda: (n := named(draft_names, True)) and n.text == question)
    until('no-visible-send', lambda: named(['发送', 'Send'], True))
    need(int(_run('xdotool','getwindowpid',_run('xdotool','getactivewindow'))) == qt.pid,
         'send-not-on-owned-window')
    _run('xdotool','key','--clearmodifiers','ctrl+Return')
    report.update(qtPid=qt.pid, qtSendGestures=1, selectedSession=session['sessionId'])
    # ChatDraft clears only on sendAccepted; pressing a key alone is not a submission.
    try:
        until('qt-draft-not-acknowledged', lambda: (n := named(draft_names)) and not n.text, 10)
    except AssertionError:
        controls = nodes()
        # Preserve only known error categories from this owned Qt window, not server text.
        labels = [(n.text + ' ' + n.name).casefold() for n in controls]
        categories = {'time-zone': ('time zone', 'timezone', '时区'),
                      'session-readiness': ('fresh snapshot', '快照', '尚未就绪'),
                      'model-changed': ('目标模型正在切换', 'target model', '模型已改变'),
                      'write-refused': ('拒绝', 'refused', 'rejected', 'unauthorized'),
                      'argument': ('invalid', 'parameter', 'argument', '无效', '参数')}
        report['qtRefusalCategories'] = [k for k, words in categories.items()
                                         if any(word in label for label in labels for word in words)]
        report['typedDraftRetained'] = any(n.name in draft_names and n.text == question for n in controls)
        raise
    report['draftClearedAfterSend'] = True
    report['operatorExit'] = operator.wait(timeout=190)
    result = load(ROOT/'operator/result.json')
    report['consumer'] = result
    need(result['sessionId'] == session['sessionId'] and result['credentialRemoved'] is True and
         result.get('requestId') and result.get('questionSha256') == hashlib.sha256(question.encode()).hexdigest(),
         'prompt-not-bound-or-identity-not-removed')
    if case == 'wrong-generation':
        need(operator.returncode == 1 and not result['ok'] and result['endReason'] == 'error' and
             not result['assistantMessages'], 'wrong-generation-not-refused')
    else:
        need(operator.returncode == 0 and result['ok'] and result['endReason'] == 'completed' and
             result['eventsAndWaitAgree'] and result['assistantMessages'] == 1, 'missing-natural-history')
        def visible_answer():
            values = nodes()
            if not any(question in (n.text, n.name) for n in values) or not any(n.name in (
                    '当前会话：'+title, 'Current conversation: '+title, 'Current session: '+title) for n in values):
                return None
            return next((n for n in values if n.name not in draft_names and 'Text' in n.interfaces and
                         n.text and hashlib.sha256(n.text.encode()).hexdigest() == result['replySha256']), None)
        answer = until('window-and-history-disagree', visible_answer)
        x, y, width, height = answer.rect
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as frame:
            need(0 <= x < x+width <= frame.width and 0 <= y < y+height <= frame.height, 'reply-outside-private-display')
            pixels = frame.crop((x, y, x+width, y+height))
            report['visibleReplyPixelsSha256'] = hashlib.sha256(pixels.tobytes()).hexdigest()
        report.update(windowReplyMatchesHistory=True, windowReplySha256=hashlib.sha256(answer.text.encode()).hexdigest(),
                      windowReplyBytes=len(answer.text.encode()), answerRect=answer.rect)


def worker(case):
    os.umask(0o077)
    need(Path.cwd() == ROOT and {name for _, name in socket.if_nameindex()} == {'lo'} and
         all(os.readlink('/proc/self/ns/'+n) != os.environ['OUTER_'+n.upper()] for n in ('pid', 'net', 'mnt')) and
         not any(k in os.environ for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY')), 'not-an-isolated-child')
    report = {'case': case, 'ok': False, 'platform': sys.platform, 'qtSendGestures': 0}
    key = secrets.token_urlsafe(36)
    other = secrets.token_urlsafe(36)
    need(key != other, 'duplicate-generated-identities')
    stage = 'decoder'
    listening = threading.Event()
    statuses = {'GET': [], 'POST': []}
    completed = []
    try:
        with ExitStack() as stack:
            server = subprocess.Popen(['/decoder/llama-server','-m','/model.gguf','--alias','qa-qwen05',
                                       '--host','127.0.0.1','--port','18765','-ngl','0','-t','2','-np','1','-c','8192','--no-warmup'],
                                      env=dict(os.environ, LD_LIBRARY_PATH='/decoder', LLAMA_API_KEY=key), cwd=ROOT,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            stack.callback(close_child, server)
            def observe():
                # Discard all text. Keep only actual access status and completion counters.
                for row in server.stdout:
                    if b'listening on http://127.0.0.1:18765' in row:
                        listening.set()
                    for verb, route in ((b'GET',b'/v1/models'),(b'POST',b'/v1/chat/completions')):
                        match = re.search(verb+b' '+route+rb' (?:\S+ )*?([1-5][0-9]{2})\s*$', row)
                        if match:
                            statuses[verb.decode()].append(int(match[1]))
                    if b'slot print_timing' in row and b'total time' in row:
                        completed.append(True)
            reader = threading.Thread(target=observe, daemon=True)
            reader.start()
            need(listening.wait(30) and server.poll() is None and Path('/proc',str(server.pid),'exe').resolve() == Path('/decoder/llama-server'), 'decoder-not-ready')
            birth = Path('/proc',str(server.pid),'stat').read_text().rsplit(') ',1)[1].split()[19]
            descriptor = ROOT/'owner.json'
            save(descriptor,dict(version=1, pid=server.pid, creation=birth, image='/decoder/llama-server',sha256=PINS['decoder'],model='qa-qwen05',port=18765))
            stage = 'authenticated-discovery'
            node = '/runtime/node_modules/node/bin/node'
            hostroot = ROOT/'host'
            host = subprocess.Popen([node,'/kit/managed-host-console.mjs','/runtime',hostroot,'--patch','/overlay.json',
                                     '--decoder-owner',descriptor,digest(descriptor),'--discovery-auth'], cwd=ROOT,
                                    env=dict(os.environ,GXDE_QA_DISCOVERY_KEY=other if case=='wrong-list' else key),
                                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
            stack.callback(close_child, host)
            envelope = json.loads(line(host.stdout.fileno(),45))
            trace = discovery_receipt(envelope)
            report.update(hostReady=envelope.get('ready') is True, discovery=trace)
            need(trace is not None and trace['refused'] is not None and 'reason' in envelope['discovery'],
                 'missing-same-call-discovery-diagnostic')
            if case=='wrong-list':
                need(not report['hostReady'] and envelope.get('phase')=='model-discovery' and
                     trace['stage']=='http-refused' and trace['httpStatus']==401 and trace['refused']==0 and
                     trace['requests']==trace['sent']==trace['responses']==1 and not (hostroot/'bootstrap.json').exists(),
                     'wrong-discovery-not-refused')
            else:
                need(envelope.get('ready') is True and envelope.get('decoderOwnershipChecked') is True and
                     trace.get('expectedModelMatched') is True and trace.get('httpStatus')==200 and
                     trace['stage']=='model-matched' and trace['refused']==0 and trace['reason'] is None and
                     trace['admitted']==trace['requests']==trace['sent']==trace['responses']==1,'no-guarded-model-list')
                stage = 'generation-account'
                operator_dir=ROOT/'operator'; operator_dir.mkdir(mode=0o700)
                boot=load(hostroot/'bootstrap.json')
                need(boot['pid']==host.pid==envelope['pid'],'wrong-ready-host')
                operator=subprocess.Popen([node,'/consumer.mjs',hostroot,operator_dir],cwd=operator_dir,
                                          stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                stack.callback(close_child,operator)
                operator.stdin.write((other if case=='wrong-generation' else key).encode()+b'\n');operator.stdin.close()
                def attached():
                    need(operator.poll() is None,'consumer-failed-before-session')
                    f=operator_dir/'session.json'
                    return load(f) if f.is_file() else None
                session=until('no-session-handoff',attached)
                stage='native-qt-turn'
                desktop_turn(stack,session,boot['authenticatedUrl'],case,operator,report)
            stage='host-cleanup'
            tail,_=host.communicate(b'stop\n' if case!='wrong-list' else None,timeout=15)
            records=[json.loads(row) for row in tail.splitlines() if row]
            guards=next(r['decoderConnections'] for r in records if 'decoderConnections' in r)
            report.update(hostExit=host.returncode,chatConnections=guards['chat'],metadataConnections=guards['metadata'],
                          refusedRoutes=guards['routeRefused'],normalHostShutdown=any(r.get('normalShutdown') is True for r in records))
            need(host.returncode==(1 if case=='wrong-list' else 0) and not (hostroot/'bootstrap.json').exists(), 'host-cleanup-failed')
            close_child(server);reader.join(timeout=3)
            report.update(decoderExit=server.returncode,decoderAccessStatus=statuses,decoderCompletedTasks=len(completed))
            need(not reader.is_alive() and server.returncode==0 and guards['routeRefused']==0,'decoder-or-guard-cleanup-failed')
            if case=='wrong-list':
                need(guards['chat']['admitted']==0 and not statuses['POST'] and not completed,'generation-after-rejected-list')
            elif case=='wrong-generation':
                consumer = report['consumer']
                auth_refused = (consumer['adapterAuthRejected'] or consumer['upstreamErrorStatus'] in (401, 403)
                                or any(status in (401, 403) for status in statuses['POST']))
                need(guards['chat']['admitted'] == 1 and not completed and auth_refused,
                     'no-upstream-auth-refusal')
            else:
                need(guards['chat']['admitted']==1 and len(completed)==1,'no-unique-real-generation')
            report['ok']=True
    except Exception as exc:
        # Only bounded failure labels from this witness, never native messages or credentials.
        report.update(failedAt=stage, failure=(str(exc) if isinstance(exc,AssertionError) and re.fullmatch(r'[a-z0-9-]{1,70}',str(exc)) else type(exc).__name__))
        f=ROOT/'operator/result.json'
        if f.is_file():report['consumer']=load(f)
    finally:
        report.update(decoderAccessStatus=statuses,decoderCompletedTasks=len(completed))
        save(OUT/'result.json',report)
    return 0 if report['ok'] else 1


def launch(a, case):
    dest=Path(tempfile.mkdtemp(prefix=case+'-',dir=a.artifacts))
    cmd=['bwrap','--die-with-parent','--new-session','--unshare-all','--cap-drop','ALL','--clearenv']
    for name in ('usr','bin','sbin','lib','lib64'):
        p=Path('/')/name
        if p.is_symlink():cmd+=['--symlink',os.readlink(p),str(p)]
        elif p.is_dir():cmd+=['--ro-bind',str(p),str(p)]
    cmd+=['--dir','/etc']
    for p in map(Path,('/etc/ld.so.cache','/etc/fonts','/etc/dbus-1','/etc/X11','/etc/passwd','/etc/group','/etc/localtime')):
        if p.exists():cmd+=['--ro-bind',str(p.resolve()),str(p)]
    tests=Path(__file__).resolve().parent
    cmd+=['--proc','/proc','--dev','/dev','--tmpfs','/dev/shm','--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/work','--chmod','0700','/work','--dir','/kit']
    mounts=[(a.runtime,'/runtime'),(a.decoder_dir,'/decoder'),(a.model,'/model.gguf'),(a.overlay,'/overlay.json'),
            (a.desktop_prefix,'/app'),(a.sdk,'/sdk'),(tests,'/tests'),(a.operator,'/consumer.mjs')]
    mounts += [(a.kit_dir/(n+'.mjs'),'/kit/'+n+'.mjs') for n in KIT]
    for source,target in mounts:cmd+=['--ro-bind',str(source),target]
    cmd+=['--bind',str(dest),'/receipts','--chdir','/work']
    env={'HOME':'/work/home','USERPROFILE':'/work/home','XDG_RUNTIME_DIR':'/work/run','PATH':'/usr/bin:/bin',
         'LANG':'C.UTF-8','LC_ALL':'C.UTF-8','TMPDIR':'/tmp','QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software',
         'QML_IMPORT_PATH':'/sdk/lib/qt6/qml','LD_LIBRARY_PATH':'/sdk/lib:/sdk/lib/qt6/qml/QtQuick/Controls/Gxde',
         'DSH_TELEMETRY_DISABLED':'1','OTEL_SDK_DISABLED':'true','GTK_USE_PORTAL':'0','DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus'}
    env.update({'OUTER_'+n.upper():os.readlink('/proc/self/ns/'+n) for n in ('net','pid','mnt')})
    for k,v in env.items():cmd+=['--setenv',k,v]
    cmd+=['--','/bin/sh','-ec','umask 077; mkdir -m700 /work/home /work/run; mkdir -m1777 /tmp/.X11-unix; exec dbus-run-session -- /usr/bin/python3 -B /tests/local_model_chat.py --worker "$1"','sh',case]
    save(dest/'inputs.json',{'case':case,'app':digest(a.desktop_prefix/'bin/gxde-aios-desktop'),
                             'runtimeManifest':digest(a.runtime/'gxde-host-runtime.json'),'operator':digest(a.operator),
                             'model':PINS['model'],'decoder':PINS['decoder'],'overlay':PINS['overlay'],
                             'kit':{n:digest(a.kit_dir/(n+'.mjs')) for n in KIT}})
    result=subprocess.run(cmd,env={'PATH':'/usr/bin:/bin'},stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=240)
    save(dest/'exit.json',{'code':result.returncode})
    print(f'{case}: exit {result.returncode}; {dest}',flush=True)
    return result.returncode


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--worker' and sys.argv[2] in CASES:
        sys.exit(worker(sys.argv[2]))
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('desktop-prefix','runtime','decoder-dir','model','overlay','sdk','artifacts'):
        parser.add_argument('--'+name,type=Path,required=True)
    plugins=Path(__file__).resolve().parents[2]/'gxde-aios-plugins'/'test'
    parser.add_argument('--kit-dir',type=Path,required=True,help='Verified managed discovery kit test/ directory')
    parser.add_argument('--operator',type=Path,default=plugins/'chat-generation-operator.mjs')
    parser.add_argument('--case',choices=CASES+('all',),default='all')
    args=parser.parse_args();os.umask(0o077)
    for key in ('desktop_prefix','runtime','decoder_dir','model','overlay','sdk','operator','kit_dir'):
        setattr(args,key,getattr(args,key).resolve(strict=True))
    args.artifacts.mkdir(mode=0o700,parents=True,exist_ok=True);args.artifacts=args.artifacts.resolve(strict=True)
    need(not args.artifacts.stat().st_mode & 0o077,'private-output-directory-required')
    for name,path in [('model',args.model),('decoder',args.decoder_dir/'llama-server'),('overlay',args.overlay)]:
        need(digest(path)==PINS[name],'expected-approved-'+name)
    for case in CASES if args.case=='all' else [args.case]:
        code=launch(args,case)
        if code:sys.exit(code)
