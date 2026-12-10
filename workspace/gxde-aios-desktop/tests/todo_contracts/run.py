#!/usr/bin/env python3
"""Run a Todo contract on the installed desktop and unmodified distribution Host in a disposable namespace."""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
import traceback

HERE = Path(__file__).resolve().parent
PROFILE, OUTPUT = Path('/mnt/profile'), Path('/mnt/evidence')
CASES = {'f050': 2, 'f125': 2, 'f050_done_conflict': 1, 'f136': 1,
         'edit_frame': 1, 'f050_accessible_toggle': 2,
         'todo_viewport_forms': 1, 'todo_viewport_edit': 1, 'todo_entry_tail': 1,
         'todo_tray_draft': 1, 'todo_filter_focus': 1, 'todo_bulk_scope': 2,
         'todo_draft_owner': 1, 'todo_readstate': 1, 'todo_menu_replaced': 1,
         'todo_list_presentation': 1, 'todo_add_rows': 1,
         'todo_add_rows_duplicates': 1, 'todo_confirm_single': 1, 'todo_confirm_single_before': 1,
         'todo_confirm_bulk': 1, 'todo_confirm_bulk_before': 1}  # Required Host generations.
CASE_MODULES = {'todo_add_rows_duplicates': 'todo_add_rows', 'todo_confirm_single_before': 'todo_confirm_single',
                'todo_confirm_bulk_before': 'todo_confirm_bulk'}
NODE = '/mnt/runtime/node_modules/node/bin/node'
APP = Path('/mnt/install/usr/bin/gxde-aios-desktop')


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def profile_env(root):
    fields = {'HOME':'home','M9_TEST_HOME':'home','USERPROFILE':'home','DSH_HOME':'dsh','DSH_AGENTS_HOME':'agents',
              'XDG_CONFIG_HOME':'config','XDG_DATA_HOME':'data','XDG_STATE_HOME':'state','XDG_CACHE_HOME':'cache',
              'XDG_RUNTIME_DIR':'run'}
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in set(fields.values()):
        (root / name).mkdir(mode=0o700, exist_ok=True)
    return {key:str(root / name) for key,name in fields.items()}


class Pipe:
    def __init__(self, argv, env, log):
        self.log = log
        self.buffer = bytearray()
        with log.open('ab') as err:
            self.proc = sp.Popen(argv, stdin=sp.PIPE, stdout=sp.PIPE, stderr=err, bufsize=0,
                                 cwd=env['HOME'], env=env, start_new_session=True)

    def send(self, msg):
        data = msg if isinstance(msg,str) else json.dumps(msg,ensure_ascii=False)
        self.proc.stdin.write((data+'\n').encode())

    def frame(self, timeout=35):
        until = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            remaining = until - time.monotonic()
            if remaining <= 0 or not select.select([self.proc.stdout],[],[],remaining)[0]:
                raise TimeoutError('Protocol timeout: '+self.log.name)
            chunk = os.read(self.proc.stdout.fileno(),65536)
            if not chunk:
                raise RuntimeError(f'{self.log.name}: unexpected EOF, child exit={self.proc.poll()}')
            self.buffer.extend(chunk)
            if len(self.buffer) > 8*1024*1024:
                raise ValueError('Oversized fixture response')
        row, _, rest = self.buffer.partition(b'\n'); self.buffer = bytearray(rest)
        value = json.loads(row)
        if 'error' in value or 'failed' in value:
            raise RuntimeError(json.dumps(value, ensure_ascii=False))
        return value

    def finish(self):
        self.proc.stdin.close()
        rc = self.proc.wait(timeout=18)
        self.proc.stdout.close()
        if rc: raise RuntimeError(f'{self.log.name}: exit {rc}')
        return rc

    def dispose(self):
        if self.proc.poll() is None:
            os.killpg(self.proc.pid,signal.SIGTERM)
            try: self.proc.wait(timeout=3)
            except sp.TimeoutExpired:
                os.killpg(self.proc.pid,signal.SIGKILL)
                self.proc.wait(timeout=3)
        self.proc.stdin.close(); self.proc.stdout.close()


class Actor:
    def __init__(self, lab, name, pipe, identity):
        self.lab, self.name, self.pipe, self.identity = lab, name, pipe, identity

    def call(self, op, **args):
        self.pipe.send({'op':op,'args':args})
        return self.pipe.frame(60)['value']


class Lab:
    def __init__(self, case):
        self.case = case
        self.host = None
        self.url = None
        self.owner = None
        self.generation = 0
        self.actors = {}
        self.children = []
        self.processes = []

    def save(self, name, value):
        if not re.fullmatch(r'[a-zA-Z0-9_-]+',name): raise ValueError('Unsafe receipt name: '+name)
        save(OUTPUT / (name+'.json'), value)
        return value

    def pipe(self, argv, env, tag):
        x = Pipe(argv,env,OUTPUT/(tag+'.log')); self.children.append(x); return x

    def start_host(self):
        assert self.host is None and not self.actors
        self.generation += 1
        env = dict(os.environ,**profile_env(PROFILE/'owner'))
        self.host = self.pipe([NODE,str(HERE/'host.mjs')],env,'host-'+str(self.generation))
        initial = self.host.frame(65)
        self.url = initial.pop('launchUrl')  # Private pipe only: never record or pass this link in argv.
        assert initial.pop('ready') and initial['pid'] == self.host.proc.pid and initial['posts'] == []
        assert self.owner is None or self.owner == initial['todo']['owner'], 'Native owner changed across cold start'
        self.owner = initial['todo']['owner']
        self.save('host-%d-ready'%self.generation,initial)
        return initial

    def observe(self):
        assert self.host is not None
        self.host.send('observe'); return self.host.frame()

    def stop_host(self):
        assert self.host is not None and not self.actors, 'Shut down each original desktop first'
        self.host.send('quit'); final = self.host.frame(); assert final.pop('bye')
        self.save('host-%d-final'%self.generation,final)
        rec = dict(kind='host',generation=self.generation,pid=self.host.proc.pid,exit=self.host.finish())
        self.processes.append(rec); self.children.remove(self.host); self.host = self.url = None
        return final

    def open(self, name, mode, *, locale=None, scheme=None):
        assert re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,30}',name) and name not in self.actors
        assert self.host is not None and mode in ('--portal','--todo')
        tag = f'{name}-g{self.generation}'
        previous = sum(p['kind'] == 'desktop' and p['generation'] == self.generation and p['actor'] == name
                       for p in self.processes)
        if previous:
            tag += f'-open{previous + 1}'  # Reuse the profile, never overwrite the earlier launch receipt.
        artifacts = OUTPUT/tag; artifacts.mkdir(mode=0o700,exist_ok=True)
        env = dict(os.environ,**profile_env(PROFILE/'clients'/name),F050_RUN=str(artifacts))
        if scheme is not None:
            assert scheme in ('light', 'dark')
            prefs = Path(env['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
            prefs.parent.mkdir(parents=True, exist_ok=True)
            with prefs.open('x', encoding='utf-8') as settings:
                settings.write('[ChatAppearance]\nscheme=' + scheme + '\n')
        if locale is not None:
            env.update(LANG=locale, LC_ALL=locale)
        display = '-screen 0 1600x1000x24 -nolisten tcp -noreset'
        if self.case in ('todo_list_presentation', 'todo_add_rows', 'todo_add_rows_duplicates'):
            display += ' -dpi 96'
        argv = ['xvfb-run','-a','-s',display,'dbus-run-session','--',
                '/usr/bin/python3','-B',str(HERE/'seat.py'),name,mode,self.case]
        pipe = self.pipe(argv,env,tag)
        pipe.send({'url':self.url,'owner':self.owner['hostId']})
        identity = pipe.frame(50); assert identity.pop('ready')
        for a in self.actors.values():
            for field in ('display','busHash','config','qtPid'):
                assert a.identity[field] != identity[field], 'Actors share '+field
        self.save(tag+'-ready',identity)
        actor = Actor(self,name,pipe,identity); self.actors[name] = actor
        return actor

    def close(self, actor):
        assert self.actors[actor.name] is actor
        rec = actor.call('@close'); rec.update(kind='desktop',actor=actor.name,generation=self.generation,
                                                exit=actor.pipe.finish())
        self.processes.append(rec); self.children.remove(actor.pipe); del self.actors[actor.name]
        root = PROFILE/'clients'/actor.name
        assert not list(root.glob('**/gxde/todo/state.json')), 'Desktop generated a second Todo authority'
        for path in root.glob('**/desk/desk.json'):
            assert not json.loads(path.read_bytes()).get('todos'), 'Desktop wrote shared rows to a legacy desk manifest'
        return rec

    def photo(self, actor, label):
        return actor.call('@photo',label=label)

    @staticmethod
    def wait(predicate, label, seconds=12):
        until = time.monotonic()+seconds
        while True:
            result = predicate()
            if result: return result
            if time.monotonic() >= until: raise TimeoutError(label)
            time.sleep(.08)


def inside(case):
    assert case in CASES and str(HERE).startswith('/mnt/source/')
    sys.path.insert(0, str(HERE.parent))  # Installed UI cases also use the shared desktop test helpers.
    for ns in ('mnt','pid','net','ipc','uts','user'):
        assert os.readlink('/proc/self/ns/'+ns) != os.environ['TODO_OUTER_'+ns], 'Inherited '+ns
    assert {name for _,name in socket.if_nameindex()} == {'lo'}, 'Namespace must have loopback only'
    assert not list(OUTPUT.iterdir()) and not list(PROFILE.iterdir()), 'Require fresh private roots'
    # Define requested locales under the disposable profile, never on the workstation.
    locale = PROFILE/'locale'; locale.mkdir(mode=0o700)
    for language in (('zh_CN', 'en_US') if case == 'f136' else ('zh_CN',)):
        sp.run(['localedef','--no-archive','-i',language,'-f','UTF-8',str(locale/(language+'.UTF-8'))],
               check=True,timeout=30)
    os.environ.update(LOCPATH=str(locale),LC_ALL='zh_CN.UTF-8',LANG='zh_CN.UTF-8',**profile_env(PROFILE/'driver'))
    app = {'path':str(APP),'sha256':digest(APP),'bytes':APP.stat().st_size}
    for mode in ('todo','portal'):
        entry = APP.parents[1]/'share/applications'/f'gxde-aios-{mode}.desktop'
        assert f'Exec=gxde-aios-desktop --{mode}' in entry.read_text().splitlines()
        app[mode+'Entry'] = {'path':str(entry),'sha256':digest(entry)}
    lab = Lab(case); lab.save('installed',app)
    try:
        result = importlib.import_module(CASE_MODULES.get(case, case)).run(lab)
        assert lab.generation == CASES[case] and lab.host is None and not lab.actors, 'Incomplete scenario lifecycle'
        lab.save('result',{'case':case,'passed':True,'business':result,'processes':lab.processes,'installed':app})
        return 0
    except Exception:
        lab.save('failure',{'case':case,'trace':traceback.format_exc(),'finishedProcesses':lab.processes})
        raise
    finally:
        for child in reversed(lab.children): child.dispose()


def main():
    os.umask(0o077)
    if len(sys.argv)==3 and sys.argv[1]=='--inside': return inside(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case',choices=CASES)
    for k in ('rootfs','sdk','runtime','install','work','artifacts'):
        parser.add_argument('--'+k,required=True,type=Path)
    parser.add_argument('--tray-tools', type=Path, help='Private prefix containing bin/stalonetray and bin/tesseract')
    args = parser.parse_args()
    out=args.artifacts.resolve(); out.mkdir(parents=True,exist_ok=False)
    work=args.work.resolve(); work.mkdir(parents=True,exist_ok=True)
    profile=Path(tempfile.mkdtemp(prefix=args.case+'-',dir=work))
    cmd=['bwrap','--unshare-all','--new-session','--die-with-parent','--cap-drop','ALL','--clearenv',
         '--ro-bind',str(args.rootfs.resolve()),'/','--dev','/dev','--proc','/proc','--tmpfs','/dev/shm',
         '--tmpfs','/tmp','--tmpfs','/run','--tmpfs','/mnt']
    for source,dest in [(HERE.parents[2],'source'),(args.install,'install'),(args.runtime,'runtime'),(args.sdk,'sdk')]:
        cmd += ['--ro-bind', str(source.resolve(strict=True)), '/mnt/' + dest]
    cmd+=['--bind',str(profile),'/mnt/profile','--bind',str(out),'/mnt/evidence','--chdir','/mnt/profile']
    env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LANG':'C.UTF-8','LC_ALL':'C.UTF-8',
         'HOME':'/mnt/profile','M9_TEST_HOME':'/mnt/profile','DSH_HOME':'/mnt/profile/driver/dsh',
         'DBUS_SYSTEM_BUS_ADDRESS':'unix:path=/run/no-system-bus','QT_QPA_PLATFORM':'xcb','QT_QUICK_BACKEND':'software',
         'QML_IMPORT_PATH':'/mnt/sdk/lib/qt6/qml','LD_LIBRARY_PATH':'/mnt/sdk/lib','QT_ACCESSIBILITY':'1',
         'QT_LINUX_ACCESSIBILITY_ALWAYS_ON':'1','PYTHONDONTWRITEBYTECODE':'1','DSH_TELEMETRY_DISABLED':'1',
         'OTEL_SDK_DISABLED':'true','NO_PROXY':'127.0.0.1,localhost','TMPDIR':'/tmp'}
    if args.tray_tools:
        cmd += ['--ro-bind', str(args.tray_tools.resolve(strict=True)), '/mnt/tray-tools']
        env['PATH'] = '/mnt/tray-tools/bin:' + env['PATH']
    for ns in ('mnt','pid','net','ipc','uts','user'): env['TODO_OUTER_'+ns]=os.readlink('/proc/self/ns/'+ns)
    for key,value in env.items(): cmd+=['--setenv',key,value]
    cmd+=['--','/usr/bin/python3','-B','/mnt/source/gxde-aios-desktop/tests/todo_contracts/run.py','--inside',args.case]
    rc=sp.call(cmd)
    save(out/'exit.json',{'case':args.case,'exit':rc,'argv':cmd,'profile':str(profile)})
    return rc


if __name__=='__main__':
    sys.exit(main())
