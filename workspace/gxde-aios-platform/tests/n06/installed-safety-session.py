"""Verify local revocation on the shipped Host CLI. Only the private launcher may run this."""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import queue
import socket
import struct
import subprocess
import threading

from safety_controls import ALLOWING, Controls, wait_for

ROOT = Path('/installed')
FIXTURE = Path('/fixture/window')
SYNC = Path('/tmp/witness')


def emit(event, **facts):
    print(json.dumps(dict(event=event, **facts), sort_keys=True), flush=True)


@contextmanager
def owned(role, argv, **kw):
    proc = subprocess.Popen(argv, **kw)
    try:
        yield proc
    finally:
        terminated = proc.poll() is None
        if terminated:
            proc.terminate()
        try:
            status = proc.wait(7)
        except subprocess.TimeoutExpired:
            proc.kill()
            emit('cleanup', role=role, code=proc.wait(), shutdown='forced')
            raise
        emit('cleanup', role=role, code=status, shutdown='supervised' if terminated else 'already-exited')


def messages(proc, prefix):
    q = queue.Queue()
    def consume():
        try:
            for line in proc.stdout:
                if line.startswith(prefix): q.put(line[len(prefix):].strip())
        finally:
            q.put(None)
    threading.Thread(target=consume, daemon=True).start()
    def next_message():
        try: msg = q.get(timeout=20)
        except queue.Empty: raise RuntimeError('timed out waiting for owned child') from None
        if msg is None: raise RuntimeError('owned child exited before expected observation')
        return msg
    return next_message


def supervised(host, helper):
    def locate():
        matches = []
        for word in Path(f'/proc/{host.pid}/task/{host.pid}/children').read_text().split():
            p = Path('/proc',word)
            try:
                if (p/'exe').samefile(helper) and (p/'cmdline').read_bytes().split(b'\0')[1:] == [b'--supervised', b'']:
                    matches.append(int(word))
            except FileNotFoundError:
                continue
        if len(matches) > 1: raise RuntimeError('multiple owned helpers')
        return matches[0] if matches else None
    return wait_for(locate, 'no manifest-bound supervised helper')


def compositor_ready(proc):
    assert proc.poll() is None, 'private compositor exited'
    sockets = [p for p in Path('/run/n06').glob('wayland-*') if p.is_socket()]
    if not sockets: return False
    assert len(sockets) == 1
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(str(sockets[0])); pid, uid, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        assert pid == proc.pid and uid == os.getuid() and Path(f'/proc/{pid}/exe').samefile('/pkg/usr/bin/labwc')
    return sockets[0].name


def verify():
    for name in ('pid','net'):
        assert os.readlink('/proc/self/ns/' + name) != os.environ['N06_OUTER_' + name.upper()]
    assert os.environ['HOME'] == '/tmp/home' and os.environ['XDG_RUNTIME_DIR'] == '/run/n06'
    assert os.environ['QT_QPA_PLATFORM'] == 'wayland' and not any(os.environ.get(k) for k in ('DISPLAY','WAYLAND_DISPLAY','WAYLAND_SOCKET'))
    assert os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:')
    m = json.loads((ROOT/'gxde-host-runtime.json').read_bytes())
    helper = (ROOT/m['computerUse']['helper']).resolve(); node = (ROOT/m['node']).resolve(); entry = (ROOT/m['entry']).resolve()
    assert all(p.is_relative_to(ROOT) for p in (helper,node,entry))
    digest = hashlib.sha256(helper.read_bytes()).hexdigest(); assert digest == m['computerUse']['helperSha256']
    emit('installation', helperSha256=digest, provider=m['computerUse']['provider'], dsh=m['versions']['@deepseek-ai/dsh'])
    SYNC.mkdir(mode=0o700)
    patch = SYNC/'local-qa.json'
    patch.write_text(json.dumps([{'id':'web-runtime','config':{'openBrowser':False,'printUrl':False,'surfaceContext':False}},
        {'id':'session-controller','config':{'nativeOpen':False}},
        {'insert':[{'id':'gxde-test-installed-safety-center','name':'/qa/installed-safety-observer.mjs'}]}]))
    with ExitStack() as stack:
        labenv = dict(os.environ, LD_LIBRARY_PATH=os.environ['N06_LAB_LIB'])
        comp = stack.enter_context(owned('compositor',['/pkg/usr/bin/labwc','-C','/tmp/config'],env=labenv,stdout=subprocess.DEVNULL))
        os.environ['WAYLAND_DISPLAY'] = wait_for(lambda: compositor_ready(comp),'private Wayland socket')
        emit('session', privateWaylandSocketOwnerVerified=True)
        fixture = stack.enter_context(owned('owned-target', [FIXTURE,'--wayland-fixture'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True))
        replies = messages(fixture,''); assert replies() == 'ready'; assert Path(f'/proc/{fixture.pid}/exe').samefile(FIXTURE)
        def counts(at):
            fixture.stdin.write('r'); fixture.stdin.flush(); value = replies(); assert value == '0 0', 'owned button activation changed'
            emit('target-counters', at=at, target=0, sibling=0)
        counts('initial'); ctl = Controls(helper)
        center = stack.enter_context(owned('local-safety-center',[helper,'--safety'],stdout=subprocess.DEVNULL))
        ctl.status(center.pid,ALLOWING,False); emit('center', status='may-request', resetEnabled=False)
        for generation in ('original','fresh'):
            env = dict(os.environ,N06_GENERATION=generation)
            argv = [node,entry,'web','--computer-use','--patch',patch,'--port','0']
            with owned('host-'+generation,argv,cwd='/tmp/home',env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True) as host:
                next_event = messages(host,'N06-SAFETY ')
                grants = []; stopped_pid = None
                while True:
                    msg=json.loads(next_event()); phase=msg['phase']; emit('host', generation=generation, **msg)
                    if phase == 'consent':
                        pid=supervised(host,helper); label=msg['label']; grants.append(label)
                        yes = label != 'fresh-refuse'; ctl.answer(pid,yes); emit('local-consent', label=label, decision='yes' if yes else 'no', supervisedOwner=True)
                    elif phase == 'press-stop':
                        counts('before-stop'); stopped_pid=supervised(host,helper); ctl.stop(center.pid)
                        emit('center', status='stopped', resetEnabled=True, action='Stop desktop access')
                    elif phase == 'stopped':
                        assert stopped_pid is not None
                        # The original child was reaped. The still-running fixture is separately queried after revocation.
                        wait_for(lambda: not Path(f'/proc/{stopped_pid}').exists(), 'old helper still present')
                        counts('after-stop'); ctl.reset(center.pid,False); emit('reset-decision', answer='no', status='stopped')
                        ctl.reset(center.pid,True); emit('reset-decision', answer='yes', status='may-request'); (SYNC/'reset-observed').touch(exist_ok=False)
                    elif phase == 'failed': raise RuntimeError('Host witness failed: '+msg['at'])
                    elif phase == 'done': break
                assert grants == (['initial','before-center-stop'] if generation == 'original' else ['fresh-refuse','fresh-allow'])
                assert host.poll() is None; host.terminate(); assert host.wait(7) == 0, 'Host did not shut down normally'
        counts('final'); fixture.stdin.close(); assert fixture.wait(5) == 0
    emit('complete', targetInputToolCalls=0, captures=0)


if __name__ == '__main__':
    verify()
